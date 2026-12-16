using System.Diagnostics;

namespace Magna.HmiSim.Desktop;

/// <summary>Starts and stops a local hmisim.exe so the desktop app works stand-alone.</summary>
sealed class EngineLauncher : IDisposable
{
    Process? _p;

    public event Action<string>? Output;
    public event Action<int>? Exited;
    public bool Running => _p is { HasExited: false };

    /// <summary>Looks for hmisim(.exe) next to the app, in ..\bin, or in the repository build folder.</summary>
    public static string? FindEngine()
    {
        string exe = OperatingSystem.IsWindows() ? "hmisim.exe" : "hmisim";
        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        for (int up = 0; dir is not null && up < 7; up++, dir = dir.Parent)
        {
            foreach (var rel in new[] { exe, Path.Combine("bin", exe), Path.Combine("build", exe), Path.Combine("build", "Release", exe), Path.Combine("build-windows", exe) })
            {
                var p = Path.Combine(dir.FullName, rel);
                if (File.Exists(p)) return p;
            }
        }
        return null;
    }

    public void Start(string exePath, EngineSettings s)
    {
        if (Running) throw new InvalidOperationException("engine already running");
        var psi = new ProcessStartInfo(exePath)
        {
            UseShellExecute = false,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            CreateNoWindow = true,
            WorkingDirectory = Path.GetDirectoryName(exePath) ?? Environment.CurrentDirectory,
        };
        psi.ArgumentList.Add(s.Role == "target" ? "ecu" : "run");
        if (!string.IsNullOrWhiteSpace(s.Database)) { psi.ArgumentList.Add("--db"); psi.ArgumentList.Add(s.Database); }
        if (!string.IsNullOrWhiteSpace(s.Remote)) { psi.ArgumentList.Add("--remote"); psi.ArgumentList.Add(s.Remote); }
        if (!string.IsNullOrWhiteSpace(s.Listen)) { psi.ArgumentList.Add("--listen"); psi.ArgumentList.Add(s.Listen); }
        if (!string.IsNullOrWhiteSpace(s.Interface)) { psi.ArgumentList.Add("--interface"); psi.ArgumentList.Add(s.Interface); }
        psi.ArgumentList.Add("--protocol"); psi.ArgumentList.Add(s.Protocol);
        psi.ArgumentList.Add("--transport"); psi.ArgumentList.Add(s.Transport);
        psi.ArgumentList.Add("--control"); psi.ArgumentList.Add(s.Control);
        var p = new Process { StartInfo = psi, EnableRaisingEvents = true };
        p.OutputDataReceived += (_, e) => { if (e.Data is not null) Output?.Invoke(e.Data); };
        p.ErrorDataReceived += (_, e) => { if (e.Data is not null) Output?.Invoke(e.Data); };
        p.Exited += (_, _) => Exited?.Invoke(p.ExitCode);
        p.Start();
        p.BeginOutputReadLine();
        p.BeginErrorReadLine();
        _p = p;
        Output?.Invoke($"started {exePath} {string.Join(' ', psi.ArgumentList)}");
    }

    public void Stop()
    {
        if (_p is null) return;
        try
        {
            if (!_p.HasExited)
            {
                _p.Kill(entireProcessTree: true);
                _p.WaitForExit(2000);
            }
        }
        catch (InvalidOperationException) { }
        _p.Dispose();
        _p = null;
    }

    public void Dispose() => Stop();
}

/// <summary>How to start the local engine and where the target is.</summary>
sealed class EngineSettings
{
    public string Role { get; set; } = "hmi";
    public string Database { get; set; } = "";
    public string Remote { get; set; } = "192.168.1.50:50000";
    public string Listen { get; set; } = "0.0.0.0:50001";
    public string Interface { get; set; } = "";
    public string Protocol { get; set; } = "soad";
    public string Transport { get; set; } = "udp";
    public string Control { get; set; } = "127.0.0.1:8600";
}
