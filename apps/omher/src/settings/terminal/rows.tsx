// The rows of Settings > Terminal: a title and its hints beside a control, and the number field with a step either side.
import { useEffect, useState } from "react";
import { t } from "../../i18n";

const round = (n: number) => Math.round(n * 100) / 100;

export function Row({ title, hints, children, testId }: { title: string; hints?: (string | null)[]; children: React.ReactNode; testId?: string }) {
  return (
    <div className="st-row" data-testid={testId}>
      <div className="st-k">
        <b>{title}</b>
        {hints?.map((h) => h && <span key={h}>{h}</span>)}
      </div>
      <div className="st-v">{children}</div>
    </div>
  );
}

/** A number with a step either side. Typing a value in range applies it as it is typed; anything else waits and
 *  goes back to the value in force when the field is left. */
export function Stepper({ value, min, max, step, label, onChange, testId }: { value: number; min: number; max: number; step: number; label: string; onChange: (n: number) => void; testId: string }) {
  const [text, setText] = useState(String(value));
  useEffect(() => setText(String(value)), [value]);
  const inRange = (raw: string) => {
    const n = Number(raw);
    return raw.trim() !== "" && Number.isFinite(n) && n >= min && n <= max ? round(n) : null;
  };
  const bump = (by: number) => onChange(Math.min(max, Math.max(min, round(value + by))));
  return (
    <div className="tm-step" role="group" aria-label={label} data-testid={testId}>
      <button type="button" aria-label={t("term.dec", { what: label })} disabled={value <= min} onClick={() => bump(-step)}>
        −
      </button>
      <input
        inputMode="decimal"
        aria-label={label}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          const n = inRange(e.target.value);
          if (n !== null && n !== value) onChange(n);
        }}
        onBlur={() => setText(String(value))}
        onKeyDown={(e) => {
          if (e.key === "Enter") e.currentTarget.blur();
        }}
      />
      <button type="button" aria-label={t("term.inc", { what: label })} disabled={value >= max} onClick={() => bump(step)}>
        +
      </button>
    </div>
  );
}
