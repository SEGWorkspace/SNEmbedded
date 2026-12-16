using System.Collections.Concurrent;
using System.Net.WebSockets;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace Magna.HmiSim.Client;

/// <summary>
/// Client for the hmisim control API (ws://host:8600/api/ws).
/// Requests carry an id and complete when the engine's reply arrives; pushed events
/// (values, status, frames, timeout, scenario_*) are raised as .NET events on a
/// background thread. Thread safe.
/// </summary>
public sealed class HmiClient : IAsyncDisposable
{
    /// <summary>JSON options matching the engine's snake_case keys.</summary>
    public static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        DefaultIgnoreCondition = System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull,
        NumberHandling = System.Text.Json.Serialization.JsonNumberHandling.AllowReadingFromString,
    };

    readonly ClientWebSocket _ws = new();
    readonly SemaphoreSlim _sendLock = new(1, 1);
    readonly ConcurrentDictionary<int, TaskCompletionSource<JsonElement>> _pending = new();
    readonly ConcurrentDictionary<string, double> _values = new(StringComparer.Ordinal);
    readonly CancellationTokenSource _cts = new();
    Task? _receiveTask;
    int _nextId;

    /// <summary>Default URL of a locally running engine.</summary>
    public const string DefaultUrl = "ws://127.0.0.1:8600/api/ws";

    public Uri Url { get; }
    /// <summary>Timeout for one request/reply round trip.</summary>
    public TimeSpan RequestTimeout { get; set; } = TimeSpan.FromSeconds(10);
    /// <summary>Model received on connect.</summary>
    public HmiModel? Model { get; private set; }
    /// <summary>Last status pushed by the engine.</summary>
    public EngineStatus? Status { get; private set; }
    public bool IsConnected => _ws.State == WebSocketState.Open;
    /// <summary>Latest physical value of every signal.</summary>
    public IReadOnlyDictionary<string, double> Values => _values;

    /// <summary>Changed signal values (pushed every 50 ms when something changes).</summary>
    public event Action<IReadOnlyDictionary<string, double>>? ValuesChanged;
    public event Action<EngineStatus>? StatusChanged;
    public event Action<IReadOnlyList<Frame>>? FramesReceived;
    public event Action<TimeoutEvent>? PduTimeout;
    public event Action<string, TestLogEntry>? ScenarioLog;
    public event Action<TestResult>? ScenarioTest;
    public event Action<SuiteResult>? ScenarioFinished;
    /// <summary>Every pushed message, raw, by type.</summary>
    public event Action<string, JsonElement>? MessageReceived;
    public event Action<Exception?>? Disconnected;

    public HmiClient(string url = DefaultUrl) : this(new Uri(url)) { }
    public HmiClient(Uri url) { Url = url; }

    /// <summary>Connects, then loads the model and current values.</summary>
    public static async Task<HmiClient> ConnectAsync(string url = DefaultUrl, CancellationToken ct = default)
    {
        var c = new HmiClient(url);
        try
        {
            await c.OpenAsync(ct).ConfigureAwait(false);
            return c;
        }
        catch
        {
            await c.DisposeAsync().ConfigureAwait(false);
            throw;
        }
    }

    public async Task OpenAsync(CancellationToken ct = default)
    {
        _ws.Options.KeepAliveInterval = TimeSpan.FromSeconds(15);
        await _ws.ConnectAsync(Url, ct).ConfigureAwait(false);
        _receiveTask = Task.Run(ReceiveLoop);
        await HelloAsync(ct).ConfigureAwait(false);
    }

    // ------------------------------------------------------------------ requests

    /// <summary>Sends a command and waits for its reply. Throws <see cref="HmiApiException"/> on an error reply.</summary>
    public async Task<JsonElement> RequestAsync(string cmd, object? args = null, CancellationToken ct = default)
    {
        int id = Interlocked.Increment(ref _nextId);
        JsonObject msg = args is null ? new JsonObject() : (JsonSerializer.SerializeToNode(args, JsonOptions) as JsonObject ?? new JsonObject());
        msg["cmd"] = cmd;
        msg["id"] = id;
        var tcs = new TaskCompletionSource<JsonElement>(TaskCreationOptions.RunContinuationsAsynchronously);
        _pending[id] = tcs;
        try
        {
            await SendRawAsync(msg.ToJsonString(), ct).ConfigureAwait(false);
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
            timeout.CancelAfter(RequestTimeout);
            using (timeout.Token.Register(() => tcs.TrySetException(
                ct.IsCancellationRequested ? new OperationCanceledException(ct) : new TimeoutException($"no reply to '{cmd}'"))))
            {
                var reply = await tcs.Task.ConfigureAwait(false);
                if (reply.TryGetProperty("ok", out var ok) && ok.ValueKind == JsonValueKind.False)
                    throw new HmiApiException(reply.TryGetProperty("error", out var e) ? e.GetString() ?? "request failed" : "request failed");
                return reply;
            }
        }
        finally
        {
            _pending.TryRemove(id, out _);
        }
    }

    /// <summary>Sends a command without waiting for the reply.</summary>
    public Task SendAsync(string cmd, object? args = null, CancellationToken ct = default)
    {
        JsonObject msg = args is null ? new JsonObject() : (JsonSerializer.SerializeToNode(args, JsonOptions) as JsonObject ?? new JsonObject());
        msg["cmd"] = cmd;
        return SendRawAsync(msg.ToJsonString(), ct);
    }

    async Task SendRawAsync(string text, CancellationToken ct)
    {
        var bytes = Encoding.UTF8.GetBytes(text);
        await _sendLock.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            await _ws.SendAsync(bytes, WebSocketMessageType.Text, true, ct).ConfigureAwait(false);
        }
        finally
        {
            _sendLock.Release();
        }
    }

    public async Task<HmiModel> HelloAsync(CancellationToken ct = default)
    {
        var r = await RequestAsync("hello", null, ct).ConfigureAwait(false);
        var model = r.GetProperty("model").Deserialize<HmiModel>(JsonOptions) ?? throw new HmiApiException("empty model");
        model.Index();
        Model = model;
        if (r.TryGetProperty("values", out var v)) MergeValues(v);
        if (r.TryGetProperty("status", out var s)) Status = s.Deserialize<EngineStatus>(JsonOptions);
        return model;
    }

    public async Task<EngineStatus> GetStatusAsync(CancellationToken ct = default)
    {
        var r = await RequestAsync("status", null, ct).ConfigureAwait(false);
        Status = r.GetProperty("status").Deserialize<EngineStatus>(JsonOptions)!;
        return Status;
    }

    /// <summary>Reads one signal's physical value from the engine.</summary>
    public async Task<double> GetAsync(string signal, CancellationToken ct = default)
    {
        var r = await RequestAsync("get", new { signal }, ct).ConfigureAwait(false);
        double v = r.GetProperty("value").GetDouble();
        _values[signal] = v;
        return v;
    }

    /// <summary>Sets a signal. <paramref name="value"/> is a number or an enum label such as "D".</summary>
    public async Task<double> SetAsync(string signal, object value, CancellationToken ct = default)
    {
        var r = await RequestAsync("set", new { signal, value }, ct).ConfigureAwait(false);
        return r.TryGetProperty("value", out var v) && v.ValueKind == JsonValueKind.Number ? v.GetDouble() : double.NaN;
    }

    /// <summary>Sets several signals at once (applied atomically, in one cycle).</summary>
    public Task SetManyAsync(IReadOnlyDictionary<string, object> values, CancellationToken ct = default)
        => RequestAsync("set", new { values }, ct);

    /// <summary>Presses a control (by control name) and releases it after <paramref name="durationS"/> seconds.</summary>
    public Task PressAsync(string control, double durationS = 0.15, CancellationToken ct = default)
        => RequestAsync("press", new { control, duration = durationS }, ct);

    /// <summary>Presses a signal directly: sets it to <paramref name="value"/> (default 1), then back to 0.</summary>
    public Task PressSignalAsync(string signal, double durationS = 0.15, double? value = null, CancellationToken ct = default)
        => RequestAsync("press", new { signal, duration = durationS, value }, ct);

    /// <summary>Turns a rotary control by detents (negative = counter-clockwise).</summary>
    public Task RotateAsync(string control, int steps, CancellationToken ct = default)
        => RequestAsync("rotate", new { control, steps }, ct);

    /// <summary>Touches the screen at pixel (x, y); pressed=false lifts the finger.</summary>
    public Task TouchAsync(string control, int x, int y, bool pressed = true, CancellationToken ct = default)
        => RequestAsync("touch", new { control, x, y, pressed }, ct);

    /// <summary>Stops (or resumes) cyclic sending of a PDU, e.g. to test the target's timeout handling.</summary>
    public Task PausePduAsync(string pdu, bool paused = true, CancellationToken ct = default)
        => RequestAsync("pause_pdu", new { pdu, paused }, ct);

    /// <summary>Sends a PDU once, immediately.</summary>
    public Task SendPduAsync(string pdu, CancellationToken ct = default) => RequestAsync("send_pdu", new { pdu }, ct);

    /// <summary>Resets every signal to its initial value.</summary>
    public Task ResetAsync(CancellationToken ct = default) => RequestAsync("reset", null, ct);

    public Task SetVehicleModelAsync(bool enabled, CancellationToken ct = default)
        => RequestAsync("vehicle_model", new { enabled }, ct);

    /// <summary>Turns the per-frame trace on for this connection (raises <see cref="FramesReceived"/>).</summary>
    public Task SetTraceAsync(bool enabled, CancellationToken ct = default) => RequestAsync("trace", new { enabled }, ct);

    public Task StartEngineAsync(CancellationToken ct = default) => RequestAsync("engine", new { action = "start" }, ct);
    public Task StopEngineAsync(CancellationToken ct = default) => RequestAsync("engine", new { action = "stop" }, ct);

    /// <summary>Replaces the engine's transports (for example to point it at a different Thor IP) and restarts it.</summary>
    public Task ConfigureTransportsAsync(IEnumerable<TransportConfig> transports, CancellationToken ct = default)
        => RequestAsync("configure_transports", new { transports = transports.ToList() }, ct);

    public async Task<IReadOnlyList<ScenarioInfo>> ListScenariosAsync(CancellationToken ct = default)
    {
        var r = await RequestAsync("scenario_list", null, ct).ConfigureAwait(false);
        return r.GetProperty("scenarios").Deserialize<List<ScenarioInfo>>(JsonOptions) ?? new();
    }

    /// <summary>Starts a scenario file from the engine's scenario folder. Completes when it has started.</summary>
    public Task StartScenarioAsync(string file, CancellationToken ct = default)
        => RequestAsync("scenario_run", new { file }, ct);

    /// <summary>Starts an inline scenario (same JSON as a scenario file).</summary>
    public Task StartScenarioAsync(JsonNode scenario, CancellationToken ct = default)
        => RequestAsync("scenario_run", new { scenario }, ct);

    /// <summary>Runs a scenario file and waits for its result.</summary>
    public async Task<SuiteResult> RunScenarioAsync(string file, TimeSpan? timeout = null, CancellationToken ct = default)
    {
        var tcs = new TaskCompletionSource<SuiteResult>(TaskCreationOptions.RunContinuationsAsynchronously);
        void Done(SuiteResult r) => tcs.TrySetResult(r);
        ScenarioFinished += Done;
        try
        {
            await StartScenarioAsync(file, ct).ConfigureAwait(false);
            return await tcs.Task.WaitAsync(timeout ?? TimeSpan.FromMinutes(30), ct).ConfigureAwait(false);
        }
        finally
        {
            ScenarioFinished -= Done;
        }
    }

    public Task StopScenarioAsync(CancellationToken ct = default) => RequestAsync("scenario_stop", null, ct);

    /// <summary>Starts recording all frames to a JSONL file in the engine's recording folder. Returns its path.</summary>
    public async Task<string> StartRecordingAsync(string? file = null, CancellationToken ct = default)
    {
        var r = await RequestAsync("record_start", file is null ? null : new { file }, ct).ConfigureAwait(false);
        return r.GetProperty("file").GetString() ?? "";
    }

    public async Task<(string File, long Frames)> StopRecordingAsync(CancellationToken ct = default)
    {
        var r = await RequestAsync("record_stop", null, ct).ConfigureAwait(false);
        return (r.GetProperty("file").GetString() ?? "", (long)r.GetProperty("frames").GetDouble());
    }

    /// <summary>Replays a recording. <paramref name="direction"/> is "tx", "rx" or "all".</summary>
    public Task ReplayAsync(string file, double speed = 1.0, string direction = "tx", CancellationToken ct = default)
        => RequestAsync("replay", new { file, speed, direction }, ct);

    public Task StopReplayAsync(CancellationToken ct = default) => RequestAsync("replay_stop", null, ct);

    /// <summary>Waits until a signal satisfies <paramref name="predicate"/>, using pushed values.</summary>
    public async Task<double> WaitUntilAsync(string signal, Func<double, bool> predicate, TimeSpan timeout, CancellationToken ct = default)
    {
        if (_values.TryGetValue(signal, out var now) && predicate(now)) return now;
        var tcs = new TaskCompletionSource<double>(TaskCreationOptions.RunContinuationsAsynchronously);
        void Check(IReadOnlyDictionary<string, double> changed)
        {
            if (changed.TryGetValue(signal, out var v) && predicate(v)) tcs.TrySetResult(v);
        }
        ValuesChanged += Check;
        try
        {
            if (_values.TryGetValue(signal, out now) && predicate(now)) return now;
            return await tcs.Task.WaitAsync(timeout, ct).ConfigureAwait(false);
        }
        catch (TimeoutException)
        {
            throw new TimeoutException($"{signal} did not reach the expected value within {timeout.TotalSeconds:0.###} s (last {(_values.TryGetValue(signal, out var l) ? l : double.NaN)})");
        }
        finally
        {
            ValuesChanged -= Check;
        }
    }

    /// <summary>Formats a signal's current value with its enum label or unit.</summary>
    public string Format(string signal)
    {
        var s = Model?.Signal(signal);
        double? v = _values.TryGetValue(signal, out var x) ? x : null;
        return s is null ? (v?.ToString(System.Globalization.CultureInfo.InvariantCulture) ?? "—") : s.Format(v);
    }

    // ------------------------------------------------------------------ receive

    async Task ReceiveLoop()
    {
        var buffer = new byte[64 * 1024];
        using var ms = new MemoryStream();
        Exception? error = null;
        try
        {
            while (!_cts.IsCancellationRequested && _ws.State == WebSocketState.Open)
            {
                ms.SetLength(0);
                WebSocketReceiveResult r;
                do
                {
                    r = await _ws.ReceiveAsync(buffer, _cts.Token).ConfigureAwait(false);
                    if (r.MessageType == WebSocketMessageType.Close) return;
                    ms.Write(buffer, 0, r.Count);
                } while (!r.EndOfMessage);
                if (r.MessageType != WebSocketMessageType.Text) continue;
                Dispatch(ms.GetBuffer().AsSpan(0, (int)ms.Length));
            }
        }
        catch (OperationCanceledException) { }
        catch (Exception ex) { error = ex; }
        finally
        {
            foreach (var p in _pending.Values) p.TrySetException(new WebSocketException("connection closed"));
            Disconnected?.Invoke(error);
        }
    }

    void Dispatch(ReadOnlySpan<byte> utf8)
    {
        JsonElement msg;
        try
        {
            using var doc = JsonDocument.Parse(utf8.ToArray());
            msg = doc.RootElement.Clone();
        }
        catch (JsonException)
        {
            return;
        }
        string type = msg.TryGetProperty("type", out var t) ? t.GetString() ?? "" : "";
        if (type == "reply")
        {
            if (msg.TryGetProperty("id", out var id) && id.ValueKind == JsonValueKind.Number &&
                _pending.TryGetValue(id.GetInt32(), out var tcs))
                tcs.TrySetResult(msg);
            return;
        }
        try
        {
            switch (type)
            {
                case "values":
                    ValuesChanged?.Invoke(MergeValues(msg.GetProperty("values")));
                    break;
                case "status":
                    Status = msg.Deserialize<EngineStatus>(JsonOptions);
                    if (Status is not null) StatusChanged?.Invoke(Status);
                    break;
                case "frames":
                    FramesReceived?.Invoke(msg.GetProperty("frames").Deserialize<List<Frame>>(JsonOptions) ?? new());
                    break;
                case "timeout":
                    PduTimeout?.Invoke(msg.Deserialize<TimeoutEvent>(JsonOptions)!);
                    break;
                case "scenario_log":
                    ScenarioLog?.Invoke(msg.TryGetProperty("test", out var tn) ? tn.GetString() ?? "" : "",
                        msg.Deserialize<TestLogEntry>(JsonOptions)!);
                    break;
                case "scenario_test":
                    ScenarioTest?.Invoke(msg.Deserialize<TestResult>(JsonOptions)!);
                    break;
                case "scenario_result":
                    ScenarioFinished?.Invoke(msg.Deserialize<SuiteResult>(JsonOptions)!);
                    break;
            }
            MessageReceived?.Invoke(type, msg);
        }
        catch (Exception ex) when (ex is JsonException or KeyNotFoundException or InvalidOperationException)
        {
            // A malformed push message must not end the connection.
        }
    }

    Dictionary<string, double> MergeValues(JsonElement obj)
    {
        var changed = new Dictionary<string, double>(StringComparer.Ordinal);
        foreach (var p in obj.EnumerateObject())
        {
            if (p.Value.ValueKind != JsonValueKind.Number) continue;
            double v = p.Value.GetDouble();
            _values[p.Name] = v;
            changed[p.Name] = v;
        }
        return changed;
    }

    public async ValueTask DisposeAsync()
    {
        _cts.Cancel();
        try
        {
            if (_ws.State == WebSocketState.Open)
            {
                using var t = new CancellationTokenSource(TimeSpan.FromSeconds(2));
                await _ws.CloseAsync(WebSocketCloseStatus.NormalClosure, "bye", t.Token).ConfigureAwait(false);
            }
        }
        catch (Exception) { }
        if (_receiveTask is not null)
            try { await _receiveTask.ConfigureAwait(false); } catch (Exception) { }
        _ws.Dispose();
        _cts.Dispose();
        _sendLock.Dispose();
    }
}
