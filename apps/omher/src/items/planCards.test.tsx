import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { Bot } from "../lib/protocol";
import type { AgentRun, AgentRunSummary } from "../lib/runs";

let listed: AgentRunSummary[] = [];
vi.mock("../runs/live", () => ({ useBotRuns: () => ({ runs: listed }), refreshRuns: async () => undefined }));

import { PlanCards, PlanDoneMeans } from "./PlanCards";

// The runs `tests/test_omher_criteria_parity.py` pins against OMH's `criteria_view`, as the bridge sends them.
const fixture = JSON.parse(readFileSync(fileURLToPath(new URL("../lib/__fixtures__/dag-criteria.json", import.meta.url)), "utf-8")) as {
  runs: AgentRun[];
  words: Record<string, { count: string; criteria: Record<string, string> } | null>;
};
const runOf = (name: string) => fixture.runs.find((r) => r.id.endsWith(`/${name}`))!;
const summaryOf = (name: string): AgentRunSummary => {
  const { nodes, ...rest } = runOf(name);
  return { ...rest, counts: { nodes: nodes.length, done: nodes.filter((n) => n.state === "done").length, running: 0, failed: 0 } };
};
const BOT = { name: "kami" } as Bot;
const cards = (runs: AgentRunSummary[]) => {
  listed = runs;
  return renderToStaticMarkup(<PlanCards bot={BOT} />);
};
const subOf = (html: string) => html.match(/<span class="it-plan-sub">(.*?)<\/span><\/button>/)![1].replace(/<[^>]+>/g, "");
const doneMeans = (name: string) => renderToStaticMarkup(<PlanDoneMeans criteria={runOf(name).criteria ?? []} />);

describe("a plan card", () => {
  it("adds OMH's criteria count after the node count", () => {
    for (const name of ["mixed", "rerun-met", "rerun-unread", "superseded", "extended", "checked-failed", "checked-accepted", "checked-ssh"]) {
      const html = cards([summaryOf(name)]);
      expect(html.match(/data-testid="items-plan-criteria-count">(.*?)</)![1], name).toBe(fixture.words[name]!.count);
      expect(subOf(html), name).toMatch(new RegExp(`^\\S.* · \\d+/\\d+ done · ${fixture.words[name]!.count}$`));
    }
    // done with a criterion unmet and done with every one met read differently on the list, without opening a card
    const both = cards([{ ...summaryOf("rerun-met"), id: "dag:s/a", criteriaCount: { met: 1, total: 2 } }, summaryOf("rerun-met")]);
    expect([...both.matchAll(/data-testid="items-plan-criteria-count">(.*?)</g)].map((m) => m[1])).toEqual(["1/2 criteria met", "2/2 criteria met"]);
  });
  it("is as before for a run without criteria and for an older bridge that sends no count", () => {
    const plain = cards([summaryOf("no-criteria")]);
    expect(plain).not.toContain("items-plan-criteria-count");
    expect(subOf(plain)).toBe("Completed · 2/2 done");
    const { criteriaCount: _count, ...older } = summaryOf("mixed");
    const html = cards([{ ...older, criteria: older.criteria!.map(({ id, text }) => ({ id, text })) }]);
    expect(html).not.toContain("items-plan-criteria-count");
    expect(subOf(html)).toBe("Needs repair · 1/2 done");
  });
});

describe("Done means", () => {
  it("shows the run status and names the source even when the attempt reported met", () => {
    const html = doneMeans("checked-failed");
    expect(html).toContain('title="Read from verify node check, attempt 1"');
    expect(html).toContain("</i> unobserved</span>");
    expect(html).toContain("OMH’s criteria view can differ from the verify node’s report.");
    expect(html).not.toContain("Status as the verify node reported it.");
  });
  it("opens each line with the run status: a mark and a word", () => {
    const html = doneMeans("mixed");
    expect(html).toContain('<ul class="it-crit marked" data-testid="items-plan-criteria">');
    expect([...html.matchAll(/<li class="crit-line" data-status="(\w+)"><span[^>]*title="([^"]*)"[^>]*><i aria-hidden="true">(.)<\/i> (\w+)<\/span> <span class="crit-text">(.*?)<\/span><\/li>/g)].map((m) => m.slice(1))).toEqual([
      ["met", "Read from verify node check, attempt 1", "✓", "met", "The export API returns CSV"],
      ["unmet", "Read from verify node check, attempt 1", "✕", "unmet", "The docs page names the API"],
      ["unobserved", "Read from verify node check, attempt 1", "?", "unobserved", "An export of 10k rows takes under 2 s"],
    ]);
    expect(html).toContain("OMH’s criteria view can differ from the verify node’s report. Not CI, review or merge evidence.");
    // a criterion no verify read names says so, beside the ones that were read
    expect([...doneMeans("extended").matchAll(/<i aria-hidden="true">(.)<\/i> (\w+)</g)].map((m) => [m[1], m[2]])).toEqual([["✓", "met"], ["✓", "met"], ["○", "unchecked"]]);
  });
  it("says each word OMH's criteria_view says, on every run of the fixture", () => {
    for (const run of fixture.runs) {
      const name = run.id.split("/")[1];
      const said = [...renderToStaticMarkup(<PlanDoneMeans criteria={run.criteria ?? []} />).matchAll(/<\/i> (\w+)<\/span>/g)].map((m) => m[1]);
      expect(said, name).toEqual(Object.values(fixture.words[name]?.criteria ?? {}));
    }
  });
  it("keeps an older bridge's criteria as the plain list, with no status made up and no note", () => {
    const plain = [{ id: "c1", text: "Every column of the board shows" }, { id: "c2", text: "A blocked task reaches Needs you" }];
    expect(renderToStaticMarkup(<PlanDoneMeans criteria={plain} />)).toBe(
      '<ul class="it-crit" data-testid="items-plan-criteria"><li>Every column of the board shows</li><li>A blocked task reaches Needs you</li></ul>',
    );
  });
  it("says a run without criteria has none, as before", () => {
    expect(doneMeans("no-criteria")).toBe('<p class="tk-quiet">No separate done criteria for this plan.</p>');
  });
});
