"""CAN and SVD rules: code checked against the CAN database (.dbc) and the chip's register file (.svd)."""
from __future__ import annotations

import re

from ...busdb import container_bits, find_register
from ..engine import Context, rule

COM_RX = ("Com_ReceiveSignal", "Com_ReceiveShadowSignal")
COM_TX = ("Com_SendSignal", "Com_UpdateShadowSignal", "Com_InvalidateSignal")


def _signal_ids(ctx: Context) -> dict[int, str]:
    """Signal handle -> signal name, from ComConf_ComSignal_<Name> style macros."""
    out = {}
    for mac in ctx.model.macros.values():
        m = re.match(r"(?:ComConf_ComSignal_|ComConf_ComSignalGroup_|COM_SIG_|ComSignal_)(\w+)$", mac.name)
        if not m:
            continue
        v = re.match(r"\s*\(?\s*(0x[0-9a-fA-F]+|\d+)", mac.value or "")
        if v:
            out[int(v.group(1), 0)] = m.group(1)
    return out


def _signal(ctx: Context, sigs: dict, ids: dict, arg: dict):
    text = arg.get("text") or ""
    for name, s in sigs.items():
        if re.search(rf"\b(?:\w*_)?{re.escape(name)}\b", text):
            return s
    if arg.get("const") is not None and arg["const"] in ids:
        return sigs.get(ids[arg["const"]])
    return None


def _com_calls(ctx: Context):
    bus = ctx.model.meta.get("bus") or {}
    dbc = bus.get("dbc")
    if not dbc:
        return
    sigs = dbc["signals"]
    ids = _signal_ids(ctx)
    for e in ctx.model.events:
        if e.kind != "callsite" or e.data.get("name") not in COM_RX + COM_TX:
            continue
        args = e.data.get("args") or []
        if len(args) < 2:
            continue
        s = _signal(ctx, sigs, ids, args[0])
        if s is None:
            continue
        yield e, s, args[1]


@rule("CAN-01", "Variable too small for the CAN signal", "High",
      {"ISO 26262-6": "7.4.14 (interface consistency)", "AUTOSAR": "SWS_Com_00198 (signal data type)",
       "CERT C": "ARR38-C"})
def can_size(ctx: Context):
    for e, s, a in _com_calls(ctx):
        bits = a.get("addr_bits")
        need = container_bits(s["length"])
        if not bits or bits >= need:
            continue
        rx = e.data["name"] in COM_RX
        v = ctx.model.variables.get(a.get("addr_var") or "")
        vn = v.name if v else a.get("text", "?")
        yield ctx.finding(
            "CAN-01", e.file, e.line,
            f"Signal {s['name']} ({s['message']}, {s['length']} bit, uint{need} in Com) is "
            f"{'received into' if rx else 'sent from'} '{vn}', which has only {bits} bits. "
            + (f"Com writes {need // 8} bytes, so it overwrites the memory after '{vn}'." if rx else
               f"Com reads {need // 8} bytes, so it sends whatever lies after '{vn}' in memory."),
            f"Declare '{vn}' as uint{need} (or the type generated for the signal in Com_Cfg.h).",
            function=e.function, symbol=vn, severity="Critical" if rx else "High")


@rule("CAN-02", "Signal sign or range does not match the variable", "Medium",
      {"ISO 26262-6": "7.4.14 (interface consistency)", "MISRA C:2012": "Rule 10.3"})
def can_sign(ctx: Context):
    for e, s, a in _com_calls(ctx):
        bits = a.get("addr_bits")
        if not bits or a.get("addr_signed") is None or bool(a["addr_signed"]) == s["signed"]:
            continue
        v = ctx.model.variables.get(a.get("addr_var") or "")
        vn = v.name if v else a.get("text", "?")
        yield ctx.finding(
            "CAN-02", e.file, e.line,
            f"Signal {s['name']} is {'signed' if s['signed'] else 'unsigned'} in the DBC "
            f"(range {s.get('min')}..{s.get('max')} {s.get('unit') or ''}) but '{vn}' is "
            f"{'signed' if a['addr_signed'] else 'unsigned'}. Negative values turn into large positive ones "
            f"(or the reverse).",
            f"Use a {'sint' if s['signed'] else 'uint'}{container_bits(s['length'])} variable for {s['name']}.",
            function=e.function, symbol=vn)


def _regs(ctx: Context):
    svd = (ctx.model.meta.get("bus") or {}).get("svd")
    if not svd:
        return
    for e in ctx.model.events:
        if e.kind != "reg_access" or e.data.get("address") is None:
            continue
        p, r = find_register(svd, int(e.data["address"]))
        if p is not None:
            yield e, p, r


def _rname(p, r):
    return f"{p['name']}->{r['name']}" if r else p["name"]


@rule("SVD-01", "Write to a read-only register", "High", {"CMSIS-SVD": "access=read-only",
                                                          "ISO 26262-6": "7.4.14 (hardware interface)"})
def svd_ro(ctx: Context):
    for e, p, r in _regs(ctx):
        if r and e.data.get("write") and r["access"] == "read-only":
            yield ctx.finding(
                "SVD-01", e.file, e.line,
                f"{_rname(p, r)} (0x{e.data['address']:08X}) is read-only in the SVD, but this code writes it. The "
                f"write has no effect, so the intended output never happens.",
                f"Write the matching output or set/reset register instead (for GPIO: ODR or BSRR), and check the "
                f"reference manual.",
                function=e.function, symbol=_rname(p, r))


@rule("SVD-02", "Read of a write-only register", "Medium", {"CMSIS-SVD": "access=write-only"})
def svd_wo(ctx: Context):
    for e, p, r in _regs(ctx):
        if r and e.data.get("read") and r["access"] == "write-only":
            yield ctx.finding(
                "SVD-02", e.file, e.line,
                f"{_rname(p, r)} is write-only. Reading it returns 0 or undefined data, and a read-modify-write "
                f"(|=, &=) silently clears other bits.",
                "Keep a shadow copy of the value in RAM, change the copy and write it in one go.",
                function=e.function, symbol=_rname(p, r))


@rule("SVD-03", "Access to an address with no register", "High", {"CMSIS-SVD": "register map",
                                                                   "CERT C": "EXP36-C / INT36-C"})
def svd_hole(ctx: Context):
    for e, p, r in _regs(ctx):
        if r is None:
            yield ctx.finding(
                "SVD-03", e.file, e.line,
                f"Address 0x{e.data['address']:08X} is inside peripheral {p['name']} (base 0x{p['base']:08X}) but no "
                f"register is defined there (offset 0x{e.data['address'] - p['base']:X}). This is a typo or a "
                f"reserved location and can raise a bus fault.",
                f"Use the register name from the device header ({p['name']}->...), not a hand-written address.",
                function=e.function, symbol=p["name"])


@rule("SVD-04", "Register access without volatile", "High", {"MISRA C:2012": "Rule 2.2 (side effects)",
                                                              "CERT C": "DCL22-C"})
def svd_volatile(ctx: Context):
    for e, p, r in _regs(ctx):
        if not e.data.get("volatile"):
            yield ctx.finding(
                "SVD-04", e.file, e.line,
                f"{_rname(p, r)} is accessed through a pointer that is not volatile, so the compiler may remove, merge "
                f"or reorder the access.",
                "Declare the register pointer or struct members volatile (as the CMSIS device header does).",
                function=e.function, symbol=_rname(p, r))


@rule("SVD-05", "Register access width differs from the register size", "Low", {"CMSIS-SVD": "size"})
def svd_width(ctx: Context):
    for e, p, r in _regs(ctx):
        if r and e.data.get("size") and e.data["size"] * 8 != r["size"]:
            yield ctx.finding(
                "SVD-05", e.file, e.line,
                f"{_rname(p, r)} is {r['size']} bits wide but is accessed with {e.data['size'] * 8} bits. Some "
                f"peripherals ignore or fault on narrow accesses.",
                f"Access it as uint{r['size']}.", function=e.function, symbol=_rname(p, r))
