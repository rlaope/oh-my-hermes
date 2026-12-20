"""Closed, inert support-template export for `data-share-review`'s offline residual scanner."""
from __future__ import annotations

from .support_files import load_toolkit_support_templates

SKILL_NAME = "data-share-review"
TOOLKIT_DIR = "data_share_review_toolkit"
TOOLKIT_RESOURCES = (
    "README.md",
    "scripts/residual_scan.py",
)


def data_share_review_support_templates():
    return load_toolkit_support_templates(
        SKILL_NAME, TOOLKIT_DIR, TOOLKIT_RESOURCES, label=SKILL_NAME, normalize_crlf=True
    )
