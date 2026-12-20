"""TRC rules: requirements traceability (ISO 26262-6 7.4.2 / 8.4.2, ASPICE SWE.3 BP5)."""
from __future__ import annotations

from ...asil import norm, rank
from ..engine import Context, rule

TRC = "ISO 26262-6 7.4.2 / 9.4.2 (traceability), ASPICE SWE.3.BP5"


@rule("TRC-01", "Safety function without a linked requirement", "Low", {"ISO 26262-8": "6.4.3", "ASPICE": TRC})
def untraced(ctx: Context):
    tr = ctx.model.meta.get("trace") or {}
    if not tr.get("enabled"):
        return
    for fn in ctx.model.functions.values():
        if not fn.is_defined or fn.file not in ctx.model.files or ctx.model.files[fn.file].is_header or fn.requirements or rank(fn.asil) == 0:
            continue
        yield ctx.finding(
            "TRC-01", fn.file, fn.line,
            f"{fn.name}() is ASIL {fn.asil} code but no requirement id is linked to it, so a reviewer cannot "
            f"show why it exists or which test covers it.",
            f"Add the requirement it implements in the comment above it, for example /* @req SWR-xxx */, or remove "
            f"the function if nothing needs it.",
            function=fn.id, symbol=fn.name)


@rule("TRC-02", "Requirement without code", "Medium", {"ASPICE": TRC})
def no_code(ctx: Context):
    tr = ctx.model.meta.get("trace") or {}
    if not tr.get("file"):
        return
    for r in tr.get("requirements", []):
        if not r.get("listed") or r["files"]:
            continue
        lvl = f" (ASIL {norm(r.get('asil'))})" if rank(r.get("asil", "")) else ""
        yield ctx.finding(
            "TRC-02", tr["file"], 0,
            f"Requirement {r['id']}{lvl} '{r.get('title', '')}' is in {tr['file']} but no source file refers to "
            f"it, so it may not be implemented.",
            "Implement the requirement and tag the code with its id, or mark it as not applicable in the list.",
            symbol=r["id"], severity="Medium" if rank(r.get("asil", "")) else "Low")


@rule("TRC-03", "Requirement implemented below its ASIL", "High", {"ISO 26262-9": "5.4 (ASIL decomposition)",
                                                                    "ASPICE": TRC})
def low_asil_impl(ctx: Context):
    tr = ctx.model.meta.get("trace") or {}
    for r in tr.get("requirements", []):
        if not rank(r.get("asil", "")):
            continue
        for fid in r["functions"]:
            fn = ctx.model.functions.get(fid)
            if fn and fn.asil and rank(fn.asil) < rank(r["asil"]):
                yield ctx.finding(
                    "TRC-03", fn.file, fn.line,
                    f"{fn.name}() implements {r['id']}, an ASIL {norm(r['asil'])} requirement, but the function is "
                    f"allocated to {'QM' if fn.asil == 'QM' else 'ASIL ' + fn.asil}.",
                    "Move the function into a component developed to the requirement's ASIL, or document an ASIL "
                    "decomposition for it.",
                    function=fn.id, symbol=r["id"])
