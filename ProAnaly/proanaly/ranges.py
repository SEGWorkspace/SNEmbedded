"""Value range analysis across functions (interval abstract interpretation).

For every integer variable ProAnaly collects the values written to it: constants, right-hand expressions
(evaluated over intervals), arguments passed at every call site (for parameters) and the implicit 0 of static
data. A variable whose writes are all known gets an evidence-based range; one that is written in a way the
analysis cannot follow (through a pointer, as an array element, by a growing self-update) has no range. The
iteration runs to a fixed point; ranges that keep growing are dropped (widening).

The ranges are then used to decide every array access:
  * proven safe   - every possible index is inside the array,
  * proven unsafe - some reachable value is outside it (RNG-01), with the write that produces it,
  * unknown       - the index depends on data the analysis cannot bound.
Expression rules: '% n' gives 0..n-1 and '& m' gives 0..m for any non-negative left side, casts wrap to the
target type, comparisons give 0..1, calls and memory reads are unknown.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from .model import ProjectModel

TOKEN = re.compile(r"\s*(0[xX][0-9a-fA-F]+[uUlL]*|\d+[uUlL]*|[A-Za-z_]\w*|<<|>>|<=|>=|==|!=|&&|\|\||->|[-+*/%&|^~!()?:<>.\[\],])")
TYPE_BITS = {"uint8": (8, False), "uint8_t": (8, False), "sint8": (8, True), "int8_t": (8, True),
             "uint16": (16, False), "uint16_t": (16, False), "sint16": (16, True), "int16_t": (16, True),
             "uint32": (32, False), "uint32_t": (32, False), "sint32": (32, True), "int32_t": (32, True),
             "boolean": (8, False), "bool": (8, False), "char": (8, True), "short": (16, True), "int": (32, True),
             "unsigned": (32, False), "long": (32, True), "PduLengthType": (16, False), "PduIdType": (16, False)}
MAX_ROUNDS = 12
WIDEN_AFTER = 5


@dataclass(frozen=True)
class Iv:
    lo: int
    hi: int
    weak: bool = False          # derived from a type's limits, not from the code

    def join(self, o: "Iv") -> "Iv":
        return Iv(min(self.lo, o.lo), max(self.hi, o.hi), self.weak or o.weak)

    def __str__(self) -> str:
        return str(self.lo) if self.lo == self.hi else f"{self.lo}..{self.hi}"


def type_iv(bits: int, signed: bool) -> Optional[Iv]:
    if not bits:
        return None
    return Iv(-(1 << (bits - 1)), (1 << (bits - 1)) - 1, True) if signed else Iv(0, (1 << bits) - 1, True)


def _num(tok: str) -> int:
    return int(tok.rstrip("uUlL"), 0)


class Evaluator:
    """Interval value of a C expression text in the scope of one function."""

    def __init__(self, model: ProjectModel, ranges: dict, scope: dict, macros: dict, loop_ranges: dict):
        self.model, self.ranges, self.scope, self.macros, self.loop_ranges = model, ranges, scope, macros, loop_ranges
        self.used: set[str] = set()

    def eval(self, text: str, fid: Optional[str], file: str, depth: int = 0) -> Optional[Iv]:
        if (text or "").endswith("..."):  # text_of() cut a long expression short: its value is unknown
            return None
        toks = TOKEN.findall(text or "")
        if not toks or "".join(toks).replace(" ", "") != re.sub(r"\s+", "", text or ""):
            return None
        self.toks, self.i, self.fid, self.file, self.depth = toks, 0, fid, file, depth
        try:
            v = self._ternary()
        except (ValueError, IndexError, ZeroDivisionError, OverflowError):
            return None
        return v if self.i == len(self.toks) else None

    # recursive descent ------------------------------------------------------------------------------------
    def _peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else None

    def _take(self, t=None):
        tok = self._peek()
        if tok is None:                    # ran out of tokens (unbalanced text): give up, never spin
            raise ValueError("end")
        if t is not None and tok != t:
            raise ValueError(t)
        self.i += 1
        return tok

    def _ternary(self):
        c = self._binary(0)
        if self._peek() == "?":
            self._take()
            a = self._ternary()
            self._take(":")
            b = self._ternary()
            return None if a is None or b is None else a.join(b)
        return c

    PREC = [("||",), ("&&",), ("|",), ("^",), ("&",), ("==", "!="), ("<", "<=", ">", ">="), ("<<", ">>"),
            ("+", "-"), ("*", "/", "%")]

    def _binary(self, level):
        if level == len(self.PREC):
            return self._unary()
        left = self._binary(level + 1)
        while self._peek() in self.PREC[level]:
            op = self._take()
            right = self._binary(level + 1)
            left = self._apply(op, left, right)
        return left

    def _apply(self, op, a, b):
        if op in ("==", "!=", "<", "<=", ">", ">=", "&&", "||"):
            return Iv(0, 1)
        if op == "%" and b is not None and b.lo == b.hi and b.lo > 0 and (a is None or a.lo >= 0):
            return Iv(0, b.lo - 1)
        if op == "&":
            for m, o in ((b, a), (a, b)):
                if m is not None and m.lo == m.hi and m.lo >= 0:
                    if o is not None and o.lo >= 0 and not o.weak:
                        return Iv(0, min(o.hi, m.lo))
                    return Iv(0, m.lo)
        if a is None or b is None:
            return None
        weak = a.weak or b.weak
        if op == "+":
            return Iv(a.lo + b.lo, a.hi + b.hi, weak)
        if op == "-":
            return Iv(a.lo - b.hi, a.hi - b.lo, weak)
        if op == "*":
            c = [a.lo * b.lo, a.lo * b.hi, a.hi * b.lo, a.hi * b.hi]
            return Iv(min(c), max(c), weak)
        if op == "/":
            if b.lo <= 0 <= b.hi:
                return None
            c = [int(x / y) for x in (a.lo, a.hi) for y in (b.lo, b.hi)]
            return Iv(min(c), max(c), weak)
        if op == "%":
            return None
        if op in ("<<", ">>") and b.lo >= 0 and b.hi < 64 and a.lo >= 0:
            return Iv(a.lo << b.lo, a.hi << b.hi, weak) if op == "<<" else Iv(a.lo >> b.hi, a.hi >> b.lo, weak)
        if op == "|" and a.lo >= 0 and b.lo >= 0:
            return Iv(max(a.lo, b.lo), (1 << max(a.hi, b.hi).bit_length()) - 1, weak)
        if op == "^" and a.lo >= 0 and b.lo >= 0:
            return Iv(0, (1 << max(a.hi, b.hi).bit_length()) - 1, weak)
        return None

    def _unary(self):
        t = self._peek()
        if t == "-":
            self._take()
            v = self._unary()
            return None if v is None else Iv(-v.hi, -v.lo, v.weak)
        if t == "+":
            self._take()
            return self._unary()
        if t == "!":
            self._take()
            self._unary()
            return Iv(0, 1)
        if t == "~":
            self._take()
            self._unary()
            return None
        if t == "(":
            # cast?
            j = self.i + 1
            names = []
            while j < len(self.toks) and re.match(r"[A-Za-z_]\w*$", self.toks[j]):
                names.append(self.toks[j])
                j += 1
            if names and j < len(self.toks) and self.toks[j] == ")" and (names[-1] in TYPE_BITS or
                                                                         names[0] in ("unsigned", "signed", "const")):
                self.i = j + 1
                v = self._unary()
                key = names[-1]
                bits, signed = TYPE_BITS.get(key, (32, names[0] != "unsigned"))
                if names[0] == "unsigned":
                    signed = False
                tr = type_iv(bits, signed)
                if v is None:
                    return tr
                if tr and (v.lo < tr.lo or v.hi > tr.hi):
                    return tr
                return v
            self._take("(")
            v = self._ternary()
            self._take(")")
            return self._postfix(v)
        return self._postfix(self._primary())

    def _postfix(self, v):
        while self._peek() in ("[", ".", "->", "("):
            t = self._take()
            if t == "[":
                self._ternary()
                self._take("]")
            elif t == "(":
                depth = 1
                while depth:
                    x = self._take()
                    depth += {"(": 1, ")": -1}.get(x, 0)
            else:
                self._take()
            v = None
        return v

    def _primary(self):
        t = self._take()
        if t is None:
            raise ValueError("end")
        if t[0].isdigit():
            n = _num(t)
            return Iv(n, n)
        if t == "sizeof":
            return None
        if re.match(r"[A-Za-z_]\w*$", t):
            if self._peek() == "(":
                return None            # call: unknown (postfix skips the arguments)
            vid = self.scope.get((self.fid, self.file, t)) or self.scope.get((self.fid, t)) or \
                self.scope.get((self.file, t)) or self.scope.get(("", t))
            if vid:
                self.used.add(vid)
                lr = self.loop_ranges.get(vid)
                if lr is not None:
                    return lr
                r = self.ranges.get(vid)
                if r is not None:
                    return r
                v = self.model.variables[vid]
                return type_iv(v.int_bits, v.is_signed) if v.is_integer else None
            m = self.macros.get(t)
            if m is not None and self.depth < 8:
                sub = Evaluator(self.model, self.ranges, self.scope, self.macros, self.loop_ranges)
                return sub.eval(m, self.fid, self.file, self.depth + 1)
            return None
        raise ValueError(t)


def _scope(model: ProjectModel) -> dict:
    sc: dict = {}
    for v in model.variables.values():
        if v.function:
            # one function id can have several definitions (variants, stubs, one main() per image): the file
            # tells their variables apart
            sc[(v.function, v.file, v.name)] = v.id
            sc[(v.function, v.name)] = v.id
        elif v.storage == "file_static":
            sc[(v.file, v.name)] = v.id
        else:
            sc.setdefault(("", v.name), v.id)
    return sc


def compute(model: ProjectModel) -> dict:
    macros = {m.name: m.value for m in model.macros.values() if not m.function_like and m.value}
    scope = _scope(model)
    assigns: dict[str, list] = {}
    for e in model.events:
        if e.kind == "assign" and e.data.get("lhs") in model.variables:
            assigns.setdefault(e.data["lhs"], []).append(e)
    writes: dict[str, int] = {}
    blocked: set[str] = set()
    for a in model.accesses:
        if a.symbol not in model.variables:
            continue
        if a.kind in ("W", "RW") and not a.indirect:
            writes[a.symbol] = writes.get(a.symbol, 0) + 1
        if a.kind == "&" or a.indirect:
            blocked.add(a.symbol)
    # call sites per callee
    calls: dict[str, list] = {}
    for e in model.events:
        if e.kind == "callsite":
            calls.setdefault(e.data.get("callee") or "", []).append(e)
    fn_addr_taken = {a.symbol for a in model.accesses if a.kind == "&" and a.symbol in model.functions}

    cand = []
    for v in model.variables.values():
        if not v.is_integer or v.is_array or v.is_pointer or v.id in blocked or v.is_volatile:
            continue
        if v.storage == "param":
            fn = model.functions.get(v.function or "")
            if fn is None or fn.is_isr:
                continue
            defs = model.definitions(fn.id)   # which copy a caller links to is a guess: use the calls of all
            if not any(calls.get(d) for d in defs) or any(d in fn_addr_taken for d in defs):
                continue
            if v.id not in fn.params:     # redefined in the same file: position unknown
                continue
            if writes.get(v.id):          # parameter reassigned inside the function
                continue
        elif v.storage == "extern":
            continue
        else:
            if writes.get(v.id, 0) > len(assigns.get(v.id, [])):
                continue
        cand.append(v)

    ranges: dict[str, Iv] = {}
    sources: dict[str, list] = {v.id: [] for v in cand}
    dead: set[str] = set()
    for rnd in range(MAX_ROUNDS):
        changed = False
        for v in cand:
            if v.id in dead:
                continue
            ev = Evaluator(model, ranges, scope, macros, {})     # dead variables are never left in ranges
            vals: list[tuple[Iv, str]] = []
            ok = True
            if v.storage == "param":
                fn = model.functions[v.function]
                idx = fn.params.index(v.id)
                for c in (c for d in model.definitions(fn.id) for c in calls.get(d, ())):
                    args = c.data.get("args") or []
                    if idx >= len(args):
                        ok = False
                        break
                    a = args[idx]
                    r = Iv(a["const"], a["const"]) if a.get("const") is not None else \
                        ev.eval(a.get("text", ""), c.function, c.file)
                    if r is None:
                        ok = False
                        break
                    shown = a["const"] if a.get("const") is not None else a.get("text")
                    vals.append((r, f"{model.fname(c.function)}() passes {shown} "
                                    f"at {c.file}:{c.line}"))
            else:
                if v.is_static_storage and not v.initialized:
                    vals.append((Iv(0, 0), "implicit initial value 0"))
                for e in assigns.get(v.id, []):
                    d = e.data
                    r = Iv(d["value"], d["value"]) if d.get("value") is not None and d["op"] in ("=", "init") \
                        else ev.eval(d.get("text", ""), e.function, e.file)
                    if r is not None and d["op"] not in ("=", "init"):
                        cur = ranges.get(v.id)
                        r = ev._apply(d["op"][:-1], cur, r) if cur is not None else None
                    if r is None:
                        ok = False
                        break
                    vals.append((r, f"{d['op'] if d['op'] != 'init' else '='} {d.get('text') or d.get('value')} "
                                    f"at {e.file}:{e.line}"))
            if not ok or not vals:
                if v.id in ranges or not ok:
                    dead.add(v.id)
                    ranges.pop(v.id, None)
                    changed = True
                continue
            new = vals[0][0]
            for r, _ in vals[1:]:
                new = new.join(r)
            tr = type_iv(v.int_bits, v.is_signed)
            if tr and (new.lo < tr.lo or new.hi > tr.hi):
                new = Iv(tr.lo, tr.hi, True)            # wraps: the whole type range is possible
            old = ranges.get(v.id)
            if old != new:
                if old is not None and rnd >= WIDEN_AFTER:
                    dead.add(v.id)
                    ranges.pop(v.id, None)
                else:
                    ranges[v.id] = new
                    sources[v.id] = vals
                changed = True
        if not changed:
            break
    return {"ranges": ranges, "sources": sources, "scope": scope, "macros": macros}


def loop_ranges_for(model: ProjectModel, loops: tuple) -> dict:
    out = {}
    for lid in loops or ():
        lp = model.loops.get(lid)
        if lp and lp.counter and lp.counter_range():
            lo, hi = lp.counter_range()
            out[lp.counter] = Iv(lo, hi)
    return out


def judge(model: ProjectModel, info: dict) -> list[dict]:
    """Verdict for every array access with a known length."""
    out = []
    for e in model.events:
        if e.kind != "subscript" or not e.data.get("length") or e.data.get("index_const") is not None:
            continue
        d = e.data
        ev = Evaluator(model, info["ranges"], info["scope"], info["macros"], loop_ranges_for(model, e.loops))
        r = ev.eval(d.get("index_text", ""), e.function, e.file)
        n = d["length"]
        verdict = "unknown"
        if r is not None and not r.weak:
            verdict = "safe" if r.lo >= 0 and r.hi < n else "unsafe"
        elif r is not None and r.lo >= 0 and r.hi < n:
            verdict = "safe"          # even the type's full range fits
        if verdict == "unsafe" and (d.get("index_checked") or d.get("index_text_checked")):
            verdict = "unknown"       # guarded by a check the interval domain does not model
        if verdict == "unsafe" and any(len(model.definitions(model.variables[v].function or "")) > 1
                                       for v in ev.used if model.variables[v].storage == "param"):
            verdict = "unknown"       # the bad value may only be passed to another copy of this function
        out.append({"file": e.file, "line": e.line, "function": e.function, "array": d.get("array"), "length": n,
                    "index": d.get("index_text"), "range": None if r is None else [r.lo, r.hi],
                    "weak": bool(r and r.weak), "verdict": verdict, "write": bool(d.get("write")),
                    "vars": sorted(ev.used)})
    return out


def ensure(model: ProjectModel) -> dict:
    if "_ranges" not in model.meta:
        info = compute(model)
        verdicts = judge(model, info)
        model.meta["_ranges"] = {"info": info, "verdicts": verdicts}
        vr = []
        for vid, r in sorted(info["ranges"].items(), key=lambda x: model.variables[x[0]].name):
            v = model.variables[vid]
            if r.weak:
                continue
            vr.append({"var": v.name, "function": model.fname(v.function) if v.function else "", "file": v.file,
                       "line": v.line, "range": [r.lo, r.hi],
                       "sources": [s for _, s in info["sources"].get(vid, [])][:6]})
        model.meta["ranges"] = {
            "safe": sum(1 for x in verdicts if x["verdict"] == "safe"),
            "unsafe": sum(1 for x in verdicts if x["verdict"] == "unsafe"),
            "unknown": sum(1 for x in verdicts if x["verdict"] == "unknown"),
            "accesses": [{**x, "function": model.fname(x["function"]) if x["function"] else "",
                          "vars": [model.variables[v].name for v in x["vars"] if v in model.variables]}
                         for x in verdicts],
            "variables": vr}
    return model.meta["_ranges"]
