// A steer buffered after the last tool batch comes back in the CLI receipt, not the transcript.
// The Python contract is tested in test_steer_queue.py; these are the bridge events it emits to the real UI.
import { expect, test, type Page } from "@playwright/test";

const port = Number(process.env.OMHER_MOCK_PORT || 5308);
async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${port}/?token=e2e`);
  await new Promise<void>((resolve, reject) => { ws.onopen = () => resolve(); ws.onerror = reject; });
  const reply = await new Promise<any>((resolve) => {
    ws.onmessage = (e) => { const r = JSON.parse(String(e.data)); if (r.id === "left") resolve(r); };
    ws.send(JSON.stringify({ id: "left", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}
const calls = async (op: string) => ((await mock("mock.calls")).calls as { op: string; params: any }[]).filter((c) => c.op === op);
async function say(page: Page, text: string) {
  await page.getByTestId("composer").fill(text);
  await page.getByTestId("composer").press("Enter");
}
const incident = "도구가 끝난 뒤에도 이 메시지를 전달해 주세요";

test.beforeEach(async () => {
  await mock("mock.reset");
  await mock("mock.manual", { bot: "kami" });
});

for (const thread of [false, true]) {
  test(`${thread ? "thread" : "main"}: an unread steer after a tool batch is sent once, with no waiting controls`, async ({ page }) => {
    await page.goto("/");
    await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
    let session: string | undefined;
    if (thread) {
      const { threads } = await mock("mock.threads", { bot: "kami", threads: [{ title: "Steer recovery", cwd: "/work/recovery", ago: 1 }] });
      session = threads[0];
      await page.reload();
      await page.getByTestId(`thread-row-${session}`).getByTestId("thread-open").click();
    }
    await say(page, "check competitors");
    await expect(page.getByTestId("stop")).toBeVisible();
    const target = { bot: "kami", ...(session ? { session } : {}) };
    await mock("mock.emit", { events: [{ ...target, event: "tool.start", tool_id: "search", name: "web_search", detail: "competitors" }] });
    await say(page, incident);
    await expect.poll(async () => (await calls("chat.steer")).length).toBe(1);
    const row = page.getByTestId("bubble-user").filter({ hasText: incident });
    await mock("mock.emit", { events: [
      { ...target, event: "tool.end", tool_id: "search", name: "web_search", ok: true, ms: 1 },
      { ...target, event: "steer.leftover", text: incident },
      { ...target, event: "message", id: "old-answer", text: "The original answer" },
      { ...target, event: "turn.end", outcome: "done" },
    ] });
    await expect.poll(async () => (await calls("chat.send")).filter((c) => c.params.text === incident).map((c) => c.params)).toEqual([{ ...target, text: incident, queued: true }]);
    await expect(row).toHaveCount(1);
    await expect(row.getByTestId("queue-acts")).toHaveCount(0);
    await expect(row.getByTestId("queue-mark")).toHaveCount(0);
    await expect(row.getByTestId("bubble-held-why")).toHaveCount(0);
    await expect(row.getByTestId("bubble-steer-unknown")).toHaveCount(0);
  });

  test(`${thread ? "thread" : "main"}: an unreadable receipt shows a retry and never resends by itself`, async ({ page }) => {
    await page.goto("/");
    await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
    let session: string | undefined;
    if (thread) {
      const { threads } = await mock("mock.threads", { bot: "kami", threads: [{ title: "Retry recovery", cwd: "/work/retry", ago: 1 }] });
      session = threads[0];
      await page.reload();
      await page.getByTestId(`thread-row-${session}`).getByTestId("thread-open").click();
    }
    await say(page, "first task");
    await expect(page.getByTestId("stop")).toBeVisible();
    await say(page, "keep this message");
    await expect.poll(async () => (await calls("chat.steer")).length).toBe(1);
    const target = { bot: "kami", ...(session ? { session } : {}) };
    await mock("mock.emit", { events: [
      { ...target, event: "steer.leftover", unknown: true },
      { ...target, event: "turn.end", outcome: "done" },
    ] });
    const row = page.getByTestId("bubble-user").filter({ hasText: "keep this message" });
    await expect(row.getByTestId("bubble-steer-unknown")).toBeVisible();
    await expect(row.getByTestId("bubble-retry")).toBeVisible();
    expect((await calls("chat.send")).map((c) => c.params.text)).toEqual(["first task"]);
    await row.getByTestId("bubble-retry").click();
    await expect.poll(async () => (await calls("chat.send")).filter((c) => c.params.text === "keep this message").map((c) => c.params)).toEqual([{ ...target, text: "keep this message", queued: true }]);
    await expect(row.getByTestId("bubble-retry")).toHaveCount(0);
    await expect(row).toHaveCount(1);
  });
}
