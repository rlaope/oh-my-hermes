// App-wide keyboard shortcuts. ⌘ on macOS, Ctrl elsewhere:
//   ⌘1…⌘9   open bot 1 to 9 (sidebar order)      ⌘K  focus the bot search (in a terminal on macOS it clears the
//           terminal instead: engine-input.ts)
//   ⌘P      open the Goto quick switcher (Ctrl+Shift+P off macOS, from a focused terminal too)
//   ⌘`      switch back and forth to the previous target (MRU; Ctrl+Shift+` off macOS, from a focused terminal too)
//   ⌘B      show or hide the sidebar (Ctrl+Shift+B off macOS, from a focused terminal too)
//   ⌘⌥1…9   jump to Space 1 to 9 (Ctrl+Alt+1…9 off macOS, skipping AltGr)
//   ⌘.      show or hide Details (Ctrl+. off macOS, from a focused terminal too while it is in legacy keyboard mode: xterm
//           sends nothing for it there; a program that turned the Kitty keyboard protocol on gets it)  ⌘,  Settings
//   ⌘J      jump to the next approval or question waiting on you (any bot or SESSIONS chat; Ctrl+Shift+J in a terminal off macOS)
//   ⌘⇧G    maximise the side panel in place, or restore it (Esc restores; a closed panel opens on Plans; Ctrl+Shift+G in a terminal off macOS)
//   ⌘T      a new terminal at once, on the default shell (Ctrl+Shift+T off macOS, works from a focused terminal too)
//   ⌘N      the TERMINALS + launcher (Shell or a CLI)
//   ⌘⇧]     the next terminal workspace/split unit (sidebar order, wrapping)  ⌘⇧[  the previous one
//   ⌘W      (the menu's Close Window) closes the focused split pane while a split has the keyboard, else the window
//   Esc     stop the running answer of the chat on screen (an open thread's, not its bot's main chat; only when no
//           popover, field or dialog wants Esc first)
//   Ctrl+`  the bottom terminal panel, show or hide, on every OS (Ctrl on macOS too, as in VS Code; a maximised side
//           panel goes back to its own width first, so the terminal shows); taken before a
//           terminal sees it, so it works with the keyboard inside a terminal (it is omher's, not the program's)
// An approval card's own 1/2/3 keys live on the card (src/chat/cards), never here.
// None of these fire while an input method is composing (a Korean, Japanese or Chinese word not yet committed).
import { folderGroups, getFolderPrefs, isFolderGone, orderFolders } from "../sessions/folders";
import { blockedKey, blockedNow } from "../items/blocked";
import { useEffect } from "react";
import { getStore, selectAsks, selectSidebarBots, type Ask, type FocusAsk } from "../state/store";
import { termAskKey, termAsks } from "../sessions/termAsks";
import { getSessions } from "../sessions/sessions";
import { closeNewSessionMenu, openNewSessionMenu } from "../sessions/newMenu";
import { SESSIONS_ENTRY } from "../sessions/entry";
import { isTerminalRec, SHELL } from "../sessions/agents";
import { isRemote } from "../sessions/rterm";
import { termActs } from "../sessions/termActivity";
import { readTermSettings } from "../sessions/term/settings";
import { getSplit, groupOf, stepWorkspaceSession } from "../sessions/splitState";
import { MAX_PANES, panesOf } from "../terminal/layout";
import { getLayoutSnapshot, writeLayout } from "../layout/layoutConfig";
import { composing } from "../lib/ime";
import { getTermPanel, toggleTerminal } from "../terminal/state";
import { programReadsKeys } from "../sessions/term/engine-input";
import { listenMenuClose } from "./menuClose";
import { latestMru, recentMru, recordMru } from "./mru";
import { resetUserZoom, stepUserZoom } from "./zoom";
import { threadFolderHere } from "../threads/folder";
import { threadKey } from "../threads/types";

export const isMac = () => typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);

export type ShortcutEvent = {
  key: string;
  code?: string;
  metaKey: boolean;
  ctrlKey: boolean;
  altKey: boolean;
  shiftKey: boolean;
  isComposing?: boolean;
  keyCode?: number;
  getModifierState?: (k: string) => boolean;
};

export type ShortcutHit =
  | { kind: "bot"; index: number }
  | { kind: "space"; index: number }
  | { kind: "session"; step: 1 | -1 }
  | {
      kind:
        | "search"
        | "details"
        | "settings"
        | "stop"
        | "next-ask"
        | "graph"
        | "new-session"
        | "new-shell"
        | "toggle-sidebar"
        | "goto-picker"
        | "prev-target"
        | "terminal"
        | "zoom-in"
        | "zoom-out"
        | "zoom-reset";
    };

/** `letter` on a Latin layout; on a non-Latin one (Korean, Japanese, Russian...) the key that stands where it does. */
const isLetter = (e: { key: string; code?: string }, letter: string) =>
  e.key.toLowerCase() === letter || (!/^[a-z]$/i.test(e.key) && e.code === `Key${letter.toUpperCase()}`);

/** Digit 1..9 -> 0..8, falling back to physical Digit1..9 (so Option+1 on macOS and non-Latin layouts work). */
const digitIndex = (e: { key: string; code?: string }): number | null => {
  if (/^[1-9]$/.test(e.key)) return Number(e.key) - 1;
  const m = !/^[0-9]$/.test(e.key) && e.code ? /^Digit([1-9])$/.exec(e.code) : null;
  return m ? Number(m[1]) - 1 : null;
};

const isPeriod = (e: { key: string; code?: string }) => e.key === "." || (!/^[.,]$/.test(e.key) && e.code === "Period");
const isComma = (e: { key: string; code?: string }) => e.key === "," || (!/^[.,]$/.test(e.key) && e.code === "Comma");
const isBackquote = (e: { key: string; code?: string }) => e.code === "Backquote" || (!e.code && (e.key === "`" || e.key === "~"));

/** What a keydown means, or null. Pure so it can be tested without a DOM. */
export function shortcutFor(e: ShortcutEvent, mac: boolean): ShortcutHit | null {
  if (composing(e)) return null;
  // Ctrl+` on every OS: the key left of 1 by where it stands (a Korean or German layout prints another character there)
  if (e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey && (e.code === "Backquote" || (!e.code && e.key === "`"))) {
    return { kind: "terminal" };
  }
  const mod = mac ? e.metaKey && !e.ctrlKey : e.ctrlKey && !e.metaKey;
  const altGr = !!e.getModifierState?.("AltGraph");
  // ⌘⌥1..9 (macOS) / Ctrl+Alt+1..9 (Win/Linux, skipping AltGr): jump directly to Space 1..9
  if (mod && e.altKey && !e.shiftKey && !altGr) {
    // On European Windows/Linux layouts, AltGr arrives as Ctrl+Alt and prints ASCII or non-ASCII characters (², ³, €, £, @, {, [) even when getModifierState("AltGraph") is absent.
    const altGrChar = !mac && e.key.length === 1 && !/^[0-9]$/.test(e.key);
    if (!altGrChar) {
      const idx = digitIndex(e);
      if (idx !== null) return { kind: "space", index: idx };
    }
  }
  if (mod && !e.altKey) {
    // Global UI zoom (outside a terminal; inside a terminal engine-input.ts keeps Cmd/Ctrl+(=/-/0) for terminal font size).
    const nonAsciiZoom = !/^[\x21-\x7e]$/.test(e.key);
    if (
      e.key === "=" ||
      (e.key === "+" && e.code !== "BracketRight") ||
      e.code === "NumpadAdd" ||
      (nonAsciiZoom && e.code === "Equal")
    ) {
      return { kind: "zoom-in" };
    }
    if (!e.shiftKey) {
      if (e.key === "-" || e.code === "NumpadSubtract" || (nonAsciiZoom && e.code === "Minus")) return { kind: "zoom-out" };
      if (e.key === "0" || e.code === "Numpad0" || (nonAsciiZoom && e.code === "Digit0")) return { kind: "zoom-reset" };
    }
  }
  if (mod && e.shiftKey && !e.altKey) {
    if (isLetter(e, "g")) return { kind: "graph" };
    // ⇧ turns ] into } on US layouts: match literal bracket/brace first; fall back to physical key only for non-ASCII/IME
    const nonAsciiKey = !/^[\x21-\x7e]$/.test(e.key);
    if (e.key === "]" || e.key === "}" || (nonAsciiKey && e.code === "BracketRight")) return { kind: "session", step: 1 };
    if (e.key === "[" || e.key === "{" || (nonAsciiKey && e.code === "BracketLeft")) return { kind: "session", step: -1 };
    if (!mac) {
      if (isLetter(e, "t")) return { kind: "new-shell" };
      if (isLetter(e, "b")) return { kind: "toggle-sidebar" };
      if (isLetter(e, "p")) return { kind: "goto-picker" };
      if (isLetter(e, "j")) return { kind: "next-ask" };
      if (isBackquote(e)) return { kind: "prev-target" };
    }
  }
  if (mod && !e.altKey && !e.shiftKey) {
    const idx = digitIndex(e);
    if (idx !== null) return { kind: "bot", index: idx };
    if (isLetter(e, "k")) return { kind: "search" };
    if (isPeriod(e)) return { kind: "details" };
    if (isComma(e)) return { kind: "settings" };
    if (isLetter(e, "j")) return { kind: "next-ask" };
    if (isLetter(e, "n")) return { kind: "new-session" };
    if (mac) {
      if (isLetter(e, "t")) return { kind: "new-shell" };
      if (isLetter(e, "b")) return { kind: "toggle-sidebar" };
      if (isLetter(e, "p")) return { kind: "goto-picker" };
      if (isBackquote(e)) return { kind: "prev-target" };
    }
  }
  if (e.key === "Escape" && !e.metaKey && !e.ctrlKey && !e.altKey && !e.shiftKey) return { kind: "stop" };
  return null;
}

/** The session ⌘⇧] / ⌘⇧[ goes to from `current` (none open: the first, or the last going back), wrapping. */
export function stepSession(ids: string[], current: string | null, step: 1 | -1): string | null {
  if (!ids.length) return null;
  const at = current ? ids.indexOf(current) : -1;
  if (at < 0) return step === 1 ? ids[0] : ids[ids.length - 1];
  return ids[(at + step + ids.length) % ids.length];
}

/** The ask ⌘J goes to: the one after the last jumped-to (in age order), wrapping; the oldest first. */
export function nextAsk<A extends Pick<Ask, "bot"> & { item: { id: string } }>(asks: A[], last: FocusAsk | null): A | null {
  if (!asks.length) return null;
  const at = last ? asks.findIndex((a) => a.bot === last.bot && a.item.id === last.id) : -1;
  return asks[(at + 1) % asks.length];
}

const inTerminal = (t: EventTarget | null) => !!(t as HTMLElement | null)?.closest?.(".xterm");

/** Terminal session ids in TERMINALS order: one group per folder however its path is spelled (`folderGroups`, as the
 *  sidebar groups them), the groups in the saved order. */
export function terminalOrder(rows: readonly { id: string; cwd: string }[], order: readonly string[]): string[] {
  return orderFolders(folderGroups(rows), order).flatMap((g) => g.rows.map((r) => r.id));
}

/** Open the next (1) or previous (-1) terminal workspace/split unit in TERMINALS order, skipping sibling panes already
 *  visible together in the same split. */
function stepTerminal(step: 1 | -1) {
  const store = getStore();
  const s = store.getState();
  const ss = getSessions().getState();
  const ids = terminalOrder(ss.list.filter((r) => isTerminalRec(ss.agents, r)), getFolderPrefs().order);
  const to = stepWorkspaceSession(ids, getSplit().groups, s.ui.view === "session" ? s.ui.session : null, step);
  if (to) store.actions.openSession(to);
}

/** ⌘. / Ctrl+.: the right panel. A SESSIONS chat or terminal has its own (its Plans); anywhere else the bot's chat
 *  comes back first. */
function toggleDetails() {
  const store = getStore();
  const s = store.getState();
  if (s.ui.view !== "chat" && s.ui.view !== "session") store.actions.closeSettings();
  store.actions.togglePanel();
}

/** ⌘⇧G / Ctrl+Shift+G: maximise the side panel in place, or restore it; a closed panel opens on Plans. */
function toggleGraph() {
  const store = getStore();
  const s = store.getState();
  const a = store.actions;
  if (s.ui.panelMax && s.ui.panelOpen) a.setPanelMax(false);
  else if (s.selectedBot) {
    if (s.ui.view !== "chat") a.closeSettings();
    a.setPanelMax(true, s.ui.panelOpen ? undefined : "runs");
  }
}

/** ⌘J / Ctrl+J / Ctrl+Shift+J: jump to the next approval, terminal ask or blocked Kanban task, oldest first. */
function jumpNextAsk() {
  const store = getStore();
  const s = store.getState();
  const all = [
    ...selectAsks(s),
    ...termAsks().map((t) => ({ bot: termAskKey(t.session), item: { id: t.id }, ts: t.ts })),
    ...blockedNow().map((k) => ({ bot: blockedKey(k), item: { id: k.task }, ts: k.ts })),
  ].sort((x, y) => x.ts - y.ts);
  const n = nextAsk(all, s.ui.focusAsk);
  if (n) void store.actions.jumpToAsk(n.bot, n.item.id);
}

/** ⌘B / Ctrl+Shift+B: toggle sidebar visibility in layoutConfig. */
function toggleSidebar() {
  const cfg = getLayoutSnapshot().config;
  void writeLayout({ ...cfg, sidebar: { ...cfg.sidebar, hidden: !cfg.sidebar.hidden } });
}

/** ⌘T / Ctrl+Shift+T: immediately spawn a Shell in the current folder, on Settings › Terminal › Default shell; when
 *  autoTileSplit is on and a TERMINALS session is open with room for another pane, smart auto-splits along its wider
 *  axis. A row or thread on another computer and a folder found gone give no folder: the last one used opens instead. */
export function spawnNewShell(): void {
  closeNewSessionMenu();
  const s = getStore().getState();
  const ss = getSessions();
  const state = ss.getState();
  const here = (...folders: (string | null | undefined)[]) => folders.find((c) => c && !isFolderGone(c)) || undefined;
  if (s.ui.view === "session" && s.ui.session) {
    const rec = state.list.find((r) => r.id === s.ui.session);
    if (rec) {
      const cwd = isRemote(rec) ? undefined : here(termActs.get(rec.id).cwd, rec.cwd);
      if (isTerminalRec(state.agents, rec) && readTermSettings().autoTileSplit) {
        const g = groupOf(getSplit().groups, rec.id);
        if (!g || panesOf(g.layout).length < MAX_PANES) {
          void import("../sessions/SplitView").then((m) => m.splitAutoShell(rec.id, { cwd }));
          return;
        }
      }
      ss.startTerminal(SHELL, cwd);
      return;
    }
  }
  ss.startTerminal(SHELL, here(s.ui.view === "chat" ? threadFolderHere(s, s.selectedBot, s.ui.thread) : null));
}

/** ⌘` / Ctrl+Shift+`: toggle to the previous live MRU target (index 1, skipping any closed session/bot),
 *  or from a non-MRU view (Settings/Tasks/Automations) back to the latest live MRU target (index 0). */
function jumpPrevTarget() {
  const store = getStore();
  const s = store.getState();
  const ss = getSessions().getState();
  const onMruView = s.ui.view === "chat" || s.ui.view === "session";
  const top = !onMruView ? latestMru() : null;
  const candidates = onMruView ? recentMru().slice(1) : top ? [top, ...recentMru().slice(1)] : [];
  for (const prev of candidates) {
    if (prev.kind === "session") {
      const rec = ss.list.find((r) => r.id === prev.session);
      if (!rec) continue;
      if (s.ui.panelMax) store.actions.setPanelMax(false);
      recordMru({ kind: "session", session: rec.id, cwd: rec.cwd });
      store.actions.openSession(rec.id);
      return;
    }
    if (!s.bots.some((b) => b.name === prev.bot)) continue;
    if (s.ui.panelMax) store.actions.setPanelMax(false);
    recordMru({ kind: "bot", bot: prev.bot, thread: prev.thread ?? null });
    if (prev.thread) void store.actions.openThread(prev.bot, prev.thread);
    else void store.actions.selectBot(prev.bot);
    return;
  }
}

const CAPTURE_ALWAYS = new Set<ShortcutHit["kind"]>(["terminal", "goto-picker", "toggle-sidebar", "prev-target", "space", "new-shell"]);

export function useShortcuts(closePeek?: (event: KeyboardEvent) => void): void {
  useEffect(() => {
    // Close Window (⌘W) from the menu bar: a split pane with the keyboard closes before the window does
    listenMenuClose();
    // Capture-phase listener: takes global terminal-safe chords before xterm (which stops keys it handles) can claim them.
    const onTerminalKey = (e: KeyboardEvent) => {
      const mac = isMac();
      const hit = shortcutFor(e, mac);
      if (!hit) return;

      // Capture runs before the YOLO dialog can stop bubbling shortcuts. Leave native Escape alone.
      if ((e.target as HTMLElement | null)?.closest?.("dialog.session-yolo-dialog[open]")) {
        if (hit.kind !== "stop") e.preventDefault();
        return;
      }
      // Always-capture global chords (both macOS and Win/Linux, including inside focused terminals)
      if (hit.kind === "goto-picker") {
        e.preventDefault();
        e.stopPropagation();
        if (!e.repeat) window.dispatchEvent(new Event("omher:goto-picker"));
        return;
      }
      // While the modal Goto Picker is open, do not fire background navigation/layout chords behind it.
      if (typeof document !== "undefined" && document.querySelector('[data-testid="goto-picker"]')) return;
      if (hit.kind === "toggle-sidebar") {
        e.preventDefault();
        e.stopPropagation();
        if (!e.repeat) toggleSidebar();
        return;
      }
      if (hit.kind === "prev-target") {
        e.preventDefault();
        e.stopPropagation();
        if (!e.repeat) jumpPrevTarget();
        return;
      }
      if (hit.kind === "space") {
        if (!SESSIONS_ENTRY) return;
        e.preventDefault();
        e.stopPropagation();
        if (!e.repeat) window.dispatchEvent(new CustomEvent("omher:space-jump", { detail: hit.index }));
        return;
      }
      if (hit.kind === "new-session" && (mac || e.shiftKey)) {
        if (!SESSIONS_ENTRY) return;
        e.preventDefault();
        e.stopPropagation();
        if (!e.repeat) openNewSessionMenu();
        return;
      }
      if (hit.kind === "new-shell") {
        if (!SESSIONS_ENTRY) return;
        e.preventDefault();
        e.stopPropagation();
        // a dialog that wants an answer (Delete bot, Report…) keeps the screen: no terminal opens behind it
        if (!e.repeat && !document.querySelector('[aria-modal="true"]:not([data-testid="session-menu"])')) spawnNewShell();
        return;
      }
      if (hit.kind === "terminal") {
        e.preventDefault();
        e.stopPropagation();
        if (e.repeat) return;
        const store = getStore();
        if (!getTermPanel().open && store.getState().ui.panelMax) store.actions.setPanelMax(false);
        toggleTerminal();
        return;
      }

      // Windows/Linux terminal-safe chords inside xterm (before xterm swallows them)
      if (!mac && inTerminal(e.target)) {
        // Ctrl+Shift+] / [ on Windows and Linux: omher's own chord, which no shell needs
        if (hit.kind === "session" && SESSIONS_ENTRY) {
          e.preventDefault();
          e.stopPropagation();
          stepTerminal(hit.step);
          return;
        }
        // Ctrl+. on Windows and Linux: side panel while in legacy keyboard mode (xterm sends nothing for it)
        if (hit.kind === "details" && !programReadsKeys(e.target)) {
          e.preventDefault();
          e.stopPropagation();
          if (!e.repeat) toggleDetails();
          return;
        }
        // Ctrl+Shift+J on Windows and Linux: jump to next ask from inside a terminal
        if (hit.kind === "next-ask" && e.shiftKey) {
          e.preventDefault();
          e.stopPropagation();
          if (!e.repeat) jumpNextAsk();
          return;
        }
        // Ctrl+Shift+G on Windows and Linux: maximise/restore side panel from inside a terminal
        if (hit.kind === "graph" && e.shiftKey) {
          e.preventDefault();
          e.stopPropagation();
          if (!e.repeat) toggleGraph();
          return;
        }
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (typeof document !== "undefined" && document.querySelector('[data-testid="goto-picker"]')) return;
      if (
        !e.repeat &&
        !composing(e) &&
        (isMac() || !inTerminal(e.target)) &&
        (isMac() ? e.metaKey && !e.ctrlKey : e.ctrlKey && !e.metaKey) &&
        e.shiftKey &&
        !e.altKey &&
        isLetter(e, "n")
      )
        return void (e.preventDefault(), window.dispatchEvent(new Event("omher:new-bot"))); // ⌘⇧N / Ctrl+Shift+N: New bot (Sidebar's +)
      const hit = shortcutFor(e, isMac());
      if (!hit || CAPTURE_ALWAYS.has(hit.kind)) return;
      if (!SESSIONS_ENTRY && (hit.kind === "new-session" || hit.kind === "session")) return;
      // In a terminal session, Ctrl+<key> belongs to the program (Ctrl+K kills a line); ⌘ on macOS stays ours.
      if (!isMac() && inTerminal(e.target)) return;
      const store = getStore();
      const s = store.getState();
      const a = store.actions;
      if (hit.kind === "stop") {
        // Esc belongs to whatever is open first (popover, search field, inline rename, a card's input).
        if (e.defaultPrevented) return;
        const t = e.target as HTMLElement | null;
        if (t && t.closest("input, [role=dialog], [role=menu], [role=listbox]")) return;
        // Esc in the bottom terminal panel is the shell's: it neither stops an answer nor closes the panel
        if (t && t.closest(".termpanel")) return;
        if (closePeek) return closePeek(e);
        // a maximised panel goes back to its own width first (the chat behind it is inert anyway)
        if (s.ui.panelMax && s.ui.panelOpen) {
          e.preventDefault();
          a.setPanelMax(false);
          return;
        }
        const bot = s.selectedBot;
        const thread = s.ui.thread;
        if (s.ui.view === "chat" && bot && thread) {
          // an open thread: Esc stops that thread's turn, never the bot's main chat (ThreadChat's Stop)
          if (s.chats[threadKey(bot, thread)]?.turn) {
            e.preventDefault();
            void a.threadInterrupt(bot, thread);
          }
        } else if (s.ui.view === "chat" && bot && s.chats[bot]?.turn) {
          e.preventDefault();
          void a.interrupt();
        } else if (s.ui.view === "session" && s.ui.session) {
          // a SESSIONS chat: Esc is the agent's own interrupt (Claude Code `interrupt`, Codex `turn/interrupt`,
          // pi `abort`, Hermes `session.interrupt`)
          const key = getSessions().chatKey(s.ui.session);
          if (key && s.chats[key]?.turn) {
            e.preventDefault();
            void getSessions().interrupt(s.ui.session);
          }
        }
        return;
      }
      if (hit.kind === "zoom-in" || hit.kind === "zoom-out" || hit.kind === "zoom-reset") {
        // Inside a focused terminal, engine-input.ts handles Cmd/Ctrl+(=/-/0) as terminal font size.
        if (inTerminal(e.target)) return;
        e.preventDefault();
        if (hit.kind === "zoom-in") stepUserZoom(1);
        else if (hit.kind === "zoom-out") stepUserZoom(-1);
        else resetUserZoom();
        return;
      }
      e.preventDefault();
      if (hit.kind === "graph") {
        toggleGraph();
      } else if (hit.kind === "bot") {
        const b = selectSidebarBots(s)[hit.index];
        if (b) void a.selectBot(b.name);
      } else if (hit.kind === "new-session") {
        openNewSessionMenu();
      } else if (hit.kind === "session") {
        stepTerminal(hit.step);
      } else if (hit.kind === "next-ask") {
        jumpNextAsk();
      } else if (hit.kind === "search") {
        const el = document.querySelector<HTMLInputElement>('[data-testid="bot-search"]');
        el?.focus();
        el?.select();
      } else if (hit.kind === "details") {
        toggleDetails();
      } else if (hit.kind === "settings") {
        if (s.ui.view === "settings") a.closeSettings();
        else a.openSettings();
      }
    };
    window.addEventListener("keydown", onTerminalKey, true);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onTerminalKey, true);
      window.removeEventListener("keydown", onKey);
    };
  }, [closePeek]);
}
