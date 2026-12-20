"""Closed, inert support-template export for the monitor-recipe scripts.

The three scripts are companion data under `automation-blueprint`'s
`toolkit/monitors/`: install and update only materialize their bytes, and the
monitor recipes (`monitor_recipes.py`) copy one into `<profile>/scripts/` for a
Hermes cron monitor job to run. OMH never imports or runs them.
"""
from __future__ import annotations

from .support_files import load_toolkit_support_templates

SKILL_NAME = "automation-blueprint"
TOOLKIT_DIR = "monitor_watch_toolkit"
TOOLKIT_RESOURCES = (
    "README.md",
    "scripts/api_watch.py",
    "scripts/google_watch.py",
    "scripts/vault_watch.py",
    "examples/calendar-starting-soon.json",
    "examples/gmail-new-mail.json",
    "examples/jira-assigned.json",
    "examples/linear-assigned.json",
    "examples/notion-changed.json",
    "examples/obsidian-folder-changed.json",
    "examples/sentry-new-issue.json",
)


def monitor_watch_support_templates():
    return load_toolkit_support_templates(
        SKILL_NAME, TOOLKIT_DIR, TOOLKIT_RESOURCES, label="monitor watch", prefix="toolkit/monitors/"
    )
