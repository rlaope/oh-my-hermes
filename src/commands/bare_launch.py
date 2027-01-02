"""Bare `omh`: the top-level options and the launch of the OH-MY-HERMES terminal, without the command tree.

`omh.cli.main` reads an argv with only top-level options (`bare_launch_args`)
and runs the launch from here, so opening the terminal imports this module and
what the launch itself needs, not every subcommand module, and builds one
small parser instead of the whole command tree. The command parsers use the same top-level
options from `add_top_level_options`. Standalone help and version requests
are handled by the entry point before the launch parser runs.
"""

from __future__ import annotations

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import TYPE_CHECKING, NoReturn

from ..paths import OmhPaths, resolve_paths
from ..system.stdin_probe import stdin_is_tty

if TYPE_CHECKING:
    from ..tui.agent_switch import Link


def _paths(args: argparse.Namespace):
    return resolve_paths(args.omh_home, args.hermes_home, scope=getattr(args, "scope", None))


def add_top_level_options(parser: argparse.ArgumentParser) -> None:
    """The options `omh` takes before any subcommand; a bare launch takes nothing else."""
    parser.add_argument("--omh-home", default=None, help="Override the managed OMH home directory (default: ~/.omh).")
    parser.add_argument("--hermes-home", default=None, help="Override the target Hermes home directory (default: ~/.hermes).")
    parser.add_argument(
        "--scope",
        choices=("user", "project"),
        default=None,
        help="Choose default OMH/Hermes paths when explicit homes are not supplied.",
    )
    parser.add_argument(
        "--pretty",
        action="store_true",
        help="Print indented JSON for human reading (default is compact; OMH_JSON_PRETTY=1 also works).",
    )
    # Bare-launch pass-through to `hermes`. Hermes accepts all three at its own
    # top level (`hermes_cli/_parser.py`; `--profile`/`-p` is consumed before
    # its argparse runs), and no top-level OMH option claimed `-r`, `-c` or
    # `-p`, so the short forms carry over unchanged.
    #
    # These are the only top-level options a subcommand does NOT honour: they
    # open the terminal and nothing else. `main` rejects them alongside a
    # subcommand rather than ignoring them, because silently dropping `-p`
    # would run that subcommand against a different profile than was asked
    # for. The dests are prefixed because several subcommands define a
    # `--profile` of their own, and a subparser's defaults overwrite the
    # parent's values in the namespace they share.
    parser.add_argument(
        "-r",
        "--resume",
        dest="tui_resume",
        nargs="?",
        const="",
        default=None,
        metavar="SESSION",
        help="Bare launch only: reopen this Hermes session id in the terminal, or pick one when no id is given.",
    )
    parser.add_argument(
        "-c",
        "--continue",
        dest="tui_continue",
        nargs="?",
        const="",
        default=None,
        metavar="NAME",
        help="Bare launch only: continue the most recent Hermes session, or one named NAME.",
    )
    parser.add_argument(
        "-p",
        "--profile",
        dest="tui_profile",
        default=None,
        metavar="NAME",
        help="Bare launch only: open the terminal on this Hermes bot profile.",
    )
    # Not a Hermes flag either: it only stops this launch from reopening the session this terminal dropped
    # (`_claim_dropped_session`). `store_const` so it is None when absent, as `run_command`'s refusal reads it.
    parser.add_argument(
        "--new",
        dest="tui_new",
        action="store_const",
        const=True,
        default=None,
        help="Bare launch only: open a new session even when this terminal dropped one that would reopen by itself.",
    )
    parser.add_argument(
        "-w",
        "--worktree",
        dest="tui_worktree",
        action="store_const",
        const=True,
        default=None,
        help="Bare launch only: open the terminal in an isolated git worktree.",
    )
    parser.add_argument(
        "--antigravity",
        dest="tui_antigravity",
        action="store_const",
        const=True,
        help="Bare launch only: chat with Google's agy agent. --resume takes an agy or exact local Hermes ID.",
    )
    parser.add_argument(
        "--agy-account", dest="tui_agy_account", action="append", metavar="NAME",
        help="With --antigravity: pick one local agy account for this visit (Linux). Defaults to main.",
    )


_TUI_PASSTHROUGH_OPTIONS: tuple[tuple[str, str], ...] = (
    ("tui_resume", "--resume"),
    ("tui_continue", "--continue"),
    ("tui_profile", "--profile"),
    ("tui_new", "--new"),
    ("tui_worktree", "--worktree"),
    ("tui_antigravity", "--antigravity"),
    ("tui_agy_account", "--agy-account"),
)


class _NotBare(Exception):
    """The small parser refused the argv; `omh.commands.main`'s parser reads it and says why."""


class _BareParser(argparse.ArgumentParser):
    """Raises `_NotBare` where argparse would print an error and exit.

    `exit_on_error=False` is not enough: Python 3.11 reports an ambiguous
    abbreviation (`omh --p x`) through `error()` itself.
    """

    def error(self, message: str) -> NoReturn:
        raise _NotBare(message)


def bare_launch_args(argv: list[str]) -> argparse.Namespace | None:
    """The parsed top-level options when `argv` is a bare launch; None for anything `omh.commands.main` must read.

    A bare launch is an argv the top-level options account for entirely.
    One that names a subcommand, asks for help or the version, or does not
    parse here is None, and the full parser reads it, errors included, so
    every message is the one it always was: this parser prints nothing.
    """
    parser = _BareParser(prog="omh", add_help=False)
    add_top_level_options(parser)
    try:
        args, unknown = parser.parse_known_args(argv)
    except _NotBare:
        return None
    args._argv = argv  # As in commands.main: a literal `omh` is distinct from a launch with any options.
    return None if unknown else args


def run_bare_launch(args: argparse.Namespace) -> int:
    """Open the terminal for a bare launch; the welcome text when there is nothing to launch.

    `--new` only says not to reopen a dropped session, so it is refused beside `--resume` or `--continue`.
    """
    if getattr(args, "tui_antigravity", None):
        return _run_antigravity(args)
    if getattr(args, "tui_agy_account", None) is not None:
        print("omh: --agy-account requires --antigravity.", file=sys.stderr)
        return 2
    if getattr(args, "tui_new", None) and (
        getattr(args, "tui_resume", None) is not None or getattr(args, "tui_continue", None) is not None
    ):
        print("omh: --new opens a new session and cannot be combined with --resume or --continue.",
              file=sys.stderr)
        return 2
    if getattr(args, "tui_worktree", None) and (
        getattr(args, "tui_resume", None) is not None or getattr(args, "tui_continue", None) is not None
    ):
        print("omh: --worktree opens a new worktree session and cannot be combined with --resume or --continue.",
              file=sys.stderr)
        return 2
    if getattr(args, "_argv", None) == [] and stdin_is_tty() and sys.stdout.isatty():
        preferred = _preferred_antigravity(args)
        if preferred is not None:
            return _run_antigravity(args, preferred)
    launched = _launch_hermes_tui(args)
    if launched is not None:
        return launched
    _print_welcome()
    return 0


def _antigravity_paths(args: argparse.Namespace) -> OmhPaths | None:
    """Select the exact homes shown at consent, including Hermes' sticky profile."""
    paths = _paths(args)
    home = _shared_launch_home(paths.hermes_home, args.tui_profile)
    return replace(paths, omh_home=_tui_omh_home(args, paths), hermes_home=home) if home is not None else None


def _preferred_antigravity(args: argparse.Namespace) -> OmhPaths | None:
    """A saved choice is for a fresh visit only. Never redirect a relaunch or an interrupted conversation."""
    from ..tui.agent_preferences import load_preferences
    from ..tui.launch import PICK_SESSION_ENV, UPDATED_ENV, WORKTREE_LAUNCH_ENV

    if any(os.environ.get(key) for key in (UPDATED_ENV, PICK_SESSION_ENV, WORKTREE_LAUNCH_ENV,
                                           "HERMES_TUI_RESUME", "HERMES_TUI_GATEWAY_URL")):
        return None
    paths = _antigravity_paths(args)
    if paths is None:
        return None
    # Use the pair a fresh TUI receives, without building its profile or borrowing another home's opt-in.
    own, use_own = _own_runtime_choice(args, paths)
    preferred = replace(paths, hermes_home=own) if use_own else paths
    if load_preferences(preferred, "hermes").get("default_agent") != "antigravity":
        return None
    # Preview only. The normal Hermes launch checks its prerequisites and owns the actual claim under lock.
    if _auto_resume_applies(args, paths):
        from ..tui.live_sessions import resumable

        homes = {str(paths.hermes_home)}
        if own is not None:
            homes.add(str(own))
        try:
            cwd = os.getcwd()
        except OSError:
            cwd = ""
        if resumable(paths.omh_home, hermes_homes=homes, cwd=cwd, environ=os.environ) is not None:
            return None
    return preferred


def _run_antigravity(args: argparse.Namespace, paths: OmhPaths | None = None) -> int:
    """Google's agy in this terminal, then the OMH TUI when the person asked for Hermes there (`/hermes`)."""
    from ..tui.agent_switch import Link, valid_resume
    from ..tui.antigravity import run
    from ..tui.antigravity_accounts import MAIN, valid_name

    selected = getattr(args, "tui_agy_account", None) or [MAIN]
    if len(selected) != 1 or not valid_name(selected[0]):
        print("omh: use one --agy-account NAME: 1–32 lowercase letters, digits or hyphens, starting with a letter. "
              "The names accounts and context are reserved.", file=sys.stderr)
        return 2
    explicit = paths is None
    paths = paths or _antigravity_paths(args)  # Never reselect a different home after consulting its default.
    if paths is None or any(getattr(args, dest, None) is not None for dest in ("tui_new", "tui_worktree", "tui_continue")) or (
        args.tui_resume is not None and not valid_resume(args.tui_resume)
    ):
        print("omh: --antigravity takes --agy-account NAME, --resume ID (agy or Hermes) and -p NAME.", file=sys.stderr)
        return 2
    # Save preferences in the same home a bare launch reads. Resumes still search both stores.
    own, use_own = _own_runtime_choice(args, paths)
    if explicit and args.tui_resume is None and use_own:
        paths = replace(paths, hermes_home=own)
    result = run(paths, args.tui_resume, account=selected[0], other=own,
                 shell=("omh", *_home_argv(args), "--antigravity"))
    if not isinstance(result, Link):
        return result
    # Only an explicit /hermes reaches here. Never forward the Google ID to Hermes.
    args.tui_antigravity = args.tui_agy_account = None
    args.tui_resume = result.hermes
    args.tui_new = not result.hermes
    args.tui_handoff = result
    launched = _launch_hermes_tui(args)
    if launched is None:
        print("omh: could not open the Hermes TUI. No handoff sent.", file=sys.stderr)
        return 1
    return launched


def _print_welcome() -> None:
    print(
        """OMH - oh-my-hermes

Start here:
  omh setup     Connect OMH to Hermes
  omh           Open the OMH terminal, then describe what you need

The terminal opens only in an interactive shell with Hermes installed.
If Hermes is missing, install Hermes Agent first, then run `omh setup`.
If you just removed OMH, run `omh setup` to connect it again.

Need help? Run `omh doctor` to check setup or `omh --help` for all commands."""
    )


def _run_startup_update_check(args: argparse.Namespace) -> None:
    """Compare the local install against upstream `main` and act per `omh update-check`.

    Opt-in only: `update_check.mode` defaults to `off`, which returns before
    any network attempt. Runs synchronously, right before exec'ing `hermes`,
    because that exec hands the terminal to a separate process -- there is no
    "after the TUI paints" moment left in this process to report a result in,
    so the whole probe has to fit inside its own bounded timeout ahead of the
    handoff rather than racing it. Any failure here is a silent skip; it must
    never block, delay beyond that bound, or crash the launch.

    The except clause is deliberately wider than `OSError` alone: it is the
    same "corrupt on-disk JSON" shape `local_store.read_json_object_result`
    already classifies, kept here only as a backstop in case a future reader
    on this path stops going through it -- `evaluate_update_check`'s own
    readers no longer raise on a corrupt `setup-profile.json`/state/cache
    file, so a user who never opted into this check must never see a launch
    traceback from one.
    """
    from ..maintenance.update_check import evaluate_update_check, format_notice_line

    paths = _paths(args)
    try:
        result = evaluate_update_check(paths)
    except (OSError, ValueError, json.JSONDecodeError):
        return
    if result.get("should_auto_update"):
        _run_auto_update(args, paths, result)
        return
    # Only a fresh probe prints a notice. Reusing the cache inside the same
    # interval would otherwise reprint the same "behind"/"inconclusive" line
    # on every launch until the interval elapses -- once per interval is the
    # documented cadence (docs/INSTALLATION.md, "Startup update check").
    if result.get("checked"):
        notice = format_notice_line(result)
        if notice:
            print(notice)


# `omh update` streams pip/npm/brew output and can take minutes on the
# preview channel (`commands/setup.py:_run_command_package_self_update`); this
# bounds that wait instead of letting a hung download block the launch
# forever.
_AUTO_UPDATE_SUBPROCESS_TIMEOUT_SECONDS = 600.0


def _auto_update_started_line(result: dict[str, object]) -> str:
    """What `auto` says before it spends the launch on an update.

    `notify` mode already prints why the launch is not current
    (`maintenance/update_check.py:format_notice_line`); `auto` used to print
    nothing at all and simply hold the terminal for however long `omh
    update` took, which reads as a hung launch rather than as a running
    update. Same sentence shape as the `notify` notice, so the two modes
    read as one voice.
    """
    local = str(result.get("local_commit", ""))[:7] or "unknown"
    remote = str(result.get("remote_commit", ""))[:7] or "unknown"
    channel = str(result.get("channel", "")) or "unknown"
    return f"OMH Auto Update: {local} -> {remote} ({channel} channel); running `omh update`."


def _auto_update_complete_line(paths) -> str:
    """What `auto` says once the update subprocess has succeeded.

    The version comes from the record `omh update` just rewrote
    (`commands/setup.py`), not from this process: this process is still
    running the pre-update package, and its own `__version__` would report
    the version the update just replaced. The OMH TUI the launch opens next
    is a new process that imports the updated package, so the line names
    the version its banner is about to show.
    """
    from ..maintenance.update_check_state import read_runtime_state

    version = str(read_runtime_state(paths).get("version", "") or "").strip()
    if version:
        return f"OMH Auto Update complete: omh {version} is installed."
    return "OMH Auto Update complete."


def _run_auto_update(args: argparse.Namespace, paths, result: dict[str, object]) -> None:
    """Auto mode: reuse `omh update`'s own code path, never a reimplementation.

    Spawns `omh update --no-interactive` as a real subprocess rather than
    calling `cmd_update()` in-process. `cmd_update()` can re-enter itself via
    `commands/setup.py:_reentry_argv_with_command_package_updated()`, which
    reads the real process's `sys.argv[1:]` -- not the synthesized
    `update_argv` below. Calling it in-process left `sys.argv` at whatever
    bare `omh` was launched with (empty), so that re-entry became `python -m
    omh.cli --command-package-updated` with no `update` subcommand, exited 2,
    and the post-update half (managed skills, plugin bundle, widgets,
    registration, `release_source_commit`) never ran. A real subprocess gives
    that re-entry its own correct `sys.argv`.

    `--no-interactive` states what this launch is, a background run that
    must never wait on a prompt. Update asks nothing today, so it changes
    nothing; it stays so a prompt added later cannot block a launch.

    The attempt announces itself on stdout and says so again when it lands
    (`_auto_update_started_line`, `_auto_update_complete_line`), because the
    launch is held for the whole subprocess: an unannounced wait of minutes
    is indistinguishable from a hung launch.

    A non-blocking lock keeps two simultaneous launches from auto-updating at
    once; losing the race is a silent skip, not a retry. A failed update is
    reported once (so the user is not left guessing) and never retried before
    the next `evaluate_update_check` interval -- `_run_startup_update_check`
    only reaches here on a fresh "behind" outcome, so a cached one from
    within the same interval never re-triggers this. On success, the cache is
    re-anchored so a launch later in the same interval reads it as resolved
    instead of still "behind".
    """
    from ..installer import OmhError
    from ..local_store import FileLockTimeout
    from ..maintenance.update_check import acquire_auto_update_lock, refresh_cache_after_auto_update

    try:
        with acquire_auto_update_lock(paths):
            # Announced only after the lock is held: a launch that loses the
            # race skips silently and must not claim an update it never ran.
            print(_auto_update_started_line(result))
            # --omh-home/--hermes-home/--scope are TOP-LEVEL parser options
            # (defined before `add_subparsers`), so they must precede the
            # "update" subcommand token, not follow it.
            update_argv: list[str] = []
            if getattr(args, "omh_home", None):
                update_argv += ["--omh-home", str(args.omh_home)]
            if getattr(args, "hermes_home", None):
                update_argv += ["--hermes-home", str(args.hermes_home)]
            if getattr(args, "scope", None):
                update_argv += ["--scope", str(args.scope)]
            update_argv += ["update", "--no-interactive"]
            # Fail fast on a malformed argv rather than handing it to a
            # subprocess that can only report it as an opaque exit code.
            from .main import build_parser  # the whole command tree, only on this rare path

            build_parser().parse_args(update_argv)
            # `-P`: the launch may happen inside a source checkout whose
            # top-level `omh/` shim would otherwise sit at sys.path[0] and run
            # the checkout instead of this installed package.
            completed = subprocess.run(
                [sys.executable, "-P", "-m", "omh.cli", *update_argv],
                timeout=_AUTO_UPDATE_SUBPROCESS_TIMEOUT_SECONDS,
            )
            if completed.returncode == 0:
                refresh_cache_after_auto_update(paths)
                print(_auto_update_complete_line(paths))
            else:
                print(
                    f"omh: update-check auto-update failed (exit {completed.returncode})",
                    file=sys.stderr,
                )
    except FileLockTimeout:
        return
    except (OmhError, OSError, subprocess.TimeoutExpired) as exc:
        print(f"omh: update-check auto-update failed: {exc}", file=sys.stderr)


def _hermes_passthrough_argv(args: argparse.Namespace, *, tui: bool = False) -> list[str]:
    """The bare-launch flags forwarded to `hermes`, in one fixed order.

    Every value is its own argv element: nothing is interpolated into a string
    and nothing goes through a shell. `--tui` goes right after the profile
    that selects the home, for the OMH TUI attempt and for the fallback to
    Hermes' own TUI (`_run_hermes_fallback`).
    """
    argv: list[str] = []
    profile = getattr(args, "tui_profile", None)
    if profile:
        argv += ["--profile", profile]
    if tui:
        argv.append("--tui")
    if getattr(args, "tui_worktree", None):
        argv.append("--worktree")
    resume = getattr(args, "tui_resume", None)
    if resume:
        argv += ["--resume", resume]
    continued = getattr(args, "tui_continue", None)
    if continued is not None:
        argv.append("--continue")
        if continued:
            argv.append(continued)
    return argv


def _print_exit_card(
    args: argparse.Namespace,
    paths,
    started_at: float,
    ended_at: float,
    returncode: int,
    closed: tuple[str, str, tuple[str, ...]] = ("", "", ()),
    hermes_home: Path | None = None,
) -> None:
    """Print the OMH exit card after the TUI's own epilogue: the session's title and the `omh` way back.

    `hermes_home` is the home the TUI opened on when it is not the resolved
    one (the TUI's own runtime home, `tui/own_runtime.py`).

    When the OMH TUI closed the session it exited `CLOSED_EXIT`, so Hermes'
    launcher printed no exit summary and the card is the only one: the title
    and `omh --resume <id>` (`hermes_resume.exit_card_lines`). Hermes' own
    terminal (the fallback) still prints its summary first, naming
    `hermes --tui --resume <id>`, and the card follows it. A session nothing
    was said in gets one line saying there is nothing to resume.

    `closed` is the session id and Hermes home the OMH TUI recorded, with the
    sessions it had open before that one (`tui.launch.closed_session`); when
    nothing was said in the last one (a `/new` just before quitting), the card
    names the newest earlier one that has messages. Without a record, the
    session that ended with the child is recovered from the state database's
    end stamps (`resumable_session_id`), in the home and profile this launch
    named.

    Only the two exit codes Hermes itself treats as a normal close print
    anything, matching the condition its own epilogue uses. Everything else is
    best effort: this runs after the person's session has ended, so it must
    not raise and must not change the code the launcher returns. Whatever it
    cannot resolve, it prints nothing for.

    stdout being a TTY is already settled: `_launch_hermes_tui` returns before
    launching anything when it is not, so no child ran and this is never
    reached.
    """
    if returncode not in (0, 130):
        return
    from pathlib import Path

    from ..maintenance.hermes_resume import (
        NOTHING_SAID_LINE,
        exit_card_lines,
        hermes_state_db_path,
        resumable_session_id,
    )

    profile = getattr(args, "tui_profile", None) or None
    session_id, recorded_home, earlier = closed
    hermes_home = Path(recorded_home) if session_id else hermes_home
    try:
        if session_id:
            db_path = Path(hermes_home) / "state.db"
        else:
            db_path = hermes_state_db_path(hermes_home or paths.hermes_home, profile)
            session_id = resumable_session_id(db_path, started_at, ended_at) or ""
        lines = exit_card_lines(db_path, session_id, profile)
        for opened in reversed(earlier) if lines == [NOTHING_SAID_LINE] else ():
            said = exit_card_lines(db_path, opened, profile)
            if said and said != [NOTHING_SAID_LINE]:
                lines = said
                break
        if lines and lines != [NOTHING_SAID_LINE]:
            print()  # apart from the transcript above it, or Hermes' epilogue after its own terminal
        for line in lines:
            print(line)
    except (OSError, ValueError):
        return


def _launch_hermes_tui(args: argparse.Namespace) -> int | None:
    """Open the OH-MY-HERMES terminal: bare `omh` opens the OMH TUI.

    The oh-my-zsh contract, applied here: the wrapper's bare name IS the
    styled experience. This runs the user's own `hermes` binary with the
    three session flags the bare launch passes through
    (`_hermes_passthrough_argv`) -- a user-invoked local launch, not
    background dispatch. When the OMH TUI can run here (`_run_terminal`), the
    launch adds `--tui` to those flags and `HERMES_TUI_DIR` to the
    environment, so Hermes' launcher starts the OMH frontend in place of its
    own; when it cannot, or it asks for the fallback (`FALLBACK_EXIT` and the
    sentinel file), the launch opens Hermes' own terminal instead
    (`_run_hermes_fallback`). No terminal or no Hermes install means there is
    nothing to launch, and the caller falls back to the welcome text.

    The child's start and end wall-clock times are recorded because they are
    the only handle OMH has on which session closed with it: see
    `maintenance/hermes_resume.py` for why the id cannot be read any other
    way.
    """
    import shutil

    if not stdin_is_tty() or not sys.stdout.isatty():
        return None
    hermes = shutil.which("hermes")
    if not hermes:
        return None
    paths = _paths(args)
    handoff: Link | None = getattr(args, "tui_handoff", None)  # a switch from another agent (`_run_antigravity`)
    if handoff is None:
        _run_startup_update_check(args)
        if _auto_resume_applies(args, paths):
            _claim_dropped_session(args, paths)
        tui_home = _own_runtime_home(args, paths)
    elif handoff.hermes:
        # The exact owner was established before agy opened. Do not guess again or fail over to a different home.
        tui_home = None
        if not _same_home(handoff.paths.hermes_home, _shared_launch_home(Path(paths.hermes_home), args.tui_profile)):
            other = _own_claim_home(args, paths)
            if not other or not _same_home(other, handoff.paths.hermes_home):
                return None
            tui_home = _prepared_own_home(args, paths)
            if tui_home is None:
                return None
    else:
        # A new Hermes conversation belongs to the normal runtime, not a dropped session in that folder.
        tui_home = _own_runtime_home(args, paths)
        if tui_home is not None:
            handoff.paths = replace(handoff.paths, hermes_home=tui_home)
    started_at = time.time()
    closed: list[tuple[str, str, tuple[str, ...]]] = []
    relaunch: list[tuple[Path, str]] = []
    # What runs after the TUI exits, imported now: `sys.path` may go through `current`, which an update can move
    # under the TUI, and an import after that would load the new generation's files beside this one's.
    from ..install import generation_hold, self_update  # noqa: F401
    from ..maintenance import hermes_resume  # noqa: F401

    try:
        returncode = _run_terminal(hermes, args, paths, closed, relaunch, hermes_home=tui_home)
    except (OSError, KeyboardInterrupt):
        return None
    if relaunch:
        # The TUI asked to restart on the generation `omh update` installed under it: that one prints the card.
        generation, updated = relaunch[0]
        return _relaunch_installed(args, generation, closed[0] if closed else ("", "", ()), updated)
    _print_exit_card(args, paths, started_at, time.time(), returncode, closed[0] if closed else ("", "", ()),
                     hermes_home=tui_home)
    return returncode


def _auto_resume_applies(args: argparse.Namespace, paths) -> bool:
    """Whether this launch may reopen the session this terminal dropped (path A).

    Only a bare launch that names no session of its own (no `--resume`, `--continue`, `--new` or
    `--worktree`), with `auto_resume.mode` on and `OMH_AUTO_RESUME` not `0`. Both terminal ends are already settled by
    the caller.
    """
    if any(getattr(args, name, None) is not None for name in ("tui_resume", "tui_continue")):
        return False
    if getattr(args, "tui_new", None) or getattr(args, "tui_worktree", None):
        return False
    from ..maintenance.auto_resume_state import auto_resume_enabled

    return auto_resume_enabled(_tui_omh_home(args, paths), os.environ)


def _shared_launch_home(shared: Path, profile: str | None) -> Path | None:
    """The Hermes home a launch on the shared gateway opens, picked as Hermes' own launcher picks it
    (`hermes_cli/main.py:_apply_profile_override`, `hermes_cli/profiles.py:resolve_profile_env`): `-p default` is
    the root, `-p NAME` is `<root>/profiles/<name>`; without `-p`, a profile-shaped home is itself, and a root opens
    the profile its sticky `active_profile` names (`default` or none: the root). None for a name that cannot be a
    directory (Hermes refuses it itself)."""
    from ..maintenance.hermes_resume import hermes_profile_home
    from ..tui.own_runtime import hermes_root

    root = hermes_root(shared)
    name = profile
    if name is None:
        if shared.parent.name == "profiles":
            return shared
        try:
            name = (shared / "active_profile").read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            name = ""
    name = name.strip()
    if not name or name.casefold() == "default":
        return root
    return hermes_profile_home(root, name.lower())


def _resume_homes(args: argparse.Namespace, paths) -> set[str]:
    """The shared Hermes home this launch opens, as a set to claim a dropped session from: the one Hermes' launcher
    picks (`_shared_launch_home`: the `-p` profile, else the sticky `active_profile`, else the resolved home). A home
    it never reaches, such as the root while a sticky profile is set, is never searched: the entry would be used up
    by a launch that opens somewhere else. The TUI's own runtime home joins per claim (`_claim_dropped_session`).
    """
    opened = _shared_launch_home(Path(paths.hermes_home), getattr(args, "tui_profile", None))
    return {str(opened)} if opened is not None else set()


def _own_claim_home(args: argparse.Namespace, paths) -> Path | None:
    """The TUI's own runtime home when this launch could open a session there at all (no `-p`, no `--hermes-home`,
    not Windows); None otherwise. Whether it may is settled only for a session of that home that would win
    (`_own_home_allowed`)."""
    if os.name == "nt" or getattr(args, "hermes_home", None) or getattr(args, "tui_profile", None):
        return None
    from ..tui.own_runtime import tui_home_path

    return tui_home_path(Path(paths.hermes_home))


_OWN_HOME_CHECKED = "_omh_own_home_checked"


def _own_home_allowed(args: argparse.Namespace, paths) -> bool:
    """Whether the TUI's own runtime home may open a claimed session, decided read-only before the claim
    (`own_runtime.preflight_tui_home`: the root files readable as UTF-8, no messaging token under the root config's
    `platforms:`); nothing is built or written. A refusal says why in one line and is kept as this launch's answer
    for the home, so the launch opens on the shared gateway without saying it twice. The home is built only after a
    claim picked it (`_own_runtime_home`)."""
    prepared = getattr(args, _OWN_HOME_PREPARED, None)
    if prepared is not None:
        return prepared[0] is not None
    checked = getattr(args, _OWN_HOME_CHECKED, None)
    if checked is not None:
        return checked
    from ..tui.own_runtime import preflight_tui_home

    try:
        credentials = preflight_tui_home(Path(paths.hermes_home))
    except (OSError, ValueError) as error:
        _refuse_own_home(args, _own_home_failed_line(error))
        return False
    if credentials:
        _refuse_own_home(args, _own_home_messaging_line(credentials))
        return False
    setattr(args, _OWN_HOME_CHECKED, True)
    return True


def _refuse_own_home(args: argparse.Namespace, line: str) -> None:
    print(line, file=sys.stderr)
    setattr(args, _OWN_HOME_PREPARED, (None,))


def _own_home_failed_line(error: BaseException) -> str:
    return f"omh: could not prepare the TUI's own runtime home ({error}); opening on the shared gateway."


def _own_home_messaging_line(credentials: tuple[str, ...]) -> str:
    return (f"omh: the root config.yaml connects a messaging platform ({', '.join(credentials)}), which the TUI's own "
            "runtime must not poll beside the bots' gateway; opening on the shared gateway.")


# A claimed session nothing was said in is skipped and the next one claimed; each claim marks its entry `resumed`,
# so this only bounds the work, it never decides an outcome.
_MAX_RESUME_CLAIMS = 16
# The environment and strictness a launch claimed with, for the shared-only claim after an own-home build failure.
_RESUME_CLAIM_CONTEXT = "_omh_resume_claim_context"


def _claim_dropped_session(args: argparse.Namespace, paths, environ=None, *, strict_keys: bool = False) -> str:
    """The id of the session this terminal (else this folder) dropped, claimed so no other reopen takes it; "".

    Claimed through `tui.live_sessions.claim_resumable` under its lock, so the entry is `resumed` before Hermes
    opens it: a resume Hermes refuses (the TUI exits 1 having said why) is never tried again. A session nothing was
    said in has nothing to reopen (Hermes keeps no such session) and is skipped. A hit sets `args.tui_resume` and
    `args.tui_resume_home`, the Hermes home it was claimed from, which `_own_runtime_home` opens; it prints one line
    naming the session (its title, else its folder) and the way to a new one. `strict_keys` (the unattended shell
    hook) refuses the folder fallback for a session another terminal's key holds.
    """
    if getattr(args, "tui_worktree", None):
        return ""
    from ..maintenance.hermes_resume import _session_card_row
    from ..tui.live_sessions import claim_resumable, pending, resumable

    environ = os.environ if environ is None else environ
    # Kept for `_own_runtime_home`, which claims again among the shared homes when the own home fails to build.
    setattr(args, _RESUME_CLAIM_CONTEXT, (environ, strict_keys))
    omh_home = Path(_tui_omh_home(args, paths))
    shared = _resume_homes(args, paths)
    own = _own_claim_home(args, paths)
    try:
        cwd = os.getcwd()
    except OSError:
        cwd = ""
    raced = False
    for _ in range(_MAX_RESUME_CLAIMS):
        homes = set(shared)
        if own is not None:
            # Read only: which entry would win were the own home searched too. Only an own-home winner is checked
            # (read-only), and only an allowed one adds the home; the claim then selects again under the lock.
            preview = resumable(omh_home, hermes_homes=shared | {str(own)}, cwd=cwd, environ=environ,
                                strict_keys=strict_keys)
            if preview is None:
                pending(omh_home)  # sweep owners that died, so `live-pids` stops naming them; claims nothing
                return ""
            if _same_home(preview["hermes_home"], own):
                if not _own_home_allowed(args, paths):
                    own = None  # the own home's winner cannot open here: choose among the shared homes only
                    continue
                homes.add(str(own))
        entry = claim_resumable(omh_home, hermes_homes=homes, cwd=cwd, environ=environ, strict_keys=strict_keys)
        if entry is None:
            if own is None or raced:
                return ""
            # Another launch may have claimed the previewed winner first: look once more, since a session of the
            # own home the preview passed over may win now. Once only, so a store lock that keeps giving up (the
            # claim's ~2 s bound) cannot hold the launch for many rounds.
            raced = True
            continue
        session_id = str(entry["session_id"])
        card = _session_card_row(Path(entry["hermes_home"]) / "state.db", session_id)
        if card is None or (isinstance(card, tuple) and card[1] == 0):
            continue  # nothing was said in it (Hermes stores the row with the first prompt)
        title = card[0] if isinstance(card, tuple) and card[0].isprintable() else ""
        named = title or str(entry.get("cwd") or "")
        where = f"{session_id}, {named}" if named else session_id
        print(f"omh: reopening the session this terminal left ({where}); run `omh --new` for a new one.",
              file=sys.stderr)
        args.tui_resume = session_id
        args.tui_resume_home = str(entry["hermes_home"])
        return session_id
    return ""


def _same_home(left: str | Path, right: str | Path) -> bool:
    try:
        return os.path.realpath(left) == os.path.realpath(right)
    except (OSError, ValueError):
        return False


def _own_runtime_choice(args: argparse.Namespace, paths: OmhPaths) -> tuple[Path | None, bool]:
    """The own home eligible for recovery, and whether a fresh launch selects it. No build or refresh."""
    from ..skin_pack import RUNTIME_OWN, effective_runtime

    home = _own_claim_home(args, paths)
    return home, home is not None and effective_runtime(paths.omh_home) == RUNTIME_OWN


def _own_runtime_home(args: argparse.Namespace, paths) -> Path | None:
    """The TUI's own Hermes runtime home when this launch opens there, built or refreshed; None for the shared gateway.

    `own` is the default; `omh theme runtime shared` saves the other choice.
    An explicit `--hermes-home` or `--profile` names a home of its own and
    stays on the shared gateway. `--resume <id>` opens where the session is,
    whatever the choice: a session only the shared store knows opens on the
    shared gateway, one only the TUI home's store knows opens there (the way
    back the exit card printed, after `omh theme runtime shared` too), and
    one line says so when that differs from the choice. The id is matched as
    the TUI recorded it; Hermes' title and prefix lookups are not consulted. A
    home that cannot be built, or whose root config names a messaging token
    under `platforms:` (the TUI runtime must never poll a bot's token), says
    why in one line and opens on the shared gateway. Not on Windows: the home
    is a tree of symbolic links, which Windows lets a process make only with
    Developer Mode on, so the OMH TUI opens on the shared gateway there.
    """
    home, own = _own_runtime_choice(args, paths)
    if home is None:
        return None
    resume = getattr(args, "tui_resume", None)
    claimed = getattr(args, "tui_resume_home", None)
    located: tuple[bool, bool] | None = None  # (in the TUI's own home, in the shared one)
    if resume and claimed:
        # A reopened dropped session opens in the home it was claimed from, never where a lookup would guess.
        located = (_same_home(claimed, home), not _same_home(claimed, home))
    elif resume and (home / "state.db").is_file():
        from ..maintenance.hermes_resume import session_known

        located = (session_known(home / "state.db", resume),
                   session_known(Path(paths.hermes_home) / "state.db", resume))
    if located is not None:
        in_own, in_shared = located
        if own and in_shared and not in_own:
            print(f"omh: session {resume} lives on the shared Hermes gateway; opening it there.", file=sys.stderr)
            return None
        if not own and in_own and not in_shared:
            print(f"omh: session {resume} lives on the TUI's own Hermes runtime; opening it there.", file=sys.stderr)
            own = True
    if not own:
        return None
    built = _prepared_own_home(args, paths)
    if built is None and claimed and resume:
        # Claimed from this home, which cannot be opened after all: give the claim back for a launch that can, and
        # never send the id to a home that never held it. A session waiting in a shared home this launch opens
        # still reopens (the own home now counts as refused, so the claim passes it over); else a new session.
        from ..tui.live_sessions import release_claim

        release_claim(Path(_tui_omh_home(args, paths)), resume)
        args.tui_resume = None
        args.tui_resume_home = None
        context = getattr(args, _RESUME_CLAIM_CONTEXT, None)
        again = ""
        if context is not None:
            environ, strict_keys = context
            again = _claim_dropped_session(args, paths, environ, strict_keys=strict_keys)
        if not again:
            print(f"omh: session {resume} stays for a launch that can open the TUI's own runtime; "
                  "opening a new session.", file=sys.stderr)
        return None
    return built


_OWN_HOME_PREPARED = "_omh_own_home_prepared"


def _prepared_own_home(args: argparse.Namespace, paths) -> Path | None:
    """The TUI's own runtime home, built or refreshed, once per launch (the answer is kept on `args`, and a refusal
    `_own_home_allowed` decided before the claim is that answer, so its line prints once); None when it cannot be
    built or its root config names a messaging token under `platforms:` (the TUI runtime must never poll a bot's
    token), having said why in one line."""
    prepared = getattr(args, _OWN_HOME_PREPARED, None)
    if prepared is not None:
        return prepared[0]
    from ..tui.own_runtime import build_tui_home

    path: Path | None = None
    try:
        built = build_tui_home(paths.omh_home, Path(paths.hermes_home))
    except (OSError, ValueError) as error:
        print(_own_home_failed_line(error), file=sys.stderr)
    else:
        if built.config_platform_credentials:
            print(_own_home_messaging_line(built.config_platform_credentials), file=sys.stderr)
        else:
            for name in built.overwritten:
                print(f"omh: {name} in the TUI's own runtime home had been changed; the root's copy replaced it.",
                      file=sys.stderr)
            path = built.path
    setattr(args, _OWN_HOME_PREPARED, (path,))
    return path


def _installer_generation() -> Path | None:
    """The generation this `omh` runs from (`<root>/generations/<name>`), read before the TUI starts: `sys.prefix` may
    go through `current`, which an update moves. None for a checkout, pip, or the npm and Bun launcher, which have no
    `current` pointer to relaunch through."""
    from ..install.generation_hold import generation_of

    return generation_of(Path(sys.prefix))


def _home_argv(args: argparse.Namespace) -> list[str]:
    """This launch's homes, scope and profile, for a command that opens in the same place."""
    argv: list[str] = []
    for value, flag in ((args.omh_home, "--omh-home"), (args.hermes_home, "--hermes-home"),
                        (getattr(args, "scope", None), "--scope"), (getattr(args, "tui_profile", None), "--profile")):
        if value:
            argv += [flag, str(value)]
    return argv


def _relaunch_argv(args: argparse.Namespace, closed: tuple[str, str, tuple[str, ...]]) -> list[str]:
    """The bare launch that reopens the session the TUI left for an update: this launch's homes, scope and profile,
    then `--resume <id>`; no `--resume` when nothing was said in it (Hermes keeps no such session to reopen) or the
    TUI recorded none, so a new session opens as at the first launch. `--continue` is not carried, and `--worktree`
    only when no `--resume` is: `--resume <id>` already points to the session and its recorded worktree cwd, while a
    new session from `omh -w` must open in a new worktree again, not in the checkout `omh` was started from."""
    argv = _home_argv(args)
    session_id, hermes_home, _earlier = closed
    if session_id and not _nothing_said(Path(hermes_home) / "state.db", session_id, args):
        argv += ["--resume", session_id]
    elif getattr(args, "tui_worktree", None):
        argv.append("--worktree")
    return argv


def _nothing_said(db_path: Path, session_id: str, args: argparse.Namespace) -> bool:
    """Whether Hermes' state database says the session has no messages; False when it cannot tell."""
    from ..maintenance.hermes_resume import NOTHING_SAID_LINE, exit_card_lines

    try:
        return exit_card_lines(db_path, session_id, getattr(args, "tui_profile", None) or None) == [NOTHING_SAID_LINE]
    except (OSError, ValueError):
        return False


def _relaunch_installed(args: argparse.Namespace, generation: Path, closed: tuple[str, str, tuple[str, ...]],
                        updated: str = "1") -> int:
    """Open the OMH TUI again on the generation `<root>/current` names, as `omh --resume <id>` would, and return its
    exit code. `generation` is the one this `omh` runs from. It runs as `python -P -m omh.cli` on the current one
    (`self_update.current_omh_cli`), with `UPDATED_ENV` set so its TUI offers `/gateway restart` once when the shared
    gateway still runs the old OMH plugin code. It is waited on as the first launch's child is: SIGHUP and SIGTERM end
    this `omh`, and Ctrl+C, which the new one reads itself, does not end the wait. This `omh` waits for a whole session
    on its own generation's files, so it goes on holding that one, by path: its `sys.prefix` may now resolve to the new
    one. `updated` is the value `UPDATED_ENV` carries (`relaunch_updated_value`). A new OMH that ended in failure
    with a session to go back to names it, since it may be a generation that cannot run."""
    from ..install.generation_hold import hold_running_generation
    from ..install.self_update import current_omh_cli
    from ..tui.launch import UPDATED_ENV, exit_on_signals

    command = current_omh_cli(generation.parent.parent, *_relaunch_argv(args, closed))
    again = f"omh --resume {closed[0]}" if closed[0] else "omh"
    try:
        with exit_on_signals(), hold_running_generation(str(generation / "venv")):
            child = subprocess.Popen(command, env={**os.environ, UPDATED_ENV: updated})
            while True:
                try:
                    code = int(child.wait())
                    break
                except KeyboardInterrupt:
                    continue
    except OSError as error:
        print(f"omh: could not start the installed OMH ({error}); run `{again}`.", file=sys.stderr)
        return 1
    if code and closed[0]:
        print(f"omh: the installed OMH exited {code}; run `{again}` to open the session again.", file=sys.stderr)
    return code


def _omh_tui_blocker(paths) -> str:
    from ..tui.launch import omh_tui_blocker

    return omh_tui_blocker(sys.stdin, sys.stdout, os.environ, paths.hermes_home)


def _tui_omh_home(args: argparse.Namespace, paths):
    """The OMH home the OMH TUI is handed as `OMH_HOME`.

    The one this `omh` resolved, except for `--profile <name>` without
    `--omh-home`: then the store that profile's own
    `plugins.entries.omh.settings.omh_home` names, when it names one. That
    is the store `omh setup` saves the profile's theme in and the profile's
    plugin binds, so the TUI opens with that profile's theme, and its HUD
    and `/omh-model` read the same store. A profile that names none keeps
    the resolved home, which is the store setup gave it.

    So does a profile whose setting OMH cannot read (a shape the standalone
    scan refuses, such as a flow `entries: {omh: ...}`), so its TUI opens
    on the primary's store. That is deliberate: OMH cannot tell which store
    such a setting names and does not guess one, and setup saves no theme
    for that profile (`store_unknown`) rather than put it in the primary's
    store.
    """
    from ..maintenance.hermes_resume import hermes_profile_home
    from ..paths import configured_omh_home

    profile = getattr(args, "tui_profile", None)
    if not profile or paths.omh_home_named:
        return paths.omh_home
    profile_home = hermes_profile_home(paths.hermes_home, profile)
    configured = configured_omh_home(profile_home) if profile_home is not None else None
    return configured or paths.omh_home


def _node_available(paths) -> bool:
    from ..tui.launch import node_available

    return node_available(os.environ, paths.hermes_home)


def _run_terminal(
    hermes: str, args: argparse.Namespace, paths, closed: list[tuple[str, str, tuple[str, ...]]] | None = None,
    relaunch: list[tuple[Path, str]] | None = None, hermes_home: Path | None = None,
) -> int:
    """Run the OMH TUI through `hermes --tui`, or Hermes' own terminal when it cannot start.

    `hermes_home`, when given, is the TUI's own runtime home (`_own_runtime_home`):
    `HERMES_HOME` for Hermes' launcher and the TUI, while the resolved home stays
    the bots' (`BOTS_HOME_ENV`). Otherwise the resolved home is both.

    `closed`, when given, receives the session the OMH TUI had open as it
    exited (`closed_session`), read before its private directory goes.

    `relaunch`, when given and this `omh` runs from an installer generation,
    lets the TUI ask to be opened again on the generation `omh update`
    installed under it: the launch names a marker file
    (`RELAUNCH_FILE_ENV`), and `RELAUNCH_EXIT` with that file appends this
    `omh`'s generation and what the file holds (`relaunch_updated_value`) to
    `relaunch` for the caller (`_relaunch_installed`). A 78 without the file
    is an exit code like any other.

    `CLOSED_EXIT` is the OMH TUI saying the person closed the session; it is
    returned as 0, after Hermes' launcher has skipped its own epilogue for it.

    Only `FALLBACK_EXIT` together with the sentinel file this launch named
    reopens Hermes' terminal: it is the OMH TUI saying it never got going (it
    has already said why). Any other code, and 75 without the file (Hermes
    exits 75 on paths of its own), is the person's session ending and is
    returned as it is, so a session the person closed is never followed by a
    second terminal.

    While the TUI runs, SIGHUP and SIGTERM end `omh` through SystemExit, so
    the sentinel's directory is removed on the way out. The child is waited
    on with `Popen.wait`, not `subprocess.run`, which kills its child when the
    wait is interrupted: the terminal's SIGHUP reaches Hermes' launcher on its
    own, and a SIGTERM sent to `omh` alone leaves it running, as before.
    """
    from ..tui.launch import (
        CLOSED_EXIT,
        RELAUNCH_MODE_NEVER,
        closed_session,
        exit_on_signals,
        fallback_reason,
        fallback_requested,
        fallback_sentinel,
        omh_import_root,
        omh_tui_environment,
        relaunch_mode,
        relaunch_requested,
        relaunch_updated_value,
    )

    from ..install.generation_hold import hold_running_generation

    blocker = _omh_tui_blocker(paths)
    said: list[str] = []
    launch_home = hermes_home or Path(paths.hermes_home)
    handoff: Link | None = getattr(args, "tui_handoff", None)
    if not blocker:
        # The TUI and its gateway attach import from this generation until
        # they exit; the hold keeps `omh update`'s GC off it meanwhile. Known
        # gap: a SIGTERM sent to `omh` alone ends this block (and the hold)
        # while the child runs on, as described above; waiting for the child
        # there would make `omh` ignore that SIGTERM.
        generation = _installer_generation() if relaunch is not None else None
        with exit_on_signals(), fallback_sentinel() as sentinel, hold_running_generation():
            marker = sentinel.with_name("relaunch")
            # On the TUI's own runtime, a messaging token exported in this shell must not reach its gateway either
            # (Hermes ranks the environment above `.env`): the same names the home's `.env` leaves out.
            base = dict(os.environ)
            if hermes_home is not None:
                from ..tui.own_runtime import scrub_environment

                base, _ = scrub_environment(base)
            tui_omh_home = _tui_omh_home(args, paths)
            allow_relaunch = generation is not None and relaunch_mode(base, tui_omh_home) != RELAUNCH_MODE_NEVER
            environment = omh_tui_environment(
                {**base, "HERMES_HOME": str(launch_home)},
                python=sys.executable,
                site=omh_import_root(),
                omh_home=tui_omh_home,
                fallback_sentinel=sentinel,
                session_file=sentinel.with_name("session"),
                pick_session=getattr(args, "tui_resume", None) == "",
                relaunch_file=marker if allow_relaunch else None,
                bots_home=Path(paths.hermes_home) if hermes_home is not None else None,
                worktree=bool(getattr(args, "tui_worktree", None)),
            )
            if handoff is not None:
                handoff.stage(sentinel.with_name("session"))
            child = subprocess.Popen([hermes, *_hermes_passthrough_argv(args, tui=True)], env=environment)
            returncode = int(child.wait())
            fell_back = fallback_requested(returncode, sentinel)
            if allow_relaunch and relaunch is not None and relaunch_requested(returncode, marker):
                relaunch.append((generation, relaunch_updated_value(marker)))
            said = fallback_reason(sentinel) if fell_back else []
            if closed is not None and not fell_back:
                closed.append(closed_session(sentinel.with_name("session")))
        if not fell_back:
            # The person closed the session: Hermes printed no epilogue, and the shell sees the 0 it always did.
            return 0 if returncode == CLOSED_EXIT else returncode
        blocker = "the OMH TUI did not start (its reason is above)"
    if handoff is not None:
        print(f"omh: cannot switch to the Hermes TUI: {blocker}. No handoff sent.", file=sys.stderr)
        return 1
    return _run_hermes_fallback(hermes, args, paths, blocker, said, hermes_home=launch_home,
                                scrub=hermes_home is not None)


def _fallback_environment(scrub: bool) -> dict[str, str]:
    """The shell's environment without OMH frontend launch state; on the TUI's own runtime (`scrub`) also without
    the messaging names its gateway must never see, as the OMH TUI's own launch strips them."""
    from ..tui.launch import TUI_LAUNCH_ENV_NAMES

    env = dict(os.environ)
    for name in TUI_LAUNCH_ENV_NAMES:
        env.pop(name, None)
    if scrub:
        from ..tui.own_runtime import scrub_environment

        env, _ = scrub_environment(env)
    return env


def _run_hermes_fallback(
    hermes: str, args: argparse.Namespace, paths, reason: str, said: list[str] | None = None,
    hermes_home: Path | None = None, scrub: bool = False,
) -> int:
    """Hermes' own TUI when only the OMH TUI is ruled out, else plain `hermes`.

    Bare `hermes` is stock Hermes and opens whatever `display.interface`
    says, which is the classic REPL unless the person chose otherwise, so
    the TUI has to be asked for: `hermes --tui`, with none of the OMH TUI's
    environment. Only for a reason that is the OMH TUI's own
    (`hermes_tui_fits`), and only where Node is found: Hermes' TUI exits 1
    without it, as the OMH TUI would. Otherwise plain `hermes`, which opens
    what the config chooses. One line on stderr says why the OMH TUI is not
    the one opening. `said` is what the OMH TUI printed about why it did not
    start (`fallback_reason`); Hermes' TUI clears the screen it was on, so it
    is printed again once that terminal closes.
    """
    from ..tui.launch import hermes_tui_fits

    with_tui = hermes_tui_fits(os.environ) and _node_available(paths)
    target = "Hermes' own TUI (`hermes --tui`)" if with_tui else "`hermes`"
    print(f"omh: {reason}; opening {target}.", file=sys.stderr)
    returncode = int(subprocess.run(
        [hermes, *_hermes_passthrough_argv(args, tui=with_tui)],
        env={**_fallback_environment(scrub), "HERMES_HOME": str(hermes_home or paths.hermes_home)},
    ).returncode)
    if said:
        print(f"omh: {target} opened because the OMH TUI did not start; it said:", file=sys.stderr)
        for line in said:
            print(f"  {line}", file=sys.stderr)
    return returncode
