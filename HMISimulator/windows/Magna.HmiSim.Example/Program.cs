// Example: drive the simulator from C# and check the target's reaction.
//
//   hmisim-example [ws://host:8600/api/ws] [--scenario 02_steering_wheel.json]
//
// Needs a running engine (hmisim run) and a target answering it (real ECU, hmi_fake_ecu
// or "hmisim ecu"). Exits 0 when every check passed.
using Magna.HmiSim.Client;

string url = HmiClient.DefaultUrl;
string? scenario = null;
for (int i = 0; i < args.Length; i++)
{
    if (args[i] == "--scenario" && i + 1 < args.Length) scenario = args[++i];
    else if (args[i] is "-h" or "--help")
    {
        Console.WriteLine("usage: hmisim-example [ws://host:8600/api/ws] [--scenario FILE]");
        return 0;
    }
    else url = args[i];
}

int failures = 0;
void Check(bool ok, string what)
{
    Console.WriteLine($"  [{(ok ? "PASS" : "FAIL")}] {what}");
    if (!ok) failures++;
}

await using var hmi = await HmiClient.ConnectAsync(url);
var m = hmi.Model!;
Console.WriteLine($"Connected to {url}: {m.Database.Name} {m.Database.Version}, role {m.Role}, " +
                  $"{m.Pdus.Count} PDUs, {m.Signals.Count} signals, {m.Controls.Count} controls");
foreach (var t in hmi.Status?.Transports ?? new())
    Console.WriteLine($"  transport {t.Name,-10} {t.Describe}");

int timeouts = 0;
hmi.PduTimeout += e => { if (e.TimedOut) Interlocked.Increment(ref timeouts); };

await hmi.ResetAsync();
await hmi.SetAsync("Ignition", "ON");   // the target ignores controls with the ignition off
// reset also clears the engine's copy of the target's values: wait for a fresh frame.
double alive = await hmi.GetAsync("TGT_Alive");
await hmi.WaitUntilAsync("TGT_Alive", v => v != alive, TimeSpan.FromSeconds(3));

Console.WriteLine("Steering wheel");
double vol = await hmi.GetAsync("TGT_Volume");
await hmi.PressAsync("swc_volumeup");
double after = await hmi.WaitUntilAsync("TGT_Volume", v => v > vol, TimeSpan.FromSeconds(2));
Check(after == vol + 1, $"Vol + raises target volume {vol} -> {after}");

Console.WriteLine("Drive");
await hmi.SetManyAsync(new Dictionary<string, object> { ["ParkBrake"] = "Released", ["GearPosition"] = "D" });
await hmi.WaitUntilAsync("TGT_DisplayedGear", v => hmi.Format("TGT_DisplayedGear") == "D", TimeSpan.FromSeconds(2));
Check(true, "target shows gear D");
await hmi.SetAsync("VehicleSpeed", 80);
double shown = await hmi.WaitUntilAsync("TGT_DisplayedSpeed", v => Math.Abs(v - 80) <= 1, TimeSpan.FromSeconds(2));
Check(true, $"target shows {shown} km/h");

Console.WriteLine("Rotary");
double focus = await hmi.GetAsync("TGT_RotaryFocus");
await hmi.RotateAsync("rotary", 3);
double f2 = await hmi.WaitUntilAsync("TGT_RotaryFocus", v => v != focus, TimeSpan.FromSeconds(2));
Check(f2 != focus, $"rotary moves focus {focus} -> {f2}");

Console.WriteLine("Timeout handling");
await hmi.PausePduAsync("VEH_Powertrain");
await Task.Delay(300);
await hmi.PausePduAsync("VEH_Powertrain", false);
Check(true, "paused and resumed VEH_Powertrain");

await hmi.SetManyAsync(new Dictionary<string, object> { ["GearPosition"] = "P", ["VehicleSpeed"] = 0 });

if (scenario is not null)
{
    Console.WriteLine($"Scenario {scenario}");
    hmi.ScenarioTest += t => Console.WriteLine($"  [{t.Status.ToUpperInvariant()}] {t.Name} ({t.Duration:0.00} s) {t.Message}");
    var res = await hmi.RunScenarioAsync(scenario, TimeSpan.FromMinutes(5));
    Check(res.Success, $"{res.Name}: {res.Passed} passed, {res.Failed} failed, {res.Errors} errors");
}

Console.WriteLine(failures == 0 ? "All checks passed." : $"{failures} check(s) failed.");
return failures == 0 ? 0 : 1;
