import { afterEach, expect, it, vi } from "vitest";
import { BridgeClient } from "../lib/bridge";
import type { BridgeEvent } from "../lib/protocol";
import { createStore, folderKey, selectAsks } from "./store";
import { STALL_MS } from "./workStatus";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

function fixture() {
  vi.useFakeTimers();
  const frames = new Map<number, FrameRequestCallback>();
  let id = 0;
  vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => {
    frames.set(++id, cb);
    return id;
  });
  vi.stubGlobal("cancelAnimationFrame", (n: number) => frames.delete(n));
  const frame = () => {
    for (const [n, cb] of [...frames]) if (frames.delete(n)) cb(Date.now());
  };
  const store = createStore(new BridgeClient());
  const event = (ev: BridgeEvent) => store.dispatch({ type: "event", ev, now: Date.now() });
  const append = (text: string) => event({ event: "delta", bot: "a", text });
  event({ event: "turn.start", bot: "a" });
  const text = () => store.getSnapshot().chats.a.turn?.streaming;
  const shown: (string | undefined)[] = [];
  const off = store.subscribeView(() => shown.push(text()));
  return { store, event, append, text, shown, off, frame, frames };
}

it("keeps isolated chunks immediate and shares one update across a burst without losing a store change", () => {
  const { store, append, text, shown, frame, frames } = fixture();
  const raw: (string | undefined)[] = [];
  store.subscribe(() => raw.push(text()));
  append("a");
  expect(shown).toEqual(["a"]);
  frame();
  append("b");
  expect(shown).toEqual(["a", "ab"]);
  for (const c of ["c", "d", "e"]) append(c);
  expect(text()).toBe("abcde");
  expect(raw).toEqual(["a", "ab", "abc", "abcd", "abcde"]);
  expect(shown).toEqual(["a", "ab"]);
  expect(frames.size).toBe(1);
  frame();
  for (let i = 0; i < 1000; i++) append("다");
  expect(shown).toEqual(["a", "ab", "abcde"]);
  frame();
  expect(shown).toEqual(["a", "ab", "abcde", "abcde" + "다".repeat(1000)]);
  frame();
  expect(frames.size).toBe(0);
  expect(vi.getTimerCount()).toBe(0);
});

it.each(["done", "error", "interrupted"] as const)("publishes %s immediately and leaves no stale frame", (outcome) => {
  const { store, append, event, shown, frames } = fixture();
  append("first");
  append(" second");
  event({ event: "turn.end", bot: "a", outcome });
  expect(shown).toEqual(["first", undefined]);
  const chat = store.getSnapshot().chats.a;
  expect(chat.lastTurn?.outcome).toBe(outcome);
  if (outcome === "done") expect(chat.messages.map((m) => m.text)).toEqual(["first second"]);
  expect(frames.size).toBe(0);
  expect(vi.getTimerCount()).toBe(0);
});

it("publishes status changes immediately and records every bare heartbeat while sharing frames", () => {
  const { store, append, event, shown } = fixture();
  const beat = () => event({ event: "thinking", bot: "a" });
  append("a");
  append("b");
  beat();
  expect(shown).toEqual(["a", "ab"]);
  expect(store.getState().chats.a.turn?.status).toBeTruthy();
  vi.advanceTimersByTime(3);
  beat();
  expect(shown).toHaveLength(2);
  expect(store.getState().chats.a.lastEventAt).toBe(Date.now());
  vi.setSystemTime(Date.now() + STALL_MS);
  beat();
  expect(shown).toHaveLength(3);
  event({ event: "thinking", bot: "a", text: "status detail" });
  expect(shown).toHaveLength(4);
  store.dispose();
});

it("does not hold back a thread's first chunk, an approval, or switching the open chat", () => {
  const { store, append, event, shown, frames } = fixture();
  const thread = { bot: "a", session: "thread" };
  event({ ...thread, event: "turn.start" });
  append("one");
  append(" two");
  event({ ...thread, event: "delta", text: "other" });
  expect(shown.at(-1)).toBe("one two");
  expect(store.getSnapshot().chats[folderKey("a", "thread")].turn?.streaming).toBe("other");
  append(" three");
  event({ event: "approval.request", bot: "a", request_id: "ask", title: "Confirm", command: "pwd", choices: ["once", "deny"] });
  expect(shown.at(-1)).toBe("one two three");
  expect(selectAsks(store.getSnapshot()).map((a) => a.item.request_id)).toEqual(["ask"]);
  append(" four");
  append(" five");
  store.dispatch({ type: "select", bot: "b" });
  expect(shown.at(-1)).toBe("one two three four five");
  expect(frames.size).toBe(0);
});

it("bounds pending work when frames stop, then cancels it on unsubscribe and disposal", () => {
  const { store, append, shown, off, frames } = fixture();
  append("a");
  append("b");
  vi.advanceTimersByTime(45);
  append("c");
  vi.advanceTimersByTime(5);
  expect(shown).toEqual(["a", "abc"]);
  expect(frames.size).toBe(0);
  append("d");
  append("e");
  off();
  expect(frames.size).toBe(0);
  expect(vi.getTimerCount()).toBe(0);
  const view = vi.fn();
  store.subscribeView(view);
  append("f");
  append("g");
  store.dispose();
  expect(view).toHaveBeenCalledTimes(1);
  expect(frames.size).toBe(0);
  expect(vi.getTimerCount()).toBe(0);
});

it("wakes avatar readers on bot list revisions and removal, never on answer chunks", () => {
  const { store, append } = fixture();
  const versions: (number | null | undefined)[] = [];
  const off = store.subscribeBots(() => versions.push(store.getState().bots[0]?.avatar_rev));
  const bot = { name: "a", display_name: "A", is_default: true, model: "m", provider: "p",
    description: "", status: "online" as const, running: false };
  store.dispatch({ type: "bots", bots: [{ ...bot, avatar_rev: 1 }] });
  append("a");
  append("b");
  store.dispatch({ type: "bots", bots: [{ ...bot, avatar_rev: 2 }] });
  store.dispatch({ type: "bots", bots: [] });
  off();
  store.dispatch({ type: "bots", bots: [bot] });
  expect(versions).toEqual([1, 2, undefined]);
});
