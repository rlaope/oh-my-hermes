import { describe, expect, it, vi } from "vitest";
import { cleanPrompt, createTermShare, MockShare, PENDING_MAX, statusOf, WAIT_NOTE_MS, type ShareRequest, type ShareStatus } from "./termShare";
import { LOOK_MS, type Look } from "./termDeliver";
import type { SessionRec } from "./agents";
import { clearAgentStates, setAgentState } from "./agentState";
import type { getSessions } from "./sessions";

const rec = (over: Partial<SessionRec> = {}): SessionRec => ({ id: "s1", linkId: "abcdefgh23", agent: "shell", cwd: "/home/you/code/web-app", startedAt: 1_700_000_000_000, status: "running", view: "terminal", ...over });

/** A clock with timers run by hand. */
function clock() {
  let now = 1_700_000_000_000;
  let n = 0;
  const q: { at: number; id: number; fn: () => void }[] = [];
  const flush = async () => {
    for (let i = 0; i < 20; i++) await Promise.resolve();
  };
  return {
    now: () => now,
    later: (fn: () => void, ms: number) => {
      q.push({ at: now + ms, id: ++n, fn });
      return n;
    },
    cancel: (id: unknown) => {
      const i = q.findIndex((x) => x.id === id);
      if (i >= 0) q.splice(i, 1);
    },
    async run(ms = 0) {
      const end = now + ms;
      await flush();
      for (;;) {
        q.sort((a, b) => a.at - b.at || a.id - b.id);
        const next = q[0];
        if (!next || next.at > end) break;
        q.shift();
        now = next.at;
        next.fn();
        await flush();
      }
      now = end;
    },
  };
}

function world(list: SessionRec[], o: { canType?: boolean } = {}) {
  /** what each terminal was sent, as the parts of typeAllowed */
  const typed: { id: string; text: string }[] = [];
  const io = { canType: o.canType ?? true, working: false, dialog: false, agent: "shell", keyAt: 0 };
  const files: Record<string, ShareStatus> = {};
  const inbox: ShareRequest[] = [];
  const g = { __omherShareFiles: files, __omherMockInbox: inbox };
  const host = new MockShare(g);
  const st = { list, agents: null, unseen: {} };
  let shown = "";
  const c = clock();
  const typeAllowed = vi.fn(async (id: string, part: string, text = "") => {
    if (!io.canType) return { rev: null, dropped: false };
    if (part === "paste") {
      typed.push({ id, text });
      shown = text;
    }
    return { rev: 0, dropped: false };
  });
  const sessions = {
    getState: () => st,
    byLink: (l: string) => st.list.find((r) => r.linkId === l) ?? null,
    typeAllowed,
    deliverLook: (id: string): Look | null =>
      st.list.some((r) => r.id === id)
        ? {
            running: io.canType,
            front: { agent: io.agent, run: 1 },
            bracketed: true,
            composing: false,
            working: io.working,
            keyAt: io.keyAt,
            draftKey: false,
            rev: 0,
            holding: true,
            screen: () => ({ dialog: io.dialog, box: null, shown }),
          }
        : null,
    // a fresh look at the front: the shell alone in front
    deliverFront: async () => (io.canType ? { other: false } : null),
    canType: () => io.canType,
  } as unknown as ReturnType<typeof getSessions>;
  const share = createTermShare(host, () => sessions, c);
  let n = 0;
  const ask = (prompt: string, link = "abcdefgh23", from = "Kami") => g.__omherMockInbox.push({ id: `r${++n}`, link, prompt, from, session: "x" });
  const enters = () => typeAllowed.mock.calls.filter((x) => x[1] === "enter").length;
  return { share, typed, g, st, ask, io, c, enters };
}

describe("a bot's request to type into a terminal", () => {
  it("types nothing until the person allows it, and nothing at all when they deny it", async () => {
    const w = world([rec()]);
    await w.share.publish();
    w.ask("rm -rf build\n");
    await w.share.poll();
    expect(w.share.pending()).toHaveLength(1);
    expect(w.typed).toEqual([]);
    // more looks, more time: still nothing typed
    await w.share.publish();
    await w.share.poll();
    await w.c.run(5000);
    expect(w.typed).toEqual([]);
    await w.share.answer(w.share.pending()[0]!.key, "deny");
    expect(w.share.pending()).toEqual([]);
    expect(w.typed).toEqual([]);
  });

  it("Allow once pastes that one prompt, then Enter; the next request asks again", async () => {
    const w = world([rec()]);
    await w.share.publish();
    w.ask("run the tests");
    await w.share.poll();
    await w.share.answer(w.share.pending()[0]!.key, "once");
    await w.c.run();
    expect(w.typed).toEqual([{ id: "s1", text: "run the tests" }]);
    expect(w.enters()).toBe(1);
    expect(w.share.pending()).toEqual([]);
    w.ask("again");
    await w.share.poll();
    expect(w.share.pending()).toHaveLength(1);
    expect(w.typed).toHaveLength(1);
  });

  it("every request asks on its own card: two from Kami are two cards, and the second types nothing until its own Allow", async () => {
    const w = world([rec()]);
    await w.share.publish();
    w.ask("one", "abcdefgh23", "Kami");
    await w.share.poll();
    await w.share.answer(w.share.pending()[0]!.key, "once");
    await w.c.run();
    expect(w.typed.map((x) => x.text)).toEqual(["one"]);
    w.ask("two", "abcdefgh23", "Kami");
    w.ask("three", "abcdefgh23", "Kami");
    await w.share.poll();
    expect(w.share.pending().map((p) => [p.from, p.prompt])).toEqual([["Kami", "two"], ["Kami", "three"]]);
    // more looks: nothing more typed
    await w.share.publish();
    await w.share.poll();
    await w.c.run(20_000);
    expect(w.typed.map((x) => x.text)).toEqual(["one"]);
    await w.share.answer(w.share.pending()[0]!.key, "once");
    await w.c.run();
    expect(w.typed.map((x) => x.text)).toEqual(["one", "two"]);
    expect(w.share.pending().map((p) => p.prompt)).toEqual(["three"]);
    // there is no standing grant to give
    expect("granted" in w.share).toBe(false);
  });

  it("drops requests for unknown links, chat sessions and drafts, and takes control and format characters out", async () => {
    const w = world([rec(), rec({ id: "s3", linkId: "cccccccccc", agent: "claude", view: "chat" }), rec({ id: "s4", linkId: "dddddddddd", status: "draft" })]);
    await w.share.publish();
    w.share.arrive([
      { id: "a", link: "qqqqqqqqqq", prompt: "x", from: "b", session: "" },
      { id: "b", link: "../../etc", prompt: "x", from: "b", session: "" },
      { id: "c", link: "cccccccccc", prompt: "x", from: "b", session: "" },
      { id: "d", link: "dddddddddd", prompt: "x", from: "b", session: "" },
      { id: "e", link: "abcdefgh23", prompt: "\x07\x1b\u200b", from: "b", session: "" },
      { id: "f", link: "abcdefgh23", prompt: "go\x1b[2J\r\nnow\x9b \u202Eexe.txt", from: "b", session: "" },
    ]);
    expect(w.share.pending().map((p) => [p.id, p.prompt])).toEqual([["f", "go[2J\nnow exe.txt"]]);
    expect(cleanPrompt("a\tb\x00c\x7fd\ne")).toBe("abcd\ne");
  });

  it("an allowed prompt waits with its reason while a dialog is on screen, then types", async () => {
    const w = world([rec()]);
    await w.share.publish();
    w.ask("run the tests");
    await w.share.poll();
    const key = w.share.pending()[0]!.key;
    w.io.dialog = true;
    await w.share.answer(key, "once");
    await w.c.run(3000);
    expect(w.typed).toEqual([]);
    expect(w.share.pending()[0]?.deliver).toEqual({ phase: "waiting", hold: "dialog" });
    // Deny still works while it waits
    w.io.dialog = false;
    w.io.working = true;
    await w.c.run(LOOK_MS);
    expect(w.share.pending()[0]?.deliver).toEqual({ phase: "waiting", hold: "working" });
    await w.share.answer(key, "now");
    await w.c.run();
    expect(w.typed.map((x) => x.text)).toEqual(["run the tests"]);
    expect(w.share.pending()).toEqual([]);
  });

  it("a program that changed since the request: refused, the card says so until dismissed", async () => {
    const w = world([rec()]);
    await w.share.publish();
    w.ask("x");
    await w.share.poll();
    const key = w.share.pending()[0]!.key;
    w.io.agent = "claude";
    await w.share.answer(key, "once");
    await w.c.run();
    expect(w.share.pending()[0]?.deliver).toEqual({ phase: "done", outcome: "refused", why: "changed" });
    await w.share.answer(key, "deny"); // over: Deny does nothing more
    expect(w.share.pending()).toHaveLength(1);
    await w.share.answer(key, "dismiss");
    expect(w.share.pending()).toEqual([]);
    expect(w.typed).toEqual([]);
  });

  it("Allow on a terminal that takes no input now types nothing and keeps the card", async () => {
    const w = world([rec()]);
    await w.share.publish();
    w.io.canType = false;
    w.ask("two");
    await w.share.poll();
    expect(w.share.pending().map((p) => p.prompt)).toEqual(["two"]);
    await w.share.answer(w.share.pending()[0]!.key, "once");
    await w.c.run(1000);
    expect(w.typed).toEqual([]);
    expect(w.share.pending()[0]?.failed).toBe(true);
  });

  it("a request that waits goes when its session is closed", async () => {
    const w = world([rec()]);
    await w.share.publish();
    w.ask("x");
    await w.share.poll();
    expect(w.share.pending()).toHaveLength(1);
    w.st.list = [];
    await w.share.publish();
    expect(w.share.pending()).toEqual([]);
    expect(w.typed).toEqual([]);
  });

  it("at most PENDING_MAX cards per terminal, and a request the same as a waiting one gets none", async () => {
    const w = world([rec()]);
    await w.share.publish();
    w.ask("same");
    w.ask("same");
    for (let i = 0; i < PENDING_MAX + 2; i++) w.ask(`p${i}`);
    await w.share.poll();
    expect(w.share.pending().map((p) => p.prompt)).toEqual(["same", "p0", "p1"]);
    await w.share.publish();
    // the last one past the cap is what the status file tells
    expect(w.g.__omherShareFiles.abcdefgh23?.request).toMatchObject({ id: "r7", outcome: "refused", reason: "too_many" });
  });
});

describe("the status file tells the bot what came of its request", () => {
  it("waiting on the person, then typed, denied or refused, by the request's own id and with no prompt text", async () => {
    const w = world([rec()]);
    await w.share.publish();
    w.ask("secret words");
    await w.share.poll();
    await w.share.publish();
    const f = () => w.g.__omherShareFiles.abcdefgh23!;
    expect(f().request).toMatchObject({ id: "r1", outcome: "waiting", reason: "person" });
    await w.share.answer(w.share.pending()[0]!.key, "once");
    await w.c.run();
    await w.share.publish();
    expect(f().request).toMatchObject({ id: "r1", outcome: "typed", reason: "" });
    w.ask("again");
    await w.share.poll();
    await w.share.answer(w.share.pending()[0]!.key, "deny");
    await w.share.publish();
    expect(f().request).toMatchObject({ id: "r2", outcome: "denied", reason: "" });
    expect(JSON.stringify(f())).not.toContain("secret");
  });

  it("the person typing, a draft or a composition reaches the bot as one code, never which (N1)", async () => {
    const w = world([rec()]);
    await w.share.publish();
    w.ask("x");
    await w.share.poll();
    // the person keeps typing in the terminal
    w.io.keyAt = w.c.now() + 60_000;
    await w.share.answer(w.share.pending()[0]!.key, "once");
    await w.c.run(WAIT_NOTE_MS);
    expect(w.share.pending()[0]!.deliver).toEqual({ phase: "waiting", hold: "typing" });
    await w.share.publish();
    expect(w.g.__omherShareFiles.abcdefgh23!.request).toMatchObject({ id: "r1", outcome: "waiting", reason: "in_use" });
  });

  it("a wait's changing reason is told at most every WAIT_NOTE_MS", async () => {
    const w = world([rec()]);
    await w.share.publish();
    w.ask("x");
    await w.share.poll();
    w.io.dialog = true;
    await w.share.answer(w.share.pending()[0]!.key, "once");
    await w.c.run();
    await w.share.publish();
    const f = () => w.g.__omherShareFiles.abcdefgh23!.request;
    // the card's wait for the person was just told: the dialog's wait is told once WAIT_NOTE_MS passed
    expect(f()).toMatchObject({ outcome: "waiting", reason: "person" });
    await w.c.run(WAIT_NOTE_MS - 1000);
    await w.share.publish();
    expect(f()).toMatchObject({ outcome: "waiting", reason: "person" });
    await w.c.run(1000);
    await w.share.publish();
    expect(f()).toMatchObject({ outcome: "waiting", reason: "dialog" });
    // a refusal is told at once
    w.io.agent = "claude";
    await w.c.run(LOOK_MS);
    await w.share.publish();
    expect(f()).toMatchObject({ outcome: "refused", reason: "changed" });
  });
});

describe("the status file", () => {
  it("is written for each TERMINALS session, rewritten only on change, removed when it is gone", async () => {
    const w = world([rec(), rec({ id: "s9", linkId: "eeeeeeeeee", status: "draft" })]);
    await w.share.publish(1_700_000_005_000);
    expect(Object.keys(w.g.__omherShareFiles)).toEqual(["abcdefgh23"]);
    expect(w.g.__omherShareFiles.abcdefgh23).toMatchObject({ title: "Terminal", agent: "shell", cwd: "/home/you/code/web-app", started: 1_700_000_000_000, lastLine: "" });
    w.st.list = [];
    await w.share.publish();
    expect(w.g.__omherShareFiles).toEqual({});
  });

  it("says ended or done for a session that stopped", () => {
    expect(statusOf(rec({ status: "exited", exitCode: 0 }), null, undefined, 0)?.state).toBe("done");
    expect(statusOf(rec({ status: "exited", exitCode: 2 }), null, undefined, 0)?.state).toBe("ended");
    expect(statusOf(rec({ paused: true }), null, undefined, 0)?.state).toBe("ended");
    expect(statusOf(rec({ linkId: undefined }), null, undefined, 0)).toBeNull();
  });

  it("says what a waiting Claude Code or Codex waits for, and nothing more of it", () => {
    const r = rec({ agent: "claude", open: "terminal" });
    setAgentState("s1", { state: "waiting", wait: "permission", by: "list" });
    expect(statusOf(r, null, undefined, 0)).toMatchObject({ state: "waiting", wait: "permission" });
    setAgentState("s1", { state: "working", by: "transcript" });
    const working = statusOf(r, null, undefined, 0);
    expect(working?.state).toBe("working");
    expect(working && "wait" in working).toBe(false);
    // a limit is no wait for the person: the state as before, no kind
    setAgentState("s1", { state: "limited", reason: "resets 9pm", by: "transcript" });
    expect(statusOf(r, null, undefined, 0)).not.toHaveProperty("wait");
    clearAgentStates();
  });
});

describe("a bot row's preview", () => {
  it("shows an omher terminal link as that terminal's title, never the raw address", async () => {
    const { getSessions } = await import("./sessions");
    const { plain } = await import("../sidebar/BotRow");
    const ss = getSessions();
    const id = ss.startTerminal("shell", "/w/preview")!;
    ss.rename(id, "checkout build");
    const link = ss.linkOf(id)!;
    expect(plain(`The build runs in ${link} now.`)).toBe("The build runs in checkout build now.");
    expect(plain("Old one: omher://terminal/zzzzzzzzzz")).toBe("Old one: Terminal not on this computer");
    expect(plain(`[the build](${link})`)).toBe("the build");
    expect(plain("no links here")).toBe("no links here");
  });
});

describe("a prompt the agent would read as a command, not a prompt (N3)", () => {
  it("is flagged on the card for the agents where that is true, never refused", async () => {
    const { promptFlag } = await import("./termShare");
    expect(promptFlag("claude", "!rm -rf build")).toBe("shell");
    expect(promptFlag("claude", "/permissions")).toBe("command");
    expect(promptFlag("codex", "/config")).toBe("command");
    expect(promptFlag("codex", "!ls")).toBe("shell");
    expect(promptFlag("claude", "run the tests")).toBeNull();
    // only as its very first character: a leading space or one later in the text is plain text
    expect(promptFlag("claude", " /config")).toBeNull();
    expect(promptFlag("claude", "check a/b and !c")).toBeNull();
    // a shell reads them as it always does: nothing to flag
    expect(promptFlag("shell", "/usr/bin/true")).toBeNull();
    expect(promptFlag("shell", "!!")).toBeNull();
  });
});
