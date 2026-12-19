import { expect, it } from "vitest";
import { initialState, reduce, selectAsks, type AppState } from "./store";
import type { BridgeEvent } from "../lib/protocol";
import { botWork, scene, workWake } from "./avatarScene";
import { STALL_MS } from "./workStatus";

const start = () => reduce(initialState(), { type: "conn", status: "open", now: 1 });
const send = (s: AppState, now: number, event: string, data = {}) => reduce(s, {
  type: "event", ev: { bot: "kami", event, ...data } as BridgeEvent, now,
});

it.each([["terminal", "run"], ["patch", "write"], ["read_file", "read"], ["web_search", "search"], ["unknown", "focus"]])(
  "debounces %s and never replays ended steps", (name, pose) => {
    let s = send(start(), 10, "turn.start");
    s = send(s, 20, "tool.start", { tool_id: "t", name, detail: "read_file" });
    expect(scene(s.chats.kami, 269)).toEqual({ pose: "focus", wake: 270 });
    expect(scene(s.chats.kami, 270).pose).toBe(pose);
    s = send(s, 300, "tool.end", { tool_id: "t", name, ok: true });
    expect(scene(s.chats.kami, 301).pose).toBe("focus");
    expect(scene(s.chats.kami, 301 + STALL_MS).pose).toBeUndefined();
  },
);

it("prioritizes a thread request, without borrowing its pose for the main chat", () => {
  let s = send(start(), 10, "turn.start");
  s = send(s, 20, "turn.start", { session: "other" });
  s = send(s, 30, "tool.start", { session: "other", name: "patch", tool_id: "w", detail: "private" });
  const work = () => botWork(s, selectAsks(s), 500).get("kami");
  expect(scene(work()?.chat, 500).pose).toBe("write");
  s = send(s, 350, "approval.request", { session: "other", request_id: "ask", command: "ls", choices: ["once", "deny"] });
  expect(work()).toEqual({ waiting: true });
  expect(scene(s.chats.kami, 500).pose).toBe("focus");
  s = reduce(s, { type: "conn", status: "closed", now: 600 });
  expect(work()).toBeUndefined();
});

it("respects thread-list requests until the chat itself supplies live state", () => {
  let s = send(start(), 10, "turn.start");
  s.threads.kami = [{ thread: "docs", title: "", cwd: "", started_at: 0, running: true, needs: true, message_count: 0 }];
  expect(botWork(s, [], 11).get("kami")).toEqual({ waiting: true });
  s = send(s, 12, "turn.start", { session: "docs" });
  expect(botWork(s, [], 13).get("kami")?.chat).toBe(s.chats["fold:kami:docs"]);
});

it("schedules a return to an older live tool when the newer chat stalls", () => {
  let s = send(start(), 10, "turn.start");
  s = send(s, 20, "tool.start", { name: "terminal", tool_id: "run" });
  s = send(s, 500, "turn.start", { session: "other" });
  const work = botWork(s, [], 501);
  expect(work.get("kami")?.chat).toBe(s.chats["fold:kami:other"]);
  expect(workWake(work, 501)).toBe(500 + STALL_MS);
  const later = botWork(s, [], 500 + STALL_MS);
  expect(later.get("kami")?.chat).toBe(s.chats.kami);
  expect(workWake(later, 500 + STALL_MS)).toBeNull();
});

it("keeps an older open tool visible across a sub-threshold call", () => {
  let s = send(start(), 10, "turn.start");
  s = send(s, 20, "tool.start", { name: "terminal", tool_id: "run" });
  s = send(s, 500, "tool.start", { name: "read_file", tool_id: "read" });
  expect(scene(s.chats.kami, 520)).toEqual({ pose: "run", wake: 750 });
  s = send(s, 530, "tool.end", { name: "read_file", tool_id: "read", ok: true });
  expect(scene(s.chats.kami, 800)).toEqual({ pose: "run" });
});
