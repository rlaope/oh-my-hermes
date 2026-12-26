// System notifications while omher is in the background: a bot finished its answer, needs an approval,
// or asked a question. Nothing fires while you are looking at that bot's chat. Errors and clean program ends only
// mark their row; the body is what the bot said, as it would say it (`spoken`). In the desktop app this
// goes through the Tauri notification plugin (macOS Notification Center, Windows toasts); in a plain
// browser (dev, e2e) through the Web Notification API.
import type { ApprovalJob, BridgeEvent } from "./protocol";
import { t } from "../i18n";
import { phonePage } from "../app/remote";
import { phoneNoteData } from "./notifyClick";

export interface Note {
  title: string;
  body: string;
  /** Which bot the notification is about. */
  bot: string;
  target?: { bot: string; session?: string } | { terminal: string };
  /** Collapse repeats of the same kind for the same bot. */
  tag: string;
}

const clip = (s: string, n = 140) => {
  const t = s.replace(/[`*_#>]+/g, "").replace(/\s+/g, " ").trim();
  return t.length > n ? `${t.slice(0, n - 1)}…` : t;
};

/** A URL as its host, a path with folders as its last name: `https://x.y/z?q` -> `x.y`, `/a/b/c.ts` -> `c.ts`. */
export function shortenRefs(s: string): string {
  return s
    .replace(/\b[a-z][a-z0-9+.-]*:\/\/([^\s/?#)]+)[^\s)]*/gi, "$1")
    .replace(/(?:~|\.{1,2})?(?:\/[^\s/]+){2,}\/?|\b[\w.-]+(?:\/[\w.-]+){2,}\/?/g, (m) => m.replace(/\/$/, "").split("/").pop() || m);
}

/** Honorifics a greeting carries; with them and the punctuation gone, a greeting is a few letters. */
const HONORIFIC = /선생님|님|sir|ma'?am|madam|さん|様|先生/gi;
/** A sentence that is only a greeting or filler ("Done!", "네, 선생님!"): six letters or fewer once the honorifics go. */
const filler = (s: string) => (s.replace(HONORIFIC, "").match(/[\p{L}\p{N}]/gu) ?? []).length <= 6;

/** The jobs of a schedule card by name, for one line. */
export const jobNames = (jobs: ApprovalJob[]) => jobs.map((j) => j.name.trim() || j.summary).join(", ");

/** What a bot or agent said, as a notification says it: its first sentence, or up to three when the first is only a
 *  greeting, at most 140 characters. Code blocks, tables, headings, markdown marks, list bullets and asides in
 *  brackets go; a path keeps its last name, a URL its host. Pure. */
export function spoken(text: string, max = 140): string {
  const lines = text
    .replace(/```[\s\S]*?(?:```|$)/g, "\n")
    .replace(/~~~[\s\S]*?(?:~~~|$)/g, "\n")
    .split(/\r?\n/)
    .map((l) => l.trim())
    // tables and headings carry no sentence of the bot's own
    .filter((l) => l && !l.startsWith("|") && !/^#{1,6}\s/.test(l) && !/^[-=*_]{3,}$/.test(l))
    .map((l) =>
      shortenRefs(
        l
          .replace(/^(?:>\s*)+/, "")
          .replace(/^(?:[-*+•]|\d+[.)])\s+(?:\[[ xX]\]\s+)?/, "")
          .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
          .replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, "$1"),
      )
        .replace(/\s*\([^()]*\)|\s*（[^（）]*）/g, "")
        .replace(/\*\*|__|~~|`/g, "")
        .replace(/(^|[\s(])[*_]([^*_\s][^*_]*?)[*_](?=[\s.,!?;:)]|$)/g, "$1$2")
        .replace(/\s+/g, " ")
        .trim(),
    )
    .filter(Boolean);
  // `.` `!` `?` end a sentence before a space (not `c.ts`, `x.y`); full-width marks end one wherever they stand
  const sentences = lines.flatMap((l) => l.split(/(?<=[.!?])\s+|(?<=[。！？])(?![。！？])/).map((x) => x.trim()).filter(Boolean));
  const picked: string[] = [];
  for (const x of sentences) {
    picked.push(x);
    if (picked.length >= 3 || !filler(x)) break;
  }
  const out = picked.join(" ").replace(/([。！？])\s+/g, "$1").replace(/\s+/g, " ").trim();
  return out.length > max ? `${out.slice(0, max - 1).trimEnd()}…` : out;
}

/** `spoken(text)`, or the plain clipped text when nothing sayable is left (an answer that is only a code block). */
const say = (text: string) => spoken(text) || clip(shortenRefs(text));

/** The notification for `ev`, or null when there is nothing worth interrupting for: an answer, an approval, a question.
 *  A turn that ended with an error only marks its chat unless `ctx.errors` ("Also notify on errors"). Pure: no globals. */
export function noteFor(
  ev: BridgeEvent,
  ctx: { name: (bot: string) => string; watching: (bot: string) => boolean; errors?: boolean },
): Note | null {
  const bot = ev.bot;
  if (!bot || ctx.watching(bot)) return null;
  const who = ctx.name(bot);
  switch (ev.event) {
    case "message":
      if (ev.watch) return ev.text.trim() ? watchNote(who, bot, ev.watch.name, ev.text) : null;
      return ev.text.trim() ? { title: who, body: say(ev.text), bot, tag: `${bot}:message` } : null;
    case "approval.request":
      return {
        title: t("note.approval", { bot: who }),
        // a card with several jobs: its command names only the first of them
        body: clip(ev.jobs?.length ? t("ask.scheduleJobs", { n: ev.jobs.length, names: jobNames(ev.jobs) }) : shortenRefs(ev.command || ev.title || t("ask.allowThis"))),
        bot,
        tag: `${bot}:approval`,
      };
    case "clarify.request":
      return { title: t("note.question", { bot: who }), body: ev.question.trim() ? say(ev.question) : t("note.waiting"), bot, tag: `${bot}:clarify` };
    case "secure.request": // no site, no command: a notification shows on a locked screen
      return { title: t("note.secure", { bot: who }), body: t("note.waiting"), bot, tag: `${bot}:secure` };
    case "turn.end":
      return ev.outcome === "error" && ctx.errors
        ? { title: t("note.error", { bot: who }), body: say(ev.error || t("note.failed")), bot, tag: `${bot}:error` }
        : null;
    default:
      return null;
  }
}

/** An automation's answer: "<bot> · <watch>", its first line. */
export function watchNote(who: string, bot: string, name: string, text: string): Note {
  // omher's own Slack briefing reads as "<bot> · Brief", not its job name
  return { title: `${who} · ${name === "omher-brief" ? t("brief.line") : name}`, body: say(text), bot, tag: `${bot}:watch` };
}

/** Answers that came in while omher was closed: one note for the bot, never one per answer. */
export function watchMissedNote(who: string, bot: string, rows: { text: string; watch?: { name: string } }[]): Note | null {
  if (!rows.length) return null;
  const last = rows[rows.length - 1];
  if (rows.length === 1) return watchNote(who, bot, last.watch?.name ?? "", last.text);
  return { title: t("note.watchMany", { bot: who, n: rows.length }), body: say(last.text), bot, tag: `${bot}:watch` };
}

/** A system warning, not a bot's: another app has kept a CPU core busy for over a minute (src/lib/cpu.ts). Pure. */
export function cpuHogNote(h: { name: string; pct: number }): Note {
  return { title: t("cpu.note", { name: h.name, pct: h.pct }), body: t("cpu.noteBody"), bot: "", tag: `cpu:${h.name}` };
}

/** Something a SESSIONS session did that is not a chat event: its program ended, it could not start, or its
 *  terminal rang (a bell or an OSC 9 message: the note says it rang, not that it waits, since it may have finished). */
export interface SessionNote {
  kind: "ended" | "failed" | "bell";
  /** `web-app · Claude Code` */
  name: string;
  code?: number | null;
  error?: string;
  /** How long its program ran, ms (ended). */
  ms?: number;
  /** The turn that failed with this end already said why (its own error notification, when those are on). */
  told?: boolean;
  /** bell: the terminal's foreground program is a coding agent (an agent rings when it waits for the person; a plain
   *  shell rings on a failed tab completion or a stray `\\a`, which only marks the row). */
  agent?: boolean;
}

/** A program that ends this soon after it started did not really run. */
export const EARLY_END_MS = 5000;

/** Whether `n` is worth a notification: a ring, a start that failed, and an end that went wrong (an exit code, a reason,
 *  or within its first 5 s). A clean exit only marks the row. Pure. */
export function sessionRings(n: SessionNote): boolean {
  if (n.kind === "bell") return !!n.agent;
  if (n.kind !== "ended") return true;
  if (n.error || (typeof n.code === "number" && n.code !== 0)) return true;
  return typeof n.ms === "number" && n.ms < EARLY_END_MS;
}

/** The notification for `n` of session `id`. Pure: no globals. */
export function sessionNote(id: string, n: SessionNote): Note {
  const title = t(n.kind === "bell" ? "note.session.bell" : n.kind === "failed" ? "note.session.failed" : "note.session.ended", { name: n.name });
  const exit = typeof n.code === "number" && n.code !== 0 ? t("ss.endedExit", { code: n.code }) : "";
  const body = n.kind === "bell" ? t("note.session.bellBody") : n.error ? say(n.error) : clip(exit || t(n.kind === "failed" ? "ss.couldNotStart" : "note.session.endedBody"));
  return { title, body, bot: id, tag: `${id}:${n.kind}` };
}

/** How long a ring with no words waits for the question that says what it wants. */
export const HOLD_MS = 8000;

/** The notification gate for chats. A ring with no words (a bell, an OSC 9 ring, a question with no text) waits
 *  `ms` per chat: an agent often rings just before the question that says what it wants, and both rang. A texted
 *  question or approval for the same chat takes its place; with nothing in `ms` the held one fires. */
export function createNoteGate(ms = HOLD_MS) {
  const held = new Map<string, ReturnType<typeof setTimeout>>();
  const drop = (key: string) => {
    const h = held.get(key);
    if (h === undefined) return;
    clearTimeout(h);
    held.delete(key);
  };
  return {
    /** `fire` shows chat `key`'s note: `empty` (a ring with no words) is held, `ask` (a texted question or approval)
     *  replaces a held one, `plain` goes out as is. */
    offer(key: string, how: "empty" | "ask" | "plain", fire: () => void) {
      if (how === "empty") {
        drop(key);
        held.set(
          key,
          setTimeout(() => {
            held.delete(key);
            fire();
          }, ms),
        );
        return;
      }
      if (how === "ask") drop(key);
      fire();
    },
    /** Chats with a ring waiting. */
    pending: () => [...held.keys()],
  };
}

const isTauri = () => !!(window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__;

let granted: boolean | null = null;

async function permitted(): Promise<boolean> {
  if (granted !== null) return granted;
  try {
    if (isTauri()) {
      const n = await import("@tauri-apps/plugin-notification");
      granted = (await n.isPermissionGranted()) || (await n.requestPermission()) === "granted";
    } else if (typeof Notification !== "undefined") {
      granted = Notification.permission === "granted" || (await Notification.requestPermission()) === "granted";
    } else {
      granted = false;
    }
  } catch {
    granted = false;
  }
  return granted ?? false;
}

/** How many desktop notes keep their click: an older one's click still brings omher up but opens nothing. */
export const CLICKS_KEPT = 50;

/** The desktop notes' clicks, by the number each note was shown with (its plugin `id`, an i32). The numbers start at a
 *  random point so a note left on screen by an earlier page (a reload) does not match a new note's click. Pure. */
export function createNoteClicks(cap = CLICKS_KEPT, start = Math.floor(Math.random() * 0x40000000)) {
  const open = new Map<number, () => void>();
  let next = start;
  return {
    /** A number for a new note, keeping `fn` as its click when there is one. */
    add(fn?: () => void): number {
      const id = next;
      next = next >= 0x7fffffff ? 1 : next + 1;
      if (!fn) return id;
      open.set(id, fn);
      while (open.size > cap) open.delete(open.keys().next().value as number);
      return id;
    },
    /** The click of note `id`, once; `undefined` for a number no kept note has. */
    take(id: unknown): (() => void) | undefined {
      if (typeof id !== "number") return undefined;
      const fn = open.get(id);
      open.delete(id);
      return fn;
    },
    size: () => open.size,
  };
}

const noteClicks = createNoteClicks();

/** How long a focus waits for the click that brought omher up, so the clicked note wins over the focus fallback. */
export const FOCUS_OPEN_WAIT_MS = 300;

/** The bot to open when omher next gets focus after a desktop notification, for a click no system reports (a
 *  Windows toast clicked in the Action Center, a notification server without actions). */
let openOnFocus: (() => void) | null = null;
let focusHooked = false;
function armFocusOpen(open: () => void): void {
  openOnFocus = open;
  if (focusHooked || typeof window === "undefined") return;
  focusHooked = true;
  window.addEventListener("focus", () => {
    setTimeout(() => {
      const fn = openOnFocus;
      openOnFocus = null;
      fn?.();
    }, FOCUS_OPEN_WAIT_MS);
  });
}

/** A click the shell reports (`note_click.rs`): bring up is done there; this opens what note `id` was about. The
 *  click was reported, so the focus it brings opens no guessed note, even when `id` is no longer kept. */
function onNoteClick(id: unknown): void {
  openOnFocus = null;
  noteClicks.take(id)?.();
}

let clicksHooked = false;
async function hookClicks(): Promise<void> {
  if (clicksHooked) return;
  clicksHooked = true;
  try {
    const { listen } = await import("@tauri-apps/api/event");
    await listen("note-click", (e) => onNoteClick(e.payload));
  } catch {
    clicksHooked = false;
  }
}

/** Show `note`. `onClick` opens that bot's chat on a click: the browser's `onclick`, or in the desktop app the shell's
 *  `note-click` with the number the note was shown with. With `focusOpen` it also opens when the desktop app next gets
 *  focus after the note was shown in the background, for a click the system does not report. Never throws. */
export async function showNote(note: Note, onClick?: () => void, focusOpen = false): Promise<void> {
  if (!(await permitted())) return;
  try {
    if (isTauri()) {
      const n = await import("@tauri-apps/plugin-notification");
      if (onClick) await hookClicks();
      n.sendNotification({ id: noteClicks.add(onClick), title: note.title, body: note.body });
      if (focusOpen && onClick && !windowWatched()) armFocusOpen(onClick);
      return;
    }
    // a phone's browser (Android Chrome) shows a page's notification only through its service worker
    const title = phonePage() ? "omher" : note.title;
    const body = phonePage() ? t("push.privateNote") : note.body;
    if (phonePage() && typeof navigator !== "undefined" && "serviceWorker" in navigator) {
      const reg = await navigator.serviceWorker.getRegistration();
      if (reg?.showNotification) {
        await reg.showNotification(title, { body, tag: note.tag, data: phoneNoteData(note, onClick) });
        return;
      }
    }
    const n = new Notification(title, { body, tag: note.tag });
    n.onclick = () => {
      window.focus();
      onClick?.();
      n.close();
    };
  } catch {
    /* notifications are best effort */
  }
}

/** Show a warning about this computer (disk, CPU). Only a click on it opens `open`: the disk note comes at every start
 *  while space is low, so opening on the next focus put Settings in front each time omher was opened. The sidebar chip
 *  stays for a click the system does not report. */
export const showWarning = (note: Note, open: () => void): Promise<void> => showNote(note, open);

/** True while the person can see the omher window. */
export function windowWatched(): boolean {
  return typeof document !== "undefined" && document.visibilityState === "visible" && document.hasFocus();
}
