"""Inter-procedural bounds rules: values passed by callers that overrun arrays inside the callee."""
from __future__ import annotations

from ..engine import Context, rule

T6 = "ISO 26262-6 Table 1 (1d) defensive implementation"


class _Index:
    """Per-function lookup of subscript events and loops, built once per analysis."""

    def __init__(self, ctx: Context):
        m = ctx.model
        self.subs: dict[str, list] = {}
        self.calls: dict[str, list] = {}
        for ev in m.events:
            if ev.kind == "subscript" and ev.function:
                self.subs.setdefault(ev.function, []).append(ev)
            elif ev.kind == "callsite" and ev.function:
                self.calls.setdefault(ev.data.get("callee"), []).append(ev)
        self.loops: dict[str, list] = {}
        for lp in m.loops.values():
            self.loops.setdefault(lp.function, []).append(lp)


def _idx(ctx: Context) -> _Index:
    if not hasattr(ctx, "_interproc"):
        ctx._interproc = _Index(ctx)
    return ctx._interproc


def _loop_hi(lp, bound: int):
    if lp.init is None or not lp.step or lp.step < 0:
        return None
    hi = {"<": bound - 1, "!=": bound - 1, "<=": bound}.get(lp.cond_op)
    return (lp.init, hi) if hi is not None and hi >= lp.init else None


@rule("MEM-09", "Caller passes index or length that overruns an array in the callee", "Critical",
      {"MISRA C:2012": "Rule 18.1, Directive 4.11", "CERT C": "ARR30-C, ARR38-C", "ISO 26262-6": T6})
def caller_overrun(ctx: Context):
    m = ctx.model
    ix = _idx(ctx)
    for callee_id, sites in ix.calls.items():
        fn = m.functions.get(callee_id)
        if fn is None or not fn.is_defined or not fn.params:
            continue
        subs = ix.subs.get(callee_id, [])
        loops = ix.loops.get(callee_id, [])
        for cs in sites:
            args = cs.data.get("args", [])
            if len(args) != len(fn.params):
                continue
            for i, a in enumerate(args):
                c = a.get("const")
                if c is None:
                    continue
                p = fn.params[i]
                pname = m.symbol_name(p)
                # 1) the parameter is used directly as an index
                for s in subs:
                    n = s.data.get("length")
                    if s.data.get("index_var") != p or n is None or s.data.get("index_checked"):
                        continue
                    if any(m.loops.get(l) and m.loops[l].counter == p for l in s.loops):
                        continue
                    k = c + (s.data.get("index_off") or 0)
                    if 0 <= k < n:
                        continue
                    yield ctx.finding(
                        "MEM-09", cs.file, cs.line,
                        f"{fn.name}() is called with {pname} = {c}, and it uses '{s.data['index_text']}' as an "
                        f"index into '{s.data['array']}' (line {s.line}), which has {n} elements. Index {k} is "
                        f"outside the array.",
                        f"Pass a value from 0 to {n - 1 - (s.data.get('index_off') or 0)}, and add a range check "
                        f"in {fn.name}() so a wrong caller cannot overrun '{s.data['array']}'.",
                        function=cs.function, symbol=s.data["array"])
                    break
                # 2) the parameter is a loop bound in the callee
                for lp in loops:
                    if lp.bound_var != p:
                        continue
                    rng = _loop_hi(lp, c)
                    if rng is None:
                        continue
                    lo, hi = rng
                    for s in subs:
                        if s.data.get("index_var") != lp.counter or lp.id not in s.loops:
                            continue
                        hi_k = hi + (s.data.get("index_off") or 0)
                        n, where = s.data.get("length"), s.data["array"]
                        bp = s.data.get("base_param")
                        if n is None and bp in fn.params:
                            j = fn.params.index(bp)
                            if j < len(args) and args[j].get("array_len") is not None:
                                n = args[j]["array_len"]
                                where = f"{args[j]['text']} (passed as '{m.symbol_name(bp)}')"
                        if n is None or hi_k < n:
                            continue
                        yield ctx.finding(
                            "MEM-09", cs.file, cs.line,
                            f"{fn.name}() is called with {pname} = {c}. Its loop on line {lp.line} then indexes "
                            f"{where} up to {hi_k}, but it has only {n} elements (0 to {n - 1}).",
                            f"Pass at most {n - (hi_k - hi) - (1 if lp.cond_op == '<=' else 0)} for {pname}, or "
                            f"pass the real buffer size with sizeof() and let {fn.name}() check it.",
                            function=cs.function, symbol=where.split(" ")[0])
                        break


@rule("MEM-10", "Index from caller used without range check", "Medium",
      {"MISRA C:2012": "Directive 4.11", "CERT C": "ARR30-C, API00-C", "ISO 26262-6": T6})
def unchecked_param_index(ctx: Context):
    m = ctx.model
    ix = _idx(ctx)
    seen = set()
    for fid, subs in ix.subs.items():
        fn = m.functions.get(fid)
        if fn is None:
            continue
        for s in subs:
            p, n = s.data.get("index_var"), s.data.get("length")
            if p is None or n is None or p not in fn.params or s.data.get("index_checked"):
                continue
            if any(m.loops.get(l) and m.loops[l].counter == p for l in s.loops):
                continue
            if (fid, p) in seen:
                continue
            seen.add((fid, p))
            i = fn.params.index(p)
            sites = [cs for d in m.definitions(fid) for cs in ix.calls.get(d, [])]
            consts = [cs.data["args"][i].get("const") for cs in sites if i < len(cs.data.get("args", []))]
            off = s.data.get("index_off") or 0
            if sites and consts and all(c is not None and 0 <= c + off < n for c in consts):
                continue      # every caller passes a safe constant
            v = m.variables.get(p)
            bits = (v.size * 8) if v and v.size else 0
            if bits and bits <= 16 and not (v.type or "").startswith(("int", "sint", "signed")) and \
                    (1 << bits) <= n - off:
                continue      # the parameter type cannot hold an out-of-range value
            pname = m.symbol_name(p)
            yield ctx.finding(
                "MEM-10", s.file, s.line,
                f"Parameter '{pname}' of {fn.name}() indexes '{s.data['array']}' ({n} elements) without any range "
                f"check, so a caller (or corrupted input) can write outside the array.",
                f"Add 'if ({pname} < {n - off}u)' before the access (use the array's length macro) and report "
                f"E_NOT_OK otherwise.",
                function=fid, symbol=s.data["array"], confidence="Medium",
                severity="High" if s.data.get("write") else "Medium")
