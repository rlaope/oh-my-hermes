import { useSyncExternalStore } from "react";

/** For stores that read the same snapshot on the client and server. Keep the
 *  subscribe callback local to each render, as for an inline subscription. */
export function useListenerSnapshot<T>(listeners: Set<() => void>, read: () => T): T {
  return useSyncExternalStore(
    (notify) => {
      listeners.add(notify);
      return () => listeners.delete(notify);
    },
    read,
    read,
  );
}
