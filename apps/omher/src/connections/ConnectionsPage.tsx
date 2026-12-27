// Settings › Connections (BOUNDARY rule 122): every service the bots and this computer are connected to, with one state
// each, decided in status.ts. This list only reads. A service opens its own view: the state and why, the bots that use it, when
// it was read, and the way to the page that connects it.
import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import type { Bot } from "../lib/protocol";
import { locale, t } from "../i18n";
import { useStore } from "../state/store";
import { ago } from "../tasks/TasksPage";
import { markOf } from "../apps/tiers";
import { BrandIcon } from "../ui/brandIcons";
import { ModelIcon, PlugIcon, SourceIcon, MARKED } from "../ui";
import { isOauthProvider } from "../settings/accounts/pool";
import { useAccounts } from "../settings/accounts/useAccounts";
import { activeLogin, found, groups, KIND_WORD, services, SOURCES, stateText, readKey, type Reads, type Service } from "./list";
import { decide, type Verdict } from "./status";
import { readConnections, useConnections } from "./useConnections";
import { late, useLate } from "./vault/late";
import { KeysView } from "./keys/KeysView";
import { VaultView } from "./vault/VaultView";
import { matchesSearch } from "../lib/textMatch";
import "./connections.css";

const ALL = "";
const fullTime = (at: number) => new Date(at * 1000).toLocaleString(locale(), { dateStyle: "long", timeStyle: "short" });

/** "3m ago" to look at; the full date and time to hear and on hover. */
function Ago({ at }: { at: number }) {
  if (!at) return null;
  const full = fullTime(at);
  const short = Date.now() / 1000 - at < 60 ? t("time.nowShort") : t("home.ago", { t: ago(at) });
  return (
    <time dateTime={new Date(at * 1000).toISOString()} title={full}>
      <span aria-hidden="true">{short}</span>
      <span className="vh">{t("cn.checkedAt", { at: full })}</span>
    </time>
  );
}

export const whyText = (v: Verdict): string => t(v.why, v.vars);

/** "The limit is used up. It resets at Dec 27, 14:20." beside a state that stays what it is. */
export function limitText(v: Verdict): string {
  if (!v.limit) return "";
  if (!v.limit.until) return t("cn.limit");
  const at = new Date(v.limit.until * 1000).toLocaleString(locale(), { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  return t("cn.limitUntil", { at });
}

function Mark({ s }: { s: Service }) {
  if (s.group === "messengers" && (MARKED as readonly string[]).includes(s.id)) return <SourceIcon source={s.id} size={16} />;
  if (s.group === "models" && s.id) return <ModelIcon provider={s.id} size={16} />;
  if (s.group === "plugins") return <PlugIcon />;
  if (s.group === "managers")
    return (
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
        <rect x="5" y="11" width="14" height="9" rx="2" />
        <path d="M8 11V8a4 4 0 0 1 8 0v3" />
      </svg>
    );
  const service = s.group === "code" ? s.id.split(":")[0] : s.group === "apps" ? markOf(s.id) : "";
  return <BrandIcon service={service || "web"} size={16} />;
}

function State({ v }: { v: Verdict }) {
  return (
    <span className="svc-state" data-state={v.state}>
      <i aria-hidden="true" />
      {stateText(v)}
    </span>
  );
}

/** One row. `users` is the account, else the bots that use it. */
function ServiceRow({ s, users, onOpen }: { s: Service; users: string; onOpen: () => void }) {
  const same = s.entries.filter((e) => e.verdict.state === s.verdict.state).length;
  return (
    <button type="button" className="svc-row" onClick={onOpen} data-service={s.key} data-testid="cn-row">
      <span className="svc-ic" aria-hidden="true">
        <Mark s={s} />
      </span>
      <span className="svc-name">
        <b>{s.name}</b>
        <span>{users}</span>
      </span>
      <span className="svc-right">
        <State v={s.verdict} />
        <span className="svc-at">
          {[same < s.entries.length ? t("cn.some", { n: same, total: s.entries.length }) : "", s.verdict.limit ? t("cn.limitShort") : ""]
            .filter(Boolean)
            .map((x) => `${x} · `)}
          <Ago at={s.at} />
        </span>
      </span>
    </button>
  );
}

/** The list for what was read so far. Pure, so every state of it can be drawn in a test. */
export function ServiceList({
  all,
  q,
  busy,
  botName,
  onOpen,
}: {
  all: Service[];
  q: string;
  busy: boolean;
  botName: (bot: string) => string;
  onOpen: (key: string) => void;
}) {
  const shown = q.trim() ? all.filter((s) => found(s, q, botName)) : all;
  const users = (s: Service) => {
    if (s.account) return s.account;
    const names = s.entries.filter((e) => e.bot).map((e) => botName(e.bot));
    if (!names.length) return t("cn.thisComputer");
    return names.length > 2 ? t("cn.andMore", { name: names[0], n: names.length - 1 }) : names.join(", ");
  };
  if (!all.length) {
    return busy ? (
      <div className="st-grp" role="status" aria-label={t("cn.checking")} data-testid="cn-loading">
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="svc-ghost" aria-hidden="true">
            <i />
            <i />
          </div>
        ))}
      </div>
    ) : (
      <p className="st-grp svc-none" data-testid="cn-empty">
        {t("cn.empty")}
      </p>
    );
  }
  if (!shown.length) {
    return (
      <p className="st-grp svc-none" data-testid="cn-no-match">
        {t("cn.noMatch", { q: q.trim() })}
      </p>
    );
  }
  return (
    <>
      {groups(shown).map((g) => {
        const rows = (
          <div className="st-grp">
            {g.rows.map((s) => (
              <ServiceRow key={s.key} s={s} users={(g.id === "needs" || g.id === "off") && s.id ? `${t(KIND_WORD[s.group])} · ${users(s)}` : users(s)} onOpen={() => onOpen(s.key)} />
            ))}
          </div>
        );
        // what is turned off asks for nothing: folded, unless a search is looking for it
        return g.id === "off" && !q.trim() ? (
          <details key={g.id} className="svc-off" data-testid="cn-g-off">
            <summary className="st-gh">{`${t(g.title)} ${g.rows.length}`}</summary>
            {rows}
          </details>
        ) : (
          <section key={g.id} aria-label={t(g.title)} data-testid={`cn-g-${g.id}`}>
            <h3 className="st-gh">{t(g.title)}</h3>
            {rows}
            {g.id === "managers" && g.rows.some((s) => s.verdict.state === "locked") && <p className="st-note svc-note">{t("cn.managerNote")}</p>}
          </section>
        );
      })}
    </>
  );
}

/** One service: its state and why, each bot that uses it, when it was read, and where it is connected. */
export function ServiceView({ s, botName, link, busy, onAgain, onBack }: {
  s: Service;
  botName: (bot: string) => string;
  link: ReactNode;
  busy: boolean;
  onAgain: () => void;
  onBack: () => void;
}) {
  return (
    <div data-testid="cn-detail">
      <div className="svc-dhead">
        <button type="button" className="st-btn" onClick={onBack} autoFocus data-testid="cn-back">
          {t("cn.back")}
        </button>
        <button type="button" className="st-btn" aria-disabled={busy} onClick={onAgain} data-testid="cn-again">
          {busy ? t("cn.checking") : t("cn.again")}
        </button>
      </div>
      <div className="svc-title">
        <span className="svc-ic" aria-hidden="true">
          <Mark s={s} />
        </span>
        <h2>{s.name}</h2>
        {s.account && <span>{s.account}</span>}
      </div>
      <div className="st-grp">
        {s.entries.map((e) => (
          <div key={e.bot} className="svc-entry" data-testid="cn-entry">
            <div className="svc-entry-h">
              <b>{e.bot ? botName(e.bot) : t("cn.thisComputer")}</b>
              <State v={e.verdict} />
            </div>
            <p>{whyText(e.verdict)}</p>
            {e.verdict.limit && <p>{limitText(e.verdict)}</p>}
            {e.verdict.optional && <p>{[t("cn.optional"), ...e.verdict.optional].join(" · ")}</p>}
            <p className="svc-when">
              {t("cn.checkedAt", { at: fullTime(e.at) })}
            </p>
          </div>
        ))}
      </div>
      {link && <div className="svc-link">{link}</div>}
    </div>
  );
}

const anyBusy = (r: Reads, bots: readonly string[]) =>
  r.github.busy || r.gitlab.busy || bots.some((b) => SOURCES.some((src) => r.bots[readKey(b, src)]?.busy));

export function ConnectionsPage() {
  const s = useStore();
  // a bot on another computer (`<peer>:<name>`) is that computer's to read
  const local = useMemo(() => s.bots.filter((b: Bot) => !b.name.includes(":")), [s.bots]);
  const [bot, setBot] = useState(ALL);
  const names = local.map((b) => b.name).filter((n) => bot === ALL || n === bot);
  const reads = useConnections(names);
  const accounts = useAccounts();
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [vault, setVault] = useState<string | null>(null); // the bot whose site logins are open
  const [keys, setKeys] = useState<string | null>(null); // the bot whose model keys are open
  const { show } = useLate();
  useEffect(() => {
    if (!show) return;
    setVault(show.about ? null : show.bot);
    setKeys(show.about ? show.bot : null);
    late.show(null);
  }, [show]);
  const field = useRef<HTMLInputElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const back = useRef<string | null>(null);
  const botName = (name: string) => local.find((b) => b.name === name)?.display_name ?? name;
  const all = services(reads, names);
  const busy = anyBusy(reads, names);
  const vaults = names.filter((n) => matchesSearch(q, t("vl.logins"), t("vl.rowSub"), botName(n)));
  const keyed = names.filter((n) => matchesSearch(q, t("kv.keys"), t("kv.rowSub"), botName(n)));
  const one = open ? all.find((x) => x.key === open) : undefined;

  // back from a service: the row it was opened from has the focus again
  useEffect(() => {
    if (one || vault || keys || !back.current) return;
    const row = [...(root.current?.querySelectorAll<HTMLElement>("[data-service]") ?? [])].find((el) => el.dataset.service === back.current);
    back.current = null;
    (row ?? field.current)?.focus();
  }, [one, vault, keys]);

  // "/" goes to the search from anywhere in Settings, but never out of a field someone types in
  useEffect(() => {
    const find = (e: globalThis.KeyboardEvent) => {
      if (e.key !== "/" || e.defaultPrevented || e.isComposing || e.metaKey || e.ctrlKey || e.altKey || !field.current) return;
      const at = document.activeElement;
      if (at && at !== document.body && (!at.closest(".st") || at.matches("input, textarea, select"))) return;
      e.preventDefault();
      field.current.focus();
    };
    window.addEventListener("keydown", find);
    return () => window.removeEventListener("keydown", find);
  }, []);

  const onKey = (e: KeyboardEvent) => {
    if (e.nativeEvent.isComposing || e.metaKey || e.ctrlKey || e.altKey) return;
    const at = document.activeElement;
    if (one) {
      if (e.key !== "Escape") return;
      e.preventDefault();
      e.stopPropagation();
      setOpen(null);
      return;
    }
    if (e.key === "Escape" && at === field.current && q) {
      e.preventDefault();
      e.stopPropagation();
      setQ("");
    } else if ((e.key === "ArrowDown" || e.key === "ArrowUp") && !(at instanceof HTMLSelectElement)) {
      const rows = [...(root.current?.querySelectorAll<HTMLElement>(".svc-row, .svc-off > summary") ?? [])].filter((r) => r.offsetParent);
      if (!rows.length) return;
      e.preventDefault();
      const i = rows.indexOf(at as HTMLElement);
      if (e.key === "ArrowUp" && i <= 0) field.current?.focus();
      else rows[Math.min(rows.length - 1, i + (e.key === "ArrowDown" ? 1 : -1))].focus();
    }
  };

  const link = (x: Service): ReactNode => {
    const user = x.entries.find((e) => e.verdict.state === x.verdict.state)?.bot ?? names[0];
    const go = (label: string, to: () => void) => (
      <button type="button" className="st-btn" onClick={to} data-testid="cn-go">
        {label}
      </button>
    );
    if (x.group === "messengers") return go(t("cn.go.bot", { bot: botName(user) }), () => s.openSettings(`bot:${user}`));
    if (x.group === "apps") return go(t("cn.go.apps"), () => s.openApps(user));
    if (x.group === "plugins") return go(t("cn.go.plugins"), () => s.openPlugins(user));
    if (x.group === "models")
      return isOauthProvider(x.id) ? (
        go(t("cn.go.accounts"), () => s.openSettings("accounts"))
      ) : (
        <>
          {go(t("kv.title", { bot: botName(user) }), () => setKeys(user))}
          {go(t("cn.go.providers"), () => s.openSettings("providers"))}
        </>
      );
    if (x.group === "code") return x.id === "gitlab" ? go(t("cn.go.tasks"), s.openTasks) : go(t("cn.go.accounts"), () => s.openSettings("accounts"));
    return (
      <>
        {go(t("vl.title", { bot: botName(user) }), () => setVault(user))}
        {x.verdict.state === "locked" && <p className="st-note svc-note">{t("cn.managerNote")}</p>}
      </>
    );
  };

  return (
    <div className="st-page svc" ref={root} onKeyDown={onKey} data-testid="connections-page">
      {vault ? (
        <VaultView key={vault} bot={vault} botName={botName(vault)} onBack={() => setVault(null)} />
      ) : keys ? (
        <KeysView key={keys} bot={keys} botName={botName(keys)} onBack={() => setKeys(null)} />
      ) : one ? (
        <ServiceView
          s={one}
          botName={botName}
          link={link(one)}
          busy={busy}
          onAgain={() => readConnections([...new Set(one.entries.map((e) => e.bot).filter(Boolean))], true)}
          onBack={() => setOpen(null)}
        />
      ) : (
        <>
          <div className="st-gh st-gh0">{t("set.connections")}</div>
          <p className="st-note">{t("cn.sub")}</p>
          <div className="svc-tools">
            <input
              ref={field}
              type="search"
              className="bots-q svc-q"
              placeholder={t("cn.search")}
              aria-label={t("cn.search")}
              value={q}
              onChange={(e) => setQ(e.target.value)}
              data-testid="cn-search"
            />
            <select className="svc-bot" aria-label={t("cn.bot")} value={bot} onChange={(e) => setBot(e.target.value)} data-testid="cn-bot">
              <option value={ALL}>{t("set.allBots")}</option>
              {local.map((b) => (
                <option key={b.name} value={b.name}>
                  {b.display_name}
                </option>
              ))}
            </select>
            <button type="button" className="st-btn" aria-disabled={busy} onClick={() => readConnections(names, true)} data-testid="cn-again">
              {busy ? t("cn.checking") : t("cn.again")}
            </button>
          </div>
          <ServiceList
            all={all}
            q={q}
            busy={busy}
            botName={botName}
            onOpen={(key) => {
              back.current = key;
              setOpen(key);
            }}
          />
          {vaults.length > 0 && (
            <section aria-label={t("vl.logins")} data-testid="cn-g-logins">
              <h3 className="st-gh">{t("vl.logins")}</h3>
              <div className="st-grp">
                {vaults.map((name) => (
                  <button
                    key={name}
                    type="button"
                    className="svc-row"
                    data-service={`logins:${name}`}
                    data-testid="cn-logins"
                    onClick={() => {
                      back.current = `logins:${name}`;
                      setVault(name);
                    }}
                  >
                    <span className="svc-name">
                      <b>{botName(name)}</b>
                      <span>{t("vl.rowSub")}</span>
                    </span>
                  </button>
                ))}
              </div>
            </section>
          )}
          {keyed.length > 0 && (
            <section aria-label={t("kv.keys")} data-testid="cn-g-keys">
              <h3 className="st-gh">{t("kv.keys")}</h3>
              <div className="st-grp">
                {keyed.map((name) => (
                  <button
                    key={name}
                    type="button"
                    className="svc-row"
                    data-service={`keys:${name}`}
                    data-testid="cn-keys"
                    onClick={() => {
                      back.current = `keys:${name}`;
                      setKeys(name);
                    }}
                  >
                    <span className="svc-name">
                      <b>{botName(name)}</b>
                      <span>{t("kv.rowSub")}</span>
                    </span>
                  </button>
                ))}
              </div>
            </section>
          )}
          <div className="st-gh">{t("cn.agents")}</div>
          <div className="st-grp svc-agents">
            <span>
              {(["claude", "codex"] as const)
                .map((cli) => `${cli === "claude" ? "Claude Code" : "Codex"} · ${stateText(decide({ kind: "agent", login: activeLogin(cli, accounts.groups, accounts.status) }))}`)
                .join("   ")}
            </span>
            <button type="button" className="st-btn" onClick={() => s.openSettings("accounts")} data-testid="cn-accounts">
              {t("cn.go.accounts")}
            </button>
          </div>
          {local.length < s.bots.length && <p className="st-note svc-peers">{t("cn.peers")}</p>}
        </>
      )}
    </div>
  );
}
