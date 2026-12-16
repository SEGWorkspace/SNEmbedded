// WebSocket client for the engine's control API: request/reply with ids, event subscription,
// automatic reconnect.
export class HmiApi {
    constructor(url) {
        this.url = url;
        this.ws = null;
        this.nextId = 1;
        this.pending = new Map();
        this.listeners = new Map();
        this.retry = 500;
        this.closedByUser = false;
        this.connected = false;
    }
    connect() {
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
            if (was)
                this.emit("close", {});
            if (!this.closedByUser) {
                setTimeout(() => this.connect(), this.retry);
                this.retry = Math.min(this.retry * 2, 4000);
            }
        };
        ws.onmessage = (ev) => {
            let msg;
            try {
                msg = JSON.parse(String(ev.data));
            }
            catch {
                return;
            }
            if (msg.type === "reply" && typeof msg.id === "number" && this.pending.has(msg.id)) {
                const p = this.pending.get(msg.id);
                this.pending.delete(msg.id);
                clearTimeout(p.timer);
                if (msg.ok)
                    p.resolve(msg);
                else
                    p.reject(new Error(msg.error || "request failed"));
                return;
            }
            this.emit(msg.type, msg);
        };
    }
    close() {
        this.closedByUser = true;
        this.ws?.close();
    }
    on(type, fn) {
        if (!this.listeners.has(type))
            this.listeners.set(type, new Set());
        this.listeners.get(type).add(fn);
        return () => this.listeners.get(type)?.delete(fn);
    }
    emit(type, msg) {
        this.listeners.get(type)?.forEach((fn) => {
            try {
                fn(msg);
            }
            catch (e) {
                console.error(e);
            }
        });
    }
    request(cmd, args = {}, timeoutMs = 5000) {
        if (!this.ws || this.ws.readyState !== WebSocket.OPEN)
            return Promise.reject(new Error("not connected"));
        const id = this.nextId++;
        return new Promise((resolve, reject) => {
            const timer = window.setTimeout(() => {
                this.pending.delete(id);
                reject(new Error(`${cmd}: no answer`));
            }, timeoutMs);
            this.pending.set(id, { resolve, reject, timer });
            this.ws.send(JSON.stringify({ cmd, id, ...args }));
        });
    }
    // fire-and-forget for high-rate inputs (sliders, touch moves)
    send(cmd, args = {}) {
        if (this.ws && this.ws.readyState === WebSocket.OPEN)
            this.ws.send(JSON.stringify({ cmd, ...args }));
    }
}
