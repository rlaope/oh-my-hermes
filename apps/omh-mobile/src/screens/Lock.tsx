import { useEffect, useState } from "react";
import type { Backend } from "../backend";
import { t } from "../texts";
import { asLinkError, type LinkError } from "../types";
import { ErrorNotice } from "../ui";

/** The app lock: nothing of the computer or the bots is on screen until the person has unlocked it. */
export function Lock({ be, onOpen }: { be: Backend; onOpen: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<LinkError | null>(null);

  const unlock = async () => {
    setBusy(true);
    setError(null);
    try {
      await be.unlock(t("lock.ask"));
      onOpen();
    } catch (e) {
      const why = asLinkError(e);
      if (why.kind === "key_lost") return onOpen(); // the app says so, and the setup screen puts it right
      if (why.kind !== "locked") setError(why);
      setBusy(false);
    }
  };
  useEffect(() => void unlock(), []);

  return (
    <div className="screen">
      <main className="scroll lock">
        <h1>{t("lock.title")}</h1>
        {error && <ErrorNotice error={error} />}
      </main>
      <footer className="dock">
        <button className="btn primary" disabled={busy} onClick={() => void unlock()}>
          {t("lock.open")}
        </button>
      </footer>
    </div>
  );
}
