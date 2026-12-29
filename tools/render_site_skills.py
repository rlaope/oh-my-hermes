"""Render the public skill guide at site/docs/skills/index.html, plus one
page per workflow lane at site/docs/skills/<lane-slug>/index.html.
The Pages GEO build also renders a reference for each dated skill.

The pages are built from the generated tap pack (`skills/*/SKILL.md` and
`skills/*/references/full-contract.md`). The ULW engine (`ulw-*`,
`dag-ulw`) has its own section on the home page and is left out here.

    uv run python tools/render_site_skills.py --write
    uv run python tools/render_site_skills.py --check
"""
from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
import re

from omh.catalogs.skill_display_names import workflow_title

try:
    from site_ai_workflows import WORKFLOWS
except ModuleNotFoundError:  # Loaded from the repository root by tests and other renderers.
    from tools.site_ai_workflows import WORKFLOWS

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"
PAGE = ROOT / "site" / "docs" / "skills" / "index.html"

# Lane order and short labels follow the `Workflow Lane` line every skill body carries.
LANES = (
    ("Intent -> plan", "plan", "Plan and decide"),
    ("Coding handoff", "code", "Code, review and ship"),
    ("Research and company ops", "research", "Research and company ops"),
    ("Materials and visual summaries", "materials", "Materials and visuals"),
    ("Automation and status", "ops", "Automation and status"),
    ("Retained knowledge", "memory", "Memory and knowledge"),
)
LANE_FALLBACK = "Research and company ops"
ORIGIN = "https://omher.app"
# The spelling link previews and page titles use; visible page text keeps "Oh My Hermes".
SITE_NAME = "Oh-My-Hermes"
# Services cache a preview picture by its address: raise v when the picture changes.
SHARE_IMAGE = "https://omher.app/assets/og/omh-share.png?v=3"
SHARE_ALT = f"{SITE_NAME}: apps and skills for Hermes Agent."
# One public page per lane: (url slug, page name, what the lane's skills do,
# related focused guide (path, label) or None).
LANE_PAGES = {
    "plan": (
        "intent-to-plan",
        "Intent to plan",
        "clarify a request, plan the work, and settle technical and product decisions before anything is built",
        ("/docs/intent-to-plan/", "Intent to plan"),
    ),
    "code": (
        "coding-handoff",
        "Coding handoff",
        "prepare work for a coding owner such as Codex, Claude Code, or Hermes and cover debugging, review, CI, release, and merge evidence",
        ("/docs/executor-handoff/", "Executor handoff"),
    ),
    "research": (
        "research-and-company-ops",
        "Research and company ops",
        "research markets, papers, and data, and run company work such as decisions, meetings, support, sales, finance, and hiring",
        ("/docs/product-ops/", "Company and product ops"),
    ),
    "materials": (
        "materials-and-visuals",
        "Materials and visual summaries",
        "produce and check deliverables: web and app UI, design direction, accessibility, visual QA, decks, reports, images, and video",
        ("/docs/design-orchestration/", "Design orchestration"),
    ),
    "ops": (
        "automation-and-status",
        "Automation and status",
        "set up and watch Hermes and the work around it: schedules, connectors, gateways, terminals, agent sessions, incidents, run health, and skill upkeep",
        None,
    ),
    "memory": (
        "retained-knowledge",
        "Retained knowledge",
        "keep what a project learned: reviewed memory entries, rejected alternatives, and a wiki, with checks for stale entries",
        None,
    ),
}
MAX_TRIGGERS = 6
MAX_BULLETS = 3
SHARED_LINE = 3


def excluded(name: str) -> bool:
    return name == "dag-ulw" or name.startswith("ulw-")


def _frontmatter(text: str) -> dict[str, str]:
    match = re.match(r"---\n(.*?)\n---\n", text, re.S)
    fields: dict[str, str] = {}
    if not match:
        return fields
    for line in match.group(1).splitlines():
        found = re.match(r"\s*(name|description|category|role|phase|related_skills):\s*(.*)$", line)
        if found and found.group(1) not in fields:
            value = found.group(2).strip()
            if len(value) >= 2 and value[0] == value[-1] == '"':
                value = value[1:-1]
            fields[found.group(1)] = value
    return fields


def _sections(text: str) -> dict[str, str]:
    body = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)
    parts = re.split(r"^## +(.+?)\s*$", body, flags=re.M)
    sections = {"_intro": re.sub(r"\A\s*# .*\n", "", parts[0]).strip()}
    for index in range(1, len(parts) - 1, 2):
        sections.setdefault(parts[index].strip(), parts[index + 1].strip())
    return sections


def _paragraph(block: str) -> str:
    for chunk in re.split(r"\n\s*\n", block or ""):
        chunk = chunk.strip()
        if chunk and not chunk.startswith(("- ", "* ", "1. ", "Strong routing signals")):
            return " ".join(line.strip() for line in chunk.splitlines())
    return ""


def _bullets(block: str) -> list[str]:
    items: list[str] = []
    for line in (block or "").splitlines():
        found = re.match(r"\s*(?:[-*]|\d+\.)\s+(.*)$", line)
        if found and not line.startswith((" ", "\t")):
            items.append(found.group(1).strip())
        elif items and line.strip() and line.startswith((" ", "\t")):
            items[-1] += " " + line.strip()
    return items


def _lane(sections: dict[str, str]) -> str:
    found = re.search(r"Current lane: \*\*(.+?)\*\*", sections.get("Workflow Lane", ""))
    lane = found.group(1) if found else LANE_FALLBACK
    return lane if lane in {entry[0] for entry in LANES} else LANE_FALLBACK


def _example(block: str) -> tuple[str, str]:
    good = (block or "").split("Bad example:")[0]
    prompt = re.search(r"- Prompt:\s*(.+)", good)
    expected = re.search(r"- Expected behavior:\s*(.+)", good)
    return (prompt.group(1).strip() if prompt else "", expected.group(1).strip() if expected else "")


def _summary(description: str) -> tuple[str, str, list[str]]:
    text = re.sub(r"^\[omh\]\s*", "", description)
    triggers: list[str] = []
    said = re.search(r"\s*Use when the user says:\s*(.+)$", text)
    if said:
        text = text[: said.start()].strip()
        triggers = [t.strip().rstrip(".") for t in said.group(1).split(",") if t.strip()]
    hook, _, rest = text.partition(": ")
    if not rest:
        return text, "", triggers
    rest = rest[0].upper() + rest[1:]
    return hook.strip(), rest.strip(), triggers


def _reference_sections(source: dict[str, str]) -> dict[str, list[str]]:
    """Read the named lists in compact contracts and older inline skills."""
    contract = (source.get("Full Input, Output, and Artifact Expectations")
                or source.get("Workflow Contract") or source.get("Catalog Metadata", ""))

    def named_list(label: str) -> list[str]:
        block = contract.partition(label + ":\n")[2].strip().split("\n\n", 1)[0]
        return _bullets(block)

    return {
        "inputs": named_list("Required inputs"),
        "outputs": named_list("Expected outputs"),
        "boundaries": _bullets(source.get("Do Not Use When", "")),
        # The documentation and routing skills have their own answer contracts.
        "sources": _bullets(source.get("Public Product vs Local Install", "")),
        "answer": _bullets(source.get("Answer Contract", "")),
        "routing": [_paragraph(source["Routing Contract"])] if "Routing Contract" in source else [],
    }


def skill_record(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    front = _frontmatter(text)
    sections = _sections(text)
    hook, summary, triggers = _summary(front.get("description", ""))
    why = _paragraph(sections.get("Why This Exists", ""))
    if not why:
        why = _paragraph(sections.get("_intro", ""))
    when = re.sub(r"^Use (?:this skill )?when\s+", "", _paragraph(sections.get("When to Use", "")))
    when = when[:1].upper() + when[1:]
    steps = _bullets(sections.get("Procedure", "")) or _bullets(sections.get("Default Behavior", ""))
    prompt, expected = _example(sections.get("Examples", ""))
    # Compact skills move examples out of the main body. Keep the prompt
    # and its expected result together, with a link to the file they came from.
    contract = path.parent / "references" / "full-contract.md"
    contract_example = False
    extra = _sections(contract.read_text(encoding="utf-8")) if contract.is_file() else {}
    if not prompt and extra:
        prompt, expected = _example(extra.get("Examples", ""))
        contract_example = bool(prompt)
    return {
        "name": front.get("name") or path.parent.name,
        "role": front.get("role", ""),
        "category": front.get("category", ""),
        "hook": hook,
        "summary": summary,
        "triggers": triggers[:MAX_TRIGGERS],
        "related": [s.strip() for s in front.get("related_skills", "").strip("[]").split(",") if s.strip()],
        "lane": _lane(sections),
        "why": why,
        "when": when,
        "steps": steps[:4],
        "avoid": _bullets(sections.get("Do Not Use When", ""))[:MAX_BULLETS],
        "prompt": prompt,
        "expected": expected,
        "contract_example": contract_example,
        "reference": _reference_sections(extra or sections),
        "done": _bullets(sections.get("Completion Checklist", "")),
    }


def records(root: Path = SKILLS) -> list[dict]:
    paths = sorted(p for p in root.glob("*/SKILL.md") if not excluded(p.parent.name))
    raw = [skill_record(p) for p in paths]
    # Checklist lines shared by many skills are the common rail, not what this
    # skill checks; keep only the lines that say something about the skill itself.
    seen: dict[str, int] = {}
    for rec in raw:
        for line in rec["done"]:
            seen[line] = seen.get(line, 0) + 1
    for rec in raw:
        rec["done"] = [line for line in rec["done"] if seen[line] < SHARED_LINE][:MAX_BULLETS]
    # Link only published cards. A skill can also be found from another
    # skill's references without implying a new routing rule in Hermes.
    by_name = {r["name"]: r for r in raw}
    for rec in raw:
        rec["related"] = [n for n in rec["related"] if n in by_name and n != rec["name"]]
        rec["references"] = []
    for rec in raw:
        for name in rec["related"]:
            by_name[name]["references"].append(rec["name"])
    for rec in raw:
        related = rec["related"] or rec["references"][:3]
        rec["related_links"] = [(name, skill_path(by_name[name])) for name in related]
    return raw


def _inline(text: str, names: set[str], href: dict[str, str] | None = None) -> str:
    out: list[str] = []
    for index, piece in enumerate(re.split(r"`([^`]+)`", text)):
        if index % 2:
            code = html.escape(workflow_title(piece) if excluded(piece) else piece)
            if piece in names:
                target = html.escape((href or {}).get(piece, f"#{piece}"))
                out.append(f'<a class="skill-ref" href="{target}"><code>{code}</code></a>')
            else:
                out.append(f"<code>{code}</code>")
        else:
            escaped = html.escape(piece, quote=False)
            out.append(re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped))
    return "".join(out)


def _workflow_links(rec: dict) -> list[str]:
    return [
        f'<li><a href="/use-cases/{workflow.slug}/#{q.anchor}">{html.escape(q.title)}</a></li>'
        for workflow in WORKFLOWS for q in workflow.questions if rec["name"] in q.skills
    ]


def _question(rec: dict) -> str:
    question = next((t for t in rec["triggers"] if t.startswith(("what ", "how "))), "")
    return question[:1].upper() + question[1:] + "?" if question else ""


def _card(rec: dict, names: set[str], lane_key: str, href: dict[str, str] | None = None) -> str:
    name = html.escape(rec["name"])
    blocks: list[str] = []
    if rec["summary"]:
        blocks.append(f'<p class="skill-card__lead">{_inline(rec["summary"], names, href)}</p>')
    guides = _workflow_links(rec)
    if guides:
        blocks.append(f'<h4>Related workflows</h4><ul class="skill-workflows">{"".join(guides)}</ul>')
    if rec["why"]:
        blocks.append(f'<h4>Why it exists</h4><p>{_inline(rec["why"], names, href)}</p>')
    if rec["when"]:
        blocks.append(f'<h4>Use it when</h4><p>{_inline(rec["when"], names, href)}</p>')
    if rec["steps"]:
        items = "".join(f"<li>{_inline(s, names, href)}</li>" for s in rec["steps"])
        blocks.append(f"<h4>How it runs</h4><ol>{items}</ol>")
    if rec["prompt"]:
        expected = f'<p class="skill-example__result">{_inline(rec["expected"], names, href)}</p>' if rec["expected"] else ""
        blocks.append(
            '<h4>Example</h4><div class="skill-example">'
            f'<p class="skill-example__prompt">{_inline(rec["prompt"], names, href)}</p>{expected}</div>'
        )
    elif question := _question(rec):
        blocks.append(f'<h4>Try asking</h4><p>{html.escape(question)}</p>')
    if rec["avoid"]:
        items = "".join(f"<li>{_inline(s, names, href)}</li>" for s in rec["avoid"])
        blocks.append(f"<h4>Not for</h4><ul>{items}</ul>")
    if rec["done"]:
        items = "".join(f"<li>{_inline(s, names, href)}</li>" for s in rec["done"])
        blocks.append(f"<h4>Done when</h4><ul>{items}</ul>")
    if rec["triggers"]:
        chips = "".join(f"<code>{html.escape(t)}</code>" for t in rec["triggers"])
        blocks.append(f'<p class="skill-card__say"><span>Say</span>{chips}</p>')
    if rec["related_links"]:
        related = " · ".join(
            f'<a class="skill-ref" href="{html.escape(path)}">{html.escape(label)}</a>'
            for label, path in rec["related_links"]
        )
        blocks.append(f'<h4>Related skills</h4><p>{related}</p>')
    source = f"https://github.com/rlaope/oh-my-hermes/blob/main/skills/{name}"
    links = [
        f'<a href="{html.escape(skill_path(rec))}">Link to {name}</a>',
        f'<a href="{source}/SKILL.md">Skill instructions</a>',
    ]
    if rec["contract_example"]:
        links.append(f'<a href="{source}/references/full-contract.md#examples">Example source</a>')
    if "revision" in rec:
        date, commit = rec["revision"]
        links.insert(0, f'<a href="{detail_path(rec)}">Full reference</a>')
        links.append(
            f'<a href="https://github.com/rlaope/oh-my-hermes/commit/{commit}">'
            f'Source updated <time datetime="{date}">{date}</time></a>'
        )
    blocks.append(f'<p class="skill-card__source">{" · ".join(links)}</p>')
    return (
        f'<details class="skill-card" id="{name}" data-lane="{lane_key}">'
        f'<summary><span class="skill-card__name">{name}</span>'
        f'<span class="skill-card__hook">{_inline(rec["hook"], names, href)}</span></summary>'
        f'<div class="skill-card__body">{"".join(blocks)}</div></details>'
    )


def page_head(title: str, social_title: str, description: str, url: str, up: str, jsonld: list[dict] | None = None) -> str:
    """The shared head block (canonical, Open Graph, X card, icons); `up` is the relative path to site/."""
    desc = html.escape(description)
    social = html.escape(social_title)
    blocks = "".join(
        '    <script type="application/ld+json">\n'
        + "\n".join("      " + line for line in json.dumps(obj, indent=2, ensure_ascii=False).replace("<", r"\u003c").splitlines())
        + "\n    </script>\n"
        for obj in jsonld or []
    )
    return f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{html.escape(title, quote=False)}</title>
    <meta name="description" content="{desc}">
    <link rel="canonical" href="{url}">
    <meta property="og:type" content="article">
    <meta property="og:site_name" content="{SITE_NAME}">
    <meta property="og:title" content="{social}">
    <meta property="og:description" content="{desc}">
    <meta property="og:url" content="{url}">
    <meta property="og:image" content="{SHARE_IMAGE}">
    <meta property="og:image:type" content="image/png">
    <meta property="og:image:width" content="1200">
    <meta property="og:image:height" content="630">
    <meta property="og:image:alt" content="{SHARE_ALT}">
    <meta name="twitter:card" content="summary_large_image">
    <meta name="twitter:title" content="{social}">
    <meta name="twitter:description" content="{desc}">
    <meta name="twitter:image" content="{SHARE_IMAGE}">
    <meta name="twitter:image:alt" content="{SHARE_ALT}">
    <meta name="twitter:site" content="@rlaope">
    <meta name="twitter:creator" content="@rlaope">
    <link rel="icon" href="{up}favicon.ico" sizes="48x48">
    <link rel="icon" type="image/png" sizes="96x96" href="{up}assets/favicon-96.png">
    <link rel="apple-touch-icon" href="{up}assets/omh-logo-pinklight-180.png">
    <link rel="manifest" href="{up}site.webmanifest">
    <meta name="theme-color" content="#ec8fba">
    <link rel="stylesheet" href="{up}styles.css">
{blocks}  </head>
"""


def breadcrumb(trail: list[tuple[str, str]]) -> dict:
    """BreadcrumbList JSON-LD; `trail` is (name, absolute URL) from Home to the page."""
    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": index, "name": name, "item": url}
            for index, (name, url) in enumerate(trail, 1)
        ],
    }


def item_list(name: str, links: list[tuple[str, str]]) -> dict:
    """Mirror the visible lane links or skill cards in their display order."""
    return {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "name": name,
        "numberOfItems": len(links),
        "itemListElement": [
            {"@type": "ListItem", "position": position, "name": label, "url": ORIGIN + path}
            for position, (label, path) in enumerate(links, 1)
        ],
    }


GITHUB_ICON = (
    '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2C6.48 2 2 6.58 2 12.22c0 4.52 2.87 8.35 6.85 9.7.5.09.68-.22.68-.49v-1.73c-2.78.62-3.37-1.37-3.37-1.37-.45-1.18-1.11-1.5-1.11-1.5-.91-.64.07-.63.07-.63 1 .07 1.53 1.06 1.53 1.06.9 1.56 2.35 1.11 2.92.85.09-.66.35-1.11.63-1.37-2.22-.26-4.55-1.14-4.55-5.06 0-1.12.39-2.03 1.03-2.75-.1-.26-.45-1.31.1-2.71 0 0 .84-.28 2.75 1.05A9.37 9.37 0 0 1 12 6.92c.85 0 1.7.12 2.5.35 1.9-1.33 2.74-1.05 2.74-1.05.55 1.4.2 2.45.1 2.71.64.72 1.03 1.63 1.03 2.75 0 3.93-2.34 4.79-4.57 5.05.36.32.68.94.68 1.9v2.8c0 .27.18.58.69.48A10.06 10.06 0 0 0 22 12.22C22 6.58 17.52 2 12 2Z"></path></svg>'
)


def site_header() -> str:
    """Primary header with root-absolute links, for the generated hub pages."""
    return f"""    <a class="skip-link" href="#content">Skip to content</a>
    <header class="topbar topbar--solid" aria-label="Primary">
      <a class="brand brand--link" href="/">OMH</a>
      <nav class="nav" aria-label="Primary navigation">
        <a href="/docs/">Docs</a>
        <a href="/guide/">Start Guide</a>
        <a href="/docs/skills/">Skills</a>
        <a href="/docs/hermes-agent-architecture/">Architecture</a>
        <a class="nav__icon" href="https://github.com/rlaope/oh-my-hermes" aria-label="Open OMH on GitHub" title="GitHub repository">
          {GITHUB_ICON}
        </a>
        <a class="nav__dl" href="/desktop/download/">Download</a>
      </nav>
    </header>
"""


SCRIPT = """
    <script>
      (() => {
        const input = document.getElementById("skill-search");
        const chips = [...document.querySelectorAll("[data-lane-filter]")];
        const cards = [...document.querySelectorAll(".skill-card")];
        const searchable = new Map(cards.map((card) => {
          const parts = card.querySelectorAll("summary span, .skill-card__lead, .skill-example p, .skill-card__say code, .skill-workflows a");
          const text = [...parts].map((part) => part.textContent).join(" ").toLowerCase();
          return [card, {text, prefixes: " " + text.replace(/[^a-z0-9]+/g, " ")}];
        }));
        const groups = [...document.querySelectorAll(".skill-lane")];
        const count = document.getElementById("skill-count");
        let lane = "all";
        const apply = () => {
          const words = input.value.trim().toLowerCase().split(/\\s+/).filter(Boolean);
          let shown = 0;
          for (const card of cards) {
            const {text, prefixes} = searchable.get(card);
            // Match short terms like RAG and AI at word starts, never inside "average" or "email".
            const hit = (lane === "all" || card.dataset.lane === lane)
              && words.every((w) => /^[a-z0-9]{1,3}$/.test(w) ? prefixes.includes(" " + w) : text.includes(w));
            card.hidden = !hit;
            if (hit) shown += 1;
          }
          for (const group of groups) {
            group.hidden = !group.querySelector(".skill-card:not([hidden])");
          }
          count.textContent = String(shown);
        };
        input.addEventListener("input", apply);
        for (const chip of chips) {
          chip.addEventListener("click", () => {
            lane = chip.dataset.laneFilter;
            for (const other of chips) other.setAttribute("aria-pressed", String(other === chip));
            apply();
          });
        }
        document.getElementById("skill-expand").addEventListener("click", (event) => {
          const open = event.currentTarget.getAttribute("aria-pressed") !== "true";
          event.currentTarget.setAttribute("aria-pressed", String(open));
          event.currentTarget.textContent = open ? "Collapse all" : "Expand all";
          for (const card of cards) if (!card.hidden) card.open = open;
        });
        const openFromHash = () => {
          const card = location.hash && document.getElementById(decodeURIComponent(location.hash.slice(1)));
          if (!card || !card.classList.contains("skill-card")) return;
          if (card.hidden) {
            input.value = "";
            chips.find((chip) => chip.dataset.laneFilter === "all").click();
          }
          card.open = true;
          card.scrollIntoView({ block: "start", behavior: "instant" });
        };
        window.addEventListener("hashchange", openFromHash);
        window.addEventListener("load", openFromHash);
      })();
    </script>
"""


LANE_SCRIPT = """
    <script>
      (() => {
        const openFromHash = () => {
          const card = location.hash && document.getElementById(decodeURIComponent(location.hash.slice(1)));
          if (!card || !card.classList.contains("skill-card")) return;
          card.open = true;
          card.scrollIntoView({ block: "start", behavior: "instant" });
        };
        window.addEventListener("hashchange", openFromHash);
        window.addEventListener("load", openFromHash);
      })();
    </script>
"""


def lane_key(rec: dict) -> str:
    return {full: key for full, key, _ in LANES}[rec["lane"]]


def lane_path(key: str) -> str:
    return f"/docs/skills/{LANE_PAGES[key][0]}/"


def skill_path(rec: dict) -> str:
    return f"{lane_path(lane_key(rec))}#{rec['name']}"


def detail_path(rec: dict) -> str:
    """The GEO build validates skill IDs before rendering the reference tree."""
    return f"/docs/skills/reference/{rec['name']}/"


def detail_page(rec: dict, recs: list[dict]) -> str:
    """Publish a standalone reference from the same revision as the guide card."""
    url = ORIGIN + detail_path(rec)
    name = rec["name"]
    date, commit = rec["revision"]
    key = lane_key(rec)
    lane = LANE_PAGES[key][1]
    trail = [
        ("Home", f"{ORIGIN}/"), ("Docs", f"{ORIGIN}/docs/"), ("Skills", f"{ORIGIN}/docs/skills/"),
        (lane, ORIGIN + lane_path(key)), (name, url),
    ]
    repo = "https://github.com/rlaope/oh-my-hermes"
    source = f"{repo}/blob/{commit}/skills/{name}"
    sources = [f'<a href="{source}/SKILL.md">Skill instructions</a>']
    if rec["contract_example"]:
        sources.append(f'<a href="{source}/references/full-contract.md">Full contract</a>')
    title = f"{name} for Hermes Agent"
    description = (rec["summary"] or rec["hook"]).replace("`", "")
    article = {
        "@context": "https://schema.org", "@type": "TechArticle", "headline": title,
        "description": description, "url": url, "dateModified": date, "inLanguage": "en",
        "isBasedOn": f"{source}/SKILL.md", "mainEntityOfPage": url,
    }
    page_title = f"{rec['hook']} | {name} · {SITE_NAME}"
    head = page_head(page_title, title, description, url, "../../../../", [breadcrumb(trail), article])
    by_name = {r["name"]: r for r in recs}
    href = {skill: detail_path(record) for skill, record in by_name.items()}
    names = set(href) - {name}

    def inline(text: str) -> str:
        return _inline(text, names, href)

    sections: list[tuple[str, str, str]] = []
    prompt = rec["prompt"] or _question(rec)
    if prompt:
        example = f'<div class="ai-prompt"><p class="skill-example__prompt">{inline(prompt)}</p></div>'
        if rec["expected"]:
            example += f'<h3>Expected response</h3><p class="skill-example__result">{inline(rec["expected"])}</p>'
        sections.append(("example", "What to ask Hermes", example))

    reference = rec["reference"]
    for anchor, heading, items in (
        ("inputs", "What to provide", reference["inputs"]),
        ("outputs", "What to expect", reference["outputs"]),
        ("sources", "Which sources apply", reference["sources"]),
        ("answer", "What the answer should include", reference["answer"]),
        ("routing", "How routing works", reference["routing"]),
        ("boundaries", "When to choose another workflow", reference["boundaries"]),
        ("checks", "How to check the result", rec["done"]),
    ):
        if items:
            bullets = "".join(f"<li>{inline(item)}</li>" for item in items)
            sections.append((anchor, heading, f"<ul>{bullets}</ul>"))

    related = _workflow_links(rec)
    related.extend(
        f'<li><a href="{href[other]}">{html.escape(other)}</a> · {inline(by_name[other]["hook"])}</li>'
        for other, _ in rec["related_links"]
    )
    related.append(f'<li><a href="{skill_path(rec)}">See {name} in the {html.escape(lane)} guide</a></li>')
    sections.append(("related", "Related guides and skills", f'<ul>{"".join(related)}</ul>'))
    toc = "\n".join(f'        <a href="#{anchor}">{heading}</a>' for anchor, heading, _ in sections)
    body = "\n".join(
        f'        <section class="docs-section" id="{anchor}"><h2>{heading}</h2>{content}</section>'
        for anchor, heading, content in sections
    )
    return head + f"""  <body class="docs-page skills-page skill-reference">
{site_header()}
    <main class="docs-shell" id="content" tabindex="-1">
      <aside class="docs-toc docs-toc--desktop" aria-label="Page sections">
        <a href="#start">Overview</a>
{toc}
        <a href="/docs/skills/">Full skill guide</a>
      </aside>
      <article class="docs-content">
        <header class="docs-hero" id="start">
          <p class="eyebrow"><a href="{lane_path(key)}">{html.escape(lane)}</a> · Skill reference</p>
          <h1>{title}</h1>
          <p>{inline(rec["summary"] or rec["hook"])}</p>
          <p class="skill-updates"><a href="{repo}/commit/{commit}">Source updated <time datetime="{date}">{date}</time></a> · {" · ".join(sources)}</p>
        </header>
        <nav class="docs-toc docs-toc--mobile" aria-label="Page sections">
{toc}
        </nav>
{body}
      </article>
    </main>
    <footer class="footer"><span>Oh My Hermes · Skill reference</span><span><a href="/docs/skills/">Back to the skill guide</a></span></footer>
  </body>
</html>
"""


def lane_file(key: str) -> Path:
    return PAGE.parent / LANE_PAGES[key][0] / "index.html"


def update_note(recs: list[dict]) -> str:
    recent = sorted((r for r in recs if "revision" in r), key=lambda r: r["revision"][0], reverse=True)
    history = '<a href="https://github.com/rlaope/oh-my-hermes/commits/main/skills/">View skill history</a>'
    note = "This guide stays current with OMH. Every deployment rebuilds it from the skill files on main."
    if not recent:
        return f'<p class="skill-updates">{note} {history}</p>'
    date = recent[0]["revision"][0]
    links = " · ".join(
        f'<a href="{skill_path(r)}">{html.escape(r["name"])}</a>'
        for r in recent[:3] if r["revision"][0] == date
    )
    return (
        f'<p class="skill-updates">{note} {history}<br>'
        f'<strong>Latest source changes · <time datetime="{date}">{date}</time></strong> · {links}</p>'
    )


def render(recs: list[dict]) -> str:
    names = {r["name"] for r in recs}
    total = len(recs)
    description = (
        f"Search {total} {SITE_NAME} skills for Hermes Agent by task. "
        "Browse recent updates, example prompts, expected results and original skill instructions."
    )
    by_lane: dict[str, list[dict]] = {full: [] for full, _, _ in LANES}
    for rec in recs:
        by_lane[rec["lane"]].append(rec)

    chips = [f'<button type="button" class="skill-filter" data-lane-filter="all" aria-pressed="true">All <span>{total}</span></button>']
    toc = []
    groups = []
    lane_links = []
    lane_items = []
    for full, key, label in LANES:
        members = by_lane[full]
        if not members:
            continue
        chips.append(
            f'<button type="button" class="skill-filter" data-lane-filter="{key}" aria-pressed="false">'
            f"{html.escape(label)} <span>{len(members)}</span></button>"
        )
        lane_links.append(f'<a href="{LANE_PAGES[key][0]}/">{html.escape(LANE_PAGES[key][1])}</a>')
        lane_items.append((LANE_PAGES[key][1], lane_path(key)))
        toc.append(f'<a href="#lane-{key}">{html.escape(label)}</a>')
        cards = "\n".join("          " + _card(r, names, key) for r in members)
        groups.append(
            f'        <section class="docs-section skill-lane" id="lane-{key}" data-lane-group="{key}">\n'
            f'          <p class="eyebrow">{len(members)} skills</p>\n'
            f"          <h2>{html.escape(label)}</h2>\n"
            f"{cards}\n"
            "        </section>"
        )

    toc_html = "\n        ".join(toc)
    return (
        page_head(
            f"Hermes Agent skills and example prompts | {SITE_NAME}",
            "Hermes Agent skills and example prompts",
            description,
            f"{ORIGIN}/docs/skills/",
            "../../",
            [item_list("Oh My Hermes skill lanes", lane_items)],
        )
        + f"""  <body class="docs-page skills-page">
    <!-- generated: uv run python tools/render_site_skills.py --write; sources: skills/*/SKILL.md and skills/*/references/full-contract.md -->
    <a class="skip-link" href="#content">Skip to content</a>
    <header class="topbar topbar--solid" aria-label="Primary">
      <a class="brand brand--link" href="../../">OMH</a>
      <nav class="nav" aria-label="Primary navigation">
        <a href="../">Docs</a>
        <a href="../../guide/">Start Guide</a>
        <a aria-current="page" href="./">Skills</a>
        <a href="../hermes-agent-architecture/">Architecture</a>
        <a class="nav__icon" href="https://github.com/rlaope/oh-my-hermes" aria-label="Open OMH on GitHub" title="GitHub repository">
          {GITHUB_ICON}
        </a>
        <a class="nav__dl" href="/desktop/download/">Download</a>
      </nav>
    </header>

    <main class="docs-shell" id="content" tabindex="-1">
      <aside class="docs-toc docs-toc--desktop" aria-label="Skill lanes">
        <a href="#start">Overview</a>
        {toc_html}
      </aside>

      <article class="docs-content">
        <header class="docs-hero docs-hero--clean" id="start">
          <p class="eyebrow">Skill guide</p>
          <h1>Oh My Hermes skills for Hermes Agent</h1>
          <p>
            Search {total} skills by task, example request or expected result. In the OMH Native TUI
            (<code>omh</code>), describe the outcome you want or name a skill such as <code>/omh-plan</code>.
            Open a card to see when the skill fits and check its source instructions. The main workflows,
            including Agents, DAG and Persistent, have their own section on the
            <a href="../../#workflows">home page</a>.
            Explore <a href="/use-cases/#ai-workflows">AI workflows</a> or learn how Hermes
            <a href="/docs/skill-router/">selects skills</a> and uses
            <a href="/docs/model-routing/">model chains</a>.
          </p>
          {update_note(recs)}
          <a class="text-link" href="/use-cases/ai-agents/#skill-updates">Check your installed skills</a>
        </header>

        <div class="skill-tools" role="search">
          <label class="skill-search">
            <span class="sr-only">Search skills</span>
            <input id="skill-search" type="search" placeholder="Search skills, e.g. RAG, Gemini, review" autocomplete="off">
          </label>
          <p class="skill-tools__count"><span id="skill-count">{total}</span> shown</p>
          <button type="button" class="skill-filter skill-filter--ghost" id="skill-expand" aria-pressed="false">Expand all</button>
          <div class="skill-filters" aria-label="Filter by lane">
            {''.join(chips)}
          </div>
        </div>
        <nav class="skill-lane-pages" aria-label="Skill lane pages">
          <span>One page per lane</span>
          {''.join(lane_links)}
        </nav>

"""
        + "\n\n".join(groups)
        + """
      </article>
    </main>

    <footer class="footer"><span>Generated from the skill instructions and examples on main.</span><span><a href="../">Back to docs</a></span></footer>
"""
        + SCRIPT
        + """  </body>
</html>
"""
    )


def render_lane(recs: list[dict], key: str) -> str:
    names = {r["name"] for r in recs}
    # A sibling skill in this lane opens in place; one in another lane opens on its own lane page.
    href = {r["name"]: (f"#{r['name']}" if lane_key(r) == key else skill_path(r)) for r in recs}
    members = [r for r in recs if lane_key(r) == key]
    counts = {k: sum(1 for r in recs if lane_key(r) == k) for _, k, _ in LANES}
    _, name, does, guide = LANE_PAGES[key]
    count = len(members)
    url = f"{ORIGIN}{lane_path(key)}"
    description = f"{count} OMH skills for Hermes Agent that {does}."
    guide_html = ""
    if guide:
        guide_html = f' The <a href="{guide[0]}">{html.escape(guide[1])} guide</a> walks through the workflow around this lane.'
    cards = "\n".join("          " + _card(r, names, key, href) for r in members)
    others = "\n".join(
        f'            <a class="reference-link" href="{lane_path(k)}"><span>{counts[k]} skills</span>'
        f"<h3>{html.escape(LANE_PAGES[k][1])}</h3><p>Skills that {html.escape(LANE_PAGES[k][2])}.</p></a>"
        for _, k, _ in LANES
        if k != key and counts[k]
    )
    trail = [
        ("Home", f"{ORIGIN}/"),
        ("Docs", f"{ORIGIN}/docs/"),
        ("Skills", f"{ORIGIN}/docs/skills/"),
        (name, url),
    ]
    return (
        page_head(
            f"{name} skills for Hermes Agent | {SITE_NAME}",
            f"{name} skills for Hermes Agent",
            description,
            url,
            "../../../",
            [breadcrumb(trail), item_list(f"{name} skills for Hermes Agent", [(r["name"], skill_path(r)) for r in members])],
        )
        + f"""  <body class="docs-page skills-page">
    <!-- generated: uv run python tools/render_site_skills.py --write; sources: skills/*/SKILL.md and skills/*/references/full-contract.md -->
{site_header()}
    <main class="docs-shell" id="content" tabindex="-1">
      <aside class="docs-toc docs-toc--desktop" aria-label="Page sections">
        <a href="#start">Overview</a>
        <a href="#lane-{key}">Skills in this lane</a>
        <a href="#other-lanes">Other lanes</a>
        <a href="/docs/skills/">Full skill guide</a>
      </aside>

      <article class="docs-content">
        <header class="docs-hero docs-hero--clean" id="start">
          <p class="eyebrow">Skill lane</p>
          <h1>{html.escape(name)} skills for Hermes Agent</h1>
          <p>
            In Oh My Hermes (OMH), the {html.escape(name)} lane holds {count} skills for Hermes Agent that {html.escape(does)}.
            Ask Hermes in your own words or name a skill. Open a card for its instructions and
            examples. Each example describes the expected behavior of the skill.{guide_html}
          </p>
          {update_note(members)}
        </header>

        <section class="docs-section skill-lane" id="lane-{key}" data-lane-group="{key}">
          <p class="eyebrow">{count} skills</p>
          <h2>Skills in the {html.escape(name)} lane</h2>
{cards}
        </section>

        <section class="docs-section" id="other-lanes">
          <h2>Other skill lanes</h2>
          <div class="reference-grid">
{others}
            <a class="reference-link" href="/docs/skills/"><span>{len(recs)} skills</span><h3>Full skill guide</h3><p>Every lane on one page, with search and lane filters.</p></a>
          </div>
        </section>
      </article>
    </main>

    <footer class="footer"><span>Generated from the skill instructions and examples on main.</span><span><a href="/docs/skills/">Back to the skill guide</a></span></footer>
"""
        + LANE_SCRIPT
        + """  </body>
</html>
"""
    )


def pages(recs: list[dict] | None = None) -> dict[Path, str]:
    """Every page this renderer owns: the skill guide plus one page per lane."""
    recs = records() if recs is None else recs
    out = {PAGE: render(recs)}
    for _, key, _ in LANES:
        out[lane_file(key)] = render_lane(recs, key)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    recs = records()
    expected = pages(recs)
    if args.write:
        for path, text in expected.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            print(f"wrote {path.relative_to(ROOT)}")
        print(f"{len(recs)} skills, {len(expected)} pages")
        return
    stale = [p for p, text in expected.items() if not p.is_file() or p.read_text(encoding="utf-8") != text]
    for path in stale:
        print(f"stale: {path.relative_to(ROOT)}; run tools/render_site_skills.py --write")
    if stale:
        raise SystemExit(1)
    print("ok")


if __name__ == "__main__":
    main()
