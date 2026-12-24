// A short window: every part of the sidebar (BOTS, ROOMS, TERMINALS, the footer) keeps its own place and each row can be
// scrolled to and pressed, on a phone and in a desktop window down to its least height (520px); the Room settings
// popover ends inside the window with Save in reach.
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

async function mock(op: string, params: Record<string, unknown> = {}): Promise<void> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<{ ok: boolean }>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "x1") res(msg);
    };
    ws.send(JSON.stringify({ id: "x1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
}

async function rooms(n: number) {
  for (let i = 0; i < n; i++) await mock("mock.roomSeed", { room_id: `room-short-${i}`, name: `Room ${i + 1}` });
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
  const phone = (await page.getByTestId("side-scroll").count()) > 0;
  const names = ["bots", "rooms", "terminals", "footer"];
  // the phone's sections scroll under the footer
  const all = phone ? p.list : [...p.list, p.foot];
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
      if (many) await mock("mock.threads", { bot: "kami", threads: Array.from({ length: 6 }, (_, i) => ({ title: `Thread ${i + 1}`, ago: i * 600 })) });
      await page.goto("/");
      await page.getByTestId("menu").tap();
      await expect(page.getByTestId("side-room-room-short-0")).toBeVisible();
      await expect.poll(() => wrong(page)).toEqual([]);
      await press(page, ["bot-kami", "bot-friren", "side-rooms-toggle", "side-room-room-short-0", "session-start"]);
      await page.getByTestId("side-room-room-short-0").tap();
      await expect(page.getByTestId("room-settings-btn")).toHaveCount(1);
    });
});

test.describe("a short desktop window", () => {
  for (const kept of [null, "0.7"])
    test(`every part keeps its place from 700 to 520px, the split ${kept ? "dragged" : "automatic"}`, async ({ page }) => {
      await mock("mock.manyBots", { n: 12 });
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

  test("Room settings ends inside the window and scrolls to Save", async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await rooms(1);
    await page.setViewportSize({ width: 1280, height: 600 });
    await page.goto("/");
    await page.getByTestId("side-room-room-short-0").click();
    await page.getByTestId("room-settings-btn").click();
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
