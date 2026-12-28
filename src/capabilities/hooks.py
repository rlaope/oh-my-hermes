from __future__ import annotations

from ..plugin_bundle.omh import metadata as _metadata
from ..plugin_bundle.omh.metadata import PROVIDED_HOOKS, PROVIDED_TOOLS
from .schema import HOOK_EVENT_CAPABILITY_SCHEMA_VERSION, PREPARED_NOT_OBSERVED


def hook_manifest() -> dict[str, object]:
    return {
        "schema_version": HOOK_EVENT_CAPABILITY_SCHEMA_VERSION,
        "plugin_tools": _metadata.tool_records(PROVIDED_TOOLS),
        "plugin_hooks": _metadata.hook_records(PROVIDED_HOOKS),
        "wrapper_events": [
            _wrapper_event("prompt_submitted", ("source", "message_length", "message_sha256")),
            _wrapper_event("native_command_registered", ("source", "command", "registration_schema")),
            _wrapper_event("native_command_rendered", ("source", "response_kind", "render_kind")),
            _wrapper_event("status_refresh", ("session_id", "run_id")),
            _wrapper_event("executor_opened", ("session_id", "selected_executor_profile", "external_session_ref")),
            _wrapper_event("session_attached", ("session_id", "external_session_ref")),
            _wrapper_event("result_recorded", ("session_id", "result", "evidence_refs")),
            _wrapper_event("verification_requested", ("session_id", "evidence_refs")),
            _wrapper_event("target_topology_changed", ("agent_count", "target_count", "runtime_ref")),
            _wrapper_event("loop_tick_requested", ("loop_id", "queue_id")),
        ],
        "prepared_is_not": PREPARED_NOT_OBSERVED,
        "source_refs": [
            "src/plugin_bundle/omh/metadata.py",
            "src/plugin_bundle/omh/awareness.py",
            "src/plugin_bundle/omh/plugin.yaml",
            "src/plugin_bundle/omh/__init__.py",
            "src/plugin_bundle/omh/hooks/verify_hooks.py",
            "src/wrapper/contract.py",
            "src/wrapper/native_commands.py",
        ],
    }


def _wrapper_event(name: str, payload_fields: tuple[str, ...]) -> dict[str, object]:
    return {
        "name": name,
        "payload_fields": list(payload_fields),
        "supported_by_plugin_bundle": False,
        "supported_by_wrapper_contract": True,
        "supported_by_cli_backend": True,
        "observed_in_this_environment": False,
        "claim_boundary": "Wrapper event support is a contract; only recorded wrapper/runtime artifacts prove the event happened.",
    }


_cli_backend_surface = _metadata.cli_backend_surface
_hook_payload_fields = _metadata.hook_payload_fields
