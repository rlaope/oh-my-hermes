"""Isolated subprocess environment for Kanban tests against a prebuilt Hermes checkout."""
from __future__ import annotations

import os
from pathlib import Path


def candidate_env(repo: Path, home: Path, kanban_home: Path | None = None) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("HERMES_", "OMH_"))
        and key not in {"PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV"}
    }
    env.update(
        HOME=str(home),
        HERMES_HOME=str(home),
        HERMES_KANBAN_HOME=str(kanban_home or home),
        PYTHONPATH=str(repo),
        # The candidate already has a venv. Every fresh HERMES_HOME otherwise
        # starts detached default-plugin provisioning and builds its own tool store.
        HERMES_DISABLE_LAZY_INSTALLS="1",
    )
    return env
