// The delivery of a bot's allowed prompt into a terminal (termDeliver.ts): every reason it waits, the refusals, the
// paste seen or never seen, the box changing after the paste, the person's keys held and replayed in order with the
// 20 s cap, a second delivery queued behind the first, and Send now with its hard stops.
import { describe, expect, it } from "vitest";
import {
  changed,
  check,
  cleanPrompt,
  commitStep,
  createDeliverer,
  createKeyHold,
  ECHO_WAIT_MS,
  HOLD_MAX_MS,
  leavesDraft,
  LOOK_MS,
  passiveReport,
  pasteEchoed,
  stillTaking,
  TAKE_MS,
  TYPING_QUIET_MS,
  type DeliverState,
  type Front,
  type Look,
  type FreshFront,
  type ScreenLook, freshCheck, safeText, lookWhileEnding } from "./termDeliver";

const NOW = 1_000_000;
const CLAUDE: Front = { agent: "claude", conv: "c-1", run: 1 };

function look(o: Partial<Omit<Look, "screen">> = {}, screen: Partial<ScreenLook> = {}): Look {
  return {
    running: true,
    front: CLAUDE,
    bracketed: true,
    composing: false,
    working: false,
    keyAt: 0,
    draftKey: false,
    rev: 0,
    holding: false,
    ...o,
    screen: () => ({ dialog: false, box: { found: true, empty: true }, shown: "", ...screen }),
  };
}
const ready = { now: NOW, taking: false, force: false };

describe("the ready check", () => {
  it("passes for a running agent with an empty box, nothing on screen and nobody typing", () => {
    expect(check(look(), CLAUDE, "run the tests", ready)).toBeNull();
  });

  it("holds for each reason, in order", () => {
    expect(check(look({ running: false }), CLAUDE, "x", ready)).toEqual({ hold: "closed" });
    expect(check(look({ composing: true }), CLAUDE, "x", ready)).toEqual({ hold: "composing" });
    expect(check(look({ working: true }), CLAUDE, "x", ready)).toEqual({ hold: "working" });
    expect(check(look(), CLAUDE, "x", { ...ready, taking: true })).toEqual({ hold: "taking" });
    expect(check(look({ keyAt: NOW - TYPING_QUIET_MS + 1 }), CLAUDE, "x", ready)).toEqual({ hold: "typing" });
    expect(check(look({ keyAt: NOW - TYPING_QUIET_MS }), CLAUDE, "x", ready)).toBeNull();
    expect(check(look({}, { dialog: true }), CLAUDE, "x", ready)).toEqual({ hold: "dialog" });
    expect(check(look({}, { box: { found: false, empty: false } }), CLAUDE, "x", ready)).toEqual({ hold: "nobox" });
    expect(check(look({}, { box: { found: true, empty: false } }), CLAUDE, "x", ready)).toEqual({ hold: "draft" });
  });

  it("believes the person's unfinished line for a while after the key, and always for a program whose box is not read", () => {
    // 4 s after a key that left a draft: the screen may lag, the key is believed
    expect(check(look({ keyAt: NOW - 4000, draftKey: true }), CLAUDE, "x", ready)).toEqual({ hold: "draft" });
    // later the screen is believed (Esc or Ctrl+C emptied the box)
    expect(check(look({ keyAt: NOW - 6000, draftKey: true }), CLAUDE, "x", ready)).toBeNull();
    // a shell: only the keys tell
    const shell = { agent: "shell", run: 1 };
    expect(check(look({ front: shell, keyAt: NOW - 60_000, draftKey: true }, { box: null }), shell, "x", ready)).toEqual({ hold: "draft" });
    expect(check(look({ front: shell, keyAt: NOW - 60_000, draftKey: false }, { box: null }), shell, "x", ready)).toBeNull();
  });

  it("adds the holds its CLI reports of itself, and never clears one the screen gives", () => {
    expect(check(look({ agent: { state: "waiting", wait: "permission" } }), CLAUDE, "x", ready)).toEqual({ hold: "dialog" });
    expect(check(look({ agent: { state: "waiting", wait: "question" } }), CLAUDE, "x", { ...ready, force: true })).toEqual({ hold: "dialog" });
    // a bare "waiting" that names nothing is not a wait on the person
    expect(check(look({ agent: { state: "waiting" } }), CLAUDE, "x", ready)).toBeNull();
    expect(check(look({ agent: { state: "working" } }), CLAUDE, "x", ready)).toEqual({ hold: "working" });
    expect(check(look({ agent: { state: "working" } }), CLAUDE, "x", { ...ready, force: true })).toBeNull();
    expect(check(look({ agent: { state: "limited" } }), CLAUDE, "x", { ...ready, force: true })).toEqual({ hold: "limited" });
    expect(check(look({ agent: { state: "signedOut" } }), CLAUDE, "x", { ...ready, force: true })).toEqual({ hold: "signedout" });
    // the CLI says idle or done: the screen's dialog still holds
    expect(check(look({ agent: { state: "done" } }, { dialog: true }), CLAUDE, "x", ready)).toEqual({ hold: "dialog" });
    expect(check(look({ agent: { state: "idle" } }, { box: { found: true, empty: false } }), CLAUDE, "x", ready)).toEqual({ hold: "draft" });
  });

  it("refuses a changed program and, with bracketed paste off, a prompt of several lines", () => {
    expect(check(look({ front: { agent: "shell", run: 1 } }), CLAUDE, "x", ready)).toEqual({ refuse: "changed" });
    expect(check(look({ front: { ...CLAUDE, run: 2 } }), CLAUDE, "x", ready)).toEqual({ refuse: "changed" });
    expect(check(look({ front: { ...CLAUDE, conv: "c-2" } }), CLAUDE, "x", ready)).toEqual({ refuse: "changed" });
    expect(check(look({ bracketed: false }), CLAUDE, "one\ntwo", ready)).toEqual({ refuse: "multiline" });
    expect(check(look({ bracketed: false }), CLAUDE, "one line", ready)).toBeNull();
  });

  it("Send now skips the turn, the previous delivery and the quiet, never a dialog, a changed program, a draft or bracketed paste off", () => {
    const now = { ...ready, force: true, taking: true };
    expect(check(look({ working: true, keyAt: NOW - 10 }), CLAUDE, "x", now)).toBeNull();
    expect(check(look({ working: true }, { dialog: true }), CLAUDE, "x", now)).toEqual({ hold: "dialog" });
    expect(check(look({ working: true, front: { agent: "codex", run: 1 } }), CLAUDE, "x", now)).toEqual({ refuse: "changed" });
    expect(check(look({ working: true, bracketed: false }), CLAUDE, "a\nb", now)).toEqual({ refuse: "multiline" });
    expect(check(look({ working: true }, { box: { found: true, empty: false } }), CLAUDE, "x", now)).toEqual({ hold: "draft" });
    expect(check(look({ composing: true }), CLAUDE, "x", now)).toEqual({ hold: "composing" });
  });

  it("binds to the program, not to a run nobody knew; a conversation known when bound must be the one held now (S3)", () => {
    expect(changed({ agent: "claude", run: -1 }, { agent: "claude", run: 5 })).toBe(false);
    // not known when bound: it cannot be told
    expect(changed({ agent: "claude", run: 1 }, { agent: "claude", conv: "late", run: 1 })).toBe(false);
    // known when bound, unknown now (a restart within one poll, /clear): another conversation
    expect(changed({ agent: "claude", conv: "a", run: 1 }, { agent: "claude", run: 1 })).toBe(true);
    // the fresh ask right before the paste: unknown or different now refuses; not asked (a host without it) leaves it
    expect(freshCheck(CLAUDE, { conv: "c-2" })).toEqual({ refuse: "changed" });
    expect(freshCheck(CLAUDE, { conv: null })).toEqual({ refuse: "changed" });
    expect(freshCheck(CLAUDE, { conv: "c-1" })).toBeNull();
    expect(freshCheck(CLAUDE, {})).toBeNull();
    expect(freshCheck({ agent: "claude", run: 1 }, { conv: "c-9" })).toBeNull();
  });
});

describe("seeing the paste land", () => {
  it("finds the head or the tail of the prompt, white space aside, or a collapsed-paste marker", () => {
    const long = `${"a".repeat(30)} middle ${"z".repeat(30)}`;
    expect(pasteEchoed("explain the failing test", "❯ explain the failing test")).toBe(true);
    // only the end of a long paste is in view (the box scrolled)
    expect(pasteEchoed(long, `…${"z".repeat(30)}`)).toBe(true);
    expect(pasteEchoed(long, `${"a".repeat(30)}`)).toBe(true);
    // wrapped by the box: the white space differs
    expect(pasteEchoed("explain the failing test", "explain the fail\n  ing test")).toBe(true);
    expect(pasteEchoed("one\ntwo\nthree\nfour", "[Pasted text #1 +3 lines]")).toBe(true);
    expect(pasteEchoed("x".repeat(20_000), "[...Truncated text #1 +40 lines...]")).toBe(true);
    expect(pasteEchoed("x".repeat(2000), "[Pasted Content 2000 chars]")).toBe(true);
    expect(pasteEchoed("explain the failing test", "")).toBe(false);
    expect(pasteEchoed("explain the failing test", "explain the")).toBe(false);
  });

  it("a line already on screen before the paste is not its echo; a box not found is a wait (S2)", () => {
    // `$ npm test` ran earlier and is still in the lines at the cursor
    const before = "$ npm test\nok\n$ ";
    expect(pasteEchoed("npm test", before, before)).toBe(false);
    expect(pasteEchoed("npm test", `${before}npm test`, before)).toBe(true);
    // the previous identical message's collapsed marker is still there; a new one is the paste
    expect(pasteEchoed("a\nb\nc", "[Pasted text #1 +2 lines]", "[Pasted text #1 +2 lines]")).toBe(false);
    expect(pasteEchoed("a\nb\nc", "[Pasted text #1 +2 lines] [Pasted text #2 +2 lines]", "[Pasted text #1 +2 lines]")).toBe(true);
    expect(pasteEchoed("a\nb\nc", "[Pasted text #1 +2 lines]", "")).toBe(true);
    // Claude Code's or Codex's box not found after the paste: nothing to see yet
    expect(pasteEchoed("run it", null)).toBe(false);
    expect(commitStep(look({ holding: true }, { shown: null }), CLAUDE, "run it", 0, 100)).toBe("wait");
    expect(commitStep(look({ holding: true }, { shown: "run it" }), CLAUDE, "run it", 0, 100, "run it")).toBe("wait");
  });

  it("the deadline comes before the echo: timers held for minutes never press Enter on what is seen then (S7)", () => {
    expect(commitStep(look({ holding: true }, { shown: "run it" }), CLAUDE, "run it", 0, ECHO_WAIT_MS)).toBe("no_echo");
    expect(commitStep(look({ holding: true }, { shown: "run it" }), CLAUDE, "run it", 0, 5 * 60_000)).toBe("no_echo");
  });

  it("after the paste: Enter once seen; not while it is unseen; never after a change", () => {
    const seen = look({ holding: true }, { shown: "run it" });
    expect(commitStep(seen, CLAUDE, "run it", 0, 100)).toBe("enter");
    expect(commitStep(look({ holding: true }), CLAUDE, "run it", 0, 100)).toBe("wait");
    expect(commitStep(look({ holding: true }), CLAUDE, "run it", 0, ECHO_WAIT_MS)).toBe("no_echo");
    expect(commitStep(look({ holding: true, rev: 1 }, { shown: "run it" }), CLAUDE, "run it", 0, 100)).toBe("input");
    expect(commitStep(look({ holding: true }, { shown: "run it", dialog: true }), CLAUDE, "run it", 0, 100)).toBe("dialog");
    expect(commitStep(look({ holding: true, front: { agent: "shell", run: 2 } }, { shown: "run it" }), CLAUDE, "run it", 0, 100)).toBe("changed");
    expect(commitStep(look({ holding: false }, { shown: "run it" }), CLAUDE, "run it", 0, 100)).toBe("hold_cap");
    expect(commitStep(null, CLAUDE, "run it", 0, 100)).toBe("closed");
  });

  it("the previous delivery is taken once the agent was seen working and then resting, or TAKE_MS passed", () => {
    expect(stillTaking(undefined, true, NOW)).toBe(false);
    expect(stillTaking({ at: NOW, seen: false }, false, NOW + 1000)).toBe(true);
    expect(stillTaking({ at: NOW, seen: false }, false, NOW + TAKE_MS)).toBe(false);
    expect(stillTaking({ at: NOW, seen: true }, true, NOW + 60_000)).toBe(true);
    expect(stillTaking({ at: NOW, seen: true }, false, NOW + 1000)).toBe(false);
  });
});

describe("what reaches the program", () => {
  it("takes control characters and invisible format characters out, a newline kept", () => {
    expect(cleanPrompt("run\x1b[2J it\r\nnow\x07")).toBe("run[2J it\nnow");
    // a right-to-left override, isolates, zero-width space and joiner, the byte-order mark
    expect(cleanPrompt("rm ‮txt.exe‬ ⁦a⁩ b​c‍d﻿")).toBe("rm txt.exe a bcd");
  });

  it("tells the terminal's own reports from the person's input", () => {
    for (const d of ["\x1b[I", "\x1b[O", "\x1b[<64;10;5M", "\x1b[<35;3;3M", "\x1b[12;40R", "\x1b[?62;22c", "\x1b[>0;276;0c", "\x1b]11;rgb:0000/0000/0000\x1b\\", "\x1b[?2004;1$y"]) expect(passiveReport(d), d).toBe(true);
    for (const d of ["a", "\r", "\x1b[A", "\x1b[<0;10;5M", "\x1b[200~x\x1b[201~"]) expect(passiveReport(d), d).toBe(false);
    // N4: the kitty keyboard flags reply, XTWINOPS size and state replies, X10 mouse wheel and hover reports
    const x10 = (b: number) => `\x1b[M${String.fromCharCode(32 + b, 33 + 9, 33 + 4)}`;
    for (const d of ["\x1b[?1u", "\x1b[?31u", "\x1b[?u", "\x1b[8;40;120t", "\x1b[4;800;1200t", "\x1b[6;16;8t", "\x1b[1t", "\x1b[3;10;20t", x10(64), x10(65), x10(35)]) expect(passiveReport(d), JSON.stringify(d)).toBe(true);
    // an X10 click is the person's, as an SGR one is; a key in kitty's CSI u form is a key
    for (const d of [x10(0), x10(2), "\x1b[97u", "\x1b[13;2u"]) expect(passiveReport(d), JSON.stringify(d)).toBe(false);
    expect(leavesDraft("a")).toBe(true);
    expect(leavesDraft("\x1b[A")).toBe(true);
    for (const d of ["\r", "\x03", "\x15", "ls\r"]) expect(leavesDraft(d), d).toBe(false);
  });
});

/** A clock with timers run by hand. */
function clock(start = NOW) {
  let now = start;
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
    async run(ms: number) {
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

describe("createKeyHold", () => {
  it("holds the person's keys and replays them after Enter, in order, as separate writes", async () => {
    const c = clock();
    const w: string[] = [];
    const h = createKeyHold(async (d) => void w.push(d), c.later, c.cancel);
    expect(h.take("o")).toBe(true);
    expect(h.take("k")).toBe(true);
    expect(h.take("\r")).toBe(true);
    expect(w).toEqual([]);
    expect(await h.end("enter")).toEqual({ ok: true, dropped: false });
    expect(w).toEqual(["\r", "ok\r"]);
    // over: keys go to the program again
    expect(h.take("x")).toBe(false);
  });

  it("ends by itself after 20 s, without Enter, and drops what it held: nothing looked at the terminal then", async () => {
    const c = clock();
    const w: string[] = [];
    const h = createKeyHold(async (d) => void w.push(d), c.later, c.cancel);
    h.take("a");
    await c.run(HOLD_MAX_MS - 1);
    expect(w).toEqual([]);
    await c.run(1);
    expect(w).toEqual([]);
    expect(h.holding()).toBe(false);
    expect(h.take("b")).toBe(false);
    // its owner ending it later writes nothing (no Enter after the hold ran out) and hears the keys were dropped
    expect(await h.end("enter")).toEqual({ ok: false, dropped: true });
    expect(w).toEqual([]);
  });
});

/** One terminal, driven by hand: what it shows, what was written to it. */
function world(o: Partial<Omit<Look, "screen">> = {}, screen: Partial<ScreenLook> = {}) {
  const c = clock();
  const w: string[] = [];
  const st = {
    look: { ...look(o), screen: undefined as unknown } as Omit<Look, "screen">,
    screen: { dialog: false, box: { found: true, empty: true } as ScreenLook["box"], shown: "", ...screen } as ScreenLook,
    gone: false,
    echo: true,
    holding: false,
    /** the person typed during the hold */
    keys: false,
    /** what a fresh look at the front finds (null: it could not be told) */
    front: {} as FreshFront | null,
    /** the fresh looks asked */
    asked: 0,
  };
  const states: [string, DeliverState][] = [];
  const d = createDeliverer(
    {
      look: () => (st.gone ? null : { ...st.look, holding: st.holding, screen: () => ({ ...st.screen }) }),
      front: async () => {
        st.asked++;
        return st.front;
      },
      paste: async (_id, p) => {
        w.push(`paste:${p}`);
        st.holding = true;
        if (st.echo) st.screen.shown = p;
        return st.look.rev;
      },
      enter: async () => {
        w.push("enter");
        st.holding = false;
        st.screen.shown = "";
        return { ok: true, dropped: false };
      },
      release: async (_id, how) => {
        w.push(`release:${how}`);
        st.holding = false;
        return st.keys;
      },
      ...c,
    },
    (k, s) => states.push([k, s]),
  );
  const last = (k: string) => [...states].reverse().find(([x]) => x === k)?.[1];
  return { c, w, st, d, last };
}
const worldFor = world;

describe("createDeliverer", () => {

  it("types at once into a ready terminal: the paste, then Enter once it shows", async () => {
    const x = world();
    x.d.allow("a", "s1", "run it", CLAUDE);
    await x.c.run(0);
    expect(x.w).toEqual(["paste:run it", "enter"]);
    expect(x.last("a")).toEqual({ phase: "done", outcome: "typed" });
  });

  it("waits with its reason and types once the reason is gone", async () => {
    const x = world({}, { dialog: true });
    x.d.allow("a", "s1", "run it", CLAUDE);
    await x.c.run(2000);
    expect(x.w).toEqual([]);
    expect(x.last("a")).toEqual({ phase: "waiting", hold: "dialog" });
    x.st.screen.dialog = false;
    await x.c.run(LOOK_MS);
    expect(x.w).toEqual(["paste:run it", "enter"]);
  });

  it("an echo never seen: pasted, not submitted, after 15 s; the keys go back without Enter; never retried", async () => {
    const x = world();
    x.st.echo = false;
    x.d.allow("a", "s1", "run it", CLAUDE);
    await x.c.run(ECHO_WAIT_MS - 200);
    expect(x.w).toEqual(["paste:run it"]);
    await x.c.run(400);
    expect(x.w).toEqual(["paste:run it", "release:text"]);
    expect(x.last("a")).toEqual({ phase: "done", outcome: "pasted", why: "no_echo" });
    await x.c.run(60_000);
    expect(x.w).toEqual(["paste:run it", "release:text"]);
  });

  it("the box changes after the paste (another write, a dialog): no Enter", async () => {
    for (const [change, why] of [
      [(x: ReturnType<typeof world>) => (x.st.look.rev = 9), "input"],
      [(x: ReturnType<typeof world>) => (x.st.screen.dialog = true), "dialog"],
      [(x: ReturnType<typeof world>) => (x.st.look.front = { agent: "shell", run: 2 }), "changed"],
      [(x: ReturnType<typeof world>) => (x.st.gone = true), "closed"],
    ] as const) {
      const x = world();
      x.st.echo = false;
      x.d.allow("a", "s1", "run it", CLAUDE);
      await x.c.run(0);
      change(x);
      x.st.screen.shown = "run it";
      await x.c.run(1000);
      expect(x.w, why).toEqual(["paste:run it", "release:drop"]);
      expect(x.last("a"), why).toEqual({ phase: "done", outcome: "pasted", why });
    }
  });

  it("a second delivery to the same terminal waits until the first was taken (seen working, then resting)", async () => {
    const x = world();
    x.d.allow("a", "s1", "one", CLAUDE);
    x.d.allow("b", "s1", "two", CLAUDE);
    await x.c.run(0);
    expect(x.w).toEqual(["paste:one", "enter"]);
    await x.c.run(LOOK_MS);
    expect(x.last("b")).toEqual({ phase: "waiting", hold: "taking" });
    // the agent starts on it, works for a while, then rests
    x.st.look.working = true;
    await x.c.run(5000);
    expect(x.last("b")).toEqual({ phase: "waiting", hold: "working" });
    x.st.look.working = false;
    await x.c.run(LOOK_MS * 2);
    expect(x.w).toEqual(["paste:one", "enter", "paste:two", "enter"]);
  });

  it("…or until TAKE_MS passed when the agent never showed it worked", async () => {
    const x = world();
    x.d.allow("a", "s1", "one", CLAUDE);
    await x.c.run(0);
    x.d.allow("b", "s1", "two", CLAUDE);
    await x.c.run(TAKE_MS - 500);
    expect(x.w).toEqual(["paste:one", "enter"]);
    await x.c.run(1000);
    expect(x.w).toEqual(["paste:one", "enter", "paste:two", "enter"]);
  });

  it("Send now skips the turn; a dialog still holds it, and a changed program still refuses it", async () => {
    const x = world({ working: true });
    x.d.allow("a", "s1", "go", CLAUDE);
    await x.c.run(1000);
    expect(x.last("a")).toEqual({ phase: "waiting", hold: "working" });
    x.st.screen.dialog = true;
    x.d.force("a");
    await x.c.run(1000);
    expect(x.last("a")).toEqual({ phase: "waiting", hold: "dialog" });
    expect(x.w).toEqual([]);
    x.st.screen.dialog = false;
    await x.c.run(LOOK_MS);
    expect(x.w).toEqual(["paste:go", "enter"]);

    const y = world({ working: true, bracketed: false });
    y.d.allow("b", "s1", "one\ntwo", CLAUDE);
    y.d.force("b");
    await y.c.run(0);
    expect(y.last("b")).toEqual({ phase: "done", outcome: "refused", why: "multiline" });
    const z = world({ working: true });
    z.d.allow("c", "s1", "x", CLAUDE);
    z.st.look.front = { agent: "codex", run: 1 };
    z.d.force("c");
    await z.c.run(0);
    expect(z.last("c")).toEqual({ phase: "done", outcome: "refused", why: "changed" });
    expect([...y.w, ...z.w]).toEqual([]);
  });

  it("a delivery that waits can be dropped; one that is typing cannot", async () => {
    const x = world({ working: true });
    x.d.allow("a", "s1", "go", CLAUDE);
    await x.c.run(0);
    expect(x.d.drop("a")).toBe(true);
    x.st.look.working = false;
    await x.c.run(5000);
    expect(x.w).toEqual([]);
    const y = world();
    y.st.echo = false;
    y.d.allow("b", "s1", "go", CLAUDE);
    await y.c.run(0);
    expect(y.d.drop("b")).toBe(false);
  });

  it("a session that went: refused", async () => {
    const x = world({ working: true });
    x.d.allow("a", "s1", "go", CLAUDE);
    x.st.gone = true;
    await x.c.run(LOOK_MS);
    expect(x.last("a")).toEqual({ phase: "done", outcome: "refused", why: "gone" });
  });
});

describe("a delivery while the session ends", () => {
  const bound = { agent: "claude", run: 1 };
  it("holds a waiting prompt as closed and never submits a pasted one", () => {
    const ready = look({ front: bound });
    expect(check(ready, bound, "run the tests", { now: 10_000, taking: false, force: false })).toBeNull();
    const ending = lookWhileEnding(ready, true)!;
    expect(check(ending, bound, "run the tests", { now: 10_000, taking: false, force: false })).toEqual({ hold: "closed" });
    // Send now does not get past it either
    expect(check(ending, bound, "run the tests", { now: 10_000, taking: false, force: true })).toEqual({ hold: "closed" });
    expect(commitStep(ending, bound, "run the tests", ending.rev, 200)).toBe("closed");
  });
  it("leaves a look alone when nothing is ending, and a gone terminal gone", () => {
    const ready = look({ front: bound });
    expect(lookWhileEnding(ready, false)).toBe(ready);
    expect(lookWhileEnding(null, true)).toBeNull();
  });
});

describe("a Shell row: a bot's prompt is typed only into the shell's own prompt (M1)", () => {
  const SH: Front = { agent: "shell", run: 1 };
  const shellLook = (front: Front) => look({ front }, { box: null });

  it("is refused when another program was in front when it came, or is in front now", () => {
    expect(check(shellLook({ ...SH, other: true }), SH, "git pull && make deploy", ready)).toEqual({ refuse: "other" });
    expect(check(shellLook(SH), { ...SH, other: true }, "git pull && make deploy", ready)).toEqual({ refuse: "other" });
    expect(check(shellLook({ ...SH, other: true }), SH, "x", { ...ready, force: true })).toEqual({ refuse: "other" });
    expect(check(shellLook({ ...SH, other: false }), { ...SH, other: false }, "git pull", ready)).toBeNull();
    // after the paste: another program came to the front, so no Enter
    expect(commitStep({ ...shellLook({ ...SH, other: true }), holding: true, screen: () => ({ dialog: false, box: null, shown: "git pull" }) }, SH, "git pull", 0, 100)).toBe("other");
  });

  it("a fresh look at the front decides: another program refuses, one that cannot be told waits, never assumed alone", () => {
    expect(freshCheck(SH, { other: true })).toEqual({ refuse: "other" });
    expect(freshCheck(SH, { other: false })).toBeNull();
    expect(freshCheck(SH, null)).toEqual({ hold: "front" });
    expect(freshCheck(SH, {})).toEqual({ hold: "front" });
    // an agent's delivery does not ask whether the shell is alone
    expect(freshCheck(CLAUDE, {})).toBeNull();
  });

  /** One Shell terminal, driven by hand. */
  function shellWorld() {
    const c = clock();
    const w: string[] = [];
    const st = { other: undefined as boolean | undefined, fresh: [] as (FreshFront | null)[], holding: false, shown: "" };
    const states: [string, DeliverState][] = [];
    const d = createDeliverer(
      {
        look: () => ({ ...look({ front: { ...SH, ...(st.other === undefined ? {} : { other: st.other }) }, holding: st.holding }), screen: () => ({ dialog: false, box: null, shown: st.shown }) }),
        front: async () => (st.fresh.length > 1 ? st.fresh.shift()! : (st.fresh[0] ?? null)),
        paste: async (_id, p) => {
          w.push(`paste:${p}`);
          st.holding = true;
          st.shown = `$ ${p}`;
          return 0;
        },
        enter: async () => {
          w.push("enter");
          st.holding = false;
          return { ok: true, dropped: false };
        },
        release: async (_id, how) => {
          w.push(`release:${how}`);
          st.holding = false;
          return true;
        },
        ...c,
      },
      (k, s) => states.push([k, s]),
    );
    const last = (k: string) => [...states].reverse().find(([x]) => x === k)?.[1];
    return { c, w, st, d, last };
  }

  it("the person ran ssh or psql there before Allow: refused, nothing typed", async () => {
    const x = shellWorld();
    x.st.fresh = [{ other: true }];
    x.d.allow("a", "s1", "git pull && make deploy", SH);
    await x.c.run(LOOK_MS);
    expect(x.w).toEqual([]);
    expect(x.last("a")).toEqual({ phase: "done", outcome: "refused", why: "other" });
  });

  it("what is in front cannot be told yet: it waits and types once the shell is seen alone", async () => {
    const x = shellWorld();
    x.st.fresh = [null];
    x.d.allow("a", "s1", "ls", SH);
    await x.c.run(LOOK_MS * 4);
    expect(x.w).toEqual([]);
    expect(x.last("a")).toEqual({ phase: "waiting", hold: "front" });
    x.st.fresh = [{ other: false }];
    await x.c.run(LOOK_MS * 2);
    expect(x.w).toEqual(["paste:ls", "enter"]);
  });

  it("denied while the fresh look is out: nothing is typed", async () => {
    const x = shellWorld();
    let answer: (f: FreshFront) => void = () => undefined;
    const slow = new Promise<FreshFront>((r) => (answer = r));
    x.st.fresh = [slow as unknown as FreshFront];
    x.d.allow("a", "s1", "make deploy", SH);
    await x.c.run(0);
    expect(x.d.drop("a")).toBe(true);
    answer({ other: false });
    await x.c.run(LOOK_MS * 4);
    expect(x.w).toEqual([]);
  });

  it("a program came to the front between the paste and Enter: no Enter, the held keys dropped", async () => {
    const x = shellWorld();
    x.st.fresh = [{ other: false }, { other: true }];
    x.d.allow("a", "s1", "make deploy", SH);
    await x.c.run(LOOK_MS);
    expect(x.w).toEqual(["paste:make deploy", "release:drop"]);
    expect(x.last("a")).toEqual({ phase: "done", outcome: "pasted", why: "other", dropped: true });
  });
});

describe("the person's held keys on a withheld outcome (M4)", () => {
  it("text without Enter is kept up to the first key that could submit, cancel or answer something", () => {
    expect(safeText(" too")).toEqual({ keep: " too", cut: "" });
    expect(safeText(" too\r")).toEqual({ keep: " too", cut: "\r" });
    expect(safeText("ab\rcd")).toEqual({ keep: "ab", cut: "\rcd" });
    expect(safeText("ab\x7fc")).toEqual({ keep: "ab\x7fc", cut: "" });
    for (const k of ["\x03", "\x04", "\t", "\n", "\x1b", "\x1b[A", "\x1bOB", "\x1b[Z", "\x15"]) expect(safeText(`ok${k}more`), JSON.stringify(k)).toEqual({ keep: "ok", cut: `${k}more` });
    // the person's own paste, whole, is text (a newline in it submits nothing)
    expect(safeText("a\x1b[200~b\nc\x1b[201~d")).toEqual({ keep: "a\x1b[200~b\nc\x1b[201~d", cut: "" });
    expect(safeText("a\x1b[200~b\x1b[A\x1b[201~")).toEqual({ keep: "a", cut: "\x1b[200~b\x1b[A\x1b[201~" });
    expect(safeText("a\x1b[200~b")).toEqual({ keep: "a", cut: "\x1b[200~b" });
    expect(safeText("한글 ok")).toEqual({ keep: "한글 ok", cut: "" });
  });

  it("end: text replays only the safe part, drop writes nothing, and each says whether keys were left out", async () => {
    const c = clock();
    const w: string[] = [];
    const a = createKeyHold(async (d) => void w.push(d), c.later, c.cancel);
    a.take(" too");
    a.take("\r");
    expect(await a.end("text")).toEqual({ ok: true, dropped: true });
    expect(w).toEqual([" too"]);
    const b = createKeyHold(async (d) => void w.push(d), c.later, c.cancel);
    b.take(" too\r");
    expect(await b.end("drop")).toEqual({ ok: true, dropped: true });
    const e = createKeyHold(async (d) => void w.push(d), c.later, c.cancel);
    expect(await e.end("drop")).toEqual({ ok: true, dropped: false });
    expect(w).toEqual([" too"]);
  });

  it("Enter first, and the held keys only after Enter's write resolved (S4)", async () => {
    const w: string[] = [];
    let open: () => void = () => undefined;
    const write = (d: string) => {
      w.push(d);
      return d === "\r" ? new Promise<void>((r) => (open = r)) : Promise.resolve();
    };
    const c = clock();
    const h = createKeyHold(write, c.later, c.cancel);
    h.take("next");
    const done = h.end("enter");
    await Promise.resolve();
    await Promise.resolve();
    expect(w).toEqual(["\r"]);
    open();
    expect(await done).toEqual({ ok: true, dropped: false });
    expect(w).toEqual(["\r", "next"]);
    // Enter's write failed: the held keys are dropped, never written after it
    const v: string[] = [];
    const f = createKeyHold(async (d) => {
      v.push(d);
      if (d === "\r") throw new Error("gone");
    }, c.later, c.cancel);
    f.take("x");
    expect(await f.end("enter")).toEqual({ ok: false, dropped: true });
    expect(v).toEqual(["\r"]);
  });

  it("a dialog, a changed program, a closed terminal: dropped and said so; no echo: the safe text replayed", async () => {
    for (const [change, why, how] of [
      [(x: { st: { screen: ScreenLook } }) => void (x.st.screen.dialog = true), "dialog", "drop"],
      [(x: { st: { look: Omit<Look, "screen"> } }) => void (x.st.look.front = { agent: "shell", run: 2 }), "changed", "drop"],
      [(x: { st: { gone: boolean } }) => void (x.st.gone = true), "closed", "drop"],
      [(x: { st: { look: Omit<Look, "screen"> } }) => void (x.st.look.rev = 3), "input", "drop"],
    ] as const) {
      const x = worldFor();
      x.st.echo = false;
      x.st.keys = true;
      x.d.allow("a", "s1", "run it", CLAUDE);
      await x.c.run(0);
      (change as (x: unknown) => void)(x);
      await x.c.run(1000);
      expect(x.w, why).toEqual(["paste:run it", `release:${how}`]);
      expect(x.last("a"), why).toEqual({ phase: "done", outcome: "pasted", why, dropped: true });
    }
    const y = worldFor();
    y.st.echo = false;
    y.st.keys = true;
    y.d.allow("a", "s1", "run it", CLAUDE);
    await y.c.run(ECHO_WAIT_MS + 500);
    expect(y.w).toEqual(["paste:run it", "release:text"]);
    expect(y.last("a")).toEqual({ phase: "done", outcome: "pasted", why: "no_echo", dropped: true });
  });
});

describe("keys typed while the hold's own writes are in flight (N4)", () => {
  /** A write that resolves only when the test lets it, one at a time. */
  function slowWrites() {
    const w: string[] = [];
    const open: (() => void)[] = [];
    const write = (d: string) => {
      w.push(d);
      return new Promise<void>((r) => open.push(r));
    };
    const settle = async () => {
      for (let i = 0; i < 20; i++) await Promise.resolve();
    };
    /** let every write out so far resolve, and those that follow from it, until none is left */
    const drain = async () => {
      await settle();
      while (open.length) {
        open.shift()!();
        await settle();
      }
    };
    /** let the oldest write out resolve */
    const step = async () => {
      open.shift()?.();
      await settle();
    };
    return { w, write, settle, step, drain };
  }

  it("a key typed while Enter's write is out is held behind the keys held before it, never ahead of them", async () => {
    const s = slowWrites();
    const c = clock();
    const h = createKeyHold(s.write, c.later, c.cancel);
    h.take("abc");
    const done = h.end("enter");
    await s.settle();
    expect(s.w).toEqual(["\r"]);
    // typed while Enter's write is in flight: still held, not handed to the program
    expect(h.take("X\r")).toBe(true);
    expect(h.holding()).toBe(true);
    await s.drain();
    expect(await done).toEqual({ ok: true, dropped: false });
    // after Enter, in the order typed (what was held before and during Enter's flight goes out as one write)
    expect(s.w).toEqual(["\r", "abcX\r"]);
    // the hold is over once everything it took is written
    expect(h.take("y")).toBe(false);
  });

  it("a key typed while the held keys' own write is out comes after them", async () => {
    const s = slowWrites();
    const c = clock();
    const h = createKeyHold(s.write, c.later, c.cancel);
    h.take("one");
    const done = h.end("enter");
    await s.settle();
    expect(s.w).toEqual(["\r"]);
    // Enter's write resolves; "one" goes out and is still in flight when "two" is typed
    await s.step();
    expect(s.w).toEqual(["\r", "one"]);
    expect(h.take("two")).toBe(true);
    await s.drain();
    expect(await done).toEqual({ ok: true, dropped: false });
    expect(s.w).toEqual(["\r", "one", "two"]);
  });

  it("without Enter (the echo never showed), keys typed while the safe text's write is out follow it, cut at the same keys", async () => {
    const s = slowWrites();
    const c = clock();
    const h = createKeyHold(s.write, c.later, c.cancel);
    h.take("ab");
    const done = h.end("text");
    await s.settle();
    expect(s.w).toEqual(["ab"]);
    expect(h.take("c")).toBe(true);
    expect(h.take("\rd")).toBe(true);
    await s.drain();
    // the text typed meanwhile follows; an Enter and what comes after it are never sent without the delivery's Enter
    expect(await done).toEqual({ ok: true, dropped: true });
    expect(s.w).toEqual(["ab", "c"]);
    expect(h.take("e")).toBe(false);
  });
});

describe("a withheld paste sends the person's text only where the prompt is known to be the same (S4, S5)", () => {
  it("Claude Code or Codex whose input box was not found at the deadline: the held keys are dropped, never typed blind", async () => {
    const x = world();
    x.st.echo = false;
    x.st.keys = true;
    x.d.allow("a", "s1", "run it", CLAUDE);
    await x.c.run(0);
    expect(x.w).toEqual(["paste:run it"]);
    // the box went from the screen after the paste (something drew over it)
    x.st.screen.box = { found: false, empty: true };
    x.st.screen.shown = null;
    await x.c.run(ECHO_WAIT_MS + 500);
    expect(x.w).toEqual(["paste:run it", "release:drop"]);
    expect(x.last("a")).toEqual({ phase: "done", outcome: "pasted", why: "no_echo", dropped: true });
  });

  /** A Shell row whose paste never shows; the fresh looks at the front answer in turn. */
  function quietShell(fresh: (FreshFront | null)[]) {
    const c = clock();
    const w: string[] = [];
    const st = { holding: false };
    const states: [string, DeliverState][] = [];
    const SH: Front = { agent: "shell", run: 1 };
    const d = createDeliverer(
      {
        look: () => ({ ...look({ front: SH, holding: st.holding }), screen: () => ({ dialog: false, box: null, shown: "$ " }) }),
        front: async () => (fresh.length > 1 ? fresh.shift()! : (fresh[0] ?? null)),
        paste: async (_id, p) => {
          w.push(`paste:${p}`);
          st.holding = true;
          return 0;
        },
        enter: async () => {
          w.push("enter");
          return { ok: true, dropped: false };
        },
        release: async (_id, how) => {
          w.push(`release:${how}`);
          st.holding = false;
          return true;
        },
        ...c,
      },
      (k, s) => states.push([k, s]),
    );
    d.allow("a", "s1", "make test", SH);
    return { c, w, last: () => [...states].reverse().find(([k]) => k === "a")?.[1] };
  }

  it("a Shell row: the text goes back only when a fresh look still finds the shell itself in front", async () => {
    const alone = quietShell([{ other: false }]);
    await alone.c.run(ECHO_WAIT_MS + 500);
    expect(alone.w).toEqual(["paste:make test", "release:text"]);
    // the watcher has not reported it yet, but a program came to the front: dropped
    for (const now of [{ other: true }, {}, null] as (FreshFront | null)[]) {
      const x = quietShell([{ other: false }, now]);
      await x.c.run(ECHO_WAIT_MS + 500);
      expect(x.w, JSON.stringify(now)).toEqual(["paste:make test", "release:drop"]);
      expect(x.last(), JSON.stringify(now)).toEqual({ phase: "done", outcome: "pasted", why: "no_echo", dropped: true });
    }
  });
});

describe("Send now: keys typed while the fresh look at the front is out (S6)", () => {
  it("the person typed during the look: nothing is pasted on that look; it starts over and types on a quiet one", async () => {
    const x = world({ working: true });
    let answer: (f: FreshFront) => void = () => undefined;
    x.st.front = new Promise<FreshFront>((r) => (answer = r)) as unknown as FreshFront;
    x.d.allow("a", "s1", "go", CLAUDE);
    await x.c.run(0);
    x.d.force("a");
    await x.c.run(0);
    expect(x.st.asked).toBe(1);
    // "psql\r" typed while the look is out: it went to the program, nothing held it
    x.st.look.rev = 7;
    answer({});
    await x.c.run(0);
    expect(x.w).toEqual([]);
    // the next look sees no new key in its own round trip: typed then
    x.st.front = {};
    await x.c.run(LOOK_MS);
    expect(x.st.asked).toBe(2);
    expect(x.w).toEqual(["paste:go", "enter"]);
  });
});

describe("the watcher could not tell what is in a Shell row's front: the delivery waits, never refused for it (A2)", () => {
  const SH: Front = { agent: "shell", run: 1 };
  const shellLook = (front: Front) => look({ front }, { box: null });
  const unsure = { ...SH, other: true, unsure: true } as Front;

  it("waits while it cannot be told, and decides once it can", () => {
    expect(check(shellLook(unsure), SH, "git pull", ready)).toEqual({ hold: "front" });
    expect(check(shellLook(unsure), SH, "git pull", { ...ready, force: true })).toEqual({ hold: "front" });
    expect(check(shellLook({ ...SH, other: true }), SH, "git pull", ready)).toEqual({ refuse: "other" });
    expect(check(shellLook({ ...SH, other: false }), SH, "git pull", ready)).toBeNull();
    // after the paste: no Enter while it cannot be told; the echo is waited for, then the fresh look decides
    const pasted = (front: Front) => ({ ...shellLook(front), holding: true, screen: () => ({ dialog: false, box: null, shown: "$ git pull" }) });
    expect(commitStep(pasted(unsure), SH, "git pull", 0, 100)).toBe("wait");
    expect(commitStep(pasted(unsure), SH, "git pull", 0, ECHO_WAIT_MS)).toBe("no_echo");
  });

  it("a request that came while it could not be told is judged by what is in front when it would be typed", () => {
    expect(check(shellLook({ ...SH, other: false }), unsure, "git pull", ready)).toBeNull();
    expect(check(shellLook({ ...SH, other: true }), unsure, "git pull", ready)).toEqual({ refuse: "other" });
    expect(check(shellLook(unsure), unsure, "git pull", ready)).toEqual({ hold: "front" });
  });
});

describe("the hold's drain stops once the terminal may no longer be typed into (A4)", () => {
  /** A write that resolves only when the test lets it. */
  function gate() {
    const w: string[] = [];
    let open: (() => void) | null = null;
    const write = (d: string) => {
      w.push(d);
      return new Promise<void>((r) => (open = r));
    };
    const settle = async () => {
      for (let i = 0; i < 20; i++) await Promise.resolve();
    };
    const release = async () => {
      open?.();
      open = null;
      await settle();
    };
    return { w, write, settle, release };
  }

  it("closed into its undo window, or the session ending, while Enter's write is out: the held keys are dropped", async () => {
    for (const how of ["enter", "text"] as const) {
      const g = gate();
      const c = clock();
      let may = true;
      const h = createKeyHold(g.write, c.later, c.cancel, HOLD_MAX_MS, () => may);
      h.take("abc");
      const done = h.end(how);
      await g.settle();
      expect(g.w, how).toEqual([how === "enter" ? "\r" : "abc"]);
      // typed meanwhile, then the row closes before the next write
      h.take("def");
      may = false;
      await g.release();
      await g.release();
      expect(await done, how).toEqual({ ok: true, dropped: true });
      expect(g.w, how).toEqual([how === "enter" ? "\r" : "abc"]);
      expect(h.take("x"), how).toBe(false);
    }
  });

  it("while it may still be typed into, the drain goes on as before", async () => {
    const g = gate();
    const c = clock();
    const h = createKeyHold(g.write, c.later, c.cancel, HOLD_MAX_MS, () => true);
    h.take("abc");
    const done = h.end("enter");
    await g.settle();
    await g.release();
    await g.release();
    expect(await done).toEqual({ ok: true, dropped: false });
    expect(g.w).toEqual(["\r", "abc"]);
  });
});


describe("delivery without Enter (the Diff tab's review comments)", () => {
  it("pastes once into a ready terminal and never presses Enter: the held keys go back, the outcome is placed", async () => {
    const x = world();
    x.d.allow("dc", "s1", "Review comments on main (1):\n- `a.ts:1` > x\n  fix", CLAUDE, { enter: false });
    await x.c.run(ECHO_WAIT_MS * 2);
    expect(x.w).toEqual(["paste:Review comments on main (1):\n- `a.ts:1` > x\n  fix", "release:text"]);
    expect(x.w).not.toContain("enter");
    expect(x.last("dc")).toEqual({ phase: "placed" });
    expect(x.d.busy()).toEqual({ jobs: 0, active: [], taking: [] });
  });

  it("runs the same ready check and fresh look first: a draft, a dialog or another conversation types nothing", async () => {
    const draft = world({}, { box: { found: true, empty: false } });
    draft.d.allow("dc", "s1", "x", CLAUDE, { enter: false });
    await draft.c.run(LOOK_MS);
    expect(draft.w).toEqual([]);
    expect(draft.last("dc")).toEqual({ phase: "waiting", hold: "draft" });
    const dialog = world({}, { dialog: true });
    dialog.d.allow("dc", "s1", "x", CLAUDE, { enter: false });
    await dialog.c.run(LOOK_MS);
    expect(dialog.w).toEqual([]);
    expect(dialog.last("dc")).toEqual({ phase: "waiting", hold: "dialog" });
    const other = world();
    other.st.front = { conv: "c-2" };
    other.d.allow("dc", "s1", "x", CLAUDE, { enter: false });
    await other.c.run(LOOK_MS);
    expect(other.w).toEqual([]);
    expect(other.last("dc")).toEqual({ phase: "done", outcome: "refused", why: "changed" });
  });

  it("never writes \\r through the key hold: it ends with the held keys' safe part only, an Enter held is cut", async () => {
    const c = clock();
    const w: string[] = [];
    const h = createKeyHold(async (d) => void w.push(d), c.later, c.cancel);
    h.take("ok");
    h.take("\r");
    h.take("more");
    expect(await h.end("text")).toEqual({ ok: true, dropped: true });
    expect(w).toEqual(["ok"]);
    expect(w.join("")).not.toContain("\r");
  });

  it("a bot's request still gets its Enter: only the Diff tab's delivery leaves it out", async () => {
    const x = world();
    x.d.allow("a", "s1", "run it", CLAUDE);
    await x.c.run(0);
    expect(x.w).toEqual(["paste:run it", "enter"]);
  });
});
