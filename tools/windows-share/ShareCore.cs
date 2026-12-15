using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;

namespace FlightWall.Share
{
    internal sealed class Pairing
    {
        internal static readonly string FileName = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "FlightWall", "Share", "pairing.dat");
        private static readonly byte[] Purpose = Encoding.ASCII.GetBytes("FlightWall desktop sharing v1");
        internal readonly Uri Companion;
        private readonly string token;

        internal Pairing(string url, string key)
        {
            Uri parsed;
            if (String.IsNullOrEmpty(url) || url.Length > 1024 ||
                !Uri.TryCreate(url, UriKind.Absolute, out parsed) || parsed.Scheme != Uri.UriSchemeHttps ||
                parsed.Host.Length == 0 || parsed.UserInfo.Length != 0 ||
                (url != parsed.GetLeftPart(UriPartial.Authority) + "/companion" &&
                 url != parsed.GetLeftPart(UriPartial.Authority) + "/companion/") ||
                key == null || !Regex.IsMatch(key, @"\A[A-Za-z0-9_-]{43}\z"))
                throw new InvalidDataException();
            Companion = new Uri(parsed.GetLeftPart(UriPartial.Authority) + "/companion");
            token = key;
        }

        internal void Save(string path)
        {
            // Protect the destination and credential together so neither can be substituted independently.
            byte[] input = Encoding.UTF8.GetBytes(Companion.AbsoluteUri + "\n" + token);
            byte[] encrypted;
            try { encrypted = ProtectedData.Protect(input, Purpose, DataProtectionScope.CurrentUser); }
            finally { Array.Clear(input, 0, input.Length); }
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            string temporary = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                File.WriteAllBytes(temporary, encrypted);
                Pairing check = Load(temporary);
                if (check.Companion != Companion || check.token != token) throw new InvalidDataException();
                if (File.Exists(path)) File.Replace(temporary, path, null);
                else File.Move(temporary, path);
            }
            finally { if (File.Exists(temporary)) File.Delete(temporary); }
        }

        internal static Pairing Load(string path)
        {
            if (new FileInfo(path).Length > 16384) throw new InvalidDataException();
            byte[] data = ProtectedData.Unprotect(File.ReadAllBytes(path), Purpose, DataProtectionScope.CurrentUser);
            try
            {
                string[] parts = Encoding.UTF8.GetString(data).Split('\n');
                if (parts.Length != 2) throw new InvalidDataException();
                return new Pairing(parts[0], parts[1]);
            }
            finally { Array.Clear(data, 0, data.Length); }
        }

        internal static bool ValidDuration(int seconds)
        {
            return seconds == 0 || seconds == 30 || seconds == 120 || seconds == 300;
        }

        private HttpRequestMessage Message(string action, HttpContent body, bool binary)
        {
            var request = new HttpRequestMessage(HttpMethod.Post, Companion.AbsoluteUri + "/share-" + action);
            request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", token);
            request.Headers.Add("X-Flight-Wall", "desktop");
            request.Headers.ExpectContinue = false;
            request.Content = body;
            request.Content.Headers.ContentType = new MediaTypeHeaderValue(
                binary ? "application/octet-stream" : "application/json");
            return request;
        }

        internal HttpRequestMessage Request(byte[] photo, int seconds)
        {
            bool stop = photo == null;
            if (!stop && (photo.Length == 0 || photo.Length > Pictures.MaxBytes || !ValidDuration(seconds)))
                throw new InvalidDataException();
            var request = Message(stop ? "stop" : "photo",
                new ByteArrayContent(stop ? Encoding.ASCII.GetBytes("{}") : photo), !stop);
            if (!stop) request.Headers.Add("X-Share-Seconds", seconds.ToString(CultureInfo.InvariantCulture));
            return request;
        }

        internal const int MaxFrameBytes = 1024 * 1024;

        internal static bool ValidShareId(string id)
        {
            return id != null && Regex.IsMatch(id, @"\A[a-f0-9]{32}\z");
        }

        internal HttpRequestMessage StartLive(int seconds)
        {
            if (!ValidDuration(seconds)) throw new InvalidDataException();
            var data = "{\"seconds\":" + seconds.ToString(CultureInfo.InvariantCulture) + "}";
            return Message("live", new ByteArrayContent(Encoding.ASCII.GetBytes(data)), false);
        }

        internal HttpRequestMessage Frame(string id, byte[] buffer, int count)
        {
            if (!ValidShareId(id) || buffer == null || count < 1 || count > MaxFrameBytes || count > buffer.Length)
                throw new InvalidDataException();
            var request = Message("frame", new ByteArrayContent(buffer, 0, count), true);
            request.Headers.Add("X-Share-ID", id);
            return request;
        }

        internal HttpRequestMessage StopLive(string id)
        {
            if (!ValidShareId(id)) throw new InvalidDataException();
            return Message("stop", new ByteArrayContent(Encoding.ASCII.GetBytes("{\"id\":\"" + id + "\"}")), false);
        }

        internal static HttpClientHandler Handler()
        {
            return new HttpClientHandler { AllowAutoRedirect = false, UseCookies = false,
                UseProxy = false, UseDefaultCredentials = false };
        }

        internal async Task<HttpStatusCode> Post(HttpClient client, byte[] photo, int seconds)
        {
            using (var request = Request(photo, seconds))
            using (var response = await client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead)
                .ConfigureAwait(false))
                return response.StatusCode;
        }
    }

    internal static class Pictures
    {
        internal const int MaxBytes = 12 * 1024 * 1024;

        internal static byte[] FromFile(string path)
        {
            using (var input = File.OpenRead(path))
            {
                if (input.Length > 128 * 1024 * 1024) throw new InvalidDataException();
                using (var image = Image.FromStream(input, false, false))
                {
                    bool png = image.RawFormat.Guid == ImageFormat.Png.Guid;
                    if (!png && image.RawFormat.Guid != ImageFormat.Jpeg.Guid) throw new InvalidDataException();
                    return Encode(image, png);
                }
            }
        }

        internal static byte[] Encode(Image image, bool preferPng)
        {
            if ((long)image.Width * image.Height > 80000000L) throw new InvalidDataException();
            // Flatten to a clean RGB bitmap. Honor camera orientation, discard metadata including GPS.
            if (Array.IndexOf(image.PropertyIdList, 0x112) >= 0)
            {
                var orientation = image.GetPropertyItem(0x112).Value;
                var flips = new[] { RotateFlipType.RotateNoneFlipNone, RotateFlipType.RotateNoneFlipX,
                    RotateFlipType.Rotate180FlipNone, RotateFlipType.Rotate180FlipX,
                    RotateFlipType.Rotate90FlipX, RotateFlipType.Rotate90FlipNone,
                    RotateFlipType.Rotate270FlipX, RotateFlipType.Rotate270FlipNone };
                if (orientation.Length > 0 && orientation[0] >= 2 && orientation[0] <= 8)
                    image.RotateFlip(flips[orientation[0] - 1]);
            }
            double scale = Math.Min(1, 3840.0 / Math.Max(image.Width, image.Height));
            int width = Math.Max(1, (int)Math.Round(image.Width * scale));
            int height = Math.Max(1, (int)Math.Round(image.Height * scale));
            using (var clean = new Bitmap(width, height, PixelFormat.Format24bppRgb))
            using (var output = new MemoryStream())
            {
                using (var g = Graphics.FromImage(clean))
                {
                    g.Clear(Color.White);
                    g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                    g.DrawImage(image, new Rectangle(0, 0, width, height), 0, 0,
                        image.Width, image.Height, GraphicsUnit.Pixel);
                }
                if (preferPng)
                {
                    clean.Save(output, ImageFormat.Png);
                    if (output.Length <= MaxBytes) return output.ToArray();
                }
                var jpeg = Array.Find(ImageCodecInfo.GetImageEncoders(), c => c.FormatID == ImageFormat.Jpeg.Guid);
                foreach (long quality in new long[] { 92, 80, 65 })
                {
                    output.SetLength(0);
                    using (var options = new EncoderParameters(1))
                    {
                        options.Param[0] = new EncoderParameter(System.Drawing.Imaging.Encoder.Quality, quality);
                        clean.Save(output, jpeg, options);
                    }
                    if (output.Length <= MaxBytes) return output.ToArray();
                }
                throw new InvalidDataException();
            }
        }
    }
}
