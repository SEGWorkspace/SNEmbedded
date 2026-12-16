# Scenarios

A scenario is a JSON test suite. `setup` runs before **every** test, `teardown` after every
test (also after a failure). Run scenarios from the panel (Scenarios tab), from the desktop
app, from the SDKs, or headless:

```sh
hmisim test scenarios/*.json --remote 192.168.1.50:50000 --report-dir reports [--only "Door open warning"]
```

Reports: `reports/hmi_report_<time>.xml` (JUnit, for Jenkins and GitLab), `.html` and
`.json`. The exit code is 0 when every test passed.

```jsonc
{
  "name": "Warnings and ADAS display",
  "description": "...",
  "setup":    [ {"set": {"Ignition": "ON", "GearPosition": "D"}}, {"wait": 0.3} ],
  "tests": [
    {"name": "Seatbelt chime above 10 km/h",
     "steps": [
       {"set": {"SeatBeltDriver": "Unfastened", "VehicleSpeed": 25}},
       {"expect": {"signal": "TGT_SeatbeltChime", "value": 1, "within": 1.0}}
     ]}
  ],
  "teardown": [ {"set": {"VehicleSpeed": 0}} ]
}
```

## Steps

| Step | Arguments | Does |
|---|---|---|
| `set` | `{"Sig": value, ...}` | Sets signals (numbers or enum labels) |
| `press` | `{"control"\|"signal", "duration": 0.1, "value", "release"}` | On, wait, off |
| `hold` / `release` | `{"control"\|"signal", "value"}` | Only on, or only off |
| `ramp` | `{"signal", "to", "from"?, "duration": 1.0, "step_ms": 50}` | Linear ramp |
| `rotate` | `{"control"\|"signal", "steps", "interval": 0.08}` | Rotary detents (negative = left) |
| `touch` | `{"control", "x", "y", "duration": 0.1}` | Tap at pixel x, y |
| `swipe` | `{"control", "from": [x, y], "to": [x, y], "duration": 0.3}` | Drag |
| `wait` | seconds | Sleeps |
| `wait_until` | `{"signal", "op", "value", "tolerance", "timeout": 5}` | Waits, fails on timeout |
| `expect` | `{"signal", "op", "value", "tolerance", "within": 0}` | Checks now, or within N seconds |
| `expect_stable` | `{"signal", "op", "value", "duration": 1}` | Must hold for the whole duration |
| `expect_timeout` | `{"pdu", "state": true, "within"}` | Checks the RX timeout flag of a PDU |
| `pause_pdu` / `resume_pdu` | `"PDU"` | Stops or restarts cyclic sending (tests the target's timeout handling) |
| `send` | `"PDU"` | Sends a PDU once |
| `log` | text | Writes a line to the report |
| `repeat` | `{"count", "steps": [...]}` | Loops |

Operators (`op`): `==` (default), `!=`, `<`, `<=`, `>`, `>=`, `in` (value is a list),
`between` (value is `[lo, hi]`). Expected values may be enum labels.
`tolerance` widens `==`, `!=`, `<=` and `>=`.

## Tips

- Set the preconditions a test needs (gear, ignition, park brake) in the test itself or in
  `setup`. `setup` runs again before every test, so the tests stay independent.
- Prefer `expect ... within` over fixed `wait`s: the test is faster and does not flake.
- Use `pause_pdu` + `expect_timeout` to check that the target handles a lost link.
