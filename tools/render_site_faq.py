"""Derive the central FAQ navigation and structured data from the visible English answers."""

from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from render_site_locales import ORIGIN, LocaleError, checked_file, faq_nodes, fields, read_json, require, safe_html
from site_faq.navigation import ENGLISH, GROUPS, navigation

ROOT = Path(__file__).resolve().parents[1]
URL = ORIGIN + "/faq/"


def check_sources(root, sources, ids):
    """Fail before writing if a reviewed question loses its source or its destination."""
    require(isinstance(sources, dict) and sources.keys() == set(ids), "FAQ source IDs differ from visible questions")
    for key, row in sources.items():
        fields(row, {"product", "platforms", "version", "reviewed", "sources", "issues", "related"})
        require(row["product"] in ("OMH", "omher", "both"), f"{key}: unknown product")
        for field in ("sources", "related", "platforms", "issues"):
            require(isinstance(row[field], list), f"{key}: expected {field} list")
        require(row["platforms"] and all(p in ("macOS", "Windows", "Linux") for p in row["platforms"]), f"{key}: platform")
        require(isinstance(row["version"], str) and row["version"].strip(), f"{key}: missing version scope")
        require(isinstance(row["reviewed"], str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", row["reviewed"]), f"{key}: review date")
        date.fromisoformat(row["reviewed"])
        require(all(type(n) is int and n > 0 for n in row["issues"]), f"{key}: invalid issue")
        require(row["sources"] and row["related"], f"{key}: missing evidence or destination")
        for path in row["sources"]:
            require(isinstance(path, str) and path, f"{key}: invalid source")
            if not path.startswith("https://"):
                checked_file(root, path.partition("#")[0])
        for link in row["related"]:
            require(isinstance(link, str) and link.startswith("/") and not link.startswith("//"), f"{key}: invalid guide")
            ref = urlsplit(link)
            path = checked_file(root / "site", ref.path.lstrip("/") + ("index.html" if ref.path.endswith("/") else ""))
            if ref.fragment:
                require(f'id="{ref.fragment}"' in path.read_text(encoding="utf-8"), f"{key}: missing guide anchor {link}")


def replace_region(source, name, indent, value):
    start = f"<!-- faq:{name}:begin -->"
    end = f"<!-- faq:{name}:end -->"
    require(source.count(start) == source.count(end) == 1 and source.index(start) < source.index(end),
            f"Missing or repeated FAQ {name} boundary")
    return source[:source.index(start) + len(start)] + "\n" + indent + value + "\n" + indent + source[source.index(end):]


def render(source, root=ROOT):
    doc, slots = faq_nodes(source, "/faq/")
    ids = [section.attrs["id"] for section, _ in slots]
    require(ids == [key for group in GROUPS for key in group], "FAQ questions must match the reviewed topic order")
    check_sources(root, read_json(checked_file(root, "tools/site_faq/sources.json").read_text(encoding="utf-8")), ids)
    questions = {}
    entities = []
    for (section, heading), key in zip(slots, ids, strict=True):
        require([n.tag for n in section.children] == ["h2", "p"], f"{key}: use one heading and one answer")
        question = doc.text(heading)
        require(question and question not in questions.values(), f"{key}: empty or duplicate question")
        questions[key] = question
        paragraph = section.children[1]
        safe_html(doc.outer(paragraph), answer=True)
        answer = doc.text(paragraph)
        require(40 <= len(answer.split()) <= 80, f"{key}: answer must be 40–80 words")
        entities.append({"@type": "Question", "url": URL + "#" + key, "name": question,
                         "acceptedAnswer": {"@type": "Answer", "text": answer}})
    graph = {"@context": "https://schema.org", "@graph": [
        {"@type": "FAQPage", "@id": URL + "#faq", "url": URL, "inLanguage": "en",
         "name": doc.text(doc.one("h1")), "mainEntity": entities},
        {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Home", "item": ORIGIN + "/"},
            {"@type": "ListItem", "position": 2, "name": "FAQ", "item": URL},
        ]},
    ]}
    data = json.dumps(graph, ensure_ascii=False, indent=2).replace("<", "\\u003c").replace("\n", "\n    ")
    script = '<script type="application/ld+json">\n    ' + data + '\n    </script>'
    source = replace_region(source, "schema", "    ", script)
    return replace_region(source, "nav", "      ", navigation(questions, ENGLISH))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        file = checked_file(ROOT, "site/faq/index.html")
        original = file.read_text(encoding="utf-8")
        result = render(original)
        if result != original:
            if args.check:
                raise LocaleError("Stale FAQ output. Run uv run python tools/render_site_faq.py --write")
            file.write_text(result, encoding="utf-8", newline="\n")
    except (ValueError, OSError) as exc:
        print(f"faq: {exc}", file=sys.stderr)
        return 1
    print("faq: verified navigation, answers, sources and structured data")
    return 0


if __name__ == "__main__":
    sys.exit(main())
