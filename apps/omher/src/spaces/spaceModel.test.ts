// Unit and store integration tests for Spaces project threads (#4112).
import { describe, expect, it } from "vitest";
import type { BridgeStatus } from "../lib/bridge";
import type { Bot, BridgeEvent } from "../lib/protocol";
import type { SessionRec } from "../sessions/agents";
import { createStore, initialState, reduce, selectAsks, type Action, type AppState, type BridgeLike } from "../state/store";
import type { HermesProject, ThreadRow } from "../threads/types";
import {
  NO_PROJECT_SPACE_ID,
  buildSpaces,
  defaultSpaceBot,
  formatSpaceSummary,
  matchFolderToProject,
  moveTargetsForBot,
  newThreadBots,
  spaceThreadOptions,
  type SpaceSummaryLabels,
} from "./spaceModel";

const T0 = 1_800_000_000_000;
const ev = (s: AppState, e: BridgeEvent, now = T0) => reduce(s, { type: "event", ev: e, now } as Action);

const LABELS: SpaceSummaryLabels = {
  waiting: (n) => `${n} waiting`,
  failed: (n) => `${n} failed`,
  done: (n) => `${n} done`,
  running: (n) => `${n} running`,
  threads: (n) => (n === 1 ? "1 thread" : `${n} threads`),
  sessions: (n) => (n === 1 ? "1 terminal" : `${n} terminals`),
};

function bot(name: string, display_name: string, status: Bot["status"] = "online"): Bot {
  return {
    name,
    display_name,
    is_default: name === "kami",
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
    cwd: "",
    started_at: 100,
    running: false,
    needs: false,
    message_count: 2,
    last: 200,
    ...extra,
  };
}

function proj(id: string, name: string, path: string, extra: Partial<HermesProject> = {}): HermesProject {
  return {
    id,
    name,
    path,
    folders: [path],
    is_auto: false,
    ...extra,
  };
}

function term(id: string, cwd: string, status: SessionRec["status"] = "running"): SessionRec {
  return {
    id,
    agent: "shell",
    title: "Shell",
    cwd,
    status,
    startedAt: 100,
  } as SessionRec;
}

describe("spaceModel — project grouping, sorting, and summaries (#4112)", () => {
  it("groups 10 threads across 3 Hermes projects + folder-less into 4 Spaces with waiting first and No project last", () => {
    let s = initialState();
    s = reduce(s, { type: "bots", bots: [bot("kami", "Kami")] });
    s = { ...s, ui: { ...s.ui, roster: ["kami"] } };
    s = reduce(s, {
      type: "projects",
      bot: "kami",
      data: {
        supported: true,
        projects: [
          proj("p-fit", "Fitness App", "/work/fitness-app"),
          proj("p-shop", "Shop Website", "/work/shop-website"),
          proj("p-trip", "Travel Planner", "/work/travel-planner"),
        ],
        session_projects: { "t-9": "p-trip" },
      },
    } as Action);
    s = reduce(s, {
      type: "threads",
      bot: "kami",
      threads: [
        row("t-1", "Log workout screen", { cwd: "/work/fitness-app", last: 100 }),
        row("t-2", "Fix heart-rate sync", { cwd: "/work/fitness-app/ios", last: 110 }),
        row("t-3", "Add streak chart", { cwd: "/work/fitness-app-worktrees/feat/streak", last: 120 }),
        row("t-4", "Checkout totals", { cwd: "/work/shop-website", last: 300 }),
        row("t-5", "Stripe webhook", { cwd: "/work/shop-website", last: 310 }),
        row("t-6", "Cart empty state", { cwd: "/work/shop-website", last: 320 }),
        row("t-7", "Flight search", { cwd: "/work/travel-planner", last: 200 }),
        row("t-8", "Hotel filters", { cwd: "/work/travel-planner", last: 210 }),
        row("t-9", "Packing checklist", { cwd: "", last: 220 }), // matched via Hermes sessionProjects
        row("t-10", "Quick brainstorm", { cwd: "", last: 500 }), // no folder, no project -> No project
      ],
    } as Action);

    // Put Fitness App in waiting + 2 running so it surfaces first despite lower last-activity timestamps
    s = ev(s, { event: "turn.start", bot: "kami", session: "t-1" } as BridgeEvent, T0);
    s = ev(
      s,
      {
        event: "approval.request",
        bot: "kami",
        session: "t-1",
        request_id: "req-fit-1",
        title: "Run tests",
        command: "npm test",
        choices: ["once", "deny"],
      } as BridgeEvent,
      T0 + 1000,
    );
    s = ev(s, { event: "turn.start", bot: "kami", session: "t-2" } as BridgeEvent, T0);
    s = ev(s, { event: "turn.start", bot: "kami", session: "t-3" } as BridgeEvent, T0);

    // Shop Website has 1 failed thread
    s = ev(s, { event: "turn.start", bot: "kami", session: "t-4" } as BridgeEvent, T0);
    s = ev(s, { event: "turn.end", bot: "kami", session: "t-4", outcome: "error" } as BridgeEvent, T0 + 1000);

    const spaces = buildSpaces(s, [term("s-1", "/work/shop-website")], [], [], { noProjectLabel: "No project" });
    expect(spaces.map((sp) => sp.name)).toEqual(["Fitness App", "Shop Website", "Travel Planner", "No project"]);

    // Fitness App: waiting first, then running newest-first (root, nested subfolder, linked worktree)
    const fit = spaces[0]!;
    expect(fit.threads.map((x) => x.row.thread)).toEqual(["t-1", "t-3", "t-2"]);
    expect(fit.counts).toMatchObject({ waiting: 1, running: 2, totalThreads: 3 });

    const fitSum = formatSpaceSummary(fit.counts, LABELS);
    expect(fitSum.full).toBe("1 waiting, 2 running");
    // Narrow sidebar collapses to the single most urgent state
    expect(fitSum.primary).toBe("1 waiting");
    expect(fitSum.rest).toBe(", 2 running");
    expect(fitSum.tone).toBe("waiting");

    // Shop Website includes its terminal alongside its 3 threads
    const shop = spaces[1]!;
    expect(shop.threads).toHaveLength(3);
    expect(shop.terminals.map((r) => r.id)).toEqual(["s-1"]);
    expect(formatSpaceSummary(shop.counts, LABELS)).toMatchObject({
      primary: "1 failed",
      full: "1 failed, 1 running",
      tone: "failed",
    });

    // Travel Planner includes t-9 via Hermes session_projects map
    expect(spaces[2]!.threads.map((x) => x.row.thread).sort()).toEqual(["t-7", "t-8", "t-9"]);

    // No project is always last even though t-10 had the newest timestamp
    const none = spaces[3]!;
    expect(none.id).toBe(NO_PROJECT_SPACE_ID);
    expect(none.isNoProject).toBe(true);
    expect(none.threads.map((x) => x.row.thread)).toEqual(["t-10"]);
  });

  it("matches the innermost project folder and linked git worktrees", () => {
    const projects = [
      proj("outer", "Workspace", "/work"),
      proj("inner", "Fitness App", "/work/fitness"),
    ];
    expect(matchFolderToProject("/work/fitness/src", projects)?.id).toBe("inner");
    expect(matchFolderToProject("/work/fitness-worktrees/feat/a", projects)?.id).toBe("inner");
    expect(matchFolderToProject("/work/other", projects)?.id).toBe("outer");
    expect(matchFolderToProject("/tmp/scratch", projects)).toBeNull();
  });

  it("respects per-profile project isolation while merging two bots in the same project folder", () => {
    let s = initialState();
    s = reduce(s, { type: "bots", bots: [bot("kami", "Kami"), bot("friren", "Friren")] });
    s = { ...s, ui: { ...s.ui, roster: ["kami", "friren"] } };
    s = reduce(s, {
      type: "projects",
      bot: "kami",
      data: {
        supported: true,
        projects: [
          proj("k-fit", "Fitness App", "/work/fitness"),
          proj("k-secret", "Kami Only", "/work/kami-only"),
        ],
        session_projects: {},
      },
    } as Action);
    s = reduce(s, {
      type: "projects",
      bot: "friren",
      data: {
        supported: true,
        projects: [
          proj("f-fit", "Fitness App", "/work/fitness"),
          proj("f-docs", "Docs", "/work/docs"),
        ],
        session_projects: {},
      },
    } as Action);
    s = reduce(s, {
      type: "threads",
      bot: "kami",
      threads: [row("k1", "Build API", { cwd: "/work/fitness" })],
    } as Action);
    s = reduce(s, {
      type: "threads",
      bot: "friren",
      threads: [
        row("f1", "Review API", { cwd: "/work/fitness" }),
        row("f2", "Unassigned folder", { cwd: "/work/kami-only" }),
      ],
    } as Action);

    // Move targets for friren must ONLY list friren's Hermes projects, never kami's
    expect(moveTargetsForBot(s, "friren").map((x) => x.name)).toEqual(["Fitness App", "Docs"]);
    expect(moveTargetsForBot(s, "kami").map((x) => x.name)).toEqual(["Fitness App", "Kami Only"]);

    // Both bots' threads in /work/fitness merge into one Fitness App Space
    const spaces = buildSpaces(s, [], [], [], { noProjectLabel: "No project" });
    const fit = spaces.find((sp) => sp.cwd === "/work/fitness")!;
    expect(fit.threads.map((x) => `${x.bot.name}:${x.row.thread}`).sort()).toEqual(["friren:f1", "kami:k1"]);
    expect(fit.bots.sort()).toEqual(["friren", "kami"]);

    // Friren's thread in /work/kami-only does NOT get tagged with Kami's private project id
    const kamiOnly = spaces.find((sp) => sp.cwd === "/work/kami-only")!;
    expect(kamiOnly.projectIds.friren).toBeUndefined();
    expect(kamiOnly.projectIds.kami).toBe("k-secret");
  });

  it("falls back cleanly to folder grouping when Hermes lacks projects.*", () => {
    let s = initialState();
    s = reduce(s, { type: "bots", bots: [bot("kami", "Kami")] });
    s = { ...s, ui: { ...s.ui, roster: ["kami"] } };
    s = reduce(s, {
      type: "projects",
      bot: "kami",
      data: {
        supported: false,
        projects: [],
        session_projects: {},
      },
    } as Action);
    s = reduce(s, {
      type: "threads",
      bot: "kami",
      threads: [
        row("t-a", "Repo thread", { cwd: "/work/alpha" }),
        row("t-wt", "Worktree thread", { cwd: "/work/alpha-worktrees/feat/x" }),
        row("t-none", "Loose chat", { cwd: "" }),
      ],
    } as Action);

    const spaces = buildSpaces(s, [term("s-a", "/work/alpha")], ["/work/beta"], [], {
      noProjectLabel: "No project",
    });
    expect(spaces.map((sp) => sp.name)).toEqual(["alpha", "beta", "No project"]);
    // Both repo thread and its linked worktree thread land in the same `alpha` Space
    expect(spaces[0]!.threads.map((x) => x.row.thread).sort()).toEqual(["t-a", "t-wt"]);
    expect(spaces[0]!.terminals.map((r) => r.id)).toEqual(["s-a"]);
    expect(spaces[2]!.id).toBe(NO_PROJECT_SPACE_ID);

    // Move targets fall back to known folders when projects.* is unsupported
    expect(moveTargetsForBot(s, "kami", ["/work/alpha", "/work/beta"]).map((x) => x.cwd)).toEqual([
      "/work/alpha",
      "/work/beta",
    ]);
  });
});

describe("the bot New thread in a Space starts on", () => {
  const mini: Bot = { ...bot("mac:mini", "Mini"), host: { kind: "ssh", peer: "mac", label: "Mac mini", host: "demo@host.example" } };
  const online = [mini, bot("kami", "Kami"), bot("friren", "Friren")];

  /** The name the `+` of the Space at `cwd` (null: No project) starts on, with `mac:mini` listed first in it. */
  function target(cwd: string | null, opts: { added?: string[]; terms?: SessionRec[]; server?: boolean } = {}) {
    let s = reduce(initialState(), { type: "bots", bots: online });
    s = { ...s, ui: { ...s.ui, roster: online.map((b) => b.name) } };
    const projects = { "mac:mini": [proj("r-shared", "Shared", "/work/shared"), proj("r-away", "Away", "/home/demo/away")], friren: [proj("f-shared", "Shared", "/work/shared")] };
    for (const [name, list] of Object.entries(projects)) {
      s = reduce(s, { type: "projects", bot: name, data: { supported: true, projects: list, session_projects: {} } });
    }
    s = reduce(s, { type: "threads", bot: "mac:mini", threads: [row("r1", "Loose")] });
    s = reduce(s, { type: "threads", bot: "kami", threads: [row("k1", "In a folder", { cwd: "/work/solo" })] });
    const space = buildSpaces(s, opts.terms ?? [], opts.added ?? [], [], { noProjectLabel: "No project" }).find((sp) => sp.cwd === cwd)!;
    return defaultSpaceBot(space, newThreadBots(space, online, !!opts.server), "mac:mini");
  }

  it("is one of this computer for a folder, and none for a folder only another computer's bots name", () => {
    expect(target("/work/shared")).toBe("friren"); // the Space's own bot here, before the first one online
    expect(target("/work/solo")).toBe("kami");
    expect(target("/home/demo/away")).toBeNull(); // never a bot here with a path from over there
    // the same path is a folder here too once a terminal or an added folder names it
    expect(target("/home/demo/away", { terms: [term("s1", "/home/demo/away")] })).toBe("kami");
    expect(target("/home/demo/away", { added: ["/home/demo/away"] })).toBe("kami");
    // a folder inside it says nothing about the path itself
    expect(target("/home/demo/away", { terms: [term("s1", "/home/demo/away/sub")] })).toBeNull();
    expect(target("/home/demo/away", { added: ["/home/demo/away/sub"] })).toBeNull();
  });

  it("is given this computer's own folder of a project both computers name by one id, never the path over there", () => {
    let s = reduce(initialState(), { type: "bots", bots: online });
    s = { ...s, ui: { ...s.ui, roster: online.map((b) => b.name) } };
    const list = (name: string, projects: HermesProject[]) => {
      s = reduce(s, { type: "projects", bot: name, data: { supported: true, projects, session_projects: {} } });
    };
    const only = () => buildSpaces(s, [], [], [], { noProjectLabel: "No project" }).find((sp) => sp.name === "App")!;
    list("mac:mini", [proj("app", "App", "/home/demo/app", { folders: ["/home/demo/app", "/home/demo/lib"] })]);
    expect(only()).toMatchObject({ cwd: "/home/demo/app", cwdHere: false });
    // a thread here in another folder of the project over there does not make that project's path one of ours
    s = reduce(s, { type: "threads", bot: "friren", threads: [row("f1", "Lib", { cwd: "/home/demo/lib" })] });
    expect(only().threads.map((x) => x.row.thread)).toEqual(["f1"]);
    expect(only()).toMatchObject({ cwd: "/home/demo/app", cwdHere: false });
    list("kami", [proj("app", "App", "/work/app")]);
    expect(only()).toMatchObject({ cwd: "/work/app", cwdHere: true });
    expect(defaultSpaceBot(only(), newThreadBots(only(), online, false), "mac:mini")).toBe("kami");
  });

  it("uses only the server bot with a registered project, leaving No project alone", () => {
    expect(target("/work/shared", { server: true })).toBe("friren");
    expect(target("/work/solo", { server: true })).toBeNull();
    expect(target("/home/demo/away", { server: true })).toBeNull();
    expect(target(null)).toBe("mac:mini");
    expect(target(null, { server: true })).toBe("mac:mini");
  });
});

describe("store integration — new thread cwd, moveThread, and inline ask resolution (#4112)", () => {
  function fixture(legacy = false) {
    const calls: { op: string; params: any }[] = [];
    let emit: ((e: BridgeEvent) => void) | null = null;
    const bridge: BridgeLike = {
      connect: async () => {},
      onAny: (h) => {
        emit = h;
        return () => {
          emit = null;
        };
      },
      onStatus: (_h: (s: BridgeStatus) => void) => () => {},
      request: (async (op: string, params: any) => {
        calls.push({ op, params });
        if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
        if (op === "bots.list") return { bots: [bot("kami", "Kami")] };
        if (op === "chat.open") return { session_id: "s-kami", messages: [], running: false, lost: [], model: "m", provider: "p", reasoning: "high" };
        if (op === "thread.list") return { threads: [] };
        if (op === "projects.list") {
          return {
            supported: true,
            projects: [
              proj("p-fit", "Fitness App", "/work/fitness"),
              proj("p-shop", "Shop Website", "/work/shop"),
            ],
            session_projects: {},
          };
        }
        if (op === "thread.project" && legacy) throw new Error("unknown_op");
        if (op === "thread.create" || op === "thread.project") {
          return {
            thread: "th-1",
            title: params.title ?? "",
            cwd: op === "thread.project" ? "/work/fitness" : params.cwd ?? "",
            started_at: 100,
            running: false,
            needs: false,
            message_count: 0,
            model: "m",
            provider: "p",
            reasoning: "",
          };
        }
        if (op === "thread.move") {
          return { thread: params.thread, cwd: params.cwd };
        }
        if (op === "approval.respond") return {};
        return {};
      }) as BridgeLike["request"],
    };
    const store = createStore(bridge);
    return { store, calls, emit: (e: BridgeEvent) => emit?.(e) };
  }

  it.each([false, true])("sends a single project id and never retries as plain create (legacy: %s)", async (legacy) => {
    const f = fixture(legacy);
    await f.store.actions.init();
    const spaces = () => buildSpaces(f.store.getState(), [], [], [], { noProjectLabel: "No project" });
    const fitness = () => spaces().find((sp) => sp.name === "Fitness App")!;
    const opts = spaceThreadOptions(fitness(), "kami", true);
    const start = () => f.store.actions.newThread("kami", opts);
    const tid = legacy ? null : "th-1";
    expect(await Promise.all([start(), start()])).toEqual([tid, tid]);
    expect(f.calls.filter((c) => ["thread.create", "thread.project"].includes(c.op))).toEqual([
      { op: "thread.project", params: { bot: "kami", project_id: "p-fit", key: expect.any(String) } },
    ]);
    expect(fitness().threads.map((e) => e.row.thread)).toEqual(legacy ? [] : [tid]);
  });

  it("starts a new thread in the Space folder, moves it to another project, and updates state when answering an ask", async () => {
    const f = fixture();
    await f.store.actions.init();

    // 1. Start a new thread from Fitness App Space -> passes cwd to thread.create
    const tid = await f.store.actions.newThread("kami", { cwd: "/work/fitness" });
    expect(tid).toBe("th-1");
    expect(f.calls.find((c) => c.op === "thread.create")?.params).toMatchObject({
      bot: "kami",
      cwd: "/work/fitness",
    });

    let spaces = buildSpaces(f.store.getState(), [], [], [], { noProjectLabel: "No project" });
    expect(spaces.find((sp) => sp.name === "Fitness App")?.threads.map((x) => x.row.thread)).toEqual(["th-1"]);

    // 2. Move the thread to Shop Website -> calls thread.move and moves it between Spaces
    await f.store.actions.moveThread("kami", "th-1", "/work/shop");
    expect(f.calls.find((c) => c.op === "thread.move")?.params).toEqual({
      bot: "kami",
      thread: "th-1",
      cwd: "/work/shop",
    });
    spaces = buildSpaces(f.store.getState(), [], [], [], { noProjectLabel: "No project" });
    expect(spaces.find((sp) => sp.name === "Fitness App")?.threads).toHaveLength(0);
    expect(spaces.find((sp) => sp.name === "Shop Website")?.threads.map((x) => x.row.thread)).toEqual(["th-1"]);

    // 3. Raise an approval ask on the thread, open the Space page, and answer it inline (same store action Cards uses)
    f.emit({ event: "turn.start", bot: "kami", session: "th-1" } as BridgeEvent);
    f.emit({
      event: "approval.request",
      bot: "kami",
      session: "th-1",
      request_id: "req-inline-1",
      title: "Run tests",
      command: "pnpm test",
      choices: ["once", "deny"],
    } as BridgeEvent);

    f.store.actions.openSpace(spaces.find((sp) => sp.name === "Shop Website")!.id);
    expect(f.store.getState().ui.view).toBe("space");
    expect(selectAsks(f.store.getState())).toHaveLength(1);
    spaces = buildSpaces(f.store.getState(), [], [], [], { noProjectLabel: "No project" });
    expect(spaces.find((sp) => sp.name === "Shop Website")?.counts.waiting).toBe(1);

    // Answering the approval clears it from Needs you AND the Space's waiting count
    await f.store.actions.respondApproval("req-inline-1", "once", "fold:kami:th-1");
    expect(selectAsks(f.store.getState())).toHaveLength(0);
    spaces = buildSpaces(f.store.getState(), [], [], [], { noProjectLabel: "No project" });
    expect(spaces.find((sp) => sp.name === "Shop Website")?.counts.waiting).toBe(0);

    // A card that lists several jobs, answered from the same place, names the ones left ticked
    f.emit({
      event: "approval.request", bot: "kami", session: "th-1", request_id: "jobs-1", title: "t", command: "c", choices: ["once", "deny"],
      jobs: [{ index: 1, name: "Pack", summary: "a" }, { index: 2, name: "Water", summary: "b" }],
    } as BridgeEvent);
    f.store.actions.tickJob("jobs-1", 1, false, "fold:kami:th-1");
    await f.store.actions.respondApproval("jobs-1", "once", "fold:kami:th-1");
    expect(f.calls.filter((c) => c.op === "approval.respond").at(-1)?.params).toEqual({
      bot: "kami", session: "th-1", request_id: "jobs-1", choice: "once", include: [2],
    });

    f.store.dispose();
  });
});
