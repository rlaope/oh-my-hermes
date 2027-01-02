---
name: "omh-model-setup"
description: "[omh] Model and provider configuration changes: diagnose role-slot model configuration, guide provider connection, and apply changes only after diff approval. Use when the user says: model-setup, hermes model setup, set up my models, set up my model, configure my models, configure model provider, connect my model provider, set up model role slots."
license: MIT
author: "oh-my-hermes maintainers"
metadata:
  hermes:
    tags: [workflow, oh-my-hermes, hermes-setup]
    category: hermes-setup
    phase: setup
    role: guide
    quality_tier: hermes-setup-gated
    fallback_for_tools: [skill_view]
---

# Model Setup

Required: metadata-only discovery report and its source/candidate states, user confirmation of which discovered models and providers are currently active, target Hermes model alias (`main` or a user-named alias), semantic category, X-platform domain, or external coding owner, optional user-edited recommendation overrides. Output: source-labeled candidate inventory separating historical observation from confirmed-active models, editable editorial recommendation chains resolved only against confirmed-active compatible candidates, Hermes-native alias/provider preview or a separate Maestro ordered external-handoff recommendation, verification checklist or an incomplete non-blocking setup advisory with exact next actions.

## Why This Exists

`model-setup` exists to turn local model history into a safe, user-confirmed activation flow: Hermes retains native aliases and providers, Maestro remains an external-handoff coordinator, and editable recommendations can fall through missing preferred models without turning metadata into availability or execution claims.

Contract: `references/full-contract.md` (examples, sibling boundaries, full artifact details).

## Workflow Lane

- Current lane: **Automation and status** - schedules, status, health, and ops review.
- If intent belongs to another lane, hand back to `omh-routing` or name the adjacent workflow.
- Shared product, routing, compatibility, and evidence rules: `skill_view(name='omh-routing', file_path='references/skill-common-rail.md')`.

## When to Use

Use when the user wants Hermes to inspect metadata-only model history, confirm active models, configure Hermes-native role aliases or providers, review editable recommendations for an external coding handoff, or switch a session model through the prerequisite-check, diagnose, guide, diff-approved apply, and verify contract.

    Strong routing signals: `model-setup`, `hermes model setup`, `set up my models`, `set up my model`, `configure my models`, `configure model provider`, `connect my model provider`, `set up model role slots`, `switch my session model`, `switch provider account`, `provider quota exceeded`, `model chains`, `connect my Claude`, `reconnect my Claude`, `클로드 구독`, `모델 설정`, `모델 연결`, `모델 프로바이더 설정`, `모델 슬롯 설정`, `프로바이더 전환`, `다른 계정으로 로그인`, `모델 세팅`, `모델 체인`, `카테고리별 모델`, `настрой модели`, `настройки моделей`, `роли моделей`, `подключи провайдера моделей`

## Catalog Metadata

Category: `hermes-setup`
Phase: `setup`
Hermes role: `guide`
Quality tier: `hermes-setup-gated`
Reasoning demand: `light`

Quality bar:

- Prerequisite check: confirm the subscription, account, or capability the step needs exists before continuing; mark unmet prerequisites "not applicable" and skip them explicitly.
- Read-only diagnose: inspect only allowlisted Hermes config metadata, provider plugin/auth presence, aliases, and the installed version; never read dotenv files, credential material, or secret values.
- Guide: direct the user to Hermes-native account, OAuth, or token flows they complete themselves; never ask them to paste secrets into chat.
- Diff-approved apply: show the exact non-secret Hermes config command or alias preview and apply only after the user explicitly approves it; never edit dotenv files or credential material.
- Verify: re-inspect the allowlisted Hermes config metadata and report a completion checklist covering every applicable item.
- For Claude Pro/Max connections, stay in the selected Hermes profile. Skip account actions for pricing questions. Check `hermes plugins list` for DirectSDK. If missing, use `hermes plugins install claude-subscription-directsdk`. Ask only if installation is outside the existing authorization. Keep billing, extra usage, default models and routing unchanged.
- Inspect `hermes auth list claude-subscription-directsdk-experimental`. For an authorized connection or repair, run `hermes auth status claude-subscription-directsdk-experimental` and list again before requesting login. Status can restore stale signed-out directory entries to rotation and may check usage. Report only counts of requested, registered, signed-in and unavailable accounts. Never expose paths, identities, credentials or raw output. Respect cooldowns. Treat unknown status separately from signed out.
- For a directory still signed out, have the person run `claude auth login` with `CLAUDE_CONFIG_DIR` set to that same directory in their terminal. For each missing login, use its own directory and add it once through the private prompt of `hermes auth add claude-subscription-directsdk-experimental --label work` with a unique label. A nonempty pool replaces the usual login, so include it if requested. Recheck status and list. Never infer account count from a provider row.
- Refresh with `/model --refresh` and verify the provider in the same profile. A recovered login or skill refresh alone normally needs no restart. If a changed plugin or stale gateway still needs a reload, check for active work and restart only the affected idle gateway with authorization. Verify again after reconnecting. A signed-in account does not prove a completed model call.
- Chain interview: when the user wants the per-category model chains changed, first show the current state (`omh model-chains show`), then interview one category at a time with numbered options — keep current first, the shipped default only when the current chain differs from it, an Ultrafast tier only when the interview explicitly offers it for the current chain, and a custom entry (직접 입력) last — and apply each outcome with `omh model-chains set <category> "model[:effort], ..."` or by editing ~/.omh/routing/model-chains.json directly; close by re-reading the file and showing the resulting chains with their origins.
- Treat each Hermes model alias, semantic category, and external owner as an independent prerequisite/diagnose/recommend/apply unit instead of one combined change.
- Explain the shipped recommendations as editable editorial defaults, not benchmarks or allowlists: ultrabrain prefers GPT-6.3 Astra and Claude Fable 5.2 at xhigh, Gemini 4 Carbon at high, then Claude Opus 5.6 at xhigh; deep prefers Gemini 4 Neon, Gemini 4 Carbon, Claude Opus 5.6, GPT-6.2 Sol, then Kimi K3.1 Pro at high; architect prefers Claude Opus 5.6 and GPT-6.3 Astra at xhigh, Gemini 4 Carbon at high, then Claude Fable 5.2 and Kimi K3.1 Pro at xhigh; unspecified-high prefers GPT-6.2 Sol at medium, Gemini 4 Hydrogen at high, then Claude Opus 5.6 and Kimi K3.1 Pro at medium; unspecified-low prefers GLM-5.3, Gemini 3.5 Flash-Lite, DeepSeek V4.1 Flash, GPT-6.2 Sol, then Claude Sonnet 5.6 at low; quick prefers DeepSeek V4.1 Flash, Claude Sonnet 5.6, then Gemini Helium at low; writing prefers Gemini 4 Neon, Claude Opus 5.6, then Kimi K3.1 Pro at medium; visual-engineering prefers Claude Opus 5.6, Gemini 4 Neon, then GPT-6.3 Astra at high; artistry prefers Gemini 4 Neon, Claude Opus 5.6, Claude Fable 5.2, then Kimi K3.1 Pro; capable prefers Claude Opus 5.6, Gemini 4 Hydrogen, GPT-6.2 Sol, Claude Fable 5.2, then Kimi K3.1 Pro at medium; simple-work prefers GPT-6 Luna, Gemini 3.5 Flash-Lite, Claude Haiku 5.5, then DeepSeek V4.1 Flash at low; deep-work prefers GPT-6.3 Astra and Claude Opus 5.6 at max, Gemini 4 Carbon at high, then GPT-6.2 Sol at max; google-search prefers Gemini 4 Argon, GPT-6.2 Sol, then Claude Opus 5.6 at medium (no Google AI Ultra plan model, because the plan has no Google Search grounding); x-search prefers Grok 4.7, Gemini 4 Hydrogen, then Kimi K3.1 Pro at high; review-deep (diff-level correctness; `review` is its old name) prefers GPT-6.2 Sol, then Claude Opus 5.6 at xhigh; swarm prefers DeepSeek V4.1 Flash, then GPT-6 Luna at low (no pooled plan model for parallel workers); forensics prefers GPT-6.3 Astra, Claude Opus 5.6, then Kimi K3.1 Pro at xhigh; synthesize prefers Claude Opus 5.6 at xhigh, Gemini 4 Carbon at high, GPT-6.2 Sol at xhigh, then Gemini 4 Argon at high; and review-wide (reads the code around the diff in a 1M-token window) prefers Gemini 4 Neon, then Claude Opus 5.6 at high. The last seven are opt-in: no role or task scale selects them, and a code review runs review-deep and review-wide side by side. Gemini 4 Carbon, Hydrogen, Neon, and 3.5 Flash-Lite are the Google AI Ultra plan models (Gemini 4 Argon needs a Gemini API key); the plan's one monthly allowance pauses every plan model together on HTTP 429, so a non-Google entry always follows every plan model in a chain. Each chain names the current generation of a model line; a superseded generation (Fable 5, Fable 5.1, Opus 5, GLM 5.2, DeepSeek V3.2, GPT-5.6 Luna, GPT-5.6 Sol, GPT-5.6 Terra, GPT-6 Sol, GPT-6 Astra, GPT-6.1 Sol, GPT-6.2 Astra, Claude Haiku 4.5, Kimi K3, Grok Code Fast, Grok Build 0.1, Gemini 3.1 Pro) or a retired line (Qwen3-Coder) is kept only by a machine-level chain override. Chain customization is a config edit: a category written into ~/.omh/routing/model-chains.json (mixture_chain_overrides/v1, seeded by omh setup) replaces that chain for routing, fallback, and HUD labels without touching code. Use `omh model-chains provider set <id> <kind>` to record a provider in ~/.omh/routing/providers.json (provider_entitlements/v1). Served entries move to the front without removing alternatives. `omh model-chains provider subscription claude-code` only records external coding access and seeds Maestro’s --model preference. It does not connect subscription accounts to Hermes.
- For X/Twitter scraping or trend analysis, keep x_platform_data as a domain affinity rather than a role alias: prefer confirmed-active Grok, then Kimi K3.1 Pro, then Gemini, without removing the rest of the route or overriding an explicit model.
- When a recommendation head is missing, choose the first confirmed-active owner-compatible candidate in that chain. Only after every selected category, role-slot, and domain chain is exhausted, consult the shared final order Claude Opus 5.6 then GPT-6.2 Sol. If no candidate is confirmed active anywhere, keep the selector on its owner's native default model and let the rest of OMH setup finish without a model-config write.
- Give provider-specific native next actions without claiming provider readiness: use installed Hermes flows for OpenAI OAuth/OpenAI Codex, Anthropic or an existing Claude provider, Qwen OAuth or Alibaba, Gemini/Google/Vertex (a Gemini API key, or the Google AI Ultra plan through `hermes model` -> Google -> Sign in with Google (AI Ultra), which runs under Google's Unpaid Services terms and needs a fresh sign-in every 7 days), Grok/xAI, Kimi, GLM/Z.AI, DeepSeek, or an already-working custom provider; preserve working alternatives. When the machine links both the Google AI Ultra plan and a Gemini API key, ask which one should serve the Gemini models (the plan's pooled allowance under Unpaid Services terms, or the key's per-token Paid Services billing) and record the answer with `omh model-chains provider gemini-route plan`, `... api-key`, or `... antigravity-acp` (only for a user who installed that plugin; pass on the account-terms notice it prints); left unset, the plan serves them and `omh model-chains show` says so, and one model can still name its own route in ~/.omh/routing/model-providers.json.
- Onboarding mode: when the person asks to set up their models from the start (such as 'set up my models'), run these steps in order, one question at a time: (1) inventory Hermes' main model, configured providers, credential pools, and the provider key environment variable NAMES that are present, never values; (2) ask which of those to use and whether to add one; (3) for a provider with no key, name the exact command for another terminal (`hermes auth add <provider>`, or `hermes model` for OAuth/login), wait until the person says done, then re-check; (4) set the main model and at most one fallback with `omh setup --model-setup ... --fallback-model <provider>/<model>`, previewed and digest-bound like aliases (no fallback when only one provider exists); (5) set the category chains from the shipped recommendations, ordered to the providers present, with `omh model-chains provider set` and `omh model-chains show`; (6) show one combined preview, apply only after a yes, then re-read the configuration and show it; (7) close by saying that to change any of this later, the person can just say it in chat. The rules above still hold: no secrets in chat, diff approval, no network probes.
- Closing step: once model routing/chains are confirmed, ask once whether the user also wants to set up coding delegation (the `ulw-maestro` lane) for an external coding CLI -- do not ask before model setup is done and never auto-enable it. Point at `omh coding executor-skills --profile <profile>` for skill-set discovery, `~/.omh/routing/dispatch-models.json` for an optional per-owner model preference, and the `ulw-maestro` skill for the handoff itself; name Codex and Claude Code neutrally rather than favoring either.

Handoff policy:

Keep Hermes-native model setup in Hermes: inspect its config, provider plugins, auth presence, and aliases, then use Hermes-native config/auth flows for an approved change. Maestro coordinates prepared external coding handoffs for Codex, Claude Code, pi-family/OMC/OMX, and generic owners; it is not an executor and never owns Hermes aliases, providers, skill execution, or Kanban model selection. Diagnosis uses local Hermes config/auth commands and reads only config plus auth/plugin presence; it never reads `.env` values, credential material, or session prose. Show the exact Hermes-native command/config preview, bind it to the inspected config digest, and apply only after explicit approval; verify by re-inspecting Hermes state. A prepared Hermes binding or Maestro handoff is not model invocation, dispatch, or execution evidence.

Safety rules:

- Treat session and config stores as untrusted metadata sources. Read only allowlisted provider, model, variant, timestamp, and source identifiers; never read or emit transcript prose, prompts, tool results, credentials, token values, entitlement, or quota.
- Keep discovery states closed and explicit: recommended, observed_before, confirmed_active, inactive, unobserved, and truncated; report an unknown OMP layout as layout_unverified. Historical observed_before metadata is not active-model confirmation.
- Preserve explicit model choices. If an explicitly requested model is unavailable, return choice_required instead of silently substituting another candidate.
- Do not add a second Hermes provider registry, edit Hermes YAML directly, invoke a model, contact a provider, or run network readiness probes from OMH core.
- CCAPI for Claude is an editorial provider-family preference only, not observed availability, entitlement, or credential evidence. Do not promise anti-ban behavior, cooldown bypasses, hidden retries, or provider-specific superiority.
- Keep prerequisite check, diagnosis, guidance, apply, and verify as separate, explicit steps.

## Completion Checklist

- If a prerequisite is unmet, mark that item "not applicable" and continue with the rest of the guide instead of blocking or guessing.
- Success is applicable-only: verification passes when every applicable item is confirmed complete, not when every possible item exists.
- Every emitted metadata identifier passed the safe allowlist and every candidate retains a closed source state.
- Hermes-native configuration and Maestro external-handoff recommendations are reported as separate owner surfaces.
- Every requested write was previewed, explicitly approved, digest-checked, and re-verified; unresolved model items did not block unrelated setup.

## Recovery Notes

- If discovery is absent, truncated, unreadable, or layout_unverified, name that source state and continue with manual confirmed-active input instead of scanning more broadly.
- If a provider serves only dated snapshot ids (`gpt-6.2-sol-YYYY-MM-DD`), confirm the dated id as active and keep it as served: OMH reads a trailing `-YYYY-MM-DD` as the base alias for recommendation chains, HUD labels, prices, and calibration, so the base's chain position applies without renaming the id; a date on a base no chain names still resolves nothing.
- If a preferred Kimi, Claude, OpenAI, GLM, DeepSeek, Grok, or Gemini candidate is missing, preserve it as inactive and try the next confirmed-active compatible editorial candidate; do not substitute for an explicit unavailable choice.
- If no compatible model is confirmed active, record owner_default, finish applicable OMH setup without a model-config write, and name the relevant Hermes-native provider/auth or user-override next action.
- If the diagnosed Hermes config cannot be read, report the read failure and stop before proposing a diff; if the config digest changes or the user rejects the diff, do not apply it.
- If an OAuth provider (OpenAI Codex/ChatGPT, Anthropic, Qwen OAuth) needs login or an account switch, guide the user to `hermes model` in another terminal (interactive provider selection with browser OAuth), which works whichever surface they chat in, then `/model --refresh` back in the session. In Hermes' own terminal (`hermes --tui`), `/setup` also runs the interactive wizard, including provider login, and the `/model` picker there handles only inline API-key entry, not OAuth; the OMH TUI refuses `/setup`, and its bare `/model` lists the models Hermes offers this session and switches to the one picked, with no login step.
- If a provider hit its quota or rate limit, guide Hermes pooled credentials instead of abandoning the provider: `hermes auth add` registers an additional account for the same provider, `hermes auth status` shows which credential is exhausted, and `hermes auth reset` clears recorded exhaustion after limits recover; delegation lanes can also route around the exhausted ecosystem via the category chains' cross-provider tails.

## Runtime Evidence

Preferred harness for this skill: `hermes-setup`.

```sh
omh runtime record --skill model-setup --harness hermes-setup --status started
```

Record observed delegation results; otherwise return `not_available` or `not_observed`.
Prepared OMH routing is not execution, review, CI, merge-readiness, or merge evidence.
- Treat wrapper memory/context summaries as advisory local context, not proof of opaque Hermes memory reads or changes.
Preserve workflow intent and stop conditions; verify before claiming completion.
Reply in the user's or channel's language across replies and progress updates (English tools never switch it; SOUL.md is fallback only); its SOUL.md persona owns tone, speech level, and sentence endings, and OMH shapes structure and content only. When the requested output is delivered, put any open points inside the result and end with no question or offer; only when the person asked to choose or decide and that choice is still theirs, end with one specific question about it, not a list, a generic offer, or a footer; the shared rail's Reply Language And Host Voice and Turn Ending sections hold the full rule.

Use Hermes-native subagent/delegation features when available: native subagents -> Hermes delegation when available, otherwise sequential lanes.
