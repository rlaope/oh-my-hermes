// A TERMINALS folder header's git state (BOUNDARY rule 62): the branch (the short commit when detached), how many files
// are changed and how far the branch is ahead of and behind its upstream as of the person's last fetch, read-only.
//
// The page decides when; the bridge on this computer answers (`term.git_stamps`, `term.git_status`; never sent to a
// server in remote-only mode, remoteOps.ts). While Settings › Terminal "Git state on folders" is on, the window is
// not hidden and the session is not ending (sessionEnd.ts), every GIT_LOOK_MS the folders whose headers are on screen
// (at most GIT_LOOK_MAX) are looked at: the bridge hashes the modification time and size of HEAD, index and the current
// branch's ref, running nothing. A folder is read (one hardened `git status`) only when that stamp changed, when the
// agent in one of its terminals says it stopped working (agentState.ts; output flowing never counts), when it is first
// shown, or GIT_SAFETY_MS after its last read (an editor's save changes none of the three files); never within
// GIT_FLOOR_MS of its last read and at most GIT_READS_PER_LOOK a look. The bridge keeps the same floor and runs at
// most 4 reads at once on its own; what it holds back answers `later`, which changes nothing here. A read that fails
// or times out shows nothing and waits GIT_BACKOFF_MS, doubling to GIT_BACKOFF_MAX_MS, so a huge repository costs one
// slow read every few minutes and never holds the list (the reads are not awaited by anything that draws). The intervals come
// from 2rami/kasaterm's folder git badge (a look every 1.5 s, 5 s between reads on a change, 30 s with nothing
// changed); code written fresh. `planGitReads` is the schedule as a pure function, `createFolderGit` the store.
import { useEffect, useRef, useSyncExternalStore, type RefObject } from "react";
import { remoteOnly } from "../app/remote";
import { sessionEnding } from "../app/sessionEnd";
import { t } from "../i18n";
import type { FolderGitState } from "../lib/protocol";
import { getStore } from "../state/store";
import type { AgentState } from "./agentState";
import { onTermSettings, readTermSettings } from "./term/settings";
import { pathKey } from "./folders";

/** How often the on-screen folders' stamps are looked at (kasaterm's badge poller sleeps 1.5 s). */
export const GIT_LOOK_MS = 1_500;
/** The least time between two reads of one folder (kasaterm's BADGE_CHANGE_GAP). */
export const GIT_FLOOR_MS = 5_000;
/** A folder is read again after this long with nothing changed (kasaterm's idle period for a watched repository). */
export const GIT_SAFETY_MS = 30_000;
/** Reads started in one look at most (the bridge's git pool, rule 10's GIT_POOL). */
export const GIT_READS_PER_LOOK = 4;
/** Folders whose stamps one look asks for at most (the bridge refuses more). */
export const GIT_LOOK_MAX = 32;
/** After a read that failed or timed out, the wait before that folder is read again; it doubles to the max. */
export const GIT_BACKOFF_MS = 60_000;
export const GIT_BACKOFF_MAX_MS = 600_000;

/** What the page remembers of one folder (keyed by `pathKey`). */
export interface FolderMem {
  /** The stamp its last read was made at. */
  stamp: string;
  /** ms since epoch of its last read. */
  readAt: number;
  /** Reads in a row that failed or timed out. */
  fails: number;
  /** One of its terminals went from working to idle since its last read. */
  nudged: boolean;
  /** What its last read found; null: nothing to show. */
  state: FolderGitState | null;
}

/** The least wait after a folder's last read: the floor, or the back-off after `fails` failed reads. */
export const gitWaitMs = (fails: number): number => (fails <= 0 ? GIT_FLOOR_MS : Math.min(GIT_BACKOFF_MS * 2 ** (fails - 1), GIT_BACKOFF_MAX_MS));

/** Which of `folders` (keys, in the order the list shows them) to read at `now`, at most `cap`: a folder in a
 *  repository (a stamp) never read yet first, then one whose stamp changed or that was nudged, then one read
 *  GIT_SAFETY_MS ago (or due again after a failure); none within its wait (`gitWaitMs`), none without a stamp. */
export function planGitReads(now: number, folders: readonly string[], stamps: ReadonlyMap<string, string | null>, mem: ReadonlyMap<string, FolderMem>, cap = GIT_READS_PER_LOOK): string[] {
  const due: { key: string; rank: number }[] = [];
  for (const key of folders) {
    const stamp = stamps.get(key);
    if (!stamp) continue;
    const m = mem.get(key);
    if (!m) {
      due.push({ key, rank: 0 });
      continue;
    }
    if (now - m.readAt < gitWaitMs(m.fails)) continue;
    if (m.nudged || stamp !== m.stamp) due.push({ key, rank: 1 });
    else if (m.fails > 0 || now - m.readAt >= GIT_SAFETY_MS) due.push({ key, rank: 2 });
  }
  return due
    .sort((a, b) => a.rank - b.rank)
    .slice(0, Math.max(0, cap))
    .map((d) => d.key);
}

export interface FolderGitDeps {
  /** The setting is on and omher uses this computer's bridge (not a server, rule 47). */
  enabled(): boolean;
  /** The window is hidden. */
  hidden(): boolean;
  /** omher is quitting or the system is logging off (sessionEnd.ts): nothing new starts. */
  ending(): boolean;
  stamps(folders: string[]): Promise<Record<string, string | null>>;
  /** One folder's read; `later`: the bridge's own floor or pool held it back, which changes nothing here. */
  status(folder: string): Promise<{ state: FolderGitState | null; later?: boolean }>;
  now(): number;
}

export function createFolderGit(deps: FolderGitDeps) {
  /** Folders whose headers are on screen: key -> the path as spelled and how many headers show it. */
  const shown = new Map<string, { path: string; n: number }>();
  const mem = new Map<string, FolderMem>();
  const subs = new Map<string, Set<() => void>>();
  let looking = false;
  const notify = (key: string) => {
    for (const f of [...(subs.get(key) ?? [])]) f();
  };
  const forget = (key: string) => {
    const had = mem.get(key)?.state;
    mem.delete(key);
    if (had) notify(key);
  };
  const clear = () => {
    for (const key of [...mem.keys()]) forget(key);
  };
  return {
    /** A header of folder `cwd` is on screen; the returned function says it no longer is. "" is no folder of this
     *  computer (a Space of another one's): nothing is asked about it. */
    show(cwd: string): () => void {
      if (!cwd) return () => {};
      const key = pathKey(cwd);
      const s = shown.get(key);
      shown.set(key, { path: s?.path ?? cwd, n: (s?.n ?? 0) + 1 });
      let done = false;
      return () => {
        if (done) return;
        done = true;
        const now = shown.get(key);
        if (!now) return;
        if (now.n > 1) shown.set(key, { ...now, n: now.n - 1 });
        else shown.delete(key);
      };
    },
    shownCount: (): number => shown.size,
    /** One of folder `cwd`'s terminals went from working to idle: read it at the next look (after its floor). */
    nudge(cwd: string): void {
      const key = pathKey(cwd);
      const m = mem.get(key);
      if (m && !m.nudged) mem.set(key, { ...m, nudged: true });
    },
    get: (key: string): FolderGitState | null => mem.get(key)?.state ?? null,
    subscribe(key: string, fn: () => void): () => void {
      let set = subs.get(key);
      if (!set) subs.set(key, (set = new Set()));
      set.add(fn);
      return () => {
        set.delete(fn);
        if (set.size === 0 && subs.get(key) === set) subs.delete(key);
      };
    },
    /** Off (the setting, or a server): everything shown is dropped, nothing is asked. */
    clear,
    /** One look: the stamps of the folders on screen, then the reads `planGitReads` picks. Nothing while off, hidden,
     *  while the session ends, or with no folder on screen, and never two looks at once. */
    async look(): Promise<void> {
      if (!deps.enabled()) return clear();
      if (looking || deps.hidden() || deps.ending() || shown.size === 0) return;
      looking = true;
      try {
        const list = [...shown].slice(0, GIT_LOOK_MAX);
        let got: Record<string, string | null>;
        try {
          got = await deps.stamps(list.map(([, v]) => v.path));
        } catch {
          return; // no bridge here (or an older one): nothing to show, nothing kept from it
        }
        const stamps = new Map(list.map(([key, v]) => [key, typeof got[v.path] === "string" ? got[v.path] : null] as const));
        // no longer in a repository: shows nothing
        for (const [key, s] of stamps) if (!s) forget(key);
        const now = deps.now();
        const reads = planGitReads(now, list.map(([key]) => key), stamps, mem);
        await Promise.all(
          reads.map(async (key) => {
            const path = list.find(([k]) => k === key)![1].path;
            const stamp = stamps.get(key)!;
            let state: FolderGitState | null = null;
            try {
              const got = await deps.status(path);
              // the bridge's own floor or pool: not a read, so nothing changes (asked again at a later look)
              if (got.later) return;
              state = got.state;
            } catch {
              state = null;
            }
            // switched off while it ran: the answer is dropped
            if (!deps.enabled()) return;
            const prev = mem.get(key);
            mem.set(key, { stamp, readAt: now, fails: state ? 0 : (prev?.fails ?? 0) + 1, nudged: false, state });
            if (JSON.stringify(prev?.state ?? null) !== JSON.stringify(state)) notify(key);
          }),
        );
      } finally {
        looking = false;
      }
    },
  };
}

export type FolderGitStore = ReturnType<typeof createFolderGit>;

/** The app's one store: this computer's bridge, the setting, the window's visibility. */
export const folderGit: FolderGitStore = createFolderGit({
  enabled: () => readTermSettings().folderGit && !remoteOnly(),
  hidden: () => typeof document !== "undefined" && document.visibilityState === "hidden",
  ending: () => sessionEnding(),
  stamps: (folders) => getStore().actions.gitStamps(folders).then((r) => r.stamps),
  status: (folder) => getStore().actions.gitStatus(folder),
  now: () => Date.now(),
});

// one timer for the app, running only while a header is on screen; the setting and the window's return look at once
let timer: ReturnType<typeof setInterval> | null = null;
let headers = 0;
const lookSoon = () => void folderGit.look();
function started(): () => void {
  headers += 1;
  if (headers === 1) {
    timer = setInterval(lookSoon, GIT_LOOK_MS);
    if (typeof document !== "undefined") document.addEventListener("visibilitychange", lookSoon);
  }
  // a header just shown is read at once, not a look later
  setTimeout(lookSoon, 0);
  return () => {
    headers -= 1;
    if (headers > 0) return;
    if (timer !== null) clearInterval(timer);
    timer = null;
    if (typeof document !== "undefined") document.removeEventListener("visibilitychange", lookSoon);
  };
}
onTermSettings(() => lookSoon());

/** Whether any of a folder's running terminals has an agent that says it is working (agentState.ts, rule 58): what
 *  the header's re-read follows, so a turn ending reads the folder again. Output alone never counts: a dev server or a
 *  build log printing all day would re-read the folder every few seconds. */
export const agentWorking = (states: readonly (Pick<AgentState, "state"> | null | undefined)[]): boolean => states.some((s) => s?.state === "working");

/** Folder `cwd`'s git state for its header `el`: registered while `el` is on screen (the whole header when no
 *  IntersectionObserver), read again soon after `working` turns false. null: show nothing. */
export function useFolderGit(cwd: string, el: RefObject<HTMLElement | null>, working: boolean, store: FolderGitStore = folderGit): FolderGitState | null {
  const key = pathKey(cwd);
  useEffect(() => {
    if (!cwd) return;
    const stop = store === folderGit ? started() : () => {};
    const node = el.current;
    let off: (() => void) | null = null;
    const on = () => {
      if (!off) off = store.show(cwd);
      if (store === folderGit) lookSoon();
    };
    const away = () => {
      off?.();
      off = null;
    };
    if (!node || typeof IntersectionObserver === "undefined") {
      on();
      return () => {
        away();
        stop();
      };
    }
    const io = new IntersectionObserver((es) => (es.some((e) => e.isIntersecting) ? on() : away()));
    io.observe(node);
    return () => {
      io.disconnect();
      away();
      stop();
    };
  }, [cwd, el, store]);
  const was = useRef(working);
  useEffect(() => {
    if (was.current && !working) store.nudge(cwd);
    was.current = working;
  }, [working, cwd, store]);
  return useSyncExternalStore(
    (f) => store.subscribe(key, f),
    () => store.get(key),
    () => store.get(key),
  );
}

/** `s` cut in the middle to at most `max` characters (whole code points), the cut shown as `…`. */
export function middleTruncate(s: string, max = 20): string {
  const cs = Array.from(s);
  if (cs.length <= max) return s;
  const keep = Math.max(1, max - 1);
  const head = Math.ceil(keep / 2);
  return cs.slice(0, head).join("") + "…" + cs.slice(cs.length - (keep - head)).join("");
}

/** What the header shows for `g`: the name (branch, else short commit), `±N` (when any changed; `±N+` when cut),
 *  `↑a` and `↓b` (each when not zero), and the hover text that spells them out, one fact a line. */
export function gitFace(g: FolderGitState): { name: string; changed: string | null; ahead: string | null; behind: string | null; tip: string } {
  const full = g.branch ?? g.commit ?? "";
  const changed = g.changed > 0 ? `±${g.changed}${g.more ? "+" : ""}` : null;
  const tip = [
    g.branch !== null ? t("term.git.branch", { name: g.branch }) : t("term.git.detached", { commit: g.commit ?? "" }),
    g.more ? t("term.git.changedMore", { n: g.changed }) : g.changed === 0 ? t("term.git.clean") : g.changed === 1 ? t("term.git.changed1") : t("term.git.changedN", { n: g.changed }),
    g.upstream && g.ahead !== null && g.behind !== null ? t("term.git.ab", { ahead: g.ahead, behind: g.behind, upstream: g.upstream }) : t("term.git.noUpstream"),
  ].join("\n");
  return {
    name: middleTruncate(full),
    changed,
    ahead: g.ahead ? `↑${g.ahead}` : null,
    behind: g.behind ? `↓${g.behind}` : null,
    tip,
  };
}
