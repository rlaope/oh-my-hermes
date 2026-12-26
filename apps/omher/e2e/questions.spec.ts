// A bot's question card on the mock bridge: picks are kept as they are made, and the time left is on the card.
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

async function mock(op: string, params: Record<string, unknown> = {}) {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise((res, rej) => ((ws.onopen = res), (ws.onerror = rej)));
  const out = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "q") res(msg);
    };
    ws.send(JSON.stringify({ id: "q", op, ...params }));
  });
  ws.close();
  expect(out.ok, JSON.stringify(out)).toBe(true);
  return out.result;
}

const saved = (page: Page) => {
  const sent: any[] = [];
  page.on("websocket", (ws) => ws.on("framesent", (f) => {
    const m = JSON.parse(String(f.payload));
    if (String(m.op).startsWith("clarify.")) sent.push(m);
  }));
  return sent;
};

test.beforeEach(async () => void (await mock("mock.reset")));

test("picks are saved as they are made and are back after a reload", async ({ page }) => {
  const sent = saved(page);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await mock("mock.ask", { bot: "kami", kind: "interview", timeout_ms: 90_000 });
  const card = page.getByTestId("timeline").getByTestId("card-interview");
  await expect(card.getByTestId("ask-left")).toHaveText(/^1:[23]\d left$/);
  await expect(card.getByTestId("ask-end")).toContainText("Your answers so far go to the bot when time runs out.");
  await card.getByText("Developers", { exact: true }).click();
  await card.getByText("Fixes", { exact: true }).click();
  await card.locator("input:not([type=radio]):not([type=checkbox])").last().fill("the beta notes");
  await expect.poll(() => sent.map((m) => [m.op, m.question_id, m.answer])).toEqual([
    ["clarify.save", "q1", "Developers"], ["clarify.save", "q2", '["Fixes"]'], ["clarify.save", "q3", "the beta notes"],
  ]);
  await page.reload();
  await expect(card.getByTestId("iv-count")).toHaveText("3 of 3 answered");
  const [m, s] = (await card.getByTestId("ask-left").innerText()).split(" ")[0].split(":").map(Number);
  expect(m * 60 + s).toBeLessThan(90); // what is really left, not a new wait
  await expect(card.locator("input:not([type=radio]):not([type=checkbox])").last()).toHaveValue("the beta notes");
  await card.getByText("Submit", { exact: true }).click();
  await expect.poll(() => sent.at(-1)).toMatchObject({ op: "clarify.respond", answers: { q1: "Developers", q2: '["Fixes"]', q3: "the beta notes" } });
});

test("without a known end the card does not say that picks go to the bot", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await mock("mock.ask", { bot: "kami", kind: "interview" });
  const card = page.getByTestId("timeline").getByTestId("card-interview");
  await expect(card).toBeVisible();
  await expect(card.getByTestId("ask-end")).toHaveCount(0);
});
