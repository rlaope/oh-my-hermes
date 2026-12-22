import { describe, expect, it } from "vitest";
import { buildSideAnswer, parseBtwCommand } from "./SideQuestions";
import { findTurnMatches } from "./ChatMinimap";
import { estimateContextUsage } from "./ContextRing";
import { isLongPasteText, LONG_PASTE_CHARS, LONG_PASTE_LINES } from "./Composer";

describe("SideQuestions /btw parser, long-paste detection, minimap search & context estimate (rule 97)", () => {
  it("parses /btw side questions without capturing ordinary messages", () => {
    expect(parseBtwCommand("/btw what port is dev server on?")).toBe("what port is dev server on?");
    expect(parseBtwCommand("  /BTW  quick check")).toBe("quick check");
    expect(parseBtwCommand("/btw")).toBe("");
    expect(parseBtwCommand("/between lines")).toBeNull();
    expect(parseBtwCommand("normal prompt")).toBeNull();

    const answer = buildSideAnswer("quick check", {
      sessionTitle: "Claude Code",
      turnCount: 6,
      recentExcerpt: "Latest output summary",
    });
    expect(answer).toContain("Claude Code");
    expect(answer).toContain("Latest output summary");
  });

  it("detects long pastes by character count (>= 2000) or line count (>= 30)", () => {
    expect(isLongPasteText("short text")).toBe(false);
    expect(isLongPasteText("a".repeat(LONG_PASTE_CHARS - 1))).toBe(false);
    expect(isLongPasteText("a".repeat(LONG_PASTE_CHARS))).toBe(true);
    expect(isLongPasteText(Array(LONG_PASTE_LINES - 1).fill("line").join("\n"))).toBe(false);
    expect(isLongPasteText(Array(LONG_PASTE_LINES).fill("line").join("\n"))).toBe(true);
  });

  it("finds case-insensitive turn matches for conversation search and minimap", () => {
    const turns = [
      { id: "u0", role: "user" as const, text: "Check build error in Composer" },
      { id: "a1", role: "assistant" as const, text: "Fixed the build error." },
      { id: "u2", role: "user" as const, text: "Run tests now" },
      { id: "a3", role: "assistant" as const, text: "All tests pass without error." },
    ];
    expect(findTurnMatches(turns, "")).toEqual([]);
    expect(findTurnMatches(turns, "ERROR")).toEqual([0, 1, 3]);
    expect(findTurnMatches(turns, "composer")).toEqual([0]);
  });

  it("estimates context window usage cleanly across calm, warn, and high thresholds", () => {
    expect(estimateContextUsage(0, 100_000)).toEqual({ usedTokens: 0, limitTokens: 100_000, pct: 0, tone: "calm" });
    expect(estimateContextUsage(280_000, 100_000).tone).toBe("warn");
    expect(estimateContextUsage(360_000, 100_000).tone).toBe("high");
    expect(estimateContextUsage(1_000_000, 100_000).pct).toBe(100);
  });
});
