from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TextIO

from ..coding.worktree_creator import WORKTREE_CLAIM_BOUNDARY, list_worktree_records
from ..core.failure_mender import decide_failure
from ..evidence.labels import status_label as evidence_status_label
from ..hud import build_hud_payload
from ..local_store import ensure_dir, ensure_file, read_jsonl_objects, utc_now
from ..paths import OmhPaths
from ..plugin_bundle.omh import dag_run
from ..plugin_bundle.omh.capability_off import disabled_skill_families
from ..plugin_bundle.omh.delegation_graph import DAG_ACTIVE_STATES, dag_graph_name
from ..plugin_bundle.omh.delegation_ledger import read_ledger
from ..plugin_bundle.omh.hermes_delegation import HERMES_MIXTURE_CATEGORY_CHAINS, load_mixture_chain_overrides
from ..plugin_bundle.omh.local_runtime import is_local_model_id
from ..plugin_bundle.omh.memory_admission import (
    ALLOWED_SCOPE_KINDS,
    MODEL_CAPTURE_SOURCE,
    PROJECT_MEMORY_RECORD_TYPES,
    capture_project_memory_candidate as _capture_memory_candidate,
)
from ..plugin_bundle.omh.memory_blocks import read_memory_blocks, select_memory_blocks
from ..plugin_bundle.omh.memory_governance import contains_credential_like_material
from ..plugin_bundle.omh.memory_origin import origin_session_id, resolve_origin
from ..plugin_bundle.omh.memory_principals import principal_recall_decision
from ..plugin_bundle.omh.memory_recall_settings import configured_recall_mode
from ..plugin_bundle.omh.memory_recall_support import (
    _record_staleness,
    _retention_class,
    normalize_memory_subject,
    point_in_time_cue,
    record_attention_tier,
    record_subject,
)
from ..plugin_bundle.omh.memory_records import (
    prefetch_required_scope_kinds,
    prefetch_scope_allowlist,
)
from ..plugin_bundle.omh.memory_store_io import (
    _SAFE_REF,
    assert_under_memory_root,
    memory_record_path,
    read_json_object_result,
    validate_project_memory_record,
)
from ..plugin_bundle.omh.project_identity import (
    ProjectIdentityResolution,
    resolve_project_identity,
)
from ..probe import probe_capabilities
from ..routing.chat import recommend_route_summary
from ..routing.recommend import recommend_skills
from ..routing.route_plan import build_workflow_route_plan, public_workflow_identifier
from ..runtime.artifacts import list_runs, read_state_result, show_run, update_state
from ..skills.catalog_types import omh_skill_display_name
from ..version import __version__
from ..workflows.memory import (
    _evaluate_memory_artifact,
    _project_memory_review_resolver,
    _read_project_memory_records,
    build_project_memory_recall_pack,
    build_project_memory_status,
)

MCP_PROTOCOL_VERSION = "2025-06-18"
MCP_BRIDGE_SCHEMA_VERSION = "omh_mcp_bridge/v1"
MCP_TOOL_RESULT_SCHEMA_VERSION = "omh_mcp_tool_result/v1"
MCP_OBSERVATION_SCHEMA_VERSION = "omh_mcp_observation/v1"
MCP_HOST_SESSION_SCHEMA_VERSION = "omh_mcp_host_session/v1"
MCP_HOST_CONFIG_RECIPE_SCHEMA_VERSION = "omh_mcp_host_config_recipe/v1"
MCP_HOST_SESSION_EVENTS = ("host_load", "session_start", "tool_call", "session_end", "host_unload")
MCP_HOST_SESSION_STATUSES = ("observed", "not_observed", "blocked")
MCP_HOST_CONFIG_RECIPE_HOSTS = ("generic", "claude-code", "codex", "opencode", "cursor")
_MCP_HOST_CONFIG_RECIPE_ALIASES = {
    "generic": "generic",
    "mcp": "generic",
    "claude": "claude-code",
    "claude-code": "claude-code",
    "claude_code": "claude-code",
    "claude code": "claude-code",
    "codex": "codex",
    "openai-codex": "codex",
    "openai_codex": "codex",
    "opencode": "opencode",
    "open-code": "opencode",
    "open_code": "opencode",
    "open code": "opencode",
    "cursor": "cursor",
}

MCP_BRIDGE_CLAIM_BOUNDARY = (
    "The OMH MCP bridge exposes allowlisted local status, recommendation, probe, DAG planning, "
    "DAG status, worktree listing, local evidence summary, and governed OMH long-term memory tools only. "
    "Memory recall, read, and status are read-only and memory capture routes strictly through OMH admission and safety gates — "
    "not arbitrary shell access, connector execution, coding dispatch, implementation, verification, "
    "review, CI, merge, or proof that a specific Hermes host loaded the bridge."
)

MEMORY_RECALL_CLAIM_BOUNDARY = (
    "OMH memory recall is read-only selection over locally stored OMH memory records only. "
    "It is prepared context, not proof of execution, verification, review, CI, merge, or Hermes internal-memory use."
)

MEMORY_READ_CLAIM_BOUNDARY = (
    "OMH memory read inspects locally stored approved OMH records, revision history, and replay-eligible blocks only. "
    "Ineligible block values are withheld; reads never mutate memory or prove execution, review, CI, or merge."
)

MEMORY_STATUS_CLAIM_BOUNDARY = (
    "OMH memory status reflects local OMH memory store metadata, policy, and counts only. "
    "It is not execution, verification, review, CI, merge, or Hermes internal-memory evidence."
)

MEMORY_CAPTURE_CLAIM_BOUNDARY = (
    "OMH memory capture routes strictly through OMH admission, policy, duplicate, and safety gates into OMH's local store only. "
    "Blocked or review-held captures never enter approved recall, and Hermes internal memory files are never modified."
)

_MEMORY_RECALL_QUERY_MAX_CHARS = 500
_MEMORY_CAPTURE_SUMMARY_MAX_CHARS = 500
_MEMORY_CAPTURE_MAX_TAGS = 8

DAG_PLAN_CLAIM_BOUNDARY = (
    "This multi-lane DAG plan is routing and planning guidance only — no lanes were dispatched, executed, "
    "verified, reviewed, or merged."
)

DAG_STATUS_CLAIM_BOUNDARY = (
    "DAG status reflects locally recorded OMH DAG runtime artifacts only. "
    "It is not proof of external host execution, verification, review, CI, or merge."
)

EVIDENCE_SUMMARY_CLAIM_BOUNDARY = (
    "This evidence summary reflects locally recorded OMH runtime state and evidence artifacts only. "
    "Unverified stages indicate no local observation was recorded; summaries do not execute checks, "
    "approve reviews, pass CI, or merge."
)

MCP_HOST_SESSION_CLAIM_BOUNDARY = (
    "An OMH MCP host session record is metadata supplied by a host or wrapper that observed bridge load/use. "
    "It is host-load/session evidence only, not arbitrary connector execution, coding dispatch, "
    "implementation, verification, review, CI, merge, or proof of any unrecorded tool call."
)


def mcp_tool_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": "omh_status",
            "title": "OMH Status",
            "description": "Return the compact OMH HUD/status payload for Hermes-facing status narration.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "preset": {
                        "type": "string",
                        "enum": ["minimal", "focused", "full"],
                        "default": "focused",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 20,
                        "default": 3,
                    },
                },
                "additionalProperties": False,
            },
            "outputSchema": _tool_result_schema("omh_status_result/v1"),
        },
        {
            "name": "omh_recommend",
            "title": "OMH Workflow Recommendation",
            "description": "Recommend OMH workflows for a natural-language operator request without storing the raw request.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "message": {"type": "string", "minLength": 1},
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 10,
                        "default": 5,
                    },
                },
                "required": ["message"],
                "additionalProperties": False,
            },
            "outputSchema": _tool_result_schema("omh_recommend_result/v1"),
        },
        {
            "name": "omh_probe",
            "title": "OMH Capability Probe",
            "description": "Return local OMH capability probe data, optionally with the parity matrix and capability roadmap.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "include_parity": {"type": "boolean", "default": False},
                    "include_roadmap": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            "outputSchema": _tool_result_schema("omh_probe_result/v1"),
        },
        {
            "name": "omh_dag_plan",
            "title": "OMH Multi-Lane DAG Plan",
            "description": "Generate a read-only multi-lane DAG plan from a goal using OMH routing, categories, and skill recommendations.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "goal": {"type": "string", "minLength": 1},
                    "max_lanes": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 8,
                        "default": 4,
                    },
                },
                "required": ["goal"],
                "additionalProperties": False,
            },
            "outputSchema": _tool_result_schema("omh_dag_plan_result/v1"),
        },
        {
            "name": "omh_dag_status",
            "title": "OMH DAG Status",
            "description": "Read local OMH DAG runtime artifacts and report active or recent DAG runs with per-lane statuses.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 20,
                        "default": 5,
                    },
                },
                "additionalProperties": False,
            },
            "outputSchema": _tool_result_schema("omh_dag_status_result/v1"),
        },
        {
            "name": "omh_worktree_list",
            "title": "OMH Worktree List",
            "description": "List local OMH workspace-isolation worktree observation records and any ledger read errors.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 50,
                        "default": 20,
                    },
                },
                "additionalProperties": False,
            },
            "outputSchema": _tool_result_schema("omh_worktree_list_result/v1"),
        },
        {
            "name": "omh_evidence_summary",
            "title": "OMH Evidence Summary",
            "description": "Summarize local OMH verification, review, CI, and merge evidence across recent runtime artifacts.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 20,
                        "default": 5,
                    },
                },
                "additionalProperties": False,
            },
            "outputSchema": _tool_result_schema("omh_evidence_summary_result/v1"),
        },
        {
            "name": "omh_memory_recall",
            "title": "OMH Memory Recall",
            "description": "Search approved OMH long-term memory records read-only using the canonical OMH recall pipeline.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "default": ""},
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 20,
                        "default": 6,
                    },
                    "scope": {"type": "string"},
                    "query_intent": {
                        "type": "string",
                        "enum": ["general", "temporal"],
                    },
                    "include_archived": {"type": "boolean", "default": False},
                    "repo_root": {"type": "string"},
                },
                "additionalProperties": False,
            },
            "outputSchema": _tool_result_schema("omh_memory_recall_result/v1"),
        },
        {
            "name": "omh_memory_read",
            "title": "OMH Memory Read",
            "description": "Read an approved OMH memory record by ID (with optional revision history) or list/read OMH memory blocks.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "record_id": {"type": "string"},
                    "block_label": {"type": "string"},
                    "include_history": {"type": "boolean", "default": False},
                    "repo_root": {"type": "string"},
                },
                "additionalProperties": False,
            },
            "outputSchema": _tool_result_schema("omh_memory_read_result/v1"),
        },
        {
            "name": "omh_memory_status",
            "title": "OMH Memory Status",
            "description": "Return OMH long-term memory store health, counts, admission policy mode, and recall settings.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "repo_root": {"type": "string"},
                },
                "additionalProperties": False,
            },
            "outputSchema": _tool_result_schema("omh_memory_status_result/v1"),
        },
        {
            "name": "omh_memory_capture",
            "title": "OMH Memory Capture",
            "description": "Capture a fact, decision, episode, lesson, or procedure through OMH's governed memory admission pipeline.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "summary": {"type": "string", "minLength": 1},
                    "record_type": {
                        "type": "string",
                        "enum": ["fact", "decision", "episode", "lesson", "procedure"],
                        "default": "fact",
                    },
                    "scope": {"type": "string", "default": "project"},
                    "tags": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "subject": {"type": "string"},
                    "replaces": {"type": "string"},
                    "repo_root": {"type": "string"},
                },
                "required": ["summary"],
                "additionalProperties": False,
            },
            "outputSchema": _tool_result_schema("omh_memory_capture_result/v1"),
        },
    ]


def _mcp_server_args(paths: OmhPaths, *, include_absolute_homes: bool) -> list[str]:
    args = []
    if include_absolute_homes:
        args.extend(["--omh-home", str(paths.omh_home), "--hermes-home", str(paths.hermes_home)])
    args.extend(["mcp", "serve"])
    return args


def _mcp_stdio_server(command: str, args: list[str], *, include_type: bool = False) -> dict[str, Any]:
    server: dict[str, Any] = {"command": command, "args": args}
    if include_type:
        server["type"] = "stdio"
    return server


def build_mcp_manifest(paths: OmhPaths, *, command: str = "omh", include_absolute_homes: bool = True) -> dict[str, Any]:
    args = _mcp_server_args(paths, include_absolute_homes=include_absolute_homes)
    return {
        "schema_version": MCP_BRIDGE_SCHEMA_VERSION,
        "name": "omh",
        "version": __version__,
        "transport": "stdio",
        "server": {
            "command": command,
            "args": args,
            "env": {},
        },
        "host_config_snippets": {
            "generic_mcp_servers": {
                "mcpServers": {
                    "omh": {
                        "command": command,
                        "args": args,
                    }
                }
            }
        },
        "tools": mcp_tool_definitions(),
        "setup": {
            "operator_command": f"{command} mcp manifest",
            "server_command": " ".join([command, *args]),
            "host_config_recipes_command": f"{command} mcp config-recipe --host <host>",
            "host_config_install_command": f"{command} mcp install --host <host>",
            "host_observation_command": (
                f"{command} mcp observe-host --host <host> --session <session-id> "
                "--event host_load --status observed --evidence-ref <host-log-or-session-ref>"
            ),
            "normal_hermes_surface": "Use installed OMH skills in Hermes chat first; use this MCP bridge only when the host supports MCP tools.",
        },
        "claim_boundary": MCP_BRIDGE_CLAIM_BOUNDARY,
    }


def build_mcp_host_config_recipe(
    paths: OmhPaths,
    *,
    host: str = "generic",
    command: str = "omh",
    include_absolute_homes: bool = True,
) -> dict[str, Any]:
    host = _normalize_recipe_host(host)
    args = _mcp_server_args(paths, include_absolute_homes=include_absolute_homes)
    generic_server = _mcp_stdio_server(command, args)
    typed_stdio_server = _mcp_stdio_server(command, args, include_type=True)
    if host == "generic":
        snippet: dict[str, Any] | str = {"mcpServers": {"omh": generic_server}}
        snippet_text = _pretty_json(snippet)
        config_format = "json"
        target_paths = ["mcp.json", ".mcp.json"]
        target_notes = ["Some MCP hosts use a host-specific MCP config file or settings panel."]
        apply_steps = [
            "Open the MCP-capable host configuration file.",
            "Merge the mcpServers.omh entry into the existing config.",
            "Restart or reload the host, then record observed load with omh mcp observe-host.",
        ]
        source_urls = ["https://modelcontextprotocol.io"]
    elif host == "claude-code":
        snippet = {"mcpServers": {"omh": typed_stdio_server}}
        snippet_text = _pretty_json(snippet)
        config_format = "json"
        target_paths = [".mcp.json", "~/.claude.json"]
        target_notes = ["Claude Code can also add the same stdio command through `claude mcp add`."]
        apply_steps = [
            "For project scope, merge this into .mcp.json at the project root.",
            "Alternatively use Claude Code's MCP CLI to add the same stdio command.",
            "Open Claude Code and approve the project MCP server if prompted, then record observed load with omh mcp observe-host.",
        ]
        source_urls = ["https://code.claude.com/docs/en/mcp", "https://docs.anthropic.com/en/docs/claude-code/settings"]
    elif host == "codex":
        snippet = _codex_mcp_toml(command, args)
        snippet_text = snippet
        config_format = "toml"
        target_paths = ["~/.codex/config.toml", ".codex/config.toml"]
        target_notes = ["Use the user config for global availability or project config for one repository."]
        apply_steps = [
            "Merge the [mcp_servers.omh] table into the target Codex config.toml.",
            "Restart or reload Codex so it can start the stdio MCP server.",
            "Record observed load or tool use with omh mcp observe-host after the host actually uses the bridge.",
        ]
        source_urls = [
            "https://developers.openai.com/codex/config-basic",
            "https://developers.openai.com/codex/config-reference",
        ]
    elif host == "opencode":
        snippet = {
            "$schema": "https://opencode.ai/config.json",
            "mcp": {
                "omh": {
                    "type": "local",
                    "command": [command, *args],
                    "enabled": True,
                }
            },
        }
        snippet_text = _pretty_json(snippet)
        config_format = "json"
        target_paths = ["opencode.json", "opencode.jsonc"]
        target_notes = ["OpenCode supports local MCP servers under the mcp config object."]
        apply_steps = [
            "Merge the mcp.omh entry into the OpenCode config.",
            "Restart or reload OpenCode so it can start the local MCP server.",
            "Record observed load or tool use with omh mcp observe-host after OpenCode actually connects.",
        ]
        source_urls = ["https://opencode.ai/docs/mcp-servers/", "https://opencode.ai/docs/config/"]
    else:
        snippet = {"mcpServers": {"omh": typed_stdio_server}}
        snippet_text = _pretty_json(snippet)
        config_format = "json"
        target_paths = [".cursor/mcp.json", "~/.cursor/mcp.json"]
        target_notes = ["Cursor MCP settings can create or open the active MCP JSON config for the current version."]
        apply_steps = [
            "Open Cursor MCP settings or the project/user MCP JSON file supported by the current Cursor version.",
            "Merge the mcpServers.omh entry into the existing config.",
            "Reload Cursor and record observed load or tool use with omh mcp observe-host after it actually connects.",
        ]
        source_urls = ["https://cursor.com/docs/mcp"]
    return {
        "schema_version": MCP_HOST_CONFIG_RECIPE_SCHEMA_VERSION,
        "host": host,
        "known_hosts": list(MCP_HOST_CONFIG_RECIPE_HOSTS),
        "config_format": config_format,
        "target_paths": target_paths,
        "target_notes": target_notes,
        "server": {
            "name": "omh",
            "transport": "stdio",
            "command": command,
            "args": args,
            "tools": [tool["name"] for tool in mcp_tool_definitions()],
        },
        "snippet": snippet,
        "snippet_text": snippet_text,
        "apply_steps": apply_steps,
        "verify": {
            "local_command": f"{command} mcp manifest",
            "host_observation_command": (
                f"{command} mcp observe-host --host {host} --session <session-id> "
                "--event host_load --status observed --evidence-ref <host-log-or-session-ref>"
            ),
            "boundary": "A pasted host config is not evidence that the host loaded OMH; record a host observation only after the host actually loads or uses the bridge.",
        },
        "source_urls": source_urls,
        "claim_boundary": MCP_BRIDGE_CLAIM_BOUNDARY,
    }


def _normalize_recipe_host(host: str) -> str:
    normalized = " ".join(str(host or "generic").strip().lower().replace("_", " ").split())
    normalized = normalized.replace(" ", "-") if normalized in {"claude code", "openai codex", "open code"} else normalized
    normalized = _MCP_HOST_CONFIG_RECIPE_ALIASES.get(normalized, normalized)
    if normalized not in MCP_HOST_CONFIG_RECIPE_HOSTS:
        raise ValueError(f"mcp config recipe host must be one of: {', '.join(MCP_HOST_CONFIG_RECIPE_HOSTS)}")
    return normalized


def _pretty_json(value: Any) -> str:
    return json.dumps(value, indent=2, sort_keys=True)


def _toml_string(value: str) -> str:
    return json.dumps(value)


def _toml_array(values: list[str]) -> str:
    return "[" + ", ".join(_toml_string(value) for value in values) + "]"


def _codex_mcp_toml(command: str, args: list[str]) -> str:
    tools = [tool["name"] for tool in mcp_tool_definitions()]
    return "\n".join(
        [
            "[mcp_servers.omh]",
            f"command = {_toml_string(command)}",
            f"args = {_toml_array(args)}",
            "enabled = true",
            f"enabled_tools = {_toml_array(tools)}",
        ]
    ) + "\n"


def record_mcp_host_session(
    paths: OmhPaths,
    *,
    host: str,
    session_id: str,
    event: str,
    status: str,
    evidence_refs: list[str] | None = None,
    message: str = "",
    source: str = "wrapper",
    tool: str = "",
) -> dict[str, Any]:
    host = host.strip()
    session_id = session_id.strip()
    event = event.strip()
    status = status.strip()
    source = source.strip() or "wrapper"
    tool = tool.strip()
    evidence_refs = [item.strip() for item in (evidence_refs or []) if item and item.strip()]
    if not host:
        raise ValueError("mcp host observation requires --host")
    if not session_id:
        raise ValueError("mcp host observation requires --session")
    if event not in MCP_HOST_SESSION_EVENTS:
        raise ValueError(f"mcp host observation event must be one of: {', '.join(MCP_HOST_SESSION_EVENTS)}")
    if status not in MCP_HOST_SESSION_STATUSES:
        raise ValueError(f"mcp host observation status must be one of: {', '.join(MCP_HOST_SESSION_STATUSES)}")
    if status == "observed" and not evidence_refs:
        raise ValueError("observed MCP host sessions require at least one --evidence-ref")
    if event == "tool_call" and not tool:
        raise ValueError("mcp host tool_call observation requires --tool")

    recorded_at = utc_now()
    record: dict[str, Any] = {
        "schema_version": MCP_HOST_SESSION_SCHEMA_VERSION,
        "host": host,
        "session_id": session_id,
        "event": event,
        "status": status,
        "observed": status == "observed",
        "source": source,
        "tool": tool,
        "evidence_refs": evidence_refs,
        "message": message.strip(),
        "recorded_at": recorded_at,
        "claim_boundary": MCP_HOST_SESSION_CLAIM_BOUNDARY,
    }
    if status == "observed":
        record["observed_at"] = recorded_at
    _append_mcp_host_session(paths, record)
    patch: dict[str, Any] = {"last_mcp_host_session": record}
    if record["observed"]:
        patch["last_mcp_host_observed"] = record
    update_state(paths, patch)
    return record


def read_mcp_host_sessions(paths: OmhPaths, *, limit: int | None = 20) -> tuple[list[dict[str, Any]], list[str]]:
    records, errors = read_jsonl_objects(paths.runtime_mcp_host_sessions_path)
    records = list(reversed(records))
    if limit is not None:
        records = records[:limit]
    return records, errors


def latest_observed_mcp_host_session(paths: OmhPaths) -> tuple[dict[str, Any] | None, list[str]]:
    records, errors = read_jsonl_objects(paths.runtime_mcp_host_sessions_path)
    for record in reversed(records):
        if record.get("schema_version") == MCP_HOST_SESSION_SCHEMA_VERSION and record.get("observed"):
            return record, errors
    return None, errors


def run_stdio_mcp_server(paths: OmhPaths, *, stdin: TextIO | None = None, stdout: TextIO | None = None, stderr: TextIO | None = None) -> int:
    input_stream = stdin or sys.stdin
    output_stream = stdout or sys.stdout
    error_stream = stderr or sys.stderr
    for line in input_stream:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
            response = handle_mcp_message(paths, message)
        except Exception as exc:  # pragma: no cover - defensive transport boundary
            print(f"omh mcp bridge error: {exc}", file=error_stream)
            response = _error_response(None, -32603, "Internal error")
        if response is None:
            continue
        output_stream.write(json.dumps(response, separators=(",", ":"), sort_keys=True) + "\n")
        output_stream.flush()
    return 0


def _append_mcp_host_session(paths: OmhPaths, record: dict[str, Any]) -> None:
    ensure_dir(paths.runtime_dir, private=True)
    ensure_file(paths.runtime_mcp_host_sessions_path, private=True)
    with paths.runtime_mcp_host_sessions_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")


def handle_mcp_message(paths: OmhPaths, message: Any) -> dict[str, Any] | None:
    if not isinstance(message, dict):
        return _error_response(None, -32600, "Invalid Request")
    if message.get("jsonrpc") != "2.0":
        return _error_response(message.get("id"), -32600, "Invalid Request")
    method = message.get("method")
    request_id = message.get("id")
    if not method:
        return None
    if request_id is None and str(method).startswith("notifications/"):
        return None
    if method == "initialize":
        return _result_response(
            request_id,
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "omh", "version": __version__},
                "instructions": (
                    "Use OMH tools for local status, workflow recommendation, capability probes, read-only DAG planning, "
                    "local DAG status, worktree observation, local evidence summaries, and governed OMH long-term memory "
                    "recall/read/status/capture only. Do not treat bridge output as execution, review, CI, or merge evidence."
                ),
            },
        )
    if method == "ping":
        return _result_response(request_id, {})
    if method == "tools/list":
        return _result_response(request_id, {"tools": mcp_tool_definitions()})
    if method == "tools/call":
        return _handle_tool_call(paths, request_id, _params(message))
    if method == "resources/list":
        return _result_response(request_id, {"resources": []})
    if method == "prompts/list":
        return _result_response(request_id, {"prompts": []})
    return _error_response(request_id, -32601, f"Method not found: {method}")


handle_mcp_request = handle_mcp_message


def _handle_tool_call(paths: OmhPaths, request_id: Any, params: dict[str, Any]) -> dict[str, Any]:
    name = str(params.get("name", ""))
    raw_arguments = params.get("arguments")
    try:
        structured = _call_tool(paths, name, raw_arguments)
    except ValueError as exc:
        return _tool_response(request_id, _error_tool_result(name, str(exc)), is_error=True)
    _record_tool_call(paths, name)
    return _tool_response(request_id, structured, is_error=False)


def _tool_definition_by_name(name: str) -> dict[str, Any] | None:
    for tool in mcp_tool_definitions():
        if tool.get("name") == name:
            return tool
    return None


def _validate_tool_arguments(tool_def: dict[str, Any], raw_arguments: Any) -> dict[str, Any]:
    name = str(tool_def.get("name") or "")
    schema = tool_def.get("inputSchema")
    if not isinstance(schema, dict):
        return {}
    if raw_arguments is None:
        arguments: dict[str, Any] = {}
    elif isinstance(raw_arguments, dict):
        arguments = raw_arguments
    else:
        raise ValueError(f"{name} arguments must be a JSON object")

    properties = schema.get("properties")
    prop_map: dict[str, dict[str, Any]] = properties if isinstance(properties, dict) else {}
    if schema.get("additionalProperties") is False:
        unknown = sorted(key for key in arguments if key not in prop_map)
        if unknown:
            raise ValueError(f"{name} received unknown argument(s): {', '.join(unknown)}")

    required = schema.get("required")
    if isinstance(required, list):
        for req_key in required:
            if req_key not in arguments or arguments[req_key] is None:
                raise ValueError(f"{name}.{req_key} is required")

    validated: dict[str, Any] = {}
    for key, spec in prop_map.items():
        if key not in arguments or arguments[key] is None:
            if "default" in spec:
                validated[key] = spec["default"]
            continue
        value = arguments[key]
        expected_type = spec.get("type")
        if expected_type == "string":
            if not isinstance(value, str):
                raise ValueError(f"{name}.{key} must be a string")
            min_len = spec.get("minLength")
            if isinstance(min_len, int) and len(value.strip()) < min_len:
                raise ValueError(f"{name}.{key} is required")
            enum_values = spec.get("enum")
            if isinstance(enum_values, list) and value not in enum_values:
                allowed = ", ".join(str(item) for item in enum_values)
                raise ValueError(f"{name}.{key} must be one of: {allowed}")
            validated[key] = value
        elif expected_type == "integer":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name}.{key} must be an integer")
            minimum = spec.get("minimum")
            maximum = spec.get("maximum")
            if isinstance(minimum, int) and value < minimum:
                raise ValueError(f"{name}.{key} must be between {minimum} and {maximum}")
            if isinstance(maximum, int) and value > maximum:
                raise ValueError(f"{name}.{key} must be between {minimum} and {maximum}")
            validated[key] = value
        elif expected_type == "boolean":
            if not isinstance(value, bool):
                raise ValueError(f"{name}.{key} must be a boolean")
            validated[key] = value
        elif expected_type == "array":
            if not isinstance(value, list):
                raise ValueError(f"{name}.{key} must be an array")
            item_spec = spec.get("items")
            if isinstance(item_spec, dict) and item_spec.get("type") == "string":
                if not all(isinstance(item, str) for item in value):
                    raise ValueError(f"{name}.{key} items must be strings")
            validated[key] = value
        else:
            validated[key] = value
    return validated


def _call_tool(paths: OmhPaths, name: str, raw_arguments: Any) -> dict[str, Any]:
    tool_def = _tool_definition_by_name(name)
    if tool_def is None:
        raise ValueError(f"Unknown tool: {name}")
    arguments = _validate_tool_arguments(tool_def, raw_arguments)

    if name == "omh_status":
        preset = str(arguments["preset"])
        limit = int(arguments["limit"])
        hud = build_hud_payload(paths, preset=preset, limit=limit, delegation_graph=False)
        return _tool_result(
            "omh_status_result/v1",
            "omh_status",
            {
                "line": hud.get("display", {}).get("line", ""),
                "hud": hud,
            },
        )
    if name == "omh_recommend":
        message = str(arguments["message"]).strip()
        limit = int(arguments["limit"])
        # A skill of a capability family this home turned off is not offered.
        disabled = disabled_skill_families(getattr(paths, "omh_home", None))
        recommendations = [
            row
            for row in recommend_skills(message, limit=limit + len(disabled))
            if str(row.get("skill") or "") not in disabled
        ][:limit]
        return _tool_result(
            "omh_recommend_result/v1",
            "omh_recommend",
            {
                "message_summary": f"{len(message)} characters; raw prompt not stored by the bridge",
                "recommendations": recommendations,
                "route": recommend_route_summary(message, disabled_skills=disabled or None),
            },
        )
    if name == "omh_probe":
        include_parity = bool(arguments["include_parity"])
        include_roadmap = bool(arguments["include_roadmap"])
        probe = probe_capabilities(paths, include_parity=include_parity, include_roadmap=include_roadmap)
        return _tool_result("omh_probe_result/v1", "omh_probe", {"probe": probe})
    if name == "omh_dag_plan":
        goal = str(arguments["goal"]).strip()
        max_lanes = int(arguments["max_lanes"])
        return _tool_result(
            "omh_dag_plan_result/v1",
            "omh_dag_plan",
            _build_dag_plan_payload(paths, goal=goal, max_lanes=max_lanes),
        )
    if name == "omh_dag_status":
        limit = int(arguments["limit"])
        return _tool_result(
            "omh_dag_status_result/v1",
            "omh_dag_status",
            _build_dag_status_payload(paths, limit=limit),
        )
    if name == "omh_worktree_list":
        limit = int(arguments["limit"])
        records, errors = list_worktree_records(paths, limit=limit)
        return _tool_result(
            "omh_worktree_list_result/v1",
            "omh_worktree_list",
            {
                "limit": limit,
                "count": len(records),
                "worktrees": records,
                "errors": errors,
                "claim_boundary": WORKTREE_CLAIM_BOUNDARY,
            },
        )
    if name == "omh_evidence_summary":
        limit = int(arguments["limit"])
        return _tool_result(
            "omh_evidence_summary_result/v1",
            "omh_evidence_summary",
            _build_evidence_summary_payload(paths, limit=limit),
        )
    if name == "omh_memory_recall":
        return _tool_result(
            "omh_memory_recall_result/v1",
            "omh_memory_recall",
            _build_memory_recall_payload(
                paths,
                query=str(arguments.get("query") or ""),
                limit=int(arguments["limit"]),
                scope=arguments.get("scope"),
                query_intent=arguments.get("query_intent"),
                include_archived=bool(arguments["include_archived"]),
                repo_root=arguments.get("repo_root"),
            ),
        )
    if name == "omh_memory_read":
        return _tool_result(
            "omh_memory_read_result/v1",
            "omh_memory_read",
            _build_memory_read_payload(
                paths,
                record_id=arguments.get("record_id"),
                block_label=arguments.get("block_label"),
                include_history=bool(arguments["include_history"]),
                repo_root=arguments.get("repo_root"),
            ),
        )
    if name == "omh_memory_status":
        return _tool_result(
            "omh_memory_status_result/v1",
            "omh_memory_status",
            _build_memory_status_payload(
                paths,
                repo_root=arguments.get("repo_root"),
            ),
        )
    if name == "omh_memory_capture":
        return _tool_result(
            "omh_memory_capture_result/v1",
            "omh_memory_capture",
            _build_memory_capture_payload(
                paths,
                summary=str(arguments["summary"]),
                record_type=str(arguments["record_type"]),
                scope=str(arguments["scope"]),
                tags=arguments.get("tags"),
                subject=arguments.get("subject"),
                replaces=arguments.get("replaces"),
                repo_root=arguments.get("repo_root"),
            ),
        )
    raise ValueError(f"Unknown tool: {name}")


_STAGE_LANE_TEMPLATES: dict[str, dict[str, str]] = {
    "clarify": {
        "id": "clarify",
        "title": "Clarify scope and constraints",
        "category": "quick",
        "write_scope_hint": "read-only (requirements and acceptance criteria)",
        "verification_gate": "Confirm explicit scope, non-goals, and checkable outcomes before edits.",
    },
    "triage": {
        "id": "triage",
        "title": "Triage failure signals and root cause",
        "category": "forensics",
        "write_scope_hint": "read-only (reproduction notes and triage findings)",
        "verification_gate": "Isolate reproducible symptom, affected files, and verified root cause.",
    },
    "research": {
        "id": "research",
        "title": "Research codebase and external constraints",
        "category": "deep",
        "write_scope_hint": "read-only (codebase and source inspection)",
        "verification_gate": "Cite inspected files, contracts, and risks needed by downstream lanes.",
    },
    "plan": {
        "id": "plan",
        "title": "Author implementation plan and lane boundaries",
        "category": "architect",
        "write_scope_hint": "read-only (plan, dependencies, and write-scope map)",
        "verification_gate": "Confirm disjoint lane write scopes, dependencies, and verification gates.",
    },
    "deliver": {
        "id": "implement",
        "title": "Implement scoped changes",
        "category": "deep",
        "write_scope_hint": "isolated worktree (target implementation paths owned by this lane)",
        "verification_gate": "Run targeted tests covering modified paths and record observed exit status.",
    },
    # The two review lanes (`review` split on 2026-12-10) run side by side on the same implementation lanes, and
    # verify waits on both: review-deep tries to break the diff, review-wide reads the code around it.
    "review": {
        "id": "review-deep",
        "title": "Review the diff: bugs and edge cases",
        "category": "review-deep",
        "write_scope_hint": "read-only (diff and failure-mode review)",
        "verification_gate": "Confirm changes match scope with no regressions, swallowed errors, or missed edge cases.",
    },
    "review-wide": {
        "id": "review-wide",
        "title": "Review the code around the diff: contracts and call sites",
        "category": "review-wide",
        "write_scope_hint": "read-only (callers, cross-file contracts, docs, and tests around the diff)",
        "verification_gate": "Confirm call sites, cross-file contracts, docs, and tests still agree with the change.",
    },
    "verify": {
        "id": "verify",
        "title": "Run verification gate and collect evidence",
        "category": "unspecified-high",
        "write_scope_hint": "read-only (test execution and observed_check_results/v1)",
        "verification_gate": "Record observed_check_results/v1 (command, source, exit status, summary, scope, freshness).",
    },
    "learn": {
        "id": "learn",
        "title": "Capture follow-up lessons",
        "category": "writing",
        "write_scope_hint": "read-only (learning trace notes only)",
        "verification_gate": "Record traceable lessons without silently mutating installed skills.",
    },
}

_STAGE_SKILLS_EXCLUDED_FROM_PARALLEL_IMPL = frozenset(
    {
        "oh-my-hermes",
        "plan",
        "ralplan",
        "ulw-plan",
        "deep-interview",
        "ulw-interview",
        "code-review",
        "ultraqa",
        "ulw-qa",
        "verification-gate",
        "workflow-learning",
        "feedback-triage",
        "research",
        "ulw-research",
        "web-research",
        "source-finder",
        "ultrawork",
        "ulw-work",
    }
)


def _canonical_dag_category(category: str) -> str:
    return category if category in HERMES_MIXTURE_CATEGORY_CHAINS else "deep"


def _infer_category_for_skills(skills: list[str], *, default: str = "deep") -> str:
    joined = " ".join(skills).lower()
    if any(token in joined for token in ("frontend", "visual", "design", "apple-design", "award-bar", "ui")):
        return _canonical_dag_category("visual-engineering")
    if any(token in joined for token in ("debug", "triage", "incident", "failure-signal", "forensic")):
        return _canonical_dag_category("forensics")
    if any(token in joined for token in ("threat", "security", "adversarial", "refactor-plan", "architecture")):
        return _canonical_dag_category("ultrabrain")
    if any(token in joined for token in ("review", "audit")):
        return _canonical_dag_category("review-deep")
    if any(token in joined for token in ("docs", "content", "writing", "report", "commit-pr", "wiki", "materials")):
        return _canonical_dag_category("writing")
    return _canonical_dag_category(default)


def _disabled_skill_identifiers(disabled: dict[str, str]) -> frozenset[str]:
    names: set[str] = set()
    for skill in disabled:
        cleaned = str(skill or "").strip()
        if not cleaned:
            continue
        names.add(cleaned)
        for alias in (omh_skill_display_name(cleaned), public_workflow_identifier(cleaned)):
            alias_cleaned = str(alias or "").strip()
            if alias_cleaned:
                names.add(alias_cleaned)
    return frozenset(names)


def _dedupe_skills(skills: list[str], *, disabled: frozenset[str] = frozenset()) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for skill in skills:
        cleaned = str(skill or "").strip()
        if not cleaned or cleaned in seen:
            continue
        if disabled and (
            cleaned in disabled
            or public_workflow_identifier(cleaned) in disabled
            or omh_skill_display_name(cleaned) in disabled
        ):
            continue
        seen.add(cleaned)
        ordered.append(cleaned)
    return ordered


def _wide_review_lane_allowed(omh_home: object) -> bool:
    """False on a local-only machine (every override chain runs on a local model) whose review-wide is still shipped.

    The shipped review-wide chain is cloud models, so planning that lane there would add a cloud lane the person's
    local-only chains never asked for; a review-wide chain the person set (the migration copies review-deep's) runs.
    """
    overrides, _status = load_mixture_chain_overrides(omh_home)
    if not overrides or "review-wide" in overrides:
        return True
    return not all(is_local_model_id(model) for chain in overrides.values() for model, _effort in chain)


def _build_dag_plan_payload(paths: OmhPaths, *, goal: str, max_lanes: int) -> dict[str, Any]:
    disabled = disabled_skill_families(getattr(paths, "omh_home", None))
    disabled_names = _disabled_skill_identifiers(disabled)
    recommendations = [
        row
        for row in recommend_skills(goal, limit=12 + len(disabled))
        if str(row.get("skill") or "") not in disabled_names
    ][:12]
    route = recommend_route_summary(goal, disabled_skills=disabled or None)
    route_plan = build_workflow_route_plan(
        goal,
        recommendations,
        selected_skill=str(route.get("selected_skill") or ""),
        action=str(route.get("action") or ""),
    )

    public_top_skills = _dedupe_skills(
        [public_workflow_identifier(str(row.get("skill") or "")) for row in recommendations],
        disabled=disabled_names,
    )
    if not public_top_skills:
        public_top_skills = ["oh-my-hermes"]

    stage_skills: dict[str, list[str]] = {}
    if isinstance(route_plan, dict):
        for step in route_plan.get("steps") or ():
            if not isinstance(step, dict):
                continue
            stage = str(step.get("stage") or "").strip()
            raw_skill = str(step.get("skill") or "").strip()
            skill = public_workflow_identifier(raw_skill)
            if stage and skill and raw_skill not in disabled_names and skill not in disabled_names:
                stage_skills.setdefault(stage, [])
                if skill not in stage_skills[stage]:
                    stage_skills[stage].append(skill)

    domain_impl_skills = [
        skill
        for skill in public_top_skills
        if skill not in _STAGE_SKILLS_EXCLUDED_FROM_PARALLEL_IMPL
    ]
    primary_impl_skills = _dedupe_skills(
        stage_skills.get("deliver", []) + domain_impl_skills[:2] + (public_top_skills[:2] if not domain_impl_skills else []),
        disabled=disabled_names,
    )[:3] or [public_top_skills[0]]

    if max_lanes == 1:
        lanes = [
            {
                "id": "execute-and-verify",
                "title": "Plan, implement, and verify scoped goal",
                "category": _infer_category_for_skills(primary_impl_skills, default="deep"),
                "recommended_skills": _dedupe_skills(
                    primary_impl_skills + ["verification-gate"],
                    disabled=disabled_names,
                )[:3],
                "depends_on": [],
                "write_scope_hint": "isolated worktree (bounded target files only)",
                "verification_gate": _STAGE_LANE_TEMPLATES["verify"]["verification_gate"],
            }
        ]
    else:
        lanes: list[dict[str, Any]] = []
        pre_ids: list[str] = []

        # Include discovery/triage/clarify lane if route_plan detected it and budget allows.
        for pre_stage in ("clarify", "triage", "research"):
            if pre_stage in stage_skills and len(lanes) + 3 <= max_lanes:
                template = _STAGE_LANE_TEMPLATES[pre_stage]
                lane_id = template["id"]
                lanes.append(
                    {
                        "id": lane_id,
                        "title": template["title"],
                        "category": _canonical_dag_category(template["category"]),
                        "recommended_skills": _dedupe_skills(
                            stage_skills[pre_stage],
                            disabled=disabled_names,
                        )[:3],
                        "depends_on": list(pre_ids[-1:]),
                        "write_scope_hint": template["write_scope_hint"],
                        "verification_gate": template["verification_gate"],
                    }
                )
                pre_ids.append(lane_id)

        # Include explicit planning lane when max_lanes >= 3 (or route_plan asked for plan).
        if max_lanes >= 3 or "plan" in stage_skills:
            if len(lanes) + 3 <= max_lanes:
                plan_skills = _dedupe_skills(
                    stage_skills.get("plan", []) + ["ulw-plan"],
                    disabled=disabled_names,
                )[:3]
                plan_template = _STAGE_LANE_TEMPLATES["plan"]
                lanes.append(
                    {
                        "id": plan_template["id"],
                        "title": plan_template["title"],
                        "category": _canonical_dag_category(plan_template["category"]),
                        "recommended_skills": plan_skills,
                        "depends_on": list(pre_ids[-1:]),
                        "write_scope_hint": plan_template["write_scope_hint"],
                        "verification_gate": plan_template["verification_gate"],
                    }
                )
                pre_ids.append(plan_template["id"])

        # Reserve tail slots for review (when max_lanes >= 4 and space allows) and verify (always when max_lanes >= 2).
        # Both review lanes run side by side (review-deep and review-wide) only when that still leaves at least two
        # implementation slots, and never as a cloud lane on a machine whose every chain runs on a local model.
        include_review = max_lanes >= 4 and (len(lanes) + 3 <= max_lanes)
        include_wide_review = (include_review and max_lanes - len(lanes) - 3 >= 2
                               and _wide_review_lane_allowed(getattr(paths, "omh_home", None)))
        reserved_tail = (3 if include_wide_review else 2) if include_review else 1
        available_impl_slots = max(1, max_lanes - len(lanes) - reserved_tail)

        impl_deps = list(pre_ids[-1:])
        impl_ids: list[str] = []
        if available_impl_slots > 1 and len(domain_impl_skills) >= 2:
            parallel_count = min(available_impl_slots, len(domain_impl_skills))
            for idx in range(parallel_count):
                skill = domain_impl_skills[idx]
                lane_id = f"implement-{idx + 1}"
                lane_skills = _dedupe_skills(
                    [skill] + stage_skills.get("deliver", []),
                    disabled=disabled_names,
                )[:3]
                lanes.append(
                    {
                        "id": lane_id,
                        "title": f"Implement {skill} workstream",
                        "category": _infer_category_for_skills([skill], default="deep"),
                        "recommended_skills": lane_skills,
                        "depends_on": list(impl_deps),
                        "write_scope_hint": f"isolated worktree (disjoint write scope for {lane_id} / {skill})",
                        "verification_gate": _STAGE_LANE_TEMPLATES["deliver"]["verification_gate"],
                    }
                )
                impl_ids.append(lane_id)
        else:
            deliver_template = _STAGE_LANE_TEMPLATES["deliver"]
            lanes.append(
                {
                    "id": deliver_template["id"],
                    "title": deliver_template["title"],
                    "category": _infer_category_for_skills(primary_impl_skills, default="deep"),
                    "recommended_skills": _dedupe_skills(
                        primary_impl_skills,
                        disabled=disabled_names,
                    )[:3],
                    "depends_on": list(impl_deps),
                    "write_scope_hint": deliver_template["write_scope_hint"],
                    "verification_gate": deliver_template["verification_gate"],
                }
            )
            impl_ids.append(deliver_template["id"])

        verify_deps = list(impl_ids)
        review_ids: list[str] = []
        # review-wide reads across workstreams; with one implementation lane review-deep covers the diff alone.
        review_lanes = ("review", "review-wide") if include_wide_review and len(impl_ids) >= 2 else ("review",)
        for review_key in review_lanes if include_review else ():
            if len(lanes) + 2 > max_lanes:
                break
            review_template = _STAGE_LANE_TEMPLATES[review_key]
            review_skills = _dedupe_skills(
                stage_skills.get("review", []) + ["code-review"],
                disabled=disabled_names,
            )[:3]
            lanes.append(
                {
                    "id": review_template["id"],
                    "title": review_template["title"],
                    "category": _canonical_dag_category(review_template["category"]),
                    "recommended_skills": review_skills,
                    "depends_on": list(impl_ids),
                    "write_scope_hint": review_template["write_scope_hint"],
                    "verification_gate": review_template["verification_gate"],
                }
            )
            review_ids.append(review_template["id"])
        if review_ids:
            verify_deps = review_ids

        verify_template = _STAGE_LANE_TEMPLATES["verify"]
        verify_skills = _dedupe_skills(
            stage_skills.get("verify", []) + ["verification-gate", "ulw-qa"],
            disabled=disabled_names,
        )[:3]
        lanes.append(
            {
                "id": verify_template["id"],
                "title": verify_template["title"],
                "category": _canonical_dag_category(verify_template["category"]),
                "recommended_skills": verify_skills,
                "depends_on": verify_deps,
                "write_scope_hint": verify_template["write_scope_hint"],
                "verification_gate": verify_template["verification_gate"],
            }
        )

    return {
        "goal_summary": f"{len(goal)} characters; raw goal not stored by the bridge",
        "execution_status": "planned_not_executed",
        "max_lanes": max_lanes,
        "lane_count": len(lanes),
        "route": route,
        "recommended_skills": public_top_skills[:6],
        "lanes": lanes,
        "claim_boundary": DAG_PLAN_CLAIM_BOUNDARY,
    }


def _build_dag_status_payload(paths: OmhPaths, *, limit: int) -> dict[str, Any]:
    dag_root = paths.runtime_dir / dag_run.DAG_DIRNAME
    if not dag_root.exists() or dag_root.is_symlink() or not dag_root.is_dir():
        return {
            "state": "idle",
            "active_count": 0,
            "total_runs": 0,
            "limit": limit,
            "runs": [],
            "errors": [],
            "claim_boundary": DAG_STATUS_CLAIM_BOUNDARY,
        }

    now = time.time()
    ledgers_by_session: dict[str, list[dict[str, Any]]] = {}
    parsed_runs: list[dict[str, Any]] = []
    errors: list[str] = []

    try:
        session_dirs = sorted(
            (entry for entry in dag_root.iterdir() if entry.is_dir() and not entry.is_symlink()),
            key=lambda p: p.name,
        )
    except OSError as exc:
        return {
            "state": "unavailable",
            "active_count": 0,
            "total_runs": 0,
            "limit": limit,
            "runs": [],
            "errors": [f"unreadable_dag_dir:{type(exc).__name__}"],
            "claim_boundary": DAG_STATUS_CLAIM_BOUNDARY,
        }

    for session_dir in session_dirs:
        try:
            run_files = sorted(
                (entry for entry in session_dir.iterdir() if entry.is_file() and entry.suffix == ".json" and not entry.is_symlink()),
                key=lambda p: p.name,
            )
        except OSError as exc:
            errors.append(f"unreadable_session_dir:{session_dir.name}:{type(exc).__name__}")
            continue
        for run_file in run_files:
            record = dag_run.read_run(run_file)
            if record is None:
                errors.append(f"unreadable_dag_record:{session_dir.name}/{run_file.name}")
                continue
            session_id = str(record.get("session_id") or "")
            if session_id and session_id not in ledgers_by_session:
                ledger = read_ledger(paths.omh_home, session_id)
                raw_children = ledger.get("children") if isinstance(ledger, dict) else []
                ledgers_by_session[session_id] = [
                    child for child in (raw_children or ()) if isinstance(child, dict)
                ]
            children = ledgers_by_session.get(session_id, [])
            derived = dag_run.derive(record, children, now)
            state = dag_run.run_state(record, derived)
            active = state in DAG_ACTIVE_STATES
            lanes: list[dict[str, Any]] = []
            lane_counts: dict[str, int] = {}
            for node in record.get("nodes") or ():
                if not isinstance(node, dict):
                    continue
                node_id = str(node.get("id") or "")
                info = derived.get(node_id, {})
                lane_state = str(info.get("state") or "pending")
                lane_counts[lane_state] = lane_counts.get(lane_state, 0) + 1
                lanes.append(
                    {
                        "id": node_id,
                        "label": str(node.get("label") or node_id),
                        "category": str(node.get("category") or ""),
                        "role": str(node.get("role") or ""),
                        "state": lane_state,
                        "attempts": int(info.get("attempts") or 0),
                        "depends_on": list(node.get("depends_on") or []),
                        "waits_on": list(info.get("waits_on") or []),
                    }
                )
            updated_raw = record.get("updated_at")
            updated_at = (
                float(updated_raw)
                if isinstance(updated_raw, (int, float)) and not isinstance(updated_raw, bool)
                else 0.0
            )
            parsed_runs.append(
                {
                    "run_id": str(record.get("run") or run_file.stem),
                    "name": dag_graph_name(record),
                    "session_id": session_id,
                    "state": state,
                    "active": active,
                    "updated_at": updated_at,
                    "lane_count": len(lanes),
                    "lane_counts": lane_counts,
                    "lanes": lanes,
                }
            )

    parsed_runs.sort(key=lambda item: (0 if item["active"] else 1, -float(item["updated_at"]), str(item["run_id"])))
    active_count = sum(1 for item in parsed_runs if item["active"])
    top_state = "active" if active_count > 0 else ("recent" if parsed_runs else "idle")
    return {
        "state": top_state,
        "active_count": active_count,
        "total_runs": len(parsed_runs),
        "limit": limit,
        "runs": parsed_runs[:limit],
        "errors": errors,
        "claim_boundary": DAG_STATUS_CLAIM_BOUNDARY,
    }


_EVIDENCE_STAGE_KEYS = (
    ("verification", "verification_observed"),
    ("review", "review_observed"),
    ("ci", "ci_observed"),
    ("merge_gate", "merge_gate_observed"),
    ("merge", "merge_observed"),
)


def _build_evidence_summary_payload(paths: OmhPaths, *, limit: int) -> dict[str, Any]:
    errors: list[str] = []
    state, state_error = read_state_result(paths)
    if state_error:
        errors.append(state_error)

    hud = build_hud_payload(paths, preset="focused", limit=limit, delegation_graph=False)
    raw_runs = list(reversed(list_runs(paths, limit=limit)))

    verified_stage_counts = {stage: 0 for stage, _flag in _EVIDENCE_STAGE_KEYS}
    unverified_stage_counts = {stage: 0 for stage, _flag in _EVIDENCE_STAGE_KEYS}
    runs_with_verification = 0
    runs_without_verification = 0
    summarized_runs: list[dict[str, Any]] = []

    for run_record in raw_runs:
        run_id = str(run_record.get("run_id") or "")
        if not run_id:
            continue
        try:
            shown = show_run(paths, run_id, history_limit=10)
        except (FileNotFoundError, OSError, ValueError, TypeError) as exc:
            errors.append(f"unreadable_run:{run_id}:{type(exc).__name__}")
            continue
        lifecycle = shown.get("lifecycle") if isinstance(shown.get("lifecycle"), dict) else {}
        observation_status = str(lifecycle.get("observation_status") or run_record.get("observation_status") or "unknown")
        verified_stages: list[str] = []
        unverified_stages: list[str] = []
        stage_status: dict[str, str] = {
            "execution": "observed" if bool(lifecycle.get("execution_observed")) else "unverified",
        }
        for stage, flag in _EVIDENCE_STAGE_KEYS:
            observed = bool(lifecycle.get(flag))
            if observed:
                stage_status[stage] = "verified"
                verified_stages.append(stage)
                verified_stage_counts[stage] += 1
            else:
                stage_status[stage] = "unverified"
                unverified_stages.append(stage)
                unverified_stage_counts[stage] += 1
        if bool(lifecycle.get("verification_observed")):
            runs_with_verification += 1
        else:
            runs_without_verification += 1
        summarized_runs.append(
            {
                "run_id": run_id,
                "workflow": str(lifecycle.get("workflow") or run_record.get("skill") or ""),
                "observation_status": observation_status,
                "status_label": evidence_status_label(observation_status),
                "verified_stages": verified_stages,
                "unverified_stages": unverified_stages,
                "stages": stage_status,
                "evidence_files": list(shown.get("evidence") or []),
                "updated_at": str(run_record.get("updated_at") or ""),
            }
        )

    last_mcp_bridge = state.get("last_mcp_bridge") if isinstance(state, dict) else None
    last_mcp_host = state.get("last_mcp_host_observed") if isinstance(state, dict) else None
    state_summary = {
        "state_present": isinstance(state, dict),
        "last_mcp_bridge_tool": str(last_mcp_bridge.get("tool") or "") if isinstance(last_mcp_bridge, dict) else "",
        "last_mcp_host_observed": str(last_mcp_host.get("host") or "") if isinstance(last_mcp_host, dict) else "",
        "last_setup_present": isinstance(state, dict) and isinstance(state.get("last_setup"), dict),
    }

    return {
        "limit": limit,
        "hud_line": str(hud.get("display", {}).get("line", "")),
        "state_summary": state_summary,
        "counts": {
            "runs_inspected": len(summarized_runs),
            "runs_with_verification": runs_with_verification,
            "runs_without_verification": runs_without_verification,
            "verified_stage_counts": verified_stage_counts,
            "unverified_stage_counts": unverified_stage_counts,
        },
        "runs": summarized_runs,
        "errors": errors,
        "claim_boundary": EVIDENCE_SUMMARY_CLAIM_BOUNDARY,
    }


def _resolve_memory_repo_root(
    repo_root: str | None,
) -> tuple[Path | None, ProjectIdentityResolution | None]:
    if repo_root is None:
        return None, None
    cleaned = str(repo_root).strip()
    if not cleaned:
        return None, None
    if "\x00" in cleaned:
        raise ValueError("repo_root must not contain NUL characters")
    if contains_credential_like_material(cleaned):
        raise ValueError("credential-like repo_root is not allowed")
    try:
        repo_path = Path(cleaned).expanduser().resolve()
        is_dir = repo_path.is_dir()
    except OSError as exc:
        raise ValueError("invalid repo_root") from exc
    if not is_dir:
        raise ValueError("repo_root must be an existing directory")
    return repo_path, resolve_project_identity(repo_path)


def _mcp_memory_scope_allowlist(
    repo_identity: ProjectIdentityResolution | None,
) -> tuple[list[dict[str, str]], tuple[str, ...]]:
    """Fail-closed explicit scope allowlist for MCP memory operations.

    When `repo_root` resolves a project identity, allow that project and
    `user-global`. Otherwise allow `user-global` only -- never a wildcard.
    """
    identity = (
        repo_identity.identity
        if repo_identity is not None and repo_identity.state == "resolved" and repo_identity.identity
        else ""
    )
    return (
        list(prefetch_scope_allowlist(project_identity=identity)),
        prefetch_required_scope_kinds(identity),
    )


def _resolve_memory_scope_arg(
    paths: OmhPaths,
    scope: str,
    repo_path: Path | None,
    repo_identity: ProjectIdentityResolution | None,
    *,
    allow_fallback_parent_identity: bool = False,
) -> tuple[str, str]:
    cleaned = str(scope or "").strip()
    if not cleaned:
        raise ValueError("scope must be non-empty")
    if "\x00" in cleaned:
        raise ValueError("scope must not contain NUL characters")
    if contains_credential_like_material(cleaned):
        raise ValueError("credential-like scope is not allowed")
    lowered = cleaned.lower()
    if lowered in {"user-global", "user"}:
        return "user-global", "default"
    if lowered == "project":
        resolution = (
            repo_identity
            if repo_path is not None
            else (resolve_project_identity(paths.omh_home.parent) if allow_fallback_parent_identity else None)
        )
        if resolution is None or resolution.state != "resolved" or not resolution.identity:
            raise ValueError(
                "project scope could not be resolved; pass repo_root for an identified repository or use scope='user-global'"
            )
        return "project", resolution.identity
    if ":" in cleaned:
        kind_raw, ref_raw = cleaned.split(":", 1)
        kind = kind_raw.strip().lower()
        ref = ref_raw.strip()
        if kind not in ALLOWED_SCOPE_KINDS or not ref:
            raise ValueError(
                f"scope must be 'project', 'user-global', or '<kind>:<ref>' with kind in {', '.join(ALLOWED_SCOPE_KINDS)}"
            )
        return kind, ref
    raise ValueError("scope must be 'project', 'user-global', 'user', or '<kind>:<ref>'")


def _is_credential_ref(value: str) -> bool:
    return contains_credential_like_material(value) or contains_credential_like_material(value.replace("_", " "))


def _safe_memory_record_path(paths: OmhPaths, record_id: str) -> Path:
    try:
        record_path = memory_record_path(paths.omh_home, record_id)
        assert_under_memory_root(paths.omh_home, record_path)
    except (ValueError, OSError) as exc:
        raise ValueError("invalid memory path") from exc
    return record_path


def _record_in_mcp_lens(record: dict[str, Any], allowed_scopes: list[dict[str, str]]) -> bool:
    if not principal_recall_decision(record, None, shared_surface=False)["allowed"]:
        return False
    scope = record.get("scope")
    return isinstance(scope, dict) and scope in allowed_scopes


def _record_origin(paths: OmhPaths, record: dict[str, Any]) -> dict[str, Any] | None:
    session_id = origin_session_id(str(record.get("source_ref", "") or ""))
    if not session_id:
        return None
    captured_at = str(record.get("created_at", "") or record.get("approved_at", "") or "")
    return resolve_origin(paths.hermes_home, session_id, captured_at)


def _public_block_replay(evaluation: dict[str, Any]) -> dict[str, Any]:
    return {
        "eligible": bool(evaluation.get("eligible")),
        "reason_code": str(evaluation.get("reason_code", "ineligible")),
        "admission_state": evaluation.get("admission_state"),
        "source_class": evaluation.get("source_class"),
        "retention_class": evaluation.get("retention_class"),
    }


def _count_safe_json_files(directory: Path) -> int:
    if not directory.exists() or directory.is_symlink() or not directory.is_dir():
        return 0
    try:
        return sum(
            1
            for entry in directory.iterdir()
            if entry.is_file() and entry.suffix == ".json" and not entry.is_symlink()
        )
    except OSError:
        return 0


def _read_record_history(
    paths: OmhPaths,
    record_id: str,
    *,
    allowed_scopes: list[dict[str, str]],
    allow_summaries: bool,
) -> list[dict[str, Any]]:
    history_dir = paths.memory_dir / "history"
    if not history_dir.exists() or history_dir.is_symlink() or not history_dir.is_dir():
        return []
    entries: list[dict[str, Any]] = []
    prefix = f"{record_id}.r"
    try:
        candidates = sorted(
            (entry for entry in history_dir.iterdir() if entry.is_file() and entry.suffix == ".json" and not entry.is_symlink()),
            key=lambda p: p.name,
        )
    except OSError:
        return []
    for path in candidates:
        try:
            assert_under_memory_root(paths.omh_home, path)
        except (ValueError, OSError):
            continue
        data, error = read_json_object_result(path)
        if error or not isinstance(data, dict):
            continue
        if not _record_in_mcp_lens(data, allowed_scopes):
            continue
        hist_record_id = str(data.get("record_id", "") or "")
        superseded_by = data.get("superseded_by")
        superseded_target = (
            str(superseded_by.get("id", "") or "")
            if isinstance(superseded_by, dict)
            else str(superseded_by or "")
        )
        if path.name.startswith(prefix) or hist_record_id == record_id or superseded_target == record_id:
            admission = data.get("admission") if isinstance(data.get("admission"), dict) else {}
            safety = data.get("safety") if isinstance(data.get("safety"), dict) else {}
            hist_safe = (
                allow_summaries
                and admission.get("state") in {"approved_manual", "approved_auto_safe"}
                and str(safety.get("status", "safe") or "safe") == "safe"
                and not validate_project_memory_record(data)
            )
            entry: dict[str, Any] = {
                "record_id": hist_record_id,
                "revision": int(data.get("revision", 0) or 0),
                "record_type": str(data.get("record_type", "") or ""),
                "approved_at": str(data.get("approved_at", "") or ""),
                "updated_at": str(data.get("updated_at", "") or ""),
                "superseded_by": superseded_by if isinstance(superseded_by, (dict, str)) else None,
                "history_file": path.name,
            }
            if hist_safe:
                entry["summary"] = str(data.get("summary", "") or "")
            else:
                entry["summary_withheld"] = True
            entries.append(entry)
    entries.sort(key=lambda item: (int(item["revision"]), str(item["updated_at"]), str(item["record_id"]), str(item["history_file"])))
    return entries


def _build_memory_recall_payload(
    paths: OmhPaths,
    *,
    query: str,
    limit: int,
    scope: str | None,
    query_intent: str | None,
    include_archived: bool,
    repo_root: str | None,
) -> dict[str, Any]:
    cleaned_query = " ".join(str(query or "").split())
    if "\x00" in cleaned_query:
        raise ValueError("omh_memory_recall.query must not contain NUL characters")
    if len(cleaned_query) > _MEMORY_RECALL_QUERY_MAX_CHARS:
        raise ValueError(f"omh_memory_recall.query must be at most {_MEMORY_RECALL_QUERY_MAX_CHARS} characters")
    clamped_limit = max(1, min(20, int(limit)))
    repo_path, repo_identity = _resolve_memory_repo_root(repo_root)

    if query_intent is None:
        mapped_intent: str | None = None
    elif query_intent == "general":
        mapped_intent = "default"
    elif query_intent == "temporal":
        mapped_intent = "temporal"
    else:
        raise ValueError("omh_memory_recall.query_intent must be one of: general, temporal")

    if configured_recall_mode(paths.hermes_home) == "off":
        return {
            "enabled": False,
            "reason": "recall_disabled",
            "query_intent": mapped_intent or "default",
            "limit": clamped_limit,
            "include_archived": bool(include_archived),
            "record_count": 0,
            "items": [],
            "freshness_warnings": [],
            "attention": {},
            "claim_boundary": MEMORY_RECALL_CLAIM_BOUNDARY,
        }

    base_allowed, base_required = _mcp_memory_scope_allowlist(repo_identity)
    allowed_scopes = base_allowed
    required_scope_kinds = base_required
    if scope is not None and str(scope).strip():
        scope_kind, scope_ref = _resolve_memory_scope_arg(paths, scope, repo_path, repo_identity)
        requested = {"kind": scope_kind, "ref": scope_ref}
        if requested not in base_allowed:
            raise ValueError("requested scope is outside the resolved allowlist")
        allowed_scopes = [requested]
        required_scope_kinds = (scope_kind,)

    pack = build_project_memory_recall_pack(
        paths,
        cleaned_query,
        executor_target="mcp",
        limit=clamped_limit,
        include_archived=bool(include_archived),
        query_intent=mapped_intent,
        allowed_scopes=allowed_scopes,
        required_scope_kinds=required_scope_kinds,
        inspection=False,
        principal_context=None,
        shared_surface=False,
    )

    records_by_id = {
        str(record.get("record_id", "")): record
        for record in _read_project_memory_records(paths)
        if isinstance(record, dict) and record.get("record_id")
    }
    items: list[dict[str, Any]] = []
    for raw_item in pack.get("included_records", []) or ():
        if not isinstance(raw_item, dict):
            continue
        record_id = str(raw_item.get("record_id", ""))
        staleness = raw_item.get("staleness") if isinstance(raw_item.get("staleness"), dict) else {}
        item: dict[str, Any] = {
            "record_id": record_id,
            "record_type": str(raw_item.get("record_type", "")),
            "summary": str(raw_item.get("summary", "")),
            "tags": list(raw_item.get("tags") or []),
            "scope": dict(raw_item.get("scope") or {}),
            "freshness": {
                "state": str(staleness.get("state", "unknown") or "unknown"),
                "reason": str(staleness.get("reason", "") or ""),
                "approved_at": str(raw_item.get("approved_at", "") or ""),
                "review_due_at": str(staleness.get("review_due_at", "") or ""),
                "expires_at": str(staleness.get("expires_at", "") or ""),
                "attention_tier": str(raw_item.get("attention_tier", "active") or "active"),
                "eligibility_reason": str(raw_item.get("eligibility_reason", "") or ""),
            },
            "score": int(raw_item.get("score", 0) or 0),
        }
        if isinstance(raw_item.get("ranking"), dict):
            item["ranking"] = dict(raw_item["ranking"])
        if raw_item.get("subject"):
            item["subject"] = str(raw_item["subject"])
        if raw_item.get("resolution_marker"):
            item["resolution_marker"] = str(raw_item["resolution_marker"])
        source_record = records_by_id.get(record_id)
        if source_record is not None:
            origin = _record_origin(paths, source_record)
            if origin is not None:
                item["origin"] = origin
        items.append(item)

    return {
        "enabled": bool(pack.get("enabled", False)),
        "query_intent": str(pack.get("query_intent", "default") or "default"),
        "limit": clamped_limit,
        "include_archived": bool(include_archived),
        "record_count": len(items),
        "items": items,
        "freshness_warnings": list(pack.get("freshness_warnings") or []),
        "attention": dict(pack.get("attention") or {}),
        "claim_boundary": MEMORY_RECALL_CLAIM_BOUNDARY,
    }


def _build_memory_read_payload(
    paths: OmhPaths,
    *,
    record_id: str | None,
    block_label: str | None,
    include_history: bool,
    repo_root: str | None,
) -> dict[str, Any]:
    _repo_path, repo_identity = _resolve_memory_repo_root(repo_root)
    allowed_scopes, _required = _mcp_memory_scope_allowlist(repo_identity)
    cleaned_record_id = str(record_id or "").strip()
    cleaned_block_label = str(block_label or "").strip()
    if cleaned_record_id and cleaned_block_label:
        raise ValueError("omh_memory_read accepts either record_id or block_label, not both")

    if cleaned_record_id:
        if _is_credential_ref(cleaned_record_id) or not _SAFE_REF.fullmatch(cleaned_record_id):
            raise ValueError("invalid record_id")
        record_path = _safe_memory_record_path(paths, cleaned_record_id)
        if record_path.is_symlink() or not record_path.is_file():
            history = (
                _read_record_history(paths, cleaned_record_id, allowed_scopes=allowed_scopes, allow_summaries=True)
                if include_history
                else None
            )
            payload: dict[str, Any] = {
                "mode": "record",
                "found": False,
                "record_id": cleaned_record_id,
                "reason": "record_not_found",
                "claim_boundary": MEMORY_READ_CLAIM_BOUNDARY,
            }
            if history is not None:
                payload["history"] = history
                payload["history_count"] = len(history)
            return payload

        record, error = read_json_object_result(record_path)
        if (
            error
            or not isinstance(record, dict)
            or str(record.get("record_id", "")) != cleaned_record_id
            or validate_project_memory_record(record)
        ):
            payload = {
                "mode": "record",
                "found": False,
                "record_id": cleaned_record_id,
                "reason": "record_unreadable",
                "claim_boundary": MEMORY_READ_CLAIM_BOUNDARY,
            }
            if include_history:
                payload["history"] = []
                payload["history_count"] = 0
            return payload

        if not _record_in_mcp_lens(record, allowed_scopes):
            payload = {
                "mode": "record",
                "found": False,
                "record_id": cleaned_record_id,
                "reason": "record_not_in_scope",
                "claim_boundary": MEMORY_READ_CLAIM_BOUNDARY,
            }
            if include_history:
                payload["history"] = []
                payload["history_count"] = 0
            return payload

        now = datetime.now(timezone.utc)
        evaluation = _evaluate_memory_artifact(
            record,
            paths=paths,
            now=now,
            review_resolver=_project_memory_review_resolver(paths),
        )
        eligible = bool(evaluation.get("eligible", False))
        staleness = _record_staleness(record, now=now)
        history = (
            _read_record_history(paths, cleaned_record_id, allowed_scopes=allowed_scopes, allow_summaries=eligible)
            if include_history
            else None
        )
        eligibility_info = {
            "eligible": eligible,
            "reason_code": str(evaluation.get("reason_code", "unknown")),
            "admission_mode": str(evaluation.get("admission_mode", "")),
            "source_class": str(evaluation.get("source_class", "")),
            "retention_class": str(evaluation.get("retention_class", "")),
        }
        record_view: dict[str, Any] = {
            "record_id": cleaned_record_id,
            "record_type": str(record.get("record_type", "")),
            "revision": int(record.get("revision", 0) or 0),
            "scope": dict(record.get("scope") or {}) if isinstance(record.get("scope"), dict) else {},
            "attention_tier": record_attention_tier(record),
            "approved_at": str(record.get("approved_at", "")),
            "created_at": str(record.get("created_at", "")),
            "updated_at": str(record.get("updated_at", "")),
            "retention": dict(record.get("retention") or {}) if isinstance(record.get("retention"), dict) else {},
            "freshness": staleness,
            "eligibility": eligibility_info,
        }
        if eligible:
            record_view["summary"] = str(record.get("summary", ""))
            record_view["tags"] = list(record.get("tags") or [])
            record_view["source"] = str(record.get("source", ""))
            record_view["derived_from"] = list(record.get("derived_from") or [])
            if subject := record_subject(record):
                record_view["subject"] = subject
            origin = _record_origin(paths, record)
            if origin is not None:
                record_view["origin"] = origin
        else:
            record_view["summary_withheld"] = True
        payload = {
            "mode": "record",
            "found": True,
            "eligible": eligible,
            "record_id": cleaned_record_id,
            "record": record_view,
            "claim_boundary": MEMORY_READ_CLAIM_BOUNDARY,
        }
        if history is not None:
            payload["history"] = history
            payload["history_count"] = len(history)
        return payload

    blocks = read_memory_blocks(paths.omh_home)
    selection = select_memory_blocks(blocks, omh_home=paths.omh_home)

    if cleaned_block_label:
        if "\x00" in cleaned_block_label or _is_credential_ref(cleaned_block_label):
            raise ValueError("invalid block_label")
        for block in blocks:
            if block.label != cleaned_block_label:
                continue
            replay = _public_block_replay(selection.evaluations[block.block_id])
            if not replay["eligible"]:
                return {
                    "mode": "block",
                    "found": True,
                    "label": block.label,
                    "eligible": False,
                    "block": block.to_summary(),
                    "replay": replay,
                    "claim_boundary": MEMORY_READ_CLAIM_BOUNDARY,
                }
            return {
                "mode": "block",
                "found": True,
                "label": block.label,
                "eligible": True,
                "block": block.to_dict(),
                "replay": replay,
                "claim_boundary": MEMORY_READ_CLAIM_BOUNDARY,
            }
        return {
            "mode": "block",
            "found": False,
            "label": cleaned_block_label,
            "reason": "unknown_label",
            "claim_boundary": MEMORY_READ_CLAIM_BOUNDARY,
        }

    rows: list[dict[str, Any]] = []
    for block in blocks:
        row = block.to_summary()
        row["replay"] = _public_block_replay(selection.evaluations[block.block_id])
        rows.append(row)
    return {
        "mode": "blocks",
        "block_count": len(rows),
        "blocks": rows,
        "claim_boundary": MEMORY_READ_CLAIM_BOUNDARY,
    }


def _build_memory_status_payload(
    paths: OmhPaths,
    *,
    repo_root: str | None,
) -> dict[str, Any]:
    _repo_path, repo_identity = _resolve_memory_repo_root(repo_root)
    status = build_project_memory_status(paths)
    policy = status.get("policy") if isinstance(status.get("policy"), dict) else {}
    raw_counts = dict(status.get("counts") or {}) if isinstance(status.get("counts"), dict) else {}
    blocks = read_memory_blocks(paths.omh_home)
    system_blocks = sum(1 for block in blocks if block.tier == "system")
    reference_blocks = sum(1 for block in blocks if block.tier == "reference")
    records = _read_project_memory_records(paths)
    archived_tier = sum(1 for record in records if record_attention_tier(record) == "archive")
    retired_archive = _count_safe_json_files(paths.memory_dir / "archive")
    history_revisions = _count_safe_json_files(paths.memory_dir / "history")

    counts = {
        **raw_counts,
        "blocks": len(blocks),
        "system_blocks": system_blocks,
        "reference_blocks": reference_blocks,
        "archived": archived_tier + retired_archive,
        "archived_tier": archived_tier,
        "retired_archive": retired_archive,
        "history_revisions": history_revisions,
    }
    unreadable_count = int(counts.get("unreadable_records", 0) or 0)
    if unreadable_count > 0:
        health = "degraded"
    elif not bool(policy.get("capture_enabled", True)) and not bool(policy.get("recall_enabled", True)):
        health = "disabled"
    else:
        health = "healthy"

    payload: dict[str, Any] = {
        "health": health,
        "admission_mode": str(policy.get("mode", "") or ""),
        "policy": policy,
        "counts": counts,
        "recall_settings": dict(status.get("recall_settings") or {}),
        "store": dict(status.get("store") or {}),
        "unreadable_records": list(status.get("unreadable_records") or []),
        "claim_boundary": MEMORY_STATUS_CLAIM_BOUNDARY,
    }
    if repo_identity is not None:
        payload["project_identity"] = {
            "state": repo_identity.state,
            "identity": repo_identity.identity,
            "evidence": repo_identity.evidence,
        }
    return payload


def _build_memory_capture_payload(
    paths: OmhPaths,
    *,
    summary: str,
    record_type: str,
    scope: str,
    tags: list[str] | None,
    subject: str | None,
    replaces: str | None,
    repo_root: str | None,
) -> dict[str, Any]:
    cleaned_summary = " ".join(str(summary or "").split())
    if not cleaned_summary:
        raise ValueError("omh_memory_capture.summary is required")
    if "\x00" in cleaned_summary:
        raise ValueError("omh_memory_capture.summary must not contain NUL characters")
    if len(cleaned_summary) > _MEMORY_CAPTURE_SUMMARY_MAX_CHARS:
        raise ValueError(
            f"omh_memory_capture.summary must be at most {_MEMORY_CAPTURE_SUMMARY_MAX_CHARS} characters"
        )

    cleaned_type = str(record_type or "fact").strip().lower()
    if cleaned_type not in PROJECT_MEMORY_RECORD_TYPES:
        raise ValueError(f"omh_memory_capture.record_type must be one of: {', '.join(PROJECT_MEMORY_RECORD_TYPES)}")

    cleaned_tags = list(tags) if tags is not None else []
    if len(cleaned_tags) > _MEMORY_CAPTURE_MAX_TAGS:
        raise ValueError(f"omh_memory_capture.tags must have at most {_MEMORY_CAPTURE_MAX_TAGS} items")
    if any("\x00" in tag for tag in cleaned_tags):
        raise ValueError("omh_memory_capture.tags must not contain NUL characters")

    normalized_subject = normalize_memory_subject(subject)
    repo_path, repo_identity = _resolve_memory_repo_root(repo_root)
    base_allowed, _required = _mcp_memory_scope_allowlist(repo_identity)
    scope_kind, scope_ref = _resolve_memory_scope_arg(paths, scope, repo_path, repo_identity)
    resolved_scope = {"kind": scope_kind, "ref": scope_ref}
    if resolved_scope not in base_allowed:
        raise ValueError("requested capture scope is outside the resolved allowlist")

    cleaned_replaces = str(replaces or "").strip()
    derived_from: list[str] = []
    correction_of = ""
    correction_revision: int | None = None
    retention_class = "durable"

    if cleaned_replaces:
        if _is_credential_ref(cleaned_replaces) or not _SAFE_REF.fullmatch(cleaned_replaces):
            raise ValueError("invalid replaces reference")
        target_path = _safe_memory_record_path(paths, cleaned_replaces)
        if target_path.is_symlink() or not target_path.is_file():
            raise ValueError("replaces record not found")
        loaded, error = read_json_object_result(target_path)
        if (
            error
            or not isinstance(loaded, dict)
            or str(loaded.get("record_id", "")) != cleaned_replaces
            or validate_project_memory_record(loaded)
        ):
            raise ValueError("replaces record is unreadable")
        if loaded.get("superseded_by"):
            raise ValueError("replaces record is already superseded")
        if not principal_recall_decision(loaded, None, shared_surface=False)["allowed"]:
            raise ValueError("replaces target is outside caller principal scope")
        if loaded.get("scope") != resolved_scope:
            raise ValueError("replaces target scope does not match capture scope")
        derived_from = [cleaned_replaces]
        correction_of = cleaned_replaces
        raw_rev = loaded.get("revision")
        correction_revision = int(raw_rev) if isinstance(raw_rev, int) and not isinstance(raw_rev, bool) and raw_rev >= 1 else 1
        retention_class = _retention_class(loaded) or "durable"
        if not normalized_subject:
            normalized_subject = record_subject(loaded)

    result = _capture_memory_candidate(
        paths.omh_home,
        cleaned_summary,
        record_type=cleaned_type,
        scope_kind=scope_kind,
        scope_ref=scope_ref,
        source=MODEL_CAPTURE_SOURCE,
        source_ref="mcp:omh_memory_capture",
        tags=cleaned_tags,
        retention_class=retention_class,
        derived_from=derived_from,
        on_duplicate="skip",
        correction_of=correction_of,
        correction_revision=correction_revision,
        subject=normalized_subject,
    )

    policy = result.get("policy") if isinstance(result.get("policy"), dict) else {}
    candidate = result.get("candidate") if isinstance(result.get("candidate"), dict) else {}
    record = result.get("record") if isinstance(result.get("record"), dict) else {}
    safety = (
        candidate.get("safety")
        if isinstance(candidate.get("safety"), dict)
        else (result.get("safety") if isinstance(result.get("safety"), dict) else {})
    )
    safety_status = str(safety.get("status", "safe") or "safe")
    captured = bool(result.get("captured", False))
    auto_approved = bool(result.get("auto_approved", False))
    reason = str(result.get("reason", "") or "")
    review_reason = str(result.get("review_reason", "") or "")
    supersession = result.get("supersession") if isinstance(result.get("supersession"), dict) else {}

    if not captured:
        if reason == "duplicate":
            capture_status = "already_remembered"
        elif safety_status == "blocked" or reason == "unsafe_project_memory_metadata":
            capture_status = "blocked"
        else:
            capture_status = "refused"
    elif safety_status == "blocked":
        capture_status = "blocked"
    elif auto_approved:
        capture_status = "corrected" if supersession.get("state") == "superseded" else "remembered"
    else:
        capture_status = "pending_review"

    record_id = (
        str(record.get("record_id", "") or "")
        or str(result.get("duplicate_of", "") or "")
        or None
    )
    candidate_id = str(candidate.get("candidate_id", "") or "") or None
    payload: dict[str, Any] = {
        "capture_status": capture_status,
        "captured": captured,
        "auto_approved": auto_approved,
        "admission_mode": str(policy.get("mode", "") or ""),
        "safety_status": safety_status,
        "record_id": record_id,
        "candidate_id": candidate_id,
        "claim_boundary": MEMORY_CAPTURE_CLAIM_BOUNDARY,
    }
    if reason:
        payload["reason"] = reason
    if review_reason:
        payload["review_reason"] = review_reason
    if result.get("duplicate_of"):
        payload["duplicate_of"] = str(result["duplicate_of"])
    if result.get("instruction_cue"):
        payload["instruction_cue"] = str(result["instruction_cue"])
    if supersession.get("state") == "superseded" and supersession.get("record_id"):
        payload["superseded_record_id"] = str(supersession["record_id"])
    if auto_approved and record_id and point_in_time_cue(cleaned_summary, cleaned_type):
        payload["point_in_time"] = {
            "record_id": record_id,
            "next_action": (
                f"When this state changes, call omh_memory_capture with replaces='{record_id}' "
                "so the old snapshot moves to history."
            ),
        }
    return payload


def _tool_result(result_schema_version: str, tool: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": MCP_TOOL_RESULT_SCHEMA_VERSION,
        "result_schema_version": result_schema_version,
        "tool": tool,
        "status": "observed_tool_call",
        "payload": payload,
        "claim_boundary": MCP_BRIDGE_CLAIM_BOUNDARY,
    }


def _error_tool_result(tool: str, message: str) -> dict[str, Any]:
    failure_decision = decide_failure(message, source=f"mcp:{tool or 'unknown'}")
    return {
        "schema_version": MCP_TOOL_RESULT_SCHEMA_VERSION,
        "result_schema_version": "omh_tool_error/v1",
        "tool": tool or "unknown",
        "status": "tool_error",
        "error": message,
        "failure_decision": failure_decision,
        "payload": {},
        "claim_boundary": MCP_BRIDGE_CLAIM_BOUNDARY,
    }


def _tool_response(request_id: Any, structured: dict[str, Any], *, is_error: bool) -> dict[str, Any]:
    text = json.dumps(structured, separators=(",", ":"), sort_keys=True)
    result = {
        "content": [{"type": "text", "text": text}],
        "structuredContent": structured,
        "isError": bool(is_error),
    }
    return _result_response(request_id, result)


def _record_tool_call(paths: OmhPaths, tool: str) -> None:
    update_state(
        paths,
        {
            "last_mcp_bridge": {
                "schema_version": MCP_OBSERVATION_SCHEMA_VERSION,
                "observed": True,
                "event": "tool_call",
                "tool": tool,
                "observed_at": datetime.now(timezone.utc).isoformat(),
                "claim_boundary": (
                    "A local MCP bridge tool call was observed by OMH. This is not proof that a specific Hermes host "
                    "loaded the bridge unless the host records its own load/session evidence."
                ),
            }
        },
    )


def _params(message: dict[str, Any]) -> dict[str, Any]:
    params = message.get("params")
    return params if isinstance(params, dict) else {}


def _result_response(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error_response(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _tool_result_schema(result_schema_version: str) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "schema_version": {"const": MCP_TOOL_RESULT_SCHEMA_VERSION},
            "result_schema_version": {"const": result_schema_version},
            "tool": {"type": "string"},
            "status": {"type": "string"},
            "payload": {"type": "object"},
            "claim_boundary": {"type": "string"},
        },
        "required": ["schema_version", "result_schema_version", "tool", "status", "payload", "claim_boundary"],
    }
