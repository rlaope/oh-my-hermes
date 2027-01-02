"""Read the official plugin catalog and keep its last good copy for a fast next visit."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

# A helper starts with -I, which leaves this folder out of the search path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import hermes_child  # noqa: E402
from shop_cache import load, save  # noqa: E402

_UNAVAILABLE = {"source": "unavailable", "plugins": []}
_CACHE = "plugins.json"
_NAME = re.compile("[a-z0-9_][a-z0-9_-]{0,63}")
_LISTS = {"provides_tools": 60, "provides_hooks": 40, "provides_middleware": 20, "requires_env": 20}


def _catalog(native, *, offline=False):
    # The shop displays metadata only. Hermes' installer also reconciles
    # each pin with thousands of local YAML files, unnecessary for browsing.
    entries = []
    source = "bundled"
    if not offline and hasattr(native, "fetch_live_catalog"):
        before = native.live_cache_signature()
        data = native.fetch_live_catalog()
        if isinstance(data, dict) and isinstance(data.get("entries"), list):
            for index, item in enumerate(data["entries"][:10000]):
                entry = native.entry_from_mapping(item, f"catalog#{index}")
                if entry:
                    entries.append(entry)
        if entries:
            source = "live" if before != native.live_cache_signature() else "cache"
    if not entries:
        entries = native.load_catalog()
    # Includes in-tree removals and those in the last downloaded catalog,
    # even when the network failed and its entries are now too old to use.
    removed = native.cached_removed_entries()

    rows = []
    for entry in entries:
        if native.match_removed(entry.name, removed) or native.match_removed(entry.repo, removed):
            continue
        row = {k: getattr(entry, k, "") for k in
               ("name", "title", "description", "tier", "category", "repo", "version", "image")}
        declared = getattr(entry, "capabilities", None)
        row["capabilities"] = {key: list(getattr(declared, key, None) or []) for key in _LISTS}
        row["known_issues"] = list(getattr(entry, "known_issues", None) or [])
        row["platforms"] = list(getattr(entry, "platforms", None) or [])
        rows.append(row)
    return {"plugins": rows, "source": source}


def _line(value, limit):
    return " ".join(value[:limit].split()) if isinstance(value, str) and "\x00" not in value else ""


def _about(value, limit=1000):
    """A disclosure can sit at the end of a long description, so a cut is always marked."""
    line = _line(value, limit)
    return line + "…" if line and len(value) > limit else line


def _lines(value, count, limit):
    return [line for item in (value if isinstance(value, list) else [])[:count] if (line := _line(item, limit))]


def _public(data):
    if not isinstance(data, dict) or data.get("source") not in ("bundled", "live", "cache"):
        return _UNAVAILABLE
    if not isinstance(data.get("plugins"), list):
        return _UNAVAILABLE
    plugins = {}
    for row in data["plugins"][:10000]:
        if not isinstance(row, dict):
            continue
        name = _line(row.get("name"), 65)
        if not _NAME.fullmatch(name) or row.get("tier") not in ("official", "verified", "community"):
            continue
        repo = _line(row.get("repo"), 320)
        declared = row.get("capabilities") if isinstance(row.get("capabilities"), dict) else {}
        plugin = {
            "name": name, "title": _line(row.get("title"), 150) or name,
            "description": _about(row.get("description")),
            "tier": row["tier"], "category": _line(row.get("category"), 40) or "general",
            "repo": repo if re.fullmatch(r"https://github\.com/[a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+", repo) else "",
        }
        # Most entries leave these out. Sending only what is there keeps a large catalog small.
        extra = {
            "version": _line(row.get("version"), 40), "image": _line(row.get("image"), 2000),
            "known_issues": _lines(row.get("known_issues"), 8, 300),
            "platforms": [p for p in _lines(row.get("platforms"), 8, 20) if p in ("macos", "linux", "windows")],
            "capabilities": {key: found for key, count in _LISTS.items()
                             if (found := _lines(declared.get(key), count, 80))},
        }
        plugins[name] = {**plugin, **{key: value for key, value in extra.items() if value}}
    return {"plugins": list(plugins.values()), "source": data["source"]} if plugins else _UNAVAILABLE


def _run(env, python, mode):
    child = subprocess.run(
        hermes_child.command(python, "plugin_shop.py", mode), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        timeout=60 if mode == "live" else 35, check=True, **hermes_child.options(env),
    )
    return _public(json.loads(child.stdout))


def _read(env, mode):
    for python in hermes_child.interpreters(env):
        try:
            return _run(env, python, mode)
        except subprocess.CalledProcessError as exc:
            # Only an interpreter without Hermes' dependencies is worth replacing.
            if exc.returncode != hermes_child.NO_DEPENDENCIES:
                break
        except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
            break
    return _UNAVAILABLE


def plugin_shop(env, *, cached=False):
    """The public catalog. `cached` answers from the last good copy without starting anything."""
    try:
        kept = _public(load(env, _CACHE))
        if cached:
            return kept
        # Never execute search text, an arbitrary URI or an installation action.
        # Use the connected profile's existing interpreter, outside the project.
        fresh = _read(env, "live")
        if fresh["source"] in ("live", "cache"):
            save(env, _CACHE, fresh)
            return fresh
        if kept["plugins"]:
            return kept
        return fresh if fresh["plugins"] else _read(env, "offline")
    except (KeyError, OSError, ValueError):
        return _UNAVAILABLE


def for_screen(data, known="", rows="plugins", picture="image"):
    """Replace picture addresses with a flag, and skip a catalog the screen already has."""
    revision = hashlib.sha256(json.dumps(data[rows], sort_keys=True).encode()).hexdigest()[:16]
    if data[rows] and revision == known:
        return {"source": data["source"], "revision": revision, "unchanged": True, rows: []}
    shown = [{**{key: value for key, value in row.items() if key != picture}, "image": True} if row.get(picture) else row
             for row in data[rows]]
    return {"source": data["source"], "revision": revision, rows: shown}


if __name__ == "__main__":
    from contextlib import redirect_stdout
    with redirect_stdout(sys.stderr):
        hermes_child.enter()
        from hermes_cli import plugin_catalog
        result = _catalog(plugin_catalog, offline=sys.argv[1:] != ["live"])
    print(json.dumps(result))
