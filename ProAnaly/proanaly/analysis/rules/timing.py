"""TIM rules: timing hints from the statement-count cost model (see proanaly/timing.py)."""
from __future__ import annotations

import fnmatch

from ..engine import Context, rule

TIM = "ISO 26262-6 7.4.17 timing / resource usage"
SLOW = ["printf", "sprintf", "snprintf", "puts", "malloc", "calloc", "realloc", "free", "*Delay*", "*delay*",
        "*_Wait*", "*Sleep*", "*sleep*", "osDelay", "vTaskDelay", "Fls_Write", "Fls_Erase", "Fee_Write",
        "NvM_WriteBlock"]


def _us(ctx: Context, cost: float) -> float:
    t = ctx.model.meta.get("timing") or {}
    return cost * t.get("us_per_statement", 0.0)


@rule("TIM-01", "Estimated run time over budget", "High", {"ISO 26262-6": TIM, "MISRA C:2012": "Directive 4.1"})
def over_budget(ctx: Context):
    m, p = ctx.model, ctx.profile
    if not m.meta.get("timing") or not p.cpu_mhz:
        return
    items = []
    if p.isr_budget_us:
        items += [(f, p.isr_budget_us, "interrupt") for f in m.functions.values() if f.is_defined and f.is_isr]
    if p.task_budget_us:
        for t in m.meta.get("os", {}).get("tasks", []):
            f = m.functions.get(t.get("entry") or "")
            if f:
                items.append((f, p.task_budget_us, f"task '{t['name']}'"))
    for fn, budget, what in items:
        if fn.wcet_cycles is not None and p.cpu_mhz:
            us = fn.wcet_cycles / p.cpu_mhz
            if us > budget:
                yield ctx.finding(
                    "TIM-01", fn.file, fn.line,
                    f"{fn.name}() ({what}) needs up to {fn.wcet_cycles} cycles = {us:.1f} µs at {p.cpu_mhz:g} MHz "
                    f"(worst case from the machine code), over the {budget:g} µs budget.",
                    "Move the long loops out of interrupt context (set a flag and do the work in a task), or split "
                    "the work over several activations.",
                    function=fn.id, symbol=fn.name)
            continue
        if fn.cost is None:
            continue
        us = _us(ctx, fn.cost)
        if us <= budget:
            continue
        lb = " at least" if fn.cost_unknown else ""
        yield ctx.finding(
            "TIM-01", fn.file, fn.line,
            f"{fn.name}() ({what}) runs{lb} about {fn.cost:.0f} statements = {us:.1f} µs at {p.cpu_mhz:g} MHz "
            f"({p.cycles_per_statement:g} cycles/statement), over the {budget:g} µs budget.",
            "Move the long loops out of interrupt context (set a flag and do the work in a task), or split the "
            "work over several activations. Confirm with a measurement on target.",
            function=fn.id, symbol=fn.name, confidence="Medium" if not fn.cost_unknown else "Low")


@rule("TIM-02", "Loop without a known bound in interrupt context", "High", {"ISO 26262-6": TIM,
                                                                             "MISRA C:2012": "Rule 14.2"})
def isr_unbounded(ctx: Context):
    from ...timing import loop_iterations
    isr = ctx.isr_context()
    for lp in ctx.model.loops.values():
        if lp.function not in isr or loop_iterations(lp) is not None:
            continue
        fn = ctx.fn(lp.function)
        what = "an endless loop" if lp.infinite_literal else f"a loop ('{lp.cond_text[:60]}') whose count is unknown"
        yield ctx.finding(
            "TIM-02", lp.file, lp.line,
            f"{fn.name if fn else '?'}() runs in interrupt context and contains {what}, so its run time has no "
            f"upper bound and can block other interrupts and tasks.",
            "Give the loop a fixed maximum count (a timeout counter) or move it to a task.",
            function=lp.function, symbol=lp.counter_name or (fn.name if fn else ""))


@rule("TIM-03", "Slow or blocking call in interrupt context", "Medium", {"ISO 26262-6": TIM})
def isr_slow_call(ctx: Context):
    m = ctx.model
    isr = ctx.isr_context()
    seen = set()
    for c in m.calls:
        if c.caller not in isr:
            continue
        callee = m.functions.get(c.callee)
        name = callee.name if callee else c.callee
        if not any(fnmatch.fnmatchcase(name, p) for p in SLOW):
            continue
        if (c.caller, name) in seen:
            continue
        seen.add((c.caller, name))
        yield ctx.finding(
            "TIM-03", c.file, c.line,
            f"{name}() is called from interrupt context ({m.fname(c.caller)}). It can block or take a long, "
            f"variable time.",
            f"Do not call {name}() from an ISR: record the event and let a task do the slow work.",
            function=c.caller, symbol=name)
