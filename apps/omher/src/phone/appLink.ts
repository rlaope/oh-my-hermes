// The phone page inside the omh-mobile app (apps/omh-mobile): what the app's own code does in place of a browser. The
// bridge is reached over SSH (`omh mobile chat`, docs/OMHER-BOUNDARY.md rule 125), one JSON frame at a time through the
// app's commands `chat_open`, `chat_send` and `chat_close` (apps/omh-mobile/src-tauri/src/lib.rs).
import { useSyncExternalStore } from "react";
import { Channel, invoke } from "@tauri-apps/api/core";
import type { Key } from "../i18n";
import { networkBlocked } from "./homeNetwork";

/** Why there is no chat, as the app's Rust side names it (src-tauri/src/error.rs). */
export interface AppProblem {
  kind: string;
  message: string;
}

/** The app's Android side (MainActivity.kt). Absent when the app runs on a computer for development. */
interface OmhAndroid {
  /** "chat", "home" or, for a connection code, "setup" (the setup screen takes the code itself). */
  takeLaunchTarget(): string | null;
  openLink?(url: string): boolean;
  setPageLook?(red: number, green: number, blue: number, light: boolean): void;
}
const android = (): OmhAndroid | undefined => (window as { omhAndroid?: OmhAndroid }).omhAndroid;

/** What the person has to change first. The app does not ask the computer again by itself for these: a refused key sent
 *  every few seconds makes sshd block the phone's address. */
const LASTING = new Set(["not_configured", "not_pinned", "host_key_mismatch", "auth_rejected", "not_paired", "key_lost", "omh_missing", "omh_old", "omher_old", "app_old"]);
const ASK_AGAIN_MS = 60_000;
const WIDGETS_MS = 60_000;

let problem: AppProblem | null = null;
let askAgainAt = 0;
const subs = new Set<() => void>();

function setProblem(next: AppProblem | null): void {
  if (next?.kind === "locked") return location.replace("/index.html"); // the app's lock screen
  problem = next;
  askAgainAt = next && LASTING.has(next.kind) ? Date.now() + ASK_AGAIN_MS : 0;
  for (const f of subs) f();
}

const asProblem = (e: unknown): AppProblem => {
  const p = e as Partial<AppProblem> | null;
  return typeof p?.kind === "string" ? { kind: p.kind, message: String(p.message ?? "") } : { kind: "ssh", message: e instanceof Error ? e.message : String(e) };
};

export const useAppProblem = (): AppProblem | null =>
  useSyncExternalStore(
    (f) => (subs.add(f), () => subs.delete(f)),
    () => problem,
  );

/** A computer that cannot be reached, told apart from a phone that does not let the app look for it. */
async function whyNot(e: unknown): Promise<AppProblem> {
  const p = asProblem(e);
  if (p.kind !== "unreachable" && p.kind !== "timeout") return p;
  const host = await invoke<{ link: { host: string } | null }>("config_get").then((c) => c.link?.host, () => undefined);
  return host && networkBlocked(host) ? { ...p, kind: "no_network" } : p;
}

const HELP: Record<string, Key> = {
  no_network: "phone.app.noNetwork",
  unreachable: "phone.app.unreachable",
  timeout: "phone.app.unreachable",
  not_configured: "phone.app.noComputer",
  not_pinned: "phone.app.noComputer",
  host_key_mismatch: "phone.app.keyChanged",
  key_lost: "phone.app.keyLost",
  auth_rejected: "phone.app.notPaired",
  not_paired: "phone.app.notPaired",
  omh_missing: "phone.app.omhMissing",
  omh_old: "phone.app.omhOld",
  omher_old: "phone.app.omherOld",
  app_old: "phone.app.appOld",
  omher_closed: "phone.app.omherClosed",
};
/** What to do about it; an error with no words of its own shows what the computer said. */
export const problemHelp = (p: AppProblem): Key => HELP[p.kind] ?? "phone.app.failed";
/** Whether the app's own computer screen is where it is put right. */
export const onComputerScreen = (p: AppProblem): boolean => ["phone.app.noComputer", "phone.app.keyChanged", "phone.app.keyLost", "phone.app.notPaired"].includes(problemHelp(p));

/** Asks the computer again now. */
export function tryAgain(): void {
  askAgainAt = 0;
  window.dispatchEvent(new Event("online")); // the bridge client dials at once on this (lib/bridge.ts `watchWake`)
}

/** Ends every chat this app has open. A page that loads waits for it, so that it ends none of its own. */
const closeChats = (): Promise<unknown> => invoke("chat_close", { id: null }).catch(() => undefined);
let ready: Promise<unknown> = Promise.resolve();

/** The app lock: the phone's fingerprint or screen lock before anything of the bots shows. */
export const appLockGet = (): Promise<boolean> => invoke<boolean>("app_lock_get");
/** Android asks the person first, under this title. */
export const appLockSet = (on: boolean, title: string): Promise<boolean> => invoke<boolean>("app_lock_set", { on, title });

/** The app's own screens are its first page: the computer's status, and pairing. */
export const openAppScreen = (screen: "home" | "setup"): void => void closeChats().then(() => location.assign(`/index.html#${screen}`));

/** Opens a checked web link in the phone's browser. This page can reach the app's commands, so it never goes anywhere. */
export const openInBrowser = (url: string): boolean => android()?.openLink?.(url) === true;

/** What the bridge client uses of a WebSocket, over one `chat_open`. */
export class AppSocket {
  readyState = 0;
  onopen: (() => void) | null = null;
  onmessage: ((m: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  private id: number | null = null;
  private sending: Promise<unknown> = Promise.resolve();
  private early: string[] = [];

  constructor(_url: string) {
    void this.open();
  }

  private async open(): Promise<void> {
    await ready; // at least one turn: the client sets its handlers after the constructor
    if (askAgainAt > Date.now()) return this.ended();
    const frame = new Channel<string>((data) => (this.readyState === 0 ? this.early.push(data) : this.readyState === 1 && this.onmessage?.({ data })));
    const closed = new Channel<null>(() => this.ended());
    try {
      this.id = await invoke<number>("chat_open", { onFrame: frame, onClose: closed });
    } catch (e) {
      const why = await whyNot(e);
      if (this.readyState === 0) setProblem(why);
      return this.ended();
    }
    if (this.readyState !== 0) return this.drop(); // closed while it was opening
    setProblem(null);
    this.readyState = 1;
    this.onopen?.();
    for (const data of this.early.splice(0)) this.onmessage?.({ data });
  }

  /** In order: the app runs commands side by side, so each frame waits until the one before it was taken. */
  send(frame: string): void {
    this.sending = this.sending.then(() => (this.readyState === 1 ? invoke("chat_send", { id: this.id, frame }) : undefined)).catch(() => this.close());
  }

  close(): void {
    if (this.readyState === 3) return;
    this.drop();
    this.ended();
  }

  private drop(): void {
    if (this.id !== null) void invoke("chat_close", { id: this.id }).catch(() => undefined);
    this.id = null;
  }

  private ended(): void {
    if (this.readyState === 3) return;
    this.readyState = 3;
    this.onclose?.();
  }
}

/** The widgets show what `omh mobile status` last said; while the chat is in front, that is a minute old at most. */
async function refreshWidgets(): Promise<void> {
  if (document.hidden || problem) return;
  try {
    await invoke("widget_snapshot_save", { status: await invoke("status") });
  } catch {
    /* the widgets keep what they have, with its time */
  }
}

/** The phone's own bars take the page's colour, with icons that show on it. */
function followLook(): void {
  const [red, green, blue] = (getComputedStyle(document.body).backgroundColor.match(/\d+/g) ?? []).map(Number);
  if (blue !== undefined) android()?.setPageLook?.(red!, green!, blue, document.documentElement.dataset.theme === "light");
}

/** Before the store connects. */
export function startAppLink(): void {
  ready = closeChats(); // what the page before this one left open
  (globalThis as { WebSocket: unknown }).WebSocket = AppSocket;
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) return;
    askAgainAt = 0; // back from the computer or from Settings: worth asking again
    void refreshWidgets();
  });
  window.addEventListener("omh-launch", () => {
    const target = android()?.takeLaunchTarget();
    if (target === "home" || target === "setup") openAppScreen(target);
  });
  new MutationObserver(followLook).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "data-palette"] });
  requestAnimationFrame(followLook);
  setTimeout(() => void refreshWidgets(), 3000);
  setInterval(() => void refreshWidgets(), WIDGETS_MS);
}
