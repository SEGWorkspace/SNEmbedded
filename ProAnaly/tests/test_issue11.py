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
from proanaly.testgen import generate  # noqa: E402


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
    v = _verdicts(model)
    assert v[("ecu_a/set.c", "ta")] == "safe"            # 3 and 4 both fit
    assert v[("ecu_b/set_b.c", "tb")] == "unknown"       # never claimed safe
    # the bad call is still reported, against the copy it reaches
    assert [(f.file, f.line) for f in findings if f.rule == "MEM-09"] == [("ecu_b/set_b.c", 3)]


def test_function_redefined_in_one_file(tmp_path):
    model, findings = _run(tmp_path, {
        "x.c": "static int t[8];\nvoid Set(int a) { t[a] = 1; }\nvoid Set(int b) { t[b] = 2; }\n"
               "void A(void) { Set(3); }\n"})
    assert model.analyzed and not [f for f in findings if "could not run" in f.message + f.title]


def test_locals_resolve_to_their_own_definition(tmp_path):
    model, _ = _run(tmp_path, {
        "a.c": "static int ta[4];\nvoid Init(void) { int i = 9; ta[i] = 1; }\n",
        "b.c": "static int tb[4];\nvoid Init(void) { int i = 1; tb[i] = 1; }\n"})
    v = _verdicts(model)
    assert v[("a.c", "ta")] == "unsafe" and v[("b.c", "tb")] == "safe"


def test_every_copy_is_analyzed(tmp_path):
    body = "static int t[4];\nint Get(void) { return t[%d]; }\n"
    model, findings = _run(tmp_path, {f"v{i}/get{i}.c": body % (i + 3) for i in range(3)})
    bad = {f.file for f in findings if f.rule.startswith("MEM") and f.severity == "Critical"}
    assert bad == {"v1/get1.c", "v2/get2.c"}
    assert model.summary()["functions"] == 3


def _callees(model, name):
    fid = next(f.id for f in model.functions.values() if f.name == name)
    return sorted(model.functions[c].file for c in model.callees(fid))


def test_calls_reach_the_closest_copy(tmp_path):
    model, _ = _run(tmp_path, {
        "src/drv/drv.c": "void Drv(void) { }\n",
        "test/stubs/drv_stub.c": "void Drv(void) { }\nvoid StubUser(void) { Drv(); }\n",
        "src/app/app.c": "void Drv(void);\nvoid App(void) { Drv(); }\n",
        "main.c": "void Drv(void);\nvoid Top(void) { Drv(); }\n"})
    assert _callees(model, "App") == ["src/drv/drv.c"]
    assert _callees(model, "StubUser") == ["test/stubs/drv_stub.c"]
    assert _callees(model, "Top") == ["src/drv/drv.c", "test/stubs/drv_stub.c"]     # equally close: may be either


def test_equally_named_files_keep_their_own_statics(tmp_path):
    src = "static int t[%d];\nstatic void Put(void) { t[3] = 1; }\nvoid Run_%s(void) { Put(); }\n"
    model, findings = _run(tmp_path, {"a/x.c": src % (8, "a"), "b/x.c": src % (2, "b")})
    assert sorted((v.file, v.array_len) for v in model.variables.values() if v.name == "t") == \
        [("a/x.c", 8), ("b/x.c", 2)]
    assert _callees(model, "Run_a") == ["a/x.c"] and _callees(model, "Run_b") == ["b/x.c"]
    assert {f.file for f in findings if f.rule.startswith("MEM") and f.severity == "Critical"} == {"b/x.c"}
    tests = generate(model, tmp_path / "t")
    assert len({p.name for p in tests}) == 2
    save_html(model, str(tmp_path / "r.html"))


def test_inline_function_in_header_stays_one_entry(tmp_path):
    model, _ = _run(tmp_path, {
        "h.h": "static inline int Twice(int a) { return a * 2; }\n",
        "a.c": '#include "h.h"\nint A(void) { return Twice(1); }\n',
        "b.c": '#include "h.h"\nint B(void) { return Twice(2); }\n'})
    assert sum(f.name == "Twice" for f in model.functions.values()) == 1


def test_isr_copies_are_all_kept(tmp_path):
    model, _ = _run(tmp_path, {f"{d}/i_{d}.c": f"int n_{d};\nvoid UART_IRQHandler(void) {{ n_{d}++; }}\n" for d in "ab"})
    assert len(model.meta["os"]["isrs"]) == 2


def test_failing_phase_keeps_the_other_results(tmp_path, monkeypatch):
    def boom(model):
        raise ValueError("x not in list")
    monkeypatch.setattr(ranges, "compute", boom)
    model, findings = _run(tmp_path, {"a.c": "int t[4];\nvoid F(void) { t[7] = 1; }\n"})
    assert model.analyzed
    assert any(f.rule.startswith("MEM") for f in findings)
    assert any(f.title == "Value ranges could not run" for f in findings)
    save_html(model, str(tmp_path / "r.html"))
