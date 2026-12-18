# Regression witness

From a trusted repository, run the script with Python 3.11+ and Git.

```sh
python3 /path/to/toolkit/scripts/witness.py HEAD --cmd 'python3 -m unittest tests.test_parser' --expect 'AssertionError'
```

Only run commands and revisions you trust. The shell command has the same
permissions as running it directly, including access to credentials and other
files. Temporary worktrees isolate checkout changes but provide no sandbox.
OMH ships the script as data and never executes it.

Use `--repo PATH` to select a checkout and `--base REF` to replace the fix's
first parent. The checker copies added or modified tests from the fix into a
detached base worktree. It recognizes `test_*.py`, `*_test.py`, `*.test.*`,
`*.spec.*` and files under `tests` or `__tests__`. Add regular files with
`--tests PATH ...` relative to the repository root. The same command runs
at the base and then the fix, with closed stdin and captured output.
Each run gets `--timeout SECONDS` (default 600). A timeout counts as red
(exit 124) and cannot establish the bug's symptom. Detached descendants may survive
timeout cleanup. On Windows, process tree termination is best-effort.

| Exit | Verdict | Meaning |
| --- | --- | --- |
| 0 | witnessed | Base failed and fix passed |
| 1 | first_run_pass | Both passed |
| 2 | not_a_witness | Empty or fully skipped run, base setup failure, base timeout or missing symptom |
| 3 | fix_still_red | Fix failed or timed out |
| 4 | usage error | Invalid input or setup failure |

A successful exit with no tests run cannot establish a witness. The checker
recognizes final unittest and pytest summaries for empty or fully skipped
runs on either revision. The receipt marks that side with `no_tests_ran`
or `all_tests_skipped`. A nonzero fix exit still takes precedence. If a runner
hides its summary, confirm the intended test ran before citing the receipt.

The checker scans the full combined base output for infrastructure errors.
`--expect REGEX` searches only the last 1 MiB for the bug's symptom. On POSIX,
a search that exceeds five seconds exits with a usage error (4) and writes
no receipt. Other platforms have no regex timer, so use simple, trusted patterns.

Without `--expect`, unrelated failures can pass the infrastructure error filter.
Review the cause before citing a receipt. One pair of runs cannot establish
a failure rate for an intermittent bug.

The JSON receipt goes to stdout and `<git-common-dir>/omh-witness/<fix-sha>.json`.
Use `--receipt-dir PATH` to change the directory. A rerun replaces that fix's
receipt. The command and regex are stored verbatim, so keep secrets out of
both. Test output stays out of the receipt.

Choose a trusted receipt directory and parent directories. Symlink checks
cannot prevent path changes between check and use (TOCTOU) and may miss
Windows junctions.
