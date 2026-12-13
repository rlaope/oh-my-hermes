import { describe, expect, it } from "vitest";
import type { BridgeEvent } from "../../lib/protocol";
import { initialState, reduce, type AppState } from "../../state/store";
import { assistantsOf } from "./assistantSummary";

let clock = 1_800_000_000_000;
const apply = (s: AppState, ev: BridgeEvent) => reduce(s, { type: "event", ev, now: (clock += 10) });

describe("a voice call's reply summary under the real reducer", () => {
  it("survives streamed deltas that copy the chat's items to patch the live activity row", () => {
    let s = apply(initialState(), { event: "turn.start", bot: "bot" });
    s = apply(s, { event: "message", bot: "bot", id: "a1", text: "First answer" });
    s = apply(s, { event: "turn.end", bot: "bot", outcome: "done" });
    s = apply(s, { event: "turn.start", bot: "bot" });
    s = apply(s, { event: "tool.start", bot: "bot", tool_id: "t1", name: "search", detail: "docs" });
    s = apply(s, { event: "delta", bot: "bot", text: "Work" });
    expect(s.chats.bot.items.some((it) => it.kind === "activity")).toBe(true);
    const summary = assistantsOf(s.chats.bot.items);
    expect(summary).toMatchObject({ assistantCount: 1, lastAssistant: { id: "a1", text: "First answer" } });
    for (const piece of ["ing ", "on ", "it."]) {
      const before = s.chats.bot.items;
      s = apply(s, { event: "delta", bot: "bot", text: piece });
      // the live activity row is patched, so each delta is a new items array…
      expect(s.chats.bot.items).not.toBe(before);
      // …whose summary is carried over, not recounted
      expect(assistantsOf(s.chats.bot.items)).toBe(summary);
    }
    expect(s.chats.bot.turn?.streaming).toBe("Working on it.");
    s = apply(s, { event: "message", bot: "bot", id: "a2", text: "Working on it." });
    s = apply(s, { event: "turn.end", bot: "bot", outcome: "done" });
    expect(assistantsOf(s.chats.bot.items)).toMatchObject({ assistantCount: 2, lastAssistant: { id: "a2" } });
  });
});
