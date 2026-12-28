import { useEffect, useState } from "react";
import { t } from "../i18n";
import { bridgeErrorText } from "../lib/bridge";
import type { OpMap } from "../lib/protocol";
import { getStore } from "../state/store";

type Speed = OpMap["omh.delegated_fast"];
type Choice = Speed["result"]["choice"];

/** Remount on a target change. No optimistic value: only display the bridge readback. */
export function DelegatedFast({ scope, bot, session }: Speed["params"]) {
  const [value, setValue] = useState<Speed["result"]>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    getStore().actions.delegatedFast({ scope, bot, session }).then(
      (v) => { if (live) setValue(v); },
      (e) => { if (live) setError(bridgeErrorText(e)); },
    );
    return () => { live = false; };
  }, [scope, bot, session]);
  const change = async (choice: Choice) => {
    setBusy(true);
    setError("");
    try {
      setValue(await getStore().actions.delegatedFast({ scope, bot, session, choice }));
    } catch (e) {
      setError(bridgeErrorText(e));
    } finally {
      setBusy(false);
    }
  };
  const chat = scope === "session";
  return (
    <div className={chat ? "pn-note" : "st-row"}>
      <div className="st-k">
        <b>{t("df.title")}</b>
        <span>{t("df.hint")}</span>
        {value && <span data-testid="fast-effective" role="status">{t("df.effective", {
          value: t(value.enabled ? "set.on" : "set.off"), source: t(`df.${value.source}`),
        })}</span>}
        {error && <span role="alert">{error}</span>}
      </div>
      {value && <select className={chat ? "pn-btn" : "st-btn"} aria-label={t("df.title")} data-testid={`fast-${scope}`}
        value={value.choice} disabled={busy} onChange={(e) => void change(e.target.value as Choice)}>
        {scope !== "global" && <option value="inherit">{t(chat ? "df.useDefault" : "df.follow")}</option>}
        <option value="on">{t(chat ? "df.sessionOn" : scope === "bot" ? "df.always" : "set.on")}</option>
        <option value="off">{t(chat ? "df.sessionOff" : scope === "bot" ? "df.never" : "set.off")}</option>
      </select>}
    </div>
  );
}
