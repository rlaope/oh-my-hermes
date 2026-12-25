from __future__ import annotations

from .. import local_session_status, runtime_paths

import json
from collections.abc import Callable

from ..group_activity_status import group_activity_status
from ..host_observation import OBSERVATION_SCHEMA, attach_public_observation, observe_plugin_tool_call
from ..pr_delivery import read_grant
from ..runtime_reader import read_omh_status

OMH_STATUS_SCHEMA = {
    "name": "omh_status",
    "description": (
        "Read metadata-only OMH runtime status, last update and observed local model, context and post-edit tests. "
        "Keep prepared handoffs separate from execution, review, CI and merge."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "omh_home": {
                "type": "string",
                "description": "Standalone operator use only. Native Hermes calls reject it; omit.",
            },
            "limit": {
                "type": "integer",
                "description": "Maximum recent runtime runs to summarize.",
            },
            "observation": OBSERVATION_SCHEMA,
        },
    },
}


def omh_status_handler(args: dict, *, group_activity_enabled: bool = False,
                       group_activity_observer: Callable[[], dict[str, str | int]] | None = None, **kwargs) -> str:
    if error := runtime_paths.tool_home_error(args):
        return json.dumps(error, ensure_ascii=False, sort_keys=True)
    observation = observe_plugin_tool_call("omh_status", args, kwargs)
    try:
        limit = int(args.get("limit") or 5)
    except (TypeError, ValueError, OverflowError):
        limit = 5
    payload = read_omh_status(omh_home=runtime_paths.plugin_home(args.get("omh_home")), limit=limit)
    local = local_session_status.snapshot(**kwargs)
    if local is not None:
        payload["local_session"] = local
    payload["group_chat_activity"] = (group_activity_observer() if group_activity_observer is not None
                                      else group_activity_status(group_activity_enabled))
    # Read-only: what this profile's bot may publish unattended. The grant
    # is changed only by the person's CLI, never through a tool.
    payload["pr_delivery_grant"] = read_grant(
        runtime_paths.plugin_home(args.get("omh_home")), runtime_paths.plugin_home(None, hermes=True)
    )
    return json.dumps(attach_public_observation(payload, observation), ensure_ascii=False, sort_keys=True)
