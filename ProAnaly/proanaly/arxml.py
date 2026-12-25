"""AUTOSAR ARXML reader: software components, ports, interfaces, data element types and runnables.

Only what the ARX rules need is read: it is not a full AUTOSAR meta-model."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from .model import COPY_SEP, ProjectModel

BASE_SIZES = {"boolean": 1, "uint8": 1, "sint8": 1, "uint16": 2, "sint16": 2, "uint32": 4, "sint32": 4,
              "uint64": 8, "sint64": 8, "float32": 4, "float64": 8, "uint8_t": 1, "int8_t": 1, "uint16_t": 2,
              "int16_t": 2, "uint32_t": 4, "int32_t": 4, "uint64_t": 8, "int64_t": 8}
_SKIP = {".git", "build", "out", ".venv", "node_modules"}


def _tag(e) -> str:
    return e.tag.rsplit("}", 1)[-1]


def _child(e, name: str):
    for c in e:
        if _tag(c) == name:
            return c
    return None


def _text(e, name: str) -> str:
    c = _child(e, name)
    return (c.text or "").strip() if c is not None else ""


def _find_all(e, name: str):
    return (x for x in e.iter() if _tag(x) == name)


def _ref_text(e, name: str) -> str:
    for x in e.iter():
        if _tag(x) == name:
            return (x.text or "").strip()
    return ""


def _last(path: str) -> str:
    return path.rstrip("/").rsplit("/", 1)[-1]


def parse_files(paths: list[Path], root: Path) -> dict:
    types: dict[str, dict] = {}
    base_bits: dict[str, int] = {}
    interfaces: dict[str, dict] = {}
    swcs: list[dict] = []
    errors: list[str] = []
    trees = []
    for p in paths:
        try:
            trees.append((p, ET.parse(p).getroot()))
        except (ET.ParseError, OSError) as exc:
            errors.append(f"{p.relative_to(root)}: {exc}")
    for p, r in trees:
        for bt in _find_all(r, "SW-BASE-TYPE"):
            bits = _text(bt, "BASE-TYPE-SIZE")
            if bits.isdigit():
                base_bits[_text(bt, "SHORT-NAME")] = int(bits)
        for t in _find_all(r, "IMPLEMENTATION-DATA-TYPE"):
            name = _text(t, "SHORT-NAME")
            arr = None
            for el in _find_all(t, "IMPLEMENTATION-DATA-TYPE-ELEMENT"):
                n = _text(el, "ARRAY-SIZE")
                if n.isdigit():
                    arr = (int(n), _last(_ref_text(el, "IMPLEMENTATION-DATA-TYPE-REF") or
                                         _ref_text(el, "BASE-TYPE-REF")))
                break
            types[name] = {"name": name, "category": _text(t, "CATEGORY"),
                           "base": _last(_ref_text(t, "BASE-TYPE-REF")),
                           "ref": _last(_ref_text(t, "IMPLEMENTATION-DATA-TYPE-REF")), "array": arr}
        for i in _find_all(r, "SENDER-RECEIVER-INTERFACE"):
            elems = {}
            for d in _find_all(i, "VARIABLE-DATA-PROTOTYPE"):
                elems[_text(d, "SHORT-NAME")] = _last(_ref_text(d, "TYPE-TREF"))
            interfaces[_text(i, "SHORT-NAME")] = {"kind": "SR", "elements": elems}
        for i in _find_all(r, "CLIENT-SERVER-INTERFACE"):
            ops = {_text(o, "SHORT-NAME"): "" for o in _find_all(i, "CLIENT-SERVER-OPERATION")}
            interfaces[_text(i, "SHORT-NAME")] = {"kind": "CS", "elements": ops}

    def size_of(tname: str, depth: int = 0):
        if depth > 8 or not tname:
            return None
        if tname in BASE_SIZES and tname not in types:
            return BASE_SIZES[tname]
        t = types.get(tname)
        if t is None:
            return BASE_SIZES.get(tname)
        if t["array"]:
            n, el = t["array"]
            es = size_of(el, depth + 1)
            return n * es if es else None
        if t["base"] and t["base"] in base_bits:
            return base_bits[t["base"]] // 8
        if t["ref"]:
            return size_of(t["ref"], depth + 1)
        return BASE_SIZES.get(t["base"]) or BASE_SIZES.get(tname)

    for p, r in trees:
        for comp in r.iter():
            tg = _tag(comp)
            if not tg.endswith("SW-COMPONENT-TYPE"):
                continue
            ports = []
            for pp in comp.iter():
                pt = _tag(pp)
                if pt not in ("P-PORT-PROTOTYPE", "R-PORT-PROTOTYPE", "PR-PORT-PROTOTYPE"):
                    continue
                iname = _last(_ref_text(pp, "PROVIDED-INTERFACE-TREF") or _ref_text(pp, "REQUIRED-INTERFACE-TREF"))
                itf = interfaces.get(iname, {"kind": "?", "elements": {}})
                ports.append({"name": _text(pp, "SHORT-NAME"), "dir": pt[0] if pt[0] != "P" or pt[1] != "R" else "PR",
                              "interface": iname, "kind": itf["kind"],
                              "elements": [{"name": e, "type": t, "size": size_of(t)} for e, t in itf["elements"].items()]})
            runnables = []
            for rn in _find_all(comp, "RUNNABLE-ENTITY"):
                runnables.append({"name": _text(rn, "SHORT-NAME"), "symbol": _text(rn, "SYMBOL") or _text(rn, "SHORT-NAME")})
            swcs.append({"name": _text(comp, "SHORT-NAME"), "kind": tg, "file": str(p.relative_to(root)),
                         "ports": ports, "runnables": runnables})
    return {"files": [str(p.relative_to(root)) for p, _ in trees], "swcs": swcs, "errors": errors}


def load(model: ProjectModel) -> dict:
    root = Path(model.root)
    paths = [p for p in sorted(root.rglob("*.arxml"))
             if not any(part in _SKIP for part in p.relative_to(root).parts)]
    if not paths:
        model.meta.pop("arxml", None)
        return {}
    info = parse_files(paths, root)
    defined = {f.name: f.id for f in model.functions.values() if f.is_defined and COPY_SEP not in f.id}
    lines: dict[str, list[str]] = {}
    for s in info["swcs"]:
        if s["file"] not in lines:
            lines[s["file"]] = (root / s["file"]).read_text(encoding="utf-8", errors="replace").splitlines()
        for rn in s["runnables"]:
            rn["function"] = defined.get(rn["symbol"])
            tag = f"<SHORT-NAME>{rn['name']}</SHORT-NAME>"
            rn["line"] = next((i + 1 for i, ln in enumerate(lines[s["file"]]) if tag in ln), 0)
    model.meta["arxml"] = info
    return info


def match_port(info: dict, port_elem: str):
    """Find (swc, port, element) for the 'Port_Element' part of an Rte_Xxx_Port_Element name."""
    for s in info.get("swcs", []):
        for p in s["ports"]:
            if not port_elem.startswith(p["name"] + "_"):
                continue
            rest = port_elem[len(p["name"]) + 1:]
            for e in p["elements"]:
                if e["name"] == rest:
                    return s, p, e
            return s, p, None
    return None, None, None
