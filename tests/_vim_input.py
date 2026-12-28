"""Drive each Vim key through its original composer or app input path."""

from __future__ import annotations

from unittest import TestCase

from test_tui_modes import type_text
from omh.tui.app import App
from omh.tui.composer import Composer
from omh.tui.keys import CHAR, ESCAPE, Key

ESC = Key(ESCAPE)


def send_keys(composer: Composer, typed: str) -> None:
    for ch in typed:
        composer.handle(Key(CHAR, ch))


def make_vim_composer(text: str = "", caret: int | None = None, *, command: str = "") -> Composer:
    """An empty text-object fixture starts in INSERT, ready for chips or images."""
    c = Composer(vim=True)
    if text:
        c.replace(0, 0, text)
        c.handle(ESC)
    if caret is not None:
        c.caret = caret
    if command:
        send_keys(c, command)
    return c


def state(composer: Composer) -> tuple[str, int, str]:
    return composer.text, composer.caret, composer.vim_label


def assert_move(case: TestCase, composer: Composer, command: str, expected: int) -> None:
    send_keys(composer, command)
    case.assertEqual(composer.caret, expected)


def assert_text_after(case: TestCase, composer: Composer, command: str, expected: str) -> None:
    send_keys(composer, command)
    case.assertEqual(composer.text, expected)


def assert_state_after(case: TestCase, composer: Composer, command: str, expected: tuple[str, int, str]) -> None:
    send_keys(composer, command)
    case.assertEqual(state(composer), expected)


def type_and_escape(app: App, text: str, *, then: str = "") -> None:
    type_text(app, text)
    app._on_input(ESC)
    if then:
        type_text(app, then)


def assert_object_span(
    case: TestCase, composer: Composer, command: str, after: str, caret: int, captured: str,
) -> None:
    send_keys(composer, command)
    case.assertEqual(composer.text, after)
    case.assertEqual(composer.caret, caret)
    case.assertEqual(composer._register.text, captured)


def assert_object_edit(
    case: TestCase, text: str, caret: int, command: str, after: str, captured: str, *, escape: bool = False,
) -> None:
    c = make_vim_composer(text, caret=caret, command=command)
    if escape:
        c.handle(ESC)
    case.assertEqual(c.text, after)
    case.assertEqual(c._register.text, captured)
