"""omh_ui: a read-only A2UI Basic Catalog v1.0 panel, drawn by the OMH TUI from the call's own arguments.

The chart range is local to OMH. Asking the person stays with `clarify`: no action or data binding here,
so the panel carries no authority. `surface_tree` is the one validator: the handler answers the model with
its reason (so a bad tree is corrected on the next call) and the TUI draws only what it accepts.
Requires `display.tool_progress` != `"off"` in Hermes, since plugin tools are outside `_TOOL_LIFECYCLE_UI_TOOLS`.
"""
from __future__ import annotations

import json
from typing import Any

KINDS = ("Card", "Column", "Divider", "List", "Row", "Text")
MAX_COMPONENTS = 64
MAX_DEPTH = 8
MAX_TEXT = 4000
MAX_CHART_POINTS = 30
MAX_CHART_LABEL = 80
MAX_CHART_VALUE = 10**12

OMH_UI_SCHEMA = {
    "name": "omh_ui",
    "description": (
        "Show a read-only panel in the OMH terminal built from A2UI Basic Catalog v1.0 components: "
        "Card, Column, Divider, List, Row, Text. OMH extension: a root Chart with title and 1-30 points "
        "[{label: string, value: nonnegative number}], oldest first. Filter ranges locally. Ask with clarify."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "components": {
                "type": "array",
                "description": (
                    "Flat records {id, component, ...}, drawn from id \"root\": Text{text: Markdown}, "
                    "Row/Column/List{children: [ids]}, Card{child: id}, Divider."
                ),
                "items": {"type": "object"},
            },
        },
        "required": ["components"],
    },
}


def children(record: dict[str, Any]) -> list[str]:
    """The ids a record draws inside it, in order. Raises ValueError when they are malformed."""
    kind = record["component"]
    if kind == "Card":
        kids: object = [record.get("child")]
    elif kind in ("Row", "Column", "List"):
        kids = record.get("children")
    else:
        return []
    if not isinstance(kids, list) or not all(isinstance(kid, str) for kid in kids):
        raise ValueError(f"{record['id']}: {'child' if kind == 'Card' else 'children'} must name ids")
    return [str(kid) for kid in kids]


def _chart_problem(record: dict[str, Any]) -> str:
    title, points = record.get("title"), record.get("points")
    if not isinstance(title, str) or not title.strip() or len(title) > MAX_CHART_LABEL:
        return f"title must have 1-{MAX_CHART_LABEL} characters"
    if not isinstance(points, list) or not 0 < len(points) <= MAX_CHART_POINTS:
        return f"points must be a list of 1-{MAX_CHART_POINTS} records"
    for index, point in enumerate(points):
        if not isinstance(point, dict) or point.keys() != {"label", "value"}:
            return f"points/{index}: expected label and value"
        label, value = point["label"], point["value"]
        if not isinstance(label, str) or not label.strip() or len(label) > MAX_CHART_LABEL:
            return f"points/{index}/label: expected 1-{MAX_CHART_LABEL} characters"
        if type(value) not in (int, float) or not 0 <= value <= MAX_CHART_VALUE:
            return f"points/{index}/value: expected a finite number from 0 to {MAX_CHART_VALUE}"
    return ""


def surface_tree(components: object) -> dict[str, dict[str, Any]] | str:
    """The records by id when they form one tree from "root" in the supported subset, else why not."""
    if not isinstance(components, list) or not 0 < len(components) <= MAX_COMPONENTS:
        return f"components must be a list of 1-{MAX_COMPONENTS} records"
    tree: dict[str, dict[str, Any]] = {}
    for index, record in enumerate(components):
        if not isinstance(record, dict) or not isinstance(record.get("id"), str) or record["id"] in tree:
            return f"/components/{index}: needs a unique string id"
        if record.get("component") == "Chart":
            if len(components) != 1 or record["id"] != "root":
                return "Chart must be the sole root component"
            if problem := _chart_problem(record):
                return f"/components/{index}/{problem}"
        elif record.get("component") not in KINDS:
            return f"/components/{index}/component: use one of {', '.join(KINDS)} or a standalone Chart"
        text = record.get("text")
        if record["component"] == "Text" and (not isinstance(text, str) or len(text) > MAX_TEXT):
            return f"/components/{index}/text: a string of at most {MAX_TEXT} characters"
        tree[record["id"]] = record
    seen: set[str] = set()
    stack = [("root", 0)]
    try:
        while stack:
            key, depth = stack.pop()
            if key not in tree:
                return f"{key}: no record has this id"
            if key in seen:
                return f"{key}: drawn twice (a cycle or a shared child)"
            if depth > MAX_DEPTH:
                return f"{key}: nested deeper than {MAX_DEPTH}"
            seen.add(key)
            stack.extend((kid, depth + 1) for kid in children(tree[key]))
    except ValueError as error:
        return str(error)
    if len(seen) != len(tree):
        return "every record must be reachable from root"
    return tree


def omh_ui_handler(args: dict, **kwargs) -> str:
    tree = surface_tree(args.get("components") if isinstance(args, dict) else None)
    return json.dumps({"error": tree} if isinstance(tree, str) else {"shown": True})
