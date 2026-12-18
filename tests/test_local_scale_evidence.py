"""Only a literal, unambiguous scaling discrepancy can justify a numeric hint."""

import unittest

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import local_scale_evidence as scale  # noqa: E402

_REQUEST = "amount('7p') in pricing/size.py returns 63, but it must return 21. Fix it and add a regression test."
_SOURCE = r'''import re

_FORMAT = re.compile(r"^(\d+)([pbw])$")
RATES = {"p": 9, "b": 1, "w": 2}

def amount(value: str) -> int:
    """Keep this formula."""
    parts = _FORMAT.match(value.strip())
    if parts is None:
        raise ValueError(value)
    return int(parts.group(1)) * RATES[parts.group(2)]
'''


class ScaleEvidenceTests(unittest.TestCase):
    def test_requested_example_and_verified_table_give_one_factor(self):
        example = scale.parse_example("Unrelated request details.\n" + _REQUEST + "\nPrivate note.")
        self.assertEqual(example, scale.ScaleExample("pricing/size.py", "amount", "p", 7, 63, 21))
        hint = scale.source_hint(example, _SOURCE + '\nOTHER = "private details"\n')
        for part in ("pricing/size.py:4", "'p' from 9 to 3", "21 / 7", "original multiplication",
                     "regression test", "another key"):
            self.assertIn(part, hint)
        for part in ("RATES", "private", "Keep this formula", "OTHER", "parts", "'w'", "'b'"):
            self.assertNotIn(part, hint)

    def test_alternation_reversed_product_and_single_unit_result(self):
        request = 'Please fix `amount("13oz")` in `./weight.py` currently gives 39 but should return 13 (ounces).'
        source = r'''import re
RX = re.compile(r"^([0-9]+)(lb|oz)$")
WEIGHTS = {
    'lb': 16,
    'oz': 3,
}
def amount(raw):
    found = RX.fullmatch(raw)
    return WEIGHTS[found.group(2)] * int(found.group(1))
'''
        hint = scale.source_hint(scale.parse_example(request), source)
        self.assertIn("weight.py:5", hint)
        self.assertIn("'oz' from 3 to 1", hint)

    def test_silence_without_one_explicit_safe_fix(self):
        for request in (
            "", "    " + _REQUEST, "> " + _REQUEST, "~~~\n" + _REQUEST + "\n~~~",
            "Do not change the table.\n" + _REQUEST, "Explain why " + _REQUEST,
            _REQUEST.replace("Fix it", "Fix the docs"), _REQUEST.replace("Fix it", "Do not fix it"),
            _REQUEST.replace("21.", "21 or 42."), _REQUEST + "\nIt should return 14.",
            _REQUEST + "\n" + _REQUEST, _REQUEST.replace("21.", "63."),
            _REQUEST.replace("21.", "22."), _REQUEST.replace("63,", "62,"),
            _REQUEST.replace("21.", "21.5."), _REQUEST.replace("21.", "21e2."),
            _REQUEST.replace("7p", "0p"), _REQUEST.replace("7p", "-7p"),
            _REQUEST.replace("7p", "7password"), _REQUEST.replace("amount", "ghp_data"),
            _REQUEST + "x" * 65_536,
        ):
            with self.subTest(request=request[:120]):
                self.assertIsNone(scale.parse_example(request))
        for path in ("../x.py", "/x.py", "p//file.py", ".hidden/a.py", "p/token.py", "hf_data.py",
                     "a\nb.py", "p%2fvalue.py", "xyz.txt", "z" * 40 + ".py"):
            with self.subTest(path=path):
                self.assertIsNone(scale.parse_example(_REQUEST.replace("pricing/size.py", path)))

    def test_require_the_exact_conversion_of_the_same_input(self):
        example = scale.parse_example(_REQUEST)
        for before, after in (
            ("def amount", "def different"), ("def amount", "@wrapper\ndef amount"),
            ("value: str", "value, other"), ("value.strip()", "value.lower()"),
            ("value.strip()", "other"), ("parts is None", "parts is not None"),
            ("parts.group(1)", "other.group(1)"), ("parts.group(2)", "parts.group(1)"),
            ("parts.group(2)", '"p"'), (" * ", " // "), (" * ", " + "),
            (" * RATES[parts.group(2)]", ""), ("int(", "float("), ("return int", "return 2 * int"),
            ("return int", "value = transform(value)\n    return int"),
            (".match(", ".search("), ("[pbw]", "[xbw]"), ("[pbw]", "[pbwp]"),
            (r"\d+", r"\d"), ("[pbw]", ".+"), ("[pbw]", "(p+)+"),
            ("re.compile", "other.compile"), ('")\nRATES', '", re.I)\nRATES'),
            ('"p": 9', '"p": 3'), ('"p": 9', '"p": lookup()'), ('"p": 9', '"p": 3**2'),
            ('"b": 1', '"p": 1'), ('"b": 1', '"b": True'), ('"b": 1', '**others'),
            ("import re", "import re as alias"), ("import re", "import re\nint = other"),
        ):
            with self.subTest(after=after):
                self.assertIn(before, _SOURCE)
                self.assertEqual(scale.source_hint(example, _SOURCE.replace(before, after)), "")

    def test_no_advice_for_mutation_aliases_rebindings_or_invalid_source(self):
        example = scale.parse_example(_REQUEST)
        for extra in (
            "RATES['p'] = 1", "RATES.update(extra)", "other = RATES", "_FORMAT.match = mock",
            "re.compile = other", "from somewhere import *", "globals()['RATES'] = {}",
            "def amount(value): return 0", "def other(name): return RATES[name]",
            "not valid syntax", "\x00", "#" * 65_536,
        ):
            with self.subTest(extra=extra[:50]):
                self.assertEqual(scale.source_hint(example, _SOURCE + extra), "")
        self.assertEqual(scale.source_hint(None, _SOURCE), "")
