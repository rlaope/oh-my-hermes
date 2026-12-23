"""Persistent Outcome: stop wins in every order of the record's read and write steps (release blocker F1).

Each actor (a scheduled check, the person's stop, the approval) runs the real code in its own thread. The test
alone decides which actor moves next at every step boundary: a record save made outside the record lock, entry
into the record lock (a locked section is one step), every Kanban call and every cron call. Every order of the
actors' steps runs once (depth-first, each order replayed from a fresh record), deterministic and without
sleeps; the drift scenario runs a fixed set of orders in the suite and every order as evidence (see DRIFT_ORDERS). After each order: stop is final; no write leaves a terminal state; at most max_attempts attempts; each
attempt counted once; at most one message; no orphan card; the approval keeps its job id.

`python tests/test_persistent_outcome_interleaving.py` prints how many orders ran and how many broke.
"""
import contextlib
import json
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from _module_patch import patch_module_stubs
from src.plugin_bundle.omh import persistent_background as bg
from src.plugin_bundle.omh import persistent_outcome as po

_WAIT = 30  # seconds one handoff may take before the run is called a hang: a guard, never a schedule
TERMINAL = ("stopped", "met", "budget_out")


NONCE = "0123456789abcdef"
QUEUED = [{"id": "a" * 16, "text": "A", "claimed": 1.0, "sends": 1},  # printed by a tick that stalled
          {"id": "b" * 16, "text": "B", "claimed": None, "sends": 0},
          {"id": "c" * 16, "text": "C", "claimed": None, "sends": 0}]


class Hang(RuntimeError):
    pass


class Scheduler:
    """Cooperative threads: exactly one actor runs between two step boundaries, the one `choose` picked."""

    def __init__(self):
        self.cv = threading.Condition()
        self.local = threading.local()
        self.turn = None

    def point(self, label):
        local = self.local
        name = getattr(local, "name", None)
        if name is None or getattr(local, "locked", 0):
            return  # not an actor, or inside the record lock: a locked section is one step
        with self.cv:
            self.turn = None
            self.cv.notify_all()
            if not self.cv.wait_for(lambda: self.turn == name, _WAIT):
                raise Hang(label)

    def run(self, actors, enabled, choose):
        results, errors, threads, done, trace = {}, {}, {}, set(), []

        def body(name, fn):
            self.local.name, self.local.locked = name, 0
            with self.cv:
                self.cv.wait_for(lambda: self.turn == name, _WAIT)
            try:
                results[name] = fn()
            except BaseException as error:  # reported as a violation of this order, never swallowed
                errors[name] = error
            finally:
                with self.cv:
                    done.add(name)
                    self.turn = None
                    self.cv.notify_all()

        while True:
            runnable = [name for name in actors if name not in done and enabled(name)]
            if not runnable:
                break
            pick = choose(len(trace), runnable)
            trace.append((pick, tuple(runnable)))
            with self.cv:
                self.turn = pick
                if pick not in threads:
                    threads[pick] = threading.Thread(target=body, args=(pick, actors[pick]), daemon=True)
                    threads[pick].start()
                self.cv.notify_all()
                if not self.cv.wait_for(lambda: self.turn is None, _WAIT):
                    raise Hang(pick)
        for thread in threads.values():
            thread.join(_WAIT)
        return trace, results, errors


class Board:
    """A Kanban board stand-in with Hermes' create_task idempotency rule; every call is a step boundary."""

    def __init__(self, sched):
        self.sched, self.tasks = sched, {}

    def add(self, task_id, status, **fields):
        now = int(time.time())
        self.tasks[task_id] = types.SimpleNamespace(
            id=task_id, status=status, idempotency_key=fields.get("idempotency_key"),
            created_by=fields.get("created_by"), body=fields.get("body"), title=fields.get("title"),
            created_at=fields.get("created_at", now), started_at=now - 30,
            completed_at=now if status == "done" else None)

    def create_task(self, conn, **kw):
        self.sched.point("board.create_task")
        key = kw.get("idempotency_key")
        for task_id, task in self.tasks.items():
            if key and task.idempotency_key == key and task.status != "archived":
                return task_id  # Hermes returns an existing non-archived card with the key
        task_id = f"t_{len(self.tasks) + 1}"
        self.add(task_id, "running", **kw)
        return task_id

    def get_task(self, conn, task_id):
        self.sched.point("board.get_task")
        return self.tasks.get(task_id)

    def latest_run(self, conn, task_id):
        return None

    def list_tasks(self, conn, include_archived=False, **kw):
        self.sched.point("board.list_tasks")
        return [t for t in self.tasks.values() if include_archived or t.status != "archived"]

    def archive_task(self, conn, task_id, **kw):
        self.sched.point("board.archive_task")
        task = self.tasks.get(task_id)
        if task is None or task.status == "archived":
            return False
        task.status = "archived"
        return True


class Interleavings:
    """One outcome, one set of actors, every order of their steps."""

    def __init__(self, *, counter, max_attempts, open_card=None, actors=("check_a", "check_b", "stop"),
                 approve=False, broken=False, queued=False):
        self.sched = Scheduler()
        self.board = Board(self.sched)
        self.home = Path(tempfile.mkdtemp(prefix="omh-interleave-"))
        self.counter = self.home / "counter"
        self.counter.write_text(str(counter))
        self.open_card, self.names, self.approve, self.broken = open_card, actors, approve, broken
        self.queued, self.printed = queued, []
        self.cron_created = False
        self.left_terminal = []
        self.stack = contextlib.ExitStack()
        self._patch()
        spec = {"metric": f"cat {self.counter.as_posix()}", "target": 10, "direction": "at_least", "hold": True,
                "work": [str(self.counter)], "max_attempts": max_attempts, "max_minutes": 30}
        self.card = po.card_for(self.home, "keep the counter at least 10", spec)
        self.pending = po._dir(self.home) / "pending" / (self.card["id"] + ".json")
        self.pending_text = self.pending.read_text(encoding="utf-8")
        self.path = po._dir(self.home) / (self.card["id"] + ".json")
        if not approve:
            po.approve(self.card, self.home)
            record = json.loads(self.path.read_text(encoding="utf-8"))
            if open_card:
                record["card"] = {"task": "t_0", "n": 1, "nonce": NONCE, "before": 4.0, "opened": time.time() - 60}
            record["job_id"] = "job1"
            if queued:
                record["outbox"] = QUEUED
            if broken:  # two failed checks already: either check's failure is the third
                record["failed_checks"] = 2
                self.counter.write_text("not a number")
            self.record_text = json.dumps(record, sort_keys=True)

    def close(self):
        self.stack.close()

    def _patch(self):
        sched, enter = self.sched, self.stack.enter_context
        kanban = types.SimpleNamespace(create_task=self.board.create_task, get_task=self.board.get_task,
                                       latest_run=self.board.latest_run, archive_task=self.board.archive_task,
                                       list_tasks=self.board.list_tasks)
        connect = types.SimpleNamespace(connect_closing=lambda *a, **k: contextlib.nullcontext(None))
        host = types.ModuleType("hermes_cli")
        host.kanban_db, host.kanban_db_connect = kanban, connect
        enter(patch_module_stubs({"hermes_cli": host, "hermes_cli.kanban_db": kanban,
                                  "hermes_cli.kanban_db_connect": connect}))
        enter(mock.patch.object(bg, "outcome_limits", create=True, return_value={"minutes": 10}))
        enter(mock.patch.object(po, "measure", lambda script, timeout=60: float(self.counter.read_text())))

        def cron(**kw):
            sched.point("cron." + kw["action"])
            if kw["action"] == "create":
                self.cron_created = True
            return {"success": True, "job_id": "job1"}
        enter(mock.patch.object(po, "_cron", cron))
        real_save = po._save

        def save(path, record, *args, **kw):
            sched.point("record.save")
            before = json.loads(Path(path).read_text(encoding="utf-8")) if Path(path).is_file() else {}
            out = real_save(path, record, *args, **kw)
            after = json.loads(Path(path).read_text(encoding="utf-8"))
            if before.get("state") in TERMINAL and after.get("state") != before["state"]:
                self.left_terminal.append(f"{before['state']} -> {after.get('state')}")
            return out
        enter(mock.patch.object(po, "_save", save))
        real_locked = getattr(po, "_locked", None)
        if real_locked is not None:
            @contextlib.contextmanager
            def locked(*args, **kw):
                sched.point("record.lock")
                with real_locked(*args, **kw) as held:
                    sched.local.locked = getattr(sched.local, "locked", 0) + 1
                    try:
                        yield held
                    finally:
                        sched.local.locked -= 1
            enter(mock.patch.object(po, "_locked", locked))

    def reset(self):
        self.board.tasks.clear()
        self.cron_created, self.left_terminal, self.printed = False, [], []
        marker = getattr(po, "_marker", None)  # the person's stop marker from the previous order (absent on main)
        if marker:
            marker(self.path).unlink(missing_ok=True)
        if self.open_card:
            self.board.add("t_0", self.open_card, idempotency_key=f"omh-outcome-{self.card['id']}-1-{NONCE}",
                           created_by="omh-outcome", body=f"attempt (OMH outcome attempt {NONCE})",
                           created_at=int(time.time()) - 60)
        if self.approve:
            self.path.unlink(missing_ok=True)
            self.pending.parent.mkdir(parents=True, exist_ok=True)
            self.pending.write_text(self.pending_text, encoding="utf-8")
        else:
            self.path.write_text(self.record_text, encoding="utf-8")

    def actors(self):
        out = {}
        for name in self.names:
            if name.startswith("check") and self.queued:
                out[name] = self.check_and_hand_back
            elif name.startswith("check"):
                out[name] = lambda: po.cron_tick(str(self.path))
            elif name == "late":  # the stalled tick that printed A hands it back now
                out[name] = lambda: po.handed_over(self.path, QUEUED[0]["id"])
            elif name == "stop":
                out[name] = lambda: po.stop_outcome(self.home, self.card["id"])
            else:
                out[name] = lambda: po.decide(self.home, self.card["id"], "approve", deliver="local")
        return out

    def check_and_hand_back(self):
        """What the cron script does: tick, print the message, hand back the id it printed."""
        out = po.cron_tick(str(self.path), hand_back=True)
        if out.get("message"):
            self.printed.append(out["message"])
            po.handed_over(self.path, out["sent"])
        return out

    def enabled(self, name):
        # a scheduled check exists only once the approval registered its cron job
        return not (self.approve and name.startswith("check") and not self.cron_created)

    def run(self, prefix, lenient=False):
        """Replay `prefix`, then take the first runnable actor at every later step. `lenient`: a prefix pick whose
        actor is not runnable is skipped (a schedule recorded on another tree, whose actors take other steps)."""
        self.reset()
        cursor = [0]

        def choose(i, runnable):
            while cursor[0] < len(prefix):
                pick = prefix[cursor[0]]
                cursor[0] += 1
                if pick in runnable:
                    return pick
                if not lenient:
                    raise AssertionError(f"replay diverged at step {i}: {pick} not in {runnable}")
            return runnable[0]
        trace, results, errors = self.sched.run(self.actors(), self.enabled, choose)
        return trace, self.violations(results, errors)

    def violations(self, results, errors):
        bad = [f"crash in {name}: {type(error).__name__}: {error}" for name, error in errors.items()]
        record = json.loads(self.path.read_text(encoding="utf-8"))
        state, settled = record["state"], [s.get("task") for s in record.get("settled", [])]
        current = (record.get("card") or {}).get("task")
        if "stop" in results and state not in TERMINAL:
            bad.append(f"stop lost: state {state} after the stop")
        bad += [f"left a terminal state: {move}" for move in self.left_terminal]
        if record["attempts"] > record["max_attempts"] or len(self.board.tasks) > record["max_attempts"]:
            bad.append(f"over the limit: {record['attempts']} counted, {len(self.board.tasks)} cards, "
                       f"max {record['max_attempts']}")
        if len(settled) != len(set(settled)) or record["attempts"] != len(settled):
            bad.append(f"counted wrong: attempts {record['attempts']}, settled {settled}")
        messages = [out.get("message") for out in results.values() if isinstance(out, dict) and out.get("message")]
        broken = self.broken  # the third failure in a row: its sentence is outside the wake cap
        if self.queued:
            waiting = [entry.get("text") for entry in record.get("outbox") or []]
            bad += [f"message lost: {text}" for text in ("B", "C") if text not in self.printed + waiting]
            if "C" in self.printed and "B" not in self.printed[:self.printed.index("C")]:
                bad.append(f"order: sent {self.printed}")
        elif len(messages) > 1 or len(messages) > len(record.get("wakes", [])) + broken:
            bad.append(f"{len(messages)} messages for {len(record.get('wakes', []))} recorded wakes")
        if broken and "stop" not in results and len(messages) != 1:
            bad.append(f"broken check said {len(messages)} times: the third failure in a row is said once")
        for task_id, task in self.board.tasks.items():
            if task.status == "archived":
                continue
            ours = task_id == current or task_id in settled
            if not ours:
                bad.append(f"orphan card {task_id} ({task.status})")
            elif task.status == "running" and (state != "active" or task_id != current):
                bad.append(f"card {task_id} still running with the outcome {state}")
        if self.approve and record.get("job_id") != "job1":
            bad.append(f"approval lost its job id: {record.get('job_id')!r}")
        return bad

    def explore(self, root=(), state=None, budget=None):
        """Every order that starts with `root` once: run a prefix, then branch at each later step on every other
        runnable actor. The union over every first step is every order (`firsts`).

        `state`: a JSON file the depth-first stack, the counts and the broken orders are saved to every 200 orders
        and at the end, and resumed from when it exists, so a cut-off loses at most 200 orders. `budget`: seconds,
        after which the run saves and returns with `self.done` False. Returns (orders, broken)."""
        saved = json.loads(Path(state).read_text()) if state and Path(state).is_file() else None
        stack, orders, broken = (saved["stack"], saved["orders"], [tuple(b) for b in saved["broken"]]) if saved \
            else ([list(root)], 0, [])
        began = time.monotonic()

        def save():
            if state:
                Path(state).write_text(json.dumps({"root": list(root), "orders": orders, "broken": broken,
                                                   "stack": stack, "done": not stack}))
        while stack:
            prefix = stack.pop()
            trace, bad = self.run(prefix)
            orders += 1
            chosen = [pick for pick, _ in trace]
            for i in range(len(prefix), len(trace)):
                stack.extend(chosen[:i] + [alt] for alt in trace[i][1] if alt != chosen[i])
            if bad:
                broken.append((chosen, bad))
            if orders % 200 == 0:
                save()
                if budget and time.monotonic() - began > budget:
                    break
        save()
        self.done = not stack
        return orders, broken

    def firsts(self):
        """The actors that can take the first step: one exploration root each, so they can run as separate jobs."""
        return [name for name in self.names if self.enabled(name)]


SCENARIOS = {
    # drift, no attempt open: two checks may both open one; stop must hold and leave no running card
    "drift": dict(counter=4, max_attempts=2),
    # attempt 1 finished better (4 -> 6): both checks may settle it; one count, then at most attempt 2
    "settle_better": dict(counter=6, max_attempts=2, open_card="done"),
    # attempt 1 finished worse (4 -> 2): one pause, one message
    "settle_worse": dict(counter=2, max_attempts=2, open_card="done"),
    # the last allowed attempt finished: budget_out is final, nothing reopens it
    "settle_last": dict(counter=6, max_attempts=1, open_card="done"),
    # attempt 1 still running when the person says stop
    "running": dict(counter=4, max_attempts=2, open_card="running"),
    # the approval and the first check
    "approve": dict(counter=4, max_attempts=2, actors=("approve", "check_a"), approve=True),
    # the measurement keeps failing (two failures so far): either check's failure is the third, said once
    "broken": dict(counter=12, max_attempts=2, broken=True, actors=("check_a", "check_b")),
    # the same while the person says stop: the stop holds and nothing is said after it
    "broken_stop": dict(counter=12, max_attempts=2, broken=True),
    # three waiting messages, the first printed by a stalled tick whose hand-over comes late; stop may land too
    "queued": dict(counter=12, max_attempts=2, queued=True, actors=("check_a", "check_b", "late", "stop")),
    # the same while the value drifts, so a check may open an attempt card as the stop lands (too many orders to run
    # whole: random_orders.py samples it)
    "queued_drift": dict(counter=4, max_attempts=2, queued=True, actors=("check_a", "check_b", "late", "stop")),
}


def explore(name, first=None, state=None, budget=None):
    """Every order of scenario `name`, or only those whose first step is `first` (one job per first step)."""
    scenario = Interleavings(**SCENARIOS[name])
    try:
        roots = [first] if first else scenario.firsts()
        orders, broken = 0, []
        for root in roots:
            more, bad = scenario.explore([root], state=state, budget=budget)
            orders, broken = orders + more, broken + bad
        return orders, broken
    finally:
        scenario.close()


def replay(name, orders):
    """Run each recorded order of scenario `name`; returns the broken ones."""
    scenario = Interleavings(**SCENARIOS[name])
    try:
        return [(order, bad) for order in orders for _, bad in [scenario.run(order, lenient=True)] if bad]
    finally:
        scenario.close()


# The drift scenario (two checks and a stop with no attempt open) has hundreds of thousands of orders on the
# fixed branch (Knuth estimate, heavy-tailed; every order runs in research/release/evidence/F1-stop-race/),
# too many for the suite. The suite
# replays these fixed orders instead: one per failure kind on origin/main, each the first order of that kind in the
# depth-first walk of the main tree, plus the stop_race.py order (a check measures while the person says stop).
# On the branch every actor takes other steps (locks, the reserve-then-create card), so a pick whose actor is not
# runnable is skipped (`lenient`): the order of the actors' turns is what is replayed.
DRIFT_ORDERS = json.loads(Path(__file__).with_name("persistent_outcome_drift_orders.json").read_text())


class StopWinsInEveryOrder(unittest.TestCase):
    """Every order of the core scenarios, one test per scenario and first step; drift through DRIFT_ORDERS."""

    def check(self, name, first):
        orders, broken = explore(name, first)
        self.assertGreater(orders, 0)
        self.assertEqual(broken, [], f"{name} from {first}: {len(broken)} of {orders} orders break; "
                                     f"first: {broken[:1]}")

    def test_drift_in_every_order_that_breaks_on_main(self):
        self.assertGreaterEqual(len(DRIFT_ORDERS["orders"]), 5)
        broken = replay("drift", DRIFT_ORDERS["orders"])
        self.assertEqual(broken, [], f"{len(broken)} of {len(DRIFT_ORDERS['orders'])} drift orders break; "
                                     f"first: {broken[:1]}")

    def test_every_scenario_and_first_step_has_its_test(self):
        """Written out, because CI's shard planner reads test names without running the module."""
        wanted = {f"test_{name}_from_{first}" for name, spec in SCENARIOS.items()
                  # drift runs through DRIFT_ORDERS above; the queued scenarios run in the evidence run
                  if name not in ("drift", "queued", "queued_drift")
                  for first in spec.get("actors", ("check_a", "check_b", "stop"))
                  # no check runs before the approval registered its job
                  if not (spec.get("approve") and first.startswith("check"))}
        self.assertEqual(wanted, {name for name in dir(self) if name.startswith("test_") and "_from_" in name})

    def test_settle_better_from_check_a(self):
        self.check("settle_better", "check_a")

    def test_settle_better_from_check_b(self):
        self.check("settle_better", "check_b")

    def test_settle_better_from_stop(self):
        self.check("settle_better", "stop")

    def test_settle_worse_from_check_a(self):
        self.check("settle_worse", "check_a")

    def test_settle_worse_from_check_b(self):
        self.check("settle_worse", "check_b")

    def test_settle_worse_from_stop(self):
        self.check("settle_worse", "stop")

    def test_settle_last_from_check_a(self):
        self.check("settle_last", "check_a")

    def test_settle_last_from_check_b(self):
        self.check("settle_last", "check_b")

    def test_settle_last_from_stop(self):
        self.check("settle_last", "stop")

    def test_running_from_check_a(self):
        self.check("running", "check_a")

    def test_running_from_check_b(self):
        self.check("running", "check_b")

    def test_running_from_stop(self):
        self.check("running", "stop")

    def test_approve_from_approve(self):
        self.check("approve", "approve")

    def test_broken_from_check_a(self):
        self.check("broken", "check_a")

    def test_broken_from_check_b(self):
        self.check("broken", "check_b")

    def test_broken_stop_from_check_a(self):
        self.check("broken_stop", "check_a")

    def test_broken_stop_from_check_b(self):
        self.check("broken_stop", "check_b")

    def test_broken_stop_from_stop(self):
        self.check("broken_stop", "stop")


if __name__ == "__main__":
    import argparse
    import collections
    parser = argparse.ArgumentParser(description="Run every order of the named scenarios (name or name:first).")
    parser.add_argument("scenarios", nargs="*")
    parser.add_argument("--state", help="resume file: progress is saved every 200 orders")
    parser.add_argument("--budget", type=float, help="seconds before saving and stopping")
    parser.add_argument("--record", help="write the first broken order of each failure kind here (JSON)")
    args = parser.parse_args()
    total = total_broken = 0
    firsts = {}
    for arg in (args.scenarios or SCENARIOS):
        name, _, first = arg.partition(":")
        started = time.monotonic()
        orders, broken = explore(name, first or None, state=args.state, budget=args.budget)
        total, total_broken = total + orders, total_broken + len(broken)
        kinds = collections.Counter()
        for order, bad in broken:
            for violation in bad:
                kind = violation.split(":")[0].split(" t_")[0]
                kinds[kind] += 1
                firsts.setdefault(kind, order)
        print(f"{arg}: {orders} orders, {len(broken)} break ({time.monotonic() - started:.1f}s) {dict(kinds)}")
        if broken:
            print("  e.g.", broken[0][0], broken[0][1])
    if args.record:
        Path(args.record).write_text(json.dumps({"kinds": firsts}, indent=1))
    print(f"TOTAL: {total} orders, {total_broken} break")
