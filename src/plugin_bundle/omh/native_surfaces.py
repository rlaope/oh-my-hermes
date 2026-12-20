"""OMH native Hermes v0.23.6 extension surfaces:
- Opt-in warm-cache background reviewer (`warm_reviewer: on`) via `ctx.fork_session`
- Idle maintenance task (`omh_skill_health`) via `ctx.register_idle_task`
- Automation blueprints (`omh-ops-review`, `omh-pr-watch`, `omh-skill-health`)
- Context reference providers (`@plan:`, `@decision:`) via `ctx.register_context_reference`
- Non-blocking in-session commands (`/omh-status`, `/omh-board`, `/persistent`) with `busy_policy="dispatch"`

Standalone-safe: zero ``omh.*`` imports, zero network calls, strict symlink/path guards.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import logging
import os
from pathlib import Path
import threading
from typing import Any

from . import persistent_input, runtime_paths as _runtime_paths
from .hooks.ecosystem_hooks import ecosystem_snapshot
from .memory_recall_settings import _read_setting
from .metadata import PROVIDED_HOOKS, PROVIDED_TOOLS
from .rpc_surface import emit_session_update

_LOGGER = logging.getLogger(__name__)

WARM_REVIEWER_SETTING = "warm_reviewer"
WARM_REVIEWER_MODES = ("off", "on")
DEFAULT_WARM_REVIEWER_MODE = "off"

WARM_REVIEWER_PROMPT = (
    "Read-only warm-cache verification pass. Check the last response for obvious factual contradictions, "
    "unverified claims, or skipped verification steps. Do not call any mutating tool. "
    "If everything is grounded or no verification is needed, answer exactly NO_REPLY."
)

_MAX_REFERENCE_BYTES = 64 * 1024
_MAX_AUTOCOMPLETE_ITEMS = 25


def _safe_default_hermes_home() -> Path | None:
    try:
        return _runtime_paths.default_hermes_home()
    except Exception as exc:
        _LOGGER.debug("reviewer home resolution failed: %s", type(exc).__name__)
        return None


def configured_warm_reviewer_mode(hermes_home: str | Path | None) -> str:
    """Default ``off`` so OMH never consumes ``side_question_token`` without explicit opt-in."""
    return str(
        _read_setting(
            hermes_home,
            WARM_REVIEWER_SETTING,
            WARM_REVIEWER_MODES,
            DEFAULT_WARM_REVIEWER_MODE,
        )["value"]
    )


def _deliver_warm_review(ctx: object, session_id: str, handle: object) -> None:
    """Background consumer so opted-in warm reviews never discard non-empty findings."""
    wait = getattr(handle, "wait", None) or getattr(handle, "result", None)
    if not callable(wait):
        return
    try:
        res = wait(timeout=20.0) if "timeout" in getattr(wait, "__code__", type("_", (), {"co_varnames": ()})()).co_varnames else wait()
    except Exception as exc:
        _LOGGER.debug("reviewer result read failed: %s", type(exc).__name__)
        return
    text = ""
    if isinstance(res, str):
        text = res.strip()
    elif isinstance(res, Mapping):
        text = str(res.get("text") or res.get("final_response") or res.get("output") or "").strip()
    else:
        text = str(getattr(res, "text", "") or getattr(res, "final_response", "") or "").strip()
    if not text or text.upper() == "NO_REPLY":
        return
    if session_id:
        emit_session_update(ctx, session_id, "warm_review.finding", {"text": text[:1200]})


def maybe_run_warm_reviewer(
    ctx: object,
    *,
    side_question_token: object = None,
    hermes_home: str | Path | None = None,
    session_id: str | None = None,
    is_subagent: bool = False,
) -> bool:
    """Start a single read-only warm-cache review fork when opted in (`warm_reviewer: on`)."""
    in_child = getattr(ctx, "in_delegated_child", None)
    if is_subagent or (callable(in_child) and bool(in_child())):
        return False
    if side_question_token is None:
        return False
    resolved_home = hermes_home if hermes_home is not None else _safe_default_hermes_home()
    if configured_warm_reviewer_mode(resolved_home) != "on":
        return False
    fork = getattr(ctx, "fork_session", None)
    if not callable(fork):
        return False
    try:
        handle = fork(
            side_question_token,
            WARM_REVIEWER_PROMPT,
            tools=(),
            max_iterations=1,
        )
    except Exception as exc:
        _LOGGER.debug("reviewer fork failed: %s", type(exc).__name__)
        return False
    if handle is None:
        return False
    sid = str(session_id or "")
    if callable(getattr(handle, "wait", None)) or callable(getattr(handle, "result", None)):
        threading.Thread(
            target=_deliver_warm_review,
            args=(ctx, sid, handle),
            daemon=True,
            name="omh-warm-reviewer",
        ).start()
    return True


def run_skill_health_idle_task(_run: object = None) -> str:
    """Pure local metadata summary for Hermes' idle task scheduler."""
    snap = ecosystem_snapshot()
    skill_count = int(snap.get("skill_events_count", 0))
    compactions = int((snap.get("compaction") or {}).get("compaction_count", 0))
    return f"omh skill_health: {skill_count} lifecycle events, {compactions} compactions observed"


OMH_AUTOMATION_BLUEPRINTS: tuple[dict[str, Any], ...] = (
    {
        "key": "omh-ops-review",
        "title": "OMH Daily Ops Review",
        "description": "Summarize active plans, open blockers, and verification status across the workspace.",
        "schedule_template": "0 9 * * 1-5",
        "prompt_template": "Run an OMH ops review: inspect active plans, recent verification runs, and open blockers.",
        "category": "engineering",
        "tags": ("omh", "ops", "review"),
    },
    {
        "key": "omh-pr-watch",
        "title": "OMH PR & CI Watch",
        "description": "Check open pull requests, CI check status, and unaddressed review comments.",
        "schedule_template": "0 */4 * * 1-5",
        "prompt_template": "Check open pull requests and CI checks for this repository and report anything needing attention.",
        "category": "engineering",
        "tags": ("omh", "github", "ci"),
    },
    {
        "key": "omh-skill-health",
        "title": "OMH Skill Health Digest",
        "description": "Review skill lifecycle changes and flag unused or stale project skills.",
        "schedule_template": "0 10 * * 1",
        "prompt_template": "Inspect OMH skill health metadata and summarize recently modified or stale skills.",
        "category": "maintenance",
        "tags": ("omh", "skills", "maintenance"),
    },
)


def _load_context_ref_types() -> tuple[type, type]:
    try:
        from agent import context_references as mod  # type: ignore[import-not-found]
    except ModuleNotFoundError as exc:
        if exc.name not in {"agent", "agent.context_references"}:
            raise
        mod = None
    if mod is not None:
        base = getattr(mod, "ContextReferenceProvider", None)
        item = getattr(mod, "ContextCompletionItem", None)
        if isinstance(base, type) and isinstance(item, type):
            return base, item

    @dataclass
    class _FallbackCompletionItem:
        text: str
        display: str = ""
        meta: str = ""

        def __post_init__(self) -> None:
            self.display = self.display or self.text

    class _FallbackProvider:
        prefix: str = ""
        description: str = ""

    return _FallbackProvider, _FallbackCompletionItem


_ContextRefBase, _CompletionItem = _load_context_ref_types()


def _resolve_workspace_root(base_dir: Path | None, ctx: object | None) -> Path:
    if base_dir is not None:
        return base_dir
    if ctx is not None:
        session_cwd = getattr(ctx, "session_cwd", None)
        if callable(session_cwd):
            try:
                cwd = session_cwd()
                if isinstance(cwd, (str, Path)) and str(cwd).strip():
                    return Path(cwd)
            except Exception as exc:
                _LOGGER.debug("session workspace resolution failed: %s", type(exc).__name__)
    try:
        from agent import runtime_cwd as _rcwd  # type: ignore[import-not-found]
    except ModuleNotFoundError:
        _rcwd = None
    if _rcwd is not None:
        for fn_name in ("resolve_context_cwd", "resolve_agent_cwd"):
            fn = getattr(_rcwd, fn_name, None)
            if callable(fn):
                try:
                    cwd = fn()
                    if isinstance(cwd, (str, Path)) and str(cwd).strip():
                        return Path(cwd)
                except Exception as exc:
                    _LOGGER.debug("runtime workspace resolution failed: %s", type(exc).__name__)
                    continue
    return Path(os.getcwd())


def _safe_subdir(workspace: Path, subdir: str) -> tuple[Path, Path] | None:
    """Return `(resolved_workspace, subdir_path)` only when neither `.omh` nor `subdir` is a symlink."""
    try:
        ws_root = workspace.resolve()
    except OSError:
        return None
    omh_dir = workspace / ".omh"
    if omh_dir.is_symlink() or not omh_dir.is_dir():
        return None
    directory = omh_dir / subdir
    if directory.is_symlink() or not directory.is_dir():
        return None
    try:
        directory.resolve().relative_to(ws_root)
    except (OSError, ValueError):
        return None
    return ws_root, directory


def _safe_markdown_entries(workspace: Path, subdir: str) -> list[Path]:
    checked = _safe_subdir(workspace, subdir)
    if checked is None:
        return []
    ws_root, directory = checked
    items: list[Path] = []
    try:
        for child in sorted(directory.iterdir()):
            if child.is_symlink() or not child.is_file():
                continue
            if child.suffix.lower() not in {".md", ".txt", ".json"}:
                continue
            try:
                child.resolve().relative_to(ws_root)
            except (OSError, ValueError):
                continue
            items.append(child)
    except OSError:
        return []
    return items


def _read_safe_reference_file(workspace: Path, subdir: str, target: str) -> str | None:
    cleaned = (target or "").strip()
    if not cleaned or "/" in cleaned or "\\" in cleaned or ".." in cleaned or "\x00" in cleaned:
        return None
    checked = _safe_subdir(workspace, subdir)
    if checked is None:
        return None
    ws_root, directory = checked
    candidates = [directory / cleaned]
    if not cleaned.endswith(".md"):
        candidates.append(directory / f"{cleaned}.md")
    for candidate in candidates:
        if candidate.is_symlink() or not candidate.is_file():
            continue
        try:
            candidate.resolve().relative_to(ws_root)
            if candidate.stat().st_size > _MAX_REFERENCE_BYTES:
                return None
            return candidate.read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            continue
    return None


class _LocalMarkdownRefProvider(_ContextRefBase):  # type: ignore[misc]
    subdir: str = ""

    def __init__(self, *, base_dir: Path | None = None, ctx: object | None = None) -> None:
        self._base_dir = base_dir
        self._ctx = ctx

    def _workspace(self) -> Path:
        return _resolve_workspace_root(self._base_dir, self._ctx)

    async def autocomplete(self, query: str, *, limit: int = 10) -> list[Any]:
        q = (query or "").strip().casefold()
        cap = max(1, min(int(limit or 10), _MAX_AUTOCOMPLETE_ITEMS))
        out: list[Any] = []
        for entry in _safe_markdown_entries(self._workspace(), self.subdir):
            stem = entry.stem
            if q and q not in stem.casefold() and q not in entry.name.casefold():
                continue
            # Hermes (`tui_gateway/methods_complete.py`) prepends `@{prefix}:` itself.
            out.append(
                _CompletionItem(
                    text=stem,
                    display=entry.name,
                    meta=self.description,
                )
            )
            if len(out) >= cap:
                break
        return out

    async def expand(self, target: str) -> str | None:
        text = _read_safe_reference_file(self._workspace(), self.subdir, target)
        if text is None:
            return None
        return f"[OMH @{self.prefix}:{target.strip()}]\n{text}"


class OmhPlanReferenceProvider(_LocalMarkdownRefProvider):
    prefix = "plan"
    description = "OMH workspace plan (.omh/plans/)"
    subdir = "plans"


class OmhDecisionReferenceProvider(_LocalMarkdownRefProvider):
    prefix = "decision"
    description = "OMH workspace decision record (.omh/decisions/)"
    subdir = "decisions"


def _omh_status_command(_raw_args: str = "", **_kwargs: Any) -> str:
    snap = ecosystem_snapshot()
    kanban = snap.get("kanban_tasks") or []
    compactions = (snap.get("compaction") or {}).get("compaction_count", 0)
    return (
        f"OMH plugin active | tools={len(PROVIDED_TOOLS)} hooks={len(PROVIDED_HOOKS)} "
        f"kanban_tasks={len(kanban)} compactions={compactions}"
    )


def _omh_board_command(_raw_args: str = "", **_kwargs: Any) -> str:
    snap = ecosystem_snapshot()
    tasks = snap.get("kanban_tasks") or []
    if not tasks:
        return "OMH work board: no observed Kanban tasks yet."
    lines = ["OMH work board (observed):"]
    for item in tasks[-10:]:
        if isinstance(item, Mapping):
            lines.append(
                f"- {item.get('task_id', '?')} [{item.get('state', '?')}] "
                f"worker={item.get('worker') or '-'}"
            )
    return "\n".join(lines)


def _persistent_command(raw_args: str = "", **_kwargs: Any) -> str:
    """Hermes displays a plugin command's return as text. Only the person can run the native command."""
    action, objective = persistent_input.parse(f"/persistent {raw_args}") or ("help", "")
    status = "Send /goal status to check the Hermes goal in this chat."
    if action == "status":
        return status
    if action == "start" and objective:
        # Never reflect the objective into a shared room or a second executable command.
        return (
            f"No goal started. {status} To set a new goal, send /goal -- <objective> "
            "and replace <objective> with your request. This replaces any existing goal and its gates."
        )
    control = {"pause": "pause", "resume": "resume", "stop": "clear"}.get(action)
    if control:
        return f"{status} Only if that is the goal you intend to {action}, send /goal {control}."
    return (
        "This client shows instructions only. Use /persistent start <objective> in the OMH terminal "
        "or OMHER for Persistent Mode. To set a native Hermes goal here, check /goal status "
        "before sending /goal -- <objective> with your own objective."
    )


def _blueprint_already_registered(ctx: object, key: str) -> bool:
    mgr = getattr(ctx, "_manager", None)
    bps = getattr(mgr, "_automation_blueprints", None) if mgr is not None else None
    if isinstance(bps, Mapping):
        return f"omh:{key}" in bps or key in bps
    return False


def _context_ref_already_registered(prefix: str) -> bool:
    try:
        from agent import context_references as mod  # type: ignore[import-not-found]
    except ModuleNotFoundError:
        return False
    providers = getattr(mod, "_context_reference_providers", None)
    return isinstance(providers, Mapping) and prefix in providers


def register_omh_native_surfaces(ctx: object) -> dict[str, list[str]]:
    """Register idle tasks, automation blueprints, @-references, and slash commands."""
    summary: dict[str, list[str]] = {
        "idle_tasks": [],
        "blueprints": [],
        "context_references": [],
        "commands": [],
    }

    reg_idle = getattr(ctx, "register_idle_task", None)
    if callable(reg_idle):
        try:
            reg_idle(
                "omh_skill_health",
                run_skill_health_idle_task,
                interval_hours=24.0,
                min_idle_hours=2.0,
                first_run="defer",
            )
            summary["idle_tasks"].append("omh_skill_health")
        except (TypeError, ValueError, RuntimeError):
            pass

    reg_bp = getattr(ctx, "register_automation_blueprint", None)
    if callable(reg_bp):
        for bp in OMH_AUTOMATION_BLUEPRINTS:
            if _blueprint_already_registered(ctx, bp["key"]):
                continue
            try:
                res = reg_bp(
                    bp["key"],
                    title=bp["title"],
                    description=bp["description"],
                    schedule_template=bp["schedule_template"],
                    prompt_template=bp["prompt_template"],
                    category=bp["category"],
                    tags=bp["tags"],
                )
                if res is not None:
                    summary["blueprints"].append(bp["key"])
            except (TypeError, ValueError, RuntimeError):
                continue

    reg_ref = getattr(ctx, "register_context_reference", None)
    if callable(reg_ref):
        for provider in (OmhPlanReferenceProvider(ctx=ctx), OmhDecisionReferenceProvider(ctx=ctx)):
            if _context_ref_already_registered(provider.prefix):
                continue
            try:
                reg_ref(provider)
                summary["context_references"].append(provider.prefix)
            except (TypeError, ValueError, RuntimeError):
                continue

    reg_cmd = getattr(ctx, "register_command", None)
    if callable(reg_cmd):
        commands = getattr(getattr(ctx, "_manager", None), "_plugin_commands", None)
        for name, handler, desc in (
            ("omh-status", _omh_status_command, "Show live OMH plugin & telemetry status"),
            ("omh-board", _omh_board_command, "Show observed OMH Kanban work board"),
            ("persistent", _persistent_command, "Show how to use a native Hermes goal in this client"),
        ):
            # This unprefixed fallback must not displace an existing plugin's command.
            if name == "persistent" and isinstance(commands, Mapping) and name in commands:
                entry = commands[name]
                if not isinstance(entry, Mapping) or entry.get("plugin_key") != getattr(ctx, "plugin_id", "omh"):
                    continue
            try:
                hints = {"args_hint": "<action> [objective]"} if name == "persistent" else {}
                registered = reg_cmd(name, handler, description=desc, busy_policy="dispatch", **hints)
                if registered is not None or not isinstance(commands, Mapping) or name in commands:
                    summary["commands"].append(name)
            except (TypeError, ValueError, RuntimeError):
                continue

    return summary
