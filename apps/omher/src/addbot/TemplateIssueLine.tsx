import { t, tx } from "../i18n";
import type { TemplateIssue } from "./pending";
import { APPLY_SKILL, skillSyncCmd } from "./templates";

export function TemplateIssueLine({ bot, issue }: { bot: string; issue: TemplateIssue }) {
  if (issue === "unreadable") return t("ab.templateUnreadable", { name: bot });
  if (issue === "sendFailed") return t("ab.templateSendFailed", { name: bot });
  return tx("ab.templateSkillMissing", {
    name: bot,
    skill: <code>{APPLY_SKILL}</code>,
    cmd: <code>{skillSyncCmd(bot)}</code>,
    update: <code>omh update --full</code>,
  });
}
