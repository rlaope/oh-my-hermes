// Settings › General › Phone app: lets a phone paired with `omh mobile pair` chat with the bots over SSH. On opens an
// owner-only socket that `omh mobile chat` joins (BOUNDARY rule 125); off closes it and every phone on it. It limits
// phones, not bots: a bot of this account already reaches more on its own, and the hint says so.
import { useEffect, useRef, useState } from "react";
import type { PhoneAppState } from "../lib/protocol";
import { t } from "../i18n";
import { Toggle } from "../pages/kit";
import { useBridgeOpen, useStore } from "../state/store";
import { PhoneCode } from "./PhoneCode";

/** How often the row reads again while it is shown, so that a phone that comes or goes is seen. */
const READ_MS = 5000;

export function phonesLine(state: PhoneAppState): string {
  if (state.on && !state.open) return t("phoneApp.notOpen");
  if (!state.on) return t("phoneApp.off");
  if (!state.phones.length) return t("phoneApp.none");
  const names = [...new Set(state.phones.map((p) => p.name || t("phoneApp.unnamed")))];
  return t("phoneApp.connected", { names: names.join(", ") });
}

export function PhoneAppRow() {
  const { phoneApp, setPhoneApp } = useStore();
  const online = useBridgeOpen();
  const [state, setState] = useState<PhoneAppState | null>(null);
  const [failed, setFailed] = useState("");
  const [busy, setBusy] = useState(false);
  const [code, setCode] = useState(false);
  const asked = useRef(0);

  useEffect(() => {
    if (!online) return;
    const read = () => {
      const mine = asked.current;
      void phoneApp().then(
        (r) => {
          if (mine === asked.current) setState(r); // an answer from before a press is not shown over it
        },
        () => {},
      );
    };
    read();
    const timer = window.setInterval(read, READ_MS);
    return () => window.clearInterval(timer);
  }, [online, phoneApp]);

  if (!state?.supported) return null;
  const flip = (on: boolean) => {
    asked.current++;
    setBusy(true);
    setFailed("");
    void setPhoneApp(on)
      .then(setState, (e: { message?: string }) => setFailed(t("page.failed", { error: e?.message ?? String(e) })))
      .finally(() => {
        asked.current++;
        setBusy(false);
      });
  };
  return (
    <div className="st-row phone-app" data-testid="phone-app-row">
      <div className="st-k">
        <b>{t("phoneApp.title")}</b>
        <span id="phone-app-hint">{t("phoneApp.hint")}</span>
        <span data-testid="phone-app-state" aria-live="polite">
          {phonesLine(state)}
        </span>
        {failed && (
          <span role="alert">
            {failed}
          </span>
        )}
      </div>
      <div className="st-v">
        {state.on && state.open && (
          <button type="button" className="st-btn" aria-expanded={code} onClick={() => setCode(!code)} data-testid="phone-code-toggle">
            {t(code ? "phoneApp.codeHide" : "phoneApp.codeShow")}
          </button>
        )}
        <Toggle on={state.on} label={t("phoneApp.title")} onChange={flip} disabled={busy || !online} describedBy="phone-app-hint" testId="phone-app-toggle" />
      </div>
      {code && state.on && state.open && <PhoneCode />}
    </div>
  );
}
