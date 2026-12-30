"""Test result observations across language runners and shell failure masking."""
import json
import unittest

from omh.plugin_bundle.omh import test_run_evidence as evidence


class TestRunEvidenceTests(unittest.TestCase):
    def setUp(self):
        evidence.reset_test_run_evidence()

    def observe(self, command='pytest', output='3 passed in 0.1s', code=0, **extra):
        evidence.observe_test_run('s', 't', 'terminal', {'command': command},
                                  {'output': output, 'exit_code': code, **extra})

    def edit(self):
        evidence.note_code_edit('s', 't')

    def test_read_only_turn_and_quoted_runner_mentions_do_not_nudge(self):
        self.observe('echo "pytest"', '3 passed')
        self.assertEqual(evidence.test_run_verification_note('s'), '')
        self.edit()
        self.observe('cat pytest.log', '3 passed')
        self.assertEqual(evidence.test_run_status('s'), 'missing')

    def test_positive_summaries_across_language_runners(self):
        cases = [
            ('uv run python -m pytest', '3 passed in 0.1s'),
            ('cd project && pytest', '3 passed in 0.1s'),
            ('python3 -m unittest', 'Ran 3 tests in 0.1s\n\nOK'),
            ('npm test', 'Tests: 3 passed, 3 total'),
            ('npx jest', 'Tests: 3 passed, 3 total'),
            ('pnpm vitest run', 'Tests  3 passed (3)'),
            ('go test ./...', 'ok\texample.com/project\t0.3s'),
            ('cargo test', 'test result: ok. 3 passed; 0 failed; 0 ignored'),
            ('mvn test', 'Tests run: 3, Failures: 0, Errors: 0, Skipped: 0'),
            ('ctest', '100% tests passed, 0 tests failed out of 3'),
        ]
        for command, output in cases:
            with self.subTest(command=command):
                evidence.reset_test_run_evidence()
                self.edit()
                self.observe(command, output)
                self.assertEqual(evidence.test_run_status('s'), 'passed')
                self.assertEqual(evidence.test_run_verification_note('s'), '')

    def test_pipeline_zero_does_not_hide_visible_failure(self):
        self.edit()
        self.observe('go test ./... | tail -20', '--- FAIL: TestLookup (0.01s)\nFAIL\tproject', 0)
        self.assertEqual(evidence.test_run_status('s'), 'failed')
        self.assertIn('pipeline', evidence.test_run_verification_note('s'))
        self.assertEqual(evidence.test_run_verification_note('s'), '')

    def test_pipeline_positive_summary_is_not_runner_exit_evidence(self):
        self.edit()
        self.observe('pytest | tail -20')
        self.assertEqual(evidence.test_run_status('s'), 'unknown')

    def test_nonzero_status_dominates_positive_output(self):
        self.edit()
        self.observe(code=2)
        self.assertEqual(evidence.test_run_status('s'), 'failed')

    def test_empty_partial_and_missing_exit_are_unknown(self):
        for result in [
            {'output': '', 'exit_code': 0},
            {'output': '3 passed'},
            {'output': '3 passed', 'exit_code': 0, 'truncated': True},
            {'output': '3 passed', 'exit_code': 0, 'session_id': 19},
            {'output': '3 passed\n[output truncated]', 'exit_code': 0},
            {'output': '3 passed', 'exit_code': False},
        ]:
            with self.subTest(result=result):
                evidence.reset_test_run_evidence()
                self.edit()
                evidence.observe_test_run('s', 't', 'terminal', {'command': 'pytest'}, json.dumps(result))
                self.assertEqual(evidence.test_run_status('s'), 'unknown')

    def test_zero_tests_are_not_positive_verification(self):
        self.edit()
        self.observe('python -m unittest', 'Ran 0 tests in 0.1s\nOK')
        self.assertEqual(evidence.test_run_status('s'), 'unknown')
        self.observe('go test ./...', 'ok  project 0.1s [no tests to run]')
        self.assertEqual(evidence.test_run_status('s'), 'unknown')

    def test_follow_on_command_is_not_runner_status(self):
        for command in ("pytest && python edit_script.py", "cd project && pytest && echo done", "pytest && true"):
            with self.subTest(command=command):
                evidence.reset_test_run_evidence()
                self.edit()
                self.observe(command)
                self.assertEqual(evidence.test_run_status("s"), "unknown")

    def test_new_edit_invalidates_passing_checks(self):
        self.edit()
        self.observe()
        self.edit()
        self.assertEqual(evidence.test_run_status('s'), 'stale')
        self.observe()
        self.assertEqual(evidence.test_run_status('s'), 'passed')

    def test_successful_other_suite_cannot_erase_failure(self):
        self.edit()
        self.observe('pytest tests/a.py', 'FAILED tests/a.py::test_a', 1)
        self.observe('pytest tests/b.py')
        self.assertEqual(evidence.test_run_status('s'), 'failed')

    def test_observed_matching_baseline_only(self):
        self.observe(output='FAILED tests/a.py::test_a - AssertionError', code=1)
        self.edit()
        self.observe(output='FAILED tests/a.py::test_a - AssertionError', code=1)
        note = evidence.test_run_verification_note('s')
        self.assertIn('same reported failure detail was observed', note)
        self.assertIn('still a failed check', note)

    def test_counts_alone_do_not_establish_baseline(self):
        self.observe(output='1 failed', code=1)
        self.edit()
        self.observe(output='1 failed', code=1)
        self.assertIn('Do not call failures pre-existing', evidence.test_run_verification_note('s'))

    def test_distinct_failures_do_not_establish_baseline(self):
        self.observe(output='FAILED tests/a.py::test_a', code=1)
        self.edit()
        self.observe(output='FAILED tests/a.py::test_b', code=1)
        self.assertIn('Do not call failures pre-existing', evidence.test_run_verification_note('s'))

    def test_session_and_turn_isolation(self):
        self.edit()
        evidence.observe_test_run('other', 't', 'terminal', {'command': 'pytest'},
                                  {'output': '3 passed', 'exit_code': 0})
        evidence.observe_test_run('s', 'other', 'terminal', {'command': 'pytest'},
                                  {'output': '3 passed', 'exit_code': 0})
        self.assertEqual(evidence.test_run_status('s', 't'), 'missing')
        self.assertEqual(evidence.test_run_status('s'), 'passed')
        evidence.reset_test_run_evidence('s')
        self.assertEqual(evidence.test_run_status('s'), 'missing')
        self.assertEqual(evidence.test_run_status('other'), 'passed')

    def test_metadata_is_bounded_and_contains_no_command_or_raw_output(self):
        for n in range(evidence._MAX_CHECKS + 10):
            self.observe(f'pytest tests/private_{n}.py', 'FAILED secret_test_name - private value', 1)
        state = evidence._TURNS[('s', 't')]
        self.assertEqual(len(state.checks), evidence._MAX_CHECKS)
        self.assertEqual(len(state.baselines), evidence._MAX_CHECKS)
        self.assertNotIn('private', repr(state))
        self.assertNotIn('secret', repr(state))
        for n in range(evidence._MAX_TURNS + 10):
            evidence.note_code_edit(f's{n}', 't')
        self.assertEqual(len(evidence._TURNS), evidence._MAX_TURNS)

    def test_same_test_different_exception_has_no_matching_baseline(self):
        self.observe(output='FAILED tests/a.py::test_a - AssertionError', code=1)
        self.edit()
        self.observe(output='FAILED tests/a.py::test_a - TypeError', code=1)
        self.assertIn('Do not call failures pre-existing', evidence.test_run_verification_note('s'))

    def test_successful_application_error_logging(self):
        self.edit()
        self.observe('python -m unittest', 'ERROR:root: expected failure\nRan 3 tests\nOK')
        self.assertEqual(evidence.test_run_status('s'), 'passed')

    def test_all_skipped_and_multiline_masking(self):
        self.edit()
        self.observe('python -m unittest', 'Ran 1 test\nOK (skipped=1)')
        self.assertEqual(evidence.test_run_status('s'), 'unknown')
        self.observe('pytest\necho done', '3 passed')
        self.assertEqual(evidence.test_run_status('s'), 'unknown')

    def test_opaque_action_only_invalidates_existing_evidence(self):
        evidence.note_possible_edit('s', 't')
        self.assertEqual(evidence.test_run_verification_note('s'), '')
        self.edit()
        self.observe()
        evidence.note_possible_edit('s', 't')
        self.assertEqual(evidence.test_run_status('s'), 'stale')

    def test_recognized_result_return_and_raw_result_bound(self):
        self.assertFalse(evidence.observe_test_run('s', 't', 'terminal', {'command': 'ls'}, {}))
        self.assertTrue(evidence.observe_test_run('s', 't', 'terminal', {'command': 'pytest'}, {}))
        self.assertTrue(evidence.observe_test_run('s', 't', 'terminal', {'command': 'pytest'},
                                                 'x' * (evidence._MAX_OUTPUT * 2 + 1)))
        self.assertEqual(evidence.test_run_status('s'), 'unknown')

    def test_malformed_input_is_ignored(self):
        for args, result in [(None, None), ({'command': '"'}, {}), ({'command': 'cat'}, []),
                             ({'command': 'cat'}, {'output': None})]:
            evidence.observe_test_run('s', 't', 'terminal', args, result)
        self.assertEqual(evidence.test_run_status('s'), 'missing')


if __name__ == '__main__':
    unittest.main()
