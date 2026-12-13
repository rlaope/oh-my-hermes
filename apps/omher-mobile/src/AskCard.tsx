import { useState } from "react";
import { t } from "../../omher/src/i18n";
import type { ApprovalChoice, ClarifyAnswers } from "../../omher/src/lib/protocol";
import { EMPTY, answerOf, pickText } from "../../omher/src/chat/cards/answers";
import { parseChoice } from "../../omher/src/chat/cards/choices";
import { riskOf } from "../../omher/src/chat/cards/risk";
import type { ClarifyPick } from "../../omher/src/state/store";
import { Dialog } from "./Dialog";
import { mobileStore, type Ask, type Route, type ServerView } from "./model";
import { m } from "./strings";

const choices = { deny: "card.deny", once: "card.allowOnce", session: "card.allowSession" } as const;
const results = { deny: "card.denied", once: "card.allowedOnce", session: "card.allowedSession", always: "card.allowedAlways" } as const;

function actionLabel(choice: ApprovalChoice) {
  return choice === "always" ? m("allowAlways") : t(choices[choice]);
}

export function AskCard({ route, view, item }: { route: Route; view: ServerView; item: Ask }) {
  const [confirm, setConfirm] = useState<ApprovalChoice | null>(null);
  const [error, setError] = useState(false);
  const active = mobileStore.isAskActive(view, route.bot, item);
  const pending = mobileStore.askPending(view, route.bot, item);
  const questions = item.kind === "clarify" ? item.questions?.length ? item.questions :
    [{ qid: "q", question: item.question, choices: item.choices, multi_select: item.multi }] : [];
  const picks = item.kind === "clarify" ? item.draft?.picks ?? {} : {};
  const answers = Object.fromEntries(questions.map((q) => [q.qid, answerOf(picks[q.qid] ?? EMPTY, !!q.multi_select && !!q.choices?.length)]));

  function update(qid: string, value: ClarifyPick) {
    if (item.kind === "clarify") mobileStore.draftAsk(route, item, { picks: { ...picks, [qid]: value }, done: [] });
  }

  async function respond(value: ApprovalChoice | string | ClarifyAnswers) {
    setError(false);
    setConfirm(null);
    try { await mobileStore.answer(route, item, value); }
    catch { setError(true); }
  }

  return (
    <section className="ask-card" data-testid={item.kind === "approval" ? "approval-card" : "clarify-card"} data-request={item.request_id}>
      <h3><span aria-hidden="true">{item.kind === "approval" ? "!" : "?"}</span>{m(item.kind === "approval" ? "approval" : "question")}</h3>
      {item.kind === "approval" ? (
        <>
          {item.title && <strong>{item.title}</strong>}
          {(item.plan || item.command) && <pre>{item.plan || item.command}</pre>}
          {riskOf(item.command || "").map((warning) => <p className="warning" key={warning}>{warning}</p>)}
          {active && <div className="ask-actions">
            {[...item.choices].filter((choice) => Object.hasOwn(results, choice)).sort((a, b) => Number(b === "deny") - Number(a === "deny")).map((choice) => (
              <button type="button" disabled={pending} data-choice={choice} key={choice}
                onClick={() => choice === "deny" ? void respond(choice) : setConfirm(choice)}>{actionLabel(choice)}</button>
            ))}
          </div>}
          {item.resolved && <p className="muted">{t(results[item.resolved])}</p>}
        </>
      ) : (
        <>
          {questions.map((q) => {
            const choiceList = q.choices?.filter((choice) => choice.trim()) ?? [];
            const current = picks[q.qid] ?? EMPTY;
            const multi = !!q.multi_select && !!choiceList.length;
            return (
              <fieldset key={q.qid} disabled={!active || pending}>
                <legend>{q.question}</legend>
                {active && choiceList.map((choice, index) => {
                  const parsed = parseChoice(choice);
                  const checked = current.chosen.includes(choice);
                  return <button type="button" className="choice" aria-pressed={checked} key={index}
                    onClick={() => update(q.qid, { other: multi ? current.other : "", chosen: multi
                      ? checked ? current.chosen.filter((item) => item !== choice) : [...current.chosen, choice]
                      : [choice] })}>
                    <span aria-hidden="true">{checked ? "✓" : multi ? "□" : "○"}</span>
                    <span><strong>{parsed.title}</strong>{parsed.desc && <small>{parsed.desc}</small>}</span>
                  </button>;
                })}
                {active && <label className="answer-text">{t(choiceList.length ? "card.otherOne" : "card.yourAnswer")}
                  <textarea rows={2} value={current.other} onChange={(event) => update(q.qid, {
                    chosen: multi || !event.target.value ? current.chosen : [], other: event.target.value,
                  })} />
                </label>}
                {item.answer !== undefined && <p className="muted">{pickText(picks[q.qid]) || item.answers?.[q.qid] || item.answer || t("card.noAnswer")}</p>}
              </fieldset>
            );
          })}
          {active && <div className="ask-actions">
            <button type="button" className="primary" disabled={pending || !Object.values(answers).some(Boolean)}
              onClick={() => void respond(item.questions?.length ? answers : answers.q ?? "")}>{t("card.answer")}</button>
          </div>}
        </>
      )}
      {pending && <p className="muted" role="status">{m("sending")}</p>}
      {!active && !pending && !(item.kind === "approval" ? item.resolved : item.answer !== undefined) &&
        <p className="muted">{view.status === "offline" ? m("offline") : t("card.notAnswered")}</p>}
      {error && <p role="alert" className="error">{m("responseFailed")}</p>}
      {confirm && active && <Dialog title={m("confirmApproval", { choice: actionLabel(confirm) })} onClose={() => setConfirm(null)}>
        <p>{m("approveBody", { server: view.server.label })}</p>
        <div className="dialog-actions">
          <button type="button" onClick={() => setConfirm(null)}>{m("cancel")}</button>
          <button type="button" className="primary" data-testid="approval-confirm" onClick={() => void respond(confirm)}>{confirm === "always" ? actionLabel(confirm) : m("confirm")}</button>
        </div>
      </Dialog>}
    </section>
  );
}
