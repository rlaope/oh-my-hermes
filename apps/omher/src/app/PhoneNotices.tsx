import { useLayoutEffect, useState, useSyncExternalStore } from "react";
import { t, type Key } from "../i18n";
import { onStorageFailure } from "../lib/storage";
import { onTermSettings, retryTermSave, termSaveStatus } from "../sessions/term/settings";
import { historyClearStatus, onHistoryClearStatus, retryHistoryClear } from "../sessions/term/history";
import { CloseIcon } from "../ui";
import "./phone-notices.css";

type Notice = "history" | "storage" | "termSave";
const priority: Notice[] = ["history", "termSave", "storage"];
const LINE: Record<Notice, Key> = { history: "term.clearFailed", storage: "storage.unavailable", termSave: "term.saveFailed" };

export function AppNotices() {
  const [pending, setPending] = useState<ReadonlySet<Notice>>(new Set());
  const mark = (notice: Notice, on: boolean) => setPending((prev) => {
    if (on === prev.has(notice)) return prev;
    const next = new Set(prev);
    if (on) next.add(notice);
    else next.delete(notice);
    return next;
  });

  useLayoutEffect(() => onStorageFailure(() => mark("storage", true)), []);

  useLayoutEffect(() => {
    const check = () => mark("termSave", termSaveStatus() === "failed");
    check();
    return onTermSettings(check);
  }, []);

  const history = useSyncExternalStore(onHistoryClearStatus, historyClearStatus);
  const current = priority.find(kind => kind === "history" ? history !== "ok" : pending.has(kind));
  if (!current) return null;
  return (
    <div className="phone-notice" data-testid={current === "storage" ? "storage-notice" : current === "termSave" ? "term-save-error" : undefined}>
      <span role="status" aria-atomic="true">
        {t(current === "history" && history === "retrying" ? "term.clearing" : LINE[current])}
      </span>
      {current === "termSave" && (
        <button type="button" className="phone-notice-reload" data-testid="term-save-retry" onClick={retryTermSave}>
          {t("gate.retry")}
        </button>
      )}
      {current === "history" ? (
        <button type="button" className="phone-notice-reload" data-testid="history-clear-retry" disabled={history === "retrying"} onClick={retryHistoryClear}>
          {t("gate.retry")}
        </button>
      ) : (
        <button type="button" aria-label={t("page.close")} onClick={() => mark(current, false)}>
          <CloseIcon />
        </button>
      )}
    </div>
  );
}
