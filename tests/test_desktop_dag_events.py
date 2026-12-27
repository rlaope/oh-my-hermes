"""`omh_dag`'s `dag.changed` event to the Hermes Desktop pane (`desktop_events`).

A call that wrote a run's record sends one event through Hermes' own
`hermes_cli.plugin_events.broadcast_plugin_event`, with the run's session key,
run id and session id and nothing else; a call that wrote nothing sends none.
Hermes is not installed here, so its module is a stand-in put into
`sys.modules`: one that records the calls, one that raises, and a Hermes from
before the API (the package without the module, or the module without the
function). The answer to the model is the same bytes in every case.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import sys
import time
from types import ModuleType
import unittest
from unittest.mock import patch

from _local_package import load_local_package
from _module_patch import patch_modules

load_local_package()

from _delegation_state import PARENT, homes  # noqa: E402
from omh.plugin_bundle.omh import dag_run, desktop_events  # noqa: E402
from omh.plugin_bundle.omh.delegation_ledger import ledger_key  # noqa: E402
from omh.plugin_bundle.omh.tools import dag_tool  # noqa: E402
from test_dag_tool import CODING, FEATURE, call, child_ended, child_started, choose, handoff, node, slots_table  # noqa: E402

IDENTIFIERS = {"session_key", "run", "session_id"}


def host_events(broadcast: object | None) -> patch_modules:
    """Hermes' `hermes_cli.plugin_events` with ``broadcast`` as `broadcast_plugin_event`; None: the module lacks it."""
    package = ModuleType("hermes_cli")
    package.__path__ = []  # a package, so another `hermes_cli.<x>` the bundle asks for is simply not there
    events = ModuleType("hermes_cli.plugin_events")
    if broadcast is not None:
        events.broadcast_plugin_event = broadcast
    package.plugin_events = events
    return patch_modules({"hermes_cli": package, "hermes_cli.plugin_events": events, **GATEWAY})


# A process that runs Hermes' gateway server, as the Desktop backend and its turn-isolation child do.
GATEWAY = {"tui_gateway": ModuleType("tui_gateway"), "tui_gateway.server": ModuleType("tui_gateway.server")}


@contextmanager
def recorded() -> Iterator[list[tuple[str, str, dict]]]:
    sent: list[tuple[str, str, dict]] = []

    def broadcast(plugin_id: str, event: str, payload: dict | None = None) -> None:
        sent.append((plugin_id, event, payload))

    with host_events(broadcast):
        yield sent


def expected(run: str = "feat") -> tuple[str, str, dict]:
    return ("omh", "dag.changed", {"session_key": ledger_key(PARENT), "run": run, "session_id": PARENT})


class WritingActionsTests(unittest.TestCase):
    """Each action that wrote the record: exactly one event, exactly the three identifiers."""

    def assertOneEvent(self, sent: list, result: dict, run: str = "feat") -> None:
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(sent, [expected(run)])

    def test_define_sends_one_event_for_the_new_run(self) -> None:
        with homes() as home, recorded() as sent:
            slots_table(home)
            result = call(action="define", run="feat", nodes=FEATURE)
            self.assertEqual(sent[0][2]["session_key"], dag_run.session_dir(home.omh, PARENT).name)
        # The define writes the record, then writes it again handing out the first layer: still one event.
        self.assertTrue(result["calls"])
        self.assertOneEvent(sent, result)

    def test_settle_single_and_batch_each_send_one_event(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=FEATURE)
            handoff(home, "feat", "api")
            handoff(home, "feat", "ui")
            with recorded() as single:
                one = call(action="settle", run="feat", node="api", outcome="accepted")
            with recorded() as batch:
                both = call(action="settle", run="feat", settles=[{"node": "ui", "outcome": "accepted"},
                                                                    {"node": "docs", "outcome": "failed",
                                                                     "reason": "tests red"}])
        self.assertOneEvent(single, one)
        self.assertOneEvent(batch, both)

    def test_a_park_and_its_early_wake_each_send_one_event(self) -> None:
        with homes() as home:
            slots_table(home)
            moment = time.time()
            with patch.object(dag_tool.time, "time", return_value=moment):
                call(action="define", run="feat", nodes=[node("a"), node("b", depends_on=("a",))])
                child_started(home, "feat", "a", now=moment)
                child_ended(home, "a", now=moment)
                with recorded() as parked_sent:
                    parked = call(action="settle", run="feat", node="a", outcome="parked", handle="ci:run-987",
                                  wake_at=moment + 3600)
            with patch.object(dag_tool.time, "time", return_value=moment + 300), recorded() as woken_sent:
                woken = call(action="ready", run="feat", node="a", handle="ci:run-987")
        self.assertEqual(parked["settled"], {"node": "a", "outcome": "parked"})
        self.assertOneEvent(parked_sent, parked)
        self.assertEqual([c["nodes"] for c in woken["calls"]], [["a"]])
        self.assertOneEvent(woken_sent, woken)

    def test_ready_that_hands_a_node_out_sends_one_event(self) -> None:
        with homes() as home:
            home.hermes.joinpath("config.yaml").write_text("delegation:\n  max_concurrent_children: 1\n")
            slots_table(home, running=[("deleg_other", os.getpid())])
            call(action="define", run="feat", nodes=[node("a")])
            slots_table(home)
            with recorded() as sent:
                result = call(action="ready", run="feat")
        self.assertEqual([c["nodes"] for c in result["calls"]], [["a"]])
        self.assertOneEvent(sent, result)

    def test_repair_and_extend_each_send_one_event(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("api", scope=("a.py",)),
                                                     node("verify", role="verify", depends_on=("api",))])
            handoff(home, "feat", "api")
            call(action="settle", run="feat", node="api", outcome="accepted")
            call(action="settle", run="feat", node="verify", outcome="failed", reason="2 tests red")
            with recorded() as repair_sent:
                repaired = call(action="repair", run="feat", node="verify", nodes=[
                    node("fix", scope=("a.py",), depends_on=("api",)),
                    node("verify2", role="verify", depends_on=("fix",))])
            for node_id in ("fix", "verify2", "verify"):
                handoff(home, "feat", node_id)
                call(action="settle", run="feat", node=node_id, outcome="accepted")
            with recorded() as extend_sent:
                extended = call(action="extend", run="feat", nodes=[
                    node("csv", scope=("b.py",), depends_on=("api",)),
                    node("verify3", role="verify", depends_on=("csv",), label="Verify CSV")])
        self.assertOneEvent(repair_sent, repaired)
        self.assertOneEvent(extend_sent, extended)

    def test_the_first_cancel_sends_one_event_and_a_repeated_cancel_none(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=FEATURE)
            with recorded() as first_sent:
                first = call(action="cancel", run="feat")
            with recorded() as again_sent:
                again = call(action="cancel", run="feat")
        self.assertOneEvent(first_sent, first)
        self.assertEqual(again["status"], "ok", again)
        self.assertEqual(again_sent, [])

    def test_export_sends_one_event(self) -> None:
        with homes() as home:
            slots_table(home)
            choose(home, "codex")
            call(action="define", run="feat", goal="ship the export feature", nodes=CODING)
            handoff(home, "feat", "plan")
            call(action="settle", run="feat", node="plan", outcome="accepted")
            with recorded() as sent:
                exported = call(action="export", run="feat", owner="codex")
        self.assertOneEvent(sent, exported)


class NothingWrittenTests(unittest.TestCase):
    """A call that left the record as it was sends nothing."""

    def test_status_a_ready_with_nothing_to_hand_out_and_a_reused_define_send_none(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=FEATURE)
            with recorded() as sent:
                status = call(action="status", run="feat")
                ready = call(action="ready", run="feat")
                reused = call(action="define", run="feat", nodes=FEATURE)
        self.assertEqual((status["status"], ready["status"], reused["status"]), ("ok", "ok", "ok"))
        self.assertEqual(ready["calls"], [])
        self.assertTrue(reused["reused"])
        self.assertEqual(sent, [])

    def test_a_refused_call_sends_none(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=FEATURE)
            with recorded() as sent:
                not_out = call(action="settle", run="feat", node="docs", outcome="accepted")
                missing = call(action="status", run="ghost")
                bad_id = call(action="define", run="Not An Id", nodes=FEATURE)
        self.assertEqual([r["reason"] for r in (not_out, missing, bad_id)],
                         ["node_not_out", "run_not_found", "invalid_run_id"])
        self.assertEqual(sent, [])


class PayloadTests(unittest.TestCase):
    def test_the_payload_holds_identifiers_only(self) -> None:
        goal = "Ship the zebra-crossing export with secret-plan wording"
        nodes = [{**node("api", scope=("src/api.py",), label="Build the zebra API",
                         prompt="TASK: zebra\nDELIVERABLE: x\nSCOPE: y\nVERIFY: run `make`, exit 0\nSTOP WHEN: z")},
                 node("verify", role="verify", depends_on=("api",), label="Verify the zebra")]
        with homes() as home, recorded() as sent:
            slots_table(home)
            call(action="define", run="feat", name="zebra run", goal=goal, nodes=nodes)
            handoff(home, "feat", "api", "zebra handoff text")
            call(action="settle", run="feat", node="api", outcome="accepted")
            omh_home = str(home.omh)
        self.assertEqual(len(sent), 2)
        for _plugin, _event, payload in sent:
            self.assertEqual(set(payload), IDENTIFIERS)
            text = json.dumps(payload)
            for word in ("zebra", "secret", "Verify", "TASK", omh_home, "/", "\\\\"):
                self.assertNotIn(word, text)

    def test_the_payload_function_keeps_only_three_strings(self) -> None:
        self.assertEqual(desktop_events.dag_changed_payload("k", "feat", PARENT),
                         {"session_key": "k", "run": "feat", "session_id": PARENT})


def _restore(saved: Path, live: Path) -> None:
    shutil.rmtree(live)
    shutil.copytree(saved, live)


class _Broken(ModuleType):
    """A Hermes package that fails while it loads with something other than ImportError."""

    def __getattr__(self, name: str) -> object:
        raise RuntimeError(f"{self.__name__}.{name} failed to load")


class NoGatewayInThisProcessTests(unittest.TestCase):
    """`hermes chat`, cron or a messaging gateway: Hermes has the API, and no gateway server is loaded."""

    def test_a_process_without_the_gateway_server_is_not_asked_and_loads_none(self) -> None:
        """Mutation: call the API wherever it imports: Hermes imports its gateway server to deliver, and that import
        points stdout at stderr and starts the server's threads in a process that has no window."""
        sent: list[tuple[str, str, dict]] = []
        package = ModuleType("hermes_cli")
        package.__path__ = []
        events = ModuleType("hermes_cli.plugin_events")
        events.broadcast_plugin_event = lambda plugin_id, event, payload=None: sent.append((plugin_id, event, payload))
        package.plugin_events = events
        absent = {"tui_gateway": None, "tui_gateway.server": None}
        with homes() as home, patch_modules({"hermes_cli": package, "hermes_cli.plugin_events": events}):
            for name in absent:
                sys.modules.pop(name, None)
            slots_table(home)
            answer = dag_tool.omh_dag_handler({"action": "define", "run": "feat", "nodes": FEATURE}, session_id=PARENT)
            loaded = [name for name in absent if name in sys.modules]
        self.assertEqual(json.loads(answer)["status"], "ok", answer)
        self.assertEqual((sent, loaded), ([], []))


class ARaiseAfterTheWriteTests(unittest.TestCase):
    def test_a_call_that_raises_after_its_write_still_sends(self) -> None:
        """Mutation: send only on the way out of a clean return: a record that changed is not announced."""
        def raising(args: object, kwargs: object, watched: list) -> str:
            real(args, kwargs, watched)
            raise RuntimeError("after the write")

        real = dag_tool._answer
        with homes() as home, recorded() as sent, patch.object(dag_tool, "_answer", raising):
            slots_table(home)
            with self.assertRaises(RuntimeError):
                dag_tool.omh_dag_handler({"action": "define", "run": "feat", "nodes": FEATURE}, session_id=PARENT)
        self.assertEqual(sent, [expected()])


class HostWithoutTheEventTests(unittest.TestCase):
    """A Hermes without the API, or whose call raises: the answer is the same bytes, and nothing is raised."""

    HOSTS = {
        "absent": None,  # Hermes not on the path at all, as in this environment
        "older_package": "package_only",
        "older_module": "module_without_function",
        "broken_package": "module_fails_to_load",
        "raises_value_error": ValueError("bad event name"),
        "raises_runtime_error": RuntimeError("desktop client wedged"),
    }

    @contextmanager
    def _host(self, kind: object) -> Iterator[None]:
        if kind is None:
            with patch_modules({"hermes_cli": None, "hermes_cli.plugin_events": None}):
                yield
        elif kind == "package_only":
            package = ModuleType("hermes_cli")
            package.__path__ = []
            with patch_modules({"hermes_cli": package, "hermes_cli.plugin_events": None, **GATEWAY}):
                yield
        elif kind == "module_fails_to_load":
            with patch_modules({"hermes_cli": _Broken("hermes_cli"), **GATEWAY}):
                yield
        elif kind == "module_without_function":
            with host_events(None):
                yield
        else:
            def broadcast(plugin_id: str, event: str, payload: dict | None = None) -> None:
                raise kind

            with host_events(broadcast):
                yield

    def test_every_host_gets_the_same_answer_bytes_for_a_writing_call(self) -> None:
        with homes() as home:
            slots_table(home)
            moment = time.time()
            with patch.object(dag_tool.time, "time", return_value=moment):
                dag_tool.omh_dag_handler({"action": "define", "run": "feat", "nodes": FEATURE}, session_id=PARENT)
            handoff(home, "feat", "api")
            saved = home.omh.parent / "saved"
            shutil.copytree(home.omh, saved / "omh")
            shutil.copytree(home.hermes, saved / "hermes")
            answers: dict[str, str] = {}
            with recorded() as sent, patch.object(dag_tool.time, "time", return_value=moment + 5):
                answers["recorded"] = dag_tool.omh_dag_handler(
                    {"action": "settle", "run": "feat", "node": "api", "outcome": "accepted"}, session_id=PARENT)
            for name, kind in self.HOSTS.items():
                _restore(saved / "omh", home.omh)
                _restore(saved / "hermes", home.hermes)
                with self.subTest(host=name), self._host(kind), \
                        patch.object(dag_tool.time, "time", return_value=moment + 5):
                    answers[name] = dag_tool.omh_dag_handler(
                        {"action": "settle", "run": "feat", "node": "api", "outcome": "accepted"}, session_id=PARENT)
        self.assertEqual(sent, [expected()])
        self.assertEqual(json.loads(answers["recorded"])["status"], "ok", answers["recorded"])
        for name in self.HOSTS:
            with self.subTest(host=name):
                self.assertEqual(answers[name], answers["recorded"])

    def test_send_raises_nothing_on_any_host(self) -> None:
        for name, kind in self.HOSTS.items():
            with self.subTest(host=name), self._host(kind):
                self.assertIsNone(desktop_events.send_dag_changed("k", "feat", PARENT))


if __name__ == "__main__":
    unittest.main()
