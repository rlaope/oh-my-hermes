"""Per-category execution protocols and model-family micro-hints for delegated children.

Owned once by the standalone stdlib-only bundle. Separate from:
- ``omh.delegation-protocol`` (universal goal echo, verification stop, review blocker cap)
- ``omh.child-calibration`` (model-family high-effort calibration)

This section renders ONLY for a ``delegate_task`` child (``platform == "subagent"``)
whose session is bound to an OMH mixture category via ``subagent_start`` (through
``omh_delegate_route`` provenance, ``omh_dag`` node binding, or ``delegation.backend: omh``)
and is not running under a custom identity prompt. Non-child sessions and unrouted
children receive ``""`` so their prompt and section budget are untouched.

Measured A/B (2026-12-13, subscription ``claude-proxy``, 19 categories x 1 task each):
- ``claude-sonnet-5-5``: rubric 52/61 -> 60/61 (+13.2pp), full pass 12/19 -> 18/19,
  avg latency 11.25s -> 10.92s (-3.0%), avg output tokens 1316 -> 1234 (-6.2%).
- ``claude-haiku-5-5``: rubric 49/61 -> 55/61 (+9.9pp), full pass 11/19 -> 14/19,
  avg output tokens 1410 -> 1323 (-6.2%), avg latency 7.36s -> 7.80s (+6.1%).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from .calibration import calibration_entry_for_model
from .delegation_ledger import child_category_for_session
from .delegation_protocol import CHILD_PLATFORM
from .hermes_delegation import canonical_mixture_category

CATEGORY_PROTOCOL_SECTION_ID: Final[str] = "omh.category-protocol"

# 1:1 parity with `HERMES_MIXTURE_CATEGORY_CHAINS` (pinned by `tests/test_category_protocol.py`).
# Each protocol is kept to 25-45 tokens with explicit density discipline so quality rises
# without inflating output tokens or wall-clock latency.
CATEGORY_PROTOCOLS: Final[dict[str, str]] = {
    "ultrabrain": (
        "Category protocol (ultrabrain): test two competing hypotheses or designs briefly, state the "
        "exact counterexample that rules out the weaker one, cite concrete file:line or command "
        "evidence, and keep the reasoning tight."
    ),
    "deep": (
        "Category protocol (deep): trace the exact root path before editing, apply the smallest "
        "surgical fix inside scope with no speculative refactoring, and cite the concrete verification "
        "command and output."
    ),
    "architect": (
        "Category protocol (architect): open with the recommended design in one short block, then "
        "list invariants, key failure modes, one rejected alternative with its trade-off, and every "
        "affected caller or contract concisely."
    ),
    "unspecified-high": (
        "Category protocol (unspecified-high): check callers and contracts before editing, flag "
        "unverified assumptions in one short line, and keep both diff and report scoped to the task."
    ),
    "unspecified-low": (
        "Category protocol (unspecified-low): take the direct path with no extra abstractions or "
        "alternatives, keep the diff minimal, and reply briefly."
    ),
    "quick": (
        "Category protocol (quick): touch only the named files or queries, skip unrelated cleanup, "
        "and reply in a few lines with the exact file or output reference."
    ),
    "writing": (
        "Category protocol (writing): lead with the conclusion, match the requested tone and length, "
        "cut filler and AI clichés, and include only facts, paths, or numbers from verified sources."
    ),
    "visual-engineering": (
        "Category protocol (visual-engineering): check spacing, contrast, and interactive/focus states "
        "from real rendered output (DOM, metrics, or screenshot), and state plainly when live "
        "rendering could not be observed. Keep the report concise."
    ),
    "artistry": (
        "Category protocol (artistry): pick one cohesive visual or narrative direction instead of "
        "multiple templates, state composition and hierarchy choices crisply, and note any constraint "
        "you could not render directly."
    ),
    "capable": (
        "Category protocol (capable): follow existing repo conventions and immediate caller contracts, "
        "avoid extra classes or abstractions, and name one targeted verification check."
    ),
    "simple-work": (
        "Category protocol (simple-work): make the exact requested edit only, leave surrounding code "
        "untouched, and answer in under five short lines."
    ),
    "deep-work": (
        "Category protocol (deep-work): fix interfaces and invariants before editing, verify every "
        "numbered requirement and boundary case, and avoid scope drift."
    ),
    "google-search": (
        "Category protocol (google-search): prefer primary official docs, cite exact URLs, versions, "
        "and dates for every claim, and mark missing facts as unverified instead of guessing."
    ),
    "x-search": (
        "Category protocol (x-search): separate primary posts from reposts or commentary, cite exact "
        "handles, dates, and post IDs or URLs, and mark unconfirmed claims clearly."
    ),
    "review-deep": (
        "Category protocol (review-deep): report only concrete bugs (broken invariants, boundary "
        "inputs, races, error leaks) with the triggering input and file:line; omit style nits and "
        "speculation."
    ),
    "swarm": (
        "Category protocol (swarm): process only your assigned slice, leave other items untouched, "
        "and output strictly the requested schema with zero extra prose."
    ),
    "forensics": (
        "Category protocol (forensics): treat early log warnings as suspects, rule out red herrings "
        "with evidence, isolate the proven root cause with exact file:line or trace, and keep the "
        "report crisp."
    ),
    "synthesize": (
        "Category protocol (synthesize): lead with the decision, deduplicate overlapping reports, "
        "flag source contradictions explicitly rather than averaging them, and tag each point with "
        "its source id."
    ),
    "review-wide": (
        "Category protocol (review-wide): check callers, tests, schemas, and docs outside the diff "
        "for contract breaks and drift; cite the diff line plus each affected caller or doc concisely."
    ),
}

# Short single-sentence overlays only where a category and model family have a known cross-failure mode.
CATEGORY_FAMILY_HINTS: Final[dict[tuple[str, str], str]] = {
    ("review-deep", "gemini"): "Cite only lines and symbols read in this run; never infer a bug or path from memory.",
    ("review-wide", "gemini"): "Cite only lines and symbols read in this run; never infer a bug or path from memory.",
    ("forensics", "gemini"): "Cite only lines and symbols read in this run; never infer a root cause from memory.",
    ("review-deep", "claude"): "Keep findings to concrete failure paths; drop hypothetical edge cases that real callers cannot trigger.",
    ("review-wide", "claude"): "Keep findings to concrete contract breaks; drop speculative cleanup outside affected callers or docs.",
    ("quick", "claude"): "Act on the first clear match; do not broaden the search or narrate alternatives.",
    ("simple-work", "claude"): "Act on the first clear match; keep the response to a few lines with zero filler.",
    ("swarm", "claude"): "Output only the requested slice in the exact schema with no surrounding narrative.",
    ("quick", "gpt"): "Act on the first clear match; do not broaden the search or narrate alternatives.",
    ("simple-work", "gpt"): "Act on the first clear match; keep the response to a few lines with zero filler.",
    ("swarm", "gpt"): "Output only the requested slice in the exact schema with no surrounding narrative.",
    ("quick", "kimi"): "Act on the first clear match; do not enumerate alternatives.",
    ("simple-work", "kimi"): "Act on the first clear match; do not enumerate alternatives.",
    ("swarm", "kimi"): "Output only the requested slice in the exact schema with no extra prose.",
    ("deep", "grok"): "Trace the full failure path before editing; do not patch the first symptom you see.",
    ("ultrabrain", "grok"): "Trace the full invariant and counterexample before committing to an answer.",
    ("forensics", "grok"): "Verify the full failure chain before concluding; do not blame the first noisy log line.",
    ("google-search", "gemini"): "Quote only URLs, dates, and versions present in the retrieved text; mark gaps as unverified.",
    ("x-search", "gemini"): "Quote only handles, dates, and IDs present in the retrieved posts; mark gaps as unverified.",
}


def category_protocol_for(category: object, model: str = "") -> str:
    """Return the category execution protocol (plus any family micro-hint), or ``""`` for unknown categories."""
    canonical = canonical_mixture_category(category)
    if not canonical:
        return ""
    base = CATEGORY_PROTOCOLS.get(canonical, "")
    if not base:
        return ""
    if not model:
        return base
    family = calibration_entry_for_model(model)[0]
    hint = CATEGORY_FAMILY_HINTS.get((canonical, family), "")
    return f"{base} {hint}" if hint else base


CATEGORY_PROTOCOL_SECTION_MAX_CHARS: Final[int] = max(
    len(base) + (len(hint) + 1 if hint else 0)
    for cat, base in CATEGORY_PROTOCOLS.items()
    for hint in ("", *(h for (hcat, _fam), h in CATEGORY_FAMILY_HINTS.items() if hcat == cat))
)


def category_protocol_section(session_info: object) -> str:
    """Render the routed category's execution protocol for a delegated child, else ``""``."""
    if not isinstance(session_info, Mapping) or session_info.get("platform") != CHILD_PLATFORM:
        return ""
    session_id = str(session_info.get("session_id", "") or "").strip()
    if not session_id:
        return ""
    category = child_category_for_session(session_id, omh_home=session_info.get("omh_home"))
    if not category:
        return ""
    return category_protocol_for(category, str(session_info.get("model", "") or ""))
