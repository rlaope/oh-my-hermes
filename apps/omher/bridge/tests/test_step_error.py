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

    def test_a_secret_right_after_a_colour_code_is_masked_and_sent_without_colours(self):
        end = _end(is_error=True, result=f"\x1b[31m{KEY}\x1b[0m failed")
        self.assertNotIn("QQQQQQQQ", end["error"])
        self.assertEqual(end["error"], f"{ob.SECRET_MASK} failed")

    def test_a_colour_code_inside_a_token_does_not_hide_it(self):
        gh = "Ab1" * 12  # 36 token characters
        for raw, want in (
            (f"ghp_\x1b[31m{gh}\x1b[0m", ob.SECRET_MASK),
            ("Bearer sk-\x1b[1mliveTokenABCDEFGH1234\x1b[0m rejected", f"Bearer {ob.SECRET_MASK} rejected"),
            ("OPENAI_API_KEY=sk-proj-\x1b[01;31m\x1b[KAbc123\x1b[mXyZ987qwertyQWERTY0987654", f"OPENAI_API_KEY={ob.SECRET_MASK}"),
            ("export API_\x1b[01;31mTOKEN\x1b[m=hunter2secret", f"export API_TOKEN={ob.SECRET_MASK}"),
            # split by two codes
            ("ghp_Ab1Ab1\x1b[31mAb1Ab1Ab1Ab1\x1b[0mAb1Ab1Ab1Ab1\x1b[1mAb1Ab1 bad", f"{ob.SECRET_MASK} bad"),
            # a code between the name and its `=`
            ("password\x1b[31m=\x1b[0mhunter2 denied", f"password={ob.SECRET_MASK} denied"),
            # a token wrapped over two lines, a code on the line break
            (f"ghp_{gh[:18]}\x1b[31m\n{gh[18:]}\x1b[0m failed", f"{ob.SECRET_MASK} failed"),
        ):
            end = _end(is_error=True, result=raw)
            self.assertEqual(end["error"], want, raw)
            self.assertNotIn("\x1b", end["error"], raw)
            # a peer's text gets the same, and so does the session view's step text, which the page draws with colours
            self.assertEqual(ob.peer_step_end({"name": "terminal", "ok": False, "error": raw})["error"], want, raw)
            self.assertEqual(ob._ns_clip(raw), want, raw)

    def test_what_the_page_reads_past_cannot_hide_a_token_either(self):
        gh = "Ab1" * 12
        # a C1 CSI, a bell, a string sequence another escape ends, a lone ESC: the page drops each and draws the
        # token whole
        for raw in (f"ghp_{gh[:10]}\x9b31m{gh[10:]}", f"ghp_{gh[:10]}\x07{gh[10:]}",
                    f"ghp_{gh[:10]}\x1b]8;;x\x1b[0m{gh[10:]}", f"ghp_{gh[:10]}\x1b{gh[10:]}"):
            self.assertEqual(ob._ns_clip(raw), ob.SECRET_MASK, repr(raw))
            self.assertEqual(_end(is_error=True, result=raw)["error"], ob.SECRET_MASK, repr(raw))

    def test_colours_stay_on_text_with_no_secret(self):
        raw = "\x1b[1;31merror:\x1b[0m build \x1b[33mfailed\x1b[0m"
        self.assertEqual(_end(is_error=True, result=raw)["error"], raw)
        self.assertEqual(ob._ns_clip(raw), raw)
        # a token inside an escape sequence of its own (a link's address) is still masked where it stands
        link = f"\x1b]8;;https://x.test/?token={KEY}\x1b\\docs\x1b]8;;\x1b\\"
        self.assertNotIn(KEY, ob._ns_clip(link))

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

    def test_the_scan_window_counts_bytes_and_cuts_at_a_character(self):
        # 30 lines of 1000 three-byte characters, each overwritten by a carriage return down to "ok": 90 KB that is
        # 30 000 characters, so a window that counted characters would still reach the first line
        over = "\n".join("한" * 1000 + "\rok" for _ in range(30))
        text, cut = ob.step_error_clip("LINE-A\n" + over)
        self.assertNotIn("LINE-A", text)
        self.assertIs(cut, True)
        self.assertNotIn("\ufffd", text)
        self.assertTrue(set(text.split("\n")) <= {"ok"}, text[:80])
        # under the window nothing is cut
        self.assertEqual(ob.step_error_clip("LINE-A\n" + "\n".join("한" * 100 + "\rok" for _ in range(30))),
                         ("LINE-A\n" + "\n".join(["ok"] * 30), False))

    def test_a_token_wrapped_over_lines_across_the_window_start_never_shows_its_later_pieces(self):
        token = ["key sk-AB12CD34EF56", "GH78IJ90KL12", "MN34OP56QR78", "ST90UV12WX34"]
        for into in range(1, 4):  # the window starts 3 characters into the token's 2nd, 3rd or 4th line
            after = token[into][3:] + "\n" + "".join(t + "\n" for t in token[into + 1:]) + "failed: bad key\n"
            # then lines a carriage return overwrites down to "ok", so everything after the window start is shown
            n = (ob.STEP_ERROR_SCAN - len(after)) // 1004
            tail = "\n".join("z" * 1000 + "\rok" for _ in range(n))
            tail += "\n" + "z" * (ob.STEP_ERROR_SCAN - len(after) - len(tail) - 4) + "\rok"
            src = "filler\n" + "\n".join(token[:into]) + "\n" + token[into][:3] + after + tail
            start = len(src) - ob.STEP_ERROR_SCAN  # all ASCII: bytes are characters
            self.assertEqual(src[start - 3:start + 1], token[into][:4], into)
            text, cut = ob.step_error_clip(src)
            self.assertIs(cut, True)
            for piece in token[1:]:
                self.assertNotIn(piece, text, (into, piece))
            self.assertTrue(text.startswith("failed: bad key\nok\n"), (into, text[:60]))
            # the masker alone, given the whole text, masks the token over all four lines
            self.assertNotIn("ST90UV12WX34", ob.mask_secrets("\n".join(token)))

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
