"""Which module registers each `omh` subcommand, so one command imports only its own module.

`omh.commands.main` imports every command module up front to build the full
parser, which costs most of a second before the command runs. When argv opens
with a subcommand named here, `main` builds a parser with the same top-level
options and only that subcommand's registrar, and runs it. A leading
`--pretty` takes no value and leaves the next token unambiguous. Other
prefixes and unknown words fall back to the full parser. The entry point
handles standalone help and version requests before reaching this module.

A registrar may register more than one subcommand (`setup` registers `doctor`,
`update`, ...); the fast parser holds them all. The table is checked against
`build_parser()` by `tests/test_cli_fast_dispatch.py`: every subcommand the full
parser has is here, and each entry builds the same subparser.
"""

from __future__ import annotations

import argparse
import difflib
import re
import sys
from typing import NoReturn

# subcommand -> (module under omh.commands, registrar function)
SUBCOMMAND_REGISTRARS: dict[str, tuple[str, str]] = {
    "achievements": ("achievements", "_add_achievements_commands"),
    "adapter-quality": ("adapter_quality", "_add_adapter_quality_commands"),
    "apply": ("setup", "_add_top_level_commands"),
    "auto-resume": ("auto_resume", "_add_auto_resume_commands"),
    "benchmark": ("cross_harness_benchmark", "_add_benchmark_commands"),
    "cache": ("cache", "_add_cache_commands"),
    "capabilities": ("capabilities", "_add_capabilities_commands"),
    "capability-policy": ("setup", "_add_top_level_commands"),
    "cases": ("use_cases", "_add_cases_commands"),
    "chat": ("chat", "_add_chat_commands"),
    "codegraph": ("codegraph", "_add_codegraph_commands"),
    "coding": ("coding", "_add_coding_commands"),
    "conformance": ("conformance", "_add_conformance_commands"),
    "context": ("context", "_add_context_commands"),
    "convert": ("setup", "_add_top_level_commands"),
    "demo": ("demo", "_add_demo_commands"),
    "design": ("design", "_add_design_commands"),
    "desktop": ("desktop", "_add_desktop_commands"),
    "docs": ("docs", "_add_docs_commands"),
    "doctor": ("setup", "_add_top_level_commands"),
    "ecosystem": ("ecosystem", "_add_ecosystem_commands"),
    "goal": ("goal", "_add_goal_commands"),
    "handover": ("setup", "_add_top_level_commands"),
    "handoff-risk-scan": ("handoff_risk_scan", "add_handoff_risk_scan_command"),
    "harness": ("docs", "_add_harness_commands"),
    "hermes": ("hermes", "_add_hermes_commands"),
    "hud": ("hud", "_add_hud_commands"),
    "img-summary": ("visual", "_add_visual_commands"),
    "install": ("setup", "_add_top_level_commands"),
    "learning": ("learning", "_add_learning_commands"),
    "list": ("setup", "_add_top_level_commands"),
    "local-setup": ("local_setup", "_add_local_setup_commands"),
    "loop": ("loop", "_add_loop_commands"),
    "materials": ("materials", "_add_materials_commands"),
    "mcp": ("mcp", "_add_mcp_commands"),
    "memory": ("memory", "_add_memory_commands"),
    "menubar": ("menubar", "_add_menubar_commands"),
    "mobile": ("mobile", "_add_mobile_commands"),
    "model": ("model_chains", "_add_model_chains_commands"),
    "model-chains": ("model_chains", "_add_model_chains_commands"),
    "ops": ("ops", "_add_ops_commands"),
    "paper": ("paper", "_add_paper_commands"),
    "playbook": ("playbook", "_add_playbook_commands"),
    "plugin": ("plugin", "_add_plugin_commands"),
    "probe": ("setup", "_add_top_level_commands"),
    "profile": ("setup", "_add_top_level_commands"),
    "quality-evidence": ("quality_evidence", "_add_quality_evidence_commands"),
    "quickstart": ("quickstart", "_add_quickstart_commands"),
    "recommend": ("setup", "_add_top_level_commands"),
    "release": ("release", "_add_release_commands"),
    "research": ("research", "_add_research_commands"),
    "runtime": ("runtime", "_add_runtime_commands"),
    "setup": ("setup", "_add_top_level_commands"),
    "setup-profile": ("setup", "_add_top_level_commands"),
    "skill-eval": ("skill_eval", "_add_skill_eval_commands"),
    "skill-profile": ("setup", "_add_top_level_commands"),
    "snippet": ("setup", "_add_top_level_commands"),
    "state": ("state", "_add_state_commands"),
    "theme": ("theme", "_add_theme_commands"),
    "uninstall": ("setup", "_add_top_level_commands"),
    "update": ("setup", "_add_top_level_commands"),
    "update-check": ("update_check", "_add_update_check_commands"),
    "visual": ("visual", "_add_visual_commands"),
    "watches": ("watches", "_add_watches_commands"),
    "web-qa": ("web_qa", "_add_web_qa_commands"),
    "worktree": ("worktree", "_add_worktree_commands"),
}


_TOP_LEVEL_VALUE_OPTIONS = frozenset({"--omh-home", "--hermes-home", "--scope"})
_TOP_LEVEL_BOOL_OPTIONS = frozenset({"--pretty"})


def registrar_for(argv: list[str]):
    """Look up an exact subcommand after zero or more unambiguous top-level options."""
    index = 0
    total = len(argv)
    while index < total:
        token = argv[index]
        if token in _TOP_LEVEL_BOOL_OPTIONS:
            index += 1
            continue
        if token in _TOP_LEVEL_VALUE_OPTIONS:
            if index + 1 >= total:
                return None
            index += 2
            continue
        flag, eq, _val = token.partition("=")
        if eq and flag in _TOP_LEVEL_VALUE_OPTIONS:
            index += 1
            continue
        break
    if index >= total:
        return None
    entry = SUBCOMMAND_REGISTRARS.get(argv[index])
    if entry is None:
        return None
    module, function = entry
    return getattr(_command_module(module), function)


def _command_module(module: str):
    """The command module `module` names, through a plain import statement per module.

    Spelled out rather than resolved by name, so every module this file can load is a literal
    import the static safety gates in `tests/test_handoff_safety_contract_enforcement.py` see.
    """
    if module == "desktop":
        from . import desktop as loaded
        return loaded
    if module == "achievements":
        from . import achievements as loaded
        return loaded
    if module == "adapter_quality":
        from . import adapter_quality as loaded
        return loaded
    if module == "auto_resume":
        from . import auto_resume as loaded
        return loaded
    if module == "cache":
        from . import cache as loaded
        return loaded
    if module == "capabilities":
        from . import capabilities as loaded
        return loaded
    if module == "chat":
        from . import chat as loaded
        return loaded
    if module == "codegraph":
        from . import codegraph as loaded
        return loaded
    if module == "coding":
        from . import coding as loaded
        return loaded
    if module == "conformance":
        from . import conformance as loaded
        return loaded
    if module == "context":
        from . import context as loaded
        return loaded
    if module == "cross_harness_benchmark":
        from . import cross_harness_benchmark as loaded
        return loaded
    if module == "demo":
        from . import demo as loaded
        return loaded
    if module == "design":
        from . import design as loaded
        return loaded
    if module == "docs":
        from . import docs as loaded
        return loaded
    if module == "ecosystem":
        from . import ecosystem as loaded
        return loaded
    if module == "goal":
        from . import goal as loaded
        return loaded
    if module == "handoff_risk_scan":
        from . import handoff_risk_scan as loaded
        return loaded
    if module == "hermes":
        from . import hermes as loaded
        return loaded
    if module == "hud":
        from . import hud as loaded
        return loaded
    if module == "learning":
        from . import learning as loaded
        return loaded
    if module == "local_setup":
        from . import local_setup as loaded
        return loaded
    if module == "loop":
        from . import loop as loaded
        return loaded
    if module == "materials":
        from . import materials as loaded
        return loaded
    if module == "mcp":
        from . import mcp as loaded
        return loaded
    if module == "memory":
        from . import memory as loaded
        return loaded
    if module == "menubar":
        from . import menubar as loaded
        return loaded
    if module == "mobile":
        from . import mobile as loaded
        return loaded
    if module == "model_chains":
        from . import model_chains as loaded
        return loaded
    if module == "ops":
        from . import ops as loaded
        return loaded
    if module == "paper":
        from . import paper as loaded
        return loaded
    if module == "playbook":
        from . import playbook as loaded
        return loaded
    if module == "plugin":
        from . import plugin as loaded
        return loaded
    if module == "quality_evidence":
        from . import quality_evidence as loaded
        return loaded
    if module == "quickstart":
        from . import quickstart as loaded
        return loaded
    if module == "release":
        from . import release as loaded
        return loaded
    if module == "research":
        from . import research as loaded
        return loaded
    if module == "runtime":
        from . import runtime as loaded
        return loaded
    if module == "skill_eval":
        from . import skill_eval as loaded
        return loaded
    if module == "setup":
        from . import setup as loaded
        return loaded
    if module == "state":
        from . import state as loaded
        return loaded
    if module == "theme":
        from . import theme as loaded
        return loaded
    if module == "update_check":
        from . import update_check as loaded
        return loaded
    if module == "use_cases":
        from . import use_cases as loaded
        return loaded
    if module == "visual":
        from . import visual as loaded
        return loaded
    if module == "watches":
        from . import watches as loaded
        return loaded
    if module == "web_qa":
        from . import web_qa as loaded
        return loaded
    if module == "worktree":
        from . import worktree as loaded
        return loaded
    raise LookupError(f"no command module {module!r}")


_GLOBAL_VALUE_OPTIONS = frozenset({"--omh-home", "--hermes-home", "--scope"})
_GLOBAL_FLAG_OPTIONS = frozenset({"--pretty"})
_HOISTABLE_GLOBAL_OPTIONS = _GLOBAL_VALUE_OPTIONS | _GLOBAL_FLAG_OPTIONS
_NEGATIVE_NUMBER_RE = re.compile(r"^-\d+$|^-\d*\.\d+$")
_INVALID_CHOICE_RE = re.compile(r"^(.*?)invalid choice: '([^']*)' \(choose from (.+)\)$")
_UNRECOGNIZED_ARGS_RE = re.compile(r"^unrecognized arguments: (.+)$")
_REQUIRED_ARGS_RE = re.compile(r"^the following arguments are required: (.+)$")


def _looks_like_option(token: str) -> bool:
    if not token.startswith("-") or token == "-":
        return False
    return _NEGATIVE_NUMBER_RE.match(token) is None


def action_for_option(parser: argparse.ArgumentParser, token: str) -> tuple[argparse.Action | None, bool]:
    """Return the option action and inline-value flag, including legacy unique prefixes."""
    if token == "--" or not _looks_like_option(token):
        return None, False
    if token.startswith("--"):
        opt_name, sep, _ = token.partition("=")
        options = parser._option_string_actions
        if opt_name in options:
            return options[opt_name], bool(sep)
        if parser.allow_abbrev:
            matches = [action for name, action in options.items() if name.startswith(opt_name)]
            if len(matches) == 1:
                return matches[0], bool(sep)
        return None, False
    for action in parser._actions:
        if token in action.option_strings:
            return action, False
    if len(token) > 2:
        short_opt = token[:2]
        for action in parser._actions:
            if short_opt in action.option_strings and action.nargs != 0:
                return action, True
    return None, False


def consumed_value_count(action: argparse.Action, has_inline: bool, argv: list[str], idx: int) -> int:
    """Number of following tokens in `argv` consumed as values by `action` at `idx`."""
    if has_inline or action.nargs == 0:
        return 0
    if action.nargs is None or action.nargs == 1 or action.nargs == "?":
        if idx + 1 < len(argv) and argv[idx + 1] != "--" and not _looks_like_option(argv[idx + 1]):
            return 1
        return 0
    if isinstance(action.nargs, int) and action.nargs > 1:
        consumed = 0
        while (
            consumed < action.nargs
            and idx + 1 + consumed < len(argv)
            and argv[idx + 1 + consumed] != "--"
            and not _looks_like_option(argv[idx + 1 + consumed])
        ):
            consumed += 1
        return consumed
    if action.nargs in ("+", "*"):
        consumed = 0
        while (
            idx + 1 + consumed < len(argv)
            and argv[idx + 1 + consumed] != "--"
            and not _looks_like_option(argv[idx + 1 + consumed])
        ):
            consumed += 1
        return consumed
    return 0


def _minimum_option_values(action: argparse.Action) -> int:
    if isinstance(action.nargs, int):
        return action.nargs
    return int(action.nargs in (None, "+"))


def _resolve_parser_chain(
    parser: argparse.ArgumentParser,
    argv: list[str],
) -> tuple[list[argparse.ArgumentParser], int | None]:
    """Walk `argv` from `parser`, resolving the matched subcommand parser chain.

    Consumes recognized options' values (and unambiguous global options between
    nested subcommands), and stops at `--`. Existing argparse prefixes are
    recognized on the current parser; only exact global names can be moved.
    Returns `(chain, first_subcommand_index)` where `chain[0]` is `parser`.
    """
    chain: list[argparse.ArgumentParser] = [parser]
    first_subcommand_idx: int | None = None
    current: argparse.ArgumentParser = parser
    idx = 0
    while idx < len(argv):
        token = argv[idx]
        if token == "--":
            break
        if _looks_like_option(token):
            action, has_inline = action_for_option(current, token)
            if action is None and current is not parser:
                root_action, root_inline = action_for_option(parser, token)
                if root_action is not None and token.split("=", 1)[0] in _HOISTABLE_GLOBAL_OPTIONS:
                    action, has_inline = root_action, root_inline
            if action is not None:
                idx += 1 + consumed_value_count(action, has_inline, argv, idx)
                continue
            idx += 1
            continue
        sub_action = next((a for a in current._actions if isinstance(a, argparse._SubParsersAction)), None)
        if sub_action is not None:
            if token not in sub_action.choices:
                break
            current = sub_action.choices[token]
            chain.append(current)
            if first_subcommand_idx is None:
                first_subcommand_idx = idx
        idx += 1
    return chain, first_subcommand_idx


class OmhArgumentParser(argparse.ArgumentParser):
    """ArgumentParser with narrowly scoped typo suggestions and incomplete-group help."""

    def parse_known_args(self, args=None, namespace=None):
        self._last_argv = list(sys.argv[1:] if args is None else args)
        return super().parse_known_args(args, namespace)

    def _target_parser_for_last_argv(self) -> argparse.ArgumentParser:
        argv = getattr(self, "_last_argv", None) or []
        chain, _ = _resolve_parser_chain(self, argv)
        return chain[-1]

    def _subparser_action(self) -> argparse._SubParsersAction | None:
        for action in self._actions:
            if isinstance(action, argparse._SubParsersAction):
                return action
        return None

    def _option_strings(self) -> list[str]:
        options: list[str] = []
        for action in self._actions:
            if action.help is argparse.SUPPRESS:
                continue
            for opt in action.option_strings:
                if opt not in options:
                    options.append(opt)
        return options

    def _choice_values(self) -> list[str]:
        sub_action = self._subparser_action()
        if sub_action is not None:
            return list(sub_action.choices.keys())
        values: list[str] = []
        for action in self._actions:
            if action.choices:
                for item in action.choices:
                    text = str(item)
                    if text not in values:
                        values.append(text)
        return values

    def error(self, message: str) -> NoReturn:
        choice_match = _INVALID_CHOICE_RE.match(message)
        if choice_match:
            prefix, bad_value, _choices_raw = choice_match.groups()
            choices = self._choice_values()
            suggestions = difflib.get_close_matches(bad_value, choices, n=3, cutoff=0.55)
            rendered_message = message
            if len(choices) > 12:
                rendered_message = f"{prefix}invalid choice: {bad_value!r} (see 'omh --help' or 'omh --help-all')"
            self.print_usage(sys.stderr)
            print(f"{self.prog}: error: {rendered_message}", file=sys.stderr)
            if suggestions:
                print(f"Did you mean: {', '.join(suggestions)}?", file=sys.stderr)
            self.exit(2)

        unrecognized_match = _UNRECOGNIZED_ARGS_RE.match(message)
        if unrecognized_match:
            bad_tokens = unrecognized_match.group(1).split()
            target_parser = self._target_parser_for_last_argv()
            suggestions: list[str] = []
            option_strings = (
                target_parser._option_strings()
                if isinstance(target_parser, OmhArgumentParser)
                else self._option_strings()
            )
            for token in bad_tokens:
                if token == "--":
                    break
                if token.startswith("-"):
                    flag = token.split("=", 1)[0]
                    suggestions = difflib.get_close_matches(flag, option_strings, n=3, cutoff=0.6)
                    if suggestions:
                        break
            target_parser.print_usage(sys.stderr)
            print(f"{target_parser.prog}: error: {message}", file=sys.stderr)
            if suggestions:
                print(f"Did you mean: {', '.join(suggestions)}?", file=sys.stderr)
            self.exit(2)

        required_match = _REQUIRED_ARGS_RE.match(message)
        if required_match:
            sub_action = self._subparser_action()
            missing = {item.strip() for item in required_match.group(1).split(",")}
            if sub_action is not None and sub_action.dest in missing:
                choices = list(sub_action.choices.keys())
                self.print_usage(sys.stderr)
                print(
                    f"{self.prog}: error: missing subcommand (choose from: {', '.join(choices)}).",
                    file=sys.stderr,
                )
                print(f"Run '{self.prog} --help' for subcommand details.", file=sys.stderr)
                self.exit(2)

        super().error(message)


def hoist_unambiguous_global_options(raw_argv: list[str], parser: argparse.ArgumentParser) -> list[str]:
    """Move unambiguous global options placed after a subcommand before it, preserving order.

    Stops at `--`, never consumes `--` or an option as a value, never matches
    prefix abbreviations, and never hoists an option declared by any subparser
    in the matched command chain (such as subcommand-owned `--scope`).
    """
    if not raw_argv:
        return raw_argv
    chain, subcommand_idx = _resolve_parser_chain(parser, raw_argv)
    if subcommand_idx is None:
        return raw_argv

    owned: set[str] = set()
    for subparser in chain[1:]:
        for action in subparser._actions:
            owned.update(action.option_strings)

    root_prefix = list(raw_argv[:subcommand_idx])
    hoisted: list[str] = []
    remaining: list[str] = []

    current = chain[1]
    chain_pos = 1
    idx = subcommand_idx
    while idx < len(raw_argv):
        token = raw_argv[idx]
        if token == "--":
            remaining.extend(raw_argv[idx:])
            break

        if chain_pos + 1 < len(chain) and not _looks_like_option(token):
            sub_action = next((a for a in current._actions if isinstance(a, argparse._SubParsersAction)), None)
            if sub_action is not None and sub_action.choices.get(token) is chain[chain_pos + 1]:
                chain_pos += 1
                current = chain[chain_pos]
                remaining.append(token)
                idx += 1
                continue

        if _looks_like_option(token):
            sub_opt_action, sub_inline = action_for_option(current, token)
            if sub_opt_action is not None:
                consumed = consumed_value_count(sub_opt_action, sub_inline, raw_argv, idx)
                if sub_opt_action.nargs in ("?", "*", "+") and not sub_inline:
                    # These options can absorb more positional tokens if the next
                    # flag moves away. Leave that invocation for argparse.
                    stop = idx + 1 + consumed
                    if (
                        stop + 1 < len(raw_argv)
                        and raw_argv[stop].partition("=")[0] in _HOISTABLE_GLOBAL_OPTIONS
                    ):
                        return raw_argv
                if not sub_inline and consumed < _minimum_option_values(sub_opt_action):
                    return raw_argv
                remaining.extend(raw_argv[idx : idx + 1 + consumed])
                idx += 1 + consumed
                continue

            opt_name = token.partition("=")[0] if token.startswith("--") else token
            if opt_name in _GLOBAL_FLAG_OPTIONS and opt_name not in owned and token == opt_name:
                hoisted.append(token)
                idx += 1
                continue
            if opt_name in _GLOBAL_VALUE_OPTIONS and opt_name not in owned:
                if token.startswith("--") and "=" in token:
                    hoisted.append(token)
                    idx += 1
                    continue
                if (
                    token == opt_name
                    and idx + 1 < len(raw_argv)
                    and raw_argv[idx + 1] != "--"
                    and not _looks_like_option(raw_argv[idx + 1])
                ):
                    hoisted.append(token)
                    hoisted.append(raw_argv[idx + 1])
                    idx += 2
                    continue

        remaining.append(token)
        idx += 1

    return [*root_prefix, *hoisted, *remaining] if hoisted else raw_argv


def build_fast_parser(registrar) -> argparse.ArgumentParser:
    """The full parser's top level (prog, options, `<command>` slot) holding only `registrar`'s subcommands.

    The description and epilog are left out: they print only for `omh --help`, which never takes this path.
    """
    from .bare_launch import add_top_level_options

    parser = OmhArgumentParser(prog="omh", formatter_class=argparse.RawDescriptionHelpFormatter)
    add_top_level_options(parser)
    sub = parser.add_subparsers(dest="command", metavar="<command>")
    registrar(sub)
    return parser


def run_command(args: argparse.Namespace, raw_argv: list[str]) -> int:
    """Run a parsed subcommand: the tail `omh.commands.main.main` and the fast path share."""
    from ..core.errors import OmhError
    from ..local_store import FileLockTimeout
    from ..plugin_bundle.omh.runtime_paths import RuntimeBindingError
    from .bare_launch import _TUI_PASSTHROUGH_OPTIONS
    from .common import set_json_output_pretty

    # The command line as typed, for a refusal that must name the same
    # command back (`omh setup --interactive` without a terminal).
    args._argv = raw_argv
    set_json_output_pretty(bool(getattr(args, "pretty", False)))
    try:
        # Refuse a bare-launch flag given alongside a subcommand. Unlike
        # `--omh-home`/`--hermes-home`/`--scope`, these three do not apply to a
        # subcommand at all: they are forwarded to `hermes` when the bare launch
        # opens the terminal, and there is no terminal here. Ignoring one
        # silently would run the subcommand against a profile or session the
        # person believes they selected.
        for dest, flag in _TUI_PASSTHROUGH_OPTIONS:
            if getattr(args, dest, None) is not None:
                raise OmhError(
                    f"{flag} opens the OH-MY-HERMES terminal and cannot be combined "
                    f"with the '{args.command}' command."
                )
        return int(args.func(args))
    except OmhError as exc:
        print("\n".join(filter(None, (f"omh: {exc}", _broken(exc.__cause__)))), file=sys.stderr)
        return 2
    except RuntimeBindingError as exc:
        print(f"omh: {exc}; config.yaml in the Hermes home has to be plain YAML in UTF-8", file=sys.stderr)
        return 2
    except (ValueError, RecursionError) as exc:
        if not (said := _broken(exc)):
            raise
        print(said, file=sys.stderr)
        return 2
    except FileLockTimeout as exc:
        print(f"omh: {exc}; another OMH command is writing it, run this one again", file=sys.stderr)
        return 2


def _broken(exc: BaseException | None) -> str:
    """What to do about the damaged file `read_json_object` stopped at, or "" when that is not what went wrong."""
    path = getattr(exc, "broken_file", None)
    return path and f"omh: {path} is broken ({str(exc).removeprefix(f'{path}: ')}). Move it away and run the command again; only what this file held is lost." or ""


def fast_main(raw_argv: list[str]) -> int | None:
    """Run argv through its own subcommand's parser; None when the registrar is ambiguous or unknown."""
    registrar = registrar_for(raw_argv)
    if registrar is None:
        return None
    parser = build_fast_parser(registrar)
    normalized_argv = hoist_unambiguous_global_options(raw_argv, parser)
    args = parser.parse_args(normalized_argv)
    return run_command(args, raw_argv)
