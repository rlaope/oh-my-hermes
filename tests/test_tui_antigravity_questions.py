"""Synthetic ACP v1 elicitation/create requests. No agent, credentials or network."""
from __future__ import annotations

import unittest

from omh.tui.antigravity_questions import Question
from omh.tui.keys import BACKSPACE, CHAR, DOWN, ENTER, ESCAPE, LEFT, PAGE_DOWN, PAGE_UP, TAB, UP, Key, Paste
from omh.tui.theme import DEFAULT_THEME
from omh.tui.width import line_width


def form(**properties):
    return {"mode": "form", "sessionId": "test", "message": "What should we call it?",
            "requestedSchema": {"type": "object", "properties": properties, "required": list(properties)}}


class QuestionTests(unittest.TestCase):
    def paint(self, question, cols=80, rows=24):
        lines = question.lines(cols, rows, DEFAULT_THEME)
        # The live frame reserves a terminal row and its own info line.
        self.assertLessEqual(len(lines), max(rows - 2, 1))
        self.assertTrue(all(line_width(line) <= cols for line in lines))
        return "\n".join("".join(span.text for span in line) for line in lines)

    def change(self, question, key):
        generation = question.generation
        self.assertIsNone(question.key(key))
        self.assertGreater(question.generation, generation)
        self.assertIsNone(question.key(Key(ENTER)), "a queued Enter acted before the next paint")

    def test_text_needs_a_visible_editable_review_and_fresh_enter(self):
        q = Question.read(form(name={"type": "string", "title": "Project name"}))
        self.assertIsNone(q.key(Key(ENTER)))
        screen = self.paint(q)
        for label in ("Antigravity", "What should we call it?", "Project name", "Esc", "decline"):
            self.assertIn(label, screen)
        self.assertIsNone(q.key(Key(ENTER)))  # empty required field
        initial = q.generation
        for event in (Paste("Café!"), Key(BACKSPACE), Key(CHAR, "s")):
            self.assertIsNone(q.key(event))
        self.assertEqual(q.generation, initial)  # don't drain the middle of a typed word
        self.change(q, Key(ENTER))
        first_review = self.paint(q)
        self.assertIn("Review", first_review)
        self.assertIn("Cafés", first_review)
        self.change(q, Key(LEFT))
        self.assertIn("Cafés", self.paint(q))
        q.key(Key(BACKSPACE))
        self.change(q, Key(ENTER))
        self.assertIn("Café", self.paint(q))
        for event in (Paste("\r"), Key(ENTER, ctrl=True), Key(ENTER, shift=True), Key(ENTER, alt=True)):
            self.assertIsNone(q.key(event))
        self.assertEqual(q.key(Key(ENTER)), {"action": "accept", "content": {"name": "Café"}})
        self.assertIsNone(q.key(Key(ENTER)))

    def test_only_bounded_session_forms_with_visible_labels_and_known_fields(self):
        good = form(name={"type": "string"})
        schema = good["requestedSchema"]
        for params in (None, {}, {**good, "mode": "url"}, {**good, "mode": None}, {**good, "sessionId": ""},
                       {**good, "requestId": 1}, {**good, "toolCallId": []}, {**good, "message": "\u200b\t"},
                       {**good, "message": "x" * 10000}, {**good, "requestedSchema": []},
                       {**good, "requestedSchema": {**schema, "type": "array"}},
                       {**good, "requestedSchema": {**schema, "properties": {}}},
                       form(**{str(i): {"type": "string"} for i in range(100)})):
            with self.subTest(keys=list(params) if params else None), self.assertRaises(ValueError):
                Question.read(params)
        for required in (["unknown"], ["name", "name"], "name", [{}]):
            with self.subTest(required=required), self.assertRaises(ValueError):
                Question.read({**good, "requestedSchema": {**schema, "required": required}})
        for bad in (None, {}, {"type": "object"}, {"type": "boolean"}, {"type": "integer"},
                    {"type": "string", "title": "\x1b[0m"}, {"type": "string", "description": "x" * 5000},
                    {"type": "string", "minLength": True}, {"type": "string", "maxLength": -1},
                    {"type": "string", "minLength": 9, "maxLength": 2}, {"type": "string", "pattern": ".+"},
                    {"type": "string", "default": []}, {"type": "string", "format": "password"}):
            with self.subTest(kind=type(bad)), self.assertRaises(ValueError):
                Question.read(form(name=bad))

    def test_no_url_secret_permission_or_action_requests(self):
        good = form(name={"type": "string"})
        for key in ("url", "elicitationId", "toolCall", "options", "action", "command"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                Question.read({**good, key: "unavailable"})
        for name in ("apiKey", "password", "access_token", "privateKey", "secret", "approve", "permission",
                     "allow_once", "command", "url", "not\nvisible"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                Question.read(form(**{name: {"type": "string", "title": "Name"}}))
        for label in ("Paste recovery code", "API key?", "PAss\u202eword", "Grant access?", "Allow once?",
                      "Open https://example.invalid", "Credit card number", "Approve this command?",
                      "ＰＡＳＳＷＯＲＤ", "May I run this tool?", "Sign in", "One-time code"):
            with self.subTest(label=label), self.assertRaises(ValueError):
                Question.read({**good, "message": label})
            with self.subTest(description=label), self.assertRaises(ValueError):
                Question.read(form(name={"type": "string", "description": label}))

    def test_text_bounds_and_optional_omission(self):
        params = form(name={"type": "string", "minLength": 2, "maxLength": 4}, note={"type": "string"})
        params["requestedSchema"]["required"] = ["name"]
        q = Question.read(params)
        self.paint(q)
        for event in (Paste("a"), Paste("x" * 10000), Key(ENTER)):
            self.assertIsNone(q.key(event))
        self.assertIn("2", self.paint(q))
        q.key(Paste("bcd"))
        q.key(Key(CHAR, "e"))
        self.change(q, Key(ENTER))
        self.assertIn("note", self.paint(q))
        self.change(q, Key(ENTER))
        self.assertIn("abcd", self.paint(q))
        self.assertEqual(q.key(Key(ENTER)), {"action": "accept", "content": {"name": "abcd"}})

    def test_cancel_and_explicit_decline_return_no_answers(self):
        for key, action in ((Key(ESCAPE), "cancel"), (Key(CHAR, "c", ctrl=True), "cancel"),
                            (Key(CHAR, "d", ctrl=True), "decline")):
            q = Question.read(form(name={"type": "string"}))
            self.paint(q)
            q.key(Paste("private draft"))
            self.change(q, Key(ENTER))
            self.paint(q)
            self.assertEqual(q.key(key), {"action": action})
            self.assertIsNone(q.key(Key(ENTER)))

    def test_single_then_multi_use_exact_values_not_titles_and_can_be_revised(self):
        params = form(
            layout={"type": "string", "title": "Page layout", "oneOf": [
                {"const": "stack", "title": "Stacked"},
                {"const": "side-by-side", "title": "Columns", "description": "Wide displays"}]},
            views={"type": "array", "items": {"type": "string", "enum": ["log", "plan", "tree"]},
                   "minItems": 1, "maxItems": 2})
        params["toolCallId"] = "ask_question_1"
        q = Question.read(params)
        params["requestedSchema"]["properties"]["layout"]["oneOf"][1]["const"] = "changed"
        screen = self.paint(q)
        for text in ("Page layout", "Stacked", "Columns", "Wide displays"):
            self.assertIn(text, screen)
        self.assertIsNone(q.key(Paste("2\r")))
        self.change(q, Key(DOWN))
        self.assertIn("›", self.paint(q))
        self.change(q, Key(ENTER))
        self.assertIn("Space", self.paint(q))
        self.assertIsNone(q.key(Key(ENTER)))  # below minimum
        self.assertIn("Select", self.paint(q))
        for key in (Key(CHAR, " "), Key(DOWN), Key(DOWN), Key(CHAR, " "), Key(UP)):
            self.change(q, key)
            self.paint(q)
        self.assertIsNone(q.key(Key(CHAR, " ")))  # above maximum
        self.assertIn("2", self.paint(q))
        self.change(q, Key(ENTER))
        review = self.paint(q)
        for text in ("Review", "Columns", "side-by-side", "log", "tree"):
            self.assertIn(text, review)
        self.assertNotIn('"plan"', review)
        for key in (Key(LEFT), Key(TAB, shift=True), Key(UP), Key(ENTER), Key(ENTER)):
            self.change(q, key)
            review = self.paint(q)
        self.assertIn("Stacked", review)
        self.assertEqual(q.key(Key(ENTER)), {"action": "accept", "content": {"layout": "stack", "views": ["log", "tree"]}})

    def test_plain_enum_titled_anyof_and_text_defaults_are_editable(self):
        q = Question.read(form(
            colour={"type": "string", "enum": ["blue", "green"], "default": "green"},
            fruit={"type": "array", "items": {"anyOf": [{"const": "a", "title": "Apple"},
                                                         {"const": "b", "title": "Pear"}]}, "default": ["a"]},
            name={"type": "string", "default": "Sample"}))
        self.paint(q)
        self.change(q, Key(ENTER))
        self.assertIn("Pear", self.paint(q))
        for key in (Key(DOWN), Key(CHAR, " "), Key(UP), Key(CHAR, " "), Key(ENTER)):
            self.change(q, key)
            self.paint(q)
        q.key(Key(CHAR, "!"))
        self.change(q, Key(ENTER))
        self.assertIn("Sample!", self.paint(q))
        self.assertEqual(q.key(Key(ENTER)), {"action": "accept", "content": {
            "colour": "green", "fruit": ["b"], "name": "Sample!"}})

    def test_optional_single_selection_has_an_explicit_skip(self):
        params = form(style={"type": "string", "enum": ["one", "two"]})
        del params["requestedSchema"]["required"]
        q = Question.read(params)
        self.assertIn("skip", self.paint(q))
        self.change(q, Key(TAB))
        self.assertIn("skipped", self.paint(q))
        self.assertEqual(q.key(Key(ENTER)), {"action": "accept", "content": {}})

    def test_malformed_or_ambiguous_choices_are_not_downgraded_to_text(self):
        choice = {"type": "string", "enum": ["a", "b"]}
        many = {"type": "array", "items": choice}
        named = {"const": "red", "title": "Red"}
        for bad in ({**choice, "enum": []}, {**choice, "enum": ["a", "a"]}, {**choice, "enum": [1]},
                    {**choice, "enum": [str(i) for i in range(100)]}, {**choice, "enum": ["x" * 5000]},
                    {**choice, "enum": ["a\n"]}, {**choice, "enum": ["allow_always"]},
                    {**choice, "default": "c"}, {**choice, "oneOf": [named]},
                    {"type": "string", "oneOf": [{"title": "Missing"}]},
                    {"type": "string", "oneOf": [{**named, "title": " "}]},
                    {"type": "string", "oneOf": [{**named, "description": "Password?"}]},
                    {"type": "string", "oneOf": [named, {"const": "blue", "title": "\x1b[31mRed"}]},
                    {"type": "string", "oneOf": [named, {"const": "red", "title": "Other"}]},
                    {**many, "items": None}, {**many, "items": {"type": "string"}},
                    {**many, "items": {"oneOf": [named]}}, {**many, "items": {"anyOf": []}},
                    {**many, "minItems": 3}, {**many, "maxItems": False}, {**many, "default": ["a", "a"]},
                    {**many, "default": ["c"]}, {**many, "maxItems": 1, "default": ["a", "b"]}):
            with self.subTest(keys=list(bad)), self.assertRaises(ValueError):
                Question.read(form(field=bad))

    def test_paged_review_requires_all_pages_and_a_fresh_enter_on_the_last(self):
        q = Question.read(form(note={"type": "string"}))
        self.paint(q, 40, 9)
        answer = "Q" * 900 + " very last word"
        self.assertIsNone(q.key(Paste(answer)))
        self.assertIn("last word", self.paint(q, 40, 9))
        self.change(q, Key(ENTER))
        page = self.paint(q, 40, 9)
        self.assertIn("PgDn", page)
        self.assertNotIn("last word", page)
        seen = []
        for _ in range(30):
            seen.append(page)
            if "Enter send" in page:
                break
            self.assertIsNone(q.key(Key(ENTER)))
            self.change(q, Key(PAGE_DOWN))
            page = self.paint(q, 40, 9)
        self.assertIn("last word", page)
        self.assertIn("Enter send", page)
        self.assertEqual("".join(seen).count("Q"), 900)
        self.change(q, Key(PAGE_UP))
        self.assertNotIn("Enter send", self.paint(q, 40, 9))
        self.change(q, Key(PAGE_DOWN))
        self.assertEqual(self.paint(q, 40, 9), page)
        self.assertEqual(q.key(Key(ENTER)), {"action": "accept", "content": {"note": answer}})

    def test_resize_disarms_review_and_tiny_screen_blocks_hidden_actions(self):
        q = Question.read(form(size={"type": "string", "enum": ["small", "large"]}))
        self.paint(q)
        self.change(q, Key(ENTER))
        self.assertIn("Enter send", self.paint(q))
        before = q.generation
        self.assertIn("Enlarge", self.paint(q, 12, 4))
        self.assertGreater(q.generation, before)
        for event in (Key(DOWN), Key(ENTER), Paste("large")):
            self.assertIsNone(q.key(event))
        self.assertNotIn("Enter send", self.paint(q))
        self.change(q, Key(ENTER))
        self.assertIn("Enter send", self.paint(q))
        self.assertEqual(q.key(Key(ENTER)), {"action": "accept", "content": {"size": "small"}})
        q = Question.read(form(name={"type": "string"}))
        self.paint(q, 1, 1)
        self.assertEqual(q.key(Key(ESCAPE)), {"action": "cancel"})

    def test_choice_cursor_follows_page_and_never_commits_an_offscreen_option(self):
        q = Question.read(form(style={"type": "string", "enum": [f"style-{n:02}" for n in range(16)]}))
        self.assertIn("style-00", self.paint(q, 40, 10))
        self.change(q, Key(PAGE_DOWN))
        self.assertNotIn("style-00", self.paint(q, 40, 10))
        generation = q.generation
        self.assertIsNone(q.key(Key(ENTER)))
        self.assertEqual(q.generation, generation)
        for index in range(1, 16):
            self.change(q, Key(DOWN))
            self.assertIn(f"› style-{index:02}", self.paint(q, 40, 10))
        self.change(q, Key(ENTER))
        self.assertIn("style-15", self.paint(q, 40, 10))
        self.assertEqual(q.key(Key(ENTER)), {"action": "accept", "content": {"style": "style-15"}})

    def test_clean_presentation_and_strict_wire_identity(self):
        params = form(colour={"type": "string", "oneOf": [
            {"title": "\x1b[31m赤\x1b[0m\u202e", "const": "red", "description": "Deep\tred"}]})
        params.update(message="Pick\na\rcolour\x00", _meta={"opaque": "not a label"})
        params["requestedSchema"].update(title="Theme", description="For\u2028the menu")
        q = Question.read(params)
        for _ in range(2):
            screen = self.paint(q)
            self.assertIn("Pick a colour", screen)
            self.assertIn("For the menu", screen)
            self.assertIn("赤", screen)
            self.assertNotIn("not a label", screen)
            self.assertTrue(screen.replace("\n", "").isprintable())
            if "Review" not in screen:
                self.change(q, Key(ENTER))
        self.assertEqual(q.key(Key(ENTER)), {"action": "accept", "content": {"colour": "red"}})

    def test_unsafe_paste_does_not_edit_or_advance_and_typed_values_are_not_commands(self):
        q = Question.read(form(name={"type": "string"}))
        self.paint(q)
        for text in ("one\rtwo", "\x1b[2J", "a\u202eb", "\ud800"):
            self.assertIsNone(q.key(Paste(text)))
        self.assertIsNone(q.key(Key(ENTER)))
        self.assertIsNone(q.key(Paste("/help")))
        self.change(q, Key(ENTER))
        self.assertIn("/help", self.paint(q))
        self.assertEqual(q.key(Key(ENTER)), {"action": "accept", "content": {"name": "/help"}})

    def test_nullable_optional_constraints_and_indistinguishable_names(self):
        props = {"name": {"type": "string", "pattern": None, "format": None, "oneOf": None}}
        params = form(**props)
        params["requestedSchema"] = {"required": None, "properties": props}
        with self.subTest("nullable"):
            self.assertIn("optional", self.paint(Question.read(params)))
        with self.subTest("ambiguous"), self.assertRaises(ValueError):
            Question.read(form(**{name: {"type": "string"} for name in ("Café", "Cafe\u0301")}))
        with self.subTest("invalid default"), self.assertRaises(ValueError):
            Question.read(form(name={"type": "string", "minLength": 2, "default": ""}))

    def test_no_control_shortcut_or_credential_shaped_text_can_be_sent(self):
        q = Question.read(form(name={"type": "string"}))
        self.paint(q)
        q.key(Paste("sk-" + "example" * 2))
        self.assertIsNone(q.key(Key(ENTER)))
        self.assertIn("credentials", self.paint(q))
        q.key(Key(CHAR, "u", ctrl=True))
        q.key(Key(CHAR, "j", ctrl=True, shift=True))
        q.key(Paste("ordinary"))
        self.change(q, Key(ENTER))
        self.paint(q)
        self.assertEqual(q.key(Key(ENTER)), {"action": "accept", "content": {"name": "ordinary"}})
