// Tasks › Items › All bots (K2), plans as items (K3) and blocked Kanban tasks in Needs you (K5), against the mock
// bridge. The board comes from rule 77's `bots.kanban_board` (mock.board sets it); the plans from `runs.list`.
// Shots (the board and the Needs-you entry, dark and light): OMHER_SHOTS=<dir>.
import { expect, test, type Page } from "@playwright/test";
import { dockPanel } from "./panel-dock";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS || "";

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "kv1") res(msg);
    };
    ws.send(JSON.stringify({ id: "kv1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}
type Call = { op: string; params: Record<string, unknown> };
const calls = async (op: string): Promise<Call[]> => ((await mock("mock.calls")).calls as Call[]).filter((c) => c.op === op);

async function shot(page: Page, name: string) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  await page.screenshot({ path: join(SHOTS, name), animations: "disabled" });
}

const NOW = Math.floor(Date.now() / 1000);
const task = (id: string, title: string, status: string, assignee: string, over: Record<string, unknown> = {}) => ({
  id, title, status, assignee, lane: "queued", evidence: "not run", parents: [], children: [],
  created_at: NOW - 3600, updated_at: NOW - 600, started_at: null, completed_at: null, runs: 0, retry_pending: false, contract: null, worker: null, ...over,
});
// three bots, every column, a scheduled and an archived task, a verified and a reported done, a blocked task that waits
// on the person (typed needs_input) and one that waits on CI (typed transient), a legacy block Hermes kept no kind for,
// a retry Hermes makes itself, its PR-acceptance receipt, and a task of a bot on another computer
const ACCEPTANCE =
  "PR acceptance pending: required checks still running on 1a2b3c4 Fix required failures, rerun infrastructure checks or wait, then retry completion. Use kanban_block if human input is needed; receipts remain on the task event log.";
const TASKS = [
  task("t_1a2b3c01", "Sort the incoming bug reports", "triage", "friren"),
  task("t_1a2b3c02", "Draft the release notes", "todo", "kami"),
  task("t_1a2b3c03", "Retry the nightly build", "scheduled", "default"),
  task("t_1a2b3c04", "Write the migration guide", "ready", "friren"),
  task("t_1a2b3c05", "Build the board view", "running", "kami", { lane: "running", evidence: "running", worker: { model: "claude-opus-5-5", effort: "high", tokens: 1, turns: 1, tools: 1 } }),
  task("t_1a2b3c06", "Pick the bucket region", "blocked", "kami", { lane: "blocked", evidence: "blocked", block_reason: "Which region should the bucket be in: Seoul or Tokyo?", block_reason_source: "blocked", block_kind: "needs_input", updated_at: NOW - 900 }),
  task("t_1a2b3c07", "Wait for CI on the docs PR", "blocked", "default", { lane: "blocked", evidence: "blocked", block_reason: "PR #3300 checks pending", block_reason_source: "blocked", block_kind: "transient" }),
  task("t_1a2b3c0d", "Tidy the old labels", "blocked", "friren", { lane: "blocked", evidence: "blocked", block_reason: "stuck", block_reason_source: "blocked", updated_at: NOW - 300 }),
  task("t_1a2b3c0e", "Ship the docs PR", "blocked", "kami", { lane: "blocked", evidence: "blocked", block_reason: ACCEPTANCE, block_reason_source: "last_failure_error" }),
  task("t_1a2b3c0f", "Retry the upload", "blocked", "kami", { lane: "blocked", evidence: "blocked", block_reason: "Which bucket?", block_reason_source: "blocked", block_kind: "needs_input", retry_pending: true }),
  task("t_1a2b3c08", "Review the copy", "review", "friren"),
  task("t_1a2b3c09", "Pin the boundary rule", "done", "kami", { lane: "done", evidence: "verified", completed_at: NOW - 300, worker: { model: "gpt-6.1-sol", effort: "medium", tokens: 1, turns: 1, tools: 1 } }),
  task("t_1a2b3c0a", "Update the changelog", "done", "default", { lane: "done", evidence: "reported done", completed_at: NOW - 200 }),
  task("t_1a2b3c0b", "Old idea", "archived", "kami"),
  task("t_1a2b3c0c", "Ask on the server", "blocked", "mini-kami", { block_reason: "Which port?" }),
];
const BOARD = { state: "ok", board: "default", boards: ["default"], hermes_version_ok: true, min: "0.23.5", dispatcher_presence: "observed", selection_capped: false, tasks: TASKS };
// kami's item page for the blocked task (kanban.show on kami)
const ITEMS = {
  t_1a2b3c06: { title: "Pick the bucket region", status: "blocked", assignee: "kami", body: "Done means: the bucket exists in the region you picked.", result: "", created_at: NOW - 3600, started_at: NOW - 1200, completed_at: null, session_id: null, error: null, pr: null, waiting: "Which region should the bucket be in: Seoul or Tokyo?",
    events: [{ kind: "created", line: "", at: NOW - 3600 }, { kind: "blocked", line: "Which region should the bucket be in: Seoul or Tokyo?", at: NOW - 900 }] },
};

async function openItems(page: Page, theme: "dark" | "light" = "dark") {
  await page.emulateMedia({ colorScheme: theme });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("tasks-open").click();
  await page.getByTestId("tasks-scope-items").click();
  await expect(page.getByTestId("items-view")).toBeVisible();
}

test.beforeEach(async ({ page }) => {
  await mock("mock.reset");
  await page.addInitScript(() => localStorage.removeItem("omher.tasks"));
});

test("All bots: every column from bots.kanban_board, faces, model marks, evidence and waiting lines; remembered", async ({ page }) => {
  await mock("mock.board", { board: BOARD, items: ITEMS });
  await openItems(page);
  await page.getByTestId("items-view-all").click();
  await expect(page.getByTestId("items-view-all")).toHaveAttribute("aria-pressed", "true");
  const cols = page.getByTestId("kv-cols");
  for (const c of ["triage", "todo", "ready", "running", "blocked", "review", "done"]) await expect(cols.getByTestId(`kv-col-${c}`)).toBeVisible();
  // scheduled waits in To do; archived is not shown
  await expect(page.getByTestId("kv-col-todo").getByTestId("kv-card-t_1a2b3c03")).toBeVisible();
  await expect(page.getByTestId("kv-card-t_1a2b3c0b")).toHaveCount(0);
  // the assignee's face and name, the worker's model mark
  const running = page.getByTestId("kv-card-t_1a2b3c05");
  await expect(running.getByTestId("kv-who")).toHaveText("Kami");
  await expect(running.locator("img.ui-av")).toBeVisible();
  await expect(running.getByTestId("kv-model")).toBeVisible();
  await expect(page.getByTestId("kv-card-t_1a2b3c01").getByTestId("kv-who")).toHaveText("Friren");
  await expect(page.getByTestId("kv-card-t_1a2b3c04").getByTestId("kv-model")).toHaveCount(0);
  // a done card: a green check only for verified, gray "reported done" otherwise
  await expect(page.getByTestId("kv-card-t_1a2b3c09").getByTestId("kv-evidence")).toHaveText("verified");
  await expect(page.getByTestId("kv-card-t_1a2b3c09").getByTestId("kv-evidence")).toHaveAttribute("data-verified", "true");
  await expect(page.getByTestId("kv-card-t_1a2b3c0a").getByTestId("kv-evidence")).toHaveText("reported done");
  await expect(page.getByTestId("kv-card-t_1a2b3c0a").getByTestId("kv-evidence")).toHaveAttribute("data-verified", "false");
  await expect(page.getByTestId("kv-card-t_1a2b3c06").getByTestId("kv-wait")).toHaveText("Which region should the bucket be in: Seoul or Tokyo?");
  // each column scrolls by itself
  expect(await page.getByTestId("kv-col-done").locator(".kv-col-list").evaluate((el) => getComputedStyle(el).overflowY)).toBe("auto");
  // the board scrolls sideways with a cue: the edge with columns beyond it fades
  await expect(cols).toHaveAttribute("data-more", "right");
  expect(await cols.evaluate((el) => getComputedStyle(el).maskImage)).toContain("linear-gradient");
  await cols.evaluate((el) => el.scrollBy({ left: 10_000 }));
  await expect(cols).toHaveAttribute("data-more", "left");
  await cols.evaluate((el) => el.scrollTo({ left: 0 }));
  await expect(cols).toHaveAttribute("data-more", "right");
  // one board, no switcher; a dispatcher was seen, no line about it
  await expect(page.getByTestId("kv-boards")).toHaveCount(0);
  await expect(page.getByTestId("kv-no-dispatcher")).toHaveCount(0);
  await shot(page, "kv-board-dark.png");

  // a card opens the existing item page on that bot (kanban.show there)
  await page.getByTestId("kv-card-t_1a2b3c06").click();
  const item = page.getByTestId("items-page");
  await expect(item.getByTestId("items-page-title")).toHaveText("Pick the bucket region");
  await expect(item.getByTestId("items-unblock")).toBeVisible();
  expect((await calls("kanban.show")).map((c) => c.params)).toEqual([{ bot: "kami", task: "t_1a2b3c06" }]);
  await expect(page.getByTestId("kv-card-t_1a2b3c06")).toHaveClass(/\bon\b/);
  // the opened card stays in view beside the item page (the board scrolls to it)
  await expect(page.getByTestId("kv-card-t_1a2b3c06")).toBeInViewport({ ratio: 0.9 });
  // its whole column, past the board's left fade (never under it) and inside the board's right edge
  await expect
    .poll(async () => {
      const [c, b] = await Promise.all([page.getByTestId("kv-col-blocked").boundingBox(), cols.boundingBox()]);
      return !!c && !!b && c.x >= b.x + 60 && c.x + c.width <= b.x + b.width + 1;
    })
    .toBe(true);
  // with the item page open the columns keep their width and the board scrolls sideways (never crushed)
  const w = await page.getByTestId("kv-col-triage").evaluate((el) => el.getBoundingClientRect().width);
  expect(w).toBeGreaterThanOrEqual(195);
  await shot(page, "kv-board-item-dark.png");
  // no writes: the board view only reads
  const ops = ((await mock("mock.calls")).calls as Call[]).map((c) => c.op);
  expect(ops.filter((o) => /kanban\.(comment|unblock)/.test(o))).toEqual([]);

  // the switch is remembered in the Tasks page's state (saved as `omher.tasks`), and the page opens on it again
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem("omher.tasks") ?? "{}").itemsView)).toBe("all");
  await page.getByTestId("bot-friren").click();
  await expect(page.getByTestId("items-board")).toHaveCount(0);
  await page.getByTestId("tasks-open").click();
  await expect(page.getByTestId("items-view-all")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("kv-cols")).toBeVisible();
  await page.emulateMedia({ colorScheme: "light" });
  await expect(page.getByTestId("kv-card-t_1a2b3c05")).toBeVisible();
  await shot(page, "kv-board-light.png");
  await page.getByTestId("kv-card-t_1a2b3c06").click();
  await expect(page.getByTestId("items-page").getByTestId("items-page-title")).toHaveText("Pick the bucket region");
  await shot(page, "kv-board-item-light.png");
});

test("All bots: a board switcher with several boards, the no-dispatcher line, needs_hermes and the empty board", async ({ page }) => {
  await mock("mock.board", { board: { ...BOARD, boards: ["default", "ops"], dispatcher_presence: "not_observed" } });
  await openItems(page);
  await page.getByTestId("items-view-all").click();
  const sw = page.getByTestId("kv-boards");
  await expect(sw).toBeVisible();
  await expect(sw.getByTestId("kv-board-default")).toHaveAttribute("aria-pressed", "true");
  await expect(sw.getByTestId("kv-board-ops")).toBeDisabled();
  await expect(page.getByTestId("kv-no-dispatcher")).toHaveText("No board dispatcher is running, so tasks will not move until the Hermes gateway runs.");

  await mock("mock.board", { board: { ...BOARD, state: "needs_hermes", hermes_version_ok: false, tasks: [] } });
  await page.getByTestId("kv-refresh").click();
  await expect(page.getByTestId("kv-note-hermes")).toContainText("Hermes 0.23.5");
  await expect(page.getByTestId("kv-cols")).toHaveCount(0);

  await mock("mock.board", { board: { ...BOARD, tasks: [] } });
  await page.getByTestId("kv-refresh").click();
  await expect(page.getByTestId("kv-note-empty")).toContainText("hermes kanban create");
});

test("This bot: the bot's dag-ulw runs list as Plans cards; one opens the Plans tab on that run", async ({ page }) => {
  await openItems(page);
  const plans = page.getByTestId("items-group-plans");
  await expect(plans).toBeVisible();
  // after the Kanban groups
  const order = await page.getByTestId("items-list").locator("section").evaluateAll((els) => els.map((e) => e.getAttribute("data-testid")));
  expect(order[order.length - 1]).toBe("items-group-plans");
  await expect(plans.getByTestId("items-plan")).toHaveCount(4);
  const card = plans.locator('[data-run="dag:20261028_093610_1b12a114/route-hint-dedup"]');
  // the goal is the title, the state and "2/2 done"; a `plan` tag where the Kanban rows carry `board`
  await expect(card.getByTestId("items-plan-title")).toHaveText("Route hint drops repeated text, routing tests and per-turn budgets green, one commit ready for PR");
  await expect(card.getByTestId("items-plan-state")).toHaveText("Completed");
  await expect(card.getByTestId("items-plan-count")).toHaveText("2/2 done");
  await expect(card.getByTestId("items-source")).toHaveText("plan");
  await expect(page.getByTestId("items-row-t_f278fe85").getByTestId("items-source")).toHaveText("board");
  // Done means is read only when the card opens
  expect(await calls("runs.get")).toEqual([]);
  await card.getByTestId("items-plan-more").click();
  await expect(card.getByTestId("items-plan-body")).toBeVisible();
  expect((await calls("runs.get")).map((c) => c.params)).toEqual([{ bot: "kami", run: "dag:20261028_093610_1b12a114/route-hint-dedup" }]);
  await shot(page, "kv-plans-dark.png");
  // the title opens the existing Plans tab with that run selected
  await card.getByTestId("items-plan-open").click();
  await expect(page.getByTestId("panel-runs")).toBeVisible();
  await expect(page.getByTestId("run-graph-box")).toHaveAttribute("data-run", "dag:20261028_093610_1b12a114/route-hint-dedup");
});

test("This bot: an opened plan card shows Done means from the run's criteria and its nodes' pull requests", async ({ page }) => {
  const id = "dag:20261130_101010_abcdef12/board-view";
  const node = (nid: string, state: string, pr?: number) => ({ id: nid, label: nid, deps: [], layer: 0, state, attempts: [], ...(pr ? { pr: { number: pr, repo: "rlaope/oh-my-hermes", url: `https://github.com/rlaope/oh-my-hermes/pull/${pr}` } } : {}) });
  await mock("mock.runSet", {
    bot: "kami",
    run: { id, kind: "dag", owner: { type: "bot", id: "kami" }, title: "board-view", goal: "Show the whole Kanban board in omher", state: "running", started: NOW - 600, updated: NOW,
      criteria: [{ id: "c1", text: "Every column of the board shows" }, { id: "c2", text: "A blocked task reaches Needs you" }],
      nodes: [node("read", "done", 3320), node("view", "done", 3320), node("needs", "running", 3321), node("verify", "waiting")] },
  });
  await openItems(page);
  const card = page.getByTestId("items-group-plans").locator(`[data-run="${id}"]`);
  await expect(card.getByTestId("items-plan-title")).toHaveText("Show the whole Kanban board in omher");
  await expect(card.getByTestId("items-plan-count")).toHaveText("2/4 done");
  await card.getByTestId("items-plan-more").click();
  await expect(card.getByTestId("items-plan-criteria").locator("li")).toHaveText(["Every column of the board shows", "A blocked task reaches Needs you"]);
  // each PR once, in node order
  await expect(card.getByTestId("items-plan-pr")).toHaveText(["#3320", "#3321"]);
  await shot(page, "kv-plan-open-dark.png");
});

test("an expanded plan follows new verify reads without reloading unchanged PRs", async ({ page }) => {
  const id = "dag:20261130_101010_abcdef12/retry";
  const setRun = (api: string, docs: string) => mock("mock.runSet", {
    bot: "kami",
    run: {
      id, kind: "dag", owner: { type: "bot", id: "kami" }, title: "retry", state: "running", started: NOW - 60,
      criteria: [{ id: "api", text: "API works", status: api }, { id: "docs", text: "Docs match", status: docs }],
      criteriaCount: { met: [api, docs].filter((status) => status === "met").length, total: 2 },
      nodes: [{ id: "build", label: "build", deps: [], layer: 0, state: "done", attempts: [], pr: { number: 3320 } }],
    },
  });
  const refresh = async () => {
    const count = (await calls("runs.list")).length;
    await page.getByTestId("items-refresh").click();
    await expect.poll(async () => (await calls("runs.list")).length).toBeGreaterThan(count);
  };
  const reads = async (op: string) => (await calls(op)).filter((c) => c.params.run === id).length;
  await setRun("met", "unmet");
  await openItems(page);
  const card = page.getByTestId("items-group-plans").locator(`[data-run="${id}"]`);
  await card.getByTestId("items-plan-more").click();
  const lines = card.getByTestId("items-plan-criteria").locator("li");
  await expect(lines).toHaveText(["✓ met API works", "✕ unmet Docs match"]);
  await expect.poll(() => reads("runs.prs")).toBe(1);
  await refresh(); // Unchanged poll. The next revision still has one criterion met, but a different one.
  await setRun("unmet", "met");
  await refresh();
  await expect(card.getByTestId("items-plan-criteria-count")).toHaveText("1/2 criteria met");
  await expect(lines).toHaveText(["✕ unmet API works", "✓ met Docs match"]);
  await setRun("unchecked", "unchecked");
  await refresh();
  await expect(card.getByTestId("items-plan-criteria-count")).toHaveText("0/2 criteria met");
  await expect(lines).toHaveText(["○ unchecked API works", "○ unchecked Docs match"]);
  await expect(card.getByTestId("items-plan-more")).toHaveAttribute("aria-expanded", "true");
  expect(await reads("runs.get")).toBe(1);
  expect(await reads("runs.prs")).toBe(1);
});

test("This bot: Done means opens each criterion with the status its verify node reported; the card, the run header and the node's drawer say the same", async ({ page }) => {
  const id = "dag:20261130_101010_abcdef12/export-api";
  const at = (n: number, outcome: string, read: string[]) => ({
    n, outcome, started: NOW - 500 + n * 100, ended: NOW - 450 + n * 100,
    criteria: ["api", "docs", "perf"].map((c, i) => ({ id: c, status: read[i] })),
  });
  await mock("mock.runSet", {
    bot: "kami",
    run: { id, kind: "dag", owner: { type: "bot", id: "kami" }, title: "export-api", goal: "Ship the export API with docs", state: "failed", started: NOW - 600, updated: NOW, ended: NOW - 250,
      // what the bridge reads from the dag record: the verify node's last attempt, and no read at all for `ux`
      criteria: [
        { id: "api", text: "The export API returns CSV", status: "met", node: "check", attempt: 2 },
        { id: "docs", text: "The docs page names the API", status: "unmet", node: "check", attempt: 2 },
        { id: "perf", text: "An export of 10k rows takes under 2 s", status: "unobserved", node: "check", attempt: 2 },
        { id: "ux", text: "The button says Export", status: "unchecked" },
      ],
      criteriaCount: { met: 1, total: 4 },
      nodes: [
        { id: "build", label: "build", deps: [], layer: 0, state: "done", role: "build", started: NOW - 600, ended: NOW - 500, attempts: [{ n: 1, outcome: "accepted", started: NOW - 600, ended: NOW - 500 }] },
        { id: "check", label: "check", deps: ["build"], layer: 1, state: "failed", role: "verify", started: NOW - 400, ended: NOW - 250,
          attempts: [at(1, "failed", ["met", "met", "met"]), at(2, "failed", ["met", "unmet", "unobserved"])] },
      ] },
  });
  await openItems(page);
  const card = page.getByTestId("items-group-plans").locator(`[data-run="${id}"]`);
  await expect(card.getByTestId("items-plan-count")).toHaveText("1/2 done");
  await expect(card.getByTestId("items-plan-criteria-count")).toHaveText("1/4 criteria met");
  await card.getByTestId("items-plan-more").click();
  const lines = card.getByTestId("items-plan-criteria").locator("li");
  await expect(lines).toHaveText([
    "✓ met The export API returns CSV",
    "✕ unmet The docs page names the API",
    "? unobserved An export of 10k rows takes under 2 s",
    "○ unchecked The button says Export",
  ]);
  await expect(card.getByTestId("criteria-note")).toHaveText("OMH’s criteria view can differ from the verify node’s report. Not CI, review or merge evidence.");
  await expect(lines.nth(1).getByTestId("criterion-status")).toHaveAttribute("title", "Read from verify node check, attempt 2");
  // a word beside every mark, and colour only on top: four statuses, four colours, and only `met` takes the ok colour
  const colours = await lines.getByTestId("criterion-status").evaluateAll((els) => els.map((el) => getComputedStyle(el).color));
  const ok = await page.evaluate(() => {
    const probe = document.body.appendChild(document.createElement("i"));
    probe.style.color = "var(--ok-text)";
    const c = getComputedStyle(probe).color;
    probe.remove();
    return c;
  });
  expect(new Set(colours).size).toBe(4);
  expect(colours.map((c) => c === ok)).toEqual([true, false, false, false]);
  await shot(page, "kv-plan-criteria-dark.png");
  // the Plans tab's header shows the same count; the verify node's drawer lists what its last attempt read
  await card.getByTestId("items-plan-open").click();
  await expect(page.getByTestId("run-graph-box")).toHaveAttribute("data-run", id);
  await expect(page.getByTestId("run-criteria-count")).toHaveText("· 1/4 criteria met");
  await page.getByTestId("run-graph-box").locator('[data-testid="run-node"][data-node="check"]').click();
  const drawer = page.getByTestId("run-drawer");
  await expect(drawer).toHaveAttribute("data-node", "check");
  await expect(drawer.getByTestId("run-criteria")).toContainText("Criteria as attempt 2 reported them");
  await expect(drawer.getByTestId("run-criteria").locator("li")).toHaveText([
    "✓ met The export API returns CSV",
    "✕ unmet The docs page names the API",
    "? unobserved An export of 10k rows takes under 2 s",
  ]);
  await shot(page, "kv-plan-criteria-drawer-dark.png");
});

test("This bot: a plan card started elsewhere says where; the person's own plans come first", async ({ page }) => {
  const plan = (id: string, goal: string, origin: Record<string, unknown>) => ({
    id, kind: "dag", owner: { type: "bot", id: "kami" }, title: id, goal, state: "running", started: NOW - 600, updated: NOW, origin,
    nodes: [{ id: "n1", label: "n1", deps: [], layer: 0, state: "running", attempts: [] }],
  });
  const MINE = "dag:20261130_101010_abcdef13/from-chat";
  const ROOM = "dag:20261130_101010_abcdef14/from-room";
  const CRON = "dag:20261130_101010_abcdef15/from-cron";
  // each runSet puts its run first in runs.list: the room's and the automation's runs are newer than the chat's
  await mock("mock.runSet", { bot: "kami", run: plan(MINE, "Asked in the main chat", { session: "m-1", kind: "main" }) });
  await mock("mock.runSet", { bot: "kami", run: plan(CRON, "Started by the morning brief", { session: "c-1", kind: "cron", title: "Morning brief" }) });
  await mock("mock.runSet", { bot: "kami", run: plan(ROOM, "Started in a bot room", { session: "r-1", kind: "room", source: "bot_room", title: "Release triage" }) });
  await openItems(page);
  const plans = page.getByTestId("items-group-plans");
  // the four seeded runs and these three, once the list has been read
  await expect(plans.getByTestId("items-plan")).toHaveCount(7);
  const order = await plans.getByTestId("items-plan").evaluateAll((els) => els.map((e) => e.getAttribute("data-run")));
  expect(order[0]).toBe(MINE);
  expect(order.indexOf(ROOM)).toBeLessThan(order.indexOf(CRON));
  // a muted badge on the room's and the automation's runs, none on the main chat's
  await expect(plans.locator(`[data-run="${MINE}"]`).getByTestId("items-plan-origin")).toHaveCount(0);
  const room = plans.locator(`[data-run="${ROOM}"]`).getByTestId("items-plan-origin");
  await expect(room).toHaveText("Room");
  await expect(room).toHaveAttribute("data-kind", "room");
  await expect(room).toHaveAttribute("title", "Started from Room");
  await expect(plans.locator(`[data-run="${CRON}"]`).getByTestId("items-plan-origin")).toHaveText("Automation");
  const css = await room.evaluate((el) => {
    const s = getComputedStyle(el);
    return { size: s.fontSize, radius: s.borderRadius };
  });
  expect(css).toEqual({ size: "10.5px", radius: "4px" });
  await shot(page, "kv-plan-origin-dark.png");
  // in Korean too
  await page.evaluate(() => localStorage.setItem("omher.lang", "ko"));
  await page.reload();
  await page.getByTestId("tasks-open").click();
  await page.getByTestId("tasks-scope-items").click();
  await expect(page.getByTestId("items-group-plans").locator(`[data-run="${ROOM}"]`).getByTestId("items-plan-origin")).toHaveText("룸");
  await expect(page.getByTestId("items-group-plans").locator(`[data-run="${CRON}"]`).getByTestId("items-plan-origin")).toHaveText("자동화");
});

test("Needs you: a blocked task waiting on the person is listed (strip, tab, ⌘J, Dock); a CI wait, a retry and Hermes' acceptance receipt are not", async ({ page }) => {
  await mock("mock.board", { board: { ...BOARD, tasks: TASKS.filter((x) => x.id !== "t_1a2b3c0d") }, items: ITEMS });
  await page.emulateMedia({ colorScheme: "dark" });
  await page.clock.install();
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  // nothing is read at boot; the first minute's poll reads the board
  expect(await calls("bots.kanban_board")).toEqual([]);
  await page.clock.runFor(61_000);
  const strip = page.getByTestId("needs-strip");
  await expect(strip).toBeVisible();
  await expect(page.getByTestId("needs-line")).toContainText("1 needs you");
  await expect(page.getByTestId("needs-line")).toContainText("Kami");
  await expect.poll(() => page.evaluate(() => (window as unknown as { __omherBadge?: number }).__omherBadge)).toBeGreaterThanOrEqual(1);
  await strip.click();
  const list = page.getByTestId("needs-list");
  const entry = list.getByTestId("needs-blocked");
  // only kami's question: not the CI wait typed transient (default), not the retry Hermes makes itself, not its
  // PR-acceptance receipt, not the bot of another computer
  await expect(entry).toHaveCount(1);
  await expect(entry).toHaveAttribute("data-task", "t_1a2b3c06");
  await expect(entry.getByTestId("needs-tag")).toHaveText("Blocked");
  // the question first, on one line; the title is in the tooltip
  await expect(entry.locator(".needs-q")).toHaveText("Which region should the bucket be in: Seoul or Tokyo?");
  await expect(entry.locator(".needs-q")).toHaveAttribute("title", "Pick the bucket region · Which region should the bucket be in: Seoul or Tokyo?");
  for (const id of ["t_1a2b3c07", "t_1a2b3c0e", "t_1a2b3c0f"]) await expect(list.locator(`[data-task="${id}"]`)).toHaveCount(0);
  const stripAge = (await entry.locator(".needs-age").innerText()).trim();
  expect(stripAge).toMatch(/^\d+m$/);
  await shot(page, "kv-needs-dark.png");

  // click: Tasks › Items on that bot with the item page open
  await entry.click();
  await expect(page.getByTestId("items")).toBeVisible();
  await expect(page.getByTestId("items-view-bot")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("items-page").getByTestId("items-page-title")).toHaveText("Pick the bucket region");
  await expect(page.getByTestId("items-unblock")).toBeVisible();

  // ⌘J reaches it from the chat
  await page.getByTestId("bot-friren").click();
  await expect(page.getByTestId("items")).toHaveCount(0);
  const mod = (await page.evaluate(() => /Mac/.test(navigator.platform))) ? "Meta" : "Control";
  await page.keyboard.press(`${mod}+KeyJ`);
  await expect(page.getByTestId("items-page").getByTestId("items-page-title")).toHaveText("Pick the bucket region");

  // the right panel's Needs you tab on kami lists it as its own kind
  await page.getByTestId("bot-kami").click();
  if (!/\bpanel-open\b/.test((await page.getByTestId("window").getAttribute("class")) ?? "")) await page.getByTestId("places").click();
  await dockPanel(page);
  await page.getByTestId("panel-tab-needs").click();
  const card = page.getByTestId("needs-panel-blocked");
  await expect(card).toHaveCount(1);
  await expect(card.getByTestId("needs-panel-tag")).toHaveText("Blocked");
  await expect(card.getByTestId("needs-panel-reason")).toHaveText("Which region should the bucket be in: Seoul or Tokyo?");
  // its age, as the strip says it ("15m"), never a clock time
  const tabAge = card.locator(".nd-time");
  await expect(tabAge).toHaveText(/^\d+m$/);
  expect(Math.abs(parseInt(await tabAge.innerText()) - parseInt(stripAge))).toBeLessThanOrEqual(1);
  await shot(page, "kv-needs-tab-dark.png");
  await page.emulateMedia({ colorScheme: "light" });
  await shot(page, "kv-needs-tab-light.png");
  await page.getByTestId("needs-strip").click();
  await shot(page, "kv-needs-light.png");
  await card.click();
  await expect(page.getByTestId("items-page").getByTestId("items-page-title")).toHaveText("Pick the bucket region");
  // the strip and the tab read through the one shared board read; no Kanban write was made
  const ops = ((await mock("mock.calls")).calls as Call[]).map((c) => c.op);
  expect(ops.filter((o) => /kanban\.(comment|unblock)/.test(o))).toEqual([]);
});

test("Needs you: a legacy block with no kind is listed as not typed, in the strip and the panel's tab", async ({ page }) => {
  await mock("mock.board", { board: { ...BOARD, tasks: TASKS.filter((x) => x.id === "t_1a2b3c0d") } });
  await page.clock.install();
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.waitForTimeout(500);
  expect(await calls("bots.kanban_board")).toEqual([]);
  await page.clock.runFor(61_000);
  await page.getByTestId("needs-strip").click();
  const entry = page.getByTestId("needs-list").getByTestId("needs-blocked");
  await expect(entry).toHaveAttribute("data-task", "t_1a2b3c0d");
  await expect(entry.locator(".needs-q")).toHaveText("Blocked · reason not typed");
  await expect(entry.locator(".needs-q")).toHaveAttribute("title", "Tidy the old labels · stuck");
  await page.getByTestId("needs-strip").click();
  // the panel's tab on friren says the same
  await page.getByTestId("bot-friren").click();
  if (!/\bpanel-open\b/.test((await page.getByTestId("window").getAttribute("class")) ?? "")) await page.getByTestId("places").click();
  await dockPanel(page);
  await page.getByTestId("panel-tab-needs").click();
  await expect(page.getByTestId("needs-panel-blocked").getByTestId("needs-panel-reason")).toHaveText("Blocked · reason not typed");
});

test("Needs you: nothing from a board that is not ok", async ({ page }) => {
  await mock("mock.board", { board: { ...BOARD, state: "needs_hermes", hermes_version_ok: false } });
  await page.clock.install();
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.clock.runFor(61_000);
  await expect.poll(async () => (await calls("bots.kanban_board")).length).toBeGreaterThanOrEqual(1);
  await expect(page.getByTestId("needs-blocked")).toHaveCount(0);
  await expect(page.getByTestId("needs-strip")).toHaveCount(0);
});
