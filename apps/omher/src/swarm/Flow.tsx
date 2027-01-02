import { useRef, useState, useSyncExternalStore } from "react";
import { getDraft, onDraftChange, swarmDraftKey } from "../app/drafts";
import { elapsed } from "../app/time";
import { useNow } from "../elsewhere/useNow";
import { t } from "../i18n";
import type { Bot } from "../lib/protocol";
import { AV, Avatar, ChevronRight, LiveRing } from "../ui";
import { PoseAvatar } from "../ui/LiveAvatar";
import { answerOf, attention, goalTitle, isFinished, poseOf, progress, stages, stateOf, type Stage, type TicketState } from "./model";
import { caption, Faces, nameOf, Owner } from "./people";
import { SwarmResult } from "./SwarmResult";
import type { SwarmParams, SwarmRun, SwarmTicket } from "./types";
import { beforeRetry, sendDraft } from "./send";
import "./flow.css";

export type Mutate = (params: SwarmParams) => Promise<boolean>;
type Pick = (id: string) => void;

const shapes: Record<TicketState, React.ReactNode> = {
  pending: <circle cx="8" cy="8" r="5.5" strokeDasharray="2 2"/>,
  running: <><circle cx="8" cy="8" r="5.5"/><path d="M8 2.5a5.5 5.5 0 0 1 0 11Z" fill="currentColor" stroke="none"/></>,
  paused: <><circle cx="8" cy="8" r="6"/><path d="M6.4 5.8v4.4m3.2-4.4v4.4"/></>,
  blocked: <><circle cx="8" cy="8" r="6"/><path d="M8 4.8v3.8m0 2.3v.1"/></>,
  done: <><circle cx="8" cy="8" r="6"/><path d="m5.5 8 1.7 1.7 3.6-3.6"/></>,
  cancelled: <><circle cx="8" cy="8" r="6"/><path d="m6 6 4 4m0-4-4 4"/></>,
};
export function StateGlyph({ state, size = 16 }: { state: TicketState; size?: number }) {
  return <svg className="sw-glyph" width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{shapes[state]}</svg>;
}

const phases = { plan: "planning", work: "running", review: "reviewing", synthesis: "synthesizing" } as const;
export function stateLabel(ticket: { role: SwarmTicket["role"] }, state: TicketState) {
  if (state === "running") return t(`swarm.${phases[ticket.role]}`);
  return state === "done" && ticket.role === "review" ? t("swarm.passedReview") : t(`swarm.${state}`);
}
export const ticketTitle = (ticket: SwarmTicket) => ticket.role === "work" ? ticket.title : t(`swarm.${ticket.role}Title`);

function Clock({ started }: { started?: number }) {
  const now = useNow(started != null, 1000);
  return started == null ? null : <span className="sw-live">{elapsed(now - started * 1000, true)}</span>;
}

function waiting(run: SwarmRun, ticket: SwarmTicket) {
  const open = ticket.depends.map(id => run.tickets.find(item => item.id === id))
    .filter((item): item is SwarmTicket => !!item && item.status !== "done");
  if (!open.length || ticket.status !== "pending") return "";
  if (ticket.role === "synthesis") return t("swarm.after", { names: t("swarm.review") });
  return open.length > 2 ? t("swarm.afterCount", { n: open.length })
    : t("swarm.after", { names: open.map(item => item.title).join(", ") });
}

function Card({ run, ticket, bots, selected, pick, told }: {
  run: SwarmRun; ticket: SwarmTicket; bots: Bot[]; selected: boolean; pick: Pick; told: string;
}) {
  const state = stateOf(run, ticket);
  const live = state === "running" && !isFinished(run);
  const wait = waiting(run, ticket);
  // The notice above the flow already carries a shared reason. Only show a different one here.
  const text = ticket.error && ticket.error !== told ? ticket.error
    : ticket.role !== "work" ? "" : ticket.result ? answerOf(ticket.result) : ticket.description;
  return <button type="button" className="sw-card" aria-pressed={selected} data-brief={!text} data-ticket={ticket.id}
    data-state={live ? "live" : state} data-testid={`swarm-ticket-${ticket.id}`} onClick={() => pick(ticket.id)}>
    <span className="sw-card-head">
      <LiveRing on={live} size={AV.lg} seed={ticket.bot}><PoseAvatar bot={ticket.bot} size={AV.lg} pose={poseOf(run, ticket)}/></LiveRing>
      <span>
        <strong>{ticketTitle(ticket)}</strong>
        <small>{caption(bots, ticket.bot)}</small>
      </span>
    </span>
    {text && <span className="sw-card-text">{text}</span>}
    <span className="sw-card-state">
      <StateGlyph state={state} size={14}/><span>{wait || stateLabel(ticket, state)}</span>
      {live && <Clock started={ticket.started}/>}
    </span>
  </button>;
}

const stageName = (stage: Stage) => t(stage.role === "work" ? "swarm.tickets" : `swarm.${stage.role}`);

function StageRow({ stage, run, bots, selected, pick, told }: {
  stage: Stage; run: SwarmRun; bots: Bot[]; selected?: string; pick: Pick; told: string;
}) {
  const { tickets, state, step } = stage;
  const plan = stage.role === "plan" && state === "done" ? tickets[0] : undefined;
  const made = run.tickets.filter(ticket => ticket.role === "work").length;
  // Two tickets on one bot run one after the other, so count the bots.
  const abreast = new Set(tickets.map(ticket => ticket.bot)).size;
  return <li className="sw-stage" data-role={stage.role} data-state={state}>
    <span className="sw-stage-mark"><StateGlyph state={state} size={18}/></span>
    <h3>{stageName(stage)}
      {step && <small>{t("swarm.step", step)}</small>}
      {abreast > 1 && state !== "done" && state !== "cancelled" && <small>{t("swarm.parallel", { n: abreast })}</small>}</h3>
    {plan ? <button type="button" className="sw-plan" aria-pressed={selected === plan.id} onClick={() => pick(plan.id)}
      data-testid="swarm-ticket-plan" data-ticket={plan.id}>
      <span>{made === 1 ? t("swarm.plannedOne", { name: nameOf(bots, plan.bot) })
        : t("swarm.planned", { name: nameOf(bots, plan.bot), n: made })}</span><ChevronRight/>
    </button> : <div className="sw-cards">
      {tickets.map(ticket => <Card key={ticket.id} {...{ run, ticket, bots, pick, told }} selected={selected === ticket.id}/>)}
      {!tickets.length && <p className="sw-ghost">
        {stage.bot && <Avatar bot={stage.bot} size={AV.sm}/>}
        <span>{stage.bot ? caption(bots, stage.bot) : t("swarm.noPlan")}</span>
      </p>}
    </div>}
  </li>;
}

function Notice({ run, bots, show, mutate, busy }: { run: SwarmRun; bots: Bot[]; show: Pick; mutate: Mutate; busy: boolean }) {
  const unsent = useSyncExternalStore(onDraftChange, () => !!getDraft(swarmDraftKey(run.id)).trim(), () => false);
  if (run.paused) return <section className="sw-notice" data-kind="paused">
    <StateGlyph state="paused" size={18}/>
    <div><h3>{t("swarm.paused")}</h3><p>{t("swarm.pausedHint")}</p></div>
    <button type="button" className="pg-btn pri" disabled={busy}
      onClick={() => void mutate({ action: "resume", run: run.id })}>{t("swarm.resume")}</button>
  </section>;
  const { tickets, reason, rejected } = attention(run);
  const first = tickets[0];
  if (!first) return run.error ? <section className="sw-notice" data-kind="blocked" role="alert">
    <StateGlyph state="blocked" size={18}/><div><p>{run.error}</p></div>
  </section> : null;
  const many = tickets.length > 1;
  const title = many ? t(rejected ? "swarm.sentBack" : "swarm.stopped", { n: tickets.length })
    : t(rejected ? "swarm.sentBackOne" : "swarm.stoppedOne", { name: ticketTitle(first) });
  const reviewer = rejected && run.tickets.find(ticket => ticket.role === "review")?.bot;
  const retry = async () => {
    const first = beforeRetry(run, tickets);
    if (first.open) return show(first.open);
    if (first.send && !await sendDraft(run, undefined, mutate)) return;
    await mutate({ action: "retry", run: run.id });
  };
  return <section className="sw-notice" data-kind="blocked" data-testid="swarm-attention">
    <StateGlyph state="blocked" size={18}/>
    <div>
      <h3>{title}</h3>
      {reviewer && <small>{caption(bots, reviewer)}</small>}
      {reason && <p>{reason}</p>}
    </div>
    <div className="sw-notice-actions">
      {/* A working ticket elsewhere in the run settles first. The coordinator then accepts a retry. */}
      {run.status === "blocked" && <button type="button" className="pg-btn pri" disabled={busy} data-testid="swarm-retry-all" onClick={() => void retry()}>
        {unsent ? t("swarm.sendRetry") : many ? t("swarm.retryAll", { n: tickets.length }) : t("graph.retry")}
      </button>}
      <button type="button" className="sw-link" onClick={() => show(first.id)}>{t("swarm.readReason")}</button>
    </div>
  </section>;
}

function Stop({ run, mutate, busy }: { run: SwarmRun; mutate: Mutate; busy: boolean }) {
  const [confirm, setConfirm] = useState(false);
  return <span className="sw-stop">
    {confirm && <button className="sw-link" type="button" onClick={() => setConfirm(false)}>{t("page.cancel")}</button>}
    <button type="button" className={confirm ? "pg-btn" : "sw-link"} disabled={busy} data-testid="swarm-stop"
      onClick={() => confirm ? void mutate({ action: "cancel", run: run.id }).then(() => setConfirm(false)) : setConfirm(true)}>
      {confirm ? t("swarm.confirm") : t("swarm.cancel")}
    </button>
  </span>;
}

function Answer({ run, bots, show }: { run: SwarmRun; bots: Bot[]; show: Pick }) {
  const review = run.tickets.find(ticket => ticket.role === "review" && ticket.status === "done");
  return <article className="sw-report" aria-label={t("swarm.result")}>
    <SwarmResult text={run.result!} final/>
    <footer>
      <Owner bots={bots} name={run.bots[0]}/>
      {review && <button type="button" className="sw-link sw-verified" onClick={() => show(review.id)}>
        <StateGlyph state="done" size={14}/>{t("swarm.checkedBy", { name: nameOf(bots, review.bot) })}
      </button>}
    </footer>
  </article>;
}

export function Flow({ run, bots, selected, pick, show, mutate, busy }: {
  run: SwarmRun; bots: Bot[]; selected?: string; /** A card: select, or close when selected. */ pick: Pick; /** A link: always open. */ show: Pick; mutate: Mutate; busy: boolean;
}) {
  // Introduce a new plan's tickets once, never an existing run that was just opened.
  const opened = useRef({ id: "", planning: false });
  if (opened.current.id !== run.id) opened.current = { id: run.id, planning: run.tickets.length < 2 };
  const { done, total } = progress(run.tickets);
  const running = run.tickets.filter(ticket => ticket.status === "running").length;
  const report = run.status === "done" && !!run.result;
  const label = run.paused ? t("swarm.paused") : run.status === "working" && running > 0
    ? running === 1 ? t("swarm.activeOne") : t("swarm.activeCount", { n: running }) : t(`swarm.${run.status}`);
  // A paused run shows no reason above, so its cards keep their own.
  const told = run.paused ? "" : attention(run).reason;
  return <div className="sw-run" data-testid="swarm-board" data-status={run.paused ? "paused" : run.status} data-report={report}>
    <header className="sw-run-head">
      <h2 title={run.goal}>{goalTitle(run.goal)}</h2>
      <div className="sw-run-meta">
        <span className="sw-run-state" role="status">
          <strong>{label}</strong>
          {total > 0 && <span>{t("swarm.completedCount", { done, total })}</span>}
        </span>
        <span className="sw-meter" role="progressbar" aria-label={t("swarm.progress")} aria-valuemin={0}
          aria-valuenow={total ? done : undefined} aria-valuemax={total || undefined}
          aria-valuetext={total ? t("swarm.completedCount", { done, total }) : label}>
          <span style={{ transform: `scaleX(${total ? done / total : 0})` }}/>
        </span>
        <Faces bots={bots} names={run.bots} size={AV.md}/>
        {!isFinished(run) && <Stop key={run.id} {...{ run, mutate, busy }}/>}
      </div>
    </header>
    <Notice {...{ run, bots, show, mutate, busy }}/>
    {report && <Answer {...{ run, bots, show }}/>}
    {report && <h3 className="sw-how">{t("swarm.how")}</h3>}
    <ol className="sw-flow" key={run.id} data-arrive={opened.current.planning && run.tickets.length > 1}>
      {stages(run).map(stage => <StageRow key={stage.key} {...{ stage, run, bots, selected, pick, told }}/>)}
    </ol>
  </div>;
}
