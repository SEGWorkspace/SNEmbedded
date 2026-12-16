// Control panel: Studio-style layout.
//   top bar   engine, target link, vehicle model, record, reset
//   left      PDU tree with live counters, timeouts, pause/send
//   centre    driver controls (steering wheel, rotary, drive, touch, vehicle, climate, ADAS...)
//   right     target feedback (what the target HMI reports back) + inspector
//   bottom    signals table, trace, scenarios, events
import { HmiApi } from "./api.js";
import { Widget, createWidget } from "./controls.js";
import {
  ConnectorInfo, ControlDef, Frame, Model, PduDef, SignalDef, Status, SuiteResult, TestResult, el, enumEntries, formatValue, physMax, physMin,
} from "./model.js";

const api = new HmiApi(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host || "localhost:8600"}/api/ws`);
const values = new Map<string, number>();
const signals = new Map<string, SignalDef>();
let model: Model | null = null;
let status: Status | null = null;
let widgets: Widget[] = [];
let selected: { kind: "pdu" | "signal"; name: string } | null = null;
let traceOn = false;
const frames: Frame[] = [];
const events: { t: string; text: string; level: "info" | "warn" | "error" | "ok" }[] = [];

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;

// ---------------------------------------------------------------- startup
api.on("open", async () => {
  setConn(true);
  try {
    const hello = await api.request("hello");
    loadModel(hello.model);
    for (const [k, v] of Object.entries(hello.values as Record<string, number>)) values.set(k, v);
    applyStatus(hello.status);
    refreshAll();
    loadScenarios();
    if (traceOn) api.send("trace", { enabled: true });
    log("Connected to the simulator engine", "ok");
  } catch (e) {
    log(`hello failed: ${(e as Error).message}`, "error");
  }
});
api.on("close", () => {
  setConn(false);
  log("Lost connection to the engine, retrying…", "warn");
});
api.on("values", (m) => {
  for (const [k, v] of Object.entries(m.values as Record<string, number>)) values.set(k, v);
  scheduleRefresh();
});
api.on("status", (m) => {
  applyStatus(m);
});
api.on("frames", (m) => {
  for (const f of m.frames as Frame[]) frames.push(f);
  if (frames.length > 2000) frames.splice(0, frames.length - 2000);
  if (activeTab === "trace") renderTrace();
});
api.on("timeout", (m) => log(`${m.pdu} ${m.timed_out ? "timed out" : "recovered"}`, m.timed_out ? "error" : "ok"));
api.on("scenario_log", (m) => scenarioLog(m));
api.on("scenario_test", (m: TestResult) => scenarioTest(m));
api.on("scenario_result", (m: SuiteResult) => scenarioDone(m));

function setConn(ok: boolean) {
  const d = $("conn");
  d.className = "dot " + (ok ? "ok" : "bad");
  d.title = ok ? "Connected to the engine" : "Not connected";
}

function loadModel(m: Model) {
  model = m;
  signals.clear();
  for (const p of m.pdus) for (const s of p.signals) signals.set(s.name, { ...s, pdu: p.name });
  $("db-name").textContent = `${m.database.name} v${m.database.version}`;
  $("role").textContent = m.role.toUpperCase();
  const hasConn = !!m.connector;
  $("mapping-tab").hidden = !hasConn;
  $("conn-name").replaceChildren(
    ...(hasConn ? [el("span", { class: "conn-chip", title: `Vehicle data connector: HMI signals are converted to ${m.connector!.vehicle_db}` }, ` · ⇄ ${m.connector!.name} (${m.connector!.customer})`)] : []),
  );
  buildTree();
  buildControls();
  buildFeedback();
  buildSignalTable();
}

// ---------------------------------------------------------------- refresh loop
let refreshPending = false;
function scheduleRefresh() {
  if (refreshPending) return;
  refreshPending = true;
  requestAnimationFrame(() => {
    refreshPending = false;
    refreshAll();
  });
}

function refreshAll() {
  for (const w of widgets) w.update(values);
  refreshFeedback();
  refreshSignalTable();
  refreshInspector();
}

// ---------------------------------------------------------------- top bar
function applyStatus(s: Status) {
  status = s;
  const eng = $("engine-state");
  eng.textContent = s.running ? `running ${fmtUptime(s.uptime)}` : "stopped";
  eng.className = "pill " + (s.running ? "ok" : "bad");
  $<HTMLButtonElement>("btn-engine").textContent = s.running ? "Stop" : "Start";
  const vm = $<HTMLInputElement>("vehicle-model");
  vm.checked = s.vehicle_model;
  $<HTMLButtonElement>("btn-record").classList.toggle("recording", !!s.recording);
  $<HTMLButtonElement>("btn-record").textContent = s.recording ? "■ Stop recording" : "● Record";
  const links = $("links");
  links.replaceChildren(
    ...s.transports.map((t) =>
      el("span", { class: "link " + (t.connected ? "ok" : "bad"), title: `${t.describe}\nTX ${t.tx_frames} frames · RX ${t.rx_frames} frames · errors ${t.errors}${t.last_error ? "\nlast error: " + t.last_error : ""}` },
        el("span", { class: "dot " + (t.connected ? "ok" : "bad") }), `${t.name}`, el("small", {}, ` ${t.protocol.toUpperCase()} ${t.type === "udp" ? t.remote : t.type.replace("_", " ")}`)),
    ),
  );
  const timedOut = s.pdus.filter((p) => p.timed_out && !p.sending).length;
  const fb = $("feedback-state");
  const rxCount = s.pdus.filter((p) => !p.sending).reduce((a, p) => a + p.rx, 0);
  fb.textContent = timedOut ? `${timedOut} PDU in timeout` : rxCount ? "target answering" : "no answer yet";
  fb.className = "pill " + (timedOut ? "bad" : rxCount ? "ok" : "warn");
  updateTreeStatus();
  refreshInspector();
}

function fmtUptime(s: number) {
  const m = Math.floor(s / 60), sec = Math.floor(s % 60);
  return m ? `${m}m ${sec}s` : `${sec}s`;
}

function wireTopBar() {
  $("btn-engine").addEventListener("click", () => api.request("engine", { action: status?.running ? "stop" : "start" }).catch(err));
  $<HTMLInputElement>("vehicle-model").addEventListener("change", (e) =>
    api.request("vehicle_model", { enabled: (e.target as HTMLInputElement).checked }).catch(err));
  $("btn-reset").addEventListener("click", () => api.request("reset").then(() => log("All signals reset to their initial values", "info")).catch(err));
  $("btn-record").addEventListener("click", async () => {
    try {
      if (status?.recording) {
        const r = await api.request("record_stop");
        log(`Recording saved: ${r.file} (${r.frames} frames)`, "ok");
      } else {
        const r = await api.request("record_start");
        log(`Recording to ${r.file}`, "info");
      }
    } catch (e) {
      err(e);
    }
  });
  $("btn-target").addEventListener("click", openTargetDialog);
}

function err(e: unknown) {
  log((e as Error).message, "error");
}

// ---------------------------------------------------------------- target dialog
function openTargetDialog() {
  if (!model) return;
  const dlg = $<HTMLDialogElement>("target-dialog");
  const body = $("target-rows");
  body.replaceChildren();
  const rows: Record<string, HTMLInputElement | HTMLSelectElement>[] = [];
  for (const t of status?.transports ?? []) {
    const cfg = model.transports.find((x) => x.name === t.name) ?? { ...t };
    const type = sel(["udp", "tcp_client", "tcp_server", "websocket_server", "websocket_client"], String(cfg.type));
    const proto = sel(["soad", "someip", "raw", "json"], String(cfg.protocol));
    const remote = el("input", { value: String(cfg.remote ?? ""), placeholder: "192.168.1.50:50000" }) as HTMLInputElement;
    const listen = el("input", { value: String(cfg.listen ?? ""), placeholder: "0.0.0.0:50001" }) as HTMLInputElement;
    const iface = el("input", { value: String(cfg.interface ?? ""), placeholder: "local NIC IP (optional)" }) as HTMLInputElement;
    rows.push({ type, proto, remote, listen, iface });
    body.append(el("tr", {}, el("td", {}, el("b", {}, t.name)), td(type), td(proto), td(remote), td(listen), td(iface)));
  }
  $("target-apply").onclick = async () => {
    const list = (status?.transports ?? []).map((t, i) => {
      const cfg = model!.transports.find((x) => x.name === t.name) ?? {};
      return { ...cfg, name: t.name, type: rows[i].type.value, protocol: rows[i].proto.value, remote: rows[i].remote.value,
               listen: rows[i].listen.value, interface: rows[i].iface.value };
    });
    try {
      await api.request("configure_transports", { transports: list }, 10000);
      model!.transports = list as any;
      log("Target link updated and engine restarted", "ok");
      dlg.close();
    } catch (e) {
      err(e);
    }
  };
  dlg.showModal();
}
function sel(options: string[], value: string) {
  const s = el("select") as HTMLSelectElement;
  for (const o of options) s.append(el("option", { value: o, selected: o === value }, o));
  return s;
}
const td = (n: Node) => el("td", {}, n);

// ---------------------------------------------------------------- left: PDU tree
function buildTree() {
  const tree = $("tree");
  tree.replaceChildren();
  if (!model) return;
  for (const dir of ["tx", "rx"] as const) {
    const pdus = model.pdus.filter((p) => p.direction === dir);
    tree.append(el("div", { class: "tree-head" }, dir === "tx" ? `Simulator → target (${pdus.length})` : `Target → simulator (${pdus.length})`));
    for (const p of pdus) {
      const row = el("div", { class: "tree-row", "data-pdu": p.name, title: p.description || p.name },
        el("span", { class: "dot" }), el("span", { class: "name" }, p.name), el("span", { class: "meta" }, p.id), el("span", { class: "count" }, "0"));
      row.addEventListener("click", () => select({ kind: "pdu", name: p.name }));
      tree.append(row);
    }
  }
}

function updateTreeStatus() {
  if (!status) return;
  for (const p of status.pdus) {
    const row = document.querySelector<HTMLElement>(`.tree-row[data-pdu="${CSS.escape(p.name)}"]`);
    if (!row) continue;
    const dot = row.querySelector(".dot")!;
    const live = p.sending ? !p.paused && p.tx > 0 : p.rx > 0 && !p.timed_out;
    dot.className = "dot " + (p.paused ? "warn" : p.timed_out ? "bad" : live ? "ok" : "");
    row.querySelector(".count")!.textContent = String(p.sending ? p.tx : p.rx);
    row.classList.toggle("timeout", p.timed_out && !p.sending);
    row.classList.toggle("paused", p.paused);
  }
}

function select(s: { kind: "pdu" | "signal"; name: string }) {
  selected = s;
  document.querySelectorAll(".tree-row.sel").forEach((e) => e.classList.remove("sel"));
  if (s.kind === "pdu") document.querySelector(`.tree-row[data-pdu="${CSS.escape(s.name)}"]`)?.classList.add("sel");
  buildInspector();
}

// ---------------------------------------------------------------- right: inspector
let inspectorCells: { sig: SignalDef; cell: HTMLElement }[] = [];
function buildInspector() {
  const box = $("inspector");
  box.replaceChildren();
  inspectorCells = [];
  if (!model || !selected) {
    box.append(el("p", { class: "muted" }, "Select a PDU on the left or a signal in the table to inspect it."));
    return;
  }
  let pdu: PduDef | undefined;
  if (selected.kind === "signal") {
    const s = signals.get(selected.name);
    if (!s) return;
    pdu = model.pdus.find((p) => p.name === s.pdu);
    appendAll(box, el("h3", {}, s.name), kv("PDU", s.pdu || ""), kv("Bits", `start ${s.start_bit}, length ${s.length}, ${s.byte_order || "intel"}`),
      kv("Scaling", `× ${s.factor ?? 1} + ${s.offset ?? 0} ${s.unit || ""}`), kv("Range", `${physMin(s)} … ${physMax(s)}`),
      s.vss ? kv("VSS", s.vss) : null, s.description ? el("p", { class: "muted" }, s.description) : null);
    const editor = signalEditor(s, pdu?.direction === "tx");
    box.append(editor);
    return;
  }
  pdu = model.pdus.find((p) => p.name === selected!.name);
  if (!pdu) return;
  const p = pdu;
  appendAll(box,
    el("h3", {}, p.name),
    p.description ? el("p", { class: "muted" }, p.description) : null,
    kv("ID", `${p.id} · ${p.length} bytes · ${p.direction === "tx" ? "sent by simulator" : "sent by target"}`),
    kv("Timing", `${p.cycle_ms ? p.cycle_ms + " ms cycle" : "event"}${p.send_on_change === false ? "" : ", on change"}${p.timeout_ms ? ", timeout " + p.timeout_ms + " ms" : ""}`),
    p.someip ? kv("SOME/IP", `service ${p.someip.service} · event ${p.someip.method}`) : null,
    p.e2e ? kv("E2E", `counter ${p.e2e.counter_signal || "—"}, CRC ${p.e2e.crc_signal || "—"}, data id ${p.e2e.data_id}`) : null,
  );
  const st = el("div", { class: "kv", id: "insp-status" });
  box.append(st);
  if (p.direction === "tx") {
    const pause = el("button", {}, "Pause sending");
    pause.addEventListener("click", () => {
      const paused = status?.pdus.find((x) => x.name === p.name)?.paused;
      api.request("pause_pdu", { pdu: p.name, paused: !paused }).then(() => log(`${p.name} ${paused ? "resumed" : "paused (fault injection)"}`, "warn")).catch(err);
    });
    const send = el("button", {}, "Send now");
    send.addEventListener("click", () => api.request("send_pdu", { pdu: p.name }).catch(err));
    box.append(el("div", { class: "btn-row" }, pause, send));
  }
  const table = el("table", { class: "mini" }, el("tr", {}, el("th", {}, "Signal"), el("th", {}, "Value")));
  for (const s0 of p.signals) {
    const s = signals.get(s0.name)!;
    const cell = el("td", { class: "val" });
    const name = el("td", { class: "link-like" }, s.name);
    name.addEventListener("click", () => select({ kind: "signal", name: s.name }));
    table.append(el("tr", {}, name, cell));
    inspectorCells.push({ sig: s, cell });
  }
  box.append(table);
  refreshInspector();
}

function signalEditor(s: SignalDef, tx: boolean) {
  const box = el("div", { class: "editor" });
  const cur = el("div", { class: "big-value" });
  inspectorCells.push({ sig: s, cell: cur });
  box.append(cur);
  if (!tx) {
    box.append(el("p", { class: "muted" }, "Received from the target (read-only here)."));
    return box;
  }
  const entries = enumEntries(s);
  let input: HTMLInputElement | HTMLSelectElement;
  if (entries.length) {
    input = el("select") as HTMLSelectElement;
    for (const e of entries) input.append(el("option", { value: e.value }, e.label));
  } else {
    input = el("input", { type: "number", step: s.factor ?? 1, min: physMin(s), max: physMax(s) }) as HTMLInputElement;
  }
  input.value = String(values.get(s.name) ?? s.initial ?? 0);
  const set = el("button", { class: "primary" }, "Set");
  set.addEventListener("click", () => api.request("set", { signal: s.name, value: Number(input.value) }).catch(err));
  const press = el("button", {}, "Pulse 150 ms");
  press.addEventListener("click", () => api.request("press", { signal: s.name, value: Number(input.value), duration: 0.15 }).catch(err));
  box.append(el("div", { class: "btn-row" }, input, set, press));
  return box;
}

function refreshInspector() {
  for (const { sig, cell } of inspectorCells) cell.textContent = formatValue(sig, values.get(sig.name));
  const st = document.getElementById("insp-status");
  if (st && selected?.kind === "pdu" && status) {
    const p = status.pdus.find((x) => x.name === selected!.name);
    if (p) st.textContent = `${p.sending ? `sent ${p.tx}` : `received ${p.rx}`}${p.paused ? " · PAUSED" : ""}${p.timed_out && !p.sending ? " · TIMEOUT" : ""}${p.e2e_errors ? ` · ${p.e2e_errors} E2E errors` : ""}`;
  }
}

const kv = (k: string, v: string) => el("div", { class: "kv" }, el("span", {}, k), el("b", {}, v));

// ---------------------------------------------------------------- centre: driver controls
const GROUP_ORDER = ["Steering wheel", "Rotary controller", "Drive", "Touch screen", "Vehicle", "Doors", "Battery", "Climate", "Media", "Profile", "ADAS"];
function buildControls() {
  const box = $("controls");
  box.replaceChildren();
  widgets = [];
  if (!model) return;
  const groups = new Map<string, ControlDef[]>();
  for (const c of model.controls) {
    if (!groups.has(c.group)) groups.set(c.group, []);
    groups.get(c.group)!.push(c);
  }
  const names = [...groups.keys()].sort((a, b) => {
    const ia = GROUP_ORDER.indexOf(a), ib = GROUP_ORDER.indexOf(b);
    return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || a.localeCompare(b);
  });
  for (const g of names) {
    const list = groups.get(g)!;
    const card = el("section", { class: "card group-" + g.toLowerCase().replace(/[^a-z]+/g, "-") }, el("h2", {}, g));
    const grid = el("div", { class: "card-body" + (list.every((c) => c.type === "button") ? " buttons" : "") });
    for (const c of list) {
      const w = createWidget(c, (n) => signals.get(n), api);
      if (!w) continue;
      widgets.push(w);
      grid.append(w.root);
    }
    card.append(grid);
    box.append(card);
  }
  for (const w of widgets) w.update(values);
}

// keyboard shortcuts (ignored while typing)
const heldKeys = new Set<string>();
function keyName(e: KeyboardEvent) {
  return e.key.length === 1 ? e.key.toUpperCase() : e.key;
}
function onKey(e: KeyboardEvent, down: boolean) {
  const t = e.target as HTMLElement;
  if (t && (t.tagName === "INPUT" || t.tagName === "SELECT" || t.tagName === "TEXTAREA")) return;
  const k = keyName(e);
  if (down && heldKeys.has(k)) return;
  if (down) heldKeys.add(k);
  else heldKeys.delete(k);
  for (const w of widgets) {
    const sc = w.control.shortcut;
    if (!sc || !w.key) continue;
    const match = sc.toUpperCase() === k.toUpperCase() || (w.control.type === "rotary" && (k === "ArrowLeft" || k === "ArrowRight") && sc.startsWith("Arrow"));
    if (match && w.key(down, e)) {
      e.preventDefault();
      return;
    }
  }
}

// ---------------------------------------------------------------- right: target feedback
let feedbackCells: { sig: SignalDef; tile: HTMLElement; val: HTMLElement }[] = [];
function buildFeedback() {
  const box = $("feedback");
  box.replaceChildren();
  feedbackCells = [];
  if (!model) return;
  for (const p of model.pdus.filter((x) => x.direction === "rx")) {
    for (const s0 of p.signals) {
      if (p.e2e && (s0.name === p.e2e.counter_signal || s0.name === p.e2e.crc_signal)) continue;
      const s = signals.get(s0.name)!;
      const val = el("div", { class: "tile-val" });
      const tile = el("div", { class: "tile", title: `${s.name} (${p.name})${s.description ? "\n" + s.description : ""}` },
        el("div", { class: "tile-name" }, s.name.replace(/^TGT_/, "")), val);
      tile.addEventListener("click", () => select({ kind: "signal", name: s.name }));
      box.append(tile);
      feedbackCells.push({ sig: s, tile, val });
    }
  }
  if (!feedbackCells.length) box.append(el("p", { class: "muted" }, "This database has no feedback PDUs from the target."));
}

function refreshFeedback() {
  for (const { sig, tile, val } of feedbackCells) {
    const v = values.get(sig.name);
    val.textContent = formatValue(sig, v);
    const warn = /warn|chime|lock|aeb/i.test(sig.name) && (v ?? 0) !== 0;
    tile.classList.toggle("alert", warn);
  }
}

// ---------------------------------------------------------------- bottom: tabs
let activeTab = "signals";
function wireTabs() {
  document.querySelectorAll<HTMLButtonElement>(".tabs button[data-tab]").forEach((b) =>
    b.addEventListener("click", () => {
      activeTab = b.dataset.tab!;
      document.querySelectorAll(".tabs button").forEach((x) => x.classList.toggle("on", x === b));
      document.querySelectorAll<HTMLElement>(".tab").forEach((t) => (t.hidden = t.id !== "tab-" + activeTab));
      if (activeTab === "trace") renderTrace();
      if (activeTab === "mapping") pollMapping();
    }),
  );
  $<HTMLInputElement>("map-filter").addEventListener("input", renderMapping);
  $<HTMLSelectElement>("map-dir").addEventListener("change", renderMapping);
  $<HTMLInputElement>("trace-on").addEventListener("change", (e) => {
    traceOn = (e.target as HTMLInputElement).checked;
    api.request("trace", { enabled: traceOn }).catch(err);
  });
  $("trace-clear").addEventListener("click", () => { frames.length = 0; renderTrace(); });
  $<HTMLInputElement>("trace-filter").addEventListener("input", renderTrace);
  $<HTMLInputElement>("sig-filter").addEventListener("input", filterSignalTable);
}

// signals table
let sigRows: { sig: SignalDef; row: HTMLElement; val: HTMLElement }[] = [];
function buildSignalTable() {
  const tb = $("sig-body");
  tb.replaceChildren();
  sigRows = [];
  if (!model) return;
  for (const p of model.pdus)
    for (const s0 of p.signals) {
      const s = signals.get(s0.name)!;
      const val = el("td", { class: "val" });
      const row = el("tr", {}, el("td", {}, s.name), el("td", { class: "muted" }, p.name), el("td", {}, p.direction.toUpperCase()), val,
        el("td", { class: "muted" }, s.vss || ""));
      row.addEventListener("click", () => select({ kind: "signal", name: s.name }));
      tb.append(row);
      sigRows.push({ sig: s, row, val });
    }
  filterSignalTable();
}
function filterSignalTable() {
  const q = $<HTMLInputElement>("sig-filter").value.toLowerCase();
  for (const r of sigRows) r.row.hidden = !!q && !(`${r.sig.name} ${r.sig.pdu} ${r.sig.vss ?? ""}`.toLowerCase().includes(q));
}
function refreshSignalTable() {
  if (activeTab !== "signals") return;
  for (const r of sigRows) if (!r.row.hidden) r.val.textContent = formatValue(r.sig, values.get(r.sig.name));
}

// mapping: live view of the vehicle data connector (HMI signal -> conversion -> customer signal)
let mapping: ConnectorInfo | null = null;
let mapTimer = 0;
async function pollMapping() {
  clearTimeout(mapTimer);
  if (activeTab !== "mapping" || !model?.connector) return;
  try {
    mapping = (await api.request("connector")).connector as ConnectorInfo;
    renderMapping();
  } catch (e) {
    $("map-summary").textContent = (e as Error).message;
  }
  mapTimer = window.setTimeout(pollMapping, 400);
}
// long input lists (button encoders, bit packs) show only the active entries plus a count
function shortList(list: ConnectorInfo["rules"][number]["from"]) {
  if (list.length <= 4) return { shown: list, rest: 0 };
  const active = list.filter((x) => x.value !== 0).slice(0, 4);
  return { shown: active, rest: list.length - active.length };
}
function sideCell(list: ConnectorInfo["rules"][number]["from"], what: "signal" | "text") {
  const { shown, rest } = shortList(list);
  const items = shown.map((x) => el("span", {}, what === "signal" ? x.signal : x.text));
  if (rest) items.push(el("span", { class: "muted", title: list.map((x) => x.signal).join(", ") }, what === "signal" ? `+${rest} more (all 0)` : ""));
  return el("td", what === "text" ? { class: "val" } : {}, el("div", { class: "stack" }, ...items));
}
function renderMapping() {
  if (!mapping) return;
  const m = mapping;
  $("map-summary").textContent =
    `${m.name} v${m.version} · ${m.vehicle_db_name} · ${m.tx_updates} tx / ${m.rx_updates} rx conversions` + (m.errors ? ` · ${m.errors} errors: ${m.last_error}` : "");
  $("map-pdus").replaceChildren(
    ...m.vehicle_pdus.map((p) =>
      el("span", { class: "map-pdu" + (p.paused ? " paused" : ""), title: `${p.name} ${p.id} ${p.dir.toUpperCase()}${p.paused ? " (paused)" : ""}` },
        el("span", { class: "dot " + (p.dir === "tx" ? (p.tx ? "ok" : "warn") : p.timed_out ? "bad" : p.rx ? "ok" : "warn") }),
        `${p.name}`, el("small", {}, ` ${p.id} ${p.dir === "tx" ? p.tx : p.rx}`)),
    ),
  );
  const q = $<HTMLInputElement>("map-filter").value.toLowerCase();
  const dir = $<HTMLSelectElement>("map-dir").value;
  const rows = m.rules.filter((r) => (!dir || r.dir === dir) && (!q || [...r.from, ...r.to].some((x) => x.signal.toLowerCase().includes(q))));
  $("map-body").replaceChildren(
    ...rows.map((r) => {
      const tx = r.dir === "tx";
      const hmi = tx ? r.from : r.to, veh = tx ? r.to : r.from;
      const vpdus = [...new Set(veh.map((x) => x.pdu))].join(", ");
      const conv = el("td", { class: "arrow" }, `${tx ? "→" : "←"} ${r.kind === "direct" || r.conversion.startsWith(r.kind) ? "" : r.kind + " "}${r.conversion || "as is"}`);
      if (r.note) conv.append(el("div", { class: "note" }, r.note));
      return el("tr", {}, el("td", { class: "dir-" + r.dir }, r.dir.toUpperCase()), sideCell(hmi, "signal"), sideCell(hmi, "text"), conv,
        sideCell(veh, "signal"), sideCell(veh, "text"), el("td", { class: "muted" }, vpdus));
    }),
  );
}

// trace
function renderTrace() {
  const body = $("trace-body");
  const q = $<HTMLInputElement>("trace-filter").value.toLowerCase();
  const list = (q ? frames.filter((f) => `${f.pdu} ${f.dir} ${f.data}`.toLowerCase().includes(q)) : frames).slice(-300);
  body.replaceChildren(
    ...list.map((f) =>
      el("tr", { class: f.dir + (f.e2e_ok === false ? " e2e-bad" : "") }, el("td", {}, f.t.toFixed(4)), el("td", {}, f.dir.toUpperCase()), el("td", {}, f.pdu),
        el("td", {}, "0x" + f.id.toString(16).toUpperCase()), el("td", { class: "mono" }, f.data), el("td", { class: "muted" }, `${f.transport} ${f.source}`)),
    ),
  );
  const wrap = body.closest(".scroll") as HTMLElement;
  if (wrap) wrap.scrollTop = wrap.scrollHeight;
}

// scenarios
async function loadScenarios() {
  try {
    const r = await api.request("scenario_list");
    const list = $("scen-list");
    list.replaceChildren();
    for (const s of r.scenarios as { file: string; name: string; description?: string; tests?: number; error?: string }[]) {
      const run = el("button", { class: "primary" }, "Run");
      run.addEventListener("click", () => runScenario({ file: s.file }, s.name));
      list.append(el("div", { class: "scen" + (s.error ? " broken" : "") },
        el("div", {}, el("b", {}, s.name || s.file), el("div", { class: "muted" }, s.error ? s.error : `${s.tests} tests · ${s.file}`),
          s.description ? el("div", { class: "muted small" }, s.description) : null), run));
    }
    if (!(r.scenarios as unknown[]).length) list.append(el("p", { class: "muted" }, "No scenario files found (start the engine with --scenarios <folder>)."));
  } catch (e) {
    err(e);
  }
}

function runScenario(args: Record<string, unknown>, name: string) {
  $("scen-log").replaceChildren();
  $("scen-summary").textContent = `Running ${name}…`;
  api.request("scenario_run", args).catch(err);
}
function scenarioLog(m: { test: string; t: number; text: string; ok: boolean | null }) {
  const box = $("scen-log");
  box.append(el("div", { class: "logline " + (m.ok === true ? "pass" : m.ok === false ? "fail" : "") },
    el("span", { class: "muted" }, `${m.t.toFixed(2)}  `), el("span", { class: "muted" }, `${m.test} · `), m.text));
  box.scrollTop = box.scrollHeight;
}
function scenarioTest(m: TestResult) {
  $("scen-log").append(el("div", { class: "logline result " + m.status }, `${m.status.toUpperCase()}  ${m.name}  (${m.duration.toFixed(2)} s)${m.message ? "  " + m.message : ""}`));
}
function scenarioDone(m: SuiteResult) {
  const total = m.tests.length;
  $("scen-summary").textContent = `${m.name}: ${m.passed}/${total} passed in ${m.duration.toFixed(1)} s${m.reports?.length ? " · report " + m.reports[1] : ""}`;
  log(`Scenario ${m.name}: ${m.passed}/${total} passed`, m.passed === total ? "ok" : "error");
}

// events
function log(text: string, level: "info" | "warn" | "error" | "ok" = "info") {
  events.push({ t: new Date().toLocaleTimeString(), text, level });
  if (events.length > 500) events.shift();
  const box = $("events");
  box.append(el("div", { class: "logline " + level }, el("span", { class: "muted" }, events[events.length - 1].t + "  "), text));
  box.scrollTop = box.scrollHeight;
  const badge = $("events-badge");
  if (activeTab !== "events" && (level === "error" || level === "warn")) badge.hidden = false;
}

// ---------------------------------------------------------------- go
window.addEventListener("keydown", (e) => onKey(e, true));
window.addEventListener("keyup", (e) => onKey(e, false));
document.querySelector('.tabs button[data-tab="events"]')?.addEventListener("click", () => ($("events-badge").hidden = true));
$("scen-stop").addEventListener("click", () => api.request("scenario_stop").catch(err));
$("scen-reload").addEventListener("click", loadScenarios);
wireTopBar();
wireTabs();
buildInspector();
setConn(false);
api.connect();

function appendAll(parent: HTMLElement, ...nodes: (Node | null | undefined)[]): void {
  for (const n of nodes) if (n) parent.append(n);
}
