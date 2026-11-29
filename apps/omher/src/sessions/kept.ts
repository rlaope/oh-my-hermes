// TERMINALS rows whose programs kept running across Restart to update (BOUNDARY rule 69, src-tauri keep.rs). The shell
// takes them back from its keeper before the window exists and tells the page only their link ids, in the window's
// initialization script (`window.__OMHER_KEPT__`). The restore attaches such a row to its running program
// (`kept_attach`) instead of starting, continuing or asking anything for it; the shell ends the ones nobody attaches.
// On the way out, Restart to update names the rows to keep: running TERMINALS rows of this computer's own terminals,
// with Settings › Terminal "Keep running across updates" on.
import { isLinkId } from "./termLink";

/** The link ids the shell said came back, read once per page load; each is attached once. */
let kept: Set<string> | null = null;

/** What the initialization script said: link ids of rule 22's shape only, anything else is ignored. */
export function parseKept(v: unknown): string[] {
  if (!Array.isArray(v)) return [];
  return [...new Set(v.filter((x): x is string => typeof x === "string" && isLinkId(x)))].slice(0, 64);
}

function load(): Set<string> {
  if (kept) return kept;
  // `window` in the page (the initialization script set it before any script ran)
  const v = (globalThis as { __OMHER_KEPT__?: unknown }).__OMHER_KEPT__;
  kept = new Set(parseKept(v));
  return kept;
}

/** Whether the row with link id `link` came back running. */
export function isKept(link: string | undefined): boolean {
  return !!link && load().has(link);
}

/** The row's program is attached now (or it will never be): it no longer counts as kept. */
export function dropKept(link: string | undefined): void {
  if (link) load().delete(link);
}

/** Whether this system keeps terminals across an update at all: macOS only, as the shell decides (keep.rs
 *  `supported`). Elsewhere Restart to update names no row to keep and its prompt treats every row as stopped. */
export function keepSupported(): boolean {
  return typeof navigator !== "undefined" && /Mac/.test(navigator.platform);
}

/** For the tests: forget what was read. */
export function resetKept(): void {
  kept = null;
}

/** One row Restart to update keeps: its pty's session id and its link id. */
export type KeepRow = [number, string];
