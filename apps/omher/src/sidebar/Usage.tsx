// Subscription usage at the bottom of the sidebar: one agent mark per CLI the person uses, with a ring that
// fills to the larger of its windows (only when the CLI's own files give a %; no % means no ring at all). Hover
// or click opens a card pointing at its mark, with each window. Read-only: the numbers come from `usage.read`,
// refreshed every minute.
import { useCallback, useEffect, useRef, useState, type CSSProperties } from "react";
import type { ApiUsageProvider, UsageProvider } from "../lib/protocol";
import { getStore, useStore } from "../state/store";
import { AgentIcon } from "../ui";
import { t } from "../i18n";
import {
  PROVIDER_NAME,
  accountRow,
  activityRows,
  apiProviderRows,
  apiSummary,
  meterDot,
  meterLabel,
  planText,
  ringLevel,
  stateText,
  topPercent,
  windowRow,
} from "./usageFormat";

const REFRESH_MS = 60_000;
const API_METER_ID = "__api__";
const R = 11.5;
const C = 2 * Math.PI * R;

function ApiKeyIcon() {
  return (
    <svg className="usage-mark" width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="5.5" cy="10.5" r="3" />
      <path d="M7.8 8.2 13.5 2.5M11.2 4.8l1.8 1.8M12.8 3.2l1.2 1.2" />
    </svg>
  );
}

/** The usage ring (also used per account in Settings › Accounts). Nothing at all when the source gave no %:
 *  an empty track would read as a reading of zero. */
export function Ring({ p }: { p: UsageProvider }) {
  const pct = topPercent(p);
  if (pct === null) return null;
  const fill = Math.max(0, Math.min(100, pct));
  return (
    <svg className="usage-ring" width="26" height="26" viewBox="0 0 26 26" aria-hidden="true">
      <circle cx="13" cy="13" r={R} className="usage-track" />
      {fill > 0 && (
        <circle cx="13" cy="13" r={R} className={`usage-fill lv-${ringLevel(pct)}`} strokeDasharray={`${(fill / 100) * C} ${C}`}
          transform="rotate(-90 13 13)" data-testid="usage-fill" />
      )}
    </svg>
  );
}

function Card({ p, now, caret }: { p: UsageProvider; now: number; caret: number }) {
  const plan = planText(p.plan);
  const hasActivity = p.windows.length === 0 && Boolean(p.activity);
  return (
    <div className="usage-card ui-pop ui-pop-top ui-pop-left" role="dialog" aria-label={t("use.card", { name: PROVIDER_NAME[p.id] ?? p.id })}
      style={{ "--caret": `${caret}px` } as CSSProperties} data-testid="usage-card">
      <div className="uc-head">
        <AgentIcon id={p.id} size={14} />
        <b>{PROVIDER_NAME[p.id] ?? p.id}</b>
        {/* nothing to show: the state takes the plan's place, so the card stays one line */}
        {hasActivity ? (
          <span className="uc-plan uc-model" title={p.activity?.model ?? undefined} data-testid="usage-model">
            {p.activity?.model || t("use.localActivity")}
          </span>
        ) : p.windows.length === 0 ? (
          <span className="uc-plan" data-testid="usage-empty">{plan ? `${plan} · ${stateText(p)}` : stateText(p)}</span>
        ) : (
          plan && <span className="uc-plan">{plan}</span>
        )}
      </div>
      {hasActivity && p.activity ? (
        activityRows(p.activity).map(([label, detail], i) => (
          <div className="uc-w uc-act" key={i} data-testid="usage-activity">
            <div className="uc-r1">
              <span className="uc-label">{label}</span>
              <span className="uc-pct">{detail}</span>
            </div>
          </div>
        ))
      ) : p.windows.length === 0 ? null : (
        p.windows.map((w, i) => {
          const [label, pct, note] = windowRow(p, w, now);
          const level = pct ? ringLevel(w.used_percent!) : null;
          return (
            <div className={`uc-w${pct ? "" : " no-pct"}`} key={i} data-testid="usage-window">
              <div className="uc-r1">
                <span className="uc-label">{label}</span>
                {pct ? <span className="uc-pct">{pct}</span> : <span className={`uc-state st-${p.state}`}>{note}</span>}
              </div>
              {pct && (
                <div className="uc-bar" aria-hidden="true">
                  <i className={`lv-${level}`} style={{ width: `${Math.max(0, Math.min(100, w.used_percent!))}%` }} />
                </div>
              )}
              {pct && note && <div className="uc-note">{note}</div>}
            </div>
          );
        })
      )}
      {p.accounts && p.accounts.length > 1 && (
        <div className="uc-accts" data-testid="usage-accounts">
          <div className="uc-ah">{t("use.logins", { n: p.accounts.length })}</div>
          {p.accounts.map((a, i) => {
            const [who, what] = accountRow(a, now);
            return (
              <div className="uc-a" key={i} data-testid="usage-account" data-source={a.source} data-state={a.state}>
                <span className="uc-who" title={who}>{who}</span>
                <span className={`uc-state st-${a.state}`}>{what}</span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

function ApiCard({ providers, caret }: { providers: ApiUsageProvider[]; caret: number }) {
  const summary = apiSummary(providers);
  const rows = apiProviderRows(providers);
  return (
    <div className="usage-card ui-pop ui-pop-top ui-pop-left" role="dialog" aria-label={t("use.apiTitle")}
      style={{ "--caret": `${caret}px` } as CSSProperties} data-testid="usage-card">
      <div className="uc-head">
        <ApiKeyIcon />
        <b>{t("use.apiTitle")}</b>
        <span className="uc-plan" data-testid="usage-api-total">{summary.headerTotal}</span>
      </div>
      {rows.map((r) => (
        <div className="uc-w" key={r.provider} data-testid="usage-api-row" data-provider={r.provider}>
          <div className="uc-r1">
            <span className="uc-label">{r.name}</span>
            <span className="uc-pct">{r.primary}</span>
          </div>
          {r.barPct > 0 && (
            <div className="uc-bar" aria-hidden="true">
              <i style={{ width: `${r.barPct}%` }} />
            </div>
          )}
          <div className="uc-note">{r.note}</div>
        </div>
      ))}
    </div>
  );
}

export function Usage() {
  const conn = useStore().conn;
  const [providers, setProviders] = useState<UsageProvider[]>([]);
  const [apiProviders, setApiProviders] = useState<ApiUsageProvider[]>([]);
  const [open, setOpen] = useState<{ id: string; pinned: boolean } | null>(null);
  const [now, setNow] = useState(() => Date.now() / 1000);
  const ref = useRef<HTMLDivElement>(null);
  const marks = useRef(new Map<string, HTMLButtonElement>());

  const load = useCallback(() => {
    getStore()
      .actions.usage()
      .then(
        (r) => {
          setProviders(r.providers ?? []);
          setApiProviders(r.api_providers ?? []);
          setNow(Date.now() / 1000);
        },
        () => undefined, // bridge not up yet: the next tick or reconnect tries again
      );
  }, []);

  useEffect(() => {
    if (conn !== "open") return;
    load();
    const h = setInterval(load, REFRESH_MS);
    return () => clearInterval(h);
  }, [conn, load]);

  useEffect(() => {
    if (!open?.pinned) return;
    const onDown = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(null);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(null);
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open?.pinned]);

  if (providers.length === 0 && apiProviders.length === 0) return null;
  const showApi = open?.id === API_METER_ID && apiProviders.length > 0;
  const shown = showApi ? undefined : providers.find((p) => p.id === open?.id);
  const openKey = showApi ? API_METER_ID : shown?.id;
  // the caret points at the middle of the open mark, measured from the card's own left edge (the card spans the
  // footer row the marks sit in: both are placed against it)
  const btn = openKey ? marks.current.get(openKey) : undefined;
  const caret = btn ? btn.offsetLeft + btn.offsetWidth / 2 : 0;
  return (
    <div className="usage" ref={ref} data-testid="usage" onMouseLeave={() => !open?.pinned && setOpen(null)}>
      {providers.map((p) => (
        <button
          key={p.id}
          ref={(el) => {
            if (el) marks.current.set(p.id, el);
            else marks.current.delete(p.id);
          }}
          type="button"
          className={`usage-m${open?.id === p.id ? " on" : ""}`}
          data-testid={`usage-${p.id}`}
          data-state={p.state}
          aria-label={meterLabel(p)}
          aria-expanded={open?.id === p.id}
          onMouseEnter={() => !open?.pinned && setOpen({ id: p.id, pinned: false })}
          onFocus={() => !open?.pinned && setOpen({ id: p.id, pinned: false })}
          onClick={() => setOpen((o) => (o?.id === p.id && o.pinned ? null : { id: p.id, pinned: true }))}
        >
          <Ring p={p} />
          <AgentIcon id={p.id} size={14} className="usage-mark" />
          {meterDot(p) && <span className={`usage-dot st-${meterDot(p)}`} aria-hidden="true" />}
        </button>
      ))}
      {apiProviders.length > 0 && (
        <button
          key={API_METER_ID}
          ref={(el) => {
            if (el) marks.current.set(API_METER_ID, el);
            else marks.current.delete(API_METER_ID);
          }}
          type="button"
          className={`usage-m usage-api${showApi ? " on" : ""}`}
          data-testid="usage-api"
          aria-label={apiSummary(apiProviders).meterLabel}
          aria-expanded={showApi}
          onMouseEnter={() => !open?.pinned && setOpen({ id: API_METER_ID, pinned: false })}
          onFocus={() => !open?.pinned && setOpen({ id: API_METER_ID, pinned: false })}
          onClick={() => setOpen((o) => (o?.id === API_METER_ID && o.pinned ? null : { id: API_METER_ID, pinned: true }))}
        >
          <ApiKeyIcon />
        </button>
      )}
      {shown && <Card p={shown} now={now} caret={caret} />}
      {showApi && <ApiCard providers={apiProviders} caret={caret} />}
    </div>
  );
}
