from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from tools.score_self_check import main, score


_FIRST = "2026-12-17T01:00:00Z"
_LATER = "2026-12-17T01:02:00Z"


def cohort(*cases):
    return {"schema_version": "omh_self_check_cases/v1", "cases": list(cases)}


def case(name, **updates):
    row = dict(id=name, scope="novel", verdict="confirmed", observed_at=_FIRST,
               human_reported_at=_LATER, reproduced_at=None, review_seconds=None)
    return {**row, **updates}


class SelfCheckScoreTest(unittest.TestCase):
    def test_cohort_includes_human_only_and_never_claims_historical_or_ties(self):
        result = score(cohort(
            case("known", scope="historical", reproduced_at=_LATER),
            case("before", reproduced_at=_LATER, review_seconds=60),
            case("equal", human_reported_at=_FIRST, review_seconds=0),
            case("late", observed_at=_LATER, human_reported_at=_FIRST),
            case("human", observed_at=None),
            case("no-human", human_reported_at=None, reproduced_at=_FIRST),
            *(case(v, verdict=v) for v in ("unknown", "rejected", "duplicate", "environment", "unstable")),
        ))
        self.assertEqual(result["cases"], 11)
        self.assertEqual(result["discovery"], dict(confirmed_novel=5, before_human=1,
                         tied_or_later=2, human_only=1, no_human_report=1))
        self.assertEqual(result["historical"], {"confirmed": 1, "reproduced": 1})
        self.assertEqual(result["novel_candidates"]["observed"], 9)
        self.assertEqual(result["novel_candidates"]["verdicts"]["confirmed"], 4)
        self.assertEqual(result["verdicts"]["duplicate"], 1)
        self.assertEqual(result["review_seconds"], {"measured": 2, "total": 60})
        self.assertEqual(result["novel_confirmed_first_signal_to_reproduction_seconds"], {"measured": 2, "median": 60})

    def test_empty_measurement_is_not_zero_seconds(self):
        result = score(cohort())
        self.assertIsNone(result["review_seconds"]["total"])
        self.assertIsNone(result["novel_confirmed_first_signal_to_reproduction_seconds"]["median"])
        self.assertEqual(result["discovery"]["confirmed_novel"], 0)

    def test_strict_envelope_identity_and_times(self):
        for invalid in (
            {}, dict(cohort(), extra=True), dict(cohort(), schema_version="old"),
            cohort(case("same"), case("same")), cohort(case("extra", note="private")),
            cohort(case("reason", verdict="maybe")), cohort(case("scope", scope="other")),
            cohort(case("none", observed_at=None, human_reported_at=None)),
            cohort(case("bad", observed_at="2026-12-17T24:00:00Z")),
            cohort(case("invalid", human_reported_at="2026-02-30T00:00:00Z")),
            cohort(case("naive", observed_at="2026-12-17T01:00:00")),
            cohort(case("early", reproduced_at="2026-12-16T01:00:00Z")),
            cohort(case("negative", review_seconds=-1)), cohort(case("bool", review_seconds=True)),
        ):
            with self.subTest(data=invalid), self.assertRaises(ValueError):
                score(invalid)

    def test_cli_reports_only_aggregates_even_on_malformed_input(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "private-id.json"
            output = io.StringIO()
            path.write_text(json.dumps(cohort(case("private-id"))), encoding="utf-8")
            with redirect_stdout(output):
                self.assertEqual(main([str(path)]), 0)
            self.assertEqual(json.loads(output.getvalue())["discovery"]["before_human"], 1)
            path.write_text(json.dumps(cohort(case("private-id", observed_at="private-id"))), encoding="utf-8")
            with redirect_stderr(output), self.assertRaises(SystemExit) as caught:
                main([str(path)])
            self.assertEqual(caught.exception.code, 2)
            path.write_text('{"schema_version":"omh_self_check_cases/v1","cases":[],"cases":[]}', encoding="utf-8")
            with redirect_stderr(output), self.assertRaises(SystemExit):
                main([str(path)])
            self.assertNotIn("private-id", output.getvalue())
