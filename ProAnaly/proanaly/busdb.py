"""CAN database (.dbc) and CMSIS-SVD (.svd) readers.

DBC: messages (BO_) and signals (SG_): start bit, length, byte order, sign, factor, offset, range, unit.
SVD: peripherals with base address and address block, registers with offset, size in bits and access.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional

BO = re.compile(r"^BO_\s+(\d+)\s+(\w+)\s*:\s*(\d+)\s+(\w+)")
SG = re.compile(r"^\s*SG_\s+(\w+)\s*(\w+)?\s*:\s*(\d+)\|(\d+)@([01])([+-])\s*\(([^,]+),([^)]+)\)\s*"
                r"\[([^|]*)\|([^\]]*)\]\s*\"([^\"]*)\"\s*(.*)$")


def read_dbc(path: str | Path) -> dict:
    msgs, sigs = [], {}
    cur = None
    for ln in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        m = BO.match(ln)
        if m:
            cur = {"id": int(m.group(1)), "name": m.group(2), "dlc": int(m.group(3)), "sender": m.group(4),
                   "signals": []}
            msgs.append(cur)
            continue
        s = SG.match(ln)
        if s and cur is not None:
            sig = {"name": s.group(1), "mux": s.group(2) or "", "start": int(s.group(3)), "length": int(s.group(4)),
                   "intel": s.group(5) == "1", "signed": s.group(6) == "-", "factor": float(s.group(7)),
                   "offset": float(s.group(8)), "unit": s.group(11), "receivers": s.group(12).split(","),
                   "message": cur["name"], "message_id": cur["id"]}
            try:
                sig["min"], sig["max"] = float(s.group(9)), float(s.group(10))
            except ValueError:
                sig["min"] = sig["max"] = None
            cur["signals"].append(sig["name"])
            sigs[sig["name"]] = sig
    return {"file": str(path), "messages": msgs, "signals": sigs}


def container_bits(length: int) -> int:
    for b in (8, 16, 32, 64):
        if length <= b:
            return b
    return 64


def _int(text: Optional[str], default: int = 0) -> int:
    if text is None:
        return default
    t = text.strip().lower().replace("#", "0b") if text.strip().startswith("#") else text.strip().lower()
    try:
        return int(t, 0)
    except ValueError:
        return default


def read_svd(path: str | Path) -> dict:
    root = ET.parse(str(path)).getroot()
    for el in root.iter():                       # drop XML namespaces
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    dev_size = _int(root.findtext("size"), 32)
    dev_access = root.findtext("access") or "read-write"
    periph: dict[str, dict] = {}
    raw = root.findall("./peripherals/peripheral")
    for p in raw:
        name = p.findtext("name") or "?"
        base = _int(p.findtext("baseAddress"))
        regs = []
        derived = p.get("derivedFrom")
        src = p
        if derived and not p.find("registers"):
            src = next((q for q in raw if q.findtext("name") == derived), p)
        psize = _int(src.findtext("size"), dev_size)
        paccess = src.findtext("access") or dev_access

        def walk(node, offset=0, prefix=""):
            for r in node.findall("register"):
                dim = _int(r.findtext("dim"), 1)
                inc = _int(r.findtext("dimIncrement"), 0)
                for k in range(dim):
                    nm = (r.findtext("name") or "?").replace("[%s]", str(k)).replace("%s", str(k))
                    regs.append({"name": prefix + nm,
                                 "offset": offset + _int(r.findtext("addressOffset")) + k * inc,
                                 "size": _int(r.findtext("size"), psize),
                                 "access": r.findtext("access") or paccess})
            for c in node.findall("cluster"):
                walk(c, offset + _int(c.findtext("addressOffset")), prefix + (c.findtext("name") or "") + ".")

        regs_node = src.find("registers")
        if regs_node is not None:
            walk(regs_node)
        blocks = [(_int(b.findtext("offset")), _int(b.findtext("size"))) for b in src.findall("addressBlock")]
        span = max((o + s for o, s in blocks), default=0) or max(
            (r["offset"] + r["size"] // 8 for r in regs), default=0)
        span = max(span, 0x400)
        periph[name] = {"name": name, "base": base, "span": span, "registers": regs}
    return {"file": str(path), "device": root.findtext("name") or "", "peripherals": list(periph.values())}


def find_register(svd: dict, address: int) -> tuple[Optional[dict], Optional[dict]]:
    """(peripheral, register) at an absolute address; register None when only inside the block."""
    for p in svd.get("peripherals", []):
        if p["base"] <= address < p["base"] + p["span"]:
            for r in p["registers"]:
                if p["base"] + r["offset"] <= address < p["base"] + r["offset"] + max(r["size"] // 8, 1):
                    return p, r
            return p, None
    return None, None


def load(model, dbc: Optional[list[str]] = None, svd: Optional[list[str]] = None) -> dict:
    root = Path(model.root)
    dbc_files = [Path(p) for p in (dbc or [])] or sorted(root.rglob("*.dbc"))
    svd_files = [Path(p) for p in (svd or [])] or sorted(root.rglob("*.svd"))
    out = {"dbc": None, "svd": None, "errors": []}
    for p in dbc_files:
        try:
            d = read_dbc(p)
        except OSError as exc:
            out["errors"].append(f"{p}: {exc}")
            continue
        if out["dbc"] is None:
            out["dbc"] = {"files": [], "messages": [], "signals": {}}
        out["dbc"]["files"].append(_rel(p, root))
        out["dbc"]["messages"] += d["messages"]
        out["dbc"]["signals"].update(d["signals"])
    for p in svd_files[:1]:
        try:
            s = read_svd(p)
            s["file"] = _rel(p, root)
            out["svd"] = s
        except (OSError, ET.ParseError) as exc:
            out["errors"].append(f"{p}: {exc}")
    model.meta["bus"] = out
    return out


def _rel(p: Path, root: Path) -> str:
    try:
        return str(p.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(p)
