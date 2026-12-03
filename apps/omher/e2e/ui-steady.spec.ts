// UI steadiness: what the person clicks stays under the pointer, a list they scrolled keeps its place across a
// refresh, and a refresh with data already on screen never flashes "Loading…" or an empty list.
// Every case here failed on a5ee635a7 (the base of the omher work-status PR).
import { expect, test, type Page } from "@playwright/test";
import { mock } from "./term-find-helpers";

const LONG = Array.from({ length: 30 }, (_, i) => `Paragraph ${i + 1}: the retry layer keeps one budget per upstream and backs off with jitter.`).join("\n\n");

test.beforeEach(async () => {
  await mock("mock.reset");
});

const tl = (page: Page) => page.getByTestId("timeline");

async function openKami(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible();
}

/** A finished turn with `n` command steps and a short answer, the view at the bottom. */
async function finishedTurn(page: Page, n: number, answer = "All checks ran.") {
  await mock("mock.manual", { bot: "kami" });
  await openKami(page);
  await page.getByTestId("composer").fill("run every check");
  await page.getByTestId("composer").press("Enter");
  await expect(page.getByTestId("stop")).toBeVisible();
  const events: Record<string, unknown>[] = [];
  for (let i = 0; i < n; i++) {
    events.push({ event: "tool.start", bot: "kami", tool_id: `st${i}`, name: "terminal", detail: `node checks/check-${i}.mjs --all` });
    events.push({ event: "tool.end", bot: "kami", tool_id: `st${i}`, name: "terminal", ok: true });
  }
  events.push({ event: "message", bot: "kami", id: "st-answer", text: answer }, { event: "turn.end", bot: "kami", outcome: "done" });
  await mock("mock.emit", { events });
  await expect(page.getByTestId("stop")).toHaveCount(0);
  await expect(tl(page).getByText(answer.split("\n")[0].slice(0, 20))).toBeVisible();
}

test("opening a finished turn's \"Worked for …\" line at the bottom keeps the line under the pointer", async ({ page }) => {
  await finishedTurn(page, 12);
  await expect.poll(() => tl(page).evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight)).toBeLessThan(40);
  const toggle = tl(page).getByTestId("activity").last().getByTestId("activity-toggle");
  const before = (await toggle.boundingBox())!;
  await toggle.click();
  await expect(tl(page).getByTestId("activity").last()).toHaveClass(/open/);
  // the details are drawn and every observer has run
  await page.waitForTimeout(400);
  const after = (await toggle.boundingBox())!;
  expect(Math.abs(after.y - before.y), "the clicked line moved away from the pointer").toBeLessThanOrEqual(2);
  // a click again closes it, from the same place
  await toggle.click();
  await expect(tl(page).getByTestId("activity").last()).not.toHaveClass(/open/);
});
