import type { BridgeClient } from "../lib/bridge";
import type { Bot, BridgeEvent } from "../lib/protocol";
import { maskSecrets } from "../lib/secrets";
import type { ThreadOps, ThreadOpenResult, ThreadRow } from "../threads/types";

export const GREETING_DRAFT_KEY = "omher.firstReply.draft.v1";
const MAX_GREETING_DRAFT = 20_000;
const OWNER_SCOPE = /^[a-f0-9]{64}$/;

export type GreetingStorage = Pick<Storage, "getItem" | "setItem" | "removeItem">;
export type GreetingSaved =
  | { kind: "draft"; bot: string; text: string }
  | { kind: "review" };

/** Only the server-produced domain-separated 64-hex opaque noncredential scope delivered via
 *  the one-time upgrade metadata frame on the current opted-in local phone socket may bind a
 *  greeting draft across socket replacements or reloads. Rejects raw `hello.owner_scope` objects,
 *  linked/unverified proof, raw identifiers, or short/non-opaque strings. */
export function greetingOwnerScope(scope: unknown): string | null {
  return typeof scope === "string" && OWNER_SCOPE.test(scope) ? scope : null;
}

export function clearGreetingSnapshot(storage: GreetingStorage | null | undefined): void {
  if (!storage) return;
  try { storage.removeItem(GREETING_DRAFT_KEY); } catch { /* ignore storage errors */ }
}

export function saveGreetingDraft(
  storage: GreetingStorage | null | undefined,
  owner: string | null,
  bot: string,
  text: string,
): boolean {
  if (!storage) return false;
  if (!owner || !OWNER_SCOPE.test(owner) || !bot || text.length > MAX_GREETING_DRAFT || maskSecrets(text) !== text) {
    clearGreetingSnapshot(storage);
    return false;
  }
  try {
    storage.setItem(GREETING_DRAFT_KEY, JSON.stringify({ v: 1, kind: "draft", owner, bot, text }));
    return true;
  } catch {
    return false;
  }
}

export function saveGreetingReview(
  storage: GreetingStorage | null | undefined,
  owner: string | null,
): boolean {
  if (!storage) return false;
  if (!owner || !OWNER_SCOPE.test(owner)) {
    clearGreetingSnapshot(storage);
    return false;
  }
  try {
    storage.setItem(GREETING_DRAFT_KEY, JSON.stringify({ v: 1, kind: "review", owner }));
    return true;
  } catch {
    return false;
  }
}

export function readGreetingSnapshot(
  storage: GreetingStorage | null | undefined,
  owner: string | null,
): GreetingSaved | null {
  if (!storage) return null;
  let raw: string | null = null;
  try { raw = storage.getItem(GREETING_DRAFT_KEY); } catch { return null; }
  if (raw === null) return null;
  if (!owner || !OWNER_SCOPE.test(owner)) {
    clearGreetingSnapshot(storage);
    return null;
  }
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") {
      clearGreetingSnapshot(storage);
      return null;
    }
    const rec = parsed as Record<string, unknown>;
    if (rec.v !== 1 || rec.owner !== owner) {
      clearGreetingSnapshot(storage);
      return null;
    }
    if (rec.kind === "review") return { kind: "review" };
    if (
      rec.kind === "draft"
      && typeof rec.bot === "string" && rec.bot.length > 0
      && typeof rec.text === "string" && rec.text.length <= MAX_GREETING_DRAFT
      && maskSecrets(rec.text) === rec.text
    ) {
      return { kind: "draft", bot: rec.bot, text: rec.text };
    }
  } catch { /* fall through to fail-closed cleanup */ }
  clearGreetingSnapshot(storage);
  return null;
}

// Only the chosen local bot matters, not unrelated changes to the roster.
export function greetingTarget<T extends Pick<Bot, "name" | "host">>(bots: readonly T[], name: string) {
  return bots.find(b => b.name === name && !b.host);
}

export function freshThread(previous: readonly ThreadRow[], row: ThreadRow, opened: ThreadOpenResult) {
  return !!row.thread && !previous.some(old => old.thread === row.thread)
    && !row.split && !row.running && !row.needs && row.message_count === 0
    && opened.thread === row.thread && opened.session_id === row.thread
    && !opened.running && !opened.messages.length && !opened.lost?.length;
}

// An event can arrive before the assistant's transcript row is saved. The
// submitted user row must already be there, with no competing prompt or reply.
export function matchesTurn(opened: ThreadOpenResult, session: string, text: string, answer: string) {
  const [prompt, ...rest] = opened.messages;
  return opened.thread === session && opened.session_id === session && !opened.lost?.length
    && prompt?.role === "user" && !prompt.queued && prompt.text.trim() === text
    && rest.every(m => m.role === "assistant")
    && (!rest.length || rest.at(-1)?.text.trim() === answer);
}

// Bound to one live connection, armed only immediately before chat.send. Events may
// precede the request receipt. A second turn makes the answer ambiguous.
export function observeReply(bot: string, session: string) {
  let started = false;
  let answer = "";
  let finished = false;
  return (event: BridgeEvent): string | null => {
    if (finished || event.bot !== bot || event.session !== session || event.peer_host !== undefined) return null;
    switch (event.event) {
      case "turn.start":
        if (!started) {
          started = true;
          return null;
        }
        break;
      case "message":
        if (!event.watch && started && event.id && event.text.trim()) answer = event.text.trim();
        return null;
      case "turn.end":
        finished = true;
        return started && event.outcome === "done" && !event.error && !event.quiet ? answer : "";
      default:
        return null;
    }
    finished = true;
    return "";
  };
}

export type ReplyState =
  | { kind: "sending" | "checking" | "unknown" }
  | { kind: "account" | "limited" | "unavailable"; editable?: boolean; ownerMismatch?: boolean }
  | { kind: "received"; text: string };

export interface SendGreetingOptions {
  /** Verified 64-hex owner scope bound to the draft. When present, the send socket itself
   *  must attest the exact same scope before any RPC is sent; otherwise fail closed. */
  expectedOwner?: string | null;
}

const now = { immediate: true, timeoutMs: 15_000 } as const;

/** One press, one disposable client. Never resume on a different connection, put
 * the greeting in an outbox, switch the main view, or touch a user's chat draft. */
export function sendGreeting(
  client: BridgeClient, bot: string, title: string, text: string, update: (state: ReplyState) => void,
  options?: SendGreetingOptions,
): () => boolean {
  const expectedOwner = greetingOwnerScope(options?.expectedOwner ?? null);
  let closed = false;
  let sent = false;
  let accepted = false;
  let connected = false;
  let ownerVerified = expectedOwner === null;
  let session = "";
  let answer: string | null = null;
  let observe: ReturnType<typeof observeReply> | undefined;
  let unsubScope: (() => void) | null = null;
  const timer = setTimeout(fail, 90_000);
  const status = client.onStatus(s => {
    if (s === "open") connected = true;
    else if (connected || s === "closed") fail();
  });
  const events = client.onAny(event => {
    if (!observe || answer !== null) return;
    answer = observe(event);
    settle();
  });
  function close() {
    if (closed) return;
    closed = true;
    clearTimeout(timer);
    unsubScope?.();
    unsubScope = null;
    status();
    events();
    client.close();
  }
  function finish(state: ReplyState) {
    if (closed) return;
    close();
    update(state);
  }
  function fail() {
    if (sent) return finish({ kind: "unknown" });
    if (!ownerVerified) return finish({ kind: "unavailable", ownerMismatch: true });
    finish({ kind: "unavailable", editable: true });
  }
  function settle() {
    if (!accepted || answer === null) return;
    if (!answer) return fail();
    const reply = answer;
    void thread("thread.open", { bot, thread: session }, now).then(current => {
      if (!matchesTurn(current, session, text, reply)) return fail();
      finish({ kind: "received", text: reply });
    }).catch(fail);
  }

  function awaitOwnerScope(): Promise<string | null> {
    const current = client.ownerScope();
    if (current.settled) return Promise.resolve(current.scope);
    return new Promise<string | null>(resolve => {
      let done = false;
      const settleScope = (scope: string | null) => {
        if (done) return;
        done = true;
        clearTimeout(scopeTimer);
        unsubScope?.();
        unsubScope = null;
        resolve(scope);
      };
      const scopeTimer = setTimeout(() => settleScope(null), now.timeoutMs);
      unsubScope = client.onOwnerScope(next => {
        if (next.settled) settleScope(next.scope);
      });
    });
  }

  // Thread operations live outside the general protocol map (as in store.threadReq).
  const thread = client.request.bind(client) as unknown as <K extends keyof ThreadOps>(
    op: K, params: ThreadOps[K]["params"], options: typeof now,
  ) => Promise<ThreadOps[K]["result"]>;
  async function send() {
    await client.connect();
    if (closed) return;
    if (expectedOwner !== null) {
      const actualOwner = greetingOwnerScope(await awaitOwnerScope());
      if (closed) return;
      if (actualOwner !== expectedOwner) return finish({ kind: "unavailable", ownerMismatch: true });
      ownerVerified = true;
    }
    const roster = await client.request("bots.list", {}, now);
    if (closed || greetingTarget(roster.bots, bot)?.status !== "online") return fail();
    const ready = await client.request("bots.ready", { bot }, now);
    if (closed || ready.unknown) return fail();
    if (!ready.ok) return finish({ kind: ready.limited ? "limited" : "account", editable: true });
    const prior = await thread("thread.list", { bot }, now);
    if (closed || prior.partial || prior.watch_only) return fail();
    const row = await thread("thread.create", { bot, title, key: crypto.randomUUID() }, now);
    if (closed || !row.thread || prior.threads.some(old => old.thread === row.thread)) return fail();
    const empty = await thread("thread.open", { bot, thread: row.thread }, now);
    if (closed || !freshThread(prior.threads, row, empty)) return fail();
    session = row.thread;
    observe = observeReply(bot, session);
    sent = true;
    const receipt = await client.request("chat.send", { bot, session: row.thread, text }, now);
    if (closed || !receipt.input_id || receipt.paused) return fail();
    accepted = true;
    update({ kind: "checking" });
    settle();
  }
  update({ kind: "sending" });
  void send().catch(fail);
  // Only this client can distinguish cancellation during setup from a lost receipt.
  return () => {
    close();
    return sent && !accepted;
  };
}
