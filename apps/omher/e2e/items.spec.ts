// Tasks › Items (BOUNDARY rule 74): a bot's Hermes Kanban tasks, grouped by status, each opening its item page (Done
// means, links, activity), a comment that sends one `kanban.comment`, and Unblock on a blocked task (one
// `kanban.unblock`). Hermes older than 0.21.4 shows "Needs Hermes 0.21.4" and asks nothing.
// Shots (the list, an item): OMHER_SHOTS=<dir>.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS || "";
const NASTY = '-p default; $(id) `x` | --profile=evil "q"';

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "x1") res(msg);
    };
    ws.send(JSON.stringify({ id: "x1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}
type Call = { op: string; params: Record<string, unknown> };
const kanbanCalls = async (): Promise<Call[]> => ((await mock("mock.calls")).calls as Call[]).filter((c) => c.op.startsWith("kanban."));

async function shot(page: Page, name: string) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  await page.screenshot({ path: join(SHOTS, name), animations: "disabled" });
}

// `shown`: the view the page settles on. An old Hermes swaps `items` for `items-old` as soon as the bridge refuses,
// so `items` may never be seen there; waiting on it made that test fail by timing.
async function openItems(page: Page, shown = "items") {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("tasks-open").click();
  await page.getByTestId("tasks-scope-items").click();
  await expect(page.getByTestId(shown)).toBeVisible();
}

test.beforeEach(async ({ page }) => {
  await mock("mock.reset");
  await page.addInitScript(() => localStorage.removeItem("omher.tasks"));
});

test("lists kami's items grouped by status, with the waiting lines and status marks", async ({ page }) => {
  await openItems(page);
  for (const g of ["running", "blocked", "review", "todo", "done"]) await expect(page.getByTestId(`items-group-${g}`)).toBeVisible();
  await expect(page.getByTestId("items-group-running").getByTestId("items-row-t_f278fe85")).toBeVisible();
  await expect(page.getByTestId("items-row-t_f278fe85").locator('[data-mark="spin"]')).toBeVisible();
  await expect(page.getByTestId("items-row-t_77513121").locator('[data-mark="check"]')).toBeVisible();
  const blocked = page.getByTestId("items-group-blocked");
  await expect(blocked.getByTestId("items-row-t_97b871c5").getByTestId("items-wait")).toHaveText("CI on #3292");
  await expect(blocked.getByTestId("items-row-t_b9942ebd").getByTestId("items-wait")).toHaveText("after the 18:00 quota reset");
  // kami reaches Claude through CLIProxyAPI, so its Hermes pool says nothing about the running item
  await expect(page.getByTestId("items-row-t_f278fe85").getByTestId("items-wait")).toHaveCount(0);
  expect((await kanbanCalls()).map((c) => c.op)).toEqual(["kanban.list"]);
  await shot(page, "items-list.png");
});

test("an item page: id, status, Done means, PR and task links, activity", async ({ page }) => {
  await openItems(page);
  await page.getByTestId("items-row-t_f8606bda").click();
  const item = page.getByTestId("items-page");
  await expect(item.getByTestId("items-page-title")).toHaveText("Ship the Kanban items view");
  await expect(item.getByTestId("items-page-id")).toHaveText("t_f8606bda");
  await expect(item.getByTestId("items-page-status")).toHaveText("To do");
  await expect(item.getByTestId("items-done-means")).toContainText("omher shows a bot's Kanban tasks as item cards and CI is green.");
  await expect(item.getByTestId("items-done-means")).not.toContainText("Done means:");
  await expect(item.getByTestId("items-pr")).toContainText("rlaope/oh-my-hermes#3292");
  await expect(item.getByTestId("items-pr")).toContainText("state unknown");
  await expect(item.getByTestId("items-pr").locator(".brand-ic-github")).toBeVisible();
  await expect(item.getByTestId("items-link-task")).toHaveCount(2);
  await expect(item.getByTestId("items-unblock")).toHaveCount(0);
  await expect(item.getByTestId("items-event")).toHaveCount(2);
  await shot(page, "items-page.png");
  // a linked task opens in place
  await item.getByTestId("items-link-task").filter({ hasText: "t_97b871c5" }).click();
  await expect(item.getByTestId("items-page-title")).toHaveText("Wait for CI on the items PR");
  await expect(item.getByTestId("items-page-wait")).toContainText("CI on #3292");
});

test("a comment sends one kanban.comment with the text as typed, and shows in the activity", async ({ page }) => {
  await openItems(page);
  await page.getByTestId("items-row-t_f278fe85").click();
  const item = page.getByTestId("items-page");
  await expect(item.getByTestId("items-comment")).toHaveCount(1);
  await item.getByTestId("items-comment-box").fill(NASTY);
  await item.getByTestId("items-comment-send").dblclick();
  await expect(item.getByTestId("items-comment")).toHaveCount(2);
  await expect(item.getByTestId("items-comment").last()).toContainText(NASTY);
  await expect(item.getByTestId("items-comment-box")).toHaveValue("");
  const sent = (await kanbanCalls()).filter((c) => c.op === "kanban.comment");
  expect(sent).toHaveLength(1);
  expect(sent[0].params).toEqual({ bot: "kami", task: "t_f278fe85", text: NASTY });
});

test("Unblock on a blocked item sends one kanban.unblock and the item moves out of Needs you", async ({ page }) => {
  await openItems(page);
  await page.getByTestId("items-row-t_97b871c5").click();
  const item = page.getByTestId("items-page");
  await expect(item.getByTestId("items-page-status")).toHaveText("Needs you");
  await item.getByTestId("items-unblock").click();
  await expect(item.getByTestId("items-page-status")).toHaveText("Ready");
  await expect(item.getByTestId("items-unblock")).toHaveCount(0);
  await expect(page.getByTestId("items-group-todo").getByTestId("items-row-t_97b871c5")).toBeVisible();
  const sent = (await kanbanCalls()).filter((c) => c.op === "kanban.unblock");
  expect(sent.map((c) => c.params)).toEqual([{ bot: "kami", task: "t_97b871c5" }]);
});

test("Hermes older than 0.21.4: the view says so and lists nothing", async ({ page }) => {
  await mock("mock.kanban", { hermes: "0.21.3" });
  await openItems(page, "items-old");
  await expect(page.getByTestId("items-old")).toContainText("Hermes 0.21.4");
  await expect(page.getByTestId("items-list")).toHaveCount(0);
  // the one list the page asked was refused by the bridge before Hermes ran; nothing else is asked
  await expect.poll(async () => (await kanbanCalls()).map((c) => c.op)).toEqual(["kanban.list"]);
});

test("a running item says it waits on a spent subscription, from the bot's accounts.pool read (rule 73)", async ({ page }) => {
  const back = Math.floor(Date.now() / 1000) + 2 * 3600;
  const row = (n: number, entry_id: string, retry_at: number) =>
    ({ n, label: `claude-max-${n}`, auth_type: "oauth", entry_id, priority: n - 1, source: "hermes_pkce", status: "exhausted", reason: "usage_limit (429)", retry_at_text: "2h", retry_at, current: n === 1 });
  await mock("mock.pool", { bot: "kami", read: { provider: "anthropic", via_cpa: false, version: "0.23.5", providers: [{ id: "anthropic", credentials: [row(1, "a1b2c3", back), row(2, "d4e5f6", back + 3600)] }], free: [] } });
  await openItems(page);
  const at = await page.evaluate((ts) => { const d = new Date(ts * 1000); return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`; }, back);
  const wait = page.getByTestId("items-row-t_f278fe85").getByTestId("items-wait");
  await expect(wait).toContainText("waiting on usage limit · back at");
  await expect(wait).toContainText(at);
  // Hermes' own block reason still wins on a blocked item
  await expect(page.getByTestId("items-row-t_97b871c5").getByTestId("items-wait")).toHaveText("CI on #3292");
  const calls = ((await mock("mock.calls")).calls as Call[]).filter((c) => c.op === "accounts.pool");
  expect(calls.map((c) => c.params)).toEqual([{ bot: "kami" }]);
  await page.getByTestId("items-row-t_f278fe85").click();
  // the pool's line already says "waiting on": no "Waiting on:" before it
  // past midnight `clock` names the day before the time ("Tue 00:12")
  await expect(page.getByTestId("items-page-wait")).toHaveText(new RegExp(`^waiting on usage limit · back at (\\S+ )?${at}$`));
  await shot(page, "items-pool-wait.png");
});
