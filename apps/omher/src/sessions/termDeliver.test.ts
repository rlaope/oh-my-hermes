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
  type ScreenLook, lookWhileEnding } from "./termDeliver";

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

  it("binds to the program, not to a run nobody knew, and to a conversation only when both are known", () => {
    expect(changed({ agent: "claude", run: -1 }, { agent: "claude", run: 5 })).toBe(false);
    expect(changed({ agent: "claude", run: 1 }, { agent: "claude", conv: "late", run: 1 })).toBe(false);
    expect(changed({ agent: "claude", conv: "a", run: 1 }, { agent: "claude", run: 1 })).toBe(false);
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
    await Promise.all(h.end(true));
    expect(w).toEqual(["\r", "ok\r"]);
    // over: keys go to the program again
    expect(h.take("x")).toBe(false);
  });

  it("ends by itself after 20 s, without Enter, and lets no key wait longer", async () => {
    const c = clock();
    const w: string[] = [];
    const h = createKeyHold(async (d) => void w.push(d), c.later, c.cancel);
    h.take("a");
    await c.run(HOLD_MAX_MS - 1);
    expect(w).toEqual([]);
    await c.run(1);
    expect(w).toEqual(["a"]);
    expect(h.holding()).toBe(false);
    expect(h.take("b")).toBe(false);
    // its owner ending it later writes nothing more (no Enter after the hold ran out)
    expect(h.end(false)).toEqual([]);
  });
});

describe("createDeliverer", () => {
  /** One terminal, driven by hand: what it shows, what was written to it. */
  function world(o: Partial<Omit<Look, "screen">> = {}, screen: Partial<ScreenLook> = {}) {
    const c = clock();
    const w: string[] = [];
    const st = { look: { ...look(o), screen: undefined as unknown } as Omit<Look, "screen">, screen: { dialog: false, box: { found: true, empty: true } as ScreenLook["box"], shown: "", ...screen }, gone: false, echo: true, holding: false };
    const states: [string, DeliverState][] = [];
    const d = createDeliverer(
      {
        look: () => (st.gone ? null : { ...st.look, holding: st.holding, screen: () => ({ ...st.screen }) }),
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
          return true;
        },
        release: () => {
          w.push("release");
          st.holding = false;
        },
        ...c,
      },
      (k, s) => states.push([k, s]),
    );
    const last = (k: string) => [...states].reverse().find(([x]) => x === k)?.[1];
    return { c, w, st, d, last };
  }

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
    expect(x.w).toEqual(["paste:run it", "release"]);
    expect(x.last("a")).toEqual({ phase: "done", outcome: "pasted", why: "no_echo" });
    await x.c.run(60_000);
    expect(x.w).toEqual(["paste:run it", "release"]);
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
      expect(x.w, why).toEqual(["paste:run it", "release"]);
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
