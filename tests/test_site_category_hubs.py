"""Category hub pages on omher.app: skill lanes, use cases, and the dag-ulw guide.

The lane pages come from tools/render_site_skills.py and the use-case pages from
tools/render_site_use_cases.py; both renderers read skills/*/SKILL.md, and Pages
re-renders them on every deploy. These tests pin what must stay true on the
current tree: the lane pages split the skill guide's cards exactly, the ULW
engine stays out, every page is in the sitemap with a breadcrumb that ends at
its canonical URL, and every internal link resolves to a real file and anchor.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import re
import unittest
from html import unescape


ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
ORIGIN = "https://omher.app"
CARD = re.compile(r'<details class="skill-card" id="([^"]+)"')


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", ROOT / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def _url_for(path: Path) -> str:
    return f"{ORIGIN}/{path.relative_to(SITE).as_posix()[: -len('index.html')]}"


def _sitemap() -> set[str]:
    return set(re.findall(r"<loc>([^<]+)</loc>", (SITE / "sitemap.xml").read_text(encoding="utf-8")))


def _body(text: str) -> str:
    return text.split("</head>", 1)[1]


class SiteCategoryHubTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.skills = _load("render_site_skills")
        cls.cases = _load("render_site_use_cases")
        cls.records = cls.skills.records()
        cls.skill_pages = cls.skills.pages(cls.records)
        cls.case_pages = cls.cases.pages(cls.records)
        cls.lane_pages = {p: t for p, t in cls.skill_pages.items() if p != cls.skills.PAGE}
        cls.dag = SITE / "docs" / "dag-ulw" / "index.html"
        cls.new_pages = {**cls.lane_pages, **cls.case_pages, cls.dag: cls.dag.read_text(encoding="utf-8")}

    def test_six_lane_pages_split_the_guide_cards_exactly(self) -> None:
        self.assertEqual(len(self.lane_pages), 6)
        guide = CARD.findall(self.skill_pages[self.skills.PAGE])
        lanes = [card for text in self.lane_pages.values() for card in CARD.findall(text)]
        self.assertEqual(len(lanes), len(guide))
        self.assertEqual(sorted(lanes), sorted(guide))

    def test_ulw_engine_has_no_card_on_any_lane_page(self) -> None:
        for path, text in self.lane_pages.items():
            with self.subTest(page=path.parent.name):
                self.assertFalse([c for c in CARD.findall(text) if c == "dag-ulw" or c.startswith("ulw-")])

    def test_lane_page_opens_with_a_citable_definition(self) -> None:
        for path, text in self.lane_pages.items():
            with self.subTest(page=path.parent.name):
                count = len(CARD.findall(text))
                self.assertRegex(text, rf"In Oh My Hermes \(OMH\), the [^<]+ lane holds {count} skills for Hermes Agent that ")

    def test_skill_guide_links_every_lane_page(self) -> None:
        guide = self.skill_pages[self.skills.PAGE]
        for path in self.lane_pages:
            self.assertIn(f'href="{path.parent.name}/"', guide)

    def test_rendered_pages_have_unique_paths_and_canonicals(self) -> None:
        paths = list(self.skill_pages) + list(self.case_pages)
        self.assertEqual(len(paths), len(set(paths)))
        canonicals = []
        for path, text in [*self.skill_pages.items(), *self.case_pages.items()]:
            with self.subTest(page=path.relative_to(SITE).as_posix()):
                found = re.findall(r'<link rel="canonical" href="([^"]+)">', text)
                self.assertEqual(found, [_url_for(path)])
                canonicals.extend(found)
        self.assertEqual(len(canonicals), len(set(canonicals)))

    def test_pages_refreshes_both_renderers_before_preparing_the_site(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
        for tool in ("render_site_skills", "render_site_use_cases"):
            with self.subTest(tool=tool):
                command = f"python tools/{tool}.py --write"
                self.assertIn(command, workflow)
                self.assertLess(workflow.index(command), workflow.index("name: Prepare static site"))
                self.assertIn(f'"tools/{tool}.py"', workflow)
                self.assertNotIn(f"python tools/{tool}.py --check", workflow)
        self.assertIn('"skills/**"', workflow)

    def test_every_new_page_is_in_the_sitemap(self) -> None:
        listed = _sitemap()
        for path in self.new_pages:
            with self.subTest(page=path.relative_to(SITE).as_posix()):
                self.assertIn(_url_for(path), listed)

    def test_breadcrumb_runs_from_home_to_the_canonical_url(self) -> None:
        for path, text in self.new_pages.items():
            with self.subTest(page=path.relative_to(SITE).as_posix()):
                found = re.search(r'<link rel="canonical" href="([^"]+)">', text)
                self.assertIsNotNone(found)
                canonical = found.group(1) if found else ""
                self.assertEqual(canonical, _url_for(path))
                blocks = [json.loads(b) for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>', text, re.S)]
                crumbs = [b for b in blocks if b.get("@type") == "BreadcrumbList"]
                self.assertEqual(len(crumbs), 1)
                items = crumbs[0]["itemListElement"]
                self.assertEqual([i["position"] for i in items], list(range(1, len(items) + 1)))
                self.assertEqual((items[0]["name"], items[0]["item"]), ("Home", f"{ORIGIN}/"))
                self.assertTrue(all(i["item"].startswith(f"{ORIGIN}/") for i in items))
                self.assertEqual(items[-1]["item"], canonical)

    def test_internal_links_are_root_absolute_and_resolve(self) -> None:
        generated = {**self.skill_pages, **self.case_pages}
        for path, text in self.new_pages.items():
            with self.subTest(page=path.relative_to(SITE).as_posix()):
                for href in re.findall(r'href="([^"]+)"', _body(text)):
                    if href.startswith(("https://", "#")):
                        continue
                    self.assertTrue(href.startswith("/"), href)
                    route, _, anchor = href.partition("#")
                    target = SITE / route.lstrip("/")
                    target = target / "index.html" if route.endswith("/") else target
                    self.assertTrue(target in generated or target.is_file(), href)
                    if anchor:
                        target_text = generated[target] if target in generated else target.read_text(encoding="utf-8")
                        self.assertIn(f'id="{anchor}"', target_text, href)

    def test_internal_links_accept_new_skills_before_committed_pages_refresh(self) -> None:
        addition = dict(next(r for r in self.records if r['name'] == 'omh-app-debugging'))
        addition.update(name='omh-review-fixture', hook='Review fixture')
        records = [*self.records, addition]
        checker = type(self)('test_internal_links_are_root_absolute_and_resolve')
        checker.skill_pages = self.skills.pages(records)
        checker.case_pages = self.cases.pages(records)
        lane_pages = {p: t for p, t in checker.skill_pages.items() if p != self.skills.PAGE}
        checker.new_pages = {**lane_pages, **checker.case_pages, self.dag: self.new_pages[self.dag]}
        lane = self.skills.lane_path(self.skills.lane_key(addition))
        target = SITE / lane.lstrip('/') / 'index.html'
        anchor = f'id="{addition["name"]}"'
        self.assertIn(anchor, checker.skill_pages[target])
        self.assertNotIn(anchor, target.read_text(encoding='utf-8'))
        self.assertIn(
            f'href="{lane}#{addition["name"]}"',
            checker.case_pages[self.cases.OUT / 'coding' / 'index.html'],
        )
        checker.test_internal_links_are_root_absolute_and_resolve()

    def test_use_case_skill_links_name_real_skills(self) -> None:
        for path, text in self.case_pages.items():
            names = re.findall(r'href="/docs/skills/[^"#]+/#([^"]+)"', text)
            with self.subTest(page=path.relative_to(SITE).as_posix()):
                if path.parent.name == "use-cases":
                    continue
                self.assertTrue(names)
                for name in names:
                    self.assertTrue((ROOT / "skills" / name / "SKILL.md").is_file(), name)

    def test_ai_questions_are_discoverable_from_docs_and_their_skill_cards(self) -> None:
        docs = (SITE / "docs/index.html").read_text(encoding="utf-8")
        hub = self.case_pages[self.cases.OUT / "index.html"]
        expected = {"ai-agents", "llm-apps", "local-llms"}
        self.assertEqual({w.slug for w in self.cases.WORKFLOWS}, expected)
        pages = (ROOT / ".github/workflows/pages.yml").read_text(encoding="utf-8")
        self.assertIn('"tools/site_ai_workflows.py"', pages)
        by_name = {r["name"]: r for r in self.records}
        for guide in self.cases.WORKFLOWS:
            route = f"/use-cases/{guide.slug}/"
            for index in (docs, hub):
                self.assertIn(f'href="{route}"', index)
            text = self.case_pages[self.cases.OUT / guide.slug / "index.html"]
            blocks = [json.loads(b) for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>', text, re.S)]
            [listing] = [b for b in blocks if b["@type"] == "ItemList"]
            self.assertEqual(listing["numberOfItems"], len(guide.questions))
            for i, (q, item) in enumerate(zip(guide.questions, listing["itemListElement"], strict=True), 1):
                source = f"{route}#{q.anchor}"
                with self.subTest(question=source):
                    self.assertEqual((item["position"], item["url"], item["name"]), (i, ORIGIN + source, q.title))
                    self.assertEqual(text.count(f'id="{q.anchor}"'), 1)
                    section = text.split(f'id="{q.anchor}">', 1)[1].split("</section>", 1)[0]
                    visible = unescape(re.sub(r"<[^>]+>", "", section))
                    for phrase in (q.title, q.answer.replace("`", ""), q.prompt):
                        self.assertIn(phrase, visible)
                    self.assertTrue(q.skills)
                    for name in q.skills:
                        rec = by_name[name]
                        self.assertIn(f'href="{self.skills.skill_path(rec)}"', section)
                        lane = self.skills.lane_file(self.skills.lane_key(rec))
                        for page in (self.skills.PAGE, lane):
                            card = self.skill_pages[page].split(f'id="{name}"', 1)[1].split("</details>", 1)[0]
                            self.assertIn(f'href="{source}"', card)

    def test_ai_guides_refuse_a_stale_skill_reference(self) -> None:
        with self.assertRaisesRegex(ValueError, "unknown public skill omh-llm-app-dev"):
            self.cases.pages([r for r in self.records if r["name"] != "omh-llm-app-dev"])

    def test_use_case_examples_are_the_skills_own_prompts(self) -> None:
        for slug, case in self.cases.USE_CASES.items():
            text = self.case_pages[self.cases.OUT / slug / "index.html"]
            with self.subTest(case=slug):
                self.assertIn(len(case["examples"]), (2, 3))
                for name in case["examples"]:
                    prompt = self.cases.example_prompt(next(r for r in self.records if r["name"] == name))
                    sources = [ROOT / "skills" / name / "SKILL.md", ROOT / "skills" / name / "references" / "full-contract.md"]
                    shipped = "".join(p.read_text(encoding="utf-8") for p in sources if p.is_file())
                    self.assertIn(f"- Prompt: {prompt}", shipped)
                    self.assertIn(f'<p class="use-case-example__prompt">{self.cases.html.escape(prompt)}</p>', text)

    def test_dag_ulw_page_has_faq_structured_data(self) -> None:
        text = self.new_pages[self.dag]
        blocks = [json.loads(b) for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>', text, re.S)]
        faq = [b for b in blocks if b.get("@type") == "FAQPage"]
        self.assertEqual(len(faq), 1)
        questions = faq[0]["mainEntity"]
        self.assertIn(len(questions), (2, 3))
        for q in questions:
            self.assertIn(f"<h3>{q['name']}</h3>", text)

    def test_docs_hub_links_use_cases_and_dag_ulw(self) -> None:
        docs = (SITE / "docs" / "index.html").read_text(encoding="utf-8")
        self.assertIn('class="reference-link" href="/use-cases/"', docs)
        self.assertIn('class="reference-link" href="/docs/dag-ulw/"', docs)

    def test_pages_workflow_refreshes_the_use_cases(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
        self.assertIn("python tools/render_site_use_cases.py --write", workflow)
        self.assertIn('"tools/render_site_use_cases.py"', workflow)


if __name__ == "__main__":
    unittest.main()
