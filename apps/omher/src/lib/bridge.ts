import type { BridgeError, BridgeEvent, EventName, EventOf, Op, OpParams, OpResult } from "./protocol";
import { modeIsKnown, modeKnown, remoteOnly } from "../app/remote";
import { t } from "../i18n";
import { mayRefuse, remoteRefusal } from "./remoteOps";

export type BridgeStatus = "connecting" | "open" | "closed";

/** Format a bridge rejection (`{ code, message }` plain object) or Error into readable text (never `[object Object]`). */
export function bridgeErrorText(e: unknown): string {
  if (e instanceof Error && e.message) return e.message;
  if (typeof e === "object" && e !== null) {
    const obj = e as { message?: unknown; code?: unknown };
    if (typeof obj.message === "string" && obj.message.trim()) return obj.message;
    if (typeof obj.code === "string" && obj.code.trim()) return obj.code;
  }
  return String(e);
}

export const DEFAULT_BRIDGE_URL = "ws://127.0.0.1:5308/?token=dev";

/** Tauri app -> `bridge_url` command; e2e -> the page's `__OMHER_BRIDGE_URL__` stand-in for that command; browser ->
 *  VITE_OMHER_BRIDGE; else the dev default. Asked again before every dial: a bridge that died and came back listens
 *  on a new port with a new token. */
export async function resolveBridgeUrl(): Promise<string> {
  if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
    const { invoke } = await import("@tauri-apps/api/core");
    return invoke<string>("bridge_url");
  }
  const standIn = typeof window !== "undefined" ? (window as { __OMHER_BRIDGE_URL__?: () => Promise<string> }).__OMHER_BRIDGE_URL__ : undefined;
  if (standIn) return standIn();
  const fromEnv = import.meta.env?.VITE_OMHER_BRIDGE as string | undefined;
  return fromEnv || DEFAULT_BRIDGE_URL;
}

type Pending = { resolve: (v: never) => void; reject: (e: BridgeError) => void };
type Handler<K extends EventName> = (ev: EventOf<K>) => void;

export interface BridgeOptions {
  /** Override URL resolution (tests). A function is asked again before every dial, as `resolveBridgeUrl` is. */
  url?: string | (() => Promise<string>);
  /** Override the WebSocket constructor (tests). */
  WebSocketImpl?: typeof WebSocket;
  /** Backoff bounds in ms. */
  minDelay?: number;
  maxDelay?: number;
}

export class BridgeClient {
  status: BridgeStatus = "closed";
  private ws: WebSocket | null = null;
  private seq = 0;
  private pending = new Map<string, Pending>();
  private handlers = new Map<string, Set<(ev: never) => void>>();
  private statusHandlers = new Set<(s: BridgeStatus) => void>();
  private attempt = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private stopped = true;
  private generation = 0;
  private firstOpen: { resolve: () => void; reject: (e: unknown) => void }[] = [];

  constructor(private opts: BridgeOptions = {}) {}

  /** Starts connecting and resolves on the first successful open. Keeps reconnecting afterwards. */
  connect(): Promise<void> {
    if (this.status === "open") return Promise.resolve();
    const p = new Promise<void>((resolve, reject) => this.firstOpen.push({ resolve, reject }));
    if (this.stopped) {
      this.stopped = false;
      void this.dial();
    }
    return p;
  }

  close(): void {
    this.stopped = true;
    this.generation++;
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    const ws = this.ws;
    this.ws = null;
    ws?.close();
    this.failPending({ code: "disconnected", message: "bridge connection closed" });
    this.setStatus("closed");
    const waiting = this.firstOpen.splice(0);
    for (const w of waiting) w.reject({ code: "disconnected", message: "bridge connection closed" });
  }

  request<K extends Op>(op: K, params?: OpParams<K>, timeoutMs?: number): Promise<OpResult<K>> {
    // Remote-only mode's one outgoing filter (rule 47, remoteOps.ts): an op that could carry this computer's folder,
    // path or file bytes waits until the mode is known, and on a server it is refused here, before the socket
    if (mayRefuse(op) && !modeIsKnown()) return modeKnown().then(() => this.request(op, params, timeoutMs));
    if (remoteOnly()) {
      const why = remoteRefusal(op, params as Record<string, unknown> | undefined);
      if (why) return Promise.reject<OpResult<K>>({ code: "remote_only", message: t(why), sent: false });
      const bot = (params as { bot?: unknown } | undefined)?.bot;
      if (typeof bot === "string" && bot.includes(":")) {
        return Promise.reject<OpResult<K>>({ code: "remote_only", message: t("remote.serverChatOnly"), sent: false });
      }
    }
    const ws = this.ws;
    if (!ws || ws.readyState !== 1) {
      // `sent: false`: refused here, so the bridge never saw it (a request lost with the socket has no such mark)
      return Promise.reject<OpResult<K>>({ code: "disconnected", message: "bridge is not connected", sent: false });
    }
    const id = `r${++this.seq}`;
    return new Promise<OpResult<K>>((resolve, reject) => {
      const timer = timeoutMs === undefined ? undefined : setTimeout(() => {
        this.pending.delete(id);
        reject({ code: "timeout", message: "bridge request timed out" });
      }, timeoutMs);
      this.pending.set(id, {
        resolve: (value) => { clearTimeout(timer); resolve(value); },
        reject: (error) => { clearTimeout(timer); reject(error); },
      });
      try {
        ws.send(JSON.stringify({ ...(params ?? {}), id, op }));
      } catch (error) {
        this.pending.delete(id);
        clearTimeout(timer);
        reject(error);
      }
    });
  }

  on<K extends EventName>(event: K, handler: Handler<K>): () => void {
    let set = this.handlers.get(event);
    if (!set) this.handlers.set(event, (set = new Set()));
    set.add(handler as (ev: never) => void);
    return () => set!.delete(handler as (ev: never) => void);
  }

  /** Every event, whatever its type. */
  onAny(handler: (ev: BridgeEvent) => void): () => void {
    return this.on("*" as EventName, handler as Handler<EventName>);
  }

  onStatus(handler: (s: BridgeStatus) => void): () => void {
    this.statusHandlers.add(handler);
    return () => this.statusHandlers.delete(handler);
  }

  private setStatus(s: BridgeStatus) {
    if (this.status === s) return;
    this.status = s;
    for (const h of [...this.statusHandlers]) h(s);
  }

  private async dial(): Promise<void> {
    if (this.stopped) return;
    const generation = ++this.generation;
    this.setStatus("connecting");
    let url: string;
    try {
      const u = this.opts.url;
      url = typeof u === "string" ? u : u ? await u() : await resolveBridgeUrl();
    } catch {
      if (generation === this.generation) this.scheduleReconnect();
      return;
    }
    if (this.stopped || generation !== this.generation) return;
    const WS = this.opts.WebSocketImpl ?? WebSocket;
    let ws: WebSocket;
    try {
      ws = new WS(url);
    } catch {
      this.scheduleReconnect();
      return;
    }
    this.ws = ws;
    ws.onopen = () => {
      if (this.ws !== ws) return;
      this.attempt = 0;
      this.setStatus("open");
      for (const w of this.firstOpen.splice(0)) w.resolve();
    };
    ws.onmessage = (m) => {
      if (this.ws === ws) this.onFrame(typeof m.data === "string" ? m.data : String(m.data));
    };
    ws.onclose = () => {
      if (this.ws !== ws) return;
      this.ws = null;
      this.failPending({ code: "disconnected", message: "bridge connection lost" });
      this.scheduleReconnect();
    };
    ws.onerror = () => {
      /* onclose follows */
    };
  }

  private scheduleReconnect() {
    if (this.stopped) return;
    this.setStatus("closed");
    const min = this.opts.minDelay ?? 250;
    const max = this.opts.maxDelay ?? 5000;
    const delay = Math.min(max, min * 2 ** this.attempt);
    this.attempt += 1;
    this.timer = setTimeout(() => {
      this.timer = null;
      void this.dial();
    }, delay);
  }

  private failPending(err: BridgeError) {
    const all = [...this.pending.values()];
    this.pending.clear();
    for (const p of all) p.reject(err);
  }

  private onFrame(raw: string) {
    let msg: Record<string, unknown>;
    try {
      msg = JSON.parse(raw);
    } catch {
      return;
    }
    if (typeof msg !== "object" || msg === null) return;
    if (typeof msg.event === "string") {
      const ev = msg as unknown as BridgeEvent;
      for (const key of [ev.event, "*"]) {
        const set = this.handlers.get(key);
        if (set) for (const h of [...set]) h(ev as never);
      }
      return;
    }
    if (typeof msg.id === "string") {
      const p = this.pending.get(msg.id);
      if (!p) return;
      this.pending.delete(msg.id);
      if (msg.ok) p.resolve(msg.result as never);
      else p.reject((msg.error as BridgeError) ?? { code: "unknown", message: "request failed" });
    }
  }
}
