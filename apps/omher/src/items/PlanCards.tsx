// The bot's dag-ulw plans as cards in Tasks › Items › This bot (K3), in a group of their own after the Kanban groups.
// A card shows the plan's goal (its name when it has none), its state and \"3/5 done\", then \"2/3 criteria met\" for
// a run with goal criteria, with a `plan` tag where the Kanban rows carry `board`. Its title opens the existing Plans
// tab on that run (no second run page); the chevron opens Done means (the run's criteria, read with `runs.get` only
// then, each with its status from OMH's criteria view) and its links (the nodes' pull requests, with GitHub's state
// from `runs.prs`). Reads only.
import { useEffect, useState } from "react";
import type { Bot } from "../lib/protocol";
import { criterionStatus, type AgentRun, type AgentRunSummary, type NodePr, type RunCriterion } from "../lib/runs";
import { getStore } from "../state/store";
import { t } from "../i18n";
import { ChevronDown, PrIcon, Spinner } from "../ui";
import { refreshRuns, useBotRuns } from "../runs/live";
import { openPr, prLink, prState, prText } from "../runs/pr";
import { CriteriaNote, CriterionLine } from "../runs/criteria";
import { planCard, planCriteria, planDetail, planRuns } from "./plans";

/** Where a card comes from: Hermes' Kanban board, or an OMH plan (a dag-ulw run). */
export function SourceTag({ kind }: { kind: "board" | "plan" }) {
  return (
    <span className="it-src" data-testid="items-source" data-kind={kind}>
      {kind === "board" ? t("kv.src.board") : t("kv.src.plan")}
    </span>
  );
}

export function PlanCards({ bot }: { bot: Bot }) {
  const { runs } = useBotRuns(bot.name);
  useEffect(() => {
    void refreshRuns(bot.name);
  }, [bot.name]);
  const plans = planRuns(runs);
  if (!plans.length) return null;
  return (
    <section className="it-group" data-testid="items-group-plans">
      <div className="tk-dr-sh it-gh">
        {t("kv.g.plans")} <span>{plans.length}</span>
      </div>
      {plans.map((r) => (
        <PlanRow key={`${bot.name}:${r.id}`} bot={bot} summary={r} />
      ))}
    </section>
  );
}

function PlanRow({ bot, summary }: { bot: Bot; summary: AgentRunSummary }) {
  const card = planCard(summary);
  const [open, setOpen] = useState(false);
  const go = async () => {
    const a = getStore().actions;
    await a.selectBot(bot.name);
    a.openRun(card.id);
  };
  return (
    <div className={`it-plan${open ? " open" : ""}`} data-testid="items-plan" data-run={card.id} data-state={card.state}>
      <div className="tk-row it-row it-plan-row">
        <span className="tk-row-st">
          <i className={`it-pdot ${card.state}`} aria-hidden="true" />
        </span>
        <button type="button" className="tk-row-t it-row-t it-plan-go" onClick={() => void go()} title={t("kv.openPlan")} data-testid="items-plan-open">
          <span className="tk-row-title" data-testid="items-plan-title">
            {card.title}
          </span>
          <span className="it-plan-sub">
            <span data-testid="items-plan-state">{t(card.stateKey)}</span>
            {" · "}
            <span data-testid="items-plan-count">{t("kv.planCount", { done: card.done, total: card.total })}</span>
            {card.criteriaCount && (
              <>
                {" · "}
                <span data-testid="items-plan-criteria-count">{t("crit.count", card.criteriaCount)}</span>
              </>
            )}
          </span>
        </button>
        {card.origin && (
          <span className="it-origin" data-testid="items-plan-origin" data-kind={card.origin.kind} title={t("origin.tip", { where: t(card.origin.key) })}>
            {t(card.origin.key)}
          </span>
        )}
        <SourceTag kind="plan" />
        <button type="button" className="it-plan-more" aria-expanded={open} aria-label={t("kv.planMore")} title={t("kv.planMore")} onClick={() => setOpen((v) => !v)} data-testid="items-plan-more">
          <ChevronDown size={10} />
        </button>
      </div>
      {open && <PlanMore bot={bot.name} summary={summary} />}
    </div>
  );
}

/** Done means: the run's criteria, each opening with its status from OMH's criteria view when the bridge sends one
 *  (an older bridge on another computer sends none: the plain lines, as before). */
export function PlanDoneMeans({ criteria }: { criteria: RunCriterion[] }) {
  if (!criteria.length) return <p className="tk-quiet">{t("kv.noCriteria")}</p>;
  const marked = criteria.some((c) => criterionStatus(c));
  return (
    <>
      <ul className={marked ? "it-crit marked" : "it-crit"} data-testid="items-plan-criteria">
        {criteria.map((c) => (
          <CriterionLine key={c.id} criterion={c} />
        ))}
      </ul>
      {marked && <CriteriaNote scope="run" />}
    </>
  );
}

/** Read links on open. A new run revision retries an unsuccessful read, but a successful one is reused:
 *  the list already carries fresh criteria, so a poll never needs another GitHub lookup. */
function PlanMore({ bot, summary }: { bot: string; summary: AgentRunSummary }) {
  const run = summary.id;
  const [got, setGot] = useState<{ revision: number; run: AgentRun; prs: Record<string, NodePr> | null } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const revision = got?.revision ?? summary.updated;
  useEffect(() => {
    let live = true;
    setErr(null);
    const a = getStore().actions;
    a.runsGet(bot, run).then(
      (d) => {
        if (!live) return;
        setGot({ revision, run: d.run, prs: null });
        if (d.run.nodes.some((n) => n.pr))
          a.runsPrs(bot, run).then(
            (r) => live && setGot({ revision, run: d.run, prs: r.prs }),
            () => undefined,
          );
      },
      (e) => live && setErr(String(e?.message ?? e)),
    );
    return () => {
      live = false;
    };
  }, [bot, run, revision]);
  if (err) return <p className="tk-err it-plan-body">{t("page.failed", { error: err })}</p>;
  if (!got)
    return (
      <div className="it-plan-body">
        <Spinner size={12} />
      </div>
    );
  const criteria = planCriteria(summary, got.run);
  const { links } = planDetail(got.run, got.prs);
  return (
    <div className="it-plan-body" data-testid="items-plan-body">
      <div className="tk-dr-sh">{t("items.doneMeans")}</div>
      <PlanDoneMeans criteria={criteria} />
      {links.length > 0 && (
        <>
          <div className="tk-dr-sh">{t("items.links")}</div>
          <div className="it-chips">
            {links.map((pr) => (
              <button key={`${pr.repo ?? ""}#${pr.number}`} type="button" className="it-chip" disabled={!prLink(pr)} onClick={() => openPr(pr)} data-testid="items-plan-pr">
                <PrIcon state={prState(pr)} size={12} />
                <span>{prText(pr)}</span>
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
