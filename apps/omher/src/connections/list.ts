// Settings › Connections: what the sources said, as one list of services. A service several bots use is one row, and a
// row that needs the person is under "Needs attention" only.
import type { AccountCli, AccountGroup, ConnectionsAnswer, ConnectionSource } from "../lib/protocol";
import type { LoginStatus } from "../settings/accounts/native";
import { t, type Key } from "../i18n";
import { titleOf } from "../apps/tiers";
import { apiProviderName } from "../sidebar/usageFormat";
import { platformName } from "../platforms/platforms";
import type { CliStatus, GhAccounts } from "../tasks/types";
import { searchKey } from "../lib/textMatch";
import { decide, NEEDS, worst, type Fact, type Verdict } from "./status";

export const SOURCES: readonly ConnectionSource[] = ["messengers", "apps", "models", "plugins", "managers"];
export type GroupId = ConnectionSource | "code";

/** One source of one bot: `rows` stay from the last read that gave any, so a failed one still names its services. */
export interface Read {
  busy: boolean;
  answer: ConnectionsAnswer | null;
  /** The last answer that could say, kept while a later one could not. */
  last: ConnectionsAnswer | null;
}
/** gh and glab on this computer. */
export interface CodeRead<T> {
  busy: boolean;
  /** When it was asked (seconds), 0 before the first answer. */
  at: number;
  value: T | null;
}
export interface Reads {
  bots: Record<string, Read>;
  github: CodeRead<GhAccounts>;
  gitlab: CodeRead<CliStatus>;
}
export const readKey = (bot: string, source: ConnectionSource) => `${bot}/${source}`;

export interface Entry {
  /** The bot that uses it; "" for this computer's own (gh, glab). */
  bot: string;
  fact: Fact;
  verdict: Verdict;
  /** Seconds; 0 when nothing was read. */
  at: number;
}
export interface Service {
  key: string;
  group: GroupId;
  id: string;
  name: string;
  /** The account behind it when that is no secret (a GitHub login). */
  account: string;
  verdict: Verdict;
  entries: Entry[];
  at: number;
}

const KIND = { messengers: "messenger", apps: "app", models: "model", plugins: "plugin", managers: "manager" } as const;
export const GROUP: Record<GroupId, Key> = {
  messengers: "cn.g.messengers",
  apps: "cn.g.apps",
  models: "cn.g.models",
  code: "cn.g.code",
  managers: "cn.g.managers",
  plugins: "cn.g.plugins",
};
/** What one service of the group is, on a row that stands outside its group. */
export const KIND_WORD: Record<GroupId, Key> = {
  messengers: "cn.k.messengers",
  apps: "cn.k.apps",
  models: "cn.k.models",
  code: "cn.k.code",
  managers: "cn.k.managers",
  plugins: "cn.k.plugins",
};
/** The row of a source that could not say and names no service. */
const UNREAD_ROW: Record<ConnectionSource, Key> = {
  messengers: "cn.u.messengers",
  apps: "cn.u.apps",
  models: "cn.u.models",
  managers: "cn.u.managers",
  plugins: "cn.u.plugins",
};
const ORDER: readonly GroupId[] = ["messengers", "apps", "models", "code", "managers", "plugins"];

const nameOf = (source: ConnectionSource, row: { id: string; name?: string }): string =>
  source === "messengers"
    ? platformName(row.id)
    : source === "apps"
      ? titleOf(row.id)
      : source === "models"
        ? apiProviderName(row.id)
        : row.name || row.id;

export function services(reads: Reads, bots: readonly string[], nowMs = Date.now()): Service[] {
  const by = new Map<string, Omit<Service, "verdict" | "at">>();
  const add = (group: GroupId, id: string, name: string, bot: string, fact: Fact, at: number, account = "") => {
    const key = `${group}:${id}`;
    const one = by.get(key) ?? { key, group, id, name, account, entries: [] };
    one.entries.push({ bot, fact, verdict: decide(fact, nowMs), at });
    by.set(key, one);
  };
  for (const bot of bots) {
    for (const source of SOURCES) {
      const read = reads.bots[readKey(bot, source)];
      const a = read?.answer;
      if (!a) continue;
      const kept = a.why && !a.rows.length && read.last ? read.last : null;
      for (const row of (kept ?? a).rows) {
        const fact = kept ? { kind: "unread" as const, why: a.why } : ({ kind: KIND[source], ...row } as Fact);
        add(source, row.id, nameOf(source, row), bot, fact, a.checked_at);
      }
      // it could not say and names nothing: one line for the source itself, shared by the bots
      if (a.why && !kept?.rows.length) add(source, "", t(UNREAD_ROW[source]), bot, { kind: "unread", why: a.why }, a.checked_at);
    }
  }
  const { github, gitlab } = reads;
  if (github.at && (!github.value || github.value.installed)) {
    const accounts = github.value?.accounts ?? [];
    for (const a of accounts) {
      const name = a.host === "github.com" ? "GitHub" : `GitHub (${a.host})`;
      add("code", `github:${a.login}@${a.host}`, name, "", { kind: "github", login: a.login, host: a.host, state: a.state, why: a.why }, github.at, a.login);
    }
    if (!accounts.length) {
      add("code", "github", "GitHub", "", github.value && github.value.read !== false ? { kind: "github", login: "", host: "", state: "" } : { kind: "unread", why: "failed" }, github.at);
    }
  }
  if (gitlab.at && (!gitlab.value || gitlab.value.installed)) {
    add("code", "gitlab", "GitLab", "", gitlab.value ? { kind: "gitlab", signed_in: gitlab.value.signed_in } : { kind: "unread", why: "failed" }, gitlab.at);
  }
  return [...by.values()]
    .map((s) => ({ ...s, verdict: worst(s.entries.map((e) => e.verdict)), at: Math.min(...s.entries.map((e) => e.at)) }))
    .sort((a, b) => Number(!a.id) - Number(!b.id) || a.name.localeCompare(b.name));
}

export interface Group {
  id: "needs" | GroupId | "off";
  title: Key;
  rows: Service[];
}

/** The list in the order it is read: what needs the person, then each kind, then what is turned off. Each service is in
 *  exactly one of them. */
export function groups(all: readonly Service[]): Group[] {
  const needs = all.filter((s) => NEEDS.has(s.verdict.state));
  const off = all.filter((s) => s.verdict.state === "off");
  const rest = all.filter((s) => !needs.includes(s) && !off.includes(s));
  const out: Group[] = [
    { id: "needs", title: "cn.g.needs", rows: needs },
    ...ORDER.map((id): Group => ({ id, title: GROUP[id], rows: rest.filter((s) => s.group === id) })),
    { id: "off", title: "cn.g.off", rows: off },
  ];
  return out.filter((g) => g.rows.length > 0);
}

export const STATE: Record<Verdict["state"], Key> = {
  connected: "cn.s.connected",
  signin: "cn.s.signin",
  expired: "cn.s.expired",
  error: "cn.s.error",
  unchecked: "cn.s.unchecked",
  locked: "cn.s.locked",
  unlocked: "cn.s.unlocked",
  off: "cn.s.off",
};
export const stateText = (v: Verdict): string => t(v.word ?? STATE[v.state]);

/** How Settings › Accounts holds the login new sessions of `cli` start with: its statuses are kept per account. */
export function activeLogin(cli: AccountCli, groups: readonly AccountGroup[] | null, status: Record<string, LoginStatus | null>): LoginStatus | null | undefined {
  const active = groups?.find((g) => g.cli === cli)?.active;
  return active ? status[`${cli}:${active}`] : undefined;
}

/** Search: every word somewhere in the name, account, bots, kind or state. */
export function found(s: Service, q: string, botName: (bot: string) => string): boolean {
  const text = searchKey([s.name, s.id, s.account, t(GROUP[s.group]), stateText(s.verdict), ...s.entries.map((e) => botName(e.bot))].join(" "));
  return searchKey(q).split(/\s+/).every((w) => text.includes(w));
}
