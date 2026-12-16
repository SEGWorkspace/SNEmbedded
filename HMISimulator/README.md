# Magna HMI HIL Simulator

A hardware-in-the-loop replacement for the physical HMI box. It simulates everything a
driver does (steering-wheel buttons, rotary controller, touch screen, pedals, gear lever,
climate, media, profiles, ADAS settings) and the vehicle signals around it. It encodes them
into PDUs from a signal database and sends them over Ethernet to real hardware such as an
**NVIDIA Thor** board or any ECU. It reads the target's answers back and checks them.

```
 ┌──────────────── Linux or Windows PC ────────────────┐            ┌──────── target ────────┐
 │  Browser panel (TS+CSS)   Windows app (C#)           │            │ NVIDIA Thor / ECU       │
 │  C# / Java SDK, scripts ──► control API (WebSocket)  │            │  hmi_target C library   │
 │                         ┌────────────────────────┐   │  Ethernet  │  (or your own stack)    │
 │                         │ hmisim engine (C++20)  │◄──┼──UDP/TCP──►│                         │
 │                         │ signal DB · scheduler  │   │ SoAd /     └─────────────────────────┘
 │                         │ E2E · scenarios · rec. │   │ SOME/IP
 │                         └────────────────────────┘   │ + VSS JSON feed over WebSocket
 └──────────────────────────────────────────────────────┘
```

Three ways to run it:

| Setup | What runs where |
|---|---|
| **HIL** | `hmisim run` on a Linux or Windows PC → Thor or ECU over Ethernet |
| **Sim-to-sim** | PC A runs `hmisim run` (HMI), PC B runs `hmisim ecu` (fake target), over the local network |
| **Desk test** | Everything on one PC with `hmi_fake_ecu` (C) or `hmisim ecu` on loopback |

Everything uses only standard libraries: the C++ STL and sockets, the C standard library,
the .NET base class library, the JDK, and the browser DOM. There is no third-party code.

## Components

| Folder | Language | What it is |
|---|---|---|
| `engine/` | C++20 | `hmisim`, the engine. It holds the signal database (JSON or DBC import), the bit-exact codec (Intel/Motorola, signed, float, scaling, enums), and PDU framing: AUTOSAR SoAd header, SOME/IP + SOME/IP-SD, raw. Transports are UDP (unicast, broadcast, multicast), TCP client/server and WebSocket. It also covers E2E (counter + CRC-8 J1850), cyclic/on-change scheduling, RX timeout monitoring, a vehicle model, scenarios with JUnit/HTML/JSON reports, record/replay, and the control server. |
| `target/c/` | C99 | `hmi_target` library for the target side (Thor, ECU, MCU). Generated signal tables, pack/unpack, E2E, SoAd/SOME/IP parsing, timeout. Includes `hmi_thor_receiver` and `hmi_fake_ecu` examples. |
| `web/` | TypeScript + CSS | Browser control panel, served by the engine at `http://127.0.0.1:8600/`. |
| `windows/` | C# (.NET 8) | `MagnaHmiSimulator.exe` WinForms desktop app, the `Magna.HmiSim.Client` SDK, and a console example. |
| `java/` | Java 17+ | `hmisim-client.jar` SDK and an example, for test benches written in Java. |
| `config/` | JSON | `magna_hmi.json`, the default signal database: 12 PDUs, 96 signals, 68 controls, ECU rules. |
| `config/connectors/` | JSON | Vehicle data connector example: a customer network database and the profile that maps it |
| `scenarios/` | JSON | Example test scenarios: link smoke test, steering wheel, drive cycle, warnings, rotary/touch/camera. |

## Quick start (Linux)

```sh
cd HMISimulator
./scripts/build.sh                 # engine, C library, tests, Java SDK (web/dist is prebuilt)

# terminal 1: a fake target on this PC
./build/hmi_fake_ecu               # listens on UDP 50000, answers to 127.0.0.1:50001

# terminal 2: the simulator
./build/hmisim run                 # open http://127.0.0.1:8600/
```

The in-vehicle view (instrument cluster and centre display) is at
`http://127.0.0.1:8600/vehicle.html`, or click **Vehicle view** in the panel. It draws what
the target reports (active screen, displayed speed and gear, volume, warnings). Clicks on the
centre display are sent to the target as real touch events.

Point it at real hardware:

```sh
./build/hmisim run --remote 192.168.1.50:50000 --listen 0.0.0.0:50001 --interface 192.168.1.10
```

Run the test scenarios headless, for example in CI:

```sh
./build/hmisim test scenarios/*.json --remote 192.168.1.50:50000 --report-dir reports
# exit code 0 = all passed; reports/hmi_report_*.xml|html|json
```

## Quick start (Windows)

```bat
cd HMISimulator
scripts\build_windows.bat          :: needs CMake + Visual Studio 2022 (or MinGW) and the .NET 8 SDK
windows\Magna.HmiSim.Desktop\bin\Release\net8.0-windows\MagnaHmiSimulator.exe
```

In the app, click **Start local engine…** and enter the target address. The app starts
`hmisim.exe` in the background and connects to it. You can also enter the address of an
engine running on another PC (`ws://192.168.1.20:8600/api/ws`) and click **Connect**. That
engine must listen on the network: `hmisim run --control 0.0.0.0:8600`.

The browser panel works on Windows too: run `build\Release\hmisim.exe run` and open
`http://127.0.0.1:8600/`.

## Engine commands

| Command | Use |
|---|---|
| `hmisim run` | Simulator with the control panel and API (role `hmi`) |
| `hmisim ecu` | Fake target with `ecu_rules` from the database, for sim-to-sim tests |
| `hmisim monitor` | Prints every decoded PDU it receives |
| `hmisim test FILE...` | Runs scenarios headless and writes reports |
| `hmisim replay FILE.jsonl` | Replays a recording |
| `hmisim send --set Sig=val` | Sends single values once (scripts) |
| `hmisim validate` / `import x.dbc` / `export-c` | Database tools; `export-c` regenerates `target/c/generated` |
| `hmisim connector init\|check\|convert` | Vehicle data connector tools (see below) |

Add `--connector profile.json` to `run`, `test`, `replay` or `send` to talk to a target that
uses a customer's own signal set. The HMI side keeps the fixed signal names; the connector
converts names, units, enums, codes and bit fields in both directions. The **Signal mapper**
window (`http://127.0.0.1:8600/mapper.html`) builds that profile by drawing wires between the
two signal lists and writes the profile, customer database and run scripts in one click.

`hmisim --help` lists every option.

## Documentation

- [Hardware and network setup](docs/HARDWARE_SETUP.md): Thor, ECU, Windows-to-Windows, ports, firewall
- [Signal database](docs/SIGNAL_DATABASE.md): PDUs, signals, controls, transports, E2E, ECU rules
- [Scenarios](docs/SCENARIOS.md): the test step reference
- [Control API](docs/CONTROL_API.md): the WebSocket/HTTP API used by the panel and the SDKs
- [Vehicle data connector](docs/VEHICLE_CONNECTOR.md): adapting the fixed HMI signals to a customer's Thor/ECU signal set, including the graphical **Signal mapper** (`/mapper.html`) that draws the mapping and generates the HIL files

## Tests

| Suite | Command | Result at commit time |
|---|---|---|
| Engine unit + integration | `./build/hmisim_tests` | 23 tests, 189 checks, 0 failed |
| C target library | `./build/hmi_target_tests` | 27 checks, 0 failed |
| Scenarios vs C fake ECU over UDP | `hmisim test scenarios/*.json` | 16/16 passed |
| Scenarios sim-to-sim (`hmisim ecu`) | same, against `hmisim ecu` | 16/16 passed |
| Scenarios through the connector | `hmisim test scenarios/*.json --connector config/connectors/example_oem_connector.json` vs `hmisim ecu` on the customer DB | 16/16 passed |
| Signal mapper end to end | generated folder: `run_fake_ecu.sh` + `run_tests.sh` | 16/16 passed |
| C# SDK live check | `dotnet windows/Magna.HmiSim.Example/bin/.../hmisim-example.dll` | all passed |
| Java SDK live check | `java -cp java/out/hmisim-client.jar com.magna.hmisim.example.Example` | all passed |

The Windows binaries (MinGW cross-build) and the WinForms app build with no warnings. They
have not been run on a Windows machine yet.
