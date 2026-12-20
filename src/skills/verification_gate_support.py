"""Ship the regression witness as inert verification-gate companion data."""

from .support_files import load_toolkit_support_templates

SKILL_NAME = "verification-gate"
TOOLKIT_DIR = "verification_gate_toolkit"
TOOLKIT_RESOURCES = ("README.md", "scripts/witness.py")


def verification_gate_support_templates():
    return load_toolkit_support_templates(SKILL_NAME, TOOLKIT_DIR, TOOLKIT_RESOURCES, label="verification gate")
