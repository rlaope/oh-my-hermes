// A goal criterion's recorded status, as the plan card's Done means and a verify node's drawer show it: a mark and a
// word, never colour alone, and green only for `met`. The words are what the run's verify node reported (OMH's
// `criteria_view`, read by the bridge): not CI, review or merge evidence, and the page derives nothing from them. A
// criterion that carries no status (an older bridge on another computer) is its text alone, as before.
import { t } from "../i18n";
import { CRITERION_KEY, criterionStatus, type CriterionStatus, type RunCriterion } from "../lib/runs";
import "./criteria.css";

/** The marks OMH's own run page uses for the same statuses. */
export const CRITERION_MARK: Record<CriterionStatus, string> = { met: "✓", unmet: "✕", unobserved: "?", unchecked: "○" };

/** Where a status comes from, for its hover text: the verify node and attempt that read it, or that none did. */
export function criterionFrom(c: Pick<RunCriterion, "status" | "node" | "attempt">): string {
  const status = criterionStatus(c);
  if (!status) return "";
  if (status === "unchecked") return t("crit.noRead");
  return c.node && Number.isInteger(c.attempt) ? t("crit.from", { node: c.node, n: c.attempt as number }) : "";
}

export function CriterionStatusMark({ status, title }: { status: CriterionStatus; title?: string }) {
  return (
    <span className={`crit-st s-${status}`} data-testid="criterion-status" data-status={status} title={title || undefined}>
      <i aria-hidden="true">{CRITERION_MARK[status]}</i> {t(CRITERION_KEY[status])}
    </span>
  );
}

/** One criterion as a list line: its status first when it carries one, then its text. */
export function CriterionLine({ criterion }: { criterion: Pick<RunCriterion, "text" | "status" | "node" | "attempt"> }) {
  const status = criterionStatus(criterion);
  if (!status) return <li>{criterion.text}</li>;
  return (
    <li className="crit-line" data-status={status}>
      <CriterionStatusMark status={status} title={criterionFrom(criterion)} />{" "}
      <span className="crit-text">{criterion.text}</span>
    </li>
  );
}

/** Under a list that shows statuses: whose word they are. */
export function CriteriaNote() {
  return (
    <p className="crit-note" data-testid="criteria-note">
      {t("crit.reported")}
    </p>
  );
}
