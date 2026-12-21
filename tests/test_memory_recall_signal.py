"""Distinct-query keys on the served counter, and the brief's promote/stale advice rows.

A serve count says how often a record rode a pack, not how many different
questions needed it: on one measured store 77% of records had 3+ serves in
14 days. These pin:

- `served.json` keeps a bounded `query_keys` list per record (12-hex sha256 of
  the normalized query, newest last, at most 8); a file without the field reads
  as no keys; a lock timeout drops the update and never raises into the turn;
- the brief's `promote_candidate` rows need 3 distinct keys and a serve within
  14 days and never name a pinned record; `stale_candidate` rows need approval
  over 30 days ago and no serve for 30 days; each kind is capped at 5;
- the rows are advice on the operator console's brief only: a shared surface
  gets none, and an empty counter gives none.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import memory_records  # noqa: E402
from omh.plugin_bundle.omh.awareness_delivery import _awareness_delivery_lock  # noqa: E402
from omh.plugin_bundle.omh.memory_admission import capture_project_memory_candidate  # noqa: E402
from omh.plugin_bundle.omh.memory_dreaming import (  # noqa: E402
    DEFAULT_TURN_INTERVAL,
    PROMOTE_CANDIDATE_INSTRUCTION,
    RECALL_CANDIDATE_MAX_ROWS,
    STALE_CANDIDATE_INSTRUCTION,
    build_consolidation_handoff,
    read_latest_consolidation,
    recall_candidate_rows,
)
from omh.plugin_bundle.omh.memory_provider import CONSOLIDATION_RENDER_BUDGET_CHARS, OmhMemoryProvider, render_consolidation_brief  # noqa: E402
from omh.plugin_bundle.omh.memory_records import read_served_counts, record_served, served_query_key  # noqa: E402
from omh.plugin_bundle.omh.tools.memory_tool import omh_memory_handler  # noqa: E402
from project_identity_fixture import seed_project_identity  # noqa: E402
from test_memory_provider_hermes_order import hermes_turn  # noqa: E402

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def stamp(days_ago: float, *, now: datetime = NOW) -> str:
    return (now - timedelta(days=days_ago)).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def keys(count: int) -> list[str]:
    return [served_query_key(f"question {index}") for index in range(count)]


def entry(count: int, days_ago: float, **extra: object) -> dict:
    """A served entry whose ``count`` keys all last served ``days_ago``."""
    query_keys = keys(count)
    seen = stamp(days_ago)
    return {"query_keys": query_keys, "query_key_seen": {key: seen for key in query_keys}, "last_served_at": seen, **extra}


def record(record_id: str, *, approved_days_ago: float = 60, summary: str = "A fact") -> dict:
    return {"record_id": record_id, "summary": summary, "approved_at": stamp(approved_days_ago)}


class QueryKeyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.path = self.home / "memory" / "served.json"

    def test_one_query_however_written_is_one_key(self) -> None:
        record_served(self.home, ["r1"], now=stamp(1), query="Deploy  the Release")
        record_served(self.home, ["r1"], now=stamp(0), query="  deploy the release\n")
        entry = read_served_counts(self.home)["r1"]
        self.assertEqual(entry["times_served"], 2)
        self.assertEqual(entry["query_keys"], [served_query_key("deploy the release")])
        self.assertRegex(entry["query_keys"][0], r"^[0-9a-f]{12}$")

    def test_nine_distinct_queries_keep_the_newest_eight(self) -> None:
        for index in range(9):
            record_served(self.home, ["r1"], now=stamp(9 - index), query=f"question {index}")
        self.assertEqual(read_served_counts(self.home)["r1"]["query_keys"], keys(9)[1:])
        # A repeat moves to the end instead of growing the list.
        record_served(self.home, ["r1"], now=stamp(0), query="question 3")
        self.assertEqual(read_served_counts(self.home)["r1"]["query_keys"], [*keys(9)[1:3], *keys(9)[4:], keys(9)[3]])
        seen = read_served_counts(self.home)["r1"]["query_key_seen"]
        self.assertEqual(set(seen), set(keys(9)[1:]), "a stamp per kept key, none for the dropped one")
        self.assertEqual((seen[keys(9)[3]], seen[keys(9)[4]]), (stamp(0), stamp(5)), "a repeat refreshes its own stamp only")

    def test_an_empty_query_counts_the_serve_and_adds_no_key(self) -> None:
        record_served(self.home, ["r1"], now=stamp(0), query="   ")
        self.assertEqual(
            read_served_counts(self.home)["r1"], {"times_served": 1, "last_served_at": stamp(0), "query_keys": [], "query_key_seen": {}}
        )

    def test_a_file_written_before_the_field_reads_as_no_keys_and_keeps_its_count(self) -> None:
        self.path.parent.mkdir(parents=True)
        legacy = {"times_served": 4, "last_served_at": stamp(3), "other_writer": "kept"}
        self.path.write_text(
            json.dumps({"schema_version": "omh_memory_served/v1", "records": {"r1": legacy}}), encoding="utf-8"
        )
        self.assertEqual(read_served_counts(self.home)["r1"]["query_keys"], [])
        record_served(self.home, ["r1"], now=stamp(0), query="deploy")
        raw = json.loads(self.path.read_text(encoding="utf-8"))["records"]["r1"]
        self.assertEqual((raw["times_served"], raw["query_keys"], raw["other_writer"]), (5, [served_query_key("deploy")], "kept"))

    def test_malformed_keys_on_disk_are_dropped(self) -> None:
        self.path.parent.mkdir(parents=True)
        good = served_query_key("deploy")
        entry = {"times_served": 1, "last_served_at": stamp(0), "query_keys": [good, good, "short", 7, "Z" * 12]}
        self.path.write_text(json.dumps({"schema_version": "omh_memory_served/v1", "records": {"r1": entry}}), encoding="utf-8")
        self.assertEqual(read_served_counts(self.home)["r1"]["query_keys"], [good])

    def test_the_entry_cap_still_bounds_the_file(self) -> None:
        with patch.object(memory_records, "COUNTER_MAX_ENTRIES", 3):
            for index in range(5):
                record_served(self.home, [f"r{index}"], now=stamp(5 - index), query=f"question {index}")
        self.assertEqual(sorted(read_served_counts(self.home)), ["r2", "r3", "r4"])

    def test_usage_json_is_never_written(self) -> None:
        record_served(self.home, ["r1"], now=stamp(0), query="deploy")
        self.assertFalse((self.home / "memory" / "usage.json").exists())


class ProviderServeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.identity = seed_project_identity(self.root)
        (self.root / ".hermes").mkdir()
        self.store = self.root / ".omh"
        self.enterContext(patch.dict(os.environ, {"OMH_HOME": str(self.store), "HERMES_HOME": str(self.root / ".hermes")}))
        self.record_id = capture(self.store, self.identity, "OMH recall serves deterministic memory packs.")

    def provider(self, session_id: str) -> OmhMemoryProvider:
        live = OmhMemoryProvider(self.store)
        live.initialize(session_id, hermes_home=str(self.root / ".hermes"), platform="cli", agent_context="primary", cwd=str(self.root))
        return live

    def test_a_served_pack_records_the_query_it_was_rendered_for(self) -> None:
        hermes_turn(self.provider("s1"), 1, "omh recall memory packs")
        hermes_turn(self.provider("s2"), 1, "How does OMH recall  memory packs?")
        entry = read_served_counts(self.store)[self.record_id]
        self.assertEqual(entry["times_served"], 2)
        self.assertEqual(len(entry["query_keys"]), 2)
        self.assertEqual(entry["query_keys"][0], served_query_key("omh recall memory packs"))

    def test_a_lock_timeout_drops_the_update_without_raising(self) -> None:
        live = self.provider("s1")
        path = self.store / "memory" / "served.json"
        with patch.object(memory_records, "COUNTER_LOCK_TIMEOUT_SECONDS", 0.05), _awareness_delivery_lock(path):
            hermes_turn(live, 1, "omh recall memory packs")
        self.assertEqual(read_served_counts(self.store), {})
        self.assertIn({"op": "served_usage", "path": "served.json", "error": "TimeoutError"}, live._write_failures)


class CandidateRowTests(unittest.TestCase):
    def test_promote_needs_three_distinct_queries_within_fourteen_days(self) -> None:
        records = [record("two"), record("three"), record("old")]
        served = {
            "two": entry(2, 1, times_served=999),
            "three": entry(3, 1),
            "old": entry(8, 15),
        }
        rows = recall_candidate_rows(records, served, now=NOW)
        self.assertEqual(
            [(row["kind"], row["record_id"]) for row in rows], [("promote_candidate", "three")], "a serve count alone never promotes"
        )
        self.assertEqual(rows[0]["distinct_queries"], 3)

    def test_a_pinned_or_block_held_record_is_never_a_promote_row(self) -> None:
        served = {"pinned": entry(8, 0)}
        self.assertEqual(recall_candidate_rows([record("pinned")], served, held={"pinned"}, now=NOW), [])

    def test_stale_needs_old_approval_and_no_serve_for_thirty_days(self) -> None:
        records = [
            record("never_old", approved_days_ago=31),
            record("never_new", approved_days_ago=10),
            record("idle_old", approved_days_ago=90),
            record("served_recently", approved_days_ago=90),
        ]
        served = {
            "idle_old": entry(1, 31),
            "served_recently": entry(1, 29),
        }
        rows = recall_candidate_rows(records, served, now=NOW)
        self.assertEqual([row["record_id"] for row in rows], ["never_old", "idle_old"], "never served first")
        self.assertEqual({row["kind"] for row in rows}, {"stale_candidate"})
        self.assertEqual(rows[0]["last_served_at"], "")

    def test_promote_counts_only_questions_inside_the_window(self) -> None:
        # Three questions 15 days ago, then one of them again today: one recent question, not three.
        old_keys = keys(3)
        served = {
            "r": {
                "query_keys": old_keys,
                "query_key_seen": {old_keys[0]: stamp(15), old_keys[1]: stamp(15), old_keys[2]: stamp(0)},
                "last_served_at": stamp(0),
            }
        }
        self.assertEqual(recall_candidate_rows([record("r")], served, now=NOW), [])

    def test_keys_without_a_stamp_do_not_count_as_recent(self) -> None:
        served = {"r": {"query_keys": keys(4), "last_served_at": stamp(0)}}
        self.assertEqual(recall_candidate_rows([record("r")], served, now=NOW), [])

    def test_stale_includes_exactly_thirty_days(self) -> None:
        rows = recall_candidate_rows([record("edge", approved_days_ago=45)], {"edge": entry(1, 30)}, now=NOW)
        self.assertEqual([(row["kind"], row["record_id"]) for row in rows], [("stale_candidate", "edge")])

    def test_promote_window_includes_exactly_fourteen_days(self) -> None:
        rows = recall_candidate_rows([record("edge")], {"edge": entry(3, 14)}, now=NOW)
        self.assertEqual([(row["kind"], row["distinct_queries"]) for row in rows], [("promote_candidate", 3)])

    def test_future_stamps_after_a_clock_rollback_do_not_count(self) -> None:
        # Two questions stamped tomorrow (clock later rolled back), one now: one recent question.
        home = Path(self.enterContext(TemporaryDirectory())).resolve()
        tomorrow = stamp(-1)
        record_served(home, ["r"], now=tomorrow, query="question a")
        record_served(home, ["r"], now=tomorrow, query="question b")
        record_served(home, ["r"], now=stamp(0), query="question c")
        served = read_served_counts(home)
        self.assertEqual(len(served["r"]["query_keys"]), 3)
        self.assertEqual(recall_candidate_rows([record("r")], served, now=NOW), [])

    def test_each_kind_is_capped_and_ordered(self) -> None:
        records = [record(f"p{index}") for index in range(8)] + [record(f"s{index}", approved_days_ago=40 + index) for index in range(8)]
        served = {f"p{index}": entry(3 + index % 6, 1) for index in range(8)}
        rows = recall_candidate_rows(records, served, now=NOW)
        promote = [row for row in rows if row["kind"] == "promote_candidate"]
        stale = [row for row in rows if row["kind"] == "stale_candidate"]
        self.assertEqual((len(promote), len(stale)), (RECALL_CANDIDATE_MAX_ROWS, RECALL_CANDIDATE_MAX_ROWS))
        self.assertEqual([row["distinct_queries"] for row in promote], [8, 7, 6, 5, 4], "highest distinct count first")
        self.assertEqual([row["record_id"] for row in stale], ["s7", "s6", "s5", "s4", "s3"], "oldest approval first")

    def test_empty_counters_give_no_promote_rows(self) -> None:
        self.assertEqual(recall_candidate_rows([record("r1", approved_days_ago=5)], {}, now=NOW), [])
        self.assertEqual(recall_candidate_rows([], {}, now=NOW), [])

    def test_the_brief_keeps_ids_and_numbers_only_and_renders_advice(self) -> None:
        rows = recall_candidate_rows(
            [record("p1"), record("s1", approved_days_ago=45)],
            {"p1": entry(4, 2)},
            now=NOW,
        )
        handoff = build_consolidation_handoff(["turn_interval:5"], trigger="turn", raised_at=stamp(0), recall_candidates=[*rows, {"kind": "promote_candidate", "record_id": "../x", "summary": "leak"}])
        self.assertEqual(handoff["recall_candidates"], rows, "malformed rows dropped, no text on disk")
        self.assertEqual(handoff["reasons"], ["turn_interval:5"], "rows never add a reason")
        text = render_consolidation_brief(handoff, record_summaries={"p1": "Deploys go out from the release branch.", "s1": "Old fact."})
        self.assertIn('<promote_candidate record="p1" distinct_queries="4">Deploys go out from the release branch.</promote_candidate>', text)
        self.assertIn('<stale_candidate record="s1" last_served_at="never">Old fact.</stale_candidate>', text)
        self.assertIn(PROMOTE_CANDIDATE_INSTRUCTION.split(":")[0], text)
        self.assertIn("Advice only", text)
        self.assertLessEqual(len(text), CONSOLIDATION_RENDER_BUDGET_CHARS)
        # A record gone from the store is not shown, and its instruction goes with it.
        text = render_consolidation_brief(handoff, record_summaries={"p1": "Deploys go out from the release branch."})
        self.assertNotIn("stale_candidate", text)
        self.assertNotIn(STALE_CANDIDATE_INSTRUCTION[:40], text)
        # The pack asking for fewer rows drops every advice row first.
        self.assertNotIn("candidate", render_consolidation_brief(handoff, record_summaries={"p1": "x", "s1": "y"}, max_demote_rows=2))

    def test_full_rows_fit_the_brief_budget(self) -> None:
        records = [record(f"p{index}", summary="p" * 300) for index in range(5)] + [
            record(f"s{index}", approved_days_ago=60, summary="s" * 300) for index in range(5)
        ]
        served = {f"p{index}": {"query_keys": keys(8), "last_served_at": stamp(0)} for index in range(5)}
        handoff = build_consolidation_handoff(
            ["headroom_below_floor:34<=300"] * 6, trigger="compaction", messages_at_risk=10**6, raised_at=stamp(0),
            recall_candidates=recall_candidate_rows(records, served, now=NOW),
        )
        text = render_consolidation_brief(handoff, record_summaries={item["record_id"]: item["summary"] for item in records})
        self.assertLessEqual(len(text), CONSOLIDATION_RENDER_BUDGET_CHARS)
        self.assertTrue(text.endswith("</memory_consolidation>"))
        self.assertIn("<do>Then tell the user in one short line", text)


class ProviderBriefTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.identity = seed_project_identity(self.root)
        self.store = self.root / ".omh"
        self.hermes = self.root / ".hermes"
        # A standing headroom reason, so every evaluation raises a brief.
        (self.hermes / "memories").mkdir(parents=True)
        (self.hermes / "memories" / "MEMORY.md").write_text("x" * 2100, encoding="utf-8")
        self.enterContext(patch.dict(os.environ, {"OMH_HOME": str(self.store), "HERMES_HOME": str(self.hermes)}))
        self.popular = capture(self.store, self.identity, "Deploys go out from the release branch.")
        self.pinned = capture(self.store, self.identity, "The staging cluster is called atlas.")
        self.forgotten = capture(self.store, self.identity, "The old CI ran on Jenkins.")
        # The provider evaluates at its own clock when a session starts.
        backdate(self.store, self.forgotten, days=45)
        memory = self.store / "memory"
        served = {
            record_id: {
                "times_served": 9,
                "last_served_at": (recent := stamp(1, now=datetime.now(timezone.utc))),
                "query_keys": keys(4),
                "query_key_seen": {key: recent for key in keys(4)},
            }
            for record_id in (self.popular, self.pinned)
        }
        (memory / "served.json").write_text(json.dumps({"schema_version": "omh_memory_served/v1", "records": served}), encoding="utf-8")
        (memory / "pins.json").write_text(
            json.dumps({"schema_version": "omh_memory_pins/v1", "record_ids": [self.pinned]}), encoding="utf-8"
        )

    def provider(self, platform: str, session_id: str, *, cwd: Path | None = None) -> OmhMemoryProvider:
        live = OmhMemoryProvider(self.store)
        live.initialize(session_id, hermes_home=str(self.hermes), platform=platform, agent_context="primary", cwd=str(cwd or self.root))
        return live

    def test_the_console_brief_carries_promote_and_stale_rows(self) -> None:
        live = self.provider("tui", "tui-1")  # the start raises the brief for the standing reason
        brief = read_latest_consolidation(self.store, self.hermes)
        self.assertTrue(brief and brief["due"], brief)
        self.assertEqual(
            [(row["kind"], row["record_id"]) for row in brief["recall_candidates"]],
            [("promote_candidate", self.popular), ("stale_candidate", self.forgotten)],
            "the pinned record is never a promote row",
        )
        pack = hermes_turn(live, 1, "anything new")
        self.assertIn(f'<promote_candidate record="{self.popular}" distinct_queries="4">Deploys go out', pack)
        self.assertIn(f'<stale_candidate record="{self.forgotten}" last_served_at="never">The old CI', pack)
        self.assertIn("Advice only", pack)

    def test_each_project_selects_only_its_own_promote_and_stale_candidates(self) -> None:
        # Use the regular turn interval independently of the standing
        # headroom condition shared by sessions on the same profile.
        (self.hermes / "memories" / "MEMORY.md").write_text("", encoding="utf-8")
        other = Path(self.enterContext(TemporaryDirectory())).resolve()
        identity = seed_project_identity(other, identity="prj:" + "b" * 64)
        popular = capture(self.store, identity, "Design reviews take place on Wednesdays.")
        forgotten = capture(self.store, identity, "The original palette was indigo.")
        backdate(self.store, forgotten, days=45)
        for query in ("design meetings", "review weekday", "design reviews"):
            record_served(self.store, [popular], now=stamp(1, now=datetime.now(timezone.utc)), query=query)

        for cwd, session, promote, stale in (
            (self.root, "project-a", self.popular, self.forgotten),
            (other, "project-b", popular, forgotten),
        ):
            with self.subTest(session=session):
                live = self.provider("desktop", session, cwd=cwd)
                for turn in range(1, DEFAULT_TURN_INTERVAL + 1):
                    pack = hermes_turn(live, turn, "anything new")
                brief = read_latest_consolidation(self.store, self.hermes)
                self.assertEqual(
                    [(row["kind"], row["record_id"]) for row in brief["recall_candidates"]],
                    [("promote_candidate", promote), ("stale_candidate", stale)],
                )
                self.assertIn(f'<promote_candidate record="{promote}"', pack)
                self.assertIn(f'<stale_candidate record="{stale}"', pack)

    def test_the_same_project_does_not_bypass_the_executor_lens(self) -> None:
        other = capture_project_memory_candidate(
            self.store, "The Codex formatting task uses local checks.", scope_kind="project", scope_ref=self.identity,
            source="hermes_model", retention_class="durable", observer="hermes", observed="codex",
        )["record"]["record_id"]
        backdate(self.store, other, days=45)
        self.provider("desktop", "perspective")
        brief = read_latest_consolidation(self.store, self.hermes)
        self.assertEqual({row["record_id"] for row in brief["recall_candidates"]}, {self.popular, self.forgotten})

    def test_a_due_turn_rechecks_project_identity_before_selecting_rows(self) -> None:
        live = self.provider("desktop", "changing-project")
        for turn in range(1, DEFAULT_TURN_INTERVAL):
            hermes_turn(live, turn, "anything new")
        (self.store / "project-identity.json").unlink()
        pack = hermes_turn(live, DEFAULT_TURN_INTERVAL, "anything new")
        brief = read_latest_consolidation(self.store, self.hermes)
        self.assertEqual(brief["trigger"], "turn")
        self.assertEqual(brief["recall_candidates"], [])
        self.assertIn("<memory_consolidation", pack)
        self.assertNotIn("_candidate", pack)

    def test_a_saved_brief_is_filtered_again_for_the_readers_project(self) -> None:
        global_record = capture_project_memory_candidate(
            self.store, "The preferred report format is plain text.", scope_kind="user-global",
            source="hermes_model", retention_class="durable",
        )["record"]["record_id"]
        backdate(self.store, global_record, days=45)
        self.provider("desktop", "original")
        original = read_latest_consolidation(self.store, self.hermes)
        self.assertEqual(
            {row["record_id"] for row in original["recall_candidates"]},
            {self.popular, self.forgotten, global_record},
        )
        status = json.loads(omh_memory_handler({"action": "consolidation"}, session_id="original"))
        self.assertEqual(status["recall_candidates"], original["recall_candidates"])
        unbound = json.loads(omh_memory_handler({"action": "consolidation"}, session_id="missing"))
        self.assertEqual(unbound["recall_candidates"], [])
        for session in ("other-project", "unresolved"):
            with self.subTest(session=session), TemporaryDirectory() as tmp:
                cwd = Path(tmp).resolve()
                if session == "other-project":
                    seed_project_identity(cwd, identity="prj:" + "b" * 64)
                reader = self.provider("desktop", session, cwd=cwd)
                pack = hermes_turn(reader, 1, "anything new")
                self.assertIn(f'<stale_candidate record="{global_record}"', pack)
                self.assertIn("The preferred report format is plain text.", pack)
                for hidden in (self.popular, self.forgotten, "Deploys go out", "The old CI", "<promote_candidate"):
                    self.assertNotIn(hidden, pack)
                status = json.loads(omh_memory_handler({"action": "consolidation"}, session_id=session))
                self.assertEqual([row["record_id"] for row in status["recall_candidates"]], [global_record])
                self.assertEqual(read_latest_consolidation(self.store, self.hermes), original)

    def test_a_shared_surface_gets_no_rows(self) -> None:
        # Called directly: the hooks never evaluate on a shared surface at all.
        handoff = self.provider("discord", "discord-1").consolidation_due()
        self.assertTrue(handoff["due"], "the standing reason still fires here")
        self.assertEqual(handoff["recall_candidates"], [])


def capture(store: Path, identity: str, summary: str) -> str:
    payload = capture_project_memory_candidate(
        store, summary, scope_kind="project", scope_ref=identity, source="hermes_model", retention_class="durable"
    )
    assert payload["auto_approved"], payload
    return str(payload["record"]["record_id"])


def backdate(store: Path, record_id: str, *, days: int) -> None:
    path = store / "memory" / "records" / f"{record_id}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["approved_at"] = stamp(days, now=datetime.now(timezone.utc))
    path.write_text(json.dumps(data), encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
