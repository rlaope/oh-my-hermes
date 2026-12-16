import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { BridgeEvent, Msg, WorkLog } from "../../lib/protocol";
import { initialState, reduce, selectAsks, selectTimeline, type AppState } from "../../state/store";
import { openAskKind } from "../../state/workStatus";
import { t } from "../../i18n";
import { awaitingFirstToken } from "./Typing";
import Activity, { StepRow } from "../activity/Activity.slot";
import { groupMs, groupSteps } from "../activity/groups";
import Cards from "../cards/Cards.slot";
import { foldApprovalReceipts, isAnswerLog, orderTimeline } from "./liveFace";

const tool = "<terminal> (plugin approval rule)";
const work: WorkLog = {
  steps: [
    { id: "a", name: "read_file", detail: "package.json" },
    { id: "b", name: "read_file", detail: "tauri.conf.json" },
    { id: "c", name: "terminal", label: "Check", detail: "printf ready", ok: true },
  ],
  approvals: [{ choice: "once", command: tool }],
};
const reply = (id: string, ts: number, log = work): Msg => ({ role: "assistant", id, ts, text: "Done", work_log: log });
const read = (messages: Msg[], s = initialState(), running = false) => reduce(s, {
  type: "chat.opened", bot: "kami", now: 20_000,
  res: { session_id: "s", model: "model", provider: "p", reasoning: "", running, messages },
});
const event = (s: AppState, ev: BridgeEvent, now: number) => reduce(s, { type: "event", ev, now });
const view = (s: AppState) => foldApprovalReceipts(orderTimeline(selectTimeline(s, "kami")));

describe("bot work read back from Hermes", () => {
  it("scans the resumed label or a localized fallback without adding an unconfirmed step or elapsed time", () => {
    for (const [label, expected] of [["Checking output", "Checking output"], ["git status", t("live.continuing")], ["", t("live.continuing")]]) {
      const snapshot = {
        type: "chat.opened" as const, bot: "kami", now: 20_000,
        res: { session_id: "s", model: "m", provider: "p", reasoning: "", running: true, messages: [], active_label: label },
      };
      const s = reduce(initialState(), snapshot);
      const activity = view(s).items[0];
      if (activity.kind !== "activity") throw new Error("missing resumed activity");
      expect(activity.turn.steps).toEqual([]);
      expect(awaitingFirstToken(s.chats.kami)).toBe(false);
      const html = renderToStaticMarkup(<Activity item={activity} bot="kami" live botChat />);
      expect(html).toContain(`class="act-scan">${expected}</span>`);
      expect(html).not.toMatch(/activity-elapsed|activity-step-now|git status/);
      const fresh = event(s, { event: "status", bot: "kami", text: "Checking next step" }, 21_000);
      const repeated = reduce(fresh, snapshot);
      expect(repeated.chats.kami.turn?.status).toBe("Checking next step");
      expect(view(repeated).items).toHaveLength(1);
      const folder = reduce(initialState(), { ...snapshot, bot: "fold:kami:folder" });
      expect(folder.chats["fold:kami:folder"].turn?.resumed).toBeUndefined();
    }
  });

  it("an answer and end received before a cold snapshot win over its stale running flag", () => {
    let s = event(initialState(), { event: "message", bot: "kami", id: "final", text: "Done" }, 2100);
    s = event(s, { event: "turn.end", bot: "kami", outcome: "done", answer_id: "final" }, 2200);
    s = reduce(s, {
      type: "chat.opened", bot: "kami", now: 2400, since: 2000,
      res: { session_id: "s", model: "m", provider: "p", reasoning: "", running: true, messages: [], active_work: work },
    });
    expect(s.chats.kami.turn).toBeNull();
    expect(view(s).items.map((i) => i.id)).toEqual(["final"]);
    expect(selectAsks(s)).toEqual([]);
  });

  it.each([false, true])("combines earlier work with a tool event racing the first read (turn.start received: %s)", (started) => {
    let s = initialState();
    if (started) s = event(s, { bot: "kami", event: "turn.start" }, 1100);
    s = event(s, { bot: "kami", event: "tool.start", tool_id: "new", name: "terminal", detail: "printf b", label: "Second command" }, 1200);
    if (!started) expect(s.chats.kami.turn).toBeNull();
    const active = { steps: [work.steps[0]], approvals: work.approvals };
    const snapshot = {
      type: "chat.opened" as const, bot: "kami", now: 1400, since: 1000,
      res: { session_id: "s", model: "m", provider: "p", reasoning: "", running: true, messages: [], active_work: active, active_label: "Old command" },
    };
    s = reduce(reduce(s, snapshot), snapshot);
    expect(s.chats.kami.turn?.steps.map((step) => step.id)).toEqual(["a", "new"]);
    expect(s.chats.kami.turn?.steps[1]).toMatchObject({ startedAt: 1200 });
    expect(s.chats.kami.turn?.status).toBe("Second command");
    expect(s.chats.kami.turn?.resumed?.receipts).toHaveLength(1);
    expect(view(s).items.map((i) => i.kind)).toEqual(["receipt", "activity"]);
    expect(selectAsks(s)).toHaveLength(0);
    s = event(s, { bot: "kami", event: "tool.end", tool_id: "new", name: "terminal", ms: 400, ok: true }, 1600);
    expect(s.chats.kami.turn?.steps[1]).toMatchObject({ endedAt: 1600, ok: true });
  });

  it("preserves tool results received during a cold read and drops them at an intervening end", () => {
    let s = event(initialState(), { bot: "kami", event: "tool.start", tool_id: "new", name: "terminal", detail: "printf b" }, 1200);
    s = event(s, { bot: "kami", event: "tool.end", tool_id: "new", name: "terminal", ms: 100, ok: false }, 1300);
    const snapshot = {
      type: "chat.opened" as const, bot: "kami", now: 1600, since: 1000,
      res: { session_id: "s", model: "m", provider: "p", reasoning: "", running: true, messages: [], active_work: work },
    };
    expect(reduce(s, snapshot).chats.kami.turn?.steps.at(-1)).toMatchObject({ id: "new", endedAt: 1300, ok: false });
    s = event(s, { bot: "kami", event: "turn.end", outcome: "done" }, 1400);
    s = event(s, { bot: "kami", event: "turn.start" }, 1500);
    s = reduce(s, snapshot);
    expect(s.chats.kami.turn?.steps).toEqual([]);
    expect(s.chats.kami.turn?.resumed).toBeUndefined();
    expect(view(s).items.map((i) => i.kind)).toEqual(["activity"]);
  });

  it("binds only the approval that arrived during the first read and folds it once after completion", () => {
    const ask = { event: "approval.request", bot: "kami", request_id: "r", receipt_key: "active",
      command: "printf ready", title: "Run?", choices: ["once", "deny"] } satisfies BridgeEvent;
    let s = event(initialState(), { ...ask, request_id: "older", receipt_key: "before" }, 900);
    s = event(s, { bot: "kami", event: "prompt.expired", request_id: "older", reason: "cancelled" }, 950);
    s = event(s, { bot: "kami", event: "tool.start", name: "terminal", detail: "printf ready", tool_id: "current" }, 1100);
    s = event(s, ask, 1200);
    s = reduce(s, {
      type: "chat.opened", bot: "kami", now: 1600, since: 1000,
      res: { session_id: "s", model: "m", provider: "p", reasoning: "", running: true, messages: [] },
    });
    s = event(s, ask, 1650); // a replay of the same request must still be idempotent
    const turn = s.chats.kami.turn!;
    expect(selectAsks(s).map((a) => a.item.request_id)).toEqual(["r"]);
    expect(view(s).items.map((i) => i.id)).toEqual(["approval-older", turn.id, "approval-r"]);
    expect(view(s).items[0]).not.toHaveProperty("turnId");
    expect(view(s).items[2]).toMatchObject({ turnId: turn.id });
    expect(turn.status).toBe(t("live.waitApproval"));
    s = reduce(s, { type: "approval.resolved", bot: "kami", request_id: "r", choice: "once" });
    s = event(s, { bot: "kami", event: "tool.end", tool_id: "current", name: "terminal", ok: true, ms: 600 }, 1700);
    s = event(s, { bot: "kami", event: "message", id: "9", text: "Done" }, 1800);
    s = event(s, { bot: "kami", event: "turn.end", outcome: "done", answer_id: "9" }, 1900);
    s = reduce(s, { type: "chat.resumedAnswer", bot: "kami", turn: s.chats.kami.lastTurn!, messages: [
      reply("9", 1.8, { steps: [work.steps[2]], approvals: [{ choice: "once", command: ask.command, receipt_key: "active" }] }),
    ] });
    expect(selectAsks(s)).toHaveLength(0);
    expect(view(s).items.map((i) => i.id)).toEqual(["approval-older", "9", turn.id]);
    expect(view(s).receipts.get(turn.id)).toMatchObject([{ resolved: "once", command: ask.command }]);
  });

  it("restarts with each log attached to its own answer, no active prompts, alerts or invented durations", () => {
    const rows = [reply("1", 2), reply("2", 8)];
    const s = read(rows, read(rows));
    const { items, receipts } = view(s);
    expect(items.map((i) => i.id)).toEqual(["1", "history-1", "2", "history-2"]);
    expect(isAnswerLog(items, 1) && isAnswerLog(items, 3)).toBe(true);
    expect(s.chats.kami.messages).toEqual(rows.map(({ work_log, ...msg }) => msg));
    expect(selectAsks(s)).toEqual([]);
    expect(s.chats.kami.turn).toBeNull();
    expect(s.chats.kami.lastDone).toBeUndefined();
    expect(s.chats.kami.lastTurn).toBeNull();
    const activity = items[1];
    if (activity.kind !== "activity") throw new Error("missing saved activity");
    expect(activity.turn.steps.map((step) => [step.untimed, step.endedAt])).toEqual([[true, 2000], [true, 2000], [true, 2000]]);
    expect(groupSteps(activity.turn.steps).map((g) => g.kind)).toEqual(["group", "step"]);
    const html = renderToStaticMarkup(<StepRow step={activity.turn.steps[0]} live={false} now={21_000} />);
    expect(html).toContain('data-ok="unknown"');
    expect(html).not.toMatch(/0\.1s|19s|activity-step-now/);
    const [receipt] = receipts.get("history-1")!;
    expect(receipt).toMatchObject({ kind: "receipt", resolved: "once", command: tool });
    expect(receipt).not.toHaveProperty("request_id");
    expect(receipt).not.toHaveProperty("choices");
    const markup = renderToStaticMarkup(<Cards bot="kami" item={receipt} />);
    expect(markup).toContain("Allowed once");
    expect(markup).toContain(" · terminal");
    expect(markup).not.toMatch(/button|tabindex|card-approval/i);
    expect(view(read([rows[0]], s)).items.map((i) => i.id)).toEqual(["1", "history-1"]);
    expect(view(read([], s)).items).toEqual([]);
  });

  it("keeps each measured command duration across restart even when live completions arrived together", () => {
    const steps = [
      { id: "a", name: "terminal", detail: "printf check", ms: 340 },
      { id: "b", name: "terminal", detail: "printf check", ms: 63_000 },
    ];
    let s = event(initialState(), { event: "turn.start", bot: "kami" }, 1000);
    for (const { id, name, detail } of steps) {
      s = event(s, { event: "tool.start", bot: "kami", name, detail, work_key: id, tool_id: "live-" + id }, 1200);
    }
    for (const { id, name, ms } of [...steps].reverse()) {
      s = event(s, { event: "tool.end", bot: "kami", name, ms, tool_id: "live-" + id, ok: true }, 1250);
    }
    const live = s.chats.kami.turn!.steps;
    expect(live.map((step) => step.endedAt)).toEqual([1250, 1250]);
    const log = view(read([reply("done", 1.5, { steps, approvals: [] })])).items[1];
    if (log.kind !== "activity") throw new Error("missing saved activity");
    for (const rows of [live, log.turn.steps]) {
      expect(groupMs(rows, 99_000)).toBe(63_340);
      const html = rows.map((step) => renderToStaticMarkup(<StepRow step={step} live={false} now={99_000} />));
      expect(html[0]).toContain('data-testid="activity-step-time">0.3s</span>');
      expect(html[1]).toContain('data-testid="activity-step-time">1m 3s</span>');
    }
    expect(log.turn.steps[0]).toMatchObject({ startedAt: 1500, endedAt: 1500, untimed: true });
    expect(renderToStaticMarkup(<StepRow step={log.turn.steps[0]} live={false} now={99_000} />)).toContain('data-ok="unknown"');
  });

  it("omits partial group totals and rejects missing, invalid and oversized measurements", () => {
    for (const ms of [undefined, 0, -1, NaN, Infinity, 1.25, 2_147_483_648, "900" as unknown as number]) {
      const log = view(read([reply("done", 8, { steps: [
        { ...work.steps[0], ms: 1400 }, { ...work.steps[1], ms },
      ], approvals: [] })])).items[1];
      if (log.kind !== "activity") throw new Error("missing saved activity");
      expect(groupMs(log.turn.steps, 20_000)).toBeUndefined();
      expect(log.turn.steps.map((step) => step.durationMs)).toEqual([1400, undefined]);
      expect(renderToStaticMarkup(<StepRow step={log.turn.steps[1]} live={false} now={20_000} />))
        .toContain('data-testid="activity-step-time"></span>');
    }
  });

  it("fills missing measurements only for matching steps on the opening read or final answer", () => {
    const snapshot = (ms?: number) => ({
      type: "chat.opened" as const, bot: "kami", now: 20_000,
      res: { session_id: "s", model: "m", provider: "p", reasoning: "", running: true, messages: [],
        active_work: { steps: [{ ...work.steps[2], ms }], approvals: [] } },
    });
    const cold = reduce(initialState(), snapshot());
    expect(cold.chats.kami.turn!.steps[0].durationMs).toBeUndefined();
    let early = event(initialState(), { event: "tool.start", bot: "kami", tool_id: "live-c", work_key: "c",
      name: "terminal", detail: work.steps[2].detail }, 18_000);
    early = event(early, { event: "tool.end", bot: "kami", name: "terminal", tool_id: "live-c", ms: 0, ok: true }, 19_000);
    expect(reduce(early, snapshot(1700)).chats.kami.turn!.steps).toMatchObject([{ id: "live-c", durationMs: 1700 }]);
    let s = event(cold, { event: "message", bot: "kami", id: "final", text: "Done" }, 21_000);
    s = event(s, { event: "turn.end", bot: "kami", outcome: "done", answer_id: "final" }, 22_000);
    const { items } = view(reduce(s, { type: "chat.resumedAnswer", bot: "kami", turn: s.chats.kami.lastTurn!,
      messages: [reply("final", 21, snapshot(1700).res.active_work)] }));
    expect(items.find((i) => i.kind === "activity")).toMatchObject({ turn: { steps: [{ id: "c", durationMs: 1700 }] } });
  });

  it("retains denials and decisions without tools as inert lines, including while a new ask waits", () => {
    let s = read([reply("a", 1, { steps: [], approvals: [{ choice: "session", command: "" }, { choice: "deny", command: tool }] })], initialState(), true);
    expect(openAskKind(s.chats.kami)).toBeNull();
    s = event(s, { bot: "kami", event: "approval.request", title: "Run?", request_id: "new", command: "pwd", choices: ["deny", "once"] }, 20_100);
    expect(selectAsks(s).map((a) => a.item.request_id)).toEqual(["new"]);
    expect(view(s).items.flatMap((i) => i.kind === "receipt" ? [i.resolved] : [])).toEqual(["session", "deny"]);
    expect(view(s).receipts.size).toBe(0);
    const withSteps = read([reply("b", 2, { ...work, approvals: [{ choice: "deny", command: tool }] })]);
    expect(view(withSteps).items.map((i) => i.kind)).toEqual(["receipt", "assistant", "activity"]);
  });

  it.each([undefined, 2300])("shows a recorded failure without inferring an error reason or turn duration (step ms %s)", (ms) => {
    const s = read([reply("a", 1, { steps: [{ ...work.steps[2], ok: false, ms }], approvals: [] })]);
    const activity = view(s).items[1];
    if (activity.kind !== "activity") throw new Error("missing saved activity");
    const header = renderToStaticMarkup(<Activity item={activity} bot="kami" live={false} botChat />);
    expect(header).toContain("1 of 1 steps failed");
    expect(header).not.toMatch(/&lt;1s|0\.1s|act-scan/);
    const html = renderToStaticMarkup(<StepRow step={activity.turn.steps[0]} live={false} now={21_000} />);
    expect(html).toContain('data-ok="false"');
    if (ms) expect(html).toContain('data-testid="activity-step-time">2s</span>');
    expect(html).not.toContain("no output");
  });

  it.each([true, false])("keeps retry verdicts and measured timing when the last attempt succeeds: %s", (last) => {
    for (const keyed of [true, false]) {
      const detail = "npm test";
      let s = read([{ role: "user", id: "u", ts: 1, text: "test" }], initialState(), true);
      s = event(s, { event: "tool.start", bot: "kami", name: "terminal", tool_id: "retry", detail,
        ...(keyed ? { work_key: "second" } : {}) }, 21_000);
      s = event(s, { event: "tool.end", bot: "kami", name: "terminal", tool_id: "retry", ok: last, ms: 300 }, 21_300);
      s = event(s, { event: "message", bot: "kami", id: "answer", text: "Done" }, 22_000);
      s = event(s, { event: "turn.end", bot: "kami", outcome: "done", answer_id: "answer" }, 23_000);
      const row = reply("answer", 22, { steps: [
        { id: "first", name: "terminal", detail, ok: !last },
        { id: "second", name: "terminal", detail, ok: last },
      ], approvals: [] });
      const { items } = view(reduce(s, { type: "chat.resumedAnswer", bot: "kami",
        turn: s.chats.kami.lastTurn!, messages: [row] }));
      const log = items.find((i) => i.kind === "activity");
      if (!log || log.kind !== "activity") throw new Error("missing activity");
      expect(log.turn.steps.map((step) => step.ok)).toEqual([!last, last]);
      if (keyed) expect(log.turn.steps[1]).toMatchObject({ id: "retry", startedAt: 21_000 });
      expect(renderToStaticMarkup(<Activity item={log} bot="kami" live={false} botChat />)).toContain("1 of 2 steps failed");
    }
  });

  it("separates a verified multiline header, keeping old or ambiguous previews intact", () => {
    const label = "검사 🎯";
    const prefix = "# " + label + " ";
    const step = { id: "test", name: "terminal", detail: prefix + "printf ready", label, startedAt: 1000 };
    const raw = (commandAt?: number) => renderToStaticMarkup(<StepRow step={{ ...step, commandAt }} live={false} now={1500}
      disclosure={{ preview: true, detail: false, toggle: () => { throw new Error("unexpected toggle"); } }} />);
    expect(raw(Array.from(prefix).length)).toContain('title="printf ready">printf ready</code>');
    expect(raw()).toContain(step.detail);
    expect(raw(2)).toContain(step.detail);
  });

  it("fills gaps around observed steps and matches repeated choices by command, in the saved order", () => {
    let s = event(initialState(), { event: "turn.start", bot: "kami" }, 1000);
    s = event(s, { event: "tool.start", bot: "kami", name: "terminal", tool_id: "measured", detail: "printf b" }, 1100);
    s = event(s, { bot: "kami", event: "approval.request", title: "Run?", request_id: "r", command: "printf  b", choices: ["deny", "once"] }, 1200);
    s = reduce(s, { type: "approval.resolved", bot: "kami", request_id: "r", choice: "once" });
    s = event(s, { event: "tool.end", bot: "kami", name: "terminal", tool_id: "measured", ok: true, ms: 300 }, 1400);
    s = event(s, { event: "message", bot: "kami", id: "answer", text: "Done" }, 1500);
    s = event(s, { event: "turn.end", bot: "kami", outcome: "done" }, 1600);
    const commands = ["printf a", "printf b", "printf b", "printf c"];
    const row = reply("answer", 2, {
      steps: commands.map((detail, index) => ({ name: "terminal", id: "s" + index, detail })),
      approvals: commands.map((command) => ({ choice: "once", command })),
    });
    const opened = read([row], s);
    const { items, receipts } = view(read([row], opened));
    expect(items.map((i) => i.id)).toEqual(["answer", "kami-t1"]);
    const log = items[1];
    if (log.kind !== "activity") throw new Error("missing activity");
    expect(log.turn.steps.map((r) => r.id)).toEqual(["s0", "measured", "s2", "s3"]);
    expect(log.turn.steps[1].endedAt).toBe(1400);
    expect(receipts.get(log.id)?.map((r) => r.command)).toEqual(["printf a", "printf  b", "printf b", "printf c"]);
    expect(view(read([], opened)).items).toEqual([]);
    expect(view(read([], opened)).receipts.size).toBe(0);
  });

  it("pairs a saved denial with its live request digest even without a saved command", () => {
    let s = event(initialState(), { event: "turn.start", bot: "kami" }, 1000);
    s = event(s, { event: "approval.request", bot: "kami", request_id: "request", receipt_key: "known",
      command: "printf no", title: "Run?", choices: ["once", "deny"] }, 1200);
    s = reduce(s, { type: "approval.resolved", bot: "kami", request_id: "request", choice: "deny" });
    s = event(s, { event: "message", bot: "kami", id: "answer", text: "Done" }, 1500);
    s = event(s, { event: "turn.end", bot: "kami", outcome: "done" }, 1600);
    const row = reply("answer", 2, { steps: [], approvals: [
      { choice: "deny", command: "printf no", receipt_key: "different" },
      { choice: "deny", command: "", receipt_key: "known" },
    ] });
    const opened = read([row], s);
    const decisions = view(opened).items.filter((r) => r.kind === "receipt" || r.kind === "approval");
    expect(decisions.map((r) => [r.kind, r.receiptKey, r.command])).toEqual([
      ["receipt", "different", "printf no"], ["approval", "known", "printf no"],
    ]);
    expect(selectAsks(opened)).toEqual([]);
    expect(view(read([row])).items.filter((r) => r.kind === "receipt")).toHaveLength(2);
  });

  it.each([true, false])("preserves observed details and never repeats a receipt when a streamed answer is read again (persisted id %s)", (knownId) => {
    let s = read([reply("a", 1)]);
    s = event(s, { event: "turn.start", bot: "kami" }, 2000);
    s = event(s, { event: "tool.start", bot: "kami", name: "terminal", tool_id: "live", detail: "printf ready" }, 2200);
    s = event(s, { bot: "kami", event: "approval.request", title: "Run?", request_id: "r", command: tool, choices: ["deny", "once"] }, 2400);
    s = reduce(s, { type: "approval.resolved", bot: "kami", request_id: "r", choice: "once" });
    s = event(s, { event: "tool.end", bot: "kami", name: "terminal", tool_id: "live", ok: true, ms: 1000 }, 3200);
    s = event(s, { event: "delta", bot: "kami", text: "Done" }, 3400);
    s = event(s, { event: "turn.end", bot: "kami", outcome: "done", ...(knownId ? { answer_id: "b" } : {}) }, 4000);
    const rows = [reply("a", 1), reply("b", 3.6, { steps: [work.steps[2]], approvals: work.approvals })];
    const reopened = read(rows, read(rows, s));
    expect(reopened.chats.kami.lastTurn?.answerId).toBe("b");
    const { items, receipts } = view(reopened);
    expect(items.map((i) => i.id)).toEqual(["a", "history-a", "b", "kami-t1"]);
    expect(items[3]).toMatchObject({ turn: { steps: [{ id: "live", startedAt: 2200, endedAt: 3200 }] } });
    expect(receipts.get("kami-t1")).toHaveLength(1);
    expect(receipts.get("history-a")).toHaveLength(1);
  });
});
