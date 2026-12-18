import { afterEach, describe, expect, it, vi } from "vitest";
import type { KanbanBoard, KanbanBoardRead, KanbanTask } from "../lib/kanbanBoard";
import type { AgentRunSummary, RunNode } from "../lib/runs";
import fixture from "../lib/__fixtures__/kanban-board.json";
import { BOARD_COLUMNS, BOARD_TTL_MS, blockedAsks, boardColumns, boardNow, boardWaitLine, columnOf, doneEvidence, readBoard, resetBoard, sideOf, waitsOnPerson } from "./board";
import { planCard, planCriteria, planDetail, planRuns } from "./plans";

const base: KanbanTask = {
  id: "t_00000001",
  title: "x",
  status: "todo",
  lane: "queued",
  evidence: "not run",
  assignee: "kami",
  parents: [],
  children: [],
  created_at: 100,
  updated_at: 100,
  started_at: null,
  completed_at: null,
  runs: 0,
  retry_pending: false,
  contract: null,
  worker: null,
};
const task = (over: Partial<KanbanTask>): KanbanTask => ({ ...base, ...over });
const board = (tasks: KanbanTask[], over: Partial<KanbanBoard> = {}): KanbanBoardRead => ({
  omh: "ok",
  board: { state: "ok", board: "default", boards: ["default"], hermes_version_ok: true, min: "0.23.5", dispatcher_presence: "observed", selection_capped: false, tasks, ...over },
});
const noPool = () => null;

describe("All bots: the board's columns", () => {
  it("draws Triage · To do · Ready · Running · Blocked · Review · Done; scheduled folds into To do, archived is hidden, an unknown status waits in Triage", () => {
    expect([...BOARD_COLUMNS]).toEqual(["triage", "todo", "ready", "running", "blocked", "review", "done"]);
    expect(columnOf("scheduled")).toBe("todo");
    expect(columnOf("archived")).toBeNull();
    expect(columnOf("unknown")).toBe("triage");
    expect(columnOf("something-new")).toBe("triage");
    const cols = boardColumns([
      task({ id: "t_a", status: "scheduled" }),
      task({ id: "t_b", status: "archived" }),
      task({ id: "t_c", status: "unknown" }),
      task({ id: "t_d", status: "done", completed_at: 5 }),
      task({ id: "t_e", status: "done", completed_at: 50 }),
      task({ id: "t_f", status: "running" }),
    ]);
    const ids = Object.fromEntries(cols.map((c) => [c.column, c.tasks.map((x) => x.id)]));
    expect(ids).toEqual({ triage: ["t_c"], todo: ["t_a"], ready: [], running: ["t_f"], blocked: [], review: [], done: ["t_e", "t_d"] });
    expect(cols.flatMap((c) => c.tasks).some((x) => x.id === "t_b")).toBe(false);
  });

  it("a done card says verified (green) only for Hermes' own acceptance; anything else is the worker's report (gray)", () => {
    expect(doneEvidence(task({ status: "done", evidence: "verified" }))).toEqual({ verified: true, key: "kv.ev.verified" });
    expect(doneEvidence(task({ status: "done", evidence: "reported done" }))).toEqual({ verified: false, key: "kv.ev.reported" });
    expect(doneEvidence(task({ status: "done", evidence: "not run" }))).toEqual({ verified: false, key: "kv.ev.reported" });
    expect(doneEvidence(task({ status: "running", evidence: "verified" }))).toBeNull();
  });

  it("the waiting line: a blocked task's reason, a running task's spent subscription", () => {
    expect(boardWaitLine(task({ status: "blocked", block_reason: "needs a key" }), noPool)).toBe("needs a key");
    expect(boardWaitLine(task({ status: "running" }), (b) => (b === "kami" ? "waiting on usage limit · back at 18:00" : null))).toBe("waiting on usage limit · back at 18:00");
    expect(boardWaitLine(task({ status: "todo", block_reason: "x" }), noPool)).toBeNull();
  });

  it("the sideways cue names the side(s) with columns out of view", () => {
    expect(sideOf({ scrollLeft: 0, clientWidth: 800, scrollWidth: 1400 })).toBe("right");
    expect(sideOf({ scrollLeft: 300, clientWidth: 800, scrollWidth: 1400 })).toBe("both");
    expect(sideOf({ scrollLeft: 600, clientWidth: 800, scrollWidth: 1400 })).toBe("left");
    expect(sideOf({ scrollLeft: 0, clientWidth: 1400, scrollWidth: 1400 })).toBeNull();
  });
});

describe("Needs you: blocked tasks the person can act on", () => {
  const local = new Set(["kami", "friren"]);
  it("lists a blocked task of a local bot, with its reason and age, oldest first", () => {
    const read = board([
      task({ id: "t_2", status: "blocked", block_kind: "needs_input", block_reason: "Which region should the bucket be in?", updated_at: 300 }),
      task({ id: "t_1", status: "blocked", block_kind: "capability", assignee: "friren", block_reason: "", updated_at: 200, title: "Pick a name" }),
      task({ id: "t_3", status: "running" }),
    ]);
    expect(blockedAsks(read, local, noPool)).toEqual([
      { bot: "friren", task: "t_1", title: "Pick a name", reason: "", typed: true, ts: 200 },
      { bot: "kami", task: "t_2", title: "x", reason: "Which region should the bucket be in?", typed: true, ts: 300 },
    ]);
  });

  it("goes by Hermes' typed block_kind, never the reason's words: CI waits typed transient stay out, questions that name CI are in", () => {
    const blocked = (block_reason: string, block_kind: string) => task({ status: "blocked", block_reason, block_kind, block_reason_source: "blocked" });
    // the verify round's three CI waits, as Hermes types a wait that time clears
    for (const reason of ["PR #3300 checks pending", "Waiting on GitHub checks", "waiting for the build to finish"])
      expect(waitsOnPerson(blocked(reason, "transient"), noPool), reason).toBe(false);
    // and its three questions for the person, whatever words they hold
    for (const reason of ["Should I turn CI off for the docs folder?", "Which pipeline should the deploy use, staging or prod?", "owner answer: rate limit for the public API, 100 or 1000 per minute?"])
      expect(waitsOnPerson(blocked(reason, "needs_input"), noPool), reason).toBe(true);
    expect(waitsOnPerson(blocked("grant the deploy key", "capability"), noPool)).toBe(true);
    // a dependency waits on another task
    expect(waitsOnPerson(blocked("Which region?", "dependency"), noPool)).toBe(false);
    // the K4 fixture's blocked task is typed needs_input: listed, whatever its reason says
    expect(blockedAsks(fixture.read as KanbanBoardRead, local, noPool).map((a) => a.task)).toEqual(["t_par00002"]);
  });

  it("a legacy block with no kind is listed, untyped; a retry Hermes makes itself and a spent subscription are not", () => {
    const legacy = task({ id: "t_l", status: "blocked", block_reason: "CI on #3300", block_reason_source: "blocked" });
    expect(waitsOnPerson(legacy, noPool)).toBe(true);
    expect(blockedAsks(board([legacy]), local, noPool)).toEqual([{ bot: "kami", task: "t_l", title: "x", reason: "CI on #3300", typed: false, ts: 100 }]);
    expect(waitsOnPerson(task({ status: "blocked", block_kind: "needs_input", retry_pending: true }), noPool)).toBe(false);
    expect(waitsOnPerson(task({ status: "blocked", retry_pending: true }), noPool)).toBe(false);
    // Hermes' PR-acceptance receipt, as the board reader gives it for a card the failure breaker parked untyped
    const acceptance =
      "PR acceptance pending: required checks still running on abc123 Fix required failures, rerun infrastructure checks or wait, then retry completion. Use kanban_block if human input is needed; receipts remain on the task event log.";
    expect(waitsOnPerson(task({ status: "blocked", block_reason: acceptance, block_reason_source: "last_failure_error" }), noPool)).toBe(false);
    // another breaker failure line is still a legacy block to look at
    expect(waitsOnPerson(task({ status: "blocked", block_reason: "worker crashed", block_reason_source: "last_failure_error" }), noPool)).toBe(true);
    // the pool's wait (rule 73) still keeps a typed question out
    expect(waitsOnPerson(task({ status: "blocked", block_kind: "needs_input" }), (b) => (b === "kami" ? "waiting on usage limit · back at 18:00" : null))).toBe(false);
  });

  it("never lists a bot of another computer, an unassigned task, or anything from a board that is not ok", () => {
    const tasks = [task({ id: "t_x", status: "blocked", assignee: "mini:kami" }), task({ id: "t_y", status: "blocked", assignee: "" }), task({ id: "t_z", status: "blocked", assignee: "omh-tui" })];
    expect(blockedAsks(board(tasks), local, noPool)).toEqual([]);
    const mine = [task({ id: "t_k", status: "blocked" })];
    expect(blockedAsks(board(mine), local, noPool)).toHaveLength(1);
    for (const state of ["needs_hermes", "no_board", "unreadable", "refused"] as const) expect(blockedAsks(board(mine, { state }), local, noPool)).toEqual([]);
    expect(blockedAsks({ omh: "missing", board: null }, local, noPool)).toEqual([]);
    expect(blockedAsks(null, local, noPool)).toEqual([]);
  });
});

describe("one shared board read", () => {
  afterEach(() => {
    resetBoard();
    vi.useRealTimers();
  });
  it("joins a read on its way, keeps an answer 30 s, and asks again after that or when fresh", async () => {
    vi.useFakeTimers();
    const ask = vi.fn(async () => board([task({})]));
    resetBoard(ask);
    const [a, b] = await Promise.all([readBoard(), readBoard()]);
    expect(ask).toHaveBeenCalledTimes(1);
    expect(a).toBe(b);
    expect(boardNow()).toBe(a);
    await readBoard();
    expect(ask).toHaveBeenCalledTimes(1); // kept
    vi.advanceTimersByTime(BOARD_TTL_MS + 1);
    await readBoard();
    expect(ask).toHaveBeenCalledTimes(2);
    await readBoard(true);
    expect(ask).toHaveBeenCalledTimes(3);
    expect(ask).toHaveBeenCalledWith("bots.kanban_board", {});
  });
  it("a failed read is unavailable, never a throw", async () => {
    resetBoard(async () => {
      throw new Error("bridge down");
    });
    expect(await readBoard()).toEqual({ omh: "unavailable", board: null });
  });
});

describe("This bot › Plans: run cards", () => {
  const sum = (over: Partial<AgentRunSummary>): AgentRunSummary => ({
    id: "dag:s/r",
    kind: "dag",
    owner: { type: "bot", id: "kami" },
    title: "omh-dap",
    state: "running",
    started: 1,
    updated: 2,
    counts: { nodes: 5, done: 3, running: 1, failed: 0 },
    ...over,
  });
  it("only the bot's dag runs; the goal is the title (else the name); the state and 3/5", () => {
    const runs = [sum({ id: "dag:a/b", goal: "Ship the debug tool" }), sum({ id: "deleg:x", kind: "delegate" }), sum({ id: "dag:c/d", goal: "  ", state: "done" })];
    expect(planRuns(runs).map((r) => r.id)).toEqual(["dag:a/b", "dag:c/d"]);
    expect(planCard(runs[0])).toEqual({ id: "dag:a/b", title: "Ship the debug tool", state: "running", stateKey: "graph.run.running", done: 3, total: 5 });
    expect(planCard(runs[2]).title).toBe("omh-dap");
    expect(planCard(runs[2]).stateKey).toBe("graph.run.done");
    expect(planRuns(null)).toEqual([]);
  });
  it("runs from the bot's chat or threads first, the rest after in list order; a badge only for those started elsewhere", () => {
    const runs = [
      sum({ id: "dag:room", origin: { session: "r", kind: "room", source: "bot_room", title: "Triage" } }),
      sum({ id: "dag:none" }),
      sum({ id: "dag:main", origin: { session: "m", kind: "main" } }),
      sum({ id: "dag:cron", origin: { session: "c", kind: "cron", title: "Brief" } }),
      sum({ id: "dag:th", origin: { session: "t", kind: "thread", title: "Fix it" } }),
      sum({ id: "dag:sub", origin: { session: "s", kind: "subagent", title: "helper" } }),
      sum({ id: "dag:dc", origin: { session: "d", kind: "other", source: "discord", title: "#general" } }),
    ];
    expect(planRuns(runs).map((r) => r.id)).toEqual(["dag:main", "dag:th", "dag:room", "dag:none", "dag:cron", "dag:sub", "dag:dc"]);
    const badge = (id: string) => planCard(runs.find((r) => r.id === id)!).origin;
    // an older bridge (a peer) still says `auto` for an automation run
    const legacy = { ...runs[0], origin: { session: "c", kind: "auto" as unknown as "cron" } };
    expect(planCard(legacy).origin).toEqual({ kind: "cron", key: "origin.auto" });
    expect(badge("dag:main")).toBeUndefined();
    expect(badge("dag:th")).toBeUndefined();
    expect(badge("dag:none")).toBeUndefined();
    expect(badge("dag:room")).toEqual({ kind: "room", key: "origin.room" });
    expect(badge("dag:cron")).toEqual({ kind: "cron", key: "origin.auto" });
    expect(badge("dag:sub")).toEqual({ kind: "subagent", key: "origin.subagent" });
    expect(badge("dag:dc")).toEqual({ kind: "other", key: "origin.other" });
  });
  it("Done means is the run's criteria; links are each node's PR once, with GitHub's state over the same number", () => {
    const node = (id: string, pr?: RunNode["pr"]): RunNode => ({ id, label: id, deps: [], layer: 0, state: "done", attempts: [], ...(pr ? { pr } : {}) });
    const run = {
      criteria: [{ id: "c1", text: "The tool is opt-in" }, { id: "c2", text: "The A/B gate passes" }],
      nodes: [node("a", { number: 12, repo: "o/r", url: "https://github.com/o/r/pull/12" }), node("b"), node("c", { number: 12, repo: "o/r" }), node("d", { number: 13, repo: "o/r" })],
    };
    const got = planDetail(run, { a: { number: 12, repo: "o/r", state: "merged" }, d: { number: 99, state: "open" } });
    expect(got.criteria.map((c) => c.text)).toEqual(["The tool is opt-in", "The A/B gate passes"]);
    expect(got.links).toEqual([
      { number: 12, repo: "o/r", url: "https://github.com/o/r/pull/12", state: "merged" },
      { number: 13, repo: "o/r" }, // the state named another number: not laid over
    ]);
    expect(planDetail({ nodes: [] }).criteria).toEqual([]);
  });
  it("shows the latest criteria even with an unchanged count, retaining a newer detail or an older peer's only copy", () => {
    const first = { id: "api", text: "API works", status: "met" as const };
    const second = { id: "docs", text: "Docs match", status: "unchecked" as const };
    const old = { updated: 1, criteria: [first, second] };
    const retry = { updated: 2, criteria: [{ ...first, status: "unchecked" as const }, { ...second, status: "met" as const }] };
    expect(planCriteria(retry, old)).toEqual(retry.criteria);
    expect(planCriteria(old, retry)).toEqual(retry.criteria);
    expect(planCriteria({ updated: 3 }, retry)).toEqual(retry.criteria);
    expect(planCriteria({ ...retry, updated: 1 }, old)).toEqual(retry.criteria);
  });
  it("a card says the criteria count the bridge sent, and Done means keeps each criterion's recorded status", () => {
    const summary = (over: Partial<AgentRunSummary>): AgentRunSummary => ({
      id: "dag:s/r", kind: "dag", owner: { type: "bot", id: "kami" }, title: "r", state: "done", started: 1, updated: 2,
      counts: { nodes: 2, done: 2, running: 0, failed: 0 }, ...over,
    });
    // a done run with one criterion unmet reads differently from a fully met one, without opening it
    expect(planCard(summary({ criteriaCount: { met: 1, total: 2 } })).criteriaCount).toEqual({ met: 1, total: 2 });
    expect(planCard(summary({ criteriaCount: { met: 2, total: 2 } })).criteriaCount).toEqual({ met: 2, total: 2 });
    // no criteria, or an older bridge that sends them without a count: the card is as it was
    expect("criteriaCount" in planCard(summary({}))).toBe(false);
    expect("criteriaCount" in planCard(summary({ criteria: [{ id: "c1", text: "The tool is opt-in" }] }))).toBe(false);
    expect(planCard(summary({}))).toEqual({ id: "dag:s/r", title: "r", state: "done", stateKey: "graph.run.done", done: 2, total: 2 });
    const criteria = [
      { id: "c1", text: "The tool is opt-in", status: "met" as const, node: "check", attempt: 2 },
      { id: "c2", text: "The A/B gate passes", status: "unchecked" as const },
    ];
    expect(planDetail({ nodes: [], criteria }).criteria).toEqual(criteria);
  });
});
