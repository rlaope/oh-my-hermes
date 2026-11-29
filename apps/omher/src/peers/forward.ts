// A peer bot's localhost link, opened through a forward of one port over the person's own ssh (BOUNDARY rule 63).
// A bot on another computer answers with `http://localhost:5173/` for a server it started there; clicked here that
// address is this computer's. A click on such a link in that bot's chat or thread asks first (ForwardAsk.tsx): Open
// asks the desktop shell (src-tauri/src/forward.rs) to forward the one port and open `localhost:<local>` with the
// link's own path, query and fragment; Open here instead opens the link as written; Cancel does nothing. Open may be
// remembered per computer in this module's memory only, so a restart asks again.
// In a plain browser (dev, e2e) a mock host plays the shell: it starts nothing and opens the rewritten link in a tab.
import { useEffect, useSyncExternalStore } from "react";
import { isRemote } from "./peerKey";
import { onPeerRemoved, peerList } from "./links";

const LOOPBACK = new Set(["localhost", "127.0.0.1", "[::1]"]);
export const MIN_PORT = 1024;

/** The port of a link that applies: `http` or `https`, host exactly `localhost`, `127.0.0.1` or `[::1]` (as `new URL`
 *  reads it), no user name or password, a port written out and from 1024 to 65535. Anything else is null. */
export function forwardPort(url: string): number | null {
  let u: URL;
  try {
    u = new URL(url.trim());
  } catch {
    return null;
  }
  if (u.protocol !== "http:" && u.protocol !== "https:") return null;
  if (u.username || u.password) return null;
  if (!LOOPBACK.has(u.hostname)) return null;
  if (!u.port) return null;
  const port = Number(u.port);
  return Number.isInteger(port) && port >= MIN_PORT && port <= 65535 ? port : null;
}

/** The computer id of a bot on another computer (`<peer>:<name>`), else null. */
export function peerOf(bot: string | null | undefined): string | null {
  return bot && isRemote(bot) ? bot.slice(0, bot.indexOf(":")) : null;
}

/** What a click on `url` does in the main column showing `view` for `bot` (its main chat or one of its threads): the
 *  computer and port to ask about, or null when the link opens as any other link does. */
export function forwardFor(url: string, bot: string | null | undefined, view: string): { peer: string; port: number } | null {
  if (view !== "chat") return null;
  const peer = peerOf(bot);
  if (!peer) return null;
  const port = forwardPort(url);
  return port === null ? null : { peer, port };
}

// ---- Open remembered per computer, for this run only -------------------------------------------------------

const remembered = new Set<string>();
export const isRemembered = (peer: string): boolean => remembered.has(peer);
export function remember(peer: string): void {
  remembered.add(peer);
}
// a computer removed (and perhaps connected again later under the same id) is asked about again
onPeerRemoved((peer) => remembered.delete(peer));

// ---- the shell's side ---------------------------------------------------------------------------------------

/** One open forward (forward.rs `ForwardInfo`). */
export interface ForwardInfo {
  peer: string;
  /** The port on the other computer. */
  port: number;
  /** The port on this computer. */
  local: number;
  opened_at: number;
  used_at: number;
  /** When it stops unless clicked again (30 minutes after the last click). */
  ends_at: number;
}

export interface ForwardHost {
  /** Forward the link's port and open the rewritten link; the address opened, or a rejection with one line. */
  open(peer: string, url: string): Promise<string>;
  list(): Promise<ForwardInfo[]>;
  stop(peer: string, port: number): Promise<void>;
}

const inTauri = () => typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

class TauriForwards implements ForwardHost {
  private async call<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
    const { invoke } = await import("@tauri-apps/api/core");
    return invoke<T>(cmd, args);
  }
  open(peer: string, url: string) {
    return this.call<string>("forward_open", { peer, url });
  }
  list() {
    return this.call<ForwardInfo[]>("forward_list");
  }
  stop(peer: string, port: number) {
    return this.call<void>("forward_stop", { peer, port });
  }
}

/** The mock shell: port 4999 is refused on the other computer, as ssh says it; port 3000 is held here, so the forward
 *  takes another local port; every other port forwards to the same number. */
const MOCK_REFUSED: Record<number, string> = { 4999: "channel 2: open failed: connect failed: Connection refused" };
const MOCK_TAKEN: Record<number, number> = { 3000: 49231 };
const LIFETIME_MS = 30 * 60 * 1000;

class MockForwards implements ForwardHost {
  private open_: ForwardInfo[] = [];
  async open(peer: string, url: string) {
    await new Promise((r) => setTimeout(r, 80));
    const port = forwardPort(url);
    if (port === null) throw new Error("not a localhost link with a port from 1024 to 65535");
    if (MOCK_REFUSED[port]) throw new Error(MOCK_REFUSED[port]);
    const now = Date.now();
    let f = this.open_.find((x) => x.peer === peer && x.port === port);
    if (f) {
      f.used_at = now;
      f.ends_at = now + LIFETIME_MS;
    } else {
      f = { peer, port, local: MOCK_TAKEN[port] ?? port, opened_at: now, used_at: now, ends_at: now + LIFETIME_MS };
      this.open_.push(f);
    }
    const u = new URL(url);
    const to = `${u.protocol}//localhost:${f.local}${u.pathname}${u.search}${u.hash}`;
    window.open(to, "_blank", "noopener");
    return to;
  }
  async list() {
    return this.open_.map((f) => ({ ...f }));
  }
  async stop(peer: string, port: number) {
    this.open_ = this.open_.filter((f) => !(f.peer === peer && f.port === port));
  }
}

let host: ForwardHost | null = null;
export function getForwardHost(): ForwardHost {
  if (!host) host = inTauri() ? new TauriForwards() : new MockForwards();
  return host;
}

/** Tests: play the shell. */
export function setForwardHost(h: ForwardHost): void {
  host = h;
}

// ---- the open forwards, for Settings › Remote machines --------------------------------------------------------

let forwards: ForwardInfo[] = [];
const listeners = new Set<() => void>();

export async function refreshForwards(): Promise<void> {
  forwards = await getForwardHost()
    .list()
    .catch(() => forwards);
  for (const l of [...listeners]) l();
}

/** The open forwards, read again every 5 s while shown. */
export function useForwards(): ForwardInfo[] {
  useEffect(() => {
    void refreshForwards();
    const id = setInterval(() => void refreshForwards(), 5000);
    return () => clearInterval(id);
  }, []);
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => forwards,
    () => forwards,
  );
}

export async function stopForward(peer: string, port: number): Promise<void> {
  await getForwardHost().stop(peer, port);
  await refreshForwards();
}

// ---- a click -----------------------------------------------------------------------------------------------

/** The rejection's one line (the shell's own words, which already carry ssh's masked last line). */
export function failLine(e: unknown): string {
  return String((e as { message?: string })?.message ?? e)
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 300);
}

export const peerLabel = (peer: string): string => peerList().find((p) => p.id === peer)?.label ?? peer;

/** The computer and port of each Open under way: a second click on one is ignored, so it starts one `ssh`. */
const pending = new Set<string>();
const keyOf = (peer: string, port: number) => `${peer}|${port}`;
export const isPending = (peer: string, port: number): boolean => pending.has(keyOf(peer, port));

/** Forward and open; rejects with the one line that says why. */
export async function openForward(peer: string, url: string, port: number): Promise<string> {
  const k = keyOf(peer, port);
  pending.add(k);
  try {
    return await getForwardHost().open(peer, url);
  } finally {
    pending.delete(k);
    void refreshForwards();
  }
}

/** What the confirmation shows: the computer, the port, the link as clicked and where it was. */
export interface ForwardAskReq {
  peer: string;
  port: number;
  url: string;
  at: DOMRect | null;
  /** A remembered Open that failed: the card shows why, with its three answers. */
  error?: string;
  /** A remembered Open under way: the card only says it is opening. */
  opening?: boolean;
}

let asking: ForwardAskReq | null = null;
const askListeners = new Set<() => void>();

function setAsking(req: ForwardAskReq | null) {
  asking = req;
  for (const l of [...askListeners]) l();
}

/** Close the card `req` showed, and only that one: an Open that ends late never closes a newer card. */
export function closeAsk(req: ForwardAskReq): void {
  if (asking === req) setAsking(null);
}

/** Tests: the card shown now. */
export const askingNow = (): ForwardAskReq | null => asking;

export function useForwardAsk(): ForwardAskReq | null {
  return useSyncExternalStore(
    (l) => {
      askListeners.add(l);
      return () => askListeners.delete(l);
    },
    () => asking,
    () => asking,
  );
}

/** A click on a link that applies: ask, or, when Open was remembered for that computer, open through the forward
 *  and, when that fails, show the card with why. */
export async function clickForward(req: ForwardAskReq): Promise<void> {
  if (isPending(req.peer, req.port)) return; // that port is opening already
  if (!isRemembered(req.peer)) {
    setAsking(req);
    return;
  }
  const shown = { ...req, opening: true };
  setAsking(shown);
  try {
    await openForward(req.peer, req.url, req.port);
    closeAsk(shown);
  } catch (e) {
    // its own card, or no card at all (another link's card came and went meanwhile): say why; never over another
    if (asking === shown || asking === null) setAsking({ ...req, error: failLine(e) });
  }
}

/** e2e and tests: forget the remembered Opens (a restart does the same). */
export function forgetRemembered(): void {
  remembered.clear();
}
