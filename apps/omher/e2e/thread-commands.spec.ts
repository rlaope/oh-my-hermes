// A bot's thread takes `/` and `$` as its main chat does (src/threads/ThreadChat.tsx), against the mock bridge:
// `/` lists Hermes' commands and `$` the bot's skills (both are the bot's, read under its own name, not the thread's
// `fold:` key), and a `$skill` token sent from the thread goes out hoisted as `/skill` to that thread's session.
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
      if (msg.id === "tc1") res(msg);
    };
    ws.send(JSON.stringify({ id: "tc1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}
type Call = { op: string; params: Record<string, any> };
const calls = async (op: string): Promise<Record<string, any>[]> =>
  ((await mock("mock.calls")).calls as Call[]).filter((c) => c.op === op).map((c) => c.params);

async function openThread(page: Page) {
  const { threads } = await mock("mock.threads", { bot: "kami", threads: [{ title: "Release notes draft", ago: 3600 }] });
  await page.goto("/");
  const thread = (threads as string[])[0];
  await page.getByTestId(`thread-row-${thread}`).click();
  await expect(page.getByTestId("thread-chat")).toHaveAttribute("data-thread", thread);
  await expect(page.getByTestId("composer")).toBeEnabled();
  await page.getByTestId("composer").click();
  return thread;
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("`/` in a thread opens Hermes' commands, read for the bot", async ({ page }) => {
  await openThread(page);
  await page.getByTestId("composer").pressSequentially("/");
  await expect(page.getByTestId("command-picker")).toBeVisible();
  await expect(page.getByTestId("command-option").first()).toBeVisible();
  expect((await calls("commands.list")).map((c) => c.bot)).toEqual(["kami"]);
});

test("`$` in a thread lists the bot's skills; a token sent there goes out as /skill to that thread", async ({ page }) => {
  const thread = await openThread(page);
  const box = page.getByTestId("composer");
  await box.pressSequentially("fix this $pl");
  await expect(page.getByTestId("skill-picker")).toBeVisible();
  await page.keyboard.press("Enter");
  await expect(box).toHaveValue("fix this $plan ");
  await box.pressSequentially("now");
  await page.getByTestId("send").click();
  await expect.poll(async () => (await calls("chat.send")).at(-1)).toMatchObject({ bot: "kami", session: thread, text: "/plan fix this now" });
  expect((await calls("skills.list")).map((c) => c.bot)).toEqual(["kami"]);
});

/** A `$plan` and a pasted file together: Hermes takes no files with a slash command, so the box says so and nothing goes out. */
async function skillWithFile(page: Page) {
  const box = page.getByTestId("composer");
  const rows = await page.getByTestId("bubble-user").count();
  await box.pressSequentially("fix this $plan");
  await expect(page.getByTestId("skill-picker")).toBeVisible();
  await page.keyboard.press("Enter");
  await box.evaluate((el) => {
    const d = new DataTransfer();
    d.items.add(new File(["clip"], "pasted.png", { type: "image/png" }));
    el.dispatchEvent(new ClipboardEvent("paste", { clipboardData: d, bubbles: true, cancelable: true }));
  });
  await expect(page.getByTestId("attach-chip")).toHaveCount(1);
  await box.press("Enter");
  await expect(page.getByTestId("attach-error")).toHaveText(/skill cannot run with a file/);
  // the message and the file stay in the box; no row, no attach, no send
  await expect(box).toHaveValue("fix this $plan ");
  await expect(page.getByTestId("attach-chip")).toHaveCount(1);
  expect(await calls("chat.attach")).toEqual([]);
  expect(await calls("chat.send")).toEqual([]);
  await expect(page.getByTestId("bubble-user")).toHaveCount(rows);
  // the file goes: the refusal is about it, so it goes too; the text then sends hoisted and nothing red is left
  await page.getByTestId("attach-chip").getByTestId("attach-remove").click();
  await expect(page.getByTestId("attach-error")).toHaveCount(0);
  await box.press("Enter");
  await expect.poll(async () => (await calls("chat.send")).at(-1)?.text).toBe("/plan fix this");
  expect((await calls("chat.send")).at(-1)).not.toHaveProperty("attachment_ids");
  await expect(page.getByTestId("attach-error")).toHaveCount(0);
}

test("the refusal goes away with a text edit too", async ({ page }) => {
  await openThread(page);
  const box = page.getByTestId("composer");
  await box.pressSequentially("fix $pl");
  await expect(page.getByTestId("skill-picker")).toBeVisible();
  await page.keyboard.press("Enter");
  await box.evaluate((el) => {
    const d = new DataTransfer();
    d.items.add(new File(["clip"], "pasted.png", { type: "image/png" }));
    el.dispatchEvent(new ClipboardEvent("paste", { clipboardData: d, bubbles: true, cancelable: true }));
  });
  await box.press("Enter");
  await expect(page.getByTestId("attach-error")).toBeVisible();
  await box.pressSequentially(" now");
  await expect(page.getByTestId("attach-error")).toHaveCount(0);
});

test("a $skill with a file in a thread is stopped in the box, nothing is attached or sent", async ({ page }) => {
  await openThread(page);
  await skillWithFile(page);
});

test("a $skill with a file in the bot's main chat is stopped the same way", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("composer")).toBeEnabled();
  await page.getByTestId("composer").click();
  await skillWithFile(page);
});
