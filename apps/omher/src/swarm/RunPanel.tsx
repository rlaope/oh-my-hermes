import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { getDraft, onDraftChange, setDraft, swarmDraftKey } from "../app/drafts";
import { t } from "../i18n";
import { composing } from "../lib/ime";
import type { Bot } from "../lib/protocol";
import { getStore } from "../state/store";
import { AV, ArrowLeft, ArrowUp, ChatIcon } from "../ui";
import { StateGlyph, stateLabel, ticketTitle, type Mutate } from "./Flow";
import { isFinished, MAX_TEXT, stateOf } from "./model";
import { caption, Faces, nameOf, Owner } from "./people";
import { sendDraft } from "./send";
import { SwarmChat } from "./SwarmChat";
import { SwarmResult } from "./SwarmResult";
import type { SwarmRun, SwarmTicket } from "./types";
import "./panel.css";

const openThread = (bot: string, thread: string) => void getStore().actions.openThread(bot, thread);

function TicketDetails({ run, ticket, bots }: { run: SwarmRun; ticket: SwarmTicket; bots: Bot[] }) {
  const state = stateOf(run, ticket);
  return <>
    <header className="sw-ticket-head" data-state={state}>
      <h2>{ticketTitle(ticket)}</h2>
      <Owner bots={bots} name={ticket.bot}/>
      <small><StateGlyph state={state} size={14}/><span>{stateLabel(ticket, state)}</span>
        {ticket.attempt > 1 && <> · {t("swarm.attempt", { n: ticket.attempt })}</>}</small>
    </header>
    {ticket.error && <section><h3>{t("swarm.reason")}</h3><p>{ticket.error}</p></section>}
    {ticket.result && <section><h3>{t("swarm.result")}</h3>
      <SwarmResult text={ticket.result} final={ticket.role === "synthesis" && ticket.status === "done"}/></section>}
    {ticket.description && <section><h3>{t("swarm.assignment")}</h3><p>{ticket.description}</p></section>}
    {ticket.history?.map(prior => <details className="sw-attempt" key={prior.attempt}>
      <summary>{t("swarm.attempt", { n: prior.attempt })} · {caption(bots, prior.bot)}</summary>
      {/* This attempt's own copy repeats the reason above. */}
      {prior.error && !(prior.attempt === ticket.attempt && ticket.error?.startsWith(prior.error)) && <p>{prior.error}</p>}
      {prior.result && <p>{prior.result}</p>}
      {prior.thread && <button className="sw-link" type="button" onClick={() => openThread(prior.bot, prior.thread!)}>{t("swarm.open")}</button>}
    </details>)}
  </>;
}

export function RunPanel({ run, ticket, bots, busy, mutate, clear, pick }: {
  run: SwarmRun; ticket?: SwarmTicket; bots: Bot[]; busy: boolean; mutate: Mutate; clear: () => void; pick: (id: string) => void;
}) {
  const scope = swarmDraftKey(run.id, ticket?.id);
  const text = useSyncExternalStore(onDraftChange, () => getDraft(scope), () => "");
  // Keep only an explicit choice, and only for this attempt: the coordinator may move a ticket by itself.
  const attempt = `${ticket?.attempt}:${ticket?.bot}`;
  const [choice, setChoice] = useState({ attempt, bot: "" });
  const worker = choice.attempt === attempt && choice.bot || ticket?.bot;
  const typed = !!text.trim();
  const team = useSyncExternalStore(onDraftChange, () => !!getDraft(swarmDraftKey(run.id)).trim(), () => false);
  const ready = !busy && !run.paused && typed;
  const closed = isFinished(run);
  const readOnly = closed || ticket?.status === "done" || ticket?.status === "cancelled";
  const retry = ticket?.status === "blocked" && run.status === "blocked";
  const name = ticket && nameOf(bots, ticket.bot);
  const placeholder = name ? t("swarm.toTicket", { name }) : t("swarm.followup");
  const feed = useRef<HTMLDivElement>(null);
  const pinned = useRef(!ticket);
  const finished = run.tickets.filter(item => item.status === "done").length;
  useEffect(() => {
    if (pinned.current && feed.current) feed.current.scrollTop = feed.current.scrollHeight;
  }, [run.messages.length, finished]);
  const submit = async () => {
    if (!ready || readOnly) return false;
    pinned.current = true;
    return sendDraft(run, ticket?.id, mutate);
  };
  // A correction typed for a stopped ticket, or for the whole team, has to reach the coordinator before the new attempt starts.
  const again = async () => {
    if (!ticket || (typed && !await submit())) return;
    if (team && !await sendDraft(run, undefined, mutate)) return;
    await mutate({ action: "retry", run: run.id, ticket: ticket.id, ...(worker && worker !== ticket.bot ? { assignee: worker } : {}) });
  };
  return <aside className="sw-side" data-testid="swarm-panel" aria-label={t("swarm.scope")}>
    <div className="sw-side-head">
      {ticket ? <button className="sw-link" type="button" onClick={clear}><ArrowLeft/>{t("swarm.scope")}</button>
        : <strong><ChatIcon size={17}/>{t("swarm.scope")}</strong>}
      {ticket?.thread && <button className="sw-link" type="button" onClick={() => openThread(ticket.bot, ticket.thread!)}>{t("swarm.open")}</button>}
    </div>
    <div className="sw-context" ref={feed} onScroll={event => {
      const el = event.currentTarget;
      pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 36;
    }}>
      {ticket && <TicketDetails {...{ run, ticket, bots }}/>}
      <SwarmChat {...{ run, ticket, bots, pick }}/>
    </div>
    {readOnly && typed && <details className="sw-unsent">
      <summary>{t("swarm.unsent")}</summary><p>{text}</p>
    </details>}
    {readOnly && !closed && <button type="button" className="sw-link sw-return" onClick={clear}>
      <ChatIcon/>{t("swarm.ticketChat")}
    </button>}
    {!readOnly && <form className="sw-compose" onSubmit={e => { e.preventDefault(); void submit(); }}>
      <textarea key={scope} aria-label={placeholder} placeholder={placeholder} rows={2} maxLength={MAX_TEXT}
        data-testid="swarm-input" value={text} onChange={e => setDraft(scope, e.target.value)}
        onKeyDown={e => {
          if (e.key !== "Enter" || e.shiftKey || composing(e)) return;
          e.preventDefault();
          void submit();
        }}/>
      <div className="sw-compose-foot">
        <span className="sw-destination">
          <span aria-hidden="true"><Faces bots={bots} names={ticket ? [ticket.bot] : run.bots.slice(0, 3)} size={AV.sm}/></span>
          <small>{t(ticket ? "swarm.forTicket" : "swarm.everyone")}</small>
        </span>
        <button className="sw-send" type="submit" disabled={!ready} aria-label={t("swarm.send")} data-testid="swarm-send"><ArrowUp/></button>
      </div>
    </form>}
    {retry && <div className="sw-retry">
      {ticket.role === "work" && run.bots.length > 2 && <select aria-label={t("swarm.reassign")} value={worker} onChange={e => setChoice({ attempt, bot: e.target.value })}>
        {run.bots.slice(0, -1).map(bot => <option key={bot} value={bot}>{caption(bots, bot)}</option>)}
      </select>}
      <button type="button" className="pg-btn pri" disabled={busy} data-testid="swarm-retry" onClick={() => void again()}>
        {t(typed || team ? "swarm.sendRetry" : "graph.retry")}
      </button>
    </div>}
  </aside>;
}
