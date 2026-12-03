from __future__ import annotations

import json
import unicodedata
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from _cli_harness import run_cli
from project_identity_fixture import seed_project_identity
from omh.paths import resolve_paths
from omh.profiles.setup import write_setup_profile


def snapshot(root: Path) -> dict[str, int | None]:
    state: dict[str, int | None] = {}
    for path in sorted(root.rglob("*")):
        key = path.relative_to(root).as_posix()
        state[key] = path.stat().st_mtime_ns if path.is_file() else None
    return state


class MemoryListCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        seed_project_identity(self.root)
        self.omh = self.root / "omh"
        self.homes = ["--omh-home", str(self.omh), "--hermes-home", str(self.root / "hermes")]
        # auto-safe would approve every capture at once; review-first keeps candidates pending.
        write_setup_profile(resolve_paths(self.omh, self.root / "hermes"), memory_mode="review-first")

    def cli(self, *arguments: str) -> tuple[int, str, str]:
        return run_cli([*self.homes, *arguments])

    def memory(self, *arguments: str) -> dict:
        status, stdout, stderr = self.cli("memory", *arguments)
        self.assertEqual(status, 0, stderr or stdout)
        return json.loads(stdout)

    def approved(self, summary: str) -> str:
        candidate = self.memory("capture", summary)["candidate"]["candidate_id"]
        card = self.memory("review", "--candidate", candidate)["cards"][0]
        result = self.memory("approve", candidate, "--candidate-revision", card["review_revision"])
        return result["record"]["record_id"]

    def seed(self) -> dict[str, str]:
        first = self.approved("Release checklist requires tests")
        second = self.approved("체크리스트는 배포 전에 확인한다")
        pending = self.memory("capture", "Pending candidate about caching")["candidate"]["candidate_id"]
        archive = self.omh / "memory" / "archive"
        archive.mkdir(parents=True, exist_ok=True)
        (archive / "rec_old.json").write_text(
            json.dumps({
                "record_id": "rec_old", "record_type": "fact", "summary": "Retired fact",
                "tags": ["old"], "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-02T00:00:00Z",
            }),
            encoding="utf-8",
        )
        self.memory("pin", first)
        return {"first": first, "second": second, "pending": pending}

    def listing(self, *arguments: str) -> dict:
        return self.memory("list", "--json", *arguments)

    def test_counts_states_and_pin(self) -> None:
        ids = self.seed()
        payload = self.listing()
        self.assertEqual(payload["schema_version"], "omh_memory_list/v1")
        self.assertTrue(payload["omh_home_is_shared"])
        self.assertEqual(
            payload["counts"],
            {"records": 2, "candidates": 1, "archive": 1, "pins": 1, "pin_limit": 12},
        )
        self.assertEqual(payload["skipped"], 0)
        self.assertFalse(payload["truncated"])
        states = sorted(item["state"] for item in payload["items"])
        self.assertEqual(states, ["archived", "candidate", "record", "record"])
        pinned = [item for item in payload["items"] if item["pinned"]]
        self.assertEqual([item["record_id"] for item in pinned], [ids["first"]])
        candidate = next(item for item in payload["items"] if item["state"] == "candidate")
        self.assertEqual(candidate["candidate_id"], ids["pending"])

    def test_query_matches_korean_across_unicode_forms(self) -> None:
        ids = self.seed()
        cases = (
            (unicodedata.normalize("NFD", "체크리스트"), ids["second"]),
            ("ＲＥＬＥＡＳＥ", ids["first"]),
        )
        for needle, expected in cases:
            payload = self.listing("--query", needle)
            found = {item.get("record_id") for item in payload["items"]}
            self.assertIn(expected, found, needle)
        self.assertEqual(self.listing("--query", "zzz-no-match")["items"], [])

    def test_malformed_file_is_skipped_and_never_printed(self) -> None:
        self.seed()
        broken = self.omh / "memory" / "candidates" / "broken.json"
        broken.write_text('{"secret-marker": ', encoding="utf-8")
        status, stdout, _stderr = self.cli("memory", "list", "--json")
        self.assertEqual(status, 0)
        payload = json.loads(stdout)
        self.assertEqual(payload["skipped"], 1)
        self.assertEqual(len(payload["items"]), 4)
        self.assertNotIn("secret-marker", stdout)

    def test_limit_and_truncated(self) -> None:
        self.seed()
        payload = self.listing("--limit", "2")
        self.assertEqual(len(payload["items"]), 2)
        self.assertTrue(payload["truncated"])
        self.assertEqual(payload["counts"]["records"], 2)
        status, _stdout, _stderr = self.cli("memory", "list", "--json", "--limit", "2001")
        self.assertNotEqual(status, 0)

    def test_include_candidates_only(self) -> None:
        self.seed()
        payload = self.listing("--include", "candidates")
        self.assertEqual([item["state"] for item in payload["items"]], ["candidate"])
        self.assertEqual(payload["counts"]["records"], 2)

    def test_text_output_without_json(self) -> None:
        self.seed()
        status, stdout, _stderr = run_cli([*self.homes, "memory", "list"], output_json=False)
        self.assertEqual(status, 0)
        self.assertIn("archived", stdout)
        self.assertIn("Retired fact", stdout)

    def test_listing_changes_nothing_in_the_store(self) -> None:
        self.seed()
        memory = self.omh / "memory"
        (memory / "usage.json").write_text("{}", encoding="utf-8")
        (memory / "served.json").write_text("{}", encoding="utf-8")
        (memory / "candidates" / "broken.json").write_text("{", encoding="utf-8")
        before = snapshot(self.omh)
        self.listing()
        self.listing("--include", "archive", "--query", "retired")
        self.cli("memory", "list")
        self.assertEqual(snapshot(self.omh), before)


if __name__ == "__main__":
    unittest.main()
