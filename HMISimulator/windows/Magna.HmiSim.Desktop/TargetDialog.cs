using Magna.HmiSim.Client;

namespace Magna.HmiSim.Desktop;

/// <summary>
/// Edits the target link: transport type, protocol, remote (Thor / ECU / other PC) and local listen address.
/// Used both for a running engine (configure_transports) and for starting a local engine.
/// </summary>
sealed class TargetDialog : Form
{
    static readonly string[] Types = ["udp", "tcp_client", "tcp_server", "websocket_client", "websocket_server"];
    static readonly string[] Protocols = ["soad", "someip", "raw", "json"];

    readonly ComboBox _type = new() { DropDownStyle = ComboBoxStyle.DropDownList, Width = 220 };
    readonly ComboBox _proto = new() { DropDownStyle = ComboBoxStyle.DropDownList, Width = 220 };
    readonly TextBox _remote = new() { Width = 220 };
    readonly TextBox _listen = new() { Width = 220 };
    readonly TextBox _iface = new() { Width = 220, PlaceholderText = "any" };

    public TargetDialog(string title, string type, string protocol, string remote, string listen, string iface)
    {
        Text = title;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = MinimizeBox = false;
        StartPosition = FormStartPosition.CenterParent;
        AutoSize = true;
        AutoSizeMode = AutoSizeMode.GrowAndShrink;
        BackColor = Theme.Panel;
        Font = Theme.Body;
        _type.Items.AddRange(Types);
        _proto.Items.AddRange(Protocols);
        _type.SelectedItem = Types.Contains(type) ? type : "udp";
        _proto.SelectedItem = Protocols.Contains(protocol) ? protocol : "soad";
        _remote.Text = remote;
        _listen.Text = listen;
        _iface.Text = iface;

        var grid = new TableLayoutPanel { ColumnCount = 2, AutoSize = true, Padding = new Padding(12) };
        void Row(string label, Control c, string? hint = null)
        {
            grid.Controls.Add(Theme.MakeLabel(label, color: Theme.Muted));
            grid.Controls.Add(c);
            if (hint is not null) new ToolTip().SetToolTip(c, hint);
        }
        Row("Transport", _type);
        Row("Protocol", _proto, "soad: AUTOSAR SoAd PDU header (id + length)\nsomeip: SOME/IP notifications with SD\nraw: one PDU per datagram");
        Row("Target address", _remote, "IP:port of the Thor board, ECU or the other simulator PC, e.g. 192.168.1.50:50000");
        Row("Listen address", _listen, "Local IP:port for frames coming back from the target, e.g. 0.0.0.0:50001");
        Row("Network interface", _iface, "Local NIC IP to bind or join multicast on (optional)");
        var ok = Theme.MakeButton("Apply", accent: true);
        var cancel = Theme.MakeButton("Cancel");
        ok.Click += (_, _) => { if (Validate(out var err)) { DialogResult = DialogResult.OK; Close(); } else MessageBox.Show(this, err, Text); };
        cancel.Click += (_, _) => { DialogResult = DialogResult.Cancel; Close(); };
        var buttons = new FlowLayoutPanel { FlowDirection = FlowDirection.RightToLeft, AutoSize = true, Dock = DockStyle.Fill };
        buttons.Controls.Add(cancel);
        buttons.Controls.Add(ok);
        grid.Controls.Add(buttons);
        grid.SetColumnSpan(buttons, 2);
        Controls.Add(grid);
        AcceptButton = ok;
        CancelButton = cancel;
        Theme.Apply(this);
    }

    public string TransportType => (string)_type.SelectedItem!;
    public string Protocol => (string)_proto.SelectedItem!;
    public string Remote => _remote.Text.Trim();
    public string Listen => _listen.Text.Trim();
    public string Interface => _iface.Text.Trim();

    bool Validate(out string error)
    {
        error = "";
        foreach (var (name, v) in new[] { ("Target address", Remote), ("Listen address", Listen) })
        {
            if (v.Length == 0) continue;
            int colon = v.LastIndexOf(':');
            if (colon <= 0 || !ushort.TryParse(v[(colon + 1)..], out _))
            {
                error = $"{name} must look like host:port";
                return false;
            }
        }
        return true;
    }

    /// <summary>Applies the dialog to the non-feed transports of a model.</summary>
    public List<TransportConfig> ApplyTo(IEnumerable<TransportConfig> current)
    {
        var list = current.ToList();
        if (list.Count == 0) list.Add(new TransportConfig { Name = "target" });
        foreach (var t in list.Where(t => t.MirrorAll != true))
        {
            t.Type = TransportType;
            t.Protocol = Protocol;
            t.Remote = Remote;
            t.Listen = Listen;
            t.Interface = Interface.Length == 0 ? null : Interface;
        }
        return list;
    }
}
