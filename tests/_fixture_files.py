"""Write JSON fixtures using the exact encodings the readers under test consume."""

import json
from pathlib import Path


def write_json_fixture(path: Path, value: object) -> None:
    path.write_text(json.dumps(value), encoding="utf-8")


def write_sorted_json_fixture(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
