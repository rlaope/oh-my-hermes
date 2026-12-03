// UI steadiness: what the person clicks stays under the pointer, a list they scrolled keeps its place across a
// refresh, and a refresh with data already on screen never flashes "Loading…" or an empty list.
// Every case here failed on a5ee635a7 (the base of the omher work-status PR).
import { expect, test, type Page } from "@playwright/test";
import { mock } from "./term-find-helpers";
import { motionDone } from "./motion";

const DEMO_RUN = "dag:20261110_091904_d4a1c7e2/docs-dark-mode";

const LONG = Array.from({ length: 30 }, (_, i) => `Paragraph ${i + 1}: the retry layer keeps one budget per upstream and backs off with jitter.`).join("\n\n");

test.beforeEach(async () => {
  await mock("mock.reset");
});

const tl = (page: Page) => page.getByTestId("timeline");

async function openKami(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible();
}

/** A finished turn with `n` command steps and a short answer, the view at the bottom. */
async function finishedTurn(page: Page, n: number, answer = "All checks ran.") {
  await mock("mock.manual", { bot: "kami" });
  await openKami(page);
  await page.getByTestId("composer").fill("run every check");
  await page.getByTestId("composer").press("Enter");
  await expect(page.getByTestId("stop")).toBeVisible();
  const events: Record<string, unknown>[] = [];
  for (let i = 0; i < n; i++) {
    events.push({ event: "tool.start", bot: "kami", tool_id: `st${i}`, name: "terminal", detail: `node checks/check-${i}.mjs --all` });
    events.push({ event: "tool.end", bot: "kami", tool_id: `st${i}`, name: "terminal", ok: true });
  }
  events.push({ event: "message", bot: "kami", id: "st-answer", text: answer }, { event: "turn.end", bot: "kami", outcome: "done" });
  await mock("mock.emit", { events });
  await expect(page.getByTestId("stop")).toHaveCount(0);
  await expect(tl(page).getByText(answer.split("\n")[0].slice(0, 20))).toBeVisible();
}

test("opening a finished turn's \"Worked for …\" line at the bottom keeps the line under the pointer", async ({ page }) => {
  await finishedTurn(page, 12);
  await expect.poll(() => tl(page).evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight)).toBeLessThan(40);
  const toggle = tl(page).getByTestId("activity").last().getByTestId("activity-toggle");
  const before = (await toggle.boundingBox())!;
  await toggle.click();
  await expect(tl(page).getByTestId("activity").last()).toHaveClass(/open/);
  // the details are drawn and every observer has run
  await page.waitForTimeout(400);
  const after = (await toggle.boundingBox())!;
  expect(Math.abs(after.y - before.y), "the clicked line moved away from the pointer").toBeLessThanOrEqual(2);
  // a click again closes it, from the same place
  await toggle.click();
  await expect(tl(page).getByTestId("activity").last()).not.toHaveClass(/open/);
});

test("the open details' \"raw commands\" switch at the bottom keeps itself under the pointer", async ({ page }) => {
  await finishedTurn(page, 12);
  const act = tl(page).getByTestId("activity").last();
  await act.getByTestId("activity-toggle").click();
  await expect(act).toHaveClass(/open/);
  // back to the bottom, as a person reading the end of the details is
  await tl(page).evaluate((el) => (el.scrollTop = el.scrollHeight));
  await page.waitForTimeout(300);
  const raw = act.getByTestId("activity-raw-toggle");
  const before = (await raw.boundingBox())!;
  await raw.click();
  await expect(act.getByTestId("activity-step")).toHaveCount(12);
  await page.waitForTimeout(400);
  const after = (await raw.boundingBox())!;
  expect(Math.abs(after.y - before.y), "the clicked switch moved away from the pointer").toBeLessThanOrEqual(2);
});

test("Items: the bot's status changing keeps the open item and the list (no spinner, no reset)", async ({ page }) => {
  await page.addInitScript(() => localStorage.removeItem("omher.tasks"));
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("tasks-open").click();
  await page.getByTestId("tasks-scope-items").click();
  const row = page.getByTestId("items-row-t_f278fe85");
  await expect(row).toBeVisible();
  await row.click();
  await expect(page.getByTestId("items-page")).toBeVisible();
  const held = await row.elementHandle();
  // any spinner or emptied list during what follows
  await page.evaluate(() => {
    const seen: string[] = ((window as any).__blank = []);
    const list = document.querySelector("[data-testid=items-list]")!;
    new MutationObserver(() => {
      if (list.querySelector(".tk-empty")) seen.push(list.textContent ?? "");
    }).observe(list, { childList: true, subtree: true });
  });
  // the bot starts and stops work elsewhere (any status event of the shown bot)
  await mock("mock.emit", { events: [{ event: "bot.status", bot: "kami", status: "online", running: true }] });
  await mock("mock.emit", { events: [{ event: "bot.status", bot: "kami", status: "online", running: false }] });
  await page.waitForTimeout(600);
  expect(await page.evaluate(() => (window as any).__blank), "the list blanked to a spinner").toEqual([]);
  expect(await held!.evaluate((el) => el.isConnected), "the list was drawn again from nothing").toBe(true);
  await expect(page.getByTestId("items-page"), "the open item closed by itself").toBeVisible();
});

test("Settings bot page: Read again keeps the persona and memory on screen (no spinner flash)", async ({ page }) => {
  await openKami(page);
  await page.getByTestId("bot-kami").click({ button: "right" });
  await page.getByTestId("row-menu").getByRole("menuitem", { name: "Edit bot" }).click();
  await expect(page.getByTestId("bp-soul-text")).toBeVisible();
  const soul = await page.getByTestId("bp-soul-text").elementHandle();
  await page.evaluate(() => {
    const seen: number[] = ((window as any).__spin = []);
    const root = document.querySelector("[data-testid=bot-sections]")!;
    new MutationObserver(() => {
      const n = root.querySelectorAll("[data-testid=bp-persona] .bp-empty, [data-testid=bp-memory] .bp-empty").length;
      if (n) seen.push(n);
    }).observe(root, { childList: true, subtree: true });
  });
  await page.getByTestId("bp-refresh").click();
  await expect(page.getByTestId("bp-refresh")).toBeEnabled();
  await page.waitForTimeout(400);
  expect(await page.evaluate(() => (window as any).__spin), "persona/memory blanked to a spinner").toEqual([]);
  expect(await soul!.evaluate((el) => el.isConnected), "the persona was drawn again from nothing").toBe(true);
});

test("Where to reply: Reload keeps the routes list on screen while it reads (no spinner flash)", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bot-friren")).toBeVisible();
  await page.getByTestId("bot-friren").click({ button: "right" });
  await page.getByTestId("row-menu").getByRole("menuitem", { name: "Edit bot" }).click();
  await expect(page.getByTestId("wr-routes")).toBeVisible();
  const list = await page.getByTestId("wr-routes").elementHandle();
  // a write refused because the routes changed meanwhile: the error offers Reload
  await page.getByTestId("wr-assign").click();
  await page.getByTestId("wr-channel").selectOption("link");
  await page.getByTestId("wr-link").fill("https://discord.com/channels/1100000000000000001/1100000000000000077");
  await mock("mock.routesTouch");
  await page.getByTestId("wr-confirm").click();
  await expect(page.getByTestId("wr-changed")).toBeVisible();
  await page.evaluate(() => {
    const seen: number[] = ((window as any).__spin = []);
    const root = document.querySelector("[data-testid=bp-where]")!;
    new MutationObserver(() => {
      if (!root.querySelector("[data-testid=wr-routes]")) seen.push(1);
    }).observe(root, { childList: true, subtree: true });
  });
  await page.getByTestId("wr-reload").click();
  await expect(page.getByTestId("wr-changed")).toHaveCount(0);
  await page.waitForTimeout(400);
  expect(await page.evaluate(() => (window as any).__spin), "the routes list blanked to a spinner").toEqual([]);
  expect(await list!.evaluate((el) => el.isConnected), "the routes list was drawn again from nothing").toBe(true);
});

test("a run node's open chat keeps its rows when the node finishes (no Loading… flash)", async ({ page }) => {
  await mock("mock.demo");
  await page.setViewportSize({ width: 1440, height: 900 });
  await openKami(page);
  await page.getByTestId("places").click();
  await motionDone(page);
  await page.getByTestId("panel-tab-runs").click();
  const box = page.getByTestId("run-graph-box");
  await expect(box).toHaveAttribute("data-run", DEMO_RUN);
  const node = box.locator('[data-testid="run-node"][data-node="contrast"]');
  await expect(node).toHaveAttribute("data-state", "running");
  await node.click();
  const chat = page.getByTestId("run-session").getByTestId("agent-chat");
  await expect(chat.getByTestId("agent-chat-timeline")).toBeVisible();
  await page.evaluate(() => {
    const seen: number[] = ((window as any).__spin = []);
    const root = document.querySelector("[data-testid=run-session] [data-testid=agent-chat-body]")!;
    new MutationObserver(() => {
      if (!root.querySelector("[data-testid=agent-chat-timeline]")) seen.push(1);
    }).observe(root, { childList: true, subtree: true });
  });
  // the node ends while its chat is open: the drawer's running flag flips
  await mock("mock.runNode", { bot: "kami", run: DEMO_RUN, node: "contrast", state: "done" });
  await expect(node).toHaveAttribute("data-state", "done", { timeout: 8000 });
  await page.waitForTimeout(600);
  expect(await page.evaluate(() => (window as any).__spin), "the chat blanked to Loading…").toEqual([]);
  await expect(chat.getByTestId("agent-chat-timeline")).toBeVisible();
});

/** Holds the replies of the given ops until the test releases them, one by one, in any order. */
async function holdReplies(page: Page, ops: string[]) {
  const held: { op: string; key: string; ready: boolean; release: () => void }[] = [];
  await page.routeWebSocket(`ws://127.0.0.1:${process.env.OMHER_MOCK_PORT}/**`, (client) => {
    const server = client.connectToServer();
    const byId = new Map<string, (typeof held)[number]>();
    client.onMessage((m) => {
      const j = JSON.parse(String(m));
      if (ops.includes(j.op)) {
        const h = { op: j.op, key: j.node ?? j.bot, ready: false, release: () => undefined };
        byId.set(j.id, h);
        held.push(h);
      }
      server.send(m);
    });
    server.onMessage((m) => {
      const j = JSON.parse(String(m));
      const h = byId.get(j.id);
      if (!h) return client.send(m);
      byId.delete(j.id);
      h.release = () => client.send(m);
      h.ready = true;
    });
  });
  return async (op: string, key: string, index = 0) => {
    const find = () => held.filter((h) => h.op === op && h.key === key)[index];
    await expect.poll(() => find()?.ready).toBe(true);
    return find();
  };
}

test("Items: a late reply for the bot no longer picked never replaces the picked bot's list", async ({ page }) => {
  await page.addInitScript(() => localStorage.removeItem("omher.tasks"));
  const reply = await holdReplies(page, ["kanban.list"]);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("tasks-open").click();
  await page.getByTestId("tasks-scope-items").click();
  const chip = page.getByTestId("items-bot");
  const pick = async (name: string) => {
    await chip.click();
    await page.getByTestId(`items-bot-${name}`).click();
  };
  const kami1 = await reply("kanban.list", "kami");
  await pick("friren");
  const friren1 = await reply("kanban.list", "friren");
  // Kami's read lands while Friren is picked: dropped
  kami1.release();
  await page.waitForTimeout(300);
  await expect(chip).toHaveText("Friren");
  await expect(page.getByTestId("items-row-t_f278fe85"), "Kami's rows under Friren").toHaveCount(0);
  // back on Kami, its new read lands, then Friren's old (empty) one: Kami's board stays
  await pick("kami");
  const kami2 = await reply("kanban.list", "kami", 1);
  kami2.release();
  await expect(page.getByTestId("items-row-t_f278fe85")).toBeVisible();
  friren1.release();
  await page.waitForTimeout(300);
  await expect(chip).toHaveText("Kami");
  await expect(page.getByTestId("items-none"), "Friren's empty list under Kami").toHaveCount(0);
  await expect(page.getByTestId("items-row-t_f278fe85")).toBeVisible();
});
