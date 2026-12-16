// A failed step says why, against the mock bridge's `/fail` turn (rule 57): the failed row has a red edge and a
// failure mark and opens to an Error block that shows its first 3 lines and "+N lines", expands, draws the colour codes
// in the theme's colours (both themes), copies all of it, also what the fold hides ("Copied" for 1.2 s), and a Raw
// toggle shows the text as it came. A step that worked has no chip; a failed step whose end carried no text is marked
// but does not open.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS || process.env.OMHER_SHOTS_DIR || "";

async function mock(op: string): Promise<void> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  await new Promise<void>((res) => {
    ws.onmessage = () => res();
    ws.send(JSON.stringify({ id: "x1", op }));
  });
  ws.close();
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

async function failedTurn(page: Page, theme: "dark" | "light") {
  await page.addInitScript((t) => localStorage.setItem("omher.theme", t), theme);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("composer").fill("/fail build it");
  await page.getByTestId("composer").press("Enter");
  const act = page.locator("[data-testid=activity][data-state=done]").last();
  await expect(act.getByTestId("activity-text")).toHaveText(/^2 of 3 steps failed · (<1s|\d+s)$/);
  await expect(act.getByTestId("activity-toggle")).toHaveAttribute("aria-expanded", "false");
  await expect(act.getByTestId("activity-jump-failure")).toHaveText("Jump to first failure");
  await act.getByTestId("activity-toggle").click();
  return act;
}

const token = (page: Page, name: string) =>
  page.evaluate((n) => {
    const s = document.createElement("span");
    s.style.color = `var(${n})`;
    document.body.appendChild(s);
    const c = getComputedStyle(s).color;
    s.remove();
    return c;
  }, name);

test("the Korean failure count fits in the collapsed summary at desktop widths", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("omher.lang", "ko"));
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("composer").fill("/fail 빌드 확인");
  await page.getByTestId("composer").press("Enter");
  const act = page.locator("[data-testid=activity][data-state=done]").last();
  const text = act.getByTestId("activity-text");
  await expect(text).toHaveText(/^단계 실패 2건 · 총 3단계 · (1초 미만|\d+초)$/);
  await expect(page.getByTestId("timeline").getByTestId("now-line-text")).toHaveText("응답 종료 · 단계 실패 2건");
  await page.evaluate(() => document.fonts.ready);
  for (const width of [892, 1250, 1600]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(act.getByTestId("activity-toggle")).toHaveAttribute("aria-expanded", "false");
    await expect(act.getByRole("button", { name: "첫 실패로 이동" })).toBeInViewport();
    await expect.poll(() => text.evaluate((el) => ({
      clippedX: el.scrollWidth > el.clientWidth,
      clippedY: el.scrollHeight > el.clientHeight,
    })), { message: `failure summary at ${width}px` }).toEqual({ clippedX: false, clippedY: false });
  }
});

for (const theme of ["dark", "light"] as const)
  test(`a failed step opens to why it failed, in the theme's colours (${theme})`, async ({ page, context }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    const act = await failedTurn(page, theme);
    const steps = act.getByTestId("activity-step");
    await expect(steps).toHaveCount(3);
    const [build, read, lint] = [steps.nth(0), steps.nth(1), steps.nth(2)];

    // the failed row: red edge, no chip, and right under it the line of why that reads as an error and that the turn
    // went on; the read that worked has neither
    await expect(build).toHaveAttribute("data-ok", "false");
    await expect(act.getByTestId("activity-step-error-chip")).toHaveCount(0);
    const danger = await token(page, "--danger");
    await expect(act.getByTestId("activity-icon")).toHaveCSS("color", danger);
    await expect(build.getByRole("img", { name: "Step failed" })).toHaveCSS("color", danger);
    await expect(read.getByRole("img", { name: "Step failed" })).toHaveCount(0);
    expect(await build.evaluate((el) => getComputedStyle(el).borderLeftColor)).toBe(danger);
    const why = act.getByTestId("activity-step-why");
    await expect(why).toHaveText(["error TS2322: Type 'string' is not assignable to type 'number'.", "no output"]);
    await expect(act.getByTestId("activity-step-recovery")).toHaveText(["↳ Work continued", "↳ No later step"]);
    await expect(read.getByTestId("activity-step-time")).not.toHaveText(/failed/);
    // failed with no text: "no output", and there is nothing to open
    await expect(lint).not.toHaveAttribute("role", "button");

    await expect(build).not.toBeFocused();
    await expect(build).toHaveAttribute("aria-expanded", "false");
    await act.getByTestId("activity-jump-failure").click();
    await expect(build).toBeFocused();
    await expect(build).toBeInViewport();
    await build.press("Space");
    await expect(build).toHaveAttribute("aria-expanded", "true");
    const block = act.getByTestId("activity-step-error-block");
    await expect(block).toBeVisible();
    await expect(block).toContainText("Error");
    await expect(block).toContainText("Earlier output was left out.");
    const text = block.getByTestId("activity-step-error-block-text");
    expect(await text.textContent()).toBe(
      "vite v7.1.0 building for production...\ntransforming (42) src/main.tsx\nerror TS2322: Type 'string' is not assignable to type 'number'.",
    );
    await expect(block.getByTestId("activity-step-error-block-more")).toHaveText("+4 lines");

    // colour codes: the theme's red for `31`, the theme's bold; nothing of the escape shows
    const red = text.locator("span", { hasText: /^error$/ });
    expect(await red.evaluate((el) => getComputedStyle(el).color)).toBe(await token(page, "--ansi-1"));
    expect(await text.locator("span", { hasText: "vite v7.1.0" }).evaluate((el) => Number(getComputedStyle(el).fontWeight))).toBeGreaterThan(600);
    await expect(text).not.toContainText("[31m");

    // copy while folded: the whole error, also the 4 lines the fold hides (rule 57)
    const copy = block.getByTestId("activity-step-error-block-copy");
    await copy.click();
    await expect(copy).toHaveAttribute("aria-label", "Copied");
    const folded = (await page.evaluate(() => navigator.clipboard.readText())).replace(/\r\n/g, "\n");
    expect(folded.split("\n")).toHaveLength(7);
    expect(folded.endsWith("Build failed in 1.2s")).toBe(true);
    await expect(copy).toHaveAttribute("aria-label", "Copy", { timeout: 2500 });

    // expand: all 7 lines, the 256-colour warning, no erase code shown
    await block.getByTestId("activity-step-error-block-more").click();
    await expect(block.getByTestId("activity-step-error-block-more")).toHaveText("Show less");
    expect((await text.textContent())!.split("\n")).toHaveLength(7);
    await expect(text).toContainText("Build failed in 1.2s");
    await expect(text).toContainText("VITE_MODE was read");
    // the 256-colour orange as sent on the dark theme; on white it is darkened, its hue kept, to 4.5:1
    const warn = await text.locator("span", { hasText: /^warning$/ }).evaluate((el) => getComputedStyle(el).color);
    if (theme === "dark") expect(warn).toBe("rgb(255, 135, 0)");
    else {
      const [r, g, b] = warn.match(/\d+/g)!.map(Number);
      const lin = (c: number) => (c / 255 <= 0.03928 ? c / 255 / 12.92 : ((c / 255 + 0.055) / 1.055) ** 2.4);
      const l = 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
      expect(1.05 / (l + 0.05)).toBeGreaterThanOrEqual(4.5);
      expect(r).toBeGreaterThan(g);
      expect(g).toBeGreaterThan(b);
    }
    if (SHOTS) {
      mkdirSync(SHOTS, { recursive: true });
      await act.screenshot({ path: join(SHOTS, `step-error-${theme}.png`) });
    }

    // copy: the text as it reads, "Copied" for 1.2 s
    await copy.click();
    await expect(copy).toHaveAttribute("aria-label", "Copied");
    const got = (await page.evaluate(() => navigator.clipboard.readText())).replace(/\r\n/g, "\n");
    expect(got.split("\n")).toHaveLength(7);
    expect(got).not.toContain("\x1b");
    expect(got.startsWith("vite v7.1.0 building")).toBe(true);
    await expect(copy).toHaveAttribute("aria-label", "Copy", { timeout: 2500 });

    // Raw: the text as it came, its escape character made visible; copy then copies it exactly
    await block.getByTestId("activity-step-error-block-raw").click();
    await expect(block).toHaveAttribute("data-raw", "true");
    await expect(text).toContainText("␛[31merror␛[39m");
    await copy.click();
    expect(await page.evaluate(() => navigator.clipboard.readText())).toContain("\x1b[31merror\x1b[39m");
  });

test("Copied shows for 1.2 seconds, then the button reads Copy again", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const act = await failedTurn(page, "dark");
  await act.getByTestId("activity-step").first().click();
  const copy = act.getByTestId("activity-step-error-block-copy");
  // measured in the page, when the label flips, so the test's own polling adds nothing
  await copy.evaluate((el) => {
    const w = window as unknown as { flips: { label: string | null; at: number }[] };
    w.flips = [];
    new MutationObserver(() => w.flips.push({ label: el.getAttribute("aria-label"), at: performance.now() })).observe(el, {
      attributes: true,
      attributeFilter: ["aria-label"],
    });
  });
  await copy.click();
  await expect(copy).toHaveAttribute("aria-label", "Copied");
  await expect(copy).toHaveAttribute("aria-label", "Copy", { timeout: 5000 });
  const flips = await page.evaluate(() => (window as unknown as { flips: { label: string | null; at: number }[] }).flips);
  expect(flips.map((f) => f.label)).toEqual(["Copied", "Copy"]);
  const held = flips[1].at - flips[0].at;
  // the timer is 1.2 s: never early; a slow runner may run it late, so the upper bound is generous
  expect(held).toBeGreaterThanOrEqual(1150);
  expect(held).toBeLessThan(3000);
});

test("only the newest 20 failed steps of a chat keep their text; an older one says so", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("composer").fill("/failmany");
  await page.getByTestId("composer").press("Enter");
  const act = page.locator("[data-testid=activity][data-state=done]").last();
  await expect(act.getByTestId("activity-text")).toHaveText(/^22 of 22 steps failed · (<1s|\d+s)$/);
  await act.getByTestId("activity-jump-failure").press("Enter");
  const steps = act.getByTestId("activity-step");
  await expect(steps).toHaveCount(22);
  await expect(steps.first()).toBeFocused();
  // Check after the row resize and bottom-follow hold, not only on the focus frame.
  await page.waitForTimeout(500);
  await expect(steps.first()).toBeInViewport({ ratio: 1 });
  // the oldest two: still a failed row that opens, to say its text is no longer kept
  await steps.nth(0).click();
  await expect(act.getByTestId("activity-step-error-dropped")).toHaveText(
    "Its text is no longer kept: a chat keeps it for its newest 20 failed steps only.",
  );
  await expect(act.getByTestId("activity-step-error-block-text")).toHaveCount(0);
  await steps.nth(0).click();
  // the third is among the newest 20
  await steps.nth(2).click();
  await expect(act.getByTestId("activity-step-error-block-text")).toHaveText("part2 failed");
  await expect(act.getByTestId("activity-step-error-dropped")).toHaveCount(0);
});
