# Signal database

The engine, the panel, the SDKs and the generated C tables all come from one JSON file. The
default is `config/magna_hmi.json`. Comments (`//`) and trailing commas are allowed. Check a
file with `hmisim validate --db FILE`. Convert a DBC file with
`hmisim import vehicle.dbc -o my_db.json --rx-node HMI`.

```jsonc
{
  "database": {"name": "Magna HMI", "version": "1.0"},
  "transports": [ ... ],
  "pdus": [ ... ],
  "controls": [ ... ],
  "vehicle_model": { ... },
  "ecu_rules": [ ... ]
}
```

## PDUs and signals

```jsonc
{
  "name": "HMI_SteeringWheel", "id": "0x100", "length": 8,
  "direction": "tx",            // tx = simulator -> target, rx = target -> simulator
  "cycle_ms": 20,               // 0 or absent = event only
  "send_on_change": true,       // also send right away when a signal changes (default true)
  "timeout_ms": 500,            // rx only: flag the PDU when it stops arriving
  "transport": "thor",          // optional: only this transport (default: all non-feed transports)
  "someip": {"service": "0x6001", "method": "0x8001", "instance": 1, "eventgroup": 1},
  "e2e": {"counter_signal": "SWC_Counter", "crc_signal": "SWC_Crc", "data_id": 256},
  "signals": [
    {"name": "GearPosition", "start_bit": 32, "length": 4,
     "byte_order": "intel",            // or "motorola" (DBC sawtooth numbering)
     "value_type": "unsigned",         // signed | float32 | float64
     "factor": 1, "offset": 0, "minimum": 0, "maximum": 4, "unit": "",
     "initial": 0,
     "enum": {"0": "P", "1": "R", "2": "N", "3": "D", "4": "S"},
     "vss": "Vehicle.Powertrain.Transmission.SelectedGear",
     "description": "Selected gear"}
  ]
}
```

Values are always physical: `raw * factor + offset`. Out-of-range values are clamped. You can
set enum signals by label (`"D"`) or by number.

**E2E**: before each send, the counter signal counts 0..2^n−1. The CRC signal gets CRC-8
SAE J1850 (poly 0x1D, init 0xFF, xor-out 0xFF) over `data_id` (2 bytes, little endian)
followed by the payload with the CRC byte set to 0. Received PDUs with E2E are checked and
errors are counted in the status.

## Transports

```jsonc
{"name": "thor", "type": "udp", "protocol": "soad",
 "remote": "192.168.1.50:50000", "listen": "0.0.0.0:50001",
 "interface": "192.168.1.10",   // optional NIC to bind / join multicast on
 "multicast": "239.1.1.1",      // optional group to join for receiving
 "bundle": true}                // pack several PDUs into one datagram (<= 1400 bytes)
```

| Field | Values |
|---|---|
| `type` | `udp`, `tcp_client`, `tcp_server`, `websocket_server`, `websocket_client`, `loopback` |
| `protocol` | `soad` (4-byte id + 4-byte length, big endian), `someip` (+ `someip_sd`, `someip_sd_group`, `someip_sd_port`, `someip_client_id`, `ttl`), `raw` (one PDU per datagram), `json` (VSS feed) |
| `mirror_all` | `true` for feeds: every TX PDU is sent here as well, regardless of `transport` |

## Controls

Controls tie a driver input to a signal and choose the widget in the panel and the desktop app.

| `type` | Behaviour | Extra fields |
|---|---|---|
| `button` | momentary, on while held | `on_value`, `off_value`, `shortcut` |
| `toggle` | latching two-state | `on_value`, `off_value` |
| `selector` | one of the enum entries | |
| `slider` | continuous, signal min..max | `step` |
| `number` | numeric entry | `step` |
| `rotary` | detents (+1/−1 per click) and push | `push_signal`, `step`, `wrap` |
| `touch` | press/move/release with coordinates | `x_signal`, `y_signal` |

`group` places the control on a card ("Steering wheel", "Drive", ...). `label` is the text
shown. `shortcut` uses browser key names (`"+"`, `"M"`, `"Enter"`, `"ArrowUp"`).

## Vehicle model

When enabled, the pedals and the gear drive `speed_signal`, `rpm_signal`, `odometer_signal`
and `soc_signal` (with `max_speed_kmh` and `battery_kwh`). Values you set yourself, such as a
fixed speed, are adopted and the model continues from them.

## ECU rules (fake target for sim-to-sim)

`hmisim ecu` answers from these rules:

```jsonc
{"on": {"signal": "SWC_VolumeUp", "edge": "rising"},              // rising | falling | change, or "value"
 "if": {"signal": "Ignition", "op": "in", "value": ["ACC", "ON"]}, // optional; a list = all must hold
 "set": {"TGT_Volume": {"add": 1}},                                // value | {"add": n} | {"copy": "Sig"}
 "else": {"TGT_Volume": {"add": 0}}}                               // optional, when the guard fails
{"mirror": {"from": "GearPosition", "to": "TGT_DisplayedGear", "factor": 1, "offset": 0}}
```

`if_any` takes a list where one condition must hold. Operators are the same as in scenarios.

After any change, regenerate the C tables for the target with
`hmisim export-c -o target/c/generated`.
