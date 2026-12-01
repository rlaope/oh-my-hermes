"""The "Recent work" section: episodes approved today and yesterday, in a session's first pack.

These pin:

- which records are listed: approved ``episode`` records whose approval falls on
  today's or yesterday's calendar date in the profile's zone, never the UTC
  date; newest first, five lines and a ``+N more`` line;
- where it rides: the first pack of a session on an attended operator console
  only -- never a shared surface, a cron or subagent run, a Kanban worker, or a
  later pack of the same session -- and not at all under ``recent_work: off``;
- what it never repeats: a record the records section shows in full, and a
  record recall would not serve (another scope, an older value of a subject);
- the budget: the whole pack stays within ``PACK_BUDGET_CHARS``, and the list is
  the first section to give way.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()
from omh.plugin_bundle.omh import memory_admission as admission  # noqa: E402
from omh.plugin_bundle.omh.memory_provider import PACK_BUDGET_CHARS, OmhMemoryProvider, fit_prefetch_pack  # noqa: E402
from omh.plugin_bundle.omh.memory_recall_settings import read_recent_work_setting, recent_work_enabled  # noqa: E402
from omh.plugin_bundle.omh.memory_recent_work import (  # noqa: E402
    RECENT_WORK_MAX_ITEMS,
    RECENT_WORK_RENDER_BUDGET_CHARS,
    RECENT_WORK_SUMMARY_CHARS,
    profile_timezone,
    render_recent_work,
    select_recent_episodes,
)
from project_identity_fixture import memory_paths  # noqa: E402
import test_memory_pack_budget as budget_tests  # noqa: E402
from test_memory_open_state import _approved  # noqa: E402
from test_memory_prefetch_canonical import SESSION, approve, rendered_ids  # noqa: E402
from test_memory_provider_hermes_order import hermes_turn  # noqa: E402

RECENT = re.compile(r"<recent_work>.*?</recent_work>", re.DOTALL)
# A zone west of UTC and one east of it, as fixed offsets: Windows has no tz database without tzdata.
NEW_YORK = timezone(timedelta(hours=-5))
SEOUL = timezone(timedelta(hours=9))
UNRELATED = "astronomy telescope eyepiece"


def stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def episode(record_id: str, approved_at: datetime, summary: str = "", **fields: object) -> dict[str, object]:
    return {"record_id": record_id, "record_type": "episode", "approved_at": stamp(approved_at), "summary": summary or f"work {record_id}", **fields}


def recent_lines(pack: str) -> list[str] | None:
    match = RECENT.search(pack)
    return None if match is None else [line for line in match.group(0).splitlines() if line.startswith(("- ", "+"))]


def local_date(moment: datetime) -> str:
    return datetime.fromtimestamp(moment.timestamp()).astimezone().date().isoformat()


class SelectionTests(unittest.TestCase):
    """`select_recent_episodes` with a fixed zone and clock."""

    def select(self, records, *, now: datetime, tz=NEW_YORK, live=None, shown=frozenset()):
        live_ids = live if live is not None else {str(record["record_id"]) for record in records}
        return select_recent_episodes(records, now=now, tz=tz, live_ids=live_ids, shown_ids=shown)

    def test_today_and_yesterday_show_and_two_days_ago_does_not(self) -> None:
        now = datetime(2026, 12, 1, 10, 0, tzinfo=NEW_YORK)
        records = [
            episode("today", now - timedelta(hours=2)),
            episode("yesterday", now - timedelta(days=1)),
            episode("two-days", now - timedelta(days=2)),
        ]
        self.assertEqual(
            self.select(records, now=now),
            [(date(2026, 12, 1), "work today"), (date(2026, 11, 30), "work yesterday")],
        )

    def test_the_local_date_decides_not_the_utc_date(self) -> None:
        # 23:30 on 30 November in New York is 04:30 on 1 December in UTC: yesterday, not today.
        now = datetime(2026, 12, 1, 10, 0, tzinfo=NEW_YORK)
        late = datetime(2026, 11, 30, 23, 30, tzinfo=NEW_YORK)
        self.assertEqual(late.astimezone(timezone.utc).date(), date(2026, 12, 1))
        self.assertEqual(self.select([episode("late", late)], now=now), [(date(2026, 11, 30), "work late")])
        # 23:30 local two evenings back is yesterday in UTC, and still not listed.
        older = datetime(2026, 11, 29, 23, 30, tzinfo=NEW_YORK)
        self.assertEqual(older.astimezone(timezone.utc).date(), date(2026, 11, 30))
        self.assertEqual(self.select([episode("older", older)], now=datetime(2026, 12, 1, 20, 0, tzinfo=NEW_YORK)), [])
        # East of UTC the other way: 08:30 on 30 November in Seoul is the 29th in UTC, and is yesterday.
        early = datetime(2026, 11, 30, 8, 30, tzinfo=SEOUL)
        self.assertEqual(early.astimezone(timezone.utc).date(), date(2026, 11, 29))
        self.assertEqual(self.select([episode("early", early)], now=datetime(2026, 12, 1, 7, 0, tzinfo=SEOUL), tz=SEOUL), [(date(2026, 11, 30), "work early")])

    def test_only_episodes_are_listed(self) -> None:
        now = datetime(2026, 12, 1, 10, 0, tzinfo=NEW_YORK)
        records = [{**episode(f"r-{kind}", now - timedelta(hours=1)), "record_type": kind} for kind in ("fact", "decision", "lesson", "procedure")]
        self.assertEqual(self.select(records, now=now), [])

    def test_newest_first_and_only_live_unshown_unsuperseded_records(self) -> None:
        now = datetime(2026, 12, 1, 10, 0, tzinfo=NEW_YORK)
        records = [
            episode("a", now - timedelta(hours=3)),
            episode("b", now - timedelta(hours=1)),
            episode("retired", now - timedelta(hours=2)),
            episode("shown", now - timedelta(hours=2)),
            episode("superseded", now - timedelta(hours=2), superseded_by={"id": "b"}),
            episode("unstamped", now) | {"approved_at": "not a stamp"},
        ]
        live = {"a", "b", "shown", "superseded", "unstamped"}
        self.assertEqual([summary for _day, summary in self.select(records, now=now, live=live, shown={"shown"})], ["work b", "work a"])


class RenderTests(unittest.TestCase):
    def test_five_lines_then_a_count_of_the_rest(self) -> None:
        episodes = [(date(2026, 12, 1), f"episode {index}") for index in range(8)]
        lines = recent_lines(render_recent_work(episodes))
        self.assertEqual(lines, [f"- 2026-12-01 episode {index}" for index in range(RECENT_WORK_MAX_ITEMS)] + ["+3 more"])

    def test_nothing_to_list_renders_nothing(self) -> None:
        self.assertEqual(render_recent_work([]), "")

    def test_a_long_summary_is_cut_and_the_section_stays_under_its_budget(self) -> None:
        episodes = [(date(2026, 12, 1), "<&>" * 300) for _ in range(9)]
        text = render_recent_work(episodes)
        self.assertLessEqual(len(text), RECENT_WORK_RENDER_BUDGET_CHARS)
        lines = recent_lines(text)
        assert lines is not None
        self.assertEqual(lines[-1], f"+{9 - (len(lines) - 1)} more")
        plain = [(date(2026, 12, 1), "x" * 400) for _ in range(RECENT_WORK_MAX_ITEMS)]
        for line in recent_lines(render_recent_work(plain)) or []:
            self.assertEqual(len(line), len("- 2026-12-01 ") + RECENT_WORK_SUMMARY_CHARS)
            self.assertTrue(line.endswith("…"))


class SettingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()

    def write_config(self, text: str) -> None:
        (self.home / "config.yaml").write_text(text, encoding="utf-8")

    def test_on_by_default_and_off_when_written(self) -> None:
        self.assertTrue(recent_work_enabled(self.home))
        for spelling in ("off", "false", "'off'"):
            with self.subTest(spelling=spelling):
                self.write_config(f"plugins:\n  entries:\n    omh:\n      settings:\n        recent_work: {spelling}\n")
                self.assertFalse(recent_work_enabled(self.home))
        self.write_config("plugins:\n  entries:\n    omh:\n      settings:\n        recent_work: sometimes\n")
        setting = read_recent_work_setting(self.home)
        self.assertEqual((setting["value"], setting["recognized"]), ("on", False))

    def test_the_profile_zone_comes_from_its_config(self) -> None:
        self.assertIsNone(profile_timezone(self.home), "no zone configured: the machine's local zone")
        self.write_config("timezone: America/New_York\n")
        with patch.dict(os.environ, {"HERMES_TIMEZONE": "Asia/Seoul"}):
            zone = profile_timezone(self.home)
        if zone is None:
            self.skipTest("no tz database on this machine")
        self.assertEqual(str(zone), "America/New_York")


class ProviderRecentWorkTests(unittest.TestCase):
    """Hermes' order: initialize, then on_turn_start and prefetch in the same turn."""

    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.root / ".hermes").mkdir()

    def approve_episode(self, summary: str, approved_at: datetime, **capture: object) -> dict:
        return approve(self.root, summary, record_type="episode", captured_at=stamp(approved_at), **capture)

    def start(self, *, platform: str = "cli", session_id: str = SESSION) -> OmhMemoryProvider:
        live = OmhMemoryProvider(self.root / ".omh")
        live.initialize(
            session_id,
            hermes_home=str(self.root / ".hermes"),
            platform=platform,
            agent_context=platform if platform in ("cron", "subagent") else "primary",
            cwd=str(self.root),
        )
        return live

    def test_the_first_pack_lists_today_and_yesterday_and_later_packs_do_not(self) -> None:
        now = datetime.now(timezone.utc)
        self.approve_episode("Shipped the billing export fix", now - timedelta(minutes=5))
        self.approve_episode("Paired on the flaky deploy test", now - timedelta(minutes=10))
        self.approve_episode("Old migration work from last week", now - timedelta(days=3))
        approve(self.root, "The staging database runs postgres", record_type="fact", captured_at=stamp(now - timedelta(minutes=1)))
        live = self.start()
        lines = recent_lines(hermes_turn(live, 1, UNRELATED))
        self.assertEqual(
            lines,
            [
                f"- {local_date(now - timedelta(minutes=5))} Shipped the billing export fix",
                f"- {local_date(now - timedelta(minutes=10))} Paired on the flaky deploy test",
            ],
        )
        live.queue_prefetch(UNRELATED)
        self.assertIsNone(recent_lines(hermes_turn(live, 2, "and then what")))

    def test_shared_background_and_kanban_runs_get_none(self) -> None:
        self.approve_episode("Shipped the billing export fix", datetime.now(timezone.utc) - timedelta(minutes=5))
        for platform in ("discord", "cron", "subagent"):
            with self.subTest(platform=platform):
                self.assertNotIn("<recent_work>", hermes_turn(self.start(platform=platform, session_id=f"{platform}-1"), 1, UNRELATED))
        with patch.dict(os.environ, {"HERMES_KANBAN_TASK": "t_7f3a", "HERMES_SESSION_SOURCE": "kanban"}):
            self.assertNotIn("<recent_work>", hermes_turn(self.start(session_id="kanban-1"), 1, UNRELATED))
        self.assertIn("<recent_work>", hermes_turn(self.start(session_id="console-1"), 1, UNRELATED), "the console still gets it")

    def test_the_off_switch(self) -> None:
        self.approve_episode("Shipped the billing export fix", datetime.now(timezone.utc) - timedelta(minutes=5))
        (self.root / ".hermes" / "config.yaml").write_text(
            "plugins:\n  entries:\n    omh:\n      settings:\n        recent_work: off\n", encoding="utf-8"
        )
        self.assertNotIn("<recent_work>", hermes_turn(self.start(), 1, UNRELATED))

    def test_a_record_the_records_section_shows_is_not_listed_again(self) -> None:
        now = datetime.now(timezone.utc)
        shown = self.approve_episode("Rotated the billing export credentials", now - timedelta(minutes=5))
        self.approve_episode("Paired on the flaky deploy test", now - timedelta(minutes=10))
        pack = hermes_turn(self.start(), 1, "billing export credentials")
        self.assertIn(shown["record_id"], rendered_ids(pack))
        self.assertEqual(recent_lines(pack), [f"- {local_date(now - timedelta(minutes=10))} Paired on the flaky deploy test"])

    def test_records_recall_would_not_serve_are_not_listed(self) -> None:
        now = datetime.now(timezone.utc)
        paths = memory_paths(self.root / ".omh", self.root / ".hermes")
        for summary, minutes in (("Deploy runbook draft one", 30), ("Deploy runbook draft two", 20)):
            # The workflow wrapper takes no subject; the bundle's capture does.
            moment = stamp(now - timedelta(minutes=minutes))
            captured = admission.capture_project_memory_candidate(
                paths.omh_home, summary, record_type="episode", subject="deploy-runbook", stale_after_days=36500, clock=lambda: moment
            )
            admission.approve_project_memory_candidate(paths.omh_home, captured["candidate"]["candidate_id"], approved_by="user", clock=lambda: moment)
        self.approve_episode("Elsewhere project cleanup", now - timedelta(minutes=10), scope_kind="project", scope_ref="elsewhere")
        lines = recent_lines(hermes_turn(self.start(), 1, UNRELATED))
        self.assertEqual(lines, [f"- {local_date(now - timedelta(minutes=20))} Deploy runbook draft two"])

    def test_five_long_episodes_keep_the_pack_within_its_budget(self) -> None:
        now = datetime.now(timezone.utc)
        for index in range(7):
            self.approve_episode(budget_tests._words(f"Episode {index} about billing", 480), now - timedelta(minutes=index + 1))
        pack = hermes_turn(self.start(), 1, UNRELATED)
        lines = recent_lines(pack)
        assert lines is not None
        self.assertEqual(len(lines), RECENT_WORK_MAX_ITEMS + 1)
        self.assertEqual(lines[-1], "+2 more")
        self.assertLessEqual(len(pack), PACK_BUDGET_CHARS)


class WorstCasePackTests(unittest.TestCase):
    """Every other section at its cap, and five long episodes from today."""

    setUp = budget_tests.WorstCasePackTests.setUp

    def test_the_pack_stays_within_budget_with_five_long_episodes(self) -> None:
        paths = memory_paths(self.store, self.hermes)
        for index in range(5):
            _approved(paths, budget_tests._words(f"Episode {index} about the deploy cache", 480), record_type="episode")
        pack = hermes_turn(self.live, 1, budget_tests.QUERY)
        self.assertLessEqual(len(pack), PACK_BUDGET_CHARS)
        self.assertIsNotNone(budget_tests.DIGEST.search(pack), "the digest still rides")
        lines = recent_lines(pack)
        assert lines is not None
        # The query matches every episode: those the records section shows are not listed again.
        records = re.search(r"<memory_records>.*?</memory_records>", pack, re.DOTALL)
        assert records is not None
        shown = set(re.findall(r"Episode (\d) about", records.group(0)))
        listed = {number for line in lines for number in re.findall(r"Episode (\d) about", line)}
        self.assertTrue(shown and listed)
        self.assertEqual(shown & listed, set())
        self.assertEqual(shown | listed, {str(index) for index in range(5)})


class FitTests(unittest.TestCase):
    """`fit_prefetch_pack`: the list is whole or absent, and goes before index lines."""

    def fit(self, *, budget: int, recent_work: str):
        index_items = [f"  <block label=\"b{index}\">{'i' * 40}</block>" for index in range(12)]
        system_items = [f"  <block><value>{'s' * 900}</value></block>" for _ in range(4)]
        return fit_prefetch_pack(
            render_system=lambda cap: ((text := budget_tests._stub_section("memory_blocks", system_items, cap)), text.count("<value>")),
            render_index=lambda cap: budget_tests._stub_section("memory_block_index", index_items, cap),
            render_brief=lambda rows: "",
            records="R" * 2000,
            reminder="",
            digest="D" * 300,
            budget=budget,
            recent_work=recent_work,
        )

    def test_whole_when_there_is_room_and_dropped_before_the_index(self) -> None:
        recent = "<recent_work>\n" + "W" * 900 + "\n</recent_work>"
        roomy = self.fit(budget=PACK_BUDGET_CHARS, recent_work=recent)
        self.assertEqual(roomy.recent_work, recent)
        self.assertIn(recent, roomy.text)
        self.assertLessEqual(len(roomy.text), PACK_BUDGET_CHARS)
        tight = self.fit(budget=2000 + 300 + 600 + 3000, recent_work=recent)
        self.assertEqual(tight.recent_work, "")
        self.assertTrue(tight.index, "the index keeps its lines when the list alone frees the floor")
        self.assertLessEqual(len(tight.text), 2000 + 300 + 600 + 3000)


if __name__ == "__main__":
    unittest.main()
