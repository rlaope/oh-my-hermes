from __future__ import annotations

PROVIDED_TOOLS = (
    "lsp_definition",
    "lsp_diagnostics",
    "lsp_references",
    "lsp_rename",
    "omh_agent_board",
    "omh_dag",
    "omh_decision_gate",
    "omh_delegate_route",
    "omh_gather_evidence",
    "omh_jev_ask",
    "omh_loop",
    "omh_memory",
    "omh_omher_terminal",
    "omh_role",
    "omh_run_summary",
    "omh_status",
    "omh_todo",
    "omh_ui",
)
REQUIRED_HOOKS = ("on_session_end", "pre_llm_call", "pre_tool_call")
# post_tool_call is optional for the plugin as a whole. Without it the HUD
# retains burst-only behavior and agent-board preparation names the missing
# capability; no native board action may be armed for receipt correlation.
OPTIONAL_HOOKS = (
    "api_request_error",
    "kanban_task_blocked",
    "kanban_task_claimed",
    "kanban_task_completed",
    "on_human_input_request",
    "on_session_finalize",
    "on_session_reset",
    "on_session_start",
    "on_skill_lifecycle",
    "post_api_request",
    "post_compaction",
    "post_llm_call",
    "post_tool_call",
    "pre_api_request",
    "pre_gateway_dispatch",
    "pre_verify",
    "subagent_start",
    "subagent_stop",
    "transform_api_error_classification",
    "transform_llm_output",
    "transform_tool_result",
)
# Sorted rather than concatenated: several downstream readers (the real
# loader observation's alphabetized registration report, the plugin.yaml
# `provides_hooks` conformance check) compare against this tuple's literal
# order, and required/optional membership stays independently checkable via
# REQUIRED_HOOKS/OPTIONAL_HOOKS regardless of where a hook sorts.
PROVIDED_HOOKS = tuple(sorted(REQUIRED_HOOKS + OPTIONAL_HOOKS))

TOOL_FILE_STEMS = {
    "lsp_definition": "lsp_nav_tool",
    "lsp_diagnostics": "lsp_nav_tool",
    "lsp_references": "lsp_nav_tool",
    "lsp_rename": "lsp_nav_tool",
    "omh_agent_board": "agent_board_tool",
    "omh_dag": "dag_tool",
    "omh_decision_gate": "decision_gate_tool",
    "omh_delegate_route": "delegate_route_tool",
    "omh_gather_evidence": "evidence_tool",
    "omh_jev_ask": "jev_ask_tool",
    "omh_loop": "loop_tool",
    "omh_memory": "memory_tool",
    "omh_omher_terminal": "omher_terminal_tool",
    "omh_role": "role_tool",
    "omh_run_summary": "run_summary_tool",
    "omh_status": "status_tool",
    "omh_todo": "todo_tool",
    "omh_ui": "ui_tool",
}

TOOLS_REQUIRING_ROLE_CATALOG = frozenset({"omh_role"})

# The name Hermes' `memory.provider` config key must carry for OMH's provider to
# load. Hermes runs at most one external provider, so selecting it is an opt-in
# the operator makes, never something setup does on their behalf.
MEMORY_PROVIDER_NAME = "omh"


def tool_records(names: tuple[str, ...]) -> list[dict[str, object]]:
    return [
        {
            "name": name,
            "supported_by_plugin_bundle": True,
            "supported_by_wrapper_contract": name in {"omh_status"},
            # A host without the plugin can still reach these through the
            # command line. `omh_loop` belongs here because `omh loop`
            # covers every action the tool exposes and more, so a host that
            # cannot load the tool loses no Loop capability -- only the
            # shell-free path to it.
            "supported_by_cli_backend": name in {"omh_loop"},
            "cli_backend_surface": cli_backend_surface(name),
            "observed_in_this_environment": False,
        }
        for name in names
    ]


def hook_records(names: tuple[str, ...]) -> list[dict[str, object]]:
    return [
        {
            "name": name,
            "supported_by_plugin_bundle": True,
            "payload_fields": hook_payload_fields(name),
            "claim_boundary": "Hook availability is not proof that Hermes loaded or invoked the plugin.",
            "observed_in_this_environment": False,
        }
        for name in names
    ]


def cli_backend_surface(name: str) -> str:
    if name == "omh_loop":
        return "omh loop"
    if name == "omh_todo":
        return "omh runtime todo"
    return ""


def hook_payload_fields(name: str) -> list[str]:
    if name == "pre_llm_call":
        return [
            "omh_awareness_primer",
            "omh_context_brief",
            "omh_route_hint",
            "omh_degradation",
            "omh_active_workflow",
            "omh_context_budget",
            "bounded_status_context",
            "redacted",
        ]
    if name == "pre_tool_call":
        return ["context", "action", "message"]
    if name == "post_tool_call":
        # A pure observer: it closes the in-flight ledger entry for the HUD
        # liveness signal and never returns a directive to the host.
        return []
    if name == "on_session_end":
        return ["session_summary", "metadata_only"]
    if name == "pre_verify":
        return ["coding", "attempt", "changed_path_count", "changed_path_categories", "action", "message", "redacted"]
    return []


def compact_playbook(playbook: dict[str, object]) -> dict[str, object]:
    first_stage = playbook.get("first_stage")
    return {
        "id": str(playbook.get("id") or ""),
        "display_name": str(playbook.get("display_name") or playbook.get("id") or ""),
        "summary": str(playbook.get("summary") or ""),
        "owner_role": str(playbook.get("primary_owner_role") or "guide"),
        "first_stage": first_stage if isinstance(first_stage, dict) else {},
        "available_wrapper_actions": [
            str(action)
            for action in playbook.get("available_wrapper_actions", [])
            if str(action)
        ][:8],
    }
