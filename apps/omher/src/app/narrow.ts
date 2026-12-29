// A window narrower than 700px (a phone, on the remote web page) shows the app with its sidebar in a drawer. The Tauri
// window is at least 900px wide, so the desktop app never takes this branch.
import { useSyncExternalStore } from "react";
import { phonePage } from "./remote";

export const NARROW_QUERY = "(max-width: 699px)";

const media = (q: string): MediaQueryList | null => (typeof window !== "undefined" && typeof window.matchMedia === "function" ? window.matchMedia(q) : null);

// One native change callback per query, so React sees all new snapshots together.
function viewportQuery(q: string) {
  const listeners = new Set<() => void>();
  let list: MediaQueryList | null = null;
  const notify = () => { for (const listener of Array.from(listeners)) listener(); };
  const subscribe = (listener: () => void) => {
    if (!listeners.size) {
      list = media(q);
      list?.addEventListener("change", notify);
    }
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
      if (!listeners.size) {
        list?.removeEventListener("change", notify);
        list = null;
      }
    };
  };
  const snapshot = () => (list ?? media(q))?.matches ?? false;
  return { subscribe, snapshot };
}
const queries = new Map<string, ReturnType<typeof viewportQuery>>();
function useMedia(q: string): boolean {
  let query = queries.get(q);
  if (!query) queries.set(q, query = viewportQuery(q));
  return useSyncExternalStore(query.subscribe, query.snapshot, () => false);
}

/** Whether the app should use the narrow phone/drawer layout: any narrow viewport on the remote web page
 *  (`phonePage()`), or a coarse-pointer narrow touch viewport elsewhere. A desktop non-remote compact window
 *  with a fine pointer stays in desktop layout. */
export function useNarrow(): boolean {
  return useMedia(phonePage() ? NARROW_QUERY : PHONE_QUERY);
}

/** A window lower than the desktop app's least height (520px, tauri.conf.json): a phone held sideways, a small browser
 *  window. The sidebar's lists have no room for a region each there: they are one scrolled column, as in the drawer. */
export const LOW_QUERY = "(max-height: 519.98px)";
export function useLow(): boolean {
  return useMedia(LOW_QUERY);
}

/** A phone: narrower than 700px and a finger for a pointer. It types on a soft keyboard, with no hardware keys: Enter is
 *  a new line there and a button sends (a narrow desktop window with a mouse keeps Enter to send). */
export const PHONE_QUERY = `${NARROW_QUERY} and (pointer: coarse)`;
export function usePhone(): boolean {
  return useMedia(PHONE_QUERY);
}

export const isTouchPhone = () =>
  typeof matchMedia !== "undefined" &&
  (matchMedia(PHONE_QUERY).matches || (matchMedia(NARROW_QUERY).matches && typeof navigator !== "undefined" && navigator.maxTouchPoints > 0));

/** The drawer's controls that take the person somewhere: a bot, a thread, a terminal, a new agent started, a page.
 *  Choosing one closes the drawer, as a phone's navigation drawer does. Everything else in it (a chevron that folds
 *  a list, the search, a "…" or "+" menu, a section header) unfolds or edits in place and keeps it open. */
export const DRAWER_GOES = [
  "[data-lead-go]", "[data-testid=lead-home]",
  "[data-testid='drawer-close']", // explicit close button at the top right of the mobile drawer
  "button.bot", // a bot's main chat (BotRow)
  "[data-testid='clear-chat-confirm'] [data-testid='thread-confirm-remove']:enabled", // opens the bot's main chat
  "button.dk-t", // a quick bot tile in the drawer dock (Dock)
  ".needs-item:not(.needs-static)", // a Needs-you jump item or restore entry (NeedsStrip)
  ".needs-pr", // a Needs-you PR jump entry (NeedsStrip)
  "[data-testid='needs-overlap-focus']", // an overlap jump action (OverlapMark)
  "button.th-open", // a thread (ThreadTree)
  ".side-rooms button", // open or create a group room
  "button.ss-open", // a terminal (SessionsSection)
  "[data-testid='term-port']", // a terminal listening port chip opens the mobile preview sheet
  "[data-testid^='session-agent-']", // a new terminal's agent (local or remote), from the + menu
  "[data-testid='session-remote']", // a remote terminal entry, from the + menu
  "[data-testid='tasks-open']",
  "[data-testid='tasks-badge']",
  "[data-testid^='tasks-bar-']:not([data-testid='tasks-bar-menu']):not([data-testid='tasks-bar-hide'])",
  "[data-testid^='nav-']", // the pages at the foot: automations, plugins, apps, settings
].join(", ");

/** Whether a click on `target` inside the drawer chose a place to go (DRAWER_GOES). Never a control that unfolds
 *  something (`aria-expanded`), even inside one that goes. */
export function drawerCloses(target: Element): boolean {
  if (target.closest("[aria-expanded]")?.matches("button, [role='button']")) return false;
  return !!target.closest(DRAWER_GOES);
}
