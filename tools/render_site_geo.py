"""Answer-engine (GEO) surfaces for omher.app.

Two jobs, both run by the Pages workflow so no page or skill PR has to touch
them by hand:

    uv run python tools/render_site_geo.py --write      # committed site/
    uv run python tools/render_site_geo.py --build _site # built copy only

`--write` stamps the public skill count (every skill outside the ULW engine,
the same set the skill guide lists) into the few places that state it, and
refreshes the home page's falling-name list from `skills/*/SKILL.md`. Pages
runs it before copying `site/`, like the skill guide renderer, so adding a
skill never needs a site edit.

`--build` works on the built copy only:
- writes `llms.txt` (what OMH and omher are, how to install, one line per
  sitemap page) and `llms-full.txt` (the same pages as plain text) for AI
  agents and answer engines;
- adds `<lastmod>` to every sitemap entry from the page's last git commit;
- publishes a reference page for each public skill, dated from its source history;
- adds a `BreadcrumbList` JSON-LD block to every indexable page below the
  home page that does not already carry one.
"""
from __future__ import annotations

import argparse
from collections import Counter
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

from omh.catalogs.skill_display_names import workflow_title

try:
    import render_site_skills as skills
    from site_faq.languages import FAQ_ONLY, LOCALES, TRANSLATIONS
except ModuleNotFoundError:  # Imported from the repository root rather than run as a script.
    from tools import render_site_skills as skills
    from tools.site_faq.languages import FAQ_ONLY, LOCALES, TRANSLATIONS

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
SKILLS = ROOT / "skills"
ORIGIN = "https://omher.app"
FAQ_URLS = {f"{ORIGIN}/faq/"} | {f"{ORIGIN}/{key}/faq/" for key in TRANSLATIONS}

DEFINITION = (
    "Oh My Hermes (OMH) is an independent, MIT-licensed orchestration layer with a plugin for Hermes Agent. "
    "Run `omh` to open the OMH Native TUI over the Hermes gateway. Ask in plain language or use "
    "`/dag <task>` to run independent steps in parallel and check their results. "
    "OMH provides specialist skills, model chains by task and reviewed project memory. "
    "Hermes manages provider access and runs the models and tools. "
    "omher is the desktop app for your Hermes bots on macOS, Windows and Linux."
)
INSTALL = (
    "OMH (macOS, Linux): `curl -fsSL https://omher.app/install | sh`, then `omh setup`.",
    "OMH (Windows PowerShell): `irm https://omher.app/install.ps1 | iex`, then `omh setup`.",
    "omher desktop app (macOS, Linux): `curl -fsSL https://omher.app/omher | sh`; "
    "Windows: `irm https://omher.app/omher.ps1 | iex`.",
)
LINKS = (
    ("Source code (GitHub)", "https://github.com/rlaope/oh-my-hermes"),
    ("Releases", "https://github.com/rlaope/oh-my-hermes/releases"),
    ("Hermes Marketplace entry", "https://hermes-agent.nousresearch.com/marketplace/omh"),
    ("Hermes Agent (the host agent, by Nous Research)", "https://github.com/NousResearch/hermes-agent"),
)
# llms.txt section per URL prefix, checked in order; the first match wins.
SECTIONS = (
    ("Start here", ("/", "/guide/", "/faq/")),
    ("omher desktop app", ("/desktop/",)),
    ("Use cases", ("/use-cases/",)),
    ("Blog", ("/blog/",)),
    ("Skills", ("/docs/skills/",)),
    ("Docs", ("/docs/",)),
)
# Keep a single cited example per skill in the full text. Lane and reference
# pages share their examples with the guide, even when their checklists differ.
FULL_TEXT_SKIP = re.compile(r"^/docs/skills/(?:reference/)?[^/]+/$")
SKILL_GUIDE = "/docs/skills/"
REFERENCE_PREFIX = SKILL_GUIDE + "reference/"


# ---------------------------------------------------------------- skill count


def skill_names() -> list[str]:
    return sorted(p.parent.name for p in SKILLS.glob("*/SKILL.md"))


def is_ulw(name: str) -> bool:
    return skills.excluded(name)


def public_skill_count(names: list[str]) -> int:
    return sum(not is_ulw(n) for n in names)


def skill_summary(record: dict) -> str:
    """Keep the guide's description, shipped example and citation together."""
    description = record["summary"] or record["hook"]
    example = f' Example: “{record["prompt"]}”' if record["prompt"] else ""
    if not example and record["triggers"]:
        example = " Trigger phrases: " + ", ".join(record["triggers"]) + "."
    changed = ""
    if "revision" in record:
        changed = f' Reference: <{ORIGIN}{skills.detail_path(record)}>. Source updated {record["revision"][0]}.'
    return f'- {record["name"]}: {description}{example}{changed} <{ORIGIN}{skills.skill_path(record)}>'


# (page, pattern, replacement template); each pattern must match exactly once,
# so a redesign that drops a stamped phrase fails loudly instead of going stale.
STAMPS = (
    ("index.html", r"(<b data-skn=\")\d+(\">)\d+(</b>)", r"\g<1>{n}\g<2>{n}\g<3>"),
    ("docs/index.html", r"(One front door for )\d+( skills\.)", r"\g<1>{n}\g<2>"),
)
SKILL_ARRAY = re.compile(r"const SKILLS = \[[^\]]*\];")


def stamp_counts(site: Path, names: list[str]) -> dict[str, str]:
    """Return {relative path: new text} for every page the stamps touch."""
    n = public_skill_count(names)
    out: dict[str, str] = {}
    for rel, pattern, template in STAMPS:
        text = out.get(rel) or (site / rel).read_text(encoding="utf-8")
        new, hits = re.subn(pattern, template.replace("{n}", str(n)), text)
        if hits != 1:
            raise SystemExit(f"{rel}: expected one match for {pattern!r}, found {hits}")
        out[rel] = new
    home = out["index.html"]
    # The animation shows workflow names. Keep the on-disk IDs for catalog lookups.
    array = "const SKILLS = " + json.dumps([workflow_title(n) for n in names], ensure_ascii=False) + ";"
    home, hits = SKILL_ARRAY.subn(lambda _m: array, home)
    if hits != 1:
        raise SystemExit(f"index.html: expected one `const SKILLS = [...]`, found {hits}")
    out["index.html"] = home
    return out


# ---------------------------------------------------------------- page parsing


class _Page(HTMLParser):
    """Title, meta, canonical, JSON-LD and the readable text of one page."""

    DROP = {"script", "style", "noscript", "svg", "canvas", "template", "nav", "header", "footer", "button", "dialog"}
    BLOCK = {"p", "li", "h1", "h2", "h3", "h4", "pre", "tr", "dt", "dd", "summary", "section", "div", "br"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.meta: dict[str, str] = {}
        self.canonical = ""
        self.jsonld: list[str] = []
        self.has_main = False
        self._chunks: list[str] = []
        self._main_chunks: list[str] = []
        self._stack: list[tuple[str, bool, bool]] = []
        self._drop = 0
        self._in_main = 0
        self._in_title = False
        self._in_jsonld = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {k: v or "" for k, v in attrs}
        if tag == "meta":
            key = values.get("name") or values.get("property")
            if key:
                self.meta[key] = values.get("content", "")
        elif tag == "link" and "canonical" in values.get("rel", "").split():
            self.canonical = values.get("href", "")
        elif tag == "title":
            self._in_title = True
        elif tag == "script" and values.get("type") == "application/ld+json":
            self._in_jsonld = True
            self.jsonld.append("")
        if tag in ("meta", "link", "br", "img", "input", "source", "hr", "wbr"):
            if tag == "br":
                self._emit("\n")
            return
        # A docs hero is commonly a <header> inside <main>; it contains
        # the page's definition, not site chrome. Keep it for answer engines.
        classes = set(values.get("class", "").split())
        dropped = (
            (tag in self.DROP and not (tag == "header" and self._in_main))
            or (tag == "aside" and "docs-toc" in classes)
            or values.get("aria-hidden") == "true"
        )
        # These cards lay out adjacent labels with CSS rather than whitespace.
        # Restrict extra separators to the cards to preserve inline prose.
        card = bool(classes & {"docs-start-card", "docs-lane-map", "use-case-skills"})
        label = tag in {"span", "strong", "em"} and any(entry[2] for entry in self._stack[-2:])
        if not dropped and (label or self._table_boundary(tag)):
            self._emit(" ")
        self._stack.append((tag, dropped, card))
        if dropped:
            self._drop += 1
        if tag == "main":
            self.has_main = True
            self._in_main += 1
        if tag in self.BLOCK:
            self._emit("\n")
            # Keep a direct source link with each answer, including in translated
            # full text. Only canonical pages get a top-level URL: record.
            if tag == "section" and not self._drop:
                anchor = values.get("id", "")
                answer = (
                    ("faq-page__item" in classes and self.canonical in FAQ_URLS)
                    or ("ai-question" in classes and self.canonical.startswith(f"{ORIGIN}/use-cases/"))
                )
                if answer and re.fullmatch(r"[a-z0-9-]+", anchor):
                    self._emit(f"<{self.canonical}#{anchor}>")
            if tag in ("h1", "h2", "h3", "h4"):
                self._emit("#" * int(tag[1]) + " ")
            elif tag == "li":
                self._emit("- ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        if tag == "script":
            self._in_jsonld = False
        if all(open_tag != tag for open_tag, _, _ in self._stack):
            return
        while self._stack:
            open_tag, dropped, _ = self._stack.pop()
            if dropped:
                self._drop -= 1
            if open_tag == "main":
                self._in_main -= 1
            if open_tag in self.BLOCK:
                self._emit("\n")
            elif not dropped and self._table_boundary(open_tag):
                self._emit(" ")
            if open_tag == tag:
                break

    def _table_boundary(self, tag: str) -> bool:
        # Separate cells and their inline labels, not prose or code internals.
        ancestors = {open_tag for open_tag, _, _ in self._stack}
        return not self._drop and (
            tag in {"th", "td"}
            or (
                tag in {"span", "code"}
                and bool(ancestors & {"th", "td"})
                and not ancestors & {"pre", "code"}
            )
        )

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        if self._in_jsonld:
            self.jsonld[-1] += data
        if not self._drop:
            self._emit(data)

    def _emit(self, text: str) -> None:
        self._chunks.append(text)
        if self._in_main:
            self._main_chunks.append(text)

    def text(self) -> str:
        raw = "".join(self._main_chunks if self.has_main else self._chunks)
        lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in raw.split("\n")]
        out: list[str] = []
        for line in lines:
            if line in ("", "-", "#", "##", "###", "####"):
                if out and out[-1] != "":
                    out.append("")
                continue
            out.append(line)
        return "\n".join(out).strip()


def parse(path: Path) -> _Page:
    page = _Page()
    page.feed(path.read_text(encoding="utf-8"))
    return page


def sitemap_urls(site: Path) -> list[str]:
    tree = ET.fromstring((site / "sitemap.xml").read_text(encoding="utf-8"))
    return [n.text for n in tree.findall("{http://www.sitemaps.org/schemas/sitemap/0.9}url/{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]


def locale_for(path: str) -> str | None:
    prefix = path.strip("/").split("/", 1)[0]
    return prefix if prefix in TRANSLATIONS else None


def local(site: Path, url: str) -> Path:
    path = url[len(ORIGIN):].lstrip("/")
    return site / path / "index.html" if path == "" or path.endswith("/") else site / path


def url_path(url: str) -> str:
    return url[len(ORIGIN):] or "/"


def short_title(page: _Page) -> str:
    title = page.meta.get("og:title") or page.title
    return re.sub(r"\s*[|·]\s*Oh-My-Hermes\s*$", "", " ".join(title.split())).strip()


# ---------------------------------------------------------------- llms.txt


def section_for(path: str) -> str:
    for name, prefixes in SECTIONS:
        if any(path == p if p == "/" else path.startswith(p) for p in prefixes):
            return name
    return "More"


def render_llms(site: Path, records: list[dict] | None = None) -> str:
    urls = sitemap_urls(site)
    grouped: dict[str, list[str]] = {}
    counts = Counter(locale_for(url_path(url)) for url in urls)
    sections = {}
    for key in TRANSLATIONS:
        label = "简体中文" if key == "zh" else LOCALES[key][2]
        sections[key] = label + (" (FAQ)" if key in FAQ_ONLY else f" ({counts[key]} pages)")
    references = {ORIGIN + skills.detail_path(r): r for r in records or []}
    for url in urls:
        if url in references:
            rec = references[url]
            grouped.setdefault("Skill reference", []).append(
                f'- [{rec["name"]}]({url}): {rec["hook"]} (updated {rec["revision"][0]})'
            )
            continue
        page = parse(local(site, url))
        description = " ".join(page.meta.get("description", "").split())
        line = f"- [{short_title(page)}]({url}): {description}".rstrip(": ")
        locale = locale_for(url_path(url))
        section = sections[locale] if locale else section_for(url_path(url))
        grouped.setdefault(section, []).append(line)
    order = [name for name, _ in SECTIONS] + ["More", *sections.values(), "Skill reference"]
    parts = ["# Oh My Hermes (OMH) and omher", "", f"> {DEFINITION}", ""]
    parts += [
        "OMH is an independent, unofficial project on top of Hermes Agent; it does not patch "
        "or replace Hermes. It is not affiliated with Nous Research, Anthropic or OpenAI. "
        "Other repositories also named oh-my-hermes are separate projects; this one is "
        "github.com/rlaope/oh-my-hermes, published at omher.app.",
        "",
        "## Install",
        "",
    ]
    parts += [f"- {line}" for line in INSTALL]
    if records:
        latest = max(r["revision"][0] for r in records)
        parts += [
            "", "## Skill updates", "",
            f"The guide is rebuilt from {len(records)} public skills on every deployment. "
            f"The latest change to skill instructions or example contracts landed on {latest}. "
            "Each card links to its source change. "
            "[Browse skill history](https://github.com/rlaope/oh-my-hermes/commits/main/skills/).",
        ]
    for name in order:
        if name in grouped:
            parts += ["", f"## {name}", "", *grouped[name]]
    parts += ["", "## Optional", ""]
    parts += [f"- [{label}]({url})" for label, url in LINKS]
    parts += [f"- [English site text, skill examples and links to translations]({ORIGIN}/llms-full.txt)"]
    return "\n".join(parts) + "\n"


def render_llms_full(site: Path, records: list[dict] | None = None) -> str:
    parts = ["# Oh My Hermes (OMH) and omher: full site text", "", f"> {DEFINITION}", ""]
    for url in sitemap_urls(site):
        if FULL_TEXT_SKIP.match(url_path(url)) or locale_for(url_path(url)):
            continue
        page = parse(local(site, url))
        if url_path(url) == SKILL_GUIDE:
            if records is None:
                records = skills.records(SKILLS)
            body = "\n".join(
                [f"{len(records)} OMH skills. Each link opens the skill's guide and source.", ""]
                + [skill_summary(record) for record in records]
            )
        else:
            body = page.text()
        parts += ["", "---", "", f"# {short_title(page)}", "", f"URL: {url}", "", body]
    for locale in TRANSLATIONS:
        if (site / locale / "llms-full.txt").is_file():
            parts += ["", f"- [{locale}: translated full text]({ORIGIN}/{locale}/llms-full.txt)"]
    return "\n".join(parts).rstrip() + "\n"


# ---------------------------------------------------------------- sitemap lastmod


def skill_revisions(root: Path) -> dict[str, tuple[str, str]]:
    """One history walk. A merge counts when the public files change on the first parent."""
    if subprocess.check_output(["git", "rev-parse", "--is-shallow-repository"], cwd=root, text=True).strip() != "false":
        raise ValueError("Skill update dates require full git history")
    history = subprocess.check_output(
        ["git", "log", "--first-parent", "--no-renames", "--format=@%cs %H", "--name-only", "--",
         "skills/*/SKILL.md", "skills/*/references/full-contract.md"],
        cwd=root, encoding="utf-8", timeout=120,
    )
    revisions = {}
    current = None
    for line in history.splitlines():
        stamp = re.fullmatch(r"@(\d{4}-\d{2}-\d{2}) ([0-9a-f]{40})", line)
        if stamp:
            current = (stamp[1], stamp[2])
        path = re.fullmatch(r"skills/([^/]+)/(?:SKILL\.md|references/full-contract\.md)", line)
        if current and path:
            revisions.setdefault(path[1], current)
    return revisions


def publish_skill_dates(site: Path, root: Path) -> list[dict]:
    records = skills.records(root / "skills")
    revisions = skill_revisions(root)
    seen = set()
    for record in records:
        name = record["name"]
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name) or name in seen:
            raise ValueError(f"Invalid or duplicate skill identifier: {name}")
        seen.add(name)
        if name not in revisions:
            raise ValueError(f"Missing skill source history for {name}")
        record["revision"] = revisions[name]
    for record in records:
        target = local(site, ORIGIN + skills.detail_path(record))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(skills.detail_page(record, records), encoding="utf-8")
    for source, body in skills.pages(records).items():
        (site / source.relative_to(skills.ROOT / "site")).write_text(body, encoding="utf-8")
    return records


def last_commit_date(source: Path, root: Path = ROOT) -> str | None:
    try:
        result = subprocess.run(
            ["git", "log", "-1", "--format=%cs", "--", str(source)],
            cwd=root, capture_output=True, text=True, timeout=60, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    date = result.stdout.strip()
    return date if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) else None


def add_lastmod(text: str, date_for, *, reference_urls: tuple[str, ...] = ()) -> str:
    namespace = "http://www.sitemaps.org/schemas/sitemap/0.9"
    ET.register_namespace("", namespace)
    ET.register_namespace("xhtml", "http://www.w3.org/1999/xhtml")
    tree = ET.fromstring(text)
    # Only this subtree belongs to the build. Refresh it on repeat builds
    # without changing the hand-authored URLs or their locale alternates.
    if reference_urls:
        for node in tree.findall(f"{{{namespace}}}url"):
            if node.findtext(f"{{{namespace}}}loc", "").startswith(ORIGIN + REFERENCE_PREFIX):
                tree.remove(node)
        for url in reference_urls:
            node = ET.SubElement(tree, f"{{{namespace}}}url")
            ET.SubElement(node, f"{{{namespace}}}loc").text = url
    for node in tree.findall("{" + namespace + "}url"):
        url = node.findtext("{" + namespace + "}loc")
        date = date_for(url)
        if not date:
            continue
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            raise ValueError(f"invalid lastmod: {url}")
        dates = node.findall("{" + namespace + "}lastmod")
        if len(dates) > 1:
            raise ValueError(f"duplicate lastmod: {url}")
        if dates:
            dates[0].text = date
        else:
            value = ET.Element("{" + namespace + "}lastmod")
            value.text = date
            node.insert(1, value)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(tree, encoding="unicode") + "\n"


# ---------------------------------------------------------------- breadcrumbs


def breadcrumbs(site: Path, url: str) -> dict | None:
    path = url_path(url)
    if path == "/" or not path.endswith("/") or locale_for(path):
        return None
    listed = set(sitemap_urls(site))
    segments = path.strip("/").split("/")
    items = [{"@type": "ListItem", "position": 1, "name": "Home", "item": f"{ORIGIN}/"}]
    for depth in range(1, len(segments) + 1):
        crumb = f"{ORIGIN}/{'/'.join(segments[:depth])}/"
        if crumb != url and crumb not in listed:
            continue
        name = short_title(parse(local(site, crumb)))
        items.append({"@type": "ListItem", "position": len(items) + 1, "name": name, "item": crumb})
    return {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": items}


def has_breadcrumbs(page: _Page) -> bool:
    for block in page.jsonld:
        try:
            data = json.loads(block)
        except ValueError:
            continue
        nodes = data.get("@graph", [data]) if isinstance(data, dict) else data
        if any(isinstance(n, dict) and n.get("@type") == "BreadcrumbList" for n in nodes):
            return True
    return False


def add_breadcrumbs(site: Path) -> int:
    added = 0
    for url in sitemap_urls(site):
        path = local(site, url)
        if has_breadcrumbs(parse(path)):
            continue
        data = breadcrumbs(site, url)
        if data is None:
            continue
        block = (
            '    <script type="application/ld+json">'
            + json.dumps(data, ensure_ascii=False)
            + "</script>\n"
        )
        text = path.read_text(encoding="utf-8")
        text, hits = re.subn(r"</head>", lambda m: block + m.group(0), text, count=1)
        if hits:
            path.write_text(text, encoding="utf-8")
            added += 1
    return added


# ---------------------------------------------------------------- entry points


def build(site: Path, root: Path = ROOT) -> None:
    records = publish_skill_dates(site, root) if ORIGIN + SKILL_GUIDE in sitemap_urls(site) else []
    references = {ORIGIN + skills.detail_path(r): r["revision"][0] for r in records}
    source_dates: dict[str, str] = {}
    for record in records:
        for path in (SKILL_GUIDE, skills.lane_path(skills.lane_key(record))):
            source_dates[path] = max(source_dates.get(path, ""), record["revision"][0])

    def date_for(url: str) -> str | None:
        if url in references:
            return references[url]
        # Locale lastmod is already the max of real English/catalog/partial
        # commits. Never query a nonexistent generated locale git path.
        if locale_for(url_path(url)):
            return None
        built = local(site, url)
        page_date = last_commit_date(root / "site" / built.relative_to(site), root=root)
        return max(page_date or "", source_dates.get(url_path(url), "")) or None

    sitemap = site / "sitemap.xml"
    xml = add_lastmod(sitemap.read_text(encoding="utf-8"), date_for, reference_urls=tuple(references))
    sitemap.write_text(xml, encoding="utf-8")
    crumbs = add_breadcrumbs(site)
    (site / "llms.txt").write_text(render_llms(site, records), encoding="utf-8")
    (site / "llms-full.txt").write_text(render_llms_full(site, records), encoding="utf-8")
    dated = sitemap.read_text(encoding="utf-8").count("<lastmod>")
    print(f"geo: llms.txt + llms-full.txt, {dated} lastmod, {crumbs} breadcrumb block(s)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="stamp skill counts into site/")
    mode.add_argument("--check", action="store_true", help="fail when site/ counts are stale")
    mode.add_argument("--build", type=Path, metavar="SITE_DIR", help="add llms.txt, lastmod, breadcrumbs")
    args = parser.parse_args(argv)
    if args.build:
        build(args.build)
        return 0
    pages = stamp_counts(SITE, skill_names())
    stale = [rel for rel, text in pages.items() if (SITE / rel).read_text(encoding="utf-8") != text]
    if args.write:
        for rel in stale:
            (SITE / rel).write_text(pages[rel], encoding="utf-8")
        print(f"skill count {public_skill_count(skill_names())}; rewrote {len(stale)} page(s)")
        return 0
    if stale:
        print("stale: " + ", ".join(stale) + "; run tools/render_site_geo.py --write")
        return 1
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
