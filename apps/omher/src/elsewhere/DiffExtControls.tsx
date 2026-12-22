// Extended Diff UI helper components: mode switcher, commit picker, collapsible file TOC,
// syntax-highlighted code lines (refractor), and split-view table.
import { useEffect, useMemo, useState } from "react";
import { highlightNow, loadLang, type HlLang } from "../chat/parts/highlight";
import { t } from "../i18n";
import type { DiffExtMode, ExtendedDiffFile, GitLogCommit } from "../lib/protocol";
import { buildSplitRows, diffLangForPath, isFileViewed, toggleFileViewed, useViewedVersion } from "./diffExt";

export function SyntaxLine({ text, lang }: { text: string; lang: HlLang | null }) {
  const [, setTick] = useState(0);
  const tokens = lang ? highlightNow(text, lang) : null;
  useEffect(() => {
    if (!lang || tokens !== null) return;
    let live = true;
    loadLang(lang).then(
      () => live && setTick((x) => x + 1),
      () => {
        /* grammar unavailable; keep plain text */
      },
    );
    return () => {
      live = false;
    };
  }, [lang, tokens]);
  return <>{tokens ?? (text || " ")}</>;
}

export function DiffExtToolbar({
  mode,
  onMode,
  split,
  onToggleSplit,
  wrap,
  onToggleWrap,
  hideTests,
  onToggleHideTests,
  context,
  onExpandContext,
  baseInput,
  onBaseInput,
  onApplyBase,
  commits,
  selectedSha,
  onSelectCommit,
}: {
  mode: DiffExtMode;
  onMode: (m: DiffExtMode) => void;
  split: boolean;
  onToggleSplit: () => void;
  wrap: boolean;
  onToggleWrap: () => void;
  hideTests: boolean;
  onToggleHideTests: () => void;
  context: number;
  onExpandContext: () => void;
  baseInput: string;
  onBaseInput: (v: string) => void;
  onApplyBase: () => void;
  commits: GitLogCommit[];
  selectedSha: string;
  onSelectCommit: (sha: string) => void;
}) {
  const modes: { id: DiffExtMode; label: string }[] = [
    { id: "working", label: t("diff.modeWorking") },
    { id: "staged", label: t("diff.modeStaged") },
    { id: "commit", label: t("diff.modeCommit") },
    { id: "branch", label: t("diff.modeBranch") },
  ];

  return (
    <div className="dx-toolbar" data-testid="diff-ext-toolbar">
      <div className="dx-strip">
        <div className="dx-modes" role="tablist" aria-label={t("pn.diff")}>
          {modes.map((m) => (
            <button
              key={m.id}
              type="button"
              role="tab"
              aria-selected={mode === m.id}
              className={`dx-pill${mode === m.id ? " on" : ""}`}
              onClick={() => onMode(m.id)}
              data-testid={`diff-mode-${m.id}`}
            >
              {m.label}
            </button>
          ))}
        </div>

        <span className="dx-sep" aria-hidden="true" />

        <div className="dx-controls">
          <button
            type="button"
            className={`dx-pill${split ? " on" : ""}`}
            aria-pressed={split}
            onClick={onToggleSplit}
            data-testid="diff-view-toggle"
          >
            {split ? t("diff.viewSplit") : t("diff.viewUnified")}
          </button>
          <button
            type="button"
            className="dx-pill"
            onClick={onExpandContext}
            data-testid="diff-expand-ctx"
            title={`-U${context}`}
          >
            {t("diff.expandCtx")} ({context})
          </button>
          <button
            type="button"
            className={`dx-pill${wrap ? " on" : ""}`}
            aria-pressed={wrap}
            onClick={onToggleWrap}
            data-testid="diff-wrap-toggle"
          >
            {t("diff.wrapLines")}
          </button>
          <button
            type="button"
            className={`dx-pill${hideTests ? " on" : ""}`}
            aria-pressed={hideTests}
            onClick={onToggleHideTests}
            data-testid="diff-hide-tests"
          >
            {t("diff.hideTests")}
          </button>
        </div>
      </div>

      {mode === "branch" && (
        <div className="dx-base-row" data-testid="diff-branch-bar">
          <input
            type="text"
            className="dx-base-input"
            value={baseInput}
            onChange={(e) => onBaseInput(e.target.value)}
            placeholder={t("diff.basePlaceholder")}
            aria-label={t("diff.basePlaceholder")}
            data-testid="diff-base-input"
          />
          <button type="button" className="dx-pill on" onClick={onApplyBase} data-testid="diff-base-apply">
            {t("diff.applyBase")}
          </button>
        </div>
      )}

      {mode === "commit" && (
        <div className="dx-commits" data-testid="diff-commit-list">
          {commits.length === 0 ? (
            <div className="pn-empty">{t("diff.noCommits")}</div>
          ) : (
            commits.map((c) => (
              <button
                key={c.sha}
                type="button"
                className={`dx-commit-row${selectedSha === c.sha ? " on" : ""}`}
                onClick={() => onSelectCommit(c.sha)}
                data-testid="diff-commit-item"
                data-sha={c.sha}
              >
                <span className="dx-commit-top">
                  <span className="dx-commit-sha">{c.short_sha}</span>
                  <span className="dx-commit-subj">{c.subject}</span>
                </span>
                <span className="dx-commit-meta">
                  <span>{c.author}</span>
                  <span>
                    <i className="n-add">+{c.adds}</i> <i className="n-del">−{c.dels}</i>
                  </span>
                </span>
              </button>
            ))
          )}
        </div>
      )}
    </div>
  );
}

export function DiffFileToc({
  scopeKey,
  files,
  adds,
  dels,
  onJump,
}: {
  scopeKey: string;
  files: ExtendedDiffFile[];
  adds: number;
  dels: number;
  onJump: (path: string) => void;
}) {
  useViewedVersion();
  const [open, setOpen] = useState(false);
  if (files.length === 0) return null;
  return (
    <div className="dx-toc" data-testid="diff-file-toc">
      <button
        type="button"
        className="dx-toc-head"
        aria-label={`${t("diff.filesToc", { n: files.length })} · +${adds} −${dels}`}
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        data-testid="diff-toc-toggle"
      >
        <span className="dx-toc-summary">
          <span>{files.length === 1 ? t("pn.file1") : t("pn.files", { n: files.length })}</span>
          <span className="tf-stats">
            <i className="n-add">+{adds}</i>
            <i className="n-del">−{dels}</i>
          </span>
        </span>
        <span aria-hidden="true">{open ? "▴" : "▾"}</span>
      </button>
      {open && (
        <div className="dx-toc-list" data-testid="diff-toc-list">
          {files.map((f) => {
            const viewed = isFileViewed(scopeKey, f.path, f.content_digest);
            return (
              <button
                key={f.path}
                type="button"
                className={`dx-toc-item${viewed ? " viewed" : ""}`}
                onClick={() => {
                  setOpen(false);
                  onJump(f.path);
                }}
                data-testid="diff-toc-item"
                data-path={f.path}
              >
                <span className="tf-badge">{f.status || (f.is_untracked ? "?" : "M")}</span>
                <span className="dx-toc-path" title={f.path}>
                  {f.path}
                </span>
                <span className="tf-stats">
                  <i className="n-add">+{f.adds}</i>
                  <i className="n-del">−{f.dels}</i>
                </span>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function SplitFilePatch({ file, wrap }: { file: ExtendedDiffFile; wrap: boolean }) {
  const rows = useMemo(() => buildSplitRows(file.patch), [file.patch]);
  const lang = useMemo(() => diffLangForPath(file.path), [file.path]);
  if (file.binary) {
    return <div className="pn-empty">{t("diff.binaryFile")}</div>;
  }
  return (
    <div className={`dx-patch-wrap${wrap ? "" : " nowrap"}`} data-testid="diff-split-view">
      <table className="dx-split-table">
        <tbody>
          {rows.map((r, idx) => {
            if (r.kind === "hunk") {
              return (
                <tr key={idx} className="dx-split-hunk">
                  <td colSpan={4}>{r.hunkText}</td>
                </tr>
              );
            }
            if (r.kind === "other") {
              return (
                <tr key={idx}>
                  <td colSpan={4} className="code">
                    {r.otherText}
                  </td>
                </tr>
              );
            }
            const lCls = r.left?.sign === "-" ? "d" : "";
            const rCls = r.right?.sign === "+" ? "a" : "";
            return (
              <tr key={idx}>
                <td className={`num ${lCls}`}>{r.left?.line ?? ""}</td>
                <td className={`code ${lCls}`}>
                  {r.left ? <SyntaxLine text={r.left.text} lang={lang} /> : ""}
                </td>
                <td className={`num ${rCls}`}>{r.right?.line ?? ""}</td>
                <td className={`code ${rCls}`}>
                  {r.right ? <SyntaxLine text={r.right.text} lang={lang} /> : ""}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function FileViewedToggle({
  scopeKey,
  file,
}: {
  scopeKey: string;
  file: ExtendedDiffFile;
}) {
  useViewedVersion();
  const viewed = isFileViewed(scopeKey, file.path, file.content_digest);
  return (
    <button
      type="button"
      className={`dx-viewed-btn${viewed ? " on" : ""}`}
      aria-pressed={viewed}
      disabled={!file.content_digest}
      title={!file.content_digest ? t("diff.noDigest") : undefined}
      aria-label={!file.content_digest ? t("diff.noDigest") : undefined}
      onClick={() => toggleFileViewed(scopeKey, file.path, file.content_digest)}
      data-testid="diff-file-viewed"
      data-path={file.path}
    >
      {!file.content_digest ? t("diff.partial") : viewed ? t("diff.viewed") : t("diff.markViewed")}
    </button>
  );
}
