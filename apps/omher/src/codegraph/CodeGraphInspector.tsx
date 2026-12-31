// Right-hand "Understanding" inspector for the selected node in omher's Code Graph tab.
// Shows module breadcrumb, prose dependency summary, git co-change partners, reverse-import
// affected tests, imports/dependents, and draft-only chat actions (rule 96 & 133).
import { useState } from "react";
import type { CodeGraphNode } from "../lib/protocol";
import { t } from "../i18n";
import { languageLabel } from "./layoutCodeGraph";

function compactPath(path: string): string {
  const parts = path.split("/");
  if (parts.length <= 2 || path.length <= 32) return path;
  return `…/${parts.slice(-2).join("/")}`;
}

function baseName(path: string): string {
  return path.split("/").pop() ?? path;
}

export interface CodeGraphInspectorProps {
  node: CodeGraphNode | null;
  botLabel?: string;
  canDraft: boolean;
  traceActive: boolean;
  onSelectPath: (path: string) => void;
  onSelectGroup?: (group: string) => void;
  onAddToChat: (node: CodeGraphNode) => boolean;
  onAskAbout: (node: CodeGraphNode) => boolean;
  onToggleTrace: () => void;
  onOpenFile?: (path: string) => void;
  claimBoundary: string;
}

export function CodeGraphInspector({
  node,
  botLabel,
  canDraft,
  traceActive,
  onSelectPath,
  onSelectGroup,
  onAddToChat,
  onAskAbout,
  onToggleTrace,
  onOpenFile,
  claimBoundary,
}: CodeGraphInspectorProps) {
  const [feedback, setFeedback] = useState<string | null>(null);

  if (!node) {
    return (
      <aside className="cg-insp cg-insp-empty" data-testid="cg-inspector">
        <div className="cg-insp-hint">{t("cg.pickHint")}</div>
      </aside>
    );
  }

  const flash = (msg: string) => {
    setFeedback(msg);
    window.setTimeout(() => setFeedback((cur) => (cur === msg ? null : cur)), 1800);
  };

  const askLabel = botLabel ? t("cg.askBot", { bot: botLabel }) : t("cg.askAbout");
  const langLabel = languageLabel(node.kind);
  const topCo = node.cochange[0] ?? null;

  const summaryMain =
    node.lines > 0
      ? t("cg.summaryProse", {
          lang: langLabel,
          lines: node.lines.toLocaleString(),
          imp: node.imports_count,
          by: node.imported_by_count,
          sym: node.symbol_count,
        })
      : t("cg.summaryProseNoLines", {
          lang: langLabel,
          imp: node.imports_count,
          by: node.imported_by_count,
          sym: node.symbol_count,
        });

  return (
    <aside className="cg-insp" data-testid="cg-inspector" aria-label={t("cg.understanding")}>
      <div className="cg-insp-head">
        <span className="cg-insp-kicker">{t("cg.understanding")}</span>
        <div className="cg-insp-badges">
          <span className="cg-pill">{langLabel}</span>
          {node.changed && <span className="cg-pill warn">{t("cg.changedBadge")}</span>}
          {node.is_test && <span className="cg-pill ok">{t("cg.testBadge")}</span>}
          {node.entrypoint_tags
            .filter((tag) => tag !== "test")
            .slice(0, 1)
            .map((tag) => (
              <span key={tag} className="cg-pill accent">{tag}</span>
            ))}
        </div>
      </div>

      <div className="cg-insp-title-block">
        {onSelectGroup ? (
          <button
            type="button"
            className="cg-insp-crumb"
            onClick={() => onSelectGroup(node.group)}
            title={t("cg.filterByGroup", { group: node.group })}
          >
            {node.group}
          </button>
        ) : (
          <div className="cg-insp-crumb static">{node.group}</div>
        )}
        <h3 className="cg-insp-name" data-testid="cg-insp-name">{node.name}</h3>
        <div className="cg-insp-path" title={node.path}>{node.path}</div>
        <p className="cg-insp-summary">
          {summaryMain}
          {topCo && (
            <>
              {" "}
              <span className="cg-insp-summary-co">
                {t("cg.summaryCochange", { name: baseName(topCo.path), count: topCo.count })}
              </span>
            </>
          )}
        </p>
      </div>

      {/* Deliberate 2-tier action bar — draft-only (never auto-sends, rule 96 & 133) */}
      <div className="cg-actions" data-testid="cg-actions">
        {canDraft && (
          <div className="cg-actions-row primary-row">
            <button
              type="button"
              className="cg-btn primary"
              data-testid="cg-add-to-chat"
              onClick={() => {
                if (onAddToChat(node)) flash(t("cg.addedToDraft"));
              }}
            >
              {t("cg.addToChat")}
            </button>
            <button
              type="button"
              className="cg-btn"
              data-testid="cg-ask-about"
              onClick={() => {
                if (onAskAbout(node)) flash(t("cg.draftReady"));
              }}
            >
              {askLabel}
            </button>
          </div>
        )}
        <div className="cg-actions-row utility-row">
          <button
            type="button"
            className={`cg-btn subtle${traceActive ? " active" : ""}`}
            aria-pressed={traceActive}
            data-testid="cg-trace-impact"
            onClick={onToggleTrace}
          >
            {traceActive ? t("cg.traceClear") : t("cg.traceImpact")}
          </button>
          {onOpenFile && (
            <button
              type="button"
              className="cg-btn subtle"
              data-testid="cg-open-file"
              onClick={() => onOpenFile(node.path)}
            >
              {t("cg.openFile")}
            </button>
          )}
        </div>
      </div>

      {feedback && (
        <div className="cg-feedback" role="status" data-testid="cg-feedback">
          {feedback}
        </div>
      )}

      <div className="cg-insp-scroll">
        {/* Git co-change coupling */}
        {node.cochange.length > 0 && (
          <section className="cg-sec" data-testid="cg-sec-cochange">
            <div className="cg-sec-h">
              <span>{t("cg.cochangeTitle")}</span>
              <span className="cg-sec-n">{node.cochange.length}</span>
            </div>
            <ul className="cg-list">
              {node.cochange.map((co) => {
                const untouched = node.changed && !co.changed;
                return (
                  <li key={co.path}>
                    <button type="button" className="cg-link-row" onClick={() => onSelectPath(co.path)}>
                      <span className="cg-dir-mark co" aria-hidden="true">⇄</span>
                      <span className="cg-link-path" title={co.path}>{baseName(co.path)}</span>
                      <span className="cg-link-meta">
                        {co.count}× · {Math.round(co.ratio * 100)}%
                      </span>
                      {untouched && <span className="cg-pill warn sm">{t("cg.untouched")}</span>}
                    </button>
                  </li>
                );
              })}
            </ul>
          </section>
        )}

        {/* Affected tests (reverse-import closure) */}
        {node.affected_tests.length > 0 && (
          <section className="cg-sec" data-testid="cg-sec-tests">
            <div className="cg-sec-h">
              <span>{t("cg.testsTitle")}</span>
              <span className="cg-sec-n">{node.affected_tests.length}</span>
            </div>
            <ul className="cg-list">
              {node.affected_tests.map((test) => (
                <li key={test.path}>
                  <button type="button" className="cg-link-row" onClick={() => onSelectPath(test.path)}>
                    <span className="cg-dir-mark ok" aria-hidden="true">✓</span>
                    <span className="cg-link-path" title={test.path}>{compactPath(test.path)}</span>
                    <span className="cg-link-meta">d={test.distance}</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}

        {/* Direct internal imports */}
        <section className="cg-sec" data-testid="cg-sec-imports">
          <div className="cg-sec-h">
            <span>{t("cg.importsTitle")}</span>
            <span className="cg-sec-n">{node.imports_count}</span>
          </div>
          {node.imports.length === 0 ? (
            <div className="cg-none">{t("cg.none")}</div>
          ) : (
            <ul className="cg-list">
              {node.imports.map((imp) => (
                <li key={imp}>
                  <button type="button" className="cg-link-row" onClick={() => onSelectPath(imp)}>
                    <span className="cg-dir-mark out" aria-hidden="true">→</span>
                    <span className="cg-link-path" title={imp}>{compactPath(imp)}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>

        {/* Direct internal importers */}
        <section className="cg-sec" data-testid="cg-sec-imported-by">
          <div className="cg-sec-h">
            <span>{t("cg.importedByTitle")}</span>
            <span className="cg-sec-n">{node.imported_by_count}</span>
          </div>
          {node.imported_by.length === 0 ? (
            <div className="cg-none">{t("cg.none")}</div>
          ) : (
            <ul className="cg-list">
              {node.imported_by.map((imp) => (
                <li key={imp}>
                  <button type="button" className="cg-link-row" onClick={() => onSelectPath(imp)}>
                    <span className="cg-dir-mark in" aria-hidden="true">←</span>
                    <span className="cg-link-path" title={imp}>{compactPath(imp)}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>

        {/* Defined symbols */}
        {node.symbols.length > 0 && (
          <section className="cg-sec" data-testid="cg-sec-symbols">
            <div className="cg-sec-h">
              <span>{t("cg.symbolsTitle")}</span>
              <span className="cg-sec-n">{node.symbol_count}</span>
            </div>
            <div className="cg-syms">
              {node.symbols.map((sym) => (
                <span key={sym} className="cg-sym">{sym}</span>
              ))}
            </div>
          </section>
        )}

        <div className="cg-boundary" title={claimBoundary}>
          {t("cg.boundaryNote")}
        </div>
      </div>
    </aside>
  );
}
