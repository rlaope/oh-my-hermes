---
name: "dag-ulw"
description: "[omh] Large multi-part job to run on its own: plan it as a graph of small nodes, run the ready ones in parallel through Hermes' delegate_task, verify the goal with a separate node, and repair failed nodes before reporting. Use when the user says: dag-ulw, dag ulw, ulw dag, dag ultrawork, ultrawork dag, даг ультраворк, граф задач, задачи графом."
license: MIT
author: "oh-my-hermes maintainers"
metadata:
  hermes:
    tags: [workflow, oh-my-hermes, agent-coordination]
    category: agent-coordination
    phase: dag-delivery
    role: tracker
    quality_tier: evidence-gated
    related_skills: [ulw-work, ulw-plan]
    fallback_for_tools: [skill_view]
---

# DAG

Use `/dag <task>` in OMH to start a graph. `/dag` alone opens the graph. The installed skill is `dag-ulw`.

## Why This Exists

`dag-ulw` exists so a big job runs end to end without the person driving it: the parent plans a graph OMH can validate and draw, runs the ready nodes in parallel on Hermes' own children, verifies the goal with a separate node, and repairs before it reports.

## First Steps

- Start at once; there is no plan approval. Write the goal in one line, and pass each separately checkable outcome the request names as `criteria` (id and one line); a criterion names the state the person asked for (it works on staging), not that a check was run or its result reported; never ask the person to list them.
- When the conversation holds a plan the user accepted (from `omh-plan`, `ulw-plan` or `omh-refactor-plan`), build the graph from it instead of re-planning: each task becomes a node with its id, depends_on and write scope, its done check goes into VERIFY and STOP WHEN, and its closing verification task becomes the `role: verify` node; plan only what it leaves open.
- When the request may be work in several parts or over many targets but gives no change to run on each, do not define a run yet: ask one short question whether to run it as a DAG, then do what the answer says. When its words can mean stopping the run in progress or naming work for a new one, ask one short question that names both readings, cancel (`omh_dag action=cancel`) or a new run, before either. A turn that only stops or checks a run: do not define a new run; call `action=cancel` or `action=status` and say what it showed.
- Plan the graph and call `omh_dag action=define` with the complete run `goal` and each node's id, label, category, prompt, depends_on, write_scope and role (`build` by default; `baseline`, `verify`, `review`); fix every refusal and read the lint before going on. Never `delegate_task` before `define` returns its calls. The saved goal reaches every native task; local VERIFY does not replace goal acceptance.
- Small job (at most 3 build and 6 nodes in all, one verify node with no full suite, identity or `local`, no baseline or `owner` node): define with `fast=true`; the parent runs the verify node's check itself and settles it, saving a child and a turn. Guards stay; full-suite or multi-lane work uses a normal run. Several nodes back in one turn: batch `settles`.
- Keep the plan todo as the run's layers in ONE tool: `todo_list` when `todo_list` is in your tool list or tool_search finds it (OMH mirrors it), else `omh_todo`; an accepted plan stays in `omh_todo`. One item per layer, named for what it delivers, never a list of its nodes (the panel draws those); advance it as each layer settles.
- Before defining nodes, read `omh_role action=list` and compare built-in and custom identity responsibilities equally. User instructions and project ownership win. Read suitable definitions with `action=read identity=REFERENCE`; record the choice in each node's optional `identity` (`builtin:name` or `custom:name`). Omit it when none fits. Identity is prompt guidance; `role` remains build/baseline/verify/review and `category` describes the work.
- For each call `omh_dag` returns, run its route (`omh_delegate_route`, set or fallback as given), check that it succeeded (a refusal or exhausted chain stops dispatch), then `delegate_task` with the tasks unchanged; never more calls than it returned. A call whose route names a `backend` (Hermes' model_map or profile_routes) runs no route tool: its tasks already carry what that backend takes. After background dispatch, end the turn with one status line. Never wait or poll. When `delegate_task` returns the children's results inside the call (a one-shot or other finite session), settle them and dispatch what settle returns in the same turn instead: no completion comes back as a later turn there. In a joined turn, `delegate_task` joins each call in sequence, so only siblings in the same `tasks` array run concurrently (`omh_dag` groups ready nodes only when category, optional identity, `local`, and route/retry state match); give comparable independent nodes the same category and optional identity to run them in one batch, and keep distinct routes, effort, local-only requirements, or identity instructions in separate calls.
- On each completion read the node's handoff file and call `omh_dag action=settle` (accepted, failed, or blocked; a provider error is failed with provider_error); a verify node with criteria is accepted only when every `CRITERION` line says met, failed when one is unmet, blocked when one could not be checked here. A handoff with an `ESCALATE:` line is settled `escalated`, that question as the reason; never answer it yourself and accept. A handoff with a `PARKED:` line handed a long wait back: it is settled `parked` with that wait as the `handle` and a `wake_at`, and the `say` tells you how to arm the wait. Dispatch what it returns in the same turn.
- When the run reports done, check each node against its SCOPE and the goal criteria: extend the run when work is missing, otherwise report.

## Do Not Use When

- One small change with one owner and one check: run it directly, or use `ulw-work` when the person named it.
- The plan itself is still undecided and needs a reviewed decision record first; use `ulw-plan`.
- Workers must talk to each other mid-run rather than hand off through files; use `ulw-work` coordinated lanes.
- The graph tool (omh_dag) is not in your tool list: say so and offer `ulw-work` for the same plan; do not simulate the graph in chat.

## Examples

Good example:

- Prompt: dag ulw: add the export API, its UI button and the docs page, then verify with the full test suite
- Expected behavior: Define four nodes (api, ui after api, docs after api, verify after all), dispatch api, settle from its handoff, dispatch ui and docs together, run the verification node, report with the run summary.
- Why: Three producers with one ordering edge and a shared verification fan-in is the shape the graph is for.

Bad example:

- Prompt: dag ulw fix the typo in README
- Expected behavior: Fix it directly; a one-node graph adds a tool round trip and a status line for nothing.
- Why: One bounded edit has no parallelism or ordering to plan.

## Completion Checklist

- The run was defined in `omh_dag` before the first dispatch, and every dispatched node was settled.
- No two concurrently runnable nodes shared a write scope without an edge.
- A separate verification node ran the real command after every producer.
- Every accepted node was checked against its SCOPE. Repairs and extensions stayed within their limits. Exhausted nodes stayed failed.
- The report names what is still open and includes the observed run summary or an explicit run-summary not_available line before any specific next-action question.

## Recovery Notes

- A failed node blocks only its dependents. Continue independent work while respecting holds and approvals.
- When `ready` returns no call because no slot is free, end the turn; the next completion frees one.
- When the conversation was compacted, `omh_dag action=status` still finds the run.

## Workflow Lane

- Current lane: **Intent -> plan** - clarify, plan, ship, or loop goals.
- If intent belongs to another lane, hand back to `omh-routing` or name the adjacent workflow.
- Shared product, routing, compatibility, and evidence rules: `skill_view(name='omh-routing', file_path='references/skill-common-rail.md')`.

## When to Use

Use when the request is a job of several parts that can run in parallel or in an order (a feature across modules, a migration, a broad cleanup, research then build then verify), or when the person says dag ulw.

    Strong routing signals: `dag-ulw`, `$dag-ulw`, `dag ulw`, `ulw dag`, `dag ultrawork`, `ultrawork dag`, `даг ультраворк`, `граф задач`, `задачи графом`

## Catalog Metadata

Category: `agent-coordination`
Phase: `dag-delivery`
Hermes role: `tracker`
Quality tier: `evidence-gated`
Reasoning demand: `standard`

Quality bar:

- When adapting an existing capability, load `skill_view(name='omh-verification-gate', file_path='references/adaptation-quality.md')` before accepting a plan, dispatching work, or claiming completion; carry its criteria and comparisons into tasks and evidence.
- Split for work that can run side by side: every child pays a start, a read of the repo and a handoff before its work counts, so a small step that only follows another (wiring, the docs for it) belongs in the node it follows, and parts that share a write scope or a judgement are one node. Several parts with nothing to run side by side are still a graph (baseline, one build node, verify), not a reason to skip it.
- Climb the difficulty ladder `quick` -> `unspecified-low` -> `unspecified-high` with a one-line reason per climb. When one build node's judgement decides the run (a design decision, a root cause, a contested trade-off), give it `ultrabrain` where your routes serve it, at most one; a graph whose every node is `deep` or `deep-work` is a routing failure. Review with two `role=review` nodes side by side, `review-deep` on the diff and `review-wide` on the code around it, where your routes serve them; merge both findings. A `role=baseline` node stays `quick` or `unspecified-low`; a `role=verify` node judges the run goal and baseline exemptions, so climb the ladder for it; it is not the `ultrabrain` node.
- Write every node prompt self-contained, as you would brief a colleague who knows the project but not this conversation, in order: TASK, DELIVERABLE, SCOPE (what it may read and write), VERIFY (the literal command and expected result), STOP WHEN. Give a build node `review_focus`: what you will look for when you read its work.
- `depends_on` only orders nodes; data moves through the handoff files `omh_dag` names, never through the parent's memory.
- Before full-suite verification, run a `baseline` node before changes and record in its handoff each failure's test id, assertion/error signature, command, environment and revision; make verification depend on it and exempt only those signatures re-executed under a comparable command at the pinned base and candidate revisions. Never exempt a changed same-id failure, missing evidence, skipped or reduced coverage, collection/exit errors, or security/mandatory gates; disclose genuine baseline failures as pre-existing rather than calling a full-suite-green goal met.
- End every run with a `role: verify` node that depends on every producer, runs the real command, and is never the node that built the work; with criteria it writes one `CRITERION` line per criterion.
- Completion is a claim: report the goal met only when `omh_dag` says `verdict: verified`, and first check each node against its SCOPE in both directions, nothing owed missing and nothing beyond it done. The reply states the result in plain words (the goal is confirmed; part is not, and which; a check could not run here, and why; how many criteria were met, and how many of those OMH only has from a helper's report; name a criterion by what it says, not its id); verified, unverified, needs_repair, blocked, settle and node ids are record words, not reply wording.
- Goal loop: verify, repair, extend, verify. Use the profile repair cap (otherwise two). Set `max_repair_cycles` (2–10) at define only on explicit request. From cycle two, re-plan and name the changed `strategy` in `omh_dag action=repair`. Use `omh_dag action=extend` for gaps after all nodes pass (two rounds), or once on a stopped run if `continuation.available` permits new independent work. Take each safe next step in the same turn without asking the person to continue. Preserve and report unresolved failures.
- A familiar re-run of the same goal may pass `carry_forward` (the base revision) at define: nodes an earlier run at that base accepted unchanged are carried, not run again, and listed; the verify node always runs.
- Unknown path: scout first; see 'When the path is unknown' in `references/run-loop.md`.
- On a messenger, handle missing scope in the same DAG request. Ask one focused question only if a decision blocks the work, then plan, build and verify without requiring another command. Reply with the run's one status line on routine intermediate completions. Give blockers and decisions priority. Dispatch as `omh_dag` groups the calls. Load `references/run-loop.md` for the messenger, repair, extend and export details.
- A mid-run user message is an interjection, not a stop: answer it briefly and, in the same reply, continue the run — re-read the phase todo when one is active and dispatch or advance the next pending step, or name the armed wait it is waiting on -- handle, bound completion signal, deadline -- instead of re-reading status. Only the user's explicit stop or cancel, or the engine's own completion gate, ends the run; when the interjection changes scope, say so and update the declared plan or todo instead of silently abandoning it. A mid-run message is the latest steering for the active task, not automatically a replacement objective: it replaces the objective when the user says so and steers the current one otherwise.
- A follow-up that needs new authority, materially expands the scope, or changes external state not already authorized is described first and started only on the user's approval: the turn ends by naming that next action and asking whether to take it, as one question carrying the choices the user has, never by declaring what will not be done; persistence never broadens the authorized scope. A refused escalation is answered the same way, with a safer alternative inside the boundary or the authorization the boundary asks for — never a workaround or an indirect execution.
- The closing brief scales to the change: one or two sentences for a simple change. Lead with the result and validation; omit abandoned approaches unless they explain a tradeoff, and internal bookkeeping. Disclose requested-but-not-done work and material prepared/unmerged work; omit unrelated non-action footers. Required accounting stays outside this scaling. Order: result -> relevant evidence/limits -> observed accounting (when required) -> specific question (if useful). For a real unresolved user decision or a useful briefing discussion, offer one specific, content-linked question. Completed work needs no question; discussion grants no authority. Never estimate usage.
- Close a finished run with `omh_run_summary` and print its summary_text verbatim, or an explicit run-summary not_available line, before any specific next-action question -- never estimated numbers.

Handoff policy:

Hermes owns the plan, the dispatch, the settling and the verdict; every node runs as Hermes' own `delegate_task` child, routed per category with `omh_delegate_route`. OMH's `omh_dag` tool keeps the graph, and only its calls start nodes: a `delegate_task` without the `[dag:<run>/<node>]` marker it returned is no node of the run. Coding nodes go to an external coding CLI only when the person named that owner in a request that invokes dag-ulw and defines the run; a choice counts only for the request it was made in, so an earlier request's choice, `omh chat` or `omh coding` does not count. Then `omh_dag` lists each owner's nodes under `exports`. Otherwise no external CLI runs.

Required inputs:

- the goal and the criteria that prove it
- the workspace the nodes may change

Expected outputs:

- `omh_dag/v1` run with nodes, edges and settled outcomes
- verification node result against the goal criteria
- closing report: what passed, what is still open, the run summary

Artifact expectations:

- `omh_dag/v1` record under the OMH home, one per run
- one handoff file per node, written by its child and read by the nodes after it

Safety rules:

- Two nodes that can run at the same time never share a write scope; a shared file needs an edge or one owner.
- A node's own report is a claim: settle it accepted only after reading its handoff file, and settle a child that says it is blocked as blocked.
- Ask the person only for scope, spend, or an irreversible step, as one required `Authorize` question; an unanswered question means that part does not start.
- No external coding CLI runs unless the person named it as the coding owner in this request.

## Runtime Evidence

Record observed delegation results; otherwise return `not_available` or `not_observed`.
Prepared OMH routing is not execution, review, CI, merge-readiness, or merge evidence.
- Treat wrapper memory/context summaries as advisory local context, not proof of opaque Hermes memory reads or changes.
Preserve workflow intent and stop conditions; verify before claiming completion.
Reply in the user's or channel's language across replies and progress updates (English tools never switch it; SOUL.md is fallback only); its SOUL.md persona owns tone, speech level, and sentence endings, and OMH shapes structure and content only. When the requested output is delivered, put any open points inside the result and end with no question or offer; only when the person asked to choose or decide and that choice is still theirs, end with one specific question about it, not a list, a generic offer, or a footer; the shared rail's Reply Language And Host Voice and Turn Ending sections hold the full rule.

Use Hermes-native subagent/delegation features when available: native subagents -> Hermes delegation when available, otherwise sequential lanes.
