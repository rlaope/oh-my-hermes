// One worktree list per bot, shared by the Worktrees and Diff tabs and "Hand to <bot>" (src/handover/); Refresh (or
// 10 s) reads it again.
import type { Worktree } from "../lib/protocol";
import { getStore } from "../state/store";

const TREES_TTL = 10_000;
const trees = new Map<string, { at: number; p: Promise<{ worktrees: Worktree[] }> }>();

/** The folder the shell's worktree remove takes as the repository of `w`: the one the bridge names (`repoRoot`), unless
 *  this tab removed it since. Without it (an older bridge), another tree in `list` of a repository of that name: the
 *  shell finds the main tree from any of its trees, and refuses a tree another repository does not list. With no other
 *  tree, `w` itself, which is never removed: it may be the main one. */
export function removalRoot(w: Worktree, list: readonly Worktree[], removed: readonly string[] = []): string {
  if (w.repoRoot && !removed.includes(w.repoRoot)) return w.repoRoot;
  return list.find((x) => x.repo === w.repo && x.path !== w.path && !removed.includes(x.path))?.path ?? w.path;
}

export function loadTrees(bot: string, fresh = false): Promise<{ worktrees: Worktree[] }> {
  const hit = trees.get(bot);
  if (hit && !fresh && Date.now() - hit.at < TREES_TTL) return hit.p;
  const p = getStore().actions.panelWorktrees(bot);
  trees.set(bot, { at: Date.now(), p });
  p.catch(() => trees.get(bot)?.p === p && trees.delete(bot));
  return p;
}
