"""The hand-over, switched on and off as one piece: a chat that gives project work to a Hermes board worker.

The worker is the chat's own profile. Hermes runs a card there in a session of its own, with the project the chat leaves
to it, so nobody needs a second profile. The tool lists are edited here because `hermes tools enable kanban` replaces a
short list by every tool it knows today, and nothing can take that back.

An edit that could not be taken back is not made, and only what the record names is taken out.
"""

from __future__ import annotations

from contextlib import suppress
import os
from pathlib import Path
import re
from typing import Any

from ..paths import OmhPaths
from ..plugin_bundle.omh import card_contract
from ..plugin_bundle.omh.buzz_diagnostics import _dotenv_keys
from ..plugin_bundle.omh.delegation_provider import ROUTE_KEYS
from ..plugin_bundle.omh.kanban_board_reader import hermes_root
from ..plugin_bundle.omh.runtime_paths import config_scalar_text, plugin_setting_text
from ..runtime.state_store import read_state_result, update_state
from . import config_adapter as adapter
from .config_adapter import ConfigChange
from .plugin_loader_observation import expanded, managed_settings, places_with_board, resolve_hermes_code_root

# Whether the first `omh setup` of a home switches it on. An install that is there already never changes by itself.
ON_FOR_NEW_INSTALLS = True

STATE_KEY = "hand_over"
_SWITCH, _LISTS, _OFFERED = "plugins.entries.omh.settings.main_session", "platform_toolsets", "known_builtin_toolsets"
_OLDER = "plugins.entries.omh.config.main_session"  # where Hermes looks next
# Hermes adds X search for an xAI login only while a list names none of its tools, so `kanban` alone would take it away.
_TOOLS = ["kanban", "x_search"]
# Where a person chats. No other place gets the board, also none OMH does not know: a card starts a worker with a shell, and what
# files it may be a webhook. Hermes gives each of these the tools of `hermes-cli`; `hermes-discord` in a list adds its admin tools.
_CHATS = ("cli", "discord", "telegram", "slack", "whatsapp", "whatsapp_cloud", "signal", "bluebubbles", "mattermost", "matrix")
_SECTIONS = ("plugins", "kanban", "delegation", _LISTS)
# Where Hermes posts each tool call, or what the model says between two of them, unless told otherwise. The terminal reads other settings.
_POSTED = {"tool_progress": ("discord", "whatsapp", "mattermost", "matrix"),
           "interim_assistant_messages": ("discord", "telegram", "slack", "whatsapp", "matrix")}
_PROGRESS = "HERMES_TOOL_PROGRESS_MODE"  # Hermes' older way to choose `tool_progress`; a line in the config would win over it. The other has none
_OFF = {"false", "off", "no", "0"}
_NOTHING = (None, "", {})  # what Hermes itself writes for "not set"
_SHAPE = "config.yaml is written in a way OMH does not edit. Write `plugins`, `kanban`, `delegation` and `platform_toolsets` as plain YAML"
_LEFT = f"{_SHAPE}, or take `main_session: free` out yourself"


class CannotHandOver(ValueError):
    """Why this home cannot hand work over, in words for the person."""


def switch(paths: OmhPaths, on: bool, *, dry_run: bool = False) -> dict[str, Any]:
    """Switch it in this home. What it writes is recorded first, so a run cut short is finished or taken back by the next."""
    before = _recorded(paths) or {}
    record: dict[str, Any] = {}

    def edit(text: str) -> ConfigChange:
        nonlocal record
        record = written(text, before)
        if not on:
            return turn_off(text, {**record, "wrote": {_SWITCH: "free", _OLDER: "free", **record["wrote"]}})
        try:
            return _turn_on(text, paths.hermes_home, record, (*_SECTIONS, "display"))
        except ValueError:  # a `display` OMH does not read or edit costs the quiet chats, never the hand-over
            record = written(text, before)
            return _turn_on(text, paths.hermes_home, record, _SECTIONS)

    try:
        change = adapter.update_config(paths.hermes_config_path, edit, omh_home=paths.omh_home, dry_run=True)
        if not dry_run:
            remember(paths, {**record, "pending": "on" if on else "off"})
            adapter.update_config(paths.hermes_config_path, edit, omh_home=paths.omh_home)
            with suppress(OSError):  # it is done, and the first note holds what the next run needs
                remember(paths, record if on else {})
    except (ValueError, OSError, adapter.ConfigWriteRefused) as why:
        if not dry_run and before.get("pending") and isinstance(why, ValueError):  # the person's to settle, so no later setup tries again
            remember(paths, {**before, "pending": "refused"})
        return {"status": "refused", "reason": str(why), "changed": False}
    return {"status": "on" if on else "off", "changed": change.changed, **({} if on or record["wrote"] or not change.changed else {"unrecorded": True})}


def at_setup(paths: OmhPaths, *, new: bool = False, dry_run: bool = False) -> dict[str, Any]:
    """Switch it on in a new home, or where a run was cut short; of any other home only say how it stands."""
    record = _recorded(paths)
    pending = "on" if new else (record or {}).get("pending")
    if pending in ("on", "off"):
        done = switch(paths, pending == "on", dry_run=dry_run)
        if pending == "on" or done["status"] == "off":  # an `off` that is refused leaves the chat as it is
            return done
    on = card_contract.setting(paths.hermes_home, "main_session") == "free"
    return {"status": "on" if on else "available" if record is None else "off", "changed": False}


def is_new(paths: OmhPaths, config_text: str) -> bool:
    """Whether nothing here knows OMH: no word of it in the config, and in its own home no setup or choice from before."""
    state, error = read_state_result(paths)
    earlier = set(state or {}) - {"schema_version", "updated_at", "last_doctor"}
    return not (error or earlier or paths.setup_profile_path.exists() or re.search(r"\bomh\b", config_text))


def _recorded(paths: OmhPaths) -> dict[str, Any] | None:
    return ((read_state_result(paths)[0] or {}).get(STATE_KEY) or {}).get(str(paths.hermes_config_path))


def remember(paths: OmhPaths, record: dict[str, Any]) -> None:
    """Keep `record` for this home; `pending: on` in it has the next setup switch the hand-over on."""
    homes = (read_state_result(paths)[0] or {}).get(STATE_KEY) or {}
    if "state_write_error" in update_state(paths, {STATE_KEY: {**homes, str(paths.hermes_config_path): record}}):
        raise OSError(f"OMH cannot write {paths.runtime_state_path}, where it notes what it changes")


def written(text: str, record: dict[str, Any] | None) -> dict[str, Any]:
    """`record` as it holds for this config. A run cut short wrote all of it, the switch included, or nothing; then what is there is the person's."""
    if not record or record.get("pending") and _setting(text, "main_session") != "free":
        record = {}
    return {"wrote": dict(record.get("wrote", {})), "made": list(record.get("made", []))}


def tool_lists(text: str, section: str = _LISTS) -> dict[str, list[str]]:
    lists, followed = adapter._section_lists(text, section)
    if not followed:
        raise CannotHandOver(_SHAPE)
    return lists


def with_board(text: str, home: Path, places: list[str]) -> list[str]:
    """Those of `places` whose sessions can file a card. Hermes says it, since a line does not show every form it reads; without an answer the lists do."""
    if (said := places_with_board(text, places, home)) is not None:
        return said
    off, followed = adapter._section_lists(text, "agent", "disabled_toolsets")
    lists = adapter._section_lists(text, _LISTS)[0]
    return [place for place in places if followed and "kanban" not in off["disabled_toolsets"] and "kanban" in lists.get(place, [])]


def without_board(text: str, home: Path, places: list[str]) -> str:
    """Which of `places` cannot file a card, and what helps; "" when all can."""
    can, lists = with_board(text, home, places), adapter._section_lists(text, _LISTS)[0]
    without = [place for place in places if place not in can]
    helps = []
    for place in without:
        command = f"`hermes tools enable kanban --platform {place}`"
        if place not in _CHATS:
            command += ", if only people you trust write there"
        elif place not in lists:
            command = "`omh handover off` and then `omh handover on`"
        helps.append(command)
    return f"{', '.join(without)}. {'; '.join(dict.fromkeys(helps))}" if without else ""


def _names(text: str, section: str, key: str) -> list[str] | None:
    """The names a setting holds as a list or as one line of text, lower case as Hermes compares them; None without the key."""
    lists = adapter._section_lists(text, section)[0]
    if key not in lists:
        return None
    lines, said = adapter._document_body(text).splitlines(), ""
    if not lists[key] and (at := _line(lines, f"{section}.{key}")) is not None:
        said = adapter._yaml_code(lines[at]).partition(":")[2]
        while said.count("[") > said.count("]") and at + 1 < len(lines):  # a list over several lines
            at += 1
            said += f" {adapter._yaml_code(lines[at])}"
    return [name.lower() for name in lists[key] or re.findall(r"[\w-]+", said)]


def _named(text: str, home: Path) -> str:
    """The config to read names of `kanban` from: each `${VAR}` there as Hermes resolves it, or as written where it gives no answer. Never shown.
    A switch or a number is read as written: from a variable Hermes gets a text, which is on whatever it says, and no number."""
    lines, at, ours = adapter._document_body(text).splitlines(), [], False
    for number, line in enumerate(lines):
        ours = line.startswith("kanban:") if adapter._ends_top_level_node(line) else ours
        at += [number] if ours and "${" in line else []
    for number, line in zip(at, at and expanded([lines[number] for number in at], home) or []):
        lines[number] = line
    return "\n".join(lines)


def worker_problem(home: Path, text: str) -> str:
    """Why no worker takes and checks a card this home's chat files, and what helps; "" when one does. `main_session._nobody` asks Hermes the same."""
    root, worker = hermes_root(home), card_contract.worker(home, _named(text, home))
    works_in = root if worker == "default" else root / "profiles" / worker
    if not works_in.is_dir():
        return f"`kanban.default_assignee` names `{config_scalar_text(text, ('kanban', 'default_assignee'))}`, and there is no such profile. Name one that exists, or take that line out"
    if works_in != home and not card_contract.enabled(home, worker):
        return f"`kanban.default_assignee` names `{worker}`, where OMH checks no cards. `omh handover on --profile {worker}` changes that"
    board = text if root == home else adapter.read_config(root / "config.yaml")  # the main profile's gateway starts every card
    if str(config_scalar_text(board, ("kanban", "dispatch_in_gateway"))).lower() in _OFF:
        return "`kanban.dispatch_in_gateway` is off, so nothing starts a card. `hermes config set kanban.dispatch_in_gateway true` changes that"
    if re.fullmatch(r"0+|-\d+", str(config_scalar_text(board, ("kanban", "max_spawn")))):
        return "`kanban.max_spawn` is 0, so nothing starts a card. `hermes config set kanban.max_spawn 1` changes that"
    allowed = _names(_named(board, root), "kanban", "dispatch_profiles")
    if allowed is not None and worker not in allowed:
        return f"`kanban.dispatch_profiles` leaves out `{worker}`, so nothing starts its cards. Add it there"
    return ""


def _turn_on(text: str, home: Path, record: dict[str, Any], sections: tuple[str, ...]) -> ConfigChange:
    """The config with all of it; raises where a setting of the person's stands against it, or `turn_off` could not take it back."""
    if problem := worker_problem(home, text):
        raise CannotHandOver(problem)
    for key, fits in (("main_session", {"free"}), (card_contract.SETTING, {"1", "true", "on", "yes"})):
        value = _setting(text, key)
        if value is not None and value not in fits:
            raise CannotHandOver(f"`{key}` is set to `{value}` in config.yaml, and OMH leaves your own settings alone")
    profile = home.name if home.parent.name == "profiles" else "default"
    switched_off = f"Hermes' `kanban` tools are switched off here. `hermes{'' if profile == 'default' else f' -p {profile}'} tools enable kanban` allows them"
    lists, offered = tool_lists(text), tool_lists(text, _OFFERED)
    # Hermes' own rule: what its checklist offered and the saved list leaves out was unchecked by the person.
    refused = {key for key, tools in lists.items() if "kanban" not in tools and (not tools or "kanban" in offered.get(key, []))}
    if "cli" in refused:
        raise CannotHandOver(switched_off)
    bare = turn_off(text, record).text
    leaves = {**({} if _setting(bare, "main_session") else {_SWITCH: "free"}), "kanban.default_assignee": profile, "kanban.auto_decompose": "false"}
    own, managed = adapter._document_body(bare).splitlines(), managed_settings(("kanban", "delegation", "display", _PROGRESS), home)
    if managed is None:
        raise CannotHandOver("Hermes did not say what your administrator's config sets, and that goes before what OMH would write here")
    worker, at = card_contract.worker(home, _named(text, home)), _line(own, "kanban.auto_decompose")
    split = at is not None and _value(own[at]).lower() not in {*_OFF, "n", "null", "~", ""}  # a text is on, as in Hermes
    for path, fits in (("kanban.default_assignee", lambda value: str(value).strip().lower() == worker), ("kanban.auto_decompose", lambda value: split or not value)):
        if (value := _holds(managed, path)) not in _NOTHING and not fits(value):
            raise CannotHandOver(f"your administrator's config sets `{path}`, and that goes before what OMH would write here or you chose")
    if worker == profile:
        leaves["delegation.oneshot_max_children"] = "3"
        if not any(_given(own, path) or _holds(managed, path) not in _NOTHING for path in (f"delegation.{key}" for key in (*ROUTE_KEYS, "backend"))):
            leaves["delegation.backend"] = "omh"  # a review runs on another maker's model; who set anything of the helpers' route keeps it
    leaves |= {f"{_LISTS}.{chat}": f"[hermes-cli, {', '.join(_TOOLS)}]" for chat in _CHATS if chat not in lists}
    leaves |= {f"display.platforms.{chat}.{key}": "false" for key, chats in _POSTED.items() for chat in chats
               if "display" in sections and not _chosen(own, managed, home, key, chat)}
    # What an earlier run wrote and this one would not, since the person has chosen otherwise by now.
    over = {path: record["wrote"].pop(path) for path in [*record["wrote"]] if path not in leaves and path.partition(".")[0] in {*sections} - {_LISTS}}
    kept = turn_off(text, {**record, "wrote": over}).text

    def edit(body: str) -> ConfigChange:
        lines = body.splitlines()
        ours, judged = False, []  # a quoted key below another section, such as Discord's channel ids, is no concern of this edit
        for line in lines:
            ours = line.partition(":")[0] in sections if adapter._ends_top_level_node(line) else ours
            judged.append(line if ours else re.sub(r"""(^\s+|[{,]\s*)(["'])[^"']*\2(?=\s*:)""", r"\1k", line))
        if any(adapter.section_edit_guard(judged, section) for section in sections):
            raise CannotHandOver(_SHAPE)
        for key, tools in lists.items():
            at = _line(lines, f"{_LISTS}.{key}")
            if at is not None and key in _CHATS and key not in refused and "kanban" not in tools:
                wanted = _TOOLS if all(tool.startswith("hermes-") for tool in tools) else _TOOLS[:1]
                _edit_list(lines, at, wanted, add=True)
                record["wrote"][f"{_LISTS}.{key}"] = wanted
        for path, value in leaves.items():
            if _line(lines, path) is None:  # else it is the person's own
                parts = path.split(".")
                above = [".".join(parts[:depth]) for depth in range(1, len(parts))]
                record["made"] += [p for p in above if _line(lines, p) is None and p not in record["made"]]
                lines = adapter._insert_block_leaf(lines, tuple(parts), value) or []
                record["wrote"][path] = value
        return ConfigChange(True, "hand-over on", adapter._joined(lines))

    change = adapter._with_document_body(kept, edit)
    now = tool_lists(change.text)
    if (_setting(change.text, "main_session") != "free" or not all("kanban" in now.get(chat, []) for chat in {*_CHATS} - refused)
            or turn_off(change.text, record).text.rstrip("\n") != bare.rstrip("\n")):
        raise CannotHandOver(_SHAPE)
    if "disabled_toolsets" in text and not with_board(change.text, home, ["cli"]):
        raise CannotHandOver(switched_off)
    return ConfigChange(change.text != text, change.message, change.text)


def turn_off(text: str, record: dict[str, Any]) -> ConfigChange:
    """The config without what `record` says OMH wrote; a value that reads differently by now is the person's."""
    wrote, made = record["wrote"], [*record["made"]]
    lines = text.splitlines()
    for at in (_line(lines, path) for path in wrote if path.startswith(_LISTS)):  # a list the person wrapped goes back on one line
        while at is not None and (code := adapter._yaml_code(lines[at])).count("[") > code.count("]"):
            if code.rstrip() != lines[at].rstrip() or at + 1 == len(lines):
                raise CannotHandOver(_LEFT)
            lines[at] = f"{code.rstrip()} {lines.pop(at + 1).strip()}"
            text = adapter._joined(lines)
    lists, offered = (adapter._section_lists(text, section)[0] for section in (_LISTS, _OFFERED))
    # Saved in `hermes tools` since, which names each toolset itself; and whether `kanban` was left ticked.
    saved = {key: "kanban" in tools for key, tools in lists.items() if f"{_LISTS}.{key}" in wrote and "kanban" in offered.get(key, [])
             and not any(tool.startswith("hermes-") for tool in tools)}

    def edit(body: str) -> ConfigChange:
        lines = body.splitlines()
        if _line(lines, _SWITCH) is not None and _SWITCH in wrote:
            made.extend(["plugins.entries.omh", "plugins.entries.omh.settings"])  # they go with the switch when it was all they held
        for path, value in wrote.items():
            at = _line(lines, path)
            if at is not None and _value(lines[at]) == value:
                del lines[at]
            elif at is not None and path.startswith(_LISTS):
                key = path.rpartition(".")[2]
                # X search was ticked there, and `kanban` still noted as offered would read as unticked.
                _edit_list(lines, at, _TOOLS[:1] if key in saved else _TOOLS if isinstance(value, str) else value, add=False)
                if saved.get(key) and (at := _line(lines, f"{_OFFERED}.{key}")) is not None:
                    _edit_list(lines, at, _TOOLS[:1], add=False)
        for path in sorted(made, key=len, reverse=True):
            at = _line(lines, path)
            if at is not None and lines[at].rstrip().endswith(":") and not any(where.startswith(f"{path}.") for where, _ in _outline(lines, [])):
                del lines[at]
                if "." not in path and at and not lines[at - 1].strip():
                    del lines[at - 1]
        new = adapter._joined(lines)
        return ConfigChange(new != body, "hand-over off", new)

    change, named = adapter._with_document_body(text, edit), [*wrote, *made, *(f"{_OFFERED}.{key}" for key in saved)]
    was, now = ({key: [tool for tool in tools if tool not in _TOOLS] for key, tools in adapter._section_lists(config, _LISTS)[0].items()}
                for config in (text, change.text))
    if (_outline(text.splitlines(), named) != _outline(change.text.splitlines(), named) or any(was.get(key) != now[key] for key in now)
            or _SWITCH in wrote and _setting(change.text, "main_session") == "free"):
        raise CannotHandOver(_LEFT)
    return change


def _outline(lines: list[str], named: list[str]) -> list[tuple[str, str]]:
    """Every line that says something, below which keys it stands, and what it says; without the lines of the keys in `named`."""
    above: list[tuple[int, str]] = []
    found = []
    for line in lines:
        said = line.strip()
        if said.startswith("#"):
            found.append(("", said))
        elif said:
            depth = 2 * (len(line) - len(line.lstrip())) + said.startswith("-")  # a list may stand level with its key
            above = [key for key in above if key[0] < depth]
            where = "".join(f"{key}." for _, key in above)
            above.append((depth, said.partition(":")[0]))
            if where + above[-1][1] not in named and not (where[:-1] in named and _value(f":{said[1:]}") in _TOOLS):
                found.append((where, said))
    return found


def _line(lines: list[str], path: str) -> int | None:
    chain = adapter._block_key_chain(lines, tuple(path.split(".")))
    return chain[-1] if chain else None


def _holds(config: Any, path: str) -> Any:
    """What a parsed config holds at this path. One value in place of a section stands for all of it."""
    for key in path.split("."):
        config = config.get(key) if isinstance(config, dict) else config
    return config


def _chosen(own: list[str], managed: dict[str, Any], home: Path, key: str, chat: str) -> bool:
    """Whether a choice of `key` for `chat` is saved anywhere Hermes reads one: this config and the administrator's, and for `tool_progress`
    its older list by chat and its variable, which the environment, an env file and a line at the root of either config can set."""
    places = [f"display.{key}"]
    if key == "tool_progress":
        if os.environ.get(_PROGRESS) or any(_PROGRESS in _dotenv_keys(path) for path in (
                home / ".env", home / ".op.env", resolve_hermes_code_root(home) / ".env")):
            return True
        places += [f"display.tool_progress_overrides.{chat}", _PROGRESS]
    # A key OMH could write is one the person left out for sure.
    return any(adapter._insert_block_leaf(own, tuple(path.split(".")), "x") is None or _holds(managed, path) not in _NOTHING for path in places)


def _given(lines: list[str], path: str) -> bool:
    """Whether this key holds something, or may; what Hermes itself writes for "not set" is nothing."""
    at = _line(lines, path)
    if at is None:
        return adapter._insert_block_leaf(lines, tuple(path.split(".")), "x") is None
    below = next((line for line in lines[at + 1 :] if adapter._yaml_code(line).strip()), "")
    depth, own = (len(line) - len(line.lstrip()) for line in (below, lines[at]))
    return _value(lines[at]) not in ("", "null", "~", "{}") or depth > own or (depth == own and below.lstrip().startswith("- "))


def _setting(text: str, key: str) -> str | None:
    """An OMH setting as the running plugin reads it, the older `config:` place included."""
    value = plugin_setting_text(text, key)
    return value if value is None else value.strip().lower()


def _value(line: str) -> str:
    said = adapter._yaml_code(line).partition(":")[2].strip()  # quotes that make a text of a switch, a number or nothing count, as in Hermes
    return said if re.fullmatch(r"""(["'])(true|false|yes|no|y|n|on|off|null|~|\d[\d_]*)\1""", said, re.I) else said.strip("'\"")


def _edit_list(lines: list[str], at: int, tools: list[str], *, add: bool) -> None:
    """Add `tools` at the end of the list the key at line `at` holds, or take them out, on one line or one per line."""
    head, _, rest = lines[at].partition(":")
    value = adapter._yaml_code(rest).rstrip()
    comment = rest[len(value) :]
    if value:
        if add:
            inner = value[:-1].rstrip(" ,")
            value = f"{inner}, {', '.join(tools)}{value[len(inner) :].replace(',', '')}"
        for tool in () if add else tools:
            value = re.sub(rf",\s*(['\"]?){tool}\1(?=\s*[,\]])|(?<=\[)\s*(['\"]?){tool}\2(?:\s*,|(?=\s*\]))", "", value, count=1)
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
        lines[at + 1 : last + 1] = kept = [line for line in lines[at + 1 : last + 1] if _value(f":{line.strip()[1:]}") not in tools]
        if last > at and not any(line.strip().startswith("-") for line in kept):
            lines[at] = f"{head}: []{comment}"  # without a value Hermes gives the chat every default tool
