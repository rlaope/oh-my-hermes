---
name: "omh-automation-blueprint"
description: "[omh] Recurring Hermes job on a schedule (cron, digests): design recurring Hermes operations with schedule, delivery, silence policy, context chain, and prepared-vs-observed status. Use when the user says: automation-blueprint, scheduled ops, scheduled operation, scheduled operations, automation blueprint, cron blueprint, cron-ready, recurring ops."
license: MIT
author: "oh-my-hermes maintainers"
metadata:
  hermes:
    tags: [workflow, oh-my-hermes, operations]
    category: operations
    phase: scheduled-ops-blueprint
    role: operator
    quality_tier: ops-blueprint-gated
    related_skills: [omh-lifecycle-growth, omh-report-package, omh-materials-package, omh-reliability-review, omh-gateway-intent-card, omh-spend-gate]
    fallback_for_tools: [skill_view]
---

# Automation Blueprint

Required: recurring request, schedule or cadence hint, delivery target or current-thread default, silence/no-change preference. Output: prepared_native_blueprint/v1 projection, recurring_surface_comparison/v1 naming the recommended surface and why the other three lost, hermes_recurring_intent/v1 paused lifecycle record when the user wants the recurring work saved, schedule/delivery/silence confirmation needs, status-card boundary, not-evidence list.

## Why This Exists

`automation-blueprint` exists so a recurring request reaches Hermes' own Automation Blueprints and cron with the decisions they leave open (overlap, missed run, retry, backfill, failure pause, silence) settled first, without OMH becoming a hidden cron runner, transport bot, source retriever, or executor.

Contract: `references/full-contract.md` (examples, sibling boundaries, full artifact details).

## Workflow Lane

- Current lane: **Automation and status** - schedules, status, health, and ops review.
- If intent belongs to another lane, hand back to `omh-routing` or name the adjacent workflow.
- Shared product, routing, compatibility, and evidence rules: `skill_view(name='omh-routing', file_path='references/skill-common-rail.md')`.

## When to Use

Use when Hermes should turn a natural recurring/cron-like request into a scheduled ops blueprint without claiming host automation, platform delivery, source retrieval, or no-agent execution.

    Strong routing signals: `automation-blueprint`, `scheduled ops`, `scheduled operation`, `scheduled operations`, `automation blueprint`, `cron blueprint`, `cron-ready`, `recurring ops`, `recurring workflow`, `keep watching`, `keep monitoring`, `watch continuously`, `monitor continuously`, `every morning`, `every day`, `daily digest`, `weekly digest`, `automate this`, `automate workflow`, `send to slack`, `send to discord`, `post to telegram`, `only if changed`, `silent if nothing changed`, `schedule this`, `ずっと監視`, `監視し続け`, `継続的に監視`, `매일`, `매주`, `정기`, `예약`, `자동화`, `자동화해줘`, `스케줄`, `슬랙`, `디스코드`, `텔레그램`, `보내`, `공유`, `변화 없으면`, `조용히`, `계속 감시`, `계속 모니터링`, `계속 지켜봐`, `반복해줘`, `반복 실행`, `반복 일정`, `автоматизируй`, `сделай автоматизацию`, `крон задача`, `cron задача`, `напоминай мне каждый`, `реши это скриптами`, `持续监控`, `持續監控`, `一直监控`, `rancang otomatisasi terjadwal`, `bikin alur kerja otomatis setiap hari`, `rancang pengiriman ringkasan otomatis`, `thiết kế tự động hóa theo lịch trình`, `tạo luồng công việc tự động hàng ngày`, `thiết kế gửi tóm tắt tự động`

## Catalog Metadata

Category: `operations`
Phase: `scheduled-ops-blueprint`
Hermes role: `operator`
Quality tier: `ops-blueprint-gated`
Reasoning demand: `light`

Quality bar:

- Recommend one of cron, heartbeat, loop, and native goal, say why the other three lost, and carry its stop condition; a recommendation with no stop condition is not an answer, because what ends it is the only thing that separates the four — load `references/recurring-surface-choice.md` for the comparison, retry, and delivery rules.
- Name cadence/timezone uncertainty, delivery target, silence/no-change rule, selected skills, and context chain.
- When the recurring work is saved, say it is paused and name what activation needs: explicit overlap, missed-run, retry, backfill, and failure-pause decisions, an approval reference, and an observer from the approved runtime surface.
- Before activation, say what the policy does when a prior run is still active, when a window is missed, and when failures repeat; after a safety pause, report the applied policy and that resuming needs a policy revision.
- Opt-in `quiet_swe_watch` fills all five failure-policy postures (`overlap=skip_when_running`, `missed_run=run_once_when_late`, `retry=no_retry`, `backfill=no_backfill`, `failure_pause=pause_after_consecutive_failures` with threshold `3`) while `pause_after_consecutive_failures` holds only when someone acts on Hermes's review notice; see `references/recurring-surface-choice.md`.
- When a one-off check could become an ongoing watch, offer a "Keep watching this?" card naming scope, cadence, and quiet-by-default (`[SILENT]` + `continuity`), and ask for one confirmation (opt-in `watch_graduation` defaults silence to `only_report_changes`); Activation is never OMH's.
- Project the prepared native blueprint onto Hermes' own fields: the `metadata.hermes.blueprint` block (schedule, deliver, prompt, no_agent) and the matching `cronjob_manage` create call when `cronjob_manage` is in your tool list or tool_search finds it, otherwise give the user the equivalent `hermes cron create` command; report-on-change is a `[SILENT]` final reply. A model pin is the user's to set: the block's own `model` and `provider` keys, `hermes cron create` or `hermes cron edit` with `--model` and `--provider`, or `pinned=true` only on the user's explicit request where `cronjob_manage` offers it.
- Map overlap, missed-run, retry, backfill, and failure-pause onto what Hermes cron does natively and say which choices it cannot honour, so nobody is asked for a policy the runtime ignores; the map is in `references/recurring-surface-choice.md`.
- After activation, read status from Hermes, not from the blueprint: `cronjob_manage` list (state, last_status, next_run_at), `hermes cron runs`, open `hermes cron incidents` (detected or alerted), and read-only `omh hermes cron-proof`.
- When a failing watch needs a code fix, use `omh watches remediate PROFILE:JOB_ID` to inspect a prepared handoff. Open `omh -w` from the intended repository only after confirming it is the right one. The packet is `prepared_not_observed`: it proves no worktree, execution, or fix. Create a Kanban triage ticket only on explicit request.
- Expose whether a no-agent watchdog is a candidate without claiming it exists or ran.
- A wait on one pull request's checks or review is a monitor job, not a recurring agent run: follow the PR watch recipe in `omh-github-event-ops` (`skill_view(name='omh-github-event-ops', file_path='references/pr-watch.md')`), whose monitor script wakes the agent only when the PR's settled state changes and whose deadline and repeat count end the job.
- When the person asks to be told when new mail matches a filter (Gmail), a calendar event is about to start (Google Calendar), a Notion page or database changes, a Linear or Jira issue is assigned to them, an Obsidian vault folder changes, or a Sentry issue opens, follow `references/monitor-recipes.md`: install that recipe's script from `toolkit/monitors/` as the job's monitor script, so the agent wakes only when the script's output changes, and create the job paused until the person confirms.
- When the person asks to watch a Slack or Discord channel and be told first when a post matches a condition, follow `references/channel-watch.md`: confirm where, what, how often, and where it reports in one line, then install the collector from `toolkit/` as `toolkit/README.md` describes (`skill_view(name='omh-automation-blueprint', file_path='toolkit/README.md')`), write its config, and create the job yourself.
- List host automation, gateway delivery, source retrieval, and no-agent execution as not evidence until observed.

Handoff policy:

Keep schedule intent, delivery policy, silence rules, context-chain selection, and status narration in Hermes; prepare host automation or no-agent follow-up only after an operator/wrapper records observed runtime evidence.

Safety rules:

- Do not claim host cron, Hermes automation, gateway delivery, source retrieval, no-agent execution, plugin load, or connector work from a prepared blueprint.
- Keep scheduled operations as projection metadata until the host runtime supplies observed evidence.
- A saved recurring intent is paused; never report that an occurrence ran without a runtime run reference recorded against that exact intent revision.
- A prepared failure policy is not enforcement: OMH never starts, skips, queues, retries, or backfills an occurrence, and a policy decision is not proof the runtime honoured it.
- Route later coding, material generation, or report delivery into separate accepted handoffs when needed.
- OMH creates, pauses, and removes no cron job: activation is the user's or Hermes' (`/blueprint`, an accepted Suggested Cron Job, a `cronjob_manage` create the user asked for in this conversation, or a `hermes cron create` the user runs), and a job Hermes lists is observed status, not proof that a run delivered.
- Never schedule a job that moves money because an agent run on a schedule never spends; use `omh-spend-gate`.

## Completion Checklist

- Confirm the workflow target, evidence boundary, and stop condition are named.
- Report which outputs are prepared, observed, blocked, or missing.
- Name the smallest next verification or handoff instead of claiming completion from narration.

## Recovery Notes

- If a stop condition is missing, retain the recurring request and cadence, mark the choice among cron, heartbeat, loop, and native goal unresolved, and hand back recurring_surface_comparison/v1 with the stop-condition question.
- If overlap, missed-run, retry, backfill, or failure-pause decisions remain open, retain prepared_native_blueprint/v1, mark activation unresolved, and hand back the missing policy choices and native-runtime limits before activation.
- If no run reference exists for the saved intent revision, retain hermes_recurring_intent/v1, mark execution and delivery not_observed, and hand back `hermes cron runs`, `hermes cron incidents`, and read-only `omh hermes cron-proof` as the next status checks.

## Runtime Evidence

Preferred harness for this skill: `scheduled-ops-blueprint`.

```sh
omh runtime record --skill automation-blueprint --harness scheduled-ops-blueprint --status started
```

Record observed delegation results; otherwise return `not_available` or `not_observed`.
Prepared OMH routing is not execution, review, CI, merge-readiness, or merge evidence.
- Treat wrapper memory/context summaries as advisory local context, not proof of opaque Hermes memory reads or changes.
Preserve workflow intent and stop conditions; verify before claiming completion.
Reply in the user's or channel's language across replies and progress updates (English tools never switch it; SOUL.md is fallback only); its SOUL.md persona owns tone, speech level, and sentence endings, and OMH shapes structure and content only. When the requested output is delivered, put any open points inside the result and end with no question or offer; only when the person asked to choose or decide and that choice is still theirs, end with one specific question about it, not a list, a generic offer, or a footer; the shared rail's Reply Language And Host Voice and Turn Ending sections hold the full rule.

Use Hermes-native subagent/delegation features when available: native subagents -> Hermes delegation when available, otherwise sequential lanes.
