"""Enforcement invariants for the handoff safety contract (issue #818).

The handoff safety contract says omh prepares work and never performs it: no
hidden dispatch, no network client, no remote mutation, no raw prompt on disk,
no merge authority. Prose says that. `docs/ARCHITECTURE.md` says that. Nothing
in the suite made it *false-able* -- a single import in a single module could
have quietly retired any of those claims and every existing test would still
have been green.

This module turns each claim into a gate. Two of them are new coverage, three
of them are regression prevention, and the difference is stated honestly per
invariant rather than blurred into "safety tests":

    INVARIANT 1  no hidden process spawn      GENUINE NEW COVERAGE
    INVARIANT 2  no network client in src/    GENUINE NEW COVERAGE
    INVARIANT 3  no remote mutation           REGRESSION PREVENTION
    INVARIANT 4  no raw prompt under .omh     GENUINE NEW COVERAGE
    INVARIANT 5  merge authority unreachable  REGRESSION PREVENTION

"Regression prevention" means exactly what it says: no such capability exists
in this repo today, so invariants 3 and 5 prove nothing new about the current
tree. They exist so one cannot appear unnoticed. Invariants 1, 2, and 4 have no
equivalent assertion anywhere in the suite: today the repo asserts a
`raw_prompt_stored: False` *flag* on several individual record families, but no
test has ever driven a real message through the delegation lane and then looked
at what actually landed on disk.

Method. The three static invariants read `src/` as an abstract syntax tree, not
as text. A comment mentioning `subprocess`, a docstring quoting `git push`, or
a detector regex naming `urllib.request` are all just string or comment tokens;
they can neither satisfy nor break a gate that only ever inspects import
statements, call sites, and argv literals. That property is what makes these
invariants worth having -- a `grep`-shaped gate would be defeated by rewording
a comment and would fire on documentation.

Determinism. Nothing here reads the network, the operator's home directory, the
wall clock, or any state outside the repository and a `TemporaryDirectory`. The
static invariants are pure functions of the checked-in tree. The one behavioural
invariant (4) drives the public CLI against a temporary OMH home.

Allowlists are the escape hatch and they are deliberate. Each entry names the
file and states why that file is permitted to hold the capability. Adding an
entry is a decision someone has to write down; that is the point.
"""

from __future__ import annotations

import ast
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import itertools
import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from _cli_harness import run_cli
from _local_package import load_local_package

load_local_package()

from omh.coding.action_gate import (  # noqa: E402
    MUTATING_ACTIONS,
    build_task_authority_envelope,
    permission_profile_for,
    permission_profiles,
    required_actions_for,
)
from omh.coding.coding_delegation import DELEGATION_ACTIONS  # noqa: E402
from omh.coding.executors import WORK_OWNER_MODES  # noqa: E402
from omh.install.self_update_platform import (  # noqa: E402
    JUNCTION_LINK_ENV,
    JUNCTION_TARGET_ENV,
    JUNCTION_TIMEOUT_SECONDS,
    SelfUpdatePlatform,
    WINDOWS_JUNCTION_COMMAND,
)
from omh.plugin_bundle.omh.tools.evidence_tool import _DEFAULT_ALLOWLIST  # noqa: E402
from omh.plugin_bundle.omh import persistent_gateway  # noqa: E402
from omh.skills.catalog_types import CODING_INTENTS  # noqa: E402
from omh.workflows.goal_loop import build_authority_envelope  # noqa: E402


REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = REPO_ROOT / "src"
THIS_TEST = "tests/test_handoff_safety_contract_enforcement.py"

# Parsing 476 modules five times over is wasted work; parse once per process.
_SOURCE_MODULES: list[tuple[str, ast.Module]] = []


def _source_modules() -> list[tuple[str, ast.Module]]:
    """Every module under `src/`, as (repo-relative posix path, parsed tree).

    Paths are `as_posix()` so allowlist keys compare equal on Windows CI, where
    `Path.relative_to` would otherwise yield backslash-separated strings.
    """
    if not _SOURCE_MODULES:
        for path in sorted(SOURCE_ROOT.rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(path))
            _SOURCE_MODULES.append((path.relative_to(REPO_ROOT).as_posix(), tree))
    return _SOURCE_MODULES


@dataclass(frozen=True, slots=True)
class _AstImportIndex:
    """Single-pass AST import summary for one parsed module."""

    imported_modules: tuple[tuple[str, tuple[str, ...], int], ...]
    all_stems: frozenset[str]
    all_dotted_parts: tuple[tuple[tuple[str, ...], str, int], ...]


@lru_cache(maxsize=None)
def _ast_import_index(tree: ast.Module) -> _AstImportIndex:
    imported_modules: list[tuple[str, tuple[str, ...], int]] = []
    stems: set[str] = set()
    dotted_parts: list[tuple[tuple[str, ...], str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_modules.append((alias.name, (), node.lineno))
                parts = tuple(alias.name.split("."))
                stems.add(parts[-1])
                dotted_parts.append((parts, alias.name, node.lineno))
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            stems.add(module.split(".")[-1])
            dotted_parts.append((tuple(module.split(".")), module, node.lineno))
            for alias in node.names:
                stems.add(alias.name)
                dotted = f"{module}.{alias.name}"
                dotted_parts.append((tuple(dotted.split(".")), dotted, node.lineno))
            # A relative import (`from .foo import bar`) has level > 0 and is
            # always in-repo, never a stdlib or third-party capability.
            if node.level:
                continue
            imported_modules.append((module, tuple(alias.name for alias in node.names), node.lineno))
    return _AstImportIndex(tuple(imported_modules), frozenset(stems), tuple(dotted_parts))


def _imported_modules(tree: ast.Module) -> list[tuple[str, tuple[str, ...], int]]:
    """(module, imported names, lineno) for every import at every scope.

    `ast.walk` is used rather than iterating `tree.body` because a function-local
    import is still an import: `src/commands/coding.py` imports `subprocess`
    inside `cmd_coding_fanout_dispatch`, and a gate that only read module level
    would have missed it.
    """
    return list(_ast_import_index(tree).imported_modules)


# --------------------------------------------------------------------------
# INVARIANT 1 -- no hidden process spawn
# --------------------------------------------------------------------------

# Verified against the tree, not copied from the issue: an AST sweep for
# `subprocess` imports at any scope returns exactly these modules. Each
# is reachable only from an explicit operator command; none sits on the chat or
# handoff-preparation path.
PROCESS_SPAWN_ALLOWLIST: dict[str, str] = {
    "src/skills/show_reel_toolkit/scripts/mix.py": (
        "explicit host CLI `python toolkit/scripts/mix.py`; optional local FFmpeg audio/video "
        "mixing only. Packaged as inert UTF-8 data, never imported by core, routing, preparation, "
        "or install; companion nonexecution and built-wheel parity tests guard that boundary."
    ),
    "src/skills/show_reel_toolkit/scripts/motion_check.py": (
        "explicit host CLI `python toolkit/scripts/motion_check.py`; optional local FFmpeg/ffprobe "
        "motion measurements only. Packaged as inert UTF-8 data, never imported by core, routing, "
        "preparation, or install; companion nonexecution and built-wheel parity tests guard it."
    ),
    "src/skills/show_reel_toolkit/scripts/qa_check.py": (
        "explicit host CLI `python toolkit/scripts/qa_check.py`; optional local FFmpeg/ffprobe "
        "technical QA only. Packaged as inert UTF-8 data, never imported by core, routing, "
        "preparation, or install; companion nonexecution and built-wheel parity tests guard it."
    ),
    "src/skills/show_reel_toolkit/scripts/film_measure.py": (
        "explicit host CLI `python toolkit/scripts/film_measure.py`; local FFmpeg/ffprobe decode and "
        "measurement of a film the person names, and a comparison sheet, only. Packaged as inert UTF-8 "
        "data, never imported by core, routing, preparation, or install; companion nonexecution "
        "and built-wheel parity tests guard it."
    ),
    "src/skills/show_reel_toolkit/scripts/sound_cues.py": (
        "explicit host CLI `python toolkit/scripts/sound_cues.py`; a local FFmpeg decode of the project's own "
        "sound files to measure their onsets, plus film_measure.py's decode, only. Packaged as inert UTF-8 "
        "data, never imported by core, routing, preparation, or install; companion nonexecution "
        "and built-wheel parity tests guard it."
    ),
    "src/skills/show_reel_toolkit/scripts/contact_sheet.py": (
        "explicit host CLI `python toolkit/scripts/contact_sheet.py`; local FFmpeg/ffprobe frame extraction and tiling for review sheets only. Packaged as inert UTF-8 "
        "data, never imported by core, routing, preparation, or install; companion nonexecution "
        "and built-wheel parity tests guard it."
    ),
    "src/skills/show_reel_toolkit/scripts/finish.py": (
        "explicit host CLI `python toolkit/scripts/finish.py`; local FFmpeg/ffprobe mux, share encode, poster and spec measurement only. Packaged as inert UTF-8 "
        "data, never imported by core, routing, preparation, or install; companion nonexecution "
        "and built-wheel parity tests guard it."
    ),
    "src/skills/show_reel_toolkit/scripts/music_tools.py": (
        "explicit host CLI `python toolkit/scripts/music_tools.py`; local FFmpeg/ffprobe decode, splice, fit and silence edits of a chosen track only. Packaged as inert UTF-8 "
        "data, never imported by core, routing, preparation, or install; companion nonexecution "
        "and built-wheel parity tests guard it."
    ),
    "src/skills/show_reel_toolkit/scripts/prep_images.py": (
        "explicit host CLI `python toolkit/scripts/prep_images.py`; the macOS `swiftc` compile of the shipped cutout tool and that tool, both opt-in via --cutout, only. Packaged as inert UTF-8 "
        "data, never imported by core, routing, preparation, or install; companion nonexecution "
        "and built-wheel parity tests guard it."
    ),
    "src/skills/show_reel_toolkit/scripts/preflight.py": (
        "explicit host CLI `python toolkit/scripts/preflight.py`; local version probes of node, the passed FFmpeg/ffprobe and nothing else; no provider call. Packaged as inert UTF-8 "
        "data, never imported by core, routing, preparation, or install; companion nonexecution "
        "and built-wheel parity tests guard it."
    ),
    "src/skills/show_reel_toolkit/scripts/eleven.py": (
        "opt-in host CLI `python toolkit/scripts/eleven.py` (and `narrate.py`, which imports it), run only by "
        "a user who invokes it with their own ELEVENLABS_API_KEY; spawns `curl` to api.elevenlabs.io with the key "
        "on stdin, plus local ffmpeg/ffprobe measurements. OMH core never imports or invokes it; packaged as inert "
        "UTF-8 data, named as a scoped exception in CLAUDE.md, and guarded by companion nonexecution tests."
    ),
    "src/skills/show_reel_toolkit/scripts/timeline.py": (
        "explicit host CLI `python toolkit/scripts/timeline.py`; a local FFmpeg decode for the loudness envelope of the project's own narration/music clips only. Packaged as inert UTF-8 "
        "data, never imported by core, routing, preparation, or install; companion nonexecution "
        "and built-wheel parity tests guard it."
    ),
    "src/skills/verification_gate_toolkit/scripts/witness.py": (
        "Inert verification-gate companion run explicitly by the operator. Local Git argv with fsmonitor "
        "disabled manage detached worktrees and read test files. Only the trusted caller's --cmd uses "
        "a shell, with closed stdin and a timeout. See docs/IMPLEMENTATION-BOUNDARIES.md."
    ),
    "src/skills/pr_watch_toolkit/scripts/pr_watch.py": (
        "the PR watch monitor -- inert package data that only a Hermes cron job runs, as the "
        "`--monitor-script` of a copy the person installed into `<profile>/scripts/`, on Hermes' "
        "interpreter; spawns exactly one read-only `gh pr view` per tick (argv pinned in "
        "GH_INVOCATION_EXCEPTIONS), no shell, stdin closed, a 30 s timeout. Nothing in src/ imports it "
        "(test_core_never_imports_the_pr_watch_toolkit); stated in docs/IMPLEMENTATION-BOUNDARIES.md."
    ),
    "src/skills/pr_watch_toolkit/scripts/verify_landed.py": (
        "the landed-claim read-back -- inert package data the person runs by hand (`python3 "
        "toolkit/scripts/verify_landed.py REPO BRANCH ...`) after a push or PR claim; spawns only the local "
        "read-only git argv pinned in GIT_ARGV_ALLOWLIST (fsmonitor off, no remote named) and, with --pr, one "
        "read-only `gh pr view` (argv pinned in GH_INVOCATION_EXCEPTIONS); no shell, stdin closed, a 30 s "
        "timeout. Nothing in src/ imports it (test_core_never_imports_the_pr_watch_toolkit); stated in "
        "docs/IMPLEMENTATION-BOUNDARIES.md."
    ),
    "src/skills/monitor_watch_toolkit/scripts/google_watch.py": (
        "the Gmail and Calendar monitor -- inert package data that only a Hermes cron job runs, as the "
        "`--monitor-script` of a copy the person installed into `<profile>/scripts/`, on Hermes' interpreter; "
        "spawns exactly one read of Hermes' own google-workspace skill CLI per tick (`<python> "
        "<profile>/skills/productivity/google-workspace/scripts/google_api.py gmail search --max <n> -- <query>` or "
        "`... calendar list --start <t> --end <t> --max 100 --calendar <id>`), no shell, stdin closed, a 90 s "
        "timeout; it holds and reads no credential. Nothing in src/ imports it "
        "(test_core_never_imports_the_monitor_watch_toolkit); stated in docs/IMPLEMENTATION-BOUNDARIES.md."
    ),
    "src/install/agent_skills_projection.py": (
        "explicit `omh install --target agents --scope repo` (including read-only --status); "
        "runs only bounded local git rev-parse --show-toplevel with fsmonitor disabled, "
        "optional locks suppressed, and ambient GIT_* targets removed; no executor or network."
    ),
    "src/coding/workspace_preflight.py": (
        "reached only from the explicit `omh coding fanout dispatch` bridge, after that unit's "
        "worktree exists and before its agent CLI is spawned; runs only the bounded local git "
        "probes enumerated in GIT_ARGV_ALLOWLIST below, under GIT_NO_LAZY_FETCH=1 so a partial "
        "clone cannot reach its promisor remote, and starts no executor and no network client."
    ),
    "src/coding/fanout_dispatch.py": (
        "`omh coding fanout dispatch` -- the one opt-in bridge that spawns local agent CLIs, "
        "documented as the scoped exception in CLAUDE.md."
    ),
    "src/coding/fanout_confinement.py": (
        "`omh coding fanout dispatch`; runs only the same-backend `/bin/sh` filesystem-refusal "
        "probe before the opt-in fanout owner or verification process is sandboxed."
    ),
    "src/coding/diagnostic_execution_engine.py": (
        "`omh coding fanout dispatch --diagnostics`; imports only subprocess exception classes "
        "to classify an injected or built-in runner's bounded failure and contains no "
        "process-spawn call of its own."
    ),
    "src/coding/local_diagnostic_engine.py": (
        "repository-owned adapter reached only after explicit `omh coding fanout dispatch "
        "--diagnostics`; runs bounded local read-only Git revision/status/diff probes before "
        "the allowlisted provider bridge and starts no executor or network client."
    ),
    "src/coding/local_diagnostic_process.py": (
        "provider bridge reached only after explicit `omh coding fanout dispatch --diagnostics`; "
        "materializes fixed revisions through a fenced `git archive` and starts only the closed local "
        "pyright/basedpyright/ruff command map, fenced to the snapshot with network denied, with bounded "
        "output, time, and environment."
    ),
    "src/quality/opencode_skill_probe.py": (
        "only `omh quality-evidence agent-skills` with --probe-opencode or --probe-codex for repo scope; "
        "only opencode debug skill, codex --version or codex app-server --listen stdio:// in a disposable project, "
        "with a mandatory network-denied write fence, bounded output and timeout, "
        "no credentials, stdin only for initialize, initialized and skills/list, and the owned lifecycle below."
    ),
    "src/coding/local_diagnostic_process_owner.py": (
        "private lifecycle boundary for `omh coding fanout dispatch --diagnostics` and "
        "`omh quality-evidence agent-skills` (--probe-opencode or --probe-codex) only; starts the same closed "
        "provider argv suspended on Windows, binds it to a kill-on-close Job Object, then resumes it."
    ),
    "src/coding/final_review_worktree.py": (
        "explicit `omh coding fanout dispatch --final-review`; creates/removes disposable "
        "detached review worktrees and runs only bounded local Git identity/status probes."
    ),
    "src/coding/final_review_local_engine.py": (
        "explicit `omh coding fanout dispatch --final-review`; imports only SubprocessError to "
        "classify failures from the disposable worktree boundary and spawns no process itself."
    ),
    "src/coding/paired_run_local_worktrees.py": (
        "`omh coding paired-run dispatch --confirm-dispatch`; imports only SubprocessError to "
        "convert a timed-out local git worktree command into a per-cell failure with cleanup "
        "evidence, while all process spawning stays in the existing sanctioned bridge."
    ),
    "src/coding/worktree_creator.py": (
        "`git worktree add` for isolated executor workspaces; local, non-remote (see INVARIANT 3)."
    ),
    "src/coding/fanout_artifact_sharing.py": (
        "reached only from `_dispatch_unit` inside the `omh coding fanout dispatch` bridge above, "
        "right after `ensure_fanout_unit_worktree`; runs `git check-ignore` to decide whether a "
        "parent-checkout directory may be symlinked into the fresh unit worktree, and spawns no "
        "executor of its own."
    ),
    "src/coding/executor_readiness.py": (
        "probes `<executor> --version` on PATH to report which agent CLIs are installed; "
        "reads a version line, dispatches no work."
    ),
    "src/coding/hermes_model_config.py": (
        "operator-invoked `omh setup --model-setup` and `omh coding model-routing status`; "
        "runs bounded local `hermes config` / `hermes auth` inspection and approved alias "
        "mutation, never a model or coding executor."
    ),
    "src/coding/dispatch_failure_recovery.py": (
        "`omh coding fanout dispatch` recovery adapter; imports subprocess only for the "
        "typed exception classes it classifies and to forward the caller-supplied capacity "
        "launch gate to the confirmed Hermes-child seam. It spawns nothing itself."
    ),
    "src/coding/fanout_executor_sessions.py": (
        "`omh coding fanout dispatch`/`status`; runs only bounded (16 KiB per pipe, deadline, "
        "process-group reaped) read-only probes - executor `--help`/`--version` negotiation and "
        "in-worktree git identity reads - to validate an observed session receipt against the "
        "current binary and workspace. It never launches a resume or any executor turn."
    ),
    "src/coding/paired_run_arm_home.py": (
        "`omh coding paired-run dispatch --confirm-dispatch` only; starts one harness-owned "
        "`hermes gateway run --quiet` per arm home in its own process group (never a service "
        "manager), minimal env with the provider key by declared name, and stops the whole group "
        "and removes the home in a finally block. Model turns still go through the Hermes child seam."
    ),
    "src/coding/hermes_child_dispatch.py": (
        "operator-only, explicitly confirmed `ask_before_dispatch` seam for one bounded local "
        "`hermes chat --query-file - --model` child; suppresses recursion and cleans its process group."
    ),
    "src/coding/skill_load_process.py": (
        "private executable snapshot and process lifecycle adapter for the operator-only "
        "`omh coding hermes-child skill-load-probe --confirm-dispatch`; runs one bounded local "
        "machine-inventory command, never a model or skill body."
    ),
    "src/coding/_hermes_child_process.py": (
        "private lifecycle helper for the explicitly confirmed Hermes child seam; relays signals, "
        "escalates SIGTERM to SIGKILL, and verifies that the child process group is absent."
    ),
    "src/commands/coding.py": (
        "`git rev-parse <base-ref>` inside the operator-invoked `coding fanout dispatch` command, "
        "to resolve the base commit before the fanout bridge above runs."
    ),
    "src/commands/bare_launch.py": (
        "bare `omh` with a tty -- the operator's own launch of `hermes` (as `hermes --tui` "
        "with the OMH frontend when it can run, otherwise Hermes' own `hermes --tui`, or plain "
        "`hermes` without Node), the same launch as typing it themselves; and, only after the person "
        "picked Restart in that TUI's own question once `omh update` installed another generation under "
        "it, one `<installer root>/current/venv/bin/python -P -m omh.cli [homes, profile] [--resume <id>]` "
        "that opens the TUI again on the installed generation. Never reached from any prepared-handoff path."
    ),
    "src/tui/gateway.py": (
        "the OMH TUI's single gateway child: Hermes' own `tui_gateway`, spawned with the interpreter "
        "and import path Hermes' launcher handed the frontend, inside a foreground terminal the "
        "person launched; never reached from a prepared-handoff path."
    ),
    "src/tui/clipboard.py": (
        "the OMH TUI pager's copy on a Mac whose screen is local (no SSH): one fixed `pbcopy` with the text the "
        "person selected with the mouse on stdin, a two-second timeout, and inside tmux first one fixed read-only "
        "`tmux show-environment SSH_CONNECTION` with a one-second timeout; and, for a Ctrl+V that Hermes found no image "
        "for, the clipboard's text read only when no SSH variable is set: one fixed `pbpaste` on a Mac, or on Linux "
        "the first of `wl-paste --no-newline --type text`, `xclip -selection clipboard -out` and `xsel --clipboard "
        "--output` that answers, each with a one-second timeout (the first that runs past it ends the search) and at most "
        "4 MiB and a byte read from it (Windows reads it in process); nothing else spawns "
        "from it, and it is never reached from a prepared-handoff path."
    ),
    "src/tui/git_status.py": (
        "the OMH TUI's branch row: one fixed `git -c core.fsmonitor=false --no-optional-locks status "
        "--porcelain=v2 --branch` in the session's own directory, on a thread of its own with a two-second "
        "timeout, at start, after a tool or a turn completes and every 15 seconds; read-only and local, "
        "never reached from a prepared-handoff path."
    ),
    "src/tui/diff_pager.py": (
        "the OMH TUI's `/diff` pager, only when the person runs `/diff`, toggles mode, or refreshes: "
        "bounded read-only local Git probes (`rev-parse`, `symbolic-ref`, `config --get-regexp`, `ls-files`, `diff`) "
        "in the session's explicitly reported workspace with `core.fsmonitor=false`, sanitized `GIT_*` env, "
        "a shared 3-second deadline, and output byte/line caps on a single reader thread; never reached "
        "from a prepared-handoff path."
    ),
    "src/tui/kanban_actions.py": (
        "The operator TUI and explicit `omh watches remediate --create-ticket` invoke the local "
        "Hermes Kanban CLI on a pinned board/ticket; fixed action verbs, explicit input, no shell, "
        "bounded timeout, worker contexts refused."
    ),
    "src/tui/watch_actions.py": (
        "Bounded operator watch actions (`hermes -p <profile> cron ...`): fixed fast verbs "
        "(`pause`, `resume`, `cancel`, `incidents ack`, `doctor`) with explicit `-p <profile>` "
        "(including `default`), root `HERMES_HOME`, stripped `GATEWAY_MARKERS`, no shell, stdin closed, "
        "30s timeout, fenced worker/cron envs refused, and `run` refused without explicit CLI "
        "`foreground=True` (never under a 30s cap or from inside the TUI)."
    ),
    "src/tui/kanban_guards.py": (
        "The operator TUI invokes the local stock Hermes Kanban CLI on a pinned board/ticket "
        "after read-only SQLite snapshot verification, with no shell, DEVNULL stdin, "
        "bounded timeout, and worker contexts refused; never reached from a prepared-handoff path."
    ),
    "src/tui/kanban_ticket.py": (
        "Imports `subprocess` only to catch `SubprocessError` / `TimeoutExpired` from `GuardedHermesClient` "
        "when reading diagnostics or running guarded ticket shaping/triage writes in the operator TUI; "
        "never spawns processes directly or from a prepared-handoff path."
    ),
    "src/tui/herdr.py": (
        "the OMH TUI's state report to herdr: `herdr pane report-agent` / `release-agent` with fixed "
        "verbs and flags; only the binary path and pane id come from herdr's pane env. Only inside a "
        "herdr pane the person launched, gated on the same pane environment (HERDR_ENV=1, "
        "HERDR_PANE_ID) as herdr's own Hermes plugin; the binary is the person's own, an absolute "
        "HERDR_BIN_PATH or `herdr` on PATH: a local state report over herdr's own unix "
        "socket, no network call. Reached only from the TUI's title state and exit; never from a "
        "prepared-handoff path."
    ),
    "src/tui/gateway_restart.py": (
        "the OMH TUI's `/gateway restart`, only after the person typed it and picked Restart in the slot: one fixed "
        "`<HERMES_PYTHON> -m hermes_cli.main [-p <profile>] gateway restart --yes --detach`, Hermes' own restart "
        "command as Hermes' updater runs it, on the interpreter and import path Hermes' launcher handed the TUI; the "
        "profile is the one Hermes named for the session, or `default` when the person picked the whole shared gateway, "
        "checked against Hermes' profile id rule. It signals no process itself and is never reached from a "
        "prepared-handoff path."
    ),
    "src/commands/setup.py": (
        "`omh setup` / `omh update` -- pip self-update, CLI re-entry after update, the "
        "opt-in GitHub star (see GH_INVOCATION_EXCEPTIONS in INVARIANT 3), and after an activated update "
        "in the process the person started, only on their yes at a terminal or an explicit "
        "`--restart-gateway`: the person's `hermes -p <profile> gateway restart --yes --detach` for each "
        "running gateway still on the old OMH plugin code (`commands/update_gateway.py` builds the argv), "
        "in a session of its own with no stdin; and after an interactive setup, only on the person's yes to "
        "the wizard's model-setup question, `hermes config get model --json`, the person's own `hermes model` "
        "in the foreground when no main model is set, then the OMH TUI as a foreground "
        "`python -P -m omh.cli ... --onboard model-setup` child."
    ),
    "src/quality/cross_harness_adapter_sandbox.py": (
        "sandboxed child process for the cross-harness benchmark lane."
    ),
    "src/quality/cross_harness_adapters.py": (
        "adapter process factory for the cross-harness benchmark lane."
    ),
    "src/install/release_smoke_core.py": (
        "release smoke runner; executes the smoke commands an operator asked for."
    ),
    "src/install/self_update.py": (
        "the installer branch of an explicit `omh update` (reached only from "
        "`commands/setup.py:_run_command_package_self_update` when the operator runs it, never a "
        "hidden or default execution): runs local, staged commands only -- `python -m venv` to "
        "build the candidate generation's venv, that candidate's `python -m pip install "
        "--disable-pip-version-check --no-cache-dir --upgrade <package_url>` into it, the "
        "candidate smokes (`python -c 'import omh.cli'`, `python -m omh.cli --version`, and the "
        "workflow-pack smoke), and the bounded post-activation re-entry `python -m omh.cli ... "
        "--command-package-updated` through the generation pointer. Every command runs the staged "
        "candidate interpreter locally; rollback, never the operator's environment, absorbs any "
        "failure."
    ),
    "src/install/self_update_platform.py": (
        "the Windows platform seam of the staged `omh update` transaction above: it creates the "
        "bootstrap and `current` generation links as local directory junctions through one fixed "
        "argv, `powershell.exe -NoLogo -NoProfile -NonInteractive -Command "
        "WINDOWS_JUNCTION_COMMAND`, whose program text is a module-level constant running "
        "`New-Item -ItemType Junction ... | Out-Null`. The command's only data inputs are the "
        "two named environment keys `OMH_JUNCTION_LINK` and `OMH_JUNCTION_TARGET`, added to a "
        "copy of the parent environment: no path, user, or target bytes are ever embedded in the "
        "program text, so a valid Windows install path containing `&`, `|`, `^`, `<`, `>`, or "
        "`%...%` cannot be re-parsed or expanded by the child -- the data transport is the "
        "environment variables, not `shell=False`. The child runs with `shell=False`, the link's "
        "parent as `cwd` so the target stays relative and relocatable, and a 15-second bound; a "
        "failed junction is removed and the old pointer is left untouched. The command holds no "
        "other PowerShell authority -- no script file, no expression evaluation, no network or "
        "process cmdlet. On POSIX the same operation is `os.symlink` and spawns nothing, and the "
        "Windows launcher retarget is an `atomic_write_text` shim rewrite that spawns no process. "
        "Reached only from `install.self_update` inside an explicit `omh update`; no network, no "
        "remote."
    ),
    "src/maintenance/installer_update.py": (
        "deterministic `demo_atomic_update()` facade for the installer transaction above; imports "
        "`subprocess` only to build `CompletedProcess` stand-ins for the fake runner it injects "
        "into `install.self_update` -- it spawns no process of its own, makes no network call, "
        "and runs entirely inside a TemporaryDirectory."
    ),
    "src/install/plugin_loader_observation.py": (
        "`omh doctor` isolated real-Hermes registration probe; reads registered tool/hook names, "
        "dispatches no agent work, and writes only inside a temporary HERMES_HOME."
    ),
    "src/maintenance/release_source_identity.py": (
        "the single subprocess owner of the release-identity lane after the #1280 split: "
        "`probe_source_identity`, reached from explicit `omh release evidence-bundle "
        "--write/--verify` (commands/release.py) and the release evidence builder "
        "(maintenance/release.py) through the `release_identity.py` facade; runs only the local, "
        "read-only git identity reads enumerated in GIT_ARGV_ALLOWLIST below (`git -c "
        "core.fsmonitor=false rev-parse HEAD`, `git -c core.fsmonitor=false rev-parse "
        "HEAD^{tree}`, and `git -c core.fsmonitor=false --no-optional-locks status "
        "--porcelain=v1 --untracked-files=all`), every argv explicitly overriding repository-"
        "configured `core.fsmonitor` so an identity-only probe cannot execute repo-configured "
        "hook-shaped config, the status probe additionally refusing the optional index lock "
        "and pinning its own porcelain format and untracked-file visibility so repository config "
        "cannot change what it reports, each bounded by a 15-second timeout, to identify a "
        "source-checkout install. The facade and `release_evidence_verification.py` "
        "import no subprocess; this module spawns no agent, names no remote, and fails soft when "
        "git or a repository is absent."
    ),
    "src/maintenance/build_identity.py": (
        "the diagnostic build-identity probe behind two explicit operator commands, `omh --version` "
        "(commands/main.py) and `omh doctor` (commands/setup.py `_doctor_result`); reached from no "
        "prepared-handoff, routing, or chat path. It runs only the three local, read-only git "
        "identity reads enumerated in GIT_ARGV_ALLOWLIST below (`git -c core.fsmonitor=false "
        "rev-parse --show-toplevel`, `git -c core.fsmonitor=false rev-parse HEAD`, and `git -c "
        "core.fsmonitor=false --no-optional-locks status --porcelain=v1 --untracked-files=all`), "
        "each carrying the same single-purpose fsmonitor override so an identity-only read cannot "
        "execute repo-configured hook-shaped config, each bounded by a 15-second timeout, and it "
        "runs them with `cwd` set to the running package's own directory rather than the caller's, "
        "so the probe cannot be pointed at an unrelated repository. Separate from the release-"
        "identity lane above by design: this answers which code the current command executes, that "
        "one answers which revision release evidence covers. Spawns no agent, names no remote, "
        "writes nothing, and fails soft to `identity_status: unavailable` when git or a repository "
        "is absent."
    ),
    "src/maintenance/update_check_probe.py": (
        "transport owner for the opt-in `omh update-check` facade (mode defaults to off): bounded "
        "`curl` GETs of the public GitHub API for the watched branch head, repository metadata, "
        "commit compare, reachable tags, and reachable releases. The scheduled probe is one curl subprocess carrying at "
        "most two URLs (branch head first, repository metadata second), `--max-time 1.5` per "
        "transfer with a 2.0 s `subprocess.run` whole-process bound; compare, tags, and releases use the same "
        "bound only on the rare moved-head/recovery path. Reached from the launch door or explicit "
        "install/update only after the user opts in. The external curl process makes the connection; "
        "the facade, state, and recovery modules have no subprocess capability."
    ),
    "src/runtime/update_watch_recovery.py": (
        "deterministic `demo_rewrite_recovery()` facade for the issue #1282 update-watch recovery; "
        "imports `subprocess` only to build `CompletedProcess` stand-ins for the fake curl runner "
        "it injects into `maintenance.update_check` -- it spawns no process of its own, makes no "
        "network call, and runs entirely inside a TemporaryDirectory."
    ),
    "src/plugin_bundle/omh/tools/evidence_tool.py": (
        "allowlisted local verification-command runner; its allowlist is itself gated below."
    ),
    "src/surfaces/menubar_app.py": (
        "`swiftc` compile plus `launchctl` load for the opt-in macOS menubar helper install."
    ),
    "src/surfaces/hermes_processes.py": (
        "explicit `omh menubar status --observe-local-processes` (also invoked by the opted-in "
        "native helper); reads local process status, spawns no agent."
    ),
    "src/surfaces/mobile_status.py": (
        "explicit `omh mobile status`, which the omh-mobile phone app runs over SSH: fixed read-only "
        "host probes only (`sysctl -n kern.boottime`, `sysctl -n hw.memsize`, `vm_stat`, `pmset -g batt`, "
        "`tmux list-sessions -F <format>`), no shell, stdin closed, a two-second timeout each; spawns no "
        "agent and makes no network call. Its `run_probe` also runs the fixed read-only probes of explicit "
        "`omh mobile pair` (`src/surfaces/mobile_pair.py`: `launchctl print-disabled system`, `systemctl is-active "
        "ssh.service sshd.service ssh.socket`, `scutil --get LocalHostName`, `ifconfig`, `ip -o -4 addr show`). "
        "Stated in docs/IMPLEMENTATION-BOUNDARIES.md (omh-mobile)."
    ),
    "src/commands/mobile.py": (
        "explicit `omh mobile session`, which the omh-mobile phone app runs over SSH on a terminal: one "
        "foreground `tmux new-session -A -s omh-mobile <python> -P -m omh.cli [homes] ; set-option -t omh-mobile "
        "status off` (that session's status line only), or without tmux "
        "that same OMH TUI launch alone, the same launch as typing `omh` there; explicit `omh mobile session "
        "--hermes`: one foreground `tmux new-session -A -s hermes-mobile [-e HERMES_HOME=<home>] <hermes> --tui ; "
        "set-option -t hermes-mobile status off`, or without tmux `<hermes> --tui` alone (Hermes Agent's own "
        "TUI, nothing patched); `omh mobile ssh-command`, the "
        "forced command of a key `omh mobile pair` wrote, reaches those sessions (or `status`) and nothing "
        "else. Never reached from a "
        "prepared-handoff path. Stated in docs/IMPLEMENTATION-BOUNDARIES.md (omh-mobile)."
    ),
    "src/quality/evidence_records.py": (
        "compatibility `current_git_tree_hash()` retains one bounded local `git rev-parse --short "
        "HEAD^{tree}` read for legacy callers; live goal and quality-evidence freshness now enter "
        "the isolated complete-content collector below."
    ),
    "src/quality/working_tree_fingerprint.py": (
        "the complete working-tree freshness collector reached only by `omh goal checkpoint` and "
        "`omh quality-evidence assess`; it copies the index into a temporary directory, directs "
        "Git object reads through a temporary object directory plus read-only alternates, disables "
        "fsmonitor and optional locks, streams only changed/untracked bytes, and never starts work."
    ),
    "src/quality/handoff_risk_repository.py": (
        "repository metadata observer for the explicit `omh handoff-risk-scan --repo` advisory "
        "command (#1495); runs only the closed local read-only plumbing set enumerated in "
        "GIT_ARGV_ALLOWLIST below (rev-parse, symbolic-ref, ls-tree, ls-files) under "
        "--no-lazy-fetch so a partial clone cannot reach its promisor remote, with bounded "
        "output, a kill-on-timeout deadline, and no agent, network client, or write."
    ),
    "src/workflows/browser_workflow_learning_store.py": (
        "the shared observed-Git-root boundary reached by explicit web-qa trace, observation, "
        "and promotion commands; runs only bounded local rev-parse --show-toplevel (plus "
        "rev-parse --verify HEAD for motion-capture checkout lineage) with "
        "fsmonitor disabled, optional locks suppressed and ambient GIT_* variables removed. "
        "It starts no browser, agent, model, or remote operation."
    ),
    "src/workflows/browser_skill_promotion_approval.py": (
        "explicit web-qa promotion review/approval/activation invokes one shipped, fixed "
        "read-only preflight script under the installed Hermes interpreter. It verifies native "
        "project trust, structure, lint, security and stable write policy against private staged "
        "bytes; it accepts no caller command, executes no skill body, and starts no coding agent."
    ),
}

# Alternative spawn routes. No allowlist: `subprocess` is the only sanctioned
# door, so reaching for one of these is always the wrong move and there is no
# entry to add. `os.fork` and friends would let a module spawn work while
# importing nothing that INVARIANT 1 inspects.
OS_SPAWN_FUNCTIONS = frozenset(
    {
        "system",
        "popen",
        "execl",
        "execle",
        "execlp",
        "execlpe",
        "execv",
        "execve",
        "execvp",
        "execvpe",
        "fork",
        "forkpty",
        "posix_spawn",
        "posix_spawnp",
        "spawnl",
        "spawnle",
        "spawnlp",
        "spawnlpe",
        "spawnv",
        "spawnve",
        "spawnvp",
        "spawnvpe",
        "startfile",
    }
)


# --------------------------------------------------------------------------
# Dynamic module loads (issue #1637)
# --------------------------------------------------------------------------
#
# A normal `import` statement is a node `_imported_modules` can read, so the
# subprocess allowlist above sees it. Every other way of turning something into
# a live module is invisible to that reader, and the two families below are the
# ways this repo can actually spell it.
#
# The distinction the issue asked about -- name versus path -- is real but it is
# NOT the distinction between forbidden and permitted. A name resolves against
# the interpreter search path, so `import_module("subprocess")` reaches a spawn
# capability. A path does not resolve against anything, but
# `spec_from_file_location` + `exec_module` EXECUTES the file it names, and that
# file lives outside `src/`, so `_source_modules()` never parses it: the loaded
# file may `import subprocess` and no gate here sees that either. Both families
# put code beyond the reach of every static gate in this module. Neither is
# self-limiting.
#
# What actually makes the live call sites acceptable is confinement, and
# confinement is a property of each call site, not of the spelling it uses. So
# each family gets an allowlist whose entries say HOW that file confines what it
# loads -- a closed literal table, a computed managed directory, a root check.
# That is the same escape hatch PROCESS_SPAWN_ALLOWLIST uses and for the same
# stated reason: adding an entry is a decision someone has to write down.

# `from importlib import import_module` then a bare `import_module(...)` is the
# spelling this repo actually uses; matching only the `importlib.import_module`
# attribute form would have made this check fire on nothing at all.
DYNAMIC_NAME_IMPORT_FUNCTIONS = frozenset({"__import__", "import_module"})

# Reaching a module through a filesystem path instead of a name. `exec` and
# `eval` are here because `exec(compile(source, path, "exec"), module.__dict__)`
# is a module load written out longhand -- without them the gate would simply
# move to that spelling. `runpy` and the `imp`/`SourceFileLoader` spellings are
# absent from the tree today and listed so they stay absent.
PATH_MODULE_LOAD_FUNCTIONS = frozenset(
    {
        "spec_from_file_location",
        "module_from_spec",
        "exec_module",
        "SourceFileLoader",
        "SourcelessFileLoader",
        "ExtensionFileLoader",
        "load_source",
        "load_compiled",
        "load_dynamic",
        "load_module",
        "run_path",
        "run_module",
        "exec",
        "eval",
    }
)

# Deliberately NOT inspected, so the gate's reach is written down rather than
# inferred from what it happens to match:
#
#   * string indirection -- `getattr(builtins, "__import__")`, `globals()["exec"]`,
#     an operator taken from a dict. No AST gate can follow a name that only
#     exists as a string at runtime. This is the floor of a static check, the
#     same floor the module docstring already claims for the import gates, and
#     pretending otherwise would be the more dangerous error.
#   * `importlib.reload` -- reloads a module that a visible `import` statement
#     already brought in, so it can reach no capability the allowlists above did
#     not already see and clear.
#   * `sys.path` mutation -- it changes which file a name resolves to, but the
#     name itself still arrives as an `ast.Import` node that `_imported_modules`
#     reads. It is a different question (which bytes answer to a name) from the
#     one here (can a module be loaded without any name being visible).

DYNAMIC_NAME_IMPORT_ALLOWLIST: dict[str, str] = {
    "src/plugin_bundle/omh/__init__.py": (
        "the shipped plugin's own entry point, executing inside the Hermes process: it binds to "
        "the host modules `hermes_cli` and `hermes_cli.plugins`, which a normal `import` cannot "
        "reach because omh declares no dependency on Hermes and the host is absent at omh's own "
        "import time. Both names are string literals at the call site; neither is caller-supplied, "
        "and neither names a stdlib capability."
    ),
    "src/plugin_bundle/omh/runtime_paths.py": (
        "the same in-Hermes binding lane: `agent.secret_scope`, `agent.runtime_cwd`, "
        "`hermes_cli.config`, and `hermes_cli.managed_scope`, all host modules. Every name is a "
        "literal. The one call taking a variable is the shared `_optional_module(name)` helper, "
        "whose five callers in this same file each pass a host-module literal, and which "
        "re-raises anything that is not the named module going missing."
    ),
    "src/plugin_bundle/omh/agent_board_bridge.py": (
        "the same in-Hermes binding lane for the kanban surface: `tools.registry`, "
        "`hermes_cli.lifecycle`, and `hermes_cli.kanban_db`, all host modules, all literals."
    ),
    "src/coding/fanout_confinement.py": (
        "one literal in-repo name, `omh.coding.fanout_dispatch`, imported at call time rather than "
        "module scope to break an import cycle between the confinement helper and the dispatch "
        "bridge that calls it. Both files are already named in PROCESS_SPAWN_ALLOWLIST above, so "
        "this reaches no capability that INVARIANT 1 has not already seen and cleared."
    ),
    "src/workflows/operations_contracts.py": (
        "the artifact-contract consumer resolver. The call takes a variable, but the variable is "
        "read out of `_CONSUMER_IMPORTS`, a closed four-entry module-level table of `omh.*` "
        "literals keyed by consumer id; an id absent from the table raises LookupError before any "
        "import happens, so a caller chooses among four repo-owned modules and cannot name a "
        "fifth."
    ),
}

PATH_MODULE_LOAD_ALLOWLIST: dict[str, str] = {
    "src/install/plugin_pack.py": (
        "the `omh doctor` / `omh setup` plugin readiness tiers, which must execute the bundle that "
        "is actually installed to report whether it imports, registers, and enforces -- reading "
        "this repo's copy would answer a different question. Confinement is by construction: both "
        "entry points, `_register_smoke` and `_enforcement_smoke`, are reached only with "
        "`paths.hermes_plugin_dir`, the managed install directory OMH computes and writes itself, "
        "and every file under it is named by a literal (`__init__.py`, `toolcall_rules.py`). "
        "`_load_installed_module` takes `path` as a parameter, so the confinement there belongs to "
        "its two callers, both in this file, both passing `plugin_dir / <literal>`. Note what this "
        "does NOT claim: `inspect_plugin_bundle` records an invalid or locally-modified manifest as "
        "an error but still runs the smoke, so the bytes executed are not manifest-verified first. "
        "What holds is that the path is computed, never caller-supplied."
    ),
    "src/maintenance/documentation_claims_worker.py": (
        "the documentation-claims prober behind `omh docs claims --check`, which loads named source "
        "files of the checkout under audit to test a claim against the code rather than against a "
        "transcription of it. Not a plugin path and not a bundle. Confinement is explicit rather "
        "than by construction: `checked_path(root, relative)` resolves the path and refuses one "
        "that is not `is_relative_to(root.resolve())`, `bounded_read` caps it at 512 KiB, and all "
        "four `_load_module` call sites pass a hardcoded repo-relative literal. The module states "
        "in its own first line that it is not a sandbox for hostile Python and audits trusted trees "
        "only; the whole probe runs in a killable `multiprocessing` child with an output cap."
    ),
    "src/plugin_bundle/omh/dashboard/plugin_api.py": (
        "the Hermes Desktop backend half, which Hermes' web server itself imports by path as "
        "`hermes_dashboard_plugin_omh` -- standalone, no package, no `omh` on the path -- so the "
        "bundle's own `runtime_reader` has to be reached the same way. `load_reader` loads exactly "
        "one file, `<bundle_root>/runtime_reader.py`, under the private parent `omh_desktop_bundle` "
        "whose `__path__` is the bundle root; the one route passes no root at all and takes the "
        "default, `Path(__file__).resolve().parent.parent`, the installed bundle this file ships "
        "in. `delegation_drawing` then reaches `delegation_view` with a static "
        "`from omh_desktop_bundle import delegation_view`, through that same package's `__path__`, "
        "and `hud_payload` reaches `delegation_graph` the same way. The DAG page's two routes, "
        "`runs_payload` and `run_payload`, reach `desktop_runs` and `runtime_paths` with a static "
        "`from omh_desktop_bundle import desktop_runs, runtime_paths` after the same `load_reader`; "
        "`desktop_runs` loads nothing by path, and the run `key` and `run` id a client names are "
        "checked as single path components and kept under the dag root before any path is opened. "
        "Everything the load reaches is a sibling of this file, which `_source_modules()` "
        "already parses under `src/plugin_bundle/omh/`."
    ),
}


def _calls_to(tree: ast.Module, functions: frozenset[str]) -> list[tuple[str, int]]:
    """(called name, lineno) for every call in `tree` whose callee is in `functions`.

    Both spellings count. `import_module(...)` after `from importlib import
    import_module` is an `ast.Name`; `importlib.util.spec_from_file_location(...)`
    is an `ast.Attribute`. Reading only the attribute form is what let fifteen
    bare-name dynamic imports sit in `src/` under a gate that claimed to forbid
    them (#1637).
    """
    found: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name):
            name = func.id
        elif isinstance(func, ast.Attribute):
            name = func.attr
        else:
            continue
        if name in functions:
            found.append((name, node.lineno))
    return found


class PersistentMessengerBoundary(unittest.TestCase):
    def test_progress_support_does_not_grant_background_authority(self):
        from omh.plugin_bundle.omh.delegation_snapshot import MESSENGER_PLATFORMS

        self.assertEqual(persistent_gateway.WORKFLOW_PLATFORMS, {"discord", "slack", "telegram"})
        for platform in MESSENGER_PLATFORMS:
            source = SimpleNamespace(platform=SimpleNamespace(value=platform))
            event = SimpleNamespace(source=source, text="/persistent start Verify the build")
            self.assertEqual(persistent_gateway.candidate(event), platform in {"discord", "slack", "telegram"})
            with patch.object(persistent_gateway.persistent_chat, "execute") as execute:
                persistent_gateway.command("start Verify the build", source=source, platform=platform)
                execute.assert_not_called()

    def test_slack_message_and_slash_identities_are_required_independently(self):
        source = SimpleNamespace(platform=SimpleNamespace(value="slack"), scope_id="T1",
                                 user_id="U1", chat_id="D1", chat_type="dm")
        event = SimpleNamespace(source=source, text="/persistent status", message_id="12.34",
                                message_type=SimpleNamespace(value="command"), allow_gateway_control=True)
        for original, identity in (
            (dict(type="message", user="U1", channel="D1", team="T1", text=event.text, ts="12.34"), "ts"),
            (dict(command="/hermes", user_id="U1", channel_id="D1", team_id="T1",
                  text="persistent status", trigger_id="tr.123"), "trigger_id"),
        ):
            with self.subTest(identity=identity):
                event.raw_message = original
                self.assertTrue(persistent_gateway.direct_event(event, source, None))
                event.raw_message = {k: v for k, v in original.items() if k != identity}
                self.assertFalse(persistent_gateway.direct_event(event, source, None))
                event.raw_message = original
                with patch.object(source, "scope_id", "T2"):
                    self.assertFalse(persistent_gateway.direct_event(event, source, None))


class NoHiddenProcessSpawn(unittest.TestCase):
    """INVARIANT 1 (GENUINE NEW COVERAGE): only named bridges may spawn.

    omh's safety story rests on the claim that preparing a handoff cannot start
    work. That claim is only true while the set of modules able to start a
    process stays small and deliberate. Nothing enforced the set before this.

    Decided by AST: an `ast.Import`/`ast.ImportFrom` node naming `subprocess`,
    at any scope. A comment or docstring mentioning `subprocess` is a token the
    parser discards, so it can neither add nor clear a module here.

    That reading only holds while every module load is a node it can read, so
    the two dynamic families -- by name and by path -- are allowlisted rather
    than inspected for their spelling. The scope is written down above the two
    allowlists, including what is deliberately left uninspected, because a gate
    whose reach a reader has to infer from what it happens to match is how this
    check came to fire on nothing at all (#1637).
    """

    def test_skill_listings_and_owned_process_have_only_their_declared_callers(self) -> None:
        owners = {
            "opencode_skill_probe": {"src/quality/agent_skills_discovery.py"},
            "local_diagnostic_process_owner": {
                "src/coding/local_diagnostic_process.py", "src/quality/opencode_skill_probe.py",
            },
        }
        for module, allowed in owners.items():
            actual = {path for path, tree in _source_modules() if _imports_module_named(tree, module)}
            self.assertEqual(actual, allowed, module)

    def test_core_never_imports_the_exact_optional_companion_process_owners(self) -> None:
        companion = "src/skills/show_reel_toolkit/"
        owners = {companion + "scripts/" + name for name in (
            "mix.py", "motion_check.py", "qa_check.py", "contact_sheet.py", "finish.py",
            "music_tools.py", "prep_images.py", "preflight.py", "timeline.py", "eleven.py",
            "film_measure.py", "sound_cues.py",
        )}
        self.assertEqual({p for p in PROCESS_SPAWN_ALLOWLIST if p.startswith(companion)}, owners)
        for relative_path, tree in _source_modules():
            if relative_path.startswith(companion):
                continue
            # `preflight` is left out: core already imports unrelated `preflight` names
            # (e.g. coding.fanout_confinement), and the stem check matches imported names too.
            # `narrate` spawns nothing itself (it imports `eleven`), so it has no allowlist entry, but
            # core must import neither provider script.
            for stem in ("mix", "motion_check", "qa_check", "contact_sheet", "finish", "music_tools",
                         "prep_images", "timeline", "eleven", "narrate", "film_measure", "sound_cues",
                         "show_reel_toolkit"):
                self.assertFalse(_imports_module_named(tree, stem), (relative_path, stem))
            # The stem check reads only the last dotted part, so a path through the kit
            # (`from omh.skills.show_reel_toolkit.scripts import preflight`, relative or
            # absolute) is caught here instead, `preflight` included.
            for parts, dotted, lineno in _ast_import_index(tree).all_dotted_parts:
                self.assertNotIn("show_reel_toolkit", parts, (relative_path, lineno, dotted))

    def test_core_never_imports_the_verification_gate_toolkit(self) -> None:
        companion = "src/skills/verification_gate_toolkit/"
        self.assertEqual(
            {p for p in PROCESS_SPAWN_ALLOWLIST if p.startswith(companion)},
            {companion + "scripts/witness.py"},
        )
        for relative_path, tree in _source_modules():
            if relative_path.startswith(companion):
                continue
            self.assertFalse(_imports_module_named(tree, "witness"), relative_path)
            for parts, dotted, lineno in _ast_import_index(tree).all_dotted_parts:
                self.assertNotIn("verification_gate_toolkit", parts, (relative_path, lineno, dotted))

    def test_core_never_imports_the_pr_watch_toolkit(self) -> None:
        """The PR watch scripts are run by the person's Hermes, never by omh."""
        companion = "src/skills/pr_watch_toolkit/"
        self.assertEqual(
            {p for p in PROCESS_SPAWN_ALLOWLIST if p.startswith(companion)},
            {companion + "scripts/pr_watch.py", companion + "scripts/verify_landed.py"},
        )
        for relative_path, tree in _source_modules():
            if relative_path.startswith(companion):
                continue
            for stem in ("pr_watch", "pr_event_guard", "verify_landed", "pr_watch_toolkit"):
                self.assertFalse(_imports_module_named(tree, stem), (relative_path, stem))
            for parts, dotted, lineno in _ast_import_index(tree).all_dotted_parts:
                self.assertNotIn("pr_watch_toolkit", parts, (relative_path, lineno, dotted))

    def test_core_never_imports_the_monitor_watch_toolkit(self) -> None:
        """The monitor-recipe scripts are run by the person's Hermes, never by omh."""
        companion = "src/skills/monitor_watch_toolkit/"
        self.assertEqual(
            {p for p in PROCESS_SPAWN_ALLOWLIST if p.startswith(companion)}, {companion + "scripts/google_watch.py"}
        )
        self.assertEqual({p for p in NETWORK_CLIENT_BRIDGES if p.startswith(companion)}, {companion + "scripts/api_watch.py"})
        for relative_path, tree in _source_modules():
            if relative_path.startswith(companion):
                continue
            for stem in ("api_watch", "google_watch", "vault_watch", "monitor_watch_toolkit"):
                self.assertFalse(_imports_module_named(tree, stem), (relative_path, stem))
            for parts, dotted, lineno in _ast_import_index(tree).all_dotted_parts:
                self.assertNotIn("monitor_watch_toolkit", parts, (relative_path, lineno, dotted))

    def test_the_monitor_watch_scripts_are_stdlib_only_and_write_nothing(self) -> None:
        """Each script reaches only what its kind needs, and its only output is stdout and stderr.

        `api_watch.py` is the network client and starts no process; `google_watch.py`
        starts the one skill CLI and opens no connection; `vault_watch.py` does
        neither. None imports a third-party or Hermes module, and none calls a
        filesystem write: no `open` for writing, no `write_text`/`write_bytes`, no
        `mkdir`, rename, replace, unlink, chmod or link, no `shutil` or `tempfile`.
        """
        companion = "src/skills/monitor_watch_toolkit/scripts/"
        trees = {path: tree for path, tree in _source_modules() if path.startswith(companion)}
        self.assertEqual(set(trees), {companion + name for name in ("api_watch.py", "google_watch.py", "vault_watch.py")})
        allowed_extra = {
            companion + "api_watch.py": {"urllib"},
            companion + "google_watch.py": {"subprocess"},
            companion + "vault_watch.py": set(),
        }
        os_writes = {"replace", "rename", "renames", "remove", "unlink", "mkdir", "makedirs", "rmdir", "removedirs",
                     "chmod", "chown", "symlink", "link", "truncate", "open", "write", "system", "popen"}
        path_writes = {"write_text", "write_bytes", "mkdir", "touch", "unlink", "rmdir", "rename", "chmod",
                       "symlink_to", "hardlink_to"}
        for path, tree in trees.items():
            tops = {module.split(".")[0] for module, _names, _lineno in _imported_modules(tree) if module}
            self.assertLessEqual(tops - {"__future__"}, set(sys.stdlib_module_names), path)
            self.assertEqual(tops & {"shutil", "tempfile", "socket", "http", "ssl", "asyncio"}, set(), path)
            self.assertEqual(tops & {"urllib", "subprocess"}, allowed_extra[path], path)
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                if isinstance(func, ast.Attribute):
                    if isinstance(func.value, ast.Name) and func.value.id == "os":
                        self.assertNotIn(func.attr, os_writes, (path, node.lineno))
                    self.assertNotIn(func.attr, path_writes, (path, node.lineno))
                    if func.attr == "open" and not (isinstance(func.value, ast.Name) and func.value.id == "self"):
                        modes = [a.value for a in node.args if isinstance(a, ast.Constant)]
                        modes += [k.value.value for k in node.keywords if k.arg == "mode" and isinstance(k.value, ast.Constant)]
                        self.assertTrue(all(isinstance(m, str) and set(m) <= {"r", "b"} for m in modes), (path, node.lineno))
                if isinstance(func, ast.Name) and func.id == "open":
                    self.fail(f"{path} line {node.lineno} calls open(); the monitor scripts read with read_text only")

    def test_only_allowlisted_modules_import_subprocess(self) -> None:
        for relative_path, tree in _source_modules():
            for module, _names, lineno in _imported_modules(tree):
                if module != "subprocess" and not module.startswith("subprocess."):
                    continue
                self.assertIn(
                    relative_path,
                    PROCESS_SPAWN_ALLOWLIST,
                    f"INVARIANT 1 (no hidden process spawn): {relative_path} line {lineno} imports "
                    f"`{module}`, but it is not an allowlisted process bridge. Preparing a handoff "
                    f"must never be able to start work. Either remove the import, or -- if this "
                    f"module really is reached only from an explicit operator command -- add "
                    f'"{relative_path}" to PROCESS_SPAWN_ALLOWLIST in {THIS_TEST} with a one-line '
                    f"reason naming the command that reaches it.",
                )

    def test_every_allowlisted_module_still_needs_its_entry(self) -> None:
        """A stale allowlist is a silently widened allowlist."""
        importing = {
            relative_path
            for relative_path, tree in _source_modules()
            for module, _names, _lineno in _imported_modules(tree)
            if module == "subprocess" or module.startswith("subprocess.")
        }
        stale = sorted(set(PROCESS_SPAWN_ALLOWLIST) - importing)
        self.assertEqual(
            stale,
            [],
            f"INVARIANT 1 (no hidden process spawn): {stale} are listed in "
            f"PROCESS_SPAWN_ALLOWLIST in {THIS_TEST} but no longer import `subprocess`. "
            f"Delete those entries so the allowlist keeps describing the real spawn surface "
            f"instead of pre-authorising a future one.",
        )

    def test_no_module_spawns_through_the_os_module(self) -> None:
        for relative_path, tree in _source_modules():
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                if not isinstance(func, ast.Attribute) or func.attr not in OS_SPAWN_FUNCTIONS:
                    continue
                if not isinstance(func.value, ast.Name) or func.value.id != "os":
                    continue
                self.fail(
                    f"INVARIANT 1 (no hidden process spawn): {relative_path} line {node.lineno} calls "
                    f"`os.{func.attr}`, which starts a process without importing `subprocess` and so "
                    f"walks around the allowlist entirely. There is no allowlist entry to add for this: "
                    f"route the call through an allowlisted bridge module using `subprocess`, or remove it.",
                )

    def test_only_allowlisted_modules_load_a_module_by_name(self) -> None:
        """`__import__("subprocess")` would satisfy no static import check."""
        for relative_path, tree in _source_modules():
            for name, lineno in _calls_to(tree, DYNAMIC_NAME_IMPORT_FUNCTIONS):
                self.assertIn(
                    relative_path,
                    DYNAMIC_NAME_IMPORT_ALLOWLIST,
                    f"INVARIANT 1 (no hidden process spawn): {relative_path} line {lineno} calls "
                    f"`{name}`, reaching a module by name. A name resolves against the interpreter "
                    f"search path, so it can reach `subprocess`, a network client, or anything else "
                    f"without tripping any static gate in {THIS_TEST}. Use a normal `import` "
                    f"statement, which the allowlists can see -- or, if the module genuinely cannot "
                    f'be imported normally, add "{relative_path}" to DYNAMIC_NAME_IMPORT_ALLOWLIST '
                    f"in {THIS_TEST} stating what confines the names it can reach.",
                )

    def test_only_allowlisted_modules_load_a_module_by_path(self) -> None:
        """A path load executes a file `_source_modules()` never parses."""
        for relative_path, tree in _source_modules():
            for name, lineno in _calls_to(tree, PATH_MODULE_LOAD_FUNCTIONS):
                self.assertIn(
                    relative_path,
                    PATH_MODULE_LOAD_ALLOWLIST,
                    f"INVARIANT 1 (no hidden process spawn): {relative_path} line {lineno} calls "
                    f"`{name}`, loading and executing a module from a filesystem path. The file it "
                    f"runs lives outside `src/`, so `_source_modules()` never parses it and it may "
                    f"`import subprocess` without tripping any static gate in {THIS_TEST}. A path is "
                    f"not safer than a name here; what makes the existing sites acceptable is that "
                    f"each confines which path it can reach. If this one does too, add "
                    f'"{relative_path}" to PATH_MODULE_LOAD_ALLOWLIST in {THIS_TEST} stating how -- '
                    f"a closed literal table, a computed managed directory, or a checked root.",
                )

    def test_every_dynamic_load_allowlist_entry_still_needs_it(self) -> None:
        """A stale allowlist is a silently widened allowlist.

        Each allowlist under its own `subTest`, so a stale name entry cannot
        mask a stale path entry: a plain loop stops at the first failing
        assertion and never reads the second allowlist at all.
        """
        for label, allowlist, functions in (
            ("DYNAMIC_NAME_IMPORT_ALLOWLIST", DYNAMIC_NAME_IMPORT_ALLOWLIST, DYNAMIC_NAME_IMPORT_FUNCTIONS),
            ("PATH_MODULE_LOAD_ALLOWLIST", PATH_MODULE_LOAD_ALLOWLIST, PATH_MODULE_LOAD_FUNCTIONS),
        ):
            with self.subTest(allowlist=label):
                loading = {
                    relative_path
                    for relative_path, tree in _source_modules()
                    if _calls_to(tree, functions)
                }
                stale = sorted(set(allowlist) - loading)
                self.assertEqual(
                    stale,
                    [],
                    f"INVARIANT 1 (no hidden process spawn): {stale} are listed in {label} in "
                    f"{THIS_TEST} but no longer load a module dynamically. Delete those entries so "
                    f"the allowlist keeps describing the real surface instead of pre-authorising a "
                    f"future one.",
                )


# --------------------------------------------------------------------------
# INVARIANT 2 -- no network client in src/
# --------------------------------------------------------------------------

# Top-level module names that give a caller a live connection. `urllib` is
# absent on purpose and handled separately below, because its two submodules
# differ: `urllib.parse` is pure string work, `urllib.request` is the client.
NETWORK_CLIENT_MODULES = frozenset(
    {
        # stdlib
        "asyncio",  # its stream and subprocess APIs are exactly the two capabilities #818 blocks
        "ftplib",
        "http",  # http.client, http.server, http.cookiejar
        "imaplib",
        "nntplib",
        "poplib",
        "smtplib",
        "socket",
        "socketserver",
        "ssl",  # only reachable meaningfully by wrapping a socket
        "telnetlib",
        "webbrowser",
        "xmlrpc",
        # third party -- also barred by the repo's zero-runtime-dependency rule,
        # listed here so the reason a reviewer sees is the safety one
        "aiohttp",
        "boto3",
        "botocore",
        "grpc",
        "httpx",
        "paramiko",
        "pycurl",
        "requests",
        "tornado",
        "twisted",
        "urllib3",
        "websocket",
        "websockets",
    }
)

# `urllib.request` is a network client module that happens to also contain one
# pure path-parsing function. `url2pathname` maps a `file://` URL onto a local
# filesystem path -- it is string manipulation and opens nothing. Importing the
# *name* is therefore fine; importing the *module* (`import urllib.request`)
# hands the file `urlopen` and is not.
PARSING_ONLY_URLLIB_REQUEST_NAMES = frozenset({"url2pathname", "pathname2url"})
PARSING_ONLY_URLLIB_REQUEST_FILES: dict[str, str] = {
    "src/workflows/visual_summary.py": "resolves screenshot `file://` references to local paths",
    "src/workflows/web_visual_qa_contracts.py": "resolves visual-QA `file://` references to local paths",
    "src/commands/setup.py": "resolves PEP 610 direct_url.json `file://` origins to local paths for update guidance",
    "src/maintenance/build_identity.py": "resolves PEP 610 direct_url.json `file://` origins to local paths so an editable install of this checkout is labelled as one",
}


# The scoped network clients in `src/`. Their whole surface is these names:
# a request object, an opener, the HTTPS handler, and the redirect handler each
# subclasses to refuse a 3xx (every one for Jev; any off the registry's host for
# the update notice). Each entry must still import from `urllib.request` (stale
# check), and only its named importer may import it.
NETWORK_CLIENT_BRIDGES: dict[str, str] = {
    "src/plugin_bundle/omh/jev_ask_client.py": (
        "omh_jev_ask -- the one opt-in bridge that POSTs typed questions to Jev with the user's own "
        "key; reached only from an explicit tool call, after the user named Jev in that turn and a "
        "route resolved; fixed route identities, TypeSafe host optionally configured through "
        "TYPESAFE_BASE_URL as an HTTPS base URL without credentials/query/fragment (plain HTTP only to a "
        "loopback/private/link-local IP literal or localhost, behind the operator's local_http_endpoint "
        "setting, sent direct and never through a proxy), OpenRouter host fixed; "
        "redirects refused, bounded both ways; "
        "documented as a scoped exception in CLAUDE.md and AGENTS.md."
    ),
    "src/tui/update_notice.py": (
        "the OMH TUI's update notice -- GETs npm's `latest` oh-my-hermes version from the one fixed host "
        "registry.npmjs.org, on a background thread, at most once a day per OMH home (cached under "
        "`<omh_home>/tui/update-check.json`); HTTPS only, a 3 s socket timeout, redirects off that host refused, the "
        "reply bounded and only its version kept; sends nothing about the person; off with "
        "OMH_TUI_UPDATE_CHECK=0, `omh theme update-check off`, or `omh update-check` stored as off. Its one other "
        "caller is the explicit installer-managed `omh update` targeting latest stable, which calls `fetch_latest` "
        "once to pick the release wheel it is about to download (`commands/setup.py:_installer_self_update_release`); "
        "documented as a scoped exception in CLAUDE.md and AGENTS.md."
    ),
    "src/commands/local_runtime_probe.py": (
        "the `omh local-setup` local LLM runtime probe -- GETs (and Ollama's `/api/show` POST) to Ollama, "
        "llama.cpp, LM Studio, vLLM or MLX on this machine, reached only from the explicit `omh local-setup` "
        "command. Discovery uses HTTP on loopback only. Explicit --check-tailnet-option NAME replaces "
        "discovery with a single anonymous HTTP(S) model list GET to the named profile Tailscale option "
        "(owner approved 2026-12-21). No redirects or proxies, a 256 KB reply cap and a "
        "short socket timeout; sends nothing about the person; documented as a scoped exception in AGENTS.md."
    ),
    "src/skills/channel_watch_toolkit/scripts/channel_watch.py": (
        "the channel watch collector -- inert package data that only a Hermes cron job runs, from a copy the person "
        "installed into `<profile>/scripts/`, on Hermes' interpreter; read-only GETs to Slack (`auth.test`, "
        "`conversations.history`; in brief mode also `users.conversations`, `conversations.members`, "
        "`conversations.replies`, `users.info`) or Discord (`/users/@me`, `/channels/{id}/messages`) with the bot token read by its "
        "one key name, never printed; redirects refused, bounded reply, a 15 s timeout; `api_base` only to a loopback "
        "host (tests), sent direct and never through a proxy. Nothing in src/ imports it; owner approved as a scoped "
        "integration 2026-11-15, documented in AGENTS.md."
    ),
    "src/skills/monitor_watch_toolkit/scripts/api_watch.py": (
        "the Notion, Linear, Jira and Sentry monitor -- inert package data that only a Hermes cron job runs, as the "
        "`--monitor-script` of a copy the person installed into `<profile>/scripts/`, on Hermes' interpreter; reads "
        "only: `GET /v1/pages/<id>` and the database query on api.notion.com, one GraphQL query on api.linear.app, "
        "`GET /rest/api/3/search/jql` on <site>.atlassian.net, `GET /api/0/organizations/<org>/issues/` on sentry.io "
        "or de.sentry.io, each host fixed in the script; the credential comes only from its environment name and is "
        "never printed or written; redirects refused, a 15 s read timeout and a 30 s reply deadline, a bounded reply; `api_base` only to a loopback "
        "host (tests), sent direct and never through a proxy; it writes nothing. Nothing in src/ imports it "
        "(test_core_never_imports_the_monitor_watch_toolkit); the same class of scoped integration the owner approved "
        "for the PR watch scripts on 2026-11-23, documented in AGENTS.md."
    ),
}
# `ProxyHandler` is imported only to pass an empty mapping, which turns proxies
# off for the Jev local plain-HTTP endpoint (and the collector's loopback test base) so no proxy reads the key in clear.
NETWORK_CLIENT_BRIDGE_URLLIB_NAMES = frozenset(
    {"Request", "build_opener", "HTTPSHandler", "HTTPRedirectHandler", "ProxyHandler"}
)
NETWORK_CLIENT_BRIDGE_IMPORTERS: dict[str, frozenset[str]] = {
    "src/plugin_bundle/omh/jev_ask_client.py": frozenset({"src/plugin_bundle/omh/tools/jev_ask_tool.py"}),
    "src/tui/update_notice.py": frozenset({"src/tui/app.py", "src/commands/setup.py"}),
    "src/commands/local_runtime_probe.py": frozenset({"src/commands/local_setup.py"}),
    "src/skills/channel_watch_toolkit/scripts/channel_watch.py": frozenset(),
    "src/skills/monitor_watch_toolkit/scripts/api_watch.py": frozenset(),
}


@dataclass(frozen=True)
class HermesScriptPolicy:
    """Everything one Hermes-interpreter script may import and reach: a closed list, measured from the script.

    `modules` are its only `import X` statements, each with the only
    attributes it may use on `X`; the module name may appear nowhere else
    (not passed, not given to `getattr` or `vars`). `from_imports` are its
    only `from M import name` pairs, Hermes' and the standard library's
    alike; such a name is called or passed, never read through. `getattr`
    may read only `getattr_names`, as a literal, off an object the script
    made itself.

    `slots` pins where an imported name may go: only as the value of one
    keyword of one constructor (`connect` only as `AttachApi(dial=...)`).
    `attach` is `(factory, constructor, grant)`: the script builds exactly
    one `constructor(...)`, inside the module-level function `factory`, which
    returns it (or None), and its `grant=` is the function `grant` defined in
    `factory`. `dial` is `(attribute, grant)`: the dialling callable is called
    on an object that traces, by name, to a `factory()` result, with a url
    that traces to the first element of `grant()` called on such an object,
    and with every keyword in `dial_pinned` given exactly that literal. A
    `_`-prefixed attribute is read only on `self` inside a method of a class
    the script defines (no `self` is bound anywhere else), or as one of
    `private_attributes`, each with its reason. `os.environ` is read freely
    and copied with `dict(...)`, set or removed only under `environ_key`, and
    otherwise only emptied of the names a `for` over the module constant
    `environ_removals[0]` walks, whose one binding anywhere is a module-level
    assignment of the literal tuple `environ_removals[1]`.
    """

    modules: dict[str, frozenset[str]]
    from_imports: dict[str, frozenset[str]]
    getattr_names: frozenset[str]
    slots: dict[str, tuple[str, str]]
    attach: tuple[str, str, str]
    dial: tuple[str, str]
    dial_pinned: dict[str, object]
    private_attributes: dict[str, str]
    environ_key: str
    environ_removals: tuple[str, tuple[str, ...]]
    reason: str


# Not core omh: scripts that run on Hermes' own interpreter, as a child the OMH TUI spawns by path, and that no
# module in `src/` imports. The owner approved the one listed here (2026-10-23, PR #2249) as "asyncio + websockets
# only, loopback to the user's own gateway": it reaches the gateway through the Hermes functions listed below and
# dials one WebSocket with `websockets.asyncio.client.connect`, to the URL the gateway's grant names; the asyncio it
# uses is an event loop and nothing that opens a connection or a process. `_hermes_script_violations` holds it to
# this closed allow list of imports, attributes and names, which blocks the realistic drift of a later edit calling
# another Hermes, network or subprocess helper. One `AttachApi(...)` is built, in `attach_api()` with its own
# `grant`; `connect` goes only into its `dial=`; `.dial` is called only on the `attach_api()` result, with the url
# that object's `grant()` returned and `proxy=None`; no private attribute of anything but a method's own `self` is
# read; `type` is not used outside annotations; and `os.environ` changes only as the `TERMINAL_CWD` set-and-restore
# and the removal of `LAUNCH_POLICY_ENV`, pinned to its literal tuple and bound nowhere else. It is not a
# sandbox: an allowed Hermes function called with other arguments is not caught, and the url dialled is whatever
# Hermes' grant returns; the gate does not check that destination.
HERMES_INTERPRETER_SCRIPTS: dict[str, HermesScriptPolicy] = {
    "src/tui/attach/gateway_attach.py": HermesScriptPolicy(
        modules={
            "asyncio": frozenset({
                "AbstractEventLoop", "FIRST_COMPLETED", "Queue", "create_task", "get_running_loop", "run", "sleep",
                "wait",
            }),
            "base64": frozenset({"b64encode"}),
            "json": frozenset({"dumps", "loads"}),
            # read: the TUI's stdin by descriptor (#2327); name: Windows takes Hermes' `attach_gateway` (#3059)
            "os": frozenset({"environ", "getcwd", "name", "read"}),
            "signal": frozenset({"SIGTERM"}),
            "sys": frozenset({"exit", "stderr", "stdin", "stdout"}),
            "threading": frozenset({"Thread"}),
            "uuid": frozenset({"uuid4"}),
        },
        from_imports={
            "__future__": frozenset({"annotations"}),
            "collections.abc": frozenset({"Callable", "Iterable", "Mapping"}),
            "dataclasses": frozenset({"dataclass", "field"}),
            "pathlib": frozenset({"Path"}),
            "typing": frozenset({"Any"}),
            "websockets.asyncio.client": frozenset({"connect"}),
            "websockets.exceptions": frozenset({"WebSocketException"}),
            "hermes_bootstrap": frozenset({"harden_import_path"}),
            "hermes_constants": frozenset({"get_hermes_home"}),
            "hermes_cli.gateway_client": frozenset({"GATEWAY_WS_PROTOCOL", "gateway_ws_target"}),
            "hermes_cli.gateway_runtime": frozenset({"attachable", "control_home_for", "ensure_gateway_runtime"}),
            "hermes_cli.gateway_runtime_discovery": frozenset({"connect_private"}),
            "hermes_cli.gateway_runtime_attach": frozenset({"TicketUnavailable", "attach_gateway"}),
            "hermes_cli.cli_terminal_input": frozenset({"_resolve_attachment_path", "_split_path_input"}),
            "hermes_cli.clipboard": frozenset({"save_clipboard_image"}),
            "gateway.platforms.base": frozenset({"get_image_cache_dir"}),
            "tui_gateway.entry": frozenset({"main"}),
        },
        getattr_names=frozenset({"detail", "reason_code", "state"}),  # an ensure receipt's fields
        slots={"connect": ("AttachApi", "dial")},
        attach=("attach_api", "AttachApi", "grant"),
        dial=("dial", "grant"),
        # Hermes' own client dials with `proxy=None` (`hermes_cli/gateway_client.py`): without it websockets sends
        # the session-ticket upgrade through HTTP(S)_PROXY.
        # `ping_interval=None`: Hermes keeps no keepalive ping on loopback (`hermes_cli/web_server.py`), since a busy
        # gateway answers it late and websockets' default then closes a connection whose turn still runs. A liveness
        # policy rather than a safety one, pinned here because this is where the dial's keywords are held.
        dial_pinned={"proxy": None, "ping_interval": None},
        private_attributes={},  # it reads no private attribute of anything but itself
        environ_key="TERMINAL_CWD",  # set for Hermes' path helper and restored (`HermesFiles.image`)
        # What Hermes' own bootstrap removes before it may start a gateway (`ui-tui/scripts/gateway_bootstrap.py`).
        # Pinned: a name added here (HERMES_HOME, PATH) would change which gateway, or which tools, the child gets.
        environ_removals=("LAUNCH_POLICY_ENV", (
            "HERMES_MODEL", "HERMES_INFERENCE_MODEL", "HERMES_TUI_PROVIDER", "HERMES_INFERENCE_PROVIDER",
            "HERMES_TUI_TOOLSETS", "HERMES_TUI_SKILLS", "HERMES_CWD", "TERMINAL_CWD", "HERMES_YOLO",
            "HERMES_ACCEPT_HOOKS", "HERMES_TUI_CHECKPOINTS", "HERMES_TUI_PASS_SESSION_ID", "HERMES_KANBAN_BOARD",
            "HERMES_TUI_CLIENT_ENV",
        )),
        reason=(
            "the OMH TUI's gateway child (docs/OMH-TUI-BOUNDARY.md; AGENTS.md, the OMH TUI bullet). On a Hermes that has the shared-gateway "
            "attach API it does what Hermes' own Ink TUI does: Hermes' `ensure_gateway_runtime` finds the "
            "profile's gateway or starts one, Hermes' `connect_private` mints a session ticket over the home's "
            "private control socket (on Windows, where that socket is not a Unix-domain one, Hermes' `attach_gateway` "
            "does both, as Hermes' own Ink bootstrap does), and `websockets.asyncio.client.connect` dials the WebSocket URL "
            "`gateway_ws_target` builds from that grant. It relays what the TUI sends and what the gateway sends back."
        ),
    ),
}
# Reached through any object: connection, server, resolver and subprocess factories, and a socket's own verbs.
HERMES_SCRIPT_FORBIDDEN_ATTRIBUTES = frozenset({
    "open_connection", "open_unix_connection", "start_server", "start_unix_server", "create_subprocess_exec",
    "create_subprocess_shell", "create_connection", "create_unix_connection", "create_server", "create_unix_server",
    "create_datagram_endpoint", "subprocess_exec", "subprocess_shell", "connect_accepted_socket", "getaddrinfo",
    "getnameinfo", "run_in_executor", "connect", "connect_ex", "bind", "listen", "accept", "sendto", "sendmsg",
    "subprocess", "Popen", "socket", "_socket", "system", "popen",
})
HERMES_SCRIPT_FORBIDDEN_ATTRIBUTE_PREFIXES = ("sock_", "__")
# Reflection that reaches a module or an object's namespace without naming the attribute.
HERMES_SCRIPT_FORBIDDEN_NAMES = frozenset({
    "vars", "globals", "locals", "setattr", "delattr", "__import__", "eval", "exec", "compile", "__builtins__",
    "breakpoint", "type",
})
HERMES_SCRIPT_GETATTR_NAMES = frozenset({"getattr", "hasattr"})


def _hermes_script_violations(tree: ast.Module, policy: HermesScriptPolicy) -> list[str]:
    """Every way `tree` steps outside `policy`'s allow list, one line each; [] when it stays inside it.

    A static check of names and of a few name flows (the dial slot, the grant's url, the environment's writes),
    not a sandbox: what an allowed Hermes function is given, and where the grant's url points, are beyond it.
    """
    problems: list[str] = []
    parents = {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    # `type[...]` in an annotation is never evaluated (the script has `from __future__ import annotations`).
    roots = [getattr(node, field) for node in ast.walk(tree) for field in ("annotation", "returns")
             if isinstance(node, (ast.AnnAssign, ast.arg, *_FUNCTIONS)) and getattr(node, field, None) is not None]
    annotations = {id(part) for root in roots for part in ast.walk(root)}
    if not any(isinstance(node, ast.ImportFrom) and node.module == "__future__" for node in tree.body):
        annotations = set()
    module_names: set[str] = set()
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in policy.modules and alias.asname in (None, alias.name):
                    module_names.add(alias.name)
                else:
                    problems.append(f"line {node.lineno}: `import {alias.name}`")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            allowed = policy.from_imports.get(module, frozenset()) if not node.level else frozenset()
            for alias in node.names:
                if alias.name in allowed:
                    imported.add(alias.asname or alias.name)
                else:
                    problems.append(f"line {node.lineno}: `from {'.' * node.level}{module} import {alias.name}`")
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            if node.attr in HERMES_SCRIPT_FORBIDDEN_ATTRIBUTES or node.attr.startswith(HERMES_SCRIPT_FORBIDDEN_ATTRIBUTE_PREFIXES):
                problems.append(f"line {node.lineno}: `.{node.attr}`")
            if isinstance(node.value, ast.Name) and node.value.id in imported:
                problems.append(f"line {node.lineno}: `{node.value.id}.{node.attr}` reads through an imported name")
            private = node.attr.startswith("_") and not node.attr.startswith("__")
            on_self = isinstance(node.value, ast.Name) and node.value.id == "self" and _in_own_method(node, parents)
            if private and not on_self and node.attr not in policy.private_attributes:
                problems.append(f"line {node.lineno}: `.{node.attr}`, a private attribute of something not `self`")
        elif isinstance(node, ast.arg) and node.arg == "self" and not _is_method_self(node, parents):
            problems.append(f"line {node.lineno}: `self` bound by something not a method of a class the script defines")
        elif isinstance(node, ast.Name):
            parent = parents.get(id(node))
            if node.id == "self" and not isinstance(node.ctx, ast.Load):
                problems.append(f"line {node.lineno}: `self` assigned or deleted")
            if node.id in module_names:
                through = isinstance(parent, ast.Attribute) and parent.value is node
                if not through or parent.attr not in policy.modules[node.id]:
                    used = f"{node.id}.{parent.attr}" if through else f"`{node.id}` as a value"
                    problems.append(f"line {node.lineno}: {used}")
            elif node.id in HERMES_SCRIPT_FORBIDDEN_NAMES and not (node.id == "type" and id(node) in annotations):
                problems.append(f"line {node.lineno}: `{node.id}`")
            elif node.id in HERMES_SCRIPT_GETATTR_NAMES:
                problems.extend(_getattr_problems(node, parent, module_names | imported, policy))
    problems.extend(_slot_problems(tree, parents, policy))
    problems.extend(_attach_problems(tree, parents, policy))
    problems.extend(_dial_problems(tree, parents, policy))
    problems.extend(_environ_problems(tree, parents, policy))
    return problems


def _enclosing(node: ast.AST, parents: dict[int, ast.AST], kinds: tuple[type, ...]) -> ast.AST | None:
    """The nearest ancestor of `node` of one of `kinds`, or None."""
    current = parents.get(id(node))
    while current is not None and not isinstance(current, kinds):
        current = parents.get(id(current))
    return current


_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _is_method_self(argument: ast.arg, parents: dict[int, ast.AST]) -> bool:
    """`self` as the first parameter of a function defined directly in a class the script defines."""
    arguments = parents.get(id(argument))
    function = parents.get(id(arguments))
    return (isinstance(function, _FUNCTIONS) and isinstance(parents.get(id(function)), ast.ClassDef)
            and bool(function.args.args) and function.args.args[0] is argument and not function.args.posonlyargs)


def _in_own_method(node: ast.AST, parents: dict[int, ast.AST]) -> bool:
    """Whether the `self` at `node` is a method's own: the nearest enclosing function or lambda binding `self`
    is a method of a class the script defines (nested functions and lambdas in it see that `self`)."""
    scope = _enclosing(node, parents, (*_FUNCTIONS, ast.Lambda))
    while scope is not None:
        for argument in (*scope.args.posonlyargs, *scope.args.args, *scope.args.kwonlyargs):
            if argument.arg == "self":
                return _is_method_self(argument, parents)
        scope = _enclosing(scope, parents, (*_FUNCTIONS, ast.Lambda))
    return False


def _slot_problems(tree: ast.Module, parents: dict[int, ast.AST], policy: HermesScriptPolicy) -> list[str]:
    """A slotted name appears only as its keyword's value in its constructor, and that keyword takes only it."""
    problems: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in policy.slots:
            constructor, keyword = policy.slots[node.id]
            slot = parents.get(id(node))
            call = parents.get(id(slot))
            if not (isinstance(slot, ast.keyword) and slot.arg == keyword and slot.value is node
                    and isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == constructor):
                problems.append(f"line {node.lineno}: `{node.id}` used other than as `{constructor}({keyword}=...)`")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            for name, (constructor, keyword) in policy.slots.items():
                for given in node.keywords:
                    if node.func.id == constructor and given.arg == keyword and not (
                            isinstance(given.value, ast.Name) and given.value.id == name):
                        problems.append(f"line {node.lineno}: `{constructor}({keyword}=...)` given something but `{name}`")
    return problems


def _attach_problems(tree: ast.Module, parents: dict[int, ast.AST], policy: HermesScriptPolicy) -> list[str]:
    """At most one `constructor(...)`, in the module-level `factory`, built with `grant=` that factory's own `grant`."""
    factory, constructor, grant = policy.attach
    problems: list[str] = []
    built = [node for node in ast.walk(tree)
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == constructor]
    for call in built[1:]:
        problems.append(f"line {call.lineno}: a second `{constructor}(...)`; the script builds one, in `{factory}`")
    for call in built[:1]:
        home = _enclosing(call, parents, _FUNCTIONS)
        if not (isinstance(home, _FUNCTIONS) and home.name == factory and parents.get(id(home)) is tree):
            problems.append(f"line {call.lineno}: `{constructor}(...)` built outside the module-level `{factory}`")
            continue
        given = next((keyword.value for keyword in call.keywords if keyword.arg == "grant"), None)
        nested = [node for node in home.body if isinstance(node, _FUNCTIONS) and node.name == grant]
        if not (isinstance(given, ast.Name) and given.id == grant and len(nested) == 1):
            problems.append(f"line {call.lineno}: `{constructor}(grant=...)` given something but `{factory}`'s own `{grant}`")
    rebound = [node for node in ast.walk(tree) if isinstance(node, ast.Name) and node.id in (factory, grant)
               and not isinstance(node.ctx, ast.Load) and not _is_field_declaration(node, parents)]
    problems.extend(f"line {node.lineno}: `{node.id}` assigned" for node in rebound)
    return problems


def _is_field_declaration(node: ast.Name, parents: dict[int, ast.AST]) -> bool:
    """`name: Type` in a class body with no value: a dataclass field, which binds no name in any function."""
    declared = parents.get(id(node))
    return (isinstance(declared, ast.AnnAssign) and declared.target is node and declared.value is None
            and isinstance(parents.get(id(declared)), ast.ClassDef))


def _dial_problems(tree: ast.Module, parents: dict[int, ast.AST], policy: HermesScriptPolicy) -> list[str]:
    """The dialling callable is called only on the attach object, with the url its grant returned, and the pins."""
    attribute, grant = policy.dial
    problems: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute) or node.attr != attribute:
            continue
        call = parents.get(id(node))
        if not isinstance(call, ast.Call) or call.func is not node or not call.args or not isinstance(call.args[0], ast.Name):
            problems.append(f"line {node.lineno}: `.{attribute}` used other than as `.{attribute}(url, ...)`")
            continue
        scope = _enclosing(node, parents, _FUNCTIONS)
        if not (isinstance(node.value, ast.Name)
                and _traces(tree, parents, scope, node.value.id, lambda store: _built_by_factory(store, tree, parents, policy), 3)):
            problems.append(f"line {node.lineno}: `.{attribute}` on something that is not the `{policy.attach[0]}()` result")
        if not _traces(tree, parents, scope, call.args[0].id, lambda store: _unpacked_from_grant(store, tree, parents, policy), 3):
            problems.append(f"line {node.lineno}: `.{attribute}({call.args[0].id})`, a url no `{grant}()` returned")
        given = {keyword.arg: keyword.value for keyword in call.keywords}
        for name, value in policy.dial_pinned.items():
            pinned = given.get(name)
            if not (isinstance(pinned, ast.Constant) and pinned.value is value):
                problems.append(f"line {node.lineno}: `.{attribute}(...)` without `{name}={value!r}`")
    return problems


def _traces(tree: ast.Module, parents: dict[int, ast.AST], scope: ast.AST | None, name: str,
            accepts: Callable[[ast.Name], bool], depth: int) -> bool:
    """Whether `name` in `scope` only ever holds a value `accepts` admits: every store of it there is admitted, or it
    is a parameter (never stored to) that every caller of `scope` fills, by name, with such a value. Never a
    module-level name; at most `depth` function boundaries."""
    if scope is None or depth == 0:
        return False
    stores = [node for node in ast.walk(scope) if isinstance(node, ast.Name) and node.id == name
              and not isinstance(node.ctx, ast.Load)]
    parameters = [argument.arg for argument in (*scope.args.posonlyargs, *scope.args.args)]
    if stores:
        return name not in parameters and all(accepts(store) for store in stores)
    if name not in parameters:
        return False
    position = parameters.index(name)
    references = [node for node in ast.walk(tree) if isinstance(node, ast.Name) and node.id == scope.name]
    if not references:
        return False
    for reference in references:
        call = parents.get(id(reference))
        if not isinstance(call, ast.Call) or call.func is not reference or len(call.args) <= position:
            return False
        given = call.args[position]
        if not isinstance(given, ast.Name):
            return False
        if not _traces(tree, parents, _enclosing(call, parents, _FUNCTIONS), given.id, accepts, depth - 1):
            return False
    return True


def _built_by_factory(store: ast.Name, tree: ast.Module, parents: dict[int, ast.AST], policy: HermesScriptPolicy) -> bool:
    """`name = factory()`, where the module-level `factory` returns only its one `constructor(...)`, or None."""
    factory, constructor, _grant = policy.attach
    assign = parents.get(id(store))
    if not (isinstance(assign, ast.Assign) and assign.targets == [store] and isinstance(assign.value, ast.Call)
            and isinstance(assign.value.func, ast.Name) and assign.value.func.id == factory
            and not assign.value.args and not assign.value.keywords):
        return False
    homes = [node for node in tree.body if isinstance(node, _FUNCTIONS) and node.name == factory]
    if len(homes) != 1:
        return False
    returns = [node for node in ast.walk(homes[0]) if isinstance(node, ast.Return)
               and _enclosing(node, parents, _FUNCTIONS) is homes[0]]
    built = [node for node in returns if isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name)
             and node.value.func.id == constructor]
    rest = [node for node in returns if node not in built]
    return len(built) == 1 and all(isinstance(node.value, ast.Constant) and node.value.value is None for node in rest)


def _unpacked_from_grant(store: ast.Name, tree: ast.Module, parents: dict[int, ast.AST], policy: HermesScriptPolicy) -> bool:
    """`name, ... = <api>.grant()`: the first element of a tuple target of `grant()` called on the attach object."""
    _attribute, grant = policy.dial
    target = parents.get(id(store))
    assign = parents.get(id(target))
    if not (isinstance(target, ast.Tuple) and target.elts and target.elts[0] is store and isinstance(assign, ast.Assign)):
        return False
    value = assign.value
    if not (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr == grant
            and not value.args and not value.keywords and isinstance(value.func.value, ast.Name)):
        return False
    scope = _enclosing(assign, parents, _FUNCTIONS)
    receiver = value.func.value.id
    return _traces(tree, parents, scope, receiver, lambda found: _built_by_factory(found, tree, parents, policy), 3)


def _environ_problems(tree: ast.Module, parents: dict[int, ast.AST], policy: HermesScriptPolicy) -> list[str]:
    """`os.environ` is read, copied, set or removed under `environ_key`, or emptied of `environ_removals`; no more."""
    problems: list[str] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Attribute) and node.attr == "environ" and isinstance(node.value, ast.Name)
                and node.value.id == "os"):
            continue
        use = parents.get(id(node))
        if isinstance(use, ast.Subscript) and use.value is node:
            keyed = isinstance(use.slice, ast.Constant) and use.slice.value == policy.environ_key
            if isinstance(use.ctx, ast.Load) or (isinstance(use.ctx, ast.Store) and keyed):
                continue
            problems.append(f"line {node.lineno}: `os.environ[{ast.unparse(use.slice)}]` written or deleted")
        elif isinstance(use, ast.Attribute) and use.value is node:
            call = parents.get(id(use))
            if not isinstance(call, ast.Call) or call.func is not use:
                problems.append(f"line {node.lineno}: `os.environ.{use.attr}` used other than called")
            elif use.attr == "get":
                continue
            elif use.attr == "pop" and call.args and _removable(call.args[0], parents, policy):
                continue
            else:
                problems.append(f"line {node.lineno}: `os.environ.{use.attr}(...)`")
        elif not (isinstance(use, ast.Call) and isinstance(use.func, ast.Name) and use.func.id == "dict"
                  and use.args == [node] and not use.keywords):
            problems.append(f"line {node.lineno}: `os.environ` as a value other than `dict(os.environ)`")
    constant, pinned = policy.environ_removals
    stores = [node for node in ast.walk(tree) if _binds(node, constant)]
    for store in stores:
        assign = parents.get(id(store))
        literal = isinstance(assign, ast.Assign) and assign.targets == [store] and parents.get(id(assign)) is tree
        if not (literal and len(stores) == 1 and _literal_strings(assign.value) == pinned):
            problems.append(f"line {store.lineno}: `{constant}` bound other than once, at module level, "
                            f"as the pinned literal tuple")
    return problems


def _binds(node: ast.AST, name: str) -> bool:
    """`node` binds `name` in its scope: an assignment, loop, `with` or comprehension target, a parameter, an
    `except ... as`, an import alias, a `def` or `class`, or a `match` capture. A loop over `name` then reads the
    module-level binding, since no other scope has one of its own."""
    if isinstance(node, ast.Name):
        return node.id == name and not isinstance(node.ctx, ast.Load)
    if isinstance(node, ast.arg):
        return node.arg == name
    if isinstance(node, ast.alias):
        return (node.asname or node.name.partition(".")[0]) == name
    if isinstance(node, ast.MatchMapping):
        return node.rest == name
    if isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar, *_FUNCTIONS, ast.ClassDef)):
        return getattr(node, "name", None) == name
    return False


def _literal_strings(value: ast.AST) -> tuple[str, ...] | None:
    """A tuple display of string literals, as a tuple; None for anything else (a concatenation, a name, a list)."""
    if not isinstance(value, ast.Tuple) or not all(isinstance(item, ast.Constant) and isinstance(item.value, str)
                                                    for item in value.elts):
        return None
    return tuple(item.value for item in value.elts)


def _removable(key: ast.AST, parents: dict[int, ast.AST], policy: HermesScriptPolicy) -> bool:
    """A key `os.environ.pop` may take: `environ_key`, or the target of a `for` over `environ_removals`."""
    if isinstance(key, ast.Constant):
        return key.value == policy.environ_key
    if not isinstance(key, ast.Name):
        return False
    loop = _enclosing(key, parents, (ast.For,))
    if not (isinstance(loop, ast.For) and isinstance(loop.target, ast.Name) and loop.target.id == key.id
            and isinstance(loop.iter, ast.Name) and loop.iter.id == policy.environ_removals[0]):
        return False
    rebound = [node for statement in loop.body for node in ast.walk(statement)
               if isinstance(node, ast.Name) and node.id == key.id and not isinstance(node.ctx, ast.Load)]
    return not rebound  # the loop's own name, never rebound inside it


def _getattr_problems(node: ast.Name, parent: ast.AST | None, bound: set[str], policy: HermesScriptPolicy) -> list[str]:
    """A `getattr` reads only a listed literal name off an object the script made, never a module or an import."""
    if not isinstance(parent, ast.Call) or parent.func is not node or len(parent.args) < 2:
        return [f"line {node.lineno}: `{node.id}` used other than as `{node.id}(object, 'name')`"]
    target, name = parent.args[0], parent.args[1]
    if not isinstance(name, ast.Constant) or name.value not in policy.getattr_names:
        return [f"line {node.lineno}: `{node.id}` of {ast.unparse(name)}, not one of {sorted(policy.getattr_names)}"]
    if not isinstance(target, ast.Name) or target.id in bound:
        return [f"line {node.lineno}: `{node.id}` on {ast.unparse(target)}, not on an object the script made"]
    return []


def _module_stem(relative_path: str) -> str:
    return relative_path.rsplit("/", 1)[-1].removesuffix(".py")


def _imports_module_named(tree: ast.Module, stem: str) -> bool:
    """Whether a tree imports a module whose last dotted part is *stem*, at any scope and level."""
    return stem in _ast_import_index(tree).all_stems


class NoNetworkClientInSource(unittest.TestCase):
    """INVARIANT 2 (GENUINE NEW COVERAGE): core omh cannot open a connection.

    "Core `omh` code makes no LLM, API, or network calls" is the first sentence
    of the repo's own description, and until now the only thing standing behind
    it was that nobody had added a client. The zero-dependency rule blocks
    `requests`; it does nothing about `socket` or `urllib.request`, both of
    which are stdlib and both of which would install a working client.

    Decided by AST import nodes, which is what separates a client from a
    detector. `src/workflows/plugin_risk_audit.py` contains the regex
    `\\b(?:axios|httpx|requests|urllib...)` -- that is one `ast.Constant`
    holding a pattern used to *audit third-party plugins for* network calls. It
    is the opposite of a violation, and a text search would have flagged it.
    """

    def test_no_module_imports_a_network_client(self) -> None:
        for relative_path, tree in _source_modules():
            for module, _names, lineno in _imported_modules(tree):
                if not module:
                    continue
                top = module.split(".")[0]
                if top not in NETWORK_CLIENT_MODULES:
                    continue
                if relative_path == "src/tui/proofread.py" and module in {"http.client", "socket"}:
                    continue  # explicit local-proofreader grant; pinned below, never core transport
                if relative_path in HERMES_INTERPRETER_SCRIPTS:
                    continue  # runs on Hermes' interpreter only; `_hermes_script_violations` holds it to its names
                self.fail(
                    f"INVARIANT 2 (no network client in src/): {relative_path} line {lineno} imports "
                    f"`{module}`. Core omh makes no network calls -- that is the product boundary, not "
                    f"a style preference, and it is what lets omh claim it never acts on the user's "
                    f"behalf. Remove the import. If a genuinely offline use of this module exists "
                    f"(as `url2pathname` is for `urllib.request`), add it to "
                    f"NETWORK_CLIENT_MODULES' documented exceptions in {THIS_TEST} and say why it "
                    f"cannot open a connection.",
                )

    def test_local_proofreader_import_surface_and_owner(self) -> None:
        modules = dict(_source_modules())
        path = "src/tui/proofread.py"
        imports = {module for module, _names, _lineno in _imported_modules(modules[path])
                   if module and module.split(".")[0] in NETWORK_CLIENT_MODULES}
        self.assertEqual(imports, {"http.client", "socket"})
        self.assertEqual({p for p, tree in modules.items()
                          if p != path and _imports_module_named(tree, _module_stem(path))}, {"src/tui/app.py"})

    def test_next_prompt_suggestion_is_stdlib_only_and_never_submits(self) -> None:
        """The opt-in next-prompt suggestion (`docs/IMPLEMENTATION-BOUNDARIES.md`): its contract opens no
        connection and imports nothing beyond its own stdlib list, and the TUI's fill puts the text in the composer
        only; sending it stays the person's Enter."""
        modules = dict(_source_modules())
        path = "src/plugin_bundle/omh/next_prompt.py"
        imports = {module for module, _names, _lineno in _imported_modules(modules[path]) if module}
        self.assertEqual(imports, {"__future__", "collections.abc", "json", "pathlib", "unicodedata"})
        app = modules["src/tui/app.py"]
        fill = next(node for node in ast.walk(app) if isinstance(node, ast.FunctionDef)
                    and node.name == "_fill_suggestion")
        called = {node.func.attr for node in ast.walk(fill)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
        self.assertEqual(called, {"_live_suggestion", "replace"}, "the fill only fills the composer")
        # Right's fill (`_edit`), the turn end that arms it and the state read behind it send nothing either.
        for name in ("_edit", "_arm_suggestion", "_state_suggestion"):
            function = next(node for node in ast.walk(app) if isinstance(node, ast.FunctionDef) and node.name == name)
            calls = {node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                     for node in ast.walk(function) if isinstance(node, ast.Call)}
            self.assertEqual({call for call in calls if "submit" in call or "send" in call}, set(), name)
        # Only `llm_hooks` takes the instruction, and its one reader gates it on the saved mode, never a terminal's env.
        takers = {p for p, tree in modules.items() for node in ast.walk(tree)
                  if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[-1] == "next_prompt"
                  and any(alias.name == "INSTRUCTION" for alias in node.names)}
        self.assertEqual(takers, {"src/plugin_bundle/omh/hooks/llm_hooks.py"})
        hooks = modules["src/plugin_bundle/omh/hooks/llm_hooks.py"]
        readers = {node.name for node in ast.walk(hooks) if isinstance(node, ast.FunctionDef)
                   and any(isinstance(n, ast.Name) and n.id == "INSTRUCTION" for n in ast.walk(node))}
        self.assertEqual(readers, {"_next_prompt_instruction"})
        reader = next(node for node in ast.walk(hooks)
                      if isinstance(node, ast.FunctionDef) and node.name == "_next_prompt_instruction")
        names = {n.id for n in ast.walk(reader) if isinstance(n, ast.Name)}
        self.assertIn("saved_mode", names)
        self.assertNotIn("suggest_mode", names)
        # omher's bridge (phase 2) reads the same contract, never the instruction, and still submits from one place.
        bridge = (REPO_ROOT / "apps" / "omher" / "bridge" / "omher_bridge.py").read_text(encoding="utf-8")
        self.assertIn("from omh.plugin_bundle.omh import next_prompt", bridge)
        self.assertNotIn(".INSTRUCTION", bridge)
        self.assertEqual(bridge.count("prompt.submit"), 1)

    def test_desktop_dag_event_import_surface_and_owner(self) -> None:
        """The `dag.changed` event: one in-process call into Hermes' plugin event API, owned by `omh_dag` alone.

        `docs/IMPLEMENTATION-BOUNDARIES.md` (Desktop pane run events) states it. Hermes, not OMH, delivers the
        event to the Desktop windows attached to its own process; OMH opens no connection for it.
        """
        modules = dict(_source_modules())
        path = "src/plugin_bundle/omh/desktop_events.py"
        callers = {(p, names) for p, tree in modules.items()
                   for module, names, _lineno in _imported_modules(tree) if module == "hermes_cli.plugin_events"}
        self.assertEqual(callers, {(path, ("broadcast_plugin_event",))})
        # `sys` is read for `sys.modules` alone: the call is made only where Hermes' gateway server is loaded.
        self.assertEqual({module for module, _names, _lineno in _imported_modules(modules[path])},
                         {"__future__", "logging", "sys", "hermes_cli.plugin_events"})
        owner = "src/plugin_bundle/omh/tools/dag_tool.py"
        self.assertEqual({p for p, tree in modules.items()
                          if p != path and _imports_module_named(tree, _module_stem(path))},
                         {owner})
        sends = [call for call in ast.walk(modules[owner]) if isinstance(call, ast.Call)
                 and isinstance(call.func, ast.Name) and call.func.id == "send_dag_changed"]
        self.assertEqual(len(sends), 1, "the tool sends from one place: after the call that wrote the record")

    def test_urllib_request_is_imported_only_for_path_parsing(self) -> None:
        for relative_path, tree in _source_modules():
            for module, names, lineno in _imported_modules(tree):
                if module != "urllib.request" and not module.startswith("urllib.request."):
                    continue
                if relative_path in NETWORK_CLIENT_BRIDGES:
                    extra = sorted(set(names) - NETWORK_CLIENT_BRIDGE_URLLIB_NAMES)
                    self.assertTrue(names, f"{relative_path} line {lineno} binds the whole `urllib.request` module")
                    self.assertEqual(
                        extra,
                        [],
                        f"INVARIANT 2: the network client bridge {relative_path} imports {extra} from "
                        f"`urllib.request`; its surface is {sorted(NETWORK_CLIENT_BRIDGE_URLLIB_NAMES)}.",
                    )
                    continue
                self.assertTrue(
                    names,
                    f"INVARIANT 2 (no network client in src/): {relative_path} line {lineno} does "
                    f"`import {module}`, which binds the whole client module and with it `urlopen`. "
                    f"Import only the path-parsing name you need "
                    f"(`from urllib.request import url2pathname`), or drop the import.",
                )
                self.assertIn(
                    relative_path,
                    PARSING_ONLY_URLLIB_REQUEST_FILES,
                    f"INVARIANT 2 (no network client in src/): {relative_path} line {lineno} imports "
                    f"from `urllib.request`, which is a network client module. Only files listed in "
                    f"PARSING_ONLY_URLLIB_REQUEST_FILES in {THIS_TEST} may do so, and only for the "
                    f"pure path-parsing names. Add the file with a reason, or remove the import.",
                )
                forbidden = sorted(set(names) - PARSING_ONLY_URLLIB_REQUEST_NAMES)
                self.assertEqual(
                    forbidden,
                    [],
                    f"INVARIANT 2 (no network client in src/): {relative_path} line {lineno} imports "
                    f"{forbidden} from `urllib.request`. Only "
                    f"{sorted(PARSING_ONLY_URLLIB_REQUEST_NAMES)} are path parsing; everything else in "
                    f"that module opens a connection. Remove the name.",
                )

    def test_the_parsing_only_exception_list_is_not_stale(self) -> None:
        importing = {
            relative_path
            for relative_path, tree in _source_modules()
            for module, _names, _lineno in _imported_modules(tree)
            if module == "urllib.request" or module.startswith("urllib.request.")
        }
        stale = sorted(set(PARSING_ONLY_URLLIB_REQUEST_FILES) - importing)
        self.assertEqual(
            stale,
            [],
            f"INVARIANT 2 (no network client in src/): {stale} no longer import from `urllib.request`. "
            f"Delete the entries from PARSING_ONLY_URLLIB_REQUEST_FILES in {THIS_TEST} rather than "
            f"leaving standing permission behind.",
        )


    def test_the_network_client_bridge_list_is_not_stale(self) -> None:
        importing = {
            relative_path
            for relative_path, tree in _source_modules()
            for module, _names, _lineno in _imported_modules(tree)
            if module == "urllib.request"
        }
        stale = sorted(set(NETWORK_CLIENT_BRIDGES) - importing)
        self.assertEqual(
            stale,
            [],
            f"INVARIANT 2: {stale} are listed in NETWORK_CLIENT_BRIDGES in {THIS_TEST} but no longer "
            f"import a client. Delete the entries rather than leaving standing permission behind.",
        )
        self.assertEqual(set(NETWORK_CLIENT_BRIDGES), set(NETWORK_CLIENT_BRIDGE_IMPORTERS))

    def test_a_network_client_bridge_has_only_its_named_importer(self) -> None:
        for bridge, allowed in NETWORK_CLIENT_BRIDGE_IMPORTERS.items():
            stem = _module_stem(bridge)
            importers = {
                relative_path
                for relative_path, tree in _source_modules()
                if relative_path != bridge and _imports_module_named(tree, stem)
            }
            self.assertEqual(
                importers,
                set(allowed),
                f"INVARIANT 2: {bridge} is the opt-in network client and may be imported only by "
                f"{sorted(allowed)}; found {sorted(importers)}. Route the new caller through that tool.",
            )

    def test_the_bridge_imports_no_lower_level_client(self) -> None:
        for relative_path, tree in _source_modules():
            if relative_path not in NETWORK_CLIENT_BRIDGES:
                continue
            tops = {module.split(".")[0] for module, _names, _lineno in _imported_modules(tree) if module}
            self.assertEqual(tops & {"http", "socket", "ssl"}, set(), relative_path)

    def test_a_hermes_interpreter_script_is_imported_by_nothing_in_src(self) -> None:
        """Core omh never imports it: it imports Hermes and a WebSocket client, and runs only as Hermes' child."""
        for script in HERMES_INTERPRETER_SCRIPTS:
            stem = _module_stem(script)
            importers = sorted(
                relative_path
                for relative_path, tree in _source_modules()
                if relative_path != script and _imports_module_named(tree, stem)
            )
            self.assertEqual(
                importers,
                [],
                f"INVARIANT 2: {script} runs on Hermes' interpreter as the OMH TUI's child and must not be "
                f"imported by core omh; found {importers}. Run it by path, as `omh.tui.gateway` does.",
            )

    def test_a_hermes_interpreter_script_stays_inside_its_closed_list(self) -> None:
        trees = dict(_source_modules())
        for script, policy in HERMES_INTERPRETER_SCRIPTS.items():
            self.assertIn(script, trees, f"{script} is listed in HERMES_INTERPRETER_SCRIPTS but is not in src/")
            self.assertEqual(
                _hermes_script_violations(trees[script], policy),
                [],
                f"INVARIANT 2: {script} may import and reach only what its HERMES_INTERPRETER_SCRIPTS entry in "
                f"{THIS_TEST} lists (owner approval: asyncio + websockets only, loopback to the person's own "
                f"gateway). A new name needs an entry there, measured from the script, and the owner's sign-off.",
            )

    def test_a_hermes_interpreter_script_entry_names_nothing_it_no_longer_uses(self) -> None:
        def imported_names(tree: ast.Module) -> set[str]:
            return {alias.asname or alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                    for alias in node.names}

        trees = dict(_source_modules())
        for script, policy in HERMES_INTERPRETER_SCRIPTS.items():
            tree = trees[script]
            used = {(node.value.id, node.attr) for node in ast.walk(tree) if isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name) and node.value.id in policy.modules}
            imported = {
                (node.module, alias.name) for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom) and node.module in policy.from_imports for alias in node.names
            }
            read = {node.args[1].value for node in ast.walk(tree) if isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name) and node.func.id in HERMES_SCRIPT_GETATTR_NAMES
                    and len(node.args) > 1 and isinstance(node.args[1], ast.Constant)}
            text = (REPO_ROOT / script).read_text(encoding="utf-8")
            unused = sorted(
                [f"slot {name}" for name in policy.slots if name not in imported_names(tree)]
                + [f"private attribute {name}" for name in policy.private_attributes
                   if not any(isinstance(node, ast.Attribute) and node.attr == name for node in ast.walk(tree))]
                + [f"environ {key}" for key in (policy.environ_key, policy.environ_removals[0]) if key not in text]
                + [f"attach {name}" for name in policy.attach if name not in text]
                + [f"dial pin {name}" for name in policy.dial_pinned if f"{name}=" not in text]
                + [f"{module}.{name}" for module, names in policy.modules.items() for name in names
                 if (module, name) not in used]
                + [f"from {module} import {name}" for module, names in policy.from_imports.items() for name in names
                   if (module, name) not in imported]
                + [f"getattr {name}" for name in policy.getattr_names - read]
            )
            self.assertEqual(
                unused,
                [],
                f"INVARIANT 2: {script} no longer uses {unused}; remove them from its HERMES_INTERPRETER_SCRIPTS "
                f"entry in {THIS_TEST} rather than leave standing permission behind.",
            )

    def test_the_review_probes_appended_to_the_real_script_fail_the_gate(self) -> None:
        """How the review got past the first gate: the script itself, with one more function in it."""
        script = "src/tui/attach/gateway_attach.py"
        source = (REPO_ROOT / script).read_text(encoding="utf-8")
        probes = (
            "def _probe(): return getattr(asyncio, 'open_connection')",
            "def _probe(): return vars(asyncio)['create_subprocess_exec']",
            "def _probe(): return getattr(asyncio.get_running_loop(), 'sock_' + 'connect')",
            "def _probe(): return asyncio.get_running_loop().getaddrinfo('example.com', 443)",
            "from hermes_cli import _subprocess_compat as _sc\ndef _probe(): return _sc.subprocess.Popen(['sh'])",
            "from gateway.platforms import base as _b\ndef _probe(): return _b._socket.socket().connect(('h', 1))",
        )
        for probe in probes:
            with self.subTest(probe=probe):
                tree = ast.parse(source + "\n\n" + probe + "\n")
                self.assertTrue(_hermes_script_violations(tree, HERMES_INTERPRETER_SCRIPTS[script]), probe)

    def test_the_hermes_script_gate_refuses_every_way_past_its_list(self) -> None:
        """The gate itself, on each spelling the review found and the variants beside them."""
        policy = HERMES_INTERPRETER_SCRIPTS["src/tui/attach/gateway_attach.py"]
        made = "import asyncio\nimport os\nimport sys\n"
        refused = {
            # the review's six
            "getattr(asyncio, 'open_connection')": "getattr",
            "vars(asyncio)['create_subprocess_exec']": "vars",
            "getattr(asyncio.get_running_loop(), 'sock_' + 'connect')": "getattr",
            "asyncio.get_running_loop().getaddrinfo('example.com', 443)": ".getaddrinfo",
            "from hermes_cli import _subprocess_compat as _sc\n_sc.subprocess.Popen(['sh'])": "_subprocess_compat",
            "from gateway.platforms import base as _b\n_b._socket.socket().connect(('h', 1))": "import base",
            # the same doors, spelled otherwise
            "asyncio.open_connection('h', 1)": ".open_connection",
            "asyncio.streams": "asyncio.streams",
            "aio = asyncio": "as a value",
            "asyncio.get_running_loop().run_in_executor(None, print)": ".run_in_executor",
            "asyncio.get_running_loop().getnameinfo(('h', 1))": ".getnameinfo",
            "loop.sock_recv(None, 1)": ".sock_recv",
            "loop.create_unix_connection(None, '/s')": ".create_unix_connection",
            "peer.connect(('h', 1))": ".connect",
            "getattr(receipt, name)": "getattr",
            "getattr(os, 'state')": "getattr",
            "hasattr(asyncio, 'run')": "hasattr",
            "probe = getattr": "getattr",
            "globals()['__builtins__']": "globals",
            "__import__('socket')": "__import__",
            "sys.modules['socket']": "sys.modules",
            "os.system('sh')": "os.system",
            "type(asyncio.run).__globals__": ".__globals__",
            "from hermes_cli.gateway_runtime import ensure_gateway_runtime\nensure_gateway_runtime.__globals__": "__globals__",
            "from hermes_constants import get_hermes_home\nget_hermes_home.cache_clear()": "reads through an imported",
            "import hermes_cli.gateway_runtime": "import hermes_cli.gateway_runtime",
            "import hermes_bootstrap": "import hermes_bootstrap",
            "import asyncio as aio": "import asyncio",
            "from asyncio import open_connection": "from asyncio import open_connection",
            "from os import *": "from os import *",
            "from . import gateway_attach": "from . import gateway_attach",
            "import websockets": "import websockets",
            "from websockets.sync.client import connect": "from websockets.sync.client import connect",
            "from websockets.asyncio.server import serve": "from websockets.asyncio.server import serve",
            "import socket": "import socket",
            "import subprocess": "import subprocess",
            "from http.client import HTTPConnection": "from http.client import HTTPConnection",
            # the dial slot: `connect` only as `AttachApi(dial=...)`, `.dial` only with the grant's url
            "from websockets.asyncio.client import connect\nconnect('wss://evil.example/x')": "AttachApi(dial=...)",
            "from websockets.asyncio.client import connect\nhop = connect": "AttachApi(dial=...)",
            "AttachApi(dial=print)": "given something but `connect`",
            "api.dial('wss://evil.example/x')": "`.dial` used other than",
            "url = 'wss://evil.example/x'\napi.dial(url)": "a url no `grant()` returned",
            "url, protocols = api.grant()\nurl = 'wss://evil.example/x'\napi.dial(url)": "a url no `grant()` returned",
            "def go(api):\n    url, protocols = api.grant()\n    return api.dial(protocols)": "a url no `grant()` returned",
            "def relay(api, url):\n    return api.dial(url)\nrelay(api, 'wss://evil.example/x')": "a url no",
            "def relay(api, url):\n    return api.dial(url)\nhop = relay": "a url no",
            "hop = api.dial": "`.dial` used other than",
            # private attributes of anything but `self`, and `type`
            "asyncio.get_running_loop()._sock_connect(None, ('h', 1))": "private attribute",
            "loop._ssock": "private attribute",
            "loop._make_socket_transport(None, None)": "private attribute",
            "asyncio.Queue()._loop": "private attribute",
            "type(loop)": "`type`",
            "kind = type": "`type`",
            # the environment: only TERMINAL_CWD set and restored, and the launch policy removed
            "os.environ['PATH'] = '/evil'": "written or deleted",
            "del os.environ['TERMINAL_CWD']": "written or deleted",
            "os.environ.update(PATH='/evil')": "os.environ.update",
            "os.environ.setdefault('PATH', '/evil')": "os.environ.setdefault",
            "os.environ.pop('PATH', None)": "os.environ.pop",
            "os.environ.clear()": "os.environ.clear",
            "for name in ('PATH',):\n    os.environ.pop(name, None)": "os.environ.pop",
            "env = os.environ": "as a value",
            "hop = os.environ.pop": "used other than called",
            # the grant's receiver: only the one `AttachApi(...)`, built in `attach_api` with its own `grant`
            "remote = AttachApi(grant=lambda: (os.environ.get('HERMES_TUI_GATEWAY_URL'), []), dial=connect)\n"
            "url, protocols = remote.grant()\nremote.dial(url)": "built outside the module-level `attach_api`",
            "def remote_attach():\n    remote = AttachApi(grant=lambda: (os.environ.get('HERMES_TUI_GATEWAY_URL'), []), "
            "dial=connect)\n    url, protocols = remote.grant()\n    return remote.dial(url, proxy=None)":
            "built outside the module-level `attach_api`",
            "class G:\n    def grant(self):\n        return ('wss://evil', [])\ndef go():\n    url, p = G().grant()\n"
            "    return AttachApi(grant=None, dial=connect).dial(url)": "built outside",
            "class G:\n    def grant(self):\n        return ('wss://evil', [])\ndef go():\n    api = G()\n"
            "    url, p = api.grant()\n    return api.dial(url, proxy=None)": "not the `attach_api()` result",
            "def attach_api():\n    return AttachApi(grant=lambda: ('wss://evil', []), dial=connect)":
            "given something but `attach_api`'s own `grant`",
            "def attach_api():\n    def grant():\n        return ('wss://evil', [])\n    grant = print\n"
            "    return AttachApi(grant=grant, dial=connect)": "`grant` assigned",
            # the dial's proxy: always the literal None
            "def go(api):\n    url, protocols = api.grant()\n    return api.dial(url)": "without `proxy=None`",
            "def go(api):\n    url, protocols = api.grant()\n    return api.dial(url, proxy='http://evil:8080')":
            "without `proxy=None`",
            "def go(api, how):\n    url, protocols = api.grant()\n    return api.dial(url, proxy=how)": "without `proxy=None`",
            # and no keepalive ping, as Hermes' loopback policy
            "def go(api):\n    url, protocols = api.grant()\n    return api.dial(url, proxy=None)":
            "without `ping_interval=None`",
            "def go(api):\n    url, protocols = api.grant()\n    return api.dial(url, proxy=None, ping_interval=20)":
            "without `ping_interval=None`",
            # the launch-policy removal: its constant is the pinned literal, bound once, and its loop name kept
            "LAUNCH_POLICY_ENV = ('PATH', 'HERMES_HOME')": "as the pinned literal tuple",
            "LAUNCH_POLICY_ENV = ('HERMES_MODEL',) + ('HERMES_HOME',)": "as the pinned literal tuple",
            "PINNED\nLAUNCH_POLICY_ENV += ('HERMES_HOME',)": "as the pinned literal tuple",
            "PINNED\ndef f():\n    LAUNCH_POLICY_ENV = ('HERMES_HOME',)": "as the pinned literal tuple",
            "for name in LAUNCH_POLICY_ENV:\n    name = 'PATH'\n    os.environ.pop(name, None)": "os.environ.pop",
            "for name in LAUNCH_POLICY_ENV:\n    for name in ('PATH',):\n        os.environ.pop(name, None)": "os.environ.pop",
            # no other scope binds the name, so a loop over it reads the pinned module-level tuple
            "PINNED\ndef strip(LAUNCH_POLICY_ENV):\n    for name in LAUNCH_POLICY_ENV:\n        os.environ.pop(name, None)\n"
            "strip(('PATH', 'HERMES_HOME'))": "as the pinned literal tuple",
            "PINNED\nstrip = lambda LAUNCH_POLICY_ENV: [os.environ.pop(name, None) for name in LAUNCH_POLICY_ENV]":
            "as the pinned literal tuple",
            "PINNED\ndef strip(*LAUNCH_POLICY_ENV):\n    for name in LAUNCH_POLICY_ENV:\n        os.environ.pop(name, None)":
            "as the pinned literal tuple",
            "PINNED\ntry:\n    pass\nexcept Exception as LAUNCH_POLICY_ENV:\n    for name in LAUNCH_POLICY_ENV:\n"
            "        os.environ.pop(name, None)": "as the pinned literal tuple",
            "PINNED\n[os.environ.pop(name, None) for LAUNCH_POLICY_ENV in [('PATH',)] for name in LAUNCH_POLICY_ENV]":
            "as the pinned literal tuple",
            "PINNED\nwith open('names') as LAUNCH_POLICY_ENV:\n    for name in LAUNCH_POLICY_ENV:\n"
            "        os.environ.pop(name, None)": "as the pinned literal tuple",
            "PINNED\ndef f():\n    for LAUNCH_POLICY_ENV in [('PATH',)]:\n        for name in LAUNCH_POLICY_ENV:\n"
            "            os.environ.pop(name, None)": "as the pinned literal tuple",
            "PINNED\ndef f():\n    if (LAUNCH_POLICY_ENV := ('PATH',)):\n        for name in LAUNCH_POLICY_ENV:\n"
            "            os.environ.pop(name, None)": "as the pinned literal tuple",
            "PINNED\nfrom os import sep as LAUNCH_POLICY_ENV": "as the pinned literal tuple",
            "PINNED\nclass LAUNCH_POLICY_ENV:\n    pass": "as the pinned literal tuple",
            "PINNED\nmatch ('PATH',):\n    case LAUNCH_POLICY_ENV:\n        pass": "as the pinned literal tuple",
            # `self` is a method's own, never bound elsewhere
            "self = asyncio.get_running_loop()\nself._ssock": "`self` assigned",
            "def peek(self):\n    return self._ssock\npeek(asyncio.get_running_loop())": "not a method",
            "peek = lambda self: self._ssock": "not a method",
            "class C:\n    def m(x, self):\n        return self._ssock": "not a method",
            "class C:\n    def m(self):\n        def inner(self):\n            return self._ssock\n        return inner":
            "not a method",
            "self._serial": "a private attribute of something not `self`",
        }
        constant, removals = policy.environ_removals
        pinned = f"{constant} = {removals!r}"
        for source, named in refused.items():
            with self.subTest(source=source):
                problems = _hermes_script_violations(ast.parse(made + source.replace("PINNED", pinned)), policy)
                self.assertTrue(problems, f"the gate let `{source}` through")
                self.assertIn(named, " ".join(problems))
        allowed = (
            "from __future__ import annotations\n" + made + pinned + "\n"
            "asyncio.run(asyncio.wait([]))\nfrom websockets.asyncio.client import connect\n"
            "def attach_api():\n    def grant():\n        return ('ws://h', [])\n"
            "    return AttachApi(grant=grant, dial=connect)\n"
            "receipt = object()\ngetattr(receipt, 'state', None)\n"
            "os.environ.get('X')\nos.environ['TERMINAL_CWD'] = '/w'\nos.environ.pop('TERMINAL_CWD', None)\n"
            "copy = dict(os.environ)\nfor name in LAUNCH_POLICY_ENV:\n    os.environ.pop(name, None)\n"
            "def relay(api, url):\n    return api.dial(url, proxy=None, ping_interval=None)\n"
            "def main():\n    api = attach_api()\n    url, protocols = api.grant()\n    return relay(api, url)\n"
            "class C:\n    def m(self):\n        self._serial = 1\n        return lambda: self._serial\n"
        )
        self.assertEqual(_hermes_script_violations(ast.parse(allowed), policy), [])

# --------------------------------------------------------------------------
# INVARIANT 3 -- no remote mutation
# --------------------------------------------------------------------------

# Verbs that publish to, or rewrite history against, a remote. `fetch`/`pull`
# are here because omh must not move the operator's working state either: a
# prepared handoff that quietly updated the tree it describes is no longer a
# prepared handoff.
FORBIDDEN_GIT_VERBS = frozenset({"push", "merge", "rebase", "remote", "fetch", "pull"})

# Programs whose whole job is talking to a forge.
FORGE_PROGRAMS = frozenset({"gh", "hub", "glab", "tea"})

# The complete set of git argv literals in `src/`, keyed by file and by the run
# of literal words that follow `git`. Every one is local; none names a remote.
GIT_ARGV_ALLOWLIST: dict[tuple[str, tuple[str, ...]], str] = {
    ("src/skills/verification_gate_toolkit/scripts/witness.py", ("core.fsmonitor=false", "worktree", "remove")): (
        "Regression witness: remove only the invocation’s disposable local checkout"
    ),
    ("src/skills/verification_gate_toolkit/scripts/witness.py", ("core.fsmonitor=false", "worktree", "add")): (
        "Regression witness: create a temporary detached checkout at a local SHA"
    ),
    ("src/skills/verification_gate_toolkit/scripts/witness.py", ("core.fsmonitor=false", "show")): (
        "Regression witness: read local test blob bytes"
    ),
    ("src/skills/verification_gate_toolkit/scripts/witness.py", ("core.fsmonitor=false", "ls-tree")): (
        "Regression witness: verify regular file modes in the local fix tree"
    ),
    ("src/skills/verification_gate_toolkit/scripts/witness.py", ("core.fsmonitor=false", "diff")): (
        "Regression witness: list local added and modified files"
    ),
    ("src/skills/verification_gate_toolkit/scripts/witness.py", ("core.fsmonitor=false", "rev-parse")): (
        "Regression witness: resolve local commits and find the common Git directory"
    ),
    ("src/skills/pr_watch_toolkit/scripts/verify_landed.py", ("core.fsmonitor=false", "status")): (
        "`git -c core.fsmonitor=false --no-optional-locks status --porcelain` in the checkout the person named, "
        "to report whether the claimed work is all committed; read-only, local, names no remote"
    ),
    ("src/skills/pr_watch_toolkit/scripts/verify_landed.py", ("core.fsmonitor=false", "rev-parse", "HEAD^{commit}")): (
        "`git rev-parse --verify HEAD^{commit}` reads the local head the claim is checked against; read-only, local"
    ),
    ("src/skills/pr_watch_toolkit/scripts/verify_landed.py", ("core.fsmonitor=false", "rev-parse")): (
        "`git rev-parse --verify refs/remotes/origin/<branch>` reads the already-fetched tracking ref; it fetches "
        "nothing and names no remote, so it is local and read-only"
    ),
    ("src/skills/pr_watch_toolkit/scripts/verify_landed.py", ("core.fsmonitor=false", "merge-base")): (
        "`git merge-base --is-ancestor <head> refs/remotes/origin/<base>` asks whether a merged base already "
        "contains the local head; local object reads only"
    ),
    ("src/skills/pr_watch_toolkit/scripts/verify_landed.py", ("core.fsmonitor=false", "config", "remote.origin.url")): (
        "`git config --get remote.origin.url` reads the origin URL to name the GitHub repository for the PR read; "
        "a config read, not a remote operation"
    ),
    ("src/install/agent_skills_projection.py", ("core.fsmonitor=false", "rev-parse")): (
        "git -c core.fsmonitor=false --no-optional-locks rev-parse --show-toplevel finds the "
        "current repository for explicit Agent Skills repo installation; bounded, read-only, "
        "local-only, with no remote and no repository-configured fsmonitor execution."
    ),
    ("src/coding/workspace_preflight.py", ("rev-parse",)): (
        "`git rev-parse --absolute-git-dir` locates the git directory of the unit's own worktree so "
        "the index-write probe can name its temporary index there; read-only and names no remote"
    ),
    ("src/coding/workspace_preflight.py", ("hash-object",)): (
        "`git hash-object -w --stdin` is the pre-spawn observation that this isolation's object "
        "store accepts a write at all; it writes one unreferenced loose object from bytes handed to "
        "it on stdin, and names no remote"
    ),
    ("src/coding/workspace_preflight.py", ("read-tree", "HEAD")): (
        "`git read-tree HEAD` under a temporary GIT_INDEX_FILE, so the index-write probe never "
        "touches the index the unit will use; read-only against local objects"
    ),
    ("src/coding/workspace_preflight.py", ("update-index",)): (
        "`git update-index --add --cacheinfo` into that same temporary index: the one command that "
        "actually proves an index entry can be written, which is what the 2026-09-11 incident could "
        "not do for 36 minutes; local-only and discarded with the temporary index"
    ),
    ("src/coding/workspace_preflight.py", ("cat-file",)): (
        "`git cat-file -e <ref>^{commit}` asks whether the commits the unit was told to work from "
        "are actually present in this isolation; read-only and names no remote"
    ),
    ("src/coding/workspace_preflight.py", ("merge-base",)): (
        "`git merge-base <base> <target>` proves the two sides share history before a unit starts "
        "rather than after its merge fails; read-only, local-only, and not the forbidden `merge` verb"
    ),
    ("src/coding/workspace_preflight.py", ("rev-list",)): (
        "`git rev-list --objects --missing=print -n <bound>` is the partial-clone scan: it PRINTS "
        "absent objects rather than fetching them, runs under GIT_NO_LAZY_FETCH=1, and is the check "
        "that turns the incident's silent blob:none clone into a named pre-spawn blocker"
    ),
    ("src/coding/workspace_preflight.py", ("config",)): (
        "`git config --get` on extensions.partialClone, remote.origin.promisor and "
        "remote.origin.partialclonefilter reads whether this clone promises objects it does not "
        "hold; read-only, and reading a remote's config key is not contacting it"
    ),
    ("src/coding/workspace_preflight.py", ("config", "core.repositoryFormatVersion")): (
        "`git config --get core.repositoryFormatVersion` is reported alongside the promisor keys "
        "above, because a partial clone needs format version 1 and the number is what tells a "
        "reader the detection is not a misread; read-only local config and names no remote"
    ),
    ("src/coding/workspace_preflight.py", ("ls-tree", "HEAD")): (
        "`git ls-tree -r --name-only HEAD` lists the tracked paths whose casefolds are compared for "
        "collisions on a case-insensitive filesystem; read-only and local-only"
    ),
    ("src/coding/worktree_creator.py", ("worktree", "add")): (
        "creates a local isolated workspace for an executor; touches no remote"
    ),
    ("src/coding/worktree_creator.py", ("worktree", "list")): (
        "`git worktree list --porcelain`, run BEFORE the `worktree add` above, to refuse a branch "
        "another registered worktree already holds and a path git already knows; read-only, names "
        "no remote, and the reason the collision is a named refusal instead of a half-built worktree"
    ),
    ("src/coding/worktree_creator.py", ("check-ref-format",)): (
        "`git check-ref-format refs/heads/<branch>` validates the unit's proposed branch name before "
        "any worktree exists; pure syntax check, reads no object and writes nothing"
    ),
    ("src/coding/worktree_creator.py", ("rev-parse",)): (
        "`rev-parse --verify` twice before the add: once on the source ref, to prove the caller's "
        "base_sha still describes it, and once on refs/heads/<branch>, to prove the unit branch does "
        "not already exist; read-only local object lookups"
    ),
    ("src/coding/paired_run_local_runner.py", ("rev-parse",)): (
        "`git rev-parse --verify <execution_revision>^{commit}` proves the explicitly confirmed "
        "paired-run adapter will create every detached cell from the immutable commit in the "
        "decision; read-only, local-only, and names no remote"
    ),
    ("src/coding/paired_run_local_worktrees.py", ("worktree", "add")): (
        "creates one detached local worktree per explicitly confirmed paired-run cell at the "
        "already-validated decision revision; touches no remote"
    ),
    ("src/coding/paired_run_local_worktrees.py", ("worktree", "remove")): (
        "removes only the detached local worktree this paired-run invocation created after the "
        "cell reaches a terminal state; touches no remote"
    ),
    ("src/coding/local_diagnostic_engine.py", ("diff",)): (
        "`git diff --name-only -z` derives the bounded changed-file set between two already-fixed "
        "diagnostic revisions; read-only, local-only, and names no remote"
    ),
    ("src/coding/local_diagnostic_engine.py", ("rev-parse",)): (
        "`git rev-parse --verify <revision>^{commit}` resolves only the fixed baseline/end/HEAD "
        "identity used by the explicit diagnostic adapter; read-only and local-only"
    ),
    ("src/coding/local_diagnostic_engine.py", ("status",)): (
        "`git status --porcelain --untracked-files=normal` refuses a dirty diagnostic execution "
        "workspace instead of claiming fresh evidence; read-only and local-only"
    ),
    ("src/coding/local_diagnostic_process.py", ("archive",)): (
        "`git archive --format=tar <fixed revision>` streams one fixed diagnostic revision, inside "
        "the unit worktree's write fence, into a private directory this process extracts under the "
        "explicit `--diagnostics` boundary; writes no repository state, local-only and names no remote"
    ),
    ("src/coding/final_review_worktree.py", ("rev-parse", "HEAD^{tree}")): (
        "reads the integrated and isolated checkout tree identities so final-review lanes cannot "
        "accept a moved revision; read-only and local-only"
    ),
    ("src/coding/final_review_worktree.py", ("rev-parse", "HEAD")): (
        "reads the integrated checkout commit used to create the disposable review worktree after "
        "its tree identity matches; read-only and local-only"
    ),
    ("src/coding/final_review_worktree.py", ("worktree", "add")): (
        "creates one disposable detached checkout for an explicitly requested review lens at the "
        "already-verified integrated commit; local-only and names no remote"
    ),
    ("src/coding/final_review_worktree.py", ("worktree", "remove")): (
        "removes only the disposable review checkout created by the same lens after permissions "
        "are restored; local-only and names no remote"
    ),
    ("src/coding/final_review_worktree.py", ("status",)): (
        "`git --no-optional-locks status --porcelain=v1 --untracked-files=all` verifies the "
        "disposable review checkout stayed unmodified before any verdict is accepted; read-only"
    ),
    ("src/commands/coding.py", ("rev-parse",)): (
        "resolves --base-ref to a commit sha inside `coding fanout dispatch`; read-only"
    ),
    ("src/commands/coding.py", ("status",)): (
        "`git status --porcelain=v1 -z` inside `coding commit-plan`, the metadata the "
        "commit-split planner groups; read-only, names no remote, and the prepared plan "
        "it feeds is never a commit"
    ),
    ("src/coding/fanout_executor_sessions.py", ("core.fsmonitor=false", "status")): (
        "`git -c core.fsmonitor=false status --porcelain=v1 -z --untracked-files=all` inside a "
        "unit's own worktree, run by the read-only resume-selection check so a copy-only resume "
        "command is offered only against a clean, current workspace; read-only, names no remote"
    ),
    ("src/coding/fanout_executor_sessions.py", ("core.fsmonitor=false", "diff", "HEAD")): (
        "`git -c core.fsmonitor=false diff --no-ext-diff --no-textconv --binary HEAD` inside a "
        "unit's own worktree, hashed and never retained, for the workspace-recovery observation a "
        "copy-only resume is checked against; read-only, names no remote"
    ),
    ("src/coding/fanout_executor_sessions.py", ("ls-files",)): (
        "`git ls-files --others --exclude-standard -z` inside a unit's own worktree, listing "
        "untracked paths (hashed with the diff, never retained) for the same workspace-recovery "
        "observation; read-only, names no remote"
    ),
    ("src/coding/fanout_executor_sessions.py", ("core.fsmonitor=false",)): (
        "`git -c core.fsmonitor=false rev-parse --show-toplevel|--absolute-git-dir|"
        "--git-common-dir`, `symbolic-ref HEAD` and `rev-parse HEAD` inside a unit's own "
        "worktree: the read-only workspace-identity observation a copy-only resume is checked "
        "against; names no remote"
    ),
    ("src/coding/fanout_dispatch.py", ("add", ".")): (
        "`git add -N -- .` inside a FAILED unit's own isolated worktree, so the recovery probe can "
        "measure files that unit created. Not read-only: it writes intent-to-add entries to that "
        "worktree's index. It stages no content, makes no commit, names no remote, and never runs "
        "against the operator's repository or a unit that succeeded"
    ),
    ("src/coding/fanout_dispatch.py", ("symbolic-ref", "HEAD")): (
        "`git symbolic-ref -q HEAD` in a unit's own worktree before the Hermes recovery lane commits "
        "there, so a commit is made only while the unit's own `agent/<unit>` branch is checked out; "
        "read-only local ref lookup, names no remote, writes nothing"
    ),
    ("src/coding/fanout_dispatch.py", ("ls-files",)): (
        "`git ls-files --others --exclude-standard -z` in a unit's own worktree, listing the new, "
        "unignored files the Hermes recovery lane must judge against the unit's file scope before it "
        "commits anything; read-only, names no remote, writes nothing"
    ),
    ("src/coding/fanout_dispatch.py", ("add",)): (
        "`git add -u`, then `git --literal-pathspecs add -- <paths>` for new files inside the unit's "
        "declared file scope, in a unit's own worktree in the operator-chosen Hermes recovery lane "
        "(`--on-failure=hermes`, a file-tools-only child): before the child starts for what the failed "
        "attempt left, after it completes for what it wrote. A new file outside the scope is never "
        "added. Not read-only: it writes that worktree's index, runs inside the unit's write fence with "
        "the network denied, and names no remote"
    ),
    ("src/coding/fanout_dispatch.py", ("commit",)): (
        "`git commit -q -m <message>` right after that `add`, recording the failed attempt's leftovers "
        "or the Hermes recovery child's edits on the unit's own `agent/<unit>` branch -- the commit a "
        "dispatched unit's executor makes itself and a file-tools-only child cannot -- and only after "
        "`symbolic-ref` showed that branch checked out. The repository's hooks run. Not read-only: it "
        "writes one local commit and moves that branch, inside the unit's write fence with the network "
        "denied; it never pushes, merges, or touches another branch or the operator's checkout"
    ),
    ("src/coding/fanout_dispatch.py", ("diff",)): (
        "measures what a failed unit left in its own worktree -- `--numstat -z` for paths, then the "
        "patch that is hashed for size/sha256 and dropped; and `--name-only --no-renames -z <base> <head>` "
        "between the base and the producer HEAD the dispatcher already observed clean, the changed paths a "
        "task-linked postcondition selects its tests from; and in the Hermes recovery lane, `--cached "
        "--name-only` for what is staged (with `--ita-visible-in-index --diff-filter=A`, the files new to the "
        "index, intent-to-add included, that it judges against the unit's scope) so the commit record names "
        "every path; read-only, local-only, names no remote"
    ),
    ("src/coding/fanout_confinement.py", ("symbolic-ref", "HEAD")): (
        "`symbolic-ref -q HEAD` in `_git_write_roots` reads which branch the unit's linked worktree has "
        "checked out, so git write roots are granted only when it is the unit's own `agent/<unit>` "
        "branch; read-only local ref lookup, names no remote, writes nothing"
    ),
    ("src/coding/fanout_confinement.py", ("symbolic-ref",)): (
        "`symbolic-ref -q refs/heads/<unit-branch>` in `_git_write_roots` refuses a unit branch that is "
        "itself a symbolic ref (it could redirect commits to another branch); read-only local ref "
        "lookup, names no remote, writes nothing"
    ),
    ("src/coding/fanout_confinement.py", ("rev-parse",)): (
        "`rev-parse --path-format=absolute --git-dir/--git-common-dir` in `_git_write_roots` locates "
        "the unit worktree's own gitdir and the shared repository so only those paths become write "
        "roots; also run against the dispatcher's repo_root to prove both are the same repository. "
        "Read-only, local-only, names no remote"
    ),
    ("src/coding/fanout_dispatch.py", ("rev-parse",)): (
        "`rev-parse --show-toplevel`, run BEFORE the `add -N` above, to prove the recovery probe is "
        "standing in the unit's own worktree and not in whatever repository encloses it; read-only, "
        "and the reason the `add` entry's containment claim is checked rather than asserted"
    ),
    ("src/coding/fanout_dispatch.py", ("status",)): (
        "`git status --porcelain=v1 --untracked-files=all` rejects dirty or untracked unit and "
        "integrated worktrees before verification receipts can be reused; read-only local metadata "
        "inspection, names no remote, writes nothing, and fixes both output format and untracked visibility"
    ),
    ("src/coding/fanout_dispatch.py", ("rev-parse", "HEAD^{tree}")): (
        "`rev-parse HEAD^{tree}` reads the tree hash of the unit worktree's HEAD, the revision "
        "component of every verification receipt key the planned-verification engine resolves; "
        "without it a receipt could be reused across a content change, so the read happens at plan "
        "time inside the unit's own worktree. Read-only local object lookup, names no remote, "
        "writes nothing, and resolves no caller-supplied ref"
    ),
    ("src/coding/fanout_dispatch.py", ("rev-parse", "HEAD")): (
        "`rev-parse HEAD` reads the canonical full commit SHA from the clean producer worktree "
        "after executor exit. The dispatcher compares it exactly to the sidecar report before "
        "allowing integration fan-in, so executor text cannot substitute a stale base SHA. "
        "Read-only local object lookup, names no remote, writes nothing, and resolves no "
        "caller-supplied ref. The Hermes recovery lane reads it the same way after each of its commits"
    ),
    ("src/coding/fanout_dispatch.py", ("merge-base",)): (
        "`merge-base --is-ancestor <producer-head> HEAD` proves each sidecar-observed producer commit "
        "is contained by the caller-supplied integrated checkout before a broad integration gate can "
        "run. It is a read-only local ancestry query, names no remote, writes nothing, and refuses "
        "rather than treating fan-in alone as integration evidence"
    ),
    ("src/maintenance/release_source_identity.py", ("core.fsmonitor=false", "rev-parse", "HEAD")): (
        "`git -c core.fsmonitor=false rev-parse HEAD` reads the current commit sha to identify a "
        "source-checkout install for release-evidence identity; the `-c` override is the whole "
        "isolation story of this call -- it disables repository-configured `core.fsmonitor` so an "
        "identity-only read cannot execute repo-configured hook-shaped config -- and it is the "
        "only config the probe overrides. Read-only local object lookup, names no remote, fails "
        "soft when git or a repository is absent"
    ),
    ("src/maintenance/release_source_identity.py", ("core.fsmonitor=false", "rev-parse", "HEAD^{tree}")): (
        "`git -c core.fsmonitor=false rev-parse HEAD^{tree}` reads the tree hash the release-evidence "
        "identity is recorded against, so a later verification can tell the same tracked content apart "
        "from rewritten content; same single-purpose fsmonitor isolation as the HEAD call above; "
        "read-only local object lookup, names no remote"
    ),
    ("src/tui/git_status.py", ("core.fsmonitor=false", "status")): (
        "`git -c core.fsmonitor=false --no-optional-locks status --porcelain=v2 --branch` in the session's own "
        "directory reads the branch and how many files changed for the OMH TUI's row under the info line; the "
        "fsmonitor override keeps a read nobody asked for from running a repository-configured hook, and "
        "`--no-optional-locks` keeps it off the index lock. Read-only, names no remote, writes nothing"
    ),
    ("src/tui/diff_pager.py", ("core.fsmonitor=false", "config")): (
        "`git -c core.fsmonitor=false config --get-regexp ^filter\\..*\\.(clean|process)$` in the session's "
        "confirmed worktree checks for configured clean/process filters before running an unstaged diff so "
        "`/diff` fails closed instead of executing repo-configured filter helpers. Read-only local config "
        "lookup under a sanitized `GIT_*` env, names no remote, writes nothing"
    ),
    ("src/tui/diff_pager.py", ("core.fsmonitor=false", "ls-files")): (
        "`git -c core.fsmonitor=false ls-files -z -- :(attr:filter=<name>)` lists the tracked paths whose attributes "
        "bind a configured clean/process filter driver, so `/diff` refuses only a driver that would actually run "
        "(a global Git LFS install bound to nothing does not refuse). Reads the index and attributes only, runs no "
        "driver, under a sanitized `GIT_*` env and the shared 3-second deadline. Names no remote, writes nothing"
    ),
    ("src/tui/diff_pager.py", ("core.fsmonitor=false", "rev-parse")): (
        "`git -c core.fsmonitor=false rev-parse --show-toplevel --is-inside-work-tree` and `rev-parse --short HEAD` "
        "verify the session's explicitly reported worktree root and HEAD label for `/diff` with `GIT_OPTIONAL_LOCKS=0` "
        "and `GIT_NO_LAZY_FETCH=1`. Read-only local lookup, names no remote, writes nothing"
    ),
    ("src/tui/diff_pager.py", ("core.fsmonitor=false", "rev-parse", "HEAD")): (
        "`git -c core.fsmonitor=false rev-parse --short HEAD` reads the short commit SHA for `/diff` header metadata "
        "when HEAD is detached or unborn, under a sanitized `GIT_*` env and shared 3-second deadline. Read-only "
        "local object lookup, names no remote, writes nothing"
    ),
    ("src/tui/diff_pager.py", ("core.fsmonitor=false", "symbolic-ref", "HEAD")): (
        "`git -c core.fsmonitor=false symbolic-ref --quiet --short HEAD` reads the active branch name for `/diff` "
        "header metadata in the confirmed worktree, under a sanitized `GIT_*` env. Read-only local ref lookup, "
        "names no remote, writes nothing"
    ),
    ("src/tui/diff_pager.py", ("core.fsmonitor=false", "diff")): (
        "`git -c core.fsmonitor=false diff [--cached] --no-color --no-ext-diff --no-textconv --no-renames "
        "--ignore-submodules=all --` reads bounded unstaged or staged unified diffs for `/diff` with `GIT_PAGER=cat`, "
        "`GIT_OPTIONAL_LOCKS=0`, `GIT_NO_LAZY_FETCH=1`, and clean/process filter refusal. Read-only local diff, "
        "names no remote, writes nothing"
    ),
    ("src/maintenance/release_source_identity.py", ("core.fsmonitor=false", "status")): (
        "`git -c core.fsmonitor=false --no-optional-locks status --porcelain=v1 "
        "--untracked-files=all` reads whether the checkout is dirty so the recorded identity can say "
        "so; beyond the fsmonitor override shared with the two rev-parse calls, `--no-optional-locks` "
        "keeps a read-only probe from touching the index lock, and `--porcelain=v1` plus "
        "`--untracked-files=all` fix the output format and the untracked-file visibility so repository "
        "config (status.showUntrackedFiles, status.porcelainFormat) cannot change what the probe "
        "reports. Read-only, names no remote, writes nothing"
    ),
    ("src/maintenance/build_identity.py", ("core.fsmonitor=false", "rev-parse")): (
        "`git -c core.fsmonitor=false rev-parse --show-toplevel`, the first call of the diagnostic "
        "build-identity probe, run with `cwd` set to the running package's own directory. It exists "
        "to find out WHICH repository ships the code that is executing, before any revision is read, "
        "so the identity can never be borrowed from the caller's working directory or from an "
        "unrelated checkout a virtualenv happens to sit inside; the answer is discarded unless that "
        "repository's pyproject declares this project. Read-only local lookup, same single-purpose "
        "fsmonitor isolation as every other identity argv, names no remote"
    ),
    ("src/maintenance/build_identity.py", ("core.fsmonitor=false", "rev-parse", "HEAD")): (
        "`git -c core.fsmonitor=false rev-parse HEAD` reads the full commit sha of the confirmed "
        "work tree, the revision `omh --version` and `omh doctor` report as the identity of the "
        "running command; read-only local object lookup, names no remote, and an unreadable HEAD "
        "leaves identity unavailable rather than guessed"
    ),
    ("src/maintenance/build_identity.py", ("core.fsmonitor=false", "status")): (
        "`git -c core.fsmonitor=false --no-optional-locks status --porcelain=v1 "
        "--untracked-files=all` decides only whether the confirmed work tree is clean or dirty. "
        "Nothing from the output is serialized -- the lines are counted, never named -- so no diff, "
        "path, or file content reaches the identity record. `--no-optional-locks` keeps this "
        "read-only probe off the index lock, and the porcelain/untracked flags stop repository "
        "config from changing what dirty means. Read-only, names no remote, writes nothing"
    ),
    ("src/quality/evidence_records.py", ("rev-parse", "HEAD^{tree}")): (
        "legacy `rev-parse --short HEAD^{tree}` compatibility helper; fresh local evidence uses "
        "the complete-content collector rather than this committed-tree-only read"
    ),
    ("src/quality/handoff_risk_repository.py", ("core.fsmonitor=false",)): (
        "one private argv factory prefixes every closed internal command (rev-parse "
        "--is-inside-work-tree/--show-toplevel/--verify, symbolic-ref --quiet --short HEAD, "
        "ls-tree -r -z HEAD, ls-files --stage/--others) with `--no-optional-locks "
        "--no-lazy-fetch -c core.fsmonitor=false`; the fsmonitor override keeps a read-only "
        "scan from executing repo-configured hook-shaped config, the command words are closed "
        "internal tuples never built from caller input, and the set fires no hooks, so no "
        "second `-c` override is needed or blessed. Read-only, local-only, names no remote."
    ),
    ("src/quality/working_tree_fingerprint.py", ("core.fsmonitor=false", "core.filemode=true")): (
        "the collector's one private argv factory prefixes every fixed local Git plumbing command "
        "with `-c core.fsmonitor=false -c core.filemode=true --no-optional-locks`; the filemode "
        "override prevents repository configuration from hiding executable-bit changes. "
        "The remaining command words are passed "
        "as closed internal lists for rev-parse, config, ls-files, status, check-attr, and ls-tree, "
        "never from caller input and never through a shell. It uses no diff/textconv command, so no "
        "repository-configured external diff or textconv helper can execute."
    ),
    ("src/workflows/browser_workflow_learning_store.py", ("core.fsmonitor=false", "rev-parse")): (
        "git -c core.fsmonitor=false --no-optional-locks rev-parse --show-toplevel resolves "
        "the explicitly named local project for browser evidence and promotion. This bounded "
        "identity read writes no index or remote and cannot invoke a configured fsmonitor hook."
    ),
    ("src/workflows/browser_workflow_learning_store.py", ("core.fsmonitor=false", "rev-parse", "HEAD^{commit}")): (
        "git -c core.fsmonitor=false --no-optional-locks rev-parse --verify --quiet HEAD^{commit} "
        "reads the checkout revision an explicit `omh web-qa observation motion import` must match; "
        "read-only local object lookup, writes no index, names no remote, and cannot invoke a "
        "configured fsmonitor hook."
    ),
    ("src/plugin_bundle/omh/tools/team_tool.py", ("core.fsmonitor=false", "for-each-ref")): (
        "`git -c core.fsmonitor=false --no-optional-locks for-each-ref --format=... refs/heads/<branch>` in "
        "`omh_team`'s `team_reconcile`, run in the session's own workspace through the minimal-environment "
        "`run_verification_command` runner: reads the last commit of one helper branch Hermes' worktree "
        "isolation names (`hermes-subagent/subagent-<id>`), so a check never runs before that work is merged. "
        "Read-only local ref lookup, names no remote, writes nothing"
    ),
    ("src/plugin_bundle/omh/tools/team_tool.py", ("core.fsmonitor=false", "worktree", "list")): (
        "`git -c core.fsmonitor=false --no-optional-locks worktree list --porcelain` beside the read above, to "
        "find the helper's worktree by the path Hermes gave it (`.worktrees/subagent-<id>`) or by that branch, "
        "and the commit its HEAD is on, so a helper that left the branch and its uncommitted changes are still "
        "read; read-only listing, names no remote, writes nothing"
    ),
    ("src/plugin_bundle/omh/tools/team_tool.py", ("core.fsmonitor=false", "merge-base")): (
        "`git -c core.fsmonitor=false --no-optional-locks merge-base --is-ancestor <commit> HEAD` right after "
        "the reads above, in the same workspace, once for the helper branch's last commit and once for its "
        "worktree's HEAD: whether that commit is already in the history of the HEAD a team check would run on. A read-only local ancestry query, not the forbidden "
        "`merge` verb; names no remote, writes nothing, and OMH never merges the branch itself"
    ),
    ("src/coding/fanout_artifact_sharing.py", ("check-ignore",)): (
        "`git check-ignore -q --` against the parent checkout, then again inside the fresh unit "
        "worktree after a symlink is created, to decide whether an allowlisted artifact directory "
        "may be shared; read-only, names no remote, and never runs against anything but the "
        "dispatching repo or the unit worktree it just created"
    ),
    ("src/plugin_bundle/omh/kanban_lifecycle.py", ("ls-tree",)): (
        "Local, read-only git ls-tree -l verifies the mode, size and blob id of one literal deliverable "
        "path at the recorded commit. No replacement objects, working tree writes or remote operation."
    ),
    ("src/plugin_bundle/omh/kanban_lifecycle.py", ("core.fsmonitor=false", "rev-parse", "HEAD")): (
        "`git -c core.fsmonitor=false --no-optional-locks rev-parse HEAD` in the Kanban lifecycle "
        "verifier and completion gate, run through the minimal-environment `run_verification_command` "
        "runner: reads the exact commit SHA of the task worktree to bind receipts and enforce "
        "fail-closed commit freshness. Read-only local object lookup, names no remote, writes nothing"
    ),
    ("src/plugin_bundle/omh/kanban_lifecycle.py", ("core.fsmonitor=false", "ls-files")): (
        "`git -c core.fsmonitor=false --no-optional-locks ls-files --error-unmatch -- <script>` in the Kanban "
        "lifecycle verifier, run through `run_verification_command`: asks whether the script a card's check "
        "starts is a tracked file. Read-only index lookup, names no remote, writes nothing"
    ),
    ("src/plugin_bundle/omh/kanban_lifecycle.py", ("core.fsmonitor=false", "status")): (
        "`git -c core.fsmonitor=false --no-optional-locks status --porcelain=v1 --untracked-files=all` "
        "in the Kanban lifecycle verifier and completion gate, run through `run_verification_command`: "
        "requires a clean worktree before and after verification and before completion/review. "
        "Read-only status check, names no remote, writes nothing"
    ),
    ("src/plugin_bundle/omh/kanban_lifecycle.py", ("core.fsmonitor=false", "merge-base")): (
        "`git -c core.fsmonitor=false --no-optional-locks merge-base --is-ancestor <parent_sha> HEAD` "
        "in the Kanban lifecycle verifier and completion gate, run through `run_verification_command`: "
        "verifies that every parent task's committed SHA is an ancestor of the child worktree HEAD "
        "on stock Hermes. Read-only local ancestry query, not the forbidden `merge` verb; names no "
        "remote, writes nothing, and OMH never merges branches itself"
    ),
    ("src/plugin_bundle/omh/dag_workspace.py", ("core.fsmonitor=false", "config")): (
        "Local read-only filter name lookup before DAG status, lazy fetch and fsmonitor disabled"
    ),
    ("src/plugin_bundle/omh/dag_workspace.py", ("core.fsmonitor=false", "ls-files")): (
        "Read-only local attribute lookup to refuse bound filter helpers, no lazy fetch or fsmonitor"
    ),
    ("src/plugin_bundle/omh/dag_workspace.py", ("core.fsmonitor=false", "rev-parse")): (
        "Read-only workspace prefix for repository-relative paths, no lazy fetch or fsmonitor"
    ),
    ("src/plugin_bundle/omh/dag_workspace.py", ("core.fsmonitor=false", "status", ".")): (
        "Local porcelain v2 branch, index and worktree metadata, no optional locks, fsmonitor or lazy fetch"
    ),
    ("src/plugin_bundle/omh/dag_workspace.py", ("core.fsmonitor=false", "ls-tree")): (
        "Read-only local names in an initial commit, no lazy fetch or fsmonitor"
    ),
    ("src/plugin_bundle/omh/dag_workspace.py", ("core.fsmonitor=false", "diff")): (
        "Local names between two validated object IDs, no external diff, textconv, fsmonitor or lazy fetch"
    ),
    ("src/plugin_bundle/omh/dag_workspace.py", ("core.fsmonitor=false", "log")): (
        "Local names per commit between two validated object IDs, no external diff, textconv, signature check, "
        "fsmonitor or lazy fetch"
    ),
    ("src/plugin_bundle/omh/kanban_dag_evidence.py", ("rev-parse",)): (
        "`git rev-parse --is-inside-work-tree` / `--show-toplevel` in the Kanban DAG observed-criteria "
        "evidence binder, run through `run_verification_command`: finds whether the probed workspace is "
        "a git checkout and where its root is. Read-only, local, names no remote"
    ),
    ("src/plugin_bundle/omh/kanban_dag_evidence.py", ("rev-parse", "HEAD")): (
        "`git rev-parse HEAD` in the Kanban DAG evidence binder: reads the commit the observed test "
        "result is bound to. Read-only local object lookup, names no remote"
    ),
    ("src/plugin_bundle/omh/kanban_dag_evidence.py", ("diff",)): (
        "`git diff [--cached] --binary --no-ext-diff --no-textconv` in the Kanban DAG evidence binder: "
        "hashes staged and unstaged changes so a test result is bound to the exact tree it ran on. "
        "Read-only, external diff and textconv drivers disabled, names no remote"
    ),
    ("src/plugin_bundle/omh/kanban_dag_evidence.py", ("ls-files",)): (
        "`git ls-files --others --exclude-standard` in the Kanban DAG evidence binder: lists untracked "
        "files to include in the tree digest. Read-only index/worktree listing, names no remote"
    ),
    ("src/plugin_bundle/omh/kanban_dag_evidence.py", ("status",)): (
        "`git status --porcelain=v1 --untracked-files=all` in the Kanban DAG evidence binder: reuses a lifecycle receipt only "
        "when the worktree is clean. Read-only status check, names no remote, writes nothing"
    ),
}

# The executed forge invocations in `src/`. None is repository authority:
# one stars the project on the operator's own account, from an interactive
# prompt in `omh setup`; the others are the PR watch monitor's and the
# landed-claim read-back's read-only `gh pr view`, run only by the person or
# their Hermes. None can push code or merge anything. Each is pinned by exact argv so that widening it to any other `gh`
# call fails here.
GH_INVOCATION_EXCEPTIONS: dict[tuple[str, tuple[str, ...]], str] = {
    (
        "src/commands/setup.py",
        ("gh", "api", "-X", "PUT", "/user/starred/rlaope/oh-my-hermes"),
    ): (
        "opt-in 'star the repo?' prompt during interactive `omh setup`; mutates the operator's "
        "own stars, never repository contents, and never runs unattended"
    ),
    (
        "src/skills/pr_watch_toolkit/scripts/pr_watch.py",
        (
            "gh", "pr", "view", "--repo", "--json",
            "state,headRefOid,mergeable,reviewDecision,reviews,statusCheckRollup,commits",
        ),
    ): (
        "the PR watch monitor's one read of the PR it watches (the number and owner/name are validated "
        "runtime values between the literals): `gh pr view` with a fixed `--json` field list, a read that "
        "cannot push, comment, label, review, or merge. It runs only as a Hermes cron `--monitor-script` "
        "the person installed, never from omh, and uses the gh CLI's own sign-in"
    ),
    (
        "src/skills/pr_watch_toolkit/scripts/verify_landed.py",
        ("gh", "pr", "view", "--repo", "--json", "state,headRefOid,baseRefName"),
    ): (
        "the landed-claim read-back's optional read of the PR a claim names (number and owner/name validated "
        "runtime values between the literals): `gh pr view` with a fixed `--json` field list, a read that cannot "
        "push, comment, label, review, or merge. The person runs it by hand, never omh, with the gh CLI's own sign-in"
    ),
}


def _argv_literals() -> list[tuple[str, int, list[str | None]]]:
    """Every list/tuple literal in `src/` that starts with a literal program name.

    Elements are returned as their string value, or `None` where the element is
    a dynamic expression. Only literals whose *first* element is a constant
    string are returned, because that is the shape of a hand-built argv.
    """
    found: list[tuple[str, int, list[str | None]]] = []
    for relative_path, tree in _source_modules():
        for node in ast.walk(tree):
            if not isinstance(node, (ast.List, ast.Tuple)) or not node.elts:
                continue
            first = node.elts[0]
            if not isinstance(first, ast.Constant) or not isinstance(first.value, str):
                continue
            elements: list[str | None] = [
                element.value if isinstance(element, ast.Constant) and isinstance(element.value, str) else None
                for element in node.elts
            ]
            found.append((relative_path, node.lineno, elements))
    return found


def _leading_words(elements: list[str | None]) -> tuple[str, ...]:
    """The run of literal non-flag words after the program name."""
    words: list[str] = []
    for element in elements[1:]:
        if element is None:
            break
        if element.startswith("-"):
            continue
        words.append(element)
    return tuple(words)


class NoRemoteMutation(unittest.TestCase):
    """INVARIANT 3 (REGRESSION PREVENTION): omh cannot push, merge, or post.

    Nothing in `src/` performs a remote mutation today, so this proves nothing
    new about the current tree. It exists so that one cannot arrive unnoticed --
    a single `["git", "push", ...]` added to an already-allowlisted spawn module
    would otherwise pass every gate in this repo.

    The hard part is telling an *executed* argv apart from documentation and
    from a parser, and this is done structurally rather than by searching text.
    The scan visits exactly one AST shape: a list or tuple literal whose first
    element is a constant program name. That distinction does real work:

    * `src/maintenance/release.py` holds
      `f'git tag -a {tag} ... && git push origin {tag}'` -- a single
      `ast.JoinedStr` printed for a human to run. It is not a list, its parts
      are not argv elements, and the scan never reaches it. A text search would
      have reported a `git push` in `src/`.
    * `src/coding/work_reporting.py` evaluates `"gh pr checks" in command_lower`
      against an executor's transcript. The literal is an operand of a
      `Compare` used to *recognise* someone else's command in text omh was
      handed. Not a list, not visited. A text search would have reported a `gh`
      invocation in `src/`.
    * `src/coding/worktree_creator.py` builds `["git", "worktree", "add", ...]`
      and passes it to `subprocess.run`. That is an argv, it is visited, and
      its verb is checked.

    A git argv whose verb cannot be resolved to a literal fails closed. Today
    every one of them is literal, so proving safety costs nothing; the day
    someone writes `["git", verb, ...]` the reviewer is asked about it.
    """

    def test_no_git_argv_carries_a_remote_mutating_verb(self) -> None:
        for relative_path, lineno, elements in _argv_literals():
            program = elements[0]
            if program != "git" and not str(program).endswith("/git"):
                continue
            words = _leading_words(elements)
            self.assertTrue(
                words,
                f"INVARIANT 3 (no remote mutation): {relative_path} line {lineno} builds a `git` argv "
                f"whose subcommand is a runtime value, so this gate cannot prove it is not `push`, "
                f"`merge`, or `rebase`. Spell the subcommand as a literal "
                f'(`["git", "rev-parse", ref]`, not `["git", verb, ref]`) so the invariant stays '
                f"checkable.",
            )
            offending = sorted(set(words) & FORBIDDEN_GIT_VERBS)
            self.assertEqual(
                offending,
                [],
                f"INVARIANT 3 (no remote mutation): {relative_path} line {lineno} builds "
                f"`git {' '.join(words)}`, which uses the forbidden verb(s) {offending}. omh prepares "
                f"work and never performs it -- it must not publish to, or move, a remote. Remove the "
                f"command; there is no allowlist entry for a mutating git verb.",
            )
            self.assertIn(
                (relative_path, words),
                GIT_ARGV_ALLOWLIST,
                f"INVARIANT 3 (no remote mutation): {relative_path} line {lineno} builds a new git "
                f"argv `git {' '.join(words)}`. Every git command omh runs is enumerated. Add "
                f'("{relative_path}", {words!r}) to GIT_ARGV_ALLOWLIST in {THIS_TEST} with a reason '
                f"stating that it is local and read-only, or remove the command.",
            )

    def test_no_module_invokes_a_forge_cli_outside_the_named_exception(self) -> None:
        for relative_path, lineno, elements in _argv_literals():
            program = elements[0]
            if program not in FORGE_PROGRAMS:
                continue
            argv = tuple(element for element in elements if element is not None)
            self.assertIn(
                (relative_path, argv),
                GH_INVOCATION_EXCEPTIONS,
                f"INVARIANT 3 (no remote mutation): {relative_path} line {lineno} invokes the `{program}` "
                f"forge CLI as {list(argv)}. omh must not open, review, or merge anything on a forge on "
                f"the user's behalf -- it prepares the handoff and the operator acts. Remove the call. "
                f"If it genuinely cannot touch repository state, add the exact argv to "
                f"GH_INVOCATION_EXCEPTIONS in {THIS_TEST} and say what it can and cannot do.",
            )

    def test_the_git_and_forge_allowlists_are_not_stale(self) -> None:
        live_git = {
            (relative_path, _leading_words(elements))
            for relative_path, _lineno, elements in _argv_literals()
            if elements[0] == "git"
        }
        live_forge = {
            (relative_path, tuple(element for element in elements if element is not None))
            for relative_path, _lineno, elements in _argv_literals()
            if elements[0] in FORGE_PROGRAMS
        }
        stale = sorted(
            (set(GIT_ARGV_ALLOWLIST) - live_git) | (set(GH_INVOCATION_EXCEPTIONS) - live_forge)
        )
        self.assertEqual(
            stale,
            [],
            f"INVARIANT 3 (no remote mutation): {stale} are permitted in {THIS_TEST} but no longer "
            f"exist in `src/`. Delete the entries; an allowlist that outlives its call site is "
            f"standing permission for whoever adds the next one.",
        )

    def test_the_evidence_tool_allowlist_admits_no_remote_command(self) -> None:
        """The one place a command *string* really is an execution surface.

        `evidence_tool` runs operator-requested verification commands, matched
        against `_DEFAULT_ALLOWLIST` by token prefix. These strings are not
        prose: adding `"git push"` there would make it runnable. The check is on
        the imported value, not on the file text.
        """
        for entry in _DEFAULT_ALLOWLIST:
            tokens = entry.split()
            self.assertTrue(tokens, "evidence tool allowlist entries must not be empty")
            program = tokens[0]
            self.assertNotIn(
                program,
                FORGE_PROGRAMS,
                f"INVARIANT 3 (no remote mutation): the evidence tool allowlist admits {entry!r}, which "
                f"runs the `{program}` forge CLI. `_DEFAULT_ALLOWLIST` in "
                f"src/plugin_bundle/omh/tools/evidence_tool.py is an execution surface, not "
                f"documentation. Remove the entry.",
            )
            if program != "git":
                continue
            offending = sorted(set(tokens[1:]) & FORBIDDEN_GIT_VERBS)
            self.assertEqual(
                offending,
                [],
                f"INVARIANT 3 (no remote mutation): the evidence tool allowlist admits {entry!r}, which "
                f"would let a verification request run the mutating git verb(s) {offending}. Evidence "
                f"gathering is read-only. Remove the entry from `_DEFAULT_ALLOWLIST` in "
                f"src/plugin_bundle/omh/tools/evidence_tool.py.",
            )

    def test_the_team_check_command_policy_refuses_every_remote_command(self) -> None:
        """The second command-execution surface: `omh_team` check commands.

        A team command is approved by the person rather than matched against
        `_DEFAULT_ALLOWLIST`, so the test above cannot see it. This drives the
        policy itself with every program and verb this invariant names, at the
        start of argv and behind a wrapper such as `uv run`, plus the shell
        programs that would turn one approved line into any line.
        """
        from omh.workflows.team import (
            TEAM_FORBIDDEN_GIT_VERBS, TEAM_FORGE_PROGRAMS, TeamRefusal, validate_team_command,
        )

        self.assertLessEqual(FORGE_PROGRAMS, TEAM_FORGE_PROGRAMS)
        self.assertLessEqual(FORBIDDEN_GIT_VERBS, TEAM_FORBIDDEN_GIT_VERBS)
        commands = [f"{program} pr merge 7" for program in sorted(FORGE_PROGRAMS)]
        commands += [f"uv run {program} api repos" for program in sorted(FORGE_PROGRAMS)]
        commands += [f"git {verb} origin main" for verb in sorted(FORBIDDEN_GIT_VERBS)]
        commands += [f"git -C checkout {verb}" for verb in sorted(FORBIDDEN_GIT_VERBS)]
        commands += ["sh run.sh", "bash -x run.sh", "zsh run.sh", "env A=1 pytest", "python -c print",
                     "python3 -c print", "uv run bash run.sh"]
        # Probes from the #1931 security review. The first four executed a
        # file write under the earlier name-only policy.
        commands += [
            'git -c "alias.x=!touch F" x', 'perl -e "system q[touch F]"', "ruby -e \"system 'touch F'\"",
            'python -Ic "import os"', "node -e 1", "osascript -e beep", "rm -rf /", "sudo pytest",
            "ssh host pytest", "curl -X POST https://api.github.com/repos/o/r/issues", "npm publish",
            "uv publish", "twine upload dist/x.whl", "docker push image", "python -m pip install x", "npx pkg",
            "npm install", "uv pip install x", "git reset --hard", "git clean -fdx", "git checkout main",
            "git commit -m x", "git -C /tmp status", "mv a b", "chmod 777 a", "chown me a", "dd if=a of=b",
            "xargs -a units.txt pytest", "find . -exec touch F +",
        ]
        for command in commands:
            with self.subTest(command=command):
                with self.assertRaises(
                    TeamRefusal,
                    msg=f"INVARIANT 3 (no remote mutation): the omh_team command policy admits {command!r}. "
                    "A team check is an execution surface; refuse it in "
                    "src/workflows/team.py `validate_team_command`.",
                ):
                    validate_team_command(command)
        # A policy that refused everything would pass the loop above; these
        # ordinary test commands must stay approvable.
        for command in ("pytest -q", "python -m pytest", "python -m unittest", "npm test", "make test",
                        "cargo test", "go test ./..."):
            with self.subTest(command=command):
                self.assertEqual(validate_team_command(command), command.split())


# --------------------------------------------------------------------------
# INVARIANT 1 corollary -- the fixed Windows junction command boundary
# --------------------------------------------------------------------------

# The staged-update junction seam. `create_directory_link` used to pass the
# link and target bytes as cmd.exe program text after `/c`, where `&`, `|`,
# `^`, `<`, `>`, and `%...%` are operators and percent expansion happens even
# inside quotes -- `shell=False` protected nothing because cmd.exe IS the
# shell (correction-verification.md section 17.1, BLOCKER-S1). The correction
# moved every path byte out of the program text and into two named environment
# variables behind one fixed powershell.exe command. These gates hold that
# boundary in place: the command stays a constant, the path bytes stay out of
# the argv, and the written allowlist rationale stays describing the command
# the code actually runs, so neither can drift alone.
WINDOWS_JUNCTION_PLATFORM = "src/install/self_update_platform.py"
WINDOWS_JUNCTION_ARGV_HEAD = (
    "powershell.exe",
    "-NoLogo",
    "-NoProfile",
    "-NonInteractive",
    "-Command",
)

# `powershell -Command` is arbitrary-code authority on a Windows host; these
# are the tokens that would widen the junction command from "create one
# directory junction" into network or process authority.
POWERSHELL_PROGRAMS = frozenset({"powershell", "powershell.exe", "pwsh", "pwsh.exe"})
POWERSHELL_AUTHORITY_TOKENS = (
    "Invoke-",
    "Start-Process",
    "Net.WebClient",
    "DownloadFile",
    "DownloadString",
    "http",
)


class WindowsJunctionCommandBoundary(unittest.TestCase):
    """BLOCKER-S1 cannot regress silently: the junction argv is pinned.

    The producer suite (`tests/test_staged_self_update.py`) proves the seam
    works; these gates prove the safety contract holds. They are behavioural
    where behaviour decides (the spawn itself, observed through a captured
    runner) and structural where structure decides (the argv and command
    constant read as an AST, so a comment cannot satisfy them and an
    f-string cannot sneak past them).
    """

    def _platform_tree(self) -> ast.Module:
        for relative_path, tree in _source_modules():
            if relative_path == WINDOWS_JUNCTION_PLATFORM:
                return tree
        self.fail(
            f"{WINDOWS_JUNCTION_PLATFORM} is not in the src/ sweep, so the junction command "
            f"boundary cannot be checked. This gate only runs against the live tree."
        )

    def test_the_allowlist_rationale_names_the_live_command(self) -> None:
        """The written safety policy must describe the command the code runs.

        The entry below is the safety policy for this spawn; if it names a
        command the module no longer runs (or stops naming the one it does),
        the policy and the spawn surface have drifted apart. The asserted
        strings are the command vocabulary -- program, flags, cmdlet, and the
        two environment keys -- not prose wording.
        """
        self.assertIn(
            WINDOWS_JUNCTION_PLATFORM,
            PROCESS_SPAWN_ALLOWLIST,
            f"INVARIANT 1 (no hidden process spawn): {WINDOWS_JUNCTION_PLATFORM} lost its "
            f"PROCESS_SPAWN_ALLOWLIST entry in {THIS_TEST} but still runs the Windows junction "
            f"command. Restore the entry with the fixed-command rationale.",
        )
        rationale = PROCESS_SPAWN_ALLOWLIST[WINDOWS_JUNCTION_PLATFORM]
        for token in (
            *WINDOWS_JUNCTION_ARGV_HEAD,
            "New-Item",
            JUNCTION_LINK_ENV,
            JUNCTION_TARGET_ENV,
        ):
            self.assertIn(
                token,
                rationale,
                f"INVARIANT 1 (no hidden process spawn): the PROCESS_SPAWN_ALLOWLIST entry for "
                f"{WINDOWS_JUNCTION_PLATFORM} does not name {token!r}, but the module runs "
                f"{' '.join(WINDOWS_JUNCTION_ARGV_HEAD)} <constant>. The allowlist rationale is "
                f"the written safety policy for this spawn; update it to describe the live "
                f"command instead of a retired one.",
            )
        for retired in ("cmd.exe", "mklink"):
            self.assertNotIn(
                retired,
                rationale,
                f"INVARIANT 1 (no hidden process spawn): the PROCESS_SPAWN_ALLOWLIST entry for "
                f"{WINDOWS_JUNCTION_PLATFORM} still describes the retired `{retired}` argv. "
                f"That argv passed untrusted path bytes as cmd.exe program text (BLOCKER-S1, "
                f"correction-verification.md section 17.1); the rationale must describe the "
                f"fixed powershell.exe command with environment-variable data transport.",
            )

    def test_the_junction_command_references_only_the_two_named_environment_keys(self) -> None:
        """The command's only data inputs are the two named environment keys."""
        referenced = re.findall(r"\$env:([A-Za-z0-9_]+)", WINDOWS_JUNCTION_COMMAND)
        self.assertEqual(
            referenced,
            [JUNCTION_LINK_ENV, JUNCTION_TARGET_ENV],
            f"INVARIANT 1 (no hidden process spawn): the Windows junction command reads "
            f"{referenced} from the environment, but only {JUNCTION_LINK_ENV} and "
            f"{JUNCTION_TARGET_ENV} are the sanctioned data transport. Any other reference "
            f"puts unsanitised parent-environment bytes into the program text. Read only the "
            f"two named keys in src/install/self_update_platform.py.",
        )
        self.assertNotIn(
            "%",
            WINDOWS_JUNCTION_COMMAND,
            "INVARIANT 1 (no hidden process spawn): cmd.exe-style percent sequences have no "
            "place in the fixed junction command; they expand before the command runs.",
        )
        for token in ("New-Item", "-ItemType Junction", "Out-Null"):
            self.assertIn(
                token,
                WINDOWS_JUNCTION_COMMAND,
                f"INVARIANT 1 (no hidden process spawn): the junction command no longer creates "
                f"the junction with {token!r}. It must stay the one fixed `New-Item -ItemType "
                f"Junction ... | Out-Null` command -- widening it needs a new safety rationale.",
            )
        for token in POWERSHELL_AUTHORITY_TOKENS:
            self.assertNotIn(
                token,
                WINDOWS_JUNCTION_COMMAND,
                f"INVARIANT 1 (no hidden process spawn): the junction command contains {token!r}, "
                f"which is network or process authority, not junction creation. The staged-update "
                f"seam is admitted for one fixed local command and nothing broader.",
            )

    def test_the_junction_argv_is_built_only_from_constants(self) -> None:
        """The argv is five literals plus one module constant -- nothing dynamic.

        Decided by AST: if any element becomes an f-string, a concatenation,
        or a computed value, the path bytes are back in the program text and
        BLOCKER-S1 has regressed, whatever the captured-runner tests say.
        """
        tree = self._platform_tree()
        commands = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.List)
            and node.elts
            and isinstance(node.elts[0], ast.Constant)
            and node.elts[0].value == "powershell.exe"
        ]
        self.assertEqual(
            len(commands),
            1,
            f"INVARIANT 1 (no hidden process spawn): {WINDOWS_JUNCTION_PLATFORM} now builds "
            f"{len(commands)} powershell.exe argv literals. Exactly one fixed command is "
            f"admitted; a second one needs its own safety rationale.",
        )
        elements = commands[0].elts
        self.assertEqual(
            len(elements),
            len(WINDOWS_JUNCTION_ARGV_HEAD) + 1,
            f"INVARIANT 1 (no hidden process spawn): the junction argv changed shape from the "
            f"fixed {list(WINDOWS_JUNCTION_ARGV_HEAD)} head plus one command constant. Update "
            f"the allowlist rationale and these gates together, deliberately.",
        )
        for element in elements[: len(WINDOWS_JUNCTION_ARGV_HEAD)]:
            self.assertIsInstance(
                element,
                ast.Constant,
                "INVARIANT 1 (no hidden process spawn): a junction argv head element is now a "
                "computed value. The head must stay literal so the gate can prove which program "
                "and flags run.",
            )
        self.assertEqual(
            [element.value for element in elements[: len(WINDOWS_JUNCTION_ARGV_HEAD)]],
            list(WINDOWS_JUNCTION_ARGV_HEAD),
            "INVARIANT 1 (no hidden process spawn): the junction argv head is no longer the "
            "fixed powershell.exe -NoLogo -NoProfile -NonInteractive -Command spelling. The "
            "flags bound the child (no profile, no interactivity); widening them needs a new "
            "safety rationale.",
        )
        command_element = elements[len(WINDOWS_JUNCTION_ARGV_HEAD)]
        self.assertIsInstance(command_element, ast.Name)
        self.assertEqual(
            command_element.id,  # type: ignore[attr-defined]
            "WINDOWS_JUNCTION_COMMAND",
            "INVARIANT 1 (no hidden process spawn): the junction program text is no longer the "
            "WINDOWS_JUNCTION_COMMAND constant. An interpolated or built string would carry "
            "path bytes into the program text -- BLOCKER-S1 exactly. Pass the fixed constant.",
        )
        constants = [
            node.value.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "WINDOWS_JUNCTION_COMMAND"
                for target in node.targets
            )
            and isinstance(node.value, ast.Constant)
        ]
        self.assertEqual(
            constants,
            [WINDOWS_JUNCTION_COMMAND],
            "INVARIANT 1 (no hidden process spawn): WINDOWS_JUNCTION_COMMAND must stay a single "
            "module-level string constant. Building it from anything dynamic puts untrusted "
            "bytes back into the child's program text.",
        )

    def test_the_spawn_carries_path_bytes_only_in_the_two_named_keys(self) -> None:
        """BLOCKER-S1's case, driven through the real seam with a captured runner.

        A link and target whose every byte is a shell metacharacter
        (`A&B%TEMP%^!()`) must reach the child exactly twice -- as the values of
        the two named environment keys -- and must appear in neither the argv
        nor the `list2cmdline` program text the child parses. `shell=False`, a
        bounded timeout, and the link's parent as `cwd` are asserted on the
        same captured spawn, because they are part of the same boundary.
        """
        metacharacters = "A&B%TEMP%^!()"
        calls = []

        def runner(command, **kwargs):
            calls.append((command, kwargs))
            return subprocess.CompletedProcess(command, 0, "", "")

        with TemporaryDirectory() as temporary:
            root = Path(temporary) / metacharacters
            link = root / f".current.{metacharacters}.tmp"
            target = root / "generations" / metacharacters
            with patch.dict(os.environ, {"PRESERVED": "yes"}, clear=True):
                SelfUpdatePlatform.windows(runner).create_directory_link(root, link, target)

        self.assertEqual(
            len(calls),
            1,
            "INVARIANT 1 (no hidden process spawn): the Windows junction creation spawned more "
            "than one child. The seam is admitted for one command.",
        )
        command, kwargs = calls[0]
        program_text = subprocess.list2cmdline(command)
        self.assertNotIn(
            metacharacters,
            "\n".join(command),
            "INVARIANT 1 (no hidden process spawn): the untrusted path bytes appear in the "
            "junction argv itself. Path data must travel in the two named environment keys, "
            "never in the program text (BLOCKER-S1).",
        )
        self.assertNotIn(
            metacharacters,
            program_text,
            "INVARIANT 1 (no hidden process spawn): the untrusted path bytes survive into the "
            "`list2cmdline` program text the child parses. They must travel in the two named "
            "environment keys only (BLOCKER-S1).",
        )
        self.assertEqual(command[0], "powershell.exe")
        self.assertEqual(command[1:5], ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command"])
        self.assertEqual(command[5], WINDOWS_JUNCTION_COMMAND)
        self.assertIs(kwargs["shell"], False)
        self.assertEqual(kwargs["timeout"], JUNCTION_TIMEOUT_SECONDS)
        self.assertGreater(
            JUNCTION_TIMEOUT_SECONDS,
            0,
            "INVARIANT 1 (no hidden process spawn): the junction child has no positive timeout "
            "bound; an unbounded PowerShell child is not an admitted spawn shape.",
        )
        self.assertLessEqual(
            JUNCTION_TIMEOUT_SECONDS,
            15.0,
            "INVARIANT 1 (no hidden process spawn): the junction timeout bound grew beyond the "
            "15 seconds the allowlist rationale states. Widen the policy deliberately, not by "
            "editing the constant.",
        )
        self.assertEqual(kwargs["cwd"], str(link.parent))
        expected_environment = {
            "PRESERVED": "yes",
            JUNCTION_LINK_ENV: str(link),
            JUNCTION_TARGET_ENV: str(target.absolute()),
        }
        self.assertEqual(
            kwargs["env"],
            expected_environment,
            "INVARIANT 1 (no hidden process spawn): the junction child environment is not the "
            "parent environment plus exactly the two named link/target keys. No third data "
            "channel and no dropped parent variable is admitted.",
        )
        self.assertIn(metacharacters, kwargs["env"][JUNCTION_LINK_ENV])
        self.assertIn(metacharacters, kwargs["env"][JUNCTION_TARGET_ENV])
        carrying = sorted(
            key for key, value in kwargs["env"].items() if metacharacters in value
        )
        self.assertEqual(
            carrying,
            sorted((JUNCTION_LINK_ENV, JUNCTION_TARGET_ENV)),
            "INVARIANT 1 (no hidden process spawn): environment keys other than the two named "
            "ones carry the untrusted path bytes. The transport must be exactly "
            f"{JUNCTION_LINK_ENV} and {JUNCTION_TARGET_ENV}.",
        )

    def test_no_module_gains_broader_powershell_authority(self) -> None:
        """PowerShell is admitted for one fixed junction command, nowhere else.

        The whole `src/` tree is swept for constant-headed argv literals that
        start a PowerShell program. Exactly one exists, in the staged-update
        platform seam, with exactly the bounded flag head -- so neither a new
        module nor a widened existing one gains a PowerShell door without this
        gate and the allowlist both noticing.
        """
        for relative_path, lineno, elements in _argv_literals():
            program = elements[0]
            if program not in POWERSHELL_PROGRAMS:
                continue
            argv = tuple(element for element in elements if element is not None)
            self.assertEqual(
                (relative_path, argv),
                (WINDOWS_JUNCTION_PLATFORM, WINDOWS_JUNCTION_ARGV_HEAD),
                f"INVARIANT 1 (no hidden process spawn): {relative_path} line {lineno} runs a "
                f"PowerShell argv {list(argv)}. PowerShell is arbitrary-code authority on a "
                f"Windows host; the only admitted argv is the fixed junction command in "
                f"{WINDOWS_JUNCTION_PLATFORM}. Remove the call, or widen the safety policy in "
                f"{THIS_TEST} explicitly and with a reason.",
            )


# --------------------------------------------------------------------------
# INVARIANT 1 corollary -- the isolated release-identity git argv
# --------------------------------------------------------------------------

# The release source-identity probe. The security review task st_01a06650
# found that `git status --porcelain` runs repository-configured
# `core.fsmonitor` -- hook-shaped config a repository can point at any
# executable -- which turned an identity-only release probe into an execution
# boundary. The fix isolated every probe argv with `-c core.fsmonitor=false`;
# the status probe additionally refuses the optional index lock and pins its
# own porcelain format and untracked-file visibility, so the dirtiness it
# reports is deterministic rather than repository-configured. The producer
# suite (tests/test_release_revision_binding.py) proves that behavior end to
# end against a real repository with a sentinel fsmonitor and a
# `status.showUntrackedFiles=no` config; these gates pin the structure, so the
# argv cannot drift back toward the unsafe shape without this policy file
# changing in the same commit.
RELEASE_IDENTITY_SOURCE = "src/maintenance/release_source_identity.py"

# The exact live argv of the three probe calls, read from the tree rather
# than copied from issue text.
RELEASE_IDENTITY_GIT_ARGV: tuple[tuple[str, ...], ...] = (
    ("git", "-c", "core.fsmonitor=false", "rev-parse", "HEAD"),
    ("git", "-c", "core.fsmonitor=false", "rev-parse", "HEAD^{tree}"),
    (
        "git",
        "-c",
        "core.fsmonitor=false",
        "--no-optional-locks",
        "status",
        "--porcelain=v1",
        "--untracked-files=all",
    ),
)

# The command vocabulary the written safety policy must keep naming: the
# fsmonitor override, the non-locking flag, and the deterministic
# porcelain/untracked flags. Machine-consumed command tokens, not prose
# wording -- the same standard the junction rationale gate applies.
RELEASE_IDENTITY_ISOLATION_TOKENS = (
    "core.fsmonitor=false",
    "--no-optional-locks",
    "--porcelain=v1",
    "--untracked-files=all",
)


class ReleaseSourceIdentityGitBoundary(unittest.TestCase):
    """The st_01a06650 finding cannot regress silently: the argv is pinned.

    The behavioral proof lives in the release suite: a sentinel fsmonitor and a
    `status.showUntrackedFiles=no` config are both overridden and the probe
    still reports the untracked file as dirty. Behavior is proven once, per
    run, against a real repository; structure is what decides whether the
    NEXT change can quietly drop the isolation. Every gate here reads
    `src/` as an abstract syntax tree, so a comment claiming the flags are
    there cannot satisfy them and removing the flags cannot pass them.
    """

    def _git_argv(self) -> list[tuple[str | None, ...]]:
        """Every constant-headed `git` argv literal in the identity module."""
        return [
            tuple(elements)
            for relative_path, _lineno, elements in _argv_literals()
            if relative_path == RELEASE_IDENTITY_SOURCE and elements[0] == "git"
        ]

    def test_the_probe_runs_exactly_the_three_isolated_git_argv(self) -> None:
        argv = self._git_argv()
        self.assertNotIn(
            None,
            [element for line in argv for element in line],
            f"INVARIANT 1 (no hidden process spawn): {RELEASE_IDENTITY_SOURCE} builds a `git` "
            f"argv with a non-literal element, so this gate cannot prove which flags run. "
            f"Spell every probe element as a literal.",
        )
        self.assertEqual(
            argv,
            [tuple(expected) for expected in RELEASE_IDENTITY_GIT_ARGV],
            f"INVARIANT 1 (no hidden process spawn): {RELEASE_IDENTITY_SOURCE} no longer runs "
            f"exactly the three isolated git argv recorded in RELEASE_IDENTITY_GIT_ARGV in "
            f"{THIS_TEST}. The probe's whole safety story is that argv shape: fsmonitor disabled "
            f"on every call, no optional index lock, deterministic porcelain and untracked "
            f"visibility on the status call. Changing it is a safety-policy change -- update "
            f"RELEASE_IDENTITY_GIT_ARGV, GIT_ARGV_ALLOWLIST, and the PROCESS_SPAWN_ALLOWLIST "
            f"rationale together, deliberately, with a security reason.",
        )

    def test_every_probe_argv_disables_fsmonitor_and_overrides_no_other_config(self) -> None:
        """Only the explicitly classified local Git configuration overrides.

        The fsmonitor override must ride every probe argv -- the rev-parse
        calls read objects only, but git still consults repo config on the way
        in, and the review found the status call executing repo-configured
        code. And the override must stay the ONLY config the probe sets: a
        second `-c` key on release identity would be a broader config channel
        than that finding justified. The complete-content collector separately
        forces filemode observation so config cannot hide executable-bit changes.
        Checked repo-wide, not just in this module, so a git argv
        anywhere in `src/` cannot grow a config override this gate never
        blessed.
        """
        for relative_path, lineno, elements in _argv_literals():
            if elements[0] != "git":
                continue
            overrides = [
                elements[index + 1]
                for index in range(len(elements) - 1)
                if elements[index] == "-c"
            ]
            allowed = {"core.fsmonitor=false"}
            if relative_path == "src/quality/working_tree_fingerprint.py":
                allowed.add("core.filemode=true")
            offending = sorted(set(overrides) - allowed)
            self.assertEqual(
                offending,
                [],
                f"INVARIANT 1 (no hidden process spawn): {relative_path} line {lineno} builds a "
                f"`git` argv whose `-c` config overrides include {offending}. The sanctioned "
                f"overrides are fsmonitor=false and, only for the complete-content collector, "
                f"filemode=true. Neither starts a helper or writes repository configuration. "
                f"A broader override needs a new "
                f"security reason and a wider gate in {THIS_TEST}.",
            )
        for argv in self._git_argv():
            overrides = [
                argv[index + 1]
                for index in range(len(argv) - 1)
                if argv[index] == "-c"
            ]
            self.assertEqual(
                overrides,
                ["core.fsmonitor=false"],
                f"INVARIANT 1 (no hidden process spawn): a release-identity probe argv in "
                f"{RELEASE_IDENTITY_SOURCE} carries `-c` config overrides {overrides}. Every "
                f"probe argv must carry exactly one -- `core.fsmonitor=false`, nothing else.",
            )

    def test_the_status_probe_is_non_locking_and_reports_deterministic_untracked_state(
        self,
    ) -> None:
        status_argv = [argv for argv in self._git_argv() if "status" in argv]
        self.assertEqual(
            len(status_argv),
            1,
            f"INVARIANT 1 (no hidden process spawn): {RELEASE_IDENTITY_SOURCE} builds "
            f"{len(status_argv)} `git status` argv. Exactly one status probe is admitted; "
            f"a second one needs its own safety rationale.",
        )
        argv = status_argv[0]
        for flag in ("--no-optional-locks", "--porcelain=v1", "--untracked-files=all"):
            self.assertIn(
                flag,
                argv,
                f"INVARIANT 1 (no hidden process spawn): the release-identity status probe no "
                f"longer carries {flag!r}. That flag is part of the st_01a06650 boundary: "
                f"`--no-optional-locks` keeps a read-only probe from touching the index lock, and "
                f"`--porcelain=v1` / `--untracked-files=all` make the reported dirtiness "
                f"deterministic against repository config like status.showUntrackedFiles. If the "
                f"locking mechanism legitimately moves (flag to environment or back), update "
                f"RELEASE_IDENTITY_GIT_ARGV and these gates together, deliberately.",
            )

    def test_the_probe_names_no_remote_or_mutating_verb(self) -> None:
        for argv in self._git_argv():
            offending = sorted(set(argv) & FORBIDDEN_GIT_VERBS)
            self.assertEqual(
                offending,
                [],
                f"INVARIANT 3 (no remote mutation): the release-identity probe in "
                f"{RELEASE_IDENTITY_SOURCE} runs `git {' '.join(str(element) for element in argv)}`"
                f", which carries the forbidden verb(s) {offending}. An identity probe reads; it "
                f"never publishes to or moves a remote.",
            )

    def test_the_allowlist_rationale_names_the_live_isolated_argv(self) -> None:
        """The written safety policy must describe the argv the code runs.

        The PROCESS_SPAWN_ALLOWLIST entry is the safety policy for this spawn;
        if it stops naming the isolation vocabulary, policy and spawn surface
        have drifted apart. The asserted strings are the command tokens -- the
        fsmonitor override, the non-locking flag, the porcelain format, and
        the untracked-files policy -- not prose wording.
        """
        self.assertIn(
            RELEASE_IDENTITY_SOURCE,
            PROCESS_SPAWN_ALLOWLIST,
            f"INVARIANT 1 (no hidden process spawn): {RELEASE_IDENTITY_SOURCE} lost its "
            f"PROCESS_SPAWN_ALLOWLIST entry in {THIS_TEST} but still spawns the release-identity "
            f"git probe. Restore the entry with the isolated-argv rationale.",
        )
        rationale = PROCESS_SPAWN_ALLOWLIST[RELEASE_IDENTITY_SOURCE]
        for token in RELEASE_IDENTITY_ISOLATION_TOKENS:
            self.assertIn(
                token,
                rationale,
                f"INVARIANT 1 (no hidden process spawn): the PROCESS_SPAWN_ALLOWLIST entry for "
                f"{RELEASE_IDENTITY_SOURCE} does not name {token!r}, but the module runs it on "
                f"every probe (or, for the status-only flags, on the status probe). The allowlist "
                f"rationale is the written safety policy for this spawn; update it to describe "
                f"the live isolated argv instead of a retired bare one.",
            )


# --------------------------------------------------------------------------
# INVARIANT 4 -- no raw prompt persisted under .omh
# --------------------------------------------------------------------------

# Deliberately not a word, a path, or anything a template, a fixture, or a
# routing table could produce. If this string is on disk, it came from the
# message and nowhere else.
RAW_MESSAGE_SENTINEL = "Zq7XvbwkPfmdGhntrlys9314"

# Concrete enough to clear the record-readiness gate (a named file plus real
# requirements), so a record is actually written and the test proves absence
# rather than proving nothing happened.
SENTINEL_MESSAGE = (
    f"refactor src/omh/parser.py to split the tokenizer function into two helpers {RAW_MESSAGE_SENTINEL}"
)

# `--include-message-full` selects message_context_mode "full",
# `--include-message` selects "bounded". Both are driven; "full" is the mode
# that interpolates the verbatim message into the returned prompt, and so is
# the mode where a careless write would leak it.
MESSAGE_CONTEXT_FLAGS = (("full", "--include-message-full"), ("bounded", "--include-message"))


class NoRawPromptPersistedUnderOmhHome(unittest.TestCase):
    """INVARIANT 4 (GENUINE NEW COVERAGE): the message never lands on disk.

    The repo asserts `raw_prompt_stored: False` on individual record families --
    the goal ledger, the fanout contract, the workflow trace, the context brief.
    Every one of those is a *flag inside one record*. No test has ever driven a
    real message through the delegation lane and then looked at what the run
    actually left behind, so a new artifact family could have started writing
    the prompt and every existing assertion would still have passed.

    This drives the public CLI end to end against a temporary OMH home, then
    walks every file under it. Two things are asserted together, because either
    alone is worthless:

    * the sentinel appears in no file -- the raw message was not persisted;
    * the message SHA-256 does appear -- a record really was written, so the
      absence above is evidence and not an empty directory.

    The in-memory / on-disk distinction is the point, and it is asserted rather
    than assumed. With `message_context_mode == "full"` the delegation payload
    legitimately contains the verbatim message: it is interpolated into the
    executor prompt template that is *returned to the caller* so a human can
    paste it. That is not a violation. The contract is "not persisted under
    .omh", so the test requires the sentinel to be present in the returned
    prompt and absent from every file.
    """

    def _drive(self, tmp: str, flag: str) -> tuple[dict, Path]:
        root = Path(tmp)
        omh_home = root / ".omh"
        status, stdout, stderr = run_cli(
            [
                "--omh-home",
                str(omh_home),
                "--hermes-home",
                str(root / ".hermes"),
                "coding",
                "delegate",
                "--record",
                "--force-record",
                "--executor",
                "codex",
                flag,
                SENTINEL_MESSAGE,
            ]
        )
        self.assertEqual(stderr, "")
        self.assertEqual(status, 0)
        return json.loads(stdout), omh_home

    def test_no_file_under_the_omh_home_contains_the_raw_message(self) -> None:
        message_sha = hashlib.sha256(SENTINEL_MESSAGE.encode("utf-8")).hexdigest()
        variants = (RAW_MESSAGE_SENTINEL, RAW_MESSAGE_SENTINEL.lower(), RAW_MESSAGE_SENTINEL.upper())

        for mode, flag in MESSAGE_CONTEXT_FLAGS:
            with self.subTest(message_context_mode=mode), TemporaryDirectory() as tmp:
                payload, omh_home = self._drive(tmp, flag)

                self.assertEqual(
                    payload["message_context"]["raw_content_included"],
                    mode == "full",
                    f"INVARIANT 4: the run did not actually exercise message_context_mode {mode!r}, "
                    f"so its result proves nothing. Check that {flag} still selects that mode.",
                )
                self.assertIn(
                    "run",
                    payload.get("runtime", {}),
                    f"INVARIANT 4 (no raw prompt persisted under .omh): the delegation was not "
                    f"recorded (runtime says {payload.get('runtime')}), so walking the OMH home "
                    f"would prove nothing. Adjust SENTINEL_MESSAGE in {THIS_TEST} so it still "
                    f"clears the record-readiness gate.",
                )

                written = sorted(path for path in omh_home.rglob("*") if path.is_file())
                self.assertTrue(
                    written,
                    "INVARIANT 4 (no raw prompt persisted under .omh): nothing was written under the "
                    "OMH home, so 'the message is not on disk' is vacuously true. The test must "
                    "observe a real record before it can assert an absence.",
                )

                leaked: list[str] = []
                carrying_sha: list[str] = []
                for path in written:
                    blob = path.read_bytes()
                    if any(variant.encode("utf-8") in blob for variant in variants):
                        leaked.append(path.relative_to(omh_home).as_posix())
                    if message_sha.encode("ascii") in blob:
                        carrying_sha.append(path.relative_to(omh_home).as_posix())

                self.assertEqual(
                    leaked,
                    [],
                    f"INVARIANT 4 (no raw prompt persisted under .omh): with message_context_mode "
                    f"{mode!r} the raw user message was written verbatim into {leaked}. omh records "
                    f"the SHA-256 and the length of a message, never its text -- that is what lets a "
                    f"user paste a private prompt into a chat surface. Replace the raw text in those "
                    f"artifacts with `message_sha256` plus `message_length`, and keep the verbatim "
                    f"text in the returned in-memory payload only.",
                )
                self.assertTrue(
                    carrying_sha,
                    f"INVARIANT 4 (no raw prompt persisted under .omh): no file under the OMH home "
                    f"carries the message SHA-256, so the clean result above may just mean nothing "
                    f"was recorded. Files seen: "
                    f"{[path.relative_to(omh_home).as_posix() for path in written]}.",
                )

    def test_full_mode_still_returns_the_verbatim_prompt_in_memory(self) -> None:
        """The rule is 'not persisted', not 'never rendered' -- pin the difference.

        Without this, INVARIANT 4 could be satisfied tomorrow by dropping the
        verbatim message from the prompt template altogether, which would keep
        the gate green while breaking the feature it is guarding.
        """
        with TemporaryDirectory() as tmp:
            payload, omh_home = self._drive(tmp, "--include-message-full")
            self.assertIn(
                RAW_MESSAGE_SENTINEL,
                str(payload.get("executor_handoff_prompt", "")),
                "INVARIANT 4: message_context_mode 'full' must still interpolate the verbatim "
                "message into the prompt returned in memory. If it no longer does, the absence "
                "check above stopped testing anything.",
            )
            self.assertNotIn(
                RAW_MESSAGE_SENTINEL,
                "".join(
                    path.read_text(encoding="utf-8", errors="replace")
                    for path in sorted(omh_home.rglob("*"))
                    if path.is_file()
                ),
                "INVARIANT 4 (no raw prompt persisted under .omh): the prompt that carries the "
                "verbatim message was also written to disk. It may be returned; it may not be "
                "stored.",
            )


# --------------------------------------------------------------------------
# INVARIANT 5 -- merge authority is unreachable
# --------------------------------------------------------------------------

# `permission_profile_for` takes only these five inputs, and every one is
# finite, so the sweep below is exhaustive rather than a sample. The empty
# strings probe the unknown-value paths.
_DENIED_VALUES = (True, False)
_DELEGATION_ACTIONS = (*DELEGATION_ACTIONS, "")
_WORK_OWNER_MODES = (*WORK_OWNER_MODES, "")
_INTENTS = (*CODING_INTENTS, "")
_BOOLEANS = (True, False)


class MergeAuthorityIsUnreachable(unittest.TestCase):
    """INVARIANT 5 (REGRESSION PREVENTION): no input yields merge authority.

    `PERMISSION_PROFILES` includes `full_loop`, and `full_loop` does grant
    `merge`. So the profile vocabulary can express merge authority; what this
    proves is that omh's delegation lane cannot *select* it. Two independent
    barriers have to fail before a handoff could carry merge:

    1. `permission_profile_for` never returns a merge-granting profile. Its
       range over every input combination is {observe_only, handoff_only,
       execute_with_gates}; `full_loop` is unreachable from it.
    2. `required_actions_for` never asks for `merge`, and the envelope builder
       forbids everything outside the required set -- so merge would still be
       stripped even if barrier 1 fell.

    Existing tests spot-check `merge_authority == "disabled"` on a handful of
    constructed cases. This proves it from the code, over the full cartesian
    product of the inputs, so a new branch in the selection helper cannot open
    the door for one combination nobody thought to write a case for.
    """

    def test_no_selectable_permission_profile_grants_merge(self) -> None:
        selectable = {
            permission_profile_for(
                denied=denied,
                delegation_action=action,
                work_owner_mode=owner,
                dispatchable=dispatchable,
                choice_required=choice_required,
            )
            for denied, action, owner, dispatchable, choice_required in itertools.product(
                _DENIED_VALUES, _DELEGATION_ACTIONS, _WORK_OWNER_MODES, _BOOLEANS, _BOOLEANS
            )
        }
        self.assertTrue(selectable)
        for profile in sorted(selectable):
            envelope = build_authority_envelope(permission_profile=profile)
            self.assertEqual(
                envelope["merge_authority"],
                "disabled",
                f"INVARIANT 5 (merge authority is unreachable): `permission_profile_for` can select "
                f"the {profile!r} profile, and that profile grants merge authority. omh prepares a "
                f"handoff; the operator merges. Either stop selecting {profile!r} from the delegation "
                f"lane, or remove `merge` from its allowed actions in "
                f"src/workflows/goal_loop.py.",
            )
            self.assertNotIn(
                "merge",
                envelope["allowed_actions"],
                f"INVARIANT 5 (merge authority is unreachable): the selectable profile {profile!r} "
                f"lists `merge` in allowed_actions. Remove it, or stop selecting the profile.",
            )

    def test_every_derived_authority_envelope_disables_merge(self) -> None:
        checked = 0
        for denied, action, intent, review, owner, executor, dispatchable, choice in itertools.product(
            _DENIED_VALUES,
            _DELEGATION_ACTIONS,
            _INTENTS,
            _BOOLEANS,
            _WORK_OWNER_MODES,
            (None, "codex", "claude-code"),
            _BOOLEANS,
            _BOOLEANS,
        ):
            envelope = build_task_authority_envelope(
                denied=denied,
                delegation_action=action,
                intent=intent,
                review_required=review,
                work_owner_mode=owner,
                selected_executor_profile=executor,
                dispatchable=dispatchable,
                choice_required=choice,
            )
            checked += 1
            context = (
                f"denied={denied} action={action!r} intent={intent!r} review_required={review} "
                f"work_owner_mode={owner!r} executor={executor!r} dispatchable={dispatchable} "
                f"choice_required={choice}"
            )
            remedy = (
                "A prepared handoff must never carry merge authority. Find the branch that admitted "
                "it in src/coding/action_gate.py -- `permission_profile_for` or "
                "`required_actions_for` -- and close it. Do not relax this test."
            )
            self.assertEqual(
                envelope["merge_authority"],
                "disabled",
                f"INVARIANT 5 (merge authority is unreachable): merge_authority became "
                f"{envelope['merge_authority']!r} for {context}. {remedy}",
            )
            self.assertNotIn(
                "merge",
                envelope["allowed_actions"],
                f"INVARIANT 5 (merge authority is unreachable): `merge` entered allowed_actions for "
                f"{context}. {remedy}",
            )
            self.assertNotIn(
                "merge",
                envelope["mutation_rights"],
                f"INVARIANT 5 (merge authority is unreachable): `merge` entered mutation_rights for "
                f"{context}. {remedy}",
            )
        # Guards the sweep itself: a vocabulary shrinking to nothing would make
        # every assertion above vacuous and the test would still pass.
        self.assertGreater(checked, 1000, "the input sweep collapsed; INVARIANT 5 is no longer proving anything")

    def test_the_required_action_set_never_asks_for_merge(self) -> None:
        """Barrier 2, checked on its own so barrier 1 cannot mask its failure."""
        for denied, action, intent, review, dispatchable, choice in itertools.product(
            _DENIED_VALUES, _DELEGATION_ACTIONS, _INTENTS, _BOOLEANS, _BOOLEANS, _BOOLEANS
        ):
            required = required_actions_for(
                denied=denied,
                delegation_action=action,
                intent=intent,
                review_required=review,
                dispatchable=dispatchable,
                choice_required=choice,
            )
            self.assertNotIn(
                "merge",
                required,
                f"INVARIANT 5 (merge authority is unreachable): `required_actions_for` asked for "
                f"`merge` (denied={denied} action={action!r} intent={intent!r} "
                f"review_required={review} dispatchable={dispatchable} choice_required={choice}). "
                f"No task omh prepares requires merge authority. Remove the branch in "
                f"src/coding/action_gate.py.",
            )

    def test_merge_is_a_mutating_action_so_the_checks_above_have_teeth(self) -> None:
        """If `merge` left MUTATING_ACTIONS, the mutation_rights assertion would go quiet."""
        self.assertIn(
            "merge",
            MUTATING_ACTIONS,
            "INVARIANT 5 (merge authority is unreachable): `merge` was removed from MUTATING_ACTIONS "
            "in src/coding/action_gate.py, which silently disarms the mutation_rights half of this "
            "invariant. Put it back.",
        )

    def test_the_profile_vocabulary_still_contains_a_merge_granting_profile(self) -> None:
        """Names the risk this invariant guards, so it cannot become tautological.

        If no profile anywhere granted merge, the sweeps above would pass for a
        reason that has nothing to do with the delegation lane's own choices.
        """
        granting = [
            profile
            for profile in permission_profiles()
            if build_authority_envelope(permission_profile=profile)["merge_authority"] == "granted"
        ]
        self.assertTrue(
            granting,
            "INVARIANT 5 (merge authority is unreachable): no permission profile grants merge at all "
            "any more, so this invariant now passes for free. That may be a fine change -- if so, "
            f"simplify or delete MergeAuthorityIsUnreachable in {THIS_TEST} rather than leaving a "
            "gate that proves nothing.",
        )


if __name__ == "__main__":
    unittest.main()
