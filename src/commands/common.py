from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from ..ingress import extract_message_text, extract_source_metadata
from ..core.errors import OmhError
from ..system.tracker_content import loads_tracker_event_json
from ..routing.action_copy import next_action_label, next_action_label_with_id
from ..system.ingress import _TARGET_METADATA_KEYS as TARGET_METADATA_KEYS
from .bare_launch import _paths as _paths  # one definition, shared with the bare launch


def _command_hermes_session_id() -> str:
    """The Hermes session this command was started for, which names the memory lens its handoff reads.

    For a command only, never in process: Hermes builds a command's
    environment from the session's own context (`tools/environments/local.py`,
    `_inject_session_context_env`), so a command sees its own session's
    `HERMES_SESSION_ID`, while inside a gateway process the variable belongs
    to whichever agent was built or compressed last.
    """
    return os.environ.get("HERMES_SESSION_ID", "").strip()


def add_group(
    sub: argparse._SubParsersAction[argparse.ArgumentParser],
    name: str,
    *,
    dest: str | None = None,
    **options: str,
) -> argparse._SubParsersAction[argparse.ArgumentParser]:
    """Register a command group that requires a subcommand."""
    group = sub.add_parser(name, **options)
    if dest is None:
        dest = name.replace("-", "_") + "_command"
    return group.add_subparsers(dest=dest, required=True)


def add_command(
    sub: argparse._SubParsersAction[argparse.ArgumentParser],
    name: str,
    handler: Callable[[argparse.Namespace], int],
    help: str | None = None,
) -> argparse.ArgumentParser:
    """Register a leaf command and bind its handler before adding its options."""
    # Passing help=None would still add a row in the parent parser's help.
    parser = sub.add_parser(name) if help is None else sub.add_parser(name, help=help)
    parser.set_defaults(func=handler)
    return parser


def add_flag(parser: argparse._ActionsContainer, option: str, help: str | None = None) -> None:
    parser.add_argument(option, action="store_true", help=help)


def add_json_flag(parser: argparse.ArgumentParser) -> None:
    add_flag(parser, "--json", "Emit the machine payload instead of plain text.")


@contextmanager
def command_errors(*errors: type[Exception]) -> Iterator[None]:
    """Present only the named input or service exceptions as command errors."""
    try:
        yield
    except errors as exc:
        raise OmhError(str(exc)) from exc


def add_event_input(parser: argparse.ArgumentParser, stdin_help: str) -> None:
    add_flag(parser, "--stdin", stdin_help)
    parser.add_argument("--event-json", help="Read a Slack/Discord/Hermes-like JSON event from this path, or '-' for stdin.")


def add_event_metadata(parser: argparse.ArgumentParser, *, verb: str = "") -> None:
    """Keep the event identifiers in their original CLI order, including help-free variants."""
    for option, label in (
        ("--source-event-id", "source message/event id"),
        ("--channel-ref", "channel reference"),
        ("--user-ref", "user reference"),
    ):
        parser.add_argument(option, default="", help=f"Optional {label} to {verb} as metadata." if verb else None)


def add_revision_guard_arguments(parser: argparse.ArgumentParser) -> None:
    """Add the two optional stale-mutation guard flags to one mutation parser.

    Shared by every CLI surface that reaches a guarded record write, so the
    flags are spelled and defaulted identically: the guarantee the guard
    offers is "the wrapper submits the revision it rendered", and a surface
    that reaches a guarded write without these flags cannot arm it at all.
    Absent flags stay None / "" so they mean "no guard requested" rather than
    revision 0 or an empty mutation id.
    """
    parser.add_argument(
        "--expected-revision",
        type=int,
        default=None,
        help="Reject this mutation when the record_revision no longer matches the rendered state.",
    )
    parser.add_argument(
        "--mutation-id",
        default="",
        help="Client-chosen id that makes a retried mutation replay the original result instead of duplicating it.",
    )


JSON_PRETTY_ENV = "OMH_JSON_PRETTY"
_JSON_PRETTY_TRUE = {"1", "true", "yes", "on"}
_json_pretty_requested = False


def set_json_output_pretty(enabled: bool) -> None:
    """Record the explicit `--pretty` opt-in for human-readable stdout."""
    global _json_pretty_requested
    _json_pretty_requested = bool(enabled)


def json_output_is_pretty() -> bool:
    if _json_pretty_requested:
        return True
    return os.environ.get(JSON_PRETTY_ENV, "").strip().lower() in _JSON_PRETTY_TRUE


def _print_json(data: object) -> None:
    # Agent-facing stdout is compact by default: indentation is a flat multiplier
    # on every supervising-session context window. `--pretty`/OMH_JSON_PRETTY=1
    # restores the human-readable form.
    if json_output_is_pretty():
        print(json.dumps(data, indent=2, sort_keys=True))
        return
    print(json.dumps(data, sort_keys=True, separators=(",", ":")))


def _json_ok(payload: object) -> int:
    """Finish a successful command only after its JSON output has been written."""
    _print_json(payload)
    return 0


def _wants_json(args: argparse.Namespace) -> bool:
    output = os.environ.get("OMH_OUTPUT", "").strip().lower()
    return bool(getattr(args, "json", False)) or output == "json"


def _print_requested_json(args: argparse.Namespace, payload: object) -> bool:
    """Write the machine payload when requested and tell the caller to omit its text view."""
    if not _wants_json(args):
        return False
    _print_json(payload)
    return True


def _has_generic_failure_signal(payload: object) -> tuple[dict[str, object], bool]:
    """Return `(summary_dict, failed)` for generic refusal/interruption/unit-failure signals."""
    summary: dict[str, object] = payload if isinstance(payload, dict) else {}
    if summary.get("refused") or summary.get("interrupted"):
        return summary, True
    units = summary.get("units")
    if isinstance(units, list) and any(isinstance(unit, dict) and unit.get("failure_kind") for unit in units):
        return summary, True
    return summary, False


def add_text_or_json_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON output.")
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default=None,
        help="Output format (default: text on a terminal, json when piped).",
    )


def _wants_legacy_pipe_json(args: argparse.Namespace) -> bool:
    fmt = getattr(args, "format", None)
    explicit_json = bool(getattr(args, "json", False))
    if explicit_json and fmt == "text":
        raise OmhError("--json and --format text cannot be used together")
    if explicit_json or fmt == "json":
        return True
    if fmt == "text":
        return False
    output = os.environ.get("OMH_OUTPUT", "").strip().lower()
    if output == "json":
        return True
    if output == "text":
        return False
    return not sys.stdout.isatty()


def _terminal_columns(default: int = 80) -> int:
    return max(20, shutil.get_terminal_size((default, 24)).columns)


def _wrap_plain(
    text: str,
    width: int,
    *,
    indent: str = "",
    subsequent_indent: str | None = None,
) -> list[str]:
    from ..tui.width import cell_width, wrap

    sub = indent if subsequent_indent is None else subsequent_indent
    first_width = max(1, width - cell_width(indent))
    sub_width = max(1, width - cell_width(sub))
    if first_width == sub_width:
        return [f"{indent}{row}" if row else "" for row in wrap(text, first_width)]
    rows = wrap(text, first_width)
    if not rows:
        return [indent] if indent else []
    result = [f"{indent}{rows[0]}" if rows[0] else ""]
    if len(rows) > 1:
        rest = " ".join(rows[1:])
        for row in wrap(rest, sub_width):
            result.append(f"{sub}{row}" if row else "")
    return result


def _print_wrapped(
    text: str,
    *,
    width: int | None = None,
    indent: str = "",
    subsequent_indent: str | None = None,
    color_code: str = "",
    use_color: bool = False,
) -> None:
    cols = _terminal_columns() if width is None else max(20, width)
    for line in _wrap_plain(text, cols, indent=indent, subsequent_indent=subsequent_indent):
        if use_color and color_code and line:
            print(f"\033[{color_code}m{line}\033[0m")
        else:
            print(line)


def _print_label_value(
    label: str,
    value: str,
    *,
    width: int | None = None,
    indent: str = "  ",
    subsequent_indent: str = "    ",
) -> None:
    from ..tui.width import cell_width

    cols = _terminal_columns() if width is None else max(20, width)
    combined = f"{label}: {value}" if value else f"{label}:"
    if cell_width(indent) + cell_width(combined) <= cols:
        print(f"{indent}{combined}")
        return
    _print_wrapped(f"{label}:", width=cols, indent=indent, subsequent_indent=indent)
    if value:
        _print_wrapped(value, width=cols, indent=subsequent_indent, subsequent_indent=subsequent_indent)


def _silence_broken_pipe() -> None:
    try:
        sys.stdout.flush()
    except BrokenPipeError:
        pass
    try:
        devnull = open(os.devnull, "w", encoding="utf-8")
        try:
            os.dup2(devnull.fileno(), sys.stdout.fileno())
        finally:
            devnull.close()
    except (OSError, ValueError):
        pass


def _action_label_with_id(action: str, label: str = "") -> str:
    return next_action_label_with_id(action, label)


def _action_label(action: str, label: str = "") -> str:
    normalized = action.strip()
    if not normalized:
        return ""
    resolved_label = label.strip() or next_action_label(normalized)
    return resolved_label or normalized


def _explicit_source_metadata(args: argparse.Namespace) -> dict[str, str]:
    keys = ("source_event_id", "channel_ref", "user_ref", "render_profile") + TARGET_METADATA_KEYS
    values = {key: getattr(args, key, "") for key in keys if key != "hermes_home"}
    return {key: str(value) for key, value in values.items() if value}


def _resolved_executor(args: argparse.Namespace, *, default: str) -> str:
    explicit = getattr(args, "executor", None)
    if explicit:
        return str(explicit)
    from ..setup_profiles import read_setup_profile

    try:
        profile = read_setup_profile(_paths(args))
    except (OSError, json.JSONDecodeError, ValueError):
        profile = None
    if isinstance(profile, dict):
        executor = str(profile.get("default_executor", ""))
        if executor:
            return executor
    return default


def _chat_input_and_metadata(args: argparse.Namespace) -> tuple[dict[str, object] | str, dict[str, str]]:
    try:
        if args.event_json:
            raw = (
                sys.stdin.read()
                if args.event_json == "-"
                else Path(args.event_json).expanduser().read_text(encoding="utf-8")
            )
            event = loads_tracker_event_json(raw)
            metadata = extract_source_metadata(event)
            metadata.update(_explicit_source_metadata(args))
            return event, metadata
        if args.stdin:
            return sys.stdin.read().strip(), _explicit_source_metadata(args)
        return " ".join(args.message).strip(), _explicit_source_metadata(args)
    except (OSError, json.JSONDecodeError, ValueError):
        raise


def _chat_message(args: argparse.Namespace) -> str:
    try:
        if args.event_json:
            raw = (
                sys.stdin.read()
                if args.event_json == "-"
                else Path(args.event_json).expanduser().read_text(encoding="utf-8")
            )
            return extract_message_text(loads_tracker_event_json(raw))
        if args.stdin:
            return sys.stdin.read().strip()
        return " ".join(args.message).strip()
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise OmhError(str(exc)) from exc
