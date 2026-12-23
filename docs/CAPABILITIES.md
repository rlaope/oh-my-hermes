# OMH Capability Manifests

OMH capability manifests are runtime-readable maps for Hermes, plugin tools, and
wrapper backends. They answer one bounded question:

This is an agent, wrapper, and maintainer reference. Normal users ask Hermes
what OMH can do; they do not need to run the capability commands below.

What can this installed OMH surface prepare, explain, or observe, and what is
still not evidence?

The manifests are not a new source of truth. They are deterministic projections
over existing OMH catalogs and contracts:

- skill metadata from `src/skills/catalog.py`
- situation playbooks from `src/catalogs/playbooks.py`
- role descriptors from `src/catalogs/roles.py`
- routing and locale policy from `src/routing/*`
- wrapper action ids from `src/wrapper/contract.py`
- runtime observation events from `src/runtime/records.py`
- plugin hook/tool metadata from `src/plugin_bundle/omh/*`
- optional MCP bridge metadata from `omh mcp manifest` and host recipes from
  `omh mcp config-recipe`

Use:

```sh
omh capabilities export --json
omh capabilities export --section keywords --json
omh capabilities summary --json
omh capabilities impact
omh capabilities impact --json
omh capabilities list
omh capabilities inspect ultrawork --json
omh capabilities inspect handoff-guide --section roles --json
omh capabilities inspect request-to-handoff --section playbooks --json
omh capabilities project "prepare a coding handoff for this issue"
omh context brief "make an image card for this PR" --json
```

The Hermes plugin no longer registers `omh_capabilities`, `omh_context`,
`omh_interact`, `omh_recommend` or `omh_probe` (retired in F7, unused in
30 days of real sessions). Their contracts stay on the CLI: `omh capabilities`,
`omh context brief`, `omh chat interact`, `omh recommend` and `omh probe`;
`omh_recommend` and `omh_probe` are also tools of the MCP bridge below.
Use `action=summary` when Hermes needs to answer "what can OMH do?" or render a
small workflow picker/card without asking the user to approve a shell catalog
command. `summary` is also what the tool returns when no `action` is given;
a call that names only a `section` gets that `export` section instead.
`action=export` returns the full capability manifest, close to a megabyte,
without a `section`. Hermes writes a tool result that large to a file and shows
the model only a short preview, so export stays an explicit choice and is best
narrowed with `section`.
Use `action=impact` to separate locally proven route selection from guidance,
host load, provider availability, artifact verification, and comparative
outcome claims. The report intentionally has no aggregate capability score.
Friendly section aliases such as `roles`, `agents`, `patterns`, `tools`, and
`evidence` are accepted as input; JSON responses keep the canonical section
names shown below.

The summary also includes `capability_families`, the user-facing front door for
normal chat surfaces:

| Family | What Hermes should show first |
| --- | --- |
| Plan and decide | Clarify goals, prepare plans, and make loop or decision paths explicit. |
| Learn and gather | Find sources, explain papers, triage signals, and prepare source-backed briefs. |
| Retain knowledge | Capture reviewed project knowledge and prepare provider-neutral wiki or external knowledge connections without claiming writes. |
| Create materials and visuals | Shape files, reports, packages, and image-card prompts before generation is claimed. |
| Delegate coding and ship | Prepare scoped handoffs and dynamic typed target workflow charts across model, runtime, wrapper, tool, and agent surfaces after scope is clear. |
| Operate and observe | Show setup health, automation, workflow learning, memory review, status, and repair next steps. |

Capability families are the public, user-facing front door. The older lanes and
groups remain in the manifest as compatibility context for wrappers, tests, and
existing plugin surfaces; they should not be introduced to normal users before
the family layer.

## Task-Scoped Projection

Every payload above is a whole-catalog snapshot. That is the right answer to
"what can this install do?" and the wrong answer to "what does this request
need": a request that needs two capabilities was still handed all of them, so
the inventory ate context, diluted the routing signal, and put authority the
task never asked for in front of the model.

`omh capabilities project "<request>"` answers the second question as a view
over the same catalog. It emits `omh_capability_projection/v1`:

```sh
omh capabilities project "prepare a coding handoff for this issue"
omh capabilities project "prepare a coding handoff for this issue" --json
omh capabilities project "prepare a coding handoff for this issue" --expand plan
omh capabilities project "<request>" --task-id task-a --authority-digest <digest>
```

How it behaves:

- **Selection reuses the router.** The shortlist comes from `omh recommend`'s
  scorer and the family mapping, not from a second ranking, so a projection can
  never disagree with the route the user is about to be offered.
- **Two levels.** The projection carries a compact summary per relevant
  capability: id, family, one-line description, next action, why it matched,
  and score. Exact detail requires an explicit `--expand <capability>`, and a
  capability the projection did not include cannot be expanded.
- **Budgeted.** Content size is measured against `omh_run_context_budget/v1` --
  the same per-task ledger the runtime observe surfaces spend from, keyed by
  `--task-id`. Over budget, the lowest-ranked capabilities are dropped and
  named; past the floor the payload degrades to
  `omh_capability_projection_summary_only/v1` with `budget_drop` carrying the
  dropped ids and the byte numbers. A drop is never silent.
- **Closed exclusion vocabulary.** Every offered capability that is not
  included is accounted for by exactly one of `beyond_context_budget`,
  `not_granted_by_authority`, `not_relevant_to_request`, or
  `outranked_by_shortlist`. Only capabilities the router actually considered are
  itemized by name; the rest are counted. Naming ninety irrelevant workflows to
  explain their absence would restore the dump this surface removes.

### Approved Authority Is Frozen

`omh_capability_authority/v1` records what a task's approval covered. A
projection is a VIEW over it and can only intersect, which is enforced by the
shape of the API rather than by a rule a caller must remember: the grant is a
frozen record holding a frozen set, one function builds it, and the refresh
entry point takes no authority parameter at all. Re-projecting against a
catalog that grew since approval therefore cannot widen anything -- the new
capability appears as an exclusion carrying `not_granted_by_authority`.

The grant is re-derived from this install's capability policy on every
invocation and identified by a digest. Pass `--authority-digest` with the value
you approved and the command refuses with exit code 2 and an
`omh_capability_authority_change/v1` report when the local policy has moved,
instead of quietly serving a different view.

The projection reads no clock and touches no network. The context budget is a
parameter, so the same request against the same grant and budget projects byte
for byte the same payload.

## Sections

| Section | Purpose |
| --- | --- |
| `agent_roles` | Responsibility roles such as research, planning, review, and coding handoff. They are descriptors, not runtime agents. |
| `skills` | Skill capabilities, triggers, harnesses, quality bars, handoff policy, and orchestration eligibility derived from the generated skill catalog. |
| `hooks` | Plugin tools/hooks plus wrapper event contracts and whether each surface is only supported or actually observed. |
| `keywords` | Explicit invocation prefixes, natural-language routing rules, locale aliases, conflict policy, and guard rules. |
| `orchestration_patterns` | Safe workflow patterns such as clarify-then-plan, plan-execute-verify, team pipeline, dynamic typed target workflow, worktree isolation, loop tick, and executor session handoff. |
| `playbooks` | Situation-level workflow maps such as request-to-handoff, feedback triage, research department, materials processing, and idea-to-deploy, including owner/action hints for the first wrapper card. |
| `tool_requirements` | Tool/MCP requirements when derivable, plus setup guidance for the optional allowlisted OMH MCP bridge. |
| `evidence_boundaries` | The shared prepared-vs-observed claim rule. |
| `omh_awareness` | The session-stable awareness primer the plugin registers as a system prompt section. |
| `achievement_evidence` | Evidence contracts for claims about Hermes achievement badges, read only from local plugin artifacts. |

## Claim Boundary

Capability presence means OMH can prepare guidance, status, or a handoff. It
does not mean Hermes loaded a plugin, a worker ran, code changed, review passed,
CI passed, or a PR was merged.

`omh coding dynamic-workflow` prepares `dynamic_coding_workflow/v1` and an SVG
`dynamic_coding_workflow_chart/v1` image attachment that names each prepared
stage's role, target, target type, model, cost tier, and gate. The artifact is
a workflow proposal for a wrapper or operator to show in chat; it is not target
selection, runtime dispatch, model invocation, review, verification, CI, or
merge evidence until matching observed records exist.

Model, runtime, wrapper, tool, and agent targets are distinct. A GLM-like entry
is a model target; a Pi-like entry is a runtime or agent surface target.
Defaults describe dynamic planning, implementation, and review target pools
instead of preselecting concrete models, runtime agents, tools, or wrappers.

Those claims require matching local wrapper or runtime artifacts such as
`runtime_observation/v1`.

Workspace-isolation guidance uses `worktree_session_isolation/v1`. It can tell a
wrapper to keep the same workspace, recommend a worktree, or require a worktree
before opening a coding agent. It is still prepared guidance until a wrapper or
operator invokes or observes the workspace action. Worktree creation is deferred
to native tooling — upstream Hermes manages worktrees (Kanban worktree-per-task
and Desktop Projects) or you can run `git worktree add` — and OMH records
`omh_worktree_observation/v1` for the resulting worktree. `omh worktree bind`
can then return `worktree_executor_binding/v1` so a wrapper can show
open/attach/record actions for the selected coding agent. Those records prove
workspace isolation and session-start guidance only, not executor dispatch,
implementation, review, CI, or merge.

The optional MCP bridge uses `omh mcp serve` and exposes only `omh_status`,
`omh_recommend`, and `omh_probe`. `omh_probe` can include the parity matrix and
capability roadmap when the host asks for them. `omh mcp config-recipe --host
claude-code|codex|opencode|cursor|generic` can print copy-paste snippets for
common MCP-capable hosts. `omh setup --with-mcp --mcp-host
codex|claude-code|opencode|cursor` can also write the local host config entry
directly. Bridge availability and host config text are not host-load evidence.
A host or wrapper that actually observes bridge load or use can record
`omh_mcp_host_session/v1` with `omh mcp observe-host`; that remains session
evidence only.

The managed plugin bridge has the same split. Local install/import/register
smoke proves the bundle is present and importable, including tools such as
`omh_status` and `omh_todo`. Host or wrapper evidence that Hermes
actually loaded or used the plugin is recorded separately with
`omh plugin observe-host`, or self-recorded by an invoked plugin tool/hook when
the host passes bounded `observation` metadata, as
`omh_plugin_host_observation/v1`. Active readiness requires the latest observed
event to be `plugin_load`, `tool_call`, `hook_call`, or `status_query`;
`blocked`, `session_end`, and `plugin_unload` do not make the native bridge
active.

## Why This Exists

Hermes and wrapper surfaces should not need to scrape README prose to know which
skills exist, which actions are safe, or why a route was selected. The capability
manifest gives them a compact local contract while preserving OMH's direction:
Hermes remains the chat surface, selected executors own implementation, and OMH
keeps the evidence boundary visible.
