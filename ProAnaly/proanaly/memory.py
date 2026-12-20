"""Memory usage: section placement, per-file totals, stack frames and worst-case stack depth."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from .model import (STORAGE_EXTERN, STORAGE_LOCAL, STORAGE_PARAM, Function, ProjectModel)


def _align(n: int, a: int) -> int:
    return (n + a - 1) // a * a if a > 0 else n


def place_variables(model: ProjectModel, word: int) -> None:
    reg_params: dict[str, int] = {}
    for v in model.variables.values():
        if v.storage == STORAGE_EXTERN:
            v.section = "extern"
        elif v.is_static_storage:
            if v.is_const and not v.is_volatile:
                v.section = ".rodata"
            elif v.initialized and not v.zero_init:
                v.section = ".data"
            else:
                v.section = ".bss"
        elif v.storage == STORAGE_LOCAL:
            v.section = "stack"
        elif v.storage == STORAGE_PARAM:
            # first four word-sized parameters travel in registers (AAPCS, TriCore, RH850 all similar)
            n = reg_params.get(v.function or "", 0)
            words = max(1, (v.size + word - 1) // word) if v.size else 1
            if n + words <= 4 and v.size <= 2 * word:
                v.section = "register"
            else:
                v.section = "stack"
            reg_params[v.function or ""] = n + words


def frame_size(model: ProjectModel, fn: Function, word: int, overhead: int) -> int:
    total = 0
    for vid in fn.locals + fn.params:
        v = model.variables.get(vid)
        if v is None or v.section != "stack":
            continue
        total = _align(total, max(v.align, 1)) + max(v.size, word if v.size == 0 else v.size)
    return _align(total, max(word, 4)) + overhead if (total or overhead) else 0


def compute_memory(model: ProjectModel, profile, stack_usage: Optional[dict[str, int]] = None) -> None:
    word = profile.word_size
    place_variables(model, word)
    for fi in model.files.values():
        fi.data = fi.bss = fi.rodata = fi.max_stack_frame = 0
    per_file: dict[str, dict] = {}
    for v in model.variables.values():
        if v.section in (".data", ".bss", ".rodata") and v.file in model.files:
            fi = model.files[v.file]
            setattr(fi, v.section[1:], getattr(fi, v.section[1:]) + v.size)
    for fn in model.functions.values():
        if not fn.is_defined:
            continue
        fn.stack_frame = frame_size(model, fn, word, profile.stack_frame_overhead)
        if stack_usage and fn.name in stack_usage:
            fn.stack_frame_measured = stack_usage[fn.name]
        fi = model.files.get(fn.file)
        if fi:
            fi.max_stack_frame = max(fi.max_stack_frame, frame(fn))
    _worst_stack(model)

    called = {c.callee for c in model.calls}
    roots = [f for f in model.functions.values() if f.is_defined and not f.is_isr and
             (f.is_entry or f.id not in called)]
    isrs = [f for f in model.functions.values() if f.is_defined and f.is_isr]
    worst_task = max(roots, key=lambda f: f.worst_stack, default=None)
    worst_isr = max(isrs, key=lambda f: f.worst_stack, default=None)
    task_depth = worst_task.worst_stack if worst_task else 0
    isr_depth = (worst_isr.worst_stack + profile.isr_stack_overhead) if worst_isr else 0
    data = sum(f.data for f in model.files.values())
    bss = sum(f.bss for f in model.files.values())
    rodata = sum(f.rodata for f in model.files.values())
    worst_stack = task_depth + isr_depth
    for name, fi in model.files.items():
        per_file[name] = {"data": fi.data, "bss": fi.bss, "rodata": fi.rodata,
                          "max_stack_frame": fi.max_stack_frame}
    model.memory = {
        "word_size": word,
        "totals": {"data": data, "bss": bss, "rodata": rodata, "ram_static": data + bss,
                   "ram": data + bss + worst_stack, "flash_data": data + rodata,
                   "worst_stack": worst_stack, "task_stack": task_depth, "isr_stack": isr_depth},
        "budgets": {"ram": profile.ram_budget, "flash": profile.flash_budget, "stack": profile.stack_budget},
        "worst_task": {"function": worst_task.id, "path": worst_task.worst_path} if worst_task else None,
        "worst_isr": {"function": worst_isr.id, "path": worst_isr.worst_path} if worst_isr else None,
        "roots": [f.id for f in roots],
        "isrs": [f.id for f in isrs],
        "per_file": per_file,
        "measured": bool(stack_usage),
        "unknowns": _unknowns(model),
    }


def frame(fn: Function) -> int:
    return fn.stack_frame_measured if fn.stack_frame_measured is not None else fn.stack_frame


def _worst_stack(model: ProjectModel) -> None:
    callees: dict[str, list[str]] = {}
    for c in model.calls:
        callees.setdefault(c.caller, [])
        if c.callee not in callees[c.caller]:
            callees[c.caller].append(c.callee)
    memo: dict[str, tuple[int, list[str]]] = {}
    on_stack: set[str] = set()
    recursive: set[str] = set()

    def visit(fid: str) -> tuple[int, list[str]]:
        if fid in memo:
            return memo[fid]
        fn = model.functions.get(fid)
        if fn is None or not fn.is_defined:
            return 0, [fid]
        if fid in on_stack:
            recursive.add(fid)
            return 0, [fid]
        on_stack.add(fid)
        best, best_path = 0, []
        for cid in callees.get(fid, []):
            if cid in on_stack:
                recursive.add(cid)
                recursive.add(fid)
                continue
            d, p = visit(cid)
            if d > best or not best_path:
                best, best_path = d, p
        on_stack.discard(fid)
        res = (frame(fn) + best, [fid] + best_path)
        memo[fid] = res
        return res

    import sys
    old = sys.getrecursionlimit()
    sys.setrecursionlimit(max(old, 10000))
    try:
        for fid in list(model.functions):
            visit(fid)
    finally:
        sys.setrecursionlimit(old)
    # every function on a cycle is recursive
    for fid in _cycle_members(callees):
        recursive.add(fid)
    for fid, fn in model.functions.items():
        d, p = memo.get(fid, (frame(fn), [fid]))
        fn.worst_stack, fn.worst_path = d, p
        fn.recursive = fid in recursive


def _cycle_members(graph: dict[str, list[str]]) -> set[str]:
    """Tarjan's strongly connected components; returns ids that are on a call cycle."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    onst: set[str] = set()
    out: set[str] = set()
    counter = [0]

    def strong(v: str) -> None:
        work = [(v, iter(graph.get(v, [])))]
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        onst.add(v)
        while work:
            node, it = work[-1]
            advanced = False
            for w in it:
                if w not in index:
                    index[w] = low[w] = counter[0]
                    counter[0] += 1
                    stack.append(w)
                    onst.add(w)
                    work.append((w, iter(graph.get(w, []))))
                    advanced = True
                    break
                if w in onst:
                    low[node] = min(low[node], index[w])
            if advanced:
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[node])
            if low[node] == index[node]:
                comp = []
                while True:
                    w = stack.pop()
                    onst.discard(w)
                    comp.append(w)
                    if w == node:
                        break
                if len(comp) > 1 or node in graph.get(node, []):
                    out.update(comp)

    for v in list(graph):
        if v not in index:
            strong(v)
    return out


def _unknowns(model: ProjectModel) -> list[dict]:
    out = []
    for fn in model.functions.values():
        if not fn.is_defined:
            continue
        reasons = []
        if fn.recursive:
            reasons.append("recursion")
        if fn.calls_function_pointer:
            reasons.append("call through function pointer")
        if fn.has_vla:
            reasons.append("variable-length array")
        if fn.has_alloca:
            reasons.append("alloca")
        if reasons:
            out.append({"function": fn.id, "reasons": reasons})
    return out


# ---- optional build artefacts ----------------------------------------------------------------------------
def read_stack_usage(folder: str | Path) -> dict[str, int]:
    """Read GCC -fstack-usage .su files: 'file.c:12:6:func<TAB>16<TAB>static'."""
    out: dict[str, int] = {}
    for p in Path(folder).rglob("*.su"):
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            name = parts[0].rsplit(":", 1)[-1]
            try:
                out[name] = max(out.get(name, 0), int(parts[1]))
            except ValueError:
                continue
    return out


_MAP_LINE = re.compile(r"^\s*(\.(?:text|data|bss|rodata|sdata|sbss|zdata|zbss)[\w.]*)?\s+0x[0-9a-fA-F]+\s+"
                       r"0x([0-9a-fA-F]+)\s+(\S+\.o\w*)")


def read_gnu_map(path: str | Path) -> dict[str, dict[str, int]]:
    """Per object file section sizes from a GNU ld .map file."""
    out: dict[str, dict[str, int]] = {}
    current = None
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if s.startswith(".") and len(s.split()) == 1:
            current = s
            continue
        m = _MAP_LINE.match(line)
        if not m:
            continue
        sect = m.group(1) or current or ""
        size = int(m.group(2), 16)
        obj = Path(m.group(3)).stem
        kind = next((k for k in ("text", "rodata", "data", "bss") if k in sect), None)
        if kind is None or size == 0:
            continue
        if "sdata" in sect or "zdata" in sect:
            kind = "data"
        if "sbss" in sect or "zbss" in sect:
            kind = "bss"
        out.setdefault(obj, {"text": 0, "data": 0, "bss": 0, "rodata": 0})[kind] += size
        current = None
    return out
