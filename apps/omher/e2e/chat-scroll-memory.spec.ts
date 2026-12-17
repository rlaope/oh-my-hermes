// A chat's reading position survives leaving it: switching to another bot or another view and coming back puts the
// timeline back where the person was scrolled (not at the bottom); a chat left at the bottom still returns at the
// live tail, messages that arrived meanwhile included; sending from a restored reading position follows the message
// down again.
import { expect, test, type Page } from "@playwright/test";
import { mock, usePlatform } from "./term-find-helpers";

const ASK = "Walk me through the whole retry design, every piece of it";
const LONG = Array.from({ length: 40 }, (_, i) => `Paragraph ${i + 1}: the retry layer keeps one budget per upstream and backs off with jitter.`).join("\n\n");

test.beforeEach(async () => {
  await mock("mock.reset");
});

const tl = (page: Page) => page.getByTestId("timeline");
const top = (page: Page) => tl(page).evaluate((el) => Math.round(el.scrollTop));
const gap = (page: Page) => tl(page).evaluate((el) => Math.round(el.scrollHeight - el.scrollTop - el.clientHeight));

async function longAnswer(page: Page) {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await usePlatform(page);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible();
  await mock("mock.answer", { bot: "kami", text: LONG });
  await page.getByTestId("composer").fill(ASK);
  await page.getByTestId("composer").press("Enter");
  await expect(tl(page).getByText("Paragraph 40:")).toBeVisible();
  await expect(page.getByTestId("stop")).toHaveCount(0);
  await expect.poll(() => gap(page)).toBeLessThan(40);
}

/** Scroll up more than a screen so the Jump-to-bottom pill shows, and return the scrollTop left there. */
async function scrollUpToRead(page: Page): Promise<number> {
  await tl(page).evaluate((el) => {
    el.scrollTop = Math.max(100, el.scrollHeight - el.clientHeight - 1000);
  });
  const pill = page.getByTestId("jump-bottom");
  await expect(pill).toBeVisible();
  const at = await top(page);
  expect(at).toBeGreaterThan(50);
  expect(await gap(page)).toBeGreaterThan(40);
  return at;
}

test("switching to another bot and back restores the reading position", async ({ page }) => {
  await longAnswer(page);
  const before = await scrollUpToRead(page);
  await page.getByTestId("bot-friren").click();
  await expect(page.getByTestId("bot-friren")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("bot-kami").click();
  await expect(tl(page).getByText("Paragraph 40:")).toBeVisible();
  await expect.poll(async () => Math.abs((await top(page)) - before)).toBeLessThan(4);
  expect(await gap(page)).toBeGreaterThan(40);
  await expect(page.getByTestId("jump-bottom")).toBeVisible();
});

test("leaving for another view (Settings) and coming back restores the reading position", async ({ page }) => {
  await longAnswer(page);
  const before = await scrollUpToRead(page);
  await page.getByTestId("nav-settings").click();
  await expect(tl(page)).toHaveCount(0);
  await page.getByTestId("bot-kami").click();
  await expect(tl(page).getByText("Paragraph 40:")).toBeVisible();
  await expect.poll(async () => Math.abs((await top(page)) - before)).toBeLessThan(4);
  expect(await gap(page)).toBeGreaterThan(40);
  await expect(page.getByTestId("jump-bottom")).toBeVisible();
});

test("a chat left at the bottom returns at the live tail, with messages that arrived meanwhile", async ({ page }) => {
  await longAnswer(page);
  await page.getByTestId("bot-friren").click();
  await expect(page.getByTestId("bot-friren")).toHaveAttribute("aria-current", "true");
  await mock("mock.emit", { events: [{ event: "message", bot: "kami", id: "while-away", text: "Arrived while kami was closed." }] });
  await page.waitForTimeout(250);
  await page.getByTestId("bot-kami").click();
  await expect(tl(page).getByText("Arrived while kami was closed.")).toBeVisible();
  await expect.poll(() => gap(page)).toBeLessThan(40);
  await expect(page.getByTestId("jump-bottom")).toHaveCount(0);
});

test("sending from a restored reading position jumps back to the bottom", async ({ page }) => {
  await longAnswer(page);
  const before = await scrollUpToRead(page);
  await page.getByTestId("nav-settings").click();
  await expect(tl(page)).toHaveCount(0);
  await page.getByTestId("bot-kami").click();
  await expect(tl(page).getByText("Paragraph 40:")).toBeVisible();
  await expect.poll(async () => Math.abs((await top(page)) - before)).toBeLessThan(4);
  await expect(page.getByTestId("jump-bottom")).toBeVisible();
  // send from that restored position: the view follows the message down and the pill goes away
  await page.getByTestId("composer").fill("A follow-up from the reading position");
  await page.getByTestId("composer").press("Enter");
  await expect(tl(page).getByText("A follow-up from the reading position")).toBeVisible();
  await expect.poll(() => gap(page)).toBeLessThan(40);
  await expect(page.getByTestId("jump-bottom")).toHaveCount(0);
});

test("a fresh window restores the same chat row after reflow, then follows new answers once pinned", async ({ page, context }) => {
  // Queued watches live in chat.open history without updating the old window.
  const queue = (name: string, n: number) => mock("mock.watchQueued", { bot: "kami", name, n });
  await mock("mock.watchRun", { bot: "kami", name: "Retry report", text: LONG });
  await queue("Checks", 42);
  await usePlatform(page);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/");
  const row = (p: Page, text: string) => tl(p).locator("[data-reading-id]").filter({ hasText: text });
  const reading = (p: Page) => row(p, "Checks: match 14");
  const offset = (p: Page) => reading(p).evaluate((el) =>
    el.getBoundingClientRect().top - el.closest('[data-testid="timeline"]')!.getBoundingClientRect().top);
  await expect(row(page, "Checks: match 42")).toBeInViewport();
  await reading(page).evaluate((el) => {
    const box = el.closest('[data-testid="timeline"]')!;
    box.scrollTop += el.getBoundingClientRect().top - box.getBoundingClientRect().top + 17;
  });
  await expect(page.getByTestId("jump-bottom")).toBeVisible();
  const before = await offset(page);
  expect(Math.abs(before + 17)).toBeLessThan(2);
  const oldTop = await top(page);

  // Let pagehide run before changing the width. A new page has neither the old DOM nor its sessionStorage.
  await page.goto("about:blank");
  await queue("While closed", 3);
  const reopened = await context.newPage();
  await usePlatform(reopened);
  await reopened.emulateMedia({ reducedMotion: "reduce" });
  await reopened.setViewportSize({ width: 720, height: 820 });
  await reopened.goto("/");
  await expect(row(reopened, "While closed: match 3")).toBeAttached();
  await expect(reading(reopened)).toBeInViewport();
  await expect.poll(async () => Math.abs(await offset(reopened) - before)).toBeLessThan(4);
  expect(await top(reopened)).toBeGreaterThan(oldTop + 40);
  await reopened.getByTestId("jump-bottom").click();
  await expect.poll(() => gap(reopened)).toBeLessThan(40);
  await queue("Latest", 4);
  await reopened.reload();
  await expect(row(reopened, "Latest: match 4")).toBeInViewport();
  await expect.poll(() => gap(reopened)).toBeLessThan(40);
  await expect(reopened.getByTestId("jump-bottom")).toHaveCount(0);
});
