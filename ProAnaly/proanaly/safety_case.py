"""Safety case export: an ISO 26262 software verification report built from one analysis run.

The report collects the evidence ProAnaly produces into the structure an assessor expects: configuration and
inputs (with file hashes), the standards clauses the checks support, ASIL allocation and freedom from
interference, requirements traceability, verification results per rule group, open findings, reviewed
deviations, MISRA compliance, resource usage and timing, value range proofs, change impact, the tool's
confidence level and a sign-off table. It is a work product draft: engineers complete the sign-off and the
items marked "to be confirmed".
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import html
import subprocess
from pathlib import Path
from typing import Optional

from . import __version__
from .model import SEVERITIES, ProjectModel

CLAUSES = [
    ("ISO 26262-6 7.4.8 / Annex D", "Freedom from interference (memory, timing)", ["FFI", "SHR", "TIM"]),
    ("ISO 26262-6 7.4.17", "Resource usage: RAM, stack, execution time", ["STR-02", "STR-06", "TIM"]),
    ("ISO 26262-6 8.4.5 / Table 6", "Unit design principles: one entry/exit, no recursion, no dynamic memory, "
                                    "initialised variables, no unconditional jumps", ["STR", "MEM-07", "MEM-08",
                                                                                     "MSR", "HIS"]),
    ("ISO 26262-6 9.4.2 / Table 7", "Unit verification: static analysis, control and data flow, abstract "
                                    "interpretation", ["MEM", "PTR", "LOOP", "INT", "RNG", "ERR"]),
    ("ISO 26262-6 Table 1", "Coding guidelines: MISRA C:2012, low complexity, strong typing", ["MSR", "HIS", "INT"]),
    ("ISO 26262-8 6.4.3", "Bidirectional traceability", ["TRC"]),
    ("ISO 26262-6 7.4.14", "Interfaces: AUTOSAR, CAN signals, hardware registers", ["ARX", "CAN", "SVD"]),
    ("ISO/SAE 21434 10.4", "Cybersecurity: validation of untrusted input", ["SEC"]),
]

CSS = """
body{font-family:"Segoe UI",Inter,Roboto,Arial,sans-serif;color:#111;margin:0;background:#fff;font-size:13px;line-height:1.45}
.page{max-width:900px;margin:0 auto;padding:28px 36px}
h1{font-size:26px;margin:0 0 4px}h1 span{color:#C8102E}
h2{font-size:17px;border-bottom:2px solid #111;padding-bottom:4px;margin:28px 0 10px;page-break-after:avoid}
h3{font-size:14px;margin:16px 0 6px}
table{border-collapse:collapse;width:100%;margin:6px 0 12px;page-break-inside:auto}
th,td{border:1px solid #D1D5DB;padding:4px 7px;text-align:left;vertical-align:top}
th{background:#F3F4F6;font-weight:600}tr{page-break-inside:avoid}
td.n,th.n{text-align:right}.mono{font-family:Consolas,Menlo,monospace;font-size:12px}
.muted{color:#6B7280}.red{color:#C8102E;font-weight:700}.ok{color:#111;font-weight:700}
.verdict{border:2px solid #C8102E;background:#FDE8EB;padding:10px 14px;border-radius:6px;margin:12px 0}
.verdict.pass{border-color:#111;background:#F3F4F6}
.band{background:#111;color:#fff;padding:18px 36px}.band .meta{color:#D1D5DB;font-size:12px}
.sev{display:inline-block;padding:0 7px;border-radius:9px;font-size:11px;border:1px solid #9CA3AF}
.sev.Critical{background:#C8102E;color:#fff;border-color:#C8102E}.sev.High{background:#8B0A1F;color:#fff;border-color:#8B0A1F}
.sev.Medium{background:#4B5563;color:#fff;border-color:#4B5563}
.todo{color:#8B0A1F;font-style:italic}
@media print{.page{padding:0 4px}.band{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
"""


def _e(x) -> str:
    return html.escape(str(x if x is not None else ""))


def _git(root: str) -> str:
    try:
        r = subprocess.run(["git", "-C", root, "describe", "--always", "--dirty", "--tags"], capture_output=True,
                           text=True, timeout=10)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _hashes(model: ProjectModel) -> list[tuple[str, str, int]]:
    out = []
    for f in sorted(model.files):
        p = Path(model.root) / f
        try:
            b = p.read_bytes()
        except OSError:
            continue
        out.append((f, hashlib.sha256(b).hexdigest(), model.files[f].lines))
    return out


def _table(head: list[str], rows: list[list], num: set[int] = frozenset()) -> str:
    h = "<table><tr>" + "".join(f"<th{' class=n' if i in num else ''}>{_e(x)}</th>" for i, x in enumerate(head))
    h += "</tr>"
    for r in rows:
        h += "<tr>" + "".join(f"<td{' class=n' if i in num else ''}>{c}</td>" for i, c in enumerate(r)) + "</tr>"
    return h + "</table>"


def _match(rule: str, keys: list[str]) -> bool:
    return any(rule == k or rule.startswith(k + "-") or rule.split("-")[0] == k for k in keys)


def build_html(model: ProjectModel, title: str = "", asil_target: str = "", prepared_by: str = "") -> str:
    from .analysis.engine import GROUPS, RULES
    prof = model.profile
    name = Path(model.root).name
    s = model.summary()
    open_f = [f for f in model.findings if not f.suppressed]
    dev = [f for f in model.findings if f.suppressed]
    crit = [f for f in open_f if f.severity in ("Critical", "High")]
    files = _hashes(model)
    cfg_hash = hashlib.sha256(repr(sorted(prof.items())).encode()).hexdigest()[:16]
    ver = _git(model.root)
    date = _dt.date.today().isoformat()
    title = title or f"Software verification report: {name}"
    a = model.meta.get("asil") or {}
    levels = sorted({f.asil for f in model.functions.values() if f.asil}, key=lambda x: "QMABCD".find(x))
    target = asil_target or (levels[-1] if levels else "")
    h = [f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>{_e(title)}</title><style>{CSS}"
         f"</style></head><body>"]
    h.append(f"<div class='band'><h1>Pro<span>Analy</span> safety case</h1><div>{_e(title)}</div>"
             f"<div class='meta'>{_e(name)} · {_e(date)} · ProAnaly {__version__}"
             f"{' · ' + _e(ver) if ver else ''}</div></div><div class='page'>")

    # 1 verdict ---------------------------------------------------------------------------------------------
    if crit:
        h.append(f"<div class='verdict'><b>Not ready for release.</b> {len(crit)} open Critical or High finding(s) "
                 f"must be fixed or justified as reviewed deviations. {len(open_f)} open findings in total, "
                 f"{len(dev)} reviewed deviations.</div>")
    else:
        h.append(f"<div class='verdict pass'><b>No open Critical or High findings.</b> {len(open_f)} open findings of "
                 f"lower severity and {len(dev)} reviewed deviations remain; see sections 6 and 7.</div>")

    # 2 document control -----------------------------------------------------------------------------------
    h.append("<h2>1. Document control</h2>")
    h.append(_table(["Item", "Value"], [
        ["Project", _e(name)], ["Source root", f"<span class=mono>{_e(model.root)}</span>"],
        ["Version", _e(ver) or "<span class=todo>to be confirmed (not a Git checkout)</span>"],
        ["Target ASIL", _e(("ASIL " + target) if target and target != "QM" else (target or "not allocated"))],
        ["Target", _e(f"{prof.get('name', '')} ({prof.get('triple', '')})")],
        ["Analysis configuration", f"<span class=mono>{cfg_hash}</span> (hash of the profile settings)"],
        ["Tool", f"ProAnaly {__version__} (libclang front end)"],
        ["Date", _e(date)], ["Prepared by", _e(prepared_by) or "<span class=todo>to be filled in</span>"],
        ["Inputs", f"{s['source_files']} source files, {s['header_files']} headers, {s['lines']} lines "
                   f"(SHA-256 list in Appendix A); {s['parse_errors']} parse errors"],
    ]))

    # 3 standards mapping ----------------------------------------------------------------------------------
    h.append("<h2>2. Scope and evidence per clause</h2><p>Which checks provide evidence for which requirement of "
             "the standards, and their result in this run.</p>")
    rows = []
    for clause, what, keys in CLAUSES:
        rules = sorted(r for r in RULES if _match(r, keys))
        n_open = sum(1 for f in open_f if _match(f.rule, keys))
        n_hi = sum(1 for f in crit if _match(f.rule, keys))
        status = f"<span class=red>{n_hi} Critical/High open</span>" if n_hi else (
            f"{n_open} lower-severity open" if n_open else "<span class=ok>no open findings</span>")
        rows.append([_e(clause), _e(what), f"<span class=mono>{_e(', '.join(rules[:12]))}"
                     f"{' …' if len(rules) > 12 else ''}</span>", status])
    h.append(_table(["Clause", "Requirement", "Checks", "Result"], rows))

    # 4 architecture ----------------------------------------------------------------------------------------
    h.append("<h2>3. Software architecture and ASIL allocation</h2>")
    if a.get("enabled"):
        lv_rows = []
        for lv in ["D", "C", "B", "A", "QM"]:
            fns = [f for f in model.functions.values() if f.is_defined and f.asil == lv and f.file in model.files]
            if fns:
                vs = sum(1 for x in a.get("variables", {}).values() if x == lv)
                lv_rows.append([_e(lv if lv == "QM" else "ASIL " + lv), len(fns), vs,
                                _e(a.get("partitions", {}).get(lv, "—"))])
        h.append(_table(["Level", "Functions", "Static variables", "Memory partition"], lv_rows, {1, 2}))
        ffi = [f for f in open_f if f.rule.startswith("FFI")]
        h.append(f"<p>Freedom from interference: <b>{len(ffi)}</b> open finding(s)"
                 + (" — " + "; ".join(_e(f"{f.rule} {f.file}:{f.line}") for f in ffi[:8]) if ffi else "") + ".</p>")
        if (a.get("ld") or {}).get("regions"):
            h.append(_table(["Region", "Origin", "Length"], [[_e(r["name"]), f"<span class=mono>0x{r['origin']:08X}"
                                                              f"</span>", f"{r['length']} B"]
                                                             for r in a["ld"]["regions"]], {2}))
    else:
        h.append("<p class=todo>No ASIL allocation given (proanaly_asil.json or @asil comments). Freedom from "
                 "interference was not checked.</p>")

    # 5 traceability --------------------------------------------------------------------------------------
    h.append("<h2>4. Requirements traceability</h2>")
    tr = model.meta.get("trace") or {}
    if tr.get("enabled"):
        rows = []
        for r in tr.get("requirements", []):
            fns = [model.fname(x) for x in r["functions"]]
            st = "no code" if not r["files"] else "implemented"
            rows.append([f"<span class=mono>{_e(r['id'])}</span>", _e(r.get("title", "")), _e(r.get("asil", "")),
                         _e(", ".join(fns) or ", ".join(r["files"])),
                         f"<span class=red>{st}</span>" if st == "no code" else st])
        h.append(_table(["Requirement", "Title", "ASIL", "Implemented in", "Status"], rows))
        untr = [f for f in open_f if f.rule == "TRC-01"]
        h.append(f"<p>{len(untr)} ASIL function(s) have no linked requirement.</p>")
    else:
        h.append("<p class=todo>No requirement ids found in the code and no requirement list given.</p>")

    # 6 results per group ----------------------------------------------------------------------------------
    h.append("<h2>5. Verification results per check group</h2>")
    rows = []
    for g, label in GROUPS.items():
        rules = [r for r in RULES.values() if r.group == g]
        if not rules:
            continue
        fs = [f for f in model.findings if f.rule.split("-")[0] == g]
        cnt = {sv: sum(1 for f in fs if f.severity == sv and not f.suppressed) for sv in SEVERITIES}
        rows.append([f"<b>{_e(g)}</b> {_e(label)}", len(rules)] + [cnt[sv] or "" for sv in SEVERITIES[:4]] +
                    [sum(1 for f in fs if f.suppressed) or ""])
    h.append(_table(["Group", "Checks", "Critical", "High", "Medium", "Low", "Deviations"], rows,
                    {1, 2, 3, 4, 5, 6}))

    # 7 open findings ---------------------------------------------------------------------------------------
    h.append("<h2>6. Open findings</h2>")
    if crit:
        h.append(_table(["Severity", "Check", "Location", "Finding", "Required action"],
                        [[f"<span class='sev {f.severity}'>{f.severity}</span>", f"<span class=mono>{f.rule}</span>",
                          f"<span class=mono>{_e(f.file)}:{f.line}</span>", _e(f.message), _e(f.fix)] for f in crit]))
    else:
        h.append("<p>No open Critical or High findings.</p>")
    rest = [f for f in open_f if f not in crit]
    if rest:
        by = {}
        for f in rest:
            by.setdefault((f.severity, f.rule, f.title), []).append(f)
        h.append("<h3>Medium, Low and Info (summary)</h3>" + _table(
            ["Severity", "Check", "Title", "Count", "Locations"],
            [[f"<span class='sev {k[0]}'>{k[0]}</span>", f"<span class=mono>{k[1]}</span>", _e(k[2]), len(v),
              f"<span class=mono>{_e(', '.join(f'{x.file}:{x.line}' for x in v[:4]))}{' …' if len(v) > 4 else ''}"
              f"</span>"] for k, v in sorted(by.items(), key=lambda kv: (SEVERITIES.index(kv[0][0]), kv[0][1]))],
            {3}))

    # 8 deviations -------------------------------------------------------------------------------------------
    h.append("<h2>7. Reviewed deviations</h2>")
    if dev:
        h.append(_table(["Check", "Location", "Finding", "Justification"],
                        [[f"<span class=mono>{f.rule}</span>", f"<span class=mono>{_e(f.file)}:{f.line}</span>",
                          _e(f.title), _e(f.suppress_reason)] for f in dev]))
    else:
        h.append("<p>None.</p>")

    # 9 MISRA ------------------------------------------------------------------------------------------------
    comp = model.meta.get("compliance") or {}
    h.append("<h2>8. MISRA C:2012 compliance (guidelines checked)</h2>")
    if comp:
        h.append(_table(["Category", "Guidelines", "Compliant", "Deviated", "Violated"],
                        [[k, c["total"], c["compliant"], c["deviated"],
                          f"<span class=red>{c['violated']}</span>" if c["violated"] else 0]
                         for k, c in comp.get("counts", {}).items()], {1, 2, 3, 4}))
        h.append(f"<p class=muted>{_e(comp.get('note', ''))}</p>")

    # 10 resources and timing -------------------------------------------------------------------------------
    h.append("<h2>9. Resource usage and timing</h2>")
    t = model.memory.get("totals", {})
    b = model.memory.get("budgets", {})

    def bud(v, lim):
        return f"{v} B" + (f" of {lim} B ({v / lim * 100:.0f}%)" if lim else "")
    rows = [["Static RAM (.data + .bss)", bud(t.get("data", 0) + t.get("bss", 0), 0)],
            ["Worst-case stack", bud(t.get("worst_stack", 0), b.get("stack", 0))],
            ["RAM including stack", bud(t.get("ram", 0), b.get("ram", 0))],
            ["Flash data (.rodata + .data init)", bud(t.get("flash_data", 0), b.get("flash", 0))]]
    ex = model.memory.get("exact") or {}
    if ex.get("sections"):
        rows.append(["Measured from the linker (.text / .data / .bss)",
                     f"{ex['sections'].get('text', 0)} / {ex['sections'].get('data', 0)} / "
                     f"{ex['sections'].get('bss', 0)} B"])
    h.append(_table(["Resource", "Value"], rows))
    w = model.meta.get("wcet") or {}
    if w.get("functions"):
        h.append(f"<h3>Worst-case execution time ({_e(w.get('arch', ''))}, {w.get('cpu_mhz', 0):g} MHz)</h3>")
        h.append(_table(["Function", "Cycles", "µs", "Notes"],
                        [[_e(r["name"]), r["cycles"], r["us"], _e("; ".join(r["notes"][:2]) or "exact bounds")]
                         for r in w["functions"][:15]], {1, 2}))
    sch = model.meta.get("schedule") or {}
    if any(c["rows"] for c in sch.get("cores", [])):
        rows = []
        for c in sch["cores"]:
            for r in c["rows"]:
                rows.append([c["core"], _e(r["name"]), r["kind"], _e(r["priority"]),
                             f"{r['C']:.1f}" if r["C"] is not None else "?",
                             f"{r['T']:.0f}" if r["T"] else "sporadic",
                             "∞" if r["R"] == -1 else (f"{r['R']:.1f}" if r["R"] is not None else "—"),
                             "<span class=red>missed</span>" if r["ok"] is False else ("met" if r["ok"] else "—")])
        h.append("<h3>Schedulability (response-time analysis, µs)</h3>" + _table(
            ["Core", "Task / ISR", "Kind", "Priority", "C", "T", "R", "Deadline"], rows, {0, 4, 5, 6}))
        h.append("<p>" + ", ".join(f"core {c['core']}: {c['utilization'] * 100:.0f}% utilisation"
                                    for c in sch["cores"]) + ".</p>")

    # 11 value ranges ---------------------------------------------------------------------------------------
    rg = model.meta.get("ranges") or {}
    if rg:
        h.append("<h2>10. Value range proofs</h2>")
        h.append(f"<p>Of the array accesses with a known size, <b>{rg['safe']}</b> are proven inside their array by "
                 f"abstract interpretation, <b class={'red' if rg['unsafe'] else 'ok'}>{rg['unsafe']}</b> can reach "
                 f"an index outside it, and {rg['unknown']} depend on data the analysis cannot bound (these rely "
                 f"on the run-time checks and reviews listed above).</p>")

    # 12 change impact --------------------------------------------------------------------------------------
    imp = model.meta.get("impact")
    if imp:
        h.append("<h2>11. Change impact</h2>")
        h.append(f"<p>Compared with {_e(imp['base'])}: {_e(imp['summary'])}.</p>")
        if imp.get("contexts"):
            h.append(_table(["Re-test", "Affected functions"],
                            [[_e(f"{c['kind'].upper()} {c['name']}"), _e(", ".join(c["functions"]))]
                             for c in imp["contexts"]]))

    # 13 tool confidence ------------------------------------------------------------------------------------
    h.append("<h2>12. Tool confidence (ISO 26262-8 clause 11)</h2>")
    h.append("<p>ProAnaly is used to detect defects in the software (tool impact TI2: it could fail to detect an "
             "error). Its findings are reviewed, and its absence of findings is not used as the only evidence for "
             "any requirement: unit tests, reviews and, where required, a qualified MISRA checker complement it "
             "(tool error detection TD2). This gives tool confidence level <b>TCL2</b>. ProAnaly is <b>not "
             "qualified</b>; if the project relies on it as sole evidence, qualify it (ISO 26262-8 11.4.6) or "
             "confirm its results with a qualified tool.</p>")

    # 14 sign off --------------------------------------------------------------------------------------------
    h.append("<h2>13. Sign-off</h2>")
    h.append(_table(["Role", "Name", "Date", "Signature"],
                    [[r, "", "", ""] for r in ("Prepared (software engineer)", "Reviewed (safety engineer)",
                                               "Approved (project / safety manager)")]))
    h.append("<h2>Appendix A. Analysed files</h2>")
    h.append(_table(["File", "Lines", "SHA-256"], [[f"<span class=mono>{_e(f)}</span>", n,
                                                   f"<span class=mono>{x}</span>"] for f, x, n in files], {1}))
    h.append("</div><script>document.body.dataset.ready='1'</script></body></html>")
    return "".join(h)


def save(model: ProjectModel, path: str | Path, **kw) -> Path:
    """Write the safety case as .html, or as .pdf (printed with Qt WebEngine)."""
    p = Path(path)
    text = build_html(model, **kw)
    if p.suffix.lower() == ".pdf":
        from .report.pdf import html_to_pdf
        return html_to_pdf(text, p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p
