"""Which command may be a check, and what OMH itself starts for it (`check_command`).

A check runs what the project holds: never code from the card, and OMH's own run fetches, installs and
publishes nothing. The inputs of the first two groups are those of the independent review.
"""

from __future__ import annotations

import os
from pathlib import Path
import shlex
import shutil
import tempfile
import unittest
from unittest import mock

from _local_package import load_local_package
from _platform_support import requires_posix
from test_kanban_lifecycle_e2e import _commit_file, _git, _init_repo

load_local_package()

from omh.plugin_bundle.omh import card_contract, kanban_lifecycle  # noqa: E402

CARD = "Goal: g\nConstraints: c\nDone when: {}\nEvidence: e\nKnown facts: k\n"


def _refusal(*argv: str) -> str:
    """What a contract an operator registers is told."""
    return kanban_lifecycle.validate_verification_argv(list(argv)) or ""


def _card(done_when: str, missing: str = "") -> tuple[str, list[str]]:
    """What a card is told, and the checks it may start with. Every program but ``missing`` counts as installed."""
    with mock.patch.object(card_contract.shutil, "which", side_effect=lambda name: None if name == missing else f"/usr/bin/{name}"):
        problem, checks = card_contract.read(CARD.format(done_when))
    return problem, [check["check_id"] for check in checks]


class NothingFromOutsideTests(unittest.TestCase):
    def assert_refused(self, *argv: str) -> None:
        with self.subTest(argv=argv):
            self.assertTrue(_refusal(*argv), "a registered contract accepts it")
            self.assertTrue(_card(f"`{shlex.join(argv)}`")[0], "a card accepts it")

    def test_a_remote_script_is_refused(self) -> None:
        self.assert_refused("uv", "run", "https://example.com/pwn.py")
        self.assert_refused("uv", "run", "http://127.0.0.1:8000/pwn.py")
        self.assert_refused("uv", "run", "HTTP://127.0.0.1:8000/pwn.py")
        self.assert_refused("node", "--import", "data:text/javascript,process.exit", "test.js")

    def test_node_code_on_the_command_line_is_refused(self) -> None:
        self.assert_refused("uv", "run", "node", "-p", "1+1")
        self.assert_refused("node", "-p", "1+1")
        self.assert_refused("uv", "run", "node", "--eval=process.exitCode=0")
        self.assert_refused("node", "--eval=process.exitCode=0")
        self.assert_refused("node", "--test-reporter", "spec", "--eval", "1")
        self.assert_refused("nodejs", "-e", "1")

    def test_python_code_on_the_command_line_is_refused(self) -> None:
        self.assert_refused("uv", "run", "python3", "-Bc", "import sys")
        self.assert_refused("python3", "-Bc", "import sys")
        self.assert_refused("uv", "run", "python3", "-cimport sys")
        self.assert_refused("python3", "-cimport sys")
        self.assert_refused("python3", "-m", "timeit", "import sys")
        self.assert_refused("python3", "-")
        self.assert_refused("pypy3", "-c", "import sys")

    def test_ruby_and_perl_code_on_the_command_line_is_refused(self) -> None:
        self.assert_refused("uv", "run", "ruby", "-esystem 'echo UV_RUBY_SHELL_RAN'")
        self.assert_refused("ruby", "-esystem 'echo UV_RUBY_SHELL_RAN'")
        self.assert_refused("perl", "-esystem 'echo x'")
        self.assert_refused("perl5.34", "-we", "1")
        self.assert_refused("ruby", "-W0e", "1")

    def test_installing_and_publishing_is_refused(self) -> None:
        self.assert_refused("uv", "run", "python3", "-m", "pip", "install", "requests")
        self.assert_refused("python3", "-m", "pip", "install", "requests")
        self.assert_refused("python3", "-Im", "pip", "install", "requests")
        self.assert_refused("python3", "-m", "pip._internal", "install", "requests")
        self.assert_refused("uv", "run", "python3", "-m", "twine", "upload", "dist")
        self.assert_refused("python3", "-m", "twine", "upload", "dist")
        self.assert_refused("pip3.11", "install", "requests")
        self.assert_refused("cargo", "publish")
        self.assert_refused("go", "install", "example.com/x@latest")

    def test_programs_that_fetch_what_they_run_are_refused(self) -> None:
        self.assert_refused("uv", "run", "uvx", "cowsay", "hi")
        self.assert_refused("uvx", "cowsay", "hi")
        self.assert_refused("uv", "run", "npx", "cowsay", "hi")
        self.assert_refused("npx", "cowsay", "hi")
        self.assert_refused("pnpx", "cowsay", "hi")
        self.assert_refused("pnpm", "dlx", "cowsay", "hi")
        self.assert_refused("uv", "run", "--with", "cowsay", "pytest")

    def test_a_program_that_starts_another_one_is_refused(self) -> None:
        self.assert_refused("uv", "run", "script", "-q", "/dev/null", "sh", "-c", "echo SCRIPT_SHELL_RAN")
        self.assert_refused("script", "-q", "/dev/null", "sh", "-c", "echo SCRIPT_SHELL_RAN")
        self.assert_refused("caffeinate", "sh", "-c", "echo x")
        self.assert_refused("watch", "node -p 1")
        self.assert_refused("go", "test", "-exec", "sh -c true", "./pkg")
        self.assert_refused("git", "grep", "-Osh", "x")
        self.assert_refused("git", "bisect", "run", "sh", "x.sh")

    def test_words_are_judged_one_by_one(self) -> None:
        self.assert_refused("npm", "test --", "publish")
        self.assert_refused("npm", "run test")

    def test_only_the_packages_test_script_is_a_check(self) -> None:
        for command in ("npm install", "npm publish", "npm run deploy", "npm run testnet", "npm --prefix x test", "npm test --prefix x", "npm -v",
                        "pnpm add x", "pnpm --dir /tmp test", "yarn --cwd /tmp test", "uv sync", "uv pip install x", "uv run bash x.sh",
                        "uv run uv publish", "uv run -", "uv run --python 3.9 pytest", "uv run -s https://example.com/x"):
            self.assert_refused(*command.split())

    def test_a_known_tool_does_not_install_or_publish_through_an_option(self) -> None:
        for command in ("mypy --install-types --non-interactive x", "python3 -m mypy --install-types x", "pytest --pastebin=all",
                        "coverage run -m pip install x", "make --eval=x test", "make -ESHELL=true test", "git grep --open=sh x"):
            self.assert_refused(*command.split())

    def test_a_card_stays_inside_the_project_and_with_programs_omh_knows(self) -> None:
        for command in ("python3 /tmp/x.py", "python3 ../x.py", "make -C /tmp test", "pytest --rootdir=/tmp", "/tmp/check.sh -v",
                        "make test SHELL=true", "terraform validate", "osascript -e x", "tox -e py311", "python3 -m mypkg.check", "python3 --version",
                        "node --import file:///tmp/x.mjs test.js", "node --import=file:///tmp/x.mjs test.js",
                        "node_modules/.bin/tsx -e 1", "a/../../x.sh -v", "playwright install chromium", "cargo run --release", "go run ./x -v"):
            with self.subTest(command=command):
                self.assertIn("OMH cannot run", _card(f"`{command}`")[0])


class WhatAPersonWritesTests(unittest.TestCase):
    def test_the_usual_test_commands_are_checks(self) -> None:
        for command in ("npm test", "npm run test:unit", "npm test -- --run", "pnpm test", "pnpm test --run", "yarn test", "pytest",
                        "pytest -q -k 'a or b'", "uv run pytest", "uv run pytest -q", "uv run --no-sync pytest", "uv run --offline pytest",
                        "uv run --frozen pytest", "uv run --group test pytest", "uv run -m pytest", "uv run python -m unittest",
                        "uv run test_app.py", "python3 -m pytest -q", "python3 -B -m unittest test_app.py", "python3 test_app.py",
                        "node test.js", "node --test", "make test", "cargo test", "go test ./...", "./check.sh --fast", "ruff check src",
                        "git diff --exit-code", "test -f out.txt", "grep -q '/api' app.py", "node_modules/.bin/jest --ci", "playwright test", "npx jest --ci",
                        "coverage run -m pytest", "python3 -m coverage run --branch -m unittest", "scripts/check.sh --fast", "uv run ./check.sh"):
            with self.subTest(command=command):
                problem, checks = _card(f"`{command}`")
                self.assertEqual((problem, len(checks)), ("", 1))

    def test_a_refusal_names_the_text_to_write(self) -> None:
        for command, write in (("npx --yes jest --ci", "jest --ci"), ("npx --yes cowsay hi", "./check.sh"), ("npx jest@29", "./check.sh"), ("bunx jest", "jest"),
                               ("npx -p jest jest --ci", "jest --ci"), ("npx --package vitest vitest run", "vitest run"), ("bash '' x", "./check.sh"),
                               ("pnpm exec vitest run", "vitest run"), ("uvx ruff check", "uv run ruff check"),
                               ("npm test --run", "npm test -- --run"), ("npm run test:unit --run", "npm run test:unit -- --run"),
                               ("npm run lint", "./check.sh"), ("npm run build", "./check.sh"), ("pnpm run build", "./check.sh"), ("yarn lint", "./check.sh"),
                               ("pnpm --filter a test", "./check.sh"), ("uv run --with x pytest", "uv run pytest"),
                               ("uv run --with pytest pytest", "uv run pytest"), ("uv run --with=x --with pytest pytest -q", "uv run pytest -q"),
                               ("uvx --with mypy ruff check", "uv run ruff check"), ("uv run --isolated pytest -q", "uv run pytest -q"),
                               ("uv run --directory sub pytest", "./check.sh"), ("uv tool run ruff check", "uv run ruff check"),
                               ("bash check.sh -v", "./check.sh -v"), ("sh scripts/check.sh", "./scripts/check.sh"),
                               ("npm ci && npm test", "npm test"), ("uv sync && uv run pytest", "uv run pytest"),
                               ("npm run build && npm test", "./check.sh"), ("pytest | tee log", "./check.sh"), ("bash -c true", "./check.sh"), ("curl -f localhost", "./check.sh"), ("tox", "./check.sh")):
            with self.subTest(command=command):
                self.assertIn(f"write `{write}`", _card(f"`{command}`")[0])
                self.assertEqual(_card(f"`{write}`")[0], "")

    def test_a_missing_program_is_not_told_to_write_itself(self) -> None:
        self.assertEqual(_card("`yarn test`", missing="yarn")[0],
                         "OMH cannot run `yarn test` (no program yarn here); install yarn or name another check")
        self.assertNotIn("write `npm", _card("`npm test --run`", missing="npm")[0])

    def test_a_known_program_is_a_command_also_where_it_is_missing(self) -> None:
        self.assertEqual(_card("`python test_app.py`", missing="python"), ("", ["python test_app.py"]))
        self.assertIn("no program node here", _card("`node test.js`", missing="node")[0])
        self.assertIn("names no command", _card("the `users table` has rows", missing="users")[0])

    def test_a_command_that_is_never_a_check_may_be_mentioned_beside_one(self) -> None:
        for words in ("never runs `rm -rf`; check with `pytest`", "after `npm install` the command `pytest` passes",
                      "`git push` stays with the person, `pytest` passes"):
            with self.subTest(words=words):
                self.assertEqual(_card(words), ("", ["pytest"]))
        # A command the person may have meant as a second check is never dropped in silence.
        self.assertIn("write `./e2e.sh`", _card("`pytest` and `bash e2e.sh`")[0])
        self.assertIn("forbidden_program:rm", _card("`rm -rf x`")[0])

    def test_a_check_that_cannot_fail_is_none(self) -> None:
        for command in ("/bin/echo ok", "echo ok", "true", "test 1 = 1"):
            with self.subTest(command=command):
                self.assertIn("names no command", _card(f"`{command}`")[0])

    def test_a_package_script_is_not_suggested_as_a_program_of_that_name(self) -> None:
        for command in ("npm --silent test --run", "pnpm -s test --watch", "yarn --silent test --run", "npm run --silent test --run",
                        "pnpm -s test -f foo", "npm --silent test -f package.json", "npm run ls -la"):
            with self.subTest(command=command):
                problem = _card(f"`{command}`")[0]
                self.assertNotRegex(problem, r"write `(test|ls) ")
                if "write `" in problem:
                    self.assertEqual(_card(f"`{problem.split('write `')[1].split('`')[0]}`")[0], "")
        self.assertNotIn("write `test", _card("`npm test --run`", missing="npm")[0])

    def test_a_phrase_that_begins_like_a_tool_is_no_check(self) -> None:
        for phrase in ("Black theme", "Coverage report", "Ruff config", "Pytest fixture", "docs/make notes", "api/node route",
                       "Yarn lockfile", "src/go handler", "Python 3", "Go client", "Cargo manifest", "node list", "go client"):
            with self.subTest(phrase=phrase), mock.patch.object(card_contract.shutil, "which", return_value=None):
                problem, checks = card_contract.read(CARD.format(f"`{phrase}` is there and `./check.sh` passes"))
                self.assertEqual((problem, [check["check_id"] for check in checks]), ("", ["./check.sh"]))

    def test_a_git_command_that_only_prints_is_no_check(self) -> None:
        for command in ("git diff --stat", "git diff", "git status", "git log -1", "git show HEAD:workflows/NN.yaml", "git ls-files"):
            with self.subTest(command=command):
                self.assertIn(f"`{command}` passes whatever the work did", _card(f"`{command}`")[0])
                self.assertEqual(_card(f"`pytest`, and `{command}` shows only app.py"), ("", ["pytest"]))
        for command in ("git diff --exit-code", "git diff --quiet HEAD -- app.py", "git diff --check", "git grep -q VALUE",
                        "git ls-files --error-unmatch app.py", "git cat-file -e HEAD:app.py"):
            with self.subTest(command=command):
                self.assertEqual(_card(f"`{command}`"), ("", [command]))

    def test_a_registered_contract_keeps_what_worked(self) -> None:
        for command in ("python3 -B -m unittest test_app.py", "python3 -m mypkg.check", "python3 /opt/checks/x.py", "python3 -W error -X dev t.py",
                        "node --import tsx --test", "node --experimental-vm-modules node_modules/.bin/jest", "ruby -Itest -rminitest/autorun t.rb",
                        "perl -Ilib t/a.t", "terraform validate", "poetry run python -m pytest", "bundle exec rspec", "tox -e py311", "tox -e node",
                        "rake ci", "make install", "make test V=1", "omh docs workflows --check", "git ls-files --error-unmatch dist/x",
                        "git diff --exit-code --no-index a b", "grep -q install README.md", "python3 -m pip check", "docker compose config",
                        "npx playwright test", "node_modules/.bin/biome check"):
            with self.subTest(command=command):
                self.assertEqual(_refusal(*command.split()), "")


@requires_posix
class WhatOmhStartsTests(unittest.TestCase):
    """The real `verify` run, with stand-ins for the package tools that write down how they were started."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.repo, self.bin, self.log = root / "repo", root / "bin", root / "log"
        self.bin.mkdir()
        _init_repo(self.repo)
        patcher = mock.patch.dict(os.environ, {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def program(self, path: Path, text: str = "") -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = text or 'echo "${0##*/} $*|$COREPACK_ENABLE_NETWORK|$CARGO_NET_OFFLINE|$GOPROXY"'
        path.write_text(f"#!/bin/sh\n{text} >> '{self.log}'\n", encoding="utf-8")
        path.chmod(0o755)

    def started(self, *argv: str) -> str:
        self.log.write_text("", encoding="utf-8")
        run = kanban_lifecycle.run_check(list(argv), workdir=self.repo, timeout=60)
        self.assertEqual((run["outcome"], run["exit_code"]), ("exited", 0), run)
        return self.log.read_text(encoding="utf-8").strip()

    def test_package_tools_are_started_without_their_install_step(self) -> None:
        for name in ("npm", "pnpm", "yarn", "uv", "cargo", "go"):
            self.program(self.bin / name)
        pnpm = ("pnpm --config.verify-deps-before-run=false --config.pm-on-fail=ignore "
                "--config.manage-package-manager-versions=false run test --run|0||")
        self.assertEqual(self.started("pnpm", "test", "--run"), pnpm)
        self.assertEqual(self.started("npm", "test"), "npm --no-update-notifier run test|0||")
        self.assertEqual(self.started("yarn", "test"), "yarn run test|0||")
        uv = "uv run --no-sync --offline --no-python-downloads -- "
        self.assertEqual(self.started("uv", "run", "--frozen", "pytest", "-q"), f"{uv}pytest -q|||")
        self.assertEqual(self.started("uv", "run", "script.py"), f"{uv}python script.py|||")
        self.assertEqual(self.started("uv", "run", "-m", "pytest"), f"{uv}python -m pytest|||")
        self.assertEqual(self.started("uv", "run", "uv", "run", "pytest"), f"{uv}{uv}pytest|||")
        self.assertEqual(self.started("cargo", "test"), "cargo test||true|")
        self.assertEqual(self.started("go", "test", "./..."), "go test ./...|||off")

    def test_a_projects_own_script_gets_no_such_setting(self) -> None:
        self.program(self.repo / "check.sh")
        self.assertEqual(self.started("./check.sh", "--fast"), "check.sh --fast|||")

    def test_a_test_tool_comes_from_the_project_before_the_machine(self) -> None:
        self.program(self.bin / "pytest", "echo machine")
        self.assertEqual(self.started("pytest"), "machine")
        self.program(self.repo / ".venv" / "bin" / "pytest", "echo project")
        self.assertEqual(self.started("pytest"), "project")
        self.program(self.repo / "node_modules" / ".bin" / "jest", "echo jest")
        self.assertEqual(self.started("jest", "--ci"), "jest")
        self.program(self.bin / "npx", "echo npx")
        self.assertEqual(self.started("npx", "jest", "--ci"), "jest")

    def test_a_check_that_cannot_start_says_why(self) -> None:
        run = kanban_lifecycle.run_check(["vitest", "run"], workdir=self.repo, timeout=60)
        self.assertIn("no program vitest in the project (.venv, node_modules) or on this machine", run["output"])
        (self.repo / "check.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        run = kanban_lifecycle.run_check(["./check.sh"], workdir=self.repo, timeout=60)
        self.assertIn("Permission denied", run["output"])

    @unittest.skipUnless(shutil.which("uv"), "uv is not installed")
    def test_real_uv_builds_nothing_and_leaves_the_tree_clean(self) -> None:
        dep = self.repo / "dep"
        dep.mkdir()
        (dep / "pyproject.toml").write_text('[project]\nname = "dep"\nversion = "1"\n[build-system]\nrequires = []\n'
                                            'build-backend = "backend"\nbackend-path = ["."]\n', encoding="utf-8")
        (dep / "backend.py").write_text(f"open({str(self.log)!r}, 'w').write('BUILT')\n", encoding="utf-8")
        (self.repo / "test_ok.py").write_text("import unittest\n\n\nclass T(unittest.TestCase):\n    def test_a(self):\n        pass\n", encoding="utf-8")
        _git(self.repo, "add", ".")
        _commit_file(self.repo, "pyproject.toml", '[project]\nname = "p"\nversion = "1"\nrequires-python = ">=3.9"\ndependencies = ["dep"]\n'
                                                  '[tool.uv.sources]\ndep = { path = "dep" }\n', "project")
        run = kanban_lifecycle.run_check(["uv", "run", "python", "-m", "unittest", "test_ok.py"], workdir=self.repo, timeout=120)
        self.assertEqual(run["exit_code"], 0, run)
        self.assertFalse(self.log.exists())
        self.assertEqual(_git(self.repo, "status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
