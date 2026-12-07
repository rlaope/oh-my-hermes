// Activity line: one row per turn that says only "Working · 12s" while it runs (the step being run and the skills
// used are the hover tip; the face's ring is the one moving mark), then collapses to "Worked for … · N steps" with
// step details on click. Tool calls never get their own timeline rows; a turn that ran no tool leaves no line.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS_DIR || "test-results/activity-shots";

test.use({ colorScheme: "dark" });

/** One request to the mock bridge over its own websocket (mock.reset, mock.emit). */
async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "x1") res(msg);
    };
    ws.send(JSON.stringify({ id: "x1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}

async function open(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible();
}

/** Records every distinct text the live activity line's hover tip shows, from inside the page. */
async function recordTexts(page: Page) {
  await page.evaluate(() => {
    const seen: string[] = [];
    (window as any).__actTexts = seen;
    const grab = () => {
      const live = document.querySelector('[data-testid=activity][data-state=live] [data-testid=activity-now-text]');
      const t = live?.textContent?.trim();
      if (t && seen[seen.length - 1] !== t) seen.push(t);
    };
    new MutationObserver(grab).observe(document.body, { subtree: true, childList: true, characterData: true });
  });
}

async function send(page: Page, text: string) {
  const box = page.getByTestId("composer");
  await box.fill(text);
  await box.press("Enter");
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("live line says only that it works and for how long; the step and skills are the hover tip; then details", async ({ page }) => {
  mkdirSync(SHOTS, { recursive: true });
  await open(page);
  await recordTexts(page);
  await send(page, "Check the 502s please");

  const tl = page.getByTestId("timeline");
  const live = tl.locator("[data-testid=activity][data-state=live]");
  await expect(live).toHaveCount(1);
  await expect(live.getByTestId("activity-elapsed")).toHaveText(/^\d+s$/);
  // the line's body is the state and the time, nothing else: no spinner (the face's ring is the one moving mark), no
  // skill chips, no step sentence
  await expect(live.getByTestId("activity-text")).toHaveText("Working");
  // "Working · 12s": the dot is drawn before the time, so the time's own text stays the number
  await expect(live.getByTestId("activity-toggle")).toHaveText(/^Working\d+s$/);
  expect(await live.getByTestId("activity-elapsed").evaluate((e) => getComputedStyle(e, "::before").content)).toBe('"· "');
  await expect(live.locator(".ui-spin, [role=status]")).toHaveCount(0);
  await expect(live.getByTestId("activity-skill")).toHaveCount(0);
  await expect(tl.locator(".row-activity.live-line .ui-ring")).toHaveCount(1);
  // The separate count pill names loaded skills; the current-step tip stays hidden until its own trigger is hovered.
  const tip = live.getByTestId("activity-now");
  await expect(live.getByTestId("activity-skills")).toHaveText("Skills 1", { timeout: 10_000 });
  await expect(tip).toBeHidden();
  await expect(live.getByTestId("activity-toggle")).toHaveAttribute("aria-describedby", (await tip.getAttribute("id"))!);
  await page.mouse.move(5, 5);
  await page.screenshot({ path: `${SHOTS}/activity-live.png` });

  // ends collapsed
  const act = tl.getByTestId("activity").last();
  await expect(act).toHaveAttribute("data-state", "done", { timeout: 10_000 });
  await expect(act.getByTestId("activity-text")).toHaveText(/^Worked for \d+s · 4 steps$/);
  await expect(act.getByTestId("activity-details")).toHaveCount(0);
  // The finished line keeps the same count and full-name list, never name chips.
  await expect(act.getByTestId("activity-skill")).toHaveCount(0);
  await expect(act.getByTestId("activity-skills")).toHaveText("Skills 1");
  await act.getByTestId("activity-skills").hover();
  await expect(page.getByTestId("activity-skills-item").locator("code")).toHaveText("/plan");
  await page.keyboard.press("Escape");
  await expect(act.getByTestId("activity-now")).toHaveCount(0);
  await expect(act.getByTestId("activity-elapsed")).toHaveCount(0);
  await expect(tl.getByTestId("bubble-bot").last()).toContainText("keep-alive");

  const texts: string[] = await page.evaluate(() => (window as any).__actTexts);
  expect(texts.length, JSON.stringify(texts)).toBeGreaterThanOrEqual(4); // first text + at least 3 changes
  expect(texts).toEqual(
    expect.arrayContaining(["Running a command", "Reading src/gateway/router.py", "Searching 502 upstream"]),
  );

  // click → one row per step
  await act.getByTestId("activity-toggle").click();
  await expect(act.getByTestId("activity-toggle")).toHaveAttribute("aria-expanded", "true");
  await expect(act.locator(".act-chev")).toHaveCSS("transform", /^matrix\([^,]+, 1, -1,/); // rotated 90°
  const rows = act.getByTestId("activity-step");
  await expect(rows).toHaveCount(4);
  await expect(rows.nth(0)).toContainText("git log --oneline -5");
  await expect(rows.nth(0).locator(".k")).toHaveText("Ran");
  await expect(rows.nth(1).locator(".k")).toHaveText("Used skill");
  await expect(rows.nth(0).locator(".s")).toHaveText(/^\d+(\.\d)?s$/);
  await page.screenshot({ path: `${SHOTS}/activity-done-open.png` });
  await act.getByTestId("activity-toggle").click();
  await expect(act.getByTestId("activity-details")).toHaveCount(0);

  // no per-tool rows anywhere in the timeline outside the activity element
  const kinds = await tl.locator(":scope > .row").evaluateAll((els) => els.map((e) => e.getAttribute("data-kind")));
  expect(kinds.every((k) => ["user", "assistant", "activity", "away", "routine", "streaming", "typing"].includes(k ?? "")))
    .toBe(true);
  expect(kinds.filter((k) => k === "activity")).toHaveLength(1);
  const outside = await tl.evaluate((el) => {
    const clone = el.cloneNode(true) as HTMLElement;
    clone.querySelectorAll("[data-testid=activity]").forEach((a) => a.remove());
    return clone.textContent ?? "";
  });
  for (const t of ["git log --oneline -5", "src/gateway/router.py", "502 upstream", "/plan"]) {
    expect(outside).not.toContain(t);
  }
});

test("Stop ends the line as 'Stopped after Xs'", async ({ page }) => {
  await open(page);
  await send(page, "Check the 502s please");
  await expect(page.getByTestId("activity")).toHaveAttribute("data-state", "live");
  await page.getByTestId("stop").click();
  const act = page.getByTestId("activity").last();
  await expect(act).toHaveAttribute("data-state", "interrupted");
  // a stop within the first second reads "<1s", never "0s"
  await expect(act.getByTestId("activity-text")).toHaveText(/^Stopped after (<1s|[1-9]\d*s)$/);
});

test("a failed step shows red in the details; elapsed ticks each second", async ({ page }) => {
  await open(page);
  const ev = (event: string, extra: Record<string, unknown> = {}) => ({ event, bot: "kami", ...extra });
  await mock("mock.emit", {
    events: [
      ev("turn.start"),
      ev("tool.start", { tool_id: "f1", name: "read_file", detail: "gateway.log" }),
      ev("tool.end", { tool_id: "f1", name: "read_file", ok: true, ms: 10 }),
      ev("tool.start", { tool_id: "f2", name: "terminal", detail: "pnpm test auth" }),
      ev("tool.end", { tool_id: "f2", name: "terminal", ok: false, ms: 10 }),
    ],
  });
  const act = page.getByTestId("activity");
  await expect(act).toHaveAttribute("data-state", "live");
  const el = act.getByTestId("activity-elapsed");
  await expect(el).toHaveText("0s");
  await expect(el).toHaveText("1s", { timeout: 3000 });
  await expect(el).toHaveText("2s", { timeout: 3000 });
  await mock("mock.emit", { events: [ev("turn.end", { outcome: "done" })] });
  await expect(act).toHaveAttribute("data-state", "done");
  // a turn with a failed step says so: the amber "!", not the green check
  await expect(act.getByTestId("activity-text")).toHaveText(/^Worked for \d+s · 1 of 2 steps failed$/);
  await expect(act.getByTestId("activity-icon")).toHaveText("!");
  await act.getByTestId("activity-toggle").click();
  const failed = act.locator("[data-testid=activity-step][data-ok=false]");
  await expect(failed).toHaveCount(1);
  await expect(failed).toContainText("pnpm test auth");
  const [bad, good] = await Promise.all([
    failed.locator(".v").evaluate((e) => getComputedStyle(e).color),
    act.locator("[data-testid=activity-step][data-ok=true] .v").evaluate((e) => getComputedStyle(e).color),
  ]);
  expect(bad).toBe("rgb(240, 138, 138)"); // --danger (dark)
  expect(good).not.toBe(bad);
});

test("reduced motion: the line and its tip never slide or fade, and the face's ring stands still", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await open(page);
  const ev = (event: string, extra: Record<string, unknown> = {}) => ({ event, bot: "kami", ...extra });
  await mock("mock.emit", { events: [ev("turn.start"), ev("status", { text: "Looking into it…" })] });
  const act = page.getByTestId("activity");
  await expect(act.getByTestId("activity-now-text")).toHaveText("Looking into it…");
  await mock("mock.emit", { events: [ev("tool.start", { tool_id: "r1", name: "read_file", detail: "a.txt" })] });
  await expect(act.getByTestId("activity-now-text")).toHaveText("Reading a.txt");
  await expect(act.getByTestId("activity-text")).toHaveText("Working");
  expect(await act.getByTestId("activity-text").evaluate((e) => getComputedStyle(e).animationName)).toBe("none");
  expect(parseFloat(await act.getByTestId("activity-now").evaluate((e) => getComputedStyle(e).transitionDuration))).toBeLessThan(0.01);
  await expect(page.locator(".row-activity.live-line [data-testid=face-ring]")).toHaveCSS("animation-name", "none");
  await mock("mock.emit", { events: [ev("turn.end", { outcome: "done" })] });
  await expect(act).toHaveAttribute("data-state", "done");
});

test("hovering the face's ring or focusing the line shows what the bot does now; the ring is omher's violet", async ({ page }) => {
  await open(page);
  const ev = (event: string, extra: Record<string, unknown> = {}) => ({ event, bot: "kami", ...extra });
  await mock("mock.emit", {
    events: [ev("turn.start"), ev("tool.start", { tool_id: "h1", name: "terminal", detail: "pnpm test", label: "Running the tests" }), ev("skill", { name: "omh-frontend" })],
  });
  const live = page.locator("[data-testid=activity][data-state=live]");
  const tip = live.getByTestId("activity-now");
  await expect(live.getByTestId("activity-text")).toHaveText("Working");
  await expect(live).not.toContainText("pnpm test");
  await expect(tip).toBeHidden();
  // hover the face's ring: the tip names the step and the skill, above the line, never over it
  await page.locator(".row-activity.live-line > .ui-ring-w").hover();
  await expect(tip).toBeVisible();
  await expect(live.getByTestId("activity-now-text")).toHaveText("Running the tests");
  await expect(live.getByTestId("activity-skills")).toHaveText("Skills 1");
  const [tb, lb] = await Promise.all([tip.boundingBox(), live.getByTestId("activity-toggle").boundingBox()]);
  expect(tb!.y + tb!.height).toBeLessThanOrEqual(lb!.y + 0.5);
  // away, it hides; keyboard focus on the line shows it again
  await page.mouse.move(5, 5);
  await expect(tip).toBeHidden();
  await live.getByTestId("activity-toggle").focus();
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Tab");
  await expect(tip).toBeVisible();
  // a click still opens the steps
  await live.getByTestId("activity-toggle").click();
  await expect(live.getByTestId("activity-step")).toHaveCount(1);
  // the ring is the sidebar's running violet (--term-run: the wordmark lavender on dark), not the pink accent
  const [mid, run] = await page.evaluate(() => {
    const ring = document.querySelector(".row-activity.live-line .ui-ring")!;
    const probe = document.createElement("i");
    probe.style.color = getComputedStyle(ring).getPropertyValue("--ring2");
    document.body.appendChild(probe);
    const w = document.createElement("i");
    w.style.color = "var(--w1)";
    document.body.appendChild(w);
    return [getComputedStyle(probe).color, getComputedStyle(w).color];
  });
  expect(mid).toBe(run);
  expect(run).toBe("rgb(190, 121, 208)");
  await mock("mock.emit", { events: [ev("tool.end", { tool_id: "h1", name: "terminal", ok: true }), ev("turn.end", { outcome: "done" })] });
  await expect(live).toHaveCount(0);
});

test("a turn that ran no tool leaves no activity line", async ({ page }) => {
  await open(page);
  const tl = page.getByTestId("timeline");
  const before = await tl.getByTestId("activity").count();
  const ev = (event: string, extra: Record<string, unknown> = {}) => ({ event, bot: "kami", ...extra });
  await mock("mock.emit", {
    events: [ev("turn.start"), ev("status", { text: "Looking into it…" }), ev("message", { id: "nt-a", text: "Nothing to run: it is fine." }), ev("turn.end", { outcome: "done" })],
  });
  await expect(tl.getByTestId("bubble-bot").last()).toContainText("Nothing to run");
  await expect(page.getByTestId("stop")).toHaveCount(0);
  await page.waitForTimeout(300);
  await expect(tl.getByTestId("activity")).toHaveCount(before);
  await expect(tl).not.toContainText(/Worked for/);
  // a stopped turn with no tool still says it stopped
  await mock("mock.emit", { events: [ev("turn.start"), ev("status", { text: "Looking into it…" }), ev("turn.end", { outcome: "interrupted" })] });
  await expect(tl.getByTestId("activity").last()).toHaveAttribute("data-state", "interrupted");
});
