"""The MEDIA line a turn from the omher app gets, and nothing for any other turn (`omher_surface`)."""

from __future__ import annotations

import unittest
from types import ModuleType
from unittest import mock

from _module_patch import patch_modules
from omh.plugin_bundle.omh import omher_surface
from omh.plugin_bundle.omh.hooks import llm_hooks

OMHER = {"name": "omher", "version": "1.2.9"}


def hermes_client(client=None, *, has_turn_client=True, raises=None):
    """A stand-in for Hermes' `hermes_cli.plugin_session` whose `turn_client()` answers *client*."""
    session = ModuleType("hermes_cli.plugin_session")
    if has_turn_client:
        def turn_client():
            if raises is not None:
                raise raises
            return client
        session.turn_client = turn_client
    package = ModuleType("hermes_cli")
    package.plugin_session = session
    return patch_modules({"hermes_cli": package, "hermes_cli.plugin_session": session})


class OmherSurfaceTests(unittest.TestCase):
    def test_an_omher_turn_gets_the_media_line(self) -> None:
        with hermes_client(OMHER):
            self.assertEqual(omher_surface.media_instruction(), omher_surface.MEDIA_LINE)
        self.assertIn("MEDIA:/absolute/path on its own line", omher_surface.MEDIA_LINE)
        self.assertIn("absolute", omher_surface.MEDIA_LINE)

    def test_cli_tui_desktop_and_messaging_turns_get_nothing(self) -> None:
        # None: the classic CLI, the Ink TUI and a messaging turn announce no client
        for client in (None, {"name": "hermes-desktop", "kind": "desktop"}, {"name": "hermes-tui", "kind": "tui"},
                       {"name": "omher-x"}, "omher"):
            with self.subTest(client=client), hermes_client(client):
                self.assertEqual(omher_surface.media_instruction(), "")

    def test_a_delegated_child_or_fork_gets_nothing(self) -> None:
        with hermes_client(OMHER):
            self.assertEqual(omher_surface.media_instruction(parent_session_id="parent"), "")

    def test_a_hermes_without_turn_client_or_one_that_fails_gets_nothing(self) -> None:
        with hermes_client(has_turn_client=False):
            self.assertEqual(omher_surface.media_instruction(), "")
        with hermes_client(raises=RuntimeError("no gateway")):
            self.assertEqual(omher_surface.media_instruction(), "")
        with patch_modules({"hermes_cli": None, "hermes_cli.plugin_session": None}):
            self.assertEqual(omher_surface.media_instruction(), "")

    def test_pre_llm_call_puts_the_line_inside_the_omh_fence_for_an_omher_turn_only(self) -> None:
        fenced = llm_hooks.fence_omh_context(["role"])
        with mock.patch.object(llm_hooks, "_turn_context", return_value={"context": fenced}), \
                mock.patch.object(llm_hooks, "_next_prompt_instruction", return_value=""):
            with hermes_client(OMHER):
                payload = llm_hooks.pre_llm_call(session_id="s", turn_id="t1", platform="cli")
                child = llm_hooks.pre_llm_call(session_id="c", turn_id="t2", platform="cli", parent_session_id="s")
            with hermes_client(None):
                plain = llm_hooks.pre_llm_call(session_id="s", turn_id="t3", platform="cli")
        self.assertIn(omher_surface.MEDIA_LINE, payload["context"])
        self.assertTrue(payload["context"].endswith(llm_hooks.OMH_CONTEXT_FENCE_CLOSE))
        self.assertEqual(payload["context"].count(llm_hooks.OMH_CONTEXT_FENCE_CLOSE), 1)
        self.assertNotIn(omher_surface.MEDIA_LINE, child["context"])
        self.assertEqual(plain, {"context": fenced})


if __name__ == "__main__":
    unittest.main()
