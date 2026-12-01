// A bot after New bot (plan B3 and the owner's notes of 2026-11-30), against the mock bridge: the bot page's Change role
// sends the bot exactly one message (omher writes nothing); Where to reply leads with Assign (a channel seen before or a
// pasted link, through an app already connected here), refuses a change made meanwhile, asks before replacing another
// bot's channel, removes only its own route, says Saved is not Active and asks before Restart naming every bot on that
// gateway; it lists the host's routes, the app each goes through and the other bots on the same place; Advanced: its own
// app is three numbered steps with one Restart; Delete bot names the bot, lists what goes, keeps Delete neutral and off until the exact name, starts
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

// Kami's own Slack app, connected (as rule 43's read shows it): the app a Slack route goes through on this Mac
const SLACK_ON = { platform: "slack", status: "connected", attention: false, since: "", logged: "", reason_kind: "", unknown_why: "", reason: "", guidance: "", restart: "", intents: [] };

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

test("Where to reply: Assign leads, then the host's routes to the bot with the app each goes through and who shares the place", async ({ page }) => {
  await botPage(page, "kami");
  const where = page.getByTestId("bp-where");
  await expect(where).toBeVisible();
  // ordered after Messaging
  const heads = await page.getByTestId("bot-sections").locator(".st-gh").allTextContents();
  expect(heads.indexOf("Where to reply")).toBe(heads.indexOf("Messaging") + 1);
  // what the person can do comes first; no "not available yet" line
  const assign = page.getByTestId("wr-assign");
  await expect(assign).toBeVisible();
  const first = await where.evaluate((el) => (el.firstElementChild as HTMLElement).className);
  expect(first).toBe("wr-lead");
  await expect(where).not.toContainText("not available yet");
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
  // the three caveats are one line: hand-over only, the app's own rules, saved applies on restart
  const scope = page.getByTestId("wr-scope");
  await expect(scope).toContainText("channel membership, allowlists and mention rules still apply");
  await expect(scope).toContainText("no reading of the rest of the workspace");
  await expect(scope).toContainText("once that gateway restarts");
  await expect(where.locator(":scope > .bp-note")).toHaveCount(2);
  // manual routes offer no Remove: omher removes only a route it made
  await expect(where.locator("[data-testid^=wr-remove-]")).toHaveCount(0);
  const ops = (await mock("mock.calls")).calls.map((c: Call) => c.op);
  expect(ops.filter((op: string) => /route/.test(op))).toEqual(["bots.routes"]);
  expect((await calls("bots.routes")).map((c) => c.params)).toEqual([{ bot: "kami" }]);
});

test("Where to reply: assign a channel seen before, through the connected app, Saved not Active, then Remove", async ({ page }) => {
  // Kami owns the connected Slack app (as on this Mac); Friren is assigned a channel Kami's sessions met
  await mock("mock.platforms", { bots: { kami: { log: "read", platforms: [SLACK_ON] } } });
  await botPage(page, "kami");
  await page.getByTestId("wr-assign").click();
  const channel = page.getByTestId("wr-channel");
  // the seen channels are labelled as seen before, then the paste option
  await expect(channel.locator("optgroup")).toHaveAttribute("label", "Channels seen before in this bot's sessions");
  await channel.selectOption("slack:C0000000004");
  const preview = page.getByTestId("wr-preview");
  await expect(preview).toHaveText("Kami handles new messages in #product-docs. Replies appear as Kami's app, not as a new @Kami.");
  await page.getByTestId("wr-confirm").click();
  await expect(page.getByTestId("wr-saved-line")).toHaveText("Saved · applies after the gateway serving Kami restarts.");
  await expect(page.getByTestId("wr-gw-note")).toContainText("Running gateway applied it now");
  // exactly one write, one entry: the bot, the app's owner, the channel, the base it read
  expect((await calls("bots.routes_set")).map((c) => c.params)).toEqual([
    { bot: "kami", base: "rev-1", action: "add", platform: "slack", owner: "kami", guild: null, chat: "C0000000004" },
  ]);
  const listed = (await mock("mock.routesList")).routes;
  expect(listed.at(-1)).toMatchObject({ name: "omher-kami-slack-C0000000004", profile: "kami", owner: "kami", chat: "C0000000004" });
  expect(listed.slice(0, 4).map((r: { name: string }) => r.name)).toEqual(["kami-lab", "kami-cron", "omh-cron", "friren-cron"]);
  // Restart is never pressed for the person: Restart now opens a confirm naming every bot on that gateway
  expect(await calls("bots.restart")).toEqual([]);
  await page.getByTestId("wr-restart-ask").click();
  await expect(page.getByTestId("wr-restart-confirm")).toContainText("These bots restart with it");
  await expect(page.getByTestId("wr-restart-confirm")).toContainText("Kami");
  await expect(page.getByTestId("wr-restart-confirm")).toContainText("Friren");
  expect(await calls("bots.restart")).toEqual([]);
  // the new route is listed, and only it offers Remove
  const removes = page.locator("[data-testid^=wr-remove-]");
  await expect(removes).toHaveCount(1);
  await removes.first().click();
  await expect(page.getByTestId("wr-remove-ask")).toContainText("The app and its sign-in stay.");
  await page.getByTestId("wr-remove-yes").click();
  await expect(page.getByTestId("wr-saved")).toBeVisible();
  expect((await calls("bots.routes_set")).at(-1)?.params).toEqual({ bot: "kami", base: "rev-2", action: "remove", index: 4 });
  expect((await mock("mock.routesList")).routes.map((r: { name: string }) => r.name)).toEqual(["kami-lab", "kami-cron", "omh-cron", "friren-cron"]);
});

test("Where to reply: a pasted Discord link, a channel another bot holds asks Replace and names it", async ({ page }) => {
  await botPage(page, "friren");
  await page.getByTestId("wr-assign").click();
  await page.getByTestId("wr-channel").selectOption("link");
  await page.getByTestId("wr-link").fill("https://example.com/not-a-channel");
  await expect(page.getByTestId("wr-link-bad")).toBeVisible();
  await expect(page.getByTestId("wr-confirm")).toBeDisabled();
  // #cron goes to Kami (and OMH TUI) through the main bot's Discord app now
  await page.getByTestId("wr-link").fill("https://discord.com/channels/1100000000000000001/1100000000000000010");
  await expect(page.getByTestId("wr-preview")).toContainText("Replies appear as Hermes's app, not as a new @Friren.");
  await expect(page.getByTestId("wr-held")).toContainText("This channel goes to Kami now.");
  const go = page.getByTestId("wr-confirm");
  await expect(go).toHaveText("Replace Kami");
  await go.click();
  await expect(page.getByTestId("wr-saved-line")).toHaveText("Saved · applies after the gateway serving Hermes restarts.");
  expect((await calls("bots.routes_set")).map((c) => c.params)).toEqual([
    { bot: "friren", base: "rev-1", action: "replace", index: 1, platform: "discord", owner: "default", guild: "1100000000000000001", chat: "1100000000000000010" },
  ]);
  const listed = (await mock("mock.routesList")).routes;
  expect(listed.map((r: { name: string }) => r.name)).toEqual(["kami-lab", "omher-friren-discord-1100000000000000010", "omh-cron", "friren-cron"]);
});

test("Where to reply: routes changed since the page read them are refused and nothing is written; a failed write says Not saved", async ({ page }) => {
  await botPage(page, "friren");
  await page.getByTestId("wr-assign").click();
  await page.getByTestId("wr-channel").selectOption("link");
  await page.getByTestId("wr-link").fill("https://discord.com/channels/1100000000000000001/1100000000000000077");
  await mock("mock.routesTouch");
  await page.getByTestId("wr-confirm").click();
  await expect(page.getByTestId("wr-changed")).toContainText("The routes changed since this page read them; reload. Nothing was written.");
  expect((await mock("mock.routesList")).routes).toHaveLength(4);
  expect((await calls("bots.routes_set")).map((c) => c.params.base)).toEqual(["rev-1"]);
  await page.getByTestId("wr-reload").click();
  await expect(page.getByTestId("wr-changed")).toHaveCount(0);
  // read again (the form keeps the choice): the next write carries the new base; Hermes refusing it shows Hermes' own
  // words, not Saved
  await mock("mock.routesNext", { line: "✗ Value for 'gateway.profile_routes' is not valid — nothing was written." });
  await expect(page.getByTestId("wr-routes")).toBeVisible();
  await page.getByTestId("wr-confirm").click();
  await expect(page.getByTestId("wr-failed")).toHaveText("✗ Value for 'gateway.profile_routes' is not valid — nothing was written.");
  expect((await calls("bots.routes_set")).map((c) => c.params.base)).toEqual(["rev-1", "rev-2"]);
  await expect(page.getByTestId("wr-saved")).toHaveCount(0);
});

test("Where to reply: no route, an unreadable config, a standalone host and a shadowing list each say so", async ({ page }) => {
  await mock("mock.routes", { routes: [] });
  await botPage(page, "kami");
  await expect(page.getByTestId("wr-none")).toContainText("No Slack or Discord channel is assigned to Kami.");
  await mock("mock.routes", { state: "unreadable" });
  await page.reload();
  await page.getByTestId("bot-kami").click({ button: "right" });
  await page.getByTestId("row-menu").getByRole("menuitem", { name: "Edit bot" }).click();
  await expect(page.getByTestId("wr-unreadable")).toBeVisible();
  await expect(page.getByTestId("wr-assign")).toHaveCount(0);
  // only a live host that a blocker kept standalone turns routes off, in Hermes' words (a retired
  // `multiplex_profiles: false` does not)
  await mock("mock.routes", { state: "off", why: "kami still runs its own gateway" });
  await page.reload();
  await page.getByTestId("bot-kami").click({ button: "right" });
  await page.getByTestId("row-menu").getByRole("menuitem", { name: "Edit bot" }).click();
  await expect(page.getByTestId("wr-off")).toContainText("Hermes says: kami still runs its own gateway");
  await mock("mock.routes", { blocked: "top_level" });
  await page.reload();
  await page.getByTestId("bot-kami").click({ button: "right" });
  await page.getByTestId("row-menu").getByRole("menuitem", { name: "Edit bot" }).click();
  await expect(page.getByTestId("wr-blocked")).toContainText("top-level profile_routes");
  await expect(page.getByTestId("wr-assign")).toHaveCount(0);
});

test("Advanced: its own app, three numbered steps with one Restart and who goes down beside it", async ({ page }) => {
  await page.addInitScript(() => {
    (window as any).__gw = [];
    (window as any).__omherGatewaySetupHost = { open: async (bot: string) => void (window as any).__gw.push(bot) };
    (window as any).__opened = [];
    window.open = ((url: string) => void (window as any).__opened.push(url)) as typeof window.open;
  });
  await botPage(page, "default");
  await page.getByTestId("wr-adv").locator("summary").click();
  await expect(page.getByTestId("wr-adv")).toContainText("A different visible name there (its own @name) needs a separate app");
  // three numbered steps (an ordered list that shows its numbers)
  await expect(page.getByTestId("pf-connect").locator("ol.cs-steps > li")).toHaveCount(3);
  expect(await page.locator("ol.cs-steps").evaluate((el) => getComputedStyle(el).listStyleType)).toBe("decimal");
  // step 1: the rows in order, each with its state from the read-only platform read
  await expect(page.getByTestId("pf-connect").locator(".cs-p")).toHaveText(["Slack", "Discord", "Telegram"]);
  await expect(page.getByTestId("pf-connect-state-discord")).toHaveText("its own app connected");
  await expect(page.getByTestId("pf-connect-state-slack")).toHaveText("no app of its own");
  await page.getByTestId("pf-make-slack").click();
  await page.getByTestId("pf-make-discord").click();
  await page.getByTestId("pf-make-telegram").click();
  expect(await page.evaluate(() => (window as any).__opened)).toEqual([
    "https://api.slack.com/apps?new_app=1",
    "https://discord.com/developers/applications",
    "https://t.me/BotFather",
  ]);
  // the two kinds of button are the same width
  const widths = await page.locator(".cs-make").evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().width)));
  expect(new Set(widths).size).toBe(1);
  // step 2: the terminal, once, with the bot's id; Hermes keeps the token
  await page.getByTestId("pf-token").click();
  await expect(page.getByTestId("pf-connect-opened")).toBeVisible();
  expect(await page.evaluate(() => (window as any).__gw)).toEqual(["default"]);
  await expect(page.getByTestId("pf-connect")).toContainText("omher never sees it");
  // step 3: ONE Restart for the section, with every bot on that gateway named beside it
  await expect(page.getByTestId("pf-connect").getByRole("button", { name: "Restart the bot" })).toHaveCount(1);
  await expect(page.getByTestId("pf-step-restart").getByTestId("pf-restart-scope")).toContainText("these bots restart with it:");
  // the line sits beside the one Restart, not under it
  const [btn, line] = await Promise.all([page.getByTestId("pf-restart").boundingBox(), page.getByTestId("pf-restart-scope").boundingBox()]);
  expect(line!.x).toBeGreaterThan(btn!.x + btn!.width);
  // the page itself ran nothing: no bridge op carries a token or a gateway command
  expect((await mock("mock.calls")).calls.filter((c: Call) => /gateway|token|route/.test(c.op) && c.op !== "bots.routes")).toEqual([]);
});

test("without a terminal, Enter the token shows Hermes' command instead", async ({ page }) => {
  await botPage(page, "friren");
  await page.getByTestId("wr-adv").locator("summary").click();
  await page.getByTestId("pf-token").click();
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
    // Assign: a channel seen before through Kami's own Slack app (the preview), then Saved with Restart's confirm
    await mock("mock.platforms", { bots: { kami: { log: "read", platforms: [SLACK_ON] } } });
    await page.reload();
    await page.getByTestId("bot-kami").click({ button: "right" });
    await page.getByTestId("row-menu").getByRole("menuitem", { name: "Edit bot" }).click();
    await page.getByTestId("wr-assign").click();
    await page.getByTestId("wr-channel").selectOption("slack:C0000000004");
    await page.getByTestId("wr-preview").waitFor();
    await page.getByTestId("bp-where").screenshot({ path: join(SHOTS, `bot-page-assign-${scheme}.png`), animations: "disabled" });
    await page.getByTestId("wr-confirm").click();
    await page.getByTestId("wr-restart-ask").click();
    await page.getByTestId("wr-restart-confirm").waitFor();
    await page.getByTestId("bp-where").screenshot({ path: join(SHOTS, `bot-page-saved-${scheme}.png`), animations: "disabled" });
  });
}
