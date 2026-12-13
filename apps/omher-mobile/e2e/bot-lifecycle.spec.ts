import type { Page } from "@playwright/test";
import { expect, test, type Bridge } from "./fixtures";

const bot = "kami";
const label = "North server";

async function connect(page: Page, bridge: Bridge) {
  await page.getByTestId("server-label").fill(label);
  await page.getByTestId("server-host").fill("north.example.test");
  await page.getByTestId("server-port").fill(String(bridge.port));
  await page.getByTestId("server-token").fill(bridge.token);
  await page.getByTestId("server-connect").click();
}

function row(page: Page) {
  return page.getByTestId("bot-row").and(page.locator(`[data-bot="${bot}"]`));
}

async function openChat(page: Page) {
  await row(page).click();
  await expect(page.getByTestId("chat-input")).toBeVisible();
}

async function opens(bridge: Bridge) {
  return (await bridge.calls("chat.open")).filter((params) => params.bot === bot).length;
}

test("a bot removed and created again under the same name opens fresh", async ({ page, bridges: { north } }) => {
  await page.goto("/");
  await page.getByTestId("add-server").click();
  await connect(page, north);
  await expect(row(page)).toBeVisible();
  await openChat(page);

  await north.call("mock.answer", { bot, text: "Old content" });
  await page.getByTestId("chat-input").fill("First generation");
  await page.getByTestId("chat-send").click();
  await expect(page.getByTestId("chat-message").getByText("Old content", { exact: true })).toBeVisible();
  await page.getByTestId("chat-input").fill("Private draft");

  // A rename keeps the chat and its draft.
  await north.call("bots.rename", { bot, name: "Renamed" });
  await expect(page.getByTestId("chat-pane").getByText("Renamed").first()).toBeVisible();
  await expect(page.getByTestId("chat-input")).toHaveValue("Private draft");

  // A disconnect and a reconnect keep the open chat and its draft.
  await page.getByTestId("chat-back").click();
  await page.getByTestId("tab-settings").click();
  await page.getByTestId("server-disconnect").click();
  await page.getByTestId("server-reconnect").click();
  await page.getByTestId("server-token").fill(north.token);
  await page.getByTestId("server-connect").click();
  await expect(page.getByTestId("server-disconnect")).toBeVisible();
  await page.getByTestId("tab-bots").click();
  await openChat(page);
  await expect(page.getByTestId("chat-input")).toHaveValue("Private draft");
  // A turn and approval only the app sees: the bridge still lets the bot be deleted while it waits.
  await north.call("mock.emit", { events: [
    { event: "turn.start", bot },
    { event: "approval.request", bot, request_id: "before-removal", title: "Before removal", choices: ["deny", "once"], command: "" },
  ] });
  await expect(page.getByTestId("approval-card")).toBeVisible();
  await expect(page.getByTestId("tab-needs").locator(".count")).toHaveText("1");

  // The roster drops the bot: the chat closes, and its approval leaves Needs.
  const before = await opens(north);
  await north.call("bots.delete", { bot, confirm: bot });
  await expect(page.getByTestId("chat-pane")).toHaveCount(0);
  await expect(row(page)).toHaveCount(0);
  await expect(page.getByTestId("tab-needs").locator(".count")).toHaveCount(0);

  // The same name comes back: the chat stays closed, its history is read again, and nothing old returns.
  await north.call("bots.create", { name: bot });
  // The mock announces a roster change on rename, not on create.
  await north.call("bots.rename", { bot, name: "New generation" });
  await expect(row(page)).toBeVisible();
  await expect.poll(() => opens(north)).toBeGreaterThan(before);
  await expect(page.getByTestId("chat-pane")).toHaveCount(0);
  await expect(page.getByTestId("tab-needs").locator(".count")).toHaveCount(0);
  await openChat(page);
  await expect(page.getByTestId("chat-input")).toHaveValue("");
  await expect(page.getByText("Old content", { exact: true })).toHaveCount(0);
  await expect(page.getByTestId("approval-card")).toHaveCount(0);
});
