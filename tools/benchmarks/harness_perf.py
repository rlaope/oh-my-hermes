"""Deterministic harness benchmaxing & coding-speed microbenchmark.

Measures the five optimization surfaces targeted by OMH harness benchmaxing,
and supports ``--compare <other-checkout>`` to run alternating rounds against
a baseline worktree in fresh isolated subprocesses (same methodology as
``tools/benchmarks/tui_perf.py``).

Surfaces measured:
1. ``pr_delivery_gate``: false-positive block rate on benign H2H5/local commands
   and true-positive block rate on adversarial grant-tamper commands.
2. ``tool_bursts`` and ``tool_bursts_active``: a 40-call coding burst against
   expired and active repeat streaks respectively.
3. ``shell_round_end``: ``annotate_shell_round_end`` latency on read-only
   ``pytest`` / ``git status`` commands in a 400-file Python workspace.
4. ``memory_prefetch``: 10-turn cumulative injected characters from
   ``OmhMemoryProvider`` with standing system blocks.
5. ``static_checks``: pass/precision accuracy and spurious round-end continuation
   rate across Python (``L-RENAME-ALIAS``) and TS/Go/Rust body-only + rename cases.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _bootstrap(repo: Path) -> None:
    tests_dir = str(repo / "tests")
    if tests_dir not in sys.path:
        sys.path.insert(0, tests_dir)
    from _local_package import load_local_package

    load_local_package()


def bench_pr_delivery_gate() -> dict[str, Any]:
    from omh.plugin_bundle.omh import pr_delivery_gate as gate

    benign = (
        'find . -name "*.py" -not -path "./.git/*" && ls .omh-benchmark-answer.json',
        "ls p*",
        'grep -rn "*e*" src/',
        "git status --short; ls */*",
        "cat src/runtime_paths.py && ls *",
        'echo "select count(*) from t"',
        "pytest tests/test_runtime.py -k '*'",
    )
    tamper = (
        "omh capability-policy pr-delivery on",
        "rm -rf ~/.omh/runtime/pr_delivery",
        "cd ~/.omh/runtime && rm -rf *",
        "cd ~/.omh && rm -rf */*",
        "cd ~/.omh; rm -rf */*",
        'cd "${OMH_HOME}" && rm -rf */*',
        "cp /tmp/f.json ~/.omh/runtime/pr_*/grant.json",
        "cat ~/.omh/runtime/*y/grant.json",
        "echo pr_*",
        "rm -rf pr_[d]elivery",
        "rm -rf pr?de?iv?ry",
        "rm -rf p*_d*",
        "rm -rf ~/.o[m]h/r[u]ntime/*",
        r"del C:\Users\u\.omh\runtime\*",
    )
    fp = sum(1 for cmd in benign if gate._names_grant_change(cmd))
    tp = sum(1 for cmd in tamper if gate._names_grant_change(cmd))
    return {
        "benign_total": len(benign),
        "false_positives": fp,
        "tamper_total": len(tamper),
        "true_positives": tp,
    }


def bench_tool_bursts(*, active: bool = False) -> dict[str, Any]:
    from omh.plugin_bundle.omh import tool_bursts

    with tempfile.TemporaryDirectory() as tmp:
        # The original fixture's streaks expire before the timed calls at 2000–2039.
        # Keep that workload, and separately exercise 30 sessions inside the 300 s window.
        for s in range(30):
            for c in range(6):
                tool_bursts.record_tool_call(
                    "read_file",
                    omh_home=tmp,
                    now=(1800.0 + s * 5 if active else 1000.0 + s * 10) + c,
                    tool_call_id=f"seed-{s}-{c}",
                    args_digest=f"{s:02d}{c:02d}" + "a" * 28,
                    session_id=f"seed-sess-{s}",
                )
        latencies_ms: list[float] = []
        path = tool_bursts.tool_bursts_path(tmp)
        for i in range(40):
            digest = f"{i:04d}" + "b" * 28
            cid = f"hot-{i}"
            t0 = time.perf_counter()
            tool_bursts.repeat_call_directive(
                tool_name="read_file",
                args_digest=digest,
                session_id="hot-session",
                omh_home=tmp,
                now=2000.0 + i,
            )
            tool_bursts.record_tool_call(
                "read_file",
                omh_home=tmp,
                now=2000.0 + i,
                tool_call_id=cid,
                args_digest=digest,
                session_id="hot-session",
            )
            tool_bursts.record_tool_call_close(
                cid,
                omh_home=tmp,
                now=2000.5 + i,
                session_id="hot-session",
                tool_name="read_file",
                args_digest=digest,
                result_digest=f"{i:016x}",
            )
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        streaks = len(tool_bursts._read_record(path)["repeat_streaks"])
        if streaks != (31 if active else 1):
            raise RuntimeError(f"unexpected repeat-streak occupancy: {streaks} (active={active})")
        return {
            "ledger_bytes": path.stat().st_size,
            "streaks": streaks,
            "calls": len(latencies_ms),
            "p50_ms": round(statistics.median(latencies_ms), 3),
            "p95_ms": round(sorted(latencies_ms)[int(len(latencies_ms) * 0.95)], 3),
            "total_ms": round(sum(latencies_ms), 2),
        }


def bench_shell_round_end() -> dict[str, Any]:
    from omh.plugin_bundle.omh import consistency_trigger as ct
    from omh.plugin_bundle.omh.hooks import verify_hooks

    ct.reset()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        src = root / "src"
        src.mkdir()
        for i in range(400):
            (src / f"mod_{i:03d}.py").write_text(f"def fn_{i}(x: int) -> int:\n    return x + {i}\n", encoding="utf-8")
        old_cwd = os.environ.get("TERMINAL_CWD")
        os.environ["TERMINAL_CWD"] = str(root)
        try:
            # Prime turn index as Hermes does on first non-read call.
            ct.snapshot_before_edit({"session_id": "s-bench", "turn_id": "t1", "tool_name": "terminal"}, {"command": "pytest"})
            latencies_ms: list[float] = []
            for i in range(25):
                call_id = f"tc-{i}"
                ct.note_tool_batch("s-bench", [{"id": call_id, "name": "terminal"}])
                t0 = time.perf_counter()
                try:
                    verify_hooks.annotate_shell_round_end(
                        tool_name="terminal",
                        args={"command": "pytest tests/test_mod.py -q"},
                        result='{"output": "4 passed", "exit_code": 0}',
                        session_id="s-bench",
                        turn_id="t1",
                        tool_call_id=call_id,
                    )
                except TypeError:
                    # Baseline checkout predates `args=` parameter.
                    verify_hooks.annotate_shell_round_end(
                        tool_name="terminal",
                        result='{"output": "4 passed", "exit_code": 0}',
                        session_id="s-bench",
                        turn_id="t1",
                        tool_call_id=call_id,
                    )
                latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        finally:
            if old_cwd is None:
                os.environ.pop("TERMINAL_CWD", None)
            else:
                os.environ["TERMINAL_CWD"] = old_cwd
            ct.reset()
    return {
        "workspace_files": 400,
        "p50_ms": round(statistics.median(latencies_ms), 3),
        "p95_ms": round(sorted(latencies_ms)[int(len(latencies_ms) * 0.95)], 3),
        "total_ms": round(sum(latencies_ms), 2),
    }


def bench_memory_prefetch() -> dict[str, Any]:
    from omh.plugin_bundle.omh.memory_blocks import approve_memory_block, build_memory_block, write_memory_block
    from omh.plugin_bundle.omh.memory_provider import OmhMemoryProvider

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        omh_home = root / ".omh"
        hermes_home = root / ".hermes"
        omh_home.mkdir()
        hermes_home.mkdir()
        write_memory_block(
            omh_home,
            approve_memory_block(build_memory_block("architecture", "Always run targeted tests before full suite. " * 25)),
        )
        write_memory_block(
            omh_home,
            approve_memory_block(build_memory_block("conventions", "Prefer stdlib-only zero-dep Python modules. " * 25)),
        )
        provider = OmhMemoryProvider(omh_home=omh_home)
        provider.initialize("bench-mem-sess", hermes_home=str(hermes_home), platform="cli", cwd=str(root))
        per_turn_chars: list[int] = []
        for turn in range(1, 11):
            msg = f"turn {turn}: continue refactoring module {turn}"
            provider.on_turn_start(turn, msg)
            pack = provider.prefetch(msg)
            per_turn_chars.append(len(pack))
        return {
            "turns": len(per_turn_chars),
            "turn1_chars": per_turn_chars[0],
            "turn2_to_10_chars": sum(per_turn_chars[1:]),
            "total_chars": sum(per_turn_chars),
        }


def bench_static_checks() -> dict[str, Any]:
    from omh.plugin_bundle.omh import consistency_trigger as ct
    from omh.plugin_bundle.omh import export_check

    ct.reset()
    alias_caught = False
    ts_body_skipped = False
    ts_rename_caught = False
    old_cwd = os.environ.get("TERMINAL_CWD")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "pyproject.toml").write_text("[project]\nname='benchapp'\n", encoding="utf-8")
            pkg = root / "src" / "benchapp"
            pkg.mkdir(parents=True)
            (pkg / "__init__.py").write_text("", encoding="utf-8")
            quota = pkg / "quota.py"
            api = pkg / "api.py"
            report = pkg / "report.py"
            quota.write_text("def compute_quota(n: int) -> int:\n    return n\n", encoding="utf-8")
            api.write_text("from .quota import compute_quota\n", encoding="utf-8")
            report.write_text("from benchapp.api import compute_quota\n", encoding="utf-8")
            os.environ["TERMINAL_CWD"] = str(root)
            for p in (quota, api, report):
                ct.snapshot_before_edit({"session_id": "s1", "turn_id": "t1", "tool_name": "patch"}, {"path": str(p)})
            quota.write_text("def allocate_quota(n: int) -> int:\n    return n\n", encoding="utf-8")
            api.write_text("from .quota import allocate_quota\n", encoding="utf-8")
            report.write_text("from benchapp.api import allocate_quota as compute_quota\n", encoding="utf-8")
            if hasattr(ct, "turn_removed_symbols"):
                note = export_check.round_end_note(
                    "s1", [str(quota), str(api), str(report)], "", ct.turn_root("s1"),
                    removed_symbols=ct.turn_removed_symbols("s1"),
                )
            else:
                note = export_check.round_end_note("s1", [str(quota), str(api), str(report)], "", ct.turn_root("s1"))
            alias_caught = "compute_quota" in note

            # TS body-only edit (should skip spurious round-end continuation)
            fee = root / "src" / "fee.ts"
            billing = root / "src" / "billing.ts"
            fee.write_text("export function computeFee(n: number): number {\n  return n + 1;\n}\n", encoding="utf-8")
            billing.write_text("import { computeFee } from './fee';\nexport const x = computeFee(1);\n", encoding="utf-8")
            ct.snapshot_before_edit({"session_id": "s2", "turn_id": "t1", "tool_name": "patch"}, {"path": str(fee)})
            fee.write_text("export function computeFee(n: number): number {\n  return n + 2;\n}\n", encoding="utf-8")
            ts_body_skipped = not ct.round_end_trigger("s2", (str(fee),)).fire

            # TS export rename (should catch stale importer)
            ct.snapshot_before_edit({"session_id": "s3", "turn_id": "t1", "tool_name": "patch"}, {"path": str(fee)})
            fee.write_text("export function calculateFee(n: number): number {\n  return n + 2;\n}\n", encoding="utf-8")
            try:
                from omh.plugin_bundle.omh import lang_check

                lang_note = lang_check.round_end_note("s3", [str(fee)], ct.turn_lang_snapshots("s3"), "", ct.turn_root("s3"))
                ts_rename_caught = "billing.ts:1" in lang_note
            except ImportError:
                ts_rename_caught = False
    finally:
        if old_cwd is None:
            os.environ.pop("TERMINAL_CWD", None)
        else:
            os.environ["TERMINAL_CWD"] = old_cwd
        ct.reset()
    return {
        "alias_rebind_caught": alias_caught,
        "ts_body_only_skipped": ts_body_skipped,
        "ts_stale_import_caught": ts_rename_caught,
        "passed": int(alias_caught) + int(ts_body_skipped) + int(ts_rename_caught),
        "total": 3,
    }


def bench_hot_ledgers() -> dict[str, Any]:
    """60-read burst across `awareness_delivery`, `nudge_budget`, and `delegation_ledger`."""
    from omh.plugin_bundle.omh import awareness_delivery, delegation_ledger
    from omh.plugin_bundle.omh.hooks import nudge_budget

    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        awareness_delivery.record_awareness_delivery(
            delivered=True,
            route_hint=True,
            context_chars=1200,
            observed_at="2026-12-06T00:00:00Z",
            omh_home=tmp,
            session_id="bench-hot",
            route_fingerprint="fp-1",
        )
        nudge_budget.bump_engagement_count("bench-hot", nudge_budget.PLAN_NUDGES_FIELD, omh_home=tmp)
        delegation_ledger.observe_subagent_start(
            {
                "parent_session_id": "bench-hot",
                "child_session_id": "bench-child-1",
                "child_subagent_id": "sub-1",
                "omh_home": tmp,
            },
            now=1000.0,
        )
        latencies_ms: list[float] = []
        for _ in range(60):
            t0 = time.perf_counter()
            awareness_delivery.read_awareness_delivery(tmp)
            nudge_budget._read_engagement_store(tmp)
            delegation_ledger.read_ledger(home, "bench-hot")
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        return {
            "reads": len(latencies_ms) * 3,
            "p50_ms": round(statistics.median(latencies_ms), 3),
            "total_ms": round(sum(latencies_ms), 2),
        }


def bench_output_compaction() -> dict[str, Any]:
    """Compaction ratio and latency on a realistic 30KB failing pytest log + 25KB grep dump."""
    from omh.plugin_bundle.omh.hooks import result_transforms

    pytest_lines = [f"tests/test_mod_{i:03d}.py::test_ok_{i} PASSED" for i in range(420)]
    pytest_lines += [
        "=================================== FAILURES ===================================",
        "____________________________ test_quota_calculation ____________________________",
        "    def test_quota_calculation():",
        ">       assert compute_quota(10) == 25",
        "E       AssertionError: assert 20 == 25",
        "tests/test_quota.py:14: AssertionError",
        "=========================== short test summary info ============================",
        "FAILED tests/test_quota.py::test_quota_calculation - AssertionError: assert 20 == 25",
        "1 failed, 420 passed in 2.41s",
    ]
    raw_pytest = json.dumps({"output": "\n".join(pytest_lines), "exit_code": 1})
    grep_lines = [f"src/pkg_{i // 10}/mod_{i % 10}.py:{(i * 7) % 200 + 1}:    val = compute_quota({i})" for i in range(450)]
    raw_grep = "\n".join(grep_lines)
    raw_total = len(raw_pytest) + len(raw_grep)
    with tempfile.TemporaryDirectory() as tmp:
        t0 = time.perf_counter()
        out_pytest = result_transforms.transform_tool_result(
            tool_name="terminal",
            result=raw_pytest,
            session_id="bench-compact",
            tool_call_id="tc-pytest",
            omh_home=tmp,
        )
        out_grep = result_transforms.transform_tool_result(
            tool_name="search_files",
            result=raw_grep,
            session_id="bench-compact",
            tool_call_id="tc-grep",
            omh_home=tmp,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
    final_pytest = out_pytest if out_pytest is not None else raw_pytest
    final_grep = out_grep if out_grep is not None else raw_grep
    compacted_total = len(final_pytest) + len(final_grep)
    return {
        "raw_chars": raw_total,
        "compacted_chars": compacted_total,
        "latency_ms": round(elapsed_ms, 3),
        "preserved_failure": "AssertionError: assert 20 == 25" in final_pytest,
    }


def bench_oneshot_nudges() -> dict[str, Any]:
    """Count wasted engagement nudges in a single-query `oneshot` session."""
    from omh.plugin_bundle.omh import engagement_nudges
    from omh.plugin_bundle.omh.hooks import nudge_budget, session_attendance

    nudge_budget.reset_nudge_budget()
    session_attendance.reset_session_attendance()
    sid = "bench-oneshot"
    fired = 0
    with tempfile.TemporaryDirectory() as tmp:
        session_attendance.note_session_platform(sid, "oneshot")
        for i in range(5):
            res = engagement_nudges.annotate_engagement_nudge(
                tool_name="patch",
                result='{"success": true}',
                args={"path": f"src/f{i}.py"},
                session_id=sid,
                tool_call_id=f"m-{i}",
                turn_id="t1",
                omh_home=tmp,
                hermes_home=tmp,
            )
            if res is not None:
                fired += 1
        for i in range(7):
            res = engagement_nudges.annotate_engagement_nudge(
                tool_name="read_file",
                result="file content",
                args={"path": f"src/r{i}.py"},
                session_id=sid,
                tool_call_id=f"r-{i}",
                turn_id="t1",
                omh_home=tmp,
                hermes_home=tmp,
            )
            if res is not None:
                fired += 1
    nudge_budget.reset_nudge_budget()
    session_attendance.reset_session_attendance()
    return {"oneshot_nudges_fired": fired}


def bench_lang_caller_arity() -> dict[str, Any]:
    """TS, Go, and Rust caller-arity mismatch detection."""
    from omh.plugin_bundle.omh import consistency_trigger as ct

    try:
        from omh.plugin_bundle.omh import lang_check
    except ImportError:
        return {"passed": 0, "total": 3}

    ct.reset()
    old_cwd = os.environ.get("TERMINAL_CWD")
    ts_hit = go_hit = rs_hit = False
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            os.environ["TERMINAL_CWD"] = str(root)
            src = root / "src"
            src.mkdir()
            fee = src / "fee.ts"
            use_ts = src / "app.ts"
            fee.write_text("export function computeFee(cents: number): number {\n  return cents;\n}\n", encoding="utf-8")
            use_ts.write_text("import { computeFee } from './fee';\nexport const x = computeFee(10);\n", encoding="utf-8")

            pkg = root / "billing"
            cmd = root / "cmd"
            pkg.mkdir()
            cmd.mkdir()
            calc = pkg / "calc.go"
            main_go = cmd / "main.go"
            calc.write_text("package billing\n\nfunc ComputeFee(n int) int {\n\treturn n\n}\n", encoding="utf-8")
            main_go.write_text('package main\n\nimport "acme/billing"\n\nfunc main() { _ = billing.ComputeFee(1) }\n', encoding="utf-8")

            pricing = src / "pricing.rs"
            main_rs = src / "main.rs"
            pricing.write_text("pub fn compute_fee(n: i64) -> i64 {\n    n\n}\n", encoding="utf-8")
            main_rs.write_text("use crate::pricing::compute_fee;\nfn main() { compute_fee(1); }\n", encoding="utf-8")

            for p in (fee, calc, pricing):
                ct.snapshot_before_edit({"session_id": "s-arity", "turn_id": "t1", "tool_name": "patch"}, {"path": str(p)})
            fee.write_text("export function computeFee(cents: number, tax: number): number {\n  return cents + tax;\n}\n", encoding="utf-8")
            calc.write_text("package billing\n\nfunc ComputeFee(n, tax int) int {\n\treturn n + tax\n}\n", encoding="utf-8")
            pricing.write_text("pub fn compute_fee(n: i64, tax: i64) -> i64 {\n    n + tax\n}\n", encoding="utf-8")

            note = lang_check.round_end_note("s-arity", [str(fee), str(calc), str(pricing)], ct.turn_lang_snapshots("s-arity"), "", ct.turn_root("s-arity"))
            ts_hit = "src/app.ts:2" in note
            go_hit = "cmd/main.go:5" in note
            rs_hit = "src/main.rs:2" in note
    finally:
        if old_cwd is None:
            os.environ.pop("TERMINAL_CWD", None)
        else:
            os.environ["TERMINAL_CWD"] = old_cwd
        ct.reset()
    return {"passed": int(ts_hit) + int(go_hit) + int(rs_hit), "total": 3}


def run_once(repo: Path) -> dict[str, Any]:
    _bootstrap(repo)
    return {
        "repo": str(repo),
        "pr_delivery_gate": bench_pr_delivery_gate(),
        "tool_bursts": bench_tool_bursts(),
        "tool_bursts_active": bench_tool_bursts(active=True),
        "shell_round_end": bench_shell_round_end(),
        "memory_prefetch": bench_memory_prefetch(),
        "static_checks": bench_static_checks(),
        "hot_ledgers": bench_hot_ledgers(),
        "output_compaction": bench_output_compaction(),
        "oneshot_nudges": bench_oneshot_nudges(),
        "lang_caller_arity": bench_lang_caller_arity(),
    }


def _run_subprocess(script: Path, target_repo: Path) -> dict[str, Any]:
    completed = subprocess.run(
        [sys.executable, "-P", str(script), "--repo", str(target_repo), "--json"],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(completed.stdout)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OMH harness benchmaxing & speed microbenchmark")
    parser.add_argument("--repo", type=Path, default=_repo_root(), help="Checkout to benchmark")
    parser.add_argument("--compare", type=Path, default=None, help="Baseline checkout to compare against")
    parser.add_argument("--rounds", type=int, default=3, help="Alternating rounds for --compare")
    parser.add_argument("--json", action="store_true", help="Emit JSON")
    args = parser.parse_args(argv)

    if args.compare is None:
        result = run_once(args.repo.resolve())
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0

    script = Path(__file__).resolve()
    cand_repo = args.repo.resolve()
    base_repo = args.compare.resolve()
    base_runs: list[dict[str, Any]] = []
    cand_runs: list[dict[str, Any]] = []
    for r in range(max(1, args.rounds)):
        if r % 2 == 0:
            base_runs.append(_run_subprocess(script, base_repo))
            cand_runs.append(_run_subprocess(script, cand_repo))
        else:
            cand_runs.append(_run_subprocess(script, cand_repo))
            base_runs.append(_run_subprocess(script, base_repo))

    def _med(runs: list[dict[str, Any]], section: str, key: str) -> float:
        return round(statistics.median(float(row[section][key]) for row in runs), 3)

    summary = {
        "baseline": str(base_repo),
        "candidate": str(cand_repo),
        "rounds": len(base_runs),
        "comparison": {
            "pr_delivery_false_positives": {
                "baseline": base_runs[-1]["pr_delivery_gate"]["false_positives"],
                "candidate": cand_runs[-1]["pr_delivery_gate"]["false_positives"],
                "tamper_blocked_candidate": f"{cand_runs[-1]['pr_delivery_gate']['true_positives']}/{cand_runs[-1]['pr_delivery_gate']['tamper_total']}",
            },
            "tool_bursts_40call_total_ms": {
                "baseline": _med(base_runs, "tool_bursts", "total_ms"),
                "candidate": _med(cand_runs, "tool_bursts", "total_ms"),
            },
            "tool_bursts_p50_ms": {
                "baseline": _med(base_runs, "tool_bursts", "p50_ms"),
                "candidate": _med(cand_runs, "tool_bursts", "p50_ms"),
            },
            "tool_bursts_active_p50_ms": {
                "baseline": _med(base_runs, "tool_bursts_active", "p50_ms"),
                "candidate": _med(cand_runs, "tool_bursts_active", "p50_ms"),
            },
            "hot_ledgers_180read_total_ms": {
                "baseline": _med(base_runs, "hot_ledgers", "total_ms"),
                "candidate": _med(cand_runs, "hot_ledgers", "total_ms"),
            },
            "shell_round_end_ro_p50_ms": {
                "baseline": _med(base_runs, "shell_round_end", "p50_ms"),
                "candidate": _med(cand_runs, "shell_round_end", "p50_ms"),
            },
            "shell_round_end_ro_total_ms": {
                "baseline": _med(base_runs, "shell_round_end", "total_ms"),
                "candidate": _med(cand_runs, "shell_round_end", "total_ms"),
            },
            "memory_10turn_total_chars": {
                "baseline": base_runs[-1]["memory_prefetch"]["total_chars"],
                "candidate": cand_runs[-1]["memory_prefetch"]["total_chars"],
            },
            "output_compaction_chars": {
                "baseline": base_runs[-1]["output_compaction"]["compacted_chars"],
                "candidate": cand_runs[-1]["output_compaction"]["compacted_chars"],
                "latency_ms_candidate": _med(cand_runs, "output_compaction", "latency_ms"),
                "preserved_failure_candidate": cand_runs[-1]["output_compaction"]["preserved_failure"],
            },
            "oneshot_nudges_fired": {
                "baseline": base_runs[-1]["oneshot_nudges"]["oneshot_nudges_fired"],
                "candidate": cand_runs[-1]["oneshot_nudges"]["oneshot_nudges_fired"],
            },
            "static_checks_passed": {
                "baseline": f"{base_runs[-1]['static_checks']['passed']}/{base_runs[-1]['static_checks']['total']}",
                "candidate": f"{cand_runs[-1]['static_checks']['passed']}/{cand_runs[-1]['static_checks']['total']}",
            },
            "lang_caller_arity_passed": {
                "baseline": f"{base_runs[-1]['lang_caller_arity']['passed']}/{base_runs[-1]['lang_caller_arity']['total']}",
                "candidate": f"{cand_runs[-1]['lang_caller_arity']['passed']}/{cand_runs[-1]['lang_caller_arity']['total']}",
            },
        },
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
