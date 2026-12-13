import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ChatItem } from "../../state/store";

const chats: Record<string, unknown> = {};
const getState = vi.fn(() => ({ chats }));
vi.mock("../../state/store", () => ({ getStore: () => ({ getState }) }));

const { chatMessages, chatSnapshot } = await import("./callChat");

const msg = (kind: "user" | "assistant", id: string, text: string) => ({ kind, id, ts: 0, text }) as ChatItem;

describe("a voice call's chat poll", () => {
  beforeEach(() => {
    for (const key of Object.keys(chats)) delete chats[key];
  });

  it("reads only its own chat and reuses the history scan while a reply streams", () => {
    const items = [msg("user", "u1", "hi"), msg("assistant", "a1", "one"), { kind: "progress", id: "p", ts: 0, text: "x" } as ChatItem,
      msg("assistant", "a2", "two")];
    const filter = vi.spyOn(items, "filter");
    const iterate = vi.spyOn(items, Symbol.iterator);
    chats.k = { items, turn: { streaming: "Hel", steps: [{ name: "search", endedAt: 1 }, { name: "read" }] } };
    chats.other = { items: [msg("assistant", "x", "other bot")], turn: null };
    const first = chatSnapshot("k");
    expect(first).toMatchObject({ running: true, streaming: "Hel", activeTool: "read", assistantCount: 2 });
    expect(first?.lastAssistant?.id).toBe("a2");
    expect(first).not.toHaveProperty("messages");
    chats.k = { items, turn: { streaming: "Hello", steps: [] } };
    for (let tick = 0; tick < 20; tick += 1) chatSnapshot("k");
    expect(iterate).toHaveBeenCalledTimes(1);
    expect(filter).not.toHaveBeenCalled();
    expect(chatSnapshot("k")).toMatchObject({ streaming: "Hello", activeTool: null, assistantCount: 2 });
  });

  it("recounts when the chat's items change and reads nothing for a missing key", () => {
    const before = [msg("assistant", "a1", "one")];
    chats.k = { items: before, turn: null };
    expect(chatSnapshot("k")).toMatchObject({ running: false, assistantCount: 1 });
    chats.k = { items: [...before, msg("user", "u2", "more"), msg("assistant", "a2", "two")], turn: null };
    expect(chatSnapshot("k")).toMatchObject({ assistantCount: 2, lastAssistant: { id: "a2" } });
    expect(chatSnapshot("gone")).toBeNull();
    expect(chatMessages("gone")).toEqual([]);
  });

  it("builds the live history from user and assistant rows only", () => {
    chats.k = { items: [msg("user", "u1", "hi"), { kind: "progress", id: "p", ts: 0, text: "x" } as ChatItem, msg("assistant", "a1", "yo")], turn: null };
    expect(chatMessages("k").map((m) => [m.kind, m.text])).toEqual([["user", "hi"], ["assistant", "yo"]]);
  });
});
