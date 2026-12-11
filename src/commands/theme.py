"""`omh theme` -- list, select, and report the OMH TUI colour theme.

The choice lives under the OMH home (`<omh_home>/tui/theme.json`, resolved
the way every other command resolves the store, so a profile that names its
own store keeps its own theme), and the OMH TUI that bare `omh` opens is its
reader. Nothing here writes Hermes' config or installs anything into the
Hermes home: bare `hermes` is stock Hermes and keeps whatever skin Hermes
itself is set to. The TUI paints from the palettes shipped inside the
package, so no skin file has to exist anywhere. `display.skin` is read, for
the report only, because the TUI falls back to an OMH palette it names
(`skin_pack.effective_theme`).

`omh theme use <name>` is the one writer of the theme, and running it is the
consent; `omh theme wallpaper on|off` writes the OMH TUI's living wallpaper
choice in the same record, as `/wallpaper` inside the TUI does, and `omh theme
update-check on|off` whether the TUI asks npm once a day for a newer release,
and `omh theme suggest on|off|hermes|state` the opt-in next-prompt suggestion.
The TUI reads the choice when it opens, so a change lands on the next
`omh`; `/theme` inside the TUI switches the open session only.

Plain text is the default and `--json` is the opt-in, matching every other
polled surface in this package.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
import os
from pathlib import Path
import sys
from typing import NamedTuple

from ..installer import OmhError
from ..install.config_adapter import display_skin_selection, read_config
from ..skin_pack import (
    RUNTIME_CHOICES,
    RUNTIME_DEFAULT,
    RUNTIME_OWN,
    RUNTIME_SHARED,
    SHORT_NAME_WIDTH,
    SKIN_THEMES,
    SkinTheme,
    default_theme,
    effective_theme,
    SUGGEST_CHOICES,
    read_runtime_choice,
    read_suggest_choice,
    read_theme_choice,
    read_update_check_choice,
    read_wallpaper_choice,
    theme_for_name,
    theme_names,
    theme_store_path,
    write_runtime_choice,
    write_suggest_choice,
    write_theme_choice,
    write_update_check_choice,
    write_wallpaper_choice,
)
from .common import _paths, _print_json, _wants_json
from .language import LANGUAGE_CODES, language_from_env, normalize_language, tr
from .theme_picker import pick_theme_interactively, picker_available

# From `quickstart`, not `setup`: importing the parser module back here would
# close an import cycle, exactly as `capability_policy` documents.
from .quickstart import _color, _use_color

THEME_LIST_SCHEMA_VERSION = "omh_theme_list/v2"
THEME_CHANGE_SCHEMA_VERSION = "omh_theme_change/v2"
THEME_STATUS_SCHEMA_VERSION = "omh_theme_status/v2"
THEME_REPAIR_SCHEMA_VERSION = "omh_theme_repair/v2"
THEME_WALLPAPER_SCHEMA_VERSION = "omh_theme_wallpaper/v1"
THEME_UPDATE_CHECK_SCHEMA_VERSION = "omh_theme_update_check/v1"
THEME_RUNTIME_SCHEMA_VERSION = "omh_theme_runtime/v1"
THEME_SUGGEST_SCHEMA_VERSION = "omh_theme_suggest/v1"


def _language(args: argparse.Namespace) -> str:
    raw = getattr(args, "language", None)
    try:
        return normalize_language(raw) if raw else language_from_env()
    except ValueError as exc:
        raise OmhError(str(exc)) from exc


def _restart_note(language: str) -> str:
    return tr(language, "theme_restart_note")


def _theme_row(theme: SkinTheme, active: SkinTheme) -> dict[str, object]:
    return {
        "name": theme.short_name,
        "skin": theme.skin_name,
        "summary": theme.summary,
        "default": theme == default_theme(),
        "active": theme == active,
    }


def _theme_report(args: argparse.Namespace) -> dict[str, object]:
    paths = _paths(args)
    # Read, never written: the TUI falls back to an OMH palette Hermes'
    # `display.skin` names, so the report has to read the same key to say
    # what the TUI will actually open with.
    hermes_skin = display_skin_selection(read_config(paths.hermes_config_path))
    active, source = effective_theme(paths.omh_home, hermes_skin)
    return {
        "active_theme": active.short_name,
        "active_skin": active.skin_name,
        "active_source": source,
        "store_path": str(theme_store_path(paths.omh_home)),
        "themes": [_theme_row(theme, active) for theme in SKIN_THEMES],
    }


def _reject_list_flag(args: argparse.Namespace) -> None:
    if getattr(args, "list_themes", False):
        subcommand = getattr(args, "theme_command", None) or "subcommand"
        raise OmhError(f"--list cannot be combined with `omh theme {subcommand}`.")


def cmd_theme_list(args: argparse.Namespace) -> int:
    """Bare `omh theme` picks interactively; `omh theme list` (or `--list`) always prints.

    The split is deliberate: `list` is the scriptable surface and must stay
    byte-predictable, while the bare form is the one a person types when they
    want to SEE the palettes. `--json` and any non-terminal end degrade the
    bare form back to the same plain listing.
    """
    if (
        getattr(args, "theme_command", None) is None
        and not getattr(args, "list_themes", False)
        and not _wants_json(args)
        and picker_available()
    ):
        return _pick_theme(args)
    payload = {"schema_version": THEME_LIST_SCHEMA_VERSION, **_theme_report(args)}
    if _wants_json(args):
        _print_json(payload)
    else:
        _print_theme_list(payload)
    return 0


def _pick_theme(args: argparse.Namespace) -> int:
    report = _theme_report(args)
    chosen = pick_theme_interactively(
        SKIN_THEMES,
        str(report["active_skin"]),
        use_color=_use_color(),
    )
    if chosen is None:
        print("Cancelled; the OMH theme was not changed.")
        return 0
    _print_theme_change(_apply_theme(args, chosen, dry_run=False))
    return 0


def cmd_theme_status(args: argparse.Namespace) -> int:
    _reject_list_flag(args)
    language = _language(args)
    payload = {
        "schema_version": THEME_STATUS_SCHEMA_VERSION,
        **_theme_report(args),
        "restart_note": _restart_note(language),
        "language": language,
    }
    if _wants_json(args):
        _print_json(payload)
    else:
        _print_theme_status(payload)
    return 0


def cmd_theme_use(args: argparse.Namespace) -> int:
    _reject_list_flag(args)
    requested = str(getattr(args, "name", "") or "")
    theme = theme_for_name(requested)
    if theme is None:
        print(
            f"omh: unknown theme {requested!r}; valid names are {', '.join(theme_names())} "
            "(or the full skin name, for example omh-amber)."
        )
        return 2

    payload = _apply_theme(args, theme, dry_run=bool(getattr(args, "dry_run", False)))
    if _wants_json(args):
        _print_json(payload)
    else:
        _print_theme_change(payload)
    return 0


def _apply_theme(args: argparse.Namespace, theme: SkinTheme, *, dry_run: bool) -> dict[str, object]:
    """The one selection path. `theme use` and the picker both land here."""
    language = _language(args)
    paths = _paths(args)
    previous = read_theme_choice(paths.omh_home)
    # What the TUI would have opened with, which is what undoing this means
    # even when nothing was saved before.
    opened_with = theme_for_name(str(_theme_report(args)["active_theme"])) or default_theme()
    changed = previous != theme and not dry_run
    if changed:
        try:
            write_theme_choice(paths.omh_home, theme)
        except OSError as exc:
            raise OmhError(f"could not save the OMH theme to {theme_store_path(paths.omh_home)}: {exc}") from exc
    return {
        "schema_version": THEME_CHANGE_SCHEMA_VERSION,
        "theme": theme.short_name,
        "skin": theme.skin_name,
        "previous_theme": previous.short_name if previous else "",
        "already_active": previous == theme,
        "changed": changed,
        "dry_run": dry_run,
        "store_path": str(theme_store_path(paths.omh_home)),
        "restart_note": _restart_note(language),
        "reverse_command": f"omh theme use {opened_with.short_name}",
        "language": language,
    }


def cmd_theme_wallpaper(args: argparse.Namespace) -> int:
    """`omh theme wallpaper on|off` saves whether the OMH TUI's living wallpaper is on; alone, reports it."""
    return _theme_switch(args, WALLPAPER_SWITCH)


def cmd_theme_update_check(args: argparse.Namespace) -> int:
    """`omh theme update-check on|off` saves whether the OMH TUI asks npm for a newer release; alone, reports it."""
    return _theme_switch(args, UPDATE_CHECK_SWITCH)


def cmd_theme_runtime(args: argparse.Namespace) -> int:
    _reject_list_flag(args)
    """`omh theme runtime own|shared` saves where bare `omh` opens its sessions; alone, reports it.

    `own` (the default) is a TUI-only Hermes profile, `<root>/profiles/omh-tui`,
    with a gateway of its own (`tui/own_runtime.py`): the bots' restarts and
    drains never reach it, and a restart of it loads new OMH code without a
    bot reconnecting. Model, providers, login, memory (OMH's), skills and the
    OMH plugin are the root home's; sessions and Hermes' own state are the
    profile's. `shared` is the Hermes gateway that also serves the bots.
    """
    from ..tui.own_runtime import tui_home_path

    requested = str(getattr(args, "value", "") or "").strip().lower()
    if requested not in ("", *RUNTIME_CHOICES):
        print(f"omh: the TUI runtime is {' or '.join(RUNTIME_CHOICES)}, not {requested!r}: "
              f"`omh theme runtime {RUNTIME_OWN}` or `omh theme runtime {RUNTIME_SHARED}`.")
        return 2
    paths = _paths(args)
    saved = read_runtime_choice(paths.omh_home)
    current = saved or RUNTIME_DEFAULT
    payload: dict[str, object] = {
        "schema_version": THEME_RUNTIME_SCHEMA_VERSION,
        "runtime": current,
        "source": "default" if saved is None else "saved",
        "changed": False,
        "store_path": str(theme_store_path(paths.omh_home)),
        "tui_home": str(tui_home_path(Path(paths.hermes_home))),
    }
    if requested:
        payload.update({"previous": current, "runtime": requested, "source": "saved"})
        if saved != requested:
            try:
                write_runtime_choice(paths.omh_home, requested)
            except OSError as exc:
                raise OmhError(
                    f"could not save the TUI runtime to {theme_store_path(paths.omh_home)}: {exc}") from exc
            payload["changed"] = True
    if _wants_json(args):
        _print_json(payload)
        return 0
    use_color = _use_color()
    print(_color(f"OMH TUI runtime: {payload['runtime']}", "1;36", use_color))
    if not requested:
        print(f"  {'Saved' if saved is not None else f'Nothing saved; {RUNTIME_DEFAULT} by default'} in {payload['store_path']}.")
    elif payload["changed"]:
        print(f"  Saved {requested} in {payload['store_path']}.")
    else:
        print(f"  No change: {requested} is already saved.")
    print(_color("Next", "1;32", use_color))
    if payload["runtime"] == RUNTIME_OWN:
        print(f"  Bare `omh` opens the TUI on {payload['tui_home']}, a Hermes profile of the TUI's own, built from the "
              "root home at each launch with the root's login: the bots' gateway restarts and drains never pause it. "
              "`omh --resume <id>` of a session on the shared gateway still opens there. `omh theme runtime shared` "
              "puts the TUI back on the bots' gateway.")
    else:
        print("  Bare `omh` opens the TUI on the Hermes gateway that also serves the bots; a whole-gateway restart "
              "with a bot turn running pauses it until Hermes is back. `omh theme runtime own` (the default) gives "
              "the TUI a runtime of its own.")
    return 0


def cmd_theme_suggest(args: argparse.Namespace) -> int:
    """`omh theme suggest on|off|hermes|state` saves the next-prompt suggestion's mode; alone, reports it.

    Off by default. `hermes` (what `on` saves) asks Hermes, in one instruction
    on each OMH TUI turn, to end its reply with a fenced `omh-next` block
    holding one next prompt, stripped before the reply is kept or shown, with
    OMH's own state as the fallback; `state` builds it from OMH's state only,
    with no instruction and no token: the mode for a sensitive or local-only
    setup. Tab fills the empty composer with it; nothing is ever sent for the
    person.
    """
    from ..plugin_bundle.omh.next_prompt import SUGGEST_ENV, suggest_mode

    _reject_list_flag(args)
    requested = str(getattr(args, "value", "") or "").strip().lower()
    requested = {"on": "hermes"}.get(requested, requested)
    if requested not in ("", *SUGGEST_CHOICES):
        print(f"omh: the next-prompt suggestion is on, off, hermes or state, not {requested!r}: "
              "`omh theme suggest on` or `omh theme suggest off`.")
        return 2
    paths = _paths(args)
    saved = read_suggest_choice(paths.omh_home)
    payload: dict[str, object] = {
        "schema_version": THEME_SUGGEST_SCHEMA_VERSION,
        "suggest": saved or "off",
        "source": "default" if saved is None else "saved",
        "changed": False,
        "store_path": str(theme_store_path(paths.omh_home)),
    }
    if requested:
        payload.update({"previous": saved or "off", "suggest": requested, "source": "saved"})
        if saved != requested:
            try:
                write_suggest_choice(paths.omh_home, requested)
            except OSError as exc:
                raise OmhError(
                    f"could not save the suggestion mode to {theme_store_path(paths.omh_home)}: {exc}") from exc
            payload["changed"] = True
    effective = suggest_mode(os.environ, paths.omh_home) or "off"
    payload["effective"] = effective
    if _wants_json(args):
        _print_json(payload)
        return 0
    use_color = _use_color()
    print(_color(f"OMH next-prompt suggestion: {payload['suggest']}", "1;36", use_color))
    if not requested:
        print(f"  {'Saved' if saved is not None else 'Nothing saved; off by default'} in {payload['store_path']}.")
    elif payload["changed"]:
        print(f"  Saved {requested} in {payload['store_path']}.")
    else:
        print(f"  No change: {requested} is already saved.")
    if effective != payload["suggest"]:
        if effective == "off":
            print(f"  {SUGGEST_ENV} holds the OMH TUI in this terminal off; Hermes is still asked for the block "
                  "while hermes is saved.")
        elif payload["suggest"] == "hermes":
            print(f"  {SUGGEST_ENV} makes the OMH TUI in this terminal show state suggestions; Hermes is still "
                  "asked for the block because hermes is saved.")
        else:
            print(f"  {SUGGEST_ENV} turns the OMH TUI on in this terminal with state suggestions only: Hermes is "
                  "asked for the block only when `omh theme suggest hermes` is saved.")
    print(_color("Next", "1;32", use_color))
    print("  The OMH TUI reads it when it opens, and the OMH plugin inside Hermes on each turn. With it on, the "
          "TUI shows one suggested next prompt as ghost text in the empty composer after a reply: Tab (or Right) "
          "fills the composer, Esc or any key drops it, and Enter stays yours. `hermes` asks Hermes for it in the "
          "same turn (a few output tokens); `state` builds it from OMH's own state with no token, the mode for a "
          f"sensitive or local-only setup. {SUGGEST_ENV}=1|state|0 changes the TUI in one terminal only; Hermes is "
          "asked for the block only when the saved choice is hermes.")
    return 0


class _Switch(NamedTuple):
    """An on/off choice of the OMH TUI kept in the theme record: its key, schema, words, and store functions."""

    key: str
    schema: str
    title: str  # what the plain report calls it
    noun: str  # what an error calls it
    read: Callable[[Path], bool | None]
    write: Callable[[Path, bool], Path]
    next_line: str
    # What holds it off whatever is saved, for this home and terminal ("" when nothing does); None: nothing can.
    held_off: Callable[[Path], str] | None = None


WALLPAPER_SWITCH = _Switch(
    "wallpaper", THEME_WALLPAPER_SCHEMA_VERSION, "OMH TUI living wallpaper", "the living wallpaper",
    read_wallpaper_choice, write_wallpaper_choice,
    "The OMH TUI reads it when it opens; `/wallpaper on|off` switches it inside a session. While it is on, the TUI "
    "sets the terminal's background to the launch look's colour and puts the terminal's own back when it exits. "
    "OMH_TUI_WALLPAPER=0 holds it off in one terminal.",
)


def _update_notice_held_off(omh_home: Path) -> str:
    """What holds the update notice off beyond its own saved choice: the terminal or `omh update-check` off."""
    from ..tui.update_notice_switch import HELD_BY_THEME, held_off_by

    held = held_off_by(os.environ, omh_home)
    return "" if held == HELD_BY_THEME else held  # the saved choice itself is the `update-check` field


UPDATE_CHECK_SWITCH = _Switch(
    "update-check", THEME_UPDATE_CHECK_SCHEMA_VERSION, "OMH TUI update notice", "the update notice",
    read_update_check_choice, write_update_check_choice,
    "The OMH TUI reads it when it opens: while it is on, the TUI asks registry.npmjs.org at most once a day for "
    "the latest oh-my-hermes version and names a newer one on the info line. OMH_TUI_UPDATE_CHECK=0 holds it off "
    "in one terminal, and `omh update-check` set to off holds it off too.",
    _update_notice_held_off,
)



def _theme_switch(args: argparse.Namespace, switch: _Switch) -> int:
    _reject_list_flag(args)
    requested = str(getattr(args, "state", "") or "").strip().lower()
    if requested not in ("", "on", "off"):
        print(f"omh: {switch.noun} is on or off, not {requested!r}: "
              f"`omh theme {switch.key} on` or `omh theme {switch.key} off`.")
        return 2
    paths = _paths(args)
    saved = switch.read(paths.omh_home)
    on = True if saved is None else saved
    payload: dict[str, object] = {
        "schema_version": switch.schema,
        switch.key: "on" if on else "off",
        "source": "default" if saved is None else "saved",
        "changed": False,
        "store_path": str(theme_store_path(paths.omh_home)),
    }
    if requested:
        wanted = requested == "on"
        payload.update({"previous": "on" if on else "off", switch.key: requested, "source": "saved"})
        if saved is not wanted:
            try:
                switch.write(paths.omh_home, wanted)
            except OSError as exc:
                raise OmhError(
                    f"could not save {switch.noun} to {theme_store_path(paths.omh_home)}: {exc}") from exc
            payload["changed"] = True
    if switch.held_off is not None:
        held = switch.held_off(paths.omh_home)
        payload.update({"effective": "off" if held else payload[switch.key], "held_off_by": held or None})
    if _wants_json(args):
        _print_json(payload)
    else:
        _print_switch(payload, requested, switch)
    return 0


def _print_switch(payload: dict[str, object], requested: str, switch: _Switch) -> None:
    use_color = _use_color()
    state = str(payload.get(switch.key, ""))
    print(_color(f"{switch.title}: {state}", "1;36", use_color))
    if not requested:
        print(f"  {'Saved' if payload.get('source') == 'saved' else 'Nothing saved; on by default'}"
              f" in {payload.get('store_path', '')}.")
    elif payload.get("changed"):
        print(f"  Saved {state} in {payload.get('store_path', '')}.")
    else:
        print(f"  No change: {state} is already saved.")
    if payload.get("held_off_by"):
        print(f"  In effect: off, held off by `{payload['held_off_by']}`"
              f"{' although on is saved' if state == 'on' else ''}.")
    print(_color("Next", "1;32", use_color))
    print(f"  {switch.next_line}")


def cmd_theme_repair(args: argparse.Namespace) -> int:
    _reject_list_flag(args)
    """Retired with the skin files it reinstalled; scripts that still call it exit 0, as retired flags do.

    The old name, `--all` and `--dry-run` are still accepted and ignored.
    `--json` gets a retirement object, so a caller parsing the output reads
    "retired" rather than failing on plain text.
    """
    message = "`omh theme repair` is retired; OMH installs no skin files into Hermes, so there is nothing to repair."
    if _wants_json(args):
        _print_json({"schema_version": THEME_REPAIR_SCHEMA_VERSION, "retired": True, "changed": False, "message": message})
    else:
        print(f"omh: {message}", file=sys.stderr)
    return 0


def _active_line(payload: dict[str, object]) -> str:
    theme = payload.get("active_theme", "")
    source = payload.get("active_source")
    if source == "saved":
        return f"  Active: {theme}"
    if source == "hermes_skin":
        return f"  Active: {theme} (no theme saved; Hermes' display.skin names {payload.get('active_skin', '')})"
    return f"  Active: {theme} (the default; no theme saved)"


def _print_theme_list(payload: dict[str, object]) -> None:
    use_color = _use_color()
    print(_color("OMH TUI themes", "1;36", use_color))
    themes = payload.get("themes", [])
    if isinstance(themes, list):
        for theme in themes:
            if not isinstance(theme, dict):
                continue
            mark = "*" if theme.get("active") else " "
            suffix = " (default)" if theme.get("default") else ""
            print(f"  [{mark}] {str(theme.get('name', '')):<{SHORT_NAME_WIDTH}} {theme.get('summary', '')}{suffix}")
    print(_color("Current", "1;32", use_color))
    print(_active_line(payload))
    print(_color("Next", "1;32", use_color))
    print("  Switch with `omh theme use <name>`; the OMH TUI opens with it the next time you run `omh`.")


def _print_theme_status(payload: dict[str, object]) -> None:
    use_color = _use_color()
    print(_color("OMH theme status", "1;36", use_color))
    print(_active_line(payload))
    print(f"  Saved in: {payload.get('store_path', '')}")
    print(_color("Next", "1;32", use_color))
    print(f"  {payload.get('restart_note', '')}")


def _print_theme_change(payload: dict[str, object]) -> None:
    use_color = _use_color()
    theme = str(payload.get("theme", ""))
    print(_color(f"OMH theme: {theme}", "1;36", use_color))
    if payload.get("dry_run"):
        print(f"  Dry run: the OMH theme would become {theme}; nothing was written.")
    elif payload.get("already_active"):
        print(f"  No change: {theme} is already the saved theme.")
    else:
        print(f"  Saved {theme} in {payload.get('store_path', '')}.")
    print(_color("Next", "1;32", use_color))
    print(f"  {payload.get('restart_note', '')}")
    print(f"  Reverse: {payload.get('reverse_command', '')}")


def _add_theme_commands(sub) -> None:
    theme = sub.add_parser(
        "theme",
        help="List, select, or report the OMH TUI colour theme.",
    )
    theme.add_argument(
        "--list",
        dest="list_themes",
        action="store_true",
        help="Show every shipped theme and mark the active one (alias for `list`).",
    )
    theme.add_argument("--json", action="store_true", help="Print the full machine-readable theme listing.")
    theme.add_argument("--language", default=None, help=f"Human output language ({', '.join(LANGUAGE_CODES)}).")
    # Bare `omh theme` lists: the question people ask first is "what can I pick?".
    theme.set_defaults(func=cmd_theme_list, theme_command=None)
    theme_sub = theme.add_subparsers(dest="theme_command")

    theme_list = theme_sub.add_parser("list", help="Show every shipped theme and mark the active one.")
    _add_shared_theme_arguments(theme_list, "Print the full machine-readable theme listing.")
    theme_list.set_defaults(func=cmd_theme_list)

    theme_use = theme_sub.add_parser(
        "use",
        help="Select the OMH TUI theme. Applies the next time `omh` opens the OMH TUI.",
    )
    theme_use.add_argument("name", help=f"Theme short name ({', '.join(theme_names())}) or full skin name.")
    theme_use.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview the selection without saving it.",
    )
    _add_shared_theme_arguments(theme_use, "Print the full machine-readable change payload.")
    theme_use.set_defaults(func=cmd_theme_use)

    theme_status = theme_sub.add_parser(
        "status",
        help="Show the active OMH TUI theme and where it is saved.",
    )
    _add_shared_theme_arguments(theme_status, "Print the full machine-readable status payload.")
    theme_status.set_defaults(func=cmd_theme_status)

    theme_wallpaper = theme_sub.add_parser(
        "wallpaper",
        help="Turn the OMH TUI's living wallpaper (each launch look's background colour and a moving scene) on or "
             "off; alone, show it.",
    )
    theme_wallpaper.add_argument("state", nargs="?", help="on or off; omit to show the saved choice.")
    _add_shared_theme_arguments(theme_wallpaper, "Print the machine-readable wallpaper payload.")
    theme_wallpaper.set_defaults(func=cmd_theme_wallpaper)

    theme_update_check = theme_sub.add_parser(
        "update-check",
        help="Turn the OMH TUI's update notice (a once-a-day read of the latest version on npm) on or off; alone, "
             "show it.",
    )
    theme_update_check.add_argument("state", nargs="?", help="on or off; omit to show the saved choice.")
    _add_shared_theme_arguments(theme_update_check, "Print the machine-readable update-check payload.")
    theme_update_check.set_defaults(func=cmd_theme_update_check)

    theme_runtime = theme_sub.add_parser(
        "runtime",
        help="Where bare `omh` opens its sessions: `shared` (the Hermes gateway the bots use; the default) or "
             "`own` (a TUI-only Hermes home with a gateway of its own); alone, show it.",
    )
    theme_runtime.add_argument("value", nargs="?", help="own or shared; omit to show the saved choice.")
    _add_shared_theme_arguments(theme_runtime, "Print the machine-readable runtime payload.")
    theme_runtime.set_defaults(func=cmd_theme_runtime)

    theme_suggest = theme_sub.add_parser(
        "suggest",
        help="The opt-in next-prompt suggestion in the OMH TUI (Tab fills it, nothing is sent for you): on (= hermes), "
             "off (the default), hermes or state; alone, show it.",
    )
    theme_suggest.add_argument("value", nargs="?", help="on, off, hermes or state; omit to show the saved choice.")
    _add_shared_theme_arguments(theme_suggest, "Print the machine-readable suggestion payload.")
    theme_suggest.set_defaults(func=cmd_theme_suggest)

    theme_repair = theme_sub.add_parser("repair", help="Retired: OMH installs no skin files into Hermes. Does nothing.")
    theme_repair.add_argument("name", nargs="?", help="Accepted for compatibility and ignored.")
    theme_repair.add_argument("--all", action="store_true", help="Accepted for compatibility and ignored.")
    theme_repair.add_argument("--dry-run", action="store_true", help="Accepted for compatibility and ignored.")
    _add_shared_theme_arguments(theme_repair, "Print the retirement notice as JSON.")
    theme_repair.set_defaults(func=cmd_theme_repair)


def _add_shared_theme_arguments(parser: argparse.ArgumentParser, json_help: str) -> None:
    """Add `--json`/`--language` to a leaf so either position accepts them.

    `argparse.SUPPRESS` is the point: without it a subparser's own default
    overwrites the value the group parser already stored, so `omh theme --json
    list` would silently print plain text.
    """
    parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help=json_help)
    parser.add_argument(
        "--language",
        default=argparse.SUPPRESS,
        help=f"Human output language ({', '.join(LANGUAGE_CODES)}).",
    )
