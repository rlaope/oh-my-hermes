from __future__ import annotations

from typing import Any

# Every tool name registered by `register()` in the parent package, in
# registration order. Kept as data so a check can walk the tool surface
# without importing the Hermes registration context; parity with the
# `register()` body is a test, not a convention.
BUILTIN_TOOL_NAMES: tuple[str, ...] = (
    "lsp_definition",
    "lsp_diagnostics",
    "lsp_references",
    "lsp_rename",
    "omh_agent_board",
    "omh_dag",
    "omh_delegate_route",
    "omh_decision_gate",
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


def _parameter(kind: str, description: str) -> dict[str, str]:
    return {"type": kind, "description": description}


def _string_choice(choices: list[str], description: str) -> dict[str, Any]:
    return {"type": "string", "enum": choices, "description": description}


def builtin_tool_schemas() -> tuple[dict[str, Any], ...]:
    """Return every registered omh tool schema, name-sorted.

    Imports live inside the function for the same reason `register()` does it:
    the plugin bundle is loaded by Hermes, and a module-level import graph here
    would pull every tool module in on package import.
    """
    from .agent_board_tool import OMH_AGENT_BOARD_SCHEMA
    from .dag_tool import OMH_DAG_SCHEMA
    from .delegate_route_tool import OMH_DELEGATE_ROUTE_SCHEMA
    from .decision_gate_tool import OMH_DECISION_GATE_SCHEMA
    from .evidence_tool import OMH_EVIDENCE_SCHEMA
    from .jev_ask_tool import OMH_JEV_ASK_SCHEMA
    from .loop_tool import OMH_LOOP_SCHEMA
    from .lsp_nav_tool import (
        OMH_LSP_DEFINITION_SCHEMA,
        OMH_LSP_DIAGNOSTICS_SCHEMA,
        OMH_LSP_REFERENCES_SCHEMA,
        OMH_LSP_RENAME_SCHEMA,
    )
    from .memory_tool import OMH_MEMORY_SCHEMA
    from .omher_terminal_tool import OMH_OMHER_TERMINAL_SCHEMA
    from .role_tool import OMH_ROLE_SCHEMA
    from .run_summary_tool import OMH_RUN_SUMMARY_SCHEMA
    from .status_tool import OMH_STATUS_SCHEMA
    from .todo_tool import OMH_TODO_SCHEMA
    from .ui_tool import OMH_UI_SCHEMA

    schemas = (
        OMH_AGENT_BOARD_SCHEMA,
        OMH_DAG_SCHEMA,
        OMH_DELEGATE_ROUTE_SCHEMA,
        OMH_DECISION_GATE_SCHEMA,
        OMH_EVIDENCE_SCHEMA,
        OMH_JEV_ASK_SCHEMA,
        OMH_LOOP_SCHEMA,
        OMH_LSP_DEFINITION_SCHEMA,
        OMH_LSP_DIAGNOSTICS_SCHEMA,
        OMH_LSP_REFERENCES_SCHEMA,
        OMH_LSP_RENAME_SCHEMA,
        OMH_MEMORY_SCHEMA,
        OMH_OMHER_TERMINAL_SCHEMA,
        OMH_ROLE_SCHEMA,
        OMH_RUN_SUMMARY_SCHEMA,
        OMH_STATUS_SCHEMA,
        OMH_TODO_SCHEMA,
        OMH_UI_SCHEMA,
    )
    return tuple(sorted(schemas, key=lambda schema: str(schema.get("name", ""))))


__all__ = ["BUILTIN_TOOL_NAMES", "builtin_tool_schemas"]
