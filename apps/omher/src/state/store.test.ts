import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { answerSlot, answerSoFar, activityText, askText, chatRoute, chatTarget, createStore, folderKey, setChatRoute, initialState, reduce, replyChipFor, selectTimeline, type Action, type AppState, type BridgeLike, type MessageItem } from "./store";
import { threadKey } from "../threads/types";
import type { Away, BridgeEvent, ChatOpenResult } from "../lib/protocol";
import { chatScrollKey, getScroll, saveScroll } from "../chat/parts/scrollMemory";
import { getDraft, setDraft } from "../app/drafts";
import type { BridgeStatus } from "../lib/bridge";

// The recorded Hermes turn (real-turn-events.json), already converted to protocol events.
const T0 = 1_800_000_000_000;
const realTurn = (bot: string): BridgeEvent[] => [
  { event: "turn.start", bot },
  { event: "status", bot, text: "OMH — recalled 6 memories" },
  { event: "thinking", bot },
  { event: "tool.start", bot, tool_id: "toolu_1", name: "terminal", detail: "echo omher-probe" },
  { event: "tool.end", bot, tool_id: "toolu_1", name: "terminal", ok: true, ms: 420 },
  { event: "delta", bot, text: "`echo omher" },
  { event: "delta", bot, text: "-probe` 결과 `omher-probe`가 출력됐고 exit code는 0입니다." },
  { event: "message", bot, id: "m-1", text: "`echo omher-probe` 결과 `omher-probe`가 출력됐고 exit code는 0입니다." },
  { event: "turn.end", bot, outcome: "done" },
];

function run(state: AppState, evs: BridgeEvent[], t = T0, step = 500): AppState {
  let s = state;
  evs.forEach((ev, i) => {
    s = reduce(s, { type: "event", ev, now: t + i * step } as Action);
  });
  return s;
}

const opened = (over: Partial<ChatOpenResult> = {}): ChatOpenResult => ({
  session_id: "s1",
  messages: [{ id: "h1", role: "user", text: "hi", ts: T0 / 1000 - 100 }],
  running: false,
  model: "Opus 5.5",
  provider: "claude-proxy",
  reasoning: "high",
  ...over,
});

const away = (id: string, last_active: number, over: Partial<Away> = {}): Away => ({
  id,
  source: "slack",
  label: id,
  title: id,
  started_at: last_active - 60,
  last_active,
  message_count: 3,
  running: false,
  ...over,
});

describe("activityText", () => {
  it("maps tool names to verbs", () => {
    expect(activityText("terminal", "ls")).toBe("Running ls");
    expect(activityText("read_file", "a.ts")).toBe("Reading a.ts");
    expect(activityText("search_files", "foo")).toBe("Searching foo");
    expect(activityText("web_search", "x")).toBe("Searching the web x");
    expect(activityText("web_extract", "u")).toBe("Reading u");
    expect(activityText("write_file", "f")).toBe("Editing f");
    expect(activityText("patch", "f")).toBe("Editing f");
    expect(activityText("delegate_task", "t")).toBe("Asking t");
    expect(activityText("skill_view", "plan")).toBe("Using skill plan");
    // an unknown tool reads as its name with underscores spaced, as the step list shows it (verbs.ts)
    expect(activityText("custom_tool", "x")).toBe("custom tool x");
    expect(activityText("vision_analyze", "")).toBe("Analyzing image");
    expect(activityText("browser_navigate", "https://a.b")).toBe("Opening https://a.b");
    expect(activityText("terminal", "")).toBe("Running");
  });
});

describe("reducer: a full turn", () => {
  it.each(["Tests passed.", ""])("settles a final that Hermes already previewed (%j)", (text) => {
    const bot = "kami";
    const s = run(initialState(), [
      { event: "turn.start", bot },
      { event: "progress", bot, id: "progress-1", text: "Checking tests.", already_streamed: false },
      { event: "progress", bot, id: "progress-2", text: "Tests passed.", already_streamed: false },
      { event: "message", bot, id: "final", text, settles_progress: true },
      { event: "turn.end", bot, outcome: "done" },
    ]);
    expect(s.chats[bot].items.flatMap((i) => i.kind === "progress" || i.kind === "assistant" ? [[i.kind, i.text]] : []))
      .toEqual([["progress", "Checking tests."], ["assistant", "Tests passed."]]);
  });

  it("does not infer a final from equal text or an ordinary empty completion", () => {
    const bot = "kami";
    const s = run(initialState(), [
      { event: "turn.start", bot },
      { event: "progress", bot, id: "progress-1", text: "Checking tests.", already_streamed: true },
    ]);
    const done: BridgeEvent = { event: "turn.end", bot, outcome: "done" };
    expect(run(s, [done]).chats[bot].items.map((i) => i.kind)).toEqual(["activity", "progress"]);
    expect(run(s, [{ event: "message", bot, id: "final", text: "Checking tests." }, done]).chats[bot].items.map((i) => i.kind))
      .toEqual(["activity", "progress", "assistant"]);
  });
  it("builds one activity with steps and the answer after it", () => {
    let s = reduce(initialState(), { type: "chat.opened", bot: "kami", res: opened(), now: T0 - 1000 });
    s = reduce(s, { type: "local.user", bot: "kami", id: "local-1", text: "run it", now: T0 - 500 });
    s = run(s, realTurn("kami"));
    const chat = s.chats.kami;
    const kinds = chat.items.map((i) => i.kind);
    expect(kinds).toEqual(["user", "user", "activity", "assistant"]);
    expect(chat.items.filter((i) => i.kind === "activity")).toHaveLength(1);
    expect(chat.turn).toBeNull();
    const t = chat.lastTurn!;
    expect(t.outcome).toBe("done");
    expect(t.steps).toHaveLength(1);
    expect(t.steps[0]).toMatchObject({ id: "toolu_1", name: "terminal", detail: "echo omher-probe", ok: true });
    expect(t.endedAt! - t.startedAt).toBe(8 * 500);
    expect(t.streaming).toBe("");
    expect(chat.messages.at(-1)).toMatchObject({ role: "assistant", id: "m-1" });
    expect(chat.messages.at(-1)!.text).toContain("omher-probe");
    const act = chat.items.find((i) => i.kind === "activity");
    expect(act && act.kind === "activity" && act.turn.outcome).toBe("done");
  });

  it("shows the latest tool text while running, then status text", () => {
    let s = run(initialState(), realTurn("kami").slice(0, 4));
    // a terminal step's running line names the work, never the shell line (the command stays in the details)
    expect(s.chats.kami.turn!.status).toBe("Running a command");
    s = run(s, [{ event: "status", bot: "kami", text: "Summarising" }]);
    expect(s.chats.kami.turn!.status).toBe("Summarising");
    s = run(s, [{ event: "delta", bot: "kami", text: "ab" }, { event: "delta", bot: "kami", text: "cd" }]);
    expect(s.chats.kami.turn!.streaming).toBe("abcd");
  });

  it("masks terminal labels and command previews from an older bridge before storing or showing them", () => {
    const bot = "kami";
    const s = run(initialState(), [
      { event: "turn.start", bot },
      { event: "tool.start", bot, tool_id: "t1", name: "terminal", label: " Check token=sample-label ", detail: "export GH_TOKEN=sample-command" },
    ]);
    const turn = s.chats[bot].turn!;
    expect(turn.status).toBe("Check token=••••");
    expect(turn.steps[0]).toMatchObject({ label: "Check token=••••", detail: "export GH_TOKEN=••••" });
    expect(JSON.stringify(s.chats[bot])).not.toContain("sample-");
  });

  it("strips terminal colour sequences before recognizing assignments in older previews", () => {
    const bot = "kami";
    const s = run(initialState(), [
      { event: "turn.start", bot },
      { event: "tool.start", bot, tool_id: "ansi", name: "terminal", label: "Verify to\x1b[31mken=sample-label\x1b[0m",
        detail: "echo pass\x1b[31mword=sample-password\x1b[0m" },
    ]);
    expect(s.chats[bot].turn!.steps[0]).toMatchObject({ label: "Verify token=••••", detail: "echo password=••••" });
    expect(JSON.stringify(s.chats[bot])).not.toContain("sample-");
  });

  it("clips only after masking a multiline token and does not split a final Unicode character", () => {
    const bot = "kami";
    const s = run(initialState(), [
      { event: "turn.start", bot },
      { event: "tool.start", bot, tool_id: "long", name: "terminal", label: "가".repeat(58) + "📂ABC",
        detail: "x".repeat(146) + "\n ghp_" + "A".repeat(36) + " --check-output" },
    ]);
    const { detail, label } = s.chats[bot].turn!.steps[0];
    expect(label).toBe("가".repeat(58) + "📂…");
    expect(detail).toContain(" •••• --check");
    expect(detail).not.toContain("ghp_");
    expect(detail).toHaveLength(160);
    expect(detail.endsWith("…")).toBe(true);
  });

  it("the answer being written shows a whole line at a time, never the commentary beside a tool call", () => {
    const d = (text: string) => ({ event: "delta" as const, bot: "kami", text });
    let s = run(initialState(), [{ event: "turn.start", bot: "kami" }, d("Now I'll run the tests.\n\n")]);
    // commentary, then the call it was about: none of it is the answer
    s = run(s, [{ event: "tool.start", bot: "kami", tool_id: "t1", name: "terminal", detail: "pnpm test" }]);
    expect(answerSoFar(s.chats.kami.turn!)).toBe("");
    s = run(s, [{ event: "tool.end", bot: "kami", tool_id: "t1", name: "terminal", ok: true, ms: 10 }, d("\n\nAll 35 tests pa")]);
    // a line still being typed does not show
    expect(answerSoFar(s.chats.kami.turn!)).toBe("");
    s = run(s, [d("ss.\n\n- typecheck: ok\n- e2e: 3")]);
    expect(answerSoFar(s.chats.kami.turn!)).toBe("All 35 tests pass.\n\n- typecheck: ok");
    // an open code block waits for its closing fence
    s = run(s, [d("5 passed\n\n```sh\npnpm test\n")]);
    expect(answerSoFar(s.chats.kami.turn!)).toBe("All 35 tests pass.\n\n- typecheck: ok\n- e2e: 35 passed");
    s = run(s, [d("```\n")]);
    expect(answerSoFar(s.chats.kami.turn!)).toBe("All 35 tests pass.\n\n- typecheck: ok\n- e2e: 35 passed\n\n```sh\npnpm test\n```");
    // the final message replaces it whole
    s = run(s, [{ event: "message", bot: "kami", id: "a1", text: "All 35 tests pass." }]);
    expect(s.chats.kami.turn!.streaming).toBe("");
    expect(answerSoFar(s.chats.kami.turn!)).toBe("");
  });

  it("a message sent while the answer is written stays under that answer, which lands where it was being written", () => {
    let s = reduce(initialState(), { type: "local.user", bot: "kami", id: "l1", text: "first question", now: 1000 });
    s = run(s, [{ event: "turn.start", bot: "kami" }, { event: "delta", bot: "kami", text: "Line one.\nline tw" }]);
    s = reduce(s, { type: "local.user", bot: "kami", id: "l2", text: "sent mid-answer", now: 2000 });
    const kinds = (st: typeof s) => st.chats.kami.items.map((i) => (i.kind === "user" || i.kind === "assistant" ? `${i.kind}:${i.text}` : i.kind));
    // the answer being written goes right before the message sent while it was written
    expect(s.chats.kami.items[answerSlot(s.chats.kami)]).toMatchObject({ kind: "user", id: "l2" });
    s = run(s, [{ event: "message", bot: "kami", id: "a1", text: "Line one.\nline two." }, { event: "turn.end", bot: "kami", outcome: "done" }]);
    expect(kinds(s)).toEqual(["user:first question", "activity", "assistant:Line one.\nline two.", "user:sent mid-answer"]);
    // a message sent before any of the answer showed (Hermes folds it into the running turn): the answer lands after it
    let t = reduce(initialState(), { type: "local.user", bot: "kami", id: "m1", text: "q", now: 1000 });
    t = run(t, [{ event: "turn.start", bot: "kami" }, { event: "tool.start", bot: "kami", tool_id: "x", name: "terminal", detail: "ls" }]);
    t = reduce(t, { type: "local.user", bot: "kami", id: "m2", text: "also this", now: 2000 });
    t = run(t, [{ event: "message", bot: "kami", id: "b1", text: "Both done." }, { event: "turn.end", bot: "kami", outcome: "done" }]);
    expect(kinds(t)).toEqual(["user:q", "activity", "user:also this", "assistant:Both done."]);
    // the next turn answers it, under it
    s = run(s, [{ event: "turn.start", bot: "kami" }, { event: "message", bot: "kami", id: "a2", text: "Second answer." }, { event: "turn.end", bot: "kami", outcome: "done" }]);
    expect(kinds(s).slice(-3)).toEqual(["user:sent mid-answer", "activity", "assistant:Second answer."]);
  });

  it("a status, thinking, step or text outside a turn starts none; a status just before turn.start opens it", () => {
    // Hermes says a goal or loop verdict after the turn's message.complete (prompt_turn._goal_followup_after_turn):
    // it must not start a turn nothing ends
    let s = run(initialState(), realTurn("kami"));
    s = run(s, [
      { event: "status", bot: "kami", text: "Goal reached" },
      { event: "thinking", bot: "kami" },
      { event: "tool.start", bot: "kami", tool_id: "x", name: "terminal", detail: "ls" },
      { event: "tool.end", bot: "kami", tool_id: "x", name: "terminal", ok: true, ms: 1 },
      { event: "skill", bot: "kami", name: "plan" },
      { event: "delta", bot: "kami", text: "late" },
    ], T0 + 10_000);
    expect(s.chats.kami.turn).toBeNull();
    expect(s.chats.kami.items.filter((i) => i.kind === "activity")).toHaveLength(1);
    // auto-continue: "Resuming interrupted turn…" comes right before message.start, so the turn opens with it
    s = run(s, [{ event: "status", bot: "kami", text: "Resuming interrupted turn…" }, { event: "turn.start", bot: "kami" }], T0 + 60_000);
    expect(s.chats.kami.turn!.status).toBe("Resuming interrupted turn…");
    s = run(s, [{ event: "turn.end", bot: "kami", outcome: "done" }], T0 + 61_000);
    // a status from long before does not
    s = run(s, [{ event: "status", bot: "kami", text: "old" }], T0 + 70_000);
    s = run(s, [{ event: "turn.start", bot: "kami" }], T0 + 90_000);
    expect(s.chats.kami.turn!.status).toBe("");
  });

  it("a session chat's turn.end after Stop stays ended when the agent's status comes later", () => {
    const key = "agent:s9";
    let s = run(initialState(), [{ event: "turn.start", bot: key }, { event: "status", bot: key, text: "Working on it" }]);
    s = run(s, [{ event: "turn.end", bot: key, outcome: "interrupted" }, { event: "status", bot: key, text: "(😺 OmO Native)" }], T0 + 5_000);
    expect(s.chats[key].turn).toBeNull();
    expect(s.chats[key].lastTurn!.outcome).toBe("interrupted");
  });

  it("keeps a supplied approval directory intact except for secrets and ignores malformed input", () => {
    for (const cwd of ["/work/a  b/token=example", "", "  ", 123, undefined]) {
      const ev = { event: "approval.request", bot: "kami", request_id: "r1", title: "Run?", command: "test", choices: ["once"], cwd } as BridgeEvent;
      const item = run(initialState(), [ev]).chats.kami.items.find((i) => i.kind === "approval");
      expect(item?.cwd).toBe(typeof cwd === "string" && cwd.trim() ? "/work/a  b/token=••••" : undefined);
    }
  });

  it("an answered card puts the live line back to the turn's work, not \"Waiting for approval\"", () => {
    // audit O7 (claude-A): approve, then the command runs and the answer streams under the old waiting line
    let s = run(initialState(), [
      { event: "turn.start", bot: "kami" },
      { event: "tool.start", bot: "kami", tool_id: "b1", name: "terminal", detail: "echo one > one.txt" },
      { event: "approval.request", bot: "kami", request_id: "r1", title: "Run this command?", command: "echo one > one.txt", choices: ["once", "deny"] },
    ]);
    expect(s.chats.kami.turn!.status).toBe("Waiting for approval");
    s = reduce(s, { type: "approval.resolved", bot: "kami", request_id: "r1", choice: "once" });
    expect(s.chats.kami.turn!.status).toBe("Running a command");
    s = run(s, [{ event: "tool.end", bot: "kami", tool_id: "b1", name: "terminal", ok: true, ms: 5 }]);
    // a question with no step running goes back to the plain working line
    s = run(s, [{ event: "clarify.request", bot: "kami", request_id: "q1", question: "Red or blue?", choices: ["Red", "Blue"] }]);
    expect(s.chats.kami.turn!.status).toBe("Waiting for your answer");
    s = reduce(s, { type: "clarify.resolved", bot: "kami", request_id: "q1", answer: "Blue" });
    expect(s.chats.kami.turn!.status).toBe("");
    // two cards: answering one keeps waiting for the other
    s = run(s, [
      { event: "approval.request", bot: "kami", request_id: "r2", title: "Run?", command: "a", choices: ["once", "deny"] },
      { event: "approval.request", bot: "kami", request_id: "r3", title: "Run?", command: "b", choices: ["once", "deny"] },
    ]);
    s = reduce(s, { type: "approval.resolved", bot: "kami", request_id: "r2", choice: "once" });
    expect(s.chats.kami.turn!.status).toBe("Waiting for approval");
    s = reduce(s, { type: "approval.resolved", bot: "kami", request_id: "r3", choice: "deny" });
    expect(s.chats.kami.turn!.status).toBe("");
    // the agent's own status is never rewritten
    s = run(s, [{ event: "status", bot: "kami", text: "Compacting" }]);
    s = reduce(s, { type: "approval.resolved", bot: "kami", request_id: "r3", choice: "deny" });
    expect(s.chats.kami.turn!.status).toBe("Compacting");
  });

  it("collects skill chips once", () => {
    const s = run(initialState(), [
      { event: "turn.start", bot: "kami" },
      { event: "skill", bot: "kami", name: "plan" },
      { event: "skill", bot: "kami", name: "plan" },
      { event: "skill", bot: "kami", name: "docx" },
    ]);
    expect(s.chats.kami.turn!.skills).toEqual(["plan", "docx"]);
  });

  it("keeps streamed text when a done turn never sent a final message", () => {
    const s = run(initialState(), [
      { event: "turn.start", bot: "kami" },
      { event: "delta", bot: "kami", text: "partial answer" },
      { event: "turn.end", bot: "kami", outcome: "done" },
    ]);
    expect(s.chats.kami.messages.at(-1)).toMatchObject({ role: "assistant", text: "partial answer" });
  });

  it("a step still running when the turn is stopped reads as stopped, not finished (a bot's turn too)", () => {
    // audit O11: the bot chat shares this reducer; a step Stop cut short is not ok, and is marked stopped
    const s = run(initialState(), [
      { event: "turn.start", bot: "kami" },
      { event: "tool.start", bot: "kami", tool_id: "a", name: "terminal", detail: "sleep 9" },
      { event: "tool.start", bot: "kami", tool_id: "b", name: "read_file", detail: "a.txt" },
      { event: "tool.end", bot: "kami", tool_id: "b", name: "", ok: true, ms: 10 },
      { event: "turn.end", bot: "kami", outcome: "interrupted" },
    ]);
    const t = s.chats.kami.lastTurn!;
    expect(t.outcome).toBe("interrupted");
    expect(t.steps[0]).toMatchObject({ ok: false, stopped: true });
    expect(t.steps[0].endedAt).toBeDefined();
    // a step that had ended before Stop keeps its own end
    expect(t.steps[1]).toMatchObject({ ok: true });
    expect(t.steps[1].stopped).toBeUndefined();
  });

  it("a stopped turn's time is from its start to the Stop, on the recorded stream's clock (codex-B: 6.1 s)", () => {
    // audit O11 follow-up: "Stopped after 0s" beside a step that ran on. codex-B.events.jsonl: turn.start at 8.684 s,
    // tool.start (sleep 40) at 11.712 s, turn.end interrupted at 14.784 s
    let s = run(initialState(), [{ event: "turn.start", bot: "agent:s1" }], 8_684);
    s = run(s, [{ event: "tool.start", bot: "agent:s1", tool_id: "a", name: "terminal", detail: "sleep 40; echo late" }], 11_712);
    s = run(s, [{ event: "turn.end", bot: "agent:s1", outcome: "interrupted" }], 14_784);
    const t = s.chats["agent:s1"].lastTurn!;
    expect(t.endedAt! - t.startedAt).toBe(6_100);
    expect(t.steps[0].endedAt! - t.steps[0].startedAt).toBe(3_072);
  });

  it("a turn that ends on its own leaves no step marked stopped", () => {
    for (const outcome of ["done", "ended", "error"] as const) {
      const s = run(initialState(), [
        { event: "turn.start", bot: "kami" },
        { event: "tool.start", bot: "kami", tool_id: "a", name: "terminal", detail: "sleep 9" },
        { event: "turn.end", bot: "kami", outcome },
      ]);
      expect(s.chats.kami.lastTurn!.steps[0].stopped, outcome).toBeUndefined();
      expect(s.chats.kami.lastTurn!.steps[0].ok, outcome).toBeUndefined();
    }
  });

  it("the end of a stopped step reported after its turn goes to that step; any other late end is dropped", () => {
    const s0 = run(initialState(), [
      { event: "turn.start", bot: "kami" },
      { event: "tool.start", bot: "kami", tool_id: "a", name: "terminal", detail: "sleep 40; echo late" },
      { event: "turn.end", bot: "kami", outcome: "interrupted" },
      { event: "turn.start", bot: "kami" },
      { event: "turn.end", bot: "kami", outcome: "done" },
    ]);
    const s = run(s0, [{ event: "tool.end", bot: "kami", tool_id: "a", name: "", ok: true, ms: 39_887 }], T0 + 60_000);
    const acts = s.chats.kami.items.filter((i) => i.kind === "activity");
    expect(acts).toHaveLength(2);
    const step = acts[0].kind === "activity" ? acts[0].turn.steps[0] : null;
    expect(step).toMatchObject({ ok: false, stopped: true, late: { ok: true, ms: 39_887, endedAt: T0 + 60_000 } });
    // nothing else moved: no new turn, the later turn untouched
    expect(s.chats.kami.turn).toBeNull();
    expect(acts[1].kind === "activity" && acts[1].turn.steps).toEqual([]);
    // an unknown step's end outside a turn changes nothing
    expect(run(s, [{ event: "tool.end", bot: "kami", tool_id: "zz", name: "", ok: true, ms: 1 }], T0 + 61_000).chats.kami).toBe(s.chats.kami);
  });

  it("the agent's own retry shows on the live line as which try it is", () => {
    const s = run(initialState(), [
      { event: "turn.start", bot: "agent:s1" },
      { event: "status", bot: "agent:s1", text: "Retrying 1 of 5", retry: { attempt: 1, max: 5 } },
    ]);
    expect(s.chats["agent:s1"].turn!.status).toBe("Retrying 1 of 5");
  });

  it("a second turn gets its own activity row", () => {
    let s = run(initialState(), realTurn("kami"));
    s = run(s, [{ event: "turn.start", bot: "kami" }, { event: "turn.end", bot: "kami", outcome: "done" }], T0 + 60_000);
    expect(s.chats.kami.items.filter((i) => i.kind === "activity")).toHaveLength(2);
  });
});

describe("reducer: approvals and clarifications", () => {
  const approval: BridgeEvent = {
    event: "approval.request",
    bot: "kami",
    request_id: "ap1",
    title: "Run command",
    command: "rm -rf build",
    choices: ["once", "session", "always", "deny"],
  };

  it("adds a card, then marks it resolved", () => {
    let s = run(initialState(), [{ event: "turn.start", bot: "kami" }, approval]);
    const card = s.chats.kami.items.find((i) => i.kind === "approval");
    expect(card).toMatchObject({ request_id: "ap1", command: "rm -rf build" });
    expect(s.chats.kami.turn!.status).toBe("Waiting for approval");
    s = reduce(s, { type: "approval.resolved", bot: "kami", request_id: "ap1", choice: "deny" });
    expect(s.chats.kami.items.find((i) => i.kind === "approval")).toMatchObject({ resolved: "deny" });
  });

  it("names only exact plugin tool targets in Needs you, leaving the stored request intact", () => {
    const command = "<read_file> (plugin approval rule)";
    const state = run(initialState(), [{ ...approval, command }]);
    const card = state.chats.kami.items.find((i) => i.kind === "approval")!;
    expect(askText(card)).toBe("Allow “read_file” to run?");
    expect(card.command).toBe(command);
    for (const other of [command + "\n", " " + command, "<read file> (plugin approval rule)", "ls"]) {
      expect(askText({ ...card, command: other })).toBe(`Allow \`${other}\`?`);
    }
    expect(askText({ ...card, plan: "A plan" })).toBe(`Allow \`${command}\`?`);
  });

  it("clarify card records the answer", () => {
    let s = run(initialState(), [{ event: "clarify.request", bot: "kami", request_id: "c1", question: "Which?", choices: ["a", "b"] }]);
    expect(s.chats.kami.items.find((i) => i.kind === "clarify")).toMatchObject({ question: "Which?" });
    s = reduce(s, { type: "clarify.resolved", bot: "kami", request_id: "c1", answer: "a" });
    expect(s.chats.kami.items.find((i) => i.kind === "clarify")).toMatchObject({ answer: "a" });
  });
});

describe("read receipts and the steer reply", () => {
  const bot = "kami";
  /** kami's turn running with "A" (and "B" when asked) held, then steered in (Hermes queued each). */
  const steeredIn = (ids = ["A"]) => {
    let s = run(initialState(), [{ event: "turn.start", bot }, { event: "delta", bot, text: "Looking at the retry code.\n" }]);
    for (const id of ids) {
      s = reduce(s, { type: "local.user", bot, id, text: `steer ${id}`, now: T0 + 1000, held: true });
      s = reduce(s, { type: "queue.steered", bot, id, ok: true, now: T0 + 1500 });
    }
    return s;
  };
  const row = (s: AppState, id: string) => s.chats[bot].items.find((i) => i.kind === "user" && i.id === id) as MessageItem;

  it("a send is read once chat.send went through, or once its turn started; a failed send never is", () => {
    let s = reduce(initialState(), { type: "local.user", bot, id: "l1", text: "hi", now: T0 });
    expect(row(s, "l1").readAt).toBeUndefined();
    s = reduce(s, { type: "send.ok", bot, id: "l1", now: T0 + 200 });
    expect(row(s, "l1").readAt).toBe(T0 + 200);
    s = reduce(s, { type: "local.user", bot, id: "l2", text: "again", now: T0 + 300 });
    s = run(s, [{ event: "turn.start", bot }], T0 + 400);
    expect(row(s, "l2").readAt).toBe(T0 + 400);
    s = reduce(s, { type: "send.ok", bot, id: "l2", now: T0 + 900 });
    expect(row(s, "l2").readAt).toBe(T0 + 400); // the first mark keeps its time
    s = reduce(s, { type: "local.user", bot, id: "l3", text: "lost", now: T0 + 1000 });
    s = reduce(s, { type: "send.failed", bot, id: "l3", error: "bridge connection lost" });
    s = reduce(s, { type: "send.ok", bot, id: "l3", now: T0 + 1100 });
    expect(row(s, "l3").readAt).toBeUndefined();
  });

  it("a held message is not read until it goes out; a refused or uncertain steer is not read", () => {
    let s = run(initialState(), [{ event: "turn.start", bot }]);
    s = reduce(s, { type: "local.user", bot, id: "H", text: "later", now: T0 + 100, held: true });
    s = run(s, [{ event: "turn.start", bot }], T0 + 200);
    expect(row(s, "H").readAt).toBeUndefined();
    s = reduce(s, { type: "queue.steered", bot, id: "H", ok: false, now: T0 + 300 });
    expect(row(s, "H").readAt).toBeUndefined();
    s = reduce(s, { type: "queue.steered", bot, id: "H", ok: false, unknown: true, now: T0 + 400 });
    expect(row(s, "H").readAt).toBeUndefined();
    // a held one that goes out after the turn: read once its send went through
    s = reduce(s, { type: "local.user", bot, id: "H2", text: "after", now: T0 + 500, held: true });
    s = run(s, [{ event: "turn.end", bot, outcome: "done" }], T0 + 600);
    s = reduce(s, { type: "queue.take", bot, id: "H2", now: T0 + 700 });
    expect(row(s, "H2").readAt).toBeUndefined();
    s = reduce(s, { type: "send.ok", bot, id: "H2", now: T0 + 800 });
    expect(row(s, "H2").readAt).toBe(T0 + 800);
  });

  it("a steer is read as soon as Hermes queued it; the note before the next tool call is its reply", () => {
    let s = steeredIn();
    expect(row(s, "A").readAt).toBe(T0 + 1500);
    s = run(s, [{ event: "tool.start", bot, tool_id: "t1", name: "terminal", detail: "ls" }, { event: "tool.end", bot, tool_id: "t1", name: "terminal", ok: true, ms: 10 }], T0 + 2000);
    expect(row(s, "A").steerReply).toBeUndefined();
    s = run(s, [
      { event: "delta", bot, text: "  Got it, keeping the old timeout.\nThen I rerun the tests." },
      { event: "tool.start", bot, tool_id: "t2", name: "terminal", detail: "pnpm test" },
      { event: "tool.end", bot, tool_id: "t2", name: "terminal", ok: true, ms: 10 },
      { event: "delta", bot, text: "Later commentary." },
      { event: "tool.start", bot, tool_id: "t3", name: "terminal", detail: "git diff" },
    ], T0 + 4000);
    expect(row(s, "A").steerReply).toBe("Got it, keeping the old timeout.");
    // the rest stays commentary: never a bubble
    expect(s.chats[bot].items.filter((i) => i.kind === "assistant")).toHaveLength(0);
  });

  it("with no tool call after it, the answer's first line is the reply; a long one is clipped", () => {
    let s = steeredIn();
    s = run(s, [{ event: "tool.start", bot, tool_id: "t1", name: "read", detail: "a" }, { event: "tool.end", bot, tool_id: "t1", name: "read", ok: true, ms: 1 }], T0 + 2000);
    const long = "Done ".repeat(60).trim();
    s = run(s, [{ event: "message", bot, id: "m1", text: `${long}\nsecond line` }, { event: "turn.end", bot, outcome: "done" }], T0 + 5000);
    const reply = row(s, "A").steerReply!;
    expect(reply.length).toBe(140);
    expect(reply.endsWith("…")).toBe(true);
    expect(reply).not.toContain("second line");
  });

  it("sealing progress preserves the first words addressed to a steer", () => {
    const s = run(steeredIn(), [
      { event: "tool.start", bot, tool_id: "t1", name: "read", detail: "a" },
      { event: "tool.end", bot, tool_id: "t1", name: "read", ok: true, ms: 1 },
      { event: "delta", bot, text: "Keeping the old timeout.\n" },
      { event: "progress", bot, id: "progress-steer", text: "Keeping the old timeout.", already_streamed: true },
      { event: "tool.start", bot, tool_id: "t2", name: "terminal", detail: "pnpm test" },
      { event: "message", bot, id: "final", text: "Tests passed." },
    ], T0 + 2000);
    expect(row(s, "A").steerReply).toBe("Keeping the old timeout.");
  });

  it("a steer the answer itself consumed (no tool step): the answer is its reply", () => {
    let s = steeredIn();
    s = run(s, [{ event: "message", bot, id: "m1", text: "Sure, keeping it.\nMore." }], T0 + 6000);
    expect(row(s, "A")).toMatchObject({ readAt: T0 + 1500, steerReply: "Sure, keeping it." });
  });

  it("several steers consumed together: only the last gets the reply", () => {
    let s = steeredIn(["A", "B"]);
    s = run(s, [{ event: "tool.start", bot, tool_id: "t1", name: "read", detail: "a" }, { event: "tool.end", bot, tool_id: "t1", name: "read", ok: true, ms: 1 }], T0 + 2000);
    s = run(s, [{ event: "delta", bot, text: "Both noted.\n" }, { event: "tool.start", bot, tool_id: "t2", name: "read", detail: "b" }], T0 + 3000);
    expect([row(s, "A").steerReply, row(s, "B").steerReply]).toEqual([undefined, "Both noted."]);
  });

  it("an interrupt before the turn consumed it: Hermes dropped it, so no read mark and no reply", () => {
    let s = steeredIn();
    expect(row(s, "A").readAt).toBe(T0 + 1500);
    s = run(s, [{ event: "delta", bot, text: "half a thought\n" }, { event: "turn.end", bot, outcome: "interrupted" }], T0 + 2000);
    expect(row(s, "A").readAt).toBeUndefined();
    expect(row(s, "A").steerReply).toBeUndefined();
    expect(row(s, "A")).toMatchObject({ steerUnused: true });
  });
});

describe("elsewhere ordering", () => {
  it("keeps the bot's sessions elsewhere out of the chat timeline; the list itself is newest first", () => {
    const base = T0 / 1000;
    let s = reduce(initialState(), {
      type: "chat.opened",
      bot: "kami",
      res: opened({
        messages: [
          { id: "a", role: "user", text: "one", ts: base - 1000 },
          { id: "b", role: "assistant", text: "two", ts: base - 500 },
          { id: "c", role: "user", text: "three", ts: base - 100 },
        ],
      }),
      now: T0,
    });
    s = reduce(s, {
      type: "elsewhere",
      bot: "kami",
      sessions: [away("old", base - 2000), away("mid", base - 300), away("new", base - 50), away("mid2", base - 700)],
    });
    expect(s.elsewhere.kami.map((a) => a.id)).toEqual(["new", "mid", "mid2", "old"]); // newest first
    // the chat keeps other places out: the header count and the side panel show them
    expect(selectTimeline(s, "kami").map((i) => i.id)).toEqual(["a", "b", "c"]);
  });
});

describe("unread", () => {
  it("counts assistant messages and routine lines for unselected bots only", () => {
    let s = reduce(initialState(), { type: "select", bot: "kami" });
    s = run(s, [{ event: "message", bot: "friren", id: "x1", text: "hello" }]);
    s = run(s, [{ event: "routine.ran", bot: "friren", routine_id: "r1", name: "Repo watch", status: "error", ts: T0 / 1000 }]);
    s = run(s, [{ event: "message", bot: "kami", id: "k1", text: "mine" }]);
    expect(s.unread.friren).toBe(2);
    expect(s.unread.kami ?? 0).toBe(0);
    expect(s.chats.friren.items.some((i) => i.kind === "routine")).toBe(true);
    s = reduce(s, { type: "select", bot: "friren" });
    expect(s.unread.friren).toBe(0);
  });

  it("counts the chat the person left for home or a room, until it is on the screen again", () => {
    const say = (st: AppState, id: string) => run(st, [{ event: "message", bot: "kami", id, text: "done" }]);
    const inChat = reduce(initialState(), { type: "select", bot: "kami" });
    const home = say(reduce(inChat, { type: "ui.home" }), "h1");
    expect(home.unread.kami).toBe(1);
    expect(reduce(home, { type: "select", bot: "kami" }).unread.kami).toBe(0);
    expect(reduce(home, { type: "ui.workspace" }).unread.kami).toBe(0); // home's own way back to the chat
    const room = say(reduce(inChat, { type: "ui.rooms", roomId: "r1" }), "h2");
    expect(room.unread.kami).toBe(1);
    expect(reduce(room, { type: "ui.closeSettings" }).unread.kami).toBe(0);
    const thread = reduce(reduce(inChat, { type: "ui.thread", bot: "kami", thread: "t1" }), { type: "ui.home" });
    const told = run(thread, [{ event: "message", bot: threadKey("kami", "t1"), id: "h3", text: "done" }]);
    expect(told.unread[threadKey("kami", "t1")]).toBe(1);
    expect(reduce(told, { type: "ui.workspace" }).unread[threadKey("kami", "t1")]).toBe(0);
  });

  it("a routine run that went fine draws no line and no unread; a failed one does", () => {
    let s = reduce(initialState(), { type: "select", bot: "kami" });
    for (const status of ["ok", "success", "done", "completed", "", "silent"])
      s = run(s, [{ event: "routine.ran", bot: "friren", routine_id: "r1", name: "sso refresh", status, ts: T0 / 1000 }]);
    expect(s.chats.friren?.items.some((i) => i.kind === "routine") ?? false).toBe(false);
    expect(s.unread.friren ?? 0).toBe(0);
    ["error", "Failed", "delivery_failed"].forEach((status, n) => {
      s = run(s, [{ event: "routine.ran", bot: "friren", routine_id: "r1", name: "sso refresh", status, ts: T0 / 1000 + 1 + n }]);
    });
    // three failures of the same routine in a row: one line counting them, one unread
    expect(s.chats.friren.items.filter((i) => i.kind === "routine")).toMatchObject([{ count: 3 }]);
    expect(s.unread.friren).toBe(1);
  });

  it("the same routine failing again folds into one line that counts the runs; anything between starts a new line", () => {
    let s = reduce(initialState(), { type: "select", bot: "kami" });
    const fail = (ts: number, id = "r1") => ({ event: "routine.ran" as const, bot: "friren", routine_id: id, name: "sso refresh", status: "delivery_failed", ts });
    for (let n = 0; n < 12; n++) s = run(s, [fail(T0 / 1000 + n * 1860)]);
    let lines = s.chats.friren.items.filter((i) => i.kind === "routine");
    expect(lines).toHaveLength(1);
    expect(lines[0]).toMatchObject({ count: 12, since: T0 / 1000, ts: T0 / 1000 + 11 * 1860 });
    expect(s.unread.friren).toBe(1); // only the first failure is new
    s = run(s, [fail(T0 / 1000 + 11 * 1860)]); // the same run again changes nothing
    expect(s.chats.friren.items.filter((i) => i.kind === "routine")[0]).toMatchObject({ count: 12 });
    s = run(s, [fail(T0 / 1000 + 30000, "r2")]); // another routine: its own line
    s = run(s, [fail(T0 / 1000 + 40000)]); // r1 again, but r2 came between: a new line
    lines = s.chats.friren.items.filter((i) => i.kind === "routine");
    expect(lines.map((i) => [i.kind === "routine" && i.routine_id, i.kind === "routine" && (i.count ?? 1)])).toEqual([["r1", 12], ["r2", 1], ["r1", 1]]);
    expect(s.unread.friren).toBe(3);
  });

  it("does not double count a message re-delivered with the same id", () => {
    let s = reduce(initialState(), { type: "select", bot: "kami" });
    const ev: BridgeEvent = { event: "message", bot: "friren", id: "x1", text: "hello" };
    s = run(s, [ev, ev]);
    expect(s.unread.friren).toBe(1);
    expect(s.chats.friren.messages).toHaveLength(1);
  });

  it("counts answers for the selected bot while another view or the Kanban board covers its chat", () => {
    const covering: Action[] = [
      { type: "ui.settings" },
      { type: "ui.tasks" },
      { type: "ui.home" },
      { type: "ui.session", id: "term-1" },
      { type: "ui.automations" },
      { type: "ui.plugins" },
      { type: "ui.apps" },
      { type: "ui.threads" },
      { type: "ui.space", id: "sp-1" },
      { type: "ui.rooms", roomId: "r-1" },
      { type: "ui.kanbanBoard", show: true },
    ];
    for (let i = 0; i < covering.length; i++) {
      let s = reduce(initialState(), { type: "select", bot: "kami" });
      s = reduce(s, covering[i]);
      s = run(s, [{ event: "message", bot: "kami", id: `m-${i}`, text: "answered while covered" }]);
      expect(s.unread.kami, `view action ${covering[i].type}`).toBe(1);
    }

    // With chat on screen and Kanban closed, answers for the selected bot still stay at 0.
    let shown = reduce(initialState(), { type: "select", bot: "kami" });
    shown = run(shown, [{ event: "message", bot: "kami", id: "m-shown", text: "visible" }]);
    expect(shown.unread.kami ?? 0).toBe(0);
  });

  it("clears covered unread when returning to the chat and preserves it while still covered", () => {
    const answer = (s: AppState, id: string) => run(s, [{ event: "message", bot: "kami", id, text: id }]);

    // ui.closeSettings back to chat clears it
    let s = reduce(initialState(), { type: "select", bot: "kami" });
    s = reduce(s, { type: "ui.settings" });
    s = answer(s, "k-settings");
    expect(s.unread.kami).toBe(1);
    s = reduce(s, { type: "ui.closeSettings" });
    expect(s.ui.view).toBe("chat");
    expect(s.unread.kami).toBe(0);

    // ui.closeSettings back to home keeps it unread until chat is shown
    s = reduce(s, { type: "ui.home" });
    s = reduce(s, { type: "ui.settings" });
    s = answer(s, "k-home-settings");
    expect(s.unread.kami).toBe(1);
    s = reduce(s, { type: "ui.closeSettings" });
    expect(s.ui.view).toBe("home");
    expect(s.unread.kami).toBe(1);
    s = reduce(s, { type: "ui.workspace" });
    expect(s.ui.view).toBe("chat");
    expect(s.unread.kami).toBe(0);

    // ui.session(id: null) back to chat clears it
    s = reduce(s, { type: "ui.session", id: "term-1" });
    s = answer(s, "k-term");
    expect(s.unread.kami).toBe(1);
    s = reduce(s, { type: "ui.session", id: null });
    expect(s.ui.view).toBe("chat");
    expect(s.unread.kami).toBe(0);

    // ui.kanbanBoard(show: false) clears it
    s = reduce(s, { type: "ui.kanbanBoard", show: true });
    s = answer(s, "k-kanban");
    expect(s.unread.kami).toBe(1);
    s = reduce(s, { type: "ui.kanbanBoard", show: false });
    expect(s.unread.kami).toBe(0);

    // select without keepView clears it; select with keepView while covered preserves it
    s = reduce(s, { type: "ui.tasks" });
    s = answer(s, "k-tasks");
    expect(s.unread.kami).toBe(1);
    s = reduce(s, { type: "select", bot: "kami", keepView: true });
    expect(s.ui.view).toBe("tasks");
    expect(s.unread.kami).toBe(1);
    s = reduce(s, { type: "select", bot: "kami" });
    expect(s.ui.view).toBe("chat");
    expect(s.unread.kami).toBe(0);
  });

  it("counts and clears open thread answers and watch.missed when another view covers chat", () => {
    const tKey = threadKey("kami", "th-1");
    let s = reduce(initialState(), { type: "ui.thread", bot: "kami", thread: "th-1" });
    s = reduce(s, { type: "ui.settings" });
    s = run(s, [{ event: "message", bot: "kami", session: "th-1", id: "th-m1", text: "thread reply" }]);
    expect(s.unread[tKey]).toBe(1);
    s = reduce(s, { type: "ui.closeSettings" });
    expect(s.unread[tKey]).toBe(0);

    // watch.missed counts when chat is covered or when a thread covers the main chat, and stays 0 when main chat is shown
    s = reduce(initialState(), { type: "select", bot: "kami" });
    s = reduce(s, { type: "watch.missed", bot: "kami", count: 2 });
    expect(s.unread.kami ?? 0).toBe(0);
    s = reduce(s, { type: "ui.home" });
    s = reduce(s, { type: "watch.missed", bot: "kami", count: 2 });
    expect(s.unread.kami).toBe(2);
    s = reduce(s, { type: "ui.workspace" });
    expect(s.unread.kami).toBe(0);
  });
});

describe("chat.opened merging", () => {
  it("a reopened row with a bot row after it is read at that row's time; a steered one at its reply's time", () => {
    const s = reduce(initialState(), {
      type: "chat.opened",
      bot: "kami",
      res: opened({
        messages: [
          { id: "srv-1", role: "user", text: "fix the terminal", ts: T0 / 1000 },
          { id: "srv-2", role: "user", text: "keep the old timeout", ts: T0 / 1000 + 5, steered: true, steer_read: T0 / 1000 + 9, steer_reply: "Keeping it." },
          { id: "srv-3", role: "assistant", text: "Done.", ts: T0 / 1000 + 12 },
          { id: "srv-4", role: "user", text: "also the logs", ts: T0 / 1000 + 20 },
        ],
      }),
      now: T0 + 30_000,
    });
    const rows = s.chats.kami.items.flatMap((i) => (i.kind === "user" ? [i] : []));
    expect(rows.map((i) => [i.readAt, i.steerReply])).toEqual([
      [T0 + 12_000, undefined],
      [T0 + 9000, "Keeping it."],
      [undefined, undefined],
    ]);
  });

  it("drops a local user row once the server history has it", () => {
    let s = reduce(initialState(), { type: "local.user", bot: "kami", id: "local-1", text: "ping", now: T0 });
    s = reduce(s, {
      type: "chat.opened",
      bot: "kami",
      res: opened({ messages: [{ id: "srv-1", role: "user", text: "ping", ts: T0 / 1000 + 1 }] }),
      now: T0 + 2000,
    });
    expect(s.chats.kami.messages.map((m) => m.id)).toEqual(["srv-1"]);
  });

  it("a reopened chat keeps a steered row's Sent-to line (the bridge marks it; the text is what was typed)", () => {
    const s = reduce(initialState(), {
      type: "chat.opened",
      bot: "kami",
      res: opened({
        messages: [
          { id: "srv-1", role: "user", text: "fix the terminal", ts: T0 / 1000 },
          { id: "srv-2", role: "user", text: "it looks cut off", ts: T0 / 1000 + 5, steered: true },
        ],
      }),
      now: T0 + 2000,
    });
    const rows = s.chats.kami.items.flatMap((i) => (i.kind === "user" ? [i] : []));
    expect(rows.map((i) => [i.text, i.steered])).toEqual([
      ["fix the terminal", undefined],
      ["it looks cut off", true],
    ]);
  });

  it("running chat starts a turn; idle chat closes a stale one", () => {
    let s = reduce(initialState(), { type: "chat.opened", bot: "kami", res: opened({ running: true }), now: T0 });
    expect(s.chats.kami.turn).not.toBeNull();
    s = reduce(s, { type: "chat.opened", bot: "kami", res: opened({ running: false }), now: T0 + 1000 });
    expect(s.chats.kami.turn).toBeNull();
    expect(s.chats.kami.lastTurn).not.toBeNull();
  });

  it("a chat.open reply older than a live turn changes nothing about it (runs.spec flake: the reply ended a turn that started after it was asked)", () => {
    const ev = (e: Record<string, unknown>, now: number) => ({ type: "event" as const, ev: { bot: "kami", ...e } as never, now });
    // asked at T0; the turn starts at T0+50 and its step comes in; the reply (running:false, read at T0) lands at T0+300
    let s = reduce(initialState(), ev({ event: "turn.start" }, T0 + 50));
    s = reduce(s, ev({ event: "tool.start", tool_id: "d1", name: "delegate_task", detail: "x" }, T0 + 60));
    s = reduce(s, { type: "chat.opened", bot: "kami", res: opened({ running: false }), now: T0 + 300, since: T0 });
    expect(s.chats.kami.turn?.steps.map((x) => x.endedAt)).toEqual([undefined]);
    // and a reply that said running about a turn that ended after the ask does not start a ghost turn
    s = reduce(s, ev({ event: "turn.end", outcome: "done" }, T0 + 400));
    s = reduce(s, { type: "chat.opened", bot: "kami", res: opened({ running: true }), now: T0 + 500, since: T0 + 350 });
    expect(s.chats.kami.turn).toBeNull();
  });
});

// ---- store (reducer + a fake bridge) ----------------------------------------------------------

function fakeBridge() {
  let anyH: ((ev: BridgeEvent) => void) | null = null;
  let statusH: ((s: BridgeStatus) => void) | null = null;
  const calls: { op: string; params: Record<string, unknown> }[] = [];
  let history = [{ id: "h1", role: "user" as const, text: "hi", ts: T0 / 1000 - 10 }];
  const offline = new Set<string>();
  // bots.list status per bot (default online); the real bridge reads "offline" for any profile not yet attached
  const listed = new Map<string, string>();
  let running = false;
  let names = ["kami", "friren"];
  const bridge: BridgeLike = {
    connect: async () => {
      statusH?.("open");
    },
    onAny: (h) => ((anyH = h), () => {}),
    onStatus: (h) => ((statusH = h), () => {}),
    request: (async (op: string, params: Record<string, unknown>) => {
      calls.push({ op, params });
      switch (op) {
        case "hello":
          return { bridge: "mock", version: "0.1.0", hermes: { home: "/h" } };
        case "bots.list":
          return {
            bots: names.map((name) => ({
              name, display_name: name, is_default: false, model: "m", provider: "p", description: "", status: listed.get(name) ?? "online", running: false,
            })),
          };
        case "chat.open":
          if (offline.has(String(params.bot))) throw { code: "bot_offline", message: "gateway could not start" };
          return { session_id: `s-${params.bot}`, messages: history, running, model: "Opus 5.5", provider: "claude-proxy", reasoning: "high" };
        case "elsewhere.list":
          return { sessions: [away("e1", T0 / 1000 - 5)] };
        case "routines.list":
          return { routines: [] };
        case "rooms.list":
          return { rooms: [], seatable: ["kami", "friren"] };
        case "models.options":
          return { providers: [], current: { model: "Opus 5.5", provider: "claude-proxy", reasoning: "high" }, reasoning_levels: ["low"] };
        case "chat.send":
          return { input_id: "i1" };
        case "skills.list":
          if (params.bot === "friren") throw { code: "unknown_op", message: "no such op: skills.list" };
          return { skills: [{ name: "plan", description: "Plan it" }, { name: "review", description: "" }] };
        case "commands.list":
          if (params.bot === "friren") throw { code: "unknown_op", message: "no such op: commands.list" };
          return { commands: [{ name: "model", description: "Pick the model", hint: "[model|reset]", kind: "command", prefix: "/" }, { name: "help", description: "Show help" }] };
        default:
          return {};
      }
    }) as BridgeLike["request"],
  };
  return {
    bridge,
    calls,
    emit: (ev: BridgeEvent) => anyH!(ev),
    status: (s: BridgeStatus) => statusH!(s),
    setHistory: (h: typeof history) => (history = h),
    setOffline: (bot: string) => offline.add(bot),
    setListedStatus: (bot: string, status: string) => listed.set(bot, status),
    setRunning: (r: boolean) => (running = r),
    setBotNames: (n: string[]) => (names = n),
  };
}

describe("store", () => {
  it.each(["uncommitted", "last commit"])("rejects an older bridge's %s diff only when Branch was requested", async (scope) => {
    const diff = { path: "/work", branch: "topic", repo: "repo", scope, files: [], patch: "+old", truncated: false };
    const request = vi.fn().mockResolvedValue(diff);
    const { panelDiff } = createStore({ ...fakeBridge().bridge, request }).actions;
    await expect(panelDiff("kami", "/work", "branch")).rejects.toThrow(/branch diff/i);
    expect(request).toHaveBeenCalledWith("panel.diff", { bot: "kami", path: "/work", scope: "branch" });
    await expect(panelDiff("kami", "/work")).resolves.toEqual(diff);
    expect(request).toHaveBeenLastCalledWith("panel.diff", { bot: "kami", path: "/work" });
  });

  it("keeps an unavailable Branch result so the Diff tab can show the reason", async () => {
    const diff = { path: "/work", branch: "topic", repo: "repo", scope: "branch", files: [], patch: "", truncated: false, unavailable: "no_ref" };
    const request = vi.fn().mockResolvedValue(diff);
    const { panelDiff } = createStore({ ...fakeBridge().bridge, request }).actions;
    await expect(panelDiff("kami", "/work", "branch")).resolves.toEqual(diff);
  });

  it("delivers targeted room pushes without broadcasting an app snapshot, and refreshes the list on broad changes", async () => {
    const f = fakeBridge();
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    try {
      const seen: BridgeEvent[] = [];
      const off = store.actions.onBridgeEvent((ev) => seen.push(ev));
      const listCalls = () => f.calls.filter(({ op }) => op === "rooms.list").length;
      const before = listCalls();
      let updates = 0;
      const unsub = store.subscribe(() => updates++);
      const first: BridgeEvent = { event: "rooms.changed", bot: "kami", room_ids: ["a"] };
      const second: BridgeEvent = { event: "rooms.changed", bot: "kami", room_ids: ["b"] };
      f.emit(first);
      f.emit(second);
      expect(seen).toEqual([first, second]);
      expect(updates).toBe(0);
      expect(listCalls()).toBe(before);
      unsub();
      off();
      f.emit({ event: "rooms.changed", bot: "kami", room_ids: [] });
      expect(listCalls()).toBe(before + 1);
      expect(seen).toHaveLength(2);
    } finally {
      store.dispose();
    }
  });

  it("dispose stops the sleep sampler that init started (a dropped store leaves no timer)", async () => {
    const started: unknown[] = [];
    const cleared: unknown[] = [];
    const [set, clear] = [globalThis.setInterval, globalThis.clearInterval];
    globalThis.setInterval = ((f: () => void, ms?: number) => {
      const h = set(f, ms);
      if (ms === 15_000) started.push(h);
      return h;
    }) as typeof setInterval;
    globalThis.clearInterval = ((h: Parameters<typeof clearInterval>[0]) => {
      cleared.push(h);
      clear(h);
    }) as typeof clearInterval;
    try {
      const store = createStore(fakeBridge().bridge, { now: () => T0 });
      await store.actions.init();
      expect(started).toHaveLength(1);
      store.dispose();
      expect(cleared).toContain(started[0]);
    } finally {
      [globalThis.setInterval, globalThis.clearInterval] = [set, clear];
    }
  });

  it("init loads bots, lists one (the first, no default here), selects it and loads only its chat", async () => {
    const f = fakeBridge();
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    const s = store.getState();
    expect(s.bots.map((b) => b.name)).toEqual(["kami", "friren"]);
    expect(s.ui.roster).toEqual(["kami"]);
    expect(s.selectedBot).toBe("kami");
    expect(s.chats.kami.loaded).toBe(true);
    // a profile outside the list is not opened as a chat (that would make its Bot Chat); it is only asked for the
    // prompts its existing Bot Chat holds
    expect(s.chats.friren).toBeUndefined();
    const opens = f.calls.filter((c) => c.op === "chat.open");
    expect(opens.filter((c) => c.params.existing_only !== true).map((c) => c.params.bot)).toEqual(["kami"]);
    expect(opens.filter((c) => c.params.existing_only === true).map((c) => c.params.bot)).toEqual(["friren"]);
    expect(s.elsewhere.kami).toHaveLength(1);
    expect(s.models.kami.current.model).toBe("Opus 5.5");
  });

  it("a bot outside the list that bots.list reads offline (not attached yet) is still asked for its waiting prompts", async () => {
    const f = fakeBridge();
    f.setListedStatus("friren", "offline");
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    expect(store.getState().ui.roster).toEqual(["kami"]);
    const peeks = f.calls.filter((c) => c.op === "chat.open" && c.params.existing_only === true).map((c) => c.params.bot);
    expect(peeks).toEqual(["friren"]);
    expect(store.getState().chats.friren).toBeUndefined();
  });

  it("roster: the bot saved for resume starts alone; list, open, remove; the last one stays", async () => {
    const f = fakeBridge();
    const resume = { v: 1 as const, at: T0, bot: "friren", view: "chat" as const, session: null, panelOpen: false, panelTab: "details" as const, runsFull: false, runId: null, drafts: {}, sessions: [] };
    const store = createStore(f.bridge, { now: () => T0, resume: () => resume, hiddenBots: () => [] });
    await store.actions.init();
    expect(store.getState().ui.roster).toEqual(["friren"]);
    expect(store.getState().selectedBot).toBe("friren");
    // the last listed bot cannot be removed
    store.actions.listBot("friren", false);
    expect(store.getState().ui.roster).toEqual(["friren"]);
    // opening a bot outside the list (Needs you, an @mention) brings it in
    await store.actions.selectBot("kami");
    expect(store.getState().ui.roster).toEqual(["friren", "kami"]);
    // removing the open bot opens the first one left; its pin goes with it
    store.actions.pinBot("kami", true);
    store.actions.listBot("kami", false);
    const s = store.getState();
    expect(s.ui.roster).toEqual(["friren"]);
    expect(s.ui.pinned).toEqual([]);
    expect(s.selectedBot).toBe("friren");
  });

  it("reloadBots: the open bot is gone (its computer removed): its chat closes to Home, Settings stays", async () => {
    const f = fakeBridge();
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    await store.actions.selectBot("friren");
    f.setBotNames(["kami"]);
    await store.actions.reloadBots();
    expect(store.getState().selectedBot).toBe("kami");
    expect(store.getState().ui.view).toBe("home"); // not Kami's chat: the person may be typing to Friren
    expect(store.getState().chats.kami.loaded).toBe(true);

    f.setBotNames(["kami", "friren"]);
    await store.actions.reloadBots();
    await store.actions.selectBot("friren");
    store.actions.openSettings("general");
    const view = store.getState().ui.view;
    expect(view).not.toBe("chat");
    f.setBotNames(["kami"]);
    await store.actions.reloadBots();
    expect(store.getState().selectedBot).toBe("kami");
    expect(store.getState().ui.view).toBe(view);
  });

  it("reloadBots: an open bot on a computer the bridge does not know yet stays, offline; a removed computer's closes", async () => {
    const f = fakeBridge();
    const host = { kind: "ssh" as const, peer: "mac", label: "Mac mini", host: "demo@mini.local" };
    let attached = true;
    const request = f.bridge.request.bind(f.bridge);
    f.bridge.request = (async (op: string, p: never) => {
      const r = (await request(op as never, p)) as { bots: { name: string; host?: typeof host }[] };
      return op !== "bots.list" ? r : { bots: r.bots.filter((b) => attached || b.name !== "friren").map((b) => (b.name === "friren" ? { ...b, host } : b)) };
    }) as never;
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    await store.actions.selectBot("friren");
    attached = false;
    await store.actions.reloadBots();
    expect(store.getState()).toMatchObject({ selectedBot: "friren", computerGone: null, ui: { view: "chat" } });
    expect(store.getState().bots.find((b) => b.name === "friren")).toMatchObject({ status: "offline", host });
    await store.actions.reloadBots("another");
    expect(store.getState().selectedBot).toBe("friren");
    f.emit({ event: "message", bot: "kami", id: "m1", text: "News" });
    const unread = store.getState().unread.kami;
    expect(unread).toBeGreaterThan(0);
    await store.actions.reloadBots("mac");
    expect(store.getState()).toMatchObject({ selectedBot: "kami", computerGone: "Mac mini", ui: { view: "home" } });
    expect(store.getState().unread.kami).toBe(unread); // nobody saw that chat
    await store.actions.selectBot("kami");
    expect(store.getState().computerGone).toBe(null);
  });

  it("reloadBots: an open bot deleted on its own computer, which is still attached, closes and blames no computer", async () => {
    const f = fakeBridge();
    const host = { kind: "ssh" as const, peer: "mac", label: "Mac mini", host: "demo@mini.local" };
    let deleted = false;
    const request = f.bridge.request.bind(f.bridge);
    f.bridge.request = (async (op: string, p: never) => {
      const r = (await request(op as never, p)) as { bots: { name: string }[] };
      return op !== "bots.list" ? r : { bots: r.bots.filter((b) => !deleted || b.name !== "friren").map((b) => ({ ...b, host })) };
    }) as never;
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    await store.actions.selectBot("friren");
    deleted = true;
    await store.actions.reloadBots();
    expect(store.getState().bots.some((b) => b.name === "friren")).toBe(false);
    expect(store.getState()).toMatchObject({ computerGone: null, ui: { view: "home" } });
    // under an open Kanban board there is no box to type in: the board stays
    deleted = false;
    await store.actions.reloadBots();
    await store.actions.selectBot("friren");
    store.dispatch({ type: "ui.kanbanBoard", show: true });
    deleted = true;
    await store.actions.reloadBots();
    expect(store.getState()).toMatchObject({ selectedBot: "kami", ui: { view: "chat", kanbanBoard: true } });
  });

  it("thread.removed elsewhere under an open board: the board stays, the typed words move, the unread mark stays", async () => {
    const f = fakeBridge();
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    await store.actions.selectBot("kami");
    store.dispatch({ type: "ui.thread", bot: "kami", thread: "t1" });
    store.dispatch({ type: "ui.kanbanBoard", show: true });
    setDraft("kami", "");
    setDraft("fold:kami:t1", "private words");
    f.emit({ event: "message", bot: "kami", id: "m1", text: "News" });
    const unread = store.getState().unread.kami;
    expect(unread).toBeGreaterThan(0);
    f.emit({ event: "thread.removed", bot: "kami", thread: "t1" } as never);
    expect(store.getState().ui).toMatchObject({ view: "chat", thread: null, kanbanBoard: true });
    expect(store.getState().unread.kami).toBe(unread);
    expect(getDraft("kami")).toBe("private words");
    setDraft("kami", "");
  });

  it("reloadBots: an empty list for a moment leaves the open chat where it is", async () => {
    const f = fakeBridge();
    let empty = false;
    const request = f.bridge.request.bind(f.bridge);
    f.bridge.request = (async (op: string, p: never) => (op === "bots.list" && empty ? { bots: [] } : request(op as never, p))) as never;
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    await store.actions.selectBot("friren");
    empty = true;
    await store.actions.reloadBots();
    expect(store.getState()).toMatchObject({ selectedBot: "friren", ui: { view: "chat" } });
    empty = false;
    await store.actions.reloadBots();
    expect(store.getState()).toMatchObject({ selectedBot: "friren", ui: { view: "chat" } });
  });

  it("roster: bots hidden before the roster never enter it", async () => {
    const f = fakeBridge();
    const store = createStore(f.bridge, { now: () => T0, hiddenBots: () => ["kami"] });
    await store.actions.init();
    expect(store.getState().ui.roster).toEqual(["friren"]);
    expect(store.getState().selectedBot).toBe("friren");
  });

  it("sends a bot edit only to its original recipient across a selection change", async () => {
    const f = fakeBridge();
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    const pending = store.actions.sendTo("friren", "Please update your role");
    await store.actions.selectBot("kami");
    await pending;
    expect(f.calls.filter(c => c.op === "chat.send").map(c => c.params)).toEqual([
      { bot: "friren", text: "Please update your role" },
    ]);
    expect(store.getState().selectedBot).toBe("kami");
    store.dispose();
  });

  it("prefill opens the main composer and appends to its draft even from a thread", async () => {
    const store = createStore(fakeBridge().bridge, { now: () => T0 });
    await store.actions.init();
    try {
      setDraft("kami", "not sent");
      store.dispatch({ type: "ui.thread", bot: "kami", thread: "t" });
      store.actions.openSettings("agents");
      store.actions.prefill("request");
      expect(store.getState().ui).toMatchObject({ view: "chat", thread: null, draft: { bot: "kami", text: "not sent\nrequest" } });
    } finally {
      setDraft("kami", "");
      store.dispose();
    }
  });

  it("the bot page's Edit opens that bot's main chat with a draft and sends nothing", async () => {
    const f = fakeBridge();
    const store = createStore(f.bridge, { now: () => T0, hiddenBots: () => [] });
    await store.actions.init();
    store.actions.openSettings("bot:friren");
    await store.actions.draftTo("friren", "Update your SOUL.md: ");
    let s = store.getState();
    expect(s.ui.view).toBe("chat");
    expect(s.selectedBot).toBe("friren");
    expect(s.ui.thread).toBeNull();
    expect(s.ui.draft).toMatchObject({ bot: "friren", text: "Update your SOUL.md: " });
    // from one of its threads, the draft still lands in the main chat
    store.dispatch({ type: "ui.thread", bot: "friren", thread: "t1" });
    await store.actions.draftTo("friren", "again: ");
    s = store.getState();
    expect(s.ui.thread).toBeNull();
    expect(s.ui.draft).toMatchObject({ bot: "friren", text: "again: " });
    expect(f.calls.filter((c) => c.op === "chat.send" || c.op === "bots.page")).toEqual([]);
  });

  it("the bot page's Edit keeps the person's unsent text and does not add the same request twice", async () => {
    const f = fakeBridge();
    const store = createStore(f.bridge, { now: () => T0, hiddenBots: () => [] });
    await store.actions.init();
    setDraft("kami", "half a thought ");
    await store.actions.draftTo("kami", "Update your SOUL.md: ");
    expect(store.getState().ui.draft?.text).toBe("half a thought\nUpdate your SOUL.md: ");
    setDraft("kami", "half a thought\nUpdate your SOUL.md: ");
    await store.actions.draftTo("kami", "Update your SOUL.md: ");
    expect(store.getState().ui.draft?.text).toBe("half a thought\nUpdate your SOUL.md: ");
    setDraft("kami", "");
  });

  it("Open in Automations carries the bot to filter by; opening it another way clears it", () => {
    let s = reduce(initialState(), { type: "ui.automations", job: null, bot: "kami" });
    expect(s.ui).toMatchObject({ view: "automations", automationsBot: "kami", automation: null });
    s = reduce(s, { type: "ui.automations", job: "kami:j1" });
    expect(s.ui).toMatchObject({ automationsBot: null, automation: "kami:j1" });
  });

  it("an explicit send supersedes a pending restore, but replaying a held row preserves it", () => {
    const store = createStore(fakeBridge().bridge, { now: () => T0 });
    const key = chatScrollKey("kami");
    saveScroll(key, { top: 600, pinned: false });
    const row = { type: "local.user" as const, bot: "kami", text: "send", now: T0 };
    store.dispatch({ ...row, id: "replay", held: true, silent: true });
    expect(getScroll(key)?.top).toBe(600);
    store.dispatch({ ...row, id: "new" });
    expect(getScroll(key)).toBeUndefined();
    store.dispatch({ type: "chat.opened", bot: "kami", res: opened(), now: T0 + 1 });
    expect(getScroll(key)).toBeUndefined();
  });

  it("send adds the user row and calls chat.send with bot + text only", async () => {
    const f = fakeBridge();
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    await store.actions.send("  hello  ");
    const send = f.calls.find((c) => c.op === "chat.send")!;
    expect(send.params).toEqual({ bot: "kami", text: "hello" });
    expect(store.getState().chats.kami.messages.at(-1)).toMatchObject({ role: "user", text: "hello" });
  });

  it("send hoists skill tokens to the front on the wire; the row keeps the typed text, also after a re-read", async () => {
    const f = fakeBridge();
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    await store.actions.send("before the list $plan"); // names not read yet: sent as typed
    expect(await store.actions.skills("kami")).toHaveLength(2);
    await store.actions.skills("kami");
    expect(f.calls.filter((c) => c.op === "skills.list")).toHaveLength(1); // read once per bot
    await store.actions.send(" fix $review this $plan now ");
    const sends = f.calls.filter((c) => c.op === "chat.send").map((c) => c.params.text);
    expect(sends).toEqual(["before the list $plan", "/review /plan fix this now"]);
    const row = () => store.getState().chats.kami.items.filter((i) => i.kind === "user").at(-1)!;
    expect(row()).toMatchObject({ text: "fix $review this $plan now", sent: "/review /plan fix this now", skills: ["review", "plan"] });

    f.setHistory([{ id: "h9", role: "user", text: "/review /plan fix this now", ts: T0 / 1000 }]);
    f.status("closed");
    f.status("open");
    await new Promise((r) => setTimeout(r, 0));
    const users = store.getState().chats.kami.items.filter((i) => i.kind === "user");
    expect(users.filter((i) => "sent" in i && i.sent === "/review /plan fix this now")).toHaveLength(1);
    expect(users.find((i) => i.id === "h9")).toMatchObject({ text: "fix $review this $plan now", skills: ["review", "plan"] });

    // /name anywhere, ./name and Hermes' own commands go out byte for byte, with no pill
    for (const t of ["say ./plan out loud", "fix /plan now", "/plan fix it", "/new"]) {
      await store.actions.send(t);
      expect(row()).not.toHaveProperty("skills");
    }
    expect(f.calls.filter((c) => c.op === "chat.send").map((c) => c.params.text).slice(-4)).toEqual(["say ./plan out loud", "fix /plan now", "/plan fix it", "/new"]);

    // a bridge without the op: an empty list, no error, asked again next time
    expect(await store.actions.skills("friren")).toEqual([]);
    expect(store.getState().lastError).toBeNull();
    await store.actions.skills("friren");
    expect(f.calls.filter((c) => c.op === "skills.list" && c.params.bot === "friren")).toHaveLength(2);
  });

  it("slashCommands reads the bot's `/` menu once, keeps what came, and survives a bridge without the op", async () => {
    const f = fakeBridge();
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    const rows = await store.actions.slashCommands("kami");
    expect(rows.map((r) => r.name)).toEqual(["model", "help"]);
    expect(rows[0]).toMatchObject({ hint: "[model|reset]", kind: "command", prefix: "/" });
    await store.actions.slashCommands("kami");
    expect(f.calls.filter((c) => c.op === "commands.list")).toHaveLength(1); // read once per bot
    // a bridge without the op: an empty list, no error, asked again next time
    expect(await store.actions.slashCommands("friren")).toEqual([]);
    expect(store.getState().lastError).toBeNull();
    await store.actions.slashCommands("friren");
    expect(f.calls.filter((c) => c.op === "commands.list" && c.params.bot === "friren")).toHaveLength(2);
  });

  it("sendWithFiles attaches each file in order, then sends once; a failed attach sends nothing", async () => {
    const f = fakeBridge();
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    const file = (name: string, attach: "image" | "pdf" | "file", read = async () => "QUJD") =>
      ({ name, size: 3, kind: "file" as const, url: null, attach, read });
    await store.actions.sendWithFiles(" look ", [file("a.png", "image"), file("r.pdf", "pdf")]);
    const ops = f.calls.map((c) => c.op).filter((o) => o === "chat.attach" || o === "chat.send");
    expect(ops).toEqual(["chat.attach", "chat.attach", "chat.send"]);
    expect(f.calls.filter((c) => c.op === "chat.attach").map((c) => c.params)).toEqual([
      { bot: "kami", kind: "image", name: "a.png", data_base64: "QUJD" },
      { bot: "kami", kind: "pdf", name: "r.pdf", data_base64: "QUJD" },
    ]);
    const row = store.getState().chats.kami.items.at(-1)!;
    expect(row).toMatchObject({ kind: "user", text: "look", files: [{ name: "a.png" }, { name: "r.pdf" }] });

    const before = f.calls.length;
    const bad = file("b.png", "image", async () => {
      throw new Error("unreadable");
    });
    await expect(store.actions.sendWithFiles("x", [file("ok.png", "image"), bad])).rejects.toThrow("Couldn't attach b.png");
    expect(f.calls.slice(before).map((c) => c.op)).toEqual(["chat.attach"]); // no chat.send
    expect(store.getState().chats.kami.items.at(-1)).toBe(row); // no new bubble
  });

  it("sendWithFiles forwards canonical attachment_ids on chat.send (immediate and held queue)", async () => {
    const f = fakeBridge();
    const orig = f.bridge.request;
    let seq = 0;
    f.bridge.request = (async (op: string, params: Record<string, unknown>) => {
      if (op === "chat.attach") {
        f.calls.push({ op, params });
        if (params.kind === "image") {
          return { kind: "image", name: params.name, text: `[User attached image: ${params.name}]`, ref_text: "", attachment_id: `att-${++seq}` };
        }
        return { kind: params.kind, name: params.name, text: "", ref_text: `@file:attachments/${params.name}` };
      }
      return orig(op as never, params as never);
    }) as typeof f.bridge.request;
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    const file = (name: string, attach: "image" | "pdf" | "file") =>
      ({ name, size: 3, kind: attach === "image" ? ("image" as const) : ("file" as const), url: null, attach, read: async () => "QUJD" });

    // immediate send: image attachment_ids go on chat.send
    await store.actions.sendWithFiles("", [file("table.png", "image"), file("notes.txt", "file")]);
    const send1 = f.calls.filter((c) => c.op === "chat.send").at(-1)!;
    expect(send1.params).toEqual({
      bot: "kami",
      text: "@file:attachments/notes.txt\n\n[User attached image: table.png]",
      attachment_ids: ["att-1"],
    });

    // immediate send with replyTo chip preserves reply_to and clears the chip
    store.actions.setReplyTo({ session_id: "away-2", source: "slack", place: "#ops", kind: "thread" });
    await store.actions.sendWithFiles("see table", [file("third.png", "image")]);
    expect(store.getState().replyTo.kami).toBeNull();
    const send2 = f.calls.filter((c) => c.op === "chat.send").at(-1)!;
    expect(send2.params).toEqual({
      bot: "kami",
      text: "see table",
      reply_to: "away-2",
      attachment_ids: ["att-2"],
    });

    // while a turn is running: attached and sent into Hermes' own queue at once (`queued`), before the turn ends,
    // with attachment_ids + reply_to too; never held in the app
    store.actions.setReplyTo({ session_id: "away-1", source: "discord", place: "#eng", kind: "channel" });
    f.emit({ event: "turn.start", bot: "kami" });
    await store.actions.sendWithFiles("follow up", [file("second.png", "image")]);
    expect(store.getState().replyTo.kami).toBeNull();
    const send3 = f.calls.filter((c) => c.op === "chat.send").at(-1)!;
    expect(send3.params).toEqual({
      bot: "kami",
      text: "follow up",
      reply_to: "away-1",
      attachment_ids: ["att-3"],
      queued: true,
    });
    expect(store.getState().chats.kami.queue ?? []).toEqual([]);
    const row = store.getState().chats.kami.items.find((i) => i.kind === "user" && i.text === "follow up") as MessageItem;
    expect(row).toMatchObject({ waiting: true });
    expect(row.held).toBeUndefined();
    f.emit({ event: "turn.end", bot: "kami", outcome: "done" });
    await new Promise((r) => setTimeout(r, 0));
    // nothing goes out a second time when the turn ends
    expect(f.calls.filter((c) => c.op === "chat.send").length).toBe(3);
  });

  it("a picture sent mid-turn goes to Hermes' queue before turn.end; held text ahead of it keeps it held", async () => {
    const f = fakeBridge();
    f.bridge.request = ((orig) =>
      (async (op: string, params: Record<string, unknown>) => {
        if (op === "chat.attach") {
          f.calls.push({ op, params });
          return { kind: "image", name: params.name, text: `[User attached image: ${params.name}]`, ref_text: "", attachment_id: `att-${params.name}` };
        }
        return orig(op as never, params as never);
      }) as typeof f.bridge.request)(f.bridge.request);
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    const pic = (name: string) => ({ name, size: 3, kind: "image" as const, url: null, attach: "image" as const, read: async () => "QUJD" });
    const sends = () => f.calls.filter((c) => c.op === "chat.send");
    f.emit({ event: "turn.start", bot: "kami" });
    await store.actions.sendWithFiles("", [pic("shot.png")]);
    // out at once, while the turn still runs
    expect(sends().at(-1)!.params).toEqual({ bot: "kami", text: "[User attached image: shot.png]", attachment_ids: ["att-shot.png"], queued: true });
    expect(store.getState().chats.kami.turn).toBeTruthy();

    // a `/` command typed mid-turn is held by the app (not steered): a picture after it waits behind it, in order
    const before = sends().length;
    await store.actions.send("/help");
    await store.actions.sendWithFiles("after it", [pic("later.png")]);
    expect(sends().length).toBe(before);
    expect(store.getState().chats.kami.queue?.length).toBe(2);
    f.emit({ event: "turn.end", bot: "kami", outcome: "done" });
    await new Promise((r) => setTimeout(r, 0));
    expect(sends().at(-1)!.params).toMatchObject({ text: "/help", queued: true });
  });

  it("a reopened chat shows the pictures Hermes saved with a user row (Msg.files), read by path", async () => {
    const f = fakeBridge();
    f.setHistory([
      { id: "h1", role: "user", text: "여기 잘림", ts: T0 / 1000 - 10, files: [{ name: "upload_7f.png", kind: "image", path: "C:\\h\\cache\\upload_7f.png" }] },
      { id: "h2", role: "user", text: "", ts: T0 / 1000 - 5, files: [{ name: "only.png", kind: "image", path: "/h/cache/only.png" }] },
    ] as never);
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    const items = store.getState().chats.kami.items.filter((i) => i.kind === "user") as MessageItem[];
    expect(items.map((i) => [i.text, i.files])).toEqual([
      ["여기 잘림", [{ name: "upload_7f.png", size: 0, kind: "image", url: null, path: "C:\\h\\cache\\upload_7f.png" }]],
      ["", [{ name: "only.png", size: 0, kind: "image", url: null, path: "/h/cache/only.png" }]],
    ]);
  });

  it("reconnect keeps state and re-reads the chat without duplicating it", async () => {
    const f = fakeBridge();
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    f.emit({ event: "message", bot: "kami", id: "m-1", text: "answer" });
    await store.actions.selectBot("friren");
    f.emit({ event: "message", bot: "kami", id: "m-2", text: "while away" });
    expect(store.getState().unread.kami).toBe(1);

    f.status("closed");
    expect(store.getState().conn).toBe("closed");
    expect(store.getState().chats.kami.messages.map((m) => m.id)).toEqual(["h1", "m-1", "m-2"]); // kept while down

    f.setHistory([
      { id: "h1", role: "user", text: "hi", ts: T0 / 1000 - 10 },
      { id: "m-1", role: "assistant" as never, text: "answer", ts: T0 / 1000 },
    ]);
    f.status("open");
    await new Promise((r) => setTimeout(r, 0));
    const s = store.getState();
    expect(s.conn).toBe("open");
    expect(s.selectedBot).toBe("friren");
    expect(s.unread.kami).toBe(1);
    expect(s.chats.kami.messages.map((m) => m.id)).toEqual(["h1", "m-1", "m-2"]);
    expect(s.chats.kami.messages.filter((m) => m.id === "m-1")).toHaveLength(1);
  });

  it("approval response calls the bridge and resolves the card", async () => {
    const f = fakeBridge();
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    f.emit({ event: "approval.request", bot: "kami", request_id: "ap1", title: "t", command: "c", choices: ["once", "deny"] });
    await store.actions.respondApproval("ap1", "deny");
    expect(f.calls.find((c) => c.op === "approval.respond")!.params).toEqual({ bot: "kami", request_id: "ap1", choice: "deny" });
    expect(store.getState().chats.kami.items.find((i) => i.kind === "approval")).toMatchObject({ resolved: "deny" });
  });

  describe("a card that lists several jobs", () => {
    const jobs = [1, 2, 3].map((index) => ({ index, name: `Job ${index}`, summary: `does ${index}` }));
    const ask = { event: "approval.request", bot: "kami", request_id: "s1", title: "t", command: "c", choices: ["once", "deny"], jobs } as BridgeEvent;
    const setup = async () => {
      const f = fakeBridge();
      const store = createStore(f.bridge, { now: () => T0 });
      await store.actions.init();
      f.emit(ask);
      return { f, store, sent: () => f.calls.filter((c) => c.op === "approval.respond").map((c) => c.params) };
    };

    it("an allow sends the ticked jobs, also after Hermes sends the card again; the row keeps what was allowed", async () => {
      const { f, store, sent } = await setup();
      store.actions.tickJob("s1", 2, false, "kami");
      store.actions.tickJob("s1", 3, false, "kami");
      store.actions.tickJob("s1", 3, true, "kami");
      f.emit(ask);
      await store.actions.respondApproval("s1", "once");
      expect(sent()).toEqual([{ bot: "kami", request_id: "s1", choice: "once", include: [1, 3] }]);
      expect(store.getState().chats.kami.items.find((i) => i.kind === "approval")).toMatchObject({ resolved: "once", off: [2] });
    });

    it("sends nothing with no job ticked, and a deny names none", async () => {
      const { store, sent } = await setup();
      for (const n of [1, 2, 3]) store.actions.tickJob("s1", n, false, "kami");
      await store.actions.respondApproval("s1", "once");
      expect(sent()).toEqual([]);
      expect(store.getState().lastError).toContain("Nothing is selected");
      await store.actions.respondApproval("s1", "deny");
      expect(sent()).toEqual([{ bot: "kami", request_id: "s1", choice: "deny" }]);
    });

    it("a folder chat's answer carries the selection", async () => {
      const { store, sent } = await setup();
      await store.actions.folderApprove("kami", "f-1", "s1", "once", [2]);
      expect(sent()).toEqual([{ bot: "kami", session: "f-1", request_id: "s1", choice: "once", include: [2] }]);
    });

    it("a card asked again after an outage keeps what was unticked", () => {
      const run = (s: AppState, ev: BridgeEvent, now: number) => reduce(s, { type: "event", ev, now });
      let s = run(initialState(), { event: "turn.start", bot: "kami" }, T0);
      s = run(s, ask, T0 + 1000);
      s = reduce(s, { type: "approval.job", bot: "kami", request_id: "s1", index: 2, on: false });
      const chat = s.chats.kami;
      s = { ...s, chats: { ...s.chats, kami: { ...chat, turn: null, items: chat.items.map((i) => (i.kind === "activity" ? { ...i, turn: { ...i.turn, endedAt: T0 + 2000, connLost: true } } : i)) } } } as AppState;
      s = run(s, { event: "turn.start", bot: "kami" }, T0 + 3000);
      s = run(s, ask, T0 + 4000);
      const cards = s.chats.kami.items.filter((i) => i.kind === "approval");
      expect(cards).toHaveLength(1);
      expect(cards[0]).toMatchObject({ ts: (T0 + 4000) / 1000, off: [2] });
      // the same outage, but the list came back in another order: job 2 is another job now
      s = { ...s, chats: { ...s.chats, kami: { ...s.chats.kami, turn: null, items: s.chats.kami.items.map((i) => (i.kind === "activity" ? { ...i, turn: { ...i.turn, endedAt: T0 + 5000, connLost: true } } : i)) } } } as AppState;
      s = run(s, { event: "turn.start", bot: "kami" }, T0 + 6000);
      s = run(s, { ...ask, jobs: [jobs[1], jobs[0], jobs[2]].map((j, i) => ({ ...j, index: i + 1 })) } as BridgeEvent, T0 + 7000);
      const again = s.chats.kami.items.filter((i) => i.kind === "approval");
      expect(again).toHaveLength(1);
      expect(again[0]).not.toHaveProperty("off");
    });

    it("a changed list under the same id replaces the open card, with every job ticked", async () => {
      const { f, store, sent } = await setup();
      store.actions.tickJob("s1", 2, false, "kami");
      const wipe = [{ index: 1, name: "Wipe", summary: "does wipe" }, jobs[1]];
      f.emit({ ...ask, jobs: wipe } as BridgeEvent);
      const cards = () => store.getState().chats.kami.items.filter((i) => i.kind === "approval");
      expect(cards()).toHaveLength(1);
      expect(cards()[0]).toMatchObject({ jobs: wipe });
      expect(cards()[0]).not.toHaveProperty("off");
      await store.actions.respondApproval("s1", "once");
      expect(sent()).toEqual([{ bot: "kami", request_id: "s1", choice: "once", include: [1, 2] }]);
      // an answered card stays as it was answered
      f.emit(ask);
      expect(cards()).toHaveLength(1);
      expect(cards()[0]).toMatchObject({ jobs: wipe, resolved: "once" });
    });

    describe("after a reload", () => {
      const saved = new Map<string, string>();
      beforeEach(() => {
        saved.clear();
        vi.stubGlobal("sessionStorage", {
          getItem: (k: string) => saved.get(k) ?? null,
          setItem: (k: string, v: string) => void saved.set(k, v),
          removeItem: (k: string) => void saved.delete(k),
        });
      });
      afterEach(() => vi.unstubAllGlobals());
      const card = (store: ReturnType<typeof createStore>) => store.getState().chats.kami.items.find((i) => i.kind === "approval");

      it("the unticked jobs stay unticked, and only their numbers are kept", async () => {
        const first = await setup();
        first.store.actions.tickJob("s1", 2, false, "kami");
        first.store.actions.tickJob("s1", 3, false, "kami");
        expect([...saved.values()].join()).toContain('{"s1":[2,3]}');
        expect([...saved.values()].join()).not.toMatch(/Job|does/);
        const { store, sent } = await setup();
        expect(card(store)).toMatchObject({ off: [2, 3] });
        await store.actions.respondApproval("s1", "once");
        expect(sent()).toEqual([{ bot: "kami", request_id: "s1", choice: "once", include: [1] }]);
        expect(saved.size).toBe(0); // answered
      });

      it("nothing is kept for a withdrawn, changed or fully ticked card", async () => {
        const { f, store } = await setup();
        store.actions.tickJob("s1", 2, false, "kami");
        store.actions.tickJob("s1", 2, true, "kami");
        expect(saved.size).toBe(0);
        store.actions.tickJob("s1", 2, false, "kami");
        f.emit({ ...ask, jobs: jobs.slice(0, 2) } as BridgeEvent);
        expect(saved.size).toBe(0);
        store.actions.tickJob("s1", 2, false, "kami");
        expect(saved.size).toBe(1);
        f.emit({ event: "prompt.expired", bot: "kami", request_id: "s1", reason: "cancelled" });
        expect(saved.size).toBe(0);
      });
    });
  });

  it("losing the bridge mid-turn ends the turn as interrupted, not done after reconnect", async () => {
    const f = fakeBridge();
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    f.emit({ event: "turn.start", bot: "kami" });
    f.emit({ event: "tool.start", bot: "kami", tool_id: "t1", name: "terminal", detail: "sleep 30" });
    expect(store.getState().chats.kami.turn).not.toBeNull();
    f.status("closed");
    let s = store.getState();
    expect(s.chats.kami.turn).toBeNull(); // no live activity line / Stop during the outage
    expect(s.chats.kami.lastTurn?.outcome).toBe("interrupted");
    f.setRunning(false);
    f.status("open");
    await new Promise((r) => setTimeout(r, 0));
    s = store.getState();
    expect(s.chats.kami.lastTurn?.outcome).toBe("interrupted"); // reconnect does not rewrite it to "done"
    expect(f.calls.filter((c) => c.op === "chat.send")).toHaveLength(0); // nothing resent
  });

  it("an offline bot's chat stops loading and carries the error", async () => {
    const f = fakeBridge();
    f.setOffline("friren");
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    await store.actions.selectBot("friren");
    const c = store.getState().chats.friren;
    expect(c.loaded).toBe(true);
    expect(c.openError).toMatch(/gateway could not start/);
  });

  it("ui actions", async () => {
    const f = fakeBridge();
    const store = createStore(f.bridge);
    store.actions.togglePanel();
    expect(store.getState().ui.panelOpen).toBe(true);
    store.actions.setTheme("light");
    expect(store.getState().ui.theme).toBe("light");
    store.actions.openSettings("providers");
    expect(store.getState().ui).toMatchObject({ view: "settings", settingsPage: "providers" });
    store.actions.closeSettings();
    expect(store.getState().ui.view).toBe("chat");
    store.actions.openSession("s1");
    expect(store.getState().ui).toMatchObject({ view: "session", session: "s1" });
    await store.actions.selectBot("kami");
    expect(store.getState().ui.view).toBe("chat");
    store.actions.openSession("s1");
    store.actions.openSession(null);
    expect(store.getState().ui).toMatchObject({ view: "chat", session: null });
  });

  it("only a room opened from its Kanban card keeps the board return bar", () => {
    const store = createStore(fakeBridge().bridge);
    store.actions.openRooms("r", { fromKanban: true });
    expect(store.getState().ui).toMatchObject({ view: "rooms", roomId: "r", roomFromKanban: true });
    const room = { room_id: "r", name: "Ops", members: ["kami", "friren"], disbanded: false };
    const refreshed = reduce(store.getState(), { type: "rooms.loaded", rooms: [room] });
    expect(refreshed.ui.roomFromKanban).toBe(true);
    const fallback = reduce(refreshed, { type: "rooms.loaded", rooms: [{ ...room, room_id: "other" }] });
    expect(fallback.ui).toMatchObject({ roomId: "other", roomFromKanban: false });

    // The sidebar can select even the same room again, or open the create form.
    store.actions.openRooms("r", { create: false });
    expect(store.getState().ui.roomFromKanban).toBe(false);
    store.actions.openRooms("r", { fromKanban: true });
    store.actions.openRooms(undefined, { create: true });
    expect(store.getState().ui).toMatchObject({ roomsCreating: true, roomFromKanban: false });
    store.actions.closeSettings();
    expect(store.getState().ui.view).toBe("chat");
  });

  it("a page's back returns where it was opened from: a session, through another page, else the chat", () => {
    const f = fakeBridge();
    const store = createStore(f.bridge);
    store.actions.openSession("s1");
    store.actions.openAutomations();
    store.actions.openPlugins("kami");
    store.actions.openSettings();
    store.actions.closeSettings();
    expect(store.getState().ui).toMatchObject({ view: "session", session: "s1" });
    store.actions.openSession(null);
    store.actions.openPlugins("kami");
    store.actions.closeSettings();
    expect(store.getState().ui.view).toBe("chat");
    // a session closed while the page was open: back lands on the chat
    store.actions.openSession("s1");
    store.actions.openSettings();
    store.actions.openSession(null);
    store.actions.openSettings();
    store.actions.closeSettings();
    expect(store.getState().ui.view).toBe("chat");
  });

  it("Reply there: the chip goes along as reply_to once, then clears; a turn end re-reads the places", async () => {
    const f = fakeBridge();
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    const a = away("e1", T0 / 1000 - 5, { place: "#og-dev", reply_target: "slack:C1:1794.5" });
    const chip = replyChipFor(a)!;
    expect(chip).toEqual({ session_id: "e1", source: "slack", place: "#og-dev", kind: "thread" });
    expect(replyChipFor(away("c1", 1, { source: "cron" }))).toBeNull();
    expect(replyChipFor(away("d1", 1, { source: "discord", reply_target: "discord:42" }))!.kind).toBe("channel");

    store.actions.setReplyTo(chip);
    expect(f.calls.filter((c) => c.op === "chat.send")).toHaveLength(0); // the chip alone sends nothing
    await store.actions.send("결과 요약해서 남겨줘");
    const sends = f.calls.filter((c) => c.op === "chat.send");
    expect(sends.map((c) => c.params)).toEqual([{ bot: "kami", text: "결과 요약해서 남겨줘", reply_to: "e1" }]);
    expect(store.getState().replyTo.kami).toBeNull();
    expect(store.getState().chats.kami.items.at(-1)).toMatchObject({ kind: "user", reply: { source: "slack", label: "#og-dev" } });

    const lists = () => f.calls.filter((c) => c.op === "elsewhere.list").length;
    const before = lists();
    f.emit({ event: "turn.end", bot: "kami", outcome: "done" });
    expect(lists()).toBe(before + 1);

    // the next message, without a chip, is plain
    await store.actions.send("there");
    expect(f.calls.filter((c) => c.op === "chat.send").at(-1)!.params).toEqual({ bot: "kami", text: "there" });
    f.emit({ event: "turn.end", bot: "kami", outcome: "done" });
    expect(lists()).toBe(before + 1);
  });
});

describe("SESSIONS chats in the same reducer", () => {
  it("a folder chat's events (tagged session) land under their own key and never move the bot's chat", () => {
    let s = reduce(initialState(), { type: "chat.opened", bot: "kami", res: opened(), now: T0 });
    const key = folderKey("kami", "f1");
    s = run(s, realTurn("kami").map((e) => ({ ...e, session: "f1" }) as BridgeEvent));
    s = reduce(s, { type: "event", ev: { event: "bot.status", bot: "kami", session: "f1", status: "online", running: true }, now: T0 });
    expect(s.chats[key].messages.map((m) => m.text)).toEqual(["`echo omher-probe` 결과 `omher-probe`가 출력됐고 exit code는 0입니다."]);
    expect(s.chats[key].lastTurn?.steps.map((x) => x.detail)).toEqual(["echo omher-probe"]);
    expect(s.chats.kami.items.filter((i) => i.kind !== "user")).toEqual([]); // the bot's own chat is untouched
    expect(s.chats.kami.turn).toBeNull();
  });

  it("answers on a session chat go to its route, not to the bridge's main chat", async () => {
    const f = fakeBridge();
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    const got: string[] = [];
    setChatRoute("agent:s9", {
      label: "Claude Code · app",
      open: () => undefined,
      send: async () => undefined,
      interrupt: async () => undefined,
      approve: async (id, choice) => void got.push(`${id}:${choice}`),
      clarify: async (id, a) => void got.push(`${id}=${a}`),
    });
    store.dispatch({ type: "event", ev: { event: "approval.request", bot: "agent:s9", request_id: "r1", title: "Run this command?", command: "rm -rf build", choices: ["deny", "once", "session"] }, now: T0 });
    await store.actions.respondApproval("r1", "session", "agent:s9");
    expect(got).toEqual(["r1:session"]);
    expect(f.calls.some((c) => c.op === "approval.respond")).toBe(false);
    expect(store.getState().chats["agent:s9"].items.find((i) => i.kind === "approval")).toMatchObject({ resolved: "session" });
    // a closed session refuses instead of answering the bot's main chat
    setChatRoute("agent:s9", null);
    expect(chatRoute("agent:s9")).toBeUndefined();
    store.dispatch({ type: "event", ev: { event: "approval.request", bot: "agent:s9", request_id: "r2", title: "t", command: "c", choices: ["once"] }, now: T0 });
    await store.actions.respondApproval("r2", "once", "agent:s9");
    expect(f.calls.some((c) => c.op === "approval.respond")).toBe(false);
    expect(store.getState().lastError).toMatch(/ended/);
  });

  it("losing the bridge ends Hermes chats' turns but not a shell agent chat's", async () => {
    const f = fakeBridge();
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    store.dispatch({ type: "event", ev: { event: "turn.start", bot: "agent:s1" }, now: T0 });
    f.emit({ event: "turn.start", bot: "kami", session: "f1" });
    f.status("closed");
    const s = store.getState();
    expect(s.chats["agent:s1"].turn).not.toBeNull();
    expect(s.chats[folderKey("kami", "f1")].turn).toBeNull();
  });
});

// The real fan-out turn on kami (bridge/tests/fixtures/real-subagent-turn.json), as the bridge's subagent events:
// the parent's turn ends before the two children report back.
describe("subagent events: one fan-out per delegate_task, one row per subagent", () => {
  const bot = "kami";
  const g0 = "Run the shell command `date +%F` in the terminal exactly once and return its exact stdout";
  const g1 = "Run the shell command `uname -s` in the terminal exactly once and return its exact stdout";
  const sub = (id: string, index: number, goal: string, state: string, extra: Record<string, unknown> = {}) =>
    ({ event: "subagent", bot, id, index, count: 2, goal, model: "claude-fable-5-2", state, ...extra }) as BridgeEvent;
  const d = { delegation: "deleg_40dc82e8" };
  const turn: BridgeEvent[] = [
    { event: "turn.start", bot },
    { event: "tool.start", bot, tool_id: "t1", name: "delegate_task", detail: "2 tasks" },
    sub("sa-0", 0, g0, "queued"),
    sub("sa-1", 1, g1, "queued"),
    sub("sa-0", 0, g0, "running", d),
    sub("sa-1", 1, g1, "running", d),
    { event: "tool.end", bot, tool_id: "t1", name: "delegate_task", ok: true, ms: 98 },
    sub("sa-1", 1, g1, "thinking", d),
    sub("sa-1", 1, g1, "running", { ...d, tool: "terminal", step: "uname -s" }),
    { event: "message", bot, id: "m1", text: "Both are on it." },
    { event: "turn.end", bot, outcome: "done" },
    sub("sa-1", 1, g1, "done", { ...d, summary: "Darwin", seconds: 6.1 }),
    sub("sa-0", 0, g0, "done", { ...d, summary: "2026-11-11", seconds: 8.8 }),
  ];
  const fanouts = (s: AppState) => s.chats[bot].items.flatMap((i) => (i.kind === "activity" ? i.turn.fanouts ?? [] : []));

  it("masks command previews before displaying or remembering a child step", () => {
    const ev = sub("sa-1", 1, g1, "running", { ...d, tool: "terminal", step: "token=example " + "a".repeat(160) });
    const child = fanouts(run(initialState(), [...turn.slice(0, 6), ev]))[0].subs[1];
    expect(child.step).toMatch(/^token=•••• a+…$/);
    expect(child.step).toHaveLength(120);
    expect(child.steps?.[0].text).toBe(child.step);
  });

  it("groups the children into one fan-out of the turn that started them, also after that turn ended", () => {
    const s = run(initialState(), turn);
    const f = fanouts(s);
    expect(f).toHaveLength(1);
    expect(f[0].delegation).toBe("deleg_40dc82e8");
    expect(f[0].subs.map((x) => [x.id, x.state, x.summary, x.seconds])).toEqual([
      ["sa-0", "done", "2026-11-11", 8.8],
      ["sa-1", "done", "Darwin", 6.1],
    ]);
    // the late events open no second turn and touch no new activity row
    expect(s.chats[bot].items.filter((i) => i.kind === "activity")).toHaveLength(1);
    expect(s.chats[bot].turn).toBeNull();
  });

  it("keeps the current step while running and drops it for the result line when done", () => {
    const mid = run(initialState(), turn.slice(0, 9));
    const row = fanouts(mid)[0].subs[1];
    expect([row.state, row.tool, row.step]).toEqual(["running", "terminal", "uname -s"]);
    const end = fanouts(run(initialState(), turn))[0].subs[1];
    expect([end.step, end.tool, end.summary]).toEqual([undefined, undefined, "Darwin"]);
  });

  it("two delegate_task calls in one turn are two fan-outs; a late running event never revives a finished child", () => {
    const second = [
      sub("sb-0", 0, "Second wave A", "queued"),
      sub("sb-1", 1, "Second wave B", "queued"),
      sub("sb-0", 0, "Second wave A", "running", { delegation: "deleg_2" }),
    ];
    const s = run(initialState(), [...turn.slice(0, 9), ...second, sub("sa-1", 1, g1, "done", d), sub("sa-1", 1, g1, "running", d)]);
    const f = fanouts(s);
    expect(f.map((x) => x.subs.map((r) => r.id))).toEqual([["sa-0", "sa-1"], ["sb-0", "sb-1"]]);
    expect(f[0].subs[1].state).toBe("done");
  });

  it("a second turn's fan-out with the same subagent ids lands in that turn, by its delegation id", () => {
    const again: BridgeEvent[] = [
      { event: "turn.start", bot },
      { event: "tool.start", bot, tool_id: "t2", name: "delegate_task", detail: "2 tasks" },
      sub("sa-0", 0, g0, "queued"),
      sub("sa-1", 1, g1, "queued"),
      sub("sa-0", 0, g0, "running", { delegation: "deleg_second" }),
      sub("sa-1", 1, g1, "running", { delegation: "deleg_second" }),
      { event: "turn.end", bot, outcome: "done" },
      sub("sa-0", 0, g0, "done", { delegation: "deleg_second", summary: "again", seconds: 1 }),
    ];
    const s = run(initialState(), [...turn, ...again]);
    const turns = s.chats[bot].items.flatMap((i) => (i.kind === "activity" ? [i.turn] : []));
    expect(turns.map((t) => t.fanouts?.map((f) => [f.delegation, f.subs.map((r) => r.state).join(",")]))).toEqual([
      [["deleg_40dc82e8", "done,done"]],
      [["deleg_second", "done,running"]],
    ]);
  });

  it("a subagent event with no turn to take it (chat opened afterwards) changes nothing", () => {
    const s0 = run(initialState(), [{ event: "message", bot, id: "m0", text: "hi" }]);
    expect(run(s0, [sub("sa-9", 0, "x", "running", d)])).toBe(s0);
  });

  it("a subagent's file edit keeps its change per file; said again when it ran, it takes the final change", () => {
    const file = (lines: string[]) => ({ path: "calc.py", kind: "update" as const, lines, added: lines.filter((l) => l[0] === "+").length, removed: 0 });
    const asked = file(["@@ -6 +6,3 @@", "     return a - b", "+def mul(a, b):"]);
    const ran = file(["@@ -6 +6,5 @@", "     return a - b", "+", "+", "+def mul(a, b):", "+    return a * b"]);
    const s = run(initialState(), [
      ...turn.slice(0, 9),
      sub("sa-1", 1, g1, "running", { ...d, tool: "patch", step: "calc.py +4", diff: [asked] }),
      sub("sa-1", 1, g1, "running", { ...d, tool: "patch", step: "calc.py +4", diff: [ran] }),
    ]);
    const steps = fanouts(s)[0].subs[1].steps ?? [];
    expect(steps.map((x) => [x.text, x.diff?.[0]?.lines.length])).toEqual([
      ["uname -s", undefined],
      ["calc.py +4", 6],
    ]);
  });
});

describe("clarify keeps the words written before the question", () => {
  const bot = "default";
  const asked = (): BridgeEvent[] => [
    { event: "turn.start", bot },
    { event: "delta", bot, text: "적용 전에 이렇게 바뀝니다.\n\n1) 별칭 6개 추가" },
    { event: "tool.start", bot, tool_id: "t-ask", name: "clarify", detail: "적용할까요?" },
    { event: "clarify.request", bot, request_id: "c-1", question: "적용할까요?" },
  ];

  it("shows that commentary as its own row above the card", () => {
    const s = run(initialState(), asked());
    expect(s.chats[bot].items.map((i) => i.kind)).toEqual(["activity", "assistant", "clarify"]);
    const note = s.chats[bot].items[1];
    expect(note.kind === "assistant" && note.text).toBe("적용 전에 이렇게 바뀝니다.\n\n1) 별칭 6개 추가");
  });

  it("keeps it out of the answer once the turn resumes and ends", () => {
    const s = run(initialState(), [
      ...asked(),
      { event: "delta", bot, text: "고맙습니다." },
      { event: "message", bot, id: "m-2", text: "고맙습니다." },
      { event: "turn.end", bot, outcome: "done" },
    ]);
    const texts = s.chats[bot].items.flatMap((i) => (i.kind === "assistant" ? [i.text] : []));
    expect(texts).toEqual(["적용 전에 이렇게 바뀝니다.\n\n1) 별칭 6개 추가", "고맙습니다."]);
  });
});

describe("a reopened chat keeps the words before a question once", () => {
  it.each([false, true])("drops the live copy when the history carries the same row (interim=%s)", (interim) => {
    const note = "적용 전에 이렇게 바뀝니다.\n\n1) 별칭 6개 추가";
    let s = reduce(initialState(), { type: "chat.opened", bot: "kami", res: opened(), now: T0 - 1000 });
    s = run(s, [
      { event: "turn.start", bot: "kami" },
      { event: "delta", bot: "kami", text: note },
      ...(interim ? [{ event: "progress", bot: "kami", id: "progress-ask", text: note, already_streamed: true } as const] : []),
      { event: "tool.start", bot: "kami", tool_id: "t-ask", name: "clarify", detail: "적용할까요?" },
      { event: "clarify.request", bot: "kami", request_id: "c-1", question: "적용할까요?" },
    ]);
    const said = (x: AppState) => x.chats.kami.items.flatMap((i) => (i.kind === "assistant" || i.kind === "progress" ? [i.text] : []));
    expect(said(s)).toEqual([note]);
    // an older bridge: the history has no such row, the live copy stays
    const old = reduce(s, { type: "chat.opened", bot: "kami", res: opened({ running: true }), now: T0 + 5000 });
    expect(said(old)).toEqual([note]);
    // this bridge: the history carries the row, shown once
    const msgs = [...opened().messages, { id: "a1", role: "assistant" as const, text: note, ts: T0 / 1000 + 0.5 }];
    const again = reduce(s, { type: "chat.opened", bot: "kami", res: opened({ running: true, messages: msgs }), now: T0 + 5000 });
    expect(said(again)).toEqual([note]);
  });
});

describe("the answered-interview line", () => {
  it("is built from an i18n key in every language, never English-only", async () => {
    const { t } = await import("../i18n");
    for (const l of ["en", "ko", "zh", "ja"] as const) {
      const line = t("card.givenOfTotal", { given: "2", n: "3" }, l);
      expect(line).toContain("2");
      expect(line).toContain("3");
      if (l !== "en") expect(line).not.toContain(" of ");
    }
  });
});

describe("chatTarget: where a chat key's words go", () => {
  it("a main chat, a local bot's thread, and an SSH bot's thread (`<peer>:<name>`) by the known bot names", () => {
    const known = ["kami", "p1:kami", "p1"];
    expect(chatTarget("kami", known)).toEqual({ bot: "kami" });
    expect(chatTarget("p1:kami", known)).toEqual({ bot: "p1:kami" });
    expect(chatTarget("fold:kami:t1", known)).toEqual({ bot: "kami", session: "t1" });
    expect(chatTarget("fold:p1:kami:t1", known)).toEqual({ bot: "p1:kami", session: "t1" });
  });

  it("a session id may hold colons; an unknown bot falls back to a local name (no colon)", () => {
    expect(chatTarget("fold:p1:kami:a:b", ["p1:kami"])).toEqual({ bot: "p1:kami", session: "a:b" });
    expect(chatTarget("fold:kami:a:b", ["kami"])).toEqual({ bot: "kami", session: "a:b" });
    expect(chatTarget("fold:kami:t1")).toEqual({ bot: "kami", session: "t1" });
    expect(chatTarget(folderKey("p1:kami", "t1"), ["p1:kami"])).toEqual({ bot: "p1:kami", session: "t1" });
  });
});
