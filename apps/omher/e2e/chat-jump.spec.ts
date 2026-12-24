// The chat timeline's way back (a "Jump to bottom" pill and the pinned own message): scrolled up more than a
// screen, a pill bottom-centre takes the view back to the bottom ("· N new" once messages came in meanwhile); End or
// ⌘↓ / Ctrl+End in the timeline does the same. While the person reads the long answer below their last message, that
// message stays as one muted line at the top; a click brings the bubble back, and it goes when the bubble is in view.
// Shots (dark/light): OMHER_SHOTS=<dir>.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { mock, usePlatform } from "./term-find-helpers";

const SHOTS = process.env.OMHER_SHOTS || "";
const ASK = "Walk me through the whole retry design, every piece of it";
const LONG = Array.from({ length: 40 }, (_, i) => `Paragraph ${i + 1}: the retry layer keeps one budget per upstream and backs off with jitter.`).join("\n\n");

test.beforeEach(async () => {
  await mock("mock.reset");
});

const tl = (page: Page) => page.getByTestId("timeline");
const gap = (page: Page) => tl(page).evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight);

async function longAnswer(page: Page, theme: "dark" | "light" = "dark") {
  await usePlatform(page);
  await page.addInitScript((th) => localStorage.setItem("omher.theme", th), theme);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible();
  await mock("mock.answer", { bot: "kami", text: LONG });
  await page.getByTestId("composer").fill(ASK);
  await page.getByTestId("composer").press("Enter");
  await expect(tl(page).getByText("Paragraph 40:")).toBeVisible();
  await expect(page.getByTestId("stop")).toHaveCount(0);
}

test("keyboard navigation counts late messages and End clears the count", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await longAnswer(page);
  await tl(page).focus();
  await page.keyboard.press("Alt+ArrowUp");
  const pill = page.getByTestId("jump-bottom");
  await expect(pill).toBeVisible();
  await mock("mock.emit", { events: [{ event: "message", bot: "kami", id: "late-key", text: "New reply." }] });
  await expect(pill).toHaveText("Jump to bottom · 1 new");
  await page.keyboard.press("End");
  await expect(pill).toHaveCount(0);
});

test("scrolled up: the pill shows, counts new messages, and a click goes back to the bottom and sticks again", async ({ page }) => {
  await longAnswer(page);
  // at the bottom: no pill
  await expect.poll(() => gap(page)).toBeLessThan(40);
  await expect(page.getByTestId("jump-bottom")).toHaveCount(0);
  // the person scrolls up more than a screen
  await tl(page).hover();
  await page.mouse.wheel(0, -2500);
  const pill = page.getByTestId("jump-bottom");
  await expect(pill).toBeVisible();
  await expect(pill).toHaveText("Jump to bottom");
  // a message arrives meanwhile: the view stays where it is and the pill counts it
  const before = await tl(page).evaluate((el) => el.scrollTop);
  await mock("mock.emit", { events: [{ event: "message", bot: "kami", id: "late-1", text: "One more thing about the budget." }] });
  await expect(pill).toHaveText("Jump to bottom · 1 new");
  await mock("mock.emit", { events: [{ event: "message", bot: "kami", id: "late-2", text: "And the jitter bounds." }] });
  await expect(pill).toHaveText("Jump to bottom · 2 new");
  expect(Math.abs((await tl(page).evaluate((el) => el.scrollTop)) - before)).toBeLessThan(4);
  // the pill is centred over the column, above the composer
  const [pb, cb, tb] = [(await pill.boundingBox())!, (await page.getByTestId("composer").boundingBox())!, (await tl(page).boundingBox())!];
  expect(pb.y + pb.height).toBeLessThanOrEqual(cb.y);
  expect(Math.abs(pb.x + pb.width / 2 - (tb.x + tb.width / 2))).toBeLessThan(4);
  // quiet: filled, small radius, no border ring
  const st = await pill.evaluate((el) => ({ bg: getComputedStyle(el).backgroundColor, radius: getComputedStyle(el).borderTopLeftRadius, border: getComputedStyle(el).borderTopWidth }));
  expect(st.bg).not.toBe("rgba(0, 0, 0, 0)");
  expect(parseFloat(st.radius)).toBeLessThanOrEqual(8);
  expect(st.border).toBe("0px");
  if (SHOTS) {
    mkdirSync(join(SHOTS), { recursive: true });
    await page.waitForTimeout(300);
    await page.screenshot({ path: join(SHOTS, "chat-jump-dark.png") });
  }
  await pill.click();
  await expect.poll(() => gap(page)).toBeLessThan(40);
  await expect(pill).toHaveCount(0);
  // sticking again: the next message keeps the view at the bottom
  await mock("mock.emit", { events: [{ event: "message", bot: "kami", id: "late-3", text: "Last note: retries are logged." }] });
  await expect(tl(page).getByText("Last note: retries are logged.")).toBeVisible();
  await expect.poll(() => gap(page)).toBeLessThan(40);
  await expect(page.getByTestId("jump-bottom")).toHaveCount(0);
});

test("the pill sits on a band of the page's colour: no line of a long open log shows behind or beside it", async ({ page }) => {
  await mock("mock.manual", { bot: "kami" });
  await usePlatform(page);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible();
  await page.getByTestId("composer").fill("run every check");
  await page.getByTestId("composer").press("Enter");
  await expect(page.getByTestId("stop")).toBeVisible();
  // A later long reply puts the first answer's log more than a screen above the bottom.
  const events: Record<string, unknown>[] = [];
  for (let i = 0; i < 30; i++) {
    events.push({ event: "tool.start", bot: "kami", tool_id: `lg${i}`, name: "terminal", detail: `node checks/check-${i}.mjs --all --verbose` });
    events.push({ event: "tool.end", bot: "kami", tool_id: `lg${i}`, name: "terminal", ...(i % 7 === 3 ? { ok: false, error: "exit 1: check failed" } : { ok: true }) });
  }
  events.push(
    { event: "message", bot: "kami", id: "lg-answer", text: "Some checks failed." },
    { event: "turn.end", bot: "kami", outcome: "done" },
    { event: "message", bot: "kami", id: "lg-follow-up", text: LONG },
  );
  await mock("mock.emit", { events });
  await expect(tl(page).getByText("Paragraph 40:")).toBeVisible();
  const act = tl(page).locator(".row-activity.after-answer").getByTestId("activity").last();
  await act.getByTestId("activity-toggle").click();
  // Activity folds consecutive commands into groups. Open their raw rows so the long-log overlap scene still
  // places a real command row behind the jump control rather than testing the short grouped view.
  await act.getByTestId("activity-raw-toggle").click();
  await expect(act.getByTestId("activity-step")).toHaveCount(30);
  // scroll up until the open log's rows sit where the pill shows (just above the view's bottom edge)
  await tl(page).evaluate((el) => {
    const rows = [...el.querySelectorAll<HTMLElement>("[data-testid=activity-step]")];
    const row = rows[15].getBoundingClientRect();
    el.scrollTop += row.top + row.height / 2 - (el.getBoundingClientRect().bottom - 25);
  });
  const pill = page.getByTestId("jump-bottom");
  await expect(pill).toBeVisible();
  await page.waitForTimeout(250); // the pop
  const probe = await tl(page).evaluate((el) => {
    const p = el.querySelector<HTMLElement>("[data-testid=jump-bottom]")!.getBoundingClientRect();
    const col = el.querySelector<HTMLElement>("[data-testid=activity]")!.getBoundingClientRect();
    // from just over the pill down to the view's bottom edge (nothing may peek out under the pill either)
    const ys = [p.top - 6, p.top + p.height / 2, p.bottom + 4];
    for (let y = p.bottom + 8; y < el.getBoundingClientRect().bottom - 1; y += 6) ys.push(y);
    // log rows really are under the pill's line
    const under = [...el.querySelectorAll<HTMLElement>("[data-testid=activity-step]")].filter((r) => {
      const b = r.getBoundingClientRect();
      return b.bottom > p.top - 6 && b.top < p.bottom + 4;
    }).length;
    const shown: string[] = [];
    for (const y of ys)
      for (let x = col.left + 2; x < col.right - 2; x += 12) {
        const hit = document.elementFromPoint(x, y);
        if (hit && !hit.closest(".tl-anchor") && hit.closest(".row")) shown.push(`${Math.round(x)},${Math.round(y)}: ${(hit.textContent ?? "").trim().slice(0, 40)}`);
      }
    return { under, shown };
  });
  expect(probe.under, "no log row under the pill: the scene did not reproduce").toBeGreaterThan(0);
  expect(probe.shown, "text of the timeline shows on the pill's line").toEqual([]);
  // the pill itself still takes the click
  await pill.click();
  await expect.poll(() => gap(page)).toBeLessThan(40);
  await expect(pill).toHaveCount(0);
  await expect(page.getByTestId("jump-band")).toHaveCount(0);
});

test("End and ⌘↓ / Ctrl+End in the timeline go to the bottom; in the composer they stay the composer's", async ({ page }) => {
  await longAnswer(page);
  const mac = await page.evaluate(() => /Mac|iPhone|iPad/.test(navigator.platform));
  await tl(page).hover();
  await page.mouse.wheel(0, -2500);
  await expect(page.getByTestId("jump-bottom")).toBeVisible();
  // in the composer: End moves its caret, the view does not move
  await page.getByTestId("composer").focus();
  await page.keyboard.press("End");
  await page.waitForTimeout(300);
  await expect(page.getByTestId("jump-bottom")).toBeVisible();
  // a click in the timeline, then End
  await tl(page).getByText("Paragraph 3:").click();
  await page.keyboard.press("End");
  await expect.poll(() => gap(page)).toBeLessThan(40);
  await expect(page.getByTestId("jump-bottom")).toHaveCount(0);
  // up again, then the platform's modifier key
  await tl(page).hover();
  await page.mouse.wheel(0, -2500);
  await expect(page.getByTestId("jump-bottom")).toBeVisible();
  await tl(page).getByText("Paragraph 3:").click();
  await page.keyboard.press(mac ? "Meta+ArrowDown" : "Control+End");
  await expect.poll(() => gap(page)).toBeLessThan(40);
});

test("the pinned own message: one line at the top while the answer below it is read; a click brings it back; gone at the top", async ({ page }) => {
  await longAnswer(page);
  const pin = page.getByTestId("pinned-own");
  // at the bottom of the long answer, the question is above the view: it is pinned, one muted line
  await expect(pin).toBeVisible();
  await expect(pin).toHaveText(ASK);
  const own = page.locator("[data-testid=bubble-user]", { hasText: ASK });
  const h = await pin.locator(".tl-pin-t").evaluate((el) => ({ h: el.getBoundingClientRect().height, ws: getComputedStyle(el).whiteSpace, lh: parseFloat(getComputedStyle(el).fontSize) }));
  expect(h.ws).toBe("nowrap");
  expect(h.h).toBeLessThan(h.lh * 3);
  // at the top of the timeline
  const [pb, tb] = [(await pin.boundingBox())!, (await tl(page).boundingBox())!];
  expect(pb.y - tb.y).toBeLessThan(20);
  if (SHOTS) {
    mkdirSync(join(SHOTS), { recursive: true });
    await page.waitForTimeout(300);
    await page.screenshot({ path: join(SHOTS, "chat-pinned-dark.png") });
  }
  // a click scrolls to the bubble, and the line goes when the bubble is back in view
  await pin.click();
  await expect(own).toBeInViewport();
  await expect(pin).toHaveCount(0);
  // reading down the answer again pins it again
  await tl(page).hover();
  await page.mouse.wheel(0, 1500);
  await expect(pin).toBeVisible();
  // the top of the timeline: the question is below or in view, nothing pinned
  await tl(page).evaluate((el) => (el.scrollTop = 0));
  await expect(pin).toHaveCount(0);
});

test("shots: the pill and the pinned header, light", async ({ page }) => {
  test.skip(!SHOTS, "OMHER_SHOTS unset");
  await longAnswer(page, "light");
  await expect(page.getByTestId("pinned-own")).toBeVisible();
  mkdirSync(join(SHOTS), { recursive: true });
  await page.waitForTimeout(300);
    await page.screenshot({ path: join(SHOTS, "chat-pinned-light.png") });
  await tl(page).hover();
  await page.mouse.wheel(0, -2500);
  await expect(page.getByTestId("jump-bottom")).toBeVisible();
  await mock("mock.emit", { events: [{ event: "message", bot: "kami", id: "late-1", text: "One more thing." }] });
  await expect(page.getByTestId("jump-bottom")).toHaveText("Jump to bottom · 1 new");
  await page.waitForTimeout(300);
    await page.screenshot({ path: join(SHOTS, "chat-jump-light.png") });
});

/** A finished turn with a long work log, its heading pressed open: the log reaches far below the view. */
async function openLongLog(page: Page) {
  await usePlatform(page);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("composer").fill("/failmany");
  await page.getByTestId("composer").press("Enter");
  const heading = tl(page).locator(".act-h[aria-expanded]").last();
  await expect(tl(page).getByText("Every part failed.")).toBeVisible();
  await expect(page.getByTestId("stop")).toHaveCount(0);
  await heading.click();
  await expect(heading).toHaveAttribute("aria-expanded", "true");
  await expect.poll(() => gap(page)).toBeGreaterThan(400);
}

test("a message sent right after opening a work log, and the approval it raises, are in view", async ({ page }) => {
  await openLongLog(page);
  await page.getByTestId("composer").fill("/approve");
  await page.getByTestId("composer").press("Enter");
  await expect(tl(page).getByTestId("bubble-user").last()).toBeInViewport({ timeout: 900 });
  await expect(tl(page).getByRole("button", { name: "Allow once" })).toBeInViewport();
  await expect.poll(() => gap(page)).toBeLessThan(2);
});

test("a message sent into a running turn while reading further up goes to the bottom", async ({ page }) => {
  await longAnswer(page);
  await mock("mock.manual", { bot: "kami", on: true });
  await page.getByTestId("composer").fill("Start on it");
  await page.getByTestId("composer").press("Enter");
  await expect(page.getByTestId("stop")).toBeVisible();
  await tl(page).hover();
  await page.mouse.wheel(0, -2500);
  await expect(page.getByTestId("jump-bottom")).toBeVisible();
  await page.getByTestId("composer").fill("And the jitter too");
  await page.getByTestId("composer").press("Enter");
  await expect(tl(page).getByText("And the jitter too")).toBeInViewport();
  await expect.poll(() => gap(page)).toBeLessThan(2);
});

test("someone reading further up, or a log they just opened, is not moved by messages that arrive", async ({ page }) => {
  await openLongLog(page);
  const top = () => tl(page).evaluate((el) => el.scrollTop);
  const opened = await top();
  await mock("mock.emit", { events: [{ event: "message", bot: "kami", id: "other-1", text: "The nightly run is green." }] });
  await expect(tl(page).getByText("The nightly run is green.")).toBeAttached();
  await page.waitForTimeout(1300); // past the hold
  expect(Math.abs((await top()) - opened)).toBeLessThan(4);
  await tl(page).hover();
  await page.mouse.wheel(0, -300);
  await expect.poll(top).toBeLessThan(opened - 100);
  await page.waitForTimeout(300);
  const read = await top();
  await mock("mock.emit", { events: [{ event: "message", bot: "kami", id: "other-2", text: "And the docs build too." }] });
  await expect(tl(page).getByText("And the docs build too.")).toBeAttached();
  await page.waitForTimeout(300);
  expect(Math.abs((await top()) - read)).toBeLessThan(4);
});

const top = (page: Page) => tl(page).evaluate((el) => Math.round(el.scrollTop));

/** Say something in the composer, sent with `key`. */
async function say(page: Page, text: string, key = "Enter") {
  await page.getByTestId("composer").fill(text);
  await page.getByTestId("composer").press(key);
}

/** The person scrolls well up and stops there; returns where. */
async function readUp(page: Page): Promise<number> {
  await tl(page).hover();
  await page.mouse.wheel(0, -1500);
  await expect(page.getByTestId("jump-bottom")).toBeVisible();
  await page.waitForTimeout(300);
  return top(page);
}

/** A long chat with a turn running that the test ends. */
async function longRunning(page: Page) {
  await longAnswer(page);
  await mock("mock.manual", { bot: "kami", on: true });
  await say(page, "Start on it");
  await expect(page.getByTestId("stop")).toBeVisible();
}

for (const [how, mode, key] of [["queued with Ctrl+Enter", "accept", "Control+Enter"], ["whose steer was refused", "reject", "Enter"]] as const) {
  test(`a message ${how} goes out later without moving someone who scrolled up since`, async ({ page }) => {
    await longRunning(page);
    await mock("mock.steerMode", { bot: "kami", mode });
    await say(page, "Then the docs", key);
    const waiting = page.locator("[data-testid=bubble-user][data-held]", { hasText: "Then the docs" });
    await expect(waiting).toBeVisible();
    await expect(waiting.getByTestId("queue-acts")).toBeVisible();
    await expect.poll(() => gap(page)).toBeLessThan(2);
    const read = await readUp(page);
    await mock("mock.endTurn", { bot: "kami" });
    await expect(waiting).toHaveCount(0);
    await expect(page.getByTestId("stop")).toBeVisible(); // its own turn runs
    await page.waitForTimeout(400);
    expect(Math.abs((await top(page)) - read)).toBeLessThan(4);
    // and the place is still the one kept for this chat
    await page.getByTestId("bot-friren").click();
    await expect(page.getByTestId("bot-friren")).toHaveAttribute("aria-current", "true");
    await page.getByTestId("bot-kami").click();
    await expect(tl(page).getByText("Then the docs")).toBeAttached();
    await expect.poll(async () => Math.abs((await top(page)) - read)).toBeLessThan(4);
  });
}

/** Holds or refuses the bridge's answers to one op while `on` says so. */
async function onReply(page: Page, op: string, act: (msg: Record<string, unknown>, pass: () => void) => void) {
  await page.routeWebSocket(/127\.0\.0\.1/, (ws) => {
    const server = ws.connectToServer();
    const ops = new Map<string, string>();
    ws.onMessage((raw) => {
      const msg = JSON.parse(String(raw));
      ops.set(msg.id, msg.op);
      server.send(raw);
    });
    server.onMessage((raw) => {
      const msg = JSON.parse(String(raw));
      if (ops.get(msg.id) !== op) return ws.send(raw);
      act(msg, () => ws.send(JSON.stringify(msg)));
    });
  });
}

test("a steer Hermes takes a moment later does not move someone who scrolled up since", async ({ page }) => {
  let release: (() => void) | undefined;
  await onReply(page, "chat.steer", (_msg, pass) => (release = pass));
  await longRunning(page);
  await say(page, "And the jitter too");
  await expect.poll(() => !!release).toBe(true);
  await expect.poll(() => gap(page)).toBeLessThan(2);
  const read = await readUp(page);
  release!();
  await expect(page.locator("[data-testid=bubble-user][data-steered=true]", { hasText: "And the jitter too" })).toBeAttached();
  await page.waitForTimeout(400);
  expect(Math.abs((await top(page)) - read)).toBeLessThan(4);
});

test("Retry of a message that failed goes to the bottom with it", async ({ page }) => {
  let fail = false;
  await onReply(page, "chat.send", (msg, pass) => {
    if (fail) Object.assign(msg, { ok: false, result: undefined, error: { code: "gateway", message: "no answer" } });
    pass();
  });
  await longAnswer(page);
  await mock("mock.manual", { bot: "kami", on: true });
  fail = true;
  await say(page, "Start on it");
  const retry = page.getByTestId("bubble-retry");
  await expect(retry).toBeVisible();
  await mock("mock.endTurn", { bot: "kami" });
  await expect(page.getByTestId("stop")).toHaveCount(0);
  await mock("mock.emit", { events: [{ event: "message", bot: "kami", id: "after-fail", text: LONG }] });
  await expect(tl(page).getByText("Paragraph 40:")).toHaveCount(2);
  await tl(page).hover();
  await page.mouse.wheel(0, -700);
  await expect.poll(() => gap(page)).toBeGreaterThan(300);
  fail = false;
  await retry.scrollIntoViewIfNeeded();
  await retry.click();
  await expect(retry).toHaveCount(0);
  await expect(tl(page).getByText("Start on it")).toBeInViewport();
  await expect.poll(() => gap(page)).toBeLessThan(2);
});
