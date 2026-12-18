"""The offline FAQ workflow reports counts, never issue text or private identifiers."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from datetime import date
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.site_faq import review


class FaqReviewTests(unittest.TestCase):
    def test_distinct_public_issues_only_and_reviewed_rule_hints(self):
        sample = [{"number": 3725, "title": "PRIVATE"},
                  {"number": 3725, "title": "resume broken"},
                  {"number": 7654321, "title": "터미널 작업 이어받기 PRIVATE", "state": "closed"},
                  {"number": 7654322, "title": "resume", "kind": "pr"},
                  {"number": 7654323, "title": "other question"}]
        result = review.candidates(sample, ["plugin_hooks", "plugin_hooks"])
        self.assertEqual(result["issues_reviewed"], 3)
        self.assertEqual(result["unmatched"], 1)
        self.assertEqual(result["candidates"], [
            {"faq": "resume-work", "distinct_issues": 2, "reviewed_rules": []},
            {"faq": "setup-check", "distinct_issues": 0, "reviewed_rules": ["plugin_hooks"]},
        ])
        for marker in ("PRIVATE", "3725", "7654321"):
            self.assertNotIn(marker, json.dumps(result))
        self.assertEqual(review.candidates(sample[:2], [])["candidates"], [])

    def test_invalid_inputs_fail_without_disclosing_observations(self):
        for row in ({"number": True, "title": "private"}, {"number": 1, "title": "x" * 1025},
                    {"number": 2, "title": "title", "body": "private"}):
            with self.assertRaises(ValueError):
                review.candidates([row], [])
        with TemporaryDirectory() as folder:
            file = Path(folder) / "data.json"
            for value in ('["PRIVATE"]', '{"a":1,"a":2}', " " * 2_000_001):
                file.write_text(value, encoding="utf-8")
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit) as error:
                    review.main(["candidates", "--rules", str(file)])
                self.assertEqual(error.exception.code, 2)
                self.assertEqual(out.getvalue(), "")
                self.assertNotIn("PRIVATE", err.getvalue())

    def test_issue_hints_in_each_added_faq_language(self):
        titles = ['Nach dem Neustart', 'Reiniciar', 'Redémarrage', 'Riavvio', 'Reiniciar o app', 'Перезапуск']
        result = review.candidates([{'number': n, 'title': title} for n, title in enumerate(titles, 10000)], [])
        self.assertEqual(result['candidates'], [{'faq': 'restart-check', 'distinct_issues': 6, 'reviewed_rules': []}])

    def test_matrix_uses_visible_localized_questions_by_id(self):
        with TemporaryDirectory() as folder:
            site = Path(folder)
            for locale in review.LANGUAGES:
                file = site / ("" if locale == "en" else locale) / "faq/index.html"
                file.parent.mkdir(parents=True)
                content = [f'<section class="faq-page__item" id="{key}"><h2>{locale} {key}?</h2><p>Answer.</p></section>'
                           for key in reversed(review.TOPICS)]
                file.write_text("".join(content), encoding="utf-8")
            rows = review.matrix(site)["checks"]
            self.assertEqual(len({r["reference"] for r in rows}), 80)
            self.assertEqual(rows[0]["reference"], "https://omher.app/faq/#first-task")
            self.assertEqual(rows[-1]["reference"], "https://omher.app/ru/faq/#safe-report")
            for row in rows:
                self.assertEqual(row["question"], f"{row['language']} {row['faq']}?")
                self.assertIsNone(row["citation"])
            for broken in (content[1:], content + content[:1]):
                file.write_text("".join(broken), encoding="utf-8")
                with self.assertRaises(ValueError):
                    review.matrix(site)

    def test_matched_windows_skip_deployment_day_and_keep_unknowns(self):
        data = review.template(date(2026, 12, 18))
        self.assertEqual(data["before"]["start"], "2026-11-20")
        self.assertEqual(data["before"]["end"], "2026-12-17")
        self.assertEqual(data["after"]["start"], "2026-12-19")
        self.assertEqual(data["after"]["end"], "2027-01-15")
        data["before"]["ko"]["google_search_clicks"] = 5
        data["after"]["ko"]["google_search_clicks"] = 0
        data["after"]["ko"]["bing_ai_citations"] = 0
        change = review.compare(data)["after_minus_before"]
        self.assertEqual(change["ko"]["google_search_clicks"], -5)
        self.assertIsNone(change["ko"]["bing_ai_citations"])
        self.assertIsNone(change["en"]["google_search_clicks"])

    def test_bad_windows_and_inconsistent_counts_are_rejected(self):
        for key, value in (("end", "2026-12-18"), ("unexpected", 0),
                           ("support", {"issues_reviewed": 2, "repeat_questions": 3}),
                           ("support", {"issues_reviewed": None, "repeat_questions": 0})):
            data = review.template(date(2026, 12, 18))
            data["before"][key] = value
            with self.assertRaises(ValueError):
                review.compare(data)
        for value in (True, -1, 1.5):
            data = review.template(date(2026, 12, 18))
            data["after"]["en"]["google_ai_impressions"] = value
            with self.assertRaises(ValueError):
                review.compare(data)
