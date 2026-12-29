"""Check routing decisions in the order exposed by each test contract."""

from __future__ import annotations

from unittest import TestCase


def assert_dispatch_target(case: TestCase, decision: dict, skill: str, harness: str) -> None:
    case.assertEqual(decision["action"], "dispatch")
    case.assertEqual(decision["selected_skill"], skill)
    case.assertEqual(decision["selected_harness"], harness)


def assert_primary_hint(case: TestCase, hint: dict, workflow: str, action: str) -> None:
    case.assertEqual(hint["status"], "hinted")
    case.assertEqual(hint["primary_workflow"], workflow)
    case.assertEqual(hint["primary_next_action"], action)


def assert_route_action(case: TestCase, payload: dict, skill: str, action: str) -> None:
    case.assertEqual(payload["route"]["selected_skill"], skill)
    case.assertEqual(payload["next_action"], action)


def assert_effort_change(case: TestCase, route: dict, effort: str, kind: str) -> None:
    case.assertEqual(route["selected_reasoning_effort"], effort)
    case.assertEqual(route["effort_change"]["kind"], kind)
