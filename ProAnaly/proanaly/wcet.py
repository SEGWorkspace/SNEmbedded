"""Worst-case execution time from the compiled image (static analysis of the machine code).

The linked .elf is disassembled with Capstone (ARM Thumb-2 / Cortex-M, AArch32, x86-64). For every function:
  1. basic blocks and the control-flow graph are built from the branch instructions,
  2. loops are found from back edges; their iteration bounds come from the source loops of the same function
     (matched in order), which ProAnaly already worked out (constant init / bound / step),
  3. each instruction gets a cycle cost from a pipeline table for the core (no caches, zero-wait memory unless
     the profile says otherwise),
  4. the longest path through the graph is taken, with loop bodies multiplied by their bound and callees
     added with their own WCET (recursion and calls through pointers make the result a lower bound).
This is a safe-side estimate for simple in-order cores, not a qualified WCET tool: caches, flash wait states,
interrupts and bus contention are not modelled beyond a flat wait-state charge per memory access.
"""
from __future__ import annotations

import struct
from pathlib import Path
from typing import Optional

from .model import ProjectModel

EM_ARM, EM_X86_64, EM_AARCH64 = 40, 62, 183

# Cortex-M4 cycle table (ARM DDI 0439, Table 3-1), worst case for each class
CM_COST = {"ldr": 2, "str": 2, "ldm": 1, "stm": 1, "push": 1, "pop": 1, "mul": 1, "mla": 2, "mls": 2,
           "umull": 1, "smull": 1, "umlal": 1, "smlal": 1, "sdiv": 12, "udiv": 12, "b": 3, "bl": 4, "bx": 3,
           "blx": 4, "cbz": 3, "cbnz": 3, "tbb": 3, "tbh": 3, "vdiv": 14, "vsqrt": 14, "vldr": 2, "vstr": 2,
           "vpush": 1, "vpop": 1, "vldm": 1, "vstm": 1, "dmb": 4, "dsb": 4, "isb": 4, "wfi": 1, "wfe": 1}
X86_COST = {"div": 40, "idiv": 40, "imul": 3, "mul": 3, "call": 3, "ret": 3, "push": 1, "pop": 1}


def _elf(path: str | Path) -> dict:
    b = Path(path).read_bytes()
    if b[:4] != b"\x7fELF":
        raise ValueError(f"{path} is not an ELF file")
    is64 = b[4] == 2
    end = "<" if b[5] == 1 else ">"
    machine, = struct.unpack_from(end + "H", b, 0x12)
    if is64:
        shoff, = struct.unpack_from(end + "Q", b, 0x28)
        shentsize, shnum, shstrndx = struct.unpack_from(end + "HHH", b, 0x3A)
    else:
        shoff, = struct.unpack_from(end + "I", b, 0x20)
        shentsize, shnum, shstrndx = struct.unpack_from(end + "HHH", b, 0x2E)
    secs = []
    for i in range(shnum):
        o = shoff + i * shentsize
        f = end + ("IIQQQQIIQQ" if is64 else "IIIIIIIIII")
        name, stype, flags, addr, off, size, link, info, align, entsize = struct.unpack_from(f, b, o)
        secs.append({"name_off": name, "type": stype, "flags": flags, "addr": addr, "off": off, "size": size,
                     "link": link, "entsize": entsize})

    def cstr(base, off):
        e = b.find(b"\0", base + off)
        return b[base + off:e].decode("utf-8", "replace")

    if shstrndx < len(secs):
        for s in secs:
            s["name"] = cstr(secs[shstrndx]["off"], s["name_off"])
    funcs = {}
    for s in secs:
        if s["type"] != 2 or not s["entsize"]:
            continue
        names = secs[s["link"]]
        for j in range(s["size"] // s["entsize"]):
            o = s["off"] + j * s["entsize"]
            if is64:
                st_name, st_info, st_other, st_shndx, st_value, st_size = struct.unpack_from(end + "IBBHQQ", b, o)
            else:
                st_name, st_value, st_size, st_info, st_other, st_shndx = struct.unpack_from(end + "IIIBBH", b, o)
            if st_info & 0xF != 2 or not st_name or st_shndx in (0, 0xFFF1) or st_shndx >= len(secs) or not st_size:
                continue
            sec = secs[st_shndx]
            funcs[cstr(names["off"], st_name)] = {"addr": st_value, "size": st_size, "sec": sec}
    return {"bytes": b, "machine": machine, "funcs": funcs, "little": end == "<"}


def _disasm(elf: dict, fn: dict):
    import capstone as cs
    m = elf["machine"]
    addr = fn["addr"]
    if m == EM_ARM:
        thumb = addr & 1
        md = cs.Cs(cs.CS_ARCH_ARM, (cs.CS_MODE_THUMB | cs.CS_MODE_MCLASS) if thumb else cs.CS_MODE_ARM)
        addr &= ~1
    elif m == EM_X86_64:
        md = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    elif m == EM_AARCH64:
        md = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
    else:
        raise ValueError(f"machine {m} not supported")
    md.detail = True
    sec = fn["sec"]
    off = sec["off"] + (addr - sec["addr"])
    code = elf["bytes"][off:off + fn["size"]]
    return addr, list(md.disasm(code, addr))


def _cost(machine: int, ins, wait: int) -> int:
    mn = ins.mnemonic.split(".")[0]
    if machine == EM_ARM:
        base = mn.rstrip("sw") if mn not in CM_COST else mn
        for k in (mn, base, mn[:3], mn[:4]):
            if k in CM_COST:
                c = CM_COST[k]
                break
        else:
            c = 1
        if mn.startswith(("ldm", "stm", "push", "pop", "vpush", "vpop", "vldm", "vstm")):
            try:
                c += len(ins.operands) - (0 if mn.startswith(("push", "pop", "vpush", "vpop")) else 1)
            except Exception:
                c += 2
        if mn.startswith(("ldr", "str", "ldm", "stm", "push", "pop", "vldr", "vstr")):
            c += wait
        return c
    c = X86_COST.get(mn, 1)
    try:
        if any(op.type == 3 for op in ins.operands):      # memory operand
            c += 3 + wait
    except Exception:
        pass
    return c


def _branch(machine: int, ins):
    """(kind, target): kind in jump / cond / call / ret / indirect / None"""
    mn = ins.mnemonic
    ops = getattr(ins, "operands", [])
    imm = next((op.imm for op in ops if op.type == 2), None)    # IMM operand
    if machine == EM_ARM:
        base = mn.split(".")[0]
        if base in ("bl", "blx"):
            return ("call", imm) if imm is not None else ("icall", None)
        if base == "bx" and "lr" in ins.op_str:
            return ("ret", None)
        if base.startswith("pop") and "pc" in ins.op_str or base.startswith("ldm") and "pc" in ins.op_str:
            return ("ret", None)
        if base in ("cbz", "cbnz"):
            return ("cond", imm)
        if base in ("tbb", "tbh") or (base in ("bx", "mov") and "pc" in ins.op_str.split(",")[0]):
            return ("indirect", None)
        if base == "b":
            return ("jump", imm)
        if base.startswith("b") and len(base) == 3 and base[1:] in ("eq", "ne", "cs", "cc", "mi", "pl", "vs", "vc",
                                                                    "hi", "ls", "ge", "lt", "gt", "le", "hs", "lo"):
            return ("cond", imm)
        return (None, None)
    if mn == "ret" or mn == "retq":
        return ("ret", None)
    if mn in ("call", "callq"):
        return ("call", imm) if imm is not None else ("icall", None)
    if mn == "jmp":
        return ("jump", imm) if imm is not None else ("indirect", None)
    if mn.startswith("j"):
        return ("cond", imm)
    return (None, None)


def analyse_function(elf: dict, name: str, wait: int = 0) -> dict:
    fn = elf["funcs"][name]
    start, ins = _disasm(elf, fn)
    end = start + fn["size"]
    m = elf["machine"]
    leaders = {start}
    info = []
    for i in ins:
        kind, tgt = _branch(m, i)
        info.append((i, kind, tgt))
        if kind in ("jump", "cond", "ret", "indirect"):
            leaders.add(i.address + i.size)
            if tgt is not None and start <= tgt < end:
                leaders.add(tgt)
    order = sorted(a for a in leaders if start <= a < end)
    blocks: dict[int, dict] = {a: {"cost": 0, "succ": [], "calls": [], "ins": 0} for a in order}
    bstart = None
    idx = {a: k for k, a in enumerate(order)}
    flags = set()
    for i, kind, tgt in info:
        if i.address in blocks:
            bstart = i.address
        if bstart is None:
            continue
        b = blocks[bstart]
        b["cost"] += _cost(m, i, wait)
        b["ins"] += 1
        if kind == "call":
            b["calls"].append(tgt)
        elif kind == "icall":
            flags.add("call through a pointer")
        nxt = i.address + i.size
        last = nxt in blocks or nxt >= end or kind in ("jump", "cond", "ret", "indirect")
        if last:
            if kind == "jump":
                if tgt is not None and start <= tgt < end:
                    b["succ"].append(tgt)
                else:
                    b["tail"] = tgt            # tail call
            elif kind == "cond":
                if tgt is not None and start <= tgt < end:
                    b["succ"].append(tgt)
                if nxt < end:
                    b["succ"].append(nxt)
            elif kind == "indirect":
                flags.add("indirect jump (switch table)")
            elif kind != "ret" and nxt < end:
                b["succ"].append(nxt)
            bstart = None
    # loops: back edges
    back = [(a, s) for a, b in blocks.items() for s in b["succ"] if s <= a]
    loops = []
    for latch, head in back:
        body = {a for a in order if head <= a <= latch}
        loops.append({"head": head, "latch": latch, "body": body})
    loops.sort(key=lambda lp: lp["head"])
    return {"name": name, "start": start, "size": fn["size"], "blocks": blocks, "order": order, "loops": loops,
            "flags": sorted(flags), "instructions": len(ins)}


def _longest(cfg: dict, weights: dict, nodes: list, src: int, back: set, stop: Optional[int] = None) -> int:
    best = {src: weights[src]}
    for a in nodes:
        if a not in best:
            continue
        if stop is not None and a == stop:
            continue
        for s in cfg["blocks"][a]["succ"]:
            if (a, s) in back or s not in weights:
                continue
            v = best[a] + weights[s]
            if v > best.get(s, -1):
                best[s] = v
    if stop is not None:
        return best.get(stop, 0)
    return max(best.values()) if best else 0


def compute(model: ProjectModel, elf_path: str | Path, profile) -> dict:
    """WCET in cycles and microseconds for every project function found in the image."""
    from .timing import loop_iterations
    try:
        import capstone  # noqa: F401
    except ImportError:
        res = {"error": "WCET needs Capstone: pip install capstone", "functions": []}
        model.meta["wcet"] = res
        return res
    elf = _elf(elf_path)
    if elf["machine"] not in (EM_ARM, EM_X86_64, EM_AARCH64):
        res = {"error": f"ELF machine {elf['machine']} is not supported for WCET yet (ARM, AArch64, x86-64)",
               "functions": []}
        model.meta["wcet"] = res
        return res
    wait = int(getattr(profile, "flash_wait_states", 0) or 0)
    by_addr = {(v["addr"] & ~1): k for k, v in elf["funcs"].items()}
    src_fn = {}
    for f in model.functions.values():
        if f.is_defined:
            src_fn.setdefault(f.name, f)
    src_loops: dict[str, list] = {}
    for lp in model.loops.values():
        src_loops.setdefault(lp.function, []).append(lp)
    calls_by_fn: dict[str, list] = {}
    for c in model.calls:
        calls_by_fn.setdefault(c.caller, []).append(c)

    def _with_inlined(fid: str, seen: set) -> list:
        """Source loops of a function plus those of callees the compiler inlined (absent from the image),
        in source order with an inlined loop placed at its call site."""
        seen.add(fid)
        items = [((lp.line, 0), lp) for lp in src_loops.get(fid, [])]
        for c in calls_by_fn.get(fid, []):
            callee = model.functions.get(c.callee)
            if callee is None or not callee.is_defined or callee.name in elf["funcs"] or c.callee in seen:
                continue
            for k, lp in enumerate(_with_inlined(c.callee, seen)):
                items.append(((c.line, k + 1), lp))
        return [lp for _, lp in sorted(items, key=lambda x: x[0])]

    cfgs: dict[str, dict] = {}
    memo: dict[str, tuple[int, list]] = {}
    active: set[str] = set()

    def wcet(name: str) -> tuple[int, list]:
        if name in memo:
            return memo[name]
        if name in active:
            return 0, ["recursion"]
        if name not in elf["funcs"]:
            return 0, [f"{name}() not in the image"]
        active.add(name)
        try:
            cfg = cfgs.get(name) or analyse_function(elf, name, wait)
        except Exception as exc:          # unsupported instruction stream
            active.discard(name)
            memo[name] = (0, [f"disassembly failed: {exc}"])
            return memo[name]
        cfgs[name] = cfg
        notes = list(cfg["flags"])
        weights = {}
        for a, b in cfg["blocks"].items():
            w = b["cost"]
            for t in b["calls"] + ([b["tail"]] if b.get("tail") is not None else []):
                callee = by_addr.get((t or 0) & ~1)
                if callee is None:
                    notes.append("call to unknown address")
                    continue
                cw, cn = wcet(callee)
                w += cw
                notes += [f"{callee}(): {x}" for x in cn if not x.startswith(callee)][:2]
            weights[a] = w
        back = {(lp["latch"], lp["head"]) for lp in cfg["loops"]}
        sf = src_fn.get(name)
        sl = sorted(src_loops.get(sf.id, []) if sf else [], key=lambda lp: (lp.line, lp.id))
        if sf is not None and len(sl) != len(cfg["loops"]):
            sl = _with_inlined(sf.id, set())
        matched = len(sl) == len(cfg["loops"])
        bounds = []
        for k, lp in enumerate(cfg["loops"]):
            n = loop_iterations(sl[k]) if matched else None
            if matched and sl[k].infinite_literal:
                notes.append("endless loop (main loop): one pass counted")
                n = 1
            bounds.append(n)
        # innermost first: smaller bodies first
        for k in sorted(range(len(cfg["loops"])), key=lambda k: len(cfg["loops"][k]["body"])):
            lp = cfg["loops"][k]
            nodes = [a for a in cfg["order"] if a in lp["body"]]
            body = _longest(cfg, weights, nodes, lp["head"], back, lp["latch"]) or sum(weights[a] for a in nodes)
            n = bounds[k]
            if n is None:
                notes.append(f"loop at 0x{lp['head']:X} has no known bound: counted once")
                n = 1
            weights[lp["head"]] += body * max(n - 1, 0)
        total = _longest(cfg, weights, cfg["order"], cfg["start"], back)
        active.discard(name)
        memo[name] = (total, sorted(set(notes)))
        cfg["bounds"] = bounds
        cfg["matched"] = matched
        return memo[name]

    mhz = float(getattr(profile, "cpu_mhz", 0) or 0)
    rows = []
    for name, f in src_fn.items():
        if name not in elf["funcs"]:
            continue
        cyc, notes = wcet(name)
        cfg = cfgs.get(name, {})
        f.wcet_cycles = cyc
        rows.append({"function": f.id, "name": name, "file": f.file, "line": f.line, "cycles": cyc,
                     "us": round(cyc / mhz, 3) if mhz else None, "bytes": elf["funcs"][name]["size"],
                     "instructions": cfg.get("instructions", 0), "loops": len(cfg.get("loops", [])),
                     "bounds": cfg.get("bounds", []), "loops_matched": cfg.get("matched", True),
                     "estimate_us": None, "notes": notes,
                     "exact": not notes})
    t = model.meta.get("timing") or {}
    est = {r["function"]: r for r in t.get("functions", [])}
    for r in rows:
        e = est.get(r["function"])
        if e is not None:
            r["estimate_us"] = e.get("us")
    rows.sort(key=lambda r: -r["cycles"])
    arch = {EM_ARM: "ARM Thumb-2 (Cortex-M cycle table)", EM_X86_64: "x86-64 (generic in-order costs)",
            EM_AARCH64: "AArch64 (generic costs)"}[elf["machine"]]
    res = {"elf": str(elf_path), "arch": arch, "cpu_mhz": mhz, "wait_states": wait, "functions": rows}
    model.meta["wcet"] = res
    return res
