"""Read-only stdin protocol for a Desktop-selected OMH installation."""

import json
import sys

from environment import Environment
from gateway_monitor import GatewayMonitor


READ_FIELDS = {
    "gateway.snapshot": ("revision", "refresh"),
    "gateway.history": ("id", "before"),
    "gateway.document": ("profile", "name"),
    "gateway.usage": (),
}


def serve():
    monitor = GatewayMonitor(Environment)
    for line in sys.stdin.buffer:
        request = json.loads(line)
        method = request["method"]
        if method not in READ_FIELDS:
            return
        try:
            result = monitor.read(method, request["params"])
            reply = {"result": result}
        except Exception:
            # Tracebacks, file paths and provider errors stay on the host.
            reply = {"error": True}
        print(json.dumps(reply, separators=(",", ":"), allow_nan=False), flush=True)
