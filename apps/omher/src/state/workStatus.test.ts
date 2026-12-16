// Work status at a glance: the done mark a turn's end leaves (and what clears it), stall detection, and the
// overview's working / quiet counts.
import { describe, expect, it } from "vitest";
import { initialState, reduce, type AppState } from "./store";
import { lang, setLang } from "../i18n";
import type { BridgeEvent } from "../lib/protocol";
import { nowView } from "../chat/parts/NowLine";
import { doneMark, doneNow, isStalled, nextWorking, quietMinutes, sleptFor, STALL_MS, workCounts, workingBots } from "./workStatus";

const T0 = 1_800_000_000_000;
const ev = (s: AppState, e: Record<string, unknown>, now: number, bot = "kami") => reduce(s, { type: "event", ev: { bot, ...e } as BridgeEvent, now });
const bots = (s: AppState): AppState => reduce(s, {
  type: "bots",
  bots: ["kami", "friren", "lin"].map((name) => ({ name, display_name: name, status: "online", running: false })) as never,
});
/** kami open on screen; friren and lin in the background. */
const base = () => reduce(bots(initialState()), { type: "select", bot: "kami" });
/** base() with the bridge connected (a later close is an outage). */
const online = () => reduce(base(), { type: "conn", status: "open", now: T0 });
const tool = (s: AppState, id: string, now: number, bot = "friren") => ev(s, { event: "tool.start", tool_id: id, name: "terminal", detail: "ls" }, now, bot);
const toolEnd = (s: AppState, id: string, now: number, bot = "friren") => ev(s, { event: "tool.end", tool_id: id, name: "terminal", ok: true, ms: 10 }, now, bot);

describe("done mark", () => {
  it("a background chat's turn end leaves ✓ with its length until the chat is opened", () => {
    let s = ev(base(), { event: "turn.start" }, T0, "friren");
    s = tool(s, "t1", T0 + 1000);
    s = toolEnd(s, "t1", T0 + 2000);
    s = ev(s, { event: "turn.end", outcome: "done" }, T0 + 252_000, "friren");
    const d = s.chats.friren.lastDone!;
    expect(d).toMatchObject({ at: T0 + 252_000, ms: 252_000, outcome: "done" });
    expect(doneMark(s.chats.friren, T0 + 260_000)).toMatchObject({ outcome: "done" });
    // at most 30 minutes after the end
    expect(doneMark(s.chats.friren, T0 + 252_000 + 30 * 60_000)).toBeNull();
    s = reduce(s, { type: "select", bot: "friren" });
    expect(doneMark(s.chats.friren, T0 + 260_000)).toBeNull();
  });

  it("an interrupted or failed end is marked with its outcome", () => {
    let s = ev(base(), { event: "turn.start" }, T0, "friren");
    s = ev(s, { event: "turn.end", outcome: "error", error: "boom" }, T0 + 9_000, "friren");
    expect(doneMark(s.chats.friren, T0 + 10_000)?.outcome).toBe("error");
    s = ev(s, { event: "turn.start" }, T0 + 20_000, "lin");
    s = ev(s, { event: "turn.end", outcome: "interrupted" }, T0 + 30_000, "lin");
    expect(doneMark(s.chats.lin, T0 + 31_000)?.outcome).toBe("interrupted");
  });

  it("a quick reply with no steps leaves none and clears an older mark", () => {
    let s = ev(base(), { event: "turn.start" }, T0, "friren");
    s = ev(s, { event: "turn.end", outcome: "done" }, T0 + 60_000, "friren");
    expect(doneMark(s.chats.friren, T0 + 61_000)).not.toBeNull();
    s = ev(s, { event: "turn.start" }, T0 + 70_000, "friren");
    s = ev(s, { event: "turn.end", outcome: "done" }, T0 + 71_500, "friren");
    expect(s.chats.friren.lastDone).toBeUndefined();
    expect(doneMark(s.chats.friren, T0 + 72_000)).toBeNull();
  });

  it("the chat on screen gets no sidebar mark, only the 6 s Done moment", () => {
    let s = ev(base(), { event: "turn.start" }, T0);
    s = ev(s, { event: "turn.end", outcome: "done" }, T0 + 10_000);
    expect(doneMark(s.chats.kami, T0 + 11_000)).toBeNull();
    expect(doneNow(s.chats.kami, T0 + 11_000)?.ms).toBe(10_000);
    expect(doneNow(s.chats.kami, T0 + 16_000)).toBeNull();
  });

  it("a thread keeps its own mark under its own key; opening the main chat does not clear it", () => {
    const key = "fold:friren:th1";
    let s = ev(base(), { event: "turn.start", session: "th1" }, T0, "friren");
    s = ev(s, { event: "turn.end", outcome: "done", session: "th1" }, T0 + 5_000, "friren");
    expect(doneMark(s.chats[key], T0 + 6_000)?.ms).toBe(5_000);
    expect(s.chats.friren?.lastDone).toBeUndefined();
    s = reduce(s, { type: "select", bot: "friren" });
    expect(doneMark(s.chats[key], T0 + 6_000)).not.toBeNull();
    s = reduce(s, { type: "ui.thread", bot: "friren", thread: "th1" });
    expect(doneMark(s.chats[key], T0 + 6_000)).toBeNull();
  });

  it("a chat.open that finds the turn over records the end", () => {
    let s = ev(base(), { event: "turn.start" }, T0, "friren");
    s = reduce(s, {
      type: "chat.opened",
      bot: "friren",
      res: { session_id: "s", messages: [], running: false, model: "m", provider: "p", reasoning: "" } as never,
      now: T0 + 40_000,
    });
    expect(doneMark(s.chats.friren, T0 + 41_000)).toMatchObject({ outcome: "done", ms: 40_000 });
  });

  it("a turn that finished during a bridge outage gets its mark on the reopen, like a normal end", () => {
    const opened = (s: AppState, messages: unknown[], now: number) => reduce(s, {
      type: "chat.opened",
      bot: "friren",
      res: { session_id: "s", messages, running: false, model: "m", provider: "p", reasoning: "" } as never,
      now,
    });
    const reply = (at: number) => [{ id: "r1", role: "assistant", ts: at / 1000, text: "Finished during the outage" }];
    let s = tool(ev(online(), { event: "turn.start" }, T0, "friren"), "t1", T0 + 1000);
    s = reduce(s, { type: "conn", status: "closed", now: T0 + 9_000 });
    expect(s.chats.friren.lastDone).toBeUndefined();
    s = opened(reduce(s, { type: "conn", status: "open", now: T0 + 11_000 }), reply(T0 + 10_000), T0 + 12_000);
    expect(s.chats.friren.lastTurn?.outcome).toBe("done");
    expect(doneMark(s.chats.friren, T0 + 13_000)).toMatchObject({ outcome: "done", ms: 10_000, at: T0 + 10_000 });
    // the same 3 s / no-steps rule: a quick reply cut off by the outage leaves none
    let q = ev(online(), { event: "turn.start" }, T0, "lin");
    q = reduce(q, { type: "conn", status: "closed", now: T0 + 1_000 });
    q = reduce(q, {
      type: "chat.opened",
      bot: "lin",
      res: { session_id: "s", messages: reply(T0 + 2_000), running: false, model: "m", provider: "p", reasoning: "" } as never,
      now: T0 + 5_000,
    });
    expect(q.chats.lin.lastTurn?.outcome).toBe("done");
    expect(doneMark(q.chats.lin, T0 + 6_000)).toBeNull();
  });
});

describe("isStalled", () => {
  const running = () => ev(base(), { event: "turn.start" }, T0, "friren");

  it("quiet only after STALL_MS with no event", () => {
    const s = running();
    expect(isStalled(s.chats.friren, T0 + STALL_MS - 1)).toBe(false);
    expect(isStalled(s.chats.friren, T0 + STALL_MS)).toBe(true);
    expect(quietMinutes(s.chats.friren, T0 + STALL_MS + 59_000)).toBe(3);
  });

  it("any new event clears it", () => {
    let s = running();
    s = ev(s, { event: "delta", text: "hi" }, T0 + 170_000, "friren");
    expect(isStalled(s.chats.friren, T0 + STALL_MS + 1)).toBe(false);
    expect(isStalled(s.chats.friren, T0 + 170_000 + STALL_MS)).toBe(true);
  });

  it("a replayed delta of a sealed segment is no news: the quiet turn stays quiet", () => {
    let s = ev(running(), { event: "progress", id: "seg1", text: "Sealed words", already_streamed: false }, T0 + 1000, "friren");
    const quiet = T0 + 1000 + STALL_MS;
    expect(isStalled(s.chats.friren, quiet)).toBe(true);
    const before = s.chats.friren.turn!.streaming;
    s = ev(s, { event: "delta", segment_id: "seg1", text: "replayed old segment" }, quiet, "friren");
    expect(s.chats.friren.turn!.streaming).toBe(before);
    expect(isStalled(s.chats.friren, quiet)).toBe(true);
    // a new delta is news
    s = ev(s, { event: "delta", text: "new words" }, quiet + 1000, "friren");
    expect(isStalled(s.chats.friren, quiet + 1000)).toBe(false);
  });

  it("a reconnect during a long tool: the turn found running is not quiet until its first event", () => {
    let s = tool(ev(online(), { event: "turn.start" }, T0, "friren"), "t1", T0 + 1000);
    s = reduce(s, { type: "conn", status: "closed", now: T0 + 2000 });
    s = reduce(s, { type: "conn", status: "open", now: T0 + 3000 });
    const open = (running: boolean, now: number) => ({
      type: "chat.opened" as const,
      bot: "friren",
      res: { session_id: "s", messages: [], running, model: "m", provider: "p", reasoning: "" } as never,
      now,
    });
    s = reduce(s, open(true, T0 + 3000));
    expect(s.chats.friren.turn).toBeTruthy();
    expect(isStalled(s.chats.friren, T0 + 10 * STALL_MS)).toBe(false);
    // its first event says what runs: from then on the quiet clock counts as usual
    s = ev(s, { event: "status", text: "thinking" }, T0 + 20_000, "friren");
    expect(isStalled(s.chats.friren, T0 + 20_000 + STALL_MS)).toBe(true);
  });

  it("a reconnect to a silent model turn (no tool was running at the drop) still goes quiet after STALL_MS", () => {
    let s = ev(online(), { event: "turn.start" }, T0, "friren");
    s = reduce(s, { type: "conn", status: "closed", now: T0 + 2000 });
    s = reduce(s, { type: "conn", status: "open", now: T0 + 3000 });
    s = reduce(s, {
      type: "chat.opened",
      bot: "friren",
      res: { session_id: "s", messages: [], running: true, model: "m", provider: "p", reasoning: "" } as never,
      now: T0 + 3000,
    });
    expect(s.chats.friren.turn).toBeTruthy();
    expect(isStalled(s.chats.friren, T0 + 3000 + STALL_MS - 1)).toBe(false);
    expect(isStalled(s.chats.friren, T0 + 3000 + STALL_MS)).toBe(true);
    expect(isStalled(s.chats.friren, T0 + 3_600_000)).toBe(true);
  });

  it("bare thinking heartbeats (no text, label already Thinking) keep the turn out of quiet", () => {
    let s = ev(running(), { event: "thinking" }, T0 + 1000, "friren");
    s = ev(s, { event: "thinking" }, T0 + 100_000, "friren");
    expect(isStalled(s.chats.friren, T0 + 182_000)).toBe(false);
    expect(isStalled(s.chats.friren, T0 + 100_000 + STALL_MS)).toBe(true);
  });

  it("a running tool step is not stalled", () => {
    let s = tool(running(), "t1", T0 + 1000);
    expect(isStalled(s.chats.friren, T0 + 10 * STALL_MS)).toBe(false);
    s = toolEnd(s, "t1", T0 + 2000);
    expect(isStalled(s.chats.friren, T0 + 2000 + STALL_MS)).toBe(true);
  });

  it("an open ask is not stalled", () => {
    const s = ev(running(), { event: "approval.request", request_id: "r1", title: "Allow?", command: "rm x", choices: ["once", "deny"] }, T0 + 1000, "friren");
    expect(isStalled(s.chats.friren, T0 + 10 * STALL_MS)).toBe(false);
  });

  it("after the machine sleeps, a running turn is not quiet until STALL_MS after it wakes", () => {
    // friren runs; kami's turn ended before the sleep; the machine sleeps an hour
    let s = ev(ev(running(), { event: "turn.start" }, T0), { event: "turn.end", outcome: "done" }, T0 + 1000);
    const woke = T0 + 3_600_000;
    expect(isStalled(s.chats.friren, woke)).toBe(true);
    s = reduce(s, { type: "woke", now: woke });
    expect(isStalled(s.chats.friren, woke + 1000)).toBe(false);
    expect(isStalled(s.chats.friren, woke + STALL_MS)).toBe(true);
    // a chat with no running turn is left alone
    expect(s.chats.kami?.lastEventAt).toBe(running().chats.kami?.lastEventAt);
  });

  it("sleep is the wall clock running ahead of the monotonic one, by at least a minute", () => {
    expect(sleptFor(15_000, 15_000)).toBe(0);
    // a timer throttled in a hidden window: both clocks moved alike
    expect(sleptFor(600_000, 599_990)).toBe(0);
    expect(sleptFor(15_000 + 59_000, 15_000)).toBe(0);
    expect(sleptFor(3_615_000, 15_000)).toBe(3_600_000);
  });

  it("no turn: never stalled", () => {
    const s = ev(running(), { event: "turn.end", outcome: "done" }, T0 + 1000, "friren");
    expect(isStalled(s.chats.friren, T0 + 10 * STALL_MS)).toBe(false);
  });
});

describe("overview", () => {
  it("counts bots whose main chat or a thread runs; quiet when all their running chats stalled", () => {
    let s = ev(base(), { event: "turn.start" }, T0, "friren");
    s = reduce(s, { type: "threads", bot: "lin", threads: [{ thread: "th1", title: "x", started_at: 1 }] as never });
    s = ev(s, { event: "turn.start", session: "th1" }, T0 + 200_000, "lin");
    const order = ["kami", "friren", "lin"];
    const list = workingBots(s, order, T0 + 200_000);
    expect(list.map((w) => [w.bot, w.keys, w.quiet])).toEqual([
      ["friren", ["friren"], true],
      ["lin", ["fold:lin:th1"], false],
    ]);
    expect(workCounts(list)).toEqual({ working: 1, quiet: 1 });
    expect(nextWorking(list, "kami")?.bot).toBe("friren");
    expect(nextWorking(list, "friren")?.bot).toBe("lin");
    expect(nextWorking(list, "fold:lin:th1")?.bot).toBe("friren");
    expect(workingBots(base(), order, T0)).toEqual([]);
  });
});

// NowLine's words (src/chat/parts/NowLine.tsx `nowView`): hidden while the live activity is in view; the step (and a
// running tool's own time) when it is not; "No news for 3m" while quiet; "Done · 4m 12s" for 6 s after the end.
describe("NowLine nowView", () => {
  const k = (s: AppState, e: Record<string, unknown>, now: number) => ev(s, e, now, "kami");
  const start = () => k(base(), { event: "turn.start" }, T0);

  it("hidden while the live activity is in view; the step when it is not", () => {
    const s = k(start(), { event: "tool.start", tool_id: "t1", name: "read_file", detail: "gateway.log" }, T0 + 2_000);
    expect(nowView(s.chats.kami, T0 + 5_000, true)).toBeNull();
    // the activity line's verb without its path, timed from the step's start
    expect(nowView(s.chats.kami, T0 + 40_000, false)).toEqual({ kind: "live", verb: "Reading", ms: 38_000 });
  });

  it("shows the latest active action without arguments and drops its label when the step ends", () => {
    let s = k(start(), { event: "tool.start", tool_id: "t1", name: "terminal", label: "Checking the build", detail: "pnpm build" }, T0 + 1_000);
    s = k(s, { event: "tool.start", tool_id: "t2", name: "web_search", detail: "query for this project" }, T0 + 2_000);
    expect(nowView(s.chats.kami, T0 + 3_000, false)).toEqual({ kind: "live", verb: "Searching the web", ms: 1_000 });
    s = k(s, { event: "tool.end", tool_id: "t2", name: "web_search", ok: true }, T0 + 4_000);
    expect(nowView(s.chats.kami, T0 + 5_000, false)).toEqual({ kind: "live", verb: "Checking the build", ms: 4_000 });
    s = toolEnd(s, "t1", T0 + 6_000, "kami");
    expect(nowView(s.chats.kami, T0 + 7_000, false)).toEqual({ kind: "live", verb: "Working…", ms: 7_000 });
    s = k(s, { event: "status", text: "Retrying the model" }, T0 + 8_000);
    expect(nowView(s.chats.kami, T0 + 9_000, false)).toMatchObject({ verb: "Retrying the model" });
  });

  it("a retry supersedes an ongoing action, a path falls back to the safe verb", () => {
    let s = k(start(), { event: "tool.start", tool_id: "t1", name: "read_file", detail: "report" }, T0 + 100);
    s = k(s, { event: "status", text: "Retrying the connection" }, T0 + 200);
    expect(nowView(s.chats.kami, T0 + 300, false)).toMatchObject({ verb: "Retrying the connection" });
    s = k(s, { event: "status", text: "Reading /private/workspace/file" }, T0 + 400);
    expect(nowView(s.chats.kami, T0 + 500, false)).toMatchObject({ verb: "Reading" });
  });

  it("keeps a tool's original path private after a diff changes the step detail", () => {
    let s = k(start(), { event: "tool.start", tool_id: "t1", name: "patch", detail: "/tmp/work/src/file.ts" }, T0 + 1_000);
    s = k(s, { event: "tool.diff", tool_id: "t1", files: [{ path: "src/file.ts", added: 3, lines: [] }] }, T0 + 2_000);
    expect(nowView(s.chats.kami, T0 + 3_000, false)).toEqual({ kind: "live", verb: "Editing", ms: 2_000 });
  });

  it("no step yet: the activity line's placeholder, timed from the turn's start", () => {
    expect(nowView(start().chats.kami, T0 + 3_000, false)).toMatchObject({ kind: "live", verb: "Working…", ms: 3_000 });
  });

  it("scrolled up with an interim progress note: shows the latest note's first line instead of generic Working…", () => {
    const s = k(
      k(start(), { event: "progress", id: "p1", text: "First interim step.", already_streamed: false }, T0 + 1_000),
      { event: "progress", id: "p2", text: "- Re-running crop script\nThen launching dag-ulw.", already_streamed: false },
      T0 + 2_000,
    );
    expect(nowView(s.chats.kami, T0 + 4_000, true)).toBeNull();
    expect(nowView(s.chats.kami, T0 + 4_000, false)).toMatchObject({ kind: "live", verb: "Re-running crop script", ms: 4_000 });
  });

  it("quiet shows even with the live line in view; a running tool is never quiet", () => {
    const s = start();
    expect(nowView(s.chats.kami, T0 + STALL_MS, true)).toMatchObject({ kind: "quiet", text: "No news for 3m — still waiting on the model" });
    const tool = k(s, { event: "tool.start", tool_id: "t1", name: "terminal", detail: "sleep 600" }, T0 + 1_000);
    expect(nowView(tool.chats.kami, T0 + 2 * STALL_MS, true)).toBeNull();
    expect(nowView(tool.chats.kami, T0 + 2 * STALL_MS, false)?.kind).toBe("live");
  });

  it("an open approval: the waiting state (the activity line's static dot), never the working spinner", () => {
    const s = k(tool(start(), "t1", T0 + 500, "kami"), { event: "approval.request", request_id: "r1", title: "Allow?", command: "rm x", choices: ["once", "deny"] }, T0 + 1_000);
    expect(s.chats.kami.turn?.toolStatus).toBe(false);
    expect(nowView(s.chats.kami, T0 + 5_000, false)).toMatchObject({ kind: "live", waiting: true, verb: "Waiting for approval" });
    // answered: working again
    const after = reduce(s, { type: "approval.resolved", bot: "kami", request_id: "r1", choice: "once" } as never);
    expect(after.chats.kami.turn?.toolStatus).toBe(true);
    expect(nowView(after.chats.kami, T0 + 6_000, false)).toEqual({ kind: "live", verb: "Running a command", ms: 5_500 });
  });

  it("a later status event cannot hide a question still waiting for the person", () => {
    let s = k(start(), { event: "clarify.request", request_id: "q1", question: "Which?", choices: ["A", "B"] }, T0 + 1_000);
    s = k(s, { event: "status", text: "Still here" }, T0 + 2_000);
    expect(nowView(s.chats.kami, T0 + 3_000, false)).toMatchObject({ kind: "live", waiting: true, verb: "Waiting for your answer" });
  });

  it("only shows a clean finish away from the bottom, for 6 s", () => {
    const s = k(k(start(), { event: "tool.start", tool_id: "t1", name: "terminal", detail: "ls" }, T0 + 1_000), { event: "turn.end", outcome: "done" }, T0 + 252_000);
    expect(nowView(s.chats.kami, T0 + 253_000, true)).toBeNull();
    expect(nowView(s.chats.kami, T0 + 253_000, false)).toMatchObject({ kind: "done", tone: "ok", text: "Done · 4m 12s" });
    expect(nowView(s.chats.kami, T0 + 258_000, false)).toBeNull();
    const failed = k(start(), { event: "turn.end", outcome: "error" }, T0 + 9_000);
    expect(nowView(failed.chats.kami, T0 + 10_000, true)).toMatchObject({ kind: "done", outcome: "error", tone: "bad", text: "Failed · 9s" });
  });

  it("a normal response with failed steps reports the count even without error output or after a later success", () => {
    let s = start();
    for (const [i, ok] of [false, false, true].entries()) {
      const id = `t${i}`;
      s = tool(s, id, T0 + i * 1_000 + 100, "kami");
      s = k(s, { event: "tool.end", tool_id: id, name: "terminal", ok, ms: 100 }, T0 + i * 1_000 + 200);
    }
    s = k(s, { event: "turn.end", outcome: "done" }, T0 + 4_000);
    expect(s.chats.kami.lastDone).toMatchObject({ outcome: "done", failedSteps: 2 });
    const before = lang();
    try {
      for (const [language, text] of [
        ["en", "Response ended · 2 steps failed"],
        ["ko", "응답 종료 · 단계 실패 2건"],
        ["ja", "応答終了 · 2 ステップ失敗"],
        ["zh", "回复结束 · 2 个步骤失败"],
      ] as const) {
        setLang(language);
        expect(nowView(s.chats.kami, T0 + 5_000, true)).toEqual({ kind: "done", outcome: "done", tone: "warn", text });
      }
    } finally {
      setLang(before);
    }
    expect(nowView({ ...s.chats.kami, bgWaiting: 1 }, T0 + 5_000, true)).toBeNull();
    s = k(s, { event: "turn.start" }, T0 + 6_000);
    s = k(s, { event: "turn.end", outcome: "done" }, T0 + 10_000);
    expect(nowView(s.chats.kami, T0 + 11_000, false)).toMatchObject({ tone: "ok", text: "Done · 4s" });
  });

  it("response errors and stops take precedence over a failed step, even with a late tool end", () => {
    const failed = k(tool(start(), "t1", T0 + 500, "kami"), { event: "tool.end", tool_id: "t1", name: "terminal", ok: false }, T0 + 1_000);
    const finish = (outcome: string) => k(tool(failed, "t2", T0 + 2_000, "kami"), { event: "turn.end", outcome }, T0 + 4_000);
    const view = (s: AppState) => nowView(s.chats.kami, T0 + 5_000, false);
    expect(view(finish("done"))).toMatchObject({ tone: "warn", text: "Response ended · 1 step failed" });
    expect(view(finish("error"))).toMatchObject({ tone: "bad", text: "Failed · 4s" });
    expect(view(finish("ended"))).toMatchObject({ tone: "stopped", text: "Ended after 4s" });
    const stopped = k(finish("interrupted"), { event: "tool.end", tool_id: "t2", name: "terminal", ok: false, ms: 2_500 }, T0 + 4_500);
    expect(stopped.chats.kami.lastDone?.failedSteps).toBe(1);
    expect(view(stopped)).toMatchObject({ tone: "stopped", text: "Stopped · 4s" });
  });
});
