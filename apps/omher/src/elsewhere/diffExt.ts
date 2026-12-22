// Pure helpers & in-memory UI state for Extended Diff & PR tabs (BOUNDARY rule 95).
import { useSyncExternalStore } from "react";
import { hlLang, type HlLang } from "../chat/parts/highlight";
import type { ExtendedDiffFile } from "../lib/protocol";
import { parseDiff, type DiffRow } from "./diffHunks";

const TEST_PATH_RE = /(?:^|\/)(?:__tests__|tests?|spec|e2e)\/|\.(?:test|spec)\.[^./]+$|_test\.[^./]+$|^test_[^/]+\.py$/i;

/** Whether `path` looks like an automated test file (used by the "Hide tests" filter toggle). */
export function isTestPath(path: string): boolean {
  const norm = path.replace(/\\/g, "/");
  return TEST_PATH_RE.test(norm);
}

/** Map a repository file path to a refractor grammar name, or null when unsupported. */
export function diffLangForPath(path: string): HlLang | null {
  const base = path.split(/[\\/]/).pop() ?? "";
  const dot = base.lastIndexOf(".");
  if (dot < 0) return null;
  const ext = base.slice(dot + 1).toLowerCase();
  return hlLang(ext);
}

export interface SplitRow {
  kind: "hunk" | "pair" | "other";
  hunkText?: string;
  left?: { line: number; sign: "-" | " "; text: string; rowIndex: number };
  right?: { line: number; sign: "+" | " "; text: string; rowIndex: number };
  otherText?: string;
}

/** Pair consecutive `-` and `+` lines in a file patch into side-by-side split rows. */
export function buildSplitRows(patch: string): SplitRow[] {
  const rawLines = patch.split("\n");
  const parsed: DiffRow[] = parseDiff(patch);
  const out: SplitRow[] = [];
  let i = 0;
  while (i < parsed.length) {
    const r = parsed[i]!;
    if (r.kind === "file" || r.kind === "meta") {
      i++;
      continue;
    }
    if (r.kind === "hunk") {
      out.push({ kind: "hunk", hunkText: rawLines[i] ?? "" });
      i++;
      continue;
    }
    if (r.kind === "other") {
      const txt = rawLines[i] ?? "";
      if (txt.trim()) out.push({ kind: "other", otherText: txt });
      i++;
      continue;
    }
    if (r.sign === " ") {
      out.push({
        kind: "pair",
        left: { line: r.line, sign: " ", text: r.text, rowIndex: i },
        right: { line: r.line, sign: " ", text: r.text, rowIndex: i },
      });
      i++;
      continue;
    }
    const dels: { line: number; text: string; rowIndex: number }[] = [];
    const adds: { line: number; text: string; rowIndex: number }[] = [];
    while (i < parsed.length) {
      const cur = parsed[i]!;
      if (cur.kind !== "line" || cur.sign === " ") break;
      if (cur.sign === "-") dels.push({ line: cur.line, text: cur.text, rowIndex: i });
      else adds.push({ line: cur.line, text: cur.text, rowIndex: i });
      i++;
    }
    const count = Math.max(dels.length, adds.length);
    for (let k = 0; k < count; k++) {
      const d = dels[k];
      const a = adds[k];
      out.push({
        kind: "pair",
        left: d ? { line: d.line, sign: "-", text: d.text, rowIndex: d.rowIndex } : undefined,
        right: a ? { line: a.line, sign: "+", text: a.text, rowIndex: a.rowIndex } : undefined,
      });
    }
  }
  return out;
}

// ---- Viewed-file state (in-memory, auto-clears when content_digest changes) ----
const viewedDigests = new Map<string, string>();
const viewedSubs = new Set<() => void>();
let viewedVer = 0;

function emitViewed(): void {
  viewedVer++;
  for (const fn of [...viewedSubs]) fn();
}

export function viewedKey(scopeKey: string, filePath: string): string {
  return `${scopeKey}\u0000${filePath}`;
}

export function isFileViewed(scopeKey: string, filePath: string, digest: string): boolean {
  if (!digest) return false;
  return viewedDigests.get(viewedKey(scopeKey, filePath)) === digest;
}

export function toggleFileViewed(scopeKey: string, filePath: string, digest: string): boolean {
  if (!digest) return false;
  const k = viewedKey(scopeKey, filePath);
  if (viewedDigests.get(k) === digest) {
    viewedDigests.delete(k);
    emitViewed();
    return false;
  }
  viewedDigests.set(k, digest);
  emitViewed();
  return true;
}

export function pruneStaleViewed(scopeKey: string, files: readonly Pick<ExtendedDiffFile, "path" | "content_digest">[]): void {
  let changed = false;
  const byPath = new Map(files.map((f) => [f.path, f.content_digest]));
  for (const [k, d] of [...viewedDigests.entries()]) {
    if (!k.startsWith(`${scopeKey}\u0000`)) continue;
    const fp = k.slice(scopeKey.length + 1);
    const cur = byPath.get(fp);
    if (!cur || cur !== d) {
      viewedDigests.delete(k);
      changed = true;
    }
  }
  if (changed) emitViewed();
}

export function clearViewedForTests(): void {
  viewedDigests.clear();
  emitViewed();
}

export function useViewedVersion(): number {
  return useSyncExternalStore(
    (fn) => {
      viewedSubs.add(fn);
      return () => void viewedSubs.delete(fn);
    },
    () => viewedVer,
    () => viewedVer,
  );
}

// ---- Focus-file channel (TurnFilesSummary -> DiffTab scroll/focus) ----
let pendingFocusFile: { path: string; seq: number } | null = null;
const focusSubs = new Set<() => void>();
let focusSeq = 0;

export function requestFocusDiffFile(path: string): void {
  pendingFocusFile = { path, seq: ++focusSeq };
  for (const fn of [...focusSubs]) fn();
}

export function useFocusDiffFile(): { path: string; seq: number } | null {
  return useSyncExternalStore(
    (fn) => {
      focusSubs.add(fn);
      return () => void focusSubs.delete(fn);
    },
    () => pendingFocusFile,
    () => pendingFocusFile,
  );
}
