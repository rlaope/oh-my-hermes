import { describe, expect, it } from "vitest";
import { buildThreadCache, CACHE_BOTS, CACHE_ROWS, fromCache, parseThreadCache, THREAD_CACHE_VERSION } from "./listCache";
import type { ThreadRow } from "./types";

const row = (thread: string, over: Partial<ThreadRow> = {}): ThreadRow => ({
  thread,
  title: `T ${thread}`,
  cwd: "/w/secret-folder",
  started_at: 100,
  running: true,
  needs: true,
  message_count: 9,
  preview: "the first message",
  ...over,
});

describe("thread list cache", () => {
  it("keeps only what a row needs and round-trips it", () => {
    const raw = buildThreadCache({ kami: [row("a", { split: true, last: 200 }), row("b")] });
    const back = parseThreadCache(raw, ["kami"]);
    expect(back).toEqual({
      kami: [
        { thread: "a", title: "T a", started_at: 100, split: true, last: 200 },
        { thread: "b", title: "T b", started_at: 100 },
      ],
    });
    expect(raw).not.toContain("secret-folder");
    expect(raw).not.toContain("first message");
  });

  it("drops bots that are gone, another version and bad values", () => {
    const raw = buildThreadCache({ kami: [row("a")], ghost: [row("g")] });
    expect(Object.keys(parseThreadCache(raw, ["kami", "friren"]))).toEqual(["kami"]);
    expect(parseThreadCache(JSON.stringify({ v: THREAD_CACHE_VERSION + 1, bots: { kami: [row("a")] } }), ["kami"])).toEqual({});
    expect(parseThreadCache("{not json", ["kami"])).toEqual({});
    expect(parseThreadCache(null, ["kami"])).toEqual({});
    const mixed = JSON.stringify({ v: THREAD_CACHE_VERSION, bots: { kami: [{ thread: "a", title: "x", started_at: 1 }, { thread: 5 }, { thread: "a", started_at: 2 }, "x"] } });
    expect(parseThreadCache(mixed, ["kami"])).toEqual({ kami: [{ thread: "a", title: "x", started_at: 1 }] });
  });

  it("is capped in rows per bot and in bots", () => {
    const many = Array.from({ length: CACHE_ROWS + 10 }, (_, i) => row(`t${i}`));
    const bots = Object.fromEntries(Array.from({ length: CACHE_BOTS + 5 }, (_, i) => [`b${i}`, many]));
    const back = parseThreadCache(buildThreadCache(bots), Object.keys(bots));
    expect(Object.keys(back).length).toBe(CACHE_BOTS);
    expect(back.b0.length).toBe(CACHE_ROWS);
  });

  it("draws a cached row as idle with no folder", () => {
    expect(fromCache({ thread: "a", title: "x", started_at: 1 })).toEqual({ thread: "a", title: "x", started_at: 1, cwd: "", running: false, needs: false, message_count: 0 });
  });
});
