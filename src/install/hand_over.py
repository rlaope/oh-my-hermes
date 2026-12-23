"""The hand-over, switched on and off as one piece: a chat that gives project work to a Hermes board worker.

The worker is the chat's own profile. Hermes runs a card there in a session of its own, with the shell the chat gives
up, so nobody needs a second profile. The tool lists are edited here because `hermes tools enable kanban` replaces a
short list by every tool it knows today, and nothing can take that back.
"""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from ..paths import OmhPaths
from ..plugin_bundle.omh import card_contract
from ..plugin_bundle.omh.kanban_board_reader import hermes_root
from ..plugin_bundle.omh.runtime_paths import config_scalar_text
from ..runtime.artifacts import read_state_result, update_state
from . import config_adapter as adapter
from .config_adapter import ConfigChange

# Whether the first `omh setup` of a home switches it on. An install that is there already never changes by itself.
ON_FOR_NEW_INSTALLS = True

STATE_KEY = "hand_over"
_SWITCH, _LISTS = "plugins.entries.omh.settings.main_session", "platform_toolsets"
# Hermes adds X search for an xAI login only while a list names none of its tools, so `kanban` alone would take it away.
_TOOLS = ["kanban", "x_search"]
_OFF = {"false", "off", "no", "0"}
_SHAPE = "config.yaml is written in a way OMH does not edit. Write `plugins`, `kanban`, `delegation` and `platform_toolsets` as plain YAML"


class CannotHandOver(ValueError):
    """Why this home cannot hand work over, in words for the person."""


def switch(paths: OmhPaths, on: bool, *, dry_run: bool = False) -> dict[str, Any]:
    """Switch it in this home. What it writes is recorded first, so a run cut short is finished or taken back by the next."""
    before = _recorded(paths) or {}
    record: dict[str, Any] = {"wrote": dict(before.get("wrote", {})), "made": list(before.get("made", []))}

    def edit(text: str) -> ConfigChange:
        return _turn_on(text, paths.hermes_home, record) if on else turn_off(text, record)

    try:
        change = adapter.update_config(paths.hermes_config_path, edit, omh_home=paths.omh_home, dry_run=True)
        if not dry_run:
            remember(paths, {**record, "pending": on})
            adapter.update_config(paths.hermes_config_path, edit, omh_home=paths.omh_home)
            remember(paths, record if on else {})
    except (ValueError, OSError, adapter.ConfigWriteRefused) as why:
        if not dry_run and isinstance(why, ValueError):  # the person's to settle, so no later setup tries again
            remember(paths, {**before, "pending": False})
        return {"status": "refused", "reason": str(why), "changed": False}
    return {"status": "on" if on else "off", "changed": change.changed}


def at_setup(paths: OmhPaths, *, new: bool = False, dry_run: bool = False) -> dict[str, Any]:
    """Switch it on in a new home, or where a run was cut short; of any other home only say how it stands."""
    record = _recorded(paths)
    if new or (record or {}).get("pending"):
        return switch(paths, True, dry_run=dry_run)
    on = card_contract.setting(paths.hermes_home, "main_session") == "free"
    return {"status": "on" if on else "available" if record is None else "off", "changed": False}


def recorded_in(state: dict[str, Any] | None, home: Path) -> dict[str, Any] | None:
    """What OMH wrote into this home's config; a profile cloned from the main one carries what it wrote there."""
    homes = (state or {}).get(STATE_KEY) or {}
    cloned = home if card_contract.setting(home, "main_session") != "free" else hermes_root(home)
    return homes.get(str(home / "config.yaml"), homes.get(str(cloned / "config.yaml")))


def _recorded(paths: OmhPaths) -> dict[str, Any] | None:
    return recorded_in(read_state_result(paths)[0], paths.hermes_home)


def remember(paths: OmhPaths, record: dict[str, Any]) -> None:
    """Keep `record` for this home; `pending` in it has the next setup switch the hand-over on."""
    homes = (read_state_result(paths)[0] or {}).get(STATE_KEY) or {}
    update_state(paths, {STATE_KEY: {**homes, str(paths.hermes_config_path): record}})


def tool_lists(text: str, section: str = _LISTS) -> dict[str, list[str]]:
    lists, followed = adapter._section_lists(text, section)
    if not followed:
        raise CannotHandOver(_SHAPE)
    return lists


def worker_problem(home: Path, text: str) -> str:
    """Why no worker takes a card this home's chat files, and what helps; "" when one does."""
    root, worker = hermes_root(home), card_contract.worker(home, text)
    works_in = root if worker == "default" else root / "profiles" / worker
    if not works_in.is_dir():
        return f"`kanban.default_assignee` names `{worker}`, and there is no such profile. Name one that exists, or take that line out"
    if works_in != home and not card_contract.enabled(home, worker):
        return f"`kanban.default_assignee` names `{worker}`, where OMH checks no cards. `omh handover on --profile {worker}` changes that"
    board = text if root == home else adapter.read_config(root / "config.yaml")  # the main profile's gateway starts every card
    if str(config_scalar_text(board, ("kanban", "dispatch_in_gateway"))).lower() in _OFF:
        return "`kanban.dispatch_in_gateway` is off, so nothing starts a card. `hermes config set kanban.dispatch_in_gateway true` changes that"
    allowed = adapter._section_lists(board, "kanban", "dispatch_profiles")[0]["dispatch_profiles"]
    if allowed and worker not in allowed:
        return f"`kanban.dispatch_profiles` leaves out `{worker}`, so nothing starts its cards. Add it there"
    return ""


def _turn_on(text: str, home: Path, record: dict[str, Any]) -> ConfigChange:
    """The config with all of it; raises where a setting of the person's stands against it."""
    if problem := worker_problem(home, text):
        raise CannotHandOver(problem)
    profile = home.name if home.parent.name == "profiles" else "default"
    lists, offered = tool_lists(text), tool_lists(text, "known_builtin_toolsets")
    # Hermes' own rule: what its checklist offered and the saved list leaves out was unchecked by the person.
    refused = {key for key, tools in lists.items() if "kanban" not in tools and (not tools or "kanban" in offered.get(key, []))}
    if "cli" in refused or "kanban" in adapter._section_lists(text, "agent", "disabled_toolsets")[0]["disabled_toolsets"]:
        hermes = "hermes" if profile == "default" else f"hermes -p {profile}"
        raise CannotHandOver(f"Hermes' `kanban` tools are switched off here. `{hermes} tools enable kanban` allows them")
    leaves = {_SWITCH: "free", "kanban.default_assignee": profile, "kanban.auto_decompose": "false"}
    if card_contract.worker(home, text) == profile:
        leaves["delegation.oneshot_max_children"] = "3"
    if "cli" not in lists:
        leaves[f"{_LISTS}.cli"] = f"[hermes-cli, {', '.join(_TOOLS)}]"

    def edit(body: str) -> ConfigChange:
        lines = body.splitlines()
        if any(adapter.section_edit_guard(lines, section) for section in ("plugins", "kanban", "delegation", _LISTS)):
            raise CannotHandOver(_SHAPE)
        for key, tools in lists.items():
            wanted = _TOOLS if all(tool.startswith("hermes-") for tool in tools) else _TOOLS[:1]
            if key not in refused and "kanban" not in tools:
                _edit_list(lines, _line(lines, f"{_LISTS}.{key}"), wanted, add=True)
                record["wrote"][f"{_LISTS}.{key}"] = wanted
        for path, value in leaves.items():
            if _line(lines, path) is None:  # else it is the person's own
                parts = path.split(".")
                above = [".".join(parts[:depth]) for depth in range(1, len(parts))]
                record["made"] += [p for p in above if _line(lines, p) is None and p not in record["made"]]
                lines = adapter._insert_block_leaf(lines, tuple(parts), value) or []
                record["wrote"][path] = value
            if not lines:
                raise CannotHandOver(_SHAPE)
        new = adapter._joined(lines)
        return ConfigChange(new != body, "hand-over on", new)

    change = adapter._with_document_body(text, edit)
    for key, stands_against in (("main_session", lambda value: value != "free"), (card_contract.SETTING, lambda value: value in _OFF)):
        value = str(config_scalar_text(change.text, (*_SWITCH.split(".")[:-1], key))).lower()
        if stands_against(value):
            raise CannotHandOver(f"`{key}` is set to `{value}` in config.yaml, and OMH leaves your own settings alone")
    if "kanban" not in tool_lists(change.text).get("cli", []):
        raise CannotHandOver(_SHAPE)
    return change


def turn_off(text: str, record: dict[str, Any] | None) -> ConfigChange:
    """The config without what `record` says OMH wrote; a value that reads differently by now is the person's."""
    wrote = {_SWITCH: "free", **(record or {}).get("wrote", {})}

    def edit(body: str) -> ConfigChange:
        lines = body.splitlines()
        made = {*(record or {}).get("made", [])}
        if _line(lines, _SWITCH) is not None:
            made |= {"plugins.entries.omh", "plugins.entries.omh.settings"}  # nobody else's, when the switch was the last thing in it
        for path, value in wrote.items():
            at = _line(lines, path)
            if at is None:
                continue
            if lines[at].partition(":")[2].strip().strip("'\"") == value:
                del lines[at]
            elif path.startswith(_LISTS):
                _edit_list(lines, at, _TOOLS if isinstance(value, str) else value, add=False)
        for path in sorted(made, key=len, reverse=True):
            at = _line(lines, path)
            if at is not None and not lines[at].partition(":")[2].strip() and not adapter._has_child_lines(lines, at):
                del lines[at]
                if "." not in path and at and not lines[at - 1].strip():
                    del lines[at - 1]
        new = adapter._joined(lines)
        return ConfigChange(new != body, "hand-over off", new)

    return adapter._with_document_body(text, edit)


def _line(lines: list[str], path: str) -> int | None:
    chain = adapter._block_key_chain(lines, tuple(path.split(".")))
    return chain[-1] if chain else None


def _edit_list(lines: list[str], at: int | None, tools: list[str], *, add: bool) -> None:
    """Add `tools` at the end of the list the key at line `at` holds, or take them out, on one line or one per line."""
    if at is None:
        raise CannotHandOver(_SHAPE)
    head, _, rest = lines[at].partition(":")
    value = adapter._split_trailing_comment(rest)[0].rstrip()
    comment = rest[len(value) :]
    if value:
        if add:
            value = f"{value[:-1].rstrip(' ,')}, {', '.join(tools)}]"
        for tool in () if add else tools:
            value = re.sub(rf",\s*(['\"]?){tool}\1(?=\s*[,\]])|(?<=\[)\s*(['\"]?){tool}\2\s*,", "", value, count=1)
        lines[at] = f"{head}:{value}{comment}"
        return
    last = end = at
    while end + 1 < len(lines) and lines[end + 1].strip()[:1] in ("", "-", "#"):
        end += 1
        last = end if lines[end].strip().startswith("-") else last
    if add:
        pad = lines[last].partition("-")[0]
        lines[last + 1 : last + 1] = [f"{pad}- {tool}" for tool in tools]
    else:
        lines[at + 1 : last + 1] = [line for line in lines[at + 1 : last + 1] if line.strip().removeprefix("- ").strip("'\"") not in tools]
