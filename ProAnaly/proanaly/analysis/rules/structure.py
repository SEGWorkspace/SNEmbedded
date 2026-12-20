"""STR rules: recursion, stack and RAM budget, complexity, control flow, scope and constness."""
from __future__ import annotations

from ...model import ADDRESS_OF, CALL, READ_WRITE, STORAGE_FILE_STATIC, STORAGE_GLOBAL, STORAGE_LOCAL_STATIC, WRITE
from ..engine import Context, rule

DESIGN = "ISO 26262-6 Table 6 design principles"


@rule("STR-01", "Recursion", "High",
      {"MISRA C:2012": "Rule 17.2", "CERT C": "MEM05-C", "ISO 26262-6": "ISO 26262-6 Table 6 (1j) no recursion"})
def recursion(ctx: Context):
    for fn in ctx.model.functions.values():
        if fn.is_defined and fn.recursive:
            yield ctx.finding(
                "STR-01", fn.file, fn.line,
                f"'{fn.name}' calls itself (directly or through other functions). Its stack use depends on the "
                f"input and cannot be bounded at design time.",
                "Rewrite it as a loop with a fixed maximum number of iterations.",
                function=fn.id, symbol=fn.name)


@rule("STR-02", "Stack or RAM over budget", "Critical",
      {"MISRA C:2012": "Directive 4.1", "CERT C": "MEM05-C", "ISO 26262-6": "ISO 26262-6 7.4.17 resource usage"})
def budgets(ctx: Context):
    m, p = ctx.model, ctx.profile
    t = m.memory.get("totals", {})
    if p.stack_budget and t.get("worst_stack", 0) > p.stack_budget:
        wt = m.memory.get("worst_task") or {}
        path = " -> ".join(m.fname(f) for f in wt.get("path", []))
        fn = m.functions.get(wt.get("function", ""))
        yield ctx.finding(
            "STR-02", fn.file if fn else "", fn.line if fn else 0,
            f"Worst-case stack {t['worst_stack']} bytes (task {t['task_stack']} + interrupt {t['isr_stack']}) is over "
            f"the {p.stack_budget}-byte budget. Deepest path: {path}.",
            "Reduce large local buffers on that path (make them static) or raise the stack size, then confirm "
            "with -fstack-usage or stack painting.", function=fn.id if fn else "")
    if p.ram_budget and t.get("ram", 0) > p.ram_budget:
        yield ctx.finding(
            "STR-02", "", 0,
            f"Estimated RAM {t['ram']} bytes (.data {t['data']} + .bss {t['bss']} + stack {t['worst_stack']}) is over "
            f"the {p.ram_budget}-byte budget.",
            "Move constant tables to flash (const), shrink buffers, or reuse buffers between modes.")
    for u in m.memory.get("unknowns", []):
        fn = m.functions.get(u["function"])
        if fn and "recursion" not in u["reasons"]:
            yield ctx.finding(
                "STR-02", fn.file, fn.line,
                f"Stack depth of '{fn.name}' cannot be fully computed: {', '.join(u['reasons'])}.",
                "Replace function-pointer calls with a switch over known functions, or document the worst case "
                "callee; avoid VLAs and alloca.",
                function=fn.id, severity="Low", confidence="Medium")


@rule("STR-03", "Function too complex", "Medium",
      {"MISRA C:2012": "HIS metrics (v(G) <= 10..20)", "CERT C": "-",
       "ISO 26262-6": "ISO 26262-6 Table 1 (1a) low complexity"})
def complexity(ctx: Context):
    limit = ctx.profile.complexity_threshold
    for fn in ctx.model.functions.values():
        if fn.is_defined and fn.complexity > limit:
            yield ctx.finding(
                "STR-03", fn.file, fn.line,
                f"'{fn.name}' has cyclomatic complexity {fn.complexity} (limit {limit}). Each extra path needs its "
                f"own test case to reach full branch coverage.",
                "Split it into smaller functions with one job each.", function=fn.id, symbol=fn.name)


@rule("STR-04", "Control flow hazards", "Low",
      {"MISRA C:2012": "Rule 15.1, Rule 16.4, Rule 15.6", "CERT C": "MSC01-C",
       "ISO 26262-6": "ISO 26262-6 Table 6 (1i) no unconditional jumps"})
def control_flow(ctx: Context):
    for ev in ctx.model.events:
        if ev.kind == "goto":
            yield ctx.finding("STR-04", ev.file, ev.line,
                              "'goto' jumps around the normal structure and makes the control flow hard to verify.",
                              "Use structured control flow (if/else, a status variable, or an early return).",
                              function=ev.function)
        elif ev.kind == "switch_no_default":
            yield ctx.finding("STR-04", ev.file, ev.line,
                              "switch has no 'default' clause, so unexpected values are silently ignored.",
                              "Add 'default:' that handles or reports the unexpected value.",
                              function=ev.function)
        elif ev.kind == "missing_braces":
            yield ctx.finding("STR-04", ev.file, ev.line,
                              f"The body of this '{ev.data.get('construct', 'if')}' is not enclosed in braces. "
                              f"A line added later may run unconditionally.",
                              "Always use { } for if, else and loop bodies.", function=ev.function)


@rule("STR-05", "Scope and constness can be tighter", "Low",
      {"MISRA C:2012": "Rule 8.7, Rule 8.13, Rule 2.2, Rule 8.9", "CERT C": "DCL15-C, DCL19-C",
       "ISO 26262-6": "ISO 26262-6 Table 6 (1e) avoid global variables"})
def scope(ctx: Context):
    m = ctx.model
    # code that failed to parse loses expressions, so "never used / never written" cannot be trusted there
    broken = {f for f, fi in m.files.items() if fi.errors}
    for v in m.variables.values():
        if v.storage not in (STORAGE_GLOBAL, STORAGE_FILE_STATIC, STORAGE_LOCAL_STATIC) or v.file in broken:
            continue
        acc = m.accesses_of(v.id)
        if not acc:
            yield ctx.finding("STR-05", v.file, v.line, f"'{v.name}' is never used and still takes {v.size} bytes.",
                              f"Remove '{v.name}'.", symbol=v.name)
            continue
        files = {a.file for a in acc}
        if v.storage == STORAGE_GLOBAL and not v.in_header and files <= {v.file}:
            yield ctx.finding("STR-05", v.file, v.line,
                              f"Global '{v.name}' is only used in {v.file}, yet any module can change it.",
                              f"Declare it 'static' to limit it to this file.", symbol=v.name)
        writes = [a for a in acc if a.kind in (WRITE, READ_WRITE, ADDRESS_OF)]
        if not writes and not v.is_const and not v.is_volatile and not v.is_pointer:
            yield ctx.finding("STR-05", v.file, v.line,
                              f"'{v.name}' is never written after initialisation but is not const, so it sits in "
                              f"RAM ({v.size} bytes) and can be overwritten by a stray pointer.",
                              f"Declare it 'const' to move it to flash.", symbol=v.name)
    called = {a.symbol for a in m.accesses if a.kind in (CALL, ADDRESS_OF)}
    for fn in m.functions.values():
        if fn.is_defined and fn.is_static and fn.id not in called and fn.file not in broken:
            yield ctx.finding("STR-05", fn.file, fn.line, f"Static function '{fn.name}' is never called.",
                              f"Remove '{fn.name}' (dead code).", function=fn.id, symbol=fn.name)
