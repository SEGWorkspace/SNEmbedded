namespace Magna.HmiSim.Desktop;

/// <summary>Dark graphite theme with a gold accent, shared with the browser panel.</summary>
static class Theme
{
    public static readonly Color Back = Color.FromArgb(0x12, 0x13, 0x16);
    public static readonly Color Panel = Color.FromArgb(0x1a, 0x1c, 0x20);
    public static readonly Color Card = Color.FromArgb(0x22, 0x25, 0x2a);
    public static readonly Color Border = Color.FromArgb(0x33, 0x37, 0x3e);
    public static readonly Color Text = Color.FromArgb(0xe6, 0xe7, 0xea);
    public static readonly Color Muted = Color.FromArgb(0x8b, 0x90, 0x99);
    public static readonly Color Accent = Color.FromArgb(0xd4, 0xa8, 0x2a);
    public static readonly Color AccentText = Color.FromArgb(0x1a, 0x14, 0x00);
    public static readonly Color Ok = Color.FromArgb(0x3f, 0xb9, 0x50);
    public static readonly Color Bad = Color.FromArgb(0xe5, 0x48, 0x4d);
    public static readonly Color Warn = Color.FromArgb(0xf0, 0x9a, 0x2a);

    public static readonly Font Body = new("Segoe UI", 9.5f);
    public static readonly Font Bold = new("Segoe UI Semibold", 9.5f);
    public static readonly Font Title = new("Segoe UI Semibold", 11f);
    public static readonly Font Big = new("Segoe UI Semibold", 14f);
    public static readonly Font Mono = new("Consolas", 9f);

    /// <summary>Applies the theme to a control tree.</summary>
    public static void Apply(Control root)
    {
        Style(root);
        foreach (Control c in root.Controls) Apply(c);
    }

    static void Style(Control c)
    {
        // Labels keep their own colour; everything else gets the theme's text colour.
        if (c is not Label) c.ForeColor = Text;
        switch (c)
        {
            case Button b:
                b.FlatStyle = FlatStyle.Flat;
                b.FlatAppearance.BorderColor = Border;
                b.BackColor = b.Tag as string == "accent" ? Accent : Card;
                if (b.Tag as string == "accent") b.ForeColor = AccentText;
                b.UseVisualStyleBackColor = false;
                break;
            case CheckBox cb when cb.Appearance == Appearance.Button:
                cb.FlatStyle = FlatStyle.Flat;
                cb.FlatAppearance.BorderColor = Border;
                cb.FlatAppearance.CheckedBackColor = Accent;
                cb.BackColor = Card;
                break;
            case RadioButton rb when rb.Appearance == Appearance.Button:
                rb.FlatStyle = FlatStyle.Flat;
                rb.FlatAppearance.BorderColor = Border;
                rb.FlatAppearance.CheckedBackColor = Accent;
                rb.BackColor = Card;
                break;
            case TextBox or ComboBox or NumericUpDown or ListBox:
                c.BackColor = Back;
                if (c is TextBox t) t.BorderStyle = BorderStyle.FixedSingle;
                if (c is ComboBox cmb) cmb.FlatStyle = FlatStyle.Flat;
                break;
            case ListView lv:
                lv.BackColor = Panel;
                lv.BorderStyle = BorderStyle.None;
                break;
            case TreeView tv:
                tv.BackColor = Panel;
                tv.BorderStyle = BorderStyle.None;
                tv.LineColor = Border;
                break;
            case TabPage tp:
                tp.BackColor = Panel;
                break;
            case TrackBar tb:
                tb.BackColor = Card;
                break;
        }
    }

    public static Button MakeButton(string text, bool accent = false) => new()
    {
        Text = text,
        AutoSize = true,
        Tag = accent ? "accent" : null,
        Padding = new Padding(6, 2, 6, 2),
        Margin = new Padding(3),
        Font = Bold,
    };

    public static Label MakeLabel(string text, Font? font = null, Color? color = null) => new()
    {
        Text = text,
        AutoSize = true,
        Font = font ?? Body,
        ForeColor = color ?? Text,
        Margin = new Padding(3, 7, 3, 3),
    };
}
