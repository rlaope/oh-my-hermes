import { useId, useState } from "react";
import { t, type Key } from "../../i18n";
import { parseFallbackSummary, type FallbackReason } from "./fallbackSummary";

const REASON_KEY: Record<FallbackReason, Key> = {
  rateLimit: "backup.reason.rateLimit",
  timeout: "backup.reason.timeout",
  overloaded: "backup.reason.overloaded",
  auth: "backup.reason.auth",
  unavailable: "backup.reason.unavailable",
};

/** Quiet one-line model fallback pill; clicking expands Hermes' full switch sentence without cluttering chat. */
export function FallbackNotice({ detail }: { detail: string }) {
  const [open, setOpen] = useState(false);
  const cardId = useId();
  const hasDetail = detail.trim().length > 0;
  const summary = parseFallbackSummary(detail);
  const title = t("backup.switched");
  const reasonLabel = summary.reason ? t(REASON_KEY[summary.reason]) : null;
  const hasModels = Boolean(summary.from && summary.to);
  const accessibleLabel = hasModels
    ? `${title}: ${summary.from} → ${summary.to}${reasonLabel ? `, ${reasonLabel}` : ""}`
    : summary.to
      ? `${title}: ${summary.to}${reasonLabel ? `, ${reasonLabel}` : ""}`
      : reasonLabel
        ? `${title}, ${reasonLabel}`
        : title;

  const content = (
    <>
      <svg className="fb-ic" width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden="true">
        <path
          d="M3 5.5h9.5m0 0L10 3m2.5 2.5L10 8M13 10.5H3.5m0 0L6 8m-2.5 2.5L6 13"
          stroke="currentColor"
          strokeWidth="1.4"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
      {hasModels ? (
        <span className="fb-models">
          <span className="fb-from">{summary.from}</span>
          <span className="fb-arrow" aria-hidden="true">
            →
          </span>
          <span className="fb-to">{summary.to}</span>
        </span>
      ) : summary.to ? (
        <span className="fb-to">{summary.to}</span>
      ) : (
        <span className="fb-label">{title}</span>
      )}
      {reasonLabel && (
        <>
          <span className="fb-sep" aria-hidden="true">
            ·
          </span>
          <span className="fb-reason">{reasonLabel}</span>
        </>
      )}
    </>
  );

  return (
    <div className={`line sys sys-fb${open ? " open" : ""}`} data-testid="backup-notice">
      {hasDetail ? (
        <button
          type="button"
          className="fb-pill"
          aria-expanded={open}
          aria-controls={cardId}
          aria-label={accessibleLabel}
          title={summary.to && !open ? title : undefined}
          data-testid="backup-toggle"
          onClick={() => setOpen((v) => !v)}
        >
          {content}
          <svg className="fb-chev" width="11" height="11" viewBox="0 0 16 16" fill="none" aria-hidden="true">
            <path d="M4.5 6.25L8 9.75L11.5 6.25" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </button>
      ) : (
        <span className="fb-pill fb-pill-static" data-testid="backup-toggle">
          {content}
        </span>
      )}
      {hasDetail && open && (
        <div id={cardId} className="fb-card" role="region" aria-label={title} data-testid="backup-detail-card">
          <div className="fb-card-head">{title}</div>
          <div className="sys-detail fb-detail" data-testid="system-detail">
            {detail}
          </div>
        </div>
      )}
    </div>
  );
}
