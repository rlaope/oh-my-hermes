"""Render the use-case hub at site/use-cases/ and one page per use case.

Each page links a kind of work (coding, company ops, research, design) to the
OMH skills and docs that take it on. The skill list is selected from
`skills/*/SKILL.md` by workflow lane and frontmatter category, and the example
requests are the Good example prompts those skills ship, so a renamed or moved
skill changes the page on the next render instead of leaving a stale name.

    uv run python tools/render_site_use_cases.py --write
    uv run python tools/render_site_use_cases.py --check
"""
from __future__ import annotations

import argparse
import html
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "site" / "use-cases"


def _skills_renderer():
    spec = importlib.util.spec_from_file_location("render_site_skills", ROOT / "tools" / "render_site_skills.py")
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


SK = _skills_renderer()
ORIGIN = SK.ORIGIN

# slug: page name, title, definition sentence, lane key, categories (None = whole lane),
# skills whose shipped example requests are shown, related guides (path, label, note).
USE_CASES = {
    "coding": {
        "name": "Coding",
        "title": f"Hermes Agent for coding with OMH skills | {SK.SITE_NAME}",
        "definition": (
            "Using Hermes Agent for coding with Oh My Hermes (OMH) means Hermes plans the change, prepares a "
            "reviewable handoff for the coding owner you choose (Codex, Claude Code, another executor, or "
            "Hermes itself), and asks for test, review, and CI evidence before it calls the work done."
        ),
        "lane": "code",
        "categories": None,
        "examples": ("omh-plan", "omh-code-review", "omh-app-debugging"),
        "guides": (
            ("/docs/executor-handoff/", "Executor handoff", "How Hermes prepares coding work for a chosen owner."),
            ("/docs/intent-to-plan/", "Intent to plan", "Clarify and plan before any code is written."),
            ("/docs/dag-ulw/", "DAG", "Run a large job as a graph of parallel subagents."),
            ("/docs/loop/", "Persistent", "Carry one goal through changes of strategy and a fresh verification."),
        ),
    },
    "company-ops": {
        "name": "Company ops",
        "title": f"Hermes Agent for company operations with OMH | {SK.SITE_NAME}",
        "definition": (
            "Using Hermes Agent for company operations with Oh My Hermes (OMH) means Hermes turns team work "
            "such as status reviews, meeting agendas, decisions, support replies, hiring processes, and "
            "operating history into written briefs that name their sources and open questions, without "
            "defaulting to coding."
        ),
        "lane": "research",
        "categories": ("operations", "strategy", "meeting", "triage", "reliability", "review"),
        "examples": ("omh-ops-review", "omh-meeting-brief", "omh-people-ops"),
        "guides": (
            ("/docs/product-ops/", "Company and product ops", "Customer signals, meetings, strategy, and operating reviews."),
            ("/docs/loop/", "Persistent", "Follow a long-running goal across attempts and check what finished."),
        ),
    },
    "research": {
        "name": "Research",
        "title": f"Hermes Agent for research with OMH skills | {SK.SITE_NAME}",
        "definition": (
            "Using Hermes Agent for research with Oh My Hermes (OMH) means Hermes gathers and reads sources "
            "such as web pages, papers, datasets, and long documents, and returns a brief that keeps each "
            "claim tied to its source and says what is still uncertain."
        ),
        "lane": "research",
        "categories": ("research", "analysis"),
        "examples": ("omh-research-brief", "omh-source-finder", "omh-long-document-reading"),
        "guides": (
            ("/docs/product-ops/", "Company and product ops", "Where research briefs feed decisions and reviews."),
            ("/docs/intent-to-plan/", "Intent to plan", "Turn what the research found into a plan."),
        ),
    },
    "design": {
        "name": "Design",
        "title": f"Hermes Agent for design work with OMH skills | {SK.SITE_NAME}",
        "definition": (
            "Using Hermes Agent for design with Oh My Hermes (OMH) means Hermes prepares a design direction "
            "and the specialist lanes it needs (frontend, accessibility, visual QA, materials), hands the "
            "build to an owner, and treats a design as passed only after rendered evidence such as screenshots."
        ),
        "lane": "materials",
        "categories": None,
        "examples": ("omh-frontend", "omh-visual-qa", "omh-image-cards"),
        "guides": (
            ("/docs/design-orchestration/", "Design orchestration", "Hand Hermes a whole design job with owners and proof kept visible."),
            ("/docs/image-gen/", "Image generation", "Source-aware prompt cards and image evidence."),
        ),
    },
}


def example_prompt(name: str) -> str:
    """The Good example prompt a skill ships, from SKILL.md or references/full-contract.md."""
    for path in (ROOT / "skills" / name / "SKILL.md", ROOT / "skills" / name / "references" / "full-contract.md"):
        if path.is_file():
            prompt, _ = SK._example(SK._sections(path.read_text(encoding="utf-8")).get("Examples", ""))
            if prompt:
                return prompt
    raise SystemExit(f"{name}: no Good example prompt in SKILL.md or references/full-contract.md")


def members(recs: list[dict], case: dict) -> list[dict]:
    return [
        r
        for r in recs
        if SK.lane_key(r) == case["lane"] and (case["categories"] is None or r["category"] in case["categories"])
    ]


def _skill_href(rec: dict) -> str:
    return f"{SK.lane_path(SK.lane_key(rec))}#{rec['name']}"


def _shell(title: str, social: str, description: str, url: str, up: str, trail: list[tuple[str, str]], toc: str, body: str) -> str:
    return (
        SK.page_head(title, social, description, url, up, [SK.breadcrumb(trail)])
        + '  <body class="docs-page use-case-page">\n'
        + "    <!-- generated: uv run python tools/render_site_use_cases.py --write; source: skills/*/SKILL.md -->\n"
        + SK.site_header()
        + f"""
    <main class="docs-shell" id="content" tabindex="-1">
      <aside class="docs-toc docs-toc--desktop" aria-label="Page sections">
{toc}
      </aside>

      <article class="docs-content">
{body}
      </article>
    </main>

    <footer class="footer"><span>Skill lists and example requests are generated from each skill's SKILL.md on main.</span><span><a href="/use-cases/">All use cases</a></span></footer>
  </body>
</html>
"""
    )


def render_case(recs: list[dict], slug: str) -> str:
    case = USE_CASES[slug]
    url = f"{ORIGIN}/use-cases/{slug}/"
    chosen = members(recs, case)
    by_name = {r["name"]: r for r in recs}
    lane_name = SK.LANE_PAGES[case["lane"]][1]
    examples = "\n".join(
        f'            <li><p class="use-case-example__prompt">{html.escape(example_prompt(n))}</p>'
        f'<p class="use-case-example__skill">Handled by <a href="{_skill_href(by_name[n])}"><code>{n}</code></a></p></li>'
        for n in case["examples"]
    )
    skills = "\n".join(
        f'            <li><a href="{_skill_href(r)}"><code>{html.escape(r["name"])}</code></a>'
        f"<span>{html.escape(r['hook'])}</span></li>"
        for r in chosen
    )
    guides = "\n".join(
        f'            <a class="reference-link" href="{path}"><span>Guide</span><h3>{html.escape(label)}</h3><p>{html.escape(note)}</p></a>'
        for path, label, note in case["guides"]
    )
    guides += (
        f'\n            <a class="reference-link" href="{SK.lane_path(case["lane"])}"><span>Skill lane</span>'
        f"<h3>{html.escape(lane_name)}</h3><p>Every skill in this lane, with full cards.</p></a>"
    )
    others = "\n".join(
        f'            <a class="reference-link" href="/use-cases/{s}/"><span>Use case</span><h3>{html.escape(c["name"])}</h3>'
        f'<p>{html.escape(c["definition"].split(" means ", 1)[1][:1].upper() + c["definition"].split(" means ", 1)[1][1:])}</p></a>'
        for s, c in USE_CASES.items()
        if s != slug
    )
    description = f"{case['definition'].split(' means ', 1)[0]}: the {len(chosen)} OMH skills, example requests, and docs for this work."
    description = description.replace("Using Hermes Agent", "Hermes Agent", 1).replace("Oh My Hermes", SK.SITE_NAME)
    trail = [("Home", f"{ORIGIN}/"), ("Use cases", f"{ORIGIN}/use-cases/"), (case["name"], url)]
    toc = "\n".join(
        f'        <a href="{h}">{t}</a>'
        for h, t in (("#start", "Overview"), ("#examples", "Example requests"), ("#skills", "Skills"), ("#guides", "Guides"), ("#other", "Other use cases"))
    )
    h1 = case["title"].split(" | ")[0]
    body = f"""        <header class="docs-hero docs-hero--clean" id="start">
          <p class="eyebrow">Use case</p>
          <h1>{html.escape(h1)}</h1>
          <p>
            {html.escape(case["definition"])} You ask in your own words; Hermes loads the matching skill.
          </p>
        </header>

        <section class="docs-section" id="examples">
          <h2>Example requests</h2>
          <p>Each request is the example its skill ships in its SKILL.md.</p>
          <ul class="use-case-examples">
{examples}
          </ul>
        </section>

        <section class="docs-section" id="skills">
          <h2>OMH skills for {html.escape(case["name"].lower())} work ({len(chosen)})</h2>
          <p>Selected from the <a href="{SK.lane_path(case["lane"])}">{html.escape(lane_name)}</a> lane. Each link opens the skill's card.</p>
          <ul class="use-case-skills">
{skills}
          </ul>
        </section>

        <section class="docs-section" id="guides">
          <h2>Guides for this work</h2>
          <div class="reference-grid">
{guides}
          </div>
        </section>

        <section class="docs-section" id="other">
          <h2>Other use cases</h2>
          <div class="reference-grid">
{others}
          </div>
        </section>"""
    return _shell(case["title"], h1, description, url, "../../", trail, toc, body)


def render_hub(recs: list[dict]) -> str:
    url = f"{ORIGIN}/use-cases/"
    cards = "\n".join(
        f'            <a class="reference-link" href="/use-cases/{s}/"><span>{len(members(recs, c))} skills</span>'
        f'<h3>{html.escape(c["name"])}</h3><p>{html.escape(c["definition"])}</p></a>'
        for s, c in USE_CASES.items()
    )
    lanes = "\n".join(
        f'            <li><a href="{SK.lane_path(k)}">{html.escape(SK.LANE_PAGES[k][1])}</a></li>' for _, k, _ in SK.LANES
    )
    body = f"""        <header class="docs-hero docs-hero--clean" id="start">
          <p class="eyebrow">Use cases</p>
          <h1>Hermes Agent use cases with OMH</h1>
          <p>
            Oh My Hermes (OMH) use cases map four kinds of work you can hand to Hermes Agent (coding,
            company operations, research, and design) to the OMH skills and guides that take each one
            on. Each page lists those skills, shows example requests taken from the skills themselves,
            and links the guides that explain the workflow.
          </p>
        </header>

        <section class="docs-section" id="cases">
          <h2>Use cases</h2>
          <div class="reference-grid use-case-grid">
{cards}
          </div>
        </section>

        <section class="docs-section" id="lanes">
          <h2>Skills by lane</h2>
          <p>Every OMH skill outside the ULW engine sits in one of six lanes; the <a href="/docs/skills/">skill guide</a> lists all of them.</p>
          <ul class="use-case-lanes">
{lanes}
          </ul>
        </section>"""
    toc = '        <a href="#start">Overview</a>\n        <a href="#cases">Use cases</a>\n        <a href="#lanes">Skills by lane</a>'
    return _shell(
        "Hermes Agent use cases: coding, ops, research, design | OMH",
        "Hermes Agent use cases with OMH",
        "OMH use cases for Hermes Agent: coding, company operations, research, and design, each linked to the skills, example requests, and guides that take it on.",
        url,
        "../",
        [("Home", f"{ORIGIN}/"), ("Use cases", url)],
        toc,
        body,
    )


def pages(recs: list[dict] | None = None) -> dict[Path, str]:
    loaded: list[dict] = SK.records() if recs is None else recs
    out = {OUT / "index.html": render_hub(loaded)}
    for slug in USE_CASES:
        out[OUT / slug / "index.html"] = render_case(loaded, slug)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    expected = pages()
    if args.write:
        for path, text in expected.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            print(f"wrote {path.relative_to(ROOT)}")
        return
    stale = [p for p, text in expected.items() if not p.is_file() or p.read_text(encoding="utf-8") != text]
    for path in stale:
        print(f"stale: {path.relative_to(ROOT)}; run tools/render_site_use_cases.py --write")
    if stale:
        raise SystemExit(1)
    print("ok")


if __name__ == "__main__":
    main()
