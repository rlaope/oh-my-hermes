// Subscription usage at the bottom of the sidebar: one agent mark per CLI the person uses, with a ring that
// fills to the larger of its windows (only when the CLI's own files give a %; no % means no ring at all). Hover
// or click opens a card pointing at its mark, with each window. Read-only: the numbers come from `usage.read`,
// refreshed every minute.
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import type { ApiUsageProvider, UsageProvider } from "../lib/protocol";
import { getStore, useStore } from "../state/store";
import { AgentIcon } from "../ui";
import { t } from "../i18n";
import {
  API_METER_ID,
  MAX_INLINE_SLOTS,
  MORE_METER_ID,
  PROVIDER_NAME,
  accountRow,
  activityRows,
  apiProviderRows,
  apiSummary,
  applyUsagePrefs,
  availableUsageSlots,
  meterDot,
  meterLabel,
  overflowDot,
  overflowRow,
  partitionUsageMeters,
  planText,
  ringLevel,
  stateText,
  topPercent,
  windowRow,
  type UsageMeter,
} from "./usageFormat";
import { useUsagePrefs } from "./usagePrefs";
import { useHoverCards } from "./hoverCards";

const REFRESH_MS = 60_000;
const R = 11.5;
const C = 2 * Math.PI * R;

type OpenState =
  | { kind: "meter"; id: string; pinned: boolean }
  | { kind: "more"; pinned: boolean; detailId?: string };

function ApiKeyIcon() {
  return (
    <svg className="usage-mark" width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="5.5" cy="10.5" r="3" />
      <path d="M7.8 8.2 13.5 2.5M11.2 4.8l1.8 1.8M12.8 3.2l1.2 1.2" />
    </svg>
  );
}

function BackIcon() {
  return (
    <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M10 3.5 5.5 8l4.5 4.5" />
    </svg>
  );
}

function ChevronIcon() {
  return (
    <svg className="uc-item-chev" width="11" height="11" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M6 3.5 10.5 8 6 12.5" />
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

function Card({ p, now, caret, onBack }: { p: UsageProvider; now: number; caret: number; onBack?: () => void }) {
  const plan = planText(p.plan);
  const sourceBadge = p.source === "ocx" ? "OpenCodex" : "";
  const headSub = [plan, sourceBadge].filter(Boolean).join(" · ");
  const hasActivityOnly = p.windows.length === 0 && Boolean(p.activity);
  const hasExtraActivity = p.windows.length > 0 && Boolean(p.activity);
  const showAccounts = Boolean(p.accounts && (p.accounts.length > 1 || (p.source === "ocx" && p.accounts.length > 0)));
  return (
    <div className="usage-card ui-pop ui-pop-top ui-pop-left" role="dialog" aria-label={t("use.card", { name: PROVIDER_NAME[p.id] ?? p.id })}
      style={{ "--caret": `${caret}px` } as CSSProperties} data-testid="usage-card">
      <div className="uc-head">
        {onBack && (
          <button type="button" className="uc-back" onClick={onBack} aria-label={t("use.back")} data-testid="usage-back">
            <BackIcon />
          </button>
        )}
        <AgentIcon id={p.id} size={14} />
        <b>{PROVIDER_NAME[p.id] ?? p.id}</b>
        {/* nothing to show: the state takes the plan's place, so the card stays one line */}
        {hasActivityOnly ? (
          <span className="uc-plan uc-model" title={p.activity?.model ?? undefined} data-testid="usage-model">
            {p.activity?.model || t("use.localActivity")}
          </span>
        ) : p.windows.length === 0 ? (
          <span className="uc-plan" data-testid="usage-empty">{headSub ? `${headSub} · ${stateText(p)}` : stateText(p)}</span>
        ) : (
          headSub && <span className="uc-plan">{headSub}</span>
        )}
      </div>
      {hasActivityOnly && p.activity ? (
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
      {hasExtraActivity && p.activity && (
        <div className="uc-accts" data-testid="usage-activity-extra">
          <div className="uc-ah">{p.activity.model || t("use.localActivity")}</div>
          {activityRows(p.activity).map(([label, detail], i) => (
            <div className="uc-a" key={i} data-testid="usage-activity">
              <span className="uc-who">{label}</span>
              <span className="uc-state">{detail}</span>
            </div>
          ))}
        </div>
      )}
      {showAccounts && p.accounts && (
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

function ApiCard({ providers, caret, onBack }: { providers: ApiUsageProvider[]; caret: number; onBack?: () => void }) {
  const summary = apiSummary(providers);
  const rows = apiProviderRows(providers);
  return (
    <div className="usage-card ui-pop ui-pop-top ui-pop-left" role="dialog" aria-label={t("use.apiTitle")}
      style={{ "--caret": `${caret}px` } as CSSProperties} data-testid="usage-card">
      <div className="uc-head">
        {onBack && (
          <button type="button" className="uc-back" onClick={onBack} aria-label={t("use.back")} data-testid="usage-back">
            <BackIcon />
          </button>
        )}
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

function MoreCard({ items, caret, onSelect }: { items: readonly UsageMeter[]; caret: number; onSelect: (id: string) => void }) {
  return (
    <div
      className="usage-card ui-pop ui-pop-top ui-pop-left"
      role="dialog"
      aria-label={t("use.moreLabel", { n: items.length })}
      style={{ "--caret": `${caret}px` } as CSSProperties}
      data-testid="usage-card"
      data-view="more"
    >
      <div className="uc-head">
        <b>{t("use.moreTitle")}</b>
        <span className="uc-plan">{t("use.moreCount", { n: items.length })}</span>
      </div>
      <div className="uc-list">
        {items.map((m) => {
          const row = overflowRow(m);
          return (
            <button
              key={m.id}
              type="button"
              className="uc-item"
              data-testid="usage-more-item"
              data-meter={m.id}
              onClick={() => onSelect(m.id)}
            >
              <span className="uc-item-i" aria-hidden="true">
                {m.kind === "api" ? <ApiKeyIcon /> : <AgentIcon id={m.id} size={14} />}
              </span>
              <span className="uc-item-m">
                <span className="uc-item-top">
                  <span className="uc-item-name">{row.name}</span>
                  <span className={`uc-item-v tone-${row.tone}`} title={row.value}>{row.value}</span>
                </span>
                {row.sub && <span className="uc-item-sub" title={row.sub}>{row.sub}</span>}
                {row.pct !== null && row.level && (
                  <span className="uc-bar uc-item-bar" aria-hidden="true">
                    <i className={`lv-${row.level}`} style={{ width: `${row.pct}%` }} />
                  </span>
                )}
              </span>
              <ChevronIcon />
            </button>
          );
        })}
      </div>
    </div>
  );
}

export function Usage() {
  const conn = useStore().conn;
  const prefs = useUsagePrefs();
  const sourcesKey = JSON.stringify(prefs.sources);
  const [rawProviders, setRawProviders] = useState<UsageProvider[]>([]);
  const [rawApiProviders, setRawApiProviders] = useState<ApiUsageProvider[]>([]);
  const [open, setOpen] = useState<OpenState | null>(null);
  const [maxSlots, setMaxSlots] = useState<number>(MAX_INLINE_SLOTS);
  const [measuredCaret, setMeasuredCaret] = useState(0);
  const [now, setNow] = useState(() => Date.now() / 1000);
  const ref = useRef<HTMLDivElement>(null);
  const marks = useRef(new Map<string, HTMLButtonElement>());
  const activeAnchorRef = useRef<string | undefined>(undefined);
  const reqIdRef = useRef(0);
  const { providers, apiProviders } = applyUsagePrefs(rawProviders, rawApiProviders, prefs);
  const hasAny = providers.length > 0 || apiProviders.length > 0;

  const load = useCallback(() => {
    const id = ++reqIdRef.current;
    const src = Object.keys(prefs.sources).length > 0 ? prefs.sources : undefined;
    getStore()
      .actions.usage(src)
      .then(
        (r) => {
          if (id !== reqIdRef.current) return;
          setRawProviders(r.providers ?? []);
          setRawApiProviders(r.api_providers ?? []);
          setNow(Date.now() / 1000);
        },
        () => undefined, // bridge not up yet: the next tick or reconnect tries again
      );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sourcesKey]);

  useEffect(() => {
    if (conn !== "open") return;
    load();
    const h = setInterval(load, REFRESH_MS);
    const off = getStore().actions.onBridgeEvent((ev) => {
      if (ev.event === "accounts.update") load();
    });
    return () => {
      reqIdRef.current += 1;
      clearInterval(h);
      off();
    };
  }, [conn, load]);

  const { inline, overflow } = partitionUsageMeters(providers, apiProviders, maxSlots, prefs.order);
  const moreDot = overflowDot(overflow);
  const inlineIds = new Set(inline.map((m) => m.id));
  const overflowIds = new Set(overflow.map((m) => m.id));

  let activeAnchor: string | undefined;
  let showMoreList = false;
  let detailId: string | undefined;
  let showBack = false;

  if (open?.kind === "more") {
    if (overflow.length > 0) {
      activeAnchor = MORE_METER_ID;
      if (open.detailId && (overflowIds.has(open.detailId) || inlineIds.has(open.detailId))) {
        detailId = open.detailId;
        showBack = true;
      } else {
        showMoreList = true;
      }
    } else if (open.detailId && inlineIds.has(open.detailId)) {
      activeAnchor = open.detailId;
      detailId = open.detailId;
    }
  } else if (open?.kind === "meter") {
    if (inlineIds.has(open.id)) {
      activeAnchor = open.id;
      detailId = open.id;
    } else if (overflow.length > 0 && overflowIds.has(open.id)) {
      activeAnchor = MORE_METER_ID;
      detailId = open.id;
      showBack = true;
    }
  }

  activeAnchorRef.current = activeAnchor;
  const isPinned = Boolean(open?.pinned && activeAnchor);
  // Settings › General › Sidebar › "Show details on hover": off, a card opens only on a click (pinned)
  const peek = useHoverCards() && !isPinned;

  useEffect(() => {
    if (open && !activeAnchor) setOpen(null);
  }, [open, activeAnchor]);

  useLayoutEffect(() => {
    if (!hasAny) return;
    const el = ref.current;
    const row = el?.parentElement;
    if (!el || !row) return;
    const measure = () => {
      let navRight = 0;
      for (const child of Array.from(row.children)) {
        if (child === el || !(child instanceof HTMLElement)) continue;
        navRight = Math.max(navRight, child.offsetLeft + child.offsetWidth);
      }
      const padRight = parseFloat(getComputedStyle(row).paddingRight) || 0;
      const next = availableUsageSlots(row.clientWidth, navRight, padRight);
      setMaxSlots((prev) => (prev === next ? prev : next));
      const anchor = activeAnchorRef.current;
      if (anchor) {
        const anchorBtn = marks.current.get(anchor);
        if (anchorBtn) {
          const caretNext = anchorBtn.offsetLeft + anchorBtn.offsetWidth / 2;
          setMeasuredCaret((prev) => (Math.abs(prev - caretNext) < 0.25 ? prev : caretNext));
        }
      }
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(row);
    return () => ro.disconnect();
  }, [hasAny]);

  useEffect(() => {
    if (!activeAnchor) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(null);
    };
    document.addEventListener("keydown", onKey);
    const onDown = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(null);
    };
    if (isPinned) document.addEventListener("mousedown", onDown);
    return () => {
      document.removeEventListener("keydown", onKey);
      if (isPinned) document.removeEventListener("mousedown", onDown);
    };
  }, [activeAnchor, isPinned]);

  useLayoutEffect(() => {
    if (!activeAnchor) return;
    const btn = marks.current.get(activeAnchor);
    if (!btn) return;
    const next = btn.offsetLeft + btn.offsetWidth / 2;
    setMeasuredCaret((prev) => (Math.abs(prev - next) < 0.25 ? prev : next));
  }, [activeAnchor, maxSlots, inline.length, overflow.length]);

  if (!hasAny) return null;

  const showApi = detailId === API_METER_ID && apiProviders.length > 0;
  const shown = showApi ? undefined : detailId ? providers.find((p) => p.id === detailId) : undefined;
  // the caret points at the middle of the open mark, measured from the card's own left edge (the card spans the
  // footer row the marks sit in: both are placed against it)
  const btn = activeAnchor ? marks.current.get(activeAnchor) : undefined;
  const caret = btn ? btn.offsetLeft + btn.offsetWidth / 2 : measuredCaret;
  const backToMore = showBack ? () => setOpen({ kind: "more", pinned: true }) : undefined;

  return (
    <div
      className="usage"
      ref={ref}
      data-testid="usage"
      onMouseLeave={() => !isPinned && setOpen(null)}
      onBlur={(e) => {
        if (!isPinned && !e.currentTarget.contains(e.relatedTarget as Node | null)) setOpen(null);
      }}
    >
      {inline.map((m) => {
        if (m.kind === "api") {
          const isActive = activeAnchor === API_METER_ID;
          return (
            <button
              key={API_METER_ID}
              ref={(el) => {
                if (el) marks.current.set(API_METER_ID, el);
                else marks.current.delete(API_METER_ID);
              }}
              type="button"
              className={`usage-m usage-api${isActive ? " on" : ""}`}
              data-testid="usage-api"
              aria-label={apiSummary(apiProviders).meterLabel}
              aria-expanded={isActive}
              onMouseEnter={() => peek && setOpen({ kind: "meter", id: API_METER_ID, pinned: false })}
              onFocus={() => peek && setOpen({ kind: "meter", id: API_METER_ID, pinned: false })}
              onClick={() =>
                setOpen(activeAnchor === API_METER_ID && isPinned ? null : { kind: "meter", id: API_METER_ID, pinned: true })
              }
            >
              <ApiKeyIcon />
            </button>
          );
        }
        const p = m.provider;
        const isActive = activeAnchor === p.id;
        return (
          <button
            key={p.id}
            ref={(el) => {
              if (el) marks.current.set(p.id, el);
              else marks.current.delete(p.id);
            }}
            type="button"
            className={`usage-m${isActive ? " on" : ""}`}
            data-testid={`usage-${p.id}`}
            data-state={p.state}
            aria-label={meterLabel(p)}
            aria-expanded={isActive}
            onMouseEnter={() => peek && setOpen({ kind: "meter", id: p.id, pinned: false })}
            onFocus={() => peek && setOpen({ kind: "meter", id: p.id, pinned: false })}
            onClick={() =>
              setOpen(activeAnchor === p.id && isPinned ? null : { kind: "meter", id: p.id, pinned: true })
            }
          >
            <Ring p={p} />
            <AgentIcon id={p.id} size={14} className="usage-mark" />
            {meterDot(p) && <span className={`usage-dot st-${meterDot(p)}`} aria-hidden="true" />}
          </button>
        );
      })}
      {overflow.length > 0 && (
        <button
          key={MORE_METER_ID}
          ref={(el) => {
            if (el) marks.current.set(MORE_METER_ID, el);
            else marks.current.delete(MORE_METER_ID);
          }}
          type="button"
          className={`usage-m usage-more${activeAnchor === MORE_METER_ID ? " on" : ""}`}
          data-testid="usage-more"
          aria-label={t("use.moreLabel", { n: overflow.length })}
          aria-expanded={activeAnchor === MORE_METER_ID}
          onMouseEnter={() => peek && setOpen({ kind: "more", pinned: false })}
          onFocus={() => peek && setOpen({ kind: "more", pinned: false })}
          onClick={() => setOpen(activeAnchor === MORE_METER_ID && isPinned ? null : { kind: "more", pinned: true })}
        >
          <span className="usage-more-n">+{overflow.length}</span>
          {moreDot && <span className={`usage-dot st-${moreDot}`} aria-hidden="true" />}
        </button>
      )}
      {showMoreList && (
        <MoreCard
          items={overflow}
          caret={caret}
          onSelect={(id) => setOpen({ kind: "more", pinned: true, detailId: id })}
        />
      )}
      {shown && <Card p={shown} now={now} caret={caret} onBack={backToMore} />}
      {showApi && <ApiCard providers={apiProviders} caret={caret} onBack={backToMore} />}
    </div>
  );
}
