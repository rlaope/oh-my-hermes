"""Evidence required to suggest a four-site public class rename."""

from __future__ import annotations

import ast
import unittest

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh.local_class_rename import class_rename_hint


_REQUEST = ("Rename the public class Dial to Gauge in meter.py and update its __all__ entry. "
            "Change the import and construction in ui.py. Preserve the old label and comments.")
_SOURCE = "__all__ = ['Dial', 'Scale']\nclass Dial: pass\nclass Scale: pass\n"
_CLIENT = ("from meter import Dial\n"
           "def render():\n"
           "    # Dial is a permanent display label.\n"
           "    return 'Dial', Dial()\n")


def _hint(instruction: str = _REQUEST, source: str = _SOURCE, client: str = _CLIENT) -> str:
    return class_rename_hint(instruction, {"ui.py": ast.parse(client), "meter.py": ast.parse(source)})


class ClassRenameTests(unittest.TestCase):
    def test_constructor_and_declarations_are_named_without_repeating_unrelated_text(self) -> None:
        hint = _hint()
        for part in ("ui.py", "Dial()", "Gauge()", "import", "meter.py", "class", "__all__", "strings", "comments"):
            self.assertIn(part, hint)
        for part in ("Scale", "render", "display label", "replace_all"):
            self.assertNotIn(part, hint)
        self.assertLess(len(hint), 240)

    def test_package_import_tuple_exports_and_constructor_arguments(self) -> None:
        source = "__all__ = ('PathBuilder',)\nclass PathBuilder: pass\n"
        client = "from lib.paths import PathBuilder\nresult = PathBuilder(prefix, size=3)\n"
        instruction = ("Please rename class \x60PathBuilder\x60 to \x60Planner\x60 in lib/paths.py. "
                       "Update __all__, the import and constructor in cli.py.")
        hint = class_rename_hint(instruction, {"lib/paths.py": ast.parse(source), "cli.py": ast.parse(client)})
        self.assertIn("PathBuilder(...)", hint)
        self.assertIn("Planner(...)", hint)
        self.assertNotIn("prefix", hint)

    def test_no_inferred_or_conflicting_scope(self) -> None:
        for request in (
            _REQUEST.replace("class ", "function "),
            _REQUEST.replace("Gauge", "Dial"),
            _REQUEST.replace("Gauge", "class"),
            _REQUEST.replace("Gauge", "New.Name"),
            _REQUEST.replace(" and update its __all__ entry", ""),
            _REQUEST.replace("import and ", ""),
            _REQUEST.replace(" and construction", ""),
            _REQUEST.replace("Change the import", "Preserve the import"),
            _REQUEST.replace("Change the import", "Do not change the import"),
            _REQUEST + " Keep the construction as is.",
            _REQUEST + " Rename class Scale to Range too.",
            "Explain how to " + _REQUEST,
            _REQUEST + " " * 8192,
        ):
            with self.subTest(request=request[:120]):
                self.assertEqual(_hint(request), "")

    def test_dynamic_exports_extra_references_and_bindings_are_ambiguous(self) -> None:
        for source in (
            _SOURCE.replace("'Dial'", "'Else'"),
            _SOURCE.replace("'Scale'", "'Dial'"),
            _SOURCE.replace("'Scale'", "'Gauge'"),
            _SOURCE.replace("'Scale'", "extra"),
            _SOURCE.replace("class Dial:", "class Other:"),
            _SOURCE + "__all__.append('Item')\n",
            _SOURCE + "class Dial: pass\n",
            _SOURCE + "Gauge = Scale\n",
            _SOURCE + "def make(): return Dial()\n",
            _SOURCE + "from external import *\n",
        ):
            with self.subTest(source=source):
                self.assertEqual(_hint(source=source), "")

    def test_import_must_resolve_to_the_unique_direct_call(self) -> None:
        for client in (
            _CLIENT.replace("from meter", "from another"),
            _CLIENT.replace("from meter", "from .meter"),
            _CLIENT.replace("import Dial", "import Dial as Local").replace("Dial()", "Local()"),
            _CLIENT.replace("import Dial", "import Dial, Dial as Local"),
            _CLIENT.replace("render()", "render(Dial)"),
            _CLIENT.replace("Dial()", "other.Dial()"),
            _CLIENT.replace("Dial()", "Dial"),
            _CLIENT.replace("Dial()", "'Dial()'"),
            _CLIENT + "other = Dial()\n",
            _CLIENT + "factory = Dial\n",
            _CLIENT + "Dial = Other\n",
            _CLIENT + "from external import Gauge\n",
            _CLIENT + "from external import *\n",
            _CLIENT + "def other(): return Gauge()\n",
        ):
            with self.subTest(client=client):
                self.assertEqual(_hint(client=client), "")

    def test_only_one_read_pair(self) -> None:
        files = {"meter.py": ast.parse(_SOURCE)}
        self.assertEqual(class_rename_hint(_REQUEST, files), "")
        files.update({"ui.py": ast.parse(_CLIENT), "unrelated.py": ast.parse("")})
        self.assertEqual(class_rename_hint(_REQUEST, files), "")
