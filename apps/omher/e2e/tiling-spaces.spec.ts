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
  await expect(page.getByTestId("spaces-list")).toBeVisible();
  await expect(page.getByTestId("side-bots")).toHaveCount(0);

  // Toggle optional Space Rail on and click a space badge
  await page.getByTestId("sidebar-rail-toggle").click();
  await expect(page.getByTestId("space-rail")).toBeVisible();
  await expect(page.getByTestId("space-rail").locator(".sr-item")).toHaveCount(2);

  // Switch back to All
  await page.getByTestId("sidebar-mode-all").click();
  await expect(page.getByTestId("sidebar")).toHaveAttribute("data-mode", "classic");
});

test("the Agents tab draws each agent as its own two-line row under a state heading", async ({ page }) => {
  await openApp(page);
  const id = await start(page, "/w/alpha", "claude");
  await expect(term(page, id)).toBeVisible();
  await page.getByTestId("sidebar-mode-agents").click();
  await expect(page.getByTestId("sidebar")).toHaveAttribute("data-mode", "agents");

  const inbox = page.getByTestId("agent-inbox");
  const own = page.getByTestId(`ai-row-term-${id}`);
  await expect(own).toHaveAttribute("aria-current", "page");
  const box = async (l: ReturnType<Page["locator"]>) => (await l.boundingBox())!;
  const list = await box(inbox);
  const rows = inbox.locator(".ai-row");
  expect(await rows.count()).toBeGreaterThan(1);
  for (const row of await rows.all()) {
    const [r, dot, name, meta] = [await box(row), await box(row.locator(".ai-dot")), await box(row.locator(".ai-name")), await box(row.locator(".ai-meta"))];
    expect(r.width).toBeGreaterThan(list.width - 24); // a full-width row, not words run together
    expect(meta.y).toBeGreaterThanOrEqual(name.y + name.height); // the detail on its own line under the name
    expect(dot.width).toBeGreaterThan(5); // the state's dot is drawn, left of the name
    expect(dot.x + dot.width).toBeLessThan(name.x);
  }
  // the heading's count stands apart from its word
  const head = inbox.locator(".ai-sec-h").first();
  const [word, count] = [await box(head.locator("span").first()), await box(head.locator(".ai-sec-n"))];
  expect(count.x).toBeGreaterThan(word.x + word.width + 8);
  // the open one stands out from the others, and a working agent's dot from an idle one's
  const bg = (l: ReturnType<Page["locator"]>) => l.evaluate((e) => getComputedStyle(e).backgroundColor);
  expect(await bg(inbox.locator(".ai-dot.working").first())).not.toBe(await bg(inbox.locator(".ai-dot.idle").first()));
  await expect(inbox).toHaveCSS("overflow-y", "auto"); // a long list scrolls inside the sidebar
  expect(await bg(own)).not.toBe(await bg(inbox.locator(".ai-row:not(.active)").first()));
  if (process.env.OMHER_SHOTS) await page.screenshot({ path: `${process.env.OMHER_SHOTS}/agents-tab.png` });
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

const MOCK_PORT = Number(process.env.OMHER_MOCK_PORT || 5308);
async function mockCall<T = Record<string, unknown>>(op: string, params: Record<string, unknown> = {}): Promise<T> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK_PORT}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<Record<string, unknown>>((res) => {
    ws.onmessage = (e) => res(JSON.parse(String(e.data)));
    ws.send(JSON.stringify({ id: "x1", op, ...params }));
  });
  ws.close();
  return (reply.result ?? reply) as T;
}

test("Spaces lists Hermes project threads alongside terminals, starts new threads in the project folder, and moves threads", async ({ page }) => {
  await mock("mock.projects", {
    bot: "kami",
    supported: true,
    projects: [
      { id: "p-fit", name: "Fitness App", path: "/w/fitness", folders: ["/w/fitness"], is_auto: false },
      { id: "p-shop", name: "Shop Website", path: "/w/shop", folders: ["/w/shop"], is_auto: false },
    ],
    session_projects: {},
  });
  await mock("mock.threads", {
    bot: "kami",
    threads: [
      { title: "Log workout screen", cwd: "/w/fitness", ago: 120 },
      { title: "Checkout totals", cwd: "/w/shop", ago: 60 },
      { title: "Loose brainstorm", cwd: "", ago: 10 },
    ],
  });

  await openApp(page);
  await page.getByTestId("sidebar-mode-spaces").click();
  await expect(page.getByTestId("spaces-list")).toBeVisible();

  const groups = page.getByTestId("space-group");
  await expect(groups).toHaveCount(3);
  await expect(groups.nth(2)).toContainText("No project");

  // Open Fitness App Space page and start a new thread in its folder
  const fitGroup = groups.filter({ hasText: "Fitness App" });
  const shopGroup = groups.filter({ hasText: "Shop Website" });
  await expect(fitGroup).toContainText("Log workout screen");
  await fitGroup.getByTestId("space-open").click();
  await expect(page.getByTestId("space-page")).toBeVisible();
  await expect(page.getByTestId("space-page-title")).toHaveText("Fitness App");

  await page.getByTestId("space-page-new-thread").click();
  await expect(page.getByTestId("thread-chat")).toHaveAttribute("data-thread", /^(?!pending-)/);
  const createdThread = await page.getByTestId("thread-chat").getAttribute("data-thread");
  expect(createdThread).toBeTruthy();

  const callsAfterCreate = await mockCall<{ calls: { op: string; params?: Record<string, unknown> }[] }>("mock.calls");
  expect(callsAfterCreate.calls.some((c) => c.op === "thread.create" && c.params?.cwd === "/w/fitness")).toBe(true);
  await expect(fitGroup.getByTestId(`space-thread-${createdThread}`)).toBeVisible();

  // Move the open thread to Shop Website via Move to project…
  await page.getByTestId("thread-head-right").getByTestId(`thread-move-${createdThread}`).click();
  await expect(page.getByTestId("thread-move-menu")).toBeVisible();
  await page.getByTestId("thread-move-target-p-shop").click();

  await expect(shopGroup.getByTestId(`space-thread-${createdThread}`)).toBeVisible();
  await expect(fitGroup.getByTestId(`space-thread-${createdThread}`)).toHaveCount(0);

  // Switching sidebar tabs keeps the open thread chat untouched
  await page.getByTestId("sidebar-mode-all").click();
  await expect(page.getByTestId("thread-chat")).toHaveAttribute("data-thread", createdThread!);
  await page.getByTestId("sidebar-mode-spaces").click();
  await expect(page.getByTestId("thread-chat")).toHaveAttribute("data-thread", createdThread!);
});
