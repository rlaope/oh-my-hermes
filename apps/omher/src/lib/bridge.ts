import type { BridgeError, BridgeEvent, EventName, EventOf, Op, OpParams, OpResult } from "./protocol";
import { modeIsKnown, modeKnown, remoteOnly, wslMode } from "../app/remote";
import { t } from "../i18n";
import { mayRefuse, remoteRefusal, wslRefusal } from "./remoteOps";

export type BridgeStatus = "connecting" | "open" | "closed";
export const PHONE_SCOPE_FRAME_KEY = "__omher_phone_scope__";
const OWNER_SCOPE_RE = /^[a-f0-9]{64}$/;

export interface OwnerScopeAttestation {
  settled: boolean;
  scope: string | null;
}

function parseOwnerScopeValue(value: unknown): string | null {
  return typeof value === "string" && OWNER_SCOPE_RE.test(value) ? value : null;
}

/** Opt into the server's one-time upgrade metadata frame ONLY for a local phone `/bridge` socket
 *  (never for remote SSH `?link=` peers, desktop, or unrelated URLs). */
export function prepareLocalPhoneBridgeUrl(rawUrl: string, forceOptIn?: boolean): { url: string; optIn: boolean } {
  let u: URL;
  try {
    u = new URL(rawUrl);
  } catch {
    return { url: rawUrl, optIn: false };
  }
  if (u.searchParams.has("link")) return { url: rawUrl, optIn: false };
  let matchesLocalPhone = false;
  if (typeof window !== "undefined") {
    const w = window as { __OMHER_RELAY__?: unknown; __OMHER_REMOTE_BRIDGE__?: unknown };
    if (typeof w.__OMHER_RELAY__ === "string" && typeof w.__OMHER_REMOTE_BRIDGE__ === "string") {
      try {
        const rb = new URL(w.__OMHER_REMOTE_BRIDGE__);
        matchesLocalPhone = rb.origin === u.origin && rb.pathname === u.pathname && !rb.searchParams.has("link");
      } catch {
        matchesLocalPhone = false;
      }
    }
  }
  const optIn = Boolean(forceOptIn) || matchesLocalPhone;
  if (!optIn) return { url: rawUrl, optIn: false };
  if (u.searchParams.get("scope") !== "1") u.searchParams.set("scope", "1");
  return { url: u.href, optIn: true };
}

/** No reply after a write is different from a refusal before it reached the socket. */
export function replyUnconfirmed(failure: unknown, linkMayHaveDropped = false): boolean {
  const f = failure as { code?: unknown; sent?: unknown } | null;
  return (
    f?.sent !== false &&
    (f?.code === "disconnected" ||
      f?.code === "timeout" ||
      f?.code === "uncertain" ||
      f?.code === "lost" ||
      (linkMayHaveDropped && f?.code === "bot_offline"))
  );
}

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

type Pending = { resolve: (v: never) => void; reject: (e: BridgeError) => void; at?: number };
type Held = { go: () => void; refuse: (e: BridgeError) => void };
const STABLE_MS = 10_000;
const HOLD_MS = 10_000;
const PROBE_MIN_MS = 1500;
const PROBE_MAX_MS = 10_000;
type Handler<K extends EventName> = (ev: EventOf<K>) => void;

export interface BridgeOptions {
  /** Override URL resolution (tests). A function is asked again before every dial, as `resolveBridgeUrl` is. */
  url?: string | (() => Promise<string>);
  /** Override the WebSocket constructor (tests). */
  WebSocketImpl?: typeof WebSocket;
  /** Opt into the server's one-time upgrade scope metadata frame for local phone bridges (tests). */
  phoneScope?: boolean;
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
  private scopeHandlers = new Set<(a: OwnerScopeAttestation) => void>();
  private scopePending = false;
  private ownerScopeState: OwnerScopeAttestation = { settled: true, scope: null };
  private attempt = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private stopped = true;
  private firstOpen: { resolve: () => void; reject: (e: unknown) => void }[] = [];
  private openedAt = 0;
  private srtt: number | null = null;
  private probe: ReturnType<typeof setTimeout> | null = null;
  private held: Held[] | null = null;
  private unwatch: (() => void) | null = null;

  constructor(private opts: BridgeOptions = {}) {}

  /** Starts connecting and resolves on the first successful open. Keeps reconnecting afterwards. */
  connect(): Promise<void> {
    if (this.status === "open") return Promise.resolve();
    const p = new Promise<void>((resolve, reject) => this.firstOpen.push({ resolve, reject }));
    if (this.stopped) {
      this.stopped = false;
      this.unwatch = watchWake(() => this.wake());
      void this.dial();
    }
    return p;
  }

  /** The page came back (shown again, back online, restored from bfcache): re-dial or probe once. */
  wake(): void {
    if (this.stopped) return;
    if (this.status === "closed" && this.timer) {
      clearTimeout(this.timer);
      this.timer = null;
      void this.dial();
      return;
    }
    const ws = this.ws;
    if (this.status !== "open" || !ws || this.probe) return;
    this.held ??= [];
    const id = `r${++this.seq}`;
    const wait = Math.min(PROBE_MAX_MS, Math.max(PROBE_MIN_MS, 4 * (this.srtt ?? 0) + 500));
    this.probe = setTimeout(() => {
      this.probe = null;
      this.pending.delete(id);
      if (this.ws !== ws) return;
      this.ws = null;
      this.scopePending = false;
      this.setOwnerScope({ settled: true, scope: null });
      ws.close();
      this.failPending({ code: "disconnected", message: "bridge connection lost" });
      void this.dial();
    }, wait);
    const settle = () => {
      if (this.probe) clearTimeout(this.probe);
      this.probe = null;
    };
    this.pending.set(id, {
      resolve: () => {
        settle();
        this.release();
      },
      reject: settle,
    });
    ws.send(JSON.stringify({ id, op: "hello" }));
  }

  private release() {
    const held = this.held ?? [];
    this.held = null;
    for (const h of held) h.go();
  }

  private refuseHeld(message: string) {
    const held = this.held ?? [];
    this.held = null;
    for (const h of held) h.refuse({ code: "disconnected", message, sent: false });
  }

  close(): void {
    this.stopped = true;
    this.unwatch?.();
    this.unwatch = null;
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    if (this.probe) clearTimeout(this.probe);
    this.probe = null;
    this.refuseHeld("bridge connection closed");
    const ws = this.ws;
    this.ws = null;
    this.scopePending = false;
    this.setOwnerScope({ settled: true, scope: null });
    ws?.close();
    this.failPending({ code: "disconnected", message: "bridge connection closed" });
    this.setStatus("closed");
    const waiting = this.firstOpen.splice(0);
    for (const w of waiting) w.reject({ code: "disconnected", message: "bridge connection closed" });
  }

  request<K extends Op>(op: K, params?: OpParams<K>, options?: { immediate: true; timeoutMs: number }): Promise<OpResult<K>> {
    // Remote-only mode's one outgoing filter (rule 47, remoteOps.ts): an op that could carry this computer's folder,
    // path or file bytes waits until the mode is known, and on a server it is refused here, before the socket
    if (options && (this.held || (mayRefuse(op) && !modeIsKnown()))) {
      return Promise.reject({ code: "disconnected", message: "bridge not ready", sent: false });
    }
    if (mayRefuse(op) && !modeIsKnown()) return modeKnown().then(() => this.request(op, params));
    if (remoteOnly()) {
      const why = remoteRefusal(op, params as Record<string, unknown> | undefined);
      if (why) return Promise.reject<OpResult<K>>({ code: "remote_only", message: t(why), sent: false });
    }
    if (wslMode()) {
      const why = wslRefusal(op, params as Record<string, unknown> | undefined);
      if (why) return Promise.reject<OpResult<K>>({ code: "wsl_path_refused", message: t(why), sent: false });
    }
    const held = this.held;
    if (held)
      return new Promise<OpResult<K>>((resolve, reject) => {
        const h: Held = {
          go: () => {
            clearTimeout(late);
            this.request(op, params).then(resolve, reject);
          },
          refuse: (e) => {
            clearTimeout(late);
            reject(e);
          },
        };
        const late = setTimeout(() => {
          const at = this.held?.indexOf(h) ?? -1;
          if (at >= 0) this.held!.splice(at, 1);
          reject({ code: "disconnected", message: "bridge is not connected", sent: false });
        }, HOLD_MS);
        held.push(h);
      });
    const ws = this.ws;
    if (!ws || ws.readyState !== 1) {
      // `sent: false`: refused here, so the bridge never saw it (a request lost with the socket has no such mark)
      return Promise.reject<OpResult<K>>({ code: "disconnected", message: "bridge is not connected", sent: false });
    }
    const id = `r${++this.seq}`;
    const replyMs = options?.timeoutMs;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const pending = new Promise<OpResult<K>>((resolve, reject) => {
      this.pending.set(id, { resolve: resolve as (v: never) => void, reject, at: Date.now() });
      try {
        ws.send(JSON.stringify({ ...(params ?? {}), id, op }));
      } catch (e) {
        this.pending.delete(id);
        reject(e);
        return;
      }
      if (replyMs !== undefined) {
        timer = setTimeout(() => {
          if (this.pending.delete(id)) reject({ code: "timeout", message: "bridge reply timed out" });
        }, replyMs);
      }
    });
    return replyMs !== undefined ? pending.finally(() => clearTimeout(timer)) : pending;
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

  ownerScope(): OwnerScopeAttestation {
    return this.ownerScopeState;
  }

  onOwnerScope(handler: (a: OwnerScopeAttestation) => void): () => void {
    this.scopeHandlers.add(handler);
    return () => this.scopeHandlers.delete(handler);
  }

  private setOwnerScope(next: OwnerScopeAttestation) {
    if (this.ownerScopeState.settled === next.settled && this.ownerScopeState.scope === next.scope) return;
    this.ownerScopeState = next;
    for (const h of [...this.scopeHandlers]) h(next);
  }

  private setStatus(s: BridgeStatus) {
    if (this.status === s) return;
    this.status = s;
    for (const h of [...this.statusHandlers]) h(s);
  }

  private async dial(): Promise<void> {
    if (this.stopped) return;
    this.setStatus("connecting");
    let url: string;
    try {
      const u = this.opts.url;
      url = typeof u === "string" ? u : u ? await u() : await resolveBridgeUrl();
    } catch {
      this.scheduleReconnect();
      return;
    }
    if (this.stopped) return;
    const WS = this.opts.WebSocketImpl ?? WebSocket;
    const prepared = prepareLocalPhoneBridgeUrl(url, this.opts.phoneScope);
    let ws: WebSocket;
    try {
      ws = new WS(prepared.url);
    } catch {
      this.scheduleReconnect();
      return;
    }
    this.ws = ws;
    this.scopePending = false;
    ws.onopen = () => {
      if (this.ws !== ws) return;
      this.openedAt = Date.now();
      this.scopePending = prepared.optIn;
      this.setOwnerScope({ settled: !prepared.optIn, scope: null });
      this.setStatus("open");
      for (const w of this.firstOpen.splice(0)) w.resolve();
      this.release();
    };
    ws.onmessage = (m) => {
      if (this.ws !== ws) return;
      const raw = typeof m.data === "string" ? m.data : String(m.data);
      if (this.scopePending) {
        this.scopePending = false;
        let parsed: unknown = null;
        try {
          parsed = JSON.parse(raw);
        } catch {
          /* fall through */
        }
        if (
          parsed &&
          typeof parsed === "object" &&
          !Array.isArray(parsed) &&
          Object.keys(parsed as Record<string, unknown>).length === 1 &&
          Object.prototype.hasOwnProperty.call(parsed, PHONE_SCOPE_FRAME_KEY)
        ) {
          const scope = parseOwnerScopeValue((parsed as Record<string, unknown>)[PHONE_SCOPE_FRAME_KEY]);
          this.setOwnerScope({ settled: true, scope });
          return;
        }
        this.setOwnerScope({ settled: true, scope: null });
      }
      this.onFrame(raw);
    };
    ws.onclose = () => {
      if (this.ws !== ws) return;
      this.ws = null;
      this.scopePending = false;
      this.setOwnerScope({ settled: true, scope: null });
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
    this.refuseHeld("bridge is not connected");
    if (this.openedAt && Date.now() - this.openedAt >= STABLE_MS) this.attempt = 0;
    this.openedAt = 0;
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
      if (p.at !== undefined) {
        const rtt = Date.now() - p.at;
        this.srtt = this.srtt === null ? rtt : (this.srtt * 7 + rtt) / 8;
      }
      if (msg.ok) p.resolve(msg.result as never);
      else p.reject((msg.error as BridgeError) ?? { code: "unknown", message: "request failed" });
    }
  }
}

/** Calls `wake` when the page comes back: shown again, back online, or restored from the back-forward cache. */
function watchWake(wake: () => void): () => void {
  if (typeof document === "undefined" || typeof window === "undefined" || typeof window.addEventListener !== "function") return () => {};
  const onShow = () => {
    if (document.visibilityState === "visible") wake();
  };
  const onRestore = (e: Event) => {
    if ((e as PageTransitionEvent).persisted) wake();
  };
  document.addEventListener("visibilitychange", onShow);
  window.addEventListener("online", wake);
  window.addEventListener("pageshow", onRestore);
  return () => {
    document.removeEventListener("visibilitychange", onShow);
    window.removeEventListener("online", wake);
    window.removeEventListener("pageshow", onRestore);
  };
}
