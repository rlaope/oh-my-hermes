import { describe, expect, it } from "vitest";
import { activeMentionAt, applyMention, filterMentionOptions, splitMentions } from "./roomMentions";

const MEMBERS = [
  { handle: "hermes", display_name: "Hermes", profile: "default" },
  { handle: "kami", display_name: "Kami", profile: "kami" },
];

describe("roomMentions", () => {
  it("detects active @mention at start, after whitespace, and after Korean text", () => {
    expect(activeMentionAt("@he", 3)).toEqual({ start: 0, end: 3, query: "he" });
    expect(activeMentionAt("안녕 @ka", 6)).toEqual({ start: 3, end: 6, query: "ka" });
    expect(activeMentionAt("check (@", 8)).toEqual({ start: 7, end: 8, query: "" });
  });

  it("ignores emails and completed tokens after spaces", () => {
    expect(activeMentionAt("demo@example.com", 16)).toBeNull();
    expect(activeMentionAt("@kami check this", 16)).toBeNull();
  });

  it("filters members and @everyone by handle or display name", () => {
    expect(filterMentionOptions(MEMBERS, "", "All bots").map((o) => o.handle)).toEqual(["hermes", "kami", "everyone"]);
    expect(filterMentionOptions(MEMBERS, "ka", "All bots").map((o) => o.handle)).toEqual(["kami"]);
    expect(filterMentionOptions(MEMBERS, "every", "All bots").map((o) => o.handle)).toEqual(["everyone"]);
  });

  it("splices mention with trailing space and preserves surrounding text", () => {
    expect(applyMention("hi @he please", 3, 6, "hermes")).toEqual({
      nextText: "hi @hermes please",
      nextCaret: 10,
    });
    expect(applyMention("@ka", 0, 3, "kami")).toEqual({
      nextText: "@kami ",
      nextCaret: 6,
    });
  });

  it("highlights only known handles and @everyone/@all", () => {
    const known = new Set(["hermes", "kami"]);
    expect(splitMentions("hi @hermes and @everyone mail demo@example.com @unknown", known)).toEqual([
      { text: "hi ", mention: false },
      { text: "@hermes", mention: true },
      { text: " and ", mention: false },
      { text: "@everyone", mention: true },
      { text: " mail demo@example.com @unknown", mention: false },
    ]);
  });
});
