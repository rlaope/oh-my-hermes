"""The next-prompt suggestion (BOUNDARY rule 96): the bridge reads OMH's own `next_prompt` contract, hides an `omh-next`
block while a reply streams, strips it from the final text, and offers its text on `turn.end` only as the saved mode
(`omh theme suggest`, in the OMH home the bot's plugin uses) allows, with OMH's state as the fallback. Nothing here
sends a prompt. A temp Hermes home and a temp OMH home; no real Hermes, no real ~/.omh."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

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


def _dag(home: Path, *, paused: bool) -> None:
    folder = home / "runtime" / "dag" / f"{MAIN_STORED}-abc"
    folder.mkdir(parents=True)
    record = {"schema_version": "omh_dag/v1", "run": "r1", "name": "r1", "session_id": MAIN_STORED,
              "cancelled_at": None, "defined_at": 1.0, "updated_at": 2.0,
              "nodes": [{"id": "a", "label": "a", "depends_on": [], "attempts": []}]}
    if paused:
        record["paused_at"] = 1.5
    (folder / "r1.json").write_text(json.dumps(record), encoding="utf-8")


class TurnEnd(BridgeCase):
    async def turn(self, mode: str | None, frames, *, dag: bool | None = None):
        with tempfile.TemporaryDirectory() as tmp:
            home = _home(Path(tmp), mode)
            if dag is not None:
                _dag(home, paused=dag)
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


if __name__ == "__main__":
    unittest.main()
