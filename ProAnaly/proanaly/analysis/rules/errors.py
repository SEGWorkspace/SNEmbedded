"""ERR rules: error statuses that are ignored, lost or never reported (AUTOSAR Std_ReturnType conventions)."""
from __future__ import annotations

import fnmatch

from ...frontend.clang_frontend import _is_error_type
from ..engine import Context, rule

REPORTERS = ["Det_ReportError", "Det_ReportRuntimeError", "Det_ReportTransientFault", "Dem_SetEventStatus",
             "Dem_ReportErrorStatus", "Dem_SetEventStatusWithMonitorData", "*_ReportError*", "*ErrorHook*",
             "*_SetErrorStatus*", "*Error_Report*"]
NO_CHECK = ["Det_*", "Dem_*", "SchM_*", "*_ReportError*"]
REF = {"ISO 26262-6": "7.4.12 / Table 4 (error detection and handling)", "MISRA C:2012": "Dir 4.7, Rule 17.7",
       "AUTOSAR": "SWS_Std_00006 (Std_ReturnType), SWS_Det"}


def _match(name: str, pats) -> bool:
    return any(fnmatch.fnmatchcase(name, p) for p in pats)


@rule("ERR-01", "Error status thrown away", "Medium", REF)
def ignored(ctx: Context):
    for e in ctx.model.events:
        if e.kind not in ("void_discard", "discarded_return"):
            continue
        name, typ = e.data.get("name", ""), e.data.get("type", "")
        if not _is_error_type(typ) or _match(name, NO_CHECK):
            continue
        how = "cast to (void)" if e.kind == "void_discard" else "not used"
        yield ctx.finding(
            "ERR-01", e.file, e.line,
            f"The {typ} returned by {name}() is {how}. If the call fails (E_NOT_OK), the code goes on as if it "
            f"had worked.",
            f"Check the result: if ({name}(...) != E_OK) {{ /* fall back to a safe value and report */ }}.",
            function=e.function, symbol=name, severity="Low" if e.kind == "void_discard" else "Medium")


@rule("ERR-02", "Error status stored but never checked", "Medium", REF)
def stored_unchecked(ctx: Context):
    m = ctx.model
    for e in m.events:
        if e.kind != "flow" or not e.data.get("call") or not _is_error_type(e.data.get("call_type", "")):
            continue
        v = m.variables.get(e.data.get("lhs") or "")
        if v is None or v.is_static_storage or not e.function:
            continue
        used = any(a.symbol == v.id and a.kind in ("R", "RW", "&") and
                   (a.line > e.line or (a.line == e.line and a.offset > e.data.get("offset", 0)))
                   for a in m.accesses_in(e.function))
        if used:
            continue
        yield ctx.finding(
            "ERR-02", e.file, e.line,
            f"'{v.name}' receives the {e.data['call_type']} of {e.data['call']}() but is never tested afterwards, "
            f"so an error is silently lost.",
            f"Test it: if ({v.name} != E_OK) {{ ... }}, or remove the variable if the result really does not "
            f"matter (and say why).",
            function=e.function, symbol=v.name)


@rule("ERR-03", "Error returned but not reported", "Low", {**REF, "AUTOSAR": "SWS_Det_00009 / SWS_Dem"})
def unreported(ctx: Context):
    m = ctx.model
    fns_with_err: dict[str, object] = {}
    for e in m.events:
        if e.kind == "return_error" and e.function and e.function not in fns_with_err:
            fns_with_err[e.function] = e
    for fid, e in fns_with_err.items():
        fn = m.functions.get(fid)
        if fn is None:
            continue
        names = {m.fname(c) for c in m.callees(fid)}
        if any(_match(n, REPORTERS) for n in names):
            continue
        yield ctx.finding(
            "ERR-03", e.file, e.line,
            f"{fn.name}() returns E_NOT_OK here but does not report the error to DET or DEM, so the fault is "
            f"invisible in development and in the fault memory.",
            "Report it before returning: (void)Det_ReportError(MODULE_ID, INSTANCE_ID, API_ID, ERROR_CODE) for "
            "development errors, or Dem_SetEventStatus(EVENT_ID, DEM_EVENT_STATUS_FAILED) for runtime faults.",
            function=fid, symbol=fn.name)
