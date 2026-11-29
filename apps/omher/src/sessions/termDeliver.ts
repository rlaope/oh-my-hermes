// Typing a bot's allowed prompt into a TERMINALS session (rule 34's card, its Allow): the text lands where it was
// meant to, or does not land and says why. One delivery per terminal at a time, in these steps (rules and numbers from
// 2rami/kasaterm's tell delivery, docs/tell-protocol.md, written fresh):
//
// 1. Ready check, every LOOK_MS until it passes. Held while the terminal is closed, held or in its undo window; an IME
//    composition is open in it; a permission dialog, a numbered menu or the trust dialog is on screen; the agent works
//    or is still taking the previous delivery, or its CLI reports itself waiting on an approval or a question, stopped by
//    a usage limit or signed out (agentState.ts; this only adds holds to what the screen says, never clears one); the
//    person pressed a key in it in the last TYPING_QUIET_MS; or its input
//    box is not visibly empty (term/inputBox.ts for Claude Code and Codex; any other program: the person's last key
//    left a line unfinished). Refused outright when the program in front is not the one the request was raised for
//    (another CLI, a shell after the agent exited, a new run, another conversation), and when the program has
//    bracketed paste off and the prompt has several lines (typed, each line would run alone).
// 2. Paste alone: one bracketed paste (or, with bracketed paste off, the one line as typed). From here until Enter the
//    person's keys in that terminal are held by the terminal (sessions.ts) and replayed after the Enter, in order.
// 3. Confirm, every ECHO_POLL_MS for up to ECHO_WAIT_MS: the paste shows in the input box (its first or last
//    PROBE_CHARS non-white characters, or the CLI's collapsed-paste marker). Then Enter, as its own write. If the
//    terminal stopped, its program changed, something else was written to it, or a dialog came up, Enter is not
//    pressed: the outcome is "pasted, not submitted". Nothing is ever retried by itself after that.
// 4. Taken: the next delivery to that terminal waits until the agent was seen working and then resting, or TAKE_MS.
//
// "Send now" skips the waits for the turn, the previous delivery and the quiet after typing, never a dialog on screen,
// a changed program, bracketed paste off with several lines, a draft or an open composition. Pure apart from the
// clock and timers, which the caller injects with the terminal's I/O.

export const LOOK_MS = 250;
export const TYPING_QUIET_MS = 3_000;
/** A key this recent may not be on screen yet: the key's own draft flag is believed over the screen. */
export const DRAFT_TRUST_MS = 5_000;
export const ECHO_POLL_MS = 160;
export const ECHO_WAIT_MS = 15_000;
/** The person's keys are held from the paste for at most this long (the terminal enforces it, sessions.ts). */
export const HOLD_MAX_MS = 20_000;
export const TAKE_MS = 15_000;
export const PROBE_CHARS = 24;
/** What Claude Code and Codex show in place of a long paste (white space taken out). */
export const COLLAPSED = ["[Pastedtext#", "[...Truncatedtext#", "[PastedContent"];

/** Why a delivery waits. */
export type Hold = "closed" | "composing" | "dialog" | "working" | "taking" | "typing" | "draft" | "nobox" | "queued" | "limited" | "signedout";
/** Why a delivery will not be typed. */
export type Refusal = "changed" | "multiline" | "gone";
/** Why a pasted prompt was not submitted. */
export type Withheld = "no_echo" | "input" | "dialog" | "changed" | "closed" | "hold_cap" | "write_failed";

/** The program in front of a terminal: what a request is bound to. */
export interface Front {
  agent: string;
  /** its conversation id, when omher knows it */
  conv?: string;
  /** which program run in that terminal (a new start is a new run); -1: none runs */
  run: number;
}

/** What the screen shows, read only when the cheap checks pass. */
export interface ScreenLook {
  /** a dialog, menu or trust dialog waits for an answer */
  dialog: boolean;
  /** the input box: null for a program whose box is not read */
  box: { found: boolean; empty: boolean } | null;
  /** where the paste should show: the input box's text, or the lines at the cursor */
  shown: string;
}

/** One look at a terminal. */
export interface Look {
  /** its program runs and takes input (not closed, not held, not in the undo window) */
  running: boolean;
  front: Front;
  bracketed: boolean;
  composing: boolean;
  working: boolean;
  /** the person's last key in it (ms; 0: none) */
  keyAt: number;
  /** the person's last key left a line unfinished (no Enter, Ctrl+C or Ctrl+U after it) */
  draftKey: boolean;
  /** writes to it other than a delivery's, counted */
  rev: number;
  /** what its Claude Code or Codex reports of itself (agentState.ts), when known */
  agent?: { state: string; wait?: string } | null;
  /** the terminal holds the person's keys for a delivery now */
  holding: boolean;
  screen(): ScreenLook;
}

/** A look as a delivery may use it while the computer's session is ending or omher quits (app/sessionEnd.ts): the
 *  terminal's program is about to be stopped, so it reads as not taking input. A prompt still waiting is held
 *  ("closed") and one already pasted is never submitted; nothing is typed into a program that is being torn down. */
export function lookWhileEnding(look: Look | null, ending: boolean): Look | null {
  return look && ending ? { ...look, running: false } : look;
}

/** A request bound to `a` was raised for another program than `b` runs now. */
export function changed(a: Front, b: Front): boolean {
  if (a.agent !== b.agent) return true;
  if (a.run >= 0 && a.run !== b.run) return true;
  return !!a.conv && !!b.conv && a.conv !== b.conv;
}

export const multiLine = (prompt: string) => prompt.includes("\n");

/** The ready check: why the prompt cannot be typed now, or null. `taking`: the previous delivery is still being taken;
 *  `force`: Send now. */
export function check(look: Look, bound: Front, prompt: string, o: { now: number; taking: boolean; force: boolean }): { hold?: Hold; refuse?: Refusal } | null {
  if (!look.running) return { hold: "closed" };
  if (changed(bound, look.front)) return { refuse: "changed" };
  if (look.composing) return { hold: "composing" };
  // the CLI's own report: waiting on the person is a dialog even when the screen shows none omher can read; a limit
  // or a lost sign-in holds whatever Send now says; working is the same wait as the screen's work signal
  const st = look.agent?.state;
  if (st === "waiting" && look.agent?.wait) return { hold: "dialog" };
  if (st === "limited") return { hold: "limited" };
  if (st === "signedOut") return { hold: "signedout" };
  if (!o.force && (look.working || st === "working")) return { hold: "working" };
  if (!o.force && o.taking) return { hold: "taking" };
  const recent = look.keyAt > 0 && o.now - look.keyAt < TYPING_QUIET_MS;
  if (!o.force && recent) return { hold: "typing" };
  const s = look.screen();
  if (s.dialog) return { hold: "dialog" };
  if (look.draftKey && (s.box === null || o.now - look.keyAt < DRAFT_TRUST_MS)) return { hold: "draft" };
  if (s.box && !s.box.found) return { hold: "nobox" };
  if (s.box && !s.box.empty) return { hold: "draft" };
  if (!look.bracketed && multiLine(prompt)) return { refuse: "multiline" };
  return null;
}

const compact = (s: string) => s.replace(/\s+/g, "");

/** The paste shows in `shown`: its first or last PROBE_CHARS non-white characters, or a collapsed-paste marker. */
export function pasteEchoed(prompt: string, shown: string): boolean {
  const body = [...compact(prompt)];
  if (!body.length) return false;
  const s = compact(shown);
  const head = body.slice(0, PROBE_CHARS).join("");
  const tail = body.slice(-PROBE_CHARS).join("");
  return s.includes(head) || s.includes(tail) || COLLAPSED.some((m) => s.includes(m));
}

/** One look after the paste: Enter now, look again, or do not press Enter (and why). */
export function commitStep(look: Look | null, bound: Front, prompt: string, rev: number, waited: number): "enter" | "wait" | Withheld {
  if (!look || !look.running) return "closed";
  if (changed(bound, look.front)) return "changed";
  if (look.rev !== rev) return "input";
  if (!look.holding) return "hold_cap";
  const s = look.screen();
  if (s.dialog) return "dialog";
  if (pasteEchoed(prompt, s.shown)) return "enter";
  return waited >= ECHO_WAIT_MS ? "no_echo" : "wait";
}

/** The previous delivery to a terminal is still being taken: the agent works now, or it was not yet seen working and
 *  TAKE_MS has not passed since its Enter. */
export function stillTaking(t: { at: number; seen: boolean } | undefined, working: boolean, now: number): boolean {
  if (!t) return false;
  if (working) return true;
  return !t.seen && now - t.at < TAKE_MS;
}

// ---- the driver ------------------------------------------------------------------------------------------------

export interface DeliverIo {
  /** a look at session `id`'s terminal; null: the session is gone */
  look(id: string): Look | null;
  /** write the paste and start holding the person's keys; the input count after it, or null when nothing was written */
  paste(id: string, prompt: string): Promise<number | null>;
  /** press Enter, then replay the held keys; false: the write failed */
  enter(id: string): Promise<boolean>;
  /** replay the held keys without Enter */
  release(id: string): void;
  now(): number;
  later(fn: () => void, ms: number): unknown;
  cancel(timer: unknown): void;
}

export type DeliverState =
  | { phase: "waiting"; hold: Hold }
  | { phase: "typing" }
  | { phase: "done"; outcome: "typed" }
  | { phase: "done"; outcome: "pasted"; why: Withheld }
  | { phase: "done"; outcome: "refused"; why: Refusal };

interface Job {
  key: string;
  session: string;
  prompt: string;
  bound: Front;
  force: boolean;
  state: DeliverState;
}

/** The deliveries of allowed prompts, in the order they were allowed. `changed(key, state)` hears every new state. */
export function createDeliverer(io: DeliverIo, onState: (key: string, s: DeliverState) => void) {
  const jobs: Job[] = [];
  /** terminals with a delivery between its paste and its outcome */
  const active = new Set<string>();
  const taking = new Map<string, { at: number; seen: boolean }>();
  let timer: unknown = null;

  const set = (j: Job, s: DeliverState) => {
    const same = JSON.stringify(j.state) === JSON.stringify(s);
    j.state = s;
    if (s.phase === "done") jobs.splice(jobs.indexOf(j), 1);
    if (!same || s.phase === "done") onState(j.key, s);
  };

  const commit = async (j: Job, rev: number, pastedAt: number) => {
    const step = commitStep(io.look(j.session), j.bound, j.prompt, rev, io.now() - pastedAt);
    if (step === "wait") return void io.later(() => void commit(j, rev, pastedAt), ECHO_POLL_MS);
    active.delete(j.session);
    if (step !== "enter") {
      io.release(j.session);
      set(j, { phase: "done", outcome: "pasted", why: step });
      return schedule();
    }
    const ok = await io.enter(j.session).catch(() => false);
    if (ok) taking.set(j.session, { at: io.now(), seen: false });
    set(j, ok ? { phase: "done", outcome: "typed" } : { phase: "done", outcome: "pasted", why: "write_failed" });
    schedule();
  };

  const start = async (j: Job) => {
    active.add(j.session);
    set(j, { phase: "typing" });
    const rev = await io.paste(j.session, j.prompt).catch(() => null);
    if (rev === null) {
      active.delete(j.session);
      io.release(j.session);
      set(j, { phase: "done", outcome: "pasted", why: "write_failed" });
      return schedule();
    }
    void commit(j, rev, io.now());
  };

  const tick = () => {
    timer = null;
    const now = io.now();
    for (const [s, t] of taking) {
      const l = io.look(s);
      const working = !!l?.working;
      if (working) t.seen = true;
      if (!l || !stillTaking(t, working, now)) taking.delete(s);
    }
    const seen = new Set<string>();
    for (const j of [...jobs]) {
      if (j.state.phase !== "waiting") continue;
      // the first waiting delivery of each terminal is looked at; the ones behind it wait their turn
      if (seen.has(j.session) || active.has(j.session)) {
        seen.add(j.session);
        set(j, { phase: "waiting", hold: "queued" });
        continue;
      }
      seen.add(j.session);
      const look = io.look(j.session);
      if (!look) {
        set(j, { phase: "done", outcome: "refused", why: "gone" });
        continue;
      }
      const w = !!look.working;
      const t = taking.get(j.session);
      if (t && w) t.seen = true;
      const why = check(look, j.bound, j.prompt, { now, taking: stillTaking(t, w, now), force: j.force });
      if (why?.refuse) set(j, { phase: "done", outcome: "refused", why: why.refuse });
      else if (why?.hold) set(j, { phase: "waiting", hold: why.hold });
      else void start(j);
    }
    schedule();
  };

  const schedule = () => {
    if (timer !== null) return;
    if (!jobs.some((j) => j.state.phase === "waiting") && !taking.size) return;
    timer = io.later(tick, LOOK_MS);
  };

  return {
    /** The person allowed request `key`: deliver `prompt` to session `session`, to the program `bound` names. */
    allow(key: string, session: string, prompt: string, bound: Front) {
      if (jobs.some((j) => j.key === key)) return;
      const j: Job = { key, session, prompt, bound, force: false, state: { phase: "waiting", hold: "queued" } };
      jobs.push(j);
      if (timer !== null) io.cancel(timer);
      timer = null;
      tick();
    },
    /** Send now: skip the waits for the turn, the previous delivery and the quiet after typing. */
    force(key: string) {
      const j = jobs.find((x) => x.key === key);
      if (!j || j.state.phase !== "waiting") return;
      j.force = true;
      if (timer !== null) io.cancel(timer);
      timer = null;
      tick();
    },
    /** Stop waiting to deliver `key` (the person denied it after all, or its session went). Not once it is pasted. */
    drop(key: string): boolean {
      const j = jobs.find((x) => x.key === key);
      if (!j || j.state.phase !== "waiting") return false;
      jobs.splice(jobs.indexOf(j), 1);
      return true;
    },
    state: (key: string): DeliverState | null => jobs.find((j) => j.key === key)?.state ?? null,
    /** tests: what the driver keeps */
    busy: () => ({ jobs: jobs.length, active: [...active], taking: [...taking.keys()] }),
  };
}

export type Deliverer = ReturnType<typeof createDeliverer>;

/** A bot's prompt as it may be typed: control characters out (C0, DEL, C1; a newline stays, CR LF is one newline), and
 *  the invisible format characters rule 45 takes out of platform text (Unicode Cf: bidirectional overrides and
 *  isolates, zero-width characters, the byte-order mark), which would make what the card shows differ from what the
 *  program reads. The shell does the same when it takes the request (term_share.rs); the page does it again before it
 *  shows or types anything. */
export function cleanPrompt(s: string): string {
  // eslint-disable-next-line no-control-regex
  return s.replace(/\r\n/g, "\n").replace(/[\u0000-\u0009\u000b-\u001f\u007f-\u009f]|\p{Cf}/gu, "");
}

/** What a terminal sends by itself that cannot change what the program's input box holds: a focus report, a mouse
 *  wheel or hover report, and its answers to the program's own queries (cursor position, device attributes, an OSC or
 *  DCS reply). These go to the program at once, never held and never counted as the person's input. */
export function passiveReport(d: string): boolean {
  if (d === "\x1b[I" || d === "\x1b[O") return true;
  const mouse = /^\x1b\[<(\d+);\d+;\d+[Mm]$/.exec(d);
  if (mouse) {
    const b = Number(mouse[1]);
    return (b & 64) !== 0 || ((b & 32) !== 0 && (b & 3) === 3);
  }
  // CSI <row>;<col> R, CSI ? … c / CSI > … c, CSI ? … $ y (mode report), OSC … BEL|ST, DCS … ST
  return /^\x1b\[\d+;\d+R$|^\x1b\[[?>][\d;]*c$|^\x1b\[\?[\d;]*\$y$|^\x1b\][^\x07\x1b]*(\x07|\x1b\\)$|^\x1bP[^\x1b]*\x1b\\$/.test(d);
}

/** Whether the person's input `d` leaves a line unfinished in the program: anything but Enter, Ctrl+C or Ctrl+U. */
export const leavesDraft = (d: string): boolean => !(d === "\r" || d === "\x03" || d === "\x15" || (d.endsWith("\r") && !d.includes("\x1b")));

/** The person's keys held in one terminal from a delivery's paste to its Enter. It lives with the terminal's own input
 *  path (sessions.ts: xterm's onData asks `take` first), so every key goes either to the program or here, never both
 *  and never neither. `end` writes Enter (when asked) and then the held keys, as separate writes made in that order in
 *  the same turn; after `maxMs` the hold ends by itself, without Enter, so keys are never kept longer. */
export function createKeyHold(write: (d: string) => Promise<unknown>, later: (fn: () => void, ms: number) => unknown, cancel: (h: unknown) => void, maxMs = HOLD_MAX_MS) {
  let keys: string | null = "";
  const timer = later(() => void Promise.all(end(false)).catch(() => undefined), maxMs);
  const end = (enter: boolean): Promise<unknown>[] => {
    const held = keys;
    keys = null;
    cancel(timer);
    const out = enter ? ["\r"] : [];
    if (held) out.push(held);
    return out.map(write);
  };
  return {
    /** keys are held now */
    holding: () => keys !== null,
    /** hold `d` if the hold is on; false: it is off and `d` goes to the program as usual */
    take(d: string): boolean {
      if (keys === null) return false;
      keys += d;
      return true;
    },
    end,
  };
}

export type KeyHold = ReturnType<typeof createKeyHold>;
