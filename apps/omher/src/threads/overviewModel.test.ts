import { describe, expect, it } from "vitest";
import { initialState, reduce, type Action, type AppState } from "../state/store";
import type { Bot, BridgeEvent } from "../lib/protocol";
import type { ThreadRow } from "./types";
import { buildOverview, folderLeaf, threadsBadgeState } from "./overviewModel";

const T0 = 1_800_000_000_000;
const ev = (s: AppState, e: BridgeEvent, now = T0) => reduce(s, { type: "event", ev: e, now } as Action);

function bot(name: string, display_name: string, status: Bot["status"] = "online"): Bot {
  return {
    name,
    display_name,
    is_default: name === "hermes",
    model: "claude-opus",
    provider: "anthropic",
    description: "",
    status,
    running: false,
  };
}

function row(thread: string, title: string, extra: Partial<ThreadRow> = {}): ThreadRow {
  return {
    thread,
    title,
    cwd: "/work/repo",
    started_at: 100,
    running: false,
    needs: false,
    message_count: 2,
    last: 200,
    ...extra,
  };
}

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
  it("groups multi-bot threads, prioritizes needs_you > running > unread, and computes counts", () => {
    const s = seedMultiBot();
    const data = buildOverview(s, T0 + 15_000, "all", "");

    expect(data.counts).toEqual({ total: 5, working: 1, needs: 1, unread: 2, done: 3 });
    expect(data.anyRunning).toBe(true);
    // Kami has a needs_you thread so Kami comes ahead of Hermes (which has running)
    expect(data.groups.map((g) => g.bot.name)).toEqual(["kami", "hermes"]);
    expect(data.groups[0]!.entries.map((e) => e.row.thread)).toEqual(["k-2", "k-3", "k-1"]);
    expect(data.groups[1]!.entries.map((e) => e.row.thread)).toEqual(["h-2", "h-1"]);

    const h2 = data.groups[1]!.entries[0]!;
    expect(h2.status).toBe("running");
    expect(h2.liveStep).toBe("Running pytest");
    expect(h2.elapsedSec).toBe(15);
    expect(h2.plan).toMatchObject({ done: 1, total: 2 });

    const k2 = data.groups[0]!.entries[0]!;
    expect(k2.status).toBe("needs_you");
    expect(k2.ask).toContain("deploy prod");

    const k3 = data.groups[0]!.entries[1]!;
    expect(k3.status).toBe("done");
    expect(k3.unread).toBe(1);
    expect(k3.recent.at(-1)?.text).toBe("Cleanup complete");
  });

  it("filters by status and search query across bots, titles, folders, and live steps", () => {
    const s = seedMultiBot();
    expect(buildOverview(s, T0 + 10_000, "needs_you", "").groups.flatMap((g) => g.entries.map((e) => e.row.thread))).toEqual(["k-2"]);
    expect(buildOverview(s, T0 + 10_000, "active", "").groups.flatMap((g) => g.entries.map((e) => e.row.thread))).toEqual(["k-2", "h-2"]);
    expect(buildOverview(s, T0 + 10_000, "unread", "").groups.flatMap((g) => g.entries.map((e) => e.row.thread))).toEqual(["k-2", "k-3"]);
    expect(buildOverview(s, T0 + 10_000, "all", "pytest").groups.flatMap((g) => g.entries.map((e) => e.row.thread))).toEqual(["h-2"]);
    expect(buildOverview(s, T0 + 10_000, "all", "api").groups.flatMap((g) => g.entries.map((e) => e.row.thread))).toEqual(["h-1"]);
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
});
