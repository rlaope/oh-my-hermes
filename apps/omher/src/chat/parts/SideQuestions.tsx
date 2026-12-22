// Ephemeral `/btw` Side Questions card anchored above the composer (BOUNDARY rule 97).
// Keeps quick side questions out of the main conversation transcript and never auto-submits to raw terminals.
import { useState, type FormEvent } from "react";
import { t } from "../../i18n";
import { CloseIcon } from "../../ui";
import "./wave5.css";

export interface SideQuestionItem {
  id: number;
  question: string;
  answer: string;
  createdAt: number;
  collapsed: boolean;
}

/** Parses `/btw <question>` from composer input; returns null for ordinary messages. */
export function parseBtwCommand(raw: string): string | null {
  const trimmed = raw.trim();
  if (!/^\/btw(?:\s|$)/i.test(trimmed)) return null;
  return trimmed.replace(/^\/btw\s*/i, "").trim();
}

/** Builds a concise, non-mutating local side note grounded in visible session context without calling the terminal. */
export function buildSideAnswer(question: string, context: { sessionTitle: string; turnCount: number; recentExcerpt?: string }): string {
  const clean = question.trim();
  const header = t("btw.noteContext", { session: context.sessionTitle, turns: context.turnCount });
  const localNote = t("btw.noteLocal");
  if (!clean) return `${header}\n${localNote}`;
  const excerpt = context.recentExcerpt?.trim();
  return excerpt ? `${header}\n${excerpt}\n${localNote}` : `${header}\n${localNote}`;
}

export function SideQuestions({
  items,
  onFollowUp,
  onToggleCollapse,
  onDismiss,
  onAddToDraft,
}: {
  items: readonly SideQuestionItem[];
  onFollowUp: (question: string) => void;
  onToggleCollapse: (id: number) => void;
  onDismiss: (id: number) => void;
  onAddToDraft: (excerpt: string) => void;
}) {
  const [followUp, setFollowUp] = useState("");
  const [copiedId, setCopiedId] = useState<number | null>(null);
  const [quotedId, setQuotedId] = useState<number | null>(null);
  const [activeId, setActiveId] = useState<number | null>(null);

  if (!items.length) return null;

  const active =
    items.find((it) => it.id === activeId && !it.collapsed) ??
    [...items].reverse().find((it) => !it.collapsed) ??
    items[items.length - 1];
  const folded = items.filter((it) => it.id !== active.id);

  const submitFollowUp = (e: FormEvent) => {
    e.preventDefault();
    const q = followUp.trim();
    if (!q) return;
    setFollowUp("");
    onFollowUp(q);
  };

  const copyAnswer = async (item: SideQuestionItem) => {
    const payload = `${item.question}\n\n${item.answer}`.trim();
    try {
      await navigator.clipboard?.writeText(payload);
      setCopiedId(item.id);
      setTimeout(() => setCopiedId((cur) => (cur === item.id ? null : cur)), 1500);
    } catch {
      setCopiedId(null);
    }
  };

  const quoteInDraft = (item: SideQuestionItem) => {
    const snippet = item.question ? `> ${item.question}\n${item.answer}` : item.answer;
    onAddToDraft(snippet);
    setQuotedId(item.id);
    setTimeout(() => setQuotedId((cur) => (cur === item.id ? null : cur)), 1500);
  };

  return (
    <section className="btw-stack" aria-label={t("btw.title")} data-testid="side-questions">
      {folded.length > 0 && (
        <div className="btw-chips" data-testid="side-questions-folded">
          {folded.map((it) => (
            <div key={it.id} className="btw-chip" data-testid={`side-question-chip-${it.id}`}>
              <button
                type="button"
                className="btw-chip-open"
                onClick={() => {
                  setActiveId(it.id);
                  if (it.collapsed) onToggleCollapse(it.id);
                }}
                title={it.question || t("btw.title")}
              >
                <span className="btw-chip-tag">{t("btw.badge")}</span>
                <span className="btw-chip-text">{it.question || t("btw.title")}</span>
              </button>
              <button
                type="button"
                className="btw-chip-x"
                aria-label={t("btw.dismiss")}
                onClick={() => onDismiss(it.id)}
                data-testid={`side-question-dismiss-${it.id}`}
              >
                <CloseIcon />
              </button>
            </div>
          ))}
        </div>
      )}

      <div className={`btw-card${active.collapsed ? " folded" : ""}`} data-testid="side-question-card" data-collapsed={active.collapsed ? "true" : "false"}>
        <div className="btw-head">
          <span className="btw-badge">{t("btw.badge")}</span>
          <span className="btw-q" title={active.question || t("btw.title")}>
            {active.question || t("btw.title")}
          </span>
          <button
            type="button"
            className="btw-act"
            onClick={() => onToggleCollapse(active.id)}
            data-testid="side-question-toggle"
          >
            {t(active.collapsed ? "btw.expand" : "btw.collapse")}
          </button>
          <button
            type="button"
            className="btw-close"
            aria-label={t("btw.dismiss")}
            title={t("btw.dismiss")}
            onClick={() => onDismiss(active.id)}
            data-testid="side-question-dismiss"
          >
            <CloseIcon />
          </button>
        </div>

        {!active.collapsed && (
          <>
            <div className="btw-answer" data-testid="side-question-answer">
              {active.answer}
            </div>
            <div className="btw-actions">
              <button
                type="button"
                className="btw-btn"
                onClick={() => void copyAnswer(active)}
                data-testid="side-question-copy"
              >
                {t(copiedId === active.id ? "btw.copied" : "btw.copy")}
              </button>
              <button
                type="button"
                className="btw-btn"
                onClick={() => quoteInDraft(active)}
                data-testid="side-question-add-draft"
              >
                {t(quotedId === active.id ? "btw.addedToDraft" : "btw.addToDraft")}
              </button>
            </div>
            <form className="btw-form" onSubmit={submitFollowUp} data-testid="side-question-form">
              <input
                type="text"
                className="field btw-input"
                value={followUp}
                onChange={(e) => setFollowUp(e.target.value)}
                placeholder={t("btw.placeholder")}
                aria-label={t("btw.placeholder")}
                data-testid="side-question-input"
              />
              <button type="submit" className="btw-btn btw-submit" disabled={!followUp.trim()} data-testid="side-question-submit">
                {t("btw.followUp")}
              </button>
            </form>
          </>
        )}
      </div>
    </section>
  );
}
