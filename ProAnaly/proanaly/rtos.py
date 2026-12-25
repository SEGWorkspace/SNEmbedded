"""RTOS / multicore awareness: find tasks, their priority, core and stack size, and what code each one runs.

Sources, merged in this order:
  1. proanaly_os.json in the project root (explicit, wins over the rest)
  2. AUTOSAR / OSEK .oil files (TASK and ISR objects)
  3. FreeRTOS xTaskCreate / xTaskCreateStatic / xTaskCreatePinnedToCore calls found in the code
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .model import COPY_SEP, ProjectModel

_OIL_OBJ = re.compile(r"\b(TASK|ISR)\s+(\w+)\s*\{(.*?)\}\s*;", re.S)
_OIL_ATTR = re.compile(r"\b(\w+)\s*=\s*([\w\"]+)")
_SKIP_DIRS = {".git", "build", "out", ".venv", "node_modules", "__pycache__"}

# argument positions: entry, name, stack, priority, core
FREERTOS = {
    "xTaskCreate": (0, 1, 2, 4, None, "words"),
    "xTaskCreateStatic": (0, 1, 2, 4, None, "words"),
    "xTaskCreatePinnedToCore": (0, 1, 2, 4, 6, "bytes"),     # ESP-IDF: stack depth is in bytes
    "xTaskCreateStaticPinnedToCore": (0, 1, 2, 4, 7, "bytes"),
}


def _files(root: Path, pattern: str):
    for p in root.rglob(pattern):
        if not any(part in _SKIP_DIRS for part in p.relative_to(root).parts):
            yield p


def _find_entry(model: ProjectModel, name: str):
    defined = {f.name: f for f in model.functions.values() if f.is_defined and COPY_SEP not in f.id}
    for cand in (name, f"Task_{name}", f"OS_TASK_{name}", f"{name}_func", f"TASK_{name}", f"Os_Task_{name}"):
        if cand in defined:
            return defined[cand]
    hits = [f for n, f in defined.items() if n.endswith(name)]
    return hits[0] if len(hits) == 1 else None


def _num(v):
    if v is None:
        return None
    try:
        return int(str(v).strip('"'), 0)
    except ValueError:
        return None


def detect(model: ProjectModel, profile) -> dict:
    root = Path(model.root)
    tasks: dict[str, dict] = {}
    isrs: dict[str, dict] = {}
    sources: list[str] = []

    # 3) FreeRTOS calls in the code (lowest priority source)
    for ev in model.events:
        spec = FREERTOS.get(ev.data.get("name")) if ev.kind == "callsite" else None
        if not spec:
            continue
        args = ev.data.get("args", [])
        ie, iname, istack, iprio, icore, unit = spec
        if ie >= len(args) or "func" not in args[ie]:
            continue
        fid = args[ie]["func"]
        nm = args[iname].get("string") if iname < len(args) else None
        nm = nm or args[ie].get("func_name")
        depth = args[istack].get("const") if istack < len(args) else None
        stack = depth * (profile.word_size if unit == "words" else 1) if depth is not None else None
        tasks[nm] = {"name": nm, "entry": fid, "priority": args[iprio].get("const") if iprio < len(args) else None,
                     "core": args[icore].get("const") if icore is not None and icore < len(args) else None,
                     "stack_bytes": stack, "source": f"{ev.data['name']}() at {ev.file}:{ev.line}"}
    if tasks:
        sources.append("FreeRTOS task creation calls")

    # 2) OIL files
    for p in _files(root, "*.oil"):
        text = re.sub(r"/\*.*?\*/|//[^\n]*", "", p.read_text(encoding="utf-8", errors="replace"), flags=re.S)
        found = False
        for kind, name, body in _OIL_OBJ.findall(text):
            attrs = {k.upper(): v for k, v in _OIL_ATTR.findall(body)}
            fn = _find_entry(model, name)
            rec = {"name": name, "entry": fn.id if fn else None, "priority": _num(attrs.get("PRIORITY")),
                   "core": _num(attrs.get("CORE") or attrs.get("CORE_ID") or attrs.get("CPU_ID")),
                   "stack_bytes": _num(attrs.get("STACKSIZE") or attrs.get("STACK_SIZE")),
                   "source": str(p.relative_to(root))}
            (tasks if kind == "TASK" else isrs)[name] = rec
            found = True
        if found:
            sources.append(str(p.relative_to(root)))

    # 1) explicit JSON
    cfg = root / "proanaly_os.json"
    spin: list[str] = []
    if cfg.exists():
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            data = {}
            sources.append(f"proanaly_os.json could not be read: {exc}")
        for kind, dest in (("tasks", tasks), ("isrs", isrs)):
            for t in data.get(kind, []):
                fn = _find_entry(model, t.get("entry") or t["name"])
                old = dest.get(t["name"], {})
                rec = {"name": t["name"], "entry": (fn.id if fn else None) or old.get("entry"),
                       "priority": old.get("priority"), "core": old.get("core"),
                       "stack_bytes": old.get("stack_bytes"), "source": "proanaly_os.json"}
                for k in ("priority", "core", "stack_bytes", "period_ms", "period_us", "deadline_ms",
                          "deadline_us", "wcet_us", "offset_us"):
                    if t.get(k) is not None:
                        rec[k] = t[k]
                dest[t["name"]] = rec
        spin = list(data.get("locks", []))
        sources.append("proanaly_os.json")

    # ISRs found by name pattern but not configured run on core 0
    for f in model.functions.values():
        if f.is_defined and f.is_isr and not any(i.get("entry") == f.id for i in isrs.values()):
            name = f"{f.name} ({f.file})" if COPY_SEP in f.id else f.name
            isrs[name] = {"name": name, "entry": f.id, "priority": None, "core": None, "stack_bytes": None,
                            "source": "name pattern"}
    for d in list(tasks.values()) + list(isrs.values()):
        fn = model.functions.get(d["entry"]) if d.get("entry") else None
        d["entry_name"] = fn.name if fn else None
        d["worst_stack"] = fn.worst_stack if fn else None
        d["reach"] = sorted(reach(model, d["entry"])) if fn else []
    cores = sorted({t["core"] for t in tasks.values() if t.get("core") is not None})
    os_info = {"tasks": list(tasks.values()), "isrs": list(isrs.values()), "sources": sources,
               "cores": cores, "locks": spin}
    model.meta["os"] = os_info
    return os_info


def reach(model: ProjectModel, fid: str) -> set[str]:
    graph = model.meta.get("_callgraph")
    if graph is None:
        graph = {}
        for c in model.calls:
            graph.setdefault(c.caller, set()).add(c.callee)
        model.meta["_callgraph"] = graph
    seen: set[str] = set()
    todo = [fid]
    while todo:
        f = todo.pop()
        if f in seen:
            continue
        seen.add(f)
        todo.extend(graph.get(f, ()))
    return seen
