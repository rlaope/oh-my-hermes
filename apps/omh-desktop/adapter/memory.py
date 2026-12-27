"""Profile-owned Hermes memory preferences and read-only OMH memory projections."""

from __future__ import annotations

from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

_SWITCHES = ("memory_enabled", "user_profile_enabled", "write_approval")
_RECALL = ("auto", "on_demand", "off")
_MAX_RECORDS = 80
_MAX_FILE = 1024 * 1024
_DOCUMENTS = ("MEMORY.md", "USER.md")


def _setting(key, value):
    if key in _SWITCHES and isinstance(value, bool):
        return "memory." + key
    if key == "recall_mode" and value in _RECALL:
        return "plugins.entries.omh.settings.recall_mode"
    raise ValueError("Choose a supported memory preference.")


def _safe_file(path):
    status = path.lstat()
    return stat.S_ISREG(status.st_mode) and status.st_size <= _MAX_FILE


def _profile_settings(change):
    """Only run under the Hermes interpreter, never in the OMH adapter process."""
    home = Path(os.environ["HERMES_HOME"])
    if home.is_symlink() or not _safe_file(home / "config.yaml"):
        raise ValueError("Local profile unavailable.")
    sys.path.insert(0, os.environ["HERMES_PYTHON_SRC_ROOT"])
    from hermes_cli.config_backend_selection import selected_backend_name

    if selected_backend_name() != "file":
        raise ValueError("A local configuration is required.")
    from agent.memory_provider import is_core_memory_provider
    from hermes_cli.config import is_managed
    from hermes_cli.config_defaults import DEFAULT_CONFIG
    from hermes_cli.config_store import ConfigStore

    store = ConfigStore.for_home(home)
    revision = store.cas_version()

    def token(version):
        return hashlib.sha256(repr((str(home), version)).encode()).hexdigest()

    def read():
        return store.read("merged", on_error="raise", readonly=True, backup=False)

    config = read()
    supported = {k for k in _SWITCHES if k in DEFAULT_CONFIG["memory"]}
    plugin = (home / "plugins" / "omh" / "plugin.yaml").is_file()
    managed = is_managed()
    if change:
        key, value = change["key"], change["value"]
        path = _setting(key, value)
        if managed or change["revision"] != token(revision) or key not in supported and not (
            key == "recall_mode" and plugin
        ):
            raise ValueError("Memory preferences changed or are managed.")
        store.patch_keys(set_keys={path: value}, expected_version=revision)
        revision = store.cas_version()
        config = read()

    memory = config.get("memory") or {}
    settings = {k: memory[k] for k in supported if isinstance(memory.get(k), bool)}
    if plugin:
        omh = ((config.get("plugins") or {}).get("entries") or {}).get("omh") or {}
        mode = (omh.get("settings") or {}).get("recall_mode", "auto")
        if mode in _RECALL or mode is False:
            settings["recall_mode"] = "off" if mode is False else mode
    if change and settings.get(key) != value:
        raise ValueError("The effective memory preference did not change.")
    limits = [memory.get(k) for k in ("memory_char_limit", "user_char_limit")]
    return {
        "values": settings, "revision": token(revision), "managed": managed,
        "limits": [v if type(v) is int and 0 < v < 10**8 else None for v in limits],
        "external": not is_core_memory_provider(memory.get("provider")),
    }


def _config(env, change):
    # Never import a project's modules or send arbitrary keys, config contents,
    # external provider data, stdout or process diagnostics to the webview.
    try:
        python = Path(env["HERMES_PYTHON"])
        source = Path(env["HERMES_PYTHON_SRC_ROOT"])
        if not (python.is_absolute() and source.is_absolute()):
            raise ValueError()
        child = subprocess.run(
            [str(python), "-I", "-B", str(Path(__file__).resolve())],
            input=json.dumps(change), text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=env, cwd=str(source), timeout=12, check=True,
        )
        settings = json.loads(child.stdout)
        if not isinstance(settings, dict) or not isinstance(settings.get("values"), dict):
            raise ValueError()
        return settings
    except (OSError, KeyError, ValueError, subprocess.SubprocessError):
        if change:
            raise ValueError("Hermes could not confirm this preference. Refresh and check the profile.") from None
        return None


def _read_document(home, name):
    """Resolve two fixed profile files only, pinning each directory where supported."""
    if name not in _DOCUMENTS or not home.is_absolute() or home.parent.is_symlink():
        raise ValueError("Invalid memory file.")
    directory = home / "memories"
    path = directory / name
    with ExitStack() as stack:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        if os.open in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY"):
            base = os.open(home, flags | os.O_DIRECTORY)
            stack.callback(os.close, base)
            folder = os.open("memories", flags | os.O_DIRECTORY, dir_fd=base)
            stack.callback(os.close, folder)
            before = os.stat(name, dir_fd=folder, follow_symlinks=False)
        else:
            for item in (home, directory, path):
                meta = item.lstat()
                if stat.S_ISLNK(meta.st_mode) or getattr(meta, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    raise ValueError("Linked memory file.")
            before = path.lstat()
            folder = None
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > _MAX_FILE:
            raise ValueError("Unsupported memory file.")
        fd = os.open(name if folder is not None else path, flags, dir_fd=folder)
        with os.fdopen(fd, "rb") as stream:
            if not os.path.samestat(before, os.fstat(fd)):
                raise ValueError("Memory file changed.")
            data = stream.read(_MAX_FILE + 1)
        if len(data) > _MAX_FILE or b"\x00" in data:
            raise ValueError("Unsupported memory contents.")
        return data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")


def _document(home, name):
    from omh.plugin_bundle.omh.hermes_memory import parse_memory_entries, memory_char_count

    try:
        text = _read_document(home, name)
    except FileNotFoundError:
        return {"state": "missing", "usage": {"entries": 0, "chars": 0}}
    except (OSError, ValueError):
        return {"state": "unavailable", "usage": None}
    entries = parse_memory_entries(text)
    return {"state": "ready" if entries else "empty", "text": text,
            "usage": {"entries": len(entries), "chars": memory_char_count(entries)}}


def _check_store(home):
    """Bound the input to OMH's own flat store reader and reject linked metadata."""
    memory = home / "memory"
    if not home.is_absolute() or home.is_symlink() or memory.is_symlink():
        raise ValueError("Unsupported memory store.")
    count, size = 0, 0
    for name in ("reviews", "candidates", "records", "operations"):
        directory = memory / name
        if directory.is_symlink():
            raise ValueError("Linked memory directory.")
        if not directory.exists():
            continue
        with os.scandir(directory) as entries:
            for entry in entries:
                count += 1
                if count > 12000:
                    raise ValueError("Too many files.")
                if not entry.name.endswith(".json"):
                    continue
                meta = entry.stat(follow_symlinks=False)
                size += meta.st_size
                if not stat.S_ISREG(meta.st_mode) or meta.st_size > _MAX_FILE or size > 48 * _MAX_FILE:
                    raise ValueError("Memory store exceeds the preview limits.")


def _records(home, scope):
    from omh.plugin_bundle.omh import memory_store_io as store
    from omh.plugin_bundle.omh.memory_governance import evaluate_memory_replay
    from omh.plugin_bundle.omh.memory_graph import is_graph_eligible_record

    _check_store(home)
    held = sum(
        1 for item in store.read_project_memory_candidates(home)
        if item.get("scope") == scope and not item.get("identity")
        and item.get("status") in ("pending_review", "blocked_review_required")
    )
    records = [r for r in store.read_project_memory_records(home) if r.get("scope") == scope]
    reviews = store.project_memory_review_resolver(home)
    states = store.recall_operation_states(home, records)
    selected = []
    for record in records:
        op = record.get("operation_id")
        if op and (not isinstance(op, str) or states.get(op) != "completed"):
            continue
        if not is_graph_eligible_record(record) or not record["admission"].get("review_id"):
            continue
        record_id = record.get("record_id")
        if not isinstance(record_id, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", record_id):
            continue
        if evaluate_memory_replay(record, requested_scope=scope, review_resolver=reviews).get("eligible"):
            selected.append(record)
    return selected, held


def _graph(env, project, requested):
    from omh.plugin_bundle.omh.memory_graph import build_in_memory_graph_snapshot
    from omh.plugin_bundle.omh.project_identity import project_identity_root, resolve_project_identity

    cwd = project.get("cwd")
    folder = project.get("project") == "folder" and isinstance(cwd, str) and Path(cwd).is_absolute()
    profile = Path(env["OMH_HOME"])
    homes = [profile]
    scope = {"kind": "user-global", "ref": "default"}
    result = {"project": Path(cwd).name if folder else "", "scope": "profile", "records": [], "edges": [], "pending": 0}
    if requested == "project" or requested is None and folder:
        result["scope"] = "project"
        root = project_identity_root(Path(cwd).resolve(strict=True)) if folder else None
        if not root or (root / ".omh").is_symlink():
            return {**result, "issue": "Choose a local repository to see project memory."}
        result["project"] = root.name
        explicit = root / ".omh" / "project-identity.json"
        git = root / ".git"
        if explicit.exists() and not _safe_file(explicit) or git.is_symlink():
            return {**result, "issue": "The project identity is not a regular local file."}
        identity = resolve_project_identity(root).identity
        if not identity:
            return {**result, "issue": "OMH could not identify this project. Check its Git remote or project identity."}
        scope = {"kind": "project", "ref": identity}
        homes.insert(0, root / ".omh")

    unique = {}
    for home in dict.fromkeys(homes):
        records, pending = _records(home, scope)
        result["pending"] += pending
        for record in records:
            unique.setdefault(record["record_id"], record)
    result["total"] = len(unique)
    recent = sorted(unique.values(), key=lambda r: str(r.get("approved_at", "")), reverse=True)[:_MAX_RECORDS]
    for r in recent:
        result["records"].append({
            "id": r["record_id"], "summary": str(r.get("summary", ""))[:500],
            "kind": str(r.get("record_type", ""))[:24], "date": str(r.get("approved_at", ""))[:10],
            "automatic": r["admission"]["state"] == "approved_auto_safe",
        })
    if recent:
        edges = build_in_memory_graph_snapshot(recent)["active_edges"]
        result["edges"] = [
            {"from": e["src_name"], "to": e["dst_name"], "relation": e["relation"], "record": e["record_id"]}
            for e in edges[:240]
        ]
        result["limited"] = len(edges) > 240 or len(unique) > len(recent)
    return result


def memory_request(env, method, params, info):
    """The connection supplies the homes and validates live session handles."""
    if method == "memory.file":
        if set(params) != {"name"} or params["name"] not in _DOCUMENTS:
            raise ValueError("Choose MEMORY.md or USER.md in this profile.")
        return _document(Path(env["HERMES_HOME"]), params["name"])
    change = {}
    if method == "memory.set":
        key, value = params.get("key"), params.get("value")
        _setting(key, value)
        revision = params.get("revision")
        if not isinstance(revision, str) or not re.fullmatch("[a-f0-9]{64}", revision):
            raise ValueError("Refresh memory settings before making a change.")
        change = {"key": key, "value": value, "revision": revision}
    elif method != "memory.get" or params.get("scope") not in (None, "project", "profile"):
        raise ValueError("Unknown memory action or scope.")
    settings = _config(env, change)
    result = {"settings": settings}
    if change:
        return result
    try:
        result["usage"] = [_document(Path(env["HERMES_HOME"]), name)["usage"] for name in _DOCUMENTS]
        project = info if params.get("session_id") else params
        result["graph"] = _graph(env, project, params.get("scope"))
    except (OSError, KeyError, TypeError, ValueError, ImportError, RecursionError):
        result["graph"] = {"issue": "Memory preview unavailable. Check the local store and your OMH version."}
    return result


if __name__ == "__main__":
    # Run as a fixed helper in the installed Hermes venv, not a general config RPC.
    print(json.dumps(_profile_settings(json.load(sys.stdin))))
