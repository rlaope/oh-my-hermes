"""A rename can strand an unedited consumer beyond the file the host saw."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from _local_package import load_local_package
from _platform_support import requires_secure_dir_io, requires_symlinks

load_local_package()

from omh.plugin_bundle.omh import consistency_trigger as trigger  # noqa: E402
from omh.plugin_bundle.omh import local_references as refs  # noqa: E402


@requires_secure_dir_io
class ReferenceTests(unittest.TestCase):
    sid = "ref-check"
    before = "def rate(value):\n    return value * 2\n"
    after = "def total(value):\n    return value * 2\n"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.enterContext(patch.object(trigger, "_workspace_root", return_value=str(self.root)))
        trigger.reset()
        self.addCleanup(trigger.reset)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(text, encoding="utf-8")
        return path

    def rename(self, before=None, after=None, name="src/shop/cost.py"):
        path = self.write(name, self.before if before is None else before)
        text = self.after if after is None else after
        trigger.snapshot_before_edit({"session_id": self.sid, "turn_id": "t1", "tool_name": "write_file"},
                                     {"path": str(path), "content": text})
        return self.write(name, text)

    def check(self):
        return refs.inspect_references(self.sid, str(self.root))

    def preview(self, source=None, path="src/shop/cost.py"):
        text = self.before if source is None else source
        self.write(path, text)
        return refs.preview_rename(str(self.root), path, text, ("rate", "total"))

    def test_preview_traces_reexport_alias_and_f_string_before_any_edit(self):
        self.write("src/shop/public.py", "from .cost import rate\n__all__ = ['rate']\n")
        self.write("src/shop/cart.py", "from shop.cost import rate as charge\namount = charge(3)\n")
        self.write("src/shop/view.py", "from shop import cost\nlabel = f'private={cost.rate(5)}'\n"
                   "# cost.rate(5)\nwarning = 'rate failed'\n")
        self.write("tests/test_view.py", "from shop.public import rate\nassert rate(2) == 4\n"
                   "assert Catalog().rate() == 3\n")
        source = self.before + "\nclass Catalog:\n    def rate(self): return 3\n"
        note = self.preview(source)
        self.assertTrue(note.startswith("Before editing"))
        for site in ("src/shop/public.py:1 import", "src/shop/public.py:2 __all__", "src/shop/cart.py:1 import",
                     "src/shop/view.py:2 attribute", "tests/test_view.py:1 import", "tests/test_view.py:2 use",
                     "explicit aliases", "unrelated methods"):
            self.assertIn(site, note)
        for item in ("cart.py:2", "view.py:3", "view.py:4", "private=", "rate failed", "Catalog",
                     "charge", "changed_paths", str(self.root)):
            self.assertNotIn(item, note)
        self.assertEqual(self.check(), ((), ""))
        self.assertEqual((self.root / "src/shop/cost.py").read_text(), source)

    def test_preview_skips_ambiguous_or_unknown_bindings_before_walking(self):
        for source in (
            self.before * 2, self.before + self.after, self.before + "rate = other\n",
            "class Account:\n    def rate(self): pass\n", "@wrapped\n" + self.before,
            "if enabled:\n    def rate(x): return x\n", self.before + "from another import *\n",
            self.before + "def __getattr__(name): pass\n", "def rate():\n    global rate\n    rate = other\n",
            "def rate(", self.before + "#" * 65_537,
        ):
            with self.subTest(source=source[:80]), patch.object(trigger, "_walk") as walk:
                self.assertEqual(self.preview(source), "")
                walk.assert_not_called()
        with patch.object(refs, "_MAX_SECONDS", 0), patch.object(trigger, "_walk") as walk:
            self.assertEqual(self.preview(), "")
            walk.assert_not_called()

    def test_preview_filters_sensitive_consumers_and_obeys_trace_bounds(self):
        text = "from shop.cost import rate\n"
        for path in ("secret.py", "ghp_abc.py", "sk-abc.py", "src/auth.py", ".hidden.py", "a" * 40 + ".py"):
            self.write(path, text)
        self.assertEqual(self.preview(), "")
        for index in range(20):
            self.write(f"view{index}.py", text)
        self.assertEqual(self.preview().count(":1 import"), refs._MAX_ROWS)
        self.write("shop/cost.py", self.before)
        self.assertEqual(self.preview(), "")

    def test_names_untouched_public_facade_and_consumer_but_not_method_or_string(self):
        legacy = "\nclass Legacy:\n    def rate(self): return 0\n"
        self.rename(self.before + legacy, self.after + legacy)
        self.write("src/shop/public.py", "from .cost import rate\n\n__all__ = ['rate']\n")
        self.write("tests/test_cost.py", "from shop.public import rate\nassert rate(1) == 2\n"
                   "assert Legacy().rate() == 0\n# rate\ntext = 'private value'\n")
        codes, note = self.check()
        self.assertEqual(codes, ("stale_python_reference",))
        self.assertIn("imports and bare calls", note)
        self.assertNotIn("write_file", note)
        for item in ("from `rate` to `total`", "src/shop/public.py:1 import", "src/shop/public.py:3 __all__",
                     "tests/test_cost.py:1 import", "tests/test_cost.py:2 use"):
            self.assertIn(item, note)
        for item in ("tests/test_cost.py:3", "private value", str(self.root)):
            self.assertNotIn(item, note)

    def migrated_facade(self, consumers=None):
        edits = {
            "src/shop/cost.py": (self.before, self.after),
            "src/shop/public.py": ("from .cost import rate\n__all__ = ['rate']\n",
                                   "from .cost import total\n__all__ = ['total']\n"),
            **(consumers or {}),
        }
        # The first edit indexes the workspace. All originals must already exist.
        for name, (before, _) in edits.items():
            self.write(name, before)
        for name, (_, after) in edits.items():
            trigger.snapshot_before_edit({"session_id": self.sid, "turn_id": "t1", "tool_name": "write_file"},
                                         {"path": str(self.root / name), "content": after})
            self.write(name, after)
        self.assertEqual(len(trigger.turn_snapshots(self.sid)), len(edits))

    def test_migrated_facade_still_leads_to_an_unedited_consumer(self):
        self.migrated_facade()
        self.write("consumer.py", "from shop.public import rate\nresult = rate(3)\n")
        with patch.object(trigger, "_walk", wraps=trigger._walk) as walk:
            codes, note = self.check()
        walk.assert_called_once()
        self.assertEqual(codes, ("stale_python_reference",))
        self.assertIn("consumer.py:1 import", note)
        self.assertIn("consumer.py:2 use", note)
        self.assertNotIn("public.py:", note)

    def test_migrated_import_leaves_a_bare_call_in_direct_and_indirect_tests(self):
        edits = {}
        for source in ("cost", "public"):
            text = (f"from shop.{source} import rate\n\ndef test_rate():\n    assert rate(3) == 6\n"
                    "    assert Legacy().rate() == 0\n    # rate\n    label = 'rate'\n")
            edits[f"tests/test_{source}.py"] = text, text.replace("import rate", "import total")
        self.migrated_facade(edits)
        codes, note = self.check()
        self.assertEqual(codes, ("stale_python_reference",))
        for source in ("cost", "public"):
            path = f"tests/test_{source}.py"
            self.assertIn(f"{path}:4 use", note)
            self.assertEqual(note.count(path), 1)

    def test_migrated_import_needs_a_matching_snapshot_and_unique_bare_binding(self):
        old = "from shop.public import rate\n"
        new = "from shop.public import total\n"
        use = "result = rate(2)\n"
        self.write("no_snapshot.py", new + use)
        self.migrated_facade({
            "other.py": ("from other import rate\n" + use, new + use),
            "shadow.py": (old + use, new + "def f(rate): return rate(1)\n"),
            "rebound.py": (old + use, new + "rate = local_fn\n" + use),
            "alias.py": (old + use, "from shop.public import total as rate\n" + use),
            "star.py": (old + use, new + "from other import *\n" + use),
            "complete.py": (old + use, new + "result = total(2)\n"),
        })
        self.assertEqual(self.check(), ((), ""))

    def test_migrated_facade_requires_a_removed_unaliased_import_and_stops_at_one_hop(self):
        self.write("compat_user.py", "from shop.compat import rate\n")
        self.write("src/shop/unproven.py", "from .cost import total\n")
        self.write("unproven_user.py", "from shop.unproven import rate\n")
        self.migrated_facade({
            "src/shop/compat.py": ("from .cost import rate\n", "from .cost import total as rate\n"),
            "src/shop/second.py": ("from .public import rate\n", "from .public import total\n"),
        })
        self.write("third.py", "from shop.second import rate\n")
        self.assertEqual(self.check(), ((), ""))

    def test_module_alias_dotted_import_and_explicit_symbol_alias(self):
        self.rename()
        self.write("direct.py", "from shop.cost import rate as compute\nprint(compute(3))\n")
        self.write("dotted.py", "import shop.cost\nprint(shop.cost.rate(3))\n")
        self.write("aliased.py", "import shop.cost as calc\nprint(calc.rate(3))\n")
        self.write("src/shop/peer.py", "from . import cost as calc\nrun = calc.rate\n")
        _, note = self.check()
        self.assertIn("direct.py:1 import", note)
        self.assertNotIn("direct.py:2", note)
        for path in ("dotted.py", "aliased.py", "src/shop/peer.py"):
            self.assertIn(path + ":2 attribute", note)

    def test_package_reexport_and_explicit_compatibility_binding(self):
        self.rename()
        self.write("src/shop/__init__.py", "from .cost import rate\n")
        self.write("demo.py", "import shop\nprint(shop.rate(2))\n")
        self.assertIn("demo.py:2 attribute", self.check()[1])
        self.write("src/shop/__init__.py", "from .cost import total as rate\n__all__ = ['rate']\n")
        self.assertEqual(self.check(), ((), ""))

    def test_root_and_src_collisions_are_ambiguous(self):
        self.rename()
        self.write("shop/cost.py", self.before)
        self.write("consumer.py", "from shop.cost import rate\n")
        self.assertEqual(self.check(), ((), ""))

    def test_skip_unrelated_shadowed_rebound_and_conditional_references(self):
        self.rename()
        self.write("other.py", "from elsewhere import rate\nprint(rate(3))\n")
        self.write("shadow.py", "import shop.cost as c\ndef test(c): return c.rate()\n")
        self.write("rebound.py", "import shop.cost as c\nc.rate = fn\nprint(c.rate(2))\n")
        self.write("uncertain.py", "try:\n    from shop.cost import rate\nexcept ImportError:\n    pass\n")
        self.write("strings.py", "import shop.cost\nprint('shop.cost.rate()')\n")
        self.assertEqual(self.check(), ((), ""))

    def test_no_walk_for_unknown_provider_addition_or_ambiguous_rename(self):
        for before, after in (
            (self.before, self.before + self.after), (self.before, self.after + "rate = total\n"),
            (self.before, self.after + "def other(): pass\n"), (self.before, self.after + "from .dep import *\n"),
            (self.before, self.after + "def __getattr__(name): pass\n"), (self.before, "not python("),
            ("@wrapped\n" + self.before, self.after), (self.before * 2, self.after),
            (self.before, self.after.replace("* 2", "* 3")), (self.before, "#" * 65537),
        ):
            with self.subTest(after=after[:60]):
                trigger.reset()
                self.rename(before, after)
                with patch.object(trigger, "_walk") as walk:
                    self.assertEqual(self.check(), ((), ""))
                    walk.assert_not_called()

    def test_session_mismatch_and_expired_budget_are_silent(self):
        self.rename()
        self.write("consumer.py", "from shop.cost import rate\n")
        with patch.object(trigger, "_walk") as walk:
            self.assertEqual(refs.inspect_references("other", str(self.root)), ((), ""))
            self.assertEqual(refs.inspect_references(self.sid, str(self.root.parent)), ((), ""))
            with patch.object(refs, "_MAX_SECONDS", 0):
                self.assertEqual(self.check(), ((), ""))
            walk.assert_not_called()

    def test_bounds_output_and_excludes_sensitive_or_injected_paths(self):
        self.rename()
        text = "from shop.cost import rate\n"
        for name in ("secret.py", "bad\nfile.py", ".hidden/visible.py", "oversize.py"):
            self.write(name, text + ("#" * 65537 if name == "oversize.py" else ""))
        self.assertEqual(self.check(), ((), ""))
        for index in range(20):
            self.write(f"demo{index}.py", text)
        self.assertEqual(self.check()[1].count(":1 import"), refs._MAX_ROWS)

    @requires_symlinks
    def test_symlink_escapes_cannot_become_an_import_hint(self):
        source = self.rename()
        with tempfile.TemporaryDirectory() as other:
            outside = Path(other) / "consumer.py"
            outside.write_text("from shop.cost import rate\n")
            link = self.root / "link.py"
            link.symlink_to(outside)
            self.assertEqual(self.check(), ((), ""))
            link.unlink()
            source.unlink()
            source.symlink_to(outside)
            self.write("legitimate.py", "from shop.cost import rate\n")
            self.assertEqual(self.check(), ((), ""))
