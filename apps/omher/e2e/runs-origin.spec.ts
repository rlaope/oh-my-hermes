// Plans: where each plan came from and whether it is still moving. The bridge names a run's origin (the bot's main
// chat, one of its threads, an automation, another channel) from its parent session; the list opens on "This chat"
// and "All" shows every plan with an origin chip. A helper whose log went quiet reads grey "Last log 23m ago", never
// failed. The CLI agents' list is read again while one of its runs is live, and not while none is.
import { expect, test, type Page } from "@playwright/test";
import { dockPanel } from "./panel-dock";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const LIVE = "dag:20261102_235818_fcfb1bdd/codex-coexist-live";
const FAN = "dag:20261102_235818_fcfb1bdd/codex-coexist";
const DEDUP = "dag:20261028_093610_1b12a114/route-hint-dedup";
const DAP = "dag:20261026_134438_3ae70257/omh-dap";

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "o1") res(msg);
    };
    ws.send(JSON.stringify({ id: "o1", op, ...params }));
  });
  ws.close();
  return reply.result;
}

/** Rewrites what the page hears from the bridge: `fix(op, result)` may change a reply's result in place. */
async function rewrite(page: Page, fix: (op: string, result: any) => void) {
  await page.routeWebSocket(/127\.0\.0\.1/, (ws) => {
    const server = ws.connectToServer();
    const ops = new Map<string, string>();
    ws.onMessage((raw) => {
      const msg = JSON.parse(String(raw));
      ops.set(msg.id, msg.op);
      server.send(raw);
    });
    server.onMessage((raw) => {
      const msg = JSON.parse(String(raw));
      const op = ops.get(msg.id);
      if (msg.ok && op) fix(op, msg.result);
      ws.send(JSON.stringify(msg));
    });
  });
}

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

async function showList(page: Page) {
  const t = page.getByTestId("run-list-toggle");
  await expect(t).toBeVisible();
  if ((await t.getAttribute("aria-expanded")) === "false") await t.click();
  await expect(page.getByTestId("run-list")).toBeVisible();
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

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
  await expect(page.getByTestId("run-origin")).toHaveCount(0);
  await expect(page.getByTestId("cli-run-list")).toHaveCount(0);
  // All: every plan, each with its origin
  await scope.getByTestId("run-scope-all").click();
  await expect(scope.getByTestId("run-scope-all")).toHaveAttribute("aria-checked", "true");
  await expect(page.getByTestId("run-row")).toHaveCount(4);
  const chips = await page.getByTestId("run-origin").evaluateAll((els) => els.map((e) => `${e.getAttribute("data-kind")}:${e.textContent}`));
  expect(chips.sort()).toEqual(["cron:Automation", "main:Main chat", "other:Discord", "thread:Fix the login page"]);
  await expect(page.locator('[data-testid="run-origin"][data-kind="thread"]')).toHaveAttribute("title", "Started from Fix the login page");
  await expect(page.getByTestId("cli-run-list")).toBeVisible();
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
    const server = ws.connectToServer();
    const ops = new Map<string, string>();
    ws.onMessage((raw) => {
      const msg = JSON.parse(String(raw));
      ops.set(msg.id, msg.op);
      server.send(raw);
    });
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
