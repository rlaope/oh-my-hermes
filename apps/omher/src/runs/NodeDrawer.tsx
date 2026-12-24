// One node's detail, shared by the panel and the full view: attempt k of n, what ran it as its box says it (the
// model's mark, model · effort · category), time, why it was routed there, the nodes it comes after, the last
// reason, earlier attempts, for a verify node the criteria its last attempt reported, the helper's summary and the
// handoff. Read-only: the one button only prefills the chat composer so the person can ask the bot; it never sends.
import { useEffect, useMemo, useState } from "react";
import type { AgentRun, CliAgent, RunCriterion, RunNode } from "../lib/runs";
import { criterionStatus, isCliRun, isWorking, lengthOf } from "../lib/runs";
import { Markdown } from "../chat/parts/Markdown";
import { LinksBlock } from "../chat/parts/LinkChip";
import { linksIn } from "../chat/parts/linkKinds";
import { CloseIcon, IconButton, PrIcon } from "../ui";
import { getStore } from "../state/store";
import { t as tr } from "../i18n";
import { factsOf, titleOf } from "./boxView";
import { modelName, runName, STATE_WORD } from "./format";
import { NodeMark } from "./RunGraph";
import { openPr, prLabel, prLink, prState, prText } from "./pr";
import { CriteriaNote, CriterionLine } from "./criteria";
import { AgentChat } from "../harness/AgentChat";

const PREVIEW = 1200;

/** "#2746 · Merged" after GitHub's state mark; the number links to the PR's page when it is known. */
function DrawerPr({ pr }: { pr: NonNullable<RunNode["pr"]> }) {
  const url = prLink(pr);
  const state = prState(pr);
  const body = (
    <>
      <PrIcon state={state} />
      {prText(pr)}
    </>
  );
  return (
    <span className="rn-pr" data-testid="run-pr" data-state={state} data-number={pr.number}>
      {url ? (
        <a
          href={url}
          title={tr("pr.onGithub", { pr: prLabel(pr) })}
          onClick={(e) => {
            e.preventDefault();
            openPr(pr);
          }}
        >
          {body}
        </a>
      ) : (
        body
      )}
    </span>
  );
}

export function NodeDrawer({
  run,
  node,
  parents = [],
  bot,
  text,
  nowS,
  onClose,
  onRequest,
}: {
  /** `criteria`: the run's goal criteria, for the line each status of a verify attempt's read belongs to. */
  run: Pick<AgentRun, "id" | "kind"> & { agent?: CliAgent; criteria?: RunCriterion[] };
  node: RunNode;
  /** The nodes it has a line from, as the graph draws them (a failed node's repairs stand in for it). */
  parents?: RunNode[];
  /** The bot's own model: what a node with nothing else recorded is taken to run on. With its name, the drawer also
   *  shows the node's session as a chat between the bot and the agent that ran it (`runs.node_session`). */
  bot?: { model: string; provider: string; name?: string; display_name?: string };
  text?: string;
  nowS: number;
  onClose: () => void;
  onRequest?: (text: string) => boolean;
}) {
  const runId = run.id;
  const [all, setAll] = useState(false);
  const [chatFull, setChatFull] = useState(false);
  useEffect(() => {
    setAll(false);
    setChatFull(false);
  }, [node.id]);
  // a node that went out (a helper or a CLI took it) has a session to show; a CLI agent's own run has no bot here
  const sessionOf = bot?.name && !isCliRun(runId) && node.attempts.length > 0 ? bot.name : null;
  const last = node.attempts[node.attempts.length - 1];
  const t = node.started === undefined ? "" : lengthOf(node.started, node.ended ?? node.returned?.at, nowS);
  const ran = factsOf(node, run, bot);
  const facts = [node.lane, t].filter(Boolean).join(" · ");
  const long = (text?.length ?? 0) > PREVIEW;
  // a helper that stopped before its part was done reads as a failure here too, with the same way to ask for a retry
  const cutShort = node.state === "running" && !!node.returned && node.returned.outcome !== "done";
  const bad = node.state === "failed" || node.state === "blocked" || cutShort;
  // what a verify node's last attempt read for the run's criteria (the bridge sends it for a verify node only); an
  // earlier attempt's read is never shown, and a last attempt with no read shows none
  const lines = new Map((run.criteria ?? []).map((c) => [c.id, c.text]));
  const read = (last?.criteria ?? []).filter((c) => criterionStatus(c) && criterionStatus(c) !== "unchecked");
  // every link the handoff or summary names, once each, as chips above the text
  const links = useMemo(() => linksIn([text ?? "", node.summary ?? ""].join("\n")), [text, node.summary]);
  const ask = () => {
    const prompt = tr("rn.retryMsg", { node: `\`${node.id}\``, run: `\`${runName(runId)}\`` });
    if (onRequest) {
      onRequest(prompt);
      return;
    }
    const s = getStore();
    if (s.getState().ui.panelMax) s.actions.setPanelMax(false);
    s.actions.prefill(prompt);
  };
  return (
    <div className={`rn-drawer${bad ? " bad" : ""}`} data-testid="run-drawer" data-node={node.id}>
      <div className="rn-dh">
        <b title={node.label}>{node.label}</b>
        <IconButton label={tr("rn.close")} onClick={onClose}>
          <CloseIcon />
        </IconButton>
      </div>
      <div className="rn-df">
        <span className={`rn-word s-${cutShort ? "failed" : node.returned ? "waiting" : node.state}`} data-testid="run-state-word">
          {tr(cutShort ? "st.cutShort" : node.returned ? "st.returned" : STATE_WORD[node.state])}
        </span>
        <span data-testid="run-attempt">{node.attempts.length ? tr("rn.attempt", { n: last.n, total: node.attempts.length }) : tr("rn.notStarted")}</span>
        {ran.text && (
          <span className="rn-ran" data-testid="run-facts">
            <NodeMark mark={ran.mark} />
            {ran.text}
          </span>
        )}
        {facts && <span>{facts}</span>}
        {node.pr && <DrawerPr pr={node.pr} />}
        {/* the category is in the facts; this line is why the node went out under it */}
        {node.routeWhy && <span className="rn-routeline">{tr("rn.route", { why: node.routeWhy })}</span>}
      </div>
      {parents.length > 0 && (
        <div className="rn-df rn-after" data-testid="run-after">
          {tr("graph.after", { name: parents.map(titleOf).join(", ") })}
        </div>
      )}
      {last?.reason && (
        <div className={`rn-reason${bad ? " bad" : ""}`} data-testid="run-reason">
          {bad && <b>{tr("rn.why")}</b>}
          {last.reason}
        </div>
      )}
      {node.attempts.length > 1 && (
        <ol className="rn-atts">
          {node.attempts.slice(0, -1).map((a) => (
            <li key={a.n}>
              #{a.n} {a.outcome || tr("rn.open")}
              {a.model ? ` · ${modelName(a.model)}` : ""}
              {a.reason && <span> · {a.reason}</span>}
            </li>
          ))}
        </ol>
      )}
      {read.length > 0 && (
        <section className="rn-crit" data-testid="run-criteria" aria-label={tr("crit.attempt", { n: last.n })}>
          <h4 className="rn-crit-h">{tr("crit.attempt", { n: last.n })}</h4>
          <ul>
            {read.map((c) => (
              <CriterionLine key={c.id} criterion={{ status: c.status, text: lines.get(c.id) ?? c.id }} />
            ))}
          </ul>
          <CriteriaNote scope="attempt" />
        </section>
      )}
      <LinksBlock urls={links} pr={node.pr} />
      {node.summary && !text && <div className="rn-sum" data-testid="run-summary">{node.summary}</div>}
      {text ? (
        <>
          <div className="rn-md md" data-testid="run-handoff">
            <Markdown text={all || !long ? text : text.slice(0, PREVIEW) + " …"} />
          </div>
          {long && (
            <button type="button" className="pn-more" onClick={() => setAll((v) => !v)} data-testid="run-handoff-more">
              {all ? tr("pn.less") : tr("pn.showAll")}
            </button>
          )}
        </>
      ) : (
        !node.summary && <div className="rn-none">{tr("rn.noHandoff")}</div>
      )}
      {sessionOf && (
        <section className={`rn-session${chatFull ? " full" : ""}`} data-testid="run-session" aria-label={tr("harness.session")}>
          {!chatFull && <h4 className="rn-sh">{tr("harness.session")}</h4>}
          <AgentChat
            bot={sessionOf}
            botName={bot?.display_name}
            target={{ run: runId, node: node.id }}
            title={node.label}
            facts={{ executor: node.executor, model: node.model ?? node.planned?.model, provider: node.provider ?? node.planned?.provider }}
            running={isWorking(node)}
            full={chatFull}
            onFull={() => setChatFull((v) => !v)}
          />
        </section>
      )}
      {bad && !isCliRun(runId) && (
        <div className="rn-ask">
          <button type="button" className="rn-askb" onClick={ask} data-testid="run-ask">
            {tr("rn.ask")}
          </button>
          <span>{tr("rn.askHint")}</span>
        </div>
      )}
    </div>
  );
}
