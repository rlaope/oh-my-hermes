// Global UI zoom (Settings + keyboard + layout.json), Model Picker favorites, bulk Add all for bots, and feedback link.
import { expect, test } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "u1") res(msg);
    };
    ws.send(JSON.stringify({ id: "u1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}

test.use({ colorScheme: "dark" });

test.beforeEach(async ({ page }) => {
  await mock("mock.reset");
  await page.addInitScript(() => {
    if (sessionStorage.getItem("ux-zf-init")) return;
    sessionStorage.setItem("ux-zf-init", "1");
    localStorage.removeItem("omher.zoom");
    localStorage.removeItem("omher.modelFavorites");
  });
});

test("global UI zoom: Settings control, keyboard shortcuts, persistence, and full viewport fill", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");

  // Open Settings › General › Appearance and switch to 90%
  await page.getByTestId("nav-settings").click();
  await expect(page.getByTestId("zoom-seg")).toBeVisible();
  await page.getByTestId("zoom-seg").getByRole("radio", { name: "90%" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-ui-zoom", "90");

  // Keyboard zoom out by 5% -> 85% (shows custom badge in Settings)
  const mod = process.platform === "darwin" ? "Meta" : "Control";
  await page.keyboard.press(`${mod}+Minus`);
  await expect(page.locator("html")).toHaveAttribute("data-ui-zoom", "85");
  await expect(page.getByTestId("zoom-custom")).toHaveText("85%");

  // Verify the zoomed window still fills the entire viewport with zero dead margin
  await page.getByRole("button", { name: "Close settings" }).click();
  const fill = await page.evaluate(() => {
    const win = document.querySelector<HTMLElement>('[data-testid="window"]')!.getBoundingClientRect();
    const z = Number(getComputedStyle(document.documentElement).zoom || 1);
    return {
      zoom: z,
      rightGap: Math.abs(window.innerWidth - win.right),
      bottomGap: Math.abs(window.innerHeight - win.bottom),
    };
  });
  expect(fill.zoom).toBeCloseTo(0.85, 2);
  expect(fill.rightGap).toBeLessThanOrEqual(4);
  expect(fill.bottomGap).toBeLessThanOrEqual(4);

  // Persists across reload
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-ui-zoom", "85");

  // Keyboard reset back to 100%
  await page.keyboard.press(`${mod}+Digit0`);
  await expect(page.locator("html")).not.toHaveAttribute("data-ui-zoom");
});

test("model picker favorites: star pins model to top, adds Favorites chip, persists, and cleans up when unstarred", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("model-pill")).toBeVisible();
  await page.getByTestId("model-pill").click();
  const pop = page.getByTestId("model-pop");
  await expect(pop).toBeVisible();

  // No favorites yet: Favorites chip is absent
  await expect(page.getByTestId("model-chip-favorites")).toHaveCount(0);

  // Star the second model row
  const secondFav = pop.getByTestId("model-fav").nth(1);
  const starredModel = await secondFav.getAttribute("data-model");
  expect(starredModel).toBeTruthy();
  await secondFav.click();

  // Favorites chip appears and starred model is pinned at index 0 under Favorites
  await expect(page.getByTestId("model-chip-favorites")).toBeVisible();
  await expect(pop.locator(".mp-g").first()).toHaveText("Favorites");
  await expect(pop.getByTestId("model-fav").first()).toHaveAttribute("data-model", starredModel!);

  // Filter by Favorites chip shows only the starred model
  await page.getByTestId("model-chip-favorites").click();
  await expect(pop.getByTestId("model-opt")).toHaveCount(1);

  // Persists across reload
  await page.reload();
  await page.getByTestId("model-pill").click();
  await expect(page.getByTestId("model-chip-favorites")).toBeVisible();
  await expect(page.getByTestId("model-pop").locator(".mp-g").first()).toHaveText("Favorites");

  // Unstar removes both Favorites chip and section
  await page.getByTestId("model-pop").getByTestId("model-fav").first().click();
  await expect(page.getByTestId("model-chip-favorites")).toHaveCount(0);
  await expect(page.getByTestId("model-pop").locator(".mp-g").first()).not.toHaveText("Favorites");
});

test("bulk Add all adds every unlisted bot from Sidebar + and Settings › Bots, and Feedback row is visible", async ({ page }) => {
  await page.addInitScript(() => {
    if (sessionStorage.getItem("ux-zf-roster")) return;
    sessionStorage.setItem("ux-zf-roster", "1");
    localStorage.setItem("omher.onboarded", "1");
    localStorage.setItem("omher.roster", JSON.stringify(["default"]));
  });
  await page.goto("/");
  await expect(page.locator(".bot-list button.bot")).toHaveCount(1);

  // Sidebar + -> On this computer -> Add all (2)
  await page.getByRole("button", { name: "Add a bot" }).click();
  await page.getByTestId("addbot-tab-here").click();
  await expect(page.getByTestId("addbot-add-all")).toHaveText("Add all (2)");
  await page.getByTestId("addbot-add-all").click();
  await expect(page.getByTestId("addbot")).toHaveCount(0);
  await expect(page.locator(".bot-list button.bot")).toHaveCount(3);

  // Reset roster back to 1 bot and verify Settings › Bots Add all (2)
  await page.evaluate(() => localStorage.setItem("omher.roster", JSON.stringify(["default"])));
  await page.reload();
  await page.getByTestId("nav-settings").click();
  await expect(page.getByTestId("feedback-open")).toBeVisible();
  await page.getByTestId("settings-nav-bots").click();
  await expect(page.getByTestId("bots-add-all")).toHaveText("Add all (2)");
  await page.getByTestId("bots-add-all").click();
  await expect(page.getByTestId("bots-add-all")).toHaveCount(0);
  await expect(page.locator(".bot-list button.bot")).toHaveCount(3);
});
