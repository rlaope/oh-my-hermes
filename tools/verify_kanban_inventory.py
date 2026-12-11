"""Validator for the full-Hermes Kanban 10k+archive fixture and capability matrix."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any

OMH_ROOT = Path(__file__).resolve().parent.parent
if str(OMH_ROOT) not in sys.path:
    sys.path.insert(0, str(OMH_ROOT))

from tests.fixtures.kanban_full.barrier_harness import run_two_client_barrier_race  # noqa: E402
from tests.fixtures.kanban_full.build_fixture import (  # noqa: E402
    DEFAULT_HERMES_REPO,
    build_kanban_full_fixture,
    disposable_hermes_env,
)
from tests.fixtures.kanban_full.reproduce_baseline import reproduce_fast_row_ux, reproduce_query_cap  # noqa: E402

MATRIX_PATH = OMH_ROOT / "tests/fixtures/kanban_full/capability_matrix.json"


def verify_capability_matrix(matrix_path: Path = MATRIX_PATH) -> dict[str, Any]:
    data = json.loads(matrix_path.read_text(encoding="utf-8"))
    assert data["schema_version"] == "kanban_capability_matrix/v1"
    entries = data["entries"]
    required_keys = {
        "id",
        "surface",
        "command_or_endpoint",
        "intent",
        "authority_owner",
        "eligibility",
        "guard_and_atomicity",
        "side_effects",
        "receipt",
        "disposition",
    }
    valid_dispositions = {
        "interactive",
        "supported_native_handoff",
        "blocked_missing_guard",
        "unsupported_cli",
        "system_owned",
    }
    ids: set[str] = set()
    for entry in entries:
        missing = required_keys - set(entry.keys())
        if missing:
            raise AssertionError(f"Matrix entry {entry.get('id')} missing keys: {sorted(missing)}")
        if entry["disposition"] not in valid_dispositions:
            raise AssertionError(f"Invalid disposition {entry['disposition']} on {entry['id']}")
        if entry["id"] in ids:
            raise AssertionError(f"Duplicate matrix entry id: {entry['id']}")
        ids.add(entry["id"])

    counts = data["counts"]
    assert counts["total"] == len(entries) == 113
    assert counts["cli"] == 62
    assert counts["dashboard"] == 48
    assert counts["gateway"] == 1
    assert counts["db_only"] == 2
    return counts


def verify_fixture_build(hermes_repo: Path = DEFAULT_HERMES_REPO) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="omh-kanban-verify-") as tmp:
        hermes_home = Path(tmp)
        summary = build_kanban_full_fixture(
            hermes_home,
            hermes_repo=hermes_repo,
            total_default_tasks=10050,
            archived_count=750,
        )
        assert summary["default_total_tasks"] == 10050
        assert summary["status_counts"]["archived"] == 750
        assert summary["boards"] == ["default", "alpha-ops", "beta-release"]
        assert summary["archived_boards"] == ["legacy-board"]
        assert summary["sentinels"] == {"oldest_archived": "t-00001", "oldest_open_todo": "t-00002"}

        # Verify read-only SQLite invariants on default board
        db_path = hermes_home / "kanban.db"
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            total = conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
            archived = conn.execute("SELECT COUNT(*) FROM tasks WHERE status = 'archived'").fetchone()[0]
            t1 = conn.execute("SELECT status, title FROM tasks WHERE id = 't-00001'").fetchone()
            t2 = conn.execute("SELECT status, title FROM tasks WHERE id = 't-00002'").fetchone()
            t10050 = conn.execute("SELECT status, title FROM tasks WHERE id = 't-10050'").fetchone()
            comments = conn.execute("SELECT COUNT(*) FROM task_comments").fetchone()[0]
            runs = conn.execute("SELECT COUNT(*) FROM task_runs").fetchone()[0]
            links = conn.execute("SELECT COUNT(*) FROM task_links").fetchone()[0]
            attachments = conn.execute("SELECT COUNT(*) FROM task_attachments").fetchone()[0]
        finally:
            conn.close()

        assert total == 10050
        assert archived == 750
        assert t1 is not None and t1[0] == "archived"
        assert t2 is not None and t2[0] != "archived"
        assert t10050 is not None
        assert comments >= 2 and runs >= 1 and links >= 1 and attachments >= 1

        # Verify Hermes CLI can list/show sentinels inside disposable_hermes_env
        repo_str = str(hermes_repo)
        if repo_str not in sys.path:
            sys.path.insert(0, repo_str)
        from hermes_cli import kanban_db as kb  # type: ignore
        from hermes_cli import kanban_db_connect as kbc  # type: ignore

        with disposable_hermes_env(hermes_home):
            with kbc.connect() as hconn:
                ht1 = kb.get_task(hconn, "t-00001")
                assert ht1 is not None and ht1.status == "archived"

        cap_repro = reproduce_query_cap(hermes_home)
        assert cap_repro["board_task_limit"] == 500
        assert cap_repro["selection_capped"] is True
        assert cap_repro["oldest_archived_t00001_found"] is False
        assert cap_repro["oldest_open_t00002_found"] is False

    return {
        "fixture_summary": summary,
        "db_counts": {
            "total": total,
            "archived": archived,
            "comments": comments,
            "runs": runs,
            "links": links,
            "attachments": attachments,
        },
        "baseline_cap_repro": cap_repro,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify Kanban inventory, 10k fixture, and barrier harness.")
    parser.add_argument("--hermes-repo", type=Path, default=DEFAULT_HERMES_REPO)
    args = parser.parse_args(argv)

    matrix_counts = verify_capability_matrix()
    ux_repro = reproduce_fast_row_ux()
    fixture_result = verify_fixture_build(hermes_repo=args.hermes_repo)
    race_reopen = run_two_client_barrier_race(
        hermes_repo=args.hermes_repo,
        scenario="reopen_review_vs_complete",
    )
    race_unblock = run_two_client_barrier_race(
        hermes_repo=args.hermes_repo,
        scenario="unblock_vs_archive",
    )
    assert race_reopen["final_status"] == "done"
    assert race_reopen["client1"]["reopen_returned"] is False
    assert race_unblock["final_status"] == "archived"
    assert race_unblock["client1"]["orphan_comment_written"] is True

    report = {
        "status": "ok",
        "matrix_counts": matrix_counts,
        "fast_row_ux_repro": ux_repro,
        "fixture_verification": fixture_result,
        "barrier_races": [race_reopen, race_unblock],
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
