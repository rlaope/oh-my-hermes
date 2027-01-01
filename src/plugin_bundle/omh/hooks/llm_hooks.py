from __future__ import annotations

from ..text_fold import routing_text_scope
from .. import cron_sweep, main_session, persistent_worker, runtime_paths

from collections import Counter
from collections.abc import Iterator, Mapping
import errno
from datetime import datetime, timezone
import hashlib
from importlib.util import find_spec
from pathlib import Path
import re
import sqlite3
import sys
import threading
from typing import NamedTuple

from ..awareness import (
    AWARENESS_MEMORY_SENTENCE,
    awareness_context_match_degradation,
    awareness_context_matches_message,
    awareness_route_hint,
    awareness_route_hint_context_from_payload,
    capability_family_verdict,
    capability_off_block,
    route_hint_for_installed_skills,
    route_hint_without_disabled_skills,
    route_hint_without_engine_workflows,
    SEARCH_HELPER_LOAD_SENTENCE,
    search_helper_hint,
)
from ..memory_admission import read_project_memory_policy
from ..metadata import MEMORY_PROVIDER_NAME
from ..codegraph_hint import pre_edit_hint
from .. import card_contract, change_checks, codegraph_context, run_reliability
from ..work_resume import resume_hint
from ..console_choices import CONSOLE_CHOICES_LINE, console_choices_line, visuals_line
from ..context_brief import build_context_brief
from ..degradation import (
    COMPONENT_CAPABILITY_POLICY_READ,
    COMPONENT_LOCALIZED_ROUTING_TEXT,
    COMPONENT_RUNTIME_STATUS_READ,
    degradation_payload,
    safe_error_type,
    runtime_binding_degradation,
)
from ..active_workflow_context import (
    ACTIVE_WORKFLOW_ENDED_LINE,
    ACTIVE_WORKFLOW_HEAD,
    ActiveWorkflowContext,
    active_workflow_context,
    render_active_workflow_context,
)
from ..approval_bypass import record_approval_bypass
from ..awareness_delivery import claim_route_guidance_delivery, record_awareness_delivery
from ..context_budget_plan import context_budget_continuation, render_context_budget
from ..dag_define_gate import note_turn as note_dag_define_turn
from ..dag_define_gate import starts_dag_run
from ..dag_open_run_nudge import open_run_line
from ..hermes_session_commands import host_command_turn, host_context_removed, person_request_text
from ..host_context import record_active_main_agent_model
from ..host_observation import observe_plugin_hook_call
from ..capability_off import read_disabled_family_ids, skill_families_for
from ..owner_preference_record import setup_profile_owner
from ..installed_skills import (
    hermes_loadable_skill_names,
    hermes_session_tool_names,
    routable_skill_names,
    session_can_load_skills,
)
from ..kanban_board_reader import conversation_session_ids, kanban_db_path, read_kanban_lanes
from ..kanban_lifecycle import start_worker_card, worker_lineage_context_line
from ..native_todo import held_native_write_note
from ..named_owner_choice import clear_turn_owners, note_turn_owners
from ..local_runtime import read_local_runtime_posture
from ..next_prompt import INSTRUCTION, MODE_HERMES, saved_mode, wants_instruction
from ..omher_surface import media_instruction, omher_turn
from ..user_owner_ids import configured_owner_ids
from ..omh_roles import extract_role_marker, role_context_payload
from ..plan_follow_on import DAG_ULW, acceptance_line, plan_turn_line
from ..plain_question_cues import plain_question, session_followup_question
from ..reference_regions import executable_routing_text
from ..omh_identities import (
    extract_identity_marker,
    identity_catalog_context,
    identity_context_payload,
    bound_identity,
)
from ..runtime_reader import read_omh_activity, read_omh_hud, read_omh_status
from ..defect_fix_method import METHOD_BLOCK, asks_to_fix_code, claim_method_block
from ..skill_shortlist import (
    decided_candidates,
    declines_skills,
    profile_suggestions,
    claim_candidate_line,
    decided_skill_line,
    skill_candidate_line,
    skill_candidates_for_turn,
)
from .session_attendance import note_session_platform
from .verify_hooks import clear_round_end_answer
from ..consistency_trigger import note_turn_posture
from ..test_expectation_check import note_request as note_test_request
from ..local_session_status import note_request as note_local_request
from .nudge_budget import session_is_delegated, take_settlement
from ..remote_wait_nudge import failed_wait_context
from ..jev_consent import LOCAL_ATTENDED_PLATFORMS, MESSAGING_ATTENDED_PLATFORMS
from ..messenger_gate import GATED_PLATFORMS, session_room_key
from ..messenger_judgement import turn_instruction
from ..jev_consent import clear_turn as clear_jev_turn
from ..jev_consent import note_turn as note_jev_turn
from ..todo_reconciliation import (
    continuation_claim_without_resume,
    todo_reminder_reading,
)
from .. import turn_budget
from ..turn_authorship import host_synthesized_turn
from ..status_board_reader import (
    last_running_work_board_fingerprint,
    read_running_work_board,
    record_running_work_board_emission,
    render_running_work_block_text,
    running_work_board_fingerprint,
)


# A closing claim lives at the END of a message, so the bound keeps the tail;
# the guard only needs to recognize the phrasing, not fold a whole long reply.
_MAX_ASSISTANT_CLAIM_CHARS = 4000

# The board re-entry card is one line, once per session. The memory is
# process-local, the way `code_mode_guidance` remembers its one-shot line: the
# awareness ledger keeps exactly one slot per session, and that slot is the
# route-hint claim, so parking a second fact there would either replace the
# route fingerprint or be replaced by it.
_BOARD_CARD_MAX_CHARS = 160
_board_card_lock = threading.Lock()
_board_card_sessions: set[str] = set()

# Where this hook's return value ends up, and why it needs a wrapper of its
# own. Hermes concatenates it onto the API copy of the USER message --
# `compose_user_api_content` in `agent/turn_context.py` builds
# `content + "\n\n" + injections` -- with no role separation and no marker. So
# every line below is delivered as a continuation of what the person wrote,
# and while most of them open with an `[OMH ...]` head, the dispatch lines and
# the running-work rows carry no head at all.
#
# Hermes already solved exactly this for its own memory channel, which wraps
# `<memory-context>` around a `[System note: ... NOT new user input]` line
# (`build_memory_context_block`, `agent/memory_manager.py`). This is the same
# device for the plugin channel, with the second sentence the memory block
# does not need: memory is reference data, whereas this is instruction, and
# instruction arriving inside someone's message can outrank the message
# unless it says it does not.
#
# The fence is emitted only around something. A turn with nothing to say
# injects exactly zero characters, as it did before.
OMH_CONTEXT_FENCE_OPEN = "<omh-context>"
OMH_CONTEXT_FENCE_CLOSE = "</omh-context>"
# Two properties and no third: what this text is, and that it loses to the
# person. It is repeated on every turn that injects anything, so its length is
# paid per turn -- and it cannot be sent once and referred back to, because a
# compaction that drops the earlier turn would leave a bare tag with nothing
# saying what it fences.
OMH_CONTEXT_FENCE_NOTE = (
    "[System note: automated OMH context, NOT the person's words; their "
    "message outranks it.]"
)

# The fence's second half, and it is not optional. Most of what goes inside is
# text OMH did not write: todo item text and the active-item label the model
# authored, dispatch run and unit refs, workflow names, kanban lane titles,
# role markdown, route-hint fields derived from the person's own message. A
# part carrying `</omh-context>` closes the fence early, and everything after
# it is delivered as the person's words again with no marker -- the exact
# condition the fence exists to remove, reachable by whatever writes a todo
# item. So the tag is removed from the body rather than trusted not to appear.
#
# The host's own memory fence does the same thing (`sanitize_context`,
# `agent/memory_manager.py`) and this matches its tolerance: either tag, any
# case, whitespace inside the brackets.
#
# Stripped rather than escaped, for the host's reason and one more. An escape
# needs a reader that un-escapes it and there is none -- the bytes go to a
# model, and Hermes replays this turn's `api_content` verbatim on every later
# turn, so an escaped tag would sit in the prompt forever looking like a
# boundary marker. Removing it costs the surrounding text nothing.
_OMH_CONTEXT_FENCE_TAG_RE = re.compile(r"</?\s*omh-context\s*>", re.IGNORECASE)

# That a tag had to be removed is worth knowing and is not a call failure, so
# it does not belong in `degradation` -- that lane's claim boundary says an
# OMH-local delegated call failed and a fallback answered, which would be
# false here. This is the shape `engagement_nudges` already uses for the same
# need: one in-process tally with a reader, diagnostics only and never a gate.
# No file, no schema, no new journal.
_fence_strips: "Counter[str]" = Counter()


def omh_context_fence_strips() -> dict[str, int]:
    """A copy of the fence-tag strip tally, by tag. Diagnostics, never a gate."""
    return dict(_fence_strips)


def reset_omh_context_fence_strips() -> None:
    """Test seam: forget the strip tally."""
    _fence_strips.clear()


def _strip_fence_tags(part: str) -> str:
    """Remove any `omh-context` tag a part carries, counting what was removed."""
    cleaned, removed = _OMH_CONTEXT_FENCE_TAG_RE.subn("", part)
    if removed:
        _fence_strips["omh_context_tag"] += removed
    return cleaned


def fence_omh_context(parts: list[str]) -> str:
    """Join this turn's context parts inside the OMH fence, or return ``""``.

    Everything goes inside, including the parts that carry no `[OMH ...]`
    head: the point of the fence is that the boundary is structural rather
    than a convention each producer has to remember. For the same reason the
    body is sanitized here and not by each producer -- a new part added
    upstream is covered without its author knowing this exists.

    A part that carried no tag is unchanged byte for byte, and a turn with
    nothing to say is still exactly zero characters.
    """
    body = "\n\n".join(_strip_fence_tags(part) for part in parts if part)
    if not body.strip():
        return ""
    return (
        f"{OMH_CONTEXT_FENCE_OPEN}\n{OMH_CONTEXT_FENCE_NOTE}\n\n"
        f"{body}\n{OMH_CONTEXT_FENCE_CLOSE}"
    )


def _token_metadata_from_kwargs(kwargs: dict) -> dict[str, object]:
    keys = (
        "tokens_remaining",
        "token_budget",
        "input_tokens",
        "output_tokens",
        "context_remaining_percent",
    )
    return {key: kwargs[key] for key in keys if kwargs.get(key) is not None}


def _record_delivery(
    *,
    delivered: bool,
    route_hint: bool,
    context_chars: int,
    omh_home: str | None,
    session_id: str = "",
    route_fingerprint: str = "",
) -> None:
    """Note that this hook ran. Never let bookkeeping break the hook itself."""
    try:
        record_awareness_delivery(
            delivered=delivered,
            route_hint=route_hint,
            context_chars=context_chars,
            observed_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            omh_home=omh_home or "",
            session_id=session_id,
            route_fingerprint=route_fingerprint,
        )
    except (OSError, ValueError, TypeError):
        return


# The primer is the one part of this hook's output that never depends on the
# turn, so on a host that offers `register_system_prompt_section` (Hermes
# 0.20.2, tag v2026.8.16) it lives in the system prompt instead: rendered once
# per new session, frozen there, and rendered again at a compaction boundary.
# In the user message it went out on the first turn and again after any
# compaction that dropped it, and it sat behind the fence's "NOT the person's
# words" note rather than where the host puts standing guidance.
#
# The host renders the callable, then may still skip the text: over
# `max_chars`, empty, or past the 8,000-char budget shared by every plugin's
# sections. The first two are checked here before the session is recorded.
# The shared budget cannot be seen from here, and the host spends it in
# sorted-id order (`render_system_prompt_sections`), so a plugin whose section
# id sorts before `omh.awareness` is charged first. A session that loses it
# gets no primer; the host logs a warning when that happens.
#
# Every prompt the host builds renders the callable, not only a live
# session's: `hermes prompt-size` builds an inspection agent, and a routed
# background-review fork builds its own prompt. Both now carry the primer.
# A render alone is not counted as a delivery: the first `pre_llm_call` that
# leaves the primer to a trusted session's section is
# (`_claim_section_delivery`), and the prompt-size build runs none.
#
# A session without a trusted record keeps the per-turn primer, and can then
# carry it twice, once in each place. It never carries it zero times, with
# one stated exception: a section the host drops past the shared budget
# above. The cases:
# - an older host, or a section the host refused;
# - a resume after a restart, where the host restores the section from the
#   persisted prompt without calling this;
# - a legacy compaction that rotates the session id: the host rebuilds the
#   prompt (`_rebuild_system_prompt_at_boundary`) before it assigns the new id
#   (`agent.session_id = new_session_id` in `conversation_compression.py`), so
#   the render records the old id and the next turn runs under the new one;
# - a session whose record was never confirmed by its own first turn (below);
# - an id evicted past `_AWARENESS_SECTION_SESSION_CAP`.
AWARENESS_SECTION_ID = "omh.awareness"
# The host's per-section ceiling (`MAX_SYSTEM_PROMPT_SECTION_CHARS`). The
# primer's own budget is `AWARENESS_PRIMER_CONTEXT_CHAR_LIMIT` (`turn_budget.py`),
# far below it.
AWARENESS_SECTION_MAX_CHARS = 4000
# A render alone does not prove the session's own prompt carries the
# section. A routed background-review fork builds its own prompt under the
# PARENT's id (`review_agent.session_id = agent.session_id`,
# `agent/background_review.py`), so a parent resumed after a restart --
# restored without the section -- would be recorded by its first review and
# lose the per-turn primer. A record is therefore trusted only when the
# session's own first turn follows it: Hermes builds that turn's prompt
# (`restore_or_build_system_prompt`, `agent/turn_context.py`) before it runs
# `pre_llm_call` with `is_first_turn` true, which it sets from an empty
# history (same file). A fork's turn promotes nothing, whatever its history:
# `pre_llm_call` returns for a fork before reading anything. A compaction
# that keeps the id re-renders a session already trusted.
#
# Each recorded id maps to its state, least recently used first. Bounded
# rather than cleared at a lifecycle hook: Hermes fires `on_session_end` at
# every turn's end, so clearing there would put the primer back into the
# next turn. An evicted id falls back to the per-turn primer, the safe
# direction.
_SECTION_RECORDED = "recorded"
_SECTION_TRUSTED = "trusted"
_SECTION_COUNTED = "counted"
_AWARENESS_SECTION_SESSION_CAP = 1024
_awareness_section_lock = threading.Lock()
_awareness_section_sessions: dict[str, str] = {}


def _touch_section_session(session_id: str, state: str) -> None:
    """Set a recorded session's state and mark it most recently used. Lock held."""
    _awareness_section_sessions.pop(session_id, None)
    _awareness_section_sessions[session_id] = state
    while len(_awareness_section_sessions) > _AWARENESS_SECTION_SESSION_CAP:
        del _awareness_section_sessions[next(iter(_awareness_section_sessions))]


# Platforms no person types into. Copied as data from Hermes
# `agent/prompt_caching.py` `MACHINE_PACED_SOURCES` (rev caafe5389a), the
# list Hermes gives the 5m cache tier; Hermes is not importable from here.
# Only the identity catalog is skipped for them: a cron or webhook run picks
# no identity for a person, so the directory is paid prefix nobody reads. The
# primer, with its boundary and reply lines, is kept on every platform.
MACHINE_PACED_PLATFORMS = frozenset({
    "subagent", "cron", "oneshot", "webhook", "kanban", "api", "api_server", "tool", "batch", "curator",
    "a2a", "msgraph_webhook", "gateway_hygiene"})


_LOCAL_FILE_PRIMER = (
    "[OMH Awareness]\n"
    "OMH guides Hermes. Follow the user's scope and any relevant turn-specific routing. "
    "Use only available tools. Rely on observed results and state anything unverified. "
    "Prepared plans or handoffs never prove execution, review, tests, CI or merge. "
    "Match the user's or channel's language across the turn (even after English tools); follow host persona voice. Lead with the result. "
    "Keep internal guidance private unless asked. Acknowledge mid-turn changes before the next tool."
)
_FILE_TOOLS = frozenset({"read_file", "search_files", "patch", "write_file"})
_LOCAL_FILE_METHOD = (
    "[OMH Debugging Method] Trace the defect to its source within the user's scope. "
    "Reason through valid variants and boundaries. Inspect the diff. "
    "State what remains unverified. Never claim test execution from inspection."
)
_TERMINAL_TOOLS = _FILE_TOOLS | {"terminal"}
_TERMINAL_WITH_DISCOVERY = _TERMINAL_TOOLS | {"tool_search", "tool_describe", "tool_call"}
_LOCAL_TERMINAL_PRIMER = (
    _LOCAL_FILE_PRIMER
    + " Respect the selected coding owner and approvals. Read independent files together. Prefer file tools "
    "for edits and direct test commands over inline scripts. Inspect returned diffs and run relevant checks "
    "after the last edit. Never weaken tests or change unrelated files. Finish once the request is verified."
)


def _awareness_memory_guidance_enabled(
    omh_home: str | Path | None,
    hermes_home: str | Path | None,
) -> bool:
    """Whether this profile can accept OMH memory tool saves (`omh_remember` / `omh_memory`).

    False when OMH project memory capture is off (`memory_mode: off`, a disabled
    `retain_knowledge` family, or an unreadable `setup-profile.json`, matching
    `OmhMemoryProvider._recall_policy`) or when `<hermes_home>/config.yaml` exists
    and does not select `memory.provider: omh` (another or unset provider registers
    no `omh_remember` tool and publishes no session lens for `omh_memory(capture)`).
    When `config.yaml` does not exist yet (e.g., an isolated test home), project
    memory policy alone decides.
    """
    try:
        resolved_omh, resolved_hermes = runtime_paths.resolve_homes(omh_home, hermes_home)
    except (runtime_paths.RuntimeBindingError, OSError, ValueError):
        return False
    try:
        policy = read_project_memory_policy(resolved_omh)
    except (OSError, ValueError, RecursionError):
        return False
    if not bool(policy.get("capture_enabled", True)):
        return False
    config_path = resolved_hermes / "config.yaml"
    if config_path.is_symlink():
        return False
    try:
        config_text = config_path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return True
    except (OSError, UnicodeDecodeError):
        return False
    try:
        provider = runtime_paths.config_scalar_text(config_text, ("memory", "provider"))
    except runtime_paths.RuntimeBindingError:
        return False
    return (provider or "").strip().lower() == MEMORY_PROVIDER_NAME


def _primer_for_profile(
    primer: str,
    omh_home: str | Path | None,
    hermes_home: str | Path | None,
) -> str:
    if _awareness_memory_guidance_enabled(omh_home, hermes_home):
        return primer
    return primer.replace(f" {AWARENESS_MEMORY_SENTENCE}", "")


def awareness_system_prompt_section(session_info: object) -> str:
    """The primer, for Hermes to freeze into a new session's system prompt.

    Human-paced sessions also carry a bounded identity directory from their
    bound store; children and other machine-paced sessions carry the primer
    alone. Record primer delivery by session id.
    """
    session_id = str(session_info.get("session_id") or "") if isinstance(session_info, Mapping) else ""
    info = session_info if isinstance(session_info, Mapping) else {}
    # Hermes freezes this section once. Never rewrite the system prompt on a
    # later request or infer a session's tool inventory from a single call.
    tools = (hermes_session_tool_names(info.get("tool_names"), session_id=session_id)
             if session_id and info.get("platform") == "cli" else None)
    normal = turn_budget.render("primer")
    primer = _primer_for_profile(normal, info.get("omh_home"), info.get("hermes_home"))
    if tools and len(normal) <= AWARENESS_SECTION_MAX_CHARS:
        # Hermes can expose deferred tools through its discovery trio. Match
        # only complete inventories and keep the file-only turn rules separate.
        if tools in (_TERMINAL_TOOLS, _TERMINAL_WITH_DISCOVERY) and _lean_local_profile(info):
            primer = _LOCAL_TERMINAL_PRIMER
            if tools == _TERMINAL_WITH_DISCOVERY:
                primer += " Use tool_search only if a needed tool is missing."
        elif {"read_file", "patch"} <= tools and _lean_file_only_turn(tools, info):
            primer = _LOCAL_FILE_PRIMER
    if str(info.get("platform") or "").strip().lower() not in MACHINE_PACED_PLATFORMS:
        try:
            store, _ = runtime_paths.resolve_homes(info.get("omh_home"), info.get("hermes_home"))
            # Shorter instructions never widen the identity directory.
            available = max(0, AWARENESS_SECTION_MAX_CHARS - len(normal) - 2)
            identity_catalog = identity_catalog_context(store, max_chars=available)
        except runtime_paths.RuntimeBindingError:
            identity_catalog = ""
        if identity_catalog:
            primer += "\n\n" + identity_catalog
    if session_id and 0 < len(primer.strip()) <= AWARENESS_SECTION_MAX_CHARS:
        with _awareness_section_lock:
            state = _awareness_section_sessions.get(session_id, _SECTION_RECORDED)
            _touch_section_session(session_id, state)
    return primer


def _awareness_section_carries_primer(session_id: str, *, is_first_turn: bool) -> bool:
    """Whether this session's own prompt carries the section.

    The session's first turn promotes a record made before it; nothing else does.
    """
    with _awareness_section_lock:
        state = _awareness_section_sessions.get(session_id) if session_id else None
        if state is None:
            return False
        if state == _SECTION_RECORDED:
            if not is_first_turn:
                return False
            state = _SECTION_TRUSTED
        _touch_section_session(session_id, state)
        return True


def _claim_section_delivery(session_id: str) -> bool:
    """True once per trusted session: the turn that counts its section delivery."""
    with _awareness_section_lock:
        if _awareness_section_sessions.get(session_id) != _SECTION_TRUSTED:
            return False
        _awareness_section_sessions[session_id] = _SECTION_COUNTED
        return True


def _reset_awareness_section_state() -> None:
    """Test seam: forget which sessions rendered the awareness section."""
    with _awareness_section_lock:
        _awareness_section_sessions.clear()


class _ReplayedContext(NamedTuple):
    primer: bool
    workflow: str


def _replayed_context(conversation_history: object, *, primer: str = "") -> _ReplayedContext:
    """Check the requested reminders and newest workflow together in one backwards pass.

    Only inspect the host-injected suffix of each message. A user quoting
    guidance cannot suppress it. Keep no history or suffix list between reads.
    """
    has_primer = False
    workflow = ""
    for injected in _replayed_injections(conversation_history):
        if not workflow:
            at = injected.rfind(ACTIVE_WORKFLOW_HEAD)
            if at >= 0:
                workflow = injected[at:].split("\n", 1)[0]
        if primer and not has_primer:
            has_primer = primer in injected
        if workflow and (has_primer or not primer):
            break
    return _ReplayedContext(has_primer, workflow)


def _replayed_injections(conversation_history: object) -> Iterator[str]:
    """The host-injected suffix of every replayed user turn, newest first.

    A string turn carries its injection in the ``api_content`` sidecar; the
    clean message prefix is subtracted. A multimodal turn has no sidecar:
    Hermes appends the injection to its parts and stamps what the person typed
    as ``display_metadata.typed_ask`` (`_typed_ask_injection`). Either way
    text a person typed (quoting an `[OMH ...]` line, say) is never read as
    something OMH already injected.
    """
    if not isinstance(conversation_history, (list, tuple)):
        return
    for message in reversed(conversation_history):
        if not isinstance(message, dict):
            continue
        api_content = message.get("api_content")
        if not isinstance(api_content, str):
            injected = _typed_ask_injection(message)
            if injected:
                yield injected
            continue
        clean_content = message.get("content")
        injected_content = api_content
        if isinstance(clean_content, str) and api_content.startswith(clean_content):
            injected_content = api_content[len(clean_content) :]
        yield injected_content


# `session_persistence._image_marker`: the line an image part becomes when
# Hermes flattens a multimodal row into the session DB.
_SCREENSHOT_MARKER = re.compile(r"\[screenshot(?: detail=(?:low|high|auto))?\]")


def _typed_ask_injection(message: Mapping[str, object]) -> str:
    """What Hermes appended after the person's ask on a multimodal turn, or ``""``.

    A list-content turn takes no ``api_content`` sidecar: Hermes appends the
    turn's injected context (memory, ``pre_llm_call``, gateway notes) as a
    trailing text part and, whenever it does, stamps the ask itself -- the
    turn's text parts joined by newlines -- as ``display_metadata.typed_ask``
    (Hermes ``agent/turn_context.py`` `_append_multimodal_context`,
    `_merge_gateway_notes`; ``agent/message_metadata.py`` ``TYPED_ASK``).
    That stamp is the host's own boundary: the injection is what follows it.
    A row rebuilt from the session DB is the same parts flattened to one
    string with each image as a ``[screenshot]`` line, which the ask never
    contains. No stamp, or text that does not begin with the stamped ask,
    reads as no injection, so a person's quoted line is never counted.
    """
    metadata = message.get("display_metadata")
    if metadata is None:
        return ""
    typed_ask = metadata.get("typed_ask") if isinstance(metadata, Mapping) else None
    if not isinstance(typed_ask, str):
        return ""
    content = message.get("content")
    if isinstance(content, list):
        texts = (
            part.get("text")
            for part in content
            if isinstance(part, Mapping) and part.get("type") == "text"
        )
        flattened = "\n".join(text for text in texts if isinstance(text, str) and text)
    elif isinstance(content, str):
        return _flattened_row_injection(content, typed_ask)
    else:
        return ""
    if not flattened.startswith(typed_ask):
        return ""
    injected = flattened[len(typed_ask) :]
    if typed_ask and not injected.startswith("\n"):
        return ""
    return injected


# `gateway/run.py` timestamp prefix (`[Wed 2026-11-11 21:26:40 KST] `) a gateway with
# message timestamps on puts before a replayed user row's first line.
_REPLAY_STAMP = re.compile(r"\[[^\]\n]{1,80}\] ")


def _flattened_row_injection(content: str, typed_ask: str) -> str:
    """What follows the stamped ask in a session-DB row, or ``""``.

    The row is the turn's parts flattened one per line, each image a
    ``[screenshot]`` line, then the injected suffix (Hermes
    ``session_persistence._durable_content``). The ask's own lines are found
    in order: an image line or an empty part's blank line may sit before or
    between them, a line the person typed is matched as typed (a literal
    ``[screenshot]`` too), and the first may carry the gateway's timestamp
    prefix. Image lines right after the ask belong to the turn; the rest is
    the injection. An ask that is not all there reads as no injection.
    """
    lines = content.split("\n")
    at = 0
    for index, wanted in enumerate(typed_ask.split("\n") if typed_ask else []):
        while at < len(lines):
            line = lines[at]
            if index == 0 and (stamp := _REPLAY_STAMP.match(line)) and line[stamp.end():] == wanted:
                line = wanted
            if line == wanted:
                break
            if not (_SCREENSHOT_MARKER.fullmatch(line) or (wanted and not line)):
                return ""
            at += 1
        else:
            return ""
        at += 1
    while at < len(lines) and (_SCREENSHOT_MARKER.fullmatch(lines[at]) or not lines[at]):
        at += 1
    return "\n" + "\n".join(lines[at:]) if at < len(lines) else ""


def _active_workflow_delta(
    workflow_context: ActiveWorkflowContext | None, replayed: str
) -> str:
    """This turn's workflow line: only what replayed history does not already say.

    The reminder rides the message when the latest replayed workflow line is
    not this exact text (first turn, after a compaction dropped it, or after
    the workflow changed). With no active workflow, a replayed reminder that
    is still standing gets `ACTIVE_WORKFLOW_ENDED_LINE` once. Keyed on the
    rendered text, as opencode keys an instruction source on its content hash
    and emits only added, changed and removed sources
    (packages/core/src/instructions/index.ts:143-160).
    """
    if workflow_context:
        rendered = render_active_workflow_context(workflow_context)
        return "" if replayed == rendered else rendered
    if replayed and replayed != ACTIVE_WORKFLOW_ENDED_LINE:
        return ACTIVE_WORKFLOW_ENDED_LINE
    return ""


def _last_assistant_text(conversation_history: object) -> str:
    """The previous turn's closing text, or "" when the host replays none.

    Hermes hands `pre_llm_call` the conversation so far; the newest assistant
    message in it is the closing text of the turn that just ended. `content`
    is the clean message -- `api_content` carries host-injected context that
    the model never wrote, so a plugin reminder quoting a continuation phrase
    could otherwise flag itself.
    """
    if not isinstance(conversation_history, (list, tuple)):
        return ""
    for message in reversed(conversation_history):
        if not isinstance(message, dict) or str(message.get("role", "")) != "assistant":
            continue
        content = message.get("content")
        return content[-_MAX_ASSISTANT_CLAIM_CHARS:] if isinstance(content, str) else ""
    return ""


def _turn_display_kind(conversation_history: object) -> str:
    """The host's own typing of the row that opened this turn, or ``""``.

    Hermes hands `pre_llm_call` no field saying who wrote the turn, but it
    does hand over `conversation_history`, and the turn's own user row is the
    newest one in it: `build_turn_context` appends `user_msg` to `messages`
    and passes that list, with nothing appended after it before this hook
    runs. `_stage_turn_user_message` stamps `display_kind` on that row at turn
    START -- that is what `persist_user_display_kind` exists for -- so the
    value is present by the time this reads it.

    Scanned from the end for the newest user row rather than taken from the
    last index, because turn-start compaction may prepend a handoff row and
    the assistant rows of earlier turns sit in between. Same shape as
    `_last_assistant_text` above, for the same reason.

    A history the host did not pass, or one with no user row in it, answers
    absence -- which `turn_opened_by_person` reads as a person, keeping the
    behaviour a caller had before this existed.
    """
    if not isinstance(conversation_history, (list, tuple)):
        return ""
    for message in reversed(conversation_history):
        if not isinstance(message, dict) or str(message.get("role", "")) != "user":
            continue
        kind = message.get("display_kind")
        return kind if isinstance(kind, str) else ""
    return ""


def _board_lanes_card(hermes_home: str, session_id: str) -> str:
    """One line naming the open board lanes this conversation created, or "".

    A Hermes Kanban task carries the ``session_id`` that created it, and the
    board outlives the chat: a lane queued last session is still on the board
    when the conversation resumes, with nothing in the replayed history saying
    so. The card names the count and the tool that reads the lanes back. It is
    absent whenever the board has nothing this conversation owns -- no db, no
    rows, rows stamped by another session -- and on any read fault, since a
    missing card costs one line and a raised hook costs the whole turn's
    context.
    """
    if not session_id:
        return ""
    try:
        db = kanban_db_path(hermes_home)
        if db is None or not db.is_file():
            return ""
        owners = conversation_session_ids(hermes_home, session_id)
        if not owners:
            return ""
        lanes = read_kanban_lanes(hermes_home, session_ids=owners, limit=1)
    except (OSError, RuntimeError, ValueError, TypeError, sqlite3.Error):
        return ""
    if lanes.get("scope") != "session":
        return ""
    running = int(lanes.get("running", 0) or 0)
    queued = int(lanes.get("queued", 0) or 0)
    blocked = int(lanes.get("blocked", 0) or 0)
    total = running + queued + blocked
    if total <= 0:
        return ""
    noun = "lane" if total == 1 else "lanes"
    card = (
        f"[OMH board] {total} board {noun} from this chat: {running} running, "
        f"{queued} queued, {blocked} blocked; read back with kanban_list"
    )
    return card[:_BOARD_CARD_MAX_CHARS]


def _claim_board_card(session_id: str) -> bool:
    """Atomically claim the one board card this process shows a session."""
    with _board_card_lock:
        if session_id in _board_card_sessions:
            return False
        _board_card_sessions.add(session_id)
    return True


def _reset_board_card_state() -> None:
    """Test seam: forget which sessions were shown the board card."""
    with _board_card_lock:
        _board_card_sessions.clear()


# The package modules a session's first turns import: the capability families the first turn's
# brief reads (`context_brief._capability_family_cards`) and the router a later turn's route hint
# asks (`awareness._trigger_pack_route_decision`). Importing them costs 80-300 ms, paid by the
# first user turn that reaches each. `register()` starts this thread so they load while the person
# types; `pre_llm_call` waits for it before doing anything, so no turn imports the same modules from
# another thread at the same time (two threads entering one import cycle from different sides is
# what CPython's deadlock detection fails one of). Both call sites keep their own guarded import,
# so a host without `omh`, or an import that fails here, is still reported where it was before.
_import_warmup: threading.Thread | None = None


def _warm_host_patterns() -> None:
    """Compile Hermes' static command patterns while the host finishes discovery.

    Only use the static pattern package from this native host's own tree.
    Importing the approval gate itself would freeze launch and session state
    too early. The hook still asks the host for the live decision on every turn.
    """
    if not runtime_paths._NATIVE_REGISTERED or "approval.gate" in sys.modules:
        return
    host = getattr(sys.modules.get("hermes_cli"), "__file__", None)
    if not host:
        return
    spec = find_spec("approval")
    root = Path(host).resolve().parent.parent / "approval"
    if spec is None or not spec.origin or Path(spec.origin).resolve() != root / "__init__.py":
        return
    from approval.detection import patterns, remote_vcs  # noqa: F401


def _warm_package_imports() -> None:
    from omh.capabilities.families import capability_family_cards  # noqa: F401
    from omh.routing.chat import trigger_pack_route_hint  # noqa: F401


def _warm_imports() -> None:
    for warm in (_warm_host_patterns, _warm_package_imports):
        try:
            warm()
        except Exception:  # noqa: BLE001 - the call sites import again and report the failure themselves
            continue


def start_import_warmup() -> None:
    """`register()`: import the first turns' package modules on a daemon thread, once per process copy."""
    global _import_warmup
    if _import_warmup is not None:
        return
    thread = threading.Thread(target=_warm_imports, name="omh-import-warmup", daemon=True)
    try:
        thread.start()
    except RuntimeError:  # no thread to spare: the first turns import as they did
        return
    _import_warmup = thread


def _await_import_warmup() -> None:
    thread = _import_warmup
    if thread is not None:
        thread.join()


def _tracker_event_is_present(kwargs: dict) -> bool:
    """Recognize a host-labelled tracker event without inspecting its text."""
    for key in ("tracker_event", "github_event"):
        event = kwargs.get(key)
        if isinstance(event, dict) and (
            "tracker_content" in event or "github_event" in event or event.get("provider") == "github"
        ):
            return True
    return False


def _rendered_route_hint(
    payload: dict[str, object],
    installed: frozenset[str] | None,
    *,
    delegated: bool,
    disabled: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """The route hint this turn renders: installed skills only, no orchestrating engine for a child.

    A delegated child's request is its orchestrator's brief, which names the
    engine already running. `delegated` comes from `session_is_delegated`,
    which reads a registry held in this process's memory and filled by
    `subagent_start`. The cut therefore applies only when the child's
    `pre_llm_call` runs in the same process that saw its `subagent_start`. A
    child whose turn runs anywhere else is not in that registry and fails
    open to the behavior before this gate: the full hint is rendered, engines
    included. Only the rendered block is cut -- the payload the brief and the
    candidate line read still records what the message named.
    """
    hint = route_hint_without_disabled_skills(route_hint_for_installed_skills(payload, installed), disabled or {})
    return route_hint_without_engine_workflows(hint) if delegated else hint


def _decided_workflows(rendered: Mapping[str, object]) -> tuple[str, ...]:
    """The rendered route's workflows, its primary first, then each further hint's, once each."""
    names = [str(rendered.get("primary_workflow") or "")]
    hints = rendered.get("hints")
    if isinstance(hints, list):
        names += [str(hint.get("workflow") or "") for hint in hints if isinstance(hint, dict)]
    return tuple(dict.fromkeys(name for name in names if name))


@routing_text_scope()
def pre_llm_call(**kwargs) -> dict[str, object] | None:
    """Inject bounded OMH role/status context without storing prompts.

    The turn's OMH context, plus, in a Slack or Discord room where the model
    judges "be quiet" and "not for me" (`messenger_judgement`), the short
    marker instruction, inside the same fence; and, with the opt-in next-prompt
    suggestion in `hermes` mode, its one-line instruction (`next_prompt`).
    """
    opened = main_session.open_turn(display_kind=_turn_display_kind(kwargs.get("conversation_history")), **kwargs) or {}
    if opened.get("action") or opened.get("alone"):
        return opened
    optional_graph: list[str] = []
    payload = _with_room_instruction(_turn_context(optional_graph=optional_graph, **kwargs), _room_instruction(kwargs))
    payload = _with_room_instruction(payload, opened.get("context", ""))
    payload = _with_room_instruction(payload, media_instruction(parent_session_id=kwargs.get("parent_session_id")))
    payload = _with_room_instruction(payload, _next_prompt_instruction(kwargs))
    # Price the final fence, joins and late instructions, not just the note.
    if optional_graph and not (payload or {}).get("action") and not (payload or {}).get("block"):
        candidate = _with_room_instruction(payload, optional_graph[0])
        if candidate and turn_budget.codegraph_fits(optional_graph[0], str(candidate["context"])):
            return candidate
    return payload


def _lean_file_only_turn(tool_names: frozenset[str] | None, kwargs: Mapping) -> bool:
    """Require a known file-only tool list before consulting the local profile."""
    return bool(tool_names and tool_names <= _FILE_TOOLS and _lean_local_profile(kwargs))


_DECLINES_TERMINAL = re.compile(
    r"\b(?:no|(?:without|avoid)(?:\s+(?:running|executing|using|calling|invoking|making))?"
    r"|(?:do\s+not|don['’]t|never)\s+(?:run|execute|use|call|invoke|make))\s+"
    # Short lists of excluded items, staying inside the same clause.
    r"(?:(?:[\w-]+[ \t]+){0,3}[\w-]+(?:,[ \t]*(?:(?:or|and)[ \t]+)?|[ \t]+or[ \t]+)){0,4}"
    r"(?:(?:any|the|a)\s+)?(?:shell|terminal|commands?|tools?|tool\s+calls?)\b"
    r"|(?:(?:셸|쉘|터미널)(?:\s*명령어?)?|도구(?:\s*호출)?)(?:은|는|을|를|도)?\s*"
    r"(?:없이|(?:(?:실행|사용|호출)\s*)?(?:쓰지|하지)\s*(?:마|말|않))",
    re.IGNORECASE,
)


def _lean_local_profile(kwargs: Mapping) -> bool:
    try:
        posture = read_local_runtime_posture(
            kwargs.get("hermes_home") or None, model=kwargs.get("model"), provider=kwargs.get("provider"),
            base_url=kwargs.get("base_url"),
        )
    except (runtime_paths.RuntimeBindingError, OSError, RuntimeError):
        return False
    return (
        posture.get("active") is True
        and posture.get("toolset_mode") == "lean"
        and posture.get("local_middleware_mode") in ("auto", "on")
    )


def _next_prompt_instruction(kwargs: dict) -> str:
    """`next_prompt.INSTRUCTION` when this turn asks for an `omh-next` block, else "".

    Off by default, and read from the saved choice only (`omh theme suggest`): a
    terminal's `OMH_SUGGEST` is the OMH TUI's alone, never the gateway's. The
    client, platform and parent are checked before any home is read. omher
    uses official suggestions, never the OMH instruction. A detached fork
    (it names its own session as parent) and a delegated child get nothing, a platform with no surface that strips the
    block while it streams gets nothing, and a local-only setup is `state`
    mode only: no instruction, no token.
    """
    if omher_turn():
        return ""
    if not wants_instruction(MODE_HERMES, platform=kwargs.get("platform"),
                             parent_session_id=kwargs.get("parent_session_id"), local_only=False):
        return ""
    try:  # the same failures `_turn_context` turns into its degradation payload: never this hook's to raise
        if saved_mode(runtime_paths.plugin_home(kwargs.get("omh_home"))) != MODE_HERMES:
            return ""
        posture = read_local_runtime_posture(
            kwargs.get("hermes_home") or None, model=kwargs.get("model"), provider=kwargs.get("provider"),
            base_url=kwargs.get("base_url"),
        )
    except (runtime_paths.RuntimeBindingError, OSError, RuntimeError):
        return ""
    return "" if posture.get("active") else INSTRUCTION


def _room_instruction(kwargs: dict) -> str:
    """The judged room's instruction for this turn, or "".

    Only the room's own turn gets it. A delegated child inherits the parent's
    session ContextVars (`copy_context`), so its room key alone would name the
    person's thread, and its ``[SHUTUP]`` would mute it. A child runs under
    ``platform="subagent"`` and names a parent, as a detached fork does.
    """
    if str(kwargs.get("parent_session_id") or "").strip():
        return ""
    if str(kwargs.get("platform") or "").strip().casefold() not in GATED_PLATFORMS:
        return ""
    return turn_instruction(kwargs.get("turn_id"), session_room_key())


def _with_room_instruction(payload: dict[str, object] | None, note: str) -> dict[str, object] | None:
    if not note:
        return payload
    payload = dict(payload or {})
    context = payload.get("context")
    if isinstance(context, str) and context.endswith(OMH_CONTEXT_FENCE_CLOSE):
        payload["context"] = f"{context[: -len(OMH_CONTEXT_FENCE_CLOSE)]}\n{note}\n{OMH_CONTEXT_FENCE_CLOSE}"
    elif isinstance(context, str) and context.strip():
        payload["context"] = f"{context}\n\n{fence_omh_context([note])}"
    else:
        payload["context"] = fence_omh_context([note])
    return payload


def _turn_context(*, optional_graph: list[str], **kwargs) -> dict[str, object] | None:
    """The turn's OMH context: role, status, route hint and the rest."""
    # A detached fork is not one of the session's turns, and gets nothing.
    # Hermes builds its background review and the `/btw` side question as a
    # fork of the live agent that keeps the parent's session id and names
    # that same id as its parent (`build_cache_parity_fork`,
    # `agent/background_review.py`). On the plugin's floor, 0.21.1 (tag
    # v2026.9.7), the fork's turn still runs this hook; from 0.21.2 (tag
    # v2026.9.11) Hermes skips it for a persistence-disabled agent. What this
    # hook keeps once per session is for the person's next turn -- the route
    # guidance claim, the candidate line, the board card, the plan line's
    # turn count, the Jev marker, the held-write line -- and the review runs
    # right after a turn and the side question during one, so a fork let
    # through here spends each of them first. A delegate child names its
    # parent's id, never its own, and an agent that is not a child names none.
    fork_of = str(kwargs.get("parent_session_id") or "").strip()
    if fork_of and fork_of == str(kwargs.get("session_id") or "").strip():
        return None
    # Next, before anything else can return early or raise: this turn has not
    # asked for Jev until its own request is read below. A marker left from
    # the previous turn must never survive a degraded turn.
    clear_jev_turn(kwargs.get("session_id"))
    # The same for the coding owners a dag-ulw request named: a choice counts only for the request it was made in.
    clear_turn_owners(kwargs.get("session_id"))
    # Hermes can finish a tool-only turn without calling pre_verify.
    take_settlement(kwargs.get("session_id"))
    # The same for the round-end answer stash: one left by the previous turn
    # (a sentinel never came) must not be swappable in this one. Detached
    # forks never reach this line, so a background review cannot clear the
    # live turn's stash.
    clear_round_end_answer(kwargs.get("session_id"))
    # Only after both clears: a wait the host abandons at its hook timeout must not keep either.
    _await_import_warmup()
    # Whether this session's platform can get the round-end check at all: one that cannot (a
    # delegated child) takes no workspace index in `pre_tool_call`, which is given no platform.
    note_turn_posture(kwargs.get("session_id"), kwargs.get("platform"))
    # And what this turn's request said about keeping behaviour and changing tests, for the round-end
    # test check: set here, before anything can return early, so a previous turn's facts never apply.
    raw_user_message = "" if _tracker_event_is_present(kwargs) else kwargs.get("user_message")
    messaging_turn = str(kwargs.get("platform") or "").strip().casefold() in MESSAGING_ATTENDED_PLATFORMS
    if isinstance(raw_user_message, str):
        test_request_text: object = (
            "" if host_command_turn(raw_user_message) else person_request_text(raw_user_message, messaging=messaging_turn)
        )
    else:
        test_request_text = raw_user_message
    note_test_request(kwargs.get("session_id"), test_request_text)
    note_local_request(
        test_request_text, session_id=kwargs.get("session_id"), hermes_home=kwargs.get("hermes_home"),
        turn_id=kwargs.get("turn_id"), platform=kwargs.get("platform"), parent_session_id=kwargs.get("parent_session_id"),
    )
    # Bind before any observer or awareness I/O. A failed root must not reach
    # downstream defaults as None, or fail before the status classifier runs.
    try:
        omh_home = str(runtime_paths.plugin_home(kwargs.get("omh_home")))
        hermes_home = str(runtime_paths.plugin_home(kwargs.get("hermes_home"), hermes=True))
    except (runtime_paths.RuntimeBindingError, OSError, RuntimeError) as exc:
        return runtime_binding_degradation(exc)
    record_active_main_agent_model(kwargs.get("model"))
    # The only hook OMH registers that is passed a platform and fires once
    # per turn before that turn's tool calls. `pre_tool_call` is passed the
    # five identity ids and nothing else, so this is where the repeat guard
    # learns whether its stage-two escalation would have a reader.
    note_session_platform(kwargs.get("session_id"), kwargs.get("platform"))
    observe_plugin_hook_call("pre_llm_call", kwargs, bound_homes=(Path(omh_home), Path(hermes_home)))
    cron_sweep.on_turn(omh_home, hermes_home)
    # Turn start is the freshest in-process view of the Shift+Tab yolo flag:
    # a toggle shows on the HUD at the user's next message, not only at the
    # next tool call.
    record_approval_bypass(omh_home=omh_home, session_id=str(kwargs.get("session_id") or ""))
    context_parts: list[str] = []
    payload: dict[str, object] = {}
    user_message = "" if _tracker_event_is_present(kwargs) else str(kwargs.get("user_message", "") or "")
    is_first_turn = bool(kwargs.get("is_first_turn", False))
    include_awareness = kwargs.get("include_omh_awareness", True) is not False
    route_hint_context = ""
    route_hint_payload: dict[str, object] | None = None
    route_fingerprint = ""
    session_id = str(kwargs.get("session_id", "") or "")
    worker = persistent_worker.turn(hermes_home, omh_home, session_id, kwargs.get("turn_id"))
    if worker:
        if worker.get("action") == "block":
            return worker
        context_parts.append(worker["context"])
    if refusal := start_worker_card(omh_home=omh_home, hermes_home=hermes_home):
        return {"action": "block", "message": refusal}
    # Read once per turn and handed to every surface that branches on it, so
    # the plan line, the claim-finding suppression and the router cannot
    # disagree about who opened this turn.
    turn_display_kind = _turn_display_kind(kwargs.get("conversation_history"))
    # Hermes opens turns for rows it writes itself -- a background process
    # finishing, an async delegation batch, a model switch -- and each is a
    # `role="user"` row carrying real text. There is no request on such a
    # turn, so there is nothing to route: every surface below that reads the
    # message AS A REQUEST reads this instead, and gets absence. Measured in
    # the owner's `state.db`, 272 of the 282 host-synthesized rows match the
    # awareness vocabulary, one of them producing a `selected=` verdict and
    # 3,297 characters of routing on a background-process notice (#1741).
    #
    # One derived value rather than a condition per surface: the route hint,
    # the vocabulary match, the per-fingerprint claim and the structured
    # brief all ask "what is this turn asking for", and a gate on three of
    # the four is how the fourth keeps routing. What is NOT re-pointed is
    # everything that reads the turn as an event rather than a request -- the
    # plan drive, the dispatch outcome lines, the active-workflow line, the
    # role marker, the first-turn primer -- because a completion notice is
    # exactly the turn on which those matter.
    #
    # Session-command turns (`/plan`, `/loop` wakeups, `/goal` continuations,
    # `/heartbeat`, `/learn`, ...) are host-written too, but the CLI and TUI
    # give them no `display_kind`; their template's opening frame is the record
    # (`hermes_session_commands`). Each already holds the host's instruction for the
    # turn, which a route hint would only contradict.
    #
    # On a person's turn the request is their own words: a messaging gateway's
    # trigger note, reply pointer, backfill and sender prefix are Hermes'
    # material, and read as part of the request they changed the hint on a
    # Discord turn (`person_request_text`). Hermes writes the sender prefix
    # only on a messaging platform, so only there is a leading bracket read as
    # one.
    person_text = person_request_text(
        user_message,
        messaging=str(kwargs.get("platform") or "").strip().casefold() in MESSAGING_ATTENDED_PLATFORMS,
    )
    request_message = (
        ""
        if host_synthesized_turn(turn_display_kind) or host_command_turn(user_message)
        else person_text
    )
    # `omh_jev_ask` sends data off the machine only when THIS turn's own
    # request names Jev. A notice, a tracker event, a delegated child, a turn
    # on a platform nobody types into, and another participant of a shared
    # session record "not requested"; the marker is bound to this turn's id
    # (`jev_consent`).
    # The raw message, not `request_message`'s `str()`: a native-vision turn
    # is a content list whose image parts are what mark it a media turn.
    delegated = session_is_delegated(session_id, omh_home=omh_home)
    note_jev_turn(
        session_id,
        kwargs.get("user_message") if request_message else "",
        delegated=delegated,
        platform=kwargs.get("platform"),
        turn_id=kwargs.get("turn_id"),
        sender_id=kwargs.get("sender_id"),
        is_first_turn=is_first_turn,
        history=kwargs.get("conversation_history"),
    )
    message_matches_awareness = False
    degraded: list[tuple[str, str]] = []
    # Only a person's main-session request names external owners, and only for this turn's dag-ulw run.
    # Host-written turns have no request here; a child cannot choose for its parent.
    if request_message and not delegated:
        note_turn_owners(session_id, request_message, configured_owner_ids(omh_home))
    # The skills this home installed and this Hermes can load by name. The
    # route hint and the candidate line rank the whole catalog, and a
    # `--core` home holds ten of its skills, so both are cut to this set
    # before they are rendered (#1954); a skill Hermes resolves to no
    # directory, to two, or turned off in its own config is cut too, since
    # `skill_view` answers it "not found" or refuses it. `None` -- the set
    # could not be read -- renders the whole catalog, as before.
    # `route_hint_payload` itself stays unfiltered: its direct-invocation hint
    # records that the person named a workflow, installed or not.
    installed_skills = (
        hermes_loadable_skill_names(omh_home, platform=kwargs.get("platform"))
        if include_awareness
        else None
    )
    # The skills of a capability family this home turned off (`omh
    # capability-policy disable`) are cut the same way, read per turn from the
    # setup profile the memory tool reads. Nothing off leaves the set as is.
    disabled_skills: dict[str, str] = {}
    if include_awareness:
        disabled_families, policy_error = read_disabled_family_ids(omh_home)
        disabled_skills = skill_families_for(disabled_families)
        if policy_error:
            # Routing goes ahead as though every family were on; say so.
            degraded.append((COMPONENT_CAPABILITY_POLICY_READ, safe_error_type(policy_error)))
    install_known = installed_skills is not None
    installed_skills = routable_skill_names(installed_skills, disabled_skills)
    # One router pass decides. A request it answers "this family is off"
    # gets that block and nothing else; one it asks openly about because its
    # best match is off gets no block, and in both the route hint and the
    # candidate line are withheld, since either would name a stand-in skill.
    # A child's brief is its orchestrator's words, not a request for the family.
    capability_verdict = (
        capability_family_verdict(request_message, disabled_skills) if disabled_skills and not delegated else {}
    )
    capability_off_context = capability_off_block(capability_verdict)
    rendered_route_hint: dict[str, object] = {}
    if include_awareness:
        if is_first_turn:
            route_hint_payload = awareness_route_hint(
                request_message, context_removed=host_context_removed(user_message),
                profile_owner=setup_profile_owner(omh_home),
            )
            rendered_route_hint = _rendered_route_hint(
                route_hint_payload, installed_skills, delegated=delegated, disabled=disabled_skills
            )
            route_hint_context = awareness_route_hint_context_from_payload(rendered_route_hint)
            message_matches_awareness = bool(route_hint_context)
            route_degradation = route_hint_payload.get("degradation")
            if isinstance(route_degradation, dict):
                for row in route_degradation.get("components", []):
                    if isinstance(row, dict):
                        degraded.append((str(row.get("component", "")), str(row.get("error_type", ""))))
        else:
            # The matcher is called exactly when it is called today; the
            # `is_first_turn` short circuit is preserved because the cache-count
            # tests depend on it. The accessor reads the same cache entry the
            # matcher just populated, so it costs a hit and never a miss.
            message_matches_awareness = awareness_context_matches_message(request_message)
            match_error = awareness_context_match_degradation(request_message)
            if match_error:
                degraded.append((COMPONENT_LOCALIZED_ROUTING_TEXT, match_error))
        if message_matches_awareness and route_hint_payload is None:
            route_hint_payload = awareness_route_hint(
                request_message, context_removed=host_context_removed(user_message),
                profile_owner=setup_profile_owner(omh_home),
                allow_session_followup=not is_first_turn,
            )
            rendered_route_hint = _rendered_route_hint(
                route_hint_payload, installed_skills, delegated=delegated, disabled=disabled_skills
            )
            route_hint_context = awareness_route_hint_context_from_payload(rendered_route_hint)
            if not route_hint_context and (
                plain_question(request_message)
                or (not is_first_turn and session_followup_question(request_message))
            ):
                message_matches_awareness = False
        if capability_verdict:
            # The best match is off; a next hint would hand the work to
            # another workflow after all.
            rendered_route_hint = {}
            route_hint_context = ""
        # The hint text is no longer injected (F7), but it still decides
        # whether this turn asks for OMH at all: the same route already
        # claimed in this session is a repeat, and a repeat carries no primer.
        if route_hint_context:
            route_fingerprint = hashlib.sha256(route_hint_context.encode("utf-8", "surrogatepass")).hexdigest()
            if not claim_route_guidance_delivery(
                session_id=session_id,
                route_fingerprint=route_fingerprint,
                omh_home=omh_home,
            ):
                route_hint_context = ""
                message_matches_awareness = False
    # What `pre_tool_call` holds this turn's first markerless `delegate_task`
    # against (`dag_define_gate`): the hint as rendered, so a child, whose
    # hint never carries dag-ulw, and a home without dag-ulw record nothing.
    # Read whether or not the hint text was already delivered this session:
    # the turn asks for a run all the same.
    note_dag_define_turn(
        session_id,
        kwargs.get("turn_id"),
        starts_run=not delegated and starts_dag_run(rendered_route_hint),
    )
    # The primer is the block that says OMH exists at all. Gating it on the
    # message already containing OMH vocabulary made it unreachable for exactly
    # the sessions that needed it: eight ordinary work requests measured on
    # `main` -- including "migrate the database schema, update all models, fix
    # the tests, and write the migration guide" -- carried no OMH word and so
    # got nothing. There was no way out from inside either, because the
    # per-turn plan line reads an `established` plan and can only continue a
    # checklist that already exists.
    #
    # So the session's first turn carries it unconditionally. Deliberately not
    # a task-size test: judging "big enough" is the same guess that is already
    # failing here, and the largest request in that set is one of the misses.
    # The cost is bounded and one-off -- one primer, once per session.
    #
    # The route hint keeps its own gate: it is message-specific, so a message
    # that matched nothing still contributes no hint text, and the
    # per-fingerprint claim above still decides whether guidance already went
    # out. This widens what the primer reaches, not what counts as a route.
    #
    # `is_first_turn` therefore stays unqualified by who opened that turn. A
    # session whose first row is a notice -- a cron, a resumed run picking up
    # a finished background process -- still gets the primer on it, and that
    # is the reachable choice rather than the tidy one: Hermes computes
    # `is_first_turn` as "no prior history" (`_collect_pre_llm_call_context`,
    # `agent/turn_context.py`), so it is true on exactly one turn per
    # session. Withholding the primer there does not defer it to the first
    # person turn, it drops it for the whole session and puts that session
    # back on the vocabulary gate the paragraph above describes. Delivering
    # it costs nothing later either: the host replays it in `api_content`, so
    # `_replayed_context` finds it and the person's turns read
    # the primer they would have got. What the notice does NOT get is the
    # routing -- `request_message` is empty above, so the brief's route hint
    # is the no-hint shape and no `[OMH Route Hint]` block is built.
    should_include_awareness = (
        include_awareness
        and (bool(route_hint_context) or message_matches_awareness or is_first_turn)
    )
    # The section's primer is already in the system prompt. Only the
    # remaining checks need history, and opt-out turns need none.
    section_primer_skipped = should_include_awareness and _awareness_section_carries_primer(
        session_id, is_first_turn=is_first_turn
    )
    primer = (
        _primer_for_profile(turn_budget.render("primer"), omh_home, hermes_home)
        if should_include_awareness and not section_primer_skipped
        else ""
    )
    replayed = _replayed_context(kwargs.get("conversation_history") if include_awareness else None, primer=primer)
    if should_include_awareness:
        if primer and not replayed.primer:
            context_parts.append(primer)
        payload["omh_context_brief"] = build_context_brief(
            request_message,
            source=str(kwargs.get("source") or kwargs.get("host") or "pre_llm_call"),
            max_hints=2,
            include_prompt_context=False,
            route_hint_payload=route_hint_payload,
        )
        # F7: the route hint is still computed -- the dag-ulw define gate,
        # the repeat claim above, this brief and the candidate line read it --
        # but no longer injected; the skill index lists the router.
        # Main's `[OMH Search]` line rides on a selected research route and carries behaviour (keep
        # provenance and failures), so it is kept, on the same turns as main: live review-09 lost it.
        if route_hint_context:
            helper_hint = search_helper_hint(rendered_route_hint, request_message)
            if helper_hint and not session_can_load_skills(hermes_session_tool_names(kwargs.get("tool_names"))):
                # No `skill_view` in this session: it cannot load the research skill the line names.
                helper_hint = helper_hint.replace(SEARCH_HELPER_LOAD_SENTENCE + "Retrieve", "retrieve")
            if helper_hint:
                context_parts.append(helper_hint)
        brief = payload.get("omh_context_brief")
        if isinstance(brief, dict):
            for row in brief.get("degradation", {}).get("components", []):
                if isinstance(row, dict):
                    degraded.append((str(row.get("component", "")), str(row.get("error_type", ""))))

    # The rule table above names a workflow only when the message says one
    # of its cue phrases, and measured on a live model it named the intended
    # skill for 14% of paraphrased work requests. This line names up to three
    # skills from a lexical ranking of the catalog's own words instead, on
    # every turn whose request reads as work (`skill_shortlist`). It is not
    # gated on the route hint above except where the person named the
    # workflow themselves, and it reads `request_message`, so a host-written
    # notice gets none. A session is shown a given candidate set once; the
    # line comes back only when the set changes.
    session_tools = hermes_session_tool_names(kwargs.get("tool_names")) if include_awareness else None
    # Only specialize guidance when the file inventory belongs to this
    # session. Hermes may bind a different agent while starting a child.
    local_file_guidance = bool(
        session_id and not delegated and not fork_of and kwargs.get("platform") in ("cli", "oneshot")
        and session_tools and session_tools <= _FILE_TOOLS
        and hermes_session_tool_names(kwargs.get("tool_names"), session_id=session_id) == session_tools
        and _lean_local_profile(kwargs)
    )
    if capability_off_context:
        # The person asked for work whose family this home turned off: the
        # turn says so, and lists no other skill in its place.
        context_parts.append(capability_off_context)
    elif include_awareness and not capability_verdict and session_can_load_skills(session_tools):
        # The line tells the model to load a skill with `skill_view`. A session
        # without that tool (`-t file,terminal`, a narrowed child) spent its
        # first model call looking for it through `tool_search` and found
        # nothing, on every task of a 33-task run.
        decided_workflows = _decided_workflows(rendered_route_hint)
        preference = profile_suggestions(hermes_home).strip().lower()
        candidates = skill_candidates_for_turn(
            request_message, route_hint_payload=route_hint_payload, installed=installed_skills,
            allow_session_followup=not is_first_turn,
            # F7 injects no route block, so the line carries the route's decisions, first.
            decided_workflows=decided_workflows,
            suggestions=preference if install_known or preference in {"off", "false", "no", "0"} else "",
        )
        # Counted as shown: a decided workflow with no installed skill is not on the line (as in the branch below).
        shown_decided = decided_candidates(decided_workflows, installed_skills)
        if claim_candidate_line(session_id, candidates, decided=len(shown_decided)):
            context_parts.append(skill_candidate_line(candidates))
    elif include_awareness and not capability_verdict and not declines_skills(request_message):
        # No `skill_view` here, so no candidate line; main still named the decided workflow in its route block,
        # so the decided skills alone are named, without a loading instruction, gates with their first step.
        decided_workflows = _decided_workflows(rendered_route_hint)
        # A prohibition can itself match the command router. Remove only the
        # contradictory suggestion, leaving the brief and approval gates intact.
        if (local_file_guidance and "command-operator" in decided_workflows
                and _DECLINES_TERMINAL.search(executable_routing_text(request_message))):
            decided_workflows = tuple(name for name in decided_workflows if name != "command-operator")
        decided = decided_candidates(decided_workflows, installed_skills)
        if claim_candidate_line(session_id, decided, decided=len(decided)):
            context_parts.append(decided_skill_line(decided, decided_workflows))
    # Only a person's active turn can receive edit or recovery guidance.
    active = include_awareness and not capability_off_context and not (delegated or fork_of or worker)
    change_checks.start(session_id, str(kwargs.get("turn_id") or ""), request_message if active else "")
    if active and request_message:
        recovery = run_reliability.begin_turn(session_id, kwargs.get("model"), kwargs.get("turn_id"), omh_home)
        if recovery:
            context_parts.append(recovery)
    else:
        run_reliability.end_tracking(session_id)
    # A request to fix a code defect gets the debugging and verification
    # method itself, once per session: Hermes' skills index tells the model
    # not to open process skills, so app-debugging stays closed on exactly
    # this turn (`defect_fix_method`). Every other turn gets nothing here.
    if include_awareness and not capability_off_context and asks_to_fix_code(request_message):
        if claim_method_block(session_id):
            context_parts.append(_LOCAL_FILE_METHOD if local_file_guidance else METHOD_BLOCK)

    # The person's own text, so a marker inside a quoted reply or backfill is
    # someone else's and sets nothing. A host turn keeps its frame here, as it
    # kept the whole turn before.
    selected_identity = bound_identity(session_id, omh_home, hermes_home)
    if selected_identity is not None and selected_identity.get("status") != "available":
        return {"block": True, "reason": "OMH selected identity cannot be delivered: "
                + str(selected_identity.get("status"))}
    marker = "" if selected_identity is not None else extract_role_marker(person_text)
    if marker:
        role_payload = role_context_payload(marker)
        if role_payload["status"] == "available":
            context_parts.append(
                "\n".join(
                    [
                        f"[OMH Role: {role_payload['role']}]",
                        str(role_payload["context"]),
                        str(role_payload["claim_boundary"]),
                    ]
                )
            )
        else:
            context_parts.append(
                "[OMH Role Warning] "
                f"Unknown role '{marker}'. Available roles: {', '.join(role_payload['available_roles']) or '(none)'}."
            )

    # An explicit `[omh-identity:<name>]` selects one of the user's identity
    # profiles for this turn. The read is `request_message`, a notch tighter
    # than the role marker's `person_text`: gateway-stripped quotes, relay
    # prefixes and host frames never reach it, and a host-synthesized or
    # host-command turn has no request at all, so host-written text cannot
    # select an identity. A delegated child's own goal text IS its request,
    # which is the structured-handoff channel the marker rides in on.
    # Ordinary words never match; the prompt rides inside the shared fence --
    # no second injection path -- and it is the ONLY place prompt text goes:
    # nothing below or in `payload` copies it. The marker extract keeps the
    # first marker only, so an identity lands exactly once.
    identity_marker = "" if selected_identity is not None else extract_identity_marker(request_message)
    if identity_marker or selected_identity is not None:
        identity_payload = selected_identity or identity_context_payload(
            identity_marker if ":" in identity_marker else f"custom:{identity_marker}", omh_home=omh_home)
        if selected_identity is None:
            identity_payload["identity"] = identity_marker
        if identity_payload["status"] == "available":
            context_parts.append(
                "\n".join(
                    [
                        f"[OMH Identity: {identity_payload['identity']}]",
                        str(identity_payload["context"]),
                        str(identity_payload["claim_boundary"]),
                    ]
                )
            )
        else:
            available = identity_payload.get("available_identities")
            names = (
                ", ".join(str(n) for n in available)
                if isinstance(available, (list, tuple))
                else ""
            )
            context_parts.append(
                "[OMH Identity Warning] "
                f"Unknown identity '{identity_marker}'. Available identities: "
                + (names or "(none)")
                + "."
            )

    # An open plan is a state, not a phrasing: while one exists, every turn
    # carries the reconciliation line so a completion claim cannot part ways
    # with the HUD checklist unnoticed. Honors the caller's awareness opt-out.
    #
    # `user_message` rides along for one bit only -- whether a message opened
    # this turn, which decides whether the line asks for the next plan item or
    # asks for that message to be answered first. It is the variable computed
    # above rather than the raw kwarg on purpose: a host-labelled tracker
    # event is already zeroed there, and an event is not someone writing.
    if include_awareness:
        todo_reminder = todo_reminder_reading(
            omh_home=omh_home,
            hermes_home=hermes_home,
            session_ref=session_id,
            user_message=user_message,
            turn_display_kind=turn_display_kind,
            # This hook IS the turn. Hermes calls it exactly once per turn from
            # `build_turn_context`, which is the only reason the reconciliation
            # rule's per-plan turn budget can be counted here at all.
            count_turn=True,
        )
        if todo_reminder.text:
            context_parts.append(todo_reminder.text)
        # Once, on the session's next turn after a todo_list write the plan's
        # hold kept out of the record (`native_todo`): the only place the
        # model learns why its list and the plan line disagree. A fork that
        # shares the session's id never reaches here (top of this hook).
        held_note = held_native_write_note(session_id.strip(), omh_home, hermes_home=hermes_home)
        if held_note:
            context_parts.append(held_note)
        workflow_context = active_workflow_context(
            omh_home, session_id
        )
        if workflow_context:
            payload["omh_active_workflow"] = workflow_context
        workflow_line = _active_workflow_delta(workflow_context, replayed.workflow)
        if workflow_line:
            context_parts.append(workflow_line)
        # `dag-ulw` as one option beside carrying a plan out, on `/plan`'s own
        # turn and, conditionally, on the turn right after a plan was made
        # (`plan_follow_on`). A child is never offered dag-ulw, nor a home
        # that cannot load it.
        if not delegated and (installed_skills is None or DAG_ULW in installed_skills):
            follow_on = plan_turn_line(user_message) or acceptance_line(
                request_message, kwargs.get("conversation_history"), workflow_context, session_id
            )
            if follow_on:
                context_parts.append(follow_on)
        if (not delegated and not fork_of and request_message and not worker
                and str(kwargs.get("platform") or "").strip().casefold() in LOCAL_ATTENDED_PLATFORMS):
            if not todo_reminder.text and not workflow_context and len(request_message) <= 128:
                if prior := resume_hint(request_message, omh_home=omh_home, hermes_home=hermes_home, session=session_id):
                    context_parts.append(prior)
            if card_contract.setting(Path(hermes_home), "codegraph_context") == "true":
                if summary := codegraph_context.cached_summary(omh_home):
                    optional_graph.append(summary)
        if (active and request_message and str(kwargs.get("platform") or "").strip().casefold()
                in LOCAL_ATTENDED_PLATFORMS | {"oneshot"}):
            if impact := pre_edit_hint(request_message, omh_home=omh_home):
                context_parts.append(impact)
        # In a console session, a choice the reply stops on goes through
        # Hermes' `clarify` picker rather than a prose list: on the session's
        # first turn, and on the person's next turn after a clarify timed out
        # (`console_choices`). A messaging platform and a child get nothing.
        if not delegated:
            console_choices = console_choices_line(
                kwargs.get("platform"),
                kwargs.get("conversation_history"),
                is_first_turn=is_first_turn,
                person_turn=bool(request_message),
            )
            # A lean file-only session offers neither clarify nor tool_search.
            # Keep timeout re-asks and recovery after a later compaction intact.
            if console_choices and not (
                is_first_turn and console_choices == CONSOLE_CHOICES_LINE
                and (local_file_guidance or _lean_file_only_turn(session_tools, kwargs))
            ):
                context_parts.append(console_choices)
            visuals = visuals_line(
                kwargs.get("platform"),
                kwargs.get("conversation_history"),
                is_first_turn=is_first_turn,
                omh_home=omh_home,
                session_id=session_id,
            )
            if visuals and not (is_first_turn and _lean_file_only_turn(session_tools, kwargs)):
                context_parts.append(visuals)
        budget_context = context_budget_continuation(
            omh_home, session_id, str(kwargs.get("model", "") or "")
        )
        if budget_context:
            payload["omh_context_budget"] = budget_context
            context_parts.append(render_context_budget(budget_context))
        # The only seam OMH has on assistant text: Hermes replays the prior
        # turn in `conversation_history`, so a continuation promised last turn
        # is checked at the start of this one -- which is exactly when it can
        # still be kept. There is no post-turn hook that sees the closing
        # message as it is written.
        #
        # Held back entirely on a turn whose plan line is the answer-first
        # variant. Three obligations each claimed "this turn" and could be
        # live together: the plan line said the message was the turn's work,
        # the dispatch block said the finished unit was, and this said the
        # next step was. The dispatch block is now ordered behind the answer
        # (`DISPATCH_AFTER_ANSWER_RULE`) and this one has nothing left to add:
        # its two record facts are the plan line and the dispatch lines
        # sitting directly above it.
        claim_finding = (
            ""
            if todo_reminder.answer_first
            else continuation_claim_without_resume(
                _last_assistant_text(kwargs.get("conversation_history")),
                # An outstanding outcome already answers the question.
                todo_stall_status="" if todo_reminder.unacknowledged else todo_reminder.stall_status,
                unacknowledged=todo_reminder.unacknowledged,
            )
        )
        if claim_finding:
            context_parts.append(f"[OMH continuation claim] {claim_finding}")
        # The board is read every turn (an existence check first, one bounded
        # read-only query after), but the card goes out once: the claim is
        # taken only when there is a card to show, so a session whose lanes
        # appear on a later turn still gets named exactly once.
        board_card = _board_lanes_card(hermes_home, session_id)
        if board_card and _claim_board_card(session_id):
            context_parts.append(board_card)

    # A turn a failed background process opened, with nothing else armed to
    # wake the session after it (`remote_wait_nudge.failed_wait_context`).
    # Not behind the awareness opt-out: like the unarmed-wait directive on a
    # tool result, it is about this session stalling, not about OMH itself.
    failed_wait = failed_wait_context(
        user_message=kwargs.get("user_message"),
        display_kind=turn_display_kind,
        session_id=session_id,
        turn_id=kwargs.get("turn_id"),
        hermes_home=hermes_home,
        delegated=delegated,
    )
    if failed_wait:
        context_parts.append(failed_wait)
    # A dag-ulw run of this conversation that no running child will re-open,
    # named once with the one `omh_dag` call that moves it
    # (`dag_open_run_nudge`). Outside the awareness opt-out for the same
    # reason as the line above: it is about this session's run stalling.
    open_run = open_run_line(
        session_id=session_id, omh_home=omh_home, hermes_home=hermes_home, delegated=delegated
    )
    if open_run:
        context_parts.append(open_run)
    # Dispatched Kanban worker reminder: surfaces required parent commit SHAs
    # and the OMH verify-task command only inside a contracted worker turn
    # (zero characters on normal sessions).
    worker_lineage = worker_lineage_context_line(omh_home=omh_home, hermes_home=hermes_home)
    if worker_lineage:
        context_parts.append(worker_lineage)

    try:
        try:
            activity = read_omh_activity(omh_home=omh_home, limit=3)
        except Exception as exc:
            # Keep the historical degradation component stable while moving
            # the hot path from full status to the active-only projection.
            error_type = "RuntimeError" if getattr(exc, "errno", None) == errno.ELOOP else type(exc).__name__
            degraded.append((COMPONENT_RUNTIME_STATUS_READ, safe_error_type(error_type)))
            activity = {"active_executors": []}
        if activity.get("active_executors"):
            status = read_omh_status(omh_home=omh_home, limit=3)
            hud = read_omh_hud(
                omh_home=omh_home,
                hermes_home=hermes_home,
                status=status,
                preset="focused",
                limit=3,
                token_metadata=_token_metadata_from_kwargs(kwargs),
                delegation_graph=False,  # this hot path reads the status line, never the graph
            )
        else:
            status = activity
            hud = {}
    except Exception as exc:
        # The read raised. Without this the next branch reads the empty status
        # as `runtime_state_present` being false, so a failed status read looks
        # exactly like a host with nothing to report.
        status = {}
        hud = {}
        error_type = "RuntimeError" if getattr(exc, "errno", None) == errno.ELOOP else type(exc).__name__
        degraded.append((COMPONENT_RUNTIME_STATUS_READ, safe_error_type(error_type)))

    # A first-turn primer fallback stood here, reached only when an executor
    # was already running. `should_include_awareness` now covers every first
    # turn, so its `not should_include_awareness` condition can no longer be
    # true and the block would have been unreachable code claiming to handle a
    # case the gate above already handles.

    board = read_running_work_board(omh_home, limit=6)
    running_count = int(board.get("running_count", 0) or 0)
    # Two or more concurrently running coding units IS the "multi-session
    # orchestration is in flight" condition -- no fixed keyword phrasing can
    # cover every way a user's message might arrive while that is true, but a
    # live running-unit count cannot be phrased around. One running unit is
    # ordinary single-session work, not evidence of orchestration, so the
    # threshold is a count (>= 2), never a keyword match.
    board_fingerprint = running_work_board_fingerprint(board) if running_count >= 2 else ""
    show_running_work = running_count >= 2 and board_fingerprint != last_running_work_board_fingerprint(omh_home)

    degradation = degradation_payload(degraded)
    if (
        not context_parts
        and not degradation
        and not status.get("active_executors")
        and not show_running_work
    ):
        if section_primer_skipped and _claim_section_delivery(session_id):
            # Nothing rode this turn's message: zero chars injected.
            _record_delivery(
                delivered=True,
                route_hint=False,
                context_chars=0,
                omh_home=omh_home,
                session_id=session_id,
            )
        if "omh_active_workflow" in payload:
            # The reminder is already in replayed history, but the metadata
            # rides every call; Hermes skips a result with empty context.
            payload["context"] = ""
            return payload
        return None

    if status.get("active_executors"):
        lines = [
            str(hud.get("display", {}).get("line", "[omh] status unavailable")),
            "[OMH] Native bridge status context.",
            "Evidence boundary: prepared handoffs are not execution, review, CI, merge-readiness, or merge evidence.",
        ]
        latest_run_id = status.get("latest_run_id")
        if latest_run_id:
            lines.append(f"Latest runtime run: {latest_run_id}.")
        for executor in status.get("active_executors", [])[:3]:
            profile = executor.get("executor_profile") or executor.get("executor") or "unknown"
            target_type = executor.get("target_type") or "unknown"
            state = executor.get("state") or "active"
            latest_event = executor.get("latest_event", {})
            event_status = latest_event.get("status", "") if isinstance(latest_event, dict) else ""
            suffix = f", status={event_status}" if event_status else ""
            lines.append(
                f"- active executor: profile={profile}, target_type={target_type}, state={state}{suffix}."
            )
        for run in status.get("runs", [])[:3]:
            run_id = run.get("run_id", "unknown")
            workflow = run.get("workflow", "unknown")
            phase = run.get("phase", "unknown")
            observation = run.get("observation_status", "unknown")
            execution = run.get("execution_observed", False)
            review = run.get("review_observed", False)
            ci = run.get("ci_observed", False)
            merge = run.get("merge_observed", False)
            lines.append(
                f"- {run_id}: workflow={workflow}, phase={phase}, observation={observation}, "
                f"execution_observed={execution}, review_observed={review}, ci_observed={ci}, merge_observed={merge}."
            )
        lines.append("Use omh_role for role context or omh_status for full metadata-only status.")
        context_parts.append("\n".join(lines))
    if show_running_work:
        board_text = render_running_work_block_text(board)
        context_parts.append(board_text)
        record_running_work_board_emission(omh_home, byte_count=len(board_text), fingerprint=board_fingerprint)
    if degradation:
        payload["omh_degradation"] = degradation
        # Component labels only here, which now differs from the binding
        # degradation on this same hook: that one names the exception type in
        # its own context line. The difference is what the value is worth to
        # a reader, not a disagreement about the rule. These components are
        # OMH-local fallbacks whose exception type tells a person nothing they
        # can act on, while a binding fault's type is the only thing
        # separating a session no profile owns from a store that was named
        # and could not be read, and it has no other surface (#1733).
        # One caveat for whoever reads the older half of this sentence:
        # "stays in the structured payload" is not "stays readable". No host
        # path reads that block, so a value kept only there is dropped.
        context_parts.append(
            "[OMH Degraded] components="
            + ",".join(str(row["component"]) for row in degradation["components"])
            + ". An OMH-local delegated call failed and a reduced local fallback answered. "
            "This is a local call failure, not a genuine standalone host. It is an observation of "
            "that failure only: not execution, review, CI, merge-readiness, or merge evidence."
        )
    payload["context"] = fence_omh_context(context_parts)
    if section_primer_skipped:
        # This delivery is the section's too; claimed so a later empty turn
        # does not count it again.
        _claim_section_delivery(session_id)
    _record_delivery(
        delivered=True,
        route_hint=False,
        context_chars=len(payload["context"]),
        omh_home=omh_home,
        session_id=session_id,
        route_fingerprint=route_fingerprint,
    )
    return payload
