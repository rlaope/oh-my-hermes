// A room row in the sidebar shows the room's last activity time on the right, using the same shortTime label as a
// bot row, and swaps it for the ⋯ button on hover; a room without updated_at shows no time.
import { expect, test } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const NOW = Math.floor(Date.now() / 1000);

async function mock(op: string, params: Record<string, unknown> = {}): Promise<void> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  await new Promise<void>((res) => {
    ws.onmessage = () => res();
    ws.send(JSON.stringify({ id: "x1", op, ...params }));
  });
  ws.close();
}

test.beforeEach(async () => {
  await mock("mock.reset");
  await mock("mock.roomSeed", {
    room_id: "room-a",
    name: "Room A",
    members: ["kami", "friren"],
    driver_status: "idle",
    updated_at: NOW - 30,
  });
  await mock("mock.roomSeed", { room_id: "room-b", name: "Room B", members: ["kami", "friren"], driver_status: "idle" });
});

test("a room row shows its last activity time on the right and swaps it for ⋯ on hover", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("side-room-room-a")).toBeVisible();
  const time = page.getByTestId("side-room-time-room-a");
  await expect(time).toBeVisible();
  await expect(time).toContainText(/\S+/);
  await expect(page.getByTestId("side-room-time-room-b")).toHaveCount(0);
  await page.getByTestId("side-room-room-a").hover();
  await expect(time).toHaveCSS("visibility", "hidden");
});
