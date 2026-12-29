// Steer queue (a bot's main chat): a message typed while a turn runs is steered into it at once (chat.steer, no
// interrupt). Where Hermes refuses the steer it is held in omher and goes out with chat.send when the turn ends, in
// order, exactly once. Holds across a reconnect, a bot switch and Stop.
import { afterEach, describe, expect, it } from "vitest";
import {
  answerSlot,
  createStore,
  HELD_QUEUE_KEY,
  heldDrafts,
  initialState,
  readSavedHeldQueues,
  reduce,
  reduceQueue,
  sessionHeldQueueStorage,
  soundOf,
  stripSavedHeldFromDrafts,
  type AppState,
  type BridgeLike,
  type Chat,
} from "./store";
import { noteServerMode } from "../app/remote";
import { setDraft } from "../app/drafts";
import type { BridgeEvent } from "../lib/protocol";
import type { BridgeStatus } from "../lib/bridge";

const T0 = 1_800_000_000_000;

function touch(s: AppState, c: Chat): AppState {
  return { ...s, chats: { ...s.chats, kami: c } };
}
const tick = () => new Promise((r) => setTimeout(r, 0));

function fake() {
  let anyH: ((ev: BridgeEvent) => void) | null = null;
  let statusH: ((s: BridgeStatus) => void) | null = null;
  const calls: { op: string; params: Record<string, unknown> }[] = [];
  let running = false;
  let steer: "queued" | "rejected" | "uncertain" | "throw" | "disconnected" | "bot_offline" | "timeout" | "internal" = "queued";
  let botsFail = false;
  const bridge: BridgeLike = {
    connect: async () => statusH?.("open"),
    onAny: (h) => ((anyH = h), () => {}),
    onStatus: (h) => ((statusH = h), () => {}),
    request: (async (op: string, params: Record<string, unknown>) => {
      calls.push({ op, params });
      switch (op) {
        case "hello":
          return { bridge: "mock", version: "0", hermes: { home: "/h" } };
        case "bots.list":
          if (botsFail) throw { code: "disconnected", message: "bridge connection lost" };
          return { bots: ["kami", "friren"].map((name) => ({ name, display_name: name, is_default: false, model: "m", provider: "p", description: "", status: "online", running: false })) };
        case "chat.open":
          return { session_id: `s-${params.bot}`, messages: [], running, model: "m", provider: "p", reasoning: "high" };
        case "elsewhere.list":
          return { sessions: [] };
        case "routines.list":
          return { routines: [] };
        case "models.options":
          return { providers: [], current: { model: "m", provider: "p", reasoning: "high" }, reasoning_levels: [] };
        case "chat.send":
          return { input_id: "i" };
        case "chat.steer":
          if (steer === "throw") throw { code: "gateway_error", message: "agent does not support steer" };
          if (steer !== "queued" && steer !== "rejected" && steer !== "uncertain") throw { code: steer, message: "no answer" };
          return { status: steer };
        default:
          return {};
      }
    }) as BridgeLike["request"],
  };
  return {
    bridge,
    calls,
    emit: (ev: BridgeEvent) => anyH!(ev),
    status: (s: BridgeStatus) => statusH!(s),
    setRunning: (r: boolean) => (running = r),
    setSteer: (s: typeof steer) => (steer = s),
    setBotsFail: (v: boolean) => (botsFail = v),
    sends: (bot = "kami") => calls.filter((c) => c.op === "chat.send" && c.params.bot === bot).map((c) => c.params.text),
    count: (op: string) => calls.filter((c) => c.op === op).length,
  };
}

async function deferredPersistent() {
  const f = fake();
  const plain = f.bridge.request;
  let release!: (result: unknown) => void;
  f.bridge.request = ((op, params) => op === "chat.persistent"
    ? new Promise<unknown>(resolve => { release = resolve; }) : plain(op, params)) as BridgeLike["request"];
  const store = createStore(f.bridge, { now: () => T0 });
  await store.actions.init();
  return { f, store, release: (value: unknown) => release(value) };
}

it.each(["input", "tick", "resume"] as const)("tracks persistent %s from request through matching start", async action => {
  const { f, store, release } = await deferredPersistent();
  const pending = () => store.getState().chats.kami.persistentStarts?.length ?? 0;
  try {
    const sent = store.actions.persistent({ bot: "kami", session: "s-kami", action, text: "start" });
    expect.soft(pending()).toBe(1);
    release({ handled: true, state: "active", input_id: "i", admission_key: "mine" });
    await sent;
    expect.soft(pending()).toBe(1);
    f.emit({ event: "turn.start", bot: "kami", admission_key: "other" });
    expect.soft(pending()).toBe(1);
    f.emit({ event: "turn.start", bot: "kami", admission_key: "mine" });
    expect(pending()).toBe(0);
  } finally {
    store.dispose();
  }
});

it.each(["failed", "unhandled", "early", "disconnect"])("releases persistent start on %s", async order => {
  const { f, store, release } = await deferredPersistent();
  try {
    const sent = store.actions.persistent({ bot: "kami", session: "s-kami", action: "tick" });
    if (order === "early") f.emit({ event: "turn.start", bot: "kami", admission_key: "mine" });
    if (order === "disconnect") f.status("closed");
    if (order === "failed") {
      release(Promise.reject(new Error("offline")));
      await expect(sent).rejects.toThrow("offline");
    } else {
      release(order === "unhandled" ? { handled: false } : { handled: true, input_id: "i", admission_key: "mine" });
      await sent;
    }
    expect(store.getState().chats.kami.persistentStarts ?? []).toEqual([]);
  } finally {
    store.dispose();
  }
});

/** A store on kami with a turn running, whose steers Hermes refuses: what is typed waits (the fallback). */
async function busy() {
  const f = fake();
  f.setSteer("rejected");
  // a clock that moves: a chat.open asked after a turn ended is newer than that end (applyOpened's `since`)
  let clock = T0;
  const store = createStore(f.bridge, { now: () => (clock += 10) });
  await store.actions.init();
  f.emit({ event: "turn.start", bot: "kami" });
  return { f, store, a: store.actions, chat: () => store.getState().chats.kami };
}
const heldIds = (c: Chat) => c.items.filter((i) => i.kind === "user" && i.held).map((i) => i.id);
const userTexts = (c: Chat) => c.items.flatMap((i) => (i.kind === "user" ? [i.text] : []));
const turn = async (f: ReturnType<typeof fake>, outcome: "done" | "interrupted" = "done") => {
  f.emit({ event: "turn.end", bot: "kami", outcome });
  await tick();
  await tick();
};
const start = async (f: ReturnType<typeof fake>) => {
  f.emit({ event: "turn.start", bot: "kami" });
  await tick();
};

describe("typed during a turn: steered in at once (messenger style)", () => {
  /** A store on kami with a turn running that takes steers (Hermes' default). */
  const steering = async () => {
    const b = await busy();
    b.f.setSteer("queued");
    return b;
  };
  it("one chat.steer right away, no interrupt, never sent again; the row reads as a plain sent message", async () => {
    const { f, a, chat } = await steering();
    await a.send("keep the old timeout too");
    expect(f.calls.filter((c) => c.op === "chat.steer").map((c) => c.params)).toEqual([{ bot: "kami", text: "keep the old timeout too" }]);
    const row = chat().items.find((i) => i.kind === "user" && i.text === "keep the old timeout too")!;
    expect(row).toMatchObject({ steered: true, readAt: expect.any(Number) });
    expect(row).not.toHaveProperty("held");
    expect(row).not.toHaveProperty("autoSteer");
    expect(chat().queue).toEqual([]);
    await turn(f);
    expect(f.sends()).toEqual([]);
    expect(f.count("chat.interrupt")).toBe(0);
  });
  it("while it is steering it never shows as waiting, and the answer is not kept above it", async () => {
    const f = fake();
    let release: (v: unknown) => void = () => {};
    const plain = f.bridge.request;
    f.bridge.request = (async (op: string, p: Record<string, unknown>) =>
      op === "chat.steer" ? (f.calls.push({ op, params: p }), new Promise<unknown>((r) => (release = r))) : (plain as (o: string, p: Record<string, unknown>) => Promise<unknown>)(op, p)) as BridgeLike["request"];
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    f.emit({ event: "turn.start", bot: "kami" });
    void store.actions.send("and the docs");
    await tick();
    const c = store.getState().chats.kami;
    const row = c.items.find((i) => i.kind === "user" && i.text === "and the docs")!;
    expect(row).toMatchObject({ held: true, autoSteer: true });
    expect(c.turn?.before).toBeUndefined();
    // the live line (dots, activity) sits under it
    expect(c.items[c.items.length - 1]).toMatchObject({ kind: "activity" });
    release({ status: "queued" });
    await tick();
    expect(store.getState().chats.kami.items.find((i) => i.kind === "user" && i.text === "and the docs")).toMatchObject({ steered: true });
  });
  it("a second message typed while the first is steering is steered next, in order", async () => {
    const f = fake();
    const plain = f.bridge.request;
    const pending: ((v: unknown) => void)[] = [];
    f.bridge.request = (async (op: string, p: Record<string, unknown>) =>
      op === "chat.steer" ? (f.calls.push({ op, params: p }), new Promise<unknown>((r) => pending.push(r))) : (plain as (o: string, p: Record<string, unknown>) => Promise<unknown>)(op, p)) as BridgeLike["request"];
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    f.emit({ event: "turn.start", bot: "kami" });
    void store.actions.send("one");
    void store.actions.send("two");
    await tick();
    expect(f.calls.filter((c) => c.op === "chat.steer").map((c) => c.params.text)).toEqual(["one"]);
    pending.shift()!({ status: "queued" });
    await tick();
    expect(f.calls.filter((c) => c.op === "chat.steer").map((c) => c.params.text)).toEqual(["one", "two"]);
    pending.shift()!({ status: "queued" });
    await tick();
    expect(store.getState().chats.kami.items.filter((i) => i.kind === "user" && i.steered).map((i) => i.kind === "user" && i.text)).toEqual(["one", "two"]);
    expect(f.sends()).toEqual([]);
  });
  it("refused: it and the one behind it wait and go out after the turn, in order; nothing is lost", async () => {
    const { f, a, chat } = await busy();
    await a.send("refused");
    await a.send("behind");
    expect(heldIds(chat())).toHaveLength(2);
    expect(chat().items.some((i) => i.kind === "user" && i.autoSteer)).toBe(false);
    expect(chat().turn?.before).toBe(heldIds(chat())[0]);
    await turn(f);
    expect(f.sends()).toEqual(["refused"]);
    await start(f);
    await turn(f);
    expect(f.sends()).toEqual(["refused", "behind"]);
  });
  it("while the bridge comes back (no turn to steer) it waits, and goes out once after the chat is read again", async () => {
    const { f, a, chat } = await steering();
    f.status("closed");
    await tick();
    await a.send("typed while away");
    expect(heldIds(chat())).toHaveLength(1);
    expect(f.count("chat.steer")).toBe(0);
    f.status("open");
    for (let i = 0; i < 6; i++) await tick();
    expect(f.sends()).toEqual(["typed while away"]);
  });
});

describe("CLI receipt: steers left after the last tool batch", () => {
  it("recovers the real incident after tools finished; sends it once after the turn", async () => {
    const { f, a, chat } = await busy();
    f.setSteer("queued");
    const text = "도구가 끝난 뒤에도 이 메시지를 전달해 주세요";
    await a.send(text);
    f.emit({ event: "tool.end", bot: "kami", tool_id: "t", name: "web_search", ok: true, ms: 1 });
    f.emit({ event: "message", bot: "kami", id: "old-answer", text: "the original answer" });
    f.emit({ event: "steer.leftover", bot: "kami", text });
    expect(heldIds(chat())).toHaveLength(1);
    await turn(f);
    expect(f.sends()).toEqual([text]);
    f.emit({ event: "steer.leftover", bot: "kami", text }); // replay is not another send
    await tick();
    expect(f.sends()).toEqual([text]);
  });
  it("recovers only the unread suffix, ahead of a refused message", async () => {
    const { f, a, chat } = await busy();
    f.setSteer("queued");
    await a.send("consumed");
    await a.send("unread one");
    await a.send("unread two");
    f.setSteer("rejected");
    await a.send("waiting");
    f.emit({ event: "steer.leftover", bot: "kami", text: "unread one\nunread two" });
    expect(heldIds(chat()).map((id) => chat().items.flatMap((i) => i.kind === "user" && i.id === id ? [i.text] : [])[0])).toEqual(["unread one", "unread two", "waiting"]);
    await turn(f);
    expect(f.sends()).toEqual(["unread one"]);
    await turn(f);
    expect(f.sends()).toEqual(["unread one", "unread two"]);
  });
  it("an unreadable receipt stays visible, saved in the draft, never resent automatically", async () => {
    const { f, a, chat, store } = await busy();
    f.setSteer("queued");
    await a.send("maybe lost");
    f.emit({ event: "message", bot: "kami", id: "a", text: "not proof of delivery" });
    f.emit({ event: "steer.leftover", bot: "kami", unknown: true });
    await turn(f);
    expect(chat().items.find((i) => i.kind === "user")).toMatchObject({ steerUnknown: true });
    expect(heldDrafts(store.getState(), {})).toEqual({ kami: "maybe lost" });
    expect(f.sends()).toEqual([]);
  });
  it("a failed recovery stays marked and the explicit retry uses the same chat and row", async () => {
    const { f, a, chat } = await busy();
    f.setSteer("queued");
    await a.send("not lost");
    f.emit({ event: "steer.leftover", bot: "kami", unknown: true });
    await turn(f);
    const id = chat().items.find((i) => i.kind === "user")!.id;
    const plain = f.bridge.request;
    f.bridge.request = (async (op: string, params: Record<string, unknown>) => {
      if (op === "chat.send") throw new Error("send failed");
      return plain(op as never, params as never);
    }) as typeof plain;
    await a.retryMessage("kami", id);
    await tick();
    expect(chat().items.find((i) => i.id === id)).toMatchObject({ error: "send failed" });
    f.bridge.request = plain;
    await a.retryMessage("kami", id);
    await tick();
    expect(f.sends()).toEqual(["not lost"]);
    expect(userTexts(chat())).toEqual(["not lost"]);
  });
  it("a receipt that beats the steer reply keeps the row in the FIFO; the late reply never marks it unknown", async () => {
    const { f, a, chat } = await busy();
    let reply!: (v: unknown) => void;
    const plain = f.bridge.request;
    f.bridge.request = (async (op: string, params: Record<string, unknown>) => {
      if (op === "chat.steer") {
        f.calls.push({ op, params });
        return new Promise<never>((res) => (reply = res as (v: unknown) => void));
      }
      return plain(op as never, params as never);
    }) as typeof plain;
    const sending = a.send("late reply");
    await tick();
    f.emit({ event: "steer.leftover", bot: "kami", text: "late reply" });
    f.emit({ event: "turn.end", bot: "kami", outcome: "done" });
    reply({ status: "queued" });
    await sending;
    for (let i = 0; i < 4; i++) await tick();
    f.bridge.request = plain;
    const row = chat().items.find((i) => i.kind === "user" && i.text === "late reply")!;
    expect(row).not.toHaveProperty("steerUnknown");
    expect(f.sends()).toEqual(["late reply"]);
  });
  describe("a steer whose answer was lost with the link, once the chat is read again", () => {
    type Saved = { id: string; text: string; steered?: boolean; ts?: number };
    /** Steers `words`, drops the link, and reads the chat again with `saved` as Hermes' user rows. */
    const lostThenRead = async (words: string[], saved: Saved[]) => {
      const b = await busy();
      b.f.setSteer("queued");
      for (const w of words) await b.a.send(w);
      const plain = b.f.bridge.request as (op: string, p: Record<string, unknown>) => Promise<unknown>;
      let rows = saved;
      b.f.bridge.request = (async (op: string, p: Record<string, unknown>) => {
        const res = await plain(op, p);
        return op === "chat.open" && p.bot === "kami" ? { ...(res as object), messages: rows.map((m) => ({ role: "user", ts: T0 / 1000, ...m })) } : res;
      }) as typeof b.f.bridge.request;
      const read = async () => {
        b.f.status("closed");
        b.f.status("connecting");
        b.f.status("open");
        for (let i = 0; i < 6; i++) await tick();
      };
      await read();
      const users = () => b.chat().items.flatMap((i) => (i.kind === "user" ? [[i.id, i.text, !!i.steerUnknown]] : []));
      return { ...b, users, drafts: () => heldDrafts(b.store.getState(), {}), again: (r: Saved[]) => ((rows = r), read()) };
    };
    it("is drawn once when Hermes saved it, and leaves the drafts", async () => {
      const { f, users, drafts, again } = await lostThenRead(["also the docs"], []);
      expect(users()).toEqual([[expect.stringMatching(/^local-/), "also the docs", true]]); // not saved: the person decides
      expect(drafts()).toEqual({ kami: "also the docs" });
      await again([{ id: "u1", text: "also the docs", steered: true }]);
      expect(users()).toEqual([["u1", "also the docs", false]]);
      expect(drafts()).toEqual({});
      expect(f.sends()).toEqual([]);
    });
    it("several that Hermes saved as one row are that row; one it did not save stays", async () => {
      const { users, drafts } = await lostThenRead(["one", "two", "three"], [{ id: "u1", text: "one\ntwo", steered: true }]);
      expect(users().map(([, ...r]) => r)).toEqual([["one\ntwo", false], ["three", true]]);
      expect(drafts()).toEqual({ kami: "three" });
    });
    it("one unread at the turn's end, which Hermes ran as the next prompt, counts too", async () => {
      expect((await lostThenRead(["and then this"], [{ id: "u1", text: "and then this" }])).users()).toEqual([["u1", "and then this", false]]);
    });
    it("the same words twice, saved once: one of them stays unknown", async () => {
      const { users } = await lostThenRead(["go on", "go on"], [{ id: "u1", text: "go on", steered: true }]);
      expect(users().map(([, ...r]) => r).sort()).toEqual([["go on", false], ["go on", true]]);
    });
    it("somebody else's same words from before it was typed never make it read as sent", async () => {
      for (const steered of [true, undefined]) {
        for (const [ago, unknown] of [[100, true], [6, true], [3, false]] as const) {
          const { users, drafts } = await lostThenRead(["yes"], [{ id: "u1", text: "yes", steered, ts: T0 / 1000 - ago }]);
          expect(users().some(([, , u]) => u), `${ago} s before`).toBe(unknown);
          expect(drafts()).toEqual(unknown ? { kami: "yes" } : {});
        }
      }
    });
    it("an older row with the same words, or other white space inside, is not it", async () => {
      for (const row of [{ id: "u1", text: "go on", ts: T0 / 1000 - 600 }, { id: "u1", text: "go  on" }]) {
        const { users } = await lostThenRead(["go on"], [row]);
        expect(users().filter(([, , unknown]) => unknown).map(([, text]) => text)).toEqual(["go on"]);
      }
    });
  });
  it("accepted but unsettled steers survive an app reload as drafts", async () => {
    const { f, a, store } = await busy();
    f.setSteer("queued");
    await a.send("keep me");
    expect(heldDrafts(store.getState(), {})).toEqual({ kami: "keep me" });
    f.emit({ event: "steer.leftover", bot: "kami", text: "" });
    expect(heldDrafts(store.getState(), {})).toEqual({});
  });
});

describe("steer queue: FIFO", () => {
  it("holds messages typed during a turn and sends them one per turn end, in order", async () => {
    const { f, a, chat } = await busy();
    await a.send("first");
    await a.send("second");
    expect(f.sends()).toEqual([]);
    expect(chat().queue).toEqual(heldIds(chat()));
    expect(heldIds(chat())).toHaveLength(2);
    await turn(f);
    expect(f.sends()).toEqual(["first"]);
    // the second waits for the first's turn to start and end, not just for the turn.end
    await tick();
    expect(f.sends()).toEqual(["first"]);
    await start(f);
    expect(f.sends()).toEqual(["first"]);
    await turn(f);
    expect(f.sends()).toEqual(["first", "second"]);
    expect(chat().queue).toEqual([]);
    expect(heldIds(chat())).toEqual([]);
  });

  it("a message typed while the queue is not empty joins its end, even with no turn running", async () => {
    const { f, a } = await busy();
    await a.send("one");
    await turn(f); // "one" goes out; its turn has not started yet
    await a.send("two");
    expect(f.sends()).toEqual(["one"]);
    await start(f);
    await turn(f);
    expect(f.sends()).toEqual(["one", "two"]);
  });

  it("with no turn running a message goes out at once", async () => {
    const f = fake();
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    await store.actions.send("hi");
    expect(f.sends()).toEqual(["hi"]);
    expect(store.getState().chats.kami.queue ?? []).toEqual([]);
  });
});

describe("steer queue: queueSteer", () => {
  it("Steer: one chat.steer; taken, the row leaves the queue as Steered and is never sent", async () => {
    const { f, a, chat } = await busy();
    await a.send("also check the logs"); // refused at once: it waits
    const [id] = heldIds(chat());
    f.setSteer("queued");
    await a.queueSteer(id);
    expect(f.calls.filter((c) => c.op === "chat.steer").map((c) => c.params)).toEqual([
      { bot: "kami", text: "also check the logs" },
      { bot: "kami", text: "also check the logs" },
    ]);
    const row = chat().items.find((i) => i.id === id)!;
    expect(row).toMatchObject({ kind: "user", steered: true });
    expect("held" in row && row.held).toBeFalsy();
    expect(chat().queue).toEqual([]);
    await turn(f);
    expect(f.sends()).toEqual([]);
  });

  it("Steer rejected (or failed): sent normally, first, after the turn", async () => {
    for (const mode of ["rejected", "throw"] as const) {
      const { f, a, chat } = await busy();
      f.setSteer(mode);
      await a.send("x"); // refused at once: it waits, and "y" waits behind it without a steer of its own
      await a.send("y");
      expect(f.count("chat.steer")).toBe(1);
      const [, y] = heldIds(chat());
      await a.queueSteer(y);
      expect(f.count("chat.steer")).toBe(2);
      expect(f.sends()).toEqual([]);
      expect(chat().items.find((i) => i.id === y)).toMatchObject({ held: true });
      expect(chat().queue![0]).toBe(y);
      await turn(f);
      expect(f.sends()).toEqual(["y"]);
    }
  });

  it("Steer after the turn already ended: no chat.steer, it goes out as a normal message", async () => {
    const { f, a, chat } = await busy();
    await a.send("late");
    await a.send("later");
    await turn(f); // "late" goes out; "later" waits for its turn
    const [later] = heldIds(chat());
    expect(f.count("chat.steer")).toBe(1); // "late", refused when it was typed
    await a.queueSteer(later);
    expect(f.count("chat.steer")).toBe(1);
    await start(f);
    await turn(f);
    expect(f.sends()).toEqual(["late", "later"]);
  });

});

describe("steer queue: order and exactly-once", () => {
  it("Stop keeps the waiting messages; they go out after the stopped turn", async () => {
    const { f, a, chat } = await busy();
    await a.send("wait for me");
    await a.interrupt();
    expect(f.count("chat.interrupt")).toBe(1);
    expect(heldIds(chat())).toHaveLength(1);
    await turn(f, "interrupted");
    expect(f.sends()).toEqual(["wait for me"]);
  });

  it("reconnect: nothing goes out while the bridge is away; after the chat is read again, once", async () => {
    const { f, a, chat } = await busy();
    await a.send("survive");
    f.status("closed"); // the lost turn ends as interrupted, but omher does not know what Hermes runs
    await tick();
    expect(chat().turn).toBeNull();
    expect(f.sends()).toEqual([]);
    f.setRunning(true);
    f.status("open"); // resync: chat.open says a turn still runs
    for (let i = 0; i < 5; i++) await tick();
    expect(f.sends()).toEqual([]);
    expect(chat().turn).not.toBeNull();
    await turn(f);
    expect(f.sends()).toEqual(["survive"]);
    f.status("closed");
    f.setRunning(false);
    f.status("open");
    for (let i = 0; i < 5; i++) await tick();
    expect(f.sends()).toEqual(["survive"]);
  });

  it("a bot switch: kami's held message still goes to kami when its turn ends", async () => {
    const { f, a } = await busy();
    await a.send("for kami");
    await a.selectBot("friren");
    await turn(f);
    expect(f.calls.filter((c) => c.op === "chat.send").map((c) => c.params)).toEqual([{ bot: "kami", text: "for kami", queued: true }]);
  });

  it("a send that fails is marked, and the next one still goes out", async () => {
    const { f, a, chat } = await busy();
    const plain = f.bridge.request;
    let fails = 1;
    f.bridge.request = (async (op: string, p: Record<string, unknown>) => {
      if (op === "chat.send" && fails-- > 0) {
        f.calls.push({ op, params: p });
        throw { code: "bot_offline", message: "gone" };
      }
      return (plain as (o: string, p: Record<string, unknown>) => Promise<unknown>)(op, p);
    }) as BridgeLike["request"];
    await a.send("a");
    await a.send("b");
    await turn(f);
    expect(chat().items.find((i) => i.kind === "user" && i.text === "a")).toMatchObject({ error: "gone" });
    expect(f.sends()).toEqual(["a", "b"]);
  });
});

describe("reduceQueue (pure)", () => {
  const base = (): AppState => {
    let s = reduce(initialState(), { type: "local.user", bot: "kami", id: "a", text: "a", now: T0, held: true });
    s = reduce(s, { type: "local.user", bot: "kami", id: "b", text: "b", now: T0 + 1, held: true });
    return s;
  };
  it("take moves the head to the end, unheld, and waits for its turn", () => {
    const c = reduceQueue(base().chats.kami, { type: "queue.take", bot: "kami", id: "a", now: T0 + 5000 });
    expect(c.queue).toEqual(["b"]);
    expect(c.pendingTurn).toBe("a");
    expect(c.items.map((i) => i.id)).toEqual(["b", "a"]);
    expect(c.items[1]).not.toHaveProperty("held");
  });
  it("front, steered and a stale take", () => {
    const c0 = base().chats.kami;
    expect(reduceQueue(c0, { type: "queue.front", bot: "kami", id: "b" }).queue).toEqual(["b", "a"]);
    expect(reduceQueue(c0, { type: "queue.steered", bot: "kami", id: "b", ok: false, now: T0 }).queue).toEqual(["b", "a"]);
    const ok = reduceQueue(c0, { type: "queue.steered", bot: "kami", id: "a", ok: true, now: T0 + 9 });
    expect(ok.queue).toEqual(["b"]);
    expect(ok.items.find((i) => i.id === "a")).toMatchObject({ steered: true });
    // a row no longer in the queue is never taken twice
    const once = reduceQueue(c0, { type: "queue.take", bot: "kami", id: "a", now: T0 });
    expect(reduceQueue(once, { type: "queue.take", bot: "kami", id: "a", now: T0 })).toBe(once);
  });
  it("a message held before any answer shows still reads under that answer", () => {
    const ev = (e: Record<string, unknown>) => ({ bot: "kami", ...e }) as BridgeEvent;
    let s = reduce(initialState(), { type: "local.user", bot: "kami", id: "q", text: "q", now: T0 });
    s = reduce(s, { type: "event", ev: ev({ event: "turn.start" }), now: T0 + 100 });
    s = reduce(s, { type: "local.user", bot: "kami", id: "h", text: "held", now: T0 + 200, held: true });
    for (const e of [ev({ event: "message", id: "a1", text: "Done." }), ev({ event: "turn.end", outcome: "done" })]) s = reduce(s, { type: "event", ev: e, now: T0 + 300 });
    expect(s.chats.kami.items.flatMap((i) => (i.kind === "user" || i.kind === "assistant" ? [i.text] : []))).toEqual(["q", "Done.", "held"]);
  });
  it("with the answer showing: held messages read under it; one steered in moves above it", () => {
    const ev = (e: Record<string, unknown>) => ({ bot: "kami", ...e }) as BridgeEvent;
    const order = (st: AppState) =>
      st.chats.kami.items.flatMap((i) => (i.kind === "user" || i.kind === "assistant" ? [`${i.kind}:${i.text}`] : []));
    let s = reduce(initialState(), { type: "local.user", bot: "kami", id: "q", text: "q", now: T0 });
    for (const e of [ev({ event: "turn.start" }), ev({ event: "delta", text: "Line one.\n" })]) s = reduce(s, { type: "event", ev: e, now: T0 + 100 });
    s = reduce(s, { type: "local.user", bot: "kami", id: "w", text: "wait", now: T0 + 200, held: true });
    s = reduce(s, { type: "local.user", bot: "kami", id: "x", text: "steer", now: T0 + 300, held: true });
    expect(s.chats.kami.turn?.before).toBe("w");
    // steer "w" in: it joined the running turn, so the answer is no longer kept above it
    s = touch(s, reduceQueue(s.chats.kami, { type: "queue.steered", bot: "kami", id: "w", ok: true, now: T0 + 400 }));
    expect(s.chats.kami.turn?.before).toBe("x");
    for (const e of [ev({ event: "message", id: "a1", text: "Line one." }), ev({ event: "turn.end", outcome: "done" })]) s = reduce(s, { type: "event", ev: e, now: T0 + 500 });
    // q, then "wait" (steered into this turn), the answer, and "steer" still waiting under it for the next turn
    expect(order(s)).toEqual(["user:q", "user:wait", "assistant:Line one.", "user:steer"]);
  });
  it("a held row survives a chat re-read; an idle send stops holding the queue", () => {
    let s = base();
    s = reduce(s, { type: "chat.opened", bot: "kami", res: { session_id: "s", messages: [], running: false, model: "", provider: "", reasoning: "" }, now: T0 + 10 });
    expect(s.chats.kami.queue).toEqual(["a", "b"]);
    expect(s.chats.kami.items.map((i) => i.id)).toEqual(["a", "b"]);
    const c = { ...s.chats.kami, pendingTurn: "x" };
    expect(reduceQueue(c, { type: "queue.idle", bot: "kami", id: "x" }).pendingTurn).toBeNull();
    expect(reduceQueue(c, { type: "queue.idle", bot: "kami", id: "y" }).pendingTurn).toBe("x");
  });
});

describe("steer queue: review fixes", () => {
  const order = (c: Chat) =>
    c.items.flatMap((i) => (i.kind === "user" || i.kind === "assistant" ? [`${i.kind}:${i.text}${i.kind === "user" && i.held ? "(held)" : ""}`] : []));

  it("R2: a steer with no answer (disconnect, bot offline, timeout, internal) or an uncertain one is never sent again on its own", async () => {
    for (const mode of ["disconnected", "bot_offline", "timeout", "internal", "uncertain"] as const) {
      const { f, a, chat } = await busy();
      await a.send("also check the docs");
      await a.send("next");
      f.setSteer(mode);
      const [id] = heldIds(chat());
      await a.queueSteer(id);
      expect(f.count("chat.steer"), mode).toBe(2);
      const row = chat().items.find((i) => i.id === id)!;
      expect(row, mode).toMatchObject({ steerUnknown: true });
      expect(chat().queue, mode).not.toContain(id);
      await turn(f);
      await start(f);
      await turn(f);
      // only "next" went out; the unknown one waits for the person
      expect(f.sends(), mode).toEqual(["next"]);
    }
  });

  it("M2: a held message goes out queued", async () => {
    const { f, a, chat } = await busy();
    await a.send("one");
    await turn(f);
    expect(f.calls.filter((c) => c.op === "chat.send").map((c) => c.params.queued)).toEqual([true]);
    expect(chat().queue).toEqual([]);
  });

  it("M3: Stop before the turn read a steered message: it is marked not used, never lost or resent", async () => {
    {
      const { f, a, chat } = await busy();
      await a.send("A");
      await a.send("B");
      const [A] = heldIds(chat());
      f.setSteer("queued");
      await a.queueSteer(A);
      expect(chat().items.find((i) => i.id === A)).toMatchObject({ steered: true });
      await a.interrupt();
      await turn(f, "interrupted");
      const row = chat().items.find((i) => i.id === A)!;
      expect(row).toMatchObject({ steerUnknown: true, steerUnused: true });
      expect(row).not.toHaveProperty("steered");
      expect(f.sends()).toEqual(["B"]);
      // never sent again on its own
      await start(f);
      await turn(f);
      expect(f.sends()).toEqual(["B"]);
    }
  });

  it("M3: a steered message the turn already read (a tool step ended) stays Steered after a Stop", async () => {
    const { f, a, chat } = await busy();
    await a.send("A");
    const [A] = heldIds(chat());
    f.setSteer("queued");
    await a.queueSteer(A);
    f.emit({ event: "tool.start", bot: "kami", tool_id: "t1", name: "read", detail: "" } as BridgeEvent);
    f.emit({ event: "tool.end", bot: "kami", tool_id: "t1", ok: true } as BridgeEvent);
    await a.interrupt();
    await turn(f, "interrupted");
    expect(chat().items.find((i) => i.id === A)).toMatchObject({ steered: true });
    expect(chat().items.find((i) => i.id === A)).not.toHaveProperty("steerUnknown");
    expect(f.sends()).toEqual([]);
  });

  it("a reconnect whose bots.list failed: the next bots.list success reads the chat again and the queue moves", async () => {
    const { f, a, chat } = await busy();
    await a.send("stuck?");
    f.setBotsFail(true);
    f.status("closed");
    f.status("open");
    for (let i = 0; i < 5; i++) await tick();
    expect(chat().stale).toBe(true);
    expect(f.sends()).toEqual([]);
    f.setBotsFail(false);
    f.emit({ event: "bots.update" } as BridgeEvent);
    for (let i = 0; i < 6; i++) await tick();
    expect(chat().stale).toBe(false);
    expect(f.sends()).toEqual(["stuck?"]);
  });

  it("B2: a reload saves held messages (and unknown steers) into their chat's draft, in order, above what was typed", async () => {
    const { f, a, store } = await busy();
    await a.send("first held");
    await a.send("second held");
    f.setSteer("disconnected");
    await a.send("maybe steered");
    await a.queueSteer(store.getState().chats.kami.queue![2]);
    const drafts = heldDrafts(store.getState(), { kami: "typing this", friren: "other" });
    expect(drafts).toEqual({ kami: "first held\nsecond held\nmaybe steered\ntyping this", friren: "other" });
    expect(heldDrafts(store.getState(), {})).toEqual({ kami: "first held\nsecond held\nmaybe steered" });
  });

  it("keeps unsent text on Edit and leaves messages with destinations or files queued", async () => {
    const { a, store, chat } = await busy();
    try {
      await a.send("first", { queue: true });
      a.setReplyTo({ session_id: "elsewhere", source: "slack", place: "team", kind: "channel" });
      await a.send("targeted", { queue: true });
      await a.sendWithFiles("photo", [{ name: "file.png", size: 10, kind: "image", attach: "image", url: "blob:f", read: async () => "AA==" }]);
      const [first, targeted, photo] = heldIds(chat());
      expect(heldIds(chat())).toHaveLength(3);
      setDraft("kami", "still typing");
      a.queueEdit(first);
      expect(store.getState().ui.draft).toMatchObject({ bot: "kami", text: "first\nstill typing" });
      a.queueEdit(targeted);
      a.queueEdit(photo);
      expect(heldIds(chat())).toEqual([targeted, photo]);
      expect(store.getState().ui.draft?.text).toBe("first\nstill typing");
    } finally {
      setDraft("kami", "");
      store.dispose();
    }
  });

  it("explicit queue option holds plain text without steering, preserves FIFO, and supports drop/edit/send-now", async () => {
    const { f, a, chat, store } = await busy();
    f.setSteer("queued");
    await a.send("queued first", { queue: true });
    expect(f.count("chat.steer")).toBe(0);
    expect(heldIds(chat())).toHaveLength(1);
    // A plain send behind a queued row does not jump ahead of it.
    await a.send("queued second");
    expect(f.count("chat.steer")).toBe(0);
    expect(heldIds(chat())).toHaveLength(2);
    const [firstId, secondId] = heldIds(chat());

    // Edit pulls the text back into composer draft and removes it from the queue.
    a.queueEdit(secondId);
    expect(heldIds(chat())).toEqual([firstId]);
    expect(store.getState().ui.draft).toMatchObject({ bot: "kami", text: "queued second" });

    // Queue another item and drop it before it goes out.
    await a.send("drop me", { queue: true });
    const [, dropId] = heldIds(chat());
    a.queueDrop(dropId);
    expect(heldIds(chat())).toEqual([firstId]);

    // Explicit Send now on a plain-text queued row steers it into the running turn.
    await a.queueSteer(firstId);
    expect(f.calls.filter((c) => c.op === "chat.steer").map((c) => c.params)).toEqual([{ bot: "kami", text: "queued first" }]);
    expect(heldIds(chat())).toEqual([]);
  });

  it("queueSteer never steers a slash command; it moves it to the front instead", async () => {
    const { f, a, chat } = await busy();
    f.setSteer("queued");
    await a.send("first queued", { queue: true });
    await a.send("/compress", { queue: true });
    const [, slashId] = heldIds(chat());
    await a.queueSteer(slashId);
    expect(f.count("chat.steer")).toBe(0);
    expect(chat().queue![0]).toBe(slashId);
    await turn(f);
    expect(f.sends()).toEqual(["/compress"]);
  });
});

function stubSessionStorage() {
  const map = new Map<string, string>();
  const storage = {
    get length() {
      return map.size;
    },
    clear: () => map.clear(),
    getItem: (k: string) => (map.has(k) ? map.get(k)! : null),
    key: (i: number) => [...map.keys()][i] ?? null,
    removeItem: (k: string) => {
      map.delete(k);
    },
    setItem: (k: string, v: string) => {
      map.set(k, String(v));
    },
  } satisfies Storage;
  const prev = Object.getOwnPropertyDescriptor(globalThis, "sessionStorage");
  Object.defineProperty(globalThis, "sessionStorage", { value: storage, configurable: true, writable: true });
  return {
    storage,
    restore() {
      if (prev) Object.defineProperty(globalThis, "sessionStorage", prev);
      else delete (globalThis as { sessionStorage?: Storage }).sessionStorage;
    },
  };
}

describe("reload persistence via sessionStorage[HELD_QUEUE_KEY]", () => {
  let cleanup: (() => void) | null = null;
  afterEach(() => {
    cleanup?.();
    cleanup = null;
    noteServerMode({ mode: "local" });
  });

  const busyPersisted = async () => {
    const f = fake();
    f.setSteer("rejected");
    let clock = T0;
    const store = createStore(f.bridge, { now: () => (clock += 10), heldQueue: sessionHeldQueueStorage });
    await store.actions.init();
    f.emit({ event: "turn.start", bot: "kami" });
    return { f, store, a: store.actions, chat: () => store.getState().chats.kami };
  };

  it("never replays a queued message on a different server, port, or local bridge", async () => {
    cleanup = stubSessionStorage().restore;
    const origin = { mode: "remote", host: "worker", port: 2222 };
    noteServerMode(origin);
    const { a, store } = await busyPersisted();
    await a.send("only for worker", { queue: true });
    store.dispose();
    for (const destination of [{ mode: "local" }, { ...origin, host: "other" }, { ...origin, port: 2223 }, origin]) {
      // Boot constructs the store before the gate knows which server this window will use.
      noteServerMode(origin);
      const f = fake();
      const next = createStore(f.bridge, { now: () => T0 + 5000, heldQueue: sessionHeldQueueStorage });
      noteServerMode(destination);
      await next.actions.init();
      await tick();
      expect(f.sends()).toEqual(destination === origin ? ["only for worker"] : []);
      next.dispose();
    }
  });

  it("excludes an unanswered Send now from reload while preserving the next waiting row", async () => {
    cleanup = stubSessionStorage().restore;
    const { a, store, chat, f } = await busyPersisted();
    await a.send("being steered", { queue: true });
    await a.send("still waiting", { queue: true });
    const request = f.bridge.request;
    let finish!: () => void;
    f.bridge.request = ((op, p) => op === "chat.steer"
      ? new Promise<unknown>(resolve => { finish = () => resolve({ status: "queued" }); }) : request(op, p)) as BridgeLike["request"];
    const steering = a.queueSteer(heldIds(chat())[0]);
    const saved = readSavedHeldQueues();
    finish();
    await steering;
    store.dispose();
    expect(saved.kami.map(row => row.text)).toEqual(["still waiting"]);
  });

  it("persists a returned steer immediately even when a reread replaced the local id", async () => {
    const ss = stubSessionStorage();
    cleanup = ss.restore;
    const { f, a, store, chat } = await busyPersisted();
    f.setSteer("queued");
    const text = "unread";
    await a.send(text);
    store.dispatch({
      type: "chat.opened", bot: "kami", now: T0 + 2000,
      res: {
        session_id: "s-kami", running: true, model: "m", provider: "p", reasoning: "high",
        messages: [{ id: "saved", role: "user", text, ts: T0 / 1000 + 1, steered: true }],
      },
    });
    f.emit({ event: "steer.leftover", bot: "kami", text });
    expect(heldIds(chat())).toEqual(["saved"]);
    expect(readSavedHeldQueues().kami).toMatchObject([{ text }]);
    await turn(f);
    expect(f.sends()).toEqual([text]);
  });

  it("streams without rereading an attachment sent mid-turn: it went to Hermes' queue once, at once", async () => {
    const ss = stubSessionStorage();
    cleanup = ss.restore;
    const { f, a, chat } = await busyPersisted();
    let reads = 0;
    await a.sendWithFiles("later", [{
      get name() { reads++; return "photo.png"; }, size: 10, kind: "image", attach: "image", url: "blob:photo", read: async () => "AA==",
    }]);
    // out before the turn ends, into Hermes' own queue; nothing kept for a reload
    expect(f.sends()).toHaveLength(1);
    expect(readSavedHeldQueues()).toEqual({});
    reads = 0;
    for (const text of ["one", "two", "three"]) {
      f.emit({ event: "thinking", bot: "kami" });
      f.emit({ event: "delta", bot: "kami", text });
    }
    expect(chat().turn?.streaming).toBe("onetwothree");
    expect(reads).toBe(0);
    await turn(f);
    expect(f.count("chat.attach")).toBe(1);
    expect(f.sends()).toHaveLength(1);
  });

  it("restores queued messages into the timeline across reload while turn is still running, then sends on turn.end without a phantom chime", async () => {
    const ss = stubSessionStorage();
    cleanup = ss.restore;

    const { a } = await busyPersisted();
    await a.send("queued before reload");
    const saved = readSavedHeldQueues();
    expect(saved.kami).toHaveLength(1);
    expect(saved.kami[0]).toMatchObject({ text: "queued before reload", wire: "queued before reload" });

    // Simulate page reload while the bot's turn is still running
    const f2 = fake();
    f2.setRunning(true);
    let clock = T0 + 5_000;
    const chimes: string[] = [];
    const store2 = createStore(f2.bridge, {
      now: () => (clock += 10),
      heldQueue: sessionHeldQueueStorage,
      onAction: (act, st) =>
        soundOf(act, st, {
          offer: (s: string) => {
            chimes.push(s);
            return true;
          },
          opened: () => {},
          settle: () => {},
          unsettle: () => {},
        } as unknown as Parameters<typeof soundOf>[2]),
    });
    await store2.actions.init();

    const chat2 = store2.getState().chats.kami;
    expect(heldIds(chat2)).toHaveLength(1);
    expect(userTexts(chat2)).toEqual(["queued before reload"]);
    expect(chat2.turn?.before).toBe(heldIds(chat2)[0]);
    expect(f2.sends()).toEqual([]);
    expect(chimes).toEqual([]); // silent restore: no spurious send chime

    // Turn ends -> restored item sends automatically and clears sessionStorage
    await turn(f2);
    expect(f2.sends()).toEqual(["queued before reload"]);
    expect(readSavedHeldQueues()).toEqual({});
    expect(ss.storage.getItem(HELD_QUEUE_KEY)).toBeNull();
  });

  it("flushes multiple restored queued messages in FIFO order when the turn already finished during reload", async () => {
    const ss = stubSessionStorage();
    cleanup = ss.restore;

    const { a } = await busyPersisted();
    await a.send("first queued");
    await a.send("second queued");
    expect(readSavedHeldQueues().kami).toHaveLength(2);

    const f2 = fake();
    f2.setRunning(false);
    let clock = T0 + 5_000;
    const store2 = createStore(f2.bridge, { now: () => (clock += 10), heldQueue: sessionHeldQueueStorage });
    await store2.actions.init();
    await tick();

    // First goes out immediately; second waits behind its pendingTurn until turn.start/turn.end
    expect(f2.sends()).toEqual(["first queued"]);
    expect(readSavedHeldQueues().kami?.map((x) => x.text)).toEqual(["second queued"]);

    await start(f2);
    await turn(f2);
    expect(f2.sends()).toEqual(["first queued", "second queued"]);
    expect(readSavedHeldQueues()).toEqual({});
  });

  it("skips restoring an item if the server transcript already contains it, and clears sessionStorage", async () => {
    const ss = stubSessionStorage();
    cleanup = ss.restore;

    const { a } = await busyPersisted();
    await a.send("already delivered");
    expect(readSavedHeldQueues().kami).toHaveLength(1);

    const f2 = fake();
    const origReq = f2.bridge.request;
    f2.bridge.request = (async (op: string, params: Record<string, unknown>) => {
      if (op === "chat.open") {
        return {
          session_id: "s-kami",
          messages: [{ id: "m-1", role: "user", text: "already delivered", ts: (T0 + 50) / 1000 }],
          running: true,
          model: "m",
          provider: "p",
          reasoning: "high",
        };
      }
      return (origReq as (o: string, p: Record<string, unknown>) => Promise<unknown>)(op, params);
    }) as BridgeLike["request"];

    const store2 = createStore(f2.bridge, { now: () => T0 + 5_000, heldQueue: sessionHeldQueueStorage });
    await store2.actions.init();

    expect(heldIds(store2.getState().chats.kami)).toEqual([]);
    expect(userTexts(store2.getState().chats.kami)).toEqual(["already delivered"]);
    expect(readSavedHeldQueues()).toEqual({});
  });

  it("restores queued messages inside a thread (fold:<bot>:<thread>) across reload", async () => {
    const ss = stubSessionStorage();
    cleanup = ss.restore;

    const makeThreadBridge = (running: boolean) => {
      const f = fake();
      const orig = f.bridge.request;
      f.bridge.request = (async (op: string, params: Record<string, unknown>) => {
        if (op === "thread.list") {
          return { threads: [{ thread: "t-1", title: "Work", last: T0 / 1000, running }] };
        }
        if (op === "thread.open") {
          return { thread: "t-1", messages: [], running, model: "m", provider: "p", reasoning: "high" };
        }
        return (orig as (o: string, p: Record<string, unknown>) => Promise<unknown>)(op, params);
      }) as BridgeLike["request"];
      return f;
    };

    const f1 = makeThreadBridge(true);
    f1.setSteer("rejected");
    const store1 = createStore(f1.bridge, { now: () => T0, heldQueue: sessionHeldQueueStorage });
    await store1.actions.init();
    await store1.actions.loadThreads("kami");
    await store1.actions.openThread("kami", "t-1");
    await store1.actions.threadSend("kami", "t-1", "thread follow-up");
    await tick();

    expect(readSavedHeldQueues()["fold:kami:t-1"]?.map((x) => x.text)).toEqual(["thread follow-up"]);

    // Reload while thread is still running: loadThreads automatically restores the thread queue
    const f2 = makeThreadBridge(true);
    const store2 = createStore(f2.bridge, { now: () => T0 + 5_000, heldQueue: sessionHeldQueueStorage });
    await store2.actions.init();
    for (let i = 0; i < 4; i++) await tick();

    const tc = store2.getState().chats["fold:kami:t-1"];
    expect(tc).toBeDefined();
    expect(heldIds(tc)).toHaveLength(1);
    expect(userTexts(tc)).toEqual(["thread follow-up"]);

    f2.emit({ event: "turn.end", bot: "kami", session: "t-1", outcome: "done" });
    await tick();
    await tick();
    expect(f2.calls.filter((c) => c.op === "chat.send" && c.params.session === "t-1").map((c) => c.params.text)).toEqual(["thread follow-up"]);
    expect(readSavedHeldQueues()).toEqual({});
  });

  it("a file-bearing held item keeps only its files' names across reload: the row comes back unsent, saying so", async () => {
    const ss = stubSessionStorage();
    cleanup = ss.restore;

    const { a, chat } = await busyPersisted();
    // a message the app holds (its steer refused) waits ahead, so the picture behind it is held by the app too
    await a.send("first");
    await tick();
    await a.sendWithFiles("wiper photo", [{ name: "wiper.png", size: 10, kind: "image", attach: "image", url: "blob:w", read: async () => "AA==" }]);
    expect(heldIds(chat())).toHaveLength(2);
    // no bytes and no blob URL are saved: only what the bubble needs to say what was lost
    expect(readSavedHeldQueues().kami[1]).toEqual(expect.objectContaining({ text: "wiper photo", files: [{ name: "wiper.png", size: 10, kind: "image" }] }));

    // reload while the turn still runs
    const f2 = fake();
    f2.setRunning(true);
    let clock = T0 + 5_000;
    const store2 = createStore(f2.bridge, { now: () => (clock += 10), heldQueue: sessionHeldQueueStorage });
    await store2.actions.init();
    const row = store2.getState().chats.kami.items.find((i) => i.kind === "user" && i.text === "wiper photo");
    // never silently text-only: the file row stays (no picture: its bytes are gone) and it says why it was not sent
    expect(row).toMatchObject({ files: [{ name: "wiper.png", size: 10, kind: "image", url: null }], error: "files were not kept across the reload, attach them again" });
    expect(row).not.toHaveProperty("held");
    // and it is never sent without its picture, not even after the turn (the text held ahead of it goes)
    await turn(f2);
    expect(f2.sends()).toEqual(["first"]);
    expect(readSavedHeldQueues()).toEqual({});
  });

  it("the words of a held item with files stay in the box after reload (heldDrafts is not stripped of them)", () => {
    const saved = { kami: [{ text: "wiper photo", wire: "wiper photo", tsMs: T0, files: [{ name: "w.png", size: 1, kind: "image" as const }] }] };
    expect(stripSavedHeldFromDrafts({ kami: "wiper photo" }, saved)).toEqual({ kami: "wiper photo" });
  });

  it("does not falsely dedupe a legitimate repeated message queued after an identical prompt started the turn", async () => {
    const ss = stubSessionStorage();
    cleanup = ss.restore;

    const f1 = fake();
    f1.setSteer("rejected");
    const orig1 = f1.bridge.request;
    f1.bridge.request = (async (op: string, params: Record<string, unknown>) => {
      if (op === "chat.open") {
        return {
          session_id: "s-kami",
          messages: [{ id: "m-turn1", role: "user", text: "continue", ts: T0 / 1000 }],
          running: true,
          model: "m",
          provider: "p",
          reasoning: "high",
        };
      }
      return (orig1 as (o: string, p: Record<string, unknown>) => Promise<unknown>)(op, params);
    }) as BridgeLike["request"];

    // User queues "continue" 10 seconds after Turn 1's identical "continue" prompt
    const store1 = createStore(f1.bridge, { now: () => T0 + 10_000, heldQueue: sessionHeldQueueStorage });
    await store1.actions.init();
    await store1.actions.send("continue");
    await tick();
    expect(readSavedHeldQueues().kami?.[0]).toMatchObject({ text: "continue", afterId: "m-turn1" });

    // Reload while Turn 1 is still running: queued "continue" MUST survive (not deduped against m-turn1)
    const f2 = fake();
    const orig2 = f2.bridge.request;
    f2.bridge.request = (async (op: string, params: Record<string, unknown>) => {
      if (op === "chat.open") {
        return {
          session_id: "s-kami",
          messages: [{ id: "m-turn1", role: "user", text: "continue", ts: T0 / 1000 }],
          running: true,
          model: "m",
          provider: "p",
          reasoning: "high",
        };
      }
      return (orig2 as (o: string, p: Record<string, unknown>) => Promise<unknown>)(op, params);
    }) as BridgeLike["request"];

    const store2 = createStore(f2.bridge, { now: () => T0 + 15_000, heldQueue: sessionHeldQueueStorage });
    await store2.actions.init();

    const chat2 = store2.getState().chats.kami;
    expect(heldIds(chat2)).toHaveLength(1);
    expect(userTexts(chat2)).toEqual(["continue", "continue"]);
    await turn(f2);
    expect(f2.sends()).toEqual(["continue"]);
  });

  it("batch-restores multi-item queues atomically without transiently wiping sessionStorage mid-restore", async () => {
    const ss = stubSessionStorage();
    cleanup = ss.restore;

    const { a } = await busyPersisted();
    await a.send("A");
    await a.send("B");

    const writes: Record<string, unknown>[] = [];
    const tracked = {
      read: sessionHeldQueueStorage.read,
      save: (next: Record<string, { text: string }[]>) => {
        writes.push(Object.fromEntries(Object.entries(next).map(([k, v]) => [k, v.map((x) => x.text)])));
        sessionHeldQueueStorage.save(next as Parameters<typeof sessionHeldQueueStorage.save>[0]);
      },
    };

    const f2 = fake();
    f2.setRunning(false);
    const store2 = createStore(f2.bridge, { now: () => T0 + 5_000, heldQueue: tracked });
    await store2.actions.init();
    await tick();

    // First item A is taken and sent, while B remains saved — sessionStorage was NEVER transiently empty!
    expect(writes).toEqual([{ kami: ["B"] }]);
    expect(f2.sends()).toEqual(["A"]);
  });

  it("prunes orphaned saved queues for removed bots and archived threads, and opens offline non-selected bots with saved queues", async () => {
    const ss = stubSessionStorage();
    cleanup = ss.restore;

    ss.storage.setItem(
      HELD_QUEUE_KEY,
      JSON.stringify({
        ghost: [{ text: "orphan bot", wire: "orphan bot", tsMs: T0 }],
        "fold:kami:gone-thread": [{ text: "orphan thread", wire: "orphan thread", tsMs: T0 }],
        friren: [{ text: "for offline friren", wire: "for offline friren", tsMs: T0 }],
      }),
    );

    const f = fake();
    const orig = f.bridge.request;
    f.bridge.request = (async (op: string, params: Record<string, unknown>) => {
      if (op === "bots.list") {
        return {
          bots: [
            { name: "kami", display_name: "kami", is_default: true, model: "m", provider: "p", description: "", status: "online", running: false },
            { name: "friren", display_name: "friren", is_default: false, model: "m", provider: "p", description: "", status: "offline", running: false },
          ],
        };
      }
      if (op === "thread.list") {
        return { threads: [{ thread: "live-thread", title: "Live", last: T0 / 1000, running: false }] };
      }
      if (op === "chat.open" && params.bot === "friren") {
        return { session_id: "s-friren", messages: [], running: true, model: "m", provider: "p", reasoning: "high" };
      }
      return (orig as (o: string, p: Record<string, unknown>) => Promise<unknown>)(op, params);
    }) as BridgeLike["request"];

    const store = createStore(f.bridge, { now: () => T0 + 5_000, heldQueue: sessionHeldQueueStorage });
    await store.actions.init();
    await store.actions.loadThreads("kami");

    // ghost and fold:kami:gone-thread were pruned; offline friren was opened and its queue restored
    expect(Object.keys(readSavedHeldQueues())).toEqual(["friren"]);
    expect(heldIds(store.getState().chats.friren)).toHaveLength(1);
    expect(userTexts(store.getState().chats.friren)).toEqual(["for offline friren"]);
  });

  it("stripSavedHeldFromDrafts removes restored queue items (including mixed file+text queues) without stripping partial substrings", () => {
    const saved = {
      kami: [
        { text: "queued 1", wire: "queued 1", tsMs: T0 },
        { text: "queued 2", wire: "queued 2", tsMs: T0 + 1 },
      ],
      "fold:kami:t-1": [{ text: "only queued", wire: "only queued", tsMs: T0 }],
      mixed: [{ text: "text queued", wire: "text queued", tsMs: T0 }],
      partial: [{ text: "foo", wire: "foo", tsMs: T0 }],
    };
    expect(
      stripSavedHeldFromDrafts(
        {
          kami: "queued 1\nqueued 2\nstill typing",
          "fold:kami:t-1": "only queued",
          mixed: "file caption\ntext queued\nstill typing",
          partial: "foobar",
          friren: "unrelated draft",
        },
        saved,
      ),
    ).toEqual({
      kami: "still typing",
      mixed: "file caption\nstill typing",
      partial: "foobar",
      friren: "unrelated draft",
    });
    // Empty sessionStorage (full quit & reopen) keeps drafts intact
    expect(stripSavedHeldFromDrafts({ kami: "queued 1" }, {})).toEqual({ kami: "queued 1" });
  });
});

describe("Bot Chat message reply", () => {
  const target = { id: "11", stamp: "a".repeat(64), request: crypto.randomUUID() };
  it("queues A during B, never steers on Send now and retries only in A's bot", async () => {
    const { f, a, chat } = await busy();
    const plain = f.bridge.request;
    f.bridge.request = (async (op: string, params: Record<string, unknown>) => {
      if (op === "chat.send") throw new Error("refused");
      return plain(op as never, params as never);
    }) as typeof plain;
    f.emit({ event: "message", bot: "kami", text: "A", id: target.id, reply_stamp: target.stamp });
    a.targetReply("kami", target);
    a.sendReply("kami", target, "yes", []);
    const [id] = heldIds(chat());
    await a.queueSteer(id, "kami");
    expect(f.count("chat.steer")).toBe(0);
    expect(chat().target).toBeUndefined();
    await a.selectBot("friren");
    await turn(f);
    expect(chat().items.find(i => i.id === id)).toMatchObject({ error: expect.stringContaining("refused"), target });
    f.bridge.request = plain;
    await a.retryMessage("kami", id);
    await tick();
    await a.retryMessage("kami", id);
    expect(f.calls.filter(c => c.op === "chat.send").map(c => c.params)).toEqual([
      expect.objectContaining({ bot: "kami", text: "yes", message_reply: target, queued: true }),
    ]);
    expect(f.sends("friren")).toEqual([]);
  });
  it("edits the pair without overwriting a later draft", async () => {
    const { f, a, chat, store } = await busy();
    f.emit({ event: "message", bot: "kami", text: "A", id: target.id, reply_stamp: target.stamp });
    a.targetReply("kami", target);
    a.sendReply("kami", target, "answer", []);
    const [id] = heldIds(chat());
    setDraft("kami", "new");
    a.queueEdit(id);
    expect(heldIds(chat())).toEqual([id]);
    setDraft("kami", "");
    a.queueEdit(id);
    expect(chat().target).toMatchObject({ id: target.id, stamp: target.stamp });
    expect(store.getState().ui.draft?.text).toBe("answer");
    expect(heldIds(chat())).toEqual([]);
  });

  it("clears reply target on chat.reset and does not double mr.invalid on client validation failure", async () => {
    const { f, a, chat } = await busy();
    f.emit({ event: "message", bot: "kami", text: "A", id: target.id, reply_stamp: target.stamp });
    a.targetReply("kami", target);
    expect(chat().target).toEqual(target);
    f.emit({ event: "chat.reset", bot: "kami", target_session_id: "new-stored" });
    expect(chat().target).toBeUndefined();

    // Queue a reply targeting a non-existent answer so sendHeld throws tr("mr.invalid") once.
    const missing = { id: "999", stamp: "b".repeat(64), request: crypto.randomUUID() };
    a.targetReply("kami", missing);
    a.sendReply("kami", missing, "still there?", []);
    await tick();
    const failed = chat().items.find((i) => i.kind === "user" && i.target?.request === missing.request);
    expect(failed?.kind === "user" ? failed.error : "").toBe("Select the answer again or remove the reply.");
  });

  it("still allows editing a plain queued message when a reply target is set", async () => {
    const { f, a, chat, store } = await busy();
    f.emit({ event: "message", bot: "kami", text: "A", id: target.id, reply_stamp: target.stamp });
    await a.send("plain queued");
    const [plainId] = heldIds(chat());
    a.targetReply("kami", target);
    a.queueEdit(plainId, "kami");
    expect(heldIds(chat())).toEqual([]);
    expect(store.getState().ui.draft?.text).toBe("plain queued");
  });
});
