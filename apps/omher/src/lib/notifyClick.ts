// A phone's notification click (remote web mode). A phone shows its notifications through the service worker
// (remote/pwa/sw.js), and a click there reaches the worker, not this page. Each notification carries the id of its
// click here and the bot it is about. The worker hands both to an open omher page (`NOTE_CLICK_MESSAGE`), which runs
// that click (the same `onClick` a desktop browser's notification runs); a page loaded since has lost the click and
// opens the bot. With no page open the worker opens one at `?omherBot=<bot>`, and the page opens that bot once its
// bot list is read. Only a phone's page does any of this: the desktop app never hooks the worker.
import { phonePage } from "../app/remote";
import { isLinkId } from "../sessions/termLink";
import type { Note } from "./notify";

/** What sw.js posts to the page on a notification click. */
export const NOTE_CLICK_MESSAGE = "omher:notification-click";
/** The address query naming the bot a page opened from a notification shows first. */
export const LAUNCH_BOT_PARAM = "omherBot";
/** The address query naming the terminal session a page opened from a notification shows first. */
export const LAUNCH_SESSION_PARAM = "omherSession";
/** How many clicks of shown notifications are kept (an older notification opens its bot). */
const CLICKS_KEPT = 32;

interface RowLink {
  id: string;
  linkId?: string;
}
let sessionLinks: () => readonly RowLink[] = () => [];
export function setNotificationSessions(read: () => readonly RowLink[]): void {
  sessionLinks = read;
}

export function notificationSession(link: string): string | undefined {
  if (!isLinkId(link)) return;
  const matches = sessionLinks().filter((r) => r.linkId === link);
  return matches.length === 1 ? matches[0].id : undefined;
}

const clicks = new Map<string, { run: () => void; bot: string; session?: string; localId?: string }>();
let clickSeq = 0;
const pageId = globalThis.crypto?.randomUUID?.() ?? Math.random().toString(36).slice(2);
type OpenBot = (bot: string, session?: string) => void;
export type PhoneNotice = "fileProbeFailed" | "downloadFailed" | "unknown" | "gone" | "conversationOffline" | "renew";
let showNotice: ((notice: PhoneNotice) => void) | null = null;
const pendingNotices = new Set<PhoneNotice>();

type NoticePage = "accounts" | "home";
let openPage: ((page: NoticePage) => void) | null = null;
let openBot: OpenBot | null = null;
let openSession: ((session: string) => void) | null = null;
let pending: { bot: string; session?: string } | { terminal: string } | { page: NoticePage } | null = null;
let hooked = false;

/** Listens for the worker's messages, once. */
function hook(): void {
  if (hooked || typeof navigator === "undefined" || !("serviceWorker" in navigator)) return;
  try {
    navigator.serviceWorker.addEventListener("message", (e) => void workerMessage(e.data));
    hooked = true;
  } catch {
    // Browser policy can make the worker inaccessible even when the API is present.
  }
}

function launchUrl(bot: string, session?: string): string {
  if (!bot) return session ? "/?omherSession=" + encodeURIComponent(session) : "/";
  const chat = "/?omherBot=" + encodeURIComponent(bot);
  return session ? chat + "&omherFolder=" + encodeURIComponent(session) : chat;
}

export function phoneNoteData(note: Pick<Note, "bot" | "target">, onClick?: () => void) {
  hook();
  const click = pageId + "-" + ++clickSeq;
  const target = note.target ?? { bot: note.bot };
  const bot = "bot" in target ? target.bot : "";
  const localId = "terminal" in target ? target.terminal : undefined;
  const link = localId && sessionLinks().find((r) => r.id === localId)?.linkId;
  const session = "bot" in target ? target.session : isLinkId(link) ? link : undefined;
  if (onClick && (!localId || session)) {
    clicks.set(click, { run: onClick, bot, session, localId });
    while (clicks.size > CLICKS_KEPT) clicks.delete(clicks.keys().next().value as string);
  }
  return { bot, click, session, url: launchUrl(bot, session) };
}

/** A message from the service worker: a notification click runs that notification's click, else opens its bot.
 *  True when it was a notification click. */
export function workerMessage(data: unknown): boolean {
  if (!data || typeof data !== "object") return false;
  const m = data as { type?: unknown; click?: unknown; bot?: unknown; session?: unknown; page?: unknown; unconfirmed?: unknown };
  if (m.type === "omher:push-renew") {
    phoneNotice("renew");
    return true;
  }
  if (m.type !== NOTE_CLICK_MESSAGE) return false;
  if (m.unconfirmed === true) phoneNotice("unknown");
  const bot = typeof m.bot === "string" ? m.bot : "";
  const session = typeof m.session === "string" && m.session ? m.session : undefined;
  const terminal = bot ? undefined : session;
  const entry = typeof m.click === "string" ? clicks.get(m.click) : undefined;
  pending = null;
  if (entry && typeof m.click === "string" && entry.bot === bot && entry.session === session) {
    clicks.delete(m.click);
    if (!entry.localId || (terminal && notificationSession(terminal) === entry.localId)) {
      entry.run();
      return true;
    }
  }
  if (terminal) {
    if (openSession) openSession(terminal);
    else pending = { terminal };
  } else if (bot) {
    if (openBot) visitBot(openBot, bot, session);
    else pending = { bot, session };
  } else if (m.page === "home" || m.page === "accounts") {
    if (openPage) openPage(m.page);
    else pending = { page: m.page };
  }
  return true;
}

function visitBot(fn: OpenBot, bot: string, session?: string): void {
  if (session) fn(bot, session);
  else fn(bot);
}

export function phoneNotice(notice: PhoneNotice): void {
  if (showNotice) showNotice(notice);
  else pendingNotices.add(notice);
}

export function onPhoneNotice(fn: (notice: PhoneNotice) => void): () => void {
  showNotice = fn;
  hook();
  if (takeLaunchParam("omherAnswer") === "unknown") pendingNotices.add("unknown");
  for (const notice of pendingNotices) fn(notice);
  pendingNotices.clear();
  return () => { if (showNotice === fn) showNotice = null; };
}

function takeLaunchParam(param: string): string | null {
  if (typeof location === "undefined") return null;
  const url = new URL(location.href);
  const val = url.searchParams.get(param);
  if (val === null) return null;
  url.searchParams.delete(param);
  try {
    history.replaceState(history.state, "", url.pathname + url.search + url.hash);
  } catch {
    /* the address keeps the query; the target opens once all the same */
  }
  return val || null;
}

/** The bot a notification opened this page at (`?omherBot=`), once: the address loses the query. */
export function takeLaunchBot(): string | null {
  return takeLaunchParam(LAUNCH_BOT_PARAM);
}

/** The terminal session a notification opened this page at (`?omherSession=`), once. */
export function takeLaunchSession(): string | null {
  return takeLaunchParam(LAUNCH_SESSION_PARAM);
}

/** The store's way to open a terminal session from a phone notification click or launch query. */
export function onNotificationSession(fn: (session: string) => void): void {
  if (!phonePage()) return;
  openSession = fn;
  hook();
  const launch = takeLaunchSession();
  if (pending && "terminal" in pending) {
    const { terminal } = pending;
    pending = null;
    fn(terminal);
  } else if (!pending && launch) fn(launch);
}

/** The store's way to open a bot's chat, once its bot list is read: for a click whose own action this page no longer
 *  holds, and for the bot a notification opened this page at (run now). Does nothing outside a phone's page. */
export function onNotificationBot(fn: OpenBot, page?: (page: NoticePage) => void): void {
  if (!phonePage()) return;
  openBot = fn;
  openPage = page ?? null;
  hook();
  const launch = takeLaunchBot();
  const folder = takeLaunchParam("omherFolder");
  const dest = takeLaunchParam("omherPage");
  if (pending && "bot" in pending) {
    const { bot, session } = pending;
    pending = null;
    visitBot(fn, bot, session);
  } else if (pending && "page" in pending) {
    const destination = pending.page;
    pending = null;
    page?.(destination);
  } else if (!pending && launch) {
    visitBot(fn, launch, folder ?? undefined);
  } else if (!pending && (dest === "accounts" || dest === "home")) {
    page?.(dest);
  }
}
