// Types of the engine's control API (see docs/CONTROL_API.md) and value formatting helpers.
// ---------------------------------------------------------------- helpers
export function physMin(s) {
    if (s.minimum !== undefined)
        return s.minimum;
    const f = s.factor ?? 1, o = s.offset ?? 0;
    if (s.value_type === "float32" || s.value_type === "float64")
        return -1e6;
    const rawMin = s.value_type === "signed" ? -(2 ** (s.length - 1)) : 0;
    const rawMax = s.value_type === "signed" ? 2 ** (s.length - 1) - 1 : 2 ** s.length - 1;
    return Math.min(rawMin * f + o, rawMax * f + o);
}
export function physMax(s) {
    if (s.maximum !== undefined)
        return s.maximum;
    const f = s.factor ?? 1, o = s.offset ?? 0;
    if (s.value_type === "float32" || s.value_type === "float64")
        return 1e6;
    const rawMin = s.value_type === "signed" ? -(2 ** (s.length - 1)) : 0;
    const rawMax = s.value_type === "signed" ? 2 ** (s.length - 1) - 1 : 2 ** s.length - 1;
    return Math.max(rawMin * f + o, rawMax * f + o);
}
export function enumLabel(s, v) {
    if (!s.enum)
        return undefined;
    const raw = (v - (s.offset ?? 0)) / (s.factor ?? 1);
    const r = Math.round(raw);
    if (Math.abs(raw - r) > 1e-9)
        return undefined;
    return s.enum[String(r)];
}
export function enumEntries(s) {
    if (!s.enum)
        return [];
    return Object.entries(s.enum)
        .map(([k, label]) => ({ value: Number(k) * (s.factor ?? 1) + (s.offset ?? 0), label }))
        .sort((a, b) => a.value - b.value);
}
export function decimals(s) {
    const f = s.factor ?? 1;
    if (Number.isInteger(f))
        return 0;
    return Math.min(4, Math.max(0, -Math.floor(Math.log10(f))));
}
export function formatValue(s, v) {
    if (v === undefined || v === null || Number.isNaN(v))
        return "—";
    if (!s)
        return String(v);
    const l = enumLabel(s, v);
    if (l !== undefined)
        return l;
    const txt = v.toFixed(decimals(s));
    return s.unit ? `${txt} ${s.unit}` : txt;
}
export function el(tag, attrs = {}, ...children) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
        if (v === undefined || v === false)
            continue;
        if (k === "class")
            e.className = String(v);
        else if (k === "text")
            e.textContent = String(v);
        else
            e.setAttribute(k, v === true ? "" : String(v));
    }
    for (const c of children) {
        if (c === null || c === undefined)
            continue;
        e.append(typeof c === "string" ? document.createTextNode(c) : c);
    }
    return e;
}
