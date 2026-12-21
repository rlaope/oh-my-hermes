"""A reader can follow the memory investigation and check its evidence in every language."""

import json
from pathlib import Path
import unittest

from tools.render_site_locales import Document


ROOT = Path(__file__).resolve().parents[1]
PREFIXES = ("", "/ko", "/ja", "/zh")
BLOG = "/blog/"
POST = "/blog/first-memory-save/"


def page(path: str) -> Document:
    return Document((ROOT / "site" / path.lstrip("/") / "index.html").read_text(encoding="utf-8"))


class SiteBlogTests(unittest.TestCase):
    def test_discovery_and_return_links_stay_in_the_readers_language(self):
        for prefix in PREFIXES:
            hub, post, memory = (prefix + path for path in (BLOG, POST, "/docs/memory/"))
            for origin, region, destination in (
                (prefix + "/", "header nav", hub),
                (prefix + "/", "footer", hub),
                (hub, "main article", post),
                (memory, "main", post),
                (post, "#sources", memory),
                (post, "#sources", hub),
            ):
                with self.subTest(origin=origin, region=region, destination=destination):
                    doc = page(origin)
                    links = doc.select(f'{region} a[href="{destination}"]')
                    self.assertTrue(any(doc.text(link) for link in links))

    def test_contents_link_to_each_headed_section_in_reading_order(self):
        for prefix in PREFIXES:
            with self.subTest(prefix=prefix):
                path = prefix + POST
                doc = page(path)
                sections = doc.select("article section")
                targets = [section.attrs["id"] for section in sections]
                self.assertEqual(targets[0], "overview")
                self.assertEqual(targets[-1], "sources")
                self.assertEqual(len(set(targets)), len(sections))
                self.assertEqual([node.attrs["href"] for node in doc.select(".journal-toc a")],
                                 [f"{path}#{target}" for target in targets])
                for target in targets:
                    self.assertTrue(doc.text(doc.one(f"#{target} > h2")))
                self.assertEqual([doc.text(n) for n in doc.select(".store-note code")], ["MEMORY.md", "USER.md"])

    def test_file_graph_uses_distinct_old_files_opened_during_first_save(self):
        data = json.loads((ROOT / "tools/benchmarks/memory_file_opens.json").read_text(encoding="utf-8"))
        restart = {r["omh"][:9]: r for r in data["runs"] if r["mode"] == "restart"}
        counts = []
        for rev in ("e6990671c", "90ba2ba5f"):
            run = restart[rev]
            self.assertEqual(run["population_per_section"], 5000)
            opens = run["open_events"]["first_save"]
            counts.append(f"{opens['records']['unique'] + opens['reviews']['unique']:,}")
        for prefix in PREFIXES:
            for path in (BLOG, POST):
                with self.subTest(path=prefix + path):
                    doc = page(prefix + path)
                    self.assertTrue(doc.text(doc.one(".pixel-chart figcaption")))
                    self.assertEqual([doc.text(node) for node in doc.select(".pixel-chart strong")], counts)
                    self.assertEqual(len(doc.select('.pixel-chart svg[aria-hidden="true"]')), 2)
                    # One bright dot per pattern tile. A stale SVG can disagree with its labels.
                    tile = doc.one(".pixel-chart pattern#earlier-dots").attrs
                    bright = doc.select('.pixel-chart rect[fill="url(#earlier-dots)"]')
                    dots = [(int(n.attrs["width"]) // int(tile["width"])) *
                            (int(n.attrs["height"]) // int(tile["height"])) for n in bright]
                    self.assertEqual([f"{n:,}" for n in dots], counts)
                    if path == POST:
                        self.assertEqual([doc.text(n) for n in doc.select("#evidence td")[:2]], counts)

    def test_session_timing_keeps_the_cost_of_the_slower_first_query_visible(self):
        # The two clocks are an earlier diagnostic. The table times a different build
        # through five saves and the first query. Totals use unrounded observations.
        for prefix in PREFIXES:
            with self.subTest(prefix=prefix):
                doc = page(prefix + POST)
                clocks = [doc.text(n).rstrip("s초秒") for n in doc.select(".two-clocks b")]
                self.assertEqual(clocks, ["35.94", "25.81"])
                self.assertTrue(doc.text(doc.one("#first-query table caption")))
                rows = [row for row in doc.select("#first-query tbody tr") if len(row.children) > 1]
                self.assertEqual([[doc.text(cell) for cell in row.children[1:]] for row in rows], [
                    ["59.70", "14.43", "10.94", "85.06"],
                    ["43.47", "10.56", "26.10", "80.14"],
                    ["31.27", "10.32", "12.02", "53.61"],
                    ["0.95", "7.92", "24.19", "33.05"],
                ])
