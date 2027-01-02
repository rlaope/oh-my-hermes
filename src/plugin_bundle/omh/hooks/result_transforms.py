"""Composed ``transform_tool_result`` seam, and the ``transform_llm_output``
half of unarmed remote waits.

This is the single registered entry for the hook; it chains the eight OMH
result transforms in a fixed order:

1. Code-mode discipline annotation — the first ``execute_code`` result of a
   session gains a bounded guidance block under its own JSON key
   (``code_mode_guidance.py``).
2. Engagement nudges — a session that has changed several files without
   declaring a plan, or searched repeatedly without routing a lane, gets a
   bounded, budgeted, self-latching nudge (``engagement_nudges.py``).
3. Truncated-read recovery — a ``read_file`` refusal or ``unchanged`` stub for
   a path whose earlier read was cut short gains a bounded note naming the
   lines that WERE returned and the offset that continues past them, because
   the host's refusal asserts the model already has content no read ever
   returned (``truncated_read_recovery.py``).
4. Kanban readback bounding — a ``kanban_show`` / ``kanban_list`` /
   ``kanban_attachments`` result is cut to a field and payload ceiling and
   prefixed with one evidence-vocabulary label line, so a worker's unbounded
   completion summary cannot flood the main session and a self-reported
   ``completed`` never reads as verified (``kanban_readback.py``).
5. Unarmed remote waits — a ``terminal`` call that starts work on a remote
   with no background process armed to wake the session, or one blocked at
   the human approval gate, gets a per-turn directive naming the two honest
   exits (``remote_wait_nudge.py``). The same pass reads, without changing
   them, ``delegate_task`` and ``cronjob_manage`` results, to record that a
   turn opened by a failed watcher armed its next wake another way.
6. Shell round end -- a ``terminal`` / ``execute_code`` call that changed a
   Python file, in a turn with no ``patch`` / ``write_file`` call, gets the
   round-end export, test and caller notes under its own JSON key, once per
   turn, when one of them names a line (``verify_hooks.annotate_shell_round_end``).
   Only the last call of a model message that is not a read is looked at:
   ``post_api_request`` keeps the message's call ids.
   Hermes calls ``pre_verify`` only after those two tools, so without this a
   shell-only edit gets no round-end check.
7. Full-width diff band padding — tool-result diffs get their painted lines
   padded to a uniform band (``diff_presentation.py``), except Kanban readback
   tools: their serialized records must retain the bound and valid JSON even
   when a string contains Unicode line separators and diff-looking text.

Every transform is fail-open: anything one declines passes through to the
next, and ``None`` from all of them leaves the host result untouched. Order
matters when one result matches more than one pass, which happens two ways.

**An annotating pass and the diff pass** (an execute_code result whose output
embeds a diff): the annotating passes run first so the diff pass still sees
and pads the final string.

**Two annotating passes.** Their tool sets are NOT disjoint: engagement nudges
watch ``read_file`` among their direct-read tools, and truncated-read recovery
watches ``read_file`` alone, so one refused re-read can match both and leave
with both keys. They compose rather than collide because each pass parses the
string it is HANDED and re-serialises it, and each writes a key no other pass
writes (``omh_guidance``, ``omh_engagement``, ``omh_truncated_read``,
``omh_readback``). In this order the nudge lands first, so the recovery pass
parses the already-nudged object and adds its key beside the nudge; neither
reads the other's key, so swapping the two would produce the same two keys in
the other insertion order. The composed case is pinned in
``tests/test_truncated_read_recovery.py``. Code-mode guidance still cannot
meet either of them: it watches ``execute_code`` and nothing else, and
neither can unarmed remote waits, which watches ``terminal`` and nothing
else and writes ``omh_remote_wait``. ``read_file`` is the only tool two
annotating passes share; the full picture is ``execute_code`` for code-mode
guidance, ``{write_file, patch}`` plus ``{read_file, search_files,
web_search, web_extract}`` plus the delegation tools for engagement nudges,
``read_file`` for truncated-read recovery, the ``kanban_*`` readback tools
for kanban bounding, and ``terminal`` for unarmed remote waits. Engagement
nudges deliberately do NOT watch ``terminal``, so no result reaches both of
those. ``tests/test_remote_wait_nudge.py`` derives those sets from the
modules and pins the disjointness, so a pass placed before unarmed remote
waits that widens into ``terminal`` fails there rather than silently sharing
a result.

**The shell round end runs after unarmed remote waits.** It watches
``terminal`` and ``execute_code``, so it can meet both code-mode guidance and
unarmed remote waits on one result. It reads no field of the result (its
evidence is the workspace on disk), parses the string it is handed, and
writes its own key, ``omh_round_end``; running after them, it leaves both of
them the host's own object. The composed case is pinned in
``tests/test_shell_round_end.py``.

**Why unarmed remote waits runs before the shell round end.** It is the
pass which reads terminal-specific outcome fields: ``exit_code`` to know the
command succeeded, ``status`` /
``approval_pending`` for the gate, and ``session_id`` to recognise a
background spawn. No pass before it watches ``terminal``, so it always sees
the host's own object, and every pass that reads host fields runs before the
ones that only add a key or reformat text.
"""

from __future__ import annotations

from collections import Counter
import json
from typing import Any

from ..code_mode_guidance import annotate_execute_code_result
from ..delegation_ledger import annotate_refused_continue
from ..delegation_snapshot import appended, messenger_snapshot
from ..engagement_nudges import annotate_engagement_nudge
from .. import change_checks, claim_guard, cron_sweep, main_session, run_reliability, runtime_paths
from ..kanban_readback import KANBAN_READBACK_TOOLS, transform_kanban_readback
from .. import local_session_status
from ..local_long_horizon import check_false_completion, record_local_tool_outcome
from ..local_middleware import is_local_session_active
from ..local_patch_recovery import augment_patch_failure, classify_patch_result
from ..messenger_gate import GATED_PLATFORMS, session_room_key
from ..messenger_judgement import judged_reply
from ..next_prompt import BLOCK_ONLY_REPLY, without_next_prompt
from ..omher_surface import omher_turn
from ..output_compactor import compact_large_tool_output
from ..persistent_worker import _inside_execute_code_sandbox
from ..remote_wait_nudge import annotate_remote_wait, honest_stop_output, silence_token
from ..syntax_check import annotate_edit_syntax_error
from ..truncated_read_recovery import annotate_truncated_read_recovery
from .diff_presentation import transform_tool_result as _pad_diff_result
from .verify_hooks import _CODE_SUFFIXES, annotate_shell_round_end, restore_round_end_answer

# Failures of the delegation snapshot by exception type; a block that failed is a reply without one.
snapshot_failures: Counter[str] = Counter()


def transform_tool_result(**kwargs: Any) -> str | None:
    """Return the transformed result string, or ``None`` to leave it alone."""
    session_id = str(kwargs.get("session_id", "") or "")
    local = is_local_session_active(session_id)
    hint = None
    patch_outcome = None
    if local:
        # Classify the host's result before display transforms can add text.
        raw_result = kwargs.get("result")
        name = str(kwargs.get("tool_name") or "")
        args = kwargs.get("args") if isinstance(kwargs.get("args"), dict) else None
        failed = kwargs.get("status") == "error"
        if name == "patch":
            parsed, patch_outcome = classify_patch_result(raw_result)
            if failed and patch_outcome == "success":
                patch_outcome = "error"
            failed = patch_outcome != "success"
            hint = local_session_status.record_tool(**{**kwargs, "result": parsed})
        else:
            hint = local_session_status.record_tool(**kwargs)
        record_local_tool_outcome(
            session_id, name, args, raw_result if isinstance(raw_result, str) else "", is_error=failed,
        )
    # Observe before presentation passes can compact a runner's summary.
    edit_note = change_checks.observe(
        session_id, str(kwargs.get("turn_id") or ""), str(kwargs.get("tool_name") or ""),
        kwargs.get("args"), kwargs.get("result"), kwargs.get("status"), _CODE_SUFFIXES,
    )
    out = _transform_tool_result(**kwargs)
    if session_id and kwargs.get("tool_name") not in KANBAN_READBACK_TOOLS and not _inside_execute_code_sandbox():
        note = "\n".join(filter(None, (edit_note, run_reliability.tool_feedback(**kwargs))))
        original = out if out is not None else kwargs.get("result")
        if note and isinstance(original, str):
            try:
                obj = json.loads(original)
            except (ValueError, RecursionError):
                out = f"{original}\n\n{note}"
            else:
                if isinstance(obj, dict) and "omh_run_check" not in obj:
                    obj["omh_run_check"] = note
                    out = json.dumps(obj, ensure_ascii=False)
    if not local:
        return out
    # Last: the recovery appendix is plain text after the host JSON, so every JSON-parsing pass runs first.
    final = out if out is not None else kwargs.get("result")
    if patch_outcome in ("success", "mismatch", "ambiguous"):
        recovered = augment_patch_failure(
            session_id, name, args, final, context=kwargs, outcome=patch_outcome,
        )
        if recovered is not None:
            return recovered
    if hint and isinstance(final, str):
        return f"{final}\n\nOMH edit check: {hint}"
    return out


def _transform_tool_result(**kwargs: Any) -> str | None:
    if claim_guard.turn_truth.is_claim_call(
        kwargs.get("tool_call_id"),
        session_id=kwargs.get("session_id"),
        tool_name=kwargs.get("tool_name"),
    ):
        return None
    session_id = str(kwargs.get("session_id", "") or "")
    annotated = annotate_execute_code_result(
        tool_name=kwargs.get("tool_name"),
        result=kwargs.get("result"),
        session_id=session_id,
    )
    if annotated is not None:
        kwargs = {**kwargs, "result": annotated}
    if kwargs.get("tool_name") == "delegate_task":
        refused = annotate_refused_continue(kwargs.get("args"), kwargs.get("result"), kwargs.get("hermes_home"))
        if refused is not None:
            annotated = refused
            kwargs = {**kwargs, "result": refused}
    nudged = annotate_engagement_nudge(
        tool_name=kwargs.get("tool_name"),
        result=kwargs.get("result"),
        # The same arguments the recovery pass below reads, and the host
        # passes them here already coerced to the tool's schema types
        # (`model_tools.handle_function_call` runs `coerce_tool_args` before
        # dispatch), so two calls that are the same call digest the same. The
        # delegation nudge counts DISTINCT searches, and this is the only
        # thing at this seam that can tell one search twice from two (#1701).
        args=kwargs.get("args"),
        tool_call_id=kwargs.get("tool_call_id") or "",
        turn_id=kwargs.get("turn_id") or "",
        status=str(kwargs.get("status") or ""),
        session_id=session_id,
        # The host passes this seam the identity fields, the result, and the
        # timing — no home (`model_tools._apply_transform_tool_result_hook`).
        # The observer resolves both via runtime_paths, so native profile
        # scope (not a cached launch home) owns its counters and plan reads.
        omh_home=str(kwargs.get("omh_home", "") or ""),
        hermes_home=str(kwargs.get("hermes_home", "") or ""),
    )
    if nudged is not None:
        annotated = nudged
        kwargs = {**kwargs, "result": nudged}
    recovered = annotate_truncated_read_recovery(
        tool_name=kwargs.get("tool_name"),
        # The host passes this seam the call's arguments, already coerced to
        # the tool's schema types (`model_tools.handle_function_call` runs
        # `coerce_tool_args` before dispatch). This pass needs them for the
        # path it keys on and the offset the call asked for.
        args=kwargs.get("args"),
        result=kwargs.get("result"),
        session_id=session_id,
        # The catch it records for the person resolves the home the way the
        # nudge above does: the host passes none, so runtime_paths decides.
        omh_home=str(kwargs.get("omh_home", "") or ""),
    )
    if recovered is not None:
        annotated = recovered
        kwargs = {**kwargs, "result": recovered}
    raw_omh_home = str(kwargs.get("omh_home", "") or "")
    if not raw_omh_home and kwargs.get("tool_name") in KANBAN_READBACK_TOOLS:
        try:
            raw_omh_home = str(runtime_paths.plugin_home())
        except (runtime_paths.RuntimeBindingError, OSError, RuntimeError):
            raw_omh_home = ""
    raw_args = kwargs.get("args")
    kanban_board = str(raw_args.get("board", "") or "") if isinstance(raw_args, dict) else ""
    bounded = transform_kanban_readback(
        kwargs.get("tool_name"),
        kwargs.get("result"),
        omh_home=raw_omh_home or None,
        board=kanban_board,
    )
    if bounded is not None:
        annotated = bounded
        kwargs = {**kwargs, "result": bounded}
    noted = main_session.result_note(kwargs)
    if noted is not None:
        annotated = noted
        kwargs = {**kwargs, "result": noted}
    waited = annotate_remote_wait(
        tool_name=kwargs.get("tool_name"),
        args=kwargs.get("args"),
        result=kwargs.get("result"),
        session_id=session_id,
        # The host's own turn identity, threaded through every tool hook by
        # `model_tools._CallIds.hook_kwargs`. It is this pass's only turn
        # boundary, which is why the directive declines without it.
        turn_id=str(kwargs.get("turn_id", "") or ""),
        hermes_home=str(kwargs.get("hermes_home", "") or ""),
        omh_home=str(kwargs.get("omh_home", "") or ""),
    )
    if waited is not None:
        annotated = waited
        kwargs = {**kwargs, "result": waited}
    # After unarmed remote waits, which must read the host's own terminal object: this pass parses what
    # it is handed and adds its own key. It reads the disk, not the result.
    round_end = annotate_shell_round_end(
        tool_name=kwargs.get("tool_name"),
        args=kwargs.get("args"),
        result=kwargs.get("result"),
        session_id=session_id,
        turn_id=kwargs.get("turn_id"),
        tool_call_id=kwargs.get("tool_call_id"),
    )
    if round_end is not None:
        annotated = round_end
        kwargs = {**kwargs, "result": round_end}
    # Immediate stdlib syntax micro-loop for write_file/patch (local profiles or explicit opt-in; 0 bytes when valid).
    syntax_checked = annotate_edit_syntax_error(
        tool_name=kwargs.get("tool_name"),
        args=kwargs.get("args"),
        result=kwargs.get("result"),
        status=kwargs.get("status"),
        workspace_root=str(kwargs.get("workspace_root", "") or ""),
        hermes_home=str(kwargs.get("hermes_home", "") or ""),
    )
    if syntax_checked is not None:
        annotated = syntax_checked
        kwargs = {**kwargs, "result": syntax_checked}
    # After remote-wait and shell round-end passes so both read untouched host fields and
    # any `omh_*` annotation keys survive alongside compacted `output`.
    # Not for a call of a script: code counts and parses that output, and a shortened one gives a wrong answer without an error.
    compacted = None if _inside_execute_code_sandbox() else compact_large_tool_output(
        tool_name=kwargs.get("tool_name"),
        result=kwargs.get("result"),
        session_id=session_id,
        tool_call_id=kwargs.get("tool_call_id"),
        omh_home=str(kwargs.get("omh_home", "") or ""),
        hermes_home=str(kwargs.get("hermes_home", "") or ""),
    )
    if compacted is not None:
        annotated = compacted
        kwargs = {**kwargs, "result": compacted}
    # Board readbacks are serialized records, not presentation diffs. Python's
    # splitlines() also splits Unicode separators inside JSON strings; padding
    # that text could corrupt JSON and invalidate the final readback ceiling.
    # Apply the same exclusion on a second pass over an already-labelled result.
    if str(kwargs.get("tool_name") or "") in KANBAN_READBACK_TOOLS:
        return annotated
    padded = _pad_diff_result(**kwargs)
    if padded is not None:
        return padded
    return annotated


def _judged_room_key(kwargs: dict[str, Any]) -> str:
    """Room key for invisible-only reply suppression on gated chat platforms (`transform_llm_output` passes `platform`)."""
    if str(kwargs.get("platform") or "").strip().casefold() not in GATED_PLATFORMS:
        return ""
    return session_room_key()


def _strip_next_prompt(text: object) -> str | None:
    stripped = without_next_prompt(text)
    if stripped is None:
        return None
    # Hermes treats an empty output-hook result as unchanged.
    return stripped if stripped.strip() else BLOCK_ONLY_REPLY


def transform_llm_output(**kwargs: Any) -> str | None:
    """The reply without its `omh-next` blocks (`next_prompt`), then every other end-of-turn pass over that reply.

    On an omher turn, `omh-next` is reply text and only the other passes run.
    Otherwise a trailing legacy block goes first, whatever the next-prompt setting, so the persisted row and
    downstream passes see the reply without it. A block that does not end the reply stays.
    """
    strip_legacy = not omher_turn()
    stripped = _strip_next_prompt(kwargs.get("response_text")) if strip_legacy else None
    if stripped is not None:
        kwargs = {**kwargs, "response_text": stripped}
    told = main_session.written(kwargs)
    if told is not None:
        stripped = told
        kwargs = {**kwargs, "response_text": told}
    changed = _transform_reply(strip_legacy=strip_legacy, **kwargs)
    # A pass can bring back text this hook never saw (the round-end sentinel restores the answer `pre_verify`
    # stashed, block and all): strip any trailing next-prompt block before final claim/receipt checks so
    # appended notices sit at the true end and never mask a block.
    if strip_legacy and changed is not None:
        again = _strip_next_prompt(changed)
        if again is not None:
            changed = again
    session_id = str(kwargs.get("session_id") or "")
    reply = changed if changed is not None else (stripped if stripped is not None else kwargs.get("response_text"))
    guard_outcome = (
        claim_guard.check_final_reply(
            session_id=session_id, turn_id=kwargs.get("turn_id"), reply_text=reply,
            relayed=main_session.relays_result(kwargs.get("turn_id")),
        )
        if isinstance(reply, str) and not silence_token(reply)
        else claim_guard.GuardOutcome()
    )
    if is_local_session_active(session_id):
        local_notice = check_false_completion(session_id, reply if isinstance(reply, str) else "")
        # Deduplicate with Proposal 7 receipt_notice on local_profile so failed-test claims emit one notice, not two.
        if local_notice and not guard_outcome.receipt_notice and isinstance(reply, str) and not silence_token(reply):
            # Appended, never rewritten: the CLI prints only the suffix of a reply that starts with the streamed one.
            reply = appended(reply, local_notice)
            changed = reply
    if guard_outcome.notice and isinstance(reply, str) and not silence_token(reply):
        # Appended, never rewritten: preserves streamed prefix and skips [SILENT] markers.
        changed = appended(reply, guard_outcome.notice)
    if isinstance(reply, str) and not silence_token(reply) and (
            paused := cron_sweep.report(runtime_paths.plugin_home(kwargs.get("omh_home")), kwargs.get("platform"),
                                        runtime_paths.plugin_home(kwargs.get("hermes_home"), hermes=True))):
        changed = appended(changed if changed is not None else reply, paused)
    if changed is None:
        return stripped
    return changed


def _transform_reply(*, strip_legacy: bool, **kwargs: Any) -> str | None:
    """The end-of-turn half of unarmed remote waits, then the delegation snapshot.

    Hermes fires this once per turn after the tool loop with ``response_text``,
    ``session_id``, ``model``, ``platform`` and ``turn_id``
    (`agent/turn_finalizer.py::_apply_output_hooks`); the first plugin to
    return a non-empty string wins, so both of OMH's end-of-turn passes are
    composed in this one handler. The honest stop (``remote_wait_nudge.py``)
    reads the latch its tool-result half records, or, on a turn a failed
    watcher's notice opened, the latch ``pre_llm_call`` recorded for it. The delegation snapshot
    (``delegation_snapshot.py``) appends, on a chat platform, a delegated
    run's start block, a count line on a turn its counts changed, or its end
    block. Both append and neither rewrites: the CLI prints only the suffix
    of a transformed reply that starts with the streamed one
    (`cli.py::_post_stream_transform_output`). The host passes no home, so the
    process record resolves the way the tool-result half resolves it.

    Before both, the round-end sentinel: when the turn's reply is the one line
    the consistency check offered (`verify_hooks.ROUND_END_SENTINEL`), it is
    swapped back to the answer the turn stopped with, which `pre_verify`
    stashed. Hermes fires this hook before the final row is persisted, so the
    stored transcript and every caller get that answer byte for byte. This and
    the next-prompt strip (`transform_llm_output`) are two of the places OMH
    replaces a reply instead of appending to it.

    Then the judged messenger room (`messenger_judgement`), on the answer the
    sentinel restored, which can itself be a marker: on a turn `pre_llm_call`
    gave the marker instruction, ``[SHUTUP]`` becomes Hermes' ``[SILENT]`` (the
    thread muted, the 🫡 scheduled), and a silence marker comes back clean.
    Nothing is appended to either, or the marker would stop being one and reach
    the chat. A token at the edge of that turn's answer is removed; every other
    answer passes unchanged.
    """
    restored = restore_round_end_answer(session_id=kwargs.get("session_id"), response_text=kwargs.get("response_text"))
    if restored is not None and strip_legacy:
        # The stashed answer is the model's reply before the round-end check, block and all: it loses its block here,
        # before any pass below appends to it and the block stops being the reply's end.
        without = _strip_next_prompt(restored)
        if without is not None:
            restored = without
    handled, replacement = judged_reply(
        kwargs.get("turn_id"), restored if restored is not None else kwargs.get("response_text"),
        room_key=_judged_room_key(kwargs),
    )
    if handled:
        return replacement if replacement is not None else restored
    if replacement is not None:
        restored = replacement
    if restored is not None:
        kwargs = {**kwargs, "response_text": restored}
    honest = honest_stop_output(
        response_text=kwargs.get("response_text"),
        session_id=kwargs.get("session_id"),
        turn_id=kwargs.get("turn_id"),
        hermes_home=str(kwargs.get("hermes_home", "") or ""),
    )
    changed = honest if honest is not None else restored
    reply = changed if changed is not None else kwargs.get("response_text")
    if not isinstance(reply, str) or not reply.strip():
        return changed
    post = _delegation_snapshot(kwargs, reply)
    return appended(reply, post) if post else changed


def _delegation_snapshot(kwargs: dict[str, Any], reply: str) -> str:
    """The delegation post for ``reply``, or "": a failure in it must not take the honest stop above down with it."""
    try:
        # An unjudged notification can also be silent. A suffix defeats Hermes' whole-reply
        # filter; even building the snapshot would mark an unseen update as posted.
        if silence_token(reply):
            return ""
        return messenger_snapshot(
            session_id=kwargs.get("session_id"), platform=kwargs.get("platform"), model=kwargs.get("model"),
            reply=reply,
        )
    except Exception as exc:  # noqa: BLE001 - the host swallows a raise from this hook, which would also
        # drop the honest stop composed beside it; recorded by type, and the reply goes out without a post.
        snapshot_failures[type(exc).__name__] += 1
        return ""
