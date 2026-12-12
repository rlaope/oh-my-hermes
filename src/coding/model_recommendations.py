"""Editable editorial model recommendations and owner-specific projections.

This module is deliberately pure except for the explicit JSON override loader.
It records editorial candidate order and resolves it against caller-confirmed
active models. It does not discover providers, inspect credentials, invoke a
model, or own Hermes provider configuration.
"""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import re
from typing import Final, Iterable, Mapping

from ..plugin_bundle.omh.hermes_delegation import (
    GEMINI_API_KEY_PROVIDER_KINDS,
    GEMINI_PLAN_PROVIDER_KINDS,
    GEMINI_ROUTE_API_KEY,
)
from .model_contracts import dated_snapshot_base
from .model_routing import MODEL_CATEGORIES, MODEL_ROLES, canonical_model_category


MODEL_RECOMMENDATION_CATALOG_SCHEMA_VERSION: Final[str] = "model_recommendation_catalog/v2"
MODEL_RECOMMENDATION_OVERRIDE_SCHEMA_VERSION: Final[str] = "model_recommendation_overrides/v2"
MODEL_RECOMMENDATION_RESOLUTION_SCHEMA_VERSION: Final[str] = "model_recommendation_resolution/v3"
_LEGACY_MODEL_RECOMMENDATION_CATALOG_SCHEMA_VERSION: Final[str] = "model_recommendation_catalog/v1"
_LEGACY_MODEL_RECOMMENDATION_OVERRIDE_SCHEMA_VERSION: Final[str] = "model_recommendation_overrides/v1"
MODEL_RECOMMENDATION_STATUSES: Final[tuple[str, ...]] = (
    "resolved",
    "choice_required",
    "owner_default",
)
MODEL_RECOMMENDATION_OWNERS: Final[tuple[str, ...]] = ("hermes", "maestro")
HERMES_MODEL_SETUP_ROLE_SLOTS: Final[tuple[str, ...]] = ("main",)
MODEL_RECOMMENDATION_DOMAINS: Final[tuple[str, ...]] = ("x_platform_data",)
MODEL_RECOMMENDATION_LAST_RESORT_SLOTS: Final[tuple[str, ...]] = ("any",)

_CANDIDATE_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "model_alias",
        "model_family",
        "preferred_provider_families",
        "reasoning_effort",
        "reasoning",
        "recommendation_source",
    }
)
_REQUIRED_CANDIDATE_FIELDS: Final[frozenset[str]] = frozenset(
    {"model_alias", "model_family", "preferred_provider_families", "reasoning"}
)
_IDENTIFIER_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SECRET_KEY_MARKERS: Final[tuple[str, ...]] = (
    "api_key",
    "apikey",
    "credential",
    "password",
    "secret",
    "token",
)
_READ_ERRORS = (OSError, UnicodeDecodeError, json.JSONDecodeError)


def _candidate(
    model_alias: str,
    model_family: str,
    preferred_provider_families: tuple[str, ...],
    *,
    reasoning_effort: str = "",
    reasoning: str,
) -> dict[str, object]:
    return {
        "model_alias": model_alias,
        "model_family": model_family,
        "preferred_provider_families": list(preferred_provider_families),
        "reasoning_effort": reasoning_effort,
        "reasoning": reasoning,
        "recommendation_source": "shipped_editorial",
    }


# Kimi K3.1 Pro took every Kimi K3 slot at the effort each carried (owner
# decision, 2026-10-24), and K3 left the shipped chains under the
# superseded-generation rule. The API ladder is `low`/`high`/`max`, so the
# `medium` and `xhigh` slots are off-ladder: the route keeps the chain's rung
# and Hermes' kimi-coding provider sends them as `high` and `max`, exactly
# as it did for K3, whose ladder is the same. Editorial and unmeasured; the
# K3-vs-K3.1 pair on live-model-tools is the named follow-up.
_KIMI_K31_PRO = _candidate(
    "kimi-k3.1-pro",
    "kimi",
    ("kimi-coding", "openrouter", "opencode"),
    reasoning="Editorial general-work recommendation; not a benchmark claim.",
)
_OPUS_55 = _candidate(
    "claude-opus-5-5",
    "claude",
    ("ccapi", "anthropic", "openrouter"),
    reasoning="Editorial strong-tier Claude recommendation; not a benchmark claim.",
)
# The Claude vendor order inside every chain is Opus 5.5 -> Fable (owner
# decision, 2026-10-13), reversing the 2026-09-06 Fable -> Opus rule, with two
# explicit exceptions: Fable heads `ultrabrain` (owner decision, 2026-11-09)
# and `visual-engineering` (owner decision, 2026-11-10; see those chains). Opus 5.5 had taken Opus 5's slots on 2026-09-23, and Opus
# 5 left the shipped chains under the superseded-generation rule below.
# Claude Fable 5.2 took every Fable 5.1 slot at the same effort on 2026-11-10
# (owner decision), and Fable 5.1 left the shipped chains under the same
# rule. Claude Mythos 5.2 (like Mythos 5.1) is the same model as its Fable
# sibling served only to organizations Anthropic has verified, so a shipped
# chain naming it would read as a second model most accounts cannot reach; a
# user who explicitly names it is still recognized and routed. Fable 5 left
# the shipped chains with the other superseded generations (owner decision,
# 2026-09-11): a shipped chain names the current generation of each line, and
# a machine whose provider still serves only the older id keeps it through
# ~/.omh/routing/model-chains.json rather than through the public table.
_FABLE_52 = _candidate(
    "claude-fable-5-2",
    "claude",
    ("ccapi", "anthropic", "openrouter"),
    reasoning="Editorial most-capable Claude recommendation; not a benchmark claim.",
)
# Claude Sonnet 5.5 (2026-09-28) was contract-only until the 2026-10-13
# table, which places it one tier under Opus 5.5: the cheap-lane tail of
# `unspecified-low` and second in `writing`. Families match every other
# Claude entry, so the entitlement vocabulary does not widen.
_SONNET_55 = _candidate(
    "claude-sonnet-5-5",
    "claude",
    ("ccapi", "anthropic", "openrouter"),
    reasoning="Editorial standard-tier Claude recommendation; not a benchmark claim.",
)
# Claude Haiku 5.5 (2026-10-07) takes the slot Claude Haiku 4.5 held in
# `simple-work` and the Claude entry of `quick` (owner decision, 2026-10-13).
# Its ladder is low through max, so `low` is a documented rung. Haiku 4.5
# left the shipped chains under the superseded-generation rule.
_HAIKU_55 = _candidate(
    "claude-haiku-5-5",
    "claude",
    ("ccapi", "anthropic", "openrouter"),
    reasoning="Editorial low-cost Claude candidate; not a benchmark claim.",
)
# GPT-6.2 Sol (2026-11-17) holds every slot GPT-6.1 Sol held, each at the
# effort it carried (owner decision, 2026-11-18), and GPT-6.1 Sol left the
# shipped chains under the superseded-generation rule (owner decision,
# 2026-09-11). The line's history: GPT-6 Sol took the slots of GPT-5.6 Sol and
# GPT-5.6 Terra on 2026-09-23, GPT-6.1 Sol took GPT-6 Sol's on 2026-10-01, and
# the 2026-10-13 table widened it: the head of `unspecified-high` (the one
# measured head, see that chain), the fallback behind Opus 5.5 in `deep`,
# `capable`, and `deep-work`, and the GPT entry of `unspecified-low`. Every
# rung it is named at (low, medium, high, xhigh, max) is on its ladder, which
# has no `none`. Same list price as GPT-6.1 Sol, cached input included.
_SOL = _candidate(
    "gpt-6.2-sol",
    "gpt",
    ("openai-codex", "openai"),
    reasoning_effort="medium",
    reasoning="Editorial reasoning recommendation; not a benchmark claim.",
)
# GPT-6.3 Astra (2026-12-11) takes every slot GPT-6.2 Astra held (forensics,
# ultrabrain, architect, role_suggestions.main) and leads deep-work at max
# ahead of Claude Opus 5.5 (owner decision, 2026-12-12). GPT-6.2 Astra left
# the shipped chains under the superseded-generation rule (after GPT-6 Astra
# on 2026-11-18). It heads the frontier GPT slots; the Luna lane is a cost-tier
# pick below it: 6.3 Astra lists at 4x 6.2 Sol and 80x Luna.
_ASTRA = _candidate(
    "gpt-6.3-astra",
    "gpt",
    ("openai-codex", "openai"),
    reasoning_effort="xhigh",
    reasoning="Editorial GPT frontier recommendation; not a benchmark claim.",
)
# DeepSeek V4.1 Flash (released 2026-09-10) took the slots DeepSeek V3.2
# held. Since 2026-10-13 it is the DeepSeek entry of `unspecified-low` and
# `simple-work` only: it left `deep` because a Flash budget model does not fit
# the strong tier. Its documented effort ladder is low/high/max with high as
# the default, so `low` is a documented rung. The chain names `deepseek-flash` — the id the vendor's
# own API serves and Hermes forwards — because the first-party endpoint
# rejects the versioned spelling `deepseek-v4.1-flash` with HTTP 400
# (observed in the Hermes DeepSeek profile, 2026-09-11). The exact contract
# stays versioned in `model_contracts.py`; `deepseek-flash` reaches it as a
# declared projection with a read date, and the next Flash release re-pins
# the pointer through the onboarding loop rather than by accident.
_DEEPSEEK_FLASH = _candidate(
    "deepseek-flash",
    "deepseek",
    ("deepseek", "openrouter", "opencode"),
    reasoning="Editorial budget reasoning recommendation; not a benchmark claim.",
)
_GLM_53 = _candidate(
    "glm-5.3",
    "glm",
    ("zai", "openrouter", "opencode"),
    reasoning="Editorial low-cost work recommendation; not a benchmark claim.",
)
_GLM_53_FLASH = _candidate(
    "glm-5.3-flash",
    "glm",
    ("zai", "openrouter", "opencode"),
    reasoning="Editorial fast alternative; not a benchmark claim.",
)
# Grok Build 0.1 holds the X-platform slot Grok Code Fast held (owner
# decision, 2026-10-01). xAI retired Grok Code Fast on 2026-05-15 and lists
# `grok-code-fast-1`, the bare `grok-code-fast`, and `grok-code-fast-1-0825`
# as aliases of `grok-build-0.1` (docs.x.ai model page and may-15-retirement
# guide, read 2026-10-01), so on xAI's API the old slot already ran this
# model; the chain now names the id xAI serves.
_GROK = _candidate(
    "grok-build-0.1",
    "grok",
    ("xai", "openrouter"),
    reasoning="Editorial X-platform domain affinity; not a benchmark claim.",
)
# Grok 4.7 heads `x-search` (owner recipe, 2026-10-28): live search on X is
# the one category whose head is chosen for a platform rather than a tier.
# It is a separate candidate from `_GROK` above: the `x_platform_data`
# domain affinity keeps Grok Build 0.1 and is not touched by this category.
# Families match the provider-families row hermes_delegation.py already
# carried for this id. Editorial and unmeasured.
_GROK_47 = _candidate(
    "grok-4.7",
    "grok",
    ("xai", "openrouter"),
    reasoning="Editorial live-X-search recommendation; not a benchmark claim.",
)
# The Google AI Ultra plan models (onboarded 2026-12-10). Hermes Agent
# v1.0.0's official Google plugin adds the `google-ai-ultra` provider ("Sign
# in with Google (AI Ultra)"), which serves only these ids, all against one
# pooled monthly allowance: a monthly-allowance HTTP 429 pauses every Gemini
# model on that Google Account, with no retry and no provider switch. The
# placement is the owner's (2026-12-10), and one rule follows from the pool
# and is pinned by tests: every plan model is followed, somewhere behind it,
# by a non-Google entry, so the pool cannot exhaust a chain. `google-search`
# and `swarm` name no plan model: the plan has no Google Search grounding,
# and a swarm's parallel workers would hit the per-minute limit and the
# pooled 429 together.
# Families list the plan first, then the Gemini API key route (Paid Services
# terms, its own rate limits), then OpenRouter: when a machine links both
# Google routes the plan serves these models unless the operator picks the
# API key (`gemini_route` in providers.json, `omh model-chains provider
# gemini-route`; see GEMINI_ROUTE_DEFAULT in hermes_delegation.py).
# `google-ai-ultra` is its own family because the plan does not serve Gemini
# 4 Argon, so a plan sign-in must not count Argon as served. The plan runs under the Gemini API Unpaid
# Services terms (training use, human review, no zero data retention); the
# contracts carry that reading for the data-handling gate. Editorial and
# unmeasured.
_GOOGLE_PLAN_FAMILIES: tuple[str, ...] = ("google-ai-ultra", "google", "gemini", "openrouter")
# Gemini 4 Carbon: the plan's strongest reasoning model, at `high`, its top
# rung (no `xhigh`).
_GEMINI_CARBON = _candidate(
    "gemini-4-carbon",
    "gemini",
    _GOOGLE_PLAN_FAMILIES,
    reasoning="Editorial deep-reasoning recommendation on the Google AI Ultra plan; not a benchmark claim.",
)
# Gemini 4 Hydrogen: the plan's default, fast everyday coding and agentic work.
_GEMINI_HYDROGEN = _candidate(
    "gemini-4-hydrogen",
    "gemini",
    _GOOGLE_PLAN_FAMILIES,
    reasoning="Editorial general-work recommendation on the Google AI Ultra plan; not a benchmark claim.",
)
# Gemini 4 Neon: Hydrogen's ladder at twice its API list price; the owner's
# pick at the head of `deep` (ahead of Carbon), as artistry's Gemini entry,
# and at the head of `review-wide` (2026-12-10).
_GEMINI_NEON = _candidate(
    "gemini-4-neon",
    "gemini",
    _GOOGLE_PLAN_FAMILIES,
    reasoning="Editorial alternate to Gemini 4 Hydrogen on the Google AI Ultra plan; not a benchmark claim.",
)
# Gemini 3.5 Flash-Lite: the plan's lightweight model, which spends the least
# of the shared allowance. `low` is a documented rung (the plan's default).
_GEMINI_FLASH_LITE = _candidate(
    "gemini-3.5-flash-lite",
    "gemini",
    _GOOGLE_PLAN_FAMILIES,
    reasoning="Editorial low-cost recommendation on the Google AI Ultra plan; not a benchmark claim.",
)
# Gemini 4 Argon took every Gemini 3.1 Pro slot at the effort each carried
# (owner decision, 2026-10-28), and 3.1 Pro left the shipped chains under the
# superseded-generation rule. Google made Argon generally available on
# 2026-10-13 as the stable id `gemini-4-argon` (ai.google.dev model page and
# changelog, read 2026-10-28). It is a Gemini API key model: the Google AI
# Ultra plan does not serve it, so it keeps every slot for API-key users and
# its families do not name `google-ai-ultra`. Its ladder is `low`/`medium`/`high`, so the
# `medium` slots now run the rung they name: on Hermes, 3.1 Pro at `medium`
# was sent as `low`, because Hermes allows only `low`/`high` for a Gemini 3
# Pro id (reasoning_effort.py, observed in v0.22.5), while Argon's `medium`
# goes on the wire as `medium`. Editorial and unmeasured.
_GEMINI = _candidate(
    "gemini-4-argon",
    "gemini",
    ("google", "gemini", "openrouter"),
    reasoning="Editorial synthesis and visual-work alternative; not a benchmark claim.",
)
# GPT-6 Luna took GPT-5.6 Luna's slots on 2026-09-23 at the same positions
# and effort (editorial, unmeasured); GPT-5.6 Luna left the shipped chains
# under the superseded-generation rule (owner decision, 2026-09-11). It stays
# the current Luna: OpenAI publishes no GPT-6.1 Luna (the model page returns
# 404, read 2026-10-13).
_LUNA = _candidate(
    "gpt-6-luna",
    "gpt",
    ("openai-codex", "openai"),
    reasoning="Editorial fast GPT-tier quick candidate; not a benchmark claim.",
)
# Qwen3-Coder (2025) left `writing`, its only slot, on 2026-10-13 with no Qwen
# successor; Claude Haiku 4.5 left `simple-work` behind Haiku 5.5 the same
# day. The bare aliases `qwen3-coder` and `claude-haiku-4-5` stay recognized,
# priced, and provider-mapped for an operator who names them in
# ~/.omh/routing/model-chains.json. (Haiku 4.5's dated and Bedrock spellings
# never had a price row; that predates this change.)

# The category keys are exactly the existing closed vocabulary. Categories for
# which the approved profile defines no recommendation remain explicit empty
# chains rather than gaining invented defaults. `main` is separate because it
# is a Hermes setup slot, and `x_platform_data` is separate because it is a
# domain affinity.
def _with_effort(candidate: Mapping[str, object], effort: str) -> dict[str, object]:
    return dict(deepcopy(dict(candidate)), reasoning_effort=effort)


# Every category carries an explicit default reasoning effort (owner decision,
# 2026-08-18): before this, only ultrabrain/deep declared one and every other
# routed lane silently inherited the parent session's level — a wave looked
# like "everything runs medium" no matter which category chose the model. The
# category IS the model+effort pair; a per-lane override still wins.
SHIPPED_MODEL_RECOMMENDATIONS: Final[dict[str, object]] = {
    "schema_version": MODEL_RECOMMENDATION_CATALOG_SCHEMA_VERSION,
    # The categories below are the 2026-10-13 table (owner decision), set in
    # one pass; editorial and unmeasured unless a comment cites a measurement.
    #
    # Two chain heads share a (model, effort) pair, and `mixture_category_for`
    # labels a child by the first category in canonical order whose head
    # matches. The owner accepted the collision (2026-10-13):
    #   (claude-opus-5-5, medium) heads writing and capable -> "writing"
    # (claude-opus-5-5, high) headed deep and visual-engineering too, labelled
    # "deep", until Fable 5.2 took visual-engineering's head on 2026-11-10.
    # Routing is unaffected, and so is a lane routed through
    # `omh_delegate_route`: its route-provenance record overrides the
    # projection, so that row keeps the lane's own category. Only a child with
    # no matching record is labelled by projection.
    # Non-head entries move the same way: (claude-opus-5-5, medium) projects
    # to writing, which covers unspecified-high's second entry and the
    # last_resort head; (kimi-k3.1-pro, high) from visual-engineering and
    # artistry projects to x-search since 2026-10-28 (to deep before), where
    # it sits second; (gpt-6-luna, low) and (claude-haiku-5-5, low) reached
    # through quick project to simple-work.
    "categories": {
        # Fable heads ultrabrain ahead of Astra (owner decision,
        # 2026-11-09, for Fable 5.1; Fable 5.2 took the head on 2026-11-10).
        # The chain was Astra alone, so a user without OpenAI access fell
        # straight back to the parent model, against the 2026-08-19
        # cross-ecosystem rule. An explicit choice for this category: it does
        # not change the 2026-10-13 Opus 5.5 -> Fable order elsewhere
        # (visual-engineering is the other exception, 2026-11-10).
        # Claude Mythos stays out of every shipped chain.
        # Projection: (claude-fable-5-2, xhigh) labels "ultrabrain", and Astra
        # at xhigh labels "forensics" (GPT-6.3 Astra since 2026-12-12, GPT-6.2
        # Astra before; both retired Astra ids now label nothing).
        # Gemini 4 Carbon sits just before the last non-Google entry
        # (owner decision, 2026-12-10) at `high`, its top rung.
        "ultrabrain": [
            _with_effort(_FABLE_52, "xhigh"),
            _with_effort(_ASTRA, "xhigh"),
            _with_effort(_GEMINI_CARBON, "high"),
            _with_effort(_OPUS_55, "xhigh"),
        ],
        # The strong tier across three provider ecosystems. DeepSeek V4.1
        # Flash left it: a Flash budget model does not fit the strong tier,
        # and Opus 5.5 and Kimi K3.1 Pro now carry the cross-ecosystem fallback.
        # Gemini 4 Neon then Gemini 4 Carbon lead it at `high` (owner
        # decision, 2026-12-10), ahead of the unchanged Opus, Sol, Kimi run.
        # (gemini-4-neon, high) labels "deep" as its head; (claude-opus-5-5,
        # high), no longer a head anywhere, labels "deep" too, from third
        # place here (third in visual-engineering, deep earlier in order).
        "deep": [
            _with_effort(_GEMINI_NEON, "high"),
            _with_effort(_GEMINI_CARBON, "high"),
            _with_effort(_OPUS_55, "high"),
            _with_effort(_SOL, "high"),
            _with_effort(_KIMI_K31_PRO, "high"),
        ],
        # Architecture and system-design lanes (owner request, 2026-08-19):
        # deepest declared effort across three provider ecosystems so a
        # rejected ecosystem cannot exhaust the chain. Efforts stay xhigh
        # end-to-end — the category IS "design at full depth" — except Gemini
        # 4 Carbon, third at `high` (owner decision, 2026-12-10), its top rung:
        # Carbon has no `xhigh`.
        "architect": [
            _with_effort(_OPUS_55, "xhigh"),
            _with_effort(_ASTRA, "xhigh"),
            _with_effort(_GEMINI_CARBON, "high"),
            _with_effort(_FABLE_52, "xhigh"),
            _with_effort(_KIMI_K31_PRO, "xhigh"),
        ],
        # The one placement in this table backed by a measurement, of its
        # predecessor: on benchmarks/live-model-tools/v1 (30 evaluation tasks,
        # 2026-09-05) OMH routing passed 18/30 with gpt-5.6-sol at this head
        # and 12/30 with kimi-k3-ultrafast here (the other 24 tasks routed to
        # the quick head in both arms); Kimi passed 0/6 of the six search
        # tasks the `exhaustive_search` signal lifts to this category. GPT-6.2
        # Sol carries the GPT slot by the superseded-generation rule (after
        # GPT-6 Sol and GPT-6.1 Sol) and is itself unmeasured on that corpus.
        # Gemini 4 Hydrogen sits second at `high` (owner decision,
        # 2026-12-10).
        "unspecified-high": [
            _with_effort(_SOL, "medium"),
            _with_effort(_GEMINI_HYDROGEN, "high"),
            _with_effort(_OPUS_55, "medium"),
            _with_effort(_KIMI_K31_PRO, "medium"),
        ],
        # Owner rule (2026-08-19): a chain that would otherwise sit in one
        # provider ecosystem ends with a comparable-tier candidate from
        # another, so one rejected ecosystem cannot exhaust the whole chain
        # (observed live: a Codex-billed account 400'd every GLM child and
        # quick fell straight to inherit). GLM 5.3 leads (owner decision,
        # 2026-08-31). Opus 5.5 left the tail on 2026-10-13: a frontier model
        # at the end of a cheap lane inverts cost order, so Sonnet 5.5 closes
        # it one tier down. Gemini 3.5 Flash-Lite sits second here, in quick
        # and in simple-work (owner decision, 2026-12-10).
        "unspecified-low": [
            _with_effort(_GLM_53, "low"),
            _with_effort(_GEMINI_FLASH_LITE, "low"),
            _with_effort(_DEEPSEEK_FLASH, "low"),
            _with_effort(_SOL, "low"),
            _with_effort(_SONNET_55, "low"),
        ],
        # Fable left the tail for the same cost-order reason; Haiku 5.5
        # is the Claude entry at this tier.
        "quick": [
            _with_effort(_GLM_53_FLASH, "low"),
            _with_effort(_GEMINI_FLASH_LITE, "low"),
            _with_effort(_LUNA, "low"),
            _with_effort(_HAIKU_55, "low"),
            _with_effort(_KIMI_K31_PRO, "low"),
        ],
        # Writing keeps the (claude-opus-5-5, medium) label: it is earlier in
        # canonical order than capable, whose head is the same pair.
        "writing": [
            _with_effort(_OPUS_55, "medium"),
            _with_effort(_SONNET_55, "medium"),
            _with_effort(_KIMI_K31_PRO, "medium"),
            _with_effort(_GEMINI, "medium"),
        ],
        # Fable 5.2 heads visual-engineering ahead of Opus 5.5 (owner
        # decision, 2026-11-10), the second explicit exception to the Opus
        # 5.5 -> Fable order after ultrabrain. Projection: (claude-fable-5-2,
        # high) heads no other chain and labels "visual-engineering". Gemini 4
        # Hydrogen replaced Argon as its Gemini entry, second (owner decision,
        # 2026-12-10).
        "visual-engineering": [
            _with_effort(_FABLE_52, "high"),
            _with_effort(_GEMINI_HYDROGEN, "high"),
            _with_effort(_OPUS_55, "high"),
            _with_effort(_KIMI_K31_PRO, "high"),
        ],
        # Gemini leads artistry (owner pick); Gemini 4 Neon replaced Argon as
        # that entry (owner decision, 2026-12-10).
        "artistry": [
            _with_effort(_GEMINI_NEON, "high"),
            _with_effort(_OPUS_55, "high"),
            _with_effort(_FABLE_52, "high"),
            _with_effort(_KIMI_K31_PRO, "high"),
        ],
        # The three categories below are appended rather than interleaved
        # (owner request, 2026-09-11). Position is not cosmetic: canonical
        # order breaks head and chain-position ties in `mixture_category_for`,
        # so a name inserted earlier would take an existing model's label.
        #
        # capable: the strong general-work lane, one rung under the frontier
        # categories, spanning three provider ecosystems. Labelled "writing"
        # by projection: its head is writing's (collision above). Gemini 4
        # Hydrogen sits second (owner decision, 2026-12-10).
        "capable": [
            _with_effort(_OPUS_55, "medium"),
            _with_effort(_GEMINI_HYDROGEN, "medium"),
            _with_effort(_SOL, "medium"),
            _with_effort(_FABLE_52, "medium"),
            _with_effort(_KIMI_K31_PRO, "medium"),
        ],
        # simple-work: cheap models for work that is small rather than fast.
        # It differs from quick in what leads — quick leads with the
        # cheapest-available GLM tier, simple-work leads with a GPT-family
        # small model — so a user who wants GPT behavior on a trivial task
        # has somewhere to ask for it. Low throughout, matching quick.
        "simple-work": [
            _with_effort(_LUNA, "low"),
            _with_effort(_GEMINI_FLASH_LITE, "low"),
            _with_effort(_HAIKU_55, "low"),
            _with_effort(_DEEPSEEK_FLASH, "low"),
        ],
        # deep-work: a long task at frontier depth. Effort is `max` so that
        # its label survives (owner choice, 2026-10-13): at `high` the head
        # would be deep's, and because a head match resolves in canonical
        # order deep-work would be a label nothing could ever carry. `max` is
        # a documented rung of every max-effort entry's ladder. GPT-6.3 Astra
        # heads it at `max` ahead of Claude Opus 5.5 (owner decision,
        # 2026-12-12), so (gpt-6.3-astra, max) labels "deep-work" as head and
        # (claude-opus-5-5, max) keeps the "deep-work" label from second place.
        # Gemini 4 Carbon sits third at `high`, its top rung (owner decision,
        # 2026-12-10).
        "deep-work": [
            _with_effort(_ASTRA, "max"),
            _with_effort(_OPUS_55, "max"),
            _with_effort(_GEMINI_CARBON, "high"),
            _with_effort(_SOL, "max"),
        ],
        # The six routing-recipe categories (owner recipe, 2026-10-28) are
        # appended after deep-work by the same rule. Each head is the owner's
        # pick; each tail is a candidate from another provider ecosystem, so
        # the 2026-08-19 owner rule holds. Editorial and unmeasured. They are
        # opt-in: no role or scale names them.
        #
        # One of the six heads repeats an earlier category's head, and since a
        # head match resolves in canonical order the earlier one keeps the
        # projection label (accepted collision, 2026-10-28):
        #   (claude-opus-5-5, xhigh) heads architect and synthesize  -> "architect"
        # A synthesize lane routed through `omh_delegate_route` keeps its own
        # label through its route-provenance record; only an unrecorded child
        # is labelled by projection. Six other projections moved with these
        # chains; hermes_delegation.py lists them. Astra at xhigh also
        # collided with ultrabrain's head until Fable took it on
        # 2026-11-09; it now labels "forensics". Since 2026-12-12 the Astra
        # entries are (gpt-6.3-astra, max) in deep-work and (gpt-6.3-astra,
        # xhigh) in forensics/ultrabrain/architect; (gpt-6.2-astra, xhigh)
        # retired to "" and gpt-6.2-sol pairs keep their labels from 2026-11-18.
        #
        # google-search: research grounded in Google Search. No Google AI
        # Ultra plan model joins it: the plan does not serve Google Search
        # grounding (Hermes guide), so Argon on a Gemini API key keeps the
        # head, and a plan-only machine falls through to the GPT and Claude
        # entries rather than to a Gemini model that cannot ground.
        "google-search": [
            _with_effort(_GEMINI, "medium"),
            _with_effort(_SOL, "medium"),
            _with_effort(_OPUS_55, "medium"),
        ],
        # x-search: live search on X. Grok 4.7 leads. Gemini 4 Hydrogen
        # replaced Argon as the Gemini entry (owner decision, 2026-12-10) and
        # sits ahead of Kimi K3.1 Pro, so a non-Google entry still closes the
        # chain behind the plan model.
        "x-search": [
            _with_effort(_GROK_47, "high"),
            _with_effort(_GEMINI_HYDROGEN, "high"),
            _with_effort(_KIMI_K31_PRO, "high"),
        ],
        # review-deep: diff-level correctness, a different model trying to
        # break the diff (bugs, edge cases). It took the slot and the label of
        # `review` when the category split in two (owner decision,
        # 2026-12-10); `review` stays an accepted alias for it. The category
        # is named like the `review` ROLE but is a separate vocabulary: the
        # role still resolves through unspecified-high/unspecified-low and
        # never reaches this chain. Kimi K3.1 Pro left the tail, so
        # (kimi-k3.1-pro, xhigh) now projects to forensics.
        "review-deep": [
            _with_effort(_SOL, "xhigh"),
            _with_effort(_OPUS_55, "xhigh"),
        ],
        # swarm: many parallel workers on separate slices, so cost leads. No
        # plan model (owner decision, 2026-12-10): parallel workers would hit
        # the plan's per-minute limit and its pooled 429 together.
        "swarm": [
            _with_effort(_DEEPSEEK_FLASH, "low"),
            _with_effort(_GLM_53_FLASH, "low"),
            _with_effort(_LUNA, "low"),
        ],
        # forensics: root-causing a live symptom or a captured trace. Its
        # head labels "forensics" since 2026-11-09 (no collision).
        "forensics": [
            _with_effort(_ASTRA, "xhigh"),
            _with_effort(_OPUS_55, "xhigh"),
            _with_effort(_KIMI_K31_PRO, "xhigh"),
        ],
        # synthesize: merging many results into one answer. Gemini closes it
        # at `high`, the rung it carries in every other chain that names it
        # at depth. Labelled "architect" by projection (collision above).
        # Gemini 4 Carbon sits second at `high` (owner decision, 2026-12-10).
        "synthesize": [
            _with_effort(_OPUS_55, "xhigh"),
            _with_effort(_GEMINI_CARBON, "high"),
            _with_effort(_SOL, "xhigh"),
            _with_effort(_GEMINI, "high"),
        ],
        # review-wide: the second review lane (owner decision, 2026-12-10),
        # appended after synthesize by the same tie-break rule. It reads the
        # code around the diff through a 1M-token window: cross-file
        # contracts, call-site regressions, docs and tests that no longer
        # agree with the change. Opus 5.5 follows the plan model, so the pool
        # rule above holds. Its head is deep's head (accepted collision,
        # 2026-12-10): deep keeps the (gemini-4-neon, high) label, and
        # review-wide is a label only a routed lane carries.
        "review-wide": [
            _with_effort(_GEMINI_NEON, "high"),
            _with_effort(_OPUS_55, "high"),
        ],
    },
    "role_suggestions": {
        "main": [
            _with_effort(_SOL, "high"),
            deepcopy(_OPUS_55),
            deepcopy(_FABLE_52),
            deepcopy(_ASTRA),
            deepcopy(_KIMI_K31_PRO),
        ],
    },
    "domain_affinities": {
        "x_platform_data": [deepcopy(_GROK), deepcopy(_KIMI_K31_PRO), deepcopy(_GEMINI)],
    },
    # One shared final attempt, consulted only after every candidate of the
    # selected chain is unavailable. A profile whose chains concentrate in one
    # provider ecosystem otherwise drops straight to the owner default when
    # that ecosystem is not confirmed active. This is not a per-category
    # anchor: it never outranks a category, role, or domain candidate, and it
    # never rescues an unavailable explicit model.
    #
    # Opus 5.5 names `medium` here rather than no effort (2026-09-24,
    # editorial, unmeasured). An entry with no effort leaves the level to
    # whatever runs it: fanout dispatch passes no effort flag and the executor
    # CLI's own default applies, and a prepared route carries none. Anthropic's
    # Opus 5.5 guidance is to set effort explicitly, `medium` is the rung it
    # already carries in `unspecified-high` and `capable`, and Sol's entry beside it already
    # names `medium`, so the row is now uniform. Named follow-up: bench arm O4
    # (Opus 5.5 at `medium`, live-model-tools) in MODEL_OPTI.md.
    "last_resort": {
        "any": [_with_effort(_OPUS_55, "medium"), deepcopy(_SOL)],
    },
}


def serialize_recommendation_payload(payload: Mapping[str, object]) -> str:
    """Return stable compact JSON for review, fingerprints, and tests."""
    return json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True)


def load_recommendation_overrides(
    source: Path | str | Mapping[str, object],
) -> dict[str, object]:
    """Load and normalize one secret-free user override document.

    Override documents replace only the chains they name. They cannot add a
    category, turn a Hermes role into a category, add a role slot/domain, or
    carry provider configuration. Candidate provider families are preference
    metadata only; actual provider availability remains caller-supplied truth.
    """
    if isinstance(source, Mapping):
        raw: object = deepcopy(dict(source))
    else:
        path = Path(source)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except _READ_ERRORS as exc:
            raise ValueError("model recommendation override is not readable JSON") from exc
    if not isinstance(raw, Mapping):
        raise ValueError("model recommendation override must be a JSON object")
    _reject_secret_keys(raw)
    schema_version = str(raw.get("schema_version", ""))
    supported_versions = (
        _LEGACY_MODEL_RECOMMENDATION_OVERRIDE_SCHEMA_VERSION,
        MODEL_RECOMMENDATION_OVERRIDE_SCHEMA_VERSION,
    )
    if schema_version not in supported_versions:
        raise ValueError(
            f"model recommendation override must use one of {supported_versions}"
        )
    allowed_top = {
        "schema_version",
        "categories",
        "role_suggestions",
        "domain_affinities",
    }
    if schema_version == MODEL_RECOMMENDATION_OVERRIDE_SCHEMA_VERSION:
        allowed_top.add("last_resort")
    unknown_top = set(raw) - allowed_top
    if unknown_top:
        raise ValueError(f"unsupported model recommendation override fields: {sorted(unknown_top)}")

    normalized: dict[str, object] = {
        "schema_version": schema_version,
        "categories": _normalize_section(
            _canonical_category_keys(raw.get("categories", {})), allowed=MODEL_CATEGORIES, section="categories"
        ),
        "role_suggestions": _normalize_section(
            raw.get("role_suggestions", {}),
            allowed=HERMES_MODEL_SETUP_ROLE_SLOTS,
            section="role_suggestions",
        ),
        "domain_affinities": _normalize_section(
            raw.get("domain_affinities", {}),
            allowed=MODEL_RECOMMENDATION_DOMAINS,
            section="domain_affinities",
        ),
    }
    if schema_version == MODEL_RECOMMENDATION_OVERRIDE_SCHEMA_VERSION:
        normalized["last_resort"] = _normalize_section(
            raw.get("last_resort", {}),
            allowed=MODEL_RECOMMENDATION_LAST_RESORT_SLOTS,
            section="last_resort",
        )
    return normalized


def merge_recommendation_catalog(
    catalog: Mapping[str, object],
    overrides: Mapping[str, object] | None,
) -> dict[str, object]:
    """Return a new catalog with named user chains replacing editorial ones."""
    schema_version = str(catalog.get("schema_version", ""))
    supported_versions = (
        _LEGACY_MODEL_RECOMMENDATION_CATALOG_SCHEMA_VERSION,
        MODEL_RECOMMENDATION_CATALOG_SCHEMA_VERSION,
    )
    if schema_version not in supported_versions:
        raise ValueError("unsupported model recommendation catalog schema")
    if (
        schema_version == _LEGACY_MODEL_RECOMMENDATION_CATALOG_SCHEMA_VERSION
        and "last_resort" in catalog
    ):
        raise ValueError("model_recommendation_catalog/v1 cannot define last_resort")
    merged = deepcopy(dict(catalog))
    if overrides is None:
        return merged
    # Revalidate even a payload returned by the loader. Callers may mutate a
    # normal-looking dict before reuse; no alternate path may bypass the same
    # closed-surface and secret-field checks as a file-loaded override.
    normalized = load_recommendation_overrides(overrides)
    for section in ("categories", "role_suggestions", "domain_affinities", "last_resort"):
        destination = merged.get(section)
        replacements = normalized.get(section)
        if replacements is None:
            continue
        if section == "last_resort" and destination is None:
            if not replacements:
                continue
            merged[section] = {}
            destination = merged[section]
        if not isinstance(destination, dict) or not isinstance(replacements, Mapping):
            raise ValueError(f"malformed model recommendation catalog section: {section}")
        for name, chain in replacements.items():
            destination[str(name)] = deepcopy(chain)
    if (
        schema_version == _LEGACY_MODEL_RECOMMENDATION_CATALOG_SCHEMA_VERSION
        and normalized.get("last_resort")
    ):
        merged["schema_version"] = MODEL_RECOMMENDATION_CATALOG_SCHEMA_VERSION
    return merged


def resolve_model_recommendation(
    *,
    owner: str,
    active_models: Iterable[str | Mapping[str, object]],
    category: str = "",
    role_slot: str = "",
    domain: str = "",
    explicit_model: str = "",
    overrides: Mapping[str, object] | None = None,
    catalog: Mapping[str, object] = SHIPPED_MODEL_RECOMMENDATIONS,
    gemini_route: str = "",
) -> dict[str, object]:
    """Resolve one selector to confirmed-active models and project by owner.

    ``gemini_route`` is the operator's recorded Google route (`plan` or
    `api_key`, providers.json `gemini_route`); empty keeps the default, the
    plan, which is first in each plan model's families.

    Explicit models are fail-closed: an unavailable explicit request returns
    ``choice_required`` and never falls through to an editorial candidate.
    Recommendation chains skip unavailable heads and select the next confirmed,
    owner-compatible candidate. When the whole selected chain is unavailable,
    the shared ``last_resort`` chain is tried as one final attempt and, when it
    resolves, is reported with source ``last_resort_chain``. With no eligible
    candidate anywhere, ``owner_default`` keeps the selected owner's native
    default model in effect without blocking the surrounding installation.
    """
    normalized_owner = str(owner or "").strip().casefold()
    if normalized_owner not in MODEL_RECOMMENDATION_OWNERS:
        raise ValueError(f"owner must be one of {MODEL_RECOMMENDATION_OWNERS}")
    selector_section, selector_name = _selector(category, role_slot, domain, bool(explicit_model))
    merged = merge_recommendation_catalog(catalog, overrides)
    normalized_active = _normalized_active_models(active_models, normalized_owner)
    chain = _catalog_chain(merged, selector_section, selector_name) if selector_section else []
    eligible_chain: list[dict[str, object]] = []
    inactive_candidates: list[str] = []
    for candidate in chain:
        active = _active_for_candidate(candidate, normalized_active, gemini_route)
        if active is None:
            inactive_candidates.append(str(candidate["model_alias"]))
            continue
        eligible_chain.append(_resolved_candidate(candidate, active))

    requested = str(explicit_model or "").strip()
    if requested:
        explicit = _active_for_explicit(requested, normalized_active, gemini_route)
        if explicit is None:
            return _resolution_payload(
                owner=normalized_owner,
                selector_section=selector_section,
                selector_name=selector_name,
                status="choice_required",
                source="explicit_model",
                selected=None,
                projection=None,
                requested_model=requested,
                available_chain=[str(entry["model_alias"]) for entry in eligible_chain],
                inactive_candidates=inactive_candidates,
            )
        selected = _resolved_explicit(explicit)
        projection = _projection(normalized_owner, selector_name or requested, [selected])
        return _resolution_payload(
            owner=normalized_owner,
            selector_section=selector_section,
            selector_name=selector_name,
            status="resolved",
            source="explicit_model",
            selected=selected,
            projection=projection,
            requested_model=requested,
            available_chain=[str(selected["model_alias"])],
            inactive_candidates=inactive_candidates,
        )

    if not eligible_chain:
        for candidate in _last_resort_chain(merged):
            active = _active_for_candidate(candidate, normalized_active, gemini_route)
            if active is None:
                alias = str(candidate["model_alias"])
                if alias not in inactive_candidates:
                    inactive_candidates.append(alias)
                continue
            eligible_chain.append(_resolved_candidate(candidate, active))
        if eligible_chain:
            selected = eligible_chain[0]
            return _resolution_payload(
                owner=normalized_owner,
                selector_section=selector_section,
                selector_name=selector_name,
                status="resolved",
                source="last_resort_chain",
                selected=selected,
                projection=_projection(normalized_owner, selector_name, eligible_chain),
                requested_model="",
                available_chain=[str(entry["model_alias"]) for entry in eligible_chain],
                inactive_candidates=inactive_candidates,
            )
        return _resolution_payload(
            owner=normalized_owner,
            selector_section=selector_section,
            selector_name=selector_name,
            status="owner_default",
            source="owner_default",
            selected=None,
            projection=None,
            requested_model="",
            available_chain=[],
            inactive_candidates=inactive_candidates,
        )
    selected = eligible_chain[0]
    return _resolution_payload(
        owner=normalized_owner,
        selector_section=selector_section,
        selector_name=selector_name,
        status="resolved",
        source="recommendation_chain",
        selected=selected,
        projection=_projection(normalized_owner, selector_name, eligible_chain),
        requested_model="",
        available_chain=[str(entry["model_alias"]) for entry in eligible_chain],
        inactive_candidates=inactive_candidates,
    )


def _canonical_category_keys(value: object) -> object:
    """Category keys under a retired name (`review`, split on 2026-12-10) read as their successor.

    A key already spelled the canonical way wins over its alias; anything else is left for the section check.
    """
    if not isinstance(value, Mapping):
        return value
    renamed = {name: canonical_model_category(name) or name for name in value}
    result = {name: chain for name, chain in value.items() if renamed[name] == name}
    for name, chain in value.items():
        result.setdefault(renamed[name], chain)
    return result


def _normalize_section(
    value: object,
    *,
    allowed: tuple[str, ...],
    section: str,
) -> dict[str, list[dict[str, object]]]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{section} override must be an object")
    unknown = set(value) - set(allowed)
    if unknown:
        raise ValueError(f"unsupported {section} names: {sorted(unknown)}")
    normalized: dict[str, list[dict[str, object]]] = {}
    for name in allowed:
        if name not in value:
            continue
        raw_chain = value[name]
        if not isinstance(raw_chain, (list, tuple)):
            raise ValueError(f"{section}.{name} must be an ordered candidate list")
        normalized[name] = [_normalize_candidate(item) for item in raw_chain]
    return normalized


def _normalize_candidate(value: object) -> dict[str, object]:
    if not isinstance(value, Mapping):
        raise ValueError("model recommendation candidate must be an object")
    unknown = set(value) - _CANDIDATE_FIELDS
    missing = _REQUIRED_CANDIDATE_FIELDS - set(value)
    if unknown or missing:
        raise ValueError(
            f"model recommendation candidate fields invalid; missing={sorted(missing)}, unknown={sorted(unknown)}"
        )
    model_alias = _identifier(value.get("model_alias"), "model_alias")
    model_family = _identifier(value.get("model_family"), "model_family")
    raw_providers = value.get("preferred_provider_families")
    if not isinstance(raw_providers, (list, tuple)) or not raw_providers:
        raise ValueError("preferred_provider_families must be a non-empty ordered list")
    providers = [_identifier(item, "preferred_provider_family") for item in raw_providers]
    if len(set(providers)) != len(providers):
        raise ValueError("preferred_provider_families must not contain duplicates")
    reasoning = value.get("reasoning")
    if not isinstance(reasoning, str) or not reasoning.strip() or len(reasoning) > 500 or "\n" in reasoning:
        raise ValueError("reasoning must be one non-empty bounded line")
    effort = value.get("reasoning_effort", "")
    if not isinstance(effort, str) or (effort and not _IDENTIFIER_RE.fullmatch(effort)):
        raise ValueError("reasoning_effort must be an opaque identifier")
    return {
        "model_alias": model_alias,
        "model_family": model_family,
        "preferred_provider_families": providers,
        "reasoning_effort": effort,
        "reasoning": reasoning.strip(),
        "recommendation_source": "user_override",
    }


def _reject_secret_keys(value: object) -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            normalized = str(key).casefold().replace("-", "_")
            if any(marker in normalized for marker in _SECRET_KEY_MARKERS):
                raise ValueError("model recommendation overrides cannot contain secret fields")
            _reject_secret_keys(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_secret_keys(item)


def _identifier(value: object, field: str) -> str:
    if not isinstance(value, str) or not _IDENTIFIER_RE.fullmatch(value):
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _selector(
    category: str,
    role_slot: str,
    domain: str,
    has_explicit: bool,
) -> tuple[str, str]:
    values = (
        ("categories", str(category or "").strip()),
        ("role_suggestions", str(role_slot or "").strip()),
        ("domain_affinities", str(domain or "").strip()),
    )
    selected = [(section, name) for section, name in values if name]
    if len(selected) > 1:
        raise ValueError("category, role_slot, and domain are mutually exclusive")
    if not selected:
        if has_explicit:
            return "", ""
        raise ValueError("one recommendation selector is required")
    section, name = selected[0]
    allowed = {
        "categories": MODEL_CATEGORIES,
        "role_suggestions": HERMES_MODEL_SETUP_ROLE_SLOTS,
        "domain_affinities": MODEL_RECOMMENDATION_DOMAINS,
    }[section]
    if name not in allowed:
        raise ValueError(f"unsupported {section} selector: {name}")
    return section, name


def _catalog_chain(
    catalog: Mapping[str, object],
    section: str,
    name: str,
) -> list[Mapping[str, object]]:
    table = catalog.get(section)
    if not isinstance(table, Mapping):
        raise ValueError(f"malformed model recommendation catalog section: {section}")
    chain = table.get(name)
    if not isinstance(chain, list):
        raise ValueError(f"malformed model recommendation chain: {section}.{name}")
    if not all(isinstance(candidate, Mapping) for candidate in chain):
        raise ValueError(f"malformed model recommendation candidate: {section}.{name}")
    return list(chain)


def _last_resort_chain(catalog: Mapping[str, object]) -> list[Mapping[str, object]]:
    """Return the shared final-attempt chain, or empty when none is configured."""
    table = catalog.get("last_resort")
    if not isinstance(table, Mapping) or "any" not in table:
        return []
    return _catalog_chain(catalog, "last_resort", "any")


def _normalized_active_models(
    models: Iterable[str | Mapping[str, object]],
    owner: str,
) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    for value in models:
        if isinstance(value, str):
            alias = value.strip()
            if alias:
                normalized.append(
                    {"model_alias": alias, "model_id": alias, "provider": "", "provider_family": "", "model_family": ""}
                )
            continue
        if not isinstance(value, Mapping):
            continue
        status = str(value.get("status", "")).strip().casefold()
        if status != "confirmed_active" and value.get("active") is not True:
            continue
        owners = value.get("compatible_owners", value.get("owners", MODEL_RECOMMENDATION_OWNERS))
        if isinstance(owners, str):
            compatible = {owners.strip().casefold()}
        elif isinstance(owners, (list, tuple, set, frozenset)):
            compatible = {str(item).strip().casefold() for item in owners}
        else:
            compatible = set(MODEL_RECOMMENDATION_OWNERS)
        if owner not in compatible:
            continue
        alias = str(value.get("model_alias", value.get("alias", ""))).strip()
        model_id = str(value.get("model_id", value.get("model", alias))).strip()
        provider = str(value.get("provider", "")).strip()
        if not alias:
            alias = model_id.rsplit("/", 1)[-1]
        if not alias or not model_id:
            continue
        normalized.append(
            {
                "model_alias": alias,
                "model_id": model_id,
                "provider": provider,
                "provider_family": str(value.get("provider_family", provider)).strip(),
                "model_family": str(value.get("model_family", value.get("family", ""))).strip(),
            }
        )
    return normalized


def _active_spellings(active: Mapping[str, str]) -> set[str]:
    """Every spelling a confirmed-active model answers to.

    As recorded, unqualified, and — when the provider serves a dated snapshot
    (`gpt-6.2-sol-YYYY-MM-DD`) — the base alias it is a snapshot of, so the
    chain entry `gpt-6.2-sol` still counts the model as available and the
    route keeps the id as served.
    """
    model_id = active["model_id"]
    spellings = {active["model_alias"], model_id, model_id.rsplit("/", 1)[-1]}
    for spelling in tuple(spellings):
        base = dated_snapshot_base(spelling)
        if base:
            spellings.add(base)
    return spellings


def _active_for_candidate(
    candidate: Mapping[str, object],
    active_models: list[dict[str, str]],
    gemini_route: str = "",
) -> dict[str, str] | None:
    alias = str(candidate["model_alias"])
    matches = [active for active in active_models if alias in _active_spellings(active)]
    if not matches:
        return None
    preferred = [str(item) for item in candidate.get("preferred_provider_families", [])]
    if gemini_route == GEMINI_ROUTE_API_KEY:
        # The operator picked the API key over the plan: the key families move
        # ahead of the plan family, everything else keeps its place.
        plan = [item for item in preferred if item in GEMINI_PLAN_PROVIDER_KINDS]
        if plan:
            keys = [item for item in preferred if item in GEMINI_API_KEY_PROVIDER_KINDS]
            rest = [item for item in preferred if item not in plan and item not in keys]
            preferred = keys + plan + rest
    ranks = {provider: index for index, provider in enumerate(preferred)}
    return min(
        matches,
        key=lambda item: (
            ranks.get(item["provider_family"], len(ranks)),
            item["provider_family"],
            item["provider"],
            item["model_id"],
        ),
    )


def _gemini_route_rank(matches: list[dict[str, str]], gemini_route: str):
    """Sort key putting the chosen Google route first when both serve a model.

    Applies only when the matches include both the Google AI Ultra plan and
    a Gemini API key provider; the route is the operator's `gemini_route`
    (empty is the default, the plan). Every other match ranks alike.
    """
    families = {item["provider_family"] for item in matches}
    if not (families & GEMINI_PLAN_PROVIDER_KINDS and families & GEMINI_API_KEY_PROVIDER_KINDS):
        return lambda item: 0
    losing = GEMINI_PLAN_PROVIDER_KINDS if gemini_route == GEMINI_ROUTE_API_KEY else GEMINI_API_KEY_PROVIDER_KINDS
    return lambda item: 1 if item["provider_family"] in losing else 0


def recorded_gemini_route(omh_home: str | Path | None) -> str:
    """The operator's Google route (`plan` / `api_key`) from providers.json, else ``""``.

    The one read every recommendation caller uses, so dispatch, setup,
    advisory and the coding lanes follow the same choice.
    """
    from ..plugin_bundle.omh.hermes_delegation import load_provider_entitlements

    recorded, _status = load_provider_entitlements(omh_home)
    return str((recorded or {}).get("gemini_route", ""))


def _active_for_explicit(
    requested: str,
    active_models: list[dict[str, str]],
    gemini_route: str = "",
) -> dict[str, str] | None:
    # An explicit request for the base alias is met by a confirmed dated
    # snapshot of it; the reverse stays fail-closed — a request pinned to a
    # date is not met by an unpinned base the provider may serve differently.
    matches = [
        active
        for active in active_models
        if requested
        in _active_spellings(active)
        | {f"{active['provider']}/{active['model_id']}" if active["provider"] else ""}
    ]
    if not matches:
        return None
    rank = _gemini_route_rank(matches, gemini_route)
    return min(matches, key=lambda item: (rank(item), item["provider"], item["model_id"], item["model_alias"]))


def _resolved_candidate(
    candidate: Mapping[str, object],
    active: Mapping[str, str],
) -> dict[str, object]:
    return {
        "model_alias": str(candidate["model_alias"]),
        "model_family": str(candidate["model_family"]),
        "provider": active["provider"],
        "provider_family": active["provider_family"],
        "model_id": active["model_id"],
        "reasoning_effort": str(candidate.get("reasoning_effort", "")),
        "reasoning": str(candidate["reasoning"]),
        "recommendation_source": str(candidate["recommendation_source"]),
    }


def _resolved_explicit(active: Mapping[str, str]) -> dict[str, object]:
    return {
        "model_alias": active["model_alias"],
        "model_family": active["model_family"],
        "provider": active["provider"],
        "provider_family": active["provider_family"],
        "model_id": active["model_id"],
        "reasoning_effort": "",
        "reasoning": "Explicit user model selection.",
        "recommendation_source": "explicit_model",
    }


def _projection(owner: str, alias: str, chain: list[dict[str, object]]) -> dict[str, object]:
    if owner == "maestro":
        return {
            "kind": "maestro_ordered_chain",
            "chain": [deepcopy(entry) for entry in chain],
        }
    selected = chain[0]
    provider = str(selected["provider"])
    model_id = str(selected["model_id"])
    binding = model_id if "/" in model_id else f"{provider}/{model_id}" if provider else model_id
    return {
        "kind": "hermes_native_binding",
        "alias": alias,
        "provider": provider,
        "model_id": model_id,
        "binding": binding,
        "apply_state": "approval_required",
    }


def _resolution_payload(
    *,
    owner: str,
    selector_section: str,
    selector_name: str,
    status: str,
    source: str,
    selected: dict[str, object] | None,
    projection: dict[str, object] | None,
    requested_model: str,
    available_chain: list[str],
    inactive_candidates: list[str],
) -> dict[str, object]:
    return {
        "schema_version": MODEL_RECOMMENDATION_RESOLUTION_SCHEMA_VERSION,
        "status": status,
        "owner": owner,
        "selector": {"surface": selector_section, "name": selector_name},
        "source": source,
        "requested_model": requested_model,
        "selected": selected,
        "projection": projection,
        "available_chain": available_chain,
        "inactive_candidates": inactive_candidates,
        "setup_can_continue": True,
        "claim_boundary": (
            "Recommendation resolution uses caller-confirmed local metadata only. It is not provider "
            "availability, entitlement, credential, dispatch, or execution evidence."
        ),
    }


# Importing the established vocabularies is intentional: this foundation may
# consume them but cannot extend them. Keep the name live for static checkers.
assert MODEL_ROLES
