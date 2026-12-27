// A restored checkpoint takes messages out of the history: the chat on screen shows what is left.
import { describe, expect, it } from "vitest";
import type { Bot, BridgeEvent } from "../lib/protocol";
import { createStore, type BridgeLike } from "./store";

const tick = () => new Promise((r) => setTimeout(r, 0));
/** A read and a restore in one millisecond look like a read that started after the restore. */
const later = () => new Promise((r) => setTimeout(r, 3));
const kami: Bot = { name: "kami", display_name: "Kami", is_default: true, model: "m", provider: "p", description: "", status: "online", running: false };
type Row = { id: string; role: string; text: string; ts: number; [more: string]: unknown };
const TURNS: Row[] = [
  { id: "1", role: "user", text: "first ask", ts: 100 },
  { id: "2", role: "assistant", text: "first answer", ts: 110 },
  { id: "3", role: "user", text: "second ask", ts: 200 },
  { id: "4", role: "assistant", text: "second answer", ts: 210 },
];

/** kami's main chat and its thread `t-1`, both holding two turns until a checkpoint is restored. */
async function started() {
  const left: Record<string, Row[]> = { main: TURNS, "t-1": TURNS };
  const reads: string[] = [];
  let refused = 0; // that message is refused once
  let stays = 2; // the rows a restore leaves
  let emit!: (ev: BridgeEvent) => void;
  let restoring: Promise<void> | null = null; // a restore is answered only after this
  let hold: Promise<void> | null = null; // the next read of a chat has its answer, which arrives only after this
  const opened = (of: string) => ({ messages: left[of], running: false, lost: [], model: "m", provider: "p", reasoning: "" });
  const bridge: BridgeLike = {
    connect: async () => {},
    onStatus: (h) => (h("open"), () => {}),
    onAny: (h) => ((emit = h), () => {}),
    request: (async (op: string, params: Record<string, unknown> = {}) => {
      if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/tmp/demo" } };
      if (op === "bots.list") return { bots: [kami] };
      if (op === "chat.open" || op === "thread.open") {
        const of = op === "chat.open" ? "main" : "t-1";
        reads.push(of);
        const res = { session_id: "s-kami", thread: "t-1", ...opened(of) };
        const wait = hold;
        hold = null;
        await wait;
        return res;
      }
      if (op === "chat.send") {
        if (params.text === "never got there" && !refused++) throw { code: "gateway", message: "refused" };
        return {};
      }
      if (op === "thread.list") return { threads: [{ thread: "t-1", title: "t-1", cwd: "", started_at: 1, running: false, needs: false, message_count: 4, last: 1 }] };
      if (op === "rollback.restore") {
        await restoring;
        if (params.hash === "none") return { success: true, restored_to: "none", reason: "", restored_files: ["a.txt"], history_removed: 0, error: "" };
        const of = (params.session as string) ?? "main";
        left[of] = [...left[of].filter((m) => !m.queued).slice(0, stays), ...left[of].filter((m) => m.queued)]; // the queue is not part of the history
        return { success: true, restored_to: params.hash, reason: "", restored_files: [], history_removed: 2, error: "" };
      }
      if (op === "elsewhere.list") return { sessions: [] };
      if (op === "routines.list") return { routines: [] };
      if (op === "automations.list") return { automations: [] };
      if (op === "models.options") return { providers: [], current: { model: "m", provider: "p", reasoning: "" }, reasoning_levels: [] };
      return {};
    }) as unknown as BridgeLike["request"],
  };
  const store = createStore(bridge);
  await store.actions.init();
  await tick();
  const texts = (key: string) =>
    (store.getState().chats[key]?.items ?? []).flatMap((i) => (i.kind === "user" || i.kind === "assistant" ? [i.text] : []));
  return {
    a: store.actions,
    store,
    /** How many rows the next restore leaves. */
    left: (n: number) => void (stays = n),
    ui: () => store.getState().ui,
    chat: (key: string) => store.getState().chats[key],
    reads,
    texts,
    emit: (ev: object) => emit(ev as BridgeEvent),
    /** Puts a "moved to a thread" card under the answer `message`. */
    card: (key: string, message: string, id: string) =>
      store.dispatch({ type: "thread.note", bot: key, message, item: { kind: "threadLink", id, ts: Date.now() / 1000, bot: "kami", thread: "t-9", title: id } }),
    /** Holds the answer of the next read until the returned function is called. */
    holdRead: () => {
      let go!: () => void;
      hold = new Promise<void>((r) => (go = r));
      return go;
    },
    /** Holds the answer of a restore until the returned function is called. */
    holdRestore: () => {
      let go!: () => void;
      restoring = new Promise<void>((r) => (go = r));
      return go;
    },
    /** The history as it is on the server now. */
    history: (of: string, rows: Row[]) => void (left[of] = rows),
  };
}

describe("a restored checkpoint", () => {
  it("in the main chat: the removed messages go", async () => {
    const t = await started();
    expect(t.texts("kami")).toHaveLength(4);
    await t.a.rollbackRestore("kami", "abc");
    await tick();
    expect(t.reads.filter((r) => r === "main")).toHaveLength(2);
    expect(t.texts("kami")).toEqual(["first ask", "first answer"]);
  });

  it("in an open thread: the removed messages go", async () => {
    const t = await started();
    await t.a.openThread("kami", "t-1");
    expect(t.texts("fold:kami:t-1")).toHaveLength(4);
    await t.a.rollbackRestore("kami", "abc", { session: "t-1" });
    await tick();
    expect(t.reads.filter((r) => r === "t-1")).toHaveLength(2);
    expect(t.texts("fold:kami:t-1")).toEqual(["first ask", "first answer"]);
  });

  it("a turn sent and answered in this run goes too, with its steps; the one before it stays whole", async () => {
    for (const [key, session] of [["kami", undefined], ["fold:kami:t-1", "t-1"]] as const) {
      const t = await started();
      if (session) await t.a.openThread("kami", session);
      t.history(session ?? "main", TURNS.slice(0, 2));
      const say = session ? (x: string) => t.a.threadSend("kami", session, x) : (x: string) => t.a.send(x);
      const on = session ? { bot: "kami", session } : { bot: "kami" };
      await say("third ask");
      t.emit({ event: "turn.start", ...on });
      t.emit({ event: "tool.start", ...on, tool_id: "c-1", name: "terminal", detail: "ls" });
      t.emit({ event: "message", ...on, id: "6", text: "third answer" });
      t.emit({ event: "turn.end", ...on, outcome: "done" });
      expect(t.texts(key)).toContain("third answer");
      expect(t.chat(key).items.some((i) => i.kind === "activity")).toBe(true);
      await tick();
      await t.a.rollbackRestore("kami", "abc", session ? { session } : undefined);
      await tick();
      expect(t.texts(key)).toEqual(["first ask", "first answer"]);
      expect(t.chat(key).items.some((i) => i.kind === "activity")).toBe(false);
      expect(t.chat(key).lastTurn).toBeNull();
    }
  });

  it("a card under the answer that stays is kept, one under the removed answer goes", async () => {
    for (const [key, session] of [["kami", undefined], ["fold:kami:t-1", "t-1"]] as const) {
      const t = await started();
      if (session) await t.a.openThread("kami", session);
      t.card(key, "2", "kept");
      t.card(key, "4", "gone");
      expect(t.chat(key).items.map((i) => i.id)).toEqual(["1", "2", "kept", "3", "4", "gone"]);
      await t.a.rollbackRestore("kami", "abc", session ? { session } : undefined);
      await tick();
      expect(t.chat(key).items.map((i) => i.id)).toEqual(["1", "2", "kept"]);
    }
  });

  it("a server whose clock is ahead: the removed question and its answer both go, a message sent since stays", async () => {
    const t = await started();
    const ahead = Date.now() / 1000 + 30;
    t.history("main", [...TURNS.slice(0, 2), { ...TURNS[2], ts: ahead - 31 }, { ...TURNS[3], ts: ahead }]);
    t.emit({ event: "bot.restarted", bot: "kami", ok: true }); // the chat is read again
    await tick();
    expect(t.texts("kami")).toHaveLength(4);
    const go = t.holdRead();
    await t.a.rollbackRestore("kami", "abc");
    void t.a.send("try it another way");
    await tick();
    go();
    await tick();
    expect(t.texts("kami")).toEqual(["first ask", "first answer", "try it another way"]);
  });

  it("a read that was already out and turns a sent message into its saved row: that turn still goes", async () => {
    const t = await started();
    t.history("main", TURNS.slice(0, 2));
    await t.a.send("third ask");
    t.emit({ event: "turn.start", bot: "kami" });
    t.emit({ event: "message", bot: "kami", id: "6", text: "third answer" });
    t.emit({ event: "turn.end", bot: "kami", outcome: "done" });
    await tick();
    const at = Date.now() / 1000;
    t.history("main", [...TURNS.slice(0, 2), { id: "5", role: "user", text: "third ask", ts: at }, { id: "6b", role: "assistant", text: "third answer", ts: at }]);
    const go = t.holdRead();
    t.emit({ event: "bot.restarted", bot: "kami", ok: true });
    await later();
    await t.a.rollbackRestore("kami", "abc");
    go();
    await tick();
    await tick();
    expect(t.texts("kami")).toEqual(["first ask", "first answer"]);
  });

  it("a question saved with a later time than its turn's start: the steps above it go too", async () => {
    const t = await started();
    t.history("main", TURNS.slice(0, 2));
    await t.a.send("third ask");
    t.emit({ event: "turn.start", bot: "kami" });
    t.emit({ event: "tool.start", bot: "kami", tool_id: "c-1", name: "terminal", detail: "ls" });
    t.emit({ event: "message", bot: "kami", id: "6", text: "third answer" });
    t.emit({ event: "turn.end", bot: "kami", outcome: "done" });
    const at = Date.now() / 1000 + 0.2;
    t.history("main", [...TURNS.slice(0, 2), { id: "5", role: "user", text: "third ask", ts: at }, { id: "6", role: "assistant", text: "third answer", ts: at + 1 }]);
    t.emit({ event: "bot.restarted", bot: "kami", ok: true });
    await later();
    expect(t.chat("kami").items.map((i) => (i.kind === "activity" ? "steps" : i.id))).toEqual(["1", "2", "steps", "5", "6"]);
    await t.a.rollbackRestore("kami", "abc");
    await tick();
    expect(t.chat("kami").items.map((i) => i.id)).toEqual(["1", "2"]);
    expect(t.chat("kami").lastTurn).toBeNull();
  });

  it("a message sent before an older read lands stays, though a server clock ahead puts it above the removed turn", async () => {
    const t = await started();
    const ahead = Date.now() / 1000 + 30;
    t.history("main", [...TURNS.slice(0, 2), { ...TURNS[2], ts: ahead }, { ...TURNS[3], ts: ahead + 1 }]);
    const old = t.holdRead();
    t.emit({ event: "bot.restarted", bot: "kami", ok: true });
    await later();
    await t.a.rollbackRestore("kami", "abc");
    void t.a.send("try it another way");
    await tick();
    const next = t.holdRead(); // the read after the restore
    old();
    await tick();
    expect(t.texts("kami")).toEqual(["first ask", "first answer", "try it another way", "second ask", "second answer"]);
    next();
    await tick();
    expect(t.texts("kami")).toEqual(["first ask", "first answer", "try it another way"]);
  });

  it("a read that was already out brings the old history: the chat is read once more", async () => {
    for (const [key, session] of [["kami", undefined], ["fold:kami:t-1", "t-1"]] as const) {
      const t = await started();
      if (session) await t.a.openThread("kami", session);
      const go = t.holdRead();
      t.emit({ event: "bot.restarted", bot: "kami", ok: true }); // reads every loaded chat of the bot again
      await later();
      await t.a.rollbackRestore("kami", "abc", session ? { session } : undefined);
      go();
      await tick();
      await tick();
      expect(t.texts(key)).toEqual(["first ask", "first answer"]);
    }
  });

  it("with the person in Settings by then: the thread is read, and Settings stays", async () => {
    const t = await started();
    await t.a.openThread("kami", "t-1");
    const done = t.a.rollbackRestore("kami", "abc", { session: "t-1" });
    t.a.openSettings();
    await done;
    await tick();
    expect(t.ui().view).toBe("settings");
    expect(t.texts("fold:kami:t-1")).toEqual(["first ask", "first answer"]);
  });

  it("what is sent before the new history arrives stays", async () => {
    const t = await started();
    const go = t.holdRead();
    await t.a.rollbackRestore("kami", "abc");
    await new Promise((r) => setTimeout(r, 5));
    void t.a.send("try it another way");
    await tick();
    go();
    await tick();
    expect(t.texts("kami")).toEqual(["first ask", "first answer", "try it another way"]);
  });

  it("a message Hermes never took stays, to be sent again", async () => {
    const t = await started();
    await t.a.send("never got there");
    await t.a.rollbackRestore("kami", "abc");
    await tick();
    expect(t.texts("kami")).toEqual(["first ask", "first answer", "never got there"]);
  });

  it("a message that waits in Hermes' queue stays, and the undone turn above it goes", async () => {
    const t = await started();
    const waits = { id: "q-a1", role: "user", text: "and then this", ts: Date.now() / 1000, queued: true };
    t.history("main", [...TURNS, waits]);
    t.emit({ event: "bot.restarted", bot: "kami", ok: true });
    await later();
    expect(t.texts("kami")).toHaveLength(5);
    await t.a.rollbackRestore("kami", "abc");
    await tick();
    expect(t.texts("kami")).toEqual(["first ask", "first answer", "and then this"]);
  });

  it("a message typed while the restore still runs stays, with the turn it started", async () => {
    const t = await started();
    const go = t.holdRestore();
    const done = t.a.rollbackRestore("kami", "abc");
    await t.a.send("try it another way");
    t.emit({ event: "turn.start", bot: "kami" });
    go();
    await done;
    await tick();
    expect(t.texts("kami")).toEqual(["first ask", "first answer", "try it another way"]);
    expect(t.chat("kami").items.at(-1)?.kind).toBe("activity");
  });

  it("an ask that still waits stays; one that was answered goes with its turn", async () => {
    const t = await started();
    t.emit({ event: "approval.request", bot: "kami", request_id: "r-1", title: "Run", command: "ls", choices: ["once", "deny"] });
    t.emit({ event: "approval.request", bot: "kami", request_id: "r-2", title: "Run", command: "pwd", choices: ["once", "deny"] });
    await t.a.respondApproval("r-1", "once");
    expect(t.chat("kami").items.filter((i) => i.kind === "approval")).toHaveLength(2);
    await t.a.rollbackRestore("kami", "abc");
    await tick();
    expect(t.chat("kami").items.flatMap((i) => (i.kind === "approval" ? [i.request_id] : []))).toEqual(["r-2"]);
    expect(t.texts("kami")).toEqual(["first ask", "first answer"]);
  });

  it("what omher or a routine said stays; what the undone turn left goes", async () => {
    const t = await started();
    const at = Date.now() / 1000;
    t.emit({ event: "routine.ran", bot: "kami", routine_id: "j-1", name: "Digest", status: "failed", ts: at });
    t.emit({ event: "brief.ready", bot: "kami" });
    t.store.dispatch({ type: "system.note", bot: "kami", text: "Switched to Claude #2", now: Date.now() });
    t.emit({ event: "routine.added", bot: "kami", routine_id: "j-2", name: "Morning", schedule: "daily", next_run_at: null, deliver: "local", origin: null, ts: at });
    t.emit({ event: "process.done", bot: "kami", id: "procdone-9", count: 1 });
    expect(t.chat("kami").items.map((i) => i.kind)).toEqual(expect.arrayContaining(["routine", "briefNotice", "system", "routineAdded", "processDone"]));
    await t.a.rollbackRestore("kami", "abc");
    await tick();
    expect(t.chat("kami").items.map((i) => i.kind)).toEqual(["user", "assistant", "routine", "briefNotice", "system"]);
  });

  it("a thread the bot opened, its first turn undone: the task card goes with the answer", async () => {
    const t = await started();
    t.history("t-1", [{ id: "1", role: "user", text: "", ts: 100, kind: "split_task", split_task: { task: "look into it" } }, TURNS[1]]);
    await t.a.openThread("kami", "t-1");
    expect(t.chat("fold:kami:t-1").items.map((i) => i.kind)).toEqual(["splitTask", "assistant"]);
    t.left(0);
    await t.a.rollbackRestore("kami", "abc", { session: "t-1" });
    await tick();
    expect(t.chat("fold:kami:t-1").items).toEqual([]);
  });

  it("a refused message sent again stays, whether during the restore or before the read after it", async () => {
    for (const during of [true, false]) {
      const t = await started();
      await t.a.send("never got there");
      const id = t.chat("kami").items.at(-1)!.id;
      const answer = during ? t.holdRestore() : () => {};
      const go = t.holdRead();
      const done = t.a.rollbackRestore("kami", "abc");
      if (!during) await done;
      await t.a.retryMessage("kami", id);
      await tick();
      expect(t.chat("kami").items.at(-1)).toMatchObject({ id, text: "never got there" });
      expect(t.chat("kami").items.some((i) => i.kind === "user" && (i.held || i.error))).toBe(false);
      answer();
      await done;
      go();
      await tick();
      expect(t.texts("kami")).toEqual(["first ask", "first answer", "never got there"]);
    }
  });

  it("a thread the bot opened, its first turn stopped without an answer: undoing the second leaves the first one's steps", async () => {
    const t = await started();
    const task = { id: "1", role: "user", text: "", ts: 100, kind: "split_task", split_task: { task: "look into it" } };
    t.history("t-1", [task]);
    await t.a.openThread("kami", "t-1");
    const on = { bot: "kami", session: "t-1" };
    t.emit({ event: "turn.start", ...on });
    t.emit({ event: "tool.start", ...on, tool_id: "c-1", name: "terminal", detail: "ls" });
    t.emit({ event: "turn.end", ...on, outcome: "interrupted" });
    const at = Date.now() / 1000 + 1;
    t.history("t-1", [task, { ...TURNS[2], ts: at }, { ...TURNS[3], ts: at + 1 }]);
    t.emit({ event: "bot.restarted", bot: "kami", ok: true });
    await later();
    const kinds = () => t.chat("fold:kami:t-1").items.map((i) => i.kind);
    expect(kinds()).toEqual(["splitTask", "activity", "user", "assistant"]);
    t.left(1);
    await t.a.rollbackRestore("kami", "abc", { session: "t-1" });
    await tick();
    expect(kinds()).toEqual(["splitTask", "activity"]);
  });

  it("a message sent while the restore runs, put above the undone turn by a server clock ahead: only that turn goes", async () => {
    const t = await started();
    const ahead = Date.now() / 1000 + 30;
    t.history("main", [...TURNS.slice(0, 2), { ...TURNS[2], ts: ahead }, { ...TURNS[3], ts: ahead + 1 }]);
    const answer = t.holdRestore();
    const done = t.a.rollbackRestore("kami", "abc");
    void t.a.send("try it another way");
    t.emit({ event: "bot.restarted", bot: "kami", ok: true });
    await later();
    expect(t.texts("kami")).toEqual(["first ask", "first answer", "try it another way", "second ask", "second answer"]);
    answer();
    await done;
    await tick();
    expect(t.texts("kami")).toEqual(["first ask", "first answer", "try it another way"]);
  });

  it("a restore that took nothing out reads nothing", async () => {
    const t = await started();
    const before = t.reads.length;
    await t.a.rollbackRestore("kami", "none");
    await tick();
    expect(t.reads).toHaveLength(before);
    expect(t.texts("kami")).toHaveLength(4);
  });
});
