// Shared copy of the Accounts data for the page and the auto-switch watcher: accounts.list from the bridge,
// plus what the desktop app knows (which CLIs are on this computer, each CLI's own login status). The watcher
// re-reads every minute (and on `accounts.update`); when a CLI's in-use account reaches its switch threshold (or is
// limited) and auto-switch is on, the next signed-in account with room becomes the one new sessions use, with one
// quiet line in the bot chat; when none has room, that is said once per episode instead. Codex switches at most once
// every CODEX_SWITCH_EVERY_S, also across a reload. Running sessions are never touched.
import { useEffect, useSyncExternalStore } from "react";
import type { AccountCli, AccountGroup } from "../../lib/protocol";
import { getStore, notifyEnabled, useStore } from "../../state/store";
import { showNote } from "../../lib/notify";
import { t } from "../../i18n";
import { clock, limitName } from "../../sidebar/usageFormat";
import { accountHost, type LoginStatus } from "./native";
import { getSessions } from "../../sessions/sessions";
import {
  accountName,
  autoSwitchOn,
  isCpa,
  lapseNotices,
  lastSwitchAt,
  modelsInUse,
  noRoomNote,
  pruneSeen,
  resetFirstOn,
  roomEpisode,
  setLastSwitch,
  switchAt,
  switchCheck,
  switchHeld,
  switchNote,
  CLI_NAME,
  type RoomEpisodes,
} from "./rules";

const REFRESH_MS = 60_000;
const ASKS_STATUS: AccountCli[] = ["claude", "codex"];

type Snap = {
  groups: AccountGroup[] | null;
  error: string | null;
  /** cli -> on this computer (desktop app), null when unknown. */
  onComputer: Partial<Record<AccountCli, boolean>> | null;
  /** `${cli}:${account}` -> the CLI's own status, null when it gave none or is not asked; absent while it is asked. */
  status: Record<string, LoginStatus | null>;
  /** cli -> the CLI's version token, for the CLIs that have a fixed `--version` and printed one. */
  versions: Partial<Record<AccountCli, string>>;
  note: { cli: string; text: string; at: number } | null;
};
let snap: Snap = { groups: null, error: null, onComputer: null, status: {}, versions: {}, note: null };
const fns = new Set<() => void>();
const set = (next: Partial<Snap>) => {
  snap = { ...snap, ...next };
  for (const f of [...fns]) f();
};
let inflight: Promise<void> | null = null;
let next: Promise<void> | null = null;
/** The waiting read was asked for only by the auto-switch's own events. */
let nextReadsOnly = false;
/** The read that runs has switched an account by itself. */
let moved = false;
/** The `accounts.update` events still to come from the auto-switch's own switches. */
let echoes = 0;
let logins: Promise<void> | null = null;
let loginsNext: Promise<void> | null = null;

const errText = (e: unknown) => (typeof e === "object" && e && "message" in e ? String((e as { message: unknown }).message) : String(e));

async function readStatuses(groups: AccountGroup[], here: AccountGroup[]): Promise<Snap["status"]> {
  const host = accountHost();
  const out: Snap["status"] = {};
  const asks: Promise<void>[] = [];
  for (const g of groups) {
    for (const a of g.accounts) {
      out[`${g.cli}:${a.id}`] = null;
      if (!here.includes(g) || !ASKS_STATUS.includes(g.cli) || isCpa(a)) continue; // CLIProxyAPI's: no folder, no CLI to ask
      asks.push(
        host.status(g.cli, a.id).then(
          (st) => {
            if (st) out[`${g.cli}:${a.id}`] = st;
          },
          () => {},
        ),
      );
    }
  }
  await Promise.all(asks);
  return out;
}

let statusAsk = 0;

/** Asks each CLI for its logins; of asks that overlap the latest wins, as it may have seen a sign-in the others missed. */
async function loadStatuses(groups: AccountGroup[], here: AccountGroup[]): Promise<void> {
  const n = ++statusAsk;
  const status = await readStatuses(groups, here);
  if (n === statusAsk) set({ status });
}

/** The logins alone, for a page that shows them: omher cannot see a sign-in made in a terminal. No auto-switch. One read
 *  runs and at most one waits, however often it is asked. */
export function reloadLogins(): Promise<void> {
  if (logins)
    return (loginsNext ??= logins.then(() => {
      loginsNext = null;
      return reloadLogins();
    }));
  const { groups, onComputer } = snap;
  if (!groups) return Promise.resolve();
  logins = loadStatuses(groups, groups.filter((g) => onComputer?.[g.cli] ?? g.installed)).finally(() => {
    logins = null;
  });
  return logins;
}

async function readVersions(groups: AccountGroup[]): Promise<Partial<Record<AccountCli, string>>> {
  const host = accountHost();
  const out: Partial<Record<AccountCli, string>> = { ...snap.versions };
  await Promise.all(
    groups
      .filter((g) => ASKS_STATUS.includes(g.cli) && !out[g.cli])
      .map((g) =>
        Promise.resolve()
          .then(() => host.version(g.cli))
          .then(
          (v) => {
            if (v) out[g.cli] = v;
          },
          () => {},
        ),
      ),
  );
  return out;
}

const switching = new Set<AccountCli>();

export async function chooseForNewSessions(group: AccountGroup, id: string): Promise<void> {
  const { cli, active } = group;
  const current = snap.groups?.find((g) => g.cli === cli);
  const target = current?.accounts.find((a) => a.id === id && !isCpa(a) && a.state !== "login");
  if (switching.has(cli) || !target || !current || current.active !== active) throw new Error(t("acc.changed"));
  switching.add(cli);
  try {
    await getStore().actions.setActiveAccount(cli, id);
    if (snap.groups) {
      set({
        groups: snap.groups.map((g) =>
          g.cli !== cli
            ? g
            : {
                ...g,
                active: id,
                accounts: g.accounts.map((a) =>
                  a.state === "active" || a.state === "ready" ? { ...a, state: a.id === id ? "active" : "ready" } : a,
                ),
              },
        ),
      });
    }
  } finally {
    switching.delete(cli);
    void reloadAccounts();
  }
}

/** Asked while a read runs, it reads once more after it: that one may have asked the CLIs before a sign-in ended.
 *  `readsOnly`: no auto-switch. The read after one that switched never switches, or one limit could move twice at once. */
export function reloadAccounts(readsOnly = false): Promise<void> {
  if (inflight) {
    nextReadsOnly = next ? nextReadsOnly && readsOnly : readsOnly;
    return (next ??= inflight.then(() => {
      next = null;
      return reloadAccounts(nextReadsOnly || moved);
    }));
  }
  moved = false;
  inflight = (async () => {
    try {
      const [r, onComputer] = await Promise.all([getStore().actions.accounts(), accountHost().clis().catch(() => null)]);
      set({ groups: r.groups, error: null, onComputer });
      const here = r.groups.filter((g) => onComputer?.[g.cli] ?? g.installed);
      await loadStatuses(r.groups, here);
      set({ versions: await readVersions(here) });
      if (!readsOnly) await autoSwitch(r.groups);
      await lapseNotice(r.groups);
    } catch (e) {
      set({ error: errText(e) });
    } finally {
      inflight = null;
    }
  })();
  return inflight;
}

const ROOM_KEY = "omher.roomnoted";

function loadEpisodes(): RoomEpisodes {
  try {
    const v = JSON.parse(localStorage.getItem(ROOM_KEY) ?? "{}");
    return v && typeof v === "object" && !Array.isArray(v) ? (v as RoomEpisodes) : {};
  } catch {
    return {};
  }
}

async function autoSwitch(groups: AccountGroup[]): Promise<void> {
  const now = Date.now() / 1000;
  // the models the person's running sessions use: a model's own weekly limit counts only for its account's sessions
  const list = getSessions().getState().list;
  let episodes = loadEpisodes();
  for (const g of groups) {
    if (!autoSwitchOn(g.cli) || switchHeld(g.cli, lastSwitchAt(g.cli, now), now)) continue;
    const move = switchCheck(g.accounts, {}, g.active, { resetFirst: resetFirstOn(g.cli), now, threshold: switchAt(g.cli), models: modelsInUse(list, g.cli) });
    // once per account and episode: from the check that found no room until one has room or the account in use changes
    const room = roomEpisode(episodes, g.cli, g.accounts, move);
    episodes = room.next;
    if (!move) continue;
    if (move.to === null) {
      if (room.tell) tell(g.cli, noRoomNote(g, move.from, now, move.at));
      continue;
    }
    const text = switchNote(g, move.from, move.to, now, move.soonest, move.at);
    echoes++;
    try {
      await getStore().actions.setActiveAccount(g.cli, g.accounts[move.to].id);
    } catch {
      echoes--;
      continue;
    }
    moved = true;
    setLastSwitch(g.cli, now);
    tell(g.cli, text);
  }
  try {
    localStorage.setItem(ROOM_KEY, JSON.stringify(episodes));
  } catch {
    /* no storage */
  }
}

/** The auto-switch's one quiet line in the bot chat, and the toast on Settings › Accounts. */
function tell(cli: AccountCli, text: string): void {
  getStore().actions.systemNote(text);
  set({ note: { cli, text, at: Date.now() } });
}

const SEEN_KEY = "omher.lapsenoted";

function loadSeen(key = SEEN_KEY): string[] {
  try {
    const v = JSON.parse(localStorage.getItem(key) ?? "[]");
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

function saveSeen(key: string, seen: string[], now: number): void {
  try {
    localStorage.setItem(key, JSON.stringify(pruneSeen(seen, now)));
  } catch {
    /* no storage */
  }
}

/** One system notification per account and reset time when a window that is about to reset has barely been used.
 *  The pairs told are kept on this computer, so a reload or a restart does not tell the same one twice. */
async function lapseNotice(groups: AccountGroup[]): Promise<void> {
  const now = Date.now() / 1000;
  const seen = loadSeen();
  const told = new Set(seen);
  for (const g of groups) {
    for (const n of lapseNotices(g.cli, g.accounts, now, told)) {
      if (!notifyEnabled()) continue; // not shown, so not told: turning notices on before the reset still tells once
      told.add(n.key);
      seen.push(n.key);
      const name = limitName(g.accounts[n.index].usage?.windows.find((w) => w.resets_at === n.resets_at)?.label ?? "");
      void showNote({
        title: t("acc.lapseTitle", { cli: CLI_NAME[g.cli], name: accountName(g.accounts[n.index], n.index) }),
        body: t("acc.lapseBody", { pct: Math.round(n.percent), name, when: clock(n.resets_at, now) }),
        bot: "",
        tag: n.key,
      });
    }
  }
  saveSeen(SEEN_KEY, seen, now);
}

/** The accounts as last read (null before the first read); SESSIONS notes which one a new session runs as. */
export const accountStatuses = (): Snap["status"] => snap.status;
export const accountGroups = (): AccountGroup[] | null => snap.groups;

export function useAccounts(): Snap {
  return useSyncExternalStore(
    (f) => {
      fns.add(f);
      return () => fns.delete(f);
    },
    () => snap,
    () => snap,
  );
}

/** The bridge says the accounts changed. What the auto-switch itself changed is read, and switches nothing more. */
export function accountsChanged(): Promise<void> {
  const own = echoes > 0;
  if (own) echoes--;
  return reloadAccounts(own);
}

/** Mounted once in the sidebar: keeps the copy fresh and runs the auto-switch. Renders nothing. */
export function AccountsWatcher() {
  const conn = useStore().conn;
  useEffect(() => {
    if (conn !== "open") return;
    echoes = 0; // an event the last link lost does not come any more
    void reloadAccounts();
    const h = setInterval(() => void reloadAccounts(), REFRESH_MS);
    const off = getStore().actions.onBridgeEvent((ev) => {
      if (ev.event === "accounts.update") void accountsChanged();
    });
    return () => {
      clearInterval(h);
      off();
    };
  }, [conn]);
  return null;
}
