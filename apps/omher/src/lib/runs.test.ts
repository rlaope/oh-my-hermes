import { describe, expect, it } from "vitest";
import { DICT, LANGS, setLang, t as tr } from "../i18n";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { markFor } from "../ui/ModelIcon";
import { attachDelegations, attachOwners, attachPlanned, cliName, countsOf, criteriaCount, criterionStatus, CRITERION_KEY, CRITERION_STATUSES, fromDag, isCliRun, fromDelegation, layerOf, nodeModel, routeTable, sortRuns, span, summary, type AgentRun, type DagRecord, type Delegation, type RouteRecord, liveSpan, lengthOf, firstUnitOf } from "./runs";

const BRIDGE_FIXTURES: Record<string, string> = {
  "codex-coexist.json": "../../bridge/tests/fixtures/dag/20261102_235818_fcfb1bdd-96bc7f91f27a766c/codex-coexist.json",
  "dag-truncated.json": "../../bridge/tests/fixtures/dag-truncated.json",
  "omh-dap.json": "../../bridge/tests/fixtures/dag/20261026_134438_3ae70257-dac2fb5045223e90/omh-dap.json",
  "omher-v02.json": "../../bridge/tests/fixtures/dag/20261108_213859_c9a97486-5263f1f7f88abb2d/omher-v02.json",
  "route-hint-dedup.json": "../../bridge/tests/fixtures/dag/20261028_093610_1b12a114-ba5ac497c940e83f/route-hint-dedup.json",
};
const fx = (name: string) => readFileSync(fileURLToPath(new URL(BRIDGE_FIXTURES[name] ?? `./__fixtures__/${name}`, import.meta.url)), "utf-8");
const rec = (name: string) => JSON.parse(fx(name)) as DagRecord;
const bridge = JSON.parse(fx("runs-bridge.json")) as { runs: AgentRun[]; handoffs: Record<string, Record<string, string>> };

describe("layerOf", () => {
  it("is the longest dependency path", () => {
    const l = layerOf([
      { id: "a", deps: [] },
      { id: "b", deps: ["a"] },
      { id: "c", deps: ["a", "b"] },
      { id: "d", deps: [] },
      { id: "e", deps: ["d", "c"] },
    ]);
    expect(l).toEqual({ a: 0, b: 1, c: 2, d: 0, e: 3 });
  });
  it("ignores deps on nodes it does not have", () => {
    expect(layerOf([{ id: "a", deps: ["gone"] }])).toEqual({ a: 0 });
  });
  it("throws on a cycle", () => {
    expect(() => layerOf([{ id: "a", deps: ["b"] }, { id: "b", deps: ["a"] }])).toThrow(/cycle/);
    expect(() => layerOf([{ id: "a", deps: ["a"] }])).toThrow(/cycle/);
  });
});

describe("summary", () => {
  it("counts done, running and failed, leaving zeros out", () => {
    const n = (state: string) => ({ state }) as AgentRun["nodes"][number];
    const run = { nodes: [n("done"), n("done"), n("done"), n("running"), n("failed"), n("waiting"), n("parked")] };
    expect(summary(run)).toBe("7 nodes · 3 done · 1 running · 1 failed");
    expect(summary({ nodes: [n("waiting")] })).toBe("1 node");
    expect(summary({ counts: { nodes: 2, done: 2, running: 0, failed: 0 } })).toBe("2 nodes · 2 done");
  });
});

describe("fromDag on real (redacted) runs", () => {
  it("waits for a repaired verifier and keeps a second failure open", () => {
    const attempts = [{ outcome: "failed", settled_at: 1 }];
    const record: DagRecord = {
      run: "r", session_id: "s", repairs: { check: [["fix"]] },
      nodes: [{ id: "check", role: "verify", attempts }, { id: "fix", attempts: [{ outcome: "accepted", handed_out_at: 2 }] }],
    };
    const waiting = fromDag(record, "kami");
    expect(waiting.state).toBe("running");
    expect(waiting.nodes[0].state).toBe("waiting");
    expect(countsOf(waiting)).toEqual({ nodes: 2, done: 1, failed: 0, running: 0 });
    attempts.push({ outcome: "blocked", settled_at: 3 });
    const failed = fromDag(record, "kami");
    expect(failed.state).toBe("needs_repair");
    expect(countsOf(failed)).toEqual({ nodes: 2, done: 1, failed: 1, running: 0 });
    attempts[1].outcome = "accepted";
    expect(fromDag(record, "kami").state).toBe("done");
  });

  it("fan-out with a failed attempt and a repair: failed node stays failed, the run is done", () => {
    const run = fromDag(rec("codex-coexist.json"), "kami");
    expect(run.id).toBe("dag:20261102_235818_fcfb1bdd/codex-coexist");
    expect(run.kind).toBe("dag");
    expect(run.owner).toEqual({ type: "bot", id: "kami" });
    expect(run.state).toBe("done");
    const by = Object.fromEntries(run.nodes.map((n) => [n.id, n]));
    expect(by["t1-discovery"].state).toBe("failed");
    expect(by["t1-discovery"].attempts[0].reason).toMatch(/fence denied/);
    expect(by["t1-discovery"].lane).toBe("fanout");
    expect(by["t5-verify"].attempts.map((a) => a.outcome)).toEqual(["retry", "accepted"]);
    expect(by["t5-verify"].state).toBe("done");
    expect(by["t5-verify"].layer).toBe(2);
    expect(by["t3-doctor"].layer).toBe(1);
    expect(run.nodes.filter((n) => n.layer === 0).map((n) => n.id).sort()).toEqual(["t1-discovery", "t2-status-update"]);
    // the two repairs point at the failed node they repair and sit one column after it
    expect([by["t1-hermes"].repairOf, by["t4-fence"].repairOf]).toEqual(["t1-discovery", "t1-discovery"]);
    expect([by["t1-hermes"].layer, by["t4-fence"].layer]).toEqual([1, 1]);
    expect(by["t1-discovery"].repairOf).toBeUndefined();
    expect(summary(run)).toBe("6 nodes · 5 done · 1 repaired");
  });
  it("cancelled run: settled nodes keep their state, the rest are cancelled", () => {
    const run = fromDag(rec("omh-dap.json"), "kami");
    expect(run.state).toBe("cancelled");
    expect(run.ended).toBe(rec("omh-dap.json").cancelled_at);
    expect(run.nodes.map((n) => n.state)).toEqual(["done", "done", "done", "cancelled", "cancelled"]);
  });
  it("small run: two nodes in two layers, done", () => {
    const run = fromDag(rec("route-hint-dedup.json"), "kami", ["implement"]);
    expect(run.state).toBe("done");
    expect(run.nodes.map((n) => [n.id, n.layer, n.state])).toEqual([
      ["implement", 0, "done"],
      ["verify", 1, "done"],
    ]);
    expect(run.nodes[0].handoff).toBe("implement.md");
    expect(run.nodes[1].handoff).toBeUndefined();
  });
  it("a node handed out and not settled is running; one never handed out is waiting", () => {
    const run = fromDag(rec("codex-coexist-live.json"), "kami");
    expect(run.state).toBe("running");
    const by = Object.fromEntries(run.nodes.map((n) => [n.id, n]));
    expect(by["t3-doctor"].state).toBe("running");
    expect(by["t3-doctor"].ended).toBeUndefined();
    expect(by["t5-verify"].state).toBe("waiting");
    expect(run.ended).toBeUndefined();
    // the failed discovery node's two repairs are done: repaired, not an open failure
    expect(countsOf(run)).toEqual({ nodes: 6, done: 3, running: 1, failed: 0, repaired: 1 });
  });
  it("matches the bridge's dag_to_run field for field", () => {
    const names: Record<string, string> = {
      "omh-dap": "omh-dap.json",
      "route-hint-dedup": "route-hint-dedup.json",
      "codex-coexist": "codex-coexist.json",
      "codex-coexist-live": "codex-coexist-live.json",
    };
    expect(bridge.runs).toHaveLength(4);
    for (const b of bridge.runs) {
      const file = names[b.id.split("/")[1]];
      const ts = fromDag(rec(file), "kami", Object.keys(bridge.handoffs[b.id]));
      expect(JSON.parse(JSON.stringify(ts))).toEqual(b);
    }
  });
  it("keeps a run's goal criteria as the bridge's dag_to_run does: id and one clipped line, bad ones dropped", () => {
    const run = fromDag(
      { run: "r", session_id: "s", nodes: [{ id: "a" }], criteria: [{ id: "c1", text: "  The tool is\n opt-in  " }, { id: "Bad Id", text: "x" }, { id: "c2", text: " " }, { id: "c3", text: "y".repeat(300) }] },
      "kami",
    );
    expect(run.criteria).toEqual([{ id: "c1", text: "The tool is opt-in" }, { id: "c3", text: `${"y".repeat(239)}…` }]);
    expect("criteria" in fromDag({ run: "r", session_id: "s", nodes: [] }, "kami")).toBe(false);
  });
  it("a record cut mid-write does not parse (the bridge keeps the last good one)", () => {
    expect(() => JSON.parse(fx("dag-truncated.json"))).toThrow();
  });
});

// The runs `tests/test_omher_criteria_parity.py` builds through OMH's own engine and the bridge's `dag_to_run`, with
// the words OMH's `criteria_view` said for each (the count line, each criterion's status).
describe("goal criteria status, on the fixture pinned against OMH's criteria_view", () => {
  const fixture = JSON.parse(fx("dag-criteria.json")) as {
    runs: AgentRun[];
    words: Record<string, { count: string; criteria: Record<string, string> } | null>;
  };
  const nameOf = (r: AgentRun) => r.id.split("/")[1];
  const by = Object.fromEntries(fixture.runs.map((r) => [nameOf(r), r]));

  it("says OMH's word for each criterion and OMH's count line, and nothing for a run without criteria", () => {
    setLang("en");
    expect(Object.keys(by).sort()).toEqual(Object.keys(fixture.words).sort());
    for (const [name, run] of Object.entries(by)) {
      const words = fixture.words[name];
      const count = criteriaCount(run);
      if (!words) {
        expect(run.criteria, name).toBeUndefined();
        expect(count, name).toBeNull();
        continue;
      }
      expect(tr("crit.count", count!), name).toBe(words.count);
      expect(Object.fromEntries(run.criteria!.map((c) => [c.id, tr(CRITERION_KEY[criterionStatus(c)!])])), name).toEqual(words.criteria);
      // the count is the bridge's, and it is the number of lines that read met
      expect(count, name).toEqual({ met: run.criteria!.filter((c) => c.status === "met").length, total: run.criteria!.length });
    }
    // every status is in the fixture, so each word is checked against OMH's
    expect(new Set(fixture.runs.flatMap((r) => (r.criteria ?? []).map((c) => c.status)))).toEqual(new Set(CRITERION_STATUSES));
  });
  it("names the verify node and attempt a status was read from, and none for unchecked", () => {
    expect(by.mixed.criteria!.map((c) => [c.status, c.node, c.attempt])).toEqual([
      ["met", "check", 1],
      ["unmet", "check", 1],
      ["unobserved", "check", 1],
    ]);
    // the check ran twice: only its last attempt's read is the run's
    expect(by["rerun-met"].criteria!.map((c) => [c.status, c.attempt])).toEqual([["met", 2], ["met", 2]]);
    for (const name of ["rerun-unread", "superseded", "not-run"])
      expect(by[name].criteria!.map((c) => [c.status, "node" in c, "attempt" in c]), name).toEqual([["unchecked", false, false], ["unchecked", false, false]]);
    for (const name of ["checked-docker", "checked-ssh"])
      expect(by[name].criteria!.map((c) => [c.status, "node" in c, "attempt" in c]), name).toEqual([["unobserved", false, false]]);
    expect(by["remote-read"].criteria!.map((c) => [c.status, c.node, c.attempt])).toEqual([
      ["unobserved", "check", 1],
      ["unmet", "check", 1],
    ]);
    expect(by["newer-failed"].criteria![0]).toMatchObject({ status: "unobserved", node: "check", attempt: 1 });
    expect(by.extended.criteria!.map((c) => c.status)).toEqual(["met", "met", "unchecked"]);
  });
  it("a verify node's attempt carries what it read, an attempt with no read carries nothing", () => {
    const check = (name: string, id = "check") => by[name].nodes.find((n) => n.id === id)!;
    expect(check("rerun-met").attempts.map((a) => a.criteria?.map((c) => c.status))).toEqual([["met", "unmet"], ["met", "met"]]);
    expect(check("rerun-unread").attempts.map((a) => a.criteria?.map((c) => c.status))).toEqual([["met", "met"], undefined]);
    expect(check("superseded", "reverify").attempts[0].criteria).toEqual([{ id: "api", status: "met" }, { id: "docs", status: "met" }]);
    expect(by.mixed.nodes.find((n) => n.id === "build")!.attempts[0].criteria).toBeUndefined();
  });
  it("an older bridge's criteria (no status, no count) stay plain: no status and no count are made up", () => {
    const old = { criteria: [{ id: "c1", text: "The tool is opt-in" }] } as Pick<AgentRun, "criteria" | "criteriaCount">;
    expect(old.criteria!.map((c) => criterionStatus(c))).toEqual([undefined]);
    expect(criteriaCount(old)).toBeNull();
    // fromDag keeps a record's criteria as id and text: a status is the bridge's to read, never derived in the page
    const run = fromDag({ ...rec("codex-coexist.json"), criteria: [{ id: "c1", text: "x" }] }, "kami");
    expect(run.criteria).toEqual([{ id: "c1", text: "x" }]);
    expect("criteriaCount" in run).toBe(false);
  });
  it("takes only a status and a count it knows", () => {
    expect(CRITERION_STATUSES.map((s) => criterionStatus({ status: s }))).toEqual(["met", "unmet", "unobserved", "unchecked"]);
    for (const status of ["verified", "passed", "", "MET", null, undefined, 1, {}]) expect(criterionStatus({ status }), String(status)).toBeUndefined();
    expect(criterionStatus(null)).toBeUndefined();
    expect(criteriaCount({ criteriaCount: { met: 2, total: 3 } })).toEqual({ met: 2, total: 3 });
    expect(criteriaCount({ criteriaCount: { met: 0, total: 1 } })).toEqual({ met: 0, total: 1 });
    for (const bad of [undefined, null, 2, "2/3", {}, { met: 1 }, { met: 4, total: 3 }, { met: -1, total: 3 }, { met: 0, total: 0 }, { met: 1.5, total: 3 }, { met: "1", total: "3" }])
      expect(criteriaCount({ criteriaCount: bad }), JSON.stringify(bad)).toBeNull();
    expect(criteriaCount(null)).toBeNull();
  });
  it("has four different status words in every language, and the count line keeps both numbers", () => {
    for (const l of LANGS) {
      expect(new Set(CRITERION_STATUSES.map((s) => DICT[l][CRITERION_KEY[s]])).size, l).toBe(4);
      expect(tr("crit.count", { met: 2, total: 3 }, l), l).toMatch(/2.*3|3.*2/);
    }
    expect(tr("crit.count", { met: 2, total: 3 }, "en")).toBe("2/3 criteria met");
  });
});

describe("ordering and time", () => {
  it("running first, then most recently updated", () => {
    const r = (id: string, state: AgentRun["state"], updated: number) => ({ id, state, updated });
    expect(sortRuns([r("a", "done", 5), r("b", "running", 1), r("c", "failed", 9)]).map((x) => x.id)).toEqual(["b", "c", "a"]);
  });
  it("a running length ticks to the second; a finished one stays coarse", () => {
    expect([liveSpan(7), liveSpan(14 * 60 + 5), liveSpan(2 * 3600 + 5 * 60 + 9), liveSpan(26 * 3600)]).toEqual(["7s", "14m 05s", "2h 05m 09s", "1d 2h"]);
    expect(lengthOf(100, undefined, 100 + 125)).toBe("2m 05s");
    expect(lengthOf(100, 100 + 125, 9999)).toBe("2m");
  });
  it("says its units in the person's language, as the chat beside it does", () => {
    setLang("ko");
    try {
      expect([liveSpan(15 * 60 + 9), span(11 * 60), span(3600 + 58 * 60), liveSpan(2 * 3600 + 5 * 60 + 9), span(26 * 3600)]).toEqual(["15분 09초", "11분", "1시간 58분", "2시간 05분 09초", "1일 2시간"]);
      expect(firstUnitOf(0, 3660, 0)).toBe("1시간");
    } finally {
      setLang("en");
    }
    setLang("zh");
    try {
      // zh writes spaces inside its units: the first unit is a word, never a split at a space
      expect(firstUnitOf(0, 3660, 0)).toBe("1 小时");
    } finally {
      setLang("en");
    }
    expect(firstUnitOf(0, 3660, 0)).toBe("1h");
  });
  it("span is coarse", () => {
    expect([span(40), span(14 * 60 + 30), span(2 * 3600 + 5 * 60), span(3 * 3600), span(5 * 86400)]).toEqual(["40s", "14m", "2h 5m", "3h", "5d"]);
    // one rule at every size: under a day "h m", from a day "d h" (never "34h 31m" next to "2d")
    expect([span(59), span(3599), span(23 * 3600 + 59 * 60), span(24 * 3600), span(34 * 3600 + 31 * 60), span(2 * 86400 + 5 * 3600 + 59)]).toEqual([
      "59s",
      "59m",
      "23h 59m",
      "1d",
      "1d 10h",
      "2d 5h",
    ]);
  });
});

// T5: helpers' models and routes, from real (redacted) delegation folders read by the bridge
const routed = JSON.parse(fx("runs-routed.json")) as {
  kami: AgentRun[];
  default: AgentRun[];
  delegations: Delegation[];
  owners: Record<string, Record<string, string>>;
  records: RouteRecord[];
  sessions: string[];
  table: Record<string, NonNullable<AgentRun["nodes"][number]["planned"]>>;
};
const table = routeTable(routed.records, new Set(routed.sessions));
const joined = (r: AgentRun) => attachPlanned(attachDelegations(attachOwners(r, routed.owners[r.id.split("/")[1]] ?? {}), routed.delegations), table);

describe("delegations", () => {
  it("joins each dag node to its helper: model, provider, effort and the route record", () => {
    const run = attachDelegations(fromDag(rec("omher-v02.json"), "default"), routed.delegations);
    const by = Object.fromEntries(run.nodes.map((n) => [n.id, n]));
    expect(by["t0-t3-runs"]).toMatchObject({ model: "claude-opus-5-5", provider: "claude-proxy", effort: "high", route: "unspecified-high" });
    expect(by["t7-t10-usage"]).toMatchObject({ model: "claude-opus-5-5", route: "visual-engineering" });
    expect(by["t0-t3-runs"].summary).toMatch(/^T0 and T3 are both done/);
    expect(by["t0-t3-runs"].summary!.length).toBeLessThanOrEqual(600);
    // a node no helper has started yet keeps only the dag's category
    expect(by["t9-verify"].model).toBeUndefined();
    expect(by["t9-verify"].route).toBe("review");
  });
  it("pairs attempt k with the k-th helper: a retried node shows both models", () => {
    const run = attachDelegations(fromDag(rec("codex-coexist.json"), "kami"), routed.delegations);
    const verify = run.nodes.find((n) => n.id === "t5-verify")!;
    expect(verify.attempts.map((a) => a.model)).toEqual(["gpt-6.1-sol", "claude-opus-5-5"]);
    expect(verify.model).toBe("claude-opus-5-5");
    // the dag's own route (category) wins over the record
    expect(verify.route).toBe(fromDag(rec("codex-coexist.json"), "kami").nodes.find((n) => n.id === "t5-verify")!.route);
  });
  it("every node of the live fan-out has a model to show: the agent CLI it went to, else its route's model", () => {
    expect(table).toEqual(routed.table);
    const live = joined(fromDag(rec("codex-coexist-live.json"), "kami"));
    const by = Object.fromEntries(live.nodes.map((n) => [n.id, nodeModel(n)]));
    expect(by["t3-doctor"]).toEqual({ model: "codex", source: "executor" });
    expect(by["t1-discovery"]).toEqual({ model: "codex", source: "executor" });
    expect(by["t5-verify"]).toMatchObject({ model: "claude-opus-5-5", provider: "claude-proxy", source: "route" });
    expect(live.nodes.find((n) => n.id === "t5-verify")!.role).toBe("verify");
    // nothing known at all: the bot's own model
    expect(nodeModel({ ...live.nodes[0], executor: undefined, model: undefined, planned: undefined }, { model: "Opus 5.5", provider: "claude-proxy" })).toMatchObject({ source: "bot" });
  });
  it("a fan-out with no dag marker becomes a one-layer delegate run", () => {
    const d = routed.delegations.find((x) => x.id === "deleg_e8b94630")!;
    const run = fromDelegation(d, "default");
    expect(run.kind).toBe("delegate");
    expect(run.nodes.map((n) => [n.layer, n.deps.length, n.state])).toEqual([
      [0, 0, "done"],
      [0, 0, "done"],
    ]);
    expect(run.nodes[0].model).toBe("claude-opus-5-5");
    expect(run.title).toMatch(/ \+1$/);
  });
  it("a finished task of a fan-out still running ends at its own end, not at the run's clock", () => {
    const d: Delegation = {
      id: "deleg_00aa11bb",
      started: 1000,
      tasks: [
        { index: 0, goal: "A", status: "completed", started: 1000, ended: 1120.5 },
        { index: 1, goal: "B", status: "running", started: 1002 },
      ],
    };
    const run = fromDelegation(d, "kami");
    expect(run.state).toBe("running");
    expect([run.nodes[0].ended, run.nodes[0].attempts[0].ended, run.nodes[1].ended]).toEqual([1120.5, 1120.5, undefined]);
    expect(run.ended).toBeUndefined();
  });
  it("matches the bridge's attach_delegations / delegation_to_run field for field", () => {
    const names: Record<string, string> = {
      "omh-dap": "omh-dap.json",
      "route-hint-dedup": "route-hint-dedup.json",
      "codex-coexist": "codex-coexist.json",
      "codex-coexist-live": "codex-coexist-live.json",
      "omher-v02": "omher-v02.json",
    };
    for (const b of [...routed.kami, ...routed.default.filter((r) => r.kind === "dag")]) {
      const handoffs = b.nodes.filter((n) => n.handoff).map((n) => n.id);
      const ts = joined(fromDag(rec(names[b.id.split("/")[1]]), b.owner.id, handoffs));
      expect(JSON.parse(JSON.stringify(ts))).toEqual(b);
    }
    for (const b of routed.default.filter((r) => r.kind === "delegate")) {
      const d = routed.delegations.find((x) => `delegate:${x.id}` === b.id)!;
      expect(JSON.parse(JSON.stringify(fromDelegation(d, "default")))).toEqual(b);
    }
  });
});

describe("CLI runs (runs.cli, real bridge output over the redacted Claude Code and Codex fixtures)", () => {
  const cli = JSON.parse(fx("runs-cli.json")) as { runs: AgentRun[]; summaries: (AgentRun & { counts: unknown })[] };
  const claude = cli.runs.find((r) => r.agent === "claude")!;
  const codex = cli.runs.find((r) => r.agent === "codex")!;
  it("is one layer of sub-runs per session, counted like any run", () => {
    for (const r of [claude, codex]) {
      expect(new Set(r.nodes.map((n) => n.layer))).toEqual(new Set([0]));
      expect(cli.summaries.find((s) => s.id === r.id)!.counts).toEqual(countsOf(r));
    }
    expect(summary(claude)).toBe("3 nodes · 2 done · 1 failed");
    expect(summary(codex)).toBe("2 nodes · 2 done");
  });
  it("every node names its model, so the graph draws the Claude or OpenAI mark (never 'model not logged')", () => {
    for (const n of claude.nodes) expect(nodeModel(n)).toMatchObject({ model: "claude-opus-5-5", source: "ran" });
    for (const n of codex.nodes) expect(nodeModel(n)).toMatchObject({ model: "gpt-6-astra", source: "ran" });
    for (const n of codex.nodes) expect(markFor(n.model, n.provider)).toBe("openai");
    for (const n of claude.nodes) expect(markFor(n.model, n.provider)).toBe("claude");
  });
  it("names the CLI and tells its run ids apart from a bot's", () => {
    expect([cliName(claude.agent), cliName(codex.agent), cliName(undefined)]).toEqual(["Claude", "Codex", ""]);
    expect([isCliRun(claude.id), isCliRun(codex.id), isCliRun("dag:s/run"), isCliRun("delegate:deleg_1")]).toEqual([true, true, false, false]);
  });
  it("sends only labels, a title and final text: no prompt placeholder reaches the UI", () => {
    const text = JSON.stringify(cli);
    expect(text).not.toContain("(prompt removed)");
    expect(text).not.toContain("(step removed)");
    for (const n of [...claude.nodes, ...codex.nodes]) expect((n.summary ?? "").length).toBeLessThanOrEqual(600);
  });
});
