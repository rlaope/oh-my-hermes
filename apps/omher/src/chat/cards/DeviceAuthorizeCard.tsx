// Consent card for Hermes v1.0.0 reverse `device.authorize` asks (OMHER-BOUNDARY rule 92).
// Mounted at app root so a remote or Cloud agent asking to act on this computer is always visible,
// never truncated, and safe-first (Deny is focused first and bound to Escape).

import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { t } from "../../i18n";
import {
  approveDeviceAuthorize,
  denyDeviceAuthorize,
  usePendingDeviceAuthorizes,
  type PendingDeviceAuthorize,
} from "../../lib/userDevice";
import { useStore } from "../../state/store";
import "../../peers/userDevice.css";

export function DeviceAuthorizeHost() {
  const pending = usePendingDeviceAuthorizes();
  if (pending.length === 0) return null;
  const head = pending[0];
  return (
    <DeviceAuthorizeCard
      key={`${head.bot}:${head.request_id}`}
      req={head}
      moreCount={pending.length - 1}
    />
  );
}

function DeviceAuthorizeCard({
  req,
  moreCount,
}: {
  req: PendingDeviceAuthorize;
  moreCount: number;
}) {
  const s = useStore();
  const [busy, setBusy] = useState(false);
  const settledRef = useRef(false);
  const denyRef = useRef<HTMLButtonElement>(null);

  const botRow = s.bots.find((b) => b.name === req.bot);
  const botLabel = botRow?.display_name || req.bot;
  const hostLabel = botRow?.host?.label || "";
  const canSessionScope = Boolean((req.session_key ?? req.session ?? "").trim());

  useEffect(() => {
    denyRef.current?.focus();
  }, [req.request_id]);

  const onDeny = async () => {
    if (settledRef.current) return;
    settledRef.current = true;
    setBusy(true);
    await denyDeviceAuthorize(req, s.respondDevice);
    setBusy(false);
  };

  const onAllow = async (scope: "once" | "session") => {
    if (settledRef.current) return;
    settledRef.current = true;
    setBusy(true);
    await approveDeviceAuthorize(req, scope, s.respondDevice);
    setBusy(false);
  };

  return createPortal(
    <div className="ud-ask-host" data-testid="device-authorize-host">
      <div
        className="ud-ask-card"
        role="alertdialog"
        aria-modal="false"
        aria-label={t("ud.cardTitle")}
        data-testid="device-authorize-card"
        onKeyDown={(e) => {
          if (e.key === "Escape" && !settledRef.current) {
            e.preventDefault();
            e.stopPropagation();
            void onDeny();
          }
        }}
      >
        <div className="ud-ask-head">
          <div className="ud-ask-who">
            <b>{botLabel}</b>
            {hostLabel && <span>· {hostLabel}</span>}
            {moreCount > 0 && <span className="ud-badge">+{moreCount}</span>}
          </div>
          <span className="ud-badge" data-testid="device-authorize-tool">
            {req.tool}
          </span>
        </div>

        <h3 className="ud-ask-title">{t("ud.cardTitle")}</h3>
        <p className="ud-ask-summary" data-testid="device-authorize-summary">
          {req.summary}
        </p>

        {req.detail !== undefined && req.detail.length > 0 && (
          <pre className="ud-ask-detail" data-testid="device-authorize-detail">
            {req.detail}
          </pre>
        )}

        <div className="ud-ask-acts">
          <button
            ref={denyRef}
            type="button"
            className="ud-ask-btn deny"
            disabled={busy}
            onClick={() => void onDeny()}
            data-testid="device-authorize-deny"
          >
            {t("ud.deny")}
          </button>
          <button
            type="button"
            className="ud-ask-btn"
            disabled={busy}
            onClick={() => void onAllow("once")}
            data-testid="device-authorize-once"
          >
            {t("ud.allowOnce")}
          </button>
          {canSessionScope && (
            <button
              type="button"
              className="ud-ask-btn"
              disabled={busy}
              onClick={() => void onAllow("session")}
              data-testid="device-authorize-session"
            >
              {t("ud.allowSession")}
            </button>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}
