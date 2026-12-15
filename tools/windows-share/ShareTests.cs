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

        private static void Geometry()
        {
            var monitor = new Rectangle(-1920, -200, 1920, 1080);
            var start = new Point(-900, 320);
            Require(ShareGeometry.Selection(monitor, start, start, false).IsEmpty);
            Require(ShareGeometry.Selection(monitor, new Point(0, 300), start, false).IsEmpty);
            Require(ShareGeometry.Selection(monitor, start, new Point(-890, 400), true).IsEmpty);
            Require(ShareGeometry.Selection(monitor, start, new Point(200, 1000), false) ==
                new Rectangle(-900, 320, 900, 560));
            foreach (int x in new[] { -2400, -1157, -665, 370 })
            foreach (int y in new[] { -900, 215, 744, 1300 })
            {
                var point = new Point(x, y);
                var raw = ShareGeometry.Selection(monitor, start, point, false);
                var wide = ShareGeometry.Selection(monitor, start, point, true);
                Require(monitor.Contains(raw) && raw.Contains(wide));
                Require(wide.Width * 9 == wide.Height * 16 && wide.Width >= 16);
                Require((x < start.X ? wide.Right : wide.Left) == start.X);
                Require((y < start.Y ? wide.Bottom : wide.Top) == start.Y);
                var badge = ShareGeometry.Badge(monitor, wide);
                Require(!badge.IsEmpty && monitor.Contains(badge) && !badge.IntersectsWith(wide));
            }
            Require(ShareGeometry.Badge(monitor, monitor).IsEmpty);
            Require(!LiveSender.ValidRegion(Rectangle.Empty));
            Require(!LiveSender.ValidRegion(new Rectangle(1, 1, 16, 15)));
            Require(!LiveSender.ValidRegion(new Rectangle(0, 0, 16385, 1024)));
            Require(!LiveSender.ValidRegion(new Rectangle(0, 0, 8192, 8192)));
            Require(!LiveSender.ValidRegion(new Rectangle(Int32.MaxValue, 0, 50, 50)));
            Require(LiveSender.ValidRegion(monitor));
            Require(LiveSender.ValidRegion(new Rectangle(0, 0, 7680, 4320)));
        }

        private sealed class FakeLive : HttpMessageHandler
        {
            internal const string Id = "abcdef0123456789abcdef0123456789";
            internal int Starts, Frames, Stops, Seconds, Delay;
            internal int Final = 3;
            internal bool FastAck;
            internal bool Throttle, Malformed, Slowed;
            internal Size Expected;
            internal CancellationTokenSource Interrupt;
            private int active;

            protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage r, CancellationToken token)
            {
                Require(r.Method == HttpMethod.Post && r.Headers.ExpectContinue == false);
                Require(!r.Headers.Contains("Cookie") && !r.Headers.Contains("Origin"));
                Require(r.Headers.Authorization.ToString() == "Bearer " + FakeKey);
                Require(r.Headers.GetValues("X-Flight-Wall").Single() == "desktop");
                string path = r.RequestUri.AbsoluteUri;
                Require(!r.Headers.Contains("X-Share-Seconds"));
                if (path == Url + "/share-frame")
                {
                    ++Frames;
                    Require(Interlocked.Increment(ref active) == 1);
                    Require(r.Headers.GetValues("X-Share-ID").Single() == Id);
                    Require(r.Content.Headers.ContentType.ToString() == "application/octet-stream");
                    if (Interrupt != null)
                    {
                        Interrupt.Cancel();
                        token.ThrowIfCancellationRequested();
                    }
                    if (Delay != 0) await Task.Delay(Delay, token);
                    byte[] image = await r.Content.ReadAsByteArrayAsync();
                    Require(image.Length <= Pairing.MaxFrameBytes && image[0] == 255 && image[1] == 216);
                    if (!FastAck || Frames == 1)
                    {
                        using (var bytes = new MemoryStream(image))
                        using (var bitmap = new Bitmap(bytes))
                        {
                            if (bitmap.Width < Expected.Width) Slowed = true;
                            if (Frames == 1) Require(bitmap.Size == Expected);
                            Require(bitmap.Width <= Expected.Width && bitmap.Height <= Expected.Height);
                            Require(bitmap.GetPixel(0, 0).B > 150);
                        }
                    }
                    Interlocked.Decrement(ref active);
                    if (Throttle && Frames == 1) return new HttpResponseMessage((HttpStatusCode)429);
                    if (Frames == Final) return new HttpResponseMessage(HttpStatusCode.Conflict);
                }
                else
                {
                    Require(!r.Headers.Contains("X-Share-ID"));
                    Require(r.Content.Headers.ContentType.ToString() == "application/json");
                    string body = await r.Content.ReadAsStringAsync();
                    if (path == Url + "/share-live")
                    {
                        ++Starts;
                        Require(body == "{\"seconds\":" + Seconds + "}");
                        return new HttpResponseMessage(HttpStatusCode.OK) {
                            Content = new StringContent("{\"kind\":\"live\",\"until\":null,\"id\":\"" +
                                (Malformed ? "bad" : Id) + "\"}") };
                    }
                    Require(path == Url + "/share-stop");
                    Require(body == "{\"id\":\"" + Id + "\"}");
                    Require(!token.IsCancellationRequested);
                    ++Stops;
                }
                return new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent("{\"ok\":true}") };
            }
        }

        private static void Live(Pairing pairing)
        {
            var area = new Rectangle(-1700, 80, 960, 540);
            Reject(() => pairing.StartLive(50));
            Reject(() => pairing.StopLive(FakeLive.Id + "x"));
            Reject(() => pairing.Frame(FakeLive.Id, new byte[2], 3));
            Reject(() => pairing.Frame(FakeLive.Id, new byte[Pairing.MaxFrameBytes + 1], Pairing.MaxFrameBytes + 1));
            Reject(() => new LiveSender(pairing, area, 120, null));
            foreach (bool vertical in new[] { false, true })
            {
                var size = vertical ? new Size(1200, 2400) : new Size(2400, 1200);
                var rect = new Rectangle(new Point(-3000, -100), size);
                var server = new FakeLive { Seconds = 120, Throttle = true,
                    Expected = vertical ? new Size(960, 1920) : new Size(1920, 960) };
                var sender = new LiveSender(pairing, rect, 120, (g, r) => {
                    if (r != rect || g.VisibleClipBounds.Size != rect.Size) throw new InvalidDataException();
                    g.Clear(Color.DodgerBlue);
                }, server);
                sender.RunAsync(CancellationToken.None).GetAwaiter().GetResult();
                Require(server.Starts == 1 && server.Frames == 3 && server.Stops == 1 && sender.FramesSent == 1);
            }
            var slow = new FakeLive { Expected = new Size(1920, 1080), Delay = 48, Final = 18 };
            var normal = new LiveSender(pairing, new Rectangle(0, 0, 1920, 1080), 0,
                (g, r) => g.Clear(Color.DodgerBlue), slow);
            normal.RunAsync(CancellationToken.None).GetAwaiter().GetResult();
            Require(slow.Slowed && normal.FramesSent == 17 && slow.Stops == 1);
            var quick = new FakeLive { Seconds = 30, Expected = new Size(1920, 1080), Final = 31, FastAck = true };
            var paced = new LiveSender(pairing, new Rectangle(0, 0, 1920, 1080), 30,
                (g, r) => {
                    g.Clear(Color.DodgerBlue);
                    g.FillRectangle(Brushes.Navy, 20 + quick.Frames * 10, 25, 800, 800);
                }, quick);
            var elapsed = System.Diagnostics.Stopwatch.StartNew();
            paced.RunAsync(CancellationToken.None).GetAwaiter().GetResult();
            Require(quick.Starts == 1 && paced.FramesSent == 30 && quick.Stops == 1);
            Require(elapsed.ElapsedMilliseconds >= 975);
            Console.WriteLine("Synthetic 1080p sender with mock replies: {0} accepted frames in {1} ms.",
                paced.FramesSent, elapsed.ElapsedMilliseconds);
            var invalid = new FakeLive { Malformed = true };
            int captures = 0;
            try
            {
                new LiveSender(pairing, area, 0, (g, r) => ++captures, invalid)
                    .RunAsync(CancellationToken.None).GetAwaiter().GetResult();
                throw new InvalidOperationException();
            }
            catch (IOException) { Require(captures == 0 && invalid.Starts == 1 && invalid.Stops == 0); }
            using (var cancel = new CancellationTokenSource())
            {
                var interrupt = new FakeLive { Seconds = 300, Interrupt = cancel };
                var sender = new LiveSender(pairing, area, 300, (g, r) => g.Clear(Color.Blue), interrupt);
                try
                {
                    sender.RunAsync(cancel.Token).GetAwaiter().GetResult();
                    throw new InvalidOperationException();
                }
                catch (OperationCanceledException)
                {
                    Require(interrupt.Frames == 1 && interrupt.Stops == 1 && sender.FramesSent == 0);
                }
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
            Geometry();
            Live(pairing);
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
