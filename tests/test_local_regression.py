"""A first-stop regression hint is based on a real before/after pair, never execution."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from _local_package import load_local_package
from _platform_support import requires_secure_dir_io, requires_symlinks

load_local_package()

from omh.plugin_bundle.omh import consistency_trigger as trigger  # noqa: E402
from omh.plugin_bundle.omh import local_regression as regression  # noqa: E402

_SCALE = """FACTORS = {'packet': 8, 'word': 4, 'byte': 4}

def size(kind, amount):
    return int(amount) * FACTORS[kind]
"""
_RESULT = """from dataclasses import dataclass

@dataclass(frozen=True)
class Price:
    amount: int

def total() -> Price | None:
    return Price(1)
"""
_TEST = """from shop.sale import total as get_total
from dataclasses import dataclass

@dataclass
class Price:
    amount: int

def test_total():
    assert get_total() == Price(1)
"""


@requires_secure_dir_io
class LocalRegressionTests(unittest.TestCase):
    sid = "local-regression"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.enterContext(patch.object(trigger, "_workspace_root", return_value=str(self.root)))
        trigger.reset()
        self.addCleanup(trigger.reset)

    def edit(self, name, before, after):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if before:
            path.write_text(before, encoding="utf-8")
        trigger.snapshot_before_edit({"session_id": self.sid, "turn_id": "a", "tool_name": "write_file"},
                                     {"path": str(path), "content": after})
        path.write_text(after, encoding="utf-8")
        return path

    def check(self):
        return regression.inspect_regression(self.sid, str(self.root))

    def test_bypassing_a_scale_table_names_the_original_table_and_changed_return(self):
        self.edit("src/size.py", _SCALE, _SCALE.replace(" * FACTORS[kind]", ""))
        codes, note = self.check()
        self.assertEqual(codes, ("lookup_factor_removed",))
        self.assertIn("src/size.py:4", note)
        self.assertIn("original line 1", note)
        self.assertIn("only that key", note)
        self.assertIn("multiplier = expected output / input", note)
        self.assertNotIn(str(self.root), note)
        self.assertNotIn("packet", note)
        self.assertNotIn("FACTORS", note)

    def test_floor_division_does_not_suggest_a_multiplier(self):
        self.edit("convert.py", _SCALE.replace(" * ", " // "), _SCALE.replace(" * FACTORS[kind]", ""))
        codes, note = self.check()
        self.assertEqual(codes, ("lookup_factor_removed",))
        self.assertIn("divisor", note)
        self.assertNotIn("multiplier", note)

    def test_reversed_multiplication_and_division_are_bounded_to_one_hint(self):
        self.edit("alpha.py", _SCALE.replace("int(amount) * FACTORS[kind]", "FACTORS[kind] * int(amount)"),
                  _SCALE.replace(" * FACTORS[kind]", ""))
        self.edit("beta.py", _SCALE.replace(" * ", " / "), _SCALE.replace(" * FACTORS[kind]", ""))
        codes, note = self.check()
        self.assertEqual(codes, ("lookup_factor_removed",))
        self.assertEqual(note.count("scaling lookup"), 1)

    def test_table_fix_refactor_and_constant_index_not_flagged(self):
        self.edit("price.py", _SCALE, _SCALE.replace("'byte': 4", "'byte': 1"))
        self.edit("factor.py", _SCALE, _SCALE.replace("return int(amount) * FACTORS[kind]",
                                                     "amount = int(amount) * FACTORS[kind]\n    return int(amount)"))
        self.edit("constant.py", _SCALE.replace("[kind]", "['word']"), _SCALE.replace(" * FACTORS[kind]", ""))
        self.edit("string.py", _SCALE.replace("8,", "'eight',"), _SCALE.replace(" * FACTORS[kind]", ""))
        self.assertEqual(self.check(), ((), ""))

    def test_a_new_case_does_not_excuse_losing_a_prior_assertion(self):
        before = "def test_small():\n    assert size('word', 2) == 8, 'private'\n"
        self.edit("tests/test_size.py", before, before.replace("== 8", "== 2") + "def test_big():\n    assert 8\n")
        codes, note = self.check()
        self.assertEqual(codes, ("existing_test_changed",))
        self.assertIn("tests/test_size.py:2", note)
        self.assertNotIn("private", note)
        self.assertNotIn("word", note)

    def test_existing_unittest_expectations(self):
        before = "class Tests:\n    def test_old(self):\n        self.assertEqual(f(), 42)\n"
        self.edit("module_test.py", before, before.replace("42", "43"))
        self.assertEqual(self.check()[0], ("existing_test_changed",))
        self.assertIn("module_test.py:3", self.check()[1])
        self.assertIn("matches the request", self.check()[1])
        self.assertIn("Preserve unrelated cases", self.check()[1])

    def test_removed_test_even_without_an_assert_statement(self):
        self.edit("tests/test_outage.py", "def test_old():\n    with raises(ValueError):\n        f()\n", "")
        self.assertEqual(self.check()[0], ("existing_test_changed",))

    def test_adding_a_real_case_and_reformatting_preserves_existing_assertions(self):
        before = "def test_old():\n    assert f()==4\n"
        self.edit("tests/test_f.py", before, before.replace("()==4", "() == 4, 'explain'") +
                  "def test_new():\n    assert f(None) == 4\n")
        self.assertEqual(self.check(), ((), ""))

    def test_duplicate_result_dataclass_and_import_alias(self):
        self.edit("src/shop/sale.py", _RESULT, _RESULT.replace("Price(1)", "Price(2)"))
        self.edit("tests/test_sale.py", "", _TEST)
        codes, note = self.check()
        self.assertEqual(codes, ("duplicate_test_dataclass",))
        self.assertIn("tests/test_sale.py:9", note)
        self.assertIn("compare fields", note)
        self.assertNotIn("Price", note)

    def test_unrelated_class_custom_equality_and_field_comparisons_are_ignored(self):
        self.edit("src/shop/sale.py", _RESULT, _RESULT.replace("Price(1)", "Price(2)"))
        self.edit("tests/test_unrelated.py", "", _TEST.replace("shop.sale", "shop.catalog"))
        self.edit("tests/test_custom.py", "", _TEST.replace("@dataclass", "@dataclass(eq=False)"))
        self.edit("tests/test_fields.py", "", _TEST.replace("get_total() == Price(1)", "get_total().amount == 1"))
        self.edit("tests/test_existing.py", _TEST, _TEST + "\n")
        self.edit("tests/test_shadow.py", "", _TEST.replace("def test_total():", "def test_total(get_total):"))
        self.assertEqual(self.check(), ((), ""))

    def test_replacing_duplicate_class_with_field_checks_can_leave_unbound_setup(self):
        self.edit("src/shop/sale.py", _RESULT, _RESULT.replace("Price(1)", "Price(2)"))
        self.edit("tests/test_sale.py", "", "from shop.sale import total\nitems = [Price(2)]\n"
                  "def test_total(): assert total().amount == 2\n")
        codes, note = self.check()
        self.assertEqual(codes, ("unbound_test_constructor",))
        self.assertIn("tests/test_sale.py:2", note)
        self.assertNotIn("Price", note)

    def test_constructor_must_be_new_unbound_and_match_the_imported_result(self):
        self.edit("src/shop/sale.py", _RESULT, _RESULT.replace("Price(1)", "Price(2)"))
        setup = "from shop.sale import total\nitems = [Price(2)]\n"
        self.edit("tests/test_ok.py", "", "from shop.sale import Price\n" + setup)
        self.edit("tests/test_old.py", setup, setup + "assert total()\n")
        self.edit("tests/test_star.py", "", "from catalog import *\n" + setup)
        self.edit("tests/test_other.py", "", setup.replace("shop.sale", "other"))
        self.assertEqual(self.check(), ((), ""))

    def test_nested_type_annotations_and_locally_bound_scale_tables_are_ambiguous(self):
        self.edit("src/shop/sale.py", _RESULT, _RESULT.replace("Price | None", "list[Price]"))
        self.edit("tests/test_sale.py", "", _TEST)
        before = _SCALE.replace("(kind, amount)", "(kind, amount, FACTORS)")
        self.edit("app.py", before, before.replace(" * FACTORS[kind]", ""))
        self.assertEqual(self.check(), ((), ""))

    def test_nonexistent_session_wrong_root_unsafe_and_invalid_files_never_emit_source(self):
        self.edit("tests/test_old.py", "def test_old():\n    assert True\n", "def bad")
        self.edit("big.py", _SCALE, "#" * 70_000)
        self.edit("secrets.py", _SCALE, _SCALE.replace(" * FACTORS[kind]", ""))
        self.edit("broken\nname.py", _SCALE, _SCALE.replace(" * FACTORS[kind]", ""))
        self.assertEqual(self.check(), ((), ""))
        with patch.object(regression, "read_workspace_text") as read:
            self.assertEqual(regression.inspect_regression(self.sid, str(self.root.parent)), ((), ""))
            self.assertEqual(regression.inspect_regression("other", str(self.root)), ((), ""))
            read.assert_not_called()

    @requires_symlinks
    def test_test_file_redirected_to_a_link_is_not_reported_as_removed(self):
        path = self.edit("test_sale.py", _TEST, "")
        dest = self.root / "other.py"
        dest.write_text("", encoding="utf-8")
        path.unlink()
        path.symlink_to(dest)
        self.assertEqual(self.check(), ((), ""))
