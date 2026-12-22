import { afterEach, describe, expect, it, vi } from "vitest";
import { appendTextToDraft, clearDrafts, getDraft, setDraft } from "../app/drafts";
import { noteServerMode } from "../app/remote";
import type { Bot } from "../lib/protocol";
import type { SessionRec } from "../sessions/agents";
import { termDraftKey } from "../sessions/termConv";
import { panelDraftKey, panelTarget } from "./panelTarget";

const bot: Bot = {
  name: "test", display_name: "test", is_default: false, model: "", provider: "", description: "",
  status: "online", running: false,
};
const rec: SessionRec = { id: "s1", agent: "claude", open: "terminal", status: "running", view: "terminal", startedAt: 1, cwd: "/example" };
const ui = { view: "chat", session: "s1", thread: "" };
const state = {
  ui, selectedBot: bot.name, bots: [bot], chats: { test: { sessionId: "chat1" } },
  hello: { bridge: "mock", hermes: { home: "/home/test" } },
};
const sessions = { list: [{ ...rec, on: "" }], agents: [] };
vi.mock("../state/store", () => ({ getStore: () => ({ getState: () => state }) }));
vi.mock("../sessions/sessions", () => ({
  getSessions: () => ({ getState: () => sessions, chatKey: () => "session-chat" }),
}));
vi.mock("../sessions/termActivity", () => ({ termActs: { get: () => ({ cwd: "/current" }) } }));

afterEach(() => {
  clearDrafts();
  noteServerMode(null);
  ui.view = "chat";
  ui.thread = "";
  state.bots = [bot];
  state.chats.test.sessionId = "chat1";
  sessions.list = [{ ...rec, on: "" }];
});

describe("workspace ownership", () => {
  it("allows review across local conversations but only on the same bridge and home", () => {
    const scope = () => panelTarget({ bot })?.recoveryScope;
    const original = scope();
    expect(original).toBeTruthy();
    state.chats.test.sessionId = "chat2";
    expect(scope()).toBe(original);
    const { hello } = state;
    try {
      state.hello = { ...hello, bridge: "real" };
      expect(scope()).not.toBe(original);
      state.hello = { ...hello, hermes: { home: "/home/other" } };
      expect(scope()).not.toBe(original);
      state.hello = { ...hello, hermes: { home: "" } };
      expect(scope()).toBeNull();
    } finally {
      state.hello = hello;
    }
    noteServerMode({ mode: "remote", host: "other.example" });
    expect(scope()).toBeNull();
  });

  it("uses the current thread or chat and separates conversations and servers", () => {
    const original = panelTarget({ bot })!;
    expect(original.draftKey).toBe("test");
    ui.thread = "thread1";
    expect(panelDraftKey({ bot })).toBe("fold:test:thread1");
    expect(panelTarget({ bot })?.key).not.toBe(original.key);
    ui.thread = "";
    state.chats.test.sessionId = "chat2";
    expect(panelTarget({ bot })?.key).not.toBe(original.key);
    state.chats.test.sessionId = "chat1";
    noteServerMode({ mode: "remote", host: "other.example" });
    expect(panelTarget({ bot })?.key).not.toBe(original.key);
    noteServerMode(null);
    expect(panelTarget({ bot })?.key).toBe(original.key);
  });

  it("rejects a stale bot after switching to a peer of the same name", () => {
    const peer: Bot = { ...bot, host: { kind: "ssh", host: "example", peer: "peer", label: "Example" } };
    state.bots = [peer];
    expect(panelTarget({ bot })).toBeNull();
    expect(panelTarget({ bot: peer })?.remote).toBe(true);
    expect(panelTarget({ bot: peer })?.recoveryScope).toBeNull();
  });

  it("keeps a terminal review apart from a peer bot named term:s1", () => {
    const peer = "term:s1";
    setDraft(peer, "peer note");
    ui.view = "session";
    const key = panelDraftKey({ cwd: rec.cwd, sessionId: rec.id })!;
    expect(appendTextToDraft(key, "review")).toBe("review");
    expect(getDraft(peer)).toBe("peer note");
  });

  it("identifies each local terminal incarnation and refuses stale panels and remote folders", () => {
    const selection = { cwd: rec.cwd, sessionId: rec.id };
    expect(panelTarget(selection)).toBeNull();
    ui.view = "session";
    expect(panelTarget({ bot })).toBeNull();
    expect(panelTarget({ ...selection, sessionId: "s2" })).toBeNull();
    const local = panelTarget(selection)!;
    expect(local).toMatchObject({ draftKey: termDraftKey(rec), remote: false });
    sessions.list[0].startedAt++;
    expect(panelTarget(selection)?.key).not.toBe(local.key);
    expect(local.recoveryScope).toBeTruthy();
    expect(panelTarget(selection)?.recoveryScope).toBe(local.recoveryScope);
    sessions.list[0].on = "server";
    expect(panelTarget(selection)).toMatchObject({ remote: true, draftKey: null });
    expect(panelTarget(selection)?.recoveryScope).toBeNull();
    sessions.list[0] = { ...rec, agent: "shell", on: "" };
    expect(panelTarget(selection)).toBeNull();
    expect(panelTarget({ ...selection, cwd: "/current" })).toMatchObject({ draftKey: null, remote: false });
    sessions.list[0].status = "draft";
    expect(panelDraftKey({ ...selection, cwd: "/current" })).toBe("session-chat");
  });
});
