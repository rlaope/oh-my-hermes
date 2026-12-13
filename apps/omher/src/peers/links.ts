// The shell owns the SSH links. Local mode attaches them to its bridge, while remote mode opens them directly.
// The same state feeds the SSH marker's status line and Settings › Remote machines.
import { useEffect, useSyncExternalStore } from "react";
import { modeKnown, remoteOnly, serverMode } from "../app/remote";
import { BridgeClient } from "../lib/bridge";
import { getStore } from "../state/store";
import { directBridge } from "./direct";
import { getPeersHost, type PeerStatus } from "./host";

type Listener = () => void;

let peers: PeerStatus[] = [];
const shellPeers = new Map<string, PeerStatus>();
const listeners = new Set<Listener>();
const attached = new Map<string, string>(); // peer id -> the url attached to the bridge
const fresh = new Set<string>(); // peers the person just pressed Connect for: their bots join the sidebar list once

/** The confirm card's Connect added `id`: when its bots arrive they join the sidebar (a reattach on a later start
 *  leaves the list as the person keeps it). */
export function markFresh(id: string): void {
  fresh.add(id);
  // the link may have come up before Connect returned: list its bots now
  if (remoteOnly()) {
    listFreshDirect();
    return;
  }
  const st = shellPeers.get(id);
  if (st?.state === "connected" && attached.has(id)) {
    attached.delete(id);
    void sync(st);
  }
}
let started: Promise<void> | undefined;
let scope: string | undefined;

function emit() {
  for (const l of [...listeners]) l();
}

function updatePeerSnapshot() {
  peers = [...shellPeers.values()].sort((a, b) => a.label.localeCompare(b.label)).map((st) => {
    if (!remoteOnly() || st.state !== "connected" || directBridge.isReady(st.id)) return st;
    return { ...st, state: directBridge.hasOpened(st.id) ? "reconnecting" : "connecting" };
  });
  emit();
}

function listFreshDirect() {
  for (const id of fresh) {
    if (!directBridge.isReady(id)) continue;
    fresh.delete(id);
    const { actions, getState } = getStore();
    void actions.reloadBots().then(() => {
      if (!remoteOnly() || !directBridge.isReady(id)) return;
      for (const bot of getState().bots) if (bot.host?.peer === id) actions.listBot(bot.name, true);
    });
  }
}

/** One short-lived bridge connection for a peers op (the store's own client keeps its events). */
async function withBridge<T>(fn: (b: BridgeClient) => Promise<T>): Promise<T> {
  const b = new BridgeClient();
  try {
    await b.connect();
    return await fn(b);
  } finally {
    b.close();
  }
}

async function sync(st: PeerStatus) {
  if (remoteOnly()) {
    directBridge.sync(st);
    return;
  }
  if (st.state === "connected" && st.url) {
    if (attached.get(st.id) === st.url) return;
    attached.set(st.id, st.url);
    try {
      const r = await withBridge((b) => {
        if (remoteOnly() || shellPeers.get(st.id)?.url !== st.url) throw new Error("SSH link changed");
        return b.request("peers.attach", { peer: st.id, label: st.label, host: st.host, url: st.url! });
      });
      if (fresh.delete(st.id)) {
        await getStore().actions.reloadBots();
        for (const b of r.bots) getStore().actions.listBot(b.name, true);
        if (r.bots[0]) void getStore().actions.selectBot(r.bots[0].name);
        return;
      }
    } catch {
      attached.delete(st.id);
    }
  } else if (st.state === "removed" && attached.has(st.id)) {
    // only a removed peer leaves the list: a link that is reconnecting or failed keeps its bots, shown offline
    // with the link's state on their SSH marker, and a new link replaces the old one when it comes up
    attached.delete(st.id);
    await withBridge((b) => {
      if (remoteOnly() || shellPeers.has(st.id)) throw new Error("SSH link changed");
      return b.request("peers.detach", { peer: st.id });
    }).catch(() => undefined);
  }
  void getStore().actions.reloadBots();
}

const removedListeners = new Set<(id: string) => void>();
/** Called with a computer's id when it is removed. */
export function onPeerRemoved(fn: (id: string) => void): void {
  removedListeners.add(fn);
}
/** A computer was removed (the shell's `removed` state). */
export function peerRemoved(id: string): void {
  for (const f of [...removedListeners]) f(id);
}

function put(st: PeerStatus) {
  if (st.state === "removed") {
    shellPeers.delete(st.id);
    fresh.delete(st.id);
    if (!st.inactive) peerRemoved(st.id);
  } else {
    shellPeers.set(st.id, st);
  }
  void sync(st);
  updatePeerSnapshot();
}

/** Re-read the shell's active list when the primary changes. Drop watch events from an older list snapshot. */
export async function refreshPeerMode(): Promise<void> {
  await modeKnown();
  const mode = serverMode();
  const next = mode.mode === "remote" ? `remote:${mode.host ?? ""}` : "local";
  if (scope === next) return;
  scope = next;
  shellPeers.clear();
  attached.clear();
  fresh.clear();
  directBridge.clear();
  updatePeerSnapshot();
  const touched = new Set<string>();
  watchUpdates = touched;
  const list = await getPeersHost().list().catch(() => []);
  if (watchUpdates !== touched) return;
  watchUpdates = undefined;
  for (const st of list) if (!touched.has(st.id)) put(st);
}

let watchUpdates: Set<string> | undefined;

async function watchPeers() {
  await modeKnown();
  const host = getPeersHost();
  directBridge.onDirectChange(() => {
    updatePeerSnapshot();
    listFreshDirect();
  });
  await host.watch((st) => {
    // The shell reserves this id namespace for remote mode. Old mode events may arrive before the gate updates.
    if (st.state !== "removed" && (st.id.startsWith("remote--") !== remoteOnly())) return;
    watchUpdates?.add(st.id);
    put(st);
  }).catch(() => undefined);
  await refreshPeerMode();
  // the bridge restarted (an app retry) or the UI reconnected: attach again what is up
  getStore().subscribe(() => {
    const conn = getStore().getState().conn;
    if (conn !== "open") attached.clear();
  });
  let last = getStore().getState().conn;
  getStore().subscribe(() => {
    const conn = getStore().getState().conn;
    if (!remoteOnly() && conn === "open" && last !== "open") for (const st of shellPeers.values()) void sync(st);
    last = conn;
  });
}

/** Start following the shell's links once, before the first remote bot listing. */
export function startPeers(): Promise<void> {
  return (started ??= watchPeers());
}

export const peerList = () => peers;

/** Every remote machine and its link state; re-renders on a change. */
export function usePeers(): PeerStatus[] {
  useEffect(() => {
    void startPeers();
  }, []);
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => peers,
    () => peers,
  );
}

/** One peer's link state by id. */
export function usePeer(id: string | undefined): PeerStatus | undefined {
  return usePeers().find((p) => p.id === id);
}

/** Settings' Remove: the shell drops the row and stops the link; the bridge lets its bots go. */
export async function removePeer(id: string): Promise<void> {
  await getPeersHost().remove(id);
}

export async function retryPeer(id: string): Promise<void> {
  await getPeersHost().retry(id);
}

/** e2e only (mock host): put a link in a state, as the shell would report it. */
export function mockPeerState(id: string, patch: Partial<PeerStatus>): void {
  const h = getPeersHost() as unknown as { set?: (id: string, p: Partial<PeerStatus>) => void };
  h.set?.(id, patch);
}
if (typeof window !== "undefined") (window as unknown as { __omherPeerState?: typeof mockPeerState }).__omherPeerState = mockPeerState;
