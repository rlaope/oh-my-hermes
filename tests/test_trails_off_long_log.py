"""An unfenced long log is read for a trailing remark in a few passes, not one pass per clause.

`dag_ulw_cues._trails_off` looks for the shortest run of clauses that reads as an English request, then reads what
follows it. It tried every clause break in turn, running the request regexes over the text up to each one: quadratic
in the number of breaks, about 2.7 s for a 40,000-character log pasted without a fence, in the `pre_llm_call` hook
that holds the GIL. A head that reads as a request still reads as one with more clauses after it, so the shortest one
is found by bisecting the breaks. These pin the pass count and that the answer is the one the clause-by-clause reading
gave.
"""

from __future__ import annotations

import re
import unittest
from unittest import mock

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import dag_ulw_cues as cues  # noqa: E402

LOG = "Traceback (most recent call last):\n" + '  File "x.py", line 1, in <module>\n    foo(a, b, c)\n' * 900


def clause_by_clause(folded: str) -> bool:
    """The reading before the bisection, kept here as the reference."""
    if re.search(r"[가-힣]", folded):
        return False
    cuts = sorted([*cues._CLAUSE_BREAK.finditer(folded), *cues._LIST_COLON.finditer(folded)], key=lambda cut: cut.start())
    for cut in cuts:
        head = folded[: cut.start()]
        if not cues._reads_as_an_english_request(head):
            continue
        trailing = [clause for clause in cues._CLAUSE_BREAK.split(folded[cut.end() :]) if clause]
        if ":" in cut.group() or cues._EN_LIST_HEAD.search(head):
            while trailing and cues._is_a_work_item(trailing[0]):
                trailing = trailing[1:]
        return not cues._remarks_keep_the_request(trailing)
    return False


MESSAGES = (
    "rebase all my open PRs, then tell me what you think",
    "rebase all my open PRs, not sure though",
    "fix all the failing tests, run the tests",
    "for each of my PRs: rebase onto main, fix the conflicts, push",
    "go through all my open PRs and rebase them, thanks",
    "please split the migration into parts, and then fix the services",
    "implement the login, signup and billing pages in parallel, then ship",
    "update every package across the repos - maybe later",
    "check all open pull requests and close the stale ones, or not",
    "what is a PR, and why",
    f"fix all the failing tests, here is the log: {LOG}",
    f"{LOG}\nrebase all my open PRs, then tell me",
    LOG,
)


class TrailsOffLongLogTest(unittest.TestCase):
    def test_the_answer_is_the_clause_by_clause_one(self) -> None:
        for message in MESSAGES:
            folded = cues._folded(message)
            with self.subTest(message=message[:60]):
                self.assertEqual(cues._trails_off(folded), clause_by_clause(folded))

    def test_english_request_shortcuts_match_each_full_pattern(self) -> None:
        messages = (
            *MESSAGES,
            "migrate my files across all repos", "review across the services",
            "implement search and billing pages concurrently", "rebase each open PR",
            "for every PR, review it", "tasks, split the work into parts",
            "check files and then upgrade them", "move services,then migrate",
            "this is a task, fan out", "do it in parallel, then integrate",
            "look at these PRs and fix them all", "split the migration into parts",
            "implement search and billing pages in parallel", "turn this into parallel work",
            "open PRs: label them all", "이 작업은 issues: review THEM ALL",
            "check all files and update each", "the tests failed: fix them separately",
        )
        for message in messages:
            for prefix in ("", LOG[:2000]):
                text = cues._folded(prefix + message)
                expected = bool(
                    cues._EN_CHANGE_ON_BREADTH.search(text)
                    or cues._EN_OFFER.search(text)
                    or cues._EN_PARTS_IN_PARALLEL.search(text)
                    or (cues._EN_SPLIT_REQUEST.search(text) and cues._EN_SPLIT_EVIDENCE.search(text))
                )
                with self.subTest(message=message[:60], prefix=len(prefix)):
                    self.assertEqual(cues._reads_as_an_english_request(text), expected)

    def test_a_long_log_takes_a_few_passes_not_one_per_clause(self) -> None:
        folded = cues._folded(f"fix all the failing tests, here is the log: {LOG}")
        breaks = len([*cues._CLAUSE_BREAK.finditer(folded), *cues._LIST_COLON.finditer(folded)])
        self.assertGreater(breaks, 1_000)
        with mock.patch.object(
            cues, "_reads_as_an_english_request", wraps=cues._reads_as_an_english_request
        ) as reads:
            cues._trails_off(folded)
        self.assertLessEqual(reads.call_count, breaks.bit_length() + 2)

    def test_a_request_completed_after_a_long_log_takes_a_few_passes(self) -> None:
        # An imperative first, the change it asks for ("and then fix") only after the log: the shortest head that
        # reads as a request is near the end, where a clause-by-clause reading spends one pass per break.
        message = f"please look at these, {LOG}, and then fix the services, thanks"
        folded = cues._folded(message)
        breaks = len([*cues._CLAUSE_BREAK.finditer(folded), *cues._LIST_COLON.finditer(folded)])
        with mock.patch.object(
            cues, "_reads_as_an_english_request", wraps=cues._reads_as_an_english_request
        ) as reads:
            answer = cues._trails_off(folded)
        self.assertLessEqual(reads.call_count, breaks.bit_length() + 2)
        self.assertEqual(answer, clause_by_clause(folded))

    def test_text_that_is_no_request_is_read_once(self) -> None:
        folded = cues._folded(LOG)
        with mock.patch.object(
            cues, "_reads_as_an_english_request", wraps=cues._reads_as_an_english_request
        ) as reads:
            self.assertFalse(cues._trails_off(folded))
        self.assertEqual(reads.call_count, 1)

    def test_a_head_that_reads_as_a_request_still_does_with_more_clauses(self) -> None:
        # The bisection rests on this; a cue regex given an end anchor would break it.
        for message in MESSAGES[:10]:
            folded = cues._folded(message)
            cuts = sorted(
                [*cues._CLAUSE_BREAK.finditer(folded), *cues._LIST_COLON.finditer(folded)], key=lambda cut: cut.start()
            )
            reads = [cues._reads_as_an_english_request(folded[: cut.start()]) for cut in cuts]
            with self.subTest(message=message[:60]):
                self.assertEqual(reads, sorted(reads))


if __name__ == "__main__":
    unittest.main()
