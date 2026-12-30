import { expect, test } from "@playwright/test";
import { mock, usePlatform } from "./term-find-helpers";

const MOCK = String(process.env.OMHER_MOCK_PORT || 5308);
const key = "0123456789abcdef";
const directive = `::genui{id="${key}"}`;

test("the Live Ops show_component directive mounts a card and updates it in place", async ({ page }) => {
  await mock("mock.reset");
  await usePlatform(page);
  let rev = 1;
  const reads: Array<{ bot: string; key: string }> = [];
  await page.routeWebSocket((url) => url.port === MOCK, (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((raw) => {
      const msg = JSON.parse(String(raw));
      if (msg.op !== "genui.component") return server.send(raw);
      reads.push({ bot: msg.bot, key: msg.key });
      const status = rev === 1 ? "running" : rev === 2 ? "done" : "failed";
      ws.send(JSON.stringify({ id: msg.id, ok: true, result: { card: rev ? { rev, title: "Live Ops board read", status,
        status_text: "", explanation: "", steps: [{ label: "Trace the failed board read", state: status, detail: "" }] } : null } }));
    });
  });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await mock("mock.answer", { bot: "kami", text: `${directive}\n\n\`\`\`text\n${directive}\n\`\`\`\n\n> ${directive}\n\nExample: ${directive}` });
  await page.getByTestId("composer").fill("Show task progress");
  await page.getByTestId("composer").press("Enter");
  const card = page.getByTestId("genui-task-card");
  await expect(card.getByText("Live Ops board read")).toBeVisible();
  await expect(card).toHaveAttribute("data-status", "running");
  await card.evaluate((el) => el.setAttribute("data-test-same-node", "yes"));
  rev = 2;
  await expect(card).toHaveAttribute("data-status", "done");
  await expect(card).toHaveAttribute("data-test-same-node", "yes");
  await expect(page.locator("pre code").getByText(directive, { exact: true })).toBeVisible();
  await expect(page.locator("blockquote").getByText(directive, { exact: true })).toBeVisible();
  const beforeStale = reads.length;
  rev = 1;
  await expect.poll(() => reads.length).toBeGreaterThan(beforeStale);
  await expect(card).toHaveAttribute("data-status", "done");
  rev = 2;
  await page.getByTestId("bot-friren").click();
  await expect(card).toHaveCount(0);
  await page.getByTestId("bot-kami").click();
  await expect(card).toHaveAttribute("data-status", "done");
  const beforeMissing = reads.length;
  rev = 0;
  await expect.poll(() => reads.length).toBeGreaterThan(beforeMissing);
  await expect(card).toHaveAttribute("data-status", "done");
  rev = 3;
  await expect(card).toHaveAttribute("data-status", "failed", { timeout: 8_000 });
  expect(reads.length).toBeGreaterThanOrEqual(2);
  expect(reads.every((read) => read.bot === "kami" && read.key === key)).toBe(true);
});
