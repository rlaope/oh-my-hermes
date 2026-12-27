import { useState } from "react";
import "../settings/settings.css";
import { phoneApp } from "../app/remote";
import { PhoneInstallHelp } from "../home/PhoneStart";
import { setSoundsEnabled, soundsEnabled } from "../lib/sounds";
import { LANG_NAMES, LANGS, t, type Lang } from "../i18n";
import { PushSettingsRows } from "../settings/PushSettings";
import { notifyEnabled, setNotifyEnabled, useStore, type TextSize, type Theme } from "../state/store";
import { openAppScreen } from "./appLink";
import { useConnection } from "./Connection";

const THEMES: readonly { v: Theme; label: "look.system" | "look.light" | "look.dark" }[] = [
  { v: "system", label: "look.system" },
  { v: "light", label: "look.light" },
  { v: "dark", label: "look.dark" },
];
const SIZES: readonly { v: TextSize; label: "look.small" | "look.medium" | "look.large" }[] = [
  { v: "small", label: "look.small" },
  { v: "medium", label: "look.medium" },
  { v: "large", label: "look.large" },
];

function Choice<T extends string>({ id, label, value, options, onPick, hint }: { id: string; label: string; value: T; options: { v: T; label: string }[]; onPick: (v: T) => void; hint?: string }) {
  return (
    <fieldset className="ph-choice" data-testid={`phone-${id}`}>
      <legend className="ph-h">{label}</legend>
      <div>
        {options.map((o) => (
          <label key={o.v} className={o.v === value ? "on" : undefined}>
            <input type="radio" name={`phone-${id}`} value={o.v} checked={o.v === value} onChange={() => onPick(o.v)} />
            {o.label}
          </label>
        ))}
      </div>
      {hint && <p className="ph-note">{hint}</p>}
    </fieldset>
  );
}

/** What a phone sets for itself. Everything about a bot or the computer is set on the computer. */
export function PhoneSettings() {
  const s = useStore();
  const { state, label, help } = useConnection();
  const [notices, setNotices] = useState(notifyEnabled);
  const [sounds, setSounds] = useState(soundsEnabled);
  return (
    <div className="ph-set" data-testid="phone-settings">
      <Choice<Lang> id="lang" label={t("lang.title")} value={s.ui.lang} options={LANGS.map((v) => ({ v, label: LANG_NAMES[v] }))} onPick={s.setLanguage} />
      <Choice<Theme> id="theme" label={t("look.theme")} value={s.ui.theme} options={THEMES.map((o) => ({ v: o.v, label: t(o.label) }))} onPick={s.setTheme} />
      <Choice<TextSize> id="text" label={t("look.size")} value={s.ui.look.text} options={SIZES.map((o) => ({ v: o.v, label: t(o.label) }))} onPick={(text) => s.setLook({ text })} />
      <section aria-labelledby="ph-push">
        <h2 className="ph-h" id="ph-push">{t("set.notifications")}</h2>
        {phoneApp() ? (
          <p className="ph-note" data-testid="phone-app-notices">{t("phone.app.noNotices")}</p>
        ) : (
          <div className="ph-push">
            <PushSettingsRows />
          </div>
        )}
      </section>
      {!phoneApp() && (
        <Choice
          id="notify"
          label={t("set.notify")}
          value={notices ? "on" : "off"}
          options={[{ v: "on", label: t("set.on") }, { v: "off", label: t("set.off") }]}
          onPick={(v) => {
            setNotifyEnabled(v === "on");
            setNotices(v === "on");
          }}
          hint={t("set.notifyHint")}
        />
      )}
      <Choice
        id="sounds"
        label={t("sounds.title")}
        value={sounds ? "on" : "off"}
        options={[{ v: "on", label: t("sounds.on") }, { v: "off", label: t("sounds.off") }]}
        onPick={(v) => {
          setSoundsEnabled(v === "on");
          setSounds(v === "on");
        }}
      />
      <section aria-labelledby="ph-conn">
        <h2 className="ph-h" id="ph-conn">{t("set.connection")}</h2>
        <p className="ph-kv" data-testid="phone-connection-state" data-state={state}>
          <strong role="status">{label}</strong>
          {!phoneApp() && <span>{location.host}</span>}
        </p>
        <p className="ph-note">{help}</p>
        {phoneApp() ? (
          <>
            <button type="button" className="ph-b wide" onClick={() => openAppScreen("home")}>{t("phone.app.status")}</button>
            <button type="button" className="ph-b wide" onClick={() => openAppScreen("setup")}>{t("phone.app.change")}</button>
          </>
        ) : (
          <div className="ph-add">
            <PhoneInstallHelp settings />
          </div>
        )}
      </section>
      <p className="ph-note" data-testid="phone-computer-note">{t("phone.onComputer")}</p>
    </div>
  );
}
