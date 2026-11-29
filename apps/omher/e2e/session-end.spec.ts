// The session ends (mock host; the shell's `session-ending` notice comes through `window.__omherSessionEnding`, as
// src-tauri session_end.rs sends it on a Windows logoff, restart or shutdown, and on the tray's Quit): the page saves
// the resume snapshot and every changed terminal's history once, while the terminals still run, and answers the
// shell; after that the programs dying (Windows kills them before omher) change nothing that was saved: the 400 ms
// debounce, the unload listeners and a closed row's history removal write nothing, so after the restart the rows come
// back as they were. A cancelled logoff resumes saving with one save. Without the notice the same deaths do reach
// what was saved (the control case), which is why the stop is needed.
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const WEB = "/home/you/code/web-app";
const API = "/home/you/code/api-server";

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

async function open(page: Page) {
  await page.addInitScript(() => {
    if (!sessionStorage.getItem("__kept")) {
      for (const k of ["omher.sessions.recent", "omher.sessions.open", "omher.resume", "omher.term.folders", "omher.term", "__omherMockHistory"]) localStorage.removeItem(k);
      sessionStorage.setItem("__kept", "1");
    }
    (window as unknown as Record<string, unknown>).__omherMockAgents = ["claude", "codex"];
  });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
}

type Call = { op: string; key?: string; data?: string };
const list = (page: Page) => page.evaluate(() => (window as any).__omherSessions.getState().list as { id: string; status: string }[]);
const calls = (page: Page) => page.evaluate(() => ((window as any).__omherSessionCalls ?? []) as Call[]);
const historyOps = async (page: Page, op: string) => (await calls(page)).filter((c) => c.op === op);
const raw = (page: Page) => page.evaluate(() => localStorage.getItem("omher.resume"));
const savedRunning = async (page: Page) =>
  (JSON.parse((await raw(page)) || "null")?.sessions ?? []).filter((s: { running?: boolean }) => s.running).map((s: { id: string }) => s.id).sort();
const acks = (page: Page) => page.evaluate(() => ((window as any).__omherSessionEndAcks ?? []) as number[]);
const notify = (page: Page, n: { ending: boolean; ttlMs: number; save?: number }) => page.evaluate((x) => (window as any).__omherSessionEnding(x), n);
const screen = (page: Page) => page.locator('[data-testid="terminal"] .xterm-rows');

async function newShell(page: Page, folder: string): Promise<string> {
  const before = (await list(page)).map((r) => r.id);
  await page.getByTestId("session-new").or(page.getByTestId("session-start")).first().click();
  await expect(page.getByTestId("session-menu")).toBeVisible();
  await page.getByTestId("session-folder").click();
  const recent = page.locator(`[data-testid=session-folder-pick][title="${folder}"]`);
  if (await recent.count()) await recent.click();
  else {
    await page.evaluate((f) => ((window as unknown as Record<string, unknown>).__omherPickFolder = f), folder);
    await page.getByTestId("session-choose").click();
  }
  await page.getByTestId("session-agent-shell").click();
  await expect(page.getByTestId("terminal")).toBeVisible();
  await expect.poll(async () => (await list(page)).find((r) => !before.includes(r.id))?.id ?? null).not.toBeNull();
  const id = (await list(page)).find((r) => !before.includes(r.id))!.id;
  await expect(screen(page)).toContainText("(mock)");
  return id;
}

async function typeLine(page: Page, text: string) {
  await page.locator('[data-testid="terminal"] .xterm-helper-textarea').focus();
  await page.keyboard.type(text);
  await page.keyboard.press("Enter");
}

/** Two Shell rows, both saved as running, the second one's terminal changed since its last history save. */
async function twoRunning(page: Page): Promise<[string, string]> {
  await open(page);
  const a = await newShell(page, WEB);
  const b = await newShell(page, API);
  await expect.poll(() => savedRunning(page)).toEqual([a, b].sort());
  await typeLine(page, "before-the-logoff");
  await expect(screen(page)).toContainText("before-the-logoff");
  return [a, b];
}

/** Windows kills the terminals' programs: each shell ends (`exit` in the mock), and its row closes. */
async function programsDie(page: Page) {
  await typeLine(page, "exit");
  await expect.poll(async () => (await list(page)).length).toBe(1);
  await typeLine(page, "exit");
  await expect.poll(async () => (await list(page)).length).toBe(0);
}

test("the session end saves once while the terminals run, then the dying programs change nothing that was saved", async ({ page }) => {
  const [a, b] = await twoRunning(page);
  const savesBefore = (await historyOps(page, "history.save")).filter((c) => c.key === b).length;

  await notify(page, { ending: true, ttlMs: 120_000, save: 1 });
  // saved first, and answered: the changed terminal's history (with what it showed), the snapshot with both running
  expect(await acks(page)).toEqual([1]);
  const ownSave = (await historyOps(page, "history.save")).filter((c) => c.key === b);
  expect(ownSave.length).toBe(savesBefore + 1);
  expect(ownSave.at(-1)!.data).toContain("before-the-logoff");
  expect(await savedRunning(page)).toEqual([a, b].sort());
  const snapshot = await raw(page);
  const historyCalls = (await calls(page)).filter((c) => c.op.startsWith("history.")).length;

  await programsDie(page);
  // the debounce has had its 400 ms, and the page going away fires its listeners: nothing is written
  await page.waitForTimeout(800);
  await page.evaluate(() => {
    window.dispatchEvent(new Event("pagehide"));
    window.dispatchEvent(new Event("beforeunload"));
  });
  expect(await raw(page)).toBe(snapshot);
  expect((await calls(page)).filter((c) => c.op.startsWith("history.")).length, "no history save or removal").toBe(historyCalls);

  // the logoff is cancelled: saving resumes with one save, which now records what is really there
  await notify(page, { ending: false, ttlMs: 0 });
  await expect.poll(() => savedRunning(page)).toEqual([]);
});

test("without a session end the same deaths reach the saved snapshot and remove the history (why the stop exists)", async ({ page }) => {
  const [a, b] = await twoRunning(page);
  await programsDie(page);
  await expect.poll(() => savedRunning(page)).toEqual([]);
  const removed = (await historyOps(page, "history.remove")).map((c) => c.key).sort();
  expect(removed).toEqual([a, b].sort());
});

test("an installer closing only omher saves and answers without stopping the automatic saves", async ({ page }) => {
  const [a] = await twoRunning(page);
  await notify(page, { ending: false, ttlMs: 0, save: 4 });
  expect(await acks(page)).toEqual([4]);
  await typeLine(page, "exit");
  await expect.poll(async () => (await list(page)).length).toBe(1);
  await expect.poll(() => savedRunning(page)).toEqual([a]);
});
