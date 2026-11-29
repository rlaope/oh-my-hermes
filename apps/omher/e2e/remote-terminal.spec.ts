// A TERMINALS row on another computer (BOUNDARY rule 68), against the mock bridge and the page's mock hosts: the mock
// Remote machines list has one connected computer, and the mock session host plays the shell's `rterm_start` (a mock
// `ssh` in a mock tmux session) and `rterm_end`.
// 1. the + menu offers "On <computer>" for the connected computer; picking it starts a row named for it, and only where
//    it runs, its link id and a size go to the shell;
// 2. a dropped connection (exit 255) shows the wait and its count on the row and starts the same row again;
// 3. tmux missing there (exit 97) ends the row saying so and starts nothing more;
// 4. End session asks first; Cancel ends nothing; End session ends it there and closes the row; Close ends nothing there;
// 5. the row has no Reveal, system terminal, Hand or New terminal here;
// 6. after a reload the row comes back and attaches again with the same link id;
// 7. Settings › Terminal's switch off: the menu offers none, and a saved row comes back paused and starts nothing.
// A real computer cannot be reached from a test: the shell's argv, look and tmux command are covered by rterm.rs's tests.
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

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

type Rec = { id: string; agent: string; status: string; error?: string; on?: string; onLabel?: string; linkId?: string; paused?: boolean; remote?: { state: string; attempt?: number } };
type Call = { op: string; id?: number; on?: string; link?: string; cols?: number; rows?: number; data?: string };
const list = (page: Page) => page.evaluate(() => (window as any).__omherSessions.getState().list as Rec[]);
const calls = (page: Page) => page.evaluate(() => ((window as any).__omherSessionCalls ?? []) as Call[]);
const rterm = async (page: Page, op: "rterm.start" | "rterm.end") => (await calls(page)).filter((c) => c.op === op);
const screen = (page: Page) => page.locator('[data-testid="terminal"] .xterm-rows');

async function open(page: Page, o: { exit?: Record<string, number>; off?: boolean } = {}) {
  await page.addInitScript(
    ([exit, off]) => {
      if (!sessionStorage.getItem("__kept")) {
        for (const k of ["omher.sessions.recent", "omher.sessions.open", "omher.resume", "omher.term.folders", "omher.term", "omher.splits"]) localStorage.removeItem(k);
        localStorage.setItem("omher.mockPeers", JSON.stringify([{ id: "mini", label: "Mac mini", host: "demo@mini" }]));
        sessionStorage.setItem("__kept", "1");
      }
      if (off) localStorage.setItem("omher.term", JSON.stringify({ remoteTerms: false }));
      const w = window as unknown as Record<string, unknown>;
      w.__omherMockAgents = ["claude", "codex"];
      if (exit) w.__omherMockRtermExit = exit;
    },
    [o.exit ?? null, !!o.off] as const,
  );
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
}

async function plusMenu(page: Page) {
  await page.getByTestId("session-new").or(page.getByTestId("session-start")).first().click();
  await expect(page.getByTestId("session-menu")).toBeVisible();
  await expect(page.getByTestId("session-agent-shell")).toBeVisible();
}

/** Start a row on the Mac mini from the + menu; its session id once its mock `ssh` printed. */
async function onMini(page: Page): Promise<string> {
  await plusMenu(page);
  const item = page.locator('[data-testid="session-remote"][data-on="mini"]');
  await expect(item).toHaveText("On Mac mini");
  await item.click();
  await expect.poll(async () => (await list(page)).find((r) => r.on === "mini")?.id ?? null).not.toBeNull();
  return (await list(page)).find((r) => r.on === "mini")!.id;
}

async function typeLine(page: Page, text: string) {
  await page.locator('[data-testid="terminal"] .xterm-helper-textarea').focus();
  await page.keyboard.type(text);
  await page.keyboard.press("Enter");
}

test("On <computer> starts a row there with only where, the link id and a size; a drop reconnects it", async ({ page }) => {
  await open(page);
  const id = await onMini(page);
  const row = page.getByTestId(`session-${id}`);
  await expect(screen(page)).toContainText("(mock) tmux omher-");
  await expect(row.getByTestId("session-name")).toHaveText("On Mac mini");
  await expect(row).toHaveAttribute("data-remote", "connected");
  const r = (await list(page)).find((x) => x.id === id)!;
  const starts = await rterm(page, "rterm.start");
  expect(starts).toHaveLength(1);
  expect(Object.keys(starts[0]!).sort()).toEqual(["cols", "id", "link", "on", "op", "rows"]);
  expect(starts[0]).toMatchObject({ on: "mini", link: r.linkId });
  expect(r.linkId).toMatch(/^[a-z2-7]{10}$/);
  // no agent start, no login shell for it
  expect((await calls(page)).filter((c) => c.op === "start")).toHaveLength(0);
  // the connection drops: the row waits, says so with its count, and starts the same row again
  await typeLine(page, "after 10 exit 255");
  await expect(row).toHaveAttribute("data-remote", "waiting");
  await expect(row.getByTestId("term-line")).toContainText(/Reconnecting in \d+ s · try 1/);
  await expect(screen(page)).toContainText("Connection to Mac mini lost. Trying again in 1 s.");
  await expect.poll(async () => (await rterm(page, "rterm.start")).length).toBe(2);
  expect((await rterm(page, "rterm.start"))[1]).toMatchObject({ on: "mini", link: r.linkId });
  await expect(row).toHaveAttribute("data-remote", "connected");
});

test("tmux missing there ends the row saying so, and nothing is tried again", async ({ page }) => {
  await open(page, { exit: { mini: 97 } });
  const id = await onMini(page);
  const row = page.getByTestId(`session-${id}`);
  await expect(row).toHaveAttribute("data-remote", "notmux");
  await expect(row).toHaveAttribute("data-status", "failed");
  await expect(screen(page)).toContainText("tmux is not installed on Mac mini");
  await page.waitForTimeout(1500);
  expect(await rterm(page, "rterm.start")).toHaveLength(1);
});

test("End session asks first and ends it there; Close only detaches; the menu has none of a local folder's items", async ({ page }) => {
  await open(page);
  const id = await onMini(page);
  const row = page.getByTestId(`session-${id}`);
  await expect(row).toHaveAttribute("data-remote", "connected");
  await row.click({ button: "right" });
  const menu = page.getByTestId("session-row-menu");
  await expect(menu.getByRole("menuitem")).toHaveText(["Rename", "Copy link", "End session…", "Close session"]);
  await menu.getByTestId("session-remote-end").click();
  const card = page.getByTestId("rterm-end-confirm");
  await expect(card.getByTestId("rterm-end-text")).toHaveText("End the tmux session on Mac mini? Everything running in it there stops.");
  await card.getByTestId("rterm-end-cancel").click();
  await expect(card).toHaveCount(0);
  expect(await rterm(page, "rterm.end")).toHaveLength(0);
  await row.click({ button: "right" });
  await page.getByTestId("session-row-menu").getByTestId("session-remote-end").click();
  await page.getByTestId("rterm-end-yes").click();
  await expect(row).toHaveCount(0);
  const r = (await rterm(page, "rterm.start"))[0]!;
  expect(await rterm(page, "rterm.end")).toEqual([{ op: "rterm.end", on: "mini", link: r.link }]);
  // a second row closed with its x: nothing is ended there
  const id2 = await onMini(page);
  await expect(page.getByTestId(`session-${id2}`)).toHaveAttribute("data-remote", "connected");
  await page.getByTestId(`session-${id2}`).hover();
  await page.getByTestId(`session-${id2}`).getByTestId("session-close").click();
  await expect(page.getByTestId(`session-${id2}`)).toHaveCount(0);
  await page.waitForTimeout(500);
  expect(await rterm(page, "rterm.end")).toHaveLength(1);
});

test("after a reload the row comes back and attaches again with the same link id", async ({ page }) => {
  await open(page);
  const id = await onMini(page);
  await expect(page.getByTestId(`session-${id}`)).toHaveAttribute("data-remote", "connected");
  const link = (await rterm(page, "rterm.start"))[0]!.link;
  // the snapshot is saved on its own schedule: wait for the row in it
  await expect.poll(() => page.evaluate(() => localStorage.getItem("omher.resume") ?? "")).toContain('"on":"mini"');
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await expect.poll(async () => (await list(page)).find((r) => r.id === id)?.on ?? null).toBe("mini");
  await page.getByTestId(`session-${id}`).locator(".ss-open").click();
  await expect.poll(async () => (await rterm(page, "rterm.start")).map((c) => c.link)).toEqual([link]);
  await expect(page.getByTestId(`session-${id}`)).toHaveAttribute("data-remote", "connected");
});

test("with Settings › Terminal's switch off the menu offers none, and a saved row comes back paused", async ({ page }) => {
  await open(page);
  const id = await onMini(page);
  await expect(page.getByTestId(`session-${id}`)).toHaveAttribute("data-remote", "connected");
  await expect.poll(() => page.evaluate(() => localStorage.getItem("omher.resume") ?? "")).toContain('"on":"mini"');
  // the switch goes off (as Settings › Terminal writes it) and omher restarts
  await page.evaluate(() => localStorage.setItem("omher.term", JSON.stringify({ ...JSON.parse(localStorage.getItem("omher.term") || "{}"), remoteTerms: false })));
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await expect.poll(async () => (await list(page)).find((r) => r.id === id)?.paused ?? false).toBe(true);
  await page.getByTestId(`session-${id}`).locator(".ss-open").click();
  await page.waitForTimeout(500);
  expect(await rterm(page, "rterm.start")).toHaveLength(0);
  expect((await list(page)).find((r) => r.id === id)?.error).toBe("Terminals on other computers are off in Settings › Terminal.");
  await plusMenu(page);
  await expect(page.getByTestId("session-remote")).toHaveCount(0);
});

test("the switch is a row of Settings › Terminal, on by default, and search finds it", async ({ page }) => {
  await open(page);
  await page.keyboard.press(`${(await page.evaluate(() => /Mac|iPhone|iPad/.test(navigator.platform))) ? "Meta" : "Control"}+,`);
  await page.getByTestId("settings-search").fill("tmux");
  await page.getByTestId("settings-result").filter({ hasText: "Terminals on other computers" }).click();
  await expect(page.getByTestId("settings-page-terminal")).toBeVisible();
  const row = page.getByTestId("term-remote-terms-row");
  await expect(row).toBeInViewport();
  await expect(row).toContainText("Terminals on other computers");
  await expect(row.locator("xpath=preceding-sibling::*[1]")).toHaveAttribute("data-testid", "term-file-links-row");
  await expect(page.getByTestId("term-remote-terms").locator('[aria-checked="true"], [aria-pressed="true"], .on').first()).toContainText("On");
});

test("End session that finds no such session there closes the row and says nothing was ended", async ({ page }) => {
  await open(page);
  const id = await onMini(page);
  const row = page.getByTestId(`session-${id}`);
  await expect(row).toHaveAttribute("data-remote", "connected");
  await page.evaluate(() => ((window as unknown as Record<string, unknown>).__omherMockRtermEndNone = ["mini"]));
  await row.click({ button: "right" });
  await page.getByTestId("session-row-menu").getByTestId("session-remote-end").click();
  await page.getByTestId("rterm-end-yes").click();
  await expect(row).toHaveCount(0);
  const card = page.getByTestId("rterm-end-confirm");
  await expect(card.getByTestId("rterm-end-text")).toHaveText("There was no tmux session for this terminal on Mac mini, so nothing was ended there.");
  await expect(card.getByTestId("rterm-end-yes")).toHaveCount(0);
  await card.getByTestId("rterm-end-cancel").click();
  await expect(card).toHaveCount(0);
});
