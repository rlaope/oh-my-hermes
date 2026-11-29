// Two TERMINALS agents editing the same file (mock host; editOverlap.ts, rule 63): the test tells the mock shell which
// files each row's CLI edited (`tail.edits` in `__omherMockAgentFacts`, sent back only when the page asks for them), and
// within a poll both rows show the amber mark with the file and the other row in its hover, Needs you lists the pair
// once with Focus for each row and Dismiss, the same relative file in another worktree is no overlap, a dismissed pair
// comes back only for a new file, and Settings › Terminal turns it all off (the page then asks for no paths).
import { expect, test, type Page } from "@playwright/test";
import { mock, openApp } from "./term-find-helpers";

type Edit = { path: string; at: number };
type Facts = { status?: string | null; tail?: { turn?: string | null; changedAt: number; edits?: Edit[] } | null };
type W = {
  __omherSessions: { startTerminal(agent: string, cwd?: string): string | null; ptyOf(id: string): number | null };
  __omherMockAgentFacts?: Record<number, Facts>;
  __omherAgentStateAsks?: { pty: number; agent: string; edits?: boolean }[][];
  __omherBadge?: number;
};

const POLL = { timeout: 6_000 };
const row = (page: Page, id: string) => page.getByTestId(`session-${id}`);
const term = (page: Page, id: string) => page.locator(`[data-testid="terminal"][data-session="${id}"]`);
/** What the shell would say row `pty`'s CLI edited, `ago` ms before now. */
const edited = (page: Page, pty: number, files: [string, number][]) =>
  page.evaluate(([p, fs]) => {
    const w = window as unknown as W;
    const now = Date.now();
    (w.__omherMockAgentFacts ??= {})[p as number] = { tail: { turn: "open", changedAt: now - 60_000, edits: (fs as [string, number][]).map(([path, ago]) => ({ path, at: now - ago })) } };
  }, [pty, files] as const);
const setTerm = (page: Page, patch: object) =>
  page.evaluate(async (p) => {
    const m = (await import("/src/sessions/term/settings.ts" as string)) as { writeTermSettings(p: object): void };
    m.writeTermSettings(p);
  }, patch);

async function agentRow(page: Page, agent: string, cwd: string): Promise<{ id: string; pty: number }> {
  const id = (await page.evaluate(([a, c]) => (window as unknown as W).__omherSessions.startTerminal(a, c), [agent, cwd] as const))!;
  await expect(term(page, id).locator(".xterm-rows")).toContainText("(mock)");
  await expect.poll(() => page.evaluate((i) => (window as unknown as W).__omherSessions.ptyOf(i), id)).not.toBeNull();
  return { id, pty: (await page.evaluate((i) => (window as unknown as W).__omherSessions.ptyOf(i), id))! };
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("two rows that edit one file are marked and listed once; Focus, Dismiss, a new file, worktrees", async ({ page }) => {
  await openApp(page);
  const a = await agentRow(page, "claude", "/home/you/code/api");
  const b = await agentRow(page, "codex", "/home/you/code/api");
  // a worktree of the same repository: its src/app.ts is another file
  const c = await agentRow(page, "codex", "/home/you/code/api-wt");
  await edited(page, a.pty, [["/home/you/code/api/src/app.ts", 3 * 60_000], ["/home/you/code/api/src/only-a.ts", 60_000]]);
  // Codex writes paths relative to its folder; the same file five times over, so the entry says "+N"
  await edited(page, b.pty, [["src/app.ts", 2 * 60_000], ["src/b1.ts", 1000], ["src/b2.ts", 1000], ["src/b3.ts", 1000], ["src/b4.ts", 1000]]);
  await edited(page, c.pty, [["src/app.ts", 1000]]);
  await edited(page, a.pty, [["/home/you/code/api/src/app.ts", 3 * 60_000], ["/home/you/code/api/src/b1.ts", 2000], ["/home/you/code/api/src/b2.ts", 2000], ["/home/you/code/api/src/b3.ts", 2000], ["/home/you/code/api/src/b4.ts", 2000]]);

  // the page asked for the edited files
  await expect.poll(() => page.evaluate(() => (window as unknown as W).__omherAgentStateAsks?.at(-1)?.every((x) => x.edits === true) ?? false), POLL).toBe(true);
  // both rows marked, the worktree row not; the hover names the file, the other row's CLI and folder, and when
  const markA = row(page, a.id).getByTestId("term-overlap");
  await expect(markA).toBeVisible(POLL);
  await expect(row(page, b.id).getByTestId("term-overlap")).toBeVisible();
  await expect(row(page, c.id).getByTestId("term-overlap")).toHaveCount(0);
  await expect(markA).toHaveAttribute("title", /\/home\/you\/code\/api\/src\/app\.ts: also edited by Codex in api, 2 min ago/);
  await expect(row(page, b.id).getByTestId("term-overlap")).toHaveAttribute("title", /src\/app\.ts: also edited by Claude Code in api, 3 min ago/);

  // one entry for the pair, three files named and "+2"; nothing for the Dock count
  const badge = await page.evaluate(() => (window as unknown as W).__omherBadge ?? 0);
  await expect(page.getByTestId("needs-strip")).toBeVisible();
  await page.getByTestId("needs-strip").click();
  const entry = page.getByTestId("needs-overlap");
  await expect(entry).toHaveCount(1);
  await expect(entry.getByTestId("needs-tag")).toHaveText("Same file");
  await expect(entry.getByTestId("needs-overlap-files")).toHaveText(/^Both edited (b\d\.ts|app\.ts), (b\d\.ts|app\.ts), (b\d\.ts|app\.ts) \+2$/);
  await expect(entry).toContainText("api · Claude Code");
  await expect(entry).toContainText("api · Codex");
  expect(await page.evaluate(() => (window as unknown as W).__omherBadge ?? 0)).toBe(badge);

  // Focus opens that row with the keyboard in its terminal, and types nothing
  await entry.locator(`[data-testid="needs-overlap-focus"][data-term="${b.id}"]`).click();
  await expect.poll(() => page.evaluate((id) => !!document.activeElement?.closest(`[data-testid="terminal"][data-session="${id}"]`), b.id)).toBe(true);
  const writes = await page.evaluate(() => ((window as unknown as { __omherSessionCalls?: { op: string }[] }).__omherSessionCalls ?? []).filter((x) => x.op === "write").length);
  expect(writes).toBe(0);

  // Dismiss: the entry and the marks leave, and stay away while only those files overlap
  await page.getByTestId("needs-strip").click();
  await page.getByTestId("needs-overlap-dismiss").click();
  await expect(page.getByTestId("needs-strip")).toHaveCount(0);
  await expect(markA).toHaveCount(0);
  await page.waitForTimeout(2_500);
  await expect(page.getByTestId("needs-strip")).toHaveCount(0);

  // a new file between the same pair: listed again, with that file only
  await edited(page, b.pty, [["src/app.ts", 2 * 60_000], ["src/new.ts", 500]]);
  await edited(page, a.pty, [["/home/you/code/api/src/app.ts", 3 * 60_000], ["/home/you/code/api/src/new.ts", 500]]);
  await expect(page.getByTestId("needs-strip")).toBeVisible(POLL);
  await page.getByTestId("needs-strip").click();
  await expect(page.getByTestId("needs-overlap-files")).toHaveText("Both edited new.ts");
  await expect(markA).toHaveAttribute("title", /new\.ts/);
  await expect(markA).not.toHaveAttribute("title", /app\.ts/);
});

test("Settings › Terminal turns it off: no paths asked, marks and entries gone at once", async ({ page }) => {
  await openApp(page);
  const a = await agentRow(page, "claude", "/home/you/code/web-app");
  const b = await agentRow(page, "claude", "/home/you/code/web-app");
  await edited(page, a.pty, [["/home/you/code/web-app/README.md", 1000]]);
  await edited(page, b.pty, [["/home/you/code/web-app/./docs/../README.md", 2000]]);
  await expect(row(page, a.id).getByTestId("term-overlap")).toBeVisible(POLL);
  await expect(page.getByTestId("needs-strip")).toBeVisible();

  await setTerm(page, { overlapWarn: false });
  await expect(row(page, a.id).getByTestId("term-overlap")).toHaveCount(0);
  await expect(page.getByTestId("needs-strip")).toHaveCount(0);
  const n = await page.evaluate(() => (window as unknown as W).__omherAgentStateAsks?.length ?? 0);
  await expect.poll(() => page.evaluate(() => (window as unknown as W).__omherAgentStateAsks?.length ?? 0), POLL).toBeGreaterThan(n + 1);
  const later = await page.evaluate((k) => (window as unknown as W).__omherAgentStateAsks!.slice(k + 1).flat(), n);
  expect(later.length).toBeGreaterThan(0);
  expect(later.every((x) => x.edits === undefined)).toBe(true);
  await expect(page.getByTestId("needs-strip")).toHaveCount(0);

  // the switch in Settings › Terminal is on by default
  await setTerm(page, { overlapWarn: true });
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-terminal").click();
  await expect(page.getByTestId("term-overlap-row")).toContainText("Warn when agents edit the same file");
  await expect(page.getByTestId("term-overlap").getByRole("radio", { name: "On" })).toHaveAttribute("aria-checked", "true");
  await page.getByTestId("term-overlap").getByRole("radio", { name: "Off" }).click();
  await expect(page.getByTestId("term-overlap").getByRole("radio", { name: "Off" })).toHaveAttribute("aria-checked", "true");
});

test("past three entries, \"+N more\" puts the keyboard on the next pair's first button (review O4)", async ({ page }) => {
  await openApp(page);
  // four rows on one file: six pairs, three shown before "+3 more"
  const rows = [];
  for (let i = 0; i < 4; i++) rows.push(await agentRow(page, "claude", "/home/you/code/api"));
  for (const [i, r] of rows.entries()) await edited(page, r.pty, [["/home/you/code/api/src/app.ts", 1000 + i * 1000]]);
  await expect(page.getByTestId("needs-strip")).toBeVisible(POLL);
  await page.getByTestId("needs-strip").click();
  await expect(page.getByTestId("needs-overlap")).toHaveCount(3);
  await page.getByTestId("needs-more").click();
  await expect(page.getByTestId("needs-overlap")).toHaveCount(6);
  // the fourth entry's header is no button: its Focus button has the keyboard
  await expect.poll(() => page.evaluate(() => {
    const a = document.activeElement;
    const entries = [...document.querySelectorAll('[data-testid="needs-overlap"]')];
    return a?.matches('[data-testid="needs-overlap-focus"]') ? entries.indexOf(a.closest('[data-testid="needs-overlap"]')!) : -1;
  })).toBe(3);
});

test("the hover's \"N min ago\" keeps time while the row itself does not re-render (review O3)", async ({ page }) => {
  await page.clock.install();
  await openApp(page);
  const a = await agentRow(page, "claude", "/home/you/code/api");
  const b = await agentRow(page, "codex", "/home/you/code/api");
  // edited 20 s ago: "just now"; the rows printed their last output moments ago, so their own age label reads "now"
  // for most of a minute and they have no reason of their own to draw again
  await edited(page, a.pty, [["/home/you/code/api/src/app.ts", 20_000]]);
  await edited(page, b.pty, [["src/app.ts", 20_000]]);
  const mark = row(page, a.id).getByTestId("term-overlap");
  await expect(mark).toHaveAttribute("title", /also edited by Codex in api, just now$/, POLL);
  // 45 s on: the edit is over a minute old, the rows' last output still under one
  await page.clock.fastForward(45_000);
  await expect(mark).toHaveAttribute("title", /also edited by Codex in api, 1 min ago$/, { timeout: 7_000 });
});

test("a restore question left for later is listed before a same-file pair", async ({ page }) => {
  await openApp(page);
  const a = await agentRow(page, "claude", "/home/you/code/api");
  const b = await agentRow(page, "codex", "/home/you/code/api");
  await edited(page, a.pty, [["/home/you/code/api/src/app.ts", 1000]]);
  await edited(page, b.pty, [["src/app.ts", 1000]]);
  await expect(page.getByTestId("needs-strip")).toBeVisible(POLL);
  // the crash lane's question about a saved Shell row, left for later (app/restoreAsk.ts)
  await page.evaluate(async () => {
    const m = (await import("/src/app/restoreAsk.ts" as string)) as { startAsk(a: object, s: object[]): boolean; later(): void };
    m.startAsk({ v: 1, launch: Date.now(), pending: true, loop: false, from: null }, [{ id: "s9001", agent: "shell", cwd: "/home/you/code/omher", startedAt: Date.now(), view: "terminal", running: true }]);
    m.later();
  });
  await page.getByTestId("needs-strip").click();
  const order = await page.getByTestId("needs-list").locator('[data-testid="needs-restore"], [data-testid="needs-overlap"]').evaluateAll((els) => els.map((e) => e.getAttribute("data-testid")));
  expect(order).toEqual(["needs-restore", "needs-overlap"]);
});
