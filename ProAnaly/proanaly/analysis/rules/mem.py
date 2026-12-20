"""MEM rules: bounds, copies, overlaps, escaping addresses, uninitialised reads, heap use."""
from __future__ import annotations

from ...model import ADDRESS_OF, READ, READ_WRITE, STORAGE_LOCAL, WRITE
from ..engine import Context, rule

T6 = "ISO 26262-6 Table 1 (1d) defensive implementation"


def _index_range(ctx: Context, ev) -> tuple[int, int, object] | None:
    """Range of the index variable from the innermost enclosing loop that counts it."""
    var = ev.data.get("index_var")
    for lid in reversed(ev.loops):
        lp = ctx.loop(lid)
        if lp is None or lp.counter != var:
            continue
        rng = lp.counter_range()
        if rng is None:
            return None
        return rng[0], rng[1], lp
    return None


@rule("MEM-01", "Array index out of bounds", "Critical",
      {"MISRA C:2012": "Rule 18.1", "CERT C": "ARR30-C", "ISO 26262-6": T6})
def array_const_index(ctx: Context):
    for ev in ctx.model.events:
        if ev.kind != "subscript":
            continue
        n, idx = ev.data.get("length"), ev.data.get("index_const")
        if n is None or idx is None:
            continue
        if idx < 0 or idx >= n:
            arr = ev.data["array"]
            what = "writes" if ev.data.get("write") else "reads"
            yield ctx.finding(
                "MEM-01", ev.file, ev.line,
                f"'{arr}[{idx}]' {what} outside the array: valid indexes are 0 to {n - 1}. "
                f"This touches memory that belongs to another object.",
                f"Use an index from 0 to {n - 1}, or enlarge '{arr}' if {idx + 1} elements are really needed. "
                f"Size arrays and loops with the same named constant.",
                function=ev.function, symbol=arr)


@rule("MEM-02", "Loop drives index past array end", "Critical",
      {"MISRA C:2012": "Rule 18.1, Rule 14.2", "CERT C": "ARR30-C", "ISO 26262-6": T6})
def array_loop_index(ctx: Context):
    for ev in ctx.model.events:
        if ev.kind != "subscript" or ev.data.get("index_var") is None:
            continue
        n = ev.data.get("length")
        if n is None:
            continue
        r = _index_range(ctx, ev)
        if r is None:
            continue
        lo, hi, lp = r
        off = ev.data.get("index_off") or 0
        lo, hi = lo + off, hi + off
        if hi < n and lo >= 0:
            continue
        arr = ev.data["array"]
        idx = ev.data.get("index_text") or lp.counter_name
        bad = hi if hi >= n else lo
        conf = "Medium" if lp.counter_written_in_body else "High"
        test = f"{lp.counter_name} {lp.cond_op} {lp.bound}"
        if hi >= n and lp.cond_op == "<=":
            fix = f"Change the loop test to '{lp.counter_name} < {lp.bound}' (line {lp.line})."
        else:
            fix = f"Limit '{idx}' to 0..{n - 1}: adjust the loop bounds on line {lp.line} or the array size."
        yield ctx.finding(
            "MEM-02", ev.file, ev.line,
            f"Loop on line {lp.line} ('{test}') gives '{idx}' values {lo} to {hi}, but '{arr}' has {n} elements "
            f"(0 to {n - 1}). Index {bad} is outside the array.",
            fix + " Use the same constant for the array length and the loop bound.",
            function=ev.function, symbol=arr, confidence=conf)


@rule("MEM-03", "Copy or fill larger than destination", "Critical",
      {"MISRA C:2012": "Rule 21.17, Rule 21.18", "CERT C": "ARR38-C", "ISO 26262-6": T6})
def copy_overflow(ctx: Context):
    for ev in ctx.model.events:
        if ev.kind != "copy":
            continue
        size = ev.data.get("size")
        if size is None:
            continue
        func = ev.data["func"]
        for role, sev in (("dst", "Critical"), ("src", "High")):
            o = ev.data.get(role) or {}
            ln, off = o.get("len"), o.get("byte_offset")
            if ln is None or off is None:
                continue
            avail = ln - off
            if size > avail:
                name = o.get("base_name") or role
                if role == "dst":
                    msg = (f"{func} writes {size} bytes into '{name}', which has room for {avail} bytes. "
                           f"{size - avail} bytes overwrite the memory after it.")
                    fix = (f"Copy at most sizeof({name}) bytes, e.g. {func}({name}, ..., sizeof({name})), "
                           f"or enlarge the destination.")
                else:
                    msg = (f"{func} reads {size} bytes from '{name}', which holds only {avail} bytes. "
                           f"{size - avail} bytes are read from unrelated memory.")
                    fix = f"Limit the length to the size of '{name}' ({avail} bytes)."
                yield ctx.finding("MEM-03", ev.file, ev.line, msg, fix, function=ev.function, symbol=name,
                                  severity=sev)


@rule("MEM-04", "Overlapping source and destination", "High",
      {"MISRA C:2012": "Rule 19.1", "CERT C": "EXP43-C", "ISO 26262-6": T6})
def copy_overlap(ctx: Context):
    for ev in ctx.model.events:
        if ev.kind != "copy" or ev.data["func"] in ("memmove", "memset", "sprintf", "snprintf", "vsnprintf"):
            continue
        d, s, size = ev.data.get("dst") or {}, ev.data.get("src") or {}, ev.data.get("size")
        if not d.get("base") or d.get("base") != s.get("base") or size is None:
            continue
        do, so = d.get("byte_offset"), s.get("byte_offset")
        if do is None or so is None:
            continue
        if do < so + size and so < do + size:
            yield ctx.finding(
                "MEM-04", ev.file, ev.line,
                f"{ev.data['func']} copies {size} bytes inside '{d.get('base_name')}' from byte {so} to byte {do}: "
                f"the two ranges overlap, so the result is undefined.",
                "Use memmove for overlapping ranges, or copy through a separate buffer.",
                function=ev.function, symbol=d.get("base_name", ""))


@rule("MEM-05", "Pointer arithmetic leaves the object", "High",
      {"MISRA C:2012": "Rule 18.1, Rule 18.4", "CERT C": "ARR38-C, ARR39-C", "ISO 26262-6": T6})
def pointer_arith(ctx: Context):
    for ev in ctx.model.events:
        if ev.kind != "ptr_arith":
            continue
        n, off = ev.data["length"], ev.data["offset"]
        if 0 <= off <= n:
            continue
        yield ctx.finding(
            "MEM-05", ev.file, ev.line,
            f"'{ev.text}' points {off} elements from the start of '{ev.data['array']}', which has {n} elements. "
            f"The pointer no longer points into the array.",
            "Keep pointer offsets within 0..length (one past the end only for comparisons), or use an index.",
            function=ev.function, symbol=ev.data["array"])


@rule("MEM-06", "Address of a local escapes", "Critical",
      {"MISRA C:2012": "Rule 18.6", "CERT C": "DCL30-C", "ISO 26262-6": T6})
def local_escape(ctx: Context):
    for ev in ctx.model.events:
        if ev.kind != "local_escape":
            continue
        var, how = ev.data["var"], ev.data["how"]
        yield ctx.finding(
            "MEM-06", ev.file, ev.line,
            f"The address of local '{var}' is {how}. '{var}' lives on the stack and is gone when the function "
            f"returns, so the pointer then refers to memory other functions reuse.",
            f"Make '{var}' static or file-scope, or let the caller pass in the buffer.",
            function=ev.function, symbol=var)


@rule("MEM-07", "Local read before it is written", "High",
      {"MISRA C:2012": "Rule 9.1", "CERT C": "EXP33-C", "ISO 26262-6": "ISO 26262-6 Table 6 (1c) initialisation of variables"})
def uninitialised(ctx: Context):
    m = ctx.model
    for v in m.variables.values():
        if v.storage != STORAGE_LOCAL or v.initialized or v.is_array:
            continue
        acc = sorted((a for a in m.accesses_of(v.id) if not a.indirect), key=lambda a: a.offset)
        first_read = None
        for a in acc:
            if a.kind == ADDRESS_OF:
                break          # filled through a pointer: cannot tell
            if a.kind in (READ, READ_WRITE):
                first_read = a
                break
        if first_read is None:
            continue
        writes = [a for a in acc if a.kind == WRITE and a.offset < first_read.offset]
        if not writes:
            yield ctx.finding(
                "MEM-07", first_read.file, first_read.line,
                f"Local '{v.name}' is read here but never given a value first, so it holds whatever was on the stack.",
                f"Initialise '{v.name}' where it is declared, e.g. '{v.type} {v.name} = 0;'.",
                function=v.function, symbol=v.name)
            continue
        if not _dominated(first_read.cond_path, [w.cond_path for w in writes]):
            yield ctx.finding(
                "MEM-07", first_read.file, first_read.line,
                f"Local '{v.name}' is only written on some paths (inside a condition or loop) before this read, "
                f"so it can be read uninitialised.",
                f"Initialise '{v.name}' at its declaration or write it on every path (add the missing else branch).",
                function=v.function, symbol=v.name, confidence="Medium")


def _dominated(rp: tuple, wpaths: list[tuple]) -> bool:
    """True when a write happens on every path to the read: a write on the read's own path, or writes in
    both the then and else branch of an if (recursively, so else-if chains count) that encloses the read."""
    rp = tuple(rp)
    wps = [tuple(w) for w in wpaths]
    if any(wp == rp[:len(wp)] for wp in wps):
        return True
    return any(_covers(rp[:k], wps) for k in range(len(rp) + 1))


def _covers(prefix: tuple, wps: list[tuple]) -> bool:
    under = [wp for wp in wps if wp[:len(prefix)] == prefix]
    if any(len(wp) == len(prefix) for wp in under):
        return True
    sides: dict[str, set] = {}
    for wp in under:
        nxt = wp[len(prefix)]
        if nxt.startswith("if:"):
            cid, side = nxt.rsplit(":", 1)
            sides.setdefault(cid, set()).add(side)
    for cid, ss in sides.items():
        if ss >= {"then", "else"} and _covers(prefix + (f"{cid}:then",), under) and \
                _covers(prefix + (f"{cid}:else",), under):
            return True
    return False


@rule("MEM-08", "Dynamic memory used", "Medium",
      {"MISRA C:2012": "Rule 21.3, Directive 4.12", "CERT C": "MEM31-C",
       "ISO 26262-6": "ISO 26262-6 Table 6 (1b) no dynamic objects"})
def heap_use(ctx: Context):
    for ev in ctx.model.events:
        if ev.kind != "heap":
            continue
        yield ctx.finding(
            "MEM-08", ev.file, ev.line,
            f"'{ev.data['name']}' uses the heap. Heap allocation can fail or fragment at run time, and its timing "
            f"is not predictable.",
            "Use statically allocated buffers or a fixed-size pool sized at design time.",
            function=ev.function, symbol=ev.data["name"])
