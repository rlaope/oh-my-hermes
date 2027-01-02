// Settings view (main column while `ui.view === "settings"`). Left list: You (Accounts), Bots (one page per bot: its
// picture and name, Persona, Memory, Automations, Elsewhere, Open threads, then Profile, Model, Work) and App (General,
// Terminal, Agents, Providers, Computer). Pages are `bot:<name>` and the App page names; the page lives in the store
// (`ui.settingsPage`) so the model popover, the Details panel and the row menu's Edit bot can deep-link to a bot.
// The search field at the top of the list finds pages and settings (search.ts); while it holds a query its results
// replace the list, and picking one opens its page and scrolls to the row, which lights up for a moment.
import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { themeHost } from "../sessions/theme-host";
import "./settings.css";
import type { SlotProps } from "../features";
import type { Bot, ModelOptions } from "../lib/protocol";
import { getStore, notifyEnabled, notifyErrorsEnabled, selectUnlisted, setNotifyEnabled, setNotifyErrorsEnabled, useStore } from "../state/store";
import { addAllToList, addToList } from "../addbot/bots";
import { listable } from "../addbot/list";
import { openExternal } from "../lib/openExternal";
import { appSounds, setSoundsEnabled, setSoundsVolume, soundsEnabled, soundsVolume } from "../lib/sounds";
import { LANG_NAMES, LANGS, t, type Key, type Lang } from "../i18n";
import { AV, Avatar, GridIcon, ModelIcon, SourceIcon } from "../ui";
import { Seg } from "../chat/model/Seg";
import { reasoningPill } from "../chat/model/levels";
import { Appearance } from "./Appearance";
import { AccountsPage } from "./accounts/AccountsPage";
import { ConnectionsPage } from "../connections/ConnectionsPage";
import { ProvidersPage } from "./providers/ProvidersPage";
import { TerminalPage } from "./terminal/TerminalPage";
import { SshMarker } from "../peers/SshMarker";
import { RemoteMachines } from "../peers/RemoteMachines";
import { openChangeServer, phonePage, serverLabel, useServerMode } from "../app/remote";
import { gateShell } from "../app/BridgeGate";
import { setBar, useTasks } from "../tasks/state";
import { DISK_WARN_CHOICES, diskWarn, setDiskWarn } from "../lib/disk";
import { cpuWarn, setCpuWarn } from "../lib/cpu";
import { setHoverCards, useHoverCards } from "../sidebar/hoverCards";
import { getAutostart, setAutostart } from "../lib/autostart";
import { Toggle } from "../pages/kit";
import { awakeEnabled, closeHides, isMacPlatform, setAwakeEnabled, setCloseHides } from "../lib/power";
import { AgentsPage } from "./agents/AgentsPage";
import { ComputerPage } from "./computer/ComputerPage";
import { MemoryPage } from "./memory/MemoryPage";
import { UsagePage } from "./UsagePage";
import { AvatarEditor, BotFacts, NameEditor, PictureActions, placeName, useBotInfo, usePictureEditor } from "./BotIdentity";
import { DelegatedFast } from "./DelegatedFast";
import { SuggestionProfile } from "./SuggestionProfile";
import { BotSections } from "./BotSections";
import { BackupModel } from "./BackupModel";
import { WaitTime } from "./WaitTime";
import { matchesSearch, searchKey } from "../lib/textMatch";
import { useShells } from "../sessions/newMenu";
import { SHORTCUTS } from "./shortcuts";
import { updates, useUpdates } from "../sidebar/updateApp";
import { updateHost } from "../sidebar/updater";
import { busy, releaseUrl } from "../sidebar/updateFlow";
import { BUNDLED_VERSION, openWhatsNew } from "../sidebar/whatsNew";
import { checkComponent, setBackground, useComponentUpdates, type ComponentId, type ComponentRow } from "../sidebar/componentUpdates";
import { ComponentDetails, ComponentLinks, lastCheck } from "../sidebar/ComponentDetails";
import { searchSettings, settingsEntries, type SearchEntry } from "./search";
import { closeReport, openReport, ReportDialog, useReportOpen } from "./ReportDialog";
import { onTrace, setTrace, traceLines, traceState } from "../sessions/inputTrace";
import { PushSettingsRows } from "./PushSettings";

export const slot = "settings";

const APP_PAGES: { id: string; label: Key }[] = [
  { id: "general", label: "set.general" },
  { id: "usage", label: "set.usage" },
  { id: "terminal", label: "set.terminal" },
  { id: "agents", label: "set.agents" },
  { id: "connections", label: "set.connections" },
  { id: "providers", label: "set.providers" },
  { id: "memory", label: "set.memory" },
  { id: "computer", label: "set.computer" },
];

const STATUS: Record<string, Key> = { online: "bot.online", offline: "bot.offline", starting: "bot.starting" };
/** A bot's status in words; a status omher does not know stays as the bridge wrote it. */
export const statusText = (status: string) => (STATUS[status] ? t(STATUS[status]) : status);

export default function Settings({ page }: SlotProps["settings"]) {
  const s = useStore();
  const botName = page.startsWith("bot:") ? page.slice(4) : null;
  const bot = botName ? s.bots.find((b) => b.name === botName) : undefined;
  const current = bot
    ? `bot:${bot.name}`
    : page === "bots" || page === "accounts" || APP_PAGES.some((p) => p.id === page)
      ? page
      : "general";
  const [q, setQ] = useState("");
  const [hit, setHit] = useState<{ page: string; row: string } | null>(null);
  const field = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLDivElement>(null);
  // the conditions the pages show their rows under (search.ts `when`)
  const { mode } = useServerMode();
  const shells = useShells();
  const results = q.trim()
    ? searchSettings(settingsEntries({ mac: isMacPlatform(), remote: mode === "remote", wsl: mode === "wsl", phone: phonePage(), shells: !!shells?.length, themes: !!themeHost(), bots: s.bots }), q)
    : null;

  // ⌘F / Ctrl+F while Settings is the surface in use (nothing focused, or focus in it); a terminal or the chat keeps
  // its own find
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.altKey || e.shiftKey) return;
      if (!(isMacPlatform() ? e.metaKey && !e.ctrlKey : e.ctrlKey && !e.metaKey)) return;
      // a non-Latin layout (Korean input on) reports the key's own letter: fall back to the physical key
      if (e.key.toLowerCase() !== "f" && !(!/^[a-z]$/i.test(e.key) && e.code === "KeyF")) return;
      const at = document.activeElement;
      if (at && at !== document.body && !at.closest(".st")) return;
      e.preventDefault();
      field.current?.focus();
      field.current?.select();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // the row lit by the last pick, and the timer that puts it out (kept past the pick, which is cleared once found)
  const lit = useRef<{ el: HTMLElement; timer: number } | null>(null);
  const unlight = () => {
    if (!lit.current) return;
    window.clearTimeout(lit.current.timer);
    lit.current.el.removeAttribute("data-search-hit");
    lit.current = null;
  };
  useEffect(() => unlight, []);

  // the picked row: found once its page has drawn it (a page may still be loading), scrolled to and lit; then the
  // pick is done, so coming back to that page later never scrolls to it again. A row that never shows is said in
  // the console (search.ts names a row its page does not draw) and the page is shown from its top.
  useEffect(() => {
    if (!hit || current !== hit.page) return;
    let tries = 0;
    let timer = 0;
    const find = () => {
      const el = findRow(body.current, hit.row);
      if (!el) {
        if (++tries < 40) {
          timer = window.setTimeout(find, 50);
          return;
        }
        console.warn(`[omher] settings search: no row "${hit.row}" on the ${hit.page} page`);
        body.current?.scrollTo?.({ top: 0 });
        setHit(null);
        return;
      }
      el.scrollIntoView({ block: "center" });
      unlight();
      el.setAttribute("data-search-hit", "");
      lit.current = { el, timer: window.setTimeout(unlight, 1600) };
      setHit(null);
    };
    find();
    return () => window.clearTimeout(timer);
  }, [hit, current]);

  const pick = (e: SearchEntry) => {
    s.openSettings(e.page);
    setHit(e.row ? { page: e.page, row: e.row } : null);
    if (!e.row) body.current?.scrollTo?.({ top: 0 });
  };
  const clear = () => {
    setQ("");
    field.current?.focus();
  };
  const step = (from: number, by: number) => {
    const opts = list.current?.querySelectorAll<HTMLButtonElement>("button");
    if (!opts?.length) return;
    opts[Math.max(0, Math.min(opts.length - 1, from + by))].focus();
  };

  return (
    <div className="st" data-testid="settings-view">
      <nav className="st-nav" aria-label={t("set.sections")}>
        <input
          ref={field}
          type="search"
          className="bots-q st-q"
          placeholder={t("set.search")}
          aria-label={t("set.search")}
          aria-controls={results ? "st-results" : undefined}
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Escape" && q) {
              e.preventDefault();
              e.stopPropagation();
              clear();
            } else if (e.key === "ArrowDown" && results?.length) {
              e.preventDefault();
              step(-1, 1);
            } else if (e.key === "Enter" && results?.length) {
              e.preventDefault();
              pick(results[0]);
            }
          }}
          data-testid="settings-search"
        />
        {results ? (
          <div
            id="st-results"
            ref={list}
            className="st-res"
            role="listbox"
            aria-label={t("set.searchResults")}
            data-testid="settings-results"
            onKeyDown={(e) => {
              const at = [...(list.current?.querySelectorAll("button") ?? [])].indexOf(document.activeElement as HTMLButtonElement);
              if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                e.preventDefault();
                if (e.key === "ArrowUp" && at <= 0) field.current?.focus();
                else step(at, e.key === "ArrowDown" ? 1 : -1);
              } else if (e.key === "Escape") {
                e.preventDefault();
                e.stopPropagation();
                clear();
              }
            }}
          >
            {results.map((r) => (
              <button
                key={r.id}
                type="button"
                role="option"
                aria-selected={r.page === current && (!r.row || r.row === hit?.row)}
                onClick={() => pick(r)}
                data-testid="settings-result"
              >
                <span className="st-res-t">{r.title}</span>
                <span className="st-res-w">{r.where}</span>
              </button>
            ))}
            {results.length === 0 && (
              <div className="st-res-none" data-testid="settings-results-none">
                {t("set.searchNone", { q: q.trim() })}
              </div>
            )}
          </div>
        ) : (
          <>
            <div className="st-sh">{t("set.you")}</div>
            <NavItem id="accounts" current={current} onPick={s.openSettings}>
              {t("nav.accounts")}
            </NavItem>
            <div className="st-sh st-sh2">{t("set.bots")}</div>
            <NavItem id="bots" current={current} onPick={s.openSettings}>
              <span className="st-nav-i" aria-hidden="true">
                <GridIcon />
              </span>
              {t("set.allBots")}<span className="st-count">{s.bots.length}</span>
            </NavItem>
            {s.bots.map((b) => (
              <NavItem key={b.name} id={`bot:${b.name}`} current={current} onPick={s.openSettings}>
                <Avatar bot={b.name} size={AV.sm} />
                <span className="st-nav-n">{b.display_name}</span>
              </NavItem>
            ))}
            <div className="st-sh st-sh2">{t("set.app")}</div>
            {APP_PAGES.map((p) => (
              <NavItem key={p.id} id={p.id} current={current} onPick={s.openSettings}>
                {t(p.label)}
              </NavItem>
            ))}
          </>
        )}
      </nav>
      <div className="st-body" ref={body} data-testid={`settings-page-${current.replace(":", "-")}`}>
        {bot ? (
          <BotPage bot={bot} />
        ) : current === "accounts" ? (
          <AccountsPage />
        ) : current === "bots" ? (
          <BotsPage />
        ) : current === "memory" ? (
          <MemoryPage />
        ) : current === "usage" ? (
          <UsagePage />
        ) : current === "terminal" ? (
          <TerminalPage />
        ) : current === "agents" ? (
          <AgentsPage />
        ) : current === "connections" ? (
          <ConnectionsPage />
        ) : current === "providers" ? (
          <ProvidersPage />
        ) : current === "computer" ? (
          <ComputerPage />
        ) : (
          <GeneralPage />
        )}
      </div>
    </div>
  );
}

/** The element that shows `title` on the open page: a setting row (its label) or a section heading. */
function findRow(root: HTMLElement | null, title: string): HTMLElement | null {
  if (!root) return null;
  const want = title.trim();
  for (const el of root.querySelectorAll<HTMLElement>(".st-row .st-k b, .st-gh, .st-gh > span, .acc-gh b")) {
    if (el.textContent?.trim() === want) return el.closest<HTMLElement>(".st-row, .st-gh, .acc-gh") ?? el;
  }
  return null;
}

function NavItem({
  id,
  current,
  onPick,
  children,
}: {
  id: string;
  current: string;
  onPick: (id: string) => void;
  children: React.ReactNode;
}) {
  const on = id === current;
  return (
    <button
      type="button"
      className={on ? "on" : undefined}
      aria-current={on ? "page" : undefined}
      onClick={() => onPick(id)}
      data-testid={`settings-nav-${id.replace(":", "-")}`}
    >
      {children}
    </button>
  );
}

function Row({
  title,
  hint,
  icon,
  children,
}: {
  title: string;
  hint?: string;
  icon?: React.ReactNode;
  children?: React.ReactNode;
}) {
  return (
    <div className="st-row">
      <div className="st-k">
        <b className={icon ? "st-kt" : undefined}>
          {icon}
          {title}
        </b>
        {hint && <span>{hint}</span>}
      </div>
      {children !== undefined && <div className="st-v">{children}</div>}
    </div>
  );
}

const Value = ({ children, mono }: { children: React.ReactNode; mono?: boolean }) => (
  <span className={`st-val${mono ? " mono" : ""}`}>{children}</span>
);

function providerName(opts: ModelOptions | undefined, slug: string): string {
  return opts?.providers.find((p) => p.slug === slug)?.name ?? slug;
}

function BotPage({ bot }: { bot: Bot }) {
  const desktop = useServerMode().mode === "local" && !phonePage();
  const s = useStore();
  const chat = s.chats[bot.name];
  const opts = s.models[bot.name];
  const routines = s.routines[bot.name];
  const model = chat?.model || opts?.current.model || bot.model;
  const provider = chat?.provider || opts?.current.provider || bot.provider;
  const reasoning = chat?.reasoning || opts?.current.reasoning || "";
  // what the route sends for that level, from the same source as the level itself (as the model picker's pill)
  const wire = chat?.reasoning ? chat.reasoningWire : opts?.current.reasoning_wire;
  const offline = bot.status === "offline";
  const info = useBotInfo(bot);
  const picture = usePictureEditor(bot);
  const live = (bot.running || !!chat?.turn) && !offline;

  useEffect(() => {
    if (offline) return;
    if (!s.models[bot.name]) void s.loadModels(bot.name);
    if (!s.routines[bot.name]) void s.loadRoutines(bot.name);
    // fetch once per bot page
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bot.name, offline]);

  return (
    <div className="st-page">
      <div className="be-head" data-testid="bot-head">
        <AvatarEditor bot={bot} ed={picture} />
        <div className="be-id">
          <NameEditor bot={bot} />
          <span className="be-sub">
            <i className={`st-dot ${live ? "working" : bot.status}`} aria-hidden="true" />
            <span className="be-st">{live ? t("bot.working") : statusText(bot.status)}</span>
            {bot.host && <SshMarker bot={bot} full testId="page-ssh" />}
          </span>
          {bot.description && <p className="be-desc">{bot.description}</p>}
          <div className="be-acts">
            <button type="button" className="st-btn" onClick={() => void s.selectBot(bot.name)} data-testid="bot-open-chat">
              {t("set.openChat")}
            </button>
            <PictureActions ed={picture} />
          </div>
        </div>
      </div>
      <BotFacts info={info} />
      {desktop && <SuggestionProfile key={bot.name} bot={bot.name} title={t("sug.title")} />}
      <BotSections key={bot.name} bot={bot} />

      <div className="st-gh">{t("set.profile")}</div>
      <div className="st-grp">
        <Row title={t("set.profileId")} hint={bot.is_default ? t("set.profileDefault") : t("set.profileHere")}>
          <Value mono>{bot.name}</Value>
        </Row>
      </div>

      <div className="st-gh">{t("set.model")}</div>
      <div className="st-grp">
        <Row title={t("set.modelMain")}>
          <Value>
            {model || "—"}
            {provider && <small>{providerName(opts, provider)}</small>}
          </Value>
        </Row>
        <BackupModel key={bot.name} bot={bot} />
        <Row title={t("set.reasoning")} hint={t("set.reasoningHint")}>
          <Value>{reasoningPill(reasoning, wire, opts?.reasoning_levels) || "—"}</Value>
        </Row>
        <Row title={t("set.change")} hint={t("set.changeHint")}>
          <button type="button" className="st-btn" onClick={() => void s.selectBot(bot.name)} disabled={offline}>
            {t("set.changeInChat")}
          </button>
        </Row>
      </div>

      <div className="st-gh">{t("set.work")}</div>
      <div className="st-grp">
        <Row title={t("set.mainChat")} hint={t("set.mainChatHint")}>
          <Value>
            {chat?.loaded ? (chat.messages.length === 1 ? t("set.messages1") : t("set.messages", { n: chat.messages.length })) : "—"}
          </Value>
        </Row>
        <Row title={t("set.routines")} hint={t("set.routinesHint")}>
          <Value>
            {(() => {
              const n = routines?.length ?? info?.routines;
              return n === undefined ? "—" : n === 1 ? t("set.routine1") : t("set.routinesN", { n });
            })()}
          </Value>
        </Row>
        <Row title={t("set.askBefore")} hint={t("set.askBeforeHint")}>
          <Value>{t("set.inHermes")}</Value>
        </Row>
        {!bot.host && <DelegatedFast key={bot.name} scope="bot" bot={bot.name} />}
        <WaitTime key={bot.name} bot={bot} />
        <Row title={t("set.useComputer")} hint={t("set.useComputerHint")}>
          <button type="button" className="st-btn" onClick={() => s.openSettings("computer")} data-testid="bot-computer">
            {t("set.computerOpen")}
          </button>
        </Row>
      </div>
    </div>
  );
}

/** Every bot at a glance: picture, name, status, what it is doing and where it works. It lists every profile on
 *  this computer (management, not the sidebar list); each card says whether the bot is in the sidebar, or adds it. */
function BotsPage() {
  const s = useStore();
  const [q, setQ] = useState("");
  const needle = searchKey(q.trim());
  const bots = needle ? s.bots.filter((b) => matchesSearch(needle, b.display_name, b.name, b.description, b.model)) : s.bots;
  const online = s.bots.filter((b) => b.status === "online").length;
  const working = s.bots.filter((b) => b.running || !!s.chats[b.name]?.turn).length;
  const unlisted = listable(selectUnlisted(s));
  return (
    <div className="st-page st-wide">
      <div className="bots-h">
        <div>
          <b>{t("set.bots")}</b>
          <span>
            {s.bots.length === 1 ? t("set.botsCount1", { online }) : t("set.botsCount", { n: s.bots.length, online })}
            {working > 0 && t("set.botsWorking", { n: working })}
          </span>
        </div>
        <div className="bots-acts">
          {unlisted.length > 0 && (
            <button
              type="button"
              className="st-btn bots-addall"
              data-testid="bots-add-all"
              onClick={() => void addAllToList(getStore(), unlisted.map((b) => b.name), { open: false })}
            >
              {t("set.addAllBots", { n: unlisted.length })}
            </button>
          )}
          <button type="button" className="st-btn bots-new" data-testid="bots-new" onClick={() => window.dispatchEvent(new Event("omher:new-bot"))}>
            {t("set.newBot")}
          </button>
          <input
            type="search"
            className="bots-q"
            placeholder={t("set.findBot")}
            aria-label={t("set.findBot")}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            data-testid="bots-search"
          />
        </div>
      </div>
      <div className="st-grp"><DelegatedFast scope="global" /></div>
      <div className="bots-grid" data-testid="bots-grid">
        {bots.map((b) => (
          <BotCard key={b.name} bot={b} />
        ))}
        {needle && bots.length === 0 && <div className="bots-empty">{t("set.noBotMatch", { q: q.trim() })}</div>}
      </div>
    </div>
  );
}

function BotCard({ bot }: { bot: Bot }) {
  const s = useStore();
  const info = useBotInfo(bot);
  const places = info ? Object.entries(info.places).slice(0, 3) : [];
  const live = bot.running || !!s.chats[bot.name]?.turn;
  const listed = (s.ui.roster ?? []).includes(bot.name);
  const stWord = live ? t("bot.working") : statusText(bot.status);
  return (
    <div className="bot-card-w">
    <button
      type="button"
      className="bot-card"
      onClick={() => s.openSettings(`bot:${bot.name}`)}
      data-testid={`bot-card-${bot.name}`}
    >
      <span className="bc-top">
        <Avatar bot={bot.name} size={AV.lg} />
        <span className="bc-id">
          <b>{bot.display_name}</b>
          <span>
            <i className={`st-dot ${live ? "working" : bot.status}`} aria-hidden="true" />
            <span className="bc-st" title={stWord} data-testid={`bot-status-${bot.name}`}>
              {stWord}
            </span>
            {bot.host ? (
              <SshMarker bot={bot} testId={`card-ssh-${bot.name}`} />
            ) : (
              bot.name !== bot.display_name.toLowerCase() && <code title={bot.name}>{bot.name}</code>
            )}
          </span>
        </span>
      </span>
      {bot.description && <span className="bc-desc">{bot.description}</span>}
      <span className="bc-foot">
        <span className="bc-model">
          <ModelIcon model={bot.model} provider={bot.provider} size={11} />
          {bot.model || "—"}
        </span>
        {places.map(([src, n]) => (
          <span key={src} className="bc-place" title={t("set.placeSessions", { n, place: placeName(src) })}>
            <SourceIcon source={src} size={11} />
            {n}
          </span>
        ))}
      </span>
    </button>
      {listed ? (
        <span className="bc-list in" data-testid={`bot-inlist-${bot.name}`}>
          {t("set.inList")}
        </span>
      ) : (
        <button
          type="button"
          className="bc-list"
          onClick={() => void addToList(getStore(), bot.name, { open: false })}
          aria-label={t("ab.addOf", { name: bot.display_name })}
          data-testid={`bot-addlist-${bot.name}`}
        >
          {t("set.addToList")}
        </button>
      )}
    </div>
  );
}


function NotifySeg() {
  const [on, setOn] = useState(notifyEnabled());
  return (
    <Seg
      small
      label={t("set.notify")}
      value={on ? "on" : "off"}
      options={[
        { value: "on", label: t("set.on") },
        { value: "off", label: t("set.off") },
      ]}
      onChange={(v) => {
        setNotifyEnabled(v === "on");
        setOn(v === "on");
      }}
      testId="notify-seg"
    />
  );
}

function NotifyErrorsSeg() {
  const [on, setOn] = useState(notifyErrorsEnabled());
  return (
    <Seg
      small
      label={t("set.notifyErrors")}
      value={on ? "on" : "off"}
      options={[
        { value: "on", label: t("set.on") },
        { value: "off", label: t("set.off") },
      ]}
      onChange={(v) => {
        setNotifyErrorsEnabled(v === "on");
        setOn(v === "on");
      }}
      testId="notify-errors-seg"
    />
  );
}

function SoundsSeg() {
  const [on, setOn] = useState(soundsEnabled());
  const [vol, setVol] = useState(soundsVolume());
  // the slider saves as it moves (React's onChange is the input event); the preview plays when it is let go: the
  // native change event, which a range fires on release (and per key step), not while dragging
  const range = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const el = range.current;
    if (!el) return;
    const preview = () => void appSounds().preview();
    el.addEventListener("change", preview);
    return () => el.removeEventListener("change", preview);
  }, []);
  return (
    <span className="st-pair">
      <input
        ref={range}
        type="range"
        className="st-range"
        min={0}
        max={100}
        step={5}
        value={vol}
        disabled={!on}
        aria-label={t("sounds.volume")}
        aria-valuetext={`${vol}%`}
        title={`${t("sounds.volume")} ${vol}%`}
        onChange={(e) => {
          const v = Number(e.currentTarget.value);
          setVol(v);
          setSoundsVolume(v);
        }}
        data-testid="sounds-volume"
      />
      <span className="st-range-n" aria-hidden="true" data-testid="sounds-volume-n">
        {vol}%
      </span>
      <button type="button" className="st-btn" disabled={!on} onClick={() => appSounds().preview()} data-testid="sounds-play">
        {t("sounds.play")}
      </button>
      <Seg
        small
        label={t("sounds.title")}
        value={on ? "on" : "off"}
        options={[
          { value: "on", label: t("sounds.on") },
          { value: "off", label: t("sounds.off") },
        ]}
        onChange={(v) => {
          setSoundsEnabled(v === "on");
          setOn(v === "on");
        }}
        testId="sounds-seg"
      />
    </span>
  );
}

/** Settings › General: warn below 5/10/20/50 GB of free disk space, or not at all (src/lib/disk.ts). */
function DiskWarnSeg() {
  const [v, setV] = useState(diskWarn());
  return (
    <Seg
      small
      label={t("disk.setting")}
      value={String(v)}
      options={DISK_WARN_CHOICES.map((n) => ({ value: String(n), label: n ? t("disk.gb", { n }) : t("set.off") }))}
      onChange={(x) => {
        setV(Number(x));
        setDiskWarn(Number(x));
      }}
      testId="set-disk-warn"
    />
  );
}

/** Settings › General: warn when another app keeps a CPU core busy for over a minute (src/lib/cpu.ts). On by default. */
function CpuWarnToggle() {
  const [on, setOn] = useState(cpuWarn());
  return (
    <Toggle
      on={on}
      label={t("cpu.setting")}
      onChange={(v) => {
        setOn(v);
        setCpuWarn(v);
      }}
      testId="set-cpu-warn"
    />
  );
}

/** Settings › General › Sidebar: the sidebar's details cards open on hover (default) or only on a click. */
function HoverCardsToggle() {
  const on = useHoverCards();
  return <Toggle on={on} label={t("set.hoverCards")} onChange={setHoverCards} testId="set-hover-cards" />;
}

function TasksBarToggle() {
  const tk = useTasks();
  return <Toggle on={tk.bar} label={t("tasks.barSetting")} onChange={setBar} testId="set-tasks-bar" />;
}

function CloseSeg() {
  const [hide, setHide] = useState(closeHides());
  return (
    <Seg
      small
      label={t("win.close")}
      value={hide ? "tray" : "quit"}
      options={[
        { value: "tray", label: t("win.closeTray") },
        { value: "quit", label: t("win.closeQuit") },
      ]}
      onChange={(v) => {
        setCloseHides(v === "tray");
        setHide(v === "tray");
      }}
      testId="window-close-seg"
    />
  );
}

function AwakeToggle() {
  const [on, setOn] = useState(awakeEnabled());
  return (
    <Toggle
      on={on}
      label={t("awake.title")}
      onChange={(v) => {
        setAwakeEnabled(v);
        setOn(v);
      }}
      testId="set-awake"
    />
  );
}

function AutostartToggle() {
  const [on, setOn] = useState(false);
  const [supported, setSupported] = useState(true);
  const [busy, setBusy] = useState(true);
  const [err, setErr] = useState("");
  const liveRef = useRef(true);
  const reqSeqRef = useRef(0);
  useEffect(() => {
    liveRef.current = true;
    const seq = ++reqSeqRef.current;
    void getAutostart()
      .then((st) => {
        if (!liveRef.current || reqSeqRef.current !== seq) return;
        setOn(st.enabled);
        setSupported(st.supported);
      })
      .catch((e) => {
        if (!liveRef.current || reqSeqRef.current !== seq) return;
        setSupported(false);
        setErr(String((e as { message?: string })?.message ?? e));
      })
      .finally(() => {
        if (liveRef.current && reqSeqRef.current === seq) setBusy(false);
      });
    return () => {
      liveRef.current = false;
    };
  }, []);
  return (
    <div className="st-v">
      <Toggle
        on={on}
        disabled={!supported || busy}
        label={t("autostart.title")}
        onChange={(v) => {
          if (busy || !supported) return;
          const seq = ++reqSeqRef.current;
          setBusy(true);
          setErr("");
          void setAutostart(v)
            .then((st) => {
              if (!liveRef.current || reqSeqRef.current !== seq) return;
              setOn(st.enabled);
              setSupported(st.supported);
            })
            .catch((e) => {
              if (!liveRef.current || reqSeqRef.current !== seq) return;
              setErr(String((e as { message?: string })?.message ?? e));
            })
            .finally(() => {
              if (liveRef.current && reqSeqRef.current === seq) setBusy(false);
            });
        }}
        testId="set-autostart"
      />
      {err && <span className="st-err" role="alert">{err}</span>}
    </div>
  );
}

function GeneralPage() {
  const s = useStore();
  const h = s.hello;
  const remote = useServerMode().mode === "remote";
  const local = useComponentUpdates("settings");
  return (
    <div className="st-page">
      <div className="st-gh st-gh0">{t("set.appearance")}</div>
      <Appearance />
      <div className="st-grp st-grp-lang">
        <Row title={t("lang.title")} hint={t("lang.hint")}>
          <Seg
            small
            label={t("lang.title")}
            value={s.ui.lang}
            onChange={(v) => s.setLanguage(v as Lang)}
            options={LANGS.map((l) => ({ value: l, label: LANG_NAMES[l] }))}
            testId="language"
          />
        </Row>
      </div>
      <div className="st-gh">{t("set.notifications")}</div>
      <div className="st-grp">
        <Row title={t("set.notify")} hint={t("set.notifyHint")}>
          <NotifySeg />
        </Row>
        <Row title={t("set.notifyErrors")} hint={t("set.notifyErrorsHint")}>
          <NotifyErrorsSeg />
        </Row>
        <Row title={t("sounds.title")} hint={t("sounds.hint")}>
          <SoundsSeg />
        </Row>
        <Row title={t("disk.setting")} hint={t("disk.settingHint")}>
          <DiskWarnSeg />
        </Row>
        <Row title={t("cpu.setting")} hint={t("cpu.settingHint")}>
          <CpuWarnToggle />
        </Row>
        <PushSettingsRows />
      </div>
      <div className="st-gh">{t("set.sidebar")}</div>
      <div className="st-grp">
        <Row title={t("tasks.barSetting")} hint={t("tasks.barSettingHint")}>
          <TasksBarToggle />
        </Row>
        <Row title={t("set.hoverCards")} hint={t("set.hoverCardsHint")}>
          <HoverCardsToggle />
        </Row>
      </div>
      <div className="st-gh">{t("set.system")}</div>
      <div className="st-grp" data-testid="set-system">
        <Row title={t("autostart.title")} hint={t("autostart.hint")}>
          <AutostartToggle />
        </Row>
        <Row title={t("win.close")} hint={t(isMacPlatform() ? "win.closeHint" : "win.closeHintOther")}>
          <CloseSeg />
        </Row>
        <Row title={t("awake.title")} hint={t("awake.hint")}>
          <AwakeToggle />
        </Row>
      </div>
      <div className="st-gh">{t("set.keyboard")}</div>
      <div className="st-grp" data-testid="shortcuts">
        {SHORTCUTS.map(([keys, what]) => (
          <Row key={what} title={t(what)}>
            <Value>
              <kbd className="st-kbd">{keys}</kbd>
            </Value>
          </Row>
        ))}
      </div>
      <div className="st-gh">{t("upd.row")}</div>
      <div className="st-grp">
        <UpdatesRow />
        {!remote && <ComponentUpdateRow id="omh" title={t("upd.omh")} row={local.omh} />}
        {!remote && <ComponentUpdateRow id="hermes" title={t("upd.hermes")} row={local.hermes} />}
      </div>
      <div className="st-gh">omher</div>
      <div className="st-grp">
        <WhatsNewRow />
        <ReportRow />
        <FeedbackRow />
        <TraceRow />
      </div>
      <div className="st-gh">Hermes</div>
      <div className="st-grp">
        <Row title={t("set.hermesHome")}>
          <Value mono>{h?.hermes.home ?? "—"}</Value>
        </Row>
        {remote && (
          <Row title={t("set.hermesVersion")}>
            <Value>{h?.hermes.version ?? "—"}</Value>
          </Row>
        )}
        <Row title={t("set.connection")} hint={h?.bridge === "mock" ? t("set.testBridge") : undefined}>
          <Value>
            <i className={`st-dot ${s.conn === "open" ? "online" : "offline"}`} aria-hidden="true" />
            {s.conn === "open" ? t("bot.online") : s.conn === "connecting" ? t("bot.connecting") : t("bot.offline")}
          </Value>
        </Row>
      </div>
      <ServerBlock />
      <WslBlock />
      <RemoteMachines />
    </div>
  );
}

/** Settings › General: omher's version and Check for updates (the update controller of the sidebar's user row). */
function UpdatesRow() {
  const u = useUpdates();
  const ctl = updates();
  const m = u.main;
  const n = u.note;
  const line =
    n.k === "checking"
      ? t("upd.checking")
      : n.k === "latest"
        ? t("upd.latest")
        : n.k === "checkFailed"
          ? t("upd.checkFailed", { error: n.error })
          : m.k === "found"
            ? u.stale ? "" : t("upd.rowFound", { version: m.update.version })
            : m.k === "downloading"
              ? m.total
                ? t("upd.downloadingPct", { n: Math.min(100, Math.floor((m.done / m.total) * 100)) })
                : t("upd.downloading")
              : m.k === "ready"
                ? t(m.atQuit ? "upd.atQuitTip" : "upd.rowReady", { version: m.update.version })
                : m.k === "restarting"
                  ? t("upd.rowRestarting", { version: m.update.version })
                  : m.k === "waiting"
                    ? t("upd.rowWaiting", { version: m.update.version })
                    : m.k === "installed"
                      ? t("upd.rowInstalled", { version: m.update.version })
                      : m.k === "failed"
                        ? m.error
                        : "";
  // while an update is on its way (downloading, ready, restarting, installed) a check could change nothing
  const held = busy(m);
  const version = m.k === "none" ? u.lastAvailable : m.update.version;
  const notes = version ?? u.current;
  return (
    <div className="st-row st-component" data-testid="set-update-omher">
      <div className="st-k">
        <b>omher</b>
        <span>{t("upd.rowHint", { version: u.current ?? "—" })}</span>
        {version && (m.k === "none" || u.stale) && (
          <span>{t(u.stale ? "upd.previous" : "upd.available", { version })}</span>
        )}
        {line && (
          <span className={n.k === "checkFailed" || m.k === "failed" ? "upd-component-error" : undefined} data-testid="set-update-note" aria-live="polite">
            {line}
          </span>
        )}
        {u.stale && <span>{t("upd.stale")}</span>}
        {!line && !version && u.checkedAt !== null && !u.stale && <span>{t("upd.current")}</span>}
        <span>{lastCheck(u.checkedAt)}</span>
      </div>
      <div className="st-component-actions">
        <button type="button" className="st-btn" data-testid="set-update-check" disabled={n.k === "checking" || held || !updateHost()} onClick={() => void ctl.checkNow()}>
          {t("upd.checkNow")}
        </button>
        {notes && (
          <button type="button" className="upd-link" onClick={() => void openExternal(releaseUrl(notes))}>
            {t("upd.notes")}
          </button>
        )}
      </div>
    </div>
  );
}

function ComponentUpdateRow({ id, title, row }: { id: ComponentId; title: string; row: ComponentRow }) {
  const disabled = row.status === "disabled";
  return (
    <div className="st-row st-component" data-testid={`set-update-${id}`}>
      <div className="st-k">
        <b>{title}</b>
        <ComponentDetails id={id} row={row} />
        <span>{lastCheck(row.checkedAt)}</span>
        <div className="st-component-background">
          <Toggle
            on={row.background}
            disabled={disabled && !row.background}
            onChange={(on) => setBackground(id, on)}
            label={t("upd.backgroundFor", { name: title })}
            testId={`set-update-background-${id}`}
          />
          {t("upd.background")}
        </div>
      </div>
      <div className="st-component-actions">
        <button type="button" className="st-btn" data-testid={`set-update-check-${id}`} disabled={disabled || row.checking} onClick={() => void checkComponent(id)}>
          {t(row.checking ? "upd.checking" : "upd.checkNow")}
        </button>
        <ComponentLinks id={id} row={row} />
      </div>
    </div>
  );
}

/** Settings › General: re-open the bundled What's new dialog for this version of omher. */
function WhatsNewRow() {
  const u = useUpdates();
  const version = u.current ?? BUNDLED_VERSION;
  return (
    <Row title={t("wn.row")} hint={t("wn.rowHint", { version })}>
      <button type="button" className="st-btn" data-testid="whats-new-open" onClick={() => openWhatsNew(version)}>
        {t("wn.open")}
      </button>
    </Row>
  );
}

/** Settings › General: Report a problem (rule 65), the dialog that shows the new issue's text before it opens. */
function ReportRow() {
  const open = useReportOpen();
  // leaving Settings › General closes the dialog: it does not come back open with the page
  useEffect(() => () => closeReport(), []);
  return (
    <Row title={t("report.row")} hint={t("report.rowHint")}>
      <button type="button" className="st-btn" data-testid="report-open" onClick={openReport}>
        {t("report.open")}
      </button>
      {open && <ReportDialog onClose={closeReport} />}
    </Row>
  );
}

const FEEDBACK_URL = "https://github.com/rlaope/oh-my-hermes/issues";

/** Settings › General: direct link to GitHub Issues for feature suggestions and feedback. */
function FeedbackRow() {
  return (
    <Row title={t("feedback.row")} hint={t("feedback.rowHint")}>
      <button type="button" className="st-btn" data-testid="feedback-open" onClick={() => void openExternal(FEEDBACK_URL)}>
        {t("feedback.open")}
      </button>
    </Row>
  );
}

const two = (n: number) => String(n).padStart(2, "0");

/** Settings › General: the input trace (rule 65), off by default, and Copy trace. */
function TraceRow() {
  const st = useSyncExternalStore(onTrace, traceState, traceState);
  const [copied, setCopied] = useState<number | null>(null);
  const until = st.until === null ? "" : `${two(new Date(st.until).getHours())}:${two(new Date(st.until).getMinutes())}`;
  const status = st.on ? t("trace.onUntil", { time: until, n: st.count }) : st.expired ? t("trace.expired", { n: st.count }) : st.count ? t("trace.kept", { n: st.count }) : "";
  const copy = () => {
    const lines = traceLines();
    void navigator.clipboard.writeText(lines.join("\n")).then(() => setCopied(lines.length), () => setCopied(null));
  };
  return (
    <Row title={t("trace.row")} hint={t("trace.rowHint")}>
      <span className="st-pair st-trace">
        {status && (
          <span className="st-upd-note" data-testid="trace-status" aria-live="polite">
            {status}
          </span>
        )}
        <button type="button" className="st-btn" data-testid="trace-copy" disabled={!st.count} onClick={copy} onBlur={() => setCopied(null)}>
          {copied === null ? t("trace.copy") : t("trace.copied", { n: copied })}
        </button>
        <Toggle on={st.on} label={t("trace.row")} onChange={(v) => setTrace(v)} testId="set-trace" />
      </span>
    </Row>
  );
}

/** Remote-only mode (rule 47): the server omher uses, Change server (the gate's Connect form) and Use this computer. */
function ServerBlock() {
  const m = useServerMode();
  const [leaving, setLeaving] = useState(false);
  const [err, setErr] = useState("");
  if (m.mode !== "remote") return null;
  const leave = async () => {
    setLeaving(true);
    setErr("");
    try {
      await (await gateShell())?.remoteLeave?.();
      // this computer's bridge starts again (or the install screen shows if Hermes is missing here)
      window.location.reload();
    } catch (e) {
      setErr(String(e));
      setLeaving(false);
    }
  };
  return (
    <div data-testid="server-block">
      <div className="st-gh">{t("remote.server")}</div>
      <div className="st-grp">
        <Row title={serverLabel(m)} hint={t("remote.serverHint")}>
          <Value mono>
            <span data-testid="server-host">{m.host}</span>
          </Value>
        </Row>
        <Row title={t("remote.change")}>
          <button type="button" className="st-btn" onClick={openChangeServer} data-testid="server-change">
            {t("remote.change")}
          </button>
        </Row>
        <Row title={t("remote.useHere")} hint={t("remote.leaveHint")}>
          <button type="button" className="st-btn" disabled={leaving} onClick={() => void leave()} data-testid="server-leave">
            {t("remote.useHere")}
          </button>
        </Row>
      </div>
      {err && (
        <p className="peer-warn" role="alert">
          {err}
        </p>
      )}
    </div>
  );
}

/** Windows opt-in WSL2 backend (rule 136): invisible outside Windows without WSL2 distros. */
function WslBlock() {
  const m = useServerMode();
  const [distros, setDistros] = useState<{ name: string; version: number; state: string; default: boolean }[]>([]);
  const [selected, setSelected] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  useEffect(() => {
    if (m.mode === "remote") return;
    let alive = true;
    void gateShell()
      .then((s) => s?.wslList?.() ?? [])
      .then((list) => {
        if (!alive) return;
        setDistros(list);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [m.mode]);

  const v2 = useMemo(() => distros.filter((d) => d.version === 2), [distros]);
  useEffect(() => {
    if (selected && v2.some((d) => d.name === selected)) return;
    const initial = (m.mode === "wsl" && m.distro) || v2.find((d) => d.default)?.name || v2[0]?.name || "";
    setSelected(initial);
  }, [m.mode, m.distro, selected, v2]);

  if (m.mode === "remote") return null;
  if (m.mode !== "wsl" && v2.length === 0) return null;

  const connect = async () => {
    if (!selected || busy) return;
    setBusy(true);
    setErr("");
    try {
      const sh = await gateShell();
      const probe = await sh?.wslProbe?.(selected);
      if (probe && !probe.ok) {
        setErr(probe.error || t("wsl.notFound", { distro: selected }));
        setBusy(false);
        return;
      }
      await sh?.wslUse?.(selected);
      window.location.reload();
    } catch (e) {
      setErr(String(e));
      setBusy(false);
    }
  };

  const leave = async () => {
    if (busy) return;
    setBusy(true);
    setErr("");
    try {
      await (await gateShell())?.wslLeave?.();
      window.location.reload();
    } catch (e) {
      setErr(String(e));
      setBusy(false);
    }
  };

  return (
    <div data-testid="wsl-block">
      <div className="st-gh">{t("wsl.section")}</div>
      <div className="st-grp">
        {m.mode === "wsl" && (
          <Row title={t("wsl.activeBadge", { distro: m.distro || "" })} hint={t("wsl.distroHint")}>
            <Value mono>
              <span data-testid="wsl-active-distro">{m.distro}</span>
            </Value>
          </Row>
        )}
        {v2.length > 0 && (
          <Row title={t("wsl.distro")} hint={t("wsl.switchHint")}>
            <span className="st-row-ctl">
              <select
                className="st-sel"
                value={selected}
                disabled={busy}
                data-testid="wsl-settings-select"
                onChange={(e) => {
                  setSelected(e.target.value);
                  setErr("");
                }}
              >
                {distros.map((d) => (
                  <option key={d.name} value={d.name} disabled={d.version !== 2}>
                    {d.name} ({d.version === 2 ? t("wsl.v2Badge") : t("wsl.v1Badge")})
                  </option>
                ))}
              </select>
              <button
                type="button"
                className="st-btn"
                disabled={busy || !selected || (m.mode === "wsl" && selected === m.distro)}
                onClick={() => void connect()}
                data-testid="wsl-settings-connect"
              >
                {t("wsl.connect")}
              </button>
            </span>
          </Row>
        )}
        {m.mode === "wsl" && (
          <Row title={t("wsl.useWindows")} hint={t("wsl.leaveHint")}>
            <button type="button" className="st-btn" disabled={busy} onClick={() => void leave()} data-testid="wsl-settings-leave">
              {t("wsl.useWindows")}
            </button>
          </Row>
        )}
      </div>
      {err && (
        <p className="peer-warn" role="alert" data-testid="wsl-settings-error">
          {err}
        </p>
      )}
    </div>
  );
}
