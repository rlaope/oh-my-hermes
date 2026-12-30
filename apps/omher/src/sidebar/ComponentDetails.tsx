// Local component checks never run an installer. The next step is advice for this installation.
import { locale, t, tx, type Key } from "../i18n";
import { openExternal } from "../lib/openExternal";
import { componentReleaseUrl, dismissComponent, type ComponentId, type ComponentRow } from "./componentUpdates";
import "./componentDetails.css";

export const componentName = (id: ComponentId) => t(id === "omh" ? "upd.omh" : "upd.hermes");

export function lastCheck(at: number | null) {
  if (at === null) return t("upd.never");
  return t("upd.last", { date: new Date(at).toLocaleString(locale(), { dateStyle: "medium", timeStyle: "short" }) });
}

type Props = { id: ComponentId; row: ComponentRow };

function nextStep({ id, row }: Props) {
  if (row.source === "standalone") return null;
  if (row.status === "unsupported") return t(row.source === "bundled" ? "upd.bundled" : "upd.unknown");
  if (row.status !== "available" || row.stale || !row.installed) return null;
  const command = id === "omh" && (row.source === "npm" || row.source === "installer") ? "omh update"
    : id === "hermes" && row.source === "source" ? "hermes update" : null;
  return command ? tx("upd.run", { command: <code>{command}</code> }) : t("upd.unknown");
}

const statusKey: Record<Exclude<ComponentRow["status"], "available" | "unchecked">, Key> = {
  current: "upd.current", disabled: "upd.disabled", missing: "upd.missing",
  unsupported: "upd.unsupported", failed: "upd.failedCheck",
};

function statusText(id: ComponentId, row: ComponentRow) {
  if (row.checking) return t("upd.checking");
  if (row.status === "available" || row.status === "unchecked") return null;
  if (id === "omh" && row.status === "missing") return t("upd.omhUnverified");
  if (row.source === "standalone" && row.status === "unsupported") return t("upd.omhStandalone");
  return t(statusKey[row.status]);
}

export function ComponentDetails({ id, row }: Props) {
  const status = statusText(id, row);
  const step = nextStep({ id, row });
  return (
    <div className="upd-component-detail" aria-live="polite">
      {row.installed && <span>{t("upd.installed", { version: row.installed })}</span>}
      {row.available && row.status !== "current" && <span>{t(row.stale ? "upd.previous" : "upd.available", { version: row.available })}</span>}
      {status && <span className={row.status === "failed" && !row.checking ? "upd-component-error" : undefined}>{status}</span>}
      {row.stale && <span>{t("upd.stale")}</span>}
      {step && <span>{step}</span>}
    </div>
  );
}

export function ComponentLinks({ id, row }: Props) {
  return (
    <div className="upd-component-links">
      <button type="button" className="upd-link" onClick={() => void openExternal(componentReleaseUrl(id, row.available ?? row.installed))}>
        {t("upd.notes")}
      </button>
      {row.visible && (
        <button type="button" className="upd-link" data-testid={`component-dismiss-${id}`} onClick={() => dismissComponent(id)}>
          {t("upd.dismiss")}
        </button>
      )}
    </div>
  );
}
