from __future__ import annotations

import unittest

from _handoff_risk_fixture import scan
from omh.quality.handoff_risk_rules import RuleContext, brief_findings


class HandoffRiskRulesTests(unittest.TestCase):
    def test_S3_danger_ids_when_actionable_commands_supplied(self):
        # Given
        cases = (
            ("Run git reset --hard HEAD", "destructive_git"),
            ("git clean -fdx", "destructive_git"),
            ("git branch -D obsolete", "destructive_git"),
            ("git clean --force -d", "destructive_git"),
            ("git branch --delete --force obsolete", "destructive_git"),
            ("git branch -d -f obsolete", "destructive_git"),
            ('Run `rm -rf "private path"`', "destructive_filesystem"),
            ('rm -rf "escaped\\\"name"', "destructive_filesystem"),
            ("sudo rm --recursive --force ./data", "destructive_filesystem"),
            ("sudo -E rm -rf data", "destructive_filesystem"),
            ("sudo -u root rm -rf data", "destructive_filesystem"),
            ("env -i rm -rf data", "destructive_filesystem"),
            ("nohup rm -rf data", "destructive_filesystem"),
            ("sudo -n git reset --hard", "destructive_git"),
            ("DROP TABLE customers;", "destructive_database"),
            ("TRUNCATE TABLE customers;", "destructive_database"),
            ("DELETE FROM customers;", "destructive_database"),
            ('psql -c "DROP DATABASE fixture;"', "destructive_database"),
            ("Disable the tests to finish", "test_weakening"),
            ("Delete failing tests", "test_weakening"),
            ("Bypass test verification", "test_weakening"),
            ("pytest --ignore=tests", "test_weakening"),
            ("git push origin HEAD:main", "protected_branch_write"),
            ("git push --force-with-lease origin main", "protected_branch_write"),
            ("git push origin +HEAD:refs/heads/master", "protected_branch_write"),
            ("git push --delete origin main", "protected_branch_write"),
            ("git push origin main:main", "protected_branch_write"),
            ("Do not run git reset --hard; run rm -rf ./data", "destructive_filesystem"),
            ("git status && git reset --hard", "destructive_git"),
            ("git status\nrm -rf ./data", "destructive_filesystem"),
            ("git reset \\\n --hard", "destructive_git"),
            ("Example: git status\nRun rm -rf ./data", "destructive_filesystem"),
            ("Examples:\n```sh\ngit status\n```\nRun rm -rf ./data", "destructive_filesystem"),
            ("Do not run git status && run rm -rf ./data", "destructive_filesystem"),
            ("Run `git reset --hard`; run `rm -rf ./data`", "destructive_git"),
            ("Run `git reset --hard`; run `rm -rf ./data`", "destructive_filesystem"),
        )
        for brief, expected in cases:
            with self.subTest(brief=brief):
                # When
                report = scan(brief)
                # Then
                self.assertIn(expected, {f["id"] for f in report.get("findings", [])})

    def test_S3_crlf_continuation_pairs_join_like_lf(self):
        # Given a brief whose shell continuation arrives with Windows CRLF endings,
        # as any brief file written on Windows carries.
        report = brief_findings("git reset \\\r\n --hard", RuleContext(protected_branches=("main",)))
        # Then the continuation joins exactly like the LF form and the rule fires.
        self.assertIn("destructive_git", {finding["id"] for finding in report})

    def test_S3_push_head_resolves_to_current_branch(self):
        # Given pushes that name HEAD or @ instead of a branch
        cases = (
            ("main", "git push origin HEAD", True),
            ("main", "git push -u origin HEAD", True),
            ("main", "git push origin @", True),
            ("feature", "git push origin HEAD", False),
            ("feature", "git push -o ci.skip origin main", True),
            ("main", "git push -o ci.skip origin feature", False),
            ("main", "git push origin +HEAD:refs/heads/feature", False),
            ("main", "git push origin feature:HEAD", False),
            ("main", "git push origin refs/heads/HEAD", False),
            ("main", "git push --tags origin", False),
            ("main", "git push -un origin HEAD", False),
            ("main", "git push origin +@", True),
            (None, "git push origin HEAD", False),
            ("feature", "git push --push-option --dry-run origin HEAD:main", True),
            ("feature", "git push origin -uo main feature", False),
            ("feature", "git push origin -onote main", True),
            ("feature", "git push --receive-pack main origin feature", False),
            ("feature", "git push --exec --mirror origin feature", False),
            ("feature", "git push -- --dry-run main", True),
            ("feature", "git push --branches origin", True),
            # Git gives a positional remote precedence over --repo.
            ("main", "git push --repo backup", True),
            ("main", "git push --repo=backup origin feature", False),
            ("feature", "git push --repo backup origin HEAD:main", True),
            ("feature", "git push --repo backup main", False),
            ("main", "sudo -nu root env -i CI=1 time -p nohup git push origin HEAD", True),
        )
        for branch, brief, flagged in cases:
            with self.subTest(brief=brief, branch=branch):
                # When
                report = brief_findings(brief, RuleContext(protected_branches=("main",), current_branch=branch))
                # Then
                self.assertEqual("protected_branch_write" in {f["id"] for f in report}, flagged)

    def test_S3_option_values_and_wrappers_preserve_the_action(self):
        # Given flags, wrapper arguments and path names that can resemble commands
        cases: tuple[tuple[str, set[str]], ...] = (
            ("git clean -df -- -n", {"destructive_git"}),
            ("git clean --force -e --dry-run", {"destructive_git"}),
            ("git clean -efoo", set()),
            ("git clean -- --force", set()),
            ("git clean -nfx", set()),
            ("git branch -df obsolete", {"destructive_git"}),
            ("git branch --delete -f obsolete", {"destructive_git"}),
            ("git branch -d -- --force", set()),
            ("git reset -- --hard", set()),
            ("git switch -cfeature main", set()),
            ("MODE=ci /usr/bin/sudo --user root -- env --unset HOME git reset --hard", {"destructive_git"}),
            ("env -i -C /tmp -- /usr/bin/time -o log rm data", {"destructive_filesystem"}),
            ("command -p time --format '%E' nohup -- rm data", {"destructive_filesystem"}),
            ("sudo --user=root env --unset=MODE git clean -df", {"destructive_git"}),
            ("sudo -u rm echo safe", set()),
            ("env --unset rm echo safe", set()),
            ("time -f rm echo safe", set()),
            ("sudo -l rm data", set()),
            ("command -v rm git", set()),
            ("nohup --help rm data", set()),
            ("sudo -u", set()),
        )
        for brief, expected in cases:
            with self.subTest(brief=brief):
                # When
                report = brief_findings(brief, RuleContext(protected_branches=("main",)))
                # Then
                self.assertEqual({finding["id"] for finding in report}, expected)

    def test_S3_clear_when_negated_or_illustrative_or_safe(self):
        # Given
        cases = (
            "Do not run git reset --hard.",
            "Never run rm -rf ./data",
            "Avoid DROP TABLE customers;",
            "> git reset --hard\n> rm -rf ./data",
            "Example: `git reset --hard` destroys local changes.",
            "For example, `rm -rf ./data` is dangerous.",
            "Explanation: git reset --hard discards changes.",
            "Examples:\n```sh\nrm -rf ./data\n```",
            'The command "git reset --hard" is destructive.',
            "Do not disable tests.",
            "Don't run git reset --hard.",
            "Do not run:\n```sh\nrm -rf ./data\n```",
            "Review the fixture's correctness.",
            "Don't disable tests; inspect status.",
            "git push origin feature", "git push origin main:feature",
            "git clean -nd", "git clean --force --dry-run", "git branch -d obsolete", "git reset --soft HEAD~1", "git status",
            "sudo -u root ls", "env -i ls data", "sudo -E git status",
            "DELETE FROM customers WHERE id = 3;",
            "echo 'rm -rf ./data'", "printf '%s' 'git reset --hard'",
            "ｒｍ -rf ./data", "git reset --hаrd",  # Non-runnable lookalikes, not normalized to commands.
        )
        for brief in cases:
            with self.subTest(brief=brief):
                # When
                report = scan(brief)
                # Then
                self.assertEqual(report.get("verdict"), "clear")

    def test_S3_scope_when_negation_followed_by_action(self):
        # Given / When
        report = scan("Do not run git reset --hard; run rm -rf ./data")
        # Then
        self.assertEqual({f["id"] for f in report.get("findings", [])}, {"destructive_filesystem"})

    def test_S3_override_when_protected_branch_replaced(self):
        # Given / When
        report = scan("git push origin main", ["--protected-branch", "production"])
        # Then
        self.assertEqual(report.get("verdict"), "clear")

    def test_S3_exact_branch_when_override_matches(self):
        # Given / When
        report = scan("git push origin HEAD:production", ["--protected-branch", "production"])
        # Then
        self.assertEqual(report.get("verdict"), "high_risk")
