import { useEffect, useState } from "react";
import { onPhoneNotice } from "../lib/notifyClick";
import { onStorageFailure } from "../lib/storage";
import { t, type Key } from "../i18n";
import { CloseIcon } from "../ui";

/** The person pressed something that is only on the computer. */
export const ON_COMPUTER = "omher-phone-on-computer";

/** One line over the page: a notification that could not be answered, a new version, storage the browser refused. */
export function PhoneNotice() {
  const [shown, setShown] = useState<Key[]>([]);
  useEffect(() => {
    const show = (key: Key) => setShown((prev) => (prev.includes(key) ? prev : [...prev, key]));
    const offs = [
      onStorageFailure(() => show("storage.unavailable")),
      onPhoneNotice((n) => show(n === "downloadFailed" ? "tmenu.downloadFailed" : n === "fileProbeFailed" ? "term.fileProbeFailed" : `push.${n}`)),
    ];
    // remote/phone.js reloads by itself unless the page says it has something to say first
    const update = (e: Event) => {
      e.preventDefault();
      show("phone.updateReady");
    };
    const elsewhere = () => show("phone.onComputer");
    window.addEventListener("omher-before-update", update);
    window.addEventListener(ON_COMPUTER, elsewhere);
    return () => {
      window.removeEventListener("omher-before-update", update);
      window.removeEventListener(ON_COMPUTER, elsewhere);
      offs.forEach((off) => off());
    };
  }, []);
  const key = shown[0];
  if (!key) return null;
  return (
    <div className="ph-notice" role="alert" data-testid="phone-notice">
      <span>{t(key)}</span>
      {key === "phone.updateReady" && (
        <button type="button" className="ph-b on" onClick={() => location.reload()}>
          {t("wr.reload")}
        </button>
      )}
      <button type="button" className="ph-b" aria-label={t("page.close")} onClick={() => setShown((prev) => prev.slice(1))}>
        <CloseIcon />
      </button>
    </div>
  );
}
