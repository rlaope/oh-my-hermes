from __future__ import annotations

import unittest

from _local_package import load_local_package

load_local_package()

import _skill_contracts as contracts
import _skill_routes as routes

SKILL = "data-pipelines"
REFERENCE_PATH = "references/pipeline-method.md"


class DataPipelinesCatalogTests(unittest.TestCase):
    """#1565: idempotency and replay are outputs of their own, not advice appended to a plan."""

    def test_idempotency_and_replay_are_first_class_outputs(self) -> None:
        mine = contracts.definition(SKILL)
        self.assertIn("idempotency_contract/v1", mine.expected_outputs)
        self.assertIn("replay_backfill_plan/v1", mine.expected_outputs)
        contracts.assert_one_expectation_per_output(self, mine)
        replay = next(line for line in mine.artifact_expectations if line.startswith("replay_backfill_plan/v1"))
        self.assertIn("writes through the idempotency contract", replay)

    def test_no_replay_without_an_idempotency_contract(self) -> None:
        mine = contracts.definition(SKILL)
        self.assertTrue(mine.safety_rules[0].startswith("Never plan a replay or backfill without an idempotency contract"))
        self.assertTrue(mine.safety_rules[1].startswith("Bound every replay and backfill by window and target"))
        self.assertIn("Every replay or backfill is bounded by window and target.", mine.final_checklist)

    def test_the_reference_gives_every_idempotency_pattern_its_double_write(self) -> None:
        table = contracts.reference(SKILL, REFERENCE_PATH).split("## 1. Idempotency", 1)[1].split("## 2.", 1)[0]
        rows = [line for line in table.splitlines() if line.startswith("| ") and not line.startswith("| Pattern") and "---" not in line]
        self.assertEqual(len(rows), 4)
        for row in rows:
            with self.subTest(row=row.split("|")[1]):
                self.assertTrue(all(cell.strip() for cell in row.strip("|").split("|")))
        self.assertIn("Rerun one partition and confirm nothing changes", contracts.reference(SKILL, REFERENCE_PATH))
        body = contracts.body(SKILL)
        self.assertIn(REFERENCE_PATH, body)

    def test_backend_names_the_other_side(self) -> None:
        backend = [text for text in contracts.definition("backend").do_not_use_when if f"`{SKILL}`" in text]
        self.assertEqual(len(backend), 1)
        mine = contracts.definition(SKILL).do_not_use_when
        for sibling in ("backend", "data-analysis", "relational-db", "memory-sync"):
            with self.subTest(sibling=sibling):
                self.assertEqual(len([text for text in mine if f"`{sibling}`" in text]), 1)


class DataPipelinesRoutingTests(unittest.TestCase):
    def test_the_issue_row_and_the_pipeline_asks_dispatch_here(self) -> None:
        routes.assert_dispatch(self, SKILL, (
            "our airflow etl backfill is producing duplicate events",
            "replay the last three days of kafka events into the warehouse without double counting",
            "the dbt model changed its schema, what breaks downstream",
            "make this spark job idempotent so a rerun does not duplicate rows",
            "which dashboards depend on this dbt model",
            "we need a data backfill for last month",
        ))

    def test_the_same_words_elsewhere_stay_away(self) -> None:
        routes.assert_no_dispatch_or_candidate(self, SKILL, (
            "my family lineage goes back to scotland",
            "we need to backfill the open position on the team",
            "I have duplicate events in my calendar",
            "sync my memory with the latest notes",
            "the pipeline for new sales leads is empty this quarter",
            "what is etl",
        ))

    def test_everyday_phrases_need_a_word_of_data_engineering(self) -> None:
        routes.assert_withdrawals(self, SKILL, (
            ("we need to backfill the open position on the team", True),
            ("my family lineage goes back to scotland", True),
            ("backfill the events table for march", False),
            ("we need a data backfill for last month", False),
            ("show me the lineage of the orders table", False),
        ))


if __name__ == "__main__":
    unittest.main()
