"""Untrusted-input tracking (ISO/SAE 21434): which variables can hold data that came from a bus or a peer.

Sources:
  * parameters of receive callbacks (profile ``taint_entries``: ``*_RxIndication``, ``Dcm_*Request*`` ...).
    Pointer parameters point to untrusted bytes; integer parameters named like a length or count are untrusted.
  * the output argument of a receive call (profile ``taint_sources``: ``Com_ReceiveSignal``, ``recv`` ...).
Propagation (to a fixed point): assignments and initialisations whose right side reads a tainted variable,
and call arguments that pass a tainted variable to a parameter of a function in the project.
This is a may-analysis without path conditions: a range check before the use is recognised by the rules
(SEC-01..03), not here.
"""
from __future__ import annotations

import re
from typing import Optional

from .config import Profile
from .model import ProjectModel

LENGTH_NAME = re.compile(r"(len|length|size|count|cnt|dlc|num|n)$", re.I)


def compute(model: ProjectModel, profile: Profile) -> dict[str, dict]:
    """Return {variable id: {"origin": text, "file": f, "line": n, "via": [function names]}}."""
    tainted: dict[str, dict] = {}

    def add(vid: Optional[str], origin: str, file: str, line: int, via: list[str]) -> bool:
        if not vid or vid in tainted or vid not in model.variables:
            return False
        tainted[vid] = {"origin": origin, "file": file, "line": line, "via": via}
        return True

    for fn in model.functions.values():
        if not fn.is_defined or not profile.is_taint_entry(fn.name):
            continue
        for pid in fn.params:
            v = model.variables.get(pid)
            if v is None:
                continue
            if v.is_pointer or (v.is_integer and LENGTH_NAME.search(v.name)):
                add(pid, (f"the bytes behind parameter '{v.name}'" if v.is_pointer else f"parameter '{v.name}'")
                    + f" of receive callback {fn.name}()", fn.file, fn.line, [fn.name])

    by_kind: dict[str, list] = {}
    for e in model.events:
        by_kind.setdefault(e.kind, []).append(e)

    for e in by_kind.get("callsite", []):
        name = e.data.get("name", "")
        if not profile.is_taint_source(name):
            continue
        for a in e.data.get("args", []):
            vid = a.get("addr_var")
            if vid:
                add(vid, f"output of {name}() at {e.file}:{e.line}", e.file, e.line, [model.fname(e.function)])

    flows = by_kind.get("flow", [])
    calls = by_kind.get("callsite", [])
    changed = True
    rounds = 0
    while changed and rounds < 50:
        changed = False
        rounds += 1
        for e in flows:
            lhs = e.data.get("lhs")
            if not lhs or lhs in tainted:
                continue
            call = e.data.get("call") or ""
            src = next((r for r in e.data.get("rhs", []) if r in tainted), None)
            if src:
                t = tainted[src]
                changed |= add(lhs, t["origin"], e.file, e.line, t["via"] + [model.fname(e.function)])
            elif call and profile.is_taint_source(call):
                changed |= add(lhs, f"return value of {call}() at {e.file}:{e.line}", e.file, e.line,
                               [model.fname(e.function)])
        for e in calls:
            callee = model.functions.get(e.data.get("callee") or "")
            if callee is None or not callee.is_defined:
                continue
            for i, a in enumerate(e.data.get("args", [])):
                if i >= len(callee.params) or a.get("checked"):
                    continue
                src = next((v for v in a.get("vars", []) if v in tainted), None)
                if src is None or a.get("addr_var"):
                    continue
                t = tainted[src]
                changed |= add(callee.params[i], t["origin"], callee.file, callee.line,
                               t["via"] + [callee.name])
    return tainted


def ensure(model: ProjectModel, profile: Profile) -> dict[str, dict]:
    t = model.meta.get("_taint")
    if t is None:
        t = compute(model, profile)
        model.meta["_taint"] = t
        model.meta["taint"] = {"variables": len(t),
                               "items": [{"var": model.variables[v].name, "function": model.fname(
                                   model.variables[v].function) if model.variables[v].function else "",
                                   **info} for v, info in t.items()]}
    return t
