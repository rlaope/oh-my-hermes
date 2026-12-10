"""Isolated environment helpers for Kanban tests against stock Hermes CLI."""
from __future__ import annotations

import os
from pathlib import Path
import shutil


def stock_hermes_bin() -> str | None:
    """Return path to the installed stock `hermes` binary on PATH, if present."""
    return shutil.which("hermes")


def isolated_stock_command() -> tuple[tuple[str, ...], dict[str, str]] | None:
    """Bind a prebuilt stock checkout without inheriting a live Hermes home."""
    configured = os.environ.get("OMH_TEST_HERMES_STOCK_REPO")
    candidates = [Path(configured).expanduser()] if configured else []
    if not configured and (binary := stock_hermes_bin()):
        candidates.extend(Path(binary).resolve().parents)
    runtime = os.environ.get("OMH_TEST_HERMES_STOCK_PYTHON")
    for repo in candidates:
        repo = repo.resolve()
        if not (repo / "hermes_cli" / "main.py").is_file():
            continue
        interpreters = (Path(runtime).expanduser().absolute(),) if runtime else (
            repo / ".venv" / "bin" / "python", repo / ".venv" / "Scripts" / "python.exe",
        )
        for venv_python in interpreters:
            if venv_python.is_file():
                return (str(venv_python), "-P", "-m", "hermes_cli.main"), {"PYTHONPATH": str(repo)}
    return None


def isolated_stock_env(home: Path | str, overrides: dict[str, str]) -> dict[str, str]:
    """Pin subprocess state, config and plugin discovery to a test fixture."""
    directory = str(Path(home).expanduser().resolve())
    env = {
        key: value for key, value in os.environ.items()
        if not key.startswith(("HERMES_", "OMH_"))
        and key not in {"PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV"}
    }
    env.update(HOME=directory, USERPROFILE=directory, HERMES_HOME=directory,
               HERMES_KANBAN_HOME=directory, HERMES_DISABLE_LAZY_INSTALLS="1")
    env.update(overrides)
    return env
