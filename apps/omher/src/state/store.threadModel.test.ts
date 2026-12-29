// A thread's own model: it starts on its bot's model (thread.create / thread.open say which) and a pick in the
// thread's composer changes that thread only (chat.set_model with its `session`). The bot's row, its main chat, the
// main chat's picker state (`models[bot]`) and the bot's other threads keep theirs.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import ModelPicker from "../chat/model/ModelPicker.slot";
import { createStore, initialState, reduce, type Action, type AppState, type BridgeLike } from "./store";
import { threadKey } from "../threads/types";
import type { BridgeEvent, ModelOptions } from "../lib/protocol";
import type { BridgeStatus } from "../lib/bridge";

// Render the picker body without a DOM portal so the action and its status are observable.
vi.mock("../ui/Popover", () => ({ Popover: ({ children }: { children: React.ReactNode }) => children }));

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

const picker = (s: AppState, thread?: string) => renderToStaticMarkup(createElement(ModelPicker, {
  bot: s.bots.find((b) => b.name === "kami")!, chat: s.chats[thread ? threadKey("kami", thread) : "kami"], thread,
}));

it("describes new thread defaults separately from the current thread's effective effort", () => {
  const s = reduce(seeded(), {
    type: "thread.model",
    bot: "kami",
    thread: TH,
    current: { ...OPTIONS.current, reasoning: "ultra", reasoning_wire: "max" },
  });
  const html = picker(s, TH);
  expect(html).toContain('data-testid="reasoning-label">max</span>');
  expect(html).toContain('aria-description="New threads can use the Bot Chat model. Reasoning starts from the profile setting, not the Bot Chat override."');
  expect(picker(s)).not.toContain("New threads");
});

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

function fake(setModel: (params: Record<string, unknown>) => unknown, getOptions = () => OPTIONS) {
  let statusH: ((s: BridgeStatus) => void) | null = null;
  let eventH: ((ev: BridgeEvent) => void) | null = null;
  const calls: { op: string; params: Record<string, unknown> }[] = [];
  const bridge: BridgeLike = {
    connect: async () => statusH?.("open"),
    onAny: (h) => ((eventH = h), () => {}),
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
          return getOptions();
        case "thread.remove":
          return { thread: TH, archived: true };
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
  return {
    bridge,
    ops: (op: string) => calls.filter((c) => c.op === op).map((c) => c.params),
    status: (s: BridgeStatus) => statusH?.(s),
    emit: (ev: BridgeEvent) => eventH?.(ev),
  };
}

describe("deferred model decisions", () => {
  const target = { model: "gpt-6-sol", provider: "openai-codex" };
  const queued = (id: string) => ({
    ...OPTIONS.current, reasoning_levels: COMPAT, status: "deferred" as const,
    request_id: id, target_model: target.model, target_provider: target.provider,
  });
  const applied = (id: string) => ({
    ...queued(id), ...target, bot: "kami", event: "model.outcome" as const, status: "applied" as const, reasoning_levels: CODEX,
  });
  it.each([undefined, TH])("keeps a pending pick and its decision in the originating chat (%s)", async (session) => {
    const f = fake(() => queued("mine"));
    const store = createStore(f.bridge);
    await store.actions.init();
    await store.actions.openThread("kami", TH);
    const key = session ? threadKey("kami", session) : "kami";
    const other = session ? undefined : TH;
    const chat = () => store.getState().chats[key]!;
    f.emit({ event: "turn.start", bot: "kami", session });
    if (session) await store.actions.threadSetModel("kami", session, target);
    else await store.actions.setModel(target);
    expect(chat().model).toBe(OPTIONS.current.model);
    expect(picker(store.getState(), session)).toContain("Pending");
    expect(picker(store.getState(), session)).toContain("GPT-6 Sol");
    expect(picker(store.getState(), other)).not.toContain("model-decision");

    f.emit({ ...applied("mine"), session: other });
    f.emit({ ...applied("stale"), session });
    f.emit({ ...applied("mine"), target_model: "another", session });
    f.emit({ ...applied("mine"), target_provider: "another", session });
    f.emit({ event: "turn.end", bot: "kami", session, outcome: "done" });
    await store.actions.loadModels("kami");
    expect(chat().modelDecision?.status).toBe("deferred");

    const status = session ? "confirmation_required" : "refused";
    const message = session ? "Confirm the new cost" : "Model unavailable";
    f.emit({ ...queued("mine"), event: "model.outcome", bot: "kami", session, status, message, provider: "", reasoning_levels: CODEX });
    await store.actions.loadModels("kami");
    expect(chat()).toMatchObject({
      model: OPTIONS.current.model, provider: OPTIONS.current.provider, modelDecision: { status, message },
    });
    expect(session ? chat().reasoningLevels : store.getState().models.kami!.reasoning_levels).toEqual(COMPAT);
    expect(picker(store.getState(), session)).toContain(session ? "Confirm in Hermes" : "Refused");
    expect(picker(store.getState(), session)).toContain(message);
    expect(picker(store.getState(), other)).not.toContain("model-decision");
    expect(store.getState().lastError).toBeNull();
    f.emit({ ...applied("mine"), session });
    expect(chat().model).toBe(OPTIONS.current.model);
    expect(f.ops("chat.set_model")).toEqual([{ bot: "kami", ...(session ? { session } : {}), ...target }]);
  });

  it("ignores a superseded pick of the same target and a stale chat read after the actual route arrives", async () => {
    let seq = 0;
    const f = fake(() => queued(String(++seq)));
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    await store.actions.openThread("kami", TH);
    await store.actions.setModel(target);
    await store.actions.setModel(target);
    f.emit(applied("1"));
    expect(store.getState().chats.kami!.modelDecision?.request_id).toBe("2");
    f.emit({ ...applied("2"), model: "actual-route" });
    store.dispatch({ type: "chat.opened", bot: "kami", now: T0 + 1, since: T0 - 1,
      res: opened(OPTIONS.current.model, OPTIONS.current.provider, { session_id: "s-kami" }) } as Action);
    const s = store.getState();
    expect(s.chats.kami!.model).toBe("actual-route");
    expect(s.models.kami).toMatchObject({ current: { model: "actual-route" }, reasoning_levels: CODEX });
    expect(s.chats[threadKey("kami", TH)]!.model).toBe(OPTIONS.current.model);
    expect(picker(s)).not.toContain("model-decision");
    expect(f.ops("chat.set_model")).toHaveLength(2);
  });

  it("keeps a deferred decision that overtook a catalog refresh and still takes the new provider list", async () => {
    let catalog = OPTIONS;
    const f = fake(() => queued("mine"), () => catalog);
    const store = createStore(f.bridge);
    await store.actions.init();
    await store.actions.setModel(target);
    const providers = [...OPTIONS.providers, { slug: "new", name: "New provider", models: ["available"] }];
    catalog = { ...OPTIONS, providers };
    const refresh = store.actions.loadModels("kami");
    f.emit(applied("mine"));
    await refresh;
    expect(store.getState().models.kami).toMatchObject({ current: target, reasoning_levels: CODEX, providers });

    // A read started after the decision is authoritative again.
    await store.actions.loadModels("kami");
    expect(store.getState().models.kami).toEqual(catalog);
  });

  it("keeps the queued model across a reasoning-only edit and its refusal preserves that edit", async () => {
    const f = fake((params) => params.model ? queued("mine") : { ...OPTIONS.current, reasoning: "low", reasoning_wire: "low" });
    const store = createStore(f.bridge);
    await store.actions.init();
    await store.actions.setModel(target);
    await store.actions.setModel({ reasoning: "low" });
    expect(store.getState().chats.kami!.modelDecision?.request_id).toBe("mine");
    f.emit({
      event: "model.outcome", bot: "kami", request_id: "mine", status: "refused",
      target_model: target.model, target_provider: target.provider, model: "", provider: "", reasoning_levels: [],
    });
    expect(store.getState().chats.kami).toMatchObject({
      model: OPTIONS.current.model, provider: OPTIONS.current.provider, reasoning: "low", reasoningWire: "low",
      modelDecision: { status: "refused" },
    });
    expect(f.ops("chat.set_model")).toHaveLength(2);
  });

  it("matches an early decision before the deferred reply without replaying the request", async () => {
    let finish!: (v: unknown) => void;
    const f = fake(() => new Promise((resolve) => { finish = resolve; }));
    const store = createStore(f.bridge);
    await store.actions.init();
    await store.actions.openThread("kami", TH);
    const pending = store.actions.threadSetModel("kami", TH, target);
    f.emit({ ...applied("mine"), session: TH });
    f.emit({ ...applied("stale"), session: TH, status: "refused" });
    finish(queued("mine"));
    await pending;
    const s = store.getState();
    expect(s.chats[threadKey("kami", TH)]).toMatchObject({ ...target, reasoningLevels: CODEX });
    expect(s.chats.kami!.model).toBe(OPTIONS.current.model);
    expect(picker(s, TH)).not.toContain("model-decision");
    expect(f.ops("chat.set_model")).toHaveLength(1);
  });

  it("does not reopen a removed thread when its model request returns", async () => {
    let finish!: (v: unknown) => void;
    const f = fake(() => new Promise((resolve) => { finish = resolve; }));
    const store = createStore(f.bridge);
    await store.actions.init();
    await store.actions.openThread("kami", TH);
    const pending = store.actions.threadSetModel("kami", TH, target);
    await store.actions.removeThread("kami", TH);
    finish(queued("mine"));
    await pending;
    expect(store.getState().chats[threadKey("kami", TH)]).toBeUndefined();
    f.emit({ ...applied("mine"), session: TH });
    expect(store.getState().chats[threadKey("kami", TH)]).toBeUndefined();
  });

  it.each(["restart", "disconnect", "reset"])("drops a late decision after %s", async (boundary) => {
    const f = fake(() => queued("mine"));
    const store = createStore(f.bridge);
    await store.actions.init();
    await store.actions.setModel(target);
    if (boundary === "restart") f.emit({ event: "bot.restarted", bot: "kami", ok: true } as BridgeEvent);
    else if (boundary === "disconnect") f.status("closed");
    else f.emit({ event: "chat.reset", bot: "kami" });
    f.emit(applied("mine"));
    expect(store.getState().chats.kami!.modelDecision).toBeUndefined();
    expect(store.getState().chats.kami!.model).toBe(OPTIONS.current.model);
  });
});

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

  it.each(["main", "thread"])("restores the confirmed intermediate pick when the next %s pick fails", async (route) => {
    const waiters: Array<{ resolve: (v: unknown) => void; reject: (e: Error) => void }> = [];
    const f = fake(() => new Promise((resolve, reject) => waiters.push({ resolve, reject })));
    const store = createStore(f.bridge);
    await store.actions.init();
    await store.actions.openThread("kami", TH);
    const isMain = route === "main";
    const key = isMain ? "kami" : threadKey("kami", TH);
    const pick = (model: string, provider: string) =>
      isMain ? store.actions.setModel({ model, provider }, "kami") : store.actions.threadSetModel("kami", TH, { model, provider });
    const first = pick("gpt-6-sol", "openai-codex");
    const second = pick("claude-sonnet-5-5", "claude-proxy");
    expect(store.getState().chats[key]!.model).toBe("claude-sonnet-5-5");
    const confirmed = { model: "gpt-6-sol", provider: "openai-codex", reasoning: "max", reasoning_wire: "xhigh" };
    waiters.shift()!.resolve({ ...confirmed, reasoning_levels: CODEX });
    await first;
    expect(store.getState().chats[key]!.model).toBe("claude-sonnet-5-5");
    waiters.shift()!.reject(new Error("second refused"));
    await second;
    const s = store.getState();
    expect(s.chats[key]).toMatchObject({ model: confirmed.model, provider: confirmed.provider, reasoning: "max", reasoningWire: "xhigh" });
    expect(s.lastError).toContain("second refused");
    if (isMain) {
      expect(s.models.kami).toMatchObject({ current: confirmed, reasoning_levels: CODEX });
      expect(s.bots.find((b) => b.name === "kami")!.model).toBe(confirmed.model);
      expect(s.chats[threadKey("kami", TH)]!.model).toBe("claude-opus-5-5");
    } else {
      expect(s.chats[key]!.reasoningLevels).toEqual(CODEX);
      expect(s.models.kami).toEqual(OPTIONS);
      expect(s.chats.kami!.model).toBe("claude-opus-5-5");
    }
  });

  it("keeps routes independent and waits for the latest pick before sending a prompt", async () => {
    const waiters: Array<{ resolve: (v: unknown) => void; reject: (e: Error) => void }> = [];
    const f = fake(() => new Promise((resolve, reject) => waiters.push({ resolve, reject })));
    const store = createStore(f.bridge);
    await store.actions.init();
    await store.actions.openThread("kami", TH);
    const first = store.actions.setModel({ model: "claude-sonnet-5-5", provider: "claude-proxy" });
    const second = store.actions.setModel({ model: "gpt-6-sol", provider: "openai-codex" });
    const thread = store.actions.threadSetModel("kami", TH, { reasoning: "low" });
    const mainSend = store.actions.send("after both picks");
    const threadSend = store.actions.threadSend("kami", TH, "only on low");
    expect(f.ops("chat.set_model").map((op) => op.session)).toEqual([undefined, TH]);
    expect(f.ops("chat.send")).toEqual([]);
    const [mainPick, threadPick] = waiters;
    threadPick.reject(new Error("low unavailable"));
    await Promise.all([thread, threadSend]);
    expect(f.ops("chat.send")).toEqual([]);
    expect(store.getState().chats[threadKey("kami", TH)]!.items).toContainEqual(
      expect.objectContaining({ kind: "user", text: "only on low", error: "low unavailable" }),
    );
    mainPick.resolve({ ...OPTIONS.current, model: "claude-sonnet-5-5" });
    await first;
    expect(f.ops("chat.send")).toEqual([]);
    expect(f.ops("chat.set_model")).toHaveLength(3);
    waiters[2]!.resolve({ model: "gpt-6-sol", provider: "openai-codex", reasoning: "max", reasoning_levels: CODEX });
    await Promise.all([second, mainSend]);
    expect(f.ops("chat.send")).toEqual([{ bot: "kami", text: "after both picks" }]);
    expect(store.getState().chats.kami!.model).toBe("gpt-6-sol");
  });

  it("does not attach files on the old model while a switch is pending or refused", async () => {
    let refuse!: (e: Error) => void;
    const f = fake(() => new Promise((_resolve, reject) => { refuse = reject; }));
    const store = createStore(f.bridge);
    await store.actions.init();
    const pick = store.actions.setModel({ model: "gpt-6-sol", provider: "openai-codex" });
    const file = { name: "a.txt", size: 3, kind: "file" as const, url: null, attach: "file" as const, read: async () => "QUJD" };
    const send = store.actions.sendWithFiles("check", [file]);
    refuse(new Error("route unavailable"));
    await expect(send).rejects.toThrow("route unavailable");
    await pick;
    expect(f.ops("chat.attach")).toEqual([]);
    expect(f.ops("chat.send")).toEqual([]);
  });

  it.each(["restart", "disconnect"])("discards queued picks and late replies across a %s", async (boundary) => {
    const waiting: Array<(v: unknown) => void> = [];
    const f = fake(() => new Promise((resolve) => waiting.push(resolve)));
    const store = createStore(f.bridge);
    await store.actions.init();
    const first = store.actions.setModel({ model: "gpt-6-sol", provider: "openai-codex" });
    const second = store.actions.setModel({ model: "claude-sonnet-5-5", provider: "claude-proxy" });
    expect(waiting).toHaveLength(1);
    if (boundary === "restart") f.emit({ event: "bot.restarted", bot: "kami", ok: true } as BridgeEvent);
    else {
      f.status("closed");
      f.status("open");
    }
    await new Promise((resolve) => setTimeout(resolve, 0));
    const fresh = store.actions.setModel({ reasoning: "low" });
    expect(waiting).toHaveLength(2);
    waiting[1]!({ ...OPTIONS.current, reasoning: "low", reasoning_wire: "low" });
    await fresh;
    waiting[0]!({ model: "gpt-6-sol", provider: "openai-codex", reasoning: "max" });
    await Promise.all([first, second]);
    expect(f.ops("chat.set_model").map((p) => p.model)).toEqual(["gpt-6-sol", undefined]);
    expect(store.getState().chats.kami).toMatchObject({ model: "claude-opus-5-5", reasoning: "low" });
    expect(store.getState().lastError).toBeNull();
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
    // The second choice is already visible but cannot overtake the first mutation in Hermes.
    expect(waiters).toHaveLength(1);
    waiters.shift()!.reject(new Error("stale refusal"));
    await t1;
    expect(store.getState().chats[key]!.model).toBe("gpt-6-sol");
    waiters.shift()!.resolve({ model: "gpt-6-sol", provider: "openai-codex", reasoning: "high", reasoning_wire: "high", reasoning_levels: CODEX });
    await t2;
    expect(store.getState().chats[key]!.model).toBe("gpt-6-sol");
    expect(store.getState().chats[key]!.reasoningLevels).toEqual(CODEX);
  });
});

describe("Restore Default", () => {
  it("allows retry when a queued reset finishes without an outcome event", async () => {
    const f = fake(() => ({ ...OPTIONS.current, restore: "pending" }));
    const store = createStore(f.bridge);
    await store.actions.init();
    await store.actions.setModel({ restore_default: true });
    const markup = renderToStaticMarkup(createElement(ModelPicker, {
      bot: store.getState().bots[0]!, chat: store.getState().chats.kami,
    }));
    expect(markup).toContain("Restore Default");
    expect(markup).not.toMatch(/data-testid="model-restore-default" disabled/);
    expect(markup).toContain("queued a change");
    expect(store.getState().chats.kami!.modelDecision).toBeUndefined();
  });

  it("never guesses defaults or paints a late restore into the newly opened chat", async () => {
    let finish!: (value: unknown) => void;
    const f = fake(() => new Promise((resolve) => { finish = resolve; }));
    const store = createStore(f.bridge);
    await store.actions.init();
    const pending = store.actions.setModel({ restore_default: true }, "kami");
    await store.actions.openThread("kami", TH);
    const thread = store.getState().chats[threadKey("kami", TH)];
    expect(store.getState().chats.kami!.model).toBe(OPTIONS.current.model);
    finish({ model: "default", provider: "p", reasoning: "", reasoning_wire: "", restore: "inherited" });
    await pending;
    expect(store.getState().chats.kami).toMatchObject({ model: "default", reasoning: "", modelRestore: "inherited" });
    expect(store.getState().chats[threadKey("kami", TH)]).toBe(thread);
  });

  it("discards a late reply when the same chat has been reset", async () => {
    let finish!: (value: unknown) => void;
    const f = fake(() => new Promise((resolve) => { finish = resolve; }));
    const store = createStore(f.bridge);
    await store.actions.init();
    const pending = store.actions.setModel({ restore_default: true }, "kami");
    f.emit({ event: "chat.reset", bot: "kami", target_session_id: "replacement" });
    finish({ ...OPTIONS.current, model: "stale", restore: "inherited" });
    await pending;
    expect(store.getState().chats.kami!.model).toBe(OPTIONS.current.model);
    expect(store.getState().chats.kami!.modelRestore).toBeUndefined();
  });

  it("keeps a failed restore local and unconfirmed", async () => {
    const f = fake(() => { throw new Error("owner unavailable"); });
    const store = createStore(f.bridge);
    await store.actions.init();
    await store.actions.setModel({ restore_default: true });
    expect(store.getState().lastError).toBeNull();
    expect(store.getState().chats.kami).toMatchObject({ model: OPTIONS.current.model, modelRestore: "unconfirmed" });
  });

  it.each([undefined, TH])("keeps the owner's partial readback and warning on just the selected chat (%s)", async (thread) => {
    const f = fake(() => ({ ...OPTIONS.current, model: "owner-default", restore: "partial" }));
    const store = createStore(f.bridge);
    await store.actions.init();
    await store.actions.openThread("kami", TH);
    const key = thread ? threadKey("kami", thread) : "kami";
    const other = thread ? "kami" : threadKey("kami", TH);
    const before = store.getState().chats[other];
    if (thread) await store.actions.threadSetModel("kami", thread, { restore_default: true });
    else await store.actions.setModel({ restore_default: true }, "kami");
    expect(f.ops("chat.set_model")).toEqual([{ bot: "kami", ...(thread && { session: thread }), restore_default: true }]);
    expect(store.getState().chats[key]).toMatchObject({ model: "owner-default", modelRestore: "partial" });
    expect(store.getState().chats[other]).toBe(before);
  });
});
