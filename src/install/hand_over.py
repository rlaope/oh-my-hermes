"""The hand-over, switched on and off as one piece: a chat that gives project work to a Hermes board worker.

The worker is the chat's own profile. Hermes runs a card there in a session of its own, with the shell the chat gives
up, so nobody needs a second profile. The tool lists are edited here because `hermes tools enable kanban` replaces a
short list by every tool it knows today, and nothing can take that back.

An edit that could not be taken back is not made, and only what the record names is taken out.
"""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import suppress
from pathlib import Path
import re
from typing import Any

from ..paths import OmhPaths
from ..plugin_bundle.omh import card_contract
from ..plugin_bundle.omh.kanban_board_reader import hermes_root
from ..plugin_bundle.omh.runtime_paths import config_scalar_text, plugin_setting_text
from ..runtime.artifacts import read_state_result, update_state
from . import config_adapter as adapter
from .config_adapter import ConfigChange

# Whether the first `omh setup` of a home switches it on. An install that is there already never changes by itself.
ON_FOR_NEW_INSTALLS = True

STATE_KEY = "hand_over"
_SWITCH, _LISTS = "plugins.entries.omh.settings.main_session", "platform_toolsets"
_OLDER = "plugins.entries.omh.config.main_session"  # where Hermes looks next
# Hermes adds X search for an xAI login only while a list names none of its tools, so `kanban` alone would take it away.
_TOOLS = ["kanban", "x_search"]
_SECTIONS = ("plugins", "kanban", "delegation", _LISTS)
_ALL = "toolsets"  # what Hermes gives every platform without a list of its own, also one that is connected later
# Where `main_session` keeps out of it, or only answers (email). Each gets a list with the tools Hermes gives it anyway: `_ALL` would
# add the board, and with it a worker's shell for what a webhook brings. For Teams' Graph webhook Hermes names no toolset, so it gets an empty one.
_NO_CHAT = {name: f"[hermes-{name.replace('_', '-')}]" for name in ("email", "webhook", "api_server", "cron", "a2a", "acp")}
_NO_CHAT["msgraph_webhook"] = "[context_engine]"
_OFF = {"false", "off", "no", "0"}
_SHAPE = "config.yaml is written in a way OMH does not edit. Write `plugins`, `kanban`, `delegation`, `toolsets` and `platform_toolsets` as plain YAML"
_LEFT = f"{_SHAPE}, or take `main_session: free` out yourself"


class CannotHandOver(ValueError):
    """Why this home cannot hand work over, in words for the person."""


def switch(paths: OmhPaths, on: bool, *, dry_run: bool = False, anew: bool = False) -> dict[str, Any]:
    """Switch it in this home. What it writes is recorded first, so a run cut short is finished or taken back by the next.

    `anew`: take out what is noted and write what is written today, without what the person took out since."""
    before = _recorded(paths) or {}
    record: dict[str, Any] = {}

    def edit(text: str) -> ConfigChange:
        nonlocal record
        record = written(text, before)
        gone: set[str] = set()
        if anew:
            lines, lists = adapter._document_body(text).splitlines(), tool_lists(text)
            for path in record["wrote"]:
                emptied = path.startswith(_LISTS) and "kanban" not in lists.get(path.rpartition(".")[2], [])
                if emptied or _line(lines, path) is None:
                    gone.add(path)
            text, record = turn_off(text, record).text, {"wrote": {}, "made": []}
        return _turn_on(text, paths.hermes_home, record, gone) if on else turn_off(
            text, {**record, "wrote": {_SWITCH: "free", _OLDER: "free", **record["wrote"]}})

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
    if (done := repair(paths, dry_run=dry_run)).get("status") == "on":
        return done
    record = _recorded(paths)
    pending = "on" if new else (record or {}).get("pending")
    if pending in ("on", "off"):
        done = switch(paths, pending == "on", dry_run=dry_run)
        if pending == "on" or done["status"] == "off":  # an `off` that is refused leaves the chat as it is
            return done
    on = card_contract.setting(paths.hermes_home, "main_session") == "free"
    return {"status": "on" if on else "available" if record is None else "off", "changed": False}


def repair(paths: OmhPaths, *, dry_run: bool = False) -> dict[str, Any]:
    """Where it is on from before `_ALL` was written, in a bot profile too, give the messengers what they lack, once. Says what this home got."""
    renewed = {}
    for config, noted in _homes(paths).items():
        home = OmhPaths(omh_home=paths.omh_home, hermes_home=Path(config).parent)
        if noted.get("wrote") and not noted.get("pending") and _ALL not in noted["wrote"] and _lacks_all(home):
            renewed[config] = switch(home, True, dry_run=dry_run, anew=True)
    return renewed.get(str(paths.hermes_config_path), {})


def is_new(paths: OmhPaths, config_text: str) -> bool:
    """Whether nothing here knows OMH: no word of it in the config, and in its own home no setup or choice from before."""
    state, error = read_state_result(paths)
    earlier = set(state or {}) - {"schema_version", "updated_at", "last_doctor"}
    return not (error or earlier or paths.setup_profile_path.exists() or re.search(r"\bomh\b", config_text))


def _homes(paths: OmhPaths) -> dict[str, dict[str, Any]]:
    return (read_state_result(paths)[0] or {}).get(STATE_KEY) or {}


def _recorded(paths: OmhPaths) -> dict[str, Any] | None:
    return _homes(paths).get(str(paths.hermes_config_path))


def _lacks_all(paths: OmhPaths) -> bool:
    try:
        return card_contract.setting(paths.hermes_home, "main_session") == "free" and "kanban" not in (
            _everywhere(adapter.read_config(paths.hermes_config_path)) or [])
    except (OSError, ValueError):
        return False


def remember(paths: OmhPaths, record: dict[str, Any]) -> None:
    """Keep `record` for this home; `pending: on` in it has the next setup switch the hand-over on."""
    if "state_write_error" in update_state(paths, {STATE_KEY: {**_homes(paths), str(paths.hermes_config_path): record}}):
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


def _everywhere(text: str) -> list[str] | None:
    """The top-level `toolsets`, None without one."""
    lines = adapter._document_body(text).splitlines()
    if (at := _line(lines, _ALL)) is None:
        return None
    end = next((i for i in range(at + 1, len(lines)) if adapter._ends_top_level_node(lines[i]) and lines[i][0] != "-"), len(lines))
    lists, followed = adapter._section_lists("\n".join(["all:", *(f"  {line}" for line in lines[at:end])]), "all", _ALL)
    if not followed:
        raise CannotHandOver(_SHAPE)
    return lists[_ALL]


def _unchecked(text: str, lists: dict[str, list[str]]) -> set[str]:
    """Hermes' own rule: what its checklist offered and the saved list leaves out was unchecked by the person."""
    offered = tool_lists(text, "known_builtin_toolsets")
    return {key for key, tools in lists.items() if "kanban" not in tools and (not tools or "kanban" in offered.get(key, []))}


def without_board(text: str, chats: Iterable[str]) -> str:
    """Which of `chats` cannot file a card, since Hermes gives them no `kanban` tools, and what helps; "" when all can."""
    if "kanban" in (_names(text, "agent", "disabled_toolsets") or []):
        return "every chat. `hermes tools enable kanban` changes that"
    lists, others = tool_lists(text), _everywhere(text) or []
    unchecked = _unchecked(text, lists)
    without = [chat for chat in chats if chat not in _NO_CHAT and "kanban" not in lists.get(chat, others)]
    if not without:
        return ""
    helps = {f"`hermes tools enable kanban --platform {chat}`" if chat in unchecked else "`omh handover on`": None for chat in without}
    return f"{', '.join(without)}. {' and '.join(helps)} {'changes' if len(helps) == 1 else 'change'} that"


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


def worker_problem(home: Path, text: str) -> str:
    """Why no worker takes and checks a card this home's chat files, and what helps; "" when one does. `main_session._nobody` asks Hermes the same."""
    root, worker = hermes_root(home), card_contract.worker(home, text)
    works_in = root if worker == "default" else root / "profiles" / worker
    if not works_in.is_dir():
        return f"`kanban.default_assignee` names `{worker}`, and there is no such profile. Name one that exists, or take that line out"
    if works_in != home and not card_contract.enabled(home, worker):
        return f"`kanban.default_assignee` names `{worker}`, where OMH checks no cards. `omh handover on --profile {worker}` changes that"
    board = text if root == home else adapter.read_config(root / "config.yaml")  # the main profile's gateway starts every card
    if str(config_scalar_text(board, ("kanban", "dispatch_in_gateway"))).lower() in _OFF:
        return "`kanban.dispatch_in_gateway` is off, so nothing starts a card. `hermes config set kanban.dispatch_in_gateway true` changes that"
    if re.fullmatch(r"0+|-\d+", str(config_scalar_text(board, ("kanban", "max_spawn")))):
        return "`kanban.max_spawn` is 0, so nothing starts a card. `hermes config set kanban.max_spawn 1` changes that"
    allowed = _names(board, "kanban", "dispatch_profiles")
    if allowed is not None and worker not in allowed:
        return f"`kanban.dispatch_profiles` leaves out `{worker}`, so nothing starts its cards. Add it there"
    return ""


def _turn_on(text: str, home: Path, record: dict[str, Any], gone: set[str]) -> ConfigChange:
    """The config with all of it but `gone`; raises where a setting of the person's stands against it, or `turn_off` could not take it back."""
    if problem := worker_problem(home, text):
        raise CannotHandOver(problem)
    for key, fits in (("main_session", {"free"}), (card_contract.SETTING, {"1", "true", "on", "yes"})):
        value = _setting(text, key)
        if value is not None and value not in fits:
            raise CannotHandOver(f"`{key}` is set to `{value}` in config.yaml, and OMH leaves your own settings alone")
    profile = home.name if home.parent.name == "profiles" else "default"
    lists, others = tool_lists(text), _everywhere(text)
    refused = _unchecked(text, lists)
    if "cli" in refused or "kanban" in (_names(text, "agent", "disabled_toolsets") or []):
        hermes = "hermes" if profile == "default" else f"hermes -p {profile}"
        raise CannotHandOver(f"Hermes' `kanban` tools are switched off here. `{hermes} tools enable kanban` allows them")
    leaves = {} if _setting(text, "main_session") else {_SWITCH: "free"}
    leaves |= {"kanban.default_assignee": profile, "kanban.auto_decompose": "false"}
    if card_contract.worker(home, text) == profile:
        leaves["delegation.oneshot_max_children"] = "3"
    if "cli" not in lists:
        leaves[f"{_LISTS}.cli"] = f"[hermes-cli, {', '.join(_TOOLS)}]"
    if "kanban" not in (others or []) or _ALL in record["wrote"]:  # who gave the board to every place keeps it there
        leaves[_ALL] = "[hermes-cli, kanban]"
        leaves |= {f"{_LISTS}.{name}": row for name, row in _NO_CHAT.items()}
    chats = {f"{_LISTS}.{key}": tools for key, tools in lists.items() if key not in refused and key not in _NO_CHAT}
    if others is not None:
        chats[_ALL] = others
    for path in gone:
        chats.pop(path, None)
        leaves.pop(path, None)

    def edit(body: str) -> ConfigChange:
        lines = body.splitlines()
        ours, judged = False, []  # a quoted key below another section, such as Discord's channel ids, is no concern of this edit
        for line in lines:
            ours = line.partition(":")[0] in (*_SECTIONS, _ALL) if adapter._ends_top_level_node(line) else ours
            judged.append(line if ours else re.sub(r"""(^\s+|[{,]\s*)(["'])[^"']*\2(?=\s*:)""", r"\1k", line))
        if any(adapter.section_edit_guard(judged, section) for section in _SECTIONS):
            raise CannotHandOver(_SHAPE)
        for path, tools in chats.items():
            at = _line(lines, path)
            if at is not None and "kanban" not in tools:
                wanted = _TOOLS if path != _ALL and all(tool.startswith("hermes-") for tool in tools) else _TOOLS[:1]
                _edit_list(lines, at, wanted, add=True)
                record["wrote"][path] = wanted
        for path, value in leaves.items():
            if _line(lines, path) is None:  # else it is the person's own
                parts = path.split(".")
                above = [".".join(parts[:depth]) for depth in range(1, len(parts))]
                record["made"] += [p for p in above if _line(lines, p) is None and p not in record["made"]]
                lines = adapter._insert_block_leaf(lines, tuple(parts), value) or []
                record["wrote"][path] = value
        new = adapter._joined(lines)
        return ConfigChange(new != body, "hand-over on", new)

    change = adapter._with_document_body(text, edit)
    now = {f"{_LISTS}.{key}": tools for key, tools in tool_lists(change.text).items()}
    now[_ALL] = _everywhere(change.text) or []
    if (_setting(change.text, "main_session") != "free" or not all("kanban" in now.get(path, []) for path in {f"{_LISTS}.cli", _ALL, *chats} - gone)
            or change.changed and turn_off(change.text, record).text.rstrip("\n") != text.rstrip("\n")):
        raise CannotHandOver(_SHAPE)
    return change


def turn_off(text: str, record: dict[str, Any]) -> ConfigChange:
    """The config without what `record` says OMH wrote; a value that reads differently by now is the person's."""
    wrote, made = record["wrote"], [*record["made"]]
    lines = text.splitlines()
    for at in (_line(lines, path) for path in wrote if path.startswith((_LISTS, _ALL))):  # a list the person wrapped goes back on one line
        while at is not None and (code := adapter._yaml_code(lines[at])).count("[") > code.count("]"):
            if code.rstrip() != lines[at].rstrip() or at + 1 == len(lines):
                raise CannotHandOver(_LEFT)
            lines[at] = f"{code.rstrip()} {lines.pop(at + 1).strip()}"
            text = adapter._joined(lines)

    def edit(body: str) -> ConfigChange:
        lines = body.splitlines()

        def drop(at: int, path: str) -> None:
            del lines[at]
            if "." not in path and at and not lines[at - 1].strip():
                del lines[at - 1]

        if _line(lines, _SWITCH) is not None and _SWITCH in wrote:
            made.extend(["plugins.entries.omh", "plugins.entries.omh.settings"])  # they go with the switch when it was all they held
        for path, value in wrote.items():
            at = _line(lines, path)
            if at is not None and _value(lines[at]) == value:
                drop(at, path)
            elif at is not None and path.startswith((_LISTS, _ALL)):
                _edit_list(lines, at, [tool for tool in _TOOLS if tool in value], add=False)
        for path in sorted(made, key=len, reverse=True):
            at = _line(lines, path)
            if at is not None and lines[at].rstrip().endswith(":") and not any(where.startswith(f"{path}.") for where, _ in _outline(lines, [])):
                drop(at, path)
        new = adapter._joined(lines)
        return ConfigChange(new != body, "hand-over off", new)

    change, named = adapter._with_document_body(text, edit), [*wrote, *made]
    was, now = _others(text), _others(change.text)
    if (_outline(text.splitlines(), named) != _outline(change.text.splitlines(), named) or any(was.get(key) != now[key] for key in now)
            or _SWITCH in wrote and _setting(change.text, "main_session") == "free"):
        raise CannotHandOver(_LEFT)
    return change


def _others(text: str) -> dict[str, list[str]]:
    """Every tool list without the tools OMH adds."""
    lists = adapter._section_lists(text, _LISTS)[0]
    if (everywhere := _everywhere(text)) is not None:
        lists[_ALL] = everywhere
    return {key: [tool for tool in tools if tool not in _TOOLS] for key, tools in lists.items()}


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


def _setting(text: str, key: str) -> str | None:
    """An OMH setting as the running plugin reads it, the older `config:` place included."""
    value = plugin_setting_text(text, key)
    return value if value is None else value.strip().lower()


def _value(line: str) -> str:
    return adapter._yaml_code(line).partition(":")[2].strip().strip("'\"")


def _edit_list(lines: list[str], at: int, tools: list[str], *, add: bool) -> None:
    """Add `tools` at the end of the list the key at line `at` holds, or take them out, on one line or one per line."""
    head, _, rest = lines[at].partition(":")
    value = adapter._yaml_code(rest).rstrip()
    comment = rest[len(value) :]
    if value:
        if add:
            inner = value[:-1].rstrip(" ,")
            value = f"{inner}{'' if inner.strip() == '[' else ', '}{', '.join(tools)}{value[len(inner) :].replace(',', '')}"
        for tool in () if add else tools:
            value = re.sub(rf",\s*(['\"]?){tool}\1(?=\s*[,\]])|(?<=\[)\s*(['\"]?){tool}\2(?:\s*,|(?=\s*\]))", "", value, count=1)
        lines[at] = f"{head}:{value}{comment}"
        return
    last = end = at
    while end + 1 < len(lines) and lines[end + 1].strip()[:1] in ("", "-", "#"):
        end += 1
        last = end if lines[end].strip().startswith("-") else last
    if add:
        pad = "  " if last == at else lines[last].partition("-")[0]
        lines[last + 1 : last + 1] = [f"{pad}- {tool}" for tool in tools]
    else:
        lines[at + 1 : last + 1] = [line for line in lines[at + 1 : last + 1] if _value(f":{line.strip()[1:]}") not in tools]
