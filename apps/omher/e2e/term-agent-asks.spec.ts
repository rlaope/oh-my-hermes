// A Claude Code or Codex in a TERMINALS row that stops on its permission dialog is an ask (mock host): the screen
// recorded from Claude Code 2.1.332 is printed into a Claude Code row's mock pty and the Needs-you strip shows it
// within a second, the Dock count goes up by one, its row's mark says it waits, and ⌘J/Ctrl+J opens that row with
// the keyboard in its terminal. Output that clears the dialog takes it away; the same words printed by a plain shell
// never count; with the setting off nothing shows. With OMHER_SHOTS=<dir> it writes dask-needs-{dark,light}.png.
import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { mock, openApp, usePlatform } from "./term-find-helpers";

const SHOTS = process.env.OMHER_SHOTS || "";
// the recording without the terminal queries Claude Code sends at start (device attributes, version, keyboard mode)
// and its focus reporting: the mock pty echoes what the terminal answers back onto the screen, where the real program
// reads it instead
const recorded = (name: string) =>
  readFileSync(new URL(`../src/sessions/term/fixtures/${name}`, import.meta.url))
    .toString("utf8")
    .replace(/\x1b\[c|\x1b\[>0q|\x1b\[\?u|\x1b\]7501;\?\x07|\x1b\[\?1004h/g, "");
const DIALOG = recorded("claude-bash-dialog.bin");
const ANSWERED = recorded("claude-bash-answered.bin");

type Sessions = { startTerminal(agent: string, cwd?: string): string | null; ptyOf(id: string): number | null };
const sessions = "__omherSessions";
const start = (page: Page, agent: string, cwd: string) => page.evaluate(([a, c, k]) => (window as unknown as Record<string, Sessions>)[k as string].startTerminal(a as string, c as string), [agent, cwd, sessions] as const);
const out = (page: Page, id: number, d: string) => page.evaluate(([p, s]) => (window as unknown as { __omherMockOut(p: number, d: string): boolean }).__omherMockOut(p as number, s as string), [id, d] as const);
const badge = (page: Page) => page.evaluate(() => (window as unknown as { __omherBadge?: number }).__omherBadge ?? 0);
const mod = async (page: Page) => ((await page.evaluate(() => /Mac/.test(navigator.platform))) ? "Meta" : "Control");
const term = (page: Page, id: string) => page.locator(`[data-testid="terminal"][data-session="${id}"]`);

async function ptyOf(page: Page, id: string): Promise<number> {
  await expect.poll(() => page.evaluate(([i, k]) => (window as unknown as Record<string, Sessions>)[k as string].ptyOf(i as string), [id, sessions] as const)).not.toBeNull();
  return (await page.evaluate(([i, k]) => (window as unknown as Record<string, Sessions>)[k as string].ptyOf(i as string), [id, sessions] as const))!;
}

/** A Claude Code row (its own program, no shell under it) with its mock banner drawn. */
async function claudeRow(page: Page, cwd = "/home/you/code/web-app"): Promise<{ id: string; pty: number }> {
  const id = (await start(page, "claude", cwd))!;
  await expect(term(page, id).locator(".xterm-rows")).toContainText("(mock)");
  return { id, pty: await ptyOf(page, id) };
}

/** Clear the screen and draw the recorded dialog, as Claude Code does when it stops to ask. */
const showDialog = (page: Page, pty: number) => out(page, pty, `\x1b[2J\x1b[H${DIALOG}`);

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("a Claude Code row's permission dialog is an ask: strip, Dock count, row mark; ⌘J focuses its terminal; answered, it leaves", async ({ page }) => {
  await openApp(page);
  const before = await badge(page);
  const a = await claudeRow(page);
  // another row in front, so ⌘J has somewhere to go
  const b = await claudeRow(page, "/home/you/code/api-server");
  await expect(term(page, b.id)).toBeVisible();
  await expect(page.getByTestId("needs-strip")).toHaveCount(0);

  const t0 = Date.now();
  await showDialog(page, a.pty);
  await expect(page.getByTestId("needs-strip")).toBeVisible({ timeout: 1000 });
  expect(Date.now() - t0).toBeLessThan(1000);
  await expect(page.getByTestId("needs-line")).toContainText("web-app · Claude Code");
  await expect.poll(() => badge(page)).toBe(before + 1);
  await expect(page.getByTestId(`session-${a.id}`).getByTestId("term-status")).toHaveAttribute("data-status", "bell");

  // the list: the agent's mark, Approve, the dialog's one line
  await page.getByTestId("needs-strip").click();
  const item = page.getByTestId("needs-item");
  await expect(item).toHaveCount(1);
  await expect(item.getByTestId("needs-tag")).toHaveText("Approve");
  await expect(item).toContainText("Bash command: touch probe.txt");
  await expect(item.getByTestId("session-face")).toBeVisible();
  await page.keyboard.press("Escape");

  // ⌘J (Ctrl+J off macOS) opens the asking row with the keyboard in its terminal
  await page.locator("body").click({ position: { x: 2, y: 2 } });
  await page.keyboard.press(`${await mod(page)}+KeyJ`);
  await expect(term(page, a.id)).toBeVisible();
  await expect.poll(() => page.evaluate((id) => !!document.activeElement?.closest(`[data-testid="terminal"][data-session="${id}"]`), a.id)).toBe(true);

  // answered: the screen after the dialog has no dialog, and the ask leaves
  await out(page, a.pty, `\x1b[2J\x1b[H${ANSWERED}`);
  await expect(page.getByTestId("needs-strip")).toHaveCount(0);
  await expect.poll(() => badge(page)).toBe(before);
  await expect(page.getByTestId(`session-${a.id}`).getByTestId("term-status")).not.toHaveAttribute("data-status", "bell");
});

test("Ctrl+J off macOS opens the asking row too", async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(navigator, "platform", { configurable: true, get: () => "Win32" }));
  await usePlatform(page);
  await openApp(page);
  const a = await claudeRow(page);
  const b = await claudeRow(page, "/home/you/code/api-server");
  await expect(term(page, b.id)).toBeVisible();
  await showDialog(page, a.pty);
  await expect(page.getByTestId("needs-strip")).toBeVisible();
  await page.locator("body").click({ position: { x: 2, y: 2 } });
  await page.keyboard.press("Control+KeyJ");
  await expect(term(page, a.id)).toBeVisible();
  await expect.poll(() => page.evaluate((id) => !!document.activeElement?.closest(`[data-testid="terminal"][data-session="${id}"]`), a.id)).toBe(true);
});

test("a plain shell printing the same dialog never counts", async ({ page }) => {
  await openApp(page);
  const id = (await start(page, "shell", "/home/you/code/web-app"))!;
  await expect(term(page, id).locator(".xterm-rows")).toContainText("login shell in");
  const pty = await ptyOf(page, id);
  await showDialog(page, pty);
  await expect(term(page, id).locator(".xterm-rows")).toContainText("Do you want to proceed?");
  await page.waitForTimeout(1200);
  await expect(page.getByTestId("needs-strip")).toHaveCount(0);
});

test("with the setting off nothing shows; turned off while one shows, it leaves", async ({ page }) => {
  await openApp(page, { term: { agentAsks: false } });
  const a = await claudeRow(page);
  await showDialog(page, a.pty);
  await expect(term(page, a.id).locator(".xterm-rows")).toContainText("Do you want to proceed?");
  await page.waitForTimeout(1200);
  await expect(page.getByTestId("needs-strip")).toHaveCount(0);

  // on in Settings › Terminal: the next output reads it
  await page.evaluate(async () => {
    const m = (await import("/src/sessions/term/settings.ts" as string)) as { writeTermSettings(p: object): void };
    m.writeTermSettings({ agentAsks: true });
  });
  await showDialog(page, a.pty);
  await expect(page.getByTestId("needs-strip")).toBeVisible();
  // and off again: gone at once
  await page.evaluate(async () => {
    const m = (await import("/src/sessions/term/settings.ts" as string)) as { writeTermSettings(p: object): void };
    m.writeTermSettings({ agentAsks: false });
  });
  await expect(page.getByTestId("needs-strip")).toHaveCount(0);
});

test("the Settings › Terminal switch is on by default", async ({ page }) => {
  await openApp(page);
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-terminal").click();
  const row = page.getByTestId("term-agent-asks-row");
  await expect(row).toContainText("Agent asks in Needs you");
  await expect(page.getByTestId("term-agent-asks").getByRole("radio", { name: "On" })).toHaveAttribute("aria-checked", "true");
});

// ---- answering from the card: arrow keys and Enter, only on a click, only while the same menu is on screen ----------

type Answer = { answerTermAsk(id: string, key: string, pick: number | "dismiss"): Promise<boolean> };
const writes = (page: Page, pty: number) =>
  page.evaluate((p) => ((window as unknown as { __omherSessionCalls?: { op: string; id?: number; data?: string }[] }).__omherSessionCalls ?? []).filter((c) => c.op === "write" && c.id === p).map((c) => c.data ?? ""), pty);
/** The menu key the card holds for row `id` now. */
const cardKey = (page: Page, id: string) =>
  page.evaluate(async (i) => {
    const m = (await import("/src/sessions/termAsks.ts" as string)) as { termAsks(): { session: string; menu?: { key: string } | null }[] };
    return m.termAsks().find((a) => a.session === i)?.menu?.key ?? null;
  }, id);
/** The recorded dialog's menu as the mock program moves it: options on rows 21, 22, 24 and 25 (the second wraps), the mark in column 2, on option
 *  `at`; arrow keys in the normal cursor mode (Claude Code's recording does not set application cursor keys). */
const menuAt = (page: Page, pty: number, at: number) =>
  page.evaluate(([p, a]) => (window as unknown as { __omherMockMenu(p: number, m: { rows: number[]; col: number; at: number; app: boolean } | null): void }).__omherMockMenu(p as number, { rows: [21, 22, 24, 25], col: 2, at: a as number, app: false }), [pty, at] as const);
const answer = (page: Page, id: string, key: string, pick: number | "dismiss") =>
  page.evaluate(([i, k, p, n]) => (window as unknown as Record<string, Answer>)[n as string].answerTermAsk(i as string, k as string, p as number | "dismiss"), [id, key, pick, sessions] as const);

test("the card answers a recorded dialog: its options, the arrow keys to the one clicked, then Enter once the cursor shows there", async ({ page }) => {
  await openApp(page);
  const a = await claudeRow(page);
  await showDialog(page, a.pty);
  await menuAt(page, a.pty, 0);
  await page.getByTestId("needs-strip").click();
  const acts = page.getByTestId("needs-term-acts");
  await expect(acts.getByTestId("needs-term-context")).toContainText("touch probe.txt");
  const opts = acts.getByTestId("needs-term-opt");
  await expect(opts).toHaveCount(4);
  await expect(opts.nth(0)).toContainText("Yes");
  // the options that change Claude Code's own rules are shown, answered only in the terminal
  await expect(opts.nth(1)).toBeDisabled();
  await expect(opts.nth(2)).toBeDisabled();
  await expect(opts.nth(1)).toHaveAttribute("title", "This one changes the agent's own rules or needs typing: answer it in the terminal");
  await expect(acts.getByTestId("needs-term-dismiss")).toBeVisible();
  const before = (await writes(page, a.pty)).length;
  await opts.nth(3).click();
  // from "1. Yes" (the cursor) down three rows to "4. No" in one write; once the mark shows on "4. No", Enter as its
  // own write: never a digit
  await expect.poll(async () => (await writes(page, a.pty)).slice(before)).toEqual(["\x1b[B\x1b[B\x1b[B", "\r"]);
  await expect(term(page, a.id).locator(".xterm-rows")).toContainText("❯ 4. No");
});

test("a long command in a narrow terminal is an ask, and nothing allows it before all of it was shown", async ({ page }, info) => {
  await page.setViewportSize({ width: 770, height: 640 });
  await openApp(page);
  const a = await claudeRow(page);
  // recorded from Claude Code 2.1.358 at 60 columns, where one option takes six rows (its paths changed)
  const long = recorded("claude-long-dialog-60.bin");
  // another dialog closes the list: open it again
  const show = async (d: string) => {
    await out(page, a.pty, `\x1b[2J\x1b[H${d}`);
    await page.waitForTimeout(700);
    if (!(await page.getByTestId("needs-term-acts").count())) await page.getByTestId("needs-strip").click();
  };
  await show(long);
  const acts = page.getByTestId("needs-term-acts");
  const yes = acts.getByTestId("needs-term-opt").first();
  const text = acts.getByTestId("needs-term-context");
  await expect(text).toContainText("mkdir -p build/output/reports && touch");
  // it fits: shown whole, nothing to open
  await expect(acts.getByTestId("needs-term-all")).toHaveCount(0);
  expect(await text.evaluate((e) => e.scrollHeight <= e.clientHeight + 1)).toBe(true);
  await expect(yes).toBeEnabled();

  // the same dialog about a longer command: more than the card shows
  const rows = ["─".repeat(60), " Bash command", " Tidy up", "╌".repeat(60), ...Array.from({ length: 10 }, (_, i) => ` │ echo step ${i + 1} of the long command`), " │ rm -rf ~/work", "╌".repeat(60), " Do you want to proceed?", " ❯ 1. Yes", "   2. Yes, and don't ask again for echo", "   3. No", "", " esc to cancel"];
  await show(rows.join("\r\n"));
  await expect(text).toContainText("echo step 10");
  await expect(yes).toBeDisabled();
  await expect(yes).toHaveAttribute("title", "Read the whole prompt to allow it");
  await expect(acts.getByTestId("needs-term-opt").nth(2)).toBeEnabled();
  await page.screenshot({ path: info.outputPath("long.png") });
  const before = (await writes(page, a.pty)).length;
  await page.getByTestId("needs-item").focus();
  await page.keyboard.press("1");
  await acts.getByTestId("needs-term-all").focus();
  await page.keyboard.press("1");
  await page.waitForTimeout(400);
  expect((await writes(page, a.pty)).slice(before)).toEqual([]);
  await acts.getByTestId("needs-term-all").click();
  expect(await text.evaluate((e) => e.scrollHeight <= e.clientHeight + 1)).toBe(true);
  await expect(text).toContainText("rm -rf ~/work");
  await expect(yes).toBeEnabled();
  await page.screenshot({ path: info.outputPath("long-open.png") });
  // the key counts now too
  await page.getByTestId("needs-item").focus();
  await page.keyboard.press("1");
  await expect.poll(async () => (await writes(page, a.pty)).slice(before)).toEqual(["\r"]);

  // its top out of sight: only the terminal can allow it
  await show(rows.slice(5).join("\r\n"));
  await expect(yes).toBeDisabled();
  await expect(acts.getByTestId("needs-term-partial")).toHaveText("This card can't show all of this request. Read it in the terminal to allow it.");
  await expect(yes).toHaveAttribute("title", /Read it in the terminal/);
  await page.screenshot({ path: info.outputPath("partial.png") });
  await expect(acts.getByTestId("needs-term-opt").nth(2)).toBeEnabled();
});

test("arrow keys the program did not take (dropped, merged, or another cursor mode): no Enter, and the card says the answer was not sent", async ({ page }) => {
  await openApp(page);
  const a = await claudeRow(page);
  await showDialog(page, a.pty);
  // the program reads application cursor keys only: the normal-mode arrow the card sends does not move its mark
  await page.evaluate((p) => (window as unknown as { __omherMockMenu(p: number, m: { rows: number[]; col: number; at: number; app: boolean }): void }).__omherMockMenu(p, { rows: [21, 22, 24, 25], col: 2, at: 0, app: true }), a.pty);
  await page.getByTestId("needs-strip").click();
  await expect(page.getByTestId("needs-term-opt")).toHaveCount(4);
  const before = (await writes(page, a.pty)).length;
  await page.getByTestId("needs-term-opt").nth(3).click();
  await expect(page.getByTestId("needs-term-unsent")).toBeVisible();
  await expect(page.getByTestId("needs-term-unsent")).toContainText("Not sent");
  await page.waitForTimeout(800);
  // the arrow keys, then nothing: never Enter while the cursor is on "1. Yes"
  expect((await writes(page, a.pty)).slice(before)).toEqual(["\x1b[B\x1b[B\x1b[B"]);
  // the same with a program that never moves its mark (no menu the mock follows)
  await page.evaluate((p) => (window as unknown as { __omherMockMenu(p: number, m: null): void }).__omherMockMenu(p, null), a.pty);
  await page.waitForTimeout(1300);
  const n = (await writes(page, a.pty)).length;
  await page.getByTestId("needs-term-opt").nth(3).click();
  await page.waitForTimeout(800);
  expect((await writes(page, a.pty)).slice(n)).toEqual(["\x1b[B\x1b[B\x1b[B"]);
  expect((await writes(page, a.pty)).slice(before)).not.toContain("\r");
});

test("1, 2, 3 on the entry answer as a click does; Dismiss sends Esc", async ({ page }) => {
  await openApp(page);
  const a = await claudeRow(page);
  await showDialog(page, a.pty);
  await page.getByTestId("needs-strip").click();
  const before = (await writes(page, a.pty)).length;
  await page.getByTestId("needs-term-opt").first().focus();
  // 2 is "always allow": not answered from here, nothing sent
  await page.keyboard.press("2");
  await page.waitForTimeout(400);
  expect((await writes(page, a.pty)).slice(before)).toEqual([]);
  await page.keyboard.press("1");
  await expect.poll(async () => (await writes(page, a.pty)).slice(before)).toEqual(["\r"]);
  // the next dialog, dismissed (after the 1.2 s between answers)
  await page.waitForTimeout(1300);
  await showDialog(page, a.pty);
  await page.getByTestId("needs-strip").click();
  const n = (await writes(page, a.pty)).length;
  await page.getByTestId("needs-term-dismiss").click();
  await expect.poll(async () => (await writes(page, a.pty)).slice(n)).toEqual(["\x1b"]);
});

test("a menu that changed since the card read it is not answered, and the card reads it again; a second click within 1.2 s is ignored", async ({ page }) => {
  await openApp(page);
  const a = await claudeRow(page);
  await showDialog(page, a.pty);
  await page.getByTestId("needs-strip").click();
  await expect(page.getByTestId("needs-term-opt")).toHaveCount(4);
  const key = (await cardKey(page, a.id))!;
  expect(key).toBeTruthy();
  const before = (await writes(page, a.pty)).length;
  // the person moved the cursor in the terminal: "❯" is now on row 2
  await out(page, a.pty, "\x1b[21;2H \x1b[22;2H❯");
  await menuAt(page, a.pty, 1);
  expect(await answer(page, a.id, key, 3)).toBe(false);
  expect((await writes(page, a.pty)).slice(before)).toEqual([]);
  await expect(page.getByTestId("needs-term-opt").nth(1)).toHaveClass(/\bcur\b/);
  // the menu as it is now: two clicks at once, one answer (from row 2 up to "1. Yes", then Enter)
  const now = (await cardKey(page, a.id))!;
  expect(now).not.toBe(key);
  const both = await page.evaluate(
    ([i, k, n]) => {
      const s = (window as unknown as Record<string, Answer>)[n as string];
      return Promise.all([s.answerTermAsk(i as string, k as string, 0), s.answerTermAsk(i as string, k as string, 0)]);
    },
    [a.id, now, sessions] as const,
  );
  expect(both).toEqual([true, false]);
  await expect.poll(async () => (await writes(page, a.pty)).slice(before)).toEqual(["\x1b[A", "\r"]);
  // and the screen without a dialog: nothing is sent, the entry leaves
  await out(page, a.pty, `\x1b[2J\x1b[H${ANSWERED}`);
  await page.waitForTimeout(1300);
  expect(await answer(page, a.id, now, 0)).toBe(false);
  expect((await writes(page, a.pty)).slice(before)).toEqual(["\x1b[A", "\r"]);
  await expect(page.getByTestId("needs-strip")).toHaveCount(0);
});

// the same dialog about another command: the same question and options, the cursor on the same row (confirm review N2)
const OTHER = DIALOG.replace("\x1b[2Gtouch\x1b[8Gprobe.txt", "\x1b[2Grm -rf ~/work");

test("a dialog of the same shape about another command is not the one the card showed: nothing is sent, not even Enter", async ({ page }) => {
  expect(OTHER).not.toBe(DIALOG);
  await openApp(page);
  const a = await claudeRow(page);
  await showDialog(page, a.pty);
  await page.getByTestId("needs-strip").click();
  await expect(page.getByTestId("needs-term-context")).toContainText("touch probe.txt");
  const key = (await cardKey(page, a.id))!;
  const before = (await writes(page, a.pty)).length;
  // answered in the terminal, and the next tool call's dialog drawn in its place before the card reads it again
  await out(page, a.pty, `\x1b[2J\x1b[H${OTHER}`);
  await expect(term(page, a.id).locator(".xterm-rows")).toContainText("rm -rf ~/work");
  // "1. Yes" with the cursor already on it: before, this passed and Enter alone approved the other command
  expect(await answer(page, a.id, key, 0)).toBe(false);
  expect((await writes(page, a.pty)).slice(before)).toEqual([]);
  await expect(page.getByTestId("needs-term-context")).toContainText("rm -rf ~/work");
});

test("a key of the person's in the terminal while the card's answer waits for its Enter stops it (confirm review S1)", async ({ page }) => {
  await openApp(page);
  const a = await claudeRow(page);
  await showDialog(page, a.pty);
  // the program reads application cursor keys only, so the card's arrows do not move its mark: the answer waits
  await page.evaluate((p) => (window as unknown as { __omherMockMenu(p: number, m: { rows: number[]; col: number; at: number; app: boolean }): void }).__omherMockMenu(p, { rows: [21, 22, 24, 25], col: 2, at: 0, app: true }), a.pty);
  await page.getByTestId("needs-strip").click();
  await expect(page.getByTestId("needs-term-opt")).toHaveCount(4);
  const key = (await cardKey(page, a.id))!;
  const before = (await writes(page, a.pty)).length;
  await page.evaluate(([i, k, n]) => {
    const w = window as unknown as Record<string, unknown>;
    w.__answering = (w[n as string] as Answer).answerTermAsk(i as string, k as string, 3);
  }, [a.id, key, sessions] as const);
  await expect.poll(async () => (await writes(page, a.pty)).slice(before)).toEqual(["\x1b[B\x1b[B\x1b[B"]);
  // the person presses a key there, then the mark lands on "4. No" (another dialog of the same shape, its cursor moved)
  await term(page, a.id).locator("textarea").focus();
  await page.keyboard.press("x");
  await expect.poll(async () => (await writes(page, a.pty)).slice(before)).toEqual(["\x1b[B\x1b[B\x1b[B", "x"]);
  await out(page, a.pty, "\x1b[21;2H \x1b[25;2H❯");
  expect(await page.evaluate(() => (window as unknown as { __answering: Promise<boolean> }).__answering)).toBe(false);
  await page.waitForTimeout(400);
  // no Enter after the person's key
  expect((await writes(page, a.pty)).slice(before)).toEqual(["\x1b[B\x1b[B\x1b[B", "x"]);
  await expect(page.getByTestId("needs-term-unsent")).toBeVisible();
});

test("a key of the person's that lands while the card's arrow keys are still being written stops it too (second pass A3)", async ({ page }) => {
  await openApp(page);
  const a = await claudeRow(page);
  await showDialog(page, a.pty);
  await menuAt(page, a.pty, 0);
  // the arrow write's round trip takes 2.5 s; the program moves its mark at once and draws nothing of what it is sent,
  // so only the input count can stop the answer
  await page.evaluate(() => Object.assign(window, { __omherMockSlowArrows: 2500, __omherMockNoEcho: true }));
  await page.getByTestId("needs-strip").click();
  await expect(page.getByTestId("needs-term-opt")).toHaveCount(4);
  const key = (await cardKey(page, a.id))!;
  const before = (await writes(page, a.pty)).length;
  await page.evaluate(([i, k, n]) => {
    const w = window as unknown as Record<string, unknown>;
    w.__answering = (w[n as string] as Answer).answerTermAsk(i as string, k as string, 3);
  }, [a.id, key, sessions] as const);
  await expect.poll(async () => (await writes(page, a.pty)).slice(before)).toEqual(["\x1b[B\x1b[B\x1b[B"]);
  await expect(term(page, a.id).locator(".xterm-rows")).toContainText("❯ 4. No");
  // the person's key while that write is still out
  await term(page, a.id).locator("textarea").focus();
  await page.keyboard.press("x");
  expect(await page.evaluate(() => (window as unknown as { __answering: Promise<boolean> }).__answering)).toBe(false);
  await page.waitForTimeout(300);
  expect((await writes(page, a.pty)).slice(before)).toEqual(["\x1b[B\x1b[B\x1b[B", "x"]);
});

for (const theme of ["dark", "light"] as const) {
  test(`shot: the Needs-you list with a terminal agent's ask (${theme})`, async ({ page }) => {
    test.skip(!SHOTS, "set OMHER_SHOTS to write screenshots");
    await page.setViewportSize({ width: 1280, height: 800 });
    await openApp(page, { theme });
    const a = await claudeRow(page);
    await showDialog(page, a.pty);
    await expect(page.getByTestId("needs-strip")).toBeVisible();
    await page.getByTestId("needs-strip").click();
    await expect(page.getByTestId("needs-item")).toHaveCount(1);
    await page.waitForTimeout(300);
    await page.screenshot({ path: join(SHOTS, `dask-needs-${theme}.png`) });
  });
}

test("an approval the card answered no longer waits by Claude Code's hook record (rule 66, review M3)", async ({ page }) => {
  await openApp(page);
  await page.evaluate(async () => {
    const m = (await import("/src/sessions/term/settings.ts" as string)) as { writeTermSettings(p: object): void };
    m.writeTermSettings({ claudeHooks: true });
  });
  const a = await claudeRow(page);
  await showDialog(page, a.pty);
  await menuAt(page, a.pty, 0);
  // the relay recorded the approval (its stamp a little after the dialog showed)
  const at = await page.evaluate(() => Date.now());
  await page.evaluate(([p, t]) => {
    const w = window as unknown as { __omherMockAgentFacts?: Record<number, unknown> };
    (w.__omherMockAgentFacts ??= {})[p as number] = { hook: { event: "permission", at: t, tool: "Bash" } };
  }, [a.pty, at] as const);
  const rowEl = page.getByTestId(`session-${a.id}`);
  await expect(rowEl).toHaveAttribute("data-wait", "permission", { timeout: 6_000 });
  await page.getByTestId("needs-strip").click();
  await page.getByTestId("needs-term-opt").nth(0).click();
  await expect.poll(async () => (await writes(page, a.pty)).at(-1)).toBe("\r");
  // Claude Code draws the screen after the answer; the hook record still says "permission", the row does not
  await out(page, a.pty, ANSWERED);
  await expect(rowEl).not.toHaveAttribute("data-wait", "permission", { timeout: 6_000 });
  await page.waitForTimeout(2_500);
  await expect(rowEl).not.toHaveAttribute("data-wait", "permission");
});
