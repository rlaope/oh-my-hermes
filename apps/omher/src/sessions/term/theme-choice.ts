// Which terminal theme is in use, shared with the shell so an agent's `omher theme apply` reaches it (BOUNDARY rule 120,
// src-tauri/src/term_choice.rs). On the desktop the shell's file is what counts once there is one, and the settings
// (settings.ts), which the page draws from, follow it: this tells the shell each pick made here, takes the ones made
// outside, now or while omher was closed, and holds what Settings shows about them.
import { readStored } from "../../lib/storage";
import { themeHost, type ThemeAct, type ThemeChoice } from "../theme-host";
import { onTermSettings, readTermSettings, TERM_DEFAULTS, TERM_KEY, writeTermSettings, type TermSettings } from "./settings";
import { readThemeFiles, themeFile } from "./theme-files";
import { FILE_PREFIX } from "./themes";

type Slot = "dark" | "light";
const KEY = { dark: "themeDark", light: "themeLight" } as const;
const SLOTS: readonly Slot[] = ["dark", "light"];

let choice: ThemeChoice | null = null;
/** What the shell was last told, or last said. */
let known: Record<Slot, string> = { dark: "", light: "" };
/** Questions on their way: only the last one's answer holds. */
let waiting = 0;
let last: Promise<unknown> = Promise.resolve();
let stop: (() => void)[] = [];
const listeners = new Set<() => void>();

/** What holds now; null until the shell has answered, and where there is none. */
export const themeChoice = (): ThemeChoice | null => choice;
/** Hear that it changed. */
export function onThemeChoice(fn: () => void): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

const picks = (s: TermSettings): Record<Slot, string> => ({ dark: s.themeDark, light: s.themeLight });
const mode = (): Slot => (typeof document !== "undefined" && document.documentElement.dataset.theme === "light" ? "light" : "dark");

/** One at a time, in order. */
function ask(act: () => ThemeAct): void {
  const host = themeHost();
  if (!host) return;
  waiting++;
  last = last
    .then(() => host.choice(act()))
    .then(async (said) => {
      const fresh = SLOTS.map((slot) => said[slot] ?? "").filter((id) => id.startsWith(FILE_PREFIX) && !themeFile(id.slice(FILE_PREFIX.length))?.theme);
      // its folder may be as new as the choice: read first, or omher's own theme would show for a moment
      if (fresh.length) await readThemeFiles();
      if (waiting > 1) return; // a later answer holds
      const other = SLOTS.filter((slot) => said[slot] && said[slot] !== known[slot]);
      for (const slot of other) known[slot] = said[slot]!;
      choice = said;
      if (other.length) writeTermSettings(Object.fromEntries(other.map((slot) => [KEY[slot], said[slot]])));
      for (const fn of listeners) fn();
    })
    .catch(() => undefined) // the pick holds in this window all the same
    .finally(() => waiting--);
}

const read = () => ask(() => ({ act: "read", ...known, mode: mode() }));

/** From the start of the app on. */
export function startThemeChoice(): void {
  const host = themeHost();
  if (!host || stop.length) return;
  // a narrow window has defaults of its own (settings.ts), which nobody picked
  known = picks(readStored(TERM_KEY) ? readTermSettings() : TERM_DEFAULTS);
  stop.push(
    onTermSettings((s) => {
      const now = picks(s);
      for (const slot of SLOTS) {
        if (now[slot] === known[slot]) continue;
        const id = (known[slot] = now[slot]);
        ask(() => ({ act: "pick", slot, id, mode: mode() }));
      }
    }),
  );
  host.onChange(read);
  if (typeof MutationObserver !== "undefined") {
    const look = new MutationObserver(read);
    look.observe(document.documentElement, { attributeFilter: ["data-theme"] });
    stop.push(() => look.disconnect());
  }
  read();
}

/** Go back to what the last apply from outside replaced. */
export const undoTheme = (): void => ask(() => ({ act: "undo" }));
/** Keep what is applied: there is nothing to undo any more. */
export const keepTheme = (): void => ask(() => ({ act: "keep" }));

/** Tests: as if the app had just started. */
export function resetThemeChoice(): void {
  for (const fn of stop) fn();
  stop = [];
  choice = null;
  waiting = 0;
  last = Promise.resolve();
}
