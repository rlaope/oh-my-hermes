// Optional 36px Hyprland-style Workspace Rail (`1..9`) for top-level Spaces,
// plus `useSpaceJump()` so ⌘⌥1..9 / Ctrl+Alt+1..9 works even while the rail is hidden.
import { useEffect, useMemo } from "react";
import { getStore, useStore } from "../state/store";
import { PlusIcon } from "../ui";
import { getSessions, useSessions } from "../sessions/sessions";
import { folderName, isTerminalRec, type SessionRec } from "../sessions/agents";
import { isRemote } from "../sessions/rterm";
import {
  addedFolders,
  firstGrapheme,
  folderGroups,
  getFolderPrefs,
  groupSpaces,
  orderFolders,
  pathKey,
  revealFolder,
  spaceBadge,
  useFolderPrefs,
  withAdded,
  type FolderPrefs,
  type SpaceGroup,
} from "../sessions/folders";
import { addTermFolder, openNewSessionMenu } from "../sessions/SessionsSection";
import { usePendingRequests } from "../sessions/termShare";
import { useTermAsks } from "../sessions/termAsks";
import { agentStateOf, needsYou, useAgentStatesVersion } from "../sessions/agentState";
import { useAnyFlowing } from "../sessions/termActivity";
import { lastSessionForSpace, recentMru } from "../app/mru";
import { isMac } from "../app/shortcuts";
import { t } from "../i18n";

const MAX_SPACES = 9;

function computeAllSpaces(
  ss: ReturnType<ReturnType<typeof getSessions>["getState"]>,
  prefs: FolderPrefs,
): SpaceGroup<SessionRec>[] {
  const localTerms = ss.list.filter((r) => isTerminalRec(ss.agents, r) && !isRemote(r));
  const groups = orderFolders(withAdded(folderGroups(localTerms), addedFolders(prefs)), prefs.order);
  return groupSpaces(groups);
}

/** Jump to the top-level Space whose cwd matches `cwd` (no MAX_SPACES cap):
 *  opens the most recent live session across the Space + its nested worktrees,
 *  else its first session (including worktrees),
 *  else opens the New Session menu pre-targeted to that Space's folder. */
export function jumpToSpaceCwd(cwd: string): boolean {
  const targetKey = pathKey(cwd);
  if (!targetKey) return false;
  const ss = getSessions().getState();
  const space = computeAllSpaces(ss, getFolderPrefs()).find((g) => pathKey(g.cwd) === targetKey);
  if (!space) return false;

  revealFolder(space.cwd);
  const aliveById = new Map(ss.list.map((r) => [r.id, r]));
  const dirs = [space.cwd, ...space.worktrees.map((wt) => wt.cwd)];
  const spaceKeys = new Set(dirs.map(pathKey).filter(Boolean));

  // Prefer the newest live session in global MRU across this Space and its worktrees.
  for (const entry of recentMru()) {
    if (entry.kind !== "session") continue;
    const rec = aliveById.get(entry.session);
    if (!rec || isRemote(rec)) continue;
    if (spaceKeys.has(pathKey(rec.cwd)) || (entry.cwd ? spaceKeys.has(pathKey(entry.cwd)) : false)) {
      revealFolder(rec.cwd);
      getStore().actions.openSession(rec.id);
      return true;
    }
  }

  // Fallback to per-folder lastSessionForSpace across the Space + its worktrees (beyond MRU cap).
  for (const dir of dirs) {
    const lastId = lastSessionForSpace(dir);
    if (lastId && aliveById.has(lastId)) {
      const rec = aliveById.get(lastId)!;
      revealFolder(rec.cwd);
      getStore().actions.openSession(lastId);
      return true;
    }
  }

  const allRows = [...space.rows, ...space.worktrees.flatMap((wt) => wt.rows)];
  const first = allRows[0];
  if (first) {
    revealFolder(first.cwd);
    getStore().actions.openSession(first.id);
    return true;
  }

  openNewSessionMenu(space.cwd);
  return true;
}

/** Jump to ordered Space at 0-based index `index` (0..8) by delegating to `jumpToSpaceCwd`. */
export function jumpToSpace(index: number): void {
  if (!Number.isInteger(index) || index < 0 || index >= MAX_SPACES) return;
  const ss = getSessions().getState();
  const space = computeAllSpaces(ss, getFolderPrefs())[index];
  if (!space) return;
  jumpToSpaceCwd(space.cwd);
}

/** Listens for `window` `"omher:space-jump"` (`CustomEvent<number>`, 0-based index)
 *  so ⌘⌥1..9 / Ctrl+Alt+1..9 works whether or not the Space Rail UI is visible. */
export function useSpaceJump(): void {
  useEffect(() => {
    const onJump = (e: Event) => {
      const idx = (e as CustomEvent<number>).detail;
      if (typeof idx === "number") jumpToSpace(idx);
    };
    window.addEventListener("omher:space-jump", onJump);
    return () => window.removeEventListener("omher:space-jump", onJump);
  }, []);
}

const shortcutPrefix = () => (isMac() ? "⌘⌥" : `${String.fromCharCode(67, 116, 114, 108)}+${String.fromCharCode(65, 108, 116)}+`);

function SpaceRailItem({
  space,
  index,
  active,
  pendingIds,
  termAskIds,
}: {
  space: SpaceGroup<SessionRec>;
  index: number;
  active: boolean;
  pendingIds: ReadonlySet<string>;
  termAskIds: ReadonlySet<string>;
}) {
  const allRows = useMemo(
    () => [...space.rows, ...space.worktrees.flatMap((wt) => wt.rows)],
    [space.rows, space.worktrees],
  );
  const liveIds = useMemo(
    () => allRows.filter((r) => r.status === "running" || r.status === "starting").map((r) => r.id),
    [allRows],
  );
  const flowing = useAnyFlowing(liveIds);
  const needs = allRows.some(
    (r) =>
      pendingIds.has(r.id) ||
      termAskIds.has(r.id) ||
      ((r.status === "running" || r.status === "starting") && needsYou(agentStateOf(r.id))),
  );
  const busy =
    !needs &&
    (flowing ||
      allRows.some(
        (r) => (r.status === "running" || r.status === "starting") && agentStateOf(r.id)?.state === "working",
      ));

  const badge = spaceBadge(space.cwd);
  const hint = t("space.jumpHint", { name: folderName(space.cwd), key: `${shortcutPrefix()}${index + 1}` });

  return (
    <button
      type="button"
      className={`sr-item${active ? " active" : ""}`}
      data-testid={`space-rail-item-${index + 1}`}
      data-cwd={space.cwd}
      aria-current={active ? "page" : undefined}
      aria-label={hint}
      title={hint}
      onClick={() => jumpToSpace(index)}
    >
      <span className="sr-badge" data-tone={badge.tone} aria-hidden="true">
        {firstGrapheme(badge.initials)}
      </span>
      <span className="sr-num" aria-hidden="true">
        {index + 1}
      </span>
      {needs ? (
        <span className="sr-dot needs" aria-hidden="true" />
      ) : busy ? (
        <span className="sr-dot busy" aria-hidden="true" />
      ) : liveIds.length > 1 ? (
        <span className="sr-count" aria-hidden="true">
          {liveIds.length > 9 ? "9+" : liveIds.length}
        </span>
      ) : null}
    </button>
  );
}

export function SpaceRail() {
  const s = useStore();
  const ss = useSessions();
  const folders = useFolderPrefs();
  const pending = usePendingRequests();
  const tAsks = useTermAsks();
  useAgentStatesVersion();

  const spaces = useMemo(() => computeAllSpaces(ss, folders).slice(0, MAX_SPACES), [ss, folders]);
  const pendingIds = useMemo(() => new Set(pending.map((p) => p.sessionId)), [pending]);
  const termAskIds = useMemo(() => new Set(tAsks.map((a) => a.session)), [tAsks]);

  const currentId = s.ui.view === "session" ? s.ui.session : null;
  const currentRec = currentId ? ss.list.find((r) => r.id === currentId) : undefined;
  const currentCwdKey = currentRec && !isRemote(currentRec) ? pathKey(currentRec.cwd) : null;

  return (
    <nav className="space-rail" data-testid="space-rail" aria-label={t("space.railLabel")}>
      <div className="sr-list">
        {spaces.map((space, i) => {
          const active =
            currentCwdKey !== null &&
            (pathKey(space.cwd) === currentCwdKey ||
              space.worktrees.some((wt) => pathKey(wt.cwd) === currentCwdKey));
          return (
            <SpaceRailItem
              key={space.cwd}
              space={space}
              index={i}
              active={active}
              pendingIds={pendingIds}
              termAskIds={termAskIds}
            />
          );
        })}
      </div>
      <button
        type="button"
        className="sr-add"
        aria-label={t("term.newFolder")}
        title={t("term.newFolder")}
        onClick={() => void addTermFolder()}
        data-testid="space-rail-add"
      >
        <PlusIcon size={14} />
      </button>
    </nav>
  );
}
