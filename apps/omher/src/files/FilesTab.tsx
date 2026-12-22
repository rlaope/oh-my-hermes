import { useEffect, useMemo, useState, useSyncExternalStore } from "react";
import type { WorkspaceFileEntry } from "../lib/protocol";
import { useServerMode } from "../app/remote";
import { getStore, useBridgeOpen } from "../state/store";
import { t } from "../i18n";
import { FileViewer, fileError } from "./FileViewer";
import { panelTarget, type PanelSelection } from "./panelTarget";
import {
  fileSelection,
  formatBytes,
  getRecentClosed,
  onFileSelection,
  pushRecentClosed,
  setRememberedFile,
  type LineRange,
} from "./utils";
import "./files.css";

export interface FilesTabProps extends PanelSelection {
  initialFile?: string | null;
  initialRange?: LineRange | null;
}

export function FilesTab(props: FilesTabProps) {
  useServerMode();
  const panel = panelTarget(props);
  if (!panel || (panel.remote && props.sessionId)) {
    return (
      <div className="wf-root" data-testid="panel-files">
        <div className="wf-empty">{panel?.remote ? t("files.remoteTerminal") : t("files.noWorkspace")}</div>
      </div>
    );
  }
  return <WorkspaceFiles key={panel.key} owner={panel.key} selection={props} />;
}

interface Listing {
  root: string;
  entries: WorkspaceFileEntry[];
  truncated: boolean;
}

interface WorkspaceProps {
  owner: string;
  selection: FilesTabProps;
}

function WorkspaceFiles({ owner, selection }: WorkspaceProps) {
  const { bot, cwd, initialFile, initialRange } = selection;
  const online = useBridgeOpen();
  const target = useMemo(() => (cwd ? { cwd } : { bot: bot?.name }), [bot?.name, cwd]);
  const fileTarget = (root?: string) => (bot && !bot.host && root ? { ...target, cwd: root } : target);
  const openFile = useSyncExternalStore(onFileSelection, () => fileSelection(owner));
  const [dirPath, setDirPath] = useState("");
  const [includeHidden, setIncludeHidden] = useState(false);
  const [query, setQuery] = useState("");
  const [listing, setListing] = useState<Listing | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const q = query.trim();

  useEffect(() => {
    if (initialFile) setRememberedFile(owner, initialFile, cwd);
  }, [owner, initialFile, cwd]);

  useEffect(() => {
    setErr(null);
    setListing(null);
    if (!online || openFile) return;
    let live = true;
    const load = async () => {
      const { filesSearch, filesTree } = getStore().actions;
      try {
        const res = q
          ? await filesSearch({ ...target, query: q, limit: 40 })
          : await filesTree({ ...target, path: dirPath, include_hidden: includeHidden });
        if (live) setListing(res);
      } catch (e) {
        if (live) setErr(fileError(e));
      }
    };
    const timer = q ? setTimeout(load, 150) : undefined;
    if (!q) void load();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [online, openFile, q, dirPath, includeHidden, target, retry, owner]);

  if (openFile) {
    const { path, root } = openFile;
    return (
      <FileViewer
        key={JSON.stringify([root, path])}
        owner={owner}
        selection={selection}
        target={fileTarget(root)}
        path={path}
        initialRange={initialFile === path ? initialRange : null}
        onBack={() => {
          if (fileSelection(owner) !== openFile) return;
          pushRecentClosed(JSON.stringify([owner, root]), path);
          setRememberedFile(owner, null);
        }}
      />
    );
  }

  const crumbs = dirPath ? dirPath.split("/") : [];
  const shown = listing?.entries ?? [];
  const recent = listing ? getRecentClosed(JSON.stringify([owner, listing.root])) : [];
  const loading = !listing && !err;
  const selectFile = (path: string) => {
    if (listing && panelTarget(selection)?.key === owner) setRememberedFile(owner, path, listing.root);
  };

  return (
    <div className="wf-root" data-testid="panel-files">
      <div className="wf-search-row">
        <input
          type="search"
          className="wf-search-input"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={t("files.searchPh")}
          aria-label={t("files.searchAria")}
          data-testid="files-search-input"
        />
        <button
          type="button"
          className={`wf-icon-btn${includeHidden ? " on" : ""}`}
          aria-pressed={includeHidden}
          onClick={() => setIncludeHidden((v) => !v)}
          data-testid="files-hidden-toggle"
        >
          {includeHidden ? t("files.hiddenHide") : t("files.hiddenShow")}
        </button>
      </div>

      {!query.trim() && (
        <div className="wf-crumbs" data-testid="files-breadcrumbs">
          {dirPath && (
            <button
              type="button"
              className="wf-icon-btn"
              onClick={() => setDirPath(crumbs.slice(0, -1).join("/"))}
              data-testid="files-back-btn"
            >
              {t("files.back")}
            </button>
          )}
          <button
            type="button"
            className={`wf-crumb${dirPath === "" ? " cur" : ""}`}
            onClick={() => setDirPath("")}
          >
            {t("files.root")}
          </button>
          {crumbs.map((seg, idx) => {
            const to = crumbs.slice(0, idx + 1).join("/");
            const isLast = idx === crumbs.length - 1;
            return (
              <span key={to}>
                <span className="wf-crumb-sep">/</span>
                <button
                  type="button"
                  className={`wf-crumb${isLast ? " cur" : ""}`}
                  onClick={() => setDirPath(to)}
                >
                  {seg}
                </button>
              </span>
            );
          })}
        </div>
      )}

      {recent.length > 0 && !query.trim() && (
        <div className="wf-recent" data-testid="files-recent">
          <span className="wf-recent-label">{t("files.recent")}</span>
          {recent.slice(0, 4).map((p) => {
            const name = p.split("/").pop() ?? p;
            return (
              <button
                key={p}
                type="button"
                className="wf-chip"
                title={t("files.reopen", { name })}
                onClick={() => selectFile(p)}
                data-testid={`files-recent-${name}`}
              >
                {name}
              </button>
            );
          })}
        </div>
      )}

      {loading && <div className="wf-note" role="status">{online ? t("files.loading") : t("files.disconnected")}</div>}
      {err && (
        <div className="wf-err" role="alert">
          {t("files.error", { error: err })}
          <button type="button" className="wf-icon-btn" onClick={() => setRetry((n) => n + 1)}>{t("files.retry")}</button>
        </div>
      )}

      {!loading && !err && shown.length === 0 && (
        <div className="wf-empty">{query.trim() ? t("files.noMatch") : t("files.empty")}</div>
      )}

      {!err && shown.length > 0 && (
        <ul className="wf-list" data-testid="files-entry-list">
          {shown.map((entry) => (
            <li key={entry.path}>
              <button
                type="button"
                className="wf-row"
                onClick={() => {
                  if (entry.kind === "dir") setDirPath(entry.path);
                  else if (entry.kind === "file") selectFile(entry.path);
                }}
                disabled={entry.kind === "symlink"}
                data-testid={`files-row-${entry.name}`}
                data-kind={entry.kind}
              >
                <span aria-hidden="true">
                  {entry.kind === "dir" ? (
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                      <path d="M3 6a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />
                    </svg>
                  ) : (
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                      <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
                      <path d="M14 3v5h5" />
                    </svg>
                  )}
                </span>
                <span className="wf-row-name">
                  {entry.name}
                  {q && entry.path !== entry.name && <span className="wf-row-sub">{entry.path}</span>}
                </span>
                {entry.git_status && (
                  <span className="wf-git" data-status={entry.git_status} data-testid={`files-git-${entry.name}`}>
                    {entry.git_status}
                  </span>
                )}
                {entry.kind === "file" && <span className="wf-row-size">{formatBytes(entry.size)}</span>}
              </button>
            </li>
          ))}
        </ul>
      )}
      {listing?.truncated && <div className="wf-note">{t("files.truncated")}</div>}
    </div>
  );
}
