// The right panel's "Needs you" view: the selected bot's open questions (its main chat and its threads), newest
// first, each answered with one click. A card shows the bot's face and name, the words the bot wrote just before
// asking (up to 5 lines), the question and its choices as rows; Hermes' clarify puts the recommended choice first,
// so the first row is marked Recommended (or the one Hermes marked). While a card has the focus, 1-4 pick a row and
// the last number opens "Other…", where Enter sends. Several questions go one line at a time: an answered line folds
// to "✓ question → answer" with Change, and the last answer sends them all in one clarify.respond; Send now sends
// what is answered, the open lines as no answer (Hermes' clarify takes null for a skipped question).
// The answer state is the store's (`sending`, `draft`, `answer` on the clarify item): the chat card shows the same
// picks, folds when the panel answers, and both places together send once. An answered ask stays, folded under the
// open ones as the chat card folds (one muted "✓ question → answer" line per question, the newest 10 of this app
// run); a click on it opens the chat at that card. An ask withdrawn leaves the list; a click that lands after that
// sends nothing and says so.
// A Kanban task of the bot blocked on the person (items/blocked.ts) is listed too, as its own kind (Blocked): the
// task's title, the block reason on one line and its age; a click opens Tasks › Items on the bot with the item page,
// where Unblock and the comment box are.
import "./needs.css";
import { useEffect, useRef, useState, type KeyboardEvent, type ReactElement } from "react";
import type { Bot, ClarifyQuestion } from "../lib/protocol";
import { useStore, type ClarifyDraft, type ClarifyPick } from "../state/store";
import { AV, Avatar } from "../ui";
import { shortTime } from "../app/time";
import { useNow } from "../elsewhere/useNow";
import { t } from "../i18n";
import { koText } from "../chat/parts/textLang";
import { composing } from "../lib/ime";
import { answerOf, EMPTY, pickText } from "../chat/cards/answers";
import { respond } from "../chat/cards/respond";
import { asksSecret } from "../chat/cards/asksSecret";
import { AtEnd, foldedRows, NotHere, AnswerInput, QuestionInput, type QuestionKeys } from "../chat/cards/Cards.slot";
import { answerLine, changeLine, EMPTY_DRAFT, multiOf, openLine, questionsOf, recommendedAt, selectAnswered, selectNeeds, stepAnswers, type NeedAsk } from "./asks";
import { blockedKey, useBlockedAsks, useBoardNow, type BlockedAsk } from "../items/blocked";
import { age } from "../sidebar/Needs";

/** The context lines a card shows at most. */
const CONTEXT_LINES = 5;

export const NEEDS_ICON: ReactElement = (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round">
    <path d="M21 12a8.5 8.5 0 0 1-12.4 7.6L3 21l1.4-5.1A8.5 8.5 0 1 1 21 12Z" />
    <path d="M12 8v4M12 15.5v.01" />
  </svg>
);

/** How many questions of `bot` (and its threads) wait: the tab shows only while there are any. */
export function useNeedsCount(bot: string): number {
  const blocked = useBlockedAsks().filter((k) => k.bot === bot).length;
  return selectNeeds(useStore(), bot).length + blocked;
}

/** A new question of the selected bot turns an open panel to this view. A closed panel stays closed: the chat card
 *  and the sidebar's Needs you already say it. Questions already there when the bot is opened do not count. */
export function useNeedsAutoOpen(bot: string): void {
  const s = useStore();
  const ids = selectNeeds(s, bot).map((a) => `${a.key}\u0000${a.item.request_id}`);
  const seen = useRef<{ bot: string; ids: Set<string> } | null>(null);
  const joined = ids.join("\n");
  useEffect(() => {
    if (!seen.current || seen.current.bot !== bot) {
      seen.current = { bot, ids: new Set(ids) };
      return;
    }
    const fresh = ids.some((id) => !seen.current!.ids.has(id));
    for (const id of ids) seen.current.ids.add(id);
    if (fresh && s.ui.panelOpen && s.ui.view === "chat" && s.ui.panelTab !== "needs") s.setPanelTab("needs");
    // the ids are the dependency (joined); the panel state is read as it is when one arrives
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bot, joined]);
}

export function NeedsTab({ bot }: { bot: Bot }) {
  const s = useStore();
  const asks = selectNeeds(s, bot.name);
  const answered = selectAnswered(s, bot.name);
  const blocked = useBlockedAsks().filter((k) => k.bot === bot.name);
  // the tab shows: read the board at once when no minute's poll has yet
  useBoardNow(true);
  const now = useNow(asks.length + blocked.length > 0, 30_000);
  const [note, setNote] = useState<string | null>(null);
  useEffect(() => setNote(null), [bot.name]);
  return (
    <div className="nd" data-testid="needs-panel">
      {note && (
        <div className="nd-note" role="status" data-testid="needs-panel-note">
          {note}
        </div>
      )}
      {blocked.map((k) => (
        <BlockedCard key={k.task} ask={k} bot={bot} now={now} />
      ))}
      {asks.length === 0 && answered.length === 0 && blocked.length === 0 ? (
        <div className="pn-empty nd-empty" data-testid="needs-panel-empty">
          {t("nd.empty", { name: bot.display_name })}
        </div>
      ) : (
        asks.map((a) => <NeedCard key={`${a.key}:${a.item.request_id}`} ask={a} bot={bot} now={now} onError={setNote} />)
      )}
      {answered.map((a) => (
        <button
          key={`${a.key}:${a.item.request_id}`}
          type="button"
          className="nd-answered"
          data-testid="needs-answered"
          data-request={a.item.request_id}
          onClick={() => void s.jumpToAsk(a.key, a.item.id)}
        >
          {foldedRows(a.item).map((r) => (
            <span key={r.qid} className="nd-done" data-testid="needs-answered-line">
              <span className="nd-ok" aria-hidden="true">
                {r.answer === null ? "–" : "✓"}
              </span>
              <span className="nd-done-t" title={`${r.question} → ${r.answer ?? t("card.noAnswer")}`}>
                <span className="nd-done-q" lang={koText(r.question)}>
                  {r.question}
                </span>
                <span aria-hidden="true"> → </span>
                <span className={`nd-done-a${r.answer === null ? " none" : ""}`}>{r.answer ?? t("card.noAnswer")}</span>
              </span>
            </span>
          ))}
        </button>
      ))}
    </div>
  );
}

/** A Kanban task blocked on the person: its own kind, opened on its item page (Unblock, comment). */
function BlockedCard({ ask, bot, now }: { ask: BlockedAsk; bot: Bot; now: number }) {
  const s = useStore();
  return (
    <button type="button" className="nd-card nd-blocked" onClick={() => void s.jumpToAsk(blockedKey(ask), ask.task)} data-testid="needs-panel-blocked" data-task={ask.task}>
      <span className="nd-head">
        <Avatar bot={bot.name} size={AV.sm} />
        <b className="nd-name">{bot.display_name}</b>
        <span className="needs-tag" data-testid="needs-panel-tag">
          {t("needs.blocked")}
        </span>
        <span className="nd-time">{age(ask.ts, now)}</span>
      </span>
      <span className="nd-q">{ask.title}</span>
      {ask.typed ? (
        ask.reason && (
          <span className="nd-why" title={ask.reason} data-testid="needs-panel-reason">
            {ask.reason}
          </span>
        )
      ) : (
        <span className="nd-why" title={ask.reason || undefined} data-testid="needs-panel-reason">
          {t("needs.untyped")}
        </span>
      )}
    </button>
  );
}

function NeedCard({ ask, bot, now, onError }: { ask: NeedAsk; bot: Bot; now: number; onError: (e: string | null) => void }) {
  const s = useStore();
  const { item, key } = ask;
  const qs = questionsOf(item);
  const several = qs.length > 1;
  const draft = item.draft ?? EMPTY_DRAFT;
  const [mine, setMine] = useState(false);
  const busy = mine || !!item.sending;
  const [err, setErr] = useState<string | null>(null);
  const keys = useRef<QuestionKeys>(null);
  const context = ask.note
    .split("\n")
    .filter((l) => l.trim())
    .slice(-CONTEXT_LINES)
    .join("\n");

  const send = async (answer: Parameters<typeof s.respondClarify>[1]) => {
    if (busy) return;
    setMine(true);
    setErr(null);
    onError(null);
    const e = await respond(key, item.id, () => s.respondClarify(item.request_id, answer, key));
    setMine(false);
    if (!e) return;
    setErr(e);
    onError(e);
  };
  const save = (d: ClarifyDraft, typing?: string) => s.draftClarify(item.request_id, { ...d, typing }, key);
  // one line answered: it folds, the next opens; the last one sends every answer
  const answerStep = (q: ClarifyQuestion, pick: ClarifyPick) => {
    if (busy) return;
    const next = answerLine(draft, q.qid, pick);
    save(next);
    if (!openLine(qs, next)) void send(stepAnswers(qs, next));
  };
  const answerOne = (pick: ClarifyPick) => {
    const a = answerOf(pick, multiOf(qs[0]));
    if (a !== null && a.trim()) void send(a.trim());
  };

  const line = several ? openLine(qs, draft) : qs[0];
  // counted as the chat card counts: every line with a pick (one state, one number in both places)
  const given = Object.values(stepAnswers(qs, draft)).filter((v) => v !== null).length;
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => keys.current?.key(e);
  const from = ask.thread ? ask.thread.title || t("thread.untitled") : null;

  return (
    <div
      className="nd-card"
      tabIndex={0}
      role="group"
      aria-label={t("nd.cardLabel", { name: bot.display_name })}
      aria-busy={busy || undefined}
      data-testid="needs-card"
      data-request={item.request_id}
      onKeyDown={onKey}
    >
      <div className="nd-head">
        <Avatar bot={bot.name} size={AV.sm} />
        <b className="nd-name">{bot.display_name}</b>
        {from && (
          <span className="nd-from" title={from}>
            · {from}
          </span>
        )}
        <span className="nd-time">{shortTime(item.ts, now)}</span>
      </div>
      {context && (
        <div className="nd-ctx" lang={koText(context)} data-testid="needs-context">
          {context}
        </div>
      )}
      <AtEnd item={item} />
      {several ? (
        <ol className="nd-steps">
          {qs.map((q, i) => {
            if (draft.done.includes(q.qid)) {
              const a = pickText(draft.picks[q.qid]);
              return (
                <li key={q.qid} className="nd-done" data-testid="needs-done">
                  <span className="nd-ok" aria-hidden="true">
                    ✓
                  </span>
                  <span className="nd-done-t" title={`${q.question} → ${a ?? t("card.noAnswer")}`}>
                    <span className="nd-done-q">{q.question}</span>
                    <span aria-hidden="true"> → </span>
                    <span className={`nd-done-a${a === null ? " none" : ""}`}>{a ?? t("card.noAnswer")}</span>
                  </span>
                  <button type="button" className="nd-change" disabled={busy} onClick={() => save(changeLine(draft, q.qid))} data-testid="needs-change">
                    {t("set.change")}
                  </button>
                </li>
              );
            }
            if (q !== line) {
              return (
                <li key={q.qid} className="nd-later" data-testid="needs-later">
                  <span className="nd-n">{i + 1}</span>
                  {q.question}
                </li>
              );
            }
            return (
              <li key={q.qid} className="nd-open" data-testid="needs-open">
                <Line q={q} index={i} pick={draft.picks[q.qid] ?? EMPTY} busy={busy} keys={keys} onPick={(p, typing) => save({ ...draft, picks: { ...draft.picks, [q.qid]: p } }, typing ? q.qid : undefined)} onLeave={() => s.leaveClarify(item.request_id, q.qid, key)} onGone={(gone) => s.clarifyFieldGone(item.request_id, q.qid, key, gone)} onAnswer={(p) => answerStep(q, p)} />
              </li>
            );
          })}
        </ol>
      ) : (
        <Line q={qs[0]} index={0} pick={draft.picks.q ?? EMPTY} busy={busy} keys={keys} onPick={(p, typing) => save({ ...draft, picks: { ...draft.picks, q: p } }, typing ? "q" : undefined)} onLeave={() => s.leaveClarify(item.request_id, "q", key)} onGone={(gone) => s.clarifyFieldGone(item.request_id, "q", key, gone)} onAnswer={answerOne} />
      )}
      {(several || err) && (
        <div className="nd-acts">
          {several && (
            <>
              <span className="nd-count" data-testid="needs-count">
                {t("card.answered", { given, n: qs.length })}
                {given > 0 && given < qs.length ? t("card.skipped", { n: qs.length - given }) : ""}
              </span>
              <button type="button" className="card-btn soft nd-now" disabled={busy} onClick={() => void send(stepAnswers(qs, draft))} data-testid="needs-send-now">
                {t(given ? "nd.sendNow" : "card.skipAll")}
              </button>
            </>
          )}
          {err && <span className="card-err">{t("card.notSent", { error: err })}</span>}
        </div>
      )}
    </div>
  );
}

/** The open line: the question in bold and its choices; a pick on a one-choice question answers it, a several-choice
 *  one (or a typed answer) waits for Enter or its button. */
function Line({
  q,
  index,
  pick,
  busy,
  keys,
  onPick,
  onLeave,
  onGone,
  onAnswer,
}: {
  q: ClarifyQuestion;
  index: number;
  pick: ClarifyPick;
  busy: boolean;
  keys: React.RefObject<QuestionKeys | null>;
  onPick: (p: ClarifyPick, typing?: boolean) => void;
  onLeave: () => void;
  onGone: (gone: boolean) => void;
  onAnswer: (p: ClarifyPick) => void;
}) {
  const choices = q.choices?.filter((c) => c.trim()) ?? [];
  const multi = multiOf(q);
  const given = answerOf(pick, multi);
  const [text, setText] = useState(pick.other);
  return (
    <div className="nd-line">
      <div className="nd-q" lang={koText(q.question)} data-testid="needs-question">
        {q.question}
      </div>
      {asksSecret(q.question) && <NotHere />}
      {choices.length > 0 ? (
        <>
          <QuestionInput
            q={{ ...q, choices }}
            index={index}
            pick={pick}
            disabled={busy}
            onChange={onPick}
            onLeave={onLeave}
            onGone={onGone}
            onPickOne={(c) => onAnswer({ chosen: [c], other: "" })}
            onSubmitOther={() => given !== null && onAnswer(multi ? pick : { chosen: [], other: pick.other })}
            flat
            keys={keys}
            recommend={recommendedAt(choices)}
          />
          {(multi || pick.other.trim()) && (
            <button type="button" className="card-btn soft nd-next" disabled={busy || given === null} onClick={() => onAnswer(pick)} data-testid="needs-next">
              {t("card.answer")}
            </button>
          )}
        </>
      ) : (
        <form
          className="card-ask"
          onSubmit={(e) => {
            e.preventDefault();
            if (text.trim()) onAnswer({ chosen: [], other: text });
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && composing(e)) e.preventDefault();
          }}
        >
          <AnswerInput
            className="card-in"
            value={text}
            disabled={busy}
            placeholder={t("card.yourAnswer")}
            aria-label={t("card.answerN", { n: index + 1 })}
            onText={(other) => {
              setText(other);
              onPick({ chosen: [], other }, true);
            }}
            onLeave={onLeave}
            onGone={onGone}
          />
          <button type="submit" className="card-btn soft" disabled={busy || !text.trim()}>
            {t("card.answer")}
          </button>
        </form>
      )}
    </div>
  );
}
