from __future__ import annotations

import hashlib
from pathlib import Path


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def kept_text(key: str, whole: str, shown: str) -> dict[str, str]:
    """``shown`` under ``key``, and a digest of the text as it was given: two that differ only in what is not shown
    are not one. A record without the digest is of an older OMH, and nobody knows what was given there."""
    return {key: shown, f"{key}_sha256": sha256_text(whole)}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
