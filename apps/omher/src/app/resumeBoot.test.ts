import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { allDrafts, clearDrafts, getDraft, setDraft } from "./drafts";
import { buildResume, parseResume, RESUME_KEY, type ResumeSnap } from "./resume";
import { bootResume, resetResumeBootForTest, saveResumeNow } from "./resumeBoot";
import { onEndNotice } from "./sessionEnd";
import { MockHost } from "../sessions/host";
import { createSessions, type SessionsStore } from "../sessions/sessions";
import {
  createStore,
  HELD_QUEUE_KEY,
  readSavedHeldQueues,
  sessionHeldQueueStorage,
  type BridgeLike,
  type Store,
} from "../state/store";
import type { ThreadRow } from "../threads/types";

const T0 = 1_800_000_000_000;

function deferred<T = void>() {
  let resolve!: (value: T | PromiseLike<T>) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

class MemoryStorage implements Storage {
  private map = new Map<string, string>();
  get length() {
    return this.map.size;
  }
  clear() {
    this.map.clear();
  }
  getItem(key: string) {
    return this.map.get(key) ?? null;
  }
  key(index: number) {
    return [...this.map.keys()][index] ?? null;
  }
  removeItem(key: string) {
    this.map.delete(key);
  }
  setItem(key: string, value: string) {
    this.map.set(key, String(value));
  }
}

class FakeWindow {
  private listeners = new Map<string, Set<EventListener>>();
  addEventListener(type: string, fn: EventListener) {
    let set = this.listeners.get(type);
    if (!set) {
      set = new Set();
      this.listeners.set(type, set);
    }
    set.add(fn);
  }
  removeEventListener(type: string, fn: EventListener) {
    this.listeners.get(type)?.delete(fn);
  }
  dispatchEvent(ev: { type: string }) {
    for (const fn of [...(this.listeners.get(ev.type) ?? [])]) fn(ev as Event);
    return true;
  }
}

const makeBot = (name: string, status: "online" | "offline" = "online") => ({
  name,
  display_name: name,
  is_default: name === "kami",
  model: "m",
  provider: "p",
  description: "",
  status,
  running: false,
});

const emptyOpen = (bot: string, running = false) => ({
  session_id: `s-${bot}`,
  messages: [],
  running,
  lost: [],
  model: "m",
  provider: "p",
  reasoning: "high",
});

const makeSnap = (over: Partial<ResumeSnap> = {}): ResumeSnap =>
  buildResume(
    {
      bot: "kami",
      bots: ["kami", "slow"],
      view: "chat",
      session: null,
      thread: null,
      panelOpen: false,
      panelTab: "details",
      runsFull: false,
      runId: null,
      drafts: {},
      sessions: [],
      messages: () => undefined,
      ...over,
    },
    T0,
  );

const readStoredSnap = (): ResumeSnap | null => parseResume(localStorage.getItem(RESUME_KEY));
const tick = (ms = 20) => new Promise((r) => setTimeout(r, ms));

describe("resumeBoot with slow or hanging bots (#4225)", () => {
  let local: MemoryStorage;
  let session: MemoryStorage;
  let win: FakeWindow;
  let doc: FakeWindow;
  const stores: Store[] = [];

  const bootWith = (
    bridge: BridgeLike,
    opts: {
      hiddenBots?: string[];
      onSettled?: () => void;
      heldQueue?: typeof sessionHeldQueueStorage;
    } = {},
  ): { store: Store; sessions: SessionsStore; init: Promise<void> } => {
    const store = createStore(bridge, {
      now: () => T0,
      resume: () => readStoredSnap(),
      hiddenBots: () => opts.hiddenBots ?? [],
      onSettled: opts.onSettled,
      heldQueue: opts.heldQueue,
    });
    stores.push(store);
    const sessions = createSessions(new MockHost({}), () => store);
    bootResume({ store, sessions });
    const init = store.actions.init();
    return { store, sessions, init };
  };

  beforeEach(() => {
    local = new MemoryStorage();
    session = new MemoryStorage();
    win = new FakeWindow();
    doc = new FakeWindow();
    vi.stubGlobal("localStorage", local);
    vi.stubGlobal("sessionStorage", session);
    vi.stubGlobal("window", win);
    vi.stubGlobal("document", doc);
    local.setItem("omher.roster", JSON.stringify(["kami", "slow"]));
    clearDrafts();
  });

  afterEach(async () => {
    await onEndNotice({ ending: false, ttlMs: 0 });
    resetResumeBootForTest();
    clearDrafts();
    for (const s of stores.splice(0)) s.dispose();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("saves a draft for the working bot and preserves the hanging bot's saved state across quit and restart", async () => {
    local.setItem(
      RESUME_KEY,
      JSON.stringify(
        makeSnap({
          bot: "kami",
          drafts: {
            kami: "old kami draft",
            slow: "saved slow draft",
            "fold:slow:th-1": "saved slow thread draft",
          },
        }),
      ),
    );

    const slowChat = deferred<ReturnType<typeof emptyOpen>>();
    const slowThreads = deferred<{ threads: ThreadRow[] }>();
    let slowChatRequested = false;

    const makeBridge = (hangSlow: boolean): BridgeLike => ({
      connect: async () => {},
      onAny: () => () => {},
      onStatus: () => () => {},
      request: (async (op: string, params: { bot?: string }) => {
        if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
        if (op === "bots.list") return { bots: [makeBot("kami"), makeBot("slow")] };
        if (op === "chat.open") {
          if (hangSlow && params.bot === "slow") {
            slowChatRequested = true;
            return slowChat.promise;
          }
          return emptyOpen(params.bot!);
        }
        if (op === "thread.list") {
          if (hangSlow && params.bot === "slow") return slowThreads.promise;
          return { threads: [] };
        }
        if (op === "elsewhere.list") return { sessions: [] };
        if (op === "routines.list") return { routines: [] };
        if (op === "automations.list") return { automations: [] };
        if (op === "models.options") return { providers: [], current: { model: "m", provider: "p", reasoning: "high" }, reasoning_levels: [] };
        return {};
      }) as BridgeLike["request"],
    });

    const first = bootWith(makeBridge(true));
    await first.store.resumed;
    await tick();

    expect(slowChatRequested).toBe(true);
    expect(first.store.getState().chats.kami?.loaded).toBe(true);
    expect(first.store.getState().chats.slow?.loaded).toBeFalsy();

    // Write a new draft for kami and quit immediately (before debounce fires) via sessionEnd save and beforeunload.
    setDraft("kami", "new work in progress");
    await onEndNotice({ ending: true, ttlMs: 60_000, save: 1 });
    expect(readStoredSnap()?.drafts).toEqual({
      kami: "new work in progress",
      slow: "saved slow draft",
      "fold:slow:th-1": "saved slow thread draft",
    });

    await onEndNotice({ ending: false, ttlMs: 0 });
    setDraft("kami", "newer via beforeunload");
    win.dispatchEvent({ type: "beforeunload" });
    expect(readStoredSnap()?.drafts).toEqual({
      kami: "newer via beforeunload",
      slow: "saved slow draft",
      "fold:slow:th-1": "saved slow thread draft",
    });

    // Full restart: clear in-memory state and boot a fresh store + sessions from localStorage.
    resetResumeBootForTest();
    clearDrafts();
    first.store.dispose();

    const second = bootWith(makeBridge(true));
    await second.store.resumed;
    expect(getDraft("kami")).toBe("newer via beforeunload");
    expect(getDraft("slow")).toBe("saved slow draft");
    expect(getDraft("fold:slow:th-1")).toBe("saved slow thread draft");
    expect(second.store.getState().selectedBot).toBe("kami");
  });

  it("does not block saving or preloading other bots when the initially selected bot hangs", async () => {
    local.setItem(
      RESUME_KEY,
      JSON.stringify(
        makeSnap({
          bot: "slow",
          panelOpen: true,
          panelTab: "runs",
          runId: "r-1",
          drafts: {
            slow: "slow main draft",
            kami: "kami draft",
          },
        }),
      ),
    );

    const never = () => new Promise<never>(() => {});
    let settled = false;
    const bridge: BridgeLike = {
      connect: async () => {},
      onAny: () => () => {},
      onStatus: () => () => {},
      request: (async (op: string, params: { bot?: string }) => {
        if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
        if (op === "bots.list") return { bots: [makeBot("kami"), makeBot("slow")] };
        if (op === "chat.open") return params.bot === "slow" ? never() : emptyOpen(params.bot!);
        if (op === "thread.list") return params.bot === "slow" ? never() : { threads: [] };
        if (op === "elsewhere.list") return params.bot === "slow" ? never() : { sessions: [] };
        if (op === "routines.list") return params.bot === "slow" ? never() : { routines: [] };
        if (op === "models.options")
          return params.bot === "slow"
            ? never()
            : { providers: [], current: { model: "m", provider: "p", reasoning: "high" }, reasoning_levels: [] };
        if (op === "automations.list") return { automations: [] };
        return {};
      }) as BridgeLike["request"],
    };

    const run = bootWith(bridge, { onSettled: () => (settled = true) });
    await run.store.resumed;
    await tick();

    // kami preloads concurrently even though slow (first) hangs forever; onSettled waits for initial reads.
    expect(run.store.getState().chats.kami?.loaded).toBe(true);
    expect(run.store.getState().chats.slow?.loaded).toBeFalsy();
    expect(settled).toBe(false);

    await run.store.actions.selectBot("kami");
    setDraft("kami", "updated kami draft");
    saveResumeNow();

    expect(readStoredSnap()).toMatchObject({
      bot: "kami",
      drafts: {
        slow: "slow main draft",
        kami: "updated kami draft",
      },
    });

    // Restart: both drafts come back intact.
    resetResumeBootForTest();
    clearDrafts();
    run.store.dispose();

    const restarted = bootWith(bridge);
    await restarted.store.resumed;
    expect(getDraft("kami")).toBe("updated kami draft");
    expect(getDraft("slow")).toBe("slow main draft");
  });

  it("preserves an uncached saved open thread while the slow bot's thread.list is pending, then updates on nav or answer", async () => {
    const setupCase = (threadsReply: ReturnType<typeof deferred<{ threads: ThreadRow[] }>>) => {
      local.setItem(
        RESUME_KEY,
        JSON.stringify(
          makeSnap({
            bot: "slow",
            view: "chat",
            thread: "th-42",
            drafts: { slow: "slow draft" },
          }),
        ),
      );
      const bridge: BridgeLike = {
        connect: async () => {},
        onAny: () => () => {},
        onStatus: () => () => {},
        request: (async (op: string, params: { bot?: string; thread?: string }) => {
          if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
          if (op === "bots.list") return { bots: [makeBot("kami"), makeBot("slow")] };
          if (op === "chat.open") return params.bot === "slow" ? new Promise(() => {}) : emptyOpen(params.bot!);
          if (op === "thread.list") return params.bot === "slow" ? threadsReply.promise : { threads: [] };
          if (op === "thread.open")
            return { thread: params.thread, session_id: params.thread, title: "Saved", cwd: "/w", messages: [], running: false, lost: [], model: "m", provider: "p", reasoning: "" };
          if (op === "elsewhere.list") return { sessions: [] };
          if (op === "routines.list") return { routines: [] };
          if (op === "automations.list") return { automations: [] };
          if (op === "models.options") return { providers: [], current: { model: "m", provider: "p", reasoning: "high" }, reasoning_levels: [] };
          return {};
        }) as BridgeLike["request"],
      };
      return bootWith(bridge);
    };

    // Case A: slow thread.list hangs -> early save keeps thread: "th-42"; navigating away clears it.
    const slowListA = deferred<{ threads: ThreadRow[] }>();
    const runA = setupCase(slowListA);
    await runA.store.resumed;
    await tick();
    saveResumeNow();
    expect(readStoredSnap()).toMatchObject({ bot: "slow", thread: "th-42", drafts: { slow: "slow draft" } });

    await runA.store.actions.selectBot("kami");
    saveResumeNow();
    expect(readStoredSnap()).toMatchObject({ bot: "kami", thread: null });

    resetResumeBootForTest();
    clearDrafts();
    runA.store.dispose();

    // Case B: slow thread.list resolves later with th-42 while chat.open is still hung -> opens and stays saved.
    const slowListB = deferred<{ threads: ThreadRow[] }>();
    const runB = setupCase(slowListB);
    await runB.store.resumed;
    await tick();
    saveResumeNow();
    expect(readStoredSnap()?.thread).toBe("th-42");

    slowListB.resolve({ threads: [{ thread: "th-42", title: "Saved", cwd: "/w", started_at: 1, running: false, needs: false, message_count: 0 }] });
    await tick(40);
    expect(runB.store.getState().ui.thread).toBe("th-42");
    saveResumeNow();
    expect(readStoredSnap()).toMatchObject({ bot: "slow", thread: "th-42" });

    resetResumeBootForTest();
    clearDrafts();
    runB.store.dispose();

    // Case C: slow thread.list resolves later without th-42 while chat.open is still hung -> pendingThread clears to null.
    const slowListC = deferred<{ threads: ThreadRow[] }>();
    const runC = setupCase(slowListC);
    await runC.store.resumed;
    await tick();
    expect(runC.store.pendingThread()).toBe("th-42");

    slowListC.resolve({ threads: [] });
    await tick(40);
    expect(runC.store.pendingThread()).toBeNull();
    saveResumeNow();
    expect(readStoredSnap()?.thread).toBeNull();
  });

  it("preserves pending restored held-queue items (and does not duplicate file-bearing items) while slow bot hangs", async () => {
    local.setItem(
      RESUME_KEY,
      JSON.stringify(
        makeSnap({
          bot: "kami",
          drafts: {
            slow: "queued for slow\nslow composer",
            kami: "old",
          },
        }),
      ),
    );
    session.setItem(
      HELD_QUEUE_KEY,
      JSON.stringify({
        slow: [
          { text: "queued for slow", wire: "queued for slow", tsMs: T0 },
        ],
      }),
    );

    const slowChat = deferred<ReturnType<typeof emptyOpen>>();
    const bridge: BridgeLike = {
      connect: async () => {},
      onAny: () => () => {},
      onStatus: () => () => {},
      request: (async (op: string, params: { bot?: string }) => {
        if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
        if (op === "bots.list") return { bots: [makeBot("kami"), makeBot("slow")] };
        if (op === "chat.open") return params.bot === "slow" ? slowChat.promise : emptyOpen(params.bot!);
        if (op === "thread.list") return { threads: [] };
        if (op === "elsewhere.list") return { sessions: [] };
        if (op === "routines.list") return { routines: [] };
        if (op === "automations.list") return { automations: [] };
        if (op === "models.options") return { providers: [], current: { model: "m", provider: "p", reasoning: "high" }, reasoning_levels: [] };
        return {};
      }) as BridgeLike["request"],
    };

    const run = bootWith(bridge, { heldQueue: sessionHeldQueueStorage });
    await run.store.resumed;
    await tick();

    // Non-file held item was stripped from in-memory draft (pending restore into timeline queue).
    expect(getDraft("slow")).toBe("slow composer");
    expect(run.store.pendingHeld().slow?.map((x) => x.text)).toEqual(["queued for slow"]);

    // Saving before slow answers still writes the full slow draft (held item + composer).
    setDraft("kami", "new kami draft");
    saveResumeNow();
    expect(readStoredSnap()?.drafts).toEqual({
      kami: "new kami draft",
      slow: "queued for slow\nslow composer",
    });

    // When slow eventually answers with running: true, the item moves to state.chats.slow.queue with no duplicate.
    slowChat.resolve(emptyOpen("slow", true));
    await run.init;
    expect(run.store.pendingHeld().slow).toBeUndefined();
    expect(run.store.getState().chats.slow.queue).toHaveLength(1);
    saveResumeNow();
    expect(readStoredSnap()?.drafts.slow).toBe("queued for slow\nslow composer");
    expect(readSavedHeldQueues().slow?.map((x) => x.text)).toEqual(["queued for slow"]);

    // File-bearing held items stay in drafts directly and must not be prepended twice by heldDrafts.
    resetResumeBootForTest();
    clearDrafts();
    run.store.dispose();

    local.setItem(
      RESUME_KEY,
      JSON.stringify(
        makeSnap({
          bot: "kami",
          drafts: { slow: "wiper photo\nslow tail", kami: "ok" },
        }),
      ),
    );
    session.setItem(
      HELD_QUEUE_KEY,
      JSON.stringify({
        slow: [
          {
            text: "wiper photo",
            wire: "wiper photo",
            tsMs: T0,
            files: [{ name: "wiper.png", size: 10, kind: "image" }],
          },
        ],
      }),
    );
    const runFile = bootWith(
      {
        ...bridge,
        request: (async (op: string, params: { bot?: string }) => {
          if (op === "chat.open" && params.bot === "slow") return new Promise(() => {});
          return (bridge.request as (o: string, p: Record<string, unknown>) => Promise<unknown>)(op, params);
        }) as BridgeLike["request"],
      },
      { heldQueue: sessionHeldQueueStorage },
    );
    await runFile.store.resumed;
    await tick();
    expect(getDraft("slow")).toBe("wiper photo\nslow tail");
    saveResumeNow();
    expect(readStoredSnap()?.drafts.slow).toBe("wiper photo\nslow tail");
  });

  it("finishes init and fires onSettled only after a slow bot eventually answers, keeping later saves intact", async () => {
    local.setItem(
      RESUME_KEY,
      JSON.stringify(makeSnap({ bot: "kami", drafts: { kami: "old", slow: "slow kept" } })),
    );
    const slowChat = deferred<ReturnType<typeof emptyOpen>>();
    const slowThreads = deferred<{ threads: ThreadRow[] }>();
    let settled = false;

    const bridge: BridgeLike = {
      connect: async () => {},
      onAny: () => () => {},
      onStatus: () => () => {},
      request: (async (op: string, params: { bot?: string }) => {
        if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
        if (op === "bots.list") return { bots: [makeBot("kami"), makeBot("slow")] };
        if (op === "chat.open") return params.bot === "slow" ? slowChat.promise : emptyOpen(params.bot!);
        if (op === "thread.list") return params.bot === "slow" ? slowThreads.promise : { threads: [] };
        if (op === "elsewhere.list") return { sessions: [] };
        if (op === "routines.list") return { routines: [] };
        if (op === "automations.list") return { automations: [] };
        if (op === "models.options") return { providers: [], current: { model: "m", provider: "p", reasoning: "high" }, reasoning_levels: [] };
        return {};
      }) as BridgeLike["request"],
    };

    const run = bootWith(bridge, { onSettled: () => (settled = true) });
    await run.store.resumed;
    await tick();

    setDraft("kami", "typed early");
    saveResumeNow();
    expect(settled).toBe(false);
    expect(readStoredSnap()?.drafts).toEqual({ kami: "typed early", slow: "slow kept" });

    slowChat.resolve(emptyOpen("slow"));
    slowThreads.resolve({ threads: [] });
    await run.init;

    expect(settled).toBe(true);
    expect(run.store.getState().chats.slow?.loaded).toBe(true);
    setDraft("kami", "typed later");
    saveResumeNow();
    expect(readStoredSnap()?.drafts).toEqual({ kami: "typed later", slow: "slow kept" });
  });

  it("still refuses to overwrite the previous snapshot before bots.list returns", async () => {
    const previous = makeSnap({ bot: "kami", drafts: { kami: "precious draft", slow: "slow draft" } });
    local.setItem(RESUME_KEY, JSON.stringify(previous));

    const botsList = deferred<{ bots: ReturnType<typeof makeBot>[] }>();
    const bridge: BridgeLike = {
      connect: async () => {},
      onAny: () => () => {},
      onStatus: () => () => {},
      request: (async (op: string) => {
        if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
        if (op === "bots.list") return botsList.promise;
        if (op === "chat.open") return new Promise(() => {});
        if (op === "thread.list") return new Promise(() => {});
        if (op === "elsewhere.list") return { sessions: [] };
        if (op === "routines.list") return { routines: [] };
        if (op === "automations.list") return { automations: [] };
        if (op === "models.options") return { providers: [], current: { model: "m", provider: "p", reasoning: "high" }, reasoning_levels: [] };
        return {};
      }) as BridgeLike["request"],
    };

    const run = bootWith(bridge);
    await tick();
    // Before bots.list resolves, saveResumeNow must be a no-op for omher.resume.
    setDraft("kami", "premature edit");
    saveResumeNow();
    expect(readStoredSnap()).toEqual(previous);

    botsList.resolve({ bots: [makeBot("kami"), makeBot("slow")] });
    await run.store.resumed;
    await tick();
    // Now saving is active and keeps slow's draft alongside the new edit.
    expect(allDrafts()).toEqual({ kami: "premature edit", slow: "slow draft" });
    saveResumeNow();
    expect(readStoredSnap()?.drafts).toEqual({ kami: "premature edit", slow: "slow draft" });
  });

  it("works with no prior snapshot when the slow bot rejects with gateway_error", async () => {
    expect(local.getItem(RESUME_KEY)).toBeNull();
    const bridge: BridgeLike = {
      connect: async () => {},
      onAny: () => () => {},
      onStatus: () => () => {},
      request: (async (op: string, params: { bot?: string }) => {
        if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
        if (op === "bots.list") return { bots: [makeBot("kami"), makeBot("slow")] };
        if (op === "chat.open") {
          if (params.bot === "slow") throw { code: "gateway_error", message: "gateway hung" };
          return emptyOpen(params.bot!);
        }
        if (op === "thread.list") return { threads: [] };
        if (op === "elsewhere.list") return { sessions: [] };
        if (op === "routines.list") return { routines: [] };
        if (op === "automations.list") return { automations: [] };
        if (op === "models.options") return { providers: [], current: { model: "m", provider: "p", reasoning: "high" }, reasoning_levels: [] };
        return {};
      }) as BridgeLike["request"],
    };

    const first = bootWith(bridge);
    await first.store.resumed;
    await tick();
    setDraft("kami", "fresh draft");
    saveResumeNow();
    expect(readStoredSnap()?.drafts).toEqual({ kami: "fresh draft" });

    resetResumeBootForTest();
    clearDrafts();
    first.store.dispose();

    const second = bootWith(bridge);
    await second.store.resumed;
    expect(getDraft("kami")).toBe("fresh draft");
  });
});
