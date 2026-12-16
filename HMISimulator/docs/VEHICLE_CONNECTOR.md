# Vehicle data connector

The connector is a conversion layer inside the simulator. On one side is the HMI signal set,
which is fixed. On the other side is whatever signal set a customer's target (NVIDIA Thor,
an ECU, or a rig) expects. You write one profile per customer. The panel, scenarios, SDKs and
reports keep using the same HMI signal names and units for every customer.

```
            fixed, never changes                 one file per customer                 customer specific
 ┌─────────────────────────────────┐   ┌──────────────────────────────────┐   ┌───────────────────────────────┐
 │ HMI engine  (config/magna_hmi)  │   │ connector profile                │   │ vehicle engine (customer DB)  │
 │ VehicleSpeed  km/h              │tx │ VehicleSpeed -> VehSpd_Mps       │   │ VEH_Dynamics 0x1F0  m/s, 0.01 │──► Thor
 │ GearPosition  P/R/N/D/S         │──►│   unit km/h->m/s                 │──►│ Gear_Sel PARK/REVERSE/...     │   UDP/TCP
 │ SWC_VolumeUp  (16 bits)         │   │ 16 buttons -> SWS_BtnCode (enc.) │   │ SWS_BtnCode, E2E, own PDU ids │   SoAd /
 │ TGT_DisplayedSpeed km/h         │◄──│ Disp_Spd_Mph -> km/h, round 1    │◄──│ IVI_Display 0x4A0  mph        │◄── SOME/IP
 │ panel · scenarios · SDKs · VSS  │rx │ Wrn_Bits -> 4 warnings (unpack)  │   │ timeouts, E2E checks          │
 └─────────────────────────────────┘   └──────────────────────────────────┘   └───────────────────────────────┘
```

Two engines run in one process:

* The **HMI engine** holds the canonical database. Its link is an internal transport named
  `connector`. Feed transports (`mirror_all`, such as the VSS WebSocket feed) stay on it.
* The **vehicle engine** holds the customer database and owns the real network link,
  PDU ids, cycle times, E2E protection and RX timeouts.

Every HMI value change runs through the **tx rules** and is written to the vehicle engine.
Every frame the vehicle engine receives runs through the **rx rules** and is delivered to the
HMI engine, with its RX counters, timeout and recovery state. Pausing or sending an HMI PDU
pauses or sends the vehicle PDUs it feeds, so fault-injection scenarios keep working.

## Run with a connector

```bash
# fake customer target (for a desk test; on real hardware Thor plays this part)
hmisim ecu --db config/connectors/example_oem_vehicle.json --listen 0.0.0.0:50000 --remote 127.0.0.1:50001

# simulator, panel and API, converting to the customer signal set
hmisim run  --connector config/connectors/example_oem_connector.json
hmisim test scenarios/*.json --connector config/connectors/example_oem_connector.json
```

`--remote`, `--listen`, `--protocol` and the Target dialog in the panel change the **vehicle**
link, which is the one that reaches the hardware. `--connector` works with `run`, `test`,
`replay` and `send`.

The panel shows the connector name in the top bar and adds a **Mapping** tab. That tab lists
every rule with the live HMI value, the conversion and the live vehicle value, plus the state
of every vehicle PDU (sent and received counts, timeout, paused).

## Profile file

```json
{
  "connector": {"name": "Example OEM connector", "customer": "Example OEM", "version": "1.0"},
  "vehicle_db": "example_oem_vehicle.json",
  "tx": [ ... rules HMI -> vehicle ... ],
  "rx": [ ... rules vehicle -> HMI ... ]
}
```

`vehicle_db` is a normal signal database (JSON, or DBC through `hmisim import`), resolved
relative to the profile file. Its `transports` describe the customer's link.

### Rule kinds

| kind | Shape | Use |
|---|---|---|
| `direct` (default) | `{"from": "A", "to": "B", ...steps}` | One signal to one signal, with optional conversion steps |
| `encode` | `{"kind": "encode", "from": [A, B, ...], "to": "Code", "codes": {"A": "VOL_UP"}, "none": "NONE"}` | Many flags to one code. The first active flag wins. |
| `decode` | `{"kind": "decode", "from": "Code", "to": [A, B], "codes": {...}}` | One code to many flags |
| `pack_bits` | `{"kind": "pack_bits", "from": [A, B, ...], "to": "Bits"}` | Flags to a bit field (A = bit 0) |
| `unpack_bits` | `{"kind": "unpack_bits", "from": "Bits", "to": [A, B, ...]}` | Bit field to flags |
| `const` | `{"kind": "const", "to": "Variant", "value": 3}` | Fixed value the customer needs, such as a variant code |

### Conversion steps

Shorthand keys on a rule are applied in this order: `unit`, `map`, `scale`, `offset`,
`lookup`, `invert`, `threshold`, `round`, `clamp`. To use another order, give a list:
`"convert": [{"scale": 0.392}, {"round": 1}, {"clamp": [0, 100]}]`.

| Step | Example | Effect |
|---|---|---|
| `unit` | `"km/h->m/s"` | km/h, m/s, mph, km, mi, degC, degF, %, ratio, kW, W, s, ms, bar, kPa |
| `scale` / `offset` | `0.5` / `-40` | y = x·scale, y = x + offset |
| `map` | `{"P": "PARK", "R": "REVERSE", "default": "INIT"}` | Enum to enum, matched by label, then by number, then `default` |
| `lookup` | `[[0, 0], [255, 100]]` | Linear interpolation, clamped at the ends |
| `invert` | `true` | 0 ↔ 1 |
| `threshold` | `50` | ≥ 50 → 1, else 0 |
| `round` | `0.5` | Round to a step |
| `clamp` | `[0, 40]` | Limit the range |

Values are physical on both sides. The codec still applies each database's own factor,
offset, length, byte order and signedness, so a rule never deals with raw bits.

## Signal mapper (graphical)

Open **Signal mapper ↗** in the control panel or the Windows app, or browse to
`http://127.0.0.1:8600/mapper.html`. It edits the same profile files as the text editor
would, and it is the easiest way to write one for a new customer:

1. **Open… → Customer databases** loads the customer's JSON database or a DBC file from the
   mapper folder (`config/connectors`, or `--mapper-dir`). **From this computer** uploads one.
   For a DBC, list the target's node names (for example `THOR`). Their messages become RX.
   The ⇄ button on a PDU swaps its direction if the import got it wrong.
2. **Auto-match** draws the wires that match by name or VSS path.
3. Drag from the ● of a signal to a signal on the other side. TX wires (gold) go from an HMI
   input to a customer signal the simulator sends. RX wires (green) go from a customer signal
   the target sends to HMI feedback. The mapper refuses wires in the wrong direction.
   * Several HMI buttons dropped on one enum signal make an `encode` rule (button code), and
     the mapper guesses each code from the names. On a plain signal they make `pack_bits`.
   * Several HMI flags taken from one customer signal make `decode` or `unpack_bits`.
   * Clicking a ● and then a signal on the other side also connects them.
4. Click a wire or a mapped signal to edit the rule: kind, conversion steps (unit, enum map
   with a drop-down per label, scale, offset, lookup, round, clamp…), codes, note. **Try it**
   runs the conversion in the engine with values you type.
5. The **Check** panel runs `connector check` on every change. It shows errors, warnings and
   coverage meters (click a meter to list what is still unmapped).
6. **Generate HIL files** asks for the target link (transport, protocol, Thor address, local
   port) and writes a folder in the mapper folder:

| File | Use |
|---|---|
| `<name>_connector.json` | Connector profile |
| `<name>_vehicle.json` | Customer database with the target link |
| `run_hil.sh` / `.bat` | Simulator, panel and API against the target |
| `run_tests.sh` / `.bat` | Scenarios headless through the connector, reports in `reports/` |
| `run_fake_ecu.sh` / `.bat` | Fake customer target for a desk test (UDP links) |
| `README.md` | What was generated and how to run it |

The same files can be downloaded one by one or as a ZIP. **Open… → Saved mappings** reopens
a profile together with its database. The window also keeps the work in the browser between
visits; Ctrl+Z undoes, Delete removes the selected rule.

`config/connectors/example_customer.dbc` is a small DBC to try it with (target node `THOR`).

## Tools

```bash
hmisim connector init    --vehicle-db customer.json -o customer_connector.json  # draft profile: matches by name/VSS, TODO lists
hmisim connector check   --connector customer_connector.json                    # errors, warnings, coverage; exit 1 on errors
hmisim connector convert --connector customer_connector.json --set VehicleSpeed=100 --set GearPosition=D --rx Wrn_Bits=6
```

`check` finds unknown signals, rules that go the wrong direction, enum labels that do not
exist, TODO entries left by `init`, bit fields that are too small, ranges that will be
clamped, units that differ without a conversion, enums without a map, and signals written by
two rules. It also reports coverage: HMI signals that are not sent, HMI feedback that nothing
feeds, and vehicle signals left at their initial value. The engine refuses to start with a
profile that has errors.

`convert` is a dry run. It shows the vehicle PDU bytes that the given HMI values produce, and
the HMI values that given vehicle values produce, without any network.

## Example

`config/connectors/example_oem_vehicle.json` is an invented customer network: 12 PDUs and
70 signals with other ids, names, units (m/s, mph, miles, °F), enums, bit fields and a
button code instead of button bits. `config/connectors/example_oem_connector.json` maps it
with 56 tx and 11 rx rules. All 16 example scenarios pass unchanged through this connector
against `hmisim ecu` on the customer database.

## Limits

* E2E on the vehicle side supports the profile the engine has (counter + CRC-8 SAE J1850).
  Other E2E profiles need adding to the engine.
* ARXML import is not built in. Import DBC with `hmisim import`, or write the customer
  database JSON (see [SIGNAL_DATABASE.md](SIGNAL_DATABASE.md)).
* One connector and one vehicle database per process. Run two `hmisim` processes on other
  control ports for two targets.
