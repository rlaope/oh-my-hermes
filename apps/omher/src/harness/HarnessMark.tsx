// A harness's official mark (`<HarnessMark id/>`), a Hermes child's mark with its model's maker as a small second
// mark (`<HarnessFace/>`), and a row of marks for everyone working on a thread (`<HarnessStack/>`, "+N" past `max`).
// Marks come from the one registry (./registry); an unknown harness gets the initials of its name on a muted badge,
// never a company's logo. Marks are drawn bare (inline); `tile` sets one on a small muted tile for the lists where
// an agent is chosen.
import type { CSSProperties } from "react";
import { AgentIcon, initialsOf, LetterMark, MarkTile } from "../ui/AgentIcon";
import { ModelIcon } from "../ui/ModelIcon";
import { t } from "../i18n";
import { harness, harnessOf, type HarnessFacts, type HarnessId } from "./registry";
import "./harness.css";

export function HarnessMark({
  id,
  name,
  size = 14,
  character = false,
  tile = false,
  style,
}: {
  id: HarnessId | string;
  /** The program or agent name as reported, for the initials of a harness no row knows. */
  name?: string | null;
  size?: number;
  character?: boolean;
  /** Draw it on a muted tile `size` square (the mark itself about 70% of that). */
  tile?: boolean;
  style?: CSSProperties;
}) {
  const h = harness(id);
  const file = (character && h.character) || h.mark;
  const label = file ? h.label : name?.trim() || h.label;
  const mark = file ? (
    <AgentIcon id={h.label} file={file} size={tile ? Math.round(size * 0.7) : size} />
  ) : (
    <LetterMark letter={initialsOf(label)} size={size} />
  );
  return (
    <span className={`hn-mk${file ? "" : " hn-generic"}`} data-harness={h.id} title={label} style={{ width: size, height: size, ...style }}>
      {tile && file ? <MarkTile size={size}>{mark}</MarkTile> : mark}
    </span>
  );
}

/** The face of a working agent: its harness mark; a Hermes child also wears its model's maker mark on the corner. */
export function HarnessFace({ facts, size = 28 }: { facts: HarnessFacts; size?: number }) {
  const who = harnessOf(facts);
  const small = Math.max(10, Math.round(size * 0.46));
  return (
    <span className="hn-face" data-testid="harness-face" data-harness={who.harness} data-model-mark={who.modelMark ?? undefined} style={{ width: size, height: size }}>
      <HarnessMark id={who.harness} name={facts.executor ?? facts.kind} size={size} />
      {who.harness === "hermes" && who.modelMark && (
        <span className="hn-model" data-testid="harness-model-mark" style={{ width: small, height: small }}>
          <ModelIcon model={facts.model ?? undefined} provider={facts.provider ?? undefined} size={small - 2} />
        </span>
      )}
    </span>
  );
}

/** Everyone working on a thread, one mark each (distinct harnesses), "+N" past `max` (no "+N" with `more={false}`:
 *  the rest are named in the tooltip only). */
export function HarnessStack({ items, max = 3, size = 14, more: showMore = true }: { items: HarnessFacts[]; max?: number; size?: number; more?: boolean }) {
  const ids: HarnessId[] = [];
  const names = new Map<HarnessId, string>();
  for (const f of items) {
    const id = harnessOf(f).harness;
    if (!ids.includes(id)) ids.push(id);
    const n = (f.executor ?? f.kind ?? "").trim();
    if (n && !names.has(id)) names.set(id, n);
  }
  if (!ids.length) return null;
  const shown = ids.slice(0, max);
  const more = ids.length - shown.length;
  const label = ids.map((id) => harness(id).label).join(", ");
  return (
    <span className="hn-stack" data-testid="harness-stack" aria-label={t("harness.working", { who: label })} title={label}>
      {shown.map((id) => (
        <HarnessMark key={id} id={id} name={names.get(id)} size={size} />
      ))}
      {more > 0 && showMore && (
        <span className="hn-more" data-testid="harness-more">
          +{more}
        </span>
      )}
    </span>
  );
}
