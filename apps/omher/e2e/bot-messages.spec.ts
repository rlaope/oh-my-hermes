// A bot's message to another bot (BOUNDARY rule 59), against the mock bridge's round trip (mock-bridge.mjs
// mock.botAsk -> mock.botDeliver -> mock.botAnswer, and mock.processDone): in the sender's chat the card names the
// teammate and the message, goes to working when the teammate's turn runs and takes the reply on the wake, with one
// quiet line and no bubble of the person's; the teammate's chat shows the message as from the sender bot; both read the
// same from history after a reload; an ordinary background process is one quiet line.
//
// The mock sends the events and rows the real bridge makes (bridge/tests/test_bot_messages.py pins the bridge side), so
// this covers the page. OMHER_SHOTS=<dir> saves the screenshots (light theme, 1280x760, English).
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS;
const MESSAGE = "Please check the release notes draft and reply with the single word pong when you have read it.";
const EXPECTING = "The single word: pong";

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

async function shot(page: Page, name: string) {
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png` });
}

async function openBot(page: Page, name: string) {
  await page.getByTestId(`bot-${name}`).click();
  await expect(page.getByTestId(`bot-${name}`)).toHaveAttribute("aria-current", "true");
}

/** The sender's turn that called message_agent ended: its card has the delivery, its answer shows. */
async function sentTurnEnded(page: Page, delivery: string) {
  await expect(page.getByTestId("bot-ask")).toHaveAttribute("data-delivery", delivery);
  await expect(page.getByTestId("bubble-bot").filter({ hasText: "I sent OMH TUI the message" })).toBeVisible();
  await expect(page.locator("[data-testid=activity][data-state=done]")).toHaveCount(1);
}

/** The sender (Hermes, the default profile) messages OMH TUI; returns the delivery id. */
async function roundTrip(page: Page): Promise<string> {
  const { delivery_id } = await mock("mock.botAsk", { bot: "default", to: "omh-tui", message: MESSAGE, expecting: EXPECTING });
  const card = page.getByTestId("bot-ask");
  await expect(card).toHaveAttribute("data-state", "sent");
  await sentTurnEnded(page, delivery_id);
  await mock("mock.botDeliver", { delivery_id });
  await expect(card).toHaveAttribute("data-state", "working");
  await mock("mock.botAnswer", { delivery_id, reply: "pong" });
  await expect(card).toHaveAttribute("data-state", "answered");
  return delivery_id;
}

test.beforeEach(async ({ page }) => {
  await mock("mock.reset");
  // the sender's chat starts empty, so what the round trip draws is all there is
  await mock("mock.clearHistory", { bot: "default" });
  await page.setViewportSize({ width: 1280, height: 760 });
  await page.addInitScript(() => {
    localStorage.setItem("omher.theme", "light");
    localStorage.setItem("omher.lang", "en");
  });
  await page.goto("/");
  await openBot(page, "default");
});

test("the sender's card: sent, working, answered, then one quiet line and no bubble of the person's", async ({ page }) => {
  const mine = await page.getByTestId("bubble-user").count();
  const { delivery_id } = await mock("mock.botAsk", { bot: "default", to: "omh-tui", message: MESSAGE, expecting: EXPECTING });
  const card = page.getByTestId("bot-ask");
  await expect(card).toHaveAttribute("data-state", "sent");
  await expect(card.getByTestId("bot-ask-title")).toHaveText("Hermes asked OMH TUI");
  await expect(card.getByTestId("bot-ask-text")).toHaveText(MESSAGE);
  await expect(card.getByTestId("bot-ask-expect")).toHaveText(`Reply needed: ${EXPECTING}`);
  await expect(card.getByTestId("bot-ask-state")).toHaveText("Sent");
  await expect(card).toHaveAttribute("data-target", "omh-tui");
  await sentTurnEnded(page, delivery_id);

  await mock("mock.botDeliver", { delivery_id });
  await expect(card).toHaveAttribute("data-state", "working");
  await expect(card.getByTestId("bot-ask-state")).toHaveText("OMH TUI is working on it");

  await mock("mock.botAnswer", { delivery_id, reply: "pong" });
  await expect(card).toHaveAttribute("data-state", "answered");
  await expect(card.getByTestId("bot-ask-reply-text")).toHaveText("pong");
  await expect(page.getByTestId("bot-reply-line")).toHaveText("OMH TUI answered");
  await expect(page.getByTestId("bubble-bot").last()).toHaveText(/OMH TUI answered: pong/);
  // the wake is no message of the person's: no new bubble, and no notification text anywhere
  await expect(page.getByTestId("bubble-user")).toHaveCount(mine);
  const all = await page.getByTestId("timeline").innerText();
  for (const leak of ["IMPORTANT", "bot_mode_dm", "--run-delivery", "Message from", "INTERNAL NOTIFICATION"]) expect(all).not.toContain(leak);
  // the follow-up turn the wake started has ended; it ran no tool, so it leaves no line of its own
  await expect(page.locator("[data-testid=activity][data-state=live]")).toHaveCount(0);
  await expect(page.locator("[data-testid=activity][data-state=done]")).toHaveCount(1);
  await shot(page, "sender-card-answered");
});

test("the teammate's chat shows the message as from the sender bot, not as the person's", async ({ page }) => {
  await roundTrip(page);
  await page.getByTestId("bot-ask-open").click();
  await expect(page.getByTestId("bot-omh-tui")).toHaveAttribute("aria-current", "true");
  const inbox = page.getByTestId("bot-in");
  await expect(inbox).toBeVisible();
  await expect(inbox).toHaveAttribute("data-from", "default");
  await expect(inbox.getByTestId("bot-in-from")).toContainText("Hermes");
  await expect(inbox.getByTestId("bot-in-text")).toHaveText(MESSAGE);
  await expect(inbox.getByTestId("bot-in-expect")).toHaveText(`Reply needed: ${EXPECTING}`);
  await expect(page.getByTestId("bubble-user").filter({ hasText: MESSAGE })).toHaveCount(0);
  await expect(page.getByTestId("bubble-bot").filter({ hasText: "pong" })).toHaveCount(1);
  await shot(page, "target-incoming");
  // its link goes back to the sender's chat
  await inbox.getByTestId("bot-in-open").click();
  await expect(page.getByTestId("bot-default")).toHaveAttribute("aria-current", "true");
});

test("both chats read back from history the same after a reload", async ({ page }) => {
  await roundTrip(page);
  await page.reload();
  await openBot(page, "default");
  const card = page.getByTestId("bot-ask");
  await expect(card).toHaveCount(1);
  await expect(card).toHaveAttribute("data-state", "answered");
  await expect(card.getByTestId("bot-ask-title")).toHaveText("Hermes asked OMH TUI");
  await expect(card.getByTestId("bot-ask-reply-text")).toHaveText("pong");
  await expect(page.getByTestId("bot-reply-line")).toHaveText("OMH TUI answered");
  await expect(page.getByTestId("bubble-user")).toHaveCount(0);
  await openBot(page, "omh-tui");
  await expect(page.getByTestId("bot-in")).toHaveAttribute("data-from", "default");
  await expect(page.getByTestId("bot-in-text")).toHaveText(MESSAGE);
  await expect(page.getByTestId("bubble-user")).toHaveCount(0);
});

test("an ordinary background process that finished is one quiet line, live and from history", async ({ page }) => {
  const mine = await page.getByTestId("bubble-user").count();
  await mock("mock.processDone", { bot: "default", state: "failed", exit: 2 });
  const line = page.getByTestId("process-done-line");
  await expect(line).toHaveText("A background process failed with code 2");
  await expect(line).toHaveAttribute("data-state", "failed");
  await expect(page.getByTestId("bubble-bot").last()).toHaveText(/The build did not finish/);
  await expect(page.getByTestId("bubble-user")).toHaveCount(mine);
  // the turn that answered ran no tool: it has ended and leaves no line
  await expect(page.locator("[data-testid=activity][data-state=live]")).toHaveCount(0);
  await expect(page.locator("[data-testid=activity][data-state=done]")).toHaveCount(0);
  await shot(page, "background-process-line");
  await page.reload();
  await openBot(page, "default");
  await expect(page.getByTestId("process-done-line")).toHaveCount(1);
  await expect(page.getByTestId("process-done-line")).toHaveText("A background process failed with code 2");
});

test("completion turns that said nothing new fold into one quiet line, live and from history", async ({ page }) => {
  const bubbles = await page.getByTestId("bubble-bot").count();
  const rows = await page.locator("[data-testid=activity]").count();
  await mock("mock.processDone", { bot: "default", state: "ok", exit: 0, quiet: true });
  const line = page.getByTestId("process-done-line");
  await expect(line).toHaveAttribute("data-quiet", "");
  await expect(line).toHaveText("Background task ended · already reported");
  await mock("mock.processDone", { bot: "default", state: "failed", exit: 1, quiet: true });
  await expect(line).toHaveCount(1);
  await expect(line).toHaveAttribute("data-times", "2");
  await expect(line).toHaveText("2 background tasks ended · already reported");
  // no bubble, no "[SILENT]" and no worked-for row for either turn
  await expect(page.getByTestId("bubble-bot")).toHaveCount(bubbles);
  await expect(page.locator("[data-testid=activity]")).toHaveCount(rows);
  await expect(page.getByText("[SILENT]")).toHaveCount(0);
  await page.getByTestId("process-done-toggle").click();
  await expect(page.getByTestId("process-done-detail")).toHaveText("A background process failed with code 1");
  await shot(page, "background-process-quiet");
  await page.reload();
  await openBot(page, "default");
  await expect(page.getByTestId("process-done-line")).toHaveCount(1);
  await expect(page.getByTestId("process-done-line")).toHaveAttribute("data-times", "2");
  await expect(page.getByTestId("bubble-bot")).toHaveCount(bubbles);
});

test("a refused send says so with Hermes' reason, and a send no reply can wake says that, live and from history", async ({ page }) => {
  await mock("mock.botAsk", { bot: "default", to: "omh-tui", message: MESSAGE, refused: "runtime_unavailable" });
  const card = page.getByTestId("bot-ask");
  await expect(card).toHaveAttribute("data-state", "failed");
  await expect(card.getByTestId("bot-ask-state")).toHaveText("Not sent");
  await expect(card.getByTestId("bot-ask-outcome")).toHaveText("OMH TUI's chat is not running, so nothing was sent");
  await expect(page.locator("[data-testid=activity][data-state=done]")).toHaveCount(1);
  await expect(card).not.toHaveAttribute("data-delivery", /./);
  await shot(page, "sender-card-not-sent");
  await page.reload();
  await openBot(page, "default");
  await expect(page.getByTestId("bot-ask")).toHaveAttribute("data-state", "failed");
  await expect(page.getByTestId("bot-ask-state")).toHaveText("Not sent");

  await mock("mock.clearHistory", { bot: "default" });
  await page.reload();
  await openBot(page, "default");
  await mock("mock.botAsk", { bot: "default", to: "omh-tui", message: MESSAGE, noWake: true });
  await expect(page.getByTestId("bot-ask")).toHaveAttribute("data-state", "noWake");
  await expect(page.getByTestId("bot-ask-state")).toHaveText("Sent, no reply will come back");
});

test("a batch of background processes is one line of how many ended and how many failed, live and from history", async ({ page }) => {
  await mock("mock.processDone", { bot: "default", state: "failed", count: 3, failed: 1 });
  const line = page.getByTestId("process-done-line");
  await expect(line).toHaveText("3 background processes ended, 1 of them failed");
  await expect(line).toHaveAttribute("data-count", "3");
  // the turn that answered ran no tool: it has ended and leaves no line
  await expect(page.locator("[data-testid=activity][data-state=live]")).toHaveCount(0);
  await expect(page.locator("[data-testid=activity][data-state=done]")).toHaveCount(0);
  await page.reload();
  await openBot(page, "default");
  await expect(page.getByTestId("process-done-line")).toHaveCount(1);
  await expect(page.getByTestId("process-done-line")).toHaveText("3 background processes ended, 1 of them failed");
});
