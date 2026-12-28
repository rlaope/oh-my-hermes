// The reads behind Settings › Connections. Every source of every bot is asked by itself and at once, so one that fails
// or hangs holds back its own rows only; what was read stays, with its time, while a new read runs and when the page is
// opened again. Reading starts with the page and with Check again, never by itself.
import { useEffect, useRef, useSyncExternalStore } from "react";
import type { ConnectionsAnswer, ConnectionSource } from "../lib/protocol";
import { BridgeClient } from "../lib/bridge";
import { reloadLogins } from "../settings/accounts/useAccounts";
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

/** The latest ask of each source: an earlier one that ends later is dropped. */
const asked = new Map<string, number>();
const ask = (key: string): number => {
  const n = (asked.get(key) ?? 0) + 1;
  asked.set(key, n);
  return n;
};

async function readBot(link: Promise<BridgeClient>, bot: string, source: ConnectionSource, fresh: boolean): Promise<void> {
  const key = readKey(bot, source);
  const n = ask(key);
  const answer = await link
    .then((b) => b.request("connections.status", { bot, source, ...(fresh ? { fresh: true } : {}) }))
    .catch(() => ({ bot, source, why: "failed", checked_at: seconds(), rows: [] }) as ConnectionsAnswer);
  if (asked.get(key) !== n) return;
  const last = answer.why && !answer.rows.length ? (snap.bots[key]?.last ?? null) : answer;
  put({ bots: { ...snap.bots, [key]: { busy: false, answer, last } } });
}

/** All the asks of one check go over one connection (a browser opens sockets one after another), each answered alone. */
async function readBots(bots: readonly string[], fresh: boolean, again: boolean, sources = SOURCES): Promise<void> {
  const running = (a: { bot: string; source: ConnectionSource }) => !!snap.bots[readKey(a.bot, a.source)]?.busy;
  const read = (a: { bot: string; source: ConnectionSource }) => !!snap.bots[readKey(a.bot, a.source)]?.answer;
  const asks = bots.flatMap((bot) => sources.map((source) => ({ bot, source }))).filter((a) => again || !running(a))
    // models: Hermes may borrow a sign-in from the keychain, which leaves no file the bridge could see change
    .map((a) => ({ ...a, fresh: fresh || running(a) || (again && a.source === "models" && read(a)) }));
  if (!asks.length) return;
  const busy = asks.map(({ bot, source }) => {
    const key = readKey(bot, source);
    return [key, { ...(snap.bots[key] ?? { answer: null, last: null }), busy: true }] as const;
  });
  put({ bots: { ...snap.bots, ...Object.fromEntries(busy) } });
  const client = new BridgeClient();
  const link = client.connect().then(() => client);
  await Promise.all(asks.map((a) => readBot(link, a.bot, a.source, a.fresh)));
  client.close();
}

async function readCode<K extends "github" | "gitlab">(what: K, read: () => Promise<Reads[K]["value"]>): Promise<void> {
  const n = ask(what);
  put({ [what]: { ...snap[what], busy: true } } as Partial<Reads>);
  const value = await read().catch(() => null);
  if (asked.get(what) !== n) return;
  put({ [what]: { busy: false, at: seconds(), value } as CodeRead<unknown> } as Partial<Reads>);
}

/** `back`: the page is opened again, perhaps from the page where the person just signed in. A read still running from
 *  before is asked again, and gh, glab, the models and the coding agents' logins are asked anew: omher cannot see every sign-in made in a
 *  terminal. */
export function readConnections(bots: readonly string[], fresh: boolean, back = false): void {
  void readBots(bots, fresh, fresh || back);
  if (fresh || back) void reloadLogins();
  const anew = fresh || (back && snap.github.at > 0);
  void readCode("github", async () => taskHost().ghAccounts(anew));
  void readCode("gitlab", async () => taskHost().status("gitlab", anew));
}

/** A password manager of `bot` was turned on or off, unlocked or locked: its rows are read again, nothing else is. */
export const rereadManagers = (bot: string) => readBots([bot], true, true, ["managers"]);

/** A model key of `bot` was saved or removed. */
export const rereadModels = (bot: string) => void readBots([bot], true, true, ["models"]);

/** An app of `bot` was added or got a key. */
export const rereadApps = (bot: string) => void readBots([bot], true, true, ["apps"]);

export function useConnections(bots: readonly string[]): Reads {
  const names = bots.join("\n");
  const opened = useRef(false);
  useEffect(() => {
    readConnections(names ? names.split("\n") : [], false, !opened.current);
    opened.current = true;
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
