// A thread's own model (src/threads/ThreadChat.tsx, chat/model/ModelPicker.slot.tsx with `thread`), against the
// mock bridge:
// 1. a thread's composer carries the single model control (none in the header), on the bot's model until a pick; a pick there goes out as
//    chat.set_model with the thread as `session` and changes that thread only: the bot's other thread and its main
//    chat keep the bot's model, and the thread reads back on its own after a reload;
// 2. the reasoning level is the thread's own too, and so are the levels offered (its own route's, not the main chat's);
// 3. a pick in the main chat moves no thread: one that exists and one made afterwards stay on the profile's model;
// 4. until a thread is read its control shows no model and stays shut (never the main chat's model as a guess);
// 5. a long title, or a long bot name, gives way before the header's panel button, nothing leaves the header in a
//    narrow window, and the composer's model label stays whole;
// 6. a bare /model typed while the thread's turn runs opens that thread's picker and sends nothing.
// Shots: OMHER_SHOTS=<dir> -> thread-model-{header,picker,narrow}.png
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
      if (msg.id === "tm1") res(msg);
    };
    ws.send(JSON.stringify({ id: "tm1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}
type Call = { op: string; params: Record<string, any> };
const calls = async (op: string): Promise<Record<string, any>[]> =>
  ((await mock("mock.calls")).calls as Call[]).filter((c) => c.op === op).map((c) => c.params);

async function shot(page: Page, name: string) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  await page.waitForTimeout(200);
  await page.screenshot({ path: join(SHOTS, `thread-model-${name}.png`), caret: "initial" });
}

const LONG = "Nightly build failure: find why the gateway times out on the release branch and write the fix up for review";

/** Kami with two threads; the page has read them. Returns their ids. */
async function seed(page: Page, titles = ["Release notes draft", "Nightly build failure"]) {
  const { threads } = await mock("mock.threads", { bot: "kami", threads: titles.map((title, i) => ({ title, ago: 3600 * (i + 1) })) });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  const [first, second] = threads as string[];
  await expect(page.getByTestId(`thread-row-${first}`)).toBeVisible();
  return { first, second };
}

async function openThread(page: Page, thread: string) {
  await page.getByTestId(`thread-row-${thread}`).click();
  await expect(page.getByTestId("thread-chat")).toHaveAttribute("data-thread", thread);
  return page.getByTestId("thread-header");
}

test.beforeEach(async () => {
  await mock("mock.reset");
});
test.afterEach(async () => {
  await mock("mock.manual", { bot: "kami", on: false });
});

test("a thread starts on its bot's model; a pick in its composer changes that thread only", async ({ page }) => {
  const { first, second } = await seed(page);
  const head = await openThread(page, first);
  const chat = page.getByTestId("thread-chat");
  // one control, in the thread's composer (none in the header), on the bot's model
  await expect(page.getByTestId("model-pill")).toHaveCount(1);
  await expect(head.getByTestId("model-pill")).toHaveCount(0);
  const pill = chat.getByTestId("model-pill");
  await expect(pill).toHaveAttribute("data-chat", `fold:kami:${first}`);
  await expect(chat.getByTestId("model-label")).toHaveText("Opus 5.5");
  await expect(chat.getByTestId("reasoning-label")).toHaveText("high");
  await shot(page, "header");

  await pill.click();
  const pop = page.getByTestId("model-pop");
  await expect(pop.getByTestId("model-search")).toBeFocused();
  // the current row is the thread's, and the footer says how far a pick reaches
  await expect(pop.locator('[data-testid="model-opt"][aria-pressed="true"]')).toHaveText("Opus 5.5");
  await expect(pop.locator(".mp-f")).toContainText("Applies to this thread only");
  await expect(pop.getByRole("button", { name: "Bot settings" })).toBeVisible();
  await shot(page, "picker");

  await pop.getByTestId("model-search").fill("terra");
  await page.keyboard.press("Enter");
  await expect(chat.getByTestId("model-label")).toHaveText("GPT-6.1 Terra");
  await expect(pop.locator('[data-testid="model-opt"][aria-pressed="true"]')).toHaveText("GPT-6.1 Terra");
  await expect.poll(() => calls("chat.set_model")).toEqual([{ bot: "kami", session: first, model: "gpt-6.1-terra", provider: "openai" }]);
  await expect(pop.getByTestId("model-note")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(pop).toHaveCount(0);

  // the bot's other thread and its main chat: still on the bot's model
  await openThread(page, second);
  await expect(page.getByTestId("thread-chat").getByTestId("model-label")).toHaveText("Opus 5.5");
  await page.getByTestId("thread-back").click();
  await expect(page.getByTestId("header").getByTestId("model-pill")).toHaveCount(0);
  await expect(page.getByTestId("model-label")).toHaveText("Opus 5.5");
  await expect(page.getByTestId("bot-kami")).toBeVisible();

  // read again from the bridge: the thread is still on its own model
  await page.reload();
  await expect(page.getByTestId(`thread-row-${first}`)).toBeVisible();
  await openThread(page, first);
  await expect(page.getByTestId("thread-chat").getByTestId("model-label")).toHaveText("GPT-6.1 Terra");
  expect(await calls("chat.set_model")).toHaveLength(1);
});

test("Restore Default clears a thread's reasoning pin even on the profile model", async ({ page }) => {
  const { first } = await seed(page);
  await openThread(page, first);
  await page.getByTestId("model-pill").click();
  const pop = page.getByTestId("model-pop");
  await pop.getByRole("radio", { name: "low", exact: true }).click();
  await expect(page.getByTestId("reasoning-label")).toHaveText("low");
  await pop.getByRole("button", { name: "Restore Default" }).click();
  await expect(pop.getByRole("status").filter({ hasText: "now follows" })).toBeVisible();
  await expect(page.getByTestId("reasoning-label")).toHaveText("high");
  expect((await calls("chat.set_model")).at(-1)).toEqual({ bot: "kami", session: first, restore_default: true });
});

test("the reasoning level is the thread's own", async ({ page }) => {
  const { first } = await seed(page);
  await openThread(page, first);
  const chat = page.getByTestId("thread-chat");
  const pill = chat.getByTestId("model-pill");
  const hint = "New threads can use the Bot Chat model. Reasoning starts from the profile setting, not the Bot Chat override.";
  await expect(pill).toHaveAccessibleDescription(hint);
  await pill.click();
  const note = page.getByTestId("model-pop").getByText(hint, { exact: true });
  await expect(note).toBeVisible();
  expect(await calls("chat.set_model")).toEqual([]);
  const levels = page.getByTestId("model-pop").getByTestId("reasoning-seg").getByRole("radio");
  await expect(levels.filter({ hasText: /^high$/ })).toHaveAttribute("aria-checked", "true");
  await levels.filter({ hasText: /^low$/ }).click();
  await expect(chat.getByTestId("reasoning-label")).toHaveText("low");
  await expect(note).toBeVisible();
  await expect.poll(() => calls("chat.set_model")).toEqual([{ bot: "kami", session: first, reasoning: "low" }]);
  await page.keyboard.press("Escape");
  await page.getByTestId("thread-back").click();
  await expect(page.getByTestId("reasoning-label")).toHaveText("high");
  await page.getByTestId("model-pill").click();
  await expect(page.getByTestId("reasoning-seg")).toBeVisible();
  await expect(note).toHaveCount(0);
});

const levelsOf = (page: Page) => page.getByTestId("model-pop").getByTestId("reasoning-seg").getByRole("radio");
const COMPAT = ["none", "minimal", "low", "medium", "high", "xhigh", "max"];
const CODEX_APP = ["none", "low", "medium", "high", "xhigh", "max", "ultra"];

test("the levels offered are the thread's own route's, not the main chat's", async ({ page }) => {
  // the bot runs gpt-6-sol on the Codex app-server runtime: no minimal, and ultra
  await mock("mock.codex", { bot: "kami", reasoning: "high" });
  const { first } = await seed(page);
  await openThread(page, first);
  const chat = page.getByTestId("thread-chat");
  await expect(chat.getByTestId("model-label")).toHaveText("GPT-6 Sol");
  await chat.getByTestId("model-pill").click();
  await expect(levelsOf(page)).toHaveText(CODEX_APP);
  // the thread moves to a Claude route: its levels follow at once, the main chat's stay
  await page.getByTestId("model-pop").getByTestId("model-opt").filter({ hasText: "Sonnet 5.5" }).click();
  await expect(chat.getByTestId("model-label")).toHaveText("Sonnet 5.5");
  await expect.poll(() => calls("chat.set_model")).toEqual([{ bot: "kami", session: first, model: "Sonnet 5.5", provider: "claude-proxy" }]);
  await expect(levelsOf(page)).toHaveText(COMPAT);
  await page.keyboard.press("Escape");
  await page.getByTestId("thread-back").click();
  await expect(page.getByTestId("model-label")).toHaveText("GPT-6 Sol");
  await page.getByTestId("model-pill").click();
  await expect(levelsOf(page)).toHaveText(CODEX_APP);
  await page.keyboard.press("Escape");
  // and read again from the bridge, the thread still offers its own
  await page.reload();
  await expect(page.getByTestId(`thread-row-${first}`)).toBeVisible();
  await openThread(page, first);
  await expect(page.getByTestId("thread-chat").getByTestId("model-label")).toHaveText("Sonnet 5.5");
  await page.getByTestId("thread-chat").getByTestId("model-pill").click();
  await expect(levelsOf(page)).toHaveText(COMPAT);
});

test("a pick in the main chat moves no thread: an open one and a new one stay on the profile's model", async ({ page }) => {
  const { first } = await seed(page);
  await page.getByTestId("model-pill").click();
  await page.getByTestId("model-pop").getByTestId("model-search").fill("sonnet");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("model-label")).toHaveText("Sonnet 5.5");
  await expect.poll(() => calls("chat.set_model")).toEqual([{ bot: "kami", model: "Sonnet 5.5", provider: "claude-proxy" }]);
  await page.keyboard.press("Escape");

  // the thread is read slowly: until then its control names no model (not the main chat's) and does not open
  await mock("mock.threadOpen", { delay_ms: 1200 });
  await page.getByTestId(`thread-row-${first}`).click();
  const chat = page.getByTestId("thread-chat");
  const pill = chat.getByTestId("model-pill");
  await expect(pill).toBeDisabled();
  await expect(chat.getByTestId("model-label")).toHaveText("…");
  await expect(chat.getByTestId("reasoning-label")).toHaveCount(0);
  await expect(chat.getByTestId("model-label")).toHaveText("Opus 5.5");
  await expect(pill).toBeEnabled();
  await mock("mock.threadOpen");

  // a thread made after the main chat's pick starts on the profile's model too
  await page.getByTestId("bot-kami").click({ button: "right" });
  await page.getByTestId("row-menu").getByTestId("row-new-thread").click();
  await expect(page.getByTestId("thread-empty")).toBeVisible();
  await expect(page.getByTestId("thread-chat").getByTestId("model-label")).toHaveText("Opus 5.5");
  await page.getByTestId("thread-back").click();
  await expect(page.getByTestId("model-label")).toHaveText("Sonnet 5.5");
});

test("a thread's header opens the bot's right panel, as its main chat does", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const { first } = await seed(page);
  const head = await openThread(page, first);
  const btn = head.getByTestId("panel-button");
  await expect(btn).toBeVisible();
  await expect(head.getByTestId("model-pill")).toHaveCount(0);
  const [h, b] = [(await head.boundingBox())!, (await btn.boundingBox())!];
  expect(b.x + b.width).toBeLessThanOrEqual(h.x + h.width + 0.5);
  const win = page.getByTestId("window");
  await expect(win).not.toHaveClass(/\bpanel-open\b/);
  await btn.click();
  await expect(win).toHaveClass(/\bpanel-open\b/);
  await expect(page.getByTestId("panel-tabs")).toBeVisible();
  // the thread stays open beside it, and the button closes it again
  await expect(page.getByTestId("thread-chat")).toHaveAttribute("data-thread", first);
  await expect(btn).toHaveAttribute("aria-pressed", "true");
  await btn.click();
  await expect(win).not.toHaveClass(/\bpanel-open\b/);
  await shot(page, "panel-button");
});

test("a long bot name gives way before the panel button in a narrow window", async ({ page }) => {
  await page.setViewportSize({ width: 660, height: 700 });
  await mock("bots.rename", { bot: "kami", name: "Kami the nightly release and build watcher of the whole team" });
  const { first } = await seed(page, [LONG, "Short"]);
  const head = await openThread(page, first);
  const chat = page.getByTestId("thread-chat");
  await expect(chat.getByTestId("model-label")).toHaveText("Opus 5.5");
  const box = async (l: ReturnType<Page["getByTestId"]>) => (await l.boundingBox())!;
  const [h, b, back] = [await box(head), await box(head.getByTestId("panel-button")), await box(head.getByTestId("thread-back"))];
  expect(b.x + b.width).toBeLessThanOrEqual(h.x + h.width + 0.5);
  expect(back.x + back.width).toBeLessThanOrEqual(b.x + 0.5);
  expect(await chat.getByTestId("model-label").evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
  expect(await head.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
  // the name is cut, with its picture still whole
  expect(await head.locator(".th-head-bot").evaluate((el) => el.scrollWidth > el.clientWidth)).toBe(true);
  expect((await box(head.locator(".who-btn .ui-av"))).width).toBeGreaterThanOrEqual(26);
  await shot(page, "long-name");
});

test("a long title gives way before the panel button; nothing leaves the header in a narrow window", async ({ page }) => {
  await page.setViewportSize({ width: 760, height: 700 });
  const { first } = await seed(page, [LONG, "Short"]);
  const head = await openThread(page, first);
  const chat = page.getByTestId("thread-chat");
  await expect(chat.getByTestId("model-label")).toHaveText("Opus 5.5");
  const box = async (l: ReturnType<Page["getByTestId"]>) => (await l.boundingBox())!;
  const [h, b, t] = [await box(head), await box(head.getByTestId("panel-button")), await box(head.getByTestId("thread-title"))];
  // the panel button is whole and inside the header; the title is cut (it holds more than it shows) and ends before it
  expect(b.x + b.width).toBeLessThanOrEqual(h.x + h.width + 0.5);
  expect(t.x + t.width).toBeLessThanOrEqual(b.x + 0.5);
  expect(await chat.getByTestId("model-label").evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
  expect(await head.getByTestId("thread-title").evaluate((el) => el.scrollWidth > el.clientWidth)).toBe(true);
  expect(await head.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
  await shot(page, "narrow");
});

test("a bare /model typed while the thread's turn runs opens that thread's picker and sends nothing", async ({ page }) => {
  await mock("mock.manual", { bot: "kami" });
  const { first } = await seed(page);
  await openThread(page, first);
  const chat = page.getByTestId("thread-chat");
  await mock("mock.emit", { events: [{ event: "turn.start", bot: "kami", session: first }] });
  await expect(page.getByTestId(`thread-row-${first}`)).toHaveAttribute("data-state", "running");
  const composer = chat.getByTestId("composer");
  await composer.fill("/model");
  await composer.press("Enter");
  const pop = page.getByTestId("model-pop");
  await expect(pop.getByTestId("model-search")).toBeFocused();
  // while a turn runs the picker says a pick waits for the next one
  await expect(pop.locator(".mp-f")).toContainText("this thread's next turn");
  await expect(chat.getByTestId("model-pill")).toHaveAttribute("aria-expanded", "true");
  expect(await calls("chat.send")).toEqual([]);
  expect(await calls("chat.set_model")).toEqual([]);
});
