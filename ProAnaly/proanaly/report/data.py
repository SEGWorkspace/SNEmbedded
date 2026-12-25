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
MAX_TOTAL_SOURCE_LINES = 80000
MAX_ACCESS_PER_VAR = 300


def build_payload(model: ProjectModel, include_sources: bool = True) -> dict:
    from ..analysis import rules  # noqa: F401  (make sure RULES is filled)

    fn_ids = [f.id for f in model.functions.values()]
    fidx = {fid: i for i, fid in enumerate(fn_ids)}
    names: dict[str, int] = {}
    places: dict[tuple, int] = {}
    for f in model.functions.values():
        names[f.name] = names.get(f.name, 0) + 1
        places[(f.name, Path(f.file).name)] = places.get((f.name, Path(f.file).name), 0) + 1

    def fn_label(fid):
        f = model.functions.get(fid)
        if f is None:
            return fid or "<file scope>"
        if names.get(f.name, 0) < 2 or f.file == "<external>":
            return f.name
        base = Path(f.file).name
        return f"{f.name} ({f.file if places[(f.name, base)] > 1 else base})"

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
        wanted = sorted({f.file for f in model.findings if f.file and f.file in model.files})
        wanted += sorted(f for f in model.files if f not in wanted)
        total = 0
        for path in wanted:
            if total > MAX_TOTAL_SOURCE_LINES:
                break
            try:
                lines = (Path(model.root) / path).read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            sources[path] = lines[:MAX_SOURCE_LINES]
            total += len(sources[path])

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
    safety = _safety(model, fidx)
    quality = _quality(model, fidx)
    impact = model.meta.get("impact")
    timeline = None
    sch, wc, rg = model.meta.get("schedule"), model.meta.get("wcet"), model.meta.get("ranges")
    if rg and (len(rg["accesses"]) > 3000 or len(rg["variables"]) > 3000):
        safe = [a for a in rg["accesses"] if a["verdict"] == "safe"]
        rg = {**rg, "accesses": [a for a in rg["accesses"] if a["verdict"] != "safe"] + safe[:1000],
              "variables": rg["variables"][:2000],
              "truncated": {"safe_shown": min(len(safe), 1000), "variables_shown": min(len(rg["variables"]), 2000),
                            "variables": len(rg["variables"])}}
    if sch or wc or rg:
        timeline = {"schedule": None, "wcet": None, "ranges": rg}
        if sch:
            timeline["schedule"] = {**{k: v for k, v in sch.items() if k != "hazards"},
                                    "cores": [{**c, "rows": [{**r, "entry": fidx.get(r.get("entry"), -1)} for r in c["rows"]]}
                                              for c in sch["cores"]],
                                    "hazards": [{k: v for k, v in h.items() if k != "var_ids"} for h in sch["hazards"]]}
        if wc and not wc.get("error"):
            timeline["wcet"] = {**wc, "functions": [{**r, "function": fidx.get(r["function"], -1)} for r in wc["functions"]]}
        elif wc:
            timeline["wcet"] = {"error": wc.get("error")}
    return {
        "timeline": timeline,
        "safety": safety, "quality": quality, "impact": impact, "impact_error": model.meta.get("impact_error", ""),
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


def _safety(model: ProjectModel, fidx: dict) -> dict:
    a = model.meta.get("asil") or {}
    out: dict = {"asil": None, "taint": None, "trace": None, "bus": None}
    if a.get("enabled"):
        levels: dict[str, dict] = {}
        for fn in model.functions.values():
            if fn.is_defined and fn.asil and fn.file in model.files:
                lv = levels.setdefault(fn.asil, {"functions": 0, "variables": 0, "bytes": 0, "files": set()})
                lv["functions"] += 1
                lv["files"].add(fn.file)
        for vid, lvl in a.get("variables", {}).items():
            v = model.variables.get(vid)
            if v is None:
                continue
            lv = levels.setdefault(lvl, {"functions": 0, "variables": 0, "bytes": 0, "files": set()})
            lv["variables"] += 1
            if v.section in (".data", ".bss"):
                lv["bytes"] += v.size
        ld = a.get("ld") or {}
        out["asil"] = {
            "config": a.get("config", ""), "default": a.get("default", ""),
            "levels": {k: {**v, "files": sorted(v["files"])} for k, v in levels.items()},
            "partitions": a.get("partitions", {}), "allowed_calls": a.get("allowed_calls", []),
            "files": a.get("files", {}),
            "regions": ld.get("regions", []), "ld": ld.get("file", ""),
            "calls": [{"from": fidx.get(c.caller, -1), "to": fidx.get(c.callee, -1)} for c in model.calls
                      if c.caller in model.functions and c.callee in model.functions
                      and model.functions[c.caller].asil and model.functions[c.callee].asil
                      and model.functions[c.callee].is_defined
                      and model.functions[c.caller].asil != model.functions[c.callee].asil],
            "fn_asil": {i: model.functions[f].asil for f, i in fidx.items() if model.functions[f].asil},
        }
    t = model.meta.get("taint")
    if t:
        out["taint"] = t
    tr = model.meta.get("trace") or {}
    if tr.get("enabled"):
        reqs = []
        names = {}
        for f in model.findings:
            if not f.suppressed and f.function:
                names[f.function] = names.get(f.function, 0) + 1
        for r in tr.get("requirements", []):
            fns = [fidx[f] for f in r["functions"] if f in fidx]
            fl = sorted({model.functions[f].asil for f in r["functions"] if f in model.functions
                         and model.functions[f].asil})
            reqs.append({**{k: r.get(k) for k in ("id", "title", "asil", "listed", "files")}, "functions": fns,
                         "fn_asil": fl, "findings": sum(names.get(model.fname(f), 0) for f in r["functions"])})
        untraced = [fidx[fn.id] for fn in model.functions.values() if fn.is_defined and fn.file in model.files
                    and not model.files[fn.file].is_header and not fn.requirements]
        out["trace"] = {"file": tr.get("file", ""), "requirements": reqs, "untraced": untraced,
                        "tags": len(tr.get("tags", []))}
    bus = model.meta.get("bus") or {}
    if bus.get("dbc") or bus.get("svd"):
        dbc = bus.get("dbc") or {}
        svd = bus.get("svd") or {}
        out["bus"] = {"dbc": dbc.get("files", []), "messages": [{"id": m["id"], "name": m["name"], "dlc": m["dlc"],
                                                                 "sender": m["sender"], "signals": [
            {k: dbc["signals"][s].get(k) for k in ("name", "start", "length", "signed", "unit", "min", "max")}
            for s in m["signals"]]} for m in dbc.get("messages", [])],
            "svd": svd.get("file", ""), "device": svd.get("device", ""),
            "peripherals": [{"name": p["name"], "base": p["base"], "registers": len(p["registers"])}
                            for p in svd.get("peripherals", [])][:200],
            "reg_accesses": sum(1 for e in model.events if e.kind == "reg_access")}
    return out


def _quality(model: ProjectModel, fidx: dict) -> dict | None:
    m = model.meta.get("metrics")
    if not m:
        return None
    his = m["his"]
    return {"limits": his["limits"],
            "functions": [{**f, "fn": fidx.get(f["id"], -1)} for f in his["functions"]],
            "files": his["files"],
            "duplicates": [{**d, "a": fidx.get(d["a"], -1), "b": fidx.get(d["b"], -1)} for d in m["duplicates"]],
            "layouts": [{k: s.get(k) for k in ("name", "type", "kind", "file", "line", "size", "align", "packed",
                                                "fields", "holes", "padding", "best", "instances", "saving")}
                        for s in m["layouts"] if s.get("file") in model.files]}
