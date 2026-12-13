import { describe, expect, it, vi } from "vitest";
import { answerSoFar, initialState, reduce, type AppState, type Turn } from "./store";
import * as threads from "../threads/types";
import type { BridgeEvent } from "../lib/protocol";

const apply = (s: AppState, ev: BridgeEvent) => reduce(s, { type: "event", ev, now: 1_800_000_000_000 });
const start = () => apply(initialState(), { event: "turn.start", bot: "bot" });
const append = (s: AppState, text: string) => apply(s, { event: "delta", bot: "bot", text });
const live = (s: AppState) => s.chats.bot.turn!;

// One full parse per snapshot. This intentionally keeps the original split-and-join algorithm as a reference.
function reference(t: Turn): string {
  const text = threads.hideSplitBlocks(t.streaming.slice(t.cut ?? 0).trimStart());
  const lines = text.split("\n");
  lines.pop();
  let open = -1;
  lines.forEach((line, i) => {
    if (/^\s*(```|~~~)/.test(line)) open = open < 0 ? i : -1;
  });
  return lines.slice(0, open < 0 ? lines.length : open).join("\n").trimEnd();
}

describe("live answer preview", () => {
  it("does not re-run the thread-block parser on every ordinary delta", () => {
    const spy = vi.spyOn(threads, "hideSplitBlocks");
    try {
      let s = append(start(), "visible\n".repeat(1000));
      const shown = answerSoFar(live(s));
      spy.mockClear();
      for (const ch of "part of a line") {
        s = append(s, ch);
        expect(answerSoFar(live(s))).toBe(shown);
      }
      expect(spy).not.toHaveBeenCalled();
    } finally {
      spy.mockRestore();
    }
  });

  it.each([1, 2, 7, 39])("matches whole-line rendering at every %i-character boundary, even in partial fences", (width) => {
    const message = [
      "  \r\n   안녕하세요 👋\t", "   ", "   ~~~js", "const a = 1;", "~~~", "more", "", "",
      "    ```", "example", "```", "````md", "```omher-thread", "quoted", "```", "````",
      "```omher-thread-route", '{"thread":"t1"}', "```", "after", '```omher-thread {"title":"x"}```', "last", "",
    ].join("\r\n");
    let s = start();
    for (let i = 0; i < message.length; i += width) {
      s = append(s, message.slice(i, i + width));
      expect(answerSoFar(live(s))).toBe(reference(live(s)));
    }
  });

  it("keeps snapshots independent through skipped renders, cut changes, branches and a final message", () => {
    const first = append(start(), "Done.\n\n```sh\n");
    expect(answerSoFar(live(first))).toBe("Done.");
    const second = append(append(first, "ls\n"), "```\n");
    expect(answerSoFar(live(second))).toBe("Done.\n\n```sh\nls\n```");
    expect(answerSoFar(live(append(first, "other\n")))).toBe("Done.");
    const sealed = apply(second, { event: "progress", bot: "bot", id: "p1", text: "Done.", already_streamed: false });
    expect(answerSoFar(live(sealed))).toBe("");
    const after = append(sealed, "  New line:\nnext ");
    expect(answerSoFar(live(after))).toBe("New line:");
    const final = apply(after, { event: "message", bot: "bot", id: "m", text: "Final." });
    expect(answerSoFar(live(final))).toBe("");
    expect(answerSoFar(live(first))).toBe("Done.");
  });
});

it("checks history only once for a continuing identified segment and rejects replays after its seal", () => {
  const first = start();
  let reads = 0;
  const row = { get kind() { reads++; return "system" as const; }, id: "old", text: "past", ts: 1 };
  const chat = first.chats.bot;
  let s = { ...first, chats: { ...first.chats, bot: { ...chat, items: [row, ...chat.items] } } } as AppState;
  const chunk = (state: AppState, id: string) => apply(state, { event: "delta", bot: "bot", text: "a", segment_id: id });
  s = chunk(s, "s1");
  expect(reads).toBeGreaterThan(0);
  reads = 0;
  for (let i = 0; i < 50; i++) s = chunk(s, "s1");
  expect(reads).toBe(0);
  expect(live(s).streaming).toBe("a".repeat(51));
  s = apply(s, { event: "progress", bot: "bot", id: "s1", text: "a".repeat(51), already_streamed: true });
  const next = chunk(s, "s2");
  expect(live(chunk(next, "s1")).streaming).toBe("a".repeat(52));
  expect(live(chunk(s, "s1")).streaming).toBe("a".repeat(51));
});
