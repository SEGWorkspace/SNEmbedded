"""LOOP rules: counter range, counter changes, nesting, unsigned wrap, unbounded and float loops."""
from __future__ import annotations

from ...model import CALL, READ_WRITE, WRITE
from ..engine import Context, rule

LOOPS = "ISO 26262-6 Table 1 (1b) language subset, Table 1 (1a) low complexity"


def _var(ctx: Context, vid):
    return ctx.model.variables.get(vid) if vid else None


@rule("LOOP-01", "Counter type too small for its bound", "Critical",
      {"MISRA C:2012": "Rule 14.2, Rule 10.4", "CERT C": "INT30-C, INT31-C", "ISO 26262-6": LOOPS})
def counter_too_small(ctx: Context):
    for lp in ctx.model.loops.values():
        v = _var(ctx, lp.counter)
        if v is None or not v.is_integer or not v.int_bits or lp.step is None or lp.step <= 0:
            continue
        bits, signed = v.int_bits, v.is_signed
        vmax = (1 << (bits - 1)) - 1 if signed else (1 << bits) - 1
        if lp.bound is not None:
            never = (lp.cond_op == "<" and lp.bound > vmax) or (lp.cond_op == "<=" and lp.bound >= vmax) or \
                    (lp.cond_op == "!=" and lp.bound > vmax)
            if never:
                yield ctx.finding(
                    "LOOP-01", lp.file, lp.line,
                    f"'{lp.counter_name}' is {v.type} ({bits}-bit, max {vmax}) but the loop runs until "
                    f"'{lp.cond_text}'. The counter wraps to {0 if not signed else -vmax - 1} before it reaches "
                    f"{lp.bound}, so the loop never ends.",
                    f"Declare '{lp.counter_name}' with a type that holds {lp.bound} (e.g. uint16 or uint32), "
                    f"or lower the bound.",
                    function=lp.function, symbol=lp.counter_name)
        elif lp.bound_var and lp.bound_type_bits > bits and lp.cond_op in ("<", "<="):
            b = _var(ctx, lp.bound_var)
            yield ctx.finding(
                "LOOP-01", lp.file, lp.line,
                f"'{lp.counter_name}' is {bits}-bit but its bound '{b.name if b else lp.bound_var}' is "
                f"{lp.bound_type_bits}-bit. If the bound is ever above {vmax}, the counter wraps and the loop "
                f"never ends.",
                f"Give '{lp.counter_name}' the same type as the bound.",
                function=lp.function, symbol=lp.counter_name, severity="Medium", confidence="Medium")


@rule("LOOP-02", "Counter changed inside the loop body", "High",
      {"MISRA C:2012": "Rule 14.2", "CERT C": "-", "ISO 26262-6": LOOPS})
def counter_modified(ctx: Context):
    loops = ctx.model.loops
    for lp in loops.values():
        if not lp.counter or not lp.counter_written_in_body or lp.kind != "for":
            continue
        # writes made by the header of a nested loop with the same counter are reported by LOOP-03
        nested_lines = {o.line for o in loops.values()
                        if o.counter == lp.counter and o.id != lp.id and _inside(loops, o, lp.id)}
        lines = sorted({ln for ln in lp.counter_written_in_body if ln not in nested_lines})
        if not lines:
            continue
        yield ctx.finding(
            "LOOP-02", lp.file, lines[0],
            f"Loop counter '{lp.counter_name}' of the loop on line {lp.line} is also changed inside the body "
            f"(line{'s' if len(lines) > 1 else ''} {', '.join(map(str, lines))}). The number of iterations and the "
            f"values used as indexes are then hard to predict.",
            "Change the counter only in the loop header. Use a separate variable or 'continue' for skips.",
            function=lp.function, symbol=lp.counter_name)


def _inside(loops, lp, ancestor_id) -> bool:
    p = lp.parent
    while p:
        if p == ancestor_id:
            return True
        par = loops.get(p)
        p = par.parent if par else None
    return False


@rule("LOOP-03", "Nested loops share a counter", "High",
      {"MISRA C:2012": "Rule 14.2", "CERT C": "-", "ISO 26262-6": LOOPS})
def shared_counter(ctx: Context):
    loops = ctx.model.loops
    for lp in loops.values():
        if not lp.counter:
            continue
        p = lp.parent
        while p:
            outer = loops.get(p)
            if outer is None:
                break
            if outer.counter == lp.counter:
                yield ctx.finding(
                    "LOOP-03", lp.file, lp.line,
                    f"This loop reuses '{lp.counter_name}', the counter of the enclosing loop on line {outer.line}. "
                    f"The inner loop overwrites the outer counter, so the outer loop repeats or ends early.",
                    "Give the inner loop its own counter variable (e.g. 'j').",
                    function=lp.function, symbol=lp.counter_name)
                break
            p = outer.parent


@rule("LOOP-04", "Unsigned counter can never fail its test", "Critical",
      {"MISRA C:2012": "Rule 14.3, Rule 10.4", "CERT C": "INT30-C", "ISO 26262-6": LOOPS})
def unsigned_wrap(ctx: Context):
    for lp in ctx.model.loops.values():
        v = _var(ctx, lp.counter)
        if v is None or not v.is_integer:
            continue
        if not v.is_signed and lp.bound is not None and (
                (lp.cond_op == ">=" and lp.bound <= 0) or (lp.cond_op == ">" and lp.bound < 0)):
            yield ctx.finding(
                "LOOP-04", lp.file, lp.line,
                f"'{lp.counter_name}' is unsigned, so '{lp.cond_text}' is always true. After 0 the counter wraps "
                f"to its maximum value and the loop indexes far outside any array.",
                f"Count down with 'for ({lp.counter_name} = N; {lp.counter_name} > 0u; {lp.counter_name}--)' and "
                f"use '{lp.counter_name} - 1u' as the index, or use a signed counter.",
                function=lp.function, symbol=lp.counter_name)
        elif lp.bound_signed is not None and lp.bound is None and lp.bound_signed != v.is_signed and lp.bound_var:
            yield ctx.finding(
                "LOOP-04", lp.file, lp.line,
                f"Loop test '{lp.cond_text}' compares a {'signed' if v.is_signed else 'unsigned'} counter with a "
                f"{'signed' if lp.bound_signed else 'unsigned'} bound. Negative values convert to large unsigned "
                f"numbers and change the result.",
                "Use the same signedness for the counter and the bound.",
                function=lp.function, symbol=lp.counter_name, severity="Medium", confidence="Medium")


@rule("LOOP-05", "Loop with no provable bound", "Medium",
      {"MISRA C:2012": "Rule 14.3", "CERT C": "-", "ISO 26262-6": LOOPS})
def unbounded(ctx: Context):
    m = ctx.model
    for lp in m.loops.values():
        fn = ctx.fn(lp.function)
        if fn is None:
            continue
        if lp.infinite_literal and not lp.has_exit:
            if fn.is_entry or fn.name.lower().startswith(("task", "os_task")) or "task" in fn.name.lower():
                continue          # the scheduler's main loop is meant to run forever
            yield ctx.finding(
                "LOOP-05", lp.file, lp.line,
                f"Endless loop in '{fn.name}' with no break, return or goto. If it is reached outside start-up "
                f"code the calling task never gets control back.",
                "Add an exit condition with a timeout counter, or move the endless loop to the scheduler.",
                function=lp.function)
            continue
        if lp.kind in ("while", "do") and not lp.infinite_literal and lp.cond_vars \
                and not lp.has_exit and not lp.cond_changes:
            cond_vars = set(lp.cond_vars)
            if any(m.variables.get(v) is not None and m.variables[v].is_volatile for v in cond_vars):
                continue
            body = [a for a in m.accesses_in(lp.function) if lp.id in a.loops]
            if any(a.kind == CALL for a in body):
                continue
            if any(a.symbol in cond_vars and a.kind in (WRITE, READ_WRITE) for a in body):
                continue
            yield ctx.finding(
                "LOOP-05", lp.file, lp.line,
                f"Nothing inside this loop changes the variables in its test '{lp.cond_text}', and none of them is "
                f"volatile. If the test is true once, the loop never ends (the compiler may also read the value "
                f"only once).",
                "Update the condition inside the loop, make a hardware/ISR flag volatile, and add a timeout.",
                function=lp.function, confidence="Medium")


@rule("LOOP-06", "Floating-point loop counter", "Medium",
      {"MISRA C:2012": "Rule 14.1", "CERT C": "FLP30-C", "ISO 26262-6": LOOPS})
def float_counter(ctx: Context):
    for lp in ctx.model.loops.values():
        v = _var(ctx, lp.counter)
        if v is None or not v.is_float:
            continue
        yield ctx.finding(
            "LOOP-06", lp.file, lp.line,
            f"Loop counter '{lp.counter_name}' is floating point. Rounding errors make the number of iterations "
            f"differ between compilers and targets.",
            f"Count with an integer and compute the float value from it, e.g. 'f = (float32)k * 0.1f'.",
            function=lp.function, symbol=lp.counter_name)
