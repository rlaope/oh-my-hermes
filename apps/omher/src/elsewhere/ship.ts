// The Diff tab's ship row (BOUNDARY rule 93): which of Commit, Push and Open PR make sense now, what the message field
// starts with, and the one result line each press leaves. Pure, so vitest covers it without the page; the writes
// themselves are the bridge's (`panel.commit`, `panel.push`, `panel.open_pr`), each on its own press.
import type { ShipState, WorktreeDiff } from "../lib/protocol";
import type { ThreadRow } from "../threads/types";

export const MESSAGE_MAX = 5000;
export const TITLE_MAX = 256;

export type ShipStep = "commit" | "push" | "pr";

export interface ShipView {
  commit: boolean;
  push: boolean;
  pr: boolean;
  /** Why Push is off when there are commits it could send (the bridge's refusal, said before the press). */
  pushBlock: ShipState["block"];
}

/** Files a commit takes: the uncommitted ones the diff listed (tracked and new). The last-commit view has none. */
export function shipFiles(diff: WorktreeDiff | null): string[] {
  if (!diff || diff.scope !== "uncommitted") return [];
  return diff.files.map((f) => f.path);
}

/** What each button may do. Commit: changes, a message, a picked file. Push: a branch git may push, with commits the
 *  remote lacks (ahead, or no upstream yet), nothing left to commit first. Open PR: a github.com remote, pushed and
 *  in step with its upstream. Nothing while a press runs. */
export function shipView(st: ShipState | null, files: string[], picked: Set<string>, message: string, busy: boolean): ShipView {
  const off = { commit: false, push: false, pr: false, pushBlock: st?.block ?? null };
  if (!st || busy) return off;
  const chosen = files.filter((f) => picked.has(f)).length;
  const commit = chosen > 0 && message.trim().length > 0 && message.trim().length <= MESSAGE_MAX;
  const clean = files.length === 0 && st.changed === 0;
  const unpushed = st.upstream === null || (st.ahead ?? 0) > 0;
  const push = !st.block && clean && unpushed && st.commit !== null;
  const pr =
    !st.block &&
    !!st.github &&
    !!st.default &&
    st.upstream !== null &&
    (st.ahead ?? 0) === 0 &&
    (st.behind ?? 0) === 0 &&
    prTitle(message).length > 0;
  return { commit, push, pr, pushBlock: st.block };
}

/** The message field's first text: the title of the bot's newest thread working in this worktree, else the branch
 *  made readable (`fix/keepalive-retry` -> "Fix keepalive retry"). One line, capped. */
export function defaultMessage(threads: ThreadRow[] | undefined, worktree: string, branch: string | null): string {
  const norm = (p: string) =>
    p
      .replace(/\\/g, "/")
      .replace(/\/+$/, "")
      .replace(/^([A-Z]):(?=\/|$)/, (_, d: string) => `${d.toLowerCase()}:`);
  const inside = (cwd: string) => {
    if (!cwd || !worktree) return false;
    const a = norm(cwd);
    const b = norm(worktree);
    return a === b || a.startsWith(b + "/");
  };
  const mine = (threads ?? []).filter((t) => t.title.trim() && inside(t.cwd));
  mine.sort((x, y) => (y.last ?? y.started_at) - (x.last ?? x.started_at));
  const raw = mine[0]?.title ?? (branch ?? "").split("/").pop()?.replace(/[-_]+/g, " ") ?? "";
  const line = raw.replace(/\s+/g, " ").trim().slice(0, 200);
  return line ? line[0].toUpperCase() + line.slice(1) : "";
}

/** The PR title: the message's first line. */
export const prTitle = (message: string) => message.split("\n", 1)[0].trim().slice(0, TITLE_MAX);
/** The PR body: what follows the first line. */
export const prBody = (message: string) => message.split("\n").slice(1).join("\n").trim();

/** `↑2 ↓1` against the upstream, `new` when the branch has none yet, "" when in step. */
export function aheadBehind(st: ShipState): string {
  if (st.upstream === null) return st.branch ? "new" : "";
  const parts = [];
  if (st.ahead) parts.push(`↑${st.ahead}`);
  if (st.behind) parts.push(`↓${st.behind}`);
  return parts.join(" ");
}
