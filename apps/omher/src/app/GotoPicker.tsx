// Goto quick switcher (⌘P / Ctrl+Shift+P): jumps across Needs you, Recent (MRU), Spaces, Agents/Sessions and layout
// actions with full keyboard navigation and focus restoration.
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { createPortal } from "react-dom";
import "./gotoPicker.css";
import { t, type Key } from "../i18n";
import { getStore, selectAsks, selectSidebarBots, useStore } from "../state/store";
import { getSessions, useSessions } from "../sessions/sessions";
import { isTerminalRec, termDisplayTitle, termFallbackName, termMarkAgent, tildePath } from "../sessions/agents";
import { isRemote } from "../sessions/rterm";
import { pickTitle } from "../sessions/titles";
import { flowingShown, termActs } from "../sessions/termActivity";
import { termAskKey, useTermAsks } from "../sessions/termAsks";
import { usePendingRequests } from "../sessions/termShare";
import { agentStateOf, needsYou, useAgentStatesVersion } from "../sessions/agentState";
import { blockedKey, blockedNow } from "../items/blocked";
import { addedFolders, folderGroups, groupSpaces, orderFolders, revealFolder, useFolderPrefs, withAdded } from "../sessions/folders";
import { equalizeIn, getSplit, groupOf, setSplit, useSplit } from "../sessions/splitState";
import { autoSplitDir, MAX_PANES, panesOf } from "../terminal/layout";
import { equalizePanes, getTermPanel, splitPane, useTermPanel } from "../terminal/state";
import { getLayoutSnapshot, writeLayout } from "../layout/layoutConfig";
import { isMac } from "./shortcuts";
import { composing } from "../lib/ime";
import { jumpToSpaceCwd } from "../sidebar/SpaceRail";
import { recordMru, useMru } from "./mru";
import { buildGotoItems, filterGotoItems, groupGotoItems, type GotoItem, type GotoSection } from "./gotoModel";

const SECTION_KEY: Record<GotoSection, Key> = {
  needs: "goto.secNeeds",
  recent: "goto.secRecent",
  spaces: "goto.secSpaces",
  agents: "goto.secAgents",
  actions: "goto.secActions",
};

function restoreEl(el: HTMLElement | null): void {
  if (!el || !el.isConnected) return;
  requestAnimationFrame(() => {
    if (el.isConnected) el.focus({ preventScroll: true });
  });
}

/** Runs the selected Goto item; returns true when caller should restore focus to the element active before opening. */
function runGotoItem(item: GotoItem): boolean {
  const store = getStore();
  const s = store.getState();
  const target = item.target;

  if (target.kind === "ask") {
    void store.actions.jumpToAsk(target.bot, target.askId);
    return false;
  }

  if (target.kind === "bot") {
    if (s.ui.panelMax) store.actions.setPanelMax(false);
    recordMru({ kind: "bot", bot: target.bot, thread: target.thread ?? null });
    if (target.thread) void store.actions.openThread(target.bot, target.thread);
    else void store.actions.selectBot(target.bot);
    requestAnimationFrame(() => {
      document.querySelector<HTMLElement>('[data-testid="composer"]')?.focus({ preventScroll: true });
    });
    return false;
  }

  if (target.kind === "session") {
    const rec = getSessions().getState().list.find((r) => r.id === target.session);
    if (s.ui.panelMax) store.actions.setPanelMax(false);
    if (rec?.cwd) revealFolder(rec.cwd);
    recordMru({ kind: "session", session: target.session, ...(rec?.cwd ? { cwd: rec.cwd } : {}) });
    store.actions.openSession(target.session);
    requestAnimationFrame(() => {
      document.querySelector<HTMLElement>(`[data-testid="terminal"][data-session="${target.session}"] .xterm-helper-textarea`)?.focus({ preventScroll: true });
    });
    return false;
  }

  if (target.kind === "space") {
    jumpToSpaceCwd(target.cwd);
    return false;
  }

  // Layout & pane actions
  const cfg = getLayoutSnapshot().config;
  switch (target.action) {
    case "auto-split": {
      if (s.ui.view === "session" && s.ui.session) {
        const sid = s.ui.session;
        const ssState = getSessions().getState();
        const rec = ssState.list.find((r) => r.id === sid);
        const g = groupOf(getSplit().groups, sid);
        if (rec && isTerminalRec(ssState.agents, rec) && (!g || panesOf(g.layout).length < MAX_PANES)) {
          void import("../sessions/SplitView").then((m) => m.splitAutoShell(sid));
          return false;
        }
      }
      const tp = getTermPanel();
      if (tp.open && tp.active !== null) {
        const tab = tp.tabs.find((x) => x.key === tp.active);
        if (tab && tab.panes.length < MAX_PANES) {
          const el = document.querySelector<HTMLElement>(`[data-testid="termpanel-terminal"][data-tab="${tab.key}"][data-pane="${tab.focus}"]`);
          const r = el?.getBoundingClientRect();
          const dir = autoSplitDir(r ? { w: r.width, h: r.height } : { w: 1, h: 0 });
          splitPane(dir === "row" ? "right" : "down");
          return false;
        }
      }
      // No terminal was split; restore prior focus.
      return true;
    }
    case "equalize": {
      if (s.ui.view === "session" && s.ui.session && groupOf(getSplit().groups, s.ui.session)) {
        setSplit({ groups: equalizeIn(getSplit().groups, s.ui.session) });
        return true;
      }
      const tp = getTermPanel();
      if (tp.open && tp.active !== null) {
        equalizePanes(tp.active);
      }
      return true;
    }
    case "toggle-sidebar":
      void writeLayout({ ...cfg, sidebar: { ...cfg.sidebar, hidden: !cfg.sidebar.hidden } });
      return true;
    case "toggle-rail":
      void writeLayout({ ...cfg, sidebar: { ...cfg.sidebar, rail: !cfg.sidebar.rail } });
      return true;
    case "mode-spaces":
      void writeLayout({ ...cfg, sidebar: { ...cfg.sidebar, mode: "spaces-agents", hidden: false } });
      window.dispatchEvent(new CustomEvent("omher:sidebar-tab", { detail: "spaces" }));
      return true;
    case "mode-agents":
      void writeLayout({ ...cfg, sidebar: { ...cfg.sidebar, mode: "spaces-agents", hidden: false } });
      window.dispatchEvent(new CustomEvent("omher:sidebar-tab", { detail: "agents" }));
      return true;
    case "mode-classic":
      void writeLayout({ ...cfg, sidebar: { ...cfg.sidebar, mode: "classic", hidden: false } });
      return true;
    case "open-rooms":
      store.actions.openRooms();
      return false;
  }
}

/** DOM id of an item's row; an item id can hold a path, and an id with a space cannot be referenced. */
const optionId = (item: GotoItem) => `goto-opt-${encodeURIComponent(item.id)}`;

function GotoDialog({ onClose }: { onClose: (restore: boolean) => void }) {
  const s = useStore();
  const ss = useSessions();
  const mru = useMru();
  const folderPrefs = useFolderPrefs();
  const split = useSplit();
  const panel = useTermPanel();
  const tAsks = useTermAsks();
  const pendingReqs = usePendingRequests();
  const agentVer = useAgentStatesVersion();
  const [query, setQuery] = useState("");
  // The selected item's id; null takes the first row, for a dialog just opened or a new query.
  const [activeId, setActiveId] = useState<string | null>(null);
  const lastActive = useRef(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    inputRef.current?.focus({ preventScroll: true });
  }, []);

  const allItems = useMemo(() => {
    const bots = selectSidebarBots(s);
    const botNames = new Map(bots.map((b) => [b.name, b.display_name || b.name]));
    const termRows = ss.list.filter((r) => isTerminalRec(ss.agents, r) && !isRemote(r));
    const askSet = new Set(tAsks.map((a) => a.session));
    const pendingSet = new Set(pendingReqs.map((p) => p.sessionId));
    const sessionNeeds = (rec: (typeof ss.list)[number]) =>
      askSet.has(rec.id) ||
      pendingSet.has(rec.id) ||
      ((rec.status === "running" || rec.status === "starting") && needsYou(agentStateOf(rec.id)));

    const asks = [
      ...selectAsks(s).map((a) => ({
        bot: a.bot,
        id: a.item.id,
        title: botNames.get(a.bot) ?? a.bot,
        ts: a.ts,
      })),
      ...tAsks.map((a) => {
        const rec = ss.list.find((r) => r.id === a.session);
        const name = rec ? pickTitle(rec, termFallbackName(rec, ss.agents)).title : a.session;
        return {
          bot: termAskKey(a.session),
          id: a.id,
          title: name,
          subtitle: rec ? tildePath(rec.cwd, ss.home) : undefined,
          ts: a.ts,
        };
      }),
      ...blockedNow().map((k) => ({
        bot: blockedKey(k),
        id: k.task,
        title: k.title || k.task,
        subtitle: k.bot,
        ts: k.ts,
      })),
    ];

    const now = Date.now();
    const orderedFolders = orderFolders(withAdded(folderGroups(termRows), addedFolders(folderPrefs)), folderPrefs.order);
    const spaceGroups = groupSpaces(orderedFolders);
    const spaces = spaceGroups.map((sp, index) => {
      const rows = [...sp.rows, ...sp.worktrees.flatMap((w) => w.rows)];
      return {
        cwd: sp.cwd,
        displayCwd: tildePath(sp.cwd, ss.home),
        count: rows.length,
        index,
        needs: rows.some(sessionNeeds),
        busy: rows.some((r) => flowingShown(termActs.get(r.id), now)),
      };
    });

    const botInputs = bots.map((b) => ({
      name: b.name,
      displayName: b.display_name || b.name,
      online: b.status === "online",
      working: !!s.chats[b.name]?.turn,
    }));

    const sessionInputs = ss.list.map((rec) => {
      const act = termActs.get(rec.id);
      return {
        id: rec.id,
        title: termDisplayTitle(rec, ss.agents, act.oscTitle).title,
        cwd: rec.cwd,
        displayCwd: tildePath(rec.cwd, ss.home),
        agent: rec.agent,
        isAgent: termMarkAgent(rec) !== null,
        status: rec.status,
        busy: flowingShown(act, now),
        needs: sessionNeeds(rec),
      };
    });

    const openTermRec = s.ui.view === "session" && s.ui.session ? ss.list.find((r) => r.id === s.ui.session) : null;
    const openGroup = openTermRec ? groupOf(split.groups, openTermRec.id) : null;
    const panelTab = panel.open && panel.active !== null ? panel.tabs.find((x) => x.key === panel.active) : null;
    const canSplit =
      (!!openTermRec && isTerminalRec(ss.agents, openTermRec) && (!openGroup || panesOf(openGroup.layout).length < MAX_PANES)) ||
      (!!panelTab && panelTab.panes.length < MAX_PANES);
    const canEqualize = !!openGroup || (!!panelTab && panelTab.panes.length > 1);

    return buildGotoItems({
      asks,
      mru,
      spaces,
      bots: botInputs,
      sessions: sessionInputs,
      actionLabels: {
        autoSplit: t("goto.actAutoSplit"),
        equalize: t("goto.actEqualize"),
        toggleSidebar: t("goto.actToggleSidebar"),
        toggleRail: t("goto.actToggleRail"),
        modeSpaces: t("goto.actModeSpaces"),
        modeAgents: t("goto.actModeAgents"),
        modeClassic: t("goto.actModeClassic"),
        openRooms: t("goto.actOpenRooms"),
      },
      mac: isMac(),
      canSplit,
      canEqualize,
    });
  }, [s, ss, mru, folderPrefs, split.groups, panel.open, panel.active, panel.tabs, tAsks, pendingReqs, agentVer]);

  const filtered = useMemo(() => filterGotoItems(allItems, query), [allItems, query]);
  const grouped = useMemo(() => groupGotoItems(filtered), [filtered]);

  // -1 once the selected item left the list: Enter must not run the one that took its place.
  const active = activeId === null ? (filtered.length ? 0 : -1) : filtered.findIndex((item) => item.id === activeId);

  useEffect(() => {
    if (active < 0) return;
    lastActive.current = active;
    setActiveId(filtered[active].id);
  }, [active, filtered]);

  useEffect(() => {
    const el = listRef.current?.querySelector<HTMLElement>('[aria-selected="true"]');
    el?.scrollIntoView({ block: "nearest" });
  }, [active, filtered.length]);

  const pick = useCallback(
    (item: GotoItem) => {
      const restore = runGotoItem(item);
      onClose(restore);
    },
    [onClose],
  );

  const step = (by: 1 | -1) => {
    // with nothing selected, go on from where the selection was
    const from = active >= 0 ? active : Math.min(lastActive.current, filtered.length) - (by === 1 ? 1 : 0);
    setActiveId(filtered[(from + by + filtered.length) % filtered.length].id);
  };

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (composing(e)) return;
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      onClose(true);
      return;
    }
    if (e.key === "Tab") {
      e.preventDefault();
      if (filtered.length) step(e.shiftKey ? -1 : 1);
      return;
    }
    if (!filtered.length) return;
    if (e.key === "ArrowDown" || (e.ctrlKey && !e.metaKey && !e.altKey && (e.key === "n" || e.key === "j"))) {
      e.preventDefault();
      step(1);
    } else if (e.key === "ArrowUp" || (e.ctrlKey && !e.metaKey && !e.altKey && (e.key === "p" || e.key === "k"))) {
      e.preventDefault();
      step(-1);
    } else if (e.key === "Home") {
      e.preventDefault();
      setActiveId(filtered[0].id);
    } else if (e.key === "End") {
      e.preventDefault();
      setActiveId(filtered[filtered.length - 1].id);
    } else if (e.key === "Enter") {
      e.preventDefault();
      const item = filtered[active];
      if (item) pick(item);
    }
  };

  let flatIndex = 0;

  return createPortal(
    <div
      className="goto-veil"
      data-testid="goto-veil"
      onPointerDown={(e) => {
        if (e.target === e.currentTarget) {
          e.preventDefault();
          onClose(true);
        }
      }}
    >
      <div
        className="goto-dlg"
        role="dialog"
        aria-modal="true"
        aria-label={t("goto.title")}
        data-testid="goto-picker"
        onKeyDown={onKeyDown}
        // a press outside the input, even one dragged off its row, must not take the focus from it
        onMouseDown={(e) => e.target !== inputRef.current && e.preventDefault()}
      >
        <div className="goto-head">
          <svg className="goto-search-ic" width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" aria-hidden="true">
            <circle cx="7" cy="7" r="4.75" />
            <path d="M10.6 10.6L14 14" />
          </svg>
          <input
            ref={inputRef}
            type="search"
            className="goto-input"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setActiveId(null);
            }}
            placeholder={t("goto.placeholder")}
            aria-label={t("goto.placeholder")}
            role="combobox"
            aria-expanded="true"
            aria-autocomplete="list"
            aria-controls="goto-listbox"
            aria-activedescendant={active >= 0 ? optionId(filtered[active]) : undefined}
            data-testid="goto-input"
          />
          <kbd className="goto-esc" aria-hidden="true">{isMac() ? "⎋" : "Esc"}</kbd>
        </div>
        <div ref={listRef} id="goto-listbox" className="goto-list" role="listbox" aria-label={t("goto.title")} data-testid="goto-list">
          {grouped.length === 0 ? (
            <div className="goto-empty" data-testid="goto-empty">
              {t("goto.empty")}
            </div>
          ) : (
            grouped.map((g) => (
              <div key={g.section} className="goto-sec" role="group" aria-label={t(SECTION_KEY[g.section])}>
                <div className="goto-sec-h">{t(SECTION_KEY[g.section])}</div>
                {g.items.map((item) => {
                  const idx = flatIndex++;
                  const on = idx === active;
                  return (
                    <button
                      key={item.id}
                      id={optionId(item)}
                      type="button"
                      role="option"
                      tabIndex={-1}
                      aria-selected={on}
                      className={`goto-row${on ? " active" : ""}`}
                      data-testid="goto-row"
                      data-goto-id={item.id}
                      // a list that moves under a still pointer must not take the selection
                      onMouseMove={(e) => (e.movementX || e.movementY) && setActiveId(item.id)}
                      onClick={() => pick(item)}
                    >
                      {item.badge ? (
                        <span className={`goto-badge tone-${item.badge.tone}`} aria-hidden="true">
                          <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.45" strokeLinecap="round" strokeLinejoin="round">
                            <rect x="2.25" y="2.75" width="11.5" height="10.5" rx="2.5" />
                            <path d="M2.25 6.25h11.5" />
                            <path d="M6.25 6.25v7" />
                          </svg>
                        </span>
                      ) : item.status ? (
                        <span className={`goto-dot st-${item.status}`} aria-hidden="true" />
                      ) : (
                        <span className="goto-dot st-none" aria-hidden="true" />
                      )}
                      <span className="goto-text">
                        <span className="goto-title">{item.title}</span>
                        {item.subtitle && <span className="goto-sub">{item.subtitle}</span>}
                      </span>
                      {item.shortcut && <kbd className="goto-kbd">{item.shortcut}</kbd>}
                    </button>
                  );
                })}
              </div>
            ))
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}

export function GotoPicker() {
  const [open, setOpen] = useState(false);
  const openRef = useRef(false);
  const prevFocusRef = useRef<HTMLElement | null>(null);

  const close = useCallback((restore: boolean) => {
    openRef.current = false;
    setOpen(false);
    const prev = prevFocusRef.current;
    prevFocusRef.current = null;
    if (restore) restoreEl(prev);
  }, []);

  useEffect(() => {
    const onToggle = () => {
      if (!openRef.current) {
        prevFocusRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
        openRef.current = true;
        setOpen(true);
      } else {
        close(true);
      }
    };
    window.addEventListener("omher:goto-picker", onToggle);
    return () => window.removeEventListener("omher:goto-picker", onToggle);
  }, [close]);

  if (!open) return null;
  return <GotoDialog onClose={close} />;
}
