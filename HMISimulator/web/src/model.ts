// Types of the engine's control API (see docs/CONTROL_API.md) and value formatting helpers.

export interface SignalDef {
  name: string;
  start_bit: number;
  length: number;
  byte_order?: "intel" | "motorola";
  value_type?: "unsigned" | "signed" | "float32" | "float64";
  factor?: number;
  offset?: number;
  minimum?: number;
  maximum?: number;
  unit?: string;
  initial?: number;
  enum?: Record<string, string>;
  vss?: string;
  description?: string;
  pdu?: string; // filled in by the client
}

export interface PduDef {
  name: string;
  id: string;
  length: number;
  direction: "tx" | "rx";
  cycle_ms?: number;
  timeout_ms?: number;
  send_on_change?: boolean;
  transport?: string;
  description?: string;
  someip?: { service: string; method: string; instance: number };
  e2e?: { counter_signal: string; crc_signal: string; data_id: number };
  signals: SignalDef[];
}

export interface ControlDef {
  name: string;
  type: "button" | "toggle" | "selector" | "slider" | "rotary" | "touch" | "number";
  signal: string;
  group: string;
  label?: string;
  on_value?: number;
  off_value?: number;
  step?: number;
  wrap?: boolean;
  push_signal?: string;
  x_signal?: string;
  y_signal?: string;
  shortcut?: string;
}

export interface TransportCfg {
  name: string;
  type: string;
  protocol: string;
  remote: string;
  listen: string;
  multicast?: string;
  interface?: string;
  mirror_all?: boolean;
  [k: string]: unknown;
}

export interface Model {
  database: { name: string; version: string; description?: string };
  role: "hmi" | "target" | "monitor";
  transports: TransportCfg[];
  pdus: PduDef[];
  controls: ControlDef[];
  vehicle_model: { enabled: boolean; [k: string]: unknown };
  connector?: { name: string; customer: string; vehicle_db: string };
}

export interface ConnectorSide { signal: string; value: number; text: string; pdu: string }
export interface ConnectorRule {
  dir: "tx" | "rx";
  index: number;
  kind: string;
  conversion: string;
  note: string;
  from: ConnectorSide[];
  to: ConnectorSide[];
}
export interface ConnectorInfo {
  name: string;
  customer: string;
  version: string;
  vehicle_db_name: string;
  tx_updates: number;
  rx_updates: number;
  errors: number;
  last_error: string;
  rules: ConnectorRule[];
  vehicle_pdus: { name: string; id: string; dir: "tx" | "rx"; tx: number; rx: number; timed_out: boolean; paused: boolean }[];
}

export interface TransportStatus {
  name: string;
  type: string;
  protocol: string;
  remote: string;
  listen: string;
  describe: string;
  connected: boolean;
  tx_frames: number;
  rx_frames: number;
  tx_bytes: number;
  rx_bytes: number;
  errors: number;
  last_error: string;
}

export interface PduStatus {
  name: string;
  tx: number;
  rx: number;
  timed_out: boolean;
  e2e_errors: number;
  paused: boolean;
  sending: boolean;
}

export interface Status {
  type: "status";
  running: boolean;
  role: string;
  uptime: number;
  vehicle_model: boolean;
  scenario_running: boolean;
  replay_running: boolean;
  recording: string;
  transports: TransportStatus[];
  pdus: PduStatus[];
  connector?: { name: string; customer: string; tx_updates: number; rx_updates: number; errors: number; last_error: string };
}

export interface Frame {
  t: number;
  dir: "tx" | "rx";
  pdu: string;
  id: number;
  data: string;
  transport: string;
  source: string;
  e2e_ok?: boolean;
}

export interface StepLog {
  test: string;
  t: number;
  text: string;
  ok: boolean | null;
}

export interface TestResult {
  name: string;
  status: "passed" | "failed" | "error" | "skipped";
  duration: number;
  message: string;
  log: { t: number; text: string; ok: boolean | null }[];
}

export interface SuiteResult {
  name: string;
  passed: number;
  failed: number;
  errors: number;
  skipped: number;
  duration: number;
  tests: TestResult[];
  reports?: string[];
}

// ---------------------------------------------------------------- helpers
export function physMin(s: SignalDef): number {
  if (s.minimum !== undefined) return s.minimum;
  const f = s.factor ?? 1, o = s.offset ?? 0;
  if (s.value_type === "float32" || s.value_type === "float64") return -1e6;
  const rawMin = s.value_type === "signed" ? -(2 ** (s.length - 1)) : 0;
  const rawMax = s.value_type === "signed" ? 2 ** (s.length - 1) - 1 : 2 ** s.length - 1;
  return Math.min(rawMin * f + o, rawMax * f + o);
}

export function physMax(s: SignalDef): number {
  if (s.maximum !== undefined) return s.maximum;
  const f = s.factor ?? 1, o = s.offset ?? 0;
  if (s.value_type === "float32" || s.value_type === "float64") return 1e6;
  const rawMin = s.value_type === "signed" ? -(2 ** (s.length - 1)) : 0;
  const rawMax = s.value_type === "signed" ? 2 ** (s.length - 1) - 1 : 2 ** s.length - 1;
  return Math.max(rawMin * f + o, rawMax * f + o);
}

export function enumLabel(s: SignalDef, v: number): string | undefined {
  if (!s.enum) return undefined;
  const raw = (v - (s.offset ?? 0)) / (s.factor ?? 1);
  const r = Math.round(raw);
  if (Math.abs(raw - r) > 1e-9) return undefined;
  return s.enum[String(r)];
}

export function enumEntries(s: SignalDef): { value: number; label: string }[] {
  if (!s.enum) return [];
  return Object.entries(s.enum)
    .map(([k, label]) => ({ value: Number(k) * (s.factor ?? 1) + (s.offset ?? 0), label }))
    .sort((a, b) => a.value - b.value);
}

export function decimals(s: SignalDef): number {
  const f = s.factor ?? 1;
  if (Number.isInteger(f)) return 0;
  return Math.min(4, Math.max(0, -Math.floor(Math.log10(f))));
}

export function formatValue(s: SignalDef | undefined, v: number | undefined): string {
  if (v === undefined || v === null || Number.isNaN(v)) return "—";
  if (!s) return String(v);
  const l = enumLabel(s, v);
  if (l !== undefined) return l;
  const txt = v.toFixed(decimals(s));
  return s.unit ? `${txt} ${s.unit}` : txt;
}

export function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  attrs: Record<string, string | number | boolean | undefined> = {},
  ...children: (Node | string | null | undefined)[]
): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === false) continue;
    if (k === "class") e.className = String(v);
    else if (k === "text") e.textContent = String(v);
    else e.setAttribute(k, v === true ? "" : String(v));
  }
  for (const c of children) {
    if (c === null || c === undefined) continue;
    e.append(typeof c === "string" ? document.createTextNode(c) : c);
  }
  return e;
}
