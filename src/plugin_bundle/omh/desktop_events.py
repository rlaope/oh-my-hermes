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

The call is made only in a process that already runs Hermes' gateway server
(`tui_gateway.server` is loaded). Hermes' API imports that module when it is
not, and the import itself points stdout at stderr, installs exception hooks
and starts the server's own threads: in `hermes chat`, cron or a messaging
gateway that would be a side effect of a `define`, for an event no window
there could receive. The Desktop backend and its turn-isolation child both
have the module loaded before a turn runs.

Hermes writes the frame to each connected window in turn and, off its event
loop's thread, waits for each write for up to its own write timeout: with
the loop stalled the tool's answer waits that long. OMH adds no thread to
avoid it.
"""

from __future__ import annotations

import logging
import sys

PLUGIN_ID = "omh"
DAG_CHANGED = "dag.changed"
GATEWAY_SERVER = "tui_gateway.server"

_log = logging.getLogger(__name__)


def dag_changed_payload(session_key: str, run: str, session_id: str) -> dict[str, str]:
    """The event's payload: the three identifiers the pane finds the run by, and nothing else."""
    return {"session_key": str(session_key), "run": str(run), "session_id": str(session_id)}


def send_dag_changed(session_key: str, run: str, session_id: str) -> None:
    """One ``dag.changed`` event to the connected Desktop windows; returns nothing and raises nothing."""
    if GATEWAY_SERVER not in sys.modules:
        # No gateway server in this process, so no Desktop window either; asking Hermes would import one.
        return
    try:
        from hermes_cli.plugin_events import broadcast_plugin_event

        broadcast_plugin_event(PLUGIN_ID, DAG_CHANGED, dag_changed_payload(session_key, run, session_id))
    except ImportError:
        # A Hermes before the plugin event API: there is nothing to call.
        return
    except Exception as error:
        # The record is already written and the tool's answer says so; a raise here (from the call, or from a
        # Hermes module that fails while it loads) would turn a settled node into a failed call the model may
        # repeat. Only the class name is logged, at debug.
        _log.debug("omh: dag.changed not sent (%s)", type(error).__name__)
