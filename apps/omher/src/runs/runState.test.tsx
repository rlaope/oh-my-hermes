import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { Bot } from "../lib/protocol";
import { clockEnd, fromDag, isFlowing, type AgentRun, type AgentRunSummary, type DagRecord, type RunState } from "../lib/runs";
import { LANGS, setLang, t } from "../i18n";
import { PLAN_STATE_KEY } from "../items/plans";

vi.mock("../state/store", async (orig) => ({ ...(await orig<typeof import("../state/store")>()), useStore: () => ({ chats: {} }) }));

import { isLive } from "./live";
import { PlanHeader } from "./PlanHeader";

// `tests/test_omher_run_state_parity.py` builds each record through OMH's own engine and pins this file: OMH's word for
// it (`run_state`) and the run the bridge's `dag_to_run` makes of it.
const cases = JSON.parse(readFileSync(fileURLToPath(new URL("../lib/__fixtures__/dag-states.json", import.meta.url)), "utf-8")) as {
  name: string;
  state: RunState;
  record: DagRecord;
  run: AgentRun;
}[];
const STATES = Object.keys(PLAN_STATE_KEY) as RunState[];
const summary = (state: RunState, over: Partial<AgentRunSummary> = {}): AgentRunSummary => ({
  id: "dag:s/r", kind: "dag", owner: { type: "bot", id: "kami" }, title: "r", state, started: 0, updated: 120, counts: { nodes: 3, done: 1, running: 0, failed: 0 }, ...over,
});
const header = (state: RunState, over: Partial<AgentRunSummary> = {}) =>
  renderToStaticMarkup(<PlanHeader summary={summary(state, over)} bot={{ name: "kami", model: "", provider: "" } as Bot} nowS={9000} />);

afterEach(() => setLang("en"));

describe("a dag run's state, on the records pinned against OMH's run_state", () => {
  it("is OMH's word, field for field what the bridge sends", () => {
    for (const c of cases) {
      const run = JSON.parse(JSON.stringify(fromDag(c.record, "kami"))) as AgentRun;
      expect(run.state, c.name).toBe(c.state);
      expect(run, c.name).toEqual(c.run);
    }
    // `failed` is a fan-out's or an older bridge's: OMH says needs_repair or stopped
    expect(new Set(cases.map((c) => c.state))).toEqual(new Set(STATES.filter((s) => s !== "failed")));
  });
  it("only a running run is live, and a paused one moves no line", () => {
    for (const s of STATES) expect(isLive(summary(s)), s).toBe(s === "running");
    const out = cases.find((c) => c.name === "paused-out")!.run;
    const node = out.nodes.find((n) => n.state === "running")!;
    expect(isFlowing(out, node)).toBe(false);
    expect(isFlowing({ ...out, state: "running" }, node)).toBe(true);
  });
  it("the clock stands still for a run that is neither at work nor over", () => {
    expect(clockEnd(summary("running"))).toBeUndefined();
    expect(clockEnd(summary("done", { ended: 60 }))).toBe(60);
    for (const s of ["paused", "needs_repair"] as const) {
      expect(clockEnd(summary(s))).toBe(120);
      expect(header(s)).toContain('data-testid="run-plan-time"> · 2m</span>');
    }
  });
});

describe("the header's word and mark", () => {
  it("has its own word for each state in every language", () => {
    for (const l of LANGS) {
      setLang(l);
      expect(new Set(STATES.map((s) => t(PLAN_STATE_KEY[s]))).size, l).toBe(STATES.length);
      for (const s of STATES) expect(header(s), `${l} ${s}`).toContain(`data-testid="run-state">${t(PLAN_STATE_KEY[s])}</span>`);
    }
  });
  it("turns only while running, and is green only when done", () => {
    const css = readFileSync(fileURLToPath(new URL("./runs.css", import.meta.url)), "utf-8");
    const rules = [...css.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/([^{}]+)\{([^{}]*)\}/g)].map((m) => [m[1], m[2]] as const);
    const of = (state: RunState) => rules.filter(([sel]) => new RegExp(`\\.(rn|ph)-(dot|w)\\.${state}(?![\\w-])`).test(sel)).map(([, body]) => body).join(" ");
    for (const s of ["paused", "needs_repair", "stopped"] as const) {
      expect(of(s), s).not.toBe("");
      expect(of(s), s).not.toMatch(/animation|--rn-green|--rn-pink/);
      expect(header(s), s).toContain(`class="ph-dot ${s}"`);
    }
  });
});
