// Compact circular SVG context-window usage ring with calm color thresholds and breakdown popover (BOUNDARY rule 97).
import { useEffect, useRef, useState } from "react";
import { t } from "../../i18n";
import "./wave5.css";

export interface ContextEstimate {
  usedTokens: number;
  limitTokens: number;
  pct: number;
  tone: "calm" | "warn" | "high";
}

/** Estimates approximate token usage from visible turn text (~4 chars/token) bounded to 0..100%. */
export function estimateContextUsage(totalChars: number, limitTokens = 200_000): ContextEstimate {
  const safeLimit = Math.max(1_000, limitTokens);
  const usedTokens = Math.max(0, Math.round(totalChars / 4));
  const pct = Math.min(100, Math.max(0, Math.round((usedTokens / safeLimit) * 100)));
  const tone: ContextEstimate["tone"] = pct >= 85 ? "high" : pct >= 65 ? "warn" : "calm";
  return { usedTokens, limitTokens: safeLimit, pct, tone };
}

function formatCompact(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${Math.round(n / 1_000)}k`;
  return String(n);
}

export function ContextRing({
  usedTokens,
  limitTokens = 200_000,
  turns,
  onPreview,
}: {
  usedTokens: number;
  limitTokens?: number;
  turns: number;
  onPreview?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLSpanElement>(null);
  const safeLimit = Math.max(1_000, limitTokens);
  const pct = Math.min(100, Math.max(0, Math.round((Math.max(0, usedTokens) / safeLimit) * 100)));
  const pctDisplay = usedTokens > 0 && pct === 0 ? "<1" : String(pct);
  const tone = pct >= 85 ? "high" : pct >= 65 ? "warn" : "calm";

  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const r = 8;
  const circ = 2 * Math.PI * r;
  const dash = circ - (pct / 100) * circ;

  return (
    <span className="ctx-ring-wrap" ref={wrapRef}>
      <button
        type="button"
        className={`ctx-ring-btn ${tone}`}
        aria-label={t("ctx.label")}
        aria-expanded={open}
        title={t("ctx.pctUsed", { pct: pctDisplay })}
        onClick={() => setOpen((v) => !v)}
        data-testid="context-ring"
        data-tone={tone}
        data-pct={String(pct)}
      >
        <svg className="ctx-ring-svg" viewBox="0 0 22 22" width="18" height="18" aria-hidden="true">
          <circle className="ctx-ring-track" cx="11" cy="11" r={r} fill="none" strokeWidth="2.4" />
          <circle
            className="ctx-ring-fill"
            cx="11"
            cy="11"
            r={r}
            fill="none"
            strokeWidth="2.4"
            strokeDasharray={circ}
            strokeDashoffset={dash}
            strokeLinecap="round"
            transform="rotate(-90 11 11)"
          />
        </svg>
        <span className="ctx-ring-pct">{pctDisplay}%</span>
      </button>
      {open && (
        <div className="ctx-ring-pop" role="dialog" aria-label={t("ctx.label")} data-testid="context-ring-popover">
          <div className="ctx-pop-head">{t("ctx.label")}</div>
          <div className="ctx-pop-row">{t("ctx.pctUsed", { pct: pctDisplay })}</div>
          <div className="ctx-pop-row">
            {t("ctx.tokens", { used: formatCompact(usedTokens), limit: formatCompact(safeLimit) })}
          </div>
          <div className="ctx-pop-row">{t("ctx.turns", { n: turns })}</div>
          <div className="ctx-pop-note">{t("ctx.estimate")}</div>
          {onPreview && (
            <button
              type="button"
              className="term-peek-trigger"
              data-testid="term-peek-open"
              onClick={() => { setOpen(false); onPreview(); }}
            >
              {t("tkeys.peekOpen")}
            </button>
          )}
        </div>
      )}
    </span>
  );
}
