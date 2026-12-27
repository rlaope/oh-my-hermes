// The ways to start a thread besides the row menu (owner, 2026-11-18), against the mock bridge:
// 1. `./` in a bot's composer lists `./thread` first (a skill named thread is `$thread`, never this row); `./thread`
//    alone opens a new empty thread with its composer focused; `./thread <text>` opens one and sends <text> as its
//    first message (chat.send session=<new thread>), never to the main chat; mid-message it goes out as typed;
//    inside a thread it opens a sibling thread under the same bot;
// 2. "+ New thread" closes each bot's thread list on the rail; under a bot with no threads it shows while the bot is
//    open; a "+" shows on the row's hover; an offline bot has neither;
// 3. the row menu puts New thread in its own group (icon, divider), the management items below in their old order.
// Shots: OMHER_SHOTS=<dir> -> thread-entry-{sidebar,picker,menu}-{dark,light}.png (ko)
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
type Call = { op: string; params: Record<string, any> };
const calls = async (op: string): Promise<Call[]> => ((await mock("mock.calls")).calls as Call[]).filter((c) => c.op === op);

async function setup(page: Page, opts: { theme?: "dark" | "light"; lang?: string } = {}) {
  await page.addInitScript(([t, l]) => {
    localStorage.setItem("omher.theme", t);
    if (l) localStorage.setItem("omher.lang", l);
  }, [opts.theme ?? "dark", opts.lang ?? ""] as const);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
}

/** The thread the app opened last (the one thread.create made). */
async function created(page: Page) {
  await expect.poll(async () => (await calls("thread.create")).length).toBeGreaterThan(0);
  const chat = page.getByTestId("thread-chat");
  await expect(chat).toBeVisible();
  // the pending row shows first (starting); the created thread is the real id its reply swaps in
  await expect(chat).not.toHaveAttribute("data-thread", /^pending-/);
  return (await chat.getAttribute("data-thread"))!;
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("./ lists ./thread first; ./thread alone opens an empty thread with the composer focused", async ({ page }) => {
  await setup(page);
  const box = page.getByTestId("composer");
  await box.click();
  await page.keyboard.type("./");
  const pick = page.getByTestId("thread-picker");
  await expect(pick).toBeVisible();
  await expect(pick.getByTestId("thread-option")).toHaveCount(1);
  await expect(pick.getByTestId("thread-option").first()).toContainText("./thread");
  await expect(pick.getByTestId("thread-option").first()).toContainText("New thread with Kami");
  // the skills are `$name`: no skill row here (a skill named thread is `$thread`)
  await expect(page.getByTestId("skill-picker")).toHaveCount(0);
  await page.keyboard.type("th");
  await page.keyboard.press("Enter"); // picks: the box reads `./thread `
  await expect(box).toHaveValue("./thread ");
  await expect(page.getByTestId("thread-picker")).toHaveCount(0);
  await page.keyboard.press("Enter");
  const id = await created(page);
  expect((await calls("thread.create"))[0].params.bot).toBe("kami");
  await expect(page.getByTestId("thread-empty")).toBeVisible();
  await expect(page.getByTestId(`thread-row-${id}`)).toBeVisible();
  // nothing was sent anywhere, and the thread's composer has the focus
  expect(await calls("chat.send")).toEqual([]);
  await expect(page.getByTestId("composer")).toBeFocused();
  await expect(page.getByTestId("composer")).toHaveValue("");
});

test("./thread <text> opens a thread and sends <text> there as its first message, not to the main chat", async ({ page }) => {
  await setup(page);
  await page.getByTestId("composer").click();
  await page.keyboard.type("./thread OG 대시보드 502 원인 찾기");
  // the token is drawn as a pill in the mirror
  await expect(page.getByTestId("composer-mirror").locator(".cm-tok")).toHaveText("./thread");
  await page.keyboard.press("Enter");
  const id = await created(page);
  await expect.poll(async () => (await calls("chat.send")).map((c) => c.params)).toEqual([{ bot: "kami", session: id, text: "OG 대시보드 502 원인 찾기" }]);
  await expect(page.getByTestId("thread-title")).toHaveText("OG 대시보드 502 원인 찾기");
  // the main chat got nothing: no bubble with the command or the text
  await page.getByTestId("bot-kami").click();
  await expect(page.getByTestId("thread-chat")).toHaveCount(0);
  await expect(page.locator(".pane").getByText("OG 대시보드 502 원인 찾기")).toHaveCount(0);
  expect((await mock("mock.submits")).submits.filter((s: { session?: string }) => !s.session)).toEqual([]);
});

test("./thread mid-message, ./threads and a path go out as typed", async ({ page }) => {
  await setup(page);
  await page.getByTestId("bot-friren").click(); // a bot with no turn running, so the send goes out at once
  await page.getByTestId("composer").click();
  await page.keyboard.type("run ./thread later");
  await expect(page.getByTestId("thread-picker")).toHaveCount(0);
  await page.keyboard.press("Enter");
  await expect.poll(async () => (await calls("chat.send")).map((c) => c.params.text)).toEqual(["run ./thread later"]);
  expect(await calls("thread.create")).toEqual([]);
  // `./b` is a path: no picker
  await page.getByTestId("composer").fill("./b");
  await expect(page.getByTestId("thread-picker")).toHaveCount(0);
});

test("inside a thread, ./thread opens a sibling thread under the same bot", async ({ page }) => {
  await setup(page);
  await page.getByTestId("bot-kami").click({ button: "right" });
  await page.getByTestId("row-new-thread").click();
  const first = await created(page);
  await page.keyboard.type("./thread 두 번째 일");
  await page.keyboard.press("Enter");
  await expect.poll(async () => (await calls("thread.create")).length).toBe(2);
  const chat = page.getByTestId("thread-chat");
  await expect(chat).not.toHaveAttribute("data-thread", first);
  const second = (await chat.getAttribute("data-thread"))!;
  await expect.poll(async () => (await calls("chat.send")).map((c) => c.params)).toEqual([{ bot: "kami", session: second, text: "두 번째 일" }]);
  await expect(page.getByTestId("threads-kami").locator("[data-thread]")).toHaveCount(2);
});

test("inside a thread, a refused ./thread <task> keeps the typed task", async ({ page }) => {
  await setup(page);
  await page.getByTestId("bot-kami").click({ button: "right" });
  await page.getByTestId("row-new-thread").click();
  await created(page);
  await mock("mock.threadCreate", { line: "Too many threads are open (48)" });
  const box = page.getByTestId("thread-chat").getByTestId("composer");
  await box.click();
  await page.keyboard.type("./thread 다음 일");
  await page.keyboard.press("Enter");
  await expect.poll(async () => (await calls("thread.create")).length).toBe(2);
  await expect(page.getByText("Too many threads are open (48)")).toBeVisible();
  await expect(box).toHaveValue("./thread 다음 일");
  expect(await calls("chat.send")).toEqual([]);
});

test("no New thread line under a bot: the tree holds only its threads; the row's + is the way in", async ({ page }) => {
  await setup(page);
  // demo (2026-11-19): a "+ New thread" line always under the bot is too much. Kami is open with no threads: nothing
  await expect(page.getByTestId("threads-kami")).toHaveCount(0);
  await expect(page.getByTestId("thread-new")).toHaveCount(0);
  await page.getByTestId("bot-row-kami").hover();
  await page.getByTestId("bot-new-kami").click();
  const id = await created(page);
  await expect(page.getByTestId("thread-empty")).toBeVisible();
  await expect(page.getByTestId("composer")).toBeFocused();
  // the tree is the thread card alone, the last row on the rail
  const rows = page.getByTestId("threads-kami").locator(":scope > li");
  await expect(rows).toHaveCount(1);
  await expect(rows.nth(0)).toHaveAttribute("data-thread", id);
  await expect(rows.nth(0)).toHaveClass(/th-last/);
  await expect(page.getByTestId("thread-new")).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0);
});

for (const draft of ["", "unsent text  "]) {
  test(`a late New thread leaves typing in the selected chat ${draft ? "with a draft" : "without a draft"}`, async ({ page }) => {
    const held: (() => void)[] = [];
    await page.routeWebSocket((url) => url.port === String(MOCK), (ws) => {
      const server = ws.connectToServer();
      let createId: string | null = null;
      ws.onMessage((raw) => {
        const msg = JSON.parse(String(raw));
        if (msg.op === "thread.create") createId = msg.id;
        server.send(raw);
      });
      server.onMessage((raw) => {
        const msg = JSON.parse(String(raw));
        if (msg.event === "thread.added" || (createId !== null && msg.id === createId)) held.push(() => ws.send(raw));
        else ws.send(raw);
      });
    });
    await setup(page);
    await page.getByTestId("bot-row-kami").hover();
    await page.getByTestId("bot-new-kami").click();
    await expect.poll(() => held.length).toBe(2);
    const selected = page.getByTestId("bot-friren");
    await selected.click();
    await expect(selected).toHaveAttribute("aria-current", "true");
    const box = page.getByTestId("composer");
    await expect(box).toBeEnabled();
    await box.click();
    if (draft) await page.keyboard.type(draft);
    await expect(box).toBeFocused();
    for (const release of held) release();
    await expect(page.getByTestId("threads-kami").getByRole("treeitem")).toHaveCount(1);
    await expect(selected).toHaveAttribute("aria-current", "true");
    await expect(page.getByTestId("thread-chat")).toHaveCount(0);
    await expect(box).toBeFocused();
    await page.keyboard.type("x");
    await expect(box).toHaveValue(draft + "x");
    expect(await calls("chat.send")).toEqual([]);
  });
}

test("the row's + opens a new thread; an offline bot has no + and no New thread in its menu", async ({ page }) => {
  await setup(page);
  await page.getByTestId("bot-row-friren").hover();
  const plus = page.getByTestId("bot-new-friren");
  await expect(plus).toBeVisible();
  // the + sits left of ⋯ and the time gives way: nothing overlaps
  const p = (await plus.boundingBox())!;
  const more = (await page.getByTestId("bot-more-friren").boundingBox())!;
  expect(p.x + p.width).toBeLessThanOrEqual(more.x);
  const name = (await page.getByTestId("bot-row-friren").locator(".bot-n").boundingBox())!;
  expect(name.x + name.width).toBeLessThanOrEqual(p.x);
  await plus.click();
  await created(page);
  expect((await calls("thread.create"))[0].params.bot).toBe("friren");
  await expect(page.getByTestId("composer")).toBeFocused();

  await mock("mock.botStatus", { bot: "omh-tui", status: "offline" });
  await page.getByTestId("bot-omh-tui").click();
  await page.getByTestId("bot-row-omh-tui").hover();
  await expect(page.getByTestId("bot-new-omh-tui")).toHaveCount(0);
  await page.getByTestId("bot-omh-tui").click({ button: "right" });
  await expect(page.getByTestId("row-new-thread")).toHaveCount(0);
  await expect(page.getByTestId("row-menu-sep")).toHaveCount(0);
});

test("the row menu sets New thread apart: its own group with an icon and a divider, then the management items", async ({ page }) => {
  await setup(page);
  await page.getByTestId("bot-kami").click({ button: "right" });
  const menu = page.getByTestId("row-menu");
  await expect(menu.getByRole("menuitem")).toHaveText(["New thread · Kami", "Pin to top", "Edit bot", /^Restart/, "Remove from list", "Delete bot…"]);
  const nt = menu.getByTestId("row-new-thread");
  await expect(nt.locator("svg.nt-ic")).toHaveCount(1);
  const sep = menu.getByTestId("row-menu-sep");
  await expect(sep).toHaveAttribute("role", "separator");
  const a = (await nt.boundingBox())!;
  const s = (await sep.boundingBox())!;
  const pin = (await menu.getByRole("menuitem", { name: "Pin to top" }).boundingBox())!;
  expect(s.y).toBeGreaterThanOrEqual(a.y + a.height);
  expect(pin.y).toBeGreaterThanOrEqual(s.y + s.height);
  // no fill on the item at rest (the owner: no colour, no badge)
  expect(await nt.evaluate((el) => getComputedStyle(el).backgroundColor)).toMatch(/rgba\(0, 0, 0, 0\)|transparent/);
  // the keys still walk every item, and the divider is not one of them
  await expect(nt).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(menu.getByRole("menuitem", { name: "Pin to top" })).toBeFocused();
  await page.keyboard.press("ArrowDown");
  const tm = menu.getByTestId("row-thread-mode");
  await expect(tm).toBeFocused();
  await expect(tm).toHaveAttribute("aria-checked", "true");
  // the menu stays inside the window
  const box = (await menu.boundingBox())!;
  expect(box.y + box.height).toBeLessThanOrEqual(900);
  // clicking Thread mode toggles it off and persists across reopening the menu
  await tm.click();
  await page.getByTestId("bot-kami").click({ button: "right" });
  await expect(page.getByTestId("row-thread-mode")).toHaveAttribute("aria-checked", "false");
});

test("shots: sidebar with threads (no New thread line), the ./th picker, the row menu (ko, dark and light)", async ({ page }) => {
  test.skip(!SHOTS, "OMHER_SHOTS not set");
  mkdirSync(SHOTS, { recursive: true });
  await page.setViewportSize({ width: 1440, height: 900 });
  await mock("mock.threads", {
    bot: "kami",
    threads: [
      { title: "릴리스 노트 초안 정리", ago: 4 * 3600, messages: [["user", "릴리스 노트 초안 정리해줘"], ["assistant", "초안을 docs/RELEASE.md에 올렸어요."]] },
      { title: "Nightly 빌드 실패 원인", ago: 3 * 3600 },
      { title: "OG 대시보드 502 원인 찾기", ago: 60 },
    ],
  });
  for (const theme of ["dark", "light"] as const) {
    await page.addInitScript((t) => localStorage.setItem("omher.theme", t), theme);
    await page.addInitScript(() => localStorage.setItem("omher.lang", "ko"));
    await page.goto("/");
    await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
    await expect(page.getByTestId("threads-kami").locator("[data-thread]")).toHaveCount(3);
    await expect(page.getByTestId("thread-new")).toHaveCount(0);
    const box = page.getByTestId("composer");
    await box.fill("");
    await page.getByTestId("bot-row-friren").hover();
    await page.waitForTimeout(250);
    await page.screenshot({ path: join(SHOTS, `thread-entry-sidebar-${theme}.png`), animations: "disabled", caret: "initial" });
    await box.click();
    await page.keyboard.type("./th");
    await expect(page.getByTestId("thread-picker")).toBeVisible();
    await page.screenshot({ path: join(SHOTS, `thread-entry-picker-${theme}.png`), animations: "disabled", caret: "initial" });
    await box.fill("");
    await page.getByTestId("bot-kami").click({ button: "right" });
    await expect(page.getByTestId("row-menu")).toBeVisible();
    await page.mouse.move(1200, 500);
    await page.screenshot({ path: join(SHOTS, `thread-entry-menu-${theme}.png`), animations: "disabled", caret: "initial" });
    await page.keyboard.press("Escape");
  }
});

test("a double press on a bot's hover + makes one thread", async ({ page }) => {
  await setup(page);
  await mock("mock.threadCreate", { delay_ms: 400 }); // the create is still out at the second press
  await page.getByTestId("bot-row-kami").hover();
  await page.getByTestId("bot-new-kami").dblclick();
  await created(page);
  await page.waitForTimeout(700);
  expect(await calls("thread.create")).toHaveLength(1);
  await expect(page.getByTestId("threads-kami").locator("[data-thread]")).toHaveCount(1);
});

test("a refused thread.create says so and ./thread <task> keeps the typed task", async ({ page }) => {
  await setup(page);
  await mock("mock.threadCreate", { line: "Too many threads are open (48)" });
  const box = page.getByTestId("composer");
  await box.click();
  await page.keyboard.type("./thread 이 일을 해줘");
  await page.keyboard.press("Enter");
  await expect.poll(async () => (await calls("thread.create")).length).toBe(1);
  await expect(page.getByText("Too many threads are open (48)")).toBeVisible();
  await expect(box).toHaveValue("./thread 이 일을 해줘");
  expect(await calls("chat.send")).toEqual([]);
  // the + on the row: the line shows too
  await page.getByTestId("bot-row-kami").hover();
  await page.getByTestId("bot-new-kami").click();
  await expect.poll(async () => (await calls("thread.create")).length).toBe(2);
  await expect(page.getByText("Too many threads are open (48)")).toHaveCount(2);
});

test("a slow thread.create: the row and its chat show at the press, starting, then the real thread takes their place", async ({ page }) => {
  await setup(page);
  await mock("mock.threadCreate", { delay_ms: 1500 }); // a bot whose gateway is not running yet answers late
  await page.getByTestId("bot-row-kami").hover();
  const pressed = Date.now();
  await page.getByTestId("bot-new-kami").click();
  const rows = page.getByTestId("threads-kami").locator("[data-thread]");
  await expect(rows).toHaveCount(1, { timeout: 800 });
  const chat = page.getByTestId("thread-chat");
  await expect(chat).toHaveAttribute("data-thread", /^pending-/, { timeout: 800 });
  console.log(`time-to-row ${Date.now() - pressed} ms (create answers at 1500 ms)`);
  const box = chat.getByTestId("composer");
  await expect(box).toHaveAttribute("placeholder", "Starting the thread…");
  // what is typed meanwhile stays, and goes nowhere yet: not with Enter, not with the button
  await page.keyboard.type("write the changelog");
  await page.keyboard.press("Enter");
  await expect(box).toHaveValue("write the changelog");
  await expect(chat.getByTestId("send")).toBeDisabled();
  await expect(chat).toHaveAttribute("data-thread", /^pending-/);
  // the reply: the same single row, now the real thread, its chat open and taking messages
  await expect(chat).not.toHaveAttribute("data-thread", /^pending-/, { timeout: 4000 });
  const id = (await chat.getAttribute("data-thread"))!;
  await expect(rows).toHaveCount(1);
  await expect(rows.nth(0)).toHaveAttribute("data-thread", id);
  await expect(box).toBeFocused();
  await page.keyboard.type(" today");
  await expect(box).toHaveValue("write the changelog today");
  expect(await calls("chat.send")).toHaveLength(0);
  await page.keyboard.press("Enter");
  await expect.poll(async () => (await calls("chat.send")).map((c) => c.params)).toEqual([{ bot: "kami", session: id, text: "write the changelog today" }]);
  expect(await calls("thread.create")).toHaveLength(1);
});

test("a slow thread.create that is refused: the pending row goes and the failure line shows", async ({ page }) => {
  await setup(page);
  await page.getByTestId("composer").fill("old draft");
  await mock("mock.threadCreate", { delay_ms: 800, line: "Too many threads are open (48)" });
  await page.getByTestId("bot-row-kami").hover();
  await page.getByTestId("bot-new-kami").click();
  const rows = page.getByTestId("threads-kami").locator("[data-thread]");
  await expect(rows).toHaveCount(1, { timeout: 500 });
  await page.keyboard.type("write the changelog");
  await expect(page.getByText("Too many threads are open (48)")).toBeVisible({ timeout: 4000 });
  const box = page.getByTestId("composer");
  await expect(box).toHaveValue("old draft\nwrite the changelog"); // in the chat the line is in
  await page.keyboard.type(" please");
  await page.keyboard.press("Enter"); // typed on while the chat changed: it must not send the old draft
  await expect(box).toHaveValue("old draft\nwrite the changelog");
  expect(await calls("chat.send")).toHaveLength(0);
  await box.click();
  await page.keyboard.press("Enter");
  await expect.poll(async () => (await calls("chat.send")).length).toBe(1);
  await expect(page.getByTestId("threads-kami").locator("[data-thread]")).toHaveCount(0);
  await expect(page.getByTestId("thread-chat")).toHaveCount(0);
});

test("a thread.create refused while the person is in Settings: Settings stays, and the chat behind it has the line and the words", async ({ page }) => {
  await setup(page);
  await mock("mock.threadCreate", { delay_ms: 1500, line: "Too many threads are open (48)" });
  await page.getByTestId("bot-row-kami").hover();
  await page.getByTestId("bot-new-kami").click();
  await expect(page.getByTestId("thread-chat")).toHaveAttribute("data-thread", /^pending-/);
  await page.keyboard.type("write the changelog");
  await page.getByTestId("nav-settings").click();
  await expect(page.getByTestId("settings-view")).toBeVisible();
  // the pending row is still there; it goes when the refusal arrives
  const rows = page.locator('[data-thread^="pending-"]');
  await expect(rows).toHaveCount(1);
  await expect(rows).toHaveCount(0, { timeout: 5000 });
  await expect(page.getByTestId("settings-view")).toBeVisible();
  await page.getByTestId("nav-settings").click();
  await expect(page.getByText("Too many threads are open (48)")).toBeVisible();
  await expect(page.getByTestId("composer")).toHaveValue("write the changelog");
});
