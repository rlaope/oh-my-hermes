// A TERMINALS row shown as a chat (TermChat): the chat takes the terminal's whole place. The terminal stays mounted at
// its own size but out of sight, the conversation scrolls inside its column, and the message box stays on screen.
import { expect, test, type Page } from "@playwright/test";
import { mock, mockResetHook } from "./term-find-helpers";

test.beforeEach(mockResetHook(mock));

type Call = { op: string; cols?: number; rows?: number };
const resizes = (page: Page) =>
  page.evaluate(() => ((window as unknown as { __omherSessionCalls?: Call[] }).__omherSessionCalls ?? []).filter((c) => c.op === "resize"));

async function openTerminal(page: Page, agent: string) {
  await page.addInitScript(() => {
    const w = window as unknown as Record<string, unknown>;
    w.__omherPickFolder = "/home/you/code/web-app";
    w.__omherMockAgents = ["claude", "omh"];
  });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await page.getByTestId("session-new").or(page.getByTestId("session-start")).first().click();
  await page.getByTestId("session-folder").click();
  await page.getByTestId("session-choose").click();
  await page.getByTestId(`session-agent-${agent}`).click();
  await expect(page.locator(".xterm-rows").last()).toContainText("(mock)");
}

/** The chat fills the place under the header, and its message box is inside the window. */
async function expectChatFills(page: Page) {
  const at = await page.evaluate(() => {
    const box = (q: string) => document.querySelector(q)!.getBoundingClientRect();
    const host = box('[data-testid="term-chat-host"]');
    const input = box('[data-testid="term-chat"] textarea');
    return { host: { top: host.top, bottom: host.bottom }, input: { top: input.top, bottom: input.bottom }, win: window.innerHeight };
  });
  expect(Math.abs(at.host.bottom - at.win)).toBeLessThanOrEqual(1);
  expect(at.input.bottom).toBeLessThanOrEqual(at.win);
  expect(at.input.top).toBeGreaterThan(at.win / 2);
}

for (const agent of ["claude", "omh"]) {
  test(`${agent}: the chat replaces the terminal, scrolls, and gives it back at the same size`, async ({ page }) => {
    await openTerminal(page, agent);
    const before = await resizes(page);

    await page.getByTestId("session-terminal-toggle").click();
    const body = page.getByTestId("agent-chat-body");
    await expect(body).toContainText("Answer 40");
    await expect(page.getByTestId("terminal")).toBeHidden();
    await expectChatFills(page);

    // opens at its latest message; the wheel reaches the first one and comes back
    await expect(body.getByText("Answer 40", { exact: true })).toBeInViewport();
    await body.hover();
    await page.mouse.wheel(0, -20_000);
    await expect(body.getByText("Question 1", { exact: true })).toBeInViewport();
    await page.mouse.wheel(0, 20_000);
    await expect(body.getByText("Answer 40", { exact: true })).toBeInViewport();

    // the program never hears a new size: a terminal squeezed to one row would redraw and lose its screen
    expect(await resizes(page)).toEqual(before);

    await page.getByTestId("session-terminal-toggle").click();
    await expect(page.getByTestId("terminal")).toBeVisible();
    await expect(page.locator(".xterm-rows").last()).toContainText("(mock)");
  });
}

test.describe("on a phone", () => {
  test.use({ hasTouch: true, isMobile: true });
  test("the chat scrolls, the message box stays on screen and the terminal keeps its size", async ({ page }) => {
    await openTerminal(page, "claude");
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(page.locator(".window.narrow")).toHaveCount(1);
    // the terminal is above its row of keys here; the chat has none, and the terminal under it must not grow into it
    await expect(page.getByTestId("term-dock")).toBeVisible();
    const size = () => page.locator(".term-box").evaluate((el) => [el.clientWidth, el.clientHeight]);
    const before = await size();
    await page.getByTestId("session-terminal-toggle").click();
    const body = page.getByTestId("agent-chat-body");
    await expect(body).toContainText("Answer 40");
    await expect(page.getByTestId("terminal")).toBeHidden();
    await expectChatFills(page);
    await body.evaluate((el) => el.scrollTo(0, 0));
    await expect(body.getByText("Question 1", { exact: true })).toBeInViewport();
    await body.evaluate((el) => el.scrollTo(0, el.scrollHeight));
    await expect(body.getByText("Answer 40", { exact: true })).toBeInViewport();
    expect(await size()).toEqual(before);
  });
});
