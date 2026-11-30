// Add bot and New bot (plan B0-B5 and the owner's notes of 2026-11-30), against the mock bridge. B0: with 30 profiles
// outside the list in a 1280x600 window, the "On this computer" popover stays inside the window, its list scrolls inside
// it and SSH stays visible and works; a search narrows the list, same-prefix profiles fold into one group row, and OMH's
// own runtime profile is never listed. B1/B2: the sidebar `+` (and ⌘⇧N / Ctrl+Shift+N) opens New bot as a centred
// dialog with only picture, name, role and speech style (no Logins, no Connect); Create sends exactly one `bots.create`
// (name, and description only when set; never isolated_auth) and exactly one first message, and opens no terminal;
// "Create and make another" keeps role and style and picks the next face; a double click creates once. Screenshots
// dark and light at 1280x800 and 1024x700.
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
  await expect(page.getByTestId("addbot-new")).toBeVisible();
  if (tab === "here") {
    await page.getByTestId("addbot-tab-here").click();
    await expect(page.getByTestId("addbot-list")).toBeVisible();
  }
}

/** The ratio of two CSS colours' relative luminance (WCAG), computed in the page. */
async function contrast(page: Page, selector: string): Promise<number[]> {
  return page.evaluate((sel) => {
    const lum = (c: string) => {
      const m = c.match(/[\d.]+/g)!.map(Number);
      const [r, g, b] = m.slice(0, 3).map((v) => {
        const x = v / 255;
        return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const bgOf = (el: Element | null): string => {
      for (let e = el; e; e = e.parentElement) {
        const c = getComputedStyle(e).backgroundColor;
        if (c && !c.startsWith("rgba(")) return c;
      }
      return "rgb(255, 255, 255)";
    };
    return [...document.querySelectorAll(sel)].map((el) => {
      const a = lum(getComputedStyle(el).color);
      const b = lum(bgOf(el));
      const r = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
      return r;
    });
  }, selector);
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
    // a scrolled list starts a few px below a divider, never sliced hard under the search field
    const list0 = page.getByTestId("addbot-list");
    expect(await list0.evaluate((el) => parseFloat(getComputedStyle(el).paddingTop))).toBeGreaterThanOrEqual(4);
    expect(await list0.evaluate((el) => getComputedStyle(el).borderTopWidth)).toBe("1px");
    // helper text and the model labels reach 4.5:1 (the default scheme here; dark and light below)
    for (const r of await contrast(page, ".ab-pop .ab-s, .ab-pop .ab-h, .ab-pop .ab-hint")) expect(r).toBeGreaterThanOrEqual(4.5);
    // the last row of the list scrolls into view inside the popover, still inside the window
    const last = page.getByTestId("addbot-list").locator(".ab-row").last();
    await last.scrollIntoViewIfNeeded();
    await expect(last).toBeInViewport({ ratio: 1 });
    // the list holds more than it shows and scrolls by itself
    const list = page.getByTestId("addbot-list");
    const { scroll, client } = await list.evaluate((el) => ({ scroll: el.scrollHeight, client: el.clientHeight }));
    expect(scroll).toBeGreaterThan(client);
    mkdirSync(SHOTS, { recursive: true });
    await page.emulateMedia({ colorScheme: "dark" });
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    for (const r of await contrast(page, ".ab-pop .ab-s, .ab-pop .ab-h, .ab-pop .ab-hint")) expect(r).toBeGreaterThanOrEqual(4.5);
    await page.screenshot({ path: join(SHOTS, "addbot-30-popover-dark.png"), animations: "disabled" });
    await page.emulateMedia({ colorScheme: "light" });
    await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
    for (const r of await contrast(page, ".ab-pop .ab-s, .ab-pop .ab-h, .ab-pop .ab-hint")) expect(r).toBeGreaterThanOrEqual(4.5);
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

  test("New bot fits a 600px window too: its body scrolls and Create stays pinned on screen", async ({ page }) => {
    await openPopover(page, "new");
    const box = (await page.locator(".nb-dlg").boundingBox())!;
    expect(box.y).toBeGreaterThanOrEqual(24 - 1);
    expect(box.y + box.height).toBeLessThanOrEqual(600 - 24 + 1);
    await expect(page.getByTestId("addbot-create")).toBeInViewport({ ratio: 1 });
    await expect(page.getByTestId("addbot-tab-here")).toBeInViewport({ ratio: 1 });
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

test.describe("B1/B2: New bot first, one centred dialog", () => {
  test("the + opens the dialog; ⌘⇧N / Ctrl+Shift+N opens it too; 14 faces and an Upload tile; only picture, name, role, style", async ({ page }) => {
    await openPopover(page, "new");
    const dlg = page.locator(".nb-dlg");
    await expect(dlg).toHaveAttribute("role", "dialog");
    await expect(dlg).toHaveAttribute("aria-modal", "true");
    await expect(page.getByTestId("addbot-faces").locator(".nb-face")).toHaveCount(15);
    // Upload is a tile like the faces, with an icon and a name, not a bare glyph
    const up = page.getByTestId("addbot-upload");
    await expect(up).toHaveAttribute("aria-label", "Upload a picture");
    await expect(up).toHaveAttribute("title", "Upload a picture");
    await expect(up.locator("svg")).toHaveCount(1);
    const tile = await page.getByTestId("addbot-face-blob").boundingBox();
    const upBox = await up.boundingBox();
    expect(Math.round(upBox!.width)).toBe(Math.round(tile!.width));
    expect(Math.round(upBox!.height)).toBe(Math.round(tile!.height));
    // nothing but picture, name, role and speech style (owner, 2026-11-30): no Logins and no Connect row
    for (const gone of ["addbot-logins-shared", "addbot-logins-separate", "addbot-connect-none", "addbot-connect-slack"])
      await expect(page.getByTestId(gone), gone).toHaveCount(0);
    await expect(page.getByTestId("addbot-new").locator(".nb-sec")).toHaveText(["Picture", "Name", "Role", "Speech style"]);
    // the four style chips stay on one row
    const tops = await page.getByTestId("addbot-styles").locator(".nb-chip").evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().top)));
    expect(new Set(tops).size).toBe(1);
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

  test("a code chip followed by punctuation sits right against it, and the Logins wording says main bot", async ({ page }) => {
    await openPopover(page, "new");
    const hints = page.getByTestId("addbot-new").locator(".ab-hint");
    // the chip has no right padding, so `profile create`. reads as one word with its full stop
    const pad = await page.getByTestId("addbot-new").locator(".ab-hint code").first().evaluate((el) => getComputedStyle(el).paddingRight);
    expect(pad).toBe("0px");
    await expect(hints.filter({ hasText: "hermes profile create" })).toHaveText(/hermes profile create\. /);
    await expect(page.getByTestId("addbot-mirror")).toContainText("copies the main bot's API keys");
    await expect(page.getByTestId("addbot-new")).not.toContainText("main profile");
    for (const r of await contrast(page, ".nb-dlg .ab-hint, .nb-dlg .nb-sec")) expect(r).toBeGreaterThanOrEqual(4.5);
  });

  test("Create with role and style sends one create (no isolated_auth) and one message, opens no terminal; the face is saved", async ({ page }) => {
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
    await page.getByTestId("addbot-create").click();
    await expect(page.getByTestId("addbot-done")).toContainText("ops-bot is made and its chat is open; it writes down its role and style");
    await expect(page.getByTestId("addbot-reply-note")).toContainText("Where to reply");
    expect((await calls("bots.create")).map((c) => c.params)).toEqual([{ name: "ops-bot", description: "Watches deploys and `pages` me /usage" }]);
    await expect.poll(firstSends).toEqual([
      [
        "ops-bot",
        'Your role: "Watches deploys and `pages` me /usage". Speak in this style: plain and polite (formal polite speech when you ' +
          "write Korean). Write both into your SOUL.md with your own tools, then greet me and ask what to work on first.",
      ],
    ]);
    // the picked face differs from the name's own: written once through the bot's picture path, as a PNG
    const pics = await calls("bots.set_avatar");
    expect(pics.map((c) => c.params.bot)).toEqual(["ops-bot"]);
    expect(String(pics[0].params.data)).toMatch(/^data:image\/png;base64,/);
    // no terminal after create: connecting lives on the bot's page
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

  test("Create and make another keeps role and style, clears the name and picks the next face", async ({ page }) => {
    await openPopover(page, "new");
    await page.getByTestId("addbot-name").fill("help-1");
    await page.getByTestId("addbot-role").fill("Answers support mail");
    await page.getByTestId("addbot-style-casual").click();
    const faceBefore = await page.getByTestId("addbot-faces").locator(".nb-face.on").getAttribute("data-testid");
    await page.getByTestId("addbot-create-another").click();
    await expect(page.getByTestId("addbot-made")).toContainText("help-1 is made");
    await expect(page.getByTestId("addbot-name")).toHaveValue("");
    await expect(page.getByTestId("addbot-name")).toBeFocused();
    await expect(page.getByTestId("addbot-role")).toHaveValue("Answers support mail");
    await expect(page.getByTestId("addbot-style-casual")).toHaveAttribute("aria-checked", "true");
    const faceAfter = await page.getByTestId("addbot-faces").locator(".nb-face.on").getAttribute("data-testid");
    expect(faceAfter).not.toBe(faceBefore);
    await expect(page.getByTestId("bot-help-1")).toBeVisible();
    await page.getByTestId("addbot-name").fill("help-2");
    await page.getByTestId("addbot-create").click();
    await expect(page.getByTestId("addbot-done")).toBeVisible();
    expect((await calls("bots.create")).map((c) => c.params)).toEqual([
      { name: "help-1", description: "Answers support mail" },
      { name: "help-2", description: "Answers support mail" },
    ]);
    expect((await firstSends()).map(([b]) => b)).toEqual(["help-1", "help-2"]);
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

  for (const size of [
    { width: 1280, height: 800 },
    { width: 1024, height: 700 },
  ]) {
    for (const scheme of ["dark", "light"] as const) {
      test(`screenshot: the New bot dialog, ${scheme}, ${size.width}x${size.height}`, async ({ page }) => {
        await page.setViewportSize(size);
        await page.emulateMedia({ colorScheme: scheme });
        await openPopover(page, "new");
        await page.getByTestId("addbot-name").fill("ops-bot");
        await page.getByTestId("addbot-role").fill("Watches deploys and pages me");
        await page.getByTestId("addbot-style-polite").click();
        await page.getByTestId("addbot-face-cloud").click();
        await page.locator("#nb-dlg-t").click();
        // centred, min(760px, 100vw - 48px) wide, inside the window, Create on screen
        const box = (await page.locator(".nb-dlg").boundingBox())!;
        expect(Math.round(box.width)).toBe(Math.min(760, size.width - 48));
        expect(Math.abs(box.x + box.width / 2 - size.width / 2)).toBeLessThanOrEqual(1);
        expect(box.y + box.height).toBeLessThanOrEqual(size.height - 24 + 1);
        await expect(page.getByTestId("addbot-create")).toBeInViewport({ ratio: 1 });
        // the picture column on the left, the fields on the right
        const pic = (await page.locator(".nb-pic").boundingBox())!;
        const fields = (await page.locator(".nb-fields").boundingBox())!;
        expect(pic.x + pic.width).toBeLessThan(fields.x);
        mkdirSync(SHOTS, { recursive: true });
        await page.screenshot({ path: join(SHOTS, `addbot-new-${scheme}-${size.width}x${size.height}.png`), animations: "disabled" });
      });
    }
  }
});
