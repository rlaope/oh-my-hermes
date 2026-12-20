"""Closed, inert support-template export for `inference-serving`'s offline VRAM/KV-cache calculator."""
from __future__ import annotations

from .support_files import load_toolkit_support_templates

SKILL_NAME = "inference-serving"
TOOLKIT_DIR = "inference_serving_toolkit"
TOOLKIT_RESOURCES = (
    "README.md",
    "scripts/vram_kv_calc.py",
)


def inference_serving_support_templates():
    return load_toolkit_support_templates(
        SKILL_NAME, TOOLKIT_DIR, TOOLKIT_RESOURCES, label=SKILL_NAME, normalize_crlf=True
    )
