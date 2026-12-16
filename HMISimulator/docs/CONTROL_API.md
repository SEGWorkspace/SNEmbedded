# Control API

The engine serves the browser panel and a JSON API. By default it listens on
`127.0.0.1:8600`. Use `--control 0.0.0.0:8600` to allow other PCs to connect. The API has no
authentication, so open it only on a test network.

| Endpoint | Use |
|---|---|
| `ws://HOST:8600/api/ws` | WebSocket: requests, replies and pushed events (used by the panel and the SDKs) |
| `GET /api/model` | Database, transports, PDUs, controls |
| `GET /api/status` | Engine status |
| `GET /api/values` | Current physical value of every signal |
| `POST /api/command` | One request as a JSON body; the reply is the response (HTTP 400 on error) |

```sh
curl -s -X POST localhost:8600/api/command -d '{"cmd":"set","signal":"GearPosition","value":"D"}'
```

## Requests

Send `{"cmd": "...", "id": 7, ...args}`. The reply is `{"type": "reply", "id": 7, "ok": true, ...}`
or `{"type": "reply", "id": 7, "ok": false, "error": "..."}`. `id` is optional and is echoed back.

| cmd | Arguments | Reply fields |
|---|---|---|
| `hello` / `model` | | `model`, `values`, `status` |
| `status` | | `status` |
| `get` | `signal`, or `signals: [..]`, or nothing (all) | `value` + `label`, or `values` |
| `set` | `signal` + `value`, or `values: {Sig: value}` | `value` (single set) |
| `press` | `control` or `signal`, `duration` (s, default 0.15), `value` | |
| `rotate` | `control` or `signal`, `steps` | |
| `touch` | `control`, `x`, `y`, `pressed` (default true) | |
| `pause_pdu` | `pdu`, `paused` (default true) | |
| `send_pdu` | `pdu` | |
| `reset` | | all signals back to `initial` |
| `vehicle_model` | `enabled` | `enabled` |
| `trace` | `enabled` | turns `frames` events on for this connection |
| `engine` | `action`: `start` or `stop` | |
| `configure_transports` | `transports: [ {name, type, protocol, remote, listen, ...} ]` | restarts the engine with them |
| `scenario_list` | | `scenarios: [{file, name, description, tests}]` |
| `scenario_get` | `file` | `scenario` |
| `scenario_run` | `file` (in the scenario folder) or `scenario` (inline JSON) | `name`; the result arrives as an event |
| `scenario_stop` | | |
| `scenario_result` | | `result` (last run) |
| `record_start` | `file` (optional) | `file` |
| `record_stop` | | `file`, `frames` |
| `replay` | `file`, `speed` (1.0), `direction` (`tx`, `rx`, `all`) | |
| `replay_stop` | | |
| `connector` | | `connector`: `name`, `customer`, `version`, `vehicle_db_name`, `tx_updates`, `rx_updates`, `errors`, `last_error`, `rules[]` (`dir`, `kind`, `conversion`, `note`, `from[]`/`to[]` with live `signal`, `value`, `text`, `pdu`), `vehicle_pdus[]`. Errors when the engine runs without `--connector`. |

Signal mapper commands (used by `mapper.html`; file names are relative to the mapper folder
and cannot leave it):

| cmd | Arguments | Reply fields |
|---|---|---|
| `mapper_info` | | `units[]`, `folder`, `hmi` |
| `mapper_list` | | `profiles[]` (`file`, `name`, `customer`, `rules`), `databases[]` (`file`, `name`, `format`) |
| `mapper_open` | `file` (profile) | `profile`, `vehicle` (`raw`, `view`, `warnings`), `vehicle_file` |
| `mapper_load_db` | `file`, or `text` + `format` (`json`/`dbc`) + `name`; `rx_nodes[]` for DBC | `vehicle` |
| `mapper_auto` | `vehicle_db` | `profile` (generated rules) |
| `mapper_suggest` | `vehicle_db`, `dir`, `from`, `to` | `rule` (unit and enum map guessed) |
| `mapper_check` | `profile`, `vehicle_db` | `issues[]`, `rules[]` (`dir`, `index`, `summary`), `errors`, `warnings` |
| `mapper_preview` | `profile`, `vehicle_db`, `dir`, `index`, `inputs` | `outputs[]` (`signal`, `value`, `text`, `clamped`) |
| `mapper_save` | `name`, `profile`, `vehicle_db`, `target` (`type`, `protocol`, `remote`, `listen`), `overwrite` | `saved`, `folder`, `files[]` (`name`, `path`, `content`); `exists` when the folder is there and `overwrite` is false |

Values are physical. Enum signals accept labels (`"D"`) as well as numbers.

With `--connector`, every request still uses the fixed HMI signal names. `model.connector`
names the profile; `model.transports`, `status.transports` and `configure_transports` refer
to the customer (vehicle) link plus the HMI feed transports. See
[VEHICLE_CONNECTOR.md](VEHICLE_CONNECTOR.md).

## Events (pushed by the engine)

| type | When | Fields |
|---|---|---|
| `values` | every 50 ms, if something changed | `values: {Sig: number}` (changed signals only) |
| `status` | every 500 ms | `running`, `role`, `uptime`, `vehicle_model`, `scenario_running`, `replay_running`, `recording`, `transports[]` (tx/rx frames and bytes, errors, connected), `pdus[]` (tx, rx, timed_out, e2e_errors, paused), and with a connector `connector` (name, customer, tx_updates, rx_updates, errors, last_error) |
| `frames` | with trace on | `frames: [{t, dir, pdu, id, data (hex), transport, source, e2e_ok}]` |
| `timeout` | an RX PDU stops or resumes | `pdu`, `timed_out` |
| `scenario_log` | each scenario step | `test`, `t`, `text`, `ok` (true, false or null) |
| `scenario_test` | each finished test | `name`, `status`, `duration`, `message`, `log` |
| `scenario_result` | scenario finished | `name`, `passed`, `failed`, `errors`, `skipped`, `duration`, `tests`, `reports` |

## SDKs

**C#** (`windows/Magna.HmiSim.Client`, .NET 8):

```csharp
await using var hmi = await HmiClient.ConnectAsync("ws://127.0.0.1:8600/api/ws");
await hmi.SetAsync("GearPosition", "D");
await hmi.PressAsync("swc_volumeup");
await hmi.WaitUntilAsync("TGT_Volume", v => v >= 11, TimeSpan.FromSeconds(2));
var result = await hmi.RunScenarioAsync("04_warnings.json");
```

**Java** (`java/`, JDK 17+, `./build.sh` → `out/hmisim-client.jar`):

```java
try (HmiClient hmi = HmiClient.connect("ws://127.0.0.1:8600/api/ws")) {
    hmi.set("GearPosition", "D");
    hmi.press("swc_volumeup");
    hmi.waitUntil("TGT_Volume", v -> v >= 11, Duration.ofSeconds(2));
    Map<String, Object> result = hmi.runScenario("04_warnings.json", Duration.ofMinutes(5));
}
```

**Browser / TypeScript**: `web/src/api.ts` (`HmiApi`) is the client the panel uses.
