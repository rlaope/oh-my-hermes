"""Write JSON fixtures and compare complete file trees by their bytes."""

import json
from pathlib import Path


def write_json_fixture(path: Path, value: object) -> None:
    path.write_text(json.dumps(value), encoding="utf-8")


def write_sorted_json_fixture(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def canonical_json_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def tree_bytes(root: Path, *, ordered: bool = False, skip_links: bool = False) -> dict[str, bytes]:
    """Snapshot every file by its relative POSIX name in the requested traversal order."""
    paths = root.rglob("*")
    prefix = len(root.parts)
    return {
        "/".join(path.parts[prefix:]): path.read_bytes()
        for path in (sorted(paths) if ordered else paths)
        if path.is_file() and not (skip_links and path.is_symlink())
    }
