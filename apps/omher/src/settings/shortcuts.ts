// Settings › General › Keyboard: the app's shortcuts, as this computer types them. The page lists them and the
// Settings search offers one entry per row, both from this list, so a shortcut shown only on one platform is searched
// only there.
import type { Key } from "../i18n";

const MAC = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);
const MOD = MAC ? "⌘" : "Ctrl+";
const WIN = typeof navigator !== "undefined" && /^Win/.test(navigator.platform);
export const SHORTCUTS: [string, Key][] = [
  [`${MOD}1 … ${MOD}9`, "key.openBot"],
  [`${MOD}K`, "key.search"],
  [MAC ? "⌘P" : "Ctrl+Shift+P", "key.gotoPicker"],
  [MAC ? "⌘`" : "Ctrl+Shift+`", "key.prevTarget"],
  [MAC ? "⌘B" : "Ctrl+Shift+B", "key.toggleSidebar"],
  [`${MOD}.`, "key.details"],
  [`${MOD},`, "key.settings"],
  [MAC ? "⌘J" : "Ctrl+J · Ctrl+Shift+J", "key.nextAsk"],
  [MAC ? "⌥↑ · ⌥↓" : "Alt+↑ · Alt+↓", "key.ownMessages"],
  [MAC ? "⌘T" : "Ctrl+Shift+T", "key.newSession"],
  [`${MOD}N`, "key.newSessionPick"],
  [MAC ? "⌘⇧N" : "Ctrl+Shift+N", "key.newBot"],
  [MAC ? "⌘⇧] · ⌘⇧[" : "Ctrl+Shift+] · Ctrl+Shift+[", "key.stepSession"],
  [MAC ? "⌘⌥1 … ⌘⌥9" : "Ctrl+Alt+1 … Ctrl+Alt+9", "key.jumpSpace"],
  ["Ctrl+`", "key.termPanel"],
  [MAC ? "⌘⇧G" : "Ctrl+Shift+G", "key.maxPanel"],
  [MAC ? "⌘D · ⌘⇧D" : "Ctrl+Shift+D · Alt+Shift+D", "key.splitPane"],
  [MAC ? "⌘⇧\\" : "Ctrl+Shift+\\", "key.autoSplit"],
  [MAC ? "⌘⌃ ←↑↓→" : "Alt+Shift+ ←↑↓→", "key.resizePane"],
  [MAC ? "⌘W" : "Ctrl+Shift+W", "key.closePane"],
  [MAC ? "⌘⌥ ←↑↓→" : "Ctrl+Alt+ ←↑↓→", "key.focusPane"],
  [MAC ? "⌘] · ⌘[" : "Ctrl+Tab · Ctrl+Shift+Tab", "key.stepPane"],
  [MAC ? "⌘⇧⌥ ←↑↓→" : "Ctrl+Alt+Shift+ ←↑↓→", "key.movePane"],
  [MAC ? "⌘⇧↩" : "Ctrl+Shift+Enter", "key.zoomPane"],
  [MAC ? "⌘⌃=" : "Ctrl+Alt+=", "key.equalizePanes"],
  [MAC ? "⌘= · ⌘- · ⌘0" : "Ctrl+= · Ctrl+- · Ctrl+0", "key.uiZoom"],
  [MAC ? "⌘= · ⌘- · ⌘0" : "Ctrl+= · Ctrl+- · Ctrl+0", "key.termFont"],
  ...(MAC
    ? ([
        ["⌘← · ⌘→ · ⌘⌫ · ⌘⌦", "key.termLine"],
        ["⌥← · ⌥→", "key.termWord"],
      ] as [string, Key][])
    : ([
        [WIN ? "Ctrl+C · Ctrl+V · Ctrl+Shift+C · Ctrl+Shift+V · Ctrl+Insert · Shift+Insert" : "Ctrl+Shift+C · Ctrl+Shift+V · Ctrl+Insert · Shift+Insert", "key.termCopyPaste"],
        ["Ctrl+Shift+A", "key.termSelectAll"],
      ] as [string, Key][])),
  [MAC ? "⌘K" : "Ctrl+Shift+K", "key.termClear"],
  [MAC ? "⌘Home · ⌘End" : "Ctrl+Home · Ctrl+End", "key.termScroll"],
  [MAC ? "⌘↑ · ⌘↓" : "Ctrl+↑ · Ctrl+↓", "key.termPrompt"],
  [MAC ? "⌘⇧C" : "Alt+Shift+C", "key.copyLink"],
  ["1 · 2 · 3", "key.cardKeys"],
  ["Esc", "key.stop"],
];
