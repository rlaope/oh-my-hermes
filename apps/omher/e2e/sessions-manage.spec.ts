// Finding, opening and switching sessions (DAG omher-sessions/manage): the row's right-click menu, the sidebar search
// over sessions, ⌘N / ⌘⇧] / ⌘⇧[, and the asks count.
import { expect, test, type Page } from "@playwright/test";

test.skip(true, "chat-mode CLI sessions replaced by bot threads (2026-11-16: terminals kept)");

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const CLAUDE_SESSION = "11111111-2222-4333-8444-555555555555"; // the mock Claude Code's session id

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

type Call = { op: string; cwd?: string; agent?: string; resume?: string };
const calls = (page: Page) => page.evaluate(() => ((window as unknown as { __omherSessionCalls?: Call[] }).__omherSessionCalls ?? []) as Call[]);
const rows = (page: Page) => page.locator("[data-testid=session-list] .ss-row");
/** ⌘ or Ctrl, as the page reads navigator.platform. */
const modKey = async (page: Page) => ((await page.evaluate(() => /Mac/.test(navigator.platform))) ? "Meta" : "Control");

async function open(page: Page, recent: { agent: string; cwd: string; at: number }[] = []) {
  await page.addInitScript((r) => {
    localStorage.setItem("omher.sessions.recent", JSON.stringify(r));
    localStorage.removeItem("omher.sessions.titles");
    localStorage.removeItem("omher.resume");
  }, recent);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
}

/** A Claude Code chat in `folder`, started by `first`. */
async function start(page: Page, folder: string, first: string) {
  await page.evaluate((f) => ((window as unknown as { __omherPickFolder: string }).__omherPickFolder = f), folder);
  await page.getByTestId("session-new").click();
  await page.getByTestId("session-agent-claude").click();
  await page.getByTestId("session-folder").click();
  await page.getByTestId("session-choose").click();
  await page.getByTestId("composer").fill(first);
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("session-chat")).not.toHaveAttribute("data-draft", "true");
  await expect(page.getByTestId("session-status")).toHaveText("Ready");
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("the row menu: reveal and terminal take the folder, copy takes the conversation id, new session here, keyboard", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await open(page);
  await start(page, "/home/you/code/web-app", "Fix the login redirect");
  const row = rows(page).first();
  await row.click({ button: "right" });
  const menu = page.getByTestId("session-row-menu");
  await expect(menu.getByRole("menuitem")).toHaveText(["Rename", /^Show in (Finder|Explorer|file manager)$/, "Open in Terminal", "Copy conversation id", "New session here", "Close session"]);
  // the first item has the focus; arrows move, End and Home jump, Esc closes
  await expect(menu.getByTestId("session-rename")).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(menu.getByTestId("session-reveal")).toBeFocused();
  await page.keyboard.press("End");
  await expect(menu.getByTestId("session-menu-close")).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(menu.getByTestId("session-rename")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);

  // Reveal, then Open in Terminal: the shell gets only the folder
  await row.click({ button: "right" });
  await menu.getByTestId("session-reveal").click();
  await row.click({ button: "right" });
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("ArrowDown");
  await expect(menu.getByTestId("session-system-terminal")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect.poll(async () => (await calls(page)).filter((c) => c.op === "reveal" || c.op === "terminal")).toEqual([
    { op: "reveal", cwd: "/home/you/code/web-app" },
    { op: "terminal", cwd: "/home/you/code/web-app" },
  ]);

  // Copy conversation id
  await row.click({ button: "right" });
  await menu.getByTestId("session-copy-id").click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(CLAUDE_SESSION);

  // New session here: a draft on Claude Code in the same folder, opened at once
  await row.click({ button: "right" });
  await menu.getByTestId("session-new-here").click();
  await expect(rows(page)).toHaveCount(2);
  await expect(page.getByTestId("session-chat")).toHaveAttribute("data-draft", "true");
  await expect(rows(page).first().getByTestId("session-name")).toHaveText("New session");
  await expect(rows(page).first().getByTestId("session-sub")).toHaveText("~/code/web-app");
});

test("a session with no conversation id yet has no Copy item", async ({ page }) => {
  await open(page);
  // a terminal session reports no conversation id
  await page.evaluate(() => ((window as unknown as { __omherPickFolder: string }).__omherPickFolder = "/home/you/code/api"));
  await page.getByTestId("session-new").click();
  await page.getByTestId("session-agent-codex").click();
  await page.getByTestId("session-folder").click();
  await page.getByTestId("session-choose").click();
  await page.getByTestId("session-way-terminal").click();
  await page.getByTestId("session-go").click();
  await expect(page.getByTestId("terminal")).toBeVisible();
  await rows(page).first().click({ button: "right" });
  await expect(page.getByTestId("session-row-menu").getByRole("menuitem")).toHaveText(["Rename", /^Show in /, "Open in Terminal", "New session here", "Close session"]);
});

test("the sidebar search filters sessions by name and folder, and says when none match", async ({ page }) => {
  await open(page);
  await start(page, "/home/you/code/web-app", "Fix the login redirect");
  await start(page, "/home/you/code/api", "Add rate limits");
  await expect(rows(page)).toHaveCount(2);
  const search = page.getByRole("searchbox", { name: "Search bots and terminals" });
  await search.fill("login");
  await expect(rows(page)).toHaveCount(1);
  await expect(rows(page).first().getByTestId("session-name")).toHaveText("Fix the login redirect");
  await search.fill("API");
  await expect(rows(page)).toHaveCount(1);
  await expect(rows(page).first().getByTestId("session-name")).toHaveText("Add rate limits");
  await search.fill("nothing-like-this");
  await expect(rows(page)).toHaveCount(0);
  await expect(page.getByTestId("session-none-match")).toHaveText("No session matches “nothing-like-this”");
  // Esc clears it: both come back
  await search.press("Escape");
  await expect(rows(page)).toHaveCount(2);
});

for (const theme of ["dark", "light"] as const) {
  test(`a search that matches no bot leaves BOTS at its one line and SESSIONS right under it (${theme})`, async ({ page }) => {
    await page.addInitScript((t) => localStorage.setItem("omher.theme", t), theme);
    await open(page);
    await start(page, "/home/you/code/web-app", "Fix the login redirect");
    await page.getByTestId("bot-search").fill("web-app");
    const empty = page.getByTestId("side-bots").locator(".bot-empty");
    await expect(empty).toHaveText("No bot named “web-app”");
    await expect(rows(page)).toHaveCount(1);
    const gap = await page.evaluate(() => {
      const line = document.querySelector("[data-testid=side-bots] .bot-empty")!.getBoundingClientRect();
      const head = document.querySelector("[data-testid=side-sessions] .side-sh")!.getBoundingClientRect();
      return head.top - line.bottom;
    });
    // the line is above TERMINALS, not drawn under it (a 0px BOTS section put it there and the gap went negative)
    expect(gap).toBeGreaterThanOrEqual(0);
    expect(gap).toBeLessThanOrEqual(24);
    await expect(empty).toBeInViewport();
    const covered = await page.evaluate(() => {
      const r = document.querySelector("[data-testid=side-bots] .bot-empty")!.getBoundingClientRect();
      const hit = document.elementFromPoint(r.left + 20, r.top + r.height / 2);
      return !hit?.closest(".bot-empty");
    });
    expect(covered).toBe(false);
  });
}

test("⌘N opens the + menu; ⌘⇧] and ⌘⇧[ move between sessions; nothing while a Korean word is composing", async ({ page }) => {
  await open(page);
  const mod = await modKey(page);
  await start(page, "/home/you/code/web-app", "First");
  await start(page, "/home/you/code/api", "Second");
  // the newest is on top and open
  const names = rows(page).getByTestId("session-name");
  await expect(names).toHaveText(["Second", "First"]);
  await page.locator("body").click({ position: { x: 640, y: 12 } });
  await page.keyboard.press(`${mod}+Shift+BracketRight`);
  await expect(rows(page).nth(1)).toHaveClass(/active/);
  await page.keyboard.press(`${mod}+Shift+BracketRight`);
  await expect(rows(page).nth(0)).toHaveClass(/active/);
  await page.keyboard.press(`${mod}+Shift+BracketLeft`);
  await expect(rows(page).nth(1)).toHaveClass(/active/);
  // from a bot's chat, ⌘⇧] opens the first session
  await page.getByTestId("bot-kami").click();
  await page.keyboard.press(`${mod}+Shift+BracketRight`);
  await expect(rows(page).nth(0)).toHaveClass(/active/);

  await page.keyboard.press(`${mod}+n`);
  await expect(page.getByTestId("session-menu")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("session-menu")).toHaveCount(0);
  // ⌘T is the same menu on macOS, like a new tab; Ctrl+T elsewhere stays the program's
  await page.keyboard.press(`${mod}+t`);
  await expect(page.getByTestId("session-menu")).toHaveCount(mod === "Meta" ? 1 : 0);
  if (mod === "Meta") {
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("session-menu")).toHaveCount(0);
  }

  // an IME composition's keydown (isComposing) is never a shortcut
  await page.evaluate((m) => {
    const init = { key: "n", code: "KeyN", bubbles: true, cancelable: true, isComposing: true, metaKey: m === "Meta", ctrlKey: m === "Control" };
    document.querySelector('[data-testid="composer"]')?.dispatchEvent(new KeyboardEvent("keydown", init));
  }, mod);
  await expect(page.getByTestId("session-menu")).toHaveCount(0);
});

test("the asks count follows the approvals and questions waiting", async ({ page }) => {
  await open(page);
  await expect.poll(() => page.evaluate(() => (window as unknown as { __omherBadge?: number }).__omherBadge)).toBe(0);
  // a chat whose first message asks for an approval: it waits on the person ("Needs you"), not Ready
  await page.evaluate(() => ((window as unknown as { __omherPickFolder: string }).__omherPickFolder = "/home/you/code/web-app"));
  await page.getByTestId("session-new").click();
  await page.getByTestId("session-agent-claude").click();
  await page.getByTestId("session-folder").click();
  await page.getByTestId("session-choose").click();
  await page.getByTestId("composer").fill("/approve");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("session-status")).toHaveText("Needs you");
  await expect.poll(() => page.evaluate(() => (window as unknown as { __omherBadge?: number }).__omherBadge)).toBe(1);
  await page.getByTestId("card-approval").getByRole("button", { name: "Allow once" }).click();
  await expect.poll(() => page.evaluate(() => (window as unknown as { __omherBadge?: number }).__omherBadge)).toBe(0);
});
