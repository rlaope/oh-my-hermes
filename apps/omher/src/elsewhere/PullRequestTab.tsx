// Read-only Pull Request inspection panel: PR summary, CI checks, failure logs, and review threads.
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { phonePage, useServerMode } from "../app/remote";
import { panelDraftKey, panelTarget, type PanelSelection } from "../files/panelTarget";
import { appendQuoteToDraft } from "../files/utils";
import { t, type Key } from "../i18n";
import { openExternal } from "../lib/openExternal";
import type { OpParams, PrDetail, PrTarget, PrThreadItem } from "../lib/protocol";
import { getStore, useBridgeOpen } from "../state/store";
import { Spinner } from "../ui";
import "./diffPr.css";

export interface PullRequestTabProps extends PanelSelection {
  path?: string | null;
}

type Workspace = OpParams<"panel.pr_view">;
type Review = { pr: PrDetail; target: PrTarget; threads: PrThreadItem[]; complete: boolean };

function reviewedTarget(pr: PrDetail): PrTarget | null {
  if (!pr.repo || !pr.number || !pr.headRefOid || !pr.baseRefName) return null;
  return {
    repo: pr.repo,
    number: pr.number,
    head_sha: pr.headRefOid,
    base_ref: pr.baseRefName,
    base_sha: pr.baseRefOid ?? "",
  };
}

function sameTarget(a: PrTarget, b?: PrTarget | null): boolean {
  return !!b && a.repo === b.repo && a.number === b.number && a.head_sha === b.head_sha && a.base_ref === b.base_ref;
}

async function readReview(workspace: Workspace): Promise<Review | Key> {
  const actions = getStore().actions;
  const [view, reviews] = await Promise.all([
    actions.panelPrView(workspace),
    actions.panelPrThreads(workspace).catch(() => null),
  ]);
  if (view.status === "no_gh") return "prp.noGh";
  if (view.status === "unauthenticated") return "prp.unauth";
  if (view.status === "none") return "prp.none";
  const pr = view.pr;
  if (view.status !== "ok" || !pr) return "prp.readFailed";
  const target = reviewedTarget(pr);
  if (!target) return "prp.readFailed";
  const matches = !!reviews && sameTarget(target, reviews.target) && Array.isArray(reviews.threads);
  return { pr, target, threads: matches ? reviews.threads : [], complete: matches && reviews.status === "ok" };
}

export function PullRequestTab(selection: PullRequestTabProps) {
  const mode = useServerMode();
  const current = panelTarget(selection);
  if (!current || current.remote || (mode.mode === "remote" && !phonePage())) {
    return (
      <div className="pr-root" data-testid="panel-pr">
        <div className="pr-notice">{t("prp.noWorkspace")}</div>
      </div>
    );
  }
  const scope = JSON.stringify([current.key, selection.path]);
  return <WorkspaceReview key={scope} selection={selection} identity={current.key} />;
}

function WorkspaceReview({ selection, identity }: { selection: PullRequestTabProps; identity: string }) {
  const bridgeOpen = useBridgeOpen();
  const { cwd, bot, path } = selection;
  const workspace = useMemo(
    () => ({ ...(cwd ? { cwd } : { bot: bot?.name }), ...(path ? { path } : {}) }),
    [cwd, bot?.name, path],
  );
  const [revision, setRevision] = useState(0);
  const [review, setReview] = useState<Review | Key | null>(null);

  useEffect(() => {
    if (!bridgeOpen) {
      setReview(null);
      return;
    }
    let current = true;
    setReview(null);
    void readReview(workspace).then(
      (result) => {
        if (current) setReview(result);
      },
      () => {
        if (current) setReview("prp.readFailed");
      },
    );
    return () => {
      current = false;
    };
  }, [bridgeOpen, revision, workspace]);

  function refresh() {
    setReview(null);
    setRevision((n) => n + 1);
  }

  function isCurrent() {
    const live = panelTarget(selection);
    const { conn, ui } = getStore().getState();
    return live?.key === identity && !live.remote && ui.panelOpen && ui.panelTab === "pr" && conn === "open";
  }

  return (
    <div className="pr-root" data-testid="panel-pr">
      <div className="pr-head">
        <div className="pr-sec-title">{t("prp.title")}</div>
        <button type="button" className="pr-btn" disabled={!bridgeOpen} onClick={refresh} data-testid="pr-refresh">
          {t("prp.refresh")}
        </button>
      </div>
      {!bridgeOpen ? (
        <div className="pr-notice" role="status">{t("prp.offline")}</div>
      ) : !review ? (
        <Spinner size={14} label={t("pn.loading")} />
      ) : typeof review === "string" ? (
        <div className="pr-notice" role="status" data-testid="pr-empty">{t(review)}</div>
      ) : (
        <ReviewBody key={revision} review={review} selection={selection} isCurrent={isCurrent} />
      )}
    </div>
  );
}

function ReviewBody({
  review,
  selection,
  isCurrent,
}: {
  review: Review;
  selection: PullRequestTabProps;
  isCurrent: () => boolean;
}) {
  const { pr, target, threads, complete } = review;
  const [notice, setNotice] = useState<{ source: PrThreadItem | "log"; message: Key } | null>(null);
  const feedback = useRef<HTMLDivElement>(null);
  const [openRun, setOpenRun] = useState<number | null>(null);
  const state = pr.state === "MERGED" ? "merged" : pr.state === "CLOSED" ? "closed" : pr.isDraft ? "draft" : "open";

  useLayoutEffect(() => {
    feedback.current?.scrollIntoView({ block: "nearest" });
  }, [notice]);

  function quoteAction(source: PrThreadItem | "log", snippet: string) {
    const log = source === "log";
    function addToDraft() {
      const destination = isCurrent() && panelDraftKey(selection);
      const added = destination && appendQuoteToDraft(destination, snippet) !== null;
      const success = log ? "prp.logInserted" : "prp.threadInserted";
      setNotice({ source, message: added ? success : "prp.noDraft" });
    }
    return (
      <>
        <button
          type="button"
          className={log ? "pr-btn primary" : "pr-btn"}
          onClick={addToDraft}
          data-testid={log ? "pr-add-log-draft" : "pr-add-thread-draft"}
        >
          {t(log ? "prp.addLogDraft" : "prp.addThreadDraft")}
        </button>
        {notice?.source === source && (
          <div
            className={`pr-notice ${notice.message === "prp.noDraft" ? "bad" : "ok"}`}
            role="status"
            data-testid="pr-notice"
            ref={feedback}
          >
            {t(notice.message)}
          </div>
        )}
      </>
    );
  }

  return (
    <>
      <div className="pr-sec" data-testid="pr-summary">
        <div className="mono">{pr.repo}</div>
        <h3 className="pr-title" data-testid="pr-title">#{pr.number} {pr.title}</h3>
        <div className="pr-meta">
          <span className={`pr-state ${state}`} data-testid="pr-state">{t(`prp.${state}`)}</span>
          <span className="mono"><bdi>{pr.headRefName}</bdi> → <bdi>{pr.baseRefName}</bdi></span>
          <span className="mono">{pr.headRefOid.slice(0, 7)}</span>
          <button type="button" className="pr-btn" onClick={() => void openExternal(pr.url)}>{t("prp.openGithub")}</button>
        </div>
      </div>

      <div className="pr-sec" data-testid="pr-checks">
        <div className="pr-sec-title">{t("prp.checks", { n: pr.statusCheckRollup.length })}</div>
        {pr.statusCheckRollup.length === 0 && <div className="pr-notice">{t("prp.noChecks")}</div>}
        {pr.statusCheckRollup.map((check, idx) => {
          const run = check.run_id;
          return (
            <div key={`${check.name}-${idx}`} className="pr-check-row" data-testid="pr-check-item">
              <div className="pr-check-top">
                <span className="pr-check-name">{check.name}</span>
                <span className={`pr-badge ${check.bucket}`}>{check.conclusion || check.status}</span>
                {check.bucket === "fail" && run !== null && (
                  <button
                    type="button"
                    className="pr-btn"
                    aria-expanded={openRun === idx}
                    onClick={() => {
                      setNotice(null);
                      setOpenRun(openRun === idx ? null : idx);
                    }}
                    data-testid="pr-check-log-btn"
                  >
                    {openRun === idx ? t("prp.hideLog") : t("prp.showLog")}
                  </button>
                )}
              </div>
              {openRun === idx && run !== null && (
                <CheckLog
                  selection={selection}
                  run={run}
                  repo={target.repo}
                  renderQuote={(log) => {
                    const snippet = `CI failure log (${check.name}):\n\`\`\`\n${log.slice(0, 3000)}\n\`\`\``;
                    return quoteAction("log", snippet);
                  }}
                />
              )}
            </div>
          );
        })}
      </div>

      <div className="pr-sec" data-testid="pr-threads">
        {complete ? (
          <div className="pr-sec-title">{t("prp.threads", { n: threads.length })}</div>
        ) : (
          <div className="pr-notice bad" role="alert">{t("prp.reviewUnavailable")}</div>
        )}
        {complete && threads.length === 0 && <div className="pr-notice">{t("prp.noThreads")}</div>}
        {threads.map((item) => (
          <div key={item.id} className="pr-thread-card" data-testid="pr-thread-item">
            <div className="pr-thread-meta">
              <strong>@{item.author}</strong>
              {item.path && <span className="mono">{item.path}{item.line ? `:${item.line}` : ""}</span>}
            </div>
            <p className="pr-thread-body">{item.body}</p>
            <div>{quoteAction(item, threadQuote(item))}</div>
          </div>
        ))}
      </div>
    </>
  );
}

function threadQuote(item: PrThreadItem) {
  const loc = item.path ? ` (${item.path}${item.line ? `:${item.line}` : ""})` : "";
  return `PR review from @${item.author}${loc}:\n> ${item.body}`;
}

function CheckLog({
  selection,
  repo,
  run,
  renderQuote,
}: {
  selection: PullRequestTabProps;
  repo: string;
  run: number;
  renderQuote: (log: string) => ReactNode;
}) {
  const { bot, cwd, path } = selection;
  const [log, setLog] = useState<{ text: string; truncated: boolean } | null>(null);
  useEffect(() => {
    let current = true;
    void getStore()
      .actions.panelPrCheckLog({
        ...(cwd ? { cwd } : { bot: bot?.name }),
        ...(path ? { path } : {}),
        repo,
        run_id: run,
      })
      .then(
        (result) => {
          if (current) {
            setLog({
              text: result?.run_id === run && typeof result.log === "string" ? result.log : "",
              truncated: !!result?.truncated,
            });
          }
        },
        () => {
          if (current) setLog({ text: "", truncated: false });
        },
      );
    return () => {
      current = false;
    };
  }, [bot?.name, cwd, path, repo, run]);
  return (
    <div data-testid="pr-check-log-panel">
      {!log ? (
        <Spinner label={t("pn.loading")} />
      ) : !log.text ? (
        <div className="pr-notice bad" role="alert">{t("prp.logFailed")}</div>
      ) : (
        <>
          <pre className="pr-log-box" data-testid="pr-check-log-text">{log.text}</pre>
          {(log.truncated || log.text.length > 3000) && <div className="pr-notice">{t("prp.excerpt")}</div>}
          {renderQuote(log.text)}
        </>
      )}
    </div>
  );
}
