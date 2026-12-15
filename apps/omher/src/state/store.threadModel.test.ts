// A thread's own model: it starts on its bot's model (thread.create / thread.open say which) and a pick in the
// thread's header changes that thread only (chat.set_model with its `session`). The bot's row, its main chat, the
// main chat's picker state (`models[bot]`) and the bot's other threads keep theirs.
import { describe, expect, it } from "vitest";
import { createStore, initialState, reduce, type Action, type AppState, type BridgeLike } from "./store";
import { threadKey } from "../threads/types";
import type { BridgeEvent, ModelOptions } from "../lib/protocol";
import type { BridgeStatus } from "../lib/bridge";

const T0 = 1_800_000_000_000;
const TH = "th-1";
const OTHER = "th-2";
const COMPAT = ["none", "minimal", "low", "medium", "high", "xhigh", "max"];
const CODEX = ["none", "low", "medium", "high", "xhigh", "max"];
const OPTIONS: ModelOptions = {
  providers: [
    { slug: "claude-proxy", name: "Claude (proxy)", models: ["claude-opus-5-5", "claude-sonnet-5-5"] },
    { slug: "openai-codex", name: "OpenAI Codex", models: ["gpt-6-sol"] },
  ],
  current: { model: "claude-opus-5-5", provider: "claude-proxy", reasoning: "high", reasoning_wire: "high" },
  reasoning_levels: COMPAT,
};
const opened = (model: string, provider: string, extra: Record<string, unknown> = {}) => ({
  session_id: "s",
  messages: [],
  running: false,
  model,
  provider,
  reasoning: "high",
  ...extra,
});

function seeded(): AppState {
  let s = reduce(initialState(), {
    type: "bots",
    bots: [{ name: "kami", display_name: "Kami", is_default: false, model: "claude-opus-5-5", provider: "claude-proxy", description: "", status: "online", running: false }],
  } as Action);
  s = reduce(s, { type: "select", bot: "kami" });
  s = reduce(s, { type: "models", bot: "kami", options: OPTIONS });
  s = reduce(s, { type: "chat.opened", bot: "kami", res: opened("claude-opus-5-5", "claude-proxy", { reasoning_wire: "high" }), now: T0 } as Action);
  for (const th of [TH, OTHER])
    s = reduce(s, {
      type: "chat.opened",
      bot: threadKey("kami", th),
      res: opened("claude-opus-5-5", "claude-proxy", { reasoning_wire: "high", reasoning_levels: COMPAT }),
      now: T0,
    } as Action);
  return s;
}

describe("a thread's own model (reducer)", () => {
  it("thread.open's levels land on the thread's chat; the main chat keeps none of its own", () => {
    const s = seeded();
    expect(s.chats[threadKey("kami", TH)]!.reasoningLevels).toEqual(COMPAT);
    expect(s.chats.kami!.reasoningLevels).toBeUndefined();
  });

  it("a pick changes that thread's chat alone", () => {
    const before = seeded();
    const s = reduce(before, {
      type: "thread.model",
      bot: "kami",
      thread: TH,
      current: { model: "gpt-6-sol", provider: "openai-codex", reasoning: "max", reasoning_wire: "max", reasoning_levels: CODEX },
    });
    const th = s.chats[threadKey("kami", TH)]!;
    expect([th.model, th.provider, th.reasoning, th.reasoningWire]).toEqual(["gpt-6-sol", "openai-codex", "max", "max"]);
    expect(th.reasoningLevels).toEqual(CODEX);
    // the bot's row, its main chat, the main picker's state and the other thread: untouched
    expect(s.bots).toBe(before.bots);
    expect(s.models).toBe(before.models);
    expect(s.chats.kami).toBe(before.chats.kami);
    expect(s.chats[threadKey("kami", OTHER)]).toBe(before.chats[threadKey("kami", OTHER)]);
  });

  it("an answer without levels (an older bridge) keeps the thread's levels only while it stays on its route", () => {
    // a level change on the same model: the route is the same, so its levels still hold
    let s = reduce(seeded(), {
      type: "thread.model",
      bot: "kami",
      thread: TH,
      current: { model: "claude-opus-5-5", provider: "claude-proxy", reasoning: "low" },
    });
    let th = s.chats[threadKey("kami", TH)]!;
    expect([th.model, th.reasoning, th.reasoningWire]).toEqual(["claude-opus-5-5", "low", ""]);
    expect(th.reasoningLevels).toEqual(COMPAT);
    // another model: the old route's levels would offer what this one may not send, so none are kept
    s = reduce(s, {
      type: "thread.model",
      bot: "kami",
      thread: TH,
      current: { model: "gpt-6-sol", provider: "openai-codex", reasoning: "low" },
    });
    th = s.chats[threadKey("kami", TH)]!;
    expect(th.model).toBe("gpt-6-sol");
    expect(th.reasoningLevels).toBeUndefined();
  });

  it("a read that names another model without levels drops the old route's", () => {
    const key = threadKey("kami", TH);
    const same = reduce(seeded(), { type: "chat.opened", bot: key, res: opened("claude-opus-5-5", "claude-proxy"), now: T0 } as Action);
    expect(same.chats[key]!.reasoningLevels).toEqual(COMPAT);
    const moved = reduce(seeded(), { type: "chat.opened", bot: key, res: opened("gpt-6-sol", "openai-codex"), now: T0 } as Action);
    expect(moved.chats[key]!.reasoningLevels).toBeUndefined();
  });

  it("the main chat's pick does not move a thread", () => {
    const before = seeded();
    const s = reduce(before, {
      type: "model.set",
      bot: "kami",
      current: { model: "claude-sonnet-5-5", provider: "claude-proxy", reasoning: "medium", reasoning_wire: "medium" },
    });
    expect(s.chats.kami!.model).toBe("claude-sonnet-5-5");
    expect(s.chats[threadKey("kami", TH)]).toBe(before.chats[threadKey("kami", TH)]);
  });
});

function fake(setModel: (params: Record<string, unknown>) => unknown) {
  let statusH: ((s: BridgeStatus) => void) | null = null;
  const calls: { op: string; params: Record<string, unknown> }[] = [];
  const bridge: BridgeLike = {
    connect: async () => statusH?.("open"),
    onAny: (_h: (ev: BridgeEvent) => void) => () => {},
    onStatus: (h) => ((statusH = h), () => {}),
    request: (async (op: string, params: Record<string, unknown>) => {
      calls.push({ op, params });
      switch (op) {
        case "hello":
          return { bridge: "mock", version: "0", hermes: { home: "/h" } };
        case "bots.list":
          return { bots: [{ name: "kami", display_name: "Kami", is_default: false, model: "claude-opus-5-5", provider: "claude-proxy", description: "", status: "online", running: false }] };
        case "chat.open":
          return opened("claude-opus-5-5", "claude-proxy", { session_id: "s-kami", reasoning_wire: "high" });
        case "models.options":
          return OPTIONS;
        case "thread.list":
          return { threads: [{ thread: TH, title: "one", cwd: "", started_at: 1, running: false, needs: false, message_count: 0 }] };
        case "thread.open":
          return { ...opened("claude-opus-5-5", "claude-proxy", { reasoning_wire: "high", reasoning_levels: COMPAT }), thread: TH, title: "one", cwd: "" };
        case "elsewhere.list":
          return { sessions: [] };
        case "routines.list":
          return { routines: [] };
        case "chat.set_model":
          return setModel(params);
        default:
          return {};
      }
    }) as BridgeLike["request"],
  };
  return { bridge, ops: (op: string) => calls.filter((c) => c.op === op).map((c) => c.params) };
}

describe("a thread's own model (threadSetModel)", () => {
  it("sends chat.set_model with the thread as session and updates only that thread", async () => {
    const f = fake(() => ({ model: "gpt-6-sol", provider: "openai-codex", reasoning: "high", reasoning_wire: "high", reasoning_levels: CODEX }));
    let clock = T0;
    const store = createStore(f.bridge, { now: () => (clock += 10) });
    await store.actions.init();
    await store.actions.openThread("kami", TH);
    const key = threadKey("kami", TH);
    expect(store.getState().chats[key]!.model).toBe("claude-opus-5-5");

    await store.actions.threadSetModel("kami", TH, { model: "gpt-6-sol", provider: "openai-codex" });
    expect(f.ops("chat.set_model")).toEqual([{ bot: "kami", session: TH, model: "gpt-6-sol", provider: "openai-codex" }]);
    const s = store.getState();
    expect([s.chats[key]!.model, s.chats[key]!.provider]).toEqual(["gpt-6-sol", "openai-codex"]);
    expect(s.chats[key]!.reasoningLevels).toEqual(CODEX);
    expect(s.chats.kami!.model).toBe("claude-opus-5-5");
    expect(s.bots.find((b) => b.name === "kami")!.model).toBe("claude-opus-5-5");
    expect(s.models.kami!.current.model).toBe("claude-opus-5-5");
    expect(s.lastError).toBeNull();
  });

  it("a refusal leaves the thread on its model and says why through lastError", async () => {
    const f = fake(() => {
      throw new Error("this model needs a confirmation");
    });
    let clock = T0;
    const store = createStore(f.bridge, { now: () => (clock += 10) });
    await store.actions.init();
    await store.actions.openThread("kami", TH);
    await store.actions.threadSetModel("kami", TH, { model: "gpt-6-sol", provider: "openai-codex" });
    const s = store.getState();
    expect(s.chats[threadKey("kami", TH)]!.model).toBe("claude-opus-5-5");
    expect(s.lastError).toContain("needs a confirmation");
  });

  it("applies optimistically before chat.set_model resolves, rolls back on error, and ignores superseded picks", async () => {
    const waiters: Array<{ resolve: (v: unknown) => void; reject: (e: Error) => void }> = [];
    const f = fake(
      () =>
        new Promise((resolve, reject) => {
          waiters.push({ resolve, reject });
        }),
    );
    let clock = T0;
    const store = createStore(f.bridge, { now: () => (clock += 10) });
    await store.actions.init();
    await store.actions.openThread("kami", TH);
    const key = threadKey("kami", TH);

    // Main chat optimistic update + rollback on failure
    const pFail = store.actions.setModel({ model: "gpt-6-sol", provider: "openai-codex" });
    expect(store.getState().chats.kami!.model).toBe("gpt-6-sol");
    expect(store.getState().models.kami!.current.model).toBe("gpt-6-sol");
    waiters.shift()!.reject(new Error("refused"));
    await pFail;
    expect(store.getState().chats.kami!.model).toBe("claude-opus-5-5");
    expect(store.getState().models.kami!.current.model).toBe("claude-opus-5-5");
    expect(store.getState().lastError).toContain("refused");

    // Rapid thread picks: first fails after second started, second succeeds — first must not clobber second
    const t1 = store.actions.threadSetModel("kami", TH, { model: "claude-sonnet-5-5", provider: "claude-proxy" });
    expect(store.getState().chats[key]!.model).toBe("claude-sonnet-5-5");
    const t2 = store.actions.threadSetModel("kami", TH, { model: "gpt-6-sol", provider: "openai-codex" });
    expect(store.getState().chats[key]!.model).toBe("gpt-6-sol");
    const [w1, w2] = [waiters.shift()!, waiters.shift()!];
    w1.reject(new Error("stale refusal"));
    await t1;
    expect(store.getState().chats[key]!.model).toBe("gpt-6-sol");
    w2.resolve({ model: "gpt-6-sol", provider: "openai-codex", reasoning: "high", reasoning_wire: "high", reasoning_levels: CODEX });
    await t2;
    expect(store.getState().chats[key]!.model).toBe("gpt-6-sol");
    expect(store.getState().chats[key]!.reasoningLevels).toEqual(CODEX);
  });
});
