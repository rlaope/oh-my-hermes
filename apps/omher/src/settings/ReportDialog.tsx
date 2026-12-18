// Report a problem (BOUNDARY rule 65): a small dialog over the app that shows, before anything opens, the exact text
// that will go into the new-issue address (report.ts builds it), with a checkbox per line. Unticking a line takes it out
// of that text at once. The input trace (src/sessions/inputTrace.ts) is offered unticked, and only when it holds
// entries. Open in browser hands the address to the opener a link chip uses (rule 22); Copy puts the shown text on the
// clipboard; Cancel or Esc closes it. omher sends nothing.
//
// It opens from Settings › General's row, from the macOS app menu's Help › Report a Problem… and from the tray menu
// (src-tauri app_menu.rs / tray.rs: `menu-report-problem`, which also brings Settings › General up; the mock host gets
// `window.__omherMenuReport()` instead).
import { useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import { t, type Key } from "../i18n";
import { getStore, useStore } from "../state/store";
import { useServerMode } from "../app/remote";
import { getSessions } from "../sessions/sessions";
import { traceLines } from "../sessions/inputTrace";
import { openExternal } from "../lib/openExternal";
import { isTopDialog } from "../lib/topDialog";
import { updateHost } from "../sidebar/updater";
import { reportBody, reportLines, reportUrl, type ReportLineId, type ReportSource } from "./report";

type System = ReportSource["system"];
/** The mock host's stand-ins for what the desktop shell and Tauri answer (e2e). */
type MockReport = { version?: string; system?: System };
const mockReport = (): MockReport | undefined => (window as unknown as { __omherMockReport?: MockReport }).__omherMockReport;
const inTauri = () => "__TAURI_INTERNALS__" in window;

/** The system's name, version and CPU architecture, as the desktop shell reads them (`report_system`, no program run). */
async function reportSystem(): Promise<System> {
  if (!inTauri()) return mockReport()?.system ?? null;
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<System>("report_system").catch(() => null);
}

async function appVersion(): Promise<string | null> {
  const host = updateHost();
  if (!host) return mockReport()?.version ?? null;
  return host.version().catch(() => null);
}

// ---- open / close, from the row, the app menu and the tray --------------------------------------------------------

let open = false;
const subs = new Set<() => void>();
const setOpen = (v: boolean) => {
  open = v;
  for (const f of subs) f();
};
export const openReport = () => setOpen(true);
export const closeReport = () => setOpen(false);
export const useReportOpen = (): boolean =>
  useSyncExternalStore(
    (f) => {
      subs.add(f);
      return () => subs.delete(f);
    },
    () => open,
    () => open,
  );

/** The app menu's and the tray's item: Settings › General, with the dialog over it. */
function fromMenu(): void {
  getStore().actions.openSettings("general");
  openReport();
}

if (typeof window !== "undefined") {
  if (inTauri()) void import("@tauri-apps/api/event").then(({ listen }) => listen("menu-report-problem", fromMenu)).catch(() => {});
  else (window as unknown as { __omherMenuReport?: () => void }).__omherMenuReport = fromMenu;
}

// ---- the dialog -----------------------------------------------------------------------------------------------------

const LABEL: Record<ReportLineId, Key> = {
  version: "report.line.version",
  system: "report.line.system",
  lang: "report.line.lang",
  mode: "report.line.mode",
  clis: "report.line.clis",
  trace: "report.line.trace",
};

const FOCUSABLE = "button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex='-1'])";

export function ReportDialog({ onClose }: { onClose: () => void }) {
  const s = useStore();
  const server = useServerMode();
  const [facts, setFacts] = useState<{ version: string | null; system: System } | null>(null);
  useEffect(() => {
    let gone = false;
    void Promise.all([appVersion(), reportSystem()]).then(([version, system]) => !gone && setFacts({ version, system }));
    return () => {
      gone = true;
    };
  }, []);
  // the trace as it was when the dialog opened: the text shown is the text that goes
  const trace = useMemo(() => traceLines(), []);
  const lines = reportLines({
    version: facts?.version,
    system: facts?.system,
    lang: s.ui.lang,
    mode: server.mode,
    hermesVersion: s.hello?.hermes.version,
    agents: getSessions().getState().agents,
  });
  const [off, setOff] = useState<ReadonlySet<ReportLineId>>(() => new Set<ReportLineId>(["trace"]));
  const ticked = new Set<ReportLineId>([...lines.map((l) => l.id), ...(trace.length ? (["trace"] as const) : [])].filter((id) => !off.has(id)));
  const body = reportBody(lines, ticked, trace);
  const url = reportUrl(body);
  const toggle = (id: ReportLineId) =>
    setOff((was) => {
      const next = new Set(was);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const [copyResult, setCopyResult] = useState<"copied" | "failed" | null>(null);
  const copyAttempt = useRef(0);
  // A preview change invalidates every outstanding write, even if the same text comes back.
  useLayoutEffect(() => {
    copyAttempt.current++;
    setCopyResult(null);
  }, [body]);
  const [err, setErr] = useState("");
  const copy = async () => {
    const attempt = ++copyAttempt.current;
    setCopyResult(null);
    try {
      await navigator.clipboard.writeText(body);
      if (attempt === copyAttempt.current) setCopyResult("copied");
    } catch {
      if (attempt === copyAttempt.current) setCopyResult("failed");
    }
  };
  const go = () =>
    void openExternal(url).then(onClose, (e) => setErr(t("report.failed", { error: e instanceof Error ? e.message : String(e) })));

  const box = useRef<HTMLDivElement>(null);
  // the keyboard starts on Cancel: Enter right after opening opens nothing
  const first = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    first.current?.focus();
  }, []);
  const cancel = useRef(onClose);
  cancel.current = onClose;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // another dialog over this one has the keys (isTopDialog)
      if ((e.key !== "Escape" && e.key !== "Tab") || !isTopDialog(box.current)) return;
      // the key is this dialog's: no dialog under it acts on it too
      e.stopImmediatePropagation();
      if (e.key === "Escape") {
        e.preventDefault();
        cancel.current();
        return;
      }
      if (e.key !== "Tab" || !box.current) return;
      const els = [...box.current.querySelectorAll<HTMLElement>(FOCUSABLE)];
      if (!els.length) return;
      const at = document.activeElement;
      const inside = !!at && box.current.contains(at);
      if (e.shiftKey && (at === els[0] || !inside)) {
        e.preventDefault();
        els[els.length - 1]!.focus();
      } else if (!e.shiftKey && (at === els[els.length - 1] || !inside)) {
        e.preventDefault();
        els[0]!.focus();
      }
    };
    // the window's capture: ahead of the app's own Esc, any popover under the veil and any dialog under this one
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, []);

  const rows: { id: ReportLineId; text: string }[] = [...lines, ...(trace.length ? [{ id: "trace" as const, text: "" }] : [])];
  return createPortal(
    <div className="upd-veil" data-testid="report-veil" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div ref={box} className="upd-dlg rep-dlg" role="dialog" aria-modal="true" aria-labelledby="rep-dlg-t" aria-describedby="rep-dlg-b" data-testid="report-dialog">
        <h2 id="rep-dlg-t" className="upd-dlg-t">
          {t("report.title")}
        </h2>
        <div id="rep-dlg-b" className="upd-dlg-b">
          <p>{t("report.intro")}</p>
        </div>
        <ul className="rep-lines">
          {rows.map((l) => (
            <li key={l.id}>
              <label>
                <input type="checkbox" checked={ticked.has(l.id)} onChange={() => toggle(l.id)} data-testid={`report-line-${l.id}`} />
                <span className="rep-k">{l.id === "trace" ? t("report.line.trace", { n: trace.length }) : t(LABEL[l.id])}</span>
                {l.text && <span className="rep-v">{l.text}</span>}
                {l.id === "trace" && (
                  <span className="rep-v rep-note" data-testid="report-trace-note">
                    {t("report.traceNote")}
                  </span>
                )}
              </label>
            </li>
          ))}
        </ul>
        <div className="rep-text-k">{t("report.text")}</div>
        <pre className="rep-text" data-testid="report-body" tabIndex={0}>
          {body}
        </pre>
        {copyResult === "failed" && (
          <p className="peer-warn" role="alert">
            {t("report.copyFailed")}
          </p>
        )}
        {err && (
          <p className="peer-warn" role="alert">
            {err}
          </p>
        )}
        <div className="upd-dlg-f">
          <button ref={first} type="button" className="upd-dlg-btn" onClick={onClose} data-testid="report-cancel">
            {t("report.cancel")}
          </button>
          <button type="button" className="upd-dlg-btn" onClick={copy} data-testid="report-copy">
            {copyResult === "copied" ? t("report.copied") : t("report.copy")}
          </button>
          <button type="button" className="upd-dlg-btn primary" onClick={go} data-testid="report-go">
            {t("report.go")}
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}
