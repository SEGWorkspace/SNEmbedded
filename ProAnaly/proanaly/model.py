"""Project model: every entity and relation ProAnaly extracts from the source code."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Optional

# ---- enums as plain strings (easy to serialise and show) -----------------------------------------------
STORAGE_GLOBAL = "global"            # file scope, external linkage
STORAGE_FILE_STATIC = "file_static"  # file scope, static
STORAGE_LOCAL = "local"              # block scope, automatic
STORAGE_LOCAL_STATIC = "local_static"
STORAGE_PARAM = "param"
STORAGE_EXTERN = "extern"            # declared but defined outside the analysed files

STORAGE_LABELS = {
    STORAGE_GLOBAL: "Global",
    STORAGE_FILE_STATIC: "File static",
    STORAGE_LOCAL: "Local",
    STORAGE_LOCAL_STATIC: "Local static",
    STORAGE_PARAM: "Parameter",
    STORAGE_EXTERN: "External",
}

READ, WRITE, READ_WRITE, ADDRESS_OF, CALL, EXPANDS = "R", "W", "RW", "&", "CALL", "EXPANDS"
ACCESS_LABELS = {READ: "Read", WRITE: "Write", READ_WRITE: "Read/Write", ADDRESS_OF: "Address taken",
                 CALL: "Call", EXPANDS: "Macro expansion"}

COPY_SEP = "@@"          # id of a further definition: '<id of the first one>@@<file>'

SEVERITIES = ["Critical", "High", "Medium", "Low", "Info"]
SEVERITY_RANK = {s: i for i, s in enumerate(SEVERITIES)}


@dataclass
class Variable:
    id: str
    name: str
    storage: str
    type: str
    file: str
    line: int
    size: int = 0                      # bytes, 0 = unknown / incomplete
    align: int = 0
    is_const: bool = False
    is_volatile: bool = False
    is_pointer: bool = False
    is_array: bool = False
    array_len: Optional[int] = None    # outermost dimension
    is_integer: bool = False
    is_signed: bool = False
    int_bits: int = 0
    is_float: bool = False
    initialized: bool = False
    zero_init: bool = False
    init_text: str = ""
    function: Optional[str] = None     # owning function id for locals, params, local statics
    in_header: bool = False            # declared in a header (exported)
    section: str = ""                  # .data .bss .rodata stack register peripheral extern
    measured_size: Optional[int] = None  # from the linked .elf, when given

    @property
    def is_static_storage(self) -> bool:
        return self.storage in (STORAGE_GLOBAL, STORAGE_FILE_STATIC, STORAGE_LOCAL_STATIC)

    @property
    def label(self) -> str:
        lab = STORAGE_LABELS.get(self.storage, self.storage)
        if self.is_const and self.is_static_storage:
            lab += " (read-only)"
        return lab


@dataclass
class Function:
    id: str
    name: str
    file: str
    line: int
    end_line: int = 0
    is_static: bool = False
    is_defined: bool = True
    signature: str = ""
    return_type: str = ""
    params: list[str] = field(default_factory=list)
    locals: list[str] = field(default_factory=list)
    loc: int = 0
    complexity: int = 1
    statements: int = 0
    is_isr: bool = False
    is_entry: bool = False
    has_critical_section: bool = False
    has_lock: bool = False             # takes a spinlock / mutex / OS resource
    has_vla: bool = False
    has_alloca: bool = False
    calls_function_pointer: bool = False
    stack_frame: int = 0               # estimated own frame, bytes
    stack_frame_measured: Optional[int] = None   # from a GCC .su file
    worst_stack: int = 0               # deepest path from here, bytes
    worst_path: list[str] = field(default_factory=list)
    recursive: bool = False
    in_header: bool = False
    returns: int = 0
    gotos: int = 0
    max_nesting: int = 0
    requirements: list[str] = field(default_factory=list)
    asil: str = ""
    flat_statements: int = 0          # statements outside any loop
    code_size: Optional[int] = None   # bytes of machine code, from the .elf / .map when given
    cost: Optional[float] = None      # estimated worst-case statements executed (timing hints)
    cost_unknown: bool = False
    wcet_cycles: Optional[int] = None  # from the machine code (wcet.py), when an .elf is given


@dataclass
class Macro:
    id: str
    name: str
    file: str
    line: int
    function_like: bool = False
    params: str = ""
    value: str = ""
    expansions: int = 0


@dataclass
class Access:
    symbol: str                      # variable, function or macro id
    kind: str                        # R W RW & CALL EXPANDS
    function: Optional[str]          # function id, None = file scope
    file: str
    line: int
    col: int = 0
    offset: int = 0
    cond_path: tuple = ()            # ids of enclosing conditional statements (if/switch/loop)
    loops: tuple = ()                # ids of enclosing loops, innermost last
    indirect: bool = False           # through a pointer


@dataclass
class Loop:
    id: str
    function: str
    kind: str                        # for / while / do
    file: str
    line: int
    end_line: int = 0
    counter: Optional[str] = None    # variable id
    counter_name: str = ""
    init: Optional[int] = None
    cond_op: str = ""                # < <= > >= !=
    bound: Optional[int] = None
    bound_var: Optional[str] = None
    bound_type_bits: int = 0
    bound_signed: Optional[bool] = None
    step: Optional[int] = None       # +1, -1, +k
    parent: Optional[str] = None
    infinite_literal: bool = False   # for(;;) or while(1)
    has_exit: bool = False           # break / return / goto inside
    cond_vars: list[str] = field(default_factory=list)
    cond_changes: bool = False       # the loop test itself writes a variable or calls a function
    counter_written_in_body: list[int] = field(default_factory=list)   # lines
    cond_text: str = ""
    body_statements: int = 0         # statements directly in this loop (not in nested loops)
    bound_checked: bool = False      # the bound variable was range-checked before the loop

    def counter_range(self) -> Optional[tuple[int, int]]:
        """Values the counter takes inside the body, when they can be worked out."""
        if self.init is None or self.bound is None or not self.step:
            return None
        if self.step > 0:
            hi = {"<": self.bound - 1, "<=": self.bound, "!=": self.bound - 1}.get(self.cond_op)
            if hi is None or hi < self.init:
                return None
            return self.init, hi
        lo = {">": self.bound + 1, ">=": self.bound, "!=": self.bound + 1}.get(self.cond_op)
        if lo is None or lo > self.init:
            return None
        return lo, self.init


@dataclass
class Event:
    """A statement-level fact recorded for the safety rules (subscript, copy call, shift, division...)."""
    kind: str
    function: Optional[str]
    file: str
    line: int
    col: int = 0
    loops: tuple = ()
    cond_path: tuple = ()
    data: dict[str, Any] = field(default_factory=dict)
    text: str = ""


@dataclass
class CallEdge:
    caller: str
    callee: str
    file: str
    line: int


@dataclass
class Finding:
    rule: str
    severity: str
    confidence: str
    title: str
    message: str
    fix: str
    file: str
    line: int
    function: str = ""
    symbol: str = ""
    refs: dict[str, str] = field(default_factory=dict)
    snippet: str = ""
    suppressed: bool = False
    suppress_reason: str = ""
    patch: dict = field(default_factory=dict)      # {"line", "old", "new"}: a suggested one-line fix
    status: str = ""                              # "new" / "existing" when compared with a baseline
    ai: dict = field(default_factory=dict)         # optional AI review: verdict, explanation, fix

    @property
    def key(self) -> str:
        return f"{self.rule}|{self.file}|{self.line}|{self.symbol}"

    @property
    def fingerprint(self) -> str:
        """Stable identity across edits that move lines: rule, place and the normalised source line."""
        import hashlib
        norm = " ".join(self.snippet.split())
        raw = f"{self.rule}|{self.file}|{self.function}|{self.symbol}|{norm}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


@dataclass
class FileInfo:
    path: str                        # relative to the project root
    is_header: bool
    lines: int = 0
    code_lines: int = 0
    parsed: bool = False
    diagnostics: list[str] = field(default_factory=list)
    errors: int = 0
    includes: list[str] = field(default_factory=list)
    # memory roll-up (bytes)
    data: int = 0
    bss: int = 0
    rodata: int = 0
    max_stack_frame: int = 0


@dataclass
class ProjectModel:
    root: str
    profile: dict = field(default_factory=dict)
    files: dict[str, FileInfo] = field(default_factory=dict)
    variables: dict[str, Variable] = field(default_factory=dict)
    functions: dict[str, Function] = field(default_factory=dict)
    macros: dict[str, Macro] = field(default_factory=dict)
    accesses: list[Access] = field(default_factory=list)
    calls: list[CallEdge] = field(default_factory=list)
    loops: dict[str, Loop] = field(default_factory=dict)
    events: list[Event] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    memory: dict[str, Any] = field(default_factory=dict)
    recommendations: list[dict] = field(default_factory=list)
    analyzed: bool = False
    meta: dict[str, Any] = field(default_factory=dict)

    # ---- lookups ----------------------------------------------------------------------------------------
    def accesses_of(self, symbol_id: str) -> list[Access]:
        idx = self.meta.get("_acc_by_sym")
        if idx is None:
            idx = {}
            for a in self.accesses:
                idx.setdefault(a.symbol, []).append(a)
            self.meta["_acc_by_sym"] = idx
        return idx.get(symbol_id, [])

    def accesses_in(self, function_id: str) -> list[Access]:
        idx = self.meta.get("_acc_by_fn")
        if idx is None:
            idx = {}
            for a in self.accesses:
                idx.setdefault(a.function, []).append(a)
            self.meta["_acc_by_fn"] = idx
        return idx.get(function_id, [])

    def invalidate_indexes(self) -> None:
        for k in [k for k in self.meta if k.startswith("_")]:
            del self.meta[k]

    def definitions(self, function_id: str) -> list[str]:
        """Every definition of the same external function (variants, stubs), itself included."""
        return (self.meta.get("definitions") or {}).get(function_id.split(COPY_SEP)[0], [function_id])

    def callees(self, function_id: str) -> list[str]:
        return sorted({c.callee for c in self.calls if c.caller == function_id})

    def callers(self, function_id: str) -> list[str]:
        return sorted({c.caller for c in self.calls if c.callee == function_id})

    def readers_writers(self, var_id: str) -> tuple[set[str], set[str]]:
        readers, writers = set(), set()
        for a in self.accesses_of(var_id):
            fn = a.function or "<file scope>"
            if a.kind in (READ, READ_WRITE):
                readers.add(fn)
            if a.kind in (WRITE, READ_WRITE):
                writers.add(fn)
        return readers, writers

    def fname(self, function_id: Optional[str]) -> str:
        if not function_id:
            return "<file scope>"
        f = self.functions.get(function_id)
        return f.name if f else function_id

    def symbol_name(self, sid: str) -> str:
        for table in (self.variables, self.functions, self.macros):
            if sid in table:
                return table[sid].name
        return sid

    def summary(self) -> dict[str, Any]:
        sev = {s: 0 for s in SEVERITIES}
        for f in self.findings:
            if not f.suppressed:
                sev[f.severity] += 1
        storage = {k: 0 for k in STORAGE_LABELS}
        for v in self.variables.values():
            storage[v.storage] = storage.get(v.storage, 0) + 1
        mem = self.memory.get("totals", {})
        return {
            "files": len(self.files),
            "source_files": sum(1 for f in self.files.values() if not f.is_header),
            "header_files": sum(1 for f in self.files.values() if f.is_header),
            "lines": sum(f.lines for f in self.files.values()),
            "functions": sum(1 for f in self.functions.values() if f.is_defined),
            "variables": len(self.variables),
            "storage": storage,
            "macros": len(self.macros),
            "accesses": len(self.accesses),
            "calls": len(self.calls),
            "loops": len(self.loops),
            "statements": sum(f.statements for f in self.functions.values()),
            "findings": sev,
            "ram": mem.get("ram", 0),
            "flash_data": mem.get("flash_data", 0),
            "worst_stack": mem.get("worst_stack", 0),
            "parse_errors": sum(f.errors for f in self.files.values()),
        }

    # ---- serialisation ------------------------------------------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "root": self.root,
            "profile": self.profile,
            "summary": self.summary(),
            "files": {k: asdict(v) for k, v in self.files.items()},
            "variables": [asdict(v) for v in self.variables.values()],
            "functions": [asdict(f) for f in self.functions.values()],
            "macros": [asdict(m) for m in self.macros.values()],
            "accesses": [asdict(a) for a in self.accesses],
            "calls": [asdict(c) for c in self.calls],
            "loops": [asdict(lp) for lp in self.loops.values()],
            "findings": [asdict(f) for f in self.findings],
            "memory": self.memory,
            "recommendations": self.recommendations,
            "analyzed": self.analyzed,
        }

    def save_json(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), indent=1, default=str), encoding="utf-8")

    def save_sqlite(self, path: str | Path) -> None:
        """Write the model as SQLite tables so large projects can be queried with any SQL tool."""
        path = Path(path)
        if path.exists():
            path.unlink()
        con = sqlite3.connect(str(path))
        try:
            def table(name: str, cls, rows) -> None:
                cols = [f.name for f in fields(cls)]
                con.execute(f"CREATE TABLE {name} ({', '.join(cols)})")
                con.executemany(
                    f"INSERT INTO {name} VALUES ({', '.join('?' * len(cols))})",
                    [[_sql(getattr(r, c)) for c in cols] for r in rows])
            table("files", FileInfo, self.files.values())
            table("variables", Variable, self.variables.values())
            table("functions", Function, self.functions.values())
            table("macros", Macro, self.macros.values())
            table("accesses", Access, self.accesses)
            table("calls", CallEdge, self.calls)
            table("loops", Loop, self.loops.values())
            table("findings", Finding, self.findings)
            con.execute("CREATE TABLE meta (key, value)")
            con.executemany("INSERT INTO meta VALUES (?, ?)",
                            [("root", self.root), ("profile", json.dumps(self.profile)),
                             ("memory", json.dumps(self.memory, default=str))])
            con.commit()
        finally:
            con.close()


def _sql(v: Any) -> Any:
    if isinstance(v, (list, tuple, dict)):
        return json.dumps(v, default=str)
    return v
