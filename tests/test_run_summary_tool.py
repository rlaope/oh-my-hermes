"""Contracts for the localized end-of-run summary tool.

A finished workflow run closes with two lines — elapsed seconds and token
usage — rendered from Hermes' own session accounting in state.db, never from
numbers the model estimated. The tool aggregates the calling session plus
its direct delegate_task children and localizes the labels (en/ko/ja/zh).
"""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from omh.plugin_bundle.omh.tools.run_summary_tool import omh_run_summary_handler


def _build_state_db(home: Path, sessions: list[dict]) -> None:
    home.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(home / "state.db")
    connection.execute(
        """
        CREATE TABLE sessions (
            id TEXT PRIMARY KEY, parent_session_id TEXT, model TEXT,
            started_at REAL, ended_at REAL, input_tokens INTEGER,
            output_tokens INTEGER, cache_read_tokens INTEGER,
            reasoning_tokens INTEGER, api_call_count INTEGER,
            actual_cost_usd REAL, estimated_cost_usd REAL
        )
        """
    )
    connection.execute(
        "CREATE TABLE session_model_usage (session_id TEXT, model TEXT, first_seen REAL, "
        "task TEXT DEFAULT '', cost_status TEXT)"
    )
    for row in sessions:
        connection.execute(
            "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row["id"],
                row.get("parent"),
                row.get("model", ""),
                row.get("started_at"),
                row.get("ended_at"),
                row.get("input_tokens", 0),
                row.get("output_tokens", 0),
                row.get("cache_read_tokens", 0),
                row.get("reasoning_tokens", 0),
                row.get("api_call_count", 0),
                row.get("actual_cost_usd", 0.0),
                row.get("estimated_cost_usd", 0.0),
            ),
        )
        for index, model in enumerate(row.get("usage_models", [])):
            connection.execute(
                "INSERT INTO session_model_usage (session_id, model, first_seen) VALUES (?, ?, ?)",
                (row["id"], model, (row.get("started_at") or 0.0) + index),
            )
    connection.commit()
    connection.close()


class RunSummaryToolTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name) / "hermes"
        _build_state_db(
            self.home,
            [
                {
                    "id": "20260819_100000_main01",
                    "model": "gpt-5.6-sol",
                    "started_at": 1_000_000.0,
                    "ended_at": 1_002_741.0,
                    "input_tokens": 4_000_000,
                    "output_tokens": 700_000,
                    "reasoning_tokens": 90_000,
                    "api_call_count": 40,
                    "actual_cost_usd": 1.25,
                    "usage_models": ["gpt-5.6-sol"],
                },
                {
                    "id": "20260819_100200_child1",
                    "parent": "20260819_100000_main01",
                    "model": "glm-5.2-ultrafast",
                    "started_at": 1_000_100.0,
                    "ended_at": 1_001_000.0,
                    "input_tokens": 100_000,
                    "output_tokens": 49_639,
                    "api_call_count": 6,
                    "estimated_cost_usd": 0.10,
                    "usage_models": ["glm-5.2-ultrafast"],
                },
                {
                    "id": "20260819_090000_other",
                    "started_at": 999_000.0,
                    "input_tokens": 5,
                    "output_tokens": 5,
                },
            ],
        )

    def _call(self, **args) -> dict:
        return json.loads(
            omh_run_summary_handler(
                {"hermes_home": str(self.home), **args},
                session_id="20260819_100000_main01",
            )
        )

    def _set_cache_read(self, session_id: str, tokens: int) -> None:
        connection = sqlite3.connect(self.home / "state.db")
        connection.execute("UPDATE sessions SET cache_read_tokens = ? WHERE id = ?", (tokens, session_id))
        connection.commit()
        connection.close()

    def _zero_input_everywhere(self) -> None:
        connection = sqlite3.connect(self.home / "state.db")
        connection.execute("UPDATE sessions SET input_tokens = 0")
        connection.commit()
        connection.close()

    def test_the_korean_summary_matches_the_owner_format(self):
        result = self._call(language="ko")
        self.assertEqual(result["status"], "observed")
        self.assertEqual(result["elapsed_seconds"], 2741)
        self.assertEqual(result["tokens_used"], 4_849_639)
        self.assertEqual(result["models_used"], ["gpt-5.6-sol", "glm-5.2-ultrafast"])
        self.assertEqual(
            result["summary_text"],
            "소요 시간: 2,741초\n토큰 사용량: 4,849,639\n사용 모델: gpt-5.6-sol, glm-5.2-ultrafast",
        )

    def test_every_supported_language_renders_all_lines(self):
        models = "gpt-5.6-sol, glm-5.2-ultrafast"
        expected = {
            "en": f"Elapsed time: 2,741s\nTokens used: 4,849,639\nModels used: {models}",
            "ja": f"所要時間: 2,741秒\nトークン使用量: 4,849,639\n使用モデル: {models}",
            "zh": f"耗时: 2,741秒\nToken 使用量: 4,849,639\n使用模型: {models}",
        }
        for language, text in expected.items():
            with self.subTest(language=language):
                self.assertEqual(self._call(language=language)["summary_text"], text)

    def test_roles_stay_with_each_session_without_changing_totals(self):
        before = self._call()
        parent, child = "20260819_100000_main01", "20260819_100200_child1"
        with sqlite3.connect(self.home / "state.db") as db:
            db.executemany("INSERT INTO session_model_usage VALUES (?, ?, ?, ?, ?)", [
                (parent, "reviewer", 10, "background_review", None),
                (parent, "reviewer", 11, "compression", None),
                (child, "reviewer", 12, "", None),
                (child, "compressor", 13, "compression", None),
                (parent, "voice", 14, "voice_chat", None),
                (child, "routed", 15, "new_route", "included"),
                ("20260819_090000_other", "outside", 16, "compression", None),
            ])
        db.close()
        result = self._call()
        self.assertEqual(result["tokens_used"], before["tokens_used"])
        self.assertEqual(result["breakdown"], before["breakdown"])
        self.assertEqual(result["models_used_scope"], "all_observed")
        self.assertEqual(result["models_used"],
                         ["reviewer", "compressor", "voice", "routed", "gpt-5.6-sol", "glm-5.2-ultrafast"])
        self.assertEqual([(r["session_id"], r["model"], r["role"]) for r in result["model_usage"]], [
            (parent, "reviewer", "auxiliary"), (child, "reviewer", "main"),
            (child, "compressor", "auxiliary"), (parent, "voice", "main"), (child, "routed", "main"),
            (parent, "gpt-5.6-sol", "main"), (child, "glm-5.2-ultrafast", "main"),
        ])
        self.assertEqual(result["summary_text"].splitlines()[-2:], [
            "Main models: reviewer, voice, routed, gpt-5.6-sol, glm-5.2-ultrafast",
            "Auxiliary models: reviewer, compressor",
        ])

    def test_auxiliary_only_usage_never_supplies_a_main_model(self):
        with sqlite3.connect(self.home / "state.db") as db:
            db.execute("UPDATE session_model_usage SET task='compression', model='small'")
        db.close()
        for language, label in (("en", "Auxiliary models"), ("ko", "보조 모델"),
                                ("ja", "補助モデル"), ("zh", "辅助模型")):
            with self.subTest(language=language):
                result = self._call(language=language)
                self.assertEqual(result["summary_text"].splitlines()[2:], [f"{label}: small"])
                self.assertEqual([row["role"] for row in result["model_usage"]], ["auxiliary", "auxiliary"])

    def test_legacy_usage_keeps_the_models_but_marks_roles_unknown(self):
        with sqlite3.connect(self.home / "state.db") as db:
            db.execute("ALTER TABLE session_model_usage DROP COLUMN task")
        db.close()
        result = self._call(language="ko")
        self.assertEqual(result["models_used_scope"], "unknown")
        self.assertEqual([row["role"] for row in result["model_usage"]], ["unknown", "unknown"])
        self.assertEqual(result["summary_text"].splitlines()[-1],
                         "사용 모델(역할 미상): gpt-5.6-sol, glm-5.2-ultrafast")

    def test_a_missing_task_value_is_not_the_empty_main_task(self):
        with sqlite3.connect(self.home / "state.db") as db:
            db.execute("ALTER TABLE session_model_usage DROP COLUMN cost_status")
            db.execute("UPDATE session_model_usage SET task=NULL WHERE session_id='20260819_100200_child1'")
        db.close()
        result = self._call()
        self.assertEqual(result["models_used_scope"], "unknown")
        self.assertEqual(result["summary_text"].splitlines()[2:], [
            "Main models: gpt-5.6-sol", "Models used (role unknown): glm-5.2-ultrafast",
        ])

    def test_session_bindings_are_not_observed_main_calls(self):
        with sqlite3.connect(self.home / "state.db") as db:
            db.execute("DROP TABLE session_model_usage")
        db.close()
        result = self._call()
        self.assertEqual(result["models_used_scope"], "session_bound")
        self.assertEqual(result["models_used"], ["gpt-5.6-sol", "glm-5.2-ultrafast"])
        self.assertEqual(result["model_usage"], [])
        self.assertIn("Session models (usage unknown):", result["summary_text"])

    def test_the_cache_line_shows_the_read_share_of_all_prompt_tokens(self):
        # Fixture: input 4,100,000 uncached (4,000,000 + 100,000) + 900,000 cache_read.
        self._set_cache_read("20260819_100000_main01", 900_000)
        result = self._call(language="en")
        # 900,000 / (4,100,000 + 900,000) = 18%
        self.assertIn(
            "Prompt cache: 18% of input read from cache (900,000 tokens)",
            result["summary_text"].splitlines(),
        )
        self.assertEqual(result["breakdown"]["cache_read_share"], 0.18)
        tokens_index = result["summary_text"].splitlines().index("Tokens used: 4,849,639")
        self.assertTrue(result["summary_text"].splitlines()[tokens_index + 1].startswith("Prompt cache:"))

    def test_the_cache_line_is_absent_without_cache_reads(self):
        result = self._call(language="en")
        self.assertNotIn("Prompt cache", result["summary_text"])
        self.assertIsNone(result["breakdown"]["cache_read_share"])

    def test_a_prompt_read_wholly_from_cache_shows_one_hundred_percent(self):
        self._zero_input_everywhere()
        self._set_cache_read("20260819_100000_main01", 900_000)
        result = self._call(language="en")
        self.assertIn("Prompt cache: 100% of input read from cache (900,000 tokens)", result["summary_text"].splitlines())
        self.assertEqual(result["breakdown"]["cache_read_share"], 1.0)

    def test_the_percent_is_rounded_once_from_the_unrounded_share(self):
        # 5,051 read of 10,000 prompt tokens is 50.51%: rounding the 0.505 field again would print 50%.
        self._zero_input_everywhere()
        connection = sqlite3.connect(self.home / "state.db")
        connection.execute("UPDATE sessions SET input_tokens = 0, cache_read_tokens = 0")
        connection.execute("UPDATE sessions SET input_tokens = 4949, cache_read_tokens = 5051 WHERE id = ?",
                           ("20260819_100000_main01",))
        connection.commit()
        connection.close()
        result = self._call(language="en")
        self.assertIn("Prompt cache: 51% of input read from cache (5,051 tokens)", result["summary_text"].splitlines())
        self.assertEqual(result["breakdown"]["cache_read_share"], 0.505)

    def test_an_exact_half_percent_rounds_up(self):
        # 5,750 of 10,000 is exactly 57.5%; float math puts 100 * 0.575 just under 57.5.
        connection = sqlite3.connect(self.home / "state.db")
        connection.execute("UPDATE sessions SET input_tokens = 0, cache_read_tokens = 0")
        connection.execute("UPDATE sessions SET input_tokens = 4250, cache_read_tokens = 5750 WHERE id = ?",
                           ("20260819_100000_main01",))
        connection.commit()
        connection.close()
        result = self._call(language="en")
        self.assertIn("Prompt cache: 58% of input read from cache (5,750 tokens)", result["summary_text"].splitlines())

    def test_every_language_has_a_cache_label(self):
        self._set_cache_read("20260819_100000_main01", 900_000)
        expected = {
            "en": "Prompt cache: 18% of input read from cache (900,000 tokens)",
            "ko": "프롬프트 캐시: 입력의 18%를 캐시에서 읽음 (900,000 토큰)",
            "ja": "プロンプトキャッシュ: 入力の18%をキャッシュから読み込み (900,000 トークン)",
            "zh": "提示缓存: 输入的18%从缓存读取 (900,000 Token)",
        }
        for language, text in expected.items():
            with self.subTest(language=language):
                lines = self._call(language=language)["summary_text"].splitlines()
                self.assertEqual(lines[2], text)
                self.assertEqual(len(lines), 4)

    def test_children_are_included_and_unrelated_sessions_are_not(self):
        breakdown = self._call(language="en")["breakdown"]
        self.assertEqual(breakdown["subagent_sessions"], 1)
        self.assertEqual(breakdown["input_tokens"], 4_100_000)
        self.assertEqual(breakdown["output_tokens"], 749_639)
        self.assertEqual(breakdown["api_calls"], 46)
        self.assertAlmostEqual(breakdown["cost_usd"], 1.35)

    def test_a_finished_dag_run_closes_with_its_goal_verdict_from_the_record(self):
        from omh.plugin_bundle.omh import dag_run

        omh_home = Path(self._tmp.name) / "omh"
        prompt = "TASK: t\nDELIVERABLE: d\nSCOPE: s\nVERIFY: v\nSTOP WHEN: w"
        record = dag_run.new_record("20260819_100000_main01", "export", "export", "", [
            {"id": "api", "label": "Export API", "category": "quick", "prompt": prompt, "write_scope": ["a.py"]},
            {"id": "check", "label": "Check the export", "category": "quick", "prompt": prompt,
             "depends_on": ["api"], "role": "verify"},
        ], 1_000_000.0)
        path = dag_run.record_path(omh_home, "20260819_100000_main01", "export")
        path.parent.mkdir(parents=True)

        def settle_all(outcomes: dict[str, str]) -> None:
            for item in record["nodes"]:
                item["attempts"] = [{"n": 1, "handed_out_at": 1.0, "outcome": outcomes[item["id"]]}]
            dag_run.write_run(path, record)

        settle_all({"api": "accepted", "check": ""})  # the verify node is still out: no closing line yet
        running = self._call(language="en", omh_home=str(omh_home))
        self.assertNotIn("dag_goal", running)
        self.assertNotIn("Goal check", running["summary_text"])
        settle_all({"api": "accepted", "check": "accepted"})
        verified = self._call(language="en", omh_home=str(omh_home))
        self.assertEqual(verified["summary_text"].splitlines()[-1], "Goal check (DAG export): verified")
        record["nodes"][1]["role"] = "build"  # the same run with no verify node: done, and not verified
        settle_all({"api": "accepted", "check": "accepted"})
        unverified = self._call(language="ko", omh_home=str(omh_home))
        self.assertEqual(unverified["summary_text"].splitlines()[-1], "목표 검증 (DAG export): unverified")
        self.assertEqual(unverified["dag_goal"], {"run": "export", "name": "export", "state": "done",
                                                  "verdict": "unverified", "reasons": ["no_verification_node"],
                                                  "claim_boundary": dag_run.VERDICT_CLAIM_BOUNDARY})
        self.assertIn("Not observed verification", unverified["dag_goal"]["claim_boundary"])

    def test_an_unknown_language_falls_back_to_english(self):
        self.assertTrue(self._call(language="fr")["summary_text"].startswith("Elapsed time:"))

    def test_a_missing_session_row_reports_not_observed(self):
        result = json.loads(
            omh_run_summary_handler(
                {"hermes_home": str(self.home), "session_id": "nope"},
            )
        )
        self.assertEqual(result["status"], "not_observed")

    def test_no_session_id_at_all_is_an_explicit_error_not_a_guess(self):
        result = json.loads(omh_run_summary_handler({"hermes_home": str(self.home)}))
        self.assertEqual(result["status"], "no_session")
        self.assertIn("claim_boundary", result)


class RunSummaryUnmeasuredElapsedTest(unittest.TestCase):
    """A session row with no recorded start time never observed starting.

    `started_at` is the one field on the row that can genuinely be absent.
    The summary must say "unknown" for it -- never a fabricated `0s` that
    reads as a run that took no time at all.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name) / "hermes"
        _build_state_db(
            self.home,
            [
                {
                    "id": "20260830_100000_nostart",
                    "started_at": None,
                    "input_tokens": 1_234,
                    "output_tokens": 567,
                    "usage_models": ["gpt-5.6-sol"],
                },
            ],
        )

    def _call(self, **args) -> dict:
        return json.loads(
            omh_run_summary_handler(
                {"hermes_home": str(self.home), **args},
                session_id="20260830_100000_nostart",
            )
        )

    def test_elapsed_seconds_is_none_not_a_fabricated_zero(self):
        result = self._call(language="en")
        self.assertEqual(result["status"], "observed")
        self.assertIsNone(result["elapsed_seconds"])

    def test_summary_text_renders_the_word_unknown(self):
        result = self._call(language="en")
        self.assertEqual(
            result["summary_text"],
            "Elapsed time: unknown\nTokens used: 1,801\nModels used: gpt-5.6-sol",
        )

    def test_unknown_elapsed_is_not_localized_but_labels_still_are(self):
        result = self._call(language="ko")
        self.assertEqual(
            result["summary_text"],
            "소요 시간: unknown\n토큰 사용량: 1,801\n사용 모델: gpt-5.6-sol",
        )

    def test_measured_tokens_are_unaffected_by_unmeasured_elapsed(self):
        result = self._call(language="en")
        self.assertEqual(result["tokens_used"], 1_801)
        self.assertEqual(result["breakdown"]["input_tokens"], 1_234)
        self.assertEqual(result["breakdown"]["output_tokens"], 567)


if __name__ == "__main__":
    unittest.main()
