"""RTOS / multicore rules: data races between tasks or cores, task stacks over their configured size."""
from __future__ import annotations

from ...model import READ, READ_WRITE, WRITE
from ..engine import Context, rule

CONC = "ISO 26262-6 Table 1 (1i) concurrency aspects"


@rule("SHR-03", "Data shared between tasks or cores without protection", "High",
      {"MISRA C:2012": "Directive 5.1 (Amd 4)", "CERT C": "CON32-C, CON43-C", "ISO 26262-6": CONC,
       "AUTOSAR OS": "SWS_Os spinlocks / resources"})
def task_race(ctx: Context):
    m = ctx.model
    tasks = [t for t in m.meta.get("os", {}).get("tasks", []) if t.get("entry")]
    if len(tasks) < 2:
        return
    reach = {t["name"]: set(t["reach"]) for t in tasks}
    regions = _lock_regions(m)
    word = m.memory.get("word_size", 4)
    for v in m.variables.values():
        if not v.is_static_storage or v.is_const:
            continue
        acc = [a for a in m.accesses_of(v.id) if a.function and a.kind in (READ, WRITE, READ_WRITE)]
        if not acc:
            continue
        users: dict[str, list] = {}
        for t in tasks:
            mine = [a for a in acc if a.function in reach[t["name"]]]
            if mine:
                users[t["name"]] = mine
        if len(users) < 2:
            continue
        writers = [n for n, a in users.items() if any(x.kind in (WRITE, READ_WRITE) for x in a)]
        if not writers:
            continue
        by_name = {t["name"]: t for t in tasks}
        cores = {by_name[n].get("core") for n in users if by_name[n].get("core") is not None}
        prios = {by_name[n].get("priority") for n in users}
        multicore = len(cores) > 1
        if not multicore and len(prios) < 2:
            continue      # same core, same priority: tasks do not preempt each other
        bad = []
        for n, al in users.items():
            for a in al:
                fn = m.functions.get(a.function)
                if fn is None:
                    continue
                protected = _inside(regions, a, multicore)
                needs = a.kind == READ_WRITE or a.kind == WRITE or v.size > word
                if needs and not protected:
                    bad.append((n, a))
        if not bad:
            continue
        n, a = bad[0]
        names = ", ".join(sorted(users))
        if multicore:
            why = (f"the tasks run on different cores ({', '.join(str(c) for c in sorted(cores))}), and "
                   f"disabling interrupts only protects the local core")
            fix = (f"Guard every access to '{v.name}' with the same spinlock (GetSpinlock/ReleaseSpinlock, "
                   f"or an IOC channel / message queue between the cores).")
            sev = "High"
        else:
            why = "a higher-priority task can preempt the update half-way"
            fix = (f"Guard the updates of '{v.name}' with an OS resource (GetResource/ReleaseResource) or a "
                   f"critical section, or give the variable a single writer.")
            sev = "Medium"
        yield ctx.finding(
            "SHR-03", a.file, a.line,
            f"'{v.name}' is used by tasks {names} and written by {', '.join(sorted(writers))} without a lock; "
            f"{why}. Task '{n}' accesses it unprotected here.",
            fix, function=a.function, symbol=v.name, severity=sev)


def _lock_regions(m) -> dict:
    """function id -> [(start offset, end offset, kind)] between a lock enter call and the next exit call."""
    by_fn: dict[str, list] = {}
    for ev in m.events:
        if ev.kind == "lock" and ev.function:
            by_fn.setdefault(ev.function, []).append(ev)
    out: dict[str, list] = {}
    for fid, evs in by_fn.items():
        evs.sort(key=lambda e: e.data.get("offset", 0))
        open_at = []
        for ev in evs:
            if ev.data["op"] == "enter":
                open_at.append((ev.data["offset"], ev.data.get("lock_kind", "lock")))
            elif open_at:
                start, kind = open_at.pop()
                out.setdefault(fid, []).append((start, ev.data["offset"], kind))
        for start, kind in open_at:
            out.setdefault(fid, []).append((start, 1 << 62, kind))
    return out


def _inside(regions: dict, a, multicore: bool) -> bool:
    for start, end, kind in regions.get(a.function, []):
        if start < a.offset < end and (kind == "lock" or not multicore):
            return True
    return False


@rule("STR-06", "Task stack larger than its configured size", "Critical",
      {"MISRA C:2012": "Directive 4.1", "ISO 26262-6": "ISO 26262-6 7.4.17 resource usage"})
def task_stack(ctx: Context):
    m = ctx.model
    os_info = m.meta.get("os", {})
    ovh = ctx.profile.isr_stack_overhead
    for t in os_info.get("tasks", []):
        size, need = t.get("stack_bytes"), t.get("worst_stack")
        if not size or need is None:
            continue
        need_total = need + ovh            # an interrupt can arrive at the deepest point (no separate ISR stack)
        if need_total <= size:
            continue
        fn = m.functions.get(t["entry"])
        yield ctx.finding(
            "STR-06", fn.file if fn else "", fn.line if fn else 0,
            f"Task '{t['name']}' is given {size} B of stack ({t['source']}), but its deepest call path needs about "
            f"{need} B plus {ovh} B for an interrupt frame = {need_total} B.",
            f"Raise the task stack to at least {((need_total + 63) // 64) * 64} B, or reduce the stack use on the "
            f"deepest path shown in the Memory page.",
            function=t["entry"], symbol=t["name"])
