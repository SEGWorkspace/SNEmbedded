"""Concurrency timeline: fixed-priority preemptive scheduling per core, response times and preemption hazards.

Inputs: tasks and ISRs from rtos.py (priority, core, and from proanaly_os.json period_ms / period_us,
deadline_ms / deadline_us, wcet_us, offset_us). The execution time of each one is, in order: wcet_us from the
configuration, the WCET of its entry function from the machine code (wcet.py), or the statement-count estimate
(timing.py). ISRs preempt every task on their core (core 0 when not given); among tasks and among ISRs a higher
priority number wins, as in OSEK/AUTOSAR OS and FreeRTOS.

Results:
  * response-time analysis R = C + sum over higher-priority h of ceil(R / T_h) * C_h, per core,
  * a simulated timeline over one hyperperiod (capped) with every preemption,
  * preemption hazards: a job preempted by another job that writes a variable the first one also uses.
"""
from __future__ import annotations

import math
from typing import Optional

from .model import ProjectModel

MAX_HORIZON_US = 100_000.0
MAX_SEGMENTS = 4000


def _us(d: dict, key: str) -> Optional[float]:
    if d.get(key + "_us") is not None:
        return float(d[key + "_us"])
    if d.get(key + "_ms") is not None:
        return float(d[key + "_ms"]) * 1000.0
    return None


def _exec_time(model: ProjectModel, d: dict, mhz: float) -> tuple[Optional[float], str]:
    if d.get("wcet_us") is not None:
        return float(d["wcet_us"]), "configured"
    fn = model.functions.get(d.get("entry") or "")
    if fn is not None and fn.wcet_cycles is not None and mhz:
        return fn.wcet_cycles / mhz, "machine code"
    t = {r["function"]: r for r in (model.meta.get("timing") or {}).get("functions", [])}
    r = t.get(d.get("entry") or "")
    if r is not None:
        return float(r["us"]), "estimate" + (" (lower bound)" if r.get("unknown") else "")
    return None, "unknown"


def _vars_of(model: ProjectModel, entry: Optional[str]) -> tuple[set, set]:
    """(read, written) static variables reachable from an entry function."""
    from .rtos import reach
    if not entry or entry not in model.functions:
        return set(), set()
    fns = reach(model, entry)
    rd, wr = set(), set()
    for f in fns:
        for a in model.accesses_in(f):
            v = model.variables.get(a.symbol)
            if v is None or not v.is_static_storage or v.is_const:
                continue
            if a.kind in ("R", "RW"):
                rd.add(v.id)
            if a.kind in ("W", "RW"):
                wr.add(v.id)
    return rd, wr


def compute(model: ProjectModel, profile) -> dict:
    os_info = model.meta.get("os") or {}
    mhz = float(getattr(profile, "cpu_mhz", 0) or 0)
    ents = []
    for kind, lst in (("isr", os_info.get("isrs", [])), ("task", os_info.get("tasks", []))):
        for d in lst:
            c, src = _exec_time(model, d, mhz)
            t = _us(d, "period")
            dl = _us(d, "deadline") or t
            prio = d.get("priority")
            rd, wr = _vars_of(model, d.get("entry"))
            ents.append({"name": d["name"], "kind": kind, "core": d.get("core") or 0,
                         "prio": (prio if prio is not None else 0) + (10_000 if kind == "isr" else 0),
                         "priority": prio, "C": c, "C_source": src, "T": t, "D": dl,
                         "offset": float(d.get("offset_us") or 0.0), "entry": d.get("entry"),
                         "reads": rd, "writes": wr})
    cores = sorted({e["core"] for e in ents})
    out_cores = []
    for core in cores:
        es = sorted([e for e in ents if e["core"] == core], key=lambda e: -e["prio"])
        periodic = [e for e in es if e["T"] and e["C"] is not None]
        util = sum(e["C"] / e["T"] for e in periodic)
        rows = []
        for e in es:
            r = None
            if e["C"] is not None and e["T"]:
                hp = [h for h in periodic if h is not e and h["prio"] >= e["prio"]]
                r = e["C"]
                for _ in range(1000):
                    nr = e["C"] + sum(math.ceil(r / h["T"] - 1e-9) * h["C"] for h in hp)
                    if abs(nr - r) < 1e-9:
                        break
                    r = nr
                    if r > 100 * (e["D"] or e["T"]):
                        r = math.inf
                        break
            ok = None if r is None else (r <= (e["D"] or math.inf) + 1e-9)
            rows.append({k: e[k] for k in ("name", "kind", "priority", "C", "C_source", "T", "D", "offset")}
                        | {"R": None if r is None else (r if r != math.inf else -1), "ok": ok,
                           "file": model.functions[e["entry"]].file if e["entry"] in model.functions else "",
                           "line": model.functions[e["entry"]].line if e["entry"] in model.functions else 0,
                           "entry": e["entry"]})
        out_cores.append({"core": core, "utilization": round(util, 4), "rows": rows})

    # timeline simulation ----------------------------------------------------------------------------------
    periodic = [e for e in ents if e["T"] and e["C"] is not None and e["C"] > 0]
    horizon = 0.0
    if periodic:
        try:
            ints = [max(1, int(round(e["T"]))) for e in periodic]
            hyper = float(math.lcm(*ints))
        except (ValueError, OverflowError):
            hyper = MAX_HORIZON_US
        horizon = min(hyper, MAX_HORIZON_US, 20 * max(e["T"] for e in periodic)) + max(e["offset"] for e in periodic)
        horizon = max(horizon, max(e["T"] for e in periodic))
    segments, preemptions, misses = [], [], []
    for core in cores:
        es = [e for e in periodic if e["core"] == core]
        if not es:
            continue
        releases = []
        for e in es:
            t = e["offset"]
            k = 0
            while t < horizon:
                releases.append((t, e, k))
                t += e["T"]
                k += 1
        releases.sort(key=lambda r: (r[0], -r[1]["prio"]))
        ready: list[dict] = []
        now, ri, cur = 0.0, 0, None
        while (ri < len(releases) or ready) and now < horizon and len(segments) < MAX_SEGMENTS:
            while ri < len(releases) and releases[ri][0] <= now + 1e-9:
                t, e, k = releases[ri]
                ready.append({"e": e, "k": k, "rel": t, "left": e["C"], "dl": t + (e["D"] or e["T"])})
                ri += 1
            if not ready:
                now = releases[ri][0]
                continue
            job = max(ready, key=lambda j: (j["e"]["prio"], -j["rel"]))
            nxt = releases[ri][0] if ri < len(releases) else math.inf
            run = min(job["left"], nxt - now, horizon - now)
            if cur is not None and cur is not job and cur in ready:
                preemptions.append({"time": round(now, 3), "core": core, "preempted": cur["e"]["name"],
                                    "by": job["e"]["name"], "job": cur["k"]})
            segments.append({"core": core, "name": job["e"]["name"], "kind": job["e"]["kind"], "job": job["k"],
                             "start": round(now, 3), "end": round(now + run, 3)})
            now += run
            job["left"] -= run
            cur = job
            if job["left"] <= 1e-9:
                if now > job["dl"] + 1e-9:
                    misses.append({"name": job["e"]["name"], "core": core, "job": job["k"],
                                   "finish": round(now, 3), "deadline": round(job["dl"], 3)})
                ready.remove(job)
                cur = None

    # preemption hazards: the preempting job writes data the preempted one uses
    by_name = {e["name"]: e for e in ents}
    hazards = {}
    for p in preemptions:
        a, b = by_name[p["preempted"]], by_name[p["by"]]
        shared = (a["reads"] | a["writes"]) & b["writes"]
        if not shared:
            continue
        key = (a["name"], b["name"])
        h = hazards.setdefault(key, {"preempted": a["name"], "by": b["name"], "core": p["core"], "count": 0,
                                     "first": p["time"], "vars": sorted(model.variables[v].name for v in shared),
                                     "var_ids": sorted(shared)})
        h["count"] += 1
    res = {"horizon_us": round(horizon, 3), "cpu_mhz": mhz, "cores": out_cores, "segments": segments,
           "preemptions": preemptions[:2000], "misses": misses[:500], "hazards": list(hazards.values()),
           "entities": [{"name": e["name"], "kind": e["kind"], "core": e["core"], "periodic": bool(e["T"])}
                        for e in sorted(ents, key=lambda e: (e["core"], -e["prio"]))]}
    model.meta["schedule"] = res
    return res
