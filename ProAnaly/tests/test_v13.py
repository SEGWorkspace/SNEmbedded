"""Tests for the v1.3 features: value range analysis, WCET from the machine code, schedule simulation and
response times, safety case export and auto-fix branches."""
from __future__ import annotations

import json
import os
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
MC = ROOT / "samples" / "demo_multicore"
DEMO = ROOT / "samples" / "demo_ecu"
ELF = ROOT / "samples" / "gateway_build" / "gateway.elf"


def run(path, profile="cortex-m"):
    p = Profile.load(profile)
    m = load_project(path, p, workers=1)
    analyze(m, p)
    return m


@pytest.fixture(scope="module")
def gw():
    return run(GW)


@pytest.fixture(scope="module")
def mc():
    return run(MC)


def at(m, rule, file, line=None, suppressed=False):
    return [f for f in m.findings if f.rule == rule and f.file.endswith(file) and (line is None or f.line == line)
            and f.suppressed == suppressed]


# ---- value ranges ---------------------------------------------------------------------------------------

def test_range_proves_out_of_bounds_across_calls(gw):
    f = at(gw, "RNG-01", "can_gw.c", 66)
    assert f, "argument GW_TABLE_LEN + 4 reaches s_routeCount[r]"
    assert "3" in f[0].message and "20" in f[0].message


def test_range_proof_suppresses_heuristic_alarm(gw):
    sup = [f for f in gw.findings if f.file.endswith("can_gw.c") and f.line == 73 and f.suppressed]
    assert sup and "Value range analysis proves" in sup[0].suppress_reason
    assert not at(gw, "RNG-01", "can_gw.c", 73)


def test_range_masks_and_summary(gw):
    r = gw.meta["ranges"]
    acc = [a for a in r["accesses"] if a["file"].endswith("infotain.c") and "&31u" in (a["index"] or "")]
    assert acc and all(a["verdict"] == "safe" and a["range"] == [0, 31] for a in acc)
    assert r["unsafe"] >= 1 and r["safe"] >= 5
    assert any(v["var"] == "r" and v["range"] == [3, 20] for v in r["variables"])


def test_ranges_quiet_on_demo_ecu():
    m = run(DEMO)
    assert not [f for f in m.findings if f.rule == "RNG-01"]


def test_range_evaluator(gw):
    from proanaly.ranges import Evaluator, Iv
    ev = Evaluator(gw, {}, {}, {"N": "16u"}, {})
    def iv(t):
        r = ev.eval(t, None, "")
        return None if r is None else (r.lo, r.hi)
    assert iv("3u + 4u") == (7, 7)
    assert iv("(N + 4u) * 2") == (40, 40)
    assert iv("x % 8u") == (0, 7) or iv("x % 8u") is None
    assert iv("f(1)") is None
    assert Iv(0, 3).join(Iv(5, 9)) == Iv(0, 9)


# ---- WCET -----------------------------------------------------------------------------------------------



def _have_capstone():
    try:
        import capstone  # noqa: F401
        return True
    except ImportError:
        return False


@pytest.mark.skipif(not ELF.exists(), reason="gateway.elf not built")
def test_wcet_from_elf():
    if not _have_capstone():
        pytest.skip("capstone not installed")
    from proanaly.wcet import compute
    p = Profile.load("cortex-m")
    m = load_project(GW, p, workers=1)
    res = compute(m, ELF, p)
    assert "ARM" in res["arch"] and res["functions"]
    rows = {r["name"]: r for r in res["functions"]}
    inf = rows["Infotain_MainFunction"]
    assert inf["bounds"] == [4, 4] and inf["exact"] and inf["cycles"] > 50
    assert any("no known bound" in n for n in rows["CanGw_RxIndication"]["notes"])
    assert m.functions[inf["function"]].wcet_cycles == inf["cycles"]
    # the caller includes its callees
    assert rows["main"]["cycles"] >= inf["cycles"]
    # wait states only add cycles
    p.flash_wait_states = 2
    m2 = load_project(GW, p, workers=1)
    assert compute(m2, ELF, p)["functions"][0]["cycles"] >= res["functions"][0]["cycles"]


def test_wcet_without_elf_support(tmp_path):
    from proanaly.wcet import compute
    bad = tmp_path / "x.elf"
    bad.write_bytes(b"not an elf")
    m = load_project(GW, Profile.load("cortex-m"), workers=1)
    with pytest.raises(Exception):
        compute(m, bad, Profile.load("cortex-m"))


@pytest.mark.skipif(shutil.which("clang") is None or shutil.which("ld.lld") is None, reason="needs clang + ld.lld")
def test_gateway_elf_builds(tmp_path):
    d = tmp_path / "gateway_build"
    shutil.copytree(ROOT / "samples" / "gateway_build", d)
    (d / "gateway.elf").unlink(missing_ok=True)
    os.symlink(GW, tmp_path / "demo_gateway")
    r = subprocess.run(["sh", str(d / "build.sh")], capture_output=True, text=True)
    if r.returncode != 0 and "thumbv7em" in r.stderr:
        pytest.skip("clang has no ARM target")
    assert r.returncode == 0, r.stderr
    assert (d / "gateway.elf").read_bytes()[:4] == b"\x7fELF"


# ---- schedule -------------------------------------------------------------------------------------------

def test_response_time_and_deadline_miss(mc):
    s = mc.meta["schedule"]
    core0 = next(c for c in s["cores"] if c["core"] == 0)
    com = next(r for r in core0["rows"] if r["name"] == "Com")
    assert com["C_source"] == "configured" and com["R"] > com["D"] and not com["ok"]
    assert abs(core0["utilization"] - 0.92) < 0.01
    assert at(mc, "TIM-04", "app.c")
    assert s["misses"] and s["segments"] and s["preemptions"]


def test_preemption_hazard(mc):
    h = mc.meta["schedule"]["hazards"]
    assert any(z["by"] == "ADC_IRQHandler" and z["preempted"] == "Com" and "s_adcSum" in z["vars"] for z in h)
    assert at(mc, "SHR-04", "app.c")


def test_core_overload(tmp_path):
    d = tmp_path / "mc"
    shutil.copytree(MC, d)
    cfg = json.loads((d / "proanaly_os.json").read_text())
    cfg["tasks"][0]["wcet_us"] = 900
    (d / "proanaly_os.json").write_text(json.dumps(cfg))
    m = run(d)
    assert [f for f in m.findings if f.rule == "TIM-05"]


# ---- safety case ----------------------------------------------------------------------------------------

def test_safety_case_html(gw, tmp_path):
    from proanaly import safety_case
    p = safety_case.save(gw, tmp_path / "sc.html", asil_target="ASIL-D", prepared_by="QA")
    h = p.read_text(encoding="utf-8")
    for s in ("Document control", "ISO 26262-6", "Freedom from interference", "Open findings", "Deviations",
              "Value range proofs", "Tool confidence", "Sign-off", "SHA-256", "ASIL-D", "Not ready for release"):
        assert s in h, s
    assert 'dataset.ready' in h


def test_safety_case_cli(tmp_path):
    from proanaly.cli import main
    out = tmp_path / "sc.html"
    assert main(["analyze", str(MC), "--safety-case", str(out), "--asil-target", "ASIL-B"]) == 0
    assert "Response" in out.read_text(encoding="utf-8") or "schedul" in out.read_text(encoding="utf-8").lower()


# ---- auto-fix -------------------------------------------------------------------------------------------

def _git_copy(tmp_path):
    d = tmp_path / "ecu"
    shutil.copytree(DEMO, d)
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    for c in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-qm", "init"]):
        subprocess.run(["git", "-C", str(d), *c], check=True, env=env)
    os.environ.update({k: v for k, v in env.items() if k.startswith("GIT_")})
    return d


def _git(d, *a):
    return subprocess.run(["git", "-C", str(d), *a], capture_output=True, text=True, check=True).stdout


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_autofix_dry_run_and_branch(tmp_path):
    from proanaly import autofix
    d = _git_copy(tmp_path)
    p = Profile.load("cortex-m")
    m = load_project(d, p, workers=1)
    analyze(m, p)
    dry = autofix.run(m, p, rules=["MEM-02"], dry_run=True)
    assert dry["dry_run"] and "-    for (i = 0u; i <= SENSOR_COUNT; i++)" in dry["diff"]
    assert not _git(d, "status", "--porcelain")
    res = autofix.run(m, p, rules=["MEM-02", "MEM-07"], branch="proanaly/test")
    assert res["verify"]["fixed"] == res["fixes"] == 2 and res["verify"]["new_high"] == 0
    assert _git(d, "rev-parse", "--abbrev-ref", "HEAD").strip() == "main"
    assert "i < SENSOR_COUNT" in _git(d, "show", "proanaly/test:src/sensor.c")
    assert "i <= SENSOR_COUNT" in (d / "src" / "sensor.c").read_text()
    assert "ProAnaly: fix 2 finding(s)" in _git(d, "log", "-1", "--format=%s", "proanaly/test")


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_autofix_failed_verification_restores(tmp_path, monkeypatch):
    from proanaly import autofix
    d = _git_copy(tmp_path)
    p = Profile.load("cortex-m")
    m = load_project(d, p, workers=1)
    analyze(m, p)
    monkeypatch.setattr(autofix, "verify", lambda *a, **k: {"fixed": 1, "still": [], "new_total": 1, "new_high": 1,
                                                             "new_high_list": [("X", "a.c", 1, "x")],
                                                             "after_total": 1, "new_errors": 0})
    with pytest.raises(autofix.FixError):
        autofix.run(m, p, rules=["MEM-02"], branch="proanaly/bad")
    assert not _git(d, "status", "--porcelain")
    assert "proanaly/bad" not in _git(d, "branch")
    assert _git(d, "rev-parse", "--abbrev-ref", "HEAD").strip() == "main"


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_autofix_refuses_dirty_files(tmp_path):
    from proanaly import autofix
    d = _git_copy(tmp_path)
    p = Profile.load("cortex-m")
    m = load_project(d, p, workers=1)
    analyze(m, p)
    (d / "src" / "sensor.c").write_text((d / "src" / "sensor.c").read_text() + "\n/* local edit */\n")
    with pytest.raises(autofix.FixError):
        autofix.run(m, p, rules=["MEM-02"])


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_fix_cli(tmp_path, capsys):
    from proanaly.cli import main
    d = _git_copy(tmp_path)
    assert main(["fix", str(d), "--rules", "MEM-02", "--dry-run"]) == 0
    assert "dry run" in capsys.readouterr().out


# ---- report ---------------------------------------------------------------------------------------------

def test_report_timeline_payload(mc):
    from proanaly.report.data import build_payload
    from proanaly.report.html import render_html
    d = build_payload(mc)
    assert d["timeline"]["schedule"]["cores"] and d["timeline"]["ranges"] is not None
    assert all("var_ids" not in h for h in d["timeline"]["schedule"]["hazards"])
    assert 'id="page-timeline"' in render_html(mc)


# ---- scale ----------------------------------------------------------------------------------------------

def test_large_nested_project(tmp_path):
    """A generated project in nested folders: every file found, copies of one block give linear duplicate pairs."""
    import time
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "gen_large_project.py"), str(tmp_path / "p"), "200"],
                       capture_output=True, text=True, check=True)
    assert r.stdout.strip() == "200"
    p = Profile.load("cortex-m")
    t = time.time()
    m = load_project(tmp_path / "p", p)
    analyze(m, p)
    assert sum(1 for f in m.files.values() if not f.is_header) == 200
    assert sum(f.errors for f in m.files.values()) == 0
    assert len(m.meta["_metrics"]["duplicates"]) < 200 * 8 * 2      # all-pairs would be ~1.3 million
    assert time.time() - t < 240
