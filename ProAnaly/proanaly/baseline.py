"""Baselines and trends: compare a run with an earlier one, keep a history of results over time.

Findings are matched by fingerprint (rule, file, function, symbol and the normalised source line), so
editing other parts of a file does not make old findings look new."""
from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path

from .model import SEVERITIES, ProjectModel

FORMAT = "proanaly-baseline/1"


def snapshot(model: ProjectModel, label: str = "") -> dict:
    t = model.memory.get("totals", {})
    active = [f for f in model.findings if not f.suppressed]
    return {
        "format": FORMAT,
        "date": _dt.datetime.now().replace(microsecond=0).isoformat(),
        "label": label,
        "counts": {s: sum(1 for f in active if f.severity == s) for s in SEVERITIES},
        "memory": {k: t.get(k, 0) for k in ("data", "bss", "rodata", "worst_stack", "ram")},
        "findings": [{"fp": f.fingerprint, "rule": f.rule, "severity": f.severity, "file": f.file, "line": f.line,
                      "title": f.title, "symbol": f.symbol} for f in active],
    }


def save(model: ProjectModel, path: str | Path, label: str = "") -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(snapshot(model, label), indent=1), encoding="utf-8")
    return p


def load(path: str | Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("format") != FORMAT:
        raise ValueError(f"{path} is not a ProAnaly baseline")
    return data


def compare(model: ProjectModel, base: dict) -> dict:
    """Mark each finding new or existing, list fixed ones and memory changes; stored in model.meta."""
    old = {f["fp"]: f for f in base.get("findings", [])}
    now = set()
    for f in model.findings:
        if f.suppressed:
            continue
        f.status = "existing" if f.fingerprint in old else "new"
        now.add(f.fingerprint)
    fixed = [f for fp, f in old.items() if fp not in now]
    t = model.memory.get("totals", {})
    mem = {k: {"before": base.get("memory", {}).get(k, 0), "after": t.get(k, 0),
               "delta": t.get(k, 0) - base.get("memory", {}).get(k, 0)}
           for k in ("data", "bss", "rodata", "worst_stack", "ram")}
    res = {"date": base.get("date"), "label": base.get("label", ""),
           "new": sum(1 for f in model.findings if f.status == "new"),
           "existing": sum(1 for f in model.findings if f.status == "existing"),
           "fixed": fixed, "memory": mem}
    model.meta["baseline"] = res
    return res


def append_history(model: ProjectModel, path: str | Path, label: str = "", keep: int = 200) -> list[dict]:
    p = Path(path)
    hist: list[dict] = []
    if p.exists():
        try:
            hist = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            hist = []
    snap = snapshot(model, label)
    snap.pop("findings")
    hist.append(snap)
    hist = hist[-keep:]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(hist, indent=1), encoding="utf-8")
    model.meta["history"] = hist
    return hist
