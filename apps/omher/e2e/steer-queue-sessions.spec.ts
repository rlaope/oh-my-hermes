// steer queue sessions: in a SESSIONS chat, a message sent while the agent answers waits as a plain "Waiting" bubble
// with no buttons, and goes out after the turn. Runs on the mock host (src/sessions/host.ts MockChat).
import { expect, test, type Page } from "@playwright/test";

test.skip(true, "chat-mode CLI sessions replaced by bot threads (2026-11-16: terminals kept)");

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS || "";

async function mock(op: string) {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  await new Promise<string>((res) => {
    ws.onmessage = (m) => res(String(m.data));
    ws.send(JSON.stringify({ id: "x1", op }));
  });
  ws.close();
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

type Input = { kind: string; text?: string; id?: string };
const inputs = (page: Page) =>
  page.evaluate(() =>
    ((window as unknown as { __omherSessionCalls?: { op: string; input?: Input }[] }).__omherSessionCalls ?? [])
      .filter((c) => c.op === "chat.input")
      .map((c) => c.input!),
  );
const sent = async (page: Page) => (await inputs(page)).filter((i) => i.kind === "send").map((i) => i.text);

async function running(page: Page, agent: "claude" | "codex" | "omo" | "dsh") {
  await page.addInitScript(() => {
    localStorage.removeItem("omher.sessions.recent");
    const w = window as unknown as { __omherPickFolder: string; __omherMockAgents: string[] };
    w.__omherPickFolder = "/home/you/code/omher";
    w.__omherMockAgents = ["claude", "codex", "omo", "dsh", "omh"];
  });
  // shots are 900x600, laid out at that size from the start
  if (process.env.OMHER_SHOTS) await page.setViewportSize({ width: 900, height: 600 });
  await page.goto("/");
  await page.getByTestId("session-new").click();
  await page.getByTestId(`session-agent-${agent}`).click();
  await page.getByTestId("session-folder").click();
  await page.getByTestId("session-choose").click();
  await page.getByTestId("composer").fill("/status");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("session-status")).toHaveText("Ready");
}

/** Start a long turn, then send `texts` while it runs. */
async function busy(page: Page, ...texts: string[]) {
  const box = page.getByTestId("composer");
  await box.fill("/slow");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("session-status")).toHaveText("Working");
  for (const t of texts) {
    await box.fill(t);
    await page.keyboard.press("Enter");
    await expect(bubble(page, t)).toHaveAttribute("data-held", "true");
  }
}
const bubble = (page: Page, text: string) => page.getByTestId("bubble-user").filter({ hasText: text });

test("Codex: a waiting message has no buttons and goes out after the turn", async ({ page }) => {
  await running(page, "codex");
  await busy(page, "also check the changelog");
  const b = bubble(page, "also check the changelog");
  await expect(b.getByTestId("bubble-queued")).toHaveText("Waiting");
  await b.hover();
  await expect(b.getByTestId("queue-acts")).toHaveCount(0);
  await expect(b.getByTestId("queue-mark")).toHaveCount(0);
  // held in omher: not sent to the agent yet
  expect(await sent(page)).toEqual(["/status", "/slow"]);
  await expect.poll(() => sent(page), { timeout: 15000 }).toEqual(["/status", "/slow", "also check the changelog"]);
});

test("shots: Codex waiting messages", async ({ page }) => {
  test.skip(!process.env.OMHER_SHOTS, "OMHER_SHOTS not set");
  await running(page, "codex");
  await busy(page, "also check the changelog", "then run the tests");
  await bubble(page, "then run the tests").hover();
  await shot(page, "codex");
});

async function shot(page: Page, name: string) {
  await page.screenshot({ path: `${SHOTS}/steer-queue-sessions-${name}.png` });
}
