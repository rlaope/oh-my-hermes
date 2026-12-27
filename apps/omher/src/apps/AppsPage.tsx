// Apps: one bot's apps (BOUNDARY rule 41). The MCP servers in its config, Hermes' MCP catalog when this Hermes has one
// (1.0.6 has none), and its integration skills, each with its state for that bot: from files by the bridge, and from the
// bot's gateway when it answers (rule 90). Only the gateway can say "Connected". Connect, Sign in and Remove run the bot's own
// `hermes -p <bot> mcp install|login|remove <name>`; the sign-in itself is Hermes' own browser flow, and omher never
// sees a key or a token. Skills only show their state: the bot sets one up when asked in chat.
import { useEffect, useRef, useState } from "react";
import type { AppRow, AppSkill, Bot, McpRuntimeServer, McpStatusResult, McpTestResult } from "../lib/protocol";
import { useStore } from "../state/store";
import { t, type Key } from "../i18n";
import { phonePage } from "../app/remote";
import { late } from "../connections/vault/late";
import { SearchIcon } from "../ui";
import { BrandIcon } from "../ui/brandIcons";
import { AskBox, BotChip, errorLine, PageHead } from "../pages/kit";
import { CopyButton } from "../chat/parts/Copy";
import { openShellAt } from "../tasks/TasksPage";
import { matchesSearch, searchKey } from "../lib/textMatch";
import { actionsOf, calledOf, inCommand, liveState, markOf, sections, titleOf, type Card } from "./tiers";
import "../pages/pages.css";

type Verb = "install" | "login" | "remove";
type Data = { bot: string; catalog: boolean; read: boolean; hidden: number; apps: AppRow[]; skills: AppSkill[] };
type Result = { name: string; verb: Verb; ok: boolean; text: string; asks: string[] };
type Busy = { name: string; verb: Verb };

/** The command Hermes asks its values in, for the person to run in a terminal. */
export const installCmd = (bot: string, name: string) => `hermes -p ${bot} mcp install ${name}`;
/** The sign-in command for a server whose config asks for a device code, which Hermes shows only in a terminal. */
export const loginCmd = (bot: string, name: string) => `hermes -p ${bot} mcp login ${name}`;

/** How a server is added where Hermes has no catalog: Hermes' own command, its two words for the person to fill in. */
export const addCmd = (bot: string) => `hermes -p ${bot} mcp add NAME --url ADDRESS --auth oauth`;

/** The line after a run that worked: what changed, and when the bot has the app's tools (Hermes' gateway connects a new
 *  server on its own about once a minute; a chat already open gets its tools after `/reload-mcp`). */
export function doneWords(verb: Verb, state: string, app: Pick<AppRow, "name" | "custom">, bot: string): string {
  const v = { name: calledOf(app), bot };
  if (verb === "remove") return t("apps.removed", v);
  if (verb === "login") return t("apps.signedIn", v);
  return state === "needs_signin" ? t("apps.addedSignin", v) : t("apps.connected", v);
}

/** What Remove asks. Nothing in omher can write a server of the bot's own back, and Hermes leaves its key in `.env`. */
export function removeText(app: Pick<AppRow, "name" | "custom">, bot: string): string {
  return t(app.custom ? "apps.confirmRemoveOwn" : "apps.confirmRemove", { name: calledOf(app), bot });
}

export function AppsPage() {
  const s = useStore();
  const local = s.bots.filter((b) => !b.host);
  const scope = local.find((b) => b.name === s.ui.appsBot) ?? local.find((b) => b.name === s.selectedBot) ?? local[0];
  const scopeName = scope?.name;
  // Everything a run leaves is kept per bot: a sign-in waits for the person up to 330 s, and the chip may point at
  // another bot when it ends. Only the shown bot's list is ever put on the page (`shownRef`).
  const shownRef = useRef(scopeName);
  shownRef.current = scopeName;
  // each bot's latest load: an older one that answers later (A, B, A again while a run goes on) is dropped
  const loadSeq = useRef<Record<string, number>>({});
  const [data, setData] = useState<Data | null>(null);
  const [liveMcp, setLiveMcp] = useState<{ bot: string; status: McpStatusResult } | null>(null);
  const [reloadingMcp, setReloadingMcp] = useState<Record<string, boolean>>({});
  const [mcpNote, setMcpNote] = useState<{ bot: string; ok: boolean; text: string } | null>(null);
  const [probingMcp, setProbingMcp] = useState<Record<string, string>>({});
  const [probeResults, setProbeResults] = useState<Record<string, McpTestResult>>({});
  const [err, setErr] = useState<{ bot: string; text: string } | null>(null);
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState<Record<string, Busy>>({});
  const [results, setResults] = useState<Record<string, Result>>({});
  // `<bot>:<name>` just signed in to: the gateway holds the rejected sign-in until it tries again, so its word about it
  // is set aside until a Reload or a Test of that server has made it try
  const [fresh, setFresh] = useState<Record<string, boolean>>({});
  const saidRef = useRef<HTMLDivElement>(null);
  const [askBot, setAskBot] = useState<string | null>(null);
  const [text, setText] = useState("");
  const askTo = local.find((b) => b.name === askBot) ?? scope;

  const load = async (bot: string) => {
    const n = (loadSeq.current[bot] = (loadSeq.current[bot] ?? 0) + 1);
    const current = () => shownRef.current === bot && loadSeq.current[bot] === n;
    const livePromise = s.mcpStatus(bot).catch(() => ({ supported: false, servers: [], hidden: 0, checked_at: null }) as McpStatusResult);
    try {
      const [got, mcp] = await Promise.all([s.appsList(bot), livePromise]);
      if (!current()) return;
      setData({ bot, ...got });
      setLiveMcp({ bot, status: mcp });
      setErr(null);
    } catch (e) {
      if (!current()) return;
      setData({ bot, catalog: true, read: true, hidden: 0, apps: [], skills: [] });
      setLiveMcp({ bot, status: { supported: false, servers: [], hidden: 0, checked_at: null } });
      setErr({ bot, text: errorLine(e, local.find((b) => b.name === bot)?.display_name ?? bot) });
    }
  };

  const reloadMcp = async () => {
    if (!scope || reloadingMcp[scope.name]) return;
    const bot = scope.name;
    setReloadingMcp((prev) => ({ ...prev, [bot]: true }));
    setMcpNote(null);
    try {
      const out = await s.mcpReload(bot, true);
      if (shownRef.current !== bot) return;
      if (!out.supported) {
        setMcpNote({ bot, ok: false, text: t("apps.mcpUnsupported") });
      } else {
        const unavail = out.unavailable.length;
        setMcpNote({
          bot,
          ok: unavail === 0,
          text:
            out.message ||
            (unavail > 0
              ? t("apps.mcpReloadedWarn", { count: out.session_servers.length, names: out.unavailable.join(", ") })
              : t("apps.mcpReloaded", { count: out.session_servers.length })),
        });
      }
      await load(bot);
      if (out.supported) setFresh((m) => Object.fromEntries(Object.entries(m).filter(([k]) => !k.startsWith(`${bot}:`))));
    } catch (e) {
      if (shownRef.current === bot) {
        setMcpNote({ bot, ok: false, text: errorLine(e, scope.display_name) });
      }
    } finally {
      setReloadingMcp(({ [bot]: _done, ...rest }) => rest);
    }
  };

  const testMcp = async (serverName: string) => {
    if (!scope || probingMcp[scope.name]) return;
    const bot = scope.name;
    const key = `${bot}:${serverName}`;
    setProbingMcp((prev) => ({ ...prev, [bot]: serverName }));
    try {
      const out = await s.mcpTest(bot, serverName, true);
      if (shownRef.current !== bot) return;
      setProbeResults((prev) => ({ ...prev, [key]: out }));
      const nextStatus = await s.mcpStatus(bot).catch(() => null);
      if (nextStatus && shownRef.current === bot) setLiveMcp({ bot, status: nextStatus });
      if (out.supported) setFresh(({ [key]: _tried, ...rest }) => rest);
    } catch (e) {
      if (shownRef.current === bot) {
        setProbeResults((prev) => ({
          ...prev,
          [key]: {
            supported: true,
            name: serverName,
            ok: false,
            tools: [],
            error: errorLine(e, scope.display_name),
            oauth_needed: false,
          },
        }));
      }
    } finally {
      setProbingMcp(({ [bot]: _done, ...rest }) => rest);
    }
  };

  useEffect(() => {
    setData(null);
    if (scopeName) void load(scopeName);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scopeName]);

  const run = async (verb: Verb, app: AppRow) => {
    if (!scope) return;
    const bot = scope.name;
    const shownName = scope.display_name;
    setBusy((b) => ({ ...b, [bot]: { name: app.name, verb } }));
    setResults(({ [bot]: _gone, ...rest }) => rest);
    setFresh(({ [`${bot}:${app.name}`]: _old, ...rest }) => rest);
    let r: Result;
    try {
      const out = await s.appsRun(verb, bot, app.name);
      const ok = out.outcome === "ok";
      r = { name: app.name, verb, ok, asks: app.asks,
            text: ok ? doneWords(verb, out.state, app, shownName) : (out.line ?? t("apps.failed", { name: calledOf(app) })) };
      if (ok && verb === "login") setFresh((m) => ({ ...m, [`${bot}:${app.name}`]: true }));
    } catch (e) {
      r = { name: app.name, verb, ok: false, asks: app.asks, text: errorLine(e, shownName) };
    }
    setBusy(({ [bot]: _done, ...rest }) => rest);
    setResults((m) => ({ ...m, [bot]: r }));
    await load(bot);
  };

  const send = () => {
    if (!askTo || !text.trim()) return;
    const msg = text.trim();
    setText("");
    void s.sendTo(askTo.name, msg);
  };

  // a removed server's card is gone, and the focus with it: the line that says so takes it
  useEffect(() => {
    const r = data && results[data.bot];
    if (r && r.ok && r.verb === "remove" && document.activeElement === document.body) saidRef.current?.focus();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data]);

  const shownData = data && data.bot === scopeName ? data : null;
  const shownLive = liveMcp && liveMcp.bot === scopeName && liveMcp.status.supported ? liveMcp.status : null;
  const liveByName = new Map<string, McpRuntimeServer>(
    (shownLive?.servers ?? []).map((srv) => [srv.name, srv]),
  );
  const listed = new Set((shownData?.apps ?? []).map((a) => a.name));
  const qKey = searchKey(query.trim());
  // the bot's own servers: those in its config that no catalog lists, then what only its gateway knows (a plugin's)
  const own = (shownData?.apps ?? []).filter(
    (a) => a.custom && (!qKey || matchesSearch(qKey, a.name, titleOf(a.name), liveByName.get(a.name)?.description ?? "")),
  );
  const customLiveServers = (shownLive?.servers ?? []).filter(
    (srv) => !listed.has(srv.name) && (!qKey || matchesSearch(qKey, srv.name, titleOf(srv.name), srv.description, srv.plugin ?? "")),
  );
  // the servers with a name omher cannot use: the config's, less those the gateway's own list shows, and a plugin's
  const unlisted = (shownLive?.hidden ?? 0) + Math.max(
    0,
    (shownData?.hidden ?? 0) - (shownLive?.servers ?? []).filter((srv) => !srv.plugin && !listed.has(srv.name) && !inCommand(srv.name)).length,
  );
  const groups = shownData ? sections(shownData.apps.filter((a) => !a.custom), shownData.skills, query) : [];
  const mine = scopeName ? (busy[scopeName] ?? null) : null;
  const botReloading = scopeName ? !!reloadingMcp[scopeName] : false;
  const botProbing = scopeName ? (probingMcp[scopeName] ?? null) : null;
  const shown = scopeName ? (results[scopeName] ?? null) : null;
  const shownMcpNote = mcpNote && mcpNote.bot === scopeName ? mcpNote : null;
  const shownErr = err && err.bot === scopeName ? err.text : null;
  const cmd = shown && scope ? installCmd(scope.name, shown.name) : "";
  const add = scope ? addCmd(scope.name) : "";
  const cardOf = (c: Card, bot: Bot) => {
    const cname = nameOf(c);
    const row = c.kind === "mcp" ? (liveByName.get(cname) ?? null) : null;
    const live = row?.needs_auth && fresh[`${bot.name}:${cname}`] ? null : row;
    return (
      <AppCard
        key={`${c.kind}:${cname}`}
        card={c}
        bot={bot}
        busy={mine}
        live={live}
        probing={botProbing === cname}
        probeDisabled={!!botProbing}
        probe={probeResults[`${bot.name}:${cname}`] ?? null}
        onTest={row ? () => void testMcp(cname) : undefined}
        onRun={(verb, app) => void run(verb, app)}
      />
    );
  };

  return (
    <div className="pg" data-testid="apps">
      <PageHead
        title={t("apps.title")}
        sub={t("apps.sub")}
        right={
          <div className="ap-head-r">
            {shownLive && scope && (
              <button
                type="button"
                className="pg-btn"
                disabled={botReloading}
                onClick={() => void reloadMcp()}
                data-testid="apps-mcp-reload"
              >
                {botReloading ? t("apps.mcpReloading") : t("apps.mcpReload")}
              </button>
            )}
            <BotChip
              bots={local}
              bot={scope}
              wide
              label={scope ? t("apps.scope", { bot: scope.display_name }) : undefined}
              onPick={(n) => s.openApps(n)}
              testId="apps-scope"
            />
          </div>
        }
      />
      <div className="pg-body">
        <div className="pg-scroll">
          <AskBox bots={local} bot={askTo} onBot={setAskBot} value={text} onChange={setText} placeholder={t("apps.placeholder")} onSend={send} />
          <div className="pl-browsebar">
            <label className="pl-search">
              <SearchIcon />
              <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t("apps.search")} aria-label={t("apps.search")} data-testid="apps-search" />
            </label>
          </div>
          {shownErr && (
            <p className="pg-err" role="alert" data-testid="page-error">
              {shownErr}
            </p>
          )}
          {mine?.verb === "login" && (
            <p className="pg-note" role="status" data-testid="apps-signing">
              {t("apps.signingIn", { name: calledOf(shownData?.apps.find((a) => a.name === mine.name) ?? mine) })}
            </p>
          )}
          {shownMcpNote && (
            <div className={shownMcpNote.ok ? "pg-note ap-said" : "pg-err ap-said"} role={shownMcpNote.ok ? "status" : "alert"} data-testid="apps-mcp-note">
              <span>{shownMcpNote.text}</span>
            </div>
          )}
          {shown && (
            <div className={shown.ok ? "pg-note ap-said" : "pg-err ap-said"} role={shown.ok ? "status" : "alert"} ref={saidRef} tabIndex={-1} data-testid="apps-result">
              <span>{shown.text}</span>
              {!shown.ok && shown.verb === "install" && shown.asks.length > 0 && (
                <div className="ap-term">
                  <span>{t("apps.terminalHint", { env: shown.asks.join(", ") })}</span>
                  <code className="ap-cmd" data-testid="apps-terminal-cmd">
                    {cmd}
                    <CopyButton text={() => cmd} />
                  </code>
                  <button type="button" className="pg-btn" onClick={() => openShellAt(null)} data-testid="apps-terminal">
                    {t("tasks.openTerminal")}
                  </button>
                </div>
              )}
            </div>
          )}
          {!scope ? (
            <div className="pg-empty" data-testid="apps-no-bot">
              <b>{t("apps.noBot")}</b>
            </div>
          ) : !shownData ? (
            <div className="pg-empty">{t("apps.loading")}</div>
          ) : (
            <>
              {!shownData.read && (
                <p className="pg-err" role="alert" data-testid="apps-unread">
                  {t("apps.unread", { bot: scope.display_name })}
                </p>
              )}
              {!shownData.catalog && shownData.read && unlisted === 0 && listed.size === 0 && (shownLive?.servers.length ?? 0) === 0 && (
                <div className="pg-empty" data-testid="apps-none">
                  <b>{t("apps.none", { bot: scope.display_name })}</b>
                </div>
              )}
              {own.length + customLiveServers.length > 0 && (
                <section className="ap-sec" data-testid="apps-sec-live-mcp">
                  <h3 className="ap-h">{t("apps.mcpLiveHeading")}</h3>
                  <div className="pl-grid">
                    {own.map((app) => cardOf({ kind: "mcp", tier: "more", app }, scope))}
                    {customLiveServers.map((srv) => {
                      const pKey = `${scope.name}:${srv.name}`;
                      return (
                        <LiveMcpCard
                          key={srv.name}
                          server={srv}
                          probing={botProbing === srv.name}
                          probeDisabled={!!botProbing}
                          probe={probeResults[pKey] ?? null}
                          onTest={() => void testMcp(srv.name)}
                          bot={scope.name}
                          onPlugins={() => s.openPlugins(scope.name)}
                        />
                      );
                    })}
                  </div>
                </section>
              )}
              {unlisted > 0 && (
                <p className="pg-note" data-testid="apps-hidden">
                  {t("apps.hidden", { n: unlisted, bot: scope.display_name })}
                </p>
              )}
              {!shownData.catalog && (
                <section className="ap-sec" data-testid="apps-add">
                  <h3 className="ap-h">{t("apps.addHeading")}</h3>
                  <div className="ap-term">
                    <span>{t("apps.addHow")}</span>
                    <code className="ap-cmd" data-testid="apps-add-cmd">
                      {add}
                      <CopyButton text={() => add} />
                    </code>
                    <button type="button" className="pg-btn" onClick={() => openShellAt(null)} data-testid="apps-add-terminal">
                      {t("tasks.openTerminal")}
                    </button>
                    {scope && !phonePage() && !scope.name.includes(":") && (
                      <button
                        type="button"
                        className="pg-btn"
                        onClick={() => {
                          late.show({ bot: scope.name, about: "apps" });
                          s.openSettings("connections");
                        }}
                        data-testid="apps-add-key"
                      >
                        {t("ak.byKey")}
                      </button>
                    )}
                  </div>
                  <p className="pg-foot">{t("apps.addNote")}</p>
                </section>
              )}
              {groups.length === 0 && own.length === 0 && customLiveServers.length === 0 && query.trim() !== "" && <div className="pg-empty">{t("apps.noMatch")}</div>}
              {groups.map((g) => (
                <section key={g.tier} className="ap-sec" data-testid={`apps-sec-${g.tier}`}>
                  <h3 className="ap-h">{t(`apps.tier.${g.tier}` as Key)}</h3>
                  <div className="pl-grid">
                    {g.cards.map((c) => cardOf(c, scope))}
                  </div>
                  {g.tier === "work" && g.cards.some((c) => c.kind === "skill") && (
                    <p className="pg-foot">{t("apps.skillNote", { bot: scope.display_name })}</p>
                  )}
                </section>
              ))}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

const nameOf = (c: Card) => (c.kind === "mcp" ? c.app.name : c.skill.name);

const STATE_KEY: Record<string, Key> = {
  available: "apps.state.available",
  installed: "apps.state.unchecked",
  disabled: "apps.state.disabled",
  needs_signin: "apps.state.needs_signin",
  unknown: "apps.state.unknown",
};
const SKILL_KEY: Record<string, Key> = {
  installed: "apps.skill.installed",
  disabled: "apps.skill.disabled",
  available: "apps.skill.available",
};

function liveStatusLabel(srv: McpRuntimeServer): { text: string; tone: "ok" | "warn" | "err" | "muted" } {
  if (srv.needs_auth) return { text: t("apps.mcpStatus.needsAuth"), tone: "warn" };
  if (srv.disabled || srv.status === "disabled") return { text: t("apps.mcpStatus.disabled"), tone: "muted" };
  if (srv.connected || srv.status === "connected") {
    return {
      text: srv.tools > 0 ? t("apps.mcpStatus.connectedTools", { n: srv.tools }) : t("apps.mcpStatus.connected"),
      tone: "ok",
    };
  }
  if (srv.status === "connecting") return { text: t("apps.mcpStatus.connecting"), tone: "warn" };
  if (srv.status === "failed") return { text: t("apps.mcpStatus.failed"), tone: "err" };
  if (srv.status === "lazy") return { text: t("apps.mcpStatus.lazy"), tone: "muted" };
  return { text: t("apps.mcpStatus.configured"), tone: "muted" };
}

function McpProbeList({ probe }: { probe: McpTestResult }) {
  return (
    <div className="ap-probe" data-testid={`mcp-probe-${probe.name}`}>
      {!probe.ok && (
        <div className="ap-probe-err" role="alert">
          {probe.oauth_needed ? t("apps.mcpStatus.needsAuth") : probe.error || t("apps.mcpTestFailed")}
        </div>
      )}
      {probe.tools.length > 0 ? (
        <ul className="ap-probe-tools">
          {probe.tools.map((tool) => (
            <li key={tool.name} className="ap-probe-tool">
              <div className="ap-probe-th">
                <code>{tool.name}</code>
                {tool.read_only && <span className="ap-ann ro">{t("apps.mcpHint.readOnly")}</span>}
                {tool.destructive && <span className="ap-ann dest">{t("apps.mcpHint.destructive")}</span>}
              </div>
              {tool.description && <span className="ap-probe-td">{tool.description}</span>}
            </li>
          ))}
        </ul>
      ) : (
        probe.ok && <div className="ap-probe-empty">{t("apps.mcpNoTools")}</div>
      )}
    </div>
  );
}

/** A server only the bot's gateway knows. One a plugin brought has no Sign in or Remove here (`hermes mcp remove` takes
 *  only the config's own servers): the card says whose it is and opens Plugins. */
export function LiveMcpCard({
  server,
  bot,
  probing,
  probeDisabled,
  probe,
  onTest,
  onPlugins,
}: {
  server: McpRuntimeServer;
  bot: string;
  probing: boolean;
  probeDisabled: boolean;
  probe: McpTestResult | null;
  onTest: () => void;
  onPlugins: () => void;
}) {
  const cmd = server.plugin && server.needs_auth && inCommand(server.name) ? loginCmd(bot, server.name) : "";
  const badge = liveStatusLabel(server);
  const label = titleOf(server.name);
  return (
    <div className="pl-card" data-testid={`mcp-live-card-${server.name}`}>
      <span className="pl-pic" aria-hidden="true">
        <BrandIcon service={markOf(server.name)} size={18} />
      </span>
      <div className="pl-main">
        <div className="pl-nm">
          <span className="pl-nm-t">{label}</span>
          <span className="pl-badge">{server.plugin ? `${t("apps.kind.mcp")} · ${server.plugin}` : t("apps.kind.mcp")}</span>
        </div>
        {server.description && <p className="pl-ds">{server.description}</p>}
        <div className="pl-adds">
          <span className={`ap-live ${badge.tone}`} data-testid={`mcp-live-status-${server.name}`}>
            {badge.text}
          </span>
          {server.transport && <span className="ap-meta-chip">{server.transport}</span>}
        </div>
        {server.plugin && (
          <p className="pg-foot" data-testid={`mcp-plugin-note-${server.name}`}>
            {t("apps.pluginServer", { plugin: server.plugin })}
          </p>
        )}
        {cmd && (
          <div className="ap-term ap-card-term">
            <span>{t("apps.pluginSignin")}</span>
            <code className="ap-cmd" data-testid={`app-cmd-${server.name}`}>
              {cmd}
              <CopyButton text={() => cmd} />
            </code>
          </div>
        )}
        {probe && <McpProbeList probe={probe} />}
      </div>
      <div className="pl-ctl">
        {server.plugin && (
          <button type="button" className="pg-btn" onClick={onPlugins} data-testid={`mcp-plugins-${server.name}`}>
            {t("apps.openPlugins")}
          </button>
        )}
        <button
          type="button"
          className="pg-btn"
          disabled={probeDisabled}
          onClick={onTest}
          data-testid={`mcp-test-${server.name}`}
        >
          {probing ? t("apps.mcpTesting") : t("apps.mcpTest")}
        </button>
      </div>
    </div>
  );
}

export function AppCard({
  card,
  bot,
  busy,
  live,
  probing,
  probeDisabled,
  probe,
  onTest,
  onRun,
}: {
  card: Card;
  bot: Bot;
  busy: Busy | null;
  live?: McpRuntimeServer | null;
  probing?: boolean;
  probeDisabled?: boolean;
  probe?: McpTestResult | null;
  onTest?: () => void;
  onRun: (verb: Verb, app: AppRow) => void;
}) {
  // Remove always asks first; Sign in again too, since Hermes drops the current sign-in before the new one
  const [confirm, setConfirm] = useState<Verb | null>(null);
  // the question takes the focus on Cancel, and closing it gives the focus back to the button that asked; when a run
  // began that button waits, so the card takes it
  const cardRef = useRef<HTMLDivElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const asked = useRef<Verb | null>(null);
  useEffect(() => {
    if (confirm) cancelRef.current?.focus();
    else if (asked.current) {
      const opener = cardRef.current?.querySelector<HTMLButtonElement>(`[data-verb="${asked.current}"]:enabled`);
      (opener ?? cardRef.current)?.focus();
    }
    asked.current = confirm;
  }, [confirm]);
  const name = nameOf(card);
  const label = titleOf(name);
  const custom = card.kind === "mcp" && !!card.app.custom;
  const called = calledOf({ name, custom });
  const state = card.kind === "mcp" ? liveState(card.app.state, live) : card.skill.state;
  const stateWord = card.kind === "mcp" ? t(STATE_KEY[state] ?? "apps.state.unknown") : t(SKILL_KEY[state] ?? "apps.state.unknown");
  const warn = state === "needs_signin" || state === "unknown";
  // one state per card: the gateway's word when it says more than "configured", else the files'
  const badge = live && !live.needs_auth && live.status !== "configured" && (state === "installed" || state === "unknown") ? liveStatusLabel(live) : null;
  const desc = card.kind === "mcp" ? card.app.description || live?.description : card.skill.description;
  const acts = card.kind === "mcp" ? actionsOf({ ...card.app, state: liveState(card.app.state, live) }) : [];
  // an install whose values Hermes can only ask in a terminal: the command, up front, instead of a Connect that fails
  const terminal = card.kind === "mcp" && card.app.state === "available" && card.app.terminal;
  // a sign-in with a device code (the bot's own `oauth.flow: device`): its command, since the code shows only there
  const device = card.kind === "mcp" && card.app.auth === "oauth" && card.app.device && (state === "needs_signin" || state === "installed");
  // Hermes can set a sign-in up for it, and only the server knows whether it wants one
  const maybe = card.kind === "mcp" && !!card.app.login_cmd && !device && state === "installed" && !live?.connected && inCommand(name);
  const cmd = device || maybe ? loginCmd(bot.name, name) : installCmd(bot.name, name);
  const asks = (verb: Verb) => verb === "remove" || (verb === "login" && state !== "needs_signin");
  const confirmText = (verb: Verb) =>
    verb === "remove"
      ? removeText({ name, custom }, bot.display_name)
      : t("apps.confirmSignin", { name: called, bot: bot.display_name });
  const running = (verb: Verb) => busy?.name === name && busy.verb === verb;
  const pressLabel = (verb: Verb) =>
    verb === "install"
      ? running(verb) ? t("apps.connecting") : t("apps.connect")
      : verb === "login"
        ? running(verb) ? t("apps.waiting") : state === "needs_signin" ? t("apps.signin") : t("apps.signinAgain")
        : running(verb) ? t("apps.removing") : t("apps.remove");
  return (
    <div className="pl-card" ref={cardRef} tabIndex={-1} data-testid={`app-card-${name}`}>
      <span className="pl-pic" aria-hidden="true">
        <BrandIcon service={markOf(name)} size={18} />
      </span>
      <div className="pl-main">
        <div className="pl-nm">
          <span className="pl-nm-t">{label}</span>
          <span className="pl-badge">{card.kind === "mcp" ? t("apps.kind.mcp") : t("apps.kind.skill")}</span>
        </div>
        {desc && <p className="pl-ds">{desc}</p>}
        <div className="pl-adds">
          {badge ? (
            <span className={`ap-live ${badge.tone}`} data-testid={`mcp-live-status-${name}`}>
              {badge.text}
            </span>
          ) : (
            <span className={`ap-state ${card.kind === "mcp" && state === "installed" ? "unchecked" : state}${warn ? " need" : ""}`} title={stateWord} data-testid={`app-state-${name}`}>
              {stateWord}
            </span>
          )}
          {custom && <span className="ap-meta-chip" data-testid={`app-name-${name}`}>{name}</span>}
          {card.kind === "mcp" && card.app.asks.length > 0 && state === "available" && (
            <span className="need">{t("apps.asks", { env: card.app.asks.join(", ") })}</span>
          )}
        </div>
        {probe && <McpProbeList probe={probe} />}
        {(terminal || device || maybe) && (
          <div className="ap-term ap-card-term" data-testid={`app-terminal-${name}`}>
            <span>{device ? t("apps.deviceOnly", { name: called }) : maybe ? t("apps.maybeSignin", { name: called }) : t("apps.terminalOnly", { env: card.kind === "mcp" ? card.app.asks.join(", ") : "" })}</span>
            <code className="ap-cmd" data-testid={`app-cmd-${name}`}>
              {cmd}
              <CopyButton text={() => cmd} />
            </code>
          </div>
        )}
      </div>
      {card.kind === "mcp" && (terminal || device) && (
        <div className="pl-ctl">
          <button type="button" className="pg-btn" onClick={() => openShellAt(null)} data-testid={`app-open-terminal-${name}`}>
            {t("tasks.openTerminal")}
          </button>
        </div>
      )}
      {card.kind === "mcp" && (acts.length > 0 || onTest) && (
        <div className="pl-ctl">
          {confirm ? (
            <div
              className="ap-confirm"
              role="alertdialog"
              aria-label={confirmText(confirm)}
              onKeyDown={(e) => {
                if (e.key !== "Escape") return;
                e.preventDefault();
                e.stopPropagation();
                setConfirm(null);
              }}
            >
              <span>{confirmText(confirm)}</span>
              <button
                type="button"
                className={`pg-btn${confirm === "remove" ? " danger-fill" : " pri"}`}
                onClick={() => {
                  const verb = confirm;
                  setConfirm(null);
                  onRun(verb, card.app);
                }}
                data-testid={`app-confirm-${confirm}`}
              >
                {confirm === "remove" ? t("apps.remove") : t("apps.signinAgain")}
              </button>
              <button type="button" className="pg-btn" ref={cancelRef} onClick={() => setConfirm(null)}>
                {t("page.cancel")}
              </button>
            </div>
          ) : (
            <>
              {onTest && (
                <button
                  type="button"
                  className="pg-btn"
                  disabled={!!busy || !!probeDisabled}
                  onClick={onTest}
                  data-testid={`mcp-test-${name}`}
                >
                  {probing ? t("apps.mcpTesting") : t("apps.mcpTest")}
                </button>
              )}
              {acts.map((verb) => (
                <button
                  key={verb}
                  type="button"
                  data-verb={verb}
                  className={`pg-btn${verb === "remove" ? " danger" : verb === "install" || state === "needs_signin" ? " pri" : ""}`}
                  disabled={!!busy}
                  aria-label={`${pressLabel(verb)} · ${called}`}
                  onClick={() => (asks(verb) ? setConfirm(verb) : onRun(verb, card.app))}
                  data-testid={`app-${verb}-${name}`}
                >
                  {pressLabel(verb)}
                </button>
              ))}
            </>
          )}
        </div>
      )}
    </div>
  );
}
