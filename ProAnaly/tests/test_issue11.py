"""Issue #11: Analyze failed with "list.index(x): x not in list" in the value range step.

A function defined in more than one file (variants, stubs, one main() per image) is one entry in the model. The
parameters of the other definitions are not in its parameter list, and looking up their position raised."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from proanaly import ranges  # noqa: E402
from proanaly.analysis.engine import analyze  # noqa: E402
from proanaly.config import Profile  # noqa: E402
from proanaly.project import load_project  # noqa: E402
from proanaly.report.html import save_html  # noqa: E402


def _run(root, files):
    for name, text in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    profile = Profile.load("cortex-m")
    model = load_project(str(root), profile, workers=1)
    return model, analyze(model, profile)


def _verdicts(model):
    return {(x["file"], x["array"]): x["verdict"] for x in model.meta["_ranges"]["verdicts"]}


def test_function_defined_in_two_files(tmp_path):
    model, findings = _run(tmp_path, {
        "ecu_a/set.c": "static int ta[8];\nvoid Set(int idx) { ta[idx] = 1; }\nvoid A(void) { Set(3); }\n",
        "ecu_b/set_b.c": "static int tb[2];\nvoid Set(int index) { tb[index] = 1; }\nvoid B(void) { Set(4); }\n"})
    assert model.analyzed
    assert not [f for f in findings if "could not run" in f.message + f.title]
    assert _verdicts(model)[("ecu_a/set.c", "ta")] == "safe"       # called with 3 and 4: both fit


def test_function_redefined_in_one_file(tmp_path):
    model, findings = _run(tmp_path, {
        "x.c": "static int t[8];\nvoid Set(int a) { t[a] = 1; }\nvoid Set(int b) { t[b] = 2; }\n"
               "void A(void) { Set(3); }\n"})
    assert model.analyzed and not [f for f in findings if "could not run" in f.message + f.title]


def test_locals_resolve_to_their_own_definition(tmp_path):
    model, _ = _run(tmp_path, {
        "a.c": "static int ta[4];\nvoid Init(void) { int i = 9; ta[i] = 1; }\n",
        "b.c": "static int tb[4];\nvoid Init(void) { int i = 1; tb[i] = 1; }\n"})
    assert _verdicts(model)[("a.c", "ta")] == "unsafe"             # uses i = 9 from a.c, not the i of b.c


def test_failing_phase_keeps_the_other_results(tmp_path, monkeypatch):
    def boom(model):
        raise ValueError("x not in list")
    monkeypatch.setattr(ranges, "compute", boom)
    model, findings = _run(tmp_path, {"a.c": "int t[4];\nvoid F(void) { t[7] = 1; }\n"})
    assert model.analyzed
    assert any(f.rule.startswith("MEM") for f in findings)
    assert any(f.title == "Value ranges could not run" for f in findings)
    save_html(model, str(tmp_path / "r.html"))
