"""The `pre_gateway_dispatch` hook: the messenger chat gate (`messenger_gate`)."""

from __future__ import annotations

import logging

from .. import persistent_gateway
from ..messenger_gate import gate_event, workflow_muted
from ..workflow_commands import messenger_workflow, messenger_workflow_candidate

_LOG = logging.getLogger(__name__)


async def pre_gateway_dispatch(event=None, gateway=None, session_store=None, **_kwargs):
    """Skip a Slack or Discord group message that is not for the bot, or arrives in a muted thread.

    Fails open: any error lets Hermes dispatch the message as it would without OMH.
    """
    try:
        result, ack = gate_event(event, gateway)
        if result is None and ack is None:
            # Keep profile routing and database reads on Hermes' context-preserving executor.
            run = getattr(gateway, "_run_in_executor_with_context", None)
            if callable(run):
                if persistent_gateway.candidate(event):
                    return await run(persistent_gateway.route, event, gateway, session_store)
                text = getattr(event, "text", None)
                if messenger_workflow_candidate(text):
                    return await run(_workflow_alias, event, gateway)
    except Exception as exc:  # health: allow BLE001 -- the gate must never stop dispatch; fail open and log
        _LOG.warning("omh messenger gate failed open: %s", type(exc).__name__)
        return None
    if ack is not None:
        await _acknowledge(ack)
    return result


async def _acknowledge(ack) -> None:
    """Await the 🫡 reaction; a failure loses only the reaction, never the skip."""
    try:
        await ack
    except Exception as exc:  # health: allow BLE001 -- a lost reaction must not undo a skip that already stood
        _LOG.info("omh messenger gate reaction failed: %s", type(exc).__name__)


def _workflow_alias(event, gateway) -> dict[str, str] | None:
    """Only rewrite a person's task to its installed skill. The host still owns dispatch."""
    source = event.source
    if source.platform.value not in persistent_gateway.WORKFLOW_PLATFORMS:
        return None
    workflow = messenger_workflow(event.text)
    if workflow is None:
        return None
    alias, expanded = workflow
    if (not persistent_gateway.direct_event(event, source, gateway, command=alias)
            or gateway._is_user_authorized_for_source(source) is not True):
        return None
    target = expanded.split(maxsplit=1)[0][1:]
    if any(gateway._hm_quick_command(key)[1] is not None or gateway._check_slash_access(source, key)
           for key in (alias, target)):
        return None
    # A configured command must never turn this shorthand into an unrelated action.
    try:
        from agent.skill_bundles import resolve_bundle_command_key
        from agent.skill_commands import resolve_skill_command_key
        from hermes_cli.commands import resolve_command
        from hermes_cli.plugins import registered_plugin_command
    except ImportError:
        return None
    if (any(registered_plugin_command(key) or resolve_bundle_command_key(key) for key in (alias, target))
            or (alias != "agents" and resolve_command(alias)) or resolve_command(target)
            or resolve_skill_command_key(alias) or resolve_skill_command_key(target) != "/" + target):
        return None
    if workflow_muted(source):
        return {"action": "skip", "reason": "muted_workflow"}
    if not persistent_gateway.claim_event(event):
        return {"action": "skip", "reason": "duplicate_workflow_event"}
    return persistent_gateway.rewrite(expanded)
