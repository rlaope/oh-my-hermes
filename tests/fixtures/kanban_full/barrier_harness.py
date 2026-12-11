"""Real two-client synchronization barrier harness for Hermes Kanban contention.

Reproduces contention against a disposable board using two real clients
(Hermes kanban_db / CLI and/or OMH KanbanClient) coordinated by a
threading.Barrier between preflight/read and write.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from .build_fixture import DEFAULT_HERMES_REPO, disposable_hermes_env


def run_two_client_barrier_race(
    *,
    hermes_repo: Path = DEFAULT_HERMES_REPO,
    scenario: str = "reopen_review_vs_complete",
) -> dict[str, Any]:
    """Run a deterministic two-client barrier race on a disposable board.

    Scenarios:
    - ``reopen_review_vs_complete``: Client 1 reads task in ``review`` and waits at
      barrier; Client 2 completes the task (``review -> done``); Client 1 runs
      ``reopen_review_task`` + ``add_comment`` (the exact CLI ``reopen-review`` order).
    - ``unblock_vs_archive``: Client 1 reads task in ``blocked`` and waits at
      barrier; Client 2 archives the task; Client 1 runs ``_commented``
      (``add_comment`` before ``unblock_task``), leaving an orphan comment on an
      archived task.
    """
    repo_str = str(hermes_repo)
    if repo_str not in sys.path:
        sys.path.insert(0, repo_str)

    from hermes_cli import kanban_db as kb  # type: ignore
    from hermes_cli import kanban_db_connect as kbc  # type: ignore

    with tempfile.TemporaryDirectory(prefix="omh-kanban-barrier-") as tmp:
        hermes_home = Path(tmp)
        with disposable_hermes_env(hermes_home):
            with kbc.connect() as setup_conn:
                tid = kb.create_task(
                    setup_conn,
                    title=f"Barrier race {scenario}",
                    body="Contention test",
                    assignee="builder",
                    initial_status="running" if scenario == "reopen_review_vs_complete" else "blocked",
                )
                if scenario == "reopen_review_vs_complete":
                    kb.request_review(setup_conn, tid, summary="Ready for review", force=True)
                initial_task = kb.get_task(setup_conn, tid)
                assert initial_task is not None

            barrier = threading.Barrier(2, timeout=10.0)
            c1_result: dict[str, Any] = {}
            c2_result: dict[str, Any] = {}

            def client1() -> None:
                with kbc.connect() as conn1:
                    seen = kb.get_task(conn1, tid)
                    c1_result["preflight_status"] = seen.status if seen else None
                    # Pause between preflight read and write
                    barrier.wait()
                    # Wait for client 2 to finish its competing write
                    barrier.wait()
                    if scenario == "reopen_review_vs_complete":
                        moved = kb.reopen_review_task(conn1, tid)
                        c1_result["reopen_returned"] = moved
                        if moved:
                            kb.add_comment(conn1, tid, "operator", "CHANGES REQUESTED: stale review")
                            c1_result["orphan_comment_written"] = True
                        else:
                            c1_result["orphan_comment_written"] = False
                    else:
                        # Exact order in hermes_cli/kanban.py::_commented
                        cid = kb.add_comment(conn1, tid, "operator", "UNBLOCK: stale unblock note")
                        unblocked = kb.unblock_task(conn1, tid)
                        c1_result["comment_id_before_transition"] = cid
                        c1_result["unblock_returned"] = unblocked
                        c1_result["orphan_comment_written"] = cid is not None and not unblocked

            def client2() -> None:
                with kbc.connect() as conn2:
                    seen = kb.get_task(conn2, tid)
                    c2_result["preflight_status"] = seen.status if seen else None
                    barrier.wait()
                    if scenario == "reopen_review_vs_complete":
                        kb.complete_task(conn2, tid, result="Completed by client 2", force=True)
                        c2_result["mutation"] = "complete_task(done)"
                    else:
                        kb.archive_task(conn2, tid)
                        c2_result["mutation"] = "archive_task(archived)"
                    barrier.wait()

            t1 = threading.Thread(target=client1, name="kanban-client-1")
            t2 = threading.Thread(target=client2, name="kanban-client-2")
            t1.start()
            t2.start()
            t1.join(timeout=15.0)
            t2.join(timeout=15.0)
            if t1.is_alive() or t2.is_alive():
                raise TimeoutError("Barrier harness thread did not finish")

            with kbc.connect() as check_conn:
                final_task = kb.get_task(check_conn, tid)
                final_comments = kb.list_comments(check_conn, tid)

            return {
                "scenario": scenario,
                "task_id": tid,
                "initial_status": initial_task.status,
                "client1": c1_result,
                "client2": c2_result,
                "final_status": final_task.status if final_task else None,
                "final_comment_count": len(final_comments),
                "final_comments": [c.body for c in final_comments],
                "timestamp": int(time.time()),
            }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run real two-client Kanban barrier contention harness.")
    parser.add_argument("--hermes-repo", type=Path, default=DEFAULT_HERMES_REPO)
    args = parser.parse_args(argv)

    results = [
        run_two_client_barrier_race(hermes_repo=args.hermes_repo, scenario="reopen_review_vs_complete"),
        run_two_client_barrier_race(hermes_repo=args.hermes_repo, scenario="unblock_vs_archive"),
    ]
    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
