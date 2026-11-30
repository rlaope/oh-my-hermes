// The update control in the sidebar's user row (and on the bridge gate), drawn from the app's one update controller
// (updateApp.ts, states in updateFlow.ts). Hidden until a newer signed release exists; then one small button
// ("Update to 0.1.2") opens a card with Download, Later and Skip this version. Downloading shows the percent, the MB
// and Cancel. Once downloaded and verified the button reads "Restart to update": it asks first (UpdateConfirm: omher
// will restart, what a restart would break), then saves what is open, installs and restarts; Later instead installs
// it when the person quits omher. A restart that does not happen shows "Waiting to restart" with Restart again /
// Later; the update is installed by then, so neither installs again. A failed download or install says why in one
// line, with Retry and a link to the release page. With no update, a manual check's answer ("omher is up to date",
// for 4 s) and the first launch after an update ("Updated to 1.2.5", for 6 s) show here in the same place.
import { useEffect, useRef, useState } from "react";
import { Spinner } from "../ui";
import { t } from "../i18n";
import { openExternal } from "../lib/openExternal";
import { UpdateConfirm } from "./UpdateConfirm";
import { byHand } from "./updater";
import { releaseUrl, sizeParts } from "./updateFlow";
import { updates, useUpdates } from "./updateApp";
import { getSessions } from "../sessions/sessions";

export function UpdateButton() {
  const st = useUpdates();
  const ctl = updates();
  useEffect(() => ctl.start(), [ctl]);
  const [asking, setAsking] = useState(false);
  const [offer, setOffer] = useState(false);
  const btn = useRef<HTMLButtonElement>(null);
  /** Cancel / Esc give the focus back to the button once the dialog (and its focus trap) is gone. */
  const refocus = useRef(false);
  useEffect(() => {
    if (asking || offer || !refocus.current) return;
    refocus.current = false;
    btn.current?.focus();
  }, [asking, offer]);
  const m = st.main;
  // a card or a dialog only lives while its state does
  useEffect(() => {
    if (m.k !== "found") setOffer(false);
    if (m.k !== "ready" && m.k !== "installed" && !(m.k === "failed" && m.stage === "install")) setAsking(false);
  }, [m.k, m.k === "failed" ? m.stage : null]);

  if (m.k === "none") {
    const n = st.note;
    if (n.k === "none") return null;
    if (n.k === "checkFailed") {
      return (
        <span className="upd-err" role="alert" data-testid="update-note">
          {t("upd.checkFailed", { error: n.error })}
        </span>
      );
    }
    const label = n.k === "checking" ? t("upd.checking") : n.k === "latest" ? t("upd.latest") : t("upd.updatedTo", { version: n.version });
    return (
      <span className="upd upd-busy" data-testid="update-note" aria-live="polite">
        {n.k === "checking" && <Spinner size={10} label={label} />}
        {label}
      </span>
    );
  }
  if (m.k === "downloading" || m.k === "restarting") {
    const held = m.k === "restarting" ? getSessions().keepIds().length : 0;
    const size = m.k === "downloading" ? sizeParts(m.done, m.total) : null;
    const label =
      m.k === "restarting" ? t("upd.restarting") : size?.pct == null ? t("upd.downloading") : t("upd.downloadingPct", { n: size.pct });
    return (
      <>
        <span className="upd upd-busy" data-testid="update-progress" aria-live="polite">
          <Spinner size={10} label={label} />
          {label}
        </span>
        {m.k === "downloading" && size && (
          <div className="upd-line">
            <span className="upd-mb" data-testid="update-mb">
              {m.done === 0 ? t("upd.starting") : size.total ? t("upd.mbOf", { done: size.done, total: size.total }) : t("upd.mb", { done: size.done })}
            </span>
            <button type="button" className="upd-link" data-testid="update-dl-cancel" onClick={() => ctl.cancel()}>
              {t("upd.cancelDownload")}
            </button>
          </div>
        )}
        {m.k === "restarting" && held > 0 && (
          // rule 69: the rows kept running across the restart show nothing new until it (an install may wait for a
          // password), so the person looking at one knows why
          <p className="upd-line" data-testid="update-held">
            {t("upd.held")}
          </p>
        )}
        {m.k === "downloading" && m.again && (
          <p className="upd-line upd-again" data-testid="update-again">
            {t("upd.again", { version: m.update.version })}
          </p>
        )}
      </>
    );
  }
  if (m.k === "waiting") {
    return (
      <div className="upd-wait" role="alertdialog" aria-label={t("upd.waiting")} data-testid="update-waiting">
        <p className="upd-dlg-t" data-testid="update-waiting-title">
          {t("upd.waiting")}
        </p>
        <p className="upd-wait-b">{t("upd.waitingBody", { version: m.update.version })}</p>
        <div className="upd-dlg-f">
          <button type="button" className="upd-dlg-btn" data-testid="update-later" onClick={() => ctl.closeCard()}>
            {t("upd.later")}
          </button>
          <button type="button" className="upd-dlg-btn primary" data-testid="update-restart-again" autoFocus onClick={() => ctl.restart()}>
            {t("upd.restartAgain")}
          </button>
        </div>
      </div>
    );
  }
  const version = m.update.version;
  const close = () => {
    refocus.current = true;
    setAsking(false);
    setOffer(false);
  };
  const label =
    m.k === "found"
      ? t("upd.to", { version })
      : m.k === "ready"
        ? t("upd.restartToUpdate")
        : m.k === "installed"
          ? t("upd.restartTo", { version })
          : t("upd.retry");
  const tip =
    m.k === "found"
      ? t("upd.tip", { version })
      : m.k === "ready"
        ? t(m.atQuit ? "upd.atQuitTip" : "upd.readyTip", { version })
        : m.k === "installed"
          ? t("upd.restartTo", { version })
          : m.error;
  const press = () => {
    if (m.k === "found") setOffer((o) => !o);
    else if (m.k === "failed" && m.stage === "download") ctl.download();
    else setAsking(true);
  };
  return (
    <>
      <button
        ref={btn}
        type="button"
        className="upd"
        data-testid="update-btn"
        aria-haspopup="dialog"
        aria-expanded={asking || offer}
        title={tip}
        onClick={press}
      >
        {label}
      </button>
      {m.k === "ready" && (
        <div className="upd-line">
          {st.mode !== "full" ? (
            // this copy never installs at quit (updates.rs `mode`): Restart to update is the only way in
            <span className="upd-mb">{t("upd.ready")}</span>
          ) : m.atQuit ? (
            <span className="upd-mb" data-testid="update-at-quit">
              {t("upd.atQuit")}
            </span>
          ) : (
            <>
              <span className="upd-mb">{t("upd.ready")}</span>
              <button type="button" className="upd-link" data-testid="update-later" onClick={() => ctl.later()}>
                {t("upd.later")}
              </button>
            </>
          )}
        </div>
      )}
      {m.k === "failed" && (
        <div className="upd-line">
          <span className="upd-err" role="alert" data-testid="update-error">
            {m.error}
          </span>
          <button type="button" className="upd-link" data-testid="update-releases" onClick={() => void openExternal(releaseUrl(version))}>
            {t("upd.releasePage")}
          </button>
        </div>
      )}
      {m.k === "found" && offer && (
        <div
          className="upd-wait"
          role="dialog"
          aria-label={t("upd.found", { version })}
          data-testid="update-offer"
          onKeyDown={(e) => {
            if (e.key !== "Escape") return;
            e.stopPropagation();
            close();
          }}
        >
          <p className="upd-dlg-t">{t("upd.found", { version })}</p>
          <p className="upd-wait-b">{t(st.mode === "move" ? "upd.moveBody" : st.mode === "manual" ? "upd.manualBody" : "upd.foundBody")}</p>
          <div className="upd-dlg-f">
            <button type="button" className="upd-dlg-btn" data-testid="update-skip" onClick={() => ctl.skip()}>
              {t("upd.skip")}
            </button>
            <button type="button" className="upd-dlg-btn" data-testid="update-later" onClick={() => ctl.later()}>
              {t("upd.later")}
            </button>
            {byHand(st.mode) ? (
              // a .deb or .rpm install, an unknown layout, or a copy that must move first: nothing to download
              <button type="button" className="upd-dlg-btn primary" data-testid="update-releases" autoFocus onClick={() => void openExternal(releaseUrl(version))}>
                {t("upd.releasePage")}
              </button>
            ) : (
              <button type="button" className="upd-dlg-btn primary" data-testid="update-download" autoFocus onClick={() => ctl.download()}>
                {t("upd.download")}
              </button>
            )}
          </div>
        </div>
      )}
      {asking && (
        <UpdateConfirm
          version={version}
          onCancel={close}
          onConfirm={() => {
            setAsking(false);
            ctl.restart();
          }}
        />
      )}
    </>
  );
}
