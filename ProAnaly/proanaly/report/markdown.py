"""Markdown summary for CI: pull request comments and job summaries (GitHub, GitLab, Jenkins)."""
from __future__ import annotations

from pathlib import Path

from ..model import SEVERITIES, ProjectModel

ICON = {"Critical": "🔴", "High": "🟠", "Medium": "🟡", "Low": "⚪", "Info": "ℹ️"}


def _b(n: int) -> str:
    return f"{n / 1024:.1f} KB" if n >= 1024 else f"{n} B"


def render_markdown(model: ProjectModel, max_rows: int = 30) -> str:
    s = model.summary()
    t = model.memory.get("totals", {})
    active = [f for f in model.findings if not f.suppressed]
    base = model.meta.get("baseline")
    out = [f"## ProAnaly: {Path(model.root).name}", ""]
    counts = " · ".join(f"{ICON[k]} {k} **{s['findings'].get(k, 0)}**" for k in SEVERITIES if k != "Info")
    out.append(counts)
    out.append("")
    if base:
        out.append(f"Against baseline {base.get('label') or base.get('date', '')}: **{base['new']} new**, "
                   f"{len(base['fixed'])} fixed, {base['existing']} still open.")
        mem = base.get("memory", {})
        deltas = [f"{k} {'+' if v['delta'] > 0 else ''}{v['delta']} B" for k, v in mem.items() if v["delta"]]
        if deltas:
            out.append("Memory change: " + ", ".join(deltas) + ".")
        out.append("")
    out.append(f"Memory (estimated): .data {_b(t.get('data', 0))}, .bss {_b(t.get('bss', 0))}, "
               f".rodata {_b(t.get('rodata', 0))}, worst stack {_b(t.get('worst_stack', 0))}.")
    ex = model.memory.get("exact") or {}
    if ex.get("sections"):
        sec = ex["sections"]
        out.append(f"Linker: .text {_b(sec.get('text', 0))}, .data {_b(sec.get('data', 0))}, "
                   f".bss {_b(sec.get('bss', 0))}, .rodata {_b(sec.get('rodata', 0))}.")
    comp = model.meta.get("compliance")
    if comp:
        c = comp["counts"]
        out.append(f"MISRA C:2012 (checked subset): Mandatory {c['Mandatory']['violated']} violated, "
                   f"Required {c['Required']['violated']} violated, Advisory {c['Advisory']['violated']} violated.")
    out.append("")
    shown = [f for f in active if not base or f.status == "new"] if base else active
    title = "New findings" if base else "Findings"
    if shown:
        out += [f"### {title}", "", "| Severity | Rule | Location | Message |", "|---|---|---|---|"]
        for f in shown[:max_rows]:
            msg = f.message.replace("|", "\\|").replace("\n", " ")
            if len(msg) > 180:
                msg = msg[:177] + "..."
            out.append(f"| {ICON[f.severity]} {f.severity} | `{f.rule}` | `{f.file}:{f.line}` | {msg} |")
        if len(shown) > max_rows:
            out.append(f"| | | | ... and {len(shown) - max_rows} more in the full report |")
    else:
        out.append(f"No {title.lower()}. ✅")
    out += ["", f"<sub>ProAnaly · {s['files']} files · {s['functions']} functions · {s['variables']} variables</sub>"]
    return "\n".join(out) + "\n"


def save_markdown(model: ProjectModel, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(render_markdown(model), encoding="utf-8")
    return p
