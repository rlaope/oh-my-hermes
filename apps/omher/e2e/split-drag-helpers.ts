// Drags onto the open terminal (src/sessions/splitDrag.ts), with the mouse as a person does: a TERMINALS row from the
// sidebar, or a split pane's grip. The drop zone (`split-drop`) shows on the side of the target pane the pointer is
// nearest; letting go there splits it.
import { expect, type Page } from "@playwright/test";

export type Side = "left" | "right" | "up" | "down";

/** The box a session shows in: its split pane, else its terminal. */
const paneBox = async (page: Page, id: string) => (await page.locator(`[data-testid="split-pane"][data-session="${id}"], [data-testid="terminal"][data-session="${id}"]`).first().boundingBox())!;

/** Press at `from`, move onto `onto`'s `side` part, check the drop zone (shown there, or none with `drop` false), let go
 *  (or press Escape first with `esc`). */
async function dragFrom(page: Page, from: { x: number; y: number }, onto: string, side: Side, o: { drop?: boolean; esc?: boolean } = {}) {
  const b = await paneBox(page, onto);
  const [cx, cy] = [b.x + b.width / 2, b.y + b.height / 2];
  const to = { left: [b.x + b.width * 0.08, cy], right: [b.x + b.width * 0.92, cy], up: [cx, b.y + b.height * 0.08], down: [cx, b.y + b.height * 0.92] }[side];
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move(to[0], to[1], { steps: 12 });
  const shade = page.getByTestId("split-drop");
  if (o.drop === false) {
    await page.waitForTimeout(100);
    await expect(shade).toHaveCount(0);
  } else {
    await expect(shade).toHaveAttribute("data-side", side);
    await expect(shade).toHaveAttribute("data-session", onto);
  }
  if (o.esc) {
    await page.keyboard.press("Escape");
    await expect(shade).toHaveCount(0);
  }
  await page.mouse.up();
  await expect(shade).toHaveCount(0);
  // The drop commits before SplitView's FLIP ends. Measure and aim the next drag
  // only at settled panes, without changing the animation or pixel assertions.
  await expect.poll(() => page.getByTestId("split-pane").evaluateAll((els) =>
    els.every((el) => getComputedStyle(el).transform === "none"),
  )).toBe(true);
}

/** Drag TERMINALS row `id` (its cell in a split's card, when it is in a split) onto the `side` part of `onto`'s pane. */
export async function dragRowOnto(page: Page, id: string, onto: string, side: Side, o: { drop?: boolean; esc?: boolean } = {}) {
  // the TERMINALS list scrolls inside its share of the sidebar: a lower row is scrolled to before it is pressed
  const open = page.locator(`[data-testid="session-${id}"] .ss-open, [data-testid="split-cell"][data-session="${id}"] .sc-open`).first();
  await open.scrollIntoViewIfNeeded();
  const r = (await open.boundingBox())!;
  await dragFrom(page, { x: r.x + Math.min(40, r.width / 2), y: r.y + r.height / 2 }, onto, side, o);
}

/** Drag split pane `id` by its grip onto the `side` part of `onto`'s pane. */
export async function dragGripOnto(page: Page, id: string, onto: string, side: Side, o: { drop?: boolean; esc?: boolean } = {}) {
  await page.locator(`[data-testid="split-pane"][data-session="${id}"]`).hover();
  const g = (await page.locator(`[data-testid="split-grip"][data-session="${id}"]`).boundingBox())!;
  await dragFrom(page, { x: g.x + g.width / 2, y: g.y + g.height / 2 }, onto, side, o);
}

/** Session `id`'s place in TERMINALS: its row, or its cell in a split's card (a split's sessions are not rows while
 *  no search is typed). */
export const sidebarEntry = (page: Page, id: string) => page.locator(`[data-testid="session-${id}"], [data-testid="split-cell"][data-session="${id}"]`).first();

/** Open session `id` from TERMINALS: a click on its row, or on its cell in a split's card. */
export async function openFromSidebar(page: Page, id: string) {
  const open = page.locator(`[data-testid="session-${id}"] .ss-open, [data-testid="split-cell"][data-session="${id}"] .sc-open`).first();
  await open.scrollIntoViewIfNeeded();
  await open.click();
}

/** Close session `id` from TERMINALS as a person does: its row's x, or, for a split's cell, Close in its row menu. */
export async function closeFromSidebar(page: Page, id: string) {
  const row = page.getByTestId(`session-${id}`);
  if (await row.count()) {
    await row.hover();
    await row.getByTestId("session-close").click();
    return;
  }
  await page.locator(`[data-testid="split-cell"][data-session="${id}"]`).click({ button: "right" });
  await page.getByTestId("session-row-menu").getByTestId("session-menu-close").click();
}

type Sessions = { startTerminal(a: string, cwd: string): string };
const start = (page: Page, cwd: string) => page.evaluate((c) => (window as unknown as { __omherSessions: Sessions }).__omherSessions.startTerminal("shell", c), cwd);
export const term = (page: Page, id: string) => page.locator(`[data-testid="terminal"][data-session="${id}"]`);

export async function sessions(page: Page, folders: string[]): Promise<string[]> {
  const ids: string[] = [];
  for (const f of folders) {
    const id = await start(page, f);
    await expect(term(page, id).locator(".xterm-rows")).toContainText("(mock)");
    ids.push(id);
  }
  return ids;
}
