// An answer that comes after the person went to another view never takes them out of it.
import { describe, expect, it } from "vitest";
import type { Bot } from "../lib/protocol";
import { getDraft, setDraft } from "../app/drafts";
import { createStore, type BridgeLike } from "./store";

const tick = () => new Promise((r) => setTimeout(r, 0));
const bot = (name: string): Bot => ({
  name, display_name: name, is_default: name === "kami", model: "m", provider: "p", description: "", status: "online", running: false,
});
const row = (thread: string) => ({ thread, title: thread, cwd: "", started_at: 1, running: false, needs: false, message_count: 1, last: 1 });

/** A started store on kami's chat, which has the thread `t-old`; the answers to `held` wait for `answer`. */
async function started(held: string) {
  const waiting: { resolve: (v: unknown) => void; reject: (e: unknown) => void }[] = [];
  const bridge: BridgeLike = {
    connect: async () => {},
    onStatus: () => () => {},
    onAny: () => () => {},
    request: (async (op: string, params: Record<string, unknown> = {}) => {
      if (op === held) return new Promise<unknown>((resolve, reject) => waiting.push({ resolve, reject }));
      if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/tmp/demo" } };
      if (op === "bots.list") return { bots: [bot("kami"), bot("friren")] };
      if (op === "chat.open") return { session_id: `s-${params.bot}`, messages: [], running: false, lost: [], model: "m", provider: "p", reasoning: "" };
      if (op === "thread.list") return { threads: params.bot === "kami" ? [row("t-old")] : [] };
      if (op === "thread.open") return { thread: params.thread, messages: [], running: false, lost: [], model: "m", provider: "p", reasoning: "" };
      if (op === "elsewhere.list") return { sessions: [] };
      if (op === "routines.list") return { routines: [] };
      if (op === "automations.list") return { automations: [] };
      if (op === "models.options") return { providers: [], current: { model: "m", provider: "p", reasoning: "" }, reasoning_levels: [] };
      return {};
    }) as unknown as BridgeLike["request"],
  };
  const store = createStore(bridge);
  await store.actions.init();
  const s = () => store.getState();
  for (const k of ["kami", "fold:kami:t-old"]) setDraft(k, "");
  return {
    s,
    a: store.actions,
    said: (key: string) => (s().chats[key]?.items ?? []).flatMap((i) => (i.kind === "system" ? [i.text] : [])).join("\n"),
    /** Refuses the oldest request still out, or the one `at` places after it. */
    refuse: async (at = 0) => {
      await tick();
      waiting.splice(at, 1)[0].reject({ code: "gateway", message: "refused" });
      await tick();
    },
    answer: async (v: unknown) => {
      await tick();
      waiting.shift()!.resolve(v);
      await tick();
    },
  };
}

describe("a thread that could not start, told late", () => {
  it("in Settings: Settings stays, the chat behind it has the line, the words and a mark", async () => {
    for (const [thread, key] of [[null, "kami"], ["t-old", "fold:kami:t-old"]] as const) {
      const t = await started("thread.create");
      if (thread) await t.a.openThread("kami", thread);
      void t.a.newThread("kami");
      setDraft(`fold:kami:${t.s().ui.thread}`, "write the changelog");
      t.a.openSettings();
      await t.refuse();
      expect(t.s().ui).toMatchObject({ view: "settings", thread });
      expect(t.s().threads.kami.some((r) => r.pending)).toBe(false);
      expect(t.said(key)).toContain("refused");
      expect(getDraft(key)).toBe("write the changelog");
      expect(t.s().unread[key]).toBe(1);
      t.a.closeSettings();
      expect(t.s().ui).toMatchObject({ view: "chat", thread });
      expect(t.s().unread[key]).toBe(0);
    }
  });

  it("in another bot's chat: it stays, and the line is where the words went", async () => {
    const t = await started("thread.create");
    await t.a.openThread("kami", "t-old");
    void t.a.newThread("kami");
    setDraft(`fold:kami:${t.s().ui.thread}`, "write the changelog");
    void t.a.selectBot("friren");
    await t.refuse();
    expect(t.s().selectedBot).toBe("friren");
    expect(t.said("fold:kami:t-old")).toContain("refused");
    expect(getDraft("fold:kami:t-old")).toBe("write the changelog");
    expect(t.s().unread["fold:kami:t-old"]).toBe(1);
  });

  it("still on the pending chat: back in the chat it was pressed in, with no mark", async () => {
    const t = await started("thread.create");
    await t.a.openThread("kami", "t-old");
    void t.a.newThread("kami");
    await t.refuse();
    expect(t.s().ui).toMatchObject({ view: "chat", thread: "t-old" });
    expect(t.s().uninvited).toBe(true);
    expect(t.said("fold:kami:t-old")).toContain("refused");
    expect(t.s().unread["fold:kami:t-old"] ?? 0).toBe(0);
  });

  it("in another chat of the same bot: the line is where the words went, with a mark", async () => {
    const t = await started("thread.create");
    await t.a.openThread("kami", "t-old");
    void t.a.newThread("kami");
    setDraft(`fold:kami:${t.s().ui.thread}`, "write the changelog");
    void t.a.selectBot("kami");
    await t.refuse();
    expect(t.s().ui).toMatchObject({ view: "chat", thread: null });
    expect(getDraft("fold:kami:t-old")).toBe("write the changelog");
    expect(t.said("fold:kami:t-old")).toContain("refused");
    expect(t.said("kami")).toBe("");
    expect(t.s().unread["fold:kami:t-old"]).toBe(1);
  });

  it("under an open Kanban board: the board stays and the chat behind it is marked", async () => {
    const t = await started("thread.create");
    void t.a.newThread("kami");
    t.a.setKanbanBoard(true);
    await t.refuse();
    expect(t.s().ui).toMatchObject({ view: "chat", thread: null, kanbanBoard: true });
    expect(t.said("kami")).toContain("refused");
    expect(t.s().unread.kami).toBe(1);
    t.a.setKanbanBoard(false);
    expect(t.s().unread.kami).toBe(0);
  });

  it("pressed on a thread that is still starting: no mark stays on it once it has its real row", async () => {
    const t = await started("thread.create");
    void t.a.newThread("kami", { cwd: "/w/a" });
    void t.a.newThread("kami", { cwd: "/w/b" });
    setDraft(`fold:kami:${t.s().ui.thread}`, "write the changelog");
    t.a.openSettings();
    await t.refuse(1);
    await t.answer({ ...row("t-a"), model: "m", provider: "p", reasoning: "" });
    expect(t.s().ui).toMatchObject({ view: "settings", thread: null });
    expect(getDraft("kami")).toBe("write the changelog");
    expect(t.said("kami")).toContain("refused");
    expect(Object.entries(t.s().unread).filter(([, n]) => n)).toEqual([["kami", 1]]);
  });

  it("pressed on a pending thread that has its real row by now: the words go to the main chat, not to a gone thread", async () => {
    const t = await started("thread.create");
    void t.a.newThread("kami", { cwd: "/w/a" });
    void t.a.newThread("kami", { cwd: "/w/b" });
    setDraft(`fold:kami:${t.s().ui.thread}`, "write the changelog");
    await t.answer({ ...row("t-a"), model: "m", provider: "p", reasoning: "" });
    await t.refuse();
    expect(t.s().ui).toMatchObject({ view: "chat", thread: null });
    expect(getDraft("kami")).toBe("write the changelog");
    expect(t.said("kami")).toContain("refused");
  });
});

describe("other late answers", () => {
  it("a Stop that failed: Settings stays and the thread has the line", async () => {
    const t = await started("chat.interrupt");
    await t.a.openThread("kami", "t-old");
    void t.a.threadInterrupt("kami", "t-old");
    t.a.openSettings();
    await t.refuse();
    expect(t.s().ui).toMatchObject({ view: "settings", thread: "t-old" });
    expect(t.said("fold:kami:t-old")).toContain("refused");
  });

  it("a Stop that failed with nobody gone anywhere: from another page the bot's chat opens with the line, as before", async () => {
    const t = await started("chat.interrupt");
    t.a.openThreads();
    void t.a.threadInterrupt("kami", "t-old");
    await t.refuse();
    expect(t.s().ui.view).toBe("chat");
    expect(t.said("kami")).toContain("refused");
  });

  it("a restored checkpoint: Settings stays; with nobody gone anywhere its thread is open", async () => {
    for (const [leave, view] of [[true, "settings"], [false, "chat"]] as const) {
      const t = await started("rollback.restore");
      await t.a.openThread("kami", "t-old");
      void t.a.rollbackRestore("kami", "abc", { session: "t-old" });
      if (leave) t.a.openSettings();
      await t.answer({ success: true, history_removed: 2 });
      expect(t.s().ui).toMatchObject({ view, thread: "t-old" });
    }
  });
});
