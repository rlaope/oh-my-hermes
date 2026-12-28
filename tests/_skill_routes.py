"""Exercise skill routing through the Discord wrapper, one subtest per message."""

from __future__ import annotations

from collections.abc import Iterable
from unittest import TestCase

from omh.routing.localization import normalized_phrase
from omh.routing.policy import everyday_sense_phrase_unanchored
from omh.wrapper.contract import build_chat_interaction_payload


def discord_route(message: str) -> dict[str, object]:
    return build_chat_interaction_payload(message, source="discord")["route"]


def assert_dispatch(case: TestCase, skill: str, messages: Iterable[str]) -> None:
    for message in messages:
        with case.subTest(message=message):
            route = discord_route(message)
            case.assertEqual(route["action"], "dispatch")
            case.assertEqual(route["selected_skill"], skill)


def assert_no_dispatch_or_candidate(case: TestCase, skill: str, messages: Iterable[str]) -> None:
    for message in messages:
        with case.subTest(message=message):
            route = discord_route(message)
            case.assertNotEqual(route["action"], "dispatch")
            case.assertNotEqual(route.get("candidate_skill"), skill)


def assert_dispatch_owners(case: TestCase, owners: Iterable[tuple[str, str]]) -> None:
    for message, owner in owners:
        with case.subTest(message=message):
            route = discord_route(message)
            case.assertEqual(route["action"], "dispatch")
            case.assertEqual(route["selected_skill"], owner)


def assert_selected_owners(case: TestCase, owners: Iterable[tuple[str, str]]) -> None:
    for message, owner in owners:
        with case.subTest(message=message):
            case.assertEqual(discord_route(message)["selected_skill"], owner)


def assert_withdrawals(case: TestCase, skill: str, cases: Iterable[tuple[str, bool]]) -> None:
    for message, withdrawn in cases:
        with case.subTest(message=message):
            case.assertIs(everyday_sense_phrase_unanchored(skill, normalized_phrase(message)), withdrawn)
