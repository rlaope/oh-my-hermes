import { Fragment } from "react";
import { t } from "../i18n";
import type { Bot } from "../lib/protocol";
import { answerOf } from "./model";
import { nameOf } from "./people";
import { AV, Avatar } from "../ui";
import type { SwarmMessage, SwarmRun, SwarmTicket } from "./types";

type Props = {
  run: SwarmRun;
  ticket?: SwarmTicket;
  bots: Bot[];
  pick: (id: string) => void;
};

function receipt(message: SwarmMessage, run: SwarmRun) {
  if (message.delivery === "unconfirmed") return t("swarm.uncertain");
  if (message.delivery === "saved") return t("swarm.savedNext");
  if (message.delivery !== "sent") return "";
  const targets = message.targets;
  if (!targets?.length) return "";
  if (targets.length > 1) return t("swarm.sentTickets", {n: targets.length});
  const target = run.tickets.find(item => item.id === targets[0]);
  if (!target) return "";
  const name = target.role === "work" ? target.title : t(`swarm.${target.role}`);
  return t("swarm.queuedLive", {name});
}

// Use only real ticket outputs. Group them around the instructions recorded by
// the coordinator, even when the board is reopened after a restart.
export function SwarmChat({ run, ticket, bots, pick }: Props) {
  const messages = run.messages.filter(msg => (msg.ticket || undefined) === ticket?.id);
  const work = ticket ? [] : run.tickets.filter(item =>
    item.role === "work" && item.status === "done" && item.result);
  const remaining = new Set(work);
  function answers(before?: SwarmMessage) {
    return work.map(item => {
      if ((before && !before.completed?.includes(item.id)) || !remaining.delete(item)) return null;
      const name = nameOf(bots, item.bot);
      return <button type="button" className="sw-reply" key={item.id} onClick={() => pick(item.id)}
        aria-label={name + " · " + item.title}>
        <Avatar bot={item.bot} size={AV.sm}/>
        <span><strong>{name}<small>{item.title}</small></strong><span>{answerOf(item.result!)}</span></span>
      </button>;
    });
  }
  const active = run.tickets.filter(item => item.status === "running" && (!ticket || ticket.id === item.id));
  const review = !ticket && run.tickets.find(item => item.role === "review" && item.status === "done");
  return <>
    {!ticket && <p className="sw-user">{run.goal}</p>}
    {messages.map((msg, i) => {
      const status = receipt(msg, run);
      return <Fragment key={i}>
        {answers(msg)}
        <div className="sw-note">
          <p className="sw-user">{msg.text}</p>
          {status && <small data-delivery={msg.delivery}>{status}</small>}
        </div>
      </Fragment>;
    })}
    {answers()}
    {review && <button type="button" className="sw-link sw-verified" onClick={() => pick(review.id)}>
      <Avatar bot={review.bot} size={AV.sm}/>{t("swarm.passedReview")}
    </button>}
    {!run.paused && active.length > 0 && <div className="sw-typing" role="status">
      <span aria-hidden="true" className="sw-spin"/>
      {active.map(item => nameOf(bots, item.bot)).join(", ")}
      {" · "}{t(run.status === "working" || run.status === "blocked" ? "swarm.working" : `swarm.${run.status}`)}
    </div>}
  </>;
}
