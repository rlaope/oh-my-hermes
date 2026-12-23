"""team_unit_state reads every part state an old `omh_team/v1` record can hold.

F7 retired the team engine and its unit test (`test_the_part_state_mirrors_the_team_records_own`,
which compared against `workflows.team.unit_state`). The reader stays, for records left on disk by an
earlier version; the final review of 23f3f0596 found it had lost its only direct test.
"""

from __future__ import annotations

import unittest

from _local_package import load_local_package

load_local_package()
from omh.plugin_bundle.omh.delegation_graph import team_unit_state  # noqa: E402

CASES = (
    ("blocked wins over any attempt", {"blocked": True, "attempts": [{"check": {"outcome": "passed"}}]}, "blocked"),
    ("no attempt yet", {"attempts": []}, "waiting"),
    ("no attempts key", {}, "waiting"),
    ("an attempt that is not a record", {"attempts": ["x"]}, "waiting"),
    ("a passed check", {"attempts": [{"check": {"outcome": "passed"}, "returned_at": 2}]}, "accepted"),
    ("returned, check not passed", {"attempts": [{"check": {"outcome": "failed"}, "returned_at": 2}]}, "awaiting_check"),
    ("returned, no check", {"attempts": [{"returned_at": 2}]}, "awaiting_check"),
    ("a second attempt in flight", {"attempts": [{"n": 1}, {"n": 2, "dispatch": {"id": "d"}}]}, "repairing"),
    ("dispatched", {"attempts": [{"n": 1, "dispatch": {"id": "d"}}]}, "dispatched"),
    ("prepared only", {"attempts": [{"n": 1}]}, "prepared"),
)


class TeamUnitStateTests(unittest.TestCase):
    def test_every_state_an_old_record_can_hold(self) -> None:
        for label, unit, state in CASES:
            with self.subTest(label):
                self.assertEqual(team_unit_state(unit), state)

    def test_only_the_last_attempt_counts(self) -> None:
        unit = {"attempts": [{"check": {"outcome": "passed"}, "returned_at": 1}, {"n": 2}]}
        self.assertEqual(team_unit_state(unit), "repairing")


if __name__ == "__main__":
    unittest.main()
