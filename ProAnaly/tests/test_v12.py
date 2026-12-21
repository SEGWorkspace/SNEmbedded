"""Tests for the v1.2 features on samples/demo_gateway: untrusted input, ASIL / freedom from interference,
linker partitions, HIS metrics, duplicates, unreachable code, struct layout, CAN DBC, SVD registers,
error handling, traceability, change impact, unit test generation, report pages and SARIF fixes."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from proanaly.analysis.engine import analyze  # noqa: E402
from proanaly.config import Profile  # noqa: E402
from proanaly.project import load_project  # noqa: E402

GW = ROOT / "samples" / "demo_gateway"
DEMO = ROOT / "samples" / "demo_ecu"


def run(path):
    p = Profile.load("cortex-m")
    m = load_project(path, p, workers=1)
    analyze(m, p)
    return m


@pytest.fixture(scope="module")
def gw():
    return run(GW)


def at(m, rule, file, line=None):
    return [f for f in m.findings if f.rule == rule and f.file.endswith(file) and (line is None or f.line == line)]


PLANTED = [
    ("SEC-02", "can_gw.c", 23), ("SEC-01", "can_gw.c", 27), ("SEC-03", "can_gw.c", 30),
    ("FFI-01", "infotain.c", 24), ("FFI-02", "brake_ctrl.c", 57), ("FFI-02", "can_gw.c", 59), ("FFI-04", "can_gw.c", 10),
    ("CAN-01", "can_gw.c", 58), ("CAN-02", "brake_ctrl.c", 55),
    ("SVD-01", "brake_ctrl.c", 52), ("SVD-02", "brake_ctrl.c", 54), ("SVD-03", "brake_ctrl.c", 56),
    ("ERR-01", "brake_ctrl.c", 50), ("ERR-02", "brake_ctrl.c", 49), ("ERR-03", "brake_ctrl.c", 28),
    ("STR-07", "brake_ctrl.c", 59), ("STR-09", "infotain.c", 5), ("STR-10", "infotain.c", 86),
    ("DUP-01", "infotain.c", 40), ("HIS-01", "infotain.c", 54),
    ("TRC-01", "brake_ctrl.c", 63), ("TRC-02", "requirements.csv", 0),
]


@pytest.mark.parametrize("rule,file,line", PLANTED)
def test_planted(gw, rule, file, line):
    assert at(gw, rule, file, line), f"{rule} not reported at {file}:{line}: " + str(
        [(f.rule, f.file, f.line) for f in gw.findings if f.rule == rule])


def test_checked_receive_is_quiet(gw):
    """CanGw_RxIndicationChecked range-checks length and index: no SEC finding there."""
    assert not [f for f in gw.findings if f.rule.startswith("SEC") and f.function == "CanGw_RxIndicationChecked"]


def test_taint_propagates_across_calls(gw):
    items = {(i["var"], i["function"]) for i in gw.meta["taint"]["items"]}
    assert ("value", "Infotain_Log") in items            # speed -> Infotain_Log(value)
    assert ("len", "CanGw_RxIndication") in items


def test_asil_allocation(gw):
    a = gw.meta["asil"]
    fns = {f.name: f.asil for f in gw.functions.values() if f.is_defined}
    assert fns["Brake_MainFunction"] == "D" and fns["CanGw_RxIndication"] == "B" and fns["Infotain_Log"] == "QM"
    assert [r["name"] for r in a["ld"]["regions"]] == ["FLASH", "RAM_ASIL_D", "RAM_ASIL_B", "RAM_QM"]
    assert a["ld"]["regions"][1]["length"] == 16 * 1024


def test_linker_and_asil_marker(tmp_path):
    from proanaly.asil import parse_ld, region_of_input
    ld = parse_ld(GW / "linker" / "gateway.ld")
    assert region_of_input(ld, "src/brake/brake_ctrl.c", ".bss") == "RAM_ASIL_D"
    assert region_of_input(ld, "src/com/can_gw.c", ".bss") == "RAM_QM"
    (tmp_path / "a.c").write_text("/* @asil C */\nint g_x;\nvoid A(void) { g_x = 1; }\n"
                                  "/* @asil QM */\nvoid B(void) { g_x = 2; }\n")
    m = run(tmp_path)
    assert {f.name: f.asil for f in m.functions.values() if f.is_defined} == {"A": "C", "B": "QM"}
    assert any(f.rule == "FFI-01" and f.function == "B" for f in m.findings)


def test_his_metrics(gw):
    his = {f["name"]: f for f in gw.meta["metrics"]["his"]["functions"]}
    assert his["Infotain_Filter"]["values"]["PARAM"] == 6 and his["Infotain_Filter"]["values"]["LEVEL"] == 5
    assert set(his["Infotain_Filter"]["over"]) == {"PARAM", "LEVEL"}


def test_struct_layout(gw):
    from proanaly.metrics import best_order
    lay = {s["name"]: s for s in gw.meta["metrics"]["layouts"]}
    log = lay["LogEntry_t"]
    assert log["size"] == 20 and log["padding"] == 9 and log["best"]["size"] == 12 and log["saving"] == 256
    order, size = best_order([{"name": "a", "size": 1, "align": 1}, {"name": "b", "size": 8, "align": 8}])
    assert [f["name"] for f in order] == ["b", "a"] and size == 16


def test_dbc_and_svd_readers():
    from proanaly.busdb import find_register, read_dbc, read_svd
    d = read_dbc(GW / "config" / "Gateway.dbc")
    assert d["signals"]["VehicleSpeed"]["length"] == 16 and d["signals"]["BrakeTorque"]["signed"]
    s = read_svd(GW / "config" / "stm32_demo.svd")
    p, r = find_register(s, 0x48000010)
    assert p["name"] == "GPIOA" and r["name"] == "IDR" and r["access"] == "read-only"
    assert find_register(s, 0x48000040)[1] is None


def test_traceability(gw, tmp_path):
    from proanaly.trace import csv_text
    reqs = {r["id"]: r for r in gw.meta["trace"]["requirements"]}
    assert set(reqs) >= {"SWR-GW-001", "SWR-BRK-004"}
    assert reqs["SWR-BRK-004"]["files"] == []
    brake = next(f for f in gw.functions.values() if f.name == "Brake_Check")
    assert brake.requirements == ["SWR-BRK-001"]
    text = csv_text(gw)
    assert text.splitlines()[0].startswith("requirement,title,asil") and "SWR-GW-001" in text


def test_change_impact(gw, tmp_path):
    from proanaly import impact
    base = tmp_path / "base"
    shutil.copytree(GW, base)
    f = base / "src" / "brake" / "brake_ctrl.c"
    f.write_text(f.read_text().replace("s_mode > 3u", "s_mode > 4u"))
    inf = base / "src" / "infotain" / "infotain.c"
    t = inf.read_text()
    inf.write_text(t[:t.index("/* STR-10")])
    r = impact.run(gw, Profile.load("cortex-m"), str(base), workers=1)
    assert [x["name"] for x in r["functions"]["changed"]] == ["Brake_Check"]
    assert [x["name"] for x in r["functions"]["added"]] == ["Infotain_Export"]
    assert {x["name"] for x in r["callers"]} == {"Brake_MainFunction", "main"}
    assert any(c["name"] == "main" for c in r["contexts"])


def test_impact_git_ref():
    from proanaly import impact
    if not impact.is_git_ref(DEMO, "HEAD"):
        pytest.skip("not a git checkout")
    m = run(DEMO)
    r = impact.run(m, Profile.load("cortex-m"), "HEAD", workers=1)
    assert r["base"] == "git HEAD" and "functions" in r


def test_testgen_unity_and_gtest(gw, tmp_path):
    import clang.cindex as ci
    from proanaly.testgen import generate
    files = generate(gw, tmp_path / "unity", "unity")
    names = {p.name for p in files}
    assert names == {"test_brake_ctrl.c", "test_can_gw.c", "test_infotain.c"}
    text = (tmp_path / "unity" / "test_can_gw.c").read_text()
    assert "test_CanGw_RxIndication_PduInfoPtr_NULL" in text and "RUN_TEST(" in text
    # the generated file compiles against a minimal Unity stand-in
    stub = tmp_path / "stub"
    stub.mkdir()
    (stub / "unity.h").write_text("#define TEST_IGNORE_MESSAGE(m) return\n#define UNITY_BEGIN() 0\n"
                                  "#define UNITY_END() 0\n#define RUN_TEST(f) f()\n")
    (stub / "string.h").write_text("#define NULL ((void*)0)\ntypedef unsigned int size_t;\n"
                                   "void *memset(void*, int, size_t);\nvoid *memcpy(void*, const void*, size_t);\n")
    tu = ci.Index.create().parse(str(tmp_path / "unity" / "test_can_gw.c"),
                                 args=["-nostdinc", "-I", str(stub), "-I", str(GW / "include"), "-std=c99"])
    errors = [str(d) for d in tu.diagnostics if d.severity >= ci.Diagnostic.Error]
    assert not errors, errors
    g = generate(gw, tmp_path / "gtest", "gtest")
    assert all(p.suffix == ".cpp" for p in g) and "TEST(can_gw," in (tmp_path / "gtest" / "test_can_gw.cpp").read_text()


def test_report_payload_and_pages(gw):
    from proanaly.report.data import build_payload
    from proanaly.report.html import render_html
    d = build_payload(gw)
    assert d["safety"]["asil"]["regions"] and d["safety"]["trace"]["requirements"] and d["safety"]["bus"]["messages"]
    assert d["quality"]["layouts"] and d["quality"]["duplicates"]
    assert set(d["sources"]) >= {"src/main.c", "include/Com.h"}         # code view has every file
    html = render_html(gw)
    for page in ("architecture", "quality", "impact", "code"):
        assert f'id="page-{page}"' in html


def test_sarif_fixes():
    from proanaly.report.export import to_sarif
    m = run(DEMO)
    res = [r for r in to_sarif(m)["runs"][0]["results"] if r.get("fixes")]
    assert res
    rep = res[0]["fixes"][0]["artifactChanges"][0]["replacements"][0]
    assert rep["deletedRegion"]["startLine"] >= 1 and "text" in rep["insertedContent"]


def test_vscode_extension_loads(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    from proanaly.report.export import save_sarif
    m = run(DEMO)
    sarif = save_sarif(m, tmp_path / "p.sarif")
    out = subprocess.run([node, str(ROOT / "vscode" / "test" / "run.js"), str(sarif), str(DEMO)],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "OK" in out.stdout and "quick fix:" in out.stdout


def test_cli_v12_options(tmp_path):
    out = subprocess.run([sys.executable, "-m", "proanaly", "analyze", str(GW), "-o", str(tmp_path / "o"),
                          "--tests", str(tmp_path / "t"), "--test-framework", "gtest",
                          "--requirements", str(GW / "requirements.csv"), "--ld", str(GW / "linker" / "gateway.ld")],
                         cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stdout + out.stderr
    assert (tmp_path / "o" / "proanaly_traceability.csv").exists()
    assert len(list((tmp_path / "t").glob("*.cpp"))) == 3
