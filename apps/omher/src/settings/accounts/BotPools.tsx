// Settings › Accounts › Subscriptions your bots use (BOUNDARY rule 73): one block per bot with the credentials its
// Hermes rotates (`hermes -p <bot> auth list`, read by the bridge: `accounts.pool`), a Claude summary that joins
// Claude Code's own logins, CLIProxyAPI's (rule 18) and the bot's Hermes `anthropic` rows, and one line saying which
// path the bot's Claude takes. Add opens the system terminal with Hermes' own `auth add`; Reset and Remove run Hermes'
// own `auth reset` / `auth remove` through the desktop shell's fixed argv (poolHost.ts; where Hermes is a Windows shim
// they open in the same system terminal as Add, and the note says so). On a server (rule 47) the list
// is the server's and nothing here runs: no Add, Reset or Remove.
import { useEffect, useState } from "react";
import type { AccountGroup } from "../../lib/protocol";
import { useStore } from "../../state/store";
import { withBridge } from "../../addbot/bots";
import { useServerMode } from "../../app/remote";
import { getReady } from "../../chat/connect/ready";
import { Popover } from "../../ui";
import { ProviderMark } from "../providers/ProviderMark";
import { t, tx } from "../../i18n";
import {
  addCommand,
  addProviders,
  canRemove,
  claudeSummary,
  isEnvRow,
  isOauthProvider,
  needsUpdate,
  removeCommand,
  resetCommand,
  routeLine,
  sourceWords,
  statusWords,
  validIds,
  POOL_REST_VERSION,
  type PoolCredential,
  type PoolRead,
} from "./pool";
import { poolHost } from "./poolHost";
import { notePool } from "./poolWait";

const errText = (e: unknown) => (typeof e === "object" && e && "message" in e ? String((e as { message: unknown }).message) : String(e));

type Reads = Record<string, PoolRead | { failed: string }>;

export function BotPools({ groups }: { groups: AccountGroup[] | null }) {
  const s = useStore();
  const remote = useServerMode().mode === "remote";
  // this computer's bots only: a bot over SSH keeps its subscriptions on its own computer
  const bots = s.bots.filter((b) => !b.host);
  const [reads, setReads] = useState<Reads>({});
  const names = bots.map((b) => b.name).join(",");
  const read = (b: { request: (op: "accounts.pool", p: { bot: string }) => Promise<PoolRead> }, bot: string) =>
    b.request("accounts.pool", { bot }).then(
      (r) => {
        notePool(r);
        setReads((m) => ({ ...m, [bot]: r }));
      },
      (e: unknown) => setReads((m) => ({ ...m, [bot]: { failed: errText(e) } })),
    );
  const load = (bot: string) => withBridge((b) => read(b, bot)).catch((e: unknown) => setReads((m) => ({ ...m, [bot]: { failed: errText(e) } })));
  useEffect(() => {
    const list = names ? names.split(",") : [];
    // one connection for every bot's read; each answers on its own
    void withBridge((b) => Promise.all(list.map((n) => read(b, n)))).catch((e: unknown) =>
      setReads(Object.fromEntries(list.map((n) => [n, { failed: errText(e) }]))),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [names]);
  const version = Object.values(reads).find((r): r is PoolRead => "version" in r && !!r.version)?.version ?? "";
  if (bots.length === 0) return null;
  return (
    <section className="acc-pools" data-testid="accounts-pools">
      <div className="acc-gh">
        <b>{t("pool.title")}</b>
      </div>
      {needsUpdate(version) && (
        <p className="acc-lead acc-g-lead acc-pool-ver" data-testid="pool-version-note">
          {t("pool.versionNote", { have: version, want: POOL_REST_VERSION })}
        </p>
      )}
      <p className="acc-lead acc-g-lead">{remote ? t("pool.leadRemote") : t("pool.lead")}</p>
      {bots.map((b) => (
        <BotPool
          key={b.name}
          bot={b.name}
          name={b.display_name}
          online={b.status !== "offline"}
          read={reads[b.name]}
          groups={groups}
          remote={remote}
          reload={() => load(b.name)}
          onMutated={() => {
            if (b.status !== "offline") void s.loadModels(b.name);
            getReady().invalidate(b.name);
          }}
        />
      ))}
    </section>
  );
}

type Note = { kind: "opened" | "manual" | "error" | "ok"; text: string; cmd?: string };

function BotPool({
  bot,
  name,
  online,
  read,
  groups,
  remote,
  reload,
  onMutated,
}: {
  bot: string;
  name: string;
  online: boolean;
  read: PoolRead | { failed: string } | undefined;
  groups: AccountGroup[] | null;
  remote: boolean;
  reload: () => Promise<void>;
  onMutated: () => void;
}) {
  const [confirm, setConfirm] = useState<{ provider: string; c: PoolCredential } | null>(null);
  const [note, setNote] = useState<Note | null>(null);
  const [busy, setBusy] = useState(false);
  const host = poolHost();
  const pool = read && "bot" in read ? read : null;
  const now = Date.now() / 1000;
  const summary = claudeSummary(groups, pool);

  // After a terminal was opened, read the pool and models again whenever omher comes back to the front.
  const opened = note?.kind === "opened";
  useEffect(() => {
    if (!opened) return;
    const again = () => {
      if (document.visibilityState === "visible") {
        void reload();
        onMutated();
      }
    };
    window.addEventListener("focus", again);
    document.addEventListener("visibilitychange", again);
    return () => {
      window.removeEventListener("focus", again);
      document.removeEventListener("visibilitychange", again);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opened, online]);

  const add = (provider: string) => {
    if (!validIds(bot, provider)) return;
    const cmd = addCommand(bot, provider);
    const claude = provider === "anthropic" ? `${t("pool.claudeMaxNote")} ` : "";
    if (!host) {
      setNote({ kind: "manual", text: claude, cmd });
      return;
    }
    host.add(bot, provider, isOauthProvider(provider)).then(
      () => {
        setNote({ kind: "opened", text: claude, cmd });
        onMutated();
      },
      (e: unknown) => setNote({ kind: "error", text: `${claude}${errText(e)}`, cmd }),
    );
  };
  // null: the shell opened it in the system terminal (Hermes is a Windows shim), so the note says it runs there
  const run = async (fn: () => Promise<boolean | null>, done: string, cmd: string) => {
    setBusy(true);
    let ok: boolean | null = false;
    try {
      ok = await fn();
      setNote(ok === null ? { kind: "opened", text: "", cmd } : { kind: ok ? "ok" : "error", text: ok ? done : t("pool.runFailed") });
    } catch (e) {
      setNote({ kind: "error", text: errText(e) });
    } finally {
      setBusy(false);
      await reload();
      if (ok === true || ok === null) onMutated();
    }
  };

  return (
    <div className="acc-pool" data-testid={`pool-${bot}`}>
      <div className="acc-pool-h">
        <b>{name}</b>
        {pool && (
          <span className="acc-sub" data-testid="pool-route">
            {routeLine(name, pool, summary.cpaCount)}
          </span>
        )}
      </div>
      <div className="st-grp">
        {!read && <p className="st-note">{t("pool.loading")}</p>}
        {read && "failed" in read && <p className="st-note">{t("pool.readFailed", { error: read.failed })}</p>}
        {pool?.error && <p className="st-note" data-testid="pool-error">{t("pool.readFailed", { error: pool.error })}</p>}
        {pool && <ClaudeRow s={summary} pool={pool} />}
        {pool &&
          pool.providers.map((p) =>
            p.credentials.map((c) => {
              const words = statusWords(c, p.id, now);
              const env = isEnvRow(c);
              return (
                <div className="acc-row acc-pool-row" key={`${p.id}:${c.n}`} data-testid="pool-row" data-provider={p.id}
                  data-status={c.status} data-current={c.current} data-source={c.source}>
                  <span className="acc-ring">
                    <ProviderMark names={[p.id]} size={14} />
                  </span>
                  <span className="acc-who">
                    <span className="acc-n">
                      {c.label || `#${c.n}`} <code className="acc-pool-p">{p.id}</code>
                    </span>
                    <span className="acc-sub" data-testid="pool-sub">
                      {t("pool.priority", { n: c.priority })}
                      {" · "}
                      {env ? t("pool.setInEnv") : sourceWords(c.source)}
                      {words && (
                        <>
                          {" · "}
                          <span className={`acc-pool-st ${c.status}`} data-testid="pool-status">
                            {words}
                          </span>
                        </>
                      )}
                    </span>
                  </span>
                  {c.current ? (
                    <span className="acc-pill use" data-testid="pool-in-use">
                      {t("pool.inUse")}
                    </span>
                  ) : (
                    <span />
                  )}
                  {remote ? (
                    <span />
                  ) : (
                    <RowMenu
                      label={t("acc.actionsFor", { name: c.label || `#${c.n}` })}
                      items={[
                        ...(c.status !== "ok" && host
                          ? [{ label: t("pool.reset"), testId: "pool-reset", on: () => void run(() => host.reset(bot, p.id), t("pool.resetDone"), resetCommand(bot, p.id)), disabled: busy }]
                          : []),
                        ...(canRemove(c) && host ? [{ label: t("acc.remove"), testId: "pool-remove", on: () => setConfirm({ provider: p.id, c }), danger: true }] : []),
                      ]}
                    />
                  )}
                </div>
              );
            }),
          )}
        {pool &&
          pool.free.map((f) => (
            <div className="acc-row acc-pool-row" key={`free:${f.id}`} data-testid="pool-free" data-provider={f.id}>
              <span className="acc-ring">
                <ProviderMark names={[f.id]} size={14} />
              </span>
              <span className="acc-who">
                <span className="acc-n">
                  {f.label} <code className="acc-pool-p">{f.id}</code>
                </span>
                <span className="acc-sub">{t("pool.freeTier")}</span>
              </span>
              <span />
              <span />
            </div>
          ))}
        {pool && !pool.error && pool.providers.length === 0 && pool.free.length === 0 && (
          <p className="st-note" data-testid="pool-empty">
            {t("pool.empty")}
          </p>
        )}
      </div>
      {confirm && (
        <div className="acc-confirm" role="alertdialog" aria-label={t("pool.removeTitle")} data-testid="pool-remove-confirm">
          <span>{tx("pool.removeConfirm", { name: <b>{confirm.c.label || `#${confirm.c.n}`}</b>, bot: name })}</span>
          <button
            type="button"
            className="st-btn danger"
            data-testid="pool-remove-yes"
            onClick={() => {
              const { provider, c } = confirm;
              setConfirm(null);
              if (host) void run(() => host.remove(bot, provider, c.entry_id), t("pool.removed"), removeCommand(bot, provider, c.entry_id));
            }}
          >
            {t("acc.removeBtn")}
          </button>
          <button type="button" className="st-btn" onClick={() => setConfirm(null)} data-testid="pool-remove-no">
            {t("acc.cancel")}
          </button>
        </div>
      )}
      {!remote && pool && <AddMenu providers={addProviders(pool)} onPick={add} bot={bot} />}
      {note && (
        <p className="st-note acc-pool-note" role="status" data-testid="pool-note" data-kind={note.kind}>
          {note.text}
          {note.cmd &&
            (note.kind === "opened"
              ? tx("pool.opened", { cmd: <code data-testid="pool-cmd">{note.cmd}</code> })
              : note.kind === "manual"
                ? tx("pool.manual", { cmd: <code data-testid="pool-cmd">{note.cmd}</code> })
                : tx("pool.openFailed", { cmd: <code data-testid="pool-cmd">{note.cmd}</code> }))}
        </p>
      )}
    </div>
  );
}

/** "Claude · 1 Claude Code login · CLIProxyAPI 5 logins · Hermes pool: 0", the emails in its tooltip. */
function ClaudeRow({ s, pool }: { s: ReturnType<typeof claudeSummary>; pool: PoolRead }) {
  const parts = [
    s.cli.length ? t("pool.claudeCli", { n: s.cli.length }) : "",
    s.cpaCount ? t("pool.claudeCpa", { n: s.cpaCount }) : "",
    t("pool.claudePool", { n: s.pool.length }),
  ].filter(Boolean);
  const emails = [...new Set([...s.cli, ...s.cpa])];
  const tip = [
    ...emails.map((e) => `${e}${s.both.includes(e) ? ` · ${t("pool.claudeBoth")}` : s.cpa.includes(e) ? " · CLIProxyAPI" : ""}`),
    ...s.pool.map((l) => `${l} · ${t("pool.claudeHermes")}`),
  ].join("\n");
  if (!s.cli.length && !s.cpaCount && !s.pool.length && pool.provider !== "anthropic" && !pool.via_cpa) return null;
  return (
    <div className="acc-row acc-pool-row" data-testid="pool-claude" title={tip || undefined}>
      <span className="acc-ring">
        <ProviderMark names={["anthropic"]} size={14} />
      </span>
      <span className="acc-who">
        <span className="acc-n">{t("pool.claude")}</span>
        <span className="acc-sub" data-testid="pool-claude-sub">
          {parts.join(" · ")}
        </span>
      </span>
      <span />
      <span />
    </div>
  );
}

function RowMenu({ items, label }: { items: { label: string; on: () => void; disabled?: boolean; danger?: boolean; testId: string }[]; label: string }) {
  const [open, setOpen] = useState(false);
  if (items.length === 0) return <span />;
  return (
    <span className="acc-menu">
      <button type="button" className="acc-dots" aria-label={label} aria-expanded={open} onClick={() => setOpen((v) => !v)} data-testid="pool-menu">
        ⋯
      </button>
      <Popover open={open} onClose={() => setOpen(false)} width={184} label={label} className="acc-pop">
        {items.map((it) => (
          <button
            key={it.testId}
            type="button"
            className={`acc-mi${it.danger ? " danger" : ""}`}
            disabled={it.disabled}
            data-testid={it.testId}
            onClick={() => {
              setOpen(false);
              it.on();
            }}
          >
            {it.label}
          </button>
        ))}
      </Popover>
    </span>
  );
}

function AddMenu({ providers, onPick, bot }: { providers: string[]; onPick: (p: string) => void; bot: string }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="acc-foot">
      <button type="button" className="acc-addbtn" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((v) => !v)} data-testid={`pool-add-${bot}`}>
        {t("pool.add")}
      </button>
      <Popover open={open} onClose={() => setOpen(false)} align="left" width={232} label={t("pool.addFor")} className="pv-menu">
        <div role="menu" data-testid="pool-add-menu">
          {providers.map((id) => (
            <button
              key={id}
              type="button"
              role="menuitem"
              className="pv-menu-i"
              title={addCommand(bot, id)}
              data-testid={`pool-add-${bot}-${id}`}
              onClick={() => {
                setOpen(false);
                onPick(id);
              }}
            >
              <span className="pv-mark">
                <ProviderMark names={[id]} size={12} />
              </span>
              <code>{id}</code>
              <small className="acc-pool-kind">{isOauthProvider(id) ? t("pool.kindSignIn") : t("pool.kindKey")}</small>
            </button>
          ))}
        </div>
      </Popover>
    </div>
  );
}
