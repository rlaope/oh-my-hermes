// Moving between your own messages in a long chat: with the chat body focused, Alt+ArrowUp / Alt+ArrowDown bring the
// previous / next message you sent to the middle of the view and light it for a moment; at either end nothing moves.
// In the composer the same keys leave the draft intact without scrolling the chat. The arrows on the pinned-message
// header do the same as the keys, and Settings › General lists the shortcut. A thread does it the same way as the main chat.
import { expect, test, type Page } from "@playwright/test";
import { mock } from "./term-find-helpers";

const LONG = (n: number) =>
  Array.from({ length: 24 }, (_, i) => `Answer ${n}, paragraph ${i + 1}: the retry layer keeps one budget per upstream.`).join("\n\n");
const ASKS = ["first question about retries", "second question about budgets", "third question about jitter"];

test.beforeEach(async () => {
  await mock("mock.reset");
});

const tl = (page: Page) => page.getByTestId("timeline");

async function longChat(page: Page) {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible();
  for (const [i, ask] of ASKS.entries()) {
    await mock("mock.answer", { bot: "kami", text: LONG(i + 1) });
    await page.getByTestId("composer").fill(ask);
    await page.getByTestId("composer").press("Enter");
    await expect(tl(page).getByText(`Answer ${i + 1}, paragraph 24:`)).toBeVisible();
    await expect(page.getByTestId("stop")).toHaveCount(0);
  }
}

/** The own message lit last, and how far its middle is from the timeline's middle. */
async function lit(page: Page) {
  return tl(page).evaluate((el) => {
    const rows = [...el.querySelectorAll<HTMLElement>(".row-user.lit")];
    const row = rows[rows.length - 1];
    if (!row) return { text: "", off: Infinity };
    const b = row.getBoundingClientRect();
    const v = el.getBoundingClientRect();
    return { text: row.textContent ?? "", off: Math.abs(b.top + b.height / 2 - (v.top + v.height / 2)) };
  });
}
const clearLit = (page: Page) => tl(page).evaluate((el) => el.querySelectorAll(".lit").forEach((r) => r.classList.remove("lit")));

test("Alt+ArrowUp / Alt+ArrowDown in the chat body move between your own messages and stop at either end", async ({ page }) => {
  await longChat(page);
  // focus the chat body (a click on an answer's text), not the composer
  await tl(page).getByText("Answer 3, paragraph 20:").click();
  await page.keyboard.press("Alt+ArrowUp");
  await expect.poll(async () => (await lit(page)).text).toContain(ASKS[2]);
  expect((await lit(page)).off).toBeLessThan(40);
  await page.keyboard.press("Alt+ArrowUp");
  await expect.poll(async () => (await lit(page)).text).toContain(ASKS[1]);
  await page.keyboard.press("Alt+ArrowUp");
  await expect.poll(async () => (await lit(page)).text).toContain(ASKS[0]);
  expect((await lit(page)).off).toBeLessThan(40);
  // older ones (the chat's earlier history) and then the first: nothing above it, nothing moves
  const own = await tl(page).locator(".row-user[data-item]").count();
  for (let i = 0; i < own; i++) await page.keyboard.press("Alt+ArrowUp");
  const top = await tl(page).evaluate((el) => el.scrollTop);
  await clearLit(page);
  await page.keyboard.press("Alt+ArrowUp");
  await page.waitForTimeout(150);
  expect(await tl(page).evaluate((el) => el.scrollTop)).toBe(top);
  expect((await lit(page)).text).toBe("");
  // and back down to the newest, then nothing past it
  for (let i = 0; i < own - 1; i++) await page.keyboard.press("Alt+ArrowDown");
  await expect.poll(async () => (await lit(page)).text).toContain(ASKS[2]);
  const bottom = await tl(page).evaluate((el) => el.scrollTop);
  await clearLit(page);
  await page.keyboard.press("Alt+ArrowDown");
  await page.waitForTimeout(150);
  expect(await tl(page).evaluate((el) => el.scrollTop)).toBe(bottom);
  expect((await lit(page)).text).toBe("");
});

test("in the composer Alt+ArrowUp leaves the draft intact and the chat does not move", async ({ page }) => {
  await longChat(page);
  const box = page.getByTestId("composer");
  await box.click();
  await box.fill("keep my draft");
  const before = await tl(page).evaluate((el) => el.scrollTop);
  await box.press("Alt+ArrowUp");
  await expect(box).toHaveValue("keep my draft");
  expect(await tl(page).evaluate((el) => el.scrollTop)).toBe(before);
  expect((await lit(page)).text).toBe("");
});

test("the pinned header's arrows do the same, and Settings lists the shortcut", async ({ page }) => {
  await longChat(page);
  // reading the end of the last answer: the pinned header shows your last message, with its arrows
  await expect(page.getByTestId("pinned-own")).toContainText(ASKS[2]);
  const prev = page.getByTestId("own-prev");
  await expect(prev).toBeVisible();
  await expect(prev).toHaveAttribute("aria-label", /Your previous message \((⌥↑|Alt\+↑)\)/);
  await prev.click();
  await expect.poll(async () => (await lit(page)).text).toContain(ASKS[2]);
  await page.keyboard.press("Alt+ArrowUp");
  await expect.poll(async () => (await lit(page)).text).toContain(ASKS[1]);
  await page.getByTestId("own-next").click();
  await expect.poll(async () => (await lit(page)).text).toContain(ASKS[2]);

  await page.goto("/#settings");
  await page.keyboard.press(process.platform === "darwin" ? "Meta+Comma" : "Control+Comma");
  await expect(page.getByText("Your previous or next message (in the chat, outside the message box)")).toBeVisible();
});
