"""Tell the Hermes Desktop pane that a dag-ulw run's stored record changed, so it reads the run again.

`omh_dag` calls `send_dag_changed` once after a call that wrote the run's
record. It is one in-process call into Hermes' own plugin API,
`hermes_cli.plugin_events.broadcast_plugin_event`, which Hermes delivers as
``plugin.omh.dag.changed`` to the Desktop windows connected to the process the
call runs in, and drops (a logged no-op) where none is. The payload is
identifiers only: the run's session key directory, its run id and the session
id as the record stores them; never a goal, a label, a path or a handoff.

OMH opens no connection, starts no thread or timer, and never retries or
queues: a Hermes without the module (older than the API, or not installed)
is told nothing, and a failure inside Hermes' call never reaches the tool's
answer. The pane's own read of the run stays the source of truth.
"""

from __future__ import annotations

import logging

PLUGIN_ID = "omh"
DAG_CHANGED = "dag.changed"

_log = logging.getLogger(__name__)


def dag_changed_payload(session_key: str, run: str, session_id: str) -> dict[str, str]:
    """The event's payload: the three identifiers the pane finds the run by, and nothing else."""
    return {"session_key": str(session_key), "run": str(run), "session_id": str(session_id)}


def send_dag_changed(session_key: str, run: str, session_id: str) -> None:
    """One ``dag.changed`` event to the connected Desktop windows; returns nothing and raises nothing."""
    try:
        from hermes_cli.plugin_events import broadcast_plugin_event
    except ImportError:
        # A Hermes before the plugin event API, or none on this path: there is no Desktop to tell.
        return
    try:
        broadcast_plugin_event(PLUGIN_ID, DAG_CHANGED, dag_changed_payload(session_key, run, session_id))
    except Exception as error:
        # The record is already written and the tool's answer says so; a raise here would turn a settled node into
        # a failed call the model may repeat. Only the class name is logged, at debug.
        _log.debug("omh: dag.changed not sent (%s)", type(error).__name__)
