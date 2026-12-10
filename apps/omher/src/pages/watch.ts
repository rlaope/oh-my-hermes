// Watch helpers for the Automations page: supports all 5 watch families (channel_watch, pr_watch, api_watch,
// google_watch, vault_watch) and 10 consumer sources, 4-state health mapping, plain-language reason words,
// and plain-language NewWatchForm sentences routed through the bot's chat.
import type { Automation, CronProofExec, CronProofJob, CronProofRead, WatchFamily, WatchInfo, WatchState } from "../lib/protocol";
import { t } from "../i18n";
import { scheduleWords } from "./schedule";

export type { WatchFamily, WatchInfo, WatchState };

export type WatchSource =
  | "slack"
  | "discord"
  | "github"
  | "linear"
  | "jira"
  | "sentry"
  | "notion"
  | "gmail"
  | "calendar"
  | "obsidian";

export const WATCH_SOURCES: readonly WatchSource[] = [
  "slack",
  "discord",
  "github",
  "linear",
  "jira",
  "sentry",
  "notion",
  "gmail",
  "calendar",
  "obsidian",
] as const;

export const WATCH_SOURCE_META: Record<
  WatchSource,
  {
    family: WatchFamily;
    labelKey:
      | "watch.src.slack"
      | "watch.src.discord"
      | "watch.src.github"
      | "watch.src.linear"
      | "watch.src.jira"
      | "watch.src.sentry"
      | "watch.src.notion"
      | "watch.src.gmail"
      | "watch.src.calendar"
      | "watch.src.obsidian";
    targetPhKey:
      | "watch.form.channelPh"
      | "watch.form.ph.github"
      | "watch.form.ph.linear"
      | "watch.form.ph.jira"
      | "watch.form.ph.sentry"
      | "watch.form.ph.notion"
      | "watch.form.ph.gmail"
      | "watch.form.ph.calendar"
      | "watch.form.ph.obsidian";
    whatPhKey:
      | "watch.form.whatPh"
      | "watch.form.whatPh.github"
      | "watch.form.whatPh.linear"
      | "watch.form.whatPh.jira"
      | "watch.form.whatPh.sentry"
      | "watch.form.whatPh.notion"
      | "watch.form.whatPh.gmail"
      | "watch.form.whatPh.calendar"
      | "watch.form.whatPh.obsidian";
  }
> = {
  slack: { family: "channel_watch", labelKey: "watch.src.slack", targetPhKey: "watch.form.channelPh", whatPhKey: "watch.form.whatPh" },
  discord: { family: "channel_watch", labelKey: "watch.src.discord", targetPhKey: "watch.form.channelPh", whatPhKey: "watch.form.whatPh" },
  github: { family: "pr_watch", labelKey: "watch.src.github", targetPhKey: "watch.form.ph.github", whatPhKey: "watch.form.whatPh.github" },
  linear: { family: "api_watch", labelKey: "watch.src.linear", targetPhKey: "watch.form.ph.linear", whatPhKey: "watch.form.whatPh.linear" },
  jira: { family: "api_watch", labelKey: "watch.src.jira", targetPhKey: "watch.form.ph.jira", whatPhKey: "watch.form.whatPh.jira" },
  sentry: { family: "api_watch", labelKey: "watch.src.sentry", targetPhKey: "watch.form.ph.sentry", whatPhKey: "watch.form.whatPh.sentry" },
  notion: { family: "api_watch", labelKey: "watch.src.notion", targetPhKey: "watch.form.ph.notion", whatPhKey: "watch.form.whatPh.notion" },
  gmail: { family: "google_watch", labelKey: "watch.src.gmail", targetPhKey: "watch.form.ph.gmail", whatPhKey: "watch.form.whatPh.gmail" },
  calendar: { family: "google_watch", labelKey: "watch.src.calendar", targetPhKey: "watch.form.ph.calendar", whatPhKey: "watch.form.whatPh.calendar" },
  obsidian: { family: "vault_watch", labelKey: "watch.src.obsidian", targetPhKey: "watch.form.ph.obsidian", whatPhKey: "watch.form.whatPh.obsidian" },
};

export type ConsumerHealthState = "healthy_quiet" | "retrying_transient" | "needs_action" | "paused";

const OK_STATUS = new Set(["ok", "success", "done", "completed", "delivered"]);

/** Consumer 4-state health above the fold, combining job state, watch state, and (when loaded) proof state. */
export function consumerHealthOf(a: Automation, proofJob?: CronProofJob | null): ConsumerHealthState {
  if (a.paused || proofJob?.health_state === "paused") return "paused";
  // The proof reads no channel-watch run record, so a watch the bridge found unreadable outranks its "healthy"
  if (watchOf(a)?.state === "not_readable") return "needs_action";
  if (proofJob) {
    if (proofJob.health_state === "retrying_transient") return "retrying_transient";
    if (proofJob.health_state === "needs_action" || proofJob.health_state === "unreadable") return "needs_action";
    if (proofJob.health_state === "healthy_quiet" || proofJob.health_state === "never_ran") return "healthy_quiet";
  }
  if (watchOf(a)?.state === "not_readable") return "needs_action";
  if (a.last_run_at && a.last_status && !OK_STATUS.has(String(a.last_status).toLowerCase())) return "needs_action";
  if (a.last_error) return "needs_action";
  return "healthy_quiet";
}

export function consumerHealthLabel(h: ConsumerHealthState): string {
  switch (h) {
    case "healthy_quiet":
      return t("auto.health.healthy_quiet");
    case "retrying_transient":
      return t("auto.health.retrying_transient");
    case "needs_action":
      return t("auto.health.needs_action");
    case "paused":
      return t("auto.health.paused");
  }
}

/** The watch facts of an automation, or null for any other job. */
export const watchOf = (a: Automation): WatchInfo | null => (a as Automation & { watch?: WatchInfo | null }).watch ?? null;

/** omher's own briefing job's name (BOUNDARY rule 24). */
export const BRIEF_JOB = "omher-brief";

/** True for omher's Slack briefing (`omher-brief`): it runs when something needs the person, not on a clock. */
export const isBrief = (a: Automation): boolean => watchOf(a)?.kind === "brief" || a.name === BRIEF_JOB;

/** The schedule line of a job: the briefing says when it speaks, not how often it checks. */
export const scheduleOf = (a: Automation): string => (isBrief(a) ? t("brief.when") : scheduleWords(a.schedule));

export const PLATFORM_NAME: Record<string, string> = {
  slack: "Slack",
  discord: "Discord",
  github: "GitHub",
  linear: "Linear",
  jira: "Jira",
  sentry: "Sentry",
  notion: "Notion",
  gmail: "Gmail",
  calendar: "Calendar",
  obsidian: "Obsidian",
};

const CHANNEL = new Set([
  "not_in_channel",
  "channel_not_found",
  "access_denied",
  "is_archived",
  "not_found",
  "missing_access",
  "missing_permissions",
  "unknown_channel",
]);
const TOKEN = new Set([
  "invalid_auth",
  "not_authed",
  "token_revoked",
  "token_expired",
  "account_inactive",
  "unauthorized",
  "token_rejected",
  "bad_token",
]);
const SCOPE = new Set(["missing_scope", "not_allowed_token_type"]);

/** Where the watch looks, in a line: "Slack #og, #ops" or "GitHub org/repo". */
export function whereOf(w: WatchInfo): string {
  const p = w.platform ? PLATFORM_NAME[w.platform] ?? w.platform : "";
  return [p, w.channels.join(", ")].filter(Boolean).join(" ");
}

/** Why the watch can't read its source, in plain words. */
export function reasonWords(w: WatchInfo): string {
  const code = w.reason?.code ?? "failed";
  const platform = w.platform ? PLATFORM_NAME[w.platform] ?? w.platform : "";
  const isChannel = !w.family || w.family === "channel_watch" || w.platform === "slack" || w.platform === "discord";
  if (code === "not_found" && !isChannel) {
    return t("watch.why.notFound", { target: w.reason?.channel || w.channels.join(", ") || "?" });
  }
  if (CHANNEL.has(code)) return t("watch.why.channel", { channel: w.reason?.channel || w.channels.join(", ") || "?" });
  if (TOKEN.has(code)) {
    return platform ? t("watch.why.token", { platform }).trim() : t("watch.why.tokenGeneric");
  }
  if (SCOPE.has(code)) return t("watch.why.scope");
  if (code === "no_token") {
    return platform ? t("watch.why.noToken", { platform }).trim() : t("watch.why.noTokenGeneric");
  }
  if (code === "sign_in_expired") return t("watch.why.signInExpired");
  if (code === "not_signed_in") return t("watch.why.notSignedIn");
  if (code === "forbidden") return t("watch.why.forbidden");
  if (code === "vault_missing") return t("watch.why.vaultMissing");
  if (code === "folder_missing") return t("watch.why.folderMissing");
  if (code === "state_unreadable") return t("watch.why.stateUnreadable");
  if (code === "config") return t("watch.why.config");
  return t("watch.why.failed");
}

export type WatchSentenceInput =
  | { platform: "slack" | "discord"; channel: string; what: string; minutes: number }
  | { source: WatchSource; target?: string; channel?: string; what: string; minutes: number };

/** The "+ New watch" sentence the bot receives in its chat; it sets nothing up before it confirms. */
export function watchSentence(p: WatchSentenceInput): string {
  const src: WatchSource = "source" in p ? p.source : p.platform;
  const target = ("target" in p ? p.target : undefined) ?? ("channel" in p ? p.channel : undefined) ?? "";
  const cleanTarget = target.trim();
  const cleanWhat = p.what.trim().replace(/[.。]+$/, "");
  const every = scheduleWords(`every ${p.minutes}m`);
  if (src === "slack" || src === "discord") {
    return t("watch.msg", {
      platform: PLATFORM_NAME[src],
      channel: cleanTarget,
      what: cleanWhat,
      every,
    });
  }
  return t("watch.msg.source", {
    source: t(WATCH_SOURCE_META[src].labelKey),
    target: cleanTarget,
    what: cleanWhat,
    every,
  });
}

export const WATCH_EVERY = [5, 15, 60] as const;

/** Exact `(bot, job_id)` lookup in `CronProofRead`. */
export function findProofJob(proof: CronProofRead | null, bot: string, jobId: string): CronProofJob | null {
  if (!proof || proof.omh !== "ok" || !proof.proof) return null;
  const prof = proof.proof.profiles.find((p) => p.profile === bot);
  if (!prof) return null;
  return prof.jobs.find((j) => j.id === jobId) ?? null;
}

/** What the drawer may say when `findProofJob` found no row: "no recorded execution" only when the bot's own ledger
 *  was read (`ok`, or `no_ledger`: no cron files at all); a bot the proof does not list (another computer's, past the
 *  profile cap) or whose ledger was refused or unreadable says the proof is unavailable, never that nothing ran. */
export function proofGap(proof: CronProofRead | null, bot: string): "unavailable" | "noExec" {
  if (!proof || proof.omh !== "ok" || !proof.proof) return "unavailable";
  const prof = proof.proof.profiles.find((p) => p.profile === bot);
  return prof && (prof.state === "ok" || prof.state === "no_ledger") ? "noExec" : "unavailable";
}

/** Approximate nearest execution by timestamp (used only by WatchLine, never claiming exact execution_id). */
export function nearestExec(execs: CronProofExec[], tsSec: number): CronProofExec | null {
  if (!execs.length || !Number.isFinite(tsSec)) return null;
  let best: CronProofExec | null = null;
  let bestDiff = Infinity;
  for (const ex of execs) {
    const raw = ex.started_at || ex.finished_at || ex.claimed_at || ex.scheduled_instant;
    if (!raw) continue;
    const ms = Date.parse(raw);
    if (Number.isNaN(ms)) continue;
    const diff = Math.abs(ms / 1000 - tsSec);
    if (diff < bestDiff) {
      bestDiff = diff;
      best = ex;
    }
  }
  return best;
}

/** The item "Not useful" quotes: the answer verbatim (`__init__`, backticks and all), whitespace collapsed, at most
 *  300 characters. */
export function notUsefulQuote(text: string): string {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length <= 300 ? flat : `${flat.slice(0, 299)}…`;
}
