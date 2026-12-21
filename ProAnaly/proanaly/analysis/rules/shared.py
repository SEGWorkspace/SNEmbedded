"""SHR rules: data shared with interrupts, variables written from several modules."""
from __future__ import annotations

from ...model import READ, READ_WRITE, WRITE
from ..engine import Context, rule

CONC = "ISO 26262-6 Table 1 (1i) concurrency aspects, Table 6 (1e) avoid global variables"


@rule("SHR-01", "Data shared by ISR and task without protection", "Critical",
      {"MISRA C:2012": "Directive 5.1 (Amd 4)", "CERT C": "CON43-C, DCL22-C", "ISO 26262-6": CONC})
def isr_shared(ctx: Context):
    m = ctx.model
    isr = ctx.isr_context()
    if not isr:
        return
    for v in m.variables.values():
        if not v.is_static_storage or v.is_const:
            continue
        acc = [a for a in m.accesses_of(v.id) if a.function]
        in_isr = [a for a in acc if a.function in isr]
        in_task = [a for a in acc if a.function not in isr]
        if not in_isr or not in_task:
            continue
        isr_writes = any(a.kind in (WRITE, READ_WRITE) for a in in_isr)
        task_writes = [a for a in in_task if a.kind in (WRITE, READ_WRITE)]
        if not isr_writes and not task_writes:
            continue
        problems = []
        if not v.is_volatile:
            problems.append("it is not volatile, so the compiler may keep a stale copy in a register")
        unprotected = []
        for a in in_task:
            fn = m.functions.get(a.function)
            if fn and not fn.has_critical_section and (a.kind == READ_WRITE or (a.kind == WRITE and isr_writes)
                                                        or (a.kind == READ and v.size > m.memory.get("word_size", 4))):
                unprotected.append(a)
        if unprotected:
            problems.append("task code updates or reads it without disabling interrupts, so an interrupt in the "
                            "middle loses or tears the update")
        if not problems:
            continue
        isr_fns = sorted({m.fname(a.function) for a in in_isr})
        task_fns = sorted({m.fname(a.function) for a in in_task})
        first = (unprotected or in_task)[0]
        sev = "Critical" if unprotected else "High"
        yield ctx.finding(
            "SHR-01", first.file, first.line,
            f"'{v.name}' is used by interrupt code ({', '.join(isr_fns)}) and task code ({', '.join(task_fns)}): "
            + "; ".join(problems) + ".",
            f"Declare '{v.name}' volatile and wrap task-side read-modify-write in a critical section "
            f"(e.g. SuspendAllInterrupts/ResumeAllInterrupts or SchM_Enter/Exit), or use a single-writer "
            f"double buffer.",
            function=first.function, symbol=v.name, severity=sev)


@rule("SHR-02", "Variable written from several modules", "Medium",
      {"MISRA C:2012": "Rule 8.9 (scope)", "CERT C": "DCL19-C", "ISO 26262-6": CONC})
def multi_writer(ctx: Context):
    m = ctx.model
    for v in m.variables.values():
        if not v.is_static_storage:
            continue
        writers = {}
        for a in m.accesses_of(v.id):
            if a.kind in (WRITE, READ_WRITE) and a.function:
                fn = m.functions.get(a.function)
                if fn:
                    writers.setdefault(fn.file, set()).add(fn.name)
        if len(writers) < 2:
            continue
        desc = "; ".join(f"{f}: {', '.join(sorted(n))}" for f, n in sorted(writers.items()))
        yield ctx.finding(
            "SHR-02", v.file, v.line,
            f"'{v.name}' is written from {len(writers)} files ({desc}). With several owners it is hard to know "
            f"which value is current and who is responsible for its range.",
            f"Give '{v.name}' one owner module and let the others change it through a setter function.",
            symbol=v.name)
