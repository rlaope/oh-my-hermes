// The one activity line per turn (design rule 6). Tool/skill calls never get their own timeline rows:
// while the turn runs, the line says only "Working · 7m 12s" (the bot face's ring is the one moving mark; the step
// being run shows on hover or focus; skills have one count pill beside it); when it ends it collapses to "Worked for 2m 41s · 6 steps"
// ("· 2 of 6 steps failed" when some failed) and a click opens the steps: runs of one tool as one row each
// (groups.ts), a failed step with its reason's first line and whether the turn carried on. A finished turn that ran
// no step draws no line.
import { useId, useState, useSyncExternalStore, type KeyboardEvent, type ReactNode } from "react";
import type { SlotProps } from "../../features";
import { activityText, askOpen, ERRORS_KEPT, getStore, liveLabel, subagentEnded, THINKING, WORKING, type Step, type Turn } from "../../state/store";
import { ChevronRight, OmhBookIcon } from "../../ui";
import { elapsed } from "../../app/time";
import { useClock } from "../../app/clock";
import { t, t as tr, tx, type Key } from "../../i18n";
import { FanoutCard, rowMs } from "./Subagents";
import { DiffView, PlanList, ThinkingText } from "./Work";
import { COMPUTER_TOOL, computerLine } from "./computerSteps";
import { browserLine, isBrowserSentence } from "./browserSteps";
import { Lightbox } from "../parts/Media";
import { ERROR_OPEN_CAP, ERROR_SHOWN, StepText } from "./StepText";
import { stepVerb } from "./verbs";
import { parseOmhRecallStatus } from "./recallStatus";
import { failedSteps, groupSteps, groupTitle, hiddenRaw, recovery, whyLine } from "./groups";
import { SkillBundle } from "./SkillBundle";
import "./activity.css";

/** A fan-out still counts as running this long after its last event, though its turn ended (background). */
const FANOUT_QUIET_MS = 10 * 60_000;

export const slot = "activity";

/** A computer_use step reads as one sentence of its action and app (computerSteps.ts), never what the bot typed; a
 *  browser step as its label or action (browserSteps.ts), and `browser_cdp` as its verb and its method, never its
 *  params. Every other tool's verb comes from verbs.ts, the one table the running line uses too. */
const DAG_STATUS: Record<string, Key> = { failed: "act.dag.failed", working: "act.dag.working", stopped: "act.dag.stopped", returned: "act.dag.returned" };
/** Code-like details (commands, paths, URLs) render in mono; prose (a subagent's goal) stays text. */
const isCode = (name: string) => !["delegate_task", "web_search"].includes(name);

/** Step duration in the current language: "0.4s" / "0.4초" under a second (never "0.0"), else "38s" / "2m 41s". */
function stepTime(ms: number): string {
  return ms < 1000 ? tr("unit.s", { n: Math.max(0.1, ms / 1000).toFixed(1) }) : elapsed(ms);
}

interface Label {
  verb: string;
  code?: string;
}

/** A placeholder status word the store keeps in English, said in the current language. */
const shownLabel = (l: Label): Label => (l.verb === WORKING ? { ...l, verb: tr("act.working") } : l.verb === THINKING ? { ...l, verb: tr("row.thinking") } : l);

function LabelView({ label }: { label: Label }) {
  const recall = !label.code ? parseOmhRecallStatus(label.verb) : null;
  if (recall) {
    return (
      <span className="omh-recall-status" data-testid="omh-recall-status">
        <OmhBookIcon size={13} className="omh-recall-ic" />
        <span className="omh-recall-t">{recall.text}</span>
      </span>
    );
  }
  return (
    <>
      {label.verb}
      {label.code && (
        <>
          {" "}
          <code>{label.code}</code>
        </>
      )}
    </>
  );
}

/** "Assigned `t8-site` to a subagent · working": one plain line per dag part a delegate_task handed out. The
 *  status is read-only (nothing here reassigns); the run link opens the Runs tab on that run. */
function DagRows({ step, live }: { step: Step; live: boolean }) {
  const running = step.endedAt === undefined;
  const status = step.stopped ? "stopped" : step.ok === false ? "failed" : running ? (live ? "working" : "stopped") : "returned";
  return (
    <>
      {step.dag!.map((d) => (
        <div key={`${d.run}/${d.node}`} className={`act-step act-dag${step.ok === false ? " fail" : ""}`} data-testid="activity-dag">
          <span className="v prose">
            {tx("act.assigned", { node: <code>{d.node}</code> })}
          </span>
          <span className={`act-dag-st ${status}`} data-testid="activity-dag-status">
            {tr(DAG_STATUS[status])}
          </span>
          <button
            type="button"
            className="act-dag-open"
            onClick={() => getStore().actions.openRun(d.run)}
            data-testid="activity-dag-open"
            title={t("plans.open", { name: d.run })}
          >
            {d.run}
          </button>
        </div>
      ))}
    </>
  );
}

/** A stopped step's time: how long it had run at Stop, or, when the agent later said it finished, that it kept
 *  running and how long the command ran in all (from its own start, by the agent's count). */
function stoppedTime(step: Step, ms: number): string {
  if (!step.late) return stepTime(ms);
  return tr(step.late.ok ? "act.stepLate" : "act.stepLateFailed", { t: stepTime(step.late.ms) });
}

/** The screenshot a browser or computer step captured (rule 53): a small thumbnail that opens the image lightbox. The
 *  lightbox keeps the image it opened with until the person closes it, even when the page's bound (SHOTS_TOTAL) drops
 *  the thumbnail meanwhile; StepRow renders this for every step so it stays mounted then. */
function StepShot({ url, line }: { url?: string; line: string }) {
  const [viewing, setViewing] = useState<string | null>(null);
  const name = tr("act.shot", { step: line });
  return (
    <>
      {url && (
        <button
          type="button"
          className="act-shot"
          data-testid="activity-step-shot"
          aria-label={tr("act.shotOpen", { step: line })}
          title={name}
          onClick={() => setViewing(url)}
        >
          <img src={url} alt="" draggable={false} />
        </button>
      )}
      {viewing && <Lightbox url={viewing} name={name} onClose={() => setViewing(null)} />}
    </>
  );
}

/** One step row. `io` (a read-only session view, `src/harness/AgentChat`): the call's full input and result, shown
 *  under the row when it is opened, the way a file edit opens to its diff. `shot`: the step's screenshot (rule 53).
 *  A terminal step with a `# comment` label reads as that label, and opens to its command (`raw` shows it at once).
 *  A failed step has a red edge and, under it, the first line of why it failed ("no output" without a reason) and
 *  `recover`'s soft note; when its end said why (rule 57) it opens to that text: its first ERROR_SHOWN lines, "+N
 *  lines" for the rest. Each opened block copies, renders colour codes, and shows Raw. */
export function StepRow({
  step,
  live,
  now,
  io,
  shot,
  recover,
  raw,
}: {
  step: Step;
  live: boolean;
  now: number;
  io?: { input: string; result: string };
  shot?: string;
  recover?: "carried" | "unrecovered" | null;
  raw?: boolean;
}) {
  // a file edit that carries its change opens to it (closed by default: a long change never moves the chat)
  const [diffOpen, setDiffOpen] = useState(false);
  if (step.name === "delegate_task" && step.dag?.length) return <DagRows step={step} live={live} />;
  const stopped = !!step.stopped;
  const failed = step.ok === false && !stopped;
  const running = step.endedAt === undefined;
  const ms = (step.endedAt ?? now) - step.startedAt;
  const diff = step.diff?.length ? step.diff : null;
  const error = failed && step.error ? step.error : null;
  // its text was dropped for newer failures (ERRORS_KEPT): it still opens, to say so
  const dropped = failed && !error && !!step.errorDropped;
  // a labelled command: the label is the title, the command itself is what the row opens to
  const labelled = !!step.label && step.name === "terminal";
  const command = labelled && step.detail ? step.detail : null;
  const why = failed && !dropped ? (error ? whyLine(error) : "") || tr("act.noOutput") : null;
  const opens = !!diff || !!io || !!error || dropped || (!!command && !raw);
  const cu =
    step.name === COMPUTER_TOOL
      ? computerLine(step.action, step.detail, false)
      : isBrowserSentence(step.name)
        ? browserLine(step.name, step.action, step.detail, false)
        : null;
  const pic = <StepShot url={shot} line={cu ?? (labelled ? step.label! : step.detail ? `${stepVerb(step.name)} ${step.detail}` : stepVerb(step.name))} />;
  const row = (
    <div
      className={`act-step${step.name === "skill_view" || step.name === "skill_use" ? " act-step-skill" : ""}${failed ? " fail" : ""}${stopped ? " stopped" : ""}${opens ? " has-diff" : ""}${diffOpen ? " open" : ""}`}
      data-testid="activity-step"
      data-ok={stopped ? "stopped" : failed ? "false" : running ? "running" : "true"}
      {...(step.late ? { "data-late": step.late.ok ? "done" : "failed" } : {})}
      {...(opens
        ? {
            role: "button",
            tabIndex: 0,
            "aria-expanded": diffOpen,
            onClick: () => setDiffOpen((o) => !o),
            onKeyDown: (e: KeyboardEvent) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                setDiffOpen((o) => !o);
              }
            },
          }
        : {})}
    >
      {stopped && <span className="act-ic interrupted" aria-hidden>■</span>}
      {running && live && !stopped && <span className="act-pulse" data-testid="activity-step-now" aria-hidden />}
      <span className="k">{stopped ? tr("act.stoppedVerb") : labelled ? step.label : (cu ?? stepVerb(step.name))}</span>
      {cu !== null
        ? stopped && <span className="v prose">{cu}</span>
        : labelled
          ? stopped && <span className="v prose">{step.label}</span>
          : step.detail &&
        (isCode(step.name) ? (
          <code className="v" title={step.detail}>
            {step.detail}
          </code>
        ) : (
          <span className="v prose" title={step.detail}>
            {step.detail}
          </span>
        ))}
      {!opens && pic}
      <span className="s" data-testid="activity-step-time">
        {step.untimed ? "" : running && live ? "…" : stopped ? stoppedTime(step, ms) : stepTime(ms)}
      </span>
      {opens && (
        <span className="act-chev" aria-hidden>
          <ChevronRight size={9} />
        </span>
      )}
    </div>
  );
  // what shows under the row without opening it: the command when raw commands are shown, why it failed, and what
  // came after it
  const under = (
    <>
      {command && (raw || diffOpen) && (
        <code className="act-raw" data-testid="activity-step-raw" title={command}>
          {command}
        </code>
      )}
      {why !== null && (
        <span className="act-why" data-testid="activity-step-why" title={why}>
          {why}
        </span>
      )}
      {failed && recover && (
        <span className={`act-rec ${recover}`} data-testid="activity-step-recovery">
          {tr(recover === "carried" ? "act.carried" : "act.unrecovered")}
        </span>
      )}
    </>
  );
  if (!opens)
    return (
      <>
        {row}
        {under}
      </>
    );
  return (
    <>
      {row}
      {under}
      {pic}
      {diffOpen && diff && <DiffView files={diff} />}
      {diffOpen && error && (
        <div className="act-io" data-testid="activity-step-error">
          <StepText
            text={error}
            kind="error"
            label={tr("act.error")}
            testId="activity-step-error-block"
            fold={{ shown: ERROR_SHOWN, cap: ERROR_OPEN_CAP }}
            note={step.errorCut ? tr("act.errorCut") : undefined}
          />
        </div>
      )}
      {diffOpen && dropped && (
        <div className="act-io" data-testid="activity-step-error">
          <div className="act-tx error" data-testid="activity-step-error-block">
            <div className="act-tx-h">
              <span className="act-tx-l">{tr("act.error")}</span>
            </div>
            <div className="act-tx-note" data-testid="activity-step-error-dropped">
              {tr("act.errorDropped", { n: ERRORS_KEPT })}
            </div>
          </div>
        </div>
      )}
      {diffOpen && io && (
        <div className="act-io" data-testid="activity-step-io">
          {io.input && <StepText text={io.input} kind="in" label={tr("act.input")} testId="activity-step-input" />}
          {io.result && <StepText text={io.result} kind={failed ? "error" : "out"} label={tr(failed ? "act.error" : "act.result")} testId="activity-step-result" />}
        </div>
      )}
    </>
  );
}

/** A run of one tool's steps as one row ("Checking the environment — 6 commands", "Ran 6 commands") with their time
 *  together; a click (or `raw`) opens the steps themselves, each with its command. */
function GroupRow({ steps, label, live, now, raw, shotOf }: { steps: Step[]; label?: string; live: boolean; now: number; raw: boolean; shotOf: (id: string) => string | undefined }) {
  const skillGroup = steps[0].name === "skill_view" || steps[0].name === "skill_use";
  const [open, setOpen] = useState(skillGroup);
  const shown = open || raw;
  const ms = steps.reduce((k, s) => k + ((s.endedAt ?? now) - s.startedAt), 0);
  const toggle = () => setOpen((o) => !o);
  return (
    <>
      <div
        className={`act-step act-grp${shown ? " open" : ""}`}
        data-testid="activity-group"
        data-n={steps.length}
        role="button"
        tabIndex={0}
        aria-expanded={shown}
        onClick={toggle}
        onKeyDown={(e: KeyboardEvent) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            toggle();
          }
        }}
      >
        <span className="k">{groupTitle(steps[0].name, steps.length, label)}</span>
        <span className="s" data-testid="activity-group-time">
          {stepTime(ms)}
        </span>
        <span className="act-chev" aria-hidden>
          <ChevronRight size={9} />
        </span>
      </div>
      {shown && (
        <div className={`act-grp-in${skillGroup ? " act-grp-skills" : ""}`} data-testid="activity-group-steps">
          {steps.map((s) => (
            <StepRow key={s.id} step={s} live={live} now={now} shot={shotOf(s.id)} raw />
          ))}
        </div>
      )}
    </>
  );
}

const noUpdates = () => () => {};

export default function Activity({ bot, item, live }: SlotProps["activity"]) {
  const t = item.turn;
  const [open, setOpen] = useState(false);
  // "Show N raw commands": every group opened and every labelled command shown
  const [raw, setRaw] = useState(false);
  // the app's one clock: the elapsed time here and a subagent row's time below read the same instant
  const now = useClock(live);
  const total = elapsed((t.endedAt ?? now) - t.startedAt, t.endedAt === undefined);
  // while the line names a subagent that is still out ("Asking `Count lines of b.txt`"), its time is that subagent's,
  // the number its row in the card shows; otherwise the turn's
  const last = t.steps[t.steps.length - 1];
  const named = live && last?.name === "delegate_task" && last.endedAt === undefined && liveLabel(t).code === last.detail;
  const sub = named ? t.fanouts?.flatMap((f) => f.subs).find((x) => x.id === last.id && !subagentEnded(x)) : undefined;
  const shownTime = sub ? elapsed(rowMs(sub, now), true) : total;
  // what the details show: a delegate_task that handed out dag parts is one row per part
  const n = t.steps.reduce((k, st) => k + (st.name === "delegate_task" && st.dag?.length ? st.dag.length : 1), 0);
  const state = live ? "live" : t.outcome === "interrupted" || t.outcome === "ended" || t.outcome === "error" ? t.outcome : "done";
  const canOpen = n > 0;
  // the turn waits on the person (an approval or a question of this chat is open): the needs dot, as the bot's
  // sidebar row shows, never the working spinner (a blocked turn is not busy)
  // Collapsed, finished steps have everything in the row. Opening reads current screenshots.
  // A background subagent may still update after the parent turn finishes.
  const store = getStore();
  const tracking = live || open || !!t.fanouts?.length;
  const read = () => tracking ? store.getState().chats[bot] : undefined;
  const chat = useSyncExternalStore(tracking ? store.subscribeView : noUpdates, read, read);
  const items = chat?.items;
  const entries = open ? groupSteps(t.steps) : [];
  const hidden = hiddenRaw(entries);
  const shotOf = (id: string) => chat?.shots?.find((x) => x.id === id)?.url;
  const waits = live && !!items?.some((i) => (i.kind === "approval" || i.kind === "clarify") && askOpen(items, i));

  const failed = failedSteps(t.steps);
  const warn = state === "done" && failed > 0;
  // while it runs the line says only that the bot works (or what it waits on) and for how long; what it does now is
  // the hover/focus tip the line's button points at
  const tipId = useId();
  const word = waits && (t.status === tr("live.waitApproval") || t.status === tr("live.waitAnswer")) ? t.status : tr("ui.working");
  // a finished turn that ran no step has no line (the Timeline drops its row unless thinking shows under it)
  const bare = state === "done" && n === 0;
  let summary: ReactNode = "";
  if (warn) summary = tx("act.workedFailed", { t: total, fail: <span className="act-fail-n">{tr("act.nFailed", { k: failed, n })}</span> });
  else if (state === "done") summary = n === 1 ? tr("act.worked1", { t: total }) : tr("act.worked", { t: total, n });
  else if (state === "interrupted") summary = tr("act.stopped", { t: total });
  else if (state === "ended") summary = tr("act.ended", { t: total });
  else if (state === "error") summary = `${tr("act.failedAfter", { t: total })}${t.error ? ` · ${t.error}` : ""}`;

  return (
    <div className={`act${open ? " open" : ""}`} data-testid="activity" data-state={state} data-failed={failed || undefined}>
      {!bare && (
        <div className="act-head">
          <button
            type="button"
            className="act-h"
            data-testid="activity-toggle"
            aria-expanded={canOpen ? open : undefined}
            aria-describedby={live ? tipId : undefined}
            disabled={!canOpen}
            onClick={() => setOpen((o) => !o)}
          >
            {waits ? (
              <span className="act-ic waiting" data-testid="activity-waiting" aria-hidden />
            ) : live ? null : (
              <span className={`act-ic ${warn ? "warn" : state}`} data-testid="activity-icon" aria-hidden>
                {warn || state === "error" ? "!" : state === "done" ? "✓" : "■"}
              </span>
            )}
            {live ? (
              <span className="act-live" data-testid="activity-text">
                {word}
              </span>
            ) : (
              <span className={`act-sum${state === "error" ? " wrap" : ""}`} data-testid="activity-text">
                {summary}
              </span>
            )}
            {live && (
              <span className="act-el" data-testid="activity-elapsed">
                {shownTime}
              </span>
            )}
            {canOpen && (
              <span className="act-chev" aria-hidden>
                <ChevronRight size={10} />
              </span>
            )}
          </button>
          {t.skills.length > 0 && <SkillBundle bot={bot} names={t.skills} />}
        </div>
      )}
      {/* what the bot does now: shown while the face's ring or the line is hovered, or the
          line has focus (activity.css, chat.css) */}
      {live && (
        <span className="act-now" id={tipId} role="tooltip" data-testid="activity-now">
          <span className="act-now-t" data-testid="activity-now-text">
            <LabelView label={shownLabel(liveLabel(t))} />
          </span>
        </span>
      )}
      {t.thinking && <ThinkingText text={t.thinking} />}
      {t.fanouts?.map((f) => (
        <FanoutCard key={f.key} fan={f} live={live || now - f.updatedAt < FANOUT_QUIET_MS} bot={bot} />
      ))}
      {open && canOpen && (
        <div className="act-det" data-testid="activity-details">
          {entries.map((e) =>
            e.kind === "group" ? (
              <GroupRow key={e.steps[0].id} steps={e.steps} label={e.label} live={live} now={now} raw={raw} shotOf={shotOf} />
            ) : (
              <StepRow
                key={e.step.id}
                step={e.step}
                live={live}
                now={now}
                shot={shotOf(e.step.id)}
                recover={recovery(t.steps, t.steps.indexOf(e.step), live)}
                raw={raw}
              />
            ),
          )}
          {hidden > 0 && (
            <button type="button" className="act-raw-tog" data-testid="activity-raw-toggle" aria-pressed={raw} onClick={() => setRaw((r) => !r)}>
              {raw ? tr("act.rawHide") : tr("act.rawShow", { n: hidden })}
            </button>
          )}
        </div>
      )}
      {/* the agent's todo list: under the step rows, so a click on the line opens the steps right below it */}
      {t.plan && t.plan.length > 0 && <PlanList items={t.plan} />}
    </div>
  );
}
