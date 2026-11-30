// The TERMINALS split card: every split is one card at the top of its first pane's folder (no search typed), its cells at the
// panes' real places with each pane's CLI mark, title and last line; the members are not rows in their folders again.
// A cell click focuses that pane, a right-click opens the row menu (Hand to <bot> included), output makes the cell's edge orbit (still under
// reduced motion), a bell on a cell not in view is quiet news while a bot's request to type makes it wait, the grip sets the card's height (kept after a restart,
// double-click goes back), a search draws rows instead, and every cell of a card takes one text layout on the rows' icon column.
// A cell drags inside its card: onto another cell's side, or toward the card's edge for that whole side of the split;
// a pane's grip and the header drag to the card the same way, and a pane dragged onto its folder's rows leaves the split.
import { expect, test, type Page } from "@playwright/test";
import { mock, openApp } from "./term-find-helpers";
import { closeFromSidebar, dragRowOnto, type Side } from "./split-drag-helpers";

type Sessions = { startTerminal(a: string, cwd: string): string; ptyOf(id: string): number | null; linkOf(id: string): string | null };
const start = (page: Page, cwd: string, agent = "shell") => page.evaluate(([c, a]) => (window as unknown as { __omherSessions: Sessions }).__omherSessions.startTerminal(a, c), [cwd, agent] as const);
const ptyOf = async (page: Page, id: string) => {
  await expect.poll(() => page.evaluate((i) => (window as unknown as { __omherSessions: Sessions }).__omherSessions.ptyOf(i), id)).not.toBeNull();
  return (await page.evaluate((i) => (window as unknown as { __omherSessions: Sessions }).__omherSessions.ptyOf(i), id))!;
};
const out = (page: Page, id: number, d: string) => page.evaluate(([p, s]) => (window as unknown as { __omherMockOut(p: number, d: string): boolean }).__omherMockOut(p as number, s as string), [id, d] as const);
const term = (page: Page, id: string) => page.locator(`[data-testid="terminal"][data-session="${id}"]`);
const pane = (page: Page, id: string) => page.locator(`[data-testid="split-pane"][data-session="${id}"]`);
const cell = (page: Page, id: string) => page.locator(`[data-testid="split-cell"][data-session="${id}"]`);
const card = (page: Page) => page.getByTestId("split-card");
const grip = (page: Page) => page.getByTestId("split-card-grip");
const mapH = (page: Page) => page.locator(".sc-map").first().evaluate((e) => Math.round(e.getBoundingClientRect().height));

async function sessions(page: Page, folders: string[], agent = "shell"): Promise<string[]> {
  const ids: string[] = [];
  for (const f of folders) {
    const id = await start(page, f, agent);
    await expect(term(page, id).locator(".xterm-rows")).toContainText("(mock)");
    ids.push(id);
  }
  return ids;
}

/** `pick`'s row (or cell) dragged onto `from`'s pane; `from` opens first when it is a row. */
async function splitWith(page: Page, from: string, pick: string, side: Side = "right") {
  if (await page.getByTestId(`session-${from}`).count()) await page.getByTestId(`session-${from}`).locator(".ss-open").click();
  await dragRowOnto(page, pick, from, side);
  await expect(pane(page, pick)).toHaveAttribute("data-focused", "true");
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("two sessions in a split are one card of two cells side by side, gone from their folder rows; a third stays a row; a cell click focuses that pane", async ({ page }) => {
  await openApp(page);
  const [a, b, c] = await sessions(page, ["/w/a", "/w/b", "/w/c"]);
  await splitWith(page, a, b);
  await expect(card(page)).toHaveCount(1);
  await expect(card(page)).toHaveAttribute("data-panes", "2");
  await expect(page.getByTestId("split-cell")).toHaveCount(2);
  // the card sits in its first pane's folder, under that folder's header and above its rows
  const group = page.locator('[data-testid="term-group"][data-cwd="/w/a"]');
  await expect(group.getByTestId("split-card")).toHaveCount(1);
  const order = await group.evaluate((g) => [...g.children].map((c) => c.getAttribute("data-testid")));
  expect(order.slice(0, 2)).toEqual(["term-group-head", "split-card"]);
  await expect(page.getByTestId(`session-${a}`)).toHaveCount(0);
  await expect(page.getByTestId(`session-${b}`)).toHaveCount(0);
  await expect(page.getByTestId(`session-${c}`)).toBeVisible();
  // side by side, the same top; each cell has the real mark (a shell) and its title
  const [ra, rb] = [(await cell(page, a).boundingBox())!, (await cell(page, b).boundingBox())!];
  expect(rb.x).toBeGreaterThan(ra.x + ra.width - 1);
  expect(Math.abs(rb.y - ra.y)).toBeLessThan(1);
  await expect(cell(page, a).getByTestId("term-row-mark")).toHaveAttribute("data-agent", "shell");
  await expect(cell(page, b)).toHaveAttribute("data-focused", "true");
  await expect(cell(page, a)).toHaveAttribute("data-focused", "false");
  await expect(card(page)).not.toHaveAttribute("data-away", "true");
  // a click on a's cell focuses a's pane
  await cell(page, a).locator(".sc-open").click();
  await expect(cell(page, a)).toHaveAttribute("data-focused", "true");
  await expect(cell(page, b)).toHaveAttribute("data-focused", "false");
  await expect(pane(page, a)).toHaveAttribute("data-focused", "true");
  // opening c leaves the split out of view: the card is drawn dimmer
  await page.getByTestId(`session-${c}`).locator(".ss-open").click();
  await expect(card(page)).toHaveAttribute("data-away", "true");
  await expect(page.locator('[data-testid="split-cell"][data-focused="true"]')).toHaveCount(0);
});

test("a right-click on a cell opens the row menu and Rename renames that session", async ({ page }) => {
  await openApp(page);
  const [a, b] = await sessions(page, ["/w/a", "/w/b"]);
  await splitWith(page, a, b);
  await cell(page, a).click({ button: "right" });
  const menu = page.getByTestId("session-row-menu");
  await expect(menu).toBeVisible();
  // the TERMINALS row menu, item for item (Hand to <bot> too: a bot of this computer is online; e2e/hand-to-bot.spec.ts)
  await expect(menu.getByRole("menuitem")).toHaveCount(7);
  for (const id of ["session-rename", "session-reveal", "session-system-terminal", "session-copy-link", "session-hand", "session-new-here", "session-menu-close"]) await expect(menu.getByTestId(id)).toHaveCount(1);
  await page.getByTestId("session-rename").click();
  const input = cell(page, a).getByTestId("session-rename-input");
  await expect(input).toBeFocused();
  await input.fill("left side");
  await page.keyboard.press("Enter");
  await expect(cell(page, a).getByTestId("split-cell-name")).toHaveText("left side");
});

test("output makes a cell work with an orbiting edge, still under reduced motion; a bell on a cell not in view is quiet news", async ({ page }) => {
  await openApp(page);
  // a runs Claude Code (the mock's agent terminal takes `after <ms> bell`), b and c are shells
  const [a] = await sessions(page, ["/w/a"], "claude");
  const [b, c] = await sessions(page, ["/w/b", "/w/c"]);
  await splitWith(page, a, b);
  const pa = await ptyOf(page, a);
  // keep a printing so it stays busy while we read it
  const feed = setInterval(() => void out(page, pa, "working...\r\n").catch(() => {}), 300);
  try {
    await expect(cell(page, a)).toHaveAttribute("data-state", "work");
    await expect(cell(page, a).getByTestId("term-row-mark")).toHaveAttribute("data-agent", "claude");
    const orbit = cell(page, a).locator(".sc-orbit").first();
    await expect.poll(() => orbit.evaluate((e) => getComputedStyle(e).animationName)).not.toBe("none");
    await page.emulateMedia({ reducedMotion: "reduce" });
    await expect.poll(() => orbit.evaluate((e) => getComputedStyle(e).animationName)).toBe("none");
    await page.emulateMedia({ reducedMotion: "no-preference" });
  } finally {
    clearInterval(feed);
  }
  // a rings later while another session is open (the split is not in view; a pane on screen sees its own bell)
  await cell(page, a).locator(".sc-open").click();
  await expect(pane(page, a)).toHaveAttribute("data-focused", "true");
  await page.waitForTimeout(2200);
  await term(page, a).locator(".xterm-helper-textarea").focus();
  await page.keyboard.type("after 1200 bell");
  await page.keyboard.press("Enter");
  await page.getByTestId(`session-${c}`).locator(".ss-open").click();
  await expect(card(page)).toHaveAttribute("data-away", "true");
  // a ring is news (it may have finished): a soft accent edge breathing slowly, never the amber wait (demo 2026-11-23)
  await expect(cell(page, a)).toHaveAttribute("data-state", "news", { timeout: 8000 });
  await expect(cell(page, b)).not.toHaveAttribute("data-state", "news");
  await expect(cell(page, a).locator(".sc-wait")).toHaveCount(0);
  const news = cell(page, a).locator(".sc-news");
  await expect(news).toHaveCount(1);
  await expect.poll(() => news.evaluate((e) => getComputedStyle(e).animationName)).toBe("sc-breath");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect.poll(() => news.evaluate((e) => getComputedStyle(e).animationName)).toBe("none");
  await page.emulateMedia({ reducedMotion: "no-preference" });
});

test("a bot's request to type into a cell's session is the amber wait, not news", async ({ page }) => {
  await openApp(page);
  const [a, b] = await sessions(page, ["/w/a", "/w/b"]);
  await splitWith(page, a, b);
  await expect.poll(() => page.evaluate((i) => (window as unknown as { __omherSessions: Sessions }).__omherSessions.linkOf(i), a)).not.toBeNull();
  const link = (await page.evaluate((i) => (window as unknown as { __omherSessions: Sessions }).__omherSessions.linkOf(i), a))!.slice(-10);
  // what the OMH tool writes into the session's inbox
  await page.evaluate((l) => ((window as unknown as { __omherMockInbox?: unknown[] }).__omherMockInbox ??= []).push({ id: `${Date.now()}`, link: l, prompt: "make test", from: "Kami", session: "s-1" }), link);
  await expect(cell(page, a)).toHaveAttribute("data-state", "wait", { timeout: 8000 });
  await expect(cell(page, a).locator(".sc-wait")).toHaveCount(1);
  await expect(cell(page, a).locator(".sc-news")).toHaveCount(0);
  await expect(cell(page, b)).not.toHaveAttribute("data-state", "wait");
});

test("the grip sets the card's height, kept after a restart; a double-click goes back to the default", async ({ page }) => {
  await openApp(page);
  const [a, b] = await sessions(page, ["/w/a", "/w/b"]);
  await splitWith(page, a, b);
  // keys go through the locator (it focuses the grip before each press): on a slow runner the pane a split just made
  // takes focus a moment later, and a bare keyboard press after grip.focus() would land in that pane
  const grip = page.getByTestId("split-card-grip");
  const h0 = await mapH(page);
  expect(h0).toBe(62);
  await expect(grip).toHaveAttribute("aria-valuenow", "62");
  const g = (await grip.boundingBox())!;
  await page.mouse.move(g.x + g.width / 2, g.y + g.height / 2);
  await page.mouse.down();
  await page.mouse.move(g.x + g.width / 2, g.y + g.height / 2 + 40, { steps: 8 });
  await page.mouse.up();
  await expect.poll(() => mapH(page)).toBe(102);
  await expect(grip).toHaveAttribute("aria-valuenow", "102");
  await expect.poll(() => page.evaluate(() => localStorage.getItem("omher.splits"))).toContain('"mapH":102');
  // ArrowUp moves it 16 px
  await grip.focus();
  await grip.press("ArrowUp");
  await expect(grip).toHaveAttribute("aria-valuenow", "86");
  // a restart keeps it
  await page.evaluate(() => sessionStorage.setItem("__kept", "1"));
  await page.reload();
  await expect(card(page)).toBeVisible();
  await expect.poll(() => mapH(page)).toBe(86);
  await page.getByTestId("split-card-grip").dblclick();
  await expect.poll(() => mapH(page)).toBe(62);
  await expect.poll(() => page.evaluate(() => localStorage.getItem("omher.splits"))).not.toContain("mapH");
});

test("with a search typed no card is drawn and the split's sessions are rows again", async ({ page }) => {
  await openApp(page);
  const [a, b] = await sessions(page, ["/w/alpha", "/w/beta"]);
  await splitWith(page, a, b);
  await expect(card(page)).toHaveCount(1);
  const search = page.getByTestId("bot-search");
  await search.fill("alpha");
  await expect(card(page)).toHaveCount(0);
  await expect(page.getByTestId(`session-${a}`)).toBeVisible();
  await expect(page.getByTestId(`session-${a}`).getByTestId("term-split-glyph")).toBeVisible();
  await search.fill("");
  await expect(card(page)).toHaveCount(1);
  await expect(page.getByTestId(`session-${a}`)).toHaveCount(0);
});

/** A 1+3 split: a tall on the left, b, c, d in even thirds on the right. */
async function oneThree(page: Page, ids: string[]) {
  const [a, b, c, d] = ids as [string, string, string, string];
  await splitWith(page, a, b, "right");
  await splitWith(page, b, c, "down");
  await splitWith(page, c, d, "down");
  await expect(card(page)).toHaveAttribute("data-panes", "4");
  // even them out: three thirds on the right
  await term(page, d).locator(".xterm-helper-textarea").focus();
  await page.keyboard.press((await page.evaluate(() => /Mac|iPhone|iPad/.test(navigator.platform))) ? "Meta+Control+Equal" : "Control+Alt+Equal");
  // its own height (a tall list may draw it shorter to fit, as a folder header now sits above it)
  await expect(card(page)).toHaveAttribute("data-map-h", "126");
}

/** The grip's value as the accessibility tree reports it (what a screen reader hears), with its range. */
async function gripAx(page: Page) {
  const cdp = await page.context().newCDPSession(page);
  const { nodes } = (await cdp.send("Accessibility.getFullAXTree")) as { nodes: { role?: { value: string }; name?: { value: string }; value?: { value: unknown }; properties?: { name: string; value: { value: unknown } }[] }[] };
  const n = nodes.find((x) => x.role?.value === "separator" && String(x.name?.value ?? "").startsWith("Card height"));
  const prop = (k: string) => n?.properties?.find((p) => p.name === k)?.value.value;
  await cdp.detach();
  return { now: Number(n?.value?.value), min: Number(prop("valuemin")), max: Number(prop("valuemax")) };
}

test("the grip tells assistive technology its real range, and its value follows the keys past 100 up to 240", async ({ page }) => {
  await openApp(page);
  const [a, b] = await sessions(page, ["/w/a", "/w/b"]);
  await splitWith(page, a, b);
  const grip = page.getByTestId("split-card-grip");
  await expect(grip).toHaveAttribute("aria-valuemin", "46");
  await expect(grip).toHaveAttribute("aria-valuemax", "240");
  await grip.focus();
  // 62 + 3 × 16 = 110, above the 0–100 a range-less separator falls back to
  for (let i = 0; i < 3; i++) await grip.press("ArrowDown");
  await expect(grip).toHaveAttribute("aria-valuenow", "110");
  expect(await gripAx(page)).toEqual({ now: 110, min: 46, max: 240 });
  for (let i = 0; i < 9; i++) await grip.press("ArrowDown");
  await expect(grip).toHaveAttribute("aria-valuenow", "240");
  expect((await gripAx(page)).now).toBe(240);
});

test("a split that ends while its grip is held saves nothing, and a later window blur leaves the next split's height alone", async ({ page }) => {
  await openApp(page);
  const [a, b, c] = await sessions(page, ["/w/a", "/w/b", "/w/c"]);
  await splitWith(page, a, b);
  const grip = page.getByTestId("split-card-grip");
  await expect(grip).toHaveAttribute("aria-valuenow", "62");
  // hold the grip 31 px down, then the split ends under the held pointer (the pane's Leave)
  const g = (await grip.boundingBox())!;
  await page.mouse.move(g.x + g.width / 2, g.y + g.height / 2);
  await page.mouse.down();
  await page.mouse.move(g.x + g.width / 2, g.y + g.height / 2 + 31, { steps: 5 });
  await expect(grip).toHaveAttribute("aria-valuenow", "93");
  await page.evaluate(async (id) => (await import("/src/sessions/SplitView.tsx" as string)).leaveSplit(id), b);
  await expect(grip).toHaveCount(0);
  await page.mouse.up();
  // a and c make a new split at its default height; the window losing focus must not hand it the old drag's height
  await splitWith(page, a, c);
  await expect(grip).toHaveAttribute("aria-valuenow", "62");
  await page.evaluate(() => window.dispatchEvent(new Event("blur")));
  await page.waitForTimeout(100);
  await expect(grip).toHaveAttribute("aria-valuenow", "62");
  expect(await page.evaluate(() => localStorage.getItem("omher.splits"))).not.toContain("mapH");
});

test("a card keeps its height when a pane moves within its split and when a closed cell comes back with Undo", async ({ page }) => {
  await openApp(page);
  await page.evaluate(() => ((window as unknown as { __omherCloseGraceMs: number }).__omherCloseGraceMs = 10_000));
  const [a, b, c] = await sessions(page, ["/w/a", "/w/b", "/w/c"]);
  await splitWith(page, a, b);
  const grip = page.getByTestId("split-card-grip");
  await grip.focus();
  await grip.press("ArrowDown");
  await grip.press("ArrowDown");
  await expect(grip).toHaveAttribute("aria-valuenow", "94");
  // b moved below a: still one split of a and b, still 94
  await dragRowOnto(page, b, a, "down");
  await expect(pane(page, b)).toHaveAttribute("data-focused", "true");
  await expect(card(page)).toHaveAttribute("data-panes", "2");
  await expect(grip).toHaveAttribute("aria-valuenow", "94");
  // close b (the split ends while the close can be undone), then Undo: the card is back at its height
  await grip.focus();
  await grip.press("ArrowDown");
  await expect(grip).toHaveAttribute("aria-valuenow", "110");
  await closeFromSidebar(page, b);
  await expect(card(page)).toHaveCount(0);
  await page.getByTestId(`close-toast-${b}`).getByTestId("close-toast-undo").click();
  await expect(page.getByTestId("split-cell")).toHaveCount(2);
  await expect(grip).toHaveAttribute("aria-valuenow", "110");
  // a three-pane split: a cell closes and comes back, the height stays its own throughout
  await splitWith(page, a, c);
  await expect(card(page)).toHaveAttribute("data-panes", "3");
  await expect(grip).toHaveAttribute("aria-valuenow", "110");
  await closeFromSidebar(page, b);
  await expect(page.getByTestId("split-cell")).toHaveCount(2);
  await page.getByTestId(`close-toast-${b}`).getByTestId("close-toast-undo").click();
  await expect(page.getByTestId("split-cell")).toHaveCount(3);
  await expect(grip).toHaveAttribute("aria-valuenow", "110");
});

test("a long name in a tall cell keeps its start and ends in an ellipsis inside the cell", async ({ page }) => {
  await openApp(page);
  const [a, b, c, d] = await sessions(page, ["/w/a", "/w/b", "/w/c", "/w/d"]);
  await oneThree(page, [a, b, c, d]);
  await expect(cell(page, a)).toHaveAttribute("data-text", "stack");
  const name = "VISIBLE-PREFIX — implement a long descriptive title for the review split";
  await cell(page, a).click({ button: "right" });
  await page.getByTestId("session-rename").click();
  await cell(page, a).getByTestId("session-rename-input").fill(name);
  await page.keyboard.press("Enter");
  await expect(cell(page, a).getByTestId("split-cell-name")).toHaveText(name);
  const fit = await cell(page, a).evaluate((e) => {
    const n = e.querySelector(".sc-n") as HTMLElement;
    const c = e.getBoundingClientRect();
    const r = n.getBoundingClientRect();
    return { scroll: n.scrollWidth, client: n.clientWidth, cellW: c.width, left: r.left - c.left, right: c.right - r.right, overflow: getComputedStyle(n).textOverflow };
  });
  // the title is cut (an ellipsis at its end), no wider than the cell, and starts inside it (its prefix shows)
  expect(fit.scroll).toBeGreaterThan(fit.client);
  expect(fit.client).toBeLessThanOrEqual(fit.cellW);
  expect(fit.left).toBeGreaterThanOrEqual(0);
  expect(fit.right).toBeGreaterThanOrEqual(0);
  expect(fit.overflow).toBe("ellipsis");
});

test("in a right-to-left document the card mirrors as the main split does: the tall cell is on its pane's side", async ({ page }) => {
  await openApp(page);
  const [a, b, c, d] = await sessions(page, ["/w/a", "/w/b", "/w/c", "/w/d"]);
  await oneThree(page, [a, b, c, d]);
  // the side of its box each one is on: the tall cell against the short ones, the tall pane against the short ones
  const sides = async () => {
    const [ca, cb, pa, pb] = await Promise.all([cell(page, a).boundingBox(), cell(page, b).boundingBox(), pane(page, a).boundingBox(), pane(page, b).boundingBox()]);
    return { card: ca!.x < cb!.x ? "start-left" : "start-right", main: pa!.x < pb!.x ? "start-left" : "start-right" };
  };
  expect(await sides()).toEqual({ card: "start-left", main: "start-left" });
  await page.evaluate(() => (document.documentElement.dir = "rtl"));
  await expect.poll(sides).toEqual({ card: "start-right", main: "start-right" });
  // the cells stay inside the card
  const [box, cellA] = [(await page.locator(".sc-map").boundingBox())!, (await cell(page, a).boundingBox())!];
  expect(cellA.x).toBeGreaterThanOrEqual(box.x - 0.5);
  expect(cellA.x + cellA.width).toBeLessThanOrEqual(box.x + box.width + 0.5);
});

test("a tall card in a short TERMINALS gives way so it is never hidden whole: 1280×600, and 1280×700 with the divider low", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 700 });
  for (const bot of ["kami", "friren", "default", "omh-tui"]) await mock("mock.threads", { bot, threads: Array.from({ length: 5 }, (_, i) => ({ title: `Review thread ${i + 1}`, ago: 600 + i })) });
  await openApp(page);
  await expect(page.locator(".th-row")).toHaveCount(20);
  const [a, b, c, d] = await sessions(page, ["/w/a", "/w/b", "/w/c", "/w/d", "/w/e", "/w/f", "/w/g", "/w/h", "/w/i", "/w/j"]);
  await oneThree(page, [a!, b!, c!, d!]);
  const grip = page.getByTestId("split-card-grip");
  await grip.focus();
  for (let i = 0; i < 8; i++) await grip.press("ArrowDown");
  await expect(grip).toHaveAttribute("aria-valuenow", "240");
  /** Every cell's centre, hit-tested: the cell it lands on (null when the clip or another element hides it), and how
   *  much of the card the list's clip leaves showing. */
  const seen = () =>
    page.evaluate(() => {
      const list = document.querySelector<HTMLElement>('[data-testid="session-list"]')!;
      // the card sits in its folder (/w/a, the oldest, listed last): scroll that folder to the list's top
      list.scrollTop = 0;
      const group = document.querySelector(".split-card")!.closest<HTMLElement>('[data-testid="term-group"]')!;
      list.scrollTop = group.getBoundingClientRect().top - list.getBoundingClientRect().top;
      const lb = list.getBoundingClientRect();
      const cut = Number(/inset\(0px 0px ([\d.]+)px/.exec(list.style.clipPath)?.[1] ?? 0);
      const hits = [...document.querySelectorAll<HTMLElement>('[data-testid="split-cell"]')].map((e) => {
        const r = e.getBoundingClientRect();
        const [x, y] = [r.left + r.width / 2, r.top + r.height / 2];
        const at = y < lb.bottom - cut ? document.elementFromPoint(x, y) : null;
        return at?.closest<HTMLElement>('[data-testid="split-cell"]')?.dataset.session === e.dataset.session ? e.dataset.session : (at?.className ?? null);
      });
      // the cells (the map): the grip under them may sit in the chevron's band, which is clipped so the chevron is
      // never drawn over the card
      const map = document.querySelector(".split-card .sc-map")!.getBoundingClientRect();
      return { hits, shown: Math.max(0, Math.min(map.bottom, lb.bottom - cut) - map.top), card: map.height };
    });
  const check = async () => {
    await page.waitForTimeout(250);
    const v = await seen();
    expect(v.hits.filter((h) => [a, b, c, d].includes(h as string)).length, JSON.stringify(v)).toBeGreaterThan(0);
    expect(v.shown, JSON.stringify(v)).toBeGreaterThan(0);
    return v;
  };
  await check();
  await page.setViewportSize({ width: 1280, height: 600 });
  const short = await check();
  // the card gave way to the room: every cell is reachable and shown whole, and the saved height is still 240
  expect(short.hits, JSON.stringify(short)).toEqual([a, b, c, d]);
  expect(short.shown, JSON.stringify(short)).toBe(short.card);
  await expect(grip).toHaveAttribute("aria-valuenow", "240");
  expect(await page.evaluate(() => localStorage.getItem("omher.splits"))).toContain('"mapH":240');
  // 1280×700 with BOTS | TERMINALS dragged low
  await page.setViewportSize({ width: 1280, height: 700 });
  const side = page.getByTestId("side-split");
  for (let i = 0; i < 16; i++) await side.press("ArrowDown");
  await check();
});

/** Each cell's text layout (data-text), and whether it shows a last line. */
const looks = (page: Page) => page.locator('[data-testid="split-cell"]').evaluateAll((els) => els.map((e) => ({ id: (e as HTMLElement).dataset.session, text: (e as HTMLElement).dataset.text, line: !!e.querySelector(".sc-l") })));

test("a 1+3 split lays every cell out the same way: one text layout per card, never a stacked cell beside cells with text beside the mark", async ({ page }) => {
  await openApp(page);
  const [a, b, c, d] = await sessions(page, ["/w/a", "/w/b", "/w/c", "/w/d"]);
  await oneThree(page, [a, b, c, d]);
  for (const id of [a, b, c, d]) await expect(cell(page, id)).toHaveAttribute("data-text", "stack");
});

test("one tall cell and two stacked ones (1280x820, and capped short at 900x600) share one layout; the right cells' mark and title start where the left cell's do", async ({ page }) => {
  await openApp(page);
  const [a, b, c] = await sessions(page, ["/w/a", "/w/b", "/w/c"]);
  await splitWith(page, a, b, "right");
  await splitWith(page, b, c, "down");
  await expect(card(page)).toHaveAttribute("data-panes", "3");
  const one = async () => {
    const l = await looks(page);
    expect(new Set(l.map((x) => x.text)).size, JSON.stringify(l)).toBe(1);
    expect(new Set(l.map((x) => x.line)).size, JSON.stringify(l)).toBe(1);
    // every cell's content starts the same distance in from its own left edge
    const inset = await page.locator('[data-testid="split-cell"]').evaluateAll((els) => els.map((e) => Math.round(e.querySelector(".trm")!.getBoundingClientRect().left - e.getBoundingClientRect().left)));
    expect(new Set(inset).size, JSON.stringify(inset)).toBe(1);
    return l[0]!.text;
  };
  await expect.poll(async () => (await looks(page)).length).toBe(3);
  expect(await one()).toBe("stack");
  // a short window caps the card (46 px): every cell is one line, none keeps two
  await page.setViewportSize({ width: 900, height: 600 });
  const grip = page.getByTestId("split-card-grip");
  await grip.focus();
  for (let i = 0; i < 3; i++) await grip.press("ArrowUp");
  await expect(grip).toHaveAttribute("aria-valuenow", "46");
  await expect.poll(async () => [...new Set((await looks(page)).map((x) => x.text))]).toEqual(["line"]);
  expect(await one()).toBe("line");
  // a one-line cell's face is still the whole cell: a right-click anywhere on it is the row menu
  const faces = await page.locator('[data-testid="split-cell"]').evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().height - e.querySelector(".sc-open")!.getBoundingClientRect().height)));
  expect(faces).toEqual([0, 0, 0]);
  const box = (await cell(page, a).boundingBox())!;
  await page.mouse.click(box.x + box.width / 2, box.y + box.height - 4, { button: "right" });
  await expect(page.getByTestId("session-row-menu")).toBeVisible();
  await expect(page.getByTestId("sessions-context-menu")).toHaveCount(0);
});

test("at the default grip no CLI's name is cut, and the cells' marks sit on the TERMINALS rows' icon column at the rows' size", async ({ page }) => {
  await openApp(page);
  const [a] = await sessions(page, ["/w/a"], "claude");
  const [b, c] = await sessions(page, ["/w/a", "/w/a"]);
  await splitWith(page, a, b);
  await expect(grip(page)).toHaveAttribute("aria-valuenow", "62");
  await expect(cell(page, a).getByTestId("split-cell-name")).toHaveText("Claude Code");
  const fit = await page.locator('[data-testid="split-cell"]').evaluateAll((els) =>
    els.map((e) => {
      const n = e.querySelector<HTMLElement>(".sc-n")!;
      const m = e.querySelector(".trm")!.getBoundingClientRect();
      return { name: n.textContent, scroll: n.scrollWidth, client: n.clientWidth, markX: Math.round(m.left), markW: Math.round(m.width) };
    }),
  );
  for (const f of fit) expect(f.scroll, JSON.stringify(fit)).toBeLessThanOrEqual(f.client);
  const row = (await page.getByTestId(`session-${c}`).getByTestId("term-row-mark").boundingBox())!;
  // the first cell's mark on the row's mark, at the row's 16 px
  expect(Math.abs(fit[0]!.markX - Math.round(row.x)), JSON.stringify({ fit, row })).toBeLessThanOrEqual(1);
  expect(fit.map((f) => f.markW)).toEqual([16, 16]);
  expect(Math.round(row.width)).toBe(16);
});

test("a shell cell's last line is never its own prompt", async ({ page }) => {
  await openApp(page);
  const [a, b] = await sessions(page, ["/w/api-server", "/w/api-server"]);
  await splitWith(page, a, b);
  // the mock shell printed its first line, then sits at `you@mock api-server % `
  await expect(cell(page, a).locator(".sc-l")).toHaveText("(mock) login shell in /w/api-server");
  for (const id of [a, b]) await expect(cell(page, id)).not.toContainText("you@mock");
  // what is typed after the prompt is what it shows
  await out(page, await ptyOf(page, a), "\x1b[2J\x1b[Hyou@mock api-server % make test\r\nyou@mock api-server % ");
  await expect(cell(page, a).locator(".sc-l")).toHaveText("make test");
});

test("a still frame of a working cell shows a whole ring with a short head, never a segment that reads as a fill level; under reduced motion only the ring, still", async ({ page }) => {
  await openApp(page);
  const [a, b] = await sessions(page, ["/w/a", "/w/b"]);
  await splitWith(page, a, b);
  const pa = await ptyOf(page, a);
  const feed = setInterval(() => void out(page, pa, "working...\r\n").catch(() => {}), 300);
  try {
    await expect(cell(page, a)).toHaveAttribute("data-state", "work");
    const ring = cell(page, a).locator(".sc-ring");
    const head = cell(page, a).locator(".sc-orbit");
    await expect(ring).toHaveCount(1);
    await expect(head).toHaveCount(1);
    const g = await cell(page, a).evaluate((e) => {
      const ring = getComputedStyle(e.querySelector(".sc-ring")!);
      const head = e.querySelector(".sc-orbit")!;
      return { ringDash: ring.strokeDasharray, ringOpacity: Number(ring.opacity), headDash: head.getAttribute("stroke-dasharray"), heads: e.querySelectorAll(".sc-orbit").length };
    });
    // the ring is the whole edge (no dash), the head at most 6 % of it, one head only
    expect(g.ringDash).toBe("none");
    expect(g.ringOpacity).toBeGreaterThan(0);
    expect(Number(g.headDash!.split(" ")[0])).toBeLessThanOrEqual(6);
    expect(g.heads).toBe(1);
    await page.emulateMedia({ reducedMotion: "reduce" });
    await expect(head).toBeHidden();
    await expect.poll(() => ring.evaluate((e) => getComputedStyle(e).animationName)).toBe("none");
    await expect(ring).toBeVisible();
  } finally {
    clearInterval(feed);
    await page.emulateMedia({ reducedMotion: "no-preference" });
  }
});

/** Three equal columns a | b | c, b open (the owner's screenshot). */
async function threeColumns(page: Page, ids: string[]) {
  const [a, b, c] = ids as [string, string, string];
  await splitWith(page, a, b, "right");
  await splitWith(page, b, c, "right");
  await term(page, b).locator(".xterm-helper-textarea").focus();
  await page.keyboard.press((await page.evaluate(() => /Mac|iPhone|iPad/.test(navigator.platform))) ? "Meta+Control+Equal" : "Control+Alt+Equal");
  await cell(page, b).locator(".sc-open").click();
  await expect(pane(page, b)).toHaveAttribute("data-focused", "true");
  // three cells of one width, side by side
  await expect.poll(async () => new Set(await page.locator('[data-testid="split-cell"]').evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().width)))).size).toBe(1);
}

/** Whether box `b` is `w` within 3 px on every side. */
const near = (b: { x: number; y: number; width: number; height: number } | null, w: { x: number; y: number; width: number; height: number }) =>
  !!b && Math.abs(b.x - w.x) < 3 && Math.abs(b.y - w.y) < 3 && Math.abs(b.x + b.width - (w.x + w.width)) < 3 && Math.abs(b.y + b.height - (w.y + w.height)) < 3;

/** Press cell `id` at its middle and move the mouse to (x, y) in small steps, holding the button. */
async function holdCellTo(page: Page, id: string, x: number, y: number) {
  const r = (await cell(page, id).boundingBox())!;
  await page.mouse.move(r.x + r.width / 2, r.y + r.height / 2);
  await page.mouse.down();
  await page.mouse.move(x, y, { steps: 14 });
}

/** Every pane's box in the main split, rounded, by session. */
const paneBoxes = (page: Page) =>
  page.locator('[data-testid="split-pane"]').evaluateAll((els) => Object.fromEntries(els.map((e) => {
    const r = e.getBoundingClientRect();
    return [(e as HTMLElement).dataset.session, { x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) }];
  })));

const savedLayout = (page: Page) => page.evaluate(async () => (await import("/src/sessions/splitState.ts" as string)).getSplit().groups.map((g: { layout: unknown }) => g.layout));

test("a cell dragged onto another cell's side moves that pane there, previewed on the card and on the main split at real size", async ({ page }) => {
  await openApp(page);
  const [a, b, c] = await sessions(page, ["/w/a", "/w/b", "/w/c"]);
  await threeColumns(page, [a, b, c]);
  // a's cell onto the right part of c's cell (clear of the card's edge band, which would mean the whole right side)
  const rc = (await cell(page, c).boundingBox())!;
  await holdCellTo(page, a, rc.x + rc.width * 0.75, rc.y + rc.height / 2);
  const shade = page.getByTestId("split-drop");
  await expect(shade).toHaveAttribute("data-side", "right");
  await expect(shade).toHaveAttribute("data-session", c);
  await expect(shade).toHaveAttribute("data-card", "");
  // drawn on the right half of c's cell (once its short slide there ends)
  await expect.poll(async () => near(await shade.boundingBox(), { x: rc.x + rc.width / 2, y: rc.y, width: rc.width / 2, height: rc.height })).toBe(true);
  // and at real size on the right half of c's pane
  const view = page.getByTestId("split-drop-view");
  await expect(view).toHaveAttribute("data-side", "right");
  const pc = (await pane(page, c).boundingBox())!;
  await expect.poll(async () => near(await view.boundingBox(), { x: pc.x + pc.width / 2, y: pc.y, width: pc.width / 2, height: pc.height })).toBe(true);
  await page.mouse.up();
  await expect(shade).toHaveCount(0);
  await expect(view).toHaveCount(0);
  // b | c | a now, on the card and in the main column; a, the moved pane of the split on screen, has the keyboard
  await expect.poll(async () => Object.entries(await paneBoxes(page)).sort((x, y) => x[1].x - y[1].x).map(([id]) => id)).toEqual([b, c, a]);
  await expect.poll(async () => (await page.locator('[data-testid="split-cell"]').evaluateAll((els) => els.map((e) => [(e as HTMLElement).dataset.session, e.getBoundingClientRect().left] as const))).sort((x, y) => x[1] - y[1]).map(([id]) => id)).toEqual([b, c, a]);
  await expect(pane(page, a)).toHaveAttribute("data-focused", "true");
  await expect(card(page)).toHaveAttribute("data-panes", "3");
});

test("the middle of three columns slid down off its cell lies under the other two at full width (the owner's gesture), previewed as the card's bottom band", async ({ page }) => {
  await openApp(page);
  const [a, b, c] = await sessions(page, ["/w/a", "/w/b", "/w/c"]);
  await threeColumns(page, [a, b, c]);
  const [rb, map] = [(await cell(page, b).boundingBox())!, (await page.locator(".sc-map").boundingBox())!];
  // straight down, just past the card's bottom
  await holdCellTo(page, b, rb.x + rb.width / 2, map.y + map.height + 12);
  const shade = page.getByTestId("split-drop");
  await expect(shade).toHaveAttribute("data-side", "down");
  await expect(shade).toHaveAttribute("data-edge", "");
  await expect(shade).toHaveAttribute("data-session", b);
  // the card's bottom third, its whole width
  await expect.poll(async () => near(await shade.boundingBox(), { x: map.x, y: map.y + (map.height * 2) / 3, width: map.width, height: map.height / 3 })).toBe(true);
  // the main split's bottom third, its whole width
  const split = (await page.getByTestId("session-split").boundingBox())!;
  await expect.poll(async () => near(await page.getByTestId("split-drop-view").boundingBox(), { x: split.x, y: split.y + (split.height * 2) / 3, width: split.width, height: split.height / 3 })).toBe(true);
  await page.mouse.up();
  await expect(shade).toHaveCount(0);
  // a and c side by side on top, b under both at full width
  await expect.poll(async () => {
    const p = await paneBoxes(page);
    return { abTop: p[a]!.y === p[c]!.y, aLeft: p[a]!.x < p[c]!.x, bUnder: p[b]!.y > p[a]!.y + p[a]!.h - 3, bFull: Math.abs(p[b]!.w - split.width) < 3 };
  }).toEqual({ abTop: true, aLeft: true, bUnder: true, bFull: true });
  const cells = Object.fromEntries(await page.locator('[data-testid="split-cell"]').evaluateAll((els) => els.map((e) => [(e as HTMLElement).dataset.session, e.getBoundingClientRect().top] as const)));
  expect(cells[b]).toBeGreaterThan(cells[a]!);
  expect(cells[a]).toBe(cells[c]);
  await expect(pane(page, b)).toHaveAttribute("data-focused", "true");
  // dragged down again: it already is the whole bottom, so nothing shows and nothing changes
  const before = await savedLayout(page);
  const rb2 = (await cell(page, b).boundingBox())!;
  const map2 = (await page.locator(".sc-map").boundingBox())!;
  await holdCellTo(page, b, rb2.x + rb2.width / 2, map2.y + map2.height + 12);
  await page.waitForTimeout(100);
  await expect(shade).toHaveCount(0);
  await page.mouse.up();
  expect(await savedLayout(page)).toEqual(before);
});

test("a cell drag let go nowhere, or ended with Escape, changes nothing; a press that does not move still focuses its pane", async ({ page }) => {
  await openApp(page);
  const [a, b, c] = await sessions(page, ["/w/a", "/w/b", "/w/c"]);
  await threeColumns(page, [a, b, c]);
  const before = await savedLayout(page);
  const [rb, map] = [(await cell(page, b).boundingBox())!, (await page.locator(".sc-map").boundingBox())!];
  // Escape with the bottom edge shown
  await holdCellTo(page, b, rb.x + rb.width / 2, map.y + map.height + 12);
  const shade = page.getByTestId("split-drop");
  await expect(shade).toHaveAttribute("data-edge", "");
  await page.keyboard.press("Escape");
  await expect(shade).toHaveCount(0);
  await expect(page.getByTestId("split-drop-view")).toHaveCount(0);
  await page.mouse.up();
  expect(await savedLayout(page)).toEqual(before);
  // far below the card, over nothing that takes it
  await holdCellTo(page, b, rb.x + rb.width / 2, map.y + map.height + 120);
  await page.waitForTimeout(100);
  await expect(shade).toHaveCount(0);
  await page.mouse.up();
  expect(await savedLayout(page)).toEqual(before);
  await expect(pane(page, b)).toHaveAttribute("data-focused", "true");
  // a plain click on a's cell focuses a's pane (the drag's swallowed click is gone)
  await cell(page, a).locator(".sc-open").click();
  await expect(pane(page, a)).toHaveAttribute("data-focused", "true");
  // what dragging does is the cell's accessible description and in its tooltip
  await expect(cell(page, a).locator(".sc-open")).toHaveAccessibleDescription(/toward an edge of the card/);
  await expect(cell(page, a).locator(".sc-open")).toHaveAttribute("title", /toward an edge of the card/);
});

test("a split out of view is rearranged from its card where it is, and a full split's pane moves to an edge too", async ({ page }) => {
  await openApp(page);
  const [a, b, c, d, e] = await sessions(page, ["/w/a", "/w/b", "/w/c", "/w/d", "/w/e"]);
  await threeColumns(page, [a, b, c]);
  // e is open on its own: the split's card is away, nothing of it is on screen
  await page.getByTestId(`session-${e}`).locator(".ss-open").click();
  await expect(card(page)).toHaveAttribute("data-away", "true");
  const [rb, map] = [(await cell(page, b).boundingBox())!, (await page.locator(".sc-map").boundingBox())!];
  await holdCellTo(page, b, rb.x + rb.width / 2, map.y + map.height + 12);
  await expect(page.getByTestId("split-drop")).toHaveAttribute("data-edge", "");
  // no main split to preview on
  await expect(page.getByTestId("split-drop-view")).toHaveCount(0);
  await page.mouse.up();
  // b is the bottom row of the card now, and e stays open alone in the main column
  await expect.poll(async () => {
    const t = Object.fromEntries(await page.locator('[data-testid="split-cell"]').evaluateAll((els) => els.map((x) => [(x as HTMLElement).dataset.session, x.getBoundingClientRect().top] as const)));
    return t[b]! > t[a]! && t[a] === t[c];
  }).toBe(true);
  await expect(card(page)).toHaveAttribute("data-away", "true");
  await expect(term(page, e)).toBeVisible();
  await expect(page.getByTestId("session-split")).toHaveCount(0);
  // a full split (four panes): d joins on b's right, then d goes to the left edge of the whole split
  await cell(page, a).locator(".sc-open").click();
  await dragRowOnto(page, d, b, "right");
  await expect(card(page)).toHaveAttribute("data-panes", "4");
  const [rd, map4] = [(await cell(page, d).boundingBox())!, (await page.locator(".sc-map").boundingBox())!];
  await holdCellTo(page, d, map4.x - 10, rd.y + rd.height / 2);
  await expect(page.getByTestId("split-drop")).toHaveAttribute("data-side", "left");
  await page.mouse.up();
  await expect.poll(async () => {
    const p = await paneBoxes(page);
    const split = (await page.getByTestId("session-split").boundingBox())!;
    return { left: p[d]!.x === Math.round(split.x), full: Math.abs(p[d]!.h - split.height) < 3, quarter: Math.abs(p[d]!.w - split.width / 4) < 4 };
  }).toEqual({ left: true, full: true, quarter: true });
  // e's own row is still a row: it never went into the split
  await expect(page.getByTestId(`session-${e}`)).toBeVisible();
});

/** Drag the sidebar's right edge by `dx` px in `n` moves, a frame apart, as a hand does. */
async function dragSidebar(page: Page, dx: number, n: number, hold = false) {
  const r = (await page.getByTestId("sidebar-resizer").boundingBox())!;
  const [x, y] = [r.x + r.width / 2, r.y + 200];
  await page.mouse.move(x, y);
  await page.mouse.down();
  for (let i = 1; i <= n; i++) {
    await page.mouse.move(x + (dx * i) / n, y);
    await page.waitForTimeout(16);
  }
  if (!hold) await page.mouse.up();
  return { x: x + dx, y };
}

test("the sidebar resized: the cells fill the card in the very frame its width changes, never a frame behind it", async ({ page }) => {
  const warned: string[] = [];
  page.on("console", (m) => {
    if ((m.type() === "error" || m.type() === "warning") && /flushSync/.test(m.text())) warned.push(m.text());
  });
  await openApp(page);
  const [a, b, c] = await sessions(page, ["/w/a", "/w/b", "/w/c"]);
  await threeColumns(page, [a, b, c]);
  // an observer made after the card's runs after it in the same frame, before that frame is painted: what it reads
  // is what the frame shows (the card's right edge against its last cell's)
  await page.evaluate(() => {
    const w = window as unknown as { __gaps: number[] };
    w.__gaps = [];
    const map = document.querySelector(".sc-map")!;
    new ResizeObserver(() => {
      const right = Math.max(...[...document.querySelectorAll('[data-testid="split-cell"]')].map((e) => e.getBoundingClientRect().right));
      w.__gaps.push(Math.round((map.getBoundingClientRect().right - right) * 10) / 10);
    }).observe(map);
  });
  await dragSidebar(page, 120, 30);
  await dragSidebar(page, -160, 40);
  const gaps = await page.evaluate(() => (window as unknown as { __gaps: number[] }).__gaps);
  expect(gaps.length).toBeGreaterThan(30);
  // the 1 px half-gap at the card's edge, every frame (it was the last move's width off, 4 px and more)
  expect(gaps.filter((g) => Math.abs(g - 1) > 0.6), JSON.stringify(gaps)).toEqual([]);
  // drawing in the observer's frame is not a render React warns about
  expect(warned).toEqual([]);
});

test("the sidebar wobbled where the cells just got room for the title beside the mark: the card's text layout changes once, not on every move", async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 820 });
  await openApp(page);
  const [a, b, c] = await sessions(page, ["/w/a", "/w/b", "/w/c"]);
  await threeColumns(page, [a, b, c]);
  await expect(cell(page, a)).toHaveAttribute("data-text", "stack");
  // widen a px at a time until the layout turns, then wobble 3 px either way there as a hand holding the edge does
  const r = (await page.getByTestId("sidebar-resizer").boundingBox())!;
  const [x0, y] = [r.x + r.width / 2, r.y + 200];
  await page.mouse.move(x0, y);
  await page.mouse.down();
  let x = x0;
  while ((await cell(page, a).getAttribute("data-text")) === "stack" && x < x0 + 260) {
    x += 2;
    await page.mouse.move(x, y);
    await page.waitForTimeout(16);
  }
  expect(await cell(page, a).getAttribute("data-text")).toBe("beside");
  await page.evaluate(() => {
    const w = window as unknown as { __flips: number };
    w.__flips = 0;
    new MutationObserver((m) => (w.__flips += m.length)).observe(document.querySelector(".sc-map")!, { subtree: true, attributeFilter: ["data-text"] });
  });
  for (let i = 0; i < 24; i++) {
    await page.mouse.move(x + (i % 2 ? 3 : -3), y);
    await page.waitForTimeout(16);
  }
  expect(await page.evaluate(() => (window as unknown as { __flips: number }).__flips)).toBe(0);
  // well narrower it is stacked again, once
  for (let i = 1; i <= 10; i++) {
    await page.mouse.move(x - 4 * i, y);
    await page.waitForTimeout(16);
  }
  await page.mouse.up();
  await expect(cell(page, a)).toHaveAttribute("data-text", "stack");
  expect(await page.evaluate(() => (window as unknown as { __flips: number }).__flips)).toBe(3);
});

/** Press pane `id`'s grip (top centre of its pane) and move to (x, y) in small steps, holding the button. */
async function holdGripTo(page: Page, id: string, x: number, y: number) {
  await pane(page, id).hover();
  const g = (await page.locator(`[data-testid="split-grip"][data-session="${id}"]`).boundingBox())!;
  await page.mouse.move(g.x + g.width / 2, g.y + g.height / 2);
  await page.mouse.down();
  await page.mouse.move(x, y, { steps: 16 });
}

/** The TERMINALS rows of folder `cwd`, top to bottom, by session. */
const rowsOf = (page: Page, cwd: string) => page.locator(`[data-testid="term-group"][data-cwd="${cwd}"] .ss-row.tr`).evaluateAll((els) => els.map((e) => e.getAttribute("data-testid")!.slice("session-".length)));

test("a pane's grip carried to its split's card: dropped at the card's bottom it lies across the bottom; the header does the same onto a cell's side", async ({ page }) => {
  await openApp(page);
  const [a, b, c] = await sessions(page, ["/w/a", "/w/b", "/w/c"]);
  await threeColumns(page, [a, b, c]);
  const map = (await page.locator(".sc-map").boundingBox())!;
  // c's grip, from the main split to just under the card's map (the card's own grip band)
  await holdGripTo(page, c, map.x + map.width / 2, map.y + map.height + 4);
  const shade = page.getByTestId("split-drop");
  await expect(shade).toHaveAttribute("data-edge", "");
  await expect(shade).toHaveAttribute("data-side", "down");
  await expect(shade).toHaveAttribute("data-session", c);
  await expect(page.getByTestId("split-drop-view")).toHaveAttribute("data-side", "down");
  await page.mouse.up();
  const split = (await page.getByTestId("session-split").boundingBox())!;
  await expect.poll(async () => {
    const p = await paneBoxes(page);
    return { top: p[a]!.y === p[b]!.y, cUnder: p[c]!.y > p[a]!.y + p[a]!.h - 3, cFull: Math.abs(p[c]!.w - split.width) < 3 };
  }).toEqual({ top: true, cUnder: true, cFull: true });
  // the header (the focused pane's grip: c's now) onto the left part of a's cell: c goes left of a
  await expect(pane(page, c)).toHaveAttribute("data-focused", "true");
  const h = (await page.getByTestId("session-title").boundingBox())!;
  const ra = (await cell(page, a).boundingBox())!;
  await page.mouse.move(h.x + h.width + 30, h.y + h.height / 2);
  await page.mouse.down();
  await page.mouse.move(ra.x + ra.width * 0.25, ra.y + ra.height / 2, { steps: 16 });
  await expect(shade).toHaveAttribute("data-side", "left");
  await expect(shade).toHaveAttribute("data-session", a);
  await page.mouse.up();
  await expect.poll(async () => {
    const p = await paneBoxes(page);
    return p[c]!.x < p[a]!.x && Math.abs(p[c]!.y - p[a]!.y) < 3;
  }).toBe(true);
});

test("a pane dragged onto its folder's rows leaves the split, its row where the line showed (kept after a restart); onto the rest of its folder, at the end; Escape changes nothing", async ({ page }) => {
  await openApp(page);
  // one folder: a, b, c in a split, d and e rows
  const [a, b, c, d, e] = await sessions(page, ["/w/a", "/w/a", "/w/a", "/w/a", "/w/a"]);
  await threeColumns(page, [a, b, c]);
  const group = "/w/a";
  const before = await rowsOf(page, group);
  expect(before.sort()).toEqual([d, e].sort());
  const [first, second] = await rowsOf(page, group);
  // Escape over a row: no line, nothing moves
  const r2 = (await page.getByTestId(`session-${second}`).boundingBox())!;
  await holdGripTo(page, b, r2.x + r2.width / 2, r2.y + r2.height * 0.25);
  const line = page.getByTestId("row-drop");
  await expect(line).toHaveAttribute("data-session", second!);
  await expect(line).toHaveAttribute("data-after", "false");
  await page.keyboard.press("Escape");
  await expect(line).toHaveCount(0);
  await page.mouse.up();
  await expect(card(page)).toHaveAttribute("data-panes", "3");
  // b's grip onto the upper half of the second row: b leaves the split, its row goes between the two
  await holdGripTo(page, b, r2.x + r2.width / 2, r2.y + r2.height * 0.25);
  await expect(line).toHaveAttribute("data-session", second!);
  // no split preview at the same time: the line is the only drop shown
  await expect(page.getByTestId("split-drop")).toHaveCount(0);
  await page.mouse.up();
  await expect(line).toHaveCount(0);
  await expect(card(page)).toHaveAttribute("data-panes", "2");
  await expect(page.getByTestId(`session-${b}`)).toBeVisible();
  await expect.poll(() => rowsOf(page, group)).toEqual([first, b, second]);
  // its session still runs, and a restart keeps the row where it was put
  await expect(page.getByTestId(`session-${b}`)).toHaveAttribute("data-status", "running");
  await page.evaluate(() => sessionStorage.setItem("__kept", "1"));
  await page.reload();
  await expect(card(page)).toHaveAttribute("data-panes", "2");
  await expect.poll(() => rowsOf(page, group)).toEqual([first, b, second]);
  // a's cell dropped on the folder's header (its group, no row under the pointer): out of the split, which ends (two
  // panes less one), and a's row at the end of the folder's rows, under the line; c, the split's last pane, is a row
  // again in its own place
  const head = (await page.locator(`[data-testid="term-group"][data-cwd="${group}"] [data-testid="term-group-head"]`).boundingBox())!;
  // the header is one target, its top and its lower half alike (never the card's top edge, though the card is near)
  await holdCellTo(page, a, head.x + head.width / 2, head.y + head.height * 0.2);
  await expect(line).toHaveAttribute("data-session", second!);
  await page.mouse.move(head.x + head.width / 2, head.y + head.height * 0.85, { steps: 4 });
  await expect(line).toHaveAttribute("data-session", second!);
  await expect(line).toHaveAttribute("data-after", "true");
  await expect(page.getByTestId("split-drop")).toHaveCount(0);
  await page.mouse.up();
  await expect(card(page)).toHaveCount(0);
  await expect.poll(async () => (await rowsOf(page, group)).filter((x) => x !== c)).toEqual([first, b, second, a]);
  expect((await rowsOf(page, group)).sort()).toEqual([a, b, c, d, e].sort());
});
