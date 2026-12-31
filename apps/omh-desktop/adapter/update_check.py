"""Bounded public version checks, executed in Desktop's separate maintenance process."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from importlib import metadata
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

# Rust embeds this same helper after this module in the isolated -c check.
if __name__ != "__main__":
    from desktop_runtime import packaged_python

LIMIT = 65536
TIMEOUT = 3.0
CACHE_SECONDS = 6 * 3600
RETRY_SECONDS = 600
SCHEMA = "omh_desktop_update_check/v1"
DESKTOP_URL = "https://github.com/rlaope/oh-my-hermes/releases/download/omh-desktop-latest/desktop-latest.json"
OMH_MAIN_URL = "https://github.com/rlaope/oh-my-hermes/releases/download/main-latest/main-latest.json"
OMH_STABLE_URL = "https://registry.npmjs.org/oh-my-hermes/latest"
HERMES_URL = "https://api.github.com/repos/NousResearch/hermes-agent/releases/latest"
_VERSION = re.compile(r"[0-9]{1,9}(?:\.[0-9]{1,9}){1,5}")
_HOSTS = frozenset({"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"})
_CHANNEL_SCRIPT = '''from contextlib import redirect_stdout
import json,os,sys
from pathlib import Path
with redirect_stdout(sys.stderr):
    source=Path(os.environ["HERMES_PYTHON_SRC_ROOT"])
    sys.path.insert(0,str(source))
    # Packaged launchers use a bare interpreter. Read the selected dependencies
    # without activating, repairing or switching the installation during a check.
    if (source / "pm/environments.py").is_file():
        from pm import environments as pm
        if hasattr(pm, "committed_venv"):
            selected = pm.committed_venv(source)
            if selected and pm.venv_python_version(selected) in (None, sys.version_info[:2]):
                sys.path.insert(1, str(pm.site_packages(selected)))
    from hermes_cli.update_channel import read_channel_config,resolve_update_channel
    from hermes_cli.source_releases import source_repository,OFFICIAL_REPOSITORY
    payload={"channel":resolve_update_channel(read_channel_config(),source),
    "official":source_repository(git_cmd=["git"],cwd=source).casefold()==OFFICIAL_REPOSITORY.casefold()}
print(json.dumps(payload))
'''


def _newer(latest, current):
    if not all(isinstance(v, str) and _VERSION.fullmatch(v) for v in (latest, current)):
        return False
    left, right = ([int(p) for p in v.split(".")] for v in (latest, current))
    width = max(len(left), len(right))
    return left + [0] * (width - len(left)) > right + [0] * (width - len(right))


def _read(path):
    try:
        with path.open("rb") as stream:
            body = stream.read(LIMIT + 1)
        result = json.loads(body) if len(body) <= LIMIT else None
        return result if isinstance(result, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def _disabled(home):
    if any(os.environ.get(key) == "0" for key in ("OMH_DESKTOP_UPDATE_CHECK", "OMH_TUI_UPDATE_CHECK", "OMH_UPDATE_CHECK")):
        return True
    if _read(home / "tui/theme.json").get("update_check") == "off":
        return True
    setting = _read(home / "setup-profile.json").get("update_check")
    return isinstance(setting, dict) and setting.get("mode") == "off"


class _Redirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        origin, dest = urlsplit(req.full_url), urlsplit(newurl)
        hosts = _HOSTS if origin.hostname in _HOSTS else {origin.hostname}
        if (dest.scheme != "https" or dest.hostname not in hosts or dest.username
                or dest.password or dest.port not in (None, 443)):
            raise ValueError("Unexpected release redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch(url):
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "oh-my-hermes-desktop"})
    with build_opener(_Redirects(), HTTPSHandler()).open(request, timeout=TIMEOUT) as response:
        body = response.read(LIMIT + 1)
    if len(body) > LIMIT:
        raise ValueError("Release metadata exceeds the size limit")
    data = json.loads(body)
    if not isinstance(data, dict):
        raise ValueError("Invalid release metadata")
    return data


def _hermes_install(home):
    root = home.parent.parent if home.parent.name == "profiles" else home
    source = Path(os.environ.get("HERMES_PYTHON_SRC_ROOT", str(root / "hermes-agent")))
    if not source.is_absolute() or not (source / "hermes_cli").is_dir():
        raise ValueError("Hermes installation unavailable")
    options = []
    if os.environ.get("HERMES_PYTHON"):
        options.append(Path(os.environ["HERMES_PYTHON"]))
    packaged = packaged_python(source)
    if packaged:
        options.append(packaged)
    for directory in (".venv", "venv", ".hermes"):
        options.append(source / directory / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
    for python in options:
        if python.is_absolute() and python.is_file() and os.access(python, os.X_OK):
            return source, python
    raise ValueError("Hermes interpreter unavailable")


def _hermes_channel(home):
    source, python = _hermes_install(home)
    allowed = ("HOME", "PATH", "SYSTEMROOT", "WINDIR", "TMPDIR", "LANG", "USERPROFILE",
               "LOCALAPPDATA", "APPDATA", "PROGRAMDATA", "COMSPEC", "PATHEXT", "TEMP", "TMP")
    child_env = {key: os.environ[key] for key in allowed if key in os.environ}
    child_env.update(HERMES_HOME=str(home), HERMES_PYTHON_SRC_ROOT=str(source), HERMES_DISABLE_LAZY_INSTALLS="1")
    child = subprocess.run(
        [str(python), "-I", "-B", "-X", "utf8", "-c", _CHANNEL_SCRIPT],
        cwd=source, env=child_env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5, check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if len(child.stdout) > 1024:
        raise ValueError("Invalid Hermes channel")
    if json.loads(child.stdout) != {"channel": "stable", "official": True}:
        raise ValueError("This Hermes channel needs its own updater")
    return "stable"


def _omh_url():
    # The installed command interpreter owns its channel, independently of a profile.
    prefix = Path(sys.prefix)
    for root in prefix.parents[:4]:
        state = _read(root / "self-update.json")
        if state:
            channel = state.get("update_channel")
            if channel in ("preview", "main"):
                return OMH_MAIN_URL
            if channel in ("stable", "release"):
                return OMH_STABLE_URL
            if channel is not None:
                raise ValueError("Unknown OMH channel")
    try:
        direct = json.loads(metadata.distribution("oh-my-hermes").read_text("direct_url.json") or "{}")
    except (metadata.PackageNotFoundError, ValueError):
        direct = {}
    if not isinstance(direct, dict):
        raise ValueError("Invalid OMH package metadata")
    url = direct.get("url", "")
    repo = "https://github.com/rlaope/oh-my-hermes"
    if not direct:
        return OMH_STABLE_URL
    if not isinstance(url, str):
        raise ValueError("Invalid OMH package URL")
    vcs = direct.get("vcs_info")
    if isinstance(vcs, dict) and vcs.get("vcs") == "git" and url.removesuffix(".git") == repo:
        revision = vcs.get("requested_revision", "")
        return OMH_STABLE_URL if isinstance(revision, str) and re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", revision) else OMH_MAIN_URL
    if (url.startswith(repo + "/releases/download/main-latest/")
            or url == repo + "/archive/refs/heads/main.zip"
            or re.fullmatch(re.escape(repo) + r"/archive/[0-9a-f]{40}\.zip", url)):
        return OMH_MAIN_URL
    if (re.fullmatch(re.escape(repo) + r"/releases/download/v[0-9.]+/oh_my_hermes-[0-9.]+-py3-none-any\.whl", url)
            or re.fullmatch(re.escape(repo) + r"/archive/refs/tags/v[0-9.]+\.zip", url)
            or url.startswith("https://files.pythonhosted.org/")):
        return OMH_STABLE_URL
    raise ValueError("This OMH installation has no release channel")


def _latest(tool, hermes_home):
    if tool == "hermes":
        _hermes_channel(hermes_home)
        data = _fetch(HERMES_URL)
        if data.get("draft") is not False or data.get("prerelease") is not False:
            raise ValueError("Hermes release is not stable")
        value = data.get("tag_name", "")
        value = value[1:] if isinstance(value, str) and value.startswith("v") else ""
    else:
        data = _fetch(_omh_url() if tool == "omh" else DESKTOP_URL)
        if tool == "desktop" and data.get("schema_version") != "omh_desktop_release/v1":
            raise ValueError("Invalid Desktop release manifest")
        value = data.get("version")
    if not isinstance(value, str) or not _VERSION.fullmatch(value):
        raise ValueError("No release version")
    return value


def _cache_key(home, versions):
    root = home.parent.parent if home.parent.name == "profiles" else home
    state = [str(home), versions, os.environ.get("HERMES_PYTHON_SRC_ROOT", ""), sys.prefix]
    for path in (root / "config.yaml", root / "hermes-agent/install-stamp.json"):
        try:
            state.append(path.stat().st_mtime_ns)
        except OSError:
            state.append(None)
    return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()


def _save(path, data):
    if path.parent.is_symlink() or path.is_symlink() or path.parent.parent.is_symlink():
        return
    temporary = None
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(data, stream)
        os.replace(temporary, path)
    except OSError:
        pass
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def check_updates(hermes_home: Path, omh_home: Path, versions: dict, *, refresh: bool = False) -> dict:
    """Return newer versions and unavailable checks. Refresh preserves explicit opt-outs.

    Unknown/non-stable installed versions are unavailable. Failures are cached
    for ten minutes. Successful reads last six hours. No provider is contacted.
    """
    result = {"hermes": "", "omh": "", "desktop": "", "unavailable": []}
    if _disabled(Path(omh_home)):
        return {**result, "disabled": True}
    known = {tool: versions.get(tool, "") for tool in ("hermes", "omh", "desktop")}
    key = _cache_key(Path(hermes_home), known)
    cache = Path(omh_home) / "desktop" / ("updates-" + key + ".json")
    saved = _read(cache)
    age = time.time() - saved.get("checked_at", 0) if type(saved.get("checked_at")) in (int, float) else -1
    ttl = RETRY_SECONDS if saved.get("unavailable") else CACHE_SECONDS
    use = not refresh and saved.get("schema_version") == SCHEMA and math.isfinite(age) and 0 <= age < ttl
    if use:
        latest, unavailable = saved.get("latest", {}), saved.get("unavailable", [])
        if not isinstance(latest, dict) or not isinstance(unavailable, list):
            use = False
    if not use:
        latest, unavailable = {}, []
        with ThreadPoolExecutor(max_workers=3, thread_name_prefix="desktop-updates") as pool:
            jobs = {tool: pool.submit(_latest, tool, Path(hermes_home)) for tool, version in known.items()
                    if isinstance(version, str) and _VERSION.fullmatch(version)}
            for tool in known:
                try:
                    latest[tool] = jobs[tool].result()
                except (KeyError, OSError, ValueError, RecursionError, subprocess.SubprocessError):
                    unavailable.append(tool)
        _save(cache, {"schema_version": SCHEMA, "checked_at": time.time(), "latest": latest, "unavailable": unavailable})
    for tool, current in known.items():
        if tool in unavailable:
            result["unavailable"].append(tool)
        elif _newer(latest.get(tool), current):
            result[tool] = latest[tool]
    return result
