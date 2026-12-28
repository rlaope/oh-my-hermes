// Settings › General › Sidebar: "Show details on hover". On (the default) a sidebar mark opens its details card when
// the pointer rests on it (the usage meters' card); off, the card opens only on a click. Saved on this computer in
// `omher.hoverCards`.
import { useListenerSnapshot } from "../lib/useListenerSnapshot";

const KEY = "omher.hoverCards";
const subs = new Set<() => void>();

/** On unless turned off. */
export function hoverCards(): boolean {
  try {
    return typeof localStorage === "undefined" || localStorage.getItem(KEY) !== "off";
  } catch {
    return true;
  }
}

export function setHoverCards(on: boolean): void {
  try {
    localStorage.setItem(KEY, on ? "on" : "off");
  } catch {
    /* no storage: this run only */
  }
  for (const f of subs) f();
}

/** The setting, re-read when Settings changes it. */
export function useHoverCards(): boolean {
  return useListenerSnapshot(subs, hoverCards);
}
