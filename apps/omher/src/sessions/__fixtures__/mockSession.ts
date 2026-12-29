import { MockHost, type MockCall } from "../host";
import { createSessions } from "../sessions";
import { createStore, type BridgeLike } from "../../state/store";

export const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

export function mockSession(
  g: Record<string, unknown>,
  bridge: () => BridgeLike,
  makeStorage = () => new Map<string, string>(),
) {
  const host = new MockHost(g);
  const store = createStore(bridge());
  const storage = makeStorage();
  (globalThis as { localStorage?: unknown }).localStorage = {
    getItem: (k: string) => storage.get(k) ?? null,
    setItem: (k: string, v: string) => void storage.set(k, v),
    removeItem: (k: string) => void storage.delete(k),
  };
  const ss = createSessions(host, () => store);
  const calls = () => (g.__omherSessionCalls as MockCall[] | undefined) ?? [];
  return { ss, store, calls, storage, g, host };
}
