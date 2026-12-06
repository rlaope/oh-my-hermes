"""Export approved OMH memory records as an Obsidian-compatible Markdown wiki.

Bridges OMH's deterministic wiki blueprint (`src/workflows/wiki_blueprint.py`)
with live approved OMH-local memory records, grouping them by optional spatial
`wing` -> `room` slugs (defaulting uncategorized records to `wing="general"`,
`room=<record_type>`).

Governance & filesystem safety invariants:
- Reads ONLY approved, replay-eligible, non-expired, non-principal-restricted
  records inside the resolved scope (`project:<repo>` + `user-global`, or
  `user-global` when no repository is resolved).
- Principal-bound (v3) records never enter an unauthenticated wiki export.
- Verbatim drawers are attached ONLY when `include_drawers=True` and only for
  records that already passed every approval, eligibility, scope, and principal
  gate; `read_drawer` independently enforces symlink refusal, digest integrity,
  and credential rejection.
- Validates `output_dir` (non-empty, NUL-free, not a symlink/junction), refuses
  symlinked subdirectories or target files, and writes atomically with
  `O_CREAT | O_EXCL | O_NOFOLLOW | O_BINARY` + `os.replace`.
- Zero broad `except` handlers.
"""

from __future__ import annotations

from datetime import datetime, timezone
import errno
import html
import os
from pathlib import Path
import secrets
import stat
from typing import Any

from ..paths import OmhPaths
from ..plugin_bundle.omh.awareness_delivery import _with_windows_retry
from ..plugin_bundle.omh.hermes_memory import classify_record_expiry
from ..plugin_bundle.omh.memory_drawer import read_drawer
from ..plugin_bundle.omh.memory_governance import contains_credential_like_material
from ..plugin_bundle.omh.memory_principals import principal_recall_decision
from ..plugin_bundle.omh.memory_recall_selector import _evaluate_memory_artifact
from ..plugin_bundle.omh.memory_recall_support import (
    PROJECT_MEMORY_RECORD_SCHEMA_VERSION,
    WINDOWS_RESERVED_DEVICE_STEMS,
    _record_staleness,
    record_room,
    record_subject,
    record_wing,
)
from ..plugin_bundle.omh.memory_store_io import (
    _is_link_stat,
    project_memory_review_resolver,
    read_project_memory_records,
    recall_operation_states,
    utc_now,
)
from ..plugin_bundle.omh.project_identity import resolve_project_identity
from .wiki_blueprint import WikiBlueprintRequest, build_wiki_blueprint

MEMORY_WIKI_EXPORT_SCHEMA_VERSION = "omh_memory_wiki_export/v1"
DEFAULT_WIKI_WING = "general"
_VALID_FALLBACK_ROOMS = frozenset({"fact", "decision", "lesson", "procedure", "episode"})
_APPROVED_ADMISSION_STATES = frozenset({"approved_auto_safe", "approved_manual"})


def export_memory_wiki(
    paths: OmhPaths,
    output_dir: str | Path,
    *,
    repo_root: str | Path | None = None,
    include_drawers: bool = False,
    dry_run: bool = False,
    now: datetime | None = None,
) -> dict[str, object]:
    """Export approved, eligible OMH memory records to an Obsidian Markdown wiki.

    When `dry_run=True`, performs all validation, filtering, grouping, and
    planning without creating directories or writing files.
    """
    output_path = _validate_output_dir(output_dir)
    clock_now = (now if now is not None else datetime.now(timezone.utc)).astimezone(timezone.utc)
    exported_at = clock_now.replace(microsecond=0).isoformat().replace("+00:00", "Z") if now is not None else utc_now()

    allowed_scopes, project_identity = _resolve_export_scopes(repo_root)
    eligible_records, excluded_count = _select_exportable_records(
        paths.omh_home,
        allowed_scopes=allowed_scopes,
        now=clock_now,
    )

    grouped: dict[str, dict[str, list[dict[str, Any]]]] = {}
    observed_types: set[str] = set()
    for record in eligible_records:
        wing = record_wing(record) or DEFAULT_WIKI_WING
        record_type = str(record.get("record_type", "fact") or "fact").strip().lower()
        fallback_room = record_type if record_type in _VALID_FALLBACK_ROOMS else "fact"
        room = record_room(record) or fallback_room
        observed_types.add(fallback_room)
        grouped.setdefault(wing, {}).setdefault(room, []).append(record)

    for rooms in grouped.values():
        for room_records in rooms.values():
            room_records.sort(
                key=lambda item: (str(item.get("approved_at", "")), str(item.get("record_id", ""))),
                reverse=True,
            )

    blueprint = build_wiki_blueprint(
        WikiBlueprintRequest(
            text="Obsidian markdown vault for OMH memory with Hermes agent readers",
            audience_scale="personal",
            knowledge_types=tuple(sorted(observed_types)) or ("fact", "decision"),
            readers=("hermes",),
        )
    )
    organization_model = str(blueprint["organization_model"]["name"])

    drawers_by_id: dict[str, dict[str, Any]] = {}
    if include_drawers:
        for record in eligible_records:
            record_id = str(record.get("record_id", "") or "")
            if not record_id:
                continue
            drawer = read_drawer(paths.omh_home, record_id)
            if drawer is not None:
                drawers_by_id[record_id] = drawer

    rendered_files = _render_wiki_files(
        grouped,
        exported_at=exported_at,
        organization_model=organization_model,
        drawers_by_id=drawers_by_id,
        include_drawers=bool(include_drawers),
        project_identity=project_identity,
    )
    _validate_planned_paths(rendered_files)

    if output_path.exists():
        _preflight_existing_targets(output_path, rendered_files)

    if not dry_run:
        _write_wiki_tree(output_path, rendered_files)

    wings_summary = {
        wing: {
            "record_count": sum(len(items) for items in rooms.values()),
            "rooms": {room: len(items) for room, items in sorted(rooms.items())},
        }
        for wing, rooms in sorted(grouped.items())
    }
    return {
        "schema_version": MEMORY_WIKI_EXPORT_SCHEMA_VERSION,
        "exported": not dry_run,
        "dry_run": bool(dry_run),
        "output_dir": str(output_path),
        "exported_at": exported_at,
        "include_drawers": bool(include_drawers),
        "scope_allowlist": list(allowed_scopes),
        "record_count": len(eligible_records),
        "excluded_count": excluded_count,
        "drawer_count": len(drawers_by_id),
        "wing_count": len(grouped),
        "room_count": sum(len(rooms) for rooms in grouped.values()),
        "wings": wings_summary,
        "files": sorted(rendered_files.keys()),
        "wiki_blueprint": {
            "schema_version": str(blueprint["schema_version"]),
            "organization_model": organization_model,
            "destination_kind": str(blueprint["destination"]["kind"]),
        },
        "claim_boundary": (
            "Exported Markdown files are a read-only snapshot of approved OMH-local memory records; "
            "exporting does not modify OMH memory or Hermes internal memory."
        ),
    }


def _validate_output_dir(output_dir: str | Path) -> Path:
    if not isinstance(output_dir, (str, os.PathLike)):
        raise ValueError("output_dir must be a non-empty path")
    raw = os.fspath(output_dir)
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("output_dir must be non-empty")
    if "\x00" in raw:
        raise ValueError("output_dir must not contain NUL characters")
    expanded = Path(os.path.abspath(Path(raw).expanduser()))
    try:
        info = os.lstat(expanded)
    except FileNotFoundError:
        return expanded
    if _is_link_stat(info):
        raise OSError(errno.ELOOP, "wiki export refuses a symlinked or junctioned output_dir", str(expanded))
    if not stat.S_ISDIR(info.st_mode):
        raise OSError(errno.ENOTDIR, "wiki export output_dir exists and is not a directory", str(expanded))
    return expanded


def _resolve_export_scopes(repo_root: str | Path | None) -> tuple[list[dict[str, str]], str]:
    scopes: list[dict[str, str]] = [{"kind": "user-global", "ref": "default"}]
    project_identity = ""
    if repo_root is not None:
        raw_repo = os.fspath(repo_root)
        if not isinstance(raw_repo, str) or "\x00" in raw_repo:
            raise ValueError("repo_root must be a valid path without NUL characters")
        if raw_repo.strip():
            resolved = resolve_project_identity(Path(raw_repo).expanduser())
            if resolved.state == "resolved" and resolved.identity:
                project_identity = resolved.identity
                scopes.append({"kind": "project", "ref": project_identity})
    return scopes, project_identity


def _select_exportable_records(
    omh_home: Path,
    *,
    allowed_scopes: list[dict[str, str]],
    now: datetime,
) -> tuple[list[dict[str, Any]], int]:
    """Return `(eligible_records, excluded_count)` under strict governance gates."""
    records = read_project_memory_records(omh_home)
    if not records:
        return [], 0
    reviews = project_memory_review_resolver(omh_home)
    operation_states = recall_operation_states(omh_home, records)
    eligible: list[dict[str, Any]] = []
    excluded = 0
    for record in records:
        if not _record_is_exportable(
            record,
            allowed_scopes=allowed_scopes,
            reviews=reviews,
            operation_states=operation_states,
            now=now,
        ):
            excluded += 1
            continue
        eligible.append(record)
    return eligible, excluded


def _record_is_exportable(
    record: dict[str, Any],
    *,
    allowed_scopes: list[dict[str, str]],
    reviews: dict[str, dict[str, object]],
    operation_states: dict[str, str],
    now: datetime,
) -> bool:
    # Principal-restricted (v3) or identity-bound records never enter an
    # unauthenticated filesystem wiki export.
    if record.get("schema_version") != PROJECT_MEMORY_RECORD_SCHEMA_VERSION:
        return False
    if record.get("identity") is not None:
        return False
    if not principal_recall_decision(record, None, shared_surface=False)["allowed"]:
        return False
    if record.get("scope") not in allowed_scopes:
        return False
    admission = record.get("admission")
    if not isinstance(admission, dict) or admission.get("state") not in _APPROVED_ADMISSION_STATES:
        return False
    if record.get("superseded_by"):
        return False
    if classify_record_expiry(record, now=now) == "expired":
        return False
    evaluation = _evaluate_memory_artifact(
        record,
        operation_states=operation_states,
        now=now,
        requested_scope=record.get("scope"),
        review_resolver=reviews,
    )
    if evaluation.get("eligible") is not True:
        return False
    staleness = _record_staleness(record, now=now)
    if str(staleness.get("source_state", "")) in {"changed", "unreadable"}:
        return False
    summary = str(record.get("summary", "") or "")
    if not summary.strip() or contains_credential_like_material(summary):
        return False
    return True


def _render_wiki_files(
    grouped: dict[str, dict[str, list[dict[str, Any]]]],
    *,
    exported_at: str,
    organization_model: str,
    drawers_by_id: dict[str, dict[str, Any]],
    include_drawers: bool,
    project_identity: str,
) -> dict[str, str]:
    files: dict[str, str] = {}
    total_records = sum(len(items) for rooms in grouped.values() for items in rooms.values())
    total_rooms = sum(len(rooms) for rooms in grouped.values())

    files["INDEX.md"] = _render_index_markdown(
        grouped,
        exported_at=exported_at,
        organization_model=organization_model,
        total_records=total_records,
        total_rooms=total_rooms,
        project_identity=project_identity,
    )
    for wing, rooms in sorted(grouped.items()):
        wing_record_count = sum(len(items) for items in rooms.values())
        files[f"{wing}/_overview.md"] = _render_wing_overview_markdown(
            wing,
            rooms,
            exported_at=exported_at,
            wing_record_count=wing_record_count,
        )
        for room, records in sorted(rooms.items()):
            files[f"{wing}/{room}.md"] = _render_room_markdown(
                wing,
                room,
                records,
                exported_at=exported_at,
                drawers_by_id=drawers_by_id,
                include_drawers=include_drawers,
            )
    return files


def _yaml_frontmatter(fields: list[tuple[str, object]]) -> str:
    lines = ["---"]
    for key, value in fields:
        if isinstance(value, bool):
            rendered = "true" if value else "false"
        elif isinstance(value, int):
            rendered = str(value)
        else:
            escaped = str(value).replace("\\", "\\\\").replace('"', '\\"')
            rendered = f'"{escaped}"'
        lines.append(f"{key}: {rendered}")
    lines.append("---")
    return "\n".join(lines)


def _render_index_markdown(
    grouped: dict[str, dict[str, list[dict[str, Any]]]],
    *,
    exported_at: str,
    organization_model: str,
    total_records: int,
    total_rooms: int,
    project_identity: str,
) -> str:
    frontmatter = _yaml_frontmatter(
        [
            ("source", "oh-my-hermes"),
            ("exported_at", exported_at),
            ("organization_model", organization_model),
            ("wing", "index"),
            ("room", "moc"),
            ("record_count", total_records),
            ("wing_count", len(grouped)),
            ("room_count", total_rooms),
        ]
    )
    lines = [
        frontmatter,
        "",
        "# OMH Memory Wiki (Map of Content)",
        "",
        f"- **Organization model**: {organization_model}",
        f"- **Exported at**: `{exported_at}`",
        f"- **Records**: {total_records} across {len(grouped)} wing(s) and {total_rooms} room(s)",
    ]
    if project_identity:
        lines.append(f"- **Scope**: `user-global` + `project:{project_identity}`")
    else:
        lines.append("- **Scope**: `user-global`")
    lines.append("")
    lines.append("## Wings")
    lines.append("")
    if not grouped:
        lines.append("_No approved, eligible memory records in this scope._")
        lines.append("")
        return "\n".join(lines)
    for wing, rooms in sorted(grouped.items()):
        wing_total = sum(len(items) for items in rooms.values())
        lines.append(f"- [[{wing}/_overview|{wing}]] ({wing_total} record(s), {len(rooms)} room(s))")
        for room, records in sorted(rooms.items()):
            lines.append(f"  - [[{wing}/{room}|{room}]] ({len(records)})")
    lines.append("")
    return "\n".join(lines)


def _render_wing_overview_markdown(
    wing: str,
    rooms: dict[str, list[dict[str, Any]]],
    *,
    exported_at: str,
    wing_record_count: int,
) -> str:
    frontmatter = _yaml_frontmatter(
        [
            ("source", "oh-my-hermes"),
            ("exported_at", exported_at),
            ("wing", wing),
            ("room", "_overview"),
            ("record_count", wing_record_count),
            ("room_count", len(rooms)),
        ]
    )
    lines = [
        frontmatter,
        "",
        f"# Wing: {wing}",
        "",
        "Back to [[INDEX|OMH Memory Wiki]].",
        "",
        "## Rooms",
        "",
    ]
    for room, records in sorted(rooms.items()):
        lines.append(f"- [[{wing}/{room}|{room}]] ({len(records)} record(s))")
    lines.append("")
    return "\n".join(lines)


def _render_room_markdown(
    wing: str,
    room: str,
    records: list[dict[str, Any]],
    *,
    exported_at: str,
    drawers_by_id: dict[str, dict[str, Any]],
    include_drawers: bool,
) -> str:
    frontmatter = _yaml_frontmatter(
        [
            ("source", "oh-my-hermes"),
            ("exported_at", exported_at),
            ("wing", wing),
            ("room", room),
            ("record_count", len(records)),
        ]
    )
    lines = [
        frontmatter,
        "",
        f"# {wing} / {room}",
        "",
        f"Navigation: [[INDEX|OMH Memory Wiki]] / [[{wing}/_overview|{wing}]]",
        "",
    ]
    for record in records:
        record_id = str(record.get("record_id", ""))
        record_type = str(record.get("record_type", "fact"))
        summary = str(record.get("summary", "")).strip()
        approved_at = str(record.get("approved_at", ""))
        scope = record.get("scope") if isinstance(record.get("scope"), dict) else {}
        scope_label = f"{scope.get('kind', '')}:{scope.get('ref', '')}"
        tags = [str(tag) for tag in record.get("tags", []) if isinstance(tag, str) and tag.strip()]
        subject = record_subject(record)

        lines.append(f"## `{record_id}` ({record_type})")
        lines.append("")
        lines.append(summary)
        lines.append("")
        meta_parts = [f"approved `{approved_at}`", f"scope `{scope_label}`"]
        if subject:
            meta_parts.append(f"subject `{subject}`")
        if tags:
            meta_parts.append("tags: " + ", ".join(f"`{tag}`" for tag in tags))
        lines.append("- " + " | ".join(meta_parts))
        if include_drawers and record_id in drawers_by_id:
            drawer = drawers_by_id[record_id]
            drawer_text = str(drawer.get("text", ""))
            drawer_sha = str(drawer.get("content_sha256", ""))[:16]
            drawer_label = " ".join(str(drawer.get("source_label", "") or "").split())
            fence = _safe_code_fence(drawer_text)
            heading = f"Verbatim evidence drawer (`{drawer_sha}`)"
            if drawer_label:
                safe_label = html.escape(drawer_label, quote=True)
                heading = f"Verbatim evidence drawer — {safe_label} (`{drawer_sha}`)"
            lines.append("")
            lines.append("<details>")
            lines.append(f"<summary>{heading}</summary>")
            lines.append("")
            lines.append(f"{fence}text")
            lines.append(drawer_text)
            lines.append(fence)
            lines.append("")
            lines.append("</details>")
        lines.append("")
    return "\n".join(lines)


def _safe_code_fence(text: str) -> str:
    """Return a backtick fence longer than any backtick run inside `text`."""
    longest = 0
    current = 0
    for char in text:
        if char == "`":
            current += 1
            if current > longest:
                longest = current
        else:
            current = 0
    return "`" * max(3, longest + 1)


def _validate_planned_paths(rendered_files: dict[str, str]) -> None:
    """Reject trailing dots, Windows reserved device stems, and case-insensitive collisions."""
    seen_folded: set[str] = set()
    for rel_path in sorted(rendered_files):
        folded = rel_path.casefold()
        if folded in seen_folded:
            raise ValueError(f"wiki export path collision on case-insensitive filesystems: {rel_path}")
        seen_folded.add(folded)
        parts = Path(rel_path).parts
        if not parts or any(part in {".", ".."} for part in parts):
            raise ValueError(f"unsafe wiki export relative path: {rel_path}")
        for idx, part in enumerate(parts):
            if part.endswith(".") or part.endswith(" "):
                raise ValueError(f"cross-platform unsafe trailing character in wiki path: {rel_path}")
            stem = part.split(".", 1)[0].casefold()
            if stem in WINDOWS_RESERVED_DEVICE_STEMS:
                raise ValueError(f"Windows reserved device name in wiki path: {rel_path}")
            # Reserve top-level INDEX.md exclusively for the MOC; no wing/room may collide with index.md.
            if idx > 0 and part.casefold() == "index.md":
                raise ValueError(f"wiki export path collides with reserved index.md: {rel_path}")


def _preflight_existing_targets(output_path: Path, rendered_files: dict[str, str]) -> None:
    """Refuse any pre-existing symlinked directory or file under `output_path`."""
    real_root = os.path.normcase(os.path.realpath(output_path))
    for rel_path in sorted(rendered_files):
        target = output_path / rel_path
        parent = target.parent
        if parent != output_path:
            _check_existing_component(parent, expect_dir=True, real_root=real_root)
        _check_existing_component(target, expect_dir=False, real_root=real_root)


def _check_existing_component(path: Path, *, expect_dir: bool, real_root: str) -> None:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    if _is_link_stat(info):
        raise OSError(errno.ELOOP, "wiki export refuses a symlink or junction target", str(path))
    if expect_dir and not stat.S_ISDIR(info.st_mode):
        raise OSError(errno.ENOTDIR, "wiki export expects a directory", str(path))
    if not expect_dir and not stat.S_ISREG(info.st_mode):
        raise OSError(errno.ELOOP, "wiki export refuses a non-regular file target", str(path))
    real_target = os.path.normcase(os.path.realpath(path))
    if real_target != real_root and not real_target.startswith(real_root.rstrip(os.sep) + os.sep):
        raise OSError(errno.EXDEV, "wiki export path escapes output_dir", str(path))


def _ensure_safe_dir(path: Path, *, real_root: str | None = None) -> None:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        path.mkdir(parents=True, exist_ok=True)
        info = os.lstat(path)
    if _is_link_stat(info):
        raise OSError(errno.ELOOP, "wiki export refuses a symlinked or junctioned directory", str(path))
    if not stat.S_ISDIR(info.st_mode):
        raise OSError(errno.ENOTDIR, "wiki export path is not a directory", str(path))
    if real_root is not None:
        real_dir = os.path.normcase(os.path.realpath(path))
        if real_dir != real_root and not real_dir.startswith(real_root.rstrip(os.sep) + os.sep):
            raise OSError(errno.EXDEV, "wiki export directory escapes output_dir", str(path))


def _write_wiki_tree(output_path: Path, rendered_files: dict[str, str]) -> None:
    _ensure_safe_dir(output_path)
    real_root = os.path.normcase(os.path.realpath(output_path))
    for rel_path, content in sorted(rendered_files.items()):
        target = output_path / rel_path
        if target.parent != output_path:
            _ensure_safe_dir(target.parent, real_root=real_root)
        _check_existing_component(target, expect_dir=False, real_root=real_root)
        _atomic_write_markdown(target, content, real_root=real_root)


def _atomic_write_markdown(target: Path, content: str, *, real_root: str) -> None:
    encoded = content.replace("\r\n", "\n").encode("utf-8")
    tmp = target.with_name(f".{target.name}.{os.getpid()}-{secrets.token_hex(8)}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    created = False
    try:
        descriptor = os.open(tmp, flags, 0o600)
        created = True
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(encoded)
        _check_existing_component(target, expect_dir=False, real_root=real_root)
        _with_windows_retry(lambda: os.replace(tmp, target))
    except OSError:
        if created:
            try:
                tmp_info = os.lstat(tmp)
                if not _is_link_stat(tmp_info):
                    tmp.unlink()
            except OSError:
                pass
        raise


__all__ = [
    "DEFAULT_WIKI_WING",
    "MEMORY_WIKI_EXPORT_SCHEMA_VERSION",
    "export_memory_wiki",
]
