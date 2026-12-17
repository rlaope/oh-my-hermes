// A room row in the sidebar shows the room's last activity time on the right, using the same shortTime label as a
// bot row, and swaps it for the ⋯ button on hover; a room without updated_at shows no time.
import { expect, test } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const NOW = Date.UTC(2026, 3, 1, 12, 10) / 1000;

async function mock(op: string, params: Record<string, unknown> = {}): Promise<void> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<{ ok: boolean }>((res) => {
    ws.onmessage = (message) => {
      const value = JSON.parse(String(message.data));
      if (value.id === "x1") res(value);
    };
    ws.send(JSON.stringify({ id: "x1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
}

test.beforeEach(async ({ page }) => {
  await page.clock.install({ time: NOW * 1000 });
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

test("a room time updates without new data and makes way for pointer and keyboard actions", async ({ page }) => {
  await page.goto("/");
  const row = page.getByTestId("side-room-room-a");
  const time = page.getByTestId("side-room-time-room-a");
  const more = page.getByTestId("side-room-more-room-a");
  await expect(row).toBeVisible();
  await expect(time).toHaveText("now");
  await expect(page.getByTestId("side-room-time-room-b")).toHaveCount(0);
  await page.clock.fastForward(31_000);
  await expect(time).toHaveText(/^\d{2}:\d{2}$/);

  await row.focus();
  await expect(time).toHaveCSS("visibility", "hidden");
  await expect(more).toHaveCSS("opacity", "1");
  await page.keyboard.press("Tab");
  await expect(more).toBeFocused();
  await expect(time).toHaveCSS("visibility", "hidden");
  await page.getByTestId("side-room-room-b").focus();
  await expect(time).toBeVisible();
  await row.hover();
  await expect(time).toHaveCSS("visibility", "hidden");
  await expect(more).toHaveCSS("opacity", "1");

  await page.getByTestId("side-rooms-select").click();
  await page.getByTestId("side-room-pick-room-a").hover();
  await expect(more).toHaveCount(0);
  await expect(time).toBeVisible();
});

test("short and overflowing room names keep the time over the action slot", async ({ page }) => {
  await mock("mock.roomSeed", {
    room_id: "long",
    name: "An unusually long room name ".repeat(4),
    members: ["kami", "friren"],
    driver_status: "idle",
    updated_at: NOW - 120,
  });
  await page.goto("/");
  for (const id of ["room-a", "long"]) {
    const row = page.getByTestId(`side-room-${id}`);
    await expect(row).toBeVisible();
    const layout = await row.evaluate((el) => {
      const name = el.querySelector(".side-room-name")!;
      const time = el.querySelector(".side-room-time")!.getBoundingClientRect();
      const menu = el.parentElement!.querySelector(".side-room-more")!.getBoundingClientRect();
      return {
        sharesSlot: time.left < menu.right && time.right > menu.left,
        gap: time.left - name.getBoundingClientRect().right,
        truncated: name.scrollWidth > name.clientWidth,
      };
    });
    expect(layout.sharesSlot).toBe(true);
    expect(layout.gap).toBeGreaterThan(0);
    expect(layout.truncated).toBe(id === "long");
  }
});
