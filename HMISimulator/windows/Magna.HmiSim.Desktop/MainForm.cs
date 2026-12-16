using System.Collections.Concurrent;
using System.Globalization;
using Magna.HmiSim.Client;

namespace Magna.HmiSim.Desktop;

/// <summary>
/// Main window: connects to an hmisim engine (local or on another PC), shows every driver
/// control of the signal database, the target's feedback, PDU status, a frame trace and
/// the scenario runner.
/// </summary>
sealed class MainForm : Form, ICommandSink
{
    static readonly string[] GroupOrder =
        ["Steering wheel", "Rotary controller", "Drive", "Touch screen", "Vehicle", "Doors", "Battery", "Climate", "Media", "Profile", "ADAS"];

    readonly AppOptions _opts;
    readonly EngineLauncher _engine = new();
    readonly EngineSettings _engineSettings = new();
    HmiClient? _client;
    bool _wantConnected;
    bool _connecting;

    // top bar
    readonly TextBox _url = new() { Width = 260 };
    readonly Button _connect = Theme.MakeButton("Connect", accent: true);
    readonly Button _localEngine = Theme.MakeButton("Start local engine…");
    readonly Label _state = Theme.MakeLabel("disconnected", Theme.Bold, Theme.Muted);
    readonly Label _links = Theme.MakeLabel("", Theme.Body, Theme.Muted);
    readonly CheckBox _vehicleModel = new() { Text = "Vehicle model", AutoSize = true, Margin = new Padding(8, 8, 3, 3) };
    readonly Button _record = Theme.MakeButton("● Record");
    readonly Button _reset = Theme.MakeButton("Reset");
    readonly Button _target = Theme.MakeButton("Target…");
    readonly Button _runStop = Theme.MakeButton("Stop");
    readonly Button _mapper = Theme.MakeButton("Signal mapper ↗");

    // panes
    readonly TreeView _pdus = new() { Dock = DockStyle.Fill, Font = Theme.Body, HideSelection = false, FullRowSelect = true, ShowLines = false };
    readonly FlowLayoutPanel _controls = new() { Dock = DockStyle.Fill, AutoScroll = true, Padding = new Padding(6) };
    readonly FlowLayoutPanel _feedback = new() { Dock = DockStyle.Fill, AutoScroll = true, Padding = new Padding(6) };
    readonly TabControl _tabs = new() { Dock = DockStyle.Fill };
    readonly ListView _signals = MakeList(("Signal", 200), ("PDU", 150), ("Dir", 50), ("Value", 140), ("VSS path", 320));
    readonly ListView _trace = MakeList(("Time", 80), ("Dir", 40), ("PDU", 150), ("ID", 70), ("Data", 300), ("Transport", 90), ("E2E", 50));
    readonly CheckBox _traceOn = new() { Text = "Capture frames", AutoSize = true };
    readonly ListBox _scenarios = new() { Dock = DockStyle.Left, Width = 300, Font = Theme.Body };
    readonly TextBox _scenarioLog = MakeLog();
    readonly TextBox _log = MakeLog();

    readonly List<ControlWidget> _widgets = new();
    readonly Dictionary<string, (Label Value, Panel Tile)> _tiles = new();
    readonly Dictionary<string, ListViewItem> _signalRows = new();
    readonly Dictionary<string, TreeNode> _pduNodes = new();
    readonly ConcurrentDictionary<string, byte> _dirty = new();
    readonly ConcurrentQueue<Frame> _frames = new();
    readonly HashSet<Keys> _keysDown = new();
    readonly System.Windows.Forms.Timer _uiTimer = new() { Interval = 50 };
    readonly System.Windows.Forms.Timer _reconnectTimer = new() { Interval = 2000 };
    EngineStatus? _status;
    bool _statusDirty;

    public MainForm(AppOptions opts)
    {
        _opts = opts;
        Text = "Magna HMI HIL Simulator";
        Width = 1600;
        Height = 1000;
        MinimumSize = new Size(1100, 700);
        BackColor = Theme.Back;
        ForeColor = Theme.Text;
        Font = Theme.Body;
        KeyPreview = true;
        _url.Text = opts.Url;
        BuildLayout();
        Theme.Apply(this);

        _connect.Click += async (_, _) =>
        {
            if (_client is not null || _connecting) Disconnect();
            else { _wantConnected = true; await ConnectAsync(); }
        };
        _localEngine.Click += (_, _) => ToggleLocalEngine();
        _vehicleModel.Click += (_, _) => Request("vehicle_model", new { enabled = _vehicleModel.Checked });
        _reset.Click += (_, _) => Request("reset", new { });
        _runStop.Click += (_, _) => Request("engine", new { action = _status?.Running == false ? "start" : "stop" });
        _record.Click += async (_, _) => await ToggleRecordAsync();
        _target.Click += async (_, _) => await EditTargetAsync();
        _mapper.Click += (_, _) => OpenInBrowser("mapper.html");
        _traceOn.CheckedChanged += (_, _) => Request("trace", new { enabled = _traceOn.Checked });
        _uiTimer.Tick += (_, _) => FlushUi();
        _reconnectTimer.Tick += async (_, _) =>
        {
            if (_wantConnected && _client is null && !_connecting) await ConnectAsync(quiet: true);
        };
        _engine.Output += line => Log("engine: " + line);
        _engine.Exited += code => BeginInvoke(() => { Log($"engine exited with code {code}"); _localEngine.Text = "Start local engine…"; });
        _uiTimer.Start();
        _reconnectTimer.Start();
        Shown += async (_, _) =>
        {
            if (_opts.AutoStart) StartLocalEngine(_opts.EnginePath ?? EngineLauncher.FindEngine());
            _wantConnected = true;
            await ConnectAsync(quiet: true);
        };
    }

    // ------------------------------------------------------------------ layout

    void BuildLayout()
    {
        var top = new FlowLayoutPanel { Dock = DockStyle.Top, Height = 46, Padding = new Padding(6, 6, 6, 0), BackColor = Theme.Panel, WrapContents = false };
        top.Controls.AddRange([
            Theme.MakeLabel("Magna HMI HIL Simulator", Theme.Title, Theme.Accent),
            _url, _connect, _localEngine, _state, _links,
        ]);
        var right = new FlowLayoutPanel { Dock = DockStyle.Right, AutoSize = true, Padding = new Padding(0, 6, 6, 0), BackColor = Theme.Panel, FlowDirection = FlowDirection.LeftToRight, WrapContents = false };
        right.Controls.AddRange([_mapper, _target, _vehicleModel, _record, _reset, _runStop]);

        var header = new Panel { Dock = DockStyle.Top, Height = 46, BackColor = Theme.Panel };
        header.Controls.Add(top);
        header.Controls.Add(right);

        var leftPanel = Section("PDUs", _pdus);
        var centerPanel = Section("Driver controls", _controls);
        var rightPanel = Section("Target feedback", _feedback);

        var inner = new SplitContainer { Dock = DockStyle.Fill, BackColor = Theme.Border, SplitterWidth = 3 };
        inner.Panel1.Controls.Add(centerPanel);
        inner.Panel2.Controls.Add(rightPanel);
        var outer = new SplitContainer { Dock = DockStyle.Fill, BackColor = Theme.Border, SplitterWidth = 3 };
        outer.Panel1.Controls.Add(leftPanel);
        outer.Panel2.Controls.Add(inner);
        var main = new SplitContainer { Dock = DockStyle.Fill, Orientation = Orientation.Horizontal, BackColor = Theme.Border, SplitterWidth = 3 };
        main.Panel1.Controls.Add(outer);
        main.Panel2.Controls.Add(_tabs);

        // tabs
        var sigPage = new TabPage("Signals");
        sigPage.Controls.Add(_signals);
        var tracePage = new TabPage("Trace");
        var traceBar = new FlowLayoutPanel { Dock = DockStyle.Top, Height = 34 };
        var clear = Theme.MakeButton("Clear");
        clear.Click += (_, _) => _trace.Items.Clear();
        traceBar.Controls.AddRange([_traceOn, clear]);
        tracePage.Controls.Add(_trace);
        tracePage.Controls.Add(traceBar);
        var scenPage = new TabPage("Scenarios");
        var scenBar = new FlowLayoutPanel { Dock = DockStyle.Top, Height = 38 };
        var refresh = Theme.MakeButton("Refresh");
        var run = Theme.MakeButton("Run", accent: true);
        var stop = Theme.MakeButton("Stop");
        refresh.Click += async (_, _) => await LoadScenariosAsync();
        run.Click += (_, _) =>
        {
            if (_scenarios.SelectedItem is ScenarioItem s)
            {
                _scenarioLog.Clear();
                Request("scenario_run", new { file = s.Info.File });
            }
        };
        _scenarios.DoubleClick += (_, _) => run.PerformClick();
        stop.Click += (_, _) => Request("scenario_stop", new { });
        scenBar.Controls.AddRange([refresh, run, stop]);
        scenPage.Controls.Add(_scenarioLog);
        scenPage.Controls.Add(_scenarios);
        scenPage.Controls.Add(scenBar);
        var logPage = new TabPage("Log");
        logPage.Controls.Add(_log);
        _tabs.TabPages.AddRange([sigPage, tracePage, scenPage, logPage]);

        // PDU context menu
        var menu = new ContextMenuStrip();
        menu.Items.Add("Pause / resume cyclic sending", null, (_, _) =>
        {
            if (_pdus.SelectedNode?.Tag is PduDef p)
                Request("pause_pdu", new { pdu = p.Name, paused = !(_status?.Pdus.FirstOrDefault(x => x.Name == p.Name)?.Paused ?? false) });
        });
        menu.Items.Add("Send once now", null, (_, _) => { if (_pdus.SelectedNode?.Tag is PduDef p) Request("send_pdu", new { pdu = p.Name }); });
        _pdus.ContextMenuStrip = menu;
        _pdus.NodeMouseClick += (_, e) => _pdus.SelectedNode = e.Node;

        Controls.Add(main);
        Controls.Add(header);
        Load += (_, _) =>
        {
            main.SplitterDistance = (int)(ClientSize.Height * 0.68);
            outer.SplitterDistance = 270;
            inner.SplitterDistance = Math.Max(300, inner.Width - 330);
        };
    }

    static Panel Section(string title, Control body)
    {
        var p = new Panel { Dock = DockStyle.Fill, BackColor = Theme.Panel };
        var head = new Label { Text = title, Dock = DockStyle.Top, Height = 30, Font = Theme.Title, ForeColor = Theme.Accent, Padding = new Padding(8, 6, 0, 0) };
        p.Controls.Add(body);
        p.Controls.Add(head);
        return p;
    }

    static ListView MakeList(params (string Text, int Width)[] cols)
    {
        var lv = new ListView { Dock = DockStyle.Fill, View = View.Details, FullRowSelect = true, Font = Theme.Body, HeaderStyle = ColumnHeaderStyle.Nonclickable };
        foreach (var (t, w) in cols) lv.Columns.Add(t, w);
        typeof(ListView).GetProperty("DoubleBuffered", System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic)?.SetValue(lv, true);
        return lv;
    }

    static TextBox MakeLog() => new()
    {
        Dock = DockStyle.Fill,
        Multiline = true,
        ReadOnly = true,
        ScrollBars = ScrollBars.Vertical,
        Font = Theme.Mono,
        BackColor = Theme.Back,
        ForeColor = Theme.Text,
    };

    // ------------------------------------------------------------------ connection

    async Task ConnectAsync(bool quiet = false)
    {
        if (_client is not null || _connecting) return;
        _connecting = true;
        _connect.Text = "Cancel";
        SetState("connecting…", Theme.Warn);
        try
        {
            var c = await HmiClient.ConnectAsync(_url.Text.Trim());
            _client = c;
            c.ValuesChanged += changed => { foreach (var k in changed.Keys) _dirty[k] = 0; };
            c.StatusChanged += s => { _status = s; _statusDirty = true; };
            c.FramesReceived += frames => { foreach (var f in frames) _frames.Enqueue(f); };
            c.PduTimeout += e => Log(e.TimedOut ? $"TIMEOUT {e.Pdu}: target stopped sending" : $"{e.Pdu} is back");
            c.ScenarioLog += (test, l) => ScenarioLine($"  {(l.Ok == true ? "✓" : l.Ok == false ? "✗" : "·")} [{test}] {l.T:0.000}s {l.Text}");
            c.ScenarioTest += t => ScenarioLine($"{t.Status.ToUpperInvariant(),-7} {t.Name} ({t.Duration:0.00} s) {t.Message}");
            c.ScenarioFinished += r => ScenarioLine($"== {r.Name}: {r.Passed} passed, {r.Failed} failed, {r.Errors} errors in {r.Duration:0.0} s" +
                                                   (r.Reports is { Count: > 0 } ? "\r\n   reports: " + string.Join(", ", r.Reports) : ""));
            c.Disconnected += ex => BeginInvoke(() => OnDisconnected(c, ex));
            BuildModel(c.Model!);
            _status = c.Status;
            _statusDirty = true;
            foreach (var k in c.Values.Keys) _dirty[k] = 0;
            _connect.Text = "Disconnect";
            Log($"connected to {c.Url}: {c.Model!.Database.Name} {c.Model.Database.Version}, role {c.Model.Role}");
            if (_traceOn.Checked) Request("trace", new { enabled = true });
            await LoadScenariosAsync();
        }
        catch (Exception ex)
        {
            _connect.Text = "Connect";
            SetState("disconnected", Theme.Muted);
            if (!quiet) Log("connect failed: " + ex.Message);
        }
        finally
        {
            _connecting = false;
        }
    }

    void Disconnect()
    {
        _wantConnected = false;
        var c = _client;
        _client = null;
        if (c is not null) _ = c.DisposeAsync().AsTask();
        _connect.Text = "Connect";
        SetState("disconnected", Theme.Muted);
    }

    void OnDisconnected(HmiClient c, Exception? ex)
    {
        if (_client != c) return;
        _client = null;
        _ = c.DisposeAsync().AsTask();
        _connect.Text = "Connect";
        SetState("engine lost, reconnecting…", Theme.Bad);
        Log("connection closed" + (ex is null ? "" : ": " + ex.Message));
    }

    void SetState(string text, Color color)
    {
        _state.Text = text;
        _state.ForeColor = color;
    }

    // ------------------------------------------------------------------ model

    void BuildModel(HmiModel m)
    {
        SuspendLayout();
        _widgets.Clear();
        _controls.Controls.Clear();
        _feedback.Controls.Clear();
        _tiles.Clear();
        _pdus.Nodes.Clear();
        _pduNodes.Clear();
        _signals.Items.Clear();
        _signalRows.Clear();

        // PDU tree
        foreach (var dir in new[] { "tx", "rx" })
        {
            var list = m.Pdus.Where(p => p.Direction == dir).ToList();
            var root = _pdus.Nodes.Add(dir == "tx" ? $"Simulator → target ({list.Count})" : $"Target → simulator ({list.Count})");
            root.ForeColor = Theme.Muted;
            foreach (var p in list)
            {
                var n = root.Nodes.Add($"{p.Name}  {p.Id}");
                n.Tag = p;
                n.ToolTipText = p.Description ?? "";
                n.ForeColor = Theme.Text;
                foreach (var s in p.Signals) n.Nodes.Add(s.Name).ForeColor = Theme.Muted;
                _pduNodes[p.Name] = n;
            }
            root.Expand();
        }

        // control cards, by group
        var groups = m.Controls.GroupBy(c => c.Group)
            .OrderBy(g => { int i = Array.IndexOf(GroupOrder, g.Key); return i < 0 ? 99 : i; });
        foreach (var g in groups)
        {
            var card = new FlowLayoutPanel
            {
                AutoSize = true,
                MaximumSize = new Size(560, 0),
                BackColor = Theme.Card,
                Padding = new Padding(8),
                Margin = new Padding(6),
                FlowDirection = FlowDirection.LeftToRight,
                WrapContents = true,
            };
            var title = new Label { Text = g.Key.ToUpperInvariant(), AutoSize = false, Width = 540, Height = 22, Font = Theme.Bold, ForeColor = Theme.Muted };
            card.Controls.Add(title);
            card.SetFlowBreak(title, true);
            foreach (var c in g)
            {
                try
                {
                    var w = ControlWidget.Create(c, m, this);
                    _widgets.Add(w);
                    card.Controls.Add(w.Root);
                }
                catch (InvalidOperationException ex)
                {
                    Log(ex.Message);
                }
            }
            _controls.Controls.Add(card);
        }

        // feedback tiles for everything the target sends (except counters/CRCs)
        var hidden = m.Pdus.Where(p => p.E2e is not null).SelectMany(p => new[] { p.E2e!.CounterSignal, p.E2e.CrcSignal }).ToHashSet();
        foreach (var s in m.Signals.Values.Where(s => s.Direction == "rx" && !hidden.Contains(s.Name)))
        {
            var tile = new Panel { Width = 140, Height = 56, BackColor = Theme.Card, Margin = new Padding(4) };
            var name = new Label { Text = s.Name.StartsWith("TGT_", StringComparison.Ordinal) ? s.Name[4..] : s.Name, Dock = DockStyle.Top, Height = 18, ForeColor = Theme.Muted, Font = Theme.Body, Padding = new Padding(6, 3, 0, 0) };
            var val = new Label { Text = "—", Dock = DockStyle.Fill, Font = Theme.Big, ForeColor = Theme.Text, Padding = new Padding(4, 2, 0, 0) };
            tile.Controls.Add(val);
            tile.Controls.Add(name);
            new ToolTip().SetToolTip(val, $"{s.Name} · {s.Pdu}\n{s.Description}");
            _feedback.Controls.Add(tile);
            _tiles[s.Name] = (val, tile);
        }

        // signal table
        _signals.BeginUpdate();
        foreach (var s in m.Signals.Values)
        {
            var it = new ListViewItem([s.Name, s.Pdu, s.Direction.ToUpperInvariant(), "—", s.Vss ?? ""]) { ForeColor = Theme.Text };
            _signals.Items.Add(it);
            _signalRows[s.Name] = it;
        }
        _signals.EndUpdate();
        ResumeLayout(true);
        Theme.Apply(_controls);
        foreach (var w in _widgets) w.Update(_client?.Values ?? new Dictionary<string, double>());
    }

    async Task LoadScenariosAsync()
    {
        if (_client is null) return;
        try
        {
            var list = await _client.ListScenariosAsync();
            _scenarios.Items.Clear();
            foreach (var s in list) _scenarios.Items.Add(new ScenarioItem(s));
        }
        catch (Exception ex) when (ex is HmiApiException or TimeoutException or System.Net.WebSockets.WebSocketException)
        {
            Log("scenario list: " + ex.Message);
        }
    }

    sealed record ScenarioItem(ScenarioInfo Info)
    {
        public override string ToString() => Info.Error is not null ? $"{Info.File}  (invalid)" : $"{Info.Name ?? Info.File}  · {Info.Tests} tests";
    }

    // ------------------------------------------------------------------ periodic UI refresh

    void FlushUi()
    {
        var c = _client;
        if (c is null) return;
        if (!_dirty.IsEmpty)
        {
            var names = _dirty.Keys.ToList();
            foreach (var n in names) _dirty.TryRemove(n, out _);
            var values = c.Values;
            foreach (var w in _widgets) w.Update(values);
            foreach (var n in names)
            {
                var sig = c.Model?.Signal(n);
                double? v = values.TryGetValue(n, out var x) ? x : null;
                string text = sig?.Format(v) ?? v?.ToString(CultureInfo.InvariantCulture) ?? "—";
                if (_tiles.TryGetValue(n, out var tile))
                {
                    tile.Value.Text = text;
                    bool alert = (n.Contains("Warning", StringComparison.Ordinal) || n.Contains("Chime", StringComparison.Ordinal) || n.Contains("Aeb", StringComparison.Ordinal))
                                 && v is double a && a != 0;
                    tile.Tile.BackColor = alert ? Color.FromArgb(0x4a, 0x1d, 0x1f) : Theme.Card;
                    tile.Value.ForeColor = alert ? Theme.Bad : Theme.Text;
                }
                if (_signalRows.TryGetValue(n, out var row)) row.SubItems[3].Text = text;
            }
        }
        if (_statusDirty && _status is EngineStatus s)
        {
            _statusDirty = false;
            ApplyStatus(s);
        }
        if (!_frames.IsEmpty) FlushFrames();
    }

    void ApplyStatus(EngineStatus s)
    {
        bool answering = s.Pdus.Any(p => _client?.Model?.Pdus.FirstOrDefault(x => x.Name == p.Name)?.Direction == "rx" && p.Rx > 0 && !p.TimedOut);
        if (!s.Running) SetState("engine stopped", Theme.Warn);
        else if (answering) SetState($"running {s.Uptime:0}s · target answering", Theme.Ok);
        else SetState($"running {s.Uptime:0}s · no answer from target", Theme.Warn);
        _links.Text = string.Join("   ", s.Transports.Select(t => $"{(t.Connected ? "●" : "○")} {t.Name} {t.Describe}" + (t.Errors > 0 ? $" ({t.Errors} errors)" : "")));
        _runStop.Text = s.Running ? "Stop" : "Start";
        _vehicleModel.Checked = s.VehicleModel;
        _record.Text = string.IsNullOrEmpty(s.Recording) ? "● Record" : "■ Stop recording";
        foreach (var p in s.Pdus)
        {
            if (!_pduNodes.TryGetValue(p.Name, out var n) || n.Tag is not PduDef def) continue;
            string count = def.Direction == "tx" ? p.Tx.ToString(CultureInfo.InvariantCulture) : p.Rx.ToString(CultureInfo.InvariantCulture);
            string flags = (p.Paused ? "  ⏸ paused" : "") + (p.TimedOut ? "  ⚠ timeout" : "") + (p.E2eErrors > 0 ? $"  E2E errors {p.E2eErrors}" : "");
            string text = $"{def.Name}  {def.Id}  · {count}{flags}";
            if (n.Text != text) n.Text = text;
            n.ForeColor = p.TimedOut ? Theme.Bad : p.Paused ? Theme.Muted : p.E2eErrors > 0 ? Theme.Warn : Theme.Text;
        }
    }

    void FlushFrames()
    {
        _trace.BeginUpdate();
        int n = 0;
        while (n++ < 400 && _frames.TryDequeue(out var f))
        {
            var it = new ListViewItem([
                f.T.ToString("0.000", CultureInfo.InvariantCulture), f.Dir.ToUpperInvariant(), f.Pdu, "0x" + f.Id.ToString("X", CultureInfo.InvariantCulture),
                f.Data, f.Transport, f.E2eOk is null ? "" : f.E2eOk.Value ? "ok" : "FAIL",
            ])
            { ForeColor = f.Dir == "rx" ? Theme.Accent : Theme.Text };
            _trace.Items.Add(it);
        }
        while (_trace.Items.Count > 2000) _trace.Items.RemoveAt(0);
        if (_trace.Items.Count > 0) _trace.EnsureVisible(_trace.Items.Count - 1);
        _trace.EndUpdate();
        while (_frames.Count > 5000) _frames.TryDequeue(out _);
    }

    // ------------------------------------------------------------------ commands

    /// <summary>Fire-and-forget request; failures go to the log.</summary>
    void Request(string cmd, object args)
    {
        var c = _client;
        if (c is null) return;
        c.RequestAsync(cmd, args).ContinueWith(t =>
        {
            if (t.Exception is not null) Log($"{cmd}: {t.Exception.GetBaseException().Message}");
        }, TaskScheduler.Default);
    }

    void ICommandSink.Send(string cmd, object args) => Request(cmd, args);

    async Task ToggleRecordAsync()
    {
        if (_client is null) return;
        try
        {
            if (string.IsNullOrEmpty(_status?.Recording))
                Log("recording to " + await _client.StartRecordingAsync());
            else
            {
                var (file, frames) = await _client.StopRecordingAsync();
                Log($"recorded {frames} frames to {file}");
            }
        }
        catch (Exception ex) when (ex is HmiApiException or TimeoutException)
        {
            Log("record: " + ex.Message);
        }
    }

    async Task EditTargetAsync()
    {
        var m = _client?.Model;
        if (_client is null || m is null)
        {
            MessageBox.Show(this, "Connect to an engine first, or use \"Start local engine…\".", Text);
            return;
        }
        var link = m.Transports.FirstOrDefault(t => t.MirrorAll != true) ?? new TransportConfig();
        using var dlg = new TargetDialog("Target link", link.Type, link.Protocol, link.Remote, link.Listen, link.Interface ?? "");
        if (dlg.ShowDialog(this) != DialogResult.OK) return;
        try
        {
            await _client.ConfigureTransportsAsync(dlg.ApplyTo(m.Transports));
            await _client.HelloAsync();
            Log($"target link set to {dlg.TransportType}/{dlg.Protocol} {dlg.Remote} (listen {dlg.Listen})");
        }
        catch (Exception ex) when (ex is HmiApiException or TimeoutException)
        {
            MessageBox.Show(this, ex.Message, "Could not change the target link");
        }
    }

    void ToggleLocalEngine()
    {
        if (_engine.Running)
        {
            Disconnect();
            _engine.Stop();
            _localEngine.Text = "Start local engine…";
            return;
        }
        string? exe = _opts.EnginePath ?? EngineLauncher.FindEngine();
        if (exe is null)
        {
            using var ofd = new OpenFileDialog { Title = "Locate hmisim.exe", Filter = "hmisim engine|hmisim.exe;hmisim|All files|*.*" };
            if (ofd.ShowDialog(this) != DialogResult.OK) return;
            exe = ofd.FileName;
        }
        using var dlg = new TargetDialog("Start local engine: target link", _engineSettings.Transport, _engineSettings.Protocol,
                                         _engineSettings.Remote, _engineSettings.Listen, _engineSettings.Interface);
        if (dlg.ShowDialog(this) != DialogResult.OK) return;
        _engineSettings.Transport = dlg.TransportType;
        _engineSettings.Protocol = dlg.Protocol;
        _engineSettings.Remote = dlg.Remote;
        _engineSettings.Listen = dlg.Listen;
        _engineSettings.Interface = dlg.Interface;
        _opts.EnginePath = exe;
        StartLocalEngine(exe);
    }

    void StartLocalEngine(string? exe)
    {
        if (exe is null)
        {
            Log("hmisim engine not found; pass --engine <path>");
            return;
        }
        try
        {
            if (_client is not null) Disconnect();
            _engine.Start(exe, _engineSettings);
            _localEngine.Text = "Stop local engine";
            _url.Text = $"ws://{_engineSettings.Control}/api/ws";
            _wantConnected = true;
        }
        catch (Exception ex) when (ex is System.ComponentModel.Win32Exception or InvalidOperationException)
        {
            Log("could not start engine: " + ex.Message);
        }
    }

    // ------------------------------------------------------------------ keyboard shortcuts

    static string? KeyName(Keys k) => k switch
    {
        Keys.Enter => "Enter",
        Keys.Back => "Backspace",
        Keys.Up => "ArrowUp",
        Keys.Down => "ArrowDown",
        Keys.Left => "ArrowLeft",
        Keys.Right => "ArrowRight",
        Keys.Oemplus or Keys.Add => "+",
        Keys.OemMinus or Keys.Subtract => "-",
        >= Keys.D0 and <= Keys.D9 => ((char)('0' + (k - Keys.D0))).ToString(),
        >= Keys.NumPad0 and <= Keys.NumPad9 => ((char)('0' + (k - Keys.NumPad0))).ToString(),
        >= Keys.A and <= Keys.Z => ((char)('A' + (k - Keys.A))).ToString(),
        _ => null,
    };

    bool TypingInField => ActiveControl is TextBoxBase or NumericUpDown or ComboBox or ListBox or ListView or TreeView or KnobControl ||
                          (ActiveControl is ContainerControl cc && cc.ActiveControl is TextBoxBase or NumericUpDown);

    ControlWidget? WidgetFor(Keys k)
    {
        var name = KeyName(k);
        return name is null ? null : _widgets.FirstOrDefault(w => string.Equals(w.Def.Shortcut, name, StringComparison.OrdinalIgnoreCase));
    }

    protected override bool ProcessCmdKey(ref Message msg, Keys keyData)
    {
        // Arrow keys and Enter would otherwise move focus between buttons.
        if (!TypingInField && (keyData & Keys.Modifiers) == 0 && WidgetFor(keyData) is ControlWidget w)
        {
            if (_keysDown.Add(keyData)) w.Key(true);
            return true;
        }
        return base.ProcessCmdKey(ref msg, keyData);
    }

    protected override void OnKeyUp(KeyEventArgs e)
    {
        if (_keysDown.Remove(e.KeyCode) && WidgetFor(e.KeyCode) is ControlWidget w)
        {
            w.Key(false);
            e.Handled = true;
        }
        base.OnKeyUp(e);
    }

    // ------------------------------------------------------------------ logging

    void Log(string line)
    {
        if (InvokeRequired) { BeginInvoke(() => Log(line)); return; }
        if (_log.TextLength > 200_000) _log.Text = _log.Text[^100_000..];
        _log.AppendText($"{DateTime.Now:HH:mm:ss.fff}  {line}\r\n");
    }

    void ScenarioLine(string line)
    {
        if (InvokeRequired) { BeginInvoke(() => ScenarioLine(line)); return; }
        _scenarioLog.AppendText(line + "\r\n");
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        _uiTimer.Stop();
        _reconnectTimer.Stop();
        Disconnect();
        _engine.Dispose();
        base.OnFormClosing(e);
    }

    // Opens a page served by the engine (e.g. the signal mapper) in the default browser.
    // ws://host:port/api/ws -> http://host:port/<page>
    void OpenInBrowser(string page)
    {
        try
        {
            var ws = new Uri(_url.Text.Trim());
            var http = new UriBuilder(ws.Scheme == "wss" ? "https" : "http", ws.Host, ws.Port, "/" + page).Uri;
            System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo(http.ToString()) { UseShellExecute = true });
            Log($"opened {http} in the browser");
        }
        catch (Exception ex)
        {
            Log($"cannot open the browser: {ex.Message}");
        }
    }
}
