// After an unclean end (BOUNDARY rule 36): the shell tells the page how the last run ended before its first script
// (`window.__OMHER_LAST_END__`, src-tauri run_mark.rs; e2e sets the same global). The mock host starts empty on each
// load, as the shell does after a restart, and the resume snapshot is put in this page's storage as omher saved it:
// 1. a clean quit restores every row as before, with no question;
// 2. an unclean end opens one card listing the saved TERMINALS rows by folder (program, name, what it does when it
//    comes back, when it last printed), starts nothing and lists no row until the person answers: Restore selected,
//    Restore all, Start fresh (Undo brings the card back; the rows go once the undo window ends), Decide later (a
//    Needs-you entry, asked again at the next start); the keyboard drives it;
// 3. a crash loop ticks nothing and says so; an update in between is named.
// Shots: OMHER_SHOTS=<dir> -> restore-picker.png, restore-loop.png
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const SHOTS = process.env.OMHER_SHOTS || "";

async function shot(page: Page, name: string) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  await page.waitForTimeout(250);
  await page.screenshot({ path: join(SHOTS, `${name}.png`), animations: "disabled", caret: "initial" });
}

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const WEB = "/home/you/code/web-app";
const OMH = "/home/you/code/omher";
const CONV = "aaaaaaaa-1111-4222-8333-444444444444";
const LAUNCH = 1_900_000_000_000;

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

/** The snapshot omher saved: a Claude Code terminal on its conversation, a Shell row, both running, and an ended Grok. */
const snapshot = (at: number) => ({
  v: 1,
  at,
  bot: null,
  view: "chat",
  session: null,
  panelOpen: false,
  panelTab: "details",
  runsFull: false,
  runId: null,
  drafts: {},
  sessions: [
    { id: "s1", agent: "claude", cwd: WEB, startedAt: at, view: "terminal", open: "terminal", running: true, agentSession: CONV, used: true, title: "Fix the login redirect" },
    { id: "s2", agent: "shell", cwd: OMH, startedAt: at, view: "terminal", running: true },
    { id: "s3", agent: "grok", cwd: WEB, startedAt: at, view: "terminal", running: false, exitCode: 0 },
    // a chat-mode session: kept, never listed in TERMINALS, never asked about
    { id: "s4", agent: "claude", cwd: WEB, startedAt: at, view: "chat", running: false, exitCode: 0, agentSession: "dddddddd-1111-4222-8333-444444444444", title: "A kept chat" },
  ],
});

type End = { unclean: boolean; loop: boolean; from: string | null; launch: number };

/** Load omher as it starts after a run that ended as `end` says (the shell's init script), with the snapshot saved
 *  once at the first load; `term` is the Terminal settings record. */
async function start(page: Page, end: End, term: Record<string, unknown> = {}) {
  await page.addInitScript(
    ([snap, e, settings]) => {
      if (!sessionStorage.getItem("__kept")) {
        for (const k of ["omher.sessions.recent", "omher.sessions.open", "omher.termpanel.tabs", "omher.restore.ask", "__omherMockHistory"]) localStorage.removeItem(k);
        localStorage.setItem("omher.resume", JSON.stringify(snap));
        localStorage.setItem("omher.term", JSON.stringify(settings));
        // the Claude Code terminal's kept history, written five minutes ago
        localStorage.setItem("__omherMockHistory", JSON.stringify({ s1: { text: "done\r\n", at: Math.floor(Date.now() / 1000) - 300 } }));
        sessionStorage.setItem("__kept", "1");
      }
      const w = window as unknown as Record<string, unknown>;
      w.__omherMockAgents = ["claude", "codex", "grok", "omh"];
      // the end the next load is told of (a test changes it before a reload)
      w.__OMHER_LAST_END__ = JSON.parse(sessionStorage.getItem("__end") || "null") ?? e;
    },
    [snapshot(Date.now()), end, term] as const,
  );
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
}

const calls = (page: Page) => page.evaluate(() => (window as unknown as { __omherSessionCalls?: { op: string; agent?: string; cwd?: string; resume?: string; keep?: string[] }[] }).__omherSessionCalls ?? []);
const starts = async (page: Page) => (await calls(page)).filter((c) => c.op === "start");
const saved = (page: Page) => page.evaluate(() => JSON.parse(localStorage.getItem("omher.resume") || "null"));
/** The sessions the page holds (listed in TERMINALS or kept), by id. */
const held = (page: Page) => page.evaluate(() => (window as unknown as { __omherSessions: { getState(): { list: { id: string }[] } } }).__omherSessions.getState().list.map((r) => r.id).sort());
const removed = async (page: Page) => (await calls(page)).filter((c) => c.op === "history.remove" || c.op === "file.remove");
const asked = (page: Page) => page.evaluate(() => JSON.parse(localStorage.getItem("omher.restore.ask") || "null"));
const crash = (over: Partial<End> = {}): End => ({ unclean: true, loop: false, from: null, launch: LAUNCH, ...over });

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("a clean quit restores every row as before, with no question", async ({ page }) => {
  await start(page, { unclean: false, loop: false, from: null, launch: LAUNCH });
  await expect(page.getByTestId("session-s1")).toBeVisible();
  await expect(page.getByTestId("session-s2")).toBeVisible();
  await expect(page.getByTestId("session-s3")).toBeVisible();
  expect(await held(page)).toEqual(["s1", "s2", "s3", "s4"]);
  await expect(page.getByTestId("restore-picker")).toHaveCount(0);
  await expect.poll(() => starts(page)).toEqual([expect.objectContaining({ agent: "claude", cwd: WEB, resume: CONV })]);
  expect(await asked(page)).toBeNull();
});

test("an unclean end asks first: the rows by folder, nothing started or listed until the answer; Restore selected", async ({ page }) => {
  await start(page, crash(), { undoClose: 5 });
  const card = page.getByTestId("restore-picker");
  await expect(card).toBeVisible();
  await expect(card).toContainText("omher did not close normally");
  // by folder, in the saved order: web-app (Claude Code, Grok), then omher (the Shell row)
  await expect(card.getByTestId("restore-folder")).toHaveText(["~/code/web-app", "~/code/omher"]);
  const s1 = card.getByTestId("restore-row-s1");
  await expect(s1).toContainText("Fix the login redirect");
  await expect(s1).toContainText("claude · continues its conversation");
  await expect(s1.getByTestId("restore-printed")).toHaveText(" · last output 5m");
  await expect(card.getByTestId("restore-row-s2")).toContainText("shell · comes back paused");
  await expect(card.getByTestId("restore-row-s3")).toContainText("grok · comes back ended");
  // every row ticked
  for (const id of ["s1", "s2", "s3"]) await expect(card.getByTestId(`restore-row-${id}`)).toHaveAttribute("aria-checked", "true");
  await expect(card.getByTestId("restore-selected")).toHaveText("Restore selected (3)");
  await shot(page, "restore-picker");
  // nothing listed, nothing started, the session it does not ask about is back already, and the snapshot still holds
  // every row; the boot's housekeeping keeps the held rows' files and history
  await expect(page.getByTestId("session-s1")).toHaveCount(0);
  await page.waitForTimeout(300);
  expect(await starts(page)).toEqual([]);
  expect(await held(page)).toEqual(["s4"]);
  expect((await saved(page)).sessions.map((s: { id: string }) => s.id).sort()).toEqual(["s1", "s2", "s3", "s4"]);
  expect(await removed(page)).toEqual([]);
  expect((await calls(page)).find((c) => c.op === "history.prune")?.keep).toEqual(expect.arrayContaining(["s1", "s2", "s3", "s4"]));
  // untick the Shell row and the Grok one, by click and by keyboard
  await card.getByTestId("restore-row-s2").click();
  await expect(card.getByTestId("restore-row-s2")).toHaveAttribute("aria-checked", "false");
  await expect(card.getByTestId("restore-row-s2")).toBeFocused();
  await page.keyboard.press("ArrowUp");
  await expect(card.getByTestId("restore-row-s3")).toBeFocused();
  await page.keyboard.press(" ");
  await expect(card.getByTestId("restore-row-s3")).toHaveAttribute("aria-checked", "false");
  await expect(card.getByTestId("restore-selected")).toHaveText("Restore selected (1)");
  // Enter restores what is ticked, through the same path a clean start takes
  await page.keyboard.press("Enter");
  await expect(card).toHaveCount(0);
  await expect(page.getByTestId("session-s1")).toBeVisible();
  await expect(page.getByTestId("session-s2")).toHaveCount(0);
  await expect(page.getByTestId("session-s3")).toHaveCount(0);
  await expect.poll(() => starts(page)).toEqual([expect.objectContaining({ agent: "claude", cwd: WEB, resume: CONV })]);
  // the unticked rows go as closed rows go, after the undo window: held meanwhile, with Undo
  const toast = page.getByTestId("restore-fresh-toast");
  await expect(toast).toContainText("2 not restored");
  expect(await removed(page)).toEqual([]);
  expect(await asked(page)).toMatchObject({ pending: true, ids: ["s2", "s3"] });
  await expect(toast).toHaveCount(0, { timeout: 8_000 });
  await expect.poll(async () => (await removed(page)).map((c) => `${c.op}:${c.key ?? c.session}`).sort()).toEqual(["file.remove:s2", "file.remove:s3", "history.remove:s2", "history.remove:s3"]);
  await expect.poll(async () => (await saved(page)).sessions.map((s: { id: string }) => s.id).sort()).toEqual(["s1", "s4"]);
  expect(await held(page)).toEqual(["s1", "s4"]);
  expect(await asked(page)).toMatchObject({ launch: LAUNCH, pending: false });
  // a reload of the same run does not ask again
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await expect(page.getByTestId("session-s1")).toBeVisible();
  await expect(page.getByTestId("restore-picker")).toHaveCount(0);
});

test("Restore all brings every row back as a clean start does", async ({ page }) => {
  await start(page, crash());
  await page.getByTestId("restore-row-s1").click();
  await page.getByTestId("restore-all").click();
  await expect(page.getByTestId("restore-picker")).toHaveCount(0);
  for (const id of ["s1", "s2", "s3"]) await expect(page.getByTestId(`session-${id}`)).toBeVisible();
  await expect.poll(() => starts(page)).toEqual([expect.objectContaining({ agent: "claude", resume: CONV })]);
});

test("Start fresh: nothing comes back, Undo brings the question back, and after the undo window the rows go", async ({ page }) => {
  await start(page, crash(), { undoClose: 5 });
  const card = page.getByTestId("restore-picker");
  await card.getByTestId("restore-fresh").click();
  await expect(card).toHaveCount(0);
  const toast = page.getByTestId("restore-fresh-toast");
  await expect(toast).toContainText("Started fresh");
  // within the window: the rows are still held, their files kept
  expect((await saved(page)).sessions).toHaveLength(4);
  expect(await removed(page)).toEqual([]);
  await toast.getByTestId("restore-fresh-undo").click();
  await expect(card).toBeVisible();
  await expect(card.getByTestId("restore-row-s1")).toHaveAttribute("aria-checked", "true");
  // again, and let the window run out
  await card.getByTestId("restore-fresh").click();
  await expect(toast).toBeVisible();
  await expect(toast).toHaveCount(0, { timeout: 8_000 });
  await expect(page.getByTestId("session-s1")).toHaveCount(0);
  await expect.poll(async () => (await saved(page)).sessions.map((s: { id: string }) => s.id)).toEqual(["s4"]);
  await expect.poll(async () => (await removed(page)).filter((c) => c.op === "history.remove").map((c) => c.key).sort()).toEqual(["s1", "s2", "s3"]);
  expect(await starts(page)).toEqual([]);
  expect(await asked(page)).toMatchObject({ pending: false });
});

test("Decide later: a Needs-you entry, nothing restored or removed, and the question again at the next start", async ({ page }) => {
  await start(page, crash());
  const card = page.getByTestId("restore-picker");
  await expect(card).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(card).toHaveCount(0);
  const strip = page.getByTestId("needs-strip");
  // the keyboard lands on the strip that now holds the question
  await expect(strip).toBeFocused();
  await expect(strip).toContainText("1 needs you");
  await expect(strip).toContainText("Restore terminals");
  await page.waitForTimeout(300);
  expect(await starts(page)).toEqual([]);
  expect(await removed(page)).toEqual([]);
  // the entry opens the card again
  await strip.click();
  await page.getByTestId("needs-restore").click();
  await expect(card).toBeVisible();
  await page.getByTestId("restore-later").click();
  await expect(card).toHaveCount(0);
  // a terminal made while the question waits takes an id after the held rows
  await page.getByTestId("session-new").or(page.getByTestId("session-start")).first().click();
  await page.getByTestId("session-agent-shell").click();
  await expect(page.getByTestId("session-s5")).toBeVisible();
  // the snapshot still carries every row, and the question waits for the next start, clean or not
  await expect.poll(async () => (await saved(page)).sessions.map((s: { id: string }) => s.id).sort()).toEqual(["s1", "s2", "s3", "s4", "s5"]);
  expect(await asked(page)).toMatchObject({ pending: true, ids: ["s1", "s2", "s3"] });
  await page.evaluate((l) => sessionStorage.setItem("__end", JSON.stringify({ unclean: false, loop: false, from: null, launch: l + 1 })), LAUNCH);
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await expect(card).toBeVisible();
  // at that start the chat session and the terminal made after Decide later are back while the question still waits;
  // the card lists only the rows it asked about
  await expect(page.getByTestId("session-s5")).toBeVisible();
  expect(await held(page)).toEqual(["s4", "s5"]);
  await expect(card.locator("[data-testid^=restore-row-]")).toHaveCount(3);
  await card.getByTestId("restore-all").click();
  await expect(page.getByTestId("session-s2")).toBeVisible();
});

test("a crash loop ticks nothing and says so; an update in between is named", async ({ page }) => {
  await start(page, crash({ loop: true, from: "0.4.1" }));
  const card = page.getByTestId("restore-picker");
  await expect(card.getByTestId("restore-loop")).toHaveText("It ended unexpectedly twice in a short time, so nothing is ticked.");
  await expect(card).toContainText("omher was updated since then (it was 0.4.1).");
  for (const id of ["s1", "s2", "s3"]) await expect(card.getByTestId(`restore-row-${id}`)).toHaveAttribute("aria-checked", "false");
  await expect(card.getByTestId("restore-selected")).toBeDisabled();
  await shot(page, "restore-loop");
  // Enter with nothing ticked restores nothing
  await card.getByTestId("restore-row-s1").focus();
  await page.keyboard.press("Enter");
  await expect(card).toBeVisible();
  // one row ticked on purpose comes back alone
  await page.keyboard.press(" ");
  await page.keyboard.press("Enter");
  await expect(card).toHaveCount(0);
  await expect(page.getByTestId("session-s1")).toBeVisible();
  await expect(page.getByTestId("session-s2")).toHaveCount(0);
});
