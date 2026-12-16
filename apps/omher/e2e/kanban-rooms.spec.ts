// Multi-Bot Rooms appear on the Kanban board next to the bots' chats: a working room sits under Working, a room
// waiting on the person under Needs you, a quiet recent room under Done; old idle rooms stay off the board, and
// clicking a room card opens that room.
import { expect, test, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const NOW = Math.floor(Date.now() / 1000);

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "kr1") res(msg);
    };
    ws.send(JSON.stringify({ id: "kr1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}

async function openKanban(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await page.getByTestId("nav-settings").click();
  await expect(page.getByTestId("appearance")).toBeVisible();
  await page.getByTestId("layout-view-seg").getByRole("radio", { name: /kanban/i }).click();
  await page.getByTestId("bot-kami").click();
  await expect(page.getByTestId("kanban-view")).toBeVisible();
}

test.beforeEach(async () => {
  await mock("mock.reset");
  await mock("mock.roomSeed", {
    room_id: "room-work",
    name: "Release Triage",
    members: ["kami", "friren"],
    driver_status: "working",
    updated_at: NOW - 60,
  });
  await mock("mock.roomSeed", {
    room_id: "room-need",
    name: "Docs Review",
    members: ["kami", "friren"],
    driver_status: "idle",
    updated_at: NOW - 120,
    pending_actions: [
      {
        kind: "blocked",
        member_id: "kami",
        display_name: "Kami",
        task_id: "t1",
        execution_generation: 1,
        description: "Approve the release note",
      },
    ],
  });
  await mock("mock.roomSeed", {
    room_id: "room-idle",
    name: "Quiet Room",
    members: ["kami", "friren"],
    driver_status: "idle",
    updated_at: NOW - 600,
  });
  await mock("mock.roomSeed", {
    room_id: "room-old",
    name: "Old Chatter",
    members: ["kami", "friren"],
    driver_status: "idle",
    updated_at: NOW - 48 * 3600,
  });
});

test("room cards follow the room's own state and clicking one opens that room", async ({ page }) => {
  await openKanban(page);

  const work = page.getByTestId("kanban-card-room:room-work");
  await expect(work).toBeVisible();
  await expect(page.getByTestId("kanban-col-working").getByTestId("kanban-card-room:room-work")).toBeVisible();
  await expect(work).toContainText("Release Triage");
  await expect(work).toContainText("2 members");

  const need = page.getByTestId("kanban-card-room:room-need");
  await expect(page.getByTestId("kanban-col-needs_you").getByTestId("kanban-card-room:room-need")).toBeVisible();
  await expect(need).toContainText("Approve the release note");

  await expect(page.getByTestId("kanban-col-done").getByTestId("kanban-card-room:room-idle")).toBeVisible();
  await expect(page.getByTestId("kanban-card-room:room-old")).toHaveCount(0);

  await work.click();
  await expect(page.getByTestId("rooms-page")).toBeVisible();
  await expect(page.getByTestId("rooms-page").locator(".rm-chat-title")).toHaveText("Release Triage");
  await page.getByTestId("page-back").click();
  await expect(page.getByTestId("kanban-view")).toBeVisible();
});
