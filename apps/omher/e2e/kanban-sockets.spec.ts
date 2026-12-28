// Rule 77's board read rides the app's own bridge connection and starts no read at boot: after boot the page holds
// exactly the sockets it held before the board views came (main: 2 opened, none closed), and the Needs-you poll asks
// the board only after its first minute.
import { expect, test } from "@playwright/test";
import { mockReply } from "./bridge-client";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

const mock = mockReply(MOCK, "ks1", "result");
const boardAsks = async () => ((await mock("mock.calls")).calls as { op: string }[]).filter((c) => c.op === "bots.kanban_board").length;

test("after boot: two sockets as on main, none closed, and no board read until the first minute's poll", async ({ page }) => {
  await mock("mock.reset");
  await page.clock.install();
  let opened = 0;
  let closed = 0;
  page.on("websocket", (ws) => {
    opened += 1;
    ws.on("close", () => (closed += 1));
  });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.waitForTimeout(3000);
  expect({ opened, closed }).toEqual({ opened: 2, closed: 0 });
  expect(await boardAsks()).toBe(0);
  // the first one-minute poll asks once, over the same connection
  await page.clock.runFor(61_000);
  await expect.poll(boardAsks).toBe(1);
  expect({ opened, closed }).toEqual({ opened: 2, closed: 0 });
});
