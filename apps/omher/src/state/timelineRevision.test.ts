import { expect, it } from "vitest";
import type { BridgeEvent } from "../lib/protocol";
import { answerSoFar, folderKey, initialState, reduce, selectAsks, timelineRevision, type AppState } from "./store";

const time = 1_800_000_000_000;
function event(state: AppState, ev: BridgeEvent, now = time) {
  return reduce(state, { type: "event", ev, now });
}
const start = () => event(initialState(), { event: "turn.start", bot: "bot" });
const append = (state: AppState, text: string) => event(state, { event: "delta", bot: "bot", text });

it("keeps the displayed rows stable between complete lines while raw snapshots receive each chunk", () => {
  const messages = Array.from({ length: 500 }, (_, i) => ({
    id: String(i), role: i % 2 ? "assistant" as const : "user" as const, text: "entry " + i, ts: time / 1000 - 500 + i,
  }));
  const loaded = reduce(initialState(), {
    type: "chat.opened", bot: "bot", now: time,
    res: { session_id: "s", messages, running: false, model: "m", provider: "p", reasoning: "high" },
  });
  let state = event(loaded, { event: "turn.start", bot: "bot" });
  const before = state.chats.bot;
  const revision = timelineRevision(before);
  let raw = "";
  let visible = "";
  let changes = 0;
  for (let i = 1; i <= 180; i++) {
    const text = i % 11 ? "가" : "\n";
    raw += text;
    state = event(state, { event: "delta", bot: "bot", text }, time + i);
    const chat = state.chats.bot;
    expect(timelineRevision(chat)).toBe(revision);
    expect(chat.turn!.streaming).toBe(raw);
    expect(chat.lastEventAt).toBe(time + i);
    expect(chat.items.at(-1)).toMatchObject({ kind: "activity", turn: { streaming: raw } });
    const next = answerSoFar(chat.turn!);
    if (next !== visible) changes++;
    visible = next;
    expect(visible).toBe(raw.slice(0, raw.lastIndexOf("\n") + 1).trimEnd());
  }
  expect(changes).toBe(16);
  expect(before.turn!.streaming).toBe("");
  expect(timelineRevision(before)).toBe(revision);
  const done = event(state, { event: "turn.end", bot: "bot", outcome: "done" });
  expect(timelineRevision(done.chats.bot)).not.toBe(revision);
  expect(done.chats.bot.messages.at(-1)?.text).toBe(raw);
});

it("refreshes rows immediately for status, prompts, held messages, progress, and the end of a turn", () => {
  let state = append(start(), "answer");
  let revision = timelineRevision(state.chats.bot);
  const changed = (next: AppState) => {
    const current = timelineRevision(next.chats.bot);
    expect(current).not.toBe(revision);
    state = next;
    revision = current;
  };
  changed(event(state, { event: "status", bot: "bot", text: "Looking up context" }));
  changed(event(state, { event: "approval.request", bot: "bot", request_id: "req", title: "Confirm", command: "pwd", choices: ["once"] }));
  changed(reduce(state, { type: "approval.resolved", bot: "bot", request_id: "req", choice: "once" }));
  changed(reduce(state, { type: "local.user", bot: "bot", id: "q", text: "later", now: time + 1, held: true }));
  changed(event(state, { event: "progress", bot: "bot", id: "p", text: "answer", already_streamed: true }));
  expect(answerSoFar(state.chats.bot.turn!)).toBe("");
  const more = append(append(state, "next"), "\n");
  expect(timelineRevision(more.chats.bot)).toBe(revision);
  expect(answerSoFar(more.chats.bot.turn!)).toBe("next");
  changed(event(more, { event: "turn.end", bot: "bot", outcome: "interrupted" }));
  changed(event(state, { event: "turn.start", bot: "bot" }));
});

it("never shares a timeline revision with a thread, a replaced transcript or a different bot", () => {
  let state = start();
  const main = timelineRevision(state.chats.bot);
  const thread = { bot: "bot", session: "story" };
  const key = folderKey(thread.bot, thread.session);
  state = event(state, { ...thread, event: "turn.start" });
  state = event(state, { event: "turn.start", bot: "other" });
  const threadRevision = timelineRevision(state.chats[key]);
  expect(new Set([main, threadRevision, timelineRevision(state.chats.other), timelineRevision(undefined)]).size).toBe(4);
  state = event(state, { ...thread, event: "delta", text: "thread only" });
  expect(timelineRevision(state.chats.bot)).toBe(main);
  expect(timelineRevision(state.chats[key])).toBe(threadRevision);
  expect(timelineRevision({ ...state.chats.bot, items: [] })).not.toBe(main);
});

it("keeps bot and thread rows and the global ask list stable while only the heartbeat clock changes", () => {
  const thread = { bot: "bot", session: "story" };
  const key = folderKey(thread.bot, thread.session);
  let state = event(start(), { ...thread, event: "turn.start" });
  state = event(state, { event: "approval.request", bot: "bot", request_id: "a", title: "Confirm", command: "pwd", choices: ["once"] });
  const starting = timelineRevision(state.chats[key]);
  state = event(state, { ...thread, event: "thinking" }, time + 1);
  const revision = timelineRevision(state.chats[key]);
  expect(revision).not.toBe(starting);
  const before = state;
  const waiting = selectAsks(before);
  expect(waiting.map((a) => a.item.request_id)).toEqual(["a"]);
  for (let i = 2; i <= 60; i++) {
    state = event(state, { ...thread, event: "thinking" }, time + i);
    expect(state.chats[key].lastEventAt).toBe(time + i);
    expect(state.chats[key].turn).toBe(before.chats[key].turn);
    expect(timelineRevision(state.chats[key])).toBe(revision);
    expect(selectAsks(state)).toBe(waiting);
  }
  expect(before.chats[key].lastEventAt).toBe(time + 1);
  state = event(state, { ...thread, event: "thinking", text: "new details" });
  expect(timelineRevision(state.chats[key])).not.toBe(revision);
  expect(state.chats[key].turn?.thinking).toBe("new details");
  state = reduce(state, { type: "approval.resolved", bot: "bot", request_id: "a", choice: "once" });
  expect(selectAsks(state)).toEqual([]);
});
