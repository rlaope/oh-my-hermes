// Open the SESSIONS + menu from elsewhere (⌘N, the Spaces header +, the first-run card's "New session"), or close it
// (⌘T starts a terminal without it). The always-mounted host in App renders the single launcher from this state.
// Also: the shells this computer offers for a Shell row (the + menu's Shell ▸ list, Settings › Terminal), asked once.
import { useEffect, useState, useSyncExternalStore } from "react";
import { getShellHost, type ShellInfo } from "../terminal/host";

export interface OpenNewSessionOpts {
  folder?: string;
  device?: string;
  trigger?: HTMLElement | null;
}

export interface NewSessionMenuState {
  open: boolean;
  folder?: string;
  device?: string;
  seq: number;
  trigger: HTMLElement | null;
}

const openers = new Set<(opts?: OpenNewSessionOpts) => void>();
const closers = new Set<() => void>();
const stateListeners = new Set<() => void>();

let state: NewSessionMenuState = { open: false, seq: 0, trigger: null };

function emitState(): void {
  for (const f of [...stateListeners]) f();
}

function activeTrigger(): HTMLElement | null {
  if (typeof document === "undefined") return null;
  const el = document.activeElement;
  return el instanceof HTMLElement && el !== document.body ? el : null;
}

let shellsAsked: Promise<ShellInfo[]> | null = null;
/** The shells a Shell row may run here (the shell's `shells_available`, default first); [] when it cannot say. */
export function loadShells(): Promise<ShellInfo[]> {
  return (shellsAsked ??= getShellHost()
    .shells()
    .then((l) => (Array.isArray(l) ? l : []))
    .catch(() => {
      shellsAsked = null;
      return [];
    }));
}

/** `loadShells()` for a component: null until it answers. */
export function useShells(): ShellInfo[] | null {
  const [list, setList] = useState<ShellInfo[] | null>(null);
  useEffect(() => {
    let live = true;
    void loadShells().then((l) => live && setList(l));
    return () => {
      live = false;
    };
  }, []);
  return list;
}

export function getNewSessionMenuState(): NewSessionMenuState {
  return state;
}

export function isNewSessionMenuOpen(): boolean {
  return state.open;
}

export function subscribeNewSessionMenu(f: () => void): () => void {
  stateListeners.add(f);
  return () => {
    stateListeners.delete(f);
  };
}

export function useNewSessionMenuState(): NewSessionMenuState {
  return useSyncExternalStore(subscribeNewSessionMenu, getNewSessionMenuState, getNewSessionMenuState);
}

export function useNewSessionMenuOpen(): boolean {
  return useSyncExternalStore(subscribeNewSessionMenu, isNewSessionMenuOpen, isNewSessionMenuOpen);
}

export function onOpenNewSessionMenu(f: (opts?: OpenNewSessionOpts) => void): () => void {
  openers.add(f);
  return () => {
    openers.delete(f);
  };
}

export function onCloseNewSessionMenu(f: () => void): () => void {
  closers.add(f);
  return () => {
    closers.delete(f);
  };
}

/** Close the + menu when it is open. */
export function closeNewSessionMenu(): void {
  if (state.open) {
    state = { open: false, folder: undefined, device: undefined, seq: state.seq, trigger: null };
    emitState();
  }
  for (const f of [...closers]) f();
}

/** Open the + menu; a string sets the folder (folder header's +), or an options object may also pre-select a device. */
export function openNewSessionMenu(opts?: string | OpenNewSessionOpts): void {
  const norm = typeof opts === "string" ? { folder: opts } : opts;
  const nextFolder = norm?.folder;
  const nextDevice = norm?.device;
  const nextTrigger = norm && "trigger" in norm ? (norm.trigger ?? null) : state.open ? state.trigger : activeTrigger();
  const optionsChanged = !state.open || state.folder !== nextFolder || state.device !== nextDevice;
  if (optionsChanged || state.trigger !== nextTrigger) {
    state = {
      open: true,
      folder: nextFolder,
      device: nextDevice,
      seq: optionsChanged ? state.seq + 1 : state.seq,
      trigger: nextTrigger,
    };
    emitState();
  }
  for (const f of [...openers]) f(norm);
}

/** Toggle the + menu from a header button. */
export function toggleNewSessionMenu(opts?: OpenNewSessionOpts): void {
  if (state.open) closeNewSessionMenu();
  else openNewSessionMenu(opts);
}
