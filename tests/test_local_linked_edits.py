"""Local edit guidance must be justified by the current read and patch results."""

from __future__ import annotations

from copy import deepcopy
from difflib import unified_diff
import json
import unittest

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import awareness, local_file_tools as tools


def _batch(name: str, records: list[tuple[dict, dict]]) -> list[dict]:
    calls, replies = [], []
    for index, (arguments, result) in enumerate(records):
        ident = f"{name}_{index}"
        calls.append({"id": ident, "type": "function",
                      "function": {"name": name, "arguments": json.dumps(arguments)}})
        replies.append({"role": "tool", "tool_call_id": ident, "content": json.dumps(result)})
    # Parallel calls may finish in the opposite order.
    return [{"role": "assistant", "content": "", "tool_calls": calls}, *reversed(replies)]


def _read(instruction: str, *sources: tuple[str, str]) -> list[dict]:
    records = []
    for path, source in sources:
        lines = source.splitlines()
        records.append(({"path": path}, {
            "content": "\n".join(f"{i}|{line}" for i, line in enumerate(lines, 1)),
            "total_lines": len(lines), "file_size": len(source.encode()),
            "truncated": False, "is_binary": False, "is_image": False, "not_found": False,
        }))
    return [{"role": "user", "content": instruction}, *_batch("read_file", records)]


def _patch(*changes: tuple[str, str, str]) -> list[dict]:
    records = []
    for path, old, new in changes:
        absolute = "/work/" + path
        # Hermes returns absolute paths and pads changed lines in the unified diff.
        lines = unified_diff(old.splitlines(), new.splitlines(), "a/" + absolute, "b/" + absolute, lineterm="")
        diff = "\n".join(
            line.ljust(60) if line.startswith(("+", "-")) and not line.startswith(("+++", "---")) else line
            for line in lines
        )
        records.append(({"path": path, "old_string": old, "new_string": new}, {
            "success": True, "diff": diff + "\n", "files_modified": [absolute],
            "resolved_path": absolute, "lint": {"status": "ok", "output": ""},
        }))
    return _batch("patch", records)


_BIND = "In scale.py add ceil to the existing math import and use ceil(x) for the upper bound."
_MATH = "from math import floor\n\n# límite\ndef bounds(x):\n    return floor(x), int(x)\n"
_MEMBER = ("Change Sensor.level to a read-only property using @property in sensors.py. "
           "In panel.py remove the call parentheses for that property only.")
_SENSOR = "class Sensor:\n    def level(self):\n        return 3\n"
_PANEL = ("from sensors import Sensor as Gauge\n\ndef draw(probe: Gauge, mixer):\n"
          "    return probe.level(), mixer.level()\n")
_CAPTURE = ("Change the capture in labels.py to a group named zone, "
            "then update group(1) in reader.py to use the name 'zone'.")
_PATTERN = "import re\nLABEL = re.compile(r'Z-([A-Z]+)')\n"
_READER = ("from labels import LABEL as tag\n\ndef parse(text):\n"
           "    found = tag.search(text)\n    return found.group(1)\n")


class LinkedEditTests(unittest.TestCase):
    def hint(self, messages: list[dict]) -> str:
        request = {"messages": messages, "tools": deepcopy(list(tools._STOCK.values()))}
        before = deepcopy(request)
        result = tools.file_step_hint(request, tools.compact_file_tools(request["tools"]), messages)
        self.assertEqual(request, before)
        return result

    def test_import_and_use_are_distinct_even_in_one_file(self) -> None:
        read = _read(_BIND, ("scale.py", _MATH))
        hint = self.hint(read)
        for part in ("scale.py", "from math import floor", "ceil"):
            self.assertIn(part, hint)
        use = ("scale.py", _MATH, _MATH.replace("int(x)", "ceil(x)"))
        self.assertIn("from math import", self.hint(read + _patch(use)))
        bind = ("scale.py", _MATH, _MATH.replace("import floor", "import floor, ceil"))
        self.assertIn("ceil", self.hint(read + _patch(bind)))
        both = ("scale.py", _MATH, use[2].replace("import floor", "import floor, ceil"))
        self.assertEqual(self.hint(read + _patch(both)), tools._CHECK)
        self.assertEqual(self.hint(read + _patch(bind, ("scale.py", bind[2], both[2]))), tools._CHECK)

    def test_only_observed_code_on_the_requested_path_counts(self) -> None:
        read = _read(_BIND, ("scale.py", _MATH))
        added = _MATH.replace("int(x)", "ceil(x)")
        for extra in ("# from math import ceil", "example = 'from math import ceil'"):
            patch = _patch(("scale.py", _MATH, added + extra))
            # The intended replacement can differ from the host's returned diff.
            patch[0]["tool_calls"][0]["function"]["arguments"] = json.dumps({
                "path": "scale.py", "old_string": _MATH,
                "new_string": added.replace("import floor", "import floor, ceil"),
            })
            self.assertIn("from math import", self.hint(read + patch))
        other = ("other.py", _MATH, _MATH.replace("import floor", "import floor, ceil"))
        self.assertIn("from math import", self.hint(read + _patch(("scale.py", _MATH, added), other)))
        malformed = _patch(("scale.py", _MATH, added))
        malformed[0]["tool_calls"][0]["function"]["arguments"] = "{"
        self.assertEqual(self.hint(read + malformed), tools._CHECK)

    def test_property_follows_import_alias_and_only_the_typed_receiver(self) -> None:
        read = _read(_MEMBER, ("sensors.py", _SENSOR), ("panel.py", _PANEL))
        hint = self.hint(read)
        for part in ("sensors.py", "panel.py", "@property", "probe.level()"):
            self.assertIn(part, hint)
        self.assertNotIn("mixer.level", hint)
        method = ("sensors.py", _SENSOR, _SENSOR.replace("    def", "    @property\n    def"))
        use = ("panel.py", _PANEL, _PANEL.replace("probe.level()", "probe.level"))
        self.assertIn("probe.level", self.hint(read + _patch(method)))
        self.assertIn("@property", self.hint(read + _patch(use)))
        wrong = ("panel.py", _PANEL, _PANEL.replace("mixer.level()", "mixer.level"))
        self.assertIn("probe.level", self.hint(read + _patch(method, wrong)))
        self.assertEqual(self.hint(read + _patch(method, use)), tools._CHECK)
        other = ("sensors.py", _SENSOR, _SENSOR + "\n    @property\n    def unrelated(self): pass\n")
        self.assertIn("@property", self.hint(read + _patch(other, use)))
        rebound = _read(_MEMBER, ("sensors.py", _SENSOR + "Sensor = Other\n"), ("panel.py", _PANEL))
        self.assertEqual(self.hint(rebound), tools._EDIT)
        protected = _read(_MEMBER + " Leave panel.py untouched.", ("sensors.py", _SENSOR), ("panel.py", _PANEL))
        self.assertEqual(self.hint(protected), tools._EDIT)

    def test_capture_and_client_must_agree_even_when_both_files_changed(self) -> None:
        read = _read(_CAPTURE, ("labels.py", _PATTERN), ("reader.py", _READER))
        hint = self.hint(read)
        for part in ("labels.py", "reader.py", "(?P<zone>", "group('zone')"):
            self.assertIn(part, hint)
        unrelated = ("labels.py", _PATTERN, _PATTERN.replace("')", "', flags=0)"))
        pattern = ("labels.py", _PATTERN, _PATTERN.replace("([", "(?P<zone>["))
        use = ("reader.py", _READER, _READER.replace("group(1)", "group('zone')"))
        self.assertIn("(?P<zone>", self.hint(read + _patch(unrelated, use)))
        self.assertIn("group(", self.hint(read + _patch(pattern)))
        self.assertEqual(self.hint(read + _patch(use, pattern)), tools._CHECK)
        double = ("reader.py", _READER, _READER.replace("group(1)", 'group("zone")'))
        self.assertEqual(self.hint(read + _patch(pattern, double)), tools._CHECK)
        other = _READER.replace("found.group(1)", "found.group(1), second.group(1)")
        advice = self.hint(_read(_CAPTURE, ("labels.py", _PATTERN), ("reader.py", other)))
        self.assertIn("found.group(1)", advice)
        self.assertNotIn("second.group", advice)
        rebound = _PATTERN.replace("LABEL =", "re = custom\nLABEL =")
        self.assertEqual(self.hint(_read(_CAPTURE, ("labels.py", rebound), ("reader.py", _READER))),
                         tools._EDIT)

    def test_member_rename_counts_imported_uses_but_not_literal_spelling(self) -> None:
        request = "Rename the Tool member HAMMER to MALLET in kit.py and update all uses in app.py."
        kit = "class Tool:\n    HAMMER = 'hammer'\n"
        app = "from kit import Tool as T\nx = T.HAMMER\ny = T.HAMMER\n"
        def hint(client: str) -> str:
            return self.hint(_read(request, ("kit.py", kit), ("app.py", client)))
        self.assertIn("2 references", hint(app))
        self.assertIn("replace_all=true for T.HAMMER", hint(app))
        for extra in ("# T.HAMMER", "z = 'T.HAMMER'", "z = T.HAMMERS"):
            self.assertIn("T.MALLET", hint(app + extra))
            self.assertNotIn("replace_all=true", hint(app + extra))
        for extra in ("T = Other", "from extra import *", "def f(T): pass"):
            self.assertEqual(hint(app + extra), tools._EDIT)
        self.assertEqual(hint(app.replace("from kit", "from tools")), tools._EDIT)

    def test_narrow_patch_span_for_repeated_function_bodies(self) -> None:
        task = "In labels.py shorten just the summary."
        text = "def summary(s):\n    return s[:9]\n\ndef detail(s):\n    return s[:9]\n"
        self.assertIn("target def", self.hint(_read(task, ("labels.py", text))))
        self.assertEqual(self.hint(_read(task, ("labels.py", text.replace("9", "8", 1)))), tools._EDIT)
        self.assertEqual(self.hint(_read("Explain the code. " + task, ("labels.py", text))), "")
        for target, protected in (("detail", "summary"), ("summary", "detail")):
            query = f"Update {target} in labels.py. Preserve the whole {protected} function."
            hint = self.hint(_read(query, ("labels.py", text)))
            self.assertIn("def " + target, hint)
            self.assertIn("Do not touch " + protected, hint)

    def test_outer_key_guidance_does_not_substitute_an_identifier(self) -> None:
        task = ("Change the top-level key 'sku' to 'code' in feed.py and update the subscript in ui.py. "
                "Preserve nested keys and variable names.")
        source = ("feed.py", "def row(sku): return {'sku': sku}\n")
        consumer = ("ui.py", "def read(data): return data['sku']\n")
        hint = self.hint(_read(task, source, consumer))
        self.assertIn("quoted outer key", hint)
        self.assertIn("data['code']", hint)
        self.assertEqual(self.hint(_read(task, source, ("ui.py", "flag = 'sku'\n"))), tools._EDIT)
        self.assertEqual(self.hint(_read(task.replace("top-level ", ""), source, consumer)), tools._EDIT)

    def test_excluding_another_file_never_enables_a_general_edit_prompt(self) -> None:
        text = "def read_rows(rows):\n    return list(sorted(rows))\n"
        task = "In chosen.py append reverse=True to the sorted call inside read_rows. Do not edit other.py."
        messages = _read(task, ("./chosen.py", text))
        self.assertEqual(self.hint(messages[:1]), "")
        self.assertIn("sorted", self.hint(messages))
        for changed in (task.replace("other", "chosen"), task.replace("other", "CHOSEN"),
                        task.replace("other.py", "any file"), task.replace("other.py", "other.py or chosen.py"),
                        "Review only. " + task, task + " Do not change anything."):
            with self.subTest(changed=changed):
                self.assertEqual(self.hint(_read(changed, ("./chosen.py", text))), "")
        self.assertEqual(self.hint(_read(task, ("./other.py", text))), "")
        self.assertEqual(self.hint(_read(task.replace("sorted", "other"), ("./chosen.py", text))), "")

    def test_public_class_rename_includes_construction_and_respects_exclusions(self) -> None:
        task = ("Rename the public class Report to Summary in api.py and update its __all__ entry. "
                "Change the import and construction in run.py to the new name.")
        files = (("api.py", "__all__ = ['Report']\nclass Report: pass\n"),
                 ("run.py", "from api import Report\nresult = Report()\n"))
        self.assertIn("Report()", self.hint(_read(task, *files)))
        self.assertEqual(self.hint(_read(task + " Leave run.py untouched.", *files)), tools._EDIT)

    def test_conversion_and_shortening_require_named_files(self) -> None:
        for message in ("Convert units.py to metric.", "Shorten the helper in time.py.",
                        "In api.py use integers by changing the return type."):
            self.assertEqual(self.hint([{"role": "user", "content": message}]), tools._READ)
        for message in ("Convert six inches to cm.", "Shorten the previous response."):
            self.assertEqual(self.hint([{"role": "user", "content": message}]), "")

    def test_file_basename_alone_does_not_route_to_automation(self) -> None:
        def schedules(message: str) -> bool:
            return any(h["id"] == "scheduled_ops" for h in awareness.awareness_route_hint(message)["hints"])

        self.assertFalse(schedules("Convert the first helper in lib/schedule.py to async."))
        self.assertFalse(schedules("Fix the import in digest.ts."))
        self.assertTrue(schedules("Read digest.ts and schedule a summary."))
        self.assertTrue(schedules("Send a weekly digest using schedule.py."))

    def test_no_link_for_absent_ambiguous_or_shadowed_references(self) -> None:
        for panel in (
            _PANEL.replace("from sensors", "from elsewhere"),
            _PANEL.replace("def draw", "Gauge = Other\ndef draw"),
            _PANEL.replace("probe: Gauge", "probe"),
            _PANEL.replace("return ", "probe = mixer\n    return "),
            _PANEL.replace("probe.level()", "mixer.level()"),
            _PANEL.replace("probe.level()", "probe.level(2)"),
            _PANEL.replace("mixer.level()", "probe.level()"),
            _PANEL.replace("probe.level()", "'probe.level()'"),
        ):
            with self.subTest(panel=panel):
                self.assertEqual(self.hint(_read(_MEMBER, ("sensors.py", _SENSOR), ("panel.py", panel))),
                                 tools._EDIT)
        for source in (_MATH * 2, _MATH + "\nceil = 3", _MATH.replace("floor\n", "floor as lower\n")):
            self.assertEqual(self.hint(_read(_BIND, ("scale.py", source))), tools._EDIT)
        for pattern in (_PATTERN.replace("Z-", "(Z)-"), _PATTERN.replace("([", "(?:["),
                        _PATTERN.replace("([A-Z]+)", "[()]")):
            self.assertEqual(self.hint(_read(_CAPTURE, ("labels.py", pattern), ("reader.py", _READER))),
                             tools._EDIT)
        for reader in (_READER.replace("    return", "    found = other.match(text)\n    return"),
                       _READER.replace("found.group(1)", "other.group(1)"),
                       _READER.replace("def parse(text)", "def parse(text, tag)")):
            self.assertEqual(self.hint(_read(_CAPTURE, ("labels.py", _PATTERN), ("reader.py", reader))),
                             tools._EDIT)

    def test_invalid_wire_data_or_uncertain_source_never_supplies_a_target(self) -> None:
        for fields, expected in (
            ({"error": "denied"}, ""), ({"truncated": True}, ""), ({"not_found": True}, ""),
            ({"file_size": 2}, tools._EDIT), ({"total_lines": 7}, tools._EDIT),
            ({"next_offset": 6}, tools._EDIT),
            ({"content": "1|from math import floor\n3|x = 2"}, tools._EDIT),
        ):
            with self.subTest(fields=fields):
                read = _read(_BIND, ("scale.py", _MATH))
                read[-1]["content"] = json.dumps({**json.loads(read[-1]["content"]), **fields})
                self.assertEqual(self.hint(read), expected)
        for source in (_MATH + "(", _MATH + "\n" * 270):
            self.assertEqual(self.hint(_read(_BIND, ("scale.py", source))), tools._EDIT)
        read = _read(_BIND, ("scale.py", _MATH))
        duplicate = _read(_BIND, ("scale.py", _MATH), ("scale.py", _MATH))
        self.assertEqual(self.hint(duplicate), tools._EDIT)
        self.assertEqual(self.hint(duplicate[:-1]), "")
        read[1]["tool_calls"][0]["function"]["arguments"] = "{"
        self.assertEqual(self.hint(read), tools._EDIT)
        read[-1]["content"] = "{"
        self.assertEqual(self.hint(read), "")

    def test_only_the_explicit_current_edit_can_supply_the_link(self) -> None:
        for instruction, expected in (
            ("Review only. " + _BIND, ""),
            ("Update scale.py.\n> " + _BIND, tools._EDIT),
            ("Update scale.py.\n<omh-context>" + _BIND, tools._EDIT),
            ("In scale.py add ceil to the existing math import.", tools._EDIT),
            (_BIND.replace("scale.py", "other.py"), tools._EDIT),
            (_BIND + " Add pi to the math import.", tools._EDIT),
        ):
            with self.subTest(instruction=instruction):
                self.assertEqual(self.hint(_read(instruction, ("scale.py", _MATH))), expected)
        read = _read(_BIND, ("scale.py", _MATH))
        patch = _patch(("scale.py", _MATH, _MATH.replace("int(x)", "ceil(x)")))
        self.assertEqual(self.hint(read + [{"role": "user", "content": "Update other.py."}] + patch),
                         tools._CHECK)
        patch[-1]["is_error"] = True
        self.assertEqual(self.hint(read + patch), "")
