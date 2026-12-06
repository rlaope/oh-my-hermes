import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import Activity from "./Activity.slot";
import { parseOmhRecallStatus } from "./recallStatus";
import { BotRow } from "../../sidebar/BotRow";
import { initialState, reduce, type Turn } from "../../state/store";
import type { Bot, BridgeEvent } from "../../lib/protocol";

describe("parseOmhRecallStatus", () => {
  it("recognizes default ◫, legacy 🧠, Discord, Slack, custom symbol and bare OMH recall lines", () => {
    expect(parseOmhRecallStatus("◫ OMH — recalled 3 memories")).toEqual({ text: "OMH — recalled 3 memories" });
    expect(parseOmhRecallStatus("🧠 OMH — recalled 2 memories")).toEqual({ text: "OMH — recalled 2 memories" });
    expect(parseOmhRecallStatus("<:omh_book:123456789012345678> OMH — recalled 1 memory")).toEqual({
      text: "OMH — recalled 1 memory",
    });
    expect(parseOmhRecallStatus("<a:omh_book:123456789012345678> OMH — recalled 4 memories")).toEqual({
      text: "OMH — recalled 4 memories",
    });
    expect(parseOmhRecallStatus(":omh_book: OMH — recalled relevant memory")).toEqual({
      text: "OMH — recalled relevant memory",
    });
    expect(parseOmhRecallStatus("OMH — recalled 6 memories")).toEqual({ text: "OMH — recalled 6 memories" });
    expect(parseOmhRecallStatus("  ◫  OMH — recalled 1 memory  ")).toEqual({ text: "OMH — recalled 1 memory" });
  });

  it("ignores non-recall statuses and other providers", () => {
    expect(parseOmhRecallStatus("")).toBeNull();
    expect(parseOmhRecallStatus("Thinking…")).toBeNull();
    expect(parseOmhRecallStatus("Working…")).toBeNull();
    expect(parseOmhRecallStatus("Running git status")).toBeNull();
    expect(parseOmhRecallStatus("🧠 Honcho — recalled 2 memories")).toBeNull();
    expect(parseOmhRecallStatus("Reading OMH — recalled 2 memories")).toBeNull();
    expect(parseOmhRecallStatus("OMH — dreaming")).toBeNull();
  });
});

describe("OMH recall book icon rendering across Desktop surfaces", () => {
  it("renders the line-art open-book SVG in Activity without raw emoji or glyph", () => {
    const turn: Turn = {
      id: "t1",
      startedAt: Date.now() - 1000,
      status: "◫ OMH — recalled 3 memories",
      streaming: "",
      steps: [],
      skills: [],
    };
    const html = renderToStaticMarkup(
      createElement(Activity, { bot: "kami", item: { kind: "activity", id: "a1", ts: 1, turn }, live: true }),
    );
    expect(html).toContain('data-testid="omh-recall-status"');
    expect(html).toContain('class="omh-recall-ic"');
    expect(html).toContain("OMH — recalled 3 memories");
    expect(html).not.toContain("🧠");
    expect(html).not.toContain("◫");
  });

  it("renders the line-art open-book SVG in BotRow for both ◫ and legacy 🧠 recall statuses", () => {
    const bot = { name: "kami", display_name: "Kami", status: "online", running: true } as Bot;
    const now = Date.now();
    for (const raw of ["◫ OMH — recalled 2 memories", "🧠 OMH — recalled 2 memories"]) {
      let s = reduce(initialState(), { type: "event", ev: { event: "turn.start", bot: "kami" } as BridgeEvent, now: now - 1000 });
      s = reduce(s, { type: "event", ev: { event: "status", bot: "kami", text: raw } as BridgeEvent, now });
      const html = renderToStaticMarkup(
        createElement(BotRow, { bot, chat: s.chats.kami, unread: 0, active: false, onSelect: () => undefined }),
      );
      expect(html).toContain('data-testid="omh-recall-status"');
      expect(html).toContain('class="omh-recall-ic"');
      expect(html).toContain("OMH — recalled 2 memories");
      expect(html).not.toContain("🧠");
      expect(html).not.toContain("◫");
    }
  });

  it("does not replace idle assistant messages in BotRow with the live recall icon", () => {
    const bot = { name: "kami", display_name: "Kami", status: "online", running: false } as Bot;
    const now = Date.now();
    const s = reduce(initialState(), {
      type: "event",
      ev: { event: "message", bot: "kami", id: "m1", text: "OMH — recalled 2 memories earlier." } as BridgeEvent,
      now,
    });
    const html = renderToStaticMarkup(
      createElement(BotRow, { bot, chat: s.chats.kami, unread: 0, active: false, onSelect: () => undefined }),
    );
    expect(html).not.toContain('data-testid="omh-recall-status"');
    expect(html).toContain("OMH — recalled 2 memories earlier.");
  });
});
