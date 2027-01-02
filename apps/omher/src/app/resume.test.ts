import { quietBridge } from "../state/__fixtures__/bridge";
import { afterEach, describe, expect, it } from "vitest";
import { buildResume, continuesItself, forBots, parseResume, RESUME_VERSION, type ResumeInput, type ResumeSnap } from "./resume";
import { allDrafts, cancelRoomDraftRestore, clearDrafts, getDraft, loadDrafts, roomDraftKey, swarmDraftKey, setDraft } from "./drafts";
import { createSessions } from "../sessions/sessions";
import { MockHost } from "../sessions/host";
import { createStore, type BridgeLike } from "../state/store";

const T = 1_800_000_000_000;

const input = (over: Partial<ResumeInput> = {}): ResumeInput => ({
  bot: "kami",
  bots: ["kami", "friren"],
  view: "chat",
  session: null,
  panelOpen: true,
  panelTab: "runs",
  runsFull: true,
  runId: "run-1",
  drafts: { kami: "half a thought", friren: "", "agent:s1": "next step", "agent:s9": "gone", nobody: "x" },
  sessions: [
    { id: "s1", agent: "claude", cwd: "/w/web-app", startedAt: T, view: "chat", running: true, agentSession: "11111111-2222-4333-8444-555555555555", account: "work" },
    { id: "s2", agent: "pi", cwd: "/w/api", startedAt: T, view: "chat", running: true },
    { id: "s3", agent: "codex", cwd: "/w/old", startedAt: T, view: "chat", running: false, exitCode: 0 },
  ],
  messages: (id) => (id === "s1" ? [{ id: "m1", role: "user", text: "fix the 502s", ts: 1 }] : undefined),
  ...over,
});

describe("resume snapshot", () => {
  it("preserves separate Swarm drafts across restart without restoring any execution", () => {
    const id = "d6".repeat(16);
    const drafts = { [swarmDraftKey()]: "goal", [swarmDraftKey(id)]: "instructions", [swarmDraftKey(id, "t1")]: "one ticket" };
    const snap = buildResume(input({view: "swarm", drafts: {...drafts, "swarm/invalid/t1": "drop", "swarm:peer": "drop"}}), T);
    const restored = forBots(parseResume(JSON.stringify(snap))!, []);
    expect(restored.view).toBe("chat");
    expect(restored.drafts).toEqual(drafts);
  });

  it("round-trips the bot, panel, Plans view, drafts and sessions", () => {
    const snap = buildResume(input(), T);
    const back = parseResume(JSON.stringify(snap))!;
    expect(back).toEqual(snap);
    expect(back).toMatchObject({ v: RESUME_VERSION, at: T, bot: "kami", view: "chat", panelOpen: true, panelTab: "runs", runsFull: true, runId: "run-1" });
    // empty drafts and drafts of chats that are gone are not kept
    expect(back.drafts).toEqual({ kami: "half a thought", "agent:s1": "next step" });
    expect(back.sessions.map((s) => [s.id, s.agent, s.cwd, s.running, s.account ?? null])).toEqual([
      ["s1", "claude", "/w/web-app", true, "work"],
      ["s2", "pi", "/w/api", true, null],
      ["s3", "codex", "/w/old", false, null],
    ]);
    expect(back.sessions[0].messages).toEqual([{ id: "m1", role: "user", text: "fix the 502s", ts: 1 }]);
  });

  it("keeps where the open plan was asked for, none for a TERMINALS session's, and drops one it cannot read", () => {
    const runLink = { from: { bot: "kami", thread: null }, on: { bot: "kami", thread: "s1" } };
    const snap = buildResume(input({ runId: "build", runLink }), T);
    expect(parseResume(JSON.stringify(snap))).toMatchObject({ runId: "build", runLink });
    expect(parseResume(JSON.stringify(buildResume(input({ runLink: null }), T)))!.runLink).toBeNull();
    for (const bad of [undefined, "kami", { from: runLink.from }, { ...runLink, on: { bot: "kami" } }])
      expect(parseResume(JSON.stringify({ ...snap, runLink: bad }))).not.toHaveProperty("runLink");
  });

  it("keeps every session, however many; only the newest 20 keep their chat's messages", () => {
    const many = Array.from({ length: 25 }, (_, n) => ({ id: `s${n + 1}`, agent: "claude" as const, cwd: "/w", startedAt: T, view: "terminal" as const, running: true, agentSession: `1111111${n % 10}-2222-4333-8444-555555555555` }));
    const msgs = (id: string) => [{ id: `m-${id}`, role: "user" as const, text: `hi ${id}`, ts: 1 }];
    const snap = buildResume(input({ sessions: many, messages: msgs, view: "session", session: "s25" }), T);
    expect(snap.sessions.map((s) => s.id)).toEqual(many.map((s) => s.id));
    expect(snap.session).toBe("s25");
    expect(snap.sessions.filter((s) => s.messages).map((s) => s.id)).toEqual(many.slice(0, 20).map((s) => s.id));
    const back = parseResume(JSON.stringify(snap))!;
    expect(back.sessions.map((s) => [s.id, s.agentSession])).toEqual(many.map((s) => [s.id, s.agentSession]));
    expect(back.sessions.filter((s) => s.messages).length).toBe(20);
    expect(back.session).toBe("s25");
  });

  it("keeps the open thread of the bot's chat, and none for a session, Settings or a bot that is gone", () => {
    const snap = buildResume({ ...input(), thread: "th-1" }, T);
    expect(parseResume(JSON.stringify(snap))!.thread).toBe("th-1");
    expect(buildResume({ ...input({ view: "settings" }), thread: "th-1" }, T).thread).toBeNull();
    expect(buildResume({ ...input({ view: "session", session: "s2" }), thread: "th-1" }, T).thread).toBeNull();
    expect(forBots(snap, ["friren"]).thread).toBeNull();
    // a snapshot from before the field: no thread
    const { thread: _t, ...old } = snap;
    expect(parseResume(JSON.stringify(old))!.thread).toBeNull();
  });

  it("an open session is the view; Settings is not (a restart opens the chat behind it)", () => {
    expect(buildResume(input({ view: "session", session: "s2" }), T)).toMatchObject({ view: "session", session: "s2" });
    expect(buildResume(input({ view: "settings" }), T)).toMatchObject({ view: "chat", session: null });
    // a session id that is not in the list
    expect(buildResume(input({ view: "session", session: "s7" }), T)).toMatchObject({ view: "chat", session: null });
  });

  it("ignores a missing, malformed or other-version snapshot", () => {
    const good = buildResume(input(), T);
    for (const raw of [null, "", "{", "[]", "null", '"x"', "{}"]) expect(parseResume(raw), String(raw)).toBeNull();
    expect(parseResume(JSON.stringify({ ...good, v: 0 }))).toBeNull();
    expect(parseResume(JSON.stringify({ ...good, v: RESUME_VERSION + 1 }))).toBeNull();
    expect(parseResume(JSON.stringify({ ...good, at: "yesterday" }))).toBeNull();
    expect(parseResume(JSON.stringify({ ...good, sessions: {} }))).toBeNull();
    expect(parseResume(JSON.stringify({ ...good, drafts: [] }))).toBeNull();
    expect(parseResume(JSON.stringify({ ...good, bot: 7 }))).toBeNull();
  });

  it("drops bad rows and fields, keeps the good ones", () => {
    const good = buildResume(input(), T);
    const raw = {
      ...good,
      panelTab: "nope",
      session: "s1",
      view: "session",
      sessions: [
        good.sessions[0],
        { ...good.sessions[1], agent: "/bin/bash" }, // a path, never an agent id
        { ...good.sessions[2], id: "../x" },
        { ...good.sessions[2], cwd: "" },
        good.sessions[0], // the same id twice
        "junk",
        { ...good.sessions[2], view: "tty", messages: [{ id: "a", role: "system", text: "x", ts: 1 }, { id: "b", role: "assistant", text: "ok", ts: 2 }] },
      ],
      drafts: { kami: 3, friren: "hi" },
    };
    const back = parseResume(JSON.stringify(raw))!;
    expect(back.panelTab).toBe("details");
    expect(back.sessions.map((s) => s.id)).toEqual(["s1", "s3"]);
    expect(back.sessions[1]).toMatchObject({ view: "chat", messages: [{ id: "b", role: "assistant", text: "ok", ts: 2 }] });
    expect(back.drafts).toEqual({ friren: "hi" });
    expect(back).toMatchObject({ view: "session", session: "s1" });
    // a session's names are kept when they are strings of a sane length, dropped otherwise
    const named = parseResume(JSON.stringify({ ...raw, sessions: [{ ...good.sessions[0], title: "Mine", agentTitle: 7, promptTitle: "x".repeat(201) }] }))!;
    expect(named.sessions[0].title).toBe("Mine");
    expect(named.sessions[0].agentTitle).toBeUndefined();
    expect(named.sessions[0].promptTitle).toBeUndefined();
    // the open session was dropped: back to the chat
    expect(parseResume(JSON.stringify({ ...raw, session: "s2" }))).toMatchObject({ view: "chat", session: null });
  });

  it("keeps that an ended session's CLI could not continue its conversation, and only for an ended one", () => {
    const good = buildResume(input(), T);
    const raw = (resumeFailed: unknown, running: boolean) => JSON.stringify({ ...good, sessions: [{ ...good.sessions[2], running, resumeFailed }] });
    expect(parseResume(raw(true, false))!.sessions[0].resumeFailed).toBe(true);
    expect(parseResume(raw(true, true))!.sessions[0].resumeFailed).toBeUndefined();
    expect(parseResume(raw("yes", false))!.sessions[0].resumeFailed).toBeUndefined();
  });

  it("an unknown bot takes its panel, Plans view and draft with it", () => {
    const snap = parseResume(JSON.stringify(buildResume(input(), T)))!;
    expect(forBots(snap, ["kami", "friren"])).toEqual(snap);
    const gone = forBots(snap, ["friren"]);
    expect(gone).toMatchObject({ bot: null, panelOpen: false, runsFull: false, runId: null });
    expect(gone.drafts).toEqual({ "agent:s1": "next step" });
    expect(gone.sessions).toHaveLength(3);
  });

  it("keeps thread drafts (fold:<bot>:<thread>) for known bots and drops them for unknown bots", () => {
    const snap = parseResume(
      JSON.stringify(
        buildResume(
          input({
            drafts: {
              kami: "main draft",
              "fold:kami:t-1": "thread draft",
              "fold:friren:t-2": "other thread draft",
              "fold:ghost:t-9": "orphan thread draft",
            },
          }),
          T,
        ),
      ),
    )!;
    expect(snap.drafts).toEqual({
      kami: "main draft",
      "fold:kami:t-1": "thread draft",
      "fold:friren:t-2": "other thread draft",
    });
    const pruned = forBots(snap, ["friren"]);
    expect(pruned.drafts).toEqual({ "fold:friren:t-2": "other thread draft" });
  });

  it("keeps a room separate from a remote bot on a computer named Room", () => {
    const room = roomDraftKey("room-a");
    const other = roomDraftKey("room-b");
    const peer = "room:room-a";
    expect(room).not.toBe(peer);
    const drafts = { kami: "main", [peer]: "remote", [room]: "unsent A", [other]: "unsent B" };
    const snap = parseResume(JSON.stringify(buildResume(input({ bots: ["kami", peer], drafts }), T)))!;
    expect(snap.drafts).toEqual(drafts);
    expect(forBots(snap, ["friren"]).drafts).toEqual({ [room]: "unsent A", [other]: "unsent B" });
    expect(buildResume(input({ drafts }), T).drafts).toEqual({ kami: "main", [room]: "unsent A", [other]: "unsent B" });
  });

  it("Claude Code, Codex and OmO continue by themselves; the others wait for Resume", () => {
    expect(continuesItself({ agent: "claude", view: "chat", agentSession: "u" })).toBe(true);
    expect(continuesItself({ agent: "codex", view: "chat", agentSession: "t" })).toBe(true);
    // OmO continues with --session (a real omo answered from its earlier turn after a restart)
    expect(continuesItself({ agent: "omo", view: "chat", agentSession: "01a1ca42-38d5-7b6b-b3e9-d76953dcecd0" })).toBe(true);
    expect(continuesItself({ agent: "claude", view: "chat" })).toBe(false);
    for (const agent of ["pi", "omp", "grok", "omh"] as const) expect(continuesItself({ agent, view: "chat", agentSession: "x" })).toBe(false);
  });
});

describe("drafts", () => {
  afterEach(clearDrafts);
  it("keeps long text intact while editing, and bounds the saved copy", () => {
    const key = roomDraftKey("r1");
    const text = "a".repeat(20_001);
    setDraft(key, text);
    expect(getDraft(key)).toHaveLength(text.length);
    expect(buildResume(input({ drafts: allDrafts() }), T).drafts[key]).toHaveLength(20_000);
  });

  it("clears only the sent draft and puts a rejected message back in its original room", async () => {
    const first = roomDraftKey("a");
    const second = roomDraftKey("b");
    const store = createStore({
      ...quietBridge(),
      request: (async (_op: string, params: { room_id: string }) => ({
        accepted: params.room_id !== "a", driver_started: false,
      })) as BridgeLike["request"],
    });
    try {
      setDraft(first, "  original\n");
      const sending = store.actions.roomsSend("kami", "a", "original");
      expect(getDraft(first)).toBe("");
      setDraft(second, "in the other room");
      await sending;
      expect(getDraft(first)).toBe("  original\n");
      expect(getDraft(second)).toBe("in the other room");
      await store.actions.roomsSend("kami", "b", "in the other room");
      expect(allDrafts()).toEqual({ [first]: "  original\n" });
    } finally {
      store.dispose();
    }
  });

  it("a file pick supersedes text and reply recovery only in the edited room", async () => {
    const restored: string[] = [];
    const store = createStore({
      ...quietBridge(),
      request: (async () => ({ accepted: false, driver_started: false })) as BridgeLike["request"],
    });
    try {
      const send = (room: string, text: string) => store.actions.roomsSend("kami", room, text, {
        onRestore: () => restored.push(room),
      });
      const first = send("a", "first message");
      const untouched = send("b", "reply");
      const fileOnly = send("c", "");
      const retyped = send("d", "same text");
      cancelRoomDraftRestore("a");
      cancelRoomDraftRestore("c");
      setDraft(roomDraftKey("d"), "same text");
      await Promise.all([first, untouched, fileOnly, retyped]);
      expect(allDrafts()).toEqual({ [roomDraftKey("b")]: "reply", [roomDraftKey("d")]: "same text" });
      expect(restored).toEqual(["b"]);
    } finally {
      store.dispose();
    }
  });

  it("a late failure cannot undo newer typing, an explicit clear or a successful disband", async () => {
    const key = roomDraftKey("a");
    let fail!: () => void;
    let disbanded = false;
    const store = createStore({
      ...quietBridge(),
      request: ((op: string) => op === "rooms.send"
        ? new Promise((_, reject) => { fail = () => reject(new Error("offline")); })
        : Promise.resolve({ disbanded })) as BridgeLike["request"],
    });
    try {
      setDraft(key, "old");
      const pending = store.actions.roomsSend("kami", "a", "old");
      setDraft(key, "new");
      fail();
      await expect(pending).rejects.toThrow("offline");
      expect(getDraft(key)).toBe("new");
      const clearing = store.actions.roomsSend("kami", "a", "new");
      setDraft(key, "later");
      setDraft(key, "");
      fail();
      await expect(clearing).rejects.toThrow("offline");
      expect(getDraft(key)).toBe("");
      setDraft(key, "kept");
      await store.actions.roomsDisband("kami", "a");
      expect(getDraft(key)).toBe("kept");
      const leaving = store.actions.roomsSend("kami", "a", "kept");
      disbanded = true;
      await store.actions.roomsDisband("kami", "a");
      fail();
      await expect(leaving).rejects.toThrow("offline");
      expect(getDraft(key)).toBe("");
      setDraft(roomDraftKey("b"), "other room");
      setDraft("room:a", "peer chat");
      setDraft(key, "discarded on disband");
      await store.actions.roomsDisband("kami", "a");
      expect(allDrafts()).toEqual({ [roomDraftKey("b")]: "other room", "room:a": "peer chat" });
      const first = store.actions.roomsSend("kami", "c", "first message");
      fail();
      await expect(first).rejects.toThrow("offline");
      expect(getDraft(roomDraftKey("c"))).toBe("first message");
    } finally {
      store.dispose();
    }
  });

  it("keeps unsent text per chat; a saved draft never overwrites one typed since", () => {
    setDraft("kami", "typing");
    setDraft("friren", "x");
    setDraft("friren", "");
    expect(allDrafts()).toEqual({ kami: "typing" });
    loadDrafts({ kami: "older", "agent:s1": "saved" });
    expect(getDraft("kami")).toBe("typing");
    expect(getDraft("agent:s1")).toBe("saved");
    expect(getDraft("nobody")).toBe("");
  });
});

// ---- SESSIONS restore against the mock host ---------------------------------------------------

const saved = (): ResumeSnap["sessions"] => [
  { id: "s2", agent: "claude", cwd: "/w/web-app", startedAt: T, view: "chat", running: true, agentSession: "11111111-2222-4333-8444-555555555555", account: "work", messages: [{ id: "m1", role: "user", text: "fix it", ts: 1 }] },
  { id: "s3", agent: "codex", cwd: "/w/api", startedAt: T, view: "terminal", running: true, agentSession: "codex-thread-1" },
  { id: "s4", agent: "pi", cwd: "/w/pi", startedAt: T, view: "chat", running: true, promptTitle: "Port the parser", agentTitle: "Parser port", title: "Mine" },
  { id: "s5", agent: "grok", cwd: "/w/g", startedAt: T, view: "terminal", running: true },
  { id: "s6", agent: "claude", cwd: "/w/done", startedAt: T, view: "chat", running: false, exitCode: 0, agentSession: "22222222-2222-4333-8444-555555555555" },
];

describe("sessions restore", () => {
  it("a DSH session saved by omher 0.2.4 (deepseek-bot's terminal) comes back ended with a plain line and starts nothing", async () => {
    const g: Record<string, unknown> = {};
    const store = createStore(quietBridge());
    const ss = createSessions(new MockHost(g), () => store);
    ss.restore([
      { id: "s7", agent: "dsh", cwd: "/w/bot", startedAt: T, view: "terminal", running: true, agentSession: "33333333-2222-4333-8444-555555555555" },
      { id: "s8", agent: "dsh", cwd: "/w/bot", startedAt: T, view: "chat", running: false, exitCode: 0, agentSession: "session-8c11e2bc-9f55-4bcb-a597-19ea472184e8" },
    ]);
    await new Promise((r) => setTimeout(r, 30));
    const [old, now] = ss.getState().list;
    expect(old).toMatchObject({ id: "s7", view: "chat", status: "exited", error: "This DSH session ran deepseek-bot (omher 0.2.4). DSH is DeepSeek Harness now: Restart starts it in this folder." });
    expect(old.paused).toBeUndefined();
    expect(old.agentSession).toBeUndefined();
    expect(now).toMatchObject({ id: "s8", view: "chat", status: "exited", agentSession: "session-8c11e2bc-9f55-4bcb-a597-19ea472184e8" });
    expect(((g.__omherSessionCalls ?? []) as { op: string }[]).filter((c) => c.op !== "reset" && !c.op.startsWith("file.") && !c.op.startsWith("history."))).toEqual([]);
    // Restart: the old one starts DeepSeek Harness fresh in its folder, the new one continues its harness session
    await ss.restart("s7");
    await ss.restart("s8");
    const starts = (g.__omherSessionCalls as { op: string; agent?: string; resume?: string }[]).filter((c) => c.op === "chat.start" || c.op === "start");
    expect(starts.map(({ op, agent, resume }) => ({ op, agent, resume }))).toEqual([
      { op: "chat.start", agent: "dsh", resume: undefined },
      { op: "chat.start", agent: "dsh", resume: "session-8c11e2bc-9f55-4bcb-a597-19ea472184e8" },
    ]);
  });

  // TERMINALS (2026-11-16): chat-mode CLI sessions are replaced by bot threads; a saved one is kept (its chat and files)
  // but never starts again by itself
  it("a saved chat-mode session starts nothing by itself; a terminal one comes back paused; ended ones stay ended; once only", async () => {
    const g: Record<string, unknown> = {};
    const store = createStore(quietBridge());
    const ss = createSessions(new MockHost(g), () => store);
    ss.restore(saved());
    ss.restore(saved()); // a second restore in the same page load does nothing
    await new Promise((r) => setTimeout(r, 30));
    // file housekeeping (the saved attachments of sessions that are gone) starts no program
    const calls = (g.__omherSessionCalls as { op: string; agent?: string; cwd?: string; resume?: string; account?: string }[]).filter((c) => c.op !== "reset" && !c.op.startsWith("file.") && !c.op.startsWith("history."));
    expect(calls).toEqual([]);
    const by = (id: string) => ss.getState().list.find((r) => r.id === id)!;
    expect(by("s2")).toMatchObject({ status: "exited", view: "chat", paused: true });
    expect(by("s3")).toMatchObject({ status: "exited", view: "chat", paused: true });
    expect(by("s4")).toMatchObject({ status: "exited", paused: true });
    expect(by("s5")).toMatchObject({ status: "exited", paused: true, view: "terminal" });
    expect(by("s6")).toMatchObject({ status: "exited", exitCode: 0 });
    expect(by("s6").paused).toBeUndefined();
    // its name comes back with it (the person's, the agent's and the first-message summary)
    expect(by("s4")).toMatchObject({ title: "Mine", agentTitle: "Parser port", promptTitle: "Port the parser" });
    expect(by("s5").title).toBeUndefined();
    // the chat shows what was said before the restart
    expect(store.getState().chats["agent:s2"].messages.map((m) => m.text)).toEqual(["fix it"]);

    // Resume starts a paused one once; a second click does nothing
    await ss.resume("s4");
    await ss.resume("s4");
    await ss.resume("s6"); // not paused: nothing
    const pi = (g.__omherSessionCalls as { op: string; agent?: string }[]).filter((c) => c.op === "chat.start" && c.agent === "pi");
    expect(pi).toHaveLength(1);
    expect(by("s4").paused).toBeUndefined();
    // new sessions get the next id, never a restored one's
    const id = ss.draft();
    expect(id).toBe("s7");
  });

  it("a New session chat that never started comes back as a draft and is never started; its unsent text too", async () => {
    const g: Record<string, unknown> = {};
    const store = createStore(quietBridge());
    const ss = createSessions(new MockHost(g), () => store);
    const id = ss.draft();
    ss.setDraft(id, { agent: "codex", cwd: "/w/api" });
    setDraft(`agent:${id}`, "half a thought");
    const r = ss.getState().list[0];
    const snap = buildResume(
      {
        bot: "kami",
        bots: ["kami"],
        view: "session",
        session: id,
        panelOpen: false,
        panelTab: "details",
        runsFull: false,
        runId: null,
        drafts: allDrafts(),
        sessions: [{ id: r.id, agent: r.agent, cwd: r.cwd, startedAt: r.startedAt, view: r.view, running: false, draft: true }],
        messages: () => undefined,
      },
      T,
    );
    const back = parseResume(JSON.stringify(snap))!;
    expect(back.sessions).toEqual([{ id, agent: "codex", cwd: "/w/api", startedAt: r.startedAt, view: "chat", running: false, draft: true }]);
    expect(back.view).toBe("session");
    expect(back.drafts[`agent:${id}`]).toBe("half a thought");
    // a hand-edited snapshot cannot make a draft run
    expect(parseResume(JSON.stringify({ ...snap, sessions: [{ ...snap.sessions[0], running: true }] }))!.sessions[0].running).toBe(false);

    const g2: Record<string, unknown> = {};
    const ss2 = createSessions(new MockHost(g2), () => createStore(quietBridge()));
    ss2.restore(back.sessions);
    await ss2.loadAgents();
    await new Promise((res) => setTimeout(res, 30));
    expect(ss2.getState().list).toEqual([expect.objectContaining({ id, status: "draft", agent: "codex", cwd: "/w/api" })]);
    expect(((g2.__omherSessionCalls as { op: string }[] | undefined) ?? []).filter((c) => c.op !== "reset" && !c.op.startsWith("file.") && !c.op.startsWith("history."))).toEqual([]);
    // + reuses it rather than opening a second one
    expect(ss2.draft()).toBe(id);
  });

  it("an empty saved list leaves nothing, and a later restore does nothing", async () => {
    const g: Record<string, unknown> = {};
    const store = createStore(quietBridge());
    const ss = createSessions(new MockHost(g), () => store);
    ss.restore([]);
    ss.restore(saved());
    expect(ss.getState().list).toEqual([]);
  });
});
