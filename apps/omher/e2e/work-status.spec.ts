// Work status at a glance: a finished turn leaves "✓ 4m 12s" on its sidebar row until that chat is opened (a red
// "! failed" when it failed; a thread row the same), a running turn with no news for 3 minutes reads "quiet 3m" with
// a still ring, and the "● N working · M quiet" line above Needs you opens the next working bot. The page's clock is
// held by the test, so minutes pass without waiting.
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "l1") res(msg);
    };
    ws.send(JSON.stringify({ id: "l1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}

const ev = (bot: string, event: string, extra: Record<string, unknown> = {}) => ({ event, bot, ...extra });
const emit = (...events: Record<string, unknown>[]) => mock("mock.emit", { events });

async function open(page: Page, clock = true) {
  if (clock) await page.clock.install();
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("bot-friren").getByTestId("bot-sub")).toContainText("updater");
  // kami's mock profile reports a running turn at start: settle it, so the counts below are friren's and default's
  await emit(ev("kami", "bot.status", { status: "online", running: false }));
}

test.beforeEach(async () => {
  await mock("mock.reset");
  await mock("mock.manual", { bot: "friren" });
  await mock("mock.manual", { bot: "default" });
});

test("a background turn's end leaves ✓ and its length on the row until that chat is opened", async ({ page }) => {
  await open(page);
  const row = page.getByTestId("bot-friren");
  await emit(ev("friren", "turn.start"), ev("friren", "tool.start", { tool_id: "t1", name: "read_file", detail: "notes.md" }));
  await expect(row.getByTestId("live-ring")).toBeVisible();
  await page.clock.fastForward(60_000);
  await emit(ev("friren", "tool.end", { tool_id: "t1", name: "read_file", ok: true, ms: 50 }));
  await page.clock.fastForward(192_000);
  await emit(ev("friren", "message", { id: "m1", text: "Read it." }), ev("friren", "turn.end", { outcome: "done" }));
  const done = row.getByTestId("bot-done");
  await expect(done).toHaveText("✓ 4m 12s");
  await expect(done).toHaveAttribute("data-outcome", "done");
  await expect(row.getByTestId("live-ring")).toHaveCount(0);
  // the preview stays the answer
  await expect(row.getByTestId("bot-sub")).toHaveText("Read it.");
  await row.click();
  await expect(row).toHaveAttribute("aria-current", "true");
  await expect(row.getByTestId("bot-done")).toHaveCount(0);
  // the time slot shows a time again
  await expect(row.getByTestId("bot-time")).not.toContainText("✓");
});

test("a failed turn reads as a red ! and failed; a quick reply leaves no mark", async ({ page }) => {
  await open(page);
  const row = page.getByTestId("bot-friren");
  await emit(ev("friren", "turn.start"));
  await page.clock.fastForward(20_000);
  await emit(ev("friren", "turn.end", { outcome: "error", error: "model unavailable" }));
  await expect(row.getByTestId("bot-done")).toContainText("failed");
  await expect(row.getByTestId("bot-done")).toHaveAttribute("data-outcome", "error");
  // a turn under 3 s with no steps clears the old mark and leaves none
  await emit(ev("friren", "turn.start"));
  await page.clock.fastForward(1_000);
  await emit(ev("friren", "message", { id: "m2", text: "ok" }), ev("friren", "turn.end", { outcome: "done" }));
  await expect(row.getByTestId("live-ring")).toHaveCount(0);
  await expect(row.getByTestId("bot-done")).toHaveCount(0);
});

test("no news for 3 minutes: quiet 3m, the ring stands still; a new event makes it busy again", async ({ page }) => {
  await open(page);
  const row = page.getByTestId("bot-friren");
  await emit(ev("friren", "turn.start"), ev("friren", "delta", { text: "Let me think" }));
  await expect(row.getByTestId("live-ring")).toBeVisible();
  await expect(row.getByTestId("bot-stalled")).toHaveCount(0);
  await page.clock.fastForward(181_000);
  await expect(row.getByTestId("bot-stalled")).toHaveText("quiet 3m");
  await expect(row.getByTestId("live-ring")).toHaveAttribute("data-still", "true");
  expect(await row.getByTestId("live-ring").evaluate((e) => getComputedStyle(e).animationName)).toBe("none");
  await expect(page.getByTestId("work-summary")).toHaveText("1 quiet");
  await emit(ev("friren", "delta", { text: " more" }));
  await expect(row.getByTestId("bot-stalled")).toHaveCount(0);
  await expect(row.getByTestId("live-ring")).not.toHaveAttribute("data-still", "true");
  await expect(page.getByTestId("work-summary")).toHaveText("1 working");
});

test("a running tool step is never quiet", async ({ page }) => {
  await open(page);
  const row = page.getByTestId("bot-friren");
  await emit(ev("friren", "turn.start"), ev("friren", "tool.start", { tool_id: "t1", name: "terminal", detail: "sleep 900" }));
  await page.clock.fastForward(400_000);
  await expect(row.getByTestId("bot-time")).toHaveText(/^6m \d\ds$/);
  await expect(row.getByTestId("bot-stalled")).toHaveCount(0);
});

test("the overview line counts working bots and opens the next one; hidden when none works", async ({ page }) => {
  await open(page);
  const sum = page.getByTestId("work-summary");
  await expect(sum).toHaveCount(0);
  await emit(ev("friren", "turn.start"));
  await expect(sum).toHaveText("1 working");
  await page.clock.fastForward(181_000);
  await emit(ev("default", "turn.start"));
  await expect(sum).toHaveText("1 working · 1 quiet");
  // on the BOTS header (it adds no height to the sidebar)
  const box = await sum.boundingBox();
  const bots = await page.getByTestId("side-bots").boundingBox();
  expect(box!.y).toBeGreaterThanOrEqual(bots!.y - 1);
  expect(box!.y + box!.height).toBeLessThan(bots!.y + 30);
  await sum.click();
  await expect(page.getByTestId("bot-friren")).toHaveAttribute("aria-current", "true");
  await sum.click();
  await expect(page.getByTestId("bot-default")).toHaveAttribute("aria-current", "true");
  await sum.click();
  await expect(page.getByTestId("bot-friren")).toHaveAttribute("aria-current", "true");
  await emit(ev("friren", "turn.end", { outcome: "done" }), ev("default", "turn.end", { outcome: "done" }));
  await expect(sum).toHaveCount(0);
  // the tray line follows (the mock host keeps what the shell would show)
  expect(await page.evaluate(() => (window as unknown as { __omherTray?: unknown }).__omherTray)).toEqual({ working: 0, needs: 0 });
});

test("a thread's turn that ends while another chat is open marks the thread row", async ({ page }) => {
  await open(page);
  await mock("mock.manual", { bot: "kami" });
  const { threads } = await mock("mock.threads", { bot: "kami", threads: [{ title: "Release notes", ago: 60 }] });
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  const id = (threads as string[])[0];
  const th = page.getByTestId(`thread-row-${id}`);
  await emit(ev("kami", "turn.start", { session: id }), ev("kami", "tool.start", { session: id, tool_id: "t1", name: "read_file", detail: "CHANGELOG.md" }));
  await page.clock.fastForward(5_000);
  await emit(ev("kami", "turn.end", { session: id, outcome: "done" }));
  await expect(th.getByTestId("thread-done")).toHaveText("✓ 5s");
  // the bot's main chat is open, not the thread: the mark stays; opening the thread clears it
  await th.getByTestId("thread-open").click();
  await expect(th.getByTestId("thread-done")).toHaveCount(0);
});

// NowLine: scrolled up during a turn, a bar at the top of the timeline says what the bot is doing; a click takes the
// view to the bottom and the bar goes; when the turn ends it reads "Done · …" for about 6 s, then goes.
const tl = (page: Page) => page.locator(".pane:visible").getByTestId("timeline");
const filler = (bot: string, extra: Record<string, unknown> = {}) =>
  Array.from({ length: 30 }, (_, i) => ev(bot, "message", { id: `fill-${i}`, text: `Note ${i + 1}: the retry layer keeps one budget per upstream and backs off with jitter.`, ...extra }));

async function nowLineRun(page: Page, bot: string, extra: Record<string, unknown> = {}) {
  await emit(...filler(bot, extra));
  await expect(tl(page).getByText("Note 30:")).toBeVisible();
  await emit(ev(bot, "turn.start", extra), ev(bot, "tool.start", { ...extra, tool_id: "t1", name: "read_file", detail: "notes.md" }));
  const line = tl(page).getByTestId("now-line");
  // at the bottom the live line is in view: no bar
  await expect(tl(page).getByTestId("activity").last()).toBeVisible();
  await expect(line).toHaveCount(0);
  // scrolled up: the bar shows the step
  await tl(page).evaluate((el) => (el.scrollTop = 200));
  await expect(line).toBeVisible();
  await expect(line).toHaveAttribute("data-state", "live");
  await expect(line.getByTestId("now-line-text")).toHaveText("Reading");
  // it hangs at the top of the column and takes no room
  const [lb, tb] = [(await line.boundingBox())!, (await tl(page).boundingBox())!];
  expect(Math.abs(lb.y - tb.y)).toBeLessThan(4);
  // a click: to the bottom, the bar goes
  await line.click();
  await expect.poll(() => tl(page).evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight)).toBeLessThan(40);
  await expect(line).toHaveCount(0);
  // scrolled up again when the turn ends: "Done · 12s" for about 6 s, then gone
  await tl(page).evaluate((el) => (el.scrollTop = 0));
  await expect(line).toBeVisible();
  await page.clock.fastForward(12_000);
  await emit(ev(bot, "tool.end", { ...extra, tool_id: "t1", name: "read_file", ok: true, ms: 50 }), ev(bot, "message", { ...extra, id: "ans", text: "Read it." }), ev(bot, "turn.end", { ...extra, outcome: "done" }));
  await expect(line).toHaveAttribute("data-state", "done");
  await expect(line.getByTestId("now-line-text")).toHaveText(/^Done · 1\ds$/);
  await page.clock.fastForward(3_000);
  await expect(line).toBeVisible();
  await page.clock.fastForward(4_000);
  await expect(line).toHaveCount(0);
}

test("NowLine: scrolled up during a turn in the bot's chat it shows the step; a click goes to the bottom; Done for a moment", async ({ page }) => {
  await open(page);
  await mock("mock.manual", { bot: "kami" });
  await nowLineRun(page, "kami");
});

test("NowLine: a finished response with two failed steps has a count and no success check", async ({ page }) => {
  await open(page);
  await mock("mock.manual", { bot: "kami" });
  await emit(
    ev("kami", "turn.start"),
    ev("kami", "tool.start", { tool_id: "t1", name: "terminal", detail: "pnpm build" }),
    ev("kami", "tool.end", { tool_id: "t1", name: "terminal", ok: false, ms: 10 }),
    ev("kami", "tool.start", { tool_id: "t2", name: "terminal", detail: "pnpm test" }),
    ev("kami", "tool.end", { tool_id: "t2", name: "terminal", ok: false, ms: 10 }),
    ev("kami", "turn.end", { outcome: "done" }),
  );
  const line = tl(page).getByTestId("now-line");
  await expect(line.getByTestId("now-line-text")).toHaveText("Response ended · 2 steps failed");
  await expect(line.locator(".now-ic.warn")).toHaveText("!");
  await expect(line.locator(".now-ic.ok")).toHaveCount(0);
});

test("NowLine: the same in a thread chat", async ({ page }) => {
  await open(page);
  await mock("mock.manual", { bot: "kami" });
  const { threads } = await mock("mock.threads", { bot: "kami", threads: [{ title: "Release notes", ago: 60 }] });
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  const id = (threads as string[])[0];
  await page.getByTestId(`thread-row-${id}`).getByTestId("thread-open").click();
  await expect(page.getByTestId("thread-chat")).toBeVisible();
  await nowLineRun(page, "kami", { session: id });
});

test("NowLine and the pinned own message both show: stacked, never on top of each other", async ({ page }) => {
  await open(page);
  await mock("mock.manual", { bot: "kami" });
  await page.getByTestId("composer").fill("Walk me through the retry design");
  await page.getByTestId("composer").press("Enter");
  await emit(ev("kami", "turn.start"), ev("kami", "tool.start", { tool_id: "t1", name: "read_file", detail: "retry.md" }), ...filler("kami"));
  await expect(tl(page).getByText("Note 30:")).toBeVisible();
  // reading the notes below the question: the question is pinned and the live line is out of view
  await tl(page).evaluate((el) => (el.scrollTop = el.scrollHeight / 2));
  const [line, pin] = [tl(page).getByTestId("now-line"), page.getByTestId("pinned-own")];
  await expect(line).toBeVisible();
  await expect(pin).toBeVisible();
  const [lb, pb] = [(await line.boundingBox())!, (await pin.locator(".tl-pin-t").boundingBox())!];
  expect(pb.y).toBeGreaterThanOrEqual(lb.y + lb.height);
  // and the own-message arrows sit below the bar too
  const nb = (await page.getByTestId("own-prev").boundingBox())!;
  expect(nb.y).toBeGreaterThanOrEqual(lb.y + lb.height);
});

test("an unseen done mark runs no ticking timer and lapses by itself after 30 minutes", async ({ page }) => {
  // count the intervals the page keeps running (the row's old slow tick was a 60 s interval); the counter wraps the
  // held clock's timers, so the clock goes in first
  await page.clock.install();
  await page.addInitScript(() => {
    const ids = new Map<number, number>();
    (window as any).__intervals = ids;
    const start = window.setInterval.bind(window);
    const clear = window.clearInterval.bind(window);
    window.setInterval = ((f: TimerHandler, ms?: number, ...args: unknown[]) => {
      const id = start(f, ms, ...args);
      ids.set(id, ms ?? 0);
      return id;
    }) as typeof window.setInterval;
    window.clearInterval = ((id?: number) => {
      if (id !== undefined) ids.delete(id);
      clear(id);
    }) as typeof window.clearInterval;
  });
  await open(page, false);
  const slow = () => page.evaluate(() => [...(window as any).__intervals.values()].filter((ms: number) => ms === 60_000).length);
  const row = page.getByTestId("bot-friren");
  const before = await slow();
  await emit(ev("friren", "turn.start"), ev("friren", "tool.start", { tool_id: "t1", name: "read_file", detail: "notes.md" }));
  await expect(row.getByTestId("live-ring")).toBeVisible();
  await page.clock.fastForward(5_000);
  await emit(ev("friren", "turn.end", { outcome: "done" }));
  await expect(row.getByTestId("bot-done")).toHaveCount(1);
  expect(await slow()).toBe(before);
  // 30 minutes later the mark is gone without opening the chat, and no timer was left behind
  await page.clock.fastForward(30 * 60_000 + 1_000);
  await expect(row.getByTestId("bot-done")).toHaveCount(0);
  await expect(row.getByTestId("bot-time")).toBeVisible();
  expect(await slow()).toBe(before);
});

test("a running row counts to the second: 38s, 6m 05s, 1h 02m 09s (bot row and thread row)", async ({ page }) => {
  await open(page);
  const { threads } = await mock("mock.threads", { bot: "kami", threads: [{ title: "Release notes", ago: 60 }] });
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  const id = (threads as string[])[0];
  const time = page.getByTestId("bot-friren").getByTestId("bot-time");
  const sub = page.getByTestId(`thread-row-${id}`).getByTestId("thread-sub");
  // a long tool keeps both turns busy (never quiet)
  await emit(
    ev("friren", "turn.start"), ev("friren", "tool.start", { tool_id: "t1", name: "terminal", detail: "sleep 4000" }),
    ev("kami", "turn.start", { session: id }), ev("kami", "tool.start", { session: id, tool_id: "t2", name: "terminal", detail: "sleep 4000" }),
  );
  await expect(time).toHaveText(/^0s$|^1s$/);
  const s0 = Number((await time.textContent())!.replace("s", ""));
  const pad = (n: number) => String(n).padStart(2, "0");
  await page.clock.runFor(38_000);
  await expect(time).toHaveText(`${s0 + 38}s`);
  await page.clock.fastForward(365_000 - 38_000);
  await expect(time).toHaveText(`6m ${pad(s0 + 5)}s`);
  await expect(sub).toContainText(/ · 6m \d\ds/);
  // one second later it moved (the old slot stayed "6m" for the whole minute)
  await page.clock.runFor(1_000);
  await expect(time).toHaveText(`6m ${pad(s0 + 6)}s`);
  await page.clock.fastForward(3_729_000 - 366_000);
  await expect(time).toHaveText(`1h 02m ${pad(s0 + 9)}s`);
});

test("NowLine's live mark is the sidebar's ring: 0.9-1.2 s a turn, still under reduced motion", async ({ page }) => {
  await open(page);
  await mock("mock.manual", { bot: "kami" });
  await emit(...filler("kami"));
  await expect(tl(page).getByText("Note 30:")).toBeVisible();
  await emit(ev("kami", "turn.start"), ev("kami", "tool.start", { tool_id: "t1", name: "read_file", detail: "notes.md" }));
  await expect(tl(page).getByTestId("activity").last()).toBeVisible();
  await tl(page).evaluate((el) => (el.scrollTop = 200));
  const line = tl(page).getByTestId("now-line");
  await expect(line).toHaveAttribute("data-state", "live");
  // the one rotating element inside the bar, by its computed animation (never measured by its box: it spins)
  const motion = () =>
    line.evaluate((bar) => {
      const spinning = [...bar.querySelectorAll("*")].map((e) => getComputedStyle(e)).filter((cs) => cs.animationName !== "none");
      return spinning.map((cs) => ({ name: cs.animationName, s: parseFloat(cs.animationDuration) }));
    });
  const turning = await motion();
  expect(turning).toHaveLength(1);
  expect(turning[0]!.s).toBeGreaterThanOrEqual(0.9);
  expect(turning[0]!.s).toBeLessThanOrEqual(1.2);
  await expect(line.getByTestId("now-line-ring")).toBeVisible();
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect.poll(motion).toEqual([]);
  await expect(line.getByTestId("now-line-ring")).toBeVisible();
});

test("NowLine during an open approval: the static waiting dot, never the working ring", async ({ page }) => {
  await open(page);
  await mock("mock.manual", { bot: "kami" });
  await emit(...filler("kami"));
  await expect(tl(page).getByText("Note 30:")).toBeVisible();
  await emit(ev("kami", "turn.start"), ev("kami", "approval.request", { request_id: "ap-n", title: "Run shell command", command: "ls", choices: ["once", "deny"] }));
  await expect(tl(page).getByTestId("card-approval")).toBeVisible();
  await expect(tl(page).getByTestId("activity-waiting")).toHaveCount(0);
  await tl(page).evaluate((el) => (el.scrollTop = 0));
  const line = tl(page).getByTestId("now-line");
  await expect(line).toBeVisible();
  await expect(line).toHaveAttribute("data-waiting", "true");
  await expect(line.getByTestId("now-line-waiting")).toBeVisible();
  await expect(line.locator(".ui-ring, .ui-spin, [role=status]")).toHaveCount(0);
});

for (const theme of ["dark", "light"] as const) {
  test(`the done mark's ✓ reads at 4.5:1 or more on the sidebar (${theme})`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: theme });
    await open(page);
    await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
    const row = page.getByTestId("bot-friren");
    await emit(ev("friren", "turn.start"), ev("friren", "tool.start", { tool_id: "t1", name: "read_file", detail: "notes.md" }));
    await page.clock.fastForward(5_000);
    await emit(ev("friren", "turn.end", { outcome: "done" }));
    const done = row.getByTestId("bot-done");
    await expect(done).toBeVisible();
    // WCAG contrast of the label's colour on the first opaque background behind it
    const ratio = await done.evaluate((el) => {
      const lum = (c: string) => {
        const [r, g, b] = c.match(/[\d.]+/g)!.slice(0, 3).map((v) => {
          const x = Number(v) / 255;
          return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4;
        });
        return 0.2126 * r + 0.7152 * g + 0.0722 * b;
      };
      let bg = "rgb(255, 255, 255)";
      for (let e: Element | null = el; e; e = e.parentElement) {
        const c = getComputedStyle(e).backgroundColor;
        if (c && c !== "transparent" && !/rgba\(.*,\s*0\)$/.test(c)) { bg = c; break; }
      }
      const [a, b] = [lum(getComputedStyle(el).color), lum(bg)];
      return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    });
    expect(ratio).toBeGreaterThanOrEqual(4.5);
  });
}
