// A room's reading position survives leaving it: switching rooms or leaving Rooms for another chat and coming back
// puts the room timeline back where the person was scrolled; a room left at the bottom still returns at the live
// tail, messages that arrived meanwhile included; sending from a restored reading position follows the message down.
import { expect, test, type Page } from "@playwright/test";
import { mock, usePlatform } from "./term-find-helpers";

const rows = (count: number, tag: string) =>
  Array.from({ length: count }, (_, i) => ({
    seq: i + 1,
    event_id: `${tag}-${i + 1}`,
    sender: "kami",
    profile: "kami",
    kind: "message.member",
    text: `Row ${i + 1} — ${tag} reply text that takes a line or two to read in the room timeline.`,
  }));

test.beforeEach(async () => {
  await mock("mock.reset");
  await mock("mock.roomSeed", { room_id: "room-a", name: "Room A", members: ["kami", "friren"], driver_status: "idle", events: rows(60, "A") });
  await mock("mock.roomSeed", { room_id: "room-b", name: "Room B", members: ["kami", "friren"], driver_status: "idle", events: rows(30, "B") });
});

const tl = (page: Page) => page.getByTestId("room-timeline");
const top = (page: Page) => tl(page).evaluate((el) => Math.round(el.scrollTop));
const gap = (page: Page) => tl(page).evaluate((el) => Math.round(el.scrollHeight - el.scrollTop - el.clientHeight));

async function openRoom(page: Page, roomId: string) {
  await page.getByTestId(`side-room-${roomId}`).click();
  await expect(page.getByTestId("room-msg-input")).toBeEnabled();
}

async function openLongRoom(page: Page) {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await usePlatform(page);
  await page.goto("/");
  await expect(page.getByTestId("side-room-room-a")).toBeVisible();
  await openRoom(page, "room-a");
  await expect(page.getByTestId("room-msg-60")).toBeVisible();
  await expect.poll(() => gap(page)).toBeLessThan(40);
}

async function scrollUpToRead(page: Page): Promise<number> {
  await tl(page).evaluate((el) => {
    el.scrollTop = Math.max(100, el.scrollHeight - el.clientHeight - 700);
  });
  await expect.poll(() => gap(page)).toBeGreaterThan(80);
  const at = await top(page);
  expect(at).toBeGreaterThan(50);
  return at;
}

test("switching rooms and back restores the room's reading position", async ({ page }) => {
  await openLongRoom(page);
  const before = await scrollUpToRead(page);
  await openRoom(page, "room-b");
  await expect(page.getByTestId("room-msg-30")).toBeVisible();
  await openRoom(page, "room-a");
  await expect(page.getByTestId("room-msg-60")).toBeVisible();
  await expect.poll(async () => Math.abs((await top(page)) - before)).toBeLessThan(6);
  expect(await gap(page)).toBeGreaterThan(80);
});

test("leaving Rooms for another chat and coming back restores the room's reading position", async ({ page }) => {
  await openLongRoom(page);
  const before = await scrollUpToRead(page);
  await page.getByTestId("bot-kami").click();
  await expect(page.getByTestId("composer")).toBeVisible();
  await openRoom(page, "room-a");
  await expect(page.getByTestId("room-msg-60")).toBeVisible();
  await expect.poll(async () => Math.abs((await top(page)) - before)).toBeLessThan(6);
  expect(await gap(page)).toBeGreaterThan(80);
});

test("a room left at the bottom returns at the live tail, with messages that arrived meanwhile", async ({ page }) => {
  await openLongRoom(page);
  await openRoom(page, "room-b");
  await expect(page.getByTestId("room-msg-30")).toBeVisible();
  await mock("mock.roomSeed", {
    room_id: "room-a",
    name: "Room A",
    members: ["kami", "friren"],
    driver_status: "idle",
    events: [...rows(60, "A"), { seq: 61, event_id: "A-61", sender: "kami", profile: "kami", kind: "message.member", text: "Arrived while the room was closed." }],
  });
  await openRoom(page, "room-a");
  await expect(page.getByTestId("room-msg-61")).toBeVisible();
  await expect.poll(() => gap(page)).toBeLessThan(40);
});

test("sending from a restored reading position jumps back to the bottom", async ({ page }) => {
  await openLongRoom(page);
  const before = await scrollUpToRead(page);
  await openRoom(page, "room-b");
  await expect(page.getByTestId("room-msg-30")).toBeVisible();
  await openRoom(page, "room-a");
  await expect(page.getByTestId("room-msg-60")).toBeVisible();
  await expect.poll(async () => Math.abs((await top(page)) - before)).toBeLessThan(6);
  expect(await gap(page)).toBeGreaterThan(80);
  await page.getByTestId("room-msg-input").fill("A follow-up from the reading position");
  await expect(page.getByTestId("room-send-btn")).toBeEnabled();
  await page.getByTestId("room-send-btn").click();
  await expect(page.getByTestId("room-msg-input")).toHaveValue("");
  await expect.poll(() => gap(page)).toBeLessThan(40);
});
