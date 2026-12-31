# Documentation

This directory is the public operating map for oh-my-hermes. Start with the
job you need Hermes to handle, then open the contract that owns it.

OMH is a Hermes-native wrapper orchestration layer. Hermes owns chat intake,
clarification, source-backed research, planning, and status narration. OMH
provides deterministic local routing, generated skill guidance, wrapper
contracts, prepared handoffs, and evidence records. The selected coding
executor owns coding work when it leaves Hermes.

The core claim boundary is simple: `prepared_not_observed` is useful context,
not execution, provider access, artifact generation, review, CI, deployment,
merge readiness, or a merge.

## Who Runs What

People normally talk to Hermes and use only two OMH maintenance commands:
`omh setup` and `omh update`. `omh doctor` is the normal health-check command.
Coding, research, creation, operations, memory, and model-setup requests should
begin as natural-language requests to Hermes.

The rest of the CLI is an agent and operator control plane. `omh coding`, `omh
runtime`, `omh chat`, `omh memory`, `omh loop`, `omh harness`, and related
commands are primarily called by Hermes Agent, wrappers, coding agents,
automations, or maintainers. This documentation keeps those commands available
for precise integration and debugging, but labels them as backend or operator
references rather than normal user steps.

## Start Here

| Goal | Read |
| --- | --- |
| Install, update, repair, or remove OMH | [Installation](INSTALLATION.md) |
| Use OMH workflows in Claude Code, Codex, Cursor, opencode, OpenClaw, or pi | [Agent Skills projection](AGENT-SKILLS.md) |
| Publish npm/Bun and Homebrew artifacts | [Package-manager distribution](DISTRIBUTION.md) |
| Configure editable Hermes/Maestro model routing | [Installation: Guided Model Setup](INSTALLATION.md#guided-model-setup) |
| Run OMH with local and open-weight models (Ollama, llama.cpp, vLLM, presets, benchmarks) | [Local and Open-Weight Models](LOCAL-MODELS.md) |
| Install on native Windows, and know what is POSIX-only there | [Installation: Windows](INSTALLATION.md#windows) |
| Put the omh-mobile phone app on an Android phone and pair it with your computer | [omh-mobile: Install and set up](OMH-MOBILE.md#install-and-set-up) |
| Understand what OMH is and is not | [Direction](DIRECTION.md) |
| Understand modules, artifacts, and ownership | [Architecture](ARCHITECTURE.md) |
| Inspect the runtime-readable capability map | [Capabilities](CAPABILITIES.md) |
| Turn a capability family on or off without uninstalling | [Capability Toggles](CAPABILITY-TOGGLES.md) |
| Move a configured profile to another machine or teammate | [Setup Profile Pack](SETUP-PROFILE-PACK.md) |
| Block a Hermes tool call with a rule you wrote | [Toolcall Rules](TOOLCALL-RULES.md) |
| See which of an unattended batch's calls the rules refuse, before it starts | [Toolcall Rules: Rehearsing a planned batch](TOOLCALL-RULES.md#rehearsing-a-planned-batch) |
| Let one profile's bot push its branch and open its own PR when nobody can answer (operator) | [PR Delivery Grant](PR-DELIVERY-GRANT.md) |
| Know why a reply got an OMH notice or a cron change was refused (operator) | [Turn Evidence and Cron Policy](TURN-EVIDENCE.md) |
| See which coding work is running, in which session | [Coding Observability](CODING-OBSERVABILITY.md) |
| See how warm a profile's prompt cache is and why it goes cold (`omh cache`) | [Prompt-Cache Report](PROMPT-CACHE.md) |
| Understand measured and unproven impact claims | [Capability Impact](CAPABILITY_IMPACT.md) |
| Browse all generated skills and harness metadata | [Workflow Reference](WORKFLOWS.md) |
| Find opportunities, tailor truthful applications and track confirmed outcomes | [Career workflow](AI-JOB-SEARCH.md) |
| Run optional polygon intersection, public biomedical reconciliation or prepared-input docking | [Domain science toolkits](domain-skills/README.md) |
| Choose visual techniques and compare renders across revisions | [Design studies and matched review](DESIGN-STUDIES.md) |
| Apply Apple UI design/review/improvement guidance | [Apple Design Guidance](APPLE-DESIGN.md) |
| Track the external skill sources our skills reconstruct | [Skill Upstream Sources](SKILL-SOURCES.md) |
| Check whether a skill folder loads in Hermes, Claude Code, Codex and other hosts, offline | [Skill Host-Fit Check](SKILL-EVAL.md) |
| Prepare coding work for a selected executor | [Delegation-First Completeness](DELEGATION_FIRST_COMPLETENESS.md) |
| Inspect an unattended handoff's advisory risk signals (agents/operators) | [Handoff Risk Scan](HANDOFF-RISK-SCAN.md) |
| Integrate OMH into a Hermes wrapper | [Hermes Agent Integration Runbook](HERMES_AGENT_INTEGRATION_RUNBOOK.md) |
| Capture and recall reviewed project context | [Project Memory](MEMORY.md) |
| Find out which stage failed when a saved memory was not used | [Memory Recall Incident](MEMORY-RECALL-INCIDENT.md) |
| Answer what a web page said as of a date, or compare then versus now | [Temporal Source Receipts](TEMPORAL-SOURCE-RECEIPTS.md) |
| Compare existing HellaSwag results with reported paper conditions without running a model | [Research result audit](REPRO-AUDIT.md) |
| Read a very large PDF, contract, or manual through Hermes in page ranges | [Long Document Reading](LONG-DOCUMENT-READING.md) |
| Judge whether a realtime voice connector keeps whole spoken turns | [Realtime Voice Trial Receipts](REALTIME-VOICE-TRIAL-RECEIPTS.md) |
| See which OMH workflow owns each plugin in the active host catalog | [Plugin Catalog Coverage](PLUGIN-CATALOG-COVERAGE.md) |
| Tell whether a local plugin's declared hooks can block an action or only watch one | [Declared Plugin Hook Contract](PLUGIN-HOOK-CONTRACT.md) |
| Check complete argument fingerprints, unknown identity and repeat-approval compatibility | [Complete Tool Argument Identity](TOOL-ARGUMENT-IDENTITY.md) |
| Distinguish engagement outcomes, child starts, and undelivered hint candidates | [Engagement Observation](ENGAGEMENT-OBSERVATION.md) |
| Understand final Kanban readback limits, omissions and claim labels | [Kanban Readback Ceiling](KANBAN-READBACK-CEILING.md) |
| Tell whether a local plugin can replace its own installed code outside the host update path | [Plugin Self-Update and Code Replacement](PLUGIN-SELF-UPDATE-AUDIT.md) |
| Choose a situation-level workflow | [Playbooks](PLAYBOOKS.md) |
| Prepare or verify a release | [Release](RELEASE.md) |

For a pasteable AI-agent install flow, use the
[Agent Install Protocol](../INSTALL_FOR_AGENTS.md). For a visual explanation of
Hermes memory, skills, tools, gateway surfaces, and OMH's role, see the
[Hermes Agent Architecture Guide](../site/docs/hermes-agent-architecture/index.html).

## Six Capability Families

The public front door groups the installable skills by user intent. Exact
skill names remain available for deterministic routing, wrapper rendering, and
operator control.

| Family | Typical work |
| --- | --- |
| **Plan and decide** | Ambiguous goals, `deep-interview`, `ralplan`, `loop`, and reviewed decision paths. |
| **Learn and gather** | Web research, source finding, papers, data, customer signals, and source-backed briefs. |
| **Create materials and visuals** | Frontend, accessibility, visual QA, images, decks, reports, documents, PDFs, and deliverable packages. |
| **Delegate coding and ship** | Scoped, skill-aware handoffs to Codex, Claude Code, Hermes runtime, or another selected executor, plus review and verification gates. |
| **Operate and observe** | Setup, service quality, reliability, releases, sessions, automation, tools, connectors, and workflow learning. |
| **Retain knowledge** | Reviewed project memory, wiki workflows, and provider-neutral external knowledge connections. |

Use [Capabilities](CAPABILITIES.md) for the manifest contract and
[Workflow Reference](WORKFLOWS.md) for the generated catalog.

## Operating Contracts

- Public docs describe local deterministic behavior, not hidden runtime magic.
- Wrapper UX should present actions, status, and evidence states without making
  normal chat users run backend commands.
- User quick starts should foreground natural-language Hermes requests plus
  `omh setup` and `omh update`; broader CLI examples require an
  explicit agent, wrapper, operator, or maintainer label.
- Coding-heavy requests stay executor-neutral until a coding owner is selected.
- Hermes-native aliases/provider bindings stay outside Maestro; Maestro only
  coordinates prepared external handoffs and never executes work.
- Model recommendations and X/Grok affinity are editable editorial order, not
  benchmark or availability claims. Missing heads can use a confirmed compatible
  Qwen, Gemini, Grok, or other alternative; explicit unavailable choices pause.
- CCAPI for Claude is preferred provider-family metadata only; it is not a
  bundled or probed integration and is considered only when the user declares
  the corresponding local route active.
- Wrapper sessions own chat continuity and plan decisions. Linked runtime runs
  own dispatch, execution, verification, review, CI, and merge evidence.
- GitHub issue intake keeps raw content transient: only checked-in issue forms
  can authorize a connector request, each dispatch consumes one stable
  idempotency key, and connector read-back is the sole creation evidence.
- Generated workflow docs come from the skill catalog
  (`src/skills/catalog_definitions.py` and the other `src/skills/catalog_*.py`
  tables, with derivations in `src/skills/catalog.py`); update the catalog
  before refreshing generated references.
- Project memory under `.omh/memory/` is reviewed OMH-local context. Recall packs
  are not opaque Hermes memory or execution evidence.
- External metric, knowledge, browser, image, video, and connector systems use
  explicit provider boundaries. Configuration is not observed provider I/O.
- Capability impact reports route selection, guidance depth, host availability,
  provider availability, artifact verification, and outcome quality separately.

## More References

| Area | Read |
| --- | --- |
| Responsibility roles and profiles | [Roles](ROLES.md) |
| Safe orchestration patterns | [Orchestration Patterns](ORCHESTRATION_PATTERNS.md) |
| Shared state, locking, and upstream-native coordination for concurrent agents | [Multi-Agent Operations](MULTI_AGENT_OPERATIONS.md) |
| Chat cards and grounded wrapper examples | [Chat Wrapper Examples](CHAT_WRAPPER_EXAMPLES.md) |
| Harness and quality-gate contracts | [Harness Quality Contract](HARNESS_QUALITY.md) |
| Memory/context review and handoff packs | [Memory Context Review](MEMORY_CONTEXT.md) |
| Import, inspect, and compare host-collected web QA runs, including the native agent-browser collector boundary | [Web QA Observations](WEB-QA-OBSERVATIONS.md) |
| Record, approve, and replay offline browser workflow traces | [Browser Workflow Traces](BROWSER-WORKFLOW-TRACES.md) |
| Promote an approved browser trace or a reviewed skill draft into a project-local skill with exact-diff approval | [Skill Promotion](BROWSER-SKILL-PROMOTION.md) |
| Host-supplied session activity receipts for cross-workflow learning | [Session Activity Receipts](SESSION-ACTIVITY-RECEIPTS.md) |
| Separate what an operator reported from what one run was observed to complete | [Runtime Learning Recap](RUNTIME-LEARNING-RECAP.md) |
| Bind an image result to the route a producer attested, apart from the route requested | [Visual Generation Receipts](VISUAL-GENERATION-RECEIPTS.md) |
| Common oh-my capability axes and gaps | [Parity Matrix](PARITY.md) |
| Implemented application surfaces | [Application Cases](APPLICATION_CASES.md) |
| GitHub Pages source | [Website](../site/index.html) |

## Agent And Operator Contracts

These are control-plane contracts for wrappers, host integrators, connector
adapters, and operators. Normal chat users never need them; they are listed here
so that every published contract has a path from this map instead of being
findable only by knowing its filename.

| Contract | Read |
| --- | --- |
| Metadata-only workflow artifact CLI, and the four workflows it dispatches | [Workflow Artifacts](WORKFLOW-ARTIFACTS.md) |
| Host-supplied browser adapter and bounded browser leases | [Browser Adapter](BROWSER-ADAPTER.md) |
| Connector ingress for decision-gate answers | [Decision-Gate Connectors](DECISION-GATE-CONNECTORS.md) |
| Closed ingress for untrusted GitHub tracker evidence | [Tracker Content](TRACKER-CONTENT.md) |
| Write-ahead records for attempted external tool effects | [Egress Attempts](EGRESS-ATTEMPTS.md) |
| Opt-in multi-unit work campaigns for Agents | [Work Campaigns](WORK-CAMPAIGN.md) |
| Deterministic comparison of submitted cross-harness machine facts | [Cross-Harness Benchmark](CROSS_HARNESS_BENCHMARK.md) |
| What the vendors' own coding clients (Codex, Claude Code, Gemini CLI, Qwen Code, Kimi CLI, ZCode, DeepSeek Harness) say, and which of it OMH adopts | [Vendor Harness Review](VENDOR-HARNESS-REVIEW.md) |
| Freshness identity behind `omh goal checkpoint` and quality-evidence assessment | [Working-Tree Fingerprint](WORKING-TREE-FINGERPRINT.md) |
| Provider-neutral input fidelity and per-attempt sync receipts for an optional memory provider | [Memory Sync Fidelity](MEMORY-SYNC-FIDELITY.md) |
| Bounded retry/replan/stop/escalate decisions for an observed error | [Failure Mender](failure-mender.md) |
| What the OMH TUI and its gateway child send, answer, write, and may import | [OMH TUI Boundary](OMH-TUI-BOUNDARY.md) |
| What each Places screen shows, its status glyphs and its keys | [Places screen contract](places-screen-contract.md) |
| What the omher desktop app and its bridge send, write, and may import | [omher Boundary](OMHER-BOUNDARY.md) |
| Desktop UI design tokens, solid-matte surface rules, and brand marks for `apps/omher/` | [omher Design Contract](../apps/omher/DESIGN.md) |
| UI–bridge WebSocket protocol reference for `apps/omher/` | [omher API](omher/api.md) |
| How `apps/omher/` identifies Hermes vs external coding harnesses and marks | [omher Harness Identification](omher/harness-identification.md) |
| What the omh-mobile phone app runs on the computer over SSH: `omh mobile status` and `omh mobile session` (app-facing control plane), and pairing the phone with `omh mobile pair` | [omh-mobile](OMH-MOBILE.md) |
| Full text of every scoped exception to core OMH's no-network rule (summarized in `AGENTS.md`) | [Implementation Boundaries](IMPLEMENTATION-BOUNDARIES.md) |
| Long form of the engineering pitfalls `CLAUDE.md` lists one line each | [Engineering Pitfalls](ENGINEERING-PITFALLS.md) |
| Repo-wide CI invariants, bundle/SQLite/Desktop rules, and fast pre-push contract gate for multi-session agents | [Multi-Session Agent Contributor Invariants](AGENT-INVARIANTS.md) |
| What fix commits that replaced another pull request's recent lines taught, and which of it became a review rule | [Lessons from re-fixed commits](LESSONS.md) |

## Documentation Checks

When a public claim changes, check the README, site, capabilities, direction,
architecture, generated workflow reference, and agent contract together.

Run every `docs ... --check` gate in the Build & Test list of
[`CLAUDE.md`](../CLAUDE.md), plus `uv run python -m omh.cli harness validate`
and `git diff --check`; that list is the one maintained copy. For a page added,
moved, or deleted under `docs/`, the gate that matters first is
`uv run python -m omh.cli docs navigation --check`. The docs-content contract
tests run with:

```sh
PYTHONPATH=tests uv run python -m unittest tests/test_router_content.py -v
```

Three separate evidence classes answer three different questions, and a failure
in one is repaired differently from a failure in another:

| Question | Command | Repair |
| --- | --- | --- |
| Does a generated page still equal its producer? | `docs workflows`/`roles`/`capability-families`/`ulw-*` `--check` | Regenerate from the catalog |
| Does a reviewed sentence still match implementation? | [`docs claims --check`](DOCUMENTATION-CLAIMS.md) | Fix the prose or the code the claim names |
| Can a reader still reach every public page, and does every local link resolve? | `docs navigation --check` | Add the missing link, fix the target, or classify the page |

`docs navigation` starts from the roots declared in
`src/catalogs/documentation_navigation.py` and requires every top-level `docs/`
page to be either reachable from one of them or classified there with a reason
and an owner. A page that is neither fails the check, so an accidental orphan
cannot pass as an intentional one. It reads local files only: no network, no
subprocess, and no automatic edit to any documentation file. Reachability is
discoverability through declared links; it is not evidence that a page's content
is correct, current, or usable.
