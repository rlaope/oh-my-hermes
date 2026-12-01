// Terminals that keep running across Restart to update (BOUNDARY rule 69), on the mock host. The shell's part (the
// keeper, the descriptors, the token) is proven in src-tauri keep.rs; here, the page's: Restart to update names the
// running TERMINALS rows (pty id and link id) with Settings › Terminal's switch on and none with it off; after the
// restart (a reload whose initialization script says which link ids came back, `window.__OMHER_KEPT__`), each such row
// is attached to its running program (`kept_attach`) with what it printed meanwhile, and nothing is started, continued
// or typed for it: no `--resume`, no restore line, no restore question, not paused. A row the shell did not keep
// restores as before.
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const FOLDER = "/home/you/code/web-app";
const CONV = "11111111-2222-4333-8444-555555555555";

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

type Call = { op: string; id?: number; agent?: string; link?: string; resume?: string; sessionId?: string; data?: string };
const calls = (page: Page) => page.evaluate(() => ((window as unknown as { __omherSessionCalls?: Call[] }).__omherSessionCalls ?? []) as Call[]);
const shellCalls = (page: Page) => page.evaluate(() => ((window as unknown as { __omherShellCalls?: Call[] }).__omherShellCalls ?? []) as Call[]);
const saved = (page: Page) => page.evaluate(() => JSON.parse(localStorage.getItem("omher.resume") || "null"));
const linkOf = async (page: Page, id: string) => ((await saved(page))?.sessions ?? []).find((s: { id: string }) => s.id === id)?.linkId as string;
const keepRows = (page: Page) => page.evaluate(() => (window as unknown as { __omherSessions: { keepRows(): [number, string][] } }).__omherSessions.keepRows());

/** Open omher as a page of `platform` (a Mac unless said); after a reload with `kept` set in this tab's storage, the shell says those link ids came back (with
 *  what each printed meanwhile), as its initialization script does after Restart to update. */
async function open(page: Page, platform = "MacIntel") {
  // the keeper runs on macOS only (keep.rs `supported`, kept.ts `keepSupported`): each case says which system's page it
  // is, whatever computer runs the test (CI's Chromium runs on Linux)
  await page.addInitScript((p) => Object.defineProperty(navigator, "platform", { configurable: true, get: () => p }), platform);
  await page.addInitScript((folder) => {
    if (!sessionStorage.getItem("__kept")) {
      for (const k of ["omher.sessions.recent", "omher.sessions.open", "omher.resume", "omher.termpanel.tabs", "__omherMockHistory", "omher.term", "__omherMockResume", "omher.restore.ask"]) localStorage.removeItem(k);
      // one connected Remote machine, for a row on another computer (rule 68)
      localStorage.setItem("omher.mockPeers", JSON.stringify([{ id: "mini", label: "Mac mini", host: "demo@mini" }]));
      sessionStorage.setItem("__kept", "1");
    }
    const w = window as unknown as Record<string, unknown>;
    w.__omherPickFolder = folder;
    w.__omherMockAgents = ["claude", "codex", "omh"];
    const kept = sessionStorage.getItem("__keptLinks");
    if (kept) {
      w.__OMHER_KEPT__ = JSON.parse(kept);
      w.__omherMockKept = JSON.parse(sessionStorage.getItem("__keptOut") || "{}");
      w.__omherMockKeptStarted = JSON.parse(sessionStorage.getItem("__keptStarted") || "{}");
    }
  }, FOLDER);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
}

async function newTerm(page: Page, agent: string): Promise<string> {
  await page.getByTestId("session-new").or(page.getByTestId("session-start")).first().click();
  await expect(page.getByTestId("session-menu")).toBeVisible();
  await page.getByTestId("session-folder").click();
  await page.getByTestId("session-choose").click();
  await page.getByTestId(`session-agent-${agent}`).click();
  await expect(page.getByTestId("terminal")).toBeVisible();
  await expect(page.locator(".xterm-rows").last()).toContainText("(mock)");
  return (await page.getByTestId("terminal").getAttribute("data-session"))!;
}

/** The restart: the shell kept `links`, whose programs printed `out` meanwhile. */
async function restartKeeping(page: Page, links: string[], out: Record<string, string>) {
  await page.evaluate(([l, o]) => {
    sessionStorage.setItem("__keptLinks", JSON.stringify(l));
    sessionStorage.setItem("__keptOut", JSON.stringify(o));
  }, [links, out] as const);
  await page.reload();
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("Restart to update names the running TERMINALS rows to keep, and none with the switch off", async ({ page }) => {
  await open(page);
  const shell = await newTerm(page, "shell");
  const claude = await newTerm(page, "claude");
  await expect.poll(async () => (await saved(page))?.sessions?.length).toBe(2);
  const rows = await keepRows(page);
  expect(rows.map((r) => r[1]).sort()).toEqual([await linkOf(page, shell), await linkOf(page, claude)].sort());
  for (const [pty, link] of rows) {
    expect(typeof pty).toBe("number");
    expect(link).toMatch(/^[a-z2-7]{10}$/);
  }
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-terminal").click();
  await expect(page.getByTestId("term-keep-update-row")).toContainText("Keep running on update");
  const sw = page.getByTestId("term-keep-update");
  await expect(sw.getByRole("radio", { name: "On" })).toHaveAttribute("aria-checked", "true");
  await sw.getByRole("radio", { name: "Off" }).click();
  expect(await keepRows(page)).toEqual([]);
});

test("a kept Shell row is attached to its program with what it printed meanwhile; nothing is started or typed for it", async ({ page }) => {
  await open(page);
  const kept = await newTerm(page, "shell");
  const other = await newTerm(page, "shell");
  // Claude Code in front of the kept one: without the keeper, its fresh shell would type `claude --resume <id>`
  const pty = await page.evaluate((i) => (window as unknown as { __omherSessions: { ptyOf(id: string): number | null } }).__omherSessions.ptyOf(i), kept);
  await page.evaluate(([p, c]) => void (((window as unknown as { __omherMockFgOwn?: Record<number, string> }).__omherMockFgOwn ??= {})[p as number] = c as string), [pty, CONV] as const);
  await page.evaluate((p) => (window as unknown as { __omherEmitSessionFg(x: { id: number; agent: string }): void }).__omherEmitSessionFg({ id: p as number, agent: "claude" }), pty);
  await expect.poll(async () => (await saved(page))?.sessions?.find((s: { id: string }) => s.id === kept), { timeout: 15_000 }).toMatchObject({ fgCli: "claude", fgSession: CONV });
  const link = await linkOf(page, kept);
  await restartKeeping(page, [link], { [link]: "build step 41\r\nbuild step 42\r\n" });
  await expect(page.getByTestId(`session-${kept}`)).toBeVisible();
  await expect.poll(async () => (await calls(page)).filter((c) => c.op === "kept.attach").map((c) => c.link)).toEqual([link]);
  // the kept one starts no shell; the other comes back as before (a plain Shell row: paused)
  expect((await shellCalls(page)).filter((c) => c.op === "start")).toEqual([]);
  await page.getByTestId(`session-${kept}`).locator(".ss-open").click();
  await expect(page.locator(".xterm-rows").last()).toContainText("build step 42");
  await expect(page.getByTestId("session-paused")).toHaveCount(0);
  // it takes input as any terminal: through the same pty commands
  const attached = (await calls(page)).find((c) => c.op === "kept.attach")!.id!;
  await page.locator("[data-testid=terminal] .xterm-helper-textarea").last().focus();
  await page.keyboard.type("echo hi");
  await expect.poll(async () => (await calls(page)).filter((c) => c.op === "write" && c.id === attached).map((c) => c.data).join("")).toContain("echo hi");
  // nothing omher typed by itself: no restore line ever
  await page.waitForTimeout(4_000);
  expect((await calls(page)).filter((c) => c.op === "write" && c.id === attached).map((c) => c.data).join("")).not.toContain("--resume");
  await page.getByTestId(`session-${other}`).locator(".ss-open").click();
  await expect(page.getByTestId("session-paused")).toBeVisible();
  // the row is saved running, so a later restart without a keeper restores it as before
  await expect.poll(async () => (await saved(page))?.sessions?.find((s: { id: string }) => s.id === kept)?.running).toBe(true);
});

test("a kept Claude Code row is not started again with --resume; a row the shell did not keep is", async ({ page }) => {
  await open(page);
  const kept = await newTerm(page, "claude");
  const again = await newTerm(page, "claude");
  for (const id of [kept, again]) {
    await page.getByTestId(`session-${id}`).locator(".ss-open").click();
    await page.locator("[data-testid=terminal] .xterm-helper-textarea").last().focus();
    await page.keyboard.type("hello");
    await page.keyboard.press("Enter");
    await expect(page.locator(".xterm-rows").last()).toContainText("you said");
  }
  await expect.poll(async () => (await saved(page))?.sessions?.filter((s: { agentSession?: string }) => s.agentSession).length).toBe(2);
  const link = await linkOf(page, kept);
  // its program started before the restart: the row's run is that program's, so a Claude Code hook record from before
  // the restart still counts and one older than the program does not (rule 66's `since`)
  const started = Date.now() - 60_000;
  await page.evaluate(([l, at]) => sessionStorage.setItem("__keptStarted", JSON.stringify({ [l as string]: at })), [link, started] as const);
  await restartKeeping(page, [link], { [link]: "kept and still thinking\r\n" });
  await expect.poll(async () => (await calls(page)).filter((c) => c.op === "kept.attach").map((c) => c.link)).toEqual([link]);
  // only the other one starts again, continuing its conversation
  await expect.poll(async () => (await calls(page)).filter((c) => c.op === "start").length).toBe(1);
  const starts = (await calls(page)).filter((c) => c.op === "start");
  const againConv = ((await saved(page))?.sessions ?? []).find((s: { id: string }) => s.id === again)?.agentSession;
  expect(starts[0]).toMatchObject({ agent: "claude", resume: againConv });
  await page.getByTestId(`session-${kept}`).locator(".ss-open").click();
  await expect(page.locator(".xterm-rows").last()).toContainText("kept and still thinking");
  // the run a hook record must be newer than (agentState.ts `since`) is the kept program's
  const runAt = () => page.evaluate(async (i) => (await import("/src/sessions/termActivity.ts")).termActs.get(i).runAt, kept);
  await expect.poll(runAt).toBe(started);
});

test("a link the shell did not take back is never attached: the row restores as before", async ({ page }) => {
  await open(page);
  const id = await newTerm(page, "claude");
  await expect.poll(async () => (await saved(page))?.sessions?.length).toBe(1);
  // the script names a row this page does not have, and not this one (the keeper refused, a version changed)
  await restartKeeping(page, ["zzzzzzzzzz"], {});
  await expect(page.getByTestId(`session-${id}`)).toBeVisible();
  await expect.poll(async () => (await calls(page)).filter((c) => c.op === "start").length).toBe(1);
  expect((await calls(page)).filter((c) => c.op === "kept.attach")).toEqual([]);
});

test("a kept row on another computer whose ssh ends is not connected again: it ends, and Restart takes it up", async ({ page }) => {
  await open(page);
  await page.getByTestId("session-new").or(page.getByTestId("session-start")).first().click();
  await expect(page.getByTestId("session-menu")).toBeVisible();
  await page.getByTestId("session-device-trigger").click();
  await page.getByTestId("session-device-mini").click();
  await page.getByTestId("session-agent-shell").click();
  await expect(page.locator('[data-testid="terminal"] .xterm-rows').last()).toContainText("tmux");
  type Rec = { id: string; agent: string; linkId?: string; status: string; remote?: { state: string } };
  const list = () => page.evaluate(() => (window as unknown as { __omherSessions: { getState(): { list: Rec[] } } }).__omherSessions.getState().list);
  const row = (await list()).find((r) => r.agent === "@ssh")!;
  await expect.poll(async () => (await saved(page))?.sessions?.find((s: { id: string }) => s.id === row.id)?.running).toBe(true);
  await restartKeeping(page, [row.linkId!], { [row.linkId!]: "still attached\r\n" });
  await expect.poll(async () => (await calls(page)).filter((c) => c.op === "kept.attach").map((c) => c.link)).toEqual([row.linkId]);
  await page.getByTestId(`session-${row.id}`).locator(".ss-open").click();
  await expect(page.locator(".xterm-rows").last()).toContainText("still attached");
  // the tmux session ended from inside (or the connection dropped: the kept ssh's exit code cannot be known)
  await page.locator("[data-testid=terminal] .xterm-helper-textarea").last().focus();
  await page.keyboard.type("exit");
  await page.keyboard.press("Enter");
  await expect.poll(async () => (await list()).find((r) => r.id === row.id)).toMatchObject({ status: "exited", remote: { state: "ended" } });
  await expect(page.locator(".xterm-rows").last()).toContainText("cannot tell whether its tmux session ended");
  // a try would make a new session in place of an ended one: none comes, not after the first wait either
  await page.waitForTimeout(2_500);
  expect((await calls(page)).filter((c) => c.op === "rterm.start")).toEqual([]);
});

/** The update host's stand-in (as update-restart.spec.ts): a found, downloaded update whose install waits until the test
 *  lets it go, as an install waiting for an administrator's password does. */
async function updateHost(page: Page) {
  await page.addInitScript(() => {
    const w = window as unknown as Record<string, unknown>;
    let go: () => void = () => {};
    w.__letInstall = () => go();
    w.__omherUpdateHost = {
      check: async () => ({
        version: "9.9.9",
        download: async (onProgress: (p: { done: number; total: number | null }) => void) => onProgress({ done: 1000, total: 1000 }),
        cancel: async () => {},
        install: () => new Promise<void>((res) => (go = res)),
        later: async () => {},
      }),
      relaunch: async () => {},
      held: async () => null,
      version: async () => "0.0.1",
      mode: async () => "full",
      failed: async () => null,
    };
  });
}

test("Restart to update names a kept row as going on, not as interrupted; with the switch off it warns as before", async ({ page }) => {
  await updateHost(page);
  await open(page);
  const id = await newTerm(page, "shell");
  // a command runs in that Shell (a program other than the shell in front)
  await page.evaluate(async (i) => (await import("/src/sessions/termActivity.ts")).termActs.patch(i, { fgOther: true }), id);
  await page.getByTestId("update-btn").click();
  await page.getByTestId("update-download").click();
  await expect(page.getByTestId("update-btn")).toHaveText("Restart to update");
  const ask = async () => {
    await page.getByTestId("update-btn").click();
    await expect(page.getByTestId("update-confirm")).toBeVisible();
  };
  await ask();
  await expect(page.getByTestId("update-keeps")).toHaveText("Keeps running through the restart: a command in web-app/.");
  await expect(page.getByTestId("update-risk")).toHaveCount(0);
  await expect(page.getByTestId("update-go")).toHaveText("Update and restart");
  await page.getByTestId("update-cancel").click();
  // the switch off: the same row is interrupted, and named so
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-terminal").click();
  await page.getByTestId("term-keep-update").getByRole("radio", { name: "Off" }).click();
  await ask();
  await expect(page.getByTestId("update-risk")).toContainText("a command in web-app/");
  await expect(page.getByTestId("update-keeps")).toHaveCount(0);
  await expect(page.getByTestId("update-go")).toHaveText("Restart anyway");
  await page.getByTestId("update-cancel").click();
  // on again: while the install waits, the person is told why the kept terminal shows nothing new
  await page.getByTestId("term-keep-update").getByRole("radio", { name: "On" }).click();
  await ask();
  await page.getByTestId("update-go").click();
  await expect(page.getByTestId("update-held")).toHaveText("Kept terminals show no new output until omher has restarted.");
});

test("an attach the shell refuses brings the row back as without the keeper, never failed (a reload, the 60 s limit)", async ({ page }) => {
  await open(page);
  const claude = await newTerm(page, "claude");
  await page.locator("[data-testid=terminal] .xterm-helper-textarea").last().focus();
  await page.keyboard.type("hello");
  await page.keyboard.press("Enter");
  await expect(page.locator(".xterm-rows").last()).toContainText("you said");
  const shell = await newTerm(page, "shell");
  await expect.poll(async () => (await saved(page))?.sessions?.filter((s: { agentSession?: string }) => s.agentSession).length).toBe(1);
  const [lc, ls] = [await linkOf(page, claude), await linkOf(page, shell)];
  const conv = ((await saved(page))?.sessions ?? []).find((s: { id: string }) => s.id === claude)?.agentSession;
  type Rec = { id: string; status: string; paused?: boolean; error?: string };
  const recOf = (i: string) => page.evaluate((x) => (window as unknown as { __omherSessions: { getState(): { list: Rec[] } } }).__omherSessions.getState().list.find((r) => r.id === x), i);
  // the shell let both go before the page came (its 60 s passed)
  await page.evaluate(() => sessionStorage.setItem("__keptGone", "1"));
  await page.addInitScript(() => {
    if (sessionStorage.getItem("__keptGone")) (window as unknown as Record<string, unknown>).__omherMockKeptGone = JSON.parse(sessionStorage.getItem("__keptLinks") || "[]");
  });
  await restartKeeping(page, [lc, ls], {});
  await expect(page.getByTestId(`session-${claude}`)).toBeVisible();
  // the Claude Code row continues its conversation as a restore without the keeper does; the plain Shell row is paused
  await expect.poll(async () => (await calls(page)).filter((c) => c.op === "start" && c.agent === "claude").map((c) => c.resume)).toEqual([conv]);
  await expect.poll(async () => (await recOf(shell))?.paused).toBe(true);
  expect((await recOf(claude))?.status).not.toBe("failed");
  expect((await recOf(shell))?.status).not.toBe("failed");
});

test("a reload after the attach: the same ids are refused this time, and the rows restore as a reload restores them", async ({ page }) => {
  await open(page);
  const claude = await newTerm(page, "claude");
  await page.locator("[data-testid=terminal] .xterm-helper-textarea").last().focus();
  await page.keyboard.type("hello");
  await page.keyboard.press("Enter");
  await expect(page.locator(".xterm-rows").last()).toContainText("you said");
  await expect.poll(async () => (await saved(page))?.sessions?.find((s: { id: string }) => s.id === claude)?.agentSession).toBeTruthy();
  const lc = await linkOf(page, claude);
  const conv = ((await saved(page))?.sessions ?? []).find((s: { id: string }) => s.id === claude)?.agentSession;
  await restartKeeping(page, [lc], { [lc]: "kept\r\n" });
  await expect.poll(async () => (await calls(page)).filter((c) => c.op === "kept.attach").length).toBe(1);
  // the webview reloads: its initialization script names the same id, which the shell already gave out
  await page.reload();
  await expect(page.getByTestId(`session-${claude}`)).toBeVisible();
  await expect.poll(async () => (await calls(page)).filter((c) => c.op === "start" && c.agent === "claude").map((c) => c.resume)).toEqual([conv]);
  type Rec = { id: string; status: string };
  const status = await page.evaluate((x) => (window as unknown as { __omherSessions: { getState(): { list: Rec[] } } }).__omherSessions.getState().list.find((r) => r.id === x)?.status, claude);
  expect(status).not.toBe("failed");
});

for (const platform of ["Linux x86_64", "Win32"]) {
  test(`on ${platform} nothing is kept: no Settings row, no row named to keep, and the prompt warns as before`, async ({ page }) => {
    await updateHost(page);
    await open(page, platform);
    const id = await newTerm(page, "shell");
    await page.evaluate(async (i) => (await import("/src/sessions/termActivity.ts")).termActs.patch(i, { fgOther: true }), id);
    expect(await keepRows(page)).toEqual([]);
    await page.getByTestId("nav-settings").click();
    await page.getByTestId("settings-nav-terminal").click();
    await expect(page.getByTestId("term-remote-terms-row")).toBeVisible();
    await expect(page.getByTestId("term-keep-update-row")).toHaveCount(0);
    await page.getByTestId("update-btn").click();
    await page.getByTestId("update-download").click();
    await expect(page.getByTestId("update-btn")).toHaveText("Restart to update");
    await page.getByTestId("update-btn").click();
    await expect(page.getByTestId("update-risk")).toContainText("a command in web-app/");
    await expect(page.getByTestId("update-keeps")).toHaveCount(0);
    await expect(page.getByTestId("update-go")).toHaveText("Restart anyway");
    await page.getByTestId("update-go").click();
    await expect(page.getByTestId("update-progress")).toBeVisible();
    await expect(page.getByTestId("update-held")).toHaveCount(0);
  });
}
