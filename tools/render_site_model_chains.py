"""Render the shipped model chains in site/docs/model-routing/index.html.

Reuse the public chain-table projection for surface labels and purposes, and
read ordered aliases and per-entry effort directly from its source catalog.
Pages refreshes this region on every deploy; --check is a local freshness check,
not a CI byte gate on model-onboarding changes.

    uv run python tools/render_site_model_chains.py --write
    uv run python tools/render_site_model_chains.py --check
"""
from __future__ import annotations

import argparse
from collections.abc import Mapping
import html
from pathlib import Path
import re

from omh.catalogs.model_chain_table import MODEL_DISPLAY_LABELS, chain_table_rows
from omh.coding.model_recommendations import SHIPPED_MODEL_RECOMMENDATIONS

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "site" / "docs" / "model-routing" / "index.html"
BEGIN = "<!-- omh:site-model-chains:begin (generated: uv run python tools/render_site_model_chains.py --write; source: src/catalogs/model_chain_table.py) -->"
END = "<!-- omh:site-model-chains:end -->"
_SECTIONS = {
    "role": "role_suggestions",
    "domain": "domain_affinities",
    "last_resort": "last_resort",
}


def _inline_code(text: str) -> str:
    """Render only the projection's backtick spans, escaping all source text."""
    return "".join(
        f"<code>{html.escape(part[1:-1])}</code>"
        if part.startswith("`") and part.endswith("`")
        else html.escape(part)
        for part in re.split(r"(`[^`]+`)", text)
    )


def render_region(
    catalog: Mapping[str, object] = SHIPPED_MODEL_RECOMMENDATIONS,
) -> str:
    lines = [
        BEGIN,
        '<div class="model-chain-table-scroll" role="region" aria-label="Shipped model chains" tabindex="0">',
        '  <table class="model-chain-table">',
        "    <caption>Shipped editable model order and per-model reasoning effort</caption>",
        '    <thead><tr><th scope="col">Surface / category</th><th scope="col">What it is for</th><th scope="col">Ordered chain and effort</th></tr></thead>',
        "    <tbody>",
    ]
    for row in chain_table_rows(catalog):
        prefix, _, key = row.row_id.partition(".")
        section = _SECTIONS.get(prefix, "categories")
        key = key if prefix in _SECTIONS else row.row_id
        section_chains = catalog.get(section, {})
        entries = section_chains.get(key, []) if isinstance(section_chains, Mapping) else []
        lines.extend([
            f'      <tr data-chain-surface="{html.escape(row.row_id)}">',
            f'        <th scope="row">{_inline_code(row.surface)}</th>',
            f"        <td>{html.escape(row.purpose)}</td>",
        ])
        if entries:
            lines.append('        <td><ol class="model-chain-order">')
            for entry in entries:
                alias = str(entry["model_alias"])
                effort = str(entry.get("reasoning_effort", ""))
                label = html.escape(MODEL_DISPLAY_LABELS[alias])
                effort_tag = f' <code class="model-chain-effort">{html.escape(effort)}</code>' if effort else ""
                lines.append(
                    f'          <li data-model-alias="{html.escape(alias)}" data-reasoning-effort="{html.escape(effort)}">'
                    f'<span class="model-chain-label">{label}</span>{effort_tag}</li>'
                )
            lines.append("        </ol></td>")
        else:
            lines.append("        <td>(none shipped)</td>")
        lines.append("      </tr>")
    lines.extend([
        "    </tbody>",
        "  </table>",
        "</div>",
        '<p class="model-chain-note">Numbers show editable candidate order, not a quality ranking. Effort is shown only where the catalog declares it; an unlabelled entry inherits the owner\'s setting. These are editorial recommendations, not measured capability or runtime retries.</p>',
        END,
    ])
    return "\n".join(lines)


def apply(text: str) -> str:
    if text.count(BEGIN) != 1 or text.count(END) != 1:
        raise ValueError(f"{PAGE}: expected exactly one pair of site-model-chains region markers")
    start = text.index(BEGIN)
    stop = text.index(END)
    if stop < start:
        raise ValueError(f"{PAGE}: site-model-chains end marker precedes begin marker")
    return text[:start] + render_region() + text[stop + len(END):]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    current = PAGE.read_text(encoding="utf-8")
    rendered = apply(current)
    if args.write:
        if rendered != current:
            PAGE.write_text(rendered, encoding="utf-8")
        return 0
    if rendered != current:
        print(f"{PAGE} is stale: run uv run python tools/render_site_model_chains.py --write")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
