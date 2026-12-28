"""A suggested next turn is ephemeral. It is never a second prompt or tool call."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_bridge import Connection, Event, Peer, protocol
import prompt_hints


class PromptHintsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.peer = Peer()
        self.events = []
        env = {"HOME": str(self.home), "HERMES_HOME": str(self.home), "OMH_HOME": str(self.home / "omh")}
        self.conn = Connection(self.peer, env, {}, lambda name, payload: self.events.append((name, payload)))
        self.addCleanup(self.conn.close)
        self.sid = self.open()
        self.choice = self.home / "omh/tui/theme.json"
        self.choice.parent.mkdir(parents=True, exist_ok=True)

    def open(self):
        return self.conn.handle("session.create", {"project": "folder", "cwd": str(self.home)})["session_id"]

    def set_mode(self, mode):
        self.choice.write_text(json.dumps({"schema_version": "omh_tui_theme/v1", "suggest": mode}))

    def emit(self, name, sid=None, **payload):
        self.peer.inbound = [Event(name, sid or self.sid, payload)]
        self.conn.poll()

    def test_suggestion_source_requires_confirmed_current_choice_and_preserves_theme(self):
        self.assertEqual(self.conn.handle("suggestions.get", {}), {"mode": "default"})
        self.set_mode("off")
        before = self.choice.read_bytes()
        valid = {"mode": "hermes", "previous": "off", "confirmed": True}
        for patch in ({"mode": "bad"}, {"confirmed": 1}, {"previous": "state"}, {"home": "/other"}):
            with self.assertRaises(ValueError):
                self.conn.handle("suggestions.set", {**valid, **patch})
            self.assertEqual(self.choice.read_bytes(), before)
        record = json.loads(before)
        record["theme"] = "classic"
        self.choice.write_text(json.dumps(record))
        self.assertEqual(self.conn.handle("suggestions.set", valid), {"mode": "hermes"})
        self.assertEqual(json.loads(self.choice.read_text())["theme"], "classic")
        self.assertEqual(self.conn.handle("suggestions.get", {}), {"mode": "hermes"})

    def test_every_split_hides_the_marker_and_tab_text_even_if_final_is_null(self):
        self.set_mode("hermes")
        reply = "결과 ✅\n\n```omh-next\n한글도 확인해 주세요\n```"
        initial = list(self.peer.calls)
        for at in range(1, len(reply)):
            with self.subTest(split=at):
                self.events.clear()
                self.emit("message.start")
                self.emit("message.delta", text=reply[:at])
                self.emit("message.delta", text=reply[at:])
                self.emit("message.complete", text=None, status="complete")
                shown = "".join(p["text"] for event, p in self.events if event == "message.delta")
                self.assertEqual(shown.strip(), "결과 ✅")
                final = self.events[-1][1]
                self.assertEqual(final.get("next_prompt"), "한글도 확인해 주세요")
                self.assertNotIn("omh-next", str(final.get("text")))
        self.assertEqual(self.peer.calls, initial)

    def test_interleaved_chats_final_rewrite_and_null_completion(self):
        self.set_mode("hermes")
        other = self.open()
        self.emit("message.delta", text="Done.\n```omh-next\nA\n```")
        self.emit("message.delta", sid=other, text="Other.\n```omh-next\nB\n```")
        self.emit("message.complete", sid=other, text=None)
        self.assertEqual(self.events[-1][1]["next_prompt"], "B")
        self.emit("message.complete", text="Rewritten.")
        self.assertNotIn("next_prompt", self.events[-1][1])
        self.assertFalse(self.conn.hints.streams)

    def test_mode_changes_are_live_explicit_off_disables_even_local_hints(self):
        for mode in (None, "hermes", "state", "off"):
            with self.subTest(mode=mode), patch.dict("os.environ", {"OMH_SUGGEST": "hermes"}):
                if mode:
                    self.set_mode(mode)
                self.emit("message.complete", text="OK\n```omh-next\nCheck the change\n```",
                          next_prompt="untrusted", prompt_hints=True)
                final = self.events[-1][1]
                self.assertEqual(final["text"], "OK")
                self.assertEqual(final.get("next_prompt"), "Check the change" if mode == "hermes" else None)
                self.assertEqual(bool(final.get("prompt_hints")), mode != "off")

    def test_failed_partial_reused_and_pending_turns_never_offer_input(self):
        self.set_mode("hermes")
        for reason in ({"status": "interrupted"}, {"error": "failed"}, {"partial": True},
                       {"paused": True}, {"queued": True}, {"response_reused": True}, {"unsaved": True}):
            self.emit("message.complete", text="OK\n```omh-next\nRun checks\n```", **reason)
            self.assertNotIn("next_prompt", self.events[-1][1])
            self.assertNotIn("prompt_hints", self.events[-1][1])

    def test_tool_boundaries_and_new_turn_drop_older_suggestions(self):
        self.set_mode("hermes")
        for event in ("message.interim", "tool.start", "message.start", "error"):
            self.emit("message.delta", text="Note.\n```omh-next\nDo not use this\n```")
            self.emit(event, text="Note.")
            self.emit("message.complete", text=None)
            self.assertNotIn("next_prompt", self.events[-1][1])

    def test_interim_and_direct_tool_boundaries_settle_literal_suffixes_without_prompt_leaks(self):
        self.set_mode("hermes")
        snippet = "Example\n```js\nwork()\n```"
        for boundary in ("message.interim", "tool.start", "tool.complete"):
            with self.subTest(boundary=boundary):
                self.events.clear()
                self.emit("message.start")
                self.emit("message.delta", text=snippet[:-3])
                self.emit("message.delta", text=snippet[-3:])
                self.emit(boundary, already_streamed=True)
                shown = "".join(p["text"] for event, p in self.events if event == "message.delta")
                self.assertEqual(self.events[-1][1].get("text") or shown, snippet)
                self.events.clear()
                self.emit("message.delta", text="Commentary\n```omh-next\nDo not show\n```")
                self.emit(boundary, already_streamed=True)
                self.assertNotIn("Do not show", str(self.events))

    def test_preserves_markdown_and_releases_held_backticks(self):
        self.set_mode("hermes")
        for sample in ("Use `a`", "Example\n```omh-next\nTest\n```\nThis is an example.",
                       "Example\n````md\n```omh-next\nTest\n```\n````", "Literal\n``"):
            with self.subTest(sample=sample):
                self.events.clear()
                for char in sample:
                    self.emit("message.delta", text=char)
                self.emit("message.complete", text=None)
                final = self.events[-1][1]
                shown = "".join(p["text"] for event, p in self.events if event == "message.delta")
                self.assertEqual(final.get("text") or shown, sample)
                self.assertNotIn("next_prompt", final)

    def test_utf16_replay_and_stale_admission_do_not_overwrite_a_new_turn(self):
        self.set_mode("hermes")
        self.emit("message.delta", text="🔎", turn_id="new", offset=0)
        self.emit("message.delta", text="Old", turn_id="new", offset=0)
        self.emit("message.delta", text="\n```omh-next\nInspect next\n```", turn_id="new", offset=2)
        self.emit("message.complete", text="Stale", turn_id="old")
        self.emit("message.complete", text="🔎", turn_id="new")
        self.assertEqual(self.events[-1][1]["next_prompt"], "Inspect next")
        self.assertNotIn("Old", str(self.events))

    def test_old_segments_and_old_turn_replays_do_not_confuse_current_text(self):
        self.set_mode("hermes")
        self.emit("message.start", turn_id="current")
        self.emit("message.delta", text="Stale", turn_id="previous", segment=0)
        self.emit("message.delta", text="First", turn_id="current", segment=0)
        self.emit("message.interim", text="First", turn_id="current", segment=0)
        self.emit("message.delta", text="Stale", turn_id="current", segment=0)
        self.emit("message.delta", text="Final\n```omh-next\nAnother step\n```", turn_id="current", segment=1)
        self.emit("message.complete", text=None)
        self.assertNotIn("Stale", str(self.events))
        self.assertEqual(self.events[-1][1]["next_prompt"], "Another step")

    def test_native_content_array_uses_visible_text_and_keeps_private_parts_hidden(self):
        self.set_mode("hermes")
        self.emit("message.complete", text=[{"type": "reasoning", "text": "hidden"},
                                            {"type": "text", "text": "Done\n```omh-next\nAnother step\n```"}])
        final = self.events[-1][1]
        self.assertEqual(final["text"], "Done")
        self.assertEqual(final["next_prompt"], "Another step")
        self.assertNotIn("hidden", str(final))

    def test_history_drops_only_assistant_metadata_and_never_rearms(self):
        text = "OK\n```omh-next\nAnother request\n```"
        rows = protocol.history({"messages": [{"role": role, "text": text} for role in ("user", "assistant", "tool")]})
        self.assertEqual([r["content"] for r in rows], [text, "OK", text])
        self.assertNotIn("next_prompt", str(rows))

    def test_old_profile_missing_contract_can_still_chat(self):
        with patch.object(prompt_hints, "contract", None):
            self.emit("message.delta", text="Hello")
            self.emit("message.complete", text="Hello", next_prompt="untrusted", prompt_hints=True)
        self.assertEqual(self.events[-1][1], {"session_id": self.sid, "text": "Hello"})
