"""ACP readbacks on the foreground session. No agent, account or transport."""
from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from omh.tui.agent_switch import from_transcript
from omh.tui.transcript import ToolGroup
from test_tui_antigravity import recording
from test_tui_antigravity_native import NativeSession, initialize


def meta(**fields):
    return {"_meta": {"antigravity": {**fields, "private": "NOT FOR DISPLAY"}}}


class Capabilities(NativeSession):
    def test_advertised_extensions_are_not_payloads_or_client_settings(self):
        init = initialize()
        init["agentCapabilities"].update(meta(tier=True, systemPrompt={"append": True}, autoReview=True,
                                              turnUsage=True, customExtension=True))
        self.chat.start()
        self.reply(1, **init)
        self.reply(2, sessionId="chat")
        self.assertEqual(self.sent[0]["params"]["clientCapabilities"], {})
        self.assertEqual(self.sent[1]["params"], {"cwd": str(self.root), "mcpServers": []})
        self.assertTrue(callable(getattr(self.chat, "capability_rows", None)))
        rows = self.chat.capability_rows()
        self.assertIsInstance(rows, list)
        text = "\n".join(rows).lower()
        for label in ("1.6.7", "image", "audio", "embedded", "load", "fork", "resume", "steer", "advertised",
                      "tier", "system prompt", "append", "auto-review", "turn usage"):
            self.assertIn(label, text)
        for hidden in ("customextension", "not for display", "service tier:", "approved", "escalated"):
            self.assertNotIn(hidden, text)
        self.assertEqual(self.chat.activity_rows(), [])
        self.assertEqual(self.chat.stats.turn_rows(), [])
        self.assertIn("tokens: not reported", self.chat.stats.report())
        self.assertFalse(self.chat.configure("tier", "pro") or self.chat.configure("autoReview", "true"))
        self.assertEqual(self.methods(), ["initialize", "session/new"])

    def test_reported_tier_uses_only_the_display_name_from_the_bound_session(self):
        for frame in recording("1-plain")[:2]:
            if frame["id"] == 1:
                self.chat.start()
            self.chat.receive(frame)
        self.assertTrue(callable(getattr(self.chat, "capability_rows", None)))
        rows = "\n".join(self.chat.capability_rows())
        self.assertIn("Service tier: Google AI Ultra", rows)
        self.assertNotIn("g1-ultra-tier", rows)
        self.update("session_info_update", sid="other", **meta(tier={"name": "Foreign"}))
        self.assertEqual("\n".join(self.chat.capability_rows()), rows)
        self.update("session_info_update", sid=self.chat.session_id, **meta(tier={"name": "Google AI Pro",
                    "upgradeUri": "NOT FOR DISPLAY", "id": "PRIVATE"}))
        self.assertIn("Service tier: Google AI Pro", self.chat.capability_rows())
        self.update("session_info_update", sid=self.chat.session_id, **meta(tier={"name": "token=PRIVATE"}))
        self.assertNotIn("Service tier:", "\n".join(self.chat.capability_rows()))

    def test_only_typed_extension_flags_and_valid_display_payloads(self):
        init = initialize(prompts={}, sessions={}, load=False)
        init["agentCapabilities"].update(meta(tier={"name": "FAKE"}, systemPrompt={"append": 1},
                                              autoReview=1, turnUsage="true"))
        self.chat.start()
        self.reply(1, **init)
        self.reply(2, sessionId="chat", **meta(tier=True))
        self.assertTrue(callable(getattr(self.chat, "capability_rows", None)))
        text = "\n".join(self.chat.capability_rows()).lower()
        for hidden in ("fake", "not for display", "tier", "system prompt", "auto-review", "turn usage", "audio"):
            self.assertNotIn(hidden, text)

    def test_command_hints_are_bounded_display_only_and_replaced_with_the_advertisement(self):
        self.open()
        commands = [{"name": "review", "description": "Inspect\x1b[2J changes", "input": {"hint": "<file>"}},
                    {"name": "lint", "description": "Line\n\u202e" + "x" * 4000 + "END",
                     "input": {"hint": "password=RAW"}}, {"name": "usage", "description": "History"},
                    {"name": "tool", "description": {"text": "RAW"}, "input": {"args": "RAW"}},
                    {"name": "bad\x00name"}, {"name": "bad name"}, {"name": "/bad"}, {"name": "run\n"},
                    {"name": "sk-aaaaaaaaaaaa"}, None]
        self.update("available_commands_update", availableCommands=commands)
        self.assertEqual(self.chat.commands, ["review", "lint", "usage", "tool"])
        hints = self.chat.command_hints
        self.assertIn("Inspect changes", hints["review"])
        self.assertIn("<file>", hints["review"])
        self.assertTrue(all(item.isprintable() and len(item) <= 256 for item in hints.values()))
        for hidden in ("RAW", "END", "[2J", "\u202e"):
            self.assertNotIn(hidden, str(hints))
        self.assertTrue(self.chat.supports_usage)
        sig = self.chat.capability_signature()
        self.assertIsInstance(sig, tuple)
        self.assertTrue(all(isinstance(entry, str) for entry in sig))
        self.update("available_commands_update", availableCommands=list(reversed(commands)))
        self.update("usage_update", used=10, size=20)
        self.update("available_commands_update", sid="other", availableCommands=[])
        self.assertEqual(self.chat.capability_signature(), sig)
        self.update("available_commands_update", availableCommands=[{"name": "review", "input": {"hint": "branch"}}])
        self.assertNotEqual(self.chat.capability_signature(), sig)
        self.assertEqual(list(self.chat.command_hints), ["review"])
        self.assertNotIn("Inspect", self.chat.command_hints["review"])
        self.assertFalse(self.chat.supports_usage)
        self.update("available_commands_update", availableCommands=None)
        self.assertFalse(self.chat.command_hints or self.chat.commands)
        self.assertEqual(len(self.sent), 2)

    def test_capability_signature_tracks_offered_choices_not_current_selection_or_input_order(self):
        self.open()

        def configure(current, options):
            self.update("config_option_update", configOptions=[{"id": "model", "currentValue": current,
                        "type": "select", "options": [{"value": option} for option in options]}])

        self.assertTrue(callable(getattr(self.chat, "capability_signature", None)))
        initial = self.chat.capability_signature()
        configure("a", ["a", "b"])
        first = self.chat.capability_signature()
        self.assertNotEqual(first, initial)
        configure("b", ["b", "a"])
        self.assertEqual(self.chat.capability_signature(), first)
        configure("b", ["b", "c"])
        self.assertNotEqual(self.chat.capability_signature(), first)


class Activity(NativeSession):
    def _evict_then_start_another_turn(self):
        self.open()
        self.chat.submit("one")
        self.update("tool_call", toolCallId="tool", name="worker", status="in_progress")
        for i in range(128):
            self.update("tool_call", toolCallId=f"other-{i}", name="read", status="completed")
        self.assertEqual(len(self.chat.activity_rows()), 128)
        self.assertNotIn("worker", str(self.chat.activity_rows()))
        self.reply(3, stopReason="end_turn")
        self.chat.submit("two")

    def test_evicted_call_cannot_split_a_new_reply_even_with_a_name_or_title(self):
        self._evict_then_start_another_turn()
        self.text("first ")
        prior = self.chat.activity_rows()
        self.update("tool_call_update", toolCallId="tool", name="late", status="in_progress")
        self.update("tool_call_update", toolCallId="tool", title="late", status="completed")
        self.assertEqual(self.chat.activity_rows(), prior)
        self.text("second")
        self.reply(4, stopReason="end_turn")
        self.assertEqual(self.chat.copy_reply.text, "first second")
        self.assertNotIn("late", repr(self.chat.transcript.blocks))

    def test_evicted_call_cannot_open_review_but_a_fresh_start_can(self):
        self._evict_then_start_another_turn()
        self.permission("stale")
        self.assertIsNone(self.chat.permission)
        self.assertEqual(self.sent[-1]["result"]["outcome"], {"outcome": "cancelled"})
        self.update("tool_call", toolCallId="tool", name="edit", status="pending")
        self.permission("fresh")
        self.assertEqual(self.chat.permission.request_id, "fresh")
        self.chat.answer(False)
        self.assertEqual(self.sent[-1]["result"]["outcome"]["optionId"], "no")
        self.reply(4, stopReason="end_turn")
        prior = self.chat.activity_rows()
        self.update("tool_call_update", toolCallId="tool", status="completed")
        self.assertEqual(self.chat.activity_rows(), prior)

    def test_saturated_ownership_requires_an_explicit_start_for_unbound_events(self):
        with patch('omh.tui.antigravity_session._EVICTED_LIMIT', 1):
            self._evict_then_start_another_turn()
            prior = self.chat.activity_rows()
            self.update('tool_call_update', toolCallId='unbound', name='read', status='in_progress')
            self.assertEqual(self.chat.activity_rows(), prior)
            self.update('tool_call', toolCallId='unbound', name='read', status='pending')
            self.assertIn('Turn 2', self.chat.activity_rows()[-1])
            self.update('tool_call_update', toolCallId='unbound', status='completed')
            self.assertIn('completed', self.chat.activity_rows()[-1])

    def test_late_updates_only_follow_an_open_live_tool_without_reopening_dialogue(self):
        self.callbacks()
        self.open()
        self.chat.submit("work")
        self.update("tool_call", toolCallId="background", name="run_subagent", status="in_progress",
                    title="Check tests\x1b[2J", rawInput={"task": "PRIVATE"})
        self.update("tool_call", toolCallId="reader", name="read_file", status="pending")
        self.update("tool_call_update", toolCallId="reader", status="completed")
        self.text("only answer")
        self.reply(3, stopReason="end_turn")
        self.assertTrue(callable(getattr(self.chat, "activity_rows", None)))
        before = self.chat.activity_rows()
        self.assertEqual(len(before), 2)
        self.assertIn("in progress", before[0])
        self.assertIn("Check tests", before[0])
        self.assertIn("read_file", before[1])
        self.assertIn("completed", before[1])
        blocks = repr(self.chat.transcript.blocks)
        stats = self.chat.stats.report()
        self.update("tool_call", toolCallId="unknown", name="forged")
        self.update("tool_call_update", toolCallId="unknown", status="completed")
        self.update("tool_call_update", toolCallId="background", sid="other", status="failed")
        self.update("tool_call_update", toolCallId="background", sessionId="other", status="failed")
        self.update("tool_call_update", toolCallId="reader", status="failed")
        self.update("tool_call_update", toolCallId="background", status="ALLEGED SUCCESS")
        self.assertEqual(self.chat.activity_rows(), before)
        self.update("tool_call_update", toolCallId="background", status="completed", name="forged", title="PRIVATE",
                    content=[{"type": "content", "content": {"type": "text", "text": "PRIVATE"}}])
        after = self.chat.activity_rows()
        self.assertIn("completed", after[0])
        self.assertIn("run_subagent", after[0])
        self.assertIn("worker", after[0].lower())
        for hidden in ("PRIVATE", "forged", "[2J", "\x1b"):
            self.assertNotIn(hidden, str(after))
        self.update("tool_call_update", toolCallId="background", status="failed")
        self.assertEqual(self.chat.activity_rows(), after)
        self.assertEqual(repr(self.chat.transcript.blocks), blocks)
        self.assertEqual(self.chat.stats.report(), stats)
        self.assertEqual(self.chat.copy_reply.text, "only answer")
        self.assertEqual(self.synced, [self.chat.transcript])
        self.assertEqual(self.settled, [("end_turn", False)])
        self.assertEqual(len(self.sent), 3)

    def test_old_tool_update_during_next_turn_cannot_split_a_reply_or_acquire_an_approval(self):
        self.callbacks()
        self.open()
        self.chat.submit("one")
        self.update("tool_call", toolCallId="tool", name="worker", status="pending")
        self.reply(3, stopReason="end_turn")
        self.chat.submit("two")
        self.text("answer ")
        self.permission()
        self.assertIsNone(self.chat.permission)
        self.assertEqual(self.sent[-1]["result"]["outcome"], {"outcome": "cancelled"})
        self.update("tool_call_update", toolCallId="tool", status="failed", rawOutput={"error": "PRIVATE"})
        self.text("continued")
        self.reply(4, stopReason="end_turn")
        self.assertEqual(self.chat.copy_reply.text, "answer continued")
        self.assertNotIn("PRIVATE", from_transcript(self.chat.transcript, "Antigravity"))
        self.assertEqual(len(self.synced), 2)
        self.assertEqual(len([b for b in self.chat.transcript.blocks if isinstance(b, ToolGroup)]), 1)
        row, = self.chat.activity_rows()
        self.assertIn("Turn 1", row)
        self.assertIn("failed", row)

    def test_replay_usage_and_reused_ids_are_not_evidence_for_late_completions(self):
        self.fresh("chat")
        self.start()
        self.update("tool_call", toolCallId="history", name="from_history", status="in_progress")
        self.reply(2)
        self.update("tool_call_update", toolCallId="history", status="completed")
        self.update("available_commands_update", availableCommands=[{"name": "usage"}])
        self.assertTrue(self.chat.native_usage())
        self.update("tool_call", toolCallId="usage", name="from_usage")
        self.reply(3, stopReason="end_turn")
        self.assertTrue(callable(getattr(self.chat, "activity_rows", None)))
        self.assertEqual(self.chat.activity_rows(), [])
        for i in (4, 5):
            self.chat.submit("next")
            self.update("tool_call", toolCallId="repeat", name=f"call_{i}", status="pending")
            self.reply(i, stopReason="end_turn")
        current = self.chat.activity_rows()
        self.update("tool_call_update", toolCallId="repeat", status="completed")
        self.assertEqual(self.chat.activity_rows(), current)
        self.chat.close()
        self.update("tool_call_update", toolCallId="repeat", status="failed")
        self.assertEqual(self.chat.activity_rows(), current)

    def test_bounded_activity_reports_only_given_status_and_never_auth_material(self):
        self.open()
        self.chat.submit("one")
        for number in range(350):
            self.update("tool_call", toolCallId=str(number), name=f"read_{number}", status="completed")
        self.update("tool_call", toolCallId="read", name="review", title="access_token=PRIVATE",
                    **meta(autoReview=True))
        self.reply(3, stopReason="end_turn")
        self.assertTrue(callable(getattr(self.chat, "activity_rows", None)))
        rows = self.chat.activity_rows()
        self.assertLessEqual(len(rows), 128)
        self.assertTrue(all(len(row) <= 384 and row.isprintable() for row in rows))
        self.assertIn("read_349", rows[-2])
        self.assertIn("not reported", rows[-1])
        for hidden in ("PRIVATE", "NOT FOR DISPLAY", "auto-review", "completed", "running"):
            self.assertNotIn(hidden, rows[-1])

    def test_auto_review_is_a_display_indicator_not_an_answer_or_a_permission_rule(self):
        self.open()
        self.chat.submit("edit")
        self.update("tool_call", toolCallId="edit", name="write_file", status="pending",
                    **meta(autoReview={"decision": "escalated", "reason": "PRIVATE"}))
        params = {"sessionId": "chat", "toolCall": {"toolCallId": "edit", "name": "write_file", "args": {}},
                  "options": [{"kind": "allow_once", "optionId": "yes"}, {"kind": "reject_once", "optionId": "no"}],
                  **meta(autoReview={"escalated": True, "reason": "PRIVATE"})}
        request = {"jsonrpc": "2.0", "method": "session/request_permission", "id": 8, "params": params}
        self.chat.receive(request)
        self.assertEqual(len(self.sent), 3)
        self.assertIsNotNone(self.chat.permission)
        self.assertIn("escalated", getattr(self.chat.permission, "review", ""))
        self.assertEqual(json.loads(self.chat.permission.detail), params["toolCall"])
        self.chat.answer(False)
        self.assertEqual(self.sent[-1]["result"]["outcome"]["optionId"], "no")
        self.update("tool_call_update", toolCallId="edit", status="failed")
        self.update("tool_call", toolCallId="read", name="read_file", status="in_progress")
        self.update("tool_call_update", toolCallId="read", status="completed",
                    **meta(autoReview={"decision": "approved", "reason": "PRIVATE"}))
        self.update("tool_call", toolCallId="other", name="search", status="completed",
                    **meta(autoReview={"decision": "PRIVATE"}))
        self.reply(3, stopReason="end_turn")
        first, second, third = self.chat.activity_rows()
        self.assertIn("auto-review: escalated", first)
        self.assertIn("auto-review: approved", second)
        self.assertNotIn("auto-review", third)
        tools = [row for block in self.chat.transcript.blocks if isinstance(block, ToolGroup) for row in block.tools]
        self.assertIn("escalated", tools[0].args_summary)
        self.assertIn("approved", tools[1].summary)
        for hidden in ("PRIVATE", "NOT FOR DISPLAY"):
            self.assertNotIn(hidden, str(self.chat.activity_rows()) + str(tools))
        self.assertEqual(len(self.sent), 4)

    def test_permission_keeps_every_argument_but_not_private_protocol_metadata(self):
        self.open()
        self.chat.submit("review")
        call = {"toolCallId": "edit", "name": "write_file", "args": {"_meta": "part of input"}}
        request = {"jsonrpc": "2.0", "method": "session/request_permission", "id": "ask", "params": {
            "sessionId": "chat", "toolCall": {**call, **meta(autoReview={"status": "escalated"})},
            "options": [{"kind": "allow_once", "optionId": "once"}]}}
        self.chat.receive(request)
        self.assertEqual(json.loads(self.chat.permission.detail), call)
        self.assertIn("escalated", self.chat.permission.review)
        self.chat.receive(request)
        self.assertEqual(len(self.sent), 3)
        self.chat.answer(True)
        self.assertEqual(self.sent[-1]["result"]["outcome"], {"outcome": "selected", "optionId": "once"})

    def test_ambiguous_permission_options_or_reused_pending_request_never_grant(self):
        self.open()
        self.chat.submit("review")
        once = {"kind": "allow_once", "optionId": "yes"}
        call = {"toolCallId": "t", "name": "edit", "args": {}}

        def ask(key, options, tool=call):
            self.chat.receive({"jsonrpc": "2.0", "method": "session/request_permission", "id": key, "params": {
                "sessionId": "chat", "toolCall": tool, "options": options, **meta(autoReview="approved")}})

        for i, options in enumerate(([once, {**once, "optionId": "other"}], [once, {**once, "kind": "reject_once"}],
                                     [{**once, "optionId": " "}], [once, {"optionId": "other", "kind": "unknown"}])):
            ask(i, options)
            self.assertIsNone(self.chat.permission)
            self.assertEqual(self.sent[-1]["result"]["outcome"], {"outcome": "cancelled"})
        ask(10, [once])
        self.assertIsNotNone(self.chat.permission)
        ask(10, [once], {**call, "args": {"different": True}})
        self.chat.answer(True)
        self.assertIsNone(self.chat.permission)
        self.assertEqual([f["result"]["outcome"] for f in self.sent if f.get("id") == 10], [{"outcome": "cancelled"}])


class TurnReadback(NativeSession):
    def test_per_turn_tokens_use_only_the_original_response_and_preserve_real_cache_zeroes(self):
        self.open()
        self.chat.submit("one")
        self.assertTrue(self.chat.steer("guide"))
        self.reply(3, **recording("2-resume")[-1]["result"])
        self.assertTrue(callable(getattr(self.chat.stats, "turn_rows", None)))
        self.assertEqual(self.chat.stats.turn_rows(), ["Turn 1 · running"])
        self.reply(4, stopReason="end_turn", usage={"totalTokens": 777})
        self.chat.submit("two")
        self.reply(5, stopReason="cancelled", usage={"inputTokens": 7, "cachedReadTokens": False},
                   **meta(turnUsage={"totalTokens": 777}))
        self.chat.submit("three")
        self.reply(6, stopReason="end_turn", **meta(turnUsage={"cachedReadTokens": 6, "outputTokens": -5}))
        first, second, third = self.chat.stats.turn_rows()
        for shown in ("Turn 1", "completed", "26,462 total", "2,290 input", "39 output", "24,133 cache read",
                      "0 cache write", "37 thought"):
            self.assertIn(shown, first)
        self.assertIn("interrupted", second)
        self.assertIn("7 input", second)
        self.assertNotIn("cache", second)
        self.assertIn("6 cache read", third)
        self.assertNotIn("output", third)
        for hidden in ("777", "NOT FOR DISPLAY"):
            self.assertNotIn(hidden, str(self.chat.stats.turn_rows()) + self.chat.stats.report())
        self.assertIn("24,139 cache read (2/3 turns)", self.chat.stats.report())

    def test_missing_usage_stays_unknown_and_recent_turns_are_bounded(self):
        self.open()
        for i in range(3, 43):
            self.chat.submit("request")
            self.reply(i, stopReason="end_turn", **meta(turnUsage=True))
        self.assertTrue(callable(getattr(self.chat.stats, "turn_rows", None)))
        rows = self.chat.stats.turn_rows()
        self.assertLessEqual(len(rows), 32)
        self.assertIn("Turn 40", rows[-1])
        self.assertIn("not reported", rows[-1])
        self.assertIn("40 completed", self.chat.stats.report())

    def test_context_is_not_a_turn_counter_and_invalid_values_do_not_replace_it(self):
        self.open()
        self.update("usage_update", used=12, size=200)
        for used, size in ((-1, 12), (1, 0), (2**100, 10), (True, 50), (12, 2**100)):
            self.update("usage_update", used=used, size=size)
            self.assertEqual(self.chat.usage, "12/200 ctx")
        self.assertIn("tokens: not reported", self.chat.stats.report())

    def test_limit_errors_have_static_next_steps_no_private_details_or_retries(self):
        self.callbacks()
        self.open()
        self.update("available_commands_update", availableCommands=[{"name": "compact"}])
        for i, (frame, clue) in enumerate((
            ({"error": {"code": -32603, "message": "Context length exceeded: PRIVATE"}}, "/compact"),
            ({"error": {"code": -32603, "data": {"status": "RESOURCE_EXHAUSTED", "key": "PRIVATE"}}}, "/usage quota"),
            ({"error": {"code": 429, "message": "PRIVATE"}}, "/usage quota"),
            ({"result": {"stopReason": "max_tokens"}}, "shorter"),
            ({"result": {"stopReason": "context_window_exceeded"}}, "/compact"),
            ({"result": {"stopReason": "PRIVATE"}}, "unknown reason"),
        ), 3):
            with self.subTest(case=i):
                self.chat.submit("request")
                self.chat.receive({"jsonrpc": "2.0", "id": i, **frame})
                notice = self.chat.transcript.blocks[-1].text
                self.assertIn(clue, notice)
                self.assertNotIn("PRIVATE", notice)
        self.assertEqual(len(self.sent), 8)
        self.assertFalse(self.synced)
        self.assertEqual(len(self.settled), 6)
        self.assertIn("6 failed", self.chat.stats.report())

    def test_named_account_limits_never_suggest_querying_another_account(self):
        self.chat.named_account, self.chat.checked_version = "work", "1.6.7"
        self.open()
        self.chat.submit("question")
        self.chat.receive({"jsonrpc": "2.0", "id": 3, "error": {"code": -32603, "message": "Quota exceeded PRIVATE"}})
        message = self.chat.transcript.blocks[-1].text
        self.assertIn("quota", message.lower())
        self.assertNotIn("/usage quota", message)
        self.assertNotIn("PRIVATE", message)
        self.assertEqual(len(self.sent), 3)


if __name__ == "__main__":
    unittest.main()
