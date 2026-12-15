using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Runtime.InteropServices;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Win32.SafeHandles;

namespace FlightWall.Share
{
    // One active upload and at most one newer, locally encoded frame. No file,
    // clipboard, audio, full-screen staging bitmap or retry queue.
    internal sealed class LiveSender
    {
        private readonly Pairing pairing;
        private readonly Rectangle region;
        private readonly int seconds;
        private readonly Action<Graphics, Rectangle> draw;
        private readonly HttpMessageHandler transport;
        private int framesSent;
        internal int FramesSent { get { return Volatile.Read(ref framesSent); } }

        internal static bool ValidRegion(Rectangle r)
        {
            return r.Width >= 16 && r.Height >= 16 && r.Width <= 16384 && r.Height <= 16384 &&
                (long)r.Width * r.Height <= 40000000 &&
                (long)r.X + r.Width <= Int32.MaxValue && (long)r.Y + r.Height <= Int32.MaxValue;
        }

        internal LiveSender(Pairing pairing, Rectangle region, int seconds)
            : this(pairing, region, seconds, new DesktopRegion(region).Copy) { }

        // Supplying a renderer completely replaces desktop access, including all
        // monitor and session checks. The test transport never opens a socket.
        internal LiveSender(Pairing pairing, Rectangle region, int seconds,
            Action<Graphics, Rectangle> render, HttpMessageHandler handler = null)
        {
            if (pairing == null || render == null || !ValidRegion(region) || !Pairing.ValidDuration(seconds))
                throw new InvalidDataException();
            this.pairing = pairing;
            this.region = region;
            this.seconds = seconds;
            draw = render;
            transport = handler;
        }

        internal Task RunAsync(CancellationToken cancel)
        {
            // GDI objects live on one worker, away from the tray's message pump.
            return Task.Factory.StartNew(() => {
                try { Run(cancel); }
                catch (Exception)
                {
                    cancel.ThrowIfCancellationRequested();
                    throw new IOException("Live sharing ended. Check the selected display and TV connection.");
                }
            }, cancel, TaskCreationOptions.LongRunning, TaskScheduler.Default);
        }

        [DataContract]
        private sealed class Started
        {
            [DataMember(Name = "id", IsRequired = true)] public string Id { get; set; }
            [DataMember(Name = "kind", IsRequired = true)] public string Kind { get; set; }
        }

        private string Start(HttpClient client, CancellationToken cancel)
        {
            using (var request = pairing.StartLive(seconds))
            using (var response = client.SendAsync(request, cancel).GetAwaiter().GetResult())
            {
                if (response.StatusCode != HttpStatusCode.OK || response.Content == null)
                    throw new InvalidDataException();
                using (var stream = response.Content.ReadAsStreamAsync().GetAwaiter().GetResult())
                {
                    var info = (Started)new DataContractJsonSerializer(typeof(Started)).ReadObject(stream);
                    if (info == null || info.Kind != "live" || !Pairing.ValidShareId(info.Id))
                        throw new InvalidDataException();
                    return info.Id;
                }
            }
        }

        private async Task<int> Upload(HttpClient client, string id, MemoryStream image, CancellationToken cancel)
        {
            var elapsed = Stopwatch.StartNew();
            using (var request = pairing.Frame(id, image.GetBuffer(), (int)image.Length))
            // The default buffered completion drains the small response before
            // reusing the connection. The client caps all responses at 4 KiB.
            using (var response = await client.SendAsync(request, cancel).ConfigureAwait(false))
            {
                if (response.StatusCode == HttpStatusCode.Conflict) return -2;
                if ((int)response.StatusCode == 429) return -1;
                if (response.StatusCode != HttpStatusCode.OK) throw new IOException();
                Interlocked.Increment(ref framesSent);
                return (int)elapsed.ElapsedMilliseconds;
            }
        }

        private void Run(CancellationToken cancel)
        {
            cancel.ThrowIfCancellationRequested();
            if (transport == null)
            {
                var endpoint = ServicePointManager.FindServicePoint(pairing.Companion, null);
                endpoint.Expect100Continue = false;
                endpoint.UseNagleAlgorithm = false;
            }
            using (var client = new HttpClient(transport ?? Pairing.Handler()) {
                Timeout = TimeSpan.FromSeconds(5), MaxResponseContentBufferSize = 4096 })
            using (var codec = new FrameEncoder(region.Size))
            using (var clock = new FrameClock(cancel))
            {
                string id = Start(client, cancel);
                try { Pump(client, id, codec, clock, cancel); }
                finally
                {
                    // Never send the unqualified Stop command. A later phone
                    // share may already have replaced this exact stream.
                    using (var deadline = new CancellationTokenSource(3000))
                    using (var request = pairing.StopLive(id))
                    using (var result = client.SendAsync(request, deadline.Token).GetAwaiter().GetResult())
                        result.EnsureSuccessStatusCode();
                }
            }
        }

        private void Pump(HttpClient client, string id, FrameEncoder codec, FrameClock clock, CancellationToken cancel)
        {
            const double period = 1000.0 / 30;
            var timer = Stopwatch.StartNew();
            double next = 0, limit = seconds == 0 ? Double.PositiveInfinity : seconds * 1000.0;
            Task<int> sending = null;
            int level = 0, frames = 0, rejected = 0;
            double cost = 0;
            try
            {
                while (true)
                {
                    clock.Wait(timer, Math.Min(limit, next));
                    double now = timer.Elapsed.TotalMilliseconds;
                    if (now >= limit) break;
                    next = Math.Max(next + period, now + period * .75);
                    // Do not acquire another frame after a negative reply.
                    bool alreadyEnded = sending != null && sending.IsCompleted &&
                        sending.GetAwaiter().GetResult() < 0;
                    MemoryStream jpeg = alreadyEnded ? null : codec.Encode(draw, region, level);
                    double encoding = timer.Elapsed.TotalMilliseconds - now;
                    if (sending != null)
                    {
                        int ms = sending.GetAwaiter().GetResult();
                        sending = null;
                        if (ms == -2) return; // dismissed on the TV, expired or superseded
                        if (ms == -1)
                        {
                            if (++rejected > 6) throw new IOException();
                            next = timer.Elapsed.TotalMilliseconds + Math.Min(800, 70 << rejected);
                            continue;
                        }
                        rejected = 0;
                        // Reduce detail when encoding or transfer cannot sustain
                        // 25 fps. Require spare capacity before stepping back up.
                        cost += Math.Max(ms, encoding);
                        if (++frames >= 15)
                        {
                            if (cost / frames > 40 && level < 3) level++;
                            else if (cost / frames < 19 && level > 0) level--;
                            cost = 0;
                            frames = 0;
                        }
                    }
                    cancel.ThrowIfCancellationRequested();
                    double finished = timer.Elapsed.TotalMilliseconds;
                    if (finished >= limit) break;
                    if (finished - now > encoding + 100) continue; // network recovered, capture fresh pixels
                    sending = Upload(client, id, jpeg, cancel);
                }
            }
            finally
            {
                if (sending != null)
                {
                    client.CancelPendingRequests();
                    try { sending.GetAwaiter().GetResult(); }
                    catch (OperationCanceledException) { }
                }
            }
        }

        private sealed class FrameEncoder : IDisposable
        {
            private static readonly ImageCodecInfo Jpeg =
                Array.Find(ImageCodecInfo.GetImageEncoders(), x => x.FormatID == ImageFormat.Jpeg.Guid);
            private static readonly int[] Edges = { 1920, 1600, 1280, 960 };
            private static readonly int[] Quality = { 82, 78, 73, 65 };
            private readonly MemoryStream[] streams = { new MemoryStream(Pairing.MaxFrameBytes), new MemoryStream(Pairing.MaxFrameBytes) };
            private readonly Bitmap original;
            private Bitmap smaller;
            private int bank;

            internal FrameEncoder(Size size)
            {
                original = new Bitmap(size.Width, size.Height, PixelFormat.Format32bppRgb);
            }

            internal MemoryStream Encode(Action<Graphics, Rectangle> capture, Rectangle region, int level)
            {
                using (var g = Graphics.FromImage(original)) capture(g, region);
                double edge = Edges[level];
                double factor = Math.Min(1.0, Math.Min(edge / Math.Max(region.Width, region.Height),
                                                       (edge * 9 / 16) / Math.Min(region.Width, region.Height)));
                Bitmap image = original;
                if (factor < 1)
                {
                    int width = Math.Max(1, (int)Math.Round(region.Width * factor));
                    int height = Math.Max(1, (int)Math.Round(region.Height * factor));
                    if (smaller == null || smaller.Width != width || smaller.Height != height)
                    {
                        if (smaller != null) smaller.Dispose();
                        smaller = new Bitmap(width, height, PixelFormat.Format32bppRgb);
                    }
                    using (var g = Graphics.FromImage(smaller))
                    {
                        g.CompositingMode = CompositingMode.SourceCopy;
                        g.InterpolationMode = InterpolationMode.Bilinear;
                        g.PixelOffsetMode = PixelOffsetMode.Half;
                        g.DrawImage(original, new Rectangle(0, 0, width, height),
                                    0, 0, region.Width, region.Height, GraphicsUnit.Pixel);
                    }
                    image = smaller;
                }
                MemoryStream output = streams[bank ^= 1];
                for (int quality = Quality[level]; quality >= 20; quality -= 20)
                {
                    output.SetLength(0);
                    using (var settings = new EncoderParameters(1))
                    {
                        settings.Param[0] = new EncoderParameter(System.Drawing.Imaging.Encoder.Quality, (long)quality);
                        image.Save(output, Jpeg, settings);
                    }
                    if (output.Length > 0 && output.Length <= Pairing.MaxFrameBytes) return output;
                }
                throw new InvalidDataException();
            }

            public void Dispose()
            {
                if (smaller != null) smaller.Dispose();
                original.Dispose();
                foreach (var stream in streams)
                {
                    Array.Clear(stream.GetBuffer(), 0, stream.Capacity);
                    stream.Dispose();
                }
            }
        }

        // A per-session waitable timer avoids system-wide timeBeginPeriod,
        // busy spinning, and a 15.6 ms Sleep rounding penalty on every frame.
        private sealed class FrameClock : WaitHandle
        {
            [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
            private static extern SafeWaitHandle CreateWaitableTimerEx(IntPtr attrs, string name, uint flags, uint access);
            [DllImport("kernel32.dll")]
            private static extern bool SetWaitableTimer(SafeWaitHandle timer, ref long due, int period,
                                                       IntPtr routine, IntPtr arg, bool resume);
            private readonly CancellationToken token;
            private readonly WaitHandle[] handles;

            internal FrameClock(CancellationToken cancel)
            {
                token = cancel;
                SafeWaitHandle = CreateWaitableTimerEx(IntPtr.Zero, null, 2, 0x100002);
                handles = new WaitHandle[] { token.WaitHandle, this };
            }

            internal void Wait(Stopwatch timer, double due)
            {
                double delay = due - timer.Elapsed.TotalMilliseconds;
                if (delay > 0)
                {
                    long relative = -Math.Max(1L, (long)(delay * 10000));
                    if (!SafeWaitHandle.IsInvalid && SetWaitableTimer(SafeWaitHandle, ref relative, 0, IntPtr.Zero, IntPtr.Zero, false))
                        WaitAny(handles);
                    else token.WaitHandle.WaitOne((int)Math.Ceiling(delay));
                }
                token.ThrowIfCancellationRequested();
            }
        }

        private sealed class DesktopRegion
        {
            [StructLayout(LayoutKind.Sequential)]
            private struct Bounds { internal int Left, Top, Right, Bottom; }
            [StructLayout(LayoutKind.Sequential)]
            private struct MonitorInfo { internal int Size; internal Bounds Area, Work; internal uint Flags; }
            [DllImport("user32.dll")] private static extern IntPtr MonitorFromRect(ref Bounds region, uint flags);
            [DllImport("user32.dll", CharSet = CharSet.Unicode)]
            private static extern bool GetMonitorInfo(IntPtr monitor, ref MonitorInfo info);
            [DllImport("user32.dll")] private static extern IntPtr OpenInputDesktop(uint flags, bool inherit, uint access);
            [DllImport("user32.dll", CharSet = CharSet.Unicode)]
            private static extern bool GetUserObjectInformation(IntPtr desktop, int index, StringBuilder name, int bytes, out int needed);
            [DllImport("user32.dll")] private static extern bool CloseDesktop(IntPtr desktop);
            private readonly IntPtr monitor;
            private readonly Bounds original;

            internal DesktopRegion(Rectangle region)
            {
                if (!ValidRegion(region)) throw new InvalidDataException();
                var box = new Bounds { Left = region.Left, Top = region.Top, Right = region.Right, Bottom = region.Bottom };
                monitor = MonitorFromRect(ref box, 0);
                original = Area();
                if (box.Left < original.Left || box.Top < original.Top ||
                    box.Right > original.Right || box.Bottom > original.Bottom) throw new InvalidDataException();
            }

            private Bounds Area()
            {
                var info = new MonitorInfo { Size = Marshal.SizeOf(typeof(MonitorInfo)) };
                if (monitor == IntPtr.Zero || !GetMonitorInfo(monitor, ref info)) throw new InvalidOperationException();
                return info.Area;
            }

            private void Check()
            {
                Bounds now = Area();
                if (now.Left != original.Left || now.Top != original.Top ||
                    now.Right != original.Right || now.Bottom != original.Bottom) throw new InvalidOperationException();
                // Reject Winlogon, secure prompts and desktop switches. The tray
                // also cancels independently on lock, suspend and monitor changes.
                IntPtr input = OpenInputDesktop(0, false, 1);
                if (input == IntPtr.Zero) throw new InvalidOperationException();
                try
                {
                    var name = new StringBuilder(64);
                    int needed;
                    if (!GetUserObjectInformation(input, 2, name, 128, out needed) ||
                        !String.Equals(name.ToString(), "Default", StringComparison.OrdinalIgnoreCase))
                        throw new InvalidOperationException();
                }
                finally { CloseDesktop(input); }
            }

            internal void Copy(Graphics g, Rectangle region)
            {
                Check();
                g.CopyFromScreen(region.Location, Point.Empty, region.Size, CopyPixelOperation.SourceCopy);
                Check();
            }
        }
    }
}
