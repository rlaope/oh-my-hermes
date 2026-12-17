// The sidebar's work marks: a finished turn's ✓ (or ! stopped / failed) in the bot row's and a thread row's time
// slot, the quiet ("stalled") slot with a still ring, and the overview line above Needs you.
import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { BotRow, DoneMark } from "./BotRow";
import { initialState, reduce, type AppState, type Chat } from "../state/store";
import type { Bot, BridgeEvent } from "../lib/protocol";
import { STALL_MS } from "../state/workStatus";

const bot = { name: "friren", display_name: "Friren", status: "online", running: false } as Bot;
const ev = (s: AppState, e: Record<string, unknown>, now: number) => reduce(s, { type: "event", ev: { bot: "friren", ...e } as BridgeEvent, now });
const row = (chat: Chat | undefined) => renderToStaticMarkup(<BotRow bot={bot} chat={chat} unread={0} active={false} onSelect={() => undefined} />);

describe("bot row work marks", () => {
  it("a finished turn not yet looked at: ✓ and its length in the time slot", () => {
    const now = Date.now();
    let s = ev(initialState(), { event: "turn.start" }, now - 300_000);
    s = ev(s, { event: "turn.end", outcome: "done" }, now - 48_000);
    const html = row(s.chats.friren);
    expect(html).toContain('data-testid="bot-done"');
    expect(html).toContain("✓ 4m 12s");
    // the time slot keeps its id; the mark sits in it
    expect(html).toMatch(/data-testid="bot-time"[^>]*><span data-testid="bot-done"/);
  });

  it("stopped and failed read as a red ! and the word; seen or older than 30 minutes shows the time again", () => {
    const now = Date.now();
    const at = (outcome: string, ago: number) => ev(ev(initialState(), { event: "turn.start" }, now - ago - 10_000), { event: "turn.end", outcome }, now - ago).chats.friren;
    expect(row(at("interrupted", 1000))).toMatch(/data-outcome="interrupted"[^>]*><b aria-hidden="true">!<\/b> stopped/);
    expect(row(at("error", 1000))).toContain("failed");
    expect(row(at("done", 31 * 60_000))).not.toContain("bot-done");
    const seen = at("done", 1000);
    expect(row({ ...seen, lastDone: { ...seen.lastDone!, seen: true } })).not.toContain("bot-done");
  });

  it("quiet for 3 minutes: the slot says so and the ring stands still", () => {
    const now = Date.now();
    const s = ev(initialState(), { event: "turn.start" }, now - STALL_MS - 5_000);
    const html = row(s.chats.friren);
    expect(html).toContain('data-testid="bot-stalled"');
    expect(html).toContain("quiet 3m");
    expect(html).toMatch(/class="ui-ring still"[^>]*data-still="true"/);
    // a fresh event: busy again, the ring turns
    const live = row(ev(s, { event: "delta", text: "x" }, now).chats.friren);
    expect(live).not.toContain("bot-stalled");
    expect(live).not.toContain("ui-ring still");
  });

  it("a quiet row reads one state: no Thinking… and no typing dots, the last step or waiting on the model", () => {
    const now = Date.now();
    const s = ev(initialState(), { event: "turn.start" }, now - STALL_MS - 5_000);
    const html = row(s.chats.friren);
    expect(html).toContain("quiet 3m");
    expect(html).not.toContain("Thinking");
    expect(html).not.toContain('data-testid="bot-typing"');
    expect(html).toMatch(/data-testid="bot-sub">waiting on the model</);
    // a step said before the silence stays as the preview, still without dots
    const step = ev(ev(initialState(), { event: "turn.start" }, now - STALL_MS - 9_000), { event: "status", text: "Planning the release" }, now - STALL_MS - 5_000);
    const said = row(step.chats.friren);
    expect(said).toMatch(/data-testid="bot-sub">Planning the release</);
    expect(said).not.toContain('data-testid="bot-typing"');
    // not quiet: the live step with its dots, as before
    expect(row(ev(s, { event: "delta", text: "x" }, now).chats.friren)).toContain('data-testid="bot-typing"');
  });

  it("DoneMark on a thread row carries its own test id", () => {
    const html = renderToStaticMarkup(<DoneMark done={{ at: 0, ms: 5_000, outcome: "done", failedSteps: 0 }} testId="thread-done" slotId="thread-time" className="th-time" />);
    expect(html).toContain('data-testid="thread-done"');
    expect(html).toContain("th-time done ok");
  });
});
