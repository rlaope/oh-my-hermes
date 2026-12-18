"""Only complete assistant actions count, and only unchanged observations repeat."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

_TESTS = str(Path(__file__).resolve().parent)
if _TESTS not in sys.path:
    sys.path.insert(0, _TESTS)

from _local_package import load_local_package  # noqa: E402

load_local_package()

from omh.plugin_bundle.omh import local_long_horizon as guards  # noqa: E402
from omh.plugin_bundle.omh import local_middleware as middleware  # noqa: E402

_READ = {"name": "read_file", "arguments": {"path": "example.py"}}
_TAG = "<tool_call>" + json.dumps(_READ) + "</tool_call>"
_XML = "<function=read_file><parameter=path>example.py</parameter></function>"
_TOOLS = [{"type": "function", "function": {"name": n}} for n in ("read_file", "search_files")]


class LocalToolIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.sid = "local-integrity"
        self.home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, OMH_LOCAL_MIDDLEWARE="auto", OMH_LOCAL_PROFILE="auto"))
        self.addCleanup(middleware.reset_local_session, session_id=self.sid, hermes_home=self.home)

    def respond(self, result, **overrides):
        call = Mock(return_value=result)
        out = middleware.local_llm_execution_middleware(
            request={"model": "qwen3:8b", "tools": _TOOLS, **overrides}, provider="vllm",
            next_call=call, hermes_home=self.home, session_id=self.sid,
        )
        call.assert_called_once_with()
        return out

    def test_interrupted_or_refused_text_is_never_promoted(self):
        for field, value in (("finish_reason", "length"), ("finish_reason", "content_filter"),
                             ("finish_reason", "error"), ("stop_reason", "max_tokens"),
                             ("error", "failed"), ("refusal", "refused"), ("status", "incomplete"),
                             ("status", "error"), ("status", "in_progress")):
            for location in ("response", "choice", "message"):
                with self.subTest(field=field, value=value, location=location):
                    msg = {"content": _TAG}
                    choice = {"message": msg}
                    result = {"choices": [choice]}
                    {"response": result, "choice": choice, "message": msg}[location][field] = value
                    before = deepcopy(result)
                    self.assertEqual(self.respond(result), before)
                    obj = SimpleNamespace(**msg)
                    alt = SimpleNamespace(**{**choice, "message": obj})
                    envelope = SimpleNamespace(**{**result, "choices": [alt]})
                    self.respond(envelope)
                    self.assertFalse(hasattr(obj, "tool_calls"))
                    self.assertEqual(obj.content, _TAG)

    def test_caller_controls_and_native_calls_take_priority(self):
        for control in (
            {"tool_choice": "none"}, {"extra_body": {"tool_choice": "none"}},
            {"tool_choice": {"type": "function", "function": {"name": "search_files"}}},
            {"response_format": {"type": "json_schema"}}, {"tools": []},
        ):
            with self.subTest(control=control):
                reply = {"assistant_message": {"content": _TAG}}
                self.assertEqual(self.respond(deepcopy(reply), **control), reply)
        for field in ("tool_calls", "function_call"):
            msg = {"content": _TAG, field: [_READ] if field == "tool_calls" else _READ}
            self.assertEqual(self.respond({"assistant_message": deepcopy(msg)})["assistant_message"], msg)
        multi = {"assistant_message": {"content": _TAG + _TAG}}
        self.assertEqual(self.respond(deepcopy(multi), parallel_tool_calls=False), multi)
        allowed = {"type": "function", "function": {"name": "read_file"}}
        result = self.respond(deepcopy(multi), tool_choice=allowed)
        self.assertEqual(len(result["assistant_message"]["tool_calls"]), 2)

    def test_local_deepseek_recovers_complete_dsml_batches_only(self):
        model = "deepseek-v4-1-flash-1017-uncensored"
        param = '<|DSML|parameter name="path" string="true"> 123 </|DSML|parameter>'
        limit = '<|DSML|parameter name="limit" string="false">7</|DSML|parameter>'
        call = '<|DSML|invoke name="read_file">' + param + limit + '</|DSML|invoke>'
        envelope = "<|DSML|tool_calls>\n" + call + "\n</|DSML|tool_calls>"
        pair = envelope.replace(call, call + call)
        for text in (pair, pair.replace("|DSML|", "｜DSML｜ ")):
            msg = self.respond({"assistant_message": {"content": text}}, model=model)["assistant_message"]
            self.assertIsNone(msg["content"])
            self.assertEqual(len(msg["tool_calls"]), 2)
            self.assertEqual(len({item["id"] for item in msg["tool_calls"]}), 2)
            for item in msg["tool_calls"]:
                self.assertEqual(item["function"]["name"], "read_file")
                self.assertEqual(json.loads(item["function"]["arguments"]), {"path": " 123 ", "limit": 7})

        for text in (
            envelope[:-1], "Example: " + envelope, envelope + " suffix", "<think>" + envelope + "</think>",
            envelope.replace(call, call + call.replace("read_file", "unknown")),
            envelope.replace(call, call + call[:-2]), envelope.replace(param, param + param),
            envelope.replace(limit, "stray"), envelope.replace(">7<", ">bad<"),
            envelope.replace(">7<", ">NaN<"), envelope.replace(">7<", '> {"x":1,"x":2} <'),
            envelope.replace('name="read_file"', 'name="_i" string="true"'),
        ):
            with self.subTest(text=text):
                reply = {"assistant_message": {"content": text}}
                self.assertEqual(self.respond(deepcopy(reply), model=model), reply)
        for overrides in ({"model": "qwen3:8b"}, {"tool_choice": "none"}, {"parallel_tool_calls": False},
                          {"response_format": {"type": "json_schema"}},
                          {"tool_choice": {"type": "function", "function": {"name": "search_files"}}}):
            reply = {"assistant_message": {"content": pair}}
            self.assertEqual(self.respond(deepcopy(reply), **{"model": model, **overrides}), reply)
        for fields in ({"tool_calls": [_READ]}, {"refusal": "no"}, {"finish_reason": "length"}):
            reply = {"assistant_message": {"content": envelope, **fields}}
            self.assertEqual(self.respond(deepcopy(reply), model=model), reply)

    def test_mixed_or_incomplete_batches_and_quoted_examples_are_inert(self):
        for content in (
            "Example: " + _TAG, _TAG + " was an example.", "~~~xml\n" + _XML + "\n~~~",
            "```xml\n" + _TAG + "\n```", _XML + " same as above",
            _TAG + _TAG.replace("read_file", "unlisted"), _TAG + "<tool_call>{",
            _TAG + "<tool_call>invalid</tool_call>", _XML + _XML.replace("read_file", "unlisted"),
            _XML.replace("</function>", "<parameter=path>other</parameter></function>"),
            _XML.replace("</function>", "unfinished</function>"),
            _XML + '<invoke name="read_file"></invoke>',
            json.dumps({**_READ, "parameters": {}}),
            json.dumps({**_READ, "calls": [_READ]}),
            json.dumps({"calls": [_READ, {"name": "read_file"}]}),
            json.dumps({"calls": [_READ, {"name": "unlisted", "arguments": {}}]}),
        ):
            with self.subTest(content=content):
                self.assertEqual(middleware.extract_leaked_tool_calls(content, {"read_file"}), ([], content))

    def test_native_object_and_complete_json_batch_remain_supported(self):
        obj = SimpleNamespace(content=_TAG)
        self.respond(SimpleNamespace(choices=[SimpleNamespace(message=obj, finish_reason="stop")]))
        self.assertEqual(obj.tool_calls[0].function.name, "read_file")
        self.assertIsNone(obj.content)
        batch = json.dumps({"calls": [_READ, _READ]})
        out = self.respond({"assistant_message": {"content": f"<think>{batch}</think>{batch}"}})
        msg = out["assistant_message"]
        self.assertEqual(msg["content"], f"<think>{batch}</think>")
        self.assertEqual(len({c["id"] for c in msg["tool_calls"]}), 2)

    def test_immutable_or_ambiguous_response_stays_inert(self):
        class FixedMessage:
            __slots__ = ("content",)

        obj = FixedMessage()
        obj.content = _TAG
        self.respond(SimpleNamespace(choices=[SimpleNamespace(message=obj)]))
        self.assertEqual(obj.content, _TAG)
        many = {"assistant_message": {"content": _TAG}, "choices": [{}, {}]}
        self.assertEqual(self.respond(deepcopy(many)), many)

    def test_plain_text_skips_tool_scan_and_valid_json_skips_repair(self):
        with patch.object(middleware, "_declared_tool_names", side_effect=AssertionError), \
                patch.object(middleware, "_think_spans", side_effect=AssertionError):
            text = "Your file is ready. " * 10000
            reply = {"choices": [{"message": {"content": text}}]}
            self.assertIs(self.respond(reply), reply)
            self.assertEqual(middleware.extract_leaked_tool_calls(text, {"read_file"}), ([], text))
        with patch.object(middleware, "_strip_trailing_commas_outside_strings", side_effect=AssertionError):
            self.assertEqual(middleware.repair_json_text(json.dumps(_READ)), _READ)

    def test_schema_count_skipped_only_when_pressure_already_known(self):
        req = {"model": "devstral", "temperature": 0.2, "top_p": 0.9, "tools": _TOOLS,
               "messages": [{"role": "user", "content": "x" * (32768 * 3 + 1)}]}
        def prepare():
            return middleware.local_llm_request_middleware(
                request=req, provider="vllm", session_id=self.sid, hermes_home=self.home,
            )
        with patch.object(middleware, "_tools_chars", side_effect=AssertionError):
            self.assertIn("75%", prepare()["request"]["messages"][-1]["content"])
        req["messages"][0]["content"] = "x" * (32768 * 3)
        self.assertIn("75%", prepare()["request"]["messages"][-1]["content"])
        req["tools"] = []
        self.assertIsNone(prepare())

    def record(self, name="read_file", args=None, result="a", **kwargs):
        return guards.record_local_tool_outcome(self.sid, name, args or {"path": "x.py"}, result, **kwargs)

    def test_read_progress_and_distinct_paths_do_not_trigger_repeat_warnings(self):
        for name in ("read_file", "search_files"):
            for value in ("a", "b", "a", "c"):
                self.assertEqual(self.record(name, result=value)["repeat_count"], 1)
            self.assertEqual(self.record(name, result="c")["repeat_count"], 2)
            self.assertTrue(self.record(name, result="c")["loop_detected"])
        for name, key in (("read_file", "path"), ("search_files", "pattern"), ("terminal", "command")):
            for width in (1, 2, 3):
                self.assertEqual(self.record(name, {key: "a" + " " * width + "b"})["repeat_count"], 1)
        self.assertIsNone(guards.build_long_horizon_guidance(self.sid))

    def test_turn_boundary_keeps_failed_test_but_clears_earlier_repeats(self):
        self.record("terminal", {"command": "pytest"}, "exit_code: 1")
        self.record()
        self.record()
        self.record("patch", is_error=True)
        self.assertTrue(self.record()["loop_detected"])
        note = guards.build_long_horizon_guidance(self.sid, turn_calls=0)
        self.assertIn("test run failed", note)
        self.assertNotIn("read_file", note)
        self.assertEqual(self.record()["repeat_count"], 1)
        guards.check_false_completion(self.sid, "More work remains")
        self.assertEqual(self.record()["repeat_count"], 1)

    def test_large_tool_inputs_are_not_retained_in_loop_state(self):
        self.record("terminal", {"command": "private-value" * 10000}, "private-output")
        self.assertNotIn("private-", repr(guards._SESSIONS[self.sid]))
        state = self.record("terminal", {"command": "pytest"}, "exit_code: " + "9" * 5000)
        self.assertTrue(state["last_test_failed"])

    def test_provider_transition_drops_local_guard_state(self):
        def mark(provider):
            middleware.local_llm_request_middleware(
                request={"model": "custom", "messages": []}, provider=provider,
                session_id=self.sid, hermes_home=self.home,
            )

        mark("vllm")
        self.record("terminal", {"command": "pytest"}, "exit_code: 1")
        for _ in range(3):
            self.record()
        self.assertIsNotNone(guards.build_long_horizon_guidance(self.sid))
        mark("openrouter")
        self.assertFalse(middleware.is_local_session_active(self.sid))
        mark("vllm")
        self.assertTrue(middleware.is_local_session_active(self.sid))
        self.assertIsNone(guards.build_long_horizon_guidance(self.sid))
