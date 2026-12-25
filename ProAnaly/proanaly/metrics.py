"""HIS source code metrics, duplicate code and struct layout analysis.

HIS metrics (Herstellerinitiative Software, metric set v1.3.1) per function:
  STCYC  cyclomatic complexity            CALLING  distinct callers      CALLS   distinct callees
  PARAM  parameters                       STMT     statements            LEVEL   nesting depth
  RETURN return points                    GOTO     goto statements       COMF    comment density (per file)
Duplicate code: windows of normalised lines (whitespace and comments removed) that occur in two places.
Struct layout: padding per struct and the order of fields that removes it.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from .model import ProjectModel

LINE_COMMENT = re.compile(r"//.*$")
BLOCK = re.compile(r"/\*.*?\*/", re.S)
DUP_MIN_LINES = 5


def _source(model: ProjectModel, f: str) -> str:
    try:
        return (Path(model.root) / f).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def comment_density(text: str) -> tuple[int, int]:
    """(comment lines, code lines) of a C file."""
    comment_lines = set()
    for m in BLOCK.finditer(text):
        a = text.count("\n", 0, m.start())
        b = text.count("\n", 0, m.end())
        comment_lines.update(range(a, b + 1))
    code = 0
    for i, ln in enumerate(text.splitlines()):
        if "//" in ln:
            comment_lines.add(i)
        s = LINE_COMMENT.sub("", BLOCK.sub("", ln)).strip()
        if s:
            code += 1
    return len(comment_lines), code


def compute(model: ProjectModel, limits: dict) -> dict:
    callers: dict[str, set] = {}
    callees: dict[str, set] = {}
    for c in model.calls:
        callers.setdefault(c.callee, set()).add(c.caller)
        callees.setdefault(c.caller, set()).add(model.definitions(c.callee)[0])
    funcs = []
    for fn in model.functions.values():
        if not fn.is_defined or fn.file not in model.files:
            continue
        vals = {"STCYC": fn.complexity, "CALLING": len(callers.get(fn.id, ())),
                "CALLS": len(callees.get(fn.id, ())), "PARAM": len(fn.params), "STMT": fn.statements,
                "LEVEL": fn.max_nesting, "RETURN": max(fn.returns, 1), "GOTO": fn.gotos}
        over = [k for k, v in vals.items() if k in limits and v > limits[k]]
        funcs.append({"id": fn.id, "name": fn.name, "file": fn.file, "line": fn.line, "values": vals,
                      "over": over})
    files = []
    for f, fi in sorted(model.files.items()):
        if fi.is_header:
            continue
        cl, code = comment_density(_source(model, f))
        comf = round(cl / max(code, 1), 2)
        files.append({"file": f, "comment_lines": cl, "code_lines": code, "COMF": comf,
                      "low": comf < limits.get("COMF", 0.2)})
    return {"limits": dict(limits), "functions": funcs, "files": files}


# ---- duplicates ------------------------------------------------------------------------------------------
def _norm_lines(text: str) -> list[str]:
    text = BLOCK.sub(lambda m: "\n" * m.group(0).count("\n"), text)
    out = []
    for ln in text.splitlines():
        s = re.sub(r"\s+", " ", LINE_COMMENT.sub("", ln)).strip()
        out.append(s)
    return out


def duplicates(model: ProjectModel, min_lines: int = DUP_MIN_LINES) -> list[dict]:
    """Pairs of functions that share at least `min_lines` consecutive meaningful lines."""
    bodies = {}
    norm: dict[str, list] = {}
    for fn in model.functions.values():
        if not fn.is_defined or fn.file not in model.files or not fn.end_line or model.files[fn.file].is_header:
            continue
        if fn.file not in norm:
            norm[fn.file] = _norm_lines(_source(model, fn.file))
        lines = norm[fn.file]
        body = [(i + 1, lines[i]) for i in range(fn.line, min(fn.end_line, len(lines)))
                if lines[i] and lines[i] not in ("{", "}", "};", "break;", "else")]
        if len(body) >= min_lines:
            bodies[fn.id] = body
    index: dict[str, list] = {}
    for fid, body in bodies.items():
        for k in range(len(body) - min_lines + 1):
            h = hashlib.sha1("\n".join(t for _, t in body[k:k + min_lines]).encode()).hexdigest()
            index.setdefault(h, []).append((fid, k))
    # Each window is linked to the first function that has it (a star, not every pair), so a block copied into
    # n functions gives n - 1 pairs instead of n * (n - 1) / 2: linear on large generated or copy-pasted code.
    pairs: dict[tuple, set] = {}
    for locs in index.values():
        first: dict[str, int] = {}
        for f, k in locs:
            first.setdefault(f, k)
        if len(first) < 2:
            continue
        fids = sorted(first)
        a = fids[0]
        ka = first[a]
        for b in fids[1:]:
            pairs.setdefault((a, b), set()).update(range(ka, ka + min_lines))
    out = []
    for (a, b), idx in pairs.items():
        fa, fb = model.functions[a], model.functions[b]
        first, second = sorted([fa, fb], key=lambda f: (f.file, f.line))
        lines = sorted(bodies[a][i][0] for i in idx)
        out.append({"a": first.id, "b": second.id, "a_name": first.name, "b_name": second.name,
                    "a_file": first.file, "a_line": first.line, "b_file": second.file, "b_line": second.line,
                    "lines": len(idx), "first_line": lines[0] if lines else fa.line})
    return sorted(out, key=lambda d: -d["lines"])


# ---- struct layout ------------------------------------------------------------------------------------------
def best_order(fields: list[dict]) -> tuple[list[dict], int]:
    """Fields sorted by alignment (largest first, stable) and the struct size that order gives."""
    order = sorted(fields, key=lambda f: (-(f.get("align") or 1), fields.index(f)))
    off = 0
    max_al = 1
    for f in order:
        al = f.get("align") or 1
        max_al = max(max_al, al)
        off = (off + al - 1) // al * al + (f.get("size") or 0)
    size = (off + max_al - 1) // max_al * max_al
    return order, size


def layouts(model: ProjectModel) -> list[dict]:
    out = []
    usage: dict[str, list] = {}
    for v in model.variables.values():
        if v.is_static_storage and v.storage != "extern":
            base = re.sub(r"\[.*$", "", v.type.replace("const ", "").replace("volatile ", "")).strip()
            usage.setdefault(base, []).append(v)
    for s in model.meta.get("structs", []):
        fields = s.get("fields") or []
        holes = []
        prev_end = 0
        for f in fields:
            off = (f.get("offset_bits") or 0) // 8
            if not f.get("bitfield") and off > prev_end:
                holes.append({"after": f"before {f['name']}", "offset": prev_end, "bytes": off - prev_end})
            if not f.get("bitfield"):
                prev_end = max(prev_end, off + (f.get("size") or 0))
            else:
                prev_end = max(prev_end, ((f.get("offset_bits") or 0) + (f.get("bits") or 0) + 7) // 8)
        if s.get("size") and s["size"] > prev_end:
            holes.append({"after": "at the end", "offset": prev_end, "bytes": s["size"] - prev_end})
        padding = sum(h["bytes"] for h in holes)
        packable = bool(fields) and not s.get("packed") and s.get("kind") == "struct" and not any(
            f.get("bitfield") for f in fields)
        best = None
        if packable:
            order, size = best_order(fields)
            if size < (s.get("size") or 0):
                best = {"order": [f["name"] for f in order], "size": size}
        inst = 0
        users = []
        for key in {s.get("name"), s.get("type")} - {None, ""}:
            for v in usage.get(key, []) + usage.get(f"struct {key}", []):
                if v.id in {u["id"] for u in users}:
                    continue
                n = v.array_len or 1
                inst += n
                users.append({"id": v.id, "name": v.name, "count": n})
        out.append({**s, "holes": holes, "padding": padding, "best": best, "instances": inst, "users": users,
                    "saving": (s["size"] - best["size"]) * max(inst, 1) if best else 0})
    return out


def ensure(model: ProjectModel, profile) -> dict:
    if "_metrics" not in model.meta:
        res = {"his": compute(model, profile.his_limits), "duplicates": duplicates(model),
               "layouts": layouts(model)}
        model.meta["_metrics"] = res
        model.meta["metrics"] = res
    return model.meta["_metrics"]
