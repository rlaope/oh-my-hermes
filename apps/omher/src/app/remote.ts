// Backend mode tracking for the page: local (default), local Windows UI <-> WSL2 backend (BOUNDARY rule 136),
// or remote-only SSH server mode (BOUNDARY rule 47). The page learns the mode from `bridge_status`, which the gate
// polls; gates that handle local paths or server restrictions read `remoteOnly()` and `wslMode()`.
import { useListenerSnapshot } from "../lib/useListenerSnapshot";

export interface ServerMode {
  mode: "local" | "wsl" | "remote";
  host?: string;
  port?: number;
  label?: string;
  distro?: string;
}

let current: ServerMode = { mode: "local" };
const subs = new Set<() => void>();
let markKnown: () => void = () => {};
let isKnown = false;
const known = new Promise<void>((r) => (markKnown = () => ((isKnown = true), r())));
// no shell to ask (browser dev, e2e without the gate stand-in, unit tests): local mode, as before rule 47
if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window || "__OMHER_GATE__" in window)) markKnown();

/** Settles once the mode is known: the gate's first `bridge_status` answer, or at once when there is no shell to ask.
 *  What would send a folder of this computer on its own (a restart's folder chats) waits for it. */
export const modeKnown = (): Promise<void> => known;
/** Whether `modeKnown()` has settled (the bridge client decides at once then, else it waits for it). */
export const modeIsKnown = (): boolean => isKnown;

/** The gate's latest `bridge_status`: the mode it names (a status without one is local, as before rule 47). */
export function noteServerMode(
  s: { mode?: string; host?: string; port?: number; label?: string; distro?: string } | null | undefined,
): void {
  const next: ServerMode =
    s?.mode === "remote"
      ? { mode: "remote", host: s.host, port: s.port, label: s.label }
      : s?.mode === "wsl"
        ? { mode: "wsl", distro: s.distro }
        : { mode: "local" };
  markKnown();
  if (
    next.mode === current.mode &&
    next.host === current.host &&
    next.port === current.port &&
    next.label === current.label &&
    next.distro === current.distro
  ) {
    return;
  }
  current = next;
  for (const f of subs) f();
}

export const serverMode = (): ServerMode => current;

/** Remote web mode: this page is a server's omher, reached from a phone's browser through remote/phone.js, which stands
 *  in for the desktop shell and sets the relay's address before the app loads. What the shell opens on its own screen
 *  (a file manager, the system terminal, another app) would open on the server's, where nobody sits: the page offers
 *  the phone's own way instead (a download), or leaves it out. */
export const phonePage = (): boolean =>
  typeof window !== "undefined" && "__OMHER_RELAY__" in window;

/** True while omher is connected to a remote SSH server instead of a local (Windows/macOS/Linux/WSL2) Hermes. */
export const remoteOnly = (): boolean => current.mode === "remote";

/** True while native Windows omher is talking to its local bridge inside a WSL2 distribution (rule 136). */
export const wslMode = (): boolean => current.mode === "wsl";

/** Active WSL2 distribution name when `wslMode()` is true. */
export const wslDistro = (): string | undefined => (current.mode === "wsl" ? current.distro : undefined);

export function useServerMode(): ServerMode {
  return useListenerSnapshot(subs, () => current);
}

/** How the server is named on screen: its label, else the host. */
export const serverLabel = (s: { host?: string; label?: string } | null | undefined): string => s?.label || s?.host || "";

/** The port field: empty is ssh's own default (undefined), a whole number 1-65535 is that port, anything else null. */
export function parsePort(text: string): number | undefined | null {
  const s = text.trim();
  if (!s) return undefined;
  if (!/^[0-9]{1,5}$/.test(s)) return null;
  const n = Number(s);
  return n >= 1 && n <= 65535 ? n : null;
}

/** Asks the gate to show its Connect form over the app (Settings › Server › Change server). */
export const CHANGE_SERVER_EVENT = "omher:change-server";
export function openChangeServer(): void {
  window.dispatchEvent(new Event(CHANGE_SERVER_EVENT));
}
