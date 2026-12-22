import { describe, expect, it } from "vitest";
import type { BridgeClient, BridgeStatus, OwnerScopeAttestation } from "../lib/bridge";
import type { BridgeEvent } from "../lib/protocol";
import {
  GREETING_DRAFT_KEY, clearGreetingSnapshot, freshThread, greetingOwnerScope, matchesTurn,
  observeReply, readGreetingSnapshot, saveGreetingDraft, saveGreetingReview, sendGreeting,
  type ReplyState,
} from "./firstReply";
import { firstReplyLabels } from "./firstReplyLabels";

const row = { thread: "new", title: "", cwd: "", started_at: 1, running: false, needs: false, message_count: 0 };
const empty = { ...row, session_id: "new", model: "", provider: "", reasoning: "", messages: [] };
const user = { id: "u", role: "user", text: "hello", ts: 1 } as const;
const reply = { id: "a", role: "assistant", text: "731", ts: 2 } as const;
const target = { bot: "one", session: "new" };
const start = { ...target, event: "turn.start" } as const;
const message = { ...target, event: "message", id: "a", text: "731" } as const;
const end = { ...target, event: "turn.end", outcome: "done" } as const;

describe("phone first reply", () => {
  it("never writes to a previous, busy, populated or substituted conversation", () => {
    expect(freshThread([], row, empty)).toBe(true);
    expect(freshThread([row], row, empty)).toBe(false);
    expect(freshThread([], row, { ...empty, running: true })).toBe(false);
    expect(freshThread([], row, { ...empty, messages: [reply] })).toBe(false);
    expect(freshThread([], row, { ...empty, session_id: "other" })).toBe(false);
  });

  it("only counts a new final message once, within the intended local turn", () => {
    const receive = observeReply("one", "new");
    for (const event of [message, start, { ...message, bot: "two" }, { ...message, session: "old" },
      { ...message, peer_host: "other" }]) expect(receive(event)).toBeNull();
    expect(receive(end)).toBe("");
    const live = observeReply("one", "new");
    expect(live(start)).toBeNull();
    expect(live(message)).toBeNull();
    expect(live(end)).toBe("731");
    expect(live(end)).toBeNull();
  });

  it("cannot turn a cancelled or ambiguous exchange into a late success", () => {
    for (const stop of [start, { ...end, quiet: true }, { ...end, outcome: "error" as const },
      { ...end, outcome: "interrupted" as const }]) {
      const receive = observeReply("one", "new");
      receive(start);
      receive(message);
      expect(receive(stop)).toBe("");
      expect(receive(message)).toBeNull();
      expect(receive(end)).toBeNull();
    }
  });

  it("checks the submitted prompt against the fresh transcript, not merely a matching number", () => {
    const matches = (messages: (typeof user | typeof reply)[]) =>
      matchesTurn({ ...empty, messages }, "new", "hello", "731");
    expect(matches([user, reply])).toBe(true);
    expect(matches([reply])).toBe(false);
    expect(matches([user, user, reply])).toBe(false);
    expect(matchesTurn({ ...empty, messages: [user, reply] }, "new", "edited", "731")).toBe(false);
    expect(matchesTurn({ ...empty, messages: [user, reply] }, "new", "hello", "732")).toBe(false);
  });

  it("accepts only a 64-hex upgrade-attested scope string and rejects raw hello objects, hosts, or paths", () => {
    expect(greetingOwnerScope(null)).toBeNull();
    expect(greetingOwnerScope({ bridge: "real", version: "1.0.0", hermes: { home: "/home/alice" } })).toBeNull();
    expect(greetingOwnerScope({ owner_scope: "a".repeat(64) })).toBeNull();
    expect(greetingOwnerScope("short")).toBeNull();
    expect(greetingOwnerScope("has spaces in owner scope")).toBeNull();
    expect(greetingOwnerScope("owner-verified-alpha-1234567890")).toBeNull();
    expect(greetingOwnerScope("alice@example.com")).toBeNull();
    const opaque = "a".repeat(64);
    expect(greetingOwnerScope(opaque)).toBe(opaque);
  });

  it("restores drafts and review markers only for the exact verified owner and fails closed on mismatch, absence, or secrets", () => {
    const backing = new Map<string, string>();
    const storage = {
      getItem: (k: string) => backing.get(k) ?? null,
      setItem: (k: string, v: string) => { backing.set(k, v); },
      removeItem: (k: string) => { backing.delete(k); },
    };
    const ownerA = "a".repeat(64);
    const ownerB = "b".repeat(64);

    expect(saveGreetingDraft(storage, null, "default", "unsent")).toBe(false);
    expect(backing.size).toBe(0);

    expect(saveGreetingDraft(storage, ownerA, "omh-tui", "hello owner A")).toBe(true);
    expect(readGreetingSnapshot(storage, ownerA)).toEqual({ kind: "draft", bot: "omh-tui", text: "hello owner A" });

    // Different verified owner must never inherit the draft and must purge it immediately.
    expect(readGreetingSnapshot(storage, ownerB)).toBeNull();
    expect(backing.has(GREETING_DRAFT_KEY)).toBe(false);

    // Unverified connection (owner === null) must also purge any persisted record.
    expect(saveGreetingDraft(storage, ownerA, "omh-tui", "hello again")).toBe(true);
    expect(readGreetingSnapshot(storage, null)).toBeNull();
    expect(backing.has(GREETING_DRAFT_KEY)).toBe(false);

    // Secrets are never written to sessionStorage and clear any prior safe draft.
    expect(saveGreetingDraft(storage, ownerA, "omh-tui", "safe draft")).toBe(true);
    expect(saveGreetingDraft(storage, ownerA, "omh-tui", ["token", "synthetic123456"].join("="))).toBe(false);
    expect(backing.has(GREETING_DRAFT_KEY)).toBe(false);

    // Review marker wipes any prior draft text and restores read-only review only for the same owner.
    expect(saveGreetingDraft(storage, ownerA, "omh-tui", "before send")).toBe(true);
    expect(saveGreetingReview(storage, ownerA)).toBe(true);
    expect(backing.get(GREETING_DRAFT_KEY)).not.toContain("before send");
    expect(readGreetingSnapshot(storage, ownerA)).toEqual({ kind: "review" });
    expect(readGreetingSnapshot(storage, ownerB)).toBeNull();
    expect(backing.has(GREETING_DRAFT_KEY)).toBe(false);

    // Corrupt payload fails closed and clears storage.
    backing.set(GREETING_DRAFT_KEY, "{not-json");
    expect(readGreetingSnapshot(storage, ownerA)).toBeNull();
    expect(backing.has(GREETING_DRAFT_KEY)).toBe(false);

    clearGreetingSnapshot(storage);
    expect(backing.size).toBe(0);
  });

  function fakeSendClient(opts: {
    initialScope: OwnerScopeAttestation;
    emitScope?: OwnerScopeAttestation;
    onRequest: (op: string, params: unknown) => Promise<unknown>;
  }) {
    let scopeState = opts.initialScope;
    const statusHandlers = new Set<(s: BridgeStatus) => void>();
    const scopeHandlers = new Set<(a: OwnerScopeAttestation) => void>();
    const anyHandlers = new Set<(ev: BridgeEvent) => void>();
    const ops: string[] = [];
    let closed = false;
    const client = {
      connect: async () => {
        for (const h of statusHandlers) h("open");
        if (opts.emitScope) {
          queueMicrotask(() => {
            if (closed) return;
            scopeState = opts.emitScope!;
            for (const h of scopeHandlers) h(scopeState);
          });
        }
      },
      close: () => {
        closed = true;
        for (const h of statusHandlers) h("closed");
      },
      onStatus: (h: (s: BridgeStatus) => void) => { statusHandlers.add(h); return () => statusHandlers.delete(h); },
      onAny: (h: (ev: BridgeEvent) => void) => { anyHandlers.add(h); return () => anyHandlers.delete(h); },
      ownerScope: () => scopeState,
      onOwnerScope: (h: (a: OwnerScopeAttestation) => void) => { scopeHandlers.add(h); return () => scopeHandlers.delete(h); },
      request: (op: string, params?: unknown) => {
        ops.push(op);
        return opts.onRequest(op, params);
      },
    } as unknown as BridgeClient;
    return { client, ops, isClosed: () => closed };
  }

  it("blocks sendGreeting before any RPC when the send socket attests a different or unverified owner", async () => {
    const ownerA = "a".repeat(64);
    const ownerB = "b".repeat(64);
    for (const replacement of [ownerB, null]) {
      const { client, ops, isClosed } = fakeSendClient({
        initialScope: { settled: false, scope: null },
        emitScope: { settled: true, scope: replacement },
        onRequest: async () => { throw new Error("must not send RPC"); },
      });
      const states: ReplyState[] = [];
      await new Promise<void>(resolve => {
        sendGreeting(client, "default", "첫 인사", "안녕", next => {
          states.push(next);
          if (next.kind !== "sending") resolve();
        }, { expectedOwner: ownerA });
      });
      expect(ops).toEqual([]);
      expect(isClosed()).toBe(true);
      expect(states.at(-1)).toEqual({ kind: "unavailable", ownerMismatch: true });
    }
  });

  it("marks confirmed pre-send account/limited refusals editable only after owner verification, never after chat.send", async () => {
    const ownerA = "a".repeat(64);
    for (const limited of [false, true]) {
      const { client, ops } = fakeSendClient({
        initialScope: { settled: false, scope: null },
        emitScope: { settled: true, scope: ownerA },
        onRequest: async (op) => {
          if (op === "bots.list") return { bots: [{ name: "default", display_name: "Default", status: "online" }] };
          if (op === "bots.ready") return { ok: false, limited };
          throw new Error(`unexpected ${op}`);
        },
      });
      const states: ReplyState[] = [];
      await new Promise<void>(resolve => {
        sendGreeting(client, "default", "첫 인사", "안녕", next => {
          states.push(next);
          if (next.kind !== "sending") resolve();
        }, { expectedOwner: ownerA });
      });
      expect(ops).toEqual(["bots.list", "bots.ready"]);
      expect(states.at(-1)).toEqual({ kind: limited ? "limited" : "account", editable: true });
    }

    // Once chat.send is dispatched, failure becomes unknown and is never editable.
    const { client: sentClient } = fakeSendClient({
      initialScope: { settled: true, scope: ownerA },
      onRequest: async (op) => {
        if (op === "bots.list") return { bots: [{ name: "default", display_name: "Default", status: "online" }] };
        if (op === "bots.ready") return { ok: true };
        if (op === "thread.list") return { threads: [] };
        if (op === "thread.create") return row;
        if (op === "thread.open") return empty;
        if (op === "chat.send") throw { code: "disconnected", message: "lost" };
        throw new Error(`unexpected ${op}`);
      },
    });
    const sentStates: ReplyState[] = [];
    await new Promise<void>(resolve => {
      sendGreeting(sentClient, "default", "첫 인사", "안녕", next => {
        sentStates.push(next);
        if (next.kind !== "sending") resolve();
      }, { expectedOwner: ownerA });
    });
    expect(sentStates.at(-1)).toEqual({ kind: "unknown" });
    expect("editable" in sentStates.at(-1)!).toBe(false);
  });

  it("provides localized edit affordance labels across all supported languages", () => {
    for (const code of ["ko", "en", "ja", "zh"] as const) {
      expect(firstReplyLabels[code].edit.trim().length).toBeGreaterThan(0);
    }
  });
});
