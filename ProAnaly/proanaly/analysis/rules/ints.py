"""INT rules: overflow and narrowing, shift width, division by zero."""
from __future__ import annotations

from ..engine import Context, rule

TYPES = "ISO 26262-6 Table 1 (1c) strong typing, Table 6 (1g) no implicit conversions"


@rule("INT-01", "Overflow or value lost in conversion", "High",
      {"MISRA C:2012": "Rule 10.3", "CERT C": "INT31-C", "ISO 26262-6": TYPES})
def conversion(ctx: Context):
    for ev in ctx.model.events:
        if ev.kind == "const_overflow":
            d = ev.data
            rng = f"{-(1 << (d['bits'] - 1))} to {(1 << (d['bits'] - 1)) - 1}" if d["signed"] \
                else f"0 to {(1 << d['bits']) - 1}"
            stored = d["value"] % (1 << d["bits"])
            if d["signed"] and stored >= 1 << (d["bits"] - 1):
                stored -= 1 << d["bits"]
            yield ctx.finding(
                "INT-01", ev.file, ev.line,
                f"Value {d['value']} does not fit in {d['type']} ({rng}). It is silently stored as {stored}.",
                f"Use a wider type, or check the value range before storing it.",
                function=ev.function)
        elif ev.kind == "narrowing":
            d = ev.data
            yield ctx.finding(
                "INT-01", ev.file, ev.line,
                f"A {d['from_bits']}-bit value is stored in {d['type']} ({d['to_bits']}-bit) without a cast. "
                f"The upper bits are lost if the value is out of range.",
                "Check the range first and add an explicit cast to show the narrowing is intended.",
                function=ev.function, severity="Medium", confidence="Medium")


@rule("INT-02", "Shift by negative or by type width or more", "High",
      {"MISRA C:2012": "Rule 12.2", "CERT C": "INT34-C", "ISO 26262-6": TYPES})
def shifts(ctx: Context):
    for ev in ctx.model.events:
        if ev.kind != "shift":
            continue
        amount, bits = ev.data["amount"], ev.data["bits"]
        if amount < 0 or (bits and amount >= bits):
            yield ctx.finding(
                "INT-02", ev.file, ev.line,
                f"Shift by {amount} on a {bits}-bit value is undefined behaviour in C. Targets give different "
                f"results (often the shift count is masked, so '1u << 32' gives 1).",
                f"Keep shift counts between 0 and {bits - 1}, or use a wider type (e.g. uint64) for the operand.",
                function=ev.function)


@rule("INT-03", "Division or modulo by zero", "High",
      {"MISRA C:2012": "Directive 4.1", "CERT C": "INT33-C", "ISO 26262-6": "ISO 26262-6 Table 1 (1d) defensive implementation"})
def division(ctx: Context):
    for ev in ctx.model.events:
        if ev.kind != "div":
            continue
        d = ev.data
        if d["divisor"] == 0:
            yield ctx.finding(
                "INT-03", ev.file, ev.line, "Division by the constant zero: the CPU traps or returns garbage.",
                "Fix the divisor.", function=ev.function, severity="Critical")
        elif d["is_param"] and not d["checked"]:
            yield ctx.finding(
                "INT-03", ev.file, ev.line,
                f"Parameter '{d['var_name']}' is used as a divisor without a zero check in this function. "
                f"A caller passing 0 causes a divide-by-zero trap.",
                f"Check '{d['var_name']} != 0' before dividing and return a defined fallback value.",
                function=ev.function, severity="Medium", confidence="Medium")
