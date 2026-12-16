"""A preservation request can narrow a proposed rename without widening an edit."""

import unittest

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh.local_preservation import (  # noqa: E402
    parse_rename, preservation_flags, protect_arguments, rename_target,
)


class RenameInstructionTests(unittest.TestCase):
    def test_only_global_preservation_directives_authorize_argument_repair(self):
        for text, expected in (
            ("Please preserve comments.", (True, False)),
            ("Keep all existing Python string literals untouched.", (False, True)),
            ("Leave the comments and string literals unchanged.", (True, True)),
            ("Keep the unrelated Planner.load method, string literals and comments unchanged.", (True, True)),
            ("Keep the unrelated Planner.load, string literals and comments unchanged.", (True, True)),
            ("Preserve comments. Preserve string literals.", (True, True)),
            ("주석과 문자열은 유지해줘.", (True, True)),
            ("기존 주석을 그대로 보존해 주세요.", (True, False)),
            ("문자열 리터럴을 유지해 주세요.", (False, True)),
        ):
            with self.subTest(text=text):
                self.assertEqual(preservation_flags(text), expected)

    def test_qualified_or_contradictory_constraints_are_advisory_only(self):
        for text in (
            "Keep comments in src/users.py unchanged.", "Preserve only string literals.",
            "Keep some comments unchanged.", "Keep comments unchanged except for old labels.",
            "Keep comments unchanged. Rewrite the old comments.", "Keep comments unchanged?",
            "Do not preserve comments.", "Keep the first function's string literals unchanged.",
            "users.py의 주석과 문자열은 유지해줘.", "일부 주석을 보존해 주세요.",
            "> Preserve comments.", "\x60\x60\x60\nKeep comments unchanged.\n\x60\x60\x60",
        ):
            with self.subTest(text=text):
                self.assertEqual(preservation_flags(text), (False, False))

    def test_explicit_instruction_names_only_one_pair(self):
        for text in (
            "Rename load to fetch.",
            "Please rename the function \x60load\x60 to \x60fetch\x60.",
            "Rename the module-level function load in src/users.py to fetch everywhere it is referenced, "
            "without changing behavior. Keep the unrelated Admin.load method and comments unchanged.",
            "함수 load를 fetch로 변경해 주세요.",
            "load 함수 이름을 fetch로 바꿔줘.",
            "이 작업을 수행해 주세요. \x60load\x60를 \x60fetch\x60로 이름 변경해 주세요.",
            "> Rename wrong to other.\n~~~\nRename wrong to other.\n~~~\nRename load to fetch.",
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_rename(text), ("load", "fetch"))

    def test_ignore_examples_questions_ambiguous_or_invalid_names(self):
        for text in (
            None, 42, "\x60\x60\x60python\nRename load to fetch.\n\x60\x60\x60",
            "    Rename load to fetch.", "> Rename load to fetch.", '"Rename load to fetch."',
            "Do not rename load to fetch.", "Should we rename load to fetch?", "Rename load to fetch?",
            "Rename load to fetch if needed.", "Rename user.load to fetch.", "Rename load to load.",
            "Rename def to fetch.", "Rename load to class.", "Rename load to bad-name.",
            "Rename load to fetch. Rename load to read.", "Rename load to fetch and read.",
            "Rename \x60load to fetch.", "load를 fetch로 변경하지 마세요.", "x" * 32769,
        ):
            with self.subTest(text=str(text)[:80]):
                self.assertIsNone(parse_rename(text))

    def test_preview_requires_one_explicit_module_function_and_source(self):
        request = "Rename the module-level function load in src/users.py to fetch."
        self.assertEqual(rename_target(request), "src/users.py")
        self.assertEqual(rename_target(
            "> Rename load to save.\nPlease rename module level FUNCTION `load` in `./src/users.py` "
            "to `fetch` everywhere it is referenced, without changing behaviour. Preserve comments."
        ), "src/users.py")
        for text in (
            request.replace("module-level ", ""), request.replace("function", "method"),
            request.replace(" in src/users.py", ""), request.replace("fetch", "class"),
            request + " Rename load to store.", request + " " + request.replace("users", "other"),
            "함수 load를 fetch로 변경해 주세요.", "> " + request, "~~~\n" + request + "\n~~~",
        ):
            with self.subTest(text=text):
                self.assertIsNone(rename_target(text))

    def test_preview_declines_unsafe_sources_without_changing_rename_parsing(self):
        for path in ("src/users.pyi", "/users.py", "src/../users.py", "src//users.py", ".vault/users.py",
                     "src/.users.py", "src/secrets.py", "src/api_key.py"):
            text = f"Rename the module-level function load in {path} to fetch."
            with self.subTest(path=path):
                self.assertEqual(parse_rename(text), ("load", "fetch"))
                self.assertIsNone(rename_target(text))


class ProposedRenameTests(unittest.TestCase):
    names = ("load", "fetch_user")

    def write(self, source, proposed=None, *, comments=True, strings=True):
        args = {"path": "src/account.py", "content": proposed if proposed is not None
                else source.replace(*self.names)}
        return protect_arguments("write_file", args, source, self.names, comments=comments, strings=strings)

    def patch(self, source, anchor, replacement, **flags):
        args = {"path": "account.pyi", "old_string": anchor, "new_string": replacement, **flags}
        return protect_arguments("patch", args, source, self.names, comments=True, strings=True)

    def test_overbroad_rename_protects_comments_and_literals_not_live_references(self):
        before = (
            "from store import load\n"
            '__all__ = ["load"]\n'
            "# load is part of the public API\n"
            'def label(account):\n'
            '    """Call load.\n    Reuse load."""\n'
            '    log.warning("load failed")\n'
            '    return f"load={load(account)}"\n'
        )
        result = self.write(before)
        self.assertEqual(result, {"path": "src/account.py", "content": before.replace(
            "import load", "import fetch_user"
        ).replace('["load"]', '["fetch_user"]').replace("{load(", "{fetch_user(")})

    def test_selective_flags_existing_new_name_and_whole_words(self):
        before = 'x = load()  # load or fetch_user\nmessage = "load, fetch_user, loader"\n'
        proposed = 'x = fetch_user()  # fetch_user or fetch_user\nmessage = "fetch_user, fetch_user, loader"\n'
        self.assertEqual(self.write(before, proposed, strings=False)["content"], proposed.replace(
            "# fetch_user", "# load"))
        self.assertEqual(self.write(before, proposed, comments=False)["content"], proposed.replace(
            '"fetch_user,', '"load,'))
        self.assertIsNone(self.write(before, proposed, strings=False, comments=False))
        self.assertIsNone(self.write(before))  # Changes loader as well.

    def test_unicode_offsets_multiline_exports_and_f_string_expressions(self):
        before = (
            '이름 = "한글"; __all__: list[str] = [\n'
            '    "load", # load\n'
            ']\n'
            '__all__ += ["load"]\n'
            '__all__.append("load")\n'
            'text = f"값 load {{{{ {load():{load()}} }}}}"\n'
            "value = rb'load'\n"
            "x = load()"
        )
        self.assertEqual(self.write(before)["content"], before.replace('"load"', '"fetch_user"').replace(
            "load()", "fetch_user()"))

    def test_f_string_calls_change_but_literals_in_their_arguments_stay(self):
        for before in (
            'f"load {load(\'load\')}"',
            'f"값 load {load({\'load\': b\'load\'})!r:>{load(\'load\')}}"',
            'f"load {load(f\'load {load()}\')}"',
        ):
            with self.subTest(before=before):
                self.assertEqual(self.write(before)["content"], before.replace("load(", "fetch_user("))

    def test_exact_patch_retains_anchor_flags_and_unmatched_prefix_and_suffix(self):
        before = "load()\n# load\nx = load('load')\ny = load()\n"
        anchor = "# load\nx = load('load')"
        args = {"path": "account.pyi", "old_string": anchor, "new_string": anchor.replace(*self.names),
                "mode": "replace", "replace_all": False}
        original = args.copy()
        result = protect_arguments("patch", args, before, self.names, comments=True, strings=True)
        self.assertEqual(result, {**original, "new_string": "# load\nx = fetch_user('load')"})
        self.assertEqual(args, original)

    def test_only_protected_change_produces_a_nonempty_no_op(self):
        before = 's = "load"\n'
        result = self.patch(before, 'load', 'fetch_user')
        self.assertEqual(result["new_string"], result["old_string"])
        self.assertTrue(result["new_string"])
        self.assertEqual(self.write(before)["content"], before)

    def test_ambiguous_missing_or_fuzzy_patches_and_deletions_are_untouched(self):
        before = "load()\n# load\n"
        for anchor, new, flags in (
            ("load", "fetch_user", {}), ("#  load", "#  fetch_user", {}),
            ("# load", "", {}), ("", "fetch_user", {}), ("# load", "# fetch_user", {"replace_all": True}),
            ("# load", "# fetch_user", {"patch": "unrelated"}), ("# load", "# fetch_user", {"mode": "patch"}),
        ):
            with self.subTest(anchor=anchor, flags=flags):
                self.assertIsNone(self.patch(before, anchor, new, **flags))

    def test_skip_unrelated_syntax_changes_unknown_tools_unsafe_arguments_and_oversize(self):
        before = 'load("load")\n'
        for proposed in ('fetch_user("fetch_user") + 1\n', 'fetch_user("message")\n', 'load("load")\n',
                         'fetch_user("load")\n', 'fetch_user("fetch_user"\n', "", 11):
            with self.subTest(proposed=proposed):
                self.assertIsNone(self.write(before, proposed))
        for source in ("# load\nx = (", "x = '\x00load'", "# load" + " " * 65536, "__all__ = ['load']"):
            self.assertIsNone(self.write(source))
        for name, args in (
            ("read_file", {"path": "a.py", "content": "fetch_user('fetch_user')"}),
            ("write_file", {"path": "a.md", "content": 'fetch_user("fetch_user")\n'}),
            ("write_file", {"path": "a.py", "content": 'fetch_user("fetch_user")\n', "append": True}),
            ("patch", {"old_string": '"load"', "new_string": '"fetch_user"'}),
        ):
            with self.subTest(name=name, args=args):
                self.assertIsNone(protect_arguments(name, args, before, self.names, comments=True, strings=True))

    def test_no_backward_changes_or_partial_identifier_patches(self):
        self.assertIsNone(self.write("# load\nfetch_user()\n", "# fetch_user\nload()\n"))
        self.assertIsNone(self.patch("# download\n", "load", "fetch_user"))
        self.assertIsNone(self.patch("# load\n", "oad", "etch_user"))

    def test_no_final_newline_or_line_ending_normalization(self):
        before = 'name = "load"\r\nload()\r\n'
        self.assertEqual(self.write(before)["content"], before.replace("load()", "fetch_user()"))
        self.assertEqual(self.write(before.rstrip())["content"], before.rstrip().replace("load()", "fetch_user()"))
        self.assertIsNone(self.write("x = 'load'\r__all__ = ['load']\r"))

    def test_decline_changes_that_switch_live_code_to_literal_text(self):
        text = 'f"{f()}"  # f\n'
        self.assertIsNone(protect_arguments("write_file", {"path": "a.py", "content": text.replace("f", "r")},
                                           text, ("f", "r"), comments=True, strings=True))
