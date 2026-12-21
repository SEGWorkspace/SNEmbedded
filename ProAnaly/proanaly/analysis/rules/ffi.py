"""FFI rules: freedom from interference between software parts of different ASIL (ISO 26262-6 7.4.8, Annex D)."""
from __future__ import annotations

import fnmatch

from ...asil import rank, region_of_address, region_of_input
from ..engine import Context, rule

FFI = "ISO 26262-6 7.4.8 / Annex D (freedom from interference: memory)"
FFI_EXEC = "ISO 26262-6 Annex D.2.2 (timing and execution)"


def _info(ctx: Context):
    a = ctx.model.meta.get("asil") or {}
    return a if a.get("enabled") else None


def _lvl(x: str) -> str:
    return f"ASIL {x}" if x and x != "QM" else "QM"


@rule("FFI-01", "Lower-ASIL code writes higher-ASIL data", "Critical", {"ISO 26262-6": FFI})
def low_writes_high(ctx: Context):
    a = _info(ctx)
    if not a:
        return
    m = ctx.model
    seen = set()
    for acc in m.accesses:
        if acc.kind not in ("W", "RW") or not acc.function:
            continue
        vl = a["variables"].get(acc.symbol)
        fn = m.functions.get(acc.function)
        if not vl or fn is None or not fn.asil or rank(fn.asil) >= rank(vl):
            continue
        if (acc.symbol, fn.id) in seen:
            continue
        seen.add((acc.symbol, fn.id))
        v = m.variables[acc.symbol]
        yield ctx.finding(
            "FFI-01", acc.file, acc.line,
            f"{fn.name}() is {_lvl(fn.asil)} code but writes '{v.name}', which belongs to {_lvl(vl)} software "
            f"({v.file}). A fault in the lower-integrity part can corrupt safety data and this breaks freedom "
            f"from interference.",
            f"Do not write '{v.name}' from {_lvl(fn.asil)} code. Send a request through an interface owned by the "
            f"{_lvl(vl)} part (it validates it), or place the data in a partition the MPU protects from "
            f"{_lvl(fn.asil)} tasks.",
            function=fn.id, symbol=v.name)


@rule("FFI-02", "Higher-ASIL code calls lower-ASIL code", "High", {"ISO 26262-6": FFI_EXEC})
def high_calls_low(ctx: Context):
    a = _info(ctx)
    if not a:
        return
    m = ctx.model
    allowed = a.get("allowed_calls") or []
    seen = set()
    for c in m.calls:
        caller, callee = m.functions.get(c.caller), m.functions.get(c.callee)
        if not caller or not callee or not callee.is_defined or not caller.asil or not callee.asil:
            continue
        if rank(caller.asil) <= rank(callee.asil) or any(fnmatch.fnmatchcase(callee.name, p) for p in allowed):
            continue
        if (caller.id, callee.id) in seen:
            continue
        seen.add((caller.id, callee.id))
        yield ctx.finding(
            "FFI-02", c.file, c.line,
            f"{caller.name}() ({_lvl(caller.asil)}) calls {callee.name}() ({_lvl(callee.asil)}). The "
            f"{_lvl(caller.asil)} function now depends on code developed to a lower integrity level: a hang or "
            f"fault there delays or corrupts the safety function.",
            f"Decouple the call: write the data to a buffer the {_lvl(callee.asil)} part reads in its own task, "
            f"or develop {callee.name}() to {_lvl(caller.asil)}. Add it to 'allowed_calls' in proanaly_asil.json "
            f"only if a safety analysis accepts it.",
            function=caller.id, symbol=callee.name)


@rule("FFI-03", "Address of higher-ASIL data passed to lower-ASIL code", "High", {"ISO 26262-6": FFI})
def high_addr_to_low(ctx: Context):
    a = _info(ctx)
    if not a:
        return
    m = ctx.model
    for e in m.events:
        if e.kind != "callsite":
            continue
        callee = m.functions.get(e.data.get("callee") or "")
        if not callee or not callee.is_defined or not callee.asil:
            continue
        for arg in e.data.get("args", []):
            vid = arg.get("addr_var") or (arg.get("var") if (m.variables.get(arg.get("var") or "") and
                                                             m.variables[arg["var"]].is_array) else None)
            vl = a["variables"].get(vid or "")
            if not vl or rank(vl) <= rank(callee.asil):
                continue
            v = m.variables[vid]
            yield ctx.finding(
                "FFI-03", e.file, e.line,
                f"The address of '{v.name}' ({_lvl(vl)} data) is passed to {callee.name}() ({_lvl(callee.asil)}), "
                f"which can then write it through the pointer.",
                f"Pass a copy of the value (or a pointer to const in a copy buffer) instead of the address of "
                f"'{v.name}'.",
                function=e.function, symbol=v.name)


@rule("FFI-04", "Data placed outside its ASIL memory partition", "High", {"ISO 26262-6": FFI,
                                                                          "AUTOSAR OS": "SWS_Os memory protection"})
def wrong_partition(ctx: Context):
    a = _info(ctx)
    if not a or not a.get("ld") or not a.get("partitions"):
        return
    m = ctx.model
    ld = a["ld"]
    addr = {s["id"]: s.get("address") for s in (m.memory.get("exact") or {}).get("symbols", [])
            if s.get("kind") == "variable"}
    groups: dict = {}
    for vid, lvl in a["variables"].items():
        want = a["partitions"].get(lvl)
        v = m.variables.get(vid)
        if not want or v is None or v.section not in (".data", ".bss"):
            continue
        if addr.get(vid):
            r = region_of_address(ld, addr[vid])
            got = r["name"] if r else None
            how = "at the address the ELF gives"
        else:
            got = region_of_input(ld, v.file, v.section)
            how = f"by the linker script rule for {v.section} of {v.file.rsplit('/', 1)[-1].rsplit('.', 1)[0]}.o"
        if got and got != want:
            groups.setdefault((v.file, got, want, how, lvl), []).append(v)
    for (file, got, want, how, lvl), vs in groups.items():
        vs.sort(key=lambda v: v.line)
        names = ", ".join(f"'{v.name}'" for v in vs[:6]) + (f" and {len(vs) - 6} more" if len(vs) > 6 else "")
        yield ctx.finding(
            "FFI-04", file, vs[0].line,
            f"{names} {'is' if len(vs) == 1 else 'are'} {_lvl(lvl)} data and must be in region {want}, but "
            f"{'it is' if len(vs) == 1 else 'they are'} placed in {got} {how}. The MPU then cannot protect "
            f"{'it' if len(vs) == 1 else 'them'} from lower-ASIL tasks.",
            f"Add an output section for this file's data that goes to {want} in {ld['file']}, or move the "
            f"variables with a section attribute / memory-mapping header (AUTOSAR MemMap: "
            f"<MODULE>_START_SEC_VAR_..._ASIL_{lvl}).",
            symbol=vs[0].name)
