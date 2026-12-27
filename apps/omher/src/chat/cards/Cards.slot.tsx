// Approval and clarify cards (timeline slot "cards"). While open: a small card with buttons. Once answered
// (or once its turn is over, or the gateway gave up on it) it collapses to one gray line.
//
// Keys, only while the card has focus (never global): on an approval 1 / 2 / 3 = Deny / Allow once / Allow for
// session, but none on a card that lists jobs, where a digit would read as a job's number; on a question the digit
// of a numbered choice picks it ("Other…" is the last number, never while typing in a field or composing) and Enter
// picks the focused choice or sends the text. The sidebar's Needs-you strip and ⌘J scroll a card into view and focus it.
import "./cards.css";
import { useEffect, useId, useImperativeHandle, useRef, useState, type ComponentProps, type KeyboardEvent, type Ref, type RefObject } from "react";
import type { SlotProps } from "../../features";
import type { ApprovalChoice, ApprovalJob, AskSubagent, ClarifyAnswers, ClarifyQuestion } from "../../lib/protocol";
import { jobNames } from "../../lib/notify";
import { approvalTitle, approvalTool, askOpen, keptJobs, lateMessage, ranOut, terminalPreview, useStore, type ApprovalItem, type ClarifyItem } from "../../state/store";
import { answerOf, EMPTY, pickOf, pickText, type Pick } from "./answers";
import { useAskGate } from "./askGate";
import { useSettled } from "./settled";
import { clock, EXPIRED_LABEL, Line, useFocusRequest, useLeft } from "./cardParts";
import { written } from "./written";
import { respond } from "./respond";
import { SecureCard } from "./SecureCard";
import { choiceIndexForKey, parseChoice } from "./choices";
import { riskOf } from "./risk";
import { t, type Key } from "../../i18n";
import { Popover } from "../../ui/Popover";
import { Markdown } from "../parts/Markdown";
import { koText } from "../parts/textLang";
import { asksSecret } from "./asksSecret";
import { composing, holdImeEnter } from "../../lib/ime";
import { useLow, useNarrow } from "../../app/narrow";
import { phonePage } from "../../app/remote";

export const slot = "cards";

const ALLOW_LABEL: Record<ApprovalChoice, Key> = {
  once: "card.allowedOnce",
  session: "card.allowedSession",
  always: "card.allowedAlways",
  deny: "card.denied",
};

/** Shortcuts are stable across layouts. A request can offer fewer choices. Never add a persistent grant. */
const BUTTONS: { choice: ApprovalChoice; label: Key; key: string }[] = [
  { choice: "deny", label: "card.deny", key: "1" },
  { choice: "once", label: "card.allowOnce", key: "2" },
  { choice: "session", label: "card.allowSession", key: "3" },
];

function useOpen(bot: string, item: ApprovalItem | ClarifyItem): boolean {
  const items = useStore().chats[bot]?.items ?? [];
  return askOpen(items, item);
}

function Receipt({ choice, detail }: { choice: ApprovalChoice; detail: string }) {
  return <Line icon={choice === "deny" ? "✕" : "✓"} text={t(ALLOW_LABEL[choice])} detail={detail} testid="card-line" />;
}

/** Hermes writes every job out in the description too: what is left once the rows show them (why it asks, how long an
 *  answer counts), or all of it when they differ. */
function besideJobs(description: string, jobs: ApprovalJob[]): string {
  const rows = jobs.map((j) => `${j.index}. ${j.summary}`).join("\n");
  const at = description.indexOf(rows);
  return at < 0 ? description : description.slice(at + rows.length).trim();
}

/** One checkbox per job of a schedule card, with the whole of what each would do: it is what the person agrees to. */
function Jobs({ bot, item, busy, statusId, label }: { bot: string; item: ApprovalItem; busy: boolean; statusId: string; label: string }) {
  const s = useStore();
  const jobs = item.jobs!;
  const kept = keptJobs(item);
  return (
    <div className="card-jobs" role="group" aria-label={label} data-testid="card-jobs">
      {jobs.map((j) => {
        const id = `${statusId}-${j.index}`;
        const lead = `"${j.name}" `;
        return (
          <label key={j.index} className="card-job">
            <input
              type="checkbox"
              checked={kept.includes(j)}
              disabled={busy}
              aria-labelledby={`${id}-n`}
              aria-describedby={`${id}-s`}
              onChange={(e) => s.tickJob(item.request_id, j.index, e.target.checked, bot)}
            />
            <span id={`${id}-n`} className="card-job-n" lang={koText(j.name)}>{j.name.trim() || j.index}</span>
            <span id={`${id}-s`} className="card-job-s" lang={koText(j.summary)}>
              {j.summary.startsWith(lead) ? j.summary.slice(lead.length) : j.summary}
            </span>
          </label>
        );
      })}
      <div id={statusId} className="card-jobs-count" role="status">
        {kept.length ? t("card.jobsKept", { n: kept.length, total: jobs.length }) : t("card.jobsNone")}
      </div>
    </div>
  );
}

function Approval({ bot, item }: { bot: string; item: ApprovalItem }) {
  const s = useStore();
  const open = useOpen(bot, item);
  const [busy, setBusy] = useState<ApprovalChoice | null>(null);
  const [more, setMore] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const panelId = useId();
  const jobsId = useId();
  const [err, setErr] = useState<string | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  useFocusRequest(bot, item.id, ref, open);

  const jobs = item.jobs;
  const tool = approvalTool(item);
  const gate = useAskGate({
    id: item.request_id,
    command: tool || jobs || item.denyOnly ? "" : written(item.command ?? ""),
    also: [item.title, ...(jobs ?? []).flatMap((j) => [j.name, j.summary])],
    open: open && !item.resolved && !item.expired,
    allows: item.choices.some((c) => c !== "deny"),
  });
  if (jobs && item.resolved && item.resolved !== "deny")
    return <Line icon="✓" text={t("card.allowedJobs")} detail={jobNames(keptJobs(item))} testid="card-line" />;
  const receipt = jobs ? jobNames(jobs) : tool ?? (item.command ? terminalPreview(item.command, 160) : item.title);
  if (item.resolved) return <Receipt choice={item.resolved} detail={receipt} />;
  if (item.expired && !busy) return <Line icon="–" text={t(EXPIRED_LABEL[item.expired])} detail={receipt} testid="card-line" />;
  if (!open && !busy) return <Line icon="–" text={t("card.notAnswered")} detail={receipt} testid="card-line" />;

  const pick = async (choice: ApprovalChoice) => {
    if (busy || (choice !== "deny" && gate.held)) return;
    setMore(false);
    setBusy(choice);
    setErr(null);
    const e = await respond(bot, item.id, () => s.respondApproval(item.request_id, choice, bot));
    setErr(e);
    setBusy(null);
  };
  const shown = BUTTONS.filter((b) => item.choices.includes(b.choice));
  const keyed = jobs ? [] : shown;
  const none = !!jobs && !keptJobs(item).length;
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.metaKey || e.ctrlKey || e.altKey || e.shiftKey || e.repeat || composing(e)) return;
    const b = keyed.find((x) => x.key === e.key);
    if (!b) return;
    e.preventDefault();
    if (gate.fresh) gate.miss();
    else void pick(b.choice);
  };

  const risks = jobs ? [] : riskOf(item.command || "");
  // Only separate OMH's exact plugin attribution. A plugin description is prose,
  // never a source for the command, even if it includes a shell snippet.
  const description = item.title?.trim();
  const source = tool && description?.match(/\r?\n(Asked by the OMH toolcall rule '[\w.:-]+'\.)$/u);
  const title = jobs ? t("card.scheduleJobs", { n: jobs.length })
    : item.denyOnly ? t("card.approvalNeeded")
    : item.plan ? t("card.startPlan")
    : tool ? t("card.allowTool", { tool })
    : item.command ? t("card.runCommand") : approvalTitle(description);
  const generic = description === "Allow this command?" || (item.command && (description === "Run shell command" || description === "Run this command?"));
  const reason = jobs ? besideJobs(description ?? "", jobs) : !item.plan && description && !generic && description !== title && description !== item.command ? description : null;
  const session = shown.find((b) => b.choice === "session");
  const inline = shown.filter((b) => b.choice !== "session");
  // Keep the safe first tab stop for flagged commands, plans and CLI sessions.
  const cautious = risks.length > 0 || gate.hidden || item.plan || bot.startsWith("agent:");
  if (!cautious) inline.reverse();
  const button = (b: (typeof BUTTONS)[number]) => {
    const allowJobs = !!jobs && b.choice !== "deny";
    const label = t(allowJobs ? "card.allowJobs" : b.label);
    return (
      <button
        key={b.choice}
        type="button"
        className="card-btn card-option"
        data-choice={b.choice}
        aria-keyshortcuts={jobs ? undefined : b.key}
        aria-describedby={allowJobs ? jobsId : undefined}
        title={jobs ? undefined : label + " (" + b.key + ")"}
        disabled={!!busy || (allowJobs && none) || (b.choice !== "deny" && gate.held)}
        aria-disabled={gate.fresh || undefined}
        onClick={(e) => gate.takes(e) && void pick(b.choice)}
      >
        {label}
      </button>
    );
  };
  return (
    <div
      ref={ref}
      tabIndex={-1}
      className={`card card-approval${risks.length ? " risky" : ""}`}
      data-testid="card-approval"
      role="group"
      aria-label={title}
      aria-keyshortcuts={keyed.map((b) => b.key).join(" ") || undefined}
      onKeyDown={onKey}
    >
      <div className="card-request">
        <AskedBy who={item.subagent} />
        <div className="card-title" lang={koText(title)} title={item.plan && item.title !== title ? item.title : undefined}>
          {title}
        </div>
        {jobs && <Jobs bot={bot} item={item} busy={!!busy} statusId={jobsId} label={title} />}
        {reason && (
          <div className="card-reason" data-testid="card-reason" lang={koText(reason)}>
            {source ? reason.slice(0, source.index) : reason}
          </div>
        )}
        {risks.length > 0 && (
          <div className="card-risk" data-testid="card-risk" role="note">
            <span className="card-risk-ic" aria-hidden="true">!</span>
            {risks.join(" · ")}
          </div>
        )}
        {item.denyOnly && <div className="card-reason" data-testid="card-deny-only">{t("card.denyOnly")}</div>}
        {item.command && !tool && !jobs && !item.denyOnly && (
          <div className="card-shell">
            <span aria-hidden="true">›</span>
            <pre className="card-cmd">{gate.shown}</pre>
          </div>
        )}
        {gate.notes}
        {item.plan && (
          <div className="card-plan md" data-testid="card-plan">
            <Markdown text={item.plan} />
          </div>
        )}
        {item.cwd && (
          <div className="card-cwd" title={t("card.inCwd", { cwd: item.cwd })} data-testid="card-cwd">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" aria-hidden="true">
              <path d="M2.5 5h7l2 2.5h10V19h-19z" />
            </svg>
            {item.cwd}
          </div>
        )}
      </div>
      <div className="card-options ask-row" ref={gate.row} data-missed={gate.off}>
        {gate.moved}
        {inline.map(button)}
        {(session || source) && (
          <>
            <button
              ref={trigger}
              type="button"
              className="card-more"
              aria-label={t("card.moreApproval")}
              title={t("card.moreApproval")}
              aria-expanded={more}
              aria-controls={more ? panelId : undefined}
              aria-haspopup="dialog"
              disabled={!!busy}
              onClick={() => setMore(!more)}
            >
              <svg aria-hidden="true" width="18" height="18" viewBox="0 0 18 18" fill="currentColor">
                <circle cx="3.5" cy="9" r="1.35" /><circle cx="9" cy="9" r="1.35" /><circle cx="14.5" cy="9" r="1.35" />
              </svg>
            </button>
            <Popover
              id={panelId}
              open={more}
              anchor={trigger}
              initialFocus={panel}
              width="min(232px, 100vw - 16px)"
              label={t("card.moreApproval")}
              className="approval-pop"
              onClose={(why) => {
                setMore(false);
                if (why === "escape") trigger.current?.focus();
              }}
            >
              <div ref={panel} tabIndex={-1} onBlur={(e) => {
                // WebKit can blur to null before a pointer click on the option.
                if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget) && e.relatedTarget !== trigger.current) setMore(false);
              }}>
                {session && button(session)}
                {source && <div className="card-source">{source[1]}</div>}
              </div>
            </Popover>
          </>
        )}
        {err && <span className="card-err" role="alert">{t("card.notSent", { error: err })}</span>}
      </div>
    </div>
  );
}


/** What a card needs from its question: the digit-key handler, for a card whose own frame has the focus. */
export interface QuestionKeys {
  key: (e: KeyboardEvent<HTMLElement>) => void;
}

/** The text field of an answer. Its text counts once the person leaves the field, not when another window comes to the
 *  front. `onGone` hears when it goes away (another chat, the phone's Back, a card drawn again) and when it is drawn. */
export function AnswerInput({ onText, onLeave, onGone, onBlur, ...rest }: Omit<ComponentProps<"input">, "onChange"> & { onText: (text: string) => void; onLeave: () => void; onGone: (gone: boolean) => void }) {
  const typed = useRef(false);
  const last = useRef(onGone);
  useEffect(() => {
    last.current = onGone;
  });
  useEffect(() => {
    last.current(false);
    return () => last.current(true);
  }, []);
  return (
    <input
      {...rest}
      onChange={(e) => {
        typed.current = true;
        onText(e.target.value);
      }}
      onBlur={(e) => {
        if (typed.current && document.activeElement !== e.currentTarget) {
          typed.current = false;
          onLeave();
        }
        onBlur?.(e);
      }}
    />
  );
}

/** One question's choices as numbered rows, one per line (gray when selected), plus a free-text "Other" as the
 *  last number, or just the text field. A row shows the choice without a trailing "(Recommended)" / "(권장)" (a
 *  badge instead) and splits a " — " into a title and a dimmer description; the answer is still the choice as
 *  given. The "Other…" row looks like its siblings and, once clicked, opens a text field as wide as the rows;
 *  emptied and left, it folds back into the row. `onPickOne` answers a single-select question at once. */
export function QuestionInput({
  q,
  pick,
  disabled,
  onChange,
  onLeave = () => undefined,
  onGone = () => undefined,
  index,
  onPickOne,
  onSubmitOther,
  flat,
  keys,
  recommend = -1,
}: {
  q: ClarifyQuestion;
  pick: Pick;
  disabled: boolean;
  /** `typing`: the person is in a text field, so what stands there is not an answer yet. */
  onChange: (p: Pick, typing?: boolean) => void;
  /** The person left the text field with text just typed. */
  onLeave?: () => void;
  onGone?: (gone: boolean) => void;
  index: number;
  onPickOne?: (c: string) => void;
  onSubmitOther?: () => void;
  flat?: boolean;
  keys?: Ref<QuestionKeys>;
  /** The choice to mark Recommended even without Hermes' "(Recommended)" (the Needs-you panel: its first). */
  recommend?: number;
}) {
  const choices = q.choices?.filter((c) => c.trim()) ?? [];
  const multi = !!q.multi_select && choices.length > 0;
  const [otherOpen, setOtherOpen] = useState(false);
  const otherRef = useRef<HTMLInputElement>(null);
  const toggle = (c: string) => {
    if (onPickOne && !multi) return onPickOne(c);
    const on = pick.chosen.includes(c);
    if (multi) onChange({ ...pick, chosen: on ? pick.chosen.filter((x) => x !== c) : [...pick.chosen, c] });
    else onChange({ chosen: on ? [] : [c], other: "" });
  };
  const openOther = () => {
    setOtherOpen(true);
    otherRef.current?.focus();
  };
  const onKey = (e: KeyboardEvent<HTMLElement>) => {
    if (disabled) return;
    const i = choiceIndexForKey(e, choices.length + 1);
    if (i < 0) return;
    e.preventDefault();
    if (i === choices.length) openOther();
    else toggle(choices[i]);
  };
  useImperativeHandle(keys, () => ({ key: onKey }));
  if (!choices.length) {
    return (
      <AnswerInput
        className="card-in iv-in"
        value={pick.other}
        disabled={disabled}
        placeholder={t("card.answerOpt")}
        aria-label={t("card.answerN", { n: index + 1 })}
        onText={(other) => onChange({ chosen: [], other }, true)}
        onLeave={onLeave}
        onGone={onGone}
      />
    );
  }
  const showOther = otherOpen || !!pick.other;
  // a row that sends on a press gets its mark only once picked: an empty radio would say that Submit is still to come
  const mark = (on: boolean) =>
    multi ? <span className="iv-box" aria-hidden="true">{on ? "✓" : ""}</span> : !onPickOne || on ? <span className="iv-box one" aria-hidden="true" /> : null;
  return (
    <div className={`iv-chips${flat ? " flat" : ""}`} role={multi || onPickOne ? "group" : "radiogroup"} aria-label={q.question} onKeyDown={flat ? undefined : onKey}>
      {/* the Other row stays in the list (pressed while its field is open); the field takes the next line */}
      {choices.map((c, i) => {
        const on = pick.chosen.includes(c);
        const parsed = parseChoice(c);
        const { title, desc } = parsed;
        const recommended = parsed.recommended || i === recommend;
        return (
          <button
            key={c}
            type="button"
            className={`iv-chip${on ? " on" : ""}`}
            role={onPickOne && !multi ? undefined : multi ? "checkbox" : "radio"}
            aria-checked={onPickOne && !multi ? undefined : on}
            aria-pressed={onPickOne && !multi && on ? true : undefined}
            aria-keyshortcuts={i < 9 ? String(i + 1) : undefined}
            disabled={disabled}
            onClick={(e) => {
              e.currentTarget.focus(); // WebKit (macOS) does not focus a button on click; the digit keys need it
              toggle(c);
            }}
          >
            <span className="iv-num" aria-hidden="true">{i + 1}</span>
            {mark(on)}
            <span className="iv-body">
              <span className="iv-title">
                {title}
                {recommended && " "}
                {recommended && <span className="iv-badge">{t("card.recommended")}</span>}
              </span>
              {desc && <span className="iv-desc">{desc}</span>}
            </span>
          </button>
        );
      })}
      <button
        type="button"
        className={`iv-chip iv-more${showOther ? " open" : ""}${pick.other.trim() ? " on" : ""}`}
        aria-expanded={showOther}
        aria-keyshortcuts={choices.length < 9 ? String(choices.length + 1) : undefined}
        disabled={disabled}
        onClick={(e) => {
          e.currentTarget.focus();
          setOtherOpen(true);
        }}
      >
        <span className="iv-num" aria-hidden="true">{choices.length + 1}</span>
        {mark(!!pick.other.trim())}
        <span className="iv-body">
          <span className="iv-title">{t("card.other")}</span>
        </span>
      </button>
      {showOther && (
        <AnswerInput
          ref={otherRef}
          className="card-in iv-in iv-other"
          value={pick.other}
          disabled={disabled}
          autoFocus={otherOpen && !pick.other}
          placeholder={multi ? t("card.otherMulti") : t("card.otherOne")}
          aria-label={t("card.otherN", { n: index + 1 })}
          onText={(other) => onChange({ chosen: multi ? pick.chosen : [], other }, true)}
          onLeave={onLeave}
          onGone={onGone}
          onBlur={() => {
            if (!pick.other.trim()) setOtherOpen(false);
          }}
          onKeyDown={(e) => {
            if (e.key === "Escape" && !pick.other) {
              e.stopPropagation();
              setOtherOpen(false);
            }
            if (e.key === "Enter" && onSubmitOther && !composing(e)) {
              e.preventDefault();
              onSubmitOther();
            }
          }}
        />
      )}
    </div>
  );
}

/** Several questions at once (Hermes' clarify with 2-5 questions): numbered, all answered with one Submit.
 *  Questions left blank go back as skipped. A phone, held upright or sideways, shows one question at a time and then
 *  the answers, with the Submit. */
function Interview({ bot, item, cardRef }: { bot: string; item: ClarifyItem; cardRef: RefObject<HTMLFormElement | null> }) {
  const s = useStore();
  const qs = item.questions ?? [];
  // the picks live on the ask in the store: the Needs-you panel shows the same ones
  const draft = item.draft ?? { picks: {}, done: [] };
  const picks = draft.picks;
  const [mine, setBusy] = useState(false);
  const busy = mine || !!item.sending;
  const [err, setErr] = useState<string | null>(null);
  const answers = (): ClarifyAnswers =>
    Object.fromEntries(qs.map((q) => [q.qid, answerOf(picks[q.qid] ?? EMPTY, !!q.multi_select && !!q.choices?.length)]));
  const given = Object.values(answers()).filter((v) => v !== null).length;

  const narrow = useNarrow();
  const low = useLow();
  const steps = narrow || (low && phonePage());
  // opened again: at the first question still without an answer
  const [first] = useState(() => {
    const i = Object.values(answers()).indexOf(null);
    return i < 0 ? qs.length : i;
  });
  const at = draft.at ?? first; // the answers come after the last question
  const review = steps && at >= qs.length;
  const here = useRef<HTMLDivElement>(null);
  const went = useRef(false);
  useEffect(() => {
    if (went.current) here.current?.focus();
    went.current = false;
  }, [at]);
  /** Going to another question leaves the text field: what stands there is an answer now. */
  const go = (to: number) => {
    went.current = true;
    s.draftClarify(item.request_id, { ...draft, typing: undefined, at: to }, bot);
  };
  // the second tap of a double tap on Next must not submit
  const row = useRef<HTMLDivElement>(null);
  const settled = useSettled(row, review ? item.request_id : null);

  const submit = async () => {
    if (busy) return;
    setBusy(true);
    setErr(null);
    const a = answers();
    const e = await respond(bot, item.id, () => s.respondClarify(item.request_id, a, bot));
    setErr(e);
    setBusy(false);
  };

  return (
    <form
      ref={cardRef}
      tabIndex={-1}
      className="card iv"
      onKeyDown={holdImeEnter}
      data-testid="card-interview"
      role="group"
      aria-label={t("card.questions", { n: qs.length })}
      onSubmit={(e) => {
        e.preventDefault();
        if (steps && !review) go(at + 1);
        else void submit();
      }}
    >
      <AskedBy who={item.subagent} />
      <div className="card-title">{t("card.questions", { n: qs.length })}</div>
      {qs.some((q) => asksSecret(q.question)) && <NotHere />}
      <AtEnd item={item} />
      <div ref={here} tabIndex={-1} className={steps ? "iv-step" : undefined}>
        {review ? (
          <>
            <div className="iv-text">{t("card.review")}</div>
            <ul className="iv-sum" data-testid="iv-review">
              {qs.map((q, i) => {
                const a = pickText(picks[q.qid]);
                return (
                  <li key={q.qid}>
                    <div className="iv-sum-t">
                      <span className="iv-hint">{q.question}</span>
                      <span className={a === null ? "iv-hint" : undefined}>{a ?? t("card.noAnswer")}</span>
                    </div>
                    <button type="button" className="card-btn soft" disabled={busy} aria-label={`${t("set.change")}: ${q.question}`} onClick={() => go(i)}>
                      {t("set.change")}
                    </button>
                  </li>
                );
              })}
            </ul>
          </>
        ) : (
          <ol className="iv-list">
            {qs.map((q, i) => steps && i !== at ? null : (
              <li key={q.qid} className="iv-q" data-testid="iv-question">
                <div className="iv-text">
                  {steps ? (
                    <>
                      <span className="iv-n" aria-hidden="true" data-testid="iv-step">{i + 1}/{qs.length}</span>
                      <span className="vh">{t("card.step", { i: i + 1, n: qs.length })} </span>
                    </>
                  ) : (
                    <span className="iv-n">{i + 1}</span>
                  )}
                  {q.question}
                  {q.choices?.length ? <span className="iv-hint"> · {q.multi_select ? t("card.pickAny") : t("card.pickOne")}</span> : null}
                </div>
                <QuestionInput
                  q={q}
                  index={i}
                  pick={picks[q.qid] ?? EMPTY}
                  disabled={busy}
                  onChange={(p, typing) => s.draftClarify(item.request_id, { ...draft, ...(steps ? { at } : {}), picks: { ...picks, [q.qid]: p }, typing: typing ? q.qid : undefined }, bot)}
                  onLeave={() => s.leaveClarify(item.request_id, q.qid, bot)}
                  onGone={(gone) => s.clarifyFieldGone(item.request_id, q.qid, bot, gone)}
                />
              </li>
            ))}
          </ol>
        )}
      </div>
      <div ref={row} className={`card-acts${steps ? " iv-nav ask-row" : ""}`} data-missed={settled.off || undefined}>
        {steps && (
          <button type="button" className="card-btn soft" disabled={busy || at === 0} onClick={() => go(at - 1)}>
            {t("card.prev")}
          </button>
        )}
        {steps && !review ? (
          <button key="next" type="submit" className="card-btn primary iv-fwd" disabled={busy}>
            {t("card.next")}
          </button>
        ) : (
          <button key="submit" type="submit" className="card-btn primary iv-fwd" disabled={busy || !given} onClick={(e) => review && !settled.takes(e) && e.preventDefault()}>
            {t("card.submit")}
          </button>
        )}
        {/* one at a time it waits for the answers: beside Next, a finger that misses would skip the card */}
        {!given && (!steps || review) && (
          <button type="button" className="card-btn soft" disabled={busy} onClick={(e) => (!review || settled.takes(e)) && void submit()} data-testid="iv-skip-all">
            {t("card.skipAll")}
          </button>
        )}
        {(!steps || review) && (
          <span className="iv-count" data-testid="iv-count">
            {t("card.answered", { given, n: qs.length })}
            {given > 0 && given < qs.length ? t("card.skipped", { n: qs.length - given }) : ""}
          </span>
        )}
        {steps && <span className="vh" aria-live="polite">{settled.missed > 0 && <span key={settled.missed}>{t("ask.moved")}</span>}</span>}
        {err && <span className="card-err">{t("card.notSent", { error: err })}</span>}
      </div>
    </form>
  );
}

/** "Subagent · Write c.txt via echo asks": over a card raised inside a subagent, so the person knows who asks. */
function AskedBy({ who }: { who?: AskSubagent }) {
  if (!who) return null;
  return (
    <div className="card-who" data-testid="card-subagent" title={who.name}>
      {t("card.subagentAsks", { name: who.name || t("sub.untitled", { n: 1 }) })}
    </div>
  );
}

function Clarify({ bot, item }: { bot: string; item: ClarifyItem }) {
  const s = useStore();
  const open = useOpen(bot, item);
  const [mine, setBusy] = useState(false);
  // an answer on its way from here or from the Needs-you panel: one send, both places wait for it
  const busy = mine || !!item.sending;
  const [err, setErr] = useState<string | null>(null);
  // the pick lives on the ask in the store: the Needs-you panel shows the same one
  const draft = item.draft ?? { picks: {}, done: [] };
  const pick = draft.picks.q ?? EMPTY;
  const setPick = (p: Pick, typing?: boolean) => s.draftClarify(item.request_id, { ...draft, picks: { ...draft.picks, q: p }, typing: typing ? "q" : undefined }, bot);
  const leavePick = () => s.leaveClarify(item.request_id, "q", bot);
  const pickGone = (gone: boolean) => s.clarifyFieldGone(item.request_id, "q", bot, gone);
  const keys = useRef<QuestionKeys>(null);
  const ref = useRef<HTMLDivElement>(null);
  const formRef = useRef<HTMLFormElement>(null);
  const interview = (item.questions?.length ?? 0) > 1;
  useFocusRequest(bot, item.id, interview ? formRef : ref, open);

  const detail = interview ? t("card.questions", { n: item.questions!.length }) : item.question;
  if (item.answer !== undefined) return <Folded bot={bot} item={item} />;
  if (!busy && !bot.startsWith("agent:") && ranOut(item, open, Date.now())) return <TimedOut bot={bot} item={item} detail={detail} />;
  if (item.expired && !busy) return <Line icon="–" text={t(EXPIRED_LABEL[item.expired])} detail={detail} testid="card-line" />;
  if (!open && !busy) return <Line icon="–" text={t("card.notAnswered")} detail={detail} testid="card-line" />;
  if (interview) return <Interview bot={bot} item={item} cardRef={formRef} />;

  const answer = async (a: string) => {
    if (!a.trim() || busy) return;
    setBusy(true);
    setErr(null);
    const e = await respond(bot, item.id, () => s.respondClarify(item.request_id, a.trim(), bot));
    setErr(e);
    setBusy(false);
  };
  const choices = item.choices?.filter((c) => c.trim()) ?? [];
  const multi = !!item.multi && choices.length > 0;
  const q: ClarifyQuestion = { qid: "q", question: item.question, choices, multi_select: multi };
  const given = answerOf(pick, multi);

  return (
    <div
      ref={ref}
      tabIndex={-1}
      className="card"
      data-testid="card-clarify"
      role="group"
      aria-label={t("card.question")}
      onKeyDown={choices.length ? (e) => keys.current?.key(e) : undefined}
    >
      <AskedBy who={item.subagent} />
      <div className="card-title" lang={koText(item.question)}>
        {item.question}
      </div>
      {asksSecret(item.question) && <NotHere />}
      <AtEnd item={item} />
      {choices.length > 0 && (
        <QuestionInput
          q={q}
          index={0}
          pick={pick}
          disabled={busy}
          onChange={setPick}
          onLeave={leavePick}
          onGone={pickGone}
          onPickOne={(c) => void answer(c)}
          onSubmitOther={() => void answer(multi ? given ?? "" : pick.other)}
          flat
          keys={keys}
        />
      )}
      <div className="card-acts">
        {choices.length > 0 ? (
          (multi || pick.other.trim()) && (
            <button type="button" className="card-btn soft" disabled={busy || given === null} onClick={() => void answer(given ?? "")}>
              {t("card.answer")}
            </button>
          )
        ) : (
          <form
            className="card-ask"
            onKeyDown={holdImeEnter}
            onSubmit={(e) => {
              e.preventDefault();
              void answer(pick.other);
            }}
          >
            <AnswerInput
              className="card-in"
              value={pick.other}
              disabled={busy}
              placeholder={t("card.yourAnswer")}
              aria-label={t("card.yourAnswer")}
              onText={(other) => setPick({ chosen: [], other }, true)}
              onLeave={leavePick}
              onGone={pickGone}
            />
            <button type="submit" className="card-btn soft" disabled={busy || !pick.other.trim()}>
              {t("card.answer")}
            </button>
          </form>
        )}
        {err && <span className="card-err">{t("card.notSent", { error: err })}</span>}
      </div>
    </div>
  );
}

const choicesOf = (q: { choices?: string[] | null }) => q.choices?.filter((c) => c.trim()) ?? [];
const multiPick = (q: { choices?: string[] | null; multi_select?: boolean }) => !!q.multi_select && choicesOf(q).length > 0;

/** A question whose time ran out. It can still be answered: the picks go to the bot as a message, only on a press. A
 *  question that seems to ask for a secret is not offered, as a message stays in the chat. */
function TimedOut({ bot, item, detail }: { bot: string; item: ClarifyItem; detail: string }) {
  const s = useStore();
  const draft = item.draft ?? { picks: {}, done: [] };
  // time ran out while the person was in the field: it opens again at once, with the text and the cursor
  const typing = useRef(document.activeElement?.matches("input.card-in") ? draft.typing : undefined);
  const [open, setOpen] = useState(!!typing.current);
  const form = useRef<HTMLFormElement>(null);
  useEffect(() => {
    if (!open) return;
    const field = form.current?.querySelector<HTMLInputElement>(`[data-qid="${CSS.escape(typing.current ?? "")}"] input.card-in`);
    typing.current = undefined;
    (field ?? form.current)?.focus();
    field?.setSelectionRange(field.value.length, field.value.length);
  }, [open]);
  const got = item.got ?? {};
  const all = item.questions ?? [{ qid: item.qid ?? "q", question: item.question }];
  const some = all.some((q) => got[q.qid] !== undefined);
  const qs = (item.questions ?? [{ qid: "q", question: item.question, choices: item.choices, multi_select: item.multi }]).filter((q) => !asksSecret(q.question));
  const line = (
    <div role="status">
      <Line icon="–" text={t(item.late ? "card.lateSent" : EXPIRED_LABEL.timeout)} testid="card-line"
        detail={some ? t("card.botGot", { given: Object.keys(got).length, n: all.length }) : detail} />
    </div>
  );
  const had = some && (
    <ul className="card-got" data-testid="card-got">
      {all.map((q) => (
        <li key={q.qid}>
          {q.question} → {got[q.qid] === undefined ? <span className="none">{t("card.noAnswer")}</span> : pickText(pickOf(got[q.qid], choicesOf(q), multiPick(q)))}
        </li>
      ))}
    </ul>
  );
  if (item.late || !qs.length) return <>{line}{had}</>;
  return (
    <>
      <div className="card-late">
        {line}
        <button type="button" className="card-late-b" aria-expanded={open} onClick={() => setOpen(!open)} data-testid="card-late">
          {t(open ? "page.close" : "card.answerLate")}
        </button>
      </div>
      {had}
      {open && (
        <form
          ref={form}
          tabIndex={-1}
          className="card iv"
          role="group"
          aria-label={t("card.answerLate")}
          data-testid="card-late-form"
          onKeyDown={holdImeEnter}
          onSubmit={(e) => {
            e.preventDefault();
            void s.answerLate(item.request_id, bot);
          }}
        >
          <div className="ask-end">
            {t("card.lateNote")}
            {some && ` ${t("card.lateOnly")}`}
            {!item.got && item.saves === "timeout" && ` ${t("card.gotUnknown")}`}
          </div>
          <ol className="iv-list">
            {qs.map((q, i) => (
              <li key={q.qid} className="iv-q" data-qid={q.qid}>
                <div className="iv-text">
                  {qs.length > 1 && <span className="iv-n">{i + 1}</span>}
                  {q.question}
                  {q.choices?.length ? <span className="iv-hint"> · {q.multi_select ? t("card.pickAny") : t("card.pickOne")}</span> : null}
                </div>
                <QuestionInput
                  q={q}
                  index={i}
                  pick={draft.picks[q.qid] ?? EMPTY}
                  disabled={false}
                  onChange={(p, typing) => s.draftClarify(item.request_id, { ...draft, picks: { ...draft.picks, [q.qid]: p }, typing: typing ? q.qid : undefined }, bot)}
                  onLeave={() => s.leaveClarify(item.request_id, q.qid, bot)}
                  onGone={(gone) => s.clarifyFieldGone(item.request_id, q.qid, bot, gone)}
                />
              </li>
            ))}
          </ol>
          <div className="card-acts">
            <button type="submit" className="card-btn primary" disabled={!lateMessage(item)}>
              {t("card.sendLate")}
            </button>
          </div>
        </form>
      )}
    </>
  );
}

/** One folded row per question: what was asked and what went back ("no answer" for a skipped one). */
export function foldedRows(item: ClarifyItem): { qid: string; question: string; answer: string | null }[] {
  const qs = item.questions ?? [];
  if (qs.length > 1 && item.answers) {
    return qs.map((q) => {
      const choices = q.choices?.filter((c) => c.trim()) ?? [];
      return { qid: q.qid, question: q.question, answer: pickText(pickOf(item.answers![q.qid], choices, !!q.multi_select && choices.length > 0)) };
    });
  }
  const choices = item.choices?.filter((c) => c.trim()) ?? [];
  const answer = item.answer ?? null;
  const question = qs.length > 1 ? t("card.questions", { n: qs.length }) : item.question;
  return [{ qid: "q", question, answer: pickText(pickOf(answer, choices, !!item.multi && choices.length > 0)) ?? answer }];
}

/** An answered question in the timeline: one muted line per question, "question → answer"; a click opens the
 *  card as it was answered (read-only) under it. The Needs-you panel's folded copy scrolls to it (focusAsk). */
function Folded({ bot, item }: { bot: string; item: ClarifyItem }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLButtonElement>(null);
  useFocusRequest(bot, item.id, ref, true);
  const rows = foldedRows(item);
  return (
    <div className="card-fold-w">
      <button
        ref={ref}
        type="button"
        className="line card-line card-fold"
        data-testid="card-line"
        aria-expanded={open}
        title={open ? t("card.foldHide") : t("card.foldShow")}
        onClick={() => setOpen(!open)}
      >
        {rows.map((r) => (
          <span key={r.qid} className="card-qa" data-testid="card-qa">
            <span className="line-ic">{r.answer === null ? "–" : "✓"}</span>
            <span className="card-qa-q" lang={koText(r.question)}>
              {r.question}
            </span>
            <span className="card-qa-to" aria-hidden="true">
              →
            </span>
            <span className={`card-qa-a${r.answer === null ? " none" : ""}`}>{r.answer ?? t("card.noAnswer")}</span>
          </span>
        ))}
      </button>
      {open && <Answered item={item} />}
    </div>
  );
}

/** The full card of an answered question, read-only: each question with what was picked. */
function Answered({ item }: { item: ClarifyItem }) {
  const qs: ClarifyQuestion[] =
    item.questions && item.questions.length > 1
      ? item.questions
      : [{ qid: "q", question: item.question, choices: item.choices, multi_select: !!item.multi }];
  const picked = (q: ClarifyQuestion): Pick => {
    const choices = q.choices?.filter((c) => c.trim()) ?? [];
    const multi = !!q.multi_select && choices.length > 0;
    return pickOf(qs.length > 1 ? item.answers?.[q.qid] : item.answer, choices, multi);
  };
  return (
    <div className="card iv card-answered" data-testid="card-answered" role="group" aria-label={t("card.question")}>
      <AskedBy who={item.subagent} />
      <ol className="iv-list">
        {qs.map((q, i) => (
          <li key={q.qid} className="iv-q">
            <div className="iv-text">
              {qs.length > 1 && <span className="iv-n">{i + 1}</span>}
              {q.question}
            </div>
            <QuestionInput q={q} index={i} pick={picked(q)} disabled onChange={() => undefined} />
          </li>
        ))}
      </ol>
    </div>
  );
}

/** How long Hermes still waits, and, before the first pick, what happens then: the picks reach the bot even when the
 *  person never presses Submit. Nothing when neither is known. */
export function AtEnd({ item }: { item: ClarifyItem }) {
  const left = useLeft(item.until, true);
  const kept = item.saves === "timeout" && (item.questions ?? [item]).some((q) => !asksSecret(q.question));
  // what goes by itself is only what the bridge has: a pick that did not reach it is not promised
  const lost = !!item.unsaved?.length;
  const q = (item.questions?.length ?? 0) > 1 ? item.questions! : [{ qid: "q", question: item.question, choices: item.choices, multi_select: item.multi }];
  const other = q.flatMap((x) => {
    const has = item.unsaved?.includes(x.qid) ? item.kept?.[x.qid]?.answer : null;
    return has ? [{ qid: x.qid, text: `${x.question} → ${pickText(pickOf(has, choicesOf(x), multiPick(x)))}` }] : [];
  });
  if (left === undefined && !kept && !lost) return null;
  return (
    <div className="ask-end" data-testid="ask-end">
      {left !== undefined && (
        <span className="ask-left" role="timer" data-testid="ask-left">
          {t("secure.left", { time: clock(left) })}
        </span>
      )}
      {left !== undefined && (kept || lost) && " · "}
      {(kept || lost) && t(lost ? "card.notSaved" : "card.atEnd")}
      {other.map((o) => (
        <div key={o.qid} data-testid="ask-saved">
          {t("card.savedSoFar", { answer: o.text })}
        </div>
      ))}
    </div>
  );
}

export const NotHere = () => <div className="secure-note" data-testid="ask-secret">{t("secure.notHere")}</div>;

export default function Cards({ bot, item }: SlotProps["cards"]) {
  if (item.kind === "receipt") {
    const tool = approvalTool(item);
    return <Receipt choice={item.resolved} detail={tool ?? terminalPreview(item.command, 160)} />;
  }
  if (item.kind === "secure") return <SecureCard bot={bot} item={item} />;
  return item.kind === "approval" ? <Approval bot={bot} item={item} /> : <Clarify bot={bot} item={item} />;
}
