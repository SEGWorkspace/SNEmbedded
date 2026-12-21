"""PTR rules: NULL dereference after allocation, unchecked pointer parameters, use after free, double free."""
from __future__ import annotations

from ..engine import Context, rule

T6 = "ISO 26262-6 Table 1 (1d) defensive implementation"


def _by_function(ctx: Context, kinds: set[str]) -> dict:
    out: dict = {}
    for ev in ctx.model.events:
        if ev.kind in kinds and ev.function:
            out.setdefault(ev.function, []).append(ev)
    for evs in out.values():
        evs.sort(key=lambda e: (e.file, e.data.get("offset", 0) or 0, e.line, e.col))
    return out


def _reaches(earlier, later) -> bool:
    """The earlier event sits on every path that leads to the later one (same branch or an enclosing one)."""
    a, b = tuple(earlier.cond_path), tuple(later.cond_path)
    return b[:len(a)] == a


def _off(ev) -> int:
    return ev.data.get("offset") or 0


@rule("PTR-01", "Allocation result used without NULL check", "High",
      {"MISRA C:2012": "Directive 4.7", "CERT C": "EXP34-C, MEM32-C", "ISO 26262-6": T6})
def alloc_unchecked(ctx: Context):
    for fid, evs in _by_function(ctx, {"alloc", "deref"}).items():
        for i, al in enumerate(evs):
            if al.kind != "alloc":
                continue
            for d in evs[i + 1:]:
                if d.data.get("var") != al.data["var"]:
                    continue
                if d.kind == "alloc":
                    break
                if d.kind == "deref" and not d.data.get("checked"):
                    yield ctx.finding(
                        "PTR-01", d.file, d.line,
                        f"'{al.data['name']}' comes from {al.data['func']}() on line {al.line}, which returns NULL "
                        f"when memory runs out, and it is dereferenced here without a NULL test.",
                        f"Test '{al.data['name']}' against NULL right after {al.data['func']}() and handle the "
                        f"failure (or, better for ECU code, use a statically sized buffer).",
                        function=fid, symbol=al.data["name"])
                    break
                if d.kind == "deref":
                    break


@rule("PTR-02", "Pointer parameter dereferenced without NULL check", "Low",
      {"MISRA C:2012": "Directive 4.1, Directive 4.11", "CERT C": "EXP34-C", "ISO 26262-6": T6})
def param_unchecked(ctx: Context):
    m = ctx.model
    callers = {}
    for ev in m.events:
        if ev.kind == "callsite":
            callers.setdefault(ev.data.get("callee"), []).append(ev)
    seen = set()
    for ev in m.events:
        if ev.kind != "deref" or not ev.data.get("is_param") or ev.data.get("checked"):
            continue
        key = (ev.function, ev.data.get("var"))
        if key in seen:
            continue
        seen.add(key)
        fn = m.functions.get(ev.function)
        if fn is None:
            continue
        # if every caller passes the address of an object (or an array), NULL cannot reach this parameter
        try:
            idx = fn.params.index(ev.data["var"])
        except ValueError:
            idx = -1
        cs = callers.get(fn.id, [])
        if fn.is_static and cs and idx >= 0 and all(
                idx < len(c.data["args"]) and ("array_len" in c.data["args"][idx] or
                                               c.data["args"][idx].get("text", "").startswith("&"))
                for c in cs):
            continue
        yield ctx.finding(
            "PTR-02", ev.file, ev.line,
            f"Parameter '{ev.data['name']}' of {fn.name}() is dereferenced without a NULL test. A caller that "
            f"passes NULL makes the ECU read or write address 0.",
            f"Check '{ev.data['name']} != NULL_PTR' at the start of {fn.name}() and return E_NOT_OK, or document "
            f"the non-NULL precondition and verify every caller.",
            function=ev.function, symbol=ev.data["name"], confidence="Medium")


def _free_flow(ctx: Context):
    """Yield (free event, later event) pairs where the later event uses the freed pointer value."""
    for fid, evs in _by_function(ctx, {"free", "deref", "alloc", "ptr_assign", "callsite"}).items():
        for i, fr in enumerate(evs):
            if fr.kind != "free":
                continue
            var = fr.data["var"]
            for later in evs[i + 1:]:
                if _off(later) <= _off(fr):
                    continue
                if later.kind in ("alloc", "ptr_assign") and later.data.get("var") == var:
                    break
                if later.kind == "callsite":
                    if later.data.get("name") == "free":
                        continue      # reported through the free event itself
                    if any(a.get("var") == var for a in later.data.get("args", [])) and _reaches(fr, later):
                        yield fr, later
                        break
                    continue
                if later.data.get("var") == var and _reaches(fr, later):
                    yield fr, later
                    break


@rule("PTR-03", "Pointer used after free", "Critical",
      {"MISRA C:2012": "Rule 18.6, Rule 22.2", "CERT C": "MEM30-C", "ISO 26262-6": T6})
def use_after_free(ctx: Context):
    for fr, later in _free_flow(ctx):
        if later.kind == "free":
            continue
        how = "passed to " + later.data["name"] + "()" if later.kind == "callsite" else "dereferenced"
        name = fr.data["name"]
        yield _with_patch(ctx.finding(
            "PTR-03", later.file, later.line,
            f"'{name}' is {how} after free() on line {fr.line}. The memory may already belong to another "
            f"allocation, so this reads or corrupts unrelated data.",
            f"Set '{name} = NULL;' right after free() and do not use it again, or move the free() after the "
            f"last use.",
            function=later.function, symbol=name), ctx, fr, name)


def _with_patch(f, ctx: Context, fr, name: str):
    src = ctx.line_text(fr.file, fr.line)
    full = ctx.raw_line(fr.file, fr.line)
    if src.startswith("free(") and src.endswith(";") and full is not None:
        indent = full[:len(full) - len(full.lstrip())]
        f.patch = {"file": fr.file, "line": fr.line, "old": full, "new": full + "\n" + f"{indent}{name} = NULL;"}
    return f


@rule("PTR-04", "Memory freed twice", "Critical",
      {"MISRA C:2012": "Rule 22.2", "CERT C": "MEM30-C, MEM31-C", "ISO 26262-6": T6})
def double_free(ctx: Context):
    for fid, evs in _by_function(ctx, {"free", "alloc", "ptr_assign"}).items():
        for i, fr in enumerate(evs):
            if fr.kind != "free":
                continue
            for later in evs[i + 1:]:
                if later.data.get("var") != fr.data["var"]:
                    continue
                if later.kind != "free":
                    break
                if _reaches(fr, later):
                    name = fr.data["name"]
                    yield _with_patch(ctx.finding(
                        "PTR-04", later.file, later.line,
                        f"'{name}' is freed again here after free() on line {fr.line}. A double free corrupts the "
                        f"heap allocator's bookkeeping.",
                        f"Free '{name}' once, and set it to NULL after free() so a second call is harmless.",
                        function=fid, symbol=name), ctx, fr, name)
                break
