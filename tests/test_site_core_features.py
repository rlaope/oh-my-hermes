"""Core feature editorial contracts and links against same-run generated pages."""
from __future__ import annotations

from html import unescape
from html.parser import HTMLParser
import importlib.util
import json
from pathlib import Path
import re
import unittest
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
ORIGIN = "https://omher.app"
ROUTES = ("/docs/memory/", "/docs/skill-router/", "/docs/plugin/", "/docs/tui/", "/features/")


def plain(text: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", text)).split())


def extract(pattern: str, text: str) -> str:
    match = re.search(pattern, text, re.S)
    assert match is not None, pattern
    return match.group(1)


class Links(HTMLParser):
    def __init__(self, text: str):
        super().__init__()
        self.links: list[str] = []
        self.ids: list[str] = []
        self.images: list[dict[str, str]] = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        a = {key: value for key, value in attrs if value is not None}
        if "id" in a:
            self.ids.append(a["id"])
        if tag == "a" and "href" in a:
            self.links.append(a["href"])
        if tag == "img":
            self.images.append(a)


def generated_pages() -> dict[Path, str]:
    modules = []
    for name in ("render_site_skills", "render_site_use_cases"):
        spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        modules.append(module)
    records = modules[0].records()
    return {**modules[0].pages(records), **modules[1].pages(records)}


class SiteCoreFeaturesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pages = {route: (SITE / route.strip("/") / "index.html").read_text(encoding="utf-8") for route in ROUTES}
        cls.dag = (SITE / "docs/dag-ulw/index.html").read_text(encoding="utf-8")
        # Generated link targets MUST come from these renders, never committed stale HTML.
        cls.rendered = generated_pages()

    def test_unique_metadata_first_definitions_and_headings(self):
        titles, definitions = [], []
        for route, text in self.pages.items():
            with self.subTest(route=route):
                self.assertEqual(re.findall(r'<link rel="canonical" href="([^"]+)">', text), [ORIGIN + route])
                self.assertEqual(len(re.findall(r"<h1[ >]", text)), 1)
                title = extract(r"<title>(.*?)</title>", text)
                titles.append(title)
                self.assertLessEqual(len(title), 70)
                description = extract(r'<meta name="description" content="([^"]+)"', text)
                self.assertTrue(50 <= len(description) <= 230)
                hero = extract(r'(<header class="docs-hero.*?</header>)', text)
                definition = plain(extract(r"<p>(.*?)</p>", hero)).split(". ")[0]
                definitions.append(definition)
                self.assertRegex(definition, r"(?:OMH|router|plugin|TUI|features)")
                self.assertGreater(len(definition.split()), 12)
                self.assertRegex(hero, r'https://github.com/rlaope/oh-my-hermes/blob/[a-f0-9]{40}/')
        self.assertEqual(len(set(titles)), len(ROUTES))
        self.assertEqual(len(set(definitions)), len(ROUTES))

    def test_breadcrumbs_end_at_canonical(self):
        for route, text in self.pages.items():
            with self.subTest(route=route):
                blocks = [json.loads(b) for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>', text, re.S)]
                crumbs = [b for b in blocks if b.get("@type") == "BreadcrumbList"]
                self.assertEqual(len(crumbs), 1)
                items = crumbs[0]["itemListElement"]
                self.assertEqual((items[0]["name"], items[0]["item"]), ("Home", ORIGIN + "/"))
                self.assertEqual(items[-1]["item"], ORIGIN + route)
                self.assertEqual([i["position"] for i in items], list(range(1, len(items) + 1)))

    def test_internal_links_and_new_anchors_resolve(self):
        for route, text in {**self.pages, "/docs/dag-ulw/": self.dag}.items():
            parsed = Links(text)
            self.assertEqual(len(parsed.ids), len(set(parsed.ids)), route)
            for href in parsed.links:
                with self.subTest(route=route, href=href):
                    link = urlsplit(href)
                    if link.netloc and link.netloc != "omher.app":
                        continue
                    self.assertTrue(href.startswith(("/", "#", ORIGIN + "/")), href)
                    target_route = link.path or route
                    target = SITE / target_route.lstrip("/")
                    if target_route.endswith("/"):
                        target /= "index.html"
                    if target in self.rendered:
                        target_text = self.rendered[target]
                    else:
                        self.assertTrue(target.is_file(), href)
                        target_text = target.read_text(encoding="utf-8") if link.fragment else ""
                    if link.fragment:
                        self.assertIn(unquote(link.fragment), Links(target_text).ids, href)

    def test_sitemap_adds_exact_five_routes_without_graph_alias(self):
        tree = ET.parse(SITE / "sitemap.xml")
        urls = [e.text or "" for e in tree.findall("{*}url/{*}loc")]
        self.assertEqual(len(urls), len(set(urls)))
        for route in ROUTES:
            self.assertEqual(urls.count(ORIGIN + route), 1)
        self.assertEqual(urls.count(ORIGIN + "/docs/dag-ulw/"), 1)
        self.assertFalse(any("graph-engineering" in u for u in urls))
        self.assertFalse((SITE / "graph-engineering").exists())
        self.assertFalse((SITE / "docs/graph-engineering").exists())

    def test_faq_answers_match_visible_text_including_dag(self):
        for route, text in {**self.pages, "/docs/dag-ulw/": self.dag}.items():
            blocks = [json.loads(b) for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>', text, re.S)]
            for block in blocks:
                if block.get("@type") != "FAQPage":
                    continue
                for question in block["mainEntity"]:
                    q = re.escape(question["name"])
                    visible = re.search(rf"<h3>{q}</h3>\s*<p>(.*?)</p>", text, re.S)
                    self.assertIsNotNone(visible, (route, q))
                    assert visible is not None
                    self.assertEqual(plain(visible.group(1)), plain(question["acceptedAnswer"]["text"]), route)

    def test_memory_distinguishes_read_only_advice_from_direct_writes(self):
        text = plain(self.pages["/docs/memory/"].split("</head>")[1])
        self.assertNotRegex(text.lower(), r"never read|does not read.*hermes")
        self.assertIn("without directly rewriting Hermes-owned memory files", text)
        self.assertIn("read-only snapshot", text)
        self.assertIn("Hermes' native memory tool remains the editing surface", text)
        for concept in ("review", "scope", "budget", "JSON", "SQLite", "Drawer", "bitemporal", "model use"):
            self.assertIn(concept, text)

    def test_router_guidance_loading_and_execution_remain_distinct(self):
        text = plain(self.pages["/docs/skill-router/"].split("</head>")[1])
        for concept in ("dispatch", "clarify", "fallback", "skill_view", "not a routing decision", "not proof", "model routing", "operational traffic"):
            self.assertIn(concept, text)
        self.assertNotIn("100%", text)
        self.assertIn('lang="ko"', self.pages["/docs/skill-router/"])

    def test_plugin_and_tui_ownership_and_stop_limits(self):
        plugin = plain(self.pages["/docs/plugin/"])
        for concept in ("provider slot", "foreign ownership", "stock Hermes", "Observed loading", "Observed feature execution", "Observed platform behavior"):
            self.assertIn(concept, plugin)
        tui = plain(self.pages["/docs/tui/"])
        for concept in ("parent's turn only", "children can continue", "never automatically resends", "stdio", "shared-gateway", "Vim INSERT", "model calls, tool execution, and approvals"):
            self.assertIn(concept, tui)
        for command in ("omh --resume", "omh --continue", "omh -p"):
            self.assertIn(command, tui)
        image = Links(self.pages["/docs/tui/"]).images[0]
        self.assertTrue((SITE / image["src"].lstrip("/")).is_file())
        for attr in ("width", "height", "alt", "loading"):
            self.assertTrue(image.get(attr))
        self.assertEqual(image["loading"], "lazy")

    def test_graph_engineering_has_one_guide_and_parent_fast_verification(self):
        title = extract(r"<title>(.*?)</title>", self.dag)
        h1 = extract(r"<h1>(.*?)</h1>", self.dag)
        for value in (title, h1):
            self.assertIn("Graph Engineering", value)
            self.assertIn("DAG", value)
            self.assertNotIn("dag-ulw", value)
        self.assertIn("<code>/dag</code> alone", self.dag)
        self.assertIn("<code>/dag-ulw</code>", self.dag)
        self.assertIn("<code>dag ulw</code>", self.dag)
        self.assertIn("<code>/agents</code>", self.dag)
        text = plain(self.dag)
        for concept in ("does not spawn or execute children", "parent", "fast", "write scope", "repair", "codegraph", "memory graph"):
            self.assertIn(concept, text)
        for anchor in ("start", "run", "example", "rules", "not-for", "faq", "related"):
            self.assertIn(anchor, Links(self.dag).ids)

    def test_discovery_and_renderer_own_their_links(self):
        docs = (SITE / "docs/index.html").read_text(encoding="utf-8")
        for route in ROUTES:
            self.assertIn(f'href="{route}"', docs)
        guide = self.rendered[SITE / "docs/skills/index.html"]
        self.assertIn('href="/docs/skill-router/"', guide)
        models = (SITE / "docs/model-routing/index.html").read_text(encoding="utf-8")
        self.assertIn('href="/docs/skill-router/"', models)
        self.assertIn('href="/docs/plugin/"', (SITE / "desktop/download/index.html").read_text(encoding="utf-8"))

    def test_sources_exist_and_no_new_runtime_or_search_claims(self):
        for route, text in self.pages.items():
            with self.subTest(route=route):
                sources = re.findall(r'https://github.com/rlaope/oh-my-hermes/blob/[a-f0-9]{40}/([^"#]+)', text)
                self.assertTrue(sources)
                for source in sources:
                    self.assertTrue((ROOT / source).is_file(), source)
                self.assertIn("Maintenance:", text)
                self.assertNotRegex(plain(text).lower(), r"guaranteed (?:ranking|citation)|100% accuracy")


if __name__ == "__main__":
    unittest.main()
