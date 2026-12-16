# Hardware and network setup

## Network

The simulator and the target talk over plain Ethernet. Use a dedicated NIC or VLAN for the
test bench when possible.

| Port | Direction | Purpose |
|---|---|---|
| UDP/TCP **50000** (target) | PC → target | Simulated HMI and vehicle PDUs (`--remote`) |
| UDP/TCP **50001** (PC) | target → PC | Target feedback PDUs (`--listen`) |
| UDP **30490** multicast 224.244.224.245 | both | SOME/IP-SD (only with `--protocol someip`) |
| TCP **8765** (PC) | PC → tools | VSS JSON feed (WebSocket), for HMI apps that consume VSS |
| TCP **8600** (PC) | tools → PC | Control panel and API (`--control`, localhost by default) |

All ports come from the signal database (`transports`) and can be overridden on the command
line or in the Target dialog of the panel or app.

## NVIDIA Thor (or any Linux target)

1. Give the PC and the board addresses in the same subnet, for example PC `192.168.1.10`
   and Thor `192.168.1.50`.
2. On Thor, build the C receiver. It needs only a C99 compiler:
   ```sh
   cd HMISimulator && cmake -S . -B build && cmake --build build --target hmi_thor_receiver hmi_fake_ecu
   ./build/hmi_thor_receiver --port 50000   # prints decoded signals (--all: every frame, --someip, --mcast GROUP)
   # or answer like an ECU:
   ./build/hmi_fake_ecu --port 50000 --reply 192.168.1.10:50001
   ```
   To integrate it into your own stack, add `target/c/src/hmi_target.c` and
   `target/c/generated/hmi_db.c` to your build. On each datagram, loop over
   `hmi_soad_next()` (or `hmi_someip_next()`) and look up the PDU with `hmi_find_pdu()`.
   Read signals with `hmi_get()`. Build answers with `hmi_set()` and `hmi_soad_pack()`.
   Watch for lost PDUs with `hmi_rx_seen()` / `hmi_rx_check_timeout()`. See
   `target/c/examples/fake_ecu.c` for a complete example.
3. On the PC:
   ```sh
   ./build/hmisim run --remote 192.168.1.50:50000 --listen 0.0.0.0:50001 --interface 192.168.1.10
   ```
4. The top bar shows "target answering" once feedback PDUs arrive. A PDU that stops
   arriving is flagged as a timeout in the PDU list, after `timeout_ms` from the database.

After you change the database, regenerate the C tables with
`hmisim export-c -o target/c/generated`.

### Thor with a customer signal set

If the Thor software expects the customer's own PDUs and signal names instead of the
simulator's, keep everything above and add a connector profile:
`hmisim run --connector customer_connector.json --remote <thor-ip>:<port>`. The
`--remote`/`--listen` options then set the customer link. See
[VEHICLE_CONNECTOR.md](VEHICLE_CONNECTOR.md).

## Windows PC to real hardware

Same as Linux. Run `hmisim.exe run --remote ...`, or use **Start local engine…** in
`MagnaHmiSimulator.exe`. Allow `hmisim.exe` through Windows Defender Firewall for UDP 50001
(inbound). Windows asks the first time it listens. On Windows the engine raises the timer
resolution to 1 ms so that 10 ms cycles hold.

## Simulation to simulation (two PCs)

PC A (HMI side, e.g. Windows):
```
hmisim.exe run --remote 192.168.1.21:50000 --listen 0.0.0.0:50001
```
PC B (target side, Linux or Windows):
```
hmisim ecu --listen 0.0.0.0:50000 --remote 192.168.1.20:50001
```
`hmisim ecu` answers with the `ecu_rules` of the database. For example, the gear is
mirrored to `TGT_DisplayedGear`, Vol +/- changes `TGT_Volume`, and the seatbelt chime turns
on above 10 km/h. Run `hmisim monitor --listen 0.0.0.0:50000` on any PC to watch the raw
traffic.

## Other transports

| Need | Option |
|---|---|
| Target connects to the PC over TCP | `--transport tcp_server --listen 0.0.0.0:50000` |
| PC connects to the target over TCP | `--transport tcp_client --remote 192.168.1.50:50000` |
| SOME/IP events with service discovery | `--protocol someip` (service/method ids per PDU in the database) |
| Several targets on one segment | UDP broadcast/multicast remote address, e.g. `--remote 239.1.1.1:50000 --interface 192.168.1.10` |
| HMI app reads VSS JSON | connect to `ws://PC:8765`. Each message is one PDU: `{"type":"signals","pdu":"VEH_Powertrain","id":288,"ts":...,"seq":...,"source":"simulated","clock":"host","values":{"Vehicle.Speed":80,"Vehicle.Powertrain.Transmission.SelectedGear":"D",...}}`. Keys are VSS paths, or signal names where no path is set. `source` is `replay` during replays. |
