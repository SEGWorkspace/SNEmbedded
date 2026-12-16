// Signal Mapper: connect the fixed HMI signals to a customer's vehicle signals by drawing wires,
// edit each conversion, check the mapping live and generate the files for a HIL run.
//
//   left   HMI signals (canonical database of the running engine)
//   right  customer signals (JSON or DBC, loaded through the engine)
//   wires  one per HMI-signal/vehicle-signal pair of a rule (TX gold, RX green, errors red)
//   right  rule editor with live preview, check results and coverage
//
// The profile is kept in exactly the connector file format (docs/VEHICLE_CONNECTOR.md); the
// engine does all parsing, checking, previewing and file writing (mapper_* API commands).
import { HmiApi } from "./api.js";
import { el, enumEntries } from "./model.js";
const STEP_ORDER = ["unit", "map", "scale", "offset", "lookup", "invert", "threshold", "round", "clamp"];
const KINDS = ["direct", "encode", "decode", "pack_bits", "unpack_bits", "const"];
const STORE = "hmisim.mapper.v1";
// ---------------------------------------------------------------- state
const api = new HmiApi(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host || "localhost:8600"}/api/ws`);
let hmiModel = null;
let vehicle = null;
let profile = emptyProfile();
let target = { type: "udp", protocol: "soad", remote: "192.168.1.20:50000", listen: "0.0.0.0:50001" };
let units = [];
let folder = "";
let selected = null;
let issues = [];
let summaries = new Map(); // "tx[3]" -> summary
const errRules = new Set();
const undoStack = [];
const hmiSigs = new Map();
const vehSigs = new Map();
const rows = new Map(); // "h:Name" / "v:Name"
const collapsed = new Set();
const $ = (id) => document.getElementById(id);
function emptyProfile() {
    return { connector: { name: "", customer: "", version: "1.0" }, vehicle_db: "vehicle.json", tx: [], rx: [] };
}
const list = (x) => (x === undefined ? [] : Array.isArray(x) ? x : [x]);
const kindOf = (r) => r.kind ?? "direct";
const key = (dir, i) => `${dir}[${i}]`;
const norm = (s) => s.toLowerCase().replace(/[^a-z0-9]/g, "");
// ---------------------------------------------------------------- startup
api.on("open", async () => {
    setConn(true);
    try {
        const hello = await api.request("hello");
        hmiModel = hello.model;
        const info = await api.request("mapper_info");
        units = info.units;
        folder = info.folder;
        $("hmi-name").textContent = `${hmiModel.database.name} v${hmiModel.database.version}`;
        indexHmi();
        restore();
        renderAll();
        if (vehicle)
            scheduleCheck(0);
    }
    catch (e) {
        toast(`Engine not ready: ${e.message}`, "error");
    }
});
api.on("close", () => setConn(false));
api.connect();
function setConn(ok) {
    const d = $("conn");
    d.className = "dot " + (ok ? "ok" : "bad");
    d.title = ok ? "Connected to the engine" : "Not connected to the engine";
}
function indexHmi() {
    hmiSigs.clear();
    for (const p of hmiModel.pdus)
        for (const s of p.signals)
            hmiSigs.set(s.name, { def: { ...s, pdu: p.name }, pdu: p, side: "h", dir: p.direction, e2e: isE2e(p, s.name) });
}
function indexVehicle() {
    vehSigs.clear();
    if (!vehicle)
        return;
    for (const p of vehicle.view.pdus)
        for (const s of p.signals)
            vehSigs.set(s.name, { def: { ...s, pdu: p.name }, pdu: p, side: "v", dir: p.direction, e2e: isE2e(p, s.name) });
}
function isE2e(p, n) {
    return !!p.e2e && (p.e2e.counter_signal === n || p.e2e.crc_signal === n);
}
// ---------------------------------------------------------------- persistence and undo
function save() {
    const s = { profile, vehicle, target };
    try {
        localStorage.setItem(STORE, JSON.stringify(s));
    }
    catch {
        /* storage full or disabled: the mapping still works for this session */
    }
}
function restore() {
    try {
        const s = JSON.parse(localStorage.getItem(STORE) || "null");
        if (!s)
            return;
        profile = s.profile ?? emptyProfile();
        vehicle = s.vehicle ?? null;
        target = s.target ?? target;
        indexVehicle();
    }
    catch {
        /* ignore a damaged autosave */
    }
}
function snapshot() {
    undoStack.push(JSON.stringify({ profile, vehicle: vehicle ? { raw: vehicle.raw, view: vehicle.view, name: vehicle.name } : null }));
    if (undoStack.length > 60)
        undoStack.shift();
}
function undo() {
    const s = undoStack.pop();
    if (!s)
        return toast("Nothing to undo");
    const o = JSON.parse(s);
    profile = o.profile;
    vehicle = o.vehicle;
    indexVehicle();
    if (selected && !ruleAt(selected.dir, selected.index))
        selected = null;
    changed(false);
    renderAll();
}
// every change to the mapping goes through here
function changed(withSnapshot = true, before) {
    if (withSnapshot && before) {
        undoStack.push(before);
        if (undoStack.length > 60)
            undoStack.shift();
    }
    save();
    scheduleCheck();
}
function editMut(fn) {
    mutate(fn);
    renderEditor();
    renderLists();
}
function mutate(fn) {
    const before = JSON.stringify({ profile, vehicle: vehicle ? { raw: vehicle.raw, view: vehicle.view, name: vehicle.name } : null });
    fn();
    changed(true, before);
}
// ---------------------------------------------------------------- check (engine)
let checkTimer = 0;
function scheduleCheck(ms = 250) {
    clearTimeout(checkTimer);
    checkTimer = window.setTimeout(runCheck, ms);
}
async function runCheck() {
    if (!vehicle) {
        issues = [];
        renderIssues();
        return;
    }
    try {
        const r = await api.request("mapper_check", { profile, vehicle_db: vehicle.raw });
        issues = r.issues;
        summaries = new Map(r.rules.map((x) => [key(x.dir, x.index), x.summary]));
        errRules.clear();
        for (const i of issues)
            if (i.level === "error" && /^(tx|rx)\[\d+\]$/.test(i.where))
                errRules.add(i.where);
        $("check-sub").textContent = `${r.errors} errors · ${r.warnings} warnings`;
    }
    catch (e) {
        issues = [{ level: "error", where: "engine", message: e.message }];
    }
    renderIssues();
    renderLists();
    if (selected)
        renderEditorSummary();
}
// ---------------------------------------------------------------- rendering
function renderAll() {
    const c = profile.connector;
    $("f-name").value = c.name ?? "";
    $("f-customer").value = c.customer ?? "";
    $("f-version").value = c.version ?? "";
    $("veh-name").textContent = vehicle ? vehicle.name : "no customer database";
    $("veh-sub").textContent = vehicle ? `${vehicle.name} · ${vehicle.view.pdus.length} PDUs` : "customer · target side";
    renderLists();
    renderEditor();
    renderIssues();
}
// usage of every signal: rule keys
function usage() {
    const m = new Map();
    const add = (k, rk) => m.set(k, [...(m.get(k) ?? []), rk]);
    for (const dir of ["tx", "rx"])
        profile[dir].forEach((r, i) => {
            const rk = key(dir, i);
            for (const f of list(r.from))
                add((dir === "tx" ? "h:" : "v:") + f, rk);
            for (const t of list(r.to))
                add((dir === "tx" ? "v:" : "h:") + t, rk);
        });
    return m;
}
function renderLists() {
    const use = usage();
    rows.clear();
    renderSide("h", $("list-hmi"), hmiModel?.pdus ?? [], use);
    $("veh-empty").hidden = !!vehicle;
    if (vehicle)
        renderSide("v", $("list-veh"), vehicle.view.pdus, use);
    else
        $("list-veh").replaceChildren($("veh-empty"));
    drawWires();
}
function renderSide(side, box, pdus, use) {
    const q = $(side === "h" ? "q-hmi" : "q-veh").value.trim().toLowerCase();
    const dirF = $(side === "h" ? "dir-hmi" : "dir-veh").value;
    const unOnly = $(side === "h" ? "un-hmi" : "un-veh").checked;
    const keep = side === "v" ? [$("veh-empty")] : [];
    const out = [];
    const sel = selected ? key(selected.dir, selected.index) : "";
    for (const p of pdus) {
        if (dirF && p.direction !== dirF)
            continue;
        const sigs = p.signals.filter((s) => {
            if (q && !`${s.name} ${s.vss ?? ""} ${p.name}`.toLowerCase().includes(q))
                return false;
            if (unOnly && (use.get(`${side}:${s.name}`)?.length || isE2e(p, s.name)))
                return false;
            return true;
        });
        if (!sigs.length)
            continue;
        const pk = `${side}:${p.name}`;
        const mappedCount = p.signals.filter((s) => use.get(`${side}:${s.name}`)?.length).length;
        const head = el("div", { class: "pdu-head" }, el("span", { class: "caret" }, collapsed.has(pk) ? "▸" : "▾"), el("span", { class: "dir " + p.direction }, p.direction.toUpperCase()), el("span", { class: "nm" }, p.name), el("span", { class: "id" }, p.id), el("span", { class: "cnt" }, `${mappedCount}/${p.signals.length}`));
        if (side === "v") {
            const flip = el("button", { class: "flip", title: "Swap direction: TX (simulator sends) or RX (target sends). Use it to fix DBC imports." }, "⇄");
            flip.addEventListener("click", (e) => {
                e.stopPropagation();
                flipPdu(p.name);
            });
            head.insertBefore(flip, head.querySelector(".cnt"));
        }
        head.addEventListener("click", () => {
            collapsed.has(pk) ? collapsed.delete(pk) : collapsed.add(pk);
            renderLists();
        });
        head.dataset.pdu = p.name;
        out.push(head);
        rows.set(`${side}#${p.name}`, head);
        if (collapsed.has(pk))
            continue;
        for (const s of sigs) {
            const rk = use.get(`${side}:${s.name}`) ?? [];
            const e2e = isE2e(p, s.name);
            const info = [s.unit, s.enum ? `${Object.keys(s.enum).length} labels` : "", s.length === 1 ? "1 bit" : `${s.length} bit`, s.vss ?? ""]
                .filter(Boolean).join(" · ");
            const row = el("div", {
                class: `sig-row ${p.direction}${rk.length ? " mapped" : ""}${rk.some((k) => errRules.has(k)) ? " err" : ""}${rk.includes(sel) ? " sel" : ""}${e2e ? " e2e" : ""}`,
                title: `${s.name}\n${p.name} ${p.id} ${p.direction.toUpperCase()}${s.description ? "\n" + s.description : ""}${e2e ? "\nE2E counter/CRC: set by the engine" : ""}`,
            }, el("div", {}, el("div", { class: "nm" }, s.name), el("div", { class: "info" }, e2e ? "E2E protection · set by the engine" : info)), rk.length ? el("span", { class: "badge" }, String(rk.length)) : el("span", {}));
            row.dataset.side = side;
            row.dataset.sig = s.name;
            if (!e2e) {
                const port = el("span", { class: "port", title: "Drag to a signal on the other side" });
                row.append(port);
                port.addEventListener("pointerdown", (ev) => startDrag(ev, side, s.name));
            }
            if (pending && pending.side === side && pending.name === s.name)
                row.classList.add("pending");
            row.addEventListener("click", () => onRowClick(side, s.name, rk));
            rows.set(`${side}:${s.name}`, row);
            out.push(row);
        }
    }
    box.replaceChildren(...keep, ...out);
    if (side === "v")
        $("veh-empty").hidden = true;
}
function flipPdu(name) {
    if (!vehicle)
        return;
    mutate(() => {
        for (const coll of [vehicle.raw.pdus, vehicle.view.pdus])
            for (const p of coll)
                if (p.name === name)
                    p.direction = p.direction === "tx" ? "rx" : "tx";
        indexVehicle();
    });
    toast(`${name} is now ${vehSigs.get(vehicle.view.pdus.find((p) => p.name === name).signals[0]?.name ?? "")?.dir.toUpperCase() ?? ""}`);
    renderLists();
}
// ---------------------------------------------------------------- wires
let wireFrame = 0;
function drawWires() {
    cancelAnimationFrame(wireFrame);
    wireFrame = requestAnimationFrame(drawWiresNow);
}
function anchor(side, name) {
    const board = $("board").getBoundingClientRect();
    const listEl = $(side === "h" ? "list-hmi" : "list-veh");
    const lr = listEl.getBoundingClientRect();
    let row = rows.get(`${side}:${name}`);
    let off = false;
    if (!row) {
        const s = (side === "h" ? hmiSigs : vehSigs).get(name);
        row = s ? rows.get(`${side}#${s.pdu.name}`) : undefined; // collapsed PDU: point at its header
        off = true;
        if (!row)
            return null;
    }
    const rr = row.getBoundingClientRect();
    let y = rr.top + rr.height / 2;
    if (y < lr.top + 4 || y > lr.bottom - 4)
        off = true;
    y = Math.min(Math.max(y, lr.top + 4), lr.bottom - 4);
    const x = side === "h" ? lr.right - 1 : lr.left + 1;
    return { x: x - board.left, y: y - board.top, off };
}
function curve(a, b) {
    const dx = Math.max(40, (b.x - a.x) * 0.5);
    return `M${a.x},${a.y} C${a.x + dx},${a.y} ${b.x - dx},${b.y} ${b.x},${b.y}`;
}
function drawWiresNow() {
    const svg = $("wires");
    const ns = "http://www.w3.org/2000/svg";
    const parts = [];
    const sel = selected ? key(selected.dir, selected.index) : "";
    let label = null;
    for (const dir of ["tx", "rx"])
        profile[dir].forEach((r, i) => {
            const rk = key(dir, i);
            const hs = list(dir === "tx" ? r.from : r.to), vs = list(dir === "tx" ? r.to : r.from);
            for (const h of hs)
                for (const v of vs) {
                    const a = anchor("h", h), b = anchor("v", v);
                    if (!a || !b)
                        continue;
                    const d = curve(a, b);
                    const p = document.createElementNS(ns, "path");
                    p.setAttribute("d", d);
                    p.setAttribute("class", `${dir}${errRules.has(rk) ? " err" : ""}${a.off || b.off ? " off" : ""}${rk === sel ? " sel" : ""}`);
                    const hit = document.createElementNS(ns, "path");
                    hit.setAttribute("d", d);
                    hit.setAttribute("class", "hit");
                    const t = document.createElementNS(ns, "title");
                    t.textContent = `${dir.toUpperCase()} ${hs.join(", ")} ${dir === "tx" ? "→" : "←"} ${vs.join(", ")}\n${summaries.get(rk) ?? ""}`;
                    hit.append(t);
                    hit.addEventListener("click", () => select(dir, i));
                    parts.push(p, hit);
                    if (rk === sel && !label) {
                        const txt = document.createElementNS(ns, "text");
                        txt.setAttribute("x", String((a.x + b.x) / 2));
                        txt.setAttribute("y", String((a.y + b.y) / 2 - 6));
                        txt.setAttribute("text-anchor", "middle");
                        txt.textContent = (summaries.get(rk) ?? kindOf(r)).slice(0, 40);
                        label = txt;
                    }
                }
        });
    if (drag) {
        const p = document.createElementNS(ns, "path");
        p.setAttribute("d", curve(drag.side === "h" ? drag.a : drag.b, drag.side === "h" ? drag.b : drag.a));
        p.setAttribute("class", "drag");
        parts.push(p);
    }
    if (label)
        parts.push(label);
    svg.replaceChildren(...parts);
}
// ---------------------------------------------------------------- connecting
let drag = null;
let pending = null;
let dropRow = null;
function startDrag(ev, side, name) {
    ev.preventDefault();
    ev.stopPropagation();
    const a = anchor(side, name);
    if (!a)
        return;
    drag = { side, name, a, b: { ...a }, moved: false };
    $("board").classList.add("dragging");
    const board = $("board").getBoundingClientRect();
    const move = (e) => {
        if (!drag)
            return;
        drag.b = { x: e.clientX - board.left, y: e.clientY - board.top };
        if (Math.abs(drag.b.x - drag.a.x) + Math.abs(drag.b.y - drag.a.y) > 6)
            drag.moved = true;
        const over = document.elementFromPoint(e.clientX, e.clientY)?.closest(".sig-row");
        dropRow?.classList.remove("drop");
        dropRow = over && over.dataset.side !== side ? over : null;
        dropRow?.classList.add("drop");
        drawWiresNow();
    };
    const up = (e) => {
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", up);
        $("board").classList.remove("dragging");
        dropRow?.classList.remove("drop");
        dropRow = null;
        const d = drag;
        drag = null;
        if (!d)
            return;
        if (!d.moved) {
            // click on a port: pick it, then click a port or row on the other side
            if (pending && pending.side !== side) {
                const p = pending;
                pending = null;
                connect(p.side === "h" ? p.name : name, p.side === "h" ? name : p.name);
            }
            else {
                pending = pending && pending.name === name ? null : { side, name };
                renderLists();
                if (pending)
                    toast(`Now click the signal on the ${side === "h" ? "vehicle" : "HMI"} side to connect ${name}`);
            }
            return;
        }
        const over = document.elementFromPoint(e.clientX, e.clientY)?.closest(".sig-row");
        if (over && over.dataset.side && over.dataset.side !== side && over.dataset.sig) {
            connect(side === "h" ? name : over.dataset.sig, side === "h" ? over.dataset.sig : name);
        }
        else
            drawWires();
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
}
function onRowClick(side, name, rk) {
    if (pending && pending.side !== side) {
        const p = pending;
        pending = null;
        connect(p.side === "h" ? p.name : name, p.side === "h" ? name : p.name);
        return;
    }
    if (rk.length) {
        const cur = selected ? key(selected.dir, selected.index) : "";
        const next = rk[(rk.indexOf(cur) + 1) % rk.length];
        const m = /^(tx|rx)\[(\d+)\]$/.exec(next);
        select(m[1], Number(m[2]));
    }
}
async function connect(h, v) {
    const hs = hmiSigs.get(h), vs = vehSigs.get(v);
    if (!hs || !vs)
        return;
    if (hs.e2e || vs.e2e)
        return toast("E2E counter and CRC signals are set by the engine and cannot be mapped", "error");
    if (hs.dir !== vs.dir) {
        return toast(hs.dir === "tx"
            ? `${h} is sent by the simulator, but ${v} comes from the target. Connect it to a vehicle TX signal (or swap ${vs.pdu.name} with ⇄).`
            : `${h} is feedback from the target, but ${v} is sent by the simulator. Connect it to a vehicle RX signal (or swap ${vs.pdu.name} with ⇄).`, "error");
    }
    if (hs.dir === "tx")
        await connectTx(h, v);
    else
        await connectRx(v, h);
}
async function suggest(dir, from, to) {
    try {
        return (await api.request("mapper_suggest", { vehicle_db: vehicle.raw, dir, from, to })).rule;
    }
    catch {
        return { from, to };
    }
}
function enumLabels(s) {
    return s ? enumEntries(s.def).map((e) => e.label) : [];
}
function guessCode(sig, labels, used) {
    const words = sig.replace(/^[A-Z]+_/, "").replace(/([a-z])([A-Z])/g, "$1 $2").toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
    let best = "", score = 0;
    for (const l of labels) {
        if (used.has(l))
            continue;
        const lw = l.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
        const sc = lw.filter((t) => words.some((w) => w.startsWith(t) || t.startsWith(w))).length / Math.max(1, lw.length);
        if (sc > score) {
            score = sc;
            best = l;
        }
    }
    return best || labels.find((l) => !used.has(l) && !/none|idle|off/i.test(l)) || labels[0] || "1";
}
function noneLabel(labels) {
    return labels.find((l) => /^(none|idle|no_?press|released|off)$/i.test(l)) ?? labels[0] ?? 0;
}
async function connectTx(h, v) {
    const vs = vehSigs.get(v);
    const ei = profile.tx.findIndex((r) => list(r.to).includes(v));
    if (ei >= 0) {
        const r = profile.tx[ei];
        const from = list(r.from);
        if (from.includes(h))
            return select("tx", ei);
        const k = kindOf(r);
        const labels = enumLabels(vs);
        const oneBit = [...from, h].every((n) => hmiSigs.get(n)?.def.length === 1);
        mutate(() => {
            if (k === "encode") {
                r.from = [...from, h];
                r.codes = { ...(r.codes ?? {}), [h]: guessCode(h, labels, new Set(Object.values(r.codes ?? {}).map(String))) };
            }
            else if (k === "pack_bits") {
                r.from = [...from, h];
            }
            else if (k === "direct" && oneBit && labels.length) {
                const codes = {};
                const used = new Set();
                for (const n of [...from, h])
                    used.add(String((codes[n] = guessCode(n, labels, used))));
                profile.tx[ei] = { kind: "encode", from: [...from, h], to: v, codes, none: noneLabel(labels), note: r.note };
            }
            else if (k === "direct" && oneBit) {
                profile.tx[ei] = { kind: "pack_bits", from: [...from, h], to: v, note: r.note };
            }
            else {
                r.from = h;
            }
        });
        const nk = kindOf(profile.tx[ei]);
        toast(nk === "encode" ? `${v} is now a button code: check the codes` : nk === "pack_bits" ? `${v} is now a bit field (${list(profile.tx[ei].from).length} bits)` :
            `${v} is now fed by ${h} (one writer per signal)`, "ok");
        return select("tx", ei);
    }
    const rule = await suggest("tx", h, v);
    mutate(() => profile.tx.push(rule));
    select("tx", profile.tx.length - 1);
}
async function connectRx(v, h) {
    const hs = hmiSigs.get(h), vs = vehSigs.get(v);
    const wi = profile.rx.findIndex((r) => list(r.to).includes(h));
    if (wi >= 0 && list(profile.rx[wi].from).includes(v))
        return select("rx", wi);
    if (wi >= 0) {
        const r = profile.rx[wi];
        if (list(r.to).length === 1) {
            const nr = await suggest("rx", v, h);
            mutate(() => (profile.rx[wi] = nr));
            toast(`${h} is now fed by ${v} (one writer per signal)`, "ok");
            return select("rx", wi);
        }
        mutate(() => {
            r.to = list(r.to).filter((x) => x !== h);
            if (r.codes)
                delete r.codes[h];
        });
    }
    const si = profile.rx.findIndex((r) => list(r.from).includes(v) && ["decode", "unpack_bits"].includes(kindOf(r)));
    const di = profile.rx.findIndex((r) => kindOf(r) === "direct" && list(r.from)[0] === v && hmiSigs.get(list(r.to)[0])?.def.length === 1);
    const labels = enumLabels(vs);
    if (si >= 0) {
        const r = profile.rx[si];
        mutate(() => {
            r.to = [...list(r.to), h];
            if (kindOf(r) === "decode")
                r.codes = { ...(r.codes ?? {}), [h]: guessCode(h, labels, new Set(Object.values(r.codes ?? {}).map(String))) };
        });
        return select("rx", si);
    }
    if (di >= 0 && hs.def.length === 1) {
        const r = profile.rx[di];
        const to = [...list(r.to), h];
        mutate(() => {
            if (labels.length) {
                const codes = {};
                const used = new Set();
                for (const n of to)
                    used.add(String((codes[n] = guessCode(n, labels, used))));
                profile.rx[di] = { kind: "decode", from: v, to, codes, note: r.note };
            }
            else
                profile.rx[di] = { kind: "unpack_bits", from: v, to, note: r.note };
        });
        toast(labels.length ? `${v} is decoded into ${to.length} flags: check the codes` : `${v} is unpacked into ${to.length} bits`, "ok");
        return select("rx", di);
    }
    const rule = await suggest("rx", v, h);
    mutate(() => profile.rx.push(rule));
    select("rx", profile.rx.length - 1);
}
// ---------------------------------------------------------------- selection and editor
function ruleAt(dir, i) {
    return profile[dir][i];
}
function select(dir, i) {
    selected = ruleAt(dir, i) ? { dir, index: i } : null;
    renderLists();
    renderEditor();
    // bring both ends into view
    const r = selected ? ruleAt(dir, i) : null;
    if (r) {
        const h = list(dir === "tx" ? r.from : r.to)[0], v = list(dir === "tx" ? r.to : r.from)[0];
        rows.get(`h:${h}`)?.scrollIntoView({ block: "nearest" });
        rows.get(`v:${v}`)?.scrollIntoView({ block: "nearest" });
        drawWires();
    }
}
function deleteRule(dir, i) {
    mutate(() => profile[dir].splice(i, 1));
    selected = null;
    renderLists();
    renderEditor();
}
// steps: shorthand keys <-> ordered list
function stepsOf(r) {
    if (Array.isArray(r.convert))
        return r.convert.map((s) => {
            const op = Object.keys(s).find((k) => STEP_ORDER.includes(k)) ?? s.op;
            return { op, v: op ? s[op] : undefined };
        });
    return STEP_ORDER.filter((k) => r[k] !== undefined && r[k] !== false).map((k) => ({ op: k, v: r[k] }));
}
function writeSteps(r, steps) {
    for (const k of STEP_ORDER)
        delete r[k];
    delete r.convert;
    const ops = steps.map((s) => s.op);
    const canonical = new Set(ops).size === ops.length && ops.every((o, i) => i === 0 || STEP_ORDER.indexOf(o) > STEP_ORDER.indexOf(ops[i - 1]));
    if (canonical)
        for (const s of steps)
            r[s.op] = s.v;
    else
        r.convert = steps.map((s) => ({ [s.op]: s.v }));
}
function stepDefault(op, src, dst) {
    switch (op) {
        case "unit": return units[0];
        case "map": {
            const m = {};
            const dl = enumLabels(dst);
            for (const l of enumLabels(src))
                m[l] = dl.find((x) => norm(x) === norm(l)) ?? dl[0] ?? 0;
            return m;
        }
        case "scale": return 1;
        case "offset": return 0;
        case "lookup": return [[0, 0], [100, 100]];
        case "invert": return true;
        case "threshold": return 1;
        case "round": return 1;
        case "clamp": return [dst?.def.minimum ?? 0, dst?.def.maximum ?? 100];
    }
    return 0;
}
function sigOf(dir, role, name) {
    return (dir === "tx" ? (role === "from" ? hmiSigs : vehSigs) : role === "from" ? vehSigs : hmiSigs).get(name);
}
function renderEditorSummary() {
    const box = document.getElementById("rule-summary");
    if (box && selected)
        box.textContent = summaries.get(key(selected.dir, selected.index)) ?? "";
}
function renderEditor() {
    const box = $("editor");
    if (!selected) {
        $("rule-sub").textContent = "select a wire";
        box.replaceChildren(el("p", { class: "muted pad" }, vehicle
            ? "Click a wire or a mapped signal to edit its conversion. Drag between the two lists to create a rule."
            : "Load the customer's signal database first (Open…)."));
        return;
    }
    const { dir, index } = selected;
    const r = ruleAt(dir, index);
    const k = kindOf(r);
    $("rule-sub").textContent = `${dir.toUpperCase()} rule ${index + 1} · ${dir === "tx" ? "HMI → target" : "target → HMI"}`;
    const from = list(r.from), to = list(r.to);
    const src = sigOf(dir, "from", from[0] ?? ""), dst = sigOf(dir, "to", to[0] ?? "");
    const parts = [];
    parts.push(el("div", { class: "rule-summary", id: "rule-summary" }, summaries.get(key(dir, index)) ?? ""));
    // kind + delete
    const kindSel = select_(KINDS, k);
    kindSel.addEventListener("change", () => editMut(() => {
        const nk = kindSel.value;
        const nr = { note: r.note };
        if (nk !== "direct")
            nr.kind = nk;
        if (nk === "const") {
            nr.to = to[0];
            nr.value = enumLabels(dst)[0] ?? 0;
        }
        else if (nk === "encode" || nk === "pack_bits") {
            nr.from = from;
            nr.to = to[0];
        }
        else if (nk === "decode" || nk === "unpack_bits") {
            nr.from = from[0];
            nr.to = to;
        }
        else {
            nr.from = from[0];
            nr.to = to[0];
        }
        if (nk === "encode") {
            const used = new Set();
            nr.codes = Object.fromEntries(from.map((n) => { const c = guessCode(n, enumLabels(dst), used); used.add(c); return [n, c]; }));
            nr.none = noneLabel(enumLabels(dst));
        }
        if (nk === "decode") {
            const used = new Set();
            nr.codes = Object.fromEntries(to.map((n) => { const c = guessCode(n, enumLabels(src), used); used.add(c); return [n, c]; }));
        }
        profile[dir][index] = nr;
    }));
    const del = el("button", { class: "danger", title: "Delete this rule" }, "Delete rule");
    del.addEventListener("click", () => deleteRule(dir, index));
    parts.push(sec("Kind", el("div", { class: "ed-row" }, kindSel, el("span", { style: "flex:1" }), del)));
    // signals
    const chipList = (names, role, bits) => {
        const c = el("div", { class: "chips" });
        names.forEach((n, i) => {
            const s = sigOf(dir, role, n);
            const chip = el("span", { class: "chip", title: s ? `${s.pdu.name} · ${s.def.unit ?? ""}` : "unknown signal" }, bits ? el("span", { class: "bit" }, `b${i}`) : null, n);
            if (bits && i > 0) {
                const up = el("button", { title: "Move up a bit" }, "↑");
                up.addEventListener("click", () => editMut(() => {
                    const arr = [...names];
                    [arr[i - 1], arr[i]] = [arr[i], arr[i - 1]];
                    r[role] = arr;
                }));
                chip.append(up);
            }
            if (names.length > 1) {
                const x = el("button", { title: "Remove from this rule" }, "×");
                x.addEventListener("click", () => editMut(() => {
                    const arr = names.filter((y) => y !== n);
                    r[role] = arr.length === 1 && !["encode", "pack_bits", "decode", "unpack_bits"].includes(k) ? arr[0] : arr;
                    if (r.codes)
                        delete r.codes[n];
                }));
                chip.append(x);
            }
            c.append(chip);
        });
        return c;
    };
    const left = dir === "tx" ? "HMI" : "Vehicle", right = dir === "tx" ? "Vehicle" : "HMI";
    parts.push(sec("Signals", el("div", { class: "flow" }, el("div", {}, el("div", { class: "muted small" }, left), k === "const" ? el("span", { class: "muted" }, "fixed value") : chipList(from, "from", k === "pack_bits")), el("div", { class: "arrow" }, "→"), el("div", {}, el("div", { class: "muted small" }, right), chipList(to, "to", k === "unpack_bits")))));
    if (k === "direct")
        parts.push(stepsEditor(r, src, dst));
    if (k === "encode" || k === "decode")
        parts.push(codesEditor(r, k, k === "encode" ? from : to, k === "encode" ? dst : src));
    if (k === "const") {
        const labels = enumLabels(dst);
        const inp = labels.length ? select_(labels, String(r.value ?? labels[0])) : numInput(Number(r.value ?? 0));
        inp.addEventListener("change", () => mutate(() => (r.value = labels.length ? inp.value : Number(inp.value))));
        parts.push(sec("Value", el("div", { class: "ed-row" }, inp)));
    }
    // note
    const note = el("textarea", { rows: 2, placeholder: "Why this rule looks like it does (kept in the file)" });
    note.value = r.note ?? "";
    note.addEventListener("change", () => mutate(() => {
        if (note.value.trim())
            r.note = note.value.trim();
        else
            delete r.note;
    }));
    parts.push(sec("Note", note));
    if (k !== "const")
        parts.push(previewBox(dir, index, r));
    box.replaceChildren(...parts);
}
function sec(title, ...body) {
    return el("div", { class: "ed-sec" }, el("h5", {}, title), ...body);
}
function select_(opts, value) {
    const s = el("select", {});
    for (const o of opts)
        s.append(el("option", { value: o }, o));
    if (value && !opts.includes(value))
        s.append(el("option", { value }, value));
    s.value = value;
    return s;
}
function numInput(v) {
    const i = el("input", { type: "number", step: "any" });
    i.value = String(v);
    return i;
}
function stepsEditor(r, src, dst) {
    const steps = stepsOf(r);
    const box = el("div", {});
    const commit = (fn) => {
        mutate(() => {
            fn();
            writeSteps(r, steps);
        });
        renderEditor();
    };
    steps.forEach((s, i) => {
        const body = el("div", {});
        if (s.op === "unit") {
            const sel = select_(units, String(s.v));
            sel.addEventListener("change", () => commit(() => (s.v = sel.value)));
            body.append(sel);
        }
        else if (["scale", "offset", "threshold", "round"].includes(s.op)) {
            const n = numInput(Number(s.v));
            n.addEventListener("change", () => commit(() => (s.v = Number(n.value))));
            body.append(n);
        }
        else if (s.op === "clamp") {
            const c = (Array.isArray(s.v) ? s.v : [0, 100]);
            const a = numInput(c[0]), b = numInput(c[1]);
            const on = () => commit(() => (s.v = [Number(a.value), Number(b.value)]));
            a.addEventListener("change", on);
            b.addEventListener("change", on);
            body.append(el("div", { class: "ed-row" }, a, el("span", { class: "muted" }, "…"), b));
        }
        else if (s.op === "invert") {
            body.append(el("span", { class: "muted small" }, "0 ↔ 1"));
        }
        else if (s.op === "lookup") {
            const ta = el("textarea", { rows: 3, title: "one x, y pair per line" });
            ta.value = (s.v ?? []).map((p) => p.join(", ")).join("\n");
            ta.addEventListener("change", () => commit(() => (s.v = ta.value.split("\n").map((l) => l.split(/[,;\s]+/).filter(Boolean).map(Number)).filter((p) => p.length === 2 && p.every((x) => !Number.isNaN(x))))));
            body.append(ta, el("div", { class: "muted small" }, "x, y per line · linear between points"));
        }
        else if (s.op === "map")
            body.append(mapEditor(s, src, dst, commit));
        const tools = el("div", { class: "tools" });
        if (i > 0) {
            const up = el("button", { title: "Move up" }, "↑");
            up.addEventListener("click", () => commit(() => ([steps[i - 1], steps[i]] = [steps[i], steps[i - 1]])));
            tools.append(up);
        }
        const x = el("button", { title: "Remove step" }, "×");
        x.addEventListener("click", () => commit(() => steps.splice(i, 1)));
        tools.append(x);
        box.append(el("div", { class: "step" }, el("span", { class: "op" }, s.op), body, tools));
    });
    const add = select_(["+ add step", ...STEP_ORDER], "+ add step");
    add.addEventListener("change", () => {
        const op = add.value;
        if (!STEP_ORDER.includes(op))
            return;
        commit(() => steps.push({ op, v: stepDefault(op, src, dst) }));
    });
    const hint = src && dst && src.def.unit && dst.def.unit && src.def.unit !== dst.def.unit && !steps.some((s) => ["unit", "scale", "lookup"].includes(s.op))
        ? el("div", { class: "gen-warn small" }, `Units differ: ${src.def.unit} → ${dst.def.unit}. Add a unit or scale step.`) : null;
    return sec("Conversion (applied top to bottom)", box, hint, el("div", { class: "ed-row" }, add, steps.length ? null : el("span", { class: "muted small" }, "no steps: the value is copied as is")));
}
function mapEditor(s, src, dst, commit) {
    const m = { ...(s.v ?? {}) };
    const srcLabels = enumLabels(src), dstLabels = enumLabels(dst);
    const keys = srcLabels.length ? [...srcLabels] : Object.keys(m).filter((k) => k !== "default");
    const tab = el("table", { class: "mtab" });
    const cell = (k) => {
        const v = m[k];
        if (dstLabels.length) {
            const sel = select_(k === "default" ? ["(none)", ...dstLabels] : ["TODO", ...dstLabels], v === undefined ? (k === "default" ? "(none)" : "TODO") : String(v));
            sel.addEventListener("change", () => commit(() => {
                if (sel.value === "(none)")
                    delete m[k];
                else
                    m[k] = sel.value;
                s.v = m;
            }));
            return sel;
        }
        const n = el("input", { placeholder: k === "default" ? "(none)" : "value" });
        n.value = v === undefined ? "" : String(v);
        n.addEventListener("change", () => commit(() => {
            if (n.value === "")
                delete m[k];
            else
                m[k] = Number.isNaN(Number(n.value)) ? n.value : Number(n.value);
            s.v = m;
        }));
        return n;
    };
    for (const k of keys)
        tab.append(el("tr", {}, el("td", {}, k), el("td", {}, "→"), el("td", {}, cell(k))));
    tab.append(el("tr", {}, el("td", {}, "default"), el("td", {}, "→"), el("td", {}, cell("default"))));
    const wrap = el("div", {}, tab);
    if (!srcLabels.length) {
        const nk = el("input", { placeholder: "add input value" });
        nk.addEventListener("change", () => nk.value && commit(() => {
            m[nk.value] = dstLabels[0] ?? 0;
            s.v = m;
        }));
        wrap.append(el("div", { class: "ed-row" }, nk));
    }
    return wrap;
}
function codesEditor(r, k, names, coded) {
    const labels = enumLabels(coded);
    const tab = el("table", { class: "mtab" });
    const codeCell = (cur, set) => {
        if (labels.length) {
            const s = select_(["TODO", ...labels], cur === undefined ? "TODO" : String(cur));
            s.addEventListener("change", () => mutate(() => set(s.value)));
            return s;
        }
        const n = numInput(Number(cur ?? 0));
        n.addEventListener("change", () => mutate(() => set(Number(n.value))));
        return n;
    };
    for (const n of names)
        tab.append(el("tr", {}, el("td", {}, n), el("td", {}, k === "encode" ? "→" : "←"), el("td", {}, codeCell(r.codes?.[n], (v) => (r.codes = { ...(r.codes ?? {}), [n]: v })))));
    if (k === "encode")
        tab.append(el("tr", {}, el("td", {}, "nothing pressed"), el("td", {}, "→"), el("td", {}, codeCell(r.none, (v) => (r.none = v)))));
    return sec(k === "encode" ? "Codes (first active signal wins)" : "Codes (flag is 1 while the code is active)", tab);
}
// live preview through the engine
function previewBox(dir, index, r) {
    const box = el("div", { class: "preview" });
    const inputs = {};
    const out = el("div", { class: "out" }, "…");
    const run = async () => {
        try {
            const res = await api.request("mapper_preview", { profile, vehicle_db: vehicle.raw, dir, index, inputs });
            out.replaceChildren(...res.outputs.map((o) => el("div", {}, `${o.signal} = ${o.text}`, o.clamped ? el("span", { class: "clamp" }, "  (clamped to range)") : null)));
        }
        catch (e) {
            out.textContent = e.message;
        }
    };
    for (const n of list(r.from)) {
        const s = sigOf(dir, "from", n);
        if (!s)
            continue;
        const labels = enumLabels(s);
        const init = s.def.initial ?? 0;
        const inp = labels.length ? select_(labels, enumEntries(s.def).find((e) => e.value === init)?.label ?? labels[0]) : numInput(init);
        inputs[n] = labels.length ? inp.value : init;
        inp.addEventListener("input", () => {
            inputs[n] = labels.length ? inp.value : Number(inp.value);
            run();
        });
        box.append(el("div", { class: "ed-row" }, el("span", { class: "small", style: "min-width:120px" }, n), inp, el("span", { class: "muted small" }, s.def.unit ?? "")));
    }
    box.append(out);
    window.setTimeout(run, 0);
    return sec("Try it", box);
}
// ---------------------------------------------------------------- issues and coverage
function renderIssues() {
    const box = $("issues");
    const cov = $("coverage");
    const use = usage();
    const count = (m, dir, side) => {
        const all = [...m.values()].filter((s) => s.dir === dir && !s.e2e);
        return { done: all.filter((s) => use.get(`${side}:${s.def.name}`)?.length).length, total: all.length };
    };
    const meters = [
        { lbl: "HMI inputs sent", ...count(hmiSigs, "tx", "h"), side: "h", dir: "tx" },
        { lbl: "HMI feedback fed", ...count(hmiSigs, "rx", "h"), side: "h", dir: "rx" },
        { lbl: "Vehicle TX set", ...count(vehSigs, "tx", "v"), side: "v", dir: "tx" },
    ];
    cov.replaceChildren(...meters.map((m) => {
        const c = el("div", { class: "cov", title: "Click to list the signals that are still unmapped" }, el("div", { class: "lbl" }, m.lbl), el("div", { class: "num" }, `${m.done} / ${m.total}`), el("div", { class: "bar" }, el("i", { style: `width:${m.total ? (100 * m.done) / m.total : 0}%` })));
        c.addEventListener("click", () => {
            $(m.side === "h" ? "dir-hmi" : "dir-veh").value = m.dir;
            $(m.side === "h" ? "un-hmi" : "un-veh").checked = true;
            renderLists();
        });
        return c;
    }));
    if (!vehicle) {
        $("check-sub").textContent = "—";
        box.replaceChildren(el("p", { class: "muted pad" }, "Nothing to check yet."));
        return;
    }
    const order = { error: 0, warning: 1, info: 2 };
    const sorted = [...issues].sort((a, b) => order[a.level] - order[b.level]);
    box.replaceChildren(...(sorted.length ? sorted.map((i) => {
        const row = el("div", { class: "issue " + i.level, title: i.message }, el("span", { class: "lv" }, i.level.toUpperCase()), el("span", { class: "wh" }, i.where), el("span", {}, i.message));
        row.addEventListener("click", () => {
            const m = /^(tx|rx)\[(\d+)\]$/.exec(i.where);
            if (m)
                select(m[1], Number(m[2]));
        });
        return row;
    }) : [el("p", { class: "muted pad" }, "No problems found.")]));
}
// ---------------------------------------------------------------- open / load
async function openDialog() {
    const d = $("open-dialog");
    $("open-folder").textContent = folder;
    d.showModal();
    try {
        const r = await api.request("mapper_list");
        const item = (title, sub, action, fn) => {
            const b = el("button", { class: "file-item" }, el("span", {}, title, el("small", {}, sub)), el("span", { class: "muted" }, action));
            b.addEventListener("click", fn);
            return b;
        };
        $("open-profiles").replaceChildren(...(r.profiles.length ? r.profiles.map((p) => item(p.name, `${p.file} · ${p.customer || "-"} · ${p.rules} rules`, "Open", () => openProfile(p.file))) : [el("p", { class: "muted" }, "No saved mappings yet.")]));
        $("open-dbs").replaceChildren(...(r.databases.length ? r.databases.map((x) => item(x.name, `${x.file} · ${x.format.toUpperCase()}${x.pdus !== undefined ? ` · ${x.pdus} PDUs` : ""}`, "Load", () => loadDb({ file: x.file }, x.name))) : [el("p", { class: "muted" }, "None in the folder.")]));
    }
    catch (e) {
        toast(e.message, "error");
    }
}
async function openProfile(file) {
    try {
        const r = await api.request("mapper_open", { file });
        snapshot();
        const v = r.vehicle;
        vehicle = { raw: v.raw, view: v.view, name: v.view.database?.name || r.vehicle_file };
        const p = r.profile;
        profile = { connector: { ...{ name: "", customer: "", version: "1.0" }, ...(p.connector ?? {}) }, vehicle_db: p.vehicle_db, tx: p.tx ?? [], rx: p.rx ?? [] };
        takeTarget();
        indexVehicle();
        selected = null;
        $("open-dialog").close();
        save();
        renderAll();
        scheduleCheck(0);
        toast(`Opened ${profile.connector.name}: ${profile.tx.length} TX and ${profile.rx.length} RX rules`, "ok");
    }
    catch (e) {
        toast(e.message, "error");
    }
}
async function loadDb(args, name) {
    try {
        const nodes = $("rx-nodes").value.split(",").map((x) => x.trim()).filter(Boolean);
        const r = await api.request("mapper_load_db", { ...args, rx_nodes: nodes }, 20000);
        snapshot();
        const v = r.vehicle;
        vehicle = { raw: v.raw, view: v.view, name: v.view.database?.name || name };
        if (!profile.connector.customer)
            profile.connector.customer = vehicle.name;
        if (!profile.connector.name)
            profile.connector.name = `${vehicle.name} connector`;
        takeTarget();
        indexVehicle();
        $("open-dialog").close();
        save();
        renderAll();
        scheduleCheck(0);
        const warn = v.warnings.length ? ` · ${v.warnings.length} database warnings` : "";
        toast(`Loaded ${vehicle.name}: ${v.pdus} PDUs, ${v.signals} signals${warn}`, "ok");
        if (!profile.tx.length && !profile.rx.length)
            toast(`Loaded ${vehicle.name}. Press Auto-match to draw the obvious wires.`, "ok");
    }
    catch (e) {
        toast(e.message, "error");
    }
}
function takeTarget() {
    const t = vehicle?.raw?.transports?.[0];
    if (t)
        target = { type: t.type ?? target.type, protocol: t.protocol ?? target.protocol, remote: t.remote ?? target.remote, listen: t.listen ?? target.listen };
}
async function autoMatch() {
    if (!vehicle)
        return toast("Load the customer database first", "error");
    try {
        const r = await api.request("mapper_auto", { vehicle_db: vehicle.raw });
        const g = r.profile;
        let added = 0;
        mutate(() => {
            for (const dir of ["tx", "rx"])
                for (const rule of g[dir]) {
                    const dst = list(rule.to)[0], srcN = list(rule.from)[0];
                    // keep existing work: only add where the target has no writer and the source is unused
                    const taken = profile[dir].some((x) => list(x.to).includes(dst) || (dir === "tx" && list(x.from).includes(srcN)));
                    if (taken)
                        continue;
                    profile[dir].push(rule);
                    added++;
                }
        });
        renderLists();
        toast(added ? `Auto-match drew ${added} wires. Check the TODO notes and the issues list.` : "No further matches by name or VSS path", "ok");
    }
    catch (e) {
        toast(e.message, "error");
    }
}
// ---------------------------------------------------------------- generate
let lastFiles = [];
function genDialog() {
    if (!vehicle)
        return toast("Load the customer database first", "error");
    $("g-name").value = profile.connector.name || `${vehicle.name} connector`;
    $("g-type").value = ["udp", "tcp_client", "tcp_server"].includes(target.type) ? target.type : "udp";
    $("g-proto").value = ["soad", "someip", "raw"].includes(target.protocol) ? target.protocol : "soad";
    $("g-remote").value = target.remote;
    $("g-listen").value = target.listen;
    const errs = issues.filter((i) => i.level === "error").length;
    const w = $("g-warn");
    w.hidden = !errs;
    w.textContent = errs ? `The mapping has ${errs} error(s). The engine refuses to start with them; fix them first or generate anyway to finish later.` : "";
    $("g-result").hidden = true;
    $("g-overwrite").hidden = true;
    $("gen-dialog").showModal();
}
async function generate(overwrite) {
    target = {
        type: $("g-type").value, protocol: $("g-proto").value,
        remote: $("g-remote").value.trim(), listen: $("g-listen").value.trim(),
    };
    save();
    try {
        const r = await api.request("mapper_save", { name: $("g-name").value.trim() || "connector", profile, vehicle_db: vehicle.raw, target, overwrite });
        if (!r.saved) {
            $("g-overwrite").hidden = false;
            const w = $("g-warn");
            w.hidden = false;
            w.textContent = `${r.folder} already exists. Overwrite it, or change the folder name.`;
            return;
        }
        $("g-overwrite").hidden = true;
        $("g-warn").hidden = true;
        lastFiles = r.files;
        const res = $("g-result");
        res.hidden = false;
        const files = el("div", { class: "files" });
        for (const f of r.files) {
            const a = el("a", { title: "Download" }, "download");
            a.addEventListener("click", () => download(f.name, f.content));
            files.append(el("span", {}, f.name), a);
        }
        const zipBtn = el("button", {}, "Download all (.zip)");
        zipBtn.addEventListener("click", () => downloadBlob(`${r.files[0].name.replace(/_connector\.json$/, "")}_hil.zip`, makeZip(lastFiles)));
        res.replaceChildren(el("div", {}, `${r.overwritten ? "Updated" : "Written"} to `, el("span", { class: "mono" }, r.folder)), files, zipBtn, el("pre", {}, `Run in that folder:  ./run_hil.sh (Linux)  ·  run_hil.bat (Windows)\nDesk test:           run_fake_ecu first, then run_tests\nCheck:               hmisim connector check --connector ${r.files[0].name}`));
        toast("HIL files generated", "ok");
    }
    catch (e) {
        toast(e.message, "error");
    }
}
function download(name, text) {
    downloadBlob(name, new Blob([text], { type: "text/plain" }));
}
function downloadBlob(name, blob) {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}
// minimal ZIP writer (stored, no compression), standard format, no library needed
const CRC = (() => {
    const t = new Uint32Array(256);
    for (let n = 0; n < 256; n++) {
        let c = n;
        for (let k = 0; k < 8; k++)
            c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
        t[n] = c >>> 0;
    }
    return t;
})();
function crc32(b) {
    let c = 0xffffffff;
    for (const x of b)
        c = CRC[(c ^ x) & 0xff] ^ (c >>> 8);
    return (c ^ 0xffffffff) >>> 0;
}
function makeZip(files) {
    const enc = new TextEncoder();
    const now = new Date();
    const dosTime = (now.getHours() << 11) | (now.getMinutes() << 5) | (now.getSeconds() >> 1);
    const dosDate = ((now.getFullYear() - 1980) << 9) | ((now.getMonth() + 1) << 5) | now.getDate();
    const chunks = [];
    const central = [];
    let offset = 0;
    for (const f of files) {
        const name = enc.encode(f.name), data = enc.encode(f.content), crc = crc32(data);
        const lh = new DataView(new ArrayBuffer(30));
        lh.setUint32(0, 0x04034b50, true);
        lh.setUint16(4, 20, true);
        lh.setUint16(6, 0x0800, true);
        lh.setUint16(10, dosTime, true);
        lh.setUint16(12, dosDate, true);
        lh.setUint32(14, crc, true);
        lh.setUint32(18, data.length, true);
        lh.setUint32(22, data.length, true);
        lh.setUint16(26, name.length, true);
        chunks.push(new Uint8Array(lh.buffer), name, data);
        const ch = new DataView(new ArrayBuffer(46));
        ch.setUint32(0, 0x02014b50, true);
        ch.setUint16(4, 0x0314, true);
        ch.setUint16(6, 20, true);
        ch.setUint16(8, 0x0800, true);
        ch.setUint16(12, dosTime, true);
        ch.setUint16(14, dosDate, true);
        ch.setUint32(16, crc, true);
        ch.setUint32(20, data.length, true);
        ch.setUint32(24, data.length, true);
        ch.setUint16(28, name.length, true);
        ch.setUint32(38, (f.name.endsWith(".sh") ? 0o100755 : 0o100644) << 16, true);
        ch.setUint32(42, offset, true);
        central.push(new Uint8Array(ch.buffer), name);
        offset += 30 + name.length + data.length;
    }
    const size = central.reduce((a, c) => a + c.length, 0);
    const end = new DataView(new ArrayBuffer(22));
    end.setUint32(0, 0x06054b50, true);
    end.setUint16(8, files.length, true);
    end.setUint16(10, files.length, true);
    end.setUint32(12, size, true);
    end.setUint32(16, offset, true);
    return new Blob([...chunks, ...central, new Uint8Array(end.buffer)], { type: "application/zip" });
}
// ---------------------------------------------------------------- toast and wiring
let toastTimer = 0;
function toast(text, level = "info") {
    const t = $("toast");
    t.textContent = text;
    t.className = "toast " + level;
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => (t.hidden = true), level === "error" ? 6000 : 3500);
}
function wire() {
    for (const id of ["q-hmi", "q-veh"])
        $(id).addEventListener("input", renderLists);
    for (const id of ["dir-hmi", "dir-veh", "un-hmi", "un-veh"])
        $(id).addEventListener("change", renderLists);
    for (const id of ["list-hmi", "list-veh"])
        $(id).addEventListener("scroll", drawWires, { passive: true });
    window.addEventListener("resize", drawWires);
    const meta = (id, k) => $(id).addEventListener("change", (e) => mutate(() => (profile.connector[k] = e.target.value.trim())));
    meta("f-name", "name");
    meta("f-customer", "customer");
    meta("f-version", "version");
    $("btn-open").addEventListener("click", openDialog);
    $("btn-load-empty").addEventListener("click", openDialog);
    $("btn-auto").addEventListener("click", autoMatch);
    $("btn-undo").addEventListener("click", undo);
    $("btn-generate").addEventListener("click", genDialog);
    $("g-go").addEventListener("click", () => generate(false));
    $("g-overwrite").addEventListener("click", () => generate(true));
    $("btn-new").addEventListener("click", () => {
        snapshot();
        profile = emptyProfile();
        vehicle = null;
        selected = null;
        indexVehicle();
        save();
        renderAll();
        toast("Started a new mapping (Undo brings the old one back)");
    });
    $("upload").addEventListener("change", async (e) => {
        const f = e.target.files?.[0];
        if (!f)
            return;
        const text = await f.text();
        await loadDb({ text, format: f.name.toLowerCase().endsWith(".dbc") ? "dbc" : "json", name: f.name }, f.name);
        e.target.value = "";
    });
    window.addEventListener("keydown", (e) => {
        const typing = e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement || e.target instanceof HTMLSelectElement;
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z" && !typing) {
            e.preventDefault();
            undo();
        }
        else if (e.key === "Escape") {
            pending = null;
            renderLists();
        }
        else if (e.key === "Delete" && selected && !typing)
            deleteRule(selected.dir, selected.index);
    });
}
wire();
