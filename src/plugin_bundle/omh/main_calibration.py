"""Model-matched execution guidance for a main session, separate from child blocks."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from .calibration import _calibration_family
from .delegation_protocol import CHILD_PLATFORM
from .local_runtime import is_local_profile_active

MAIN_SESSION_EXECUTION_CALIBRATIONS: Final[dict[str, str]] = {
    "claude": (
        "Claude execution calibration: answer simple questions and follow-ups already settled in "
        "this conversation directly from context without re-reading unchanged files, re-running "
        "equivalent searches, or loading skills. Re-check files or tools only when required facts "
        "are missing, files may have changed, or the user asks for fresh verification. Once the "
        "deciding fact is in view, stop searching and answer or act directly."
    ),
    "kimi": (
        "Kimi execution calibration: Decide minor choices (names, defaults, equivalent "
        "approaches) yourself and note them; ask only before irreversible or "
        "externally visible actions, or when a missing fact changes the outcome. "
        "Once the deciding fact is in view, pick one approach and reopen it only on "
        "contradicting evidence. When the next step is obvious, call the tool "
        "instead of describing it. Explain or check means answer or report; build, "
        "fix, or change means do the work, never edits nobody asked for. Stop "
        "searching when sources agree; repeat no identical call more than twice."
    ),
}

# Local-runtime main-session calibrations: rendered once at session start ONLY
# when the session runs on a local provider/endpoint/model (`local_profile`).
# Cloud sessions stay unchanged so existing cloud behavior stays byte-stable.
LOCAL_MAIN_EXECUTION_CALIBRATIONS: Final[dict[str, str]] = {
    "qwen": (
        "Local execution calibration: keep steps focused and file-scoped, call the next "
        "obvious tool directly, rely on observed tool output to recover from errors, and "
        "stop after one passing verification check."
    ),
    "deepseek": (
        "Local execution calibration: put your final answer in visible text rather than "
        "only in reasoning, edit with exact literal matches, write any requested JSON "
        "answer file as one object whose top-level keys are the task's own field names "
        "(such as `locations`) rather than a wrapper key of your own, verify once with "
        "the repo check command, and stop."
    ),
    "glm": (
        "Local execution calibration: keep edits narrow and literal, use tool calls "
        "directly once the target file is known, verify once against observed output, "
        "and stop."
    ),
    "gemma": (
        "Local execution calibration: invoke tools through the native function interface "
        "rather than writing markup in prose, keep structured JSON outputs as objects with "
        "the exact requested keys, edit narrowly, verify once, and stop."
    ),
    "devstral": (
        "Local execution calibration: work in focused file-scoped edits with exact "
        "schema arguments, prove the change with one repository check command, and stop."
    ),
    "codestral": (
        "Local execution calibration: keep edits file-scoped and concrete, verify once "
        "with the repository check command, and stop."
    ),
    "gpt-oss": (
        "Local execution calibration: place the final answer in visible text rather than "
        "only in reasoning, run short checks synchronously instead of background polling, "
        "act once evidence settles the step, verify once, and stop."
    ),
    "llama": (
        "Local execution calibration: take one explicit tool step at a time, avoid "
        "repeating identical failed calls, verify once against observed output, and stop."
    ),
    "phi": (
        "Local execution calibration: keep each step small and explicit within context, "
        "report missing facts instead of guessing, verify once, and stop."
    ),
    "nemotron": (
        "Local execution calibration: keep reasoning separate from tool arguments, act "
        "once evidence settles the step, verify once, and stop."
    ),
    "mimo": (
        "Local execution calibration: read only the files the task needs, write any "
        "requested JSON answer file as one object whose top-level keys are the task's "
        "own field names (such as `locations`), never a bare list, verify once, and stop."
    ),
    "generic": (
        "Local execution calibration: read only the files needed, make surgical edits, "
        "verify once with observed tool output, and stop."
    ),
}

MAIN_CALIBRATION_SECTION_ID: Final[str] = "omh.main-calibration"
# The host refuses oversized sections rather than truncating them.
MAIN_CALIBRATION_SECTION_MAX_CHARS: Final[int] = max(
    max(len(text) for text in MAIN_SESSION_EXECUTION_CALIBRATIONS.values()),
    max(len(text) for text in LOCAL_MAIN_EXECUTION_CALIBRATIONS.values()),
)


def main_calibration_section(session_info: object) -> str:
    """Render a per-family execution block for the main session, once at session start.

    Hermes renders plugin sections once per session, so this costs nothing per
    turn. Children get their own block from ``child_calibration``; this one
    renders nothing for them. Cloud sessions render only entries in
    ``MAIN_SESSION_EXECUTION_CALIBRATIONS`` (currently ``claude`` and ``kimi``); local-runtime
    sessions additionally receive a concise local-family block from
    ``LOCAL_MAIN_EXECUTION_CALIBRATIONS``.
    """
    if not isinstance(session_info, Mapping) or session_info.get("platform") == CHILD_PLATFORM:
        return ""
    model = str(session_info.get("model", "") or "")
    family = _calibration_family(model)
    cloud_block = MAIN_SESSION_EXECUTION_CALIBRATIONS.get(family, "")
    if cloud_block:
        return cloud_block
    if not model:
        return ""
    if is_local_profile_active(
        session_info.get("hermes_home"),
        model=model,
        provider=session_info.get("provider"),
        base_url=session_info.get("base_url"),
    ):
        return LOCAL_MAIN_EXECUTION_CALIBRATIONS.get(family, LOCAL_MAIN_EXECUTION_CALIBRATIONS["generic"])
    return ""
