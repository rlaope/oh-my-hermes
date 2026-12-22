// The Diff tab's review comments (BOUNDARY.md rule 81): the inline box under a line, the comments shown under their
// line, the bar above the diff (`N comments · Send to… · Clear`) and its target menu. The targets: the bot whose panel
// this is (the bundle becomes its composer's draft, never sent) and the TERMINALS rows whose folder is this worktree or
// inside it with a coding agent in front (one paste into its input, never Enter: termShare.ts `place`). Comments live
// in diffComments.ts; nothing here writes to disk or to the repository.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { t, type Key } from "../i18n";
import { composing } from "../lib/ime";
import { worktreeOf } from "../handover/message";
import { isTerminalRec, termFallbackName, termMarkAgent, type AgentInfo, type SessionRec } from "../sessions/agents";
import { isRemote } from "../sessions/rterm";
import { pickTitle } from "../sessions/titles";
import type { DeliverState } from "../sessions/termDeliver";
import type { DiffComment } from "./diffComments";

/** A TERMINALS row the comments can be placed in. */
export interface TermTarget {
  id: string;
  title: string;
}

/** The TERMINALS rows of this computer whose folder (its live one, `cwdOf`, else the one it started in) is `worktree`
 *  or inside it, running, with a coding agent in front (not a bare shell: the bundle is a prompt for an agent). */
export function termTargets(list: SessionRec[], agents: AgentInfo[] | null, worktree: string, cwdOf: (id: string) => string | undefined): TermTarget[] {
  return list
    .filter((r) => r.status === "running" && isTerminalRec(agents, r) && !isRemote(r) && !!termMarkAgent(r))
    .filter((r) => !!worktreeOf(cwdOf(r.id) || r.cwd, [{ path: worktree }]))
    .map((r) => ({ id: r.id, title: pickTitle(r, termFallbackName(r, agents)).title }));
}

/** What the person reads after a Send to a terminal: placed, or why not (the delivery's own reason lines). */
export function placedLine(title: string, s: DeliverState): { text: string; placed: boolean } {
  if (s.phase === "placed") {
    const text = t("dc.placed", { title });
    return { text: s.dropped ? `${text} ${t("tshare.keysDropped")}` : text, placed: true };
  }
  const why =
    s.phase === "waiting"
      ? t(`tshare.wait.${s.hold}` as Key)
      : s.phase === "done" && s.outcome === "refused"
        ? t(`tshare.refused.${s.why}` as Key)
        : s.phase === "done" && s.outcome === "pasted"
          ? t(`tshare.pasted.${s.why}` as Key)
          : t("tshare.typing");
  return { text: t("dc.notPlaced", { title, why }), placed: false };
}

/** The bar above the diff while comments exist. `menu`: the open Send to… list. */
export function DiffNoteBar({ n, open, onToggle, onClear, menu }: { n: number; open: boolean; onToggle: () => void; onClear: () => void; menu?: ReactNode }) {
  return (
    <div className="dc-bar" data-testid="diff-comments-bar">
      <b data-testid="diff-comments-count">{n === 1 ? t("dc.count1") : t("dc.count", { n })}</b>
      <span className="dc-sp" />
      <span className="dc-send">
        <button type="button" className="primary" aria-haspopup="menu" aria-expanded={open} onClick={onToggle} data-testid="diff-comments-send">
          {t("dc.send")}
        </button>
        {open && menu}
      </span>
      <button type="button" onClick={onClear} data-testid="diff-comments-clear">
        {t("dc.clear")}
      </button>
    </div>
  );
}

/** The Send to… list: the bot's chat (or session draft), then the terminals of this worktree (or a line saying there are none). */
export function DiffSendMenu({
  botName,
  sessionDraftLabel,
  terms,
  onBot,
  onSessionDraft,
  onTerm,
  onClose,
}: {
  botName?: string;
  sessionDraftLabel?: string;
  terms: TermTarget[];
  onBot?: () => void;
  onSessionDraft?: () => void;
  onTerm: (x: TermTarget) => void;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    ref.current?.querySelector<HTMLButtonElement>("button")?.focus();
    const onDown = (e: MouseEvent) => {
      const send = ref.current?.parentElement;
      if (send && !send.contains(e.target as Node)) close.current();
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, []);
  const move = (e: React.KeyboardEvent) => {
    const items = [...(ref.current?.querySelectorAll<HTMLButtonElement>("button") ?? [])];
    const at = items.indexOf(document.activeElement as HTMLButtonElement);
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      close.current();
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      items[(at + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length]?.focus();
    }
  };
  return (
    <div ref={ref} className="dc-menu" role="menu" aria-label={t("dc.send")} onKeyDown={move} data-testid="diff-send-menu">
      {botName && onBot && (
        <button type="button" role="menuitem" onClick={onBot} data-testid="diff-send-bot">
          {t("dc.toBot", { bot: botName })}
        </button>
      )}
      {sessionDraftLabel && onSessionDraft && (
        <button type="button" role="menuitem" onClick={onSessionDraft} data-testid="diff-send-session-draft">
          {sessionDraftLabel}
        </button>
      )}
      <div className="dc-mh">{t("dc.terms")}</div>
      {terms.length === 0 && <div className="dc-none">{t("dc.noTerms")}</div>}
      {terms.map((x) => (
        <button key={x.id} type="button" role="menuitem" onClick={() => onTerm(x)} data-testid="diff-send-term" data-session={x.id}>
          {x.title}
        </button>
      ))}
    </div>
  );
}

/** The inline box under a line: Add (or Cmd/Ctrl+Enter) keeps the comment, Cancel or Escape drops it. */
export function CommentBox({ where, onSave, onCancel }: { where: string; onSave: (body: string) => void; onCancel: () => void }) {
  const [body, setBody] = useState("");
  const ref = useRef<HTMLTextAreaElement>(null);
  useEffect(() => ref.current?.focus(), []);
  const save = () => {
    if (body.trim()) onSave(body);
  };
  return (
    <div className="dc-box" data-testid="diff-comment-box">
      <textarea
        ref={ref}
        rows={3}
        value={body}
        autoCapitalize="off"
        autoCorrect="off"
        aria-label={t("dc.boxLabel", { where })}
        placeholder={t("dc.placeholder")}
        onChange={(e) => setBody(e.target.value)}
        onKeyDown={(e) => {
          if (composing(e)) return;
          if (e.key === "Escape") {
            e.preventDefault();
            e.stopPropagation();
            onCancel();
          } else if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
            e.preventDefault();
            save();
          }
        }}
        data-testid="diff-comment-input"
      />
      <div className="dc-bb">
        <button type="button" onClick={onCancel} data-testid="diff-comment-cancel">
          {t("dc.cancel")}
        </button>
        <button type="button" className="primary" disabled={!body.trim()} onClick={save} data-testid="diff-comment-save">
          {t("dc.save")}
        </button>
      </div>
    </div>
  );
}

/** A kept comment under its line. */
export function CommentNote({ c, onRemove }: { c: DiffComment; onRemove: () => void }) {
  return (
    <div className="dc-note" data-testid="diff-comment">
      <span className="dc-where mono">{c.side === "old" ? t("dc.lineOld", { n: c.line }) : t("dc.line", { n: c.line })}</span>
      <span className="dc-body">{c.body}</span>
      <button type="button" className="dc-x" onClick={onRemove} aria-label={t("dc.remove")} title={t("dc.remove")} data-testid="diff-comment-remove">
        ×
      </button>
    </div>
  );
}
