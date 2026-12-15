using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Net;
using System.Net.Http;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Win32;

namespace FlightWall.Share
{
    internal sealed class HotKey : NativeWindow, IDisposable
    {
        private const int HotKeyId = 0x4657;
        private const int WM_HOTKEY = 0x0312;
        private const uint MOD_ALT = 1, MOD_CONTROL = 2, MOD_NOREPEAT = 0x4000;
        private readonly Action pressed;
        internal readonly bool Registered;

        [DllImport("user32.dll")]
        private static extern bool RegisterHotKey(IntPtr window, int id, uint modifiers, uint key);
        [DllImport("user32.dll")]
        private static extern bool UnregisterHotKey(IntPtr window, int id);

        internal HotKey(Keys key, Action onPress)
        {
            pressed = onPress;
            CreateHandle(new CreateParams { Parent = new IntPtr(-3) }); // message-only window
            Registered = RegisterHotKey(Handle, HotKeyId, MOD_ALT | MOD_CONTROL | MOD_NOREPEAT, (uint)key);
        }

        protected override void WndProc(ref Message message)
        {
            if (message.Msg == WM_HOTKEY && message.WParam.ToInt32() == HotKeyId)
                pressed();
            else base.WndProc(ref message);
        }

        public void Dispose()
        {
            if (Registered) UnregisterHotKey(Handle, HotKeyId);
            DestroyHandle();
        }
    }

    internal sealed class FlightWallShare : ApplicationContext
    {
        private const string Title = "Flight Wall Share";
        private readonly Pairing pairing;
        private readonly HttpClient client = new HttpClient(Pairing.Handler()) { Timeout = TimeSpan.FromSeconds(20) };
        private readonly ContextMenuStrip menu = new ContextMenuStrip();
        private readonly NotifyIcon tray = new NotifyIcon();
        private readonly HotKey hotKey;
        private readonly Icon icon, liveIcon;
        private readonly ToolStripMenuItem area, full, aspect, stop;
        private volatile CancellationTokenSource live;
        private int seconds = 120;
        private bool busy, closing, exitRequested;

        [DllImport("user32.dll")]
        private static extern bool DestroyIcon(IntPtr iconHandle);

        private static Icon MakeIcon(bool sharing)
        {
            using (var image = new Bitmap(64, 64))
            using (var g = Graphics.FromImage(image))
            using (var pen = new Pen(Color.Aqua, 5))
            {
                g.SmoothingMode = SmoothingMode.AntiAlias;
                if (sharing)
                {
                    g.FillEllipse(Brushes.Crimson, 1, 1, 62, 62);
                    g.FillRectangle(Brushes.White, 19, 19, 26, 26);
                }
                else
                {
                    g.FillRectangle(Brushes.MidnightBlue, 4, 8, 56, 42);
                    g.DrawRectangle(pen, 4, 8, 56, 42);
                    g.DrawLine(pen, 21, 58, 43, 58);
                    g.FillPolygon(Brushes.White, new[] { new Point(12, 24), new Point(52, 14),
                        new Point(36, 44), new Point(30, 30) });
                    g.FillEllipse(Brushes.Orange, 12, 35, 9, 9);
                }
                IntPtr handle = image.GetHicon();
                try { return (Icon)Icon.FromHandle(handle).Clone(); }
                finally { DestroyIcon(handle); }
            }
        }

        private FlightWallShare(Pairing config, bool physicalPixels)
        {
            pairing = config;
            icon = MakeIcon(false);
            liveIcon = MakeIcon(true);
            hotKey = new HotKey(Keys.F, () => Share(false, false));
            tray.Icon = icon;
            tray.Text = hotKey.Registered ? Title + "  |  Ctrl+Alt+F" : Title + "  |  Shortcut unavailable";
            area = new ToolStripMenuItem("Live share area…", null, (s, e) => menu.BeginInvoke(new Action(() => StartLive(false))));
            full = new ToolStripMenuItem("Share full screen…", null, (s, e) => menu.BeginInvoke(new Action(() => StartLive(true))));
            aspect = new ToolStripMenuItem("Lock area to 16:9") { CheckOnClick = true };
            stop = new ToolStripMenuItem("Stop showing on TV", null, (s, e) =>
            {
                if (live != null) CancelLive();
                else Share(false, true);
            });
            area.Enabled = full.Enabled = aspect.Enabled = physicalPixels;
            menu.Items.Add(area);
            menu.Items.Add(full);
            menu.Items.Add(aspect);
            menu.Items.Add(new ToolStripSeparator());
            var send = new ToolStripMenuItem("Send clipboard image", null, (s, e) => Share(false, false));
            if (hotKey.Registered) send.ShortcutKeyDisplayString = "Ctrl+Alt+F";
            menu.Items.Add(send);
            menu.Items.Add("Choose photo...", null, (s, e) => Share(true, false));
            var duration = new ToolStripMenuItem("Show for");
            foreach (int value in new[] { 30, 120, 300, 0 })
            {
                var item = new ToolStripMenuItem(Duration(value)) { Checked = seconds == value };
                item.Click += (s, e) =>
                {
                    seconds = value;
                    foreach (ToolStripMenuItem other in duration.DropDownItems) other.Checked = other == item;
                    duration.Text = "Show for  •  " + Duration(seconds);
                };
                duration.DropDownItems.Add(item);
            }
            duration.Text = "Show for  •  " + Duration(seconds);
            menu.Items.Add(duration);
            menu.Items.Add(stop);
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add("Open Companion for live screen", null, (s, e) =>
            {
                try { Process.Start(new ProcessStartInfo(pairing.Companion.AbsoluteUri + "#share-tv") { UseShellExecute = true }); }
                catch (Exception) { Notice("Could not open the default browser.", true); }
            });
            menu.Items.Add("Exit Flight Wall Share", null, (s, e) =>
            {
                if (live == null) ExitThread();
                else { exitRequested = true; CancelLive(); }
            });
            tray.ContextMenuStrip = menu;
            tray.MouseClick += (s, e) =>
            {
                if (e.Button != MouseButtons.Left) return;
                if (live != null) CancelLive();
                else menu.Show(Cursor.Position);
            };
            tray.Visible = true;
            if (!physicalPixels)
                Notice("Live sharing needs per-monitor DPI support. You can still send a photo.", true);
            if (!hotKey.Registered)
                Notice("Ctrl+Alt+F is unavailable. Use Send clipboard image from the tray menu.", true);
        }

        private void CancelLive()
        {
            var session = live;
            if (session == null) return;
            try { session.Cancel(); }
            catch (ObjectDisposedException) { } // A system event may race a completed session.
        }

        private void EnvironmentChanged(object sender, EventArgs args)
        {
            var power = args as PowerModeChangedEventArgs;
            if (power == null || power.Mode == PowerModes.Suspend) CancelLive();
        }

        private void IndicateLive(bool active)
        {
            tray.Icon = active ? liveIcon : icon;
            tray.Text = active ? "LIVE on Flight Wall  |  Click to stop  |  Ctrl+Alt+Esc" :
                hotKey.Registered ? Title + "  |  Ctrl+Alt+F" : Title + "  |  Shortcut unavailable";
            area.Enabled = full.Enabled = aspect.Enabled = !active;
            stop.Text = active ? "LIVE  •  Stop sharing" : "Stop showing on TV";
            stop.ShortcutKeyDisplayString = active ? "Ctrl+Alt+Esc" : "";
        }

        private async void StartLive(bool whole)
        {
            if (closing || busy || live != null) return;
            int duration = seconds;
            bool started = false, failed = false;
            using (var session = new CancellationTokenSource())
            {
                live = session;
                try
                {
                    SystemEvents.SessionSwitch += EnvironmentChanged;
                    SystemEvents.SessionEnding += EnvironmentChanged;
                    SystemEvents.DisplaySettingsChanging += EnvironmentChanged;
                    SystemEvents.DisplaySettingsChanged += EnvironmentChanged;
                    SystemEvents.PowerModeChanged += EnvironmentChanged;
                    Rectangle source;
                    using (var picker = new AreaPicker(whole, aspect.Checked, Duration(duration)))
                    using (session.Token.Register(() => { if (!picker.IsDisposed && picker.Visible) picker.Close(); },
                        useSynchronizationContext: true))
                    {
                        if (session.IsCancellationRequested || picker.ShowDialog() != DialogResult.OK) return;
                        source = picker.Selected;
                    }
                    if (session.IsCancellationRequested) return;
                    using (var shortcut = new HotKey(Keys.Escape, CancelLive))
                    using (var marker = new LiveMarker(CancelLive))
                    {
                        if (!shortcut.Registered)
                        {
                            Notice("Ctrl+Alt+Esc is unavailable. No screen was shared.", true);
                            return;
                        }
                        marker.Present(source);
                        IndicateLive(true);
                        started = true;
                        if (duration != 0) session.CancelAfter(TimeSpan.FromSeconds(duration));
                        // Allow Windows to remove the translucent picker before the first capture.
                        await Task.Delay(160, session.Token);
                        await new LiveSender(pairing, source, duration).RunAsync(session.Token);
                    }
                }
                catch (OperationCanceledException) { failed = !session.IsCancellationRequested; }
                catch (Exception) { failed = true; }
                finally
                {
                    SystemEvents.SessionSwitch -= EnvironmentChanged;
                    SystemEvents.SessionEnding -= EnvironmentChanged;
                    SystemEvents.DisplaySettingsChanging -= EnvironmentChanged;
                    SystemEvents.DisplaySettingsChanged -= EnvironmentChanged;
                    SystemEvents.PowerModeChanged -= EnvironmentChanged;
                    live = null;
                    if (started && !closing) IndicateLive(false);
                    if (exitRequested) ExitThread();
                    else if (failed) Notice("Live sharing ended. Check the display, connection and TV.", true);
                    else if (started) Notice("Live sharing stopped.", false);
                }
            }
        }

        private static string Duration(int length)
        {
            return length == 0 ? "Until dismissed" : length == 30 ? "30 seconds" : (length / 60) + " minutes";
        }

        private void Notice(string message, bool error)
        {
            if (!closing) tray.ShowBalloonTip(3000, Title, message, error ? ToolTipIcon.Warning : ToolTipIcon.Info);
        }

        private static async Task<byte[]> Photo(bool choose)
        {
            if (!choose)
            {
                Image image = null;
                try { image = Clipboard.GetImage(); }
                catch (ExternalException) { } // Another application has the clipboard open.
                if (image != null)
                {
                    using (image) return await Task.Run(() => Pictures.Encode(image, true));
                }
                if (MessageBox.Show("No clipboard image is available. Choose a photo instead?", Title,
                    MessageBoxButtons.YesNo, MessageBoxIcon.Information, MessageBoxDefaultButton.Button2) != DialogResult.Yes)
                    return null;
            }
            using (var picker = new OpenFileDialog
            {
                Title = "Choose one photo to show on Flight Wall",
                Filter = "JPEG or PNG photos|*.jpg;*.jpeg;*.png",
                RestoreDirectory = true, Multiselect = false
            })
            {
                if (picker.ShowDialog() != DialogResult.OK) return null;
                string file = picker.FileName;
                return await Task.Run(() => Pictures.FromFile(file));
            }
        }

        private async void Share(bool choose, bool stop)
        {
            if (closing) return;
            if (live != null) { Notice("Stop live sharing before sending a photo.", true); return; }
            if (busy) { Notice("Another share request is in progress.", true); return; }
            busy = true;
            bool sending = false;
            int duration = seconds;
            try
            {
                byte[] photo = stop ? null : await Photo(choose);
                if (closing || (!stop && photo == null)) return;
                sending = true;
                HttpStatusCode status = await pairing.Post(client, photo, duration);
                if (status == HttpStatusCode.OK)
                    Notice(stop ? "Stopped sharing." : "Sent to Flight Wall. " + Duration(duration) + ".", false);
                else if (status == HttpStatusCode.Unauthorized || status == HttpStatusCode.Forbidden)
                    Notice("Flight Wall denied this request. Check the desktop pairing.", true);
                else
                    Notice("Flight Wall did not accept this request (HTTP " + (int)status + ").", true);
            }
            catch (Exception)
            {
                Notice(sending ? "No confirmation from Flight Wall. Check the connection and TV." :
                    "Could not read this image. Try a smaller JPEG or PNG.", true);
            }
            finally { busy = false; }
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing && !closing)
            {
                closing = true;
                CancelLive();
                hotKey.Dispose();
                client.Dispose();
                tray.Visible = false;
                tray.Dispose();
                menu.Dispose();
                icon.Dispose();
                liveIcon.Dispose();
            }
            base.Dispose(disposing);
        }

        [STAThread]
        private static void Main()
        {
            bool first;
            using (var instance = new Mutex(true, @"Local\FlightWall.ShareTray.v1", out first))
            {
                if (!first) return;
                bool physicalPixels = ShareGeometry.UsePhysicalPixels();
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12;
                Pairing pairing;
                try { pairing = Pairing.Load(Pairing.FileName); }
                catch (Exception)
                {
                    MessageBox.Show("Pair this Windows account with Flight Wall before starting Share.", Title,
                        MessageBoxButtons.OK, MessageBoxIcon.Warning);
                    return;
                }
                using (var tray = new FlightWallShare(pairing, physicalPixels)) Application.Run(tray);
            }
        }
    }
}
