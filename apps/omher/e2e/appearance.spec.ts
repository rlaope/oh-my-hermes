// Appearance: colour sets, bubble styles and text size change the chat live and are remembered.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = join(dirname(fileURLToPath(import.meta.url)), "__shots__");

test.use({ colorScheme: "dark" });

async function mock(op: string): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "x1") res(msg);
    };
    ws.send(JSON.stringify({ id: "x1", op }));
  });
  ws.close();
  return reply.result;
}

async function open(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible();
}

const css = (page: Page, testId: string, prop: string) =>
  page
    .getByTestId(testId)
    .first()
    .locator(".b")
    .evaluate((el, p) => getComputedStyle(el).getPropertyValue(p), prop);

async function appearance(page: Page) {
  await page.getByTestId("nav-settings").click();
  await expect(page.getByTestId("appearance")).toBeVisible();
}

test.beforeEach(async ({ page }) => {
  await mock("mock.reset");
  await page.addInitScript(() => {
    if (!sessionStorage.getItem("kept")) {
      localStorage.removeItem("omher.look");
      localStorage.removeItem("omher.theme");
    }
  });
});

test("defaults: OMH colours, soft bubbles, small text", async ({ page }) => {
  await open(page);
  const html = page.locator("html");
  await expect(html).toHaveAttribute("data-palette", "omh");
  await expect(html).toHaveAttribute("data-bubbles", "soft");
  await expect(html).toHaveAttribute("data-text", "small");
  expect(await css(page, "bubble-bot", "font-size")).toBe("13px");
  expect(await css(page, "bubble-bot", "background-color")).toBe("rgb(23, 25, 30)");
});

test("colour set: picking one repaints your bubble, links, accent, and top-left brand mark", async ({ page }) => {
  await open(page);
  const logoBefore = await page.locator(".brand b").evaluate((e) => getComputedStyle(e).backgroundImage);
  const markBefore = await page.locator(".brand .ui-omh-mark").evaluate((e) => getComputedStyle(e).backgroundImage);
  const meBefore = await css(page, "bubble-user", "background-color");
  await appearance(page);
  await expect(page.getByTestId("palette-omh")).toHaveAttribute("aria-checked", "true");
  await page.getByTestId("palette-ocean").click();
  await expect(page.locator("html")).toHaveAttribute("data-palette", "ocean");
  await expect(page.getByTestId("palette-ocean")).toHaveAttribute("aria-checked", "true");
  // the selected swatch is gray-framed, never filled with the accent
  expect(await page.getByTestId("palette-ocean").evaluate((e) => getComputedStyle(e).backgroundImage)).toBe("none");
  // The preview uses the same contrast-safe solid blue as the chat. The mark keeps its gradient.
  const send = page.locator(".ap-pv-send");
  await expect(send).toHaveCSS("background-image", "none");
  await expect(send).toHaveCSS("background-color", "rgb(36, 87, 201)");
  await page.getByRole("button", { name: "Close settings" }).click();
  expect(await css(page, "bubble-user", "background-color")).not.toBe(meBefore);
  expect(await css(page, "bubble-user", "background-color")).toBe("rgb(31, 49, 80)"); // #1f3150
  expect(await page.locator(".brand b").evaluate((e) => getComputedStyle(e).backgroundImage)).not.toBe(logoBefore);
  expect(await page.locator(".brand .ui-omh-mark").evaluate((e) => getComputedStyle(e).backgroundImage)).not.toBe(markBefore);
  expect(await page.locator(".brand .ui-omh-mark").evaluate((e) => getComputedStyle(e).backgroundImage)).toContain("rgb(47, 111, 228)");
  // light theme has its own tint for the same set
  await page.evaluate(async () => {
    const m = await import(/* @vite-ignore */ "/src/state/store.ts");
    m.getStore().actions.setTheme("light");
  });
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  expect(await css(page, "bubble-user", "background-color")).toBe("rgb(216, 231, 250)"); // #d8e7fa
});

test("bubble styles: solid puts your bubble in the accent; open drops the bot's bubble", async ({ page }) => {
  await open(page);
  await appearance(page);
  await page.getByTestId("bubbles-seg").getByRole("radio", { name: "Solid" }).click();
  await expect(page.getByTestId("bubbles-hint")).toHaveText("Your messages in the accent colour");
  await page.getByRole("button", { name: "Close settings" }).click();
  expect(await css(page, "bubble-user", "background-image")).toContain("linear-gradient");
  expect(await css(page, "bubble-user", "color")).toBe("rgb(255, 255, 255)");

  await appearance(page);
  await page.getByTestId("bubbles-seg").getByRole("radio", { name: "Open" }).click();
  await page.getByRole("button", { name: "Close settings" }).click();
  expect(await css(page, "bubble-bot", "background-color")).toBe("rgba(0, 0, 0, 0)");
  expect(await css(page, "bubble-bot", "padding-left")).toBe("0px");
  // your bubble is back to the soft tint under "open"
  expect(await css(page, "bubble-user", "background-image")).toBe("none");
});

test("Hermes changes the surfaces, the text and the corners too, in both themes, and says so", async ({ page }) => {
  await open(page);
  const token = (name: string) => page.evaluate((n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim(), name);
  const omh = { bg: await token("--bg"), side: await token("--side"), r: await token("--r-sm") };
  await appearance(page);
  await expect(page.getByTestId("palette-hint")).toHaveText("Your bubble, links, the send button, live dots and the brand mark.");
  // eight sets on one row
  const tops = await page.getByTestId("palette").getByRole("radio").evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().top)));
  expect(tops).toHaveLength(8);
  expect(new Set(tops).size).toBe(1);

  await page.getByTestId("palette-hermes").click();
  await expect(page.locator("html")).toHaveAttribute("data-palette", "hermes");
  await expect(page.getByTestId("palette-hermes")).toHaveAttribute("aria-checked", "true");
  await expect(page.getByTestId("palette-hermes")).toHaveText("Hermes");
  await expect(page.getByTestId("palette-hint")).toContainText("also changes the backgrounds");
  // dark: the navy stage and sidebar, the brand blue, the tighter corners
  expect([await token("--bg"), await token("--side"), await token("--a1"), await token("--r-sm")]).toEqual(["#0e0e23", "#06061f", "#0000f2", "3px"]);
  expect(await page.locator("body").evaluate((e) => getComputedStyle(e).backgroundColor)).not.toBe("rgb(13, 14, 17)");
  // the logo keeps its colours
  expect(await token("--l1")).toBe("#a646c4");
  // titles, and only titles, take the set's display face; the font is in the app (no request leaves it)
  const face = (sel: string) => page.locator(sel).first().evaluate((e) => getComputedStyle(e).fontFamily.split(",")[0].trim());
  expect(await face(".head-title")).toBe("Oswald");
  expect(await face(".st-row b")).not.toBe("Oswald");
  await page.evaluate(() => document.fonts.ready);
  await expect.poll(() => page.evaluate(() => [...document.fonts].some((f) => f.family.replace(/"/g, "") === "Oswald" && f.status === "loaded"))).toBe(true);
  // the top of the sidebar reads Oh-My-Hermes in that face, in plain ink; the logo beside it is untouched
  await expect(page.getByTestId("brand-hermes")).toHaveText("Oh-My-Hermes");
  expect(await face('[data-testid="brand-hermes"]')).toBe("Oswald");
  expect(await page.getByTestId("brand-hermes").evaluate((e) => getComputedStyle(e).backgroundImage)).toBe("none");
  expect(await page.locator(".brand img").count()).toBe(1);

  // light: its own surfaces, not dark's navy and not the default light's
  await page.getByTestId("theme-seg").getByRole("radio", { name: "Light" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  expect([await token("--bg"), await token("--side"), await token("--link"), await token("--ink")]).toEqual(["#ffffff", "#f2f2f2", "#0000f2", "#171719"]);
  // the spinner too: dark's lightened blue is 3:1 on white, and the accent block that sets it also matches here
  expect(await token("--spin")).toBe("#0000f2");

  // another set gives every surface back while Oswald stays the default display face for titles and wordmark
  await page.getByTestId("theme-seg").getByRole("radio", { name: "Dark" }).click();
  await page.getByTestId("palette-ocean").click();
  expect({ bg: await token("--bg"), side: await token("--side"), r: await token("--r-sm") }).toEqual(omh);
  expect(await face(".head-title")).toBe("Oswald");
  await expect(page.getByTestId("palette-hint")).toHaveText("Your bubble, links, the send button, live dots and the brand mark.");
  await expect(page.getByTestId("brand-hermes")).toHaveCount(0);
  await expect(page.locator(".brand b")).toHaveText("omher");
});

test("Amethyst switches to solid matte obsidian/light surfaces, multi-hue accents, and unboxed diagonal-gradient mark", async ({ page }) => {
  await open(page);
  const token = (name: string) => page.evaluate((n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim(), name);
  await appearance(page);
  await page.getByTestId("palette-amethyst").click();
  await expect(page.locator("html")).toHaveAttribute("data-palette", "amethyst");
  await expect(page.getByTestId("palette-amethyst")).toHaveAttribute("aria-checked", "true");
  await expect(page.getByTestId("palette-amethyst")).toHaveText("Amethyst");
  await expect(page.getByTestId("palette-hint")).toContainText("solid matte obsidian");

  // dark: obsidian surfaces, amethyst-to-rose stops, unboxed masked mark
  expect([await token("--bg"), await token("--side"), await token("--a1"), await token("--a2"), await token("--a3")]).toEqual([
    "#08070d",
    "#100d14",
    "#6c48b5",
    "#8f4587",
    "#a84e73",
  ]);
  expect(await page.locator(".brand .ui-omh-mark").evaluate((e) => getComputedStyle(e).backgroundColor)).toBe("rgba(0, 0, 0, 0)");
  expect(await page.locator(".brand .ui-omh-mark").evaluate((e) => getComputedStyle(e, "::before").backgroundImage)).toContain("linear-gradient");

  // light: crisp white stage, soft violet sidebar, deep amethyst links & gradient stops
  await page.getByTestId("theme-seg").getByRole("radio", { name: "Light" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  expect([await token("--bg"), await token("--side"), await token("--link"), await token("--ink")]).toEqual([
    "#ffffff",
    "#f5f2f8",
    "#5d42a8",
    "#13111a",
  ]);
});

test("Hermes: the set is its colours, its titles and its corners, with no gradient, glow or animation of its own", async ({ page }) => {
  await open(page);
  await page.evaluate(async () => {
    const m = await import(/* @vite-ignore */ "/src/state/store.ts");
    m.getStore().actions.setLook({ palette: "hermes" });
  });
  await expect(page.locator("html")).toHaveAttribute("data-palette", "hermes");
  const drawn = (sel: string) =>
    page
      .locator(sel)
      .first()
      .evaluate((e) => [getComputedStyle(e).backgroundImage, getComputedStyle(e).boxShadow]);
  for (const sel of [".window > .main", ".side", ".bot.active", ".head", '[data-testid="bubble-user"] .b', '[data-testid="bubble-bot"] .b']) expect(await drawn(sel), sel).toEqual(["none", "none"]);
  // the open row has no bar on its edge, and a row moves nowhere under the pointer
  const row = page.getByTestId("bot-kami");
  expect(await row.evaluate((e) => [getComputedStyle(e, "::before").content, getComputedStyle(e).transitionProperty.includes("transform")])).toEqual(["none", false]);
  // the composer is the app's own card: nothing is drawn under it, and a send button that can send does not glow
  const composer = page.locator(".composer").first();
  expect(await composer.evaluate((e) => [getComputedStyle(e, "::after").content, getComputedStyle(e).borderBottomWidth])).toEqual(["none", "1px"]);
  await composer.locator("textarea").fill("Ship it");
  expect((await drawn(".composer.has .send"))[1]).toBe("none");
  // section labels stay in the app's own text face, with nothing put before them
  const label = page.locator(".side-sh").first();
  expect(await label.evaluate((e) => getComputedStyle(e, "::before").content)).toBe("none");
  expect(await label.evaluate((e) => getComputedStyle(e).fontFamily)).toBe(await page.locator(".bot-n").first().evaluate((e) => getComputedStyle(e).fontFamily));
  // nothing of the set's animates: a page and its title arrive as they do under every other set
  await page.getByTestId("nav-settings").click();
  await expect(page.getByTestId("appearance")).toBeVisible();
  expect(await page.locator(".st-page").first().evaluate((e) => getComputedStyle(e).animationName)).toBe("none");
  expect(await page.locator(".head-title").evaluate((e) => getComputedStyle(e).animationName)).toBe("none");
  // a group of settings has no lit edge
  expect((await drawn(".st-grp"))[1]).toBe("none");
  await page.getByRole("button", { name: "Close settings" }).click();

  // the wordmark gives way in the narrowest sidebar: nothing is pushed out of the top row
  await page.locator(".window").evaluate((e) => (e as HTMLElement).style.setProperty("--side-w", "204px"));
  await expect.poll(() => page.locator(".side").evaluate((e) => Math.round(e.getBoundingClientRect().width))).toBe(204);
  expect(await page.locator(".side-top").evaluate((e) => e.scrollWidth <= e.clientWidth)).toBe(true);
  expect(await page.getByTestId("brand-hermes").evaluate((e) => getComputedStyle(e).fontSize)).toBe("16px");
});

test("text size changes messages and the composer; every choice survives a reload", async ({ page }) => {
  await open(page);
  await appearance(page);
  await page.getByTestId("text-seg").getByRole("radio", { name: "Large" }).click();
  await page.getByTestId("palette-forest").click();
  await page.getByTestId("bubbles-seg").getByRole("radio", { name: "Open" }).click();
  await page.getByRole("button", { name: "Close settings" }).click();
  expect(await css(page, "bubble-user", "font-size")).toBe("15px");
  expect(await page.getByTestId("composer").evaluate((e) => getComputedStyle(e).fontSize)).toBe("15px");
  expect(JSON.parse((await page.evaluate(() => localStorage.getItem("omher.look"))) ?? "{}")).toEqual({
    palette: "forest",
    bubbles: "open",
    text: "large",
    blobs: true,
    aura: true,
  });
  await page.evaluate(() => sessionStorage.setItem("kept", "1"));
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-palette", "forest");
  await expect(page.locator("html")).toHaveAttribute("data-bubbles", "open");
  await expect(page.locator("html")).toHaveAttribute("data-text", "large");
  await appearance(page);
  await page.getByTestId("look-aura").click();
  await page.getByRole("button", { name: "Close settings" }).click();
  await expect(page.locator(".composer-aura")).toHaveCount(0);
  await page.reload();
  await expect(page.getByTestId("composer")).toBeVisible();
  await expect(page.locator(".composer-aura")).toHaveCount(0);
  expect(JSON.parse((await page.evaluate(() => localStorage.getItem("omher.look"))) ?? "{}").aura).toBe(false);
});

test("a bad saved look falls back to the defaults", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("omher.look", '{"palette":"neon","bubbles":"round","text":9}'));
  await open(page);
  await expect(page.locator("html")).toHaveAttribute("data-palette", "omh");
  await expect(page.locator("html")).toHaveAttribute("data-bubbles", "soft");
  await expect(page.locator("html")).toHaveAttribute("data-text", "small");
});

test("screenshots: the chat in several looks, and the Appearance page", async ({ page }) => {
  mkdirSync(SHOTS, { recursive: true });
  await page.setViewportSize({ width: 1200, height: 760 });
  await open(page);
  await page.getByTestId("composer").fill("Check the 502s please");
  await page.getByTestId("composer").press("Enter");
  await expect(page.getByTestId("bubble-bot").filter({ hasText: "expired keep-alive" })).toBeVisible({ timeout: 10_000 });
  await page.getByTestId("composer").blur();
  const set = (look: Record<string, string>, theme: string) =>
    page.evaluate(
      async ([l, t]) => {
        const m = await import(/* @vite-ignore */ "/src/state/store.ts");
        m.getStore().actions.setLook(l);
        m.getStore().actions.setTheme(t);
      },
      [look, theme] as const,
    );
  const looks: [string, Record<string, string>, string][] = [
    ["look-omh-soft-dark", { palette: "omh", bubbles: "soft", text: "small" }, "dark"],
    ["look-ocean-solid-dark", { palette: "ocean", bubbles: "solid", text: "small" }, "dark"],
    ["look-graphite-open-dark", { palette: "graphite", bubbles: "open", text: "medium" }, "dark"],
    ["look-sunset-soft-light", { palette: "sunset", bubbles: "soft", text: "small" }, "light"],
    ["look-forest-solid-light", { palette: "forest", bubbles: "solid", text: "small" }, "light"],
    ["look-rose-open-light", { palette: "rose", bubbles: "open", text: "medium" }, "light"],
    ["look-hermes-soft-dark", { palette: "hermes", bubbles: "soft", text: "small" }, "dark"],
    ["look-hermes-open-dark", { palette: "hermes", bubbles: "open", text: "small" }, "dark"],
    ["look-hermes-soft-light", { palette: "hermes", bubbles: "soft", text: "small" }, "light"],
    ["look-hermes-solid-light", { palette: "hermes", bubbles: "solid", text: "small" }, "light"],
  ];
  for (const [name, look, theme] of looks) {
    await set(look, theme);
    await page.waitForTimeout(350);
    await page.screenshot({ path: join(SHOTS, `${name}.png`) });
  }
  await set({ palette: "omh", bubbles: "soft", text: "small" }, "dark");
  await appearance(page);
  await page.waitForTimeout(300);
  await page.screenshot({ path: join(SHOTS, "appearance-dark.png") });
  await page.getByTestId("palette-hermes").click();
  await page.waitForTimeout(300);
  await page.screenshot({ path: join(SHOTS, "appearance-hermes-dark.png") });
  await page.getByTestId("theme-seg").getByRole("radio", { name: "Light" }).click();
  await page.waitForTimeout(300);
  await page.screenshot({ path: join(SHOTS, "appearance-hermes-light.png") });
});

test("the composer's snow is switched in Appearance: no control for it lies over the chat", async ({ page }) => {
  await open(page);
  await expect(page.locator(".composer-aura")).toHaveCount(1);
  await page.getByTestId("composer").hover();
  await expect(page.locator(".composer-stage > button")).toHaveCount(0);
  await appearance(page);
  await expect(page.getByTestId("look-aura")).toBeVisible();
});
