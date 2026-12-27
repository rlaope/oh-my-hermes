// Right panel tabs next to Details: Terminal, Schedule, Worktrees, Diff. Everything here is read-only:
// the bot runs things, omher shows what it ran and what it changed.
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactElement } from "react";
import type { Bot, DiffExtMode, ExtendedDiffFile, ExtendedDiffResult, GitLogCommit, Routine, TerminalRun, Worktree, WorktreeDiff } from "../lib/protocol";
import { getStore, useBridgeConnection, useStore } from "../state/store";
import { shortTime } from "../app/time";
import { t, tx, type Key } from "../i18n";
import { SourceIcon, Spinner } from "../ui";
import { cadence, isFailure, nextRun, sourceName, statusText } from "./format";
import { rowMoving } from "./rowMotion";
import { loadTrees, removalRoot } from "./trees";
import { loadSessionTrees } from "../sessions/sessionTrees";
import { HandoverCard, handBots, type HandoverFrom } from "../handover/HandoverCard";
import { SessionMenu, MENU_W_PX, menuHeight } from "../sessions/SessionsSection";
import { NEEDS_ICON } from "../needs/NeedsTab";
import { useSessions, getSessions } from "../sessions/sessions";
import { getHost } from "../sessions/host";
import { useNarrow } from "../app/narrow";
import { useSideMore } from "../app/sideMore";
import { useServerMode } from "../app/remote";
import { useLongPress } from "../lib/longPress";
import { termActs } from "../sessions/termActivity";
import { getTermShare } from "../sessions/termShare";
import { parseDiff } from "./diffHunks";
import { addComment, clearComments, commentsKey, commentsOf, diffBundle, diffStamp, removeComment, syncComments, useCommentsVersion } from "./diffComments";
import { CommentBox, CommentNote, DiffNoteBar, DiffSendMenu, placedLine, termTargets, type TermTarget } from "./DiffNotes";
import { DiffShip } from "./DiffShip";
import { appendTextToDraft } from "../app/drafts";
import { diffLangForPath, isFileViewed, isTestPath, pruneStaleViewed, useFocusDiffFile, useViewedVersion } from "./diffExt";
import { DiffExtToolbar, DiffFileToc, FileViewedToggle, SplitFilePatch, SyntaxLine } from "./DiffExtControls";
import "./panel.css";
import "./diffPr.css";

export type PanelTab = "details" | "terminal" | "schedule" | "worktrees" | "diff" | "pr" | "files" | "runs" | "needs" | "her";

const TAB_KEY: Record<PanelTab, Key> = {
  details: "pn.details",
  terminal: "pn.terminal",
  schedule: "pn.schedule",
  worktrees: "pn.worktrees",
  diff: "pn.diff",
  pr: "prp.tab",
  files: "files.tab",
  runs: "plans.tab",
  needs: "nd.tab",
  her: "her.name",
};

/** Keep the active panel tab scrolled into view without shifting the outer frame. */
export function usePanelTabStrip(tab: string, narrow: boolean) {
  const strip = useSideMore<HTMLDivElement>(tab);
  const { ref } = strip;
  useEffect(() => {
    ref.current?.querySelector('[aria-selected="true"]')?.scrollIntoView?.({ inline: "nearest", block: "nearest" });
  }, [ref, tab]);
  useLayoutEffect(() => {
    const list = ref.current;
    if (narrow || !list) return;
    const revealFocus = () => {
      const active = list.ownerDocument.activeElement;
      if (active && list.contains(active)) active.scrollIntoView({ block: "nearest", inline: "nearest" });
    };
    const observer = new ResizeObserver(revealFocus);
    observer.observe(list);
    list.addEventListener("focusin", revealFocus);
    return () => {
      observer.disconnect();
      list.removeEventListener("focusin", revealFocus);
    };
  }, [ref, narrow]);
  return strip;
}
/** The tabs in order; each label is read in the current language. */
export const TABS: { id: PanelTab; readonly label: string }[] = (Object.keys(TAB_KEY) as PanelTab[]).map((id) => ({
  id,
  get label() {
    return t(TAB_KEY[id]);
  },
}));

const I = { fill: "none", stroke: "currentColor", strokeWidth: 2, strokeLinecap: "round" as const, strokeLinejoin: "round" as const };
export const TAB_ICON: Record<PanelTab, ReactElement> = {
  details: (
    <svg viewBox="0 0 24 24" {...I}>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 11v6M12 7.5v.01" />
    </svg>
  ),
  terminal: (
    <svg viewBox="0 0 24 24" {...I}>
      <rect x="3" y="4" width="18" height="16" rx="2" />
      <path d="m7 9 3 3-3 3M13 15h4" />
    </svg>
  ),
  schedule: (
    <svg viewBox="0 0 24 24" {...I}>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7v5l3 2" />
    </svg>
  ),
  worktrees: (
    <svg viewBox="0 0 24 24" {...I}>
      <circle cx="6" cy="5" r="2" />
      <circle cx="6" cy="19" r="2" />
      <circle cx="18" cy="8" r="2" />
      <path d="M6 7v10M18 10c0 4-5 4-11 7" />
    </svg>
  ),
  diff: (
    <svg viewBox="0 0 24 24" {...I}>
      <path d="M8 3v8M4 7h8M4 18h8M15 6h6M15 18h6M15 12h6" />
    </svg>
  ),
  pr: (
    <svg viewBox="0 0 24 24" {...I}>
      <circle cx="6" cy="6" r="2.5" />
      <circle cx="6" cy="18" r="2.5" />
      <circle cx="18" cy="18" r="2.5" />
      <path d="M6 8.5v7M18 15.5V9a3 3 0 0 0-3-3h-3.5M14 3.5 11.5 6 14 8.5" />
    </svg>
  ),
  files: (
    <svg viewBox="0 0 24 24" {...I}>
      <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />
    </svg>
  ),
  // three nodes with edges: one on the left feeding two on the right
  runs: (
    <svg viewBox="0 0 24 24" {...I}>
      <rect x="2.5" y="9.5" width="5" height="5" rx="1" />
      <rect x="16.5" y="3.5" width="5" height="5" rx="1" />
      <rect x="16.5" y="15.5" width="5" height="5" rx="1" />
      <path d="M7.5 12c4.5 0 4.5-6 9-6M7.5 12c4.5 0 4.5 6 9 6" />
    </svg>
  ),
  needs: NEEDS_ICON,
  // oh-my-her: a face with a fringe
  her: (
    <svg viewBox="0 0 24 24" {...I}>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M4.5 9.5c3.5 1 8-.5 10-4 1 2 3 3.5 5 4M9 13.5v.01M15 13.5v.01M9.5 16.5c1.5 1 3.5 1 5 0" />
    </svg>
  ),
};

/** The tab row's maximise / restore control: the panel grows in place to every pixel right of the sidebar and
 *  comes back to the width it had. A double click on the row's free space does the same (`onPanelRowDoubleClick`). */
export function PanelMaxButton() {
  const s = useStore();
  const max = s.ui.panelMax;
  const label = max ? t("panel.restore") : t("panel.max");
  return (
    <button
      type="button"
      className="ui-ib pn-max"
      aria-label={label}
      title={label}
      aria-pressed={max}
      onClick={() => s.setPanelMax(!max)}
      data-testid="panel-max"
    >
      {max ? (
        <svg viewBox="0 0 24 24" {...I} width="14" height="14" aria-hidden="true">
          <path d="M4 14h6v6M20 10h-6V4M14 10l6.5-6.5M10 14l-6.5 6.5" />
        </svg>
      ) : (
        <svg viewBox="0 0 24 24" {...I} width="14" height="14" aria-hidden="true">
          <path d="M14 4h6v6M10 20H4v-6M20 4l-6.5 6.5M4 20l6.5-6.5" />
        </svg>
      )}
    </button>
  );
}

/** Free space of the tab row: the row itself or anything in it that is not a tab or a button. */
const onFreeRow = (e: { target: EventTarget | null; currentTarget: EventTarget }) => {
  const hit = e.target as HTMLElement | null;
  return hit === e.currentTarget || !hit?.closest("button, a, input, select");
};
const togglePanelMax = () => {
  const st = getStore();
  st.actions.setPanelMax(!st.getState().ui.panelMax);
};

// A double click on the tab row is read from its two presses, not from the browser's dblclick: maximise / restore
// slides the row (app.css .panel-maxing), so a person's second press can land on whatever slid in under the pointer,
// and the native dblclick never reaches the row. The first press on free row space arms; a second press within
// PAIR_MS and PAIR_PX (screen pixels) toggles, wherever its target now is.
const PAIR_MS = 500;
const PAIR_PX = 6;
let armed: { by: Event; t: number; x: number; y: number; timer: ReturnType<typeof setTimeout> } | null = null;
/** The press that ended the last pair (the row must not arm on it again) and whether this gesture already toggled. */
let paired: Event | null = null;
let toggled = false;

function disarm() {
  if (!armed) return;
  clearTimeout(armed.timer);
  armed = null;
  window.removeEventListener("pointerdown", onSecondPress, true);
}
function onSecondPress(e: PointerEvent) {
  const a = armed;
  disarm();
  if (!a || e.button !== 0) return;
  if (e.timeStamp - a.t > PAIR_MS || Math.abs(e.screenX - a.x) > PAIR_PX || Math.abs(e.screenY - a.y) > PAIR_PX) return;
  // a control outside the row that slid under the pointer and was actually hit (the model pill) is the person's: it
  // takes the press, and the pair does not toggle
  if (onControl(e.target)) return;
  paired = e;
  toggled = true;
  // the second press belongs to the row's double click: a tab or button that slid under it is not also clicked
  const swallow = (c: MouseEvent) => {
    c.stopPropagation();
    c.preventDefault();
  };
  window.addEventListener("click", swallow, { capture: true, once: true });
  setTimeout(() => window.removeEventListener("click", swallow, true), PAIR_MS);
  togglePanelMax();
}

function arm(n: PointerEvent) {
  disarm();
  toggled = false;
  armed = { by: n, t: n.timeStamp, x: n.screenX, y: n.screenY, timer: setTimeout(disarm, PAIR_MS) };
  window.addEventListener("pointerdown", onSecondPress, true);
}

/** First press of a double click on the tab row's free space (the second is caught on the window, above). */
export function onPanelRowPointerDown(e: { target: EventTarget | null; currentTarget: EventTarget; button: number; nativeEvent: PointerEvent }) {
  // this press already ended a pair, or already armed as a press aimed at the swept row (below)
  if (e.nativeEvent === paired || e.nativeEvent === armed?.by) return;
  disarm();
  if (e.button !== 0 || !onFreeRow(e)) return;
  arm(e.nativeEvent);
}

// While the panel slides (maximise / restore) the row can move out from under a pointer aimed at its free space
// before the first press even lands. Each frame of the slide records the free space the row shows; a press on a spot
// the free space covered in the last AIM_MS belongs to the row, whatever slid in under it: the chat header's bare
// background (never a control in it, which the person hit and which always wins), or a tab
// while the slide is still moving it (a tab pressed once it has stopped moving is the tab's). Such a press arms, and its
// click goes nowhere else.
const INTERACTIVE =
  'button, a[href], input, textarea, select, [role="button"], [role="menuitem"], [role="tab"], [role="combobox"], [role="link"], [contenteditable]:not([contenteditable="false"]), [tabindex]:not([tabindex="-1"])';
/** A press on an interactive element outside the tab row: always that element's, never claimed by the row. */
const onControl = (t: EventTarget | null) => {
  const hit = t instanceof Element ? t : null;
  return !!hit && !hit.closest('[data-testid="panel-tabs"]') && !!hit.closest(INTERACTIVE);
};
const SWEEP_MS = 320;
const AIM_MS = 200;
type Box = { at: number; x0: number; x1: number; y0: number; y1: number };
let swept: Box[] = [];
let sweepEnd = 0;

/** Where the row's free space starts: right of its last tab. */
function rowEdge(row: HTMLElement): number {
  const tabs = [...row.querySelectorAll(".pn-tab")].map((t) => t.getBoundingClientRect().right);
  return tabs.length ? Math.max(...tabs) : row.getBoundingClientRect().left;
}
function freeBox(row: HTMLElement): Box | null {
  const b = row.getBoundingClientRect();
  // the row's right-end buttons (maximise, close); the back-to-Overview chevron sits left of the tabs, not past them
  const rest = [...row.querySelectorAll("button:not(.pn-tab):not(.pn-back-ov)")].map((t) => t.getBoundingClientRect().left);
  const x0 = rowEdge(row);
  // the row's own buttons sit past the window's edge while the panel grows: only what the window shows counts
  const x1 = Math.min(rest.length ? Math.min(...rest) : b.right, window.innerWidth);
  return x1 > x0 ? { at: performance.now(), x0, x1, y0: b.top, y1: b.bottom } : null;
}
/** The slide itself still runs (the window's grid, or the overlay panel). A busy main thread draws the slide's frames
 *  far apart, so the recorded frames alone can miss a row that is still moving. */
const sliding = () =>
  [document.querySelector(".window"), document.querySelector(".details")].some((el) => el?.getAnimations().some((a) => a instanceof CSSTransition));
/** Is what is under the pointer not what the person aimed at: the row slid between the frame they saw and the hit
 *  test, or had just slid into that frame (rowMotion.ts). A tab that held still from the frame before the press to the
 *  hit test is the tab's, however much an earlier frame moved it. */
const moving = (now: number, row: HTMLElement) => rowMoving(swept, now, rowEdge(row), sliding());

function onSweptPress(e: PointerEvent) {
  // the press's own time, not when this handler runs: a busy main thread hands it over late, and the person aimed at
  // the frame they saw when they pressed
  const now = e.timeStamp;
  if (armed || e === paired || e.button !== 0 || now > sweepEnd + AIM_MS) return;
  const hit = e.target as Element | null;
  const row = hit?.closest('[data-testid="panel-tabs"]');
  // on the row's free space now: the row's own handler arms; on the row's maximise / close buttons: theirs
  if (row && !hit?.closest(".pn-tab")) return;
  // a control the person actually hit outside the row (the model pill, the places chip) always wins: only the
  // header's bare background (and tabs still moving) can be claimed
  if (onControl(hit)) return;
  if (row && !moving(now, row as HTMLElement)) return;
  // the free space covered the spot in a frame of the aim window, also one drawn after the press and before this
  // late handler: what the hit test found there slid in, and swallowing its click loses nothing the person aimed at
  // (a tab that stopped never gets here: moving() above, and the bare header has no click)
  const aimed = (b: Box) => now - b.at <= AIM_MS && e.clientX >= b.x0 && e.clientX <= b.x1 && e.clientY >= b.y0 && e.clientY <= b.y1;
  if (!swept.some(aimed)) return;
  const swallow = (c: MouseEvent) => {
    c.stopPropagation();
    c.preventDefault();
  };
  window.addEventListener("click", swallow, { capture: true, once: true });
  setTimeout(() => window.removeEventListener("click", swallow, true), PAIR_MS);
  arm(e);
}

/** Records the tab row's free space every frame while maximise / restore slides it (`max` flips), see above. */
export function usePanelRowSweep(row: () => HTMLElement | null, max: boolean) {
  const first = useRef(true);
  useLayoutEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    let frame = 0;
    const start = performance.now();
    swept = [];
    sweepEnd = start + SWEEP_MS;
    const sample = () => {
      const r = row();
      const b = r && freeBox(r);
      if (b) swept.push(b);
      if (performance.now() - start < SWEEP_MS) frame = requestAnimationFrame(sample);
    };
    sample();
    window.addEventListener("pointerdown", onSweptPress, true);
    const off = setTimeout(() => window.removeEventListener("pointerdown", onSweptPress, true), SWEEP_MS + AIM_MS);
    return () => {
      cancelAnimationFrame(frame);
      clearTimeout(off);
      window.removeEventListener("pointerdown", onSweptPress, true);
    };
  }, [max]);
}

/** The browser's double click on the tab row (not on a tab or a button) toggles too, unless the presses already did:
 *  one double click never toggles twice. */
export function onPanelRowDoubleClick(e: { target: EventTarget | null; currentTarget: EventTarget }) {
  if (toggled || !onFreeRow(e)) return;
  togglePanelMax();
}

/** Load once per (bot, tab open); `reload` re-reads, and a bridge reconnect re-reads automatically. */
function useLoad<T>(key: string, load: (reconnected: boolean) => Promise<T>): { data: T | null; error: string | null; reload: () => void } {
  const connection = useBridgeConnection();
  const [state, setState] = useState<{ key: string; data: T | null; error: string | null }>({ key: "", data: null, error: null });
  const [n, setN] = useState(0);
  const seenOpen = useRef(false);
  const prevConn = useRef(connection);
  useEffect(() => {
    const reconnected = connection !== null && prevConn.current !== connection;
    prevConn.current = connection;
    if (connection !== null) seenOpen.current = true;
    else if (seenOpen.current) return;
    let live = true;
    setState((s) => (s.key === key ? { key, data: s.data, error: null } : { key, data: null, error: null }));
    load(reconnected).then(
      (data) => live && setState({ key, data, error: null }),
      (e) => live && setState({ key, data: null, error: String(e?.message ?? e) }),
    );
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, n, connection]);
  return { data: state.key === key ? state.data : null, error: state.key === key ? state.error : null, reload: () => setN((x) => x + 1) };
}

const act = () => getStore().actions;

function Loading({ error, empty, onRetry }: { error: string | null; empty?: string; onRetry?: () => void }) {
  if (error) {
    return (
      <div className="pn-empty bad">
        <span>{error}</span>
        {onRetry && <Refresh onClick={onRetry} />}
      </div>
    );
  }
  if (empty) return <div className="pn-empty">{empty}</div>;
  return (
    <div className="pn-empty">
      <Spinner size={12} label={t("pn.loading")} />
    </div>
  );
}

export function Refresh({ onClick, disabled, testId, label = t("pn.refresh") }: { onClick: () => void; disabled?: boolean; testId?: string; label?: string }) {
  return (
    <button type="button" className="pn-ref" onClick={onClick} title={label} aria-label={label} disabled={disabled} data-testid={testId}>
      <svg viewBox="0 0 24 24" {...I} width="14" height="14" aria-hidden="true">
        <path d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7" />
      </svg>
    </button>
  );
}

const home = (p: string) => p.replace(/^\/Users\/[^/]+|^C:\\Users\\[^\\]+/i, "~");
/** "~/Desktop/demo/oh-my-hermes-worktrees/omher-panel" -> "~/…/oh-my-hermes-worktrees/omher-panel" */
const shortPath = (p: string) => {
  const h = home(p);
  const sep = h.includes("\\") && !h.includes("/") ? "\\" : "/";
  const parts = h.split(sep);
  return parts.length <= 4 ? h : [parts[0], "…", ...parts.slice(-2)].join(sep);
};
const CMD_LINES = 4;
const leaf = (p: string) => p.split(/[\\/]/).filter(Boolean).pop() ?? p;

export interface PanelSessionSource {
  id: string;
  draftKey: string;
  label: string;
  cwd: string;
  linkId?: string;
  running?: boolean;
}

export type PanelTarget =
  | { bot: Bot; session?: never }
  | { bot?: never; session: PanelSessionSource };

type ResolvedTarget =
  | { kind: "bot"; bot: Bot }
  | { kind: "session"; session: PanelSessionSource };

function resolveTarget(props: { bot?: Bot; session?: PanelSessionSource }): ResolvedTarget | null {
  if (props.session) return { kind: "session", session: props.session };
  if (props.bot) return { kind: "bot", bot: props.bot };
  return null;
}

export function TerminalTab(props: PanelTarget) {
  const target = resolveTarget(props);
  const botName = target?.kind === "bot" ? target.bot.name : "";
  const botRunning = !!useStore().chats[botName]?.turn;
  const running = target ? (target.kind === "session" ? !!target.session.running : botRunning) : false;
  const label = target ? (target.kind === "session" ? target.session.label : target.bot.display_name) : "";
  const loadKey = !target
    ? "t:none"
    : target.kind === "session"
      ? `ts:${target.session.id}:${target.session.linkId ?? ""}`
      : `t:${target.bot.name}`;
  const { data, error, reload } = useLoad(loadKey, () => {
    if (!target) return Promise.resolve({ runs: [] as TerminalRun[] });
    if (target.kind === "session") {
      return target.session.linkId ? act().panelSessionTerminal({ link: target.session.linkId }) : Promise.resolve({ runs: [] as TerminalRun[] });
    }
    return act().panelTerminal(target.bot.name);
  });
  // a finished turn may have run commands: re-read when the running turn ends (not on first mount,
  // where useLoad already reads)
  const was = useRef(running);
  useEffect(() => {
    if (was.current && !running) reload();
    was.current = running;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [running]);
  const [open, setOpen] = useState<string | null>(null);
  if (!target) return <Loading error={null} />;
  if (!data) return <Loading error={error} onRetry={reload} />;
  const runs: TerminalRun[] = data.runs;
  return (
    <div className="pn-body" data-testid="panel-terminal">
      <div className="pn-sec">
        {t("pn.ran", { bot: label })}
        <span>{t("pn.ro")}</span>
        <Refresh onClick={reload} />
      </div>
      {runs.length === 0 && <Loading error={null} empty={t("pn.noRuns", { bot: label })} />}
      {runs.map((r) => {
        const all = open === r.id;
        const long = r.output.split("\n").length > 6 || r.output.length > 360;
        const shown = all || !long ? r.output : r.output.split("\n").slice(0, 6).join("\n").slice(0, 360);
        const cmdLines = r.command.split("\n");
        const tallCmd = cmdLines.length > CMD_LINES || r.command.length > 180;
        const cmd = all || !tallCmd ? r.command : cmdLines.slice(0, CMD_LINES).join("\n").slice(0, 280) + " …";
        return (
          <div key={r.id} className={`pn-run${r.exit_code ? " bad" : ""}`} data-testid="panel-run">
            <div className="pn-run-h">
              <code className={`pn-cmd${all ? " all" : ""}`} title={tallCmd && !all ? r.command : undefined}>
                {cmd}
              </code>
            </div>
            {r.output && <pre className="pn-out">{shown}</pre>}
            {(long || tallCmd) && (
              <button type="button" className="pn-more" onClick={() => setOpen(all ? null : r.id)}>
                {all ? t("pn.less") : t("pn.showAll")}
              </button>
            )}
            <div className="pn-meta">
              {r.source && r.source !== "tui" && r.source !== "local" && (
                <span className="pn-src" title={t("pn.runFrom", { app: sourceName(r.source) })}>
                  <SourceIcon source={r.source} size={10} />
                  {sourceName(r.source)}
                </span>
              )}
              {r.cwd && (
                <span className="pn-cwd" title={r.cwd}>
                  {shortPath(r.cwd)}
                </span>
              )}
              {r.exit_code !== null && r.exit_code !== 0 && <span className="pn-exit">{t("pn.exit", { code: r.exit_code })}</span>}
              <span className="pn-ts">{shortTime(r.ts)}</span>
            </div>
          </div>
        );
      })}
    </div>
  );
}

export function ScheduleTab({ bot }: { bot: Bot }) {
  const s = useStore();
  const routines: Routine[] | undefined = s.routines[bot.name];
  useEffect(() => {
    void s.loadRoutines(bot.name);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bot.name]);
  if (!routines) return <Loading error={null} />;
  const sorted = [...routines].sort((a, b) => Number(b.enabled) - Number(a.enabled) || a.name.localeCompare(b.name));
  return (
    <div className="pn-body" data-testid="panel-schedule">
      <div className="pn-sec">
        {t("pn.botRoutines", { bot: bot.display_name })}
        <span>{routines.length}</span>
      </div>
      {routines.length === 0 && (
        <div className="pn-empty">
          {t("pn.noRoutines")}
          <br />
          {t("pn.askRoutine", { bot: bot.display_name })}
        </div>
      )}
      {sorted.map((r) => (
        <div key={r.id} className={`pn-row${r.enabled ? "" : " off"}`} data-testid="panel-routine" title={r.schedule}>
          <b>{r.name}</b>
          <span className="pn-r">{nextRun(r)}</span>
          <span className="pn-s">
            {cadence(r.schedule)}
            {r.last_run_at ? t("pn.lastRan", { when: shortTime(toSec(r.last_run_at)) }) : ""}
          </span>
          <span className={`pn-st ${r.last_status && isFailure(r.last_status) ? "bad" : r.last_status ? "ok" : ""}`}>
            {r.enabled ? (r.last_status ? statusText(r.last_status) : t("pn.notRun")) : t("pn.paused")}
          </span>
        </div>
      ))}
    </div>
  );
}

function toSec(v: number | string): number {
  return typeof v === "number" ? (v > 1e12 ? v / 1000 : v) : Date.parse(v) / 1000;
}

function isSafeBranchName(raw: string): boolean {
  const b = raw.trim();
  if (!b || b.length > 120) return false;
  if (b.startsWith("-") || b.startsWith("/") || b.endsWith("/") || b.endsWith(".") || b.endsWith(".lock") || b.includes("..") || b.includes("//") || b.includes("@{")) return false;
  if (!/^[A-Za-z0-9._/-]+$/.test(b)) return false;
  return b.split("/").every((seg) => seg.length > 0 && seg !== "." && seg !== ".." && !seg.startsWith(".") && !seg.endsWith(".lock"));
}

function isSafeFolderName(raw: string): boolean {
  const f = raw.trim();
  if (!f || f.length > 100) return false;
  if (f === "." || f === ".." || f.startsWith("-") || f.startsWith(".") || f.includes("/") || f.includes("\\") || f.includes("..")) return false;
  return /^[A-Za-z0-9._-]+$/.test(f);
}

function removalFailure(raw: string) {
  if (/ignored files/i.test(raw)) return t("wt.errIgnored");
  if (/cannot verify changes/i.test(raw)) return t("wt.errUnchecked");
  if (/changed since confirmation/i.test(raw)) return t("wt.errChanged");
  if (/uncommitted/i.test(raw)) return t("wt.errDirty");
  if (/main repository root/i.test(raw)) return t("wt.errRoot");
  if (/running session/i.test(raw)) return t("wt.errActive");
  return raw;
}

export function WorktreesTab(props: PanelTarget & { onOpenDiff: (path: string) => void }) {
  const { onOpenDiff } = props;
  const target = resolveTarget(props);
  const bot = target?.kind === "bot" ? target.bot : undefined;
  const label = target ? (target.kind === "session" ? target.session.label : target.bot.display_name) : "";
  const narrow = useNarrow();
  const sessState = useSessions();
  const fresh = useRef(false); // Refresh reads again; opening the tab reuses the shared list
  const loadKey = !target ? "w:none" : target.kind === "session" ? `ws:${target.session.cwd}` : `w:${target.bot.name}`;
  const { data, error, reload } = useLoad(loadKey, (reconnected) => {
    const f = fresh.current || reconnected;
    fresh.current = false;
    if (!target) return Promise.resolve({ worktrees: [] as Worktree[] });
    return target.kind === "session" ? loadSessionTrees(target.session.cwd, f) : loadTrees(target.bot.name, f);
  });
  const refresh = () => {
    fresh.current = true;
    reload();
  };
  // right-click a row: its menu ("Hand to <bot>"), then the handover card at the same place
  const [menu, setMenu] = useState<{ x: number; y: number; w: Worktree } | null>(null);
  const [hand, setHand] = useState<{ at: { x: number; y: number }; from: HandoverFrom } | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [branchInput, setBranchInput] = useState("");
  const [folderInput, setFolderInput] = useState("");
  const [wtBusy, setWtBusy] = useState(false);
  const [confirmation, setConfirmation] = useState<string | null>(null);
  const [wtMsg, setWtMsg] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [addedTrees, setAddedTrees] = useState<Worktree[]>([]);
  const [removedPaths, setRemovedPaths] = useState<string[]>([]);
  const invoker = useRef<HTMLElement | null>(null); // the row whose menu opened: where the keyboard goes back to
  const body = useRef<HTMLDivElement>(null);
  const isLocalTarget = useServerMode().mode === "local" && (!bot || !bot.host);
  // Hand to <bot> only for a bot of this computer (a bot over SSH lists folders on another computer) and only while a
  // bot of this computer is online to take it; read, not subscribed, when the row is right-clicked
  const canHand = () => !!bot && !bot.host && handBots(getStore().getSnapshot().bots).length > 0;
  useLongPress(
    body,
    (p) => {
      if (!canHand()) return;
      const row = p.target.closest<HTMLElement>('[data-testid="panel-tree"]');
      const w = row && data?.worktrees.find((x) => x.path === row.dataset.path);
      if (!row || !w) return;
      invoker.current = row;
      setMenu({ x: Math.max(6, Math.min(p.x, window.innerWidth - MENU_W_PX - 6)), y: Math.max(6, Math.min(p.y, window.innerHeight - menuHeight(1) - 6)), w });
    },
    (el) => !el.closest('[data-testid="panel-tree"]'),
    !!data,
  );
  if (!data) return <Loading error={error} onRetry={refresh} />;
  const baseList: Worktree[] = data.worktrees;
  const seenPaths = new Set(baseList.map((w) => w.path));
  const list: Worktree[] = [...addedTrees.filter((w) => !seenPaths.has(w.path)), ...baseList].filter((w) => !removedPaths.includes(w.path));
  // A new worktree starts from the tree used last: the shell goes from there to the repository's main tree by itself,
  // and where it finds none (a bare repository) branches from that tree. Its `repoRoot` could be another tree there.
  const createFrom = baseList.find((w) => !removedPaths.includes(w.path)) ?? list[0];
  const canManage = narrow && isLocalTarget;
  const identity = (w: Worktree) => JSON.stringify([loadKey, removalRoot(w, list, removedPaths), w.path, w.branch, w.head]);
  const pickAgentForWorktree = () => {
    const found = sessState.agents?.find((a) => Boolean(a.path) && a.id !== "omh");
    return found?.id ?? "shell";
  };
  const onCreateWorktree = async () => {
    setWtMsg(null);
    const cleanBranch = branchInput.trim();
    const cleanFolder = folderInput.trim() || cleanBranch.replace(/\//g, "-");
    if (!isSafeBranchName(cleanBranch)) {
      setWtMsg({ kind: "err", text: t("wt.errInvalidBranch") });
      return;
    }
    if (!isSafeFolderName(cleanFolder)) {
      setWtMsg({ kind: "err", text: t("wt.errInvalidFolder") });
      return;
    }
    const host = getHost();
    if (!host.worktreeCreate || !canManage || !createFrom || wtBusy) return;
    setWtBusy(true);
    try {
      const created = await host.worktreeCreate(createFrom.path, cleanBranch, cleanFolder);
      setAddedTrees((prev) => [
        {
          path: created.path,
          repo: createFrom.repo || leaf(createFrom.path),
          repoRoot: createFrom.repoRoot ?? createFrom.path,
          branch: created.branch,
          head: created.head,
          dirty: 0,
          last: Math.floor(Date.now() / 1000),
        },
        ...prev.filter((x) => x.path !== created.path),
      ]);
      setRemovedPaths((prev) => prev.filter((p) => p !== created.path));
      setBranchInput("");
      setFolderInput("");
      setCreateOpen(false);
      setWtMsg({ kind: "ok", text: t("wt.created", { branch: created.branch }) });
      fresh.current = true;
      reload();
    } catch (err) {
      setWtMsg({ kind: "err", text: err instanceof Error ? err.message : String(err) });
    } finally {
      setWtBusy(false);
    }
  };
  const onOpenAgentInWorktree = (w: Worktree) => {
    const agent = pickAgentForWorktree();
    getSessions().startTerminal(agent, w.path);
    if (narrow) getStore().actions.togglePanel(false);
  };
  const onConfirmRemove = async (w: Worktree) => {
    setWtMsg(null);
    const repoRoot = removalRoot(w, list, removedPaths);
    if (w.path === repoRoot) {
      setConfirmation(null);
      setWtMsg({ kind: "err", text: t("wt.errRoot") });
      return;
    }
    if (w.dirty !== null && w.dirty > 0) {
      setConfirmation(null);
      setWtMsg({ kind: "err", text: t("wt.errDirty") });
      return;
    }
    const activeHere = sessState.list.some((s) => s.status === "running" && (s.cwd === w.path || s.cwd.startsWith(`${w.path}/`)));
    if (activeHere) {
      setConfirmation(null);
      setWtMsg({ kind: "err", text: t("wt.errActive") });
      return;
    }
    const host = getHost();
    if (!host.worktreeRemove || wtBusy || !canManage || confirmation !== identity(w)) return;
    setWtBusy(true);
    try {
      await host.worktreeRemove(repoRoot, w.path, true, w.branch, w.head);
      setConfirmation(null);
      setRemovedPaths((prev) => [...prev, w.path]);
      setAddedTrees((prev) => prev.filter((x) => x.path !== w.path));
      setWtMsg({ kind: "ok", text: t("wt.removed", { name: leaf(w.path) }) });
      fresh.current = true;
      reload();
    } catch (err) {
      setConfirmation(null);
      const raw = err instanceof Error ? err.message : String(err);
      setWtMsg({ kind: "err", text: removalFailure(raw) });
    } finally {
      setWtBusy(false);
    }
  };
  const handCard = hand && <HandoverCard at={hand.at} from={hand.from} back={() => (invoker.current?.isConnected ? invoker.current : null)} onClose={() => setHand(null)} />;
  return (
    <div ref={body} className="pn-body" data-testid="panel-worktrees">
      <div className="pn-sec">
        {t("pn.worked", { bot: label })}
        <span>{list.length}</span>
        {canManage && createFrom && (
          <button
            type="button"
            className="wt-new-btn"
            onClick={() => {
              setCreateOpen((v) => !v);
              setWtMsg(null);
            }}
            data-testid="worktree-new-toggle"
          >
            + {t("wt.new")}
          </button>
        )}
        <Refresh onClick={refresh} />
      </div>
      {wtMsg && (
        <div className={`wt-msg ${wtMsg.kind}`} role="status" data-testid="worktree-feedback">
          {wtMsg.text}
        </div>
      )}
      {canManage && createFrom && createOpen && (
        <form
          className="wt-form"
          data-testid="worktree-create-form"
          onSubmit={(e) => {
            e.preventDefault();
            void onCreateWorktree();
          }}
        >
          <input
            type="text"
            className="pn-input wt-field"
            value={branchInput}
            onChange={(e) => setBranchInput(e.target.value)}
            placeholder={t("wt.branch")}
            aria-label={t("wt.branch")}
            autoCapitalize="off"
            autoCorrect="off"
            spellCheck={false}
            data-testid="worktree-branch-input"
          />
          <input
            type="text"
            className="pn-input wt-field"
            value={folderInput}
            onChange={(e) => setFolderInput(e.target.value)}
            placeholder={t("wt.folder")}
            aria-label={t("wt.folder")}
            autoCapitalize="off"
            autoCorrect="off"
            spellCheck={false}
            data-testid="worktree-folder-input"
          />
          <div className="wt-form-actions">
            <button type="button" className="pn-btn wt-tap" onClick={() => setCreateOpen(false)} data-testid="worktree-create-cancel">
              {t("wt.cancel")}
            </button>
            <button type="submit" className="pn-btn on wt-tap" disabled={wtBusy} data-testid="worktree-create-submit">
              {wtBusy ? t("wt.creating") : t("wt.create")}
            </button>
          </div>
        </form>
      )}
      {list.length === 0 && <div className="pn-empty">{t("pn.noTrees", { bot: label })}</div>}
      {list.map((w) => (
        <div key={w.path} className={canManage ? "wt-item" : undefined}>
          <button
            type="button"
            className="pn-row link"
            onClick={() => onOpenDiff(w.path)}
            onContextMenu={(e) => {
              if (!canHand()) return;
              e.preventDefault();
              invoker.current = e.currentTarget;
              // the ContextMenu key or Shift+F10 reports no pointer (0, 0): the menu opens under the row instead
              const r = e.currentTarget.getBoundingClientRect();
              const px = e.clientX || e.clientY ? e.clientX : r.left + 12;
              const py = e.clientX || e.clientY ? e.clientY : r.bottom;
              setMenu({ x: Math.max(6, Math.min(px, window.innerWidth - MENU_W_PX - 6)), y: Math.max(6, Math.min(py, window.innerHeight - menuHeight(1) - 6)), w });
            }}
            data-testid="panel-tree"
            data-path={w.path}
            title={w.path}
          >
            <b className="mono">{w.branch || (w.head ? t("pn.detachedAt", { sha: w.head.slice(0, 7) }) : t("pn.detached"))}</b>
            <span className="pn-r">{shortTime(w.last)}</span>
            <span className="pn-s">
              {w.repo} · <span className="mono">{leaf(w.path)}</span>
            </span>
            <span className={`pn-st ${w.dirty ? "warn" : w.dirty === 0 ? "ok" : ""}`}>
              {w.dirty === null ? "?" : w.dirty === 0 ? t("pn.clean") : t("pn.changed", { n: w.dirty })}
            </span>
          </button>
          {canManage && (
            <div className="wt-actions" data-testid="worktree-actions" data-path={w.path}>
              <button type="button" className="wt-tap" onClick={() => onOpenAgentInWorktree(w)} data-testid="worktree-open-agent">
                {t("wt.openAgent")}
              </button>
              {confirmation === identity(w) ? (
                <>
                  <button
                    type="button"
                    className="wt-tap pn-btn-danger"
                    disabled={wtBusy}
                    onClick={() => void onConfirmRemove(w)}
                    data-testid="worktree-remove-confirm"
                  >
                    {wtBusy ? t("wt.removing") : t("wt.confirmRemove")}
                  </button>
                  <button type="button" className="wt-tap" disabled={wtBusy} onClick={() => setConfirmation(null)} data-testid="worktree-remove-cancel">
                    {t("wt.cancel")}
                  </button>
                </>
              ) : (
                <button
                  type="button"
                  className="wt-tap pn-btn-danger"
                  disabled={wtBusy}
                  onClick={() => {
                    setWtMsg(null);
                    setConfirmation(identity(w));
                  }}
                  data-testid="worktree-remove-btn"
                >
                  {t("wt.remove")}
                </button>
              )}
            </div>
          )}
        </div>
      ))}
      {menu && bot && (
        <SessionMenu
          at={menu}
          name={menu.w.branch || leaf(menu.w.path)}
          actions={["hand"]}
          onPick={() => setHand({ at: { x: menu.x, y: menu.y }, from: { kind: "worktree", bot: bot.name, worktree: menu.w } })}
          onDismiss={() => setMenu(null)}
        />
      )}
      {handCard}
    </div>
  );
}

export function DiffTab(props: PanelTarget & { path: string | null; onPick: (p: string) => void }) {
  const narrow = useNarrow();
  const targetObj = resolveTarget(props);
  if (!targetObj) return <Loading error={null} />;
  if (narrow || targetObj.kind === "session") {
    return <ExtendedDiffTab targetObj={targetObj} path={props.path} onPick={props.onPick} />;
  }
  return <DesktopDiffTab bot={targetObj.bot} path={props.path} onPick={props.onPick} />;
}

function ExtendedDiffTab({ targetObj, path, onPick }: { targetObj: ResolvedTarget; path: string | null; onPick: (p: string) => void }) {
  const narrow = useNarrow();
  const bot = targetObj.kind === "bot" ? targetObj.bot : undefined;
  const owner = targetObj.kind === "session" ? `session:${targetObj.session.id}` : targetObj.bot.name;
  const label = targetObj.kind === "session" ? targetObj.session.label : targetObj.bot.display_name;
  const connection = useBridgeConnection();
  const seenOpen = useRef(false);
  const treesFresh = useRef(false);
  const trees = useLoad(
    targetObj.kind === "session" ? `ws:${targetObj.session.cwd}` : `w:${targetObj.bot.name}`,
    (reconnected) => {
      const f = treesFresh.current || reconnected;
      treesFresh.current = false;
      return targetObj.kind === "session" ? loadSessionTrees(targetObj.session.cwd, f) : loadTrees(targetObj.bot.name, f);
    },
  );
  const reloadTrees = () => {
    treesFresh.current = true;
    trees.reload();
  };
  const target = path ?? trees.data?.worktrees[0]?.path ?? null;

  const [mode, setMode] = useState<DiffExtMode>("working");
  const [context, setContext] = useState(3);
  const [selectedSha, setSelectedSha] = useState("");
  const [baseInput, setBaseInput] = useState("main");
  const [appliedBase, setAppliedBase] = useState("");
  const [split, setSplit] = useState(false);
  const [wrap, setWrap] = useState(true);
  const [hideTests, setHideTests] = useState(false);
  const [commits, setCommits] = useState<GitLogCommit[]>([]);

  useEffect(() => {
    setMode("working");
    setContext(3);
    setSelectedSha("");
    setAppliedBase("");
    setSplit(false);
  }, [target]);

  useEffect(() => {
    if (connection !== null) seenOpen.current = true;
    else if (seenOpen.current) return;
    if (mode !== "commit" || !target) return;
    let live = true;
    const req =
      targetObj.kind === "session"
        ? act().panelSessionGitLog({ cwd: targetObj.session.cwd, path: target, limit: 30 })
        : act().panelGitLog({ bot: targetObj.bot.name, path: target, limit: 30 });
    req
      .then((res) => {
        if (!live) return;
        const list = res.commits ?? [];
        setCommits(list);
        if (!selectedSha && list[0]) setSelectedSha(list[0].sha);
      })
      .catch(() => {
        if (live) setCommits([]);
      });
    return () => {
      live = false;
    };
  }, [mode, target, targetObj.kind, targetObj.kind === "bot" ? targetObj.bot.name : targetObj.session.cwd, connection]); // eslint-disable-line react-hooks/exhaustive-deps

  const diffKey =
    targetObj.kind === "session"
      ? `ds:${targetObj.session.cwd}:${target ?? ""}:${mode}:${context}:${selectedSha}:${appliedBase}`
      : `d:${targetObj.bot.name}:${target ?? ""}:${mode}:${context}:${selectedSha}:${appliedBase}`;

  const diff = useLoad<WorktreeDiff | ExtendedDiffResult | null>(diffKey, async () => {
    if (!target) return null;
    if (mode === "commit" && !selectedSha) return null;
    try {
      return targetObj.kind === "session"
        ? await act().panelSessionDiffExt({
            cwd: targetObj.session.cwd,
            path: target,
            mode,
            sha: mode === "commit" ? selectedSha : undefined,
            base: mode === "branch" && appliedBase ? appliedBase : undefined,
            context,
          })
        : await act().panelDiffExt({
            bot: targetObj.bot.name,
            path: target,
            mode,
            sha: mode === "commit" ? selectedSha : undefined,
            base: mode === "branch" && appliedBase ? appliedBase : undefined,
            context,
          });
    } catch (err) {
      if (mode === "working" && context === 3 && (err as { code?: string } | null)?.code === "unknown_op") {
        return targetObj.kind === "session" ? act().panelSessionDiff(targetObj.session.cwd, target) : act().panelDiff(targetObj.bot.name, target);
      }
      throw err;
    }
  });

  const extData: ExtendedDiffResult | null = diff.data && "total_adds" in diff.data ? diff.data : null;
  const legacyData: WorktreeDiff | null = diff.data && !("total_adds" in diff.data) ? diff.data : null;

  const allExtFiles: ExtendedDiffFile[] = useMemo(() => {
    if (extData) return extData.files;
    if (!legacyData) return [];
    return legacyData.files.map((f) => ({
      path: f.path,
      status: f.untracked ? "?" : "M",
      adds: f.add,
      dels: f.del,
      binary: false,
      is_untracked: !!f.untracked,
      patch: "",
      content_digest: "",
    }));
  }, [extData, legacyData]);

  const visibleExtFiles = useMemo(
    () => (hideTests ? allExtFiles.filter((f) => !isTestPath(f.path)) : allExtFiles),
    [allExtFiles, hideTests],
  );
  const visiblePathSet = useMemo(() => new Set(visibleExtFiles.map((f) => f.path)), [visibleExtFiles]);

  const patchText = useMemo(() => {
    if (extData && hideTests) {
      return visibleExtFiles.map((f) => f.patch).filter(Boolean).join("\n");
    }
    return diff.data?.patch ?? "";
  }, [extData, diff.data, hideTests, visibleExtFiles]);

  const lines = useMemo(() => patchText.split("\n"), [patchText]);
  const rows = useMemo(() => parseDiff(patchText), [patchText]);
  const fresh = useMemo(() => (legacyData?.files ?? []).filter((f) => f.untracked), [legacyData]);

  const ckey = commentsKey(owner, target ?? "");
  const viewedScope = JSON.stringify([ckey, mode]);
  useViewedVersion();
  useEffect(() => {
    if (extData) pruneStaleViewed(viewedScope, extData.files);
    else if (diff.error || legacyData) pruneStaleViewed(viewedScope, []);
  }, [viewedScope, extData, diff.error, legacyData]);

  const focusReq = useFocusDiffFile();
  useEffect(() => {
    if (!focusReq || !diff.data) return;
    const escaped = focusReq.path.replace(/"/g, '\\"');
    document.querySelector<HTMLElement>(`[data-diff-file="${escaped}"]`)?.scrollIntoView?.({ block: "start", behavior: "smooth" });
  }, [focusReq, diff.data]);

  useCommentsVersion();
  const stamp = diffStamp(diff.data);
  useEffect(() => {
    if (diff.data) syncComments(ckey, stamp);
  }, [ckey, stamp, diff.data]);
  const comments = diff.data ? commentsOf(ckey, stamp) : [];
  const [boxAt, setBoxAt] = useState<number | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [note, setNote] = useState<{ text: string; placed: boolean } | null>(null);
  const sess = useSessions();
  useEffect(() => {
    setBoxAt(null);
    setMenuOpen(false);
    setNote(null);
  }, [ckey, stamp]);

  if (!trees.data) return <Loading error={trees.error} onRetry={reloadTrees} />;
  if (!target) return <div className="pn-empty">{t("pn.noTrees", { bot: label })}</div>;
  const d = diff.data;
  const tree = trees.data.worktrees.find((w) => w.path === target);
  const ref = d?.branch || tree?.branch || (tree?.head ? tree.head.slice(0, 7) : "");
  const terms = bot?.host ? [] : termTargets(sess.list, sess.agents, target, (id) => termActs.get(id).cwd);
  const lineEl = (i: number) => document.querySelector<HTMLElement>(`[data-testid="panel-diff-patch"] [data-row="${i}"]`);
  const toBot = async () => {
    setMenuOpen(false);
    if (!bot) return;
    await act().draftTo(bot.name, diffBundle(ref, comments));
    clearComments(ckey);
  };
  const toSessionDraft = () => {
    setMenuOpen(false);
    if (targetObj.kind !== "session") return;
    const added = appendTextToDraft(targetObj.session.draftKey, diffBundle(ref, comments)) !== null;
    if (added) clearComments(ckey);
    setNote({ placed: added, text: t(added ? "diff.draftInserted" : "diff.reviewFull") });
  };
  const toTerm = async (x: TermTarget) => {
    setMenuOpen(false);
    const st = await getTermShare().place(x.id, diffBundle(ref, comments));
    const line = placedLine(x.title, st);
    setNote(line);
    if (line.placed) clearComments(ckey);
  };
  const jumpToFile = (fp: string) => {
    requestAnimationFrame(() => {
      const file = document.querySelector<HTMLElement>(`[data-diff-file="${CSS.escape(fp)}"]`);
      const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      file?.scrollIntoView({ block: "start", behavior: reduced ? "instant" : "smooth" });
    });
  };
  const totalAdds = extData ? visibleExtFiles.reduce((a, f) => a + f.adds, 0) : (legacyData?.files ?? []).reduce((a, f) => a + f.add, 0);
  const totalDels = extData ? visibleExtFiles.reduce((a, f) => a + f.dels, 0) : (legacyData?.files ?? []).reduce((a, f) => a + f.del, 0);
  const shownFileCount = extData ? visibleExtFiles.length : (legacyData?.files.length ?? 0);

  return (
    <div className="pn-body" data-testid="panel-diff">
      <div className="pn-pick">
        <select value={target} onChange={(e) => onPick(e.target.value)} aria-label={t("pn.worktree")} data-testid="panel-diff-pick">
          {trees.data.worktrees.map((w) => (
            <option key={w.path} value={w.path}>
              {w.branch || t("pn.detachedAt", { sha: w.head.slice(0, 7) })} · {w.repo}
            </option>
          ))}
        </select>
        <Refresh onClick={diff.reload} />
        {d && visibleExtFiles.length > 0 && (
          <DiffFileToc scopeKey={viewedScope} files={visibleExtFiles} adds={totalAdds} dels={totalDels} onJump={jumpToFile} />
        )}
      </div>
      <DiffExtToolbar
        mode={mode}
        onMode={(m) => {
          setMode(m);
          setContext(3);
        }}
        split={split}
        onToggleSplit={() => setSplit((v) => !v)}
        wrap={wrap}
        onToggleWrap={() => setWrap((v) => !v)}
        hideTests={hideTests}
        onToggleHideTests={() => setHideTests((v) => !v)}
        context={context}
        onExpandContext={() => setContext((c) => Math.min(200, c < 12 ? 12 : c < 30 ? 30 : c + 30))}
        baseInput={baseInput}
        onBaseInput={setBaseInput}
        onApplyBase={() => setAppliedBase(baseInput.trim())}
        commits={commits}
        selectedSha={selectedSha}
        onSelectCommit={setSelectedSha}
      />
      {!d ? (
        <Loading error={diff.error} />
      ) : (
        <>
          {shownFileCount === 0 && <div className="pn-empty">{t("pn.nothing")}</div>}
          {!extData && fresh.length > 0 && (
            <div className="pn-new" data-testid="panel-diff-untracked">
              <div className="df-f">
                {t("pn.untracked")}
                <span>{fresh.length}</span>
              </div>
              {fresh.map((f) => (
                <div key={f.path} className="df-l a mono">
                  {f.path}
                </div>
              ))}
            </div>
          )}
          {comments.length > 0 && (
            <DiffNoteBar
              n={comments.length}
              open={menuOpen}
              onToggle={() => setMenuOpen((o) => !o)}
              onClear={() => {
                setMenuOpen(false);
                setNote(null);
                clearComments(ckey);
              }}
              menu={
                <DiffSendMenu
                  botName={bot?.display_name}
                  sessionDraftLabel={targetObj.kind === "session" ? t("diff.toSessionDraft") : undefined}
                  terms={terms}
                  onBot={bot ? () => void toBot() : undefined}
                  onSessionDraft={targetObj.kind === "session" ? toSessionDraft : undefined}
                  onTerm={(x) => void toTerm(x)}
                  onClose={() => setMenuOpen(false)}
                />
              }
            />
          )}
          {note && (
            <div className={`dc-said${note.placed ? "" : " bad"}`} role="status" data-testid="diff-comments-note">
              {note.text}
            </div>
          )}
          {split && extData ? (
            <div data-testid="panel-diff-patch">
              {visibleExtFiles.map((f) => {
                const viewed = isFileViewed(viewedScope, f.path, f.content_digest);
                return (
                  <div key={f.path} className="dx-file-card" data-diff-file={f.path}>
                    <div className="dx-file-head">
                      <span className="dx-file-name" title={f.path}>
                        {f.path}
                      </span>
                      <span className="dx-file-actions">
                        <span className="tf-stats">
                          <i className="n-add">+{f.adds}</i> <i className="n-del">−{f.dels}</i>
                        </span>
                        <FileViewedToggle scopeKey={viewedScope} file={f} />
                      </span>
                    </div>
                    {!viewed && <SplitFilePatch file={f} wrap={wrap} />}
                  </div>
                );
              })}
            </div>
          ) : (
            <div className={narrow ? `pn-diff dx-patch-wrap${wrap ? "" : " nowrap"}` : "pn-diff"} data-testid="panel-diff-patch">
              {lines.map((l, i) => {
                const row = rows[i];
                if (row?.kind === "line") {
                  if (hideTests && !visiblePathSet.has(row.path)) return null;
                  const extFile = extData ? visibleExtFiles.find((x) => x.path === row.path) : undefined;
                  if (extFile && isFileViewed(viewedScope, extFile.path, extFile.content_digest)) return null;
                  const cls = row.sign === "+" ? "a" : row.sign === "-" ? "d" : "";
                  const where = `${row.path}:${row.line}`;
                  const mine = comments.filter((c) => c.path === row.path && c.side === row.side && c.line === row.line);
                  const lang = diffLangForPath(row.path);
                  return (
                    <div key={i} className="dc-row">
                      <div
                        className={`df-l ${cls} dc-l`}
                        tabIndex={0}
                        data-row={i}
                        data-testid="diff-line"
                        aria-label={row.side === "old" ? t("dc.lineAriaOld", { where }) : t("dc.lineAria", { where })}
                        onKeyDown={(e) => {
                          if (e.target !== e.currentTarget || e.metaKey || e.ctrlKey || e.altKey) return;
                          if (e.key === "c") {
                            e.preventDefault();
                            setBoxAt(i);
                          }
                        }}
                      >
                        <button type="button" className="dc-add" tabIndex={-1} onClick={() => setBoxAt(i)} aria-label={t("dc.add")} title={t("dc.addTip")} data-testid="diff-line-add">
                          +
                        </button>
                        {row.sign}
                        <SyntaxLine text={row.text} lang={lang} />
                      </div>
                      {mine.map((c) => (
                        <CommentNote key={c.id} c={c} onRemove={() => removeComment(ckey, c.id)} />
                      ))}
                      {boxAt === i && (
                        <CommentBox
                          where={where}
                          onCancel={() => {
                            setBoxAt(null);
                            lineEl(i)?.focus();
                          }}
                          onSave={(body) => {
                            addComment(ckey, stamp, { path: row.path, side: row.side, line: row.line, text: row.text, body });
                            setBoxAt(null);
                            setNote(null);
                            lineEl(i)?.focus();
                          }}
                        />
                      )}
                    </div>
                  );
                }
                const file = /^diff --git (?:"a\/.*"|a\/.+?) (?:"b\/(.*)"|b\/(.+))$/.exec(l);
                if (file) {
                  const name = file[1] ?? file[2];
                  if (hideTests && !visiblePathSet.has(name)) return null;
                  const f = visibleExtFiles.find((x) => x.path === name);
                  return (
                    <div key={i} className="df-f" data-diff-file={name}>
                      <span>{name}</span>
                      <span className="dx-file-actions">
                        {f && (
                          <span>
                            <i className="n-add">+{f.adds}</i> <i className="n-del">−{f.dels}</i>
                          </span>
                        )}
                        {f && extData && <FileViewedToggle scopeKey={viewedScope} file={f} />}
                      </span>
                    </div>
                  );
                }
                if (/^(---|\+\+\+|index |new file|deleted file|similarity|rename )/.test(l)) return null;
                const cls = l.startsWith("@@") ? "h" : l.startsWith("+") ? "a" : l.startsWith("-") ? "d" : "";
                return (
                  <div key={i} className={`df-l ${cls}`}>
                    {l || " "}
                  </div>
                );
              })}
            </div>
          )}
          {d.truncated && <div className="pn-empty">{t("pn.truncated")}</div>}
          <div className="pn-foot">{t("pn.foot", { bot: label })}</div>
        </>
      )}
    </div>
  );
}

function DesktopDiffTab({ bot, path, onPick }: { bot: Bot; path: string | null; onPick: (p: string) => void }) {
  const treesFresh = useRef(false);
  const trees = useLoad(`w:${bot.name}`, (reconnected) => {
    const f = treesFresh.current || reconnected;
    treesFresh.current = false;
    return loadTrees(bot.name, f);
  });
  const reloadTrees = () => {
    treesFresh.current = true;
    trees.reload();
  };
  const target = path ?? trees.data?.worktrees[0]?.path ?? null;
  const [scope, setScope] = useState<"uncommitted" | "branch">("uncommitted");
  const scopeTabRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const diff = useLoad(`d:${bot.name}:${target ?? ""}:${scope}`, () =>
    target ? act().panelDiff(bot.name, target, scope === "branch" ? "branch" : undefined) : Promise.resolve(null as WorktreeDiff | null),
  );
  const lines = useMemo(() => (diff.data?.patch ?? "").split("\n"), [diff.data]);
  const rows = useMemo(() => parseDiff(diff.data?.patch ?? ""), [diff.data]);
  const fresh = useMemo(() => (diff.data?.files ?? []).filter((f) => f.untracked), [diff.data]);
  // review comments (diffComments.ts, BOUNDARY.md rule 81): this bot's, on this worktree, on this very diff
  useCommentsVersion();
  const ckey = commentsKey(bot.name, target ?? "");
  const stamp = diffStamp(diff.data);
  useEffect(() => {
    if (diff.data) syncComments(ckey, stamp);
  }, [ckey, stamp, diff.data]);
  const comments = diff.data ? commentsOf(ckey, stamp) : [];
  const [boxAt, setBoxAt] = useState<number | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [note, setNote] = useState<{ text: string; placed: boolean } | null>(null);
  const sess = useSessions();
  useEffect(() => {
    setBoxAt(null);
    setMenuOpen(false);
    setNote(null);
  }, [ckey, stamp]);
  if (!trees.data) return <Loading error={trees.error} onRetry={reloadTrees} />;
  if (!target) return <div className="pn-empty">{t("pn.noTrees", { bot: bot.display_name })}</div>;
  const d = diff.data;
  const tree = trees.data.worktrees.find((w) => w.path === target);
  const baseRef = d?.branch || tree?.branch || (tree?.head ? tree.head.slice(0, 7) : "");
  const ref = d?.scope === "branch" && d.base && d.head ? `${baseRef || d.head.slice(0, 7)} (${d.base.slice(0, 7)}..${d.head.slice(0, 7)})` : baseRef;
  // a bot on another computer lists folders there: no terminal of this computer is in them
  const terms = bot.host ? [] : termTargets(sess.list, sess.agents, target, (id) => termActs.get(id).cwd);
  const lineEl = (i: number) => document.querySelector<HTMLElement>(`[data-testid="panel-diff-patch"] [data-row="${i}"]`);
  const toBot = async () => {
    setMenuOpen(false);
    await act().draftTo(bot.name, diffBundle(ref, comments));
    clearComments(ckey);
  };
  const toTerm = async (x: TermTarget) => {
    setMenuOpen(false);
    const st = await getTermShare().place(x.id, diffBundle(ref, comments));
    const line = placedLine(x.title, st);
    setNote(line);
    if (line.placed) clearComments(ckey);
  };
  const scopeItems: readonly { id: "uncommitted" | "branch"; label: Key; testId: string }[] = [
    { id: "uncommitted", label: "pn.scopeUncommitted", testId: "panel-diff-scope-uncommitted" },
    { id: "branch", label: "pn.scopeBranch", testId: "panel-diff-scope-branch" },
  ];
  const onScopeKeyDown = (e: KeyboardEvent<HTMLButtonElement>, idx: number) => {
    let next: number | null = null;
    if (e.key === "ArrowRight") next = (idx + 1) % scopeItems.length;
    else if (e.key === "ArrowLeft") next = (idx - 1 + scopeItems.length) % scopeItems.length;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = scopeItems.length - 1;
    if (next === null) return;
    e.preventDefault();
    setScope(scopeItems[next]!.id);
    scopeTabRefs.current[next]?.focus();
  };
  const branchUnavailableText = (u: NonNullable<WorktreeDiff["unavailable"]>, baseRefName?: string) => {
    if (u === "detached") return t("pn.branchDetached");
    if (u === "on_base") return t("pn.branchOnBase", { ref: baseRefName ?? "" });
    if (u === "no_ref") return t("pn.branchNoRef");
    return t("pn.branchNoBase", { ref: baseRefName ?? "" });
  };
  const uncommittedNotice =
    d?.scope === "branch" && (d.uncommittedCount ?? 0) > 0 ? (
      <div className="pn-branch-dirty" data-testid="panel-diff-branch-uncommitted">
        {d.uncommittedCount === 1 ? t("pn.branchDirty1") : t("pn.branchDirty", { n: d.uncommittedCount ?? 0 })}{" "}
        <button type="button" className="pn-branch-link" onClick={() => setScope("uncommitted")}>
          {t("pn.scopeUncommitted")}
        </button>
      </div>
    ) : null;
  return (
    <div className="pn-body" data-testid="panel-diff">
      <div className="pn-pick">
        <select value={target} onChange={(e) => onPick(e.target.value)} aria-label={t("pn.worktree")} data-testid="panel-diff-pick">
          {trees.data.worktrees.map((w) => (
            <option key={w.path} value={w.path}>
              {w.branch || t("pn.detachedAt", { sha: w.head.slice(0, 7) })} · {w.repo}
            </option>
          ))}
        </select>
        <Refresh onClick={diff.reload} />
      </div>
      <div className="pn-scope" role="tablist" aria-label={t("pn.diffScope")} data-testid="panel-diff-scope">
        {scopeItems.map((item, idx) => {
          const active = scope === item.id;
          return (
            <button
              key={item.id}
              ref={(el) => {
                scopeTabRefs.current[idx] = el;
              }}
              type="button"
              role="tab"
              aria-selected={active}
              tabIndex={active ? 0 : -1}
              className={`pn-scope-tab${active ? " on" : ""}`}
              data-testid={item.testId}
              onClick={() => setScope(item.id)}
              onKeyDown={(e) => onScopeKeyDown(e, idx)}
            >
              {t(item.label)}
            </button>
          );
        })}
      </div>
      {!d ? (
        <Loading error={diff.error} />
      ) : d.scope === "branch" && d.unavailable ? (
        <>
          <div className="pn-empty" data-testid="panel-diff-unavailable">
            {branchUnavailableText(d.unavailable, d.baseRef)}
          </div>
          {uncommittedNotice}
          <div className="pn-foot">{t("pn.foot", { bot: bot.display_name })}</div>
        </>
      ) : (
        <>
          <div className="pn-sec">
            {d.scope === "branch" ? t("pn.branch") : d.scope === "uncommitted" ? t("pn.uncommitted") : t("pn.lastCommit")}
            <span>
              {d.files.length === 1 ? t("pn.file1") : t("pn.files", { n: d.files.length })} · +{d.files.reduce((a, f) => a + f.add, 0)} −
              {d.files.reduce((a, f) => a + f.del, 0)}
            </span>
          </div>
          {d.scope === "branch" && d.base && d.head && (
            <div className="pn-branch-meta" data-testid="panel-diff-branch-meta">
              {d.baseSource === "remote_head"
                ? t("pn.branchMetaRemoteHead", { base: d.base.slice(0, 7), head: d.head.slice(0, 7), ref: d.baseRef ?? "" })
                : t("pn.branchMetaFallback", { base: d.base.slice(0, 7), head: d.head.slice(0, 7), ref: d.baseRef ?? "" })}
            </div>
          )}
          {uncommittedNotice}
          {d.files.length === 0 && <div className="pn-empty">{t("pn.nothing")}</div>}
          {fresh.length > 0 && (
            <div className="pn-new" data-testid="panel-diff-untracked">
              <div className="df-f">
                {t("pn.untracked")}
                <span>{fresh.length}</span>
              </div>
              {fresh.map((f) => (
                <div key={f.path} className="df-l a mono">
                  {f.path}
                </div>
              ))}
            </div>
          )}
          {comments.length > 0 && (
            <DiffNoteBar
              n={comments.length}
              open={menuOpen}
              onToggle={() => setMenuOpen((o) => !o)}
              onClear={() => {
                setMenuOpen(false);
                setNote(null);
                clearComments(ckey);
              }}
              menu={<DiffSendMenu botName={bot.display_name} terms={terms} onBot={() => void toBot()} onTerm={(x) => void toTerm(x)} onClose={() => setMenuOpen(false)} />}
            />
          )}
          {note && (
            <div className={`dc-said${note.placed ? "" : " bad"}`} role="status" data-testid="diff-comments-note">
              {note.text}
            </div>
          )}
          <div className="pn-diff" data-testid="panel-diff-patch">
            {lines.map((l, i) => {
              const row = rows[i];
              if (row?.kind === "line") {
                const cls = row.sign === "+" ? "a" : row.sign === "-" ? "d" : "";
                const where = `${row.path}:${row.line}`;
                const mine = comments.filter((c) => c.path === row.path && c.side === row.side && c.line === row.line);
                const open = () => setBoxAt(i);
                return (
                  <div key={i} className="dc-row">
                    <div
                      className={`df-l ${cls} dc-l`}
                      tabIndex={0}
                      data-row={i}
                      data-testid="diff-line"
                      aria-label={row.side === "old" ? t("dc.lineAriaOld", { where }) : t("dc.lineAria", { where })}
                      onKeyDown={(e) => {
                        if (e.target !== e.currentTarget || e.metaKey || e.ctrlKey || e.altKey) return;
                        if (e.key === "c") {
                          e.preventDefault();
                          open();
                        } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                          const all = [...document.querySelectorAll<HTMLElement>('[data-testid="panel-diff-patch"] [data-testid="diff-line"]')];
                          const at = all.indexOf(e.currentTarget);
                          const next = all[at + (e.key === "ArrowDown" ? 1 : -1)];
                          if (next) {
                            e.preventDefault();
                            next.focus();
                          }
                        }
                      }}
                    >
                      <button type="button" className="dc-add" tabIndex={-1} onClick={open} aria-label={t("dc.add")} title={t("dc.addTip")} data-testid="diff-line-add">
                        +
                      </button>
                      {l || " "}
                    </div>
                    {mine.map((c) => (
                      <CommentNote key={c.id} c={c} onRemove={() => removeComment(ckey, c.id)} />
                    ))}
                    {boxAt === i && (
                      <CommentBox
                        where={where}
                        onCancel={() => {
                          setBoxAt(null);
                          lineEl(i)?.focus();
                        }}
                        onSave={(body) => {
                          addComment(ckey, stamp, { path: row.path, side: row.side, line: row.line, text: row.text, body });
                          setBoxAt(null);
                          setNote(null);
                          lineEl(i)?.focus();
                        }}
                      />
                    )}
                  </div>
                );
              }
              const file = /^diff --git (?:"a\/.*"|a\/.+?) (?:"b\/(.*)"|b\/(.+))$/.exec(l);
              if (file) {
                const name = file[1] ?? file[2];
                const f = d.files.find((x) => x.path === name);
                return (
                  <div key={i} className="df-f">
                    {name}
                    {f && (
                      <span>
                        <i className="n-add">+{f.add}</i> <i className="n-del">−{f.del}</i>
                      </span>
                    )}
                  </div>
                );
              }
              if (/^(---|\+\+\+|index |new file|deleted file|similarity|rename )/.test(l)) return null;
              const cls = l.startsWith("@@") ? "h" : l.startsWith("+") ? "a" : l.startsWith("-") ? "d" : "";
              return (
                <div key={i} className={`df-l ${cls}`}>
                  {l || " "}
                </div>
              );
            })}
          </div>
          {d.truncated && <div className="pn-empty">{t("pn.truncated")}</div>}
          {/* rule 93's ship row: Uncommitted view (including last-commit fallback) only, and never for a peer bot over SSH */}
          {!bot.host && d.scope !== "branch" && <DiffShip bot={bot} path={target} diff={d} onChanged={diff.reload} />}
          <div className="pn-foot">{t("pn.foot", { bot: bot.display_name })}</div>
        </>
      )}
    </div>
  );
}
