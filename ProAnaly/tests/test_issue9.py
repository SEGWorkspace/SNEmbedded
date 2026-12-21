"""Issue #9: Analyze never finished on projects that pass long call expressions as arguments.

The frontend shortens long expression texts to 60 characters and appends '...'. The value range evaluator
then met a call whose '(' was never closed and looped forever while skipping its arguments."""
from __future__ import annotations

import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from proanaly.analysis.engine import analyze  # noqa: E402
from proanaly.config import Profile  # noqa: E402
from proanaly.model import ProjectModel  # noqa: E402
from proanaly.project import load_project  # noqa: E402
from proanaly.ranges import Evaluator  # noqa: E402

SRC = """typedef unsigned char uint8;
enum { CFG_PARAMETER_ID_ENGINE_SPEED, CFG_PARAMETER_ID_COOLANT, CFG_PARAMETER_ID_GEAR };
extern uint8 Cfg_ReadValue(uint8 a, uint8 b, uint8 c);
static uint8 table[8];
static void Store(uint8 idx)
{
    table[idx] = 1u;
}
void Cfg_Task(void)
{
    Store(Cfg_ReadValue(CFG_PARAMETER_ID_ENGINE_SPEED, CFG_PARAMETER_ID_COOLANT, CFG_PARAMETER_ID_GEAR));
}
"""


def _within(seconds, fn, *args):
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("r", fn(*args)), daemon=True)
    t.start()
    t.join(seconds)
    assert not t.is_alive(), f"{fn.__name__} did not finish within {seconds} s"
    return out.get("r")


def test_evaluator_stops_on_unbalanced_and_cut_text():
    ev = Evaluator(ProjectModel(root="."), {}, {}, {}, {})
    for text in ["f(a, b", "Cfg_ReadValue(CFG_PARAMETER_ID_ENGINE_SPEED, CFG_PARAMETER_ID_COO...", "(1 + 2", "a["]:
        assert _within(2, ev.eval, text, None, "") is None


def test_analyze_finishes_with_long_call_argument(tmp_path):
    (tmp_path / "cfg.c").write_text(SRC)
    p = Profile.load("cortex-m")
    m = load_project(str(tmp_path), p, workers=1)
    steps = []
    _within(30, lambda: analyze(m, p, progress=lambda d, t, w: steps.append((d, t, w))))
    assert m.analyzed
    # progress covers the phases after the rules too, and ends at total
    assert any(w == "Value ranges" for _, _, w in steps)
    assert steps[-1][0] == steps[-1][1] and steps[-1][2] == "done"
    assert all(d <= t for d, t, _ in steps)
