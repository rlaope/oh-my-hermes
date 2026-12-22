// Frozen touch text selection overlay for mobile terminals (BOUNDARY rule 96).
// Captures a plain-text snapshot of the visible terminal buffer (works reliably even inside tmux mouse
// reporting mode), lets users pick a range with draggable start/end handles + edge auto-scroll, copy
// to clipboard, or quote into the TermChat composer draft (NEVER auto-sends).
import { useEffect, useMemo, useRef, useState, type PointerEvent } from "react";
import { t } from "../../i18n";
import { useTermSheet } from "./useTermSheet";
import { getSessions } from "../sessions";
import { termDraftKey } from "../termConv";
import { getDraft, setDraft } from "../../app/drafts";

export function TerminalSelectOverlay({
  sessionId,
  lines,
  moreAbove = 0,
  onLoadMore,
  onClose,
}: {
  sessionId: string;
  lines: readonly string[];
  moreAbove?: number;
  onLoadMore?: () => void;
  onClose: () => void;
}) {
  const nonEmpty = useMemo(() => {
    const trimmed = [...lines];
    while (trimmed.length > 0 && !trimmed[trimmed.length - 1]?.trim()) trimmed.pop();
    return trimmed;
  }, [lines]);

  const [startIdx, setStartIdx] = useState(0);
  const [endIdx, setEndIdx] = useState(() => Math.max(0, nonEmpty.length - 1));
  const [notice, setNotice] = useState<string | null>(null);
  const [dragging, setDragging] = useState<"start" | "end" | null>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const moved = useRef(false);
  const prevLenRef = useRef(nonEmpty.length);

  useEffect(() => {
    const delta = nonEmpty.length - prevLenRef.current;
    prevLenRef.current = nonEmpty.length;
    if (delta > 0) {
      setStartIdx((v) => v + delta);
      setEndIdx((v) => Math.min(nonEmpty.length - 1, v + delta));
    } else {
      setStartIdx(0);
      setEndIdx(Math.max(0, nonEmpty.length - 1));
    }
  }, [nonEmpty.length]);

  const lo = Math.min(startIdx, endIdx);
  const hi = Math.max(startIdx, endIdx);
  const selectedText = useMemo(() => nonEmpty.slice(lo, hi + 1).join("\n"), [nonEmpty, lo, hi]);

  const pickAtY = (clientY: number) => {
    const box = listRef.current;
    if (!box) return null;
    const rect = box.getBoundingClientRect();
    // Edge auto-scroll while dragging near top or bottom of the frozen viewport
    const edge = 32;
    if (clientY < rect.top + edge) box.scrollTop = Math.max(0, box.scrollTop - 18);
    else if (clientY > rect.bottom - edge) box.scrollTop += 18;
    const rows = box.querySelectorAll<HTMLElement>("[data-line-idx]");
    for (let i = 0; i < rows.length; i++) {
      const r = rows[i].getBoundingClientRect();
      if (clientY >= r.top && clientY <= r.bottom) return Number(rows[i].dataset.lineIdx);
    }
    if (clientY < rect.top) return 0;
    return Math.max(0, nonEmpty.length - 1);
  };

  const onDragStart = (which: "start" | "end") => (e: PointerEvent<HTMLButtonElement>) => {
    e.preventDefault();
    e.currentTarget.setPointerCapture?.(e.pointerId);
    moved.current = false;
    setDragging(which);
  };

  const onDragMove = (e: PointerEvent<HTMLButtonElement>) => {
    if (!dragging) return;
    const idx = pickAtY(e.clientY);
    if (idx === null) return;
    moved.current = true;
    if (dragging === "start") setStartIdx(idx);
    else setEndIdx(idx);
  };

  const onDragEnd = () => setDragging(null);

  const handleCopy = async () => {
    if (!selectedText) return;
    try {
      await navigator.clipboard.writeText(selectedText);
      setNotice(t("tkeys.selectCopied"));
    } catch {
      setNotice(t("report.copyFailed"));
    }
  };

  const [quotedFrom] = useState(() => {
    const row = getSessions().getState().list.find(r => r.id === sessionId);
    return row && termDraftKey(row);
  });
  const handleQuote = () => {
    if (!selectedText) return;
    const row = getSessions().getState().list.find(r => r.id === sessionId);
    if (!row || !quotedFrom || termDraftKey(row) !== quotedFrom) {
      setNotice(t("tq.target"));
      return;
    }
    const key = quotedFrom;
    const prev = getDraft(key);
    const quote = `\`\`\`\n${selectedText}\n\`\`\``;
    const next = prev ? `${prev}\n\n${quote}` : quote;
    setDraft(key, next);
    setNotice(t("tkeys.selectQuoted"));
  };

  const sheet = useTermSheet(onClose);
  return (
    <div
      ref={sheet}
      className="term-sheet-scrim"
      role="dialog"
      aria-modal="true"
      aria-label={t("tkeys.selectTitle")}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      data-testid="term-select-overlay"
    >
      <div className="term-sheet term-select-sheet">
        <div className="kbe-head">
          <span className="kbe-title">{t("tkeys.selectTitle")}</span>
          <button type="button" className="kbe-btn kbe-close" onClick={onClose} data-testid="term-select-close">
            {t("page.close")}
          </button>
        </div>
        <p className="kbe-hint">{t("tkeys.selectHint")}</p>
        {nonEmpty.length === 0 ? (
          <div className="term-select-empty">{t("tkeys.selectEmpty")}</div>
        ) : (
          <>
            <div className="term-select-handles">
              <button
                type="button"
                className="term-select-handle"
                aria-label={t("tkeys.selectStart")}
                onPointerDown={onDragStart("start")}
                onPointerMove={onDragMove}
                onPointerUp={onDragEnd}
                onPointerCancel={onDragEnd}
                onClick={(e) => { if (!moved.current || !e.detail) setStartIdx((v) => Math.max(0, v - 1)); }}
                data-testid="term-select-handle-start"
              >
                ▲ L{lo + 1}
              </button>
              {moreAbove > 0 && onLoadMore && (
                <button
                  type="button"
                  className="kbe-btn"
                  onClick={onLoadMore}
                  data-testid="term-select-more"
                >
                  {t("tkeys.selectEarlier", { count: moreAbove })}
                </button>
              )}
              <button
                type="button"
                className="term-select-handle"
                aria-label={t("tkeys.selectEnd")}
                onPointerDown={onDragStart("end")}
                onPointerMove={onDragMove}
                onPointerUp={onDragEnd}
                onPointerCancel={onDragEnd}
                onClick={(e) => { if (!moved.current || !e.detail) setEndIdx((v) => Math.min(nonEmpty.length - 1, v + 1)); }}
                data-testid="term-select-handle-end"
              >
                ▼ L{hi + 1}
              </button>
            </div>
            <div className="term-select-lines" ref={listRef} data-testid="term-select-lines">
              {nonEmpty.map((line, i) => {
                const on = i >= lo && i <= hi;
                return (
                  <button
                    key={i}
                    type="button"
                    data-line-idx={i}
                    className={`term-select-line${on ? " on" : ""}`}
                    aria-pressed={on}
                    onClick={() => {
                      if (i < lo) setStartIdx(i);
                      else if (i > hi) setEndIdx(i);
                      else {
                        setStartIdx(i);
                        setEndIdx(i);
                      }
                    }}
                    data-testid={`term-select-line-${i}`}
                  >
                    <span className="term-select-ln">{i + 1}</span>
                    <span className="term-select-tx">{line || " "}</span>
                  </button>
                );
              })}
            </div>
          </>
        )}
        {notice && (
          <div className="term-select-notice" role="status" data-testid="term-select-notice">
            {notice}
          </div>
        )}
        <div className="term-select-acts">
          <button type="button" className="kbe-btn" disabled={!selectedText} onClick={() => void handleCopy()} data-testid="term-select-copy">
            {t("tkeys.selectCopy")}
          </button>
          <button type="button" className="kbe-btn kbe-primary" disabled={!selectedText} onClick={handleQuote} data-testid="term-select-quote">
            {t("tkeys.selectQuote")}
          </button>
        </div>
      </div>
    </div>
  );
}
