"""Unit tests for deterministic Places initiatives and the fenced event-driven PlacesReader."""

from __future__ import annotations

from _assertions import assert_attributes
from _test_temp_root import temporary_root
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from typing import Any

from omh.tui.places_initiatives import (
    InitiativeCard,
    InitiativePreferenceStore,
    RecoverySignal,
    UnstructuredReport,
    UrgencyTier,
    active_initiatives,
    durable_card_key,
    mute_rule_key,
    places_counts,
    preferences_path,
    project_initiatives,
    rank_ctrl_s_landing,
    read_visits,
    scoped_card_id,
    visits_path,
    write_visits,
)
from omh.tui.places_reader import (
    PlacesReader,
    PlacesSnapshot,
    is_rpc_fallback_error,
)
from omh.tui.places_store import (
    ExecutionRecord,
    InboxEntry,
    InboxProjection,
    IncidentRecord,
    SignalsProjection,
    SourceState,
    SuggestionRecord,
    WatchSignalRecord,
)


def _saved(path: Path) -> tuple[dict[str, float], frozenset[str]]:
    store = InitiativePreferenceStore()
    store.sync(path)
    return store.snapshot()


def _incident(seen_at: float | None, state: str = "detected") -> SignalsProjection:
    record = IncidentRecord("i", "nightly", "sig", state, "script", seen_at, seen_at, "boom")
    return SignalsProjection(incidents=(record,), source_states=(SourceState("cron_incidents", "ok"),))


def _create_state_db(home: Path, *, rows: list[tuple[str, str, str, float, str]] | None = None) -> Path:
    db_path = home / "state.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY,
                model_config TEXT,
                started_at REAL,
                ended_at REAL,
                last_activity_at REAL,
                last_read_at REAL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT,
                role TEXT,
                content TEXT,
                timestamp REAL
            )
            """
        )
        for sid, title, content, ts, marker in rows or ():
            model_config = json.dumps(
                {
                    marker: {
                        "job_id": f"job-{sid}",
                        "job_name": title,
                        "preview": content,
                        "delivered_at": ts,
                    }
                }
            )
            conn.execute(
                "INSERT INTO sessions (id, model_config, started_at, ended_at, last_activity_at, last_read_at) VALUES (?, ?, ?, ?, ?, ?)",
                (sid, model_config, ts, ts, ts, 0.0),
            )
            conn.execute(
                "INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, ?, ?, ?)",
                (sid, "assistant", content, ts),
            )
        conn.commit()
    finally:
        conn.close()
    return db_path


def _release_recovery(commit_sha, recovered_at, connection_epoch):
    return RecoverySignal(
        source="cron_execution",
        job_id="release",
        commit_sha=commit_sha,
        recovered_at=recovered_at,
        profile="default",
        connection_epoch=connection_epoch,
        canonical_lineage="lin-1",
    )


def _project_recovery(base, commit_sha, recovered_at, epoch):
    return project_initiatives(
        previous=base, recoveries=(_release_recovery(commit_sha, recovered_at, epoch),)
    )


def _unread_entry(entry, session, job, *, title, timestamp, preview):
    return InboxEntry(
        id=entry,
        session_id=session,
        job_id=job,
        job_name=title,
        delivered_at=timestamp,
        preview=preview,
        unread=True,
        running=False,
    )


def _completed_sync(execution, delivery):
    return ExecutionRecord(
        execution_id=execution,
        job_id="sync",
        status="completed",
        source="cron",
        started_at=1750000250.0,
        ended_at=1750000300.0,
        delivery_outcome=delivery,
        commit_sha="sha-a",
    )


def _project_default(signals, previous, epoch, lineage):
    return project_initiatives(
        signals, previous=previous, profile="default", connection_epoch=epoch, canonical_lineage=lineage
    )


class TestPlacesInitiatives(unittest.TestCase):
    def test_deterministic_and_inert_replay(self) -> None:
        signals = SignalsProjection(
            watches=(
                WatchSignalRecord(
                    id="w1",
                    job_id="watch-ci",
                    job_name="CI Watch",
                    health="needs_action",
                    summary="Build failing on main",
                    last_run_at=1_750_000_100.0,
                ),
            ),
            incidents=(
                IncidentRecord(
                    id="inc-1",
                    job_id="nightly",
                    error_sig="sig-timeout",
                    state="detected",
                    failure_type="timeout",
                    first_seen_at=1_750_000_000.0,
                    last_seen_at=1_750_000_050.0,
                    error="Timed out after 60s",
                    commit_sha="abc123",
                ),
            ),
            executions=(
                ExecutionRecord(
                    execution_id="exec-1",
                    job_id="nightly",
                    status="failed",
                    source="cron",
                    started_at=1_750_000_040.0,
                    ended_at=1_750_000_050.0,
                    error="Exit code 1",
                    commit_sha="abc123",
                ),
            ),
            suggestions=(
                SuggestionRecord(
                    id="sug-1",
                    title="Retry failed job",
                    description="Rerun nightly once",
                    source="cron",
                    dedup_key="retry-nightly",
                    status="pending",
                    created_at=1_750_000_060.0,
                ),
            ),
            source_states=(
                SourceState(source="watches", status="ok"),
                SourceState(source="cron_incidents", status="ok"),
                SourceState(source="cron_executions", status="ok"),
                SourceState(source="cron_suggestions", status="ok"),
            ),
        )

        first = project_initiatives(
            signals,
            profile="default",
            connection_epoch="epoch-1",
            canonical_lineage="principal-1",
        )
        second = _project_default(signals, first, "epoch-1", "principal-1")
        third = _project_default(signals, second, "epoch-1", "principal-1")

        self.assertEqual(first, second)
        self.assertEqual(second, third)
        self.assertTrue(all(card.occurrences == 1 for card in third))
        self.assertEqual(len(third), 4)

    def test_cron_cards_are_titled_by_job_name_and_time_not_job_id(self) -> None:
        incidents = tuple(
            IncidentRecord(
                id=f"inc-{n}", job_id="287ccfaf17ea", error_sig=f"sig-{n}", state="detected",
                failure_type="agent", first_seen_at=at, last_seen_at=at, error="HTTP 429\ndetail",
            )
            for n, at in ((1, 1_750_000_100.0), (2, 1_750_086_500.0))
        )
        signals = SignalsProjection(
            incidents=incidents,
            executions=(ExecutionRecord(execution_id="e1", job_id="3607d5fd94e4", status="failed", source="cron",
                                        started_at=1_750_000_100.0, ended_at=None, error="boom"),),
            watches=(WatchSignalRecord(id="w", job_id="287ccfaf17ea", job_name="Mail monitor",
                                       health="healthy", summary=""),),
        )
        titles = [card.title for card in project_initiatives(signals, connection_epoch="e1")]
        self.assertEqual(len(set(titles)), 3)
        self.assertEqual(sum(t.startswith("Mail monitor · ") and t.endswith(" · HTTP 429") for t in titles), 2)
        self.assertEqual(sum(t.startswith("Unnamed cron job · ") for t in titles), 1)
        self.assertFalse([t for t in titles if "287ccfaf17ea" in t or "3607d5fd94e4" in t])

    def test_distinct_execution_ids_with_identical_error_never_collapse(self) -> None:
        signals = SignalsProjection(
            executions=(
                ExecutionRecord(
                    execution_id="exec-A",
                    job_id="deploy",
                    status="failed",
                    source="cron",
                    started_at=1_750_000_100.0,
                    ended_at=1_750_000_110.0,
                    error="same error body",
                ),
                ExecutionRecord(
                    execution_id="exec-B",
                    job_id="deploy",
                    status="failed",
                    source="cron",
                    started_at=1_750_000_100.0,
                    ended_at=1_750_000_110.0,
                    error="same error body",
                ),
            ),
            source_states=(SourceState(source="cron_executions", status="ok"),),
        )
        cards = project_initiatives(signals, profile="default", connection_epoch="e1", canonical_lineage="p1")
        self.assertEqual(len(cards), 2)
        self.assertEqual({c.execution_ids for c in cards}, {("exec-A",), ("exec-B",)})
        self.assertEqual(len({c.id for c in cards}), 2)

        # Same invariant for unstructured reports with identical raw text.
        reports = (
            UnstructuredReport(report_id="r1", source="ci", raw_text="same log", execution_id="ex-1", observed_at=1_750_000_100.0),
            UnstructuredReport(report_id="r2", source="ci", raw_text="same log", execution_id="ex-2", observed_at=1_750_000_100.0),
        )
        report_cards = project_initiatives(unstructured_reports=reports, profile="default", connection_epoch="e1", canonical_lineage="p1")
        self.assertEqual(len(report_cards), 2)
        self.assertEqual({c.execution_ids for c in report_cards}, {("ex-1",), ("ex-2",)})

    def test_repeat_incident_updates_one_card_in_place_and_rejects_older_overwrite(self) -> None:
        inc_t1 = IncidentRecord(
            id="inc-1",
            job_id="nightly",
            error_sig="sig-oom",
            state="detected",
            failure_type="oom",
            first_seen_at=1_750_000_100.0,
            last_seen_at=1_750_000_100.0,
            error="OOM at 100",
            commit_sha="sha-1",
        )
        inc_t2 = IncidentRecord(
            id="inc-1",
            job_id="nightly",
            error_sig="sig-oom",
            state="alerted",
            failure_type="oom",
            first_seen_at=1_750_000_100.0,
            last_seen_at=1_750_000_200.0,
            error="OOM at 200 (latest)",
            commit_sha="sha-1",
        )
        cards1 = project_initiatives(
            SignalsProjection(incidents=(inc_t1,), source_states=(SourceState(source="cron_incidents", status="ok"),)),
            connection_epoch="e1",
        )
        cards2 = project_initiatives(
            SignalsProjection(incidents=(inc_t2,), source_states=(SourceState(source="cron_incidents", status="ok"),)),
            previous=cards1,
            connection_epoch="e1",
        )
        self.assertEqual(len(cards2), 1)
        self.assertEqual(cards2[0].occurrences, 2)
        self.assertEqual(cards2[0].first_seen_at, 1_750_000_100.0)
        self.assertEqual(cards2[0].last_seen_at, 1_750_000_200.0)
        self.assertEqual(cards2[0].summary, "OOM at 200 (latest)")

        # Out-of-order replay of older inc_t1 must NOT overwrite newer summary or increment occurrences.
        cards3 = project_initiatives(
            SignalsProjection(incidents=(inc_t1,), source_states=(SourceState(source="cron_incidents", status="ok"),)),
            previous=cards2,
            connection_epoch="e1",
        )
        self.assertEqual(len(cards3), 1)
        self.assertEqual(cards3[0].occurrences, 2)
        self.assertEqual(cards3[0].summary, "OOM at 200 (latest)")
        self.assertEqual(cards3[0].last_seen_at, 1_750_000_200.0)

    def test_wrong_sha_missing_sha_and_stale_green_never_resolve(self) -> None:
        inc = IncidentRecord(
            id="inc-sha",
            job_id="release",
            error_sig="sig-build",
            state="detected",
            failure_type="build",
            first_seen_at=1_750_000_100.0,
            last_seen_at=1_750_000_200.0,
            error="Compile error",
            commit_sha="deadbeef",
        )
        signals = SignalsProjection(
            incidents=(inc,),
            source_states=(SourceState(source="cron_incidents", status="ok"),),
        )
        base = project_initiatives(signals, profile="default", connection_epoch="e1", canonical_lineage="lin-1")
        self.assertEqual(len(base), 1)
        self.assertEqual(base[0].status, "active")

        # 1. Wrong SHA
        wrong_sha = _project_recovery(base, "cafebabe", 1_750_000_300.0, "e1")
        self.assertEqual(wrong_sha[0].status, "active")

        # 2. Missing SHA on recovery when incident is pinned to a SHA
        missing_sha = _project_recovery(base, "", 1_750_000_300.0, "e1")
        self.assertEqual(missing_sha[0].status, "active")

        # 3. Stale green (matching SHA, but recovered_at < last_seen_at)
        stale_green = _project_recovery(base, "deadbeef", 1_750_000_199.0, "e1")
        self.assertEqual(stale_green[0].status, "active")

        # 4. Wrong scope (epoch or lineage or profile)
        wrong_epoch = _project_recovery(base, "deadbeef", 1_750_000_300.0, "e2")
        self.assertEqual(wrong_epoch[0].status, "active")

        # 5. Matching SHA, matching scope, newer timestamp -> resolves
        valid_recovery = _project_recovery(base, "deadbeef", 1_750_000_250.0, "e1")
        self.assertEqual(valid_recovery[0].status, "resolved")

        # Replaying same incident signal must NOT resurrect the resolved card.
        replayed = _project_default(signals, valid_recovery, "e1", "lin-1")
        self.assertEqual(replayed[0].status, "resolved")
        self.assertEqual(replayed[0].occurrences, 1)

    def test_clean_cron_execution_respects_sha_timestamp_and_delivery_outcome(self) -> None:
        failed = ExecutionRecord(
            execution_id="exec-fail",
            job_id="sync",
            status="failed",
            source="cron",
            started_at=1_750_000_100.0,
            ended_at=1_750_000_200.0,
            error="boom",
            commit_sha="sha-a",
        )
        # Wrong SHA clean run + stale clean run + failed-delivery "completed" run -> none resolve.
        not_resolving = SignalsProjection(
            executions=(
                failed,
                ExecutionRecord(
                    execution_id="exec-wrong-sha",
                    job_id="sync",
                    status="completed",
                    source="cron",
                    started_at=1_750_000_250.0,
                    ended_at=1_750_000_300.0,
                    commit_sha="sha-b",
                ),
                ExecutionRecord(
                    execution_id="exec-stale",
                    job_id="sync",
                    status="completed",
                    source="cron",
                    started_at=1_750_000_050.0,
                    ended_at=1_750_000_150.0,
                    commit_sha="sha-a",
                ),
                _completed_sync("exec-bad-delivery", "FAILED"),
            ),
            source_states=(SourceState(source="cron_executions", status="ok"),),
        )
        cards = project_initiatives(not_resolving)
        fail_cards = [c for c in cards if c.execution_ids == ("exec-fail",)]
        self.assertEqual(len(fail_cards), 1)
        self.assertEqual(fail_cards[0].status, "active")

        # Matching SHA + later clean run resolves exec-fail.
        resolving = SignalsProjection(
            executions=(
                failed,
                _completed_sync("exec-green", "delivered"),
            ),
            source_states=(SourceState(source="cron_executions", status="ok"),),
        )
        resolved = project_initiatives(resolving)
        self.assertEqual(len(resolved), 1)
        self.assertEqual(resolved[0].status, "resolved")

    def test_unstructured_report_has_no_invented_diagnosis_and_strips_hostile_text(self) -> None:
        report = UnstructuredReport(
            report_id="rep-42",
            source="github_actions",
            raw_text="\x1b[31mERROR\x1b[0m\u202e raw stderr line\nsecond line",
            execution_id="run-99",
            observed_at=1_750_000_500.0,
            profile="work",
        )
        cards = project_initiatives(
            unstructured_reports=(
                report,
                UnstructuredReport(report_id="", source="ci", raw_text="missing ids"),
            ),
            profile="default",
            connection_epoch="e1",
        )
        self.assertEqual(len(cards), 1)
        card = cards[0]
        self.assertFalse(card.structured_diagnosis)
        assert_attributes(self, card, commit_sha="", attribution="github_actions/work/run-99")
        self.assertEqual(card.summary, "ERROR raw stderr line\nsecond line")
        self.assertNotIn("\x1b", card.summary)
        self.assertNotIn("\u202e", card.summary)

    def test_late_and_concurrent_visits_preserve_the_latest_time_of_each_place(self) -> None:
        from concurrent.futures import ThreadPoolExecutor

        with temporary_root() as root:
            path = visits_path(root / "work.json")
            sibling = root / "work.visits.json"
            sibling.write_text('{"muted_keys": ["mine"]}', encoding="utf-8")
            barrier = threading.Barrier(3)

            def record(place: str, at: float) -> None:
                barrier.wait(timeout=10)
                write_visits(path, {place: at})

            with ThreadPoolExecutor(max_workers=3) as pool:
                writes = [pool.submit(record, place, at) for place, at in (("signals", 4), ("signals", 7), ("inbox", 5))]
                for write in writes:
                    write.result()
            write_visits(path, {"signals": 3, "board": 9})
            self.assertEqual(read_visits(path), {"signals": 7, "inbox": 5, "board": 9})
            self.assertEqual(_saved(sibling)[1], {"mine"})

    def test_visits_refuse_bad_stamps_links_and_an_unsafe_lock(self) -> None:
        with temporary_root() as root:
            path = visits_path(root / "work.json")
            bad = {"board": True, "inbox": -1, "signals": 10**400, "bots": float("inf"),
                   "artifacts": float("nan"), "unknown": 123}
            path.write_text(json.dumps(bad), encoding="utf-8")
            self.assertEqual(read_visits(path), {})
            write_visits(path, {**bad, "inbox": 12})
            write_visits(path, {"inbox": time.time() + 3600, "bots": "99"})
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"inbox": 12})
            path.write_text('{"inbox": 7}' + " " * 4096, encoding="utf-8")
            self.assertEqual(read_visits(path), {})
            target = root / "target"
            path.rename(target)
            path.symlink_to(target)
            write_visits(path, {"signals": 20})
            self.assertTrue(path.is_symlink())
            path.unlink()
            sidecar = path.with_name(f".{path.name}.lock")
            sidecar.unlink()
            sidecar.symlink_to(target)
            write_visits(path, {"signals": 20})
            self.assertFalse(path.exists())
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"inbox": 7})

    def test_snoozes_ignore_bad_epochs_choose_the_latest_and_expire_at_the_deadline(self) -> None:
        now = int(time.time())
        (card,) = project_initiatives(_incident(now))
        key = durable_card_key(card)
        invalid = {"²", "9" * 5000, "9999999999", "NaN", "-1", str(now + 90000)}
        muted = {f"snooze:{stamp}:{key}" for stamp in invalid | {str(now - 10), str(now + 5), str(now + 20)}}
        for offset, expected in ((0, now + 20), (6, now + 20), (20, 0)):
            (projected,) = project_initiatives(previous=(card,), muted_keys=muted, now=now + offset)
            self.assertEqual(projected.snoozed_until, expected)
            self.assertEqual(projected.status, "dismissed" if expected else "active")
        store = InitiativePreferenceStore()
        for until in (True, now - 1, now + 90000, 10**400, float("nan"), float("inf")):
            self.assertFalse(store.snooze(key, until))
        self.assertEqual(store.snapshot()[1], set())

    def test_a_stale_wake_spares_newer_snoozes_and_dismissals(self) -> None:
        with temporary_root() as root:
            path = root / "work.json"
            first, second = InitiativePreferenceStore(), InitiativePreferenceStore()
            now = int(time.time())
            key = "incident:nightly"
            first.dismiss(key, now - 2)
            first.snooze(key, now + 600)
            self.assertTrue(first.save(path))
            second.sync(path)
            self.assertTrue(first.restore(key))
            second.dismiss(key, now - 1)
            second.snooze(key, now + 900)
            self.assertTrue(second.save(path))
            self.assertTrue(first.save(path))
            self.assertEqual(_saved(path), ({key: now - 1}, {f"snooze:{now + 900}:{key}"}))
            self.assertTrue(first.restore(key))
            self.assertTrue(first.save(path))
            self.assertEqual(_saved(path), ({}, set()))

    def test_preference_save_refuses_a_file_load_would_discard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "prefs.json"
            store = InitiativePreferenceStore()
            store.mute("kept")
            self.assertTrue(store.save(path))
            before = path.read_bytes()
            store.mute("x" * (256 * 1024))
            self.assertFalse(store.save(path))
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(sorted(path.parent.iterdir()), [path.with_name(".prefs.json.lock"), path])

    def test_two_open_tuis_add_to_each_others_choices_and_take_their_own_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tui" / "places-preferences" / "default.json"
            first, second = InitiativePreferenceStore(), InitiativePreferenceStore()
            for store in (first, second):
                store.sync(path)
            first.mute("rule-a")
            first.dismiss("card", 1_780_000_000.0)
            self.assertTrue(first.save(path))
            second.mute("rule-b")
            second.dismiss("card", 1_780_000_900.0)
            self.assertTrue(second.save(path))
            both = ({"card": 1_780_000_900.0}, frozenset({"rule-a", "rule-b"}))
            self.assertEqual(_saved(path), both)
            self.assertEqual(second.snapshot(), both)
            # The second takes the first's mute back. The first still remembers it, and must not write it again.
            self.assertTrue(second.unmute("rule-a"))
            self.assertTrue(second.save(path))
            first.mute("rule-c")
            self.assertTrue(first.save(path))
            self.assertEqual(_saved(path)[1], frozenset({"rule-b", "rule-c"}))
            self.assertEqual(first.snapshot(), _saved(path))

    def test_stores_saving_at_once_lose_no_choice(self) -> None:
        from unittest import mock

        patient = mock.patch("omh.tui.places_initiatives.PREFERENCES_LOCK_SECONDS", 60.0)
        with tempfile.TemporaryDirectory() as tmp, patient:
            path = Path(tmp) / "default.json"
            stores = [InitiativePreferenceStore() for _ in range(4)]

            def work(number: int) -> None:
                for step in range(5):
                    stores[number].mute(f"{number}-{step}")
                    self.assertTrue(stores[number].save(path))

            threads = [threading.Thread(target=work, args=(number,)) for number in range(len(stores))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(_saved(path)[1], {f"{number}-{step}" for number in range(4) for step in range(5)})

    def test_an_unreadable_preference_file_is_kept_before_it_is_replaced(self) -> None:
        for damaged in (b"{mine, half written", b"[]", b"\xff\xfe", b'{"muted_keys": ["' + b"x" * (256 * 1024) + b'"]}'):
            with self.subTest(damaged=damaged[:20]), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "default.json"
                store = InitiativePreferenceStore()
                store.mute("before")
                self.assertTrue(store.save(path))
                path.write_bytes(damaged)
                store.sync(path)
                store.mute("after")
                self.assertTrue(store.save(path))
                self.assertEqual(_saved(path)[1], {"before", "after"})
                kept = [p for p in path.parent.iterdir() if ".unreadable." in p.name]
                self.assertEqual([p.read_bytes() for p in kept], [damaged])
                # Damaged again: the newest copy alone stays, and another profile's is not this one's to remove.
                other = path.with_name("default.json.unreadable.1.0123456789ab.json")
                other.write_text("{}", encoding="utf-8")
                path.write_bytes(b"{damaged again")
                store.mute("later")
                self.assertTrue(store.save(path))
                kept = [p for p in path.parent.iterdir() if ".unreadable." in p.name and p != other]
                self.assertEqual([p.read_bytes() for p in kept], [b"{damaged again"])
                self.assertTrue(other.exists())

    @unittest.skipUnless(hasattr(os, "mkfifo"), "named pipes")
    def test_a_named_pipe_in_place_of_the_preferences_or_lock_does_not_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "default.json"
            store = InitiativePreferenceStore()
            store.mute("rule")
            for pipe in (path, path.with_name(".default.json.lock")):
                pipe.unlink(missing_ok=True)
                os.mkfifo(pipe)
                saved: list[bool] = []
                worker = threading.Thread(target=lambda: (store.sync(path), saved.append(store.save(path))), daemon=True)
                worker.start()
                worker.join(3)
                self.assertEqual(saved, [False])
                self.assertEqual(store.snapshot(), ({}, frozenset({"rule"})))
                pipe.unlink()

    def test_a_dismissal_hides_one_occurrence_and_a_mute_all_of_them(self) -> None:
        def status(signals: SignalsProjection, **preferences: Any) -> list[str]:
            return [card.status for card in project_initiatives(signals, **preferences)]

        (card,) = project_initiatives(_incident(1_780_000_000.0))
        store = InitiativePreferenceStore()
        store.dismiss(durable_card_key(card), card.last_seen_at)
        dismissed = store.snapshot()[0]
        self.assertEqual(status(_incident(1_780_000_000.0), dismissed=dismissed), ["dismissed"])
        self.assertEqual(status(_incident(1_780_003_600.0), dismissed=dismissed), ["active"])
        (untimed,) = project_initiatives(_incident(None))
        store.dismiss(durable_card_key(untimed), untimed.last_seen_at)
        self.assertEqual(status(_incident(None), dismissed=store.snapshot()[0]), ["dismissed"])
        store.mute(mute_rule_key(card))
        self.assertEqual(status(_incident(1_780_003_600.0), muted_keys=store.snapshot()[1]), ["muted"])

    def test_only_a_run_that_waits_on_someone_is_a_waiting_signal(self) -> None:
        # The counts `desktop_runs._summary` sends: `waiting` is every node whose turn has not come.
        def urgencies(state: str, **counts: int) -> list[int]:
            run = {"run": "r1", "title": "Run", "state": state, "updated": 1_780_000_000.0,
                   "counts": {"total": 4, "done": 0, "running": 0, "out": 0, "failed": 0, "parked": 0, "waiting": 0, **counts}}
            return [card.urgency for card in project_initiatives(SignalsProjection(plugin_dag_state={"dag": {"runs": [run]}}))]

        waiting, failure = [int(UrgencyTier.WAITING_OR_REVIEW)], [int(UrgencyTier.FAILURE_OR_WATCH)]
        self.assertEqual(urgencies("running", running=1, out=1, waiting=3), [])
        self.assertEqual(urgencies("running", parked=1, waiting=2), waiting)
        self.assertEqual(urgencies("paused", waiting=3), waiting)
        self.assertEqual(urgencies("paused", out=1), waiting)
        self.assertEqual(urgencies("needs_repair", failed=1, waiting=1), failure)
        for over in ("done", "cancelled", "stopped"):
            self.assertEqual(urgencies(over, waiting=2, parked=1), [], over)

    def test_dismiss_mute_and_preference_store_persistence_and_safety(self) -> None:
        store = InitiativePreferenceStore()
        self.assertTrue(store.dismiss("id-1", 1_780_000_000.5))
        self.assertFalse(store.dismiss("id-1", 1_780_000_000.5))
        self.assertTrue(store.dismiss("id-1", 1_780_000_001.5))
        self.assertTrue(store.dismiss("untimed", None))
        self.assertFalse(store.dismiss("", 1.0))
        self.assertTrue(store.mute("incident:x"))
        self.assertTrue(store.mute("job:nightly"))
        self.assertTrue(store.unmute("job:nightly"))
        self.assertFalse(store.unmute("job:nightly"))
        self.assertEqual(store.snapshot(), ({"id-1": 1_780_000_001.5, "untimed": 0.0}, frozenset({"incident:x"})))

        with temporary_root() as tmp_path:
            prefs_file = tmp_path / "prefs.json"
            self.assertTrue(store.save(prefs_file))
            # No leftover temp files.
            self.assertEqual(sorted(p.name for p in tmp_path.iterdir()), [".prefs.json.lock", "prefs.json"])

            self.assertEqual(_saved(prefs_file), store.snapshot())

            # Symlink target is refused on both load and save.
            real_target = tmp_path / "real.json"
            real_target.write_text("{}", encoding="utf-8")
            link_path = tmp_path / "link.json"
            link_path.symlink_to(real_target)
            self.assertFalse(store.save(link_path))
            self.assertEqual(_saved(link_path), ({}, frozenset()))

            # Corrupt JSON degrades to empty store.
            corrupt = tmp_path / "corrupt.json"
            corrupt.write_text("{not json", encoding="utf-8")
            self.assertEqual(_saved(corrupt), ({}, frozenset()))

        # Projection respects durable key dismiss across connection_epoch change, and job_id mute.
        signals = SignalsProjection(
            watches=(
                WatchSignalRecord(id="w1", job_id="watch-a", job_name="A", health="needs_action", summary="err A"),
                WatchSignalRecord(id="w2", job_id="watch-b", job_name="B", health="needs_action", summary="err B"),
            ),
            source_states=(SourceState(source="watches", status="ok"),),
        )
        epoch1 = project_initiatives(signals, connection_epoch="epoch-1", canonical_lineage="lin-1")
        card_a = next(c for c in epoch1 if c.job_id == "watch-a")
        durable_a = durable_card_key(card_a)

        epoch2 = project_initiatives(
            signals,
            connection_epoch="epoch-2",
            canonical_lineage="lin-1",
            dismissed={durable_a: 0.0},
            muted_keys={"job:watch-b"},
        )
        by_job = {c.job_id: c for c in epoch2}
        self.assertEqual(by_job["watch-a"].status, "dismissed")
        self.assertTrue(by_job["watch-a"].dismissed)
        self.assertEqual(by_job["watch-b"].status, "muted")
        self.assertTrue(by_job["watch-b"].muted)
        self.assertEqual(active_initiatives(epoch2), ())
        self.assertEqual(places_counts(initiatives=epoch2), (0, 0))

    def test_suggestions_and_plugin_items_filter_before_cap(self) -> None:
        non_pending = tuple(
            SuggestionRecord(
                id=f"done-{i}",
                title=f"Done {i}",
                description="already handled",
                source="cron",
                dedup_key=f"done-{i}",
                status="accepted",
                created_at=1_750_000_000.0 + i,
            )
            for i in range(6)
        )
        pending = tuple(
            SuggestionRecord(
                id=f"pend-{i}",
                title=f"Pending {i}",
                description="needs consent",
                source="cron",
                dedup_key=f"pend-{i}",
                status="pending",
                created_at=1_750_000_100.0 + i,
            )
            for i in range(7)
        )
        dag_runs = [{"id": f"ok-{i}", "state": "completed"} for i in range(25)] + [
            {"id": "dag-fail", "state": "failed", "counts": {"failed": 1}},
            {"id": "dag-wait", "state": "waiting", "counts": {"waiting": 2}},
        ]
        board_tasks = [{"id": f"done-{i}", "state": "done"} for i in range(25)] + [
            {"id": "task-rev", "state": "review", "title": "Needs review"},
        ]
        signals = SignalsProjection(
            suggestions=non_pending + pending,
            plugin_dag_state={"dag": {"runs": dag_runs}},
            plugin_work_board={"kanban_tasks": board_tasks},
        )
        cards = project_initiatives(signals)
        sug_cards = [c for c in cards if c.source == "suggestion"]
        dag_cards = {c.incident_key: c for c in cards if c.source == "plugin_dag"}
        board_cards = {c.incident_key: c for c in cards if c.source == "plugin_work_board"}

        self.assertEqual(len(sug_cards), 5)
        self.assertIn("dag:dag-fail", dag_cards)
        self.assertEqual(dag_cards["dag:dag-fail"].urgency, int(UrgencyTier.FAILURE_OR_WATCH))
        self.assertIn("dag:dag-wait", dag_cards)
        self.assertEqual(dag_cards["dag:dag-wait"].urgency, int(UrgencyTier.WAITING_OR_REVIEW))
        self.assertIn("board:task-rev", board_cards)

    def test_source_unavailable_preserves_prior_cards_and_pruning_respects_scope(self) -> None:
        w_default = WatchSignalRecord(id="w1", job_id="j1", job_name="J1", health="needs_action", summary="err", profile="default")
        w_other = WatchSignalRecord(id="w2", job_id="j2", job_name="J2", health="needs_action", summary="err", profile="other")
        initial = project_initiatives(
            SignalsProjection(watches=(w_default, w_other), source_states=(SourceState(source="watches", status="ok"),)),
            profile="default",
            connection_epoch="e1",
        )
        self.assertEqual(len(initial), 2)

        # Source unavailable must NOT prune prior cards.
        kept = project_initiatives(
            SignalsProjection(watches=(), source_states=(SourceState(source="watches", status="source_unavailable", reason="locked"),)),
            previous=initial,
            profile="default",
            connection_epoch="e1",
        )
        self.assertEqual(len(kept), 2)

        # Healthy empty read for profile="default" prunes default's card, NOT profile="other"'s card.
        pruned = project_initiatives(
            SignalsProjection(watches=(), source_states=(SourceState(source="watches", status="ok"),), profile="default"),
            previous=initial,
            profile="default",
            connection_epoch="e1",
        )
        self.assertEqual(len(pruned), 1)
        self.assertEqual(pruned[0].profile, "other")

    def test_ctrl_s_ranking_order_and_fallbacks(self) -> None:
        failure_card = InitiativeCard(
            id=scoped_card_id(profile="default", connection_epoch="e1", canonical_lineage="", source="watch", incident_key="watch:1"),
            incident_key="watch:1",
            source="watch",
            place="signals",
            urgency=int(UrgencyTier.FAILURE_OR_WATCH),
            title="Watch alert",
            summary="broken",
            attribution="watch/default/1",
            last_seen_at=1_750_000_100.0,
        )
        waiting_card = InitiativeCard(
            id=scoped_card_id(profile="default", connection_epoch="e1", canonical_lineage="", source="suggestion", incident_key="suggestion:1"),
            incident_key="suggestion:1",
            source="suggestion",
            place="signals",
            urgency=int(UrgencyTier.WAITING_OR_REVIEW),
            title="Pending suggestion",
            summary="confirm",
            attribution="cron_suggestions/default/cron/1",
            last_seen_at=1_750_000_200.0,
        )
        info_card = InitiativeCard(
            id=scoped_card_id(profile="default", connection_epoch="e1", canonical_lineage="", source="conduit_inbox", incident_key="conduit:1"),
            incident_key="conduit:1",
            source="conduit_inbox",
            place="signals",
            urgency=int(UrgencyTier.NONE),
            title="Conduit note",
            summary="hello",
            attribution="conduit_inbox/default/mac/note",
            last_seen_at=1_750_000_300.0,
        )
        inbox = InboxProjection(
            items=(
                _unread_entry("in-old", "s1", "j1", title="Old", timestamp=1_750_000_010.0, preview="old"),
                _unread_entry("in-new", "s2", "j2", title="New", timestamp=1_750_000_050.0, preview="new"),
            ),
            unread_count=2,
            source_state=SourceState(source="inbox_rpc", status="ok"),
        )

        # 1. Failure/Watch beats Waiting and Unread Inbox.
        d1 = rank_ctrl_s_landing(inbox=inbox, initiatives=(info_card, waiting_card, failure_card), last_place="artifacts")
        self.assertEqual((d1.place, d1.target_id, d1.urgency, d1.reason), ("signals", failure_card.id, int(UrgencyTier.FAILURE_OR_WATCH), "open_failure_or_watch"))

        # 2. Waiting/Review beats Unread Inbox.
        d2 = rank_ctrl_s_landing(inbox=inbox, initiatives=(info_card, waiting_card), last_place="artifacts")
        self.assertEqual((d2.place, d2.target_id, d2.urgency, d2.reason), ("signals", waiting_card.id, int(UrgencyTier.WAITING_OR_REVIEW), "waiting_or_review"))

        # 3. Unread Inbox beats info-only signals and last_place, targeting newest unread item.
        d3 = rank_ctrl_s_landing(inbox=inbox, initiatives=(info_card,), last_place="artifacts")
        self.assertEqual((d3.place, d3.target_id, d3.urgency, d3.reason), ("inbox", "in-new", int(UrgencyTier.UNREAD_INBOX), "unread_inbox"))

        # 3b. Authoritative unread_count > 0 still lands on Inbox even if visible page has no unread rows.
        paginated_inbox = InboxProjection(
            items=(),
            unread_count=3,
            source_state=SourceState(source="inbox_rpc", status="ok"),
        )
        d3b = rank_ctrl_s_landing(inbox=paginated_inbox, initiatives=(), last_place="artifacts")
        self.assertEqual((d3b.place, d3b.target_id, d3b.urgency, d3b.reason), ("inbox", None, int(UrgencyTier.UNREAD_INBOX), "unread_inbox"))

        # 4. Nothing unread -> last_place.
        empty_inbox = InboxProjection(items=(), unread_count=0, source_state=SourceState(source="inbox_rpc", status="ok"))
        d4 = rank_ctrl_s_landing(inbox=empty_inbox, initiatives=(), last_place="artifacts")
        self.assertEqual((d4.place, d4.target_id, d4.urgency, d4.reason), ("artifacts", None, int(UrgencyTier.NONE), "last_place"))

        # 5. First open (no last_place) -> bots default.
        d5 = rank_ctrl_s_landing(inbox=empty_inbox, initiatives=(), last_place=None)
        self.assertEqual((d5.place, d5.target_id, d5.urgency, d5.reason), ("bots", None, int(UrgencyTier.NONE), "first_open_default"))


class TestPlacesReader(unittest.TestCase):
    def test_is_rpc_fallback_error_classification(self) -> None:
        for ok_case in ("-32601", "4000", "method_not_found", "param_rejected",
                        "source_unavailable", "request_timeout", "request_failed"):
            self.assertTrue(is_rpc_fallback_error(ok_case), f"expected fallback for {ok_case!r}")
        for blocked_case in ("permission_denied", "PERMISSION_DENIED", "  permission_denied ",
                             "invalid_request", "-32000", ""):
            self.assertFalse(is_rpc_fallback_error(blocked_case), f"must not fallback for {blocked_case!r}")

    def test_one_in_flight_per_view_and_coalescing(self) -> None:
        with temporary_root() as home:
            pending: list[tuple[str, dict[str, Any], Any, Any]] = []
            snapshots: list[PlacesSnapshot] = []

            def fake_rpc(method: str, params: dict[str, Any], on_result: Any, on_unavailable: Any) -> int:
                pending.append((method, params, on_result, on_unavailable))
                return len(pending)

            reader = PlacesReader(
                home=home,
                profile="default",
                principal="p1",
                connection_epoch="epoch-1",
                rpc_request=fake_rpc,
                on_snapshot=snapshots.append,
            )
            reader.open("inbox")
            self.assertTrue(reader.is_in_flight("inbox"))
            self.assertEqual(len(pending), 1)

            # Burst of refreshes & matching invalidations while in-flight must NOT start a second fetch.
            self.assertFalse(reader.refresh("inbox"))
            self.assertFalse(reader.invalidate("sessions.changed"))
            self.assertFalse(reader.invalidate("cron.changed"))
            self.assertFalse(reader.refresh("inbox"))
            self.assertEqual(len(pending), 1)

            # Complete first fetch -> exactly ONE coalesced follow-up runs.
            pending[0][2]({"items": [{"id": "a", "session_id": "s1", "delivered_at": 1_750_000_001.0, "unread": True}], "unread_count": 1})
            self.assertEqual(len(pending), 2)
            self.assertEqual(len(snapshots), 1)
            self.assertEqual(snapshots[0].status, "ok")

            # Complete follow-up with same data -> no third fetch, status is no_change.
            pending[1][2]({"items": [{"id": "a", "session_id": "s1", "delivered_at": 1_750_000_001.0, "unread": True}], "unread_count": 1})
            self.assertEqual(len(pending), 2)
            self.assertFalse(reader.is_in_flight("inbox"))
            self.assertEqual(len(snapshots), 2)
            self.assertEqual(snapshots[1].status, "no_change")
            reader.stop()

    def test_stale_callback_discard_on_view_switch_and_scope_change(self) -> None:
        with temporary_root() as home:
            pending: list[tuple[str, dict[str, Any], Any, Any]] = []
            snapshots: list[PlacesSnapshot] = []

            def fake_rpc(method: str, params: dict[str, Any], on_result: Any, on_unavailable: Any) -> int:
                pending.append((method, params, on_result, on_unavailable))
                return len(pending)

            reader = PlacesReader(
                home=home,
                profile="default",
                principal="p1",
                connection_epoch="epoch-1",
                rpc_request=fake_rpc,
                on_snapshot=snapshots.append,
            )
            reader.open("inbox")
            self.assertEqual(len(pending), 1)
            stale_ok, stale_err = pending[0][2], pending[0][3]

            # Queue a coalesced refresh on inbox, then leave inbox for signals.
            reader.refresh("inbox")
            reader.open("signals")
            self.assertTrue(reader.wait_idle())
            count_before = len(snapshots)

            # Firing stale inbox callback must NOT deliver a snapshot AND must NOT launch an inbox follow-up!
            stale_ok({"items": [], "unread_count": 0})
            self.assertEqual(len(snapshots), count_before)
            self.assertEqual(len(pending), 1)
            self.assertIsNone(reader.take("inbox"))

            # Re-open inbox, then rotate connection_epoch before RPC answers.
            reader.open("inbox")
            self.assertEqual(len(pending), 2)
            old_epoch_err = pending[1][3]
            reader.set_scope(connection_epoch="epoch-2")
            old_epoch_err("-32601")
            self.assertTrue(reader.wait_idle())
            self.assertIsNone(reader.take("inbox"))
            # Also confirm original stale_err is inert.
            stale_err("-32601")
            self.assertTrue(reader.wait_idle())
            self.assertIsNone(reader.take("inbox"))
            reader.stop()

    def test_stop_on_leave_discards_late_callbacks_and_cancels_call_soon(self) -> None:
        with temporary_root() as home:
            pending: list[tuple[str, dict[str, Any], Any, Any]] = []
            queued_ui: list[Any] = []
            snapshots: list[PlacesSnapshot] = []

            def fake_rpc(method: str, params: dict[str, Any], on_result: Any, on_unavailable: Any) -> int:
                pending.append((method, params, on_result, on_unavailable))
                return len(pending)

            reader = PlacesReader(
                home=home,
                profile="default",
                rpc_request=fake_rpc,
                on_snapshot=snapshots.append,
                call_soon=queued_ui.append,
            )
            reader.open("inbox")
            reader.refresh("inbox")
            # Finish first fetch so follow-up is queued into call_soon.
            pending[0][2]({"items": [], "unread_count": 0})
            self.assertEqual(len(queued_ui), 1)
            self.assertEqual(len(pending), 1)

            # Leave/stop before call_soon runs!
            reader.close()
            self.assertTrue(reader.closed)
            self.assertIsNone(reader.active_view)
            self.assertIsNone(reader.current_fence())
            self.assertFalse(reader.refresh("inbox"))
            self.assertFalse(reader.invalidate("sessions.changed"))

            # Drain call_soon after close -> must NOT dispatch a second RPC or worker!
            queued_ui[0]()
            self.assertEqual(len(pending), 1)
            self.assertEqual(len(snapshots), 1)
            self.assertTrue(reader.wait_idle())

    def test_rpc_32601_and_4000_fallback_to_sqlite_while_permission_denied_does_not(self) -> None:
        with temporary_root() as home:
            _create_state_db(
                home,
                rows=[("sess-1", "Cron Run", "Completed report", 1_750_000_123.0, "cron_inbox")],
            )
            main_thread_id = threading.get_ident()
            worker_thread_ids: list[int] = []

            for code in ("-32601", "4000"):
                snapshots: list[PlacesSnapshot] = []

                def rpc_fail(
                    method: str, params: dict[str, Any], on_result: Any, on_unavailable: Any, err: str = code
                ) -> None:
                    on_unavailable(err)
                    return None

                def on_snap(snap: PlacesSnapshot) -> None:
                    worker_thread_ids.append(threading.get_ident())
                    snapshots.append(snap)

                reader = PlacesReader(home=home, rpc_request=rpc_fail, on_snapshot=on_snap)
                reader.open("inbox")
                self.assertTrue(reader.wait_idle())
                self.assertEqual(len(snapshots), 1)
                self.assertEqual(snapshots[0].status, "ok")
                self.assertIsNotNone(snapshots[0].inbox)
                assert snapshots[0].inbox is not None
                self.assertTrue(snapshots[0].inbox.read_only_fallback)
                self.assertEqual(len(snapshots[0].inbox.items), 1)
                self.assertEqual(snapshots[0].inbox.items[0].session_id, "sess-1")
                reader.stop()

            self.assertTrue(all(tid != main_thread_id for tid in worker_thread_ids))

            # Permission denied MUST NOT fall back to local SQLite even though state.db exists!
            denied_snaps: list[PlacesSnapshot] = []

            def rpc_denied(method: str, params: dict[str, Any], on_result: Any, on_unavailable: Any) -> None:
                on_unavailable("permission_denied")
                return None

            reader = PlacesReader(home=home, rpc_request=rpc_denied, on_snapshot=denied_snaps.append)
            reader.open("inbox")
            self.assertTrue(reader.wait_idle())
            self.assertEqual(len(denied_snaps), 1)
            self.assertEqual(denied_snaps[0].status, "source_unavailable")
            self.assertIn("permission_denied", denied_snaps[0].banner)
            assert denied_snaps[0].inbox is not None
            self.assertEqual(denied_snaps[0].inbox.items, ())
            reader.stop()

    def test_source_unavailable_kept_separate_from_no_change_and_hold(self) -> None:
        with temporary_root() as home:
            mode = ["ok"]
            snapshots: list[PlacesSnapshot] = []

            def scripted_rpc(method: str, params: dict[str, Any], on_result: Any, on_unavailable: Any) -> int:
                if mode[0] == "ok":
                    on_result({"items": [{"id": "i1", "session_id": "s1", "delivered_at": 1_750_000_001.0, "unread": True}], "unread_count": 1})
                elif mode[0] == "denied":
                    on_unavailable("permission_denied")
                return 1

            reader = PlacesReader(home=home, rpc_request=scripted_rpc, on_snapshot=snapshots.append)

            # 1. Initial read -> ok
            reader.open("inbox")
            self.assertEqual(snapshots[-1].status, "ok")

            # 2. Same data -> no_change
            reader.refresh("inbox")
            self.assertEqual(snapshots[-1].status, "no_change")

            # 3. Failure -> source_unavailable (never no_change)
            mode[0] = "denied"
            reader.refresh("inbox")
            self.assertEqual(snapshots[-1].status, "source_unavailable")

            # 4. Recovery with same data as #1 -> ok (NOT no_change)
            mode[0] = "ok"
            reader.refresh("inbox")
            self.assertEqual(snapshots[-1].status, "ok")

            # 5. Explicit hold -> hold
            held = reader.set_hold("quiet hours")
            self.assertIsNotNone(held)
            assert held is not None
            assert_attributes(self, held, status="hold", banner="quiet hours")

            # 6. Healthy refresh while held -> remains hold (not no_change)
            reader.refresh("inbox")
            self.assertEqual(snapshots[-1].status, "hold")

            # 7. Failure while held -> source_unavailable (must NOT be masked by hold!)
            mode[0] = "denied"
            reader.refresh("inbox")
            self.assertEqual(snapshots[-1].status, "source_unavailable")

            # 8. Clear hold + healthy refresh with unchanged data -> exits hold back to ok (NOT no_change!)
            mode[0] = "ok"
            reader.refresh("inbox")
            self.assertEqual(snapshots[-1].status, "hold")
            reader.clear_hold()
            reader.refresh("inbox")
            self.assertEqual(snapshots[-1].status, "ok")
            reader.stop()

    def test_signals_plugin_join_and_no_stale_plugin_bleed_after_stop(self) -> None:
        with temporary_root() as home:
            plugin_enabled = [True]
            snapshots: list[PlacesSnapshot] = []

            def plugin_rpc(method: str, params: dict[str, Any], on_result: Any, on_unavailable: Any) -> int:
                if not plugin_enabled[0]:
                    on_unavailable("source_unavailable")
                    return 1
                if method == "plugin.omh.dag_state":
                    on_result({"dag": {"runs": [{"id": "run-1", "state": "waiting", "counts": {"waiting": 1}}]}})
                elif method == "plugin.omh.status":
                    on_result({"ok": True})
                elif method == "plugin.omh.work_board":
                    on_result({"kanban_tasks": []})
                return 1

            reader = PlacesReader(
                home=home,
                session_id="sess-live",
                rpc_request=plugin_rpc,
                on_snapshot=snapshots.append,
            )
            reader.open("signals")
            self.assertTrue(reader.wait_idle())
            latest = reader.take("signals")
            self.assertIsNotNone(latest)
            assert latest is not None
            # Local cron/watches are absent, but plugin returned live signals -> status must be ok, not absent!
            self.assertEqual(latest.status, "ok")
            self.assertEqual(len(latest.initiatives), 1)
            self.assertEqual(reader.landing_decision().place, "signals")

            # Stop, disable plugin, and re-open signals -> old plugin data must NOT bleed across stop/open!
            reader.stop()
            plugin_enabled[0] = False
            reader.open("signals")
            self.assertTrue(reader.wait_idle())
            after = reader.take("signals")
            self.assertIsNotNone(after)
            assert after is not None
            # The old payload is gone; the card it produced is kept, and reported as stale.
            assert after.signals is not None
            self.assertIsNone(after.signals.plugin_dag_state)
            self.assertEqual(after.status, "source_unavailable")
            self.assertIn("plugin_dag", after.banner)
            self.assertEqual(len(after.initiatives), 1)
            reader.stop()

            # Optional plugin unavailability must NOT make an empty standalone home source_unavailable.
            fresh = PlacesReader(home=home, session_id="sess-live", rpc_request=plugin_rpc)
            fresh.open("signals")
            self.assertTrue(fresh.wait_idle())
            empty = fresh.take("signals")
            assert empty is not None
            assert_attributes(self, empty, status="absent", initiatives=())
            fresh.stop()

    def test_slow_plugin_rpcs_never_stack_and_coalesce_to_one_more(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pending: list[tuple[str, Any]] = []

            def slow_rpc(method: str, params: dict[str, Any], on_result: Any, on_unavailable: Any) -> int:
                pending.append((method, on_result))
                return len(pending)

            reader = PlacesReader(home=Path(tmp), session_id="sess-live", rpc_request=slow_rpc)
            reader.open("signals")
            self.assertTrue(reader.wait_idle())
            for _ in range(3):
                reader.invalidate("plugin.omh.dag.changed")
                self.assertTrue(reader.wait_idle())
            self.assertEqual(len(pending), 3)
            pending[1][1]({"dag": {"runs": []}})
            self.assertEqual([method for method, _ in pending[3:]], ["plugin.omh.dag_state"])
            pending[3][1]({"dag": {"runs": []}})
            self.assertEqual(len(pending), 4)
            reader.stop()

    def test_rpc_value_error_does_not_wedge_in_flight(self) -> None:
        with temporary_root() as home:
            snapshots: list[PlacesSnapshot] = []

            def raising_rpc(method: str, params: dict[str, Any], on_result: Any, on_unavailable: Any) -> None:
                raise ValueError("bad params")

            reader = PlacesReader(home=home, rpc_request=raising_rpc, on_snapshot=snapshots.append)
            reader.open("inbox")
            self.assertTrue(reader.wait_idle())
            self.assertFalse(reader.is_in_flight("inbox"))
            self.assertEqual(len(snapshots), 1)
            self.assertEqual(snapshots[0].status, "source_unavailable")
            reader.stop()

    def test_standalone_absent_and_invalid_scope_stay_distinct(self) -> None:
        with temporary_root() as home:
            reader = PlacesReader(home=home, rpc_request=None)
            reader.open("inbox")
            self.assertTrue(reader.wait_idle())
            snap = reader.take("inbox")
            self.assertIsNotNone(snap)
            assert snap is not None
            self.assertEqual(snap.status, "absent")
            reader.stop()

            # Invalid profile -> source_unavailable (fail-closed)
            bad = PlacesReader(home=home, profile="../escape", rpc_request=None)
            bad.open("inbox")
            self.assertTrue(bad.wait_idle())
            bad_snap = bad.take("inbox")
            self.assertIsNotNone(bad_snap)
            assert bad_snap is not None
            self.assertEqual(bad_snap.status, "source_unavailable")
            bad.stop()

    def test_invalidate_routes_only_matching_events_to_active_view(self) -> None:
        with temporary_root() as home:
            calls: list[str] = []

            def rpc(method: str, params: dict[str, Any], on_result: Any, on_unavailable: Any) -> int:
                calls.append(method)
                on_result({"items": [], "unread_count": 0})
                return len(calls)

            reader = PlacesReader(home=home, rpc_request=rpc)
            reader.open("inbox")
            self.assertEqual(len(calls), 1)
            self.assertFalse(reader.invalidate("plugin.omh.dag.changed"))
            self.assertFalse(reader.invalidate("unknown.event"))
            self.assertTrue(reader.invalidate("sessions.changed"))
            self.assertEqual(len(calls), 2)
            reader.stop()

    def test_preferences_path_and_profile_scoped_mute_rule_key(self) -> None:
        with temporary_root() as omh_home:
            self.assertEqual(
                preferences_path(omh_home, "work"),
                omh_home / "tui" / "places-preferences" / "work.json",
            )
            self.assertIsNone(preferences_path(None, "default"))
            self.assertIsNone(preferences_path("   ", "default"))
            for bad_profile in ("", ".", "..", "../escape", "a/b", "bad profile"):
                self.assertIsNone(preferences_path(omh_home, bad_profile))

        work_watch = SignalsProjection(
            watches=(WatchSignalRecord("w1", "nightly", "Nightly", "needs_action", "failed", profile="work"),),
            source_states=(SourceState(source="watches", status="ok"),),
            profile="work",
        )
        default_watch = SignalsProjection(
            watches=(WatchSignalRecord("w1", "nightly", "Nightly", "needs_action", "failed", profile="default"),),
            source_states=(SourceState(source="watches", status="ok"),),
            profile="default",
        )
        work_cards = project_initiatives(work_watch, profile="work", connection_epoch="e1", canonical_lineage="lin")
        work_rule = mute_rule_key(work_cards[0])
        self.assertEqual(work_rule, "profile:work|job:nightly")
        reprojected_work = project_initiatives(
            work_watch, profile="work", connection_epoch="e2", canonical_lineage="lin", muted_keys={work_rule}
        )
        reprojected_default = project_initiatives(
            default_watch, profile="default", connection_epoch="e2", canonical_lineage="lin", muted_keys={work_rule}
        )
        self.assertEqual(reprojected_work[0].status, "muted")
        self.assertEqual(reprojected_default[0].status, "active")

    def test_reader_loads_and_persists_preferences_off_render_thread(self) -> None:
        import json
        from unittest import mock

        with tempfile.TemporaryDirectory() as hermes_tmp, tempfile.TemporaryDirectory() as omh_tmp:
            home = Path(hermes_tmp)
            omh_home = Path(omh_tmp)
            cron_dir = home / "cron"
            cron_dir.mkdir()
            (cron_dir / "suggestions.json").write_text(
                json.dumps([
                    {
                        "id": "sug-1",
                        "title": "Weekly digest",
                        "description": "Summarize weekly logs",
                        "source": "cron",
                        "dedup_key": "weekly-digest",
                        "status": "pending",
                        "created_at": "2026-12-23T10:00:00+00:00",
                    }
                ]),
                encoding="utf-8",
            )
            prefs_file = preferences_path(omh_home, "default")
            assert prefs_file is not None

            load_threads: list[int] = []
            orig_sync = InitiativePreferenceStore.sync

            def tracked_sync(store: InitiativePreferenceStore, path: Path) -> None:
                load_threads.append(threading.get_ident())
                orig_sync(store, path)

            main_tid = threading.get_ident()
            with mock.patch.object(InitiativePreferenceStore, "sync", tracked_sync):
                reader = PlacesReader(home=home, profile="default", principal=str(home),
                                      connection_epoch="1", preferences_path=prefs_file)
                self.assertEqual(load_threads, [])
                reader.open("signals")
                self.assertTrue(reader.wait_idle())
                self.assertEqual(len(load_threads), 1)
                self.assertNotEqual(load_threads[0], main_tid)
                snap = reader.take("signals")
                assert snap is not None
                self.assertEqual(len(active_initiatives(snap.initiatives)), 1)
                card = snap.initiatives[0]

                updated = reader.apply_preference("mute", card)
                assert updated is not None
                self.assertEqual(active_initiatives(updated.initiatives), ())
                self.assertTrue(reader.wait_idle())
                reader.stop()

            self.assertTrue(prefs_file.is_file())
            self.assertEqual(_saved(prefs_file), ({}, frozenset({mute_rule_key(card)})))
            self.assertFalse((home / "tui").exists())

    def test_worker_exception_delivers_unavailable_snapshot_instead_of_hanging(self) -> None:
        from unittest import mock

        with temporary_root() as home:
            delivered: list[PlacesSnapshot] = []
            reader = PlacesReader(
                home=home,
                profile="default",
                principal=str(home),
                connection_epoch="1",
                on_snapshot=delivered.append,
            )
            with mock.patch("omh.tui.places_reader.read_artifacts_local", side_effect=RuntimeError("boom")):
                orig_hook = threading.excepthook
                threading.excepthook = lambda _args: None
                try:
                    reader.open("artifacts")
                    self.assertTrue(reader.wait_idle())
                finally:
                    threading.excepthook = orig_hook
            snap = reader.take("artifacts")
            assert snap is not None
            self.assertEqual(snap.status, "source_unavailable")
            self.assertIn("worker failed", snap.banner)
            self.assertEqual(len(delivered), 1)
            # Slot was released so a later refresh succeeds once the error clears.
            reader.refresh()
            self.assertTrue(reader.wait_idle())
            recovered = reader.take("artifacts")
            assert recovered is not None
            self.assertNotEqual(recovered.status, "source_unavailable")
            reader.stop()


if __name__ == "__main__":
    unittest.main()
