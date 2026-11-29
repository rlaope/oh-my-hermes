// What a step printed, as an opened step shows it: a read-only session view's input and result, and a failed step's
// error (rule 57). Each block has a copy button and, when its text carries escape codes, a Raw toggle; colour codes
// render as styled spans built as elements (src/lib/ansi.ts), never as HTML. Only the first TEXT_CAP characters are
// read and drawn. Behaviour after 2rami/kasaterm (MIT) tool-use-card and its bash renderer, code written fresh.
import { useMemo, useState, type CSSProperties } from "react";
import { hasEscapes, headLines, lineCount, parseAnsi, readableRgb, type AnsiColor, type AnsiSpan } from "../../lib/ansi";
import { CopyButton } from "../parts/Copy";
import { t as tr } from "../../i18n";

/** Characters of one block read and drawn: the bridge sends at most 16 KB of an error and 4 KB of a session step. */
export const TEXT_CAP = 16_384;
/** Lines a failed step's error shows before "+N lines", and the most it opens to (kasaterm's SHOWN and OPEN_CAP). */
export const ERROR_SHOWN = 3;
export const ERROR_OPEN_CAP = 400;
/** How long a block's copy button says "Copied". */
const COPIED_MS = 1200;

const css = (c: AnsiColor) => ("i" in c ? `var(--ansi-${c.i})` : c.rgb);

function spanStyle(s: AnsiSpan["style"]): CSSProperties | undefined {
  if (!s.fg && !s.bg && !s.bold && !s.dim && !s.italic && !s.underline) return undefined;
  return {
    // an exact colour carries its dark- and light-theme forms (`readableRgb`), and the theme's rule (.ansi-rgb in
    // activity.css) picks one, so a theme switch needs no redraw
    ...(s.fg ? ("i" in s.fg ? { color: css(s.fg) } : ({ "--rgb-d": readableRgb(s.fg.rgb, "dark"), "--rgb-l": readableRgb(s.fg.rgb, "light") } as CSSProperties)) : {}),
    // a background is a tint, so the theme's text colour stays readable on it
    ...(s.bg ? { background: `color-mix(in srgb, ${css(s.bg)} 30%, transparent)` } : {}),
    ...(s.bold ? { fontWeight: 650 } : {}),
    ...(s.dim ? { opacity: 0.62 } : {}),
    ...(s.italic ? { fontStyle: "italic" } : {}),
    ...(s.underline ? { textDecoration: "underline" } : {}),
  };
}

/** Styled spans as elements. */
export function AnsiSpans({ spans }: { spans: AnsiSpan[] }) {
  return (
    <>
      {spans.map((s, i) => {
        const style = spanStyle(s.style);
        return style ? (
          <span key={i} style={style} className={s.style.fg && "rgb" in s.style.fg ? "ansi-rgb" : undefined}>
            {s.text}
          </span>
        ) : (
          s.text
        );
      })}
    </>
  );
}

/** Raw text with its escape character made visible (␛), so a code reads as what it is. */
const visibleRaw = (text: string) => text.slice(0, TEXT_CAP).replace(/\x1b/g, "␛");

/** One block: its label, copy, Raw; the text styled, or as it came. `fold`: lines shown until "+N lines" opens it. */
export function StepText({
  text,
  label,
  kind,
  testId,
  fold,
  note,
}: {
  text: string;
  label?: string;
  kind: "in" | "out" | "error";
  testId: string;
  fold?: { shown: number; cap: number };
  note?: string;
}) {
  const [raw, setRaw] = useState(false);
  const [open, setOpen] = useState(false);
  const parsed = useMemo(() => parseAnsi(text, TEXT_CAP), [text]);
  const escapes = useMemo(() => hasEscapes(text.slice(0, TEXT_CAP)), [text]);
  const total = useMemo(() => lineCount(parsed.spans), [parsed]);
  const keep = fold ? Math.min(total, open ? fold.cap : fold.shown) : total;
  const shown = keep < total ? headLines(parsed.spans, keep) : parsed.spans;
  const plain = () => parsed.spans.map((s) => s.text).join("");
  return (
    <div className={`act-tx ${kind}`} data-testid={testId} data-raw={raw ? "true" : "false"}>
      <div className="act-tx-h">
        {label && <span className="act-tx-l">{label}</span>}
        {escapes && (
          <button
            type="button"
            className={`act-tx-raw${raw ? " on" : ""}`}
            aria-pressed={raw}
            title={tr("act.rawTitle")}
            data-testid={`${testId}-raw`}
            onClick={(e) => {
              e.stopPropagation();
              setRaw((r) => !r);
            }}
          >
            {tr("act.raw")}
          </button>
        )}
        <CopyButton className="act-tx-copy" text={() => (raw ? text : plain())} testId={`${testId}-copy`} holdMs={COPIED_MS} />
      </div>
      {note && <div className="act-tx-note">{note}</div>}
      <pre data-testid={`${testId}-text`}>{raw ? visibleRaw(text) : <AnsiSpans spans={shown} />}</pre>
      {fold && !raw && total > fold.shown && (
        <button
          type="button"
          className="act-tx-more"
          aria-expanded={open}
          data-testid={`${testId}-more`}
          onClick={(e) => {
            e.stopPropagation();
            setOpen((o) => !o);
          }}
        >
          {open ? tr("act.lessLines") : tr("act.moreLines", { n: total - keep })}
        </button>
      )}
    </div>
  );
}
