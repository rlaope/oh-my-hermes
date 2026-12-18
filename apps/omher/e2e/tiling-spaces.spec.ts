// New Hyprland/Herdr-inspired UX: neutral Space badges & worktree nesting, All/Spaces/Agents sidebar switcher,
// optional Space Rail, Goto Picker (⌘P / Ctrl+Shift+P), smart auto-split (⌘⇧\), and active focus border.
import { expect, test, type Page } from "@playwright/test";
import { mock, openApp } from "./term-find-helpers";

type Sessions = { startTerminal(a: string, cwd: string): string };
const start = (page: Page, cwd: string, agent = "shell") =>
  page.evaluate(([c, a]) => (window as unknown as { __omherSessions: Sessions }).__omherSessions.startTerminal(a, c), [cwd, agent] as const);
const term = (page: Page, id: string) => page.locator(`[data-testid="terminal"][data-session="${id}"]`);
const isMac = (page: Page) => page.evaluate(() => /Mac|iPhone|iPad/.test(navigator.platform));

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("neutral Space badges replace yellow folders and nest git worktrees under their parent Space", async ({ page }) => {
  await openApp(page);
  const a = await start(page, "/w/oh-my-hermes");
  await expect(term(page, a).locator(".xterm-rows")).toContainText("(mock)");
  const b = await start(page, "/w/oh-my-hermes-worktrees/feat/demo");
  await expect(term(page, b).locator(".xterm-rows")).toContainText("(mock)");

  const parent = page.locator('[data-testid="term-group"][data-cwd="/w/oh-my-hermes"]');
  await expect(parent.locator('.tg-ic .tg-space-badge[data-space-icon="true"]')).toBeVisible();
  await expect(parent.locator(".tg-ic .tg-space-badge svg")).toHaveCount(1);
  // Worktree is nested inside the parent Space group
  await expect(parent.locator('[data-testid="term-worktree-group"]')).toHaveCount(1);
  await expect(parent.locator('[data-testid="term-worktree-group"]')).toContainText("demo");
});

test("Sidebar switches cleanly between All, Spaces, and Bots views and toggles the 36px Space Rail", async ({ page }) => {
  await openApp(page);
  const a = await start(page, "/w/alpha");
  await expect(term(page, a).locator(".xterm-rows")).toContainText("(mock)");
  const b = await start(page, "/w/beta");
  await expect(term(page, b).locator(".xterm-rows")).toContainText("(mock)");

  // Switch to Bots-only view (Bots + Rooms, no Terminals)
  await page.getByTestId("sidebar-mode-bots").click();
  await expect(page.getByTestId("sidebar")).toHaveAttribute("data-mode", "bots");
  await expect(page.getByTestId("side-bots")).toBeVisible();
  await expect(page.getByTestId("side-sessions")).toHaveCount(0);

  // Switch to Spaces-only view
  await page.getByTestId("sidebar-mode-spaces").click();
  await expect(page.getByTestId("sidebar")).toHaveAttribute("data-mode", "spaces");
  await expect(page.getByTestId("session-list")).toBeVisible();
  await expect(page.getByTestId("side-bots")).toHaveCount(0);

  // Toggle optional Space Rail on and click a space badge
  await page.getByTestId("sidebar-rail-toggle").click();
  await expect(page.getByTestId("space-rail")).toBeVisible();
  await expect(page.getByTestId("space-rail").locator(".sr-item")).toHaveCount(2);

  // Switch back to All
  await page.getByTestId("sidebar-mode-all").click();
  await expect(page.getByTestId("sidebar")).toHaveAttribute("data-mode", "classic");
});

test("Goto Picker (⌘P / Ctrl+Shift+P) opens, filters, and jumps to a Space", async ({ page }) => {
  await openApp(page);
  const a = await start(page, "/w/alpha");
  await expect(term(page, a).locator(".xterm-rows")).toContainText("(mock)");
  const b = await start(page, "/w/beta");
  await expect(term(page, b).locator(".xterm-rows")).toContainText("(mock)");

  // Currently on beta; open Goto Picker and jump to alpha
  const mod = (await isMac(page)) ? "Meta+p" : "Control+Shift+P";
  await page.keyboard.press(mod);
  const dialog = page.getByTestId("goto-picker");
  await expect(dialog).toBeVisible();
  const input = page.getByTestId("goto-input");
  await expect(input).toBeFocused();
  await input.fill("alpha");
  await page.keyboard.press("Enter");
  await expect(dialog).toHaveCount(0);
  await expect(term(page, a)).toBeVisible();
});

test("smart auto-split (⌘⇧\\) splits the wide pane into two with active focus border", async ({ page }) => {
  await openApp(page);
  const a = await start(page, "/w/alpha");
  await expect(term(page, a).locator(".xterm-rows")).toContainText("(mock)");

  await term(page, a).locator(".xterm-helper-textarea").focus();
  const key = (await isMac(page)) ? "Meta+Shift+Backslash" : "Control+Shift+Backslash";
  await page.keyboard.press(key);

  const split = page.getByTestId("session-split");
  await expect(split).toBeVisible();
  await expect(split).toHaveAttribute("data-panes", "2");
  await expect(split).toHaveAttribute("data-focus-border", "true");
  await expect(page.getByTestId("split-pane")).toHaveCount(2);
});
