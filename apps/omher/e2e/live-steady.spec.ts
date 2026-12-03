// The typing bubble of a running turn is one element for the whole wait: when the first status line shows and when a
// message is steered in, it moves (or stays) but is never made again. Made again, its face picture, ring and dots
// were drawn anew, which read as the picture blinking and the dots jumping (owner, 2026-12-02).
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
async function mock(op: string, params: Record<string, unknown> = {}): Promise<unknown> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<{ ok: boolean; result: unknown }>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "s1") res(msg);
    };
    ws.send(JSON.stringify({ id: "s1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}
const ev = (event: string, extra: Record<string, unknown> = {}) => ({ event, bot: "kami", ...extra });
const emit = (...events: Record<string, unknown>[]) => mock("mock.emit", { events });

/** Tag the typing row once, and record every face picture removed from the timeline from now on. */
const watch = (page: Page) =>
  page.evaluate(() => {
    const w = window as unknown as { __removed: string[] };
    w.__removed = [];
    const tl = document.querySelector("[data-testid=timeline]")!;
    tl.querySelector<HTMLElement>("[data-kind=typing]")!.dataset.mark = "first";
    new MutationObserver((ms) => {
      for (const m of ms)
        for (const n of m.removedNodes) if (n instanceof HTMLElement && (n.matches("img") || n.querySelector("img"))) w.__removed.push(n.className || n.tagName);
    }).observe(tl, { childList: true, subtree: true });
  });
const typingMark = (page: Page) => page.locator("[data-testid=timeline] [data-kind=typing]").getAttribute("data-mark");
const removed = (page: Page) => page.evaluate(() => (window as unknown as { __removed: string[] }).__removed);

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("the typing bubble stays one element through the first status line and a steered message", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible();
  await mock("mock.manual", { bot: "kami" });
  const tl = page.getByTestId("timeline");
  await page.getByTestId("composer").fill("first");
  await page.keyboard.press("Enter");
  await emit(ev("turn.start"));
  await expect(tl.locator("[data-kind=typing]")).toHaveCount(1);
  await watch(page);
  // the first status line shows: the dots stay where they are, the line comes under them
  await emit(ev("tool.start", { tool_id: "t1", name: "terminal", detail: "ls" }));
  await expect(tl.locator(".row-typing.above-line")).toHaveCount(1);
  expect(await typingMark(page)).toBe("first");
  // a message steered in: the live block moves under it, as the same element
  await page.getByTestId("composer").fill("steered in");
  await page.keyboard.press("Enter");
  const kinds = () => tl.locator(":scope > .row").evaluateAll((rs) => rs.slice(-3).map((r) => r.getAttribute("data-kind")));
  await expect.poll(kinds).toEqual(["user", "typing", "activity"]);
  expect(await typingMark(page)).toBe("first");
  await emit(ev("tool.end", { tool_id: "t1", name: "terminal", ok: true, ms: 5 }), ev("tool.start", { tool_id: "t2", name: "terminal", detail: "pwd" }));
  await page.waitForTimeout(200);
  expect(await typingMark(page)).toBe("first");
  // no face picture was taken off the page while the turn ran
  expect(await removed(page)).toEqual([]);
  await emit(ev("turn.end", { outcome: "done" }));
});
