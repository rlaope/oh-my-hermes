// Room Factory Workspace E2E: verifies 2-pane Room layout (top Memory card with inline candidate approval
// and lineage provenance, 5-column Board with cross-model Checking & inline Needs you actions, bottom
// Workbenches strip, sidebar board summary, empty /dag quick-fill, and split toggle persistence).
import { expect, test } from "@playwright/test";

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
      if (msg.id === "rw1") res(msg);
    };
    ws.send(JSON.stringify({ id: "rw1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("room factory workspace renders memory rules, 5-column board, inline approval, lineage, and workbenches", async ({ page }) => {
  await mock("mock.memorySeed", {
    records: [
      {
        id: "rec_release_gate",
        state: "record",
        record_type: "rule",
        summary: "Releases wait for explicit user approval",
        subject: "release",
        tags: ["release"],
        scope_kind: "project",
        scope_ref: "oh-my-hermes",
        pinned: true,
        created_at: "2026-12-20T09:00:00Z",
        updated_at: "2026-12-20T09:00:00Z",
        recall_count: 4,
        last_served_at: "2026-12-21T05:00:00Z",
      },
    ],
    candidates: [
      {
        id: "cand_empty_csv",
        state: "candidate",
        record_type: "lesson",
        summary: "Exports handle empty rows without crashing",
        subject: "csv",
        tags: ["csv"],
        scope_kind: "project",
        scope_ref: "oh-my-hermes",
        pinned: false,
        created_at: "2026-12-21T05:20:00Z",
        updated_at: "2026-12-21T05:20:00Z",
        recall_count: 0,
        last_served_at: "",
      },
    ],
    lineage: {
      rec_release_gate: {
        ancestors: [
          {
            record_id: "inc_20261215",
            summary: "Unapproved preview tag shipped before changelog check",
            record_type: "incident",
            subject: "release",
            created_at: "2026-12-15T10:00:00Z",
            hop: 1,
          },
        ],
        descendants: [],
      },
    },
  });

  await mock("mock.board", {
    board: {
      state: "ok",
      board: "default",
      boards: ["default", "eng"],
      hermes_version_ok: true,
      min: "0.23.5",
      dispatcher_presence: "observed",
      selection_capped: false,
      tasks: [
        {
          id: "t_00000011",
          title: "Build CSV export endpoint",
          status: "running",
          lane: "running",
          evidence: "running",
          assignee: "kami",
          parents: [],
          children: [],
          created_at: NOW - 240,
          updated_at: NOW - 20,
          started_at: NOW - 200,
          completed_at: null,
          runs: 2,
          retry_pending: true,
          block_reason: "Check found: empty rows break CSV",
          contract: { kind: "pr", repo: "sionic/app", pr_url: "https://github.com/sionic/app/pull/42", pr_number: 42, ci: "pending" },
          worker: { model: "Sonnet 5.5", effort: "high", tokens: 1200, turns: 4, tools: 8 },
        },
        {
          id: "t_00000012",
          title: "Add Export button to members page",
          status: "done",
          lane: "done",
          evidence: "verified",
          assignee: "friren",
          parents: [],
          children: [],
          created_at: NOW - 500,
          updated_at: NOW - 60,
          started_at: NOW - 450,
          completed_at: NOW - 60,
          runs: 1,
          retry_pending: false,
          contract: { kind: "pr", repo: "sionic/app", pr_url: "https://github.com/sionic/app/pull/43", pr_number: 43, ci: "success" },
          worker: { model: "GPT-6.3 Astra", effort: "medium", tokens: 900, turns: 3, tools: 5 },
        },
      ],
    },
  });

  await mock("mock.runSet", {
    bot: "kami",
    run: {
      id: "dag-csv-1",
      kind: "dag",
      owner: { type: "bot", id: "kami" },
      title: "CSV Export",
      state: "running",
      started: NOW - 220,
      updated: NOW - 10,
      origin: { kind: "room", session: "20261221_sess_eng", source: "bot_room", title: "Group: room-eng" },
      nodes: [
        {
          id: "n-build",
          label: "Implement toCsv helper",
          deps: [],
          layer: 0,
          state: "done",
          role: "build",
          model: "Sonnet 5.5",
          summary: "Implemented RFC 4180 writer",
          attempts: [{ n: 1, outcome: "accepted", model: "Sonnet 5.5" }],
        },
        {
          id: "n-verify",
          label: "Cross-check csv-api edge cases",
          deps: ["n-build"],
          layer: 1,
          state: "running",
          role: "verify",
          model: "GPT-6.3 Astra",
          attempts: [{ n: 1, outcome: "open", model: "GPT-6.3 Astra" }],
        },
        {
          id: "n-e2e",
          label: "Run members export e2e",
          deps: ["n-verify"],
          layer: 2,
          state: "waiting",
          role: "build",
          attempts: [],
        },
      ],
    },
  });

  await mock("mock.roomSeed", {
    room_id: "room-eng",
    name: "Engineering",
    members: ["kami", "friren", "default"],
    driver_status: "working",
    updated_at: NOW - 15,
    member_activity: [
      { member_id: "kami", profile: "kami", display_name: "Kami", status: "running", round_index: 1, started_at: NOW - 40, tool: "omh_dag" },
      { member_id: "friren", profile: "friren", display_name: "Friren", status: "running", round_index: 1, started_at: NOW - 25, tool: "terminal" },
      { member_id: "default", profile: "default", display_name: "Hermes", status: "idle" },
    ],
    pending_actions: [
      {
        kind: "approval",
        member_id: "default",
        display_name: "Hermes",
        task_id: "t_rel_1",
        execution_generation: 1,
        request_id: "req-rel-1",
        command: "gh release create v1.4.0",
        description: "Release CSV export to everyone",
        reason: "Rule: Releases wait for explicit user approval",
      },
    ],
    events: [
      { seq: 1, event_id: "e1", sender: "user", actor_kind: "user", kind: "message", text: "/dag Add CSV export", created_at: NOW - 200 },
      { seq: 2, event_id: "e2", sender: "Kami", profile: "kami", actor_kind: "agent", kind: "message", text: "Handing out cards across the team.", created_at: NOW - 180 },
    ],
  });
  await mock("rooms.context", {
    bot: "kami",
    room_id: "room-eng",
    purpose: "CSV export sprint",
    notes: "Always verify empty-row exports",
    routing: "lead",
    lead_member_id: "kami",
  });

  await page.goto("/");
  await page.getByTestId("side-room-room-eng").click();
  await expect(page.getByTestId("room-memory-card")).toBeVisible();
  await expect(page.getByTestId("room-board")).toBeVisible();
  await expect(page.getByTestId("room-workbenches")).toBeVisible();

  // Memory card shows pending candidate + inline Approve -> updates approved count
  await expect(page.getByTestId("room-memory-new-count")).toContainText("1 new");
  await page.getByTestId("room-mem-approve-cand_empty_csv").click();
  await expect(page.getByTestId("room-memory-new-count")).toHaveCount(0);
  await expect(page.getByTestId("room-memory-card")).toContainText("Exports handle empty rows without crashing");

  // Expand memory and inspect provenance lineage on the release rule
  await page.getByTestId("room-memory-toggle").click();
  await page.getByTestId("room-mem-rec-rec_release_gate").click();
  await expect(page.getByTestId("room-memory-lineage")).toContainText("Unapproved preview tag shipped before changelog check");

  // Board columns show all 5 lanes with cross-model Checking & Deny-first risky approval
  await expect(page.getByTestId("room-board-col-todo")).toContainText("Run members export e2e");
  await expect(page.getByTestId("room-board-col-working")).toContainText("Build CSV export endpoint");
  await expect(page.getByTestId("room-board-col-checking")).toContainText("Cross-check csv-api edge cases");
  await expect(page.getByTestId("room-board-col-checking").getByTestId("room-card-cross-model")).toBeVisible();
  await expect(page.getByTestId("room-board-col-done")).toContainText("Add Export button to members page");

  const needsCol = page.getByTestId("room-board-col-needs_you");
  await expect(needsCol).toContainText("Release CSV export to everyone");
  // Risky release command puts Deny first before Allow once
  const inlineBtns = needsCol.getByTestId("room-card-inline-acts").locator("button");
  await expect(inlineBtns.nth(0)).toHaveAttribute("data-testid", "room-card-deny");
  await expect(inlineBtns.nth(1)).toHaveAttribute("data-testid", "room-card-allow");

  // Workbenches strip shows awake count & tiles
  await expect(page.getByTestId("room-workbenches-awake")).toContainText("awake");
  await expect(page.getByTestId("room-workbench-kami")).toBeVisible();

  // Sidebar room row reflects live Board summary
  await expect(page.getByTestId("side-room-sub-room-eng")).toContainText("Board ·");

  // Toggling Board collapses the right drawer smoothly and remembers the choice across reload
  await page.getByTestId("room-board-toggle").click();
  await expect(page.getByTestId("room-workspace-right")).toHaveAttribute("data-open", "false");
  await expect(page.getByTestId("room-workspace-right")).toBeHidden();
  await page.reload();
  await page.getByTestId("side-room-room-eng").click();
  await expect(page.getByTestId("room-workspace-right")).toHaveAttribute("data-open", "false");
  await page.getByTestId("room-board-toggle").click();
  await expect(page.getByTestId("room-workspace-right")).toHaveAttribute("data-open", "true");
  await expect(page.getByTestId("room-workspace-right")).toBeVisible();

  // Left sidebar collapse toggle expands Room Factory to full width and restores cleanly
  await page.getByTestId("room-sidebar-toggle").click();
  await expect(page.getByTestId("window")).toHaveAttribute("data-sidebar-hidden", "true");
  await page.getByTestId("room-sidebar-toggle").click();
  await expect(page.getByTestId("window")).not.toHaveAttribute("data-sidebar-hidden", "true");
});

test("empty room board offers a non-sending /dag quick-fill button", async ({ page }) => {
  await mock("mock.board", { board: { state: "ok", board: "default", boards: ["default"], hermes_version_ok: true, min: "0.23.5", dispatcher_presence: "observed", selection_capped: false, tasks: [] } });
  await mock("mock.roomSeed", {
    room_id: "room-fresh",
    name: "Fresh Room",
    members: ["kami", "friren"],
    driver_status: "idle",
    updated_at: NOW - 10,
    events: [],
  });

  await page.goto("/");
  await page.getByTestId("side-room-room-fresh").click();
  await expect(page.getByTestId("room-board-empty")).toBeVisible();
  await page.getByTestId("room-board-try-dag").click();
  await expect(page.getByTestId("room-msg-input")).toHaveValue("/dag ");
});

test("a split room chat keeps a fixed 420px column, clamped against narrow windows", async ({ page }) => {
  await mock("mock.board", { board: { state: "ok", board: "default", boards: ["default"], hermes_version_ok: true, min: "0.23.5", dispatcher_presence: "observed", selection_capped: false, tasks: [] } });
  await mock("mock.roomSeed", {
    room_id: "room-layout",
    name: "Layout Room",
    members: ["kami", "friren"],
    driver_status: "idle",
    updated_at: NOW - 20,
    events: [{
      seq: 1,
      event_id: "e1",
      sender: "Kami",
      profile: "kami",
      actor_kind: "agent",
      kind: "message",
      text: "这是一段足够长的中文消息，用来检查房间看板打开后对话列的文字宽度、左右留白和自动换行是否合理，不应该被挤成很窄的一列。".repeat(2),
      created_at: NOW - 30,
    }],
  });

  await page.goto("/");
  await page.getByTestId("side-room-room-layout").click();
  await expect(page.getByTestId("room-workspace-right")).toBeVisible();
  await expect(page.getByText(/这是一段足够长的中文消息/)).toBeVisible();

  const measure = () =>
    page.evaluate(() => {
      const chat = document.querySelector(".rm-ws-chat")!;
      const tl = document.querySelector(".rm-timeline")!;
      const tin = document.querySelector(".rm-timeline-in")!;
      const msg = document.querySelector(".rm-msg.b")!;
      const bubble = document.querySelector(".rm-msg.b .rm-bubble")!;
      const board = document.querySelector(".rm-ws-right")!;
      const cs = getComputedStyle;
      const chatBox = chat.getBoundingClientRect();
      const boardBox = board.getBoundingClientRect();
      return {
        chatW: Math.round(chatBox.width),
        chatH: Math.round(chatBox.height),
        chatBasis: cs(chat).flexBasis,
        boardW: Math.round(boardBox.width),
        boardH: Math.round(boardBox.height),
        sidePad: parseFloat(cs(tl).paddingLeft) + parseFloat(cs(tin).paddingLeft),
        msgMax: cs(msg).maxWidth,
        bubbleW: Math.round(bubble.getBoundingClientRect().width),
      };
    });

  const at1280 = await measure();
  expect(at1280.chatW).toBeGreaterThanOrEqual(410); // the CSS default is a fixed 420px
  expect(at1280.chatW).toBeLessThanOrEqual(430);
  expect(at1280.sidePad).toBeLessThanOrEqual(16); // was 28px outer + 14px inner = 42px per side
  expect(at1280.msgMax).toBe("100%"); // the split message no longer caps at 82%
  expect(at1280.bubbleW).toBeGreaterThan(260); // was ~141px in the old 300px chat column

  // dragging the splitter stores an explicit width; double-clicking it returns to the CSS default
  const splitter = page.getByTestId("room-split-resizer");
  const box = (await splitter.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2 + 100, box.y + box.height / 2, { steps: 4 });
  await page.mouse.up();
  const dragged = await measure();
  expect(dragged.chatW).toBeGreaterThan(at1280.chatW + 60);
  expect(await page.evaluate(() => localStorage.getItem("omher.roomChatW"))).toBe(String(dragged.chatW));

  // shrinking the window while a wide pixel width is saved clamps the chat column via CSS max-width
  await page.setViewportSize({ width: 1110, height: 820 });
  await expect.poll(async () => (await measure()).chatW).toBeLessThan(dragged.chatW);
  const shrunk = await measure();
  expect(shrunk.chatW).toBeGreaterThanOrEqual(300);
  expect(shrunk.chatW).toBeLessThanOrEqual(560);
  expect(parseFloat(shrunk.chatBasis)).toBeGreaterThanOrEqual(300);
  expect(parseFloat(shrunk.chatBasis)).toBeLessThanOrEqual(560);
  expect(shrunk.boardW).toBeGreaterThan(200);
  expect(shrunk.boardH).toBeGreaterThan(200);
  expect(shrunk.chatH).toBeGreaterThan(200);

  await page.setViewportSize({ width: 1280, height: 820 });
  await splitter.dblclick();
  await expect.poll(async () => Math.abs((await measure()).chatW - 420)).toBeLessThanOrEqual(4);
  expect(await page.evaluate(() => localStorage.getItem("omher.roomChatW"))).toBeNull();
});
