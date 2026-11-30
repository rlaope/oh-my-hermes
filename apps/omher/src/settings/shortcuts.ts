// Settings › General › Keyboard: the app's shortcuts, as this computer types them. The page lists them and the
// Settings search offers one entry per row, both from this list, so a shortcut shown only on one platform is searched
// only there.
import type { Key } from "../i18n";

const MOD = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘" : "Ctrl+";
const WIN = typeof navigator !== "undefined" && /^Win/.test(navigator.platform);
export const SHORTCUTS: [string, Key][] = [
  [`${MOD}1 … ${MOD}9`, "key.openBot"],
  [`${MOD}K`, "key.search"],
  [`${MOD}.`, "key.details"],
  [`${MOD},`, "key.settings"],
  [`${MOD}J`, "key.nextAsk"],
  [MOD === "⌘" ? "⌥↑ · ⌥↓" : "Alt+↑ · Alt+↓", "key.ownMessages"],
  [MOD === "⌘" ? `${MOD}N · ${MOD}T` : `${MOD}N`, "key.newSession"],
  [MOD === "⌘" ? "⌘D · ⌘⇧D" : "Ctrl+Shift+D · Alt+Shift+D", "key.splitPane"],
  [MOD === "⌘" ? "⌘W" : "Ctrl+Shift+W", "key.closePane"],
  [MOD === "⌘" ? "⌘⌥ ←↑↓→" : "Ctrl+Alt+ ←↑↓→", "key.focusPane"],
  [MOD === "⌘" ? "⌘] · ⌘[" : "Ctrl+Tab · Ctrl+Shift+Tab", "key.stepPane"],
  [MOD === "⌘" ? "⌘⇧⌥ ←↑↓→" : "Ctrl+Alt+Shift+ ←↑↓→", "key.movePane"],
  [MOD === "⌘" ? "⌘⇧↩" : "Ctrl+Shift+Enter", "key.zoomPane"],
  [MOD === "⌘" ? "⌘⌃=" : "Ctrl+Alt+=", "key.equalizePanes"],
  [MOD === "⌘" ? "⌘= · ⌘- · ⌘0" : "Ctrl+= · Ctrl+- · Ctrl+0", "key.termFont"],
  ...(MOD === "⌘"
    ? ([
        ["⌘← · ⌘→ · ⌘⌫ · ⌘⌦", "key.termLine"],
        ["⌥← · ⌥→", "key.termWord"],
      ] as [string, Key][])
    : ([
        [WIN ? "Ctrl+C · Ctrl+V · Ctrl+Shift+C · Ctrl+Shift+V · Ctrl+Insert · Shift+Insert" : "Ctrl+Shift+C · Ctrl+Shift+V · Ctrl+Insert · Shift+Insert", "key.termCopyPaste"],
        ["Ctrl+Shift+A", "key.termSelectAll"],
      ] as [string, Key][])),
  [MOD === "⌘" ? "⌘K" : "Ctrl+Shift+K", "key.termClear"],
  [MOD === "⌘" ? "⌘Home · ⌘End" : "Ctrl+Home · Ctrl+End", "key.termScroll"],
  [MOD === "⌘" ? "⌘↑ · ⌘↓" : "Ctrl+↑ · Ctrl+↓", "key.termPrompt"],
  [MOD === "⌘" ? "⌘⇧C" : "Alt+Shift+C", "key.copyLink"],
  ["1 · 2 · 3", "key.cardKeys"],
  ["Esc", "key.stop"],
];
