"""Baseline reproduction script for OMH 4c6fa1ff Kanban UX, 500-row cap, and focus loss."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

OMH_ROOT = Path("/Users/danrio/Projects/omh-tui-full-kanban")


def reproduce_fast_row_ux() -> dict[str, Any]:
    """Reproduce Down/Ctrl+N -> a fast row UX vs Enter on KanbanView(activity=True)."""
    from omh.tui.kanban_actions import KanbanClient, Ticket, TicketRef  # type: ignore
    from omh.tui.kanban_view import KanbanView  # type: ignore
    from omh.tui.keys import Key  # type: ignore

    with tempfile.TemporaryDirectory(prefix="omh-kanban-ux-") as tmp:
        client = KanbanClient({"HERMES_HOME": tmp})
        tickets = [
            Ticket(
                ref=TicketRef("default", "t_1234abcd"),
                title="Confirm rollout date",
                status="review",
                assignee="reviewer",
            ),
            Ticket(
                ref=TicketRef("default", "t_2345abcd"),
                title="Answer clarify",
                status="blocked",
                assignee="builder",
                block_kind="needs_input",
                detail="Which date?",
            ),
        ]
        view = KanbanView(client, lambda: None, tickets, activity=True)
        # Enter on list opens read-only details
        assert view.handle_key(Key("enter"), 12) is True
        enter_page = view.page
        assert view.handle_key(Key("escape"), 12) is True
        assert view.page == "list"

        # 'a' on focused row opens actions directly without Enter
        assert view.handle_key(Key("a"), 12) is True
        a_page = view.page
        return {
            "enter_opens_page": enter_page,
            "a_opens_page": a_page,
            "selected_ticket": view.target().ref.id if view.target() else None,
        }


def reproduce_query_cap(fixture_home: Path) -> dict[str, Any]:
    """Reproduce 500-row cap and archived exclusion on read_kanban_board()."""
    from omh.plugin_bundle.omh.kanban_board_reader import (  # type: ignore
        BOARD_TASK_LIMIT,
        read_kanban_board,
        read_kanban_lanes,
    )

    board_payload = read_kanban_board(fixture_home, board="default")
    lanes_payload = read_kanban_lanes(fixture_home, board="default")
    returned_ids = {row["id"] for row in board_payload["tasks"]}
    return {
        "board_task_limit": BOARD_TASK_LIMIT,
        "whole_board_returned_count": len(board_payload["tasks"]),
        "selection_capped": board_payload.get("selection_capped"),
        "oldest_archived_t00001_found": "t-00001" in returned_ids,
        "oldest_open_t00002_found": "t-00002" in returned_ids,
        "lanes_selection_capped": lanes_payload.get("selection_capped"),
        "lanes_row_count": len(lanes_payload.get("rows", [])),
    }


def main() -> int:
    from .build_fixture import build_kanban_full_fixture

    with tempfile.TemporaryDirectory(prefix="omh-kanban-repro-") as tmp:
        fixture_home = Path(tmp)
        build_kanban_full_fixture(fixture_home, total_default_tasks=10050, archived_count=750)
        result = {
            "fast_row_ux": reproduce_fast_row_ux(),
            "query_cap_on_10k_fixture": reproduce_query_cap(fixture_home),
        }
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
