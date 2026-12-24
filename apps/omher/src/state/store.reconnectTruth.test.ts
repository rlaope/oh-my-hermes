// After the bridge drops and comes back (sleep/wake, a bridge restart), or after omher itself starts again while
// Hermes ran on, every chat and thread shows what Hermes is doing, and what waits on the person can be answered.
// - an approval still waiting in Hermes is answerable again (the bridge's replay of it was dropped as a duplicate)
// - a thread that finished during the outage reads done, not "Connection to Hermes lost"
// - a thread's held message waits for the thread's re-read (it went out before thread.list and failed)
// - a thread Hermes runs or that waits on the person, never opened in this run, is read without a click
import { expect, it, vi } from "vitest";
import { createStore, selectAsks, type BridgeLike } from "./store";
import type { BridgeEvent, Msg, WorkLog } from "../lib/protocol";
import { foldApprovalReceipts, orderTimeline } from "../chat/parts/liveFace";
import { awaitingFirstToken } from "../chat/parts/Typing";
import { liveWorkStatus } from "./workStatus";
import { t } from "../i18n";
import type { BridgeStatus } from "../lib/bridge";

type Thread = { running: boolean; needs: boolean };
type Opts = {
  thread?: Thread;
  /** how many listed threads (th1, th2, ...) */ threads?: number;
  /** thread.open takes this long */ openMs?: number;
  /** the bot's name: an SSH bot's is `<peer>:<name>` */ bot?: string;
  /** thread.open is refused this many times first (the 48-open cap, a gateway timeout) */ openFails?: number;
};
type Held = {
  running: boolean;
  messages: Msg[];
  /** Inject events after the bridge has taken the history snapshot but before it hands it back. */
  beforeReply?: () => void;
  active_work?: WorkLog;
  active_label?: string;
  unavailable?: boolean;
  ask?: string;
  clarify?: boolean;
  lost?: { id: string; text: string }[];
};

function fixture(o: Opts = {}) {
  let status!: (s: BridgeStatus) => void;
  let event!: (e: BridgeEvent) => void;
  const calls: { op: string; params: any }[] = [];
  // what Hermes holds now: per chat ("kami" or a thread id), whether its turn runs, its rows and a waiting ask
  const B = o.bot ?? "kami";
  let openFails = o.openFails ?? 0;
  const hermes: Record<string, Held> = { [B]: { running: false, messages: [] } };
  const ids = Array.from({ length: o.threads ?? 1 }, (_, n) => `th${n + 1}`);
  for (const t of ids) hermes[t] = { running: false, messages: [] };
  const opens = { now: 0, most: 0 }; // thread.open in flight now, and the most at once
  let listed = false; // a bridge started again knows no thread until thread.list listed it
  const row = (thread: string) => ({ thread, title: "Build", cwd: "/w", started_at: 1, running: false, needs: false, message_count: 1, ...o.thread });
  const replay = (bot: string, session?: string) => {
    const h = hermes[session ?? bot];
    const id = h.ask;
    const where = { bot, ...(session ? { session } : {}), request_id: id };
    // the bridge writes the reply frame first and replays after it: the event is a later frame
    if (id)
      setTimeout(() =>
        event(
          (h.clarify
            ? { event: "clarify.request", ...where, question: "Which environment?", choices: ["staging", "production"] }
            : { event: "approval.request", ...where, title: "Delete", command: "rm -rf build", choices: ["once", "deny"] }) as BridgeEvent,
        ),
      );
  };
  const bridge: BridgeLike = {
    connect: async () => {},
    onAny: (h) => {
      event = h;
      return () => {};
    },
    onStatus: (h) => {
      status = h;
      return () => {};
    },
    request: (async (op: string, params: any) => {
      calls.push({ op, params });
      if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
      if (op === "bots.list")
        return { bots: [{ name: B, display_name: "Kami", is_default: true, model: "m", provider: "p", description: "", status: "online", running: false }] };
      if (op === "chat.open") {
        if (hermes[B].unavailable) throw { code: "gateway_error", message: "history unavailable" };
        replay(B);
        const h = hermes[B];
        h.beforeReply?.();
        return { session_id: "s-kami", messages: h.messages, running: h.running, active_work: h.active_work, active_label: h.active_label, lost: h.lost ?? [], model: "m", provider: "p", reasoning: "high" };
      }
      if (op === "thread.list") {
        await new Promise((r) => setTimeout(r, 20)); // Hermes' session.list takes a moment
        listed = true;
        return { threads: ids.map(row) };
      }
      if (op === "thread.open") {
        if (!listed) throw { code: "not_found", message: "no such thread" };
        if (openFails > 0) {
          openFails -= 1;
          throw { code: "busy", message: "Too many threads are open (48)" };
        }
        const t = params.thread as string;
        opens.now += 1;
        opens.most = Math.max(opens.most, opens.now);
        await new Promise((r) => setTimeout(r, o.openMs ?? 0));
        opens.now -= 1;
        replay(B, t);
        const h = hermes[t];
        h.beforeReply?.();
        return { thread: t, session_id: t, title: "Build", cwd: "/w", messages: h.messages, running: h.running, active_work: h.active_work, active_label: h.active_label, lost: h.lost ?? [], model: "m", provider: "p", reasoning: "" };
      }
      if (op === "chat.send") {
        if (params.session && !listed) throw { code: "not_found", message: "no such folder chat" };
        return {};
      }
      if (op === "elsewhere.list") return { sessions: [] };
      if (op === "routines.list") return { routines: [] };
      if (op === "automations.list") return { automations: [] };
      if (op === "models.options") return { providers: [], current: { model: "m", provider: "p", reasoning: "high" }, reasoning_levels: [] };
      return {};
    }) as BridgeLike["request"],
  };
  const store = createStore(bridge);
  return {
    store,
    calls,
    hermes,
    opens,
    status: (s: BridgeStatus) => status(s),
    event: (e: BridgeEvent) => event(e),
    /** The bridge process started again: it has not listed the bot's threads yet. */
    restartBridge: () => {
      listed = false;
    },
  };
}
const settle = (ms = 80) => new Promise((r) => setTimeout(r, ms));
/** Waits for what the test is about to read, however slow the machine: a reconnect re-reads over several timers. */
const until = (seen: () => boolean) => vi.waitFor(() => expect(seen()).toBe(true), { timeout: 4000, interval: 10 });
const TH = "fold:kami:th1";

const active: WorkLog = {
  steps: [{ id: "seen", name: "read_file", detail: "notes.md" }],
  approvals: [{ choice: "once", command: "", receipt_key: "prior" }],
};
const reply: Msg = {
  id: "9", role: "assistant", text: "All done", ts: 90,
  work_log: {
    steps: [...active.steps, { id: "missed", name: "terminal", detail: "printf ready", ok: true }],
    approvals: [{ choice: "once", command: "printf ready", receipt_key: "prior" }],
  },
};

const user: Msg = { id: "1", role: "user", text: "Check output", ts: 20 };
for (const thread of [false, true]) for (const before of [true, false]) for (const message of [false, true]) {
  it(`${thread ? "thread" : "main"} completion ${before ? "before" : "after"} open, message=${message}, reconciles only the saved final id`, async () => {
    const f = fixture(thread ? { thread: { running: true, needs: false } } : {});
    const name = thread ? "th1" : "kami";
    const where = { bot: "kami", ...(thread ? { session: name } : {}) };
    const finish = () => {
      f.hermes[name] = { running: false, messages: [user, reply, { ...reply, id: "other", text: "Another reply" }] };
      if (message) f.event({ ...where, event: "message", id: reply.id, text: reply.text });
      f.event({ ...where, event: "turn.end", outcome: "done", answer_id: reply.id });
    };
    f.hermes[name] = { running: true, messages: [user], beforeReply: before ? finish : undefined };
    await f.store.actions.init();
    if (thread) await f.store.actions.openThread("kami", name);
    if (!before) finish();
    await settle(20);
    const chat = f.store.getState().chats[thread ? TH : name];
    expect(chat.turn).toBeNull();
    expect(chat.messages.map((m) => m.id)).toEqual(["1", "9"]);
    const view = foldApprovalReceipts(orderTimeline(chat.items));
    expect(view.items.filter((i) => i.kind === "activity")).toMatchObject([{ turn: { steps: [{ id: "seen" }, { id: "missed" }] } }]);
    expect([...view.receipts.values()].flat()).toMatchObject([{ resolved: "once", command: "printf ready" }]);
    expect(selectAsks(f.store.getState())).toEqual([]);
    const reads = f.calls.filter((c) => c.op === (thread ? "thread.open" : "chat.open"));
    expect(reads).toHaveLength(2);
    expect(reads.at(-1)?.params).toEqual(thread ? { bot: "kami", thread: name } : { bot: "kami", existing_only: true });
    expect(f.calls.filter((c) => c.op === "approval.respond" || c.op === "chat.send")).toHaveLength(0);
  });
}

it("a reset during the cold reconciliation invalidates the old answer and its work", async () => {
  const f = fixture();
  f.hermes.kami = { running: true, messages: [user], beforeReply: () => {
    f.hermes.kami = { running: false, messages: [user, reply], beforeReply: () => {
      f.event({ bot: "kami", event: "chat.reset", target_session_id: "next" });
    } };
    f.event({ bot: "kami", event: "turn.end", outcome: "done", answer_id: reply.id });
  } };
  await f.store.actions.init();
  expect(f.calls.filter((c) => c.op === "chat.open")).toHaveLength(2);
  expect(f.store.getState().chats.kami.messages).toEqual([]);
});

it("an interrupted cold turn does not ask for a final record or restart the turn", async () => {
  const f = fixture();
  f.hermes.kami = { running: true, messages: [user], beforeReply: () => {
    f.event({ bot: "kami", event: "turn.end", outcome: "interrupted" });
  } };
  await f.store.actions.init();
  expect(f.calls.filter((c) => c.op === "chat.open")).toHaveLength(1);
  expect(f.store.getState().chats.kami.turn).toBeNull();
});

it("a resumed thread keeps confirmed work and reads just its own final log without disturbing a newer turn", async () => {
  const f = fixture({ thread: { running: true, needs: false }, openMs: 10, threads: 2 });
  f.hermes.th1 = { running: true, messages: [], active_work: active, active_label: "Checking output" };
  await f.store.actions.init();
  await f.store.actions.openThread("kami", "th1");
  const chat = () => f.store.getState().chats[TH];
  const view = () => foldApprovalReceipts(orderTimeline(chat().items));
  expect(awaitingFirstToken(chat())).toBe(false);
  expect(liveWorkStatus(chat().turn!)).toBe("Checking output");
  expect(chat().turn?.steps).toMatchObject([{ id: "seen", untimed: true }]);
  expect(view().items.map((i) => i.kind)).toEqual(["receipt", "activity"]);
  expect(selectAsks(f.store.getState())).toEqual([]);
  const before = f.calls.length;
  f.event({ event: "tool.end", bot: "kami", session: "th1", name: "terminal", tool_id: "missed", ms: 12, ok: true });
  expect(liveWorkStatus(chat().turn!)).toBe(t("live.continuing"));
  expect(chat().turn?.steps).toHaveLength(1);
  f.hermes.th1 = { running: false, messages: [reply] };
  f.event({ event: "turn.end", bot: "kami", session: "th1", outcome: "done", answer_id: "9" });
  f.event({ event: "turn.start", bot: "kami", session: "th1" });
  f.event({ event: "status", bot: "kami", session: "th1", text: "New work" });
  await settle();
  expect(f.calls.slice(before).filter((c) => ["chat.open", "thread.open", "thread.list"].includes(c.op)))
    .toEqual([{ op: "thread.open", params: { bot: "kami", thread: "th1" } }]);
  expect(chat().turn?.status).toBe("New work");
  expect(chat().turn?.resumed).toBeUndefined();
  expect(chat().lastTurn?.answerId).toBe("9");
  expect(view().items.map((i) => i.kind)).toEqual(["assistant", "activity", "activity"]);
  expect(view().items[1]).toMatchObject({ turn: { steps: [{ id: "seen" }, { id: "missed" }] } });
  expect([...view().receipts.values()].flat()).toMatchObject([{ command: "printf ready", resolved: "once" }]);
  expect(selectAsks(f.store.getState())).toEqual([]);
  f.event({ event: "turn.end", bot: "kami", session: "th1", outcome: "done" });
  expect(f.calls.slice(before).filter((c) => c.op === "thread.open")).toHaveLength(1);
});

it("a resume without active work waits for real prompts and reconciles a streamed answer once", async () => {
  const f = fixture();
  f.hermes.kami = { running: true, messages: [], ask: "pending" };
  await f.store.actions.init();
  await settle();
  const chat = () => f.store.getState().chats.kami;
  expect(selectAsks(f.store.getState())).toHaveLength(1);
  expect(liveWorkStatus(chat().turn!)).toBe(t("live.waitApproval"));
  f.event({ bot: "kami", event: "prompt.expired", request_id: "pending", reason: "timeout" });
  expect(selectAsks(f.store.getState())).toEqual([]);
  expect(liveWorkStatus(chat().turn!)).toBe(t("live.continuing"));
  f.hermes.kami = { running: false, messages: [reply] };
  f.event({ bot: "kami", event: "delta", text: reply.text });
  f.event({ bot: "kami", event: "turn.end", outcome: "done" });
  await settle();
  expect(chat().messages).toEqual([{ role: "assistant", id: "9", text: reply.text, ts: 90 }]);
  expect(chat().lastTurn?.answerId).toBe("9");
  expect(f.calls.filter((c) => c.op === "chat.open")).toHaveLength(2);
  expect(f.calls.filter((c) => c.op === "approval.respond")).toHaveLength(0);
});

it("a failed final history refresh is silent and preserves the answer and known steps", async () => {
  const f = fixture();
  f.hermes.kami = { running: true, messages: [], active_work: active };
  await f.store.actions.init();
  f.hermes.kami.unavailable = true;
  f.event({ bot: "kami", event: "message", id: "9", text: reply.text });
  f.event({ bot: "kami", event: "turn.end", outcome: "done", answer_id: "9" });
  await settle();
  const chat = f.store.getState().chats.kami;
  expect(chat.turn).toBeNull();
  expect(chat.openError).toBeFalsy();
  expect(chat.messages.map((m) => m.id)).toEqual(["9"]);
  expect(chat.lastTurn?.steps).toHaveLength(1);
  expect(chat.lastDone).toBeUndefined();
  expect(f.calls.filter((c) => c.op === "chat.open")).toHaveLength(2);
});

async function started(o: Opts = {}) {
  const f = fixture(o);
  await f.store.actions.init();
  f.status("open");
  await settle();
  return f;
}

it("an approval still waiting in Hermes after a reconnect is answerable again, once", async () => {
  const f = await started();
  f.event({ event: "turn.start", bot: "kami" } as BridgeEvent);
  f.event({ event: "approval.request", bot: "kami", request_id: "ap1", title: "Delete", command: "rm -rf build", choices: ["once", "deny"] } as BridgeEvent);
  expect(selectAsks(f.store.getState()).map((a) => a.item.request_id)).toEqual(["ap1"]);
  f.status("connecting"); // the bridge went away: the turn ends here, the card reads not answered
  expect(selectAsks(f.store.getState())).toEqual([]);
  f.hermes.kami = { running: true, messages: [{ id: "u1", role: "user", text: "clean up", ts: 1 }], ask: "ap1" };
  await settle(5); // the outage lasts a moment
  f.status("open"); // resync: chat.open says the turn runs and replays the same ask
  await settle();
  const asks = selectAsks(f.store.getState());
  expect(asks.map((a) => [a.bot, a.item.request_id])).toEqual([["kami", "ap1"]]);
  expect(f.store.getState().chats.kami.items.filter((i) => i.kind === "approval")).toHaveLength(1);
});

it("an answered card stays answered when the ask is replayed", async () => {
  const f = await started();
  f.event({ event: "turn.start", bot: "kami" } as BridgeEvent);
  f.event({ event: "approval.request", bot: "kami", request_id: "ap1", title: "Delete", command: "rm -rf build", choices: ["once", "deny"] } as BridgeEvent);
  f.store.dispatch({ type: "approval.resolved", bot: "kami", request_id: "ap1", choice: "deny" });
  f.status("connecting");
  f.hermes.kami = { running: true, messages: [], ask: "ap1" };
  await settle(5);
  f.status("open");
  await settle();
  expect(selectAsks(f.store.getState())).toEqual([]);
});

async function openThread(f: Awaited<ReturnType<typeof started>>) {
  await f.store.actions.openThread("kami", "th1");
  expect(f.store.getState().chats[TH].loaded).toBe(true);
  await f.store.actions.threadSend("kami", "th1", "build it"); // the person's row that starts the turn
  f.event({ event: "turn.start", bot: "kami", session: "th1" } as BridgeEvent);
  expect(f.store.getState().chats[TH].turn).not.toBeNull();
}

it("a thread that finished while the bridge was away reads done, not connection lost", async () => {
  const f = await started();
  await openThread(f);
  f.status("connecting");
  expect(f.store.getState().chats[TH].lastTurn?.outcome).toBe("interrupted");
  f.hermes.th1 = {
    running: false,
    messages: [
      { id: "u1", role: "user", text: "build it", ts: 1 },
      { id: "a1", role: "assistant", text: "built", ts: 2 },
    ],
  };
  f.status("open");
  await until(() => f.store.getState().chats[TH].lastTurn?.outcome !== "interrupted");
  const chat = f.store.getState().chats[TH];
  expect(chat.turn).toBeNull();
  expect(chat.lastTurn?.outcome).toBe("done");
  expect(chat.lastTurn?.error).toBeUndefined();
  const act = chat.items.find((i) => i.kind === "activity");
  expect(act?.kind === "activity" && act.turn.outcome).toBe("done");
});

it("a thread cut off with no answer since still reads lost", async () => {
  const f = await started();
  await openThread(f);
  f.status("connecting");
  f.hermes.th1 = { running: false, messages: [{ id: "u1", role: "user", text: "build it", ts: 1 }] };
  f.status("open");
  await settle();
  expect(f.store.getState().chats[TH].lastTurn?.outcome).toBe("interrupted");
});

it("a message held in a running thread waits for the thread's re-read after a reconnect", async () => {
  const f = await started();
  await openThread(f);
  await f.store.actions.threadSend("kami", "th1", "and the tests");
  expect(f.store.getState().chats[TH].queue).toHaveLength(1);
  f.restartBridge();
  f.status("connecting");
  expect(f.store.getState().chats[TH].stale).toBe(true);
  f.status("open");
  await until(() => !f.store.getState().chats[TH].queue?.length);
  await settle();
  const after = f.calls.slice(f.calls.map((c) => c.op).lastIndexOf("bots.list"));
  const send = after.findIndex((c) => c.op === "chat.send" && c.params.session === "th1");
  expect(send).toBeGreaterThan(after.findIndex((c) => c.op === "thread.open"));
  const chat = f.store.getState().chats[TH];
  expect(chat.queue ?? []).toEqual([]);
  expect(chat.items.some((i) => i.kind === "user" && i.text === "and the tests" && !!i.error)).toBe(false);
});

it("after omher starts again, a thread waiting on the person is read without a click and reaches Needs you", async () => {
  const f = fixture({ thread: { running: true, needs: true } });
  f.hermes.th1 = { running: true, messages: [{ id: "u1", role: "user", text: "clean up", ts: 1 }], ask: "ap9" };
  await f.store.actions.init();
  await settle();
  const chat = f.store.getState().chats[TH];
  expect(chat?.loaded).toBe(true);
  expect(chat.turn).not.toBeNull();
  expect(selectAsks(f.store.getState()).map((a) => [a.bot, a.item.request_id])).toEqual([[TH, "ap9"]]);
  expect(f.calls.filter((c) => c.op === "thread.open")).toHaveLength(1);
});

it("an idle thread is not read until it is opened", async () => {
  const f = await started();
  expect(f.calls.filter((c) => c.op === "thread.open")).toEqual([]);
  expect(f.store.getState().chats[TH]).toBeUndefined();
});

it("a thread whose transcript ends with an older answer (this turn's message not saved yet) still reads lost", async () => {
  const f = await started();
  await openThread(f);
  f.status("connecting");
  f.hermes.th1 = {
    running: false,
    messages: [
      { id: "u0", role: "user", text: "earlier question", ts: 1 },
      { id: "a0", role: "assistant", text: "earlier answer", ts: 2 },
    ],
  };
  await settle(5);
  f.status("open");
  await settle();
  expect(f.store.getState().chats[TH].lastTurn?.outcome).toBe("interrupted");
});

it("a thread whose turn Hermes recovered as lost still reads lost, though an answer is the last row", async () => {
  const f = await started();
  await openThread(f);
  f.status("connecting");
  f.hermes.th1 = {
    running: false,
    messages: [
      { id: "u1", role: "user", text: "build it", ts: 1 },
      { id: "a1", role: "assistant", text: "built", ts: Date.now() / 1000 },
    ],
    lost: [{ id: "l1", text: "build it" }],
  };
  await settle(5);
  f.status("open");
  await settle();
  expect(f.store.getState().chats[TH].lastTurn?.outcome).toBe("interrupted");
});

it("the main chat's turn that finished while the bridge was away reads done", async () => {
  const f = await started();
  f.event({ event: "turn.start", bot: "kami" } as BridgeEvent);
  f.status("connecting");
  expect(f.store.getState().chats.kami.lastTurn?.outcome).toBe("interrupted");
  await settle(5);
  f.hermes.kami = {
    running: false,
    messages: [
      { id: "u1", role: "user", text: "clean up", ts: Date.now() / 1000 - 1 },
      { id: "a1", role: "assistant", text: "cleaned", ts: Date.now() / 1000 },
    ],
  };
  f.status("open");
  await settle();
  const chat = f.store.getState().chats.kami;
  expect(chat.lastTurn?.outcome).toBe("done");
  expect(chat.lastTurn?.error).toBeUndefined();
});

it("a question still waiting after a reconnect comes back once, with its context row once", async () => {
  const f = await started();
  f.event({ event: "turn.start", bot: "kami" } as BridgeEvent);
  f.event({ event: "delta", bot: "kami", text: "Two places can take this." } as BridgeEvent);
  f.event({ event: "tool.start", bot: "kami", tool_id: "c1", name: "clarify", detail: "" } as BridgeEvent);
  f.event({ event: "clarify.request", bot: "kami", request_id: "cl1", question: "Which environment?", choices: ["staging", "production"] } as BridgeEvent);
  f.status("connecting");
  expect(selectAsks(f.store.getState())).toEqual([]);
  f.hermes.kami = { running: true, messages: [], ask: "cl1", clarify: true };
  await settle(5);
  f.status("open");
  await settle();
  expect(selectAsks(f.store.getState()).map((a) => [a.bot, a.item.request_id])).toEqual([["kami", "cl1"]]);
  const items = f.store.getState().chats.kami.items;
  expect(items.filter((i) => i.kind === "clarify")).toHaveLength(1);
  // the context row comes back with the card, once, right above it
  const notes = items.filter((i) => i.id === "clarify-note-cl1");
  expect(notes.map((i) => i.kind === "assistant" && i.text)).toEqual(["Two places can take this."]);
  expect(items.findIndex((i) => i.kind === "clarify")).toBe(items.indexOf(notes[0]) + 1);
  expect(new Set(items.map((i) => i.id)).size).toBe(items.length);
});

it("an unanswered card of a turn Hermes itself ended is not reopened by a later replay", async () => {
  const f = await started();
  f.event({ event: "turn.start", bot: "kami" } as BridgeEvent);
  f.event({ event: "approval.request", bot: "kami", request_id: "ap1", title: "Delete", command: "rm -rf build", choices: ["once", "deny"] } as BridgeEvent);
  await settle(5);
  f.event({ event: "turn.end", bot: "kami", outcome: "interrupted" } as BridgeEvent);
  await settle(5);
  f.event({ event: "turn.start", bot: "kami" } as BridgeEvent);
  f.event({ event: "approval.request", bot: "kami", request_id: "ap1", title: "Delete", command: "rm -rf build", choices: ["once", "deny"] } as BridgeEvent);
  expect(selectAsks(f.store.getState())).toEqual([]);
});

it("a click on a thread while its automatic open runs waits for it: one thread.open", async () => {
  const f = fixture({ thread: { running: true, needs: false }, openMs: 60 });
  f.hermes.th1 = { running: true, messages: [] };
  await f.store.actions.init();
  await settle(40); // thread.list answered; the automatic open is in flight
  expect(f.calls.filter((c) => c.op === "thread.open")).toHaveLength(1);
  await f.store.actions.openThread("kami", "th1");
  await settle();
  expect(f.calls.filter((c) => c.op === "thread.open")).toHaveLength(1);
  expect(f.store.getState().chats[TH].loaded).toBe(true);
});

it("busy threads are opened at most three at a time", async () => {
  const f = fixture({ thread: { running: true, needs: false }, threads: 7, openMs: 20 });
  await f.store.actions.init();
  await settle(300);
  expect(f.calls.filter((c) => c.op === "thread.open")).toHaveLength(7);
  expect(f.opens.most).toBe(3);
});

// An SSH bot is `<peer>:<name>` (bridge _peer_bots), so its thread's key is `fold:<peer>:<name>:<thread>`
const SSH = "p1:kami";
const SSH_TH = `fold:${SSH}:th1`;

it("an SSH bot's thread chat is read again after a reconnect, its held message after that read", async () => {
  const f = await started({ bot: SSH });
  await f.store.actions.openThread(SSH, "th1");
  await f.store.actions.threadSend(SSH, "th1", "build it");
  f.event({ event: "turn.start", bot: SSH, session: "th1" } as BridgeEvent);
  await f.store.actions.threadSend(SSH, "th1", "and the tests");
  expect(f.store.getState().chats[SSH_TH].queue).toHaveLength(1);
  f.restartBridge();
  f.status("connecting");
  expect(f.store.getState().chats[SSH_TH].stale).toBe(true);
  f.status("open");
  await until(() => !f.store.getState().chats[SSH_TH].queue?.length);
  await settle();
  const after = f.calls.slice(f.calls.map((c) => c.op).lastIndexOf("bots.list"));
  const open = after.findIndex((c) => c.op === "thread.open" && c.params.bot === SSH && c.params.thread === "th1");
  expect(open).toBeGreaterThan(-1);
  expect(after.findIndex((c) => c.op === "chat.send" && c.params.session === "th1")).toBeGreaterThan(open);
  expect(f.store.getState().chats[SSH_TH].queue ?? []).toEqual([]);
});

it("an SSH bot's held thread message goes out when that thread's turn ends", async () => {
  const f = await started({ bot: SSH });
  await f.store.actions.openThread(SSH, "th1");
  await f.store.actions.threadSend(SSH, "th1", "build it");
  f.event({ event: "turn.start", bot: SSH, session: "th1" } as BridgeEvent);
  await f.store.actions.threadSend(SSH, "th1", "and the tests");
  expect(f.store.getState().chats[SSH_TH].queue).toHaveLength(1);
  f.event({ event: "turn.end", bot: SSH, session: "th1", outcome: "done" } as BridgeEvent);
  await settle();
  expect(f.calls.filter((c) => c.op === "chat.send").map((c) => [c.params.bot, c.params.session, c.params.text])).toEqual([
    [SSH, "th1", "build it"],
    [SSH, "th1", "and the tests"],
  ]);
});

it("a thread whose automatic open failed opens again on a click", async () => {
  const f = fixture({ thread: { running: true, needs: false }, openFails: 1 });
  f.hermes.th1 = { running: true, messages: [{ id: "u1", role: "user", text: "build it", ts: 1 }] };
  await f.store.actions.init();
  await settle();
  expect(f.store.getState().chats[TH].openError).toBeTruthy();
  await f.store.actions.openThread("kami", "th1");
  expect(f.calls.filter((c) => c.op === "thread.open")).toHaveLength(2);
  const chat = f.store.getState().chats[TH];
  expect(chat.openError).toBeNull();
  expect(chat.turn).not.toBeNull();
});

it("two re-reads of a bot's threads at once open each read thread once", async () => {
  const f = await started({ openMs: 60 });
  await f.store.actions.openThread("kami", "th1");
  const before = f.calls.filter((c) => c.op === "thread.open").length;
  f.event({ event: "bot.restarted", bot: "kami", ok: true } as BridgeEvent);
  f.event({ event: "bot.restarted", bot: "kami", ok: true } as BridgeEvent);
  await settle(200);
  expect(f.calls.filter((c) => c.op === "thread.list").length).toBeGreaterThanOrEqual(3);
  expect(f.calls.filter((c) => c.op === "thread.open").length - before).toBe(1);
});
