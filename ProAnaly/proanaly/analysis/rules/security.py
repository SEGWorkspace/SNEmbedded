"""SEC rules: untrusted data (bus frames, diagnostic requests, sockets) reaching memory operations unchecked."""
from __future__ import annotations

from ..engine import Context, rule

REFS = {"ISO/SAE 21434": "RQ-10-04 / RQ-10-05 (cybersecurity design, input validation)",
        "CERT C": "ARR30-C, INT04-C", "CWE": "CWE-129 / CWE-120 / CWE-606"}


def _taint(ctx: Context):
    from ...taint import ensure
    return ensure(ctx.model, ctx.profile)


def _path(info: dict) -> str:
    via = [v for i, v in enumerate(info["via"]) if v and (i == 0 or v != info["via"][i - 1])]
    return " (path " + " → ".join(f"{v}()" for v in via) + ")" if len(via) > 1 else ""


@rule("SEC-01", "Untrusted value used as array index without a range check", "Critical",
      {**REFS, "CWE": "CWE-129"})
def tainted_index(ctx: Context):
    t = _taint(ctx)
    for e in ctx.model.events:
        if e.kind != "subscript":
            continue
        d = e.data
        if d.get("index_checked") or d.get("index_text_checked"):
            continue
        vars_ = list(d.get("index_vars") or ([d["index_var"]] if d.get("index_var") else []))
        bad = [v for v in vars_ if v in t and v not in (d.get("index_vars_checked") or [])]
        if not bad:
            continue
        v = ctx.model.variables[bad[0]]
        info = t[bad[0]]
        n = d.get("length")
        size = f"'{d.get('array')}' has {n} elements" if n else f"the size of '{d.get('array')}' is not known here"
        yield ctx.finding(
            "SEC-01", e.file, e.line,
            f"Index '{d.get('index_text')}' uses '{v.name}', which comes from {info['origin']}"
            f"{_path(info)}. It is not range-checked before use and {size}. A crafted message can "
            f"{'write' if d.get('write') else 'read'} outside the array.",
            f"Check the value first, for example: if ({v.name} < {n or 'ARRAY_LEN'}u) {{ ... }} else {{ "
            f"/* reject the message and report it */ }}.",
            function=e.function, symbol=v.name,
            severity="Critical" if d.get("write") else "High")


@rule("SEC-02", "Untrusted length used for a copy without a check", "Critical", {**REFS, "CWE": "CWE-120"})
def tainted_copy(ctx: Context):
    t = _taint(ctx)
    for e in ctx.model.events:
        if e.kind != "copy":
            continue
        d = e.data
        if d.get("size_checked") or d.get("size_text_checked"):
            continue
        vars_ = list(d.get("size_vars") or ([d["size_var"]] if d.get("size_var") else []))
        bad = [v for v in vars_ if v in t and v not in (d.get("size_vars_checked") or [])]
        if not bad:
            continue
        v = ctx.model.variables[bad[0]]
        info = t[bad[0]]
        dst = d.get("dst") or {}
        cap = ""
        if dst.get("len") and dst.get("elem"):
            cap = f" The destination '{dst.get('base_name')}' holds {dst['len'] * dst['elem']} bytes."
        yield ctx.finding(
            "SEC-02", e.file, e.line,
            f"{d.get('func')}() copies '{v.name}' bytes, a length that comes from {info['origin']}"
            f"{_path(info)}, with no check against the buffer size.{cap} A long frame overflows the buffer.",
            f"Reject or clamp the length first: if ({v.name} > sizeof({dst.get('base_name') or 'dst'})) "
            f"{{ return E_NOT_OK; }}.",
            function=e.function, symbol=v.name)


@rule("SEC-03", "Loop count taken from untrusted data", "High", {**REFS, "CWE": "CWE-606"})
def tainted_loop(ctx: Context):
    t = _taint(ctx)
    m = ctx.model
    for lp in m.loops.values():
        if lp.bound_checked:
            continue
        cand = [lp.bound_var] if lp.bound_var else []
        cand += list(lp.cond_vars)
        for a in m.accesses_in(lp.function):
            if a.line == lp.line and a.kind in ("R", "RW") and a.symbol != lp.counter:
                cand.append(a.symbol)
        bad = next((v for v in cand if v in t), None)
        if bad is None:
            continue
        v = m.variables[bad]
        info = t[bad]
        yield ctx.finding(
            "SEC-03", lp.file, lp.line,
            f"The loop test '{lp.cond_text[:70]}' depends on '{v.name}', which comes from {info['origin']}. "
            f"A crafted value makes the loop run longer than planned (timing) and, if the counter indexes a "
            f"buffer, past its end.",
            "Limit the count to a fixed maximum (the buffer length) before the loop, and reject larger values.",
            function=lp.function, symbol=lp.counter_name or v.name)
