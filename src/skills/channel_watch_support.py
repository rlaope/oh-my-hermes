"""Closed, inert support-template export for the channel watch collector.

The collector is companion data under `automation-blueprint`'s `toolkit/`:
install and update only materialize its bytes, and the channel-watch recipe
copies the script into `<profile>/scripts/` for a Hermes cron job to run.
OMH never imports or runs it.
"""
from __future__ import annotations

from .support_files import load_toolkit_support_templates

SKILL_NAME = "automation-blueprint"
TOOLKIT_DIR = "channel_watch_toolkit"
TOOLKIT_RESOURCES = ("README.md", "scripts/channel_watch.py", "examples/watch.json")


def channel_watch_support_templates():
    return load_toolkit_support_templates(SKILL_NAME, TOOLKIT_DIR, TOOLKIT_RESOURCES, label="channel watch")
