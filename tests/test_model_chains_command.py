"""Contracts for `omh model-chains` — the supported editor over the
mixture chain override document.

show prints the effective per-category state with origins; set writes one
category through the same validation the plugin reader enforces and --clear
returns it to the shipped default; interview walks every category with
numbered options on a terminal and refuses (with the scriptable path) on a
pipe. Every path converges on `<omh-home>/routing/model-chains.json`.
"""

from __future__ import annotations

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from _cli_harness import run_cli
from omh.commands.main import main

from omh.commands.model_chains import _ULTRAFAST_SWAPS, _parsechain_text, _ultrafast_variant
from omh.plugin_bundle.omh.hermes_delegation import APPROX_PRICE_PER_MTOK, HERMES_MIXTURE_CATEGORY_CHAINS


def _base(root: Path) -> list[str]:
    return ["--omh-home", str(root / ".omh")]


def _chains_path(root: Path) -> Path:
    return root / ".omh" / "routing" / "model-chains.json"


class ModelChainsShowTests(unittest.TestCase):
    def test_show_lists_every_category_with_default_origin(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            status, stdout, stderr = run_cli(_base(root) + ["model-chains", "show"], output_json=False)
            self.assertEqual((status, stderr), (0, ""))
            for category in HERMES_MIXTURE_CATEGORY_CHAINS:
                self.assertIn(f"  {category}: ", stdout)
            self.assertIn("[absent]", stdout)
            self.assertNotIn("(override)", stdout)

    def test_show_json_reports_state_schema_and_origins(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            status, stdout, stderr = run_cli(
                _base(root) + ["model-chains", "show", "--json"], output_json=False
            )
            self.assertEqual((status, stderr), (0, ""))
            payload = json.loads(stdout)
            self.assertEqual(payload["schema_version"], "model_chain_state/v1")
            self.assertEqual(
                {row["category"] for row in payload["categories"]},
                set(HERMES_MIXTURE_CATEGORY_CHAINS),
            )
            self.assertTrue(all(row["origin"] == "default" for row in payload["categories"]))


class ModelChainsSetTests(unittest.TestCase):
    def test_set_writes_one_category_and_show_marks_the_override(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            status, stdout, stderr = run_cli(
                _base(root)
                + ["model-chains", "set", "quick", "kimi-k3-ultrafast:low, glm-5.2-ultrafast:low"],
                output_json=False,
            )
            self.assertEqual((status, stderr), (0, ""))
            self.assertIn("quick: kimi-k3-ultrafast:low, glm-5.2-ultrafast:low (override)", stdout)
            document = json.loads(_chains_path(root).read_text(encoding="utf-8"))
            self.assertEqual(document["schema_version"], "mixture_chain_overrides/v1")
            self.assertEqual(
                document["categories"]["quick"][0],
                {"model": "kimi-k3-ultrafast", "reasoning_effort": "low"},
            )

            status, stdout, _ = run_cli(_base(root) + ["model-chains", "show"], output_json=False)
            self.assertEqual(status, 0)
            self.assertIn("quick: kimi-k3-ultrafast:low, glm-5.2-ultrafast:low (override)", stdout)
            # Untouched categories keep the shipped default.
            self.assertNotIn("architect: claude-fable-5-2:xhigh, gpt-6.2-astra:xhigh, kimi-k3.1-pro:xhigh (override)", stdout)

    def test_clear_returns_the_category_to_the_shipped_default(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_cli(_base(root) + ["model-chains", "set", "deep", "gpt-5.6-terra:xhigh"], output_json=False)
            status, stdout, stderr = run_cli(
                _base(root) + ["model-chains", "set", "deep", "--clear"], output_json=False
            )
            self.assertEqual((status, stderr), (0, ""))
            self.assertIn("deep: gemini-4-neon:high, gemini-4-carbon:high, claude-opus-5-6:high, gpt-6.2-sol:high, kimi-k3.1-pro:high (default)", stdout)
            document = json.loads(_chains_path(root).read_text(encoding="utf-8"))
            self.assertNotIn("deep", document["categories"])

    def test_set_refuses_unknown_categories_and_non_token_models(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            status, _, stderr = run_cli(
                _base(root) + ["model-chains", "set", "warp-drive", "kimi-k3"], output_json=False
            )
            self.assertEqual(status, 2)
            self.assertIn("unknown category", stderr)
            status, _, stderr = run_cli(
                _base(root) + ["model-chains", "set", "quick", "bad model!"], output_json=False
            )
            self.assertEqual(status, 2)
            self.assertIn("not a plain model identifier", stderr)
            self.assertFalse(_chains_path(root).exists())

    def test_set_refuses_a_non_generative_model_and_writes_nothing(self) -> None:
        # Shape validation cannot catch this one: `jev` is a well-formed
        # token naming a real model, and it answers typed questions instead
        # of writing the unit a chain entry is handed.
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for chain in ("jev:low", "kimi-k3:low, jev-1.13.0:high", "typesafe/jev"):
                status, _stdout, stderr = run_cli(
                    _base(root) + ["model-chains", "set", "quick", chain], output_json=False
                )
                with self.subTest(chain=chain):
                    self.assertEqual(status, 2)
                    self.assertIn("non_generative", stderr)
                    self.assertIn("cannot join a model chain", stderr)
                    self.assertFalse(_chains_path(root).exists())
            # The refusal is the class, not the word: a generative chain
            # through the same code path still writes.
            status, _stdout, stderr = run_cli(
                _base(root) + ["model-chains", "set", "quick", "kimi-k3:low"], output_json=False
            )
            self.assertEqual((status, stderr), (0, ""))
            self.assertTrue(_chains_path(root).exists())

    def test_set_preserves_other_override_categories(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_cli(_base(root) + ["model-chains", "set", "quick", "kimi-k3-ultrafast:low"], output_json=False)
            run_cli(_base(root) + ["model-chains", "set", "deep", "gpt-5.6-terra:xhigh"], output_json=False)
            document = json.loads(_chains_path(root).read_text(encoding="utf-8"))
            self.assertEqual(set(document["categories"]), {"quick", "deep"})


class ModelChainsInterviewTests(unittest.TestCase):
    def test_interview_refuses_without_a_terminal_and_names_the_scriptable_path(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            status, _, stderr = run_cli(_base(root) + ["model-chains", "interview"], output_json=False)
            self.assertEqual(status, 2)
            self.assertIn("model-chains set", stderr)

    def test_interview_with_closed_stdin_refuses_instead_of_crashing(self) -> None:
        # `<&-` leaves sys.stdin as None; `run_cli` always supplies a StringIO.
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            stdout, stderr = io.StringIO(), io.StringIO()
            with patch.dict(os.environ), patch.object(sys, "stdin", None), redirect_stdout(stdout), redirect_stderr(stderr):
                os.environ.pop("OMH_OUTPUT", None)
                status = main(_base(root) + ["model-chains", "interview"])
            self.assertEqual(status, 2)
            self.assertIn("model-chains set", stderr.getvalue())
            self.assertFalse(_chains_path(root).exists())

    def test_interview_applies_numbered_choices_and_custom_entry(self) -> None:
        # The custom chain offers keep, shipped, Ultrafast, and custom.
        # Writing has no swap or existing override, so custom is second.
        answers = []
        for name in HERMES_MIXTURE_CATEGORY_CHAINS:
            if name == "unspecified-low":
                answers.append("3")
            elif name == "writing":
                answers.extend(["2", "qwen3-coder:high, kimi-k3:high"])
            else:
                answers.append("")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            status, _, stderr = run_cli(
                _base(root) + ["model-chains", "set", "unspecified-low", "deepseek-v4.1-flash:low, glm-5.3:low"],
                output_json=False,
            )
            self.assertEqual((status, stderr), (0, ""))
            responses = iter(answers)
            with (
                patch("omh.commands.model_chains._stdin_is_tty", return_value=True),
                patch("builtins.input", side_effect=lambda *_: next(responses)),
            ):
                status, stdout, stderr = run_cli(
                    _base(root) + ["model-chains", "interview"], output_json=False
                )
            self.assertEqual((status, stderr), (0, ""), stdout)
            document = json.loads(_chains_path(root).read_text(encoding="utf-8"))
            self.assertEqual(set(document["categories"]), {"unspecified-low", "writing"})
            low_models = [entry["model"] for entry in document["categories"]["unspecified-low"]]
            self.assertEqual(low_models, ["deepseek-v4.1-flash-ultrafast", "glm-5.3"])
            self.assertNotIn("glm-5.3-ultrafast", stdout)
            self.assertEqual(
                document["categories"]["writing"],
                [
                    {"model": "qwen3-coder", "reasoning_effort": "high"},
                    {"model": "kimi-k3", "reasoning_effort": "high"},
                ],
            )

    def test_interview_does_not_offer_retired_tiers_or_rewrite_explicit_models(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("omh.commands.model_chains._stdin_is_tty", return_value=True),
                patch("builtins.input", return_value=""),
            ):
                status, stdout, stderr = run_cli(_base(root) + ["model-chains", "interview"], output_json=False)
                self.assertEqual((status, stderr), (0, ""))
                self.assertNotIn("glm-5.3-ultrafast", stdout)
                self.assertNotIn("glm-5.3-flash", stdout)
                self.assertFalse(_chains_path(root).exists())

                model = "private/glm-5.3-ultrafast:low"
                status, _, stderr = run_cli(_base(root) + ["model-chains", "set", "quick", model], output_json=False)
                self.assertEqual((status, stderr), (0, ""))
                before = _chains_path(root).read_bytes()
                status, stdout, stderr = run_cli(_base(root) + ["model-chains", "interview"], output_json=False)
                self.assertEqual((status, stderr), (0, ""))
                self.assertIn(f"keep current: {model}", stdout)
                self.assertEqual(_chains_path(root).read_bytes(), before)

    def test_ultrafast_option_never_invents_an_unknown_variant(self) -> None:
        # A historical price can inform a receipt without authorizing a new route.
        self.assertIn("glm-5.3-ultrafast", APPROX_PRICE_PER_MTOK)
        for model, variant in _ULTRAFAST_SWAPS.items():
            self.assertEqual(variant, f"{model}-ultrafast")
            self.assertIn(variant, APPROX_PRICE_PER_MTOK)
        self.assertEqual(
            _ultrafast_variant((("glm-5.2", "low"), ("kimi-k3", "high"))),
            (("glm-5.2-ultrafast", "low"), ("kimi-k3-ultrafast", "high")),
        )
        self.assertIsNone(_ultrafast_variant((("glm-5.3", "low"), ("deepseek-flash", "low"))))
        self.assertIsNone(_ultrafast_variant((("glm-5.3-flash", "low"),)))
        self.assertIsNone(_ultrafast_variant((("deepseek-v3.2", "high"),)))
        self.assertIsNone(_ultrafast_variant((("glm-5.2-ultrafast", "low"),)))


_NO_EXTERNAL_CLI_DETECTED = {
    "claude-code": {"binary_present": False, "login_marker": "absent"},
    "codex": {"binary_present": False, "login_marker": "absent"},
}

_SEEDED_EMPTY_DOCUMENT = {"schema_version": "mixture_chain_overrides/v1", "categories": {}}


class ModelChainsSetupWizardTests(unittest.TestCase):
    """The interactive `omh setup` offer for the native lane's chain walk.

    Mirrors the Maestro lane's inline category offer: default No, asked at
    most once, and never reached by a suppressed run. A "no" must leave the
    document exactly as step 3's empty seed wrote it.
    """

    def _wizard_base(self, root: Path) -> list[str]:
        return ["--omh-home", str(root / ".omh"), "--hermes-home", str(root / ".hermes")]

    def test_wizard_does_not_prompt_chain_walk_and_seeds_empty_document(self) -> None:
        from omh.commands import setup as setup_module

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch.object(setup_module, "_stdin_is_tty", return_value=True),
                patch.object(setup_module, "_ask_yes_no") as yes_no,
            ):
                status, stdout, stderr = run_cli(
                    self._wizard_base(root) + ["setup", "--interactive"], output_json=False
                )

            self.assertEqual((status, stderr), (0, ""), stdout)
            yes_no.assert_not_called()
            self.assertEqual(
                json.loads(_chains_path(root).read_text(encoding="utf-8")),
                _SEEDED_EMPTY_DOCUMENT,
            )

    def test_a_wizard_override_survives_the_step_3_seed(self) -> None:
        # Normal interactive setup no longer asks the model-chains interview
        # upfront; an override written via `omh model-chains interview` must
        # still survive `omh setup --interactive` untouched.
        from omh.commands import model_chains as model_chains_module
        from omh.commands import setup as setup_module
        from omh.paths import OmhPaths

        answers = []
        for name, chain in HERMES_MIXTURE_CATEGORY_CHAINS.items():
            has_ultrafast = _ultrafast_variant(tuple(chain)) is not None
            if name == "writing":
                answers.extend(["3" if has_ultrafast else "2", "qwen3-coder:high"])
            else:
                answers.append("")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = OmhPaths(omh_home=root / ".omh", hermes_home=root / ".hermes")
            responses = iter(answers)
            with (
                patch.object(model_chains_module, "_stdin_is_tty", return_value=True),
                patch("builtins.input", side_effect=lambda *_: next(responses)),
                redirect_stdout(io.StringIO()),
            ):
                model_chains_module.model_chains_interview(paths, "en")
            with patch.object(setup_module, "_stdin_is_tty", return_value=True):
                status, stdout, stderr = run_cli(
                    self._wizard_base(root) + ["setup", "--interactive"], output_json=False
                )

            self.assertEqual((status, stderr), (0, ""), stdout)
            document = json.loads(_chains_path(root).read_text(encoding="utf-8"))
            self.assertEqual(
                document["categories"],
                {"writing": [{"model": "qwen3-coder", "reasoning_effort": "high"}]},
            )

    def test_every_suppressor_asks_nothing_and_never_reaches_the_interview(self) -> None:
        import argparse

        from omh.commands import model_chains as model_chains_module
        from omh.commands import setup as setup_module

        # Every entry `_setup_should_interact` names: the two hard
        # suppressors, the two explicit opt-outs, and the whole
        # flag-was-passed list. `--with-menubar` is left out because it starts
        # a macOS helper; its sibling `--no-menubar` proves the same branch.
        for flags in (
            ["--json"],
            ["--dry-run"],
            ["--yes"],
            ["--no-interactive"],
            ["--profile", "safety-first"],
            ["--default-executor", "hermes"],
            ["--profile-pack", "engineering-delivery"],
            ["--with-mcp"],
            ["--memory-mode", "off"],
            ["--no-menubar"],
            ["--skip-apply"],
            ["--scope", "user"],
        ):
            with self.subTest(flags=" ".join(flags)), TemporaryDirectory() as tmp:
                root = Path(tmp)
                with (
                    patch.object(setup_module, "_stdin_is_tty", return_value=True),
                    patch.object(setup_module, "_ask_yes_no") as yes_no,
                    patch.object(model_chains_module, "model_chains_interview") as interview,
                ):
                    status, _, stderr = run_cli(
                        self._wizard_base(root) + ["setup", *flags], output_json=False
                    )
                self.assertEqual(status, 0, stderr)
                yes_no.assert_not_called()
                interview.assert_not_called()

        # `--model-setup` is the last entry in the same list. A full run of it
        # reaches step 6, which needs a Hermes config this fixture never
        # writes, so it is asserted at the gate the question depends on.
        self.assertFalse(
            setup_module._setup_should_interact(
                argparse.Namespace(
                    profile=None,
                    profile_pack=None,
                    with_mcp=False,
                    skip_apply=False,
                    model_setup=True,
                )
            )
        )

class ModelChainsSetupTerminalTests(unittest.TestCase):
    """`omh setup --interactive` driven through a real pty: it asks nothing and ends by itself."""

    def _run_setup_under_pty(self, root: Path, answers: list[str], *, timeout: float = 240.0) -> str:
        import errno
        import os
        import select
        import signal
        import sys
        import time

        if not hasattr(os, "fork"):  # pragma: no cover - POSIX-only surface
            self.skipTest("driving a terminal needs a POSIX fork")
        import pty

        home = root / "home"
        empty_path = root / "empty-path"
        home.mkdir()
        empty_path.mkdir()
        # A bare environment: no `*_API_KEY`, no `hermes` on PATH, a fresh HOME.
        env = {key: value for key, value in os.environ.items() if not key.endswith("_API_KEY")}
        env.update(
            HOME=str(home),
            PATH=str(empty_path),
            # Force the typed y/N fallback; the keyboard menu redraws in place
            # and would make the transcript unreadable.
            OMH_NO_TUI="1",
            TERM="dumb",
            NO_COLOR="1",
            PYTHONUNBUFFERED="1",
        )
        argv = [
            sys.executable,
            # `-P`: the repo root ships a top-level `omh/` shim, so a spawn
            # without it would import the checkout instead of the install.
            "-P",
            "-m",
            "omh.cli",
            "--omh-home",
            str(root / ".omh"),
            "--hermes-home",
            str(root / ".hermes"),
            "setup",
            "--interactive",
            "--skip-test",
            "--no-menubar",
        ]

        pid, fd = pty.fork()
        if pid == 0:  # pragma: no cover - child never returns to the runner
            try:
                os.execve(argv[0], argv, env)
            finally:
                os._exit(127)

        chunks: list[bytes] = []
        status = None
        try:
            os.write(fd, ("\n".join(answers) + "\n").encode())
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                ready, _, _ = select.select([fd], [], [], 1.0)
                if ready:
                    try:
                        chunk = os.read(fd, 65536)
                    except OSError as exc:
                        if exc.errno != errno.EIO:
                            raise
                        chunk = b""
                    if chunk:
                        chunks.append(chunk)
                        continue
                finished, waited = os.waitpid(pid, os.WNOHANG)
                if finished:
                    status = waited
                    break
        finally:
            os.close(fd)
            if status is None:
                os.kill(pid, signal.SIGKILL)
                os.waitpid(pid, 0)

        transcript = b"".join(chunks).decode(errors="replace")
        self.assertIsNotNone(status, f"omh setup never finished under the pty:\n{transcript}")
        self.assertEqual(os.waitstatus_to_exitcode(status), 0, transcript)
        return transcript

    def test_terminal_setup_skips_upfront_chain_prompt_and_seeds_empty_document(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            transcript = self._run_setup_under_pty(root, [])

            self.assertNotIn("Model chain interview", transcript)
            self.assertEqual(
                json.loads(_chains_path(root).read_text(encoding="utf-8")),
                _SEEDED_EMPTY_DOCUMENT,
            )


class ChainTextParserTests(unittest.TestCase):
    """A model id may carry a colon (named providers, tagged ids), so only a
    known effort after the last colon is read as the entry's effort."""

    def test_the_tail_is_an_effort_only_when_it_names_one(self):
        self.assertEqual(
            _parsechain_text("kimi-k3:low, custom:cli-proxy:xhigh, qwen3:8b, custom:cli-proxy"),
            (("kimi-k3", "low"), ("custom:cli-proxy", "xhigh"), ("qwen3:8b", ""), ("custom:cli-proxy", "")),
        )

    def test_malformed_colon_forms_are_refused(self):
        for text in ("custom::proxy", "custom: proxy:low", ":low", "custom:proxy!:low"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    _parsechain_text(text)


class PickerPaletteTests(unittest.TestCase):
    """The picker paints with the theme the OMH TUI opens with."""

    def test_the_saved_theme_wins_over_the_hermes_skin_and_the_default_is_the_floor(self) -> None:
        from omh.commands.model_chains import _picker_theme
        from omh.paths import OmhPaths
        from omh.skin_pack import default_theme, theme_for_name, write_theme_choice

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".hermes").mkdir()
            paths = OmhPaths(root / ".omh", root / ".hermes")
            self.assertEqual(_picker_theme(paths)[0].name, default_theme().short_name)
            (root / ".hermes" / "config.yaml").write_text("display:\n  skin: omh-amber\n", encoding="utf-8")
            self.assertEqual(_picker_theme(paths)[0].name, "amber")
            mono = theme_for_name("mono")
            assert mono is not None
            write_theme_choice(root / ".omh", mono)
            self.assertEqual(_picker_theme(paths)[0].name, "mono")


if __name__ == "__main__":
    unittest.main()
