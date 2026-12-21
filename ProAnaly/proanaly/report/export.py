"""Machine-readable exports: SARIF 2.1.0 for CI, CSV tables for spreadsheets."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from .. import __version__
from ..analysis.engine import RULES
from ..model import ProjectModel

SARIF_LEVEL = {"Critical": "error", "High": "error", "Medium": "warning", "Low": "note", "Info": "note"}


def to_sarif(model: ProjectModel) -> dict:
    from ..analysis import rules  # noqa: F401
    used = sorted({f.rule for f in model.findings})
    rules_out = []
    for rid in used:
        r = RULES.get(rid)
        if r is None:
            continue
        rules_out.append({
            "id": rid, "name": r.title.replace(" ", ""),
            "shortDescription": {"text": r.title},
            "defaultConfiguration": {"level": SARIF_LEVEL[r.severity]},
            "properties": {"tags": [f"{k}: {v}" for k, v in r.refs.items() if v and v != "-"],
                           "group": r.group},
        })
    results = []
    for f in model.findings:
        res = {
            "ruleId": f.rule, "level": SARIF_LEVEL.get(f.severity, "warning"),
            "message": {"text": f"{f.message} Fix: {f.fix}"},
            "properties": {"severity": f.severity, "confidence": f.confidence, "function": f.function,
                           "symbol": f.symbol},
        }
        if f.file:
            res["locations"] = [{"physicalLocation": {
                "artifactLocation": {"uri": f.file, "uriBaseId": "SRCROOT"},
                "region": {"startLine": max(f.line, 1)}}}]
        if f.patch:
            res["fixes"] = [_sarif_fix(f)]
        if f.suppressed:
            res["suppressions"] = [{"kind": "external", "justification": f.suppress_reason}]
        results.append(res)
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json", "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {"name": "ProAnaly", "version": __version__, "rules": rules_out,
                                "informationUri": "https://github.com/SEGWorkspace/SNEmbedded/tree/master/ProAnaly"}},
            "originalUriBaseIds": {"SRCROOT": {"uri": Path(model.root).resolve().as_uri() + "/"}},
            "results": results,
        }],
    }


def _sarif_fix(f) -> dict:
    """SARIF 'fix' from a fix preview: each edit replaces one whole source line."""
    edits = [f.patch] + list(f.patch.get("more") or [])
    by_file: dict[str, list] = {}
    for e in edits:
        by_file.setdefault(e["file"], []).append({
            "deletedRegion": {"startLine": e["line"], "startColumn": 1, "endLine": e["line"],
                              "endColumn": len(e["old"]) + 1},
            "insertedContent": {"text": e["new"]}})
    return {"description": {"text": f.fix[:300]},
            "artifactChanges": [{"artifactLocation": {"uri": file, "uriBaseId": "SRCROOT"}, "replacements": reps}
                                for file, reps in by_file.items()]}


def save_sarif(model: ProjectModel, path: str | Path) -> Path:
    path = Path(path)
    path.write_text(json.dumps(to_sarif(model), indent=1), encoding="utf-8")
    return path


def save_csv(model: ProjectModel, folder: str | Path) -> list[Path]:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = []

    def write(name, header, rows):
        p = folder / name
        with p.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(header)
            w.writerows(rows)
        out.append(p)

    write("variables.csv", ["name", "class", "type", "bytes", "section", "file", "line", "function", "readers",
                            "writers", "const", "volatile"],
          [[v.name, v.label, v.type, v.size, v.section, v.file, v.line, model.fname(v.function) if v.function else "",
            len(model.readers_writers(v.id)[0]), len(model.readers_writers(v.id)[1]), v.is_const, v.is_volatile]
           for v in model.variables.values()])
    write("functions.csv", ["name", "file", "line", "lines", "complexity", "stack_frame", "worst_stack", "isr",
                            "recursive", "callers", "callees"],
          [[f.name, f.file, f.line, f.loc, f.complexity, f.stack_frame, f.worst_stack, f.is_isr, f.recursive,
            len(model.callers(f.id)), len(model.callees(f.id))]
           for f in model.functions.values() if f.is_defined])
    write("memory_per_file.csv", ["file", "data", "bss", "rodata", "max_stack_frame"],
          [[f.path, f.data, f.bss, f.rodata, f.max_stack_frame] for f in model.files.values()])
    write("accesses.csv", ["symbol", "kind", "function", "file", "line", "indirect"],
          [[model.symbol_name(a.symbol), a.kind, model.fname(a.function), a.file, a.line, a.indirect]
           for a in model.accesses])
    write("findings.csv", ["severity", "rule", "title", "confidence", "file", "line", "function", "symbol",
                           "message", "fix", "suppressed", "reason"],
          [[f.severity, f.rule, f.title, f.confidence, f.file, f.line, f.function, f.symbol, f.message, f.fix,
            f.suppressed, f.suppress_reason] for f in model.findings])
    return out
