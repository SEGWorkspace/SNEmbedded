"""Turn the project model into the compact JSON payload the report and GUI views draw from."""
from __future__ import annotations

import datetime as _dt
from dataclasses import asdict
from pathlib import Path

from .. import __version__
from ..analysis.engine import GROUPS, RULES
from ..model import (ACCESS_LABELS, ADDRESS_OF, CALL, EXPANDS, READ, READ_WRITE, STORAGE_LABELS, WRITE,
                     ProjectModel)

MAX_SOURCE_LINES = 4000
MAX_ACCESS_PER_VAR = 300


def build_payload(model: ProjectModel, include_sources: bool = True) -> dict:
    from ..analysis import rules  # noqa: F401  (make sure RULES is filled)

    fn_ids = [f.id for f in model.functions.values()]
    fidx = {fid: i for i, fid in enumerate(fn_ids)}
    names: dict[str, int] = {}
    for f in model.functions.values():
        names[f.name] = names.get(f.name, 0) + 1

    def fn_label(fid):
        f = model.functions.get(fid)
        if f is None:
            return fid or "<file scope>"
        return f"{f.name} ({Path(f.file).name})" if names.get(f.name, 0) > 1 and f.file != "<external>" else f.name

    funcs = []
    callers: dict[str, set] = {}
    callees: dict[str, set] = {}
    for c in model.calls:
        callees.setdefault(c.caller, set()).add(c.callee)
        callers.setdefault(c.callee, set()).add(c.caller)
    for f in model.functions.values():
        funcs.append({
            "name": fn_label(f.id), "file": f.file, "line": f.line, "defined": f.is_defined, "static": f.is_static,
            "sig": f.signature, "frame": f.stack_frame, "measured": f.stack_frame_measured, "worst": f.worst_stack,
            "path": [fidx[p] for p in f.worst_path if p in fidx], "cc": f.complexity, "loc": f.loc,
            "stmts": f.statements, "isr": f.is_isr, "entry": f.is_entry, "rec": f.recursive,
            "crit": f.has_critical_section, "fp": f.calls_function_pointer,
            "callers": sorted(fidx[x] for x in callers.get(f.id, ()) if x in fidx),
            "callees": sorted(fidx[x] for x in callees.get(f.id, ()) if x in fidx),
            "params": len(f.params), "locals": len(f.locals),
            "cost": f.cost, "cost_unknown": f.cost_unknown, "code": f.code_size, "lock": f.has_lock,
        })

    variables = []
    for v in model.variables.values():
        acc = []
        for a in model.accesses_of(v.id)[:MAX_ACCESS_PER_VAR]:
            acc.append([fidx.get(a.function, -1), a.kind, a.file, a.line, 1 if a.indirect else 0])
        variables.append({
            "name": v.name, "storage": v.storage, "label": v.label, "type": v.type, "size": v.size,
            "section": v.section, "file": v.file, "line": v.line, "fn": fidx.get(v.function, -1),
            "const": v.is_const, "volatile": v.is_volatile, "header": v.in_header, "init": v.init_text,
            "acc": acc,
        })

    macro_users: dict[str, set] = {}
    for a in model.accesses:
        if a.kind == EXPANDS:
            macro_users.setdefault(a.symbol, set()).add(fidx.get(a.function, -1))
    macros = [{"name": m.name, "file": m.file, "line": m.line, "fl": m.function_like, "params": m.params,
               "value": m.value, "uses": m.expansions, "users": sorted(macro_users.get(m.id, ()))}
              for m in model.macros.values()]

    files = []
    for fi in model.files.values():
        d = asdict(fi)
        files.append(d)

    findings = [asdict(f) for f in model.findings]
    sources = {}
    if include_sources:
        wanted = {f.file for f in model.findings if f.file}
        for path in sorted(wanted):
            try:
                lines = (Path(model.root) / path).read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            sources[path] = lines[:MAX_SOURCE_LINES]

    mem = dict(model.memory)
    for key in ("worst_task", "worst_isr"):
        w = mem.get(key)
        if w:
            mem[key] = {"function": fidx.get(w["function"], -1),
                        "path": [fidx[p] for p in w["path"] if p in fidx]}
    mem["roots"] = [fidx[r] for r in mem.get("roots", []) if r in fidx]
    mem["isrs"] = [fidx[r] for r in mem.get("isrs", []) if r in fidx]
    mem["unknowns"] = [{"function": fidx.get(u["function"], -1), "reasons": u["reasons"]}
                       for u in mem.get("unknowns", [])]

    def remap_tasks(lst):
        out = []
        for t in lst:
            t = dict(t)
            t["entry"] = fidx.get(t.get("entry"), -1)
            t["reach"] = len(t.get("reach", []))
            out.append(t)
        return out

    os_info = model.meta.get("os") or {}
    system = {
        "os": {**os_info, "tasks": remap_tasks(os_info.get("tasks", [])), "isrs": remap_tasks(os_info.get("isrs", []))}
        if os_info else None,
        "timing": None, "arxml": model.meta.get("arxml"),
    }
    t = model.meta.get("timing")
    if t:
        system["timing"] = {**t, "functions": [{**r, "function": fidx.get(r["function"], -1)}
                                               for r in t["functions"][:200]]}
    if system["arxml"]:
        ax = dict(system["arxml"])
        ax["swcs"] = [{**sw, "runnables": [{**rn, "function": fidx.get(rn.get("function"), -1)}
                                           for rn in sw["runnables"]]} for sw in ax["swcs"]]
        system["arxml"] = ax

    prof = model.profile
    return {
        "system": system,
        "compliance": model.meta.get("compliance"),
        "baseline": model.meta.get("baseline"),
        "history": model.meta.get("history"),
        "ai_review": model.meta.get("ai_review"),
        "meta": {"root": model.root, "name": Path(model.root).name, "profile": prof.get("name", ""),
                 "triple": prof.get("triple", ""), "date": _dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                 "version": __version__, "analyzed": model.analyzed,
                 "compile_db": model.meta.get("compile_db", "")},
        "summary": model.summary(),
        "files": files, "functions": funcs, "variables": variables, "macros": macros,
        "findings": findings, "recommendations": model.recommendations, "memory": mem,
        "rules": [{"id": r.id, "title": r.title, "group": r.group, "severity": r.severity, "refs": r.refs}
                  for r in sorted(RULES.values(), key=lambda r: r.id)],
        "groups": GROUPS, "storage_labels": STORAGE_LABELS, "access_labels": ACCESS_LABELS,
        "kinds": {"R": READ, "W": WRITE, "RW": READ_WRITE, "A": ADDRESS_OF, "C": CALL},
        "sources": sources,
    }
