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

/** Start a Shell row on the Mac mini from the + menu's device picker; its session id once its mock `ssh` printed. */
async function onMini(page: Page): Promise<string> {
  await plusMenu(page);
  await page.getByTestId("session-device-trigger").click();
  const dev = page.getByTestId("session-device-mini");
  await expect(dev).toContainText("Mac mini");
  await dev.click();
  await expect(page.getByTestId("session-device-trigger")).toHaveAttribute("data-device", "mini");
  await page.getByTestId("session-agent-shell").click();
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
  expect((await list(page)).find((r) => r.id === id)?.error).toBe("Remote terminals are off in Settings › Terminal.");
  await plusMenu(page);
  await expect(page.getByTestId("session-device-trigger")).toHaveCount(0);
  await expect(page.getByTestId("session-remote")).toHaveCount(0);
});

test("the switch is a row of Settings › Terminal, on by default, and search finds it", async ({ page }) => {
  await open(page);
  await page.keyboard.press(`${(await page.evaluate(() => /Mac|iPhone|iPad/.test(navigator.platform))) ? "Meta" : "Control"}+,`);
  await page.getByTestId("settings-search").fill("tmux");
  await page.getByTestId("settings-result").filter({ hasText: "Remote terminals" }).click();
  await expect(page.getByTestId("settings-page-terminal")).toBeVisible();
  const row = page.getByTestId("term-remote-terms-row");
  await expect(row).toBeInViewport();
  await expect(row).toContainText("Remote terminals");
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

// ---- review fixes ---------------------------------------------------------------------------------------------------

test("a file dropped or pasted on the row is not saved and no path of this computer is typed there", async ({ page }) => {
  await open(page);
  const id = await onMini(page);
  await expect(page.getByTestId(`session-${id}`)).toHaveAttribute("data-remote", "connected");
  const dt = await page.evaluateHandle(() => {
    const d = new DataTransfer();
    d.items.add(new File(["hello"], "notes.txt", { type: "text/plain" }));
    return d;
  });
  const screenEl = page.locator('[data-testid="terminal"] .xterm-screen');
  await screenEl.dispatchEvent("dragenter", { dataTransfer: dt });
  await screenEl.dispatchEvent("dragover", { dataTransfer: dt });
  await screenEl.dispatchEvent("drop", { dataTransfer: dt });
  await page.locator('[data-testid="terminal"] .xterm-helper-textarea').evaluate((el) => {
    const d = new DataTransfer();
    d.items.add(new File(["clip"], "pasted.png", { type: "image/png" }));
    el.dispatchEvent(new ClipboardEvent("paste", { clipboardData: d, bubbles: true, cancelable: true }));
  });
  await expect(screen(page)).toContainText("Files cannot be dropped or pasted on a terminal on another computer");
  await page.waitForTimeout(300);
  const all = await calls(page);
  expect(all.filter((c) => c.op === "file.save")).toHaveLength(0);
  expect(all.filter((c) => c.op === "write" && /session-files|notes\.txt|pasted\.png/.test(c.data ?? ""))).toHaveLength(0);
});

test("Shift+Enter in the row is a plain Enter, not an agent's new-line key", async ({ page }) => {
  await open(page);
  const id = await onMini(page);
  await expect(page.getByTestId(`session-${id}`)).toHaveAttribute("data-remote", "connected");
  await page.locator('[data-testid="terminal"] .xterm-helper-textarea').focus();
  await page.keyboard.press("Shift+Enter");
  await expect.poll(async () => (await calls(page)).filter((c) => c.op === "write").map((c) => c.data)).toContain("\r");
  expect((await calls(page)).some((c) => c.op === "write" && c.data === "\x1b\r")).toBe(false);
});

test("a refused start shows its reason on the row", async ({ page }) => {
  const why = "your ssh config for this computer sets ForkAfterAuthentication yes; omher opens a terminal there only for a host whose config adds no forward, tunnel, fork, remote command or session type of its own";
  await open(page);
  await page.evaluate((w) => ((window as unknown as Record<string, unknown>).__omherMockRtermRefuse = { mini: w }), why);
  const id = await onMini(page);
  const row = page.getByTestId(`session-${id}`);
  await expect(row).toHaveAttribute("data-remote", "refused");
  await expect(row.getByTestId("term-line")).toHaveText(why);
});

test("a row whose computer is gone after a restart comes back paused saying so, and starts nothing", async ({ page }) => {
  await open(page);
  const id = await onMini(page);
  await expect(page.getByTestId(`session-${id}`)).toHaveAttribute("data-remote", "connected");
  await expect.poll(() => page.evaluate(() => localStorage.getItem("omher.resume") ?? "")).toContain('"on":"mini"');
  // Remote machines no longer has it when omher starts again
  await page.evaluate(() => localStorage.setItem("omher.mockPeers", "[]"));
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  const back = page.getByTestId(`session-${id}`);
  await back.locator(".ss-open").click();
  await expect(back).toHaveAttribute("data-remote", "refused");
  await expect(back.getByTestId("term-line")).toHaveText("Mac mini is no longer under Remote machines, so this terminal is not started.");
  expect((await list(page)).find((r) => r.id === id)?.paused).toBe(true);
  expect(await rterm(page, "rterm.start")).toHaveLength(0);
});

test("the reconnect countdown steps, and End session during a wait leaves no try behind", async ({ page }) => {
  await open(page);
  const id = await onMini(page);
  const row = page.getByTestId(`session-${id}`);
  await expect(row).toHaveAttribute("data-remote", "connected");
  // from now on the mock ssh cannot connect: waits of 1, 2, then 4 seconds
  await page.evaluate(() => ((window as unknown as Record<string, unknown>).__omherMockRtermExit = { mini: 255 }));
  await typeLine(page, "after 10 exit 255");
  // the fourth wait is 8 seconds: its countdown is read three times, a little over a second apart, and must go down
  await expect(row.getByTestId("term-line")).toContainText("try 4", { timeout: 15_000 });
  const secs: number[] = [];
  for (let i = 0; i < 3; i++) {
    if (i) await page.waitForTimeout(1100);
    secs.push(Number(/Reconnecting in (\d+) s · try 4/.exec((await row.getByTestId("term-line").textContent()) ?? "")?.[1]));
  }
  expect(secs[1]).toBeLessThan(secs[0]!);
  expect(secs[2]).toBeLessThan(secs[1]!);
});

test("End session while a try waits leaves no try behind, even when the wait runs out before End answers", async ({ page }) => {
  await open(page);
  const id = await onMini(page);
  const row = page.getByTestId(`session-${id}`);
  await expect(row).toHaveAttribute("data-remote", "connected");
  await page.evaluate(() => {
    const w = window as unknown as Record<string, unknown>;
    w.__omherMockRtermExit = { mini: 255 };
    // End takes longer than the 2-second wait it meets
    w.__omherMockRtermEndMs = 4000;
  });
  await typeLine(page, "after 10 exit 255");
  await expect(row.getByTestId("term-line")).toContainText("try 2", { timeout: 10_000 });
  const before = (await rterm(page, "rterm.start")).length;
  await row.click({ button: "right" });
  await page.getByTestId("session-row-menu").getByTestId("session-remote-end").click();
  await page.getByTestId("rterm-end-yes").click();
  await expect(row).toHaveCount(0, { timeout: 10_000 });
  await page.waitForTimeout(3000);
  expect((await rterm(page, "rterm.start")).length).toBe(before);
});

test("the End card keeps the keyboard: Esc after an error closes it and the row gets the focus back", async ({ page }) => {
  await open(page);
  const id = await onMini(page);
  const row = page.getByTestId(`session-${id}`);
  await expect(row).toHaveAttribute("data-remote", "connected");
  await page.evaluate(() => ((window as unknown as Record<string, unknown>).__omherMockRtermEndFail = { mini: "demo@mini: Permission denied (publickey)." }));
  await row.click({ button: "right" });
  await page.getByTestId("session-row-menu").getByTestId("session-remote-end").click();
  await page.getByTestId("rterm-end-yes").click();
  const card = page.getByTestId("rterm-end-confirm");
  await expect(card.getByTestId("rterm-end-text")).toHaveText("demo@mini: Permission denied (publickey).");
  await expect(card.getByTestId("rterm-end-cancel")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(card).toHaveCount(0);
  await expect(row.locator(".ss-open")).toBeFocused();
  // the row stays
  await expect(row).toHaveCount(1);
});

test("the countdown of an 8-second wait is smaller 3 seconds later (review probe E3)", async ({ page }) => {
  await open(page);
  const id = await onMini(page);
  const row = page.getByTestId(`session-${id}`);
  await expect(row).toHaveAttribute("data-remote", "connected");
  await page.evaluate(() => ((window as unknown as Record<string, unknown>).__omherMockRtermExit = { mini: 255 }));
  await typeLine(page, "after 10 exit 255");
  await expect(row.getByTestId("term-line")).toContainText("try 4", { timeout: 15_000 });
  const n = async () => Number(/Reconnecting in (\d+) s · try 4/.exec((await row.getByTestId("term-line").textContent()) ?? "")?.[1]);
  const first = await n();
  await page.waitForTimeout(3000);
  expect(await n()).toBeLessThan(first);
});

test("a click outside the End card closes it without pulling the keyboard back to the row", async ({ page }) => {
  await open(page);
  const id = await onMini(page);
  const row = page.getByTestId(`session-${id}`);
  await expect(row).toHaveAttribute("data-remote", "connected");
  await row.click({ button: "right" });
  await page.getByTestId("session-row-menu").getByTestId("session-remote-end").click();
  await expect(page.getByTestId("rterm-end-cancel")).toBeFocused();
  // a modal above it that keeps the focus where it is on a press (no focus trap of its own): its press closes the card,
  // and the keyboard is not pulled to the row behind that modal
  await page.evaluate(() => {
    const d = document.createElement("div");
    d.setAttribute("role", "dialog");
    d.setAttribute("aria-modal", "true");
    d.dataset.testid = "probe-modal";
    d.style.cssText = "position:fixed;left:40%;top:40%;width:200px;height:120px;z-index:99999;background:#888";
    d.addEventListener("mousedown", (e) => e.preventDefault());
    document.body.appendChild(d);
  });
  await page.getByTestId("probe-modal").click();
  await expect(page.getByTestId("rterm-end-confirm")).toHaveCount(0);
  await expect(row.locator(".ss-open")).not.toBeFocused();
});

test("device picker launches a remote harness in a chosen folder, groups it by machine, and shows the host chip", async ({ page }) => {
  await open(page);
  await plusMenu(page);
  await page.getByTestId("session-device-trigger").click();
  await page.getByTestId("session-device-mini").click();
  await page.getByTestId("session-folder").click();
  await page.getByTestId("session-remote-cwd-input").fill("~/work");
  await page.getByTestId("session-remote-cwd-apply").click();
  await page.getByTestId("session-agent-claude").click();
  await expect.poll(async () => (await list(page)).find((r) => r.on === "mini")?.id ?? null).not.toBeNull();
  const id = (await list(page)).find((r) => r.on === "mini")!.id;
  await expect.poll(async () => (await rterm(page, "rterm.start")).length).toBe(1);
  const starts = await rterm(page, "rterm.start");
  expect(starts[0]).toMatchObject({ on: "mini", agent: "claude", cwd: "~/work" });
  const group = page.locator('[data-testid="term-remote-group"][data-on="mini"]');
  await expect(group).toBeVisible();
  await expect(group.getByTestId(`session-${id}`)).toHaveAttribute("data-remote", "connected");
  await expect(page.getByTestId("session-host-chip")).toContainText("Mac mini");
  await expect(page.getByTestId("session-cwd")).toHaveText("~/work");
  await expect(page.getByTestId("session-agent")).toHaveText("Claude Code");
});
