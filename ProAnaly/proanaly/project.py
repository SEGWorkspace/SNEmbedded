"""Load pipeline: discover files, parse every translation unit, merge into one ProjectModel."""
from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Callable, Optional

from .config import Profile
from .frontend.clang_frontend import TUResult, parse_tu_job
from .loader import count_lines, discover
from .memory import compute_memory
from .model import STORAGE_EXTERN, FileInfo, ProjectModel

Progress = Callable[[int, int, str], None]


def load_project(root: str | Path, profile: Optional[Profile] = None, progress: Optional[Progress] = None,
                 workers: Optional[int] = None, exclude: Optional[list[str]] = None) -> ProjectModel:
    """Parse a whole project and build the model with memory figures (stages 1 to 4)."""
    profile = profile or Profile()
    src = discover(root, exclude)
    model = ProjectModel(root=str(src.root), profile=profile.to_dict())
    for p in src.sources + src.headers:
        rel = src.rel(p)
        if rel is None:
            continue
        total, code = count_lines(p)
        model.files[rel] = FileInfo(path=rel, is_header=p.suffix == ".h", lines=total, code_lines=code)
    model.meta["compile_db"] = str(src.compile_db) if src.compile_db else ""

    inc = [str(d) for d in src.include_dirs]
    jobs = [(str(p), str(src.root), profile.to_dict(), inc, src.compile_args.get(str(p.resolve()), []))
            for p in src.sources]
    results: list[TUResult] = []
    n = len(jobs)
    if progress:
        progress(0, n, "Parsing")
    workers = workers if workers is not None else min(os.cpu_count() or 1, 8)
    if n <= 2 or workers <= 1:
        for i, job in enumerate(jobs):
            results.append(parse_tu_job(job))
            if progress:
                progress(i + 1, n, src.rel(job[0]) or job[0])
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            for i, res in enumerate(pool.map(parse_tu_job, jobs, chunksize=1)):
                results.append(res)
                if progress:
                    progress(i + 1, n, res.file)
    merge(model, results)
    finalize(model, profile)
    compute_memory(model, profile)
    post_load(model, profile)
    return model


def post_load(model: ProjectModel, profile: Profile) -> None:
    """Stages that depend on memory figures: RTOS tasks, AUTOSAR interfaces, timing estimate."""
    from . import arxml, asil, busdb, rtos, timing, trace
    busdb.load(model, model.meta.get("dbc_files") or None, model.meta.get("svd_files") or None)
    asil.load(model, model.meta.get("asil_config") or None, model.meta.get("ld_script") or None)
    trace.load(model, profile, model.meta.get("requirements_file") or None)
    rtos.detect(model, profile)
    arxml.load(model)
    timing.compute_timing(model, profile)


def apply_inputs(model: ProjectModel, profile: Profile, asil_config: Optional[str] = None,
                 ld_script: Optional[str] = None, dbc: Optional[list[str]] = None, svd: Optional[list[str]] = None,
                 requirements: Optional[str] = None) -> None:
    """Use explicitly chosen ASIL / linker / DBC / SVD / requirement files instead of the ones found."""
    from . import asil, busdb, trace
    if asil_config or ld_script:
        model.meta["asil_config"] = asil_config or model.meta.get("asil_config", "")
        model.meta["ld_script"] = ld_script or model.meta.get("ld_script", "")
        asil.load(model, model.meta["asil_config"] or None, model.meta["ld_script"] or None)
    if dbc or svd:
        model.meta["dbc_files"] = dbc or model.meta.get("dbc_files") or []
        model.meta["svd_files"] = svd or model.meta.get("svd_files") or []
        busdb.load(model, model.meta["dbc_files"] or None, model.meta["svd_files"] or None)
    if requirements:
        model.meta["requirements_file"] = requirements
        trace.load(model, profile, requirements)


def merge(model: ProjectModel, results: list[TUResult]) -> None:
    walked: set[str] = set()
    seen_file_events: set = set()
    seen_structs: set = set()
    for res in results:
        if res.fatal:
            fi = model.files.get(res.file)
            if fi:
                fi.diagnostics.append(res.fatal)
                fi.errors += 1
            continue
        if res.file in model.files:
            model.files[res.file].parsed = True
        for f, diags in res.diagnostics.items():
            fi = model.files.get(f)
            if fi is None:
                fi = model.files.get(res.file)
            if fi is not None:
                for d in diags:
                    if d not in fi.diagnostics:
                        fi.diagnostics.append(d)
                fi.errors = len(fi.diagnostics)
        for f, incs in res.includes.items():
            fi = model.files.get(f)
            if fi is not None:
                for i in incs:
                    if i not in fi.includes:
                        fi.includes.append(i)
        # header-defined bodies (static inline) are walked by several TUs: keep the first walk only
        skip = {fid for fid in res.bodies if fid in walked}
        walked |= res.bodies
        for vid, v in res.variables.items():
            old = model.variables.get(vid)
            if old is None:
                model.variables[vid] = v
            elif old.storage == STORAGE_EXTERN and v.storage != STORAGE_EXTERN:
                v.in_header = v.in_header or old.in_header
                model.variables[vid] = v
            else:
                old.in_header = old.in_header or v.in_header
        for fid, fn in res.functions.items():
            old = model.functions.get(fid)
            if old is None or (not old.is_defined and fn.is_defined):
                if old is not None:
                    fn.in_header = fn.in_header or old.in_header
                    fn.is_isr = fn.is_isr or old.is_isr
                model.functions[fid] = fn
            else:
                old.in_header = old.in_header or fn.in_header
                old.is_isr = old.is_isr or fn.is_isr
        for mid, m in res.macros.items():
            model.macros.setdefault(mid, m)
        for a in res.accesses:
            if a.function in skip:
                continue
            model.accesses.append(a)
        model.calls += [c for c in res.calls if c.caller not in skip]
        for lid, lp in res.loops.items():
            if lp.function not in skip:
                model.loops[lid] = lp
        for st in res.structs:
            k = (st["file"], st["line"], st["name"])
            if k not in seen_structs:
                seen_structs.add(k)
                model.meta.setdefault("structs", []).append(st)
        for e in res.events:
            if e.function in skip:
                continue
            if e.function is None:          # file-scope facts from headers are seen by every TU
                k = (e.kind, e.file, e.line, e.col)
                if k in seen_file_events:
                    continue
                seen_file_events.add(k)
            model.events.append(e)
    # file-scope accesses from headers seen by several TUs are duplicated: de-duplicate
    seen = set()
    uniq = []
    for a in model.accesses:
        key = (a.symbol, a.kind, a.function, a.file, a.offset, a.indirect)
        if key in seen:
            continue
        seen.add(key)
        uniq.append(a)
    model.accesses = uniq
    model.invalidate_indexes()


def finalize(model: ProjectModel, profile: Profile) -> None:
    for m in model.macros.values():
        m.expansions = 0
    for a in model.accesses:
        if a.kind == "EXPANDS" and a.symbol in model.macros:
            model.macros[a.symbol].expansions += 1
    # call edges whose callee is only known by declaration keep a stub function entry
    for c in model.calls:
        if c.callee not in model.functions:
            from .model import Function
            model.functions[c.callee] = Function(id=c.callee, name=c.callee.split("@")[-1], file="<external>",
                                                 line=0, is_defined=False)
    for fn in model.functions.values():
        fn.is_entry = fn.name in profile.entry_points
        if profile.is_isr(fn.name):
            fn.is_isr = True
