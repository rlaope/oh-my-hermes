"""The public skill guide comes from SKILL.md and optional full-contract.md.

The Pages workflow re-renders it on every deploy, so a skill edit never needs a
manual regen. These tests pin what the renderer must keep true on the current
tree: every skill outside the ULW engine gets a card, the ULW engine gets none,
and each card carries the skill's own words.
"""

from __future__ import annotations

import html
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]


def _renderer():
    spec = importlib.util.spec_from_file_location(
        "render_site_skills_under_test", ROOT / "tools" / "render_site_skills.py"
    )
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


class SiteSkillGuideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = _renderer()
        cls.records = cls.mod.records()
        cls.page = cls.mod.render(cls.records)

    def test_every_non_ulw_skill_has_exactly_one_card(self) -> None:
        expected = sorted(
            p.parent.name
            for p in (ROOT / "skills").glob("*/SKILL.md")
            if not (p.parent.name == "dag-ulw" or p.parent.name.startswith("ulw-"))
        )
        cards = re.findall(r'<details class="skill-card" id="([^"]+)"', self.page)
        self.assertEqual(sorted(cards), expected)
        self.assertIn(f'<span id="skill-count">{len(expected)}</span>', self.page)

    def test_ulw_engine_is_left_out(self) -> None:
        cards = re.findall(r'<details class="skill-card" id="([^"]+)"', self.page)
        self.assertFalse([c for c in cards if c == "dag-ulw" or c.startswith("ulw-")])

    def test_workflow_references_use_public_names_without_rewriting_other_commands(self) -> None:
        snippet = "Compare `ulw-work`, `dag-ulw`, `ulw-loop` and `ulw-plan`."
        self.assertEqual(
            self.mod._inline(snippet, set()),
            "Compare <code>Agents</code>, <code>DAG</code>, <code>Persistent</code> and <code>ulw-plan</code>.",
        )

    def test_cards_carry_the_skill_text(self) -> None:
        for rec in self.records:
            with self.subTest(skill=rec["name"]):
                self.assertTrue(rec["hook"].strip())
                self.assertTrue(rec["why"] or rec["summary"])
                self.assertIn(rec["lane"], {lane for lane, _, _ in self.mod.LANES})

    def test_skill_links_and_structured_lists_match_the_visible_cards(self) -> None:
        def items(page):
            blocks = [json.loads(b) for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)]
            [listing] = [b for b in blocks if b["@type"] == "ItemList"]
            links = listing["itemListElement"]
            self.assertEqual(listing["numberOfItems"], len(links))
            self.assertEqual([link["position"] for link in links], list(range(1, len(links) + 1)))
            return [(link["name"], link["url"]) for link in links]

        lanes = []
        for _, key, _ in self.mod.LANES:
            page = self.mod.render_lane(self.records, key)
            slug, label, *_ = self.mod.LANE_PAGES[key]
            base = f"/docs/skills/{slug}/"
            lanes.append((label, self.mod.ORIGIN + base))
            names = re.findall(r'<details class="skill-card" id="([^"]+)"', page)
            self.assertEqual(items(page), [(name, self.mod.ORIGIN + base + "#" + name) for name in names])
            for name in names:
                with self.subTest(skill=name):
                    link = f'<a href="{base}#{name}">Link to {name}</a>'
                    self.assertEqual(self.page.count(link), 1)
                    self.assertEqual(page.count(link), 1)
        self.assertEqual(items(self.page), lanes)

    def test_good_examples_follow_their_source_in_both_card_views(self) -> None:
        pages = self.mod.pages(self.records)
        for rec in self.records:
            name = rec["name"]
            with self.subTest(skill=name):
                source = ROOT / "skills" / name
                good = None
                for rel in ("SKILL.md", "references/full-contract.md"):
                    if not (source / rel).is_file():
                        continue
                    text = (source / rel).read_text(encoding="utf-8")
                    good = re.search(r"Good example:\s*- Prompt: (.+)\n- Expected behavior: (.+)", text)
                    if good:
                        break
                lane = pages[self.mod.lane_file(self.mod.lane_key(rec))]
                for page in (self.page, lane):
                    card = page.split(f'<details class="skill-card" id="{name}"', 1)[1].split("</details>", 1)[0]
                    self.assertIn(f"/skills/{name}/SKILL.md", card)
                    if not good:
                        self.assertNotIn("skill-example__prompt", card)
                        continue
                    self.assertEqual((rec["prompt"], rec["expected"]), good.groups())
                    self.assertIn(f"/skills/{name}/{rel}", card)
                    for label, expected in zip(("prompt", "result"), good.groups(), strict=True):
                        [body] = re.findall(rf'<p class="skill-example__{label}">(.*?)</p>', card)
                        self.assertEqual(html.unescape(re.sub(r"<[^>]+>", "", body)), expected.replace("`", ""))

    def test_related_links_come_from_public_skill_references(self) -> None:
        records = {r["name"]: r for r in self.records}
        for name, record in records.items():
            card = self.page.split(f'id="{name}"', 1)[1].split("</details>", 1)[0]
            linked = dict(record["related_links"])
            with self.subTest(skill=name):
                self.assertNotIn(name, linked)
                self.assertTrue(set(record["related"]) <= linked.keys())
                for neighbor, path in linked.items():
                    self.assertTrue(neighbor in record["related"] or name in records[neighbor]["related"])
                    self.assertEqual(path, self.mod.skill_path(records[neighbor]))
                    self.assertIn(f'href="{path}">{neighbor}</a>', card)

    def test_published_references_link_their_lane_revision_and_related_skills(self) -> None:
        self.assertNotIn("/docs/skills/reference/", self.page)
        date, commit = "2026-01-02", "a" * 40
        for rec in self.records:
            name = rec["name"]
            with self.subTest(skill=name):
                page = self.mod.detail_page(dict(rec, revision=(date, commit)), self.records)
                path = f"/docs/skills/reference/{name}/"
                self.assertEqual(self.mod.detail_path(rec), path)
                blocks = [json.loads(b) for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)]
                [article] = [b for b in blocks if b["@type"] == "TechArticle"]
                [crumbs] = [b["itemListElement"] for b in blocks if b["@type"] == "BreadcrumbList"]
                self.assertIn(f'<title>{html.escape(rec["hook"], quote=False)} | {name} · {self.mod.SITE_NAME}</title>', page)
                self.assertIn(f'<link rel="canonical" href="{self.mod.ORIGIN}{path}">', page)
                self.assertEqual(article["url"], self.mod.ORIGIN + path)
                self.assertEqual(article["dateModified"], date)
                self.assertIn(f'<h1>{html.escape(article["headline"])}</h1>', page)
                self.assertIn(f'/commit/{commit}">Source updated <time datetime="{date}">{date}</time>', page)
                self.assertIn(f'/blob/{commit}/skills/{name}/SKILL.md', page)
                self.assertEqual(crumbs[-2]["item"], self.mod.ORIGIN + self.mod.lane_path(self.mod.lane_key(rec)))
                self.assertIn(f'href="{self.mod.skill_path(rec)}"', page)
                for other, _ in rec["related_links"]:
                    self.assertIn(f'href="/docs/skills/reference/{other}/"', page)
                if rec["prompt"]:
                    for label, key in (("prompt", "prompt"), ("result", "expected")):
                        [value] = re.findall(rf'<p class="skill-example__{label}">(.*?)</p>', page)
                        self.assertEqual(html.unescape(re.sub(r"<[^>]+>", "", value)), rec[key].replace("`", ""))
                else:
                    self.assertEqual(name, "omh-docs")
                    [query] = re.findall(r'<p class="skill-example__prompt">([^<]+)\?</p>', page)
                    self.assertIn(html.unescape(query).casefold(), [t.casefold() for t in rec["triggers"]])
                    self.assertNotIn('class="skill-example__result"', page)

    def test_reference_lists_preserve_the_source_contract(self) -> None:
        for rec in self.records:
            name = rec["name"]
            with self.subTest(skill=name):
                source = ROOT / "skills" / name
                contract = source / "references/full-contract.md"
                text = (contract if contract.is_file() else source / "SKILL.md").read_text(encoding="utf-8")
                page = self.mod.detail_page(dict(rec, revision=("2026-01-02", "a" * 40)), self.records)
                if name in {"omh-docs", "omh-routing"}:
                    sections = self.mod._sections(text)
                    if name == "omh-routing":
                        checks = {"routing": [self.mod._paragraph(sections["Routing Contract"])]}
                    else:
                        checks = {
                            "answer": self.mod._bullets(sections["Answer Contract"]),
                            "sources": self.mod._bullets(sections["Public Product vs Local Install"]),
                        }
                    for anchor, lines in checks.items():
                        self.assertTrue(lines)
                        section = page.split(f'id="{anchor}">', 1)[1].split("</section>", 1)[0]
                        actual = [html.unescape(re.sub(r"<[^>]+>", "", item)) for item in re.findall(r"<li>(.*?)</li>", section)]
                        self.assertEqual(actual, [line.replace("`", "") for line in lines])
                else:
                    for anchor, label in (("inputs", "Required inputs:"), ("outputs", "Expected outputs:")):
                        source_lines = text.split(label + "\n", 1)[1].strip().split("\n\n", 1)[0].splitlines()
                        section = page.split(f'id="{anchor}">', 1)[1].split("</section>", 1)[0]
                        actual = [html.unescape(re.sub(r"<[^>]+>", "", item)) for item in re.findall(r"<li>(.*?)</li>", section)]
                        expected = [
                            re.sub(r"`([^`]+)`", lambda m: self.mod.workflow_title(m[1]) if self.mod.excluded(m[1]) else m[1],
                                   line.removeprefix("- "))
                            for line in source_lines
                        ]
                        self.assertEqual(actual, expected)
                if "## Do Not Use When" in text:
                    self.assertIn('id="boundaries"', page)
                if contract.is_file():
                    self.assertIn(f'/skills/{name}/references/full-contract.md', page)

    def test_shared_rail_lines_do_not_repeat_across_cards(self) -> None:
        counts: dict[str, int] = {}
        for rec in self.records:
            for line in rec["done"]:
                counts[line] = counts.get(line, 0) + 1
        self.assertFalse({line: n for line, n in counts.items() if n >= self.mod.SHARED_LINE})

    def test_lane_counts_add_up(self) -> None:
        chips = re.findall(r'data-lane-filter="(\w+)"[^>]*>[^<]*<span>(\d+)</span>', self.page)
        totals = dict(chips)
        self.assertEqual(int(totals.pop("all")), sum(int(n) for n in totals.values()))

    def test_committed_page_exists_and_is_linked_from_docs(self) -> None:
        self.assertTrue(self.mod.PAGE.is_file())
        docs = (ROOT / "site" / "docs" / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="/docs/skills/"', docs)

    def test_hidden_lanes_and_cards_really_hide(self) -> None:
        # .docs-section sets display:grid, which beats the UA [hidden] rule; without
        # this override a filter leaves every lane heading on screen with no cards.
        css = (ROOT / "site" / "styles.css").read_text(encoding="utf-8")
        self.assertRegex(css, r"\.skill-lane\[hidden\],\s*\.skill-card\[hidden\]\s*\{\s*display: none;")

    def test_search_finds_workflows_and_examples_and_reveals_filtered_hashes(self) -> None:
        # Run the generated script with just the DOM events and text sources it uses.
        script = self.page.split("<script>", 1)[1].split("</script>", 1)[0]
        harness = """
const assert = require("node:assert/strict");
const control = () => ({
  addEventListener(event, fn) { this[event] = fn; },
  setAttribute() {}
});
const input = control(), count = {}, all = control(), window = control();
all.dataset = {laneFilter: "all"};
const card = (name, fields) => ({
  dataset: {lane: "code"}, classList: {contains: c => c === "skill-card"},
  querySelectorAll(selectors) {
    return Object.entries({"summary span": name, ...fields})
      .filter(([key]) => selectors.split(", ").includes(key))
      .map(([, textContent]) => ({textContent}));
  },
  scrollIntoView() { this.scrolled = true; }
});
const app = card("omh-llm-app-dev", {
  ".skill-workflows a": "How do I diagnose a wrong answer in a RAG pipeline?",
  ".skill-example p": "An invoice-field extractor"
});
const review = card("omh-code-review", {".skill-card__lead": "Review average coverage"});
const ids = {"skill-search": input, "skill-count": count, "skill-expand": control(), "omh-code-review": review};
const location = {hash: "#omh-code-review"};
const document = {
  getElementById: id => ids[id],
  querySelectorAll: s => ({"[data-lane-filter]": [all], ".skill-card": [app, review], ".skill-lane": []})[s]
};
"""
        checks = """
for (const query of ["rag", "invoice-field extractor"]) {
  input.value = query;
  input.input();
  assert.equal(count.textContent, "1");
  assert.equal(app.hidden, false);
  assert.equal(review.hidden, true);
}
window.hashchange();
assert.equal(review.hidden, false);
assert.equal(review.open, true);
assert.equal(review.scrolled, true);
assert.equal(count.textContent, "2");
"""
        result = subprocess.run(["node", "-"], input=harness + script + checks, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_pages_workflow_refreshes_the_guide(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
        self.assertIn("python tools/render_site_skills.py --write", workflow)
        self.assertIn('"skills/**"', workflow)


if __name__ == "__main__":
    unittest.main()
