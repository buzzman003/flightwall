using System;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace FlightWall.Share
{
    internal static class ShareGeometry
    {
        [DllImport("user32.dll")]
        private static extern bool SetProcessDpiAwarenessContext(IntPtr context);
        [DllImport("shcore.dll")]
        private static extern int SetProcessDpiAwareness(int awareness);

        // Call before creating any UI. Never send DPI-virtualized coordinates to screen capture.
        internal static bool UsePhysicalPixels()
        {
            try { if (SetProcessDpiAwarenessContext(new IntPtr(-4))) return true; }
            catch (EntryPointNotFoundException) { }
            try { return SetProcessDpiAwareness(2) == 0; }
            catch (EntryPointNotFoundException) { return false; }
            catch (DllNotFoundException) { return false; }
        }

        private static int Clamp(int value, int min, int max)
        {
            return Math.Max(min, Math.Min(max, value));
        }

        internal static Rectangle Selection(Rectangle display, Point anchor, Point end, bool wide)
        {
            if (!display.Contains(anchor)) return Rectangle.Empty;
            int x = Clamp(end.X, display.Left, display.Right) - anchor.X;
            int y = Clamp(end.Y, display.Top, display.Bottom) - anchor.Y;
            if (wide)
            {
                // Shrink toward the anchor, never add pixels outside the selected rectangle.
                int units = Math.Min(Math.Abs(x) / 16, Math.Abs(y) / 9);
                x = Math.Sign(x) * units * 16;
                y = Math.Sign(y) * units * 9;
            }
            if (x == 0 || y == 0) return Rectangle.Empty;
            return new Rectangle(anchor.X + Math.Min(0, x), anchor.Y + Math.Min(0, y), Math.Abs(x), Math.Abs(y));
        }

        internal static Rectangle Badge(Rectangle display, Rectangle selection)
        {
            const int width = 206, height = 36, gap = 5;
            if (display.Width < width || display.Height < height) return Rectangle.Empty;
            int x = Clamp(selection.Left, display.Left, display.Right - width);
            int y = Clamp(selection.Top, display.Top, display.Bottom - height);
            foreach (Point point in new[] {
                new Point(x, selection.Top - height - gap), new Point(x, selection.Bottom + gap),
                new Point(selection.Right + gap, y), new Point(selection.Left - width - gap, y),
                new Point(display.Left + gap, display.Top + gap) })
            {
                Rectangle candidate = new Rectangle(point, new Size(width, height));
                if (display.Contains(candidate) && !candidate.IntersectsWith(selection)) return candidate;
            }
            return Rectangle.Empty;
        }
    }

    // A translucent drawing surface, not a screenshot. Never snapshot the desktop to select a region.
    internal sealed class AreaPicker : Form
    {
        private readonly bool whole, wide;
        private readonly string duration;
        private readonly Rectangle desktop;
        private readonly Screen[] screens;
        private Point anchor;
        private bool dragging;
        private Rectangle monitor, selection, button;
        internal Rectangle Selected { get { return selection; } }

        internal AreaPicker(bool fullScreen, bool lockAspect, string time)
        {
            whole = fullScreen;
            wide = lockAspect;
            duration = time;
            desktop = SystemInformation.VirtualScreen;
            screens = Screen.AllScreens;
            Text = "Choose what to share";
            AutoScaleMode = AutoScaleMode.None;
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.Manual;
            ShowInTaskbar = false;
            DoubleBuffered = true;
            TopMost = true;
            BackColor = Color.FromArgb(8, 19, 36);
            Opacity = 0.69;
            Bounds = desktop;
            Cursor = whole ? Cursors.Hand : Cursors.Cross;
        }

        protected override void OnShown(EventArgs e)
        {
            base.OnShown(e);
            Bounds = desktop;
            if (RectangleToScreen(ClientRectangle) != desktop) DialogResult = DialogResult.Cancel;
            else Activate();
        }

        protected override void OnDeactivate(EventArgs e)
        {
            if (Visible && DialogResult == DialogResult.None) DialogResult = DialogResult.Cancel;
            base.OnDeactivate(e);
        }

        private void Confirm()
        {
            if (!dragging && monitor.Contains(selection) && LiveSender.ValidRegion(selection) &&
                RectangleToScreen(ClientRectangle) == desktop)
                DialogResult = DialogResult.OK;
        }

        protected override void OnKeyDown(KeyEventArgs e)
        {
            if (e.KeyCode == Keys.Escape) DialogResult = DialogResult.Cancel;
            else if (e.KeyCode == Keys.Enter) Confirm();
            else base.OnKeyDown(e);
        }

        protected override void OnMouseDown(MouseEventArgs e)
        {
            if (e.Button == MouseButtons.Right) { DialogResult = DialogResult.Cancel; return; }
            if (e.Button != MouseButtons.Left) return;
            if (button.Contains(e.Location)) { Confirm(); return; }
            Point point = PointToScreen(e.Location);
            foreach (Screen screen in screens)
                if (screen.Bounds.Contains(point))
                {
                    anchor = point;
                    monitor = screen.Bounds;
                    selection = whole ? monitor : Rectangle.Empty;
                    dragging = !whole;
                    Capture = dragging;
                    button = Rectangle.Empty;
                    Invalidate();
                    return;
                }
        }

        protected override void OnMouseMove(MouseEventArgs e)
        {
            if (dragging)
            {
                selection = ShareGeometry.Selection(monitor, anchor, PointToScreen(e.Location), wide);
                Invalidate();
            }
            Cursor = whole || button.Contains(e.Location) ? Cursors.Hand : Cursors.Cross;
        }

        protected override void OnMouseUp(MouseEventArgs e)
        {
            if (!dragging || e.Button != MouseButtons.Left) return;
            selection = ShareGeometry.Selection(monitor, anchor, PointToScreen(e.Location), wide);
            dragging = Capture = false;
            Invalidate();
        }

        private Rectangle Local(Rectangle bounds)
        {
            bounds.Offset(-desktop.Left, -desktop.Top);
            return bounds;
        }

        private void Label(Graphics g, string text, Rectangle box, bool action)
        {
            using (var font = new Font("Segoe UI", 16, FontStyle.Bold, GraphicsUnit.Pixel))
            {
                g.FillRectangle(action ? Brushes.Teal : Brushes.Black, box);
                TextRenderer.DrawText(g, text, font, box, Color.White, TextFormatFlags.HorizontalCenter |
                    TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine | TextFormatFlags.EndEllipsis);
            }
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            button = Rectangle.Empty;
            if (!selection.IsEmpty)
            {
                Rectangle area = Local(selection);
                g.FillRectangle(Brushes.SteelBlue, area);
                using (var pen = new Pen(Color.Aqua, 3)) g.DrawRectangle(pen, Rectangle.Inflate(area, 2, 2));
            }
            int index = 0;
            foreach (Screen screen in screens)
            {
                Rectangle bounds = Local(screen.Bounds);
                int width = Math.Min(bounds.Width, 740);
                Rectangle message = new Rectangle(bounds.Left + (bounds.Width - width) / 2, bounds.Top + 24, width, 38);
                string prompt = whole ? "Click to choose display " + (++index) :
                    "Drag an area on this display" + (wide ? "  ·  16:9" : "");
                if (screen.Bounds == monitor)
                {
                    if (!selection.IsEmpty)
                        prompt = selection.Width + " × " + selection.Height + " px  ·  " + duration;
                    if (!dragging && LiveSender.ValidRegion(selection))
                    {
                        button = new Rectangle(message.Left + (width - 242) / 2, message.Bottom + 4, 242, 40);
                        Label(g, "Share on TV   [Enter]", button, true);
                        prompt += "  ·  Ctrl+Alt+Esc to stop";
                    }
                    else if (!dragging) prompt = "Choose a different area or display";
                }
                Label(g, prompt + "  ·  Esc to cancel", message, false);
            }
        }
    }

    // A cut-out window. Its entire interior, including the source's edge pixels, is absent.
    internal sealed class LiveMarker : Form
    {
        private readonly Action stop;
        private Rectangle badge;
        protected override bool ShowWithoutActivation { get { return true; } }
        protected override CreateParams CreateParams
        {
            get
            {
                var cp = base.CreateParams;
                cp.ExStyle |= 0x08000000 | 0x00000080; // WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
                return cp;
            }
        }

        internal LiveMarker(Action stopSharing)
        {
            stop = stopSharing;
            AutoScaleMode = AutoScaleMode.None;
            StartPosition = FormStartPosition.Manual;
            FormBorderStyle = FormBorderStyle.None;
            TopMost = true;
            ShowInTaskbar = false;
            BackColor = Color.FromArgb(199, 29, 55);
            Cursor = Cursors.Hand;
        }

        internal void Present(Rectangle source)
        {
            Rectangle display = Screen.FromRectangle(source).Bounds;
            if (!display.Contains(source)) throw new InvalidOperationException();
            Rectangle rim = Rectangle.Intersect(display, Rectangle.Inflate(source, 3, 3));
            badge = ShareGeometry.Badge(display, source);
            if (badge.IsEmpty)
                foreach (Screen screen in Screen.AllScreens)
                {
                    badge = ShareGeometry.Badge(screen.Bounds, source);
                    if (!badge.IsEmpty) break;
                }
            // Full display with no spare desktop space uses the red tray indicator and stop shortcut.
            if (rim == source && badge.IsEmpty) return;
            Rectangle box = rim == source ? badge : badge.IsEmpty ? rim : Rectangle.Union(rim, badge);
            Bounds = box;
            rim.Offset(-box.X, -box.Y);
            if (!badge.IsEmpty) badge.Offset(-box.X, -box.Y);
            source.Offset(-box.X, -box.Y);
            var mask = new Region(rim);
            if (!badge.IsEmpty) mask.Union(badge);
            mask.Exclude(source);
            Region = mask;
            Show();
            if (RectangleToScreen(ClientRectangle) != box) throw new InvalidOperationException();
        }

        protected override void OnMouseDown(MouseEventArgs e)
        {
            if (e.Button == MouseButtons.Left) stop();
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            if (badge.IsEmpty) return;
            using (var font = new Font("Segoe UI", 15, FontStyle.Bold, GraphicsUnit.Pixel))
                TextRenderer.DrawText(e.Graphics, "●  LIVE     ■  Stop sharing", font, badge,
                    Color.White, TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
        }
    }
}
