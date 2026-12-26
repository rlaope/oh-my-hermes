// The reads behind Settings › Connections. Every source of every bot is asked by itself and at once, so one that fails
// or hangs holds back its own rows only; what was read stays, with its time, while a new read runs and when the page is
// opened again. Reading starts with the page and with Check again, never by itself.
import { useEffect, useSyncExternalStore } from "react";
import type { ConnectionsAnswer, ConnectionSource } from "../lib/protocol";
import { BridgeClient } from "../lib/bridge";
import { taskHost } from "../tasks/host";
import { readKey, SOURCES, type CodeRead, type Reads } from "./list";

const none = { busy: false, at: 0, value: null };
let snap: Reads = { bots: {}, github: none, gitlab: none };
const fns = new Set<() => void>();
const put = (next: Partial<Reads>) => {
  snap = { ...snap, ...next };
  for (const f of fns) f();
};
const seconds = () => Math.floor(Date.now() / 1000);

async function readBot(link: Promise<BridgeClient>, bot: string, source: ConnectionSource, fresh: boolean): Promise<void> {
  const key = readKey(bot, source);
  const answer = await link
    .then((b) => b.request("connections.status", { bot, source, ...(fresh ? { fresh: true } : {}) }))
    .catch(() => ({ bot, source, why: "failed", checked_at: seconds(), rows: [] }) as ConnectionsAnswer);
  const last = answer.why && !answer.rows.length ? (snap.bots[key]?.last ?? null) : answer;
  put({ bots: { ...snap.bots, [key]: { busy: false, answer, last } } });
}

/** All the asks of one check go over one connection (a browser opens sockets one after another), each answered alone. */
async function readBots(bots: readonly string[], fresh: boolean): Promise<void> {
  const asks = bots.flatMap((bot) => SOURCES.map((source) => ({ bot, source }))).filter((a) => !snap.bots[readKey(a.bot, a.source)]?.busy);
  if (!asks.length) return;
  const busy = asks.map(({ bot, source }) => {
    const key = readKey(bot, source);
    return [key, { ...(snap.bots[key] ?? { answer: null, last: null }), busy: true }] as const;
  });
  put({ bots: { ...snap.bots, ...Object.fromEntries(busy) } });
  const client = new BridgeClient();
  const link = client.connect().then(() => client);
  await Promise.all(asks.map((a) => readBot(link, a.bot, a.source, fresh)));
  client.close();
}

async function readCode<K extends "github" | "gitlab">(what: K, ask: () => Promise<Reads[K]["value"]>): Promise<void> {
  if (snap[what].busy) return;
  put({ [what]: { ...snap[what], busy: true } } as Partial<Reads>);
  const value = await ask().catch(() => null);
  put({ [what]: { busy: false, at: seconds(), value } as CodeRead<unknown> } as Partial<Reads>);
}

export function readConnections(bots: readonly string[], fresh: boolean): void {
  void readBots(bots, fresh);
  void readCode("github", async () => taskHost().ghAccounts(fresh));
  void readCode("gitlab", async () => taskHost().status("gitlab", fresh));
}

export function useConnections(bots: readonly string[]): Reads {
  const names = bots.join("\n");
  useEffect(() => {
    readConnections(names ? names.split("\n") : [], false);
  }, [names]);
  return useSyncExternalStore(
    (f) => {
      fns.add(f);
      return () => fns.delete(f);
    },
    () => snap,
    () => snap,
  );
}
