"""Timing hints: a statement-count cost model. It ranks code by run time and flags obvious budget breaks.

This is an estimate, not a WCET analysis: it multiplies statements by loop iterations and adds callees.
Loops whose iteration count cannot be worked out make the estimate a lower bound ("unknown")."""
from __future__ import annotations

import sys

from .model import ProjectModel


def loop_iterations(lp) -> int | None:
    rng = lp.counter_range()
    if rng is None:
        return None
    step = abs(lp.step or 1)
    return (rng[1] - rng[0]) // step + 1


def compute_timing(model: ProjectModel, profile) -> dict:
    loops_by_fn: dict[str, list] = {}
    for lp in model.loops.values():
        loops_by_fn.setdefault(lp.function, []).append(lp)
    calls_by_fn: dict[str, list] = {}
    for c in model.calls:
        calls_by_fn.setdefault(c.caller, []).append(c)
    memo: dict[str, tuple[float, bool]] = {}
    active: set[str] = set()

    def fcost(fid: str) -> tuple[float, bool]:
        if fid in memo:
            return memo[fid]
        fn = model.functions.get(fid)
        if fn is None or not fn.is_defined:
            return 1.0, False          # library call: count as one statement
        if fid in active:
            return 0.0, True           # recursion: unbounded
        active.add(fid)
        lps = loops_by_fn.get(fid, [])
        unknown = False
        # innermost loop that contains each call
        inner: dict[str | None, list] = {}
        for c in calls_by_fn.get(fid, []):
            best = None
            for lp in lps:
                if lp.file == c.file and lp.line <= c.line <= (lp.end_line or lp.line):
                    if best is None or lp.line >= best.line:
                        best = lp
            inner.setdefault(best.id if best else None, []).append(c)
        children: dict[str | None, list] = {}
        for lp in lps:
            children.setdefault(lp.parent, []).append(lp)

        def calls_cost(key) -> float:
            nonlocal unknown
            tot = 0.0
            for c in inner.get(key, []):
                cc, u = fcost(c.callee)
                unknown |= u
                tot += cc
            return tot

        def lcost(lp) -> float:
            nonlocal unknown
            body = lp.body_statements + calls_cost(lp.id) + sum(lcost(ch) for ch in children.get(lp.id, []))
            if lp.infinite_literal and not lp.has_exit:
                return body             # cyclic task loop: one pass per activation
            n = loop_iterations(lp)
            if n is None:
                unknown = True
                n = 1
            return n * body

        total = fn.flat_statements + calls_cost(None) + sum(lcost(lp) for lp in children.get(None, []))
        active.discard(fid)
        fn.cost, fn.cost_unknown = float(total), unknown
        memo[fid] = (float(total), unknown)
        return memo[fid]

    old = sys.getrecursionlimit()
    sys.setrecursionlimit(max(old, 10000))
    try:
        for fid, fn in model.functions.items():
            if fn.is_defined:
                fcost(fid)
    finally:
        sys.setrecursionlimit(old)
    us_per_stmt = profile.cycles_per_statement / profile.cpu_mhz if profile.cpu_mhz else 0.0
    rows = []
    for fn in model.functions.values():
        if fn.is_defined and fn.cost is not None:
            rows.append({"function": fn.id, "cost": fn.cost, "us": round(fn.cost * us_per_stmt, 2),
                         "unknown": fn.cost_unknown, "isr": fn.is_isr})
    rows.sort(key=lambda r: -r["cost"])
    model.meta["timing"] = {"cpu_mhz": profile.cpu_mhz, "cycles_per_statement": profile.cycles_per_statement,
                            "us_per_statement": us_per_stmt, "isr_budget_us": profile.isr_budget_us,
                            "task_budget_us": profile.task_budget_us, "functions": rows}
    return model.meta["timing"]
