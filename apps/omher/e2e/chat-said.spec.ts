// A message the person sent from another device shows in this app's chat too. Each device runs its own bridge, and a
// turn's events carried only the bot's answer: a message sent from the phone left the desktop chat with the answer and
// no question above it until the chat was read again.
// 1. sent from another device: one bubble of the person's, above the answer, and still one after a reload;
// 2. sent from this app: drawn when typed, never a second time.
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

/** One op over its own socket: to the bridge, a page of another device. */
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

async function setup(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("composer")).toBeEnabled();
}

/** Whether the first bubble of `text` reads above the chat's last answer. */
const aboveLastAnswer = (page: Page, text: string) =>
  page.evaluate((t) => {
    const mine = [...document.querySelectorAll('[data-testid="bubble-user"]')].find((el) => el.textContent?.includes(t));
    const answers = document.querySelectorAll('[data-testid="bubble-bot"]');
    const last = answers[answers.length - 1];
    return !!mine && !!last && !!(mine.compareDocumentPosition(last) & Node.DOCUMENT_POSITION_FOLLOWING);
  }, text);

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("a message sent from another device shows once, above its answer, also after a reload", async ({ page }) => {
  await setup(page);
  const mine = page.getByTestId("bubble-user").filter({ hasText: "Sent from my phone" });
  await expect(page.getByTestId("bubble-bot").first()).toBeVisible(); // the chat's history is drawn
  await expect(mine).toHaveCount(0);

  await mock("mock.answer", { bot: "kami", text: "Heard you from the phone." });
  await mock("chat.send", { bot: "kami", text: "Sent from my phone" });
  await expect(mine).toHaveCount(1);
  // the bot has it: it reads as taken, not as still on its way
  await expect(mine.getByTestId("bubble-clock")).toHaveCount(0);
  await expect(page.getByTestId("bubble-bot").filter({ hasText: "Heard you from the phone." })).toHaveCount(1, { timeout: 15_000 });
  expect(await aboveLastAnswer(page, "Sent from my phone")).toBe(true);

  await page.reload();
  await expect(page.getByTestId("bubble-bot").filter({ hasText: "Heard you from the phone." })).toHaveCount(1);
  await expect(mine).toHaveCount(1);
  expect(await aboveLastAnswer(page, "Sent from my phone")).toBe(true);
});

test("a message sent from this app is drawn once", async ({ page }) => {
  await setup(page);
  await mock("mock.answer", { bot: "kami", text: "Heard you here." });
  const box = page.getByTestId("composer");
  await box.fill("Typed right here");
  await box.press("Enter");
  await expect(page.getByTestId("bubble-bot").filter({ hasText: "Heard you here." })).toHaveCount(1, { timeout: 15_000 });
  await expect(page.getByTestId("bubble-user").filter({ hasText: "Typed right here" })).toHaveCount(1);
});
