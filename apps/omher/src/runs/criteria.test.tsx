import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { Bot } from "../lib/protocol";
import { CRITERION_STATUSES, type AgentRun, type AgentRunSummary, type RunNode } from "../lib/runs";
import { LANGS, setLang, t } from "../i18n";

// PlanHeader reads the store for who runs the plan and what waits on the person: none of it is criteria
vi.mock("../state/store", async (orig) => ({ ...(await orig<typeof import("../state/store")>()), useStore: () => ({ chats: {} }) }));

import { CriteriaNote, CriterionLine, CRITERION_MARK, criterionFrom } from "./criteria";
import { NodeDrawer } from "./NodeDrawer";
import { PlanHeader } from "./PlanHeader";

const fixture = JSON.parse(readFileSync(fileURLToPath(new URL("../lib/__fixtures__/dag-criteria.json", import.meta.url)), "utf-8")) as { runs: AgentRun[] };
const runOf = (name: string) => fixture.runs.find((r) => r.id.endsWith(`/${name}`))!;
const nodeOf = (run: AgentRun, id: string) => run.nodes.find((n) => n.id === id)!;
const line = (c: Parameters<typeof CriterionLine>[0]["criterion"]) => renderToStaticMarkup(<CriterionLine criterion={c} />);
const drawer = (run: AgentRun, node: RunNode) => renderToStaticMarkup(<NodeDrawer run={run} node={node} nowS={100} onClose={() => {}} />);
const section = (html: string) => html.match(/<section class="rn-crit".*?<\/section>/)?.[0] ?? "";
const BOT = { name: "kami", model: "", provider: "" } as Bot;
const header = (over: Partial<AgentRunSummary>) =>
  renderToStaticMarkup(
    <PlanHeader
      summary={{ id: "dag:s/r", kind: "dag", owner: { type: "bot", id: "kami" }, title: "r", state: "done", started: 1, ended: 2, updated: 2, counts: { nodes: 2, done: 2, running: 0, failed: 0 }, ...over }}
      bot={BOT}
      nowS={100}
    />,
  );

afterEach(() => setLang("en"));

describe("a criterion's recorded status", () => {
  it("is a mark and a word, the mark hidden from a screen reader, in every language", () => {
    for (const l of LANGS) {
      setLang(l);
      for (const status of CRITERION_STATUSES) {
        const html = line({ text: "The export API returns CSV", status });
        expect(html, `${l} ${status}`).toContain(`<li class="crit-line" data-status="${status}">`);
        expect(html, `${l} ${status}`).toContain(`<i aria-hidden="true">${CRITERION_MARK[status]}</i> ${t(`crit.${status}`)}</span> <span class="crit-text">The export API returns CSV</span></li>`);
      }
    }
    expect(new Set(Object.values(CRITERION_MARK)).size).toBe(4);
  });
  it("says in English what OMH says", () => {
    expect(CRITERION_STATUSES.map((s) => t(`crit.${s}`))).toEqual(["met", "unmet", "unobserved", "unchecked"]);
  });
  it("names the verify node and attempt on hover, and for unchecked that no verify attempt was read", () => {
    expect(criterionFrom({ status: "unmet", node: "check", attempt: 2 })).toBe("Read from verify node check, attempt 2");
    expect(criterionFrom({ status: "unchecked" })).toBe("No verify attempt has been read for this criterion yet.");
    expect(criterionFrom({ status: "met" })).toBe("");
    expect(criterionFrom({})).toBe("");
    expect(line({ text: "x", status: "unmet", node: "check", attempt: 2 })).toContain('title="Read from verify node check, attempt 2"');
    expect(line({ text: "x", status: "met" })).not.toContain("title=");
  });
  it("a criterion with no status, or one this app does not know, is its text alone, as before", () => {
    expect(line({ text: "The tool is opt-in" })).toBe("<li>The tool is opt-in</li>");
    expect(line({ text: "The tool is opt-in", status: "verified" as never })).toBe("<li>The tool is opt-in</li>");
  });
  it("distinguishes run and attempt statuses without claiming CI evidence", () => {
    expect(renderToStaticMarkup(<CriteriaNote scope="attempt" />)).toBe(
      '<p class="crit-note" data-testid="criteria-note">Status as the verify node reported it. Not CI, review or merge evidence.</p>',
    );
    for (const l of LANGS) {
      for (const k of ["crit.met", "crit.unmet", "crit.unobserved", "crit.unchecked", "crit.count", "crit.from", "crit.attempt"] as const)
        expect(t(k, undefined, l), `${l} ${k}`).not.toMatch(/\bCI\b|verified|검증됨|検証済|已验证/i);
      expect(t("crit.reported", undefined, l), l).toContain("CI");
      expect(t("crit.reported", undefined, l), l).toContain("verify");
      expect(t("crit.run", undefined, l), l).toContain("OMH");
      expect(t("crit.run", undefined, l), l).toContain("CI");
      expect(t("crit.run", undefined, l), l).not.toBe(t("crit.reported", undefined, l));
    }
  });
  it("is green only when met: an unobserved or unchecked criterion never takes the ok colour", () => {
    const css = readFileSync(fileURLToPath(new URL("./criteria.css", import.meta.url)), "utf-8");
    const rules = [...css.matchAll(/([^{}]+)\{([^}]*)\}/g)].map((m) => [m[1].trim(), m[2]] as const);
    const ok = rules.filter(([, body]) => /--ok\b|--ok-text|--rn-green|green/.test(body)).map(([sel]) => sel.replace(/\/\*.*?\*\/\s*/s, ""));
    expect(ok).toEqual([".crit-st.s-met"]);
    expect(rules.some(([sel]) => /s-unchecked/.test(sel))).toBe(false); // unchecked keeps the plain muted word
    expect(rules.find(([sel]) => sel.endsWith(".crit-st.s-unobserved"))![1]).toContain("--warn-text");
  });
});

describe("a verify node's drawer", () => {
  it("lists the criteria its last attempt reported, each with its status and the criterion's line", () => {
    const run = runOf("mixed");
    const html = section(drawer(run, nodeOf(run, "check")));
    expect(html).toContain("Criteria as attempt 1 reported them");
    expect([...html.matchAll(/data-status="(\w+)"><span[^>]*>.*?<\/span> <span class="crit-text">(.*?)<\/span>/g)].map((m) => [m[1], m[2]])).toEqual([
      ["met", "The export API returns CSV"],
      ["unmet", "The docs page names the API"],
      ["unobserved", "An export of 10k rows takes under 2 s"],
    ]);
    expect(html).toContain("Status as the verify node reported it. Not CI, review or merge evidence.");
  });
  it("keeps the attempt's met even when the run counts the check as unobserved", () => {
    for (const name of ["checked-failed", "checked-blocked", "checked-legacy", "remote-read", "newer-failed"]) {
      const run = runOf(name);
      expect(run.criteria![0].status, name).toBe("unobserved");
      expect(section(drawer(run, nodeOf(run, "check"))), name).toContain('<li class="crit-line" data-status="met">');
    }
  });
  it("shows only the last attempt's read when the check ran more than once", () => {
    const run = runOf("rerun-met");
    const html = section(drawer(run, nodeOf(run, "check")));
    expect(html).toContain("Criteria as attempt 2 reported them");
    expect([...html.matchAll(/<li class="crit-line" data-status="(\w+)"/g)].map((m) => m[1])).toEqual(["met", "met"]); // attempt 1 said unmet for docs
  });
  it("shows none when the last attempt recorded no read, for a node that is no check, and for an older bridge", () => {
    const unread = runOf("rerun-unread");
    expect(section(drawer(unread, nodeOf(unread, "check")))).toBe(""); // attempt 1 read everything met; attempt 2 was not read
    const mixed = runOf("mixed");
    expect(section(drawer(mixed, nodeOf(mixed, "build")))).toBe("");
    const older = { ...nodeOf(mixed, "check"), attempts: nodeOf(mixed, "check").attempts.map(({ criteria: _criteria, ...a }) => a) };
    expect(section(drawer(mixed, older))).toBe("");
    const plain = runOf("no-criteria");
    expect(drawer(plain, nodeOf(plain, "check"))).not.toContain("rn-crit");
  });
  it("a superseded check still says what its own attempt read, and an id the run does not list shows as the id", () => {
    const run = runOf("superseded");
    expect([...section(drawer(run, nodeOf(run, "reverify"))).matchAll(/<li class="crit-line" data-status="(\w+)"/g)].map((m) => m[1])).toEqual(["met", "met"]);
    const html = section(drawer({ ...run, criteria: [] }, nodeOf(run, "reverify")));
    expect([...html.matchAll(/<span class="crit-text">(.*?)<\/span>/g)].map((m) => m[1])).toEqual(["api", "docs"]);
  });
});

describe("the run header", () => {
  const count = (html: string) => html.match(/<span data-testid="run-criteria-count"[^>]*>(.*?)<\/span>/)?.[1];
  it("explains the run count without attributing it to the attempt", () => {
    const html = header({ criteriaCount: runOf("checked-failed").criteriaCount });
    expect(html).toContain('title="OMH’s criteria view can differ from the verify node’s report. Not CI, review or merge evidence."');
    expect(count(html)).toBe(" · 0/1 criteria met");
  });
  it("shows the criteria count after the node count", () => {
    const html = header({ criteriaCount: { met: 2, total: 3 } });
    expect(count(html)).toBe(" · 2/3 criteria met");
    expect(html.indexOf("run-progress")).toBeLessThan(html.indexOf("run-criteria-count"));
    for (const name of ["mixed", "rerun-met", "superseded", "extended"]) {
      const { nodes: _nodes, ...summary } = runOf(name);
      const c = summary.criteriaCount!;
      expect(count(header(summary)), name).toBe(` · ${c.met}/${c.total} criteria met`);
    }
  });
  it("is as before for a run without criteria, an older bridge and a CLI agent's run", () => {
    const plain = header({});
    expect(plain).not.toContain("run-criteria-count");
    expect(header({ criteria: [{ id: "c1", text: "The tool is opt-in" }] })).toBe(plain);
    expect(header({ id: "claude:abc", kind: "claude-task", owner: { type: "session", id: "s1" }, agent: "claude" })).not.toContain("criteria");
  });
});
