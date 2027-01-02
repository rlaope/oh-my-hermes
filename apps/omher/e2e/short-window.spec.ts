// A short window: every part of the sidebar (BOTS, ROOMS, TERMINALS, the footer) keeps its own place and each row can be
// scrolled to and pressed, on a phone and in a desktop window down to its least height (520px); the Room settings
// popover ends inside the window with Save in reach.
import { expect, test, type Page } from "@playwright/test";
import { mockReply, mockPort } from "./bridge-client";

const mock = mockReply(mockPort(), "x1", "checked-ack");

async function rooms(n: number) {
  for (let i = 0; i < n; i++) await mock("mock.roomSeed", { room_id: `room-short-${i}`, name: `Room ${i + 1}` });
}

/** 12 more bots, listed in the sidebar under the mock's own. */
async function bots(page: Page) {
  await mock("mock.manyBots", { n: 12 });
  const names = ["kami", "friren", ...Array.from({ length: 12 }, (_, i) => `bot${String(i + 1).padStart(2, "0")}`)];
  await page.addInitScript((r) => localStorage.setItem("omher.roster", JSON.stringify(r)), names);
}

test.beforeEach(async () => mock("mock.reset"));

/** The parts of the sidebar, top to bottom, as drawn: a part's heading counts even where its box is shorter. */
const parts = (page: Page) =>
  page.evaluate(() => {
    const box = (sel: string, head = "") => {
      const e = document.querySelector(sel)!;
      const b = e.getBoundingClientRect();
      const h = head ? e.querySelector(head)!.getBoundingClientRect().bottom : 0;
      return { top: b.top, bottom: Math.max(b.bottom, h) };
    };
    return {
      list: [box('[data-testid="side-bots"]', ".side-sh"), box('[data-testid="side-rooms"]', ".side-sh"), box('[data-testid="side-sessions"]', ".side-sh")],
      foot: box(".side-foot"),
      win: innerHeight,
    };
  });

/** What is wrong with the sidebar now: parts drawn over each other, or a footer outside the window ([]: nothing). */
async function wrong(page: Page): Promise<string[]> {
  const p = await parts(page);
  const column = (await page.getByTestId("side-scroll").count()) > 0;
  const names = ["bots", "rooms", "terminals", "footer"];
  // in one scrolled column the sections go under the footer
  const all = column ? p.list : [...p.list, p.foot];
  const out = all.slice(1).flatMap((b, i) => (b.top < all[i]!.bottom - 0.5 ? [`${names[i + 1]} over ${names[i]}`] : []));
  if (p.foot.bottom > p.win + 0.5) out.push("footer outside");
  return out;
}

/** Presses land on each of these after a scroll to it. */
async function press(page: Page, ids: string[]) {
  for (const id of ids) {
    const row = page.getByTestId(id);
    await row.scrollIntoViewIfNeeded();
    await row.click({ trial: true, timeout: 2000 });
  }
}

test.describe("a short phone", () => {
  test.use({ viewport: { width: 375, height: 667 }, hasTouch: true, isMobile: true });

  for (const many of [false, true])
    test(`the drawer scrolls through BOTS, ROOMS and TERMINALS${many ? " with many bots, threads and rooms" : ""}`, async ({ page }) => {
      await rooms(many ? 9 : 1);
      if (many) await bots(page);
      if (many) await mock("mock.threads", { bot: "kami", threads: Array.from({ length: 6 }, (_, i) => ({ title: `Thread ${i + 1}`, ago: i * 600 })) });
      await page.goto("/");
      await page.getByTestId("menu").tap();
      await expect(page.getByTestId("side-room-room-short-0")).toBeVisible();
      await expect.poll(() => wrong(page)).toEqual([]);
      await press(page, ["bot-kami", "bot-friren", "side-rooms-toggle", "side-room-room-short-0", `side-room-room-short-${many ? 8 : 0}`, "session-start"]);
      // the column scrolls, not the Rooms list in it
      expect(await page.locator(".side-rooms-list").evaluate((e) => e.scrollHeight - e.clientHeight)).toBe(0);
      await page.getByTestId("side-room-room-short-0").tap();
      await expect(page.getByTestId("room-settings-btn")).toHaveCount(1);
    });
});

// wider than the drawer's 699px (all but 667x375), so the sidebar stands beside the chat, too low for a region each
test.describe("a phone held sideways", () => {
  test.use({ hasTouch: true, isMobile: true });

  for (const [width, height] of [[844, 390], [932, 430], [667, 375]] as const)
    for (const many of [false, true])
      test(`${width}x${height}: bots, rooms, New terminal and the footer take a tap${many ? " with full lists" : ""}`, async ({ page }) => {
        await page.setViewportSize({ width, height });
        if (many) {
          await bots(page);
          await mock("mock.threads", { bot: "kami", threads: Array.from({ length: 6 }, (_, i) => ({ title: `Thread ${i + 1}`, ago: i * 600 })) });
        }
        await rooms(many ? 9 : 1);
        const last = `side-room-room-short-${many ? 8 : 0}`;
        const menu = async () => {
          if (width < 700) await page.getByTestId("menu").tap();
        };
        await page.goto("/");
        await menu();
        await expect(page.getByTestId(last)).toBeAttached();
        if (many) await expect(page.getByTestId("bot-bot12")).toBeAttached();
        await expect.poll(() => wrong(page)).toEqual([]);
        await press(page, ["bot-kami", "bot-friren", "side-rooms-toggle", "side-room-room-short-0", last, "session-start", "nav-settings", ...(many ? ["bot-bot12"] : [])]);
        await page.getByTestId("bot-friren").tap();
        await expect(page.getByTestId("bot-friren")).toHaveAttribute("aria-current", /.+/);
        await menu();
        await page.getByTestId(last).tap();
        await expect(page.getByTestId("room-settings-btn")).toHaveCount(1);
        await menu();
        await page.getByTestId("session-start").tap();
        await expect(page.getByTestId("session-menu")).toBeVisible();
      });
});

for (const [name, width, height] of [["a phone held sideways", 844, 390], ["the phone's drawer", 375, 667]] as const)
  test.describe(name, () => {
    test.use({ hasTouch: true, isMobile: true, viewport: { width, height } });

    test("a search shows its first match, also from further down the column", async ({ page }) => {
      await bots(page);
      await rooms(9);
      await page.goto("/");
      if (width < 700) await page.getByTestId("menu").tap();
      await expect(page.getByTestId("bot-bot12")).toBeAttached();
      const column = page.getByTestId("side-scroll");
      const down = () => column.evaluate((e) => (e.scrollTop = e.scrollHeight));
      const top = () => column.evaluate((e) => e.scrollTop);
      expect(await down()).toBeGreaterThan(0);
      const search = page.getByTestId("bot-search");
      await search.fill("bot1");
      await expect(page.getByTestId("bot-kami")).toHaveCount(0);
      await expect.poll(top).toBe(0);
      await expect(page.getByTestId("bot-bot10")).toBeInViewport({ ratio: 1 });
      // the next letter too, and the whole list again
      await down();
      await search.fill("bot");
      await expect(page.getByTestId("bot-bot01")).toBeInViewport({ ratio: 1 });
      await down();
      await search.fill("");
      await expect(page.getByTestId("bot-kami")).toBeInViewport({ ratio: 1 });
    });
  });

test("a window made tall again has its regions and the dock back", async ({ page }) => {
  await bots(page);
  await rooms(1);
  await page.setViewportSize({ width: 1180, height: 390 });
  await page.goto("/");
  await expect(page.getByTestId("side-scroll")).toBeVisible();
  await page.setViewportSize({ width: 1180, height: 820 });
  await expect(page.getByTestId("side-scroll")).toHaveCount(0);
  await expect.poll(() => wrong(page)).toEqual([]);
  await page.locator('[data-testid="side-bots"] > .bot-list').evaluate((e) => (e.scrollTop = 200));
  await expect(page.getByTestId("dock")).toBeVisible();
});

test.describe("a short desktop window", () => {
  test("Swarm is a row under Tasks, and folds beside it with nothing overlapping at any sidebar width", async ({ page }) => {
    await bots(page);
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.goto("/");
    const swarm = page.getByTestId("nav-swarm");
    const tasks = page.getByTestId("tasks-bar");
    await expect(swarm.locator(".side-swarm-label")).toBeVisible();
    expect((await swarm.boundingBox())!.y).toBeGreaterThan((await tasks.boundingBox())!.y + 20);
    await page.setViewportSize({ width: 1280, height: 520 });
    for (const width of [248, 204]) {
      await page.locator(".side").evaluate((el, w) => { el.style.width = `${w}px`; }, width);
      await expect.poll(() => page.evaluate(() => {
        const row = document.querySelector(".side-nav")!;
        const name = row.querySelector(".tk-bar-main > span")!.getBoundingClientRect();
        const icons = [...row.querySelectorAll(".tk-bar-ic, .side-swarm")].map((e) => e.getBoundingClientRect()).filter((r) => r.width);
        const side = document.querySelector(".side")!.getBoundingClientRect();
        return { clear: name.width > 20 && name.right <= icons[0].left + 1, apart: icons.every((r, i) => !i || r.left >= icons[i - 1].right - 1),
          inside: icons.at(-1)!.right <= side.right, height: row.getBoundingClientRect().height < 50 };
      }), { message: `${width}px` }).toEqual({ clear: true, apart: true, inside: true, height: true });
      // every source stays at the default width; only the narrowest sidebar drops the last two
      await expect(tasks.locator(".tk-bar-ic:visible")).toHaveCount((await tasks.locator(".tk-bar-ic").count()) - (width === 204 ? 2 : 0));
    }
    await expect(swarm).toHaveAccessibleName("OMH Swarm");
    await swarm.click();
    await expect(swarm).toHaveAttribute("aria-current", "page");
  });

  for (const kept of [null, "0.7"])
    test(`every part keeps its place from 700 to 520px, the split ${kept ? "dragged" : "automatic"}`, async ({ page }) => {
      await bots(page);
      await mock("mock.threads", { bot: "kami", threads: Array.from({ length: 6 }, (_, i) => ({ title: `Thread ${i + 1}`, ago: i * 600 })) });
      await rooms(9);
      await page.addInitScript((v) => (v ? localStorage.setItem("omher.side.split", v) : localStorage.removeItem("omher.side.split")), kept);
      await page.setViewportSize({ width: 1280, height: 900 });
      await page.goto("/");
      await expect(page.getByTestId("side-room-room-short-0")).toBeVisible();
      for (const height of [700, 640, 600, 560, 520]) {
        await page.setViewportSize({ width: 1280, height });
        await expect.poll(() => wrong(page), { message: `${height}px` }).toEqual([]);
        await press(page, ["side-rooms-toggle", "side-room-room-short-0", "side-room-room-short-8", "session-start"]);
      }
      // the window made short while another tab was shown: the three parts are drawn anew
      await page.setViewportSize({ width: 1280, height: 900 });
      await page.getByTestId("sidebar-mode-spaces").click();
      await expect(page.getByTestId("side-sessions")).toHaveCount(0);
      await page.setViewportSize({ width: 1280, height: 520 });
      await page.getByTestId("sidebar-mode-all").click();
      await expect(page.getByTestId("side-room-room-short-0")).toBeVisible();
      await expect.poll(() => wrong(page)).toEqual([]);
      // a line more above the lists, and a search, which sizes them by CSS alone
      await mock("mock.ask", { bot: "kami", kind: "clarify" });
      await expect(page.getByTestId("needs-strip")).toBeVisible();
      await expect.poll(() => wrong(page)).toEqual([]);
      await page.locator(".side .search input").fill("o");
      await expect.poll(() => wrong(page)).toEqual([]);
    });

  test("the split keeps its saved share where there is no room to move it", async ({ page }) => {
    await bots(page);
    await rooms(9);
    await page.addInitScript(() => localStorage.setItem("omher.side.split", "0.7"));
    await page.setViewportSize({ width: 1280, height: 520 });
    await page.goto("/");
    await expect(page.getByTestId("side-room-room-short-0")).toBeVisible();
    await expect.poll(() => wrong(page)).toEqual([]);
    const saved = () => page.evaluate(() => localStorage.getItem("omher.side.split"));
    const split = page.getByTestId("side-split");
    await split.press("ArrowDown");
    expect(await saved()).toBe("0.7");
    const at = (await split.boundingBox())!;
    await page.mouse.move(at.x + 40, at.y + 5);
    await page.mouse.down();
    await page.mouse.move(at.x + 40, at.y + 30, { steps: 3 });
    await page.mouse.up();
    expect(await saved()).toBe("0.7");
  });

  test("short lists in a tall window still take a split", async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem("omher.roster", JSON.stringify(["friren"])));
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.goto("/");
    await expect(page.getByTestId("bot-friren")).toBeVisible();
    const height = (id: string) => page.getByTestId(id).evaluate((e) => e.getBoundingClientRect().height);
    // both regions together are lower than their two minimums, with far more room under them
    expect((await height("side-bots")) + (await height("side-sessions"))).toBeLessThan(240);
    const at = (await page.getByTestId("side-split").boundingBox())!;
    await page.mouse.move(at.x + 40, at.y + 5);
    await page.mouse.down();
    await page.mouse.move(at.x + 40, at.y + 155, { steps: 5 });
    await page.mouse.up();
    await expect(page.getByTestId("side-split")).toHaveAttribute("data-mode", "set");
    expect(await page.evaluate(() => localStorage.getItem("omher.side.split"))).not.toBeNull();
    expect(await height("side-bots")).toBeGreaterThan(200);
    expect(await height("side-sessions")).toBeGreaterThan(200);
  });

  test("Room settings ends inside the window and scrolls to Save", async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await rooms(1);
    await page.setViewportSize({ width: 1280, height: 600 });
    await page.goto("/");
    for (const id of ["side-room-room-short-0", "room-settings-btn"]) await page.getByTestId(id).click();
    const pop = page.getByTestId("room-settings-pop");
    for (const height of [600, 520]) {
      await page.setViewportSize({ width: 1280, height });
      const box = (await pop.boundingBox())!;
      expect(box.y + box.height).toBeLessThanOrEqual(height - 8);
      await pop.evaluate((e) => (e.scrollTop = e.scrollHeight));
      const save = (await page.getByTestId("room-settings-save").boundingBox())!;
      expect(save.y + save.height).toBeLessThanOrEqual(box.y + box.height);
    }
    // a taller window shows the whole form, nothing to scroll
    await page.setViewportSize({ width: 1280, height: 820 });
    expect(await pop.evaluate((e) => e.scrollHeight - e.clientHeight)).toBe(0);
  });
});
