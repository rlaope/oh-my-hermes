"""Reviewed portability policy for the Agent Skills projection.

Keys are installed display names; canonical names are accepted by the accessor.
Unlisted skills fail closed. Evidence below is from catalog definition fields,
not generated-file searches. Schemas in prose are output contracts, not RPC tools.
"""
from __future__ import annotations

from .catalog import installable_skill_definitions, omh_skill_display_name

PORTABILITY_PORTABLE = "portable"
PORTABILITY_REQUIRES_OMH_CLI = "requires-omh-cli"
PORTABILITY_HERMES_ONLY = "hermes-only"

_PORTABILITY: dict[str, str] = {
    # Exact local comparison uses OMH paper commands, with no evaluator runtime.
    'omh-repro-audit': PORTABILITY_REQUIRES_OMH_CLI,
    # Freeze, prepare and merge run through `omh research screening`.
    'omh-systematic-review': PORTABILITY_REQUIRES_OMH_CLI,
    # required_inputs require Hermes skill discovery; final_checklist owns wrapper routing.
    'omh-routing': PORTABILITY_HERMES_ONLY,
    # required_inputs use leading /omh wrapper intake and live full-catalog routing, not host skill nomination.
    'omh-meta-router': PORTABILITY_HERMES_ONLY,
    # Catalog reference/retired surface, not an installable workflow; no Agent Skills projection in v1.
    'ulw-ralph': PORTABILITY_HERMES_ONLY,
    # Catalog reference/retired surface, not an installable workflow; no Agent Skills projection in v1.
    'ulw-goal': PORTABILITY_HERMES_ONLY,
    # expected_outputs include loop_cycle/v2 and loop_status_card; commands.loop -> create_loop_cycle uses local files, no runtime; native goal controls excluded by override.
    'ulw-loop': PORTABILITY_REQUIRES_OMH_CLI,
    # Catalog reference/retired surface, not an installable workflow; no Agent Skills projection in v1.
    'ulw-process': PORTABILITY_HERMES_ONLY,
    # expected_outputs stage reviewed domain-intelligence candidates; optional source lookup itself is read-only.
    'ulw-context': PORTABILITY_REQUIRES_OMH_CLI,
    # required_inputs: initial request; expected_outputs: clarified brief; final_checklist requires evidence/approval, not a native runtime.
    'ulw-interview': PORTABILITY_PORTABLE,
    # required_inputs: reviewed context; expected_outputs: confirmed target statement: Learn X now so I can do/decide Y in context Z by T.; final_checklist requires evidence/approval, not a native runtime.
    'omh-jit-learn': PORTABILITY_PORTABLE,
    # Catalog reference/retired surface, not an installable workflow; no Agent Skills projection in v1.
    'ulw-team': PORTABILITY_HERMES_ONLY,
    # accepted plan and lane scopes are neutral; retained handoff-risk-scan/goal ledger commands require CLI, native RPC steps overridden.
    'ulw-work': PORTABILITY_REQUIRES_OMH_CLI,
    # why_this_exists and final_checklist require the explicit Hermes/external-owner lane boundary.
    'ulw-maestro': PORTABILITY_HERMES_ONLY,
    # required_inputs: research question; expected_outputs: source-backed synthesis; final_checklist requires evidence/approval, not a native runtime.
    'ulw-research': PORTABILITY_PORTABLE,
    # required_inputs: question; expected_outputs: cited answer; final_checklist requires evidence/approval, not a native runtime.
    'omh-web-research': PORTABILITY_PORTABLE,
    # why_this_exists is source-first product explanation; required_inputs select public/local scope.
    # expected_outputs are sourced answers and passive CLI/metadata facts; final_checklist and
    # handoff_policy route mutations elsewhere. No Hermes runtime is required; local CLI is.
    'omh-docs': PORTABILITY_REQUIRES_OMH_CLI,
    # required_inputs: source target or topic; expected_outputs: source_finder_plan/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-source-finder': PORTABILITY_PORTABLE,
    # required_inputs: business question; expected_outputs: evidence table; final_checklist requires evidence/approval, not a native runtime.
    'omh-research-brief': PORTABILITY_PORTABLE,
    # Inputs, method worksheets and evidence boundaries are host-neutral; no connector required.
    'omh-market-research': PORTABILITY_PORTABLE,
    # why_this_exists composes Hermes profiles, cron, knowledge storage, and delivery glue.
    'omh-research-department': PORTABILITY_HERMES_ONLY,
    # required_inputs: paper identity or attachment reference; expected_outputs: paper_learning_card/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-paper-learning': PORTABILITY_PORTABLE,
    # required_inputs: goal; expected_outputs: options; final_checklist requires evidence/approval, not a native runtime.
    'omh-decide': PORTABILITY_PORTABLE,
    # required_inputs: meeting goal; expected_outputs: agenda; final_checklist requires evidence/approval, not a native runtime.
    'omh-meeting-brief': PORTABILITY_PORTABLE,
    # required_inputs: feedback items or summary; expected_outputs: clusters; final_checklist requires evidence/approval, not a native runtime.
    'omh-feedback-triage': PORTABILITY_PORTABLE,
    # required_inputs: period; expected_outputs: finance_scope_source_record/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-finance-analysis': PORTABILITY_PORTABLE,
    # required_inputs: role or people-process outcome; expected_outputs: role/outcome and must-have versus trainable-criteria brief; final_checklist requires evidence/approval, not a native runtime.
    'omh-people-ops': PORTABILITY_PORTABLE,
    # required_inputs: jurisdiction; expected_outputs: legal_scope_authority_record/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-legal-compliance-review': PORTABILITY_PORTABLE,
    # required_inputs: support case; expected_outputs: customer-safe reply draft with stated facts, unknowns, and tone; final_checklist requires evidence/approval, not a native runtime.
    'omh-support-operations': PORTABILITY_PORTABLE,
    # required_inputs: learners; expected_outputs: curriculum_learner_outcome_brief/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-curriculum-design': PORTABILITY_PORTABLE,
    # required_inputs: locale; expected_outputs: locale/audience/context and source-version brief; final_checklist requires evidence/approval, not a native runtime.
    'omh-localization-review': PORTABILITY_PORTABLE,
    # required_inputs: account or segment; expected_outputs: sales_opportunity_evidence_record/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-sales-development': PORTABILITY_PORTABLE,
    # required_inputs: product evidence; expected_outputs: problem, user, evidence, metric, goal, and non-goal brief; final_checklist requires evidence/approval, not a native runtime.
    'omh-product-brief': PORTABILITY_PORTABLE,
    # required_inputs: status evidence; expected_outputs: status summary; final_checklist requires evidence/approval, not a native runtime.
    'omh-ops-review': PORTABILITY_PORTABLE,
    # required_inputs: cadence or meeting type; expected_outputs: operation artifact; final_checklist requires evidence/approval, not a native runtime.
    'omh-operating-rhythm': PORTABILITY_PORTABLE,
    # required_inputs: audience; expected_outputs: report package; final_checklist requires evidence/approval, not a native runtime.
    'omh-report-package': PORTABILITY_PORTABLE,
    # required_inputs: audience or recipient; expected_outputs: material_artifact/v1 plan; final_checklist requires evidence/approval, not a native runtime.
    'omh-materials-package': PORTABILITY_PORTABLE,
    # required_inputs: source/image; expected_outputs: visual_prompt_card/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-image-cards': PORTABILITY_PORTABLE,
    # required_inputs: mode: design, review, or improve; expected_outputs: apple_design_brief/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-apple-design': PORTABILITY_PORTABLE,
    # Catalog reference/retired surface, not an installable workflow; no Agent Skills projection in v1.
    'omh-design-orchestration': PORTABILITY_HERMES_ONLY,
    # Catalog reference/retired surface, not an installable workflow; no Agent Skills projection in v1.
    'omh-design-quality-gate': PORTABILITY_HERMES_ONLY,
    # Catalog reference/retired surface, not an installable workflow; no Agent Skills projection in v1.
    'omh-award-bar-score': PORTABILITY_HERMES_ONLY,
    # required_inputs are UI evidence; quality_bar requires offline omh design data before token selection.
    'omh-frontend': PORTABILITY_REQUIRES_OMH_CLI,
    # required_inputs: the target files or component, and the framework in use; expected_outputs: preview change plan with per-change line refs, before/after, safety reason, and category counts; final_checklist requires evidence/approval, not a native runtime.
    'omh-frontend-refactor': PORTABILITY_PORTABLE,
    # required_inputs: the service, endpoint, or data surface being changed; expected_outputs: backend_service_contract/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-backend': PORTABILITY_PORTABLE,
    # required_inputs: the crate, module, or function being changed; expected_outputs: rust_change_contract/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-rust': PORTABILITY_PORTABLE,
    # required_inputs: the binary, crash signature, or fault symptom; expected_outputs: native_fault_statement/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-native-debugging': PORTABILITY_PORTABLE,
    # required_inputs: the wrong behaviour, the command that shows it, captured traces; expected_outputs: reproduction_record/v1 through fix_handoff/v1; the executor runs every probe, so nothing here needs a Hermes runtime.
    'omh-app-debugging': PORTABILITY_PORTABLE,
    # required_inputs: the diff, the repo template and log, the commands that ran; expected_outputs: drafted text from an evidence ledger; reading a repo and drafting text needs no Hermes runtime.
    'omh-commit-pr-authoring': PORTABILITY_PORTABLE,
    # required_inputs: branches, upstreams, what is pushed; expected_outputs: pushed_state_inventory/v1 and git_repair_plan/v1; the user or executor runs every git command, so no Hermes runtime is needed.
    'omh-git-workflow': PORTABILITY_PORTABLE,
    # required_inputs: engine, version, table sizes, observed plans; expected_outputs: plans and a readiness verdict; OMH never connects to a database, so no Hermes runtime is needed.
    'omh-relational-db': PORTABILITY_PORTABLE,
    # required_inputs: the event kind, the advisory or credential facts, observed evidence; expected_outputs: an event record, a containment plan, and a closure verdict; OMH never scans or rotates, so no Hermes runtime is needed.
    'omh-security-event-response': PORTABILITY_PORTABLE,
    # required_inputs: instruction files, commands, generated files, pitfalls; expected_outputs: a verification record and a region update the executor writes, so no Hermes runtime is needed.
    'omh-agent-instructions': PORTABILITY_PORTABLE,
    # required_inputs: the tool, environments, saved plan output, health signals; expected_outputs: drift, blast radius, cost, staged apply, gates, rollback prepared for an operator, so no Hermes runtime is needed.
    'omh-iac-change': PORTABILITY_PORTABLE,
    # required_inputs: the pipeline, the affected window, the sink key, known readers; expected_outputs: lineage, impact, idempotency, replay plan and gates prepared for an operator, so no Hermes runtime is needed.
    'omh-data-pipelines': PORTABILITY_PORTABLE,
    # required_inputs: the failing task and held-out examples, what cheaper fixes scored, the data's shape, the base model; expected_outputs: a fine-tune decision, method, data plan, baseline comparison and promotion gate prepared for an operator, so no Hermes runtime is needed.
    'omh-model-finetuning': PORTABILITY_PORTABLE,
    'omh-model-compression': PORTABILITY_PORTABLE,
    # required_inputs: the model, its license, the person's contrast prompt sets and held-out task score; expected_outputs: a steering target, damage gate and trial pick scored by the offline toolkit, so no Hermes runtime is needed.
    'omh-heretic': PORTABILITY_PORTABLE,
    # required_inputs: platforms and build numbers, how signing is held, the shipped SDKs, the beta and its testers, observed crash figures; expected_outputs: signing, privacy, beta, rollout and hotfix plans prepared for an operator, so no Hermes runtime is needed.
    'omh-mobile-release': PORTABILITY_PORTABLE,
    # required_inputs: the control, its population, sampling guidance, materiality, observed evidence; expected_outputs: control, sample design, evidence requests, re-performance record and a criteria-derived grade prepared for an auditor, so no Hermes runtime is needed.
    'omh-internal-audit': PORTABILITY_PORTABLE,
    # required_inputs: the file about to leave, its destination and need, the header or schema, a local place for any pseudonym mapping; expected_outputs: a field inventory, minimization plan, residual scan, and metadata-only share record prepared for the operator, so no Hermes runtime is needed.
    'omh-data-share-review': PORTABILITY_PORTABLE,
    # required_inputs: the payee, the item, the quote, the cap, the refund terms; expected_outputs: a pre-spend card, a typed confirmation, an observed receipt and a metadata-only ledger; portable_overrides drop the Hermes- and OMH-only lines and keep native tools behind the presence rule, so no Hermes runtime is needed.
    'omh-spend-gate': PORTABILITY_PORTABLE,
    # required_inputs: changes, release mechanism, health signals, rollback mechanism; expected_outputs: a release plan with a rollback trigger and a readiness verdict; the host or CI executes, so no Hermes runtime is needed.
    'omh-release-cut': PORTABILITY_PORTABLE,
    # required_inputs: target app, page, route, component, or design system; expected_outputs: accessibility_audit_plan/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-accessibility-audit': PORTABILITY_PORTABLE,
    # expected_outputs are evidence gates; artifact_expectations import host receipts through omh web-qa observation.
    'omh-visual-qa': PORTABILITY_REQUIRES_OMH_CLI,
    # required_inputs: failing command, CI job, PR check, or tool name; expected_outputs: build_failure_triage_plan/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-build-failure-triage': PORTABILITY_PORTABLE,
    # required_inputs: workspace or repo root; expected_outputs: workspace_audit_plan/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-workspace-audit': PORTABILITY_PORTABLE,
    # required_inputs: product, service, release, or artifact scope; expected_outputs: production_audit_plan/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-production-audit': PORTABILITY_PORTABLE,
    # required_inputs: claim or change under verification; expected_outputs: verification_gate_plan/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-verification-gate': PORTABILITY_PORTABLE,
    # expected_outputs require paired_run_decision; safety_rules require signed Hermes-child dispatch receipts.
    'omh-agent-evaluation': PORTABILITY_HERMES_ONLY,
    # required_inputs: source corpus: skills, prompts, traces, reviews, failures, or docs; expected_outputs: rules_distillation_plan/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-rules-distill': PORTABILITY_PORTABLE,
    # required_inputs: repo root or supplied source context; expected_outputs: codebase_onboarding_plan/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-codebase-onboarding': PORTABILITY_PORTABLE,
    # expected_outputs require codegraph command plans and observed omh codegraph artifacts.
    'omh-codegraph-refresh': PORTABILITY_REQUIRES_OMH_CLI,
    # expected_outputs explicitly require omh codegraph uml source and render plan.
    'omh-codebase-uml': PORTABILITY_REQUIRES_OMH_CLI,
    # expected_outputs require context_budget_plan; CLI prepares local route-capacity metadata, no host hook is ported.
    'omh-context-budget-review': PORTABILITY_REQUIRES_OMH_CLI,
    # required_inputs: target workflow, code change, prompt, tool, dependency, or release surface; expected_outputs: security_safety_review_plan/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-security-safety-review': PORTABILITY_PORTABLE,
    # required_inputs: components, data flows, known trust boundaries, deployed controls, threat actors in scope; expected_outputs: application_threat_model/v1; the whole workflow is analysis over supplied architecture with no OMH CLI call and no Hermes-only tool.
    'omh-application-threat-model': PORTABILITY_PORTABLE,
    # expected_outputs require prepared_native_blueprint and hermes_recurring_intent lifecycle records.
    'omh-automation-blueprint': PORTABILITY_HERMES_ONLY,
    # required_inputs: what is broken now, blast radius, available responders, the recovery signal; expected_outputs: live_incident_record/v1; the workflow is judgement over supplied facts, and every external effect is already delegated to connector-operator.
    'omh-live-incident-response': PORTABILITY_PORTABLE,
    # required_inputs: service or incident scope; expected_outputs: reliability review; final_checklist requires evidence/approval, not a native runtime.
    'omh-reliability-review': PORTABILITY_PORTABLE,
    # required_inputs: product idea; expected_outputs: stage rail; final_checklist requires evidence/approval, not a native runtime.
    'omh-idea-to-deploy': PORTABILITY_PORTABLE,
    # required_inputs: the feature the model is supposed to perform; expected_outputs: rail decisions across provider boundary, structured output, prompt artifacts, retrieval grounding, evaluation; final_checklist requires evidence/approval, not a native runtime.
    'omh-llm-app-dev': PORTABILITY_PORTABLE,
    # required_inputs: operating signals; expected_outputs: priority frame; final_checklist requires evidence/approval, not a native runtime.
    'omh-cto-loop': PORTABILITY_PORTABLE,
    # required_inputs: release scope; expected_outputs: pre-deploy checklist; final_checklist requires evidence/approval, not a native runtime.
    'omh-deploy-and-monitor': PORTABILITY_PORTABLE,
    # required_inputs: changed behavior; expected_outputs: adversarial scenarios; final_checklist requires evidence/approval, not a native runtime.
    'ulw-qa': PORTABILITY_PORTABLE,
    # required_inputs: requirements; expected_outputs: plan; final_checklist requires evidence/approval, not a native runtime.
    'omh-plan': PORTABILITY_PORTABLE,
    # required_inputs: requirements; expected_outputs: reviewed plan; final_checklist requires evidence/approval, not a native runtime.
    'ulw-plan': PORTABILITY_PORTABLE,
    # required_inputs: the proposal, plan draft, or direction under review; expected_outputs: per-perspective independent findings; final_checklist requires evidence/approval, not a native runtime.
    'omh-adversarial-consensus': PORTABILITY_PORTABLE,
    # required_inputs: diff or files; expected_outputs: ranked findings per axis; final_checklist requires evidence/approval, not a native runtime.
    'omh-code-review': PORTABILITY_PORTABLE,
    # required_inputs: target smell, or a scoped file list when the user has not named one; expected_outputs: smell inventory naming each finding's category before any edit; final_checklist requires evidence/approval, not a native runtime.
    'omh-ai-slop-cleaner': PORTABILITY_PORTABLE,
    # required_inputs: the decided target shape (what moves where), or a pointer to the accepted plan that decided it; expected_outputs: reconnaissance: affected files, ownership boundaries, hidden coupling, blast radius; final_checklist requires evidence/approval, not a native runtime.
    'omh-refactor-plan': PORTABILITY_PORTABLE,
    # required_inputs: the repo root or the scoped path list the audit is confined to; expected_outputs: orientation summary: manifests read, churn ranking, largest files, test and CI entry points; final_checklist requires evidence/approval, not a native runtime.
    'omh-tech-debt-audit': PORTABILITY_PORTABLE,
    # Catalog reference/retired surface, not an installable workflow; no Agent Skills projection in v1.
    'omh-best-practice-research': PORTABILITY_HERMES_ONLY,
    # Catalog reference/retired surface, not an installable workflow; no Agent Skills projection in v1.
    'omh-autoresearch-goal': PORTABILITY_HERMES_ONLY,
    # Catalog reference/retired surface, not an installable workflow; no Agent Skills projection in v1.
    'omh-performance-goal': PORTABILITY_HERMES_ONLY,
    # required_inputs: the model id(s) and where the weights live (HF id, local path, gated or not); expected_outputs: engine and quantization verdict from the decision tables, with the rejected options named; final_checklist requires evidence/approval, not a native runtime.
    'omh-inference-serving': PORTABILITY_PORTABLE,
    # required_inputs require router recognition; quality_bar mutates Hermes/Maestro model routing.
    'omh-model-optimization': PORTABILITY_HERMES_ONLY,
    # required_inputs: symptom or suspected slow surface; expected_outputs: baseline record; final_checklist requires evidence/approval, not a native runtime.
    'ulw-perf': PORTABILITY_PORTABLE,
    # required_inputs: audience scale (personal, small group, team, or organization); expected_outputs: wiki_blueprint/v1 with organization model, rationale, breaking conditions, and one alternative; final_checklist requires evidence/approval, not a native runtime.
    'omh-wiki': PORTABILITY_PORTABLE,
    # required_inputs: question; expected_outputs: advisor summary; final_checklist requires evidence/approval, not a native runtime.
    'omh-ask': PORTABILITY_PORTABLE,
    # required_inputs name active workflow state; expected_outputs clear local OMH state, not a host process.
    'omh-cancel': PORTABILITY_REQUIRES_OMH_CLI,
    # expected_outputs mutate the managed Hermes skill inventory; final_checklist inspects managed config paths.
    'omh-skill': PORTABILITY_HERMES_ONLY,
    # required_inputs require Hermes home; final_checklist verifies plugin and Hermes registration.
    'omh-doctor': PORTABILITY_HERMES_ONLY,
    # expected_outputs remove/retain managed Hermes skills and reverse capability policy.
    'omh-capability-toggle': PORTABILITY_HERMES_ONLY,
    # required_inputs: a wish and a shell where omher runs; expected_outputs come from the omher app's own `omher theme`, not the omh CLI or a Hermes runtime.
    'omh-terminal-theme': PORTABILITY_PORTABLE,
    # required_inputs: the pasted app key; expected_outputs come from `omh mobile pair --allow-interactive --json` (omh_mobile_pair/v1), a local CLI any coding agent on the computer can run.
    'omh-mobile-pair': PORTABILITY_REQUIRES_OMH_CLI,
    # required_inputs are local coding artifacts; expected_outputs read per-unit runtime/model and observed accounting.
    'omh-running-work-board': PORTABILITY_REQUIRES_OMH_CLI,
    # expected_outputs configure native role aliases/providers or Maestro recommendations.
    'omh-model-setup': PORTABILITY_HERMES_ONLY,
    # required_inputs require installed Hermes version and native parallel-tool capability.
    'omh-parallel-tools': PORTABILITY_HERMES_ONLY,
    # required_inputs read the Hermes `web` config and backend picker; expected_outputs edit Hermes env and `web` keys.
    'omh-websearch-setup': PORTABILITY_HERMES_ONLY,
    # expected_outputs include MCP configuration writes under the Hermes setup harness.
    'omh-morning-brief': PORTABILITY_HERMES_ONLY,
    # Catalog reference/retired surface, not an installable workflow; no Agent Skills projection in v1.
    'omh-quality-evidence-loop': PORTABILITY_HERMES_ONLY,
    # required_inputs require Hermes home or an active Buzz conversation; transport ownership is Hermes.
    'omh-buzz': PORTABILITY_HERMES_ONLY,
    # required_inputs: public report or summary; expected_outputs: github_issue_intake/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-github-issue-intake': PORTABILITY_PORTABLE,
    # required_inputs: decision question; expected_outputs: decision_prototype/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-decision-prototype': PORTABILITY_PORTABLE,
    # The run is kept by the `omh_dag` Hermes plugin tool and its nodes are Hermes `delegate_task` children.
    'dag-ulw': PORTABILITY_HERMES_ONLY,
    # required_inputs: lifecycle objective and stage; expected_outputs: lifecycle_growth_brief/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-lifecycle-growth': PORTABILITY_PORTABLE,
    # required_inputs: problem hypothesis; expected_outputs: discovery_decision_frame/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-product-discovery-validation': PORTABILITY_PORTABLE,
    # required_inputs: pipeline snapshot; expected_outputs: sales_pipeline_scope/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-sales-pipeline-review': PORTABILITY_PORTABLE,
    # Host-neutral production method; tools are selected and observed, never required OMH RPCs.
    'omh-show-reel': PORTABILITY_PORTABLE,
    # Optional standalone science helpers; materialization never executes them.
    'omh-geospatial-analysis': PORTABILITY_PORTABLE,
    'omh-biomedical-evidence': PORTABILITY_PORTABLE,
    'omh-molecular-docking': PORTABILITY_PORTABLE,
    # Optional standalone Pillow frame helper; materialization never executes it.
    'omh-sprite-forge': PORTABILITY_PORTABLE,
    # Offline stdlib state helper; research and drafting belong to the host.
    'omh-ai-job-search': PORTABILITY_PORTABLE,
    # required_inputs: user request; expected_outputs: github-event-ops/v1 card or guidance; final_checklist requires evidence/approval, not a native runtime.
    'omh-github-event-ops': PORTABILITY_PORTABLE,
    # quality_bar reads the item through Hermes MCP catalog servers and bundled skills; its recipes are Hermes-only references.
    'omh-app-work-intake': PORTABILITY_HERMES_ONLY,
    # expected_outputs require omh_agent_board RPC; final_checklist invokes Hermes native_action.
    'omh-agent-board': PORTABILITY_HERMES_ONLY,
    # expected_outputs are review-first local memory candidates; native-memory guidance is excluded by override.
    'omh-memory-new': PORTABILITY_REQUIRES_OMH_CLI,
    # use_when reviews Hermes USER.md/MEMORY.md; expected_outputs are native write guidance.
    'omh-memory-sync': PORTABILITY_HERMES_ONLY,
    # final_checklist binds platform/thread delivery and wrapper actions, not a host-neutral workflow.
    'omh-gateway-intent-card': PORTABILITY_HERMES_ONLY,
    # final_checklist requires hermes_coding_harness lane evidence; readiness is Maestro/harness routing.
    'omh-executor-runtime-readiness': PORTABILITY_HERMES_ONLY,
    # required_inputs: user request; expected_outputs: deliverable-package/v1 card or guidance; final_checklist requires evidence/approval, not a native runtime.
    'omh-deliverable-package': PORTABILITY_PORTABLE,
    # required_inputs: user request; expected_outputs: voice-operator/v1 card or guidance; final_checklist requires evidence/approval, not a native runtime.
    'omh-voice-input': PORTABILITY_PORTABLE,
    # final_checklist requires omh_browser admission and native browser blocking; host plugin boundary.
    'omh-browser': PORTABILITY_HERMES_ONLY,
    # required_inputs: user request; expected_outputs: workspace_file_task_card/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-files': PORTABILITY_PORTABLE,
    # required_inputs: user request; expected_outputs: command_task_card/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-terminal': PORTABILITY_PORTABLE,
    # required_inputs: user request; expected_outputs: connector_task_card/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-apps': PORTABILITY_PORTABLE,
    # required_inputs: user request; expected_outputs: live_info_task_card/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-live-info': PORTABILITY_PORTABLE,
    # required_inputs: user request; expected_outputs: external_connector_readiness_card/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-external-connector-readiness': PORTABILITY_PORTABLE,
    # use_when and artifact_expectations target Hermes slash-command registration and collisions.
    'omh-prompt-import-readiness': PORTABILITY_HERMES_ONLY,
    # required_inputs: user request; expected_outputs: physical_device_readiness_card/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-physical-device-readiness': PORTABILITY_PORTABLE,
    # required_inputs: user request; expected_outputs: content_task_card/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-content-operator': PORTABILITY_PORTABLE,
    # required_inputs: user request; expected_outputs: media_input_task_card/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-media-input': PORTABILITY_PORTABLE,
    # required_inputs: user request; expected_outputs: data_analysis_task_card/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-data-analysis': PORTABILITY_PORTABLE,
    # required_inputs: user request; expected_outputs: toolbelt-readiness/v1 card or guidance; final_checklist requires evidence/approval, not a native runtime.
    'omh-toolbelt-readiness': PORTABILITY_PORTABLE,
    # required_inputs: user request; expected_outputs: harness_session_inventory/v1 card or guidance; final_checklist requires evidence/approval, not a native runtime.
    'omh-harness-session-inventory': PORTABILITY_PORTABLE,
    # required_inputs: user request; expected_outputs: ops-observability-card/v1 card or guidance; final_checklist requires evidence/approval, not a native runtime.
    'omh-ops-observability-card': PORTABILITY_PORTABLE,
    # expected_outputs read hermes_achievements_observation from native plugin artifacts.
    'omh-achievements': PORTABILITY_HERMES_ONLY,
    # required_inputs: user request; expected_outputs: agent-ops-review/v1 card or guidance; final_checklist requires evidence/approval, not a native runtime.
    'omh-agent-ops-review': PORTABILITY_PORTABLE,
    # required_inputs: user request; expected_outputs: agent_debug_report/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-agent-debug': PORTABILITY_PORTABLE,
    # required_inputs: user request; expected_outputs: failure_signal_audit_plan/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-failure-signal-audit': PORTABILITY_PORTABLE,
    # required_inputs: user request; expected_outputs: instinct_ledger_plan/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-instinct-ledger': PORTABILITY_PORTABLE,
    # required_inputs: user request; expected_outputs: skill_scout_query/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-skill-scout': PORTABILITY_PORTABLE,
    # expected_outputs inspect catalog/generated/reference/harness status via local OMH catalog, not host loading.
    'omh-skill-health': PORTABILITY_REQUIRES_OMH_CLI,
    # opening_steps run `omh skill-eval`, the offline host-fit checker; the reference is plain method text.
    'omh-skill-eval': PORTABILITY_REQUIRES_OMH_CLI,
    # quality_bar writes the bot's own SOUL.md and creates Hermes cron jobs paused with `cronjob_manage`.
    'omh-bot-template': PORTABILITY_HERMES_ONLY,
    # artifact_expectations require browser promotion approval and native managed-skill visibility.
    'omh-workflow-learning': PORTABILITY_HERMES_ONLY,
    # expected_outputs query reviewed rejected-decision records; final_checklist excludes expired candidates.
    'omh-decision-recall': PORTABILITY_REQUIRES_OMH_CLI,
    # expected_outputs read run_efficiency_report from local run context and supplied observations.
    'omh-run-efficiency': PORTABILITY_REQUIRES_OMH_CLI,
    # required_inputs: user request; expected_outputs: provider_profile_posture/v1; final_checklist requires evidence/approval, not a native runtime.
    'omh-provider-profile-posture': PORTABILITY_PORTABLE,
}


def skill_portability(name: str) -> str:
    """Return the reviewed class, failing closed for unknown names."""
    key = name if name in _PORTABILITY else omh_skill_display_name(name)
    return _PORTABILITY.get(key, PORTABILITY_HERMES_ONLY)


def portable_skill_names() -> tuple[str, ...]:
    """Installed display names in catalog order, not alphabetical order."""
    return tuple(
        omh_skill_display_name(definition.name)
        for definition in installable_skill_definitions()
        if skill_portability(definition.name) != PORTABILITY_HERMES_ONLY
    )


# Reviewed domain procedures and methods. Omitted: router/wrapper/backend rails,
# native campaign/TDD RPC guidance, route-capacity host injection, ecosystem
# installation recipes, and progressive full-contracts (inlined for this target).
PORTABLE_REFERENCE_PATHS = frozenset({
    'accessibility-audit/references/design-study.md',
    'accessibility-audit/references/interaction-engineering.md',
    'ai-slop-cleaner/references/design-study.md',
    'apple-design/references/design-study.md',
    'apple-design/references/interaction-engineering.md',
    'codebase-uml/references/design-study.md',
    'content-operator/references/design-study.md',
    'curriculum-design/references/design-study.md',
    'data-analysis/references/design-study.md',
    'decision-prototype/references/design-study.md',
    'decision-prototype/references/interaction-engineering.md',
    'deliverable-package/references/design-study.md',
    'frontend/references/design-study.md',
    'frontend/references/interaction-engineering.md',
    'frontend-refactor/references/design-study.md',
    'frontend-refactor/references/interaction-engineering.md',
    'geospatial-analysis/references/design-study.md',
    'idea-to-deploy/references/design-study.md',
    'img-summary/references/design-study.md',
    'img-summary/references/image-loop.md',
    'lifecycle-growth/references/design-study.md',
    'localization-review/references/design-study.md',
    'loop/references/design-study.md',
    'materials-package/references/design-study.md',
    'media-input-operator/references/design-study.md',
    'report-package/references/design-study.md',
    'research/references/design-study.md',
    'show-reel/references/design-study.md',
    'skill-eval/references/design-study.md',
    'source-finder/references/design-study.md',
    'sprite-forge/references/design-study.md',
    'terminal-theme/references/design-study.md',
    'ultraqa/references/design-study.md',
    'ultraqa/references/interaction-engineering.md',
    'verification-gate/references/design-study.md',
    'visual-qa/references/design-study.md',
    'visual-qa/references/interaction-engineering.md',
    'web-research/references/design-study.md',
    'ai-job-search/references/procedure.md',
    'ai-job-search/references/profile-and-discovery.md',
    'ai-job-search/references/fit-and-drafting.md',
    'ai-job-search/references/interview-and-outcomes.md',
    'ai-job-search/references/execution-and-qa.md',
    'web-research/references/search-method.md',
    'source-finder/references/search-method.md',
    'research/references/search-method.md',
    'web-research/references/search-fields.md',
    'source-finder/references/search-fields.md',
    'research/references/search-fields.md',
    'web-research/references/search-examples.md',
    'source-finder/references/search-examples.md',
    'source-finder/references/literature-retrieval.md',
    'research/references/search-examples.md',
    'market-research/references/procedure.md',
    'market-research/references/market-sizing.md',
    'market-research/references/customer-evidence.md',
    'market-research/references/competitive-pricing.md',
    'market-research/references/findings-template.md',
    'wiki/references/wiki-blueprint.md',
    'wiki/references/wiki-patterns.md',
    'wiki/references/wiki-operations.md',
    'code-review/references/review-dispatch.md',
    'code-review/references/review-response.md',
    'code-review/references/smell-baseline.md',
    'code-review/references/finding-validation.md',
    'code-review/references/architecture-delta.md',
    'code-review/references/risk-selection.md',
    'context/references/project-terms.md',
    'context/references/decision-frontier.md',
    'context-budget-review/references/cache-placement.md',
    'loop/references/goal-constraint-discipline.md',
    'loop/references/measured-loop-discipline.md',
    'loop/references/loop-design-review.md',
    'loop/references/experiment-tree.md',
    'adversarial-consensus/references/consensus-protocol.md',
    'ultrawork/references/dependency-topology.md',
    'idea-to-deploy/references/project-bootstrap.md',
    'llm-app-dev/references/build-rails.md',
    'llm-app-dev/references/eval-harness.md',
    'llm-app-dev/references/public-board.md',
    'llm-app-dev/references/stateful-contracts.md',
    'finance-analysis/references/procedure.md',
    'legal-compliance-review/references/procedure.md',
    'legal-compliance-review/references/negotiation-preparation.md',
    'curriculum-design/references/procedure.md',
    'sales-development/references/procedure.md',
    'decision-prototype/references/procedure.md',
    'lifecycle-growth/references/procedure.md',
    'product-discovery-validation/references/procedure.md',
    'sales-pipeline-review/references/procedure.md',
    'show-reel/references/procedure.md',
    'terminal-theme/references/theme-file.md',
    'geospatial-analysis/references/full-contract.md',
    'geospatial-analysis/references/procedure.md',
    'geospatial-analysis/references/execution-and-qa.md',
    'sprite-forge/references/full-contract.md',
    'sprite-forge/references/procedure.md',
    'sprite-forge/references/execution-and-qa.md',
    'sprite-forge/references/character-art-direction.md',
    'biomedical-evidence/references/full-contract.md',
    'biomedical-evidence/references/procedure.md',
    'biomedical-evidence/references/execution-and-qa.md',
    'heretic/references/uncensor-runbook.md',
    'molecular-docking/references/full-contract.md',
    'molecular-docking/references/procedure.md',
    'molecular-docking/references/execution-and-qa.md',
    'show-reel/references/film-loop.md',
    'show-reel/references/generated-clips.md',
    'show-reel/references/brief-and-locales.md',
    'show-reel/references/storyboard-and-evidence.md',
    'show-reel/references/renderer-adapter.md',
    'show-reel/references/assets-and-rights.md',
    'show-reel/references/render-qa-delivery.md',
    'show-reel/references/source-package.md',
    'show-reel/references/motion-techniques.md',
    'show-reel/references/audio-production.md',
    'show-reel/references/art-direction.md',
    'show-reel/references/game-capture.md',
    'show-reel/references/kinetic-type.md',
    'show-reel/references/launch-film.md',
    'show-reel/references/cut-sheet.md',
    'show-reel/references/genres.md',
    'show-reel/references/craft-workflow.md',
    'show-reel/references/craft-brief.md',
    'show-reel/references/craft-story.md',
    'show-reel/references/craft-audio.md',
    'show-reel/references/craft-images.md',
    'show-reel/references/craft-design.md',
    'show-reel/references/craft-engine.md',
    'show-reel/references/craft-techniques.md',
    'show-reel/references/craft-techniques-2.md',
    'show-reel/references/craft-qa.md',
    'research/references/briefing-format.md',
    'research/references/evidence-records.md',
    'frontend/references/design-system-contract.md',
    'frontend/references/taste-foundations.md',
    'frontend/references/reference-token-extraction.md',
    'frontend/references/tui-craft.md',
    'frontend/references/screenshot-loop.md',
    'frontend/references/web-vitals-budgets.md',
    'frontend/references/scroll-motion-libraries.md',
    'frontend/references/component-registry-adoption.md',
    'frontend/references/chart-styling.md',
    'frontend/references/forms-and-input.md',
    'frontend/references/mobile-density-gate.md',
    'frontend/references/editorial-layout.md',
    'frontend/references/rendered-scene-craft.md',
    'visual-qa/references/design-critique-rubric.md',
    'visual-qa/references/visual-verdict-contract.md',
    'visual-qa/references/motion-continuity.md',
    'visual-qa/references/playable-check.md',
    'apple-design/references/platform-foundations.md',
    'apple-design/references/materials-and-accessibility.md',
    'apple-design/references/product-visual-production.md',
    'apple-design/references/web-production-libraries.md',
    'apple-design/references/review-playbook.md',
    'visual-qa/references/award-judging-model.md',
    'agent-ops-review/references/instrumentation-ladder.md',
    'inference-serving/references/serving-runbooks.md',
    'inference-serving/references/serving-bench.md',
    'tech-debt-audit/references/debt-dimensions.md',
    'tech-debt-audit/references/architecture-deepening.md',
    'accessibility-audit/references/a11y-rules.md',
    'strategy-brief/references/decision-records.md',
    'strategy-brief/references/capacity-planning.md',
    'refactor-plan/references/refactor-phases.md',
    'refactor-plan/references/dependency-upgrade.md',
    'refactor-plan/references/interface-shaping.md',
    'frontend-refactor/references/refactor-passes.md',
    'frontend-refactor/references/state-discipline.md',
    'ai-slop-cleaner/references/cleanup-passes.md',
    'ai-slop-cleaner/references/ui-review-checklist.md',
    'backend/references/service-contract.md',
    'backend/references/schema-migration.md',
    'backend/references/consumer-impact.md',
    'backend/references/contract-tests.md',
    'backend/references/inbound-and-async.md',
    'rust/references/rust-discipline.md',
    'rust/references/ub-escalation.md',
    'native-debugging/references/native-debug-loop.md',
    'app-debugging/references/hypothesis-and-race-method.md',
    'commit-pr-authoring/references/commit-and-pr-conventions.md',
    'git-workflow/references/git-repair-method.md',
    'relational-db/references/engine-lock-tables.md',
    'security-event-response/references/event-containment-order.md',
    'agent-instructions/references/instruction-file-method.md',
    'iac-change/references/iac-change-method.md',
    'data-pipelines/references/pipeline-method.md',
    'model-finetuning/references/finetuning-method.md',
    'model-compression/references/compression-method.md',
    'skill-eval/references/with-without-eval.md',
    'mobile-release/references/mobile-release-method.md',
    'internal-audit/references/control-audit-method.md',
    'data-share-review/references/data-share-method.md',
    'spend-gate/references/spend-rails.md',
    'release-cut/references/release-and-rollback-method.md',
    'instinct-ledger/references/refixed-commits.md',
    'application-threat-model/references/threat-model-method.md',
    'live-incident-response/references/incident-command-method.md',
    'external-connector-readiness/references/memory-provider-trial.md',
    'verification-gate/references/generated-artifact-provenance.md',
    # Shared host-neutral adaptation procedure, loaded only for capability ports.
    'verification-gate/references/adaptation-quality.md',
    # Shared test-authoring contract, loaded from backend, frontend and
    # app-debugging bodies and from backend's contract-tests reference.
    'verification-gate/references/test-authoring.md',
    'security-safety-review/references/credential-rotation.md',
    # Issue #1714. Each of these is named by a body pointer that projects into
    # this target, so omitting it would ship a pointer at a file the portable
    # pack does not carry. All five are host-neutral prose procedure: no OMH
    # CLI command, no Hermes-only surface, nothing that reads local state.
    # `ultrawork/references/file-ownership-manifest.md` is deliberately absent
    # -- the ulw-work override drops the quality_bar line that names it, so
    # carrying the file here would add an unreferenced document.
    # `todo-checklist` is not a portable skill at all, so its sibling
    # reference has no projection to dangle in.
    'verification-gate/references/requirement-coverage-map.md',
    'deep-interview/references/ambiguity-taxonomy.md',
    'code-review/references/review-lenses.md',
    'ai-slop-cleaner/references/prose-lexicon.md',
    'plan/references/project-constitution.md',
    # Named by a decision-prototype quality_bar pointer that projects into this
    # target; host-neutral prose with no OMH command or Hermes-only surface.
    'decision-prototype/references/artifact-shapes.md',
})


# Reviewed companion paths, independent of Markdown references and Hermes runtime.
PORTABLE_SUPPORT_PATHS = frozenset({
    'verification-gate/toolkit/README.md',
    'verification-gate/toolkit/scripts/witness.py',
    'ai-job-search/toolkit/README.md',
    'ai-job-search/toolkit/scripts/job_state.py',
    'ai-job-search/toolkit/examples/synthetic-captures.json',
    'ai-job-search/toolkit/LICENSE.upstream',
    'ai-job-search/toolkit/upstream-manifest.json',
    'geospatial-analysis/toolkit/README.md',
    'geospatial-analysis/toolkit/LICENSE.upstream',
    'geospatial-analysis/toolkit/scripts/analyze.py',
    'geospatial-analysis/toolkit/examples/input.json',
    'geospatial-analysis/toolkit/examples/overlay.json',
    'geospatial-analysis/toolkit/upstream-manifest.json',
    'sprite-forge/toolkit/README.md',
    'sprite-forge/toolkit/LICENSE.upstream',
    'sprite-forge/toolkit/scripts/forge.py',
    'sprite-forge/toolkit/examples/layout.json',
    'sprite-forge/toolkit/upstream-manifest.json',
    'frontend/toolkit/README.md',
    'frontend/toolkit/LICENSE.upstream',
    'frontend/toolkit/scripts/phone_check.py',
    'frontend/toolkit/scripts/page_common.py',
    'frontend/toolkit/scripts/page_check.py',
    'frontend/toolkit/scripts/page_compare.py',
    'frontend/toolkit/scripts/page_extract.py',
    'frontend/toolkit/examples/phone-clean.html',
    'frontend/toolkit/examples/phone-overflow.html',
    'frontend/toolkit/examples/page-clean.html',
    'frontend/toolkit/examples/page-defects.html',
    'frontend/toolkit/examples/replay-map.json',
    'frontend/toolkit/upstream-manifest.json',
    'biomedical-evidence/toolkit/README.md',
    'biomedical-evidence/toolkit/scripts/reconcile.py',
    'biomedical-evidence/toolkit/upstream-manifest.json',
    'molecular-docking/toolkit/README.md',
    'molecular-docking/toolkit/NOTICE.md',
    'molecular-docking/toolkit/scripts/dock.py',
    'molecular-docking/toolkit/examples/settings.json',
    'molecular-docking/toolkit/upstream-manifest.json',
    'show-reel/toolkit/README.md',
    'show-reel/toolkit/REFERENCE.md',
    'show-reel/toolkit/LICENSE.upstream',
    'show-reel/toolkit/upstream-manifest.json',
    'show-reel/toolkit/assets/engine/engine.js',
    'show-reel/toolkit/assets/engine/fx.js',
    'show-reel/toolkit/assets/engine/scenes.js',
    'show-reel/toolkit/assets/engine/index.html',
    'show-reel/toolkit/scripts/new_project.py',
    'show-reel/toolkit/scripts/render.mjs',
    'show-reel/toolkit/scripts/font-coverage.mjs',
    'show-reel/toolkit/scripts/timeline.py',
    'show-reel/toolkit/scripts/mix.py',
    'show-reel/toolkit/scripts/motion_check.py',
    'show-reel/toolkit/scripts/qa_check.py',
    'show-reel/toolkit/scripts/film_measure.py',
    'show-reel/toolkit/scripts/sound_cues.py',
    'show-reel/toolkit/scripts/contact_sheet.py',
    'show-reel/toolkit/scripts/finish.py',
    'show-reel/toolkit/scripts/preflight.py',
    'show-reel/toolkit/scripts/prep_images.py',
    'show-reel/toolkit/scripts/music_tools.py',
    'show-reel/toolkit/scripts/tools/cutout.swift',
    'show-reel/toolkit/scripts/eleven.py',
    'show-reel/toolkit/scripts/narrate.py',
    'show-reel/toolkit/examples/timing.json',
    'show-reel/toolkit/examples/README.md',
    'data-share-review/toolkit/README.md',
    'data-share-review/toolkit/scripts/residual_scan.py',
    'commit-pr-authoring/toolkit/README.md',
    'commit-pr-authoring/toolkit/scripts/merge_danger_scan.py',
    'inference-serving/toolkit/README.md',
    'inference-serving/toolkit/scripts/vram_kv_calc.py',
    'heretic/toolkit/README.md',
    'heretic/toolkit/scripts/ablation_config.py',
    'heretic/toolkit/scripts/marker_rate.py',
    'heretic/toolkit/scripts/pareto_pick.py',
})


# Reviewed portable wording for a shipped reference that names a skill only
# the Hermes projection ships: path -> (Hermes text, portable text) pairs.
# `portable_reference_templates` swaps each Hermes text, which must occur in
# the reference exactly once, so an edit that moves it fails the render
# instead of shipping the old pointer.
PORTABLE_REFERENCE_REWRITES: dict[str, tuple[tuple[str, str], ...]] = {
    # The Figma frame section names Hermes' MCP catalog entry; other hosts bring their own Figma server.
    'frontend/references/reference-token-extraction.md': (
        (
            "in the lane that\nhas it, on Hermes the `figma` catalog entry (`hermes mcp install figma`, then\n`hermes mcp login figma`); when",
            "in the lane that\nhas it; when",
        ),
    ),
    'ultrawork/references/dependency-topology.md': (
        (
            "When the accepted plan's tasks form an ordered graph with a separate verification task and the user did not name this skill themselves, and `omh_dag` is in your tool list, recommend `dag-ulw` with a one-line reason (it validates the graph, settles each node from its handoff, and reports a verdict) rather than running the order here. Stay here for live coordinated lanes, a durable ledger, or a single owner.\n\n",
            "",
        ),
    ),
    'research/references/briefing-format.md': (
        (
            "Render with `omh hermes briefing --input <payload.json> [--markdown out.md] [--page out.html]`, which validates the payload, prints the first five errors it finds, and writes the markdown, the print-ready page, or both. `title` and `question` are both required (both renderers print `title`), `claim_boundary` must be the exact sentence below, `export` must map each format to `prepared`, `handoff_prepared` or `rendered_observed`, each section needs a lowercase `role` from the closed list, a `title` and at least one paragraph, and `figures`, `sources`, `role_labels` and `captions` are optional (`role_labels` and `captions` are required for a non-English `language`). The smallest payload that renders:\n\n```json\n{\n  \"schema_version\": \"research_briefing/v1\",\n  \"audience\": \"human_briefing\",\n  \"output_formats\": [\n    \"markdown\"\n  ],\n  \"language\": \"en\",\n  \"title\": \"Cache eviction options\",\n  \"question\": \"Which cache fits?\",\n  \"as_of\": \"2026-11-07\",\n  \"sections\": [\n    {\n      \"role\": \"concept\",\n      \"title\": \"Cache eviction\",\n      \"paragraphs\": [\n        \"Eviction removes the least recently used entry first.\"\n      ]\n    }\n  ],\n  \"export\": {\n    \"markdown\": \"prepared\"\n  },\n  \"claim_boundary\": \"A research briefing is prepared decision context. It is not execution, review, CI, merge-readiness, or merge evidence, and a rendered page is not a rendered PDF without observed file evidence.\"\n}\n```\n\n",
            "",
        ),
    ),
    'context/references/project-terms.md': (
        (
            "Once per project, `omh memory project-identity init` names the scope; without it the next command stops with `scope_unresolved`. Preview with `omh --scope project memory domain-capture --from-file PROJECT_TERMS.md` (read-only, `prepared_not_observed`). After the user confirms, add `--stage` to write pending candidates. Review and approval stay with `omh --scope project memory domain-review` and `domain-approve`, which this workflow never runs; without `--scope project` they look in another scope and find nothing. When no shell tool is available, show the projection in prose and stop.",
            "Show the machine-only projection in prose and stop for the user's confirmation. Staging, review and approval belong to the host's own terminology tooling, which this workflow never runs.",
        ),
    ),
    'adversarial-consensus/references/consensus-protocol.md': (
        (
            "When `delegate_task` is in your tool list, run each seat as its own child so the contexts really are separate; otherwise run the seats in sequence and mark the caveat below.",
            "When the host can run a seat as a separate subagent or task, do so, so the contexts really are separate; otherwise run the seats in sequence and mark the caveat below.",
        ),
    ),
    'wiki/references/wiki-blueprint.md': (
        (
            "Route existing `USER.md`/`MEMORY.md` cleanup to `omh-memory-sync`, new durable project facts to `omh-memory-new`,",
            "Keep existing `USER.md`/`MEMORY.md` cleanup out of the wiki; route new durable project facts to `omh-memory-new`,",
        ),
    ),
    # `ulw-work` ships portably, but its TDD reference ships only in the Hermes projection.
    'verification-gate/references/test-authoring.md': (
        (
            "A tests-first lane also follows `ulw-work`'s `references/tdd-red-green.md`, which adds the red-before-green order and the red-commit checkpoint on top of this page.",
            "A tests-first lane run through `ulw-work` also runs each new test red before any implementation line, on top of this page.",
        ),
    ),
    # `skill_view` is Hermes' loader; the portable pack reads the file by path.
    'backend/references/contract-tests.md': (
        (
            "load `skill_view(name='omh-verification-gate', file_path='references/test-authoring.md')`",
            "read `../../omh-verification-gate/references/test-authoring.md`",
        ),
    ),
}
