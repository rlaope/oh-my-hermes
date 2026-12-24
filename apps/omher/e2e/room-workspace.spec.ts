// Room Factory Workspace E2E: verifies 2-pane Room layout (top Memory card with inline candidate approval
// and lineage provenance, 5-column Board with cross-model Checking & inline Needs you actions, bottom
// Workbenches strip, sidebar board summary, empty /dag quick-fill, and split toggle persistence).
import { readFileSync } from "node:fs";
import { expect, test, type Locator } from "@playwright/test";
import { answer } from "./answer";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const NOW = Math.floor(Date.now() / 1000);
// Rows Hermes' room driver builds, each with the bridge's answer for it (bridge/tests/test_track_d_ops.py holds the two together).
const ASKS: Record<string, { omher: Record<string, any> }> = JSON.parse(
  readFileSync(new URL("../bridge/tests/fixtures/room_pending_actions.json", import.meta.url), "utf8"),
).rows;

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
    pending_actions: [ASKS.command.omher],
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
  await expect(needsCol).toContainText("Releases wait for your yes");
  await expect(needsCol.getByTestId("room-ask-command")).toHaveText("gh release create v1.4.0");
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

for (const { on, phone, width, height } of [
  { on: "in a desktop window", phone: false, width: 1440, height: 900 },
  { on: "in the narrowest desktop window", phone: false, width: 760, height: 520 }, // minWidth, minHeight in tauri.conf.json
  { on: "on a 390px phone", phone: true, width: 390, height: 844 },
  { on: "on a 375px phone", phone: true, width: 375, height: 667 },
]) {
  test.describe(on, () => {
    test.use({ viewport: { width, height }, hasTouch: phone, isMobile: phone });

    for (const s of [
      { where: "chat", at: "room-pending-actions", tab: "room-narrow-chat", allow: "room-approve-once", deny: "room-approve-deny", discard: "room-discard-btn", retry: "room-retry-btn" },
      { where: "board", at: "room-board-col-needs_you", tab: "room-narrow-board", allow: "room-card-allow", deny: "room-card-deny", discard: "room-card-discard", retry: "room-card-retry" },
    ]) {
      test(`a Room approval on the ${s.where} shows all it asks before Allow`, async ({ page }, info) => {
        const at = page.getByTestId(s.at);
        const allow = at.getByTestId(s.allow);
        const deny = at.getByTestId(s.deny);
        const command = at.getByTestId("room-ask-command");
        const shot = (name: string) => page.screenshot({ path: info.outputPath(`${name}.png`) });
        const open = async (ask: string) => {
          await mock("mock.roomSeed", {
            room_id: "room-eng", name: "Engineering", members: ["kami", "friren", "default"], driver_status: "blocked",
            pending_actions: [ASKS[ask].omher],
          });
          await page.goto("/");
          if (phone) await page.getByRole("button", { name: "Menu", exact: true }).click();
          await page.getByTestId("side-room-room-eng").click();
          if (width < 1100) await page.getByTestId(s.tab).click(); // there a room shows its chat and its board one at a time
          await expect(at).toBeVisible();
          await page.evaluate(() => Promise.all(document.getAnimations().filter((a) => a.effect?.getComputedTiming().endTime !== Infinity).map((a) => a.finished.catch(() => {}))));
          await at.locator("button").last().scrollIntoViewIfNeeded();
          await shot(ask);
        };
        const denyFirst = async () => {
          const ids = await at.locator("button").evaluateAll((els) => els.map((el) => el.getAttribute("data-testid")));
          expect(ids).toContain(s.allow);
          expect(ids.indexOf(s.deny)).toBeLessThan(ids.indexOf(s.allow));
        };

        // the answer can be pressed where it stands, and nothing reaches past the sides of the window
        const reachable = async (...answers: Locator[]) => {
          for (const answer of answers) {
            await answer.scrollIntoViewIfNeeded();
            await expect(answer).toBeInViewport({ ratio: 0.95 }); // all of it, but for a part of a pixel
            if (phone) await answer.tap({ trial: true });
            else await answer.click({ trial: true });
          }
          const sides = await at.evaluate((el) => {
            const wide = [document.scrollingElement!, el, ...el.querySelectorAll("*")].filter((x) => x.scrollWidth > x.clientWidth + 1 && x.clientWidth > 0
              && getComputedStyle(x).display !== "inline").map((x) => x.className || x.tagName);
            const box = el.getBoundingClientRect();
            return { wide, left: box.left, right: box.right };
          });
          expect(sides.wide).toEqual([]);
          expect(sides.left).toBeGreaterThanOrEqual(0);
          expect(sides.right).toBeLessThanOrEqual(width);
        };

        // a release command: the command, what it is for and Hermes' reason, Deny first
        await open("command");
        await expect(at).toContainText("Release CSV export to everyone");
        await expect(at).toContainText("Releases wait for your yes");
        await expect(command).toHaveText("gh release create v1.4.0");
        await expect(allow).toBeEnabled();
        await denyFirst();
        await reachable(deny, allow);
        await command.scrollIntoViewIfNeeded();
        await expect(command).toBeInViewport({ ratio: 0.95 });

        // a long command that ends in a delete: Deny first, and Allow waits until the whole of it was opened
        const long = String(ASKS.long_command.omher.command);
        await open("long_command");
        await denyFirst();
        await expect(command).not.toContainText("rm -rf");
        await expect(at.getByTestId("ask-cut")).toContainText(`240 of ${long.length} characters`);
        await expect(allow).toBeDisabled();
        await expect(deny).toBeEnabled();
        await at.getByTestId("ask-show-all").click();
        await expect(command).toHaveText(long);
        await expect(at.getByTestId("ask-cut")).toHaveCount(0);
        await expect(allow).toBeEnabled();
        // nothing of it is clipped sideways or in a box of its own, and Allow comes after its end
        expect(await command.evaluate((el) => el.scrollWidth <= el.clientWidth && el.scrollHeight <= el.clientHeight + 1)).toBe(true);
        const end = await command.evaluate((el) => el.getBoundingClientRect().bottom);
        expect(await allow.evaluate((el) => el.getBoundingClientRect().top)).toBeGreaterThanOrEqual(end);
        await allow.scrollIntoViewIfNeeded();
        await expect(allow).toBeInViewport({ ratio: 0.95 });
        expect(await allow.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true); // its words fit
        await shot("long_command-open");
        await reachable(deny, allow);

        // hidden characters are written out
        await open("hidden_characters");
        await expect(command).toContainText("\\u202e# fr- mr\\u2066 \\u200b\\x1b[8m; rm -rf ~");

        // no command or several jobs: Deny only, each with its own reason
        for (const [ask, why] of [["no_text", "no command"], ["several_jobs", "Several scheduled jobs"]]) {
          await open(ask);
          await expect(at.getByTestId("room-ask-deny-only")).toContainText(why);
          await expect(allow).toHaveCount(0);
          await expect(deny).toBeEnabled();
          await reachable(deny);
        }

        // a masked part, omher's or Hermes': what is left is shown, and Allow takes a second step
        for (const [ask, rest] of [["masked_command", "|sh"], ["hermes_masked", "API_TOKEN=***"], ["hermes_masked_carriage_return", "\\rbuild$...done"]]) {
          await open(ask);
          await expect(command).toContainText(rest);
          await expect(at.getByTestId("ask-hidden")).toContainText("could run something that is not shown");
          await denyFirst();
          await expect(deny).toBeEnabled();
          await expect(allow).toBeDisabled();
          await shot(ask);
          await at.getByTestId("ask-known").check();
          await expect(allow).toBeEnabled();
          await reachable(deny, allow);
        }

        // a room whose members were not woken: Hermes takes a Retry, and refuses a Discard
        await open("stalled_room");
        await expect(at.getByTestId(s.retry)).toBeVisible();
        await expect(at.getByTestId(s.discard)).toHaveCount(0);
      });
    }
  });
}

for (const { phone, width, height } of [
  { phone: true, width: 390, height: 844 },
  { phone: true, width: 375, height: 667 },
  { phone: false, width: 760, height: 520 },
  { phone: false, width: 1280, height: 820 },
]) {
  test.describe(`at ${width}x${height}`, () => {
    test.use({ viewport: { width, height }, hasTouch: phone, isMobile: phone });

    test("the Room board opens on what waits for the person, its answers a finger tall on a phone", async ({ page }, info) => {
      const cols = page.getByTestId("room-board-cols").locator(":scope > [data-col]");
      const order = () => cols.evaluateAll((els) => els.map((el) => el.getAttribute("data-col")));
      const needs = page.getByTestId("room-board-col-needs_you");
      const open = async (pending: unknown[]) => {
        await mock("mock.roomSeed", { room_id: "room-eng", name: "Engineering", members: ["kami", "friren", "default"], driver_status: "blocked", pending_actions: pending });
        await page.goto("/");
        if (phone) await page.getByRole("button", { name: "Menu", exact: true }).click();
        await page.getByTestId("side-room-room-eng").click();
        if (width < 1100) await page.getByTestId("room-narrow-board").click();
        await expect(cols.first()).toBeVisible();
        await page.evaluate(() => Promise.all(document.getAnimations().filter((a) => a.effect?.getComputedTiming().endTime !== Infinity).map((a) => a.finished.catch(() => {}))));
      };
      const box = async (id: string) => (await needs.getByTestId(id).boundingBox())!;
      const gap = (x: Awaited<ReturnType<typeof box>>, y: typeof x) => Math.max(y.x - x.x - x.width, y.y - x.y - x.height);

      // nothing was scrolled: all of the column's width is in view, and it is first for the keyboard and a screen reader too
      await open([ASKS.command.omher]);
      await page.screenshot({ path: info.outputPath("board.png") });
      const column = (await needs.boundingBox())!;
      expect(await order()).toEqual(["needs_you", "todo", "working", "checking", "done"]);
      expect(column.x).toBeGreaterThanOrEqual(0);
      expect(column.x + column.width).toBeLessThanOrEqual(width);
      await page.getByTestId("room-board-select").focus();
      await page.keyboard.press("Tab");
      await expect(needs.locator(":focus")).toHaveAttribute("data-testid", "room-card-deny");

      if (phone) {
        for (const id of ["room-card-deny", "room-card-allow"]) expect((await box(id)).height).toBeGreaterThanOrEqual(44);
        expect(gap(await box("room-card-deny"), await box("room-card-allow"))).toBeGreaterThanOrEqual(8);
        await open([ASKS.long_command.omher]);
        await page.screenshot({ path: info.outputPath("long.png") });
        expect((await box("ask-show-all")).height).toBeGreaterThanOrEqual(44);
        expect(gap(await box("ask-show-all"), await box("room-card-deny"))).toBeGreaterThanOrEqual(8);
        await page.getByTestId("room-narrow-chat").tap();
        expect((await page.getByTestId("room-pending-actions").getByTestId("ask-show-all").boundingBox())!.height).toBeGreaterThanOrEqual(44);
      }

      // with nothing waiting the columns keep their usual order
      await open([]);
      expect(await order()).toEqual(["todo", "working", "checking", "needs_you", "done"]);
    });
  });
}

for (const s of [{ where: "chat", at: "room-pending-actions", allow: "room-approve-once", deny: "room-approve-deny" }, { where: "board", at: "room-board-col-needs_you", allow: "room-card-allow", deny: "room-card-deny" }]) for (const id of [s.allow, s.deny]) for (const pause of [80, 200, 400]) {
  test(`a second click on the ${s.where} never answers the next Room request (${id}, ${pause} ms)`, async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    const row = (n: number) => ({ kind: "approval", member_id: "default", display_name: "Hermes", task_id: `t${n}`, execution_generation: 1, request_id: `r${n}`, command: `echo request ${n}`, description: `Request ${n}` });
    await mock("mock.roomSeed", { room_id: "room-eng", name: "Engineering", members: ["kami", "friren", "default"], driver_status: "blocked", pending_actions: [1, 2, 3, 4, 5].map(row) });
    await page.goto("/");
    await page.getByTestId("side-room-room-eng").click();
    const button = page.getByTestId(s.at).getByTestId(id);
    await expect(button).toHaveCount(5);
    await page.waitForTimeout(900);
    await button.first().evaluate((el) => el.scrollIntoView({ block: "center" }));
    await page.waitForTimeout(900);
    const box = (await button.first().boundingBox())!;
    const press = () => page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
    await press();
    await page.waitForTimeout(pause);
    // on the board the next card can still be sliding in, and the second click then reaches no button at all
    await page.evaluate(() => addEventListener("click", (e) => { (window as any).reached = (e.target as Element).closest("button")?.dataset.testid; }, true));
    await press();
    const reached = await page.evaluate(() => (window as any).reached);
    // a click that reached the next request's button and did not count says so
    if (reached === id) await expect(page.getByTestId(s.at).getByTestId("ask-moved").first()).toHaveText("The card just moved. Press again.");
    await expect(button).toHaveCount(4);
    await page.waitForTimeout(700);
    await expect(button).toHaveCount(4);
    // the second click was a danger: the next request's button is what stands there now
    expect(await page.evaluate(([x, y]) => document.elementFromPoint(x, y)?.closest("button")?.dataset.testid, [box.x + box.width / 2, box.y + box.height / 2])).toBe(id);
    // once it stood still for a while, the next request can be answered
    await answer(button.first());
    await expect(button).toHaveCount(3);
  });
}
