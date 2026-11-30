// A terminal's size reaches its program once per resize drag (src/terminal/resizeHold.ts). Each size a program hears
// makes it redraw (SIGWINCH: a full-screen agent CLI clears and repaints its screen), so a slow drag that told it its
// size every few frames made it repaint many times a second. While the sidebar's edge, the side panel's edge or a
// divider between split panes is dragged, the terminals follow on screen and their programs hear nothing; when the
// drag ends (let go, the window losing focus), each terminal whose size changed is told once, and one whose size did
// not change is told nothing. Typing still goes through during a drag.
import { expect, test, type Page } from "@playwright/test";
import { mock, openApp } from "./term-find-helpers";
import { dragRowOnto, openFromSidebar } from "./split-drag-helpers";

type Sessions = { startTerminal(a: string, cwd: string): string; ptyOf(id: string): number | null };
type Call = { op: string; id?: number; cols?: number; rows?: number; data?: string };
const start = (page: Page, cwd: string, agent = "shell") => page.evaluate(([c, a]) => (window as unknown as { __omherSessions: Sessions }).__omherSessions.startTerminal(a, c), [cwd, agent] as const);
const term = (page: Page, id: string) => page.locator(`[data-testid="terminal"][data-session="${id}"]`);
const ptyOf = async (page: Page, id: string) => {
  await expect.poll(() => page.evaluate((i) => (window as unknown as { __omherSessions: Sessions }).__omherSessions.ptyOf(i), id)).not.toBeNull();
  return (await page.evaluate((i) => (window as unknown as { __omherSessions: Sessions }).__omherSessions.ptyOf(i), id))!;
};
const calls = (page: Page) =>
  page.evaluate(() => {
    const w = window as unknown as { __omherSessionCalls?: Call[]; __omherShellCalls?: Call[] };
    return [...(w.__omherSessionCalls ?? []), ...(w.__omherShellCalls ?? [])];
  });

/** How many resize requests each session's program has got so far (agent rows and Shell rows log to two hosts). */
async function resizeCounts(page: Page, ids: string[]) {
  const all = (await calls(page)).filter((c) => c.op === "resize");
  const out: Record<string, number> = {};
  for (const id of ids) {
    const pty = await ptyOf(page, id);
    out[id] = all.filter((c) => c.id === pty).length;
  }
  return out;
}

/** The resize requests each session's program got since `base` (a `resizeCounts`). */
const resizesBy = async (page: Page, ids: string[], base: Record<string, number>) => {
  const now = await resizeCounts(page, ids);
  return Object.fromEntries(ids.map((id) => [id, now[id]! - (base[id] ?? 0)]));
};

/** Press at `from`, then move `dx` px in `n` steps `gap` ms apart (a slow hand: about 2 s), holding the button. */
async function slowDrag(page: Page, from: { x: number; y: number }, dx: number, n = 44, gap = 45) {
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  for (let i = 1; i <= n; i++) {
    await page.mouse.move(from.x + (dx * i) / n, from.y);
    await page.waitForTimeout(gap);
  }
}

const each = (ids: string[], n: number) => Object.fromEntries(ids.map((id) => [id, n]));

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("a divider between three panes dragged for two seconds: no pane's program hears a size until it is let go, then each hears one; typing goes through meanwhile", async ({ page }) => {
  await openApp(page);
  const ids: string[] = [];
  for (const f of ["/w/a", "/w/b", "/w/c"]) {
    const id = await start(page, f);
    await expect(term(page, id).locator(".xterm-rows")).toContainText("(mock)");
    ids.push(id);
  }
  const [a, b, c] = ids as [string, string, string];
  await openFromSidebar(page, a);
  await dragRowOnto(page, b, a, "right");
  await dragRowOnto(page, c, b, "right");
  await page.waitForTimeout(600);
  const from = await resizeCounts(page, ids);
  const writes = async () => (await calls(page)).filter((x) => x.op === "write" && x.id === pc && x.data === "z").length;
  const pc = await ptyOf(page, c);
  const typed = await writes();
  const d = (await page.locator('[data-testid="split-divider"]').first().boundingBox())!;
  const widthA = (await term(page, a).boundingBox())!.width;
  await slowDrag(page, { x: d.x + d.width / 2, y: d.y + d.height / 2 }, 160);
  // the panes followed the divider on screen
  expect((await term(page, a).boundingBox())!.width).toBeGreaterThan(widthA + 100);
  // the keyboard still reaches c's program in the middle of the drag
  await page.keyboard.type("z");
  await expect.poll(writes).toBe(typed + 1);
  expect(await resizesBy(page, ids, from)).toEqual(each(ids, 0));
  await page.mouse.up();
  await expect.poll(() => resizesBy(page, ids, from)).toEqual(each(ids, 1));
  await page.waitForTimeout(500);
  expect(await resizesBy(page, ids, from)).toEqual(each(ids, 1));
  // a drag that leaves every pane's size as it was (the divider held and moved along itself): nothing is sent
  const still = await resizeCounts(page, ids);
  const d2 = (await page.locator('[data-testid="split-divider"]').first().boundingBox())!;
  await page.mouse.move(d2.x + d2.width / 2, d2.y + 100);
  await page.mouse.down();
  for (let i = 1; i <= 20; i++) {
    await page.mouse.move(d2.x + d2.width / 2, d2.y + 100 + i * 10);
    await page.waitForTimeout(30);
  }
  await page.mouse.up();
  await page.waitForTimeout(500);
  expect(await resizesBy(page, ids, still)).toEqual(each(ids, 0));
});

test("the sidebar's edge dragged for two seconds with a terminal open: its program hears one size, at the end; the window losing focus ends the drag at once", async ({ page }) => {
  await openApp(page);
  const id = await start(page, "/w/a", "claude");
  await expect(term(page, id)).toBeVisible();
  await page.waitForTimeout(800);
  const r = (await page.getByTestId("sidebar-resizer").boundingBox())!;
  let from = await resizeCounts(page, [id]);
  await slowDrag(page, { x: r.x + r.width / 2, y: r.y + 200 }, 160);
  expect(await resizesBy(page, [id], from)).toEqual({ [id]: 0 });
  await page.mouse.up();
  await expect.poll(() => resizesBy(page, [id], from)).toEqual({ [id]: 1 });
  await page.waitForTimeout(500);
  expect(await resizesBy(page, [id], from)).toEqual({ [id]: 1 });
  // again, and another app comes forward mid-drag: the size goes out then, once
  from = await resizeCounts(page, [id]);
  const r2 = (await page.getByTestId("sidebar-resizer").boundingBox())!;
  await slowDrag(page, { x: r2.x + r2.width / 2, y: r2.y + 200 }, -120, 20);
  expect(await resizesBy(page, [id], from)).toEqual({ [id]: 0 });
  await page.evaluate(() => window.dispatchEvent(new Event("blur")));
  await expect.poll(() => resizesBy(page, [id], from)).toEqual({ [id]: 1 });
  await page.mouse.up();
  await page.waitForTimeout(500);
  expect(await resizesBy(page, [id], from)).toEqual({ [id]: 1 });
});

test("the side panel's edge dragged for two seconds beside a terminal: its program hears one size, at the end", async ({ page }) => {
  await openApp(page);
  const id = await start(page, "/w/a", "claude");
  await expect(term(page, id)).toBeVisible();
  await page.evaluate(async () => (await import("/src/state/store.ts" as string)).getStore().actions.togglePanel(true));
  await expect(page.getByTestId("panel-resizer")).toBeVisible();
  await page.waitForTimeout(800);
  const from = await resizeCounts(page, [id]);
  const w0 = (await term(page, id).boundingBox())!.width;
  const r = (await page.getByTestId("panel-resizer").boundingBox())!;
  await slowDrag(page, { x: r.x + r.width / 2, y: r.y + 200 }, -120);
  expect((await term(page, id).boundingBox())!.width).toBeLessThan(w0 - 60);
  expect(await resizesBy(page, [id], from)).toEqual({ [id]: 0 });
  await page.mouse.up();
  await expect.poll(() => resizesBy(page, [id], from)).toEqual({ [id]: 1 });
  await page.waitForTimeout(500);
  expect(await resizesBy(page, [id], from)).toEqual({ [id]: 1 });
});
