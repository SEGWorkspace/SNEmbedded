"""Change impact between two versions of a project.

The base version is a folder or a Git revision (``HEAD~1``, ``main``, a tag) of the repository that holds
the project. ProAnaly loads both versions and reports:
  * functions and variables that were added, removed or changed (body text compared without comments
    and blanks; variables by type, size and initial value),
  * every function that calls a changed function, directly or indirectly,
  * functions that read data a changed function writes,
  * tasks and interrupts whose code is affected (re-test and timing review),
  * findings that are new or fixed in the changed code.
"""
from __future__ import annotations

import hashlib
import io
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path
from typing import Optional

from .model import ProjectModel

BLOCK = re.compile(r"/\*.*?\*/", re.S)


def _bodies(model: ProjectModel) -> dict[str, str]:
    cache: dict[str, list[str]] = {}
    out = {}
    for fn in model.functions.values():
        if not fn.is_defined or fn.file not in model.files:
            continue
        if fn.file not in cache:
            try:
                text = (Path(model.root) / fn.file).read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            text = BLOCK.sub(lambda m: "\n" * m.group(0).count("\n"), text)
            cache[fn.file] = [re.sub(r"\s+", "", re.sub(r"//.*$", "", ln)) for ln in text.splitlines()]
        lines = cache[fn.file][fn.line - 1:(fn.end_line or fn.line)]
        out[fn.id] = hashlib.sha1("".join(lines).encode()).hexdigest()
    return out


def is_git_ref(root: str | Path, ref: str) -> bool:
    if Path(ref).exists():
        return False
    try:
        r = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "--quiet", ref + "^{commit}"],
                           capture_output=True, text=True, timeout=30)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def checkout_ref(root: str | Path, ref: str) -> Path:
    """Extract the project folder as it was at `ref` into a temporary folder and return that folder."""
    root = Path(root).resolve()
    top = subprocess.run(["git", "-C", str(root), "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                         check=True).stdout.strip()
    prefix = root.relative_to(Path(top).resolve()).as_posix()
    args = ["git", "-C", top, "archive", "--format=tar", ref]
    if prefix and prefix != ".":
        args.append(prefix)
    r = subprocess.run(args, capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(f"git archive {ref} failed: {r.stderr.decode(errors='replace').strip()[:300]}")
    data = r.stdout
    tmp = Path(tempfile.mkdtemp(prefix="proanaly_base_"))
    with tarfile.open(fileobj=io.BytesIO(data)) as tf:
        tf.extractall(tmp, filter="data")
    return tmp / prefix if prefix and prefix != "." else tmp


def compare(base: ProjectModel, head: ProjectModel, base_label: str = "") -> dict:
    hb, hh = _bodies(base), _bodies(head)
    bf = {k for k in hb}
    hf = {k for k in hh}
    added = sorted(hf - bf)
    removed = sorted(bf - hf)
    changed = sorted(k for k in hf & bf if hb[k] != hh[k])

    def vsig(v):
        return (v.type, v.size, v.init_text, v.is_const, v.is_volatile, v.storage)

    bv = {k: v for k, v in base.variables.items() if v.is_static_storage}
    hv = {k: v for k, v in head.variables.items() if v.is_static_storage}
    v_added = sorted(set(hv) - set(bv))
    v_removed = sorted(set(bv) - set(hv))
    v_changed = sorted(k for k in set(hv) & set(bv) if vsig(hv[k]) != vsig(bv[k]))

    callers: dict[str, set] = {}
    for c in head.calls:
        callers.setdefault(c.callee, set()).add(c.caller)
    seeds = set(changed) | set(added)
    up: dict[str, int] = {}
    todo = [(f, 0) for f in seeds]
    while todo:
        f, d = todo.pop()
        for c in callers.get(f, ()):
            if c in seeds or (c in up and up[c] <= d + 1):
                continue
            up[c] = d + 1
            todo.append((c, d + 1))
    written = {}
    for a in head.accesses:
        if a.function in seeds and a.kind in ("W", "RW") and a.symbol in hv:
            written.setdefault(a.symbol, set()).add(a.function)
    for vid in v_changed + v_added:
        written.setdefault(vid, set())
    data_readers: dict[str, set] = {}
    for a in head.accesses:
        if a.symbol in written and a.kind in ("R", "RW") and a.function and a.function not in seeds:
            data_readers.setdefault(a.function, set()).add(a.symbol)
    affected = seeds | set(up) | set(data_readers)

    from .rtos import reach
    roots = []
    for t in head.meta.get("os", {}).get("tasks", []):
        if t.get("entry") in head.functions:
            roots.append(("task", t["name"], t["entry"]))
    for fn in head.functions.values():
        if fn.is_isr and fn.is_defined:
            roots.append(("isr", fn.name, fn.id))
    for fn in head.functions.values():
        if fn.is_entry and fn.is_defined:
            roots.append(("entry", fn.name, fn.id))
    contexts = []
    for kind, name, entry in roots:
        hit = sorted(reach(head, entry) & affected)
        if hit:
            contexts.append({"kind": kind, "name": name, "functions": [head.fname(f) for f in hit]})

    changed_names = {head.fname(f) for f in seeds}
    new_f = [f for f in head.findings if not f.suppressed and f.function in changed_names]
    base_keys = {f.fingerprint for f in base.findings}
    head_keys = {f.fingerprint for f in head.findings}
    fixed = [f for f in base.findings if f.fingerprint not in head_keys and not f.suppressed]
    introduced = [f for f in new_f if f.fingerprint not in base_keys]

    def frow(m, fid, extra=None):
        fn = m.functions.get(fid)
        d = {"id": fid, "name": fn.name if fn else fid, "file": fn.file if fn else "", "line": fn.line if fn else 0,
             "asil": fn.asil if fn else ""}
        if extra:
            d.update(extra)
        return d

    def vrow(m, vid):
        v = m.variables[vid]
        return {"id": vid, "name": v.name, "file": v.file, "line": v.line, "type": v.type}

    res = {
        "base": base_label or str(base.root),
        "functions": {"added": [frow(head, f) for f in added], "removed": [frow(base, f) for f in removed],
                      "changed": [frow(head, f) for f in changed]},
        "variables": {"added": [vrow(head, v) for v in v_added], "removed": [vrow(base, v) for v in v_removed],
                      "changed": [vrow(head, v) for v in v_changed]},
        "callers": [frow(head, f, {"depth": d}) for f, d in sorted(up.items(), key=lambda x: (x[1], x[0]))],
        "data_readers": [frow(head, f, {"via": sorted(head.variables[v].name for v in vs)})
                         for f, vs in sorted(data_readers.items())],
        "contexts": contexts,
        "findings": {"introduced": [{"rule": f.rule, "severity": f.severity, "file": f.file, "line": f.line,
                                     "function": f.function, "message": f.message} for f in introduced],
                     "fixed": [{"rule": f.rule, "severity": f.severity, "file": f.file, "line": f.line,
                                "function": f.function, "message": f.message} for f in fixed]},
        "affected": len(affected),
    }
    res["summary"] = (f"{len(changed)} changed, {len(added)} added, {len(removed)} removed functions; "
                      f"{len(affected)} functions affected in {len(contexts)} task/ISR context(s); "
                      f"{len(introduced)} new and {len(fixed)} fixed findings")
    head.meta["impact"] = res
    return res


def run(head: ProjectModel, profile, base: str, workers: Optional[int] = None) -> dict:
    """Load and analyze the base version (folder or Git revision) and compare it with `head`."""
    from .analysis.engine import analyze
    from .project import load_project
    label = base
    path = base
    if is_git_ref(head.root, base):
        path = str(checkout_ref(head.root, base))
        label = f"git {base}"
    bm = load_project(path, profile, workers=workers)
    analyze(bm, profile)
    return compare(bm, head, label)
