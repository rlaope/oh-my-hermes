"""Deterministic multi-turn prompt-prefix stability & KV-cache drift auditor.

Replays a realistic 10-turn coding session through OMH's `pre_llm_call` hook
and `OmhMemoryProvider.prefetch` with standing memory blocks, measuring:

- Per-turn injected character counts (`pre_llm_call` context + memory pack)
- Turn 2..10 steady-state injected bytes (volatile mutations vs quiet turns)
- Whether any steady turn unexpectedly re-injects standing blocks or mutates
  the primer/route header (which would inflate TTFT or bloat conversation history).

Zero API spend, pure stdlib, supports `--json`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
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


def audit_session(turns: int = 10) -> dict[str, Any]:
    from omh.plugin_bundle.omh.hooks import llm_hooks
    from omh.plugin_bundle.omh.memory_blocks import approve_memory_block, build_memory_block, write_memory_block
    from omh.plugin_bundle.omh.memory_provider import OmhMemoryProvider

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / ".git").mkdir()
        omh_home = root / ".omh"
        hermes_home = root / ".hermes"
        omh_home.mkdir()
        hermes_home.mkdir()
        old_env = {k: os.environ.get(k) for k in ("OMH_HOME", "HERMES_HOME")}
        os.environ["OMH_HOME"] = str(omh_home)
        os.environ["HERMES_HOME"] = str(hermes_home)
        try:
            write_memory_block(
                omh_home,
                approve_memory_block(build_memory_block("architecture", "Keep modules pure stdlib and zero-dep. " * 20)),
            )
            write_memory_block(
                omh_home,
                approve_memory_block(build_memory_block("conventions", "Iterate targeted tests first before full suite. " * 20)),
            )
            provider = OmhMemoryProvider(omh_home=omh_home)
            sid = "prefix-audit-sess"
            provider.initialize(sid, hermes_home=str(hermes_home), platform="cli", cwd=str(root))

            turn_rows: list[dict[str, Any]] = []
            seen_context_digests: set[str] = set()
            for turn in range(1, turns + 1):
                msg = f"turn {turn}: update handler in module_{turn}.py and run targeted tests"
                hook_out = llm_hooks.pre_llm_call(
                    session_id=sid,
                    turn_id=f"t-{turn}",
                    platform="cli",
                    user_message=msg,
                    omh_home=str(omh_home),
                    hermes_home=str(hermes_home),
                    cwd=str(root),
                )
                ctx = ""
                if isinstance(hook_out, dict):
                    ctx = str(hook_out.get("context") or "")
                provider.on_turn_start(turn, msg)
                mem = provider.prefetch(msg, session_id=sid)
                ctx_digest = hashlib.sha256(ctx.encode("utf-8")).hexdigest()[:12] if ctx else ""
                mem_digest = hashlib.sha256(mem.encode("utf-8")).hexdigest()[:12] if mem else ""
                repeated_ctx = bool(ctx_digest and ctx_digest in seen_context_digests)
                if ctx_digest:
                    seen_context_digests.add(ctx_digest)
                turn_rows.append({
                    "turn": turn,
                    "pre_llm_chars": len(ctx),
                    "memory_chars": len(mem),
                    "total_chars": len(ctx) + len(mem),
                    "pre_llm_digest": ctx_digest,
                    "memory_digest": mem_digest,
                    "has_memory_blocks": "<memory_blocks>" in mem,
                    "has_consolidation": "<memory_consolidation" in mem,
                    "repeated_pre_llm": repeated_ctx,
                })
        finally:
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    steady = turn_rows[1:]
    steady_repeated_blocks = sum(1 for row in steady if row["has_memory_blocks"])
    steady_consolidation = sum(1 for row in steady if row["has_consolidation"])
    steady_repeated_ctx = sum(1 for row in steady if row["repeated_pre_llm"])
    steady_nonempty_ctx = sum(1 for row in steady if row["pre_llm_chars"] > 0)
    return {
        "turns": turns,
        "turn1_total_chars": turn_rows[0]["total_chars"] if turn_rows else 0,
        "steady_turns_total_chars": sum(row["total_chars"] for row in steady),
        "steady_turns_memory_chars": sum(row["memory_chars"] for row in steady),
        "steady_turns_pre_llm_chars": sum(row["pre_llm_chars"] for row in steady),
        "steady_repeated_memory_blocks_turns": steady_repeated_blocks,
        "steady_consolidation_turns": steady_consolidation,
        "steady_repeated_pre_llm_turns": steady_repeated_ctx,
        "steady_nonempty_pre_llm_turns": steady_nonempty_ctx,
        "prefix_stable": steady_repeated_blocks == 0 and steady_nonempty_ctx == 0,
        "per_turn": turn_rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit multi-turn OMH prompt-prefix stability.")
    parser.add_argument("--turns", type=int, default=10)
    parser.add_argument("--json", action="store_true", help="Emit JSON output (default).")
    args = parser.parse_args(argv)
    _bootstrap(_repo_root())
    report = audit_session(turns=max(2, args.turns))
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
