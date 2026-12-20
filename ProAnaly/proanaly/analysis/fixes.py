"""Attach one-line fix previews (Finding.patch) to findings whose fix is mechanical.

Each patch is {file, line, old, new}: 'old' is the exact source line, 'new' its replacement (it may span
lines). A patch is only offered when the edit is unambiguous on that line."""
from __future__ import annotations

import re

from .engine import Context

_LOOP_LINE = re.compile(r"Loop on line (\d+)")


def _var(ctx: Context, f):
    for v in ctx.model.variables.values():
        if v.name == f.symbol and (v.file == f.file or f.rule != "MEM-07") and v.line:
            if f.rule == "MEM-07" and ctx.model.fname(v.function or "") != f.function:
                continue
            return v
    return None


def _set(f, file: str, line: int, old: str, new: str) -> None:
    if old != new:
        f.patch = {"file": file, "line": line, "old": old, "new": new}


def _decl_line(ctx: Context, v):
    raw = ctx.raw_line(v.file, v.line)
    if raw is None or raw.count(v.name) != 1 or raw.count(";") != 1:
        return None
    return raw


def attach(ctx: Context, findings) -> None:
    for f in findings:
        if f.patch:
            continue
        try:
            _one(ctx, f)
        except Exception:          # a fix preview must never break the analysis
            f.patch = {}


def _one(ctx: Context, f) -> None:
    if f.rule == "MEM-02":
        m = _LOOP_LINE.search(f.message)
        if not m or "Change the loop test" not in f.fix:
            return
        line = int(m.group(1))
        raw = ctx.raw_line(f.file, line)
        if raw is not None and raw.count("<=") == 1:
            _set(f, f.file, line, raw, raw.replace("<=", "<"))
    elif f.rule == "SHR-01":
        v = _var(ctx, f)
        raw = _decl_line(ctx, v) if v and not v.is_volatile else None
        if raw is not None:
            ind = raw[:len(raw) - len(raw.lstrip())]
            body = raw.lstrip()
            done = False
            for q in ("static ", "extern "):
                if body.startswith(q):
                    _set(f, v.file, v.line, raw, ind + q + "volatile " + body[len(q):])
                    done = True
                    break
            if not done:
                _set(f, v.file, v.line, raw, ind + "volatile " + body)
            # the extern declarations in headers must match, or the code no longer compiles
            more = []
            pat = re.compile(rf"^(\s*)extern\s+(?!.*\bvolatile\b)(.*\b{re.escape(v.name)}\b.*;.*)$")
            for path, fi in ctx.model.files.items():
                if not fi.is_header:
                    continue
                for i in range(1, fi.lines + 1):
                    r = ctx.raw_line(path, i)
                    mm = pat.match(r or "")
                    if mm:
                        more.append({"file": path, "line": i, "old": r,
                                     "new": f"{mm.group(1)}extern volatile {mm.group(2)}"})
            if f.patch and more:
                f.patch["more"] = more
    elif f.rule == "MEM-07":
        v = _var(ctx, f)
        raw = _decl_line(ctx, v) if v else None
        if raw is not None and re.search(rf"\b{re.escape(v.name)}\s*;", raw) and "=" not in raw:
            init = "NULL" if v.is_pointer else "0.0f" if v.is_float else "0u" if not v.is_signed else "0"
            _set(f, v.file, v.line, raw, re.sub(rf"\b{re.escape(v.name)}\s*;", f"{v.name} = {init};", raw, count=1))
    elif f.rule == "STR-05" and "Declare it 'const'" in f.fix:
        v = _var(ctx, f)
        raw = _decl_line(ctx, v) if v else None
        if raw is not None and " const " not in f" {raw} ":
            ind = raw[:len(raw) - len(raw.lstrip())]
            body = raw.lstrip()
            if body.startswith("static "):
                _set(f, v.file, v.line, raw, ind + "static const " + body[7:])
            else:
                _set(f, v.file, v.line, raw, ind + "const " + body)
    elif f.rule == "STR-05" and "Declare it 'static'" in f.fix:
        v = _var(ctx, f)
        raw = _decl_line(ctx, v) if v else None
        if raw is not None and not raw.lstrip().startswith(("static", "extern")):
            ind = raw[:len(raw) - len(raw.lstrip())]
            _set(f, v.file, v.line, raw, ind + "static " + raw.lstrip())
