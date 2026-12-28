"""Opt-in, profile-owned category overrides keyed by the exact Hermes working directory.

Dispatch never reads routing files from a checkout. The only project input is
the directory resolved by the Hermes host for this turn, never a model argument.
"""

from __future__ import annotations

from hashlib import sha256
import os
from pathlib import Path
import stat
from typing import Any

from . import hermes_delegation as delegation
from . import runtime_paths

SCHEMA = "omh_project_routes/v1"
MAX_BYTES = 2**20
MAX_PRESETS = 16


def project_path(store: Path, profile: Path, project: Path) -> Path:
    """Keep directory names private and isolate profiles sharing one OMH_HOME."""
    if not all(path.is_absolute() for path in (store, profile, project)):
        raise ValueError("Select an absolute project directory and profile.")
    folder = store / "routing" / "projects"
    for parent in (store, folder.parent, folder):
        if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
            raise ValueError("Check the project routing directory in your OMH profile.")
    homes = (profile.resolve(strict=True), project.resolve(strict=True))
    if not all(path.is_dir() for path in homes):
        raise ValueError("Select an existing project directory and profile.")
    key = sha256(b"\0".join(os.fsencode(os.path.normcase(path)) for path in homes)).hexdigest()
    return folder / (key + ".json")


def validate(document: Any) -> dict[str, tuple[tuple[str, str], ...]]:
    """Validate the entire document before exposing even one override."""
    if (not isinstance(document, dict) or set(document) != {"schema_version", "active", "presets"}
            or document["schema_version"] != SCHEMA or not isinstance(document["presets"], dict)):
        raise ValueError("Invalid project routing document.")
    active, presets = document["active"], document["presets"]
    if not isinstance(active, str) or (active and active not in presets):
        raise ValueError("Choose an existing project preset.")
    if len(presets) > MAX_PRESETS:
        raise ValueError(f"Keep at most {MAX_PRESETS} presets per project.")
    names: set[str] = set()
    selected = {}
    for name, categories in presets.items():
        if (not isinstance(name, str) or not 1 <= len(name) <= 48 or not name.isprintable()
                or name.strip() != name or name.casefold() in names):
            raise ValueError("Use a unique preset name of 1–48 printable characters.")
        names.add(name.casefold())
        parsed, status = delegation.parse_mixture_chain_overrides({
            "schema_version": delegation.MIXTURE_CHAIN_OVERRIDES_SCHEMA_VERSION, "categories": categories,
        })
        if status != "applied" or set(parsed) != set(categories):
            raise ValueError("Invalid category chain in project routing.")
        if name == active:
            selected = parsed
    return selected


def read(path: Path) -> dict[str, Any]:
    """The picker refuses to overwrite malformed data. Runtime can fall back."""
    try:
        if path.is_symlink():
            raise ValueError("Project routing cannot use a symbolic link.")
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        return {"schema_version": SCHEMA, "active": "", "presets": {}}
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES:
            raise ValueError("Check the project routing file in your OMH profile.")
        raw = file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("The project routing file exceeds 1 MiB.")
    try:
        data = delegation._strict_json_loads(raw.decode("utf-8"))
        validate(data)
    except (ValueError, RecursionError):
        raise ValueError("Repair the project routing file in your OMH profile, then refresh.") from None
    assert isinstance(data, dict)
    return data


def current_overrides(store: Path, profile: Path) -> dict[str, tuple[tuple[str, str], ...]]:
    """Absent, ambiguous or unreadable project context always inherits the profile."""
    try:
        if (store / "routing" / "projects").is_dir():
            cwd = runtime_paths.runtime_cwd()
            if cwd:
                return validate(read(project_path(store, profile, Path(cwd))))
    except (OSError, RuntimeError, ValueError):
        pass
    return {}
