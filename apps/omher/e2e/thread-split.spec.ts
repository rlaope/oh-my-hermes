// The bot opens threads itself (bridge `split`), against the mock bridge with recorded answers (mock.answer); no model:
// 1. a main-chat answer with two ```omher-thread``` blocks -> two rows appear under the bot, the main chat shows two
//    link lines under the answer, and no raw block text is ever on screen (not while it streams either); each task
//    went to its own thread; the main-chat send carried the threads note;
// 2. an answer with an ```omher-thread-route``` block -> "Send this to <title>?" card; nothing moves until Send there;
//    Send there -> the person's message lands in that thread (chat.send session=<id>), a link line, still two rows;
// 3. Keep here moves nothing; a simple answer has no block and opens nothing.
// Shots (taken first): OMHER_SHOTS=<dir> -> split-{links,route-card}.png
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS || "";
const PNG = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "fixtures", "media", "chart.png"));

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
type Submit = { bot: string; session_id: string; session?: string; text: string; hint?: boolean };
const submits = async (): Promise<Submit[]> => (await mock("mock.submits")).submits;
/** What went to the bot's threads (session set), in order: the bridge's own task sends and the person's. A task the
 *  bridge sent is marked as the bot's (`[omher split]` head, the person's words as a tail): `text` is the task alone,
 *  `raw` what Hermes got. */
const SPLIT_HEAD = "[omher split]\n";
const SPLIT_ASKED = "\n\n[omher] Handed over from the main chat. The user's own words there: ";
const unwrap = (t: string) => (t.startsWith(SPLIT_HEAD) ? t.slice(SPLIT_HEAD.length).split(SPLIT_ASKED)[0] : t);
const threadSubmits = async () => (await submits()).filter((x) => x.session).map((x) => ({ session: x.session!, text: unwrap(x.text), raw: x.text }));

async function shot(page: Page, name: string) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  await page.waitForTimeout(200);
  await page.screenshot({ path: join(SHOTS, `split-${name}.png`), caret: "initial" });
}

async function setup(page: Page) {
  await page.addInitScript(() => localStorage.setItem("omher.theme", "dark"));
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  // the app has read Kami's threads (so its main-chat turns carry the note)
  await expect.poll(async () => (await calls("thread.list")).some((c) => c.params.bot === "kami")).toBe(true);
  // a watcher: did any raw block text ever show in the timeline (while streaming too)?
  await page.evaluate(() => {
    const w = window as unknown as { __rawSeen: boolean };
    w.__rawSeen = false;
    const check = () => {
      const tl = document.querySelector("[data-testid=timeline]");
      if (tl && /omher-thread|"task":/.test((tl as HTMLElement).innerText)) w.__rawSeen = true;
    };
    new MutationObserver(check).observe(document.body, { subtree: true, childList: true, characterData: true });
  });
}
const rawSeen = (page: Page) => page.evaluate(() => (window as unknown as { __rawSeen: boolean }).__rawSeen);

async function send(page: Page, text: string) {
  const box = page.getByTestId("composer");
  await box.click();
  await box.fill(text);
  await page.keyboard.press("Enter");
}

const fence = (kind: string, obj: unknown) => "```" + kind + "\n" + JSON.stringify(obj) + "\n```";
const SPLIT_ANSWER = [
  "두 갈래로 나눠서 스레드 두 개에서 진행할게요.",
  "",
  fence("omher-thread", { title: "OG 대시보드 502 원인 찾기", task: "OG 대시보드 /v1/responses 502 원인을 gateway 로그에서 찾아줘" }),
  "",
  fence("omher-thread", { title: "v0.3 릴리스 노트 초안", task: "v0.3 릴리스 노트 초안을 docs/RELEASE.md에 써줘" }),
].join("\n");
const MAIN_ASK = "502 원인 찾고, 릴리스 노트 초안도 써줘";

test.beforeEach(async () => {
  await mock("mock.reset");
});

async function splitIntoTwo(page: Page) {
  await setup(page);
  await mock("mock.answer", { bot: "kami", text: SPLIT_ANSWER });
  await send(page, MAIN_ASK);
  const tree = page.getByTestId("threads-kami");
  await expect(tree.getByRole("treeitem")).toHaveCount(2);
  const links = page.getByTestId("thread-link");
  await expect(links).toHaveCount(2);
  return { tree, links };
}

test("two omher-thread blocks: two rows under Kami, two link lines, no raw block text, tasks sent to each", async ({ page }) => {
  const { tree, links } = await splitIntoTwo(page);
  await expect(links.nth(0)).toContainText("OG 대시보드 502 원인 찾기");
  await expect(links.nth(1)).toContainText("v0.3 릴리스 노트 초안");
  await expect(page.getByTestId("timeline")).toContainText("두 갈래로 나눠서 스레드 두 개에서 진행할게요.");
  await page.mouse.move(900, 600);
  await shot(page, "links");
  // never a raw block on screen, while streaming or after
  expect(await rawSeen(page)).toBe(false);
  await expect(page.getByTestId("timeline")).not.toContainText("omher-thread");
  // the main send carried the threads note; each task went to its own thread, with no note
  const main = (await submits()).filter((x) => !x.session);
  expect(main.map((x) => [x.text, x.hint])).toEqual([[MAIN_ASK, true]]);
  const ids = await tree.getByRole("treeitem").evaluateAll((els) => els.map((e) => e.getAttribute("data-thread")));
  const tasks = await threadSubmits();
  expect(tasks.map((x) => x.text)).toEqual(["OG 대시보드 /v1/responses 502 원인을 gateway 로그에서 찾아줘", "v0.3 릴리스 노트 초안을 docs/RELEASE.md에 써줘"]);
  expect(new Set(tasks.map((x) => x.session))).toEqual(new Set(ids));
  // the app itself sent only the main message
  expect((await calls("chat.send")).map((c) => c.params)).toEqual([{ bot: "kami", text: MAIN_ASK }]);
  // a link opens its thread
  await links.nth(0).click();
  await expect(page.getByTestId("thread-chat")).toHaveAttribute("data-thread", tasks[0].session);
  await expect(page.getByTestId("thread-title")).toHaveText("OG 대시보드 502 원인 찾기");
});

test("the real model's layout (JSON on the opening fence line, close on the next) opens two threads, no raw text", async ({ page }) => {
  await setup(page);
  const openLine = (obj: unknown) => "```omher-thread " + JSON.stringify(obj) + "\n```";
  const answer = [
    openLine({ title: "Settings dark-mode toggle", task: "Add a dark-mode toggle; check the theme with `pnpm dev`" }),
    "",
    openLine({ title: "v0.3 release notes", task: "Write the v0.3 release notes from git log" }),
    "",
    "두 작업은 서로 독립적이라 thread 두 개로 나눴습니다.",
  ].join("\n");
  await mock("mock.answer", { bot: "kami", text: answer });
  await send(page, "설정 페이지 dark-mode toggle 추가하고 v0.3 release notes도 써줘");
  const tree = page.getByTestId("threads-kami");
  await expect(tree.getByRole("treeitem")).toHaveCount(2);
  const links = page.getByTestId("thread-link");
  await expect(links).toHaveCount(2);
  await expect(links.nth(0)).toContainText("Settings dark-mode toggle");
  await expect(links.nth(1)).toContainText("v0.3 release notes");
  await expect(page.getByTestId("timeline")).toContainText("두 작업은 서로 독립적이라 thread 두 개로 나눴습니다.");
  expect(await rawSeen(page)).toBe(false);
  await expect(page.getByTestId("timeline")).not.toContainText("omher-thread");
  expect((await threadSubmits()).map((x) => x.text)).toEqual([
    "Add a dark-mode toggle; check the theme with `pnpm dev`",
    "Write the v0.3 release notes from git log",
  ]);
});

test("a route block asks first; Send there moves the message into that thread; still two rows", async ({ page }) => {
  const { tree } = await splitIntoTwo(page);
  const ids = await tree.getByRole("treeitem").evaluateAll((els) => els.map((e) => e.getAttribute("data-thread")!));
  const ogId = (await threadSubmits()).find((x) => x.text.includes("502"))!.session;
  expect(ids).toContain(ogId);
  // wait for both thread turns to finish before the next main turn
  await expect.poll(async () => (await tree.getByRole("treeitem").evaluateAll((els) => els.map((e) => e.getAttribute("data-state"))))).toEqual(["done", "done"]);
  const before = (await calls("chat.send")).length;
  const ask = "로그 보니까 14:31부터 keep-alive 리셋이 몰려 있어";
  await mock("mock.answer", { bot: "kami", text: "이건 OG 대시보드 502 스레드에서 이어가는 게 좋겠어요.\n" + fence("omher-thread-route", { thread: ogId }) });
  await send(page, ask);
  const card = page.getByTestId("thread-route");
  await expect(card).toBeVisible();
  await expect(card).toContainText("OG 대시보드 502 원인 찾기");
  await expect(card).toContainText(ask);
  await page.mouse.move(900, 600);
  await shot(page, "route-card");
  // nothing moved yet: only the main-chat send of this turn
  await page.waitForTimeout(300);
  expect((await calls("chat.send")).slice(before).map((c) => c.params.session)).toEqual([undefined]);
  expect(await rawSeen(page)).toBe(false);
  await card.getByTestId("thread-route-send").click();
  await expect.poll(async () => (await calls("chat.send")).slice(before + 1).map((c) => c.params)).toEqual([{ bot: "kami", session: ogId, text: ask }]);
  await expect(page.getByTestId("thread-route-done")).toBeVisible();
  await expect(page.getByTestId("thread-link")).toHaveCount(3);
  await expect(tree.getByRole("treeitem")).toHaveCount(2); // a route never makes a thread
  expect(((await mock("thread.list", { bot: "kami" })).threads as unknown[]).length).toBe(2);
  // the message is in that thread
  await page.getByTestId("thread-link").last().click();
  await expect(page.getByTestId("thread-chat")).toHaveAttribute("data-thread", ogId);
  await expect(page.getByTestId("thread-chat").getByTestId("timeline")).toContainText(ask);
});

/** A real PNG pasted into the main box, as a screenshot from the clipboard arrives. */
async function pastePng(page: Page) {
  await page.getByTestId("composer").evaluate((el, b64) => {
    const d = new DataTransfer();
    d.items.add(new File([Uint8Array.from(atob(b64), (c) => c.charCodeAt(0))], "chart.png", { type: "image/png" }));
    el.dispatchEvent(new ClipboardEvent("paste", { clipboardData: d, bubbles: true, cancelable: true }));
  }, PNG.toString("base64"));
  await expect(page.getByTestId("attach-chip")).toHaveCount(1);
}

test("Send there takes the message's picture into the thread, after a reload too", async ({ page }) => {
  const { tree } = await splitIntoTwo(page);
  const ogId = (await threadSubmits()).find((x) => x.text.includes("502"))!.session;
  await expect.poll(async () => tree.getByRole("treeitem").evaluateAll((els) => els.map((e) => e.getAttribute("data-state")))).toEqual(["done", "done"]);
  await mock("mock.answer", { bot: "kami", text: "그 스레드에서 이어가요.\n" + fence("omher-thread-route", { thread: ogId }) });
  await pastePng(page);
  await send(page, "이거 없어도 되지 않나");
  const card = page.getByTestId("thread-route");
  await expect(card).toBeVisible();
  await expect(card.getByTestId("sent-files").locator("img")).toBeVisible(); // the card shows what goes
  await page.mouse.move(900, 600);
  await shot(page, "route-card-picture");
  await card.getByTestId("thread-route-send").click();
  await expect(page.getByTestId("thread-route-done")).toBeVisible();
  const there = (await calls("chat.attach")).filter((c) => c.params.session === ogId);
  expect(there.map((c) => [c.params.kind, c.params.data_base64])).toEqual([["image", PNG.toString("base64")]]);
  const sent = (await calls("chat.send")).filter((c) => c.params.session === ogId).at(-1)!;
  expect(sent.params.text).toBe("이거 없어도 되지 않나");
  expect(sent.params.attachment_ids).toHaveLength(1);
  await page.getByTestId("thread-link").last().click();
  const picture = page.getByTestId("thread-chat").getByTestId("sent-files").locator("img");
  await expect(picture).toBeVisible();
  await shot(page, "route-thread-picture");
  await page.reload();
  await tree.locator(`[data-thread="${ogId}"]`).first().click();
  await expect(page.getByTestId("thread-chat").getByTestId("sent-files").locator("img")).toBeVisible();
});

test("Reply from a thread link sends only to that thread, Escape keeps the text, main draft stays", async ({ page }) => {
  const { tree, links } = await splitIntoTwo(page);
  await expect.poll(async () => tree.getByRole("treeitem").evaluateAll((els) => els.map((e) => e.getAttribute("data-state")))).toEqual(["done", "done"]);
  const targetId = await links.nth(0).getAttribute("data-thread");
  expect(targetId).toBeTruthy();
  const mainBox = page.getByTestId("composer");
  await mainBox.fill("main draft stays");
  const before = (await calls("chat.send")).length;

  const replyBtn = page.getByTestId("thread-link-reply-btn").first();
  await expect(replyBtn).toBeVisible();
  await replyBtn.click();
  const form = page.getByTestId("thread-link-reply").first();
  await expect(form).toBeVisible();
  await expect(form).toContainText("To thread: OG 대시보드 502 원인 찾기");
  const input = form.getByTestId("thread-link-reply-input");
  await input.fill("also translate the error message");
  const ime = await input.evaluate((el) => {
    el.dispatchEvent(new CompositionEvent("compositionstart", { bubbles: true }));
    const key = (key: string, isComposing: boolean) => {
      const event = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, isComposing });
      if (!isComposing) Object.defineProperty(event, "keyCode", { value: 229 });
      el.dispatchEvent(event);
      return event.defaultPrevented;
    };
    const escape = key("Escape", true);
    const enter = key("Enter", true);
    el.dispatchEvent(new CompositionEvent("compositionend", { bubbles: true }));
    // WebKit can send the committing Enter after compositionend, still in the same task.
    return { escape, enter, webkitEnter: key("Enter", false) };
  });
  expect(ime).toEqual({ escape: false, enter: true, webkitEnter: true });
  await expect(input).toBeFocused();
  await expect(input).toHaveValue("also translate the error message");
  expect(await calls("chat.send")).toHaveLength(before);
  await input.press("Escape");
  await expect(form).toHaveCount(0);
  await expect(replyBtn).toBeFocused();
  await expect(mainBox).toHaveValue("main draft stays");

  await replyBtn.click();
  await expect(input).toHaveValue("also translate the error message");
  await input.press("Enter");
  await expect.poll(async () => (await calls("chat.send")).slice(before).map((c) => c.params)).toEqual([
    { bot: "kami", session: targetId, text: "also translate the error message" },
  ]);
  await expect(page.getByTestId("thread-link-reply-status").first()).toContainText("Sent to OG 대시보드 502 원인 찾기");
  await expect(replyBtn).toBeFocused();
  await expect(mainBox).toHaveValue("main draft stays");
  expect((await calls("chat.send")).slice(before).every((c) => c.params.session === targetId)).toBe(true);
  await expect(links).toHaveCount(2);
});

test("Keep here moves nothing; a simple answer opens nothing; a route to an unknown id shows no card", async ({ page }) => {
  await setup(page);
  // a simple question: answered directly, no block, no thread
  await mock("mock.answer", { bot: "kami", text: "지금은 14:32예요." });
  await send(page, "지금 몇 시야?");
  await expect(page.getByTestId("timeline")).toContainText("지금은 14:32예요.");
  await expect(page.getByTestId("thread-link")).toHaveCount(0);
  // a route to an id that is not an open thread: no card, nothing moves
  await mock("mock.answer", { bot: "kami", text: "그 스레드 이야기예요.\n" + fence("omher-thread-route", { thread: "stored-th-404" }) });
  await send(page, "그거 이어서 해줘");
  await expect(page.getByTestId("timeline")).toContainText("그 스레드 이야기예요.");
  await page.waitForTimeout(300);
  await expect(page.getByTestId("thread-route")).toHaveCount(0);
  // a real thread, then a route to it: Keep here closes the card and sends nothing
  const { threads } = await mock("mock.threads", { bot: "kami", threads: [{ title: "Nightly 빌드 실패 원인", ago: 60 }] });
  await expect(page.getByTestId("threads-kami").getByRole("treeitem")).toHaveCount(1);
  const before = (await calls("chat.send")).length;
  await mock("mock.answer", { bot: "kami", text: "Nightly 스레드 이야기 같아요.\n" + fence("omher-thread-route", { thread: threads[0] }) });
  await send(page, "캐시 키 바꾼 뒤로 다시 깨졌어");
  await page.getByTestId("thread-route-keep").click();
  await expect(page.getByTestId("thread-route-done")).toContainText(/Kept here|여기 뒀어요/);
  await page.waitForTimeout(300);
  expect((await calls("chat.send")).slice(before).map((c) => c.params.session)).toEqual([undefined]);
  expect(((await mock("thread.list", { bot: "kami" })).threads as unknown[]).length).toBe(1);
  expect(await rawSeen(page)).toBe(false);
});

test("the bot's task is its card, not my bubble; the row says Kami; a link line is live; a 4th block says so", async ({ page }) => {
  await setup(page);
  const blocks = [0, 1, 2, 3].map((n) => fence("omher-thread", { title: `일 ${n + 1}`, task: `요청자가 원하는 것: 일 ${n + 1}을 한다.` }));
  await mock("mock.answer", { bot: "kami", text: ["네 갈래예요.", "", ...blocks].join("\n") });
  await send(page, MAIN_ASK);
  const tree = page.getByTestId("threads-kami");
  await expect(tree.getByRole("treeitem")).toHaveCount(3);
  // the fourth block opened nothing, and the main chat says which
  await expect(page.getByTestId("system-line")).toContainText(/일 4/);
  // each task went with the person's words, marked as the bot's
  const raw = (await threadSubmits()).map((x) => x.raw);
  expect(raw[0]).toBe(`[omher split]\n요청자가 원하는 것: 일 1을 한다.\n\n[omher] Handed over from the main chat. The user's own words there: "${MAIN_ASK}"`);
  // the link line carries the thread's state mark, and once the thread answered, its last line
  const link = page.getByTestId("thread-link").first();
  await expect(link.getByTestId("thread-glyph")).toHaveCount(1);
  await expect.poll(async () => tree.getByRole("treeitem").evaluateAll((els) => els.map((e) => e.getAttribute("data-state")))).toEqual(["done", "done", "done"]);
  await expect(link.getByTestId("thread-glyph")).toHaveAttribute("data-state", "done");
  await expect(link.getByTestId("thread-link-sub")).toContainText("Kami:");
  // every row is marked as opened by the bot
  await expect(tree.getByTestId("thread-by-bot")).toHaveCount(3);
  // the thread opens on the bot's card: the task, the person's words, no Read, no right bubble
  await link.click();
  const chat = page.getByTestId("thread-chat");
  const card = chat.getByTestId("split-task");
  await expect(card).toBeVisible();
  await expect(card.getByTestId("split-task-from")).toContainText("Kami");
  await expect(card.getByTestId("split-task-asked")).toContainText(MAIN_ASK);
  await expect(chat.locator(".row-user")).toHaveCount(0);
  await expect(card.getByTestId("split-task-body")).toHaveCount(0);
  await card.getByTestId("split-task-more").click();
  await expect(card.getByTestId("split-task-body")).toContainText("일 1을 한다");
  // the person's words lead back to that message in the main chat
  await card.getByTestId("split-task-asked-open").click();
  await expect(page.getByTestId("thread-chat")).toHaveCount(0);
  await expect(page.locator(".row-user.lit")).toHaveCount(1);
  expect(await rawSeen(page)).toBe(false);
});

test("typed into a thread the bot just opened: steered into the task's turn, never sent ahead of it", async ({ page }) => {
  await setup(page);
  // the thread's own turn (the task's) runs until the test ends; the recorded main answer still plays
  await mock("mock.manual", { bot: "kami" });
  await mock("mock.answer", { bot: "kami", text: ["하나로 할게요.", "", fence("omher-thread", { title: "로그 원인", task: "로그에서 원인을 찾아라" })].join("\n") });
  await send(page, "로그 원인 찾아줘");
  const tree = page.getByTestId("threads-kami");
  await expect(tree.getByRole("treeitem")).toHaveCount(1);
  await page.getByTestId("thread-link").first().click();
  await expect(page.getByTestId("thread-chat").getByTestId("split-task")).toBeVisible();
  const id = (await threadSubmits())[0].session;
  // the task went first; what I type now never goes as a new message ahead of or beside it
  await send(page, "로그는 /var/log/og 에 있어");
  await expect.poll(async () => (await calls("chat.steer")).map((c) => c.params)).toEqual([{ bot: "kami", session: id, text: "로그는 /var/log/og 에 있어" }]);
  expect((await calls("chat.send")).filter((c) => c.params.session === id)).toEqual([]);
  expect((await threadSubmits()).map((x) => x.session)).toEqual([id]);
});
