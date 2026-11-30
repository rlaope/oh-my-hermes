// Add bot and New bot (plan B0-B5), against the mock bridge. B0: with 30 profiles outside the list in a 1280x600
// window, the popover stays inside the window, its list scrolls inside it and SSH stays visible and works; a search
// narrows the list, same-prefix profiles fold into one group row, and OMH's own runtime profile is never listed.
// B1/B2: the sidebar `+` (and ⌘⇧N / Ctrl+Shift+N) opens New first, one screen; Create with a role, a style and no
// connect sends exactly one `bots.create` (name, description, isolated_auth only when set) and exactly one first
// message; "Create and make another" keeps role, style, connect and logins and picks the next face; a double click
// creates once; Connect opens the stand-in terminal once with the bot's id. Screenshots dark and light.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
// Screenshots stay out of the repo (OMHER_SHOTS_DIR, else Playwright's ignored test-results).
const SHOTS = process.env.OMHER_SHOTS_DIR || "test-results/addbot-create-shots";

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

// a real machine's scratch profiles (00-spec: h2h5-{dsv4,glm,h55,kimi,o55,s55,sol62}-{omn,van}, rfaon, rfaoff) plus
// fourteen more, 30 in all, none of them in the sidebar list
const H2H5 = ["dsv4", "glm", "h55", "kimi", "o55", "s55", "sol62"].flatMap((m) => [`h2h5-${m}-omn`, `h2h5-${m}-van`]);
const THIRTY = [...H2H5, "rfaon", "rfaoff", ...Array.from({ length: 14 }, (_, i) => `scratch${String(i + 1).padStart(2, "0")}`)];

async function openPopover(page: Page, tab: "new" | "here" = "here") {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await page.getByRole("button", { name: "Add a bot" }).click();
  await expect(page.getByTestId("addbot")).toBeVisible();
  if (tab === "here") await page.getByTestId("addbot-tab-here").click();
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test.describe("B0: the Add-bot popover fits the window", () => {
  test.use({ viewport: { width: 1280, height: 600 } });

  test("30 profiles: the popover stays in the window, the list scrolls inside it, and SSH is visible and works", async ({ page }) => {
    expect(THIRTY).toHaveLength(30);
    await mock("mock.manyBots", { names: THIRTY });
    // omh-tui is a profile here but not in the list: it must not be offered
    await page.addInitScript(() => localStorage.setItem("omher.roster", JSON.stringify(["kami", "friren", "default"])));
    await openPopover(page);
    const pop = page.locator(".ui-pop.ab-pop");
    const box = (await pop.boundingBox())!;
    expect(box.y + box.height).toBeLessThanOrEqual(600);
    await expect(page.getByTestId("addbot-omh-tui")).toHaveCount(0);
    const ssh = page.getByTestId("addbot-ssh");
    await expect(ssh).toBeInViewport({ ratio: 1 });
    await expect(page.getByTestId("addbot-new-open")).toBeInViewport({ ratio: 1 });
    // the last row of the list scrolls into view inside the popover, still inside the window
    const last = page.getByTestId("addbot-list").locator(".ab-row").last();
    await last.scrollIntoViewIfNeeded();
    await expect(last).toBeInViewport({ ratio: 1 });
    // the list holds more than it shows and scrolls by itself
    const list = page.getByTestId("addbot-list");
    const { scroll, client } = await list.evaluate((el) => ({ scroll: el.scrollHeight, client: el.clientHeight }));
    expect(scroll).toBeGreaterThan(client);
    mkdirSync(SHOTS, { recursive: true });
    await page.screenshot({ path: join(SHOTS, "addbot-30-popover-dark.png"), animations: "disabled" });
    await page.emulateMedia({ colorScheme: "light" });
    await page.screenshot({ path: join(SHOTS, "addbot-30-popover-light.png"), animations: "disabled" });
    await ssh.click();
    await expect(page.getByTestId("peer-card")).toBeVisible();
  });

  test("a search narrows the list; same-prefix profiles fold into one group that opens and closes", async ({ page }) => {
    await mock("mock.manyBots", { names: THIRTY });
    await openPopover(page);
    // fourteen h2h5-* profiles are one row, closed
    const group = page.getByTestId("addbot-group-h2h5");
    await expect(group).toHaveText(/h2h5 · 14/);
    await expect(group).toHaveAttribute("aria-expanded", "false");
    await expect(page.getByTestId("addbot-h2h5-glm-omn")).toHaveCount(0);
    await group.click();
    await expect(group).toHaveAttribute("aria-expanded", "true");
    await expect(page.getByTestId("addbot-h2h5-glm-omn")).toBeVisible();
    await expect(page.getByTestId("addbot-h2h5-sol62-van")).toBeAttached();
    await group.click();
    await expect(page.getByTestId("addbot-h2h5-glm-omn")).toHaveCount(0);
    // rfaon and rfaoff have no dash: two plain rows
    await expect(page.getByTestId("addbot-rfaon")).toBeAttached();
    const search = page.getByTestId("addbot-search");
    await search.fill("kimi");
    await expect(page.getByTestId("addbot-list").locator(".ab-row")).toHaveCount(2);
    await expect(page.getByTestId("addbot-h2h5-kimi-omn")).toBeVisible();
    await search.fill("rfa omn");
    await expect(page.getByTestId("addbot-list").locator(".ab-row")).toHaveCount(0);
    await search.fill("rfa off");
    await expect(page.getByTestId("addbot-list").locator(".ab-row")).toHaveCount(1);
    await search.fill("zzz");
    await expect(page.getByTestId("addbot-nomatch")).toBeVisible();
    await search.fill("");
    await expect(page.getByTestId("addbot-group-h2h5")).toBeVisible();
    // Add from a group row brings that bot in
    await page.getByTestId("addbot-group-h2h5").click();
    await page.getByTestId("addbot-h2h5-glm-van").getByRole("button", { name: "Add" }).click();
    await expect(page.getByTestId("bot-h2h5-glm-van")).toHaveAttribute("aria-current", "true");
  });

  test("the New screen fits a 600px window too: its body scrolls and Create stays on screen", async ({ page }) => {
    await openPopover(page, "new");
    const box = (await page.locator(".ui-pop.ab-pop").boundingBox())!;
    expect(box.y + box.height).toBeLessThanOrEqual(600);
    await expect(page.getByTestId("addbot-create")).toBeInViewport({ ratio: 1 });
    await expect(page.getByTestId("addbot-new-open")).toBeInViewport({ ratio: 1 });
  });

  test("a short list has no search field", async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem("omher.roster", JSON.stringify(["kami"])));
    await openPopover(page);
    await expect(page.getByTestId("addbot-friren")).toBeVisible();
    await expect(page.getByTestId("addbot-omh-tui")).toHaveCount(0);
    await expect(page.getByTestId("addbot-search")).toHaveCount(0);
  });
});

const firstSends = async () => (await calls("chat.send")).map((c) => [c.params.bot, c.params.text]);

test.describe("B1/B2: New bot first, one screen", () => {
  test("the + opens New first; ⌘⇧N / Ctrl+Shift+N opens it too; 14 faces and Upload are offered", async ({ page }) => {
    await openPopover(page, "new");
    await expect(page.getByTestId("addbot-new-open")).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("addbot-new")).toBeVisible();
    await expect(page.getByTestId("addbot-faces").locator(".nb-face")).toHaveCount(15);
    await expect(page.getByTestId("addbot-upload")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("addbot")).toHaveCount(0);
    await page.locator("body").click({ position: { x: 700, y: 400 } });
    await page.keyboard.press(process.platform === "darwin" ? "Meta+Shift+N" : "Control+Shift+N");
    await expect(page.getByTestId("addbot-new")).toBeVisible();
    // the name shows the Hermes id it gets and checks Hermes' rule live
    await page.getByTestId("addbot-name").fill("  Ops-Bot ");
    await expect(page.getByTestId("addbot-id").locator("code")).toHaveText("ops-bot");
    await page.getByTestId("addbot-name").fill("root");
    await expect(page.getByTestId("addbot-name-error")).toContainText("root is a name Hermes keeps for itself.");
    await expect(page.getByTestId("addbot-create")).toBeDisabled();
    // a role that would read as a flag is refused before anything is sent
    await page.getByTestId("addbot-name").fill("ops-bot");
    await page.getByTestId("addbot-role").fill("--clone-channels");
    await expect(page.getByTestId("addbot-role-error")).toContainText("cannot start with -");
    await expect(page.getByTestId("addbot-create")).toBeDisabled();
    expect(await calls("bots.create")).toEqual([]);
  });

  test("Create with role, style and no connect sends one create and one message; the picked face is saved", async ({ page }) => {
    await page.addInitScript(() => {
      (window as any).__gw = [];
      (window as any).__omherGatewaySetupHost = { open: async (bot: string) => void (window as any).__gw.push(bot) };
    });
    await openPopover(page, "new");
    await page.getByTestId("addbot-name").fill("ops-bot");
    // ops-bot's own face (the name hash over the fourteen) is kitty: the grid shows it picked
    await expect(page.getByTestId("addbot-face-kitty")).toHaveAttribute("aria-checked", "true");
    await page.getByTestId("addbot-face-pudding").click();
    await page.getByTestId("addbot-role").fill("Watches deploys\nand `pages` me /usage");
    await page.getByTestId("addbot-style-polite").click();
    await page.getByTestId("addbot-logins-separate").click();
    await expect(page.getByTestId("addbot-mirror")).toContainText("--isolated-auth");
    await page.getByTestId("addbot-create").click();
    await expect(page.getByTestId("addbot-done")).toContainText("ops-bot is made and its chat is open; it writes down its role and style");
    expect((await calls("bots.create")).map((c) => c.params)).toEqual([
      { name: "ops-bot", description: "Watches deploys and `pages` me /usage", isolated_auth: true },
    ]);
    await expect.poll(firstSends).toEqual([
      [
        "ops-bot",
        'Your role: "Watches deploys and `pages` me /usage". Speak in this style: plain and polite (formal polite speech when you ' +
          "write Korean). Write both into your SOUL.md with your own tools, then greet me and ask what to work on first.",
      ],
    ]);
    // the picked face differs from the name's own: written once through the bot's picture path, as a PNG; picking the
    // name's own face writes nothing (the next test)
    const pics = await calls("bots.set_avatar");
    expect(pics.map((c) => c.params.bot)).toEqual(["ops-bot"]);
    expect(String(pics[0].params.data)).toMatch(/^data:image\/png;base64,/);
    // connect none: no terminal
    expect(await page.evaluate(() => (window as any).__gw)).toEqual([]);
    await expect(page.getByTestId("bot-ops-bot")).toHaveAttribute("aria-current", "true");
  });

  test("no face picked, no role, no style: one create with the name only, no picture, no message", async ({ page }) => {
    await openPopover(page, "new");
    await page.getByTestId("addbot-name").fill("plain-bot");
    // picking the face the name gets anyway (dumpling) is no picture to write
    await page.getByTestId("addbot-face-dumpling").click();
    await page.getByTestId("addbot-name").press("Enter");
    await expect(page.getByTestId("addbot-done")).toContainText("plain-bot is made and its chat is open.");
    expect((await calls("bots.create")).map((c) => c.params)).toEqual([{ name: "plain-bot" }]);
    expect(await calls("bots.set_avatar")).toEqual([]);
    expect(await calls("chat.send")).toEqual([]);
  });

  test("a template chip and a role: the apply line leads the one message", async ({ page }) => {
    await mock("mock.skills", { add: [{ name: "omh-bot-template", description: "Apply one OMH bot template." }], after: 0 });
    await openPopover(page, "new");
    await page.getByTestId("addbot-template-pr-review").click();
    await expect(page.getByTestId("addbot-template-sub")).toContainText("Schedules, each created paused: 1");
    await page.getByTestId("addbot-name").fill("rev-bot");
    await page.getByTestId("addbot-role").fill("Reviews my PRs");
    await page.getByTestId("addbot-style-own").click();
    await page.getByTestId("addbot-style-text").fill("dry, one line answers");
    await page.getByTestId("addbot-create").click();
    await expect(page.getByTestId("addbot-done")).toBeVisible();
    expect((await calls("bots.create")).map((c) => c.params)).toEqual([{ name: "rev-bot", description: "Reviews my PRs" }]);
    await expect.poll(firstSends).toEqual([
      [
        "rev-bot",
        "/omh-bot-template Apply the bot template `pr-review` to this bot. Your role: \"Reviews my PRs\". Speak in this style: " +
          '"dry, one line answers". Write both into your SOUL.md with your own tools, then greet me and ask what to work on first.',
      ],
    ]);
  });

  test("Create and make another keeps role, style, connect and logins, clears the name and picks the next face", async ({ page }) => {
    await page.addInitScript(() => {
      (window as any).__gw = [];
      (window as any).__omherGatewaySetupHost = { open: async (bot: string) => void (window as any).__gw.push(bot) };
    });
    await openPopover(page, "new");
    await page.getByTestId("addbot-name").fill("help-1");
    await page.getByTestId("addbot-role").fill("Answers support mail");
    await page.getByTestId("addbot-style-casual").click();
    await page.getByTestId("addbot-connect-slack").click();
    await page.getByTestId("addbot-logins-separate").click();
    const faceBefore = await page.getByTestId("addbot-faces").locator(".nb-face.on").getAttribute("data-testid");
    await page.getByTestId("addbot-create-another").click();
    await expect(page.getByTestId("addbot-made")).toContainText("help-1 is made");
    await expect(page.getByTestId("addbot-name")).toHaveValue("");
    await expect(page.getByTestId("addbot-name")).toBeFocused();
    await expect(page.getByTestId("addbot-role")).toHaveValue("Answers support mail");
    await expect(page.getByTestId("addbot-style-casual")).toHaveAttribute("aria-checked", "true");
    await expect(page.getByTestId("addbot-connect-slack")).toHaveAttribute("aria-checked", "true");
    await expect(page.getByTestId("addbot-logins-separate")).toHaveAttribute("aria-checked", "true");
    const faceAfter = await page.getByTestId("addbot-faces").locator(".nb-face.on").getAttribute("data-testid");
    expect(faceAfter).not.toBe(faceBefore);
    // the bot joined the list without leaving the screen; its connect terminal opened once, for it alone
    await expect(page.getByTestId("bot-help-1")).toBeVisible();
    expect(await page.evaluate(() => (window as any).__gw)).toEqual(["help-1"]);
    await page.getByTestId("addbot-name").fill("help-2");
    await page.getByTestId("addbot-create").click();
    await expect(page.getByTestId("addbot-done")).toBeVisible();
    await expect(page.getByTestId("addbot-connect-note")).toContainText("Pick Slack there");
    expect((await calls("bots.create")).map((c) => c.params)).toEqual([
      { name: "help-1", description: "Answers support mail", isolated_auth: true },
      { name: "help-2", description: "Answers support mail", isolated_auth: true },
    ]);
    expect((await firstSends()).map(([b]) => b)).toEqual(["help-1", "help-2"]);
    expect(await page.evaluate(() => (window as any).__gw)).toEqual(["help-1", "help-2"]);
  });

  test("a double click and two Enters create once", async ({ page }) => {
    await openPopover(page, "new");
    await page.getByTestId("addbot-name").fill("once-bot");
    await page.getByTestId("addbot-role").fill("Only once");
    await page.getByTestId("addbot-create").dblclick();
    await expect(page.getByTestId("addbot-done")).toBeVisible();
    expect((await calls("bots.create")).length).toBe(1);
    await expect.poll(async () => (await calls("chat.send")).length).toBe(1);
    await page.getByTestId("addbot-close").click();
    await page.getByRole("button", { name: "Add a bot" }).click();
    const name = page.getByTestId("addbot-name");
    await name.fill("twice-bot");
    await name.press("Enter");
    await name.press("Enter").catch(() => undefined);
    await expect(page.getByTestId("addbot-done")).toBeVisible();
    expect((await calls("bots.create")).filter((c) => c.params.name === "twice-bot").length).toBe(1);
  });

  test("connect without a desktop terminal shows the one command to run", async ({ page }) => {
    await openPopover(page, "new");
    await page.getByTestId("addbot-name").fill("tg-bot");
    await page.getByTestId("addbot-connect-telegram").click();
    await page.getByTestId("addbot-create").click();
    await expect(page.getByTestId("addbot-connect-note").locator("code")).toHaveText("hermes -p tg-bot gateway setup");
  });

  for (const scheme of ["dark", "light"] as const) {
    test(`screenshot: the New bot screen, ${scheme}`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await openPopover(page, "new");
      await page.getByTestId("addbot-name").fill("ops-bot");
      await page.getByTestId("addbot-role").fill("Watches deploys and pages me");
      await page.getByTestId("addbot-style-polite").click();
      await page.getByTestId("addbot-connect-slack").click();
      await page.getByTestId("addbot-face-cloud").click();
      await page.getByTestId("addbot-new").locator(".nb-sec").first().click();
      mkdirSync(SHOTS, { recursive: true });
      await page.screenshot({ path: join(SHOTS, `addbot-new-${scheme}.png`), animations: "disabled" });
    });
  }
});
