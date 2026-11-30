import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import {
  countsByStatus,
  groupForBot,
  KANBAN_BOARD_OP,
  KANBAN_STATUSES,
  loadKanbanBoard,
  parseKanbanBoardRead,
  taskLabel,
  taskWords,
  type KanbanBoard,
  type KanbanTask,
} from "./kanbanBoard";

// The board `tests/test_kanban_board_parity.py` builds, through `omh hermes kanban` and the bridge's field check, with
// the status and evidence words the OMH HUD, TUI and `omh coding status` said for each task (K4 parity).
const fixture = JSON.parse(readFileSync(fileURLToPath(new URL("./__fixtures__/kanban-board.json", import.meta.url)), "utf-8")) as {
  read: unknown;
  words: Record<string, { status: string; evidence: string }>;
};

const task = (over: Partial<KanbanTask>): KanbanTask => ({
  id: "t_00000001", title: "t", status: "ready", lane: "queued", evidence: "not run", assignee: "kami", parents: [],
  children: [], created_at: 1, updated_at: 1, started_at: null, completed_at: null, runs: 0, retry_pending: false,
  contract: null, worker: null, ...over,
});

describe("parseKanbanBoardRead / loadKanbanBoard", () => {
  it("reads the bridge's answer and asks only its one op with no params", async () => {
    const asked: [string, unknown][] = [];
    const read = await loadKanbanBoard(async (op, params) => { asked.push([op, params]); return fixture.read; });
    expect(asked).toEqual([[KANBAN_BOARD_OP, {}]]);
    expect(KANBAN_BOARD_OP).toBe("bots.kanban_board");
    expect(read.omh).toBe("ok");
    expect(read.board?.state).toBe("ok");
    expect(read.board?.tasks.length).toBe(4);
  });

  it("says missing and unavailable, never a board, for anything else", async () => {
    expect(parseKanbanBoardRead({ omh: "missing", board: null })).toEqual({ omh: "missing", board: null });
    for (const v of [null, "x", {}, { omh: "ok" }, { omh: "ok", board: { state: "sort-of", tasks: [] } }, { omh: "ok", board: { state: "ok" } }])
      expect(parseKanbanBoardRead(v)).toEqual({ omh: "unavailable", board: null });
    expect(await loadKanbanBoard(async () => { throw new Error("down"); })).toEqual({ omh: "unavailable", board: null });
  });

  it("passes the board's own state through: needs_hermes keeps the minimum", () => {
    const board = { state: "needs_hermes", board: "default", boards: ["default"], hermes_version_ok: false, min: "0.23.5",
      dispatcher_presence: "unknown", selection_capped: false, tasks: [] };
    const read = parseKanbanBoardRead({ omh: "ok", board });
    expect([read.board?.state, read.board?.hermes_version_ok, read.board?.min]).toEqual(["needs_hermes", false, "0.23.5"]);
  });
});

describe("groupForBot", () => {
  const board = parseKanbanBoardRead(fixture.read).board as KanbanBoard;

  it("groups a bot's own tasks by status in board order, by assignee", () => {
    const kami = groupForBot(board, { name: "kami" });
    expect(Object.keys(kami)).toEqual([...KANBAN_STATUSES, "unknown"]);
    expect(kami.running.map((t) => t.id)).toEqual(["t_par00001"]);
    expect(kami.blocked.map((t) => t.id)).toEqual(["t_par00002"]);
    expect(kami.done.map((t) => t.id)).toEqual(["t_par00004"]);
    expect(kami.ready).toEqual([]);
    expect(groupForBot(board, "Friren").ready.map((t) => t.id)).toEqual(["t_par00003"]);
  });

  it("gives a bot with no tasks, a peer bot and no board empty columns", () => {
    for (const cols of [groupForBot(board, "hermes"), groupForBot(board, "mac2:kami"), groupForBot(null, "kami"), groupForBot(board, "")])
      expect(Object.values(cols).flat()).toEqual([]);
  });

  it("puts a status it does not know under unknown, never in done", () => {
    const b = { ...board, tasks: [task({ status: "unknown" as const })] };
    const cols = groupForBot(b, "kami");
    expect(cols.unknown.length).toBe(1);
    expect(cols.done).toEqual([]);
  });
});

describe("countsByStatus", () => {
  it("counts every status, zero included", () => {
    const board = parseKanbanBoardRead(fixture.read).board as KanbanBoard;
    const counts = countsByStatus(board.tasks);
    expect(counts).toMatchObject({ running: 1, blocked: 1, ready: 1, done: 1, todo: 0, review: 0, unknown: 0 });
    expect(Object.values(countsByStatus([])).every((n) => n === 0)).toBe(true);
  });
});

describe("K4 parity: the words a card shows are the words the OMH TUI and omh coding status show", () => {
  it("matches the fixture's agreed words for every task", () => {
    const board = parseKanbanBoardRead(fixture.read).board as KanbanBoard;
    const all = Object.values(groupForBot(board, "kami")).flat().concat(Object.values(groupForBot(board, "friren")).flat());
    expect(all.length).toBe(Object.keys(fixture.words).length);
    for (const t of all) expect(taskWords(t), t.id).toEqual(fixture.words[t.id]);
    // a finished task says the worker reported it, never that it was checked
    const done = all.find((t) => t.status === "done") as KanbanTask;
    expect(taskLabel(done)).toBe("done · reported done");
    expect(taskLabel(all.find((t) => t.status === "running") as KanbanTask)).toBe("running");
    expect(taskLabel(all.find((t) => t.status === "ready") as KanbanTask)).toBe("ready · not run");
  });

  it("keeps the block reason a blocked card shows", () => {
    const board = parseKanbanBoardRead(fixture.read).board as KanbanBoard;
    const blocked = groupForBot(board, "kami").blocked[0];
    expect([blocked.block_reason, blocked.block_reason_source, blocked.block_kind]).toEqual(["CI on #3300", "blocked", "needs_input"]);
  });
});
