using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;

namespace FlightWall.Share
{
    internal static class ShareTests
    {
        private const string Url = "https://wall.example.invalid/companion";
        private static readonly string FakeKey = new string('x', 43);
        private static int checks;

        private static void Require(bool ok)
        {
            ++checks;
            if (!ok) throw new InvalidOperationException("Failed check " + checks);
        }

        private static void Reject(Action attempt)
        {
            try { attempt(); }
            catch (InvalidDataException) { ++checks; return; }
            throw new InvalidOperationException("Accepted invalid input");
        }

        private sealed class FakeServer : HttpMessageHandler
        {
            internal int Count;
            internal int Seconds;
            internal byte[] Expected;
            internal HttpStatusCode Status = HttpStatusCode.OK;
            protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage r, CancellationToken token)
            {
                ++Count;
                bool stop = Expected == null;
                Require(r.Method == HttpMethod.Post);
                Require(r.RequestUri.AbsoluteUri == Url + (stop ? "/share-stop" : "/share-photo"));
                Require(r.Headers.Authorization.ToString() == "Bearer " + FakeKey);
                Require(r.Headers.GetValues("X-Flight-Wall").Single() == "desktop");
                Require(!r.Headers.Contains("Origin") && !r.Headers.Contains("Cookie"));
                if (stop)
                {
                    Require(!r.Headers.Contains("X-Share-Seconds"));
                    Require(r.Content.Headers.ContentType.ToString() == "application/json");
                    Require(await r.Content.ReadAsStringAsync() == "{}");
                }
                else
                {
                    Require(r.Headers.GetValues("X-Share-Seconds").Single() == Seconds.ToString());
                    Require(r.Content.Headers.ContentType.ToString() == "application/octet-stream");
                    Require((await r.Content.ReadAsByteArrayAsync()).SequenceEqual(Expected));
                }
                return new HttpResponseMessage(Status);
            }
        }

        private static void Main()
        {
            foreach (string invalid in new[] { "http://wall.example.invalid/companion",
                "https://someone@wall.example.invalid/companion", Url + "?x=y", Url + "#page",
                Url + "/share-photo", Url + "/../companion" })
                Reject(() => new Pairing(invalid, FakeKey));
            Reject(() => new Pairing(Url, FakeKey + "\nHeader"));
            Reject(() => new Pairing(Url, "short"));
            using (var handler = Pairing.Handler())
                Require(!handler.AllowAutoRedirect && !handler.UseCookies && !handler.UseProxy && !handler.UseDefaultCredentials);

            var pairing = new Pairing(Url + "/", FakeKey);
            string path = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, Guid.NewGuid().ToString("N") + ".test");
            byte[] png;
            try
            {
                pairing.Save(path);
                pairing.Save(path);
                Require(!System.Text.Encoding.ASCII.GetString(File.ReadAllBytes(path)).Contains(FakeKey));
                pairing = Pairing.Load(path);
                Require(pairing.Companion.AbsoluteUri == Url);
                using (var b = new Bitmap(4000, 2000))
                {
                    png = Pictures.Encode(b, true);
                    using (var bytes = new MemoryStream(png))
                    using (var result = Image.FromStream(bytes))
                        Require(result.Width == 3840 && result.Height == 1920 && result.RawFormat.Guid == ImageFormat.Png.Guid);
                    File.WriteAllBytes(path, png);
                    Require(Pictures.FromFile(path)[0] == 137);
                    File.WriteAllBytes(path, Pictures.Encode(b, false));
                    var jpeg = Pictures.FromFile(path);
                    Require(jpeg[0] == 255 && jpeg[1] == 216 && jpeg.Length <= Pictures.MaxBytes);
                }
            }
            finally { if (File.Exists(path)) File.Delete(path); }

            Reject(() => pairing.Request(new byte[0], 120));
            Reject(() => pairing.Request(new byte[Pictures.MaxBytes + 1], 120));
            Reject(() => pairing.Request(png, 60));
            var fake = new FakeServer { Expected = png };
            using (var client = new HttpClient(fake))
            {
                foreach (int seconds in new[] { 30, 120, 300, 0 })
                {
                    fake.Seconds = seconds;
                    Require(pairing.Post(client, png, seconds).GetAwaiter().GetResult() == HttpStatusCode.OK);
                }
                fake.Expected = null;
                Require(pairing.Post(client, null, 120).GetAwaiter().GetResult() == HttpStatusCode.OK);
                fake.Status = HttpStatusCode.Forbidden;
                Require(pairing.Post(client, null, 0).GetAwaiter().GetResult() == HttpStatusCode.Forbidden);
                Require(fake.Count == 6);
            }
            Console.WriteLine("Passed {0} desktop sharing checks without network or clipboard access.", checks);
        }
    }
}
