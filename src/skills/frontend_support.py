"""Closed, inert support-template export for the frontend page-check toolkit."""
from __future__ import annotations

from .support_files import build_original_toolkit_provenance, load_toolkit_support_templates

SKILL_NAME = "frontend"
TOOLKIT_DIR = "frontend_toolkit"
TOOLKIT_RESOURCES = (
    "README.md", "LICENSE.upstream", "scripts/phone_check.py", "scripts/page_common.py",
    "scripts/page_check.py", "scripts/page_compare.py", "scripts/page_extract.py",
    "examples/phone-clean.html", "examples/phone-overflow.html", "examples/page-clean.html",
    "examples/page-defects.html", "examples/replay-map.json", "upstream-manifest.json",
)
PROVENANCE_SCHEMA = "omh_frontend_toolkit_provenance/v1"


def frontend_toolkit_provenance_manifest():
    return build_original_toolkit_provenance(TOOLKIT_DIR, TOOLKIT_RESOURCES, schema=PROVENANCE_SCHEMA)


def frontend_toolkit_support_templates():
    return load_toolkit_support_templates(
        SKILL_NAME,
        TOOLKIT_DIR,
        TOOLKIT_RESOURCES,
        label="frontend",
        provenance_schema=PROVENANCE_SCHEMA,
        provenance_label="frontend toolkit",
    )
