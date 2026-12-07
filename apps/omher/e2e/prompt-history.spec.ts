// Bot chat composers (main chat and threads) do NOT hijack ArrowUp/ArrowDown or Alt+ArrowUp/ArrowDown
// to overwrite the draft with earlier sent prompts; arrow keys stay strictly for caret movement and open pickers.
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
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

test.beforeEach(async () => {
  await mock("mock.reset");
});

async function openFriren(page: Page) {
  await page.goto("/");
  await page.getByTestId("bot-friren").click();
  await expect(page.getByTestId("header").getByText("Friren", { exact: true })).toBeVisible();
  await expect(page.getByTestId("composer")).toBeEnabled();
  await page.getByTestId("composer").click();
}

async function say(page: Page, text: string) {
  await page.getByTestId("composer").fill(text);
  await page.getByTestId("composer").press("Enter");
  const row = page.getByTestId("bubble-user").filter({ hasText: text }).last();
  await expect(row).toBeVisible();
  await expect(row).not.toHaveAttribute("data-held", /.*/, { timeout: 15000 });
}

const caret = (page: Page) => page.getByTestId("composer").evaluate((el: HTMLTextAreaElement) => [el.selectionStart, el.selectionEnd]);

test("ArrowUp/ArrowDown and Alt+ArrowUp/Down do not overwrite a bot chat draft with earlier prompts", async ({ page }) => {
  await openFriren(page);
  const box = page.getByTestId("composer");
  await say(page, "summarise the OG outage thread");
  await say(page, "list the three causes");

  // Empty composer stays empty on ArrowUp/ArrowDown/Alt+ArrowUp
  await box.press("ArrowUp");
  await expect(box).toHaveValue("");
  await box.press("Alt+ArrowUp");
  await expect(box).toHaveValue("");
  await box.press("ArrowDown");
  await expect(box).toHaveValue("");

  // Unsent draft stays untouched even when pressing ArrowUp at start or ArrowDown at end
  await box.fill("half typed");
  await box.evaluate((el: HTMLTextAreaElement) => el.setSelectionRange(0, 0));
  await box.press("ArrowUp");
  await expect(box).toHaveValue("half typed");
  await box.press("Alt+ArrowUp");
  await expect(box).toHaveValue("half typed");
  await box.evaluate((el: HTMLTextAreaElement) => el.setSelectionRange(10, 10));
  await box.press("ArrowDown");
  await expect(box).toHaveValue("half typed");
});

test("multi-line draft arrows only move the caret without pulling earlier prompts", async ({ page }) => {
  await openFriren(page);
  const box = page.getByTestId("composer");
  await say(page, "an earlier prompt");
  const draft = "line one\nline two\nline three";
  await box.fill(draft);
  await box.evaluate((el: HTMLTextAreaElement) => el.setSelectionRange(13, 13));
  await box.press("ArrowUp");
  await expect(box).toHaveValue(draft);
  expect((await caret(page))[0]).toBeLessThan(9);
  await box.press("ArrowUp");
  await expect(box).toHaveValue(draft);
  await box.evaluate((el: HTMLTextAreaElement) => el.setSelectionRange(13, 13));
  await box.press("ArrowDown");
  await expect(box).toHaveValue(draft);
  expect((await caret(page))[0]).toBeGreaterThan(17);
  await box.press("ArrowDown");
  await expect(box).toHaveValue(draft);
});

test("an open $ skill picker still keeps ArrowUp/ArrowDown for its highlight", async ({ page }) => {
  await openFriren(page);
  const box = page.getByTestId("composer");
  await say(page, "an earlier prompt");
  await box.pressSequentially("fix this $pl");
  const opts = page.getByTestId("skill-option");
  await expect(opts).toHaveCount(2);
  await expect(opts.first()).toHaveAttribute("aria-selected", "true");
  await box.press("ArrowDown");
  await expect(opts.nth(1)).toHaveAttribute("aria-selected", "true");
  await box.press("ArrowUp");
  await expect(opts.first()).toHaveAttribute("aria-selected", "true");
  await expect(box).toHaveValue("fix this $pl");
});

test("a bot thread composer also leaves drafts intact on ArrowUp/ArrowDown and Alt+ArrowUp", async ({ page }) => {
  const { threads } = await mock("mock.threads", {
    bot: "friren",
    threads: [{ title: "arrow check thread", ago: 60, messages: [["user", "earlier thread prompt"], ["assistant", "done"]] }],
  });
  const threadId = (threads as string[])[0];
  await page.goto("/");
  await page.getByTestId(`thread-row-${threadId}`).click();
  await expect(page.getByTestId("thread-chat")).toHaveAttribute("data-thread", threadId);
  await expect(page.getByTestId("bubble-user").filter({ hasText: "earlier thread prompt" })).toBeVisible();
  const box = page.getByTestId("composer");
  await expect(box).toBeEnabled();
  await box.click();

  await say(page, "second thread prompt");
  await box.press("ArrowUp");
  await expect(box).toHaveValue("");
  await box.press("Alt+ArrowUp");
  await expect(box).toHaveValue("");

  await box.fill("thread draft");
  await box.evaluate((el: HTMLTextAreaElement) => el.setSelectionRange(0, 0));
  await box.press("ArrowUp");
  await expect(box).toHaveValue("thread draft");
  await box.press("Alt+ArrowUp");
  await expect(box).toHaveValue("thread draft");
  await box.evaluate((el: HTMLTextAreaElement) => el.setSelectionRange(12, 12));
  await box.press("ArrowDown");
  await expect(box).toHaveValue("thread draft");
});
