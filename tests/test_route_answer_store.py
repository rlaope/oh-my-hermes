"""Kept record-store and scorer tests of the retired `omh_route_answer` tool (F7).

Recording an answer to a route question, and what the record may claim.

`omh_route_answer` writes one `route_question_answer/v1` per (session,
question). The record is not a routing decision and changes nothing; it exists
so an answerer can be SCORED, which is why the row it embeds is the shape
`omh chat route-questions score --answers <dir>` already reads. The parity
cases below pin that shape against its producer in core, because the bundle
restates the vocabulary as literals and a drift there would be a record the
scorer silently counts as malformed.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from _local_package import load_local_package

load_local_package()
from omh.plugin_bundle.omh.route_answer_store import (  # noqa: E402
    ANSWER_ROW_SCHEMA_VERSION,
    FITS_CLARIFY_THRESHOLD,
    FITS_DISPATCH_THRESHOLD,
    MAX_NOTE_CHARS,
    MAX_ROUTE_ANSWER_RECORDS,
    ROUTE_ANSWER_SCHEMA_VERSION,
    RouteAnswerStoreError,
    RouteAnswerValidationError,
    build_route_answer_record,
    confidence_source_for,
    resolve_action,
    route_answer_dir,
    write_route_answer,
)
from omh.quality.routing_question_corpus import (  # noqa: E402
    ROUTE_QUESTION_ANSWER_SCHEMA_VERSION,
    ROUTING_QUESTION_ANSWERS_SCHEMA_VERSION,
    build_routing_question_corpus,
    read_answer_source,
    resolve_answer_action,
    score_routing_question_answers,
)
from omh.routing.chat import route_chat_message, routing_record_payload  # noqa: E402
from omh.routing.route_question import (  # noqa: E402
    FITS_CLARIFY_THRESHOLD as CORE_FITS_CLARIFY,
    FITS_DISPATCH_THRESHOLD as CORE_FITS_DISPATCH,
    message_digest,
)

UNDECIDABLE_MESSAGE = "main पर बिल्ड क्यों फेल हो रहा है"


def _digest(source: str = "hermes") -> str:
    return str(
        route_chat_message(UNDECIDABLE_MESSAGE, source=source)["route_question"]["question_digest"]
    )


class ParityWithTheScorerTests(unittest.TestCase):
    """The bundle restates core's vocabulary; these are the pins on the drift."""

    def test_the_record_and_row_schema_strings_match_their_readers(self) -> None:
        self.assertEqual(ROUTE_ANSWER_SCHEMA_VERSION, ROUTE_QUESTION_ANSWER_SCHEMA_VERSION)
        self.assertEqual(ANSWER_ROW_SCHEMA_VERSION, ROUTING_QUESTION_ANSWERS_SCHEMA_VERSION)

    def test_the_thresholds_match_the_question_they_answer(self) -> None:
        self.assertEqual(FITS_DISPATCH_THRESHOLD, CORE_FITS_DISPATCH)
        self.assertEqual(FITS_CLARIFY_THRESHOLD, CORE_FITS_CLARIFY)

    def test_the_action_is_resolved_the_way_the_scorer_resolves_it(self) -> None:
        cases = (
            ({"plan": 0.95}, "plan"),
            ({"plan": 0.6}, "plan"),
            ({"plan": 0.1}, "plan"),
            ({}, "plan"),
            ({}, "none"),
            ({"plan": 0.0, "deep-interview": 0.51}, "none"),
        )
        for fits, choice in cases:
            with self.subTest(fits=fits, choice=choice):
                answers: dict[str, object] = {"route_choice": {"choice": choice}}
                answers.update({f"fits::{skill}": {"noul": value} for skill, value in fits.items()})
                expected, _ = resolve_answer_action(
                    answers,
                    fits_dispatch=CORE_FITS_DISPATCH,
                    fits_clarify=CORE_FITS_CLARIFY,
                )

                self.assertEqual(resolve_action(fits, choice), expected)


class RouteAnswerRecordTests(unittest.TestCase):
    def test_a_main_model_answer_is_self_reported(self) -> None:
        record = build_route_answer_record(
            question_digest="ab12", answered_by="main_model", route_choice="plan"
        )

        self.assertEqual(record["confidence_source"], "self_reported")
        self.assertEqual(confidence_source_for("main_model"), "self_reported")

    def test_a_plugin_answer_is_declared_by_the_answerer(self) -> None:
        record = build_route_answer_record(
            question_digest="ab12", answered_by="jev_plugin", route_choice="plan"
        )

        self.assertEqual(record["confidence_source"], "answerer_declared")
        self.assertNotIn("calibrated", json.dumps(record))

    def test_the_claim_boundary_refuses_execution_evidence(self) -> None:
        record = build_route_answer_record(
            question_digest="ab12", answered_by="main_model", route_choice="none"
        )

        self.assertIn("not execution, review, CI, or merge evidence", record["claim_boundary"])
        self.assertIn("does not change the route", record["claim_boundary"])

    def test_the_record_and_its_row_both_name_the_request(self) -> None:
        """The digest covers the shortlist, and one shortlist serves every
        request the router could not place, so the digest alone joins an answer
        to the wrong corpus item. The row repeats the hash because a row read
        out of a JSONL file arrives without the record around it."""
        digest = message_digest(UNDECIDABLE_MESSAGE)
        record = build_route_answer_record(
            question_digest="ab12",
            answered_by="main_model",
            route_choice="plan",
            message_sha256=digest,
        )

        self.assertEqual(record["message_sha256"], digest)
        self.assertEqual(record["answer"]["message_sha256"], digest)

    def test_an_unidentified_request_is_an_empty_hash_and_not_a_hash_of_nothing(self) -> None:
        record = build_route_answer_record(
            question_digest="ab12", answered_by="main_model", route_choice="none"
        )

        self.assertEqual(record["message_sha256"], "")
        self.assertEqual(record["answer"]["message_sha256"], "")

    def test_a_hash_that_is_not_a_sha256_is_refused(self) -> None:
        """Exactly 64 hex, not at most: a shorter hex string is some other
        hash, and a record must not claim an identity nobody can reproduce."""
        for value in ("abc123", "Z" * 64, "ab" * 33, "AB" * 32):
            with self.subTest(value=value):
                with self.assertRaises(RouteAnswerValidationError):
                    build_route_answer_record(
                        question_digest="ab12",
                        answered_by="main_model",
                        route_choice="none",
                        message_sha256=value,
                    )

    def test_the_embedded_row_carries_both_question_kinds(self) -> None:
        record = build_route_answer_record(
            question_digest="ab12",
            answered_by="main_model",
            route_choice="plan",
            fits={"plan": 0.9, "deep-interview": 0.1},
            choice_probabilities={"plan": 0.8, "none": 0.2},
        )
        answers = record["answer"]["answers"]

        self.assertEqual(answers["route_choice"]["choice"], "plan")
        self.assertEqual(answers["route_choice"]["probabilities"], {"plan": 0.8, "none": 0.2})
        self.assertEqual(answers["fits::plan"], {"noul": 0.9})
        self.assertEqual(record["action"], "dispatch")

    def test_a_weak_fit_records_a_clarify_and_a_weaker_one_records_none(self) -> None:
        clarify = build_route_answer_record(
            question_digest="ab12", answered_by="main_model", route_choice="plan", fits={"plan": 0.6}
        )
        nothing = build_route_answer_record(
            question_digest="ab12", answered_by="main_model", route_choice="plan", fits={"plan": 0.1}
        )

        self.assertEqual(clarify["action"], "clarify")
        self.assertEqual(nothing["action"], "none")

    def test_an_invalid_field_is_refused_rather_than_dropped(self) -> None:
        cases = {
            "unknown answerer": {"answered_by": "someone_else"},
            "non-hex digest": {"question_digest": "not-a-digest"},
            "empty digest": {"question_digest": ""},
            "empty choice": {"route_choice": ""},
            "fit above one": {"fits": {"plan": 1.4}},
            "fit as a yes/no": {"fits": {"plan": True}},
            "fit as text": {"fits": {"plan": "high"}},
            "fits not an object": {"fits": [0.9]},
            "too many fits": {"fits": {f"skill-{index}": 0.5 for index in range(9)}},
            "over-long note": {"note": "x" * (MAX_NOTE_CHARS + 1)},
        }
        for label, override in cases.items():
            with self.subTest(case=label):
                arguments = {
                    "question_digest": "ab12",
                    "answered_by": "main_model",
                    "route_choice": "plan",
                }
                arguments.update(override)

                with self.assertRaises(RouteAnswerValidationError):
                    build_route_answer_record(**arguments)


class RouteAnswerWriteTests(unittest.TestCase):
    def _record(self, **overrides: object) -> dict[str, object]:
        arguments: dict[str, object] = {
            "question_digest": "ab12",
            "answered_by": "main_model",
            "route_choice": "plan",
            "fits": {"plan": 0.9},
            "session_ref": "session-a",
        }
        arguments.update(overrides)
        return build_route_answer_record(**arguments)

    def test_two_questions_in_one_session_are_two_records(self) -> None:
        """A per-session filename would have the second answer overwrite the
        first, and a session that hits two undecidable routes is ordinary."""
        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            write_route_answer(home, self._record(question_digest="ab12"))
            write_route_answer(home, self._record(question_digest="cd34"))
            written = sorted(path.name for path in route_answer_dir(home).glob("*.json"))

        self.assertEqual(len(written), 2)

    def test_the_same_question_answered_twice_replaces_its_own_record(self) -> None:
        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            write_route_answer(home, self._record(route_choice="plan"))
            write_route_answer(home, self._record(route_choice="deep-interview"))
            written = sorted(route_answer_dir(home).glob("*.json"))
            latest = json.loads(written[0].read_text(encoding="utf-8"))

        self.assertEqual(len(written), 1)
        self.assertEqual(latest["route_choice"], "deep-interview")

    def test_two_sessions_answering_one_question_keep_their_own_records(self) -> None:
        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            write_route_answer(home, self._record(session_ref="session-a"))
            write_route_answer(home, self._record(session_ref="session-b"))
            written = sorted(path.name for path in route_answer_dir(home).glob("*.json"))

        self.assertEqual(len(written), 2)

    def test_a_full_directory_refuses_a_new_record_and_keeps_every_old_one(self) -> None:
        """Age is the only thing that removes a record, which leaves no bound
        inside the seven-day window: the digest is a caller-chosen field, so a
        caller can add a file per call. Evicting for room would discard the
        measurement the record exists for, so the write is refused instead."""
        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            directory = route_answer_dir(home)
            directory.mkdir(parents=True)
            for index in range(MAX_ROUTE_ANSWER_RECORDS):
                (directory / f"{index:016x}.json").write_text("{}\n", encoding="utf-8")

            with self.assertRaises(RouteAnswerStoreError) as refusal:
                write_route_answer(home, self._record(question_digest="beef"))
            survivors = len(list(directory.glob("*.json")))

        self.assertEqual(survivors, MAX_ROUTE_ANSWER_RECORDS)
        self.assertIn("score the recorded answers", str(refusal.exception))

    def test_a_full_directory_still_lets_an_answerer_revise_its_own_record(self) -> None:
        """Replacing a record changes no count, and an answerer correcting
        itself is ordinary; only a NEW file is refused."""
        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            first = write_route_answer(home, self._record(route_choice="plan"))
            directory = route_answer_dir(home)
            for index in range(MAX_ROUTE_ANSWER_RECORDS):
                (directory / f"{index:016x}.json").write_text("{}\n", encoding="utf-8")

            write_route_answer(home, self._record(route_choice="deep-interview"))
            latest = json.loads(first.read_text(encoding="utf-8"))

        self.assertEqual(latest["route_choice"], "deep-interview")

    def test_the_stored_action_records_the_thresholds_that_produced_it(self) -> None:
        """The scorer resolves the action again from the corpus's thresholds,
        so the stored value can differ from the one anyone uses. Recording the
        thresholds beside it makes the stored number reproducible instead of
        something a reader has to guess about."""
        record = self._record(fits={"plan": 0.6})

        self.assertEqual(record["action"], "clarify")
        self.assertEqual(
            record["action_thresholds"],
            {"fits_clarify": FITS_CLARIFY_THRESHOLD, "fits_dispatch": FITS_DISPATCH_THRESHOLD},
        )

    def test_the_file_is_written_with_sorted_keys(self) -> None:
        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            destination = write_route_answer(home, self._record())
            text = destination.read_text(encoding="utf-8")

        self.assertEqual(text, json.dumps(json.loads(text), sort_keys=True) + "\n")

    def test_a_symlinked_destination_is_refused(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            home = root / ".omh"
            (home / "runtime").mkdir(parents=True)
            try:
                (home / "runtime" / "route-questions").symlink_to(
                    root / "elsewhere", target_is_directory=True
                )
            except (OSError, NotImplementedError):
                self.skipTest("this platform does not allow creating a symlink here")

            with self.assertRaises(RouteAnswerStoreError):
                write_route_answer(home, self._record())


class TheScorerReadsTheRecordsTests(unittest.TestCase):
    def test_a_directory_of_records_scores_as_its_own_arm(self) -> None:
        corpus = build_routing_question_corpus(source="discord", limit=3)
        item = next(
            entry
            for entry in corpus["items"]
            if entry["corpus"] == "intervention" and entry["expected"]["choice"] != "none"
        )
        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            write_route_answer(
                home,
                build_route_answer_record(
                    question_digest=item["question"]["question_digest"],
                    answered_by="jev_plugin",
                    route_choice=item["expected"]["choice"],
                    fits={item["expected"]["choice"]: 0.95},
                    session_ref="session-a",
                ),
            )
            rows = read_answer_source(route_answer_dir(home))
            score = score_routing_question_answers(corpus, rows)

        self.assertEqual([row.error for row in rows], [""])
        self.assertEqual(score["arms"]["jev_plugin"]["answered"], 1)
        self.assertEqual(score["arms"]["jev_plugin"]["malformed"], 0)
        self.assertEqual(score["arms"]["jev_plugin"]["wrong_workflow"], 0)
        self.assertEqual(score["unmatched"], [])

    def test_a_record_written_from_a_live_route_joins_to_its_corpus_item(self) -> None:
        """The case above feeds the corpus its own digest, which proves the
        reader reads and cannot prove the producer's output is readable. This
        one takes the digest off a LIVE route, the only digest anything in
        production hands out, and scores it. It used to come back
        `answered: 0` with the record under `unmatched`, because the live
        digest was the handoff's while the corpus carried the question
        block's."""
        corpus = build_routing_question_corpus(source="discord", limit=3)
        for item in corpus["items"]:
            live = route_chat_message(item["message"], source="discord", limit=3)
            question = live.get("route_question")
            if (
                isinstance(question, dict)
                and question["question_digest"] == item["question"]["question_digest"]
            ):
                break
        else:  # pragma: no cover - the corpus always contains such an item
            self.fail("no corpus item whose live route reproduces its question digest")

        choice = item["expected"]["choice"]
        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            write_route_answer(
                home,
                build_route_answer_record(
                    question_digest=question["question_digest"],
                    answered_by="main_model",
                    route_choice=choice,
                    fits={choice: 0.95} if choice != "none" else {},
                    session_ref="session-live",
                    message_sha256=routing_record_payload(live, item["message"])["message_sha256"],
                ),
            )
            score = score_routing_question_answers(
                corpus, read_answer_source(route_answer_dir(home))
            )

        self.assertEqual(score["unmatched"], [])
        self.assertEqual(score["arms"]["main_model"]["answered"], 1)
        self.assertEqual(score["arms"]["main_model"]["malformed"], 0)


if __name__ == "__main__":
    unittest.main()
