// A failed step says why, against the mock bridge's `/fail` turn (rule 55): the failed row has a red edge and an
// "error" chip and opens to an Error block that shows its first 3 lines and "+N lines", expands, draws the colour codes
// in the theme's colours (both themes), copies what it shows ("Copied" for 1.2 s), and a Raw toggle shows the text as
// it came. A step that worked has no chip; a failed step whose end carried no text is marked but does not open.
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

for (const theme of ["dark", "light"] as const)
  test(`a failed step opens to why it failed, in the theme's colours (${theme})`, async ({ page, context }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    const act = await failedTurn(page, theme);
    const steps = act.getByTestId("activity-step");
    await expect(steps).toHaveCount(3);
    const [build, read, lint] = [steps.nth(0), steps.nth(1), steps.nth(2)];

    // the failed row: red edge, chip, its time in words; the read that worked has neither
    await expect(build).toHaveAttribute("data-ok", "false");
    await expect(build.getByTestId("activity-step-error-chip")).toBeVisible();
    const danger = await token(page, "--danger");
    expect(await build.evaluate((el) => getComputedStyle(el).borderLeftColor)).toBe(danger);
    await expect(read.getByTestId("activity-step-error-chip")).toHaveCount(0);
    // failed with no text: marked, but there is nothing to open
    await expect(lint.getByTestId("activity-step-error-chip")).toBeVisible();
    await expect(lint).not.toHaveAttribute("role", "button");

    await build.click();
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

    // expand: all 7 lines, the 256-colour warning, the masked token as the bridge sent it, no erase code shown
    await block.getByTestId("activity-step-error-block-more").click();
    await expect(block.getByTestId("activity-step-error-block-more")).toHaveText("Show less");
    expect((await text.textContent())!.split("\n")).toHaveLength(7);
    await expect(text).toContainText("Build failed in 1.2s");
    await expect(text).toContainText("token=••••");
    expect(await text.locator("span", { hasText: /^warning$/ }).evaluate((el) => getComputedStyle(el).color)).toBe("rgb(255, 135, 0)");
    if (SHOTS) {
      mkdirSync(SHOTS, { recursive: true });
      await act.screenshot({ path: join(SHOTS, `step-error-${theme}.png`) });
    }

    // copy: the text as it reads, "Copied" for 1.2 s
    const copy = block.getByTestId("activity-step-error-block-copy");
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
  await copy.click();
  await expect(copy).toHaveAttribute("aria-label", "Copied");
  const t0 = Date.now();
  await expect(copy).toHaveAttribute("aria-label", "Copy", { timeout: 3000 });
  const held = Date.now() - t0;
  expect(held).toBeGreaterThan(900);
  expect(held).toBeLessThan(1500);
});
