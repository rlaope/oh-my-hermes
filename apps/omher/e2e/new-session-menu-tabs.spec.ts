// New session menu launcher (`session-menu`) across all sidebar tabs (#4358):
// All (`session-new`, `session-start`, ⌘N/Ctrl+N), Spaces (`spaces-new-terminal`, ⌘N/Ctrl+N),
// Bots (⌘N/Ctrl+N), Agents (⌘N/Ctrl+N), macOS Meta+N simulation (including repeat press while open),
// sidebar tab-switch dismissal, and narrow mobile drawer bounds.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { mock, mockResetHook, modKey, openApp } from "./term-find-helpers";

const SHOTS = process.env.OMHER_SHOTS || "";

test.beforeEach(mockResetHook(mock));

function trackErrors(page: Page) {
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(`pageerror: ${err.message}`));
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(`console.error: ${msg.text()}`);
  });
  return errors;
}

async function waitLauncherSettled(page: Page) {
  await expect(page.getByTestId("session-menu")).toHaveCount(1);
  await expect(page.getByTestId("session-menu")).toBeVisible();
  await page.waitForFunction(() =>
    [...document.querySelectorAll(".ss-launcher-veil, .ss-launcher-dlg")].every((el) =>
      el.getAnimations().every((a) => a.playState !== "running"),
    ),
  );
}

async function expectLauncherInViewport(page: Page) {
  const info = await page.evaluate(() => {
    const dlg = document.querySelector<HTMLElement>('[data-testid="session-menu"]');
    if (!dlg) return null;
    const r = dlg.getBoundingClientRect();
    return {
      left: r.left,
      top: r.top,
      right: r.right,
      bottom: r.bottom,
      width: r.width,
      height: r.height,
      vw: window.innerWidth,
      vh: window.innerHeight,
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
  expect(info).not.toBeNull();
  expect(info!.width).toBeGreaterThan(0);
  expect(info!.height).toBeGreaterThan(0);
  expect(info!.left).toBeGreaterThanOrEqual(0);
  expect(info!.top).toBeGreaterThanOrEqual(0);
  expect(info!.right).toBeLessThanOrEqual(info!.vw + 0.5);
  expect(info!.bottom).toBeLessThanOrEqual(info!.vh + 0.5);
  expect(info!.overflowX).toBeLessThanOrEqual(0.5);
}

async function saveShot(page: Page, name: string) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  await page.screenshot({ path: join(SHOTS, name) });
}

test("All tab: session-start, session-new, and shortcut open the launcher and restore focus", async ({ page }) => {
  const errors = trackErrors(page);
  await openApp(page);
  const mod = await modKey(page);

  // Empty TERMINALS state uses session-start.
  const startBtn = page.getByTestId("session-start");
  await startBtn.click();
  await waitLauncherSettled(page);
  await expect(startBtn).toHaveAttribute("aria-expanded", "true");
  await expectLauncherInViewport(page);
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("session-menu")).toHaveCount(0);
  await expect(startBtn).toBeFocused();

  // Start one terminal so session-new is mounted in All.
  await startBtn.click();
  await waitLauncherSettled(page);
  await page.getByTestId("session-agent-shell").click();
  await expect(page.getByTestId("terminal")).toBeVisible();

  const plusBtn = page.getByTestId("session-new");
  await plusBtn.click();
  await waitLauncherSettled(page);
  await expect(plusBtn).toHaveAttribute("aria-expanded", "true");
  await expectLauncherInViewport(page);
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("session-menu")).toHaveCount(0);
  await expect(plusBtn).toBeFocused();

  // Platform shortcut opens the launcher in All (outside xterm so Ctrl+N is not reserved for the shell on Linux/Win).
  await page.getByTestId("sidebar").click({ position: { x: 120, y: 12 } });
  await page.keyboard.press(`${mod}+n`);
  await waitLauncherSettled(page);
  await expectLauncherInViewport(page);
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("session-menu")).toHaveCount(0);

  expect(errors).toEqual([]);
});

test("Spaces tab: header + opens menu, restores focus, and starts a terminal under that Space", async ({ page }) => {
  const errors = trackErrors(page);
  await openApp(page);
  const mod = await modKey(page);

  await page.getByTestId("sidebar-mode-spaces").click();
  await expect(page.getByTestId("sidebar")).toHaveAttribute("data-mode", "spaces");
  await expect(page.getByTestId("spaces-list")).toBeVisible();

  const spacesPlus = page.getByTestId("spaces-new-terminal");
  await spacesPlus.click();
  await waitLauncherSettled(page);
  await expect(spacesPlus).toHaveAttribute("aria-expanded", "true");
  await expectLauncherInViewport(page);
  await saveShot(page, "spaces-plus.png");

  // Escape closes and restores focus to spaces-new-terminal.
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("session-menu")).toHaveCount(0);
  await expect(spacesPlus).toHaveAttribute("aria-expanded", "false");
  await expect(spacesPlus).toBeFocused();

  // Shortcut opens menu in Spaces.
  await page.getByTestId("sidebar").click({ position: { x: 120, y: 12 } });
  await page.keyboard.press(`${mod}+n`);
  await waitLauncherSettled(page);
  await expectLauncherInViewport(page);
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("session-menu")).toHaveCount(0);

  // Starting a terminal in /w/alpha from Spaces header + lists it under that Space.
  await page.evaluate(() => {
    (window as unknown as { __omherPickFolder: string }).__omherPickFolder = "/w/alpha";
  });
  await spacesPlus.click();
  await waitLauncherSettled(page);
  await page.getByTestId("session-folder").click();
  await page.getByTestId("session-choose").click();
  await expect(page.getByTestId("session-folder")).toHaveAttribute("title", "/w/alpha");
  await page.getByTestId("session-agent-shell").click();
  await expect(page.getByTestId("terminal")).toBeVisible();
  await expect(page.getByTestId("sidebar")).toHaveAttribute("data-mode", "spaces");
  await expect(page.locator('[data-testid="space-group"][data-cwd="/w/alpha"]')).toBeVisible();
  await expect(page.locator('[data-testid="space-group"][data-cwd="/w/alpha"] [data-testid^="space-term-"]')).toHaveCount(1);

  expect(errors).toEqual([]);
});

test("Bots and Agents tabs: shortcut opens launcher and closes on Escape or outside click", async ({ page }) => {
  const errors = trackErrors(page);
  await openApp(page);
  const mod = await modKey(page);

  for (const [tab, shotName] of [
    ["bots", "bots-cmd-n.png"],
    ["agents", "agents-cmd-n.png"],
  ] as const) {
    await page.getByTestId(`sidebar-mode-${tab}`).click();
    await expect(page.getByTestId("sidebar")).toHaveAttribute("data-mode", tab);
    await page.getByTestId("sidebar").click({ position: { x: 120, y: 12 } });
    await page.keyboard.press(`${mod}+n`);
    await waitLauncherSettled(page);
    await expectLauncherInViewport(page);
    await saveShot(page, shotName);

    await page.keyboard.press("Escape");
    await expect(page.getByTestId("session-menu")).toHaveCount(0);

    // Reopen and dismiss via outside click on the backdrop veil.
    await page.keyboard.press(`${mod}+n`);
    await waitLauncherSettled(page);
    await page.getByTestId("session-launcher-veil").click({ position: { x: 10, y: 10 } });
    await expect(page.getByTestId("session-menu")).toHaveCount(0);
  }

  expect(errors).toEqual([]);
});

test("macOS Meta+N opens launcher in All, Spaces, Bots, and Agents without remounting on repeat", async ({ page }) => {
  const errors = trackErrors(page);
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "platform", { configurable: true, get: () => "MacIntel" });
  });
  await openApp(page);

  for (const [modeTestId, modeName] of [
    ["sidebar-mode-all", "classic"],
    ["sidebar-mode-spaces", "spaces"],
    ["sidebar-mode-bots", "bots"],
    ["sidebar-mode-agents", "agents"],
  ] as const) {
    await page.getByTestId(modeTestId).click();
    await expect(page.getByTestId("sidebar")).toHaveAttribute("data-mode", modeName);
    await page.getByTestId("sidebar").click({ position: { x: 120, y: 12 } });
    await page.keyboard.press("Meta+n");
    await waitLauncherSettled(page);
    await expectLauncherInViewport(page);

    // Pressing Meta+N again while open keeps the single launcher and preserves typed filter text.
    const filter = page.getByTestId("session-filter");
    await filter.fill("clau");
    await page.keyboard.press("Meta+n");
    await expect(page.getByTestId("session-menu")).toHaveCount(1);
    await expect(filter).toHaveValue("clau");

    // First Escape clears the non-empty filter input; second Escape closes the dialog.
    await page.keyboard.press("Escape");
    await expect(filter).toHaveValue("");
    await expect(page.getByTestId("session-menu")).toHaveCount(1);
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("session-menu")).toHaveCount(0);
  }

  expect(errors).toEqual([]);
});

test("switching sidebar tabs closes an open launcher", async ({ page }) => {
  const errors = trackErrors(page);
  await openApp(page);

  await page.getByTestId("sidebar-mode-spaces").click();
  await expect(page.getByTestId("sidebar")).toHaveAttribute("data-mode", "spaces");
  await page.getByTestId("spaces-new-terminal").click();
  await waitLauncherSettled(page);

  await page.evaluate(() => {
    window.dispatchEvent(new CustomEvent("omher:sidebar-tab", { detail: "bots" }));
  });
  await expect(page.getByTestId("sidebar")).toHaveAttribute("data-mode", "bots");
  await expect(page.getByTestId("session-menu")).toHaveCount(0);

  expect(errors).toEqual([]);
});

test.describe("narrow mobile drawer", () => {
  test.use({ hasTouch: true, isMobile: true, viewport: { width: 375, height: 812 } });

  test("Spaces header + opens launcher cleanly inside viewport bounds", async ({ page }) => {
    const errors = trackErrors(page);
    await openApp(page);

    await page.getByTestId("menu").tap();
    await expect(page.getByTestId("sidebar")).toBeVisible();
    await page.getByTestId("sidebar-mode-spaces").tap();
    await expect(page.getByTestId("sidebar")).toHaveAttribute("data-mode", "spaces");

    const spacesPlus = page.getByTestId("spaces-new-terminal");
    await spacesPlus.tap();
    await waitLauncherSettled(page);
    await expect(spacesPlus).toHaveAttribute("aria-expanded", "true");
    await expectLauncherInViewport(page);
    await saveShot(page, "spaces-narrow.png");

    await page.keyboard.press("Escape");
    await expect(page.getByTestId("session-menu")).toHaveCount(0);

    expect(errors).toEqual([]);
  });
});
