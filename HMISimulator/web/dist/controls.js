import { decimals, el, enumEntries, enumLabel, formatValue, physMax, physMin } from "./model.js";
export function createWidget(c, sig, api) {
    const s = sig(c.signal);
    if (!s)
        return null;
    switch (c.type) {
        case "button": return buttonWidget(c, s, api);
        case "toggle": return toggleWidget(c, s, api);
        case "selector": return selectorWidget(c, s, api);
        case "slider": return sliderWidget(c, s, api);
        case "number": return numberWidget(c, s, api);
        case "rotary": return rotaryWidget(c, s, sig, api);
        case "touch": return touchWidget(c, s, sig, api);
    }
    return null;
}
const label = (c) => c.label || c.name;
function setValue(api, signal, value) {
    api.send("set", { signal, value });
}
// ---------------------------------------------------------------- button (momentary)
function buttonWidget(c, s, api) {
    const on = c.on_value ?? 1, off = c.off_value ?? 0;
    const b = el("button", { class: "w-button", title: `${s.name}${c.shortcut ? "  [" + c.shortcut + "]" : ""}` }, label(c));
    let held = false;
    const down = (e) => {
        e?.preventDefault();
        if (held)
            return;
        held = true;
        b.classList.add("active");
        setValue(api, s.name, on);
    };
    const up = () => {
        if (!held)
            return;
        held = false;
        b.classList.remove("active");
        setValue(api, s.name, off);
    };
    b.addEventListener("pointerdown", (e) => { b.setPointerCapture(e.pointerId); down(e); });
    b.addEventListener("pointerup", up);
    b.addEventListener("pointercancel", up);
    b.addEventListener("lostpointercapture", up);
    return {
        control: c,
        root: b,
        update(v) {
            b.classList.toggle("lit", (v.get(s.name) ?? off) !== off);
        },
        key(isDown) {
            isDown ? down() : up();
            return true;
        },
    };
}
// ---------------------------------------------------------------- toggle
function toggleWidget(c, s, api) {
    const entries = enumEntries(s);
    const offV = entries.length === 2 ? entries[0].value : c.off_value ?? 0;
    const onV = entries.length === 2 ? entries[1].value : c.on_value ?? 1;
    const input = el("input", { type: "checkbox" });
    const state = el("span", { class: "w-state" });
    const root = el("label", { class: "w-toggle", title: s.name }, input, el("span", { class: "switch" }), el("span", { class: "w-label" }, label(c)), state);
    input.addEventListener("change", () => setValue(api, s.name, input.checked ? onV : offV));
    return {
        control: c,
        root,
        update(v) {
            const x = v.get(s.name) ?? offV;
            input.checked = x === onV;
            state.textContent = formatValue(s, x);
        },
        key(isDown) {
            if (isDown)
                setValue(api, s.name, input.checked ? offV : onV);
            return true;
        },
    };
}
// ---------------------------------------------------------------- selector (enum)
function selectorWidget(c, s, api) {
    const entries = enumEntries(s);
    const root = el("div", { class: "w-selector", title: s.name }, el("div", { class: "w-label" }, label(c)));
    if (entries.length > 6) {
        const sel = el("select");
        for (const e of entries)
            sel.append(el("option", { value: e.value }, e.label));
        sel.addEventListener("change", () => setValue(api, s.name, Number(sel.value)));
        root.append(sel);
        return { control: c, root, update(v) { const x = v.get(s.name); if (x !== undefined && document.activeElement !== sel)
                sel.value = String(x); } };
    }
    const seg = el("div", { class: "segmented" + (s.name.toLowerCase().includes("gear") ? " gear" : "") });
    const buttons = [];
    for (const e of entries) {
        const b = el("button", {}, e.label);
        b.addEventListener("click", () => setValue(api, s.name, e.value));
        seg.append(b);
        buttons.push([e.value, b]);
    }
    root.append(seg);
    return {
        control: c,
        root,
        update(v) {
            const x = v.get(s.name);
            for (const [val, b] of buttons)
                b.classList.toggle("on", val === x);
        },
    };
}
// ---------------------------------------------------------------- slider
function sliderWidget(c, s, api) {
    const min = physMin(s), max = physMax(s);
    const step = c.step && c.step !== 1 ? c.step : (s.factor ?? 1) < 1 ? Math.max(s.factor ?? 1, (max - min) / 1000) : 1;
    const input = el("input", { type: "range", min, max, step });
    const val = el("span", { class: "w-value" });
    const root = el("div", { class: "w-slider", title: s.name }, el("div", { class: "w-row" }, el("span", { class: "w-label" }, label(c)), val), input);
    let dragging = false, lastSent = 0, timer = 0;
    const send = () => {
        lastSent = performance.now();
        setValue(api, s.name, Number(input.value));
    };
    input.addEventListener("input", () => {
        val.textContent = formatValue(s, Number(input.value));
        // throttle to 50 Hz while dragging
        const dt = performance.now() - lastSent;
        clearTimeout(timer);
        if (dt > 20)
            send();
        else
            timer = window.setTimeout(send, 20 - dt);
    });
    input.addEventListener("pointerdown", () => (dragging = true));
    input.addEventListener("pointerup", () => { dragging = false; send(); });
    const nudge = (dir) => {
        const x = Math.min(max, Math.max(min, Number(input.value) + dir * Math.max(step, (max - min) / 20)));
        input.value = String(x);
        send();
    };
    return {
        control: c,
        root,
        update(v) {
            const x = v.get(s.name);
            if (x === undefined)
                return;
            if (!dragging)
                input.value = String(x);
            val.textContent = formatValue(s, x);
        },
        key(isDown) {
            if (isDown)
                nudge(+1);
            return true;
        },
    };
}
// ---------------------------------------------------------------- number
function numberWidget(c, s, api) {
    const input = el("input", { type: "number", min: physMin(s), max: physMax(s), step: s.factor ?? 1 });
    const root = el("div", { class: "w-number", title: s.name }, el("span", { class: "w-label" }, label(c)), input, el("span", { class: "unit" }, s.unit || ""));
    input.addEventListener("change", () => setValue(api, s.name, Number(input.value)));
    return {
        control: c,
        root,
        update(v) {
            const x = v.get(s.name);
            if (x !== undefined && document.activeElement !== input)
                input.value = x.toFixed(decimals(s));
        },
    };
}
// ---------------------------------------------------------------- rotary knob
function rotaryWidget(c, s, sig, api) {
    const NS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", "0 0 120 120");
    svg.classList.add("knob");
    const ring = document.createElementNS(NS, "circle");
    ring.setAttribute("cx", "60");
    ring.setAttribute("cy", "60");
    ring.setAttribute("r", "52");
    ring.setAttribute("class", "knob-ring");
    const body = document.createElementNS(NS, "circle");
    body.setAttribute("cx", "60");
    body.setAttribute("cy", "60");
    body.setAttribute("r", "40");
    body.setAttribute("class", "knob-body");
    const ticks = document.createElementNS(NS, "g");
    for (let i = 0; i < 24; i++) {
        const t = document.createElementNS(NS, "line");
        const a = (i / 24) * Math.PI * 2;
        t.setAttribute("x1", String(60 + Math.sin(a) * 46));
        t.setAttribute("y1", String(60 - Math.cos(a) * 46));
        t.setAttribute("x2", String(60 + Math.sin(a) * 50));
        t.setAttribute("y2", String(60 - Math.cos(a) * 50));
        t.setAttribute("class", "knob-tick");
        ticks.append(t);
    }
    const mark = document.createElementNS(NS, "line");
    mark.setAttribute("x1", "60");
    mark.setAttribute("y1", "60");
    mark.setAttribute("x2", "60");
    mark.setAttribute("y2", "26");
    mark.setAttribute("class", "knob-mark");
    const hub = document.createElementNS(NS, "circle");
    hub.setAttribute("cx", "60");
    hub.setAttribute("cy", "60");
    hub.setAttribute("r", "14");
    hub.setAttribute("class", "knob-hub");
    svg.append(ring, ticks, body, mark, hub);
    const pos = el("div", { class: "knob-pos" });
    const push = c.push_signal ? sig(c.push_signal) : undefined;
    const hint = el("div", { class: "hint" }, "drag or scroll to turn" + (push ? " · click centre to push" : "") + (c.shortcut ? " · ←/→ keys" : ""));
    const root = el("div", { class: "w-rotary", title: s.name }, el("div", { class: "w-label" }, label(c)), svg, pos, hint);
    const rotate = (steps) => {
        if (steps)
            api.send("rotate", { control: c.name, steps });
    };
    svg.addEventListener("wheel", (e) => { e.preventDefault(); rotate(e.deltaY > 0 ? 1 : -1); }, { passive: false });
    let dragAngle = null, acc = 0;
    const angleOf = (e) => {
        const r = svg.getBoundingClientRect();
        return Math.atan2(e.clientX - (r.left + r.width / 2), -(e.clientY - (r.top + r.height / 2)));
    };
    svg.addEventListener("pointerdown", (e) => {
        svg.setPointerCapture(e.pointerId);
        const r = svg.getBoundingClientRect();
        const dx = e.clientX - (r.left + r.width / 2), dy = e.clientY - (r.top + r.height / 2);
        const centre = Math.hypot(dx, dy) < r.width * 0.14;
        if (centre && push) {
            svg.classList.add("pushed");
            api.send("set", { signal: push.name, value: 1 });
            dragAngle = null;
            return;
        }
        dragAngle = angleOf(e);
        acc = 0;
    });
    svg.addEventListener("pointermove", (e) => {
        if (dragAngle === null)
            return;
        const a = angleOf(e);
        let d = a - dragAngle;
        if (d > Math.PI)
            d -= 2 * Math.PI;
        if (d < -Math.PI)
            d += 2 * Math.PI;
        dragAngle = a;
        acc += d;
        const detent = (2 * Math.PI) / 24;
        const steps = Math.trunc(acc / detent);
        if (steps) {
            acc -= steps * detent;
            rotate(steps);
        }
    });
    const release = () => {
        if (svg.classList.contains("pushed") && push) {
            svg.classList.remove("pushed");
            api.send("set", { signal: push.name, value: 0 });
        }
        dragAngle = null;
    };
    svg.addEventListener("pointerup", release);
    svg.addEventListener("pointercancel", release);
    return {
        control: c,
        root,
        update(v) {
            const x = v.get(s.name) ?? 0;
            mark.setAttribute("transform", `rotate(${((x % 24) / 24) * 360} 60 60)`);
            pos.textContent = `position ${formatValue(s, x)}${push && (v.get(push.name) ?? 0) ? " · pushed" : ""}`;
        },
        key(isDown, ev) {
            if (isDown)
                rotate(ev.key === "ArrowLeft" ? -1 : 1);
            return true;
        },
    };
}
// ---------------------------------------------------------------- touch screen
function touchWidget(c, s, sig, api) {
    const xs = c.x_signal ? sig(c.x_signal) : undefined;
    const ys = c.y_signal ? sig(c.y_signal) : undefined;
    const W = xs ? physMax(xs) + 1 : 1920, H = ys ? physMax(ys) + 1 : 720;
    const pad = el("div", { class: "touchpad" });
    pad.style.aspectRatio = `${W} / ${H}`;
    const dot = el("div", { class: "touch-dot" });
    const coords = el("div", { class: "touch-coords" });
    pad.append(dot, coords);
    const root = el("div", { class: "w-touch", title: s.name }, el("div", { class: "w-label" }, `${label(c)} · ${W}×${H}`), pad);
    const on = c.on_value ?? 1, off = c.off_value ?? 0;
    const moving = Object.entries(s.enum || {}).find(([, l]) => l.toLowerCase() === "moving");
    const movingVal = moving ? Number(moving[0]) : on;
    let down = false;
    const xy = (e) => {
        const r = pad.getBoundingClientRect();
        return [Math.round(Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * (W - 1)), Math.round(Math.min(1, Math.max(0, (e.clientY - r.top) / r.height)) * (H - 1))];
    };
    const send = (x, y, state) => {
        const values = { [s.name]: state };
        if (xs)
            values[xs.name] = x;
        if (ys)
            values[ys.name] = y;
        api.send("set", { values });
    };
    pad.addEventListener("pointerdown", (e) => {
        pad.setPointerCapture(e.pointerId);
        down = true;
        const [x, y] = xy(e);
        send(x, y, on);
    });
    let last = 0;
    pad.addEventListener("pointermove", (e) => {
        if (!down || performance.now() - last < 20)
            return;
        last = performance.now();
        const [x, y] = xy(e);
        send(x, y, movingVal);
    });
    const up = (e) => {
        if (!down)
            return;
        down = false;
        const [x, y] = xy(e);
        send(x, y, off);
    };
    pad.addEventListener("pointerup", up);
    pad.addEventListener("pointercancel", up);
    return {
        control: c,
        root,
        update(v) {
            const x = xs ? v.get(xs.name) ?? 0 : 0, y = ys ? v.get(ys.name) ?? 0 : 0;
            const st = v.get(s.name) ?? off;
            dot.style.left = `${(x / (W - 1)) * 100}%`;
            dot.style.top = `${(y / (H - 1)) * 100}%`;
            dot.classList.toggle("down", st !== off);
            coords.textContent = `${x}, ${y} · ${enumLabel(s, st) ?? st}`;
        },
    };
}
