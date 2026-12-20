"""Fix previews: turn the one-line suggestions some rules attach to findings into a unified diff.

The analysis never edits sources: the diff is for review and for 'git apply' by the developer. Applying the
fixes on a new branch is a separate, explicit step (autofix.py, 'proanaly fix')."""
from __future__ import annotations

import difflib
from pathlib import Path
from typing import Optional

from .model import ProjectModel


def patched_findings(model: ProjectModel):
    return [f for f in model.findings if f.patch and not f.suppressed]


def patched_files(model: ProjectModel, findings: Optional[list] = None) -> dict[str, dict]:
    """{file: {"old": lines, "new": lines, "findings": [applied findings]}} for the given (default: all) fixes."""
    by_file: dict[str, list] = {}
    for f in (findings if findings is not None else patched_findings(model)):
        for p in [f.patch] + list(f.patch.get("more", [])):
            by_file.setdefault(p["file"], []).append((p, f))
    out = {}
    for file in sorted(by_file):
        path = Path(model.root) / file
        try:
            old = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        new = list(old)
        done = set()
        applied = []
        # apply bottom-up so line numbers stay valid; one patch per line
        for p, f in sorted(by_file[file], key=lambda x: -x[0]["line"]):
            i = p["line"] - 1
            if i in done or not (0 <= i < len(new)) or new[i] != p["old"]:
                continue
            new[i:i + 1] = p["new"].split("\n")
            done.add(i)
            if f not in applied:
                applied.append(f)
        if new != old:
            out[file] = {"old": old, "new": new, "findings": applied}
    return out


def unified_diff(model: ProjectModel, findings: Optional[list] = None) -> str:
    out = []
    for file, d in patched_files(model, findings).items():
        out.extend(difflib.unified_diff([l + "\n" for l in d["old"]], [l + "\n" for l in d["new"]],
                                        fromfile=f"a/{file}", tofile=f"b/{file}"))
    return "".join(out)


def save_patch(model: ProjectModel, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(unified_diff(model), encoding="utf-8")
    return p
