"""MSR rules: further MISRA C:2012 guidelines that are decidable from the extracted model.

ProAnaly is not a certified MISRA checker; these rules cover a useful, well-defined subset."""
from __future__ import annotations

from ..engine import Context, rule


def _m(rule_no: str) -> dict:
    return {"MISRA C:2012": rule_no}


def _events(ctx: Context, kind: str):
    return (ev for ev in ctx.model.events if ev.kind == kind)


@rule("MSR-2.7", "Unused function parameter", "Low", _m("Rule 2.7"))
def unused_param(ctx: Context):
    m = ctx.model
    for fn in m.functions.values():
        if not fn.is_defined or fn.in_header or fn.is_isr:
            continue
        for p in fn.params:
            if not m.accesses_of(p):
                v = m.variables.get(p)
                name = v.name if v else p
                yield ctx.finding(
                    "MSR-2.7", fn.file, v.line if v else fn.line,
                    f"Parameter '{name}' of {fn.name}() is never used.",
                    f"Remove '{name}' or, if the signature is fixed by an interface, write '(void){name};' with a "
                    f"comment saying why.",
                    function=fn.id, symbol=name)


@rule("MSR-10.4", "Operands of different signedness", "Medium", _m("Rule 10.4"))
def sign_mix(ctx: Context):
    for ev in _events(ctx, "sign_mix"):
        d = ev.data
        yield ctx.finding(
            "MSR-10.4", ev.file, ev.line,
            f"'{d['left']}' ({d['left_type']}) and '{d['right']}' ({d['right_type']}) are combined with '{d['op']}'. "
            f"The signed value is converted to unsigned, so a negative number becomes a huge positive one.",
            "Cast one operand explicitly so both have the same signedness, after checking the signed value is "
            "not negative.",
            function=ev.function, symbol=d["left"])


_CAST = {
    "obj_to_obj": ("MSR-11.3", "a pointer to a different object type",
                   "Access the data through the original type, or copy it with memcpy() into a variable of the "
                   "target type, to avoid alignment faults and aliasing problems."),
    "int_to_ptr": ("MSR-11.4", "an integer to a pointer",
                   "Keep hardware addresses in one register-definition header (volatile struct overlays) and "
                   "document the deviation there."),
    "ptr_to_int": ("MSR-11.4", "a pointer to an integer",
                   "Use uintptr_t only where unavoidable and document it as a deviation."),
    "void_to_obj": ("MSR-11.5", "void * to an object pointer",
                    "Give the API a typed pointer instead of void *, or check the alignment before the cast."),
    "drop_const": ("MSR-11.8", "a pointer that removes const or volatile",
                   "Keep the qualifier on the target type; writing through it breaks read-only data."),
}


@rule("MSR-11.3", "Cast between pointers to different object types", "Medium", _m("Rule 11.3"))
def cast_obj(ctx: Context):
    yield from _casts(ctx, "MSR-11.3")


@rule("MSR-11.4", "Cast between a pointer and an integer", "Low", _m("Rule 11.4"))
def cast_int(ctx: Context):
    yield from _casts(ctx, "MSR-11.4")


@rule("MSR-11.5", "Cast from void pointer to object pointer", "Low", _m("Rule 11.5"))
def cast_void(ctx: Context):
    yield from _casts(ctx, "MSR-11.5")


@rule("MSR-11.8", "Cast removes const or volatile", "Medium", _m("Rule 11.8"))
def cast_qual(ctx: Context):
    yield from _casts(ctx, "MSR-11.8")


def _casts(ctx: Context, rid: str):
    for ev in _events(ctx, "ptr_cast"):
        r, what, fix = _CAST.get(ev.data.get("how"), (None, "", ""))
        if r != rid:
            continue
        yield ctx.finding(
            rid, ev.file, ev.line,
            f"Cast from {what}: '{ev.data.get('frm')}' to '{ev.data.get('to')}'.", fix,
            function=ev.function, symbol=ev.data.get("to", ""))


@rule("MSR-13.5", "Right operand of && or || has side effects", "Medium", _m("Rule 13.5"))
def logical_side_effect(ctx: Context):
    for ev in _events(ctx, "logical_side_effect"):
        yield ctx.finding(
            "MSR-13.5", ev.file, ev.line,
            f"'{ev.data['right']}' on the right of '{ev.data['op']}' changes state, but it only runs when the left "
            f"side does not decide the result.",
            "Do the call or assignment in its own statement before the condition.",
            function=ev.function, symbol=ev.data["right"][:40])


@rule("MSR-14.4", "Condition is not essentially Boolean", "Low", _m("Rule 14.4"))
def non_bool(ctx: Context):
    for ev in _events(ctx, "non_bool_cond"):
        e = ev.data["expr"]
        yield _patch(ctx, ctx.finding(
            "MSR-14.4", ev.file, ev.line,
            f"The {ev.data['construct']} condition '{e}' is a number or pointer, not a comparison.",
            f"Compare explicitly, for example '({e} != 0u)' or '({e} != NULL_PTR)'.",
            function=ev.function, symbol=e[:40]), ev, f"({e})",
            f"({e} != NULL)" if ev.data.get("is_ptr") else f"({e} != 0u)" if ev.data.get("unsigned") else f"({e} != 0)")


@rule("MSR-15.5", "Function has more than one return", "Low", _m("Rule 15.5"))
def multi_return(ctx: Context):
    for fn in ctx.model.functions.values():
        if fn.is_defined and not fn.in_header and fn.returns > 1:
            yield ctx.finding(
                "MSR-15.5", fn.file, fn.line,
                f"{fn.name}() has {fn.returns} return statements; a single exit point makes the flow easier to "
                f"review and to instrument.",
                "Store the result in a local and return it once at the end.",
                function=fn.id, symbol=fn.name)


@rule("MSR-15.7", "else-if chain without final else", "Low", _m("Rule 15.7"))
def elseif(ctx: Context):
    for ev in _events(ctx, "elseif_no_else"):
        yield ctx.finding(
            "MSR-15.7", ev.file, ev.line,
            f"This if / else if chain ({ev.data['branches']} branches) has no final else, so the 'none matched' "
            f"case is not handled visibly.",
            "Add a final 'else { }' that handles or reports the unexpected case (a comment is enough when "
            "nothing must happen).",
            function=ev.function)


@rule("MSR-16.3", "switch clause falls through", "Medium", _m("Rule 16.3"))
def fallthrough(ctx: Context):
    for ev in _events(ctx, "fallthrough"):
        yield ctx.finding(
            "MSR-16.3", ev.file, ev.line,
            "This case runs into the next one because it does not end with break.",
            "End the clause with 'break;'. If falling through is intended, merge the case labels instead.",
            function=ev.function)


@rule("MSR-17.1", "stdarg.h features used", "Medium", _m("Rule 17.1"))
def stdarg(ctx: Context):
    for ev in _events(ctx, "stdarg"):
        yield ctx.finding(
            "MSR-17.1", ev.file, ev.line,
            f"'{ev.data['name']}' uses variable arguments, whose types the compiler cannot check.",
            "Replace the variadic function with fixed parameters or a struct.",
            function=ev.function, symbol=ev.data["name"])


@rule("MSR-17.7", "Return value ignored", "Low", _m("Rule 17.7"))
def discarded(ctx: Context):
    for ev in _events(ctx, "discarded_return"):
        n = ev.data["name"]
        f = ctx.finding(
            "MSR-17.7", ev.file, ev.line,
            f"The {ev.data['type']} returned by {n}() is ignored; if it reports an error, the error is lost.",
            f"Check the result, or write '(void){n}(...)' to show that ignoring it is intended.",
            function=ev.function, symbol=n)
        raw = ctx.raw_line(ev.file, ev.line)
        if raw is not None and raw.lstrip().startswith(n + "("):
            ind = raw[:len(raw) - len(raw.lstrip())]
            f.patch = {"file": ev.file, "line": ev.line, "old": raw, "new": ind + "(void)" + raw.lstrip()}
        yield f


@rule("MSR-19.2", "union used", "Low", _m("Rule 19.2"))
def union(ctx: Context):
    for ev in _events(ctx, "union"):
        yield ctx.finding(
            "MSR-19.2", ev.file, ev.line,
            f"Union '{ev.data['name']}' lets the same bytes be read as different types; the result depends on "
            f"the compiler and endianness.",
            "Use explicit shifts and masks (or memcpy) to convert between representations, or document the "
            "deviation.",
            symbol=ev.data["name"])


@rule("MSR-21.6", "Standard I/O used", "Medium", _m("Rule 21.6"))
def stdio(ctx: Context):
    seen = set()
    for ev in _events(ctx, "stdio"):
        if (ev.file, ev.line) in seen:
            continue
        seen.add((ev.file, ev.line))
        yield ctx.finding(
            "MSR-21.6", ev.file, ev.line,
            f"{ev.data['name']}() from <stdio.h> has unspecified and implementation-defined behaviour and large "
            f"stack use.",
            "Use the project's trace/DET module or a bounded formatter instead.",
            function=ev.function, symbol=ev.data["name"])


@rule("MSR-D4.9", "Function-like macro", "Low", _m("Directive 4.9"))
def fn_macro(ctx: Context):
    for mc in ctx.model.macros.values():
        if mc.function_like and mc.expansions and not mc.file.startswith("<"):
            yield ctx.finding(
                "MSR-D4.9", mc.file, mc.line,
                f"'{mc.name}{mc.params if mc.params.startswith('(') else '(' + mc.params + ')'}' is a function-like macro (used {mc.expansions}x): its arguments may be "
                f"evaluated more than once and are not type-checked.",
                f"Replace it with a 'static inline' function where possible.",
                symbol=mc.name)


def _patch(ctx: Context, f, ev, old_part: str, new_part):
    raw = ctx.raw_line(ev.file, ev.line)
    if new_part and raw is not None and raw.count(old_part) == 1:
        f.patch = {"file": ev.file, "line": ev.line, "old": raw, "new": raw.replace(old_part, new_part)}
    return f
