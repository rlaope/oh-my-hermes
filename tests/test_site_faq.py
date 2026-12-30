"""The /faq/ page on omher.app and its structured data.

These tests check that FAQPage semantic metadata matches the visible
questions and answers word for word, and that its install commands match
those served by the home page. They do not guarantee quotation or ranking
by any search or answer engine.
"""

from __future__ import annotations

from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
import unittest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SITE = PROJECT_ROOT / "site"
FAQ = SITE / "faq" / "index.html"
CANONICAL = "https://omher.app/faq/"


def _norm(text: str) -> str:
    return " ".join(text.split())


class _FaqParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.jsonld: list[str] = []
        self.canonical = ""
        self.items: list[dict[str, str]] = []
        self.anchors: list[str] = []
        self._in_jsonld = False
        self._in_item = False
        self._field: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key: value or "" for key, value in attrs}
        if tag == "script" and values.get("type") == "application/ld+json":
            self._in_jsonld = True
            self.jsonld.append("")
        elif tag == "link" and values.get("rel") == "canonical":
            self.canonical = values.get("href", "")
        elif tag == "a":
            self.anchors.append(values.get("href", ""))
        elif tag == "section" and "faq-page__item" in values.get("class", "").split():
            self._in_item = True
            self.items.append({"id": values["id"], "q": "", "a": ""})
        elif self._in_item and tag == "h2":
            self._field = "q"
        elif self._in_item and tag == "p":
            self._field = "a"

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self._in_jsonld = False
        elif tag in {"h2", "p"}:
            self._field = None
        elif tag == "section":
            self._in_item = False

    def handle_data(self, data: str) -> None:
        if self._in_jsonld:
            self.jsonld[-1] += data
        if self._field:
            self.items[-1][self._field] += data


def _page() -> _FaqParser:
    parser = _FaqParser()
    parser.feed(FAQ.read_text(encoding="utf-8"))
    return parser


def _graph(page: _FaqParser) -> dict[str, dict]:
    nodes: dict[str, dict] = {}
    for block in page.jsonld:
        data = json.loads(block)
        for node in data.get("@graph", [data]):
            nodes[node["@type"]] = node
    return nodes


class SiteFaqTests(unittest.TestCase):
    def test_reviewed_sources_and_generated_navigation_are_current(self):
        from unittest.mock import patch
        with patch.object(sys, "path", [str(PROJECT_ROOT / "tools"), *sys.path]):
            import render_site_faq as renderer
            from site_faq.navigation import GROUPS, SHORTCUTS
        source = FAQ.read_text(encoding="utf-8")
        self.assertEqual(renderer.render(source), source)
        ids = [item["id"] for item in _page().items]
        self.assertEqual(ids, [key for group in GROUPS for key in group])
        self.assertEqual(len(ids), 25)
        self.assertEqual([q["url"] for q in _graph(_page())["FAQPage"]["mainEntity"]],
                         [CANONICAL + "#" + key for key in ids])
        self.assertEqual([a for a in _page().anchors if a.startswith("#") and a != "#content"],
                         ["#" + key for key in (*SHORTCUTS, *ids)])
        # Changing only visible copy must invalidate both generated projections.
        revised = source.replace("<h2>What does Oh My Hermes add to Hermes Agent?</h2>",
                                 "<h2>What does OMH add to Hermes?</h2>")
        self.assertNotEqual(revised, source)
        self.assertEqual(renderer.render(revised).count("What does OMH add to Hermes?"), 3)
        for broken in (source.replace('id="license"', 'id="install"'),
                       source.replace('id="models"', 'id="unknown"'),
                       source.replace("<!-- faq:nav:end -->", "")):
            with self.assertRaises(ValueError):
                renderer.render(broken)

    def test_support_and_release_guidance(self):
        answers = {item["id"]: item["a"] for item in _page().items}
        self.assertIn("omh doctor", answers["setup-check"])
        for term in ("Agents", "DAG", "Persistent", "Goal", "/persistent background"):
            self.assertIn(term, answers["workflows"])
        self.assertIn("development branch", answers["diagnostics"])
        self.assertIn("v5.0.7", answers["diagnostics"])
        self.assertIn("tokens", answers["safe-report"])
        support = (PROJECT_ROOT / "SUPPORT.md").read_text(encoding="utf-8")
        for destination in ("https://discord.gg/SuwJxE84j", "https://github.com/rlaope/oh-my-hermes/issues/new/choose"):
            self.assertIn(destination, support)
            self.assertIn(destination, _page().anchors)
        self.assertIn("https://github.com/rlaope/oh-my-hermes/blob/main/SECURITY.md", _page().anchors)

    def test_page_exists_with_one_h1(self) -> None:
        text = FAQ.read_text(encoding="utf-8")
        self.assertEqual(text.count("<h1"), 1)
        self.assertEqual(_page().canonical, CANONICAL)

    def test_structured_data_is_a_faq_page(self) -> None:
        nodes = _graph(_page())
        self.assertIn("FAQPage", nodes)
        for question in nodes["FAQPage"]["mainEntity"]:
            self.assertEqual(question["@type"], "Question")
            self.assertEqual(question["acceptedAnswer"]["@type"], "Answer")
            self.assertNotRegex(question["acceptedAnswer"]["text"], r"<[a-z/]")

    def test_structured_data_matches_the_visible_questions_and_answers(self) -> None:
        page = _page()
        entities = _graph(page)["FAQPage"]["mainEntity"]
        h2_count = FAQ.read_text(encoding="utf-8").count("<h2")
        self.assertEqual(len(entities), h2_count)
        self.assertEqual(len(entities), len(page.items))
        for entity, item in zip(entities, page.items):
            with self.subTest(question=entity["name"]):
                self.assertEqual(_norm(entity["name"]), _norm(item["q"]))
                self.assertEqual(_norm(entity["acceptedAnswer"]["text"]), _norm(item["a"]))
                self.assertTrue(40 <= len(_norm(item["a"]).split()) <= 80)

    def test_breadcrumb_ends_at_the_canonical_url(self) -> None:
        page = _page()
        crumbs = _graph(page)["BreadcrumbList"]["itemListElement"]
        self.assertEqual([crumb["position"] for crumb in crumbs], list(range(1, len(crumbs) + 1)))
        self.assertEqual(crumbs[0]["item"], "https://omher.app/")
        self.assertEqual(crumbs[-1]["item"], page.canonical)

    def test_install_commands_match_the_home_page(self) -> None:
        home = (SITE / "index.html").read_text(encoding="utf-8")
        unix = re.search(r'<code id="cmd-unix"[^>]*>([^<]+)</code>', home).group(1)
        win = re.search(r'<code id="cmd-win"[^>]*>([^<]+)</code>', home).group(1)
        # The Mac window holds omher's own command. Windows gets an installer
        # file on the home, and the command stays in the answer.
        omher = re.search(r'class="macdlg__cmd"><code>([^<]+)</code>', home).group(1)
        omher_win = "https://omher.app/omher.ps1"
        answer = next(item["a"] for item in _page().items if item["id"] == "install")
        for command in (unix, win, omher, omher_win):
            with self.subTest(command=command):
                self.assertIn(command, answer)
        self.assertIn("omh setup", answer)

    def test_links_are_https_or_root_absolute(self) -> None:
        anchors = _page().anchors
        self.assertTrue(anchors)
        for href in anchors:
            with self.subTest(href=href):
                self.assertTrue(
                    href.startswith("https://") or href.startswith("/") or href.startswith("#"),
                    href,
                )
                self.assertFalse(href.startswith("//"), href)

    def test_page_is_listed_and_linked(self) -> None:
        self.assertIn(f"<loc>{CANONICAL}</loc>", (SITE / "sitemap.xml").read_text(encoding="utf-8"))
        self.assertIn('href="/faq/"', (SITE / "docs" / "index.html").read_text(encoding="utf-8"))
        footer = (SITE / "index.html").read_text(encoding="utf-8").split("<footer", 1)[1]
        self.assertIn('href="faq/"', footer)


if __name__ == "__main__":
    unittest.main()
