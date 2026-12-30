import { useEffect, useRef, useState } from "react";
import { t } from "../i18n";
import { bridgeErrorText } from "../lib/bridge";
import type { OpMap } from "../lib/protocol";
import { useServerMode } from "../app/remote";
import { getStore, useStore } from "../state/store";

type Speed = OpMap["omh.delegated_fast"];
type Choice = Speed["result"]["choice"];

/** Remount on a target change. No optimistic value: only display the bridge readback. */
export function DelegatedFast({ scope, bot, session, expected }: Speed["params"]) {
  const [value, setValue] = useState<Speed["result"]>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const remote = useServerMode().mode === "remote";
  const online = useStore().conn === "open";
  const asked = useRef(0);
  const saving = useRef(false);
  const available = online && !remote && bot !== "her" && (scope !== "session" || !!expected);
  useEffect(() => {
    const id = ++asked.current;
    saving.current = false;
    setBusy(false);
    setError("");
    setValue(undefined);
    if (!available) return;
    getStore().actions.delegatedFast({ scope, bot, session, expected }).then(
      (v) => { if (asked.current === id) setValue(v); },
      (e) => { if (asked.current === id) setError(bridgeErrorText(e)); },
    );
    return () => { ++asked.current; };
  }, [available, scope, bot, session, expected]);
  const change = async (choice: Choice) => {
    if (!available || saving.current || choice === value?.choice) return;
    saving.current = true;
    const id = ++asked.current;
    setBusy(true);
    setError("");
    try {
      const saved = await getStore().actions.delegatedFast({ scope, bot, session, expected, choice });
      if (id === asked.current) setValue(saved);
    } catch (e) {
      if (id === asked.current) setError(bridgeErrorText(e));
    } finally {
      if (id === asked.current) {
        saving.current = false;
        setBusy(false);
      }
    }
  };
  if (!available) return null;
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