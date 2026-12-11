// The opt-in next-prompt suggestion (BOUNDARY rule 96) in the real composer: a `turn.end` that carries a suggestion
// shows it as ghost text in the empty box; Tab or ArrowRight fills the box and sends nothing (Enter stays the
// person's); Esc or typing drops it; a key during an IME composition fills nothing; a new turn drops it.
import { expect, test, type Page } from "@playwright/test";

const port = Number(process.env.OMHER_MOCK_PORT || 5308);
async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${port}/?token=e2e`);
  await new Promise<void>((resolve, reject) => { ws.onopen = () => resolve(); ws.onerror = reject; });
  const reply = await new Promise<any>((resolve) => {
    ws.onmessage = (e) => { const r = JSON.parse(String(e.data)); if (r.id === "np") resolve(r); };
    ws.send(JSON.stringify({ id: "np", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}
const sent = async () =>
  ((await mock("mock.calls")).calls as { op: string }[]).filter((c) => ["chat.send", "chat.steer", "chat.interrupt"].includes(c.op));
const NEXT = "Run the linter next";

async function offer(page: Page) {
  await mock("mock.emit", { events: [
    { bot: "kami", event: "turn.start" },
    { bot: "kami", event: "message", id: "np-answer", text: "Done: the tests pass." },
    { bot: "kami", event: "turn.end", outcome: "done", suggestion: { text: NEXT, source: "hermes" } },
  ] });
  await expect(page.getByTestId("composer-suggestion")).toHaveText(NEXT);
}

test.beforeEach(async ({ page }) => {
  await mock("mock.reset");
  await mock("mock.manual", { bot: "kami" });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
});

test("Tab fills the empty composer with the suggestion and sends nothing", async ({ page }) => {
  await offer(page);
  const box = page.getByTestId("composer");
  await expect(box).toHaveValue("");
  await expect(box).toHaveAttribute("placeholder", "");
  await box.press("Tab");
  await expect(box).toHaveValue(NEXT);
  await expect(box).toBeFocused();
  await expect(page.getByTestId("composer-suggestion")).toHaveCount(0);
  expect(await sent()).toEqual([]);
  // the person's Enter is what sends it
  await box.press("Enter");
  await expect.poll(async () => (await sent()).map((c) => c.op)).toEqual(["chat.send"]);
});

test("ArrowRight fills it too; Esc and typing drop it", async ({ page }) => {
  await offer(page);
  const box = page.getByTestId("composer");
  await box.press("ArrowRight");
  await expect(box).toHaveValue(NEXT);
  await box.fill("");
  await offer(page);
  await box.press("Escape");
  await expect(page.getByTestId("composer-suggestion")).toHaveCount(0);
  await box.press("Tab");
  await expect(box).toHaveValue("");
  await offer(page);
  await box.pressSequentially("x");
  await expect(box).toHaveValue("x");
  await expect(page.getByTestId("composer-suggestion")).toHaveCount(0);
  expect(await sent()).toEqual([]);
});

test("a Tab while an input method composes fills nothing", async ({ page }) => {
  await offer(page);
  const box = page.getByTestId("composer");
  await box.focus();
  const filled = await box.evaluate((el: HTMLTextAreaElement) => {
    el.dispatchEvent(new CompositionEvent("compositionstart", { bubbles: true }));
    el.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true, isComposing: true }));
    el.dispatchEvent(new CompositionEvent("compositionend", { bubbles: true }));
    return el.value;
  });
  expect(filled).toBe("");
  await expect(box).toHaveValue("");
  expect(await sent()).toEqual([]);
});

test("a new turn drops the last turn's suggestion", async ({ page }) => {
  await offer(page);
  await mock("mock.emit", { events: [{ bot: "kami", event: "turn.start" }] });
  await expect(page.getByTestId("composer-suggestion")).toHaveCount(0);
  await mock("mock.emit", { events: [{ bot: "kami", event: "turn.end", outcome: "interrupted" }] });
  await expect(page.getByTestId("composer-suggestion")).toHaveCount(0);
});
