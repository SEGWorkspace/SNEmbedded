"""MISRA C:2012 compliance summary built from the findings and the reviewer's suppressions (deviations).

ProAnaly checks a subset of the guidelines. The summary lists only guidelines that ProAnaly checks, so it
supports a compliance argument but does not replace a certified checker."""
from __future__ import annotations

import re

# guideline -> category (MISRA C:2012 with Amendments 1-4)
CATEGORY = {
    "Dir 4.1": "Required", "Dir 4.7": "Required", "Dir 4.9": "Advisory", "Dir 4.11": "Required",
    "Dir 4.12": "Required", "Dir 5.1": "Required",
    "2.2": "Required", "2.7": "Advisory", "8.7": "Advisory", "8.9": "Advisory", "8.13": "Advisory",
    "9.1": "Mandatory", "10.3": "Required", "10.4": "Required", "11.3": "Required", "11.4": "Advisory",
    "11.5": "Advisory", "11.8": "Required", "12.2": "Required", "13.5": "Required", "14.1": "Required",
    "14.2": "Required", "14.3": "Required", "14.4": "Required", "15.1": "Advisory", "15.5": "Advisory",
    "15.6": "Required", "15.7": "Required", "16.3": "Required", "16.4": "Required", "17.1": "Required",
    "17.2": "Required", "17.7": "Required", "18.1": "Required", "18.4": "Advisory", "18.6": "Required",
    "19.1": "Mandatory", "19.2": "Advisory", "21.3": "Required", "21.6": "Required", "21.17": "Mandatory",
    "21.18": "Mandatory", "22.2": "Mandatory",
}
_REF = re.compile(r"(Directive|Rule)\s+(\d+\.\d+)")


def guidelines_of(refs: dict) -> list[str]:
    text = refs.get("MISRA C:2012", "")
    out = []
    for kind, num in _REF.findall(text):
        g = f"Dir {num}" if kind == "Directive" else num
        if g in CATEGORY and g not in out:
            out.append(g)
    return out


def _sort_key(g: str):
    d = g.startswith("Dir ")
    a, b = g.replace("Dir ", "").split(".")
    return (0 if d else 1, int(a), int(b))


def build(model) -> dict:
    from .analysis.engine import RULES
    rows: dict[str, dict] = {}
    for r in RULES.values():
        for g in guidelines_of(r.refs):
            row = rows.setdefault(g, {"guideline": ("Directive " + g[4:]) if g.startswith("Dir ") else "Rule " + g,
                                      "category": CATEGORY[g], "checked_by": [], "violations": 0,
                                      "deviations": 0, "deviation_reasons": []})
            if r.id not in row["checked_by"]:
                row["checked_by"].append(r.id)
    for f in model.findings:
        for g in guidelines_of(f.refs):
            row = rows.get(g)
            if row is None:
                continue
            if f.suppressed:
                row["deviations"] += 1
                if f.suppress_reason and f.suppress_reason not in row["deviation_reasons"]:
                    row["deviation_reasons"].append(f.suppress_reason)
            else:
                row["violations"] += 1
    for g, row in rows.items():
        if row["category"] == "Mandatory" and row["deviations"]:
            row["status"] = "Violated"
            row["note"] = "Mandatory guidelines cannot be deviated."
            row["violations"] += row["deviations"]
        elif row["violations"]:
            row["status"] = "Violated"
        elif row["deviations"]:
            row["status"] = "Deviated"
        else:
            row["status"] = "Compliant"
    ordered = [rows[g] for g in sorted(rows, key=_sort_key)]
    counts = {c: {"total": 0, "compliant": 0, "deviated": 0, "violated": 0}
              for c in ("Mandatory", "Required", "Advisory")}
    for row in ordered:
        c = counts[row["category"]]
        c["total"] += 1
        c[row["status"].lower()] += 1
    return {"rows": ordered, "counts": counts,
            "compliant": counts["Mandatory"]["violated"] == 0 and counts["Required"]["violated"] == 0,
            "note": "Covers the MISRA C:2012 guidelines ProAnaly checks. Advisory findings do not block "
                    "compliance; Required ones need a fix or a recorded deviation."}
