// The sidebar's thread rows across a reload (thread-list-reload.md P0-1, P0-2, P1-4, P1-5), against the mock bridge
// with thread.list slowed or failing (mock.threadList):
// 1. a slow thread.list: the rows saved from the last listing show within 500 ms of the bot row, before it answers;
// 2. a failing thread.list: the rows stay, it is asked again twice, then one quiet line with Retry (and no more asks);
//    Retry reads the list again and the line goes;
// 3. the thread open before the reload opens again, before thread.list answers;
// 4. a saved divider share of 0.164 still shows the open bot's row and its first three threads; the chevron names the
//    rest ("1 more").
// Shots: OMHER_SHOTS=<dir> -> tl-{cache,failed,retried,thread,split}.png (dark)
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
const kamiLists = async () => ((await mock("mock.calls")).calls as { op: string; params: { bot?: string } }[]).filter((c) => c.op === "thread.list" && c.params.bot === "kami").length;

async function shot(page: Page, name: string) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  await page.waitForTimeout(200);
  await page.screenshot({ path: join(SHOTS, `tl-${name}.png`), caret: "initial" });
}

const SEED = [
  { title: "릴리스 노트 초안 정리", ago: 4 * 3600, messages: [["user", "릴리스 노트 초안 정리해줘"], ["assistant", "초안을 docs/RELEASE.md에 올렸어요."]] },
  { title: "Nightly 빌드 실패 원인", ago: 3 * 3600 },
  { title: "Slack 알림 문구 다듬기", ago: 2 * 3600 },
  { title: "OG 대시보드 502 원인 찾기", ago: 60 },
];

/** Kami with the seeded threads, read once (so their rows are saved), newest first. */
async function seeded(page: Page): Promise<string[]> {
  await page.addInitScript(() => localStorage.setItem("omher.theme", "dark"));
  const { threads } = await mock("mock.threads", { bot: "kami", threads: SEED });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  const ids = [...(threads as string[])].reverse();
  for (const id of ids) await expect(page.getByTestId(`thread-row-${id}`)).toBeVisible();
  // the saved list is written a moment after it changes
  await expect.poll(() => page.evaluate(() => JSON.parse(localStorage.getItem("omher.threadList") ?? "{}").bots?.kami?.length ?? 0)).toBe(ids.length);
  return ids;
}

test.beforeEach(async () => {
  await mock("mock.reset");
});
test.afterEach(async () => {
  await mock("mock.threadList", {});
});

test("a slow thread.list: the saved rows show within 500 ms, before it answers", async ({ page }) => {
  const ids = await seeded(page);
  await mock("mock.threadList", { delay_ms: 4_000, bot: "kami" });
  const before = await kamiLists();
  await page.reload({ waitUntil: "commit" });
  await page.getByTestId("bot-kami").waitFor();
  const t0 = Date.now();
  await expect(page.getByTestId(`thread-row-${ids[0]}`)).toBeVisible({ timeout: 500 });
  expect(Date.now() - t0).toBeLessThan(500);
  await expect(page.getByTestId("threads-kami").locator(".th-row:not(.th-more)")).toHaveCount(ids.length);
  // asked, not answered yet: no failed line, no spinner, the same rows
  expect(await kamiLists()).toBe(before + 1);
  await expect(page.getByTestId("threads-failed-kami")).toHaveCount(0);
  await shot(page, "cache");
  // the answer comes and the rows stay
  await page.waitForTimeout(4_200);
  for (const id of ids) await expect(page.getByTestId(`thread-row-${id}`)).toBeVisible();
});

test("a failing thread.list keeps the rows, retries twice, then one line whose Retry reads it again", async ({ page }) => {
  const ids = await seeded(page);
  await mock("mock.threadList", { fails: -1, bot: "kami" });
  const before = await kamiLists();
  await page.reload();
  await expect(page.getByTestId(`thread-row-${ids[0]}`)).toBeVisible();
  const line = page.getByTestId("threads-failed-kami");
  await expect(line).toBeVisible({ timeout: 8_000 });
  await expect(line).toContainText(/Couldn't load threads|스레드를 읽지 못했어요/);
  // only the bot whose list failed gets the line
  await expect(page.locator('[data-testid^="threads-failed-"]')).toHaveCount(1);
  // the rows held stay under the line
  for (const id of ids) await expect(page.getByTestId(`thread-row-${id}`)).toBeVisible();
  expect(await kamiLists()).toBe(before + 3);
  // given up: nothing more is asked by itself
  await page.waitForTimeout(3_000);
  expect(await kamiLists()).toBe(before + 3);
  await page.mouse.move(900, 600);
  await shot(page, "failed");
  // the bridge answers again: Retry reads the list and the line goes
  await mock("mock.threadList", {});
  await page.getByTestId("threads-retry-kami").click();
  await expect(line).toHaveCount(0);
  expect(await kamiLists()).toBe(before + 4);
  for (const id of ids) await expect(page.getByTestId(`thread-row-${id}`)).toBeVisible();
  await page.mouse.move(900, 600);
  await shot(page, "retried");
});

test("the thread open before a reload opens again, before thread.list answers", async ({ page }) => {
  const ids = await seeded(page);
  await page.getByTestId(`thread-row-${ids[1]}`).getByTestId("thread-open").click();
  await expect(page.getByTestId("thread-title")).toHaveText(SEED[2].title);
  // the resume snapshot is written a moment after the change
  await expect.poll(() => page.evaluate(() => JSON.parse(localStorage.getItem("omher.resume") ?? "{}").thread)).toBe(ids[1]);
  await mock("mock.threadList", { delay_ms: 3_000, bot: "kami" });
  await page.reload();
  await expect(page.getByTestId("thread-title")).toHaveText(SEED[2].title, { timeout: 2_000 });
  await expect(page.getByTestId(`thread-row-${ids[1]}`)).toHaveAttribute("aria-selected", "true");
  await page.mouse.move(900, 600);
  await shot(page, "thread");
  // still open once the list answers
  await page.waitForTimeout(3_300);
  await expect(page.getByTestId("thread-title")).toHaveText(SEED[2].title);
  await expect(page.getByTestId(`thread-row-${ids[1]}`)).toHaveAttribute("aria-selected", "true");
});

test("a saved divider share of 0.164 still shows the open bot's row and three of its threads", async ({ page }) => {
  const ids = await seeded(page);
  await page.evaluate(() => localStorage.setItem("omher.side.split", "0.164"));
  await page.reload();
  await expect(page.getByTestId(`thread-row-${ids[0]}`)).toBeVisible();
  // the part of the BOTS list painted: its box less the clip edgeFade puts on a cut bottom row
  const shown = async () =>
    page.evaluate((rows) => {
      const list = document.querySelector<HTMLElement>('[data-testid="side-bots"] > .bot-list')!;
      const box = list.getBoundingClientRect();
      const cut = Number(/inset\(0(?:px)? 0(?:px)? (\d+(?:\.\d+)?)px/.exec(getComputedStyle(list).clipPath)?.[1] ?? 0);
      const end = box.bottom - cut;
      const whole = (el: Element | null) => !!el && el.getBoundingClientRect().top >= box.top - 0.5 && el.getBoundingClientRect().bottom <= end + 0.5;
      return {
        bot: whole(document.querySelector('[data-testid="bot-kami"]')),
        threads: rows.map((id) => whole(document.querySelector(`[data-testid="thread-row-${id}"]`))),
        label: document.querySelector<HTMLElement>('[data-testid="side-bots"]')?.dataset.moreLabel ?? null,
      };
    }, ids);
  await expect.poll(async () => (await shown()).threads.slice(0, 3)).toEqual([true, true, true]);
  const s = await shown();
  expect(s.bot).toBe(true);
  // the fourth waits under the chevron, which names it
  expect(s.threads[3]).toBe(false);
  expect(s.label).toMatch(/^(1 more|1개 더)$/);
  await page.mouse.move(900, 600);
  await shot(page, "split");
});
