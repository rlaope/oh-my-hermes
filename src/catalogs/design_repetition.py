"""Compare caller-labeled design choices across independent brief families."""

from __future__ import annotations

import re


_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")


def prepare_design_repetition(
    axis: str, samples: tuple[tuple[str, str], ...], *,
    locked: tuple[tuple[str, str], ...] = (), missing: tuple[str, ...] = (),
) -> dict[str, object]:
    """Count each discretionary choice once per family, preserving alternatives."""
    if not 1 <= len(samples) + len(locked) + len(missing) <= 1000:
        raise ValueError("Supply 1 to 1000 entries via --sample, --locked or --missing.")
    pairs = (*samples, *locked)
    if not all(_ID.fullmatch(label) for label in (axis, *missing)) or any(
        not _ID.fullmatch(family) or not _ID.fullmatch(choice) for family, choice in pairs
    ):
        raise ValueError("Use 1 to 64 lowercase ASCII letters or digits. After the first character, _ and - are allowed.")
    if set(samples).intersection(locked):
        raise ValueError("A family and choice cannot be both --sample and --locked.")
    gaps = set(missing)
    if any(family in gaps for family, _ in pairs):
        raise ValueError("Reserve --missing for families without any labeled choice.")

    by_choice: dict[str, set[str]] = {}
    for family, choice in samples:
        by_choice.setdefault(choice, set()).add(family)
    families = {family for family, _ in samples}
    choices = [
        {"choice": choice, "family_count": len(group), "families": sorted(group)}
        for choice, group in sorted(by_choice.items()) if len(group) > 1
    ]
    if len(families) < 2:
        finding = "insufficient_families"
    else:
        finding = "repeated_choices" if choices else "no_shared_choice"
    return {
        "schema_version": "design_repetition/v1",
        "status": "prepared_not_observed",
        "axis": axis,
        "finding": finding,
        "eligible_family_count": len(families),
        "distinct_choice_count": len(by_choice),
        "repeated_choices": choices,
        "locked_pairs_excluded": len(set(locked)),
        "missing_families": sorted(gaps),
        "method": "Count each freely chosen label once per family. A family can use multiple choices.",
        "evidence_boundary": (
            "Only the supplied labels were compared. Check whether the tasks justify reuse. "
            "No artifacts were inspected and no quality or overfitting verdict follows."
        ),
    }
