import { phonePage } from "../app/remote";
import { randomId } from "../lib/randomId";
import { readStored, saveStored } from "../lib/storage";
import { isLinkId } from "./termLink";

// A server can be shared by multiple browsers. A local s1 or panel-1 only
// identifies a row within one page. Never send those keys to a remote host.
const SCOPE = "omher.terminalScope";
let owner = "";
let persistent = false;
let preparing: Promise<void> | undefined;
const valid = (value: unknown): value is string => typeof value === "string" && /^[a-f0-9]{32}$/.test(value);

export const newPaneId = (): string | undefined => phonePage() ? randomId() : undefined;
export const terminalStorageReady = () => !phonePage() || persistent;
export const terminalScope = () => owner;

export function rowStorageKey(id: string, link: string | undefined): string {
  if (!phonePage()) return id;
  return owner && isLinkId(link) ? owner + "-r" + link : "";
}

export function panelStorageKey(id: number, uid: string | undefined): string {
  if (!phonePage()) return "panel-" + id;
  return owner && valid(uid) ? owner + "-p" + uid : "";
}

async function prepare() {
  // A transient id still lets this page attach and clean up its own files.
  owner = "w" + randomId();
  const accept = (saved: string | null | undefined) => {
    if (saved && /^w[a-f0-9]{32}$/.test(saved)) {
      owner = saved;
      persistent = true;
    }
  };
  window.addEventListener("storage", (e) => {
    if (e.key === null || (e.key === SCOPE && e.newValue !== owner)) persistent = false;
  });
  const saved = readStored(SCOPE);
  if (saved !== null) return accept(saved);
  // Only initialization requires mutual exclusion. Never block first paint
  // indefinitely on another tab, or adopt an owner after a terminal starts.
  const controller = new AbortController();
  const { signal } = controller;
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    if (!navigator.locks) return;
    const init = navigator.locks.request(SCOPE, { signal }, () => {
      if (signal.aborted) return;
      const winner = readStored(SCOPE);
      if (winner !== null) return accept(winner);
      if (saveStored(SCOPE, owner)) accept(readStored(SCOPE));
    });
    const limit = new Promise<void>((done) => {
      timer = setTimeout(() => { controller.abort(); done(); }, 1000);
    });
    await Promise.race([init, limit]);
  } finally {
    controller.abort();
    clearTimeout(timer);
  }
}

export function prepareTerminalStorage() {
  return preparing ??= prepare().catch(() => { persistent = false; });
}

// A second tab restoring the same panel starts a *different* shell. It must
// not take over the first shell's scrollback or run its saved program.
export async function holdPanelStorage(key: string): Promise<(() => void) | null> {
  if (!key || !terminalStorageReady()) return null;
  if (!phonePage()) return () => {};
  return new Promise<(() => void) | null>((resolve) => {
    let expired = false;
    const decline = () => {
      expired = true;
      clearTimeout(timer);
      resolve(null);
    };
    const timer = setTimeout(decline, 1000);
    try {
      void navigator.locks.request("omher.panel." + key, { ifAvailable: true }, (lock) => {
        if (!lock || expired || !terminalStorageReady()) return decline();
        clearTimeout(timer);
        return new Promise<void>((release) => resolve(release));
      }).catch(decline);
    } catch {
      decline();
    }
  });
}
