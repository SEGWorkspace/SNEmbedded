using System.Globalization;
using System.Text.Json.Serialization;

namespace Magna.HmiSim.Client;

/// <summary>A signal inside a PDU, as described by the engine's signal database.</summary>
public sealed class SignalDef
{
    public string Name { get; set; } = "";
    public int StartBit { get; set; }
    public int Length { get; set; }
    public string? ByteOrder { get; set; }
    public string? ValueType { get; set; }
    public double? Factor { get; set; }
    public double? Offset { get; set; }
    public double? Minimum { get; set; }
    public double? Maximum { get; set; }
    public string? Unit { get; set; }
    public double? Initial { get; set; }
    public Dictionary<string, string>? Enum { get; set; }
    public string? Vss { get; set; }
    public string? Description { get; set; }

    /// <summary>Name of the PDU this signal belongs to (filled in by the client).</summary>
    [JsonIgnore] public string Pdu { get; set; } = "";
    /// <summary>Direction of the owning PDU: "tx" (simulator to target) or "rx".</summary>
    [JsonIgnore] public string Direction { get; set; } = "tx";

    double F => Factor ?? 1;
    double O => Offset ?? 0;
    bool IsFloat => ValueType is "float32" or "float64";

    (double lo, double hi) RawRange()
    {
        bool signed = ValueType == "signed";
        double lo = signed ? -Math.Pow(2, Length - 1) : 0;
        double hi = signed ? Math.Pow(2, Length - 1) - 1 : Math.Pow(2, Length) - 1;
        return (lo, hi);
    }

    /// <summary>Lowest physical value.</summary>
    public double PhysMin
    {
        get
        {
            if (Minimum is double m) return m;
            if (IsFloat) return -1e6;
            var (lo, hi) = RawRange();
            return Math.Min(lo * F + O, hi * F + O);
        }
    }

    /// <summary>Highest physical value.</summary>
    public double PhysMax
    {
        get
        {
            if (Maximum is double m) return m;
            if (IsFloat) return 1e6;
            var (lo, hi) = RawRange();
            return Math.Max(lo * F + O, hi * F + O);
        }
    }

    /// <summary>Number of decimals that the factor allows.</summary>
    public int Decimals
    {
        get
        {
            double f = F;
            if (Math.Abs(f - Math.Round(f)) < 1e-12) return 0;
            return Math.Clamp(-(int)Math.Floor(Math.Log10(f)), 0, 4);
        }
    }

    /// <summary>Enum entries as (physical value, label), sorted by value.</summary>
    public IReadOnlyList<(double Value, string Label)> EnumEntries =>
        Enum is null
            ? Array.Empty<(double, string)>()
            : Enum.Select(kv => (double.Parse(kv.Key, CultureInfo.InvariantCulture) * F + O, kv.Value))
                  .OrderBy(e => e.Item1).ToList();

    /// <summary>Label for a physical value when the signal is an enum.</summary>
    public string? EnumLabel(double v)
    {
        if (Enum is null) return null;
        double raw = (v - O) / F;
        double r = Math.Round(raw);
        if (Math.Abs(raw - r) > 1e-9) return null;
        return Enum.TryGetValue(((long)r).ToString(CultureInfo.InvariantCulture), out var l) ? l : null;
    }

    /// <summary>Formats a physical value with its enum label or unit.</summary>
    public string Format(double? v)
    {
        if (v is not double x || double.IsNaN(x)) return "—";
        var l = EnumLabel(x);
        if (l is not null) return l;
        var txt = x.ToString("F" + Decimals, CultureInfo.InvariantCulture);
        return string.IsNullOrEmpty(Unit) ? txt : $"{txt} {Unit}";
    }
}

public sealed class SomeIpDef
{
    public string Service { get; set; } = "";
    public string Method { get; set; } = "";
    public int Instance { get; set; }
}

public sealed class E2eDef
{
    public string CounterSignal { get; set; } = "";
    public string CrcSignal { get; set; } = "";
    public int DataId { get; set; }
}

public sealed class PduDef
{
    public string Name { get; set; } = "";
    public string Id { get; set; } = "";
    public int Length { get; set; }
    public string Direction { get; set; } = "tx";
    public int? CycleMs { get; set; }
    public int? TimeoutMs { get; set; }
    public bool? SendOnChange { get; set; }
    public string? Transport { get; set; }
    public string? Description { get; set; }
    public SomeIpDef? Someip { get; set; }
    public E2eDef? E2e { get; set; }
    public List<SignalDef> Signals { get; set; } = new();
}

public sealed class ControlDef
{
    public string Name { get; set; } = "";
    public string Type { get; set; } = "button";
    public string Signal { get; set; } = "";
    public string Group { get; set; } = "";
    public string? Label { get; set; }
    public double? OnValue { get; set; }
    public double? OffValue { get; set; }
    public double? Step { get; set; }
    public bool? Wrap { get; set; }
    public string? PushSignal { get; set; }
    public string? XSignal { get; set; }
    public string? YSignal { get; set; }
    public string? Shortcut { get; set; }
    public string DisplayName => string.IsNullOrEmpty(Label) ? Name : Label!;
}

/// <summary>Transport settings; extra keys are kept so they round-trip unchanged.</summary>
public sealed class TransportConfig
{
    public string Name { get; set; } = "";
    public string Type { get; set; } = "udp";
    public string Protocol { get; set; } = "soad";
    public string Remote { get; set; } = "";
    public string Listen { get; set; } = "";
    public string? Multicast { get; set; }
    public string? Interface { get; set; }
    public bool? MirrorAll { get; set; }
    [JsonExtensionData] public Dictionary<string, System.Text.Json.JsonElement>? Extra { get; set; }
}

public sealed class DatabaseInfo
{
    public string Name { get; set; } = "";
    public string Version { get; set; } = "";
    public string? Description { get; set; }
}

/// <summary>The engine's full model: database, transports, PDUs and controls.</summary>
public sealed class HmiModel
{
    public DatabaseInfo Database { get; set; } = new();
    public string Role { get; set; } = "hmi";
    public List<TransportConfig> Transports { get; set; } = new();
    public List<PduDef> Pdus { get; set; } = new();
    public List<ControlDef> Controls { get; set; } = new();

    readonly Dictionary<string, SignalDef> _signals = new(StringComparer.Ordinal);

    /// <summary>All signals by name.</summary>
    public IReadOnlyDictionary<string, SignalDef> Signals => _signals;

    internal void Index()
    {
        _signals.Clear();
        foreach (var p in Pdus)
            foreach (var s in p.Signals)
            {
                s.Pdu = p.Name;
                s.Direction = p.Direction;
                _signals[s.Name] = s;
            }
    }

    public SignalDef? Signal(string name) => _signals.TryGetValue(name, out var s) ? s : null;
    public ControlDef? Control(string name) => Controls.FirstOrDefault(c => c.Name == name);
}

public sealed class TransportStatus
{
    public string Name { get; set; } = "";
    public string Type { get; set; } = "";
    public string Protocol { get; set; } = "";
    public string Remote { get; set; } = "";
    public string Listen { get; set; } = "";
    public string Describe { get; set; } = "";
    public bool Connected { get; set; }
    public long TxFrames { get; set; }
    public long RxFrames { get; set; }
    public long TxBytes { get; set; }
    public long RxBytes { get; set; }
    public long Errors { get; set; }
    public string LastError { get; set; } = "";
}

public sealed class PduStatus
{
    public string Name { get; set; } = "";
    public long Tx { get; set; }
    public long Rx { get; set; }
    public bool TimedOut { get; set; }
    public long E2eErrors { get; set; }
    public bool Paused { get; set; }
    public bool Sending { get; set; }
}

/// <summary>Periodic engine status (sent every 500 ms).</summary>
public sealed class EngineStatus
{
    public bool Running { get; set; }
    public string Role { get; set; } = "";
    public double Uptime { get; set; }
    public bool VehicleModel { get; set; }
    public bool ScenarioRunning { get; set; }
    public bool ReplayRunning { get; set; }
    public string Recording { get; set; } = "";
    public List<TransportStatus> Transports { get; set; } = new();
    public List<PduStatus> Pdus { get; set; } = new();
}

public sealed class TestLogEntry
{
    public double T { get; set; }
    public string Text { get; set; } = "";
    public bool? Ok { get; set; }
}

public sealed class TestResult
{
    public string Name { get; set; } = "";
    public string Status { get; set; } = "";
    public double Duration { get; set; }
    public string Message { get; set; } = "";
    public List<TestLogEntry> Log { get; set; } = new();
}

/// <summary>Result of a scenario (one test suite).</summary>
public sealed class SuiteResult
{
    public string Name { get; set; } = "";
    public int Passed { get; set; }
    public int Failed { get; set; }
    public int Errors { get; set; }
    public int Skipped { get; set; }
    public double Duration { get; set; }
    public List<TestResult> Tests { get; set; } = new();
    public List<string>? Reports { get; set; }
    public bool Success => Failed == 0 && Errors == 0;
}

public sealed class ScenarioInfo
{
    public string File { get; set; } = "";
    public string? Name { get; set; }
    public string? Description { get; set; }
    public int Tests { get; set; }
    public string? Error { get; set; }
}

/// <summary>A frame on the wire (only sent while trace is on).</summary>
public sealed class Frame
{
    public double T { get; set; }
    public string Dir { get; set; } = "";
    public string Pdu { get; set; } = "";
    public long Id { get; set; }
    public string Data { get; set; } = "";
    public string Transport { get; set; } = "";
    public string Source { get; set; } = "";
    public bool? E2eOk { get; set; }
}

/// <summary>Raised when the engine reports that an RX PDU stopped arriving.</summary>
public sealed class TimeoutEvent
{
    public string Pdu { get; set; } = "";
    public long Id { get; set; }
    public bool TimedOut { get; set; }
}

/// <summary>Error reply from the engine.</summary>
public sealed class HmiApiException(string message) : Exception(message);
