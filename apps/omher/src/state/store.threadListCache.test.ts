// The sidebar's thread rows across a reload (thread-list-reload.md P0-1, P0-2, P1-4): the rows saved from the last
// listing are drawn before thread.list answers and its answer replaces them; a failing thread.list is asked again a
// few times, keeps the rows held, then shows the failed line (and stops asking); the thread that was open opens again.
import { expect, it } from "vitest";
import { createStore, THREAD_RETRY_MS, type BridgeLike } from "./store";
import type { ThreadCache, ThreadCacheMap } from "../threads/listCache";
import type { ThreadRow } from "../threads/types";
import type { ResumeSnap } from "../app/resume";

const row = (thread: string, title: string): ThreadRow => ({ thread, title, cwd: "/w", started_at: 1, running: false, needs: false, message_count: 0 });

function gate() {
  let release!: () => void;
  const wait = new Promise<void>((resolve) => { release = resolve; });
  return { release, wait };
}

function fixture(o: { saved?: ThreadCacheMap; listed?: ThreadRow[]; fails?: number; wait?: Promise<void>; openError?: string; resume?: Partial<ResumeSnap> } = {}) {
  const calls: string[] = [];
  const opened: string[] = [];
  const listing = gate();
  let listed = false;
  let fails = o.fails ?? 0;
  const saves: Record<string, ThreadRow[]> = {};
  const cache: ThreadCache = {
    read: (bots) => Object.fromEntries(Object.entries(o.saved ?? {}).filter(([b]) => bots.includes(b))),
    save: (bot, rows) => void (saves[bot] = [...rows]),
  };
  const bridge: BridgeLike = {
    connect: async () => {},
    onAny: () => () => {},
    onStatus: () => () => {},
    request: (async (op: string, p: { thread?: string }) => {
      calls.push(op);
      if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
      if (op === "bots.list")
        return { bots: [{ name: "kami", display_name: "Kami", is_default: false, model: "m", provider: "p", description: "", status: "online", running: false }] };
      if (op === "chat.open") return { session_id: "s-kami", messages: [], running: false, lost: [], model: "m", provider: "p", reasoning: "high" };
      if (op === "thread.list") {
        listing.release();
        await o.wait;
        if (fails !== 0) {
          fails -= 1;
          throw { code: "gateway_error", message: "session.list timed out" };
        }
        listed = true;
        return { threads: o.listed ?? [] };
      }
      if (op === "thread.open") {
        opened.push(p.thread!);
        if (!listed) throw { code: "not_found", message: "no such thread" };
        if (o.openError) throw { code: "gateway_error", message: o.openError };
        return { thread: p.thread, session_id: p.thread, title: "", cwd: "/w", messages: [], running: false, lost: [], model: "m", provider: "p", reasoning: "" };
      }
      if (op === "elsewhere.list") return { sessions: [] };
      if (op === "routines.list") return { routines: [] };
      if (op === "automations.list") return { automations: [] };
      if (op === "models.options") return { providers: [], current: { model: "m", provider: "p", reasoning: "high" }, reasoning_levels: [] };
      return {};
    }) as BridgeLike["request"],
  };
  const resume = o.resume
    ? (): ResumeSnap => ({ v: 1, at: 1, bot: "kami", view: "chat", session: null, thread: null, panelOpen: false, panelTab: "details", runsFull: false, runId: null, drafts: {}, sessions: [], ...o.resume })
    : undefined;
  const store = createStore(bridge, { threadCache: cache, resume });
  return { store, opened, listing: listing.wait, saves, listCalls: () => calls.filter((c) => c === "thread.list").length };
}
const settle = (ms = 60) => new Promise((r) => setTimeout(r, ms));
const titles = (rows: ThreadRow[] | undefined) => (rows ?? []).map((r) => r.title);

it("draws the saved rows before thread.list answers, then the answer replaces them", async () => {
  const list = gate();
  const f = fixture({ saved: { kami: [{ thread: "a", title: "Old A", started_at: 1 }, { thread: "gone", title: "Gone", started_at: 1 }] }, listed: [row("a", "New A"), row("b", "B")], wait: list.wait });
  const init = f.store.actions.init();
  await f.listing;
  // thread.list has not answered: the saved rows show
  expect(f.listCalls()).toBe(1);
  expect(titles(f.store.getState().threads.kami)).toEqual(["Old A", "Gone"]);
  list.release();
  await init;
  // the bridge's answer replaces them: a row it no longer lists is gone
  expect(titles(f.store.getState().threads.kami)).toEqual(["New A", "B"]);
  expect(f.saves.kami.map((r) => r.thread)).toEqual(["a", "b"]);
  expect(f.store.getState().threadsFailed.kami).toBeUndefined();
});

it("a failing thread.list keeps the rows, asks again a few times, then shows the failed line and stops; Retry reads it", async () => {
  const f = fixture({ saved: { kami: [{ thread: "a", title: "A", started_at: 1 }] }, listed: [row("a", "A"), row("b", "B")], fails: -1 });
  await f.store.actions.init();
  // first ask + one per retry wait, then it gives up
  expect(f.listCalls()).toBe(1 + THREAD_RETRY_MS.length);
  expect(titles(f.store.getState().threads.kami)).toEqual(["A"]);
  expect(f.store.getState().threadsFailed.kami).toBe(true);
  // no loop: nothing more is asked while nobody presses Retry
  await settle(THREAD_RETRY_MS[THREAD_RETRY_MS.length - 1] + 200);
  expect(f.listCalls()).toBe(1 + THREAD_RETRY_MS.length);
}, 15_000);

it("Retry clears the line and the answer replaces the held rows", async () => {
  const f = fixture({ saved: { kami: [{ thread: "a", title: "A", started_at: 1 }] }, listed: [row("a", "A"), row("b", "B")], fails: 1 + THREAD_RETRY_MS.length, resume: { thread: "a" } });
  await f.store.actions.init();
  expect(f.store.getState().threadsFailed.kami).toBe(true);
  expect(f.opened).toEqual([]);
  await f.store.actions.retryThreads("kami");
  expect(f.store.getState().threadsFailed.kami).toBeUndefined();
  expect(f.opened).toEqual(["a"]);
  expect(f.store.getState().chats["fold:kami:a"]?.loaded).toBe(true);
  expect(titles(f.store.getState().threads.kami)).toEqual(["A", "B"]);
}, 15_000);

it("one failure then an answer: the retry reads the list, no line", async () => {
  const f = fixture({ listed: [row("a", "A")], fails: 1 });
  await f.store.actions.init();
  expect(f.listCalls()).toBe(2);
  expect(titles(f.store.getState().threads.kami)).toEqual(["A"]);
  expect(f.store.getState().threadsFailed.kami).toBeUndefined();
}, 10_000);

const saved = { kami: [row("a", "A"), row("b", "B")] };

it("selects a cached thread immediately, but opens it only once the bridge has listed it", async () => {
  const list = gate();
  const f = fixture({ saved, listed: saved.kami, wait: list.wait, resume: { thread: "a" } });
  const init = f.store.actions.init();
  await f.listing;
  expect(f.store.getState().ui.thread).toBe("a");
  expect(f.opened).toEqual([]);
  expect(f.store.getState().chats["fold:kami:a"]?.openError).toBeFalsy();
  list.release();
  await init;
  expect(f.store.getState().ui.thread).toBe("a");
  expect(f.opened).toEqual(["a"]);
  expect(f.store.getState().chats["fold:kami:a"]?.loaded).toBe(true);
  expect(f.store.getState().chats["fold:kami:a"]?.openError).toBeFalsy();
});

it("a click on another cached row wins during discovery and shares the busy thread's automatic open", async () => {
  const list = gate();
  const f = fixture({ saved, listed: [row("a", "A"), { ...row("b", "B"), running: true }], wait: list.wait, resume: { thread: "a" } });
  const init = f.store.actions.init();
  await f.listing;
  const click = f.store.actions.openThread("kami", "b");
  expect(f.store.getState().ui.thread).toBe("b");
  expect(f.opened).toEqual([]);
  list.release();
  await Promise.all([init, click]);
  expect(f.listCalls()).toBe(1);
  expect(f.opened).toEqual(["b"]);
  expect(f.store.getState().ui.thread).toBe("b");
  expect(f.store.getState().chats["fold:kami:b"]?.loaded).toBe(true);
});

it("returning to the main chat while the list is pending cancels a cached selection", async () => {
  const list = gate();
  const f = fixture({ saved, listed: saved.kami, wait: list.wait, resume: { thread: "a" } });
  const init = f.store.actions.init();
  await f.listing;
  await f.store.actions.openThread("kami", null);
  list.release();
  await init;
  expect(f.opened).toEqual([]);
  expect(f.store.getState().ui.thread).toBeNull();
});

it("a cached preview waits for discovery without changing the selection or opening a removed thread", async () => {
  const list = gate();
  const f = fixture({ saved, listed: [row("a", "A")], wait: list.wait });
  const init = f.store.actions.init();
  await f.listing;
  const show = f.store.actions.peekThread("kami", "a");
  const removed = f.store.actions.peekThread("kami", "b");
  expect(f.opened).toEqual([]);
  list.release();
  await Promise.all([init, show, removed]);
  expect(f.listCalls()).toBe(1);
  expect(f.opened).toEqual(["a"]);
  expect(f.store.getState().ui.thread).toBeNull();
});

it("an actual open failure after discovery stays visible without an automatic second open", async () => {
  const f = fixture({ saved, listed: saved.kami, resume: { thread: "a" }, openError: "gateway timeout" });
  await f.store.actions.init();
  expect(f.opened).toEqual(["a"]);
  expect(f.store.getState().chats["fold:kami:a"]?.openError).toContain("gateway timeout");
});

it("with nothing saved, the open thread opens once thread.list lists it; one it no longer lists does not", async () => {
  const f = fixture({ listed: [row("a", "A")], resume: { thread: "a" } });
  await f.store.actions.init();
  expect(f.store.getState().ui.thread).toBe("a");
  const g = fixture({ saved: { kami: [{ thread: "x", title: "X", started_at: 1 }] }, listed: [row("a", "A")], resume: { thread: "x" } });
  await g.store.actions.init();
  expect(g.opened).toEqual([]);
  expect(g.store.getState().ui.thread).toBeNull();
  expect(titles(g.store.getState().threads.kami)).toEqual(["A"]);
});
