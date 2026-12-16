using System.Drawing.Drawing2D;
using Magna.HmiSim.Client;

namespace Magna.HmiSim.Desktop;

/// <summary>What a widget needs from the main form: fire-and-forget commands to the engine.</summary>
interface ICommandSink
{
    void Send(string cmd, object args);
    void Set(string signal, double value) => Send("set", new { signal, value });
    void SetMany(Dictionary<string, double> values) => Send("set", new { values });
}

/// <summary>One driver control (button, knob, pedal ...) bound to a signal.</summary>
abstract class ControlWidget
{
    protected ControlWidget(ControlDef def, SignalDef sig, ICommandSink sink)
    {
        Def = def;
        Sig = sig;
        Sink = sink;
    }

    public ControlDef Def { get; }
    public SignalDef Sig { get; }
    protected ICommandSink Sink { get; }
    public abstract Control Root { get; }

    /// <summary>Refreshes the widget from the current values. Called on the UI thread.</summary>
    public abstract void Update(IReadOnlyDictionary<string, double> values);

    /// <summary>Keyboard shortcut handling; returns true when handled.</summary>
    public virtual bool Key(bool down) => false;

    protected double On => Def.OnValue ?? 1;
    protected double Off => Def.OffValue ?? 0;

    protected static double Get(IReadOnlyDictionary<string, double> v, string name, double fallback = 0)
        => v.TryGetValue(name, out var x) ? x : fallback;

    public static ControlWidget Create(ControlDef c, HmiModel model, ICommandSink sink)
    {
        var s = model.Signal(c.Signal) ?? throw new InvalidOperationException($"control {c.Name}: unknown signal {c.Signal}");
        return c.Type switch
        {
            "button" => new ButtonWidget(c, s, sink),
            "toggle" => new ToggleWidget(c, s, sink),
            "selector" => new SelectorWidget(c, s, sink),
            "slider" => new SliderWidget(c, s, sink),
            "rotary" => new RotaryWidget(c, s, model, sink),
            "touch" => new TouchWidget(c, s, model, sink),
            _ => new NumberWidget(c, s, sink),
        };
    }

    protected static Label Caption(string text) => new()
    {
        Text = text,
        AutoSize = true,
        ForeColor = Theme.Muted,
        Font = Theme.Body,
        Margin = new Padding(3, 6, 3, 0),
    };
}

/// <summary>Momentary push button: the signal is "on" while the mouse button or key is held.</summary>
sealed class ButtonWidget : ControlWidget
{
    readonly Button _b;
    bool _held;

    public ButtonWidget(ControlDef c, SignalDef s, ICommandSink sink) : base(c, s, sink)
    {
        _b = new Button
        {
            Text = c.DisplayName + (string.IsNullOrEmpty(c.Shortcut) ? "" : $"  [{c.Shortcut}]"),
            Width = 112,
            Height = 36,
            Font = Theme.Bold,
            Margin = new Padding(3),
        };
        _b.MouseDown += (_, e) => { if (e.Button == MouseButtons.Left) Down(); };
        _b.MouseUp += (_, _) => Up();
        _b.MouseCaptureChanged += (_, _) => Up();
        _b.KeyDown += (_, e) => { if (e.KeyCode == Keys.Space) Down(); };
        _b.KeyUp += (_, e) => { if (e.KeyCode == Keys.Space) Up(); };
        new ToolTip().SetToolTip(_b, $"{s.Name} · hold to press");
    }

    public override Control Root => _b;

    void Down()
    {
        if (_held) return;
        _held = true;
        Sink.Set(Sig.Name, On);
    }

    void Up()
    {
        if (!_held) return;
        _held = false;
        Sink.Set(Sig.Name, Off);
    }

    public override void Update(IReadOnlyDictionary<string, double> v)
    {
        bool lit = Math.Abs(Get(v, Sig.Name, Off) - Off) > 1e-9;
        _b.BackColor = lit ? Theme.Accent : Theme.Card;
        _b.ForeColor = lit ? Theme.AccentText : Theme.Text;
    }

    public override bool Key(bool down)
    {
        if (down) Down(); else Up();
        return true;
    }
}

/// <summary>Two-state latching switch.</summary>
sealed class ToggleWidget : ControlWidget
{
    readonly CheckBox _cb;
    readonly FlowLayoutPanel _root;
    readonly double _on, _off;
    bool _updating;

    public ToggleWidget(ControlDef c, SignalDef s, ICommandSink sink) : base(c, s, sink)
    {
        var e = s.EnumEntries;
        _off = e.Count == 2 ? e[0].Value : Off;
        _on = e.Count == 2 ? e[1].Value : On;
        _cb = new CheckBox
        {
            Appearance = Appearance.Button,
            Width = 112,
            Height = 32,
            TextAlign = ContentAlignment.MiddleCenter,
            Font = Theme.Bold,
        };
        _cb.CheckedChanged += (_, _) => { if (!_updating) Sink.Set(Sig.Name, _cb.Checked ? _on : _off); };
        _root = new FlowLayoutPanel { FlowDirection = FlowDirection.TopDown, AutoSize = true, WrapContents = false };
        _root.Controls.Add(Caption(c.DisplayName));
        _root.Controls.Add(_cb);
    }

    public override Control Root => _root;

    public override void Update(IReadOnlyDictionary<string, double> v)
    {
        double x = Get(v, Sig.Name, _off);
        _updating = true;
        _cb.Checked = Math.Abs(x - _off) > 1e-9;
        _updating = false;
        _cb.Text = Sig.Format(x);
        _cb.ForeColor = _cb.Checked ? Theme.AccentText : Theme.Text;
    }

    public override bool Key(bool down)
    {
        if (down) _cb.Checked = !_cb.Checked;
        return true;
    }
}

/// <summary>Enum selector: segmented buttons for up to six entries, a drop-down above that.</summary>
sealed class SelectorWidget : ControlWidget
{
    readonly FlowLayoutPanel _root;
    readonly List<(double Value, RadioButton Btn)> _radios = new();
    readonly ComboBox? _combo;
    readonly IReadOnlyList<(double Value, string Label)> _entries;
    bool _updating;

    public SelectorWidget(ControlDef c, SignalDef s, ICommandSink sink) : base(c, s, sink)
    {
        _entries = s.EnumEntries;
        _root = new FlowLayoutPanel { FlowDirection = FlowDirection.TopDown, AutoSize = true, WrapContents = false };
        _root.Controls.Add(Caption(c.DisplayName));
        if (_entries.Count <= 6)
        {
            var row = new FlowLayoutPanel { AutoSize = true, WrapContents = false, Margin = Padding.Empty };
            foreach (var (value, label) in _entries)
            {
                var rb = new RadioButton
                {
                    Appearance = Appearance.Button,
                    Text = label,
                    AutoSize = false,
                    Width = Math.Max(48, TextRenderer.MeasureText(label, Theme.Bold).Width + 18),
                    Height = 32,
                    TextAlign = ContentAlignment.MiddleCenter,
                    Font = Theme.Bold,
                    Margin = new Padding(1),
                };
                double val = value;
                rb.CheckedChanged += (_, _) => { if (!_updating && rb.Checked) Sink.Set(Sig.Name, val); };
                _radios.Add((value, rb));
                row.Controls.Add(rb);
            }
            _root.Controls.Add(row);
        }
        else
        {
            _combo = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList, Width = 220 };
            foreach (var e in _entries) _combo.Items.Add(e.Label);
            _combo.SelectedIndexChanged += (_, _) =>
            {
                if (!_updating && _combo.SelectedIndex >= 0) Sink.Set(Sig.Name, _entries[_combo.SelectedIndex].Value);
            };
            _root.Controls.Add(_combo);
        }
    }

    public override Control Root => _root;

    public override void Update(IReadOnlyDictionary<string, double> v)
    {
        double x = Get(v, Sig.Name, double.NaN);
        _updating = true;
        foreach (var (value, rb) in _radios)
        {
            bool sel = Math.Abs(value - x) < 1e-9;
            if (rb.Checked != sel) rb.Checked = sel;
            rb.ForeColor = sel ? Theme.AccentText : Theme.Text;
        }
        if (_combo is not null)
        {
            int i = -1;
            for (int k = 0; k < _entries.Count; k++) if (Math.Abs(_entries[k].Value - x) < 1e-9) i = k;
            if (_combo.SelectedIndex != i) _combo.SelectedIndex = i;
        }
        _updating = false;
    }

    /// <summary>A shortcut steps to the next entry.</summary>
    public override bool Key(bool down)
    {
        if (!down || _entries.Count == 0) return true;
        int cur = -1;
        for (int k = 0; k < _radios.Count; k++) if (_radios[k].Btn.Checked) cur = k;
        if (_combo is not null) cur = _combo.SelectedIndex;
        Sink.Set(Sig.Name, _entries[(cur + 1) % _entries.Count].Value);
        return true;
    }
}

/// <summary>Continuous control (pedal, speed, temperature) with the physical range of the signal.</summary>
sealed class SliderWidget : ControlWidget
{
    const int Steps = 1000;
    readonly TrackBar _tb;
    readonly Label _val;
    readonly TableLayoutPanel _root;
    readonly double _min, _max;
    bool _updating;
    long _lastSend;

    public SliderWidget(ControlDef c, SignalDef s, ICommandSink sink) : base(c, s, sink)
    {
        _min = s.PhysMin;
        _max = s.PhysMax;
        _tb = new TrackBar { Minimum = 0, Maximum = Steps, TickStyle = TickStyle.None, Width = 260, Height = 30, Dock = DockStyle.Fill };
        _val = new Label { AutoSize = true, Font = Theme.Bold, Anchor = AnchorStyles.Right, ForeColor = Theme.Text };
        _root = new TableLayoutPanel { ColumnCount = 2, RowCount = 2, AutoSize = true, Width = 280 };
        _root.Controls.Add(Caption(c.DisplayName), 0, 0);
        _root.Controls.Add(_val, 1, 0);
        _root.Controls.Add(_tb, 0, 1);
        _root.SetColumnSpan(_tb, 2);
        _tb.ValueChanged += (_, _) =>
        {
            if (_updating) return;
            long now = Environment.TickCount64;
            if (now - _lastSend < 30) return;   // throttle to ~30 updates/s while dragging
            _lastSend = now;
            Sink.Set(Sig.Name, Phys());
        };
        _tb.MouseUp += (_, _) => Sink.Set(Sig.Name, Phys());
        _tb.KeyUp += (_, _) => Sink.Set(Sig.Name, Phys());
    }

    public override Control Root => _root;

    double Phys()
    {
        double v = _min + (_max - _min) * _tb.Value / Steps;
        double step = Def.Step ?? 0;
        if (step > 0) v = Math.Round(v / step) * step;
        return Math.Round(v, Sig.Decimals);
    }

    public override void Update(IReadOnlyDictionary<string, double> v)
    {
        double x = Get(v, Sig.Name, _min);
        _val.Text = Sig.Format(x);
        if (_tb.Capture) return;   // don't fight the user while dragging
        int pos = _max > _min ? (int)Math.Round((x - _min) / (_max - _min) * Steps) : 0;
        _updating = true;
        _tb.Value = Math.Clamp(pos, 0, Steps);
        _updating = false;
    }

    /// <summary>Holding the shortcut (e.g. arrow up for the accelerator) pushes the control fully.</summary>
    public override bool Key(bool down)
    {
        Sink.Set(Sig.Name, down ? _max : _min);
        return true;
    }
}

/// <summary>Numeric entry for values without a natural slider.</summary>
sealed class NumberWidget : ControlWidget
{
    readonly NumericUpDown _n;
    readonly FlowLayoutPanel _root;
    bool _updating;

    public NumberWidget(ControlDef c, SignalDef s, ICommandSink sink) : base(c, s, sink)
    {
        _n = new NumericUpDown
        {
            Minimum = (decimal)Math.Max(s.PhysMin, -7.9e27),
            Maximum = (decimal)Math.Min(s.PhysMax, 7.9e27),
            DecimalPlaces = s.Decimals,
            Increment = (decimal)(c.Step ?? s.Factor ?? 1),
            Width = 140,
        };
        _n.ValueChanged += (_, _) => { if (!_updating) Sink.Set(Sig.Name, (double)_n.Value); };
        _root = new FlowLayoutPanel { FlowDirection = FlowDirection.TopDown, AutoSize = true, WrapContents = false };
        _root.Controls.Add(Caption(c.DisplayName + (string.IsNullOrEmpty(s.Unit) ? "" : $" ({s.Unit})")));
        _root.Controls.Add(_n);
    }

    public override Control Root => _root;

    public override void Update(IReadOnlyDictionary<string, double> v)
    {
        if (_n.Focused) return;
        _updating = true;
        _n.Value = Math.Clamp((decimal)Get(v, Sig.Name), _n.Minimum, _n.Maximum);
        _updating = false;
    }
}

/// <summary>Rotary controller: drag around or scroll to turn by detents, click the centre to push.</summary>
sealed class RotaryWidget : ControlWidget
{
    readonly KnobControl _knob;
    readonly Label _pos;
    readonly FlowLayoutPanel _root;
    readonly SignalDef? _push;

    public RotaryWidget(ControlDef c, SignalDef s, HmiModel model, ICommandSink sink) : base(c, s, sink)
    {
        _push = c.PushSignal is null ? null : model.Signal(c.PushSignal);
        _knob = new KnobControl { Size = new Size(150, 150), Margin = new Padding(20, 6, 3, 3) };
        _knob.Rotated += steps => Sink.Send("rotate", new { control = Def.Name, steps });
        _knob.PushChanged += down => { if (_push is not null) Sink.Set(_push.Name, down ? 1 : 0); };
        _pos = new Label { AutoSize = true, Font = Theme.Bold, ForeColor = Theme.Text, Margin = new Padding(60, 3, 3, 3) };
        _root = new FlowLayoutPanel { FlowDirection = FlowDirection.TopDown, AutoSize = true, WrapContents = false };
        _root.Controls.Add(Caption(c.DisplayName + " · drag, scroll or ←/→, click centre to push"));
        _root.Controls.Add(_knob);
        _root.Controls.Add(_pos);
    }

    public override Control Root => _root;

    public override void Update(IReadOnlyDictionary<string, double> v)
    {
        double x = Get(v, Sig.Name);
        _knob.Position = x;
        _knob.Pushed = _push is not null && Get(v, _push.Name) != 0;
        _pos.Text = "position " + Sig.Format(x);
    }

    public override bool Key(bool down)
    {
        if (down) Sink.Send("rotate", new { control = Def.Name, steps = 1 });
        return true;
    }
}

/// <summary>Owner-drawn rotary knob with 24 detents per turn.</summary>
sealed class KnobControl : Control
{
    const int Detents = 24;
    double _position;
    bool _pushed, _dragging;
    double _dragAngle, _acc;

    public event Action<int>? Rotated;
    public event Action<bool>? PushChanged;

    public KnobControl()
    {
        SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.UserPaint |
                 ControlStyles.ResizeRedraw | ControlStyles.Selectable, true);
        TabStop = true;
    }

    public double Position
    {
        get => _position;
        set { if (value != _position) { _position = value; Invalidate(); } }
    }

    public bool Pushed
    {
        get => _pushed;
        set { if (value != _pushed) { _pushed = value; Invalidate(); } }
    }

    PointF Centre => new(Width / 2f, Height / 2f);
    float Radius => Math.Min(Width, Height) / 2f - 6;
    double AngleOf(Point p) => Math.Atan2(p.Y - Centre.Y, p.X - Centre.X);
    bool InCentre(Point p) => Math.Pow(p.X - Centre.X, 2) + Math.Pow(p.Y - Centre.Y, 2) < Math.Pow(Radius * 0.35, 2);

    protected override void OnMouseDown(MouseEventArgs e)
    {
        Focus();
        if (InCentre(e.Location)) { PushChanged?.Invoke(true); return; }
        _dragging = true;
        _dragAngle = AngleOf(e.Location);
        _acc = 0;
    }

    protected override void OnMouseMove(MouseEventArgs e)
    {
        if (!_dragging) return;
        double a = AngleOf(e.Location);
        double d = a - _dragAngle;
        if (d > Math.PI) d -= 2 * Math.PI;
        if (d < -Math.PI) d += 2 * Math.PI;
        _dragAngle = a;
        _acc += d;
        double detent = 2 * Math.PI / Detents;
        int steps = (int)(_acc / detent);
        if (steps != 0)
        {
            _acc -= steps * detent;
            Rotated?.Invoke(steps);
        }
    }

    protected override void OnMouseUp(MouseEventArgs e)
    {
        if (!_dragging) PushChanged?.Invoke(false);
        _dragging = false;
    }

    protected override void OnMouseWheel(MouseEventArgs e) => Rotated?.Invoke(e.Delta > 0 ? -1 : 1);

    protected override bool IsInputKey(Keys k) => k is Keys.Left or Keys.Right || base.IsInputKey(k);

    protected override void OnKeyDown(KeyEventArgs e)
    {
        if (e.KeyCode == Keys.Left) Rotated?.Invoke(-1);
        else if (e.KeyCode == Keys.Right) Rotated?.Invoke(1);
        else if (e.KeyCode is Keys.Enter or Keys.Space) PushChanged?.Invoke(true);
    }

    protected override void OnKeyUp(KeyEventArgs e)
    {
        if (e.KeyCode is Keys.Enter or Keys.Space) PushChanged?.Invoke(false);
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        var g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.Clear(Parent?.BackColor ?? Theme.Card);
        var c = Centre;
        float r = Radius;
        using (var body = new LinearGradientBrush(new RectangleF(c.X - r, c.Y - r, 2 * r, 2 * r), Color.FromArgb(0x3a, 0x3e, 0x46), Color.FromArgb(0x1c, 0x1e, 0x22), 60f))
            g.FillEllipse(body, c.X - r, c.Y - r, 2 * r, 2 * r);
        using (var rim = new Pen(Focused ? Theme.Accent : Theme.Border, 2))
            g.DrawEllipse(rim, c.X - r, c.Y - r, 2 * r, 2 * r);
        using (var tick = new Pen(Theme.Muted, 1.5f))
            for (int i = 0; i < Detents; i++)
            {
                double a = i * 2 * Math.PI / Detents;
                g.DrawLine(tick, c.X + (float)Math.Cos(a) * (r - 4), c.Y + (float)Math.Sin(a) * (r - 4),
                           c.X + (float)Math.Cos(a) * (r - 10), c.Y + (float)Math.Sin(a) * (r - 10));
            }
        double ang = ((_position % Detents) / Detents) * 2 * Math.PI - Math.PI / 2;
        using (var mark = new Pen(Theme.Accent, 5) { StartCap = LineCap.Round, EndCap = LineCap.Round })
            g.DrawLine(mark, c.X + (float)Math.Cos(ang) * r * 0.45f, c.Y + (float)Math.Sin(ang) * r * 0.45f,
                       c.X + (float)Math.Cos(ang) * r * 0.8f, c.Y + (float)Math.Sin(ang) * r * 0.8f);
        float cr = r * 0.32f;
        using var hub = new SolidBrush(_pushed ? Theme.Accent : Color.FromArgb(0x16, 0x17, 0x1a));
        g.FillEllipse(hub, c.X - cr, c.Y - cr, 2 * cr, 2 * cr);
    }
}

/// <summary>Touch screen: press, move and release with the mouse, scaled to the display's pixels.</summary>
sealed class TouchWidget : ControlWidget
{
    readonly TouchPad _pad;
    readonly FlowLayoutPanel _root;
    readonly SignalDef? _xs, _ys;
    readonly int _w, _h;
    readonly double _moving;

    public TouchWidget(ControlDef c, SignalDef s, HmiModel model, ICommandSink sink) : base(c, s, sink)
    {
        _xs = c.XSignal is null ? null : model.Signal(c.XSignal);
        _ys = c.YSignal is null ? null : model.Signal(c.YSignal);
        _w = _xs is null ? 1920 : (int)_xs.PhysMax + 1;
        _h = _ys is null ? 720 : (int)_ys.PhysMax + 1;
        var mv = s.EnumEntries.FirstOrDefault(e => e.Label.Equals("moving", StringComparison.OrdinalIgnoreCase));
        _moving = mv.Label is null ? On : mv.Value;
        _pad = new TouchPad { Width = 480, Height = Math.Max(80, 480 * _h / _w) };
        _pad.Touch += (x, y, phase) => Send((int)Math.Round(x * (_w - 1)), (int)Math.Round(y * (_h - 1)), phase);
        _root = new FlowLayoutPanel { FlowDirection = FlowDirection.TopDown, AutoSize = true, WrapContents = false };
        _root.Controls.Add(Caption($"{c.DisplayName} · {_w}×{_h}"));
        _root.Controls.Add(_pad);
    }

    public override Control Root => _root;

    void Send(int x, int y, int phase)
    {
        var values = new Dictionary<string, double> { [Sig.Name] = phase switch { 0 => On, 1 => _moving, _ => Off } };
        if (_xs is not null) values[_xs.Name] = x;
        if (_ys is not null) values[_ys.Name] = y;
        Sink.SetMany(values);
    }

    public override void Update(IReadOnlyDictionary<string, double> v)
    {
        double x = _xs is null ? 0 : Get(v, _xs.Name), y = _ys is null ? 0 : Get(v, _ys.Name);
        bool down = Math.Abs(Get(v, Sig.Name, Off) - Off) > 1e-9;
        _pad.Show(x / Math.Max(1, _w - 1), y / Math.Max(1, _h - 1), down, $"{x:0}, {y:0} · {Sig.Format(Get(v, Sig.Name))}");
    }
}

sealed class TouchPad : Control
{
    double _x, _y;
    bool _down, _mouse;
    string _text = "";
    long _last;

    /// <summary>(x 0..1, y 0..1, phase 0=press 1=move 2=release)</summary>
    public event Action<double, double, int>? Touch;

    public TouchPad()
    {
        SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.UserPaint | ControlStyles.ResizeRedraw, true);
        Cursor = Cursors.Cross;
    }

    public void Show(double x, double y, bool down, string text)
    {
        _x = x; _y = y; _down = down; _text = text;
        Invalidate();
    }

    (double, double) Norm(Point p) => (Math.Clamp(p.X / (double)Math.Max(1, Width - 1), 0, 1), Math.Clamp(p.Y / (double)Math.Max(1, Height - 1), 0, 1));

    protected override void OnMouseDown(MouseEventArgs e)
    {
        _mouse = true;
        var (x, y) = Norm(e.Location);
        Touch?.Invoke(x, y, 0);
    }

    protected override void OnMouseMove(MouseEventArgs e)
    {
        if (!_mouse || Environment.TickCount64 - _last < 20) return;
        _last = Environment.TickCount64;
        var (x, y) = Norm(e.Location);
        Touch?.Invoke(x, y, 1);
    }

    protected override void OnMouseUp(MouseEventArgs e)
    {
        if (!_mouse) return;
        _mouse = false;
        var (x, y) = Norm(e.Location);
        Touch?.Invoke(x, y, 2);
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        var g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        using (var bg = new LinearGradientBrush(ClientRectangle, Color.FromArgb(0x0e, 0x0f, 0x12), Color.FromArgb(0x1d, 0x20, 0x26), 30f))
            g.FillRectangle(bg, ClientRectangle);
        using (var border = new Pen(Theme.Border)) g.DrawRectangle(border, 0, 0, Width - 1, Height - 1);
        float px = (float)(_x * (Width - 1)), py = (float)(_y * (Height - 1));
        using (var ring = new Pen(_down ? Theme.Accent : Theme.Muted, 2)) g.DrawEllipse(ring, px - 10, py - 10, 20, 20);
        if (_down) using (var dot = new SolidBrush(Color.FromArgb(120, Theme.Accent))) g.FillEllipse(dot, px - 7, py - 7, 14, 14);
        TextRenderer.DrawText(g, _text, Theme.Mono, new Rectangle(0, Height - 20, Width - 6, 18), Theme.Muted, TextFormatFlags.Right);
    }
}
