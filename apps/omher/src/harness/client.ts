// The bridge reads for the harness lane: `runs.node_session`, `runs.node_session_sub` (live conversation-delta
// streaming), and `agents.catalog` (vendor-verified read-only health check). Keeps one small client connection so the
// session and settings views never interfere with the main store client.
import { BridgeClient } from "../lib/bridge";
import type { AgentsCatalogResult, EventOf } from "../lib/protocol";
import type { NodeSessionResult } from "./session";

export type NodeSessionTarget =
  /** A node of a plan (dag run or delegate fan-out). */
  | { run: string; node: string }
  /** A child an earlier read named (`hermes:<id>`, `claude:<dir>/<id>`, `claude-sub:…`, `codex:<thread>`, …). */
  | { ref: string }
  /** A subagent row of the bot's own chat: its goal (or its `[dag:run/node]` mark) and when it started (epoch s). */
  | { goal: string; since?: number };

let client: BridgeClient | null = null;
let subSeq = 0;

function sharedClient(): BridgeClient {
  if (!client) client = new BridgeClient();
  return client;
}

type Request = (op: string, params: Record<string, unknown>) => Promise<unknown>;

export async function nodeSession(bot: string, target: NodeSessionTarget): Promise<NodeSessionResult> {
  const c = sharedClient();
  await c.connect();
  const request = c.request.bind(c) as unknown as Request;
  // no bot: a TERMINALS row's own CLI conversation (a `ref` alone), which has no Hermes bot behind it
  return (await request("runs.node_session", bot ? { bot, ...target } : target)) as NodeSessionResult;
}

type SessionDelta = EventOf<"runs.conversation_delta">;
type Subscription = { id: string; last: number; buffered: SessionDelta[] | null };

/** A full snapshot owns its following deltas. A new connection or a missing patch
 * starts a new stream. Closing the pane cancels even a read still in flight. */
export function subscribeNodeSession(
  bot: string,
  target: NodeSessionTarget,
  onDelta: (ev: SessionDelta) => void,
  opts: {
    includeThinking?: boolean;
    onSnapshot: (res: NodeSessionResult) => void;
    onFallback: () => void;
  },
): () => void {
  const c = sharedClient();
  const op = "runs.node_session_sub";
  const immediate = { immediate: true, timeoutMs: 15_000 } as const;
  let active: Subscription | null = null;
  let closed = false;
  let retry: ReturnType<typeof setTimeout> | null = null;
  let failures = 0;
  let checkedEmpty = false;
  let recheck: ReturnType<typeof setTimeout> | null = null;

  function abandon() {
    const old = active;
    if (recheck !== null) clearTimeout(recheck);
    recheck = null;
    active = null;
    if (retry !== null) clearTimeout(retry);
    retry = null;
    if (old && c.status === "open") {
      void c.request(op, { sub_id: old.id, action: "unsubscribe" }, immediate).catch(() => {});
    }
  }

  function stop() {
    if (closed) return;
    closed = true;
    off();
    offStatus();
    abandon();
  }

  function fallback() {
    if (closed) return;
    stop();
    opts.onFallback();
  }

  function restart() {
    abandon();
    if (closed || c.status !== "open") return;
    if (++failures > 3) return fallback();
    retry = setTimeout(() => {
      retry = null;
      start();
    }, 250 * 2 ** (failures - 1));
  }

  function receive(ev: SessionDelta) {
    const sub = active;
    if (!sub || ev.sub_id !== sub.id || ev.seq <= sub.last) return;
    if ("ref" in target && ev.ref !== target.ref) return restart();
    if (sub.buffered) {
      if (sub.buffered.length >= 16) return restart();
      sub.buffered.push(ev);
      return;
    }
    if (ev.seq !== sub.last + 1) return restart();
    sub.last = ev.seq;
    failures = 0;
    onDelta(ev);
  }

  function start() {
    if (closed || active || retry !== null || c.status !== "open") return;
    const sub: Subscription = { id: `ns-${++subSeq}-${Date.now().toString(36)}`, last: 0, buffered: [] };
    active = sub;
    void c.request(op, {
      sub_id: sub.id,
      action: "subscribe",
      ...(bot ? { bot } : {}),
      ...target,
      ...(opts.includeThinking ? { include_thinking: true } : {}),
    }, immediate).then(
      result => {
        if (active !== sub) return;
        if (!result.subscribed || result.sub_id !== sub.id) return fallback();
        const snapshot = result as unknown as NodeSessionResult;
        if ("ref" in target && snapshot.session?.ref && snapshot.session.ref !== target.ref) return restart();
        opts.onSnapshot({ session: snapshot.session ?? null, why: snapshot.why, executor: snapshot.executor });
        const pending = sub.buffered ?? [];
        sub.buffered = null;
        for (const event of pending) receive(event);
        // A newly started CLI may create the file just after the read. Check once if the stream stays silent.
        if (!snapshot.session && !snapshot.why && !checkedEmpty && active === sub && !sub.last) {
          recheck = setTimeout(() => {
            recheck = null;
            if (active !== sub || sub.last) return;
            checkedEmpty = true;
            abandon();
            start();
          }, 3000);
        }
      },
      error => {
        if (active !== sub) return;
        if (["disconnected", "timeout", "busy"].includes(error?.code)) restart();
        else fallback();
      },
    );
  }

  const off = c.on("runs.conversation_delta", receive);
  const offStatus = c.onStatus(status => {
    if (status === "open") queueMicrotask(start);
    else abandon();
  });
  void c.connect().then(start, fallback);
  return stop;
}

/** Fetches the read-only vendor-verified agent catalog & PATH/version health check from the bridge. */
export async function fetchAgentsCatalog(refresh = false): Promise<AgentsCatalogResult> {
  const c = sharedClient();
  await c.connect();
  return c.request("agents.catalog", { refresh });
}

/** Tests: drop the kept connection. */
export function closeNodeSessionClient(): void {
  client?.close();
  client = null;
}
