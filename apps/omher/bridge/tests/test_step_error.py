"""Why a step failed (BOUNDARY rule 57): a failed step's `tool.end` carries the masked, clipped end of the result Hermes'
own `tool.complete` gave the bridge, and nothing for a step that succeeded, a browser or computer step, or a result
with no text. A peer's `tool.end` is clipped and masked again on this computer. A fake gateway event only: no Hermes."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402

KEY = "sk-ant-api03-" + "Q" * 40


def _bridge_and_sent():
    bridge = ob.Bridge(token="t", hermes_home=Path(tempfile.gettempdir()) / "omher-no-home")
    conn = ob.Conn({"name": "kami", "path": Path("/nowhere"), "display_name": "Kami"})
    sent: list[tuple[str, dict]] = []

    async def emit(c, chat, event, **fields):
        sent.append((event, fields))

    async def begin(c, chat=None):
        return None
    bridge._chat_emit = emit
    bridge._begin_turn = begin
    return bridge, conn, sent


def _end(**p) -> dict:
    bridge, conn, sent = _bridge_and_sent()
    asyncio.run(bridge._main_event(conn, "tool.complete", {}, {"tool_id": "t1", "name": "terminal", **p}))
    ends = [f for e, f in sent if e == "tool.end"]
    assert len(ends) == 1, sent
    return ends[0]


class StepEnd(unittest.TestCase):
    def test_a_failed_command_carries_its_output_and_error(self):
        result = json.dumps({"output": "make: *** [build] Error 2\nld: symbol not found", "exit_code": 2, "error": None})
        end = _end(is_error=True, result=result, duration_s=1.5)
        self.assertEqual(end, {"tool_id": "t1", "name": "terminal", "ok": False, "ms": 1500,
                               "error": "make: *** [build] Error 2\nld: symbol not found"})

    def test_a_secret_in_the_result_is_masked(self):
        result = json.dumps({"output": f"export OPENAI_API_KEY={KEY}\ncurl: auth failed for token={KEY}", "exit_code": 1})
        end = _end(is_error=True, result=result)
        self.assertNotIn(KEY, json.dumps(end))
        self.assertNotIn("QQQQQQQQ", end["error"])
        self.assertIn(ob.SECRET_MASK, end["error"])
        self.assertIn("token=" + ob.SECRET_MASK, end["error"])

    def test_a_secret_right_after_a_colour_code_is_masked_too(self):
        end = _end(is_error=True, result=f"\x1b[31m{KEY}\x1b[0m failed")
        self.assertNotIn("QQQQQQQQ", end["error"])
        self.assertEqual(end["error"], f"\x1b[31m{ob.SECRET_MASK}\x1b[0m failed")

    def test_a_success_carries_no_error(self):
        for p in ({"is_error": False, "result": "Error: this text is data, not a failure"},
                  {"result": json.dumps({"output": "ok", "exit_code": 0})},
                  {"is_error": None, "result": "boom"}):
            end = _end(**p)
            self.assertTrue(end["ok"], p)
            self.assertNotIn("error", end)
            self.assertNotIn("error_cut", end)

    def test_no_error_when_the_gateway_gives_no_text(self):
        for p in ({"is_error": True}, {"is_error": True, "result": None}, {"is_error": True, "result": ""},
                  {"is_error": True, "result": "  \n "}, {"is_error": True, "result": 7},
                  {"is_error": True, "result": json.dumps({"output": "", "error": ""})},
                  {"is_error": True, "result": "\x1b[2J\x1b[H\x07"}):
            end = _end(**p)
            self.assertFalse(end["ok"], p)
            self.assertNotIn("error", end, p)

    def test_a_long_result_keeps_its_last_lines_within_the_caps(self):
        lines = [f"line {i}" for i in range(1000)]
        end = _end(is_error=True, result="\n".join(lines))
        got = end["error"].split("\n")
        self.assertEqual(len(got), ob.STEP_ERROR_LINES)
        self.assertEqual(got[-1], "line 999")
        self.assertEqual(got[0], "line 600")
        self.assertIs(end["error_cut"], True)

    def test_a_wide_result_is_cut_by_bytes_at_a_line_start(self):
        wide = ["x" * 1000 + f" {i}" for i in range(100)]
        end = _end(is_error=True, result="\n".join(wide))
        self.assertLessEqual(len(end["error"].encode("utf-8")), ob.STEP_ERROR_BYTES)
        self.assertTrue(end["error"].endswith(" 99"))
        self.assertTrue(all(ln.startswith("x" * 1000) for ln in end["error"].split("\n")))
        self.assertIs(end["error_cut"], True)

    def test_a_huge_result_never_shows_half_a_token(self):
        # the scan window starts 20 characters before the token's end: a cut token no longer looks like one to the
        # masker, so that first, partial line is dropped before masking
        filler = "\n".join(["ok"] * ((ob.STEP_ERROR_SCAN - 20) // 3))
        tail = "\n" + filler + "\n" * ((ob.STEP_ERROR_SCAN - 20) - 1 - len(filler))
        big = "y" * 100 + " " + KEY + tail
        self.assertEqual(len(big) - big.index(KEY) - len(KEY) + 20, ob.STEP_ERROR_SCAN)
        end = _end(is_error=True, result=big)
        self.assertNotIn(KEY[-20:], json.dumps(end))
        self.assertTrue(end["error"].endswith("ok"))
        self.assertIs(end["error_cut"], True)

    def test_carriage_returns_and_escapes_are_resolved_as_a_terminal_shows_them(self):
        end = _end(is_error=True, result="10%\r50%\r100%\r\nfailed\x1b]0;title\x07 \x1b[2Khere\x1b[1;31m!\x1b[0m\x08")
        self.assertEqual(end["error"], "100%\nfailed here\x1b[1;31m!\x1b[0m")

    def test_a_json_error_object_and_a_denied_approval_read_as_their_sentence(self):
        self.assertEqual(_end(is_error=True, result=json.dumps({"success": False, "error": {"message": "File not found"}}))["error"],
                         "File not found")
        self.assertEqual(_end(is_error=True, result=json.dumps({"user_summary": "You denied the command.", "error": "BLOCKED: Do NOT retry"}))["error"],
                         "You denied the command.\nBLOCKED: Do NOT retry")
        # Hermes' own cut of a long result keeps its text under `error`
        self.assertEqual(_end(is_error=True, result=json.dumps({"error": "Traceback ...\nValueError: bad", "truncated": True}))["error"],
                         "Traceback ...\nValueError: bad")
        # an object without those fields is shown as the text it came as
        self.assertEqual(_end(is_error=True, result='{"status": "failed"}')["error"], '{"status": "failed"}')

    def test_a_browser_or_computer_step_never_carries_its_result(self):
        for tool in ("browser_exec", "browser_cdp", "browser_dialog", "browser_vault", "browser_click", "computer_use"):
            bridge, conn, sent = _bridge_and_sent()
            asyncio.run(bridge._main_event(conn, "tool.complete", {}, {
                "tool_id": "b1", "name": tool, "is_error": True, "result": "typed hunter2 into #password"}))
            self.assertEqual(sent, [("tool.end", {"tool_id": "b1", "name": tool, "ok": False, "ms": 0})], tool)

    def test_the_old_browser_navigate_is_not_a_quiet_tool(self):
        end = _end(name="browser_navigate", is_error=True, result="net::ERR_NAME_NOT_RESOLVED")
        self.assertEqual(end["error"], "net::ERR_NAME_NOT_RESOLVED")


class PeerStepEnd(unittest.TestCase):
    def test_a_peers_error_is_clipped_and_masked_again(self):
        got = ob.peer_step_end({"tool_id": "t1", "name": "terminal", "ok": False, "ms": 3,
                                "error": "\n".join(["x"] * 900) + f"\n{KEY}"})
        self.assertEqual(len(got["error"].split("\n")), ob.STEP_ERROR_LINES)
        self.assertTrue(got["error"].endswith(ob.SECRET_MASK))
        self.assertIs(got["error_cut"], True)

    def test_a_peers_error_on_a_success_a_browser_step_or_not_text_is_dropped(self):
        for f in ({"tool_id": "t1", "name": "terminal", "ok": True, "ms": 1, "error": "x", "error_cut": True},
                  {"tool_id": "t1", "name": "browser_exec", "ok": False, "ms": 1, "error": "typed"},
                  {"tool_id": "t1", "name": "computer_use", "ok": False, "ms": 1, "error": "typed"},
                  {"tool_id": "t1", "name": "terminal", "ok": False, "ms": 1, "error": {"a": 1}},
                  {"tool_id": "t1", "name": "terminal", "ok": False, "ms": 1, "error_cut": True}):
            got = ob.peer_step_end(f)
            self.assertNotIn("error", got, f)
            self.assertNotIn("error_cut", got, f)
            self.assertEqual(got["tool_id"], "t1")

    def test_a_peers_cut_mark_stays(self):
        got = ob.peer_step_end({"tool_id": "t1", "name": "terminal", "ok": False, "ms": 1, "error": "tail", "error_cut": True})
        self.assertEqual((got["error"], got["error_cut"]), ("tail", True))


if __name__ == "__main__":
    unittest.main()
