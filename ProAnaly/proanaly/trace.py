"""Requirements traceability: requirement ids in comments mapped to functions, ASIL and findings.

Tags are found with the profile's ``req_pattern`` (default ``SWR-...``, ``REQ_...``) and with ``@req``,
``@satisfies`` or ``@implements`` markers. A tag inside a function body or in the comment block just above
it (within 8 lines) belongs to that function; other tags belong to the file.
An optional requirement list (``requirements.csv`` with columns id,title,asil, or ``requirements.json``
with a list of such objects) at the project root lets ProAnaly report requirements that have no code.
"""
from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Optional

from .config import Profile
from .model import ProjectModel

MARKER = re.compile(r"@(?:req|satisfies|implements|requirement)s?[\s:]+([A-Za-z][\w.\-]*\w)", re.I)
COMMENT = re.compile(r"//|/\*|^\s*\*")


def _read_list(path: Path) -> list[dict]:
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return []
    if path.suffix.lower() == ".json":
        try:
            data = json.loads(text)
        except ValueError:
            return []
        data = data.get("requirements", data) if isinstance(data, dict) else data
        return [{"id": str(r.get("id", "")).strip(), "title": str(r.get("title", "")),
                 "asil": str(r.get("asil", ""))} for r in data if isinstance(r, dict) and r.get("id")]
    rows = list(csv.DictReader(io.StringIO(text)))
    out = []
    for r in rows:
        r = {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
        rid = r.get("id") or r.get("requirement") or r.get("req")
        if rid:
            out.append({"id": rid, "title": r.get("title") or r.get("text") or r.get("name", ""),
                        "asil": r.get("asil", "")})
    return out


def load(model: ProjectModel, profile: Profile, req_file: Optional[str] = None) -> dict:
    root = Path(model.root)
    try:
        pat = re.compile(profile.req_pattern)
    except re.error:
        pat = re.compile(Profile().req_pattern)
    fns_by_file: dict[str, list] = {}
    for fn in model.functions.values():
        if fn.is_defined and fn.file in model.files:
            fns_by_file.setdefault(fn.file, []).append(fn)
            fn.requirements = []
    tags = []
    for f in sorted(model.files):
        try:
            lines = (root / f).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        fns = sorted(fns_by_file.get(f, []), key=lambda x: x.line)
        for i, ln in enumerate(lines, 1):
            if not COMMENT.search(ln):
                continue
            ids = [m.group(1) for m in MARKER.finditer(ln)] + [m.group(0) for m in pat.finditer(ln)]
            if not ids:
                continue
            owner = next((fn for fn in fns if fn.line <= i <= (fn.end_line or fn.line)), None)
            if owner is None:
                owner = next((fn for fn in fns if i < fn.line <= i + 8), None)
            for rid in dict.fromkeys(ids):
                tags.append({"id": rid, "file": f, "line": i, "function": owner.id if owner else None})
                if owner is not None and rid not in owner.requirements:
                    owner.requirements.append(rid)
    path = Path(req_file) if req_file else next((root / n for n in ("requirements.csv", "requirements.json")
                                                 if (root / n).is_file()), None)
    listed = _read_list(path) if path and path.is_file() else []
    reqs: dict[str, dict] = {}
    for r in listed:
        reqs[r["id"]] = {**r, "listed": True, "functions": [], "files": []}
    for t in tags:
        r = reqs.setdefault(t["id"], {"id": t["id"], "title": "", "asil": "", "listed": False,
                                      "functions": [], "files": []})
        if t["function"] and t["function"] not in r["functions"]:
            r["functions"].append(t["function"])
        if t["file"] not in r["files"]:
            r["files"].append(t["file"])
    info = {"enabled": bool(tags or listed), "tags": tags, "requirements": list(reqs.values()),
            "file": (str(path.relative_to(root)) if path and path.is_file() and path.is_relative_to(root)
                     else (str(path) if path and path.is_file() else ""))}
    model.meta["trace"] = info
    return info


def csv_text(model: ProjectModel) -> str:
    """Traceability matrix: requirement, ASIL, functions, files, open findings in those functions."""
    tr = model.meta.get("trace") or {}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["requirement", "title", "asil", "functions", "function_asil", "files", "open_findings"])
    for r in tr.get("requirements", []):
        names = [model.fname(f) for f in r["functions"]]
        lv = sorted({model.functions[f].asil for f in r["functions"] if f in model.functions and
                     model.functions[f].asil})
        nf = sum(1 for x in model.findings if not x.suppressed and x.function in names)
        w.writerow([r["id"], r.get("title", ""), r.get("asil", ""), " ".join(names), " ".join(lv),
                    " ".join(r["files"]), nf])
    return buf.getvalue()
