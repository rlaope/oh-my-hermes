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
//    (another CLI, a shell after the agent exited, a new run, another conversation), when the request is for a Shell
//    row's shell and a program other than the shell was in front when it came or is in front now (`ssh`, `psql`,
//    `python`: a bot's shell prompt is typed only into the shell's own prompt), and when the program has bracketed
//    paste off and the prompt has several lines (typed, each line would run alone). Right before the paste a fresh
//    look at the front (`DeliverIo.front`: whether the shell is alone in front, the conversation the CLI holds now)
//    decides again (`freshCheck`); a shell that cannot be told alone waits, never assumed alone. A key the person
//    typed while that look was out (nothing holds keys yet) starts the check over, Send now or not.
// 2. Paste alone: one bracketed paste (or, with bracketed paste off, the one line as typed). From here until Enter the
//    person's keys in that terminal are held by the terminal (sessions.ts) and sent after the Enter, in order, once
//    the Enter's write resolved (and those typed while that write is out, after them).
// 3. Confirm, every ECHO_POLL_MS for up to ECHO_WAIT_MS: the paste shows in the input box (its first or last
//    PROBE_CHARS non-white characters, or the CLI's collapsed-paste marker) more often than it did right before the
//    paste, so a line already on screen is never taken for it. For Claude Code and Codex an input box not found is a
//    wait, never the cursor's lines. Then (for a Shell row, after one more fresh look that finds the shell alone)
//    Enter, as its own write. If the deadline passed, the terminal stopped, its program changed, something else was
//    written to it, or a dialog came up, Enter is not pressed: the outcome is "pasted, not submitted". Nothing is ever
//    retried by itself after that. The person's keys held meanwhile are then dropped, never sent (a dialog, a changed
//    program, the terminal stopped, another write, the hold's own cap), except when only the echo never showed and
//    the same prompt is seen (the same program, no dialog, and for Claude Code and Codex the input box found, for a
//    Shell row a fresh look finding the shell itself in front): then the keys up to the first one that could submit,
//    cancel or answer something (`safeText`: text, Backspace and the person's own whole pastes) are sent; an Enter
//    held is never sent unless the delivery's own Enter was. Keys typed while the hold's own writes are in flight
//    are held too and written after them.
// 4. Taken: the next delivery to that terminal waits until the agent was seen working and then resting, or TAKE_MS.
//
// "Send now" skips the waits for the turn, the previous delivery and the quiet after typing, never a dialog on screen,
// a changed program, bracketed paste off with several lines, a draft or an open composition. Pure apart from the
// clock and timers, which the caller injects with the terminal's I/O.
//
// Without Enter (`allow(…, { enter: false })`, the Diff tab's review comments, BOUNDARY.md rule 81): the same ready
// check and fresh look, the same one paste, and then no step 3 at all: the person's keys held during the paste are
// given back (their safe part, `release("text")`) and the outcome is "placed". Nothing in this mode ever presses
// Enter; the person reads the text in the agent's input box and submits it there.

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
export type Hold = "closed" | "composing" | "dialog" | "working" | "taking" | "typing" | "draft" | "nobox" | "queued" | "limited" | "signedout" | "front";
/** Why a delivery will not be typed. */
export type Refusal = "changed" | "multiline" | "gone" | "other";
/** Why a pasted prompt was not submitted. */
export type Withheld = "no_echo" | "input" | "dialog" | "changed" | "closed" | "hold_cap" | "write_failed" | "other";

/** A Shell row's own program (agents.ts `SHELL`). */
const SHELL = "shell";
/** A row on another computer (rterm.ts `RTERM`, rule 68). */
const RTERM = "@ssh";

/** The program in front of a terminal: what a request is bound to. */
export interface Front {
  agent: string;
  /** its conversation id, when omher knows it */
  conv?: string;
  /** which program run in that terminal (a new start is a new run); -1: none runs */
  run: number;
  /** A recreated terminal can start again at run 1. Its in-memory target never repeats. */
  target?: object;
  /** a Shell row: a program other than the shell itself was in front, as the foreground watcher last reported it
   *  (`session-fg`'s `other`; absent: not reported, which never reads as "the shell is alone") */
  other?: boolean;
  /** a Shell row: the watcher could not tell what is in front (`session-fg`'s `unsure`; `other` is set with it, for
   *  every other reader): the delivery waits on it, and a request bound while it could not be told is judged by what is
   *  in front when it would be typed */
  unsure?: boolean;
}

/** A fresh look at the front right before typing (sessions.ts `deliverFront`): for a Shell row whether a program
 *  other than the shell is in front. For a tracked CLI, its current conversation. A dedicated CLI without a
 *  probe may use its launch id for the person's input (absent: no check, null: cannot confirm a known id). */
export interface FreshFront {
  other?: boolean;
  conv?: string | null;
}

/** What the screen shows, read only when the cheap checks pass. */
export interface ScreenLook {
  /** xterm is still parsing host output. */
  pending?: boolean;
  /** a dialog, menu or trust dialog waits for an answer */
  dialog: boolean;
  /** the input box: null for a program whose box is not read */
  box: { found: boolean; empty: boolean } | null;
  /** where the paste should show: the input box's text, or the lines at the cursor; null: a program whose box is
   *  read but not found now (the paste cannot be seen yet) */
  shown: string | null;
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

/** A request bound to `a` was raised for another program than `b` runs now. A conversation known when it was bound
 *  and unknown or different now is another conversation; one not known when it was bound cannot be told. */
export function changed(a: Front, b: Front): boolean {
  if (a.agent !== b.agent) return true;
  if (a.run >= 0 && a.run !== b.run) return true;
  if (a.target && a.target !== b.target) return true;
  return !!a.conv && a.conv !== b.conv;
}

/** A request for a Shell row's shell finds another program in front: it was in front when the request came (the bot
 *  could not have meant the shell's prompt), or it is now; what the watcher could not tell is neither. */
const otherInFront = (bound: Front, now: Front) => bound.agent === SHELL && ((!!bound.other && !bound.unsure) || (!!now.other && !now.unsure));
/** A Shell row whose front the watcher cannot tell now: wait. */
const unsureNow = (bound: Front, now: Front) => bound.agent === SHELL && !!now.unsure;

/** What a fresh look at the front right before typing says: a Shell row's shell not seen alone refuses (another
 *  program) or waits (it could not be told); a conversation known when bound and not the one held now refuses. */
export function freshCheck(bound: Front, f: FreshFront | null): { hold?: Hold; refuse?: Refusal } | null {
  if (bound.agent === SHELL) {
    if (f?.other === true) return { refuse: "other" };
    if (f?.other !== false) return { hold: "front" };
  }
  if (bound.conv && (!f || (f.conv !== undefined && f.conv !== bound.conv))) return { refuse: "changed" };
  return null;
}

export const multiLine = (prompt: string) => prompt.includes("\n");

/** The ready check: why the prompt cannot be typed now, or null. `taking`: the previous delivery is still being taken;
 *  `force`: Send now. */
export function check(look: Look, bound: Front, prompt: string, o: { now: number; taking: boolean; force: boolean; steer?: boolean }): { hold?: Hold; refuse?: Refusal } | null {
  // a row on another computer: `ssh` is in front, and what runs behind it cannot be seen (rule 68)
  if (bound.agent === RTERM || look.front.agent === RTERM) return { refuse: "other" };
  if (!look.running) return { hold: "closed" };
  if (changed(bound, look.front)) return { refuse: "changed" };
  if (otherInFront(bound, look.front)) return { refuse: "other" };
  if (unsureNow(bound, look.front)) return { hold: "front" };
  if (look.composing) return { hold: "composing" };
  // the CLI's own report: waiting on the person is a dialog even when the screen shows none omher can read; a limit
  // or a lost sign-in holds whatever Send now says; working is the same wait as the screen's work signal
  const st = look.agent?.state;
  if (st === "waiting" && look.agent?.wait) return { hold: "dialog" };
  if (st === "limited") return { hold: "limited" };
  if (st === "signedOut") return { hold: "signedout" };
  const working = look.working || st === "working";
  if (!o.force && working && !(o.steer && bound.agent !== SHELL)) return { hold: "working" };
  if (!o.force && o.taking && !working) return { hold: "taking" };
  const recent = look.keyAt > 0 && o.now - look.keyAt < TYPING_QUIET_MS;
  if (!o.force && recent) return { hold: "typing" };
  const s = look.screen();
  if (s.pending) return { hold: "nobox" };
  if (s.dialog) return { hold: "dialog" };
  if (look.draftKey && (s.box === null || o.now - look.keyAt < DRAFT_TRUST_MS)) return { hold: "draft" };
  if (s.box && !s.box.found) return { hold: "nobox" };
  if (s.box && !s.box.empty) return { hold: "draft" };
  if (!look.bracketed && multiLine(prompt)) return { refuse: "multiline" };
  return null;
}

const compact = (s: string) => s.replace(/\s+/g, "");
/** How often `probe` occurs in `s` (overlaps counted). */
const count = (s: string, probe: string) => {
  let n = 0;
  for (let i = s.indexOf(probe); i >= 0; i = s.indexOf(probe, i + 1)) n++;
  return n;
};

/** The paste shows in `shown` and did not before it (`before`, read right before the paste): its first or last
 *  PROBE_CHARS non-white characters, or a collapsed-paste marker, occur more often now than they did then, so a
 *  command run earlier, the previous identical message or an old marker still on screen is not taken for it. */
export function pasteEchoed(prompt: string, shown: string | null, before = ""): boolean {
  const body = [...compact(prompt)];
  if (!body.length || shown === null) return false;
  const s = compact(shown);
  const b = compact(before);
  const head = body.slice(0, PROBE_CHARS).join("");
  const tail = body.slice(-PROBE_CHARS).join("");
  return [head, tail, ...COLLAPSED].some((p) => count(s, p) > count(b, p));
}

/** One look after the paste: Enter now, look again, or do not press Enter (and why). `before`: where the paste would
 *  show, read right before it. The deadline comes before the echo: a page whose timers were held for minutes never
 *  presses Enter on what it then sees. */
export function commitStep(look: Look | null, bound: Front, prompt: string, rev: number, waited: number, before = ""): "enter" | "wait" | Withheld {
  if (!look || !look.running) return "closed";
  if (changed(bound, look.front)) return "changed";
  if (otherInFront(bound, look.front)) return "other";
  if (look.rev !== rev) return "input";
  if (!look.holding) return "hold_cap";
  if (look.composing) return "input";
  if (look.agent?.state === "waiting" || look.agent?.state === "limited" || look.agent?.state === "signedOut") return "dialog";
  const s = look.screen();
  if (s.pending) return waited >= ECHO_WAIT_MS ? "no_echo" : "wait";
  if (s.dialog) return "dialog";
  if (waited >= ECHO_WAIT_MS) return "no_echo";
  // no Enter while the watcher cannot tell the shell is alone (the fresh look before Enter decides once it can)
  if (unsureNow(bound, look.front)) return "wait";
  // A marker or a prefix shows activity, but cannot prove that the entire approved input is there.
  if (!s.shown || !pasteEchoed(prompt, s.shown, before)) return "wait";
  // An agent's screen wraps the paste to the terminal's width (a phone's is narrow) and may indent the
  // continued lines. All of its text must be there, in order; only line breaks and spacing may differ.
  if (s.box) return s.box.found && compact(s.shown) === compact(prompt) ? "enter" : "wait";
  const shown = s.shown.trimEnd();
  const text = prompt.trimEnd();
  if (shown === text) return "enter";
  if (bound.agent !== SHELL) return count(compact(shown), compact(text)) > count(compact(before), compact(text)) ? "enter" : "wait";
  if (!shown.endsWith(text)) return "wait";
  const prefix = before.trimEnd().split("\n").at(-1) ?? "";
  return shown.slice(0, -text.length).trimEnd().endsWith(prefix) ? "enter" : "wait";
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
  /** a fresh look at the program in front of session `id`'s terminal (FreshFront); null: it could not be told */
  front(id: string, allowLaunchId: boolean): Promise<FreshFront | null>;
  /** write the paste and start holding the person's keys; the input count from before it, or null when nothing was
   *  written */
  paste(id: string, prompt: string): Promise<number | null>;
  /** press Enter, then, once that write resolved, the held keys. `ok` false: Enter's write failed (the held keys are
   *  then dropped); `dropped`: some held keys were not sent */
  enter(id: string): Promise<{ ok: boolean; dropped: boolean }>;
  /** end the hold without Enter: "text" sends the held keys' safe part (`safeText`), "drop" none. True: some held
   *  keys were not sent */
  release(id: string, how: "text" | "drop"): Promise<boolean>;
  now(): number;
  later(fn: () => void, ms: number): unknown;
  cancel(timer: unknown): void;
}

export type DeliverState =
  | { phase: "waiting"; hold: Hold }
  | { phase: "typing" }
  /** Enter succeeded. Lost held keys must be reported separately and never cause a retry. */
  | { phase: "done"; outcome: "typed"; dropped?: true }
  /** without Enter: pasted into the input box and left there, the end of that delivery (`dropped`: keys typed during
   *  the paste were not sent). Its own phase: a bot's request never ends this way. */
  | { phase: "placed"; dropped?: true }
  /** `dropped`: keys the person typed during it were not sent */
  | { phase: "done"; outcome: "pasted"; why: Withheld; dropped?: true }
  | { phase: "done"; outcome: "refused"; why: Refusal };

interface Job {
  key: string;
  session: string;
  prompt: string;
  bound: Front;
  force: boolean;
  /** false: paste only, never Enter (the Diff tab's comments) */
  enter: boolean;
  /** true: person's own direct send from TermChat (fast-release `taking` after quick local commands like `/model`) */
  own?: boolean;
  /** A direct send belongs to the calling view and connection until its last write. */
  isCurrent?: () => boolean;
  steer?: boolean;
  state: DeliverState;
  /** its fresh look at the front is out: the ticks leave it alone */
  asking?: boolean;
  /** The conversation probe was available at paste time and must agree again before Enter. */
  checkConversation?: boolean;
}

/** The deliveries of allowed prompts, in the order they were allowed. `changed(key, state)` hears every new state. */
export function createDeliverer(io: DeliverIo, onState: (key: string, s: DeliverState) => void) {
  const jobs: Job[] = [];
  /** terminals with a delivery between its paste and its outcome */
  const active = new Map<string, Job>();
  const taking = new Map<string, { at: number; seen: boolean }>();
  let timer: unknown = null;

  const fresh = (j: Job) => io.front(j.session, !!j.own || !j.enter).catch(() => null);
  const current = (j: Job): boolean => {
    try {
      return !j.isCurrent || j.isCurrent();
    } catch {
      return false;
    }
  };

  const set = (j: Job, s: DeliverState) => {
    const same = JSON.stringify(j.state) === JSON.stringify(s);
    j.state = s;
    // a job that is already gone (dropped meanwhile) takes no other one with it
    const at = jobs.indexOf(j);
    const end = s.phase === "done" || s.phase === "placed";
    if (end) {
      j.isCurrent = undefined;
      if (at >= 0) jobs.splice(at, 1);
    }
    if (!same || end) onState(j.key, s);
  };

  /** Not submitted: the held keys are dropped, or (`text`: the echo alone never showed, at the same prompt) their safe
   *  part sent. */
  const withhold = async (j: Job, why: Withheld, text = false) => {
    const dropped = await io.release(j.session, text ? "text" : "drop").catch(() => true);
    active.delete(j.session);
    set(j, { phase: "done", outcome: "pasted", why, ...(dropped ? { dropped: true as const } : {}) });
    schedule();
  };

  /** The echo never showed: the person's text goes back only where the same prompt is seen. Claude Code and Codex:
   *  the last look found their input box (not found: what is there cannot be told). A Shell row: a fresh look at the
   *  front finds the shell itself in front, as before Enter, and nothing changed while it was out. */
  const unseen = async (j: Job, look: Look, rev: number, waited: number, before: string) => {
    if (look.screen().shown === null) return withhold(j, "no_echo");
    if (j.bound.agent === SHELL) {
      const f = await fresh(j);
      if (f?.other !== false) return withhold(j, "no_echo");
      const again = commitStep(io.look(j.session), j.bound, j.prompt, rev, waited, before);
      if (again !== "no_echo") return withhold(j, again === "wait" || again === "enter" ? "no_echo" : again);
    } else if (j.checkConversation) {
      const f = await fresh(j);
      if (f?.conv !== j.bound.conv) return withhold(j, "changed");
      const again = commitStep(io.look(j.session), j.bound, j.prompt, rev, waited, before);
      if (again !== "no_echo") return withhold(j, again === "wait" || again === "enter" ? "no_echo" : again);
    }
    if (!current(j)) return withhold(j, "changed");
    return withhold(j, "no_echo", true);
  };

  const commit = async (j: Job, rev: number, pastedAt: number, before: string) => {
    const look = io.look(j.session);
    if (!current(j)) return withhold(j, "changed");
    const waited = io.now() - pastedAt;
    let step = commitStep(look, j.bound, j.prompt, rev, waited, before);
    if (step === "wait") return void io.later(() => void commit(j, rev, pastedAt, before), ECHO_POLL_MS);
    if (step === "no_echo") return unseen(j, look!, rev, waited, before);
    // a Shell row: Enter only while the shell itself is seen in front
    if (step === "enter" && j.bound.agent === SHELL) {
      const f = await fresh(j);
      if (f?.other !== false) step = "other";
    }
    if (step === "enter" && j.checkConversation) {
      const f = await fresh(j);
      if (!f?.conv || f.conv !== j.bound.conv) step = "changed";
    }
    if (step !== "enter") return withhold(j, step);
    // A foreground probe yields to keys, screen updates and even a replacement process. No await
    // between this last complete read and entering the hold that writes the carriage return.
    if (!current(j)) return withhold(j, "changed");
    const final = commitStep(io.look(j.session), j.bound, j.prompt, rev, io.now() - pastedAt, before);
    if (final !== "enter") return withhold(j, final === "wait" ? "no_echo" : final);
    const r = await io.enter(j.session).catch(() => ({ ok: false, dropped: true }));
    active.delete(j.session);
    if (r.ok) taking.set(j.session, { at: io.now(), seen: false });
    const dropped = r.dropped ? { dropped: true as const } : {};
    set(j, r.ok ? { phase: "done", outcome: "typed", ...dropped } : { phase: "done", outcome: "pasted", why: "write_failed", ...dropped });
    schedule();
  };

  /** The ready check for `j` on a look now; null: type it. */
  const ready = (j: Job, look: Look, now: number) => {
    const w = !!look.working;
    const t = taking.get(j.session);
    if (t && w) t.seen = true;
    // Fast local slash commands (e.g. `/model opus`) return to an empty prompt without triggering 800ms work beats:
    // once 1.2s have elapsed and the input box is visibly empty and idle, release the 15s taking hold.
    let takingNow = stillTaking(t, w, now);
    if ((j.own || j.key.startsWith("own")) && takingNow && t && !t.seen && !w && now - t.at >= 1200) {
      const scr = look.screen();
      if (!scr.dialog && scr.box?.found && scr.box.empty) {
        taking.delete(j.session);
        takingNow = false;
      }
    }
    return check(look, j.bound, j.prompt, { now, taking: takingNow, force: j.force, steer: j.own && j.steer });
  };

  const start = async (j: Job) => {
    active.set(j.session, j);
    j.asking = true;
    // nothing holds the person's keys yet: one typed during the ask goes to the program, and the look that comes back
    // may be older than it (`psql` and Enter, then the paste in psql), so a key meanwhile starts the check over
    const typed = io.look(j.session)?.rev;
    const f = await fresh(j);
    j.asking = false;
    // dropped meanwhile (the person denied it, its session went): nothing is typed
    if (!jobs.includes(j)) {
      if (active.get(j.session) === j) active.delete(j.session);
      return schedule();
    }
    // what the screen and the front say now, after the ask
    const look = io.look(j.session);
    if (look && look.rev !== typed) {
      active.delete(j.session);
      set(j, { phase: "waiting", hold: "typing" });
      return schedule();
    }
    const why = !look ? { refuse: "gone" as const } : !current(j) ? { refuse: "changed" as const } : (freshCheck(j.bound, f) ?? ready(j, look, io.now()));
    if (why) {
      active.delete(j.session);
      if (why.refuse) set(j, { phase: "done", outcome: "refused", why: why.refuse });
      else if (why.hold) set(j, { phase: "waiting", hold: why.hold });
      return schedule();
    }
    j.checkConversation = !!j.bound.conv && f?.conv !== undefined;
    // where the paste would show, right before it
    const before = look!.screen().shown ?? "";
    set(j, { phase: "typing" });
    const pastedAt = io.now();
    const rev = await io.paste(j.session, j.prompt).catch(() => null);
    if (rev === null) return withhold(j, "write_failed");
    if (!j.enter) return place(j);
    void commit(j, rev, pastedAt, before);
  };

  /** Without Enter: the paste stays in the input box; the person's keys held during it go back (their safe part). */
  const place = async (j: Job) => {
    const dropped = await io.release(j.session, "text").catch(() => true);
    active.delete(j.session);
    set(j, { phase: "placed", ...(dropped ? { dropped: true as const } : {}) });
    schedule();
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
      if (!current(j)) {
        // A foreground probe may still be outstanding. Its late answer cannot release a newer job.
        if (active.get(j.session) === j) active.delete(j.session);
        set(j, { phase: "done", outcome: "refused", why: "changed" });
        continue;
      }
      if (j.asking) {
        seen.add(j.session);
        continue;
      }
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
      // A paused request may be unbound until its first live run. Pin it before any ready hold.
      if (j.bound.run < 0 && look.running) {
        j.bound = { ...j.bound, run: look.front.run, target: look.front.target, conv: j.bound.conv ?? look.front.conv };
      }
      const why = ready(j, look, now);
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
    /** The person allowed request `key`: deliver `prompt` to session `session`, to the program `bound` names.
     *  `enter: false`: paste it and stop, never pressing Enter (outcome "placed"). */
    allow(key: string, session: string, prompt: string, bound: Front, o: { enter?: boolean; own?: boolean; isCurrent?: () => boolean; steer?: boolean } = {}) {
      if (jobs.some((j) => j.key === key)) return;
      const j: Job = { key, session, prompt, bound, force: false, enter: o.enter !== false, own: !!o.own, steer: o.steer, isCurrent: o.isCurrent, state: { phase: "waiting", hold: "queued" } };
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
      j.isCurrent = undefined;
      jobs.splice(jobs.indexOf(j), 1);
      return true;
    },
    state: (key: string): DeliverState | null => jobs.find((j) => j.key === key)?.state ?? null,
    /** tests: what the driver keeps */
    busy: () => ({ jobs: jobs.length, active: [...active.keys()], taking: [...taking.keys()] }),
  };
}

/** A bot's prompt as it may be typed: control characters out (C0, DEL, C1; a newline stays, CR LF is one newline), and
 *  the invisible format characters rule 45 takes out of platform text (Unicode Cf: bidirectional overrides and
 *  isolates, zero-width characters, the byte-order mark), which would make what the card shows differ from what the
 *  program reads. The shell does the same when it takes the request (term_share.rs); the page does it again before it
 *  shows or types anything. */
export function cleanPrompt(s: string): string {
  // eslint-disable-next-line no-control-regex
  return s.replace(/\r\n/g, "\n").replace(/[\u0000-\u0009\u000b-\u001f\u007f-\u009f]|\p{Cf}/gu, "");
}

const MODE_8_REPLY = "\x1b[8;0$y";
const GRAPHICS_SIZE_REPLY = /^\x1b\[\?2;0;\d+;\d+S$/;

/** What a terminal sends by itself that cannot change what the program's input box holds: a focus report, a mouse
 *  wheel or hover report (SGR or X10), and its answers to the program's own queries (cursor position, device
 *  attributes, a mode report, the kitty keyboard flags `CSI ? flags u`, an XTWINOPS size or state reply `CSI n ; … t`,
 *  an OSC or DCS reply). These go to the program at once, never held and never counted as the person's input. */
export function passiveReport(d: string): boolean {
  if (d === "\x1b[I" || d === "\x1b[O") return true;
  if (d === MODE_8_REPLY || GRAPHICS_SIZE_REPLY.test(d)) return true;
  const wheelOrHover = (b: number) => (b & 64) !== 0 || ((b & 32) !== 0 && (b & 3) === 3);
  const mouse = /^\x1b\[<(\d+);\d+;\d+[Mm]$/.exec(d);
  if (mouse) return wheelOrHover(Number(mouse[1]));
  // X10: CSI M and three bytes, each 32 plus the button, the column and the row
  if (d.length === 6 && d.startsWith("\x1b[M")) return wheelOrHover(d.charCodeAt(3) - 32);
  // CSI <row>;<col> R, CSI ? … c / CSI > … c, CSI ? … $ y (mode report), CSI ? … u (kitty flags), CSI n;… t
  // (XTWINOPS), OSC … BEL|ST, DCS … ST
  return /^\x1b\[\d+;\d+R$|^\x1b\[[?>][\d;]*c$|^\x1b\[\?[\d;]*\$y$|^\x1b\[\?\d*u$|^\x1b\[\d+(;\d+)*t$|^\x1b\][^\x07\x1b]*(\x07|\x1b\\)$|^\x1bP[^\x1b]*\x1b\\$/.test(d);
}

/** Whether the person's input `d` leaves a line unfinished in the program: anything but Enter, Ctrl+C or Ctrl+U. */
export const leavesDraft = (d: string): boolean => !(d === "\r" || d === "\x03" || d === "\x15" || (d.endsWith("\r") && !d.includes("\x1b")));

/** The part of the person's held keys that may be sent without the delivery's Enter, into the same program at the same
 *  prompt with no dialog on screen: the longest start made of text (printable characters), Backspace and the person's
 *  own whole bracketed pastes (no escape inside). It stops at the first other key (Enter, Tab, Ctrl+C, Ctrl+D, Esc,
 *  an arrow or any escape sequence), which could submit, cancel, complete or answer something; `cut` is the rest. */
export function safeText(s: string): { keep: string; cut: string } {
  let i = 0;
  while (i < s.length) {
    if (s.startsWith("\x1b[200~", i)) {
      const end = s.indexOf("\x1b[201~", i + 6);
      if (end < 0 || s.slice(i + 6, end).includes("\x1b")) break;
      i = end + 6;
      continue;
    }
    const c = s.codePointAt(i)!;
    if (c < 0x20 || (c >= 0x80 && c <= 0x9f)) break;
    i += c > 0xffff ? 2 : 1;
  }
  return { keep: s.slice(0, i), cut: s.slice(i) };
}

/** The person's keys held in one terminal from a delivery's paste to its Enter. It lives with the terminal's own input
 *  path (sessions.ts: xterm's onData asks `take` first), so every key goes either to the program or here, never both.
 *  `end("enter")` writes Enter and, only once that write resolved, the held keys (the shell's write command keeps no
 *  order between two writes in flight); a failed Enter drops them. `end("text")` writes only their safe part
 *  (`safeText`), `end("drop")` none. Until every write an end sends is done the hold goes on taking keys, and writes
 *  them after the ones before, one write at a time, so a key typed while Enter's write is in flight never overtakes
 *  the held keys. Before each of those writes `open` must still say the terminal may be typed into; once it does not,
 *  the rest is dropped. After `maxMs` the hold ends by itself and drops them: nothing looked at the terminal then, and
 *  keys are never kept longer. Each end says whether keys of the person's were left unsent. */
export function createKeyHold(write: (d: string, part: "enter" | "held") => Promise<unknown>, later: (fn: () => void, ms: number) => unknown, cancel: (h: unknown) => void, maxMs = HOLD_MAX_MS, open: () => boolean = () => true) {
  let keys: string | null = "";
  /** The cap or a target change ended it with keys held. */
  let lost = false;
  let entered = false;
  let expire: (() => void) | undefined;
  const stop = () => {
    if (keys === null) return;
    lost = !!keys;
    keys = null;
    expire?.();
  };
  const timer = later(stop, maxMs);
  /** What is held now, taken out; the hold goes on taking keys until `keys` is set to null. */
  const takeAll = () => {
    const k = keys ?? "";
    if (keys !== null) keys = "";
    return k;
  };
  const drain = async (how: "enter" | "text" | "drop"): Promise<{ ok: boolean; dropped: boolean }> => {
    if (keys === null) {
      const was = lost;
      lost = false;
      return { ok: how !== "enter", dropped: was };
    }
    if (how === "drop") {
      const held = keys;
      keys = null;
      return { ok: true, dropped: !!held };
    }
    // the hold keeps taking keys until every write it sends is done, so a key typed while one is in flight waits
    // behind it instead of reaching the program ahead of it (the shell keeps no order between two writes in flight)
    let dropped = false;
    if (how === "enter") {
      try {
        if (!open()) {
          const held = keys;
          keys = null;
          return { ok: false, dropped: !!held };
        }
        await write("\r", "enter");
        entered = true;
      } catch {
        dropped = !!keys;
        keys = null;
        return { ok: false, dropped };
      }
    }
    // without Enter only the safe part goes; once a key was cut, nothing typed after it goes either
    let cut = false;
    for (let held = takeAll(); held; held = takeAll()) {
      let send = held;
      if (how === "text") {
        const s = cut ? { keep: "", cut: held } : safeText(held);
        send = s.keep;
        if (s.cut) cut = dropped = true;
      }
      if (!send) continue;
      // the terminal may no longer be typed into (closed into its undo window, the session ending): the rest goes
      if (!open()) {
        dropped = true;
        break;
      }
      try {
        await write(send, "held");
      } catch {
        dropped = true;
        break;
      }
    }
    keys = null;
    return { ok: true, dropped };
  };
  let finishing: Promise<{ ok: boolean; dropped: boolean }> | undefined;
  const end = (how: "enter" | "text" | "drop") => {
    if (finishing) return finishing;
    const timeout = new Promise<{ ok: boolean; dropped: boolean }>(resolve => {
      expire = () => resolve({ ok: entered, dropped: lost || entered || how === "text" });
    });
    finishing = Promise.race([drain(how), timeout]).finally(() => {
      expire = undefined;
      finishing = undefined;
      lost = false;
      cancel(timer);
    });
    return finishing;
  };
  return {
    /** Stop intercepting keys as soon as the target goes away. The owner still gets the loss report from end. */
    cancel: () => {
      cancel(timer);
      stop();
    },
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
