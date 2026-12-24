// One approval card for several scheduled jobs (Hermes v1.1.0): each job has a checkbox, an allow sends the ticked
// ones and nothing else can allow the card.
import { expect, test, type Page } from "@playwright/test";
import { join } from "node:path";
import { answer } from "./answer";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.CARDS_SHOTS || "test-results";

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
const answers = async () => (await mock("mock.calls")).calls.filter((c: any) => c.op === "approval.respond").map((c: any) => c.params);

async function ask(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible();
  const { request_id } = await mock("mock.ask", { bot: "kami", kind: "schedule" });
  const card = page.getByTestId("timeline").getByTestId("card-approval");
  await expect(card).toBeVisible();
  return { card, request_id, allow: card.getByRole("button", { name: "Allow selected" }), deny: card.getByRole("button", { name: "Deny" }) };
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("the ticked jobs are allowed, by keyboard, and stay ticked as left across chats and a reload", async ({ page }) => {
  const { card, request_id, allow } = await ask(page);
  const box = (name: string) => card.getByRole("checkbox", { name, exact: true });
  for (const name of ["Pack for Osaka", "Water the plants", "Tax papers"]) await expect(box(name)).toBeChecked();
  await expect(box("Water the plants")).toHaveAccessibleDescription(/every day at 9am.*Remind me to water the plants/);
  await expect(card.getByRole("status")).toHaveText("3 of 3 selected");
  await page.screenshot({ path: join(SHOTS, "schedule-desktop.png") });

  await box("Pack for Osaka").focus();
  await page.keyboard.press("2"); // a digit answers an ordinary card; here it would read as "job 2"
  await page.keyboard.press("Tab");
  await expect(box("Water the plants")).toBeFocused();
  await page.keyboard.press("Space");
  await expect(card.getByRole("status")).toHaveText("2 of 3 selected");
  expect(await answers()).toEqual([]);

  await page.getByTestId("bot-friren").click();
  await expect(card).toHaveCount(0);
  await page.getByTestId("bot-kami").click();
  await expect(box("Water the plants")).not.toBeChecked();
  await expect(box("Tax papers")).toBeChecked();

  await page.reload();
  await expect(card.getByRole("status")).toHaveText("2 of 3 selected");
  await expect(box("Water the plants")).not.toBeChecked();

  await expect(allow).toBeEnabled();
  await allow.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("card-line").filter({ hasText: "Pack for Osaka, Tax papers" })).toBeVisible();
  expect(await answers()).toEqual([{ bot: "kami", request_id, choice: "once", include: [1, 3] }]);
});

test("nothing ticked cannot be allowed; Deny names no job", async ({ page }) => {
  const { card, request_id, allow, deny } = await ask(page);
  for (const box of await card.getByRole("checkbox").all()) await box.uncheck();
  await expect(allow).toBeDisabled();
  await expect(card.getByRole("status")).toContainText("Nothing is selected");
  await answer(deny);
  await expect(card).toHaveCount(0);
  expect(await answers()).toEqual([{ bot: "kami", request_id, choice: "deny" }]);
});

test("a refused allow is said on the card, which keeps its ticks and Deny", async ({ page }) => {
  const { card, allow, deny } = await ask(page);
  await card.getByRole("checkbox", { name: "Tax papers", exact: true }).uncheck();
  // a card from elsewhere whose request the bridge does not hold: every answer is refused
  await mock("mock.emit", { events: [{ event: "approval.request", bot: "kami", request_id: "gone", title: "t", command: "c", choices: ["once", "deny"], jobs: [{ index: 1, name: "Old job", summary: "s" }] }] });
  const old = page.getByTestId("card-approval").filter({ hasText: "Old job" });
  await answer(old.getByRole("button", { name: "Allow selected" }));
  await expect(old.getByRole("alert")).toContainText("Not sent");
  await expect(old.getByRole("button", { name: "Deny" })).toBeEnabled();
  await expect(card.getByRole("checkbox", { name: "Tax papers", exact: true })).not.toBeChecked();
  await expect(allow.first()).toBeEnabled();
  await expect(deny.first()).toBeEnabled();
});

test.describe("phone", () => {
  test.use({ viewport: { width: 375, height: 820 }, hasTouch: true, locale: "ko-KR" });
  test("the rows wrap inside the screen and are full touch targets", async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem("omher.lang", "ko"));
    await page.goto("/");
    await expect(page.getByTestId("bubble-user").first()).toBeVisible();
    await mock("mock.ask", { bot: "kami", kind: "schedule" });
    const card = page.getByTestId("card-approval");
    await expect(card).toBeVisible();
    for (const row of await card.locator(".card-job").all()) {
      const r = (await row.boundingBox())!;
      expect(r.height).toBeGreaterThanOrEqual(44);
      expect(r.x + r.width).toBeLessThanOrEqual(375);
    }
    await card.getByText("Water the plants", { exact: true }).tap();
    await expect(card.getByRole("checkbox", { name: "Water the plants", exact: true })).not.toBeChecked();
    await page.screenshot({ path: join(SHOTS, "schedule-phone.png") });
  });
});
