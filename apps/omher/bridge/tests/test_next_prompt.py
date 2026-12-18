"""The next-prompt suggestion (BOUNDARY rule 96): the bridge reads OMH's own `next_prompt` contract, hides an `omh-next`
block while a reply streams, strips it from the final text, and offers its text on `turn.end` only as the saved mode
(`omh theme suggest`, in the OMH home the bot's plugin uses) allows, with OMH's state as the fallback. Nothing here
sends a prompt. A temp Hermes home and a temp OMH home; no real Hermes, no real ~/.omh."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import omher_bridge as ob  # noqa: E402
from test_bridge import MAIN_STORED, BridgeCase, Env  # noqa: E402

NP = ob.next_prompt_contract()
REPLY = "Done: the tests pass.\n\n```omh-next\nRun the linter next\n```"


def streamed(text: str, step: int = 1, final: bool = True) -> str:
    """What the page gets of `text` streamed `step` characters at a time, as the bridge hands it on."""
    raw = sent = ""
    for i in range(0, len(text), step):
        raw += text[i:i + step]
        sent += ob.next_prompt_shown(raw, sent, NP)
    return sent + (ob.next_prompt_shown(raw, sent, NP, final=True) if final else "")


class Contract(unittest.TestCase):
    def test_the_bridge_reads_omhs_own_contract(self):
        self.assertIsNotNone(NP)
        self.assertEqual(NP.__name__, "omh.plugin_bundle.omh.next_prompt")
        self.assertIs(ob.next_prompt_contract(), NP)  # looked up once

    def test_the_block_never_reaches_the_page_while_it_streams(self):
        for step in (1, 2, 3, 7, len(REPLY)):
            seen = streamed(REPLY, step, final=False)
            self.assertNotIn("`", seen, step)
            self.assertNotIn("Run the linter", seen, step)
            self.assertTrue("Done: the tests pass.\n\n".startswith(seen), (step, seen))
            self.assertEqual(streamed(REPLY, step).strip(), "Done: the tests pass.", step)

    def test_other_fences_stream_whole(self):
        code = "Here:\n\n```python\nprint('x')\n```\n\nand `inline` code ``a``."
        for step in (1, 2, 5):
            self.assertEqual(streamed(code, step), code, step)

    def test_a_block_that_did_not_end_the_reply_comes_back_at_the_end(self):
        # an unclosed block that went on for lines is reply text (`split_next_prompt`); the final flush sends it
        text = "Intro\n```omh-next\nline one\nline two"
        self.assertEqual(streamed(text, 3), text)

    def test_a_block_text_followed_is_released_with_that_text(self):
        # review: a mid-reply block is reply text (the stored reply keeps it); the page must get it too
        text = "The format:\n```omh-next\nRun tests\n```\nThat is all.\n"
        for step in (1, 4, 13):
            self.assertEqual(streamed(text, step), text, step)
        raw = sent = ""
        for chunk in ["The format:\n", "```omh-next\nRun tests\n```\n", "That is all.\n"]:
            raw += chunk
            sent += ob.next_prompt_shown(raw, sent, NP)
        self.assertEqual(sent, text)

    def test_a_block_still_open_is_held_however_long(self):
        text = "Done.\n\n```omh-next\nfirst line\nsecond line"
        for step in (1, 3, 7):
            self.assertNotIn("omh-next", streamed(text, step, final=False), step)
            self.assertNotIn("first", streamed(text, step, final=False), step)
            self.assertEqual(streamed(text + "\n```", step).strip(), "Done.", step)

    def test_the_page_only_ever_gets_an_extension(self):
        sent = "Done.\n"
        self.assertEqual(ob.next_prompt_shown("Done.\n```omh-next\nx", sent, NP), "")
        self.assertEqual(ob.next_prompt_shown("Done.\n`", "Done.", NP), "")


def _home(root: Path, mode: str | None) -> Path:
    home = root / "omh-home"
    (home / "tui").mkdir(parents=True)
    if mode is not None:
        (home / "tui" / "theme.json").write_text(
            json.dumps({"schema_version": NP.THEME_STORE_SCHEMA, NP.SUGGEST_KEY: mode}), encoding="utf-8")
    return home


def _point(env: Env, home: Path) -> None:
    """The kami profile's OMH plugin uses `home` (`plugins.entries.omh.settings.omh_home`), as omh_home_for reads it."""
    cfg = env.home / "profiles" / "kami" / "config.yaml"
    cfg.write_text(cfg.read_text() + f"plugins:\n  entries:\n    omh:\n      settings:\n        omh_home: {home}\n")


def _dag(home: Path, *, paused: bool, old: bool = False) -> None:
    folder = home / "runtime" / "dag" / f"{MAIN_STORED}-abc"
    folder.mkdir(parents=True)
    record = {"schema_version": "omh_dag/v1", "run": "r1", "name": "r1", "session_id": MAIN_STORED,
              "cancelled_at": None, "defined_at": 1.0, "updated_at": 2.0,
              "nodes": [{"id": "a", "label": "a", "depends_on": [], "attempts": []}]}
    if paused:
        record["paused_at"] = 1.5
    (folder / "r1.json").write_text(json.dumps(record), encoding="utf-8")
    if old:  # nothing moved the record for a day: an abandoned run
        os.utime(folder / "r1.json", (1.0, 1.0))


class StreamCost(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bridge = ob.Bridge(token="test", hermes_home=self.root / "hermes", omher_home=self.root / "omher")
        self.conn = ob.Conn({"name": "bot", "path": self.root})
        self.deltas = []

        async def emit(event, bot, **fields):
            if event == "delta":
                self.deltas.append(fields["text"])

        self.bridge.emit = emit

    async def delta(self, text):
        await self.bridge._main_event(self.conn, "message.delta", {}, {"text": text})

    async def test_ordinary_stream_never_reparses_the_growing_reply_per_delta(self):
        parts = ["한글 📦 ", "some `text`", " continued.\n"] * 300
        with mock.patch.object(NP, "split_next_prompt", wraps=NP.split_next_prompt) as split:
            for part in parts:
                await self.delta(part)
            await self.bridge._next_segment_end(self.conn, None)
            self.assertEqual(self.deltas, parts)
            self.assertEqual(self.conn.next.said, "".join(parts))
            self.assertLessEqual(split.call_count, 2)

    async def test_each_delta_matches_full_segment_parsing_even_across_fence_boundaries(self):
        for reply in (REPLY, "Before\n```python\nprint('x')\n```\nAfter `inline`",
                      "Before\n```omh-next\nfirst\nsecond", "A\r```omh-next\rB\r```",
                      "한글\n  ```omh-next\n다음 📦\n```\nmore text", "Before\n``",
                      "~~~md\n```omh-next\nx\n```\n~~~\n" + REPLY):
            for step in (1, 2, 5, 13, len(reply)):
                self.deltas.clear()
                raw = sent = ""
                expected = []
                for i in range(0, len(reply), step):
                    part = reply[i:i + step]
                    raw += part
                    shown = ob.next_prompt_shown(raw, sent, NP)
                    if shown:
                        expected.append(shown)
                        sent += shown
                    await self.delta(part)
                    self.assertEqual(self.deltas, expected, (reply, step, i))
                await self.bridge._next_segment_end(self.conn, None)
                self.assertEqual("".join(self.deltas), streamed(reply, step), (reply, step))
                self.assertEqual((self.conn.next.said, self.conn.next.block), NP.split_next_prompt(reply))


class Lookup(unittest.TestCase):
    """The contract is looked up once; a broken or partial OMH counts as none, cached, and replies pass through."""

    def setUp(self):
        self.saved = list(ob._NEXT_PROMPT)
        ob._NEXT_PROMPT.clear()
        self.addCleanup(lambda: (ob._NEXT_PROMPT.clear(), ob._NEXT_PROMPT.extend(self.saved)))

    def test_an_omh_that_fails_to_import_is_none_once(self):
        with mock.patch.object(ob, "_ensure_omh_importable", side_effect=SyntaxError("bad")) as find:
            with self.assertLogs(ob.log, "WARNING"):
                self.assertIsNone(ob.next_prompt_contract())
            self.assertIsNone(ob.next_prompt_contract())
        self.assertEqual(find.call_count, 1)

    def test_an_older_contract_without_every_part_is_none(self):
        partial = types.ModuleType("next_prompt")
        partial.split_next_prompt = NP.split_next_prompt
        with mock.patch.dict(sys.modules, {"omh.plugin_bundle.omh.next_prompt": partial}), \
                mock.patch.object(ob, "_ensure_omh_importable"), \
                mock.patch.object(sys.modules["omh.plugin_bundle.omh"], "next_prompt", partial, create=True):
            self.assertIsNone(ob.next_prompt_contract())


class TurnEnd(BridgeCase):
    async def turn(self, mode: str | None, frames, *, dag: bool | None = None, old: bool = False):
        with tempfile.TemporaryDirectory() as tmp:
            home = _home(Path(tmp), mode)
            if dag is not None:
                _dag(home, paused=dag, old=old)
            async with Env() as env:
                _point(env, home)
                s = await self.open(env)
                await s.req("chat.open", bot="kami")
                c = env.clients["kami"]
                c.push("message.start")
                for typ, payload in frames:
                    c.push(typ, payload)
                await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
                sends = [m for m, _ in c.calls if m == "prompt.submit"]
                self.assertEqual(sends, [], "a suggestion never sends anything")
                return s.events

    @staticmethod
    def deltas(events) -> str:
        return "".join(e["text"] for e in events if e["event"] == "delta")

    @staticmethod
    def end(events) -> dict:
        return [e for e in events if e["event"] == "turn.end"][0]

    def stream(self, text: str, step: int = 4):
        return [("message.delta", {"text": text[i:i + step]}) for i in range(0, len(text), step)]

    async def test_streamed_reply_hides_the_block_and_offers_its_text(self):
        ev = await self.turn("hermes", [*self.stream(REPLY), ("message.complete", {"text": None})])
        self.assertNotIn("omh-next", self.deltas(ev))
        self.assertNotIn("Run the linter", self.deltas(ev))
        self.assertEqual(self.deltas(ev).strip(), "Done: the tests pass.")
        end = self.end(ev)
        self.assertEqual(end["outcome"], "done")
        self.assertEqual(end["suggestion"], {"text": "Run the linter next", "source": "hermes"})

    async def test_the_final_text_loses_its_block(self):
        ev = await self.turn("hermes", [*self.stream(REPLY), ("message.complete", {"text": REPLY})])
        message = [e for e in ev if e["event"] == "message"][0]
        self.assertEqual(message["text"], "Done: the tests pass.")
        self.assertEqual(self.end(ev)["suggestion"]["text"], "Run the linter next")

    async def test_the_kept_final_text_still_offers_what_streamed(self):
        # the OMH plugin strips the block from the text Hermes keeps: the suggestion is the one that streamed
        ev = await self.turn("hermes", [*self.stream(REPLY), ("message.complete", {"text": "Done: the tests pass."})])
        self.assertEqual(self.end(ev)["suggestion"], {"text": "Run the linter next", "source": "hermes"})

    async def test_off_strips_but_offers_nothing(self):
        for mode in (None, "off"):
            ev = await self.turn(mode, [*self.stream(REPLY), ("message.complete", {"text": REPLY})])
            self.assertNotIn("omh-next", self.deltas(ev), mode)
            self.assertEqual([e for e in ev if e["event"] == "message"][0]["text"], "Done: the tests pass.")
            self.assertNotIn("suggestion", self.end(ev), mode)

    async def test_refused_suggestions_are_none(self):
        for body in ("/deploy now", "!rm -rf build", "x" * 121):
            reply = f"Done.\n\n```omh-next\n{body}\n```"
            ev = await self.turn("hermes", [*self.stream(reply), ("message.complete", {"text": None})])
            self.assertNotIn(body, self.deltas(ev))
            self.assertNotIn("suggestion", self.end(ev), body)

    async def test_control_characters_are_dropped(self):
        reply = "Done.\n\n```omh-next\nRun\x07 the​  tests\n```"
        ev = await self.turn("hermes", [*self.stream(reply), ("message.complete", {"text": None})])
        self.assertEqual(self.end(ev)["suggestion"]["text"], "Run the tests")

    async def test_an_interrupted_or_failed_turn_offers_nothing(self):
        for status in ("interrupted", "error"):
            ev = await self.turn("hermes", [*self.stream(REPLY), ("message.complete", {"text": None, "status": status})])
            self.assertNotIn("suggestion", self.end(ev), status)

    async def test_hermes_mode_falls_back_to_omhs_state(self):
        ev = await self.turn("hermes", [*self.stream("Paused it."), ("message.complete", {"text": "Paused it."})], dag=True)
        self.assertEqual(self.end(ev)["suggestion"], {"text": "Resume the paused run", "source": "state"})

    async def test_state_mode_reads_state_only(self):
        ev = await self.turn("state", [*self.stream(REPLY), ("message.complete", {"text": None})], dag=False)
        self.assertNotIn("omh-next", self.deltas(ev))
        self.assertEqual(self.end(ev)["suggestion"], {"text": "Continue the run", "source": "state"})
        ev = await self.turn("state", [*self.stream(REPLY), ("message.complete", {"text": None})])
        self.assertNotIn("suggestion", self.end(ev))


    async def test_a_segment_boundary_flushes_and_resets_the_hold(self):
        # review repro: a fence closed at the end of commentary must not glue to the answer's first line
        frames = [
            ("message.delta", {"text": "Let me run:\n```sh\nls\n```", "turn_id": "t1", "segment": 0}),
            ("message.interim", {"text": "Let me run:\n```sh\nls\n```", "already_streamed": True, "turn_id": "t1",
                                 "segment": 0}),
            ("message.delta", {"text": "Done, all good.\n\n```omh-next\nRun lint\n```", "turn_id": "t1", "segment": 1}),
            ("message.complete", {"text": None}),
        ]
        for mode in (None, "hermes"):
            ev = await self.turn(mode, frames)
            seg0 = "".join(e["text"] for e in ev if e["event"] == "delta" and e.get("segment_id") == "progress-t1-0")
            seg1 = "".join(e["text"] for e in ev if e["event"] == "delta" and e.get("segment_id") == "progress-t1-1")
            self.assertEqual(seg0, "Let me run:\n```sh\nls\n```", mode)
            self.assertEqual(seg1.strip(), "Done, all good.", mode)
            self.assertNotIn("omh-next", self.deltas(ev), mode)
            progress = [e for e in ev if e["event"] == "progress"][0]
            self.assertEqual(progress["text"], "Let me run:\n```sh\nls\n```")
            # the delta that completes segment 0 goes before the note that seals it
            kinds = [e["event"] for e in ev if e["event"] in ("delta", "progress")]
            self.assertEqual(kinds[:3], ["delta", "delta", "progress"])
            end = self.end(ev)
            if mode == "hermes":
                self.assertEqual(end["suggestion"], {"text": "Run lint", "source": "hermes"})
            else:
                self.assertNotIn("suggestion", end)

    async def test_text_null_boundary_and_tool_start_flush_too(self):
        frames = [
            ("message.delta", {"text": "Checking `x`:\n``"}),
            ("tool.start", {"tool_id": "t", "name": "terminal", "args": {"command": "ls"}}),
            ("tool.complete", {"tool_id": "t", "name": "terminal", "duration_s": 0.1}),
            ("message.delta", {"text": "All set.\n\n```omh-next\nShip it\n```"}),
            ("message.delta", {"text": None}),
            ("message.complete", {"text": None}),
        ]
        ev = await self.turn("hermes", frames)
        shown = [e["event"] + ":" + e.get("text", "") for e in ev if e["event"] in ("delta", "tool.start")]
        self.assertEqual(shown[:3], ["delta:Checking `x`:", "delta:\n``", "tool.start:"])
        self.assertEqual(self.deltas(ev), "Checking `x`:\n``All set.")
        # the last segment's block, kept across Hermes' boundary before the completion
        self.assertEqual(self.end(ev)["suggestion"], {"text": "Ship it", "source": "hermes"})

    async def test_a_tool_calls_commentary_block_is_no_suggestion(self):
        frames = [
            ("message.delta", {"text": "Looking.\n\n```omh-next\nToo early\n```"}),
            ("tool.start", {"tool_id": "t", "name": "terminal", "args": {"command": "ls"}}),
            ("message.complete", {"text": None}),
        ]
        ev = await self.turn("hermes", frames)
        self.assertNotIn("suggestion", self.end(ev))

    async def test_a_commentary_block_never_reaches_a_final_that_comes_as_a_string(self):
        # review: commentary sealed by a boundary, then a tool call, then a final reply that only arrives as text
        commentary = "Looking first.\n\n```omh-next\nToo early\n```"
        sealed = [
            [("message.delta", {"text": commentary}), ("message.delta", {"text": None})],
            [("message.delta", {"text": commentary, "turn_id": "t1", "segment": 0}),
             ("message.interim", {"text": commentary, "already_streamed": True, "turn_id": "t1", "segment": 0})],
        ]
        for frames in sealed:
            for between in ([("tool.start", {"tool_id": "t", "name": "terminal", "args": {"command": "ls"}})], []):
                ev = await self.turn("hermes", [*frames, *between, ("message.complete", {"text": "All done."})])
                self.assertNotIn("suggestion", self.end(ev), (frames[-1][0], bool(between)))
        # the segment a boundary sealed is the final reply when the final text is that segment: its block stands
        ev = await self.turn("hermes", [("message.delta", {"text": REPLY}), ("message.delta", {"text": None}),
                                        ("message.complete", {"text": "Done: the tests pass."})])
        self.assertEqual(self.end(ev)["suggestion"], {"text": "Run the linter next", "source": "hermes"})

    async def test_a_mid_reply_block_reaches_the_page_on_a_streamed_reply(self):
        chunks = ["The format:\n", "```omh-next\nRun tests\n```\n", "That is all.\n"]
        ev = await self.turn("hermes", [*(("message.delta", {"text": c}) for c in chunks),
                                        ("message.complete", {"text": None})])
        self.assertEqual(self.deltas(ev), "".join(chunks))
        self.assertNotIn("suggestion", self.end(ev))

    async def test_omhers_own_command_leads_are_refused(self):
        for body in ("./thread split the work", "$plan the release", "./thread"):
            reply = f"Done.\n\n```omh-next\n{body}\n```"
            ev = await self.turn("hermes", [*self.stream(reply), ("message.complete", {"text": None})])
            self.assertNotIn("suggestion", self.end(ev), body)
        ev = await self.turn("hermes", [*self.stream("Done.\n\n```omh-next\n./threads.sh twice\n```"),
                                        ("message.complete", {"text": None})])
        self.assertEqual(self.end(ev)["suggestion"]["text"], "./threads.sh twice")

    async def test_an_error_end_keeps_what_was_held_back(self):
        ev = await self.turn("hermes", [("message.delta", {"text": "Partial:\n``"}), ("error", {"message": "boom"})])
        self.assertEqual(self.deltas(ev), "Partial:\n``")
        self.assertEqual(self.end(ev)["outcome"], "error")

    async def test_an_abandoned_running_run_is_no_suggestion(self):
        ev = await self.turn("state", [*self.stream("ok"), ("message.complete", {"text": "ok"})], dag=False, old=True)
        self.assertNotIn("suggestion", self.end(ev))
        ev = await self.turn("state", [*self.stream("ok"), ("message.complete", {"text": "ok"})], dag=True, old=True)
        self.assertEqual(self.end(ev)["suggestion"]["text"], "Resume the paused run")  # paused waits on the person

    async def test_the_turn_ends_even_when_the_suggestion_read_breaks(self):
        with mock.patch.object(ob.Bridge, "_next_suggestion", side_effect=RuntimeError("boom")), \
                self.assertLogs(ob.log, "ERROR"):
            ev = await self.turn("hermes", [*self.stream(REPLY), ("message.complete", {"text": None})])
        self.assertEqual(self.end(ev)["outcome"], "done")
        self.assertNotIn("suggestion", self.end(ev))


if __name__ == "__main__":
    unittest.main()
