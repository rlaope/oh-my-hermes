// Add bot › New bot (BOUNDARY rule 44), against the mock bridge: the gallery lists OMH's bot templates from
// `bots.templates`, the name follows Hermes' own rule, Create sends `bots.create` with the name only, and with a
// template the new bot's main chat gets exactly one message, the template's `/omh-bot-template` line. A bot that has no
// oh-my-hermes skills yet waits for Apply template; no template, or no oh-my-hermes, still makes a bot.
import { expect, test, type Page } from "@playwright/test";
import { openKami } from "./chat-actions";
import { mockReply, mockResetHook } from "./bridge-client";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

const mock = mockReply(MOCK, "x1", "checked-result");

type Call = { op: string; params: Record<string, unknown> };
const calls = async (op: string): Promise<Call[]> => ((await mock("mock.calls")).calls as Call[]).filter((c) => c.op === op);
const APPLY = { name: "omh-bot-template", description: "Apply one OMH bot template in this bot's own chat." };

async function openNewBot(page: Page) {
  await openKami(page);
  await page.getByRole("button", { name: "Add a bot" }).click();
  await expect(page.getByTestId("addbot-new")).toBeVisible();
}

test.beforeEach(mockResetHook(mock));

test("the gallery lists OMH's templates beside No template, and the name follows Hermes' rule", async ({ page }) => {
  await openNewBot(page);
  await expect(page.getByTestId("addbot-template-none")).toHaveAttribute("aria-checked", "true");
  await expect(page.getByTestId("addbot-template-pr-review")).toContainText("PR reviewer");
  await page.getByTestId("addbot-template-inbox-triage").click();
  await expect(page.getByTestId("addbot-template-sub")).toContainText("Schedules, each created paused: 2");
  await page.getByTestId("addbot-template-none").click();
  const name = page.getByTestId("addbot-name");
  const create = page.getByTestId("addbot-create");
  await expect(create).toBeDisabled();
  await name.fill("a b");
  await expect(page.getByTestId("addbot-name-error")).toContainText("Use lowercase letters");
  await name.fill("root");
  await expect(page.getByTestId("addbot-name-error")).toContainText("root is a name Hermes keeps for itself.");
  await name.fill("Kami");
  await expect(page.getByTestId("addbot-name-error")).toContainText("A bot named kami is already on this computer.");
  await expect(create).toBeDisabled();
  await name.fill("omh-tui");
  await expect(page.getByTestId("addbot-name-error")).toContainText("omh-tui is oh-my-hermes' own TUI profile");
  await expect(page.getByTestId("addbot-mirror")).toContainText("copies the main bot's API keys and model");
  // the New bot dialog's help names no logins (the Logins row is gone, rule 44)
  await expect(page.getByTestId("addbot-mirror")).not.toContainText(/login/i);
  await name.fill("  PR-Bot ");
  await expect(page.getByTestId("addbot-name-error")).toHaveCount(0);
  await expect(create).toBeEnabled();
  expect(await calls("bots.create")).toEqual([]);
});

test("Create with a template makes the bot, opens its chat and sends exactly the one apply line", async ({ page }) => {
  await mock("mock.skills", { add: [APPLY], after: 0 });
  await openNewBot(page);
  await page.getByTestId("addbot-template-pr-review").click();
  await page.getByTestId("addbot-name").fill("pr-bot");
  await page.getByTestId("addbot-create").click();
  const done = page.getByTestId("addbot-done");
  await expect(done).toContainText("pr-bot is made and its chat is open; it shows its plan for the template and changes nothing until you say yes.");
  // --no-alias left Hermes' wrapper out: the page names Hermes' own command for it
  await expect(page.getByTestId("addbot-alias").locator("code")).toHaveText("hermes profile alias pr-bot");
  await expect(page.getByTestId("bot-pr-bot")).toHaveAttribute("aria-current", "true");
  expect((await calls("bots.create")).map((c) => c.params)).toEqual([{ name: "pr-bot" }]);
  await expect.poll(async () => (await calls("chat.send")).map((c) => [c.params.bot, c.params.text])).toEqual([
    ["pr-bot", "/omh-bot-template Apply the bot template `pr-review` to this bot."],
  ]);
  await page.getByTestId("addbot-close").click();
  await expect(page.getByTestId("addbot")).toHaveCount(0);
});

test("a new bot without the template skill waits for Apply template, here or on its page, and sends nothing until it can", async ({ page }) => {
  await openNewBot(page);
  await page.getByTestId("addbot-template-inbox-triage").click();
  await page.getByTestId("addbot-name").fill("mail-bot");
  await page.getByTestId("addbot-create").click();
  const waiting = page.getByTestId("addbot-waiting");
  await expect(waiting).toContainText("omher did not find the omh-bot-template skill for mail-bot.");
  // the one command that turns oh-my-hermes on in this bot (`omh update` never does)
  await expect(waiting.locator("code", { hasText: "omh apply --profile mail-bot" })).toBeVisible();
  await expect(waiting).toContainText("omh update --full");
  await expect(waiting).toContainText("/omh-bot-template Apply the bot template `inbox-triage` to this bot.");
  await expect(page.getByTestId("bot-mail-bot")).toBeVisible();
  await page.getByTestId("addbot-apply").click();
  await expect(page.getByTestId("addbot-apply")).toBeEnabled();
  await expect(waiting).toContainText("omher did not find the omh-bot-template skill for mail-bot.");
  expect(await calls("chat.send")).toEqual([]);
  // close it and come back later from the bot's page
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("addbot")).toHaveCount(0);
  await page.getByTestId("bot-mail-bot").click({ button: "right" });
  await page.getByTestId("row-menu").getByRole("menuitem", { name: "Edit bot" }).click();
  const pending = page.getByTestId("bp-template");
  await expect(pending).toContainText("Bot template inbox-triage waits to be applied.");
  await expect(pending.locator("code", { hasText: "omh apply --profile mail-bot" })).toBeVisible();
  await page.getByTestId("bp-template-apply").click();
  await expect(page.getByTestId("bp-template-apply")).toBeEnabled();
  await expect(pending).toContainText("omher did not find the omh-bot-template skill for mail-bot.");
  expect(await calls("chat.send")).toEqual([]);
  await mock("mock.skills", { add: [APPLY], after: 0 });
  await page.getByTestId("bp-template-apply").click();
  await expect(page.getByTestId("bp-template")).toHaveCount(0);
  await expect.poll(async () => (await calls("chat.send")).map((c) => [c.params.bot, c.params.text])).toEqual([
    ["mail-bot", "/omh-bot-template Apply the bot template `inbox-triage` to this bot."],
  ]);
});

test("an existing bot with OMH skills but no template skill gets a specific repair hint and never sends on open", async ({ page }) => {
  await mock("mock.skills", { add: [{ name: "omh-doctor", description: "Check OMH health." }], after: 0 });
  await page.addInitScript(() => localStorage.setItem("omher.pendingTemplates", JSON.stringify({ kami: "pr-review" })));
  await openKami(page);
  await page.getByTestId("bot-kami").click({ button: "right" });
  await page.getByTestId("row-menu").getByRole("menuitem", { name: "Edit bot" }).click();
  const pending = page.getByTestId("bp-template");
  await expect(pending).toContainText("omher did not find the omh-bot-template skill for kami.");
  await expect(pending).toContainText("omh update");
  expect(await calls("chat.send")).toEqual([]);

  await page.getByTestId("bp-template-apply").click();
  await expect(page.getByTestId("bp-template-apply")).toBeEnabled();
  await expect(pending).not.toContainText("has no oh-my-hermes skills");
  expect(await calls("chat.send")).toEqual([]);

  // The skill becomes available after setup; the explicit retry reads the bot again instead of using stale UI state.
  await mock("mock.skills", { add: [APPLY], after: 0 });
  await page.getByTestId("bp-template-apply").click();
  await expect(pending).toHaveCount(0);
  await expect.poll(async () => (await calls("chat.send")).map((c) => [c.params.bot, c.params.text])).toEqual([
    ["kami", "/omh-bot-template Apply the bot template `pr-review` to this bot."],
  ]);
});

test("No template makes an empty bot and sends nothing; Hermes' own words show when it fails", async ({ page }) => {
  await mock("mock.createNext", { line: "Error: Cannot create profile 'empty-bot': a running gateway still owns it" });
  await openNewBot(page);
  await page.getByTestId("addbot-name").fill("empty-bot");
  await page.getByTestId("addbot-create").click();
  await expect(page.getByTestId("addbot-create-error")).toHaveText(
    "Error: Cannot create profile 'empty-bot': a running gateway still owns it",
  );
  await expect(page.getByTestId("bot-empty-bot")).toHaveCount(0);
  await page.getByTestId("addbot-create").click();
  await expect(page.getByTestId("addbot-done")).toContainText("empty-bot is made and its chat is open.");
  await expect(page.getByTestId("bot-empty-bot")).toHaveAttribute("aria-current", "true");
  expect(await calls("chat.send")).toEqual([]);
});

test("a plain bot oh-my-hermes could not be turned on in names the one command that does it", async ({ page }) => {
  await mock("mock.createNext", { line: "omh apply failed", omh_off: true });
  await openNewBot(page);
  await page.getByTestId("addbot-name").fill("off-bot");
  await page.getByTestId("addbot-create").click();
  const done = page.getByTestId("addbot-done");
  await expect(done).toContainText("off-bot is made and its chat is open.");
  await expect(done).toContainText("omher could not enable oh-my-hermes for off-bot.");
  await expect(done.locator("code").first()).toHaveText("omh apply --profile off-bot");
});

test("a template that waits is never said to be applied, though the role message went out", async ({ page }) => {
  await openNewBot(page);
  for (const [bot, button, shows] of [
    ["one-bot", "addbot-create", "addbot-waiting"],
    ["two-bot", "addbot-create-another", "addbot-waiting"],
  ]) {
    await mock("mock.createNext", { line: "omh apply failed", omh_off: true });
    await page.getByTestId("addbot-template-pr-review").click();
    await page.getByTestId("addbot-role").fill("Reviews my PRs");
    await page.getByTestId("addbot-name").fill(bot);
    await page.getByTestId(button).click();
    const shown = page.getByTestId(/^addbot-(waiting|done)$/);
    await expect(shown.locator("code", { hasText: `omh apply --profile ${bot}` })).toBeVisible();
    await expect(shown).not.toContainText("it shows its plan for the template");
    await expect(page.getByTestId(shows)).toBeVisible();
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "Add a bot" }).click();
  }
});

test("Create and make another keeps a pending template visible until an explicit retry succeeds", async ({ page }) => {
  await openNewBot(page);
  await page.getByTestId("addbot-template-pr-review").click();
  await page.getByTestId("addbot-name").fill("missing-bot");
  await page.getByTestId("addbot-create-another").click();
  await expect(page.getByTestId("addbot-waiting")).toContainText("omh-bot-template skill for missing-bot");
  expect(await calls("chat.send")).toEqual([]);
  await mock("mock.skills", { add: [APPLY], after: 0 });
  await page.getByTestId("addbot-apply").click();
  await expect(page.getByTestId("addbot-made")).toContainText("missing-bot is made");
  await expect(page.getByTestId("addbot-name")).toHaveValue("");
  expect((await calls("chat.send")).map((c) => c.params.bot)).toEqual(["missing-bot"]);
});

test("Create and make another stops on a warning about the bot it made, not on the next empty form", async ({ page }) => {
  await openNewBot(page);
  await mock("mock.createNext", { line: "omh apply failed", omh_off: true });
  await page.getByTestId("addbot-name").fill("off-bot");
  await page.getByTestId("addbot-create-another").click();
  await expect(page.getByTestId("addbot-done").locator("code").first()).toHaveText("omh apply --profile off-bot");
});

test("Create and make another also stops when Hermes' own setup step failed", async ({ page }) => {
  await openNewBot(page);
  await mock("mock.createNext", { line: "⚠ Could not seed bundled skills", incomplete: true });
  await page.getByTestId("addbot-name").fill("half-bot");
  await page.getByTestId("addbot-create-another").click();
  await expect(page.getByTestId("addbot-notes")).toContainText("Could not seed bundled skills");
});

test("without oh-my-hermes, or one that gives no templates, the gallery says so and a plain bot still works", async ({ page }) => {
  await mock("mock.templates", { omh: "missing" });
  await openNewBot(page);
  await expect(page.getByTestId("addbot-omh-missing")).toContainText("oh-my-hermes is not on this computer");
  await expect(page.getByTestId("addbot-gallery").getByRole("radio")).toHaveCount(1);
  await mock("mock.templates", { omh: "unavailable" });
  // New reads the templates each time it opens
  for (const id of ["addbot-tab-here", "addbot-new-open"]) await page.getByTestId(id).click();
  await expect(page.getByTestId("addbot-omh-unavailable")).toContainText("oh-my-hermes gave no bot templates");
  await page.getByTestId("addbot-name").fill("plain");
  await page.getByTestId("addbot-create").click();
  await expect(page.getByTestId("bot-plain")).toHaveAttribute("aria-current", "true");
});

test("a create omher cannot confirm lists nothing, sends nothing, and points at hermes profile list", async ({ page }) => {
  await mock("mock.skills", { add: [APPLY], after: 0 });
  await mock("mock.createNext", {
    line: "omher could not confirm that Hermes finished making half-bot. It may have left profiles/half-bot. Check with `hermes profile list` in a terminal.",
    unconfirmed: true,
  });
  await openNewBot(page);
  await page.getByTestId("addbot-template-pr-review").click();
  await page.getByTestId("addbot-name").fill("half-bot");
  // a double click starts one create
  await page.getByTestId("addbot-create").dblclick();
  const box = page.getByTestId("addbot-unconfirmed");
  await expect(box).toContainText("could not confirm that Hermes finished making half-bot");
  await expect(box.locator("code")).toHaveText("hermes profile list");
  expect((await calls("bots.create")).length).toBe(1);
  await expect(page.getByTestId("bot-half-bot")).toHaveCount(0);
  expect(await calls("chat.send")).toEqual([]);
  expect(await calls("skills.list").then((c) => c.filter((x) => x.params.bot === "half-bot"))).toEqual([]);
});

test("a finished create whose setup step failed shows Hermes' warning and holds the template", async ({ page }) => {
  await mock("mock.skills", { add: [APPLY], after: 0 });
  await mock("mock.createNext", { line: "\u26a0 Skills could not be seeded. Run `held-bot update` to retry.", incomplete: true });
  await openNewBot(page);
  await page.getByTestId("addbot-template-pr-review").click();
  await page.getByTestId("addbot-name").fill("held-bot");
  await page.getByTestId("addbot-create").click();
  const done = page.getByTestId("addbot-done");
  await expect(done).toContainText("held-bot is made, but Hermes did not finish setting it up");
  await expect(page.getByTestId("addbot-notes")).toContainText("Skills could not be seeded");
  await expect(page.getByTestId("bot-held-bot")).toBeVisible();
  expect(await calls("chat.send")).toEqual([]);
  await page.getByTestId("addbot-close").click();
  await page.getByTestId("bot-held-bot").click({ button: "right" });
  await page.getByTestId("row-menu").getByRole("menuitem", { name: "Edit bot" }).click();
  await expect(page.getByTestId("bp-template")).toContainText("Bot template pr-review waits to be applied.");
});

test("Add a bot has a visible label and remains reachable at the minimum sidebar width", async ({ page }) => {
  await page.goto("/");
  const add = page.getByRole("button", { name: "Add a bot" });
  await expect(add.locator("span")).toBeVisible();
  await page.locator(".window").evaluate((el) => (el as HTMLElement).style.setProperty("--side-w", "204px"));
  await expect(add.locator("span")).toBeHidden();
  await expect(add).toBeInViewport({ ratio: 1 });
  expect(await page.locator(".side-top").evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
  await add.click();
  await expect(page.getByTestId("addbot-new")).toBeVisible();
});

test("clearing a sidebar search restores the list and keeps keyboard focus", async ({ page }) => {
  await openKami(page);
  const input = page.getByTestId("bot-search");
  await input.fill("unlikely-bot-name");
  await expect(page.getByTestId("bot-kami")).toHaveCount(0);
  await page.getByRole("button", { name: "Clear search" }).click();
  await expect(input).toHaveValue("");
  await expect(input).toBeFocused();
  await expect(page.getByTestId("bot-kami")).toBeVisible();
});

test("the first chat mounting leaves an active sidebar search alone", async ({ page }) => {
  let release: (() => void) | undefined;
  await page.routeWebSocket((url) => url.port === String(MOCK), (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((raw) => {
      if (JSON.parse(String(raw)).op === "bots.list" && !release) {
        release = () => server.send(raw);
        return;
      }
      server.send(raw);
    });
  });
  await page.goto("/");
  await expect.poll(() => !!release).toBe(true);
  const input = page.getByTestId("bot-search");
  await input.fill("kami");
  release!();
  await expect(page.getByTestId("composer")).toBeVisible();
  await expect(input).toHaveValue("kami");
  await expect(input).toBeFocused();
});
