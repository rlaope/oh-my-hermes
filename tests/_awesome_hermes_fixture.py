"""Construct a catalog item without changing the shipped catalog."""

from __future__ import annotations

from omh.catalogs.awesome_hermes_agent import AwesomeHermesItem


def synthetic_item(
    *,
    item_id: str,
    summary: str,
    section: str = "Candidate Shelf",
    subsection: str = "Unmapped Shelf",
) -> AwesomeHermesItem:
    return AwesomeHermesItem(
        id=item_id,
        name=item_id.replace("-", " ").title(),
        url=f"https://example.invalid/{item_id}",
        author="Synthetic",
        author_url="https://example.invalid",
        maturity="experimental",
        section=section,
        subsection=subsection,
        summary=summary,
        readme_line=999,
    )
