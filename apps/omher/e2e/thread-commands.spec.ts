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
