from __future__ import annotations

import hashlib
from pathlib import Path


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def kept_text(key: str, whole: str, shown: str) -> dict[str, str]:
    """``shown`` under ``key``, and a digest of ``whole`` when it shows less: two texts that differ only in what is not shown are not one."""
    return {key: shown} if shown == whole else {key: shown, f"{key}_sha256": sha256_text(whole)}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
