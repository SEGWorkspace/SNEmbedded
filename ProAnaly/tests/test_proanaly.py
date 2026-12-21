"""ProAnaly tests: every planted defect in samples/demo_ecu is found, clean code stays quiet."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from proanaly.analysis.engine import RULES, analyze  # noqa: E402
from proanaly.config import Profile  # noqa: E402
from proanaly.project import load_project  # noqa: E402

DEMO = ROOT / "samples" / "demo_ecu"
CLEAN = ROOT / "tests" / "data" / "clean"


@pytest.fixture(scope="module")
def demo():
    p = Profile.load("cortex-m")
    m = load_project(DEMO, p, workers=1)
    analyze(m, p)
    return m


@pytest.fixture(scope="module")
def clean():
    p = Profile.load("cortex-m")
    m = load_project(CLEAN, p, workers=1)
    analyze(m, p)
    return m


def var(m, name):
    return next(v for v in m.variables.values() if v.name == name)


def fn(m, name):
    return next(f for f in m.functions.values() if f.name == name and f.is_defined)


def found(m, rule, file, line):
    return any(f.rule == rule and f.file.endswith(file) and f.line == line for f in m.findings)


# ---- model ---------------------------------------------------------------------------------------------------
def test_parses_without_errors(demo):
    assert demo.summary()["parse_errors"] == 0
    assert demo.summary()["functions"] == 16


def test_storage_classes(demo):
    assert var(demo, "g_rxCount").storage == "global"
    assert var(demo, "g_rxCount").in_header
    assert var(demo, "s_samples").storage == "file_static"
    assert var(demo, "scratch").storage == "local"
    assert var(demo, "divisor").storage == "param"
    assert var(demo, "s_gain").is_const


def test_sections_and_sizes(demo):
    assert var(demo, "s_gain").section == ".rodata" and var(demo, "s_gain").size == 20
    assert var(demo, "s_calibration").section == ".data"
    assert var(demo, "g_rxQueue").section == ".bss" and var(demo, "g_rxQueue").size == 64
    assert var(demo, "scratch").section == "stack"


def test_read_write_graph(demo):
    readers, writers = demo.readers_writers(var(demo, "g_rxCount").id)
    names = {demo.fname(f) for f in writers}
    assert names == {"CanRx_Isr", "CanRx_MainFunction"}
    r, w = demo.readers_writers(var(demo, "g_vehicleSpeed").id)
    assert {demo.fname(f) for f in w} == {"Sensor_MainFunction"}
    assert {demo.fname(f) for f in r} == {"Diag_MainFunction"}


def test_calls_and_macros(demo):
    assert "Diag_ShiftLog" in {demo.fname(c) for c in demo.callees(fn(demo, "Diag_MainFunction").id)}
    m = next(x for x in demo.macros.values() if x.name == "SENSOR_COUNT")
    assert m.expansions >= 4
    assert next(x for x in demo.macros.values() if x.name == "CLAMP").function_like


def test_stack(demo):
    assert fn(demo, "Diag_GetScratch").stack_frame == 40          # 32-byte buffer + 8 overhead
    assert fn(demo, "Diag_Checksum").recursive
    assert fn(demo, "CanRx_Isr").is_isr
    assert demo.memory["totals"]["worst_stack"] > 0


# ---- rules: every planted defect -----------------------------------------------------------------------------
PLANTED = [
    ("MEM-01", "sensor.c", 96), ("MEM-02", "sensor.c", 17), ("MEM-03", "can_rx.c", 20), ("MEM-04", "diag.c", 51),
    ("MEM-06", "diag.c", 39), ("MEM-06", "diag.c", 40), ("MEM-07", "sensor.c", 74), ("MEM-08", "diag.c", 16),
    ("LOOP-01", "sensor.c", 62), ("LOOP-02", "diag.c", 67), ("LOOP-03", "diag.c", 56), ("LOOP-04", "diag.c", 72),
    ("LOOP-06", "sensor.c", 68), ("INT-01", "sensor.c", 81), ("INT-02", "sensor.c", 77), ("INT-03", "sensor.c", 36),
    ("STR-01", "diag.c", 25), ("STR-04", "diag.c", 87), ("STR-04", "diag.c", 98),
    ("ARX-01", "swc_speed.c", 20), ("ARX-02", "swc_speed.c", 22), ("ARX-03", "SpeedMonitor.arxml", 56),
]


@pytest.mark.parametrize("rule,file,line", PLANTED)
def test_planted_defect_found(demo, rule, file, line):
    assert found(demo, rule, file, line), f"{rule} not reported at {file}:{line}"


def test_isr_shared_data(demo):
    syms = {f.symbol for f in demo.findings if f.rule == "SHR-01"}
    assert "g_rxCount" in syms


def test_no_false_alarms_on_demo(demo):
    # checked division, correct loop, fully initialised 'result' (if/else) must stay quiet
    assert not found(demo, "INT-03", "sensor.c", 45)
    assert not any(f.rule == "MEM-02" and f.line == 23 for f in demo.findings)
    assert not any(f.rule == "MEM-07" and f.symbol == "result" for f in demo.findings)


def test_clean_code_is_quiet(clean):
    serious = [f for f in clean.findings if f.severity in ("Critical", "High", "Medium")]
    assert serious == [], [(f.rule, f.line, f.message) for f in serious]


def test_all_rules_registered():
    assert len(RULES) == 84
    groups = {r.group for r in RULES.values()}
    assert groups == {"MEM", "PTR", "LOOP", "INT", "SHR", "TIM", "STR", "ARX", "MSR", "SEC", "FFI", "HIS", "DUP",
                      "CAN", "SVD", "ERR", "TRC", "RNG"}
    from proanaly.analysis.engine import GROUPS
    assert groups <= set(GROUPS)


# ---- outputs -------------------------------------------------------------------------------------------------
def test_reports(demo, tmp_path):
    from proanaly.report.export import save_csv, save_sarif, to_sarif
    from proanaly.report.html import render_html
    html = render_html(demo)
    assert "proanaly-data" in html and "</script>" in html
    sarif = to_sarif(demo)
    assert sarif["version"] == "2.1.0" and len(sarif["runs"][0]["results"]) == len(demo.findings)
    save_sarif(demo, tmp_path / "x.sarif")
    json.loads((tmp_path / "x.sarif").read_text())
    assert len(save_csv(demo, tmp_path / "csv")) == 5
    demo.save_sqlite(tmp_path / "m.sqlite")
    demo.save_json(tmp_path / "m.json")


def test_cli_fail_on(tmp_path):
    from proanaly.cli import main
    assert main(["analyze", str(DEMO), "-o", str(tmp_path), "--fail-on", "critical", "-j", "1"]) == 2
    assert main(["analyze", str(CLEAN), "--fail-on", "high", "-j", "1"]) == 0
