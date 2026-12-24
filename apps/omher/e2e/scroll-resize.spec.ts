// Reading the middle of a long chat, the window or the chat column changes width (the window is resized, the side
// panel opens or closes): the rows rewrap to new heights, and the message at the top of the view must stay the one
// the person was reading, not jump to the bottom or to another message.
import { expect, test, type Page } from "@playwright/test";
import { mock, usePlatform } from "./term-find-helpers";

test.beforeEach(async () => {
  await mock("mock.reset");
});

const tl = (page: Page) => page.getByTestId("timeline");

/** Long bot messages of mixed length, so a narrower column rewraps every row to a different height. */
async function longChat(page: Page) {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await usePlatform(page);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible();
  const words = "the retry layer keeps one budget per upstream and backs off with jitter so a burst never piles up";
  const events = Array.from({ length: 60 }, (_, i) => ({
    event: "message",
    bot: "kami",
    id: `long-${i}`,
    text: `Message ${i + 1}: ` + Array.from({ length: 2 + (i % 5) * 3 }, () => words).join(", "),
  }));
  await mock("mock.emit", { events });
  await expect(tl(page).getByText("Message 60:")).toBeVisible();
}

/** The first message whose top is inside the view (what the person reads from), how far below the view's top edge it
 *  starts, and how far the view is from the bottom. */
function topMessage(page: Page) {
  return tl(page).evaluate((el) => {
    const box = el.getBoundingClientRect();
    const gap = Math.round(el.scrollHeight - el.scrollTop - el.clientHeight);
    for (const row of Array.from(el.querySelectorAll<HTMLElement>(".row"))) {
      const r = row.getBoundingClientRect();
      const m = /Message \d+:/.exec(row.textContent ?? "");
      if (m && r.top >= box.top - 1) return { id: m[0], off: Math.round(r.top - box.top), gap };
    }
    return { id: "", off: 0, gap };
  });
}

/** Scroll the view so `Message n:` starts 30 px below the top, as a person reading it would leave it. */
async function readMiddle(page: Page, n: number) {
  await tl(page).evaluate((el, label) => {
    const row = Array.from(el.querySelectorAll<HTMLElement>(".row")).find((r) => r.textContent?.includes(label))!;
    el.scrollTop += row.getBoundingClientRect().top - el.getBoundingClientRect().top - 30;
  }, `Message ${n}:`);
  await expect(page.getByTestId("jump-bottom")).toBeVisible();
  const at = await topMessage(page);
  expect(at.id).toBe(`Message ${n}:`);
  expect(at.gap).toBeGreaterThan(400);
  return at;
}

/** Wait for the layout to settle: two reads 80 ms apart agree. */
async function settled(page: Page) {
  let prev = "";
  await expect
    .poll(async () => {
      const now = JSON.stringify(await topMessage(page));
      const same = now === prev;
      prev = now;
      await page.waitForTimeout(80);
      return same;
    })
    .toBe(true);
  return topMessage(page);
}

test("resizing the window 1440 -> 1024 -> 1440 keeps the message being read at the top", async ({ page }) => {
  await longChat(page);
  const before = await readMiddle(page, 30);
  await page.setViewportSize({ width: 1024, height: 900 });
  const narrow = await settled(page);
  expect(narrow.id).toBe(before.id);
  expect(Math.abs(narrow.off - before.off)).toBeLessThan(24);
  expect(narrow.gap).toBeGreaterThan(400);
  await page.setViewportSize({ width: 1440, height: 900 });
  const wide = await settled(page);
  expect(wide.id).toBe(before.id);
  expect(Math.abs(wide.off - before.off)).toBeLessThan(24);
});

test("opening and closing the side panel keeps the message being read at the top", async ({ page }) => {
  await longChat(page);
  const button = page.getByTestId("panel-button");
  const width = () => tl(page).evaluate((el) => el.clientWidth);
  // never click the toggle blindly: start from a closed panel, read from the button's state
  if ((await button.getAttribute("aria-pressed")) === "true") await button.click();
  await expect(button).toHaveAttribute("aria-pressed", "false");
  const wide = await width();
  const before = await readMiddle(page, 30);
  await button.click();
  await expect(button).toHaveAttribute("aria-pressed", "true");
  await expect.poll(width).toBeLessThan(wide - 100);
  const open = await settled(page);
  expect(open.id).toBe(before.id);
  expect(Math.abs(open.off - before.off)).toBeLessThan(24);
  expect(open.gap).toBeGreaterThan(400);
  await button.click();
  await expect(button).toHaveAttribute("aria-pressed", "false");
  await expect.poll(width).toBe(wide);
  const closed = await settled(page);
  expect(closed.id).toBe(before.id);
  expect(Math.abs(closed.off - before.off)).toBeLessThan(24);
});

test("opening the bottom terminal keeps a chat at its end there, and leaves a reader where they are", async ({ page }) => {
  await longChat(page);
  const height = () => tl(page).evaluate((el) => el.clientHeight);
  const full = await height();
  const toggle = async (open: boolean) => {
    await page.keyboard.press("Control+Backquote");
    if (open) await expect.poll(height).toBeLessThan(full - 100);
    else await expect.poll(height).toBe(full);
  };
  expect((await settled(page)).gap).toBe(0);
  await toggle(true);
  expect((await settled(page)).gap).toBe(0);
  await expect(tl(page).getByText("Message 60:")).toBeInViewport({ ratio: 1 });
  await toggle(false);
  expect((await settled(page)).gap).toBe(0);
  const before = await readMiddle(page, 30);
  await toggle(true);
  const open = await settled(page);
  expect(open.id).toBe(before.id);
  expect(Math.abs(open.off - before.off)).toBeLessThan(4);
});

/** Kami's last turn with its work log under the answer, and `after` short messages below it. */
async function chatWithLog(page: Page, ask: string, after: number) {
  await longChat(page);
  await page.getByTestId("composer").fill(ask);
  await page.getByTestId("composer").press("Enter");
  await expect(page.getByTestId("stop")).toBeVisible();
  await expect(page.getByTestId("stop")).toHaveCount(0, { timeout: 15_000 });
  await mock("mock.emit", { events: Array.from({ length: after }, (_, i) => ({ event: "message", bot: "kami", id: `after-${i}`, text: `Short note ${i + 1}.` })) });
  if (after) await expect(tl(page).getByText(`Short note ${after}.`)).toBeVisible();
  expect((await settled(page)).gap).toBe(0);
  return tl(page).locator(".act-h[aria-expanded]").last();
}

test("the bottom terminal opened right after a work log was opened and closed: the chat ends at its last message", async ({ page }) => {
  const log = await chatWithLog(page, "/steps", 0);
  const full = await tl(page).evaluate((el) => el.clientHeight);
  await log.click();
  await log.click();
  await expect(log).toHaveAttribute("aria-expanded", "false");
  await page.keyboard.press("Control+Backquote");
  await expect.poll(() => tl(page).evaluate((el) => el.clientHeight)).toBeLessThan(full - 100);
  await page.waitForTimeout(1200); // the click's hold is over
  expect((await topMessage(page)).gap).toBe(0);
});

test("a work log opened with messages below it stays where it is while the composer grows", async ({ page }) => {
  const log = await chatWithLog(page, "/steps", 8);
  await log.click();
  await expect(log).toHaveAttribute("aria-expanded", "true");
  await page.waitForTimeout(1200); // the click's hold is over
  // the messages below went past the end, while the log itself is in view: the chat still follows its end
  expect((await topMessage(page)).gap).toBeGreaterThanOrEqual(40);
  const at = (await log.boundingBox())!.y;
  const height = await tl(page).evaluate((el) => el.clientHeight);
  await page.getByTestId("composer").fill("one\ntwo\nthree\nfour\nfive");
  await expect.poll(() => tl(page).evaluate((el) => el.clientHeight)).toBeLessThan(height - 40);
  await page.waitForTimeout(200);
  expect(Math.abs((await log.boundingBox())!.y - at)).toBeLessThan(4);
});
