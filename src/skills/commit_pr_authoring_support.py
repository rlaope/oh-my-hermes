"""Closed, inert support-template export for `commit-pr-authoring`'s offline merge-danger scanner."""
from __future__ import annotations

from .support_files import load_toolkit_support_templates

SKILL_NAME = "commit-pr-authoring"
TOOLKIT_DIR = "commit_pr_authoring_toolkit"
TOOLKIT_RESOURCES = (
    "README.md",
    "scripts/merge_danger_scan.py",
)


def commit_pr_authoring_support_templates():
    return load_toolkit_support_templates(
        SKILL_NAME, TOOLKIT_DIR, TOOLKIT_RESOURCES, label=SKILL_NAME, normalize_crlf=True
    )
