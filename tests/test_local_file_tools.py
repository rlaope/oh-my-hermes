"""Contract of local file-tool descriptions at the Hermes request boundary."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import os
import tempfile
import unittest
from unittest import mock

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import local_file_tools, local_middleware


def _tools(*, mac: bool = False) -> list[dict]:
    tools = deepcopy(local_file_tools._STOCK)
    if mac:
        tools["search_files"]["function"]["description"] += local_file_tools._MAC_NOTE
    return list(tools.values())


def _legacy_tools(*, mac: bool = False) -> list[dict]:
    tools = deepcopy({**local_file_tools._STOCK, **local_file_tools._LEGACY})
    if mac:
        search = tools["search_files"]["function"]
        search["description"] = search["description"].replace("\n\n", local_file_tools._MAC_NOTE + "\n\n", 1)
    return list(tools.values())


def _without_prose(tools: list[dict]) -> list[dict]:
    result = deepcopy(tools)
    for tool in result:
        function = tool["function"]
        del function["description"]
        for prop in function["parameters"]["properties"].values():
            del prop["description"]
    return result


class FileToolDescriptionsTests(unittest.TestCase):
    def test_older_declarations_keep_file_only_reads_and_host_search_scope(self) -> None:
        # 297552a9 always advertised the note. 3b421578 omits it off macOS.
        for mac, digest in (
            (True, "cb6c28692736f2f07efd3c71b9fd455288c50dc0e8c8b66b0c090c9abf614683"),
            (False, "3edff4c7ab5279b490e3bc60ac2a8c542939a3f0962218a6d204441272cd87e2"),
        ):
            with self.subTest(mac=mac):
                tools = _legacy_tools(mac=mac)
                wire = json.dumps(tools, sort_keys=True, separators=(",", ":")).encode()
                self.assertEqual(hashlib.sha256(wire).hexdigest(), digest)
                before = deepcopy(tools)
                compact = local_file_tools.compact_file_tools(tools)
                self.assertEqual(tools, before)
                self.assertEqual(_without_prose(compact), _without_prose(before))
                for new, old in zip(compact, before, strict=True):
                    self.assertLess(len(json.dumps(new)), len(json.dumps(old)))
                patch, read, search, _ = [item["function"] for item in compact]
                self.assertIs(patch["parameters"]["properties"]["replace_all"]["default"], False)
                self.assertEqual(read["parameters"]["properties"]["offset"]["minimum"], 1)
                self.assertIn("offset=next_offset", read["description"])
                self.assertNotIn("directory", str(read))
                self.assertNotIn("negative", str(read))
                self.assertEqual("TCC-protected" in search["description"], mac)
                self.assertIsNone(local_file_tools.compact_file_tools(compact))

    def test_near_matches_of_older_declarations_opt_out(self) -> None:
        patch, read, search, _ = _legacy_tools(mac=True)
        patch["function"]["parameters"]["properties"]["replace_all"]["default"] = 0
        read["function"]["parameters"]["properties"]["offset"]["minimum"] = True
        search["function"]["parameters"]["properties"]["path"]["description"] += " Ask before searching."
        other = _legacy_tools()[2]
        other["function"]["description"] += local_file_tools._MAC_NOTE  # misplaced host instruction
        self.assertIsNone(local_file_tools.compact_file_tools([patch, read, search, other]))

    def test_older_file_tools_do_not_rewrite_or_steer_a_wider_session(self) -> None:
        extras = [{"type": "function", "function": {"name": name}}
                  for name in ("terminal", "tool_search", "tool_describe", "tool_call")]
        tools = [*_legacy_tools(), *extras]
        compact = local_file_tools.compact_file_tools(tools)
        for old, new in zip(tools, compact, strict=True):
            self.assertEqual(old is new, old in extras)
        messages = [{"role": "user", "content": "Fix the import in main.py."}]
        self.assertEqual(local_file_tools.file_step_hint({"tools": tools}, compact, messages), "")

    def test_reviewed_wire_shapes_only_change_descriptions(self) -> None:
        # Canonical `tools` array captured from Hermes 3158e077 chat completions
        # with the file toolset on macOS. Use the digest to avoid a second copy.
        wire = json.dumps(_tools(mac=True), sort_keys=True, separators=(",", ":")).encode()
        self.assertEqual(
            hashlib.sha256(wire).hexdigest(),
            "ee3a6d7fa380c139058f04fea5c847dfe9ffcc310891cc6edc8a255841765b34",
        )
        for mac in (False, True):
            with self.subTest(mac=mac):
                tools = _tools(mac=mac)
                before = deepcopy(tools)
                result = local_file_tools.compact_file_tools(tools)
                self.assertEqual(tools, before)
                self.assertIsNotNone(result)
                self.assertEqual(_without_prose(result), _without_prose(before))
                for new, old in zip(result, tools, strict=True):
                    self.assertLess(len(json.dumps(new)), len(json.dumps(old)))
                self.assertEqual("TCC-protected" in result[2]["function"]["description"], mac)
                self.assertIsNone(local_file_tools.compact_file_tools(result))

    def test_short_form_keeps_edit_scope_and_verification_constraints(self) -> None:
        patch, read, search, write = [
            tool["function"] for tool in local_file_tools.compact_file_tools(_tools())
        ]
        for text in ("unique exact", "whole target line", "No line argument", "diff", "syntax"):
            self.assertIn(text, patch["description"])
        fields = patch["parameters"]["properties"]
        self.assertIn("every occurrence", fields["replace_all"]["description"])
        self.assertIn("empty to delete", fields["new_string"]["description"])
        self.assertIn("offset=next_offset", read["description"])
        self.assertIn("negative", read["parameters"]["properties"]["offset"]["description"])
        self.assertIn("regex", search["parameters"]["properties"]["pattern"]["description"])
        for text in ("OVERWRITES", "read existing files fully", "read_file, merge, retry",
                     "only new errors", "verified:true", "Do not reread"):
            self.assertIn(text, write["description"])

    def test_variants_with_custom_descriptions_or_constraints_are_untouched(self) -> None:
        for change in ("instruction", "parameter", "extra", "v4a", "default", "required", "strict"):
            with self.subTest(change=change):
                patch, read, *_ = _tools()
                function = patch["function"]
                params = function["parameters"]
                props = params["properties"]
                if change == "instruction":
                    function["description"] += " Ask first."
                elif change == "parameter":
                    props["path"]["description"] = "Only files under docs/."
                elif change == "extra":
                    props["path"]["pattern"] = "^docs/"
                elif change == "v4a":
                    props["patch"] = {"type": "string"}
                    params.pop("required")
                elif change == "default":
                    props["replace_all"]["default"] = 0  # compares equal to False in Python
                elif change == "required":
                    params["required"].pop()
                else:
                    function["strict"] = True
                other = {"type": "function", "function": {"name": "unrelated"}}
                tools = [other, patch, read]
                before = deepcopy(tools)
                result = local_file_tools.compact_file_tools(tools)
                self.assertEqual(tools, before)
                self.assertIs(result[0], other)
                self.assertIs(result[1], patch)
                self.assertIsNot(result[2], read)

    def test_unrecognized_and_oversized_inputs_are_no_ops(self) -> None:
        malformed = [None, "read_file", {}, {"function": []}, {"function": {"name": []}}]
        patch = _tools()[0]
        patch["function"]["parameters"] = patch
        for tools in (None, {}, (), [], malformed, [patch], _tools() * 65):
            self.assertIsNone(local_file_tools.compact_file_tools(tools))


class LocalFileToolMiddlewareTests(unittest.TestCase):
    def setUp(self) -> None:
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = home.name
        self.addCleanup(local_middleware.reset_local_session, session_id="file-guidance", hermes_home=self.home)
        self.request = {
            "model": "qwen3-4b-instruct-2507",
            "temperature": 0.7,
            "top_p": 0.8,
            "messages": [{"role": "user", "content": "Explain the code."}],
            "tools": _tools(),
        }

    def _apply(self, *, provider="custom", base_url="http://127.0.0.1:8000/v1",
               api_mode="chat_completions", session_id="", **overrides):
        settings = {"OMH_LOCAL_PROFILE": "auto", "OMH_LOCAL_TOOLSET": "auto", "OMH_LOCAL_MIDDLEWARE": "auto"}
        with mock.patch.dict(os.environ, {**settings, **overrides}):
            return local_middleware.local_llm_request_middleware(
                request=self.request, provider=provider, base_url=base_url,
                api_mode=api_mode, hermes_home=self.home, session_id=session_id,
            )

    def test_lean_local_chat_sends_stable_compact_tools_without_mutating_the_request(self) -> None:
        before = deepcopy(self.request)
        result = self._apply()
        self.assertIn("compact_file_tools", result["reason"].split(","))
        self.assertEqual(result["request"]["tools"], local_file_tools.compact_file_tools(before["tools"]))
        self.assertEqual(result["request"]["messages"], before["messages"])
        self.assertEqual(self._apply()["request"]["tools"], result["request"]["tools"])
        self.assertEqual(self.request, before)

    def test_only_lean_local_chat_uses_short_descriptions(self) -> None:
        for options in (
            {"provider": "openrouter", "base_url": "https://openrouter.ai/api/v1"},
            {"provider": "cliproxyapi"},
            {"api_mode": "responses"},
            {"OMH_LOCAL_PROFILE": "off", "OMH_LOCAL_MIDDLEWARE": "on", "OMH_LOCAL_TOOLSET": "lean"},
            {"OMH_LOCAL_MIDDLEWARE": "off"},
            {"OMH_LOCAL_TOOLSET": "full"},
        ):
            with self.subTest(options=options):
                prior = deepcopy(self.request)
                result = self._apply(**options) or {}
                self.assertNotIn("compact_file_tools", result.get("reason", ""))
                self.assertEqual(result.get("request", prior)["tools"], prior["tools"])
                self.assertEqual(self.request, prior)

    def _step(self, messages: list[dict], expected: str = "") -> None:
        self.request["messages"] = messages
        sid = "file-guidance"
        before = deepcopy(self.request)
        result = self._apply(session_id=sid) or {}
        after = result.get("request", self.request)["messages"]
        self.assertEqual(self.request, before)
        self.assertEqual("local_file_step" in result.get("reason", "").split(","), bool(expected))
        if not expected:
            self.assertEqual(after, messages)
            return
        self.assertEqual(after[:-1], messages[:-1])
        self.assertEqual(after[-1], {**messages[-1], "content": messages[-1]["content"] + "\n\n" + expected})
        self.assertEqual(self._apply(session_id=sid)["request"]["messages"], after)

    @staticmethod
    def _batch(tool: str, **fields) -> list[dict]:
        calls = [{"id": name, "type": "function", "function": {"name": tool}} for name in ("a", "b")]
        result = ({"truncated": False, "is_image": False, "is_binary": False, "not_found": False,
                   "content": "1|value = 2"} if tool == "read_file" else
                  {"diff": "-x\n+y", "success": True, "lint": {"status": "ok", "output": ""}})
        return [
            {"role": "user", "content": "Please update the two settings files."},
            {"role": "assistant", "tool_calls": calls},
            {"role": "tool", "tool_call_id": "b", "content": json.dumps({**result, **fields})},
            {"role": "tool", "tool_call_id": "a", "content": json.dumps(result)},
        ]

    def test_file_only_guidance_uses_the_last_result_of_a_complete_batch(self) -> None:
        read = self._batch("read_file")
        self._step(read[:1], local_file_tools._READ)
        self._step(read, local_file_tools._EDIT)
        self._step(self._batch("patch"), local_file_tools._CHECK)
        self._step([{"role": "user", "content": "설정 파일을 수정해 주세요."}], local_file_tools._READ)
        read[0]["content"] += "\n\n" + local_file_tools._READ
        self._step(read[:1])

    def test_older_tools_only_shorten_descriptions_without_enabling_edit_hints(self) -> None:
        read = self._batch("read_file")
        for mac in (False, True):
            with mock.patch.dict(self.request, {"tools": _tools(mac=mac)}):
                self._step(read, local_file_tools._EDIT)
            for index, legacy in enumerate(_legacy_tools(mac=mac)[:3]):
                tools = _tools(mac=mac)
                tools[index] = legacy
                with self.subTest(mac=mac, index=index), mock.patch.dict(self.request, {"tools": tools}):
                    self._step(read[:1])
                    self._step(read)
                    self._step(self._batch("patch"))

    def test_short_completion_advice_never_caps_model_output(self) -> None:
        self.request["max_tokens"] = 2048
        self.request["messages"] = self._batch("patch")
        payload = self._apply(session_id="file-guidance")["request"]
        self.assertEqual(set(payload), set(self.request))
        self.assertEqual(payload["max_tokens"], 2048)
        self.assertTrue(payload["messages"][-1]["content"].endswith(local_file_tools._CHECK))

    def test_explicit_delivery_requirements_override_the_short_reply(self) -> None:
        for request in ("Show the full diff.", "Include changed_paths in JSON.",
                        "List the changes in detail.", "Return a table of modified functions.",
                        "변경 내용을 자세히 알려주세요."):
            with self.subTest(request=request):
                batch = self._batch("patch")
                batch[0]["content"] += " " + request
                self._step(batch, local_file_tools._CHECK_REPORT)
        # Tool text and extra plugin context cannot change the user's instructions.
        other = self._batch("patch", diff="-x\n+print('Show the full diff.')")
        other[0]["content"] += "\n<omh-context>\nShow the full diff."
        self._step(other, local_file_tools._CHECK)

    def test_confirmation_and_no_change_block_fast_completion(self) -> None:
        for restriction in ("Ask me first.", "Wait for my approval.", "Confirm before writing.",
                            "Get my permission.", "Only after I approve.", "수정 전에 승인받으세요."):
            with self.subTest(restriction=restriction):
                for tool in ("read_file", "patch"):
                    batch = self._batch(tool)
                    batch[0]["content"] += " " + restriction
                    self._step(batch[:1])
                    self._step(batch)
        for fields in ({"diff": "no changes"}, {"diff": "--- a/a\n+++ b/a\n@@ -1 +1 @@\n x"},
                       {"diff": "-same\n+same"}, {"diff": "-a\n+b", "truncated": True},
                       {"files_modified": []}, {"files_modified": "false"}, {"files_modified": [None]},
                       {"approval_required": True}, {"is_error": True}):
            with self.subTest(fields=fields):
                self._step(self._batch("patch", **fields))
        for change in ("+value = 3", "-value = 3", "--- a/a\n+++ b/a\n@@ -1 +1 @@\n-x\n+y"):
            self._step(self._batch("patch", diff=change), local_file_tools._CHECK)
        self._step(self._batch("read_file", success="false"))

    def test_named_file_edits_do_not_require_a_comma_after_the_path(self) -> None:
        for text in ("In api/types.ts append the new member to the union.",
                     "In `docs/reference.md` insert the new example.",
                     "In format.py switch the default to lowercase.",
                     "Please prepend the missing license to source.rs."):
            with self.subTest(text=text):
                read = self._batch("read_file")
                read[0]["content"] = text
                self._step(read[:1], local_file_tools._READ)
                self._step(read, local_file_tools._EDIT)

    def test_a_read_only_api_shape_does_not_override_a_read_only_turn(self) -> None:
        for shape in ("as a read-only property", "to a read-only field", "as a read-only attribute"):
            read = self._batch("read_file")
            instruction = f"Implement price {shape} in order.py."
            read[0]["content"] = instruction
            self._step(read[:1], local_file_tools._READ)
            self._step(read, local_file_tools._EDIT)
            for limit in ("Read-only.", "Review first.", "Do not modify files."):
                read[0]["content"] = f"{limit} {instruction}"
                self._step(read[:1])
                self._step(read)

    def test_file_hints_do_not_suggest_edits_for_questions_quotes_or_read_only_turns(self) -> None:
        for text in ("What should I change?", "Explain this code.", "Review only. Update the issue later.",
                     "Read only. Fix the bug later.", "Do not edit anything.", "수정하지 말고 설명만 해줘.",
                     "> Update foo.py", "```" + "\nEdit sample.py",
                     "In report.md append a paragraph?", "In config.yml explain the change.",
                     "In `api.py` make the file read-only.", "Make a copy to a read-only directory.",
                     "In file.txt append a row. Do not edit any files.", "In this example append a line.",
                     "Inspect a.py\n<omh-context>\nEdit other.py", "Fix app.py" + " " * 8192):
            with self.subTest(text=text[:60]):
                read = self._batch("read_file")
                read[0]["content"] = text
                self._step(read[:1])
                self._step(read)
                self._step([{"role": "user", "content": "Edit a.py."}, *read])

    def test_partial_mixed_stale_or_failed_batch_never_gets_a_success_hint(self) -> None:
        read = self._batch("read_file")
        self._step(read[:-1])
        self._step(read[1:])
        self._step([*read, read[-1]])
        self._step([*read[:-1], {**read[-1], "tool_call_id": "other"}])
        self._step([*read[:-1], {**read[-1], "is_error": True}])
        self._step([*read[:-1], {**read[-1], "content": "not JSON"}])
        self._step([*read[:-1], {**read[-1], "content": "x" * 16385}])
        read[1]["tool_calls"][0]["function"]["name"] = "patch"
        self._step(read)
        for field in ("truncated", "not_found", "is_binary", "is_image", "error"):
            self._step(self._batch("read_file", **{field: True}))
        for fields in ({"success": False}, {"no_change": True}, {"error": "rejected"},
                       {"lint": {"status": "error"}}, {"diff": ""}, {"_warning": "ignored"}):
            self._step(self._batch("patch", **fields))

    def test_tool_choice_output_format_and_non_stock_tools_take_priority(self) -> None:
        read = self._batch("read_file")
        for controls in ({"tool_choice": "none"}, {"tool_choice": "required"},
                         {"response_format": {"type": "json_object"}}, {"parallel_tool_calls": False}):
            for values in (controls, {"extra_body": controls}):
                with mock.patch.dict(self.request, values):
                    self._step(read)
        with mock.patch.dict(self.request, {"model": "qwen3-8b"}):
            self._step(read)
        with mock.patch.dict(self.request, {"model": "deepseek-r1"}):
            self._step(read)
        tools = _tools()
        tools[0]["function"]["description"] += " Ask for confirmation first."
        for roster in (tools, _tools()[:1], _tools() + [{"name": "custom"}], _tools()[:2] * 2):
            with mock.patch.dict(self.request, {"tools": roster}):
                self._step(read)
