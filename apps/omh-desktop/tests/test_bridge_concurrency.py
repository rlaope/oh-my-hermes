"""Concurrency tests for PR 3 non-blocking bridge RPC lanes and thread-safe state."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch

ADAPTER = Path(__file__).resolve().parents[1] / "adapter"
if str(ADAPTER) not in sys.path:
    sys.path.insert(0, str(ADAPTER))

import bridge  # noqa: E402


class BridgeConcurrencyTests(unittest.TestCase):
    def test_urgent_interrupt_does_not_wait_behind_slow_command_lane(self) -> None:
        started_slow = threading.Event()
        release_slow = threading.Event()
        responses: list[dict] = []
        responses_ready = threading.Event()

        class _FakeConn(bridge.Connection):
            def __init__(self) -> None:
                self._lock = threading.RLock()
                self.sessions = {"s1": {"session_id": "s1", "stored_id": "s1", "info": {"running": True}}}
                self.listed = {}
                self.pending = {}
                self.confirm = {}
                self.routes = {}
                self.jobs = set()

            def poll(self) -> None:
                return None

            def close(self) -> None:
                return None

            def handle(self, method, p):
                if method == "memory.get":
                    started_slow.set()
                    release_slow.wait(timeout=2.0)
                    return {"slow": True}
                if method == "session.interrupt":
                    return {"interrupted": True}
                return {"method": method}

        class _FakeTasks:
            def tick(self) -> None:
                return None

            def close(self) -> None:
                return None

        conn = _FakeConn()
        conn.tasks = _FakeTasks()  # type: ignore[assignment]

        class _FakeBridge(bridge.Bridge):
            def __init__(self, emit, client=None):
                super().__init__(emit, client=client)
                self.connection = conn

        lines_q: list[str] = [
            json.dumps({"id": "w1-1", "method": "memory.get", "params": {"session_id": "s1"}}) + "\n",
            json.dumps({"id": "w1-2", "method": "session.interrupt", "params": {"session_id": "s1"}}) + "\n",
        ]

        class _StepStdin:
            def __iter__(self):
                yield lines_q[0]
                started_slow.wait(timeout=2.0)
                yield lines_q[1]
                responses_ready.wait(timeout=2.0)
                release_slow.set()
                time.sleep(0.05)

        def fake_print(raw: str, flush: bool = False) -> None:
            _ = flush
            frame = json.loads(raw)
            responses.append(frame)
            if frame.get("id") == "w1-2":
                responses_ready.set()

        with patch.object(bridge, "Bridge", _FakeBridge), \
             patch.object(sys, "stdin", _StepStdin()), \
             patch("builtins.print", side_effect=fake_print):
            bridge.main()

        ids = [r.get("id") for r in responses if "id" in r]
        # Urgent session.interrupt completed BEFORE the slow memory.get finished.
        self.assertIn("w1-2", ids)
        self.assertIn("w1-1", ids)
        self.assertLess(ids.index("w1-2"), ids.index("w1-1"))
        by_id = {r["id"]: r for r in responses if "id" in r}
        self.assertEqual(by_id["w1-2"]["result"], {"interrupted": True})
        self.assertEqual(by_id["w1-1"]["result"], {"slow": True})

    def test_urgent_method_set_contains_interrupts_and_decisions(self) -> None:
        for method in ("session.interrupt", "subagent.interrupt", "subagent.steer", "session.steer", "decision"):
            self.assertIn(method, bridge.URGENT)


if __name__ == "__main__":
    unittest.main()
