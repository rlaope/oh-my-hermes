import { threadFixtures } from "../state/__fixtures__/threads";
import { describe, expect, it } from "vitest";
import { initialState, reduce, type Action, type AppState } from "../state/store";
import type { Bot, BridgeEvent } from "../lib/protocol";
import { t } from "../i18n";
import { fromCache } from "./listCache";
import type { ThreadRow } from "./types";
import { buildOverview, folderLeaf, threadsBadgeState } from "./overviewModel";
import { rowPreview, rowStatus, threadDisplayTitle } from "./ThreadTree";

const T0 = 1_800_000_000_000;
const ev = (s: AppState, e: BridgeEvent, now = T0) => reduce(s, { type: "event", ev: e, now } as Action);

const { bot, row } = threadFixtures("hermes", "/work/repo");

function seedMultiBot(): AppState {
  let s = initialState();
  s = reduce(s, { type: "bots", bots: [bot("hermes", "Hermes"), bot("kami", "Kami")] });
  s = { ...s, ui: { ...s.ui, roster: ["hermes", "kami"] } };
  s = reduce(s, {
    type: "threads",
    bot: "hermes",
    threads: [
      row("h-1", "API migration", { last: 100, cwd: "/work/api" }),
      row("h-2", "Fix CI flake", { last: 300, cwd: "/work/ci" }),
    ],
  } as Action);
  s = reduce(s, {
    type: "threads",
    bot: "kami",
    threads: [
      row("k-1", "Review PR #3398", { last: 250, cwd: "/work/omh" }),
      row("k-2", "Approve deploy", { last: 150, cwd: "/work/deploy" }),
      row("k-3", "Finished cleanup", { last: 400, cwd: "/work/clean" }),
    ],
  } as Action);

  // h-2 is actively working with a tool step and a plan
  s = ev(s, { event: "turn.start", bot: "hermes", session: "h-2" } as BridgeEvent, T0);
  s = ev(s, { event: "status", bot: "hermes", session: "h-2", text: "Running pytest" } as BridgeEvent, T0 + 1_000);
  s = ev(
    s,
    {
      event: "plan",
      bot: "hermes",
      session: "h-2",
      items: [
        { text: "Inspect logs", status: "completed" },
        { text: "Fix race", status: "in_progress" },
      ],
    } as BridgeEvent,
    T0 + 2_000,
  );

  // k-2 needs user approval
  s = ev(s, { event: "turn.start", bot: "kami", session: "k-2" } as BridgeEvent, T0);
  s = ev(
    s,
    {
      event: "approval.request",
      bot: "kami",
      session: "k-2",
      request_id: "req-1",
      title: "Run deploy",
      command: "deploy prod",
      choices: ["once", "deny"],
    } as BridgeEvent,
    T0 + 3_000,
  );

  // k-3 finished with an unread answer
  s = ev(s, { event: "turn.start", bot: "kami", session: "k-3" } as BridgeEvent, T0);
  s = ev(s, { event: "message", bot: "kami", session: "k-3", id: "m-1", text: "Cleanup complete" } as BridgeEvent, T0 + 4_000);
  s = ev(s, { event: "turn.end", bot: "kami", session: "k-3", outcome: "done" } as BridgeEvent, T0 + 5_000);

  return s;
}

describe("threads overview model", () => {
  it("keeps an unknown preview distinct from an empty conversation across a restart", () => {
    let s = reduce(initialState(), { type: "bots", bots: [bot("kami", "Kami")] });
    s = { ...s, ui: { ...s.ui, roster: ["kami"] } };
    const cached = fromCache({ thread: "older", title: "Previous work", started_at: 100, last: 200 });
    const listed = row("older", "Previous work", { message_count: 5 });
    const overviewText = () => buildOverview(s, "all", "").groups[0]!.entries[0]!.previewText;
    for (const tr of [cached, listed]) {
      s = reduce(s, { type: "threads", bot: "kami", threads: [tr] });
      expect(rowPreview(s, "kami", tr, T0)).toEqual({ kind: "none", text: "", ts: 200 });
      expect(overviewText()).toBe(t("threads.ov.notLoaded"));
    }
    const previewed = { ...listed, preview: "Review yesterday's changes" };
    s = reduce(s, { type: "threads", bot: "kami", threads: [previewed] });
    expect(rowPreview(s, "kami", previewed, T0).text).toContain(previewed.preview);
    expect(overviewText()).toContain(previewed.preview);
    const key = "fold:kami:older";
    s = reduce(s, { type: "chat.opened", bot: key, now: T0, res: {
      session_id: "older", model: "m", provider: "p", reasoning: "", running: false,
      messages: [{ id: "answer", role: "assistant", text: "Finished review", ts: 250 }],
    } });
    expect(rowPreview(s, "kami", previewed, T0).text).toContain("Finished review");
    expect(overviewText()).toContain("Finished review");
  });

  it("leaves room for the Swarm job name and preserves ordinary thread titles", () => {
    expect(threadDisplayTitle("Swarm 01ab45ef · Check orders")).toBe("Swarm · Check orders");
    expect(threadDisplayTitle("Swarm 01ab45ef · Verify results")).toBe("Swarm · " + t("swarm.review"));
    expect(threadDisplayTitle("Swarm notes · Check orders")).toBe("Swarm notes · Check orders");
  });

  it("keeps Swarm coordinator instructions out of first-message previews", () => {
    const s = initialState();
    for (const [prefix, label] of [
      ["plan\nPlan only.", t("swarm.plan")],
      ["work Perform only this ticket", t("swarm.work")],
      ["review Independently check every assignment", t("swarm.review")],
      ["synthesis Synthesize the reviewed deliverables", t("swarm.synthesis")],
    ]) {
      const preview = "OMH Swarm · " + prefix + " …";
      const tr = row("job", "Swarm 1234abcd · Task", {preview});
      expect(rowPreview(s, "kami", tr, T0).text).toBe(label);
      expect(rowPreview(s, "kami", {...tr, title: "Swarm notes"}, T0).text).toContain("OMH Swarm");
    }
  });

  it("summarizes only structured Swarm responses and preserves ordinary chats and user messages", () => {
    function preview(title: string, text: string, role: "assistant" | "user" = "assistant") {
      const s = reduce(initialState(), { type: "chat.opened", bot: "fold:kami:job", now: T0, res: {
        session_id: "job", model: "m", provider: "p", reasoning: "", running: false,
        messages: [{ id: "answer", role, text, ts: 250 }],
      } });
      return rowPreview(s, "kami", row("job", title), T0).text;
    }
    const work = "Swarm 0123abcd · Check orders";
    const answer = '{"status":"done","result":"**42 orders**","evidence":"6 × 7"}';
    expect(preview(work, answer)).toBe("42 orders");
    expect(preview(work, answer.replace("done", "blocked"))).toBe(t("swarm.blocked"));
    expect(preview("Swarm 1234abcd · Plan tasks", '{"tasks":[{"title":"A"},{"title":"B"}]}')).toBe("A · B");
    expect(preview("Swarm 1234abcd · Verify results", '{"verdict":"pass","evidence":"Verified 6 × 7"}')).toBe("Verified 6 × 7");
    expect(preview(work, "OMH Swarm · work\nPerform only this ticket with normal Hermes permissions.", "user")).toBe(t("swarm.work"));
    expect(preview("Swarm 1234abcd · Final report", "All ready")).toContain("All ready");
    expect(preview(work, answer, "user")).toContain('"status":"done"');
    expect(preview("Swarm notes", answer)).toContain('"status":"done"');
    expect(preview(work, '{"status":"done","result":"ordinary JSON"}')).toContain('"status":"done"');
  });

  it("shows the empty message only after a successful open with no messages", () => {
    let s = reduce(initialState(), { type: "bots", bots: [bot("kami", "Kami")] });
    s = { ...s, ui: { ...s.ui, roster: ["kami"] } };
    const tr = row("new", "", { message_count: 0 });
    s = reduce(s, { type: "threads", bot: "kami", threads: [tr] });
    const key = "fold:kami:new";
    s = reduce(s, { type: "chat.failed", bot: key, message: "Timed out" });
    expect(rowPreview(s, "kami", tr, T0).text).toBe("");
    expect(buildOverview(s, "all", "").groups[0]!.entries[0]!.previewText).toBe(t("threads.ov.notLoaded"));
    s = reduce(s, { type: "chat.opened", bot: key, now: T0, res: {
      session_id: "new", model: "m", provider: "p", reasoning: "", running: false, messages: [],
    } });
    expect(rowPreview(s, "kami", tr, T0).text).toBe(t("thread.empty"));
    expect(buildOverview(s, "all", "").groups[0]!.entries[0]!.previewText).toBe(t("thread.empty"));
  });

  it("groups multi-bot threads, prioritizes needs_you > running > unread, and computes counts", () => {
    const s = seedMultiBot();
    const data = buildOverview(s, "all", "");

    expect(data.counts).toEqual({ total: 5, working: 1, needs: 1, unread: 2, done: 3 });
    expect(data.emptyBots).toEqual([]);
    // Kami has a needs_you thread so Kami comes ahead of Hermes (which has running)
    expect(data.groups.map((g) => g.bot.name)).toEqual(["kami", "hermes"]);
    expect(data.groups[0]!.entries.map((e) => e.row.thread)).toEqual(["k-2", "k-3", "k-1"]);
    expect(data.groups[1]!.entries.map((e) => e.row.thread)).toEqual(["h-2", "h-1"]);
    expect(data.visibleKey).toBe("fold:kami:k-2\nfold:kami:k-3\nfold:kami:k-1\nfold:hermes:h-2\nfold:hermes:h-1");

    const h2 = data.groups[1]!.entries[0]!;
    expect(h2.status).toBe("running");
    expect(h2.liveStep).toBe("Running pytest");
    expect(h2.startedAtMs).toBe(T0);
    expect(h2.plan).toMatchObject({ done: 1, total: 2 });

    const k2 = data.groups[0]!.entries[0]!;
    expect(k2.status).toBe("needs_you");
    expect(k2.ask).toContain("deploy prod");

    const k3 = data.groups[0]!.entries[1]!;
    expect(k3.status).toBe("done");
    expect(k3.unread).toBe(1);
    expect(k3.recent.at(-1)?.text).toBe("Cleanup complete");
  });

  it("separates 0-thread online bots into emptyBots and only flags mainRunning when main chat turn is active", () => {
    let s = seedMultiBot();
    s = reduce(s, {
      type: "bots",
      bots: [
        bot("hermes", "Hermes"),
        { ...bot("kami", "Kami"), running: true },
        bot("omh", "OMH TUI"),
        bot("off", "Offline Bot", "offline"),
      ],
    });
    s = { ...s, ui: { ...s.ui, roster: ["hermes", "kami", "omh", "off"] } };
    const data = buildOverview(s, "all", "");
    expect(data.groups.map((g) => g.bot.name)).toEqual(["kami", "hermes"]);
    expect(data.groups[0]!.mainRunning).toBe(false);
    expect(data.emptyBots.map((b) => b.name)).toEqual(["omh"]);

    // Starting a turn on kami's main chat marks mainRunning = true
    s = ev(s, { event: "turn.start", bot: "kami" } as BridgeEvent, T0 + 1_000);
    const data2 = buildOverview(s, "all", "");
    expect(data2.groups.find((g) => g.bot.name === "kami")?.mainRunning).toBe(true);
  });

  it("filters by status and search query across bots, titles, folders, and live steps", () => {
    const s = seedMultiBot();
    expect(buildOverview(s, "needs_you", "").groups.flatMap((g) => g.entries.map((e) => e.row.thread))).toEqual(["k-2"]);
    expect(buildOverview(s, "active", "").groups.flatMap((g) => g.entries.map((e) => e.row.thread))).toEqual(["k-2", "h-2"]);
    expect(buildOverview(s, "unread", "").groups.flatMap((g) => g.entries.map((e) => e.row.thread))).toEqual(["k-2", "k-3"]);
    expect(buildOverview(s, "all", "pytest").groups.flatMap((g) => g.entries.map((e) => e.row.thread))).toEqual(["h-2"]);
    expect(buildOverview(s, "all", "api").groups.flatMap((g) => g.entries.map((e) => e.row.thread))).toEqual(["h-1"]);
  });

  it("handles 10 bots x 20 threads (200 threads) and 40 active asks within budget", () => {
    let s = initialState();
    const bots: Bot[] = [];
    const roster: string[] = [];
    for (let b = 0; b < 10; b += 1) {
      const name = `bot-${b}`;
      bots.push(bot(name, `Bot ${b}`));
      roster.push(name);
    }
    s = reduce(s, { type: "bots", bots });
    s = { ...s, ui: { ...s.ui, roster } };
    for (let b = 0; b < 10; b += 1) {
      const name = `bot-${b}`;
      const rows: ThreadRow[] = [];
      for (let i = 0; i < 20; i += 1) {
        rows.push(row(`t-${b}-${i}`, `Task #${i} on ${name}`, { last: 1000 + i, cwd: `/work/repo-${i}` }));
      }
      s = reduce(s, { type: "threads", bot: name, threads: rows } as Action);
      for (let i = 0; i < 4; i += 1) {
        const tid = `t-${b}-${i}`;
        s = ev(s, { event: "turn.start", bot: name, session: tid } as BridgeEvent, T0 + i * 100);
        if (i < 2) {
          s = ev(
            s,
            {
              event: "approval.request",
              bot: name,
              session: tid,
              request_id: `req-${b}-${i}`,
              title: "Approve",
              command: `cmd-${b}-${i}`,
              choices: ["once", "deny"],
            } as BridgeEvent,
            T0 + i * 100 + 10,
          );
        }
      }
    }

    const t0 = performance.now();
    const badge = threadsBadgeState(s);
    const t1 = performance.now();
    const overview = buildOverview(s, "all", "");
    const t2 = performance.now();
    const filtered = buildOverview(s, "active", "task #1");
    const t3 = performance.now();

    expect(badge).toBe("needs");
    expect(overview.counts.total).toBe(200);
    expect(overview.counts.needs).toBe(20);
    expect(overview.counts.working).toBe(20);
    expect(filtered.groups.length).toBeGreaterThan(0);
    // Keep generous CI headroom while ensuring O(A + N log N) stays well under 50ms even on slow runners.
    expect(t1 - t0).toBeLessThan(20);
    expect(t2 - t1).toBeLessThan(100);
    expect(t3 - t2).toBeLessThan(100);
  });

  it("reports threadsBadgeState as needs > running > idle and extracts folder leaves", () => {
    const s = seedMultiBot();
    expect(threadsBadgeState(s)).toBe("needs");

    let runningOnly = reduce(initialState(), { type: "bots", bots: [bot("hermes", "Hermes")] });
    runningOnly = { ...runningOnly, ui: { ...runningOnly.ui, roster: ["hermes"] } };
    runningOnly = reduce(runningOnly, { type: "threads", bot: "hermes", threads: [row("h-1", "Run", { running: true })] } as Action);
    expect(threadsBadgeState(runningOnly)).toBe("running");

    let idle = reduce(initialState(), { type: "bots", bots: [bot("hermes", "Hermes")] });
    idle = { ...idle, ui: { ...idle.ui, roster: ["hermes"] } };
    expect(threadsBadgeState(idle)).toBe("idle");

    expect(folderLeaf("/Users/dev/oh-my-hermes/")).toBe("oh-my-hermes");
    expect(folderLeaf("")).toBe("");
  });

  it("opens threads view and restores previous view on closeSettings", () => {
    let s = reduce(initialState(), { type: "ui.session", id: "term-1" });
    s = reduce(s, { type: "ui.threads" });
    expect(s.ui.view).toBe("threads");
    expect(s.ui.back).toBe("session");
    s = reduce(s, { type: "ui.closeSettings" });
    expect(s.ui.view).toBe("session");
    expect(s.ui.session).toBe("term-1");
  });

  it("keeps threads running while background subagents outlive a finished turn", () => {
    let s = reduce(initialState(), { type: "bots", bots: [bot("orca", "Orca")] });
    s = { ...s, ui: { ...s.ui, roster: ["orca"] } };
    const tr = row("th-sub", "/goal whipper", { last: 200, cwd: "/work/jrdo" });
    s = reduce(s, { type: "threads", bot: "orca", threads: [tr] } as Action);

    // Main turn delegates two background subagents and then completes (`outcome: "done"`).
    s = ev(s, { event: "turn.start", bot: "orca", session: "th-sub" } as BridgeEvent, T0);
    s = ev(
      s,
      {
        event: "subagent",
        bot: "orca",
        session: "th-sub",
        id: "sub-1",
        index: 0,
        count: 2,
        delegation: "del-1",
        goal: "Write v7 R1 spec",
        state: "running",
        step: "Searching code",
        model: "claude-opus-5-5",
      } as BridgeEvent,
      T0 + 2_000,
    );
    s = ev(
      s,
      {
        event: "subagent",
        bot: "orca",
        session: "th-sub",
        id: "sub-2",
        index: 1,
        count: 2,
        delegation: "del-1",
        goal: "Build Whipper engine",
        state: "running",
        step: "Running code",
        model: "claude-opus-5-5",
      } as BridgeEvent,
      T0 + 5_000,
    );
    s = ev(s, { event: "message", bot: "orca", session: "th-sub", id: "m-1", text: "Started collaboration." } as BridgeEvent, T0 + 8_000);
    s = ev(s, { event: "turn.end", bot: "orca", session: "th-sub", outcome: "done" } as BridgeEvent, T0 + 9_000);

    // Overview, sidebar row, and badge must all show `running` (never `done` ✓) while subagents remain active.
    const overview = buildOverview(s, "all", "");
    expect(overview.counts.working).toBe(1);
    expect(overview.counts.done).toBe(0);
    const entry = overview.groups[0]!.entries[0]!;
    expect(entry.status).toBe("running");
    expect(entry.startedAtMs).toBe(T0 + 2_000);
    expect(entry.liveStep).toBe("Running code");
    expect(entry.harnesses).toHaveLength(2);
    expect(threadsBadgeState(s)).toBe("running");
    expect(rowStatus(s, "orca", tr)).toBe("running");
    expect(rowPreview(s, "orca", tr, T0 + 12_000).kind).toBe("live");

    // Once both subagents finish, the thread transitions cleanly to `done`.
    s = ev(
      s,
      { event: "subagent", bot: "orca", session: "th-sub", id: "sub-1", index: 0, count: 2, delegation: "del-1", goal: "Write v7 R1 spec", state: "done" } as BridgeEvent,
      T0 + 20_000,
    );
    expect(buildOverview(s, "all", "").groups[0]!.entries[0]!.status).toBe("running");
    s = ev(
      s,
      { event: "subagent", bot: "orca", session: "th-sub", id: "sub-2", index: 1, count: 2, delegation: "del-1", goal: "Build Whipper engine", state: "done" } as BridgeEvent,
      T0 + 25_000,
    );
    const after = buildOverview(s, "all", "");
    expect(after.counts.working).toBe(0);
    expect(after.counts.done).toBe(1);
    expect(after.groups[0]!.entries[0]!.status).toBe("done");
    expect(after.groups[0]!.entries[0]!.startedAtMs).toBeNull();
    expect(threadsBadgeState(s)).toBe("idle");
    expect(rowStatus(s, "orca", tr)).toBe("done");
  });

  it("shows waiting instead of done while a background process is running, then clears on chat.bg(0)", () => {
    let s = reduce(initialState(), { type: "bots", bots: [bot("orca", "Orca")] } as Action);
    s = { ...s, ui: { ...s.ui, roster: ["orca"] } };
    const tr = row("th-bg", "Watch PR #3570", { last: 200, cwd: "/work/omh" });
    s = reduce(s, { type: "threads", bot: "orca", threads: [tr] } as Action);
    s = ev(s, { event: "turn.start", bot: "orca", session: "th-bg" } as BridgeEvent, T0);
    s = ev(s, { event: "message", bot: "orca", session: "th-bg", id: "m-bg", text: "Waiting on CI." } as BridgeEvent, T0 + 2_000);
    s = ev(s, { event: "turn.end", bot: "orca", session: "th-bg", outcome: "done", bg_waiting: 1 } as BridgeEvent, T0 + 5_000);

    const waitingOverview = buildOverview(s, "all", "");
    expect(waitingOverview.counts.working).toBe(1);
    expect(waitingOverview.counts.done).toBe(0);
    expect(waitingOverview.groups[0]!.entries[0]!.status).toBe("waiting");
    expect(rowStatus(s, "orca", tr)).toBe("waiting");
    expect(threadsBadgeState(s)).toBe("running");
    expect(s.chats["fold:orca:th-bg"]?.lastDone).toBeUndefined();

    // Active filter includes waiting; Done filter excludes waiting.
    expect(buildOverview(s, "active", "").groups).toHaveLength(1);
    expect(buildOverview(s, "done", "").groups).toHaveLength(0);

    // When the background process finishes (chat.bg -> 0), the thread leaves waiting.
    s = ev(s, { event: "chat.bg", bot: "orca", session: "th-bg", bg_waiting: 0 } as BridgeEvent, T0 + 20_000);
    expect(rowStatus(s, "orca", tr)).toBe("done");
    expect(threadsBadgeState(s)).toBe("idle");

    // Going offline clears bgWaiting on both chat and thread rows so disconnected peers do not stay stuck waiting.
    s = ev(s, { event: "chat.bg", bot: "orca", session: "th-bg", bg_waiting: 2 } as BridgeEvent, T0 + 25_000);
    expect(rowStatus(s, "orca", tr)).toBe("waiting");
    s = ev(s, { event: "bot.status", bot: "orca", status: "offline", running: false } as BridgeEvent, T0 + 30_000);
    expect(s.chats["fold:orca:th-bg"]?.bgWaiting).toBe(0);
    expect(rowStatus(s, "orca", tr)).toBe("done");
  });
});
