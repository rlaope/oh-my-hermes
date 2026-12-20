// A message typed in a bot's main chat while the bot answers is steered into the running answer at once (chat.steer,
// no interrupt), messenger style: a plain sent bubble at the bottom with its read mark, the live dots under it.
// Where Hermes refuses the steer (mock.steerMode reject) it waits in omher as a muted bubble with no buttons and no
// text line, and goes out after the turn, in order.
// Shots (dark/light, en/ko, 900x600): OMHER_SHOTS=<dir>.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS || "";

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  // the mock also broadcasts events to this socket: wait for the reply to this request
  const out = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "x1") res(msg);
    };
    ws.send(JSON.stringify({ id: "x1", op, ...params }));
  });
  ws.close();
  return out.result;
}
const calls = async (op: string) => ((await mock("mock.calls")).calls as { op: string; params: any }[]).filter((c) => c.op === op);
const sent = async () => (await calls("chat.send")).map((c) => c.params.text as string);

test.beforeEach(async () => {
  await mock("mock.reset");
  await mock("mock.manual", { bot: "kami" });
});

/** kami's chat with a turn running (the mock runs no script: the test ends it). */
async function running(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible();
  await say(page, "Refactor the gateway retry code");
  await expect(page.getByTestId("stop")).toBeVisible();
}
async function say(page: Page, text: string) {
  await page.getByTestId("composer").fill(text);
  await page.getByTestId("composer").press("Enter");
}
const held = (page: Page, text: string) => page.locator("[data-testid=bubble-user][data-held]", { hasText: text });
const endTurn = (outcome = "done") => mock("mock.endTurn", { bot: "kami", outcome });
/** Hermes refuses steers: what is typed mid-answer waits (the fallback). */
const refuse = () => mock("mock.steerMode", { bot: "kami", mode: "reject" });
const accept = () => mock("mock.steerMode", { bot: "kami", mode: "accept" });

test("default: typed mid-answer it is steered at once (no interrupt), a plain sent bubble at the bottom with Read, the dots under it", async ({ page }) => {
  await running(page);
  expect(await page.evaluate(() => localStorage.getItem("omher.busySend"))).toBeNull();
  await say(page, "keep the old timeout too");
  await expect.poll(async () => (await calls("chat.steer")).map((c) => c.params)).toEqual([{ bot: "kami", text: "keep the old timeout too" }]);
  const row = page.locator("[data-testid=bubble-user]", { hasText: "keep the old timeout too" });
  await expect(row).toHaveAttribute("data-steered", "true");
  await expect(row.getByTestId("bubble-read")).toHaveText(/^Read · \d\d:\d\d$/);
  // no buttons, no waiting / steering / sent line
  await expect(row.getByTestId("queue-acts")).toHaveCount(0);
  await expect(row.locator(".msg-wait")).toHaveCount(0);
  await expect(page.locator("[data-testid=bubble-user][data-held]")).toHaveCount(0);
  // only the last bubble carries Read, beside its bottom-left corner (outside the bubble, on its bottom edge)
  await expect(page.getByTestId("bubble-read")).toHaveCount(1);
  const [r, b] = await Promise.all([row.getByTestId("bubble-read").boundingBox(), row.locator(".b").boundingBox()]);
  expect(r!.x + r!.width).toBeLessThanOrEqual(b!.x);
  expect(Math.abs(r!.y + r!.height - (b!.y + b!.height))).toBeLessThanOrEqual(4);
  // send order: it is the last row of the person's, and the typing dots sit under it
  const [bub, dots] = await Promise.all([row.boundingBox(), page.getByTestId("typing").boundingBox()]);
  expect(dots!.y).toBeGreaterThan(bub!.y + bub!.height - 1);
  await endTurn();
  await page.waitForTimeout(400);
  expect(await sent()).toEqual(["Refactor the gateway retry code"]);
  expect((await calls("chat.interrupt")).length).toBe(0);
});

test("there is no setting for it: Settings › General has no While it answers choice", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("nav-settings").click();
  await expect(page.getByTestId("set-disk-warn")).toBeVisible();
  await expect(page.getByTestId("busy-send-seg")).toHaveCount(0);
});

test("steer refused: it waits with queue actions and no text line under it, then goes out after the turn", async ({ page }) => {
  await refuse();
  await running(page);
  await say(page, "and add a test for it");
  const b = held(page, "and add a test for it");
  await expect(b).toBeVisible();
  await expect(b.getByTestId("queue-acts")).toBeVisible();
  await expect(b.getByTestId("queue-send")).toBeVisible();
  await expect(b.getByTestId("queue-edit")).toBeVisible();
  await expect(b.getByTestId("queue-drop")).toBeVisible();
  await expect(b.getByTestId("queue-mark")).toHaveCount(0);
  await expect(b.locator(".msg-wait")).toHaveCount(0);
  await expect(b.getByTestId("bubble-read")).toHaveCount(0);
  // a waiting bubble is muted
  expect(Number(await b.locator(".b").evaluate((el) => getComputedStyle(el).opacity))).toBeLessThan(1);
  expect(await sent()).toEqual(["Refactor the gateway retry code"]);
  await endTurn();
  await expect.poll(sent).toEqual(["Refactor the gateway retry code", "and add a test for it"]);
  await expect(held(page, "and add a test for it")).toHaveCount(0);
});

test("Ctrl+Enter while running queues without steering; FIFO, edit, delete, send-now, and idle Ctrl+Enter work", async ({ page }) => {
  // Idle: Ctrl+Enter sends normally.
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("composer").fill("Refactor the gateway retry code");
  await page.getByTestId("composer").press("Control+Enter");
  await expect(page.getByTestId("stop")).toBeVisible();
  expect(await sent()).toEqual(["Refactor the gateway retry code"]);

  // While running: Ctrl+Enter queues plain text instead of calling chat.steer.
  await page.getByTestId("composer").fill("parked follow-up");
  await page.getByTestId("composer").press("Control+Enter");
  const q1 = held(page, "parked follow-up");
  await expect(q1).toBeVisible();
  await expect(q1.getByTestId("bubble-clock")).toBeVisible();
  await expect(q1.getByTestId("bubble-read")).toHaveCount(0);
  await expect(q1.getByTestId("queue-acts")).toBeVisible();
  expect((await calls("chat.steer")).length).toBe(0);

  // FIFO: a plain Enter behind a queued row waits behind it and does not jump ahead.
  await say(page, "behind parked");
  const q2 = held(page, "behind parked");
  await expect(q2).toBeVisible();
  expect((await calls("chat.steer")).length).toBe(0);

  // Edit pulls the queued text back into the composer and drops the queued bubble.
  await q2.getByTestId("queue-edit").click();
  await expect(q2).toHaveCount(0);
  await expect(page.getByTestId("composer")).toHaveValue("behind parked");

  // Re-queue via Ctrl+Enter, then delete it.
  await page.getByTestId("composer").press("Control+Enter");
  await expect(held(page, "behind parked")).toBeVisible();
  await held(page, "behind parked").getByTestId("queue-drop").click();
  await expect(held(page, "behind parked")).toHaveCount(0);

  // Slash command queued with Ctrl+Enter stays waiting and never steers even on Send now.
  await page.getByTestId("composer").fill("/compress");
  await page.getByTestId("composer").press("Control+Enter");
  const qSlash = held(page, "/compress");
  await expect(qSlash).toBeVisible();
  await qSlash.getByTestId("queue-send").click();
  expect((await calls("chat.steer")).length).toBe(0);

  // Send now on a plain-text queued row steers it into the running turn.
  await q1.getByTestId("queue-send").click();
  await expect.poll(async () => (await calls("chat.steer")).map((c) => c.params)).toEqual([{ bot: "kami", text: "parked follow-up" }]);
  await expect(held(page, "parked follow-up")).toHaveCount(0);

  // After turn.end, the remaining queued slash command goes out with queued: true.
  await endTurn();
  await expect.poll(async () => (await calls("chat.send")).map((c) => c.params)).toEqual([
    { bot: "kami", text: "Refactor the gateway retry code" },
    { bot: "kami", text: "/compress", queued: true },
  ]);
});

test("auto-send: untouched messages go out after the turn ends, one per turn, in order", async ({ page }) => {
  await refuse();
  await running(page);
  await say(page, "first after");
  await say(page, "second after");
  await expect(page.locator("[data-testid=bubble-user][data-held]")).toHaveCount(2);
  await endTurn();
  await expect.poll(sent).toEqual(["Refactor the gateway retry code", "first after"]);
  await expect(held(page, "first after")).toHaveCount(0);
  await expect(held(page, "second after")).toBeVisible();
  await page.waitForTimeout(300);
  expect(await sent()).toHaveLength(2); // the second waits for the first's turn
  await endTurn();
  await expect.poll(sent).toEqual(["Refactor the gateway retry code", "first after", "second after"]);
  await expect(page.locator("[data-testid=bubble-user][data-held]")).toHaveCount(0);
});

test("refused at once: it waits and goes out after the turn; one behind a waiting message is not steered ahead of it", async ({ page }) => {
  await refuse();
  await running(page);
  // refused: it waits and goes out after the turn
  await say(page, "first, steered for me");
  await expect.poll(async () => (await calls("chat.steer")).map((c) => c.params.text)).toEqual(["first, steered for me"]);
  await expect(held(page, "first, steered for me")).toBeVisible();
  // a second message never goes ahead of the one already waiting
  await say(page, "second waits its turn");
  await expect(held(page, "second waits its turn")).toBeVisible();
  await page.waitForTimeout(300);
  expect((await calls("chat.steer")).length).toBe(1);
  await endTurn();
  await expect.poll(sent).toEqual(["Refactor the gateway retry code", "first, steered for me"]);
  await endTurn();
  await expect.poll(sent).toEqual(["Refactor the gateway retry code", "first, steered for me", "second waits its turn"]);
  expect((await calls("chat.interrupt")).length).toBe(0);
});

test("Stop keeps the waiting messages; they go out after the stopped turn", async ({ page }) => {
  await refuse();
  await running(page);
  await say(page, "still wanted");
  await page.getByTestId("composer").fill("");
  await page.getByTestId("stop").click();
  await expect.poll(sent).toEqual(["Refactor the gateway retry code", "still wanted"]);
  expect((await calls("chat.interrupt")).length).toBe(1);
});

test("read receipt: the last message the bot has says Read; a held one does not until it goes out", async ({ page }) => {
  await refuse();
  await running(page);
  const first = page.locator("[data-testid=bubble-user]", { hasText: "Refactor the gateway retry code" });
  await expect(first.getByTestId("bubble-read")).toHaveText(/^Read · \d\d:\d\d$/);
  // only the last message the bot has carries it: earlier ones do not
  await expect(page.locator("[data-testid=bubble-user]:not([data-steered]) [data-testid=bubble-read]")).toHaveCount(1);
  await say(page, "then write the notes");
  await expect(held(page, "then write the notes").getByTestId("bubble-read")).toHaveCount(0);
  await expect(first.getByTestId("bubble-read")).toBeVisible();
  await endTurn();
  const sentLater = page.locator("[data-testid=bubble-user]", { hasText: "then write the notes" });
  await expect(sentLater.getByTestId("bubble-read")).toBeVisible();
  await expect(first.getByTestId("bubble-read")).toHaveCount(0);
});

test("steer reply: the bot's first words after it took the steer show under it, one line, the rest stays hidden", async ({ page }) => {
  await running(page);
  await say(page, "keep the old timeout");
  const row = page.locator("[data-testid=bubble-user][data-steered]", { hasText: "keep the old timeout" });
  await expect(row.getByTestId("bubble-read")).toBeVisible();
  await expect(row.getByTestId("bubble-steer-reply")).toHaveCount(0);
  const ev = (event: string, extra: Record<string, unknown> = {}) => ({ event, bot: "kami", ...extra });
  await mock("mock.emit", { events: [
    ev("tool.start", { tool_id: "sr1", name: "terminal", detail: "ls" }),
    ev("tool.end", { tool_id: "sr1", name: "terminal", ok: true }),
    ev("delta", { text: "Got it, keeping the old timeout as it is.\nRe-running the tests now." }),
    ev("tool.start", { tool_id: "sr2", name: "terminal", detail: "pnpm test" }),
  ] });
  await expect(row.getByTestId("bubble-steer-reply")).toHaveText("↳Got it, keeping the old timeout as it is.");
  await expect(page.getByText("Re-running the tests now.")).toHaveCount(0);
  // one line under the bubble, inside its width
  const [r, b] = await Promise.all([row.getByTestId("bubble-steer-reply").boundingBox(), row.locator(".b").boundingBox()]);
  expect(r!.height).toBeLessThan(20);
  expect(r!.x + r!.width).toBeLessThanOrEqual(b!.x + b!.width + 1);
});

test("live line: names the action without arguments, with the full path available on hover", async ({ page }) => {
  await running(page);
  // a shell line never shows on the live line: it names the work, the command stays in the details
  const cmd = "cd /Users/you/work/api-server && pnpm -s exec vitest run src/state/store.test.ts --reporter verbose";
  await mock("mock.emit", { events: [{ event: "tool.start", bot: "kami", tool_id: "ll0", name: "terminal", detail: cmd }] });
  const line = page.locator("[data-testid=activity][data-state=live]");
  const text = line.getByTestId("activity-now-text");
  await expect(text).toHaveText("Running a command");
  await expect(line.getByTestId("activity-text")).toHaveText("Running a command");
  await expect(line).not.toContainText(cmd);
  const long = "/Users/you/work/api-server/src/state/store.test.ts.snapshots/reporter-verbose.txt";
  await mock("mock.emit", { events: [
    { event: "tool.end", bot: "kami", tool_id: "ll0", name: "terminal", ok: true, ms: 5 },
    { event: "tool.start", bot: "kami", tool_id: "ll1", name: "read_file", detail: long },
  ] });
  // the tip carries the whole path (cut by an ellipsis on screen); the line never grows with it
  await expect(text).toHaveText(`Reading ${long}`);
  await expect(line.getByTestId("activity-text")).toHaveText("Reading");
  await expect(line.getByTestId("activity-toggle")).not.toContainText(long);
  await line.getByTestId("activity-toggle").hover();
  await expect(text).toBeVisible();
  const [h, tl] = await Promise.all([line.getByTestId("activity-toggle").boundingBox(), page.getByTestId("timeline").boundingBox()]);
  expect(h!.width).toBeLessThanOrEqual(Math.min(0.4 * tl!.width, 340) + 1);
  // no typing dots beside it, and it carries the one ringed face
  await expect(page.getByTestId("typing")).toHaveCount(0);
  await expect(line.getByTestId("face-ring")).toHaveCount(0); // the face sits in the row's face column, beside the line
  await expect(page.locator(".row-activity.live-line [data-testid=face-ring]")).toHaveCount(1);
});

test("shots: a waiting bubble, dark/light, en/ko, 900x600", async ({ page }) => {
  test.skip(!SHOTS, "OMHER_SHOTS not set");
  mkdirSync(SHOTS, { recursive: true });
  await page.setViewportSize({ width: 900, height: 600 });
  for (const lang of ["en", "ko"] as const) {
    for (const theme of ["dark", "light"] as const) {
      await mock("mock.reset");
      await mock("mock.manual", { bot: "kami" });
      await page.addInitScript(([t, l]) => {
        localStorage.setItem("omher.theme", t);
        localStorage.setItem("omher.lang", l);
      }, [theme, lang]);
      await running(page);
      const steer = lang === "ko" ? "기존 타임아웃 값은 그대로 둬" : "keep the old timeout as it is";
      await say(page, steer);
      await expect(page.getByTestId("bubble-read")).toBeVisible();
      await refuse();
      await say(page, lang === "ko" ? "끝나면 테스트도 돌려줘" : "run the tests when you are done");
      await say(page, lang === "ko" ? "그리고 PR 설명도 써줘" : "and write the PR description");
      await expect(page.locator("[data-testid=bubble-user][data-held]")).toHaveCount(2);
      // contrast of a waiting bubble's text and of its Waiting line, as drawn (opacity included)
      console.log(lang, theme, JSON.stringify(await page.evaluate(() => {
        const rgb = (c: string) => (c.match(/[\d.]+/g) ?? []).map(Number);
        const lum = ([r, g, b]: number[]) => {
          const f = (v: number) => ((v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
          return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
        };
        const mix = (fg: number[], bg: number[], a: number) => fg.slice(0, 3).map((v, i) => v * a + bg[i] * (1 - a));
        const ratio = (x: number[], y: number[]) => { const [l1, l2] = [lum(x), lum(y)].sort((p, q) => q - p); return +((l1 + 0.05) / (l2 + 0.05)).toFixed(2); };
        const page = rgb(getComputedStyle(document.querySelector(".thread")!).backgroundColor);
        const bg0 = page.length >= 3 && (page[3] ?? 1) > 0 ? page : rgb(getComputedStyle(document.body).backgroundColor);
        const b = document.querySelector("[data-held] .b") as HTMLElement;
        const cs = getComputedStyle(b);
        const op = Number(cs.opacity);
        const bub = rgb(cs.backgroundColor);
        const bubOn = mix(bub, bg0, (bub[3] ?? 1));
        const drawnBg = mix(bubOn, bg0, op);
        const drawnFg = mix(mix(rgb(cs.color), bubOn, 1), bg0, op);
        return { text: ratio(drawnFg, drawnBg) };
      })));
      await page.screenshot({ path: join(SHOTS, `steer-queue-${lang}-${theme}.png`), animations: "disabled" });
    }
  }
});

// Shots for the read receipt, the steer reply and the live line with the dots under it (ko, dark/light, 1280x820,
// Retina): STEER_ACK_SHOTS=<dir>.
test.describe("steer ack shots", () => {
  test.use({ deviceScaleFactor: 2 });
  for (const theme of ["dark", "light"] as const) {
    test(`shot steer-ack-ko-${theme}`, async ({ page }) => {
      const dir = process.env.STEER_ACK_SHOTS || "";
      test.skip(!dir, "STEER_ACK_SHOTS not set");
      mkdirSync(dir, { recursive: true });
      await page.setViewportSize({ width: 1280, height: 820 });
      await page.addInitScript(([t]) => {
        localStorage.setItem("omher.theme", t);
        localStorage.setItem("omher.lang", "ko");
      }, [theme]);
      await page.goto("/");
      await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
      await expect(page.getByTestId("bubble-user").first()).toBeVisible();
      await say(page, "게이트웨이 재시도 코드 리팩터링해줘");
      await expect(page.getByTestId("stop")).toBeVisible();
      await say(page, "기존 타임아웃 값은 그대로 둬");
      const ev = (event: string, extra: Record<string, unknown> = {}) => ({ event, bot: "kami", ...extra });
      await mock("mock.emit", { events: [
        ev("tool.start", { tool_id: "sh1", name: "read_file", detail: "gateway/retry.py" }),
        ev("tool.end", { tool_id: "sh1", name: "read_file", ok: true }),
        ev("delta", { text: "알겠어요, 타임아웃 값은 그대로 두고 재시도 횟수만 정리할게요.\n" }),
        ev("tool.start", { tool_id: "sh2", name: "terminal", detail: "cd /Users/you/work/api-server && pnpm -s exec vitest run src/gateway/retry.test.ts --reporter verbose" }),
      ] });
      const row = page.locator("[data-testid=bubble-user][data-steered]");
      await expect(row.getByTestId("bubble-steer-reply")).toBeVisible();
      await expect(page.getByTestId("typing")).toBeVisible();
      await page.mouse.move(700, 120);
      await page.waitForTimeout(400);
      await page.evaluate(() => {
        for (const a of document.getAnimations()) {
          const name = (a as CSSAnimation).animationName ?? "";
          a.pause();
          if (name === "ui-typing-hop") a.currentTime = 300;
        }
      });
      await page.screenshot({ path: join(dir, `steer-ack-ko-${theme}.png`) });
    });
  }
});
