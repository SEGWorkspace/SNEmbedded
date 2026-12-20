"""ASIL allocation and memory partitions (ISO 26262 freedom from interference).

ASIL levels come from, in order of precedence:
  1. ``@asil X`` in the comment just above a function (within 3 lines),
  2. ``@asil X`` in a file before its first function,
  3. ``proanaly_asil.json`` at the project root: ``{"default": "QM", "modules": {"src/brake/*": "D"},
     "partitions": {"D": "RAM_ASIL_D"}, "allowed_calls": ["Det_ReportError"]}``.
Memory regions come from a GNU linker script (``MEMORY`` and ``SECTIONS``), found automatically (``*.ld``)
or given with ``--ld``. With an ELF the exact address of each variable is used; without one, the
``SECTIONS`` input patterns (``*brake*.o(.bss*)``) tell which region a file's data goes to.
"""
from __future__ import annotations

import fnmatch
import json
import re
from pathlib import Path
from typing import Optional

from .model import ProjectModel

LEVELS = ["QM", "A", "B", "C", "D"]
RANK = {k: i for i, k in enumerate(LEVELS)}
MARK = re.compile(r"@asil[\s:=]+(QM|[ABCD])\b", re.I)
SIZE_UNITS = {"K": 1024, "M": 1024 * 1024, "G": 1024 ** 3}


def norm(level: str) -> str:
    level = (level or "").strip().upper().replace("ASIL", "").replace("-", "").replace("_", "").strip()
    return level if level in RANK else ""


def rank(level: str) -> int:
    return RANK.get(norm(level) or "QM", 0)


# ---- linker script -----------------------------------------------------------------------------------------
def _num(text: str) -> int:
    text = text.strip()
    m = re.fullmatch(r"(0x[0-9a-fA-F]+|\d+)\s*([KMG])?", text)
    if not m:
        raise ValueError(text)
    return int(m.group(1), 0) * SIZE_UNITS.get((m.group(2) or "").upper(), 1)


def parse_ld(path: str | Path) -> dict:
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    regions = []
    mm = re.search(r"\bMEMORY\s*\{(.*?)\}", text, re.S)
    if mm:
        for r in re.finditer(r"(\w+)\s*(?:\(([^)]*)\))?\s*:\s*(?:ORIGIN|org|o)\s*=\s*([^,]+),\s*"
                             r"(?:LENGTH|len|l)\s*=\s*([^\n;]+)", mm.group(1)):
            try:
                regions.append({"name": r.group(1), "attr": (r.group(2) or "").strip(),
                                "origin": _num(r.group(3)), "length": _num(r.group(4))})
            except ValueError:
                continue
    sections = []
    sm = re.search(r"\bSECTIONS\s*\{(.*)\}", text, re.S)
    if sm:
        for s in re.finditer(r"(\.?[\w.]+)\s*(?:\([^)]*\))?\s*:\s*(?:AT\s*\([^)]*\)\s*)?\{(.*?)\}\s*>\s*(\w+)",
                             sm.group(1), re.S):
            inputs = []
            for i in re.finditer(r"([^\s(){}]+)\s*\(([^)]*)\)", s.group(2)):
                filepat = i.group(1).replace("KEEP", "")
                if not filepat or filepat in ("KEEP", "SORT"):
                    continue
                inputs.append({"file": filepat, "sections": i.group(2).split()})
            sections.append({"name": s.group(1), "region": s.group(3), "inputs": inputs})
    return {"file": str(path), "regions": regions, "sections": sections}


def region_of_address(ld: dict, address: int) -> Optional[dict]:
    for r in ld.get("regions", []):
        if r["origin"] <= address < r["origin"] + r["length"]:
            return r
    return None


def region_of_input(ld: dict, src_file: str, section: str) -> Optional[str]:
    """Region where the linker puts `section` of the object built from `src_file` (first matching rule)."""
    obj = Path(src_file).stem + ".o"
    for s in ld.get("sections", []):
        for i in s["inputs"]:
            if not fnmatch.fnmatchcase(obj, Path(i["file"]).name) and not fnmatch.fnmatchcase(src_file, i["file"]):
                continue
            if any(fnmatch.fnmatchcase(section, p) for p in i["sections"]):
                return s["region"]
    return None


# ---- allocation ----------------------------------------------------------------------------------------------
def _config(root: Path, path: Optional[str]) -> dict:
    p = Path(path) if path else root / "proanaly_asil.json"
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
    return {}


def load(model: ProjectModel, config: Optional[str] = None, ld: Optional[str] = None) -> dict:
    root = Path(model.root)
    cfg = _config(root, config)
    default = norm(cfg.get("default", "")) or ""
    modules = {k: norm(v) for k, v in (cfg.get("modules") or {}).items()}
    file_level: dict[str, str] = {}
    marks: dict[str, list[tuple[int, str]]] = {}
    first_fn: dict[str, int] = {}
    for fn in model.functions.values():
        if fn.is_defined and fn.file in model.files:
            first_fn[fn.file] = min(first_fn.get(fn.file, 10 ** 9), fn.line)
    for f in model.files:
        try:
            lines = (root / f).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        found = [(i + 1, norm(m.group(1))) for i, ln in enumerate(lines) for m in [MARK.search(ln)] if m]
        marks[f] = found
        lvl = next((lv for ln, lv in found if ln < first_fn.get(f, 10 ** 9)), "")
        if not lvl:
            lvl = next((v for pat, v in modules.items() if fnmatch.fnmatchcase(f, pat)), "")
        file_level[f] = lvl
    any_info = bool(cfg) or any(marks.values())
    for fn in model.functions.values():
        if not fn.is_defined:
            continue
        own = next((lv for ln, lv in marks.get(fn.file, []) if fn.line - 3 <= ln <= fn.line), "")
        fn.asil = own or file_level.get(fn.file, "") or (default if any_info else "")
    var_level = {}
    for v in model.variables.values():
        if v.is_static_storage:
            lvl = file_level.get(v.file, "") or (default if any_info else "")
            if v.function and v.function in model.functions:
                lvl = model.functions[v.function].asil or lvl
            if lvl:
                var_level[v.id] = lvl
    ld_info = None
    ld_path = Path(ld) if ld else next(iter(sorted(root.rglob("*.ld"))), None)
    if ld_path and ld_path.is_file():
        try:
            ld_info = parse_ld(ld_path)
            try:
                ld_info["file"] = str(ld_path.resolve().relative_to(root.resolve()))
            except ValueError:
                pass
        except OSError:
            ld_info = None
    info = {"enabled": any_info, "default": default, "files": file_level, "variables": var_level,
            "partitions": {norm(k): v for k, v in (cfg.get("partitions") or {}).items()},
            "allowed_calls": list(cfg.get("allowed_calls") or []), "ld": ld_info,
            "config": "proanaly_asil.json" if cfg else ""}
    model.meta["asil"] = info
    return info
