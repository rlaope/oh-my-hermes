"""Render the use-case hub at site/use-cases/ and one page per use case.

AI guides pair editorial scenarios from site_ai_workflows.py with public
skill cards across lanes. Other cases select by lane and category and use
the example requests from the skills themselves.

    uv run python tools/render_site_use_cases.py --write
    uv run python tools/render_site_use_cases.py --check
"""
from __future__ import annotations

import argparse
import html
from pathlib import Path

if __name__ == "__main__" and not __package__:
    import render_site_skills as SK
    from site_ai_workflows import WORKFLOWS, Workflow
else:
    from tools import render_site_skills as SK
    from tools.site_ai_workflows import WORKFLOWS, Workflow

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "site" / "use-cases"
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


def example_prompt(record: dict) -> str:
    if not record["prompt"]:
        raise ValueError(f"{record['name']}: missing example in the public skill record")
    return record["prompt"]


def members(recs: list[dict], case: dict) -> list[dict]:
    return [
        r
        for r in recs
        if SK.lane_key(r) == case["lane"] and (case["categories"] is None or r["category"] in case["categories"])
    ]


def _shell(title: str, social: str, description: str, url: str, up: str, trail: list[tuple[str, str]],
           toc: str, body: str, *, listing: dict | None = None) -> str:
    metadata = [SK.breadcrumb(trail)]
    if listing:
        metadata.append(listing)
    return (
        SK.page_head(title, social, description, url, up, metadata)
        + '  <body class="docs-page use-case-page">\n'
        + "    <!-- generated: uv run python tools/render_site_use_cases.py --write -->\n"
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

    <footer class="footer"><span><a href="/docs/skills/">Skill instructions and examples</a></span><span><a href="/use-cases/">All use cases</a></span></footer>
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
        f'            <li><p class="use-case-example__prompt">{html.escape(example_prompt(by_name[n]))}</p>'
        f'<p class="use-case-example__skill">Handled by <a href="{SK.skill_path(by_name[n])}"><code>{n}</code></a></p></li>'
        for n in case["examples"]
    )
    skills = "\n".join(
        f'            <li><a href="{SK.skill_path(r)}"><code>{html.escape(r["name"])}</code></a>'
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
          <p>Each request comes from the linked skill’s instructions or reference material.</p>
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
{workflow_cards()}
          </div>
        </section>"""
    return _shell(case["title"], h1, description, url, "../../", trail, toc, body)


def workflow_cards(exclude: str = "") -> str:
    return "\n".join(
        f'            <a class="reference-link" href="/use-cases/{w.slug}/"><span>AI workflow</span>'
        f'<h3>{html.escape(w.title)}</h3><p>{html.escape(w.description)}</p></a>'
        for w in WORKFLOWS if w.slug != exclude
    )


def render_workflow(recs: list[dict], workflow: Workflow) -> str:
    path = f"/use-cases/{workflow.slug}/"
    url = ORIGIN + path
    by_name = {r["name"]: r for r in recs}
    toc = "\n".join(f'        <a href="#{q.anchor}">{html.escape(q.label)}</a>' for q in workflow.questions)
    sections = []
    for q in workflow.questions:
        links = []
        for name in q.skills:
            if name not in by_name:
                raise ValueError(f"{path}#{q.anchor}: unknown public skill {name}")
            links.append(f'<a href="{SK.skill_path(by_name[name])}"><code>{html.escape(name)}</code></a>')
        guide, label = q.guide
        sections.append(f"""        <section class="docs-section ai-question" id="{q.anchor}">
          <h2>{html.escape(q.title)}</h2>
          <p>{SK._inline(q.answer, set())}</p>
          <blockquote class="ai-prompt"><strong>Ask Hermes</strong>
            <p>{html.escape(q.prompt)}</p>
          </blockquote>
          <p class="ai-skills">Related skills · {" · ".join(links)}</p>
          <a class="text-link" href="{guide}">{html.escape(label)}</a>
        </section>""")
    questions = "\n\n".join(sections)
    body = f"""        <header class="docs-hero docs-hero--clean" id="start">
          <p class="eyebrow"><a href="/use-cases/#ai-workflows">AI workflows</a></p>
          <h1>{html.escape(workflow.title)}</h1>
          <p>{SK._inline(workflow.introduction, set())}</p>
        </header>
        <nav class="docs-toc docs-toc--mobile" aria-label="Page sections">
{toc}
        </nav>

{questions}

        <section class="docs-section" id="related">
          <h2>Related AI workflows</h2>
          <div class="reference-grid">
{workflow_cards(workflow.slug)}
          </div>
        </section>"""
    trail = [("Home", f"{ORIGIN}/"), ("Use cases", f"{ORIGIN}/use-cases/"), (workflow.title, url)]
    listing = SK.item_list(workflow.title, [(q.title, f"{path}#{q.anchor}") for q in workflow.questions])
    return _shell(f"{workflow.title} | {SK.SITE_NAME}", workflow.title, workflow.description,
                  url, "../../", trail, toc, body, listing=listing)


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
            Start with a task you want to give Hermes Agent. Each guide pairs example requests with
            the Oh My Hermes (OMH) skills that help you plan the work and check the result.
          </p>
        </header>

        <section class="docs-section" id="ai-workflows">
          <h2>AI workflows</h2>
          <div class="reference-grid">
{workflow_cards()}
          </div>
        </section>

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
    toc = '        <a href="#start">Overview</a>\n        <a href="#ai-workflows">AI workflows</a>\n        <a href="#cases">Use cases</a>\n        <a href="#lanes">Skills by lane</a>'
    return _shell(
        "Hermes Agent use cases and AI workflows | Oh-My-Hermes",
        "Hermes Agent use cases with OMH",
        "Explore multi-agent coding, RAG apps, local LLMs, company operations, research and design with Hermes Agent. Find OMH skills, example requests and verification steps.",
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
    for workflow in WORKFLOWS:
        out[OUT / workflow.slug / "index.html"] = render_workflow(loaded, workflow)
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
