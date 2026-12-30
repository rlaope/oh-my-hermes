// A TERMINALS row shown as a chat when omher does not read its conversation, because Claude Code's `projects` folder is a
// link: the chat says that, not that nothing is there yet. A conversation with no file yet keeps the old line.
import { expect, test, type Page } from "@playwright/test";
import { mock, mockResetHook } from "./term-find-helpers";

test.beforeEach(mockResetHook(mock));

/** Answer the chat's reads with no session and `why`; every other op goes to the mock bridge. */
async function answerReads(page: Page, why?: string) {
  await page.routeWebSocket(/token=/, (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((raw) => {
      const m = JSON.parse(String(raw)) as { id: string; op: string; sub_id?: string; params?: { sub_id?: string } };
      if (!m.op?.startsWith("runs.node_session")) return server.send(raw);
      const none = { session: null, ...(why ? { why } : {}) };
      const sub_id = m.sub_id ?? m.params?.sub_id;
      ws.send(JSON.stringify({ id: m.id, ok: true, result: sub_id ? { subscribed: true, sub_id, ...none } : none }));
    });
  });
}

async function openChat(page: Page) {
  await page.addInitScript(() => {
    const w = window as unknown as Record<string, unknown>;
    w.__omherPickFolder = "/home/you/code/web-app";
    w.__omherMockAgents = ["claude"];
  });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await page.getByTestId("session-new").or(page.getByTestId("session-start")).first().click();
  await page.getByTestId("session-folder").click();
  await page.getByTestId("session-choose").click();
  await page.getByTestId("session-agent-claude").click();
  await expect(page.locator(".xterm-rows").last()).toContainText("(mock)");
  await page.getByTestId("session-terminal-toggle").click();
}

test("a linked projects folder is named as the reason", async ({ page }) => {
  await answerReads(page, "linked_folder");
  await openChat(page);
  await expect(page.getByTestId("agent-chat-none")).toHaveText(
    "omher can't show this conversation: Claude Code's projects folder is a link, and omher does not read linked folders. Use the terminal view.",
  );
});

test("the reason shows while the agent works too", async ({ page }) => {
  await answerReads(page, "linked_folder");
  await openChat(page);
  // the program's own progress report (OSC 9;4): the chat draws its working line
  await page.evaluate(() => {
    const w = window as unknown as { __omherSessionCalls: { op: string; id: number }[]; __omherMockOut(pty: number, d: string): boolean };
    w.__omherMockOut(w.__omherSessionCalls.find((c) => c.op === "start")!.id, "\x1b]9;4;3\x07");
  });
  await expect(page.locator(".ss-termchat .ac-tl")).toBeVisible();
  await expect(page.getByTestId("agent-chat-none")).toContainText("projects folder is a link");
});

test("a conversation with no messages yet keeps its line", async ({ page }) => {
  await answerReads(page);
  await openChat(page);
  await expect(page.getByTestId("agent-chat-none")).toHaveText("Nothing here yet. The conversation shows once the agent has saved its first message.");
});
