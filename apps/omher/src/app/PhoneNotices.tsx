import { useLayoutEffect, useState, useSyncExternalStore } from "react";
import { t, type Key } from "../i18n";
import { onPhoneNotice, type PhoneNotice } from "../lib/notifyClick";
import { onStorageFailure } from "../lib/storage";
import { onTermSettings, retryTermSave, termSaveStatus } from "../sessions/term/settings";
import { historyClearStatus, onHistoryClearStatus, retryHistoryClear } from "../sessions/term/history";
import { CloseIcon } from "../ui";
import { phonePage } from "./remote";
import { addTarget, noticeTarget, type NoticeTarget, type Targets } from "./recoveryNotices";
import "./phone-notices.css";

type Notice = PhoneNotice | "history" | "update" | "inputUnknown" | "closeUnknown" | "outputGap" | "storage" | "termSave";
const priority: Notice[] = ["unknown", "inputUnknown", "closeUnknown", "outputGap", "history", "downloadFailed", "fileProbeFailed", "conversationOffline", "gone", "renew", "termSave", "storage", "update"];

function noticeKey(notice: Notice): Key {
  if (notice === "fileProbeFailed") return "term.fileProbeFailed";
  if (notice === "downloadFailed") return "tmenu.downloadFailed";
  if (notice === "history") return "term.clearFailed";
  if (notice === "termSave") return "term.saveFailed";
  if (notice === "storage") return "storage.unavailable";
  if (notice === "update") return "phone.updateReady";
  if (notice === "inputUnknown" || notice === "closeUnknown" || notice === "outputGap") return `phone.${notice}`;
  return `push.${notice}`;
}

export function AppNotices() {
  const [pending, setPending] = useState(() => new Map<Notice, Targets>());
  const phone = phonePage();

  useLayoutEffect(() => {
    const show = (notice: Notice, target?: NoticeTarget) => setPending(prev => {
      const before = prev.get(notice) ?? [];
      const after = addTarget(before, target);
      return before === after ? prev : new Map(prev).set(notice, after);
    });
    const stop = onStorageFailure(() => show("storage"));
    if (!phone) return stop;
    const off = onPhoneNotice(show);
    const beforeUpdate = (event: Event) => {
      event.preventDefault();
      show("update");
    };
    const recovery = (kind: "inputUnknown" | "closeUnknown" | "outputGap") =>
      (event: Event) => show(kind, noticeTarget((event as CustomEvent<unknown>).detail));
    const inputUnknown = recovery("inputUnknown");
    const closeUnknown = recovery("closeUnknown");
    const outputGap = recovery("outputGap");
    window.addEventListener("omher-input-unknown", inputUnknown);
    window.addEventListener("omher-close-unknown", closeUnknown);
    window.addEventListener("omher-output-gap", outputGap);
    window.addEventListener("omher-before-update", beforeUpdate);
    return () => {
      window.removeEventListener("omher-input-unknown", inputUnknown);
      window.removeEventListener("omher-close-unknown", closeUnknown);
      window.removeEventListener("omher-output-gap", outputGap);
      window.removeEventListener("omher-before-update", beforeUpdate);
      off();
      stop();
    };
  }, [phone]);

  useLayoutEffect(() => {
    const check = () => {
      const failed = termSaveStatus() === "failed";
      setPending(prev => {
        if (failed === prev.has("termSave")) return prev;
        const next = new Map(prev);
        if (failed) next.set("termSave", [undefined]);
        else next.delete("termSave");
        return next;
      });
    };
    check();
    return onTermSettings(check);
  }, []);

  const history = useSyncExternalStore(onHistoryClearStatus, historyClearStatus);
  const current = priority.find(kind => kind === "history" ? history !== "ok" : pending.has(kind));
  const target = current && pending.get(current)?.[0];
  const dismiss = () => setPending(prev => {
    if (!current) return prev;
    const next = new Map(prev);
    const rest = prev.get(current)?.slice(1);
    if (rest?.length) next.set(current, rest);
    else next.delete(current);
    return next;
  });

  if (!phone && !current) return null;
  return (
    <div className={current ? "phone-notice" : undefined} data-testid={current === "storage" ? "storage-notice" : current === "termSave" ? "term-save-error" : undefined}>
      <span role="status" aria-atomic="true">
        {target && <><strong>
          {typeof target.key === "string"
            ? t("phone.noticeSession", { n: target.key.slice(1) })
            : t("phone.noticePane", { n: target.key })}
          {target.name && <> · <bdi>{target.name}</bdi></>}
        </strong><br /></>}
        {current && t(current === "history" && history === "retrying" ? "term.clearing" : noticeKey(current))}
      </span>
      {current === "termSave" && (
        <button type="button" className="phone-notice-reload" data-testid="term-save-retry" onClick={retryTermSave}>
          {t("gate.retry")}
        </button>
      )}
      {current === "update" && (
        <button type="button" className="phone-notice-reload" onClick={() => location.reload()}>
          {t("wr.reload")}
        </button>
      )}
      {current === "history" ? (
        <button type="button" className="phone-notice-reload" data-testid="history-clear-retry" disabled={history === "retrying"} onClick={retryHistoryClear}>
          {t("gate.retry")}
        </button>
      ) : current && (
        <button type="button" aria-label={t(current === "update" ? "upd.later" : "page.close")} onClick={dismiss}>
          <CloseIcon />
        </button>
      )}
    </div>
  );
}
