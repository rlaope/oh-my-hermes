"""Build the same fanout graph for the projection and its HUD consumer."""

from __future__ import annotations

from omh.coding.fanout import build_fanout_contract


def graph_contract(*, edges: bool = True, unit_count: int = 3) -> dict[str, object]:
    units: list[dict[str, object]] = []
    for index in range(unit_count):
        unit_id = ("api", "ui", "integrate")[index] if unit_count == 3 else f"unit-{index}"
        depends_on: list[str] = []
        if edges and index == unit_count - 1:
            depends_on = [str(unit["unit_id"]) for unit in units]
        units.append(
            {
                "unit_id": unit_id,
                "file_scope": [f"src/{unit_id}/"],
                "depends_on": depends_on,
            }
        )
    spawn_plan = (
        {
            "why_parallel": "independent producer units can run concurrently",
            "why_not_single_unit": "one owner would serialize unrelated scopes",
            "independence": "every producer owns a disjoint directory",
            "expected_evidence_shape": "per-unit result plus integration verification",
        }
        if unit_count > 4
        else None
    )
    return build_fanout_contract(
        "API and UI then integrate",
        units,
        spawn_plan=spawn_plan,
    )
