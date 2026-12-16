namespace Magna.HmiSim.Desktop;

static class Program
{
    /// <summary>
    /// MagnaHmiSimulator.exe [ws://host:8600/api/ws] [--engine path\to\hmisim.exe] [--autostart]
    /// </summary>
    [STAThread]
    static void Main(string[] args)
    {
        ApplicationConfiguration.Initialize();
        var opts = AppOptions.Parse(args);
        Application.Run(new MainForm(opts));
    }
}

sealed class AppOptions
{
    public string Url { get; set; } = Magna.HmiSim.Client.HmiClient.DefaultUrl;
    public string? EnginePath { get; set; }
    public bool AutoStart { get; set; }

    public static AppOptions Parse(string[] args)
    {
        var o = new AppOptions();
        for (int i = 0; i < args.Length; i++)
        {
            switch (args[i])
            {
                case "--engine" when i + 1 < args.Length: o.EnginePath = args[++i]; break;
                case "--autostart": o.AutoStart = true; break;
                default: if (args[i].StartsWith("ws", StringComparison.OrdinalIgnoreCase)) o.Url = args[i]; break;
            }
        }
        return o;
    }
}
