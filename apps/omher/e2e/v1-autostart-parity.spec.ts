// PR 3 E2E (rule 91): Start at login toggle in Settings › General › System + SubagentsTab delegation controls
import { expect, test } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "x1") res(msg);
    };
    ws.send(JSON.stringify({ id: "x1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("3A: Start at login toggle persists in Settings › General › System", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await page.getByTestId("nav-settings").click();
  const toggle = page.getByTestId("set-autostart");
  await expect(toggle).toBeVisible();
  await expect(toggle).toHaveAttribute("aria-checked", "false");
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-checked", "true");
  // Reload page and confirm Launch at login state persisted
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await page.getByTestId("nav-settings").click();
  await expect(page.getByTestId("set-autostart")).toHaveAttribute("aria-checked", "true");
  await page.getByTestId("set-autostart").click();
  await expect(page.getByTestId("set-autostart")).toHaveAttribute("aria-checked", "false");
});

test("3B: SubagentsTab displays profile-wide active delegation and toggles spawn pause", async ({ page }) => {
  await mock("mock.delegation", {
    supported: true,
    paused: false,
    max_spawn_depth: 2,
    max_concurrent_children: 3,
    active: [
      {
        subagent_id: "sub-profile-1",
        parent_id: null,
        depth: 1,
        goal: "Background verification task",
        delegation_id: "del-1",
        model: "claude-sonnet",
        status: "running",
        tool_count: 5,
        started_at: Math.floor(Date.now() / 1000) - 30,
      },
    ],
  });

  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await page.getByTestId("panel-button").click();
  await page.getByTestId("panel-tab-details").click();
  await page.getByTestId("details-tool-subagents").click();
  await expect(page.getByTestId("delegation-bar")).toContainText("1 / 3");
  await expect(page.getByTestId("subagent-active-sub-profile-1")).toContainText("Background verification task");

  const pauseBtn = page.getByTestId("delegation-pause-btn");
  await pauseBtn.click();
  await expect(page.getByTestId("delegation-bar")).toContainText("paused");
  await pauseBtn.click();
  await expect(page.getByTestId("delegation-bar")).toContainText("1 / 3");
});
