"""Exact memory from the build output: ELF symbol tables and GNU ld .map files.

The ELF reader is a small pure-Python parser (32/64-bit, little/big endian) for the section headers and
.symtab: no binutils needed, so it works for ARM, TriCore and RH850 images built on any host."""
from __future__ import annotations

import re
import struct
from pathlib import Path

SHF_WRITE, SHF_ALLOC, SHF_EXECINSTR = 0x1, 0x2, 0x4
SHT_SYMTAB, SHT_NOBITS = 2, 8
STT_OBJECT, STT_FUNC = 1, 2


def _kind(name: str, flags: int, stype: int) -> str | None:
    if not flags & SHF_ALLOC:
        return None
    if flags & SHF_EXECINSTR:
        return "text"
    if stype == SHT_NOBITS or "bss" in name or "noinit" in name:
        return "bss"
    if flags & SHF_WRITE:
        return "data"
    return "rodata"


def read_elf(path: str | Path) -> dict:
    """{'sections': {text, rodata, data, bss}, 'symbols': {name: {size, kind, section}}}"""
    b = Path(path).read_bytes()
    if b[:4] != b"\x7fELF":
        raise ValueError(f"{path} is not an ELF file")
    is64 = b[4] == 2
    end = "<" if b[5] == 1 else ">"
    if is64:
        shoff, = struct.unpack_from(end + "Q", b, 0x28)
        shentsize, shnum, shstrndx = struct.unpack_from(end + "HHH", b, 0x3A)
    else:
        shoff, = struct.unpack_from(end + "I", b, 0x20)
        shentsize, shnum, shstrndx = struct.unpack_from(end + "HHH", b, 0x2E)
    secs = []
    for i in range(shnum):
        o = shoff + i * shentsize
        if is64:
            name, stype, flags, addr, off, size, link, info, align, entsize = struct.unpack_from(
                end + "IIQQQQIIQQ", b, o)
        else:
            name, stype, flags, addr, off, size, link, info, align, entsize = struct.unpack_from(
                end + "IIIIIIIIII", b, o)
        secs.append({"name_off": name, "type": stype, "flags": flags, "addr": addr, "off": off, "size": size,
                     "link": link, "entsize": entsize})
    strtab = secs[shstrndx] if shstrndx < len(secs) else None

    def cstr(base: int, off: int) -> str:
        e = b.find(b"\0", base + off)
        return b[base + off:e].decode("utf-8", "replace")

    for s in secs:
        s["name"] = cstr(strtab["off"], s["name_off"]) if strtab else ""
    totals = {"text": 0, "rodata": 0, "data": 0, "bss": 0}
    for s in secs:
        k = _kind(s["name"], s["flags"], s["type"])
        if k:
            totals[k] += s["size"]
    symbols: dict[str, dict] = {}
    for s in secs:
        if s["type"] != SHT_SYMTAB or not s["entsize"]:
            continue
        names = secs[s["link"]]
        for j in range(s["size"] // s["entsize"]):
            o = s["off"] + j * s["entsize"]
            if is64:
                st_name, st_info, st_other, st_shndx, st_value, st_size = struct.unpack_from(end + "IBBHQQ", b, o)
            else:
                st_name, st_value, st_size, st_info, st_other, st_shndx = struct.unpack_from(end + "IIIBBH", b, o)
            t = st_info & 0xF
            if t not in (STT_OBJECT, STT_FUNC) or not st_name or st_shndx == 0 or st_shndx >= len(secs):
                continue
            nm = cstr(names["off"], st_name)
            sec = secs[st_shndx]
            k = _kind(sec["name"], sec["flags"], sec["type"]) or "other"
            base = nm.split(".")[0]           # GCC names static locals 'name.0'
            rec = {"size": st_size, "kind": "function" if t == STT_FUNC else "object", "section": sec["name"],
                   "class": k, "address": st_value}
            symbols.setdefault(nm, rec)
            if base != nm:
                symbols.setdefault(base, rec)
    return {"sections": totals, "symbols": symbols}


_MAP_LINE = re.compile(r"^\s*(\.[\w.$]+)?\s+0x[0-9a-fA-F]+\s+0x([0-9a-fA-F]+)\s+(\S+\.(?:o|obj))\s*$")
_MAP_SYM = re.compile(r"^\s+0x[0-9a-fA-F]+\s+([A-Za-z_]\w*)\s*$")


def read_map(path: str | Path) -> dict:
    """Per object-file section sizes from a GNU ld .map file ({'objects': {stem: {text, data, bss, rodata}}})."""
    out: dict[str, dict[str, int]] = {}
    pending = None
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if s.startswith(".") and len(s.split()) == 1:
            pending = s
            continue
        m = _MAP_LINE.match(line)
        if not m:
            continue
        sect = m.group(1) or pending or ""
        pending = None
        size = int(m.group(2), 16)
        kind = ("bss" if "bss" in sect or "noinit" in sect else "text" if "text" in sect else
                "rodata" if "rodata" in sect else "data" if "data" in sect else None)
        if kind is None or size == 0:
            continue
        obj = Path(m.group(3).split("(")[0]).stem
        out.setdefault(obj, {"text": 0, "data": 0, "bss": 0, "rodata": 0})[kind] += size
    totals = {k: sum(o[k] for o in out.values()) for k in ("text", "rodata", "data", "bss")}
    return {"objects": out, "sections": totals}


def apply_build_output(model, elf: str | None = None, map_file: str | None = None) -> dict:
    """Compare ProAnaly's estimate with the linker's figures and record both in model.memory['exact']."""
    exact: dict = {"sources": [], "sections": None, "symbols": [], "files": []}
    est = model.memory.get("totals", {})
    if elf:
        info = read_elf(elf)
        exact["sources"].append(str(elf))
        exact["sections"] = info["sections"]
        syms = info["symbols"]
        for v in model.variables.values():
            if v.section not in (".data", ".bss", ".rodata"):
                continue
            s = syms.get(v.name)
            if s is None or s["kind"] != "object":
                continue
            v.measured_size = s["size"]
            exact["symbols"].append({"name": v.name, "id": v.id, "kind": "variable", "file": v.file,
                                     "estimated": v.size, "measured": s["size"], "section": s["section"], "address": s.get("address"),
                                     "est_section": v.section})
        for fn in model.functions.values():
            s = syms.get(fn.name)
            if fn.is_defined and s is not None and s["kind"] == "function":
                fn.code_size = s["size"]
                exact["symbols"].append({"name": fn.name, "id": fn.id, "kind": "function", "file": fn.file,
                                         "estimated": None, "measured": s["size"], "section": s["section"]})
    if map_file:
        info = read_map(map_file)
        exact["sources"].append(str(map_file))
        if exact["sections"] is None:
            exact["sections"] = info["sections"]
        for src in model.files:
            if model.files[src].is_header:
                continue
            stem = Path(src).stem
            o = info["objects"].get(stem)
            fi = model.files[src]
            if o is None:
                continue
            exact["files"].append({"file": src, "estimated": {"data": fi.data, "bss": fi.bss, "rodata": fi.rodata},
                                   "measured": o})
    if exact["sections"]:
        sec = exact["sections"]
        exact["delta"] = {k: sec.get(k, 0) - est.get(k, 0) for k in ("data", "bss", "rodata")}
        exact["flash"] = sec.get("text", 0) + sec.get("rodata", 0) + sec.get("data", 0)
        exact["ram_static"] = sec.get("data", 0) + sec.get("bss", 0)
    model.memory["exact"] = exact
    return exact
