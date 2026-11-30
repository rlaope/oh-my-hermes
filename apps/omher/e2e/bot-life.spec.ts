// A bot after New bot (plan B3), against the mock bridge: the bot page's Change role sends the bot exactly one message
// (omher writes nothing); a messenger the bot has no row for gets Connect, which opens the stand-in terminal once with the
// bot's id; Delete bot lists what goes, stays off until the exact name is typed, sends one `bots.delete` and the bot
// leaves the sidebar; it is never offered for `default`; a New bot whose first message did not go out shows that step
// as pending on the bot's page, and Retry sends it once.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS_DIR || "test-results/bot-life-shots";

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "c1") res(msg);
    };
    ws.send(JSON.stringify({ id: "c1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}

type Call = { op: string; params: Record<string, unknown> };
const calls = async (op: string): Promise<Call[]> => ((await mock("mock.calls")).calls as Call[]).filter((c) => c.op === op);
const sends = async () => (await calls("chat.send")).map((c) => [c.params.bot, c.params.text]);

async function botPage(page: Page, bot: string) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await page.getByTestId(`bot-${bot}`).click({ button: "right" });
  await page.getByTestId("row-menu").getByRole("menuitem", { name: "Edit bot" }).click();
  await expect(page.getByTestId("bot-sections")).toBeVisible();
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("Change role sends the bot one message and writes nothing", async ({ page }) => {
  await botPage(page, "friren");
  await expect(page.getByTestId("bp-role")).toHaveText("research and reading");
  await page.getByTestId("bp-role-change").click();
  const field = page.getByTestId("bp-trait-text");
  await expect(field).toHaveValue("research and reading");
  await field.fill('Reads papers\nand "summarises" them');
  await page.getByTestId("bp-trait-send").click();
  // the message goes to the bot's main chat, which opens (as Run now does): the bot writes it down there
  await expect(page.getByTestId("bot-friren")).toHaveAttribute("aria-current", "true");
  await expect.poll(sends).toEqual([
    [
      "friren",
      "Your role is now: \"Reads papers and 'summarises' them\". Update your SOUL.md with your own tools, and set your Hermes " +
        "profile description to the same line with Hermes' own `hermes profile describe friren --text` command.",
    ],
  ]);
  // nothing else changed the profile: no rename, picture, create or delete
  for (const op of ["bots.rename", "bots.set_avatar", "bots.create", "bots.delete"]) expect(await calls(op), op).toEqual([]);
});

test("speech style: a chip sends one message", async ({ page }) => {
  await botPage(page, "friren");
  await page.getByTestId("bp-style-change").click();
  await expect(page.getByTestId("bp-trait-send")).toBeDisabled();
  await page.getByTestId("bp-style-casual").click();
  await page.getByTestId("bp-trait-send").click();
  await expect.poll(sends).toEqual([
    ["friren", "Speak in this style from now on: friendly and casual (informal speech when you write Korean). Update your SOUL.md with your own tools."],
  ]);
});

test("Connect opens the terminal once with the bot's id; a connected messenger has no Connect", async ({ page }) => {
  await page.addInitScript(() => {
    (window as any).__gw = [];
    (window as any).__omherGatewaySetupHost = { open: async (bot: string) => void (window as any).__gw.push(bot) };
  });
  await botPage(page, "default");
  // default has Discord connected (the mock's platforms): Slack and Telegram are offered, Discord is not
  await expect(page.getByTestId("pf-discord")).toBeVisible();
  await expect(page.getByTestId("pf-connect-discord")).toHaveCount(0);
  await page.getByTestId("pf-connect-slack").click();
  await expect(page.getByTestId("pf-connect-opened")).toBeVisible();
  expect(await page.evaluate(() => (window as any).__gw)).toEqual(["default"]);
  // the page itself ran nothing: no bridge op carries a token or a gateway command
  expect((await mock("mock.calls")).calls.filter((c: Call) => /gateway|token/.test(c.op))).toEqual([]);
});

test("without a terminal, Connect shows Hermes' command instead", async ({ page }) => {
  await botPage(page, "friren");
  await page.getByTestId("pf-connect-telegram").click();
  await expect(page.getByTestId("pf-connect-run")).toContainText("hermes -p friren gateway setup");
});

test("Delete bot: what goes first, off until the exact name, one delete, gone from the sidebar", async ({ page }) => {
  mkdirSync(SHOTS, { recursive: true });
  await page.goto("/");
  await expect(page.getByTestId("bot-friren")).toBeVisible();
  // never for default: its menu has no Delete
  await page.getByTestId("bot-default").click({ button: "right" });
  await expect(page.getByTestId("row-menu")).toBeVisible();
  await expect(page.getByTestId("row-delete")).toHaveCount(0);
  await page.keyboard.press("Escape");

  await page.getByTestId("bot-friren").click({ button: "right" });
  const menu = page.getByTestId("row-menu");
  // last, after a separator
  await expect(menu.getByRole("menuitem").last()).toHaveText("Delete bot…");
  await page.getByTestId("row-delete").click();
  const dlg = page.getByTestId("delete-dialog");
  await expect(dlg).toBeVisible();
  await expect(page.getByTestId("delete-sessions")).toHaveText("6");
  await expect(page.getByTestId("delete-skills")).toHaveText("12");
  await expect(page.getByTestId("delete-jobs")).toHaveText(/^\d+$/);
  await expect(page.getByTestId("delete-platforms")).toHaveText("none");
  await expect(page.getByTestId("delete-folder")).toHaveText("/mock/.hermes/profiles/friren");
  await expect(dlg).toContainText("hermes -p default profile delete -y friren");
  const go = page.getByTestId("delete-go");
  await expect(go).toBeDisabled();
  for (const wrong of ["Friren", "friren ", "frirem", "fr"]) {
    await page.getByTestId("delete-name").fill(wrong);
    await expect(go, wrong).toBeDisabled();
  }
  await page.getByTestId("delete-name").fill("friren");
  await expect(go).toBeEnabled();
  await page.screenshot({ path: join(SHOTS, "delete-dialog-dark.png"), animations: "disabled" });
  await go.click();
  await expect(dlg).toHaveCount(0);
  await expect(page.getByTestId("bot-friren")).toHaveCount(0);
  expect((await calls("bots.delete")).map((c) => c.params)).toEqual([{ bot: "friren", confirm: "friren" }]);
  // the sidebar list no longer names it after a reload
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await expect(page.getByTestId("bot-friren")).toHaveCount(0);
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem("omher.roster") ?? "[]"))).not.toContain("friren");
});

test("Delete bot: Hermes' refusal shows its words and the bot stays", async ({ page }) => {
  await mock("mock.deleteGateway", { bot: "friren" });
  await botPage(page, "friren");
  await page.getByTestId("bp-delete-open").click();
  await page.getByTestId("delete-name").fill("friren");
  await page.getByTestId("delete-go").click();
  await expect(page.getByTestId("delete-error")).toContainText("hermes -p friren gateway stop");
  await expect(page.getByTestId("delete-dialog")).toBeVisible();
  await page.getByTestId("delete-cancel").click();
  await expect(page.getByTestId("bot-friren")).toBeVisible();
});

test("a half-failed New bot leaves its step pending on the bot's page, and Retry runs it once", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  // New bot with Slack picked, and no terminal to open here: the bot is made, the connect step does not go through
  await page.getByRole("button", { name: "Add a bot" }).click();
  await page.getByTestId("addbot-name").fill("ops-bot");
  await page.getByTestId("addbot-connect-slack").click();
  await page.getByTestId("addbot-create").click();
  await expect(page.getByTestId("addbot-done")).toContainText("hermes -p ops-bot gateway setup");
  await page.getByTestId("addbot-close").click();
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem("omher.pendingSteps") ?? "{}"))).toEqual({
    "ops-bot": [{ id: "connect", place: "slack" }],
  });
  await page.getByTestId("bot-ops-bot").click({ button: "right" });
  await page.getByTestId("row-menu").getByRole("menuitem", { name: "Edit bot" }).click();
  const pending = page.getByTestId("bp-pending-connect");
  await expect(pending).toContainText("Connect Slack: hermes -p ops-bot gateway setup");
  // a terminal can be opened now: Retry opens it once, and the line goes
  await page.evaluate(() => {
    (window as any).__gw = [];
    (window as any).__omherGatewaySetupHost = { open: async (bot: string) => void (window as any).__gw.push(bot) };
  });
  await page.getByTestId("bp-pending-retry-connect").click();
  await expect(page.getByTestId("bp-pending")).toHaveCount(0);
  expect(await page.evaluate(() => (window as any).__gw)).toEqual(["ops-bot"]);
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem("omher.pendingSteps") ?? "{}"))).toEqual({});
});

test("an old pending template moves into pending steps and still shows Apply template", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("omher.pendingTemplates", JSON.stringify({ friren: "pr-review" })));
  await botPage(page, "friren");
  await expect(page.getByTestId("bp-template")).toContainText("Bot template pr-review waits to be applied.");
  expect(await page.evaluate(() => localStorage.getItem("omher.pendingTemplates"))).toBeNull();
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem("omher.pendingSteps") ?? "{}"))).toEqual({
    friren: [{ id: "template", template: "pr-review" }],
  });
  await page.getByTestId("bp-template-forget").click();
  await expect(page.getByTestId("bp-template")).toHaveCount(0);
});

test("All bots has a New bot button that opens New bot", async ({ page }) => {
  await botPage(page, "kami");
  await page.getByTestId("settings-nav-bots").click();
  await page.getByTestId("bots-new").click();
  await expect(page.getByTestId("addbot-new")).toBeVisible();
});
