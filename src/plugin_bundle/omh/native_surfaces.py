"""OMH native Hermes v0.23.6 extension surfaces:
- Opt-in warm-cache background reviewer (`warm_reviewer: on`) via `ctx.fork_session`
- Idle maintenance task (`omh_skill_health`) via `ctx.register_idle_task`
- Automation blueprints (`omh-ops-review`, `omh-pr-watch`, `omh-skill-health`)
- Context reference providers (`@plan:`, `@decision:`) via `ctx.register_context_reference`
- Non-blocking in-session commands (`/omh-status`, `/omh-board`) with `busy_policy="dispatch"`

Standalone-safe: zero ``omh.*`` imports, zero network calls, strict symlink/path guards.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import os
from pathlib import Path
from typing import Any

from .hooks.ecosystem_hooks import ecosystem_snapshot
from .memory_recall_settings import _read_setting
from .metadata import PROVIDED_HOOKS, PROVIDED_TOOLS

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


def maybe_run_warm_reviewer(
    ctx: object,
    *,
    side_question_token: object = None,
    hermes_home: str | Path | None = None,
    is_subagent: bool = False,
) -> bool:
    """Start a single read-only warm-cache review fork when opted in (`warm_reviewer: on`)."""
    if is_subagent or side_question_token is None:
        return False
    if configured_warm_reviewer_mode(hermes_home) != "on":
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
        return handle is not None
    except Exception:
        return False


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


def _safe_markdown_entries(directory: Path) -> list[Path]:
    if not directory.is_dir() or directory.is_symlink():
        return []
    try:
        root = directory.resolve()
    except OSError:
        return []
    items: list[Path] = []
    try:
        for child in sorted(directory.iterdir()):
            if child.is_symlink() or not child.is_file():
                continue
            if child.suffix.lower() not in {".md", ".txt", ".json"}:
                continue
            try:
                resolved = child.resolve()
                resolved.relative_to(root)
            except (OSError, ValueError):
                continue
            items.append(child)
    except OSError:
        return []
    return items


def _read_safe_reference_file(directory: Path, target: str) -> str | None:
    cleaned = (target or "").strip()
    if not cleaned or "/" in cleaned or "\\" in cleaned or ".." in cleaned or "\x00" in cleaned:
        return None
    if not directory.is_dir() or directory.is_symlink():
        return None
    candidates = [directory / cleaned]
    if not cleaned.endswith(".md"):
        candidates.append(directory / f"{cleaned}.md")
    try:
        root = directory.resolve()
    except OSError:
        return None
    for candidate in candidates:
        if candidate.is_symlink() or not candidate.is_file():
            continue
        try:
            resolved = candidate.resolve()
            resolved.relative_to(root)
            size = candidate.stat().st_size
            if size > _MAX_REFERENCE_BYTES:
                return None
            return candidate.read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            continue
    return None


class _LocalMarkdownRefProvider(_ContextRefBase):  # type: ignore[misc]
    subdir: str = ""

    def __init__(self, *, base_dir: Path | None = None) -> None:
        self._base_dir = base_dir

    def _folder(self) -> Path:
        root = self._base_dir if self._base_dir is not None else Path(os.getcwd())
        return root / ".omh" / self.subdir

    async def autocomplete(self, query: str, *, limit: int = 10) -> list[Any]:
        q = (query or "").strip().casefold()
        cap = max(1, min(int(limit or 10), _MAX_AUTOCOMPLETE_ITEMS))
        out: list[Any] = []
        for entry in _safe_markdown_entries(self._folder()):
            stem = entry.stem
            if q and q not in stem.casefold() and q not in entry.name.casefold():
                continue
            out.append(
                _CompletionItem(
                    text=f"@{self.prefix}:{stem}",
                    display=entry.name,
                    meta=self.description,
                )
            )
            if len(out) >= cap:
                break
        return out

    async def expand(self, target: str) -> str | None:
        text = _read_safe_reference_file(self._folder(), target)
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
        for provider in (OmhPlanReferenceProvider(), OmhDecisionReferenceProvider()):
            try:
                reg_ref(provider)
                summary["context_references"].append(provider.prefix)
            except (TypeError, ValueError, RuntimeError):
                continue

    reg_cmd = getattr(ctx, "register_command", None)
    if callable(reg_cmd):
        for name, handler, desc in (
            ("omh-status", _omh_status_command, "Show live OMH plugin & telemetry status"),
            ("omh-board", _omh_board_command, "Show observed OMH Kanban work board"),
        ):
            try:
                reg_cmd(name, handler, description=desc, busy_policy="dispatch")
                summary["commands"].append(name)
            except (TypeError, ValueError, RuntimeError):
                continue

    return summary
