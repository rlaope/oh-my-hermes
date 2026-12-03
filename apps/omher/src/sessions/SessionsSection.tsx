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
import { getStore, useStore } from "../state/store";
import { CloseIcon, LiveRing, PlusIcon, Popover, TypingDots } from "../ui";
import { busyFor, shortTime } from "../app/time";
import { t } from "../i18n";
import { composing } from "../lib/ime";
import { AgentMark } from "./AgentMark";
import { agentDef, agentLabel, draftFolder, folderChoices, folderName, hermesOnly, installLine, isNews, isTerminalRec, menuFocus, menuOrder, missingNote, parentPath, SHELL, splitPaneName, termActivity, termFallbackName, terminalAgents, termMarkAgent, termStatus, tildePath, type AgentId, type AgentInfo, type RowMark, type SessionRec, type TermStatus, type Unseen } from "./agents";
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
import { countRender, flowingShown, useAnyFlowing, useTermFace } from "./termActivity";
import { agentWorking, gitFace, useFolderGit } from "./folderGit";
import { addFolder, addedFolders, allCollapsed, collapseOthers, folderGroups, isAddedFolder, pathKey, pathSpelling, folderSummary, isCollapsed, isTildePath, getFolderPrefs, moveFolder, orderFolders, removeFolder, revealFolder as openFolder, setAllFolders, setFolderGone, setFolderPrefs, toggleFolder, useFolderPrefs, useGoneFolders, withAdded } from "./folders";
import { ChevronDown, ChevronRight } from "../ui/icons";
import { CUE_PX, useEdgeFade } from "../sidebar/edgeFade";
import { getHost, type PastChat } from "./host";
import { getSessions, useSessions } from "./sessions";
import { pickTitle } from "./titles";
import { pastRunning } from "./pastRunning";
import { onOpenNewSessionMenu, openNewSessionMenu, useShells } from "./newMenu";
import { onTermSettings, readTermSettings } from "./term/settings";
import { TermLinkGone } from "./termLinkOpen";
import { getAddOmh } from "./addOmh";
import { HandoverCard, handBots, handLabel } from "../handover/HandoverCard";
import type { Account, AccountCli, AccountGroup } from "../lib/protocol";
import { useAccounts } from "../settings/accounts/useAccounts";
import { accountForNewSessions } from "../settings/accounts/rules";
import { CloseToasts } from "./CloseToasts";
import { askEndRemote, MachineGlyph, RemoteDeviceDrawer, RemoteDevicePill, RemoteEndAsk, remoteStateLine, useRemoteDevices, useRemoteTick } from "./RemoteTerm";
import { askMoveConv, canMoveNow, MoveConvAsk } from "./MoveConv";
import { isRemote, readRemoteFolders, REMOTE_AGENT_IDS, validRemoteCwd, type RemoteProbe } from "./rterm";
import { AttachCard, type AttachSeed } from "../peers/AttachCard";
import { usePeers } from "../peers/links";
import { matchesSearch, searchKey } from "../lib/textMatch";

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
  useEffect(
    () =>
      onOpenNewSessionMenu((opts) => {
        setInFolder(opts?.folder);
        setInDevice(opts?.device);
        setOpen(true);
      }),
    [],
  );
  return (
    <div className="side-sh side-sh-row">
      <span>{t("nav.terminals")}</span>
      <span className="ss-add">
        <CollapseAllButton />
        <button
          ref={plus}
          type="button"
          className="ss-plus"
          aria-label={t("term.new")}
          title={t("term.new")}
          aria-haspopup="menu"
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

/** The menu spans the section, 8px inside both sidebar edges. */
const MENU_W = "min(240px, calc(var(--side-w) - 16px))";

/** Space kept between the menu and what it must not cover. */
const MENU_GAP = 6;
/** Space kept between the menu's edge and a sidebar row it stops at. */
const ROW_CLEAR = 2;
/** Opened above its row, the menu keeps at least this much air under the row above it: a band of the sidebar's own
 *  colour (`.ss-pop.ui-pop-top::before`, the same height) covers what lies there. Sidebar rows stand 2px apart, so the
 *  air reaches into the next row's empty top padding, which the band hides; no row shows half. */
export const MENU_AIR = 6;

/** Where the + menu goes, how tall it may be in all (`max`) and, opened above its row, how tall the band of air over
 *  it is (`air`). It opens under its row when the whole list fits above the sidebar's bottom rows (Automations,
 *  Plugins, Settings, You), else on the side with more room. A list that fits whole above its row is never cut: the
 *  sidebar row its top edge would cross is hidden whole by the band instead. A list that does not fit scrolls
 *  inside, and its edge stops on a row boundary. Either way no row shows half. */
export function fitMenu(
  anchor: { top: number; bottom: number },
  natural: number,
  gap: number,
  limits: { top: number; bottom: number },
  rows: { top: number; bottom: number }[],
): { side: "top" | "bottom"; max: number; air: number } {
  const below = limits.bottom - (anchor.bottom + gap);
  const above = anchor.top - gap - limits.top;
  if (natural <= below || below >= above) {
    let end = Math.min(anchor.bottom + gap + natural, limits.bottom);
    // pull the edge back past every row it would cross (moving it can reach the row before)
    for (let cut; (cut = rows.find((r) => r.top < end + ROW_CLEAR && r.bottom > end && r.top >= anchor.bottom)); ) end = cut.top - ROW_CLEAR;
    return { side: "bottom", max: Math.max(0, end - anchor.bottom - gap), air: 0 };
  }
  const whole = anchor.top - gap - natural;
  if (whole >= limits.top) {
    // the band grows up to the top of each row it would cross (rows stand 2px apart: it ends 1px under the row
    // before); never over the sidebar's own top rows, where the list is cut as below
    let air = MENU_AIR;
    for (let cut; (cut = rows.find((r) => r.top < whole - air + 1 && r.bottom > whole - air - 1 && r.bottom <= anchor.top)); ) air = whole - cut.top + 1;
    if (whole - air >= limits.top - MENU_GAP) return { side: "top", max: natural, air };
  }
  let start = Math.max(whole, limits.top);
  // a row that begins above the band must end above it; one that begins in the band is hidden by it and the menu. The
  // edge lands within a px of `start` (offsets round), so a row within 1px of the band counts as in it, and the menu
  // then stops 1px further down; with rows 2px apart that never reaches the next row's top.
  for (let cut; (cut = rows.find((r) => r.top < start - MENU_AIR + 1 && r.bottom > start - MENU_AIR - 1 && r.bottom <= anchor.top)); ) start = cut.bottom + MENU_AIR + 1;
  return { side: "top", max: Math.max(0, anchor.top - gap - start), air: MENU_AIR };
}

/** Measure the open menu `box` (its list scrolls in `.ss-scroll`) against the sidebar, and again on resize and
 *  whenever `shape` changes (the folded agents opened or closed). */
function useMenuFit(box: RefObject<HTMLDivElement | null>, ready: boolean, shape = "") {
  const [fit, setFit] = useState<{ side: "top" | "bottom"; max: number } | null>(null);
  useLayoutEffect(() => {
    if (!ready) return;
    const pop = box.current?.closest<HTMLElement>(".ss-pop");
    const measure = () => {
      const menu = box.current;
      const list = menu?.querySelector<HTMLElement>(".ss-scroll");
      // the row the menu is placed against (its positioned container)
      const anchor = pop?.offsetParent;
      if (!menu || !pop || !list || !(anchor instanceof HTMLElement)) return;
      const side = anchor.closest(".side");
      const a = anchor.getBoundingClientRect();
      const top = side?.querySelector(".side-top")?.getBoundingClientRect().bottom ?? 0;
      const foot = side?.querySelector(".side-foot")?.getBoundingClientRect().top ?? innerHeight;
      // the menu's own header, padding and border around the list, and the list's full height
      const chrome = pop.offsetHeight - list.clientHeight;
      const natural = chrome + list.scrollHeight;
      // the gap between the row and the menu, the same on both sides (offsets ignore the pop-in transform)
      const gap = Math.max(0, pop.classList.contains("ui-pop-bottom") ? pop.offsetTop - anchor.offsetHeight : -pop.offsetTop - pop.offsetHeight);
      // rows as drawn: a group's rows, not the group (TERMINALS lists folder groups), and only what its list shows
      const rows = [...(side?.querySelectorAll(".bot-list:not(.ss-list) > *, .ss-list .tg > *, .side-sec > .side-sh, .side > :not(.side-sec)") ?? [])]
        .map((r) => {
          const b = r.getBoundingClientRect();
          const box = r.closest(".bot-list")?.getBoundingClientRect();
          return box && (b.bottom <= box.top || b.top >= box.bottom) ? null : b;
        })
        .filter((b): b is DOMRect => !!b);
      const f = fitMenu(a, natural, gap, { top: Math.max(top, 0) + MENU_GAP, bottom: Math.min(foot, innerHeight) - MENU_GAP }, rows);
      // the band above an upward menu (`.ss-pop.ui-pop-top::before`) is as tall as the air it keeps
      pop.style.setProperty("--ss-air", `${f.air}px`);
      // whole px down: a fraction up would set the menu's edge into the row it stops at
      setFit({ side: f.side, max: Math.max(0, Math.floor(f.max - chrome)) });
    };
    measure();
    addEventListener("resize", measure);
    return () => {
      removeEventListener("resize", measure);
      // the next thing shown in this box (an agent's past conversations) keeps the plain band
      pop?.style.removeProperty("--ss-air");
    };
    // measured again once placed on its side: the gap to the row differs above and below
  }, [box, ready, fit?.side, shape]);
  return fit;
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

/** The SESSIONS + menu: the installed agents with their mark and name (by tier; the last one used has the focus), then one "More
 *  agents" row that opens the agents that are not installed, dimmed, each with its install line as text (picking one
 *  copies that line; omher installs nothing), then "Continue a conversation", there as the menu first opens. A compact
 *  device picker beside the "New terminal" heading switches between this computer (default) and any remote computer.
 *  Arrow keys move, Tab toggles the device drawer, Enter picks, Esc closes. */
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
  useEffect(() => {
    if (ss.agents === null) void getSessions().loadAgents();
  }, [ss.agents]);
  // on a server (rule 47) no Hermes chat starts in a folder of this computer: its bots cannot read it
  const remote = useServerMode().mode === "remote";
  const remoteTermsOn = useSyncExternalStore(onTermSettings, readTermSettings, readTermSettings).remoteTerms;
  const devices = useRemoteDevices();
  const [device, setDevice] = useState<string>(() => (initialDevice && remoteTermsOn ? initialDevice : "local"));
  const [deviceOpen, setDeviceOpen] = useState(false);
  const currentDevice = device === "local" ? null : devices.find((d) => d.on === device) ?? null;
  const isRemoteMode = !!currentDevice;
  const [remoteCwd, setRemoteCwd] = useState<string>("~");
  const [remoteCwdDraft, setRemoteCwdDraft] = useState<string>("");
  const [remoteCwdErr, setRemoteCwdErr] = useState(false);
  const [remoteProbe, setRemoteProbe] = useState<RemoteProbe | null>(null);
  const [probing, setProbing] = useState(false);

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
  // the agents that are not installed stay folded until the person opens them
  const [unfold, setUnfold] = useState(false);
  const [copied, setCopied] = useState<AgentId | null>(null);
  // the first row takes the focus once the list is there (installed first, so it is the one Enter should pick)
  const ready = agents !== null;
  // the second step: one agent's past conversations (its own list: this menu is not measured while it shows)
  const [past, setPast] = useState<PastAgent | null>(null);
  // the folder it starts in: the chip at the top (the last folder used, else home)
  const [folder, setFolder] = useState<string | null>(initialFolder ?? null);
  const [folders, setFolders] = useState(false);
  // measured again whenever its rows change (the folded agents, the folder list, the device drawer)
  const fit = useMenuFit(box, ready && !past, `${unfold ? "open" : "folded"}:${folders ? "folders" : ""}:${deviceOpen ? "dev" : ""}:${device}`);
  // once placed (a hidden menu cannot take focus)
  const placed = fit !== null;
  const list = useRef<HTMLDivElement>(null);
  const more = useMoreBelow(list, placed, unfold);
  const first = parts ? menuFocus(parts.shown, ss.recent) : null;
  useEffect(() => {
    if (!placed) return;
    const row = first ? box.current?.querySelector<HTMLButtonElement>(`[data-testid="session-agent-${first}"]`) : null;
    (row ?? box.current?.querySelector<HTMLButtonElement>("[role=menuitem]"))?.focus({ preventScroll: true });
    // focus once, when the menu is placed
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [placed]);
  const close = (why: "escape" | "outside" | "pick") => {
    onClose();
    if (why === "escape") trigger.current?.focus();
  };
  // the default is the folder of the terminal open now (a new one goes under the folder the person works in), else
  // the last folder used, else home; never a folder found gone (nothing starts there)
  const goneNow = useGoneFolders();
  const openId = getStore().getSnapshot().ui.session;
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
  /** Shell ▸: a Shell row that runs shell `shell` (an id from the shell's own list). */
  const pickShell = (shell: string) => {
    close("pick");
    getSessions().startTerminal(SHELL, at || undefined, shell);
  };
  const selectDevice = (id: string) => {
    setDevice(id);
    setDeviceOpen(false);
    setFolders(false);
    setShellsOpen(false);
    setRemoteCwd("~");
    setRemoteCwdDraft("");
    setRemoteCwdErr(false);
    requestAnimationFrame(() => {
      box.current?.querySelector<HTMLButtonElement>('[data-testid="session-agent-claude"], [data-testid="session-agent-shell"]')?.focus({ preventScroll: true });
    });
  };
  const applyRemoteFolder = () => {
    const v = remoteCwdDraft.trim() || "~";
    if (!validRemoteCwd(v)) {
      setRemoteCwdErr(true);
      return;
    }
    setRemoteCwd(v);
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
    // lift any detected secondary harness into primary while keeping primary harnesses easy to reach
    const shown = [...primary.filter((id) => installed.has(id)), ...rest.filter((id) => installed.has(id)), ...primary.filter((id) => !installed.has(id))];
    const moreIds = rest.filter((id) => !installed.has(id));
    return { shown, more: moreIds, installed };
  }, [remoteProbe]);
  // Shell ▸: the shells this computer offers, when there is more than one (the plain Shell row keeps the default)
  const shells = useShells();
  const [shellsOpen, setShellsOpen] = useState(false);
  const shellMore = useRef<HTMLButtonElement>(null);
  const shellList = useRef<HTMLDivElement>(null);
  const defaultShell = useSyncExternalStore(onTermSettings, readTermSettings, readTermSettings).defaultShell;
  useEffect(() => {
    if (shellsOpen) shellList.current?.querySelector<HTMLButtonElement>("[role=menuitem]")?.focus({ preventScroll: true });
  }, [shellsOpen]);
  const closeShells = () => {
    setShellsOpen(false);
    shellMore.current?.focus({ preventScroll: true });
  };
  const choose = async () => {
    const got = await getSessions().pickFolder(at || ss.home || "");
    if (got) setFolder(got);
    setFolders(false);
  };
  const { recent: recentFolders, home } = folderChoices(ss.recent, ss.home);
  // the agents whose conversations can be continued, when this computer has them
  const keeps = PAST_AGENTS.filter((id) => agents?.some((a) => a.id === id && a.path));
  // an agent that is not installed: its install line goes to the clipboard, as text (omher runs nothing)
  const copyInstall = (id: AgentId) => {
    void navigator.clipboard?.writeText(installLine(id)).then(
      () => setCopied(id),
      () => undefined,
    );
  };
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
            // the state word shares the name's line, so the install line under them has the whole width
            <span className="ss-head">
              <span className="ss-l">{label}</span>
              <span className="ss-missing">{copied === a.id ? t("ss.copiedInstall") : t("sessions.notInstalled")}</span>
            </span>
          ) : (
            <span className="ss-l">{label}</span>
          )}
          {account && !missing && (
            <span className="ss-as" data-testid={`session-account-${a.id}`}>
              {account}
            </span>
          )}
          {missing && (
            // whole, on as many lines as it needs; it breaks between its words before it breaks inside one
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
  if (past)
    return (
      <Popover open onClose={close} align="left" side={fit?.side ?? "bottom"} width={MENU_W} label={t("ss.past.title", { agent: agentLabel(past, ss.agents) })} className="ss-pop">
        <PastList agent={past} folder={at} onBack={() => setPast(null)} onPick={() => close("pick")} />
      </Popover>
    );
  return (
    <Popover open onClose={close} align="left" side={fit?.side ?? "bottom"} width={MENU_W} label={t("term.new")} className={`ss-pop${ready && !fit ? " ss-pop-measuring" : ""}`}>
      <div
        ref={box}
        role="menu"
        aria-label={t("term.new")}
        data-testid="session-menu"
        data-device={device}
        onKeyDown={(e) => {
          // typing inside the remote folder input uses normal text keys
          if ((e.target as HTMLElement | null)?.tagName === "INPUT") {
            if (e.key === "Escape") {
              e.preventDefault();
              e.stopPropagation();
              setFolders(false);
            }
            return;
          }
          // Tab toggles the device selector drawer cleanly from anywhere inside the popover
          if (e.key === "Tab" && remoteTermsOn) {
            e.preventDefault();
            setDeviceOpen((v) => {
              const next = !v;
              if (next) {
                requestAnimationFrame(() => box.current?.querySelector<HTMLButtonElement>('[data-testid="session-device-local"]')?.focus({ preventScroll: true }));
              }
              return next;
            });
            return;
          }
          if (deviceOpen && e.key === "Escape") {
            e.preventDefault();
            e.stopPropagation();
            setDeviceOpen(false);
            return;
          }
          // inside Shell ▸: Esc and ← close the list only, back on its chevron
          if (shellsOpen && shellList.current?.contains(document.activeElement) && (e.key === "Escape" || e.key === "ArrowLeft")) {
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
          const items = [...(box.current?.querySelectorAll<HTMLButtonElement>("[role=menuitem]") ?? [])];
          const i = items.indexOf(document.activeElement as HTMLButtonElement);
          const to = e.key === "ArrowDown" ? i + 1 : e.key === "ArrowUp" ? i - 1 : e.key === "Home" ? 0 : e.key === "End" ? items.length - 1 : null;
          if (to === null || !items.length) return;
          e.preventDefault();
          const next = items[(to + items.length) % items.length];
          next?.focus({ preventScroll: true });
          next?.scrollIntoView({ block: "nearest" });
        }}
      >
        <div className="ss-h-row">
          <div className="ss-h">{t("term.new")}</div>
          {remoteTermsOn && (
            <RemoteDevicePill
              device={device}
              devices={devices}
              open={deviceOpen}
              onToggle={() => setDeviceOpen((v) => !v)}
            />
          )}
        </div>
        {deviceOpen && remoteTermsOn && (
          <RemoteDeviceDrawer
            device={device}
            devices={devices}
            remoteOnlyMode={remote}
            onPick={selectDevice}
            onConnect={(seed) => {
              close("pick");
              onConnectMachine?.(seed);
            }}
          />
        )}
        {!isRemoteMode && agents === null && <div className="ss-empty">{t("ss.lookingAgents")}</div>}
        {isRemoteMode ? (
          <>
            <button
              type="button"
              role="menuitem"
              className={`ss-item ss-at remote${currentDevice.mode === "ssh" ? " ssh" : ""}`}
              aria-expanded={folders}
              title={remoteCwd}
              onClick={() => setFolders((v) => !v)}
              data-testid="session-folder"
            >
              <span className="ss-ic" aria-hidden="true">
                <FolderGlyph />
              </span>
              <span className="ss-n">{remoteCwd === "~" ? "~" : folderName(remoteCwd)}</span>
              <span className="ss-path">{remoteCwd === "~" ? (probing ? t("rterm.probing") : currentDevice.label) : parentPath(remoteCwd) || remoteCwd}</span>
            </button>
            {folders && (
              <div className="ss-folders ss-rfolder" data-testid="session-folders">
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
                    <span className="ss-ic" />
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
                      if (e.key === "Enter") {
                        e.preventDefault();
                        applyRemoteFolder();
                      }
                    }}
                    placeholder={t("rterm.remoteFolderPh")}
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
          </>
        ) : (
          <>
            <button
              type="button"
              role="menuitem"
              className="ss-item ss-at"
              aria-expanded={folders}
              title={at}
              onClick={() => setFolders((v) => !v)}
              data-testid="session-folder"
            >
              <span className="ss-ic" aria-hidden="true">
                <FolderGlyph />
              </span>
              <span className="ss-n">{at ? folderName(at) : t("sessions.findingHome")}</span>
              <span className="ss-path">{at ? parentPath(tildePath(at, ss.home)) : ""}</span>
            </button>
            {folders && (
              <div className="ss-folders" data-testid="session-folders">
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
                    <span className="ss-ic" />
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
          </>
        )}
        <div className="ss-sep" />
        <div ref={list} className={`ss-scroll${more ? " more" : ""}${deviceOpen ? " dim" : ""}`} style={fit ? { maxHeight: fit.max } : undefined} data-testid="session-menu-list">
        {isRemoteMode ? (
          <>
            <div className="ss-shell-row" key="shell">
              <button type="button" role="menuitem" className="ss-item" title={t("rterm.tip")} onClick={() => pick(SHELL)} data-testid="session-agent-shell">
                <span className="ss-ic">
                  <TermRowMark agent={null} size={16} />
                </span>
                <span className="ss-n">{t("term.shell")}</span>
                {remoteProbe?.has_tmux && <span className="ss-rtag">{t("rterm.tmux")}</span>}
              </button>
            </div>
            {remoteOrdered.shown.map(remoteRow)}
            {remoteOrdered.more.length > 0 && (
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
                <span className="ss-missing">{remoteOrdered.more.length}</span>
              </button>
            )}
            {unfold && remoteOrdered.more.map(remoteRow)}
          </>
        ) : (
          <>
            {ready && (
              <div className="ss-shell-row" key="shell">
                <button type="button" role="menuitem" className="ss-item" title={t("term.shellTip")} onClick={() => pick(SHELL)} data-testid="session-agent-shell">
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
            {ready && shellsOpen && shells && shells.length > 1 && (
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
            {(parts?.shown ?? []).map(row)}
            {parts && parts.more.length > 0 && (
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
                <span className="ss-missing">{parts.more.length}</span>
              </button>
            )}
            {unfold && parts?.more.map(row)}
            {keeps.length > 0 && (
              <>
                <div className="ss-sep" />
                <div className="ss-h">{t("ss.past.head")}</div>
                {keeps.map((id) => (
                  <button key={id} type="button" role="menuitem" className="ss-item" onClick={() => setPast(id)} data-testid={`session-past-${id}`}>
                    <span className="ss-ic">
                      <AgentMark agent={id} />
                    </span>
                    <span className="ss-n">{agentLabel(id, ss.agents)}</span>
                    <span className="ss-chev" aria-hidden="true">
                      ›
                    </span>
                  </button>
                ))}
              </>
            )}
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
      </div>
    </Popover>
  );
}

/** The agents whose conversations can be continued here: they keep them in files omher can read. */
const PAST_AGENTS = ["claude", "codex"] as const;
type PastAgent = (typeof PAST_AGENTS)[number];

/** How long ago `at` (seconds since the epoch) was: \"now\", \"5m\", \"3h\", \"2d\". */
export function ageOf(at: number, nowMs = Date.now()): string {
  const s = Math.max(0, Math.floor(nowMs / 1000 - at));
  if (s < 60) return t("time.nowShort");
  if (s < 3600) return t("unit.m", { n: Math.floor(s / 60) });
  if (s < 86_400) return t("unit.h", { n: Math.floor(s / 3600) });
  return t("unit.d", { n: Math.floor(s / 86_400) });
}

/** Which conversations the + menu's second step lists: those of the menu's folder, or of every folder. */
export type PastScope = "here" | "all";
const PAST_SCOPE_KEY = "omher.past.scope";

/** The scope the person last picked (This folder unless they picked All folders). */
export function readPastScope(): PastScope {
  try {
    return localStorage.getItem(PAST_SCOPE_KEY) === "all" ? "all" : "here";
  } catch {
    return "here";
  }
}

export function savePastScope(scope: PastScope): void {
  try {
    localStorage.setItem(PAST_SCOPE_KEY, scope);
  } catch {
    /* no storage: it is asked again next time */
  }
}

/** A row's dim line: the last thing said, as "You: …" or "Agent: …"; empty when the file's end held none. */
export function pastSaid(c: Pick<PastChat, "last">): string {
  if (!c.last?.text) return "";
  return t(c.last.role === "user" ? "ss.past.you" : "ss.past.agentSaid", { text: c.last.text });
}

/** A Codex fork's mark: "fork of <title>" when the conversation it came from is listed, else "fork"; empty when it
 *  is not a fork. */
export function pastFork(c: Pick<PastChat, "fork">): string {
  if (c.fork === undefined || c.fork === null) return "";
  return c.fork ? t("ss.past.forkOf", { title: c.fork }) : t("ss.past.fork");
}

/** Whether conversation `c` matches the filter `needle`: by its title, its last line or its folder (as the row shows
 *  it, or whole), as every list search compares (`matchesSearch`: case ignored, Unicode composed, so a decomposed
 *  Korean folder name as the CLI wrote it matches the same name typed). */
export function pastMatches(c: PastChat, needle: string, home: string | null): boolean {
  const n = searchKey(needle.trim());
  return matchesSearch(n, c.title, c.last?.text, c.cwd, tildePath(c.cwd.normalize("NFC"), home?.normalize("NFC") ?? null), pastFork(c));
}

/** The + menu's second step: `agent`'s recent conversations in the menu's folder (`folder`, its chip), or in every
 *  folder that agent keeps conversations for (the switch, remembered), newest first. Each row is its title (and a
 *  Codex fork's mark) over the last thing said and its folder and age; a filter narrows them. Picking one continues it
 *  as a TERMINALS row. ← (from a row) goes back to the agents. */
function PastList({ agent, folder, onBack, onPick }: { agent: PastAgent; folder: string; onBack: () => void; onPick: () => void }) {
  const ss = useSessions();
  const box = useRef<HTMLDivElement>(null);
  const [rows, setRows] = useState<PastChat[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [scope, setScope] = useState<PastScope>(readPastScope);
  const [needle, setNeedle] = useState("");
  const all = scope === "all";
  useEffect(() => {
    let live = true;
    setRows(null);
    setError(null);
    getHost()
      .pastChats(agent, folder ? [folder] : [], all)
      .then((r) => live && setRows(r))
      .catch((e: unknown) => live && (setRows([]), setError(e instanceof Error ? e.message : String(e))));
    return () => {
      live = false;
    };
  }, [agent, folder, all]);
  const loaded = rows !== null;
  useEffect(() => {
    if (!loaded) return;
    // the filter once the list is there (typing narrows it at once); else the first row
    (box.current?.querySelector<HTMLElement>(".ss-past-filter input") ?? box.current?.querySelector<HTMLElement>("[role=menuitem]"))?.focus({ preventScroll: true });
  }, [loaded]);
  const pick = (s: PastScope) => {
    savePastScope(s);
    setScope(s);
  };
  const shown = (rows ?? []).filter((c) => pastMatches(c, needle, ss.home));
  const label = agentLabel(agent, ss.agents);
  return (
    <div
      ref={box}
      role="menu"
      aria-label={t("ss.past.title", { agent: label })}
      data-testid="session-past-menu"
      onKeyDown={(e) => {
        const inField = (e.target as HTMLElement).tagName === "INPUT";
        if (e.key === "ArrowLeft" && !inField) {
          e.preventDefault();
          onBack();
          return;
        }
        // in the filter only ↓ and ↑ move (the other keys edit it)
        if (inField && e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
        const items = [...(box.current?.querySelectorAll<HTMLElement>(".ss-past-filter input, [role=menuitem], [role=menuitemradio]") ?? [])];
        const i = items.indexOf(document.activeElement as HTMLElement);
        const to = e.key === "ArrowDown" ? i + 1 : e.key === "ArrowUp" ? i - 1 : e.key === "Home" ? 0 : e.key === "End" ? items.length - 1 : null;
        if (to === null || !items.length) return;
        e.preventDefault();
        const next = items[(to + items.length) % items.length];
        next?.focus({ preventScroll: true });
        next?.scrollIntoView({ block: "nearest" });
      }}
    >
      <button type="button" role="menuitem" className="ss-item ss-past-back" onClick={onBack} data-testid="session-past-back" aria-label={t("ss.past.back")}>
        <span className="ss-ic" aria-hidden="true">
          ‹
        </span>
        <span className="ss-ic">
          <AgentMark agent={agent} />
        </span>
        <span className="ss-n">{label}</span>
      </button>
      <div className="ss-h">{t("ss.past.head")}</div>
      <div className="ss-past-scope" role="group" aria-label={t("ss.past.scope")} data-testid="session-past-scope">
        {(["here", "all"] as const).map((s) => (
          <button
            key={s}
            type="button"
            role="menuitemradio"
            aria-checked={scope === s}
            className={scope === s ? "on" : undefined}
            title={s === "here" ? folder : undefined}
            onClick={() => pick(s)}
            data-testid={`session-past-scope-${s}`}
          >
            {t(s === "here" ? "ss.past.here" : "ss.past.all")}
          </button>
        ))}
      </div>
      {loaded && rows.length > 0 && (
        <label className="ss-past-filter">
          <input
            type="search"
            value={needle}
            placeholder={t("ss.past.filter")}
            aria-label={t("ss.past.filter")}
            spellCheck={false}
            onChange={(e) => setNeedle(e.target.value)}
            data-testid="session-past-filter"
          />
        </label>
      )}
      {!loaded && <div className="ss-empty">{t("ss.past.looking")}</div>}
      {loaded && rows.length === 0 && (
        <div className="ss-empty" data-testid="session-past-none" title={error ?? undefined}>
          {all ? t("ss.past.noneAll", { agent: label }) : t("ss.past.none", { agent: label })}
        </div>
      )}
      {loaded && rows.length > 0 && shown.length === 0 && (
        <div className="ss-empty" data-testid="session-past-nomatch">
          {t("ss.past.noMatch")}
        </div>
      )}
      {shown.length > 0 && (
        <div className="ss-scroll ss-past" data-testid="session-past-list">
          {shown.map((c) => {
            const said = pastSaid(c);
            const fork = pastFork(c);
            // open now: in a TERMINALS row here (picking it opens that row), or elsewhere (it cannot be opened twice)
            const run = pastRunning(c, ss.list, ss.agents);
            const runLine = run?.where === "here" ? t("ss.past.runHere", { name: run.name }) : run ? t("ss.past.runElsewhere") : "";
            const runShort = run?.where === "elsewhere" ? t("ss.past.runAway") : runLine;
            return (
              <button
                key={c.id}
                type="button"
                role="menuitem"
                className={`ss-item ss-past-row${run?.where === "elsewhere" ? " ss-past-away" : ""}`}
                aria-disabled={run?.where === "elsewhere" || undefined}
                title={[c.title, fork, runLine, said, c.cwd].filter(Boolean).join("\n")}
                onClick={() => {
                  if (run?.where === "elsewhere") return;
                  onPick();
                  getSessions().continuePast(c);
                }}
                data-testid={`session-past-row-${c.id}`}
                data-running={run?.where}
              >
                <span className="ss-n ss-n-as">
                  <span className="ss-head">
                    <span className="ss-l">{c.title}</span>
                    {fork && (
                      <span className="ss-past-fork" data-testid="session-past-fork">
                        {fork}
                      </span>
                    )}
                    {run && (
                      <span className="ss-past-run" data-testid="session-past-running">
                        {t("ss.past.running")}
                      </span>
                    )}
                  </span>
                  {run ? (
                    <span className="ss-as ss-past-said" data-testid="session-past-where">
                      {runShort}
                    </span>
                  ) : (
                    said && (
                      <span className="ss-as ss-past-said" data-testid="session-past-said">
                        {said}
                      </span>
                    )
                  )}
                  <span className="ss-as">
                    {tildePath(c.cwd, ss.home)} · {ageOf(c.at)}
                  </span>
                </span>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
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
          aria-haspopup="menu"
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
              setPickedDevice(st.id);
              setOpen(true);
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
  return matchesSearch(needle, name, rec.cwd, rec.onLabel, rec.remoteCwd);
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
  const s = useStore();
  const ss = useSessions();
  const sp = useSplit();
  useSplitPrune();
  // sessions a bot asks to type into: a collapsed folder's amber dot counts only these waits, never a ring
  const pending = usePendingRequests();
  const asks = useMemo(() => new Set(pending.map((r) => r.sessionId)), [pending]);
  // a row's resolved state feeds its collapsed folder's summary: read again when one changes
  useAgentStatesVersion();
  const [confirm, setConfirm] = useState<string | null>(null);
  const [refocus, setRefocus] = useState<string | null>(null);
  // the header's x asks here (askCloseRow): its row's folder opens so the question shows
  useEffect(() => {
    const ask = (id: string) => {
      const rec = getSessions().getState().list.find((r) => r.id === id);
      if (!rec) return;
      openFolder(rec.cwd);
      setConfirm(id);
    };
    closeAskers.add(ask);
    return () => void closeAskers.delete(ask);
  }, []);
  const current = s.ui.view === "session" ? s.ui.session : null;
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
  // the open terminal's folder or remote computer group opens (reveal)
  useEffect(() => {
    if (currentGroupKey !== undefined) openFolder(currentGroupKey);
  }, [current, currentGroupKey]);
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
  const terms = ss.list.filter((r) => isTerminalRec(ss.agents, r));
  // each row's spinner and age, and a collapsed folder's spinner, follow the terminal's output on their own
  // (termActivity.ts): output never re-renders this list
  // the ages tick while any terminal runs (as one list-wide clock did before)
  const ticking = terms.some((r) => r.status === "running" || r.status === "starting");
  const added = addedFolders(folders);
  if (terms.length === 0 && added.length === 0) return <SessionStart />;
  // with no search typed every split is one card at the top of its folder (or remote computer group, from its first
  // pane's session), above that group's lone terminals, and its sessions are not rows in their groups again
  const cards = needle ? [] : sp.groups.filter((g) => groupSessions(g).some((id) => terms.some((r) => r.id === id)));
  const inCard = new Set(cards.flatMap(groupSessions));
  const cardRecs = (g: (typeof cards)[number]) => groupSessions(g).flatMap((id) => terms.filter((r) => r.id === id));
  const cardFirst = (g: (typeof cards)[number]) => cardRecs(g)[0]!;
  const cardFolder = (g: (typeof cards)[number]) => pathKey(cardFirst(g).cwd);
  // a row asking "Stop?" (the header's x on a lone terminal) shows whatever the search
  const shown = terms.filter((r) => !inCard.has(r.id) && (r.id === confirm || sessionMatches(r, needle)));
  // separate local folder groups from remote computer groups so remote rows never mix with local home/git headers
  const localTerms = terms.filter((r) => !isRemote(r));
  const remoteTerms = terms.filter((r) => isRemote(r));
  const firsts = new Set(cards.map((g) => cardFirst(g).id));
  const ordered = folderGroups(localTerms.filter((r) => firsts.has(r.id) || shown.includes(r))).map((g) => ({ cwd: g.cwd, rows: g.rows.filter((r) => !inCard.has(r.id)) }));
  const groups = orderFolders(withAdded(ordered, needle ? added.filter((c) => matchesSearch(needle, c)) : added), folders.order);
  // remote computer groups, ordered by newest session on each computer
  const remoteGroupMap = new Map<string, { on: string; label: string; rows: SessionRec[] }>();
  for (const r of remoteTerms) {
    if (!firsts.has(r.id) && !shown.includes(r)) continue;
    const on = r.on!;
    const existing = remoteGroupMap.get(on);
    const peerLabel = peers.find((p) => p.id === on)?.label ?? r.onLabel ?? on;
    if (existing) {
      if (!inCard.has(r.id)) existing.rows.push(r);
    } else {
      remoteGroupMap.set(on, { on, label: peerLabel, rows: inCard.has(r.id) ? [] : [r] });
    }
  }
  const remoteGroups = [...remoteGroupMap.values()];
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
        className="ss-btn"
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
  return (
    <nav ref={navRef} className="bot-list ss-list" aria-label={t("nav.terminals")} data-testid="session-list">
      {needle && groups.length === 0 && remoteGroups.length === 0 && (
        <div className="bot-empty" data-testid="session-none-match">
          {t("side.noSession", { q: query })}
        </div>
      )}
      {groups.map((g, gi, all) => {
        // a search shows every match, collapsed or not
        const shut = !needle && isCollapsed(folders, g.cwd);
        const mine = cards.filter((c) => !isRemote(cardFirst(c)) && cardFolder(c) === pathKey(g.cwd));
        const members = [...mine.flatMap(cardRecs), ...g.rows];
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
                  <SplitCard group={c} current={current} list={terms} agents={ss.agents} unseen={ss.unseen} ticking={ticking} lang={s.ui.lang} onClose={ask} kit={ROW_MENU} />
                  {asking && confirmRow(asking)}
                </Fragment>
              );
            })}
          {!shut && g.rows.map((rec) =>
            confirm === rec.id ? (
              confirmRow(rec)
            ) : (
              <TermRow key={rec.id} rec={rec} agents={ss.agents} unseen={ss.unseen[rec.id]} active={current === rec.id} ticking={ticking} lang={s.ui.lang} onClose={ask} split={splitOf(rec.id)} away={!openSplit || !groupSessions(openSplit).includes(rec.id)} />
            ),
          )}
        </div>
        );
      })}
      {remoteGroups.map((rg, ri) => {
        const key = `remote:${rg.on}`;
        const shut = !needle && isCollapsed(folders, key);
        const mine = cards.filter((c) => isRemote(cardFirst(c)) && cardFirst(c).on === rg.on);
        const members = [...mine.flatMap(cardRecs), ...rg.rows];
        const peer = peers.find((p) => p.id === rg.on);
        return (
          <div key={key} className={`tg tg-remote${shut ? " shut" : ""}`} role="group" aria-label={rg.label} data-testid="term-remote-group" data-on={rg.on} data-collapsed={shut ? "true" : undefined}>
            <RemoteGroupHead
              on={rg.on}
              label={rg.label}
              host={peer?.host}
              mode={peer?.mode === "ssh" ? "ssh" : "hermes"}
              state={peer?.mode === "ssh" ? "ready" : (peer?.state ?? "connected")}
              shut={shut}
              first={groups.length === 0 && ri === 0}
              running={members.filter((r) => r.status === "running" || r.status === "starting").length}
              count={members.length}
            />
            {!shut &&
              mine.map((c) => {
                const ids = groupSessions(c);
                const asking = terms.find((r) => r.id === confirm && ids.includes(r.id));
                return (
                  <Fragment key={ids.join("+")}>
                    <SplitCard group={c} current={current} list={terms} agents={ss.agents} unseen={ss.unseen} ticking={ticking} lang={s.ui.lang} onClose={ask} kit={ROW_MENU} />
                    {asking && confirmRow(asking)}
                  </Fragment>
                );
              })}
            {!shut &&
              rg.rows.map((rec) =>
                confirm === rec.id ? (
                  confirmRow(rec)
                ) : (
                  <TermRow key={rec.id} rec={rec} agents={ss.agents} unseen={ss.unseen[rec.id]} active={current === rec.id} ticking={ticking} lang={s.ui.lang} onClose={ask} split={splitOf(rec.id)} away={!openSplit || !groupSessions(openSplit).includes(rec.id)} />
                ),
              )}
          </div>
        );
      })}
    </nav>
  );
}

/** A remote computer's collapsible group header in TERMINALS (with live status dot and + to open a new terminal on it). */
function RemoteGroupHead({
  on,
  label,
  host,
  mode,
  state,
  shut,
  first,
  running,
  count,
}: {
  on: string;
  label: string;
  host?: string;
  mode: "hermes" | "ssh";
  state: string;
  shut: boolean;
  first: boolean;
  running: number;
  count: number;
}) {
  const key = `remote:${on}`;
  const toggle = () => setFolderPrefs(toggleFolder(getFolderPrefs(), key));
  return (
    <div className={`tg-h tg-remote-h${mode === "ssh" ? " ssh" : ""}${first ? " first" : ""}`} title={host || label} data-testid="term-remote-group-head" data-on={on}>
      <button type="button" className="tg-open" aria-expanded={!shut} aria-label={t(shut ? "term.folderOpen" : "term.folderClose", { name: label })} onClick={toggle} data-testid="term-remote-group-toggle">
        <span className="tg-chev" aria-hidden="true">{shut ? <ChevronRight size={9} /> : <ChevronDown size={9} />}</span>
        <span className="tg-ic tg-remote-ic">
          <MachineGlyph size={12} />
        </span>
        <span className="tg-n">{label}</span>
        <span className="tg-b tg-remote-b">
          <span className={`ss-dev-dot ${state}`} aria-hidden="true" />
          {mode === "ssh" ? t("rterm.sshOnly") : running > 0 ? t("term.folderRunning", { n: running }) : count === 1 ? t("term.folderCount1") : t("term.folderCountN", { n: count })}
        </span>
      </button>
      <button
        type="button"
        className="tg-plus tg-remote-plus"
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
  const all = withAdded(folderGroups(ss.list.filter((r) => isTerminalRec(ss.agents, r))), addedFolders(prefs)).map((g) => g.cwd);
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
          <FolderGlyph />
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

/** The row's compact view mark. The terminal is a solid window with the prompt cut out of it, the chat an outlined
 *  bubble; the original 16 by 13 geometry scales together inside a 12 by 10 box. */
function ViewMark({ view }: { view: "chat" | "terminal" }) {
  return view === "terminal" ? (
    <svg width="12" height="10" viewBox="0 0 16 13" aria-hidden="true">
      <rect width="16" height="13" rx="3" fill="currentColor" />
      <path d="M4 4 6.5 6.5 4 9M8.3 9.2h3.9" fill="none" stroke="var(--ss-cut)" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  ) : (
    <svg width="12" height="10" viewBox="0 0 16 13" aria-hidden="true">
      <path
        d="M3 .8h10a2.2 2.2 0 0 1 2.2 2.2v4.2A2.2 2.2 0 0 1 13 9.4H7.6l-3.1 2.8V9.4H3A2.2 2.2 0 0 1 .8 7.2V3A2.2 2.2 0 0 1 3 .8Z"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.4"
        strokeLinejoin="round"
      />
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
  const title = pickTitle(rec, termFallbackName(rec, agents));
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
  const movedTo = act.cwd && act.cwd !== rec.cwd ? act.cwd : null;
  // a row on another computer (rule 68): the shell mark, no CLI of its own, its connection on line 2
  const remoteRow = isRemote(rec);
  const markAgent = termMarkAgent(rec);
  const age = ageMs(act.lastOut ?? rec.startedAt, now);
  const activity = termActivity({ agent: rec.agent, fgAgent: rec.fgAgent, lastLine: act.lastLine, oscTitle: act.oscTitle });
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
