import { memo } from "react";
import "./firstLight.css";
import mark from "../assets/omher-mark.png";
import { LANG_NAMES, LANG_TAG, LANGS, t, type Lang } from "../i18n";
import { PENDING_KEY } from "../sidebar/updateFlow";
import { getStore } from "../state/store";
import { readLastEnd } from "./lastEnd";
import { RESUME_KEY } from "./resume";

const WELCOME_SEEN = "omher.welcomeSeen";

/** Consult only while Hermes is missing locally. A restore or an update must reach the normal recovery UI directly. */
export function firstLocalSetup(store?: Pick<Storage, "getItem">, unclean = readLastEnd()?.unclean): boolean {
  if (unclean) return false;
  try {
    const storage = store ?? window.localStorage;
    return storage.getItem(WELCOME_SEEN) !== "1" && storage.getItem("omher.onboarded") !== "1" &&
      !storage.getItem(PENDING_KEY) && !storage.getItem(RESUME_KEY);
  } catch {
    // No reliable first-run signal. Keep the installation and recovery actions reachable.
    return false;
  }
}

/** App has not mounted yet. Use the same preference as Settings, notifying just the gate about this choice. */
export const GateLanguages = memo(function GateLanguages({ value, onChange }: { value: Lang; onChange: (next: Lang) => void }) {
  return (
    <div className="gate-languages" data-testid="welcome-language" role="group" aria-label={t("lang.title")}>
      <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5">
        <circle cx="12" cy="12" r="9" />
        <ellipse cx="12" cy="12" rx="4" ry="9" />
        <path d="M3 12h18" />
      </svg>
      {LANGS.map((key) => (
        <button
          type="button"
          key={key}
          lang={LANG_TAG[key]}
          aria-pressed={value === key}
          data-testid={`welcome-lang-${key}`}
          onClick={() => {
            getStore().actions.setLanguage(key);
            onChange(key);
          }}
        >
          {LANG_NAMES[key]}
        </button>
      ))}
    </div>
  );
});

export function FirstLight({ onStart }: { onStart: () => void }) {
  const openReview = () => {
    try {
      localStorage.setItem(WELCOME_SEEN, "1");
    } catch {
      // BridgeGate keeps the choice for this session even if storage is full.
    }
    onStart();
  };
  return (
    <>
      <img className="welcome-mark" data-testid="welcome-mark" src={mark} alt="" draggable={false} />
      <h1 className="welcome-word">omher</h1>
      <p className="welcome-promise" data-testid="welcome-promise">{t("gate.promise")}</p>
      <button type="button" className="welcome-start" data-testid="welcome-start" lang="en" autoFocus onClick={openReview}>
        {t("gate.welcomeStart")}
        <svg aria-hidden="true" width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M4 12h15m-6-6 6 6-6 6" />
        </svg>
      </button>
    </>
  );
}
