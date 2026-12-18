// Report a problem and the input trace (BOUNDARY rule 65), against the mock bridge:
// 1. Settings › General's Report… shows the exact text that goes into the new-issue address, a checkbox per line;
//    unticking a line takes it out, and Open in browser hands the opener exactly that text as the address's body;
// 2. Copy puts the shown text on the clipboard;
// 3. the page's private values (Hermes' home, the bots' names, a path or a host in what the shell reports, text typed
//    into a terminal) reach neither the shown text nor the address, also with the trace ticked;
// 4. the app menu's and the tray's item open Settings › General with the dialog;
// 5. the input trace is off by default; on, typing a known secret into a terminal leaves lines that name the row, the
//    writer, the byte count and the kinds of the bytes, never the text; it turns itself off after 30 minutes and says so.
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "r1") res(msg);
    };
    ws.send(JSON.stringify({ id: "r1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

type MockReport = { version?: string; system?: { os?: string; version?: string; arch?: string } };
const PLAIN: MockReport = { version: "1.2.4", system: { os: "macOS", version: "15.6", arch: "aarch64" } };

/** The app with the opener recorded (window.open in the browser build) and the shell's report facts stood in for. */
async function open(page: Page, report: MockReport = PLAIN): Promise<string[]> {
  const opened: string[] = [];
  await page.exposeFunction("__omherOpened", (u: string) => opened.push(u));
  await page.addInitScript((r) => {
    window.open = ((u: string) => {
      (window as unknown as { __omherOpened: (u: string) => void }).__omherOpened(String(u));
      return null;
    }) as typeof window.open;
    for (const k of ["omher.sessions.recent", "omher.sessions.open", "omher.resume", "__omherMockHistory"]) localStorage.removeItem(k);
    const w = window as unknown as Record<string, unknown>;
    w.__omherMockReport = r;
    w.__omherMockAgents = ["claude", "codex"];
    w.__omherPickFolder = "/w/report-check";
  }, report);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  return opened;
}

async function general(page: Page) {
  await page.getByTestId("nav-settings").click();
  await expect(page.getByTestId("settings-nav-general")).toHaveAttribute("aria-current", "page");
}

/** The body an address carries, decoded. */
const bodyOf = (url: string) => decodeURIComponent(new URL(url).search.split("&body=")[1]!.split("&labels=")[0]!);

async function newShell(page: Page): Promise<string> {
  await page.getByTestId("session-new").or(page.getByTestId("session-start")).first().click();
  await page.getByTestId("session-folder").click();
  await page.getByTestId("session-choose").click();
  await page.getByTestId("session-agent-shell").click();
  await expect(page.getByTestId("terminal")).toBeVisible();
  return (await page.getByTestId("terminal").getAttribute("data-session"))!;
}

test("the dialog shows the exact text; unticking a line takes it out of the address the opener gets", async ({ page }) => {
  const opened = await open(page);
  await general(page);
  await page.getByTestId("report-open").click();
  const dlg = page.getByTestId("report-dialog");
  await expect(dlg).toBeVisible();
  const body = page.getByTestId("report-body");
  await expect(body).toContainText("- omher 1.2.4");
  await expect(body).toContainText("- macOS 15.6 (aarch64)");
  await expect(body).toContainText("- Display language: en");
  await expect(body).toContainText("- Runs: on this computer");
  await expect(body).toContainText("- CLIs found:");
  await expect(body).toContainText("claude, codex");
  // no trace yet: nothing to offer
  await expect(page.getByTestId("report-line-trace")).toHaveCount(0);
  // the keyboard starts on Cancel: an Enter right after opening opens nothing
  await expect(page.getByTestId("report-cancel")).toBeFocused();

  await page.getByTestId("report-line-lang").uncheck();
  await expect(body).not.toContainText("Display language");
  const shown = await body.textContent();
  await page.getByTestId("report-go").click();
  await expect(dlg).toHaveCount(0);
  expect(opened).toHaveLength(1);
  const url = opened[0]!;
  expect(url.startsWith("https://github.com/rlaope/oh-my-hermes/issues/new?title=omher%3A%20&body=")).toBe(true);
  expect(url.endsWith("&labels=omher")).toBe(true);
  expect(bodyOf(url)).toBe(shown);
  expect(bodyOf(url)).not.toContain("Display language");
  expect(url.length).toBeLessThanOrEqual(8000);
});

test("Copy puts the shown text on the clipboard; Cancel and Esc open nothing", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const opened = await open(page);
  await general(page);
  await page.getByTestId("report-open").click();
  await page.getByTestId("report-line-system").uncheck();
  const shown = await page.getByTestId("report-body").textContent();
  await page.getByTestId("report-copy").click();
  await expect(page.getByTestId("report-copy")).toHaveText("Copied");
  expect((await page.evaluate(() => navigator.clipboard.readText())).replace(/\r\n/g, "\n")).toBe(shown);
  // a change after the copy is not copied yet
  await page.getByTestId("report-line-system").check();
  await expect(page.getByTestId("report-copy")).toHaveText("Copy");
  await page.getByTestId("report-cancel").click();
  await expect(page.getByTestId("report-dialog")).toHaveCount(0);
  await page.getByTestId("report-open").click();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("report-dialog")).toHaveCount(0);
  expect(opened).toEqual([]);
});

test("only the latest Copy of the current preview can report success or failure", async ({ page }) => {
  type Writes = { pending: { text: string; done: (ok: boolean) => void }[] };
  await page.addInitScript(() => {
    const w = window as unknown as Writes;
    w.pending = [];
    navigator.clipboard.writeText = (text) => new Promise<void>((resolve, reject) => {
      w.pending.push({ text, done: (ok) => ok ? resolve() : reject(new DOMException("Denied", "NotAllowedError")) });
    });
  });
  const finish = (index: number, ok: boolean) => page.evaluate(async ({ index, ok }) => {
    const write = (window as unknown as Writes).pending[index];
    write.done(ok);
    // Allow the promise handler and the resulting render to finish before checking for absent feedback.
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    return write.text;
  }, { index, ok });
  const opened = await open(page);
  await general(page);
  await page.getByTestId("report-open").click();
  await expect(page.getByTestId("report-line-system")).toBeChecked();
  const copy = page.getByTestId("report-copy");
  const alert = page.getByTestId("report-dialog").getByRole("alert");
  const body = page.getByTestId("report-body");
  const lang = page.getByTestId("report-line-lang");
  const a = await body.textContent();

  await copy.click();
  expect(await finish(0, false)).toBe(a);
  await expect(alert).toContainText("Could not copy");
  await copy.click();
  expect(await finish(1, true)).toBe(a);
  await expect(copy).toHaveText("Copied");
  await expect(alert).toHaveCount(0);
  await copy.click();
  await finish(2, false);
  await expect(copy).toHaveText("Copy");
  await expect(alert).toContainText("Could not copy");

  await copy.click();
  await lang.uncheck();
  const b = await body.textContent();
  expect(b).not.toBe(a);
  expect(await finish(3, true)).toBe(a);
  await expect(copy).toHaveText("Copy");
  await expect(alert).toHaveCount(0);
  await copy.click();
  await lang.check();
  expect(await finish(4, false)).toBe(b);
  await expect(alert).toHaveCount(0);

  await lang.uncheck();
  await copy.click();
  await copy.click();
  expect(await finish(6, true)).toBe(b);
  expect(await finish(5, false)).toBe(b);
  await expect(copy).toHaveText("Copied");
  await expect(alert).toHaveCount(0);
  expect(opened).toEqual([]);
});

test("private values reach neither the shown text nor the address, with the trace ticked too", async ({ page }) => {
  const SECRET = "hunter2-private-typed";
  const opened = await open(page, {
    version: "1.2.4 /Users/user2024/omher",
    system: { os: "macOS", version: "15.6 alice-macbook.local", arch: "user2024" },
  });
  // a few keys into a terminal, with the trace on
  await general(page);
  await page.getByTestId("set-trace").click();
  await page.getByRole("button", { name: "Close settings" }).click();
  await newShell(page);
  await page.getByTestId("terminal").click();
  await page.keyboard.type(SECRET);
  await page.keyboard.press("Enter");
  const home = await page.evaluate(async () => {
    const m = await import(/* @vite-ignore */ "/src/state/store.ts");
    return m.getStore().getState().hello?.hermes.home ?? "";
  });
  expect(home.length).toBeGreaterThan(1);
  await general(page);
  await page.getByTestId("report-open").click();
  await page.getByTestId("report-line-trace").check();
  const shown = (await page.getByTestId("report-body").textContent())!;
  expect(shown).toContain("**Input trace**");
  // the typed secret is one run: its key count, not its keys
  expect(shown).toMatch(/ shell shell key 21B text×21\n/);
  await page.getByTestId("report-go").click();
  const url = opened[0]!;
  for (const text of [shown, decodeURIComponent(url)]) {
    for (const s of [SECRET, "hunter2", home, "user2024", "alice-macbook", "Kami", "Friren", "/w/report-check", "report-check"]) {
      expect(text, s).not.toContain(s);
    }
  }
  expect(bodyOf(url)).toBe(shown);
  // what passed its check is still there
  expect(shown).toContain("- omher 1.2.4");
  expect(shown).toContain("- macOS 15.6\n");
});

test("the app menu's and the tray's item open Settings › General with the dialog", async ({ page }) => {
  await open(page);
  await page.evaluate(() => (window as unknown as { __omherMenuReport: () => void }).__omherMenuReport());
  await expect(page.getByTestId("settings-view")).toBeVisible();
  await expect(page.getByTestId("settings-nav-general")).toHaveAttribute("aria-current", "page");
  await expect(page.getByTestId("report-dialog")).toBeVisible();
});

test("the input trace: off by default; on, a secret typed into a terminal leaves kinds and counts, never its text", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const SECRET = "correct-horse-battery-staple";
  await open(page);
  await general(page);
  const toggle = page.getByTestId("set-trace");
  await expect(toggle).toHaveAttribute("aria-checked", "false");
  await expect(page.getByTestId("trace-copy")).toBeDisabled();
  await expect(page.getByTestId("trace-status")).toHaveCount(0);
  // typing while it is off records nothing
  await page.getByRole("button", { name: "Close settings" }).click();
  await newShell(page);
  await page.getByTestId("terminal").click();
  await page.keyboard.type("x");
  await general(page);
  await expect(page.getByTestId("trace-copy")).toBeDisabled();

  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-checked", "true");
  await expect(page.getByTestId("trace-status")).toContainText(/On until \d\d:\d\d · entries kept: 0/);
  await page.getByRole("button", { name: "Close settings" }).click();
  await page.getByTestId("terminal").click();
  await page.keyboard.type(SECRET);
  await page.keyboard.press("Enter");
  await page.keyboard.press("ArrowUp");
  await page.keyboard.press("Escape");
  await general(page);
  await page.getByTestId("trace-copy").click();
  await expect(page.getByTestId("trace-copy")).toHaveText(/Lines copied: \d+/);
  const copied = (await page.evaluate(() => navigator.clipboard.readText())).replace(/\r\n/g, "\n");
  const lines = copied.split("\n");
  // to the second, and the secret is one line: how many keys, never which or when each
  for (const l of lines) expect(l).toMatch(/^\d\d:\d\d:\d\d (agent|shell|panel) [a-z]+ (key|paste|report|prompt|answer|restore|held|drop) \d+B [a-z×+…0-9]+$/);
  expect(lines.filter((l) => / key \d+B text/.test(l))).toEqual([expect.stringMatching(/ shell shell key 28B text×28$/)]);
  expect(lines).toContainEqual(expect.stringMatching(/ shell shell key 1B enter$/));
  expect(lines).toContainEqual(expect.stringMatching(/ shell shell key 3B arrow$/));
  expect(lines).toContainEqual(expect.stringMatching(/ shell shell key 1B esc$/));
  for (const part of [SECRET, "correct", "horse", "battery", "staple"]) expect(copied).not.toContain(part);
  // nothing of it was written to the page's storage either
  const stored = await page.evaluate(() => JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage }));
  for (const part of [SECRET, "horse"]) expect(stored).not.toContain(part);
});

test("the input trace turns itself off after 30 minutes and says so; a reload starts it off", async ({ page }) => {
  await page.clock.install();
  await open(page);
  await general(page);
  await page.getByTestId("set-trace").click();
  await expect(page.getByTestId("set-trace")).toHaveAttribute("aria-checked", "true");
  await page.clock.fastForward("30:01");
  await expect(page.getByTestId("set-trace")).toHaveAttribute("aria-checked", "false");
  await expect(page.getByTestId("trace-status")).toHaveText("Turned itself off after 30 minutes · entries kept until omher quits: 0");
  await page.getByTestId("set-trace").click();
  await page.reload();
  await general(page);
  await expect(page.getByTestId("set-trace")).toHaveAttribute("aria-checked", "false");
});

test("the trace's checkbox says a run's key count shows; with every line unticked the body has no Environment heading", async ({ page }) => {
  await open(page);
  await general(page);
  await page.getByTestId("set-trace").click();
  await page.getByRole("button", { name: "Close settings" }).click();
  await newShell(page);
  await page.getByTestId("terminal").click();
  await page.keyboard.type("abc");
  await general(page);
  await page.getByTestId("report-open").click();
  await expect(page.getByTestId("report-trace-note")).toHaveText("Shows how many keys each typed run had (so a password's length), never which keys.");
  for (const id of ["version", "system", "lang", "mode", "clis"]) await page.getByTestId(`report-line-${id}`).uncheck();
  await expect(page.getByTestId("report-body")).not.toContainText("Environment");
  await page.getByTestId("report-line-trace").check();
  await expect(page.getByTestId("report-body")).toContainText("shell shell key 3B text×3");
  await expect(page.getByTestId("report-body")).not.toContainText("Environment");
});

test("a refused copy says so in a sentence; leaving Settings closes the dialog for good", async ({ page }) => {
  await open(page);
  await general(page);
  await page.getByTestId("report-open").click();
  await page.evaluate(() => {
    navigator.clipboard.writeText = () => Promise.reject(new DOMException("Write permission denied.", "NotAllowedError"));
  });
  await page.getByTestId("report-copy").click();
  await expect(page.getByTestId("report-dialog").getByRole("alert")).toHaveText("Could not copy: the system did not allow the clipboard.");
  // Settings goes away under the dialog (the sidebar's own shortcut back to the chat): it closes, and does not come back
  await page.evaluate(async () => {
    const m = await import(/* @vite-ignore */ "/src/state/store.ts");
    m.getStore().actions.closeSettings();
  });
  await expect(page.getByTestId("settings-view")).toHaveCount(0);
  await expect(page.getByTestId("report-dialog")).toHaveCount(0);
  await general(page);
  await expect(page.getByTestId("report-dialog")).toHaveCount(0);
});


test("over the restore card only the topmost dialog takes Esc, and each keeps its own layout", async ({ page }) => {
  const at = Date.now();
  await page.addInitScript((t) => {
    if (!sessionStorage.getItem("__kept")) {
      for (const k of ["omher.sessions.recent", "omher.sessions.open", "omher.termpanel.tabs", "omher.restore.ask", "__omherMockHistory"]) localStorage.removeItem(k);
      localStorage.setItem(
        "omher.resume",
        JSON.stringify({
          v: 1, at: t, bot: null, view: "chat", session: null, panelOpen: false, panelTab: "details", runsFull: false, runId: null, drafts: {},
          sessions: [{ id: "s2", agent: "shell", cwd: "/home/you/code/omher", startedAt: t, view: "terminal", running: true }],
        }),
      );
      sessionStorage.setItem("__kept", "1");
    }
    const w = window as unknown as Record<string, unknown>;
    w.__omherMockAgents = ["claude", "codex"];
    w.__OMHER_LAST_END__ = { unclean: true, loop: false, from: null, launch: 1_900_000_000_000 };
  }, at);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  const card = page.getByTestId("restore-picker");
  await expect(card).toBeVisible();
  await page.evaluate(() => (window as unknown as { __omherMenuReport: () => void }).__omherMenuReport());
  const dlg = page.getByTestId("report-dialog");
  await expect(dlg).toBeVisible();
  // each its own card: the report's class is not the restore card's
  await expect(dlg).toHaveClass(/\brep-dlg\b/);
  await expect(dlg).not.toHaveClass(/\brp-dlg\b/);
  await expect(card).not.toHaveClass(/\brep-dlg\b/);
  expect(await card.evaluate((el) => el.getBoundingClientRect().width)).toBe(540);
  expect(await dlg.evaluate((el) => el.getBoundingClientRect().width)).toBe(560);
  // Esc closes the report only; the restore question stays open, not filed under Decide later
  await page.keyboard.press("Escape");
  await expect(dlg).toHaveCount(0);
  await expect(card).toBeVisible();
  await page.waitForTimeout(200);
  await expect(page.getByTestId("needs-strip").filter({ hasText: "Restore terminals" })).toHaveCount(0);
  // the next Esc is the card's: Decide later
  await page.keyboard.press("Escape");
  await expect(card).toHaveCount(0);
  await expect(page.getByTestId("needs-strip")).toContainText("Restore terminals");
});

test("over the update confirm the report dialog keeps the keyboard, and Enter there never starts the update", async ({ page }) => {
  // a stand-in for the updater: one update found, downloaded at once; an install is only recorded
  await page.addInitScript(() => {
    const w = window as unknown as Record<string, unknown>;
    const calls: string[] = [];
    w.__updCalls = calls;
    w.__omherUpdateHost = {
      check: async () => ({
        version: "0.1.2",
        download: async (on: (p: { done: number; total: number | null }) => void) => on({ done: 1, total: 1 }),
        cancel: async () => {},
        install: async () => void calls.push("install"),
        later: async () => {},
      }),
      relaunch: async () => void calls.push("relaunch"),
      held: async () => null,
      version: async () => "0.1.1",
      mode: async () => "full",
      failed: async () => null,
    };
  });
  await open(page);
  await page.getByTestId("update-btn").click();
  await page.getByTestId("update-download").click();
  await expect(page.getByTestId("update-btn")).toHaveText("Restart to update");
  await page.getByTestId("update-btn").click();
  await expect(page.getByTestId("update-confirm")).toBeVisible();
  // Help › Report a Problem… while the confirm is open: the report opens over it with the keyboard on Cancel
  await page.evaluate(() => (window as unknown as { __omherMenuReport: () => void }).__omherMenuReport());
  await expect(page.getByTestId("report-dialog")).toBeVisible();
  await expect(page.getByTestId("report-cancel")).toBeFocused();
  await page.waitForTimeout(200);
  await expect(page.getByTestId("report-cancel")).toBeFocused();
  // Tab and Shift+Tab stay in the report
  await page.keyboard.press("Tab");
  expect(await page.evaluate(() => !!document.activeElement?.closest('[data-testid="report-dialog"]'))).toBe(true);
  await page.keyboard.press("Shift+Tab");
  await expect(page.getByTestId("report-cancel")).toBeFocused();
  // Enter presses Cancel, which closes only the report; nothing installs
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("report-dialog")).toHaveCount(0);
  await page.waitForTimeout(300);
  expect(await page.evaluate(() => (window as unknown as { __updCalls: string[] }).__updCalls)).toEqual([]);
  // the confirm, topmost again, takes the keys back: Esc closes it, still without an install
  await expect(page.getByTestId("update-confirm")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("update-confirm")).toHaveCount(0);
  expect(await page.evaluate(() => (window as unknown as { __updCalls: string[] }).__updCalls)).toEqual([]);
});
