// Plugins while `plugins.list` is slow or fails: the first read says what it waits for and for how long; a bot's
// last list shows at once on a revisit while one read refreshes it; a failure reads as a failure (never "no plugins")
// with Retry, and the page reads again by itself, once, when the bot comes online or the bridge comes back; one
// bridge-side install (plugin.added + plugins.update) is one read, and writes made while a read runs queue one more;
// an action's error stays with its bot; no bot yet and the bridge away each say so.
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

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

const lists = async (bot: string): Promise<number> =>
  ((await mock("mock.calls")).calls as { op: string; params: { bot?: string } }[]).filter((c) => c.op === "plugins.list" && c.params.bot === bot)
    .length;

async function open(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("a slow first read says what it waits for and how long, then shows the list", async ({ page }) => {
  await mock("mock.pluginsList", { ms: 7000 });
  await open(page);
  await page.getByTestId("nav-plugins").click();
  const wait = page.getByTestId("plug-loading");
  // the ordinary wait stays plain: no reason in the first moments
  await expect(wait.getByRole("status")).toHaveText("Loading…");
  await expect(page.getByTestId("plug-waited")).toHaveCount(0);
  // then why (Kami is online: Hermes is the one working) and the seconds so far, counting
  await expect(wait.getByRole("status")).toHaveText("Waiting for Hermes to list Kami's plugins.", { timeout: 4000 });
  await expect(page.getByTestId("plug-waited")).toHaveText(/^[23] s so far$/);
  await expect(page.getByTestId("plug-waited")).toHaveText("3 s so far", { timeout: 3000 });
  // the bot's own status changes the reason
  await mock("mock.botStatus", { bot: "kami", status: "offline" });
  await expect(wait.getByRole("status")).toHaveText(
    "Kami's gateway is not connected yet. omher is connecting to it, which can mean starting it.",
  );
  await mock("mock.botStatus", { bot: "kami", status: "starting" });
  await expect(wait.getByRole("status")).toHaveText("Kami's gateway is starting. Hermes lists its plugins once it is up.");
  // online again before the answer: the read running is the one that answers, no second one starts
  await mock("mock.botStatus", { bot: "kami", status: "online" });
  await expect(wait.getByRole("status")).toHaveText("Waiting for Hermes to list Kami's plugins.");
  await expect(page.getByTestId("plug-tab-installed")).toHaveText("Installed");
  await expect(page.getByTestId("plug-grid-installed")).toBeVisible({ timeout: 8000 });
  await expect(page.getByTestId("plug-tab-installed")).toHaveText("Installed4");
  await expect(page.getByTestId("plug-loading")).toHaveCount(0);
  await expect(page.getByTestId("plug-empty")).toHaveCount(0);
  expect(await lists("kami")).toBe(1);
});

test("a revisit shows the bot's last list at once and refreshes it behind; so does switching back to a bot", async ({ page }) => {
  await open(page);
  await page.getByTestId("nav-plugins").click();
  await expect(page.getByTestId("plug-tab-installed")).toHaveText("Installed4");
  await expect(page.getByTestId("plug-refreshing")).toHaveCount(0);
  await mock("mock.pluginsList", { ms: 2500 });
  await page.getByTestId("nav-automations").click();
  await expect(page.getByTestId("automations")).toBeVisible();
  await page.getByTestId("nav-plugins").click();
  // at once: the known cards, the counts and a quiet word, no Loading
  await expect(page.getByTestId("plug-grid-installed").locator("[data-testid^=plug-card-]")).toHaveCount(4, { timeout: 1500 });
  await expect(page.getByTestId("plug-tab-installed")).toHaveText("Installed4");
  await expect(page.getByTestId("plug-refreshing")).toHaveText("Refreshing…");
  await expect(page.getByTestId("plug-loading")).toHaveCount(0);
  await expect(page.getByTestId("plug-refreshing")).toHaveCount(0, { timeout: 5000 });
  expect(await lists("kami")).toBe(2);

  // another bot and straight back, before that bot answers: Kami's list is there at once, and the other bot's late
  // answer does not replace it
  await page.getByTestId("plug-scope").click();
  await page.getByTestId("plug-scope-friren").click();
  await expect(page.getByTestId("plug-scope")).toHaveText("Friren's plugins");
  await expect(page.getByTestId("plug-loading")).toBeVisible();
  await page.getByTestId("plug-scope").click();
  await page.getByTestId("plug-scope-kami").click();
  await expect(page.getByTestId("plug-tab-installed")).toHaveText("Installed4", { timeout: 1500 });
  await expect.poll(() => lists("friren")).toBe(1);
  await page.waitForTimeout(3000); // past Friren's answer (2.5 s) and Kami's refresh
  await expect(page.getByTestId("plug-scope")).toHaveText("Kami's plugins");
  await expect(page.getByTestId("plug-tab-installed")).toHaveText("Installed4");
  await expect(page.getByTestId("plug-card-homeassistant")).toBeVisible();
  await expect(page.getByTestId("plug-refreshing")).toHaveCount(0);
  // Friren's answer was kept for Friren: back there, it shows at once
  await page.getByTestId("plug-scope").click();
  await page.getByTestId("plug-scope-friren").click();
  await expect(page.getByTestId("plug-tab-installed")).toHaveText("Installed0", { timeout: 1500 });
});

test("a failed read is a failure with Retry, not an empty list, and Retry reads again", async ({ page }) => {
  await mock("mock.pluginsList", { code: "bot_offline", line: "kami is offline: gateway not running" });
  await open(page);
  await page.getByTestId("nav-plugins").click();
  const fail = page.getByTestId("plug-list-error");
  await expect(fail.getByRole("alert")).toHaveText("Kami is offline. Start its gateway, then try again.");
  await expect(page.getByTestId("plug-empty")).toHaveCount(0);
  await expect(page.getByTestId("plug-loading")).toHaveCount(0);
  await expect(page.getByTestId("plug-tab-installed")).toHaveText("Installed");
  // a retry that fails again leaves focus on Retry
  const retry = page.getByTestId("plug-retry");
  await retry.click();
  await expect.poll(() => lists("kami")).toBe(2);
  await expect(retry).toHaveText("Retry");
  await expect(retry).toBeFocused();
  // while a retry runs the button stays, says so and keeps focus; when it works, focus moves to the selected tab
  await mock("mock.pluginsList", { ms: 1500 });
  await retry.press("Enter");
  await expect(retry).toHaveText("Retrying…");
  await expect(retry).toHaveAttribute("aria-disabled", "true");
  await expect(retry).toBeFocused();
  await retry.press("Enter"); // pressed again while it runs: nothing more
  await expect(page.getByTestId("plug-tab-installed")).toHaveText("Installed4", { timeout: 5000 });
  await expect(page.getByTestId("plug-list-error")).toHaveCount(0);
  await expect(page.getByTestId("plug-tab-installed")).toBeFocused();
  expect(await lists("kami")).toBe(3);
});

test("an action's error stays with its bot: switching bots clears it", async ({ page }) => {
  await open(page);
  await page.getByTestId("nav-plugins").click();
  await expect(page.getByTestId("plug-tab-installed")).toHaveText("Installed4");
  await mock("mock.offline", { bot: "kami" });
  await page.getByTestId("plug-toggle-homeassistant").click();
  await expect(page.getByTestId("page-error")).toHaveText("Kami is offline. Start its gateway, then try again.");
  await page.getByTestId("plug-scope").click();
  await page.getByTestId("plug-scope-friren").click();
  await expect(page.getByTestId("plug-scope")).toHaveText("Friren's plugins");
  await expect(page.getByTestId("plug-tab-installed")).toHaveText("Installed0");
  await expect(page.getByTestId("page-error")).toHaveCount(0);
  await expect(page.getByTestId("plug-list-error")).toHaveCount(0);
});

test("writes made on the page while a read runs queue one more read, not one each", async ({ page }) => {
  await open(page);
  await page.getByTestId("nav-plugins").click();
  await expect(page.getByTestId("plug-tab-installed")).toHaveText("Installed4");
  await mock("mock.pluginsList", { ms: 2500 });
  await mock("mock.emit", { events: [{ event: "plugins.update", bot: "kami" }] });
  await expect.poll(() => lists("kami")).toBe(2); // the event's read is running
  await page.getByTestId("plug-toggle-homeassistant").click();
  await page.getByTestId("plug-menu-homeassistant").click();
  await page.getByTestId("plug-update").click();
  await expect(page.getByTestId("page-note")).toBeVisible();
  // the read running answers, then one more for both writes
  await expect.poll(() => lists("kami"), { timeout: 8000 }).toBe(3);
  await expect(page.getByTestId("plug-refreshing")).toHaveCount(0, { timeout: 5000 });
  await page.waitForTimeout(500);
  expect(await lists("kami")).toBe(3);
  await expect(page.getByTestId("plug-toggle-homeassistant")).toHaveAttribute("aria-checked", "false");
});

test("no bot yet says so, then the list loads once bots arrive", async ({ page }) => {
  let none = true;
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
      if (none && ops.get(msg.id) === "bots.list" && msg.ok) {
        msg.result.bots = [];
        ws.send(JSON.stringify(msg));
        return;
      }
      ws.send(raw);
    });
  });
  await page.goto("/");
  await page.getByTestId("nav-plugins").click();
  await expect(page.getByTestId("plug-loading").getByRole("status")).toHaveText(
    "Hermes has no bot yet. Connect one from the + menu at the top left.",
  );
  const all = async () => ((await mock("mock.calls")).calls as { op: string }[]).filter((c) => c.op === "plugins.list").length;
  expect(await all()).toBe(0);
  none = false;
  await mock("mock.emit", { events: [{ event: "bots.update", bot: "" }] });
  await expect(page.getByTestId("plug-tab-installed")).toHaveText(/^Installed\d+$/);
  await expect(page.getByTestId("plug-loading")).toHaveCount(0);
  expect(await all()).toBe(1);
});

test("a failure keeps the known list; one install's two events are one read; the bot coming online retries once", async ({ page }) => {
  await open(page);
  await page.getByTestId("nav-plugins").click();
  await expect(page.getByTestId("plug-tab-installed")).toHaveText("Installed4");
  expect(await lists("kami")).toBe(1);
  await mock("mock.pluginsList", { code: "bot_offline", line: "kami is offline: gateway not running" });
  // what a bridge-side install sends: plugin.added, then plugins.update
  await mock("mock.emit", {
    events: [
      { event: "plugin.added", bot: "kami", name: "babysit", title: "", tools: 3, hooks: 1, ts: Date.now() / 1000 },
      { event: "plugins.update", bot: "kami" },
    ],
  });
  await expect(page.getByTestId("plug-list-error").getByRole("alert")).toHaveText("Kami is offline. Start its gateway, then try again.");
  await expect(page.getByTestId("plug-grid-installed").locator("[data-testid^=plug-card-]")).toHaveCount(4);
  expect(await lists("kami")).toBe(2);
  // the gateway comes back: the page reads again by itself, once
  await mock("mock.pluginsList", {});
  await mock("mock.botStatus", { bot: "kami", status: "offline" });
  await page.waitForTimeout(300); // two status frames at once could land in one render
  expect(await lists("kami")).toBe(2); // going offline reads nothing
  await mock("mock.botStatus", { bot: "kami", status: "online" });
  await expect(page.getByTestId("plug-list-error")).toHaveCount(0);
  await expect.poll(() => lists("kami")).toBe(3);
  await page.waitForTimeout(600);
  expect(await lists("kami")).toBe(3);
});

test("the bridge away says so, with or without a known list, and each return reads once, never in a loop", async ({ page }) => {
  let drop: (() => void) | null = null;
  let refuse = false;
  await page.routeWebSocket(/127\.0\.0\.1/, (ws) => {
    if (refuse) {
      ws.close({ code: 1011, reason: "bridge still away" });
      return;
    }
    const server = ws.connectToServer();
    ws.onMessage((raw) => server.send(raw));
    drop = () => ws.close({ code: 1011, reason: "bridge went away" });
  });
  await mock("mock.pluginsList", { ms: 8000 });
  await open(page);
  await page.getByTestId("nav-plugins").click();
  await expect(page.getByTestId("plug-loading")).toBeVisible();
  await mock("mock.pluginsList", {});
  const first = await lists("kami");
  // no list yet: the loading line says the bridge is away, not an error and not "Loading…"
  refuse = true;
  drop!();
  await expect(page.getByTestId("plug-loading").getByRole("status")).toHaveText("Connecting to Hermes…");
  await expect(page.getByTestId("plug-list-error")).toHaveCount(0);
  refuse = false;
  await expect(page.getByTestId("plug-tab-installed")).toHaveText("Installed4", { timeout: 10_000 });
  expect(await lists("kami")).toBe(first + 1);

  // a known list: it stays, and the quiet word says the bridge is away
  refuse = true;
  drop!();
  await expect(page.getByTestId("plug-refreshing")).toHaveText("Connecting to Hermes…");
  await expect(page.getByTestId("plug-tab-installed")).toHaveText("Installed4");
  refuse = false;
  await expect.poll(() => lists("kami"), { timeout: 10_000 }).toBe(first + 2);
  await expect(page.getByTestId("plug-refreshing")).toHaveCount(0);

  // flapping, with every read failing: one read per return, and none by itself in between
  await mock("mock.pluginsList", { code: "bot_offline", line: "kami is offline: gateway not running" });
  for (let i = 1; i <= 3; i++) {
    await expect(page.getByTestId("plug-refreshing")).toHaveCount(0, { timeout: 10_000 });
    drop!();
    await expect.poll(() => lists("kami"), { timeout: 10_000 }).toBe(first + 2 + i);
  }
  await expect(page.getByTestId("plug-list-error").getByRole("alert")).toHaveText("Kami is offline. Start its gateway, then try again.");
  await page.waitForTimeout(1500);
  expect(await lists("kami")).toBe(first + 5);
  await expect(page.getByTestId("plug-tab-installed")).toHaveText("Installed4");
});
