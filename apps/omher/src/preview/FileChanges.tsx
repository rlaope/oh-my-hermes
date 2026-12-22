import { useEffect, useMemo, useState } from "react";
import { parseDiff } from "../elsewhere/diffHunks";
import { loadTrees } from "../elsewhere/trees";
import { t } from "../i18n";
import type { Worktree, WorktreeDiff } from "../lib/protocol";
import { getStore } from "../state/store";
import "../elsewhere/panel.css";
import "./fileChanges.css";

// Compare the canonical path returned by media.read against this bot's worktrees.
// Git uses slash-separated patch paths even on Windows. Keep the bridge's root untouched for panel.diff.
function gitPath(path: string) {
  return /^(?:[A-Za-z]:[\\/]|\\\\)/.test(path) ? path.replaceAll("\\", "/") : path;
}

export function enclosingTree(file: string, trees: Pick<Worktree, "path">[]) {
  const path = gitPath(file);
  if (!/^(?:\/|[A-Za-z]:\/)/.test(path) || path.split("/").some((p) => p === "." || p === "..")) return null;
  let match: { root: string; relative: string } | null = null;
  let longest = 0;
  for (const tree of trees) {
    if (!tree.path) continue;
    const prefix = gitPath(tree.path).replace(/\/$/, "") + "/";
    if (prefix.length > longest && path.length > prefix.length && path.startsWith(prefix)) {
      longest = prefix.length;
      match = { root: tree.path, relative: path.slice(prefix.length) };
    }
  }
  return match;
}

type Change = { relative: string; diff: WorktreeDiff };

export async function loadFileChanges(bot: string, path: string, fresh = false): Promise<Change | null> {
  const tree = enclosingTree(path, (await loadTrees(bot, fresh)).worktrees);
  if (!tree) return null;
  const diff = await getStore().actions.panelDiff(bot, tree.root);
  if (diff.path !== tree.root || (diff.scope !== "last commit" && diff.scope !== "uncommitted")) throw new Error("Unexpected diff target");
  return { relative: tree.relative, diff };
}

// Keep only hunks with matching lines. A commit subject, binary data and adjacent files never appear here.
function fileLines(patch: string, relative: string) {
  const lines = patch.split("\n");
  const result: { cls: string; text: string }[] = [];
  let header = "";
  // With core.quotepath=off Git still quotes literal backslashes, quotes and control characters.
  const quoted = JSON.stringify(relative).slice(1, -1);
  for (const [i, row] of parseDiff(patch).entries()) {
    if (row.kind === "file") header = "";
    if (row.kind === "hunk") header = lines[i];
    if (row.kind !== "line" || row.path.replace(/\t$/, "") !== quoted) continue;
    if (header) result.push({ cls: "h", text: header });
    header = "";
    result.push({ cls: row.sign === "+" ? "a" : row.sign === "-" ? "d" : "", text: lines[i] });
  }
  return result;
}

export function FilePatch({ relative, diff }: Change) {
  const file = diff.files.find((f) => f.path === relative || (f.untracked && f.path.endsWith("/") && relative.startsWith(f.path)));
  const lines = useMemo(() => file && !file.untracked ? fileLines(diff.patch, relative) : [], [file, diff.patch, relative]);
  return (
    <section className="file-changes" data-testid="file-changes">
      <div className="file-changes-scope">{t(diff.scope === "last commit" ? "pn.lastCommit" : "pn.uncommitted")}</div>
      {file?.untracked ? (
        <div className="pn-empty">{t("pn.untracked")}</div>
      ) : lines.length && file ? (
        <div className="pn-diff">
          <div className="df-f">
            {relative}
            <span><i className="n-add">+{file.add}</i> <i className="n-del">−{file.del}</i></span>
          </div>
          {lines.map(({ cls, text }, i) => <div className={`df-l ${cls}`} key={i}>{text}</div>)}
        </div>
      ) : !diff.truncated && (
        <div className="pn-empty">{t(file ? "md.noTextDiff" : "pn.nothing")}</div>
      )}
      {diff.truncated && <div className="pn-empty">{t("pn.truncated")}</div>}
    </section>
  );
}

export function FileChanges({ bot, path }: { bot: string; path: string }) {
  // Do not show the previous file's patch for a frame while switching targets.
  return <FileChangesBody key={JSON.stringify([bot, path])} bot={bot} path={path} />;
}

function FileChangesBody({ bot, path }: { bot: string; path: string }) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<Change | null | "loading" | "error">("loading");
  useEffect(() => {
    let live = true;
    loadFileChanges(bot, path, attempt > 0).then(
      (data) => { if (live) setResult(data); },
      () => { if (live) setResult("error"); },
    );
    return () => { live = false; };
  }, [bot, path, attempt]);
  if (result === "loading") return <div className="pn-empty" role="status">{t("pn.loading")}</div>;
  if (result === "error") {
    const retry = () => {
      setResult("loading");
      setAttempt(attempt + 1);
    };
    return (
      <div className="pn-empty bad" role="status">
        {t("md.diffFailed")} <button className="media-retry" type="button" onClick={retry}>{t("md.retry")}</button>
      </div>
    );
  }
  if (!result) return <div className="pn-empty">{t("md.outsideTree")}</div>;
  return <FilePatch {...result} />;
}
