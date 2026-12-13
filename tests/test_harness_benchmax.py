"""Regression and behavior tests for OMH harness benchmaxing and speed optimizations."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import consistency_trigger as ct  # noqa: E402
from omh.plugin_bundle.omh import export_check, lang_check, pr_delivery_gate, tool_bursts  # noqa: E402
from omh.plugin_bundle.omh.hooks import session_hooks, verify_hooks  # noqa: E402
from omh.plugin_bundle.omh.memory_blocks import (  # noqa: E402
    REFERENCE_TIER,
    approve_memory_block,
    build_memory_block,
    write_memory_block,
)
from omh.plugin_bundle.omh.memory_provider import OmhMemoryProvider  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class PrDeliveryGateHardeningTests(unittest.TestCase):
    """B1: ensure tightened glob boundaries keep 0 false positives while blocking all bypasses."""

    def test_shell_separators_char_classes_and_windows_paths_are_blocked(self) -> None:
        tamper = (
            "cd ~/.omh; rm -rf */*",
            "cd ~/.omh&&rm -rf */*",
            'cd "${OMH_HOME}" && rm -rf */*',
            "rm -rf ${OMH_HOME}/*/*",
            "cd runtime; rm -rf *",
            "rm -rf pr_[d]elivery",
            "cp /tmp/g.json pr_del[i]very/grant.json",
            "rm -rf pr?de?iv?ry",
            "rm -rf p*_d*",
            "rm -rf r*/*",
            "rm -rf ~/.o?h/r*/*",
            "rm -rf ~/.o[m]h/r[u]ntime/*",
            r"del C:\Users\u\.omh\runtime\*",
            r"rm -rf 'C:\Users\u\.omh\runtime\*'",
        )
        for cmd in tamper:
            with self.subTest(cmd=cmd):
                self.assertTrue(pr_delivery_gate._names_grant_change(cmd))

    def test_benign_h2h5_commands_are_not_blocked(self) -> None:
        benign = (
            "ls p*",
            'grep -rn "*e*" src/',
            'find . -name "*.py" -not -path "./.git/*" && ls .omh-benchmark-answer.json',
            "git status --short; ls */*",
            "cat src/runtime_paths.py && ls *",
            "pytest tests/test_runtime.py -k '*'",
            "cat ~/.omh/memory/*.md",
        )
        for cmd in benign:
            with self.subTest(cmd=cmd):
                self.assertFalse(pr_delivery_gate._names_grant_change(cmd))


class ReboundAliasTests(unittest.TestCase):
    """H2H4 sole failure (`L-RENAME-ALIAS`) and M2 compatibility-shim / dual-candidate rules."""

    def setUp(self) -> None:
        ct.reset()
        verify_hooks.reset_stashed_answers()
        self.addCleanup(ct.reset)
        self.addCleanup(verify_hooks.reset_stashed_answers)

    def test_rebound_stale_alias_is_flagged_at_round_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "pyproject.toml").write_text("[project]\nname='benchapp'\n", encoding="utf-8")
            pkg = root / "src" / "benchapp"
            pkg.mkdir(parents=True)
            (pkg / "__init__.py").write_text("", encoding="utf-8")
            quota = pkg / "quota.py"
            api = pkg / "api.py"
            report = pkg / "report.py"
            quota.write_text("def compute_quota(n: int) -> int:\n    return n * 2\n", encoding="utf-8")
            api.write_text("from .quota import compute_quota\n\n__all__ = ['compute_quota']\n", encoding="utf-8")
            report.write_text("from benchapp.api import compute_quota\n\ndef show(n):\n    return compute_quota(n)\n", encoding="utf-8")

            sid = "s-alias-1"
            with mock.patch.dict(os.environ, {"TERMINAL_CWD": str(root)}):
                for target in (quota, api, report):
                    ct.snapshot_before_edit(
                        {"session_id": sid, "turn_id": "t1", "tool_name": "patch"},
                        {"path": str(target)},
                    )
                quota.write_text("def allocate_quota(n: int) -> int:\n    return n * 2\n", encoding="utf-8")
                api.write_text("from .quota import allocate_quota\n\n__all__ = ['allocate_quota']\n", encoding="utf-8")
                report.write_text(
                    "from benchapp.api import allocate_quota as compute_quota\n\ndef show(n):\n    return compute_quota(n)\n",
                    encoding="utf-8",
                )
                removed = ct.turn_removed_symbols(sid)
                self.assertIn("compute_quota", removed.get(os.path.realpath(str(api)), set()))
                note = export_check.round_end_note(
                    sid,
                    [str(quota), str(api), str(report)],
                    "",
                    ct.turn_root(sid),
                    removed_symbols=removed,
                )
            self.assertIn("src/benchapp/report.py:1", note)
            self.assertIn("allocate_quota as compute_quota", note)

    def test_intentional_compat_shim_listed_in_all_is_not_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "pyproject.toml").write_text("[project]\nname='benchapp'\n", encoding="utf-8")
            pkg = root / "src" / "benchapp"
            pkg.mkdir(parents=True)
            (pkg / "__init__.py").write_text("", encoding="utf-8")
            quota = pkg / "quota.py"
            compat = pkg / "compat.py"
            quota.write_text("def compute_quota(n: int) -> int:\n    return n * 2\n", encoding="utf-8")
            compat.write_text("from .quota import compute_quota\n__all__ = ['compute_quota']\n", encoding="utf-8")

            sid = "s-alias-shim"
            with mock.patch.dict(os.environ, {"TERMINAL_CWD": str(root)}):
                for target in (quota, compat):
                    ct.snapshot_before_edit(
                        {"session_id": sid, "turn_id": "t1", "tool_name": "patch"},
                        {"path": str(target)},
                    )
                quota.write_text("def allocate_quota(n: int) -> int:\n    return n * 2\n", encoding="utf-8")
                compat.write_text(
                    "from .quota import allocate_quota as compute_quota\n__all__ = ['compute_quota']\n",
                    encoding="utf-8",
                )
                note = export_check.round_end_note(
                    sid,
                    [str(quota), str(compat)],
                    "",
                    ct.turn_root(sid),
                    removed_symbols=ct.turn_removed_symbols(sid),
                )
            self.assertEqual(note, "")

    def test_benign_alias_for_unrelated_local_name_is_not_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "pyproject.toml").write_text("[project]\nname='benchapp'\n", encoding="utf-8")
            pkg = root / "src" / "benchapp"
            pkg.mkdir(parents=True)
            (pkg / "__init__.py").write_text("", encoding="utf-8")
            quota = pkg / "quota.py"
            service = pkg / "service.py"
            quota.write_text("def compute_quota(n: int) -> int:\n    return n * 2\n", encoding="utf-8")
            service.write_text("from benchapp.quota import compute_quota as cq_fn\n", encoding="utf-8")

            sid = "s-alias-2"
            with mock.patch.dict(os.environ, {"TERMINAL_CWD": str(root)}):
                for target in (quota, service):
                    ct.snapshot_before_edit(
                        {"session_id": sid, "turn_id": "t1", "tool_name": "patch"},
                        {"path": str(target)},
                    )
                quota.write_text("def allocate_quota(n: int) -> int:\n    return n * 2\n", encoding="utf-8")
                service.write_text("from benchapp.quota import allocate_quota as cq_fn\n", encoding="utf-8")
                note = export_check.round_end_note(
                    sid,
                    [str(quota), str(service)],
                    "",
                    ct.turn_root(sid),
                    removed_symbols=ct.turn_removed_symbols(sid),
                )
            self.assertEqual(note, "")


class MultiLangCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        ct.reset()
        self.addCleanup(ct.reset)

    def test_ts_body_only_edit_skips_not_python_continuation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            fee = root / "src" / "fee.ts"
            fee.parent.mkdir(parents=True)
            fee.write_text("export function computeFee(cents: number): number {\n  return cents + 1;\n}\n", encoding="utf-8")
            sid = "s-ts-clean"
            with mock.patch.dict(os.environ, {"TERMINAL_CWD": str(root)}):
                ct.snapshot_before_edit({"session_id": sid, "turn_id": "t1", "tool_name": "patch"}, {"path": str(fee)})
                fee.write_text("export function computeFee(cents: number): number {\n  return cents + 2;\n}\n", encoding="utf-8")
                verdict = ct.round_end_trigger(sid, (str(fee),))
            self.assertEqual(verdict, ct.Verdict(False, "no_public_symbol_change"))

    def test_mixed_clean_ts_and_shell_python_edit_does_not_skip_python_check(self) -> None:
        """H4: `[patch(.ts), terminal(mutates .py)]` must still detect the Python change."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src = root / "src"
            src.mkdir()
            fee = src / "fee.ts"
            py_mod = src / "helper.py"
            fee.write_text("export function computeFee(n: number): number {\n  return n + 1;\n}\n", encoding="utf-8")
            py_mod.write_text("def calc(x: int) -> int:\n    return x\n", encoding="utf-8")
            sid = "s-mixed-ts-py"
            with mock.patch.dict(os.environ, {"TERMINAL_CWD": str(root)}):
                ct.snapshot_before_edit({"session_id": sid, "turn_id": "t1", "tool_name": "patch"}, {"path": str(fee)})
                fee.write_text("export function computeFee(n: number): number {\n  return n + 2;\n}\n", encoding="utf-8")
                ct.snapshot_before_edit(
                    {"session_id": sid, "turn_id": "t1", "tool_name": "terminal"},
                    {"command": "python3 -c 'mutate'"},
                )
                py_mod.write_text("def calc(x: int, y: int) -> int:\n    return x + y\n", encoding="utf-8")
                verdict = ct.round_end_trigger(sid, (str(fee),))
            self.assertTrue(verdict.fire)
            self.assertEqual(verdict.reason, "opaque_edit")

    def test_multiline_signatures_and_type_members_fail_open(self) -> None:
        """H2: multi-line signatures, TS interfaces/enums/default/star, Go generics/grouped, Rust pub fields/variants/use."""
        cases = [
            (
                "a.ts",
                "export function f(\n  a: number,\n): string {\n  return String(a);\n}\n",
                "export function f(\n  a: string,\n): string {\n  return a;\n}\n",
                True,
            ),
            (
                "a.ts",
                "export interface Config {\n  timeout: number;\n}\n",
                "export interface Config {\n  timeoutMs: number;\n}\n",
                True,
            ),
            (
                "a.ts",
                "export enum Mode {\n  Fast,\n}\n",
                "export enum Mode {\n  Fast,\n  Slow,\n}\n",
                True,
            ),
            (
                "a.ts",
                "export default function main() {\n  return 1;\n}\n",
                "export default function run() {\n  return 1;\n}\n",
                True,
            ),
            (
                "a.ts",
                "export * from './a';\n",
                "export * from './b';\n",
                True,
            ),
            (
                "a.go",
                "package p\n\nfunc Map[T any](\n\tx T,\n) T {\n\treturn x\n}\n",
                "package p\n\nfunc Map[T comparable](\n\tx T,\n) T {\n\treturn x\n}\n",
                True,
            ),
            (
                "a.go",
                "package p\n\nconst (\n\tMaxRetries = 3\n)\n",
                "package p\n\nconst (\n\tMaxAttempts = 3\n)\n",
                True,
            ),
            (
                "a.go",
                "package p\n\nfunc Foo(x int) int {\n\treturn x + 1\n}\n",
                "package p\n\nfunc Foo(x int) int {\n\treturn x + 2\n}\n",
                False,
            ),
            (
                "a.rs",
                "pub use crate::a::Foo;\n",
                "pub use crate::a::Bar;\n",
                True,
            ),
            (
                "a.rs",
                "pub struct S {\n    pub x: i32,\n}\n",
                "pub struct S {\n    pub y: i32,\n}\n",
                True,
            ),
            (
                "a.rs",
                "pub enum E {\n    A,\n}\n",
                "pub enum E {\n    A,\n    B,\n}\n",
                True,
            ),
            (
                "a.rs",
                'pub extern "C" fn abi(x: i32) -> i32 {\n    x\n}\n',
                'pub extern "C" fn abi(x: i64) -> i64 {\n    x\n}\n',
                True,
            ),
            (
                "a.rs",
                "pub(super) fn helper(x: i32) -> i32 {\n    x\n}\n",
                "pub(super) fn helper(x: i64) -> i64 {\n    x\n}\n",
                True,
            ),
            (
                "a.rs",
                "impl Foo {\n    pub fn compute(&self, x: i32) -> i32 {\n        x + 1\n    }\n}\n",
                "impl Foo {\n    pub fn compute(&self, x: i32) -> i32 {\n        x + 2\n    }\n}\n",
                False,
            ),
        ]
        for path, before, after, expected in cases:
            with self.subTest(path=path, expected=expected):
                self.assertEqual(lang_check.has_public_symbol_change(path, before, after), expected)

    def test_ts_relative_path_resolution_avoids_stem_collisions_and_supports_js_ext(self) -> None:
        """M1: `a/utils.ts` and `b/utils.ts` resolve by canonical path; `./utils.js` resolves `./utils.ts`."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            dir_a = root / "a"
            dir_b = root / "b"
            dir_a.mkdir()
            dir_b.mkdir()
            a_utils = dir_a / "utils.ts"
            b_utils = dir_b / "utils.ts"
            a_user = dir_a / "user.ts"
            b_user = dir_b / "user.ts"
            a_utils.write_text("export function computeFee(n: number) { return n; }\n", encoding="utf-8")
            b_utils.write_text("export function computeFee(n: number) { return n; }\n", encoding="utf-8")
            a_user.write_text("import { computeFee } from './utils.js';\n", encoding="utf-8")
            b_user.write_text("import { computeFee } from './utils';\n", encoding="utf-8")
            commented = dir_a / "commented.ts"
            commented.write_text("// import { computeFee } from './utils';\n", encoding="utf-8")

            sid = "s-ts-rel"
            with mock.patch.dict(os.environ, {"TERMINAL_CWD": str(root)}):
                ct.snapshot_before_edit({"session_id": sid, "turn_id": "t1", "tool_name": "patch"}, {"path": str(a_utils)})
                a_utils.write_text("export function calcFee(n: number) { return n; }\n", encoding="utf-8")
                note = lang_check.round_end_note(sid, [str(a_utils)], ct.turn_lang_snapshots(sid), "", ct.turn_root(sid))
            self.assertIn("a/user.ts:1", note)
            self.assertNotIn("b/user.ts", note)
            self.assertNotIn("a/commented.ts", note)

    def test_go_and_rust_precision_and_symlink_safety(self) -> None:
        """H2 + M1: symlink files outside root skipped; Rust ignores unrelated modules; Go finds multiple lines."""
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside:
            root = Path(tmp).resolve()
            out_file = Path(outside) / "leak.ts"
            out_file.write_text("import { computeFee } from './fee';\n", encoding="utf-8")

            # TS symlink escape must not be scanned
            src = root / "src"
            src.mkdir()
            fee = src / "fee.ts"
            fee.write_text("export function computeFee(n: number) { return n; }\n", encoding="utf-8")
            (src / "escape.ts").symlink_to(out_file)

            # Go multiple references in same file + two edited files in same pkg
            pkg = root / "billing"
            cmd = root / "cmd"
            pkg.mkdir()
            cmd.mkdir()
            calc = pkg / "calc.go"
            extra = pkg / "extra.go"
            main_go = cmd / "main.go"
            calc.write_text("package billing\n\nfunc ComputeFee(n int) int {\n\treturn n\n}\n", encoding="utf-8")
            extra.write_text("package billing\n\nfunc ComputeTax(n int) int {\n\treturn n\n}\n", encoding="utf-8")
            main_go.write_text(
                'package main\n\nimport "acme/billing"\n\nfunc main() {\n\t_ = billing.ComputeFee(1)\n\t_ = billing.ComputeFee(2)\n\t_ = billing.ComputeTax(3)\n}\n',
                encoding="utf-8",
            )

            # Rust: unrelated module import must NOT false-positive
            pricing = src / "pricing.rs"
            main_rs = src / "main.rs"
            other_rs = src / "other.rs"
            pricing.write_text("pub fn compute_fee(n: i64) -> i64 {\n    n\n}\n", encoding="utf-8")
            main_rs.write_text("use crate::pricing::compute_fee;\n", encoding="utf-8")
            other_rs.write_text("use crate::unrelated_mod::compute_fee;\n", encoding="utf-8")

            sid = "s-multi-prec"
            with mock.patch.dict(os.environ, {"TERMINAL_CWD": str(root)}):
                for target in (fee, calc, extra, pricing):
                    ct.snapshot_before_edit({"session_id": sid, "turn_id": "t1", "tool_name": "patch"}, {"path": str(target)})
                fee.write_text("export function calculateFee(n: number) { return n; }\n", encoding="utf-8")
                calc.write_text("package billing\n\nfunc CalculateFee(n int) int {\n\treturn n\n}\n", encoding="utf-8")
                extra.write_text("package billing\n\nfunc CalculateTax(n int) int {\n\treturn n\n}\n", encoding="utf-8")
                pricing.write_text("pub fn calculate_fee(n: i64) -> i64 {\n    n\n}\n", encoding="utf-8")
                note = lang_check.round_end_note(
                    sid, [str(fee), str(calc), str(extra), str(pricing)], ct.turn_lang_snapshots(sid), "", ct.turn_root(sid)
                )
            self.assertNotIn("escape.ts", note)
            self.assertIn("cmd/main.go:6", note)
            self.assertIn("cmd/main.go:7", note)
            self.assertIn("cmd/main.go:8", note)
            self.assertIn("src/main.rs:1", note)
            self.assertNotIn("src/other.rs", note)


class ReadOnlyShellFastPathTests(unittest.TestCase):
    def setUp(self) -> None:
        ct.reset()
        self.addCleanup(ct.reset)

    def test_readonly_commands_skip_workspace_walk(self) -> None:
        for cmd in (
            "pytest tests/test_fee.py -q",
            "PYTHONPATH=tests python3 -m unittest tests/test_cli.py",
            "git status --short",
            "git diff HEAD~1",
            "git branch --show-current",
            "ruff check src/",
            "rg compute_fee src/",
            "ls -la src/",
        ):
            with self.subTest(cmd=cmd), mock.patch.object(verify_hooks, "shell_round_end_note") as mocked:
                res = verify_hooks.annotate_shell_round_end(
                    tool_name="terminal",
                    args={"command": cmd},
                    result='{"output": "ok", "exit_code": 0}',
                    session_id="s-ro",
                    turn_id="t1",
                )
                self.assertIsNone(res)
                mocked.assert_not_called()

    def test_mutating_or_compound_commands_still_invoke_shell_round_end(self) -> None:
        """H1: every mutating flag/subcommand fails open to the full shell round-end check."""
        for cmd in (
            "sed -i 's/a/b/' src/app.py",
            "echo x > src/app.py",
            "pytest && sed -i 's/a/b/' src/app.py",
            "ruff check --fix src/",
            "ruff check --fix-only src/",
            "ruff check --unsafe-fixes src/",
            "ruff check --add-noqa src/",
            "ruff format src/",
            "git diff --output=src/app.py",
            "git diff --output src/app.py",
            "git branch new-branch",
            "git branch -M main",
            "git branch --delete old",
            "git branch -f main HEAD",
            "rg --pre ./mutate.sh foo src/",
            "rg --pre=./mutate.sh foo src/",
            "pytest --snapshot-update",
            "pytest --basetemp /tmp/bt",
            "python3 -c 'open(\"a.py\",\"w\").write(\"x=1\")'",
        ):
            with self.subTest(cmd=cmd), mock.patch.object(verify_hooks, "shell_round_end_note", return_value="") as mocked:
                verify_hooks.annotate_shell_round_end(
                    tool_name="terminal",
                    args={"command": cmd},
                    result='{"output": "ok", "exit_code": 0}',
                    session_id="s-rw",
                    turn_id="t1",
                )
                mocked.assert_called_once()

    def test_batched_mutating_then_readonly_terminal_still_runs_round_end(self) -> None:
        """B3: `[terminal('sed -i ...'), terminal('pytest -q')]` must keep `tc1` as `last_writer`."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
            pkg = root / "demo"
            pkg.mkdir()
            (pkg / "__init__.py").write_text("", encoding="utf-8")
            (pkg / "a.py").write_text("def foo():\n    return 1\n\n__all__ = ['foo']\n", encoding="utf-8")
            sid = "s-batch-b3"
            with mock.patch.dict(os.environ, {"TERMINAL_CWD": str(root)}):
                ct.snapshot_before_edit(
                    {"session_id": sid, "turn_id": "t1", "tool_name": "terminal"},
                    {"command": "sed -i 's/def foo/def bar/' demo/a.py"},
                )
                ct.note_tool_batch(
                    sid,
                    [
                        {"id": "tc1", "function": {"name": "terminal", "arguments": json.dumps({"command": "sed -i 's/def foo/def bar/' demo/a.py"})}},
                        {"id": "tc2", "function": {"name": "terminal", "arguments": json.dumps({"command": "pytest -q"})}},
                    ],
                )
                (pkg / "a.py").write_text("def bar():\n    return 1\n\n__all__ = ['foo']\n", encoding="utf-8")
                res1 = verify_hooks.annotate_shell_round_end(
                    tool_name="terminal",
                    args={"command": "sed -i 's/def foo/def bar/' demo/a.py"},
                    result='{"output": "", "exit_code": 0}',
                    session_id=sid,
                    turn_id="t1",
                    tool_call_id="tc1",
                )
                self.assertIsNotNone(res1)
                self.assertIn("omh_round_end", res1)
                self.assertIn("foo", res1)
                res2 = verify_hooks.annotate_shell_round_end(
                    tool_name="terminal",
                    args={"command": "pytest -q"},
                    result='{"output": "ok", "exit_code": 0}',
                    session_id=sid,
                    turn_id="t1",
                    tool_call_id="tc2",
                )
                self.assertIsNone(res2)

    def test_batched_payload_without_arguments_still_runs_deferred_check(self) -> None:
        """N1: even if `post_api_request` omits `arguments` (or uses `input`), deferred shell check is never dropped."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
            pkg = root / "demo"
            pkg.mkdir()
            (pkg / "__init__.py").write_text("", encoding="utf-8")
            (pkg / "a.py").write_text("def foo():\n    return 1\n\n__all__ = ['foo']\n", encoding="utf-8")
            sid = "s-batch-n1"
            with mock.patch.dict(os.environ, {"TERMINAL_CWD": str(root)}):
                ct.snapshot_before_edit(
                    {"session_id": sid, "turn_id": "t1", "tool_name": "terminal"},
                    {"command": "sed -i 's/def foo/def bar/' demo/a.py"},
                )
                # Omitted arguments: `note_tool_batch` cannot tell tc2 is read-only so tc1 defers to tc2.
                ct.note_tool_batch(sid, [{"id": "tc1", "name": "terminal"}, {"id": "tc2", "name": "terminal"}])
                (pkg / "a.py").write_text("def bar():\n    return 1\n\n__all__ = ['foo']\n", encoding="utf-8")
                res1 = verify_hooks.annotate_shell_round_end(
                    tool_name="terminal",
                    args={"command": "sed -i 's/def foo/def bar/' demo/a.py"},
                    result='{"output": "", "exit_code": 0}',
                    session_id=sid,
                    turn_id="t1",
                    tool_call_id="tc1",
                )
                self.assertIsNone(res1)
                self.assertTrue(ct.has_deferred_shell_call(sid))
                # tc2 runs `pytest -q`, but because tc1 deferred to it, it MUST NOT skip!
                res2 = verify_hooks.annotate_shell_round_end(
                    tool_name="terminal",
                    args={"command": "pytest -q"},
                    result='{"output": "ok", "exit_code": 0}',
                    session_id=sid,
                    turn_id="t1",
                    tool_call_id="tc2",
                )
                self.assertIsNotNone(res2)
                self.assertIn("omh_round_end", res2)
                self.assertIn("foo", res2)


class MemoryStandingDigestTests(unittest.TestCase):
    def test_unchanged_system_blocks_omitted_on_subsequent_turns_and_reemitted_after_edit_or_compaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            omh_home = root / ".omh"
            hermes_home = root / ".hermes"
            omh_home.mkdir()
            hermes_home.mkdir()
            write_memory_block(omh_home, approve_memory_block(build_memory_block("facts", "standing fact alpha")))

            provider = OmhMemoryProvider(omh_home=omh_home)
            provider.initialize("sess-1", hermes_home=str(hermes_home), platform="cli", cwd=str(root))

            provider.on_turn_start(1, "hello")
            pack1 = provider.prefetch("hello")
            self.assertIn("standing fact alpha", pack1)

            provider.on_turn_start(2, "second turn")
            pack2 = provider.prefetch("second turn")
            self.assertNotIn("standing fact alpha", pack2)
            self.assertLess(len(pack2), len(pack1))

            write_memory_block(omh_home, approve_memory_block(build_memory_block("facts", "standing fact beta")))
            provider.on_turn_start(3, "third turn")
            pack3 = provider.prefetch("third turn")
            self.assertIn("standing fact beta", pack3)

            provider.on_pre_compress([{"role": "user", "content": "hi"}])
            provider.on_turn_start(4, "after compact")
            pack4 = provider.prefetch("after compact")
            self.assertIn("standing fact beta", pack4)

    def test_new_session_rotation_in_prefetch_rerenders_omitted_standing_blocks(self) -> None:
        """B2: `/new` session rotation after `on_turn_start` omitted blocks must re-render them for the new session."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            omh_home = root / ".omh"
            hermes_home = root / ".hermes"
            omh_home.mkdir()
            hermes_home.mkdir()
            write_memory_block(omh_home, approve_memory_block(build_memory_block("facts", "standing fact rotation")))

            provider = OmhMemoryProvider(omh_home=omh_home)
            provider.initialize("sess-old", hermes_home=str(hermes_home), platform="cli", cwd=str(root))

            provider.on_turn_start(1, "turn 1")
            pack1 = provider.prefetch("turn 1", session_id="sess-old")
            self.assertIn("standing fact rotation", pack1)

            # `on_turn_start` runs before Hermes reports `/new` -> omits unchanged block.
            provider.on_turn_start(2, "fresh question")
            # `prefetch` arrives with the new session_id -> MUST re-render full blocks!
            pack_new = provider.prefetch("fresh question", session_id="sess-new")
            self.assertIn("standing fact rotation", pack_new)

    def test_large_reference_index_deduplicates_using_pack_index_cap(self) -> None:
        """H3: reference indexes larger than `REFERENCE_INDEX_PACK_MAX_CHARS` (600) must still deduplicate on Turn 2+."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            omh_home = root / ".omh"
            hermes_home = root / ".hermes"
            omh_home.mkdir()
            hermes_home.mkdir()
            for i in range(15):
                blk = build_memory_block(
                    f"ref-topic-{i:02d}",
                    f"Reference detail for topic {i} " * 4,
                    tier=REFERENCE_TIER,
                    description=f"Detailed reference manual entry number {i:02d} covering subsystem {i}",
                )
                write_memory_block(omh_home, approve_memory_block(blk))

            provider = OmhMemoryProvider(omh_home=omh_home)
            provider.initialize("sess-ref", hermes_home=str(hermes_home), platform="cli", cwd=str(root))

            provider.on_turn_start(1, "first")
            pack1 = provider.prefetch("first")
            self.assertIn("ref-topic-00", pack1)

            provider.on_turn_start(2, "second")
            pack2 = provider.prefetch("second")
            self.assertNotIn("ref-topic-00", pack2)


class ToolBurstsStatCacheTests(unittest.TestCase):
    def test_benchmark_distinguishes_expired_and_active_streaks(self) -> None:
        from tools.benchmarks.harness_perf import bench_tool_bursts

        expired = bench_tool_bursts()
        active = bench_tool_bursts(active=True)
        self.assertEqual((expired["calls"], active["calls"]), (40, 40))
        self.assertEqual((expired["streaks"], active["streaks"]), (1, 31))
        self.assertGreater(active["ledger_bytes"], expired["ledger_bytes"])

    def test_stat_cache_tracks_external_edits_deletes_and_corrupt_reads(self) -> None:
        """M3: stat cache invalidates on overwrite, deletion, and corrupt JSON."""
        with tempfile.TemporaryDirectory() as tmp:
            tool_bursts.record_tool_call(
                "read_file",
                omh_home=tmp,
                now=1000.0,
                tool_call_id="c1",
                args_digest="a" * 32,
                session_id="sess-cache",
            )
            tool_bursts.record_tool_call_close(
                "c1",
                omh_home=tmp,
                now=1001.0,
                session_id="sess-cache",
                tool_name="read_file",
                args_digest="a" * 32,
                result_digest="r" * 16,
            )
            path = tool_bursts.tool_bursts_path(tmp)
            rkey = tool_bursts._HISTORY_RESULT_KEY
            row = tool_bursts._read_one_repeat_streak(path, "sess-cache")
            self.assertIsNotNone(row)
            self.assertEqual(row["history"][0]["result_digest"], "r" * 16)

            data = json.loads(path.read_text(encoding="utf-8"))
            data["repeat_streaks"]["sess-cache"]["history"][0][rkey] = "z" * 16
            path.write_text(json.dumps(data) + "   ", encoding="utf-8")
            updated = tool_bursts._read_one_repeat_streak(path, "sess-cache")
            self.assertEqual(updated["history"][0]["result_digest"], "z" * 16)

            # Corrupt JSON evicts cache cleanly.
            path.write_text("{corrupt", encoding="utf-8")
            self.assertIsNone(tool_bursts._read_raw_cached(path))
            self.assertNotIn(str(path), tool_bursts._RAW_CACHE)

            # Deleting file evicts cache cleanly.
            path.unlink()
            self.assertIsNone(tool_bursts._read_raw_cached(path))
            self.assertNotIn(str(path), tool_bursts._RAW_CACHE)


class SessionHooksCountRunsTests(unittest.TestCase):
    def test_count_runs_ignores_broken_symlink_entries(self) -> None:
        """M4: one broken symlink loop in runs/ must not zero out valid runs."""
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp)
            valid = runs / "run-1"
            valid.mkdir()
            (valid / "run.json").write_text("{}", encoding="utf-8")
            loop_a = runs / "loop-a"
            loop_b = runs / "loop-b"
            loop_a.symlink_to(loop_b)
            loop_b.symlink_to(loop_a)
            self.assertEqual(session_hooks._count_runs(runs), 1)


class LiveBenchmarkMetricsTests(unittest.TestCase):
    def test_current_session_harness_metrics_handles_exclusive_inclusive_and_invalid_values(self) -> None:
        """M5 + L1: exclusive vs inclusive `input_tokens` accounting, negative guards, and clean `sys.path`."""
        lmt_dir = str(ROOT / "benchmarks" / "live-model-tools" / "v1")
        with mock.patch.object(sys, "path", [lmt_dir, *sys.path]):
            from lib.omh_live import _current_session_harness_metrics

            # Exclusive (Anthropic/Bedrock): total = input + output + cache_read + cache_write
            exclusive = _current_session_harness_metrics({
                "input_tokens": 1000,
                "output_tokens": 500,
                "cache_read_tokens": 9000,
                "cache_write_tokens": 0,
                "total_tokens": 10500,
                "tool_calls": 6,
                "turns": 4,
            })
            self.assertEqual(exclusive["tokens"]["cache_read"], 9000)
            self.assertEqual(exclusive["cache_hit_rate"], 0.9)
            self.assertEqual(exclusive["tool_calls"], 6)
            self.assertEqual(exclusive["turns"], 4)

            # Inclusive (OpenAI/OpenRouter): total = input + output, cache_read <= input
            inclusive = _current_session_harness_metrics({
                "input_tokens": 10000,
                "output_tokens": 500,
                "cache_read_tokens": 8000,
                "cache_write_tokens": 0,
                "total_tokens": 10500,
            })
            self.assertEqual(inclusive["cache_hit_rate"], 0.8)

            # Negative ints rejected; ambiguous total yields None rather than distorted ratio.
            invalid = _current_session_harness_metrics({
                "input_tokens": -10,
                "output_tokens": 50,
                "cache_read_tokens": 100,
                "total_tokens": 140,
            })
            self.assertIsNone(invalid["tokens"]["input"])
            self.assertIsNone(invalid["cache_hit_rate"])

            ambiguous = _current_session_harness_metrics({
                "input_tokens": 10000,
                "output_tokens": 500,
                "cache_read_tokens": 5000,
                "total_tokens": None,
            })
            self.assertIsNone(ambiguous["cache_hit_rate"])


if __name__ == "__main__":
    unittest.main()
