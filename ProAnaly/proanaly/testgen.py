"""Unit test skeletons with boundary values (Unity or GoogleTest).

For every source file one test file is written. It includes the .c file itself (white-box style, so static
functions can be tested) and has, for every function with parameters, one test per boundary value:
type limits (0, 1, max-1, max / min, -1, 0, max), the last valid and the first invalid index for parameters
used as an array index, buffer length and length + 1 for untrusted lengths, and NULL for pointers.
Every test calls the function and then stops with an "expected result" placeholder: the engineer writes
the expected value from the requirement (ISO 26262-6 9.4.3: boundary value analysis, Table 8 1c).
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional

from .model import ProjectModel

LIMITS = {(8, False): ["0u", "1u", "254u", "255u"], (16, False): ["0u", "1u", "65534u", "65535u"],
          (32, False): ["0u", "1u", "0xFFFFFFFEu", "0xFFFFFFFFu"], (64, False): ["0u", "0xFFFFFFFFFFFFFFFFu"],
          (8, True): ["-128", "-1", "0", "127"], (16, True): ["-32768", "-1", "0", "32767"],
          (32, True): ["(-2147483647 - 1)", "-1", "0", "2147483647"], (64, True): ["0", "-1"]}
MAX_TESTS_PER_FUNCTION = 10


def _ident(s: str) -> str:
    return re.sub(r"\W+", "_", s).strip("_") or "v"


def _pointee(t: str) -> str:
    t = t.strip()
    if t.endswith("*"):
        t = t[:-1].strip()
    t = re.sub(r"\bconst\b|\bvolatile\b", "", t).strip()
    return t or "void"


def _cases(model: ProjectModel, fn, taint: dict) -> list[dict]:
    """[{label, args:[c expressions], setup:[lines], note}]"""
    params = [model.variables.get(p) for p in fn.params]
    if not params or any(p is None for p in params):
        return []
    index_len: dict[str, int] = {}
    for e in model.events:
        if e.kind == "subscript" and e.function == fn.id and e.data.get("length"):
            for v in e.data.get("index_vars") or ([e.data["index_var"]] if e.data.get("index_var") else []):
                if v in fn.params:
                    index_len[v] = e.data["length"]
    objs, defaults = [], []
    for p in params:
        if p.is_pointer:
            pt = _pointee(p.type)
            if pt == "void" or pt.endswith("*"):
                objs.append((p.name, None))
                defaults.append(f"(void *){p.name}_buf" if pt == "void" else f"({p.type}){p.name}_buf")
            else:
                objs.append((p.name, pt))
                defaults.append(f"&{p.name}_obj")
        elif p.is_float:
            defaults.append("0.0f")
        else:
            defaults.append("0")
    cases = [{"label": "nominal", "args": list(defaults), "note": "all inputs zero / valid objects"}]
    for i, p in enumerate(params):
        vals: list[tuple[str, str]] = []
        if p.is_pointer:
            vals.append(("NULL", f"{p.name} is NULL: the function must not dereference it"))
        elif p.is_integer:
            if p.id in index_len:
                n = index_len[p.id]
                vals += [(f"{n - 1}u", f"last valid index of a {n}-element array"),
                         (f"{n}u", f"first invalid index ({n}): must be rejected")]
            if p.id in taint:
                vals.append((f"{'0xFFFFu' if p.int_bits >= 16 else '255u'}", "largest untrusted value"))
            lim = LIMITS.get((p.int_bits or 32, bool(p.is_signed)), [])
            if lim:
                vals += [(lim[0], f"smallest {p.type}"), (lim[-1], f"largest {p.type}")]
        seen = set()
        for v, note in vals:
            if v in seen:
                continue
            seen.add(v)
            args = list(defaults)
            args[i] = f"({p.type}){v}" if not p.is_pointer else "NULL"
            cases.append({"label": f"{p.name}_{_ident(v)}", "args": args, "note": note})
    for c in cases:
        c["objs"] = objs
    return cases[:MAX_TESTS_PER_FUNCTION]


def generate(model: ProjectModel, out_dir: str | Path, framework: str = "unity",
             only: Optional[list[str]] = None) -> list[Path]:
    from .taint import ensure
    from .config import Profile
    taint = ensure(model, Profile.from_dict(model.profile))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = []
    used: set[str] = set()
    by_file: dict[str, list] = {}
    for fn in model.functions.values():
        if fn.is_defined and fn.file in model.files and not model.files[fn.file].is_header and fn.name != "main" and not fn.is_isr:
            by_file.setdefault(fn.file, []).append(fn)
    for src, fns in sorted(by_file.items()):
        if only and src not in only:
            continue
        fns.sort(key=lambda f: f.line)
        rel_inc = os.path.relpath((Path(model.root) / src).resolve(), out.resolve()).replace(os.sep, "/")
        stem = _ident(Path(src).stem)
        tests = []
        for fn in fns:
            for c in _cases(model, fn, taint) or [{"label": "call", "args": [], "note": "no parameters"}]:
                tests.append((fn, c))
        if not tests:
            continue
        if stem in used:              # a/main.c and b/main.c: keep both test files
            stem = _ident(str(Path(src).with_suffix("")))
        used.add(stem)
        if framework == "gtest":
            text = _gtest(src, rel_inc, stem, tests)
            path = out / f"test_{stem}.cpp"
        else:
            text = _unity(src, rel_inc, stem, tests)
            path = out / f"test_{stem}.c"
        path.write_text(text, encoding="utf-8")
        files.append(path)
    return files


def _call(fn, c) -> list[str]:
    call = f"{fn.name}({', '.join(c['args'])})"
    rt = (fn.return_type or "void").strip()
    if rt == "void":
        return [f"{call};"]
    return [f"{rt} result = {call};", "(void)result;"]


def _unity(src, inc, stem, tests) -> str:
    lines = [f"/* Unit tests for {src}, generated by ProAnaly. Fill in the expected results. */",
             "#include <string.h>", '#include "unity.h"', f'#include "{inc}"', "",
             "void setUp(void) {}", "void tearDown(void) {}", ""]
    names = []
    for fn, c in tests:
        name = f"test_{fn.name}_{c['label']}"
        names.append(name)
        lines.append(f"/* {fn.name}(): {c['note']} */")
        lines.append(f"void {name}(void)")
        lines.append("{")
        lines += ["    " + d for d in _objects(fn, c)]
        lines += ["    " + s for s in _call(fn, c)]
        lines.append('    TEST_IGNORE_MESSAGE("TODO: assert the expected result from the requirement");')
        lines.append("}")
        lines.append("")
    lines.append("int main(void)")
    lines.append("{")
    lines.append("    UNITY_BEGIN();")
    lines += [f"    RUN_TEST({n});" for n in names]
    lines.append("    return UNITY_END();")
    lines.append("}")
    return "\n".join(lines) + "\n"


def _gtest(src, inc, stem, tests) -> str:
    lines = [f"// Unit tests for {src}, generated by ProAnaly. Fill in the expected results.",
             "#include <gtest/gtest.h>", "#include <cstring>", 'extern "C" {', f'#include "{inc}"', "}", ""]
    for fn, c in tests:
        lines.append(f"// {fn.name}(): {c['note']}")
        lines.append(f"TEST({_ident(stem)}, {fn.name}_{c['label']})")
        lines.append("{")
        lines += ["    " + d for d in _objects(fn, c)]
        lines += ["    " + s for s in _call(fn, c)]
        lines.append('    GTEST_SKIP() << "TODO: assert the expected result from the requirement";')
        lines.append("}")
        lines.append("")
    return "\n".join(lines) + "\n"


def _objects(fn, c) -> list[str]:
    """Local objects the arguments point to."""
    out = []
    for name, pt in c.get("objs", []):
        if pt is None:
            out.append(f"uint8 {name}_buf[64] = {{0}};")
        else:
            out.append(f"{pt} {name}_obj;")
            out.append(f"(void)memset(&{name}_obj, 0, sizeof({name}_obj));")
    return out
