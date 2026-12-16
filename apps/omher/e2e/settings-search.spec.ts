// Settings search: the field at the top of the Settings list finds pages and settings; arrows and Enter open one,
// which scrolls to its row and lights it; Escape clears; ⌘F / Ctrl+F focuses the field while Settings is in use.
import { expect, test, type Page } from "@playwright/test";

const MOD = process.platform === "darwin" ? "Meta" : "Control";

async function openSettings(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.keyboard.press(`${MOD}+,`);
  await expect(page.getByTestId("settings-view")).toBeVisible();
}

const results = (page: Page) => page.getByTestId("settings-result");

test("English: type, arrow through the results, Enter opens the page and lights the row; Escape clears", async ({ page }) => {
  await openSettings(page);
  const field = page.getByTestId("settings-search");
  await field.fill("line height");
  // the results replace the list
  await expect(page.getByTestId("settings-results")).toBeVisible();
  await expect(page.getByTestId("settings-nav-general")).toHaveCount(0);
  await expect(results(page).first()).toContainText("Line height");
  await expect(results(page).first()).toContainText("Terminal");

  // a query nothing matches says so
  await field.fill("zzqqxx");
  await expect(page.getByTestId("settings-results-none")).toContainText("zzqqxx");

  // a word only Terminal rows carry on every system: off macOS the keyboard list has a "Copy, paste" row of its own,
  // which General lists first
  await field.fill("cursor");
  const n = await results(page).count();
  expect(n).toBeGreaterThan(1);
  await field.press("ArrowDown");
  await expect(results(page).nth(0)).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(results(page).nth(1)).toBeFocused();
  await page.keyboard.press("ArrowUp");
  await expect(results(page).nth(0)).toBeFocused();
  const title = (await results(page).nth(0).locator(".st-res-t").textContent())!.trim();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("settings-page-terminal")).toBeVisible();
  const lit = page.locator("[data-search-hit]");
  await expect(lit).toHaveCount(1);
  await expect(lit).toContainText(title);
  await expect(lit).toBeInViewport();
  // the light goes out after a moment
  await expect(lit).toHaveCount(0, { timeout: 4000 });

  // a row further down another page is scrolled to
  await field.fill("version");
  await results(page).filter({ hasText: "Hermes Agent" }).click();
  await expect(page.getByTestId("settings-page-general")).toBeVisible();
  await expect(page.locator("[data-search-hit]")).toContainText("Hermes Agent");
  await expect(page.locator("[data-search-hit]")).toContainText("Installed 0.20.0");
  await expect(page.locator("[data-search-hit]")).toBeInViewport();

  // Escape in the list clears the query and the list comes back
  await field.fill("font");
  await field.press("ArrowDown");
  await page.keyboard.press("Escape");
  await expect(field).toHaveValue("");
  await expect(field).toBeFocused();
  await expect(page.getByTestId("settings-nav-general")).toBeVisible();
  // and in the field
  await field.fill("font");
  await field.press("Escape");
  await expect(field).toHaveValue("");

  // a page result opens the page
  await field.fill("providers");
  await field.press("Enter");
  await expect(page.getByTestId("settings-page-providers")).toBeVisible();

  // the Bots page keeps its own filter
  await field.fill("");
  await page.getByTestId("settings-nav-bots").click();
  await page.getByTestId("bots-search").fill("research");
  await expect(page.getByTestId("bot-card-friren")).toBeVisible();
  await expect(page.getByTestId("bot-card-kami")).toHaveCount(0);
});

test(`${MOD}+F focuses and selects the field while Settings is in use, and leaves other fields' keys alone`, async ({ page }) => {
  await openSettings(page);
  const field = page.getByTestId("settings-search");
  await field.fill("theme");
  await page.locator(".st-body").click({ position: { x: 5, y: 5 } });
  await expect(field).not.toBeFocused();
  await page.keyboard.press(`${MOD}+f`);
  await expect(field).toBeFocused();
  expect(await field.evaluate((el: HTMLInputElement) => [el.selectionStart, el.selectionEnd])).toEqual([0, 5]);

  // focus in the sidebar's own search: the key is not taken from it
  const side = page.getByTestId("bot-search");
  await side.click();
  await page.keyboard.press(`${MOD}+f`);
  await expect(side).toBeFocused();

  // a bot's page offers its settings under the bot's name
  await field.fill("persona");
  await results(page).filter({ hasText: "Kami" }).first().click();
  await expect(page.getByTestId("settings-page-bot-kami")).toBeVisible();
  await expect(page.locator("[data-search-hit]")).toContainText("Persona");
});

test("Korean: spaces do not matter, and the picked row is lit", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("omher.lang", "ko"));
  await openSettings(page);
  const field = page.getByTestId("settings-search");
  await expect(field).toHaveAttribute("placeholder", "설정 검색");
  for (const q of ["다크 모드", "다크모드"]) {
    await field.fill(q);
    await expect(results(page).first(), q).toContainText("테마");
    await expect(results(page).first(), q).toContainText("일반");
  }
  // a title with a space, typed without one
  await field.fill("줄높이");
  await expect(results(page).first()).toContainText("줄 높이");
  await field.press("ArrowDown");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("settings-page-terminal")).toBeVisible();
  await expect(page.locator("[data-search-hit]")).toContainText("줄 높이");
  // an English word finds the Korean row through its alias
  await field.fill("font");
  await expect(results(page).filter({ hasText: "글꼴" }).first()).toBeVisible();
  await field.press("Escape");
  await expect(page.getByTestId("settings-nav-general")).toContainText("일반");
});

test("a picked row is scrolled to once: coming back to its page later does not jump to it again", async ({ page }) => {
  const warnings: string[] = [];
  page.on("console", (m) => void (m.type() === "warning" && warnings.push(m.text())));
  await openSettings(page);
  const field = page.getByTestId("settings-search");
  await field.fill("font");
  await results(page).filter({ has: page.locator(".st-res-t", { hasText: /^Font$/ }) }).first().click();
  await expect(page.getByTestId("settings-page-terminal")).toBeVisible();
  await expect(page.locator("[data-search-hit]")).toContainText("Font");
  // clear the query, open General, then Terminal again
  await field.fill("");
  await page.getByTestId("settings-nav-general").click();
  await expect(page.getByTestId("settings-page-general")).toBeVisible();
  // the pages share one scrolling body: put it at the top, where Terminal then opens
  await page.getByTestId("settings-page-general").evaluate((el) => (el.scrollTop = 0));
  await page.getByTestId("settings-nav-terminal").click();
  const body = page.getByTestId("settings-page-terminal");
  await expect(body).toBeVisible();
  // the pick was done: no light, and the page stays where it opened
  await page.waitForTimeout(600);
  await expect(page.locator("[data-search-hit]")).toHaveCount(0);
  expect(await body.evaluate((el) => el.scrollTop)).toBe(0);
  expect(warnings.filter((w) => w.includes("settings search"))).toEqual([]);
});
