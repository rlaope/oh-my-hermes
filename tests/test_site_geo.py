"""Answer-engine (GEO) surfaces of the omher.app site.

`tools/render_site_geo.py` stamps the public skill count into site/ and, on
the built copy, writes llms.txt / llms-full.txt, sitemap <lastmod> and
BreadcrumbList blocks. These tests pin:
- the committed counts match skills/*/SKILL.md (ULW engine excluded);
- the home page states what OMH is in its description, not only the tagline;
- every structured-data block parses;
- no site link depends on the URL having a trailing slash;
- the build step produces llms.txt that lists every sitemap page, a lastmod
  on every sitemap entry, and breadcrumbs that end at each page's canonical.
"""

from __future__ import annotations

from _assertions import assert_contains
from html import unescape
import importlib.util
import json
from pathlib import Path
from unittest.mock import patch
import re
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
ORIGIN = "https://omher.app"


def _geo():
    spec = importlib.util.spec_from_file_location("render_site_geo_under_test", ROOT / "tools" / "render_site_geo.py")
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def _pages() -> list[Path]:
    return [p for p in sorted(SITE.rglob("*.html")) if "app-preview" not in p.relative_to(SITE).parts]


class SiteGeoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = _geo()

    def test_renderer_stamps_counts_from_current_skills(self) -> None:
        # Pages re-renders these surfaces. Do not require committed HTML to
        # equal today's catalog: that would break every unrelated skill PR.
        names = self.mod.skill_names() + ['omh-test-added-skill', 'ulw-test-added-engine']
        n = self.mod.public_skill_count(names)
        self.assertEqual(n, sum(1 for x in names if not (x == 'dag-ulw' or x.startswith('ulw-'))))
        pages = self.mod.stamp_counts(SITE, names)
        home = pages['index.html']
        self.assertIn(f'data-skn="{n}">{n}</b>', home)
        self.assertIn(f'One front door for {n} skills.', pages['docs/index.html'])
        self.assertIn('omh-test-added-skill', home)
        rain = self.mod.SKILL_ARRAY.search(home).group()
        for current, old in (("Agents", "ulw-work"), ("DAG", "dag-ulw"), ("Persistent", "ulw-loop")):
            self.assertIn(f'"{current}"', rain)
            self.assertNotIn(f'"{old}"', rain)
        for rel, text in pages.items():
            for found in re.findall(r'\b(\d{2,3}) (?:OMH )?skills\b', text):
                with self.subTest(page=rel, number=found):
                    self.assertEqual(int(found), n)

    def test_stamp_fails_loudly_when_a_phrase_disappears(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp)
            shutil.copytree(SITE / "docs", site / "docs", ignore=shutil.ignore_patterns("*.png", "*.webp"))
            home = (SITE / "index.html").read_text(encoding="utf-8").replace("One front door", "x")
            (site / "index.html").write_text(home.replace('data-skn="', 'data-n="'), encoding="utf-8")
            with self.assertRaises(SystemExit):
                self.mod.stamp_counts(site, self.mod.skill_names())

    def test_home_description_defines_omh_and_omher(self) -> None:
        geo = (SITE / "index.html").read_text(encoding="utf-8")
        for key in ('name="description"', 'property="og:description"', 'name="twitter:description"'):
            with self.subTest(meta=key):
                content = re.search(rf'<meta {re.escape(key)} content="([^"]+)"', geo).group(1)
                self.assertNotIn("⚚", content)
                assert_contains(self, content, "Oh-My-Hermes (OMH)", "Hermes Agent", "omher")
        self.assertIn('data-i18n="footer.definition"', geo)
        translations = (SITE / "i18n.js").read_text(encoding="utf-8")
        block = translations.split('"footer.definition": {', 1)[1].split("}", 1)[0]
        for lang in ("en", "ko", "ja", "zh"):
            self.assertRegex(block, rf'\b{lang}: "[^"]+"')

    def test_structured_data_parses_and_names_both_products(self) -> None:
        for path in _pages():
            text = path.read_text(encoding="utf-8")
            for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', text, re.S):
                with self.subTest(page=path.relative_to(SITE).as_posix()):
                    json.loads(block)
        home = (SITE / "index.html").read_text(encoding="utf-8")
        graph = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', home, re.S).group(1))["@graph"]
        apps = {n["name"]: n for n in graph if n["@type"] == "SoftwareApplication"}
        self.assertEqual(set(apps), {"Oh My Hermes", "omher"})
        self.assertEqual(apps["omher"]["isPartOf"], {"@id": apps["Oh My Hermes"]["@id"]})
        self.assertIn("https://hermes-agent.nousresearch.com/marketplace/omh", apps["Oh My Hermes"]["sameAs"])
        author = next(n for n in graph if n["@type"] == "Person")
        for app in apps.values():
            self.assertEqual(app["author"], {"@id": author["@id"]})

    def test_contextual_help_links_reach_the_individual_answers(self) -> None:
        faq = (SITE / "faq/index.html").read_text(encoding="utf-8")
        targets = {
            "index.html": ("setup-check", "update-stale"),
            "guide/index.html": ("first-task", "setup-check", "model-usage"),
            "docs/index.html": ("setup-check", "update-stale"),
            "docs/memory/index.html": ("resume-work",),
            "docs/tui/index.html": ("restart-check",),
            "docs/plugin/index.html": ("setup-check", "update-stale", "safe-report"),
        }
        for page, fragments in targets.items():
            main = (SITE / page).read_text(encoding="utf-8").split("<main", 1)[1].split("</main>", 1)[0]
            for fragment in fragments:
                with self.subTest(page=page, fragment=fragment):
                    self.assertIn(f'href="/faq/#{fragment}"', main)
                    self.assertEqual(faq.count(f'id="{fragment}"'), 1)

    def test_full_text_pairs_each_answer_with_its_localized_source(self) -> None:
        # The locale builder uses the same parser on translated FAQ HTML.
        # Source fragments are citations, never extra sitemap page records.
        for prefix in ("", *(lang + "/" for lang in self.mod.TRANSLATIONS)):
            with self.subTest(prefix=prefix):
                canonical = f"{ORIGIN}/{prefix}faq/"
                page = self.mod._Page()
                page.feed(
                    f'<link rel="canonical" href="{canonical}"><main>'
                    '<header><h1>FAQ</h1><nav><a href="#setup-check">Is OMH active?</a></nav></header>'
                    '<section class="faq-page__item" id="setup-check"><h2>Is OMH active?</h2>'
                    '<p>Run <code>omh doctor</code>.</p></section>'
                    '<section class="faq-page__item" id="help"><h2>Need help?</h2>'
                    '<p>Ask on Discord.</p></section></main>'
                )
                self.assertEqual([line for line in page.text().splitlines() if line], [
                    "# FAQ", f"<{canonical}#setup-check>", "## Is OMH active?", "Run omh doctor.",
                    f"<{canonical}#help>", "## Need help?", "Ask on Discord.",
                ])

    def test_ai_questions_have_source_fragments_without_navigation_noise(self) -> None:
        page = self.mod._Page()
        canonical = f"{ORIGIN}/use-cases/ai-agents/"
        page.feed(
            f'<link rel="canonical" href="{canonical}"><main>'
            '<aside class="docs-toc docs-toc--desktop"><a href="#models">Models</a></aside>'
            '<section class="docs-section ai-question" id="models">'
            '<h2>Can I choose a model?</h2><p>Check the model chains.</p></section>'
            '<aside>Additional context</aside>'
            '<section class="ai-question" id="hidden" aria-hidden="true"><p>Hidden answer</p></section>'
            '<section class="docs-section" id="other"><p>Related guides</p></section></main>'
        )
        self.assertEqual([line for line in page.text().splitlines() if line], [
            f"<{canonical}#models>", "## Can I choose a model?", "Check the model chains.",
            "Additional context", "Related guides",
        ])

    def test_full_text_lists_one_source_and_shipped_prompt_per_skill(self) -> None:
        full = self.mod.render_llms_full(SITE)
        guide = full.split(f"URL: {ORIGIN}/docs/skills/\n", 1)[1].split("\n---\n", 1)[0]
        lines = [line for line in guide.splitlines() if line.startswith("- ")]
        records = self.mod.skills.records()
        self.assertEqual(len(lines), len(records))
        for record, line in zip(records, lines, strict=True):
            with self.subTest(skill=record["name"]):
                self.assertTrue(line.startswith(f'- {record["name"]}: '))
                self.assertIn(record["summary"] or record["hook"], line)
                self.assertTrue(line.endswith(f'<{ORIGIN}{self.mod.skills.skill_path(record)}>'))
                if record["prompt"]:
                    self.assertIn(f'Example: “{record["prompt"]}”', line)
                else:
                    self.assertNotIn("Example: “", line)

    def test_skill_history_uses_changes_to_instructions_or_examples_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def git(*args):
                return subprocess.check_output(
                    ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                     "-c", "commit.gpgsign=false", *args], cwd=root, text=True,
                ).strip()

            git("init", "-q")
            base = root / "skills/omh-guide"
            (base / "references").mkdir(parents=True)
            for rel in ("SKILL.md", "references/full-contract.md", "references/other.md"):
                (base / rel).write_text(rel, encoding="utf-8")
                git("add", "skills")
                git("commit", "-qm", rel)
                if rel != "references/other.md":
                    revision = (git("log", "-1", "--format=%cs"), git("rev-parse", "HEAD"))
                self.assertEqual(self.mod.skill_revisions(root), {"omh-guide": revision})

    def test_references_refuse_ambiguous_or_non_slug_names_before_writing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for names in (("omh-a", "omh-a"), ("../outside",), ("omh-a#section",)):
                records = [{"name": name} for name in names]
                revisions = dict.fromkeys(names, ("2026-01-01", "a" * 40))
                with self.subTest(names=names), patch.object(self.mod.skills, "records", return_value=records), \
                     patch.object(self.mod, "skill_revisions", return_value=revisions):
                    with self.assertRaisesRegex(ValueError, "Invalid or duplicate"):
                        self.mod.publish_skill_dates(Path(tmp), ROOT)
                    self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_full_text_separates_skill_and_guide_labels(self) -> None:
        page = self.mod._Page()
        page.feed(
            '<main><ul class="use-case-skills"><li><a href="#review"><code>omh-code-review</code></a>'
            '<span>Review changes</span></li></ul>'
            '<div class="docs-lane-map"><a href="#review"><span>Plan</span><strong>Define the task.</strong>'
            '<em>Ask questions.</em></a></div>'
            '<a class="docs-start-card"><span>Models</span><strong>Setup</strong><em>Choose one.</em></a>'
            '<p>un<strong>break</strong>able</p></main>'
        )
        self.assertEqual([line for line in page.text().splitlines() if line], [
            "- omh-code-review Review changes", "Plan Define the task. Ask questions.",
            "Models Setup Choose one.", "unbreakable",
        ])

    def test_links_below_the_root_do_not_need_a_trailing_slash(self) -> None:
        # /docs (no slash) once resolved "skills/" to /skills/, a 404 that
        # search engines then quoted. Only root-level pages, generated pages
        # and the noindex baseline may keep relative links.
        allowed = {"docs/skills/index.html", "guide/index.html"}
        for path in _pages():
            rel = path.relative_to(SITE).as_posix()
            if "/" not in rel or rel in allowed:
                continue
            text = path.read_text(encoding="utf-8")
            hrefs = re.findall(r'<a\b[^>]*\bhref="([^"]*)"', text)
            relative = [h for h in hrefs if h and not re.match(r"(?:[a-z][a-z0-9+.-]*:|#|/)", h, re.I)]
            with self.subTest(page=rel):
                self.assertEqual(relative, [])
            for href in hrefs:
                if href.startswith("/") and not href.startswith("//"):
                    target = href.split("#", 1)[0].split("?", 1)[0]
                    local = SITE / target.lstrip("/")
                    if target.endswith("/") or target == "":
                        local = local / "index.html"
                    with self.subTest(page=rel, href=href):
                        self.assertTrue(local.exists(), href)

    def test_blog_entities_match_each_published_locale(self) -> None:
        for locale in ("en", "ko", "ja", "zh"):
            home = ORIGIN + ("/" if locale == "en" else f"/{locale}/")
            for suffix, kind, title in (
                ("blog/", "Blog", "name"),
                ("blog/first-memory-save/", "BlogPosting", "headline"),
            ):
                url = home + suffix
                with self.subTest(url=url):
                    page = self.mod.parse(self.mod.local(SITE, url))
                    entities = [json.loads(block) for block in page.jsonld]
                    matches = [node for node in entities if node.get("@type") == kind]
                    self.assertEqual(len(matches), 1)
                    entity = matches[0]
                    self.assertEqual(entity["url"], url)
                    self.assertEqual(entity["inLanguage"], self.mod.LOCALES[locale][0])
                    self.assertEqual(entity["description"], page.meta["description"])
                    self.assertIn(entity[title], page.text())
                    if kind == "BlogPosting":
                        self.assertEqual(entity["isPartOf"], home + "blog/")
                        self.assertEqual(entity["mainEntityOfPage"], url)

    def test_build_writes_llms_lastmod_and_breadcrumbs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp) / "_site"
            shutil.copytree(SITE, site, ignore=shutil.ignore_patterns("*.mp4", "*.webm", "app-preview"))
            self.mod.build(site)
            urls = self.mod.sitemap_urls(site)
            llms = (site / "llms.txt").read_text(encoding="utf-8")
            self.assertTrue(llms.startswith("# Oh My Hermes (OMH) and omher\n\n> Oh My Hermes (OMH) is "))
            # The list names pages without the "| Oh-My-Hermes" ending of their titles.
            self.assertNotRegex(llms, r"[|·]\s*Oh.My.Hermes\s*\]")
            assert_contains(self, llms, "plugin for Hermes Agent", "omher is the desktop app",
                            "OMH Native TUI", "/dag <task>", "model chains", "Hermes manages provider access")
            self.assertIn("`irm https://omher.app/install.ps1 | iex`, then `omh setup`", llms)
            self.assertIn("curl -fsSL https://omher.app/install | sh", llms)
            self.assertIn("curl -fsSL https://omher.app/omher | sh", llms)
            blog = llms.split("\n## Blog\n", 1)[1].split("\n## ", 1)[0]
            for suffix in ("blog/", "blog/first-memory-save/"):
                self.assertIn(f"]({ORIGIN}/{suffix})", blog)
            for locale, label in (("ko", "한국어"), ("ja", "日本語"), ("zh", "简体中文")):
                section = llms.split(f"\n## {label} (12 pages)\n", 1)[1].split("\n## ", 1)[0]
                article = f"]({ORIGIN}/{locale}/blog/first-memory-save/)"
                self.assertIn(article, section)
                self.assertNotIn(article, blog)
            for url in urls:
                with self.subTest(llms=url):
                    self.assertIn(f"]({url})", llms)
            full = (site / "llms-full.txt").read_text(encoding="utf-8")
            self.assertLess(len(full.encode("utf-8")), 400_000)
            self.assertIn("## Skill updates", llms)
            revisions = self.mod.skill_revisions(ROOT)
            guide = (site / "docs/skills/index.html").read_text(encoding="utf-8")
            records = self.mod.skills.records()
            dates = {n.findtext("{*}loc"): n.findtext("{*}lastmod") for n in ET.parse(site / "sitemap.xml").getroot()}
            expected = {ORIGIN + self.mod.skills.detail_path(rec) for rec in records}
            self.assertEqual(set(urls) - set(self.mod.sitemap_urls(SITE)), expected)
            self.assertEqual(len(urls), len(set(urls)))
            for rec in records:
                date, sha = revisions[rec["name"]]
                url = ORIGIN + self.mod.skills.skill_path(rec)
                path = self.mod.skills.detail_path(rec)
                reference = ORIGIN + path
                self.assertEqual(dates[reference], date)
                self.assertIn(f'- [{rec["name"]}]({reference}): {rec["hook"]} (updated {date})', llms)
                self.assertEqual(full.count(f"<{reference}>"), 1)
                self.assertNotIn(f"URL: {reference}\n", full)
                detail = self.mod.parse(self.mod.local(site, reference))
                self.assertEqual(detail.meta["og:url"], reference)
                [article] = [doc for doc in map(json.loads, detail.jsonld) if doc["@type"] == "TechArticle"]
                self.assertEqual(article["dateModified"], date)
                lane = self.mod.local(site, url.split("#")[0]).read_text(encoding="utf-8")
                for body in (guide, lane):
                    card = body.split(f'id="{rec["name"]}"', 1)[1].split("</details>", 1)[0]
                    self.assertIn(f'href="{path}"', card)
                    self.assertIn(f'/commit/{sha}">Source updated <time datetime="{date}">{date}</time>', card)
                self.assertIn(f"Source updated {date}. <{url}>", full)
            faq = (site / "faq/index.html").read_text(encoding="utf-8")
            fragments = re.findall(r'<section class="faq-page__item" id="([^"]+)"', faq)
            self.assertTrue(fragments)
            self.assertEqual(re.findall(r"^<https://omher\.app/faq/#([^>]+)>$", full, re.M), fragments)
            for slug in ("ai-agents", "llm-apps", "local-llms"):
                canonical = f"{ORIGIN}/use-cases/{slug}/"
                article = self.mod.local(site, canonical).read_text(encoding="utf-8")
                sections = re.findall(r'<section class="docs-section ai-question" id="([^"]+)">\s*<h2>([^<]+)</h2>', article)
                self.assertTrue(sections)
                for anchor, title in sections:
                    with self.subTest(source=canonical + "#" + anchor):
                        self.assertEqual(full.count(f"<{canonical}#{anchor}>\n\n## {unescape(title)}\n"), 1)
            self.assertFalse(any("#" in url for url in urls))
            for name in self.mod.skill_names():
                if not self.mod.is_ulw(name):
                    self.assertIn(f"\n- {name}: ", full)
            sitemap = (site / "sitemap.xml").read_text(encoding="utf-8")
            self.assertEqual(sitemap.count("<lastmod>"), len(urls))
            self.assertNotRegex(sitemap, r"<lastmod>(?!\d{4}-\d{2}-\d{2}</lastmod>)")
            for url in urls:
                locale = self.mod.locale_for(self.mod.url_path(url))
                home = f"{ORIGIN}/{locale}/" if locale and locale not in self.mod.FAQ_ONLY else f"{ORIGIN}/"
                page = self.mod.parse(self.mod.local(site, url))
                crumbs = [json.loads(b) for b in page.jsonld]
                lists = [c for c in crumbs if c.get("@type") == "BreadcrumbList"]
                lists += [n for c in crumbs for n in c.get("@graph", []) if n.get("@type") == "BreadcrumbList"]
                with self.subTest(breadcrumbs=url):
                    self.assertEqual(len(lists), 0 if url == home else 1)
                    if url == home:
                        continue
                    items = lists[0]["itemListElement"]
                    self.assertEqual(items[0]["item"], home)
                    self.assertEqual(items[-1]["item"], url)
                    if url.endswith("/blog/first-memory-save/"):
                        self.assertEqual([i["item"] for i in items], [home, home + "blog/", url])
                    self.assertEqual([i["position"] for i in items], list(range(1, len(items) + 1)))
            # Running the build twice must not stack a second block or lastmod.
            self.mod.build(site)
            self.assertEqual((site / "sitemap.xml").read_text(encoding="utf-8"), sitemap)
            self.assertEqual((site / "llms.txt").read_text(encoding="utf-8"), llms)
            self.assertEqual((site / "llms-full.txt").read_text(encoding="utf-8"), full)

    def test_full_text_keeps_definitions_in_content_headers(self) -> None:
        page = self.mod._Page()
        page.feed(
            '<header><nav>Site navigation</nav></header>'
            '<main><header><h1>Desktop app</h1><p>omher is a desktop app for Hermes Agent.</p></header>'
            '<section><p>Readable body <span aria-hidden="true">Hidden decoration</span> still readable.</p>'
            '<button>Copy noise</button><script>Script noise</script></section></main><footer>Site footer</footer>'
        )
        text = page.text()
        assert_contains(self, text, 'Desktop app', 'omher is a desktop app for Hermes Agent.', 'still readable.')
        for noise in ('Site navigation', 'Hidden decoration', 'Copy noise', 'Script noise', 'Site footer'):
            self.assertNotIn(noise, text)

    def test_full_text_separates_table_cells(self) -> None:
        page = self.mod._Page()
        page.feed(
            '<main><table><tr><th>Model</th><th>Effort</th></tr>'
            '<tr><td>GPT</td><td>high</td></tr></table></main>'
        )
        self.assertEqual(page.text(), 'Model Effort\n\nGPT high')

    def test_full_text_separates_table_labels_without_rewriting_words_or_code(self) -> None:
        page = self.mod._Page()
        page.feed(
            '<main><table><tr><td><span class="label">Model A</span>'
            '<span aria-hidden="true">→</span><span class="label">Model B</span></td>'
            '<td><span>high</span><span>low</span></td>'
            '<td><code>pkg.<span>module</span>()</code></td>'
            '<td>un<em>break</em>able</td></tr></table>'
            '<p>out<span>side</span> <code>pkg.<span>module</span>()</code></p></main>'
        )
        self.assertEqual(
            page.text(),
            'Model A Model B high low pkg.module() unbreakable\n\noutside pkg.module()',
        )

    def test_home_table_cells_and_labels_stay_separate_in_full_text(self) -> None:
        home = (SITE / 'index.html').read_text(encoding='utf-8')
        table = re.search(r'<table class="chain-table">(.*?)</table>', home, re.S)
        self.assertIsNotNone(table)
        full = self.mod.render_llms_full(SITE)
        home_text = full.split(f'URL: {ORIGIN}/\n\n', 1)[1].split('\n---\n', 1)[0]
        home_text = ' '.join(home_text.split())
        rows = re.findall(r'<tr>(.*?)</tr>', table.group(1) if table else '', re.S)
        self.assertTrue(rows)
        for row in rows:
            with self.subTest(row=row):
                # Derive visible labels from this markup, not a model catalog.
                visible = re.sub(r'<span\b[^>]*aria-hidden="true"[^>]*>.*?</span>', '', row)
                labels = re.findall(r'>([^<>]+)<', visible)
                labels = [' '.join(label.split()) for label in labels if label.strip()]
                self.assertGreaterEqual(len(labels), 4)
                expected = ' '.join(labels)
                self.assertTrue(expected in home_text, expected)
                for left, right in zip(labels, labels[1:]):
                    self.assertFalse(left + right in home_text, left + right)

    def test_pages_workflow_runs_both_steps_in_order(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
        assert_contains(self, workflow, '- "tools/render_site_geo.py"', "fetch-depth: 0")
        write = workflow.index("render_site_geo.py --write")
        copy = workflow.index("cp -R site/. _site/")
        build = workflow.index("render_site_geo.py --build _site")
        upload = workflow.index("upload-pages-artifact")
        self.assertLess(write, copy)
        self.assertLess(copy, build)
        self.assertLess(build, upload)


if __name__ == "__main__":
    unittest.main()
