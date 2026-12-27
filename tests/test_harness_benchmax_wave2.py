"""Regression and behavior tests for Wave 2 harness benchmaxing & coding-speed workstreams (#1-#5)."""

from __future__ import annotations

import importlib.util
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _local_package import load_local_package
from _module_patch import patch_modules

load_local_package()

from omh.plugin_bundle.omh import (  # noqa: E402
    awareness_delivery,
    consistency_trigger as ct,
    delegation_ledger,
    engagement_nudges,
    lang_check,
    output_compactor,
)
from omh.plugin_bundle.omh.hooks import (  # noqa: E402
    nudge_budget,
    result_transforms,
    session_attendance,
)

ROOT = Path(__file__).resolve().parents[1]


class FstatJsonCacheTests(unittest.TestCase):
    """Workstream #4: shared `os.fstat` JSON cache across hot-path ledgers (H1, H2, H3, M5)."""

    def test_awareness_delivery_cache_mutation_isolation_and_invalidation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ret = awareness_delivery.record_awareness_delivery(
                delivered=True,
                route_hint=True,
                context_chars=512,
                observed_at="2026-12-06T00:00:00Z",
                omh_home=tmp,
                session_id="s-cache-1",
                route_fingerprint="fp-a",
            )
            assert ret is not None
            # H2: mutating the dict returned by `record_awareness_delivery` must NOT poison cache.
            ret["delivery_count"] = 999_999
            ret["session_route_fingerprints"]["poison"] = "bad"
            first = awareness_delivery.read_awareness_delivery(tmp)
            self.assertEqual(first["delivery_count"], 1)
            self.assertNotIn("poison", first["session_route_fingerprints"])

            # Mutating dict returned by `read_awareness_delivery` must not poison cache either.
            first["session_route_fingerprints"]["poison2"] = "bad"
            second = awareness_delivery.read_awareness_delivery(tmp)
            self.assertNotIn("poison2", second["session_route_fingerprints"])

            # External overwrite invalidates immediately.
            path = awareness_delivery.awareness_delivery_path(tmp)
            raw = json.loads(path.read_text(encoding="utf-8"))
            raw["delivery_count"] = 99
            path.write_text(json.dumps(raw) + "   ", encoding="utf-8")
            self.assertEqual(awareness_delivery.read_awareness_delivery(tmp)["delivery_count"], 99)

            # Corrupt file reports unreadable and evicts cache.
            path.write_text("{broken", encoding="utf-8")
            self.assertTrue(awareness_delivery.read_awareness_delivery(tmp)["unreadable"])
            path.unlink()
            self.assertEqual(awareness_delivery.read_awareness_delivery(tmp)["delivery_count"], 0)

    def test_fstat_cache_rejects_fifo_and_enforces_utf8_byte_limit(self) -> None:
        """H1 + H3: named pipes never hang `read()`, and `max_bytes` enforces UTF-8 bytes, not code points."""
        cache = awareness_delivery.FstatJsonCache(max_entries=4)
        with tempfile.TemporaryDirectory() as tmp:
            if hasattr(os, "mkfifo"):
                fifo = Path(tmp) / "pipe.json"
                os.mkfifo(fifo)
                self.assertEqual(cache.read(fifo, no_symlink=False), ("unreadable", None))
                self.assertEqual(cache.read(fifo, no_symlink=True), ("unreadable", None))

            # 3-byte UTF-8 chars: 30 chars = 90+ bytes > max_bytes=60
            utf8_file = Path(tmp) / "ko.json"
            utf8_file.write_text(json.dumps({"k": "가" * 30}, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(cache.read(utf8_file, max_bytes=60), ("unreadable", None))
            self.assertEqual(cache.read(utf8_file, max_bytes=512)[0], "ok")

    def test_delegation_ledger_cache_rejects_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside:
            home = Path(tmp)
            delegation_ledger.observe_subagent_start(
                {
                    "parent_session_id": "s-del",
                    "child_session_id": "child-1",
                    "child_subagent_id": "sub-1",
                    "omh_home": tmp,
                },
                now=1000.0,
            )
            rec = delegation_ledger.read_ledger(home, "s-del")
            self.assertIsNotNone(rec)
            self.assertEqual(rec["session_id"], "s-del")

            lpath = delegation_ledger.ledger_path(home, "s-del")
            ext = Path(outside) / "fake.json"
            ext.write_text(lpath.read_text(encoding="utf-8"), encoding="utf-8")
            lpath.unlink()
            lpath.symlink_to(ext)
            self.assertIsNone(delegation_ledger.read_ledger(home, "s-del"))


class OutputCompactorTests(unittest.TestCase):
    """Workstream #3: smart deterministic compaction for oversized tool outputs (B2, B3, H4, H5, M1, M2)."""

    def setUp(self) -> None:
        nudge_budget.reset_nudge_budget()
        session_attendance.reset_session_attendance()
        engagement_nudges.reset_engagement_declines()
        self.addCleanup(nudge_budget.reset_nudge_budget)
        self.addCleanup(session_attendance.reset_session_attendance)
        self.addCleanup(engagement_nudges.reset_engagement_declines)

    def test_small_outputs_and_non_object_json_pass_through_untouched(self) -> None:
        """B2: normal outputs and valid non-dict JSON (e.g. JSON arrays) must never be corrupted."""
        payload = json.dumps({"output": "4 passed in 0.12s\n", "exit_code": 0})
        self.assertIsNone(
            output_compactor.compact_large_tool_output(tool_name="terminal", result=payload, session_id="s1")
        )
        big_array = json.dumps([{"file": f"src/m_{i}.py", "line": i, "text": "x" * 80} for i in range(250)])
        self.assertGreater(len(big_array), output_compactor.COMPACT_MIN_CHARS)
        self.assertIsNone(
            output_compactor.compact_large_tool_output(tool_name="search_files", result=big_array, session_id="s1")
        )

    def test_compiler_diagnostics_survive_a_warning_flood(self) -> None:
        for count in (40, 150):
            with self.subTest(warnings=count), tempfile.TemporaryDirectory() as tmp:
                lines = ["    Compiling example v1.0.0"]
                lines.extend(f"warning: unused variable in module {i} " + "x" * 50 for i in range(count))
                errors = ["error[E0425]: missing value", "  --> src/main.rs:20:4",
                          "error[E0308]: wrong type", "  --> src/lib.rs:8:12"]
                lines.extend(errors)
                lines.extend("diagnostic details " + "x" * 100 for _ in range(120))
                lines.append("error: could not compile example")
                raw = json.dumps({"output": "\n".join(lines), "exit_code": 1})
                result = output_compactor.compact_large_tool_output(
                    tool_name="terminal", result=raw, omh_home=tmp, session_id="build", tool_call_id="cargo",
                )
                self.assertIsNotNone(result)
                compact = json.loads(result)
                self.assertEqual(compact["exit_code"], 1)
                for line in errors:
                    self.assertIn(line, compact["output"])
                self.assertIn("warning: unused variable in module 0 ", compact["output"])
                self.assertIn("error: could not compile example", compact["output"])
                self.assertLess(len(compact["output"]), output_compactor.MAX_COMPACT_CHARS)

    def test_oversized_pytest_with_warnings_preserves_real_failure_and_summary(self) -> None:
        """H4: warnings banners must not crowd out FAILURES or truncate the final summary."""
        lines = ["=== warnings summary ==="]
        lines += [f"pkg/warn_{i}.py:{i}: DeprecationWarning: noisy warning message " + ("w" * 60) for i in range(90)]
        lines += [f"tests/test_mod_{i:03d}.py::test_pass_{i} PASSED" for i in range(250)]
        lines += [
            "=================================== FAILURES ===================================",
            "______________________________ test_compute_quota ______________________________",
            "    def test_compute_quota():",
            ">       assert compute_quota(10) == 25",
            "E       AssertionError: REAL_FAILURE_TOKEN assert 20 == 25",
            "tests/test_quota.py:14: AssertionError",
        ]
        lines += [f"extra tail diagnostic line {i}: " + ("t" * 90) for i in range(18)]
        lines += [
            "FAILED tests/test_quota.py::test_compute_quota - AssertionError: REAL_FAILURE_TOKEN",
            "1 failed, 500 passed in 3.20s",
        ]
        raw = json.dumps({
            "output": "\n".join(lines),
            "exit_code": 1,
            "omh_round_end": "OMH export check: keep me",
        })
        with tempfile.TemporaryDirectory() as tmp:
            compacted_str = output_compactor.compact_large_tool_output(
                tool_name="terminal",
                result=raw,
                session_id="s-pytest",
                tool_call_id="tc-1",
                omh_home=tmp,
            )
            self.assertIsNotNone(compacted_str)
            parsed = json.loads(compacted_str)
            self.assertEqual(parsed["exit_code"], 1)
            self.assertEqual(parsed["omh_round_end"], "OMH export check: keep me")
            self.assertIn("REAL_FAILURE_TOKEN", parsed["output"])
            self.assertIn("1 failed, 500 passed in 3.20s", parsed["output"])
            spill_files = list((Path(tmp) / "runtime" / "tool_outputs").glob("out-*.log"))
            self.assertEqual(len(spill_files), 1)
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(spill_files[0].stat().st_mode), 0o600)

    def test_plain_text_delegation_nudge_survives_compaction(self) -> None:
        """B3: `[OMH delegation]` appended to plain-text `search_files` must not be erased by compactor."""
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            os.environ, {session_attendance.SINGLE_QUERY_SESSION_ENV: ""}
        ):
            sid = "s-b3-preserve"
            session_attendance.note_session_platform(sid, "cli")
            for i in range(4):
                result_transforms.transform_tool_result(
                    tool_name="search_files",
                    args={"pattern": f"p{i}"},
                    result="src/a.py:1: hit\n",
                    session_id=sid,
                    tool_call_id=f"c-{i}",
                    turn_id="t1",
                    omh_home=tmp,
                    hermes_home=tmp,
                )
            big_grep = "\n".join(
                f"src/pkg_{f}/mod.py:{ln}: match foo bar baz " + ("x" * 50)
                for f in range(30)
                for ln in range(1, 11)
            )
            res5 = result_transforms.transform_tool_result(
                tool_name="search_files",
                args={"pattern": "p4"},
                result=big_grep,
                session_id=sid,
                tool_call_id="c-4",
                turn_id="t1",
                omh_home=tmp,
                hermes_home=tmp,
            )
            self.assertIsNotNone(res5)
            self.assertIn("[OMH delegation]", res5)
            self.assertIn("OMH search compacted", res5)

    def test_a_script_gets_the_whole_output_of_its_calls(self) -> None:
        import types

        tracking = types.ModuleType("tools.builtin.files.tracking")
        host = {name: types.ModuleType(name) for name in ("tools", "tools.builtin", "tools.builtin.files")}
        call = {"tool_name": "terminal", "session_id": "s-script", "result": json.dumps({"output": "\n".join(map(str, range(1, 1001))), "exit_code": 0})}
        with tempfile.TemporaryDirectory() as tmp, patch_modules({**host, "tools.builtin.files.tracking": tracking}):
            for in_a_script in (True, False):
                tracking.is_programmatic_read = lambda: in_a_script
                read = json.loads(result_transforms.transform_tool_result(**call, omh_home=tmp, hermes_home=tmp) or call["result"])
                self.assertEqual(sum(int(line) for line in read["output"].split() if line.isdigit()) == 500500, in_a_script)

    def test_osc_stripping_preserves_visible_output_and_spill(self) -> None:
        link = "\x1b]8;;https://example.org\x1b\\docs\x1b]8;;\x1b\\"
        padding = "log entry\n" * 300
        for raw, expected in (
            (f"see {link} here\nnext\n{link}", "see docs here\nnext\ndocs"),
            ("\x1b]0;unfinished\nkeep\nlater\x07", "\x1b]0;unfinished\nkeep\nlater\x07"),
            ("\x1b]0;unfinished\r\nkeep\x07", "\x1b]0;unfinished\nkeep\x07"),
            ("\x1b]0;unfinished\rupdated\x07", "updated\x07"),
            ("a\x1b]0;one\x1b\\b\x1b]0;two\x07c", "abc"),
            ("\x1b]0;unfinished\x1b]0;title\x07keep", "\x1b]0;unfinishedkeep"),
            ("\x1b]0;unfinished\nkeep", "\x1b]0;unfinished\nkeep"),
            ("a\x1b]0;title\x07b", "ab"),
            ("a\x1b]0;title\x1b\\b", "ab"),
        ):
            with self.subTest(raw=raw), tempfile.TemporaryDirectory() as tmp:
                result = output_compactor.compact_text(f"{raw}\n{padding}", tool_name="terminal", omh_home=tmp)
                self.assertIsNotNone(result)
                (spill,) = (Path(tmp) / "runtime" / "tool_outputs").glob("out-*.log")
                self.assertEqual(spill.read_bytes(), f"{expected}\n{padding}".encode())
                self.assertTrue(result.startswith(f"{expected}\n"))

    def test_short_local_osc_link_keeps_its_label_without_a_spill(self) -> None:
        url = "https://example.org/" + "x" * 300
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"OMH_LOCAL_PROFILE": "1"}):
            result = result_transforms.transform_tool_result(
                tool_name="terminal",
                result=f"see \x1b]8;;{url}\x1b\\docs\x1b]8;;\x1b\\ here\nnext",
                omh_home=tmp,
                hermes_home=tmp,
            )
            self.assertEqual(result, "see docs here\nnext")
            self.assertFalse((Path(tmp) / "runtime" / "tool_outputs").exists())

    def test_multibyte_spill_stays_valid_utf8_and_distinct_without_call_id(self) -> None:
        """H5: >512KB multi-byte output truncates on UTF-8 char boundary and avoids filename collisions."""
        with tempfile.TemporaryDirectory() as tmp:
            text_a = "가" * 200_000
            text_b = "나" * 200_000
            out_a = output_compactor.compact_text(text_a, tool_name="terminal", omh_home=tmp, session_id="s1", tool_call_id="")
            out_b = output_compactor.compact_text(text_b, tool_name="terminal", omh_home=tmp, session_id="s1", tool_call_id="")
            self.assertIsNotNone(out_a)
            self.assertIsNotNone(out_b)
            self.assertIn("First 512KB saved to", out_a)
            spills = sorted((Path(tmp) / "runtime" / "tool_outputs").glob("out-*.log"))
            self.assertEqual(len(spills), 2)
            for spill in spills:
                decoded = spill.read_bytes().decode("utf-8")
                self.assertGreater(len(decoded), 100_000)

    def test_json_newline_threshold_and_non_overlapping_generic_compaction(self) -> None:
        """M1 + M2: 300 short lines in JSON compact via `\\n` prefilter; 50 long lines never report kept > total."""
        short_300 = json.dumps({"output": "\n".join(f"line {i}" for i in range(300)), "exit_code": 0})
        self.assertLess(len(short_300), output_compactor.COMPACT_MIN_CHARS)
        with tempfile.TemporaryDirectory() as tmp:
            res = output_compactor.compact_large_tool_output(
                tool_name="terminal", result=short_300, session_id="s-m1", omh_home=tmp
            )
            self.assertIsNotNone(res)

            long_50 = "\n".join(f"row {i}: " + ("z" * 300) for i in range(50))
            res_50 = output_compactor.compact_text(long_50, tool_name="terminal", omh_home=tmp, session_id="s-m2")
            self.assertIsNotNone(res_50)
            self.assertNotIn("0 lines elided", res_50)
            self.assertNotIn("90/50", res_50)

    def test_symlinked_spill_dir_fails_open_without_writing_outside(self) -> None:
        raw = "\n".join(f"log line {i}: " + ("x" * 60) for i in range(300))
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside:
            runtime_dir = Path(tmp) / "runtime"
            runtime_dir.mkdir()
            (runtime_dir / "tool_outputs").symlink_to(outside)
            out = output_compactor.compact_large_tool_output(
                tool_name="terminal", result=raw, session_id="s-sym", tool_call_id="tc-s", omh_home=tmp
            )
            self.assertIsNotNone(out)
            self.assertNotIn("saved to", out)
            self.assertEqual(list(Path(outside).iterdir()), [])


class LangCallerArityTests(unittest.TestCase):
    """Workstream #5: TS/JS, Go, and Rust caller-arity checking (B1, H6, H7, M3, L2)."""

    def setUp(self) -> None:
        ct.reset()
        self.addCleanup(ct.reset)

    def test_string_arguments_are_counted_accurately_across_ts_go_rust(self) -> None:
        """B1: already-fixed calls passing string arguments must NEVER be falsely flagged."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src = root / "src"
            src.mkdir()
            fee = src / "fee.ts"
            app = src / "app.ts"
            fee.write_text("export function computeFee(cents: number): number {\n  return cents;\n}\n", encoding="utf-8")
            app.write_text(
                "import { computeFee } from './fee';\n"
                'export const fixed = computeFee(10, "USD");\n'
                'export const broken = computeFee("only,one");\n',
                encoding="utf-8",
            )
            pkg = root / "billing"
            cmd = root / "cmd"
            pkg.mkdir()
            cmd.mkdir()
            calc = pkg / "calc.go"
            main_go = cmd / "main.go"
            calc.write_text("package billing\n\nfunc ComputeFee(n int) int {\n\treturn n\n}\n", encoding="utf-8")
            main_go.write_text(
                'package main\n\nimport bill "acme/billing"\n\n'
                'func main() {\n\t_ = bill.ComputeFee(10, "USD")\n\t_ = bill.ComputeFee(10)\n}\n',
                encoding="utf-8",
            )
            pricing = src / "pricing.rs"
            main_rs = src / "main.rs"
            pricing.write_text("pub fn compute_fee(n: i64) -> i64 {\n    n\n}\n", encoding="utf-8")
            main_rs.write_text(
                "use crate::pricing::compute_fee;\n"
                'fn main() {\n    compute_fee(10, "USD");\n    compute_fee(10);\n}\n',
                encoding="utf-8",
            )
            sid = "s-b1-strings"
            with mock.patch.dict(os.environ, {"TERMINAL_CWD": str(root)}):
                for target in (fee, calc, pricing):
                    ct.snapshot_before_edit({"session_id": sid, "turn_id": "t1", "tool_name": "patch"}, {"path": str(target)})
                fee.write_text("export function computeFee(cents: number, currency: string): number {\n  return cents;\n}\n", encoding="utf-8")
                calc.write_text("package billing\n\nfunc ComputeFee(n int, currency string) int {\n\treturn n\n}\n", encoding="utf-8")
                pricing.write_text("pub fn compute_fee(n: i64, currency: &str) -> i64 {\n    n\n}\n", encoding="utf-8")
                note = lang_check.round_end_note(
                    sid, [str(fee), str(calc), str(pricing)], ct.turn_lang_snapshots(sid), "", ct.turn_root(sid)
                )
            # Fixed calls with string args must stay silent!
            self.assertNotIn("src/app.ts:2", note)
            self.assertNotIn("cmd/main.go:6", note)
            self.assertNotIn("src/main.rs:3", note)
            # Actually broken 1-arg calls (including string with comma + Go aliased import!) MUST be flagged!
            self.assertIn("src/app.ts:3", note)
            self.assertIn("cmd/main.go:7", note)
            self.assertIn("src/main.rs:4", note)

    def test_param_arity_parsing_handles_ts_callbacks_destructured_and_go_func_params(self) -> None:
        """H6 + M3: arrow-typed TS params, destructured defaults, and Go variadic func-typed params."""
        self.assertEqual(lang_check._parse_param_arity("x: number, cb: (a: number) => void", "ts"), (2, 2))
        self.assertEqual(lang_check._parse_param_arity("{ a, b }: Opts = {}", "ts"), (0, 1))
        self.assertEqual(lang_check._parse_param_arity("{ a = 1, b }: Opts", "ts"), (1, 1))
        self.assertEqual(lang_check._parse_param_arity("x: number, tax?: number", "ts"), (1, 2))
        self.assertEqual(lang_check._parse_param_arity("fn func(args ...string)", "go"), (1, 1))
        self.assertEqual(lang_check._parse_param_arity("n int, opts ...string", "go"), (1, None))

    def test_method_interface_raw_strings_chained_selectors_and_rust_use_edges_stay_silent(self) -> None:
        """H7: TS class/interface methods, Go interface/chained selectors, Rust raw strings & use-as edges."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src = root / "src"
            src.mkdir()
            fee = src / "fee.ts"
            svc = src / "svc.ts"
            fee.write_text("export function computeFee(cents: number): number {\n  return cents;\n}\n", encoding="utf-8")
            svc.write_text(
                "import { computeFee } from './fee';\n"
                "export interface Svc {\n  computeFee(a: number): number;\n}\n"
                "export class Mock {\n  computeFee(a: number) { return a; }\n}\n"
                "const fnExpr = function computeFee(a: number) { return a; };\n",
                encoding="utf-8",
            )
            pkg = root / "billing"
            cmd = root / "cmd"
            pkg.mkdir()
            cmd.mkdir()
            calc = pkg / "calc.go"
            iface = pkg / "iface.go"
            main_go = cmd / "main.go"
            calc.write_text("package billing\n\nfunc ComputeFee(n int) int {\n\treturn n\n}\n", encoding="utf-8")
            iface.write_text("package billing\n\ntype Calc interface {\n\tComputeFee(a int) int\n}\n", encoding="utf-8")
            main_go.write_text(
                'package main\n\nimport "acme/billing"\n\nfunc main() { _ = s.billing.ComputeFee(1) }\n',
                encoding="utf-8",
            )
            pricing = src / "pricing.rs"
            raw_rs = src / "raw.rs"
            other_rs = src / "other.rs"
            pricing.write_text("pub fn compute_fee(n: i64) -> i64 {\n    n\n}\n", encoding="utf-8")
            raw_rs.write_text(
                'use crate::pricing::compute_fee;\n'
                'fn doc() {\n    let _s = r#"Example: "compute_fee(1)""#;\n}\n',
                encoding="utf-8",
            )
            other_rs.write_text(
                "use crate::pricing::{other as compute_fee};\n"
                "fn main() { compute_fee(1); }\n",
                encoding="utf-8",
            )
            sid = "s-h7-edges"
            with mock.patch.dict(os.environ, {"TERMINAL_CWD": str(root)}):
                for target in (fee, calc, pricing):
                    ct.snapshot_before_edit({"session_id": sid, "turn_id": "t1", "tool_name": "patch"}, {"path": str(target)})
                fee.write_text("export function computeFee(cents: number, tax: number): number {\n  return cents + tax;\n}\n", encoding="utf-8")
                calc.write_text("package billing\n\nfunc ComputeFee(n, tax int) int {\n\treturn n + tax\n}\n", encoding="utf-8")
                pricing.write_text("pub fn compute_fee(n: i64, tax: i64) -> i64 {\n    n + tax\n}\n", encoding="utf-8")
                note = lang_check.round_end_note(
                    sid, [str(fee), str(calc), str(pricing)], ct.turn_lang_snapshots(sid), "", ct.turn_root(sid)
                )
            self.assertEqual(note, "")


class SingleQueryEngagementNudgeTests(unittest.TestCase):
    """Workstream #2: suppress wasted plan_todo / delegation nudges in single-query (`oneshot`) sessions (L4)."""

    def setUp(self) -> None:
        nudge_budget.reset_nudge_budget()
        session_attendance.reset_session_attendance()
        engagement_nudges.reset_engagement_declines()
        self.addCleanup(nudge_budget.reset_nudge_budget)
        self.addCleanup(session_attendance.reset_session_attendance)
        self.addCleanup(engagement_nudges.reset_engagement_declines)

    def test_oneshot_platform_and_env_suppress_nudges_while_cli_keeps_them(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            session_attendance.note_session_platform("s-oneshot", "oneshot")
            for i in range(5):
                self.assertIsNone(
                    engagement_nudges.annotate_engagement_nudge(
                        tool_name="patch",
                        result='{"success": true}',
                        args={"path": f"a{i}.py"},
                        session_id="s-oneshot",
                        tool_call_id=f"os-m-{i}",
                        turn_id="t1",
                        omh_home=tmp,
                        hermes_home=tmp,
                    )
                )
            for i in range(6):
                self.assertIsNone(
                    engagement_nudges.annotate_engagement_nudge(
                        tool_name="read_file",
                        result="hello",
                        args={"path": f"r{i}.py"},
                        session_id="s-oneshot",
                        tool_call_id=f"os-r-{i}",
                        turn_id="t1",
                        omh_home=tmp,
                        hermes_home=tmp,
                    )
                )
            self.assertEqual(engagement_nudges.engagement_nudge_declines().get("single_query_session"), 11)

            with mock.patch.dict(os.environ, {session_attendance.SINGLE_QUERY_SESSION_ENV: "1"}):
                for i in range(4):
                    self.assertIsNone(
                        engagement_nudges.annotate_engagement_nudge(
                            tool_name="patch",
                            result='{"success": true}',
                            args={"path": f"b{i}.py"},
                            session_id="s-env-sq",
                            tool_call_id=f"sq-m-{i}",
                            turn_id="t1",
                            omh_home=tmp,
                            hermes_home=tmp,
                        )
                    )

            # 2b. Gateway daemon ContextVar bound during `pre_llm_call` (`note_session_platform`),
            # then tool hook runs on a worker thread where the ContextVar is NOT bound.
            fake_ctx = type("FakeSessionCtx", (), {
                "get_session_env": staticmethod(lambda name, default="": "oneshot" if name == "HERMES_SESSION_SOURCE" else default)
            })()
            with patch_modules({"gateway.session_context": fake_ctx}), mock.patch.dict(
                os.environ, {session_attendance.SINGLE_QUERY_SESSION_ENV: "", session_attendance.SESSION_SOURCE_ENV: ""}
            ):
                session_attendance.note_session_platform("s-daemon-oneshot", "cli")
            # Outside the ContextVar (simulating ThreadPoolExecutor tool worker): latch MUST hold!
            with mock.patch.dict(
                os.environ, {session_attendance.SINGLE_QUERY_SESSION_ENV: "", session_attendance.SESSION_SOURCE_ENV: ""}
            ):
                for i in range(4):
                    self.assertIsNone(
                        engagement_nudges.annotate_engagement_nudge(
                            tool_name="patch",
                            result='{"success": true}',
                            args={"path": f"d{i}.py"},
                            session_id="s-daemon-oneshot",
                            tool_call_id=f"dm-m-{i}",
                            turn_id="t1",
                            omh_home=tmp,
                            hermes_home=tmp,
                        )
                    )

            session_attendance.note_session_platform("s-cli", "cli")
            with mock.patch.dict(
                os.environ, {session_attendance.SINGLE_QUERY_SESSION_ENV: "", session_attendance.SESSION_SOURCE_ENV: ""}
            ):
                results = [
                    engagement_nudges.annotate_engagement_nudge(
                        tool_name="patch",
                        result='{"success": true}',
                        args={"path": f"c{i}.py"},
                        session_id="s-cli",
                        tool_call_id=f"cli-m-{i}",
                        turn_id="t1",
                        omh_home=tmp,
                        hermes_home=tmp,
                    )
                    for i in range(engagement_nudges.PLAN_NUDGE_FILE_MUTATION_THRESHOLD)
                ]
            self.assertIsNotNone(results[-1])
            self.assertIn("[OMH plan todo]", results[-1])


class PrefixAuditAndStatsTests(unittest.TestCase):
    """Workstream #1: offline prefix-stability audit & A/B efficiency aggregation (M4, L4, L5)."""

    def setUp(self) -> None:
        session_attendance.reset_session_attendance()
        self.addCleanup(session_attendance.reset_session_attendance)

    def test_prefix_audit_reports_stable_steady_turns(self) -> None:
        tools_bench_dir = str(ROOT / "tools" / "benchmarks")
        with mock.patch.object(sys, "path", [tools_bench_dir, *sys.path]):
            import prefix_audit

            report = prefix_audit.audit_session(turns=5)
        self.assertEqual(report["turns"], 5)
        self.assertEqual(report["steady_repeated_memory_blocks_turns"], 0)
        self.assertEqual(report["steady_nonempty_pre_llm_turns"], 0)
        self.assertTrue(report["prefix_stable"])

    def test_live_model_tools_statistics_aggregates_efficiency_and_filters_nonfinite(self) -> None:
        lmt_lib = ROOT / "benchmarks" / "live-model-tools" / "v1" / "lib"
        with mock.patch.object(sys, "path", [str(lmt_lib), *sys.path]):
            import common

            spec = importlib.util.spec_from_file_location("lmt_statistics_mod", lmt_lib / "statistics.py")
            assert spec is not None and spec.loader is not None
            lmt_stats = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(lmt_stats)

            with tempfile.TemporaryDirectory() as tmp:
                base_p = Path(tmp) / "base.jsonl"
                opt_p = Path(tmp) / "opt.jsonl"

                def _row(cond: str, iid: str, wall: float, hit: float, turns: int, tools: int) -> dict[str, object]:
                    return {
                        "schema_version": common.SCHEMA,
                        "condition": cond,
                        "instance_id": iid,
                        "task_digest": f"td-{iid}",
                        "split": "development",
                        "model": None,
                        "grade": {"pass": True},
                        "observation": {"tools": tools, "tokens": 5000, "cost_usd": 0.01},
                        "wall_seconds": wall,
                        "harness_metrics": {
                            "tokens": {"input": 1000, "output": 500, "cache_read": int(hit * 10000), "cache_write": 0, "total": 10500},
                            "cache_hit_rate": hit,
                            "tool_calls": tools,
                            "turns": turns,
                        },
                    }

                base_rows = [_row("baseline", "D-1", 40.0, 0.70, 8, 16), _row("baseline", "D-2", 60.0, 0.80, 10, 20)]
                opt_rows = [_row("optimized", "D-1", 25.0, 0.90, 6, 12), _row("optimized", "D-2", 35.0, 0.92, 7, 14)]
                base_p.write_text("\n".join(json.dumps(r) for r in base_rows) + "\n", encoding="utf-8")
                opt_p.write_text("\n".join(json.dumps(r) for r in opt_rows) + "\n", encoding="utf-8")
                manifest = {"models": [], "claim_boundary": "test"}
                res = lmt_stats.analyze(base_p, opt_p, repetitions=20, seed=1, manifest=manifest)
            eff = res["models"]["offline/fake-model"]["efficiency"]
            self.assertEqual(eff["wall_seconds_median"]["baseline"], 50.0)
            self.assertEqual(eff["wall_seconds_median"]["optimized"], 30.0)
            self.assertAlmostEqual(eff["cache_hit_rate_mean"]["optimized"], 0.91, places=4)
            self.assertEqual(eff["turns_mean"]["optimized"], 6.5)
            self.assertEqual(eff["tool_calls_mean"]["optimized"], 13.0)
            self.assertEqual(lmt_stats._observed_median([float("nan"), 10.0, float("inf"), 30.0]), 20.0)


if __name__ == "__main__":
    unittest.main()
