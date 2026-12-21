"""HIS metrics, duplicate code, unreachable code and struct layout."""
from __future__ import annotations

from ..engine import Context, rule

NAMES = {"STCYC": "cyclomatic complexity", "CALLING": "callers", "CALLS": "called functions",
         "PARAM": "parameters", "STMT": "statements", "LEVEL": "nesting depth", "RETURN": "return points",
         "GOTO": "goto statements"}


def _m(ctx: Context):
    from ...metrics import ensure
    return ensure(ctx.model, ctx.profile)


@rule("HIS-01", "Function outside the HIS metric limits", "Low",
      {"HIS": "Source Code Metrics v1.3.1", "ISO 26262-6": "Table 1, 1a/1b (low complexity, modularity)"})
def his_limits(ctx: Context):
    m = _m(ctx)
    lim = m["his"]["limits"]
    for f in m["his"]["functions"]:
        if not f["over"]:
            continue
        parts = [f"{NAMES[k]} {f['values'][k]} (limit {lim[k]})" for k in f["over"]]
        yield ctx.finding(
            "HIS-01", f["file"], f["line"],
            f"{f['name']}() is outside the HIS limits: " + "; ".join(parts) + ".",
            "Split the function into smaller helpers, flatten nested ifs with early checks (one exit), and group "
            "parameters into a struct passed by const pointer.",
            function=f["id"], symbol=f["name"], severity="Medium" if len(f["over"]) >= 3 else "Low")


@rule("HIS-02", "Too few comments", "Info", {"HIS": "COMF >= 0.2"})
def his_comments(ctx: Context):
    m = _m(ctx)
    lim = m["his"]["limits"].get("COMF", 0.2)
    for f in m["his"]["files"]:
        if f["low"] and f["code_lines"] >= 20:
            yield ctx.finding(
                "HIS-02", f["file"], 1,
                f"{f['file']} has {f['comment_lines']} comment lines for {f['code_lines']} code lines "
                f"(COMF {f['COMF']}, limit {lim}).",
                "Add a header comment per function that says what it does, its inputs and its error behaviour.")


@rule("DUP-01", "Duplicate code", "Low", {"ISO 26262-6": "8.4.5 (maintainability)", "MISRA C:2012": "Dir 4.x"})
def dup(ctx: Context):
    for d in _m(ctx)["duplicates"]:
        yield ctx.finding(
            "DUP-01", d["b_file"], d["b_line"],
            f"{d['lines']} lines of {d['b_name']}() are the same as in {d['a_name']}() ({d['a_file']}:{d['a_line']}). "
            f"A fix made in one copy is easily forgotten in the other.",
            f"Move the shared lines into one helper function and call it from both {d['a_name']}() and "
            f"{d['b_name']}().",
            function=d["b"], symbol=d["b_name"])


@rule("STR-07", "Unreachable code", "Medium", {"MISRA C:2012": "Rule 2.1", "ISO 26262-6": "Table 1, 1d"})
def unreachable(ctx: Context):
    for e in ctx.model.events:
        if e.kind != "unreachable":
            continue
        after = e.data.get("after", "a jump")
        yield ctx.finding(
            "STR-07", e.file, e.line,
            f"This statement can never run: it follows a {after} in the same block. Dead code in safety software "
            f"hides intent and cannot be covered by tests.",
            "Delete the statement, or move it before the jump if it is needed.", function=e.function)


@rule("STR-09", "Struct wastes memory on padding", "Low", {"ISO 26262-6": "7.4.17 (resource usage)",
                                                           "MISRA C:2012": "Dir 4.1"})
def padding(ctx: Context):
    for s in _m(ctx)["layouts"]:
        b = s.get("best")
        if not b or s["file"] not in ctx.model.files:
            continue
        saved = s["size"] - b["size"]
        inst = f" There are {s['instances']} instances, so reordering saves {s['saving']} bytes of RAM." \
            if s["instances"] > 1 else ""
        yield ctx.finding(
            "STR-09", s["file"], s["line"],
            f"{s['name'] or s['type']} is {s['size']} bytes, of which {s['padding']} are padding. In the order "
            f"{', '.join(b['order'])} it would be {b['size']} bytes ({saved} bytes less per instance).{inst}",
            "Order the fields from largest to smallest alignment. Check first that the layout is not fixed by a "
            "protocol, NvM block or shared-memory contract.",
            symbol=s["name"] or s["type"], severity="Low" if s["saving"] < 64 else "Medium")


@rule("STR-10", "Struct copied to or from a byte buffer", "Low",
      {"MISRA C:2012": "Rule 21.15 / Dir 1.1 (implementation-defined layout)", "CERT C": "EXP42-C"})
def struct_bytes(ctx: Context):
    m = ctx.model
    structs = {s.get("name") for s in m.meta.get("structs", [])} | {s.get("type") for s in m.meta.get("structs", [])}
    structs.discard(None)
    structs.discard("")
    for e in m.events:
        if e.kind != "copy" or e.data.get("func") not in ("memcpy", "memmove"):
            continue
        sides = []
        for k in ("dst", "src"):
            base = (e.data.get(k) or {}).get("base") or ""
            v = m.variables.get(base.split("#")[0])
            sides.append(v)
        types = [(v.type.replace("const ", "").split("[")[0].strip() if v else "") for v in sides]
        elems = [(e.data.get(k) or {}).get("elem") for k in ("dst", "src")]
        is_struct = [(t in structs or t.startswith("struct ")) and bool(v) and
                     (not el or el == v.size // max(v.array_len or 1, 1))
                     for t, v, el in zip(types, sides, elems)]
        is_bytes = [bool(v) and v.is_array and (v.int_bits == 8 or "uint8" in v.type or "char" in v.type)
                    for v in sides]
        if (is_struct[0] and is_bytes[1]) or (is_struct[1] and is_bytes[0]):
            sv = sides[0] if is_struct[0] else sides[1]
            yield ctx.finding(
                "STR-10", e.file, e.line,
                f"'{sv.name}' ({sv.type}) is copied byte by byte to or from a buffer. Its padding bytes and byte "
                f"order are compiler- and CPU-specific, so another ECU or a new compiler can read different values.",
                "Pack and unpack each field explicitly with shifts in a fixed byte order (as the DBC defines it), "
                "or use the generated Com signal API.",
                function=e.function, symbol=sv.name)
