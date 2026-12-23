// The bot page's parts that change the bot after it was made (plan B3), each through a path omher already has:
// - Pending steps: what a half-finished New bot left (spec.ts), one line each with Retry / Forget. A bot template keeps
//   its own line (PendingTemplate), which names the `omh apply --profile` to run when the create's own failed.
// - Role and speech style: shown (the role is the profile's `description`, read through `bots.info`); Change sends the
//   bot ONE message, fixed sentences with the person's line quoted, asking it to update its own SOUL.md (and its Hermes
//   description through Hermes' own `hermes profile describe`). omher writes nothing.
// A bot on another computer shows neither: it is set up on the computer it runs on.
import { useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import type { Bot } from "../lib/protocol";
import { t, tx, type Key } from "../i18n";
import { sendOnce } from "../addbot/pending";
import { checkLine, gatewaySetupCmd, LINE_MAX, oneLine, STYLES, type Style } from "../addbot/templates";
import { clearPendingStep, pendingSteps, roleChangeMessage, STEPS_EVENT, styleChangeMessage, type PendingStep } from "./spec";
import { runAndRecord } from "./steps";
import "./bots.css";

const STYLE_KEY: Record<Style, Key> = { polite: "nb.style.polite", casual: "nb.style.casual", english: "nb.style.english", own: "nb.style.own" };
const PLACE_KEY = { slack: "nb.connect.slack", discord: "nb.connect.discord", telegram: "nb.connect.telegram" } as const;

const subscribe = (f: () => void) => {
  window.addEventListener(STEPS_EVENT, f);
  window.addEventListener("storage", f);
  return () => {
    window.removeEventListener(STEPS_EVENT, f);
    window.removeEventListener("storage", f);
  };
};

/** The bot's pending steps, kept in step with the store (another tab, a Retry). */
export function usePendingSteps(bot: string): PendingStep[] {
  const raw = useSyncExternalStore(subscribe, () => JSON.stringify(pendingSteps(bot)), () => "[]");
  return JSON.parse(raw) as PendingStep[];
}

/** One pending step in words. */
export function stepLine(bot: string, step: PendingStep): ReactNode {
  switch (step.id) {
    case "picture":
      return t("ps.picture");
    case "message":
      return t("ps.message");
    case "connect":
      return tx("ps.connect", { place: t(PLACE_KEY[step.place]), cmd: <code>{gatewaySetupCmd(bot)}</code> });
    case "template":
      return t("ps.template", { id: step.template });
  }
}

export function PendingSteps({ bot }: { bot: Bot }) {
  // the template line is PendingTemplate's own (it says what to run first)
  const steps = usePendingSteps(bot.name).filter((s) => s.id !== "template");
  const [busy, setBusy] = useState<string | null>(null);
  const [failed, setFailed] = useState<readonly string[]>([]);
  const inFlight = useRef(false);
  if (!steps.length || bot.host) return null;
  const retry = async (step: PendingStep) => {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(step.id);
    try {
      const ok = await runAndRecord(bot.name, step);
      setFailed((was) => (ok ? was.filter((id) => id !== step.id) : [...new Set([...was, step.id])]));
    } finally {
      inFlight.current = false;
      setBusy(null);
    }
  };
  return (
    <div className="st-grp bp-grp ps" data-testid="bp-pending">
      <p className="ps-h">{t("ps.title")}</p>
      <ul className="ps-list">
        {steps.map((step) => (
          <li key={step.id} className="ps-row" data-testid={`bp-pending-${step.id}`}>
            <span className="ps-l">
              {stepLine(bot.name, step)}
              {failed.includes(step.id) && <span className="ps-bad">{t("ps.stillFailed")}</span>}
            </span>
            <button type="button" className="st-btn" data-testid={`bp-pending-forget-${step.id}`} disabled={busy !== null} onClick={() => clearPendingStep(bot.name, step.id)}>
              {t("bp.templateForget")}
            </button>
            <button type="button" className="st-btn" data-testid={`bp-pending-retry-${step.id}`} disabled={busy !== null} onClick={() => void retry(step)}>
              {busy === step.id ? t("ps.retrying") : t("ps.retry")}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

type Edit = { kind: "role" } | { kind: "style" };

/** Role and speech style, each with Change: one message to the bot on Send, nothing written by omher. */
export function BotTraits({ bot, role }: { bot: Bot; role: string | undefined }) {
  const [edit, setEdit] = useState<Edit | null>(null);
  const [text, setText] = useState("");
  const [style, setStyle] = useState<Style | null>(null);
  const [state, setState] = useState<"" | "sending" | "sent" | "failed">("");
  const inFlight = useRef(false);
  useEffect(() => {
    setEdit(null);
    setState("");
  }, [bot.name]);
  if (bot.host) return null;
  const shownRole = (role ?? bot.description).trim();
  const line = oneLine(text);
  const lineCheck = checkLine(line);
  const message =
    edit?.kind === "role" ? (lineCheck === "ok" ? roleChangeMessage(bot.name, line) : "") : edit?.kind === "style" ? ([...line].length <= LINE_MAX ? styleChangeMessage(style, text) : "") : "";
  const open = (e: Edit) => {
    setEdit(e);
    setText(e.kind === "role" ? shownRole : "");
    setStyle(null);
    setState("");
  };
  const send = async () => {
    if (!message || inFlight.current) return;
    inFlight.current = true;
    setState("sending");
    try {
      const ok = await sendOnce(bot.name, message);
      setState(ok ? "sent" : "failed");
      if (ok) setEdit(null);
    } finally {
      inFlight.current = false;
    }
  };
  const sending = state === "sending";
  return (
    <>
      <div className="st-gh">{t("bt.title")}</div>
      <div className="st-grp bp-grp bt" data-testid="bp-traits">
        <div className="bt-row">
          <span className="bt-k">{t("nb.role")}</span>
          <span className={`bt-v${shownRole ? "" : " muted"}`} data-testid="bp-role">
            {shownRole || t("bt.noRole")}
          </span>
          <button type="button" className="bp-link" data-testid="bp-role-change" onClick={() => open({ kind: "role" })}>
            {t("bt.change")}
          </button>
        </div>
        <div className="bt-row">
          <span className="bt-k">{t("nb.style")}</span>
          <span className="bt-v muted">{t("bt.styleInSoul")}</span>
          <button type="button" className="bp-link" data-testid="bp-style-change" onClick={() => open({ kind: "style" })}>
            {t("bt.change")}
          </button>
        </div>
        {edit && (
          <div className="bt-edit" data-testid="bp-trait-edit">
            {edit.kind === "style" && (
              <div className="nb-chips" role="radiogroup" aria-label={t("nb.style")}>
                {STYLES.map((st) => (
                  <button
                    key={st}
                    type="button"
                    role="radio"
                    aria-checked={style === st}
                    className={`nb-chip${style === st ? " on" : ""}`}
                    data-testid={`bp-style-${st}`}
                    onClick={() => setStyle(st)}
                  >
                    {t(STYLE_KEY[st])}
                  </button>
                ))}
              </div>
            )}
            {(edit.kind === "role" || style === "own") && (
              <input
                className="ab-input"
                data-testid="bp-trait-text"
                value={text}
                maxLength={LINE_MAX * 2}
                placeholder={edit.kind === "role" ? t("nb.rolePh") : t("nb.stylePh")}
                aria-label={edit.kind === "role" ? t("nb.role") : t("nb.style.own")}
                disabled={sending}
                onChange={(e) => setText(e.target.value)}
              />
            )}
            {edit.kind === "role" && (lineCheck === "long" || lineCheck === "dash") && (
              <p className="del-err">{t(lineCheck === "dash" ? "nb.roleDash" : "nb.roleLong", { n: LINE_MAX })}</p>
            )}
            <p className="bt-hint">{t("bt.how", { name: bot.display_name })}</p>
            <div className="bt-acts">
              <button type="button" className="st-btn" onClick={() => setEdit(null)} disabled={sending}>
                {t("id.cancel")}
              </button>
              <button type="button" className="st-btn" data-testid="bp-trait-send" disabled={!message || sending} onClick={() => void send()}>
                {sending ? t("bt.sending") : t("bt.send")}
              </button>
            </div>
          </div>
        )}
        {state === "sent" && (
          <p className="bt-hint" role="status" data-testid="bp-trait-sent">
            {t("bt.sent", { name: bot.display_name })}
          </p>
        )}
        {state === "failed" && (
          <p className="del-err" role="alert">
            {t("bt.failed")}
          </p>
        )}
      </div>
    </>
  );
}
