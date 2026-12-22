"""Immediate post-edit syntax micro-loop for ``write_file`` and ``patch`` results.

Local/smaller LLMs often introduce a syntax or indentation error on their first
edit and then spiral through several follow-up calls before ``pre_verify`` runs
at turn stop. This ``transform_tool_result`` pass runs stdlib-only parsers
(``ast.parse`` for Python, ``json.loads`` for JSON, ``tomllib.loads`` for TOML)
immediately after ``write_file`` / ``patch`` succeeds on a workspace-confined
regular file, adding a concise ``omh_syntax_error`` note ONLY when an edited
file fails to parse (0 bytes when valid).

Security & boundary guarantees:
- Active on local profiles (``is_local_profile_active``) or when explicitly
  enabled via ``OMH_SYNTAX_CHECK=1``; cloud sessions stay untouched by default.
- Strictly confined to the resolved workspace root: rejects ``..`` escapes,
  rejects symlinks on any path component from root to leaf, and opens files
  with ``O_NOFOLLOW`` + ``fstat`` ``S_ISREG`` + size ceiling before reading.
- Never echoes raw source lines (``exc.text``) into tool results, and skips
  JSONC files (``tsconfig*.json``, ``jsconfig*.json``, ``.vscode/``,
  ``.devcontainer/``).
"""

from __future__ import annotations

import ast
import json
import os
import re
import stat
import tomllib
import warnings
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from . import runtime_paths
from .local_runtime import is_local_profile_active

SYNTAX_CHECK_TOOLS: Final[frozenset[str]] = frozenset({"write_file", "patch"})
SYNTAX_CHECK_KEY: Final = "omh_syntax_error"
SYNTAX_CHECK_ENV: Final = "OMH_SYNTAX_CHECK"
_TRUTHY: Final[frozenset[str]] = frozenset({"1", "true", "on", "yes"})
_FALSY: Final[frozenset[str]] = frozenset({"0", "false", "off", "no"})
_MAX_FILE_BYTES: Final = 512 * 1024
_MAX_FILES_PER_CALL: Final = 8
_V4A_FILE_RE: Final = re.compile(r"^\*\*\*\s*(?:Update|Add)\s+File:\s*(.+)$", re.MULTILINE)
_CHECKED_SUFFIXES: Final[frozenset[str]] = frozenset({".py", ".pyi", ".json", ".toml"})
_JSONC_DIRS: Final[frozenset[str]] = frozenset({".vscode", ".devcontainer"})


def _syntax_check_enabled(*, hermes_home: str = "") -> bool:
    raw = str(os.environ.get(SYNTAX_CHECK_ENV, "") or "").strip().casefold()
    if raw in _FALSY:
        return False
    if raw in _TRUTHY:
        return True
    return is_local_profile_active(hermes_home or None)


def _is_jsonc_path(raw_path: str) -> bool:
    p = Path(raw_path)
    name = p.name.casefold()
    if name == "devcontainer.json" or name.startswith(("tsconfig", "jsconfig")) and name.endswith(".json"):
        return True
    return any(part.casefold() in _JSONC_DIRS for part in p.parts)


def _is_v4a_patch(args: Mapping[str, Any]) -> bool:
    """Match Hermes ``patch_shape``: V4A when ``patch`` is non-blank and replace fields do not tie-break to replace."""
    body = args.get("patch")
    if not (isinstance(body, str) and bool(body) and not body.isspace()):
        return False
    if bool(args.get("path")) or bool(args.get("old_string")):
        return args.get("mode") == "patch"
    return True


def _extract_candidate_paths(tool_name: str, args: object) -> list[str]:
    if not isinstance(args, dict):
        return []
    paths: list[str] = []
    if tool_name == "patch" and _is_v4a_patch(args):
        body = args.get("patch")
        if isinstance(body, str):
            paths.extend(m.group(1).strip() for m in _V4A_FILE_RE.finditer(body))
    else:
        raw_path = args.get("path")
        if isinstance(raw_path, str) and raw_path.strip():
            paths.append(raw_path.strip())
    deduped: list[str] = []
    seen: set[str] = set()
    for p in paths:
        if p in seen:
            continue
        seen.add(p)
        suffix = Path(p).suffix.casefold()
        if suffix in _CHECKED_SUFFIXES and not (suffix == ".json" and _is_jsonc_path(p)):
            deduped.append(p)
        if len(deduped) >= _MAX_FILES_PER_CALL:
            break
    return deduped


def _resolve_workspace_root(workspace_root: str = "") -> Path | None:
    if workspace_root:
        candidate = Path(workspace_root)
    else:
        cwd_fn = getattr(runtime_paths, "runtime_cwd", None)
        if callable(cwd_fn):
            try:
                candidate = Path(cwd_fn())
            except (OSError, ValueError, runtime_paths.RuntimeBindingError):
                candidate = None
        else:
            candidate = None
        if candidate is None:
            env_cwd = os.environ.get("TERMINAL_CWD", "").strip()
            candidate = Path(env_cwd) if env_cwd else None
    if candidate is None:
        return None
    try:
        resolved = candidate.resolve(strict=True)
    except OSError:
        return None
    return resolved if resolved.is_dir() else None


def _resolve_confined_file(raw_path: str, *, workspace_root: Path) -> Path | None:
    """Resolve ``raw_path`` strictly inside ``workspace_root``, rejecting escapes and any symlink component."""
    if not raw_path or "\0" in raw_path:
        return None
    raw = Path(raw_path)
    if raw.is_absolute():
        try:
            rel = raw.relative_to(workspace_root)
        except ValueError:
            try:
                rel = raw.resolve(strict=False).relative_to(workspace_root)
            except (OSError, ValueError):
                return None
    else:
        if ".." in raw.parts:
            return None
        rel = raw

    current = workspace_root
    for part in rel.parts:
        if part in {"", "."}:
            continue
        if part == "..":
            return None
        current = current / part
        try:
            if current.is_symlink():
                return None
        except OSError:
            return None

    try:
        resolved = current.resolve(strict=True)
    except OSError:
        return None
    if not resolved.is_relative_to(workspace_root):
        return None
    return resolved


def _read_regular_file_bounded(path: Path) -> str | None:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_FILE_BYTES:
            return None
        with os.fdopen(fd, "rb", closefd=False) as handle:
            data = handle.read(_MAX_FILE_BYTES + 1)
    except OSError:
        return None
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
    if len(data) > _MAX_FILE_BYTES:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def check_file_syntax(path: Path, display_name: str = "") -> str | None:
    """Return a concise 1-line syntax diagnostic if ``path`` fails to parse, else ``None``."""
    label = display_name or path.name
    suffix = path.suffix.casefold()
    if suffix not in _CHECKED_SUFFIXES:
        return None
    source = _read_regular_file_bounded(path)
    if source is None:
        return None
    if suffix in {".py", ".pyi"}:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                ast.parse(source, filename=label)
        except SyntaxError as exc:
            lineno = exc.lineno or 0
            col = exc.offset or 0
            loc = f"{label}:{lineno}:{col}" if lineno else label
            return f"Python SyntaxError at {loc}: {exc.msg}"
        return None
    if suffix == ".json":
        try:
            json.loads(source)
        except json.JSONDecodeError as exc:
            return f"JSONDecodeError at {label}:{exc.lineno}:{exc.colno}: {exc.msg}"
        except (RecursionError, ValueError):
            return f"JSON parser limit reached in {label}"
        return None
    if suffix == ".toml":
        try:
            tomllib.loads(source)
        except tomllib.TOMLDecodeError as exc:
            return f"TOMLDecodeError in {label}: {exc}"
        return None
    return None


def annotate_edit_syntax_error(
    *,
    tool_name: object,
    args: object,
    result: object,
    status: object = "",
    workspace_root: str = "",
    hermes_home: str = "",
) -> str | None:
    """``transform_tool_result`` pass: attach immediate syntax diagnostic if a written file fails to parse."""
    name = str(tool_name or "")
    if name not in SYNTAX_CHECK_TOOLS or not isinstance(result, str) or not result:
        return None
    if not _syntax_check_enabled(hermes_home=hermes_home):
        return None
    if str(status or "").strip().casefold() in {"blocked", "error", "failed"}:
        return None
    candidates = _extract_candidate_paths(name, args)
    if not candidates:
        return None
    try:
        parsed: Any = json.loads(result)
    except (ValueError, TypeError, RecursionError):
        parsed = None
    if isinstance(parsed, dict):
        if (
            SYNTAX_CHECK_KEY in parsed
            or parsed.get("error")
            or parsed.get("success") is False
            or str(parsed.get("status") or "").strip().casefold() in {"blocked", "error", "failed"}
        ):
            return None
    root = _resolve_workspace_root(workspace_root)
    if root is None:
        return None
    diagnostics: list[str] = []
    for raw in candidates:
        resolved = _resolve_confined_file(raw, workspace_root=root)
        if resolved is None:
            continue
        diag = check_file_syntax(resolved, display_name=raw)
        if diag:
            diagnostics.append(diag)
    if not diagnostics:
        return None
    note = (
        "Syntax error detected immediately after edit (fix before continuing): "
        + "; ".join(diagnostics)
    )
    if isinstance(parsed, dict):
        updated = {**parsed, SYNTAX_CHECK_KEY: note}
        return json.dumps(updated, ensure_ascii=False)
    return f"{result}\n\n[OMH syntax check] {note}"
