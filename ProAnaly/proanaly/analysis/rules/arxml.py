"""ARX rules: C code against the AUTOSAR ARXML description of its software components."""
from __future__ import annotations

from ...arxml import match_port
from ..engine import Context, rule

AR = "AUTOSAR RTE SWS (SWS_Rte_01071 data types)"
_DIR = {"Write": "write", "IWrite": "write", "Send": "write", "Read": "read", "IRead": "read",
        "Receive": "read"}


def _rte(ctx: Context):
    info = ctx.model.meta.get("arxml")
    if not info:
        return
    for ev in ctx.model.events:
        if ev.kind == "rte" and ev.data.get("api") in _DIR:
            s, p, e = match_port(info, ev.data["port_elem"])
            yield ev, s, p, e


@rule("ARX-01", "RTE data size differs from ARXML data type", "High",
      {"AUTOSAR": AR, "ISO 26262-6": "ISO 26262-6 7.4.3 interface consistency"})
def size_mismatch(ctx: Context):
    for ev, s, p, e in _rte(ctx) or ():
        if e is None or not e.get("size") or not ev.data.get("size"):
            continue
        if e["size"] != ev.data["size"]:
            yield ctx.finding(
                "ARX-01", ev.file, ev.line,
                f"{ev.data['name']}() passes '{ev.data['type']}' ({ev.data['size']} B), but ARXML element "
                f"'{e['name']}' of port '{p['name']}' ({s['name']}) is '{e['type']}' ({e['size']} B). The RTE copies "
                f"{e['size']} B, so data is cut off or neighbouring memory is read or overwritten.",
                f"Use the RTE type '{e['type']}' for the variable, or correct the data element type in "
                f"{s['file']}.",
                function=ev.function, symbol=ev.data["name"])


@rule("ARX-02", "RTE access does not match the ARXML port", "High",
      {"AUTOSAR": "AUTOSAR RTE SWS port semantics"})
def port_mismatch(ctx: Context):
    for ev, s, p, e in _rte(ctx) or ():
        d = _DIR[ev.data["api"]]
        if p is None:
            yield ctx.finding(
                "ARX-02", ev.file, ev.line,
                f"{ev.data['name']}() refers to a port that no ARXML component declares, so the RTE generator "
                f"will not provide it (link error or a stale stub).",
                "Add the port to the component description or remove the call.",
                function=ev.function, symbol=ev.data["name"], severity="Medium")
        elif e is None:
            yield ctx.finding(
                "ARX-02", ev.file, ev.line,
                f"Port '{p['name']}' ({p['interface']}) has no data element matching {ev.data['name']}().",
                f"Use one of: {', '.join(x['name'] for x in p['elements']) or 'none'}.",
                function=ev.function, symbol=ev.data["name"], severity="Medium")
        elif (d == "write" and p["dir"] == "R") or (d == "read" and p["dir"] == "P"):
            kind = "a required (R) port" if p["dir"] == "R" else "a provided (P) port"
            yield ctx.finding(
                "ARX-02", ev.file, ev.line,
                f"{ev.data['name']}() {d}s through {kind} '{p['name']}' of {s['name']}.",
                f"{'Write through a P-port' if d == 'write' else 'Read through an R-port'}, or change the port "
                f"direction in {s['file']}.",
                function=ev.function, symbol=ev.data["name"])


@rule("ARX-03", "Runnable has no C implementation", "High", {"AUTOSAR": "AUTOSAR RTE SWS runnable entities"})
def runnable_missing(ctx: Context):
    info = ctx.model.meta.get("arxml") or {}
    for s in info.get("swcs", []):
        for rn in s["runnables"]:
            if rn.get("function") is None:
                yield ctx.finding(
                    "ARX-03", s["file"], rn.get("line", 0),
                    f"Runnable '{rn['name']}' of {s['name']} has symbol '{rn['symbol']}', but no C function with "
                    f"that name is defined. The OS will call a missing function (link error or wrong entry).",
                    f"Implement 'FUNC(void, RTE_CODE) {rn['symbol']}(void)' or fix the SYMBOL in the ARXML.",
                    symbol=rn["symbol"])
