"""RNG rules: results of the value range analysis (proanaly/ranges.py)."""
from __future__ import annotations

from ..engine import Context, rule


def _r(ctx: Context):
    from ...ranges import ensure
    return ensure(ctx.model)


@rule("RNG-01", "Value range analysis proves an out-of-bounds index", "Critical",
      {"MISRA C:2012": "Rule 18.1", "CERT C": "ARR30-C", "ISO 26262-6": "Table 7, 1f (abstract interpretation)"})
def proven_oob(ctx: Context):
    data = _r(ctx)
    info = data["info"]
    m = ctx.model
    for x in data["verdicts"]:
        if x["verdict"] != "unsafe":
            continue
        lo, hi = x["range"]
        why = []
        for vid in x["vars"]:
            r = info["ranges"].get(vid)
            if r is None or r.weak:
                continue
            src = [s for _, s in info["sources"].get(vid, [])]
            why.append(f"'{m.variables[vid].name}' takes {r} ({'; '.join(src[:3])})")
        bad = f"{hi}" if hi >= x["length"] else f"{lo}"
        yield ctx.finding(
            "RNG-01", x["file"], x["line"],
            f"Index '{x['index']}' of '{x['array']}' ({x['length']} elements) can take the values {lo}..{hi}, so "
            f"{bad} is reachable and the access goes outside the array. "
            + ("Because " + "; ".join(why) + "." if why else ""),
            f"Reject values outside 0..{x['length'] - 1} before the access, or fix the caller / assignment that "
            f"produces {bad}.",
            function=x["function"] or "", symbol=x["array"] or "",
            severity="Critical" if x["write"] else "High")
