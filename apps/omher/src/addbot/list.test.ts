import { describe, expect, it } from "vitest";
import { GROUP_FROM, listable, listRows, matchesBot, prefixOf, SEARCH_FROM } from "./list";

const b = (name: string, display_name = name) => ({ name, display_name });

describe("the Add-bot list", () => {
  it("never lists OMH's own runtime profile", () => {
    expect(listable([b("omh-tui"), b("kami")]).map((x) => x.name)).toEqual(["kami"]);
    expect(listRows([b("omh-tui", "OMH TUI")], "omh")).toEqual([]);
  });

  it("folds a prefix with three or more members into one group where its first member was", () => {
    expect(GROUP_FROM).toBe(3);
    const bots = [b("kami"), b("h2h5-glm-omn"), b("rfaon"), b("h2h5-glm-van"), b("h2h5-kimi-omn"), b("ab-x"), b("ab-y")];
    const rows = listRows(bots);
    expect(rows.map((r) => (r.kind === "group" ? `${r.prefix}:${r.bots.length}` : r.bot.name))).toEqual([
      "kami", "h2h5:3", "rfaon", "ab-x", "ab-y",
    ]);
  });

  it("a search lists matches flat, by name or display name, every word, separators ignored", () => {
    const bots = [b("h2h5-glm-omn"), b("h2h5-glm-van"), b("h2h5-kimi-omn"), b("pr-bot", "PR Reviewer"), b("rfaon")];
    expect(listRows(bots, "kimi").map((r) => r.kind === "bot" && r.bot.name)).toEqual(["h2h5-kimi-omn"]);
    expect(listRows(bots, "glm van").map((r) => r.kind === "bot" && r.bot.name)).toEqual(["h2h5-glm-van"]);
    expect(listRows(bots, "h2h5glmomn").map((r) => r.kind === "bot" && r.bot.name)).toEqual(["h2h5-glm-omn"]);
    expect(listRows(bots, "reviewer").map((r) => r.kind === "bot" && r.bot.name)).toEqual(["pr-bot"]);
    expect(listRows(bots, "nothing")).toEqual([]);
    expect(matchesBot("  ", b("x"))).toBe(true);
  });

  it("the prefix is the part before the first dash", () => {
    expect(prefixOf("h2h5-dsv4-omn")).toBe("h2h5");
    expect(prefixOf("kami")).toBeNull();
    expect(prefixOf("-x")).toBeNull();
    expect(SEARCH_FROM).toBe(8);
  });
});
