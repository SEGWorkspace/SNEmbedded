// WebSocket client for the engine's control API: request/reply with ids, event subscription,
// automatic reconnect.

type Listener = (msg: any) => void;

export class HmiApi {
  private ws: WebSocket | null = null;
  private nextId = 1;
  private pending = new Map<number, { resolve: (v: any) => void; reject: (e: Error) => void; timer: number }>();
  private listeners = new Map<string, Set<Listener>>();
  private retry = 500;
  private closedByUser = false;
  connected = false;

  constructor(private url: string) {}

  connect(): void {
    this.closedByUser = false;
    const ws = new WebSocket(this.url);
    this.ws = ws;
    ws.onopen = () => {
      this.connected = true;
      this.retry = 500;
      this.emit("open", {});
    };
    ws.onclose = () => {
      const was = this.connected;
      this.connected = false;
      for (const [, p] of this.pending) {
        clearTimeout(p.timer);
        p.reject(new Error("connection closed"));
      }
      this.pending.clear();
      if (was) this.emit("close", {});
      if (!this.closedByUser) {
        setTimeout(() => this.connect(), this.retry);
        this.retry = Math.min(this.retry * 2, 4000);
      }
    };
    ws.onmessage = (ev) => {
      let msg: any;
      try {
        msg = JSON.parse(String(ev.data));
      } catch {
        return;
      }
      if (msg.type === "reply" && typeof msg.id === "number" && this.pending.has(msg.id)) {
        const p = this.pending.get(msg.id)!;
        this.pending.delete(msg.id);
        clearTimeout(p.timer);
        if (msg.ok) p.resolve(msg);
        else p.reject(new Error(msg.error || "request failed"));
        return;
      }
      this.emit(msg.type, msg);
    };
  }

  close(): void {
    this.closedByUser = true;
    this.ws?.close();
  }

  on(type: string, fn: Listener): () => void {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type)!.add(fn);
    return () => this.listeners.get(type)?.delete(fn);
  }

  private emit(type: string, msg: any): void {
    this.listeners.get(type)?.forEach((fn) => {
      try {
        fn(msg);
      } catch (e) {
        console.error(e);
      }
    });
  }

  request<T = any>(cmd: string, args: Record<string, unknown> = {}, timeoutMs = 5000): Promise<T> {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return Promise.reject(new Error("not connected"));
    const id = this.nextId++;
    return new Promise<T>((resolve, reject) => {
      const timer = window.setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`${cmd}: no answer`));
      }, timeoutMs);
      this.pending.set(id, { resolve, reject, timer });
      this.ws!.send(JSON.stringify({ cmd, id, ...args }));
    });
  }

  // fire-and-forget for high-rate inputs (sliders, touch moves)
  send(cmd: string, args: Record<string, unknown> = {}): void {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify({ cmd, ...args }));
  }
}
