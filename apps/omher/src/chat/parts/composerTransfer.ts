import { useState, useSyncExternalStore } from "react";
import { botHostKey, getStore } from "../../state/store";
import type { Chip } from "./Attach";

export type MainTransferKey = { bot: string; host: string } & ({ epoch: number } | { thread: string });

// Drafts and uploads can outlive their composer. File handles stay in this tab only.
const transfers = new Map<string, Transfer>();

/** Close after the Undo window. A late reply cannot put the old files back. */
export function releaseTerminalTransfers(id: string) {
  for (const item of transfers.values()) if (item.terminal === id) item.release();
}

function createTransfer(key: string, terminal?: string, owner?: MainTransferKey) {
  const retained = !!terminal || !!owner;
  let released = false;
  let unsubscribe: (() => void) | undefined;
  let snapshot = { chips: [] as Chip[], busy: false, error: null as string | null };
  const listeners = new Set<() => void>();
  const update = (patch: Partial<typeof snapshot>) => {
    snapshot = { ...snapshot, ...patch };
    for (const listener of listeners) listener();
  };
  const forget = () => {
    unsubscribe?.();
    unsubscribe = undefined;
    if (transfers.get(key) === transfer) transfers.delete(key);
  };
  const remember = () => {
    transfers.set(key, transfer);
    if (!owner || unsubscribe) return;
    const store = getStore();
    let bots = store.getState().bots;
    unsubscribe = store.subscribe(() => {
      const state = store.getState();
      if (state.bots !== bots) {
        bots = state.bots;
        const bot = bots.find((b) => b.name === owner.bot);
        if (!bot || botHostKey(bot) !== owner.host) transfer.release();
      }
    });
  };
  const dispose = () => {
    for (const chip of snapshot.chips) if (chip.url) URL.revokeObjectURL(chip.url);
    snapshot = { ...snapshot, chips: [] };
  };
  const transfer = {
    key,
    terminal,
    get released() { return released; },
    release() {
      released = true;
      forget();
      if (!snapshot.busy) dispose();
    },
    read: () => snapshot,
    subscribe(fn: () => void) {
      listeners.add(fn);
      if (!snapshot.busy && !retained) forget();
      return () => {
        listeners.delete(fn);
        if (!listeners.size && !snapshot.busy && !retained) dispose();
      };
    },
    pending: null as Chip[] | null,
    setChips(fn: (chips: Chip[]) => Chip[]) {
      if (released) return;
      const chips = fn(snapshot.chips);
      if (retained && chips.length) remember();
      if (!snapshot.busy && !chips.length) forget();
      update({ chips });
    },
    setError(error: string | null) { if (error !== snapshot.error) update({ error }); },
    start(chips: Chip[]) {
      transfer.pending = chips;
      remember();
      update({ busy: true, error: null });
    },
    finish() {
      transfer.pending = null;
      if (released) dispose();
      if ((!retained && listeners.size) || !snapshot.chips.length) forget();
      update({ busy: false });
    },
  };
  return transfer;
}

type Transfer = ReturnType<typeof createTransfer>;
export function useTransfer(target: string | MainTransferKey, terminal?: string) {
  const key = typeof target === "string" ? target : JSON.stringify(target);
  const acquire = () => transfers.get(key) ?? createTransfer(key, terminal, typeof target === "string" ? undefined : target);
  const [item, setItem] = useState(acquire);
  // The owner can disappear and return under the same name within one render batch.
  if (item.key !== key || item.terminal !== terminal || item.released) setItem(acquire);
  const { chips, busy, error } = useSyncExternalStore(item.subscribe, item.read, item.read);
  return { item, chips, sending: busy, err: error, setChips: item.setChips, setErr: item.setError };
}
