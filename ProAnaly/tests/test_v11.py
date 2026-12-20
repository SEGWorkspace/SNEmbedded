"""Tests for the v1.1 features: pointer / inter-procedural / MISRA / RTOS / timing / ARXML rules, exact memory,
baselines, fix previews, Markdown, AI review plumbing and PDF export."""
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

MISC = ROOT / "tests" / "data" / "v11"
MULTI = ROOT / "samples" / "demo_multicore"
DEMO = ROOT / "samples" / "demo_ecu"


def run(path):
    p = Profile.load("cortex-m")
    m = load_project(path, p, workers=1)
    analyze(m, p)
    return m


@pytest.fixture(scope="module")
def misc():
    return run(MISC)


@pytest.fixture(scope="module")
def multi():
    return run(MULTI)


@pytest.fixture(scope="module")
def demo():
    return run(DEMO)


def at(m, rule, line):
    return [f for f in m.findings if f.rule == rule and f.line == line]


# ---- pointer and inter-procedural rules ---------------------------------------------------------------------
def test_pointer_rules(misc):
    assert at(misc, "PTR-01", 57)          # malloc result dereferenced without NULL check
    assert at(misc, "PTR-03", 59)          # use after free
    assert at(misc, "PTR-04", 60)          # double free
    assert at(misc, "PTR-02", 30)          # pointer parameter not checked


def test_interprocedural_bounds(misc):
    assert at(misc, "MEM-09", 61)          # use_table(20u) into a 16-element array
    assert at(misc, "MEM-09", 62)          # fill(local[8], 16u)
    assert at(misc, "MEM-10", 23)          # idx used unchecked inside use_table()


# ---- MISRA pack and compliance ------------------------------------------------------------------------------
@pytest.mark.parametrize("rule,line", [("MSR-10.4", 40), ("MSR-14.4", 43), ("MSR-15.7", 43), ("MSR-16.3", 49),
                                       ("MSR-17.7", 39), ("MSR-19.2", 4), ("MSR-11.4", 38), ("MSR-11.5", 37),
                                       ("MSR-15.5", 13)])
def test_misra_rules(misc, rule, line):
    assert at(misc, rule, line), rule


def test_misra_quiet_on_correct_code(misc):
    assert not at(misc, "MSR-17.7", 64)    # (void)compute(4) is an explicit discard
    assert not [f for f in misc.findings if f.rule == "MSR-10.4" and f.line != 40]


def test_compliance_summary(misc):
    c = misc.meta["compliance"]
    rows = {r["guideline"]: r for r in c["rows"]}
    assert rows["Rule 16.3"]["status"] == "Violated" and rows["Rule 16.3"]["category"] == "Required"
    assert rows["Rule 22.2"]["category"] == "Mandatory"
    assert c["compliant"] is False


def test_deviation_counts(tmp_path):
    shutil.copytree(MISC, tmp_path / "p")
    m = run(tmp_path / "p")
    f = next(x for x in m.findings if x.rule == "MSR-19.2")
    from proanaly import suppress
    p = Profile.load("cortex-m")
    analyze(m, p, suppressions={f.key: "Union needed for the CAN frame overlay, reviewed in REV-12"})
    rows = {r["guideline"]: r for r in m.meta["compliance"]["rows"]}
    assert rows["Rule 19.2"]["status"] == "Deviated"
    assert "REV-12" in rows["Rule 19.2"]["deviation_reasons"][0]
    assert suppress is not None


# ---- RTOS / multicore / timing ------------------------------------------------------------------------------
def test_tasks_detected(multi):
    tasks = {t["name"]: t for t in multi.meta["os"]["tasks"]}
    assert tasks["Com"]["core"] == 0 and tasks["Ctrl"]["core"] == 1
    assert tasks["Ctrl"]["stack_bytes"] == 1024 and tasks["Com"]["priority"] == 5


def test_multicore_race_and_lock(multi):
    syms = {f.symbol for f in multi.findings if f.rule == "SHR-03"}
    assert "s_frameCount" in syms           # written on both cores without a lock
    assert "s_stats" not in syms            # guarded by GetSpinlock / ReleaseSpinlock


def test_task_stack_budget(multi):
    assert [f for f in multi.findings if f.rule == "STR-06" and f.symbol == "Ctrl"]
    assert not [f for f in multi.findings if f.rule == "STR-06" and f.symbol == "Com"]


def test_timing_rules(multi):
    rules = {f.rule for f in multi.findings}
    assert {"TIM-01", "TIM-02", "TIM-03"} <= rules
    t = {r["function"]: r for r in multi.meta["timing"]["functions"]}
    isr = next(v for k, v in t.items() if k.endswith("ADC_IRQHandler"))
    assert isr["cost"] >= 5000 and isr["unknown"]


def test_oil_and_json_config(tmp_path):
    src = tmp_path / "p"
    shutil.copytree(MULTI, src)
    (src / "os.oil").write_text("CPU c { TASK ComTask { PRIORITY = 9; STACKSIZE = 4096; }; };")
    (src / "proanaly_os.json").write_text(json.dumps({"tasks": [{"name": "Ctrl", "entry": "CtrlTask",
                                                                 "priority": 3, "core": 1, "stack_bytes": 4096}]}))
    m = run(src)
    tasks = {t["name"]: t for t in m.meta["os"]["tasks"]}
    assert tasks["ComTask"]["priority"] == 9 and tasks["ComTask"]["entry"].endswith("ComTask")
    assert tasks["Ctrl"]["stack_bytes"] == 4096
    assert not [f for f in m.findings if f.rule == "STR-06" and f.symbol == "Ctrl"]


# ---- exact memory ------------------------------------------------------------------------------------------
@pytest.mark.skipif(shutil.which("gcc") is None, reason="needs gcc to build an ELF")
def test_elf_and_map(tmp_path, demo):
    from proanaly.binfile import apply_build_output, read_elf
    objs = []
    stubs = tmp_path / "stubs.c"
    stubs.write_text('#include "Rte_SpeedMonitor.h"\n'
                     "Std_ReturnType Rte_Read_VehicleSpeed_Speed(uint16 *d){*d=0u;return 0u;}\n"
                     "Std_ReturnType Rte_Write_SpeedWarning_Level(uint8 d){(void)d;return 0u;}\n"
                     "Std_ReturnType Rte_Write_SpeedStatus_Flags(uint32 d){(void)d;return 0u;}\n"
                     "Std_ReturnType Rte_Write_VehicleSpeed_Speed(uint16 d){(void)d;return 0u;}\n")
    for c in list((DEMO / "src").glob("*.c")) + [stubs]:
        o = tmp_path / (c.stem + ".o")
        subprocess.run(["gcc", "-O1", "-w", "-fno-pie", "-I", str(DEMO / "include"), "-c", str(c), "-o", str(o)],
                       check=True)
        objs.append(str(o))
    elf, mp = tmp_path / "demo.elf", tmp_path / "demo.map"
    subprocess.run(["gcc", "-no-pie", f"-Wl,-Map={mp}", "-o", str(elf)] + objs, check=True)
    info = read_elf(elf)
    assert info["symbols"]["g_rxQueue"]["size"] == 64 and info["symbols"]["main"]["kind"] == "function"
    ex = apply_build_output(demo, str(elf), str(mp))
    sizes = {s["name"]: s for s in ex["symbols"]}
    assert sizes["g_rxQueue"]["estimated"] == sizes["g_rxQueue"]["measured"] == 64
    assert sizes["Diag_MainFunction"]["measured"] > 0
    files = {r["file"]: r for r in ex["files"]}
    assert files["src/can_rx.c"]["measured"]["bss"] >= 89 and "include/can_rx.h" not in files


# ---- baseline, patches, markdown ---------------------------------------------------------------------------
def test_baseline_new_and_fixed(tmp_path):
    from proanaly import baseline as bl
    src = tmp_path / "p"
    shutil.copytree(MISC, src)
    m = run(src)
    bl.save(m, tmp_path / "b.json")
    text = (src / "misc.c").read_text()
    # fix the double free, add a new division by zero; shift lines by inserting a comment at the top
    text = "/* edited */\n" + text.replace("    free(p);                             /* PTR-04 */\n", "") \
        .replace("    (void)compute(4);\n", "    (void)compute(4);\n    g_reg = g_reg / 0u;\n")
    (src / "misc.c").write_text(text)
    m2 = run(src)
    res = bl.compare(m2, bl.load(tmp_path / "b.json"))
    assert any(f["rule"] == "PTR-04" for f in res["fixed"])
    new = [f for f in m2.findings if f.status == "new"]
    assert any(f.rule == "INT-03" for f in new)
    assert not any(f.rule == "MSR-16.3" for f in new)       # moved one line down, still the same finding
    h = bl.append_history(m2, tmp_path / "h.json", "x")
    assert len(h) == 1 and h[0]["counts"]["Critical"] >= 1


def test_fix_previews_apply(tmp_path, demo):
    from proanaly.patches import save_patch
    src = tmp_path / "demo"
    shutil.copytree(DEMO, src)
    p = save_patch(demo, tmp_path / "fix.patch")
    diff = p.read_text()
    assert "+    for (i = 0u; i < SENSOR_COUNT; i++)" in diff
    assert "+extern volatile uint8 g_rxCount;" in diff
    if shutil.which("git"):
        r = subprocess.run(["git", "apply", "--check", str(p)], cwd=src, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr


def test_markdown(demo):
    from proanaly.report.markdown import render_markdown
    md = render_markdown(demo)
    assert md.startswith("## ProAnaly") and "MEM-03" in md and "MISRA" in md


# ---- AI review plumbing (no network: a fake client) --------------------------------------------------------
def test_ai_review_with_fake_client(demo):
    pytest.importorskip("anthropic")
    from types import SimpleNamespace

    from proanaly import ai_review

    class Messages:
        def parse(self, **kw):
            assert kw["model"] == "claude-opus-5-5" and "output_format" in kw
            n = kw["messages"][0]["content"].count("### Finding")
            fmt = kw["output_format"]
            out = fmt(verdicts=[{"index": i, "verdict": "true_positive", "explanation": "real", "fix": "x"}
                                for i in range(n)])
            return SimpleNamespace(stop_reason="end_turn", parsed_output=out)

    r = ai_review.review(demo, limit=3, client=SimpleNamespace(messages=Messages()))
    assert r["reviewed"] == 3 and r["true_positive"] == 3
    assert sum(1 for f in demo.findings if f.ai.get("verdict") == "true_positive") == 3
    for f in demo.findings:
        f.ai = {}


# ---- report and PDF ----------------------------------------------------------------------------------------
def test_report_payload_has_new_sections(multi):
    from proanaly.report.data import build_payload
    d = build_payload(multi)
    assert d["system"]["os"]["tasks"] and d["system"]["timing"]["functions"]
    assert d["compliance"]["rows"]


def test_pdf_export(tmp_path, demo):
    pytest.importorskip("PySide6.QtWebEngineCore")
    import os
    os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
    from proanaly.report.pdf import save_pdf
    try:
        p = save_pdf(demo, tmp_path / "r.pdf", timeout_s=90)
    except RuntimeError as exc:          # no usable Qt WebEngine on this machine
        pytest.skip(str(exc))
    assert p.read_bytes()[:5] == b"%PDF-" and p.stat().st_size > 20000


def test_cli_new_options(tmp_path):
    from proanaly.cli import main
    b = tmp_path / "b.json"
    assert main(["analyze", str(DEMO), "--save-baseline", str(b), "-j", "1"]) == 0
    assert main(["analyze", str(DEMO), "--baseline", str(b), "--fail-on-new", "high", "-j", "1",
                 "--markdown", str(tmp_path / "s.md"), "--patch", str(tmp_path / "f.patch")]) == 0
    assert (tmp_path / "s.md").exists() and (tmp_path / "f.patch").read_text().startswith("---")
