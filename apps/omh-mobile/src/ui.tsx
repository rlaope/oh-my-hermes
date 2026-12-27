import { useEffect, useState, type ReactNode } from "react";
import { DASH } from "./format";
import { networkBlocked, openAppSettings } from "../../omher/src/phone/homeNetwork";
import { t, type TextKey } from "./texts";
import type { LinkError } from "./types";

const stroke = { fill: "none", stroke: "currentColor", strokeWidth: 1.6, strokeLinecap: "round", strokeLinejoin: "round" } as const;

export const Icon = {
  back: (
    <svg viewBox="0 0 24 24" {...stroke} aria-hidden>
      <path d="M15 18l-6-6 6-6" />
    </svg>
  ),
  copy: (
    <svg viewBox="0 0 24 24" {...stroke} aria-hidden>
      <rect x="9" y="9" width="12" height="12" rx="2" />
      <path d="M5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1" />
    </svg>
  ),
  check: (
    <svg viewBox="0 0 24 24" {...stroke} aria-hidden>
      <path d="M20 6L9 17l-5-5" />
    </svg>
  ),
};

/** A sentence whose `code` parts are drawn as code. */
export function Words({ children }: { children: string }) {
  return (
    <>
      {children.split("`").map((part, i) => (i % 2 ? <code key={i}>{part}</code> : part))}
    </>
  );
}

const HELP: Partial<Record<LinkError["kind"], TextKey>> = {
  unreachable: "help.unreachable",
  timeout: "help.unreachable",
  no_network: "help.noNetwork",
  key_lost: "help.keyLost",
  auth_rejected: "help.notPaired",
  host_key_mismatch: "help.keyChanged",
  not_pinned: "help.noComputer",
  not_configured: "help.noComputer",
  omh_missing: "help.omhMissing",
  bad_payload: "err.status",
  invalid_link: "err.checkAgain",
  invalid_host: "err.host",
  invalid_user: "err.user",
  invalid_port: "err.port",
  storage: "err.storage",
  bad_code: "err.badCode",
  code_mismatch: "err.codeMismatch",
  other_computer: "err.otherComputer",
  app_old: "help.appOld",
};

/** Errors the setup screen settles (the host key, the link itself), as opposed to ones a retry may clear. */
export function needsSetup(e: LinkError): boolean {
  return e.kind === "host_key_mismatch" || e.kind === "not_pinned" || e.kind === "not_configured" || e.kind === "invalid_link" || e.kind === "key_lost";
}

/** A computer that cannot be reached, told apart from a phone that does not let the app look for it. */
export function whyNot(e: LinkError, host: string | undefined): LinkError {
  return host && (e.kind === "unreachable" || e.kind === "timeout") && networkBlocked(host) ? { ...e, kind: "no_network" } : e;
}

export function PhoneSettings() {
  return (
    <button className="btn small" onClick={openAppSettings}>
      {t("home.phoneSettings")}
    </button>
  );
}

export function ErrorNotice({ error, children }: { error: LinkError; children?: ReactNode }) {
  const help = HELP[error.kind];
  const typed = error.kind.startsWith("invalid_") || error.kind === "bad_code" || error.kind === "other_computer"; // about the form, not about a connection
  return (
    <div className="notice bad" role="alert">
      {!typed && <div className="title">{t("err.title")}</div>}
      <p className="detail">{help ? t(help) : t("help.failed", { error: error.message })}</p>
      {children}
    </div>
  );
}

/** The omh TUI's "working" glyph, while a poll is in flight. */
const SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏";

export function Spinner({ on }: { on: boolean }) {
  const [i, setI] = useState(0);
  useEffect(() => {
    if (!on) return;
    const t = setInterval(() => setI((n) => (n + 1) % SPINNER.length), 80);
    return () => clearInterval(t);
  }, [on]);
  return (
    <span className="spin" aria-hidden>
      {on ? SPINNER[i] : ""}
    </span>
  );
}

/** A value that needs a look (amber) or is a problem now (red); no tone is the normal case. */
export type Tone = "warn" | "bad" | undefined;

/** A segmented meter: `count` cells, the filled ones in the neutral ink unless the tone says otherwise. A null ratio
 *  draws a dotted, empty track: unknown is not 0. */
export function Cells({ ratio, count, tone, label }: { ratio: number | null; count: number; tone?: Tone; label: string }) {
  const on = ratio == null ? 0 : ratio > 0 ? Math.max(1, Math.round(ratio * count)) : 0;
  return (
    <div
      className={`cells${ratio == null ? " unknown" : ""}${tone ? ` ${tone}` : ""}`}
      role="meter"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={ratio == null ? undefined : Math.round(ratio * 100)}
    >
      {Array.from({ length: count }, (_, i) => (
        <i key={i} className={i < on ? "on" : undefined} />
      ))}
    </div>
  );
}

/** One metric line: a short mono label, a meter (or a text in its place), the value, and an optional quieter detail
 *  under the meter. */
export function Metric({ name, value, tone, detail, children }: { name: string; value: ReactNode; tone?: Tone; detail?: ReactNode; children: ReactNode }) {
  return (
    <div className={`metric${tone ? ` ${tone}` : ""}`}>
      <span className="name">{name}</span>
      <div className="track">{children}</div>
      <span className={value === DASH ? "val none" : "val"}>{value}</span>
      {detail != null && <span className="detail">{detail}</span>}
    </div>
  );
}

/** A section's heading drawn as a ruled line: an optional step number and the label on the left, an optional meta value
 *  on the right. */
export function Rule({ children, meta, step }: { children: ReactNode; meta?: ReactNode; step?: number }) {
  return (
    <h2 className="rule">
      {step != null && <b>{step}</b>}
      <span>{children}</span>
      <i aria-hidden />
      {meta != null && <span className="meta">{meta}</span>}
    </h2>
  );
}
