from __future__ import annotations

import argparse
import os
import sys

from ..core.errors import OmhError
from ..quickstart import build_quickstart_card
from ..surfaces.natural_language_starters import natural_language_starters
from .common import _paths, _print_json, _print_wrapped, _terminal_columns, _wants_json
from .language import LANGUAGE_CODES, language_from_env, normalize_language, tr


def _resolve_language(args: argparse.Namespace) -> str:
    raw = getattr(args, "language", None)
    try:
        return normalize_language(raw) if raw else language_from_env()
    except ValueError as exc:
        raise OmhError(str(exc)) from exc


def cmd_quickstart(args: argparse.Namespace) -> int:
    as_json = _wants_json(args)
    language = None if as_json else _resolve_language(args)
    card = build_quickstart_card(_paths(args), source=str(getattr(args, "source", "hermes") or "hermes"))
    if language is None:
        _print_json(card)
    else:
        _print_quickstart_card(card, language=language)
    return 0


def _print_quickstart_card(card: dict[str, object], *, language: str = "en") -> None:
    code = normalize_language(language)
    use_color = _use_color()
    width = _terminal_columns()
    status = str(card.get("status", "unknown"))
    local_status = card.get("local_status", {})
    if not isinstance(local_status, dict):
        local_status = {}
    doctor = local_status.get("doctor", {})
    plugin_bridge = local_status.get("plugin_bridge", {})
    wrapper_usage = local_status.get("wrapper_usage", {})
    target_topology = local_status.get("target_topology", {})
    if not isinstance(doctor, dict):
        doctor = {}
    if not isinstance(plugin_bridge, dict):
        plugin_bridge = {}
    if not isinstance(wrapper_usage, dict):
        wrapper_usage = {}
    if not isinstance(target_topology, dict):
        target_topology = {}

    _print_wrapped(tr(code, "quickstart_title"), width=width, color_code="1;36", use_color=use_color)
    _print_wrapped(tr(code, "quickstart_summary"), width=width, color_code="1;32", use_color=use_color)
    status_plain = _status_label(status, False, language=code)
    status_line = f"{tr(code, 'quickstart_status')}: {status_plain}"
    if use_color and len(status_line) + 2 <= width:
        print(f"  {tr(code, 'quickstart_status')}: {_status_label(status, True, language=code)}")
    else:
        _print_wrapped(status_line, width=width, indent="  ", subsequent_indent="    ")
    _print_wrapped(
        f"{tr(code, 'quickstart_version')}: {card.get('omh_version', '')}",
        width=width,
        indent="  ",
        subsequent_indent="    ",
    )
    local_install_status = _status_label(str(doctor.get("status", "unknown")), False, language=code) if code == "ko" else str(doctor.get("status", "unknown"))
    _print_wrapped(
        f"{tr(code, 'quickstart_local_install')}: "
        + tr(
            code,
            "quickstart_local_install_value",
            status=local_install_status,
            passing=doctor.get("passing", 0),
            total=doctor.get("total", 0),
        ),
        width=width,
        indent="  ",
        subsequent_indent="    ",
    )
    _print_wrapped(
        f"{tr(code, 'quickstart_plugin_bridge')}: {_plugin_bridge_label(str(plugin_bridge.get('status', 'unknown')), language=code)}",
        width=width,
        indent="  ",
        subsequent_indent="    ",
    )
    _print_wrapped(
        f"{tr(code, 'quickstart_live_plugin')}: "
        + _observed_label(
            bool(local_status.get("plugin_runtime_active")),
            positive=tr(code, "quickstart_observed"),
            negative=tr(code, "quickstart_not_observed"),
        ),
        width=width,
        indent="  ",
        subsequent_indent="    ",
    )
    _print_wrapped(
        f"{tr(code, 'quickstart_wrapper_usage')}: {_wrapper_usage_label(str(wrapper_usage.get('status', 'missing')), language=code)}",
        width=width,
        indent="  ",
        subsequent_indent="    ",
    )
    _print_wrapped(
        f"{tr(code, 'quickstart_target_topology')}: "
        + tr(
            code,
            "quickstart_target_topology_value",
            mode=target_topology.get("mode", "unknown"),
            count=target_topology.get("known_target_count", 0),
        ),
        width=width,
        indent="  ",
        subsequent_indent="    ",
    )

    _print_wrapped(tr(code, "quickstart_do_in_hermes"), width=width, color_code="1;32", use_color=use_color)
    if code == "ko":
        first_five = [
            tr(code, "quickstart_first_five_1"),
            tr(code, "quickstart_first_five_2"),
            tr(code, "quickstart_first_five_3"),
        ]
    else:
        first_five = _string_list(card.get("first_five_minutes", []))
    for line in first_five:
        _print_wrapped(f"- {line}", width=width, indent="  ", subsequent_indent="    ")

    _print_wrapped(tr(code, "quickstart_first_value_packs"), width=width, color_code="1;32", use_color=use_color)
    for pack in _dict_list(card.get("first_value_packs", [])):
        label = str(pack.get("label", "pack")).strip()
        outcome = str(pack.get("outcome", "")).strip()
        workflows = ", ".join(_string_list(pack.get("primary_workflows", []))[:3])
        suffix = f" ({workflows})" if workflows else ""
        _print_wrapped(f"- {label}: {outcome}{suffix}", width=width, indent="  ", subsequent_indent="    ")

    _print_wrapped(tr(code, "quickstart_starters"), width=width, color_code="1;32", use_color=use_color)
    for starter in natural_language_starters(language=code)[:4]:
        _print_wrapped(
            f"- {starter.get('label', 'starter')}: {starter.get('prompt', '')}",
            width=width,
            indent="  ",
            subsequent_indent="    ",
        )

    _print_wrapped(tr(code, "quickstart_explicit_prompts"), width=width, color_code="1;32", use_color=use_color)
    for prompt in _dict_list(card.get("chat_prompts", []))[:3]:
        _print_wrapped(
            f"- {prompt.get('label', 'prompt')}: {prompt.get('prompt', '')}",
            width=width,
            indent="  ",
            subsequent_indent="    ",
        )

    _print_wrapped(tr(code, "quickstart_not_evidence"), width=width, color_code="1;32", use_color=use_color)
    if code == "ko":
        not_evidence = [
            tr(code, "quickstart_not_evidence_1"),
            tr(code, "quickstart_not_evidence_2"),
            tr(code, "quickstart_not_evidence_3"),
        ]
    else:
        not_evidence = _string_list(card.get("not_evidence_yet", []))
    for line in not_evidence:
        _print_wrapped(f"- {line}", width=width, indent="  ", subsequent_indent="    ")

    actions = _dict_list(card.get("operator_next_actions", []))
    _print_wrapped(tr(code, "quickstart_next_actions"), width=width, color_code="1;32", use_color=use_color)
    concrete_next = tr(code, "quickstart_next_setup") if status == "needs_attention" else tr(code, "quickstart_next_ready")
    _print_wrapped(f"- {concrete_next}", width=width, indent="  ", subsequent_indent="    ")
    if code != "ko":
        for action in actions[:4]:
            _print_wrapped(
                f"- {action.get('label', 'Next')}: {action.get('next', '')}",
                width=width,
                indent="  ",
                subsequent_indent="    ",
            )
    _print_wrapped(tr(code, "quickstart_json_hint"), width=width, indent="  ", subsequent_indent="    ")


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if str(item)]


def _dict_list(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _status_label(status: str, use_color: bool, *, language: str = "en") -> str:
    if status == "ready":
        return _color(tr(language, "quickstart_status_ready"), "1;32", use_color)
    if status == "needs_attention":
        return _color(tr(language, "quickstart_status_needs_attention"), "1;33", use_color)
    return status


def _plugin_bridge_label(status: str, *, language: str = "en") -> str:
    if status == "ready_locally":
        return tr(language, "quickstart_plugin_bridge_ready")
    if status == "missing":
        return tr(language, "quickstart_plugin_bridge_missing")
    if status == "needs_attention":
        return tr(language, "quickstart_plugin_bridge_needs_attention")
    return status.replace("_", " ")


def _wrapper_usage_label(status: str, *, language: str = "en") -> str:
    if status == "available":
        return tr(language, "quickstart_recorded")
    if status == "missing":
        return tr(language, "quickstart_not_recorded")
    return status


def _observed_label(observed: bool, *, positive: str, negative: str) -> str:
    return positive if observed else negative


def _use_color() -> bool:
    return sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def _color(text: str, code: str, enabled: bool) -> str:
    if not enabled:
        return text
    return f"\033[{code}m{text}\033[0m"


def _add_quickstart_commands(sub) -> None:
    quickstart = sub.add_parser(
        "quickstart",
        help="Show the first-use OMH/Hermes path and current evidence boundaries.",
    )
    quickstart.add_argument("--json", action="store_true", help="Print the full machine-readable quickstart card.")
    quickstart.add_argument(
        "--source",
        default="hermes",
        choices=("hermes", "discord", "slack", "telegram", "terminal", "wrapper"),
        help="Surface that will render the card.",
    )
    quickstart.add_argument(
        "--language",
        default=None,
        help=f"Human output language ({', '.join(LANGUAGE_CODES)}).",
    )
    quickstart.set_defaults(func=cmd_quickstart)
