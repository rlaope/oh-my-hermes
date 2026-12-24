// Multi-Bot Rooms appear on the Kanban board next to the bots' chats: a working room sits under Working, a room
// waiting on the person under Needs you, a quiet recent room under Done; old idle rooms stay off the board, and
// clicking a room card opens that room.
import { expect, test, type Locator, type Page } from "@playwright/test";
import { answer } from "./answer";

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
  // A sidebar selection opens the chat even in the Kanban layout. Use its return bar to reach the board.
  await page.getByTestId("bot-kami").click();
  await expect(page.getByTestId("kanban-return-bar")).toBeVisible();
  await expect(page.getByTestId("kanban-view")).toHaveCount(0);
  await page.getByTestId("kanban-return-btn").click();
  await expect(page.getByTestId("kanban-view")).toBeVisible();
}

async function expectRoomCountClearOfAvatars(card: Locator) {
  const gap = await card.evaluate((el) => {
    const faces = el.querySelectorAll(".kb-avatars img");
    const count = el.querySelector(".kb-av-more, .kb-card-bot")!;
    return count.getBoundingClientRect().left - faces[faces.length - 1].getBoundingClientRect().right;
  });
  expect(gap).toBeGreaterThan(0);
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
        kind: "approval",
        member_id: "kami",
        display_name: "Kami",
        task_id: "t1",
        execution_generation: 1,
        request_id: "request-1",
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

test("a room card stacks up to three member avatars and counts the rest", async ({ page }) => {
  await mock("mock.roomSeed", {
    room_id: "room-many",
    name: "Big Review",
    members: ["kami", "friren", "default", "omh-tui", "hermes"],
    driver_status: "idle",
    updated_at: NOW - 180,
  });
  await openKanban(page);
  const card = page.getByTestId("kanban-card-room:room-many");
  await expect(card).toBeVisible();
  await expect(card.getByTestId("kb-card-avatars").locator("img")).toHaveCount(3);
  await expect(card.locator(".kb-av-more")).toHaveText("+2");
  await expect(card).toContainText("5 members");
  await expect(card.getByTestId("kb-room-ring")).toHaveCount(0);
  await expectRoomCountClearOfAvatars(card);
});

test("room cards follow the room's own state and clicking one opens that room", async ({ page }) => {
  await openKanban(page);

  const work = page.getByTestId("kanban-card-room:room-work");
  await expect(work).toBeVisible();
  await expect(page.getByTestId("kanban-col-working").getByTestId("kanban-card-room:room-work")).toBeVisible();
  await expect(work).toContainText("Release Triage");
  await expect(work).toContainText("2 members");
  await expect(work.getByTestId("kb-card-avatars").locator("img")).toHaveCount(2);
  await expect(work.getByTestId("kb-card-avatars").getByTestId("kb-room-ring")).toHaveClass(/ui-ring/);
  await expectRoomCountClearOfAvatars(work);

  const need = page.getByTestId("kanban-card-room:room-need");
  await expect(page.getByTestId("kanban-col-needs_you").getByTestId("kanban-card-room:room-need")).toBeVisible();
  await expect(need).toContainText("Approve the release note");
  await expect(need.getByTestId("kb-room-ring")).toHaveCount(0);

  await expect(page.getByTestId("kanban-col-done").getByTestId("kanban-card-room:room-idle")).toBeVisible();
  await expect(page.getByTestId("kanban-card-room:room-old")).toHaveCount(0);

  await work.click();
  await expect(page.getByTestId("rooms-page")).toBeVisible();
  await expect(page.getByTestId("rooms-page").locator(".rm-chat-title")).toHaveText("Release Triage");
  // a room opened from the board carries the chat window's same return bar, and both ways back reach the board
  const bar = page.getByTestId("kanban-return-bar");
  await expect(bar).toBeVisible();
  await expect(bar).toHaveClass(/kb-return-bar/);
  await expect(page.getByTestId("kanban-return-btn")).toHaveClass(/kb-return-btn/);
  await page.getByTestId("kanban-return-btn").click();
  await expect(page.getByTestId("kanban-view")).toBeVisible();
  await expect(page.getByTestId("rooms-page")).toHaveCount(0);
  await work.click();
  await expect(page.getByTestId("rooms-page")).toBeVisible();
  await page.getByTestId("page-back").click();
  await expect(page.getByTestId("kanban-view")).toBeVisible();
});

test("a sidebar room keeps the focused chat's own way back to Kanban", async ({ page }) => {
  await openKanban(page);
  const board = page.getByTestId("kanban-view");
  const bar = page.getByTestId("kanban-return-bar");
  const sidebarRoom = page.getByTestId("side-room-room-need");
  await board.locator('button[data-kind="bot"]').first().press("Enter");
  await expect(bar).toBeVisible();
  await sidebarRoom.click();
  await expect(page.getByTestId("rooms-page")).toBeVisible();
  await expect(bar).toHaveCount(0);
  await page.getByTestId("page-back").press("Enter");
  await expect(page.getByTestId("rooms-page")).toHaveCount(0);
  await expect(board).toHaveCount(0);
  await expect(bar).toBeVisible();
  await page.getByTestId("kanban-return-btn").press("Enter");
  await expect(board).toBeVisible();

  await page.getByTestId("kanban-card-room:room-work").press("Enter");
  await expect(bar).toBeVisible();
  await sidebarRoom.click();
  await expect(page.getByTestId("rooms-page").locator(".rm-chat-title")).toHaveText("Docs Review");
  await expect(bar).toHaveCount(0);
  await page.getByTestId("page-back").press("Enter");
  await expect(board).toBeVisible();
});

for (const approval of [true, false]) {
  for (const success of [true, false]) {
    test(`room ${approval ? "approvals" : "recovery actions"} lock all tasks until the first decision ${success ? "succeeds" : "fails"}`, async ({ page }) => {
      const seed = (label: string) => mock("mock.roomSeed", {
        room_id: "room-need", name: "Docs Review", members: ["kami", "friren"], driver_status: "blocked",
        pending_actions: ["kami", "friren"].map((member_id, i) => ({
          kind: approval ? "approval" : "retry", member_id, display_name: `${label} for ${member_id}`,
          task_id: `task-${i}`, execution_generation: i + 1,
          ...(approval ? { request_id: `request-${i}`, command: "pnpm test" } : {}),
        })),
      });
      await seed("Waiting");
      const decisions: { op: string; task_id: string; choice?: string }[] = [];
      let release: () => void;
      await page.routeWebSocket((url) => url.port === String(MOCK), (ws) => {
        const server = ws.connectToServer();
        ws.onMessage((raw) => {
          const msg = JSON.parse(String(raw));
          if (!["rooms.approve", "rooms.retry", "rooms.discard"].includes(msg.op)) return server.send(raw);
          decisions.push(msg);
          const done = () => ws.send(JSON.stringify(success || msg.task_id !== "task-0"
            ? { id: msg.id, ok: true, result: {} }
            : { id: msg.id, ok: false, error: { code: "failed", message: "Action refused" } }));
          if (msg.task_id === "task-0") release = done;
          else done();
        });
      });
      await page.goto("/");
      await page.getByTestId("side-room-room-need").click();
      const stack = page.getByTestId("room-pending-actions");
      const first = page.getByTestId(approval ? "room-approve-once" : "room-retry-btn").first();
      const second = page.getByTestId(approval ? "room-approve-deny" : "room-discard-btn").last();
      await answer(first);
      await expect.poll(() => decisions.length).toBe(1);
      expect(decisions[0]).toMatchObject({ task_id: "task-0", ...(approval ? { op: "rooms.approve", choice: "once" } : { op: "rooms.retry" }) });
      await expect(stack.locator("button:disabled")).toHaveCount(4);
      await second.click({ force: true });
      await seed("Refreshed");
      await expect(stack).toContainText("Refreshed for friren");
      await expect(second).toBeDisabled();
      release!();
      await expect(second).toBeEnabled();
      expect(decisions).toHaveLength(1);
      await answer(second);
      await expect.poll(() => decisions.length).toBe(2);
      await expect(second).toBeEnabled();
      expect(decisions).toHaveLength(2);
      expect(decisions[1]).toMatchObject({ task_id: "task-1", ...(approval ? { op: "rooms.approve", choice: "deny" } : { op: "rooms.discard" }) });
    });
  }
}

test("board search finds rooms by member profiles and display names", async ({ page }) => {
  // The default profile is called Hermes. The OMH TUI display name belongs to omh-tui.
  await mock("mock.roomSeed", {
    room_id: "room-aliases",
    name: "Weekly Sync",
    members: ["DEFAULT", "OMH TUI"],
    driver_status: "idle",
    updated_at: NOW - 180,
  });
  await openKanban(page);
  const work = page.getByTestId("kanban-card-room:room-work");
  const aliases = page.getByTestId("kanban-card-room:room-aliases");
  const search = page.getByTestId("kanban-search");
  await expect(work).toBeVisible();
  await expect(aliases).toBeVisible();

  await search.fill("fRIrEn");
  await expect(work).toBeVisible();
  await expect(page.getByTestId("kanban-card-room:room-need")).toBeVisible();
  await expect(page.getByTestId("kanban-card-room:room-idle")).toBeVisible();
  await expect(aliases).toHaveCount(0);

  await search.fill("hErMeS");
  await expect(aliases).toBeVisible();
  await expect(work).toHaveCount(0);

  await search.fill("triage");
  await expect(work).toBeVisible();
  await expect(page.getByTestId("kanban-card-room:room-need")).toHaveCount(0);
  await expect(aliases).toHaveCount(0);

  await search.fill("omh-tui");
  await expect(aliases).toBeVisible();
  await search.fill("not-a-member");
  await expect(aliases).toHaveCount(0);
  await expect(work).toHaveCount(0);
});

test("link a real board entry locally, reopen from the card and unlink without changing the task", async ({ page }) => {
  const task = { id: "t_97b871c5", assignee: "kami", title: "Release checks", status: "blocked" };
  await mock("mock.board", { board: { state: "ok", board: "release", tasks: [task] } });
  await openKanban(page);
  const link = page.getByTestId("kb-task-room-work");
  await link.click();
  const modal = page.getByTestId("kb-task-dialog");
  await modal.getByRole("searchbox").fill("Release");
  await modal.getByTestId("kb-task-pick-t_97b871c5").click();
  await expect(link).toContainText(task.id);
  await expect(page.getByTestId("kb-task-room-need")).not.toContainText(task.id);
  await page.getByTestId("kanban-card-room:room-work").click();
  await expect(page.getByTestId("rooms-page")).toBeVisible();
  await page.getByTestId("kanban-return-btn").click();
  await expect(link).toContainText(task.id);
  await mock("mock.board", { board: { state: "ok", board: "other", tasks: [] } });
  await link.press("Enter");
  await expect(modal.getByTestId("items-page-id")).toHaveText(task.id);
  await expect(modal.getByTestId("items-page-title")).toBeVisible();
  await expect(modal.getByTestId("items-comment-box")).toHaveCount(0);
  await expect(modal.getByTestId("items-unblock")).toHaveCount(0);
  const calls = (await mock("mock.calls")).calls as { op: string; params: Record<string, unknown> }[];
  expect(calls.filter((row) => row.op === "kanban.show").map((row) => row.params)).toContainEqual({
    bot: "kami", board: "release", task: task.id,
  });
  await modal.getByTestId("kb-task-unlink").click();
  await expect(link).not.toContainText(task.id);
  await expect(modal).toHaveCount(0);
  const writes = (await mock("mock.calls")).calls.filter((row: { op: string }) =>
    ["kanban.comment", "kanban.unblock", "rooms.context"].includes(row.op));
  expect(writes).toEqual([]);
});
