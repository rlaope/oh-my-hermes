// The Update button's confirm: a small dialog over the app that says omher will restart and that chats, panels and
// sessions pick up where they were, names the work a restart would break (restartRisk.ts: agents working or waiting
// on the person, background work, a command a Shell runs; measured again every RISK_EVERY_MS while it is open), and
// installs only on "Update and restart", which reads "Restart anyway" in the warning style once anything was named
// while it is open (and keeps it until it closes, so the button never changes under the pointer).
// Keyboard: focus starts on the primary button, Tab and Shift+Tab stay inside, Esc or Cancel closes and gives the
// focus back to the Update button.
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { t } from "../i18n";
import { sessionMode } from "../sessions/agents";
import { getSessions } from "../sessions/sessions";
import { termActs } from "../sessions/termActivity";
import { getTermShare } from "../sessions/termShare";
import { termAsks } from "../sessions/termAsks";
import { agentStateOf } from "../sessions/agentState";
import { getStore, selectAsks } from "../state/store";
import { keepLine, moveLine, restartRisks, riskLine, riskName, type Risk } from "./restartRisk";
import { isTopDialog } from "../lib/topDialog";

/** How often the dialog measures again what a restart would break: what runs changes while it waits for an answer. */
export const RISK_EVERY_MS = 2_000;

/** What a restart would break now, from the sessions, their terminals, their chats and the bots' requests; and, apart,
 *  the work that goes on through it (rows rule 69 keeps running). */
function measure(): { risks: Risk[]; line: string; keeps: string; moving: string } {
  const ss = getSessions().getState();
  const app = getStore().getState();
  const modeOf = (r: (typeof ss.list)[number]) => sessionMode(ss.agents, r);
  const waiting = new Set<string>(getTermShare().pending().map((p) => p.sessionId));
  for (const a of selectAsks(app)) if (a.bot.startsWith("agent:")) waiting.add(a.bot.slice("agent:".length));
  for (const a of termAsks()) waiting.add(a.session);
  const agentWorking = (id: string) => agentStateOf(id)?.state === "working";
  const kept = new Set(getSessions().keepIds());
  const all = restartRisks({ list: ss.list, modeOf, act: (id) => termActs.get(id), chatTurn: (id) => !!app.chats[`agent:${id}`]?.turn, waiting, agentWorking, kept, now: Date.now() });
  const risks = all.filter((r) => !r.kept);
  return { risks, line: riskLine(risks, modeOf), keeps: keepLine(all.filter((r) => r.kept)), moving: moveLine(ss.list) };
}

const FOCUSABLE = "button:not([disabled]), [href], input:not([disabled]), [tabindex]:not([tabindex='-1'])";

export function UpdateConfirm({ version, onCancel, onConfirm }: { version: string; onCancel: () => void; onConfirm: () => void }) {
  const box = useRef<HTMLDivElement>(null);
  const [risk, setRisk] = useState(measure);
  useEffect(() => {
    const id = setInterval(() => setRisk((was) => {
      const now = measure();
      // the same names and line: no new render
      const key = (r: typeof was) => `${r.line}\n${r.keeps}\n${r.moving}\n${r.risks.map(riskName).join("\n")}`;
      return key(now) === key(was) ? was : now;
    }), RISK_EVERY_MS);
    return () => clearInterval(id);
  }, []);
  // a conversation being moved (rule 70) is interrupted too
  const named = risk.risks.length > 0 || !!risk.moving;
  // once the warning has shown, the button keeps it while the dialog is open: a look 2 s later must not swap the
  // primary button's words under the pointer (the list above it still follows what runs)
  const warned = useRef(false);
  if (named) warned.current = true;
  const warn = warned.current;
  const primary = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    primary.current?.focus();
  }, []);
  // keep the focus inside while it is open (a click outside the box does not move it out), and take Esc and Tab
  // at the document, so they work even after a click on the dialog's text left the focus on the page
  const cancel = useRef(onCancel);
  cancel.current = onCancel;
  useEffect(() => {
    // a dialog opened over this one (Report a problem from the menu) has the focus and the keys: never pull the
    // keyboard back to the hidden Update and restart under it
    const onFocus = (e: FocusEvent) => {
      if (!isTopDialog(box.current)) return;
      if (box.current && !box.current.contains(e.target as Node)) primary.current?.focus();
    };
    const onKey = (e: KeyboardEvent) => {
      if (!isTopDialog(box.current)) return;
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopImmediatePropagation();
        cancel.current();
        return;
      }
      if (e.key !== "Tab" || !box.current) return;
      const els = [...box.current.querySelectorAll<HTMLElement>(FOCUSABLE)];
      if (!els.length) return;
      const first = els[0];
      const last = els[els.length - 1];
      const at = document.activeElement;
      const inside = !!at && box.current.contains(at);
      if (e.shiftKey && (at === first || !inside)) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && (at === last || !inside)) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("focusin", onFocus);
    // capture: ahead of the app's own Esc (stop the running answer) and any popover under the veil
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("focusin", onFocus);
      document.removeEventListener("keydown", onKey, true);
    };
  }, []);
  return createPortal(
    <div className="upd-veil" data-testid="update-veil" onMouseDown={(e) => e.target === e.currentTarget && onCancel()}>
      <div
        ref={box}
        className="upd-dlg"
        role="dialog"
        aria-modal="true"
        aria-labelledby="upd-dlg-t"
        aria-describedby="upd-dlg-b"
        data-testid="update-confirm"
      >
        <h2 id="upd-dlg-t" className="upd-dlg-t">
          {t("update.title", { version })}
        </h2>
        <div id="upd-dlg-b" className="upd-dlg-b">
          <p>{t("update.body")}</p>
          {risk.risks.length > 0 && (
            <p className="upd-dlg-risk" data-testid="update-risk" title={risk.risks.map(riskName).join("\n")}>
              {risk.line}
            </p>
          )}
          {risk.moving && (
            <p className="upd-dlg-risk" data-testid="update-moving">
              {risk.moving}
            </p>
          )}
          {risk.keeps && <p data-testid="update-keeps">{risk.keeps}</p>}
        </div>
        <div className="upd-dlg-f">
          <button type="button" className="upd-dlg-btn" onClick={onCancel} data-testid="update-cancel">
            {t("update.cancel")}
          </button>
          <button ref={primary} type="button" className={`upd-dlg-btn primary${warn ? " warn" : ""}`} onClick={onConfirm} data-testid="update-go">
            {t(warn ? "update.restartAnyway" : "update.confirm")}
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}
