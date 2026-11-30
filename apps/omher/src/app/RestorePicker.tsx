// The restore question after an unclean end (restoreAsk.ts): one card over the app listing the saved TERMINALS rows
// by folder, each with its agent, name, program, what it does when it comes back and when its terminal last printed
// (the time its kept history was last written, rule 26; nothing when there is none). Ticked rows come back on
// Restore selected; Restore all brings every row; Start fresh brings none; the rows not brought back go after the
// undo window closing a row has, with Undo bringing the card back for them; Decide later
// leaves it as a Needs-you entry. Keyboard: ↑ ↓ Home End move between rows, Space ticks, Enter restores what is
// ticked, Esc decides later; Tab stays inside the card.
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { t, type Key } from "../i18n";
import { AgentMark } from "../sessions/AgentMark";
import { tildePath, type AgentId } from "../sessions/agents";
import { getHost } from "../sessions/host";
import { isTopDialog } from "../lib/topDialog";
import { useSessions } from "../sessions/sessions";
import { ageOf } from "../sessions/SessionsSection";
import { historyOn } from "../sessions/term/history";
import { byFolder, pickKey, type PickRow, type RowKind } from "./lastEnd";
import { later as leave, restoreRows, setTicks, startFresh, undoGone, useRestoreAsk, type AskView } from "./restoreAsk";
import "./restorePicker.css";

const KIND_TEXT: Record<RowKind, Key> = {
  resume: "restore.kind.resume",
  again: "restore.kind.again",
  paused: "restore.kind.paused",
  ended: "restore.kind.ended",
};

/** Decide later: the card closes and the keyboard goes to the Needs-you strip that now holds the question. */
function later(): void {
  leave();
  requestAnimationFrame(() => document.querySelector<HTMLElement>("[data-testid=needs-strip]")?.focus());
}

const FOCUSABLE = "button:not([disabled]), [tabindex]:not([tabindex='-1'])";

/** When each row's terminal last printed: its kept history's time (seconds), read once; none when history is off. */
function usePrinted(rows: PickRow[]): Map<string, number> {
  const [at, setAt] = useState(() => new Map<string, number>());
  useEffect(() => {
    if (!historyOn()) return;
    let live = true;
    const host = getHost();
    void Promise.all(rows.map(async (r) => [r.id, (await host.historyRead(r.id).catch(() => null))?.at] as const)).then((got) => {
      if (live) setAt(new Map(got.filter((g): g is readonly [string, number] => typeof g[1] === "number" && g[1] > 0)));
    });
    return () => {
      live = false;
    };
  }, [rows]);
  return at;
}

function Card({ v }: { v: AskView }) {
  const ss = useSessions();
  const box = useRef<HTMLDivElement>(null);
  const groups = byFolder(v.rows);
  const flat = groups.flatMap((g) => g.rows);
  const [focus, setFocus] = useState(0);
  const printed = usePrinted(v.rows);
  const ticked = v.ticks;
  const count = flat.filter((r) => ticked.has(r.id)).length;
  // the first row has the keyboard when the card opens
  useEffect(() => {
    box.current?.querySelector<HTMLElement>(".rp-row")?.focus();
  }, []);
  useEffect(() => {
    box.current?.querySelectorAll<HTMLElement>(".rp-row")[focus]?.focus();
  }, [focus]);
  // Esc anywhere in the card decides later; Tab stays inside (capture: ahead of the app's own Esc)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // another dialog over the card has the keys
      if (!isTopDialog(box.current)) return;
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopImmediatePropagation();
        later();
        return;
      }
      if (e.key !== "Tab" || !box.current) return;
      const els = [...box.current.querySelectorAll<HTMLElement>(FOCUSABLE)];
      if (!els.length) return;
      const at = document.activeElement;
      const inside = !!at && box.current.contains(at);
      if (e.shiftKey && (at === els[0] || !inside)) {
        e.preventDefault();
        els[els.length - 1].focus();
      } else if (!e.shiftKey && (at === els[els.length - 1] || !inside)) {
        e.preventDefault();
        els[0].focus();
      }
    };
    document.addEventListener("keydown", onKey, true);
    return () => document.removeEventListener("keydown", onKey, true);
  }, []);
  const toggle = (id: string) => {
    const next = new Set(ticked);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setTicks(next);
  };
  const lines = [t("restore.body")];
  if (v.ask.from) lines.push(t("restore.updated", { version: v.ask.from }));
  return createPortal(
    <div className="upd-veil" data-testid="restore-veil">
      <div ref={box} className="upd-dlg rp-dlg" role="dialog" aria-modal="true" aria-labelledby="rp-t" aria-describedby="rp-b" data-testid="restore-picker">
        <h2 id="rp-t" className="upd-dlg-t">
          {t("restore.title")}
        </h2>
        <div id="rp-b" className="upd-dlg-b">
          {lines.map((l) => (
            <p key={l}>{l}</p>
          ))}
          {v.ask.loop && (
            <p className="rp-loop" data-testid="restore-loop">
              {t("restore.loop")}
            </p>
          )}
        </div>
        <div
          className="rp-list"
          role="group"
          aria-label={t("restore.list")}
          data-testid="restore-list"
          onKeyDown={(e) => {
            const got = pickKey(e.key, focus, ticked, flat);
            if (!got) return;
            e.preventDefault();
            e.stopPropagation();
            if (got.act === "later") return later();
            if (got.act === "selected") return count > 0 ? restoreRows(ticked) : undefined;
            setTicks(got.ticked);
            setFocus(got.focus);
          }}
        >
          {groups.map((g) => (
            <div key={g.cwd} className="rp-group" role="group" aria-label={tildePath(g.cwd, ss.home)}>
              <div className="rp-folder" title={g.cwd} data-testid="restore-folder">
                {tildePath(g.cwd, ss.home)}
              </div>
              {g.rows.map((r) => {
                const i = flat.indexOf(r);
                const on = ticked.has(r.id);
                const at = printed.get(r.id);
                return (
                  <div
                    key={r.id}
                    role="checkbox"
                    aria-checked={on}
                    tabIndex={i === focus ? 0 : -1}
                    className={`rp-row${on ? " on" : ""}`}
                    data-testid={`restore-row-${r.id}`}
                    data-kind={r.kind}
                    onClick={() => {
                      setFocus(i);
                      toggle(r.id);
                    }}
                  >
                    <span className="rp-box" aria-hidden="true" />
                    <span className="rp-mark" aria-hidden="true">
                      <AgentMark agent={(r.fg ?? r.agent) as AgentId} size={14} />
                    </span>
                    <span className="rp-m">
                      <span className="rp-n">{r.title}</span>
                      <span className="rp-as">
                        <span className="rp-prog">{r.program}</span>
                        {" · "}
                        <span data-testid="restore-kind">{t(KIND_TEXT[r.kind])}</span>
                        {at !== undefined && (
                          <span data-testid="restore-printed">
                            {" · "}
                            {t("restore.printed", { age: ageOf(at) })}
                          </span>
                        )}
                      </span>
                    </span>
                  </div>
                );
              })}
            </div>
          ))}
        </div>
        <div className="upd-dlg-f rp-f">
          <button type="button" className="upd-dlg-btn rp-later" onClick={later} data-testid="restore-later">
            {t("restore.later")}
          </button>
          <button type="button" className="upd-dlg-btn" onClick={startFresh} data-testid="restore-fresh">
            {t("restore.fresh")}
          </button>
          <button type="button" className="upd-dlg-btn" onClick={() => restoreRows("all")} data-testid="restore-all">
            {t("restore.all")}
          </button>
          <button type="button" className="upd-dlg-btn primary" disabled={count === 0} onClick={() => restoreRows(ticked)} data-testid="restore-selected">
            {t("restore.selected", { n: count })}
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}

/** The rows not brought back: "Started fresh" (or how many were not restored), the seconds left and Undo, as a closed
 *  row's toast. */
function GoneToast({ until, fresh, n }: { until: number; fresh: boolean; n: number }) {
  const [, setTick] = useState(0);
  useEffect(() => {
    const id = setInterval(() => setTick((n) => n + 1), 1000);
    return () => clearInterval(id);
  }, []);
  const left = Math.max(1, Math.ceil((until - Date.now()) / 1000));
  return createPortal(
    <div className="ss-toasts" role="status" aria-live="polite" data-testid="restore-fresh-toast">
      <div className="ss-toast">
        <span className="ss-toast-t">{fresh ? t("restore.freshToast") : t("restore.goneToast", { n })}</span>
        <span className="ss-toast-s">{t("ss.closedLeft", { n: left })}</span>
        <button type="button" className="ss-toast-undo" onClick={undoGone} data-testid="restore-fresh-undo">
          {t("ss.undo")}
        </button>
      </div>
    </div>,
    document.body,
  );
}

export function RestorePicker() {
  const v = useRestoreAsk();
  if (!v || typeof document === "undefined") return null;
  if (v.open) return <Card v={v} />;
  if (v.goneUntil !== null) return <GoneToast until={v.goneUntil} fresh={v.fresh} n={v.rows.length} />;
  return null;
}
