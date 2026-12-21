"""Scheduling rules from the concurrency timeline (proanaly/schedule.py)."""
from __future__ import annotations

from ..engine import Context, rule

REF = {"ISO 26262-6": "7.4.17 / Annex D.2.2 (timing and execution)", "AUTOSAR OS": "SWS_Os timing protection"}


def _s(ctx: Context):
    s = ctx.model.meta.get("_schedule")
    if s is None:
        from ...schedule import compute
        s = compute(ctx.model, ctx.profile)
        ctx.model.meta["_schedule"] = s
    return s


@rule("TIM-04", "Deadline can be missed", "High", REF)
def deadline(ctx: Context):
    for c in _s(ctx)["cores"]:
        for r in c["rows"]:
            if r["ok"] is not False:
                continue
            rt = "unbounded (the core is overloaded)" if r["R"] == -1 else f"{r['R']:.1f} µs"
            yield ctx.finding(
                "TIM-04", r["file"], r["line"],
                f"{r['kind'].upper()} '{r['name']}' on core {c['core']} has a worst-case response time of {rt}, longer "
                f"than its deadline of {r['D']:.1f} µs: its own run time ({r['C']:.1f} µs, {r['C_source']}) plus "
                f"preemption by higher-priority tasks and interrupts on the same core.",
                "Shorten the higher-priority work (move ISR work to a task), raise this task's priority, give it a "
                "longer period or deadline, or move it to a less loaded core.",
                function=r["entry"] or "", symbol=r["name"])


@rule("TIM-05", "Core overloaded", "Critical", REF)
def overload(ctx: Context):
    for c in _s(ctx)["cores"]:
        if c["utilization"] <= 1.0:
            continue
        top = max((r for r in c["rows"] if r["C"] and r["T"]), key=lambda r: r["C"] / r["T"], default=None)
        yield ctx.finding(
            "TIM-05", top["file"] if top else "", top["line"] if top else 0,
            f"Core {c['core']} is {c['utilization'] * 100:.0f}% loaded by periodic tasks and interrupts, so some "
            f"work can never finish."
            + (f" The largest share is '{top['name']}' ({top['C'] / top['T'] * 100:.0f}%)." if top else ""),
            "Reduce run times or rates, or move tasks to another core.", symbol=f"core {c['core']}")


@rule("SHR-04", "Preemption can corrupt shared data", "High",
      {"ISO 26262-6": "7.4.9 (interference)", "MISRA C:2012": "Dir 4.13", "CERT C": "CON43-C"})
def hazards(ctx: Context):
    m = ctx.model
    for h in _s(ctx)["hazards"]:
        fn = None
        for c in _s(ctx)["cores"]:
            for r in c["rows"]:
                if r["name"] == h["preempted"]:
                    fn = r
        yield ctx.finding(
            "SHR-04", fn["file"] if fn else "", fn["line"] if fn else 0,
            f"In the simulated schedule '{h['by']}' preempts '{h['preempted']}' {h['count']} time(s) (first at "
            f"{h['first']:.0f} µs) and writes {', '.join(h['vars'][:5])}, which '{h['preempted']}' also uses. If the "
            f"preemption hits between a read and a write, an update is lost or a half-written value is used.",
            f"Protect {', '.join(h['vars'][:3])} with a critical section / resource in '{h['preempted']}', or hand the "
            f"data over through a double buffer or queue.",
            function=fn["entry"] if fn and fn["entry"] else "", symbol=h["vars"][0] if h["vars"] else "",
            confidence="Medium")
