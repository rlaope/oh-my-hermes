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
const answer = (id: string, text: string) => mock("mock.emit", { events: [
  { event: "message", bot: "kami", id, text, reply_stamp: id.padStart(64, "a") },
] });

test("thread replies quote the selected answer, survive reopen, and leave drafts behind on switch", async ({ page }) => {
  const stamp = "a".repeat(64);
  const { threads: [one, two] } = await mock("mock.threads", { bot: "kami", threads: [
    { title: "Gateway", messages: [["user", "Check the gateway"], ["assistant", "Keep the retry limit", stamp],
      ["user", "Anything else?"], ["assistant", "Keep the timeout too", "b".repeat(64)]] },
    { title: "Unrelated" },
  ] });
  await page.goto("/");
  const open = (id: string) => page.getByTestId(`thread-row-${id}`).getByTestId("thread-open").click();
  await open(one);
  const thread = page.getByTestId("thread-chat");
  const source = thread.locator(`[data-answer="seed-${one}-1"]`);
  const pick = source.getByTestId("message-reply");
  const tag = thread.getByTestId("reply-tag");
  const box = thread.getByTestId("composer");
  await expect(source).toContainText("Keep the retry limit");
  await source.hover();
  if (SHOTS) {
    mkdirSync(SHOTS, { recursive: true });
    await thread.screenshot({ path: join(SHOTS, "thread-actions.png"), animations: "disabled" });
  }
  await expect(pick).toBeVisible({ timeout: 2000 });
  await pick.click();
  await expect(box).toBeFocused();
  await expect(tag).toContainText("Kami · Keep the retry limit");
  if (SHOTS) await thread.screenshot({ path: join(SHOTS, "thread-quote.png"), animations: "disabled" });
  await say(page, "Keep that limit");
  await expect.poll(async () => (await calls("chat.send")).length).toBe(1);
  expect((await calls("chat.send"))[0].params).toMatchObject({ bot: "kami", session: one, text: "Keep that limit",
    message_reply: { id: `seed-${one}-1`, stamp } });
  await expect(thread.getByTestId("sent-reply")).toContainText("Kami · Keep the retry limit");

  await pick.click();
  await box.fill("Draft stays in Gateway");
  await open(two);
  await expect(thread).toHaveAttribute("data-thread", two);
  await expect(tag).toHaveCount(0);
  await expect(box).toHaveValue("");
  await open(one);
  await expect(thread).toHaveAttribute("data-thread", one);
  await expect(tag).toHaveCount(0);
  await expect(box).toHaveValue("Draft stays in Gateway");
  await page.reload();
  await open(one);
  await expect(thread.getByTestId("sent-reply")).toContainText("Kami · Keep the retry limit");
});
for (const first of [true, false]) test(`reply to A across B: select first ${first}`, async ({ page }) => {
  await running(page);
  const box = page.getByTestId("composer");
  await answer("101", "**저장 화면 개선**\n\n변경을 반영할까요?");
  const pick = page.getByTestId("message-reply").first();
  await expect(pick).toBeAttached({ timeout: 2500 });
  if (first) await pick.click();
  await box.fill("진행해 주세요");
  await box.press("ArrowLeft");
  await answer("102", "**내보내기**\n\n변경을 반영할까요?");
  if (!first) await pick.press("Enter");
  await expect(box).toBeFocused();
  expect(await box.evaluate((el: HTMLTextAreaElement) => el.selectionStart)).toBe(6);
  await expect(page.getByTestId("reply-tag")).toContainText("저장 화면 개선");
  await box.press("Enter");
  await expect(held(page, "진행해 주세요")).toBeVisible();
  await expect(page.getByTestId("reply-tag")).toHaveCount(0);
  expect(await calls("chat.steer")).toHaveLength(0);
  if (first) {
    await page.getByTestId("bot-friren").click();
    await expect(page.getByTestId("bot-friren")).toHaveAttribute("aria-current", "true");
    await expect(page.getByTestId("sent-reply")).toHaveCount(0);
  }
  await endTurn();
  await expect.poll(sent).toEqual(["Refactor the gateway retry code", "진행해 주세요"]);
  expect((await calls("chat.send"))[1].params).toMatchObject({ bot: "kami", message_reply: { id: "101" } });
  if (first) await page.getByTestId("bot-kami").click();
  await expect(page.getByTestId("sent-reply")).toContainText("저장 화면 개선");
});

test("a pending Bot Chat reply stays separate from a direct thread handover", async ({ page }) => {
  const { threads: [id] } = await mock("mock.threads", { bot: "kami", threads: [{ title: "Plan", cwd: "/work/demo" }] });
  await mock("mock.projects", { bot: "kami", projects: [{ id: "demo", name: "Demo", path: "/work/demo", folders: ["/work/demo"] }], session_projects: { [id]: "demo" } });
  await running(page);
  await answer("101", "Use the existing file format?");
  await page.getByTestId("message-reply").first().click();
  const command = "/handover Test the save flow";
  await say(page, command);
  await expect(page.getByTestId("attach-error")).toBeVisible();
  await expect(page.getByTestId("reply-tag")).toBeVisible();
  await expect(page.getByTestId("composer")).toHaveValue(command);
  expect(await calls("thread.handover")).toHaveLength(0);

  await page.getByTestId(`thread-row-${id}`).click();
  const thread = page.getByTestId("thread-chat");
  await expect(thread.getByTestId("reply-tag")).toHaveCount(0);
  await thread.getByTestId("composer").fill(command);
  await thread.getByTestId("composer").press("Enter");
  await expect(thread.getByTestId("handover-receipt").first()).toBeVisible();
  expect((await calls("thread.handover")).filter(c => c.params.text).map(c => c.params.text)).toEqual([command]);

  await page.getByTestId("thread-back").click();
  await expect(page.getByTestId("reply-tag")).toBeVisible();
  await expect(page.getByTestId("composer")).toHaveValue(command);
  await say(page, "Keep it");
  await endTurn();
  await expect.poll(sent).toEqual(["Refactor the gateway retry code", "Keep it"]);
  expect((await calls("chat.send"))[1].params.message_reply.id).toBe("101");
  expect(await calls("chat.steer")).toHaveLength(0);
});

test("switching bot chats discards an unsent reply but keeps the text draft", async ({ page }) => {
  await running(page);
  await answer("101", "Only in Kami's chat");
  await page.getByTestId("message-reply").first().click();
  const tag = page.getByTestId("reply-tag");
  const box = page.getByTestId("composer");
  const text = "Continue with the update";
  await expect(tag).toContainText("Only in Kami's chat");
  await box.fill(text);

  await page.getByTestId("bot-friren").click();
  await expect(page.getByTestId("bot-friren")).toHaveAttribute("aria-current", "true");
  await expect(box).toBeEditable();
  await expect(tag).toHaveCount(0);
  await say(page, text);
  await expect.poll(async () => (await calls("chat.send")).length).toBe(2);
  expect((await calls("chat.send"))[1].params).toEqual({ bot: "friren", text });
  await expect(page.getByTestId("sent-reply")).toHaveCount(0);

  await page.getByTestId("bot-kami").click();
  await expect(box).toHaveValue(text);
  await expect(tag).toHaveCount(0);
});

test("canceling a reply sends the unchanged draft without the reference", async ({ page }) => {
  await running(page);
  await answer("101", "Answer to quote");
  await endTurn();
  await expect(page.getByTestId("stop")).toHaveCount(0);
  await page.getByTestId("message-reply").first().click();
  const box = page.getByTestId("composer");
  const text = "Continue with the update";
  await box.fill(text);
  await expect(page.getByTestId("reply-tag")).toContainText("Answer to quote");
  await page.getByTestId("reply-remove").click();
  await expect(page.getByTestId("reply-tag")).toHaveCount(0);
  await expect(box).toHaveValue(text);
  await box.press("Enter");
  await expect.poll(sent).toEqual(["Refactor the gateway retry code", text]);
  expect((await calls("chat.send"))[1].params).toEqual({ bot: "kami", text });
  await expect(page.getByTestId("sent-reply")).toHaveCount(0);
});

test("stages a removable excerpt chip without changing the current draft or sending", async ({ page }) => {
  await running(page);
  await answer("101", "Before **selected words** after.\n\nAnother paragraph.");
  await endTurn();
  const box = page.getByTestId("composer");
  await box.fill("Can you clarify?");
  const bold = page.locator('[data-answer="101"] strong', { hasText: "selected words" });
  const selectWords = () => bold.evaluate(el => {
    const range = document.createRange();
    range.selectNodeContents(el);
    const selection = window.getSelection()!;
    selection.removeAllRanges();
    selection.addRange(range);
  });
  await selectWords();
  const quote = page.getByRole("button", { name: "Quote selection" });
  await expect(quote).toBeInViewport();
  if (SHOTS) {
    mkdirSync(SHOTS, { recursive: true });
    await page.screenshot({ path: join(SHOTS, "quote-selection.png") });
  }
  const rect = await bold.boundingBox();
  expect((await quote.boundingBox())!.y).toBeLessThan(rect!.y);
  await quote.click();
  await expect(box).toBeFocused();
  const chip = page.getByTestId("reply-tag");
  await expect(chip.getByRole("button", { name: "1 quote" })).toBeVisible();
  expect(await chip.locator("strong").evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  await expect(chip.getByRole("tooltip", { includeHidden: true })).toHaveText("selected words");
  await expect(box).toHaveValue("Can you clarify?");
  if (SHOTS) await page.screenshot({ path: join(SHOTS, "quote-composer.png") });
  await expect(quote).toHaveCount(0);
  expect(await sent()).toEqual(["Refactor the gateway retry code"]);

  await page.getByTestId("reply-remove").click();
  await expect(chip).toHaveCount(0);
  await expect(box).toHaveValue("Can you clarify?");
  await selectWords();
  await quote.click();
  await page.getByTestId("bot-friren").click();
  await expect(box).toHaveValue("");
  await expect(chip).toHaveCount(0);
  await page.getByTestId("bot-kami").click();
  await expect(box).toHaveValue("Can you clarify?");
  await expect(chip).toHaveCount(0);
  await selectWords();
  await quote.click();
  await box.press("Enter");
  await expect.poll(sent).toEqual(["Refactor the gateway retry code", "Can you clarify?"]);
  expect((await calls("chat.send"))[1].params).toMatchObject({ bot: "kami", message_reply: { id: "101", excerpt: "selected words" } });
  await expect(chip).toHaveCount(0);
  await expect(page.getByTestId("sent-reply")).toContainText("selected words");
  await expect(page.getByTestId("sent-reply")).not.toContainText("Another paragraph");
});

test("selection across answers has no quote action, and Escape dismisses a single-answer selection", async ({ page }) => {
  await running(page);
  await answer("101", "First eligible answer");
  await answer("102", "Second eligible answer");
  await endTurn();
  const first = page.locator('[data-answer="101"] [data-quotable-answer] p');
  const last = page.locator('[data-answer="102"] [data-quotable-answer] p');
  await expect(last).toBeVisible();
  const quote = page.getByRole("button", { name: "Quote selection" });
  await first.evaluate(el => {
    const range = document.createRange();
    range.selectNodeContents(el);
    const s = window.getSelection()!;
    s.removeAllRanges();
    s.addRange(range);
  });
  await expect(quote).toBeVisible();
  await last.evaluate(el => window.getSelection()!.extend(el, el.childNodes.length));
  await expect(quote).toHaveCount(0);
  await last.evaluate(el => {
    const range = document.createRange();
    range.selectNodeContents(el);
    const s = window.getSelection()!;
    s.removeAllRanges();
    s.addRange(range);
  });
  await quote.press("Escape");
  await expect(quote).toHaveCount(0);
  await expect(page.getByTestId("composer")).toHaveValue("");
});

for (const theme of ["dark", "light"]) test(`reply keys, files and preview in ${theme}`, async ({ page }) => {
  await page.addInitScript(t => {
    localStorage.setItem("omher.theme", t);
    localStorage.setItem("omher.lang", "ko");
  }, theme);
  await running(page);
  await answer("101", "**설정 화면 개선**\n\n기본값을 유지할까요?");
  const box = page.getByTestId("composer");
  const tag = page.getByTestId("reply-tag");
  const pick = page.getByTestId("message-reply");
  await pick.first().click();
  await box.fill("네");
  await box.press("Backspace");
  await box.dispatchEvent("keydown", { key: "Backspace", repeat: true });
  for (const key of ["Backspace", "Escape", "Enter"]) await box.dispatchEvent("keydown", { key, isComposing: true });
  await expect(tag).toBeVisible();
  await box.press("Backspace");
  await expect(tag).toHaveCount(0);
  await pick.first().press("Enter");
  await box.fill("기본값 유지해 주세요.");
  await box.press("Escape");
  await expect(tag).toHaveCount(0);
  expect(await calls("chat.interrupt")).toHaveLength(0);
  await pick.first().click();
  await page.getByTestId("reply-remove").click();
  await expect(box).toHaveValue("기본값 유지해 주세요.");
  const dt = await page.evaluateHandle(() => {
    const d = new DataTransfer();
    d.items.add(new File(["sample"], "sample.txt", { type: "text/plain" }));
    return d;
  });
  for (const name of ["dragenter", "dragover", "drop"]) await page.locator(".pane").dispatchEvent(name, { dataTransfer: dt });
  await expect(page.getByTestId("attach-chips")).toBeVisible();
  await pick.first().click();
  await answer("102", "**" + "긴 작업 이름과 확인 요청 ".repeat(6) + "**\n\n" + "수정 사항을 함께 검토할까요? ".repeat(6));
  await pick.nth(1).click();
  await expect(tag).toContainText("긴 작업 이름");
  await tag.locator("button").first().focus();
  await expect(tag.getByRole("tooltip")).toBeVisible();
  await tag.locator("button").first().press("Enter");
  await expect(page.locator('[data-answer="102"].lit')).toBeAttached();
  await box.focus();
  await page.mouse.move(5, 5);
  await expect(page.getByTestId("attach-chips")).toBeVisible();
  await expect(box).toHaveValue("기본값 유지해 주세요.");
  if (SHOTS) {
    mkdirSync(SHOTS, { recursive: true });
    await page.screenshot({ path: join(SHOTS, `${theme}.png`) });
    await page.keyboard.press(process.platform === "darwin" ? "Meta+b" : "Control+Shift+b");
    await expect(page.locator(".window")).toHaveAttribute("data-sidebar-hidden", "true");
    await page.setViewportSize({ width: 560, height: 780 });
    await expect(tag).toBeVisible();
    await expect(page.getByTestId("reply-remove")).toBeInViewport();
    await page.screenshot({ path: join(SHOTS, `${theme}-narrow.png`), animations: "disabled" });
  }
  await box.press("Enter");
  await endTurn();
  await expect.poll(async () => (await calls("chat.send")).length).toBe(2);
  expect((await calls("chat.send"))[1].params.message_reply.id).toBe("102");
  expect(await calls("chat.steer")).toHaveLength(0);
});
