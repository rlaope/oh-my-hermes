// A running turn read again mid-turn (chat.open after a background notice, a reconnect) keeps what the person sees
// still: the live block stays under the message steered into it, and a picture the person sent stays in its bubble.
import { describe, expect, it } from "vitest";
import { initialState, reduce, reduceQueue, type AppState, type SentFile } from "./store";
import type { BridgeEvent } from "../lib/protocol";

const T0 = 1_800_000_000_000;
type Row = { id: string; role: "user" | "assistant"; text: string; ts: number; steered?: boolean };
const opened = (running: boolean, extra: Row[] = []) => ({
  session_id: "s1",
  messages: [{ id: "h1", role: "user" as const, text: "hi", ts: T0 / 1000 - 100 }, ...extra],
  running,
  model: "m",
  provider: "p",
  reasoning: "high",
});
const ev = (s: AppState, e: Record<string, unknown>, now: number) => reduce(s, { type: "event", ev: { bot: "kami", ...e } as BridgeEvent, now });
const order = (s: AppState) => s.chats.kami.items.map((i) => `${i.kind}:${i.id}`);

it("streaming updates only the live activity, including when a held message follows it", () => {
  const openedChat = reduce(initialState(), { type: "chat.opened", bot: "kami", res: opened(false), now: T0 - 1000 });
  let s = ev(openedChat, { event: "turn.start" }, T0);
  expect(s.chats.kami.messages).toBe(openedChat.chats.kami.messages);
  s = reduce(s, { type: "local.user", bot: "kami", id: "next", text: "next up", now: T0 + 1, held: true });
  const before = s.chats.kami;
  expect(before.items.map((i) => i.kind)).toEqual(["user", "activity", "user"]);
  expect(before.messages.map((m) => m.text)).toEqual(["hi", "next up"]);
  for (const text of ["one", " two", "\n"]) {
    s = ev(s, { event: "delta", text }, T0 + 2);
    const c = s.chats.kami;
    expect(c.messages).toBe(before.messages);
    expect(c.items[0]).toBe(before.items[0]);
    expect(c.items[2]).toBe(before.items[2]);
    const activity = c.items[1];
    expect(activity.kind === "activity" && activity.turn).toBe(c.turn);
  }
  expect(before.turn?.streaming).toBe("");
  expect(s.chats.kami.turn?.streaming).toBe("one two\n");
  s = ev(s, { event: "turn.end", outcome: "done" }, T0 + 3);
  expect(s.chats.kami.messages.map((m) => m.text)).toEqual(["hi", "one two", "next up"]);
});

it("matches saved rows without rescanning the transcript for every id, keeping receipt times", () => {
  const messages = Array.from({ length: 250 }, (_, i): Row => ({
    id: "m" + i, role: i % 3 === 2 ? "assistant" : "user", text: String(i), ts: T0 / 1000 + i,
  }));
  const action = { type: "chat.opened" as const, bot: "kami", res: { ...opened(true), messages }, now: T0 + 300_000 };
  const first = reduce(initialState(), action);
  const chat = first.chats.kami;
  let reads = 0;
  const items = chat.items.map((row) => ({ ...row, get id() { reads++; return row.id; } }));
  const again = reduce({ ...first, chats: { kami: { ...chat, items } } }, action);
  expect(reads).toBeLessThan(10 * items.length);
  expect(again.chats.kami.items).toHaveLength(251);
  expect(again.chats.kami.items[0]).toMatchObject({ readAt: T0 + 2000 });
  expect(again.chats.kami.items[1]).toMatchObject({ readAt: T0 + 2000 });
  expect(again.chats.kami.items[249]).toMatchObject({ readAt: 0 });
});

it("places retained events after equal timestamps, including a history that came out of order", () => {
  const rows = [1, 2, 3].map((ts): Row => ({ id: "m" + ts, ts, text: String(ts), role: "assistant" }));
  const read = (s: AppState, messages: Row[]) => reduce(s, {
    type: "chat.opened", bot: "kami", res: { ...opened(false), messages }, now: T0,
  });
  const first = read(initialState(), rows);
  const items = [2, 2, 4].map((ts, i) => ({ kind: "system" as const, ts, id: "e" + i, text: "event" }));
  const state = { ...first, chats: { kami: { ...first.chats.kami, items } } };
  const ids = (history: Row[]) => read(state, history).chats.kami.items.map((i) => i.id);
  expect(ids(rows)).toEqual(["m1", "m2", "e0", "e1", "m3", "e2"]);
  expect(ids([rows[0], rows[2], rows[1]])).toEqual(["m1", "m3", "m2", "e0", "e1", "e2"]);
});

/** A turn with a tool step, and a message steered into it (Hermes took the steer). */
function steeredTurn(): AppState {
  let s = reduce(initialState(), { type: "chat.opened", bot: "kami", res: opened(false), now: T0 - 1000 });
  s = reduce(s, { type: "local.user", bot: "kami", id: "local-1", text: "run it", now: T0 - 500 });
  s = ev(s, { event: "turn.start" }, T0);
  s = ev(s, { event: "tool.start", tool_id: "t1", name: "terminal", detail: "ls" }, T0 + 100);
  s = reduce(s, { type: "local.user", bot: "kami", id: "local-2", text: "also this", now: T0 + 2000, held: true, steer: true });
  return { ...s, chats: { ...s.chats, kami: reduceQueue(s.chats.kami, { type: "queue.steered", bot: "kami", id: "local-2", ok: true, now: T0 + 2100 }) } };
}

it("counts only what the person sends or retries, not when it goes out, is taken, restored or read back", () => {
  let s = steeredTurn();
  const sends = () => s.chats.kami.sends;
  expect(sends()).toBe(2);
  s = reduce(s, { type: "local.user", bot: "kami", id: "local-3", text: "restored", now: T0 + 3000, held: true, silent: true });
  s = reduce(s, { type: "queue.take", bot: "kami", id: "local-3", now: T0 + 4000 });
  s = reduce(s, { type: "chat.opened", bot: "kami", res: opened(true), now: T0 + 5000 });
  s = reduce(s, { type: "send.failed", bot: "kami", id: "local-3", error: "no answer" });
  expect(sends()).toBe(2);
  s = reduce(s, { type: "send.retry", bot: "kami", id: "local-3" });
  expect(sends()).toBe(3);
});

describe("a re-read mid-turn keeps the live block where it was", () => {
  it("under the steered message, whether Hermes has saved that message yet or not", () => {
    const s = steeredTurn();
    expect(order(s).slice(-2)).toEqual(["user:local-2", "activity:kami-t1"]);
    // Hermes saved both messages: the history's steer row replaces the local one
    const saved = reduce(s, {
      type: "chat.opened",
      bot: "kami",
      res: opened(true, [
        { id: "h2", role: "user", text: "run it", ts: T0 / 1000 - 0.5 },
        { id: "h3", role: "user", text: "also this", ts: T0 / 1000 + 2.1, steered: true },
      ]),
      now: T0 + 3000,
      since: T0 + 2900,
    });
    expect(order(saved).slice(-2)).toEqual(["user:h3", "activity:kami-t1"]);
    // the steer is not in the transcript yet: the local row stays, and the live block stays under it
    const unsaved = reduce(s, { type: "chat.opened", bot: "kami", res: opened(true, [{ id: "h2", role: "user", text: "run it", ts: T0 / 1000 - 0.5 }]), now: T0 + 3000, since: T0 + 2900 });
    expect(order(unsaved).slice(-2)).toEqual(["user:local-2", "activity:kami-t1"]);
  });

  it("a turn with no steer keeps its live block after the message that started it", () => {
    let s = reduce(initialState(), { type: "chat.opened", bot: "kami", res: opened(false), now: T0 - 1000 });
    s = reduce(s, { type: "local.user", bot: "kami", id: "local-1", text: "run it", now: T0 - 500 });
    s = ev(s, { event: "turn.start" }, T0);
    s = ev(s, { event: "tool.start", tool_id: "t1", name: "terminal", detail: "ls" }, T0 + 100);
    s = reduce(s, { type: "chat.opened", bot: "kami", res: opened(true, [{ id: "h2", role: "user", text: "run it", ts: T0 / 1000 - 0.5 }]), now: T0 + 3000, since: T0 + 2900 });
    expect(order(s).slice(-2)).toEqual(["user:h2", "activity:kami-t1"]);
  });
});

describe("a picture the person sent stays through every re-read", () => {
  it("the second read keeps it as the first did", () => {
    const pic: SentFile = { name: "a.png", size: 10, kind: "image", url: "blob:pic" };
    let s = reduce(initialState(), { type: "chat.opened", bot: "kami", res: opened(false), now: T0 - 1000 });
    s = reduce(s, { type: "local.user", bot: "kami", id: "local-1", text: "look", now: T0, files: [pic] });
    const saved: Row[] = [{ id: "r7", role: "user", text: "look", ts: T0 / 1000 + 1 }];
    const files = (st: AppState) => st.chats.kami.items.find((i) => i.id === "r7" && i.kind === "user");
    s = reduce(s, { type: "chat.opened", bot: "kami", res: opened(true, saved), now: T0 + 3000, since: T0 + 2900 });
    expect(files(s)).toMatchObject({ files: [pic] });
    s = reduce(s, { type: "chat.opened", bot: "kami", res: opened(true, saved), now: T0 + 6000, since: T0 + 5900 });
    expect(files(s)).toMatchObject({ files: [pic] });
    // and the same object: the tile is not handed a new picture
    expect((files(s) as { files?: SentFile[] }).files?.[0]).toBe(pic);
  });

  it("a message Hermes queued keeps its picture as its row moves from the queue (q-) to the started (s-) and saved row", () => {
    const pic: SentFile = { name: "wiper.png", size: 10, kind: "image", url: "blob:w" };
    type Q = Row & { queued?: boolean };
    const read = (st: AppState, rows: Q[], at: number) =>
      reduce(st, { type: "chat.opened", bot: "kami", res: { ...opened(true), messages: [...opened(true).messages, ...rows] } as never, now: at, since: at - 100 });
    const mine = (st: AppState) => st.chats.kami.items.filter((i) => i.kind === "user" && i.text === "wiper photo");
    let s = reduce(initialState(), { type: "chat.opened", bot: "kami", res: opened(false), now: T0 - 1000 });
    s = reduce(s, { type: "local.user", bot: "kami", id: "local-1", text: "wiper photo", now: T0, files: [pic] });
    s = read(s, [{ id: "q-A", role: "user", text: "wiper photo", ts: T0 / 1000 + 1, queued: true }], T0 + 2000);
    expect(mine(s)).toEqual([expect.objectContaining({ id: "q-A", files: [pic] })]);
    // its turn started, Hermes has not saved it yet
    s = read(s, [{ id: "s-A", role: "user", text: "wiper photo", ts: T0 / 1000 + 1 }], T0 + 4000);
    expect(mine(s)).toEqual([expect.objectContaining({ id: "s-A", files: [pic] })]);
    // saved in the transcript
    s = read(s, [{ id: "h9", role: "user", text: "wiper photo", ts: T0 / 1000 + 5 }], T0 + 8000);
    expect(mine(s)).toEqual([expect.objectContaining({ id: "h9", files: [pic] })]);
  });
});
