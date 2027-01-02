// The Goto picker's selection belongs to an item, not to a row number: a list that changes while it is open never
// moves the selection to another item, and Enter opens what was selected.
import { expect, test, type Page } from "@playwright/test";
import { mockPort, mockReply, mockResetHook } from "./bridge-client";

const mock = mockReply(mockPort(), "g1", "checked-result");
test.beforeEach(mockResetHook(mock));

const FRIREN = "agent:bot:friren";
const input = (page: Page) => page.getByTestId("goto-input");
const row = (page: Page, id: string) => page.locator(`[data-goto-id="${id}"]`);

/** One option is selected, it is `id`, and the input's aria-activedescendant names that same element. */
async function expectSelected(page: Page, id: string) {
  const selected = page.locator('[data-testid="goto-row"][aria-selected="true"]');
  await expect(selected).toHaveCount(1);
  await expect(selected).toHaveAttribute("data-goto-id", id);
  await expect(input(page)).toHaveAttribute("aria-activedescendant", (await selected.getAttribute("id"))!);
  await expect(input(page)).toBeFocused();
}

async function openGoto(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.mouse.move(2, 2);
  const mac = await page.evaluate(() => /Mac|iPhone|iPad/.test(navigator.platform));
  await page.keyboard.press(mac ? "Meta+p" : "Control+Shift+P");
  await expect(input(page)).toBeFocused();
  await expect(input(page)).toHaveRole("combobox");
}

async function arrowTo(page: Page, id: string) {
  const ids = await page.getByTestId("goto-row").evaluateAll((els) => els.map((el) => (el as HTMLElement).dataset.gotoId));
  await page.keyboard.press("Home");
  for (let i = 0; i < ids.indexOf(id); i += 1) await page.keyboard.press("ArrowDown");
  await expectSelected(page, id);
}

/** An approval of `bot` arrives and is listed above everything else; answers its row's id. */
async function ask(page: Page, bot: string, request_id = "ask-1") {
  await mock("mock.emit", {
    events: [
      { event: "turn.start", bot },
      { event: "approval.request", bot, request_id, title: "Review input", command: "demo", choices: ["once", "deny"] },
    ],
  });
  const first = page.getByTestId("goto-row").first();
  await expect(first).toHaveAttribute("data-goto-id", new RegExp(`^needs:ask:${bot}:`));
  return (await first.getAttribute("data-goto-id"))!;
}

test("an approval listed above keeps the selected bot, and Enter opens that bot", async ({ page }) => {
  await openGoto(page);
  await arrowTo(page, FRIREN);
  await ask(page, "kami");
  await expectSelected(page, FRIREN);
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("goto-picker")).toHaveCount(0);
  await expect(page.getByTestId("bot-friren")).toHaveAttribute("aria-current", "true");
});

test("a pointer resting on the list does not take the selection when rows move under it, but moving it does", async ({ page }) => {
  await openGoto(page);
  const last = "agent:bot:omh-tui"; // rows of its own section stand above it
  const box = (await row(page, last).boundingBox())!;
  await page.mouse.move(box.x + 40, box.y + box.height / 2);
  await expectSelected(page, last);
  await ask(page, "kami");
  await page.waitForTimeout(300); // the browser re-aims a still pointer shortly after the layout moved
  await expectSelected(page, last);
  const under = await page.evaluate(
    ([x, y]) => document.elementFromPoint(x, y)?.closest<HTMLElement>("[data-goto-id]")?.dataset.gotoId ?? "",
    [box.x + 44, box.y + box.height / 2],
  );
  expect(under).not.toMatch(new RegExp(`^(${last})?$`)); // another row did come under the pointer
  await page.mouse.move(box.x + 44, box.y + box.height / 2);
  await expectSelected(page, under);
});

test("the first match stays selected when a new match lands above it, and a new query starts at its first match", async ({ page }) => {
  await openGoto(page);
  await arrowTo(page, FRIREN);
  await input(page).fill("frire");
  await expectSelected(page, FRIREN);
  const asked = await ask(page, "friren");
  await expectSelected(page, FRIREN);
  await input(page).fill("friren");
  await expectSelected(page, asked);
});

test("when the selected item leaves the list, Enter opens nothing and the arrows go on from its place", async ({ page }) => {
  await openGoto(page);
  const second = (await page.getByTestId("goto-row").nth(1).getAttribute("data-goto-id"))!;
  const asked = await ask(page, "friren");
  await arrowTo(page, asked);
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("ArrowUp");
  await expectSelected(page, asked);
  await mock("mock.emit", { events: [{ event: "turn.end", bot: "friren", status: "complete" }] });
  await expect(row(page, asked)).toHaveCount(0);
  await expect(page.locator('[data-testid="goto-row"][aria-selected="true"]')).toHaveCount(0);
  await expect(input(page)).not.toHaveAttribute("aria-activedescendant");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("goto-picker")).toBeVisible();
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("ArrowDown");
  await expectSelected(page, second);
});

test("a press dragged off a row leaves the input focused, so arrows, Space and Enter agree", async ({ page }) => {
  await openGoto(page);
  const ids = await page.getByTestId("goto-row").evaluateAll((els) => els.map((el) => (el as HTMLElement).dataset.gotoId!));
  const box = (await row(page, FRIREN).boundingBox())!;
  await page.mouse.move(box.x + 40, box.y + box.height / 2);
  await page.mouse.down();
  await expectSelected(page, FRIREN);
  await page.mouse.move(2, 2);
  await page.mouse.up();
  await expectSelected(page, FRIREN);
  await page.keyboard.press("ArrowDown");
  await expectSelected(page, ids[ids.indexOf(FRIREN) + 1]);
  await page.keyboard.press("Space");
  await expect(input(page)).toHaveValue(" ");
  await expect(page.getByTestId("goto-picker")).toBeVisible();
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expectSelected(page, ids[0]); // a new query starts at its first match
  await arrowTo(page, FRIREN);
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("goto-picker")).toHaveCount(0);
  await expect(page.getByTestId("bot-friren")).toHaveAttribute("aria-current", "true");
});

test("only the input takes focus: rows are no tab stops, Tab steps the selection, and a click still opens its row", async ({ page }) => {
  await openGoto(page);
  const rows = page.getByTestId("goto-row");
  expect(await rows.evaluateAll((els) => els.filter((el) => (el as HTMLElement).tabIndex !== -1).length)).toBe(0);
  const ids = await rows.evaluateAll((els) => els.map((el) => (el as HTMLElement).dataset.gotoId!));
  await page.keyboard.press("Tab");
  await expectSelected(page, ids[1]);
  await page.keyboard.press("Shift+Tab");
  await expectSelected(page, ids[0]);
  for (const part of [page.locator(".goto-sec-h").first(), page.locator(".goto-esc")]) {
    await part.click();
    await expect(input(page)).toBeFocused();
  }
  // a press in the input itself still places the caret
  await input(page).fill("riren");
  await input(page).click({ position: { x: 2, y: 15 } });
  await page.keyboard.type("f");
  await expect(input(page)).toHaveValue("friren");
  await row(page, FRIREN).click();
  await expect(page.getByTestId("goto-picker")).toHaveCount(0);
  await expect(page.getByTestId("bot-friren")).toHaveAttribute("aria-current", "true");
});
