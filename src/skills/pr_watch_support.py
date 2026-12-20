"""Closed, inert support-template export for the PR watch monitor, event guard and landed-claim read-back.

The scripts are companion data under `github-event-ops`' `toolkit/`:
install and update only materialize their bytes, and the PR-watch recipe copies
them into `<profile>/scripts/` for a Hermes cron monitor job and a webhook
route filter to run. OMH never imports or runs them.
"""
from __future__ import annotations

from .support_files import load_toolkit_support_templates

SKILL_NAME = "github-event-ops"
TOOLKIT_DIR = "pr_watch_toolkit"
TOOLKIT_RESOURCES = (
    "README.md",
    "scripts/pr_watch.py",
    "scripts/pr_event_guard.py",
    "scripts/verify_landed.py",
    "examples/pr-watch.json",
    "examples/pr-event-guard.json",
)


def pr_watch_support_templates():
    return load_toolkit_support_templates(SKILL_NAME, TOOLKIT_DIR, TOOLKIT_RESOURCES, label="pr watch")
