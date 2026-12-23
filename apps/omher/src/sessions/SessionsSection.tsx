// SESSIONS in the sidebar: the `+` menu of agents (picking one opens its New session chat at once; the folder is
// picked in that chat, see DraftPane in SessionView), and one row per session started in this run of the app. A draft row reads "New
// session" over its folder until its first message. A chat row shows the bot row's live states: the
// answer ring around the agent mark and the turn's elapsed time while a turn runs, and the amber dot with
// "waiting" while one of its approvals or questions is open (the same asks the Needs-you strip lists). A
// terminal row keeps a live dot while its program runs: a terminal has no turn to ring for.
// Every row ends line 2 with a small mark for the view it opens to: an outlined speech bubble for omher's chat, a
// solid little prompt window for the agent's terminal (a draft shows the way picked for it). A session's state takes
// the time's place on line 1 as a sign and a word: a yellow warning triangle and "waiting" while it waits for the
// person (an open ask, or its terminal rang), a red exclamation mark and "error" when it stopped on an error, a green
// check and "done" when it finished something the person has not opened yet. No dots: the row already has the live
// dot. A session that no longer runs steps back.
// Line 1 is the session's name (the person's, the agent's own title, a summary of the first message, else the
// folder) and line 2 the folder and the agent. Double-click the name, or right-click › Rename, to name it. A TERMINALS
// row dragged onto the open terminal splits it there (splitDrag.ts).
import { Fragment, memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore, type CSSProperties, type PointerEvent as ReactPointerEvent, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import { getStore, useStore, type AppState } from "../state/store";
import { CloseIcon, LiveRing, PlusIcon, SearchIcon, TypingDots } from "../ui";
import { busyFor, shortTime } from "../app/time";
import { t } from "../i18n";
import { composing } from "../lib/ime";
import { AgentMark } from "./AgentMark";
import { RegistryStep } from "./RegistryBrowser";
import { handRegistry } from "./acpRegistry";
import { agentDef, agentLabel, draftFolder, folderChoices, folderName, hermesOnly, installLine, isNews, isTerminalRec, menuFocus, menuOrder, missingNote, parentPath, SHELL, splitPaneName, termActivity, termDisplayTitle, termFallbackName, terminalAgents, termMarkAgent, termStatus, tildePath, type AgentId, type AgentInfo, type RowMark, type SessionRec, type TermStatus, type Unseen } from "./agents";
import { useServerMode } from "../app/remote";
import { TermRowMark } from "./TermRowMark";
import { TermOverlapMark } from "./OverlapMark";
import { SplitGlyph, splitWith, useSplit, useSplitPrune } from "./SplitView";
import { SplitCard, type RowMenuKit } from "./SplitLayoutCard";
import { pressToSplit } from "./splitDrag";
import { groupOf, groupSessions, paneOf } from "./splitState";
import type { Layout } from "../terminal/layout";
import { usePendingRequests } from "./termShare";
import { useTermAsked } from "./termAsks";
import { agentStateOf, stateLine, useAgentState, useAgentStatesVersion } from "./agentState";
import { PortChips, PortMenuLines, PortStopConfirm, portMenuRows, portsWidth, stopPort, useRowPorts } from "./PortChips";
import type { TermPort } from "./termPorts";
import { countRender, flowingShown, termActs, useAnyFlowing, useTermFace } from "./termActivity";
import { agentWorking, gitFace, useFolderGit } from "./folderGit";
import { addFolder, addedFolders, allCollapsed, collapseOthers, folderGroups, groupSpaces, isAddedFolder, normalizeRemoteCwd, pathKey, pathSpelling, folderSummary, isCollapsed, isTildePath, getFolderPrefs, moveFolder, orderFolders, remoteFolderGroups, removeFolder, revealFolder as openFolder, setAllFolders, setFolderGone, setFolderPrefs, spaceBadge, toggleFolder, useFolderPrefs, useGoneFolders, withAdded } from "./folders";
import { ChevronDown, ChevronRight } from "../ui/icons";
import { CUE_PX, useEdgeFade } from "../sidebar/edgeFade";
import { getHost } from "./host";
import { getSessions, useSessions } from "./sessions";
import { pickTitle } from "./titles";
import { onCloseNewSessionMenu, onOpenNewSessionMenu, openNewSessionMenu, useShells } from "./newMenu";
import { onTermSettings, readTermSettings } from "./term/settings";
import { TermLinkGone } from "./termLinkOpen";
import { getAddOmh } from "./addOmh";
import { HandoverCard, handBots, handLabel } from "../handover/HandoverCard";
import type { Account, AccountCli, AccountGroup } from "../lib/protocol";
import { useAccounts } from "../settings/accounts/useAccounts";
import { accountForNewSessions } from "../settings/accounts/rules";
import { CloseToasts } from "./CloseToasts";
import { AddMachineGlyph, askEndRemote, LaptopGlyph, MachineGlyph, RemoteDeviceRail, RemoteEndAsk, RemoteQuickConnectStrip, remoteStateLine, useRemoteDevices, useRemoteTick } from "./RemoteTerm";
import { askMoveConv, canMoveNow, MoveConvAsk } from "./MoveConv";
import { isRemote, readRemoteFolders, REMOTE_AGENT_IDS, validRemoteCwd, type RemoteProbe } from "./rterm";
import { AttachCard, type AttachSeed } from "../peers/AttachCard";
import { CloudGlyph, selectCloudMachines } from "../peers/CloudMachines";
import { usePeers } from "../peers/links";
import { matchesSearch } from "../lib/textMatch";
import { useNarrow } from "../app/narrow";

/** The Accounts CLI a new session of `agent` signs in as (mirrors `session_cli` in src-tauri/src/accounts.rs). */
const SESSION_CLI: Partial<Record<AgentId, AccountCli>> = { claude: "claude", codex: "codex", grok: "grok" };

/** `work@example.com` -> `work@…`. */
const maskEmail = (email: string) => (email.includes("@") ? `${email.slice(0, email.indexOf("@"))}@…` : email);

/** The quiet "as …" next to an agent in the menu: the account Settings › Accounts picked for new sessions, by
 *  its name, else its masked email. Nothing for "This computer" or an agent without accounts. */
export function sessionAccountSuffix(groups: AccountGroup[] | null, agent: AgentId): string {
  const cli = SESSION_CLI[agent];
  const a: Account | null = cli ? accountForNewSessions(groups, cli) : null;
  if (!a || a.id === "default") return "";
  const name = a.label || maskEmail(a.email) || a.id;
  return `as ${name}`;
}

export { openNewSessionMenu } from "./newMenu";

/** "New folder…" (the TERMINALS background menu and a folder header's menu): the native folder dialog, opened at the
 *  last folder used, else home. Its own New Folder button makes a new one; omher makes none. The folder picked is
 *  listed as a group at once, with or without a session; one already listed only opens. Cancel changes nothing. */
export async function addTermFolder(): Promise<void> {
  const sx = getSessions();
  const before = sx.getState();
  const picked = await sx.pickFolder(draftFolder(before.recent, before.home));
  if (!picked || isTildePath(picked)) return;
  // the folder as the dialog spelled it (another spelling of a listed folder, `…/web-app/` or a composed name of a
  // folder a shell reported decomposed, is that folder: addFolder compares keys)
  const got = pathSpelling(picked);
  const now = sx.getState();
  const listed = folderGroups(now.list.filter((r) => isTerminalRec(now.agents, r))).map((g) => g.cwd);
  const prefs = getFolderPrefs();
  // picked in the dialog just now, so it is on disk (again)
  setFolderGone(got, false);
  setFolderPrefs(addFolder(prefs, got, [...listed, ...addedFolders(prefs)]));
  // the group comes into view (a long list may hold it below the fold)
  requestAnimationFrame(() => [...document.querySelectorAll<HTMLElement>('[data-testid="term-group"]')].find((g) => pathKey(g.dataset.cwd ?? "") === pathKey(got))?.scrollIntoView({ block: "nearest" }));
}

export function SessionsHeader() {
  const [open, setOpen] = useState(false);
  // a folder header's + opens this menu with its folder already picked; a remote group's + pre-selects that computer
  const [inFolder, setInFolder] = useState<string | undefined>(undefined);
  const [inDevice, setInDevice] = useState<string | undefined>(undefined);
  const [attachSeed, setAttachSeed] = useState<AttachSeed | null>(null);
  const plus = useRef<HTMLButtonElement>(null);
  const remoteOnly = useServerMode().mode === "remote";
  const remoteTermsOn = useSyncExternalStore(onTermSettings, readTermSettings, readTermSettings).remoteTerms;
  useEffect(
    () =>
      onOpenNewSessionMenu((opts) => {
        setInFolder(opts?.folder);
        setInDevice(opts?.device);
        setOpen(true);
      }),
    [],
  );
  useEffect(() => onCloseNewSessionMenu(() => setOpen(false)), []);
  return (
    <div className="side-sh side-sh-row">
      <span>{t("nav.terminals")}</span>
      <span className="ss-add">
        <CollapseAllButton />
        {remoteTermsOn && !remoteOnly && (
          <button
            type="button"
            className="ss-plus ss-add-dev"
            aria-label={t("rterm.addMachine")}
            title={t("rterm.addMachine")}
            onClick={() => setAttachSeed({})}
            data-testid="session-add-machine"
          >
            <AddMachineGlyph size={13} />
          </button>
        )}
        <button
          ref={plus}
          type="button"
          className="ss-plus"
          aria-label={t("term.new")}
          title={t("term.new")}
          aria-haspopup="dialog"
          aria-expanded={open}
          onClick={() => {
            setInFolder(undefined);
            setInDevice(undefined);
            setOpen((v) => !v);
          }}
          data-testid="session-new"
        >
          <PlusIcon size={14} />
        </button>
        {open && (
          <NewSessionMenu
            key={`${inDevice ?? "local"}:${inFolder ?? ""}`}
            initialFolder={inFolder}
            initialDevice={inDevice}
            onClose={() => setOpen(false)}
            onConnectMachine={(seed) => setAttachSeed(seed)}
            trigger={plus}
          />
        )}
      </span>
      {attachSeed && (
        <AttachCard
          seed={attachSeed}
          onClose={() => setAttachSeed(null)}
          onDone={(st) => {
            setAttachSeed(null);
            setInFolder(undefined);
            setInDevice(st.id);
            setOpen(true);
          }}
        />
      )}
      <TermLinkGone />
      <CloseToasts />
      {/* End session's question for a row on another computer (rule 68): here, so it outlives the row it closes */}
      <RemoteEndAsk />
      {/* Continue on another computer's dialog (rule 70): here too, so it outlives the row a move closes */}
      <MoveConvAsk />
    </div>
  );
}

/** Whether the list `el` has more below what it shows: its bottom edge then fades, saying it scrolls. */
function useMoreBelow(el: RefObject<HTMLDivElement | null>, on: boolean, shape: boolean) {
  const [more, setMore] = useState(false);
  useLayoutEffect(() => {
    const list = el.current;
    if (!on || !list) return;
    const read = () => setMore(list.scrollTop + list.clientHeight < list.scrollHeight - 1);
    read();
    list.addEventListener("scroll", read, { passive: true });
    const ro = new ResizeObserver(read);
    ro.observe(list);
    return () => {
      list.removeEventListener("scroll", read);
      ro.disconnect();
    };
  }, [el, on, shape]);
  return more;
}

/** Primary remote harnesses shown above the "More agents" fold when a remote computer is selected. */
const REMOTE_PRIMARY: readonly AgentId[] = ["claude", "codex", "omo", "omh", "grok", "agy"];

/** Centered 500px command launcher for New terminal (`Cmd+N` defaults to this computer; per-device `+` pre-selects
 *  that machine and optional folder). 1-depth horizontal device rail (Tab cycles), unified folder chip (⌘D) + instant
 *  agent/shell filter, zero nested box-in-box, zero sidebar occlusion. */
function NewSessionMenu({
  onClose,
  trigger,
  initialFolder,
  initialDevice,
  onConnectMachine,
}: {
  onClose: () => void;
  trigger: RefObject<HTMLButtonElement | null>;
  initialFolder?: string;
  initialDevice?: string;
  onConnectMachine?: (seed: AttachSeed) => void;
}) {
  const ss = useSessions();
  const accounts = useAccounts();
  const box = useRef<HTMLDivElement>(null);
  const filterRef = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (ss.agents === null) void getSessions().loadAgents();
  }, [ss.agents]);
  // on a server (rule 47) no Hermes chat starts in a folder of this computer: its bots cannot read it
  const remote = useServerMode().mode === "remote";
  const remoteTermsOn = useSyncExternalStore(onTermSettings, readTermSettings, readTermSettings).remoteTerms;
  const storeCloud = useStore().cloud;
  const cloudMachines = useMemo(() => (remote ? [] : selectCloudMachines(storeCloud)), [remote, storeCloud]);
  const [cloudBusy, setCloudBusy] = useState(false);
  const [cloudMsg, setCloudMsg] = useState("");
  const devices = useRemoteDevices();
  const [device, setDevice] = useState<string>(() => (initialDevice && remoteTermsOn ? initialDevice : "local"));
  const [quickOpen, setQuickOpen] = useState(false);
  const currentCloud = device.startsWith("cloud:") ? cloudMachines.find((c) => `cloud:${c.machine.id}` === device) ?? null : null;
  const currentDevice = device === "local" || currentCloud ? null : devices.find((d) => d.on === device) ?? null;
  const isRemoteMode = !!currentDevice;
  const [remoteCwd, setRemoteCwd] = useState<string>(() =>
    initialDevice && initialDevice !== "local" && initialFolder ? normalizeRemoteCwd(initialFolder) : "~",
  );
  const [remoteCwdDraft, setRemoteCwdDraft] = useState<string>("");
  const [remoteCwdErr, setRemoteCwdErr] = useState(false);
  const [remoteProbe, setRemoteProbe] = useState<RemoteProbe | null>(null);
  const [probing, setProbing] = useState(false);
  const [filter, setFilter] = useState("");
  // the official ACP registry as a step of this menu (rule 94): the search above filters it
  const [regStep, setRegStep] = useState(false);

  // non-blocking probe whenever a remote computer is picked: populates installed harnesses & tmux badge without blocking clicks
  useEffect(() => {
    if (!currentDevice) {
      setRemoteProbe(null);
      setProbing(false);
      return;
    }
    let live = true;
    setRemoteProbe(null);
    setProbing(true);
    void getSessions()
      .probeRemote(currentDevice.on)
      .then((res) => {
        if (live) setRemoteProbe(res);
      })
      .finally(() => {
        if (live) setProbing(false);
      });
    return () => {
      live = false;
    };
  }, [currentDevice?.on]);

  const all = ss.agents ? terminalAgents(ss.agents, ss.recent) : null;
  const here = (a: { id: string }) => !remote || agentDef(a.id).mode !== "hermes";
  const parts = all && remote ? { shown: all.shown.filter(here), more: all.more.filter(here) } : all;
  const agents = parts ? [...parts.shown, ...parts.more] : null;
  const [unfold, setUnfold] = useState(false);
  const [copied, setCopied] = useState<AgentId | null>(null);
  const ready = agents !== null;
  const [folder, setFolder] = useState<string | null>(initialDevice && initialDevice !== "local" ? null : (initialFolder ?? null));
  const [folders, setFolders] = useState(false);
  const more = useMoreBelow(list, ready, unfold);
  const first = parts ? menuFocus(parts.shown, ss.recent) : null;

  useEffect(() => {
    if (!ready && !isRemoteMode) return;
    const rowEl = first && !isRemoteMode ? box.current?.querySelector<HTMLButtonElement>(`[data-testid="session-agent-${first}"]`) : null;
    (rowEl ?? box.current?.querySelector<HTMLButtonElement>('[data-testid^="session-agent-"]'))?.focus({ preventScroll: true });
    // focus once when ready so Enter launches immediately (typing anywhere focuses filter smoothly)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, isRemoteMode]);

  const close = useCallback(
    (why: "escape" | "outside" | "pick") => {
      onClose();
      if (why === "escape") trigger.current?.focus();
    },
    [onClose, trigger],
  );

  // Close on Escape even if focus is outside the dialog (never interrupt IME composition)
  useEffect(() => {
    const onWinKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented || composing(e)) return;
      if (box.current?.contains(document.activeElement)) return;
      e.preventDefault();
      close("escape");
    };
    window.addEventListener("keydown", onWinKey);
    return () => window.removeEventListener("keydown", onWinKey);
  }, [close]);

  const goneNow = useGoneFolders();
  const ui = getStore().getSnapshot().ui;
  const openId = ui.view === "session" ? ui.session : null;
  const openCwd = openId ? ss.list.find((r) => r.id === openId && isTerminalRec(ss.agents, r) && !isRemote(r))?.cwd : undefined;
  const at = folder ?? (openCwd && !goneNow.includes(pathKey(openCwd)) ? openCwd : undefined) ?? draftFolder(ss.recent, ss.home);
  const pick = (id: AgentId) => {
    close("pick");
    if (currentDevice) {
      getSessions().startRemote(currentDevice.on, currentDevice.label, undefined, undefined, {
        ...(id !== SHELL ? { agent: id } : {}),
        ...(remoteCwd && remoteCwd !== "~" ? { cwd: remoteCwd } : {}),
      });
      return;
    }
    getSessions().startTerminal(id, at || undefined);
  };
  const pickShell = (shell: string) => {
    close("pick");
    getSessions().startTerminal(SHELL, at || undefined, shell);
  };
  const selectDevice = (id: string) => {
    setDevice(id);
    setQuickOpen(false);
    setFolders(false);
    setShellsOpen(false);
    setRemoteCwd("~");
    setRemoteCwdDraft("");
    setRemoteCwdErr(false);
    requestAnimationFrame(() => {
      box.current?.querySelector<HTMLButtonElement>('[data-testid="session-agent-claude"], [data-testid="session-agent-shell"], [data-testid^="session-agent-"]')?.focus({ preventScroll: true });
    });
  };
  const cycleDevice = (dir: 1 | -1) => {
    const ids = ["local", ...devices.map((d) => d.on), ...cloudMachines.map((c) => `cloud:${c.machine.id}`)];
    if (ids.length <= 1) {
      if (!remote) setQuickOpen((v) => !v);
      return;
    }
    const idx = Math.max(0, ids.indexOf(device));
    const next = ids[(idx + dir + ids.length) % ids.length]!;
    selectDevice(next);
  };
  const applyRemoteFolder = () => {
    const v = remoteCwdDraft.trim() || "~";
    if (!validRemoteCwd(v)) {
      setRemoteCwdErr(true);
      return;
    }
    setRemoteCwd(normalizeRemoteCwd(v));
    setRemoteCwdDraft("");
    setRemoteCwdErr(false);
    setFolders(false);
  };
  const remoteRecent = currentDevice ? readRemoteFolders(currentDevice.on) : [];
  const remoteOrdered = useMemo(() => {
    const installed = remoteProbe ? new Set(remoteProbe.agents) : null;
    const primary: AgentId[] = [...REMOTE_PRIMARY];
    const rest: AgentId[] = REMOTE_AGENT_IDS.filter((id) => !primary.includes(id));
    if (!installed) return { shown: primary, more: rest, installed };
    const shown = [...primary.filter((id) => installed.has(id)), ...rest.filter((id) => installed.has(id)), ...primary.filter((id) => !installed.has(id))];
    const moreIds = rest.filter((id) => !installed.has(id));
    return { shown, more: moreIds, installed };
  }, [remoteProbe]);

  const shells = useShells();
  const [shellsOpen, setShellsOpen] = useState(false);
  const shellRow = useRef<HTMLButtonElement>(null);
  const shellMore = useRef<HTMLButtonElement>(null);
  const shellList = useRef<HTMLDivElement>(null);
  const defaultShell = useSyncExternalStore(onTermSettings, readTermSettings, readTermSettings).defaultShell;
  useEffect(() => {
    if (shellsOpen) shellList.current?.querySelector<HTMLButtonElement>("[role=menuitem]")?.focus({ preventScroll: true });
  }, [shellsOpen]);
  const closeShells = () => {
    setShellsOpen(false);
    shellRow.current?.focus({ preventScroll: true });
  };
  const choose = async () => {
    const got = await getSessions().pickFolder(at || ss.home || "");
    if (got) setFolder(got);
    setFolders(false);
  };
  const { recent: recentFolders, home } = folderChoices(ss.recent, ss.home);
  const copyInstall = (id: AgentId) => {
    void navigator.clipboard?.writeText(installLine(id)).then(
      () => setCopied(id),
      () => undefined,
    );
  };

  const q = filter.trim().toLowerCase();
  const shellMatches = !q || matchesSearch(q, t("term.shell"), "shell", "terminal", "zsh", "bash", "fish");
  const filterLocal = (listIn: NonNullable<typeof agents>) =>
    !q ? listIn : listIn.filter((a) => matchesSearch(q, a.id, agentLabel(a.id, ss.agents), sessionAccountSuffix(accounts.groups, a.id)));
  const filterRemote = (listIn: AgentId[]) =>
    !q ? listIn : listIn.filter((id) => matchesSearch(q, id, agentDef(id).label));

  const shownLocal = filterLocal(parts?.shown ?? []);
  const moreLocal = filterLocal(parts?.more ?? []);
  const shownRemote = filterRemote(remoteOrdered.shown);
  const moreRemote = filterRemote(remoteOrdered.more);
  const hasAnyMatch = isRemoteMode
    ? shellMatches || shownRemote.length > 0 || moreRemote.length > 0
    : shellMatches || shownLocal.length > 0 || moreLocal.length > 0;

  const row = (a: NonNullable<typeof agents>[number]) => {
    const label = agentLabel(a.id, ss.agents);
    const account = sessionAccountSuffix(accounts.groups, a.id);
    const missing = !a.path;
    return (
      <button
        key={a.id}
        type="button"
        role="menuitem"
        className={`ss-item${missing ? " off" : ""}`}
        aria-disabled={missing || undefined}
        title={a.path ?? missingNote(a.id)}
        onClick={() => (missing ? copyInstall(a.id) : pick(a.id))}
        data-testid={`session-agent-${a.id}`}
      >
        <span className="ss-ic">
          <AgentMark agent={a.id} />
        </span>
        <span className="ss-n ss-n-as" title={account ? `${label} ${account}` : label}>
          {missing ? (
            <span className="ss-head">
              <span className="ss-l">{label}</span>
              <span className="ss-missing">{copied === a.id ? t("ss.copiedInstall") : t("sessions.notInstalled")}</span>
            </span>
          ) : (
            <span className="ss-head ss-head-inline">
              <span className="ss-l">{label}</span>
              {account && (
                <span className="ss-as" data-testid={`session-account-${a.id}`}>
                  {account}
                </span>
              )}
            </span>
          )}
          {missing && (
            <span className="ss-as ss-install" data-testid={`session-install-${a.id}`}>
              {installLine(a.id).split(" ").map((word, i) => (
                <Fragment key={i}>
                  {i > 0 && " "}
                  <span className="ss-tok">{word}</span>
                </Fragment>
              ))}
            </span>
          )}
        </span>
      </button>
    );
  };
  const remoteRow = (id: AgentId) => {
    const label = agentDef(id).label;
    const confirmedMissing = remoteOrdered.installed !== null && !remoteOrdered.installed.has(id);
    return (
      <button
        key={id}
        type="button"
        role="menuitem"
        className={`ss-item${confirmedMissing ? " ss-remote-miss" : ""}`}
        title={confirmedMissing && currentDevice ? t("rterm.missingShellTip", { agent: label, computer: currentDevice.label }) : label}
        onClick={() => pick(id)}
        data-testid={`session-agent-${id}`}
        data-remote-missing={confirmedMissing ? "true" : undefined}
      >
        <span className="ss-ic">
          <AgentMark agent={id} />
        </span>
        <span className="ss-n">{label}</span>
        {confirmedMissing && <span className="ss-rtag warn">{t("rterm.missingShell")}</span>}
      </button>
    );
  };

  const launcher = (
    <div
      className="ss-launcher-veil"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) close("outside");
      }}
      data-testid="session-launcher-veil"
    >
      <div
        ref={box}
        role="dialog"
        aria-modal="true"
        aria-label={t("term.new")}
        className="ss-launcher-dlg ss-pop"
        data-testid="session-menu"
        data-device={device}
        onKeyDown={(e) => {
          const target = e.target as HTMLElement | null;
          const inInput = target?.tagName === "INPUT";
          // ⌘D / Ctrl+D toggles folder picker
          if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "d") {
            e.preventDefault();
            setFolders((v) => !v);
            return;
          }
          // Tab / Shift+Tab switches devices cleanly when not navigating inside an open sub-panel
          if (e.key === "Tab" && remoteTermsOn && !folders && !quickOpen && (!inInput || target?.dataset.testid === "session-filter") && (devices.length > 0 || !remote)) {
            e.preventDefault();
            cycleDevice(e.shiftKey ? -1 : 1);
            return;
          }
          if (e.key === "Escape") {
            if (composing(e)) return;
            e.preventDefault();
            e.stopPropagation();
            if (folders) {
              setFolders(false);
              return;
            }
            if (quickOpen) {
              setQuickOpen(false);
              return;
            }
            if (shellsOpen) {
              closeShells();
              return;
            }
            if (inInput && filter) {
              setFilter("");
              return;
            }
            if (regStep) {
              setRegStep(false);
              filterRef.current?.focus({ preventScroll: true });
              return;
            }
            close("escape");
            return;
          }
          // ↑ ↓ pass over the Terminal row's chevron, so Enter there starts a terminal; → on the row lists the shells
          const navSelector = '[role="menuitem"]:not(.ss-shell-more), .ss-fold, .ss-reg-open';
          if (inInput) {
            if (target?.dataset.testid === "session-filter") {
              if (e.key === "ArrowDown") {
                e.preventDefault();
                const firstItem = list.current?.querySelector<HTMLButtonElement>(navSelector);
                firstItem?.focus({ preventScroll: true });
                firstItem?.scrollIntoView({ block: "nearest" });
                return;
              }
              if (e.key === "ArrowUp") {
                e.preventDefault();
                const allItems = [...(list.current?.querySelectorAll<HTMLButtonElement>(navSelector) ?? [])];
                const lastItem = allItems[allItems.length - 1];
                lastItem?.focus({ preventScroll: true });
                lastItem?.scrollIntoView({ block: "nearest" });
                return;
              }
              if (e.key === "Enter" && !composing(e)) {
                e.preventDefault();
                list.current?.querySelector<HTMLButtonElement>('[role="menuitem"]:not(.off)')?.click();
                return;
              }
            }
            return;
          }
          if (shellsOpen && shellList.current?.contains(document.activeElement) && e.key === "ArrowLeft") {
            e.preventDefault();
            e.stopPropagation();
            closeShells();
            return;
          }
          if (!isRemoteMode && e.key === "ArrowRight" && (document.activeElement === shellMore.current || (document.activeElement as HTMLElement | null)?.dataset.testid === "session-agent-shell") && shellMore.current) {
            e.preventDefault();
            setShellsOpen(true);
            return;
          }
          const items = [...(list.current?.querySelectorAll<HTMLButtonElement>(navSelector) ?? [])];
          const i = items.indexOf((document.activeElement === shellMore.current ? shellRow.current : document.activeElement) as HTMLButtonElement);
          if (e.key === "ArrowDown" || e.key === "ArrowUp" || e.key === "Home" || e.key === "End") {
            if (!items.length) return;
            e.preventDefault();
            if (e.key === "ArrowUp" && i === 0) {
              filterRef.current?.focus({ preventScroll: true });
              return;
            }
            const to = e.key === "ArrowDown" ? (i < 0 ? 0 : i + 1) : e.key === "ArrowUp" ? (i < 0 ? items.length - 1 : i - 1) : e.key === "Home" ? 0 : items.length - 1;
            const next = items[(to + items.length) % items.length];
            next?.focus({ preventScroll: true });
            next?.scrollIntoView({ block: "nearest" });
            return;
          }
          // Printable non-space character typed while focused on a list item appends to filter without dropping the first char
          if (e.key.length === 1 && e.key !== " " && !e.metaKey && !e.ctrlKey && !e.altKey && !composing(e)) {
            e.preventDefault();
            setFilter((prev) => prev + e.key);
            setShellsOpen(false);
            filterRef.current?.focus({ preventScroll: true });
          }
        }}
      >
        {remoteTermsOn ? (
          <RemoteDeviceRail
            device={device}
            devices={devices}
            cloudMachines={cloudMachines}
            remoteOnlyMode={remote}
            quickOpen={quickOpen}
            onPick={(id) => {
              setCloudMsg("");
              selectDevice(id);
            }}
            onToggleQuick={() => setQuickOpen((v) => !v)}
          />
        ) : (
          <div className="ss-launch-head">
            <span className="ss-h">{t("term.new")}</span>
          </div>
        )}
        {quickOpen && remoteTermsOn && (
          <RemoteQuickConnectStrip
            devices={devices}
            remoteOnlyMode={remote}
            onConnect={(seed) => {
              close("pick");
              onConnectMachine?.(seed);
            }}
          />
        )}

        {!currentCloud && <div className="ss-launch-bar">
          {isRemoteMode ? (
            <button
              type="button"
              className={`ss-launch-folder remote${currentDevice.mode === "ssh" ? " ssh" : ""}${folders ? " on" : ""}`}
              aria-expanded={folders}
              title={remoteCwd}
              onClick={() => setFolders((v) => !v)}
              data-testid="session-folder"
            >
              <span className="ss-ic" aria-hidden="true">
                <FolderGlyph />
              </span>
              <span className="ss-lf-name">{remoteCwd === "~" ? "~" : folderName(remoteCwd)}</span>
              <span className="ss-lf-path">{remoteCwd === "~" ? (probing ? t("rterm.probing") : currentDevice.label) : parentPath(remoteCwd) || remoteCwd}</span>
              <ChevronDown size={9} />
            </button>
          ) : (
            <button
              type="button"
              className={`ss-launch-folder${folders ? " on" : ""}`}
              aria-expanded={folders}
              title={at}
              onClick={() => setFolders((v) => !v)}
              data-testid="session-folder"
            >
              <span className="ss-ic" aria-hidden="true">
                <FolderGlyph />
              </span>
              <span className="ss-lf-name">{at ? folderName(at) : t("sessions.findingHome")}</span>
              {at && parentPath(tildePath(at, ss.home)) && <span className="ss-lf-path">{parentPath(tildePath(at, ss.home))}</span>}
              <ChevronDown size={9} />
            </button>
          )}
          <div className="ss-launch-search">
            <span className="ss-launch-search-ic" aria-hidden="true">
              <SearchIcon />
            </span>
            <input
              ref={filterRef}
              type="text"
              className="ss-launch-in"
              value={filter}
              onChange={(e) => {
                const v = e.target.value;
                setFilter(v);
                if (v) setShellsOpen(false);
              }}
              placeholder={t("rterm.filterAgentsPh")}
              aria-label={t("rterm.filterAgentsPh")}
              autoCapitalize="off"
              autoCorrect="off"
              spellCheck={false}
              data-testid="session-filter"
            />
          </div>
        </div>}

        {folders && isRemoteMode && (
          <div className="ss-folders ss-rfolder ss-launch-folders" data-testid="session-folders">
            {["~", ...remoteRecent].map((cwd) => (
              <button
                key={cwd}
                type="button"
                role="menuitem"
                className={`ss-item${remoteCwd === cwd ? " on" : ""}`}
                title={cwd}
                onClick={() => {
                  setRemoteCwd(cwd);
                  setFolders(false);
                }}
                data-testid="session-folder-pick"
              >
                <span className="ss-ic" aria-hidden="true">
                  <FolderGlyph />
                </span>
                <span className="ss-n">{cwd === "~" ? "~" : folderName(cwd)}</span>
                <span className="ss-path">{cwd === "~" ? remoteProbe?.home || "" : parentPath(cwd)}</span>
              </button>
            ))}
            <div className="ss-rfolder-in">
              <input
                value={remoteCwdDraft}
                onChange={(e) => {
                  setRemoteCwdDraft(e.target.value);
                  if (remoteCwdErr) setRemoteCwdErr(false);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !composing(e)) {
                    e.preventDefault();
                    applyRemoteFolder();
                  }
                }}
                placeholder={t("rterm.remoteFolderPh")}
                autoCapitalize="off"
                autoCorrect="off"
                spellCheck={false}
                aria-label={t("rterm.remoteFolder")}
                data-testid="session-remote-cwd-input"
              />
              <button type="button" className="ss-rfolder-go" onClick={applyRemoteFolder} data-testid="session-remote-cwd-apply">
                {t("rterm.remoteFolderApply")}
              </button>
            </div>
            {remoteCwdErr && <div className="ss-rfolder-err">{t("rterm.remoteFolderBad")}</div>}
          </div>
        )}

        {folders && !isRemoteMode && (
          <div className="ss-folders ss-launch-folders" data-testid="session-folders">
            {[...recentFolders, ...(home ? [home] : [])].map((cwd) => (
              <button
                key={cwd}
                type="button"
                role="menuitem"
                className={`ss-item${at && pathKey(cwd) === pathKey(at) ? " on" : ""}`}
                title={cwd}
                onClick={() => {
                  setFolder(cwd);
                  setFolders(false);
                }}
                data-testid="session-folder-pick"
              >
                <span className="ss-ic" aria-hidden="true">
                  <FolderGlyph />
                </span>
                <span className="ss-n">{folderName(cwd)}</span>
                <span className="ss-path">{parentPath(tildePath(cwd, ss.home))}</span>
              </button>
            ))}
            <button type="button" role="menuitem" className="ss-item" onClick={() => void choose()} data-testid="session-choose">
              <span className="ss-ic" />
              <span className="ss-n">{t("sessions.choose")}</span>
            </button>
          </div>
        )}

        {!isRemoteMode && !currentCloud && agents === null && <div className="ss-empty">{t("ss.lookingAgents")}</div>}

        <div ref={list} role="menu" aria-label={t("term.new")} className={`ss-scroll ss-launch-list${more ? " more" : ""}`} data-testid="session-menu-list">
          {regStep && !isRemoteMode && !currentCloud ? (
            <RegistryStep
              query={filter}
              onBack={() => {
                setRegStep(false);
                filterRef.current?.focus({ preventScroll: true });
              }}
              onPick={(r) => {
                close("pick");
                handRegistry({ query: r.agent.name });
                getStore().actions.openSettings("agents");
              }}
            />
          ) : currentCloud ? (
            <div className="ss-cloud-card" data-testid={`session-cloud-panel-${currentCloud.machine.id}`}>
              <div className="ss-cloud-head">
                <span className="ss-cloud-title">
                  <CloudGlyph size={14} />
                  <b>{currentCloud.machine.name}</b>
                  <span className="ss-dev-tab-tag">{t("cloud.badge")}</span>
                </span>
                <span className="ss-cloud-meta">
                  {currentCloud.machine.asleep
                    ? t("cloud.asleep")
                    : currentCloud.machine.connection_id && !currentCloud.machine.disconnected
                      ? t("cloud.connected")
                      : t("cloud.running")}
                  {currentCloud.orgName ? ` · ${currentCloud.orgName}` : ""}
                </span>
              </div>
              {cloudMsg && <p className="ss-cloud-msg">{cloudMsg}</p>}
              <div className="ss-cloud-acts">
                {currentCloud.machine.asleep ? (
                  <button
                    type="button"
                    className="pg-btn pri"
                    disabled={cloudBusy}
                    onClick={async () => {
                      setCloudBusy(true);
                      setCloudMsg("");
                      try {
                        const r = await getStore().actions.cloudStart(currentCloud.machine.id, currentCloud.accountId || undefined);
                        setCloudMsg(r.message || t("cloud.waking", { name: currentCloud.machine.name }));
                        await getStore().actions.loadCloud({ quiet: true });
                      } catch (e) {
                        setCloudMsg(String((e as { message?: string })?.message ?? e));
                      } finally {
                        setCloudBusy(false);
                      }
                    }}
                    data-testid={`session-cloud-wake-${currentCloud.machine.id}`}
                  >
                    {cloudBusy ? t("cloud.wakingBtn") : t("cloud.wake")}
                  </button>
                ) : !(currentCloud.machine.connection_id && !currentCloud.machine.disconnected) && currentCloud.canConnect ? (
                  <button
                    type="button"
                    className="pg-btn pri"
                    disabled={cloudBusy}
                    onClick={async () => {
                      setCloudBusy(true);
                      setCloudMsg("");
                      try {
                        const r = await getStore().actions.cloudConnect(currentCloud.machine.id, currentCloud.accountId || undefined);
                        setCloudMsg(r.message || t("cloud.connectedNote", { name: currentCloud.machine.name }));
                        await getStore().actions.loadCloud({ quiet: true });
                      } catch (e) {
                        setCloudMsg(String((e as { message?: string })?.message ?? e));
                      } finally {
                        setCloudBusy(false);
                      }
                    }}
                    data-testid={`session-cloud-connect-${currentCloud.machine.id}`}
                  >
                    {cloudBusy ? t("cloud.connectingBtn") : t("cloud.connect")}
                  </button>
                ) : null}
                <button
                  type="button"
                  className="pg-btn"
                  onClick={() => {
                    close("pick");
                    getStore().actions.openSettings("general");
                  }}
                  data-testid="session-cloud-manage"
                >
                  {t("cloud.manage")}
                </button>
              </div>
            </div>
          ) : !hasAnyMatch ? (
            <div className="ss-empty">{t("rterm.filterEmpty")}</div>
          ) : isRemoteMode ? (
            <>
              {shellMatches && (
                <div className="ss-shell-row" key="shell">
                  <button type="button" role="menuitem" className="ss-item" title={t("rterm.tip")} onClick={() => pick(SHELL)} data-testid="session-agent-shell">
                    <span className="ss-ic">
                      <TermRowMark agent={null} size={16} />
                    </span>
                    <span className="ss-n">{t("term.shell")}</span>
                    {remoteProbe?.has_tmux && <span className="ss-rtag">{t("rterm.tmux")}</span>}
                  </button>
                </div>
              )}
              {shownRemote.map(remoteRow)}
              {moreRemote.length > 0 && !q && (
                <button
                  type="button"
                  role="menuitem"
                  className="ss-item ss-more"
                  aria-expanded={unfold}
                  onClick={() => setUnfold((v) => !v)}
                  data-testid="session-more"
                >
                  <span className="ss-ic ss-more-ic" aria-hidden="true">
                    {unfold ? "⌄" : "›"}
                  </span>
                  <span className="ss-n">{t("ss.moreAgents")}</span>
                  <span className="ss-missing">{moreRemote.length}</span>
                </button>
              )}
              {(unfold || !!q) && moreRemote.map(remoteRow)}
            </>
          ) : (
            <>
              {ready && shellMatches && (
                <div className="ss-shell-row" key="shell">
                  <button ref={shellRow} type="button" role="menuitem" className="ss-item" title={t("term.shellTip")} onClick={() => pick(SHELL)} data-testid="session-agent-shell">
                    <span className="ss-ic">
                      <TermRowMark agent={null} size={16} />
                    </span>
                    <span className="ss-n ss-n-as">
                      <span className="ss-l">{t("term.shell")}</span>
                    </span>
                  </button>
                  {shells && shells.length > 1 && (
                    <button
                      ref={shellMore}
                      type="button"
                      role="menuitem"
                      className={`ss-item ss-shell-more${shellsOpen ? " on" : ""}`}
                      aria-haspopup="menu"
                      aria-expanded={shellsOpen}
                      aria-label={t("term.shellPick")}
                      title={t("term.shellPick")}
                      onClick={() => setShellsOpen((v) => !v)}
                      data-testid="session-shell-more"
                    >
                      <ChevronRight size={10} />
                    </button>
                  )}
                </div>
              )}
              {ready && shellsOpen && shellMatches && shells && shells.length > 1 && (
                <div ref={shellList} className="ss-shells" role="group" aria-label={t("term.shellPick")} data-testid="session-shells">
                  {shells.map((s) => {
                    const isDefault = defaultShell ? s.id === defaultShell : s.default;
                    return (
                      <button key={s.id} type="button" role="menuitem" className="ss-item" title={s.path} onClick={() => pickShell(s.id)} data-testid="session-shell-pick" data-shell={s.id}>
                        <span className="ss-ic" />
                        <span className="ss-n">{s.label}</span>
                        {isDefault && <span className="ss-missing">{t("term.shellDefault")}</span>}
                      </button>
                    );
                  })}
                </div>
              )}
              {shownLocal.map(row)}
              {moreLocal.length > 0 && !q && (
                <button
                  type="button"
                  role="menuitem"
                  className="ss-item ss-more"
                  aria-expanded={unfold}
                  onClick={() => setUnfold((v) => !v)}
                  data-testid="session-more"
                >
                  <span className="ss-ic ss-more-ic" aria-hidden="true">
                    {unfold ? "⌄" : "›"}
                  </span>
                  <span className="ss-n">{t("ss.moreAgents")}</span>
                  <span className="ss-missing">{moreLocal.length}</span>
                </button>
              )}
              {(unfold || !!q) && moreLocal.map(row)}
            </>
          )}
        </div>
        {more && (
          <button
            type="button"
            className="ss-more-cue"
            tabIndex={-1}
            aria-hidden="true"
            onClick={() => list.current?.scrollBy({ top: list.current.clientHeight - 32, behavior: "smooth" })}
            data-testid="session-menu-more-below"
          >
            <ChevronDown size={10} />
            {t("term.moreBelow")}
          </button>
        )}
        {!remote && hermesOnly(ss.agents) && <AddOmhLine onPick={() => close("pick")} />}
        {!remote && !isRemoteMode && !currentCloud && !regStep && (
          <div className="ss-add-omh" data-testid="session-registry-wrap">
            <button
              type="button"
              className="ss-item ss-add-omh-b"
              onClick={() => {
                setRegStep(true);
                filterRef.current?.focus({ preventScroll: true });
              }}
              data-testid="session-registry"
            >
              <span className="ss-ic">
                <SearchIcon />
              </span>
              <span className="ss-n">{t("ss.regBrowse")}</span>
            </button>
          </div>
        )}
        <div className="ss-launch-foot">
          <span className="ss-launch-hints">
            {remoteTermsOn && (
              <span>
                <kbd>⇥</kbd> {t("rterm.keySwitch")}
              </span>
            )}
            <span>
              <kbd>⌘D</kbd> {t("rterm.keyFolder")}
            </span>
            <span>
              <kbd>↵</kbd> {t("rterm.keyOpen")}
            </span>
          </span>
          <span className="ss-launch-esc">
            <kbd>Esc</kbd>
          </span>
        </div>
      </div>
    </div>
  );

  return createPortal(launcher, document.body);
}

/** How long ago `at` (seconds since the epoch) was: \"now\", \"5m\", \"3h\", \"2d\". */
export function ageOf(at: number, nowMs = Date.now()): string {
  const s = Math.max(0, Math.floor(nowMs / 1000 - at));
  if (s < 60) return t("time.nowShort");
  if (s < 3600) return t("unit.m", { n: Math.floor(s / 60) });
  if (s < 86_400) return t("unit.h", { n: Math.floor(s / 3600) });
  return t("unit.d", { n: Math.floor(s / 86_400) });
}

/** The + menu's one quiet line for a person who has Hermes but not oh-my-hermes: "Add oh-my-hermes" closes the menu
 *  and opens the sidebar's "!" popover (shown again if it was hidden), the one place its installer runs. */
function AddOmhLine({ onPick }: { onPick: () => void }) {
  return (
    <div className="ss-add-omh" data-testid="session-add-omh-wrap">
      <button
        type="button"
        role="menuitem"
        className="ss-item ss-add-omh-b"
        title={t("omh.add.tip")}
        onClick={() => {
          onPick();
          getAddOmh().offer();
        }}
        data-testid="session-add-omh"
      >
        <span className="ss-ic">
          <PlusIcon size={12} />
        </span>
        <span className="ss-n">{t("omh.add.line")}</span>
      </button>
    </div>
  );
}

/** The coding agents the New session tooltip names: every agent the shell offers (in menu order) but oh-my-hermes,
 *  which stays in the + menu. */
const coding = (a: AgentInfo) => a.id !== "omh";

/** The empty section: one "New session" row built like the sidebar's nav rows, opening the same + menu under it.
 *  What it does and the installed coding agents sit in its tooltip; nothing else shows, nothing is centred or boxed. */
function SessionStart() {
  const ss = useSessions();
  const [open, setOpen] = useState(false);
  const [attachSeed, setAttachSeed] = useState<AttachSeed | null>(null);
  const [pickedDevice, setPickedDevice] = useState<string | undefined>(undefined);
  const btn = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (ss.agents === null) void getSessions().loadAgents();
  }, [ss.agents]);
  const names = menuOrder(ss.agents ?? [], [])
    .filter((a) => a.path && coding(a))
    .map((a) => agentDef(a.id).label)
    .join(", ");
  const tip = names ? `${t("term.empty")} ${names}` : t("term.empty");
  return (
    <div className="ss-none" data-testid="session-none">
      <div className="ss-start-w">
        <button
          ref={btn}
          type="button"
          className="ss-start"
          title={tip}
          aria-haspopup="dialog"
          aria-expanded={open}
          onClick={() => {
            setPickedDevice(undefined);
            setOpen((v) => !v);
          }}
          data-testid="session-start"
        >
          <PlusIcon size={16} />
          {t("term.new")}
        </button>
        {open && (
          <NewSessionMenu
            key={pickedDevice ?? "local"}
            initialDevice={pickedDevice}
            onClose={() => setOpen(false)}
            onConnectMachine={(seed) => setAttachSeed(seed)}
            trigger={btn}
          />
        )}
        {attachSeed && (
          <AttachCard
            seed={attachSeed}
            onClose={() => setAttachSeed(null)}
            onDone={(st) => {
              setAttachSeed(null);
              // Adding the first remote device switches SessionList out of SessionStart, so delegate via SessionsHeader
              openNewSessionMenu({ device: st.id });
            }}
          />
        )}
      </div>
    </div>
  );
}

/** Whether session `rec` matches the sidebar search `needle` (a `searchKey`: case ignored, composed): by its name, as
 *  its row shows it, or its folder (which a macOS shell reports decomposed). */
export function sessionMatches(rec: SessionRec, needle: string): boolean {
  if (!needle) return true;
  const name = rec.status === "draft" ? t("ss.newTitle") : pickTitle(rec, folderName(rec.cwd)).title;
  const act = termActs.get(rec.id);
  const mark = termMarkAgent(rec);
  const agentName = mark ? agentLabel(mark, getSessions().getState().agents) : undefined;
  return matchesSearch(needle, name, rec.cwd, rec.onLabel, rec.remoteCwd, act.oscTitle, mark, agentName);
}

/** Who shows a row's "Stop?" (the mounted SessionList). */
const closeAskers = new Set<(id: string) => void>();

/** Ask the row's own "Stop?" for session `id`, as its x does when the close cannot be undone and its program runs:
 *  the main column header's x on a lone terminal, when closeLone left it alone (SessionView). One question, one
 *  policy: the row's. */
export function askCloseRow(id: string): void {
  for (const fn of closeAskers) fn(id);
}

export function SessionList({ needle = "", query = "" }: { needle?: string; query?: string }) {
  const { ui, cloud } = useStore();
  const current = ui.view === "session" ? ui.session : null;
  return <SessionListBody needle={needle} query={query} current={current} lang={ui.lang} cloud={cloud} />;
}

// Grouping and sorting the entire tree on each bot fragment gets expensive. Keep session, split, activity and
// approval subscriptions here, and take only the values the tree displays from the app store.
type ListProps = Pick<AppState, "cloud"> & { needle: string; query: string; current: string | null; lang: string };
const SessionListBody = memo(function SessionListBody({ needle, query, current, lang, cloud }: ListProps) {
  const narrow = useNarrow();
  const ss = useSessions();
  const sp = useSplit();
  useSplitPrune();
  const [selectMode, setSelectMode] = useState(false);
  const [selected, setSelected] = useState<{ id: string; startedAt: number; linkId?: string; title: string; path: string; device: string; active: boolean }[]>([]);
  const [bulkConfirm, setBulkConfirm] = useState<typeof selected | null>(null);
  const [changed, setChanged] = useState(false);
  const closeButton = useRef<HTMLButtonElement>(null);
  const cancelButton = useRef<HTMLButtonElement>(null);
  const resetSelection = useCallback((stale = false) => {
    setSelected([]);
    setBulkConfirm(null);
    setChanged(stale);
  }, []);
  useLayoutEffect(() => resetSelection(), [needle, narrow, resetSelection]);
  useLayoutEffect(() => {
    if (bulkConfirm) cancelButton.current?.focus();
  }, [bulkConfirm]);
  // sessions a bot asks to type into: a collapsed folder's amber dot counts only these waits, never a ring
  const pending = usePendingRequests();
  const asks = useMemo(() => new Set(pending.map((r) => r.sessionId)), [pending]);
  // a row's resolved state feeds its collapsed folder's summary: read again when one changes
  useAgentStatesVersion();
  const [confirm, setConfirm] = useState<string | null>(null);
  const [refocus, setRefocus] = useState<string | null>(null);
  // the header's x asks here (askCloseRow): its row's folder (and parent device / Space if nested) opens so the question shows
  useEffect(() => {
    const ask = (id: string) => {
      const now = getSessions().getState();
      const rec = now.list.find((r) => r.id === id);
      if (!rec) return;
      if (isRemote(rec)) {
        openFolder(`remote:${rec.on}`);
        openFolder(`remote:${rec.on}:${normalizeRemoteCwd(rec.remoteCwd)}`);
      } else {
        openFolder("device:local");
        openFolder(rec.cwd);
        const local = now.list.filter((r) => isTerminalRec(now.agents, r) && !isRemote(r));
        const parent = groupSpaces(withAdded(folderGroups(local), addedFolders(getFolderPrefs()))).find((sp) =>
          sp.worktrees.some((wt) => pathKey(wt.cwd) === pathKey(rec.cwd)),
        );
        if (parent) openFolder(parent.cwd);
      }
      setConfirm(id);
    };
    closeAskers.add(ask);
    return () => void closeAskers.delete(ask);
  }, []);
  // the split the open session is in: its rows carry the split's shape
  const openSplit = current ? groupOf(sp.groups, current) : null;
  // every row in a split shows its shape: the open split's rows plainly, a split not in view dimmed
  const splitOf = (id: string) => {
    const g = paneOf(id) === null ? null : groupOf(sp.groups, id);
    return g ? g.layout : null;
  };
  useEffect(() => {
    if (!refocus) return;
    // the row itself (its × shows only on hover, so it cannot hold focus)
    document.querySelector<HTMLElement>(`[data-testid="session-${CSS.escape(refocus)}"] .ss-open, [data-testid="split-cell"][data-session="${CSS.escape(refocus)}"] .sc-open`)?.focus();
    setRefocus(null);
  }, [refocus]);
  const folders = useFolderPrefs();
  const currentRec = current ? ss.list.find((r) => r.id === current) : undefined;
  const currentGroupKey = currentRec ? (isRemote(currentRec) ? `remote:${currentRec.on}` : currentRec.cwd) : undefined;
  const currentRemoteFolderKey = currentRec && isRemote(currentRec) ? `remote:${currentRec.on}:${normalizeRemoteCwd(currentRec.remoteCwd)}` : undefined;
  // the open terminal's folder (and parent device / Space if nested) opens (reveal)
  useEffect(() => {
    if (currentGroupKey === undefined) return;
    openFolder(currentGroupKey);
    if (currentRemoteFolderKey) {
      openFolder(currentRemoteFolderKey);
    } else if (!currentGroupKey.startsWith("remote:")) {
      openFolder("device:local");
      const now = getSessions().getState();
      const local = now.list.filter((r) => isTerminalRec(now.agents, r) && !isRemote(r));
      const parent = groupSpaces(withAdded(folderGroups(local), addedFolders(getFolderPrefs()))).find((sp) =>
        sp.worktrees.some((wt) => pathKey(wt.cwd) === pathKey(currentGroupKey)),
      );
      if (parent) openFolder(parent.cwd);
    }
  }, [current, currentGroupKey, currentRemoteFolderKey]);
  // ...and stays in view when the region changes size (the dock gains a row, the window shrinks) or rows land above
  // it (a newer folder lists first): only then, never against the person's own scrolling
  const nav = useRef<HTMLElement>(null);
  const navRef = useEdgeFade(nav);
  const rowsKey = ss.list.map((r) => r.id).join(",");
  // the cards on top of the list (no search): a split made or ended moves rows, as a row landing above does
  const cardsKey = needle ? "" : sp.groups.map((g) => groupSessions(g).join("+")).join(",");
  useEffect(() => {
    if (!current) return;
    // a split member's row is its cell in the split's card
    const rowOf = () => nav.current?.querySelector<HTMLElement>(`[data-testid="session-${CSS.escape(current)}"], [data-testid="split-cell"][data-session="${CSS.escape(current)}"]`) ?? null;
    // the band above the region's end is kept for the "more below" chevron (a row reaching into it is hidden)
    const inView = () => {
      const list = nav.current;
      const row = rowOf();
      if (!list || !row) return false;
      const l = list.getBoundingClientRect();
      const r = row.getBoundingClientRect();
      return r.top >= l.top && r.bottom <= l.bottom - CUE_PX;
    };
    // held in view until the person scrolls TERMINALS themselves (wheel, touch, keys, the scrollbar): scrolling BOTS
    // brings the dock in and shrinks this region, which must not undo their own scroll. A scroll the browser makes
    // (the region shrank) does not let go of the row.
    let held = true;
    const keep = () => {
      const row = rowOf();
      if (!held || !row || inView()) return;
      row.scrollIntoView({ block: "nearest" });
    };
    const own = () => {
      held = false;
    };
    const id = requestAnimationFrame(keep);
    const el = nav.current;
    const input = ["wheel", "touchmove", "keydown", "pointerdown"] as const;
    for (const k of input) el?.addEventListener(k, own, { passive: true });
    const ro = typeof ResizeObserver === "function" ? new ResizeObserver(keep) : null;
    if (el) ro?.observe(el);
    return () => {
      cancelAnimationFrame(id);
      for (const k of input) el?.removeEventListener(k, own);
      ro?.disconnect();
    };
  }, [current, folders.collapsed, rowsKey, cardsKey]);
  const cancel = (id: string) => {
    setConfirm(null);
    setRefocus(id);
  };
  // one function for every row (a memoised row keeps its props)
  const ask = useCallback((rec: SessionRec) => {
    // a close that can be undone (Settings › Terminal › Undo window after closing) does not ask first
    if ((rec.status === "running" || rec.status === "starting") && !getSessions().closeUndoable(rec.id)) setConfirm(rec.id);
    else getSessions().close(rec.id);
  }, []);
  countRender("SessionList");
  const peers = usePeers();
  const remoteDevices = useRemoteDevices();
  const terms = ss.list.filter((r) => isTerminalRec(ss.agents, r));
  const stillSelected = useCallback(
    (rows: typeof selected) =>
      rows.length > 0 &&
      rows.every((target) => {
        const live = getSessions().getState().list.find((r) => r.id === target.id);
        return !!live && live.startedAt === target.startedAt && live.linkId === target.linkId;
      }),
    [],
  );
  useLayoutEffect(() => {
    if (!narrow || terms.length < 2) setSelectMode(false);
    if (selected.length && (terms.length < 2 || !stillSelected(selected))) resetSelection(true);
  }, [narrow, terms.length, selected, ss.list, stillSelected, resetSelection]);
  const selectedSet = new Set(selected.map((r) => r.id));
  const toggleSelected = (rec: SessionRec) => {
    setBulkConfirm(null);
    setChanged(false);
    if (selectedSet.has(rec.id)) {
      setSelected(selected.filter((r) => r.id !== rec.id));
      return;
    }
    const title = pickTitle(rec, termFallbackName(rec, ss.agents, narrow)).title;
    const device = isRemote(rec) ? rec.onLabel || rec.on || "" : t("rterm.thisComputer");
    const path = isRemote(rec) ? rec.remoteCwd || "~" : tildePath(rec.cwd, ss.home);
    const active = rec.status === "running" || rec.status === "starting";
    setSelected([...selected, { id: rec.id, startedAt: rec.startedAt, linkId: rec.linkId, title, path, device, active }]);
  };
  const cancelClose = () => {
    setBulkConfirm(null);
    closeButton.current?.focus();
  };
  const executeBulkClose = () => {
    if (!bulkConfirm || !stillSelected(bulkConfirm)) return resetSelection(true);
    const ids = bulkConfirm.map((r) => r.id);
    resetSelection();
    setSelectMode(false);
    for (const id of ids) getSessions().close(id);
  };
  // each row's spinner and age, and a collapsed folder's spinner, follow the terminal's output on their own
  // (termActivity.ts): output never re-renders this list
  // the ages tick while any terminal runs (as one list-wide clock did before)
  const ticking = terms.some((r) => r.status === "running" || r.status === "starting");
  const added = addedFolders(folders);
  const localTerms = terms.filter((r) => !isRemote(r));
  const remoteTerms = terms.filter((r) => isRemote(r));
  const cloudDevices = selectCloudMachines(cloud).filter((c) => !needle || matchesSearch(needle, c.machine.name, c.orgName));
  // 3-tier Device → Folder → Session tree activates whenever any remote or Cloud computer is registered or has sessions
  const multiDevice = remoteDevices.length > 0 || remoteTerms.length > 0 || cloudDevices.length > 0;
  if (terms.length === 0 && added.length === 0 && !multiDevice) return <SessionStart />;
  // with no search typed every split is one card at the top of its folder (or remote folder, from its first
  // pane's session), above that group's lone terminals, and its sessions are not rows in their groups again
  const cards = needle || (narrow && selectMode) ? [] : sp.groups.filter((g) => groupSessions(g).some((id) => terms.some((r) => r.id === id)));
  const inCard = new Set(cards.flatMap(groupSessions));
  const cardRecs = (g: (typeof cards)[number]) => groupSessions(g).flatMap((id) => terms.filter((r) => r.id === id));
  const cardFirst = (g: (typeof cards)[number]) => cardRecs(g)[0]!;
  const cardFolder = (g: (typeof cards)[number]) => pathKey(cardFirst(g).cwd);
  // a row asking "Stop?" (the header's x on a lone terminal) shows whatever the search
  const shown = terms.filter((r) => !inCard.has(r.id) && (r.id === confirm || sessionMatches(r, needle)));
  const firsts = new Set(cards.map((g) => cardFirst(g).id));
  const ordered = folderGroups(localTerms.filter((r) => firsts.has(r.id) || shown.includes(r))).map((g) => ({ cwd: g.cwd, rows: g.rows.filter((r) => !inCard.has(r.id)) }));
  const groups = orderFolders(withAdded(ordered, needle ? added.filter((c) => matchesSearch(needle, c)) : added), folders.order);
  // nest git worktree folders under their parent Space; flatten during search so matching worktrees show directly
  const spaces = needle ? groups.map((g) => ({ cwd: g.cwd, rows: g.rows, worktrees: [] as { cwd: string; label: string; rows: SessionRec[] }[] })) : groupSpaces(groups);
  // every registered remote computer appears in the sidebar (even with 0 open sessions), plus any orphaned remote session
  const remoteGroupMap = new Map<
    string,
    { on: string; label: string; host?: string; mode: "hermes" | "ssh"; state: string; rows: SessionRec[] }
  >();
  for (const d of remoteDevices) {
    remoteGroupMap.set(d.on, {
      on: d.on,
      label: d.label,
      host: d.host,
      mode: d.mode === "ssh" ? "ssh" : "hermes",
      state: d.state,
      rows: [],
    });
  }
  for (const r of remoteTerms) {
    if (!firsts.has(r.id) && !shown.includes(r)) continue;
    const on = r.on!;
    const existing = remoteGroupMap.get(on);
    if (existing) {
      if (!inCard.has(r.id)) existing.rows.push(r);
    } else {
      const peer = peers.find((p) => p.id === on);
      remoteGroupMap.set(on, {
        on,
        label: peer?.label ?? r.onLabel ?? on,
        host: peer?.host,
        mode: peer?.mode === "ssh" ? "ssh" : "hermes",
        state: peer?.mode === "ssh" ? "ready" : (peer?.state ?? "connected"),
        rows: inCard.has(r.id) ? [] : [r],
      });
    }
  }
  const remoteGroups = [...remoteGroupMap.values()].filter((rg) => {
    if (!needle) return true;
    const hasCards = cards.some((c) => isRemote(cardFirst(c)) && cardFirst(c).on === rg.on);
    return rg.rows.length > 0 || hasCards || matchesSearch(needle, rg.label, rg.host);
  });
  // asking before a running session closes, in its row's place (a split member's under its card)
  const confirmRow = (rec: SessionRec) => (
    <div
      key={rec.id}
      className="ss-row ss-confirm"
      role="group"
      aria-label={t("ss.stopIn", { agent: agentDef(rec.agent).label, folder: folderName(rec.cwd) })}
      data-testid={`session-confirm-${rec.id}`}
      onKeyDown={(e) => {
        if (e.key !== "Escape") return;
        e.preventDefault();
        e.stopPropagation();
        cancel(rec.id);
      }}
    >
      <span className="ss-q" title={rec.cwd}>
        {t("ss.stopQ", { agent: agentDef(rec.agent).label })}
      </span>
      <button type="button" className="ss-btn" onClick={() => cancel(rec.id)} autoFocus>
        {t("ss.cancel")}
      </button>
      <button
        type="button"
        className="ss-btn danger"
        onClick={() => {
          setConfirm(null);
          getSessions().close(rec.id);
        }}
        data-testid="session-stop"
      >
        {t("ss.stop")}
      </button>
    </div>
  );
  const renderLocalSpaces = () =>
    spaces.map((g, gi, all) => {
      // a search shows every match, collapsed or not
      const shut = !needle && isCollapsed(folders, g.cwd);
      const mine = cards.filter((c) => !isRemote(cardFirst(c)) && cardFolder(c) === pathKey(g.cwd));
      const wtCards = g.worktrees.map((wt) => cards.filter((c) => !isRemote(cardFirst(c)) && cardFolder(c) === pathKey(wt.cwd)));
      const members = [
        ...mine.flatMap(cardRecs),
        ...g.rows,
        ...g.worktrees.flatMap((wt, wi) => [...wtCards[wi].flatMap(cardRecs), ...wt.rows]),
      ];
      return (
        <div key={g.cwd} className={`tg${shut ? " shut" : ""}`} role="group" aria-label={folderName(g.cwd)} data-testid="term-group" data-cwd={g.cwd} data-collapsed={shut ? "true" : undefined}>
          <FolderHead
            cwd={g.cwd}
            home={ss.home}
            shut={shut}
            index={gi}
            all={all.map((x) => x.cwd)}
            added={isAddedFolder(folders, g.cwd)}
            summary={{ ...folderSummary(members.map((r) => (asks.has(r.id) ? "bell" : termStatus(r, ss.unseen[r.id], agentStateOf(r.id))))), running: members.filter((r) => (r.status === "running" || r.status === "starting") && termMarkAgent(r) !== null).length }}
            flowIds={shut ? members.filter((r) => (r.status === "running" || r.status === "starting") && !isNews(ss.unseen[r.id])).map((r) => r.id) : NO_IDS}
            agentWork={agentWorking(members.filter((r) => r.status === "running" || r.status === "starting").map((r) => agentStateOf(r.id)))}
          />
          {!shut &&
            mine.map((c) => {
              const ids = groupSessions(c);
              const asking = terms.find((r) => r.id === confirm && ids.includes(r.id));
              return (
                <Fragment key={ids.join("+")}>
                  <SplitCard group={c} current={current} list={terms} agents={ss.agents} unseen={ss.unseen} ticking={ticking} lang={lang} onClose={ask} kit={ROW_MENU} />
                  {asking && confirmRow(asking)}
                </Fragment>
              );
            })}
          {!shut &&
            g.rows.map((rec) => {
              if (confirm === rec.id) return confirmRow(rec);
              const rowEl = (
                <TermRow key={rec.id} rec={rec} agents={ss.agents} unseen={ss.unseen[rec.id]} active={current === rec.id} ticking={ticking} lang={lang} onClose={ask} split={splitOf(rec.id)} away={!openSplit || !groupSessions(openSplit).includes(rec.id)} />
              );
              if (!narrow || !selectMode) return rowEl;
              const rowTitle = pickTitle(rec, termFallbackName(rec, ss.agents, narrow)).title;
              return (
                <div key={rec.id} className="ss-mob-check-wrap" data-testid={`session-select-row-${rec.id}`}>
                  <label className="ss-mob-check-hit">
                    <input
                      type="checkbox"
                      className="ss-mob-check"
                      aria-label={t("ss.mob.selectRow", { name: rowTitle })}
                      checked={selectedSet.has(rec.id)}
                      onChange={() => toggleSelected(rec)}
                      data-testid={`session-select-check-${rec.id}`}
                    />
                  </label>
                  <div style={{ flex: 1, minWidth: 0 }}>{rowEl}</div>
                </div>
              );
            })}
          {!shut &&
            g.worktrees.map((wt, wi) => {
              const wMine = wtCards[wi];
              return (
                <div key={wt.cwd} className="tg-wt" data-testid="term-worktree-group" data-cwd={wt.cwd}>
                  <div className="tg-wt-h" title={`${t("space.worktree")} · ${tildePath(wt.cwd, ss.home)}`}>
                    <span className="tg-wt-ic" aria-hidden="true">
                      <WorktreeGlyph />
                    </span>
                    <span className="tg-wt-label" data-testid="term-worktree-label">{wt.label}</span>
                    <button
                      type="button"
                      className="tg-wt-plus"
                      aria-label={t("term.newIn", { name: wt.label })}
                      title={t("term.newIn", { name: wt.label })}
                      onClick={() => openNewSessionMenu(wt.cwd)}
                      data-testid="term-worktree-new"
                    >
                      <PlusIcon size={11} />
                    </button>
                  </div>
                  {wMine.map((c) => {
                    const ids = groupSessions(c);
                    const asking = terms.find((r) => r.id === confirm && ids.includes(r.id));
                    return (
                      <Fragment key={ids.join("+")}>
                        <SplitCard group={c} current={current} list={terms} agents={ss.agents} unseen={ss.unseen} ticking={ticking} lang={lang} onClose={ask} kit={ROW_MENU} />
                        {asking && confirmRow(asking)}
                      </Fragment>
                    );
                  })}
                  {wt.rows.map((rec) =>
                    confirm === rec.id ? (
                      confirmRow(rec)
                    ) : (
                      <TermRow key={rec.id} rec={rec} agents={ss.agents} unseen={ss.unseen[rec.id]} active={current === rec.id} ticking={ticking} lang={lang} onClose={ask} split={splitOf(rec.id)} away={!openSplit || !groupSessions(openSplit).includes(rec.id)} />
                    ),
                  )}
                </div>
              );
            })}
        </div>
      );
    });
  const localShut = !needle && isCollapsed(folders, "device:local");
  const localRunning = localTerms.filter((r) => r.status === "running" || r.status === "starting").length;
  return (
    <nav ref={navRef} className="bot-list ss-list" aria-label={t("nav.terminals")} data-testid="session-list">
      {narrow && terms.length >= 2 && (
        <div className="ss-mob-bar" data-testid="session-mobile-bar">
          <div className="ss-mob-group">
            {selectMode && selected.length > 0 && (
              <button
                type="button"
                className="ss-mob-btn danger"
                ref={closeButton}
                onClick={() => (stillSelected(selected) ? setBulkConfirm(selected) : resetSelection(true))}
                data-testid="session-bulk-close"
              >
                {t("ss.mob.closeSelected", { n: selected.length })}
              </button>
            )}
            <button
              type="button"
              className={`ss-mob-btn${selectMode ? " on" : ""}`}
              onClick={() => {
                setSelectMode((v) => !v);
                resetSelection();
              }}
              data-testid="session-select-toggle"
            >
              {selectMode ? t("ss.mob.done") : t("ss.mob.select")}
            </button>
          </div>
        </div>
      )}
      {narrow && changed && (
        <div className="ss-mob-changed" role="status" data-testid="session-bulk-changed">
          {t("ss.mob.changed")}
        </div>
      )}
      {narrow && bulkConfirm && (
        <div
          className="ss-mob-confirm"
          role="alertdialog"
          aria-labelledby="ss-mob-question"
          aria-describedby="ss-mob-targets"
          data-testid="session-bulk-confirm"
          onKeyDown={(e) => {
            if (e.key !== "Escape" || composing(e)) return;
            e.preventDefault();
            e.stopPropagation();
            cancelClose();
          }}
        >
          <span id="ss-mob-question">{t("ss.mob.confirmActive", { n: bulkConfirm.filter((r) => r.active).length })}</span>
          <ul id="ss-mob-targets" tabIndex={0}>
            {bulkConfirm.map((r) => (
              <li key={r.id}>
                <strong><bdi>{r.title}</bdi></strong> · <bdi>{r.device}</bdi>
                <div dir="auto">{r.path}</div>
              </li>
            ))}
          </ul>
          <div className="ss-mob-confirm-acts">
            <button type="button" className="ss-mob-btn" ref={cancelButton} onClick={cancelClose} data-testid="session-bulk-cancel">
              {t("ss.cancel")}
            </button>
            <button type="button" className="ss-mob-btn danger" onClick={executeBulkClose} data-testid="session-bulk-confirm-yes">
              {t("ss.mob.confirmClose")}
            </button>
          </div>
        </div>
      )}
      {needle && groups.length === 0 && remoteGroups.length === 0 && cloudDevices.length === 0 && (
        <div className="bot-empty" data-testid="session-none-match">
          {t("side.noSession", { q: query })}
        </div>
      )}
      {multiDevice ? (
        <>
          <div className={`tg-dev tg-dev-local${localShut ? " shut" : ""}`} role="group" aria-label={t("rterm.thisComputer")} data-testid="term-local-group" data-collapsed={localShut ? "true" : undefined}>
            <LocalDeviceHead shut={localShut} running={localRunning} count={localTerms.length} />
            {!localShut && (
              <div className="tg-dev-body">
                {spaces.length > 0 ? (
                  renderLocalSpaces()
                ) : (
                  !needle && (
                    <button
                      type="button"
                      className="tg-dev-empty"
                      onClick={() => openNewSessionMenu({ device: "local" })}
                      data-testid="term-local-empty"
                    >
                      {t("rterm.emptyDevice")}
                    </button>
                  )
                )}
              </div>
            )}
          </div>
          {remoteGroups.map((rg) => {
            const key = `remote:${rg.on}`;
            const shut = !needle && isCollapsed(folders, key);
            const mine = cards.filter((c) => isRemote(cardFirst(c)) && cardFirst(c).on === rg.on);
            const members = [...mine.flatMap(cardRecs), ...rg.rows];
            // Group remote folders by each card's primary pane (matching local folder grouping) so multi-folder splits never create phantom empty folder headers
            const remoteFolders = remoteFolderGroups([...mine.map(cardFirst), ...rg.rows]);
            return (
              <Fragment key={key}>
                <div className="tg-dev-sep" role="separator" />
                <div className={`tg tg-dev tg-remote${shut ? " shut" : ""}`} role="group" aria-label={rg.label} data-testid="term-remote-group" data-on={rg.on} data-collapsed={shut ? "true" : undefined}>
                  <RemoteGroupHead
                    on={rg.on}
                    label={rg.label}
                    host={rg.host}
                    mode={rg.mode}
                    state={rg.state}
                    shut={shut}
                    running={members.filter((r) => r.status === "running" || r.status === "starting").length}
                    count={members.length}
                  />
                  {!shut && (
                    <div className="tg-dev-body">
                      {members.length === 0 ? (
                        <button
                          type="button"
                          className="tg-dev-empty"
                          onClick={() => openNewSessionMenu({ device: rg.on })}
                          data-testid={`term-remote-empty-${rg.on}`}
                        >
                          {t("rterm.emptyDevice")}
                        </button>
                      ) : (
                        remoteFolders.map((rf) => {
                          const fKey = `remote:${rg.on}:${rf.cwd}`;
                          const fShut = !needle && isCollapsed(folders, fKey);
                          const fMine = mine.filter((c) => normalizeRemoteCwd(cardFirst(c).remoteCwd) === rf.cwd);
                          const fRows = rg.rows.filter((r) => normalizeRemoteCwd(r.remoteCwd) === rf.cwd);
                          const fCount = fMine.reduce((n, c) => n + cardRecs(c).length, 0) + fRows.length;
                          return (
                            <div
                              key={fKey}
                              className={`tg-rfolder${fShut ? " shut" : ""}`}
                              role="group"
                              aria-label={rf.cwd === "~" ? "~" : folderName(rf.cwd)}
                              data-testid="term-remote-folder"
                              data-on={rg.on}
                              data-cwd={rf.cwd}
                              data-collapsed={fShut ? "true" : undefined}
                            >
                              <RemoteFolderHead on={rg.on} label={rg.label} cwd={rf.cwd} shut={fShut} count={fCount} />
                              {!fShut &&
                                fMine.map((c) => {
                                  const ids = groupSessions(c);
                                  const asking = terms.find((r) => r.id === confirm && ids.includes(r.id));
                                  return (
                                    <Fragment key={ids.join("+")}>
                                      <SplitCard group={c} current={current} list={terms} agents={ss.agents} unseen={ss.unseen} ticking={ticking} lang={lang} onClose={ask} kit={ROW_MENU} />
                                      {asking && confirmRow(asking)}
                                    </Fragment>
                                  );
                                })}
                              {!fShut &&
                                fRows.map((rec) =>
                                  confirm === rec.id ? (
                                    confirmRow(rec)
                                  ) : (
                                    <TermRow key={rec.id} rec={rec} agents={ss.agents} unseen={ss.unseen[rec.id]} active={current === rec.id} ticking={ticking} lang={lang} onClose={ask} split={splitOf(rec.id)} away={!openSplit || !groupSessions(openSplit).includes(rec.id)} />
                                  ),
                                )}
                            </div>
                          );
                        })
                      )}
                    </div>
                  )}
                </div>
              </Fragment>
            );
          })}
          {cloudDevices.map((c) => {
            const m = c.machine;
            const linked = !!m.connection_id && !m.disconnected;
            const dot = m.missing ? "failed" : m.asleep ? "asleep" : linked ? "connected" : "ready";
            return (
              <Fragment key={`cloud:${m.id}`}>
                <div className="tg-dev-sep" role="separator" />
                <div
                  className={`tg tg-dev tg-cloud${m.asleep ? " asleep" : ""}`}
                  role="group"
                  aria-label={`${t("cloud.badge")} · ${m.name}`}
                  data-testid="term-cloud-group"
                  data-cloud-id={m.id}
                >
                  <div className="tg-dev-h tg-cloud-h">
                    <button
                      type="button"
                      className="tg-dev-open"
                      onClick={() => getStore().actions.openSettings("general")}
                      title={[c.orgName, m.name].filter(Boolean).join(" · ")}
                      data-testid={`term-cloud-open-${m.id}`}
                    >
                      <span className={`tg-dev-dot ${dot}`} aria-hidden="true" />
                      <span className="tg-ic">
                        <CloudGlyph size={12} />
                      </span>
                      <span className="tg-dev-n">{m.name}</span>
                      <span className="tg-cloud-tag">{t("cloud.badge")}</span>
                    </button>
                    {m.asleep && !m.missing && (
                      <button
                        type="button"
                        className="tg-cloud-act"
                        onClick={() => void getStore().actions.cloudStart(m.id, c.accountId || undefined).then(() => getStore().actions.loadCloud({ quiet: true })).catch(() => {})}
                        data-testid={`term-cloud-wake-${m.id}`}
                      >
                        {t("cloud.wake")}
                      </button>
                    )}
                  </div>
                </div>
              </Fragment>
            );
          })}
        </>
      ) : (
        renderLocalSpaces()
      )}
    </nav>
  );
});

/** Local computer device header in the 3-tier multi-device sidebar tree (`This computer`, with `+` defaulting to local). */
function LocalDeviceHead({ shut, running, count }: { shut: boolean; running: number; count: number }) {
  const toggle = () => setFolderPrefs(toggleFolder(getFolderPrefs(), "device:local"));
  return (
    <div className="tg-dev-h tg-local-h" data-testid="term-local-group-head">
      <button
        type="button"
        className="tg-dev-open"
        aria-expanded={!shut}
        aria-label={t(shut ? "term.folderOpen" : "term.folderClose", { name: t("rterm.thisComputer") })}
        onClick={toggle}
        data-testid="term-local-group-toggle"
      >
        <span className="tg-chev" aria-hidden="true">{shut ? <ChevronRight size={9} /> : <ChevronDown size={9} />}</span>
        <span className="tg-ic tg-local-ic">
          <LaptopGlyph size={12} />
        </span>
        <span className="tg-dev-n">{t("rterm.thisComputer")}</span>
        {(running > 0 || count > 0) && (
          <span className="tg-dev-b">
            {running > 0 ? t("term.folderRunning", { n: running }) : count === 1 ? t("term.folderCount1") : t("term.folderCountN", { n: count })}
          </span>
        )}
      </button>
      <button
        type="button"
        className="tg-dev-plus"
        aria-label={t("rterm.newOn", { computer: t("rterm.thisComputer") })}
        title={t("rterm.newOn", { computer: t("rterm.thisComputer") })}
        onClick={() => openNewSessionMenu({ device: "local" })}
        data-testid="term-local-group-new"
      >
        <PlusIcon size={12} />
      </button>
    </div>
  );
}

/** A remote computer's collapsible device header in TERMINALS (with live status dot and + to open a new terminal on it). */
function RemoteGroupHead({
  on,
  label,
  host,
  mode,
  state,
  shut,
  running,
  count,
}: {
  on: string;
  label: string;
  host?: string;
  mode: "hermes" | "ssh";
  state: string;
  shut: boolean;
  running: number;
  count: number;
}) {
  const key = `remote:${on}`;
  const toggle = () => setFolderPrefs(toggleFolder(getFolderPrefs(), key));
  return (
    <div className={`tg-dev-h tg-remote-h${mode === "ssh" ? " ssh" : ""}`} title={host || label} data-testid="term-remote-group-head" data-on={on}>
      <button type="button" className="tg-dev-open" aria-expanded={!shut} aria-label={t(shut ? "term.folderOpen" : "term.folderClose", { name: label })} onClick={toggle} data-testid="term-remote-group-toggle">
        <span className="tg-chev" aria-hidden="true">{shut ? <ChevronRight size={9} /> : <ChevronDown size={9} />}</span>
        <span className="tg-ic tg-remote-ic">
          <MachineGlyph size={12} />
        </span>
        <span className="tg-dev-n">{label}</span>
        <span className="tg-dev-b tg-remote-b">
          <span className={`ss-dev-dot ${state}`} aria-hidden="true" />
          {mode === "ssh" ? t("rterm.sshOnly") : running > 0 ? t("term.folderRunning", { n: running }) : count > 0 ? (count === 1 ? t("term.folderCount1") : t("term.folderCountN", { n: count })) : null}
        </span>
      </button>
      <button
        type="button"
        className="tg-dev-plus tg-remote-plus"
        aria-label={t("rterm.newOn", { computer: label })}
        title={t("rterm.newOn", { computer: label })}
        onClick={() => openNewSessionMenu({ device: on })}
        data-testid="term-remote-group-new"
      >
        <PlusIcon size={12} />
      </button>
    </div>
  );
}

/** A remote folder row nested under a remote computer in the 3-tier sidebar tree (with per-folder `+`). */
function RemoteFolderHead({ on, label, cwd, shut, count }: { on: string; label: string; cwd: string; shut: boolean; count: number }) {
  const fKey = `remote:${on}:${cwd}`;
  const name = cwd === "~" ? "~" : folderName(cwd);
  const sub = cwd === "~" ? "" : parentPath(cwd);
  const toggle = () => setFolderPrefs(toggleFolder(getFolderPrefs(), fKey));
  return (
    <div className="tg-rfolder-h" title={cwd} data-testid="term-remote-folder-head" data-cwd={cwd}>
      <button
        type="button"
        className="tg-rfolder-open"
        aria-expanded={!shut}
        aria-label={t(shut ? "term.folderOpen" : "term.folderClose", { name })}
        onClick={toggle}
        data-testid="term-remote-folder-toggle"
      >
        <span className="tg-chev" aria-hidden="true">{shut ? <ChevronRight size={9} /> : <ChevronDown size={9} />}</span>
        <span className="tg-ic">
          <FolderGlyph />
        </span>
        <span className="tg-rfolder-n">{name}</span>
        {sub && <span className="tg-rfolder-sub">{sub}</span>}
        {shut && <span className="tg-rfolder-cnt">{count}</span>}
      </button>
      <button
        type="button"
        className="tg-rfolder-plus"
        aria-label={t("rterm.newInFolder", { folder: name, computer: label })}
        title={t("rterm.newInFolder", { folder: name, computer: label })}
        onClick={() => openNewSessionMenu({ device: on, folder: cwd })}
        data-testid="term-remote-folder-new"
      >
        <PlusIcon size={11} />
      </button>
    </div>
  );
}

/** Minimal geometric Space mark (layered workspace), replacing both the amber folder and boxed 2-letter monogram. */
function SpaceGlyph() {
  return (
    <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.45" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="2.25" y="2.75" width="11.5" height="10.5" rx="2.5" />
      <path d="M2.25 6.25h11.5" />
      <path d="M6.25 6.25v7" />
    </svg>
  );
}

/** Quiet git-branch fork glyph for nested worktrees under a Space. */
function WorktreeGlyph() {
  return (
    <svg width="11" height="11" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="4.5" cy="3.5" r="1.75" />
      <circle cx="4.5" cy="12.5" r="1.75" />
      <circle cx="11.5" cy="5.5" r="1.75" />
      <path d="M4.5 5.25v5.5M11.5 7.25c0 2.2-1.8 3.25-7 3.25" />
    </svg>
  );
}

/** A small folder outline, the TERMINALS group header's icon. */
function FolderGlyph() {
  return (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinejoin="round" aria-hidden="true">
      <path d="M3.5 7.5A2 2 0 0 1 5.5 5.5h4l2 2.2h7a2 2 0 0 1 2 2v7.8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2Z" />
    </svg>
  );
}

/** "Collapse all" / "Expand all" for the TERMINALS folders, in the section header next to its +. */
function CollapseAllButton() {
  const ss = useSessions();
  const prefs = useFolderPrefs();
  // one entry per folder, however a session and an added folder spell it
  const all = withAdded(folderGroups(ss.list.filter((r) => isTerminalRec(ss.agents, r) && !isRemote(r))), addedFolders(prefs)).map((g) => g.cwd);
  if (all.length < 2) return null;
  const shut = allCollapsed(prefs, all);
  const label = shut ? t("term.expandAll") : t("term.collapseAll");
  return (
    <button type="button" className="ss-plus ss-fold-all" aria-label={label} title={label} onClick={() => setFolderPrefs(setAllFolders(getFolderPrefs(), all, !shut))} data-testid="term-collapse-all" data-all={shut ? "collapsed" : "expanded"}>
      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        {shut ? <path d="m7 9 5-5 5 5M7 15l5 5 5-5" /> : <path d="m7 4 5 5 5-5M7 20l5-5 5 5" />}
      </svg>
    </button>
  );
}

/** Drag folder headers to reorder them: the header under the pointer is where it goes (saved on this computer). */
function useFolderDrag(cwd: string, all: readonly string[]) {
  return (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.button !== 0 || (e.target as Element).closest("button:not(.tg-open)")) return;
    const sx = e.clientX;
    const sy = e.clientY;
    const head = e.currentTarget;
    let moving = false;
    const heads = () => [...(head.closest(".ss-list")?.querySelectorAll<HTMLElement>(".tg-h") ?? [])];
    const slot = (y: number) => {
      const hs = heads();
      const i = hs.findIndex((h) => {
        const g = h.closest(".tg")!.getBoundingClientRect();
        return y >= g.top && y <= g.bottom;
      });
      return i;
    };
    const move = (ev: PointerEvent) => {
      if (!moving && Math.hypot(ev.clientX - sx, ev.clientY - sy) < 5) return;
      moving = true;
      head.classList.add("lifted");
      const to = slot(ev.clientY);
      for (const [i, h] of heads().entries()) h.classList.toggle("drop", i === to && h !== head);
    };
    const up = (ev: PointerEvent) => {
      removeEventListener("pointermove", move);
      removeEventListener("pointerup", up);
      head.classList.remove("lifted");
      for (const h of heads()) h.classList.remove("drop");
      if (!moving) return;
      const to = slot(ev.clientY);
      if (to >= 0 && all[to] !== cwd) setFolderPrefs({ ...getFolderPrefs(), order: moveFolder(all, cwd, to) });
      // the click that follows a drag toggles nothing
      const stop = (c: MouseEvent) => {
        c.stopPropagation();
        c.preventDefault();
      };
      addEventListener("click", stop, { capture: true, once: true });
      setTimeout(() => removeEventListener("click", stop, { capture: true }), 0);
    };
    addEventListener("pointermove", move);
    addEventListener("pointerup", up);
  };
}

const NO_IDS: readonly string[] = [];

/** A TERMINALS group's header, Orca-style: a chevron that collapses its sessions (kept on this computer), the
 *  folder's name (semibold) and its git branch in small grey; collapsed, it shows how many sessions it holds and
 *  their live summary (the spinner while one prints, the amber dot while one waits for you, a red dot when one
 *  failed). Right-click: New terminal here, Collapse others, Show in Finder, New folder…, and for a folder the person
 *  added (`added`) Remove from list. Drag to reorder. */
function FolderHead({ cwd, home, shut, index, all, added, summary: base, flowIds, agentWork }: { cwd: string; home: string | null; shut: boolean; index: number; all: string[]; added: boolean; summary: ReturnType<typeof folderSummary> & { running: number }; flowIds: readonly string[]; agentWork: boolean }) {
  // the spinner: output flows in one of its running sessions that is not waiting for the person (termStatus's
  // "busy"), followed here and not through the list
  // (or its Claude Code or Codex says it works: the base summary, from each row's resolved state)
  const busy = useAnyFlowing(flowIds);
  const summary = { ...base, busy: busy || base.busy };
  const [branch, setBranch] = useState("");
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const drag = useFolderDrag(cwd, all);
  // the repository's git state (rule 62, folderGit.ts): read while this header is on screen, again soon after the
  // agent in one of its terminals says it stopped working (its own state, never output flowing); null (off, not a
  // repository, a read that failed) keeps the HEAD branch below
  const headRef = useRef<HTMLDivElement>(null);
  const git = useFolderGit(cwd, headRef, agentWork);
  const face = git && gitFace(git);
  useEffect(() => {
    let live = true;
    if (cwd)
      void getHost()
        .branch(cwd)
        .then((b) => live && setBranch(b))
        .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [cwd]);
  const name = folderName(cwd);
  const badge = spaceBadge(cwd);
  // a shell asked to start here ran in another folder: this one is no longer on disk (Remove from list still works)
  const gone = useGoneFolders().includes(pathKey(cwd));
  const toggle = () => setFolderPrefs(toggleFolder(getFolderPrefs(), cwd));
  return (
    <div
      ref={headRef}
      className={`tg-h${index === 0 ? " first" : ""}`}
      title={tildePath(cwd, home)}
      data-testid="term-group-head"
      onPointerDown={drag}
      onContextMenu={(e) => {
        e.preventDefault();
        const side = e.currentTarget.closest(".side")?.getBoundingClientRect();
        const right = (side?.right ?? innerWidth) - 6;
        setMenu({ x: Math.max(6, Math.min(e.clientX, right - MENU_W_PX)), y: Math.max(6, Math.min(e.clientY, innerHeight - menuHeight(added ? 5 : 4) - 6)) });
      }}
    >
      <button type="button" className="tg-open" aria-expanded={!shut} aria-label={t(shut ? "term.folderOpen" : "term.folderClose", { name })} onClick={toggle} data-testid="term-group-toggle">
        <span className="tg-chev" aria-hidden="true">{shut ? <ChevronRight size={9} /> : <ChevronDown size={9} />}</span>
        <span className="tg-ic">
          <span className="tg-space-badge" data-space-icon="true" data-tone={badge.tone} aria-hidden="true">
            <SpaceGlyph />
          </span>
        </span>
        <span className="tg-n">{name}</span>
        {shut && (
          <span className="tg-sum" data-testid="term-group-summary" data-busy={summary.busy ? "true" : undefined} data-needs={summary.needs ? "true" : undefined} data-news={summary.news ? "true" : undefined} data-failed={summary.failed ? "true" : undefined}>
            {summary.busy && <TermStatusGlyph status="busy" />}
            {summary.running > 0 && (
              <>
                <span className="tg-run" data-testid="term-group-running">
                  {t("term.folderRunning", { n: summary.running })}
                </span>
                <span aria-hidden="true">·</span>
              </>
            )}
            {/* the count says what it counts: "2 sessions", never a bare number */}
            <span className="tg-count" data-testid="term-group-count" data-n={summary.count}>
              {summary.count === 1 ? t("term.folderCount1") : t("term.folderCountN", { n: summary.count })}
            </span>
            {summary.needs && <span className="tg-dot needs" title={t("row.needsAnswer")} />}
            {summary.news && <span className="tg-dot news" title={t("ss.mark.news")} />}
            {summary.failed && <span className="tg-dot err" title={t("ss.mark.error")} />}
          </span>
        )}
        {!shut && (summary.needs || summary.running > 0 || summary.failed) && (
          <span
            className="tg-rollup"
            data-testid="term-group-rollup"
            data-running={summary.running > 0 ? summary.running : undefined}
            data-needs={summary.needs ? "true" : undefined}
            data-failed={summary.failed ? "true" : undefined}
          >
            {summary.running > 0 && (
              <span className="tg-run" title={t("space.rollupRun", { n: summary.running })}>
                {t("space.rollupRun", { n: summary.running })}
              </span>
            )}
            {summary.needs && <span className="tg-dot needs" title={t("space.rollupWait")} />}
            {summary.failed && <span className="tg-dot err" title={t("ss.mark.error")} />}
          </span>
        )}
        {/* where the folder is: the folder it sits in, from home (the name above does not say which "khope", and its
            full path would only say that name again and cut the branch), then its branch; the full path is the
            header's tooltip */}
        <span className="tg-b" data-testid="term-group-path">
          {parentPath(tildePath(cwd, home)) || tildePath(cwd, home)}
          {face ? (
            <>
              {" · "}
              <span className="tg-git" title={face.tip} data-testid="term-group-git">
                <span data-testid="term-group-branch">{face.name}</span>
                {face.changed && <span className="tg-gc" data-testid="term-group-changed">{face.changed}</span>}
                {face.ahead && <span className="tg-ga" data-testid="term-group-ahead">{face.ahead}</span>}
                {face.behind && <span className="tg-ga" data-testid="term-group-behind">{face.behind}</span>}
              </span>
            </>
          ) : (
            branch && (
              <>
                {" · "}
                <span data-testid="term-group-branch">{branch}</span>
              </>
            )
          )}
        </span>
      </button>
      <button
        type="button"
        className="tg-plus"
        aria-label={t("term.newIn", { name })}
        title={t("term.newIn", { name })}
        onPointerDown={(e) => e.stopPropagation()}
        onClick={() => openNewSessionMenu(cwd)}
        data-testid="term-group-new"
      >
        <PlusIcon size={12} />
      </button>
      {/* an added folder no session runs in: one quiet line, inside the header so a right-click on it is the folder's.
          A folder found gone says that instead, with or without sessions listed under it. */}
      {!shut && gone ? (
        <div className="tg-empty gone" title={t("term.folderGone")} data-testid="term-group-gone">
          {t("term.folderGone")}
        </div>
      ) : (
        !shut &&
        summary.count === 0 && (
          <div className="tg-empty" title={t("term.folderEmpty")} data-testid="term-group-empty">
            {t("term.folderEmpty")}
          </div>
        )
      )}
      {menu && <FolderMenu at={menu} cwd={cwd} all={all} added={added} onDismiss={() => setMenu(null)} />}
    </div>
  );
}

/** A folder header's right-click menu: New terminal here (the + menu's Shell in that folder), Collapse others,
 *  Show in Finder, New folder… (as the background menu's) and, only for a folder the person added, Remove from list
 *  (the list forgets it; nothing on disk changes and its sessions go on). */
function FolderMenu({ at, cwd, all, added, onDismiss }: { at: { x: number; y: number }; cwd: string; all: string[]; added: boolean; onDismiss: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    ref.current?.querySelector<HTMLButtonElement>("button")?.focus();
    const onDown = (e: globalThis.MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onDismiss();
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [onDismiss]);
  const items: [string, string, () => void][] = [
    ["term-folder-new", t("term.here"), () => void getSessions().startTerminal(SHELL, cwd)],
    ["term-folder-others", t("term.collapseOthers"), () => setFolderPrefs(collapseOthers(getFolderPrefs(), all, cwd))],
    ["term-folder-reveal", revealWord(), () => void getHost().reveal(cwd).catch(() => undefined)],
    ["term-folder-add", t("term.newFolder"), () => void addTermFolder()],
    ...(added ? ([["term-folder-remove", t("term.folderRemove"), () => (setFolderGone(cwd, false), setFolderPrefs(removeFolder(getFolderPrefs(), cwd)))]] as [string, string, () => void][]) : []),
  ];
  return (
    <div
      ref={ref}
      className="row-menu"
      style={{ left: at.x, top: at.y }}
      role="menu"
      aria-label={folderName(cwd)}
      data-testid="term-folder-menu"
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          e.stopPropagation();
          onDismiss();
          return;
        }
        const btns = [...(ref.current?.querySelectorAll<HTMLButtonElement>("button") ?? [])];
        const i = btns.indexOf(document.activeElement as HTMLButtonElement);
        const to = e.key === "ArrowDown" ? i + 1 : e.key === "ArrowUp" ? i - 1 + btns.length : null;
        if (to === null) return;
        e.preventDefault();
        btns[to % btns.length]?.focus();
      }}
    >
      {items.map(([id, label, run]) => (
        <button
          key={id}
          type="button"
          role="menuitem"
          className="row-mi"
          data-testid={id}
          onClick={() => {
            onDismiss();
            run();
          }}
        >
          {label}
        </button>
      ))}
    </div>
  );
}

/** The row's status glyph, 12px: an amber arc spinning while output flows (static under reduced motion), a small
 *  accent dot when it rang unseen (news: it may have finished or be waiting), the warning triangle only for a wait
 *  omher knows (a bot's request to type into it), a green outlined check on exit 0, a red x on a non-zero exit;
 *  nothing when idle. */
export function TermStatusGlyph({ status }: { status: TermStatus }) {
  const label =
    status === "busy" ? t("term.st.busy") : status === "news" ? t("ss.mark.news") : status === "bell" ? t("row.needsAnswer") : status === "ok" ? t("ss.at.done") : status === "err" ? t("ss.mark.error") : "";
  return (
    <span className={`tst${status ? ` ${status}` : ""}`} data-testid="term-status" data-status={status ?? "idle"} role={status ? "img" : undefined} aria-label={label || undefined} title={label || undefined}>
      {status === "busy" && (
        <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
          <path d="M6 1.6A4.4 4.4 0 1 1 1.6 6" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
        </svg>
      )}
      {status === "ok" && (
        <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
          <circle cx="6" cy="6" r="5" fill="none" stroke="currentColor" strokeWidth="1.2" />
          <path d="M3.7 6.2 5.3 7.8 8.4 4.4" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      )}
      {status === "err" && (
        <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
          <path d="M3.4 3.4 8.6 8.6M8.6 3.4 3.4 8.6" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
        </svg>
      )}
      {status === "news" && <StateSign mark="news" />}
      {status === "bell" && <StateSign mark="needs" />}
    </span>
  );
}

/** `now`, `12m`, `3h`, `2d` since `ms`. */
const ageMs = (ms: number, now: number) => ageOf(ms / 1000, now);

/** What a session row's menu offers, in order: Rename, Reveal the folder, Open the folder in the system terminal,
 *  Copy the conversation id (only when the agent reported one), New session here, Close session. */
export function rowMenuItems(rec: Pick<SessionRec, "cwd" | "agentSession">): RowAction[] {
  return ["rename", ...(rec.cwd ? (["reveal", "terminal"] as const) : []), ...(rec.agentSession ? (["copy"] as const) : []), "here", "close"];
}
/** A TERMINALS row's menu: Rename, Reveal, Open in the system terminal, Copy link (its `omher://terminal/…`),
 *  Hand to <bot> (its folder, when a bot of this computer is online: `canHand`), New terminal here, Close. */
export function termMenuItems(rec: Pick<SessionRec, "cwd" | "linkId"> & Partial<Pick<SessionRec, "agent" | "on">>, canHand = false, canMove = false): RowAction[] {
  // a row on another computer (rule 68): its folder is this computer's home, so no Reveal, system terminal, Hand or New
  // terminal here; End session ends its tmux session there
  if (isRemote({ agent: rec.agent ?? "", on: rec.on })) return ["rename", ...(rec.linkId ? (["link"] as const) : []), "end", "close"];
  // Continue on another computer (rule 70): a Claude Code row's conversation, when convMove.ts `canMove` says so
  return ["rename", ...(rec.cwd ? (["reveal", "terminal"] as const) : []), ...(rec.linkId ? (["link"] as const) : []), ...(rec.cwd && canHand ? (["hand"] as const) : []), ...(canMove ? (["move"] as const) : []), "here", "close"];
}
export type RowAction = "rename" | "reveal" | "terminal" | "copy" | "link" | "hand" | "move" | "here" | "end" | "close";

/** \"Show in Finder\" on macOS, \"Show in Explorer\" on Windows, \"Show in file manager\" elsewhere. */
const revealWord = () => {
  const ua = typeof navigator === "undefined" ? "" : navigator.userAgent;
  return t(/Windows/i.test(ua) ? "md.explorer" : /Mac/i.test(ua) ? "md.finder" : "ss.menu.files");
};

const ROW_ACTION_LABEL: Record<RowAction, () => string> = {
  rename: () => t("ss.rename"),
  reveal: revealWord,
  terminal: () => t("ss.menu.terminal"),
  copy: () => t("ss.menu.copyId"),
  link: () => t("tlink.copy"),
  hand: handLabel,
  move: () => t("cmove.menu"),
  here: () => t("term.here"),
  end: () => t("rterm.end"),
  close: () => t("ss.close"),
};
const ROW_ACTION_ID: Record<RowAction, string> = {
  rename: "session-rename",
  reveal: "session-reveal",
  terminal: "session-system-terminal",
  copy: "session-copy-id",
  link: "session-copy-link",
  hand: "session-hand",
  move: "session-move",
  here: "session-new-here",
  end: "session-remote-end",
  close: "session-menu-close",
};

/** Right-click menu of a session row (rowMenuItems). Placed at the pointer, inside the window. Arrow keys move,
 *  Home / End jump, Enter picks, Esc closes and gives the keyboard back to `back` (the row or cell that opened it). */
export function SessionMenu({ at, name, actions, onPick, onDismiss, back, extra }: { at: { x: number; y: number }; name: string; actions: RowAction[]; onPick: (a: RowAction) => void; onDismiss: () => void; back?: () => HTMLElement | null; extra?: (dismiss: () => void) => ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    ref.current?.querySelector<HTMLButtonElement>("button")?.focus();
    const onDown = (e: globalThis.MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onDismiss();
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [onDismiss]);
  return (
    <div
      ref={ref}
      className="row-menu"
      style={{ left: at.x, top: at.y }}
      role="menu"
      aria-label={t("ss.actions", { name })}
      data-testid="session-row-menu"
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          e.stopPropagation();
          onDismiss();
          back?.()?.focus();
          return;
        }
        const btns = [...(ref.current?.querySelectorAll<HTMLButtonElement>("button") ?? [])];
        const i = btns.indexOf(document.activeElement as HTMLButtonElement);
        const to = e.key === "ArrowDown" ? i + 1 : e.key === "ArrowUp" ? i - 1 + btns.length : e.key === "Home" ? 0 : e.key === "End" ? btns.length - 1 : null;
        if (to === null) return;
        e.preventDefault();
        btns[to % btns.length]?.focus();
      }}
    >
      {/* a TERMINALS row's listening ports (PortChips.tsx), above its own items */}
      {extra?.(onDismiss)}
      {actions.map((a) => (
        <button
          key={a}
          type="button"
          role="menuitem"
          className={`row-mi${a === "close" ? " sep" : ""}`}
          data-testid={ROW_ACTION_ID[a]}
          onClick={() => {
            onDismiss();
            onPick(a);
          }}
        >
          {ROW_ACTION_LABEL[a]()}
        </button>
      ))}
    </div>
  );
}

/** The row menu's size, to keep it inside the window: 168 wide, 26 per row plus its padding and separator. */
export const MENU_W_PX = 168;
export const menuHeight = (rows: number) => rows * 26 + 14;

/** Where a row menu of `rows` items opens for a right-click at the pointer: inside the sidebar and the window. */
function menuSpot(e: { clientX: number; clientY: number }, from: Element | null, rows: number): { x: number; y: number } {
  const side = from?.closest(".side")?.getBoundingClientRect();
  const right = (side?.right ?? window.innerWidth) - 6;
  const h = menuHeight(rows);
  return { x: Math.max(6, Math.min(e.clientX, right - MENU_W_PX)), y: Math.max(6, Math.min(e.clientY, window.innerHeight - h - 6)) };
}

/** A TERMINALS row menu's action on session `rec` (a row's and a split card cell's alike). */
function termRowAct(rec: SessionRec, a: RowAction, rename: () => void, close: (rec: SessionRec) => void): void {
  const sx = getSessions();
  if (a === "rename") rename();
  else if (a === "reveal") void sx.revealFolder(rec.id);
  else if (a === "terminal") void sx.openTerminal(rec.id);
  else if (a === "link") void sx.copyLink(rec.id);
  else if (a === "here") sx.startTerminal(rec.agent, rec.cwd, rec.shell);
  else if (a === "end") askEndRemote(rec);
  else if (a === "move") askMoveConv(rec);
  else if (a === "close") close(rec);
}

/** The name field of a row being renamed: Enter or leaving it saves, Esc cancels, an empty name goes back to the
 *  automatic one. */
function NameInput({ initial, auto, onDone }: { initial: string; auto: boolean; onDone: (title: string | null | undefined) => void }) {
  const ref = useRef<HTMLInputElement>(null);
  const done = useRef(false);
  useEffect(() => {
    ref.current?.focus();
    ref.current?.select();
  }, []);
  const finish = (save: boolean) => {
    if (done.current) return;
    done.current = true;
    const v = (ref.current?.value ?? "").replace(/\s+/g, " ").trim();
    // undefined = leave it as it was; "" = back to the automatic name
    onDone(!save ? undefined : !v ? "" : auto && v === initial ? undefined : v);
  };
  return (
    <input
      ref={ref}
      className="ss-name-in"
      defaultValue={initial}
      maxLength={80}
      aria-label={t("ss.name")}
      placeholder={t("ss.autoName")}
      spellCheck={false}
      data-testid="session-rename-input"
      onKeyDown={(e) => {
        e.stopPropagation();
        if (e.key === "Enter" && !composing(e)) {
          e.preventDefault();
          finish(true);
        } else if (e.key === "Escape") {
          e.preventDefault();
          finish(false);
        }
      }}
      onBlur={() => finish(true)}
    />
  );
}

/** A TERMINALS session's menu items, a row's and a split card cell's alike: Hand to <bot> while a bot of this computer
 *  is online. Read, not subscribed: the row or cell re-renders when its menu opens, which is when the bots are looked
 *  at. */
export const termItems = (rec: SessionRec) => termMenuItems(rec, handBots(getStore().getSnapshot().bots).length > 0, canMoveNow(rec));

/** Hand to <bot> of TERMINALS session `rec`, from a row or a split card cell: the folder the session started in
 *  (never one its shell reported later through OSC 7, which stays in the page). */
function TermHand({ at, rec, back, onClose }: { at: { x: number; y: number }; rec: SessionRec; back: () => HTMLElement | null; onClose: () => void }) {
  return <HandoverCard at={at} from={{ kind: "terminal", folder: rec.cwd }} back={() => termBack(back(), rec.id)} onClose={onClose} />;
}

/** Where the keyboard goes back to when a TERMINALS session's menu or Hand card closes: `invoker` (the row's or cell's
 *  face that opened it) while it is on the page; else the session's face as the list draws it now (its split made or
 *  ended since); else, the session gone, the list's New terminal button. Never the page's body. */
export function termBack(invoker: HTMLElement | null, id: string, doc: Pick<Document, "querySelector"> = document): HTMLElement | null {
  if (invoker?.isConnected) return invoker;
  const sel = CSS.escape(id);
  return doc.querySelector<HTMLElement>(`[data-testid="session-${sel}"] .ss-open, [data-testid="split-cell"][data-session="${sel}"] .sc-open`) ?? doc.querySelector<HTMLElement>('[data-testid="session-new"]');
}

/** The row menu as a split card's cells use it: the same items, actions, placement, menu, name field and Hand card as
 *  a row. */
export const ROW_MENU: RowMenuKit = { items: termItems, act: termRowAct, spot: menuSpot, Menu: SessionMenu, Name: NameInput, Hand: TermHand };

/** The sign before a row's state word: a warning triangle (it waits for you), an exclamation mark (it stopped on an
 *  error), a small dot (it rang unseen: news, not a warning), a check (it finished). Four shapes, so the state reads
 *  without its colour. */
function StateSign({ mark }: { mark: RowMark }) {
  if (mark === "news")
    return (
      <svg width="6" height="6" viewBox="0 0 6 6" aria-hidden="true">
        <circle cx="3" cy="3" r="3" fill="var(--accent)" />
      </svg>
    );
  if (mark === "needs")
    return (
      <svg width="13" height="12" viewBox="0 0 13 12" aria-hidden="true">
        <path d="M6.5 1.3 11.9 10.7H1.1Z" fill="currentColor" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
        <path d="M6.5 4.5v2.8" fill="none" stroke="var(--needs-ink, #1b1204)" strokeWidth="1.4" strokeLinecap="round" />
        <circle cx="6.5" cy="9.2" r="0.8" fill="var(--needs-ink, #1b1204)" />
      </svg>
    );
  if (mark === "error")
    return (
      <svg width="5" height="12" viewBox="0 0 5 12" aria-hidden="true">
        <path d="M2.5 1.5v5.6" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" />
        <circle cx="2.5" cy="10.3" r="1.25" fill="currentColor" />
      </svg>
    );
  return (
    <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
      <path d="M2 6.4 4.8 9.2 10 3.2" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/** A TERMINALS row. Memoised: it re-renders when its own record, unseen mark, selection or the language change, or
 *  when its terminal's output changes what it shows (useTermFace), never for another session's output. `lang` is
 *  only a key: the strings read the current language at render. */
const TermRow = memo(function TermRow({ rec, agents, unseen, active, ticking, onClose, split, away }: { rec: SessionRec; agents: AgentInfo[] | null; unseen?: Unseen; active: boolean; ticking: boolean; lang: string; onClose: (rec: SessionRec) => void; split?: Layout | null; away?: boolean }) {
  countRender(`row:${rec.id}`);
  const [editing, setEditing] = useState(false);
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const live = rec.status === "running" || rec.status === "starting";
  const { act, now } = useTermFace(rec.id, rec.startedAt, ticking);
  const title = termDisplayTitle(rec, agents, act.oscTitle);
  // a program reporting progress (OSC 9;4) is working for as long as it says so, printing or not
  // a bot's request to type into it waits on the person: the row says so as a ring does
  // so does its Claude Code or Codex stopped on a permission or choice dialog (termAsks.ts)
  const dialog = useTermAsked(rec.id);
  const asked = usePendingRequests().some((r) => r.sessionId === rec.id) || dialog;
  // what its Claude Code or Codex says it does (agentState.ts): needs you, done, limited, signed out, an error
  const agentSt = useAgentState(rec.id);
  const status = asked ? "bell" : termStatus({ status: rec.status, exitCode: rec.exitCode, busy: flowingShown(act, now) }, unseen, live ? agentSt : null);
  const why = live ? stateLine(agentSt) : "";
  // the folder its shell reports now (OSC 7), when that is not the folder it started in (its group's header)
  const movedTo = act.cwd && pathKey(act.cwd) !== pathKey(rec.cwd) ? act.cwd : null;
  // a row on another computer (rule 68): the shell mark, no CLI of its own, its connection on line 2
  const remoteRow = isRemote(rec);
  const markAgent = termMarkAgent(rec);
  const age = ageMs(act.lastOut ?? rec.startedAt, now);
  const activity = termActivity({ agent: rec.agent, fgAgent: rec.fgAgent, lastLine: act.lastLine, oscTitle: title.fromOsc ? undefined : act.oscTitle });
  if (remoteRow && rec.remoteAgent) activity.cli = agentDef(rec.remoteAgent).program;
  // its state's reason ("Limited until 9pm", "Signed out: sign in again", an error) takes the last line's place
  if (why) activity.line = why;
  // its connection on line 2; while it waits, the countdown steps every second (useRemoteTick)
  const tick = useRemoteTick(remoteRow && rec.remote?.state === "waiting");
  const link = remoteRow ? remoteStateLine(rec, Math.max(now, tick)) : "";
  if (link) activity.line = link;
  else if (remoteRow && rec.remoteCwd && !activity.line) activity.line = rec.remoteCwd;
  // its conversation is moving to another computer (rule 70)
  if (rec.moving) activity.line = t("cmove.movingTo", { computer: rec.moving });
  // a CLI runs in it: the card's thin amber lane on its left edge (the folder summary's "running" counts the same)
  const running = live && markAgent !== null;
  const [hand, setHand] = useState<{ x: number; y: number } | null>(null);
  // the TCP ports its programs listen on (PortChips.tsx, rule 61): chips on line 2, all of them in its menu
  const ports = useRowPorts(rec.id, rec.status === "running" && !remoteRow);
  const [stopAsk, setStopAsk] = useState<{ p: TermPort; at: { x: number; y: number } } | null>(null);
  const actions = termItems(rec);
  // Hand to <bot> opens its card at the menu's place (a split card's cells do the same); every other item is the
  // shared row action
  const pick = (a: RowAction) => (a === "hand" ? setHand(menu) : a === "end" ? askEndRemote(rec, menu, opener) : a === "move" ? askMoveConv(rec, menu, opener) : termRowAct(rec, a, () => setEditing(true), onClose));
  // the row's face: the keyboard goes back to it when its menu or Hand card closes
  const opener = () => wrap.current?.querySelector<HTMLElement>(".ss-open") ?? null;
  const endEdit = (name: string | null | undefined) => {
    setEditing(false);
    if (name !== undefined) getSessions().rename(rec.id, name);
    requestAnimationFrame(() => wrap.current?.querySelector<HTMLElement>(".ss-open")?.focus());
  };
  const body = (
    <>
      <TermStatusGlyph status={status} />
      {/* live: a CLI runs in it (its own, or one the shell reports in front): the amber frame; a bare shell prompt and
          an ended session keep the plain frame */}
      <TermRowMark agent={markAgent} live={live && markAgent !== null} size={16} />
      {editing ? (
        <NameInput initial={title.title} auto={title.source !== "person"} onDone={endEdit} />
      ) : (
        <span
          className={`tr-n${split ? " has-split" : ""}`}
          data-testid="session-name"
          data-source={title.source}
          title={title.title}
          onDoubleClick={(e) => {
            e.preventDefault();
            setEditing(true);
          }}
        >
          {split ? <span className="tr-nt">{title.title}</span> : title.title}
          {split && (
            <span className="tr-split" data-testid="term-split-glyph" role="img" aria-label={t(active ? "split.focusedPane" : "split.inSplit", { name: splitPaneName(rec, agents) })} title={t(active ? "split.focusedPane" : "split.inSplit", { name: splitPaneName(rec, agents) })}>
              <SplitGlyph layout={split} mine={paneOf(rec.id) ?? -1} size={11} />
            </span>
          )}
        </span>
      )}
      <span className="tr-age" data-testid="term-age">
        {age}
      </span>
      {/* line 2, muted: the CLI, then what it last printed (else the title it set) */}
      <span className="tr-sub" data-testid="term-meta" title={activity.line || undefined}>
        {/* its agent edited a file another row's agent edited too (editOverlap.ts, rule 64) */}
        {live && !remoteRow && <TermOverlapMark id={rec.id} agents={agents} />}
        <span className="tr-cli">{activity.cli}</span>
        {movedTo && (
          <>
            <span className="tr-dot" aria-hidden="true">
              ·
            </span>
            <span className="tr-cwd" data-testid="term-cwd" title={movedTo}>
              {folderName(movedTo)}
            </span>
          </>
        )}
        {activity.line && (
          <>
            <span className="tr-dot" aria-hidden="true">
              ·
            </span>
            <span className="tr-line" data-testid="term-line" data-why={why ? "true" : undefined}>
              {activity.line}
            </span>
          </>
        )}
      </span>
    </>
  );
  return (
    <div
      ref={wrap}
      className={`ss-row tr${active ? " active" : ""}${running ? " run" : ""}${menu ? " menu-open" : ""}${split ? (active ? " split-focus" : away ? " split split-away" : " split") : ""}${ports.length ? " has-ports" : ""}`}
      style={ports.length ? ({ "--ports-w": `${portsWidth(ports)}px` } as CSSProperties) : undefined}
      data-split={split ? (active ? "focused" : away ? "away" : "in") : undefined}
      data-testid={`session-${rec.id}`}
      data-status={rec.status}
      data-term-status={status ?? "idle"}
      data-agent-state={live && agentSt ? agentSt.state : undefined}
      data-wait={live && agentSt?.wait ? agentSt.wait : undefined}
      data-fg={rec.fgAgent ?? undefined}
      data-remote={remoteRow ? (rec.remote?.state ?? "idle") : undefined}
      data-on={remoteRow ? rec.on : undefined}
      onPointerDown={(e) => {
        // a drag onto the open terminal puts this session in a pane there (a press that stays put is a click)
        if (editing || (e.target as Element).closest(".ss-x, [role=menu]")) return;
        // ...and one dropped on another row of its folder moves there
        pressToSplit(
          e,
          rec.id,
          (d) => splitWith(d.at, rec.id, d.side),
          (r) => getSessions().moveRow(rec.id, r.at, r.after),
        );
      }}
      onContextMenu={(e) => {
        if (editing) return;
        e.preventDefault();
        // counted now, not at the last render: a bot that came online since adds the Hand row
        setMenu(menuSpot(e, wrap.current, termItems(rec).length + portMenuRows(ports)));
      }}
    >
      {editing ? (
        <div className="ss-open ss-editing" title={rec.cwd}>
          {body}
        </div>
      ) : (
        <button type="button" className="ss-open" onClick={() => getStore().actions.openSession(rec.id)} aria-current={active ? "true" : undefined} title={`${title.title}\n${act.cwd ?? rec.cwd}`}>
          {body}
        </button>
      )}
      {!editing && <PortChips ports={ports} onMore={(e) => setMenu(menuSpot(e, wrap.current, termItems(rec).length + portMenuRows(ports)))} />}
      {!editing && (
        <button type="button" className="ss-x" aria-label={t("ss.close")} title={t("ss.close")} onClick={() => onClose(rec)} data-testid="session-close">
          <CloseIcon />
        </button>
      )}
      {menu && (
        <SessionMenu
          at={menu}
          name={title.title}
          actions={actions}
          onPick={pick}
          onDismiss={() => setMenu(null)}
          back={opener}
          {...(ports.length ? { extra: (dismiss: () => void) => <PortMenuLines ports={ports} dismiss={dismiss} onStop={(p) => setStopAsk({ p, at: menu })} /> } : {})}
        />
      )}
      {stopAsk && <PortStopConfirm at={stopAsk.at} port={stopAsk.p} stop={() => stopPort(rec.id, stopAsk.p)} back={opener} onClose={() => setStopAsk(null)} />}
      {hand && <TermHand at={hand} rec={rec} back={opener} onClose={() => setHand(null)} />}
    </div>
  );
});
