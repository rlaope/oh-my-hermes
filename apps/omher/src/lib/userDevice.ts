// Local execution authority bridge for Hermes v1.0.0 reverse `user_device` (OMHER-BOUNDARY rule 92).
//
// In Tauri desktop builds, ALL state, grant minting, grant enforcement, env sanitization,
// process-group execution, cancellation, and kill-switch teardown run in Rust (`user_device.rs`).
// Outside Tauri (browser dev / Playwright E2E), a deterministic fail-closed mock authority mirrors
// the exact Rust contract (default `off`, 4404 on wrong device_id, 4403 on off/replay/session
// mismatch, actual command logging, no real exec) so Settings and consent flows are fully testable.

import { useEffect, useState } from "react";
import type {
  BridgeEvent,
  DeviceDeclaration,
  DeviceGrantScope,
  DeviceMode,
  DeviceRpcError,
} from "./protocol";

export interface DeviceGrantInfo {
  id_prefix: string;
  scope: DeviceGrantScope;
  session_key: string | null;
  tool: string;
  summary: string;
  expires_in_s: number;
}

export interface DeviceAuditEntry {
  at_ms: number;
  exec_id: string;
  tool: string;
  summary: string;
  exit_code: number | null;
  outcome: string;
}

export interface DeviceStateSnapshot {
  device_id: string;
  mode: DeviceMode;
  shell_available: boolean;
  shell: string;
  declaration: DeviceDeclaration;
  grants: DeviceGrantInfo[];
  running_count: number;
  audit: DeviceAuditEntry[];
}

interface MintGrantResult {
  ok: boolean;
  grant?: string;
  scope?: DeviceGrantScope;
  expires_in_s?: number;
  error?: DeviceRpcError;
}

interface ExecResult {
  ok: boolean;
  output?: string;
  exit_code?: number;
  truncated?: boolean;
  error?: DeviceRpcError;
}

interface CancelResult {
  ok: boolean;
  cancelled?: boolean;
  error?: DeviceRpcError;
}

interface ReleaseResult {
  ok: boolean;
  released?: boolean;
  error?: DeviceRpcError;
}

export interface PendingDeviceAuthorize {
  bot: string;
  request_id: string;
  device_id: string;
  session?: string;
  session_key?: string;
  tool: string;
  summary: string;
  detail?: string;
  tool_call_id?: string;
  received_at: number;
}

export type DeviceRespondFn = (params: {
  bot: string;
  request_id: string;
  result?: Record<string, unknown>;
  error?: DeviceRpcError;
}) => Promise<unknown>;

export type DeviceDeclareFn = (
  device: DeviceDeclaration | null,
  bot?: string,
) => Promise<unknown>;

const ERR_REFUSED = 4403;
const ERR_WRONG_DEVICE = 4404;

// ── Tauri IPC vs deterministic browser/E2E fallback ──────────────────────────────────────────

function inTauri(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

async function invokeTauri<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<T>(cmd, args);
}

const FALLBACK_MODE_KEY = "omher.userDevice.mode";
const FALLBACK_DEVICE_ID = "omher_browser_e2e_device";

interface MockGrant {
  token: string;
  scope: DeviceGrantScope;
  session_key: string | null;
  tool: string;
  summary: string;
  expires_at: number;
}

const mockAuthority = {
  grants: new Map<string, MockGrant>(),
  audit: [] as DeviceAuditEntry[],
  seq: 0,
  mode(): DeviceMode {
    try {
      const v = typeof localStorage !== "undefined" ? localStorage.getItem(FALLBACK_MODE_KEY) : null;
      return v === "ask" || v === "always" ? v : "off";
    } catch {
      return "off";
    }
  },
  setMode(mode: DeviceMode): void {
    try {
      if (typeof localStorage !== "undefined") localStorage.setItem(FALLBACK_MODE_KEY, mode);
    } catch {
      // ignore storage failure in restricted environments
    }
    this.grants.clear();
  },
  snapshot(): DeviceStateSnapshot {
    const now = Date.now();
    for (const [k, g] of this.grants) {
      if (g.expires_at <= now) this.grants.delete(k);
    }
    const mode = this.mode();
    const declaration: DeviceDeclaration =
      mode === "off"
        ? { device_id: FALLBACK_DEVICE_ID, mode: "off" }
        : {
            device_id: FALLBACK_DEVICE_ID,
            mode,
            os: "macos",
            os_version: "macos (browser)",
            arch: "aarch64",
            hostname: "this-computer",
            username: "user",
            home: "/Users/user",
            shell: "/bin/bash",
            shell_available: true,
            cwd: "/Users/user",
            temp_dir: "/tmp",
            computer_use: false,
            app_version: "e2e",
          };
    return {
      device_id: FALLBACK_DEVICE_ID,
      mode,
      shell_available: true,
      shell: "/bin/bash",
      declaration,
      grants: Array.from(this.grants.values()).map((g) => ({
        id_prefix: g.token.slice(0, 8),
        scope: g.scope,
        session_key: g.session_key,
        tool: g.tool,
        summary: g.summary,
        expires_in_s: Math.max(0, Math.floor((g.expires_at - now) / 1000)),
      })),
      running_count: 0,
      audit: [...this.audit],
    };
  },
  mint(device_id: string, scope: DeviceGrantScope, session_key: string | null, tool: string, summary: string): MintGrantResult {
    if (device_id !== FALLBACK_DEVICE_ID) {
      return { ok: false, error: { code: ERR_WRONG_DEVICE, message: "request is for another device" } };
    }
    if (this.mode() === "off") {
      return { ok: false, error: { code: ERR_REFUSED, message: "execution on this computer is off" } };
    }
    const cleanSession = session_key && session_key.trim() ? session_key.trim() : null;
    if (scope === "session" && !cleanSession) {
      return { ok: false, error: { code: ERR_REFUSED, message: "session grant requires a chat session key" } };
    }
    const ttl = scope === "once" ? 300 : 3600;
    const token = `mockgrant_${++this.seq}_${Math.random().toString(16).slice(2, 10)}`;
    this.grants.set(token, {
      token,
      scope,
      session_key: cleanSession,
      tool,
      summary,
      expires_at: Date.now() + ttl * 1000,
    });
    return { ok: true, grant: token, scope, expires_in_s: ttl };
  },
  exec(params: { device_id: string; exec_id: string; grant: string; command: string; session_key?: string }): ExecResult {
    if (params.device_id !== FALLBACK_DEVICE_ID) {
      return { ok: false, error: { code: ERR_WRONG_DEVICE, message: "request is for another device" } };
    }
    if (this.mode() === "off") {
      return { ok: false, error: { code: ERR_REFUSED, message: "execution on this computer is off" } };
    }
    const g = this.grants.get(params.grant);
    if (!g || g.expires_at <= Date.now()) {
      this.grants.delete(params.grant);
      return { ok: false, error: { code: ERR_REFUSED, message: "missing or expired execution grant" } };
    }
    const suppliedSession = (params.session_key ?? "").trim();
    if (g.scope === "session") {
      if (!g.session_key || suppliedSession !== g.session_key) {
        return { ok: false, error: { code: ERR_REFUSED, message: "grant is scoped to a different chat session" } };
      }
    } else if (g.session_key && suppliedSession !== g.session_key) {
      return { ok: false, error: { code: ERR_REFUSED, message: "grant is scoped to a different chat session" } };
    }
    if (g.scope === "once") {
      this.grants.delete(params.grant);
    }
    const actualSummary = params.command.trim() || g.summary;
    this.audit.unshift({
      at_ms: Date.now(),
      exec_id: params.exec_id,
      tool: g.tool,
      summary: actualSummary,
      exit_code: 0,
      outcome: "ok",
    });
    if (this.audit.length > 50) this.audit.length = 50;
    return { ok: true, output: `mock-exec: ${params.command}`, exit_code: 0, truncated: false };
  },
  cancel(device_id: string): CancelResult {
    if (device_id !== FALLBACK_DEVICE_ID) {
      return { ok: false, error: { code: ERR_WRONG_DEVICE, message: "request is for another device" } };
    }
    return { ok: true, cancelled: false };
  },
  release(device_id: string, grant: string): ReleaseResult {
    if (device_id !== FALLBACK_DEVICE_ID) {
      return { ok: false, error: { code: ERR_WRONG_DEVICE, message: "request is for another device" } };
    }
    this.grants.delete(grant);
    return { ok: true, released: true };
  },
  revokeAll(): DeviceStateSnapshot {
    this.setMode("off");
    return this.snapshot();
  },
};

export async function getUserDeviceState(): Promise<DeviceStateSnapshot> {
  if (inTauri()) return invokeTauri<DeviceStateSnapshot>("user_device_state");
  return mockAuthority.snapshot();
}

async function rawSetMode(mode: DeviceMode): Promise<DeviceStateSnapshot> {
  if (inTauri()) return invokeTauri<DeviceStateSnapshot>("user_device_set_mode", { mode });
  mockAuthority.setMode(mode);
  return mockAuthority.snapshot();
}

async function rawMintGrant(
  device_id: string,
  scope: DeviceGrantScope,
  session_key: string | null,
  tool: string,
  summary: string,
): Promise<MintGrantResult> {
  if (inTauri()) {
    return invokeTauri<MintGrantResult>("user_device_mint_grant", {
      deviceId: device_id,
      scope,
      sessionKey: session_key,
      tool,
      summary,
    });
  }
  return mockAuthority.mint(device_id, scope, session_key, tool, summary);
}

async function rawExec(params: {
  device_id: string;
  exec_id: string;
  grant: string;
  command: string;
  login: boolean;
  timeout_s: number;
  stdin?: string;
  cwd?: string;
  session_key?: string;
}): Promise<ExecResult> {
  if (inTauri()) {
    return invokeTauri<ExecResult>("user_device_exec", { params });
  }
  return mockAuthority.exec(params);
}

async function rawCancel(device_id: string, exec_id: string): Promise<CancelResult> {
  if (inTauri()) {
    return invokeTauri<CancelResult>("user_device_cancel", { deviceId: device_id, execId: exec_id });
  }
  return mockAuthority.cancel(device_id);
}

async function rawRelease(device_id: string, grant: string): Promise<ReleaseResult> {
  if (inTauri()) {
    return invokeTauri<ReleaseResult>("user_device_release", { deviceId: device_id, grant });
  }
  return mockAuthority.release(device_id, grant);
}

async function rawRevokeAll(): Promise<DeviceStateSnapshot> {
  if (inTauri()) return invokeTauri<DeviceStateSnapshot>("user_device_revoke_all");
  return mockAuthority.revokeAll();
}

// ── Reactive state & bridge event coordinator ────────────────────────────────────────────────

type Listener = () => void;

const MAX_RECENTLY_EXPIRED = 200;

let currentState: DeviceStateSnapshot | null = null;
let pendingQueue: PendingDeviceAuthorize[] = [];
let activeRespondFn: DeviceRespondFn | null = null;
let hasDeclaredActive = false;
/** Monotonic epoch incremented on every mode mutation / revoke; prevents stale reads from overwriting newer revocations. */
let mutationEpoch = 0;
/** Serializes mode transitions and capability syncs so stale declarations never outrace a newer Revoke/Off. */
let declareChain: Promise<void> = Promise.resolve();
/** Bounded set of recently expired `${bot}:${request_id}` keys so a concurrently-arriving authorize never lingers. */
const recentlyExpired = new Map<string, number>();
const listeners = new Set<Listener>();

function notify(): void {
  for (const fn of listeners) fn();
}

function reqKey(bot: string, request_id: string): string {
  return `${bot}\0${request_id}`;
}

function markExpired(bot: string, request_id: string): void {
  recentlyExpired.set(reqKey(bot, request_id), Date.now());
  if (recentlyExpired.size > MAX_RECENTLY_EXPIRED) {
    const oldest = recentlyExpired.keys().next().value;
    if (oldest !== undefined) recentlyExpired.delete(oldest);
  }
}

export function subscribeUserDevice(fn: Listener): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

export async function refreshUserDeviceState(): Promise<DeviceStateSnapshot> {
  const startEpoch = mutationEpoch;
  const snap = await getUserDeviceState();
  if (startEpoch === mutationEpoch) {
    currentState = snap;
    notify();
    return snap;
  }
  // A mode mutation/revocation occurred while this read was in flight: keep authoritative newer state.
  return currentState ?? snap;
}

export function useUserDevice(): { state: DeviceStateSnapshot | null; refresh: () => Promise<DeviceStateSnapshot> } {
  const [snap, setSnap] = useState<DeviceStateSnapshot | null>(currentState);
  useEffect(() => {
    const unsub = subscribeUserDevice(() => setSnap(currentState));
    void refreshUserDeviceState();
    return unsub;
  }, []);
  return { state: snap, refresh: refreshUserDeviceState };
}

export function usePendingDeviceAuthorizes(): PendingDeviceAuthorize[] {
  const [items, setItems] = useState<PendingDeviceAuthorize[]>(pendingQueue);
  useEffect(() => subscribeUserDevice(() => setItems(pendingQueue)), []);
  return items;
}

function removePending(bot: string, request_id: string): boolean {
  const next = pendingQueue.filter((p) => !(p.bot === bot && p.request_id === request_id));
  if (next.length !== pendingQueue.length) {
    pendingQueue = next;
    notify();
    return true;
  }
  return false;
}

/** Clear any open consent cards belonging to a bot that just went offline. */
export function clearPendingDeviceAuthorizesForBot(bot: string): void {
  const next = pendingQueue.filter((p) => p.bot !== bot);
  if (next.length !== pendingQueue.length) {
    for (const dropped of pendingQueue) {
      if (dropped.bot === bot) markExpired(dropped.bot, dropped.request_id);
    }
    pendingQueue = next;
    notify();
  }
}

async function rejectAllPending(code: number, message: string): Promise<void> {
  const open = pendingQueue;
  if (open.length === 0) return;
  pendingQueue = [];
  for (const req of open) markExpired(req.bot, req.request_id);
  notify();
  const responder = activeRespondFn;
  if (!responder) return;
  await Promise.allSettled(
    open.map((req) =>
      responder({
        bot: req.bot,
        request_id: req.request_id,
        error: { code, message },
      }),
    ),
  );
}

function enqueueDeclare(work: () => Promise<void>): Promise<void> {
  const next = declareChain.then(work, work);
  declareChain = next.catch(() => {});
  return next;
}

/** Sync current mode declaration to connected gateways. Serialized with mode mutations and gated by
 *  `mutationEpoch` so a stale sync can never re-declare `ask`/`always` after Revoke/Off. */
export async function syncUserDeviceDeclaration(declareFn: DeviceDeclareFn, bot?: string): Promise<void> {
  const startEpoch = mutationEpoch;
  await enqueueDeclare(async () => {
    if (startEpoch !== mutationEpoch) return;
    const snap = await refreshUserDeviceState();
    if (startEpoch !== mutationEpoch) return;
    if (snap.mode === "off") {
      if (!hasDeclaredActive) return;
      hasDeclaredActive = false;
      await declareFn(snap.declaration, bot).catch(() => {});
      return;
    }
    hasDeclaredActive = true;
    await declareFn(snap.declaration, bot).catch(() => {});
  });
}

export async function setUserDeviceMode(mode: DeviceMode, declareFn: DeviceDeclareFn): Promise<DeviceStateSnapshot> {
  const myEpoch = ++mutationEpoch;
  let resultSnap!: DeviceStateSnapshot;
  await enqueueDeclare(async () => {
    const snap = await rawSetMode(mode);
    resultSnap = snap;
    if (myEpoch === mutationEpoch) {
      currentState = snap;
      notify();
    }
    if (mode === "off") {
      await rejectAllPending(ERR_REFUSED, "execution on this computer is off");
      if (myEpoch === mutationEpoch) hasDeclaredActive = false;
    } else if (myEpoch === mutationEpoch) {
      hasDeclaredActive = true;
    }
    if (myEpoch === mutationEpoch) {
      await declareFn(snap.declaration).catch(() => {});
    }
  });
  return resultSnap;
}

export async function revokeAllUserDevice(declareFn: DeviceDeclareFn): Promise<DeviceStateSnapshot> {
  const myEpoch = ++mutationEpoch;
  let resultSnap!: DeviceStateSnapshot;
  await enqueueDeclare(async () => {
    const snap = await rawRevokeAll();
    resultSnap = snap;
    currentState = snap;
    hasDeclaredActive = false;
    notify();
    await rejectAllPending(ERR_REFUSED, "execution on this computer was revoked");
    if (myEpoch === mutationEpoch) {
      await declareFn(snap.declaration).catch(() => {});
    }
  });
  return resultSnap;
}

export async function approveDeviceAuthorize(
  req: PendingDeviceAuthorize,
  scope: DeviceGrantScope,
  respondFn?: DeviceRespondFn,
): Promise<void> {
  const respond = respondFn ?? activeRespondFn;
  // Atomically claim the pending item; if it was already expired/settled, do not mint an orphaned grant.
  if (!removePending(req.bot, req.request_id)) return;
  const sessionKey = (req.session_key ?? req.session ?? "").trim() || null;
  const effectiveScope: DeviceGrantScope = scope === "session" && !sessionKey ? "once" : scope;
  const minted = await rawMintGrant(req.device_id, effectiveScope, sessionKey, req.tool, req.summary);
  await refreshUserDeviceState();
  if (!respond) return;
  if (minted.ok && minted.grant) {
    await respond({
      bot: req.bot,
      request_id: req.request_id,
      result: {
        grant: minted.grant,
        scope: minted.scope ?? effectiveScope,
        expires_in_s: minted.expires_in_s ?? (effectiveScope === "once" ? 300 : 3600),
      },
    }).catch(() => {});
  } else {
    await respond({
      bot: req.bot,
      request_id: req.request_id,
      error: minted.error ?? { code: ERR_REFUSED, message: "grant refused" },
    }).catch(() => {});
  }
}

export async function denyDeviceAuthorize(
  req: PendingDeviceAuthorize,
  respondFn?: DeviceRespondFn,
): Promise<void> {
  const respond = respondFn ?? activeRespondFn;
  if (!removePending(req.bot, req.request_id)) return;
  if (!respond) return;
  await respond({
    bot: req.bot,
    request_id: req.request_id,
    result: { denied: true, reason: "denied by user" },
  }).catch(() => {});
}

/** Handle incoming Hermes v1.0.0 `device.*` bridge events. */
export async function handleDeviceBridgeEvent(ev: BridgeEvent, respond: DeviceRespondFn): Promise<boolean> {
  activeRespondFn = respond;
  if (ev.event === "device.expired") {
    markExpired(ev.bot, ev.request_id);
    removePending(ev.bot, ev.request_id);
    return true;
  }
  if (ev.event === "device.authorize") {
    const startEpoch = mutationEpoch;
    const key = reqKey(ev.bot, ev.request_id);
    if (recentlyExpired.has(key)) return true;
    const snap = await refreshUserDeviceState();
    // Re-check expiration and latest mode after await so a concurrent revoke/expiry cannot enqueue a stale card.
    if (recentlyExpired.has(key)) return true;
    const effective = currentState ?? snap;
    if (ev.device_id !== effective.device_id) {
      await respond({
        bot: ev.bot,
        request_id: ev.request_id,
        error: { code: ERR_WRONG_DEVICE, message: "request is for another device" },
      }).catch(() => {});
      return true;
    }
    if (effective.mode === "off" || startEpoch !== mutationEpoch) {
      await respond({
        bot: ev.bot,
        request_id: ev.request_id,
        error: { code: ERR_REFUSED, message: "execution on this computer is off" },
      }).catch(() => {});
      return true;
    }
    if (effective.mode === "always") {
      const sessionKey = (ev.session_key ?? ev.session ?? "").trim() || null;
      // Only mint a session grant when bound to a real session_key; otherwise fall back to once.
      const scope: DeviceGrantScope = sessionKey ? "session" : "once";
      const minted = await rawMintGrant(ev.device_id, scope, sessionKey, ev.tool, ev.summary);
      await refreshUserDeviceState();
      if (minted.ok && minted.grant) {
        await respond({
          bot: ev.bot,
          request_id: ev.request_id,
          result: {
            grant: minted.grant,
            scope: minted.scope ?? scope,
            expires_in_s: minted.expires_in_s ?? (scope === "once" ? 300 : 3600),
          },
        }).catch(() => {});
      } else {
        await respond({
          bot: ev.bot,
          request_id: ev.request_id,
          error: minted.error ?? { code: ERR_REFUSED, message: "grant refused" },
        }).catch(() => {});
      }
      return true;
    }
    // mode === "ask": show consent card (deduplicate by bot + request_id)
    if (!pendingQueue.some((p) => p.bot === ev.bot && p.request_id === ev.request_id)) {
      pendingQueue = [
        ...pendingQueue,
        {
          bot: ev.bot,
          request_id: ev.request_id,
          device_id: ev.device_id,
          session: ev.session,
          session_key: ev.session_key,
          tool: ev.tool,
          summary: ev.summary,
          detail: ev.detail,
          tool_call_id: ev.tool_call_id,
          received_at: Date.now(),
        },
      ];
      notify();
    }
    return true;
  }

  if (ev.event === "device.exec") {
    const res = await rawExec({
      device_id: ev.device_id,
      exec_id: ev.exec_id,
      grant: ev.grant,
      command: ev.command,
      login: ev.login,
      timeout_s: ev.timeout_s,
      stdin: ev.stdin,
      cwd: ev.cwd,
      session_key: ev.session_key ?? ev.session,
    });
    await refreshUserDeviceState();
    if (res.ok) {
      await respond({
        bot: ev.bot,
        request_id: ev.request_id,
        result: {
          output: res.output ?? "",
          exit_code: res.exit_code ?? 0,
          truncated: res.truncated ?? false,
        },
      }).catch(() => {});
    } else {
      await respond({
        bot: ev.bot,
        request_id: ev.request_id,
        error: res.error ?? { code: ERR_REFUSED, message: "execution refused" },
      }).catch(() => {});
    }
    return true;
  }

  if (ev.event === "device.cancel") {
    const res = await rawCancel(ev.device_id, ev.exec_id);
    await refreshUserDeviceState();
    if (res.ok) {
      await respond({
        bot: ev.bot,
        request_id: ev.request_id,
        result: { cancelled: res.cancelled ?? false },
      }).catch(() => {});
    } else {
      await respond({
        bot: ev.bot,
        request_id: ev.request_id,
        error: res.error ?? { code: ERR_WRONG_DEVICE, message: "cancel refused" },
      }).catch(() => {});
    }
    return true;
  }

  if (ev.event === "device.release") {
    const res = await rawRelease(ev.device_id, ev.grant);
    await refreshUserDeviceState();
    if (res.ok) {
      await respond({
        bot: ev.bot,
        request_id: ev.request_id,
        result: { released: res.released ?? true },
      }).catch(() => {});
    } else {
      await respond({
        bot: ev.bot,
        request_id: ev.request_id,
        error: res.error ?? { code: ERR_WRONG_DEVICE, message: "release refused" },
      }).catch(() => {});
    }
    return true;
  }

  return false;
}

/** Test-only helper to reset in-memory queues between unit tests. */
export function _resetUserDeviceForTest(): void {
  currentState = null;
  pendingQueue = [];
  activeRespondFn = null;
  hasDeclaredActive = false;
  mutationEpoch = 0;
  declareChain = Promise.resolve();
  recentlyExpired.clear();
  mockAuthority.grants.clear();
  mockAuthority.audit = [];
  mockAuthority.setMode("off");
  notify();
}
