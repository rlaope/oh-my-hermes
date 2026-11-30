// A bot after New bot (plan B3 and the owner's notes of 2026-11-30), against the mock bridge: the bot page's Change role
// sends the bot exactly one message (omher writes nothing); Where to reply lists the host's routes to the bot read-only,
// names the app each goes through and the other bots on the same place, and says why assigning a channel is not built;
// Advanced: its own app has one row per platform (make the app, the token in the terminal, restart naming the bots that
// go down with it); Delete bot names the bot, lists what goes, keeps Delete neutral and off until the exact name, starts
// on the name field, cancels on Esc, hides the command behind Show command, sends one `bots.delete` and the bot leaves the
// sidebar; it is never offered for `default`; a pending step left by an earlier New bot still retries once.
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

test("Where to reply: the host's routes to the bot, read-only, with the app each goes through and who shares the place", async ({ page }) => {
  await botPage(page, "kami");
  const where = page.getByTestId("bp-where");
  await expect(where).toBeVisible();
  // ordered after Messaging
  const heads = await page.getByTestId("bot-sections").locator(".st-gh").allTextContents();
  expect(heads.indexOf("Where to reply")).toBe(heads.indexOf("Messaging") + 1);
  const routes = page.getByTestId("wr-routes").locator("li");
  await expect(routes).toHaveCount(2);
  // a Slack route through Kami's own app (a named transport owner, not default), the channel named as the bot's own
  // sessions name it
  await expect(routes.nth(0)).toContainText("Slack");
  await expect(routes.nth(0)).toContainText("#lab");
  await expect(routes.nth(0)).toContainText("replies appear as Kami's app");
  // a Discord route through the main bot's app (shown by its display name); the same place also routes to OMH TUI:
  // said, never hidden (Friren's route there is turned off, so it is not named)
  await expect(routes.nth(1)).toContainText("#cron");
  await expect(routes.nth(1)).toContainText("replies appear as Hermes's app");
  await expect(page.getByTestId("wr-also-1")).toHaveText("The same place also routes to OMH TUI.");
  // a route hands messages over; it grants no reading, and saved is not running
  await expect(where).toContainText("channel membership, allowlists and mention rules still apply");
  await expect(where).toContainText("once the host gateway has restarted since it was saved");
  // assigning is not offered: the page says why, and no control writes a route
  await expect(page.getByTestId("wr-blocked")).toContainText("no command that adds one route without rewriting the whole list");
  await expect(where.getByRole("button")).toHaveCount(0);
  const ops = (await mock("mock.calls")).calls.map((c: Call) => c.op);
  expect(ops).toContain("bots.routes");
  expect(ops.filter((op: string) => /route/.test(op))).toEqual(["bots.routes"]);
  expect((await calls("bots.routes")).map((c) => c.params)).toEqual([{ bot: "kami" }]);
});

test("Where to reply: no route, an unreadable config and a host that does not multiplex each say so", async ({ page }) => {
  await mock("mock.routes", { routes: [] });
  await botPage(page, "kami");
  await expect(page.getByTestId("wr-none")).toContainText("No Slack or Discord channel is assigned to Kami.");
  await mock("mock.routes", { state: "unreadable" });
  await page.reload();
  await page.getByTestId("bot-kami").click({ button: "right" });
  await page.getByTestId("row-menu").getByRole("menuitem", { name: "Edit bot" }).click();
  await expect(page.getByTestId("wr-unreadable")).toBeVisible();
  await mock("mock.routes", { state: "off" });
  await page.reload();
  await page.getByTestId("bot-kami").click({ button: "right" });
  await page.getByTestId("row-menu").getByRole("menuitem", { name: "Edit bot" }).click();
  await expect(page.getByTestId("wr-off")).toContainText("multiplex_profiles is off");
});

test("Advanced: its own app, one row per platform: make the app, the token in the terminal, restart naming who goes down", async ({ page }) => {
  await page.addInitScript(() => {
    (window as any).__gw = [];
    (window as any).__omherGatewaySetupHost = { open: async (bot: string) => void (window as any).__gw.push(bot) };
    (window as any).__opened = [];
    window.open = ((url: string) => void (window as any).__opened.push(url)) as typeof window.open;
  });
  await botPage(page, "default");
  await page.getByTestId("wr-adv").locator("summary").click();
  await expect(page.getByTestId("wr-adv")).toContainText("A different visible name there (its own @name) needs a separate app");
  // the rows in order, each with its state from the read-only platform read
  await expect(page.getByTestId("pf-connect").locator(".cs-p")).toHaveText(["Slack", "Discord", "Telegram"]);
  await expect(page.getByTestId("pf-connect-state-discord")).toHaveText("its own app connected");
  await expect(page.getByTestId("pf-connect-state-slack")).toHaveText("no app of its own");
  // 1: the platform's own page
  await page.getByTestId("pf-make-slack").click();
  await page.getByTestId("pf-make-discord").click();
  await page.getByTestId("pf-make-telegram").click();
  expect(await page.evaluate(() => (window as any).__opened)).toEqual([
    "https://api.slack.com/apps?new_app=1",
    "https://discord.com/developers/applications",
    "https://t.me/BotFather",
  ]);
  // 2: the terminal, once, with the bot's id; Hermes keeps the token
  await page.getByTestId("pf-token-slack").click();
  await expect(page.getByTestId("pf-connect-opened")).toBeVisible();
  expect(await page.evaluate(() => (window as any).__gw)).toEqual(["default"]);
  await expect(page.getByTestId("pf-connect")).toContainText("omher never sees it");
  // 3: Restart names every bot on that gateway before the press
  await expect(page.getByTestId("pf-restart-scope")).toContainText("these bots restart with it:");
  // the page itself ran nothing: no bridge op carries a token or a gateway command
  expect((await mock("mock.calls")).calls.filter((c: Call) => /gateway|token|route_set|routes\.set/.test(c.op))).toEqual([]);
});

test("without a terminal, Enter the token shows Hermes' command instead", async ({ page }) => {
  await botPage(page, "friren");
  await page.getByTestId("wr-adv").locator("summary").click();
  await page.getByTestId("pf-token-telegram").click();
  await expect(page.getByTestId("pf-connect-run")).toContainText("hermes -p friren gateway setup");
});

test("Delete bot: what goes first, off until the exact name, one delete, gone from the sidebar", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "dark" });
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
  // the body names the bot, never Hermes (a bot can be named Hermes)
  await expect(page.getByTestId("delete-intro")).toHaveText("Friren's profile folder, 6 sessions and 12 skills will all be deleted. This cannot be undone.");
  // the keyboard starts on the name field, never on Delete
  await expect(page.getByTestId("delete-name")).toBeFocused();
  await expect(page.getByTestId("delete-sessions")).toHaveText("6");
  await expect(page.getByTestId("delete-skills")).toHaveText("12");
  await expect(page.getByTestId("delete-jobs")).toHaveText(/^\d+$/);
  await expect(page.getByTestId("delete-platforms")).toHaveText("none");
  await expect(page.getByTestId("delete-folder")).toHaveText("/mock/.hermes/profiles/friren");
  // the command sits behind Show command, on one line
  const cmd = page.getByTestId("delete-cmd");
  await expect(cmd.locator("code")).toBeHidden();
  await cmd.locator("summary").click();
  await expect(cmd.locator("code")).toHaveText("hermes -p default profile delete -y friren");
  expect(await cmd.locator("code").evaluate((el) => getComputedStyle(el).whiteSpace)).toBe("nowrap");
  const go = page.getByTestId("delete-go");
  await expect(go).toBeDisabled();
  await expect(go).toHaveText("Delete Friren");
  // neutral until the name matches: no danger fill
  const fill = () => go.evaluate((el) => getComputedStyle(el).backgroundColor);
  const neutral = await fill();
  for (const wrong of ["Friren", "friren ", "frirem", "fr"]) {
    await page.getByTestId("delete-name").fill(wrong);
    await expect(go, wrong).toBeDisabled();
  }
  await page.getByTestId("delete-name").fill("friren");
  await expect(go).toBeEnabled();
  // then a solid danger fill
  expect(await fill()).not.toBe(neutral);
  expect(await go.evaluate((el) => el.classList.contains("armed"))).toBe(true);
  // secondary labels reach 4.5:1
  const ratios = await page.evaluate(() => {
    const lum = (c: string) => {
      const [r, g, b] = c.match(/[\d.]+/g)!.slice(0, 3).map((v) => {
        const x = Number(v) / 255;
        return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const bg = (el: Element | null): string => {
      for (let e = el; e; e = e.parentElement) {
        const c = getComputedStyle(e).backgroundColor;
        if (c && !c.startsWith("rgba(")) return c;
      }
      return "rgb(0, 0, 0)";
    };
    return [...document.querySelectorAll(".del-facts dt, .del-cmd summary")].map((el) => {
      const a = lum(getComputedStyle(el).color);
      const b = lum(bg(el));
      return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    });
  });
  for (const r of ratios) expect(r).toBeGreaterThanOrEqual(4.5);
  await page.locator("#del-dlg-t").click();
  await page.getByTestId("delete-name").focus();
  await page.screenshot({ path: join(SHOTS, "delete-dialog-dark.png"), animations: "disabled" });
  await page.emulateMedia({ colorScheme: "light" });
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  // the light theme's secondary labels reach 4.5:1 too
  for (const r of await page.evaluate(() => {
    const lum = (c: string) => {
      const [r, g, b] = c.match(/[\d.]+/g)!.slice(0, 3).map((v) => {
        const x = Number(v) / 255;
        return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const bg = (el: Element | null): string => {
      for (let e = el; e; e = e.parentElement) {
        const c = getComputedStyle(e).backgroundColor;
        if (c && !c.startsWith("rgba(")) return c;
      }
      return "rgb(255, 255, 255)";
    };
    return [...document.querySelectorAll(".del-facts dt, .del-cmd summary")].map((el) => {
      const a = lum(getComputedStyle(el).color);
      const b = lum(bg(el));
      return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    });
  }))
    expect(r).toBeGreaterThanOrEqual(4.5);
  await page.screenshot({ path: join(SHOTS, "delete-dialog-light.png"), animations: "disabled" });
  await page.emulateMedia({ colorScheme: "dark" });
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

test("Delete bot: Esc cancels and nothing is deleted", async ({ page }) => {
  await botPage(page, "friren");
  await page.getByTestId("bp-delete-open").click();
  await expect(page.getByTestId("delete-name")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("delete-dialog")).toHaveCount(0);
  expect(await calls("bots.delete")).toEqual([]);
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

test("a connect step an earlier New bot left pending stays on the bot's page, and Retry runs it once", async ({ page }) => {
  // an older New bot recorded a connect step it could not open; today's New bot has no Connect row and records none
  await page.addInitScript(() => {
    if (!localStorage.getItem("omher.pendingSteps.seeded")) {
      localStorage.setItem("omher.pendingSteps", JSON.stringify({ friren: [{ id: "connect", place: "slack" }] }));
      localStorage.setItem("omher.pendingSteps.seeded", "1");
    }
  });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await page.getByRole("button", { name: "Add a bot" }).click();
  await page.getByTestId("addbot-name").fill("ops-bot");
  await page.getByTestId("addbot-create").click();
  await expect(page.getByTestId("addbot-done")).toBeVisible();
  await page.getByTestId("addbot-close").click();
  // the new bot left no step: nothing failed
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem("omher.pendingSteps") ?? "{}"))).toEqual({
    friren: [{ id: "connect", place: "slack" }],
  });
  await page.getByTestId("bot-friren").click({ button: "right" });
  await page.getByTestId("row-menu").getByRole("menuitem", { name: "Edit bot" }).click();
  const pending = page.getByTestId("bp-pending-connect");
  await expect(pending).toContainText("Connect Slack: hermes -p friren gateway setup");
  // a terminal can be opened now: Retry opens it once, and the line goes
  await page.evaluate(() => {
    (window as any).__gw = [];
    (window as any).__omherGatewaySetupHost = { open: async (bot: string) => void (window as any).__gw.push(bot) };
  });
  await page.getByTestId("bp-pending-retry-connect").click();
  await expect(page.getByTestId("bp-pending")).toHaveCount(0);
  expect(await page.evaluate(() => (window as any).__gw)).toEqual(["friren"]);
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

for (const scheme of ["dark", "light"] as const) {
  test(`screenshot: the bot page (role and style, Where to reply, Advanced own app), ${scheme}`, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.emulateMedia({ colorScheme: scheme });
    await botPage(page, "kami");
    await expect(page.locator("html")).toHaveAttribute("data-theme", scheme);
    await page.getByTestId("wr-adv").locator("summary").click();
    mkdirSync(SHOTS, { recursive: true });
    // two shots: Where to reply with Advanced, then Role and speech style below it
    await page.getByTestId("bp-where").scrollIntoViewIfNeeded();
    await page.getByTestId("bp-where").screenshot({ path: join(SHOTS, `bot-page-where-${scheme}.png`), animations: "disabled" });
    await page.getByTestId("bp-traits").scrollIntoViewIfNeeded();
    await page.getByTestId("bp-traits").screenshot({ path: join(SHOTS, `bot-page-role-${scheme}.png`), animations: "disabled" });
  });
}
