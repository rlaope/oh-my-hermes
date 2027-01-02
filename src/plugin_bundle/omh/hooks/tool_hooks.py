from __future__ import annotations

from .. import cron_policy_gate, main_session, persistent_worker, pr_delivery, runtime_paths, source_policy, turn_truth
from ..delegation_ledger import observe_delegate_call
from ..engagement_nudges import observe_engagement_outcome

from collections import Counter
from collections.abc import Mapping
from datetime import datetime, timezone
import logging
from threading import Lock
from time import monotonic
from typing import Protocol, runtime_checkable

from ..degradation import runtime_binding_degradation
from ..approval_bypass import record_approval_bypass
from ..catch_log import REPEAT_LOOP, record_catch
from ..consistency_trigger import snapshot_before_edit
from ..dag_define_gate import delegate_before_define_directive
from ..messenger_judgement import note_tool_call as note_judged_tool_call
from ..dag_scope_guard import dag_scope_directive
from ..delegation_route_restore import dispatch_route_directive
from ..denial_schema import stamp as stamp_denial
from ..evidence_store_guard import evidence_write_directive
from ..host_observation import host_session_id, observe_plugin_hook_call
from ..impact_check import baseline_before_edit, forget_other_turn
from ..jev_consent import arm_tool_call as arm_jev_tool_call
from ..jev_consent import disarm_tool_call as disarm_jev_tool_call
from ..kanban_dag_guard import GUARDED_TOOLS as KANBAN_DAG_GUARDED_TOOLS
from ..kanban_dag_guard import completion_directive
from ..kanban_lifecycle import (
    kanban_lifecycle_post_tool_observe,
    kanban_lifecycle_pre_tool_directive,
)
from ..native_todo import project_native_todo
from ..plan_stage_gate import plan_stage_edit_directive
from ..pr_delivery_gate import (
    default_build_owner_change_directive,
    delivery_directive,
    grant_change_directive,
    observe_opened_pr,
)
from ..research_receipts import record_fetch_receipts
from ..skill_ownership import managed_skill_edit_directive
from ..tools.evidence_tool import run_verification_command
from ..tool_bursts import (
    record_repeat_refusal,
    record_tool_call,
    record_tool_call_close,
    repeat_call_directive,
    tool_args_digest,
    tool_result_digest,
)
from ..toolcall_rule_faults import record_toolcall_rule_fault
from ..toolcall_rules import toolcall_rule_directive
from .session_attendance import escalation_can_reach_a_person


@runtime_checkable
class _BoardBridge(Protocol):
    """The two names the tool-call hooks need from the board bridge."""

    def pre_agent_board(self, kwargs: Mapping[str, object], *, dry_run: bool = False) -> dict[str, object] | None: ...
    def post_agent_board(self, kwargs: Mapping[str, object]) -> None: ...


def _agent_board_bridge() -> _BoardBridge | None:
    """Return the board bridge, or None when this host has no usable one.

    Deliberately not `except ModuleNotFoundError` with an `omh`-prefixed name
    check. Hermes' loaders keep a half-initialized module in `sys.modules`
    when `exec_module` raises, so this import can resolve to a stub that has
    the module but not the names: an `ImportError` whose `name` is the
    BUNDLE's own dotted path, never `omh`. The old check re-raised exactly
    that, and every tool call logged a hook warning while the bridge was dead
    anyway (#1623). Widening the check to `ImportError` would not have helped
    on its own -- the name it carries still is not `omh` -- so the bridge is
    taken by attribute instead: a module that cannot supply both names is no
    bridge, and one broken module must not take the hook down on every call.

    The module is bound at import, not looked up per call: Hermes can evict
    the plugin's modules from `sys.modules` while these hooks stay registered,
    and a call-time relative import then has no parent package (#1979).
    """
    bridge = _BOARD_BRIDGE_MODULE
    return bridge if isinstance(bridge, _BoardBridge) else None


try:
    from .. import agent_board_bridge as _BOARD_BRIDGE_MODULE
except ImportError:
    _BOARD_BRIDGE_MODULE = None


def _rule_directive_or_recorded_fault(
    *,
    tool_name: object,
    tool_input: object,
    session_id: str,
    omh_home: str,
) -> dict[str, str] | None:
    """Evaluate the person's tool-call rules; on an unexpected failure, allow and record.

    ALLOW, deliberately, and the choice is the point of this handler.

    `toolcall_rules` states its own contract as fail-open, and every failure it
    anticipated already degrades to "no intervention". This covers the ones it
    did not. Blocking instead was rejected twice over. It contradicts the
    contract the rest of that module documents, and it is the shape of #1674:
    one broken state, every tool call of every session refused.

    The narrower "block only what a rule could have matched by tool name" was
    evaluated and rejected on a fact about the schema, not on taste: `tools` is
    optional and an empty scope matches every tool, so a single unscoped rule
    -- the default shape -- makes that filter match every call. For the common
    rules file it IS "block everything", wearing a narrower name.

    What made allowing the worse surprise was that it was SILENT: the host
    logs one WARNING and then DEBUG only, so the person's blocks stop and
    nothing says so. That is what this removes. The fault is counted where
    `omh doctor` reports it, by name, with the last error.

    No context note is injected. A persistent fault fires on every tool call,
    and a banner on that path would repeat for the whole session.
    """
    try:
        return toolcall_rule_directive(
            tool_name=tool_name,
            tool_input=tool_input,
            session_id=session_id,
            omh_home=omh_home,
        )
    except Exception as exc:  # noqa: BLE001 - classified in tests/test_broad_exception_policy.py
        # Broad on purpose: the value here is catching what the rules module
        # did NOT anticipate. A narrower tuple would re-raise exactly the
        # unanticipated type this exists for, and that escape is the
        # unreported allow.
        # The TYPE only, never `str(exc)`. An exception message is free text
        # from whatever raised: a `re.error` quotes the person's own rule
        # pattern, a `KeyError` quotes a key, a handler formatting with `!r`
        # quotes an argument fragment. The record's redaction policy is
        # metadata-only, and a type name is enough for doctor to name the
        # fault.
        record_toolcall_rule_fault(
            tool_name=tool_name,
            error_type=type(exc).__name__,
            observed_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            omh_home=omh_home,
        )
        return None


# Failures of the PR delivery refusal record, by exception type. Diagnostics only.
delivery_record_failures: Counter[str] = Counter()
# The argument that carries what a refused call would have run, per tool.
_REFUSED_TEXT_KEYS = ("command", "data", "code", "path")


def _record_delivery_refusal(
    tool_name: object, tool_input: object, directive: Mapping[str, object], session_id: str, omh_home: str,
    hermes_home: str,
) -> None:
    """Write one row of the PR delivery gate's refusal record; never touches the refusal itself."""
    try:
        text = ""
        if isinstance(tool_input, Mapping):
            text = next((value for key in _REFUSED_TEXT_KEYS
                         if isinstance(value := tool_input.get(key), str) and value), "")
        if not pr_delivery.append_blocked(omh_home, hermes_home, tool_name=str(tool_name or ""), command=text,
                                          reason=str(directive.get("message") or ""), session_id=session_id):
            delivery_record_failures["write_failed"] += 1
    except Exception as exc:  # noqa: BLE001 - classified in tests/test_broad_exception_policy.py
        # The refusal is returned by the caller whatever happens here: a record
        # that raised must not turn a block into a raise the host swallows as
        # "no directive", which would run the refused call.
        delivery_record_failures[type(exc).__name__] += 1


_LOG = logging.getLogger("omh.tool_hooks")
_SLOW_STAGE_SECONDS = 1.0
_WARN_INTERVAL_SECONDS = 60.0
_warn_lock = Lock()
_warn_after: dict[str, float] = {}  # Only the fixed stage names below, shared across profiles.


class _PreToolTiming:
    """Keep the slowest completed stage of one call, including a gate that refused it."""

    def __init__(self) -> None:
        self.started = monotonic()
        self.stage = "turn_state"
        self.slowest = ""
        self.seconds = 0.0

    def enter(self, stage: str) -> None:
        now = monotonic()
        elapsed = now - self.started
        if elapsed > self.seconds:
            self.slowest, self.seconds = self.stage, elapsed
        self.stage, self.started = stage, now

    def report(self) -> None:
        self.enter("finished")
        if self.seconds < _SLOW_STAGE_SECONDS or not _warn_lock.acquire(blocking=False):
            return
        try:
            if self.started < _warn_after.get(self.slowest, 0.0):
                return
            _warn_after[self.slowest] = self.started + _WARN_INTERVAL_SECONDS
            _LOG.warning("slow pre_tool_call stage=%s elapsed_ms=%d", self.slowest, int(self.seconds * 1000))
        except Exception:  # noqa: BLE001 - a host log handler must not undo a refusal
            # A closed log stream or a broken formatter must not undo a refusal.
            pass
        finally:
            _warn_lock.release()


def _stamped(directive: dict[str, object], gate: str, kwargs: Mapping[str, object]) -> dict[str, object]:
    turn_truth.record_gate(kwargs.get("session_id"), kwargs.get("turn_id"), gate, kwargs.get("tool_name"),
                           reason=directive.get("message"))
    return stamp_denial(directive, gate=gate, session_mode=main_session.session_mode(kwargs))


def pre_tool_call(**kwargs: object) -> dict[str, object] | None:
    """Return only host-supported pre-tool directives."""
    if turn_truth.is_pending_claim_call(
        kwargs.get("tool_call_id"),
        session_id=kwargs.get("session_id"),
        tool_name=kwargs.get("tool_name"),
    ):
        return None
    timing = _PreToolTiming()
    try:
        directive = _pre_tool_call(kwargs, timing)
    except Exception:  # Hermes runs the call when this hook raises
        if main_session.relay_create(kwargs):
            return _stamped({"action": "block", "message": "Thread card checks failed."}, "main_session", kwargs)
        if refused := main_session.held(kwargs):
            return _stamped(refused, "main_session", kwargs)
        raise
    if directive and directive.get("action") != "block" and main_session.relay_create(kwargs):
        return _stamped({"action": "block", "message": "Competing card directives. Check the original thread."},
                        "main_session", kwargs)
    gate = "source_policy" if timing.stage == "turn_state" else timing.stage
    # After the gates, so nothing here can skip one: a person's free chat refuses work tools and passes on an answer.
    if not directive or directive.get("action") != "block":
        free_chat = main_session.before_tool(kwargs, _tool_arguments(kwargs))
        if free_chat and (not directive or free_chat["action"] == "block"):
            directive, gate = free_chat, "main_session"
    # Hermes resolves approve after this hook and can dispatch without another preflight.
    # Catch every early approval path, including tool rules and the repeat guard.
    if directive and directive.get("action") == "approve":
        if held := persistent_worker.approval_hold(kwargs):
            directive, gate = held, "persistent_worker"
    if directive and directive.get("action") == "block":
        directive = _stamped(directive, gate, kwargs)
    timing.report()
    return directive


def _pre_tool_call(kwargs: dict[str, object], timing: _PreToolTiming) -> dict[str, object] | None:
    if blocked := source_policy.pre_tool_call(kwargs.get("tool_name"), _tool_arguments(kwargs)):
        return blocked
    # First, before any gate can return early: a new turn's first tool call drops the impact
    # check's state from an earlier turn of this session, whatever happens to the call itself.
    forget_other_turn(str(kwargs.get("session_id", "") or kwargs.get("task_id", "") or ""), kwargs.get("turn_id"))
    # Also first: a judged messenger turn that runs a tool can no longer mute its thread (`messenger_judgement`).
    note_judged_tool_call(kwargs.get("turn_id"), kwargs.get("tool_name"))
    # Also before any gate: the round-end consistency trigger indexes the workspace's Python files at
    # the turn's first call, of any tool, and keeps the pre-edit text of the Python files this call
    # edits, so a call a gate here sends to a person for approval is covered too.
    timing.enter("consistency_snapshot")
    snapshot_before_edit(kwargs, _tool_arguments(kwargs))
    timing.enter("profile_binding")
    if str(kwargs.get("tool_name", "") or "") == "omh_jev_ask":
        # First, before any early return: the call carries the turn it runs
        # in, and `omh_jev_ask` proceeds only when that is the turn whose own
        # request asked for Jev (`jev_consent`).
        arm_jev_tool_call(kwargs.get("session_id"), kwargs.get("turn_id"), kwargs.get("tool_call_id"))
    try:
        omh_root, hermes_root = runtime_paths.plugin_homes(kwargs.get("omh_home"), kwargs.get("hermes_home"))
        omh_home = str(omh_root)
        # Bound the same way as always; kept now because the plan-stage gate
        # resolves the reading session against the Hermes home, and re-binding
        # it there would be a second answer to a question this frame has
        # already asked and already degraded on.
        hermes_home = str(hermes_root)
    except (runtime_paths.RuntimeBindingError, OSError, RuntimeError) as exc:
        # DEGRADE, for every binding fault, including the ones that named a
        # store. This narrows a recorded safety decision, so the trade-off it
        # replaces is restated rather than dropped (#1733).
        #
        # #1674 removed the veto for a session no profile owns and kept it
        # everywhere else, on a reason that was sound in isolation: a refusal
        # that NAMED a store leaves a rules file possibly existing and
        # certainly unread, and an unreadable store cannot authorize a call a
        # rule in it might have blocked.
        #
        # What that reasoning could not see is the case one level down. When
        # the store DOES resolve and the rules file itself cannot be
        # evaluated -- absent, malformed, oversized, permission-denied, or
        # raising something the module never anticipated -- the call is
        # allowed, every time. `toolcall_rules` documents fail-open as its
        # contract, and #1732 rejected blocking on a rule-gate failure by
        # name, calling it the shape of #1674. So OMH allowed the case where it
        # knew exactly which rules file it had failed to read, and refused
        # the case where it could not locate one at all: least informed, most
        # severe. Degrading here makes the ladder monotone. It does not
        # weaken the rules file, which still blocks whenever it loads and
        # matches.
        #
        # What this costs, stated plainly: while a home cannot bind, no tool
        # call in it is checked against the person's rules. That window is
        # real. It is the same window a malformed rules file already opens,
        # it closes when the binding is repaired, and it is not a defence
        # against the actor it resembles -- anyone able to corrupt a profile
        # config can equally delete the rules file or point `omh_home` at an
        # empty store.
        #
        # What it buys: one control character in a profile `config.yaml` no
        # longer blocks every tool call of every session in that home. The
        # host validator OMH binds through raises on that byte, on every
        # call, for as long as it is there (measured against the installed
        # `hermes_cli.config`).
        #
        # No retry. Of the writers that can leave that config unreadable,
        # only a person's editor saving in place is transient, and its window
        # is that writer's own syscalls rather than a microsecond; Hermes and
        # OMH both replace the file atomically and cannot produce the state
        # at all. Everything else reaching here is a persistent property of a
        # config, a path or the host, where a retry would double the cost of
        # every tool call for as long as the fault lasts.
        #
        # On THIS hook the result is a SILENT allow, stated plainly rather
        # than dressed up, for two separate reasons neither of which this
        # handler can fix. Nothing is written to a store because there is no
        # store -- that is what the fault means, and writing to a fallback
        # home would be the cross-profile write this binding path exists to
        # prevent. And the returned payload is not a record either: Hermes
        # reads `action` from a `pre_tool_call` result and skips every other
        # shape (`hermes_cli/plugins.py`,
        # `_get_pre_tool_call_directive_details`), while a hook result's
        # `context` is consumed on the `pre_llm_call` path only
        # (`agent/turn_context.py`). `observe_plugin_hook_call` sits below
        # this return and is not reached.
        #
        # What an operator can still see, on the same fault. `pre_llm_call`
        # returns this same degradation and its `context` IS injected into
        # the turn, once per turn, which is the surface where naming the
        # exception type earns its place. And for the config-fault class the
        # host reports itself: a backup copy of the broken file plus a
        # stderr warning naming the YAML error and its position, once per
        # process per file signature.
        return runtime_binding_degradation(exc)
    timing.enter("session_observation")
    _ = observe_plugin_hook_call("pre_tool_call", kwargs, bound_homes=(omh_root, hermes_root))
    session_id = str(kwargs.get("session_id", "") or kwargs.get("task_id", "") or "")
    # The approval-bypass ledger observes session state, not this call's
    # outcome, so it ticks before the rule gate — a blocked call still sees
    # the same Shift+Tab flag.
    record_approval_bypass(omh_home=omh_home, session_id=session_id)
    # User-authored toolcall rules intervene first: a block directive is the
    # strongest host-supported response (hermes_cli/plugins.py,
    # `_get_pre_tool_call_directive_details`: "``block`` vetoes the tool call
    # outright (the message becomes the tool result the model sees)"). The
    # host passes the tool arguments as ``args``; ``tool_input`` is accepted
    # for bundle-internal callers and tests.
    tool_input = _tool_arguments(kwargs)
    # Every gate below that can answer `approve` returns through
    # `_route_gated`, so a `delegate_task` behind a person's yes still runs
    # on its own route (#2251).
    route_gate = {"kwargs": kwargs, "tool_input": tool_input, "omh_home": omh_home, "hermes_home": hermes_home}
    timing.enter("tool_rules")
    rule_directive = _rule_directive_or_recorded_fault(
        tool_name=kwargs.get("tool_name"),
        tool_input=tool_input,
        session_id=session_id,
        omh_home=omh_home,
    )
    # A rule's `block` returns here. A rule's `approve` (an `"effect": "ask"`
    # rule) is held instead: a person's yes must not let through a call a
    # gate below would refuse, so every gate down to the kanban gate still
    # runs, any `block` among them wins, and the held ask is returned only
    # when none blocks (`_veto_over_ask`).
    pending_ask: dict[str, object] | None = None
    if rule_directive is not None:
        if rule_directive.get("action") != "approve":
            # A blocked call never dispatches, so it must not tick the
            # parallel-shot burst ledger (its claim boundary is "the host
            # dispatched the calls as one batch").
            return _route_gated(rule_directive, **route_gate)
        pending_ask = rule_directive
    # An edit to a skill OMH installed is refused with a pointer to where the
    # lesson goes (`skill_ownership`). After the person's own rules, before
    # anything that records a dispatch, for the same reason as the guards
    # below; it reads only `skill_manage`, and the background-review fork
    # reaches this hook too.
    timing.enter("write_policy")
    ownership_directive = managed_skill_edit_directive(
        tool_name=kwargs.get("tool_name"),
        tool_input=tool_input,
        omh_home=omh_home,
        hermes_home=hermes_home,
    )
    if ownership_directive is not None:
        return _route_gated(_veto_over_ask(ownership_directive, pending_ask), **route_gate)
    # A `write_file`/`patch` into a store OMH's own code keeps (ledgers, dag
    # runs, decision gates, fetch receipts, todos) is refused: a line written
    # by a tool call reads exactly like one OMH observed (`evidence_store_guard`).
    # Same place as the ownership refusal and for the same reason.
    evidence_directive = evidence_write_directive(
        tool_name=kwargs.get("tool_name"),
        tool_input=tool_input,
        task_id=kwargs.get("task_id"),
        omh_home=omh_home,
        hermes_home=hermes_home,
    )
    if evidence_directive is not None:
        return _route_gated(_veto_over_ask(evidence_directive, pending_ask), **route_gate)
    # Only the person turns the PR delivery grant on or off, so a command
    # that would is refused in every session; and in a session nobody can
    # answer, a forge command outside what the grant covers -- or inside it
    # with the grant off -- is refused (`pr_delivery_gate`, owner-approved
    # 2026-11-23). Beside the other refusals of OMH's own, which an ask
    # rule never overrides.
    # The standing default dag-ulw build owner is the person's too (#3289): its command, and a write of its key into
    # setup-profile.json, are refused in every session the same way.
    timing.enter("delivery_policy")
    owner_change = default_build_owner_change_directive(tool_name=kwargs.get("tool_name"), tool_input=tool_input)
    if owner_change is not None:
        return _route_gated(_veto_over_ask(owner_change, pending_ask), **route_gate)
    delivery = grant_change_directive(tool_name=kwargs.get("tool_name"), tool_input=tool_input) or delivery_directive(
        tool_name=kwargs.get("tool_name"),
        tool_input=tool_input,
        session_id=session_id,
        omh_home=omh_home,
        hermes_home=hermes_home,
        task_id=kwargs.get("task_id"),
        unattended=main_session.unwritten(kwargs.get("turn_id")),
    )
    if delivery is not None:
        _record_delivery_refusal(kwargs.get("tool_name"), tool_input, delivery, session_id, omh_home, hermes_home)
        return _route_gated(_veto_over_ask(delivery, pending_ask), **route_gate)
    # A cron job nobody asked for, or one with no bound, is refused (`cron_policy_gate`).
    timing.enter("cron_policy")
    cron = cron_policy_gate.directive({**kwargs, "omh_home": omh_home, "hermes_home": hermes_home}, tool_input)
    if cron is not None:
        return _route_gated(_veto_over_ask(cron, pending_ask), **route_gate)
    # A dag-ulw node's child writing outside its node's write scope is refused
    # (`dag_scope_guard`): the scope was checked at define and never again.
    timing.enter("dag_scope")
    scope_directive = dag_scope_directive(
        tool_name=kwargs.get("tool_name"),
        tool_input=tool_input,
        session_id=session_id,
        task_id=kwargs.get("task_id"),
        omh_home=omh_home,
        hermes_home=hermes_home,
        run_command=run_verification_command,
    )
    if scope_directive is not None:
        return _route_gated(_veto_over_ask(scope_directive, pending_ask), **route_gate)
    # The repeat guard runs after the user's own rules and before anything
    # that observes a dispatch, for the same reason: it intervenes on a
    # call, so nothing downstream may record that call as having happened.
    # Hashed once here and handed to the gate, the interception counter and
    # the ledger, so a tool call canonicalizes its arguments exactly once.
    # `block` at the first stage and `approve` at the second are both
    # host-supported here (hermes_cli/plugins.py,
    # `_get_pre_tool_call_directive_details`: "``{"action": "approve",
    # "message", "rule_key"?}`` (escalate ANY tool to the human-approval
    # gate; ``rule_key`` picks the ``[a]lways`` allowlist grain)").
    timing.enter("repeat_policy")
    args_digest = tool_args_digest(tool_input)
    # Stage two asks a person. Where there is none, the host resolves the
    # gate without one -- blocking with its own wording under the `deny`
    # default, and AUTO-APPROVING under `approvals.unattended_mode: approve`,
    # which would run the very call stage one was refusing. So the escalation
    # is withheld and stage one's block stands (`session_attendance`).
    #
    # Computed once and used twice: the gate decides this call with it, and
    # the ledger records it. `escalation_can_reach_a_person` reads two
    # process-global maps, and the HUD reader runs in a DIFFERENT process --
    # the OMH TUI polls it from its own every two seconds -- where both maps
    # are empty and the predicate would answer "attended" for every session. So
    # the reader takes the recorded answer instead of asking again, and this
    # is the one place that answer is produced (#1687).
    escalation_allowed = not main_session.unwritten(kwargs.get("turn_id")) and escalation_can_reach_a_person(
        session_id, omh_home=omh_home)
    repeat_directive = repeat_call_directive(
        tool_name=kwargs.get("tool_name"),
        args_digest=args_digest,
        session_id=session_id,
        omh_home=omh_home,
        escalation_allowed=escalation_allowed,
    )
    if repeat_directive is not None:
        # Counted as intercepted, not as a call: it is what moves the
        # streak from the block stage to the approval stage, and it is
        # deliberately not evidence that the call ran or that the person
        # denied it. OMH never observes how the host's gate was answered.
        counted = record_repeat_refusal(
            tool_name=kwargs.get("tool_name"),
            args_digest=args_digest,
            session_id=session_id,
            omh_home=omh_home,
        )
        # The person sees the streak once, at its first refusal; the ones
        # after it are the same loop (`catch_log`).
        if counted is not None and counted["intercepted"] == 1:
            record_catch(omh_home, session_id, REPEAT_LOOP, period=counted["period"], laps=counted["laps"])
        return _route_gated(_veto_over_ask(repeat_directive, pending_ask), **route_gate)
    # The plan-stage gate sits here for the same reason the two guards above
    # it do: it intervenes on a call, so nothing that observes a dispatch may
    # run first. Ordered after them because they answer about THIS call --
    # the person's own rules, then a call this session is repeating -- while
    # this one answers about the run the call belongs to, and a call that is
    # already being refused is not a call an unaccepted plan needs to ask
    # about. It reads only `write_file` and `patch`; every other tool leaves
    # on a set membership.
    timing.enter("plan_policy")
    plan_stage_directive = plan_stage_edit_directive(
        tool_name=kwargs.get("tool_name"),
        session_id=session_id,
        omh_home=omh_home,
        hermes_home=hermes_home,
        escalation_allowed=escalation_allowed,
    )
    if plan_stage_directive is not None:
        # Nothing is recorded. Unlike the repeat guard, whose ledger IS what
        # advances its stage ladder, this gate has no ladder: it asks the same
        # question until the record says the plan was accepted, and the host's
        # own allowlist is what remembers a person's answer. A counter here
        # would be a second record of the same fact, and OMH cannot observe
        # how the gate was answered anyway.
        return _route_gated(_veto_over_ask(plan_stage_directive, pending_ask), **route_gate)
    # A dag-ulw turn's first markerless `delegate_task`, before the run is
    # defined, goes back to `omh_dag define` once (`dag_define_gate`). Before
    # anything records a dispatch, like the gates above: it dispatches nothing.
    dag_define_directive = delegate_before_define_directive(
        tool_name=kwargs.get("tool_name"),
        tool_input=tool_input,
        session_id=session_id,
        turn_id=kwargs.get("turn_id"),
        omh_home=omh_home,
        hermes_home=hermes_home,
    )
    if dag_define_directive is not None:
        return _route_gated(_veto_over_ask(dag_define_directive, pending_ask), **route_gate)
    # Fail-closed OMH Kanban verification & parent-lineage gate for tasks with
    # registered OMH contracts (uncontracted tasks pass through unchanged).
    timing.enter("kanban_policy")
    lifecycle_directive = kanban_lifecycle_pre_tool_directive(
        tool_name=kwargs.get("tool_name"),
        tool_input=tool_input,
        omh_home=omh_home,
        hermes_home=hermes_home,
    )
    if lifecycle_directive is not None:
        return _route_gated(_veto_over_ask(lifecycle_directive, pending_ask), **route_gate)
    if kwargs.get("tool_name") in KANBAN_DAG_GUARDED_TOOLS:
        verification = completion_directive(
            tool_input=tool_input, session_id=host_session_id(kwargs), omh_home=omh_home, hermes_home=hermes_home,
            tool_name=str(kwargs.get("tool_name")),
        )
        if verification is not None:
            return _route_gated(_veto_over_ask(verification, pending_ask), **route_gate)
    # No gate above refused, so the rule's held ask goes to the person now,
    # before anything below records a dispatch; `_route_gated` still runs
    # the route gate under it, as for every other `approve`. The board's own
    # refusal is read first without reserving the call (`dry_run`): a call it
    # would refuse is refused now, and one the person may still turn down is
    # not claimed; a yes then reaches the real admission below as usual.
    timing.enter("dispatch_policy")
    if pending_ask is not None:
        board = _agent_board_bridge()
        board_refusal = board.pre_agent_board(kwargs, dry_run=True) if board is not None else None
        if board_refusal is not None:
            return board_refusal
        return _route_gated(pending_ask, **route_gate)
    # Last of the gates, so it writes only for a call nothing above refused:
    # a `delegate_task` spawn runs on the route its OWN conversation set,
    # which is put back in the profile-wide `delegation.*` keys here if
    # another session replaced it, and is refused rather than dispatched on
    # that session's route when it cannot be (#2251). A gate above that asks
    # a person (`approve`) still runs it, through `_route_gated`.
    route_directive = _route_directive(kwargs, tool_input, omh_home, hermes_home)
    if route_directive is not None and "action" in route_directive:
        return dict(route_directive)
    # A dispatch that goes ahead on a fallback carries a note with no
    # `action`, returned at the end so nothing between is skipped. Hermes
    # passes over such a result; it is there to be read, not obeyed.
    route_note = route_directive
    # Only the normal host loop invokes native Kanban tools. Correlation runs
    # after OMH's user veto; it never dispatches or grants a native permission.
    bridge = _agent_board_bridge()
    if bridge is not None:
        board_directive = bridge.pre_agent_board(kwargs)
        if board_directive is not None:
            return board_directive
    # Opt-in cross-file impact check: a call that reached this point will
    # dispatch, so the errors of the files importing what it edits are
    # recorded now, before the edit lands (`impact_check`). Off by default;
    # it returns at once for every other tool.
    worker = persistent_worker.before(hermes_home, omh_home, kwargs, tool_input)
    if worker is not None:
        return worker
    timing.enter("impact_baseline")
    baseline_before_edit(kwargs, tool_input)
    # Tick the parallel-shot ledger and, when the host supplies a
    # tool_call_id, open the in-flight entry post_tool_call closes. This is
    # the only place OMH can see either fact. The same write advances this
    # session's repeat streak, which is why the guard above counts only
    # calls that actually reached dispatch.
    timing.enter("tool_burst")
    record_tool_call(
        kwargs.get("tool_name"),
        omh_home=omh_home,
        tool_call_id=kwargs.get("tool_call_id"),
        turn_id=kwargs.get("turn_id"),
        args_digest=args_digest,
        session_id=session_id,
        escalation_allowed=escalation_allowed,
    )
    return dict(route_note) if route_note is not None else None


def post_tool_call(**kwargs: object) -> dict[str, object] | None:
    """Close the in-flight ledger entry pre_tool_call opened for this call.

    A supported Hermes observer hook (`install/hook_integrity.py`
    `HOOK_REVIEWS["post_tool_call"]`), paired with pre_tool_call by
    tool_call_id. It never blocks or rewrites a tool result -- it only
    closes the exact in-flight state the HUD's liveness signal reads, which
    is what tells "stopped with an incomplete todo item" apart from "still
    running" and keeps the parallel-shot badge from lingering past the ring
    ceiling. A host that omits tool_call_id is a silent no-op here; the
    entry pre_tool_call never opened simply never closes early.

    It also digests what the call returned, which is the one thing
    `pre_tool_call` structurally cannot see and the whole of what tells a
    loop from a poll (#1706). The digest is metadata under the same rule
    as the argument digest -- a length and a bounded one-way hash, never
    the text -- and a result this seam cannot digest leaves the entry
    unknown, which degrades the guard to the argument comparison it
    shipped with rather than to a refusal.

    And it is the one place a native `todo_list` write is seen, so it
    projects that list into the session's plan todo record (`native_todo`):
    one checklist for the HUD and the plan guards whichever tool holds the
    steps. The projection writes only OMH's own record and never touches
    the tool result.

    A successful ``web_extract``, ``browser_navigate`` or ``web_search``
    leaves one fetch receipt per URL (`research_receipts`): hashes, lengths
    and a query-free display URL, never page text, titles or arguments.
    """
    if turn_truth.is_claim_call(
        kwargs.get("tool_call_id"),
        session_id=kwargs.get("session_id"),
        tool_name=kwargs.get("tool_name"),
    ):
        return None
    if str(kwargs.get("tool_name", "") or "") == "omh_jev_ask":
        # First, before any early return: the call is finished, so its arm
        # no longer contests another turn's call (`jev_consent`).
        disarm_jev_tool_call(kwargs.get("session_id"), kwargs.get("tool_call_id"))
    turn_truth.record_tool(kwargs)
    try:
        omh_root, hermes_root = runtime_paths.plugin_homes(kwargs.get("omh_home"), kwargs.get("hermes_home"))
        omh_home = str(omh_root)
        hermes_home = str(hermes_root)
    except (runtime_paths.RuntimeBindingError, OSError, RuntimeError) as exc:
        return runtime_binding_degradation(exc)
    persistent_worker.after(hermes_home, omh_home, kwargs, _tool_arguments(kwargs))
    main_session.after_tool(kwargs, _tool_arguments(kwargs))
    _ = observe_plugin_hook_call("post_tool_call", kwargs, bound_homes=(omh_root, hermes_root))
    observe_engagement_outcome(
        tool_name=kwargs.get("tool_name"), result=kwargs.get("result"),
        args=_tool_arguments(kwargs), session_id=str(kwargs.get("session_id") or ""),
        tool_call_id=kwargs.get("tool_call_id") or "", turn_id=kwargs.get("turn_id") or "",
        status=str(kwargs.get("status") or ""), omh_home=omh_home,
        hermes_home=hermes_home,
    )
    _ = project_native_todo(
        tool_name=kwargs.get("tool_name"), args=_tool_arguments(kwargs),
        result=kwargs.get("result"), status=kwargs.get("status"),
        session_ref=host_session_id(kwargs), omh_home=omh_home, hermes_home=hermes_home,
    )
    # Each URL a successful web tool opened or listed leaves a metadata-only
    # receipt under the dispatching session (`research_receipts`), so a cited
    # URL can later be matched against what this session tree really fetched.
    # A `refused` label is not dropped: the writer counts it in
    # `receipt_declines` and the session's `.refused` sidecar, which
    # `omh research receipts verify` reports as `receipt_refusals`.
    _ = record_fetch_receipts(
        tool_name=kwargs.get("tool_name"), args=_tool_arguments(kwargs),
        result=kwargs.get("result"), status=kwargs.get("status"),
        session_id=host_session_id(kwargs), tool_call_id=kwargs.get("tool_call_id"),
        turn_id=kwargs.get("turn_id"), omh_home=omh_home,
    )
    bridge = _agent_board_bridge()
    if bridge is not None:
        bridge.post_agent_board(kwargs)
    kanban_lifecycle_post_tool_observe(
        tool_name=kwargs.get("tool_name"),
        tool_input=_tool_arguments(kwargs),
        result=kwargs.get("result"),
        status=str(kwargs.get("status", "") or ""),
        omh_home=omh_home,
        hermes_home=hermes_home,
    )
    record_tool_call_close(
        kwargs.get("tool_call_id"),
        omh_home=omh_home,
        session_id=str(kwargs.get("session_id", "") or kwargs.get("task_id", "") or ""),
        tool_name=kwargs.get("tool_name"),
        # The same canonicalization `pre_tool_call` applied to the same
        # dict: the host coerces a call's arguments once, before either
        # hook sees them (`model_tools.handle_function_call` runs
        # `coerce_tool_args` first), so the two digests agree. If another
        # plugin rewrote them in between with a `modify` directive they
        # will not, and the entry simply stays unknown.
        args_digest=tool_args_digest(_tool_arguments(kwargs)),
        # A blocked call's "result" is the refusal, not the tool's answer,
        # and on this guard's own blocks it is OMH's message about the
        # loop. Digesting it wrote a foreign value into the history of a
        # SIBLING call that really ran -- they match on tool and
        # arguments, which is all `_fill_result_digest` can compare -- so
        # the cycle chain broke and the ladder restarted. Measured on a
        # period-1 loop of 20 calls: dispatched two at a time the guard
        # blocked once and never escalated, where #1708 escalated at call
        # 13 at any width. The host states this in a structured field
        # rather than in the text (`model_tools.handle_function_call`
        # emits `status="blocked"` on exactly that path), so the field is
        # what is read -- never the wording of the message.
        #
        # This guard is exactly one host string wide, and the degradation
        # is silent, so it is worth naming: a `post_tool_call` that omits
        # `status`, or sends anything other than `blocked`, restores the
        # defect in full -- one block and no escalation under concurrent
        # dispatch -- and the symptom looks like a guard that is working.
        # It is correct on this host because
        # `model_tools.handle_function_call` is the only emitter and the
        # literal is lowercase `blocked`; a host that changes either
        # needs this read changed with it.
        result_digest=(
            ""
            if str(kwargs.get("status", "") or "").strip().lower() == "blocked"
            else tool_result_digest(kwargs.get("result"))
        ),
    )
    # A `delegate_task` call's own result ties each child `subagent_start`
    # reported to its call, task index and delegation (`delegation_ledger`).
    # A blocked call's result is a refusal, not Hermes' dispatch handle.
    if kwargs.get("tool_name") == "delegate_task" and str(kwargs.get("status", "") or "").lower() != "blocked":
        observe_delegate_call(kwargs)
    # The record of which PRs this bot opened: a grant-allowed `gh pr create`
    # whose own output named the new PR (`pr_delivery_gate`). A blocked call
    # opened nothing.
    if str(kwargs.get("status", "") or "").lower() != "blocked":
        _ = observe_opened_pr(
            tool_name=kwargs.get("tool_name"), tool_input=_tool_arguments(kwargs), result=kwargs.get("result"),
            session_id=str(kwargs.get("session_id", "") or kwargs.get("task_id", "") or ""),
            omh_home=omh_home, hermes_home=hermes_home,
        )
    return None


def _route_directive(
    kwargs: Mapping[str, object], tool_input: object, omh_home: str, hermes_home: str
) -> dict[str, object] | None:
    return dispatch_route_directive(
        tool_name=kwargs.get("tool_name"),
        tool_input=tool_input,
        session_id=host_session_id(dict(kwargs)),
        task_id=str(kwargs.get("task_id", "") or "").strip(),
        omh_home=omh_home,
        hermes_home=hermes_home,
    )


def _route_gated(
    directive: Mapping[str, object],
    *,
    kwargs: Mapping[str, object],
    tool_input: object,
    omh_home: str,
    hermes_home: str,
) -> dict[str, object]:
    """An earlier gate's directive, with the route gate still run under an `approve`.

    An `approve` lets the call through once a person says yes, so a
    `delegate_task` spawn behind one still has to run on its own route
    (#2251 review): the route gate's block wins, since Hermes ranks `block`
    above `approve`, and otherwise the approve stands with the route already
    in the keys. The route is written BEFORE the person answers, so the wait
    for that answer is part of the window in which another session's write
    can still replace it. A `block` needs nothing: the call never dispatches.
    """
    if directive.get("action") == "approve":
        route_directive = _route_directive(kwargs, tool_input, omh_home, hermes_home)
        if route_directive is not None and "action" in route_directive:
            return dict(route_directive)
        if route_directive is not None:
            return {**directive, **route_directive}
    return dict(directive)


def _veto_over_ask(
    directive: Mapping[str, object], pending_ask: Mapping[str, object] | None
) -> Mapping[str, object]:
    """A later gate's `block` over a toolcall rule's held ask; otherwise the ask.

    This hook returns one directive, so it ranks the way Hermes ranks across
    plugins (`hermes_cli/plugins.py`, `_get_pre_tool_call_directive_details`):
    `block` over `approve`, and among approves the first, which is the rule's.
    """
    if pending_ask is None or directive.get("action") == "block":
        return directive
    return pending_ask


def _tool_arguments(kwargs: Mapping[str, object]) -> object:
    """This call's arguments, read the same way on both tool hooks.

    The host passes them as ``args``; ``tool_input`` is the bundle-internal
    and test spelling. One order, in one place, because the two hooks
    reading it in opposite orders meant a caller supplying both digested
    two different dicts at `pre_tool_call` and `post_tool_call`, so the
    history entry stayed unknown -- degrading correctly, for the wrong
    reason, invisibly.
    """
    return kwargs.get("tool_input") if "tool_input" in kwargs else kwargs.get("args")
