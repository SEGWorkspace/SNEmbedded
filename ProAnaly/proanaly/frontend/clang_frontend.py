"""libclang front end.

Parses one translation unit and extracts variables, functions, macros, the read/write access graph,
call edges, loops and the statement-level events the safety rules need. Results are plain dataclasses
so they can be returned from worker processes and merged into one ProjectModel.
"""
from __future__ import annotations

import ctypes
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import clang.cindex as ci

from ..model import (ADDRESS_OF, CALL, EXPANDS, READ, READ_WRITE, STORAGE_EXTERN, STORAGE_FILE_STATIC,
                     STORAGE_GLOBAL, STORAGE_LOCAL, STORAGE_LOCAL_STATIC, STORAGE_PARAM, WRITE, Access, CallEdge,
                     Event, Function, Loop, Macro, Variable)

_MISSING = re.compile(r"'([^']+)' file not found")
FALLBACK_INCLUDE = str(Path(__file__).resolve().parent / "fallback_include")
K = ci.CursorKind
TK = ci.TypeKind

# ---- libclang C functions the Python binding does not wrap ------------------------------------------------
_lib = None


def _clib():
    global _lib
    if _lib is None:
        lib = ci.conf.lib
        lib.clang_getCursorBinaryOperatorKind.argtypes = [ci.Cursor]
        lib.clang_getCursorBinaryOperatorKind.restype = ctypes.c_int
        lib.clang_getCursorUnaryOperatorKind.argtypes = [ci.Cursor]
        lib.clang_getCursorUnaryOperatorKind.restype = ctypes.c_int
        lib.clang_Cursor_Evaluate.argtypes = [ci.Cursor]
        lib.clang_Cursor_Evaluate.restype = ctypes.c_void_p
        lib.clang_EvalResult_getKind.argtypes = [ctypes.c_void_p]
        lib.clang_EvalResult_getKind.restype = ctypes.c_int
        lib.clang_EvalResult_isUnsignedInt.argtypes = [ctypes.c_void_p]
        lib.clang_EvalResult_isUnsignedInt.restype = ctypes.c_uint
        lib.clang_EvalResult_getAsLongLong.argtypes = [ctypes.c_void_p]
        lib.clang_EvalResult_getAsLongLong.restype = ctypes.c_longlong
        lib.clang_EvalResult_getAsUnsigned.argtypes = [ctypes.c_void_p]
        lib.clang_EvalResult_getAsUnsigned.restype = ctypes.c_ulonglong
        lib.clang_EvalResult_dispose.argtypes = [ctypes.c_void_p]
        _lib = lib
    return _lib


BOP = {3: "*", 4: "/", 5: "%", 6: "+", 7: "-", 8: "<<", 9: ">>", 11: "<", 12: ">", 13: "<=", 14: ">=",
       15: "==", 16: "!=", 17: "&", 18: "^", 19: "|", 20: "&&", 21: "||", 22: "=", 23: "*=", 24: "/=",
       25: "%=", 26: "+=", 27: "-=", 28: "<<=", 29: ">>=", 30: "&=", 31: "^=", 32: "|=", 33: ","}
UOP = {1: "x++", 2: "x--", 3: "++x", 4: "--x", 5: "&", 6: "*", 7: "+", 8: "-", 9: "~", 10: "!"}
COMPARE = {"<", ">", "<=", ">=", "==", "!="}
FLIP = {"<": ">", ">": "<", "<=": ">=", ">=": "<=", "==": "==", "!=": "!="}

COPY_FUNCS = {"memcpy": (0, 1, 2), "memmove": (0, 1, 2), "memset": (0, None, 2), "strncpy": (0, 1, 2),
              "memcpy_s": (0, 2, 3), "strcpy": (0, 1, None), "strcat": (0, 1, None), "strncat": (0, 1, 2),
              "sprintf": (0, None, None), "snprintf": (0, None, 1), "vsnprintf": (0, None, 1)}
HEAP_FUNCS = {"malloc", "calloc", "realloc", "free", "aligned_alloc"}
EXIT_FUNCS = {"exit", "abort", "_Exit", "quick_exit"}


def bop(c) -> str:
    return BOP.get(_clib().clang_getCursorBinaryOperatorKind(c), "?")


def uop(c) -> str:
    return UOP.get(_clib().clang_getCursorUnaryOperatorKind(c), "?")


def evaluate(c) -> Optional[int]:
    """Integer value of a constant expression, or None."""
    if c is None:
        return None
    lib = _clib()
    try:
        r = lib.clang_Cursor_Evaluate(c)
    except Exception:          # pragma: no cover - defensive
        return None
    if not r:
        return None
    try:
        if lib.clang_EvalResult_getKind(r) != 1:
            return None
        if lib.clang_EvalResult_isUnsignedInt(r):
            return int(lib.clang_EvalResult_getAsUnsigned(r))
        return int(lib.clang_EvalResult_getAsLongLong(r))
    finally:
        lib.clang_EvalResult_dispose(r)


def children(c) -> list:
    return list(c.get_children())


def strip(c):
    """Remove parentheses and implicit casts (UNEXPOSED_EXPR wrappers)."""
    while c is not None and c.kind in (K.PAREN_EXPR, K.UNEXPOSED_EXPR):
        ch = [x for x in c.get_children()]
        if len(ch) != 1:
            break
        c = ch[0]
    return c


def strip_casts(c):
    """Remove parentheses, implicit and explicit casts."""
    while c is not None and c.kind in (K.PAREN_EXPR, K.UNEXPOSED_EXPR, K.CSTYLE_CAST_EXPR):
        ch = [x for x in c.get_children() if x.kind != K.TYPE_REF and not x.kind.is_reference()]
        ch = [x for x in ch if x.kind.is_expression()]
        if len(ch) != 1:
            break
        c = ch[0]
    return c


_FLOAT_KINDS = {getattr(TK, n) for n in ("FLOAT", "DOUBLE", "LONGDOUBLE", "HALF", "FLOAT16", "FLOAT128")
                if hasattr(TK, n)}


def int_info(t) -> tuple[bool, bool, int, bool]:
    """(is_integer, is_signed, bits, is_float) for a type."""
    t = t.get_canonical()
    k = t.kind
    signed = {TK.CHAR_S, TK.SCHAR, TK.SHORT, TK.INT, TK.LONG, TK.LONGLONG, TK.INT128, TK.WCHAR}
    unsigned = {TK.CHAR_U, TK.UCHAR, TK.USHORT, TK.UINT, TK.ULONG, TK.ULONGLONG, TK.UINT128, TK.BOOL,
                TK.CHAR16, TK.CHAR32}
    if k in signed or k in unsigned:
        size = t.get_size()
        return True, k in signed, max(size, 0) * 8 if k != TK.BOOL else 1, False
    if k == TK.ENUM:
        return True, True, max(t.get_size(), 0) * 8, False
    if k in _FLOAT_KINDS:
        return False, True, max(t.get_size(), 0) * 8, True
    return False, False, 0, False


def array_len(t) -> Optional[int]:
    t = t.get_canonical()
    if t.kind == TK.CONSTANTARRAY:
        n = t.get_array_size()
        return n if n >= 0 else None
    return None


def type_size(t) -> int:
    try:
        s = t.get_size()
    except Exception:          # pragma: no cover
        return 0
    return s if s > 0 else 0


def type_align(t) -> int:
    try:
        a = t.get_align()
    except Exception:          # pragma: no cover
        return 0
    return a if a > 0 else 0


def is_const_type(t) -> bool:
    if t.is_const_qualified() or t.get_canonical().is_const_qualified():
        return True
    for cand in (t, t.get_canonical()):
        while cand.kind in (TK.CONSTANTARRAY, TK.INCOMPLETEARRAY, TK.ELABORATED, TK.TYPEDEF):
            if cand.is_const_qualified():
                return True
            if cand.kind in (TK.ELABORATED, TK.TYPEDEF):
                cand = cand.get_canonical()
                continue
            cand = cand.element_type
        if cand.is_const_qualified():
            return True
    return False


def is_volatile_type(t) -> bool:
    if t.is_volatile_qualified() or t.get_canonical().is_volatile_qualified():
        return True
    cand = t.get_canonical()
    while cand.kind in (TK.CONSTANTARRAY, TK.INCOMPLETEARRAY):
        cand = cand.element_type
        if cand.is_volatile_qualified() or cand.get_canonical().is_volatile_qualified():
            return True
    return False


def initializer(decl):
    """The initialiser expression of a VAR_DECL (not an array-size expression), or None."""
    eq = None
    depth = 0
    try:
        for t in decl.get_tokens():
            s = t.spelling
            if s in ("[", "("):
                depth += 1
            elif s in ("]", ")"):
                depth -= 1
            elif s == "=" and depth == 0:
                eq = t.extent.start.offset
                break
    except Exception:          # pragma: no cover
        return None
    if eq is None:
        return None
    init = None
    for ch in decl.get_children():
        if (ch.kind.is_expression() or ch.kind == K.INIT_LIST_EXPR) and ch.extent.start.offset > eq:
            init = ch
    if init is None:
        # initialiser written through a macro: the expansion location is the macro use, after '='
        for ch in decl.get_children():
            if ch.kind.is_expression() or ch.kind == K.INIT_LIST_EXPR:
                init = ch
    return init


def text_of(c, limit: int = 160) -> str:
    try:
        toks = [t.spelling for t in c.get_tokens()]
    except Exception:          # pragma: no cover
        return ""
    s = ""
    for t in toks:
        if s and (t[:1].isalnum() or t[:1] == "_") and (s[-1:].isalnum() or s[-1:] == "_"):
            s += " "
        s += t
        if len(s) > limit:
            return s[:limit] + "..."
    return s


@dataclass
class TUResult:
    file: str
    variables: dict[str, Variable] = field(default_factory=dict)
    functions: dict[str, Function] = field(default_factory=dict)
    macros: dict[str, Macro] = field(default_factory=dict)
    accesses: list[Access] = field(default_factory=list)
    calls: list[CallEdge] = field(default_factory=list)
    loops: dict[str, Loop] = field(default_factory=dict)
    events: list[Event] = field(default_factory=list)
    diagnostics: dict[str, list[str]] = field(default_factory=dict)
    errors: dict[str, int] = field(default_factory=dict)
    includes: dict[str, list[str]] = field(default_factory=dict)
    bodies: set = field(default_factory=set)       # function ids whose body was walked here
    fatal: str = ""


@dataclass
class _FnCtx:
    fn: Function
    cond_stack: list = field(default_factory=list)
    loop_stack: list = field(default_factory=list)
    break_stack: list = field(default_factory=list)      # loop ids or "switch"
    cond_reads: set = field(default_factory=set)         # var ids tested in conditions so far
    in_cond: int = 0


class Extractor:
    def __init__(self, tu: ci.TranslationUnit, rel, profile):
        self.tu = tu
        self.rel = rel                 # callable: path -> project relative path or None
        self.profile = profile
        self.res = TUResult(file=rel(tu.spelling) or tu.spelling)
        self.ctx: Optional[_FnCtx] = None
        self._uid = 0
        self._rel_cache: dict[str, Optional[str]] = {}
        self._fn_extents: list[tuple[str, int, int, str]] = []   # file, start, end, fn id
        self._foreign: dict[str, list[tuple[int, int]]] = {}
        self._foreign_loops: set[str] = set()

    # ---- helpers -----------------------------------------------------------------------------------------
    def relf(self, c) -> Optional[str]:
        f = c.location.file
        if f is None:
            return None
        name = f.name
        if name not in self._rel_cache:
            self._rel_cache[name] = self.rel(name)
        return self._rel_cache[name]

    def uid(self, prefix: str) -> str:
        self._uid += 1
        return f"{prefix}:{self.res.file}:{self._uid}"

    @staticmethod
    def var_id(c) -> str:
        usr = c.get_usr()
        if usr:
            return usr
        loc = c.location
        return f"v:{loc.file.name if loc.file else '?'}:{loc.line}:{c.spelling}"

    # ---- entry -----------------------------------------------------------------------------------------
    def _collect_foreign_macros(self) -> None:
        """Offsets of macro uses whose definition lives outside the project (system/SDK headers): code
        expanded from them is not the project's own and is not reported."""
        self._foreign: dict[str, list[tuple[int, int]]] = {}
        for c in self.tu.cursor.get_children():
            if c.kind != K.MACRO_INSTANTIATION:
                continue
            f = self.relf(c)
            if f is None:
                continue
            ref = c.referenced
            if ref is not None and ref.location.file is not None and self.relf(ref) is not None:
                continue
            self._foreign.setdefault(f, []).append((c.extent.start.offset, c.extent.end.offset))

    def foreign(self, c) -> bool:
        f = self.relf(c)
        if not f or f not in self._foreign:
            return False
        off = c.location.offset
        return any(s <= off <= e for s, e in self._foreign[f])

    def run(self) -> TUResult:
        self._diagnostics()
        self._collect_foreign_macros()
        for c in self.tu.cursor.get_children():
            f = self.relf(c)
            if c.kind == K.INCLUSION_DIRECTIVE:
                if f:
                    try:
                        inc = c.get_included_file()
                    except AssertionError:          # header not found
                        inc = None
                    target = self.rel(inc.name) if inc else None
                    self.res.includes.setdefault(f, []).append(target or c.spelling)
                continue
            if f is None:
                continue
            if c.kind == K.MACRO_DEFINITION:
                self._macro_def(c, f)
            elif c.kind == K.MACRO_INSTANTIATION:
                continue        # handled after functions are known
            elif c.kind == K.VAR_DECL:
                self._file_var(c, f)
            elif c.kind == K.FUNCTION_DECL:
                self._function(c, f)
        self._macro_uses()
        for lid in self._foreign_loops:
            self.res.loops.pop(lid, None)
        return self.res

    def _diagnostics(self) -> None:
        for d in self.tu.diagnostics:
            if d.severity < ci.Diagnostic.Error:
                continue
            f = self.rel(d.location.file.name) if d.location.file else self.res.file
            key = f or self.res.file
            self.res.diagnostics.setdefault(key, []).append(f"{d.location.line}: {d.spelling}")
            self.res.errors[key] = self.res.errors.get(key, 0) + 1

    # ---- macros -----------------------------------------------------------------------------------------
    def _macro_def(self, c, f: str) -> None:
        toks = list(c.get_tokens())
        if not toks:
            return
        func_like = len(toks) > 1 and toks[1].spelling == "(" and \
            toks[1].extent.start.offset == toks[0].extent.end.offset
        params, body = "", toks[1:]
        if func_like:
            depth, i = 0, 1
            for i in range(1, len(toks)):
                if toks[i].spelling == "(":
                    depth += 1
                elif toks[i].spelling == ")":
                    depth -= 1
                    if depth == 0:
                        break
            params = "".join(t.spelling for t in toks[1:i + 1])
            body = toks[i + 1:]
        value = " ".join(t.spelling for t in body)
        mid = c.get_usr() or f"m:{f}:{c.location.line}:{c.spelling}"
        self.res.macros[mid] = Macro(id=mid, name=c.spelling, file=f, line=c.location.line,
                                     function_like=func_like, params=params, value=value[:300])

    def _macro_uses(self) -> None:
        by_file: dict[str, list] = {}
        for (fl, s, e, fid) in self._fn_extents:
            by_file.setdefault(fl, []).append((s, e, fid))
        for c in self.tu.cursor.get_children():
            if c.kind != K.MACRO_INSTANTIATION:
                continue
            f = self.relf(c)
            if f is None:
                continue
            ref = c.referenced
            if ref is not None and ref.location.file is not None:
                mf = self.relf(ref)
                if mf is None:
                    continue           # macro from a system header
                mid = ref.get_usr() or f"m:{mf}:{ref.location.line}:{ref.spelling}"
            else:
                continue
            off = c.location.offset
            fid = None
            for s, e, cand in by_file.get(f, []):
                if s <= off <= e:
                    fid = cand
                    break
            self.res.accesses.append(Access(symbol=mid, kind=EXPANDS, function=fid, file=f,
                                            line=c.location.line, col=c.location.column, offset=off))
            if fid and self.profile.is_critical_enter(c.spelling):
                self.res.functions[fid].has_critical_section = True

    # ---- variables ----------------------------------------------------------------------------------------
    def _make_var(self, c, f: str, storage: str, fn: Optional[str]) -> Variable:
        t = c.type
        is_int, signed, bits, is_float = int_info(t)
        canon = t.get_canonical()
        init = initializer(c)
        zero = False
        init_text = ""
        if init is not None:
            init_text = text_of(init, 80)
            zero = self._is_zero_init(init)
        v = Variable(
            id=self.var_id(c), name=c.spelling, storage=storage, type=t.spelling, file=f,
            line=c.location.line, size=type_size(t), align=type_align(t), is_const=is_const_type(t),
            is_volatile=is_volatile_type(t), is_pointer=canon.kind == TK.POINTER,
            is_array=canon.kind in (TK.CONSTANTARRAY, TK.INCOMPLETEARRAY, TK.VARIABLEARRAY),
            array_len=array_len(t), is_integer=is_int, is_signed=signed, int_bits=bits, is_float=is_float,
            initialized=init is not None, zero_init=zero, init_text=init_text, function=fn,
            in_header=f.endswith(".h"))
        return v

    def _is_zero_init(self, init) -> bool:
        if init.kind == K.INIT_LIST_EXPR:
            return all(self._is_zero_init(ch) for ch in init.get_children())
        val = evaluate(init)
        if val is None:
            val = evaluate(strip_casts(init))
        return val == 0

    def _file_var(self, c, f: str) -> None:
        sc = c.storage_class
        if sc == ci.StorageClass.STATIC:
            storage = STORAGE_FILE_STATIC
        elif sc == ci.StorageClass.EXTERN and not c.is_definition():
            storage = STORAGE_EXTERN
        else:
            storage = STORAGE_GLOBAL
        v = self._make_var(c, f, storage, None)
        old = self.res.variables.get(v.id)
        if old is None:
            self.res.variables[v.id] = v
        elif storage != STORAGE_EXTERN:
            v.in_header = old.in_header or v.in_header
            self.res.variables[v.id] = v
        else:
            old.in_header = old.in_header or v.in_header
        # initialiser reads (e.g. pointer tables referencing functions)
        init = initializer(c)
        if init is not None:
            self.expr(init, READ)

    # ---- functions --------------------------------------------------------------------------------------
    def _function(self, c, f: str) -> None:
        fid = c.get_usr() or f"f:{f}:{c.spelling}"
        body = next((ch for ch in c.get_children() if ch.kind == K.COMPOUND_STMT), None)
        existing = self.res.functions.get(fid)
        fn = existing or Function(id=fid, name=c.spelling, file=f, line=c.location.line)
        fn.is_static = c.storage_class == ci.StorageClass.STATIC
        fn.in_header = fn.in_header or f.endswith(".h")
        if not fn.signature:
            fn.signature = f"{c.result_type.spelling} {c.displayname}"
            fn.return_type = c.result_type.spelling
        fn.is_isr = fn.is_isr or self.profile.is_isr(c.spelling) or self._has_interrupt_attr(c)
        fn.is_entry = c.spelling in self.profile.entry_points
        if body is None:
            fn.is_defined = existing.is_defined if existing else False
            self.res.functions[fid] = fn
            return
        fn.is_defined = True
        fn.file, fn.line = f, c.location.line
        fn.end_line = c.extent.end.line
        fn.loc = fn.end_line - fn.line + 1
        fn.params, fn.locals = [], []
        fn.complexity, fn.statements = 1, 0
        self.res.functions[fid] = fn
        self.res.bodies.add(fid)
        self._fn_extents.append((f, c.extent.start.offset, c.extent.end.offset, fid))
        self.ctx = _FnCtx(fn=fn)
        for p in c.get_arguments():
            if not p.spelling:
                continue
            pv = self._make_var(p, f, STORAGE_PARAM, fid)
            self.res.variables[pv.id] = pv
            fn.params.append(pv.id)
        self.stmt(body)
        self.ctx = None

    def _has_interrupt_attr(self, c) -> bool:
        try:
            toks = []
            for t in c.get_tokens():
                if t.spelling in ("{", ";"):
                    break
                toks.append(t.spelling)
        except Exception:          # pragma: no cover
            return False
        joined = " ".join(toks)
        return "interrupt" in joined or "__irq" in joined or joined.startswith("ISR (")

    # ---- recording -----------------------------------------------------------------------------------------
    def record(self, ref, kind: str, at, indirect: bool = False) -> None:
        f = self.relf(at)
        if f is None:
            return
        ctx = self.ctx
        if ref.kind in (K.VAR_DECL, K.PARM_DECL):
            sid = self.var_id(ref)
            if self.relf(ref) is None:
                return         # e.g. stdout from a system header
        elif ref.kind == K.FUNCTION_DECL:
            sid = ref.get_usr() or f"f:{ref.spelling}"
        else:
            return
        loc = at.location
        a = Access(symbol=sid, kind=kind, function=ctx.fn.id if ctx else None, file=f, line=loc.line,
                   col=loc.column, offset=loc.offset,
                   cond_path=tuple(ctx.cond_stack) if ctx else (),
                   loops=tuple(ctx.loop_stack) if ctx else (), indirect=indirect)
        self.res.accesses.append(a)
        if ctx is not None:
            if kind in (WRITE, READ_WRITE) and not indirect:
                for lid in ctx.loop_stack:
                    lp = self.res.loops[lid]
                    if lp.counter == sid:
                        lp.counter_written_in_body.append(loc.line)

    def event(self, kind: str, at, **data) -> None:
        f = self.relf(at)
        if f is None or self.foreign(at):
            return
        ctx = self.ctx
        self.res.events.append(Event(kind=kind, function=ctx.fn.id if ctx else None, file=f,
                                     line=at.location.line, col=at.location.column,
                                     loops=tuple(ctx.loop_stack) if ctx else (),
                                     cond_path=tuple(ctx.cond_stack) if ctx else (),
                                     data=data, text=text_of(at)))

    # ---- statements ----------------------------------------------------------------------------------------
    def stmt(self, c) -> None:
        k = c.kind
        ctx = self.ctx
        if k == K.COMPOUND_STMT:
            for ch in c.get_children():
                if ctx:
                    ctx.fn.statements += 1
                self.stmt(ch)
        elif k == K.DECL_STMT:
            for ch in c.get_children():
                if ch.kind == K.VAR_DECL:
                    self._local_var(ch)
        elif k == K.IF_STMT:
            self._if(c)
        elif k == K.FOR_STMT:
            self._for(c)
        elif k == K.WHILE_STMT:
            self._while(c)
        elif k == K.DO_STMT:
            self._do(c)
        elif k == K.SWITCH_STMT:
            self._switch(c)
        elif k in (K.CASE_STMT, K.DEFAULT_STMT):
            ch = children(c)
            if k == K.CASE_STMT:
                if ctx:
                    ctx.fn.complexity += 1
                ch = ch[1:]          # first child is the constant case value
            for sub in ch:
                self.stmt(sub)
        elif k == K.BREAK_STMT:
            if ctx and ctx.break_stack and ctx.break_stack[-1] != "switch":
                self.res.loops[ctx.break_stack[-1]].has_exit = True
        elif k == K.RETURN_STMT:
            if ctx:
                for lid in ctx.loop_stack:
                    self.res.loops[lid].has_exit = True
            for ch in c.get_children():
                self._check_local_escape(ch, c, "return")
                self.expr(ch, READ)
        elif k == K.GOTO_STMT:
            self.event("goto", c, label=c.spelling)
            if ctx:
                for lid in ctx.loop_stack:
                    self.res.loops[lid].has_exit = True
        elif k == K.LABEL_STMT:
            for ch in c.get_children():
                self.stmt(ch)
        elif k == K.NULL_STMT:
            pass
        elif k.is_expression():
            self.expr(c, READ)
        else:
            for ch in c.get_children():
                if ch.kind.is_expression():
                    self.expr(ch, READ)
                else:
                    self.stmt(ch)

    def _body(self, c, cond_id: Optional[str]) -> None:
        ctx = self.ctx
        if cond_id and ctx:
            ctx.cond_stack.append(cond_id)
        try:
            self.stmt(c)
        finally:
            if cond_id and ctx:
                ctx.cond_stack.pop()

    def _zero_checks(self, c) -> None:
        """Remember variables the condition compares against zero (or tests for truth)."""
        ctx = self.ctx
        if ctx is None or c is None:
            return
        e = strip(c)
        if e is None:
            return
        rv = self._ref_var(e)
        if rv is not None:
            ctx.cond_reads.add(self.var_id(rv))
            return
        if e.kind == K.UNARY_OPERATOR and uop(e) == "!":
            self._zero_checks(children(e)[0])
        elif e.kind == K.BINARY_OPERATOR:
            op = bop(e)
            ch = children(e)
            if len(ch) != 2:
                return
            if op in ("&&", "||"):
                self._zero_checks(ch[0])
                self._zero_checks(ch[1])
            elif op in COMPARE:
                for a, b in ((ch[0], ch[1]), (ch[1], ch[0])):
                    v = self._ref_var(a)
                    val = evaluate(b)
                    if v is not None and val is not None and val in (0, 1):
                        ctx.cond_reads.add(self.var_id(v))

    def _cond(self, c) -> None:
        ctx = self.ctx
        self._zero_checks(c)
        if ctx:
            ctx.in_cond += 1
        try:
            if c.kind == K.DECL_STMT:
                self.stmt(c)
            else:
                self.expr(c, READ)
        finally:
            if ctx:
                ctx.in_cond -= 1

    def _if(self, c) -> None:
        ch = children(c)
        if not ch:
            return
        if self.ctx:
            self.ctx.fn.complexity += 1
        cond, rest = ch[0], ch[1:]
        self._cond(cond)
        cid = self.uid("if")
        for i, br in enumerate(rest):
            if br.kind != K.COMPOUND_STMT and not (i == 1 and br.kind == K.IF_STMT):
                self.event("missing_braces", br, construct="else" if i == 1 else "if")
            self._body(br, f"{cid}:{'else' if i else 'then'}")

    def _switch(self, c) -> None:
        ch = children(c)
        if not ch:
            return
        cond, body = ch[0], ch[-1]
        self._cond(cond)
        has_default = self._find_default(body)
        if not has_default:
            self.event("switch_no_default", c)
        ctx = self.ctx
        if ctx:
            ctx.break_stack.append("switch")
        try:
            self._body(body, self.uid("switch"))
        finally:
            if ctx:
                ctx.break_stack.pop()

    def _find_default(self, c) -> bool:
        for ch in c.get_children():
            if ch.kind == K.DEFAULT_STMT:
                return True
            if ch.kind == K.SWITCH_STMT:
                continue
            if ch.kind.is_statement() and self._find_default(ch):
                return True
        return False

    # ---- loops ----------------------------------------------------------------------------------------------
    def _new_loop(self, c, kind: str) -> Loop:
        ctx = self.ctx
        lp = Loop(id=self.uid("loop"), function=ctx.fn.id if ctx else "", kind=kind,
                  file=self.relf(c) or "", line=c.location.line, end_line=c.extent.end.line,
                  parent=ctx.loop_stack[-1] if ctx and ctx.loop_stack else None)
        self.res.loops[lp.id] = lp
        if self.foreign(c):
            self._foreign_loops.add(lp.id)
        elif ctx:
            ctx.fn.complexity += 1
        return lp

    def _loop_body(self, lp: Loop, body) -> None:
        ctx = self.ctx
        if ctx is None:
            self.stmt(body)
            return
        ctx.loop_stack.append(lp.id)
        ctx.break_stack.append(lp.id)
        ctx.cond_stack.append(lp.id)
        try:
            self.stmt(body)
        finally:
            ctx.loop_stack.pop()
            ctx.break_stack.pop()
            ctx.cond_stack.pop()

    def _for_parts(self, c):
        """Split FOR_STMT children into init, cond, inc, body using the semicolons in the header."""
        ch = children(c)
        body = ch[-1] if ch else None
        header = ch[:-1]
        semis = []
        depth = 0
        for t in c.get_tokens():
            s = t.spelling
            if s == "(":
                depth += 1
            elif s == ")":
                depth -= 1
                if depth == 0:
                    break
            elif s == ";" and depth == 1:
                semis.append(t.extent.start.offset)
        init = cond = inc = None
        if len(semis) >= 2:
            for h in header:
                off = h.extent.start.offset
                if off < semis[0]:
                    init = h
                elif off < semis[1]:
                    cond = h
                else:
                    inc = h
        return init, cond, inc, body

    def _for(self, c) -> None:
        init, cond, inc, body = self._for_parts(c)
        lp = self._new_loop(c, "for")
        if init is not None:
            self.stmt(init) if init.kind == K.DECL_STMT else self.expr(init, READ)
        if cond is not None:
            self._cond(cond)
        else:
            lp.infinite_literal = True
        if inc is not None:
            self.expr(inc, READ)
        lp.cond_text = text_of(cond) if cond is not None else ""
        self._analyse_loop_header(lp, init, cond, inc)
        if body is not None:
            self._loop_body(lp, body)

    def _while(self, c) -> None:
        ch = children(c)
        cond, body = ch[0], ch[-1]
        lp = self._new_loop(c, "while")
        self._cond(cond)
        lp.cond_text = text_of(cond)
        v = evaluate(strip(cond))
        if v is not None and v != 0:
            lp.infinite_literal = True
        lp.cond_vars = self._vars_in(cond)
        lp.cond_changes = self._has_side_effect(cond)
        self._analyse_loop_header(lp, None, cond, None)
        self._loop_body(lp, body)

    def _do(self, c) -> None:
        ch = children(c)
        body, cond = ch[0], ch[-1]
        lp = self._new_loop(c, "do")
        self._loop_body(lp, body)
        self._cond(cond)
        lp.cond_text = text_of(cond)
        v = evaluate(strip(cond))
        if v is not None and v != 0:
            lp.infinite_literal = True
        lp.cond_vars = self._vars_in(cond)
        lp.cond_changes = self._has_side_effect(cond)

    def _has_side_effect(self, c) -> bool:
        for d in c.walk_preorder():
            if d.kind == K.CALL_EXPR or d.kind == K.COMPOUND_ASSIGNMENT_OPERATOR:
                return True
            if d.kind == K.UNARY_OPERATOR and uop(d) in ("x++", "x--", "++x", "--x"):
                return True
            if d.kind == K.BINARY_OPERATOR and bop(d) == "=":
                return True
        return False

    def _vars_in(self, c) -> list[str]:
        out = []
        for d in c.walk_preorder():
            if d.kind == K.DECL_REF_EXPR and d.referenced is not None and \
                    d.referenced.kind in (K.VAR_DECL, K.PARM_DECL):
                out.append(self.var_id(d.referenced))
        return out

    def _ref_var(self, c):
        c = strip_casts(c)
        if c is not None and c.kind == K.DECL_REF_EXPR and c.referenced is not None and \
                c.referenced.kind in (K.VAR_DECL, K.PARM_DECL):
            return c.referenced
        return None

    def _analyse_loop_header(self, lp: Loop, init, cond, inc) -> None:
        counter = None
        # increment -> counter and step
        if inc is not None:
            e = strip(inc)
            if e.kind == K.UNARY_OPERATOR and uop(e) in ("x++", "++x", "x--", "--x"):
                counter = self._ref_var(children(e)[0])
                lp.step = 1 if "+" in uop(e) else -1
            elif e.kind == K.COMPOUND_ASSIGNMENT_OPERATOR and bop(e) in ("+=", "-="):
                l, r = children(e)
                counter = self._ref_var(l)
                val = evaluate(r)
                if val is not None:
                    lp.step = val if bop(e) == "+=" else -val
            elif e.kind == K.BINARY_OPERATOR and bop(e) == "=":
                l, r = children(e)
                counter = self._ref_var(l)
                r = strip_casts(r)
                if r.kind == K.BINARY_OPERATOR and bop(r) in ("+", "-"):
                    a, b = children(r)
                    if self._ref_var(a) is not None and counter is not None and \
                            self._ref_var(a).get_usr() == counter.get_usr():
                        val = evaluate(b)
                        if val is not None:
                            lp.step = val if bop(r) == "+" else -val
        # condition -> bound
        if cond is not None:
            e = strip(cond)
            if e.kind == K.BINARY_OPERATOR and bop(e) in COMPARE:
                l, r = children(e)
                op = bop(e)
                lv, rv = self._ref_var(l), self._ref_var(r)
                if counter is None and inc is None and lv is not None:
                    counter = lv          # while (i < N) style
                if counter is not None:
                    cu = counter.get_usr()
                    other = None
                    if lv is not None and lv.get_usr() == cu:
                        other = r
                    elif rv is not None and rv.get_usr() == cu:
                        other, op = l, FLIP[op]
                    if other is not None:
                        lp.cond_op = op
                        lp.bound = evaluate(strip_casts(other))
                        bv = self._ref_var(other)
                        if bv is not None:
                            lp.bound_var = self.var_id(bv)
                        is_int, signed, bits, _ = int_info(strip_casts(other).type)
                        lp.bound_type_bits = bits
                        lp.bound_signed = signed if is_int else None
        # init -> start value
        if init is not None and counter is not None:
            cu = counter.get_usr()
            if init.kind == K.DECL_STMT:
                for d in init.get_children():
                    if d.kind == K.VAR_DECL and d.get_usr() == cu:
                        ex = initializer(d)
                        if ex is not None:
                            lp.init = evaluate(ex)
            else:
                e = strip(init)
                if e.kind == K.BINARY_OPERATOR and bop(e) == "=":
                    l, r = children(e)
                    lv = self._ref_var(l)
                    if lv is not None and lv.get_usr() == cu:
                        lp.init = evaluate(r)
        if counter is not None:
            lp.counter = self.var_id(counter)
            lp.counter_name = counter.spelling

    # ---- locals ---------------------------------------------------------------------------------------------
    def _local_var(self, c) -> None:
        ctx = self.ctx
        f = self.relf(c)
        if f is None or ctx is None:
            return
        sc = c.storage_class
        if sc == ci.StorageClass.STATIC:
            storage = STORAGE_LOCAL_STATIC
        elif sc == ci.StorageClass.EXTERN:
            storage = STORAGE_EXTERN
        else:
            storage = STORAGE_LOCAL
        v = self._make_var(c, f, storage, ctx.fn.id)
        if self.foreign(c):
            v.initialized = True          # declared inside a system macro: not the project's own variable
            v.name = f"{v.name} (from macro)"
        self.res.variables[v.id] = v
        ctx.fn.locals.append(v.id)
        if c.type.get_canonical().kind == TK.VARIABLEARRAY:
            ctx.fn.has_vla = True
        init = initializer(c)
        if init is not None:
            self.expr(init, READ)
            self._check_conversion(c.type, init, c)
            self.record(c, WRITE, c)

    # ---- expressions ----------------------------------------------------------------------------------------
    def expr(self, c, mode: str) -> None:
        k = c.kind
        if k == K.DECL_REF_EXPR:
            ref = c.referenced
            if ref is None:
                return
            if ref.kind in (K.VAR_DECL, K.PARM_DECL):
                self.record(ref, mode, c)
            elif ref.kind == K.FUNCTION_DECL:
                self.record(ref, ADDRESS_OF, c)      # function used as a value (pointer)
            return
        if k in (K.PAREN_EXPR, K.UNEXPOSED_EXPR, K.CSTYLE_CAST_EXPR):
            for ch in c.get_children():
                if ch.kind.is_expression() or ch.kind == K.INIT_LIST_EXPR:
                    self.expr(ch, mode)
            return
        if k == K.BINARY_OPERATOR:
            op = bop(c)
            ch = children(c)
            if len(ch) != 2:
                return
            l, r = ch
            if op == "=":
                self.expr(r, READ)
                self.expr(l, WRITE)
                self._check_conversion(l.type, r, c)
                self._check_local_escape(r, c, "assign", lhs=l)
                return
            if self.ctx and op in ("&&", "||"):
                self.ctx.fn.complexity += 1
            if op in ("<<", ">>"):
                self._shift_event(c, l, r, op)
            elif op in ("/", "%"):
                self._div_event(c, r)
            elif op in ("+", "-"):
                self._ptr_arith_event(c, l, r, op)
            self.expr(l, READ)
            self.expr(r, READ)
            return
        if k == K.COMPOUND_ASSIGNMENT_OPERATOR:
            op = bop(c)
            ch = children(c)
            if len(ch) != 2:
                return
            l, r = ch
            if op in ("<<=", ">>="):
                self._shift_event(c, l, r, op[:-1])
            elif op in ("/=", "%="):
                self._div_event(c, r)
            self.expr(r, READ)
            self.expr(l, READ_WRITE)
            return
        if k == K.UNARY_OPERATOR:
            op = uop(c)
            ch = children(c)
            if not ch:
                return
            operand = ch[0]
            if op in ("x++", "x--", "++x", "--x"):
                self.expr(operand, READ_WRITE)
            elif op == "&":
                self.expr(operand, ADDRESS_OF)
            elif op == "*":
                self._deref(operand, mode, c)
            else:
                self.expr(operand, READ)
            return
        if k == K.ARRAY_SUBSCRIPT_EXPR:
            ch = children(c)
            if len(ch) != 2:
                return
            base, index = ch
            self._subscript_event(c, base, index, mode)
            self._lvalue_base(base, mode)
            self.expr(index, READ)
            return
        if k == K.MEMBER_REF_EXPR:
            ch = children(c)
            if not ch:
                return
            base = ch[0]
            if strip(base).type.get_canonical().kind == TK.POINTER:
                self._deref(base, mode, c)
            else:
                self.expr(base, mode)
            return
        if k == K.CALL_EXPR:
            self._call(c)
            return
        if k == K.CONDITIONAL_OPERATOR:
            ch = children(c)
            if self.ctx:
                self.ctx.fn.complexity += 1
            if len(ch) == 3:
                self._cond(ch[0])
                self.expr(ch[1], mode)
                self.expr(ch[2], mode)
            return
        if k == K.CXX_UNARY_EXPR:            # sizeof / alignof: operand not evaluated
            return
        for ch in c.get_children():
            if ch.kind.is_expression() or ch.kind == K.INIT_LIST_EXPR:
                self.expr(ch, READ if mode in (WRITE, READ_WRITE) else mode)

    def _lvalue_base(self, base, mode: str) -> None:
        """Base of a subscript: an array object takes the access mode, a pointer is read and written through."""
        b = strip(base)
        if b is None:
            return
        if b.type.get_canonical().kind == TK.POINTER and not self._is_array_ref(b):
            self._deref(base, mode, b)
        else:
            self.expr(base, mode)

    def _is_array_ref(self, b) -> bool:
        return b.kind in (K.DECL_REF_EXPR, K.MEMBER_REF_EXPR) and \
            b.type.get_canonical().kind in (TK.CONSTANTARRAY, TK.INCOMPLETEARRAY, TK.VARIABLEARRAY)

    def _deref(self, ptr, mode: str, at) -> None:
        self.expr(ptr, READ)
        if mode in (WRITE, READ_WRITE):
            pv = self._ref_var(ptr)
            if pv is not None:
                self.record(pv, mode, at, indirect=True)

    # ---- calls ------------------------------------------------------------------------------------------------
    def _call(self, c) -> None:
        ctx = self.ctx
        ch = children(c)
        callee_expr = ch[0] if ch else None
        callee = c.referenced if c.referenced is not None and c.referenced.kind == K.FUNCTION_DECL else None
        name = callee.spelling if callee is not None else ""
        if callee is not None:
            self.record(callee, CALL, c)
            if ctx and self.relf(c):
                cid = callee.get_usr() or f"f:{name}"
                self.res.calls.append(CallEdge(caller=ctx.fn.id, callee=cid, file=self.relf(c),
                                               line=c.location.line))
                if callee.location.file is None or self.relf(callee) is None:
                    # external / library function: keep a stub so the call graph stays complete
                    if cid not in self.res.functions:
                        self.res.functions[cid] = Function(id=cid, name=name, file="<external>", line=0,
                                                           is_defined=False)
            if ctx and self.profile.is_critical_enter(name):
                ctx.fn.has_critical_section = True
            if ctx and name in ("alloca", "__builtin_alloca"):
                ctx.fn.has_alloca = True
        elif callee_expr is not None:
            if ctx:
                ctx.fn.calls_function_pointer = True
            self.expr(callee_expr, READ)
        args = list(c.get_arguments())
        if name in COPY_FUNCS:
            self._copy_event(c, name, args)
        if name in HEAP_FUNCS:
            self.event("heap", c, name=name)
        if name in EXIT_FUNCS and ctx:
            for lid in ctx.loop_stack:
                self.res.loops[lid].has_exit = True
        writes_first = name in COPY_FUNCS
        for i, a in enumerate(args):
            sa = strip(a)
            if i == 0 and writes_first:
                if sa is not None and sa.kind == K.UNARY_OPERATOR and uop(sa) == "&":
                    self.expr(children(sa)[0], WRITE)
                else:
                    self._lvalue_base(sa, WRITE)
                continue
            # an array passed to a function decays to a pointer the callee may write through
            if sa is not None and self._is_array_ref(sa) and not is_const_param(callee, i):
                self.expr(a, ADDRESS_OF)
            else:
                self.expr(a, READ)

    # ---- rule events ------------------------------------------------------------------------------------------
    def _obj_info(self, e) -> dict:
        """Describe the object a pointer/array expression points into: base name, length, offset."""
        e = strip_casts(e)
        info: dict = {"base": None, "base_name": text_of(e, 60), "len": None, "elem": None, "offset": 0}
        if e is None:
            return info
        if e.kind == K.UNARY_OPERATOR and uop(e) == "&":
            inner = strip(children(e)[0])
            if inner.kind == K.ARRAY_SUBSCRIPT_EXPR:
                b, idx = children(inner)
                sub = self._obj_info(b)
                off = evaluate(idx)
                if off is None:
                    sub["offset"] = None
                elif sub["offset"] is not None:
                    sub["offset"] += off
                sub["base_name"] = text_of(b, 60)
                return sub
            t = inner.type
            info["len"] = type_size(t)
            info["elem"] = 1
            info["base"] = self._base_var_id(inner)
            info["base_name"] = text_of(inner, 60)
            return info
        t = e.type.get_canonical()
        if t.kind == TK.CONSTANTARRAY:
            n = t.get_array_size()
            el = type_size(t.element_type)
            info["len"] = n * el if n >= 0 and el else None
            info["elem"] = el
            info["base"] = self._base_var_id(e)
        elif e.kind == K.BINARY_OPERATOR and bop(e) in ("+", "-"):
            l, r = children(e)
            sub = self._obj_info(l)
            off = evaluate(r)
            if off is not None and sub["offset"] is not None and sub["elem"]:
                sub["offset"] += (off if bop(e) == "+" else -off)
                return sub
        return info

    def _base_var_id(self, e) -> Optional[str]:
        e = strip(e)
        while e is not None and e.kind in (K.MEMBER_REF_EXPR, K.ARRAY_SUBSCRIPT_EXPR):
            ch = children(e)
            if not ch:
                return None
            e = strip(ch[0])
        if e is not None and e.kind == K.DECL_REF_EXPR and e.referenced is not None and \
                e.referenced.kind in (K.VAR_DECL, K.PARM_DECL):
            return self.var_id(e.referenced) + "#" + text_of(e, 60)
        return None

    def _copy_event(self, c, name: str, args) -> None:
        dst_i, src_i, n_i = COPY_FUNCS[name]
        dst = self._obj_info(args[dst_i]) if dst_i is not None and dst_i < len(args) else {}
        src = self._obj_info(args[src_i]) if src_i is not None and src_i < len(args) else {}
        size = evaluate(args[n_i]) if n_i is not None and n_i < len(args) else None
        # byte offsets
        for o in (dst, src):
            if o and o.get("offset") is not None and o.get("elem"):
                o["byte_offset"] = o["offset"] * o["elem"]
            elif o:
                o["byte_offset"] = None
        self.event("copy", c, func=name, dst=dst, src=src, size=size,
                   size_text=text_of(args[n_i], 60) if n_i is not None and n_i < len(args) else "")

    def _subscript_event(self, c, base, index, mode: str) -> None:
        b = strip(base)
        t = b.type.get_canonical()
        n = None
        if t.kind == TK.CONSTANTARRAY:
            n = t.get_array_size()
        idx_const = evaluate(index)
        idx = strip_casts(index)
        idx_var, idx_off = None, 0
        if idx is not None and idx.kind == K.DECL_REF_EXPR and idx.referenced is not None and \
                idx.referenced.kind in (K.VAR_DECL, K.PARM_DECL):
            idx_var = self.var_id(idx.referenced)
        elif idx is not None and idx.kind == K.BINARY_OPERATOR and bop(idx) in ("+", "-"):
            l, r = children(idx)
            lv = self._ref_var(l)
            rc = evaluate(r)
            if lv is not None and rc is not None:
                idx_var = self.var_id(lv)
                idx_off = rc if bop(idx) == "+" else -rc
        if idx_const is None and idx_var is None:
            return
        self.event("subscript", c, array=text_of(b, 60), length=n, index_const=idx_const, index_var=idx_var,
                   index_off=idx_off, index_text=text_of(index, 60), write=mode in (WRITE, READ_WRITE),
                   base=self._base_var_id(b))

    def _ptr_arith_event(self, c, l, r, op: str) -> None:
        sl = strip(l)
        if sl is None or not self._is_array_ref(sl):
            return
        n = array_len(sl.type)
        off = evaluate(r)
        if n is None or off is None:
            return
        self.event("ptr_arith", c, array=text_of(sl, 60), length=n, offset=off if op == "+" else -off)

    def _shift_event(self, c, l, r, op: str) -> None:
        amount = evaluate(r)
        if amount is None:
            return
        _, _, bits, _ = int_info(c.type)
        lt = strip_casts(l)
        _, lsigned, lbits, _ = int_info(lt.type) if lt is not None else (False, False, 0, False)
        self.event("shift", c, op=op, amount=amount, bits=bits, operand_bits=lbits, operand_signed=lsigned,
                   value=evaluate(l))

    def _div_event(self, c, r) -> None:
        val = evaluate(r)
        rv = self._ref_var(r)
        rid = self.var_id(rv) if rv is not None else None
        is_param = rv is not None and rv.kind == K.PARM_DECL
        checked = bool(self.ctx and rid and rid in self.ctx.cond_reads)
        guarded = bool(self.ctx and self.ctx.cond_stack)
        self.event("div", c, divisor=val, var=rid, var_name=rv.spelling if rv is not None else "",
                   is_param=is_param, checked=checked, guarded=guarded)

    def _check_conversion(self, lhs_type, rhs, at) -> None:
        is_int, signed, bits, _ = int_info(lhs_type)
        if not is_int or bits == 0 or bits == 1:
            return
        r = strip(rhs)
        if r is None:
            return
        explicit = r.kind == K.CSTYLE_CAST_EXPR
        val = evaluate(rhs)
        inner_val = evaluate(strip_casts(rhs))
        if not explicit and inner_val is not None:
            lo, hi = (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)
            if not (lo <= inner_val <= hi):
                self.event("const_overflow", at, value=inner_val, bits=bits, signed=signed,
                           type=lhs_type.spelling)
            return
        if explicit or val is not None:
            return
        ebits = self._essential_bits(rhs)
        if ebits and ebits > bits:
            self.event("narrowing", at, from_bits=ebits, to_bits=bits, type=lhs_type.spelling)

    def _essential_bits(self, e) -> int:
        e = strip(e)
        if e is None:
            return 0
        k = e.kind
        if k == K.CSTYLE_CAST_EXPR:
            return int_info(e.type)[2]
        if k in (K.INTEGER_LITERAL, K.CHARACTER_LITERAL):
            v = evaluate(e)
            if v is None:
                return 0
            return max(8, (abs(v)).bit_length() + (1 if v < 0 else 0))
        if k in (K.DECL_REF_EXPR, K.MEMBER_REF_EXPR, K.ARRAY_SUBSCRIPT_EXPR, K.CALL_EXPR):
            return int_info(e.type)[2]
        if k == K.BINARY_OPERATOR:
            op = bop(e)
            ch = children(e)
            if op in COMPARE or op in ("&&", "||"):
                return 1
            if op in ("<<", ">>"):
                return self._essential_bits(ch[0])
            if op == ",":
                return self._essential_bits(ch[1])
            return max(self._essential_bits(ch[0]), self._essential_bits(ch[1]))
        if k == K.UNARY_OPERATOR:
            if uop(e) == "!":
                return 1
            ch = children(e)
            return self._essential_bits(ch[0]) if ch else 0
        if k == K.CONDITIONAL_OPERATOR:
            ch = children(e)
            return max(self._essential_bits(ch[1]), self._essential_bits(ch[2])) if len(ch) == 3 else 0
        return int_info(e.type)[2]

    def _check_local_escape(self, rhs, at, how: str, lhs=None) -> None:
        ctx = self.ctx
        if ctx is None:
            return
        r = strip_casts(rhs)
        target = None
        if r is not None and r.kind == K.UNARY_OPERATOR and uop(r) == "&":
            inner = strip(children(r)[0])
            while inner is not None and inner.kind in (K.ARRAY_SUBSCRIPT_EXPR, K.MEMBER_REF_EXPR):
                inner = strip(children(inner)[0])
            target = inner
        elif r is not None and self._is_array_ref(r):
            target = r
        if target is None or target.kind != K.DECL_REF_EXPR or target.referenced is None:
            return
        ref = target.referenced
        if ref.kind != K.VAR_DECL or ref.storage_class == ci.StorageClass.STATIC:
            return
        if ref.semantic_parent is None or ref.semantic_parent.kind != K.FUNCTION_DECL:
            return
        if how == "return":
            self.event("local_escape", at, var=ref.spelling, how="returned")
            return
        lv = self._ref_var(lhs) if lhs is not None else None
        lhs_s = strip(lhs) if lhs is not None else None
        if lv is not None and lv.kind == K.VAR_DECL and (
                lv.semantic_parent is None or lv.semantic_parent.kind != K.FUNCTION_DECL
                or lv.storage_class == ci.StorageClass.STATIC):
            self.event("local_escape", at, var=ref.spelling, how=f"stored in '{lv.spelling}'")
        elif lhs_s is not None and lhs_s.kind == K.UNARY_OPERATOR and uop(lhs_s) == "*":
            pv = self._ref_var(children(lhs_s)[0])
            if pv is not None and pv.kind == K.PARM_DECL:
                self.event("local_escape", at, var=ref.spelling, how=f"stored through parameter '{pv.spelling}'")


def is_const_param(callee, i: int) -> bool:
    if callee is None:
        return False
    try:
        params = list(callee.type.argument_types())
    except Exception:          # pragma: no cover
        return False
    if i >= len(params):
        return False
    t = params[i].get_canonical()
    return t.kind == TK.POINTER and t.get_pointee().is_const_qualified()


# ---- translation unit entry point (runs in worker processes) ------------------------------------------------
def build_args(profile, include_dirs: list[str], extra: list[str]) -> list[str]:
    args = ["-x", "c", "-std=gnu11", "-target", profile.triple, "-Wno-everything",
            "-ferror-limit=0"]
    if "none" in profile.triple or "eabi" in profile.triple:
        args.append("-ffreestanding")
    for d in profile.defines:
        args.append(f"-D{d}")
    for d in profile.include_paths:
        args.append(f"-I{d}")
    for d in include_dirs:
        args.append(f"-I{d}")
    args += extra
    args += profile.extra_args
    args += ["-idirafter", FALLBACK_INCLUDE]
    return args


def parse_tu(path: str, root: str, profile, include_dirs: list[str], extra: list[str]) -> TUResult:
    from ..loader import ProjectSources
    proj = ProjectSources(root=Path(root))
    args = build_args(profile, include_dirs, extra)
    index = ci.Index.create()
    opts = ci.TranslationUnit.PARSE_DETAILED_PROCESSING_RECORD
    stub_dir = None
    missing: list[str] = []
    try:
        for _attempt in range(4):
            try:
                tu = index.parse(path, args=args + (["-I", stub_dir] if stub_dir else []), options=opts)
            except ci.TranslationUnitLoadError as exc:
                res = TUResult(file=proj.rel(path) or path)
                res.fatal = f"could not parse: {exc}"
                return res
            # a missing header is fatal in clang and hides the rest of the file: add an empty stand-in, retry
            new = [m.group(1) for d in tu.diagnostics if d.severity >= ci.Diagnostic.Fatal
                   for m in [_MISSING.search(d.spelling)] if m]
            new = [n for n in new if n not in missing]
            if not new:
                break
            if stub_dir is None:
                stub_dir = tempfile.mkdtemp(prefix="proanaly_stub_")
            for n in new:
                stub = Path(stub_dir) / n
                stub.parent.mkdir(parents=True, exist_ok=True)
                stub.write_text("/* ProAnaly stand-in for a header that was not found */\n")
                missing.append(n)
        ex = Extractor(tu, proj.rel, profile)
        res = ex.run()
        if missing:
            key = res.file
            res.diagnostics.setdefault(key, [])[:0] = [f"header not found (empty stand-in used): {n}"
                                                       for n in missing]
            res.errors[key] = len(res.diagnostics[key])
        return res
    finally:
        if stub_dir:
            shutil.rmtree(stub_dir, ignore_errors=True)


def parse_tu_job(job: tuple) -> TUResult:
    """Picklable wrapper for ProcessPoolExecutor."""
    path, root, profile_dict, include_dirs, extra = job
    from ..config import Profile
    try:
        return parse_tu(path, root, Profile.from_dict(profile_dict), include_dirs, extra)
    except Exception as exc:          # keep the run going if one file fails
        from ..loader import ProjectSources
        res = TUResult(file=ProjectSources(root=Path(root)).rel(path) or os.path.basename(path))
        res.fatal = f"internal error: {exc!r}"
        return res
