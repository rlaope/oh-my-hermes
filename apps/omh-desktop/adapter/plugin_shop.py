"""Read the official catalog only when the connected user opens the Shop."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys

_UNAVAILABLE = {"source": "unavailable", "plugins": []}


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
        rows.append({k: getattr(entry, k, "") for k in ("name", "title", "description", "tier", "category", "repo")})
    return {"plugins": rows, "source": source}


def _public(data):
    if not isinstance(data, dict) or data.get("source") not in ("bundled", "live", "cache"):
        return _UNAVAILABLE
    if not isinstance(data.get("plugins"), list):
        return _UNAVAILABLE
    plugins = {}
    for row in data["plugins"][:10000]:
        if not isinstance(row, dict):
            continue

        def field(key, limit):
            value = row.get(key)
            return " ".join(value[:limit].split()) if isinstance(value, str) and "\x00" not in value else ""

        name = field("name", 65)
        if not re.fullmatch("[a-z0-9_][a-z0-9_-]{0,63}", name) or row.get("tier") not in (
            "official", "verified", "community"
        ):
            continue
        repo = field("repo", 320)
        plugins[name] = {
            "name": name, "title": field("title", 150) or name, "description": field("description", 500),
            "tier": row["tier"], "category": field("category", 40) or "general",
            "repo": repo if re.fullmatch(r"https://github\.com/[a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+", repo) else "",
        }
    return {"plugins": list(plugins.values()), "source": data["source"]} if plugins else _UNAVAILABLE


def plugin_shop(env):
    # Never execute search text, an arbitrary URI or an installation action.
    # Use the connected profile's existing interpreter, outside the project.
    try:
        python = Path(env["HERMES_PYTHON"])
        source = Path(env["HERMES_PYTHON_SRC_ROOT"])
        home = Path(env["HERMES_HOME"])
        if not all(path.is_absolute() for path in (python, source, home)):
            return _UNAVAILABLE
        allowed = ("HOME", "PATH", "SYSTEMROOT", "WINDIR", "TMPDIR", "TEMP", "TMP", "LANG", "LC_CTYPE",
                   "USERPROFILE", "LOCALAPPDATA", "APPDATA", "PROGRAMDATA",
                   "HERMES_HOME", "HERMES_PYTHON_SRC_ROOT", "HERMES_DISABLE_LAZY_INSTALLS",
                   "SSL_CERT_FILE", "SSL_CERT_DIR",
                   "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy")
        child_env = {key: env[key] for key in allowed if key in env}
        command = [str(python), "-I", "-B", str(Path(__file__).resolve())]
        for mode in ("live", "offline"):
            try:
                child = subprocess.run(
                    [*command, mode], env=child_env, cwd=source, stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60 if mode == "live" else 35, check=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                return _public(json.loads(child.stdout))
            except (ValueError, RecursionError, subprocess.SubprocessError):
                continue
    except (KeyError, OSError, ValueError):
        pass
    return _UNAVAILABLE


if __name__ == "__main__":
    from contextlib import redirect_stdout
    with redirect_stdout(sys.stderr):
        sys.path.insert(0, os.environ["HERMES_PYTHON_SRC_ROOT"])
        from hermes_cli import plugin_catalog
        result = _catalog(plugin_catalog, offline=sys.argv[1:] != ["live"])
    print(json.dumps(result))
