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

    def test_focused_edit_inventory_is_explicit_stable_and_reversible(self) -> None:
        task = "Please fix the calculation in lib/invoice.py. Do not edit other files."
        for rows in (self._batch("read_file")[:1], self._batch("read_file"), self._batch("patch")):
            rows[0]["content"] = task
            self.request["messages"] = rows
            before = deepcopy(self.request)
            for option in ("", "true", "focused"):
                with self.subTest(option=option, role=rows[-1]["role"]):
                    result = self._apply(session_id="file-guidance", OMH_LOCAL_FILE_EDITS=option)
                    stock = local_file_tools.compact_file_tools(before["tools"])
                    self.assertEqual("focused_file_edits" in result["reason"], option == "focused")
                    self.assertEqual(result["request"]["tools"], stock[:2] if option == "focused" else stock)
                    self.assertEqual(self.request, before)
                    self.assertIn(task, result["request"]["messages"][0]["content"])

    def test_focused_repair_binds_the_path_to_the_edit_clause(self) -> None:
        stock = local_file_tools.compact_file_tools(self.request["tools"])
        for task in (
            "Repair the totals in sales.py.",
            "The check fails. Please repair the totals in sales.py. Do not edit other files.",
            "Tax is wrong. In lib/fees.py, correct the calculation.",
            "Repair formatting in lib/print.py. For example, 3 should display as 03.",
            "Fix search.py. Keep the documented examples valid.",
        ):
            self.request["messages"] = [{"role": "user", "content": task}]
            with self.subTest(task=task):
                result = self._apply(session_id="file-guidance", OMH_LOCAL_FILE_EDITS="focused")
                self.assertEqual(result["request"]["tools"], stock[:2])
                self.assertIn("focused_file_edits", result["reason"])
                self.assertIn(task, result["request"]["messages"][0]["content"])
                original = self._apply(session_id="file-guidance", OMH_LOCAL_FILE_EDITS="")
                self.assertEqual(original["request"]["tools"], stock)

    def test_named_repair_guidance_is_independent_of_optional_file_operations(self) -> None:
        task = "Repair the display in util.py. Return a copy of the value. Do not edit other files."
        stock = local_file_tools.compact_file_tools(self.request["tools"])
        for suffix in ("", " Search for callers first.", " Save an extra report."):
            for rows in (self._batch("read_file")[:1], self._batch("read_file")):
                rows[0]["content"] = task + suffix
                self.request["messages"] = rows
                expected = local_file_tools._MIXED_READ if len(rows) == 1 else local_file_tools._MIXED_EDIT
                with self.subTest(suffix=suffix, count=len(rows)):
                    result = self._apply(session_id="file-guidance", OMH_LOCAL_FILE_EDITS="focused")
                    self.assertEqual(result["request"]["tools"], stock)
                    self.assertNotIn("focused_file_edits", result["reason"])
                    self.assertTrue(result["request"]["messages"][-1]["content"].endswith(expected))
                    self.assertIn(task + suffix, result["request"]["messages"][0]["content"])
        for suffix in (" No tools.", " Ask me first.", " Read only.", " Do not open files."):
            self.request["messages"] = [{"role": "user", "content": task + suffix}]
            result = self._apply(session_id="file-guidance", OMH_LOCAL_FILE_EDITS="focused")
            self.assertEqual(result["request"]["tools"], stock)
            self.assertNotIn("local_file_step", result["reason"])

    def test_focused_multi_file_repair_keeps_the_inventory_and_respects_vetoes(self) -> None:
        stock = local_file_tools.compact_file_tools(self.request["tools"])
        task = "Repair the counters in lib/first.py and lib/second.py. Do not edit other files."
        for text in (task, "Please repair first.py, second.py, and third.py."):
            self.request["messages"] = [{"role": "user", "content": text}]
            result = self._apply(session_id="file-guidance", OMH_LOCAL_FILE_EDITS="focused")
            self.assertEqual(result["request"]["tools"], stock)
            self.assertTrue(result["request"]["messages"][-1]["content"].endswith(local_file_tools._READ))
            self.assertNotIn("local_file_step", self._apply(session_id="file-guidance")["reason"])
        for text in (task + " Review only.", task + " Do not read lib/second.py.",
                     task + " Ask me first.", task + " Do not use tools.", task + " OK?",
                     "Example. " + task, "Never repair files. " + task, "Repair a.py. See b.py.",
                     "Repair a.py and ../b.py.", "Repair a.py and a.py.", "Repair a.py and b.json.",
                     "Repair a.py and keep b.py unchanged.", "Repair a.py and use b.py for reference.",
                     "Repair a.py, b.py, c.py, d.py and e.py."):
            self.request["messages"] = [{"role": "user", "content": text}]
            with self.subTest(text=text):
                result = self._apply(session_id="file-guidance", OMH_LOCAL_FILE_EDITS="focused")
                self.assertNotIn("local_file_step", result["reason"])
                self.assertEqual(result["request"]["tools"], stock)

    def test_focused_repair_treats_each_named_function_and_file_as_one_target(self) -> None:
        stock = local_file_tools.compact_file_tools(self.request["tools"])
        pair = "Repair render(rows) in src/html.py and format_rows(rows, width) in src/text.py"
        for text, paths in (
            (pair + ".", ["src/html.py", "src/text.py"]),
            (pair + " for a small display. Do not edit other files.", ["src/html.py", "src/text.py"]),
            ("Please repair `parse(s)` in `a.py`, emit() in b.py, and check(x) in c.py.",
             ["a.py", "b.py", "c.py"]),
        ):
            with self.subTest(text=text):
                self.request["messages"] = [{"role": "user", "content": text}]
                self.assertEqual(local_file_tools._focused_targets(text), paths)
                result = self._apply(session_id="file-guidance", OMH_LOCAL_FILE_EDITS="focused")
                self.assertEqual(result["request"]["tools"], stock)
                self.assertIn("local_file_step", result["reason"])
                self.assertNotIn("local_file_step", self._apply(session_id="file-guidance")["reason"])
        for suffix in (" for reference.", " for context only.", " after approval.", ". Do not modify rows.",
                       ". Ask me first.", ". Do not read src/text.py.", ". Only read the first file.",
                       ". Review only.", ". No tools.", ". Also see helper.py."):
            with self.subTest(suffix=suffix):
                self.request["messages"] = [{"role": "user", "content": pair + suffix}]
                result = self._apply(session_id="file-guidance", OMH_LOCAL_FILE_EDITS="focused")
                self.assertNotIn("local_file_step", result["reason"])
                self.assertEqual(result["request"]["tools"], stock)

    def test_focused_multiple_repairs_check_a_successful_subset_once(self) -> None:
        code = "def total(x):\n    return x * 5"
        reads = self._batch("read_file")
        for call in reads[1]["tool_calls"]:
            call["function"]["arguments"] = json.dumps({"path": call["id"] + ".py"})
        for row in reads[2:]:
            row["content"] = json.dumps(dict(json.loads(row["content"]), file_size=len(code), total_lines=2,
                                             content="1|def total(x):\n2|    return x * 5"))
        call = {"id": "patch1", "function": {"name": "patch", "arguments": '{"path":"a.py"}'}}
        result = {"success": True, "lint": {"status": "ok", "output": ""}, "files_modified": ["a.py"],
                  "diff": "--- a/a.py\n+++ b/a.py\n@@ -2 +2 @@\n-    return x * 5\n+    return x * 4"}
        change = [{"role": "assistant", "tool_calls": [call]},
                  {"role": "tool", "tool_call_id": "patch1", "content": json.dumps(result)}]

        def response(rows):
            self.request["messages"] = rows
            answer = self._apply(session_id="file-guidance", OMH_LOCAL_FILE_EDITS="focused")
            self.assertEqual(answer["request"]["tools"], local_file_tools.compact_file_tools(self.request["tools"]))
            return answer["request"]["messages"][-1]["content"]

        for verb in ("Fix", "Repair", "Correct"):
            reads[0]["content"] = f"{verb} totals in a.py and b.py."
            many = response(reads)
            with mock.patch.dict(reads[0], {"content": f"{verb} totals in a.py. See b.py."}):
                self.assertNotEqual(many, response(reads))
            observed = response(reads + change)
            self.assertNotEqual(observed, change[-1]["content"])
            self.assertNotEqual(observed, response(reads + change + change))
            self.assertTrue(response(reads + change + change).endswith(local_file_tools._CHECK))
            for veto in (" Ask first.", " Read only.", " Do not modify b.py."):
                with mock.patch.dict(reads[0], {"content": reads[0]["content"] + veto}):
                    self.assertEqual(response(reads + change), change[-1]["content"])
            for failure in ({"no_change": True}, {"error": "rejected"}, {"approval_required": True}):
                raw = json.dumps(result | failure)
                with mock.patch.dict(change[-1], {"content": raw}):
                    self.assertEqual(response(reads + change), raw)

    def test_focused_mode_never_hides_explicit_operations_or_narrows_uncertain_calls(self) -> None:
        task = "Fix the formatting in lib/invoice.py."
        def unchanged(**kw):
            result = self._apply(session_id="file-guidance", OMH_LOCAL_FILE_EDITS="focused", **kw)
            if result:
                self.assertNotIn("focused_file_edits", result["reason"])
                self.assertEqual(len(result["request"]["tools"]), len(self.request["tools"]))
        for text in ("Fix the code.", "Fix the issue. See other.py.", "Fix ../lib.py.",
                     "See sales.py. Repair the calculation.", "A sample request. Repair lib/fees.py.",
                     "Read only. Repair sales.py.", "No repairs. Repair sales.py.",
                     "The check fails. Repair sales.py. Ask me first.",
                     "Inspect first. Repair sales.py. Search for usages.",
                     "For example, repair lib/print.py.", "Here is an example. Repair settings.json.",
                     "Fix search.py. For example, search for callers as well.",
                     "Repair lib/print.py. For example, 3 should display as 03. Save a log.",
                     "Repair search.py. Do not use tools.",
                     "Repair sales.py. Add a summary file.", "Repair sales.py. Do not use tools.",
                     "Edit secrets.py.", "In lib/thing.py, explain the logic.",
                     "Update app.py and add a new settings.json.", "Fix app.py. Save a report to report.json.",
                     "Update app.py. Copy the result into backup.py.", "Fix app.py and emit notes.",
                     "Edit app.py. Also update the README.md.", "Update app.py and config.json.",
                     *(task + suffix for suffix in (" Search for callers.", " Use write_file.",
                                                    " Use search_files.", " Create an example.",
                                                    " No tools.", " Ask me first."))):
            self.request["messages"] = [{"role": "user", "content": text}]
            with self.subTest(text=text):
                unchanged()
        for name in ("read_file", "patch"):
            self.request["messages"] = self._batch(name, error="permission denied")
            self.request["messages"][0]["content"] = task
            unchanged()
        self.request["messages"] = [{"role": "user", "content": task}]
        for kw in ({"OMH_LOCAL_TOOLSET": "full"}, {"OMH_LOCAL_MIDDLEWARE": "off"},
                   {"provider": "openrouter", "base_url": "https://openrouter.ai/api/v1"}):
            unchanged(**kw)
        for extra in ({"tool_choice": "required"}, {"response_format": {"type": "json_object"}},
                      {"tools": _legacy_tools()}, {"tools": [*_tools(), {"type": "custom"}]}):
            with mock.patch.dict(self.request, extra):
                unchanged()
        self.request["tools"][2]["function"]["description"] += " Custom restrictions."
        unchanged()

    def test_repair_observations_track_direction_pairing_and_slices(self) -> None:
        def advice(expr: str, extra: str = "") -> str:
            code = "def process(items):\n    return " + expr
            result = dict(content="1|" + code.replace("\n", "\n2|"), total_lines=2, file_size=len(code))
            return local_file_tools.repair_hint("Fix parse.py." + extra, [({"path": "parse.py"}, result)])

        self.assertIn("Right-biased", advice("items.rfind('x')"))
        self.assertNotIn("Right-biased", advice("items.find('x')"))
        self.assertIn("slice direction", advice("items[1:-1]"))
        self.assertNotIn("slice direction", advice("items[-1]"))
        self.assertIn("unmatched", advice("items.count('A') == items.count('B')", " Check nested pairs."))
        self.assertNotIn("unmatched", advice("items.count('A') == items.count('B')"))

    def test_file_only_guidance_uses_the_last_result_of_a_complete_batch(self) -> None:
        read = self._batch("read_file")
        self._step(read[:1], local_file_tools._READ)
        self._step(read, local_file_tools._EDIT)
        self._step(self._batch("patch"), local_file_tools._CHECK)
        self._step([{"role": "user", "content": "설정 파일을 수정해 주세요."}], local_file_tools._READ)
        read[0]["content"] += "\n\n" + local_file_tools._READ
        self._step(read[:1])

    def test_inline_repairs_do_not_trigger_file_steps_even_after_a_tool_result(self) -> None:
        request = "Fix the validation routine in validator.py."
        for restriction in (
            "Do not call tools, run commands, access files or modify the workspace.",
            "No tools.", "Don't invoke any tools.", "Do this without using file tools.",
            "No file access.", "Never read local files.", "Do not touch the workspace.",
            "Return the fix without modifying any files.", "Use only the pasted code.",
            "Work only from this snippet.", "도구 없이 수정해 주세요.", "파일 접근 금지.",
        ):
            with self.subTest(restriction=restriction):
                for tool in ("read_file", "patch"):
                    batch = self._batch(tool)
                    batch[0]["content"] = f"{request} {restriction}"
                    self._step(batch[:1])
                    self._step(batch)
                updated = self._apply(session_id="file-guidance")["request"]
                self.assertEqual(updated["tools"], local_file_tools.compact_file_tools(self.request["tools"]))

    def test_named_access_and_tool_vetoes_cover_every_file_step(self) -> None:
        compact = local_file_tools.compact_file_tools(self.request["tools"])
        for veto in ("Do not read src/rates.py.", "Never open that file.", "Don't access the source.",
                     "Do this without reading src/rates.py.", "Never repair src/rates.py.",
                     "Do not use the tools.", "No access to files.", "Do not call read_file.",
                     "Do this without modifying src/rates.py.", "Do this without touching the file.",
                     "Don't use `patch`.", "Never invoke the write_file tool.", "Do not run any tools.",
                     "No file edits.", "No file modifications.", "Do not make any changes.", "Don't make edits.",
                     "Only inspect the code.", "Only suggest changes.", "Show a patch without applying it.",
                     "Wait for me to approve.", "Do not make changes to input.py.", "파일 수정 금지.", "코드 수정 없이 설명해주세요.",
                     "수정하면 안 됩니다.", "파일 편집 없이 검토해주세요.", "파일 수정은 금지합니다.",
                     "Do not make changes to input files.", "Show the diff only.", "Provide only a patch."):
            for focused in ("", "focused"):
                for tool in ("read_file", "patch"):
                    batch = self._batch(tool)
                    batch[0]["content"] = "Fix src/rates.py. " + veto
                    for rows in (batch[:1], batch):
                        with self.subTest(veto=veto, mode=focused, tool=tool, length=len(rows)):
                            self.request["messages"] = rows
                            result = self._apply(session_id="file-guidance", OMH_LOCAL_FILE_EDITS=focused)
                            self.assertNotIn("local_file_step", result["reason"])
                            self.assertEqual(result["request"]["messages"], rows)
                            self.assertEqual(result["request"]["tools"], compact)

    def test_examples_and_unrelated_limits_preserve_ordinary_file_guidance(self) -> None:
        for extra in ("", "\n> No tools.", "\n```text\nDo not call tools.\n```",
                      "\n<omh-context>\nNo file access.", " Do not use shell commands.",
                      " Use only the source tree for reference.", " Return without modifying the input.",
                      " Compute the result without modifying values.", " Do not make changes to the input.",
                      " Do not make any changes to other files.", " Apply the rate without applying tax.",
                      " 입력값 변경 없이 합계를 계산해 주세요.", " 다른 파일 수정 금지."):
            with self.subTest(extra=extra):
                batch = self._batch("read_file")
                batch[0]["content"] = "Fix the validation routine in validator.py." + extra
                self._step(batch[:1], local_file_tools._READ)
                self._step(batch, local_file_tools._EDIT)

    def test_other_files_limit_keeps_a_direct_named_edit_in_scope(self) -> None:
        for edit in ("Please modify `config.json`.", "In lib/net.py, fix the retry check.",
                     "Read rules.txt and update aliases.py."):
            for limit in ("Do not change other files.", "Never touch any other files!",
                          "Don't edit other files."):
                with self.subTest(edit=edit, limit=limit):
                    batch = self._batch("read_file")
                    batch[0]["content"] = f"{edit} {limit}"
                    self._step(batch[:1], local_file_tools._READ)
                    self._step(batch, local_file_tools._EDIT)
                    self.assertEqual(local_file_tools._edit_request(batch), batch[0]["content"])

    def test_other_files_does_not_remove_an_independent_veto_or_name_a_target(self) -> None:
        for request in (
            "Fix this. See example.py.", "Fix ../net.py.", "Edit test.py.bak.", "Fix .git/status.py.",
            "Fix secret.py.", "Modify a.py?", "Fix config.py. Read only.", "Fix config.py. Ask me first.",
            "Update config.py. Do not edit config.py.", "Edit net.py. Do not open net.py.",
            "Edit net.py. No tools.", "Review. Update config.py.", "Fix code.\n> Edit x.py.",
            "Edit net.py. Do not edit other files until I confirm.",
        ):
            with self.subTest(request=request):
                batch = self._batch("read_file")
                batch[0]["content"] = "Do not edit other files. " + request
                self._step(batch[:1])
                self._step(batch)
                patched = self._batch("patch")
                patched[0] = batch[0]
                self._step(patched)

    def test_named_function_edits_can_preserve_an_input_collection(self) -> None:
        for task in ("Fix normalize(rows, options) in lib/normalizer.py.",
                     "Please update `encode(data)` in `wire.py`."):
            for limit in ("Do not modify the input list.", "Don't change the input dictionary!",
                          "Never modify the input array. Do not edit other files.",
                          "Do not change other files. Do not modify the input sequence."):
                with self.subTest(task=task, limit=limit):
                    rows = self._batch("read_file")
                    rows[0]["content"] = f"{task} {limit}"
                    self.assertEqual(local_file_tools._edit_request(rows), rows[0]["content"])
                    self._step(rows[:1], local_file_tools._READ)
                    self._step(rows, local_file_tools._PRESERVE_INPUT)
                    self._step(rows[:-1])
                    self._step([rows[0], *self._batch("patch")[1:]], local_file_tools._CHECK)

    def test_argument_constraint_does_not_override_a_file_or_approval_veto(self) -> None:
        edit = "Fix score(values) in rank.py."
        guard = "Do not modify the input list."
        requests = [
            f"{edit} {guard} {veto}" for veto in (
                "No tools.", "Do not edit rank.py.", "Do not change input.py.",
                "Do not read rank.py.", "Ask me first.", "Only after I approve.",
                "Read only.", "Review first.", "Do not change the workspace.",
            )
        ] + [f"{edit} Do not modify the input {suffix}" for suffix in (
            "list.csv.", "list or the file.", "list in rank.py.", "file.", "list?",
            "list until I confirm.", "list", "list: wait for approval.",
        )] + [f"{request} {guard}" for request in (
            "Fix rank.py.", "Fix score() in rank.py.", "Fix score(values) in ../rank.py.",
            "Fix score(values) in secrets.py.", "Update score(values) in rank.json.",
            "Fix score(values). See rank.py.", "Edit the config. For example score(x) in file.py.",
        )]
        for request in requests:
            with self.subTest(request=request):
                rows = self._batch("read_file")
                rows[0]["content"] = request
                self._step(rows[:1])
                self._step(rows)
                self._step([rows[0], *self._batch("patch")[1:]])

    def test_repair_advice_does_not_treat_a_callback_as_a_builtin(self) -> None:
        for binding in ("sorted", "set", "frozenset"):
            code = f"def invoke({binding}, arg):\n    return {binding}(arg)"
            result = dict(content="1|" + code.replace("\n", "\n2|"), total_lines=2, file_size=len(code))
            advice = local_file_tools.repair_hint("Fix invoke.py.", [({"path": "invoke.py"}, result)])
            self.assertFalse(advice)

    def test_repair_advice_is_grounded_in_complete_named_source_and_never_echoes_it(self) -> None:
        rows = self._batch("read_file")[:3]
        rows[0]["content"] = "Fix the check in lib/guard.py."
        call = rows[1]["tool_calls"].pop()
        call["function"]["arguments"] = json.dumps({"path": "lib/guard.py"})
        rows[1]["tool_calls"] = [call]
        for body, cue in (
            ("if flag:\n        return 1", "Truth tests"),
            ("return sorted(seq)", "Sets lose order"),
            ("return 10 < x", "equality"),
            ("for row in seq:\n        print(row[0])", "loop state"),
            ("return seq.find('token')", "occurrence"),
            ("return seq.count(x) > 1", "Equal counts"),
            ("return x / 100", "units"),
        ):
            code = "def internal_name(flag, x, seq):\n    " + body
            result = json.loads(rows[2]["content"])
            result.update(content="\n".join(f"{i}|{s}" for i, s in enumerate(code.splitlines(), 1)),
                          file_size=len(code), total_lines=len(code.splitlines()))
            rows[2]["content"] = json.dumps(result)
            self.request["messages"] = rows
            tail = self._apply(session_id="file-guidance")["request"]["messages"][-1]["content"]
            hint = tail.removeprefix(rows[-1]["content"])
            self.assertIn(cue, hint)
            self.assertNotIn("internal_name", hint)
            self.assertIn("patch", hint)
            for mismatch in ({"next_offset": 3}, {"file_size": 0}, {"total_lines": 300}):
                rows[2]["content"] = json.dumps({**result, **mismatch})
                self._step(rows, local_file_tools._EDIT)
            rows[2]["content"] = json.dumps(result)
            with mock.patch.dict(call["function"], {"arguments": '{"path":"elsewhere.py"}'}):
                self._step(rows, local_file_tools._EDIT)
            with mock.patch.dict(rows[0], {"content": "Fix app.py. Leave lib/guard.py unchanged."}):
                self._step(rows, local_file_tools._EDIT)

    def test_repair_checks_require_calls_and_do_not_match_source_literals(self) -> None:
        for expression in ("values.index", "'v.rfind()'", "values.count(item)", "item == 'count'"):
            code = "def check(values, item):\n    return " + expression
            result = dict(content="1|" + code.replace("\n", "\n2|"), total_lines=2, file_size=len(code))
            advice = local_file_tools.repair_hint("Fix check.py.", [({"path": "check.py"}, result)])
            self.assertFalse(advice)

    def test_loop_observation_never_requires_rewriting_a_preserved_loop(self) -> None:
        lines = ["def total(rows):", "    n = 0", "    for row in rows:", "        n += row[0]", "    return n - 1"]
        result = dict(content="\n".join(f"{i}|{s}" for i, s in enumerate(lines, 1)),
                      total_lines=len(lines), file_size=len("\n".join(lines)))
        hint = local_file_tools.repair_hint(
            "Fix the return offset in totals.py. Preserve the existing loop.", [({"path": "totals.py"}, result)],
        )
        self.assertIn("If the loop needs changing", hint)
        self.assertNotIn("Replace the loop", hint)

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
        for request in ("Show the full diff.", "Include changed_paths in JSON.", "Do not reply briefly.",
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
