package com.magna.hmisim.example;

import com.magna.hmisim.HmiClient;
import com.magna.hmisim.HmiException;
import java.time.Duration;
import java.util.List;
import java.util.Map;

/**
 * Drives the simulator from Java and checks the target's reaction.
 *
 * <pre>java -cp hmisim-client.jar com.magna.hmisim.example.Example [ws://host:8600/api/ws] [--scenario FILE]</pre>
 *
 * Needs a running engine (hmisim run) and a target answering it. Exits 0 when every check passed.
 */
public final class Example {
    private static int failures;

    private Example() {}

    private static void check(boolean ok, String what) {
        System.out.println("  [" + (ok ? "PASS" : "FAIL") + "] " + what);
        if (!ok) failures++;
    }

    @SuppressWarnings("unchecked")
    public static void main(String[] args) throws HmiException {
        String url = HmiClient.DEFAULT_URL;
        String scenario = null;
        for (int i = 0; i < args.length; i++) {
            if (args[i].equals("--scenario") && i + 1 < args.length) scenario = args[++i];
            else url = args[i];
        }
        try (HmiClient hmi = HmiClient.connect(url)) {
            Map<String, Object> db = (Map<String, Object>) hmi.model().get("database");
            System.out.println("Connected to " + url + ": " + db.get("name") + " " + db.get("version")
                    + ", role " + hmi.model().get("role"));
            for (Object t : (List<Object>) hmi.status().getOrDefault("transports", List.of()))
                System.out.println("  transport " + ((Map<String, Object>) t).get("describe"));

            hmi.reset();
            hmi.set("Ignition", "ON");  // the target ignores controls with the ignition off
            // reset also clears the engine's copy of the target's values: wait for a fresh frame.
            double alive = hmi.get("TGT_Alive");
            hmi.waitUntil("TGT_Alive", v -> v != alive, Duration.ofSeconds(3));

            System.out.println("Steering wheel");
            double vol = hmi.get("TGT_Volume");
            hmi.press("swc_volumeup");
            double after = hmi.waitUntil("TGT_Volume", v -> v > vol, Duration.ofSeconds(2));
            check(after == vol + 1, "Vol + raises target volume " + vol + " -> " + after);

            System.out.println("Drive");
            hmi.setMany(Map.of("ParkBrake", "Released", "GearPosition", "D"));
            hmi.waitUntil("TGT_DisplayedGear", v -> hmi.format("TGT_DisplayedGear").equals("D"), Duration.ofSeconds(2));
            check(true, "target shows gear D");
            hmi.set("VehicleSpeed", 80);
            double shown = hmi.waitUntil("TGT_DisplayedSpeed", v -> Math.abs(v - 80) <= 1, Duration.ofSeconds(2));
            check(true, "target shows " + shown + " km/h");

            System.out.println("Rotary");
            double focus = hmi.get("TGT_RotaryFocus");
            hmi.rotate("rotary", 2);
            double f2 = hmi.waitUntil("TGT_RotaryFocus", v -> v != focus, Duration.ofSeconds(2));
            check(f2 != focus, "rotary moves focus " + focus + " -> " + f2);

            hmi.setMany(Map.of("GearPosition", "P", "VehicleSpeed", 0));

            if (scenario != null) {
                System.out.println("Scenario " + scenario);
                hmi.onEvent((type, m) -> {
                    if (type.equals("scenario_test"))
                        System.out.println("  [" + String.valueOf(m.get("status")).toUpperCase() + "] " + m.get("name"));
                });
                Map<String, Object> r = hmi.runScenario(scenario, Duration.ofMinutes(5));
                double failed = ((Number) r.get("failed")).doubleValue() + ((Number) r.get("errors")).doubleValue();
                check(failed == 0, r.get("name") + ": " + ((Number) r.get("passed")).intValue() + " passed, " + (int) failed + " failed");
            }
        } catch (HmiException e) {
            System.out.println("  [FAIL] " + e.getMessage());
            failures++;
        }
        System.out.println(failures == 0 ? "All checks passed." : failures + " check(s) failed.");
        System.exit(failures == 0 ? 0 : 1);
    }
}
