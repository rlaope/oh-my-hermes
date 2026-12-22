import { clippedTitle } from "../ui/clippedTitle";
// Main column for a SESSIONS entry: a header (agent mark, the session's name, the agent and folder, status, the
// Terminal toggle and the model button) above either the chat (the bot chat's own Timeline and Composer, fed by
// the agent's structured mode) or the agent's terminal. A New session (draft) is a chat that has not started, on the
// agent picked in the SESSIONS + menu: its composer shows that agent read-only and, under it, the folder chip; the
// first message starts the agent there (Start, for an agent that opens in its terminal). After that the folder is
// read-only too. A chat agent's composer takes files as the bot chat's does (paste, the + menu, a drop on the chat),
// in a draft too; a file dropped or pasted on a terminal is saved and its path typed at the prompt. A TERMINALS session
// can split with up to three others on any side (SplitView: ⌘D / ⌘⇧D in its terminal, or a TERMINALS row dragged onto it).
// Its header drags (splitDrag.ts): onto its own terminal it merges with the next session of its folder, in a split it
// moves the focused pane as its grip does; the header's x closes the focused pane, or the session on its own as its
// row's x does.
import { memo, useEffect, useMemo, useRef, useState, useSyncExternalStore, type PointerEvent, type ReactNode } from "react";
import "./phone-head.css";
import { getStore, selectAsks, useStore, type Chat, type OutFile, type Ui } from "../state/store";
import { useResolvedTheme } from "../app/theme";
import { Timeline } from "../chat/parts/Timeline";
import { LostTurnBlock } from "../chat/parts/LostTurnBlock";
import { Composer } from "../chat/parts/Composer";
import { CheckIcon } from "../chat/model/CheckIcon";
import { Seg } from "../chat/model/Seg";
import "../chat/model/model.css";
import { ArrowUp, ChatIcon, ChevronDown, CloseIcon, ModelIcon, Popover, SearchIcon, TerminalIcon } from "../ui";
import { composing } from "../lib/ime";
import { levelLabel, levelOptions, modeHint, modeLabel, modesOf, usageText } from "./controls";
import { ownSetting } from "./ownSetting";
import type { Bot } from "../lib/protocol";
import { AgentMark } from "./AgentMark";
import { fgName, TermRowMark } from "./TermRowMark";
import { SessionFace } from "./SessionFace";
import { agentDef, agentLabel, continues, GONE, isCustom, isGone, isShell, STOPS_BACKGROUND, draftOpen, folderChoices, folderName, hermesOnly, missingNote, opensAs, parentPath, sessionMode, termFallbackName, termMarkAgent, terminalNote, termStatus, tildePath, type AgentId, type OpenAs, type SessionRec, type Unseen } from "./agents";
import { countRender, flowingShown, termActs, useTermFace } from "./termActivity";
import { TermChat } from "./TermChat";
import { convChatRef, learns } from "./termConv";
import { useAgentState } from "./agentState";
import { usePendingRequests } from "./termShare";
import { pickTitle } from "./titles";
import { t as tr, tx, type Key } from "../i18n";
import { windowWatched } from "../lib/notify";
import { getSessions, useSessions, type ModelOption, type SessionsState } from "./sessions";
import { FindBar } from "./term/find-bar";
import { TermKeys } from "./term/TermKeys";
import { isTouchPhone, useNarrow } from "../app/narrow";
import { useKeyboardInset } from "../app/keyboard";
import { FIND_EVENT, type FindRequest } from "./term/engine-find";
import { askCloseRow, sessionAccountSuffix } from "./SessionsSection";
import { isRemote } from "./rterm";
import { MachineGlyph } from "./RemoteTerm";
import { PanelToggle } from "../chat/parts/PanelButton";
import { useSessionRuns, workingSubagents } from "./SessionPlans";
import { waitingSubs } from "../chat/activity/Subagents";
import { subagentEnded } from "../state/store";
import { useAccounts } from "../settings/accounts/useAccounts";
import { t } from "../i18n";
import { wireFileDrop, isWindows } from "../terminal/terms";
import { isMac } from "../app/shortcuts";
import { closeLone, leaveSplit, pressPane, SplitView, splitWith, useSplit, useSplitKeys } from "./SplitView";
import { getSplit, groupOf } from "./splitState";
import { mergePartner, mergeTargetAt, pressToSplit } from "./splitDrag";
import { isCopyLinkKey, LINK_COPIED_EVENT } from "./termLink";
import { TermShareCards } from "./TermShareCard";
import { phonePage, useServerMode } from "../app/remote";

const STATUS: Record<string, Key> = { starting: "ss.starting", running: "ss.running", exited: "ss.ended", failed: "ss.couldNotStart" };

/** Agents whose count of what is left in the background holds their background subagents (Claude Code's
 *  `background_tasks_changed` lists them beside its background commands). OmO counts commands only. */
const COUNTS_BACKGROUND_SUBAGENTS: readonly AgentId[] = ["claude"];

// Each split pane and paused preview follows the frame's look independently of chat traffic.
function useTerminalUi() {
  const store = getStore();
  const ui = () => store.getState().ui;
  return useSyncExternalStore(store.subscribeView, ui, ui);
}

function StartingDock() {
  return <div className="term-dock" aria-hidden="true"><div className="term-keybar" /></div>;
}

function TerminalPane({ rec, splits, aside, noKeys }: { rec: SessionRec; splits?: boolean; aside?: boolean; noKeys?: boolean }) {
  countRender("TerminalPane");
  const ui = useTerminalUi();
  const box = useRef<HTMLDivElement>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const mode = useResolvedTheme(ui.theme);
  // Cmd/Ctrl+F in this terminal: the engine says so with an event, the bar opens for that terminal only
  const [find, setFind] = useState<FindRequest | null>(null);
  useEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const on = (e: Event) => setFind((e as CustomEvent<FindRequest>).detail);
    el.addEventListener(FIND_EVENT, on);
    return () => el.removeEventListener(FIND_EVENT, on);
  }, []);
  // A file dropped on the terminal, or a picture pasted there, is saved and its path typed at the prompt (as a
  // system terminal types a dropped file's path). Plain text pastes stay xterm's own. The bottom panel's panes use the
  // same wiring (terminal/terms.ts).
  useEffect(() => {
    const el = wrap.current;
    if (!el) return;
    return wireFileDrop(el, (files) => void getSessions().dropOnTerminal(rec.id, files, isWindows()));
  }, [rec.id]);
  // the split keys in a TERMINALS terminal (⌘D, ⌘⇧D, ⌘W, ⌘⌥arrows...; SplitView), taken before xterm
  useSplitKeys(wrap, rec.id, !!splits);
  // ⌘⇧C (Alt+Shift+C off macOS) in a TERMINALS terminal: its link to the clipboard. Taken before xterm.
  useEffect(() => {
    const el = wrap.current;
    if (!el || !splits) return;
    const on = (e: KeyboardEvent) => {
      if (composing(e) || !isCopyLinkKey(e, isMac())) return;
      e.preventDefault();
      e.stopPropagation();
      if (!e.repeat) void getSessions().copyLink(rec.id);
    };
    el.addEventListener("keydown", on, true);
    return () => el.removeEventListener("keydown", on, true);
  }, [rec.id, splits]);
  // a copied link says so on the terminal for a moment (the row menu's Copy link too, while this one shows)
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | null = null;
    const on = (e: Event) => {
      if ((e as CustomEvent<string>).detail !== rec.id) return;
      setCopied(true);
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => setCopied(false), 1600);
    };
    window.addEventListener(LINK_COPIED_EVENT, on);
    return () => {
      window.removeEventListener(LINK_COPIED_EVENT, on);
      if (timer) clearTimeout(timer);
    };
  }, [rec.id]);
  const [scrolledUp, setScrolledUp] = useState(false);
  useEffect(() => {
    if (!box.current) return;
    const stopAttach = getSessions().attach(rec.id, box.current, mode);
    const stopScroll = getSessions().watchScrollUp(rec.id, setScrolledUp);
    return () => {
      stopScroll();
      stopAttach();
    };
    // re-attach only when the session changes; theme changes go through setLook below
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rec.id]);
  // the colour set too: omher's own terminal theme follows it
  const palette = ui.look.palette;
  const narrow = useNarrow();
  useEffect(() => {
    getSessions().setLook(mode, narrow);
  }, [mode, palette, narrow]);
  const dock = !noKeys && narrow && !aside && ui.session === rec.id;
  const keys = dock && rec.status === "running";
  const lift = useKeyboardInset(keys);
  return (
    <>
      <div className="term-wrap" ref={wrap} data-testid="terminal" data-session={rec.id}>
        <div className="term-box" ref={box} />
        {find && <FindBar req={find} onClose={() => setFind(null)} />}
        {copied && (
          <div className="tlink-copied" role="status" data-testid="term-link-copied">
            {t("tlink.copied")}
          </div>
        )}
        {narrow && !aside && scrolledUp && (
          <button
            type="button"
            className="term-jump-bottom"
            onClick={() => getSessions().scrollToBottom(rec.id)}
            data-testid="term-scroll-bottom"
            aria-label={t("tl.jump")}
          >
            <svg className="ic" viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M4 6l4 4 4-4" />
            </svg>
            <span>{t("tl.jump")}</span>
          </button>
        )}
        {!aside && <TermShareCards sessionId={rec.id} title={pickTitle(rec, termFallbackName(rec, getSessions().getState().agents, narrow)).title} />}
      </div>
      {dock && rec.status === "starting" && <StartingDock />}
      {keys && <TermKeys id={rec.id} wrap={wrap} lift={lift} />}
    </>
  );
}

function ChatPane({ rec, chatKey }: { rec: SessionRec; chatKey: string }) {
  const s = useStore();
  const ss = useSessions();
  const chat = s.chats[chatKey];
  // files go to a chat agent; an oh-my-hermes session's chat is Hermes', which takes files in a bot's main chat only
  const takesFiles = (ss.agents?.find((a) => a.id === rec.agent)?.mode ?? agentDef(rec.agent).mode) === "chat";
  const label = agentLabel(rec.agent, ss.agents);
  const ended = isEnded(rec);
  // The bot chat's parts take a Bot: this session's chat stands in for one. An agent that ended before it named a
  // model (an old version that never answered in chat mode) gets no "pick a model" hint: its end says why.
  const bot: Bot = {
    name: chatKey,
    display_name: label,
    is_default: false,
    // DeepSeek Harness keeps its model in its own app and its headless stream names none: nothing to pick here
    model: rec.model || (rec.agent === "dsh" ? "dsh" : ended ? label : ""),
    provider: "",
    description: "",
    status: rec.status === "running" ? "online" : rec.status === "starting" ? "starting" : "offline",
    running: !!chat?.turn,
  };
  const offlineText = rec.paused
    ? tr("ss.isPaused", { agent: label })
    : rec.status === "failed"
      ? tr("ss.agentCouldNotStart", { agent: label })
      : rec.status === "starting"
        ? tr("ss.startingAgent", { agent: label })
        : tr("ss.hasEnded", { agent: label });
  // one element per chat: the bubbles are memoized on it
  const face = useMemo(() => <SessionFace chatKey={chatKey} size={28} />, [chatKey]);
  return (
    <div className="pane ss-chat" data-pane={chatKey} data-testid="session-chat">
      <Timeline
        bot={bot}
        face={face}
        connectionNotice={false}
        onEditLast={ss.live[rec.id]?.rewind && rec.status === "running" && !chat?.turn ? () => void getSessions().rewind(rec.id) : undefined}
      />
      {rec.paused ? <Paused rec={rec} /> : ended && <Ended rec={rec} />}
      {/* a Hermes folder chat whose turn Hermes lost when it stopped mid-turn: paused until the person discards it */}
      {rec.bot && chatKey.startsWith(`fold:${rec.bot}:`) && (
        <LostTurnBlock bot={rec.bot} session={chatKey.slice(`fold:${rec.bot}:`.length)} name={label} chat={chat} offline={rec.status !== "running"} />
      )}
      <OwnApprovals agent={rec.agent} />
      <Composer
        key={chatKey}
        bot={bot}
        running={!!chat?.turn}
        asking={selectAsks(s).some((a) => a.bot === chatKey)}
        offline={rec.status !== "running"}
        offlineText={offlineText}
        onSend={(t) => void getSessions().send(rec.id, t)}
        onSendFiles={takesFiles ? (t, files) => getSessions().sendFiles(rec.id, t, files) : undefined}
        onStop={() => void getSessions().interrupt(rec.id)}
        commands={ss.live[rec.id]?.commands?.length ? ss.live[rec.id]!.commands : undefined}
        tools={
          <>
            {modesOf(rec.agent).length > 0 && <SessionMode rec={rec} />}
            <AgentFixed agent={rec.agent} />
          </>
        }
        foot={<Context rec={rec} />}
      />
    </div>
  );
}

const HomeIcon = ({ size = 14 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" aria-hidden="true">
    <path d="M4 10.5 12 4l8 6.5V19a1 1 0 0 1-1 1h-4.5v-5.5h-5V20H5a1 1 0 0 1-1-1z" />
  </svg>
);

const FolderIcon = ({ size = 13 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
    <path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h4.4l2 2h8.6A1.5 1.5 0 0 1 21 9.5v8a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5z" />
  </svg>
);

/** A person's own agent (Settings › Agents): one quiet line, once per session view, that its approval cards are the
 *  ones the agent itself asks for. omher cannot add asks to an agent it does not know. */
function OwnApprovals({ agent }: { agent: AgentId }) {
  useSessions(); // a row the look-up sends later shows the line then
  if (!isCustom(agent)) return null;
  return (
    <div className="ss-own" role="note" data-testid="session-own-approvals">
      {tr("ss.ownApprovals")}
    </div>
  );
}

/** The session's agent in the composer row, read-only (a draft's agent is changed from the SESSIONS + menu). */
function AgentFixed({ agent }: { agent: AgentId }) {
  const label = agentLabel(agent, useSessions().agents);
  return (
    <span className="ss-pick ro" data-testid="session-agent-fixed">
      <AgentMark agent={agent} size={14} />
      <span className="ss-pick-n" onPointerEnter={clippedTitle}>{label}</span>
    </span>
  );
}

/** How a New session opens, a quiet two-word choice beside the agent: Chat (omher's own chat) or Terminal (the agent's
 *  own program in a terminal). The picked word is gray, the other plain; one the agent does not have is dimmed and its
 *  tooltip says why. The pick is remembered per agent. */
function OpenPick({ rec, way }: { rec: SessionRec; way: OpenAs }) {
  const ss = useSessions();
  const has = opensAs(rec.agent, ss.agents);
  const label = agentLabel(rec.agent, ss.agents);
  const tip = (w: OpenAs): string =>
    has[w]
      ? w === "chat"
        ? t("ss.open.chatTip")
        : t("ss.open.terminalTip", { agent: label })
      : w === "terminal"
        ? t(rec.agent === "dsh" ? "ss.open.noTermDsh" : "ss.open.noTermHermes")
        : t("ss.open.noChat", { agent: label });
  return (
    <span className="ss-way" role="radiogroup" aria-label={t("ss.open.label")} data-testid="session-way">
      {(["chat", "terminal"] as const).map((w) => (
        <button
          key={w}
          type="button"
          role="radio"
          className={`ss-way-o${way === w ? " on" : ""}`}
          aria-checked={way === w}
          aria-disabled={!has[w] || undefined}
          // one Tab stop for the pair; the arrow keys move between the two, as in any radio group
          tabIndex={way === w ? 0 : -1}
          title={tip(w)}
          onClick={() => {
            if (has[w]) getSessions().setOpen(rec.id, w);
          }}
          onKeyDown={(e) => {
            if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)) return;
            e.preventDefault();
            const other = w === "chat" ? "terminal" : "chat";
            // the focus moves even to a way the agent lacks, so its reason can be read; only one it has is picked
            // (picking Chat then hands the focus to the box, as a click on Chat does)
            e.currentTarget.parentElement?.querySelector<HTMLButtonElement>(`[data-testid=session-way-${other}]`)?.focus();
            if (has[other]) getSessions().setOpen(rec.id, other);
          }}
          data-testid={`session-way-${w}`}
        >
          {t(w === "chat" ? "ss.open.chat" : "ss.open.terminal")}
        </button>
      ))}
    </span>
  );
}

/** The line under a session's composer: the folder (and the account it runs as). A draft's folder is a menu:
 *  the recent folders, Choose folder… (the native dialog) and the home folder. Started, it is read-only. */
function Context({ rec, account }: { rec: SessionRec; account?: string }) {
  const ss = useSessions();
  const [open, setOpen] = useState(false);
  const draft = rec.status === "draft";
  const name = rec.cwd ? folderName(rec.cwd) : t("sessions.findingHome");
  const as = draft ? account : rec.startedAs;
  const pick = (cwd: string) => {
    setOpen(false);
    getSessions().setDraft(rec.id, { cwd });
  };
  const choose = async () => {
    setOpen(false);
    await getSessions().chooseFolder(rec.id);
  };
  const { recent, home } = folderChoices(ss.recent, ss.home);
  const row = (cwd: string, label: string, testid: string, icon?: ReactNode, path = true) => {
    const on = cwd === rec.cwd;
    return (
      <button key={`${testid}:${cwd}`} type="button" className={`ss-item${on ? " on" : ""}`} title={cwd} aria-pressed={on} onClick={() => pick(cwd)} data-testid={testid}>
        <span className="ss-ic">{icon}</span>
        <span className="ss-n">{label}</span>
        {path && <span className="ss-path">{parentPath(tildePath(cwd, ss.home)) || tildePath(cwd, ss.home)}</span>}
        <span className="ss-ck">{on && <CheckIcon />}</span>
      </button>
    );
  };
  return (
    <div className="ss-ctx" data-testid="session-context">
      {draft ? (
        <span className="ss-chip-w">
          <button
            type="button"
            className="ss-chip"
            title={rec.cwd || undefined}
            aria-label={`${t("sessions.folder")}: ${name}`}
            aria-haspopup="dialog"
            aria-expanded={open}
            disabled={!rec.cwd}
            onClick={() => setOpen((v) => !v)}
            data-testid="session-folder"
          >
            <FolderIcon />
            <span className="ss-chip-n">{name}</span>
            <ChevronDown />
          </button>
          <Popover open={open} onClose={() => setOpen(false)} side="top" align="left" width={280} label={t("sessions.folder")} className="ss-dpop">
            <div data-testid="session-folder-menu">
              {recent.length > 0 && <div className="ss-h">{t("sessions.recent")}</div>}
              {recent.map((cwd) => row(cwd, folderName(cwd), "session-recent"))}
              {recent.length > 0 && <div className="ss-sep" />}
              <button type="button" className="ss-item" onClick={() => void choose()} data-testid="session-choose">
                <span className="ss-ic">
                  <FolderIcon size={14} />
                </span>
                <span className="ss-n">{t("sessions.choose")}</span>
              </button>
              {home && row(home, t("sessions.home"), "session-home", <HomeIcon />, false)}
            </div>
          </Popover>
        </span>
      ) : (
        <span className="ss-chip ro" title={rec.cwd} data-testid="session-folder">
          <FolderIcon />
          <span className="ss-chip-n">{name}</span>
        </span>
      )}
      {as && (
        <span className="ss-acct" data-testid="session-account">
          {as}
        </span>
      )}
      {!draft && <LiveFoot rec={rec} />}
    </div>
  );
}

const BranchIcon = () => (
  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
    <circle cx="6" cy="5" r="2.2" />
    <circle cx="6" cy="19" r="2.2" />
    <circle cx="18" cy="8" r="2.2" />
    <path d="M6 7.2v9.6M18 10.2c0 4-6 3.4-11.2 7" />
  </svg>
);

/** The rest of the line under a running chat: the folder's git branch (none outside a repository) and how full the
 *  context is, both as the shell and the agent reported them. */
function LiveFoot({ rec }: { rec: SessionRec }) {
  const live = useSessions().live[rec.id];
  const u = usageText(live?.usage);
  return (
    <>
      {live?.branch ? (
        <span className="ss-branch" title={t("ctl.branch")} data-testid="session-branch">
          <BranchIcon />
          <span className="ss-branch-n">{live.branch}</span>
        </span>
      ) : null}
      {u && (
        <span className="ss-usage" title={t("ctl.contextTip", { agent: agentDef(rec.agent).label })} data-testid="session-usage" data-pct={u.pct}>
          <span className="ss-ring" style={{ ["--p" as string]: `${u.pct}%` }} aria-hidden="true" />
          {u.text}
        </span>
      )}
    </>
  );
}

/** The session's permission mode, a quiet label in the composer row; its menu lists the modes omher offers for the
 *  agent (never one that skips approvals or lifts the sandbox). */
function SessionMode({ rec }: { rec: SessionRec }) {
  const ss = useSessions();
  const [open, setOpen] = useState(false);
  const live = rec.status === "running";
  const cur = ss.live[rec.id]?.mode ?? rec.mode;
  // the agent's own setting, when it asks for nothing or reaches the whole disk: said where the mode is
  const own = ownSetting({ ...ss.live[rec.id], mode: cur });
  const from = t("ctl.own.from", { agent: agentDef(rec.agent).label });
  const pick = (m: string) => {
    setOpen(false);
    if (m !== cur) void getSessions().setMode(rec.id, m);
  };
  return (
    <span className="ss-pick-w">
      <button
        type="button"
        className={`ss-pick ss-mode${cur && cur !== "default" && cur !== "ask" ? " set" : ""}${own ? " own" : ""}`}
        title={own ? `${own} · ${from}` : t("ctl.mode")}
        aria-label={`${t("ctl.mode")}: ${own ? `${own} · ${from}` : modeLabel(cur)}`}
        aria-haspopup="dialog"
        aria-expanded={open}
        disabled={!live}
        onClick={() => setOpen((v) => !v)}
        data-testid="session-mode"
        data-mode={cur ?? ""}
        {...(own ? { "data-own": "unguarded" } : {})}
      >
        <span className="ss-pick-n">{own ?? modeLabel(cur)}</span>
        <ChevronDown />
      </button>
      <Popover open={open} onClose={() => setOpen(false)} side="top" align="right" width={264} label={t("ctl.mode")} className="ss-dpop">
        <div data-testid="session-mode-menu">
          <div className="ss-h ss-h-plain">{t("ctl.mode")}</div>
          {own && (
            <div className="ss-mode-own" data-testid="session-mode-own">
              {own} · {from}
            </div>
          )}
          {modesOf(rec.agent).map((m) => {
            const on = m === cur;
            return (
              <button key={m} type="button" className={`ss-item ss-mode-row${on ? " on" : ""}`} aria-pressed={on} onClick={() => pick(m)} data-testid="session-mode-opt" data-mode={m}>
                <span className="ss-mode-t">
                  <span className="ss-n">{modeLabel(m)}</span>
                  <span className="ss-mode-d">{modeHint(m)}</span>
                </span>
                <span className="ss-ck">{on && <CheckIcon />}</span>
              </button>
            );
          })}
          {rec.agent === "codex" && <div className="mp-f">{t("ctl.modeFoot")}</div>}
        </div>
      </Popover>
    </span>
  );
}

/** A New session: the chat before its agent runs. */
function DraftPane({ rec }: { rec: SessionRec }) {
  const ss = useSessions();
  const accounts = useAccounts();
  const way = draftOpen(rec.agent, ss.agents, ss.opens);
  const mode = sessionMode(ss.agents, { agent: rec.agent, open: way });
  const terminal = mode === "terminal";
  // until the look-up answers, the agent counts as there (a flash of "not found" would be wrong more often)
  const installed = ss.agents === null || !!ss.agents.find((a) => a.id === rec.agent)?.path;
  const account = sessionAccountSuffix(accounts.groups, rec.agent);
  const ready = installed && !!rec.cwd;
  const folder = rec.cwd ? folderName(rec.cwd) : "";
  // the session chat's own key: unsent text is kept under it (the resume snapshot saves it) and is still there
  // in the chat once it starts
  const key = `agent:${rec.id}`;
  const label = agentLabel(rec.agent, ss.agents);
  const bot: Bot = { name: key, display_name: label, is_default: false, model: "", provider: "", description: "", status: "online", running: false };
  const start = (text?: string) => void getSessions().start(rec.id, text, account || undefined);
  /** The first message with files: they are saved before the agent starts; a file that cannot be keeps the draft
   *  (and the chips) as they were. */
  const startWithFiles = async (text: string, files: OutFile[]) => {
    await getSessions().start(rec.id, text, account || undefined, files);
  };
  // the composer takes the focus once it can be typed in (the folder or the agent list may arrive after it shows)
  const live = ready && !terminal;
  useEffect(() => {
    if (live && !isTouchPhone()) document.querySelector<HTMLTextAreaElement>(`[data-pane="${key}"] [data-testid=composer]`)?.focus();
  }, [live, key]);
  return (
    <div className="pane ss-chat ss-draft" data-pane={key} data-testid="session-chat" data-draft="true">
      <div className="thread" data-testid="timeline">
        <div className="day" data-testid="draft-note">
          {!rec.cwd
            ? t("sessions.findingHome")
            : !installed
              ? missingNote(rec.agent)
              : t(terminal ? "sessions.firstStart" : "sessions.firstSend", { agent: label, folder })}
        </div>
      </div>
      <OwnApprovals agent={rec.agent} />
      <Composer
        key={key}
        bot={bot}
        running={false}
        offline={!ready || terminal}
        offlineText={!ready ? (!rec.cwd ? t("sessions.findingHome") : missingNote(rec.agent)) : t("sessions.pressStart", { agent: label })}
        onSend={(text) => start(text)}
        onSendFiles={mode === "chat" ? startWithFiles : undefined}
        onStop={() => undefined}
        heldNote={terminal && !!rec.cwd ? t("ss.open.withheld") : undefined}
        tools={
          <>
            <AgentFixed agent={rec.agent} />
            <OpenPick rec={rec} way={way} />
          </>
        }
        action={
          terminal ? (
            <button type="button" className="ss-go" disabled={!ready} onClick={() => start()} data-testid="session-go">
              {t("sessions.start")}
              <ArrowUp />
            </button>
          ) : undefined
        }
        foot={<Context rec={rec} account={account} />}
      />
    </div>
  );
}

const isEnded = (rec: SessionRec) => rec.status === "exited" || rec.status === "failed";

/** Restart's (and Resume's) tooltip: whether the agent continues this conversation or starts a new one. */
function againTip(rec: SessionRec): string {
  const agent = agentDef(rec.agent).label;
  return continues(rec.agent) && rec.agentSession ? tr("ss.restartContinue", { agent }) : tr("ss.restartFolder", { agent });
}

/** An ended session (chat or terminal): one quiet line, and Restart, which starts its agent again in the same folder
 *  and account (and, when its CLI could not continue its conversation, a new conversation instead). A session of an agent omher no longer offers (Kilo Code) says only that, with no Restart. */
function Ended({ rec }: { rec: SessionRec }) {
  if (isGone(rec.agent))
    return (
      <div className="ss-ended" role="status" data-testid="session-ended">
        <span className="ss-ended-t" data-testid="session-gone">
          {tr("ss.gone", { agent: GONE[rec.agent] })}
        </span>
      </div>
    );
  const why = rec.error ? rec.error.trim().split("\n").pop() : "";
  // an agent that is not signed in: its line says what to run (the command as inline code), and the person's own
  // terminal opens in the folder
  const signin = useSessions().live[rec.id]?.signin;
  const phone = phonePage();
  const phoneSignIn = phone && !!signin;
  return (
    <div className="ss-ended" role="status" data-testid="session-ended">
      <span className={phoneSignIn ? "ss-start-unknown" : "ss-ended-t"} title={why || undefined}>
        {signin ? tx("ss.signedOut", { agent: agentDef(rec.agent).label, cmd: <code>{signin}</code> }) : rec.status === "failed" ? tr("ss.couldNotStart") : tr("ss.ended")}
        {!signin && why ? ` · ${why}` : ""}
      </span>
      {signin && rec.cwd && !phone && (
        <button type="button" className="ss-restart" onClick={() => void getSessions().openTerminal(rec.id)} data-testid="session-signin-terminal">
          {tr("ss.menu.terminal")}
        </button>
      )}
      <button type="button" className={phoneSignIn ? "ss-restart btn" : "ss-restart"} onClick={() => void getSessions().restart(rec.id)} title={againTip(rec)} data-testid="session-restart">
        {tr("ss.restart")}
      </button>
      {/* its CLI could not continue the conversation: a way out when the conversation itself is gone */}
      {rec.resumeFailed && (
        <button
          type="button"
          className="ss-restart"
          onClick={() => void getSessions().startFresh(rec.id)}
          title={tr("ss.restartFolder", { agent: agentDef(rec.agent).label })}
          data-testid="session-fresh"
        >
          {tr("ss.freshConversation")}
        </button>
      )}
    </div>
  );
}

/** Keep Resume below the saved output, including in a narrow split. */
function Paused({ rec }: { rec: SessionRec }) {
  // why it did not come back by itself (an oh-my-hermes chat the bridge would not attach again), when known
  const why = rec.error ? rec.error.trim().split("\n").pop() : "";
  return (
    <div className="ss-paused" data-testid="session-paused">
      <div className="ss-paused-info" role="status">
        <span className="ss-paused-title">
          {rec.view === "terminal" ? <TerminalIcon size={16} /> : <ChatIcon size={16} />}
          {t("resume.paused")}
        </span>
        {/* Program Resume starts the requesting program once in its folder. Keep that notice visible. */}
        {rec.resumeProgram && (
          <span className="ss-paused-prog" title={t("resume.programTip", { program: rec.resumeProgram })} data-testid="session-resume-program">
            {`· ${t("resume.program", { program: rec.resumeProgram })}`}
          </span>
        )}
        {why && <span className="ss-paused-sub" title={why}>{why}</span>}
      </div>
      <button
        type="button"
        className="ss-resume-btn"
        onClick={(e) => {
          e.stopPropagation();
          void getSessions().resume(rec.id);
        }}
        title={againTip(rec)}
        data-testid="session-resume"
      >
        {t("resume.resume")}
        <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M13.5 3.5v5a1 1 0 0 1-1 1h-10m3.5-3.5-3.5 3.5L6 13" />
        </svg>
      </button>
    </div>
  );
}

/** What a paused terminal showed before omher restarted, read-only (dimmed, under its divider); nothing starts. */
function PausedHistory({ rec }: { rec: SessionRec }) {
  const ui = useTerminalUi();
  const mode = useResolvedTheme(ui.theme);
  const box = useRef<HTMLDivElement>(null);
  const [has, setHas] = useState(true);
  // the colour set too: omher's own terminal theme follows it
  const palette = ui.look.palette;
  useEffect(() => {
    if (!box.current) return;
    return getSessions().previewHistory(rec.id, box.current, mode, setHas);
  }, [rec.id, mode, palette]);
  // with nothing kept it is the same empty space the paused line always had above it
  return (
    <div className={has ? "term-wrap" : "chat-empty"} data-testid="session-paused-history">
      <div className="term-box" ref={box} hidden={!has} />
    </div>
  );
}

/** A restored terminal waits for Resume, Enter on the focused pane, or Restart once it has ended. */
function TerminalIdle({ rec }: { rec: SessionRec }) {
  const label = agentDef(rec.agent).label;
  const downAt = useRef<{ x: number; y: number } | null>(null);
  return (
    <div
      className={`pane ss-chat ss-idle${rec.paused ? " is-paused" : ""}`}
      data-testid="session-idle"
      data-session={rec.id}
      tabIndex={rec.paused ? 0 : undefined}
      onPointerDown={(e) => {
        if (!rec.paused || e.button !== 0) return;
        downAt.current = { x: e.clientX, y: e.clientY };
      }}
      onClick={(e) => {
        if (!rec.paused) return;
        // The footer can resume the terminal. The dimmed scrollback stays read-only.
        if ((e.target as Element | null)?.closest('button, a, input, textarea, [data-testid="term-share-card"], [data-testid="session-paused-history"]')) return;
        // Don't resume if the person dragged to select scrollback text
        const start = downAt.current;
        downAt.current = null;
        if (start && Math.hypot(e.clientX - start.x, e.clientY - start.y) > 5) return;
        if (window.getSelection()?.toString()) return;
        void getSessions().resume(rec.id);
      }}
      onKeyDown={(e) => {
        if (!rec.paused) return;
        if (e.target !== e.currentTarget) return;
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          void getSessions().resume(rec.id);
        }
      }}
    >
      {rec.paused ? <PausedHistory rec={rec} /> : <div className="chat-empty">{tr("ss.agentEnded", { agent: label })}</div>}
      {rec.paused ? <Paused rec={rec} /> : <Ended rec={rec} />}
      {/* a bot's request waits here too: Deny, or Resume and send (termShare.ts) */}
      <TermShareCards sessionId={rec.id} title={pickTitle(rec, termFallbackName(rec, getSessions().getState().agents)).title} />
    </div>
  );
}

/** One TERMINALS session in a split pane: its terminal (with the Ended line once it ended), or what a paused or
 *  ended session without a terminal shows (Resume, Restart). */
function SplitPane({ rec }: { rec: SessionRec }) {
  const ended = isEnded(rec);
  if (rec.paused || (ended && !getSessions().hasTerm(rec.id))) return <TerminalIdle rec={rec} />;
  return (
    <>
      <TerminalPane key={`${rec.id}-term-${getSessions().termRun(rec.id)}`} rec={rec} splits />
      {ended && <Ended rec={rec} />}
    </>
  );
}

/** Model options grouped by provider in the order they came (a model's `provider`, else the agent's own options
 *  under one group), filtered by a search over label, id and provider. */
export function groupModels(options: ModelOption[], query: string): { provider: string; rows: ModelOption[] }[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const out: { provider: string; rows: ModelOption[] }[] = [];
  for (const o of options) {
    const hay = `${o.label} ${o.id} ${o.provider ?? ""} ${o.detail ?? ""}`.toLowerCase();
    if (!words.every((w) => hay.includes(w))) continue;
    const g = o.provider ?? "";
    const last = out.find((x) => x.provider === g);
    if (last) last.rows.push(o);
    else out.push({ provider: g, rows: [o] });
  }
  return out;
}

/** The session's model button: the same pill as a bot's (model, then reasoning), listing what the agent itself
 *  offers with the bot picker's search and provider groups, and the agent's own reasoning levels when it has them. */
function SessionModel({ rec, options, note }: { rec: SessionRec; options: ModelOption[] | undefined; note: string | undefined }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const listRef = useRef<HTMLDivElement>(null);
  const agentLive = useSessions().live[rec.id];
  const efforts = agentLive?.efforts ?? [];
  const effort = agentLive?.effort ?? rec.effort ?? "";
  const live = rec.status === "running";
  const label = agentDef(rec.agent).label;
  const vendor = rec.agent === "codex" ? "openai" : rec.agent;
  const groups = useMemo(() => groupModels(options ?? [], query), [options, query]);
  const flat = groups.flatMap((g) => g.rows);
  const many = (options?.length ?? 0) > 6;
  useEffect(() => {
    if (open) {
      setQuery("");
      setActive(0);
    }
  }, [open]);
  useEffect(() => setActive(0), [query]);
  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>('[data-active="true"]')?.scrollIntoView({ block: "nearest" });
  }, [active, open]);
  const choose = async (o: ModelOption) => {
    const on = rec.modelNext ? o.label === rec.modelNext || o.id === rec.modelNext : o.label === rec.model || o.id === rec.model;
    if (on || busy || !live) return;
    setBusy(true);
    await getSessions().setModel(rec.id, o);
    setBusy(false);
  };
  const onSearchKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (flat.length) setActive((i) => (i + (e.key === "ArrowDown" ? 1 : -1) + flat.length) % flat.length);
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (composing(e)) return;
      if (flat[active]) void choose(flat[active]);
    }
  };
  return (
    <div className="mp-wrap">
      <button
        type="button"
        className={`mp${open ? " on" : ""}`}
        onClick={() => setOpen((v) => !v)}
        aria-haspopup="dialog"
        aria-expanded={open}
        title={tr("ss.model")}
        data-testid="model-pill"
      >
        <span className="mp-mk" title={live ? tr("ss.running") : tr("ss.notRunning")}>
          <ModelIcon model={rec.model || label} provider={vendor} size={14} />
          <span className={`mp-d${live ? " live" : ""}`} aria-hidden="true" />
        </span>
        <span className="mp-l" title={rec.model || undefined} data-testid="model-label">
          {rec.model || tr("ss.model")}
        </span>
        {effort && efforts.length > 0 && (
          <>
            <span className="sep" />
            <span className="eff" data-testid="reasoning-label">
              {levelLabel(effort, efforts)}
            </span>
          </>
        )}
        {/* a pick made while a turn ran: the agent takes it from the next turn, whose start confirms it */}
        {rec.modelNext && (
          <span className="mp-next" title={tr("ss.modelNextTip", { model: rec.model ?? "" })} data-testid="model-next">
            {tr("ss.modelNext", { model: rec.modelNext })}
          </span>
        )}
        <ChevronDown />
      </button>
      <Popover open={open} onClose={() => setOpen(false)} label={tr("ss.model")} width={300} className="mp-pop">
        <div data-testid="model-pop" aria-busy={busy}>
          {many ? (
            <label className="mp-search">
              <SearchIcon />
              <input
                type="search"
                placeholder={tr("mp.search")}
                aria-label={tr("mp.search")}
                autoFocus
                autoComplete="off"
                spellCheck={false}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={onSearchKey}
                data-testid="model-search"
              />
            </label>
          ) : (
            <div className="mp-h">{tr("ss.model")}</div>
          )}
          <div className="mp-list" ref={listRef}>
            {!options || options.length === 0 ? (
              <div className="mp-empty">{live ? tr("ss.loadingModels") : tr("ss.agentNotRunning", { agent: label })}</div>
            ) : !flat.length ? (
              <div className="mp-empty" data-testid="model-empty">
                {tr("mp.none")}
              </div>
            ) : (
              groups.map((g) => (
                <div key={g.provider || "-"} role="group" aria-label={g.provider || label} data-testid="model-group">
                  {groups.length > 1 && g.provider && <div className="mp-g">{g.provider}</div>}
                  {g.rows.map((o) => {
                    const on = rec.modelNext ? o.label === rec.modelNext || o.id === rec.modelNext : o.label === rec.model || o.id === rec.model;
                    const i = flat.indexOf(o);
                    return (
                      <button
                        key={`${o.provider ?? ""}/${o.id}`}
                        type="button"
                        className={`mp-opt${on ? " on" : ""}${many && i === active ? " kb" : ""}`}
                        aria-pressed={on}
                        data-active={many && i === active}
                        disabled={busy || !live}
                        title={o.detail || undefined}
                        onClick={() => void choose(o)}
                        onMouseMove={() => many && i !== active && setActive(i)}
                        data-testid="model-opt"
                      >
                        <ModelIcon model={`${o.id} ${o.label}`} provider={o.provider ?? vendor} size={13} />
                        <span className="mp-n">{o.label}</span>
                        <span className="mp-ck">
                          <CheckIcon />
                        </span>
                      </button>
                    );
                  })}
                </div>
              ))
            )}
          </div>
          {efforts.length > 0 && (
            <>
              <div className="mp-h mp-h2">{tr("mp.reasoning")}</div>
              <Seg
                label={tr("mp.reasoning")}
                value={effort}
                options={levelOptions(efforts)}
                onChange={(v) => void getSessions().setEffort(rec.id, v)}
                disabled={!live}
                small={efforts.length > 5}
                testId="reasoning-seg"
              />
            </>
          )}
          {rec.modelNext && !note && (
            <div className="mp-note" role="status" data-testid="model-next-note">
              {tr("ss.modelNextTip", { model: rec.model ?? "" })}
            </div>
          )}
          {note && (
            <div className="mp-note" role="status" title={note} data-testid="model-note">
              {note}
            </div>
          )}
          <div className="mp-f">{tr("ss.applies")}</div>
        </div>
      </Popover>
    </div>
  );
}

/** A running terminal's header state, read as its TERMINALS row reads it (termStatus): Working, with the pulsing dot,
 *  only while output flows or its program reports progress; Needs you while a bot asks to type into it; else Ready,
 *  with a still dot. A process that is alive but idle at its prompt is not shown as busy. */
function TermHeadState({ rec, unseen }: { rec: SessionRec; unseen: Unseen | undefined }) {
  const { act, now } = useTermFace(rec.id, rec.startedAt, true);
  const asked = usePendingRequests().some((r) => r.sessionId === rec.id);
  // what its Claude Code or Codex says it does (agentState.ts)
  const agentSt = useAgentState(rec.id);
  const st = asked ? "bell" : termStatus({ status: rec.status, exitCode: rec.exitCode, busy: flowingShown(act, now) }, unseen, agentSt);
  const [cls, key]: [string, Key] = st === "busy" ? ["running", "ss.working"] : st === "bell" ? ["running idle needs", "ss.needsYou"] : ["running idle", "ss.ready"];
  const text = tr(key);
  return (
    <span className={`ss-head-st term ${cls}`} data-testid="session-status" data-state={st ?? "idle"}>
      {text}
    </span>
  );
}

export function SessionView() {
  const s = useStore();
  const ss = useSessions();
  const chatKey = getSessions().chatKey(s.ui.session);
  const chat = chatKey ? s.chats[chatKey] : undefined;
  // An approval or question of this chat is still open (the Needs-you model).
  const needs = !!chatKey && selectAsks(s).some((a) => a.bot === chatKey);
  return <SessionViewBody ui={s.ui} ss={ss} chatKey={chatKey} chat={chat} needs={needs} />;
}

// Only the open session's chat can change its header. Keep the session snapshot for restarts and split changes.
type SessionViewProps = { ui: Ui; ss: SessionsState; chatKey: string | null; chat: Chat | undefined; needs: boolean };
const SessionViewBody = memo(function SessionViewBody({ ui, ss, chatKey, chat: c, needs }: SessionViewProps) {
  countRender("SessionView");
  const narrow = useNarrow();
  // on a server (rule 47) a session of this computer has no Plans panel (SessionPanel)
  const remote = useServerMode().mode === "remote";
  const sp = useSplit();
  const rec = ss.list.find((r) => r.id === ui.session) ?? null;
  const sessionModeVal = rec ? sessionMode(ss.agents, rec) : null;
  const sessionRuns = useSessionRuns(
    rec && rec.status !== "draft" ? rec : null,
    0,
    "",
    !!rec && rec.status !== "draft" && sessionModeVal === "terminal" && (!remote || phonePage()),
  );
  // looking at a session sees what its row carried for the person (it rang, it finished): at once when it is opened,
  // and when the window comes back to it
  const shown = rec?.id ?? null;
  const unseen = shown ? ss.unseen[shown] : undefined;
  useEffect(() => {
    if (!shown) return;
    const see = () => {
      if (windowWatched()) getSessions().seen(shown);
    };
    see();
    window.addEventListener("focus", see);
    document.addEventListener("visibilitychange", see);
    return () => {
      window.removeEventListener("focus", see);
      document.removeEventListener("visibilitychange", see);
    };
  }, [shown, unseen]);
  if (!rec) {
    return (
      <div className="chat-empty" data-testid="session-gone">
        {tr("ss.closed")}
      </div>
    );
  }
  if (rec.status === "draft") {
    return (
      <>
        <header className="head" data-testid="header">
          <span className="ss-head-mark">
            <AgentMark agent={rec.agent} size={18} />
          </span>
          <span className="head-title" data-testid="session-title">
            {t("sessions.new")}
          </span>
        </header>
        <DraftPane key={rec.id} rec={rec} />
      </>
    );
  }
  const name = pickTitle(rec, folderName(rec.cwd)).title;
  // a session opened as a terminal is one whatever its agent usually does: it has no chat, no model and no toggle
  const mode = sessionMode(ss.agents, rec);
  // a terminal names the CLI in its foreground (a Shell where `claude` runs reads Claude Code)
  const label = mode === "terminal" && rec.fgAgent ? fgName(rec.fgAgent) : agentLabel(rec.agent, ss.agents);
  // DeepSeek Harness ships no terminal profile: a DSH chat has no Terminal view (and its model is set in its own app).
  // A Hermes chat without oh-my-hermes has none either: that view starts `omh`, which is not there.
  const noTerminal = rec.agent === "dsh" || (rec.agent === "omh" && hermesOnly(ss.agents));
  const canToggle = mode !== "terminal" && !noTerminal;
  // the header's right side (model, panel) shows for every chat; only the Terminal toggle depends on canToggle
  const showRight = mode !== "terminal" && (canToggle || rec.agent === "omh");
  // a session with no terminal view is its chat (one saved in its terminal while `omh` was still there included)
  const showChat = (rec.view === "chat" || noTerminal) && !!chatKey;
  const turn = !!c?.turn;
  // What the agent says is left in the background. Its count can hold a command, which has no row, so nothing is
  // guessed about which task waits: the header says "waiting" only when the background subagents omher has rows
  // for are as many as the agent counts and each one's approval or question is open. Otherwise "running".
  const bg = showChat ? (rec.background ?? 0) : 0;
  const bgSubs = (c?.items ?? []).flatMap((i) =>
    i.kind === "activity"
      ? (i.turn.fanouts ?? [])
          .flatMap((f) => f.subs)
          // a background subagent: still out though its turn is over, or though the call that started it has
          // returned (Claude Code's Agent call returns at once for one it runs in the background)
          .filter((x) => !subagentEnded(x) && (i.turn.endedAt !== undefined || i.turn.steps.some((st) => st.id === x.id && st.endedAt !== undefined)))
      : [],
  );
  const asked = waitingSubs(c?.items);
  const bgWaits = bg > 0 && COUNTS_BACKGROUND_SUBAGENTS.includes(rec.agent) && bgSubs.length === bg && bgSubs.every((x) => asked.has(x.id));
  const bgText = tr(bgWaits ? (bg === 1 ? "ss.backgroundWaiting1" : "ss.backgroundWaitingN") : bg === 1 ? "ss.background1" : "ss.backgroundN", { n: bg });
  const status = rec.paused
    ? t("resume.pausedShort")
    : rec.view === "terminal" && canToggle
      ? tr("ss.terminalView")
      : rec.status === "exited" && rec.exitCode
        ? tr("ss.endedExit", { code: rec.exitCode })
        : rec.status === "running" && showChat
          ? needs
            ? tr("ss.needsYou")
            : turn
              ? tr("ss.working")
              : tr("ss.ready")
          : STATUS[rec.status]
            ? tr(STATUS[rec.status])
            : rec.status;
  // A TERMINALS session's header (Otty's) drags: in a split it moves the focused pane as its grip does (not while
  // the split is zoomed: no other pane shows to drop on); on its own it merges with the next session of its folder
  // (mergePartner), onto its own terminal. A grab cursor only when a drag can do something. Its x closes the focused
  // pane (the session stays in TERMINALS), or the session on its own as ⌘W does (closeLone); when that close cannot
  // be undone and the program runs, the row's own "Stop?" asks instead (askCloseRow), so the x always closes or asks.
  const termHead = mode === "terminal" && !showChat;
  const group = termHead ? groupOf(sp.groups, rec.id) : null;
  const inSplit = !!group;
  const partner = termHead && !inSplit ? mergePartner(ss.list, ss.agents, sp.groups, rec.id) : null;
  const drags = group ? (group.zoom ? undefined : "move") : partner ? "merge" : undefined;
  const grab = (e: PointerEvent<HTMLElement>) => {
    if (!drags || (e.target as Element).closest("button, a, input, [role=menu]")) return;
    const p = partner ? ss.list.find((r) => r.id === partner) : undefined;
    const pname = p ? pickTitle(p, termFallbackName(p, ss.agents)).title : "";
    // a merge lands only while the partner the preview named is still the one (nothing changed under the drag)
    const still = () => !partner || mergePartner(getSessions().getState().list, getSessions().getState().agents, getSplit().groups, rec.id) === partner;
    // in a split it is the focused pane's grip: the same targets as the grip and the card's cell (SplitView pressPane)
    if (!partner) return pressPane(e, rec.id, { keepFocus: true });
    pressToSplit(e, rec.id, (d) => void (still() && splitWith(d.at, rec.id, d.side)), undefined, {
      keepFocus: true,
      // the preview goes at once when the partner it names is no longer the one (closed or moved under the drag)
      aim: partner ? (x, y) => (still() ? mergeTargetAt(x, y, rec.id, partner, pname) : null) : undefined,
    });
  };
  const closeHead = () => {
    if (inSplit) leaveSplit(rec.id);
    else if (!closeLone(rec.id)) askCloseRow(rec.id);
  };
  const closeTip = inSplit ? tr("split.closePane", { name }) : tr("ss.closeNamed", { name });
  // A supported TERMINALS row whose conversation is known can show it as a chat (TermChat):
  // active locally and in remote web mode (`phonePage()`), never in desktop remote-only mode or inside a split.
  const chatRef = termHead && !inSplit && (!remote || phonePage()) ? convChatRef(rec, isShell(rec.agent) ? termActs.get(rec.id).cwd || rec.cwd : rec.cwd) : null;
  const termChatOn = !!chatRef && !!rec.termChat;
  // A phone can start a draft before the CLI names its first file. Never strand an open chat on resize.
  const showChatToggle = chatRef && (!chatRef.pending || termChatOn || narrow || phonePage() || !learns(rec.agent));
  const idle = rec.paused || ((rec.status === "exited" || rec.status === "failed") && !getSessions().hasTerm(rec.id));
  return (
    <>
      <header className={`head${termHead ? " ss-head-term" : ""}${drags ? " ss-head-drag" : ""}`} data-testid="header" data-drag={drags} onPointerDown={termHead ? grab : undefined}>
        <span className="ss-head-mark">
          {mode === "terminal" ? <TermRowMark agent={termMarkAgent(rec)} size={termHead ? 16 : 18} /> : <AgentMark agent={rec.agent} size={18} />}
        </span>
        {/* two boxes that are not there on a wide header (display: contents): on a narrow one with background work
            they let the status, the label and its Stop go under the name (sessions.css) */}
        <span className={`ss-head-id${bg ? " bg" : ""}`}>
          <span className="head-title" data-testid="session-title" onPointerEnter={clippedTitle}>
            {name}
          </span>
          {isRemote(rec) && (
            <span className="ss-host-chip" data-testid="session-host-chip" title={rec.onLabel || rec.on}>
              <MachineGlyph size={11} />
              <span>{rec.onLabel || rec.on}</span>
            </span>
          )}
          {/* the same order as the row's second line: where, then which agent */}
          <span className="ss-head-path" title={isRemote(rec) ? (rec.remoteCwd || "~") : rec.cwd}>
            <span data-testid="session-cwd">{isRemote(rec) ? (rec.remoteCwd || "~") : tildePath(rec.cwd, ss.home)}</span>
            {" · "}
            <span data-testid="session-agent">{isRemote(rec) ? (rec.remoteAgent ? agentLabel(rec.remoteAgent, ss.agents) : tr("term.shell")) : label}</span>
          </span>
          <span className="ss-head-now">
            {termHead && rec.status === "running" && !rec.paused ? (
              <TermHeadState rec={rec} unseen={unseen} />
            ) : (
              <span
                className={`ss-head-st ${rec.view === "terminal" && canToggle ? "mode" : rec.status}${mode === "terminal" ? " term" : ""}${showChat && !turn ? " idle" : ""}${showChat && needs ? " needs" : ""}`}
                title={status}
                data-testid="session-status"
              >
                {status}
              </span>
            )}
            {bg > 0 && (
              <>
                <span className="ss-head-bg" data-testid="session-background" title={bgText}>
                  {bgText}
                </span>
                {/* the same in fewer words, shown in its place when the line is tight */}
                <span className="ss-head-bg short" data-testid="session-background-short" title={bgText}>
                  {tr(bgWaits ? "ss.backgroundWaitingShort" : "ss.backgroundShort", { n: bg })}
                </span>
              </>
            )}
            {/* no turn runs, so the composer offers Send: the background work's own Stop sits beside the words that
                say it is there, and sends the agent's own interrupt (Esc keeps stopping a running turn only) */}
            {bg > 0 && !turn && rec.status === "running" && STOPS_BACKGROUND.includes(rec.agent) && (
              <button
                type="button"
                className="ss-head-stop"
                title={tr(bgWaits ? "ss.stopBackgroundWaiting" : "ss.stopBackground")}
                onClick={() => void getSessions().interrupt(rec.id)}
                data-testid="session-background-stop"
              >
                {tr("ss.stopBackgroundShort")}
              </button>
            )}
          </span>
        </span>
        {showRight && (
          <div className="head-right ss-head-right" data-testid="head-right">
            {canToggle && (
              <button
                type="button"
                className={`ss-toggle${rec.view === "terminal" ? " on" : ""}`}
                aria-pressed={rec.view === "terminal"}
                aria-label={rec.view === "terminal" ? tr("ss.backToChat") : tr("ss.openTerminal")}
                title={rec.view === "terminal" ? tr("ss.backToChat") : tr("ss.openTerminal")}
                aria-description={rec.view === "terminal" ? undefined : terminalNote(rec.agent)}
                onClick={() => void getSessions().setView(rec.id, rec.view === "terminal" ? "chat" : "terminal")}
                data-testid="session-terminal-toggle"
              >
                {rec.view === "terminal" ? <ChatIcon /> : <TerminalIcon />}
              </button>
            )}
            {showChat && <SessionModel rec={rec} options={ss.models[rec.id]} note={ss.notes[rec.id]} />}
            {showChat && (!remote || phonePage()) && <PanelToggle working={workingSubagents(c)} />}
          </div>
        )}
        {termHead && (
          <div className="head-right ss-head-right">
            {showChatToggle && (
              <button
                type="button"
                className={`ss-toggle${termChatOn ? " on" : ""}`}
                aria-pressed={termChatOn}
                aria-label={termChatOn ? tr("ss.openTerminal") : tr("ss.termToChat")}
                title={termChatOn ? tr("ss.openTerminal") : tr("ss.termToChat")}
                onClick={() => getSessions().setTermChat(rec.id, !termChatOn)}
                data-testid="session-terminal-toggle"
              >
                {termChatOn ? <TerminalIcon /> : <ChatIcon />}
              </button>
            )}
            {/* the right panel follows the focused pane: what runs in it (its harness, model, subagents) */}
            {(!remote || phonePage()) && <PanelToggle working={sessionRuns.working} />}
            <button
              type="button"
              className="ss-toggle"
              aria-label={closeTip}
              title={closeTip}
              onClick={closeHead}
              data-testid="session-head-close"
            >
              <CloseIcon />
            </button>
          </div>
        )}
      </header>
      {termChatOn && chatRef ? (
        <div className="ss-termchat-host" data-testid="term-chat-host">
          <TermChat
            rec={rec}
            conv={chatRef}
            planRun={sessionRuns.planRun}
            onOpenPlan={() => {
              const actions = getStore().actions;
              if (sessionRuns.planRun) actions.openRun(sessionRuns.planRun.id);
              actions.setPanelTab("runs");
              actions.togglePanel(true);
            }}
          />
          {/* the program keeps running at its size, out of sight (a restored row also starts here) */}
          {!idle && (
            <div className="ss-termchat-hold" aria-hidden="true" inert>
              <TerminalPane key={`${rec.id}-term-${getSessions().termRun(rec.id)}`} rec={rec} aside />
            </div>
          )}
        </div>
      ) : mode === "terminal" && !showChat && groupOf(sp.groups, rec.id) ? (
        // a TERMINALS session in a split: every pane shows, each as its session is (running, paused, ended)
        <SplitView main={rec} pane={(r) => <SplitPane rec={r} />} />
      ) : showChat ? (
        <ChatPane rec={rec} chatKey={chatKey!} />
      ) : rec.paused || ((rec.status === "exited" || rec.status === "failed") && !getSessions().hasTerm(rec.id)) ? (
        <TerminalIdle rec={rec} />
      ) : rec.view === "chat" && mode !== "terminal" ? (
        // a Hermes folder chat between its first message and the bridge's chat id: not a reason to start a terminal
        <div className="pane ss-chat" data-testid="session-chat">
          <div className="thread" data-testid="timeline">
            <div className="day">{rec.status === "failed" ? (rec.error ? tr("ss.couldNotStartWhy", { agent: label, error: rec.error }) : tr("ss.agentCouldNotStart", { agent: label })) : tr("ss.startingAgent", { agent: label })}</div>
          </div>
        </div>
      ) : (
        <>
          {/* a new key after Restart: a fresh terminal for the program started again. A TERMINALS session can split
              (once split, the branch above draws every pane) */}
          {mode === "terminal" ? (
            <TerminalPane key={`${rec.id}-term-${getSessions().termRun(rec.id)}`} rec={rec} splits />
          ) : (
            <TerminalPane key={`${rec.id}-term-${getSessions().termRun(rec.id)}`} rec={rec} />
          )}
          {!canToggle && isEnded(rec) && <Ended rec={rec} />}
        </>
      )}
    </>
  );
});
