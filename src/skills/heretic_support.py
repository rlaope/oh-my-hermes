"""Closed, inert support-template export for `heretic`'s offline scoring toolkit."""
from __future__ import annotations

from .support_files import load_toolkit_support_templates

SKILL_NAME = "heretic"
TOOLKIT_DIR = "heretic_toolkit"
TOOLKIT_RESOURCES = (
    "README.md",
    "scripts/ablation_config.py",
    "scripts/marker_rate.py",
    "scripts/pareto_pick.py",
)


def heretic_support_templates():
    return load_toolkit_support_templates(
        SKILL_NAME, TOOLKIT_DIR, TOOLKIT_RESOURCES, label=SKILL_NAME, normalize_crlf=True
    )
