// A bot's allowed prompt is delivered safely into a TERMINALS session (mock host, termDeliver.ts). Screens recorded
// from Claude Code 2.1.332 are printed into a Claude Code row's mock pty: the permission dialog (a prompt is never
// typed while it is on screen, so its Enter cannot answer it) and the empty input box after a turn (the prompt is
// pasted alone, Enter goes as its own write once the paste shows in the box).
import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { mock, openApp } from "./term-find-helpers";

// the recordings without the terminal queries Claude Code sends at start and its focus reporting: the mock pty echoes
// what the terminal answers back onto the screen, where the real program reads it instead
const recorded = (name: string) =>
  readFileSync(new URL(`../src/sessions/term/fixtures/${name}`, import.meta.url))
    .toString("utf8")
    .replace(/\x1b\[c|\x1b\[>0q|\x1b\[\?u|\x1b\]7501;\?\x07|\x1b\[\?1004h/g, "");
const DIALOG = recorded("claude-bash-dialog.bin");
const IDLE = recorded("claude-bash-answered.bin");

type W = {
  __omherSessions: { startTerminal(agent: string, cwd?: string): string | null; ptyOf(id: string): number | null; linkOf(id: string): string | null };
  __omherShareFiles?: Record<string, unknown>;
  __omherMockInbox?: { id: string; link: string; prompt: string; from: string; session: string }[];
  __omherSessionCalls?: { op: string; id?: number; data?: string }[];
  __omherShellCalls?: { op: string; id?: number; data?: string }[];
  __omherMockOut(id: number, d: string): boolean;
};
const term = (page: Page, id: string) => page.locator(`[data-testid="terminal"][data-session="${id}"]`);
const out = (page: Page, pty: number, d: string) => page.evaluate(([p, s]) => (window as unknown as W).__omherMockOut(p as number, s as string), [pty, d] as const);
/** What the page sent to pty `pty` (a CLI row's agent host, or a Shell row's login-shell host). */
const writes = (page: Page, pty: number) =>
  page.evaluate((p) => {
    const w = window as unknown as W;
    return [...(w.__omherSessionCalls ?? []), ...(w.__omherShellCalls ?? [])].filter((c) => c.op === "write" && c.id === p).map((c) => c.data ?? "");
  }, pty);
const ask = (page: Page, link: string, prompt: string, id = `${Date.now()}`) =>
  page.evaluate(([l, p, i]) => ((window as unknown as W).__omherMockInbox ??= []).push({ id: i!, link: l!, prompt: p!, from: "Kami", session: "s-1" }), [link, prompt, id] as const);

/** What the status file says came of the bot's last request for link `link`. */
const note = (page: Page, link: string) => page.evaluate((l) => ((window as unknown as W).__omherShareFiles?.[l] as { request?: unknown } | undefined)?.request ?? null, link);

/** A Claude Code row with its mock banner drawn, its pty and its link id, once its status file is written. */
async function claudeRow(page: Page): Promise<{ id: string; pty: number; link: string }> {
  const id = (await page.evaluate(() => (window as unknown as W).__omherSessions.startTerminal("claude", "/home/you/code/web-app")))!;
  await expect(term(page, id).locator(".xterm-rows")).toContainText("(mock)");
  await expect.poll(() => page.evaluate((i) => (window as unknown as W).__omherSessions.ptyOf(i), id)).not.toBeNull();
  const pty = (await page.evaluate((i) => (window as unknown as W).__omherSessions.ptyOf(i), id))!;
  const link = (await page.evaluate((i) => (window as unknown as W).__omherSessions.linkOf(i), id))!.slice(-10);
  await expect.poll(() => page.evaluate(() => Object.keys((window as unknown as W).__omherShareFiles ?? {}))).toContain(link);
  return { id, pty, link };
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("a prompt allowed while Claude Code's permission dialog is on screen types nothing into the dialog", async ({ page }) => {
  await openApp(page);
  const a = await claudeRow(page);
  await out(page, a.pty, `\x1b[2J\x1b[H${DIALOG}`);
  await expect(term(page, a.id).locator(".xterm-rows")).toContainText("Do you want to proceed?");
  const before = (await writes(page, a.pty)).length;
  await ask(page, a.link, "run the tests");
  const card = page.getByTestId("term-share-card");
  await card.getByRole("button", { name: "Allow once" }).click();
  // held, with the reason on the card; not one byte reaches the dialog (its Enter would pick "Yes")
  await expect(card.getByTestId("term-share-wait")).toHaveText("Waiting: a dialog is on screen");
  await page.waitForTimeout(1500);
  expect((await writes(page, a.pty)).slice(before)).toEqual([]);
  // answered: the empty input box is back, and only then the prompt goes, its paste and its Enter two writes
  await out(page, a.pty, `\x1b[2J\x1b[H${IDLE}`);
  await expect.poll(async () => (await writes(page, a.pty)).slice(before), { timeout: 5000 }).toEqual(["\x1b[200~run the tests\x1b[201~", "\r"]);
  await expect(card).toHaveCount(0);
  await expect.poll(() => note(page, a.link)).toMatchObject({ outcome: "typed", reason: "" });
});

test("into an empty Claude Code input box: the paste alone, Enter once the paste shows; keys typed meanwhile follow it", async ({ page }) => {
  await openApp(page);
  const a = await claudeRow(page);
  await out(page, a.pty, `\x1b[2J\x1b[H${IDLE}`);
  const before = (await writes(page, a.pty)).length;
  // the mock pty draws the paste only when told to (as a freshly started Claude Code that is slow to draw it)
  await page.evaluate(() => ((window as unknown as { __omherMockNoEcho?: boolean }).__omherMockNoEcho = true));
  await ask(page, a.link, "explain the failing test", "r-1");
  await page.getByTestId("term-share-card").getByRole("button", { name: "Allow once" }).click();
  await expect.poll(async () => (await writes(page, a.pty)).slice(before)).toEqual(["\x1b[200~explain the failing test\x1b[201~"]);
  // the person types while the paste waits to be seen: held, not written
  await term(page, a.id).locator(".xterm-helper-textarea").focus();
  await page.keyboard.type("ok");
  await page.waitForTimeout(600);
  expect((await writes(page, a.pty)).slice(before)).toEqual(["\x1b[200~explain the failing test\x1b[201~"]);
  // the paste shows in the box: Enter, then the held keys, in order
  await out(page, a.pty, "explain the failing test");
  await expect.poll(async () => (await writes(page, a.pty)).slice(before)).toEqual(["\x1b[200~explain the failing test\x1b[201~", "\r", "ok"]);
  await expect.poll(() => note(page, a.link)).toMatchObject({ id: "r-1", outcome: "typed" });
});

test("a request raised for the Claude Code a shell ran is refused once the shell is back in front", async ({ page }) => {
  await openApp(page);
  const id = (await page.evaluate(() => (window as unknown as W).__omherSessions.startTerminal("shell", "/home/you/code/web-app")))!;
  await expect(term(page, id).locator(".xterm-rows")).toContainText("login shell in");
  await expect.poll(() => page.evaluate((i) => (window as unknown as W).__omherSessions.ptyOf(i), id)).not.toBeNull();
  const pty = (await page.evaluate((i) => (window as unknown as W).__omherSessions.ptyOf(i), id))!;
  const link = (await page.evaluate((i) => (window as unknown as W).__omherSessions.linkOf(i), id))!.slice(-10);
  await expect.poll(() => page.evaluate(() => Object.keys((window as unknown as W).__omherShareFiles ?? {}))).toContain(link);
  const fg = (agent: string | null) => page.evaluate(([p, a]) => (window as unknown as { __omherEmitSessionFg(e: object): void }).__omherEmitSessionFg({ id: p, agent: a }), [pty, agent] as const);
  await fg("claude");
  await expect(page.getByTestId(`session-${id}`)).toContainText("Claude Code");
  const before = (await writes(page, pty)).length;
  await ask(page, link, "continue with the plan", "r-2");
  const card = page.getByTestId("term-share-card");
  await expect(card).toHaveCount(1);
  // Claude Code quits: its shell is in front again
  await fg(null);
  await card.getByRole("button", { name: "Allow once" }).click();
  await expect(card.getByTestId("term-share-outcome")).toHaveAttribute("data-why", "changed");
  await expect(card.getByTestId("term-share-outcome")).toContainText("Not typed: the program in this terminal is not the one the request was made for.");
  await page.waitForTimeout(800);
  expect((await writes(page, pty)).slice(before)).toEqual([]);
  await expect.poll(() => note(page, link)).toMatchObject({ id: "r-2", outcome: "refused", reason: "changed" });
  await card.getByRole("button", { name: "Dismiss" }).click();
  await expect(card).toHaveCount(0);
});

test("a prompt of several lines is refused where bracketed paste is off, never typed line by line", async ({ page }) => {
  await openApp(page);
  const id = (await page.evaluate(() => (window as unknown as W).__omherSessions.startTerminal("shell", "/home/you/code/web-app")))!;
  await expect(term(page, id).locator(".xterm-rows")).toContainText("login shell in");
  await expect.poll(() => page.evaluate((i) => (window as unknown as W).__omherSessions.ptyOf(i), id)).not.toBeNull();
  const pty = (await page.evaluate((i) => (window as unknown as W).__omherSessions.ptyOf(i), id))!;
  const link = (await page.evaluate((i) => (window as unknown as W).__omherSessions.linkOf(i), id))!.slice(-10);
  await expect.poll(() => page.evaluate(() => Object.keys((window as unknown as W).__omherShareFiles ?? {}))).toContain(link);
  const before = (await writes(page, pty)).length;
  await ask(page, link, "rm -rf build\nmake");
  const card = page.getByTestId("term-share-card");
  await card.getByRole("button", { name: "Allow once" }).click();
  await expect(card.getByTestId("term-share-outcome")).toHaveAttribute("data-why", "multiline");
  await page.waitForTimeout(800);
  expect((await writes(page, pty)).slice(before)).toEqual([]);
});

test("a prompt longer than its card must be read to its end before Allow", async ({ page }) => {
  await openApp(page);
  const a = await claudeRow(page);
  await ask(page, a.link, Array.from({ length: 40 }, (_, i) => `step ${i + 1}`).join("\n"));
  const card = page.getByTestId("term-share-card");
  const allow = card.getByRole("button", { name: "Allow once" });
  await expect(allow).toBeDisabled();
  await expect(allow).toHaveAttribute("title", "Read the whole prompt to allow it");
  // scrolled to its end: Allow can be pressed
  await card.getByTestId("term-share-prompt").evaluate((e) => {
    e.scrollTop = e.scrollHeight;
    e.dispatchEvent(new Event("scroll"));
  });
  await expect(allow).toBeEnabled();
  // another one opened whole with Show all
  await ask(page, a.link, Array.from({ length: 40 }, (_, i) => `other ${i + 1}`).join("\n"));
  const second = card.nth(1);
  await expect(second.getByRole("button", { name: "Allow once" })).toBeDisabled();
  await second.getByRole("button", { name: "Show all" }).click();
  await expect(second.getByRole("button", { name: "Allow once" })).toBeEnabled();
  await expect(second.getByTestId("term-share-prompt")).toContainText("other 40");
});
