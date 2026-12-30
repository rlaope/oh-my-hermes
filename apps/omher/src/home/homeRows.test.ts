// The home screen's groups: which of waiting, failed, running, next and recent a thing belongs to, in what order, and
// what folds. The facts are plain values (homeFacts.ts reads them off the stores), so nothing here needs a store.
import { describe, expect, it } from "vitest";
import type { Automation, Bot } from "../lib/protocol";
import type { AgentRunSummary } from "../lib/runs";
import { initialState, type AppState, type Chat } from "../state/store";
import { botFacts, chatFacts, routineFacts } from "./homeFacts";
import { buildHome, NEXT_SHOWN, RECENT_MS, RECENT_SHOWN, RUNNING_SHOWN, type ChatFact, type HomeInput, type PlanFact, type RoutineFact, type TermFact } from "./homeRows";

const NOW = 1_800_000_000_000;
const MIN = 60_000;

const chat = (key: string, p: Partial<ChatFact> = {}): ChatFact => ({
  key,
  bot: key,
  name: key,
  open: { to: "bot", bot: key },
  asks: [],
  turn: null,
  last: null,
  ...p,
});
const turn = (ago: number, step = "Reading a.log") => ({ startedAt: NOW - ago, step });
const ask = (id: string, ago: number, text = `question ${id}`) => ({ id, text, ts: NOW - ago });
const done = (ago: number, text = "all good") => ({ outcome: "done" as const, at: NOW - ago, text });
const failed = (ago: number, text = "boom") => ({ outcome: "error" as const, at: NOW - ago, text });

const term = (id: string, p: Partial<TermFact> = {}): TermFact => ({ id, name: id, agent: "claude", state: "idle", since: NOW - MIN, line: "", ...p });

const summary = (id: string, p: Partial<AgentRunSummary> = {}): AgentRunSummary => ({
  id,
  kind: "dag",
  owner: { type: "bot", id: "kami" },
  title: id,
  state: "running",
  started: (NOW - 5 * MIN) / 1000,
  updated: (NOW - MIN) / 1000,
  counts: { nodes: 12, done: 7, running: 2, failed: 0 },
  ...p,
});
const plan = (id: string, p: Partial<AgentRunSummary> = {}, bot = "kami"): PlanFact => ({ bot, botName: bot, run: summary(id, p) });

const routine = (key: string, next: number | null, p: Partial<RoutineFact> = {}): RoutineFact => ({ key, bot: "kami", botName: "Kami", name: key, next, last: { status: "ok", at: NOW - 3_600_000 }, ...p });

const home = (p: Partial<HomeInput> = {}) => buildHome({ chats: [], terms: [], plans: [], routines: [], ...p }, NOW);
const keys = (rows: { key: string }[]) => rows.map((r) => r.key);

describe("waiting", () => {
  it("a chat with an open ask is waiting, even while its turn runs", () => {
    const h = home({ chats: [chat("kami", { asks: [ask("a1", 4 * MIN)], turn: turn(9 * MIN) })] });
    expect(keys(h.waiting)).toEqual(["kami"]);
    expect(h.running).toEqual([]);
    expect(h.counts).toEqual({ waiting: 1, failed: 0, running: 0 });
    expect(h.waiting[0]).toMatchObject({ mark: "waiting", line: "question a1", at: NOW - 4 * MIN, open: { to: "ask", key: "kami", id: "a1" } });
  });

  it("several asks in one chat are one row: the oldest ask, and how many more wait", () => {
    const h = home({ chats: [chat("kami", { asks: [ask("a2", 1 * MIN), ask("a1", 8 * MIN), ask("a3", 3 * MIN)] })] });
    expect(h.waiting).toHaveLength(1);
    expect(h.waiting[0]).toMatchObject({ line: "question a1", more: 2, at: NOW - 8 * MIN });
  });

  it("the longest wait is first, across chats and terminals", () => {
    const h = home({
      chats: [chat("friren", { asks: [ask("f", 2 * MIN)] }), chat("kami", { asks: [ask("k", 9 * MIN)] })],
      terms: [term("t1", { state: "waiting", ask: ask("x", 5 * MIN, "Bash command: ls") })],
    });
    expect(keys(h.waiting)).toEqual(["kami", "term:t1", "friren"]);
    expect(h.waiting[1]).toMatchObject({ kind: "term", agent: "claude", line: "Bash command: ls", open: { to: "ask", key: "term:t1", id: "x" } });
  });
});

describe("failed", () => {
  it("the last turn ended in an error: failed, newest first", () => {
    const h = home({ chats: [chat("kami", { last: failed(30 * MIN) }), chat("friren", { last: failed(2 * MIN, "no account") })] });
    expect(keys(h.failed)).toEqual(["friren", "kami"]);
    expect(h.failed[0]).toMatchObject({ mark: "failed", line: "no account", at: NOW - 2 * MIN });
  });

  it("a turn the person stopped is not a failure, and an old failure has aged out", () => {
    const h = home({
      chats: [chat("a", { last: { outcome: "interrupted", at: NOW - MIN, text: "" } }), chat("b", { last: failed(RECENT_MS + MIN) }), chat("c", { last: failed(RECENT_MS - MIN) })],
    });
    expect(keys(h.failed)).toEqual(["c"]);
  });

  it("a new turn after the failure moves the chat to running", () => {
    const h = home({ chats: [chat("kami", { last: failed(10 * MIN), turn: turn(MIN) })] });
    expect(h.failed).toEqual([]);
    expect(keys(h.running)).toEqual(["kami"]);
  });

  it("a plan with a failed node is failed, live or not; its nodes are counted", () => {
    const h = home({
      plans: [
        plan("run-failed", { state: "failed", ended: (NOW - 40 * MIN) / 1000, updated: (NOW - 40 * MIN) / 1000, counts: { nodes: 4, done: 1, running: 0, failed: 0 } }),
        plan("live-bad", { counts: { nodes: 12, done: 7, running: 1, failed: 2 } }),
        plan("over-bad", { state: "done", ended: (NOW - 20 * MIN) / 1000, updated: (NOW - 20 * MIN) / 1000, counts: { nodes: 4, done: 3, running: 0, failed: 1 } }),
      ],
    });
    expect(keys(h.failed)).toEqual(["plan:kami:live-bad", "plan:kami:over-bad", "plan:kami:run-failed"]);
    expect(h.running).toEqual([]);
    expect(h.failed[0]).toMatchObject({ mark: "failed", nodes: { done: 7, total: 12, failed: 2 }, open: { to: "plan", bot: "kami", run: "live-bad" } });
    expect(h.counts.failed).toBe(3);
  });

  it("a plan that failed a day ago has aged out", () => {
    const h = home({ plans: [plan("old", { state: "failed", updated: (NOW - RECENT_MS - MIN) / 1000, ended: (NOW - RECENT_MS - MIN) / 1000 })] });
    expect(h.failed).toEqual([]);
  });
});

describe("running", () => {
  it("a running turn shows its step; the longest running is first, so rows stay put as new ones join", () => {
    const h = home({ chats: [chat("b", { turn: turn(1 * MIN, "Editing x.ts") }), chat("a", { turn: turn(7 * MIN) })] });
    expect(keys(h.running)).toEqual(["a", "b"]);
    expect(h.running[1]).toMatchObject({ mark: "running", line: "Editing x.ts", at: NOW - MIN });
  });

  it("a thread the bridge lists as running before its chat was read is running with no clock", () => {
    const h = home({ chats: [chat("fold:kami:t1", { open: { to: "thread", bot: "kami", thread: "t1" }, listedRunning: true })] });
    expect(h.running[0]).toMatchObject({ at: null, open: { to: "thread", bot: "kami", thread: "t1" } });
  });

  it("only the first five show; the rest wait behind a count, and the summary counts all of them", () => {
    const chats = Array.from({ length: RUNNING_SHOWN + 2 }, (_, i) => chat(`c${i}`, { turn: turn((20 - i) * MIN) }));
    const h = home({ chats });
    expect(h.running).toHaveLength(RUNNING_SHOWN);
    expect(h.runningMore).toHaveLength(2);
    expect(h.counts.running).toBe(RUNNING_SHOWN + 2);
    expect(keys([...h.running, ...h.runningMore])).toEqual(chats.map((c) => c.key));
  });

  it("a working terminal is running; an idle one is not listed anywhere", () => {
    const h = home({ terms: [term("t1", { state: "working", agent: "codex", line: "Running tests" }), term("t2")] });
    expect(keys(h.running)).toEqual(["term:t1"]);
    expect(h.running[0]).toMatchObject({ kind: "term", agent: "codex", line: "Running tests", open: { to: "term", session: "t1" } });
    expect(h.recent).toEqual([]);
  });

  it("a live plan with no failure shows its node count", () => {
    const h = home({ plans: [plan("p1")] });
    expect(h.running[0]).toMatchObject({ kind: "plan", name: "p1", nodes: { done: 7, total: 12, failed: 0 }, at: NOW - 5 * MIN });
  });

  it("a stale, cancelled or paused plan is not running, done or failed", () => {
    const h = home({ plans: [plan("s", { stale: true }), plan("c", { state: "cancelled", ended: (NOW - MIN) / 1000 }), plan("p", { state: "paused", updated: (NOW - MIN) / 1000 })] });
    expect(h.running).toEqual([]);
    expect(h.recent).toEqual([]);
    expect(h.failed).toEqual([]);
  });
  it("a plan that needs a repair or stopped is failed, never done", () => {
    const at = { updated: (NOW - MIN) / 1000, counts: { nodes: 2, done: 1, running: 0, failed: 0 } };
    const h = home({ plans: [plan("n", { state: "needs_repair", ...at }), plan("x", { state: "stopped", ...at })] });
    expect(keys(h.failed).sort()).toEqual(["plan:kami:n", "plan:kami:x"]);
    expect(h.recent).toEqual([]);
  });
});

describe("next", () => {
  it("the three soonest runs, soonest first; a job with no next time is left out", () => {
    const rs = [routine("d", NOW + 4 * 3_600_000), routine("a", NOW + 10 * MIN), routine("none", null), routine("c", NOW + 2 * 3_600_000), routine("b", NOW + 30 * MIN)];
    const h = home({ routines: rs });
    expect(h.next).toHaveLength(NEXT_SHOWN);
    expect(keys(h.next)).toEqual(["a", "b", "c"]);
    expect(h.next[0]).toMatchObject({ mark: "scheduled", at: NOW + 10 * MIN, result: "ok", open: { to: "routine", bot: "kami", job: "a" } });
  });

  it("the last result rides along: failed, or never run", () => {
    const h = home({ routines: [routine("x", NOW + MIN, { last: { status: "failed", at: NOW - MIN } }), routine("y", NOW + 2 * MIN, { last: { status: "never", at: null } })] });
    expect(h.next.map((r) => r.result)).toEqual(["failed", "never"]);
  });
});

describe("recent", () => {
  it("the newest finished things of every kind, newest first; one past the window is gone", () => {
    const h = home({
      chats: [chat("a", { last: done(5 * MIN) }), chat("b", { last: done(1 * MIN, "") }), chat("old", { last: done(RECENT_MS + MIN) })],
      terms: [term("t1", { state: "ok", since: NOW - 3 * MIN, line: "exit 0" })],
      plans: [plan("p", { state: "done", ended: (NOW - 2 * MIN) / 1000, updated: (NOW - 2 * MIN) / 1000, counts: { nodes: 4, done: 4, running: 0, failed: 0 } })],
    });
    expect(keys(h.recent)).toEqual(["b", "plan:kami:p", "term:t1", "a"]);
    expect(h.recent[0]).toMatchObject({ mark: "done", line: "" });
  });

  it("past five, the oldest drop off", () => {
    const chats = Array.from({ length: RECENT_SHOWN + 3 }, (_, i) => chat(`c${i}`, { last: done((i + 1) * MIN) }));
    const h = home({ chats });
    expect(keys(h.recent)).toEqual(["c0", "c1", "c2", "c3", "c4"]);
  });

  it("a chat that is running or waiting is not also listed as finished", () => {
    const h = home({ chats: [chat("a", { last: done(MIN), turn: turn(MIN) }), chat("b", { last: done(MIN), asks: [ask("q", MIN)] })] });
    expect(h.recent).toEqual([]);
  });
});

describe("quiet", () => {
  it("quiet when nothing waits, fails or runs, whatever is scheduled or finished", () => {
    expect(home().quiet).toBe(true);
    expect(home({ routines: [routine("a", NOW + MIN)], chats: [chat("a", { last: done(MIN) })] }).quiet).toBe(true);
    expect(home({ chats: [chat("a", { turn: turn(MIN) })] }).quiet).toBe(false);
    expect(home({ chats: [chat("a", { last: failed(MIN) })] }).quiet).toBe(false);
  });
});

describe("control room breakdown, bots fleet, terminals, and overview", () => {
  it("breaks down waiting, failed, and running counts by source", () => {
    const h = home({
      chats: [
        chat("kami", { asks: [ask("a1", 2 * MIN)] }),
        chat("friren", { last: failed(MIN) }),
        chat("omh-tui", { turn: turn(MIN) }),
      ],
      terms: [
        term("t1", { state: "waiting", ask: ask("ta", MIN) }),
        term("t2", { state: "working", line: "pnpm test" }),
      ],
      plans: [
        plan("p-live"),
        plan("p-bad", { state: "failed", ended: (NOW - MIN) / 1000, updated: (NOW - MIN) / 1000 }),
      ],
    });
    expect(h.breakdown).toEqual({
      waiting: { chats: 1, terms: 1 },
      failed: { chats: 1, plans: 1 },
      running: { chats: 1, terms: 1, plans: 1 },
    });
  });

  it("orders bot fleet by waiting, failed, running, unread, online, offline", () => {
    const h = home({
      bots: [
        { name: "b-off", displayName: "Off", model: "claude", status: "offline", unread: 0, threads: 0, line: "", at: null, open: { to: "bot", bot: "b-off" } },
        { name: "b-on", displayName: "On", model: "gpt-5", status: "online", unread: 0, threads: 1, line: "ready", at: NOW - 5 * MIN, open: { to: "bot", bot: "b-on" } },
        { name: "b-unread", displayName: "Unread", model: "gpt-5", status: "online", unread: 3, threads: 0, line: "new msg", at: NOW - 2 * MIN, open: { to: "bot", bot: "b-unread" } },
        { name: "b-run", displayName: "Run", model: "sonnet", status: "running", unread: 0, threads: 2, line: "Running tests", at: NOW - MIN, open: { to: "bot", bot: "b-run" } },
        { name: "b-fail", displayName: "Fail", model: "opus", status: "failed", unread: 0, threads: 0, line: "timeout", at: NOW - MIN, open: { to: "bot", bot: "b-fail" } },
        { name: "b-wait", displayName: "Wait", model: "opus", status: "waiting", unread: 1, threads: 1, line: "Approve?", at: NOW - MIN, open: { to: "ask", key: "b-wait", id: "q1" } },
      ],
    });
    expect(h.bots.map((b) => b.name)).toEqual(["b-wait", "b-fail", "b-run", "b-unread", "b-on", "b-off"]);
    expect(h.overview.botsOnline).toBe(5);
    expect(h.overview.botsTotal).toBe(6);
  });

  it("orders terminal workspace rows by waiting, working, overlap, idle, paused, done/failed and computes overview", () => {
    const h = home({
      terminals: [
        { id: "t-done", name: "Done", agent: "claude", folder: "app", state: "done", since: NOW - 5 * MIN, line: "", ports: [], overlapFiles: [], open: { to: "term", session: "t-done" } },
        { id: "t-paused", name: "Paused", agent: "codex", folder: "api", state: "paused", since: NOW - 4 * MIN, line: "", ports: [], overlapFiles: [], open: { to: "term", session: "t-paused" } },
        { id: "t-idle", name: "Idle", agent: null, folder: "web", state: "idle", since: NOW - 3 * MIN, line: "", ports: [3000], overlapFiles: [], open: { to: "term", session: "t-idle" } },
        { id: "t-over", name: "Overlap", agent: "claude", folder: "web", state: "idle", since: NOW - 2 * MIN, line: "", ports: [], overlapFiles: ["src/app.ts"], open: { to: "term", session: "t-over" } },
        { id: "t-work", name: "Work", agent: "codex", folder: "core", state: "working", since: NOW - 6 * MIN, line: "pytest", ports: [8080], overlapFiles: [], open: { to: "term", session: "t-work" } },
        { id: "t-wait", name: "Wait", agent: "claude", folder: "core", state: "waiting", since: NOW - MIN, line: "Run rm?", ports: [], overlapFiles: [], open: { to: "ask", key: "term:t-wait", id: "a1" } },
      ],
      chats: [chat("fold:kami:th1", { open: { to: "thread", bot: "kami", thread: "th1" }, turn: turn(MIN) })],
      plans: [plan("p1")],
    });
    expect(h.terminals.map((t) => t.id)).toEqual(["t-wait", "t-work", "t-over", "t-idle", "t-paused", "t-done"]);
    expect(h.overview).toMatchObject({ termsLive: 4, termsTotal: 6, threadsRunning: 1, plansLive: 1 });
  });
});

describe("홈 화면 숨긴 봇 완전 필터링", () => {
  const bot = (name: string, displayName: string): Bot => ({
    name,
    display_name: displayName,
    is_default: false,
    description: "",
    model: "claude-opus-5-5",
    provider: "anthropic",
    status: "online",
    running: false,
  });

  const emptyChat = (extra: Partial<Chat> = {}): Chat => ({
    loaded: true,
    loading: false,
    items: [],
    messages: [],
    turn: null,
    lastTurn: null,
    pendingAsks: [],
    queued: [],
    held: [],
    model: "",
    provider: "",
    ...extra,
  } as unknown as Chat);

  const stateWith = (roster: string[] | null): AppState => {
    const base = initialState();
    return {
      ...base,
      bots: [bot("bot-1", "Bot One"), bot("hermes", "Hermes")],
      chats: {
        "bot-1": emptyChat({ lastTurn: { id: "t0", outcome: "done", startedAt: NOW - 2 * MIN, endedAt: NOW - MIN, status: "", steps: [], skills: [], streaming: "" } }),
        hermes: emptyChat({ turn: { id: "t1", startedAt: NOW - MIN, status: "Thinking", steps: [], skills: [], streaming: "" } }),
        "fold:hermes:th-1": emptyChat({ turn: { id: "t2", startedAt: NOW - MIN, status: "Thinking", steps: [], skills: [], streaming: "" } }),
      },
      threads: {
        "bot-1": [{ thread: "th-visible", title: "Visible thread", cwd: "/w", started_at: NOW / 1000, running: true, needs: false, message_count: 1 }],
        hermes: [{ thread: "th-1", title: "Hidden thread", cwd: "/w", started_at: NOW / 1000, running: true, needs: false, message_count: 1 }],
      },
      automations: [
        { id: "r1", bot: "bot-1", name: "Visible routine", enabled: true, paused: false, next_run_at: (NOW + MIN) / 1000, last_run_at: null } as unknown as Automation,
        { id: "r2", bot: "hermes", name: "Hidden routine", enabled: true, paused: false, next_run_at: (NOW + MIN) / 1000, last_run_at: null } as unknown as Automation,
      ],
      ui: {
        ...base.ui,
        pinned: [],
        roster,
      },
    };
  };

  it("roster가 로드되면 숨긴 봇이 botFacts, chatFacts, routineFacts에서 완전히 제외된다", () => {
    const s = stateWith(["bot-1"]);
    expect(botFacts(s).map((b) => b.name)).toEqual(["bot-1"]);
    expect(chatFacts(s).map((c) => c.bot)).toEqual(["bot-1", "bot-1"]);
    expect(routineFacts(s.automations, [bot("bot-1", "Bot One")]).map((r) => r.bot)).toEqual(["bot-1"]);
  });

  it("roster가 null(로드 전)일 때만 state.bots 전체 폴백을 허용한다", () => {
    const s = stateWith(null);
    expect(botFacts(s).map((b) => b.name)).toEqual(["bot-1", "hermes"]);
    expect(chatFacts(s).map((c) => c.bot)).toEqual(["bot-1", "hermes", "hermes", "bot-1"]);
  });
});
