"""The person's own pause, single-child stop and resume of a dag-ulw run, recorded in the run's record.

Three calls, made by the OMH TUI when the person presses a key on the run's
tree, and by nothing else: no tool, no hook and no agent reaches them, so a
parent agent can neither pause a run nor lift a pause. They are the second
writer of an `omh_dag/v1` record beside the `omh_dag` tool, and write the way
it does: the conversation's segments, the run found among them, the record's
own lock, one read-modify-write (`dag_tool._find`, `dag_run.locked`).

Nothing here stops a process. `pause_run` and `stop_node` record who the
person asked to stop, and the caller then asks Hermes to interrupt those
children with Hermes' own `subagent.interrupt`. The order is the point: the
record is written first, so a child Hermes later reports ``interrupted`` can
be told from one Hermes cut for its own reasons (`dag_run.stopped_by_person`),
and a caller that cannot record the ask learns so before it interrupts
anything (`status: refused`), so no success is claimed for a record that is
missing, unreadable or unwritable.

Why a record and not a flag in the TUI: the pause must hold across a TUI or
gateway restart, a reopened session and another client, and must be read by
the `omh_dag` tool running inside the gateway process.

Never raises: every failure is a ``refused`` result with a reason and a line
to say.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
import sqlite3
import time
from typing import Any

from . import dag_run, runtime_paths
from .kanban_board_reader import conversation_session_ids
from .runtime_reader import reading_session_id
from .tools import dag_tool

_Change = Callable[[dict[str, Any], Path, list[dict[str, Any]], Path], dict[str, Any]]


def _refused(reason: str, say: str) -> dict[str, Any]:
    return {"status": "refused", "reason": reason, "say": say}


def _apply(omh_home: object, hermes_home: object, session_id: object, run: object, change: _Change) -> dict[str, Any]:
    """Run ``change`` on the named run of this conversation under the record's lock; a refusal for anything else."""
    session, name = str(session_id or "").strip(), str(run or "").strip()
    if not session or not name or not omh_home or not hermes_home:
        return _refused("run_not_found", "No dag run by that id in this conversation.")
    try:
        omh, hermes = Path(str(omh_home)), Path(str(hermes_home))
        durable = reading_session_id(hermes, session)
        if not durable:
            return _refused("run_not_found", "No dag run by that id in this conversation.")
        segments = sorted({durable, *conversation_session_ids(hermes, durable)})
        found = dag_tool._find(omh, segments, name)
        if found is None:
            return _refused("run_not_found", "No dag run by that id in this conversation.")
        record, path = found
        with dag_run.locked(path):
            record = dag_run.read_run(path) or record
            return change(record, path, dag_tool._children(omh, segments, hermes), omh)
    except dag_run.DagRefusal as refusal:
        return _refused(refusal.reason, refusal.say)
    except (runtime_paths.RuntimeBindingError, OSError, ValueError, RuntimeError, sqlite3.Error):
        # Never echo exception strings or paths.
        return _refused("dag_store_unavailable", "The dag run record could not be reached, so nothing was recorded.")
    except (KeyError, TypeError):
        return _refused("dag_store_unreadable", "The dag run record could not be read, so nothing was recorded.")


def pause_run(omh_home: object, hermes_home: object, session_id: object, run: object, *,
              also: Mapping[str, Sequence[str]] | None = None, now: float | None = None) -> dict[str, Any]:
    """Hold ``run`` for the person and record the children they asked to stop (`dag_run.pause`).

    ``also`` names, per node id, children the caller knows that the ledger may not hold yet (ones still queued).
    ``status: paused`` carries ``children`` (``[{node, subagent_id}]``: this run's and no other's, the ones to ask
    Hermes to interrupt), ``resuming`` (nodes whose child Hermes holds for its own resume) and ``already``.
    """
    moment = time.time() if now is None else now

    def change(record: dict[str, Any], path: Path, children: list[dict[str, Any]], _omh: Path) -> dict[str, Any]:
        found = dag_run.pause(record, children, moment, also=also)
        dag_run.write_run(path, record)
        return {"status": "paused", "run": str(record["run"]), "name": str(record.get("name") or record["run"]),
                **found}

    return _apply(omh_home, hermes_home, session_id, run, change)


def stop_node(omh_home: object, hermes_home: object, session_id: object, run: object, node: object,
              subagent_id: object, *, now: float | None = None) -> dict[str, Any]:
    """Record that the person asked to stop one child of one node (`dag_run.mark_stop`); ``status: recorded``."""
    moment = time.time() if now is None else now

    def change(record: dict[str, Any], path: Path, children: list[dict[str, Any]], _omh: Path) -> dict[str, Any]:
        dag_run.mark_stop(record, children, str(node or ""), subagent_id, moment)
        dag_run.write_run(path, record)
        return {"status": "recorded", "run": str(record["run"]), "node": str(node)}

    return _apply(omh_home, hermes_home, session_id, run, change)


def resume_run(omh_home: object, hermes_home: object, session_id: object, run: object, *,
               now: float | None = None) -> dict[str, Any]:
    """Lift the person's pause and reopen the nodes they stopped (`dag_tool.resume_stopped`).

    ``status: resumed`` carries ``redo`` (the nodes that go out again as fresh attempts), ``stopping`` (nodes whose
    child was asked to stop and has not reported it; they wait for another resume once it has) and ``was_paused``.
    Hands nothing out: the parent's next `omh_dag` call does, in the turn the person's prompt opens.
    """
    moment = time.time() if now is None else now

    def change(record: dict[str, Any], path: Path, children: list[dict[str, Any]], omh: Path) -> dict[str, Any]:
        result = dag_tool.resume_stopped(record, path, children, omh, moment)
        return {"status": "resumed", "run": str(record["run"]), "name": str(record.get("name") or record["run"]),
                **result}

    return _apply(omh_home, hermes_home, session_id, run, change)


__all__ = ["pause_run", "resume_run", "stop_node"]
