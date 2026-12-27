import { useEffect, useState } from "react";
import { onPhoneNotice } from "../lib/notifyClick";
import { onStorageFailure } from "../lib/storage";
import { t, type Key } from "../i18n";
import { useStore } from "../state/store";
import { CloseIcon } from "../ui";

const SAY = "omher-phone-say";
const SAY_MS = 5000;
/** Why what the person just tapped does nothing on a phone. Goes away by itself. */
export const say = (key: Key): void => void window.dispatchEvent(new CustomEvent(SAY, { detail: key }));

/** One line over the page: a notification that could not be answered, a new version, storage the browser refused. */
export function PhoneNotice() {
  const [shown, setShown] = useState<Key[]>([]);
  const [said, setSaid] = useState<{ key: Key } | null>(null); // a new object for each tap: its time starts again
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
    const saying = (e: Event) => setSaid({ key: (e as CustomEvent<Key>).detail });
    window.addEventListener("omher-before-update", update);
    window.addEventListener(SAY, saying);
    return () => {
      window.removeEventListener("omher-before-update", update);
      window.removeEventListener(SAY, saying);
      offs.forEach((off) => off());
    };
  }, []);
  useEffect(() => {
    if (!said) return;
    const timer = setTimeout(() => setSaid(null), SAY_MS);
    return () => clearTimeout(timer);
  }, [said]);
  // a chat that is open now: the line about one that did not open is past
  const chat = useStore().ui.view === "chat";
  useEffect(() => {
    if (chat) setShown((prev) => prev.filter((k) => k !== "push.conversationOffline"));
  }, [chat]);
  const key = said?.key ?? shown[0]; // the answer to the last tap comes first
  if (!key) return null;
  return (
    <div className="ph-notice" role="alert" data-testid="phone-notice">
      <span>{t(key)}</span>
      {key === "phone.updateReady" && (
        <button type="button" className="ph-b on" onClick={() => location.reload()}>
          {t("wr.reload")}
        </button>
      )}
      <button type="button" className="ph-b" aria-label={t("page.close")} onClick={() => (said ? setSaid(null) : setShown((prev) => prev.slice(1)))}>
        <CloseIcon />
      </button>
    </div>
  );
}
