// Bots and TERMINALS sessions. While a TERMINALS session is listed, omher keeps a small status file for it that a bot
// holding its link can read (`~/.omher/terminals/<link id>.json`, written by the shell, src-tauri/src/term_share.rs):
// its title, CLI, folder, state, start time and last printed line. A bot asks to type into the session by putting a
// request in the session's inbox (the OMH tool `omh_omher_terminal`). The shell checks every inbox file (the user's
// own owner-only plain file, 16 KB at most, never a link) and hands the page the request; the page shows it as a card
// on the session ("<bot> wants to type into <title>"), with Deny and Allow once. Only Allow types it, through the
// delivery of termDeliver.ts (it waits for the terminal to be ready, pastes, sees the paste land, then presses Enter;
// the card says why it waits, and "Send now" skips the waits that are the person's to skip), and every request asks
// on its own card: there is no
// standing grant, because the sender name is what the requesting local process wrote in the request (any process of
// the same OS user can write any name), so it cannot show that a later request comes from the bot the person allowed.
// A session that cannot take input now (paused, ended, its program not started) shows the card too, with Deny and
// "Resume and send" (it starts again, and the prompt is typed once its program runs). A prompt that could not be typed
// keeps its card, with a line saying so; it never uses up the request. A request for a terminal that already has
// PENDING_MAX waiting, or one the same as a waiting one, gets no card. The status file says what came of the bot's
// last request (`request`: its id, an outcome and a reason code, never its text). Nothing else types a bot's prompt.
import { useSyncExternalStore } from "react";
import { getStore } from "../state/store";
import { isTerminalRec, termFallbackName, type SessionRec } from "./agents";
import { getSessions } from "./sessions";
import { termActs } from "./termActivity";
import { findTermLinks, isLinkId } from "./termLink";
import { pickTitle } from "./titles";
import { termLinkState } from "../chat/parts/TermLinkChip";
import { agentStateOf, needsYou, type WaitKind } from "./agentState";
import { t } from "../i18n";
import { changed, cleanPrompt, createDeliverer, lookWhileEnding, type DeliverIo, type DeliverState, type Front } from "./termDeliver";
import { sessionEnding } from "../app/sessionEnd";
import { isRemote } from "./rterm";

/** What the shell writes for one session (term_share.rs `Status`). */
export interface ShareStatus {
  title: string;
  agent: string;
  cwd: string;
  state: "working" | "news" | "waiting" | "done" | "ended";
  /** ms since the epoch */
  started: number;
  lastLine: string;
  /** `waiting` on what, when its Claude Code or Codex says (agentState.ts): an approval or an answer. Never the
   *  command or the dialog's text. */
  wait?: WaitKind;
  /** what came of the bot's last request for this session (term_share.rs `RequestNote`) */
  request?: RequestNote;
}

/** The outcome of a request, for the bot that sent it: no prompt text, only codes and a time. */
export interface RequestNote {
  /** the request's own id (its inbox file's name) */
  id: string;
  outcome: "waiting" | "typed" | "pasted" | "denied" | "refused";
  /** why it waits, was refused or was not submitted (termDeliver.ts Hold / Refusal / Withheld; "person": the card
   *  waits for an answer; "too_many", "duplicate": no card was shown); "" for typed and denied */
  reason: string;
  /** ms since the epoch */
  at: number;
}

/** A bot's request as the shell hands it over (term_share.rs `Request`). `link`: the session's link id. */
export interface ShareRequest {
  id: string;
  link: string;
  prompt: string;
  from: string;
  session: string;
}

/** A request waiting on the person: the session it is for and a key of its own. */
export interface PendingRequest extends ShareRequest {
  key: string;
  sessionId: string;
  /** the last Allow could not type it (the terminal took no input) */
  failed?: boolean;
  /** "Resume and send" is starting the session; the card waits */
  busy?: boolean;
  /** the program in front when the request came (termDeliver.ts `Front`): it is typed only into that one */
  bound: Front;
  /** allowed: where its delivery is (waiting and why, typing, or how it ended when that was not typed) */
  deliver?: DeliverState;
}

/** The CLIs that run a prompt starting with `!` as a shell command (Claude Code's shell mode, Codex's and Gemini CLI's
 *  and Qwen Code's own), and those that read one starting with `/` as one of their commands (`/permissions`,
 *  `/config`): every agent but the Shell. */
const BANG_SHELL: readonly string[] = ["claude", "codex", "gemini", "qwen"];

/** What request text `prompt` would be to `agent` other than a prompt, as the card says before Allow: "shell" (it
 *  starts with `!`), "command" (with `/`), or null. Only its very first character counts, as the CLI reads it; it is
 *  flagged, never refused. */
export function promptFlag(agent: string, prompt: string): "shell" | "command" | null {
  if (agent === "shell") return null;
  if (prompt.startsWith("!") && BANG_SHELL.includes(agent)) return "shell";
  if (prompt.startsWith("/")) return "command";
  return null;
}

/** The waits that tell what the person does in the terminal; the status file says only "in_use" for any of them. */
const IN_USE: readonly string[] = ["typing", "draft", "composing"];

/** Cards waiting per terminal; a request past them gets none. */
export const PENDING_MAX = 3;
/** A delivery's changed reason for waiting reaches the status file at most this often. */
export const WAIT_NOTE_MS = 10_000;

/** How long "Resume and send" waits for the session's program to run and print, and how often it looks. */
export const RESUME_WAIT_MS = 20_000;
const RESUME_LOOK_MS = 100;
/** After the program's first output, a moment for it to turn on what it asks for (bracketed paste) first. */
const RESUME_SETTLE_MS = 300;

export interface ShareHost {
  write(link: string, status: ShareStatus): Promise<void>;
  remove(link: string): Promise<void>;
  prune(keep: string[]): Promise<void>;
  take(links: string[]): Promise<ShareRequest[]>;
}

const inTauri = () => typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

class TauriShare implements ShareHost {
  private async invoke<T>(cmd: string, args: Record<string, unknown>): Promise<T> {
    const { invoke } = await import("@tauri-apps/api/core");
    return invoke<T>(cmd, args);
  }
  write(link: string, status: ShareStatus) {
    return this.invoke<void>("term_share_write", { link, status });
  }
  remove(link: string) {
    return this.invoke<void>("term_share_remove", { link });
  }
  prune(keep: string[]) {
    return this.invoke<void>("term_share_prune", { keep });
  }
  take(links: string[]) {
    return this.invoke<ShareRequest[]>("term_share_take", { links });
  }
}

type MockShareGlobals = {
  /** e2e: the status files the mock shell keeps, by link id */
  __omherShareFiles?: Record<string, ShareStatus>;
  /** e2e: requests waiting in the mock inboxes (as the OMH tool writes them; `link` is the id) */
  __omherMockInbox?: ShareRequest[];
};

/** The mock shell: status files in memory; requests a test puts in `__omherMockInbox` are taken as the shell would
 *  (control characters out, a newline kept). */
export class MockShare implements ShareHost {
  constructor(private g: MockShareGlobals = globalThis as MockShareGlobals) {}
  async write(link: string, status: ShareStatus) {
    (this.g.__omherShareFiles ??= {})[link] = status;
  }
  async remove(link: string) {
    if (this.g.__omherShareFiles) delete this.g.__omherShareFiles[link];
  }
  async prune(keep: string[]) {
    const f = this.g.__omherShareFiles ?? {};
    for (const k of Object.keys(f)) if (!keep.includes(k)) delete f[k];
  }
  async take(links: string[]) {
    const all = this.g.__omherMockInbox ?? [];
    const mine = all.filter((r) => links.includes(r.link));
    this.g.__omherMockInbox = all.filter((r) => !links.includes(r.link));
    return mine.map((r) => ({ ...r, prompt: cleanPrompt(String(r.prompt ?? "")) })).filter((r) => r.prompt.trim());
  }
}

export { cleanPrompt };

/** What a session's status file says now (null: no file for it, a draft or a chat session). Pure apart from the
 *  clock. */
export function statusOf(rec: SessionRec, agents: Parameters<typeof termFallbackName>[1], unseen: Parameters<typeof termLinkState>[2], now: number): ShareStatus | null {
  if (!rec.linkId || !isTerminalRec(agents, rec)) return null;
  const act = termActs.get(rec.id);
  // what its Claude Code or Codex says it does, while it runs: waiting for the person (and on what), or working
  const st = rec.status === "running" ? agentStateOf(rec.id) : undefined;
  const state = needsYou(st) ? "waiting" : st?.state === "working" ? "working" : termLinkState(rec, act, unseen, now);
  return {
    title: pickTitle(rec, termFallbackName(rec, agents)).title,
    agent: rec.fgAgent ?? rec.agent,
    cwd: act.cwd ?? rec.cwd,
    state,
    started: rec.startedAt,
    lastLine: act.lastLine || act.oscTitle || "",
    ...(state === "waiting" && needsYou(st) ? { wait: st!.wait } : {}),
  };
}

// ---- the store ------------------------------------------------------------------------------------------------

export function createTermShare(host: ShareHost, sessions: () => ReturnType<typeof getSessions>, clock: Pick<DeliverIo, "now" | "later" | "cancel"> = { now: () => Date.now(), later: (fn, ms) => setTimeout(fn, ms), cancel: (h) => clearTimeout(h as ReturnType<typeof setTimeout>) }) {
  /** what was last written, by link id (JSON) */
  const written = new Map<string, string>();
  const removing = new Set<string>();
  /** what came of the last request for each session, by link id: what the file says, and the latest */
  const notes = new Map<string, { told: RequestNote; latest: RequestNote }>();
  let pending: PendingRequest[] = [];
  const subs = new Set<() => void>();
  let seq = 0;
  const emit = () => {
    for (const fn of [...subs]) fn();
  };
  const note = (link: string, id: string, outcome: RequestNote["outcome"], reason = "") => {
    const n: RequestNote = { id, outcome, reason, at: clock.now() };
    const was = notes.get(link);
    notes.set(link, { told: was?.told ?? n, latest: n });
  };
  /** What the status file says of the last request now. A wait whose reason changes is told at most every
   *  WAIT_NOTE_MS (the bot needs the refusals and denials promptly, not every turn of a wait); the latest reason is
   *  told once that time has passed. */
  const told = (link: string, now: number): RequestNote | undefined => {
    const n = notes.get(link);
    if (!n) return undefined;
    const { told: was, latest } = n;
    if (latest !== was && (latest.outcome !== "waiting" || was.outcome !== "waiting" || latest.id !== was.id || now - was.at >= WAIT_NOTE_MS)) n.told = latest;
    return n.told;
  };

  const update = (key: string, p: Partial<PendingRequest>) => {
    pending = pending.map((x) => (x.key === key ? { ...x, ...p } : x));
    emit();
  };
  /** Request `r` is done: its card goes. */
  const drop = (key: string) => {
    pending = pending.filter((p) => p.key !== key);
    emit();
  };

  /** The Diff tab's and TermChat's deliveries in flight (`place` / `send`), by key: who hears how each ended. */
  const placing = new Map<string, { sessionId: string; done: (s: DeliverState) => void; graceUntil?: number; timer?: unknown }>();
  const SEND_GRACE_MS = 1500;
  const finishPlace = (key: string, st: DeliverState) => {
    const entry = placing.get(key);
    if (!entry) return;
    placing.delete(key);
    if (entry.timer !== undefined) clock.cancel(entry.timer);
    if (st.phase === "waiting") deliver.drop(key);
    entry.done(st);
  };

  /** The deliveries of allowed prompts (termDeliver.ts), through the terminal of sessions.ts. */
  const deliver = createDeliverer(
    {
      // no delivery while the session ends: the program is about to be stopped (sessionEnd.ts)
      look: (id) => lookWhileEnding(sessions().deliverLook(id), sessionEnding()),
      front: (id, allowLaunchId) => sessions().deliverFront(id, allowLaunchId),
      paste: async (id, prompt) => (await sessions().typeAllowed(id, "paste", cleanPrompt(prompt))).rev,
      enter: async (id) => sessions().typeAllowed(id, "enter").then((r) => ({ ok: r.rev !== null, dropped: r.dropped })),
      release: async (id, how) => (await sessions().typeAllowed(id, how)).dropped,
      ...clock,
    },
    (key, st) => {
      // the Diff tab's comments (`place`) and TermChat's `send`: told once; `send` gives transient `nobox`/`taking`
      // redraws a brief grace window so phone resizes or fast `/model` commands do not bounce the person's message
      const entry = placing.get(key);
      if (entry) {
        if (st.phase === "typing") {
          if (entry.timer !== undefined) {
            clock.cancel(entry.timer);
            entry.timer = undefined;
          }
          return;
        }
        if (st.phase === "waiting" && entry.graceUntil !== undefined && (st.hold === "nobox" || st.hold === "taking")) {
          const left = entry.graceUntil - clock.now();
          if (left > 0) {
            if (entry.timer === undefined) {
              entry.timer = clock.later(() => finishPlace(key, st), left);
            }
            return;
          }
        }
        return finishPlace(key, st);
      }
      if (st.phase === "placed") return;
      const r = pending.find((p) => p.key === key);
      if (!r) return;
      // the person's own use of the terminal (typing, a draft, a composition) is one code to the bot: not which
      if (st.phase === "waiting") note(r.link, r.id, "waiting", IN_USE.includes(st.hold) ? "in_use" : st.hold);
      else if (st.phase === "done") note(r.link, r.id, st.outcome, st.outcome === "typed" ? "" : st.why);
      if (st.phase === "done" && st.outcome === "typed" && !st.dropped) return drop(key);
      update(key, { deliver: st, failed: false });
    },
  );

  /** Write what changed, remove the files of sessions that are gone. */
  const publish = async (now = clock.now()) => {
    const st = sessions().getState();
    const seen = new Set<string>();
    for (const rec of st.list) {
      const base = statusOf(rec, st.agents, st.unseen[rec.id], now);
      if (!base) continue;
      seen.add(rec.linkId!);
      removing.delete(rec.linkId!);
      const n = told(rec.linkId!, now);
      const s = n ? { ...base, request: n } : base;
      const json = JSON.stringify(s);
      if (written.get(rec.linkId!) === json) continue;
      written.set(rec.linkId!, json);
      await host.write(rec.linkId!, s).catch(() => written.delete(rec.linkId!));
    }
    for (const link of [...written.keys()]) {
      if (seen.has(link)) continue;
      written.delete(link);
      notes.delete(link);
      removing.add(link);
    }
    for (const link of removing) {
      await host.remove(link).then(() => removing.delete(link), () => undefined);
    }
    // a request for a session that is gone goes with it
    const ids = new Set(st.list.map((r) => r.id));
    const keep = pending.filter((p) => ids.has(p.sessionId));
    if (keep.length !== pending.length) {
      for (const p of pending) if (!ids.has(p.sessionId)) deliver.drop(p.key);
      pending = keep;
      emit();
    }
  };

  /** Requests the shell took from the inboxes: each one a card, typed only on its own Allow. Bound to the program in
   *  front of its terminal now. */
  const arrive = (reqs: ShareRequest[]) => {
    let added = false;
    for (const r of reqs) {
      if (!isLinkId(r.link)) continue;
      const rec = sessions().byLink(r.link);
      if (!rec || !isTerminalRec(sessions().getState().agents, rec)) continue;
      // a row on another computer takes no bot prompt: `ssh` is in front of whatever runs there (rule 68)
      if (isRemote(rec)) {
        note(r.link, r.id, "refused", "ssh");
        continue;
      }
      const prompt = cleanPrompt(r.prompt);
      if (!prompt.trim()) continue;
      const mine = pending.filter((p) => p.sessionId === rec.id && (!p.deliver || p.deliver.phase === "waiting"));
      if (mine.some((p) => p.prompt === prompt && p.from === r.from)) {
        note(r.link, r.id, "refused", "duplicate");
        continue;
      }
      if (mine.length >= PENDING_MAX) {
        note(r.link, r.id, "refused", "too_many");
        continue;
      }
      const bound = sessions().deliverLook(rec.id)?.front ?? { agent: rec.agent, run: -1 };
      const key = `rq${++seq}`;
      pending = [...pending, { ...r, prompt, key, sessionId: rec.id, bound }];
      note(r.link, r.id, "waiting", "person");
      added = true;
      // a conversation omher did not know yet (a CLI that came to the front in the last seconds): asked now, so the
      // request is bound to the one in front when it came
      if (!bound.conv && bound.agent !== "shell") void fillConv(key, rec.id, bound);
    }
    if (added) emit();
  };

  /** Request `key`'s binding gets the conversation its CLI holds now, if it is still that program and the request
   *  was not answered yet. */
  const fillConv = async (key: string, id: string, bound: Front) => {
    const f = await sessions().deliverFront(id).catch(() => null);
    const p = pending.find((x) => x.key === key);
    const now = sessions().deliverLook(id)?.front;
    if (!p || p.deliver || !f?.conv || !now || now.agent !== bound.agent || now.run !== bound.run) return;
    pending = pending.map((x) => (x.key === key ? { ...x, bound: { ...x.bound, conv: f.conv! } } : x));
  };

  const poll = async () => {
    const links = [...written.keys()];
    if (!links.length) return;
    const got = await host.take(links).catch(() => [] as ShareRequest[]);
    if (got.length) arrive(got);
  };

  /** The session's program runs and has printed since `since` (ms), within RESUME_WAIT_MS. */
  const ready = async (id: string, since: number): Promise<Front | null> => {
    const end = Date.now() + RESUME_WAIT_MS;
    let first: Front | undefined;
    while (Date.now() < end) {
      const now = sessions().deliverLook(id);
      if (!now) return null;
      if (now.running) first ??= now.front;
      if (first && (!now.running || changed(first, now.front))) return null;
      if (first && (termActs.get(id).lastOut ?? 0) >= since) {
        await new Promise((res) => setTimeout(res, RESUME_SETTLE_MS));
        const latest = sessions().deliverLook(id);
        return latest?.running && !changed(first, latest.front) ? latest.front : null;
      }
      await new Promise((res) => setTimeout(res, RESUME_LOOK_MS));
    }
    return null;
  };

  /** The person's answer to request `key`. "once": deliver it (termDeliver.ts); on a terminal that takes no input now
   *  the card stays, with its line. "resume": start the session again, wait for its program, then deliver it. "now":
   *  Send now, for a delivery that waits. "deny": no (also while its delivery waits). "dismiss": put away the card of a
   *  delivery that ended without typing it. */
  const answer = async (key: string, choice: "deny" | "once" | "resume" | "now" | "dismiss") => {
    const r = pending.find((p) => p.key === key);
    if (!r || r.busy) return;
    const ph = r.deliver?.phase;
    if (choice === "dismiss") return ph === "done" ? drop(key) : undefined;
    if (choice === "deny") {
      if (ph === "typing" || ph === "done") return;
      deliver.drop(key);
      note(r.link, r.id, "denied");
      return drop(key);
    }
    if (choice === "now") return deliver.force(key);
    if (ph) return; // allowed already
    if (choice === "resume") {
      update(key, { busy: true, failed: false });
      const since = Date.now();
      const rec = sessions().getState().list.find((x) => x.id === r.sessionId);
      if (rec?.paused) await sessions().resume(r.sessionId);
      else if (rec && !sessions().canType(r.sessionId)) await sessions().restart(r.sessionId);
      const ok = await ready(r.sessionId, since);
      if (!pending.some((p) => p.key === key)) return; // the session went meanwhile
      update(key, { busy: false, failed: !ok });
      if (ok) deliver.allow(key, r.sessionId, r.prompt, { ...r.bound, run: ok.run, target: ok.target, conv: r.bound.conv ?? ok.conv });
      return;
    }
    if (!sessions().canType(r.sessionId)) return update(key, { failed: true });
    deliver.allow(key, r.sessionId, r.prompt, r.bound);
  };

  // A direct send can still be waiting for a redraw without being active or having a bot card.
  // Never queue another direct send behind it. The caller keeps its unsent draft.
  const busy = (id: string) => deliver.busy().active.includes(id)
    || [...placing.values()].some(p => p.sessionId === id)
    || pending.some(p => p.sessionId === id && (p.deliver?.phase === "waiting" || p.deliver?.phase === "typing"));

  /** The person's own text (the Diff tab's review comments, BOUNDARY.md rule 81) into session `id`'s agent input: the
   *  same delivery and ready check as a bot's allowed prompt, one paste and never Enter. Not ready now: nothing is
   *  typed and the state says why (it never waits for later). Resolves with how it ended. */
  const place = (id: string, text: string): Promise<DeliverState> => {
    const prompt = cleanPrompt(text);
    if (!prompt.trim()) return Promise.resolve({ phase: "done", outcome: "refused", why: "gone" });
    if (!sessions().canType(id)) return Promise.resolve({ phase: "waiting", hold: "closed" });
    const bound = sessions().deliverLook(id)?.front;
    if (!bound) return Promise.resolve({ phase: "done", outcome: "refused", why: "gone" });
    if (busy(id)) return Promise.resolve({ phase: "waiting", hold: "queued" });
    const key = `dc${++seq}`;
    return new Promise((res) => {
      placing.set(key, { sessionId: id, done: res });
      deliver.allow(key, id, prompt, bound, { enter: false });
    });
  };

  /** The person's own message from a TERMINALS row's chat view, typed into the row's own terminal by the same delivery a
   *  bot's allowed prompt takes (paste alone, Enter once it shows) and bound to the program and conversation in front
   *  now. There is no card and nothing waits behind the person's back: a wait ends it at once and the caller keeps text. */
  const send = (sessionId: string, text: string, isCurrent?: () => boolean, mode: "idle" | "steer" = "idle"): Promise<DeliverState> =>
    new Promise((resolve) => {
      const prompt = cleanPrompt(text);
      const front = sessions().deliverLook(sessionId)?.front;
      if (!prompt.trim() || !front) return resolve({ phase: "done", outcome: "refused", why: "gone" });
      if (busy(sessionId)) return resolve({ phase: "waiting", hold: "queued" });
      const key = `own${++seq}`;
      placing.set(key, { sessionId, done: resolve, graceUntil: clock.now() + SEND_GRACE_MS });
      deliver.allow(key, sessionId, prompt, front, { own: true, isCurrent, steer: mode === "steer" });
    });

  return {
    publish,
    poll,
    arrive,
    answer,
    place,
    send,
    prune: (keep: string[]) => host.prune(keep),
    pending: () => pending,
    subscribe(fn: () => void) {
      subs.add(fn);
      return () => void subs.delete(fn);
    },
  };
}

export type TermShare = ReturnType<typeof createTermShare>;

let share: TermShare | null = null;
export function getTermShare(): TermShare {
  if (!share) {
    share = createTermShare(inTauri() ? new TauriShare() : new MockShare(), getSessions);
    if (typeof window !== "undefined" && !inTauri()) (window as unknown as { __omherShare?: TermShare }).__omherShare = share;
  }
  return share;
}

/** How often omher looks in the inboxes and rewrites changed status files. */
export const SHARE_POLL_MS = 1500;

let started = false;
/** Once per page load: after the session list came back, remove the files of sessions that are gone, then keep the
 *  status files current and look in the inboxes. */
export function startTermShare(): void {
  if (started || typeof window === "undefined") return;
  started = true;
  const s = getTermShare();
  void getStore().resumed.then(async () => {
    const keep = getSessions()
      .getState()
      .list.map((r) => r.linkId)
      .filter((x): x is string => !!x);
    await s.prune(keep).catch(() => undefined);
    let busy = false;
    const tick = async () => {
      if (busy) return;
      busy = true;
      try {
        await s.publish();
        await s.poll();
      } finally {
        busy = false;
      }
    };
    void tick();
    getSessions().subscribe(() => void tick());
    setInterval(() => void tick(), SHARE_POLL_MS);
  });
}

const NONE: PendingRequest[] = [];

/** The requests waiting on the person (all sessions, oldest first). */
export function usePendingRequests(): PendingRequest[] {
  const s = getTermShare();
  return useSyncExternalStore(s.subscribe, s.pending, () => NONE);
}

/** `text` with each omher terminal link as that session's title (or "Terminal not on this computer"), for one-line
 *  previews that draw no chip. */
export function termLinkText(text: string): string {
  const found = findTermLinks(text);
  if (!found.length) return text;
  const ss = getSessions();
  const st = ss.getState();
  let out = "";
  let at = 0;
  for (const f of found) {
    const rec = ss.byLink(f.id);
    out += text.slice(at, f.start) + (rec && rec.status !== "draft" ? pickTitle(rec, termFallbackName(rec, st.agents)).title : t("tlink.gone"));
    at = f.end;
  }
  return out + text.slice(at);
}
