// Plans: where each plan came from and whether it is still moving. The bridge names a run's origin (the bot's main
// chat, one of its threads, an automation, another channel) from its parent session; the list opens on "This chat"
// and "All" shows every plan with an origin chip. A helper whose log went quiet reads grey "Last log 23m ago", never
// failed. The CLI agents' list is read again while one of its runs is live, and not while none is.
import { expect, test, type Page } from "@playwright/test";
import { mockReply, mockPort, mockResetHook, trackRequests, rewriteReply as rewrite } from "./bridge-client";
import { dockPanel, showRunList as showList } from "./panel-dock";

const mock = mockReply(mockPort(), "o1", "result");
const LIVE = "dag:20261102_235818_fcfb1bdd/codex-coexist-live";
const FAN = "dag:20261102_235818_fcfb1bdd/codex-coexist";
const DEDUP = "dag:20261028_093610_1b12a114/route-hint-dedup";
const DAP = "dag:20261026_134438_3ae70257/omh-dap";

const ORIGINS: Record<string, unknown> = {
  [LIVE]: { session: "main-1", kind: "main" },
  [FAN]: { session: "th-1", kind: "thread", title: "Fix the login page" },
  [DEDUP]: { session: "cr-1", kind: "cron", title: "Morning brief" },
  [DAP]: { session: "dc-1", kind: "other", source: "discord", title: "#general" },
};

/** The bridge as one that names origins, and with the live run's running helper quiet for 23 minutes. */
const withOrigins = (op: string, result: any) => {
  if (op === "runs.list") for (const r of result.runs) if (ORIGINS[r.id]) r.origin = ORIGINS[r.id];
  if (op === "runs.get" && result.run?.id === LIVE) {
    result.run.origin = ORIGINS[LIVE];
    for (const n of result.run.nodes) if (n.state === "running") n.quiet = Date.now() / 1000 - 23 * 60;
  }
};

async function openRuns(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("places").click();
  await expect(page.getByTestId("window")).toHaveClass(/\bpanel-open\b/);
  await dockPanel(page);
  await page.getByTestId("panel-tab-runs").click();
}

test.beforeEach(mockResetHook(mock));

test("This chat shows the main chat's plans; All shows every plan with where it started", async ({ page }) => {
  await rewrite(page, withOrigins);
  await openRuns(page);
  await showList(page);
  const scope = page.getByTestId("run-scope");
  await expect(scope.getByTestId("run-scope-here")).toHaveAttribute("aria-checked", "true");
  await expect(scope.getByTestId("run-scope-here")).toContainText("This chat");
  // This chat: only the run started from the main chat, no chip (every row would say the same), no CLI list
  await expect(page.getByTestId("run-row")).toHaveCount(1);
  await expect(page.getByTestId("run-row").first()).toHaveAttribute("title", /Codex coexistence \(live\)/);
  for (const id of ["run-origin", "cli-run-list"]) await expect(page.getByTestId(id)).toHaveCount(0);
  // All: every plan, each with its origin
  await scope.getByTestId("run-scope-all").click();
  await expect(scope.getByTestId("run-scope-all")).toHaveAttribute("aria-checked", "true");
  await expect(page.getByTestId("run-row")).toHaveCount(4);
  const chips = await page.getByTestId("run-origin").evaluateAll((els) => els.map((e) => `${e.getAttribute("data-kind")}:${e.textContent}`));
  expect(chips.sort()).toEqual(["cron:Automation", "main:Main chat", "other:Discord", "thread:Fix the login page"]);
  await expect(page.locator('[data-testid="run-origin"][data-kind="thread"]')).toHaveAttribute("title", "Started from Fix the login page");
  await expect(page.getByTestId("cli-run-list")).toBeVisible();
});

test("a plan named in this chat opens this chat's, asks when only another has the name, and says when none does", async ({ page }) => {
  await rewrite(page, withOrigins);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await mock("mock.emit", {
    events: [
      { event: "turn.start", bot: "kami" },
      {
        event: "tool.start", bot: "kami", tool_id: "d1", name: "delegate_task", detail: "Three parts",
        dag: ["codex-coexist-live", "codex-coexist", "not-listed"].map((run) => ({ run, node: "t1" })),
      },
    ],
  });
  await page.getByTestId("activity").last().getByTestId("activity-toggle").click();
  const links = page.getByTestId("activity-dag-open");
  const box = page.getByTestId("run-graph-box");
  await links.nth(0).click();
  await expect(box).toHaveAttribute("data-run", LIVE);
  // only a thread has a plan of this name: offered with its chat and start, not opened
  await links.nth(1).click();
  await expect(page.getByTestId("run-which")).toHaveText("No single plan named codex-coexist in this chat. Choose the one you mean.");
  await expect(box).toHaveCount(0);
  const match = page.getByTestId("run-match");
  await expect(match).toHaveCount(1);
  await expect(match.getByTestId("run-origin")).toHaveText("Fix the login page");
  await expect(match.getByTestId("run-row-started")).toHaveText(/\d{2}:\d{2}:\d{2}$/);
  if (process.env.OMHER_SHOTS) await page.screenshot({ path: `${process.env.OMHER_SHOTS}/run-which.png` });
  await links.nth(2).click();
  await expect(page.getByTestId("run-missing")).toBeVisible();
  await expect(box).toHaveCount(0);
  await links.nth(1).click();
  await match.click();
  await expect(box).toHaveAttribute("data-run", FAN);
});

test("a bridge that names no origin shows every plan, with no switch", async ({ page }) => {
  await openRuns(page);
  await showList(page);
  await expect(page.getByTestId("run-scope")).toHaveCount(0);
  await expect(page.getByTestId("run-row")).toHaveCount(4);
  await expect(page.getByTestId("run-origin")).toHaveCount(0);
});

test("a helper quiet for 23 minutes reads grey 'Last log 23m ago', not failed", async ({ page }) => {
  await rewrite(page, withOrigins);
  await openRuns(page);
  const box = page.getByTestId("run-graph-box");
  await expect(box).toHaveAttribute("data-run", LIVE);
  const node = box.locator('[data-testid="run-node"][data-node="t3-doctor"]');
  await expect(node.getByTestId("node-status")).toHaveText(/Last log 23m ago/);
  await expect(node).not.toHaveClass(/\bs-failed\b/);
  await expect(node).toHaveClass(/\bs-waiting\b/);
  // in Korean too
  await page.evaluate(() => localStorage.setItem("omher.lang", "ko"));
  await page.reload();
  await expect(page.getByTestId("panel-tab-runs")).toBeVisible();
  await page.getByTestId("panel-tab-runs").click();
  await expect(page.locator('[data-testid="run-node"][data-node="t3-doctor"]').getByTestId("node-status")).toHaveText(/마지막 로그 23분 전/);
});

test("an open graph follows a helper going quiet and writing again", async ({ page }) => {
  // the bridge as it is: the run's time and counts stay put, only its summary's `quiet` and the node's mark move
  let quietAt: number | null = null;
  await rewrite(page, (op, result) => {
    if (op === "runs.list" && quietAt !== null) for (const r of result.runs) if (r.id === LIVE) r.quiet = { "t3-doctor": quietAt };
    if (op === "runs.get" && result.run?.id === LIVE && quietAt !== null) {
      for (const n of result.run.nodes) if (n.id === "t3-doctor") n.quiet = quietAt;
    }
  });
  await openRuns(page);
  const box = page.getByTestId("run-graph-box");
  await expect(box).toHaveAttribute("data-run", LIVE);
  const status = box.locator('[data-testid="run-node"][data-node="t3-doctor"]').getByTestId("node-status");
  await expect(status).not.toHaveText(/Last log/);
  quietAt = Date.now() / 1000 - 23 * 60;
  await expect(status).toHaveText(/Last log 23m ago/, { timeout: 12_000 });
  quietAt = null;
  await expect(status).not.toHaveText(/Last log/, { timeout: 12_000 });
});

const cliReads = async () => ((await mock("mock.calls")).calls as { op: string }[]).filter((c) => c.op === "runs.cli").length;

test("the CLI agents' list is read again while one of its runs is live", async ({ page }) => {
  await openRuns(page);
  await expect(page.getByTestId("cli-run-list").or(page.getByTestId("run-list-toggle"))).toBeVisible();
  await expect.poll(cliReads).toBeGreaterThan(0);
  const first = await cliReads();
  await page.waitForTimeout(7_000);
  expect(await cliReads()).toBeGreaterThanOrEqual(first + 2);
});

test("a CLI list answer slower than the poll still lands, and a finished run ends the poll", async ({ page }) => {
  // runs.cli answers 4 s late (a cold read of every transcript); from the second read on, the live run has finished
  let reads = 0;
  await page.routeWebSocket(/127\.0\.0\.1/, (ws) => {
    const { server, ops } = trackRequests(ws);
    server.onMessage((raw) => {
      const msg = JSON.parse(String(raw));
      if (ops.get(msg.id) !== "runs.cli" || !msg.ok) return ws.send(JSON.stringify(msg));
      reads += 1;
      if (reads > 1) for (const r of msg.result.runs) if (r.state === "running") r.state = "done";
      setTimeout(() => ws.send(JSON.stringify(msg)), 4_000);
    });
  });
  await openRuns(page);
  await showList(page);
  const live = page.locator('[data-testid="cli-run-row"][title*="Fix the flaky login test"]');
  await expect(live).toHaveAttribute("data-state", "running", { timeout: 10_000 });
  await expect(live).toHaveAttribute("data-state", "done", { timeout: 15_000 });
  // nothing live any more: no further reads
  const after = reads;
  await page.waitForTimeout(8_000);
  expect(reads).toBe(after);
});

test("with no live CLI run the list is read on open only", async ({ page }) => {
  await rewrite(page, (op, result) => {
    if (op === "runs.cli") for (const r of result.runs) if (r.state === "running") r.state = "done";
  });
  await openRuns(page);
  await expect.poll(cliReads).toBeGreaterThan(0);
  const first = await cliReads();
  await page.waitForTimeout(7_000);
  expect(await cliReads()).toBe(first);
});

test("a node whose helper ended says so, with no running clock, and can be asked for again", async ({ page }) => {
  // the bridge's `returned`: the record still holds the node open, but its helper failed and nobody settled it
  await rewrite(page, (op, result) => {
    withOrigins(op, result);
    if (op === "runs.list") for (const r of result.runs) if (r.id === LIVE) Object.assign(r, { returned: { "t3-doctor": "failed" }, stale: true });
    if (op === "runs.get" && result.run?.id === LIVE)
      for (const n of result.run.nodes) if (n.id === "t3-doctor") Object.assign(n, { quiet: undefined, returned: { outcome: "failed", at: Date.now() / 1000 - 7200 } });
  });
  await openRuns(page);
  const node = page.locator('[data-testid="run-node"][data-node="t3-doctor"]');
  await expect(node.getByTestId("node-status")).toHaveText("Stopped early");
  await expect(page.getByTestId("run-state")).toContainText("no update for");
  await node.click();
  await expect(page.getByTestId("run-state-word")).toHaveText("stopped early");
  await expect(page.getByTestId("run-ask")).toBeVisible();
});
