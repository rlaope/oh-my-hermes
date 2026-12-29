"""Check related expectations in order with unittest's individual comparisons."""

from __future__ import annotations

from collections.abc import Callable, Container, Mapping, Sequence
from typing import Any
from unittest import TestCase


def assert_fields(
    case: TestCase, record: Mapping[str, Any] | Sequence[Any], /, *path: str | int, **expected: object,
) -> None:
    """Check selected keys. A missing key is different from a value of None."""
    for key, value in expected.items():
        # Keep a separate lookup per assertion, including for stateful mappings.
        target: Any = record
        for component in path:
            target = target[component]
        try:
            case.assertEqual(target[key], value)
        except case.failureException as error:
            error.add_note(f"Field {key!r}")
            raise


TRUTHY = object()
FALSY = object()
IS_NONE = object()
IS_NOT_NONE = object()


def assert_field_checks(
    case: TestCase, record: Mapping[str, Any] | Sequence[Any], /, *path: str | int, **checks: object,
) -> None:
    """Compare literal fields and apply explicit truth or identity checks in order."""
    for key, check in checks.items():
        target: Any = _lookup(record, path)
        try:
            if check is TRUTHY:
                case.assertTrue(target[key])
            elif check is FALSY:
                case.assertFalse(target[key])
            elif check is IS_NONE:
                case.assertIsNone(target[key])
            elif check is IS_NOT_NONE:
                case.assertIsNotNone(target[key])
            else:
                case.assertEqual(target[key], check)
        except case.failureException as error:
            error.add_note(f"Field {key!r}")
            raise


def assert_attributes(case: TestCase, record: object, /, **expected: object) -> None:
    """Read and compare each attribute independently, in the specified order."""
    for name, value in expected.items():
        try:
            case.assertEqual(getattr(record, name), value)
        except case.failureException as error:
            error.add_note(f"Attribute {name!r}")
            raise


def assert_each_field(
    check: Callable[[Any], None], record: Any, *keys: str, path: tuple[str, ...] = (),
) -> None:
    """Apply the same unary assertion to each field, repeating nested lookups in order."""
    for key in keys:
        target = record
        for component in path:
            target = target[component]
        try:
            check(target[key])
        except AssertionError as error:
            error.add_note(f"Field {key!r}")
            raise


def assert_contains(case: TestCase, collection: Container[Any], *items: object) -> None:
    for item in items:
        case.assertIn(item, collection)


def assert_excludes(case: TestCase, collection: Container[Any], *items: object) -> None:
    for item in items:
        case.assertNotIn(item, collection)


def _lookup(record: Any, path: tuple[str | int, ...]) -> Container[Any]:
    # Each comparison observes a fresh lookup, even on stateful mappings.
    for key in path:
        record = record[key]
    return record


def assert_contains_at(case: TestCase, record: Any, path: tuple[str | int, ...], *items: object) -> None:
    for item in items:
        case.assertIn(item, _lookup(record, path))


def assert_excludes_at(case: TestCase, record: Any, path: tuple[str | int, ...], *items: object) -> None:
    for item in items:
        case.assertNotIn(item, _lookup(record, path))
