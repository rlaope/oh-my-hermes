"""Opt-in local context integrity at pressure and emergency trim boundaries."""

from __future__ import annotations

import copy
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import local_context_engine as context  # noqa: E402


def _request(text):
    return {"role": "user", "content": text}


def _call(*ids):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": key, "function": {"name": "read_file", "arguments": "{}"}} for key in ids
    ]}


def _reply(key, value):
    return {"role": "tool", "name": "read_file", "tool_call_id": key, "content": value}


def _batch(key, content, *, system=False):
    rows = [_call(key + "1", key + "2"), _reply(key + "1", content), _reply(key + "2", content)]
    if system:
        rows.insert(2, {"role": "system", "content": "keep this configuration"})
    return rows


class LocalContextIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.engine = context.build_local_context_engine(context_length=4096)

    def test_protected_edges_include_the_entire_parallel_exchange(self):
        for system in (True, False):
            with self.subTest(system=system):
                left = _batch("left", "head", system=system)
                right = _batch("right", "tail", system=system)
                remove = _batch("discard", "x" * 900, system=system)
                rows = [_request("start"), *left, *remove, *right, _request("end")]
                before = copy.deepcopy(rows)
                actual = context.trim_middle_messages_deterministically(rows, protect_first_n=3, protect_last_n=2)
                self.assertEqual(rows, before)
                self.assertEqual(actual[: 1 + len(left)], rows[: 1 + len(left)])
                self.assertEqual(actual[-1 - len(right) :], rows[-1 - len(right) :])
                self.assertNotIn("discard1", str(actual))
                self.assertEqual([r for r in actual if r["role"] == "system"],
                                 [r for r in rows if r["role"] == "system"])

    def test_single_turn_keeps_request_and_last_batch_while_reclaiming_older_steps(self):
        for force in (True, False):
            with self.subTest(force=force):
                task = _request("finish my request")
                rows = [task]
                for n in range(18):
                    rows.extend(_batch(str(n) + "-", str(n % 10) * 470))
                result = self.engine.compress(rows, current_tokens=4400, force=force)
                self.assertLess(len(result), len(rows))
                self.assertIs(result[0], task)
                self.assertEqual(result[-6:], rows[-6:])
                self.assertEqual([r for r in result if r["role"] == "user"], [task])
                self.assertEqual(
                    [c["id"] for m in result for c in m.get("tool_calls", [])],
                    [m["tool_call_id"] for m in result if m["role"] == "tool"],
                )

    def test_latest_request_outside_the_counted_tail_survives(self):
        task = _request("new task with its own constraints")
        rows = [_request("old " + str(n) * 2100) for n in range(8)] + [task]
        for n in range(5):
            rows.extend(_batch(str(n), "short"))
        result = self.engine.compress(rows)
        self.assertLess(len(result), len(rows))
        self.assertIs([r for r in result if r["role"] == "user"][-1], task)

    def test_manual_compression_can_shrink_a_single_turn_below_threshold(self):
        rows = [_request("continue from this request")]
        for n in range(5):
            rows.extend(_batch(str(n), "step\n" * 35, system=True))
        self.assertTrue(self.engine.has_content_to_compress(rows))
        self.assertIs(self.engine.compress(rows), rows)
        result = self.engine.compress(rows, force=True, focus_topic="keep the tests")
        self.assertLess(context.estimate_messages_tokens(result), context.estimate_messages_tokens(rows))
        self.assertIs(result[0], rows[0])
        self.assertIn("focus=keep the tests", str(result))
        self.assertEqual(result[-8:], rows[-8:])
        self.assertEqual(self.engine.compression_count, 1)

    def test_one_parallel_step_spanning_both_edges_is_fully_protected(self):
        ids = [str(i) for i in range(13)]
        rows = [_request("task"), _call(*ids)] + [_reply(key, "x" * 1024) for key in ids]
        self.assertFalse(self.engine.has_content_to_compress(rows))
        self.assertIs(self.engine.compress(rows, force=True), rows)
        self.assertEqual(self.engine.compression_count, 0)

    def test_nothing_to_reclaim_keeps_identity_and_counters(self):
        rows = [_request("x") for _ in range(10)]
        self.assertIs(context.trim_middle_messages_deterministically(rows), rows)
        result = self.engine.compress(rows, current_tokens=4000)
        self.assertIs(result, rows)
        self.assertEqual(self.engine.compression_count, 0)

    def test_invalid_current_turn_anchor_does_not_expose_active_results(self):
        rows = [_request("first") for _ in range(3)] + _batch("live", "x" * 900) + [_request("last")] * 7
        for anchor in (-1, 3, 4, len(rows), 123, True):
            with self.subTest(anchor=anchor):
                result, count = self.engine.prune_tool_results_only(rows, current_tokens=4000, turn_start=anchor)
                self.assertEqual(count, 0)
                self.assertIs(result, rows)
        self.assertEqual(self.engine.masked_epoch_count, 0)

    def test_protected_tail_and_current_turn_remain_whole(self):
        rows = [_request("head")] * 3 + _batch("old", "x" * 950)
        anchor = len(rows)
        rows += [_request("new")] + _batch("live", "y" * 950, system=True) + [_request("end")] * 5
        protected, count = self.engine.prune_tool_results_only(rows, current_tokens=4000, turn_start=anchor)
        self.assertGreater(count, 0)
        self.assertEqual(protected[anchor:], rows[anchor:])
        tail, _ = self.engine.prune_tool_results_only(rows, current_tokens=4000)
        self.assertEqual(tail[anchor:], rows[anchor:])

    def test_repeated_result_can_clear_pressure_without_masking_unique_evidence(self):
        repeated = "same " * 450
        rows = [_request("head")] * 3 + [_call("a"), _reply("a", repeated),
                _call("b"), _reply("b", "unique" * 200), _call("c"), _reply("c", repeated)]
        rows += [_request("recent")] * 6
        before = copy.deepcopy(rows)
        result, count = self.engine.prune_tool_results_only(rows, current_tokens=2840)
        self.assertEqual(count, 1)
        self.assertTrue(result[4]["content"].startswith(context.MASKED_PREFIX))
        self.assertIs(result[6], rows[6])
        self.assertIs(result[8], rows[8])
        self.assertEqual(rows, before)
        compressed = self.engine.compress(rows, current_tokens=3700)
        self.assertIs(compressed[8], rows[8])
        self.assertIs(compressed[6], rows[6])
        self.assertEqual(self.engine.total_observations_masked, 2)

    def test_near_match_or_different_tool_cannot_displace_unique_evidence(self):
        for name, second in (
            ("read_file", "x" * 901),
            ("read_file", "x" * 899 + "y"),
            ("search_files", "x" * 900),
            (None, "x" * 900),
        ):
            with self.subTest(name=name):
                rows = [_request("head")] * 3 + [_call("a"), _reply("a", "x" * 900),
                        _call("b"), {**_reply("b", second), "name": name}] + [_request("tail")] * 6
                result, count = self.engine.prune_tool_results_only(rows, current_tokens=2700)
                self.assertEqual(count, 2)
                self.assertTrue(all(result[i]["content"].startswith(context.MASKED_PREFIX) for i in (4, 6)))

    def test_identical_prefixes_still_keep_one_full_result_per_distinct_body(self):
        rows = [_request("head")] * 3
        for key in "abcd":
            body = "shared" * 150 + ("A" if key in "ac" else "B")
            rows += [_call(key), _reply(key, body)]
        rows += [_request("tail")] * 6
        result, count = self.engine.prune_tool_results_only(rows, current_tokens=2700)
        self.assertEqual(count, 2)
        self.assertTrue(all(result[i]["content"].startswith(context.MASKED_PREFIX) for i in (4, 6)))
        self.assertIs(result[8], rows[8])
        self.assertIs(result[10], rows[10])

    def test_all_earlier_copies_shrink_together_while_newest_can_be_in_active_turn(self):
        body = "repeat" * 200
        rows = [_request("head")] * 3 + _batch("old", body) + [_call("unique"), _reply("unique", "y" * 908)]
        anchor = len(rows)
        rows += [_request("live"), _call("last"), _reply("last", body)] + [_request("tail")] * 3
        result, count = self.engine.prune_tool_results_only(rows, current_tokens=2700, turn_start=anchor)
        self.assertEqual(count, 2)
        self.assertIs(result[anchor - 1], rows[anchor - 1])
        self.assertEqual(result[anchor:], rows[anchor:])
        self.assertTrue(all(result[i]["content"].startswith(context.MASKED_PREFIX) for i in (4, 5)))

    def test_epoch_only_pressure_never_drops_whole_steps(self):
        rows = [_request("head")] * 3 + _batch("middle", "x" * 500) + [_request("tail")] * 6
        self.assertIs(self.engine.compress(rows, current_tokens=self.engine.threshold_tokens - 1), rows)
        self.assertLess(len(self.engine.compress(rows, current_tokens=self.engine.threshold_tokens)), len(rows))

    def test_fold_retains_the_first_different_byte_and_everything_after_it(self):
        block = "Preparing build directory…\nWaiting for a build agent.\r\n"
        suffix = "Preparing build directory…\nError at line 78.\n" + block * 2
        original = block * 40 + suffix
        rows = [_request("head")] * 3 + [_call("a"), _reply("a", original)] + [_request("tail")] * 6
        result, count = self.engine.prune_tool_results_only(rows, current_tokens=2700)
        self.assertEqual(count, 1)
        self.assertEqual(result[4]["content"], f"[OMH ×40]\n{block}[/×]\n{suffix}")
        self.assertEqual(result[4]["tool_call_id"], "a")
        self.assertEqual(rows[4]["content"], original)
        self.assertLess(context.estimate_messages_tokens(result), context.estimate_messages_tokens(rows))
        self.assertIs(self.engine.compress(rows, current_tokens=1700), rows)

    def test_fold_never_loses_a_unique_tail_or_touches_the_active_turn(self):
        block = "Waiting for tests. The queue is still empty.\n"
        body = block * 40
        rows = [_request("head")] * 3
        for key in ("a", "b", "a2"):
            rows += [_call(key), _reply(key, body + ("PASS" if key == "b" else "FAIL"))]
        anchor = len(rows)
        rows += [_request("live"), _call("c"), _reply("c", body + "Pending")] + [_request("tail")] * 6
        result, count = self.engine.prune_tool_results_only(rows, current_tokens=2700, turn_start=anchor)
        self.assertEqual(count, 3)
        self.assertTrue(result[4]["content"].startswith(context.MASKED_PREFIX))
        self.assertTrue(result[6]["content"].endswith("PASS"))
        self.assertTrue(result[8]["content"].endswith("FAIL"))
        self.assertEqual(result[anchor:], rows[anchor:])

    def test_lookalike_lines_and_structured_data_are_not_folded(self):
        block = "Starting a new job in the verification worker. "
        for text in (block * 2 + "x" * 1600, "  [" + block * 50, '{"log":"' + block * 50 + '"}',
                     " "*2000, (" " * 31 + "\n") * 41 + '{"exit_code":3}',
                     "".join(block + str(i) + "\n" for i in range(100))):
            with self.subTest(start=text[:20]):
                self.assertIsNone(context._fold_repeated_blocks(text))

    def test_progress_restarts_after_an_error_do_not_hide_the_error(self):
        block = "Checking the pending queue for the next available worker.\n"
        header, error, end = "Build 73\n", "Worker lost: retrying\n", "Completed in 2 attempts."
        text = header + block * 22 + error + block * 19 + end
        self.assertEqual(context._fold_repeated_blocks(text),
                         f"{header}[OMH ×22]\n{block}[/×]\n{error}[OMH ×19]\n{block}[/×]\n{end}")

    def test_unaffected_recent_request_keeps_the_existing_digest(self):
        rows = [_request("start")] * 3 + [_request("discard " * 150)]
        rows += [_call("first"), _reply("first", "short")] + [_request("keep")] * 6
        result = self.engine.compress(rows, current_tokens=4000)
        self.assertEqual(result[3], {
            "role": "user",
            "content": "[OMH context digest: 3 earlier messages compacted without extra LLM call"
                       "; tools used: read_filex1. Continue from the recent turns below.]",
        })
        self.assertEqual(result[-6:], rows[-6:])

    def test_deep_json_does_not_block_masking_other_outputs_or_lose_failure_status(self):
        deep = '{"n":' * 1500 + "0" + "}" * 1500
        failure = '  {"output":"' + "x" * 800 + '","exit_code":2,"status":"failed"}'
        rows = [_request("head")] * 3 + [_call("a", "b"), _reply("a", deep), _reply("b", failure)]
        rows += [_request("tail")] * 6
        result, count = self.engine.prune_tool_results_only(rows, current_tokens=4000)
        self.assertEqual(count, 2)
        self.assertTrue(result[4]["content"].startswith(context.MASKED_PREFIX))
        self.assertIn("exit=2", result[5]["content"])
        self.assertIn("status=failed", result[5]["content"])

    def test_repeated_result_alone_insufficient_still_runs_epoch_mask(self):
        rows = [_request("head")] * 3 + _batch("x", "x" * 900) + [_request("tail")] * 6
        _, count = self.engine.prune_tool_results_only(rows, current_tokens=4000)
        self.assertEqual(count, 2)

    def test_known_low_pressure_never_scans_the_transcript(self):
        rows = [_request("head")] * 3 + _batch("x", "x" * 920) + [_request("tail")] * 6
        with patch.object(context, "estimate_messages_tokens", side_effect=AssertionError), patch.object(
            context, "mask_old_tool_observations", side_effect=AssertionError,
        ):
            out, count = self.engine.prune_tool_results_only(rows, current_tokens=1000)
            self.assertIs(out, rows)
            self.assertEqual(count, 0)
            self.assertIs(self.engine.compress(rows, current_tokens=1000), rows)
