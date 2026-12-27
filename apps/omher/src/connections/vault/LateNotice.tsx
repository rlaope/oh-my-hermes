// Says, wherever the person is by then, what came of a login change whose view they had left.
import { useEffect } from "react";
import { createPortal } from "react-dom";
import { t } from "../../i18n";
import { heldBack } from "../../state/leave";
import { useStore } from "../../state/store";
import { late, useLate, type Late } from "./late";
import "./vault.css";

const GOOD_MS = 8_000;

function Notice({ x }: { x: Late }) {
  const s = useStore();
  useEffect(() => {
    if (x.bad) return;
    const timer = setTimeout(() => late.drop(x), GOOD_MS);
    return () => clearTimeout(timer);
  }, [x]);
  return (
    <div className="ss-toast vl-late" role={x.bad ? "alert" : "status"} data-testid="vl-late">
      <span>
        <b>{t("vl.title", { bot: x.name })}</b>
        <span className={x.bad ? "vl-said bad" : "vl-said"}>{x.text}</span>
      </span>
      {x.bad && (
        <button
          type="button"
          className="ss-toast-undo"
          onClick={() => {
            const go = () => {
              if (!x.form) late.drop(x);
              late.show(x.bot);
              s.openSettings("connections");
              // already there, and the form waits for this button
              document.querySelector<HTMLElement>("[data-testid=vl-browser-yes]")?.focus();
            };
            if (!heldBack(go)) go(); // another bot's form may be open there
          }}
          data-testid="vl-late-show"
        >
          {t("vl.late.show")}
        </button>
      )}
      <button type="button" className="ss-toast-undo" onClick={() => late.drop(x)} data-testid="vl-late-close">
        {t("page.close")}
      </button>
    </div>
  );
}

export function LateNotice() {
  const { items } = useLate();
  const settings = useStore().ui.view === "settings";
  if (!items.length) return null;
  return createPortal(
    <div className={settings ? "ss-toasts" : "ss-toasts vl-lates"}>
      {items.map((x) => (
        <Notice key={x.n} x={x} />
      ))}
    </div>,
    document.body,
  );
}
