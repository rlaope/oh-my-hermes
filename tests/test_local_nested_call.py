"""Only an explicit keyword request and one nested call can earn a placement hint."""

from __future__ import annotations

import ast
import unittest

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh.local_nested_call import nested_call_hint


_ASK = "Add ratio=depth to the mix call inside blend."
_SOURCE = "def blend(depth):\n    return tint(colors.mix(sample, opacity=7))\n"


class NestedCallTests(unittest.TestCase):
    def test_reports_only_placement_in_the_named_function(self) -> None:
        tree = ast.parse(_SOURCE + "def preview(): return tint(other.mix(sample))\n")
        before = ast.dump(tree, include_attributes=True)
        for task in (
            _ASK,
            "In drawing.py, append ratio = depth to colors.mix call inside blend.",
            "Update the palette in drawing.py. Append `ratio=depth` to the `mix` call inside `blend`.",
            "Please add ratio='pale blue' to the mix call inside blend() in drawing.py. Keep the outer call.",
        ):
            with self.subTest(task=task):
                hint = nested_call_hint(task, tree)
                for expected in ("ratio", "blend", "inner colors.mix", "closing parenthesis"):
                    self.assertIn(expected, hint)
                for forbidden in ("pale blue", "depth", "opacity", "sample", "tint", "preview", "7"):
                    self.assertNotIn(forbidden, hint)
        self.assertEqual(before, ast.dump(tree, include_attributes=True))

    def test_only_safe_forwarded_parameters_can_appear_in_a_call_example(self) -> None:
        task = "In canvas.py add mirror=False to the merge call inside plot."
        text = "def plot(front, back): return draw(merge(front, back))"
        hint = nested_call_hint(task, ast.parse(text))
        self.assertIn("merge(front, back, mirror=False)", hint)
        self.assertNotIn("draw", hint)
        for other in ("'private data'", "unbound", "read(front)", "access_token"):
            source = text.replace("front, back))", f"{other}, back))")
            self.assertNotIn("merge(", nested_call_hint(task, ast.parse(source)))
        self.assertNotIn("merge(", nested_call_hint(task.replace("False", "'abc'"), ast.parse(text)))

    def test_keyword_argument_of_a_wrapper_and_simple_literals(self) -> None:
        tree = ast.parse("def layout(*, zoom): return canvas.draw(label=caption(item))")
        for value in ("True", "None", "-2.5", "zoom", '"narrow"'):
            with self.subTest(value=value):
                hint = nested_call_hint(f"Append width={value} to caption call inside layout", tree)
                self.assertIn("inner caption", hint)
                self.assertIn("width", hint)
                self.assertNotIn(value, hint)

    def test_requires_an_explicit_unambiguous_request(self) -> None:
        for task in (
            "Do not " + _ASK,
            "For example in drawing.py. " + _ASK,
            "Do not edit drawing.py. " + _ASK,
            "Should I change drawing.py? " + _ASK,
            "See the example. " + _ASK,
            _ASK.replace(".", "?"),
            _ASK + " " + _ASK,
            _ASK.replace("depth", "undefined"),
            _ASK.replace("depth", "resolve()"),
            _ASK.replace("depth", "extra.depth"),
            _ASK.replace("mix", "other.mix"),
            _ASK.replace("blend", "Blend"),
            _ASK.replace("blend", "blend and preview"),
            _ASK.replace("ratio", "class"),
            _ASK.replace("ratio", "r" * 100),
            _ASK + "x" * 8192,
        ):
            with self.subTest(task=task[:96]):
                self.assertEqual(nested_call_hint(task, ast.parse(_SOURCE)), "")

    def test_ambiguous_or_indirect_calls_give_no_advice(self) -> None:
        for expr in (
            "colors.mix(sample)",
            "tint(colors.mix(sample), other.mix(sample))",
            "tint(colors.mix(sample, ratio=5))",
            "tint(colors.mix(**options))",
            "tint(colors.mix(*args))",
            "tint(colors.mix(x for x in items))",
            "tint(factory().mix(sample))",
            "tint([colors.mix(sample)])",
            "tint(source) if ready else colors.mix(sample)",
            "load()(colors.mix(sample))",
            "lambda: tint(colors.mix(sample))",
            "tint('colors.mix(sample)')",
        ):
            with self.subTest(expr=expr):
                tree = ast.parse("def blend(depth): return " + expr)
                self.assertEqual(nested_call_hint(_ASK, tree), "")

    def test_skip_rebindings_nested_scopes_header_calls_and_large_trees(self) -> None:
        for source in (
            _SOURCE * 2,
            _SOURCE + "blend = other",
            "@decorate\n" + _SOURCE,
            "async " + _SOURCE,
            "def blend(depth):\n    def helper(): return tint(colors.mix(sample))",
            "def blend(depth=tint(colors.mix(sample))): return depth",
            _SOURCE + "x = 0\n" * 1024,
        ):
            with self.subTest(source=source[:96]):
                self.assertEqual(nested_call_hint(_ASK, ast.parse(source)), "")

    def test_sensitive_identifiers_are_never_echoed(self) -> None:
        for old, unsafe in (("colors", "api_key"), ("mix", "read_token"), ("blend", "secret"),
                            ("ratio", "password"), ("depth", "ghp_xyz")):
            with self.subTest(name=old):
                self.assertEqual(nested_call_hint(_ASK.replace(old, unsafe), ast.parse(_SOURCE.replace(old, unsafe))), "")
