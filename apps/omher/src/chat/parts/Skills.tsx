import { clippedRowTitle } from "../../ui/clippedTitle";
import type { ReactNode, Ref } from "react";
import { t } from "../../i18n";
import { useMentions, withMentions } from "./Mention";
import type { Skill } from "../../lib/protocol";
import type { AgentCommand } from "./commands";
import { sentTokens } from "./skillTokens";
import type { ComposerToken } from "./composerSyntax";
import { withLinks } from "./LinkChip";
import "./skills.css";

/** The `$` skill picker above the composer: one row per skill (name in monospace, one-line description).
 * Keys stay in the textarea (the composer moves `active`); a row takes the mouse without taking focus. */
export function SkillPicker({
  items,
  active,
  onPick,
  onHover,
  popRef,
}: {
  items: Skill[];
  active: number;
  onPick: (s: Skill) => void;
  onHover: (i: number) => void;
  popRef: Ref<HTMLDivElement>;
}) {
  return (
    <div className="sk-pop" ref={popRef} role="listbox" aria-label={t("skills.label")} data-testid="skill-picker">
      {items.length ? (
        items.map((s, i) => (
          <div
            key={s.name}
            role="option"
            aria-selected={i === active}
            className={`sk-row${i === active ? " on" : ""}`}
            data-testid="skill-option"
            data-name={s.name}
            onPointerEnter={clippedRowTitle}
            onMouseDown={(e) => e.preventDefault()}
            onMouseMove={() => i !== active && onHover(i)}
            onClick={() => onPick(s)}
          >
            <code className="sk-pill">{s.name}</code>
            {s.description && <span className="sk-d">{s.description}</span>}
          </div>
        ))
      ) : (
        <div className="sk-none" data-testid="skill-none">
          {t("skills.none")}
        </div>
      )}
    </div>
  );
}

/** The `/` menu of a SESSIONS chat: the commands and skills its agent reported, as wide as the composer: the name in
 * plain monospace text with its prefix, what it takes, and its one-line description; a skill carries a "skill" mark in
 * the accent colour, so skills stand apart from commands at a glance. At most MENU_MAX rows; the last line says how
 * many more match. Keys stay in the textarea, as for skills. */
export function CommandPicker({
  items,
  more,
  active,
  onPick,
  onHover,
  popRef,
}: {
  items: AgentCommand[];
  more: number;
  active: number;
  onPick: (c: AgentCommand) => void;
  onHover: (i: number) => void;
  popRef: Ref<HTMLDivElement>;
}) {
  return (
    <div className="sk-pop" ref={popRef} role="listbox" aria-label={t("ctl.commands")} data-testid="command-picker">
      {items.length ? (
        items.map((c, i) => (
          <div
            key={`${c.prefix}${c.name}`}
            role="option"
            aria-selected={i === active}
            className={`sk-row${i === active ? " on" : ""}`}
            data-testid="command-option"
            data-name={c.name}
            data-kind={c.kind}
            onPointerEnter={clippedRowTitle}
            onMouseDown={(e) => e.preventDefault()}
            onMouseMove={() => i !== active && onHover(i)}
            onClick={() => onPick(c)}
          >
            <span className="sk-name" data-testid="command-name">
              {c.prefix}
              {c.name}
            </span>
            {c.hint && <span className="sk-hint">{c.hint}</span>}
            {c.description && <span className="sk-d">{c.description}</span>}
            {c.kind === "skill" && (
              <span className="sk-kind" data-testid="command-skill">
                {t("ctl.skill")}
              </span>
            )}
          </div>
        ))
      ) : (
        <div className="sk-none" data-testid="command-none">
          {t("ctl.noCommand")}
        </div>
      )}
      {more > 0 && (
        <div className="sk-none" data-testid="command-more">
          {t("ctl.more", { n: more })}
        </div>
      )}
    </div>
  );
}

/** Paint spans with the same geometry as the textarea, including the skill picker's zero-width anchor. */
export function mirrorText(text: string, tokens: ComposerToken[], anchor: number | null, anchorRef: Ref<HTMLSpanElement>): ReactNode[] {
  const out: ReactNode[] = [];
  const labels: ReactNode[] = [];
  let at = 0;
  let marked = anchor === null;
  const upTo = (to: number) => {
    if (!marked && anchor! >= at && anchor! <= to) {
      out.push(text.slice(at, anchor!), <span key="anchor" ref={anchorRef} />);
      at = anchor!;
      marked = true;
    }
    out.push(text.slice(at, to));
    at = to;
  };
  for (const tok of tokens) {
    upTo(tok.start);
    const literal = text.slice(tok.start, tok.end);
    const pickerAnchor = !marked && anchor! < tok.end;
    const label = !pickerAnchor && tok.label;
    out.push(
      <mark key={tok.start} className={tok.kind === "skill" || tok.kind === "thread" ? "cm-tok" : "cm-syntax"} data-kind={tok.kind} data-label={label || undefined}>
        {pickerAnchor ? (
          <>{text.slice(tok.start, anchor!)}<span ref={anchorRef} />{text.slice(anchor!, tok.end)}</>
        ) : literal}
      </mark>,
    );
    if (label) {
      labels.push(
        <span key={`label-${tok.start}`} className="cm-skill-label" data-label={label}>
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M9 18h6m-5 3h4M9 15a6 6 0 1 1 6 0" />
          </svg>
        </span>,
      );
    }
    if (pickerAnchor) marked = true;
    at = tok.end;
  }
  upTo(text.length);
  // Keep labels outside the text runs so absolute children cannot interrupt text shaping.
  out.push(" ", ...labels);
  return out;
}

/** A sent message as the person typed it, each skill token (`skills`: the names it was sent with) drawn as a
 * monospace pill, each URL as a link chip and each bot mention as a mention. */
export function SkillText({ text, skills }: { text: string; skills?: string[] }) {
  const tokens = sentTokens(text, skills);
  const m = useMentions();
  // links first, then mentions in the text between them (an `@` inside a URL is never a mention)
  const plain = (s: string, key: string): ReactNode[] =>
    withLinks(s, `${key}l`).flatMap((n, j) => (typeof n === "string" ? withMentions(n, m, `${key}m${j}-`) : [n]));
  if (!tokens.length) return <>{plain(text, "a")}</>;
  const out: ReactNode[] = [];
  let at = 0;
  tokens.forEach((tok, i) => {
    out.push(...plain(text.slice(at, tok.start), `t${i}`));
    out.push(
      <code key={i} className="sk-pill" data-testid="bubble-skill">
        {text.slice(tok.start, tok.end)}
      </code>,
    );
    at = tok.end;
  });
  out.push(...plain(text.slice(at), "z"));
  return <>{out}</>;
}
