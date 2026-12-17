"""Hermes-native probes using the shipped stores in disposable profiles.

Inputs and observations are a closed vocabulary. Nothing dispatches a child,
changes process-wide paths, imports the test suite, or opens a live profile.
A restart here means a fresh read of the persisted record, not a live gateway.
"""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
from random import Random
import sqlite3
from tempfile import TemporaryDirectory

from ..plugin_bundle.omh import dag_run as dag
from ..plugin_bundle.omh import todo_store, work_resume
from .self_check_profile_scenarios import cron_delivery, memory_reopen

_EXPECTED = {
    "resume-legacy": "found",
    "resume-normalized": "found",
    "resume-isolation": "isolated",
    "dag-recovery": "bounded-reoffer",
    "dag-confirmation": "confirmed-once",
    "dag-order": "order-preserved",
    "memory-reopen": "approved-only",
    "cron-delivery": "delivery-distinct",
}
SCENARIO_RULES = tuple(_EXPECTED)

# Both the clock supplied to the reader and the fixture timestamps are fixed.
_NOW = 1_735_689_600.0
_ITEMS = [{"state": "done", "text": "Count"}, {"state": "active", "text": "Check"}]


def _row(rule: str, actual: str, steps: list[str]) -> dict:
    expected = _EXPECTED[rule]
    status = "passed" if actual == expected else "failed"
    if actual == "storage-unavailable":
        status = "unobserved"
    return dict(rule=rule, expected=expected, actual=actual, steps=steps, status=status)


def _resume(root: Path, rule: str) -> dict:
    """Exercise both sides of #3725 and fail closed for non-person sessions."""
    home, host = root / "omh", root / "hermes"
    host.mkdir()
    plan = todo_store.build_todo_record("Count", _ITEMS, source="self-check", session_ref="prior")
    plan["updated_at"] = "2025-01-01T00:00:00Z"
    todo_store.write_todo(home, plan)
    steps = ["write-plan"]
    with closing(sqlite3.connect(host / "state.db")) as db:
        db.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, started_at REAL, "
                   "model_config TEXT, hidden INTEGER, archived INTEGER)")
        db.executemany("INSERT INTO sessions (id, source, started_at) VALUES (?, ?, ?)",
                       [("prior", "tui", _NOW), ("caller", "desktop", _NOW)])
        if rule == "resume-legacy":
            variants = [("legacy", "tui", "desktop")]
        else:
            db.execute("ALTER TABLE sessions ADD COLUMN created_source TEXT")
            db.execute("UPDATE sessions SET created_source=source")
            steps.append("add-origin")
            variants = [
                ("normalize-prior", "local", "desktop"),
                ("normalize-caller", "tui", "local"),
                ("normalize-both", "local", "local"),
                ("restore", "tui", "desktop"),
            ]
        if rule == "resume-isolation":
            # Normalize only the side under test. A host unable to resolve
            # a valid normalized caller must not mask leakage from a prior row.
            variants = [(kind, "tui", "local") if kind.endswith("-caller") else (kind, "local", "desktop")
                        for kind in (
                            "unknown-caller", "automated-caller", "unknown-prior", "automated-prior",
                            "delegated-caller", "delegated-prior", "hidden-prior", "archived-prior", "other-profile",
                        )]
        for kind, prior, caller in variants:
            steps.append(kind)
            db.executemany("UPDATE sessions SET source=? WHERE id=?", [(prior, "prior"), (caller, "caller")])
            if rule == "resume-isolation":
                db.execute("UPDATE sessions SET created_source=CASE id WHEN 'prior' THEN 'tui' ELSE 'desktop' END, "
                           "model_config=NULL, hidden=0, archived=0")
                if kind.startswith(("unknown-", "automated-")):
                    db.execute("UPDATE sessions SET created_source=? WHERE id=?",
                               (None if kind.startswith("unknown-") else "cron", kind.split("-")[1]))
                elif kind.startswith("delegated-"):
                    db.execute("UPDATE sessions SET model_config=? WHERE id=?",
                               ('{"_delegate_from":"parent"}', kind.split("-")[1]))
                elif kind == "other-profile":
                    db.execute("DELETE FROM sessions WHERE id='prior'")
                elif kind == "hidden-prior":
                    db.execute("UPDATE sessions SET hidden=1 WHERE id='prior'")
                else:
                    db.execute("UPDATE sessions SET archived=1 WHERE id='prior'")
            db.commit()
            result = work_resume.read_work_resume(home, host, "caller", now=_NOW)
            status = result.get("status")
            work = result.get("work")
            if status == "store_unavailable":
                return _row(rule, "storage-unavailable", steps)
            if rule == "resume-isolation":
                denied = "unlinked_surface" if kind.endswith("-caller") else "none"
                if status != denied or work != []:
                    return _row(rule, "work-exposed" if work else "unexpected-status", steps)
            elif status != "found":
                actual = {"none": "none", "unlinked_surface": "unlinked-surface"}.get(status, "unexpected-status")
                return _row(rule, actual, steps)
            elif (not isinstance(work, list) or len(work) != 1 or work[0].get("surface") != "tui"
                  or (work[0].get("plan") or {}).get("items") != _ITEMS):
                return _row(rule, "plan-mismatch", steps)
    return _row(rule, _EXPECTED[rule], steps)


def _graph(*, parallel: bool = False) -> dict:
    nodes = [
        dict(id=name, label=name, category="quick", role="verify" if name == "check" else "build",
             depends_on=["left", "right"] if name == "check" else [],
             prompt="TASK: count\nDELIVERABLE: a count\nSCOPE: fixture\nVERIFY: check count\nSTOP WHEN: counted")
        for name in (("left", "right", "check") if parallel else ("left",))
    ]
    return dag.new_record("session", "probe", "", "", nodes, _NOW)


def _reload(root: Path, record: dict) -> dict | None:
    path = dag.record_path(root, "session", "probe")
    path.parent.mkdir(parents=True, exist_ok=True)
    dag.write_run(path, record)
    return dag.read_run(path)


def _accept(record: dict, name: str, output: Path, now: float) -> str:
    try:
        return dag.settle(record, dag.derive(record, [], now), name, "accepted", "", False,
                          read_handoff=lambda: (output.is_file(), ""), now=now)
    except dag.DagRefusal as exc:
        return {"node_not_out": "already-closed", "handoff_missing": "missing"}.get(exc.reason, "refused")


def _restart(root: Path, rule: str) -> dict:
    """A file is not acceptance. A confirmed node must never be offered again."""
    record = _graph()
    dag.hand_out(record["nodes"][0], "ready", _NOW)
    steps = ["hand-out"]
    output = dag.handoff_path(root, "session", "probe", "left")
    output.parent.mkdir(parents=True)
    if rule == "dag-confirmation":
        steps.append("accept-without-result")
        if _accept(record, "left", output, _NOW) != "missing":
            return _row(rule, "missing-check-broken", steps)
        steps.extend(["write-result", "accept"])
        output.write_text("counted", encoding="utf-8")
        if _accept(record, "left", output, _NOW) != "accepted":
            return _row(rule, "not-accepted", steps)

    # Simulate the ledger marking the child lost at restart. A fresh lost
    # child after each re-offer exercises the actual per-attempt recovery cap.
    for retry in range(dag.MAX_LOST_REOFFERS + 1):
        now = _NOW + retry + 1
        steps.append("restart-lost")
        record = _reload(root, record)
        if record is None:
            return _row(rule, "record-lost", steps)
        child = {"started_at": now - 1, "lost": True, "dag": {"run": "probe", "node": "left"}}
        derived = dag.derive(record, [child], now)
        offered = dag.offerable(record, derived, now)
        if rule == "dag-confirmation":
            if offered or dag.run_state(record, derived) != "done":
                return _row(rule, "confirmation-lost", steps)
            steps.append("repeat-accept")
            if _accept(record, "left", output, now) != "already-closed":
                return _row(rule, "duplicate-accept", steps)
            break
        if derived["left"]["state"] != "handed_out" or len(record["nodes"][0]["attempts"]) != 1:
            return _row(rule, "attempt-changed", steps)
        if retry == dag.MAX_LOST_REOFFERS:
            if offered or dag.lost_for_good(record, derived) != ["left"]:
                return _row(rule, "unbounded-reoffer", steps)
            break
        if offered != ["left"]:
            return _row(rule, "recovery-blocked", steps)
        steps.append("reoffer")
        dag.hand_out(record["nodes"][0], "handed_out", now, lost=True)
        if retry == 0:
            steps.append("write-result")
            output.write_text("counted", encoding="utf-8")
    return _row(rule, _EXPECTED[rule], steps)


def _play(root: Path, steps: list[str]) -> str:
    """Independent oracle: only unconfirmed siblings are ready, then their join."""
    record = _graph(parallel=True)
    pending = {"left", "right"}
    paused = False
    for index, step in enumerate(steps):
        now = _NOW + index
        if step == "reload":
            record = _reload(root, record)
            if record is None:
                return "record-lost"
        elif step == "pause":
            dag.pause(record, [], now)
            paused = True
        elif step == "resume":
            if not paused:
                return "invalid-trace"
            dag.resume(record, [], now)
            paused = False
        elif step in ("left", "right"):
            if paused or step not in pending:
                return "invalid-trace"
            node = next(n for n in record["nodes"] if n["id"] == step)
            dag.hand_out(node, "ready", now)
            output = dag.handoff_path(root, "session", "probe", step)
            output.parent.mkdir(exist_ok=True, parents=True)
            output.write_text("counted", encoding="utf-8")
            if _accept(record, step, output, now) != "accepted":
                return "not-accepted"
            pending.remove(step)
        derived = dag.derive(record, [], now)
        offers = dag.offerable(record, derived, now)
        expected = [] if paused else sorted(pending or {"check"})
        if sorted(offers) != expected:
            return "offered-while-paused" if paused else "wrong-ready-set"
    return "order-preserved"


def _orders(root: Path, seed: int, trials: int) -> dict:
    def replay(sequence: list[str]) -> str:
        # A stale result file from a previous trial may never satisfy the next.
        with TemporaryDirectory(dir=root) as scratch:
            return _play(Path(scratch), sequence)

    rng = Random(seed)
    expected = _EXPECTED["dag-order"]
    for _ in range(trials):
        steps = ["left", "right", "reload", "observe", "reload"]
        rng.shuffle(steps)
        start = rng.randrange(len(steps) + 1)
        steps[start:start] = ["pause", *rng.choices(["observe", "reload"], k=rng.randrange(4)), "resume"]
        actual = replay(steps)
        if actual != expected:
            # Keep only a replay which exhibits the *same* violation.
            while True:
                for index in range(len(steps)):
                    shorter = steps[:index] + steps[index + 1:]
                    if replay(shorter) == actual:
                        steps = shorter
                        break
                else:
                    return _row("dag-order", actual, steps)
    return _row("dag-order", expected, steps)


def check_bounds(seed: int, trials: int) -> None:
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError("Expected a 32-bit unsigned seed")
    if type(trials) is not int or not 1 <= trials <= 256:
        raise ValueError("Expected 1 to 256 trials")


def run_scenarios(*, seed: int, trials: int) -> list[dict]:
    """One summary per rule. Replay an order failure with the same seed and trial budget."""
    check_bounds(seed, trials)
    rows = []
    for rule in SCENARIO_RULES:
        try:
            with TemporaryDirectory(prefix="omh-self-check-") as directory:
                root = Path(directory)
                if rule == "memory-reopen":
                    row = _row(rule, *memory_reopen(root))
                elif rule == "cron-delivery":
                    row = _row(rule, *cron_delivery(root))
                elif rule == "dag-order":
                    row = _orders(root, seed, trials)
                elif rule.startswith("resume-"):
                    row = _resume(root, rule)
                else:
                    row = _restart(root, rule)
        except (OSError, sqlite3.Error, todo_store.TodoStoreError):
            row = _row(rule, "storage-unavailable", ["prepare"])
        except (dag.DagRefusal, ValueError, TypeError, KeyError, IndexError, AttributeError, RuntimeError):
            row = _row(rule, "unexpected-result", ["execute"])
        rows.append(row)
    return rows
