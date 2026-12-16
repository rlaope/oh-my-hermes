// A Multi-Bot Room's message box keeps its unsent text per room (drafts.ts `room/<id>`), like a bot chat:
// switching rooms or leaving Rooms for another chat and coming back leaves the draft where it was typed,
// and one room's draft never shows up in another room's box.
import { expect, test, type Page } from "@playwright/test";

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
      if (msg.id === "rd1") res(msg);
    };
    ws.send(JSON.stringify({ id: "rd1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}

async function openRoom(page: Page, roomId: string) {
  await page.getByTestId(`side-room-${roomId}`).click();
  await expect(page.getByTestId("room-msg-input")).toBeEnabled();
}

test.beforeEach(async () => {
  await mock("mock.reset");
  await mock("mock.roomSeed", { room_id: "room-a", name: "Room A", members: ["kami", "friren"], driver_status: "idle" });
  await mock("mock.roomSeed", { room_id: "room-b", name: "Room B", members: ["kami", "friren"], driver_status: "idle" });
});

test("each room keeps its own unsent text across room switches and across leaving Rooms", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("side-room-room-a")).toBeVisible();

  await openRoom(page, "room-a");
  const box = page.getByTestId("room-msg-input");
  await box.fill("typed in room A");

  // another room starts empty: the draft does not leak across rooms
  await openRoom(page, "room-b");
  await expect(box).toHaveValue("");
  await box.fill("typed in room B");

  // and coming back restores each room's own text
  await openRoom(page, "room-a");
  await expect(box).toHaveValue("typed in room A");

  // leaving Rooms for a bot's chat and returning keeps the room's draft too
  await page.getByTestId("bot-kami").click();
  await expect(page.getByTestId("composer")).toBeEnabled();
  await openRoom(page, "room-a");
  await expect(box).toHaveValue("typed in room A");
  await openRoom(page, "room-b");
  await expect(box).toHaveValue("typed in room B");

  // sending clears the room's draft
  await openRoom(page, "room-a");
  await page.getByTestId("room-send-btn").click();
  await expect(box).toHaveValue("");
});
