// Rule 44: opening the bot page only checks the pending template's skill. Apply template is the only send.
import { useEffect, useRef, useState } from "react";
import { t, tx } from "../i18n";
import { applyTemplate, checkTemplateSkill, clearPendingTemplate, pendingTemplate, type TemplateIssue } from "./pending";
import { TemplateIssueLine } from "./TemplateIssueLine";

/** Mounted only for a local bot, keyed by its profile name. */
export function PendingTemplate({ bot }: { bot: string }) {
  const [template, setTemplate] = useState(() => pendingTemplate(bot));
  const [status, setStatus] = useState<TemplateIssue | "ready" | null>(null);
  // one apply at a time: a double click sends one message
  const [sending, setSending] = useState(false);
  const inFlight = useRef(false);

  useEffect(() => {
    if (!template) return;
    let live = true;
    void checkTemplateSkill(bot).then((result) => { if (live) setStatus(result); });
    return () => { live = false; };
  }, [bot, template]);

  if (!template) return null;
  const apply = async () => {
    if (inFlight.current) return;
    inFlight.current = true;
    setSending(true);
    try {
      const result = await applyTemplate(bot, template);
      if (result === "sent") setTemplate(null);
      else setStatus(result);
    } finally {
      inFlight.current = false;
      setSending(false);
    }
  };
  return (
    <div className="st-grp bp-grp bp-tpl" data-testid="bp-template">
      <div className="bp-tpl-line">
        {tx("bp.templateWaits", { id: <code>{template}</code> })}
        {status && status !== "ready" && <> <TemplateIssueLine bot={bot} issue={status} /></>}
      </div>
      <div className="bp-tpl-actions">
        <button
          type="button"
          className="st-btn"
          data-testid="bp-template-forget"
          disabled={sending}
          onClick={() => (clearPendingTemplate(bot), setTemplate(null))}
        >
          {t("bp.templateForget")}
        </button>
        <button type="button" className="st-btn" data-testid="bp-template-apply" disabled={!status || sending} onClick={() => void apply()}>
          {t("ab.apply")}
        </button>
      </div>
    </div>
  );
}
