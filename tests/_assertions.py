"""Check related expectations in order with unittest's individual comparisons."""

from __future__ import annotations

from collections.abc import Container, Mapping
from typing import Any
from unittest import TestCase


def assert_fields(case: TestCase, record: Mapping[str, Any], /, **expected: object) -> None:
    """Check selected keys. A missing key is different from a value of None."""
    for key, value in expected.items():
        try:
            case.assertEqual(record[key], value)
        except case.failureException as error:
            error.add_note(f"Field {key!r}")
            raise


def assert_contains(case: TestCase, collection: Container[Any], *items: object) -> None:
    for item in items:
        case.assertIn(item, collection)


def assert_excludes(case: TestCase, collection: Container[Any], *items: object) -> None:
    for item in items:
        case.assertNotIn(item, collection)
