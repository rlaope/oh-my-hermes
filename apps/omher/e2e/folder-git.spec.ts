// TERMINALS folder headers' git state (BOUNDARY rule 62), against the mock bridge's `term.git_stamps` and
// `term.git_status` (mock.git sets each folder's state and moves its stamp):
// 1. a repository with changes and an upstream it is ahead of and behind shows `branch ±N ↑a ↓b`, the hover spells
//    them out; a detached one shows its short commit; a clean one with no upstream its branch alone; a folder that is
//    not a repository shows nothing (not even a branch), and a long branch name is cut in the middle;
// 2. a change (the stamp moves) is read again and shown; a read that fails shows nothing, and the HEAD branch the
//    desktop app reads stays;
// 3. Settings › Terminal "Git state on folders" is on by default, is found by Settings search, and off asks the bridge
//    nothing more and falls back to the HEAD branch; a hidden window asks nothing;
// in both themes. Shots: e2e/__shots__/ (git-ignored), or OMHER_SHOTS=<dir>: folder-git-{dark,light}.png.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS || join(dirname(fileURLToPath(import.meta.url)), "__shots__");
const SHOP = "/home/you/code/shop";
const LIB = "/home/you/code/lib";
const SITE = "/home/you/code/site";
const NOTES = "/home/you/notes";
const LONG = "/home/you/code/long";
const FOLDERS = [SHOP, LIB, SITE, NOTES, LONG];
const OID = "3e3f4c1";

const state = (o: Record<string, unknown>) => ({ branch: "main", commit: OID, upstream: null, ahead: null, behind: null, changed: 0, more: false, ...o });

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => res(JSON.parse(String(m.data)));
    ws.send(JSON.stringify({ id: "fg1", op, ...params }));
  });
  ws.close();
  return reply.result;
}

const gitCalls = async () => ((await mock("mock.calls")).calls as { op: string; params: Record<string, unknown> }[]).filter((c) => c.op.startsWith("term.git_"));

async function open(page: Page, theme = "dark") {
  await page.addInitScript(
    ([folders, theme]) => {
      if (!sessionStorage.getItem("__kept")) {
        for (const k of ["omher.sessions.recent", "omher.sessions.open", "omher.resume", "omher.term", "omher.side.split"]) localStorage.removeItem(k);
        localStorage.setItem("omher.lang", "en");
        localStorage.setItem("omher.theme", theme);
        localStorage.setItem("omher.term.folders", JSON.stringify({ collapsed: [], order: [], added: folders }));
        sessionStorage.setItem("__kept", "1");
      }
      // the branch the desktop app reads from `.git/HEAD` (rule 27), shown when there is no git state
      (window as unknown as Record<string, unknown>).__omherBranches = { "/home/you/code/shop": "main", "/home/you/code/site": "gh-pages" };
    },
    [FOLDERS, theme] as const,
  );
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await expect(page.getByTestId("term-group")).toHaveCount(FOLDERS.length);
}

const head = (page: Page, cwd: string) => page.locator(`[data-testid=term-group][data-cwd="${cwd}"]`).getByTestId("term-group-head");

async function seed() {
  await mock("mock.git", {
    folders: {
      [SHOP]: state({ branch: "main", upstream: "origin/main", ahead: 2, behind: 1, changed: 3 }),
      [LIB]: state({ branch: null, upstream: null }),
      [SITE]: state({ branch: "gh-pages", changed: 0 }),
      [LONG]: state({ branch: "feature/a-really-long-branch-name-for-the-checkout-flow", upstream: "origin/x", ahead: 0, behind: 0 }),
    },
  });
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("each folder header shows its repository's git state, and nothing for a folder outside one", async ({ page }) => {
  await seed();
  await open(page);
  // a repository with changes, ahead and behind its upstream
  const shop = head(page, SHOP);
  await expect(shop.getByTestId("term-group-branch")).toHaveText("main");
  await expect(shop.getByTestId("term-group-changed")).toHaveText("±3");
  await expect(shop.getByTestId("term-group-ahead")).toHaveText("↑2");
  await expect(shop.getByTestId("term-group-behind")).toHaveText("↓1");
  await expect(shop.getByTestId("term-group-git")).toHaveAttribute("title", "Branch main\n3 changed files\n2 ahead, 1 behind origin/main as of the last fetch");
  // detached: the short commit
  const lib = head(page, LIB);
  await expect(lib.getByTestId("term-group-branch")).toHaveText(OID);
  await expect(lib.getByTestId("term-group-git")).toHaveAttribute("title", `Detached HEAD at ${OID}\nNo changed files\nNo upstream`);
  await expect(lib.getByTestId("term-group-changed")).toHaveCount(0);
  // clean, no upstream: the branch alone
  const site = head(page, SITE);
  await expect(site.getByTestId("term-group-branch")).toHaveText("gh-pages");
  for (const id of ["term-group-changed", "term-group-ahead", "term-group-behind"]) await expect(site.getByTestId(id)).toHaveCount(0);
  // zero ahead and behind is not shown; a long name is cut in the middle
  const long = head(page, LONG);
  await expect(long.getByTestId("term-group-branch")).toHaveText("feature/a-…kout-flow");
  await expect(long.getByTestId("term-group-ahead")).toHaveCount(0);
  // not a repository: nothing at all
  await expect(head(page, NOTES).getByTestId("term-group-git")).toHaveCount(0);
  await expect(head(page, NOTES).getByTestId("term-group-branch")).toHaveCount(0);
  // the folders went to the bridge for stamps, and only the four repositories were read
  const calls = await gitCalls();
  const read = new Set(calls.filter((c) => c.op === "term.git_status").map((c) => c.params.folder));
  expect([...read].sort()).toEqual([LIB, LONG, SHOP, SITE].sort());
  expect(calls.filter((c) => c.op === "term.git_stamps").every((c) => (c.params.folders as string[]).length <= 32)).toBe(true);
});

test("a change is read again; a read that fails shows nothing and keeps the HEAD branch", async ({ page }) => {
  await seed();
  await open(page);
  const shop = head(page, SHOP);
  await expect(shop.getByTestId("term-group-changed")).toHaveText("±3");
  // a commit: the stamp moves, the next read (after the 5 s floor) shows it
  await mock("mock.git", { folders: { [SHOP]: state({ branch: "main", upstream: "origin/main", ahead: 3, behind: 1, changed: 0 }) } });
  await expect(shop.getByTestId("term-group-ahead")).toHaveText("↑3", { timeout: 10_000 });
  await expect(shop.getByTestId("term-group-changed")).toHaveCount(0);
  // a read that fails or is too slow: no git state; the branch from `.git/HEAD` stays
  await mock("mock.git", { folders: { [SHOP]: null } });
  await expect(shop.getByTestId("term-group-git")).toHaveCount(0, { timeout: 10_000 });
  await expect(shop.getByTestId("term-group-branch")).toHaveText("main");
  // the folder left its repository: nothing
  await mock("mock.git", { drop: [SITE] });
  await expect(head(page, SITE).getByTestId("term-group-git")).toHaveCount(0, { timeout: 5_000 });
});

test("Settings › Terminal: on by default and found by search; off asks nothing and keeps the HEAD branch; a hidden window asks nothing", async ({ page }) => {
  await seed();
  await open(page);
  await expect(head(page, SHOP).getByTestId("term-group-changed")).toHaveText("±3");
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-search").fill("ahead behind");
  await page.getByTestId("settings-result").filter({ hasText: "Git state on folders" }).click();
  await expect(page.getByTestId("settings-page-terminal")).toBeVisible();
  const row = page.getByTestId("term-folder-git-row");
  await expect(row).toContainText("Git state on folders");
  const sw = page.getByTestId("term-folder-git");
  await expect(sw.getByRole("radio", { name: "On" })).toHaveAttribute("aria-checked", "true");
  await sw.getByRole("radio", { name: "Off" }).click();
  await page.getByRole("button", { name: "Close settings" }).click();
  await expect(head(page, SHOP).getByTestId("term-group-git")).toHaveCount(0);
  await expect(head(page, SHOP).getByTestId("term-group-branch")).toHaveText("main");
  await expect(head(page, SITE).getByTestId("term-group-branch")).toHaveText("gh-pages");
  const quiet = (await gitCalls()).length;
  await page.waitForTimeout(3_500);
  expect((await gitCalls()).length).toBe(quiet);

  // on again: read at once; then the window hides and nothing more is asked
  await page.evaluate(async () => {
    const m = (await import("/src/sessions/term/settings.ts" as string)) as { writeTermSettings(p: object): void };
    m.writeTermSettings({ folderGit: true });
  });
  await expect(head(page, SHOP).getByTestId("term-group-changed")).toHaveText("±3");
  await page.evaluate(() => {
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await page.waitForTimeout(500);
  const hidden = (await gitCalls()).length;
  await page.waitForTimeout(3_500);
  expect((await gitCalls()).length).toBe(hidden);
});

for (const theme of ["dark", "light"]) {
  test(`the headers in the ${theme} theme`, async ({ page }) => {
    await seed();
    await page.setViewportSize({ width: 1280, height: 820 });
    await open(page, theme);
    await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
    const shop = head(page, SHOP);
    await expect(shop.getByTestId("term-group-changed")).toHaveText("±3");
    await expect(head(page, LIB).getByTestId("term-group-branch")).toHaveText(OID);
    // the changed count is drawn in the running violet, a colour of its own in each theme; ahead/behind in the line's
    const amber = await shop.getByTestId("term-group-changed").evaluate((e) => getComputedStyle(e).color);
    const line = await shop.getByTestId("term-group-ahead").evaluate((e) => getComputedStyle(e).color);
    expect(amber).toBe(theme === "dark" ? "rgb(190, 121, 208)" : "rgb(166, 70, 196)");
    expect(line).not.toBe(amber);
    mkdirSync(SHOTS, { recursive: true });
    await page.waitForTimeout(250);
    await page.getByTestId("session-list").screenshot({ path: join(SHOTS, `folder-git-${theme}.png`), animations: "disabled" });
  });
}
