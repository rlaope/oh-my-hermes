"""OMH thin native Hermes plugin bundle.

Discovery contract markers (must remain within the first 8 KB of this file for
Hermes' text-scanning loaders in ``plugins/memory/__init__.py`` and
``plugins/context_engine/__init__.py``):
- ``register_memory_provider`` (``OmhMemoryProvider``)
- ``register_context_engine`` (``omh_local`` opt-in context engine)
- ``register_delegation_provider`` (OMH delegation backend)
"""

from __future__ import annotations

from functools import partial
from importlib import import_module
from pathlib import Path
from typing import Protocol

from .host_compat import admission_error


def _admit_host() -> None:
    try:
        host = import_module("hermes_cli")
    except ModuleNotFoundError as exc:
        if exc.name == "hermes_cli":
            return  # OMH's host-free import/register smoke is not runtime loading.
        raise
    error = admission_error(_host_version(host), Path(__file__).with_name("plugin.yaml"))
    if error is not None:
        raise RuntimeError(error)


def _host_version(host: object) -> object:
    """The release version Hermes' own `requires_hermes` gate compares against.

    Released hosts through 0.21.5 hard-code `hermes_cli.__version__`. On
    hermes-agent main since the pm store it comes from the install stamp only,
    so a git checkout without one (a source install, or Hermes' plugin-catalog
    CI) reports the "0.0.0" placeholder, while
    `hermes_cli.version_info.get_version_info()` -- what
    `running_hermes_version()` in hermes_cli/plugins_manifest.py reads --
    resolves the release from git.
    """
    try:
        version_info = import_module("hermes_cli.version_info")
    except ModuleNotFoundError as exc:
        if exc.name != "hermes_cli.version_info":
            raise
        return getattr(host, "__version__", None)
    return getattr(version_info.get_version_info(), "base_version", None)


class _PluginContext(Protocol):
    def register_tool(self, name: str, toolset: str, schema: object, handler: object, **kwargs: object) -> object: ...
    def register_hook(self, name: str, handler: object) -> object: ...


_TOOLSET = "omh"


def _host_supports_hook(hook_name: str, *, require_declared: bool = False) -> bool:
    try:
        hermes_plugins = import_module("hermes_cli.plugins")
    except ModuleNotFoundError as exc:
        if exc.name in {"hermes_cli", "hermes_cli.plugins"}:
            return not require_declared
        raise
    valid_hooks = getattr(hermes_plugins, "VALID_HOOKS", None)
    if not isinstance(valid_hooks, (list, tuple, set, frozenset)):
        return not require_declared
    return hook_name in valid_hooks


def _register_optional_surface(ctx: object, method_name: str, *args: object, **kwargs: object) -> None:
    """Call a host registration method when this host offers one.

    OMH must not assume a Hermes context shape: assuming one is what silently
    unregistered every tool and hook. A host without the method is a host that
    does not want that surface, not an error.
    """
    method = getattr(ctx, method_name, None)
    if not callable(method):
        return
    try:
        _ = method(*args, **kwargs)
    except (TypeError, ValueError):
        return


def _section_already_registered(ctx: object, section_id: str) -> bool:
    """Whether this context's plugin manager already holds ``section_id``.

    ``register()`` runs on both the plugin loader and the memory-provider loader
    (see the module docstring), so the awareness system-prompt section is offered
    twice per process. Hermes tolerates the second registration but logs a warning
    on every session init ("failed to register_system_prompt_section ... already
    registered by plugin 'omh'"). Registering only when the manager lacks the
    section keeps the section exactly once, in the same registry, without the log
    noise.

    Managers are per HERMES_HOME (``_plugin_managers_by_home``), so the check reads
    the context's own manager rather than a module global -- a global would silently
    skip every profile after the first. An unrecognised context shape falls through
    to registering, i.e. the previous behaviour; a False can never be returned for a
    manager that does hold the section, so this cannot suppress a needed registration.

    The attributes read here (``_manager``, ``_system_prompt_sections``,
    ``_plugin_context``) are Hermes internals, not plugin API. If Hermes renames
    them the check returns False and the duplicate registration -- and its warning
    -- come back; nothing is lost.
    """
    candidates = [ctx]
    inner = getattr(ctx, "_plugin_context", None)  # memory-provider Collector path
    if callable(inner):
        # The collector builds this same context to forward the registration
        # itself (hermes plugins/memory `_ProviderCollector._plugin_context`),
        # so calling it first costs nothing extra. Any failure here must not
        # abort `register()` -- that would fail the whole plugin load -- and it
        # is not hidden: the registration below proceeds, the collector's
        # forward builds the same context, fails the same way, and Hermes logs
        # it (`Memory provider ... failed to register_system_prompt_section`).
        try:
            candidates.append(inner())
        except Exception:
            pass
    for candidate in candidates:
        sections = getattr(getattr(candidate, "_manager", None), "_system_prompt_sections", None)
        if sections is None:
            continue
        try:
            if section_id in sections:
                return True
        except TypeError:
            continue
    return False


def _register_optional_hook(ctx: _PluginContext, hook_name: str, callback: object) -> None:
    if not _host_supports_hook(hook_name):
        return
    try:
        _ = ctx.register_hook(hook_name, callback)
    except ValueError:
        return


def _context_managers(ctx: object) -> list[object]:
    """Return the plugin manager(s) reachable from ``ctx`` (including the memory-provider collector path)."""
    candidates = [ctx]
    inner = getattr(ctx, "_plugin_context", None)
    if callable(inner):
        try:
            candidates.append(inner())
        except (AttributeError, TypeError, ValueError, RuntimeError):
            pass
    managers: list[object] = []
    for candidate in candidates:
        manager = getattr(candidate, "_manager", None)
        if manager is not None and manager not in managers:
            managers.append(manager)
    return managers


def _middleware_already_registered(ctx: object, kind: str, callback: object) -> bool:
    """Prevent duplicate middleware registrations when Hermes calls ``register()`` on both plugin and memory loaders."""
    for manager in _context_managers(ctx):
        mw = getattr(manager, "_middleware", None)
        if isinstance(mw, dict):
            existing = mw.get(kind)
            if isinstance(existing, list) and callback in existing:
                return True
    return False


def _context_engine_slot_occupied(ctx: object) -> bool:
    """True when any reachable Hermes plugin manager already holds a registered context engine."""
    return any(getattr(manager, "_context_engine", None) is not None for manager in _context_managers(ctx))


def _register_optional_middleware(ctx: object, kind: str, callback: object) -> None:
    if _middleware_already_registered(ctx, kind, callback):
        return
    _register_optional_surface(ctx, "register_middleware", kind, callback)


def _register_local_context_engine(
    ctx: object,
    *,
    build_engine: object,
    read_posture: object,
) -> None:
    """Register OMH's KV-cache-safe epoch observation-masking ContextEngine only when explicitly selected.

    Hermes allows only ONE plugin ContextEngine globally. Never squat the slot
    unless ``context.engine: omh_local`` is configured in ``config.yaml`` or
    ``OMH_LOCAL_CONTEXT_ENGINE=on`` / ``local_context_engine: on`` is set.
    """
    if not callable(getattr(ctx, "register_context_engine", None)):
        return
    if _context_engine_slot_occupied(ctx):
        return
    if not callable(build_engine) or not callable(read_posture):
        return
    posture = read_posture()
    if not isinstance(posture, dict):
        return
    mode = posture.get("local_context_engine_mode")
    selected_engine = str(posture.get("context_engine") or "").strip().casefold()
    if mode == "off" or (mode != "on" and selected_engine != "omh_local"):
        return
    try:
        ce_mod = import_module("agent.context_engine")
        base_cls = getattr(ce_mod, "ContextEngine", None)
    except ModuleNotFoundError:
        return
    if base_cls is None:
        return
    ctx_len = posture["context_length"] if isinstance(posture.get("context_length"), int) else 32_768
    if callable(getattr(ctx, "register_context_engine", None)):
        try:
            ctx.register_context_engine(build_engine(base_cls, context_length=ctx_len))  # type: ignore[attr-defined]
        except (TypeError, ValueError):
            return


def _is_secondary_memory_collector(ctx: object) -> bool:
    """True when Hermes' memory-provider collector calls `register()` AFTER the plugin loader already enabled `omh`.

    Hermes imports `omh` twice under two distinct module trees: `hermes_plugins.omh`
    (plugin loader) and `_hermes_user_memory.omh__source_<digest>` (memory collector).
    Skipping duplicate RPC/command/idle/blueprint/context-ref registrations on the
    secondary collector prevents last-writer-wins split-brain globals and duplicate
    startup warnings.
    """
    if not callable(getattr(ctx, "_plugin_context", None)) or callable(getattr(ctx, "on_unload", None)):
        return False
    for manager in _context_managers(ctx):
        plugins = getattr(manager, "_plugins", None)
        if isinstance(plugins, dict):
            loaded = plugins.get("omh")
            if loaded is not None and getattr(loaded, "enabled", False):
                return True
    return False


def register(ctx: _PluginContext) -> None:
    """Register the OMH thin native bridge with Hermes.

    Two different loaders call this with two different contexts: the plugin
    loader, and the *memory provider* loader in ``plugins/memory/__init__.py``.
    Both now get the full registration, deliberately.

    This used to branch on ``hasattr(ctx, "register_memory_provider")`` and
    return early, assuming only the memory collector had that attribute. Hermes
    made both halves of the assumption false, and the failure was silent.
    ``PluginContext`` gained ``register_memory_provider`` -- recorded and inert
    unless ``memory.provider`` selects the plugin, added so a plugin's
    ``register()`` would stop dying on a missing attribute -- so OMH took the
    memory branch on the plugin path and returned. Meanwhile the collector's
    ``__getattr__`` began delegating every other ``register_*`` call to a real
    ``PluginContext``, so a provider "has the same registration surface as any
    other plugin". Result: every OMH tool and hook registered nowhere, while
    the plugin still reported ``enabled`` with no error. The only symptom was
    `omh_*` tools quietly absent from Hermes.

    Nothing is left to discriminate on, and nothing needs discriminating.
    Registering the provider on the plugin path is inert, and running the tool
    wiring on the memory path reaches the same registry. The early return only
    ever saved importing the tool modules on the memory path; that is the price
    of not silently registering nothing.

    Naming ``register_memory_provider`` here is also what makes this directory
    visible to Hermes' provider discovery, which text-scans ``__init__.py``.
    """
    # Metadata/parser imports serve the maintenance CLI, even on unsupported hosts.
    # Admit only at the loader entry, before any registration side effects.
    _admit_host()
    # Before any module that imports `omh` loads: on a Hermes install its
    # package manager prepares, the package OMH's installer recorded beside
    # this bundle is the only `omh` this interpreter can reach (#2166). A
    # metadata read, no package import, so the plugin-load deadline barely moves.
    from . import package_site

    package_site.ensure_recorded_package_site()
    from . import runtime_paths
    runtime_paths.note_host_registration(ctx)
    from .memory_provider import OmhMemoryProvider

    # Direct `ctx.register_memory_provider(...)` call (not name-indirected) so
    # Hermes' AST fallback (`_defines_memory_provider`) always finds OMH even if
    # the 8 KB text scan is ever bypassed.
    if callable(getattr(ctx, "register_memory_provider", None)):
        try:
            ctx.register_memory_provider(OmhMemoryProvider())  # type: ignore[attr-defined]
        except (TypeError, ValueError):
            pass
    # ``get_config`` is a real Hermes PluginContext API.  Disabled installs
    # neither import the guard nor import SQLite nor register its hooks.
    get_config = getattr(ctx, "get_config", None)
    activity_config = get_config("group_chat_activity", None) if callable(get_config) else None
    activity_enabled = isinstance(activity_config, dict) and activity_config.get("enabled") is True
    activity_status = None
    if activity_enabled and _host_supports_hook("on_room_member_activity", require_declared=True):
        from .tools.status_tool import group_activity_status
        try:
            from .native_activity_observer import ObserverHost, register as register_activity
            if isinstance(ctx, ObserverHost):
                activity_status = register_activity(ctx).status
            else:
                activity_status = lambda: {**group_activity_status(True), "compatibility": "unload_contract_unsupported"}
        except (OSError, ValueError, ImportError):
            # An optional observer failure must not unregister the normal bridge.
            activity_status = lambda: {**group_activity_status(True), "compatibility": "observer_setup_failed",
                                       "last_outcome": "setup_failed", "next_action": "Check OMH core availability and profile key permissions."}
    egress_config = get_config("egress_attempts", None) if callable(get_config) else None
    if isinstance(egress_config, dict) and egress_config.get("enabled") is True:
        from .egress_attempts import register as register_egress_attempts
        register_egress_attempts(ctx, egress_config)

    from .category_protocol import (
        CATEGORY_PROTOCOL_SECTION_ID,
        CATEGORY_PROTOCOL_SECTION_MAX_CHARS,
        category_protocol_section,
    )
    from .child_calibration import (
        CHILD_CALIBRATION_SECTION_ID,
        CHILD_CALIBRATION_SECTION_MAX_CHARS,
        child_calibration_section,
    )
    from .main_calibration import (
        MAIN_CALIBRATION_SECTION_ID,
        MAIN_CALIBRATION_SECTION_MAX_CHARS,
        main_calibration_section,
    )
    from .delegation_protocol import (
        DELEGATION_PROTOCOL_SECTION,
        DELEGATION_PROTOCOL_SECTION_ID,
        delegation_protocol_section,
    )
    from .hooks.llm_hooks import (
        AWARENESS_SECTION_ID,
        AWARENESS_SECTION_MAX_CHARS,
        awareness_system_prompt_section,
        pre_llm_call,
        start_import_warmup,
    )
    from .hooks.gateway_hooks import pre_gateway_dispatch
    from .hooks.result_transforms import transform_llm_output, transform_tool_result
    from .hooks.session_hooks import on_session_end, on_session_start, subagent_start, subagent_stop
    from .hooks.tool_hooks import post_tool_call, pre_tool_call
    from .hooks.verify_hooks import post_api_request, pre_verify
    from .local_runtime import make_local_tool_check
    from .tools.agent_board_tool import OMH_AGENT_BOARD_SCHEMA, omh_agent_board_handler
    from .tools.capability_tool import OMH_CAPABILITIES_SCHEMA, omh_capabilities_handler
    from .tools.chat_tool import OMH_INTERACT_SCHEMA, omh_interact_handler
    from .tools.context_tool import OMH_CONTEXT_SCHEMA, omh_context_handler
    from .tools.dag_tool import OMH_DAG_SCHEMA, omh_dag_handler
    from .tools.delegate_route_tool import OMH_DELEGATE_ROUTE_SCHEMA, omh_delegate_route_handler
    from .tools.decision_gate_tool import OMH_DECISION_GATE_SCHEMA, omh_decision_gate_handler
    from .tools.document_plan_tool import OMH_DOCUMENT_PLAN_SCHEMA, omh_document_plan_handler
    from .tools.evidence_tool import OMH_EVIDENCE_SCHEMA, omh_evidence_handler
    from .tools.hud_tool import OMH_HUD_SCHEMA, omh_hud_handler
    from .tools.jev_ask_tool import OMH_JEV_ASK_SCHEMA, jev_ask_available, omh_jev_ask_handler
    from .tools.lsp_nav_tool import (
        OMH_LSP_DEFINITION_SCHEMA,
        OMH_LSP_DIAGNOSTICS_SCHEMA,
        OMH_LSP_REFERENCES_SCHEMA,
        OMH_LSP_RENAME_SCHEMA,
        LSP_TOOLSET,
        _lsp_tools_enabled,
        lsp_definition_handler,
        lsp_diagnostics_handler,
        lsp_references_handler,
        lsp_rename_handler,
    )
    from .tools.loop_tool import OMH_LOOP_SCHEMA, omh_loop_handler
    from .tools.memory_tool import OMH_MEMORY_SCHEMA, omh_memory_handler
    from .tools.omher_terminal_tool import OMH_OMHER_TERMINAL_SCHEMA, omh_omher_terminal_handler, omher_present
    from .tools.probe_tool import OMH_PROBE_SCHEMA, omh_probe_handler
    from .tools.recommend_tool import OMH_RECOMMEND_SCHEMA, omh_recommend_handler
    from .tools.resume_tool import OMH_RESUME_SCHEMA, omh_resume_handler
    from .tools.role_tool import OMH_ROLE_SCHEMA, omh_role_handler
    from .tools.route_answer_tool import OMH_ROUTE_ANSWER_SCHEMA, omh_route_answer_handler
    from .tools.run_summary_tool import OMH_RUN_SUMMARY_SCHEMA, omh_run_summary_handler
    from .tools.source_trust_tool import OMH_SOURCE_TRUST_SCHEMA, omh_source_trust_handler
    from .tools.search_tool import OMH_SEARCH_SCHEMA, omh_search_handler
    from .tools.status_tool import OMH_STATUS_SCHEMA, omh_status_handler
    from .tools.team_tool import OMH_TEAM_SCHEMA, omh_team_handler
    from .tools.todo_tool import OMH_TODO_SCHEMA, omh_todo_handler
    from .tools.ui_tool import OMH_UI_SCHEMA, omh_ui_handler

    _ = ctx.register_tool(
        "omh_agent_board",
        _TOOLSET,
        OMH_AGENT_BOARD_SCHEMA,
        omh_agent_board_handler,
        check_fn=make_local_tool_check("omh_agent_board"),
        description=OMH_AGENT_BOARD_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_capabilities",
        _TOOLSET,
        OMH_CAPABILITIES_SCHEMA,
        omh_capabilities_handler,
        check_fn=make_local_tool_check("omh_capabilities"),
        description=OMH_CAPABILITIES_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_context",
        _TOOLSET,
        OMH_CONTEXT_SCHEMA,
        omh_context_handler,
        check_fn=make_local_tool_check("omh_context"),
        description=OMH_CONTEXT_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_dag",
        _TOOLSET,
        OMH_DAG_SCHEMA,
        omh_dag_handler,
        check_fn=make_local_tool_check("omh_dag"),
        description=OMH_DAG_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_delegate_route",
        _TOOLSET,
        OMH_DELEGATE_ROUTE_SCHEMA,
        omh_delegate_route_handler,
        description=OMH_DELEGATE_ROUTE_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_decision_gate",
        _TOOLSET,
        OMH_DECISION_GATE_SCHEMA,
        omh_decision_gate_handler,
        check_fn=make_local_tool_check("omh_decision_gate"),
        description=OMH_DECISION_GATE_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_document_plan",
        _TOOLSET,
        OMH_DOCUMENT_PLAN_SCHEMA,
        omh_document_plan_handler,
        check_fn=make_local_tool_check("omh_document_plan"),
        description=OMH_DOCUMENT_PLAN_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_gather_evidence",
        _TOOLSET,
        OMH_EVIDENCE_SCHEMA,
        omh_evidence_handler,
        check_fn=make_local_tool_check("omh_gather_evidence"),
        description=OMH_EVIDENCE_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_hud",
        _TOOLSET,
        OMH_HUD_SCHEMA,
        omh_hud_handler,
        check_fn=make_local_tool_check("omh_hud"),
        description=OMH_HUD_SCHEMA["description"],
    )
    # Opt-in semantic navigation tools over Hermes' own LSP service. A
    # dedicated toolset (`omh-lsp`, NOT the shared `omh` toolset) plus
    # `check_fn` keep their schema out of every turn unless the operator sets
    # OMH_LSP_TOOLS=1/true or the profile setting `lsp_tools`.
    _ = ctx.register_tool(
        "lsp_definition",
        LSP_TOOLSET,
        OMH_LSP_DEFINITION_SCHEMA,
        lsp_definition_handler,
        check_fn=_lsp_tools_enabled,
        description=OMH_LSP_DEFINITION_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "lsp_references",
        LSP_TOOLSET,
        OMH_LSP_REFERENCES_SCHEMA,
        lsp_references_handler,
        check_fn=_lsp_tools_enabled,
        description=OMH_LSP_REFERENCES_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "lsp_rename",
        LSP_TOOLSET,
        OMH_LSP_RENAME_SCHEMA,
        lsp_rename_handler,
        check_fn=_lsp_tools_enabled,
        description=OMH_LSP_RENAME_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "lsp_diagnostics",
        LSP_TOOLSET,
        OMH_LSP_DIAGNOSTICS_SCHEMA,
        lsp_diagnostics_handler,
        check_fn=_lsp_tools_enabled,
        description=OMH_LSP_DIAGNOSTICS_SCHEMA["description"],
    )
    # The one tool that sends data off the machine. `check_fn` keeps its
    # schema out of every turn unless a route resolves (a TypeSafe key, or an
    # OpenRouter key plus the operator setting), and `requires_env` is the
    # host's informational listing only -- it is never in `plugin.yaml`, where
    # Hermes would prompt every OMH install for a TypeSafe key.
    _ = ctx.register_tool(
        "omh_jev_ask",
        _TOOLSET,
        OMH_JEV_ASK_SCHEMA,
        omh_jev_ask_handler,
        check_fn=jev_ask_available,
        requires_env=["TYPESAFE_API_KEY"],
        description=OMH_JEV_ASK_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_interact",
        _TOOLSET,
        OMH_INTERACT_SCHEMA,
        omh_interact_handler,
        check_fn=make_local_tool_check("omh_interact"),
        description=OMH_INTERACT_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_loop",
        _TOOLSET,
        OMH_LOOP_SCHEMA,
        omh_loop_handler,
        check_fn=make_local_tool_check("omh_loop"),
        description=OMH_LOOP_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_memory",
        _TOOLSET,
        OMH_MEMORY_SCHEMA,
        omh_memory_handler,
        description=OMH_MEMORY_SCHEMA["description"],
    )
    # omher terminal links: only where omher keeps its folder, so other installs never carry the schema
    _ = ctx.register_tool(
        "omh_omher_terminal",
        _TOOLSET,
        OMH_OMHER_TERMINAL_SCHEMA,
        omh_omher_terminal_handler,
        check_fn=omher_present,
        description=OMH_OMHER_TERMINAL_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_probe",
        _TOOLSET,
        OMH_PROBE_SCHEMA,
        omh_probe_handler,
        check_fn=make_local_tool_check("omh_probe"),
        description=OMH_PROBE_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_recommend",
        _TOOLSET,
        OMH_RECOMMEND_SCHEMA,
        omh_recommend_handler,
        description=OMH_RECOMMEND_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_resume",
        _TOOLSET,
        OMH_RESUME_SCHEMA,
        omh_resume_handler,
        check_fn=make_local_tool_check("omh_resume"),
        description=OMH_RESUME_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_role",
        _TOOLSET,
        OMH_ROLE_SCHEMA,
        omh_role_handler,
        check_fn=make_local_tool_check("omh_role"),
        description=OMH_ROLE_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_route_answer",
        _TOOLSET,
        OMH_ROUTE_ANSWER_SCHEMA,
        omh_route_answer_handler,
        check_fn=make_local_tool_check("omh_route_answer"),
        description=OMH_ROUTE_ANSWER_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_run_summary",
        _TOOLSET,
        OMH_RUN_SUMMARY_SCHEMA,
        omh_run_summary_handler,
        check_fn=make_local_tool_check("omh_run_summary"),
        description=OMH_RUN_SUMMARY_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_source_trust",
        _TOOLSET,
        OMH_SOURCE_TRUST_SCHEMA,
        omh_source_trust_handler,
        check_fn=make_local_tool_check("omh_source_trust"),
        description=OMH_SOURCE_TRUST_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_search",
        _TOOLSET,
        OMH_SEARCH_SCHEMA,
        omh_search_handler,
        check_fn=make_local_tool_check("omh_search"),
        description=OMH_SEARCH_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_status",
        _TOOLSET,
        OMH_STATUS_SCHEMA,
        partial(omh_status_handler, group_activity_enabled=activity_enabled, group_activity_observer=activity_status),
        description=OMH_STATUS_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_team",
        _TOOLSET,
        OMH_TEAM_SCHEMA,
        omh_team_handler,
        check_fn=make_local_tool_check("omh_team"),
        description=OMH_TEAM_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_todo",
        _TOOLSET,
        OMH_TODO_SCHEMA,
        omh_todo_handler,
        description=OMH_TODO_SCHEMA["description"],
    )
    _ = ctx.register_tool(
        "omh_ui",
        _TOOLSET,
        OMH_UI_SCHEMA,
        omh_ui_handler,
        check_fn=make_local_tool_check("omh_ui"),
        description=OMH_UI_SCHEMA["description"],
    )
    _ = ctx.register_hook("on_session_end", on_session_end)
    _ = ctx.register_hook("pre_llm_call", pre_llm_call)
    # The session-stable primer moves into the system prompt where the host
    # offers a section for it; `pre_llm_call` keeps delivering it for any
    # session the section did not render for (`llm_hooks`).
    if not _section_already_registered(ctx, AWARENESS_SECTION_ID):
        _register_optional_surface(
            ctx,
            "register_system_prompt_section",
            AWARENESS_SECTION_ID,
            awareness_system_prompt_section,
            position="after_memory",
            max_chars=AWARENESS_SECTION_MAX_CHARS,
        )
    # Renders only for a `delegate_task` child (`delegation_protocol`), so the
    # parent's own prompt is unchanged.
    if not _section_already_registered(ctx, DELEGATION_PROTOCOL_SECTION_ID):
        _register_optional_surface(
            ctx,
            "register_system_prompt_section",
            DELEGATION_PROTOCOL_SECTION_ID,
            delegation_protocol_section,
            position="after_memory",
            max_chars=len(DELEGATION_PROTOCOL_SECTION),
        )
    # A distinct child-only section: shared model calibration, not a protocol
    # rewrite. Native section metadata cannot reliably expose effort, so this
    # applies to every child while fanout retains its own high-effort gate.
    if not _section_already_registered(ctx, CHILD_CALIBRATION_SECTION_ID):
        _register_optional_surface(
            ctx,
            "register_system_prompt_section",
            CHILD_CALIBRATION_SECTION_ID,
            child_calibration_section,
            position="after_memory",
            max_chars=CHILD_CALIBRATION_SECTION_MAX_CHARS,
        )
    # Per-category execution protocol + model-family micro-hint, rendered only
    # for delegated children bound to an OMH mixture category at `subagent_start`
    # without a custom identity prompt (`category_protocol`).
    if not _section_already_registered(ctx, CATEGORY_PROTOCOL_SECTION_ID):
        _register_optional_surface(
            ctx,
            "register_system_prompt_section",
            CATEGORY_PROTOCOL_SECTION_ID,
            category_protocol_section,
            position="after_memory",
            max_chars=CATEGORY_PROTOCOL_SECTION_MAX_CHARS,
        )
    # Main-session counterpart: one per-family execution block, rendered once at
    # session start; children are excluded and keep their own section above.
    if not _section_already_registered(ctx, MAIN_CALIBRATION_SECTION_ID):
        _register_optional_surface(
            ctx,
            "register_system_prompt_section",
            MAIN_CALIBRATION_SECTION_ID,
            main_calibration_section,
            position="after_memory",
            max_chars=MAIN_CALIBRATION_SECTION_MAX_CHARS,
        )
    _ = ctx.register_hook("pre_tool_call", pre_tool_call)
    _register_optional_hook(ctx, "on_session_start", on_session_start)
    _register_optional_hook(ctx, "post_tool_call", post_tool_call)
    _register_optional_hook(ctx, "pre_verify", pre_verify)
    _register_optional_hook(ctx, "post_api_request", post_api_request)
    _register_optional_hook(ctx, "subagent_start", subagent_start)
    _register_optional_hook(ctx, "subagent_stop", subagent_stop)
    _register_optional_hook(ctx, "transform_tool_result", transform_tool_result)
    _register_optional_hook(ctx, "transform_llm_output", transform_llm_output)
    _register_optional_hook(ctx, "pre_gateway_dispatch", pre_gateway_dispatch)
    from .hooks.ecosystem_hooks import (
        bind_ecosystem_context,
        kanban_task_blocked,
        kanban_task_claimed,
        kanban_task_completed,
        on_human_input_request,
        on_skill_lifecycle,
        post_compaction,
        reset_ecosystem_state,
    )
    from .native_surfaces import maybe_run_warm_reviewer, register_omh_native_surfaces
    from .rpc_surface import register_omh_rpc_surface, reset_rpc_state

    secondary_collector = _is_secondary_memory_collector(ctx)
    if not secondary_collector and callable(getattr(ctx, "register_transcription_provider", None)):
        import sys

        if sys.platform == "win32":
            from .isolated_stt import register_provider

            register_provider(ctx)
    # Direct `ctx.register_delegation_provider(...)` call for Hermes' provider
    # discovery (`delegation.backend: omh`).
    if not secondary_collector and callable(getattr(ctx, "register_delegation_provider", None)):
        from .delegation_provider import OmhDelegationProvider

        try:
            ctx.register_delegation_provider(OmhDelegationProvider())  # type: ignore[attr-defined]
        except (TypeError, ValueError):
            pass

    if not secondary_collector:
        bind_ecosystem_context(ctx)
    _register_optional_hook(ctx, "on_skill_lifecycle", on_skill_lifecycle)
    _register_optional_hook(ctx, "kanban_task_claimed", kanban_task_claimed)
    _register_optional_hook(ctx, "kanban_task_completed", kanban_task_completed)
    _register_optional_hook(ctx, "kanban_task_blocked", kanban_task_blocked)
    _register_optional_hook(ctx, "on_human_input_request", on_human_input_request)
    _register_optional_hook(ctx, "post_compaction", post_compaction)
    if not secondary_collector:
        register_omh_rpc_surface(ctx)
        register_omh_native_surfaces(ctx)
    # Pre-boundary memory flush (`memory_flush`) + opt-in warm-cache reviewer
    # (`warm_reviewer: on`): both use `ctx.fork_session` and fail open.
    from . import memory_flush
    from .memory_flush import post_llm_call as memory_flush_post_llm_call

    def _omh_post_llm_call(*args: object, **kwargs: object) -> object:
        res = memory_flush_post_llm_call(ctx, *args, **kwargs)
        maybe_run_warm_reviewer(
            ctx,
            side_question_token=kwargs.get("side_question_token"),
            hermes_home=kwargs.get("hermes_home"),
            session_id=kwargs.get("session_id") if isinstance(kwargs.get("session_id"), str) else None,
            is_subagent=bool(kwargs.get("is_subagent", False)),
        )
        return res

    _register_optional_hook(ctx, "post_llm_call", _omh_post_llm_call)
    # Official Hermes middleware (`hermes_cli/middleware.py`) & context engine
    # for local LLM wire safety, tool-call self-healing, and epoch observation
    # masking. Every middleware is a zero-cost no-op on cloud sessions (`auto`
    # mode), and `omh_local` activates only when `context.engine: omh_local`.
    from .local_context_engine import build_local_context_engine
    from .local_middleware import (
        local_llm_execution_middleware,
        local_llm_request_middleware,
        local_tool_request_middleware,
    )
    from .local_runtime import read_local_runtime_posture

    _register_optional_middleware(ctx, "llm_request", local_llm_request_middleware)
    _register_optional_middleware(ctx, "llm_execution", local_llm_execution_middleware)
    _register_optional_middleware(ctx, "tool_request", local_tool_request_middleware)
    # Local guard state is per session; `on_session_end` fires every turn (turn_finalizer), so the
    # reset rides the real session boundaries instead.
    from .local_middleware import reset_local_session

    _register_optional_hook(ctx, "on_session_finalize", reset_local_session)
    _register_optional_hook(ctx, "on_session_reset", reset_local_session)
    _register_local_context_engine(
        ctx,
        build_engine=build_local_context_engine,
        read_posture=read_local_runtime_posture,
    )
    get_config = getattr(ctx, "get_config", None)
    browser_config = get_config("browser_adapter", {}) if callable(get_config) else {}
    if isinstance(browser_config, dict) and browser_config.get("enabled") is True:
        from .browser_bridge import register as register_browser

        setattr(ctx, "browser_task", register_browser(ctx, browser_config))
    # Register a general hot-reload cleanup callback when the host offers `ctx.on_unload`.
    on_unload = getattr(ctx, "on_unload", None)
    if callable(on_unload):
        def _omh_unload() -> None:
            reset_ecosystem_state()
            reset_rpc_state()
            memory_flush.reset_windows()

        try:
            on_unload(_omh_unload)
        except (TypeError, ValueError):
            pass

    # Last, after every registration: the first turns' package imports move onto a daemon thread,
    # so register() itself takes no longer and a failed import there cannot unregister anything.
    start_import_warmup()
