"""Hermes write approvals in the profile's own interpreter, never a shell command."""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import subprocess
import sys

if __name__ == "__main__":
    # -I intentionally removes cwd and the script directory.
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from memory_history import FILES, binding, digest, directory, locked, preserve, read_at


def _current(home, name):
    try:
        with directory(home, "memories") as folder:
            return read_at(folder, name)
    except FileNotFoundError:
        return None


def _record(folder, key):
    if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{8}", key):
        raise ValueError()
    data = read_at(folder, key + ".json", limit=64 * 1024)
    if not data:
        raise ValueError()
    record = json.loads(data)
    if record["id"] != key or record["subsystem"] != "memory":
        raise ValueError()
    payload = record["payload"]
    name = {"memory": FILES[0], "user": FILES[1]}[payload["target"]]
    return name, record, digest(data)


def _card(home, folder, key):
    name, record, version = _record(folder, key)
    payload = record["payload"]
    operations = payload["operations"] if payload["action"] == "batch" else [payload]
    if not isinstance(operations, list) or len(operations) > 100:
        raise ValueError()
    edits = []
    allowed = True
    for op in operations:
        if not isinstance(op, dict):
            raise ValueError()
        action = op["action"]
        old = op.get("matched_entry") or ""
        content = op.get("content") or ""
        if (action not in ("add", "patch", "replace", "remove")
                or not all(isinstance(x, str) for x in (content, old, op.get("old_text") or ""))):
            raise ValueError()
        if (action != "add" and not old) or op.get("target") not in (None, payload["target"]):
            allowed = False
        edits.append({"action": action, "entry": old, "match": op.get("old_text") or "", "content": content})
    return {
        "id": key, "name": name, "edits": edits, "canApprove": allowed and bool(edits),
        "background": record.get("origin") == "background_review",
        "revision": binding(home, name, _current(home, name), version),
    }


def pending(home):
    """Only load proposal bodies on entering the review view. Never return the raw record."""
    cards, skipped, size = [], 0, 0
    try:
        with directory(home, "pending", "memory") as folder:
            for item in sorted(os.listdir(folder)):
                if not item.endswith(".json"):
                    continue
                if len(cards) >= 40 or size >= 512 * 1024:
                    skipped += 1
                    continue
                try:
                    card = _card(home, folder, item[:-5])
                except (TypeError, KeyError, OSError, ValueError, RecursionError):
                    skipped += 1
                    continue
                cards.append(card)
                size += len(json.dumps(card))
    except FileNotFoundError:
        pass
    return {"cards": cards, "skipped": skipped}


def _hermes(request):
    """Keep native target flags, limits, content checks and pinned-entry semantics."""
    sys.path.insert(0, os.environ["HERMES_PYTHON_SRC_ROOT"])
    from approval import write_approval
    from hermes_cli.config import is_managed
    from hermes_cli.config_backend_selection import selected_backend_name
    from hermes_cli.config_store import ConfigStore
    from tools.context import host_feature_enabled
    from tools.memory_tool import (
        MemoryStore, _scan_memory_content, apply_memory_pending, get_builtin_memory_config,
        get_builtin_memory_store_flags, get_memory_dir,
    )

    home = Path(os.environ["HERMES_HOME"])
    if get_memory_dir() != home / "memories" or is_managed() or not host_feature_enabled("builtin_memory"):
        raise ValueError()
    with directory(home) as root:
        if read_at(root, "config.yaml") is None:
            raise ValueError()
    if selected_backend_name() != "file" or request["action"] not in ("validate", "approve", "reject"):
        raise ValueError()
    config = ConfigStore.for_home(home).read("merged", on_error="raise", readonly=True, backup=False)
    settings = get_builtin_memory_config(config)
    flags = get_builtin_memory_store_flags(config)
    limits = (int(settings.get("memory_char_limit", 2200)), int(settings.get("user_char_limit", 1375)))
    if request["action"] == "validate":
        pos = FILES.index(request["name"])
        raw = request["text"]
        if (not flags[pos] or len(raw.rstrip("\n")) > limits[pos]
                or any(_scan_memory_content(entry) for entry in raw.split("\n§\n"))):
            raise ValueError()
        return {"valid": True}
    key = request["id"]
    with directory(home, "pending", "memory") as queue:
        name, record, version = _record(queue, key)
        if request["action"] == "approve" and not _card(home, queue, key)["canApprove"]:
            raise ValueError()

        def check_pending():
            with directory(home, "pending", "memory") as current:
                if not os.path.samestat(os.fstat(current), os.fstat(queue)):
                    raise ValueError()
            if _record(queue, key)[2] != version or write_approval.get_pending(write_approval.MEMORY, key) != record:
                raise ValueError()

        with locked(home, name) as folder:
            data = read_at(folder, name)
            if binding(home, name, data, version) != request["revision"]:
                raise ValueError()
            check_pending()
            if request["action"] == "approve":
                # MemoryStore._mutate takes this lock itself. Supply our already-held
                # lock to cover snapshot, Hermes' re-read + write and queue removal.
                def check_target(path):
                    with directory(home, "memories") as current:
                        if not os.path.samestat(os.fstat(current), os.fstat(folder)):
                            raise ValueError()
                    if path != home / "memories" / name or read_at(folder, name) != data:
                        raise ValueError()

                class ReviewedStore(MemoryStore):
                    @staticmethod
                    @contextmanager
                    def _file_lock(path):
                        check_target(path)
                        yield

                    @staticmethod
                    def _write_file(path, entries):
                        check_pending()
                        check_target(path)
                        MemoryStore._write_file(path, entries)

                store = ReviewedStore(*limits, memory_enabled=flags[0], user_profile_enabled=flags[1])
                preserve(home, name, data)
                result = apply_memory_pending(record["payload"], store)
                if not result.get("success"):
                    raise ValueError()
                preserve(home, name, read_at(folder, name))
            check_pending()
            if not write_approval.discard_pending(write_approval.MEMORY, key):
                raise ValueError()
    return {"decision": request["action"]}


_CHILD_ENV_KEYS = (
    "HOME", "PATH", "SYSTEMROOT", "WINDIR", "TMPDIR", "TEMP", "TMP", "LANG", "LC_CTYPE",
    "USERPROFILE", "LOCALAPPDATA", "APPDATA", "PROGRAMDATA", "XDG_DATA_HOME", "XDG_CONFIG_HOME",
    "HERMES_HOME", "HERMES_PYTHON_SRC_ROOT", "OMH_HOME", "HERMES_DISABLE_LAZY_INSTALLS",
    "PYTHONDONTWRITEBYTECODE", "PYTHONUTF8", "PYTHONIOENCODING",
)


def run_hermes(env, request):
    try:
        python, source = Path(env["HERMES_PYTHON"]), Path(env["HERMES_PYTHON_SRC_ROOT"])
        if not python.is_absolute() or not source.is_absolute():
            raise ValueError()
        child_env = {key: env[key] for key in _CHILD_ENV_KEYS if key in env}
        child = subprocess.run(
            [str(python), "-I", "-B", str(Path(__file__).resolve())],
            input=json.dumps(request), text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=child_env, cwd=source, timeout=15, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        result = json.loads(child.stdout)
        expected = {"valid": True} if request["action"] == "validate" else {"decision": request["action"]}
        if result != expected:
            raise ValueError()
        return expected
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError):
        if request["action"] == "validate":
            raise ValueError("Hermes could not validate this version. Check memory limits and profile settings.") from None
        raise ValueError("Hermes could not confirm this decision. Refresh the queue and check the current file.") from None


if __name__ == "__main__":
    from contextlib import redirect_stdout
    payload = json.load(sys.stdin)
    with redirect_stdout(sys.stderr):
        result = _hermes(payload)
    print(json.dumps(result))
