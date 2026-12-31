import { expect, it } from "vitest";
import type { BridgeStatus } from "../lib/bridge";
import type { BridgeEvent } from "../lib/protocol";
import { DEFAULT_LEAD } from "../layout/layoutConfig";
import { connectedBridge, promptWorkspaceReply } from "./__fixtures__/bridge";
import { approvalModeKey, askingIn, createStore, folderKey, setLeadFocus, type BridgeLike } from "./store";

const settle = () => new Promise<void>(resolve => setTimeout(resolve, 0));

async function fixture(removal?: Promise<void>) {
  let emit!: (event: BridgeEvent) => void;
  let status!: (s: BridgeStatus) => void;
  const opens: string[] = [];
  const answers: (() => void)[] = [];
  const names = ["kami", "away:dev", "kami:dev", "kami:dev:lab"];
  const bridge: BridgeLike = {
    connect: async () => {},
    onStatus: h => { status = h; h("open"); return () => {}; },
    onAny: h => { emit = h; return () => {}; },
    request: (async (op: string, { bot, thread }: { bot: string; thread: string }) => {
      const chat = { session_id: "main", messages: [], running: false, model: "m", provider: "p", reasoning: "" };
      if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
      if (op === "bots.list") return { bots: names.map(name => ({ name, display_name: name, status: "online", running: false,
        ...(name.includes(":") && { host: { kind: "ssh", peer: name.split(":")[0], label: "Peer", host: "peer" } }) })) };
      if (op === "chat.open") return chat;
      if (op === "thread.list") return { threads: [{ thread: "tid", title: "Test", cwd: "", started_at: 1, running: false, needs: false, message_count: 0 }] };
      if (op === "thread.remove") {
        await removal;
        throw new Error("busy");
      }
      if (op === "thread.open") {
        opens.push(bot);
        await new Promise<void>(resolve => answers.push(resolve));
        return { ...chat, thread, session_id: thread };
      }
      if (op === "elsewhere.list") return { sessions: [] };
      if (op === "routines.list") return { routines: [] };
      if (op === "automations.list") return { automations: [] };
      return {};
    }) as BridgeLike["request"],
  };
  const store = createStore(bridge);
  await store.actions.init();
  await settle();
  return { store, emit, status, opens, release: () => answers.shift()!() };
}

it.each(["away:dev", "kami:dev", "kami:dev:lab"])("restarting kami leaves the first open of %s alone", async bot => {
  const { store, emit, opens, release } = await fixture();
  const job = store.actions.openThread(bot, "tid");
  expect(opens).toEqual([bot]);
  emit({ event: "bot.restarted", bot: "kami", ok: true });
  release();
  await job;
  expect(store.getState().chats[folderKey(bot, "tid")]).toMatchObject({ sessionId: "tid", openError: null });
  expect(opens).toEqual([bot]);
});

it("a colon in a local thread id does not transfer its ownership to a known peer", async () => {
  const { store, emit, opens, release } = await fixture();
  await store.actions.loadThreads("kami:dev");
  const job = store.actions.openThread("kami", "dev:tid");
  release();
  await job;
  const scope = () => approvalModeKey(store.getState(), folderKey("kami", "dev:tid"));
  const before = scope();
  expect(before).toBeTruthy();
  emit({ event: "bot.status", bot: "kami:dev", status: "offline", running: false });
  expect(scope()).toBe(before);
  emit({ event: "chat.resync", bot: "kami:dev", session: "tid" });
  expect.soft(scope()).toBe(before);
  expect(opens).toEqual(["kami"]);
  emit({ event: "bot.status", bot: "kami", status: "offline", running: false });
  expect(scope()).toBeNull();
});

it("a socket replacement retires a peer's first open even without a loaded main chat", async () => {
  const { store, status, opens, release } = await fixture();
  const bot = "kami:dev";
  await store.actions.loadThreads(bot);
  expect(store.getState().chats[bot]?.loaded).not.toBe(true);
  const job = store.actions.openThread(bot, "tid");
  expect(opens).toEqual([bot]);
  status("connecting");
  status("open");
  await settle();
  release();
  await job;
  const scope = () => approvalModeKey(store.getState(), folderKey(bot, "tid"));
  expect(scope()).toBeNull();
  expect(opens).toEqual([bot, bot]);
  release();
  await settle();
  expect(scope()).toBeTruthy();
});

it("a shorter bot name cannot invalidate a loaded peer thread or cancel its queued resync", async () => {
  const { store, emit, opens, release } = await fixture();
  const bot = "kami:dev:lab";
  const key = folderKey(bot, "tid");
  await store.actions.loadThreads(bot);
  const job = store.actions.openThread(bot, "tid");
  release();
  await job;
  const scope = () => approvalModeKey(store.getState(), key);
  const before = scope();
  expect(before).toBeTruthy();
  emit({ event: "bot.status", bot: "kami", status: "offline", running: false });
  expect.soft(scope()).toBe(before);
  emit({ event: "chat.resync", bot, session: "tid" });
  emit({ event: "chat.resync", bot, session: "tid" });
  expect(opens).toEqual([bot, bot]);
  emit({ event: "bot.restarted", bot: "kami:dev", ok: true });
  release();
  await settle();
  expect(opens).toEqual([bot, bot, bot]);
  release();
  await settle();
  expect(scope()).toBeTruthy();
  emit({ event: "bot.status", bot, status: "offline", running: false });
  expect(scope()).toBeNull();
});

it("a refused archive keeps the question but retires the previous approval scope until reopen", async () => {
  const { store, emit, opens, release } = await fixture();
  const bot = "kami", thread = "tid", key = folderKey(bot, thread);
  const scope = () => approvalModeKey(store.getState(), key);
  const job = store.actions.openThread(bot, thread);
  release();
  await job;
  emit({ event: "approval.request", bot, session: thread, request_id: "pending", title: "Run", command: "pwd", choices: ["once", "deny"] });
  expect(askingIn(store.getState(), key)).toBe(true);
  const before = scope();
  expect(before).toBeTruthy();
  const remove = store.actions.removeThread(bot, thread);
  expect.soft(scope()).toBeNull();
  await expect(remove).rejects.toThrow("busy");
  expect(opens).toEqual([bot, bot]);
  expect.soft(scope()).toBeNull();
  release();
  await settle();
  expect(askingIn(store.getState(), key)).toBe(true);
  expect(scope()).toBeTruthy();
  expect(scope()).not.toBe(before);
  const write = { bot, session: thread, thread: true, conversation: "old", yolo: true } as const;
  await expect(store.actions.approvalMode(write, before!)).rejects.toThrow();
});

it("a resync during archive cannot take the place of the reopen after refusal", async () => {
  const { store, emit, opens, release } = await fixture();
  const bot = "kami", thread = "tid", key = folderKey(bot, thread);
  const job = store.actions.openThread(bot, thread);
  release();
  await job;
  emit({ event: "approval.request", bot, session: thread, request_id: "pending", title: "Run", command: "pwd", choices: ["once", "deny"] });
  const remove = store.actions.removeThread(bot, thread);
  emit({ event: "chat.resync", bot, session: thread });
  expect(opens).toEqual([bot]);
  await expect(remove).rejects.toThrow("busy");
  expect(opens).toEqual([bot, bot]);
  release();
  await settle();
  expect(approvalModeKey(store.getState(), key)).toBeTruthy();
});

it.each(["before", "after"])("an inactive thread ignores a stale open answered %s archive refusal", async timing => {
  let refuse!: () => void;
  const { store, emit, opens, release } = await fixture(new Promise<void>(resolve => { refuse = resolve; }));
  const bot = "kami", thread = "tid", key = folderKey(bot, thread);
  const scope = () => approvalModeKey(store.getState(), key);
  const peek = store.actions.peekThread(bot, thread);
  release();
  await peek;
  const before = scope();
  expect(before).toBeTruthy();
  expect(store.getState().ui.thread).toBeNull();
  emit({ event: "approval.request", bot, session: thread, request_id: "pending", title: "Run", command: "pwd", choices: ["once", "deny"] });
  emit({ event: "chat.resync", bot, session: thread });
  expect(opens).toEqual([bot, bot]);
  const remove = store.actions.removeThread(bot, thread);
  if (timing === "before") {
    release();
    await settle();
    expect(scope()).toBeNull();
  }
  refuse();
  await expect(remove).rejects.toThrow("busy");
  expect(scope()).toBeNull();
  const selected = store.actions.openThread(bot, thread);
  if (timing === "after") {
    release();
    await settle();
    expect(scope()).toBeNull();
  }
  expect(opens).toEqual([bot, bot, bot]);
  release();
  await selected;
  expect(askingIn(store.getState(), key)).toBe(true);
  expect(scope()).toBeTruthy();
  expect(scope()).not.toBe(before);
});

it("forgetting a chat without a question cannot recycle its approval key on archive refusal", async () => {
  const { store, opens, release } = await fixture();
  const bot = "kami", thread = "tid", key = folderKey(bot, thread);
  const scope = () => approvalModeKey(store.getState(), key);
  const job = store.actions.openThread(bot, thread);
  release();
  await job;
  const before = scope();
  expect(before).toBeTruthy();
  const stale = store.actions.discardLost(bot, thread);
  await settle();
  expect(opens).toEqual([bot, bot]);
  await expect(store.actions.removeThread(bot, thread)).rejects.toThrow("busy");
  release();
  await stale;
  expect.soft(scope()).toBeNull();
  release();
  await settle();
  expect(scope()).toBeTruthy();
  expect(scope()).not.toBe(before);
});

it("a refused archive of an unopened row does not load it", async () => {
  const { store, opens } = await fixture();
  await expect(store.actions.removeThread("kami", "tid")).rejects.toThrow("busy");
  expect(opens).toEqual([]);
  expect(store.getState().chats[folderKey("kami", "tid")]).toBeUndefined();
});

async function resetFixture(target: string) {
  const bot = "kami", thread = "tid";
  const chat = { session_id: "main", messages: [], running: false, model: "m", provider: "p", reasoning: "" };
  const calls: [string, unknown][] = [];
  const pending: ((result: "lost" | "old" | "fresh") => void)[] = [];
  let hold = false;
  const { bridge, emit } = connectedBridge({
    request: (async (op: string, params: { thread?: string }) => {
      if (hold) calls.push([op, params]);
      if (op === "thread.list") return { threads: [{ thread, title: "Test", cwd: "", started_at: 1, running: false, needs: false, message_count: 0 }] };
      if (op !== "chat.open" && op !== "thread.open") return promptWorkspaceReply(op);
      const result = params.thread ? { ...chat, thread, session_id: thread } : chat;
      if (!hold) return result;
      return new Promise<unknown>((resolve, reject) => pending.push(answer => {
        if (answer === "lost") reject({ code: "lost", message: "Interrupted by reset" });
        else if (answer === "old") resolve({ ...result, running: true, messages: [{ id: "old", role: "assistant", text: "obsolete", ts: 1 }] });
        else resolve(result);
      }));
    }) as BridgeLike["request"],
  });
  const store = createStore(bridge);
  await store.actions.init();
  if (target !== "main") await store.actions.openThread(bot, thread);
  await settle();
  hold = true;
  return { bot, thread, store, emit, calls, pending };
}

for (const target of ["main", "thread", "lead"]) {
  it.each(["lost", "old"] as const)(`reset during ${target} resync ignores a late %s and confirms only the fresh conversation`, async answer => {
    const { bot, thread, store, emit, calls, pending } = await resetFixture(target);
    if (target === "lead") setLeadFocus({ name: bot, prefs: DEFAULT_LEAD, muted: new Set() });
    try {
      const inThread = target === "thread";
      const route = inThread ? { bot, session: thread } : { bot };
      const key = inThread ? folderKey(bot, thread) : bot;
      const other = inThread ? bot : folderKey(bot, thread);
      const scope = (k = key) => approvalModeKey(store.getState(), k);
      const before = scope(), adjacent = scope(other);
      expect(before).toBeTruthy();
      emit({ event: "chat.resync", ...route });
      expect(scope()).toBeNull();
      expect(pending).toHaveLength(1);
      emit({ event: "chat.reset", ...route, target_session_id: "new" });
      emit({ event: "message", ...route, id: "live", text: "after reset" });
      emit({ event: "approval.request", ...route, request_id: "pending", title: "Run", command: "pwd", choices: ["once", "deny"] });
      const check = () => {
        const c = store.getState().chats[key];
        expect(c).toMatchObject({ resetSeq: 1, openError: null, turn: null });
        expect(c.items[0].id).toBe("reset-new");
        expect(c.messages.map(m => m.id)).toEqual(["live"]);
        expect(askingIn(store.getState(), key)).toBe(true);
        expect(scope(other)).toBe(adjacent);
      };
      const [old, fresh] = pending;
      if (answer === "lost") {
        old(answer);
        await settle();
        check();
      }
      expect(scope()).toBeNull();
      expect(pending).toHaveLength(2);
      fresh("fresh");
      await settle();
      const current = scope();
      expect(current).toBeTruthy();
      expect(current).not.toBe(before);
      if (answer === "old") {
        old(answer);
        await settle();
      }
      check();
      expect(scope()).toBe(current);
      const params = inThread ? { bot, session: thread, thread: true as const } : { bot, session: "main" };
      await expect(store.actions.approvalMode({ ...params, yolo: true, conversation: "stale" }, before!)).rejects.toThrow();
      await store.actions.approvalMode(params, current!);
      expect(calls).toEqual([
        inThread ? ["thread.open", { bot, thread }] : ["chat.open", { bot }],
        inThread ? ["thread.open", { bot, thread }] : ["chat.open", { bot, existing_only: true }],
        ...(inThread ? [["projects.list", { bot }], ["thread.list", { bot }]] : []),
        ["chat.approval_mode", params],
      ]);
    } finally {
      if (target === "lead") setLeadFocus(null);
    }
  });
}

it.each(["main", "thread", "archived"])("a reset cancels queued resyncs without reopening a background or removed chat (%s)", async target => {
  const { bot, thread, store, emit, pending } = await resetFixture("thread");
  const route = target === "main" ? { bot } : { bot, session: thread };
  const key = target === "main" ? bot : folderKey(bot, thread);
  if (target === "thread") await store.actions.openThread(bot, null);
  emit({ event: "chat.resync", ...route });
  emit({ event: "chat.resync", ...route });
  expect(pending).toHaveLength(1);
  if (target === "archived") emit({ event: "thread.removed", bot, thread } as never);
  emit({ event: "chat.reset", ...route, target_session_id: "new" });
  pending[0]("old");
  await settle();
  expect(pending).toHaveLength(1);
  if (target === "archived") return expect(store.getState().chats[key]).toBeUndefined();
  expect(store.getState().chats[key]).toMatchObject({ resetSeq: 1, messages: [], turn: null });
  const selected = store.actions.openThread(bot, target === "main" ? null : thread);
  expect(pending).toHaveLength(2);
  pending[1]("fresh");
  await selected;
  expect(approvalModeKey(store.getState(), key)).toBeTruthy();
});

it("a reset alone refreshes approval without reopening either chat", async () => {
  const { bot, thread, store, emit, pending } = await resetFixture("thread");
  for (const session of [thread, undefined]) {
    const key = session ? folderKey(bot, session) : bot;
    const before = approvalModeKey(store.getState(), key);
    emit({ event: "chat.reset", bot, session, target_session_id: "new" });
    const after = approvalModeKey(store.getState(), key);
    expect(after).toBeTruthy();
    expect(after).not.toBe(before);
  }
  await settle();
  expect(pending).toHaveLength(0);
});

for (const target of ["main", "thread"]) {
  it.each(["old", "lost"] as const)(`${target} recovers on return before reselection despite a late %s`, async answer => {
    const { bot, thread, store, emit, calls, pending } = await resetFixture(target);
    const main = target === "main";
    const route = main ? { bot } : { bot, session: thread };
    const scope = () => approvalModeKey(store.getState(), main ? bot : folderKey(bot, thread));
    const before = scope();
    expect(before).toBeTruthy();
    store.actions.openSettings();
    emit({ event: "chat.resync", ...route });
    emit({ event: "chat.reset", ...route, target_session_id: "new" });
    await settle();
    expect(pending).toHaveLength(1);
    expect(scope()).toBeNull();
    store.actions.closeSettings();
    await settle();
    expect(pending).toHaveLength(2);
    store.actions.openApps();
    store.actions.closeSettings();
    pending[0](answer);
    await settle();
    expect(scope()).toBeNull();
    pending[1]("fresh");
    await settle();
    expect(scope()).toBeTruthy();
    expect(scope()).not.toBe(before);
    // The thread list can refresh independently while the view is hidden.
    const listing = ([op]: [string, unknown]) => op === "projects.list" || op === "thread.list";
    for (const [, params] of calls.filter(listing)) expect(params).toEqual({ bot });
    expect(calls.filter(call => !listing(call))).toEqual(main
      ? [["chat.open", { bot }], ["chat.open", { bot, existing_only: true }]]
      : [["thread.open", { bot, thread }], ["thread.open", { bot, thread }]]);
  });
}

it.each(["offline", "removed", "other"])("return skips a hidden reset when the thread is %s", async reason => {
  const { store, emit, status, opens, release } = await fixture();
  const bot = "kami", thread = "tid";
  const selected = store.actions.openThread(bot, thread);
  release();
  await selected;
  store.actions.openApps();
  emit({ event: "chat.resync", bot, session: thread });
  emit({ event: "chat.reset", bot, session: thread, target_session_id: "new" });
  expect(opens).toEqual([bot, bot]);
  if (reason === "offline") status("connecting");
  if (reason === "removed") emit({ event: "thread.removed", bot, thread } as never);
  if (reason === "other") await store.actions.openThread(bot, null);
  store.actions.closeSettings();
  release();
  await settle();
  expect(opens).toEqual([bot, bot]);
  expect(approvalModeKey(store.getState(), folderKey(bot, thread))).toBeNull();
});

for (const target of ["main", "thread"]) {
  const bot = "kami", thread = target === "thread" ? "tid" : null;
  const route = thread ? { bot, session: thread } : { bot };
  const key = thread ? folderKey(bot, thread) : bot;

  it(`${target} reset history is not a pending read when the bot alone goes offline`, async () => {
    const { store, emit, pending } = await resetFixture(target);
    expect(approvalModeKey(store.getState(), key)).toBeTruthy();
    emit({ event: "chat.reset", ...route, target_session_id: "done" });
    store.actions.openSettings();
    emit({ event: "bot.status", bot, status: "offline", running: false });
    store.actions.closeSettings();
    await settle();
    expect(store.getState().conn).toBe("open");
    expect(pending).toHaveLength(0);
    emit({ event: "bot.status", bot, status: "online", running: false });
    store.actions.openApps();
    store.actions.closeSettings();
    await settle();
    expect(pending).toHaveLength(0);
    expect(approvalModeKey(store.getState(), key)).toBeNull();
  });

  it(`Kanban blocks a late ${target} confirmation before the bridge sees it`, async () => {
    const { store, calls } = await resetFixture(target);
    const params = thread ? { bot, session: thread, thread: true as const } : { bot, session: "main" };
    const scope = approvalModeKey(store.getState(), key)!;
    await store.actions.approvalMode(params, scope);
    store.actions.setKanbanBoard(true);
    await expect(store.actions.approvalMode({ ...params, conversation: "marker", yolo: true }, scope)).rejects.toThrow();
    expect(calls).toEqual([["chat.approval_mode", params]]);
  });

  it.each(["old", "lost", "offline", "reconnect", "manual", "failed retry"])(
    `${target} restores only the interrupted first open after hidden resets (%s)`, async scenario => {
      const op = thread ? "thread.open" : "chat.open";
      const opens: unknown[] = [], writes: string[] = [];
      const pending: ((fail: boolean) => void)[] = [];
      const { bridge, emit, status } = connectedBridge({
        request: (async (kind: string, params: unknown) => {
          if (kind === "thread.list") return { threads: [{ thread: "tid", title: "Test", cwd: "", started_at: 1, running: false, needs: false, message_count: 0 }] };
          if (kind === "chat.approval_mode" || kind === "thread.create" || kind === "session.create") writes.push(kind);
          if (kind !== op) return promptWorkspaceReply(kind);
          opens.push(params);
          const first = opens.length === 1;
          await new Promise<void>((ok, reject) => pending.push(fail => fail ? reject(new Error("lost")) : ok()));
          return { ...promptWorkspaceReply("chat.open"), thread, running: first };
        }) as BridgeLike["request"],
      });
      const store = createStore(bridge), a = store.actions;
      let opening = a.init();
      if (thread) {
        await opening;
        opening = a.openThread(bot, thread);
      }
      await settle();
      expect(opens).toHaveLength(1);
      a.setKanbanBoard(true);
      emit({ event: "chat.resync", ...route });
      emit({ event: "chat.reset", ...route, target_session_id: "one" });
      emit({ event: "chat.reset", ...route, target_session_id: "two" });
      await opening;
      expect(store.getState().chats[key]).toMatchObject({ loaded: false, resetSeq: 2 });
      expect(opens).toHaveLength(1);
      if (scenario === "offline") emit({ event: "bot.status", bot, status: "offline", running: false });
      if (scenario === "reconnect") status("connecting");
      const click = scenario === "manual" ? a.openThread(bot, thread) : undefined;
      if (!click) a.setKanbanBoard(false);
      a.openApps();
      a.closeSettings();
      if (scenario === "offline" || scenario === "reconnect") {
        expect(opens).toHaveLength(1);
        if (scenario === "offline") emit({ event: "bot.status", bot, status: "online", running: false });
        else status("open");
      }
      await settle();
      expect(opens).toEqual(thread ? [{ bot, thread }, { bot, thread }] : [{ bot }, { bot, existing_only: true }]);
      pending[1](scenario === "failed retry");
      await click;
      await settle();
      pending[0](scenario === "lost");
      await settle();
      a.openSettings();
      a.closeSettings();
      const state = store.getState();
      expect(state).toMatchObject({ selectedBot: bot, ui: { view: "chat", thread, kanbanBoard: false } });
      expect(state.chats[key]).toMatchObject({ loaded: true, turn: null, openError: scenario === "failed retry" ? "lost" : null });
      expect(!!approvalModeKey(state, key)).toBe(scenario !== "failed retry");
      expect(opens).toHaveLength(2);
      expect(writes).toEqual([]);
    },
  );
}

it("the Lead main composer remains available beside Kanban, not the covered thread", async () => {
  const { store, calls, bot, thread } = await resetFixture("thread");
  setLeadFocus({ name: bot, prefs: DEFAULT_LEAD, muted: new Set() });
  try {
    const main = approvalModeKey(store.getState(), bot)!;
    const covered = approvalModeKey(store.getState(), folderKey(bot, thread))!;
    const params = { bot, session: "main", conversation: "marker", yolo: true };
    store.actions.setKanbanBoard(true);
    await store.actions.approvalMode(params, main);
    await expect(store.actions.approvalMode({ ...params, session: thread, thread: true }, covered)).rejects.toThrow();
    expect(calls).toEqual([["chat.approval_mode", params]]);
  } finally {
    setLeadFocus(null);
  }
});

async function threadRecovery() {
  const bot = "kami", thread = "tid", key = folderKey(bot, thread);
  const row = { thread, title: "Test", cwd: "", started_at: 1, running: false, needs: false, message_count: 0 };
  const opens: unknown[] = [];
  const replies: ((fail: boolean) => void)[] = [];
  let listed = true, hold: Promise<void> | undefined;
  const { bridge, emit } = connectedBridge({
    request: (async (op: string, params: { bot: string }) => {
      if (op === "thread.list") {
        const threads = listed || params.bot !== bot ? [row] : [];
        await hold;
        return { threads };
      }
      if (op !== "thread.open") return promptWorkspaceReply(op);
      opens.push(params);
      await new Promise<void>((ok, reject) => replies.push(fail => fail ? reject(new Error("lost")) : ok()));
      return { ...promptWorkspaceReply("chat.open"), thread, session_id: thread };
    }) as BridgeLike["request"],
  });
  const store = createStore(bridge), a = store.actions;
  await a.init();
  const opening = a.openThread(bot, thread);
  expect(opens).toEqual([{ bot, thread }]);
  const reset = () => {
    emit({ event: "chat.reset", bot, session: thread, target_session_id: "new" });
    emit({ event: "approval.request", bot, session: thread, request_id: "live", title: "Run", command: "pwd", choices: ["once", "deny"] });
  };
  const list = (present: boolean, wait?: Promise<void>) => {
    listed = present;
    hold = wait;
    return a.loadThreads(bot);
  };
  return { store, a, bot, thread, key, opens, replies, opening, reset, list };
}

it.each(["listed again", "manual", "older list"])("thread recovery waits for its own latest row or an explicit open (%s)", async scenario => {
  const { store, a, bot, thread, key, opens, replies, opening, reset, list } = await threadRecovery();
  a.openSettings();
  reset();
  await opening;
  let release!: () => void;
  const older = list(true, new Promise<void>(ok => { release = ok; }));
  await list(false);
  await a.loadThreads("kami:dev");
  if (scenario === "older list") {
    release();
    await older;
  }
  a.closeSettings();
  expect(opens).toEqual([{ bot, thread }]);
  expect(askingIn(store.getState(), key)).toBe(true);
  expect(approvalModeKey(store.getState(), key)).toBeNull();
  const click = scenario === "manual" ? a.openThread(bot, thread) : undefined;
  if (!click) await list(true);
  expect(opens).toEqual([{ bot, thread }, { bot, thread }]);
  replies[1](false);
  await click;
  await settle();
  release();
  await older;
  replies[0](true);
  await settle();
  expect(approvalModeKey(store.getState(), key)).toBeTruthy();
  expect(askingIn(store.getState(), key)).toBe(true);
  expect(opens).toHaveLength(2);
});

it.each([true, false])("a missing row retires the in-flight automatic thread recovery (late failure: %s)", async fail => {
  const { store, bot, thread, key, opens, replies, opening, reset, list } = await threadRecovery();
  reset();
  await opening;
  expect(opens).toHaveLength(2);
  await list(false);
  const suspended = store.getState().chats[key];
  expect(suspended.loaded).toBe(false);
  expect(suspended.openError).toBeUndefined();
  replies[1](fail);
  await settle();
  expect(store.getState().chats[key]).toBe(suspended);
  expect(askingIn(store.getState(), key)).toBe(true);
  await list(true);
  expect(opens).toEqual(Array(3).fill({ bot, thread }));
  replies[2](false);
  replies[0](!fail);
  await settle();
  expect(approvalModeKey(store.getState(), key)).toBeTruthy();
  expect(askingIn(store.getState(), key)).toBe(true);
});

for (const target of ["main", "thread"]) {
  it.each(["old", "lost"] as const)(`nested ${target} replay defers the guarded follow-up behind Kanban after a late %s`, async answer => {
    const { bot, thread, store, emit, calls, pending } = await resetFixture(target);
    const a = store.actions, main = target === "main";
    const key = main ? bot : folderKey(bot, thread);
    const route = main ? { bot } : { bot, session: thread };
    const replay = () => emit({ event: "chat.resync", ...route });
    const read = main ? ["chat.open", { bot, existing_only: true }] : ["thread.open", { bot, thread }];
    const opens = () => calls.filter(([op]) => op !== "projects.list" && op !== "thread.list");
    const first = main ? ["chat.open", { bot }] : read;
    replay();
    a.openSettings();
    emit({ event: "chat.reset", ...route, target_session_id: "new" });
    pending[0]("lost");
    await settle();
    a.closeSettings();
    expect(opens()).toEqual([first, read]);
    a.setKanbanBoard(true);
    replay();
    replay();
    emit({ event: "approval.request", ...route, request_id: "live", title: "Run", command: "pwd", choices: ["once", "deny"] });
    pending[1](answer);
    await settle();
    expect(opens()).toEqual([first, read]);
    expect(approvalModeKey(store.getState(), key)).toBeNull();
    expect(store.getState().chats[key]).toMatchObject({ openError: null, messages: [], turn: null });
    expect(askingIn(store.getState(), key)).toBe(true);
    a.setKanbanBoard(false);
    expect(opens()).toEqual([first, read, read]);
    pending[2]("fresh");
    await settle();
    a.openSettings();
    a.closeSettings();
    expect(approvalModeKey(store.getState(), key)).toBeTruthy();
    expect(askingIn(store.getState(), key)).toBe(true);
    expect(opens()).toEqual([first, read, read]);
  });
}

it("visible nested replay only looks up existing chats; a user can still open after a miss", async () => {
  const { bot, store, emit, calls, pending } = await resetFixture("main");
  const replay = () => emit({ event: "chat.resync", bot });
  replay();
  emit({ event: "chat.reset", bot, target_session_id: "new" });
  pending[0]("lost");
  replay();
  pending[1]("fresh");
  await settle();
  const lookup = ["chat.open", { bot, existing_only: true }];
  expect(calls).toEqual([["chat.open", { bot }], lookup, lookup]);
  pending[2]("lost");
  await settle();
  expect(approvalModeKey(store.getState(), bot)).toBeNull();
  store.actions.openSettings();
  store.actions.closeSettings();
  expect(pending).toHaveLength(3);
  const click = store.actions.openThread(bot, null);
  expect(calls.filter(([op]) => op === "chat.open")).toEqual([["chat.open", { bot }], lookup, lookup, ["chat.open", { bot }]]);
  pending[3]("fresh");
  await click;
  expect(approvalModeKey(store.getState(), bot)).toBeTruthy();
});

it("a deliberate selection shares the recovery read even if the next list omits the row", async () => {
  const { store, a, bot, thread, key, opens, replies, opening, reset, list } = await threadRecovery();
  a.openSettings();
  reset();
  await opening;
  await list(true);
  const click = a.openThread(bot, thread);
  expect(opens).toEqual([{ bot, thread }, { bot, thread }]);
  await list(false);
  replies[1](false);
  await click;
  replies[0](true);
  await settle();
  expect(approvalModeKey(store.getState(), key)).toBeTruthy();
  expect(askingIn(store.getState(), key)).toBe(true);
  expect(opens).toHaveLength(2);
});

it("an identical folder key from a different bot cannot claim the pending first open", async () => {
  const { store, emit, opens, release } = await fixture();
  const bot = "kami:dev", thread = "tid";
  await store.actions.loadThreads(bot);
  const first = store.actions.openThread(bot, thread);
  store.actions.openSettings();
  emit({ event: "chat.reset", bot, session: thread, target_session_id: "new" });
  await first;
  await store.actions.openThread("kami", "dev:tid");
  await store.actions.loadThreads("kami");
  expect(opens).toEqual([bot]);
  const click = store.actions.openThread(bot, thread);
  expect(opens).toEqual([bot, bot]);
  release();
  release();
  await click;
  expect(store.getState().chats[folderKey(bot, thread)]).toMatchObject({ threadOwner: bot, sessionId: thread });
});
for (const target of ["main", "thread"]) {
  it.each(["recover", "another loss", "hidden", "offline", "foreign", "reset", ...(target === "thread" ? ["archive"] : [])])(`${target} first replay gaps: %s`, async outcome => {
    const bot = "kami", thread = target === "thread" ? "dev:tid" : undefined;
    const key = thread ? folderKey(bot, thread) : bot;
    const route = thread ? { bot, session: thread } : { bot };
    const opens: unknown[] = [];
    const replies: ((lost: boolean) => void)[] = [];
    const { bridge, emit } = connectedBridge({
      request: (async (op: string, params: unknown) => {
        if (op === "thread.remove") return { thread, archived: true };
        if (op === "thread.list") return { threads: [{ thread, title: "Test", cwd: "", started_at: 1, running: false, needs: false, message_count: 0 }] };
        if (op !== (thread ? "thread.open" : "chat.open")) return promptWorkspaceReply(op);
        opens.push(params);
        await new Promise<void>((ok, reject) => replies.push(lost => lost ? reject({ code: "lost", message: "gap" }) : ok()));
        return { ...promptWorkspaceReply("chat.open"), thread, messages: [{ id: "new", role: "assistant", text: "recovered2", ts: 1 }] };
      }) as BridgeLike["request"],
    });
    const store = createStore(bridge), a = store.actions;
    const init = a.init();
    if (thread) await init;
    const opening = thread ? a.openThread(bot, thread) : init;
    await settle();
    const gap = () => emit({ event: "chat.resync", ...(outcome === "foreign" ? { bot: "kami:dev", session: thread && "tid" } : route) });
    gap();
    emit({ event: "approval.request", ...route, request_id: "live", title: "Run", command: "pwd", choices: ["once", "deny"] });
    gap();
    if (outcome === "hidden") a.openSettings();
    if (outcome === "offline") emit({ event: "bot.status", bot, status: "offline", running: false });
    if (outcome === "archive" && thread) await a.removeThread(bot, thread);
    if (outcome === "reset") {
      emit({ event: "chat.reset", ...route, target_session_id: "new" });
      emit({ event: "approval.request", ...route, request_id: "next", title: "Run", command: "pwd", choices: ["once", "deny"] });
    }
    replies[0](true);
    await settle();
    if (outcome === "archive" || outcome === "hidden" || outcome === "offline" || outcome === "foreign") {
      expect(opens).toHaveLength(1);
      return;
    }
    expect(opens[1]).toEqual(thread ? { bot, thread } : { bot, existing_only: true });
    if (outcome === "another loss") gap();
    replies[1](outcome === "another loss");
    await opening;
    await settle();
    expect(opens).toHaveLength(2);
    expect(askingIn(store.getState(), key)).toBe(true);
    expect(!!approvalModeKey(store.getState(), key)).toBe(outcome !== "another loss");
    expect(store.getState().chats[key].openError).toBe(outcome !== "another loss" ? null : "gap");
  });
}

async function restoredThread() {
  const bot = "kami", thread = "dev:tid", key = folderKey(bot, thread);
  const route = { bot, session: thread };
  const target = { bot, thread };
  const opens: unknown[] = [];
  const replies: ((text: string | null) => void)[] = [];
  let listed = true, hold: Promise<void> | undefined;
  const { bridge, emit, status } = connectedBridge({
    request: (async (op: string, params: { bot: string }) => {
      if (op === "thread.list") {
        const row = { thread: params.bot === bot ? thread : "tid", title: "Test", cwd: "", started_at: 1, running: false, needs: false, message_count: 1 };
        const threads = listed || params.bot !== bot ? [row] : [];
        await hold;
        return { threads };
      }
      if (op !== "thread.open") return promptWorkspaceReply(op);
      opens.push(params);
      const text = await new Promise<string>((ok, reject) => replies.push(value => value === null ? reject(new Error("late")) : ok(value)));
      return { ...promptWorkspaceReply("chat.open"), thread, messages: [{ id: "row", role: "assistant", text, ts: 1 }] };
    }) as BridgeLike["request"],
  });
  const store = createStore(bridge), a = store.actions;
  const scope = () => approvalModeKey(store.getState(), key);
  const list = (present: boolean, wait?: Promise<void>) => {
    listed = present;
    hold = wait;
    return a.loadThreads(bot);
  };
  const gap = () => emit({ event: "chat.resync", ...route });
  await a.init();
  const first = a.openThread(bot, thread);
  replies[0]("before");
  await first;
  const before = scope();
  expect(before).toBeTruthy();
  emit({ event: "approval.request", ...route, request_id: "live", title: "Run", command: "pwd", choices: ["once", "deny"] });
  const recovered = () => {
    expect(store.getState().chats[key]).toMatchObject({ threadOwner: bot, openError: null, messages: [{ text: "latest" }] });
    expect(askingIn(store.getState(), key)).toBe(true);
    expect(scope()).toBeTruthy();
    expect(scope()).not.toBe(before);
  };
  return { store, a, bot, thread, key, opens, replies, target, status, emit, list, gap, scope, recovered };
}

it.each(["gap first", "list first", "hidden gap first", "hidden list first"])("restored thread reads once when visible (%s)", async order => {
  const { store, a, key, opens, replies, target, emit, list, gap, scope, recovered } = await restoredThread();
  await list(false);
  const hidden = order.startsWith("hidden");
  if (hidden) a.openSettings();
  if (order.endsWith("list first")) await list(true);
  expect(opens).toEqual([target]);
  gap();
  expect(scope()).toBeNull();
  if (order.endsWith("gap first")) {
    gap();
    await list(false);
    await a.loadThreads("kami:dev");
    expect(opens).toEqual([target]);
    expect(askingIn(store.getState(), key)).toBe(true);
    await list(true);
  }
  await list(true);
  if (hidden) {
    expect(opens).toEqual([target]);
    a.closeSettings();
  }
  expect(opens).toEqual([target, target]);
  emit({ event: "chat.resync", bot: "kami:dev", session: "tid" });
  await list(true);
  replies[1]("latest");
  await settle();
  a.openSettings();
  a.closeSettings();
  await list(true);
  recovered();
  expect(opens).toEqual([target, target]);
});

it.each(["removed", "switched", "foreign", "disconnect"])("restored thread ignores an ineligible recovery (%s)", async reason => {
  const { store, a, bot, thread, key, status, emit, opens, target, list, gap } = await restoredThread();
  await list(false);
  if (reason === "foreign") emit({ event: "chat.resync", bot: "kami:dev", session: "tid" });
  else gap();
  if (reason === "removed") emit({ event: "thread.removed", bot, thread } as never);
  if (reason === "switched") await a.openThread(bot, null);
  let release!: () => void;
  const restore = list(true, new Promise<void>(resolve => { release = resolve; }));
  if (reason === "disconnect") {
    status("connecting");
    const missing = list(false);
    status("open");
    await missing;
    await settle();
  }
  release();
  await restore;
  expect(opens).toEqual([target]);
  if (reason === "removed") expect(store.getState().chats[key]).toBeUndefined();
  else expect(askingIn(store.getState(), key)).toBe(true);
});

it.each(["earlier gap", "second omission", "second gap", "removed"])("restored thread retires a crossed read (%s)", async race => {
  const { store, a, bot, thread, key, opens, target, replies, emit, list, gap, scope, recovered } = await restoredThread();
  if (race !== "earlier gap") await list(false);
  gap();
  if (race !== "earlier gap") await list(true);
  expect(opens).toEqual([target, target]);
  if (race === "removed") {
    emit({ event: "thread.removed", bot, thread } as never);
    await list(true);
    replies[1]("obsolete");
    await settle();
    expect(store.getState().chats[key]).toBeUndefined();
    expect(opens).toHaveLength(2);
    return;
  }
  if (race === "second gap") {
    a.setKanbanBoard(true);
    gap();
    replies[1]("obsolete");
    await settle();
    expect(opens).toHaveLength(2);
    expect(store.getState().chats[key].messages[0].text).toBe("before");
    a.setKanbanBoard(false);
  } else {
    await list(false);
    await list(true);
  }
  expect(scope()).toBeNull();
  expect(opens).toEqual([target, target, target]);
  replies[2]("latest");
  await settle();
  replies[1](race === "earlier gap" ? "obsolete" : null);
  await settle();
  recovered();
  expect(opens).toHaveLength(3);
});

it.each([
  "rejection first", "restore first", "hidden", "offline", "retry refused",
  "no gap", "no omission", "foreign gap", "foreign omission", "removed", "reconnect", "late rejection",
])("first thread open across an archive (%s)", async race => {
  const bot = "kami", thread = "dev:tid", key = folderKey(bot, thread);
  const target = { bot, thread }, route = { bot, session: thread };
  const peer = "kami:dev";
  const opens: unknown[] = [], replies: ((refuse: boolean) => void)[] = [];
  let missing: string | undefined;
  const { bridge, emit, status } = connectedBridge({
    request: (async (op: string, params: { bot: string }) => {
      if (op === "thread.list") {
        const row = { thread: params.bot === bot ? thread : "tid", title: "Test", cwd: "", started_at: 1, running: false, needs: false, message_count: 1 };
        return { threads: missing === params.bot ? [] : [row] };
      }
      if (op !== "thread.open") return promptWorkspaceReply(op);
      opens.push(params);
      await new Promise<void>((ok, reject) => replies.push(refuse => refuse ? reject({ code: "not_found", message: "no such thread" }) : ok()));
      return { ...promptWorkspaceReply("chat.open"), thread, messages: [{ id: "row", role: "user", text: "latest", ts: 1 }] };
    }) as BridgeLike["request"],
  });
  const store = createStore(bridge), a = store.actions;
  await a.init();
  await a.loadThreads(peer);
  const first = a.openThread(bot, thread);
  emit({ event: "approval.request", ...route, request_id: "live", title: "Run", command: "pwd", choices: ["once", "deny"] });
  const gap = () => emit({ event: "chat.resync", ...(race === "foreign gap" ? { bot: peer, session: "tid" } : route) });
  if (race !== "no gap") gap();
  if (race !== "no omission") {
    missing = race === "foreign omission" ? peer : bot;
    await a.loadThreads(missing);
  }
  const restore = () => { missing = undefined; return a.loadThreads(bot); };
  if (race === "restore first") await restore();
  if (race === "removed") emit({ event: "thread.removed", bot, thread } as never);
  if (race === "late rejection") status("connecting");
  expect(opens).toEqual([target]);
  replies[0](true);
  await first;
  if (race === "hidden") a.openSettings();
  if (race === "offline") emit({ event: "bot.status", bot, status: "offline", running: false });
  if (race === "reconnect") status("connecting");
  if (race === "reconnect" || race === "late rejection") {
    missing = undefined;
    status("open");
    await settle();
  }
  if (race !== "restore first") expect(opens).toEqual([target]);
  await restore();
  await restore();
  if (race === "hidden" || race === "offline") {
    expect(opens).toEqual([target]);
    if (race === "hidden") a.closeSettings();
    else emit({ event: "bot.status", bot, status: "online", running: false });
    await settle();
  }
  if (["no gap", "no omission", "foreign gap", "foreign omission", "removed", "reconnect", "late rejection"].includes(race)) {
    expect(opens).toEqual([target]);
    expect(approvalModeKey(store.getState(), key)).toBeNull();
    if (race === "removed") expect(store.getState().chats[key]).toBeUndefined();
    return;
  }
  expect(opens).toEqual([target, target]);
  if (race === "retry refused") gap();
  replies[1](race === "retry refused");
  await settle();
  await restore();
  expect(opens).toEqual([target, target]);
  expect(askingIn(store.getState(), key)).toBe(true);
  const chat = store.getState().chats[key];
  if (race === "retry refused") {
    expect(chat.openError).toBe("no such thread");
    expect(approvalModeKey(store.getState(), key)).toBeNull();
  } else {
    expect(chat).toMatchObject({ loaded: true, threadOwner: bot, openError: null, messages: [{ text: "latest" }] });
    expect(approvalModeKey(store.getState(), key)).toBeTruthy();
  }
});

// O = omitted, L = listed again, G = replay gap, R = first read refused.
// All orderings with O before L, plus duplicate, missing and terminal events.
it.each([
  "OLGR", "OLRG", "OGLR", "OGRL", "ORLG", "ORGL", "GOLR", "GORL", "GROL", "ROLG", "ROGL", "RGOL",
  "OORGGL", "ORL", "ORG", "RG", "ORFL", "ORHGL", "ORPGL", "ORDGL", "ORCGL", "ORGLX",
])("archive first-read barriers: %s", async order => {
  const bot = "kami", thread = "dev:tid", key = folderKey(bot, thread);
  const route = { bot, session: thread };
  const calls: string[] = [];
  let listed = true, refuse!: () => void, finish!: () => void;
  const { bridge, emit, status } = connectedBridge({
    request: (async (op: string, params: unknown) => {
      calls.push(op);
      if (op === "thread.list") return { threads: listed ? [{ thread, title: "Test", cwd: "", started_at: 1, running: false, needs: false, message_count: 1 }] : [] };
      if (op !== "thread.open") return promptWorkspaceReply(op);
      expect(params).toEqual({ bot, thread });
      await new Promise<void>((ok, reject) => {
        refuse = () => reject({ code: "not_found", message: "no such thread" });
        finish = ok;
      });
      return { ...promptWorkspaceReply("chat.open"), thread };
    }) as BridgeLike["request"],
  });
  const store = createStore(bridge), a = store.actions;
  await a.init();
  calls.length = 0;
  const first = a.openThread(bot, thread);
  emit({ event: "approval.request", ...route, request_id: "live", title: "Run", command: "pwd", choices: ["once", "deny"] });
  const gap = () => emit({ event: "chat.resync", ...route });
  const reads = () => calls.filter(op => op === "thread.open").length;
  for (const step of order.replace("X", "")) {
    expect(reads()).toBe(1);
    if (step === "O" || step === "L") { listed = step === "L"; await a.loadThreads(bot); }
    if (step === "G") gap();
    if (step === "R") { refuse(); await first; }
    if (step === "H") a.openSettings();
    if (step === "P") emit({ event: "bot.status", bot, status: "offline", running: false });
    if (step === "F") emit({ event: "chat.resync", bot: "kami:dev", session: "tid" });
    if (step === "D") emit({ event: "thread.removed", bot, thread } as never);
    if (step === "C") { status("connecting"); status("open"); await settle(); }
  }
  if (!order.includes("L") || !order.includes("G") || /[DC]/.test(order)) {
    expect(reads()).toBe(1);
    expect(approvalModeKey(store.getState(), key)).toBeNull();
    return;
  }
  if (/[HP]/.test(order)) {
    expect(reads()).toBe(1);
    if (order.includes("H")) a.closeSettings();
    else emit({ event: "bot.status", bot, status: "online", running: false });
    await settle();
  }
  expect(reads()).toBe(2);
  gap();
  await a.loadThreads(bot);
  if (order.endsWith("X")) {
    refuse();
    await settle();
    gap();
    await a.loadThreads(bot);
    expect(reads()).toBe(2);
    expect(askingIn(store.getState(), key)).toBe(true);
    expect(approvalModeKey(store.getState(), key)).toBeNull();
    return;
  }
  finish();
  await settle();
  expect(reads()).toBe(2);
  expect(calls).not.toContain("chat.approval_mode");
  expect(askingIn(store.getState(), key)).toBe(true);
  expect(approvalModeKey(store.getState(), key)).toBeTruthy();
});

async function firstThreadRead() {
  const bot = "kami", thread = "dev:tid", key = folderKey(bot, thread);
  const calls: [string, unknown][] = [];
  const replies: ((error?: unknown) => void)[] = [];
  let listed = true, hold: Promise<void> | undefined;
  const { bridge, emit, status } = connectedBridge({
    request: (async (op: string, params: { bot: string }) => {
      calls.push([op, params]);
      if (op === "thread.list") {
        const row = { thread: params.bot === bot ? thread : "tid", title: "Test", cwd: "", started_at: 1, running: false, needs: false, message_count: 2 };
        await hold;
        return { threads: listed ? [row] : [] };
      }
      if (op !== "thread.open") return promptWorkspaceReply(op);
      await new Promise<void>((ok, reject) => replies.push(error => error ? reject(error) : ok()));
      return { ...promptWorkspaceReply("chat.open"), thread, messages: [{ id: "row", role: "assistant", text: "restored", ts: 1 }] };
    }) as BridgeLike["request"],
  });
  const store = createStore(bridge), a = store.actions;
  await a.init();
  calls.length = 0;
  const list = (present = true, wait?: Promise<void>) => {
    listed = present;
    hold = wait;
    return a.loadThreads(bot);
  };
  const gap = () => emit({ event: "chat.resync", bot, session: thread });
  const missing = { code: "not_found", message: "no such thread" };
  const reads = () => calls.filter(([op]) => op === "thread.open");
  const read = ["thread.open", { bot, thread }];
  return { bot, thread, key, a, store, list, gap, missing, replies, emit, status, calls, reads, read };
}

it.each(["preview", "reply", "refused", "removed"])("main chat retries a restored thread without selecting it (%s)", async action => {
  const { bot, thread, key, a, store, list, gap, missing, replies, emit, calls, reads, read } = await firstThreadRead();
  const first = a.peekThread(bot, thread);
  await list(false);
  replies[0](missing);
  expect(await first).toEqual({ ok: false, error: missing.message });
  expect((await a.peekThread(bot, thread)).ok).toBe(false);
  await list();
  if (action !== "reply") gap();
  expect(reads()).toEqual([read]);
  calls.length = 0;
  const retry = a.peekThread(bot, thread);
  const joined = a.peekThread(bot, thread);
  expect(calls).toEqual([read]);
  if (action === "removed") emit({ event: "thread.removed", bot, thread } as never);
  replies[1](action === "refused" ? missing : undefined);
  const ok = action !== "refused" && action !== "removed";
  expect((await retry).ok).toBe(ok);
  expect((await joined).ok).toBe(ok);
  expect(store.getState().ui.thread).toBeNull();
  expect(approvalModeKey(store.getState(), key)).toBeNull();
  expect(calls).toEqual([read]);
  if (action === "removed") return expect(store.getState().chats[key]).toBeUndefined();
  if (ok) expect(store.getState().chats[key]).toMatchObject({ openError: null, messages: [{ text: "restored" }] });
  if (action === "reply") {
    // ThreadNotes submits only after peekThread confirms the read.
    expect(await a.threadSend(bot, thread, "reply")).toMatchObject({ status: "sent" });
    expect(calls).toEqual([read, ["chat.send", { bot, session: thread, text: "reply" }]]);
    return;
  }
  gap();
  expect(calls).toEqual([read]);
  const selected = a.openThread(bot, thread);
  expect(reads()).toEqual([read, read]);
  replies[2]();
  await selected;
  expect(approvalModeKey(store.getState(), key)).toBeTruthy();
});

it.each([
  "list first", "gap first", "early gap", "retry refused", "hidden", "preload", "no gap", "foreign gap",
  "foreign list", "stale list", "removed", "reconnect", "wrong flag", "wrong error",
])("archive observed by another window: %s", async race => {
  const { bot, thread, key, a, store, list, gap, missing, replies, emit, status, calls, reads, read } = await firstThreadRead();
  const first = race === "preload" ? a.peekThread(bot, thread) : a.openThread(bot, thread);
  emit({ event: "approval.request", bot, session: thread, request_id: "live", title: "Run", command: "pwd", choices: ["once", "deny"] });
  let release!: () => void;
  const stale = race === "stale list" && list(true, new Promise<void>(ok => { release = ok; }));
  if (race === "early gap") gap();
  const archived = { ...missing, thread_archived: true };
  replies[0](race === "wrong flag" ? { ...missing, thread_archived: "true" } : race === "wrong error" ? { ...archived, code: "denied" } : archived);
  await first;
  expect(reads()).toEqual([read]);
  if (race === "hidden") a.openSettings();
  if (race === "removed") emit({ event: "thread.removed", bot, thread } as never);
  if (race === "reconnect") { status("connecting"); status("open"); await settle(); }
  if (race === "list first") await list();
  if (race === "foreign gap") emit({ event: "chat.resync", bot: "kami:dev", session: "tid" });
  else if (race !== "no gap" && race !== "early gap") gap();
  if (race !== "list first") expect(reads()).toEqual([read]);
  if (stale) { release(); await stale; expect(reads()).toEqual([read]); }
  if (race === "foreign list") await a.loadThreads("kami:dev");
  else await list();
  if (["preload", "no gap", "foreign gap", "foreign list", "removed", "reconnect", "wrong flag", "wrong error"].includes(race)) {
    expect(reads()).toEqual([read]);
    expect(approvalModeKey(store.getState(), key)).toBeNull();
    return;
  }
  if (race === "hidden") {
    expect(reads()).toEqual([read]);
    a.closeSettings();
  }
  expect(reads()).toEqual([read, read]);
  gap();
  await list();
  replies[1](race === "retry refused" ? archived : undefined);
  await settle();
  if (race === "retry refused") gap();
  await list();
  expect(reads()).toEqual([read, read]);
  expect(calls.map(([op]) => op)).not.toContain("chat.approval_mode");
  expect(askingIn(store.getState(), key)).toBe(true);
  if (race === "retry refused") {
    expect(store.getState().chats[key].openError).toBe(missing.message);
    expect(approvalModeKey(store.getState(), key)).toBeNull();
  } else {
    expect(store.getState().chats[key]).toMatchObject({ openError: null, messages: [{ text: "restored" }] });
    expect(approvalModeKey(store.getState(), key)).toBeTruthy();
  }
});

it.each(["omitted", "offline"])("an interrupted archive retry is still the only automatic retry (%s)", async interruption => {
  const { bot, thread, key, a, store, list, gap, missing, replies, emit, reads, read } = await firstThreadRead();
  const first = a.openThread(bot, thread);
  replies[0]({ ...missing, thread_archived: true });
  await first;
  gap();
  await list();
  expect(reads()).toEqual([read, read]);
  if (interruption === "omitted") await list(false);
  else {
    emit({ event: "bot.status", bot, status: "offline", running: false });
    emit({ event: "bot.status", bot, status: "online", running: false });
  }
  await list();
  gap();
  replies[1]();
  await settle();
  expect(approvalModeKey(store.getState(), key)).toBeNull();
  expect(reads()).toEqual([read, read]);
  const manual = a.openThread(bot, thread);
  expect(reads()).toEqual([read, read, read]);
  replies[2]();
  await manual;
  expect(approvalModeKey(store.getState(), key)).toBeTruthy();
});

it.each(["settings", "board", "other", "refused", "removed"])("a restored thread finishes a read behind %s", async cover => {
  const { bot, thread, key, a, store, list, gap, missing, replies, emit, calls, reads, read } = await firstThreadRead();
  const first = a.openThread(bot, thread);
  await list(false);
  replies[0](missing);
  await first;
  a.openSettings();
  gap();
  emit({ event: "approval.request", bot, session: thread, request_id: "live", title: "Run", command: "pwd", choices: ["once", "deny"] });
  await list();
  expect(reads()).toEqual([read]);
  a.closeSettings();
  expect(reads()).toEqual([read, read]);
  if (cover === "board") a.setKanbanBoard(true);
  else if (cover === "other") await a.openThread(bot, null);
  else a.openSettings();
  if (cover === "removed") emit({ event: "thread.removed", bot, thread } as never);
  replies[1](cover === "refused" ? missing : undefined);
  await settle();
  const scope = () => approvalModeKey(store.getState(), key);
  if (cover === "settings" || cover === "board") {
    await expect(a.approvalMode({ bot, session: thread, thread: true }, scope()!)).rejects.toThrow();
    expect(askingIn(store.getState(), key)).toBe(true);
  }
  if (cover === "board") a.setKanbanBoard(false);
  else if (cover !== "other") a.closeSettings();
  await settle();
  expect(reads()).toEqual([read, read]);
  expect(calls.map(([op]) => op)).not.toContain("chat.approval_mode");
  if (cover === "settings" || cover === "board") {
    expect(store.getState().chats[key]).toMatchObject({ openError: null, messages: [{ text: "restored" }] });
    expect(scope()).toBeTruthy();
    expect(askingIn(store.getState(), key)).toBe(true);
  } else expect(scope()).toBeNull();
});

import { holdLeave } from "./leave";

it.each(["direct", "after preview", "confirm first", "preview first", "cancel", "removed", "reconnected", "elsewhere"])(
  "a restored thread waits for the Settings decision (%s)", async order => {
    const { bot, thread, key, a, store, list, missing, replies, emit, status, calls, reads, read } = await firstThreadRead();
    const first = a.peekThread(bot, thread);
    replies[0]({ ...missing, thread_archived: true });
    expect((await first).ok).toBe(false);
    await list();
    calls.length = 0;
    const preview = ["after preview", "confirm first", "preview first"].includes(order) ? a.peekThread(bot, thread) : null;
    if (order === "after preview") {
      replies[1]();
      expect((await preview)?.ok).toBe(true);
    }
    a.openSettings("connections");
    let confirm!: () => void;
    const release = holdLeave(go => { confirm = go; return true; });
    const scope = () => approvalModeKey(store.getState(), key);
    try {
      await a.openThread(bot, thread);
      expect(confirm).toBeTypeOf("function");
      expect(store.getState().ui).toMatchObject({ view: "settings", thread: null });
      expect(reads()).toEqual(preview ? [read] : []);
      if (order === "preview first") {
        replies[1]();
        expect((await preview)?.ok).toBe(true);
      }
      expect(scope()).toBeNull();
    } finally {
      release();
    }
    if (order === "removed") emit({ event: "thread.removed", bot, thread } as never);
    if (order === "reconnected") {
      status("connecting");
      status("open");
      await settle();
    }
    if (order === "elsewhere") a.closeSettings();
    if (order !== "cancel") confirm();
    if (["cancel", "removed", "reconnected", "elsewhere"].includes(order)) {
      await settle();
      expect(store.getState().ui).toMatchObject({ view: order === "elsewhere" ? "chat" : "settings", thread: null });
      expect(reads()).toEqual([]);
      expect(scope()).toBeNull();
      return;
    }
    expect(store.getState().ui).toMatchObject({ view: "chat", thread });
    const expected = preview && order !== "confirm first" ? [read, read] : [read];
    expect(reads()).toEqual(expected);
    expect(scope()).toBeNull();
    replies[expected.length]();
    if (preview) expect((await preview)?.ok).toBe(true);
    await settle();
    expect(reads()).toEqual(expected);
    expect(store.getState().chats[key]).toMatchObject({ openError: null, messages: [{ text: "restored" }] });
    expect(scope()).toBeTruthy();
  },
);

it("a cancelled Settings exit does not list another bot or read its thread", async () => {
  const { store, opens } = await fixture();
  const a = store.actions, bot = "kami:dev";
  a.listBot(bot, false);
  a.openSettings();
  const before = store.getState();
  expect(before.ui.roster).not.toContain(bot);
  let asked = false;
  const release = holdLeave(() => { asked = true; return true; });
  try {
    void a.openThread(bot, "tid");
    expect(asked).toBe(true);
    expect(opens).toEqual([]);
    expect(store.getState().ui).toEqual(before.ui);
    expect(store.getState().selectedBot).toBe(before.selectedBot);
  } finally {
    release();
  }
});
