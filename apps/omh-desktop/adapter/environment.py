"""Read-only Hermes discovery and per-conversation project choices."""

from __future__ import annotations

from contextlib import suppress
from importlib import metadata
import hashlib
import os
import json
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import time

from attachments import IMAGES
from chat_media import local_image
from desktop_runtime import packaged_python as _packaged_python
from omh.system.hermes_install import installed_hermes_commit, installed_hermes_version, read_bounded_text
from omh.system.paths import resolve_paths
from omh.tui.bot_board import board_homes
from omh.tui.gateway import gateway_spawn
from omh.tui.gateway_contract import plain_word

_REPARSE_POINT = 0x0400
_SECRET_FILES = frozenset({
    "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa",
    "credentials.json", "secrets.json", "secrets.yaml", "secrets.yml", "secrets.toml",
})
_PRIVATE_KEY_HEADER = re.compile(rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")


def _is_link_stat(st) -> bool:
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(getattr(st, "st_file_attributes", 0) & _REPARSE_POINT)


def _is_link(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return _is_link_stat(st)


def _entry_is_link(entry: os.DirEntry, path: Path) -> bool:
    if entry.is_symlink():
        return True
    if os.name != "posix":
        return _is_link(path)
    return False


def workspace(value: object) -> Path:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("Choose a project directory.")
    path = Path(value)
    if not path.is_absolute() or not path.is_dir():
        raise ValueError("The project directory is no longer available.")
    return path.resolve()


def _base(env, key, fallback):
    value = Path(env.get(key) or "")
    return value if value.is_absolute() else fallback


def _default_root(env):
    home = Path(env["HOME"])
    if sys.platform == "win32":
        return _base(env, "LOCALAPPDATA", home / "AppData/Local") / "hermes"
    return home / ".hermes"


def _workspaces(env) -> Path:
    home = Path(env["HOME"])
    if sys.platform == "win32":
        folder = _base(env, "LOCALAPPDATA", home / "AppData/Local")
    elif sys.platform == "darwin":
        folder = home / "Library/Application Support"
    else:
        folder = _base(env, "XDG_DATA_HOME", home / ".local/share")
    return folder / "dev.ohmyhermes.desktop/Workspaces"


def project_kind(env, cwd) -> str:
    if not isinstance(cwd, str) or not cwd or len(cwd) > 4096 or "\x00" in cwd:
        return ""
    path = Path(cwd)
    if not path.is_absolute() or ".." in path.parts:
        return ""
    # Classify a resumed workspace without persisting another copy of the session list.
    root = _workspaces(env)
    if path.is_relative_to(root):
        parts = path.relative_to(root).parts
        if parts and parts[0].startswith("chat-"):
            return "none"
    return "folder"


def project_fields(env, cwd):
    """Display metadata only. Never stat a historic or remote workspace."""
    kind = project_kind(env, cwd)
    return {"project": kind, "cwd": cwd if kind else ""}


def project_directory(env, params, *, create=False) -> Path:
    if params.get("project") == "folder":
        return workspace(params.get("cwd"))
    if create and params.get("project") == "none" and params.get("cwd") in (None, ""):
        # Hermes needs a real, durable cwd even when the user has no project.
        # Only create one at session admission, never on discovery or file queries.
        root = _workspaces(env)
        try:
            if not root.is_absolute() or _is_link(root) or _is_link(root.parent):
                raise ValueError("The workspace storage directory must be an absolute, unlinked path.")
            root.mkdir(parents=True, mode=0o700, exist_ok=True)
            return Path(tempfile.mkdtemp(prefix="chat-", dir=root)).resolve()
        except OSError as exc:
            raise ValueError("Could not create a private conversation directory.") from exc
    raise ValueError("Choose a project folder or select No project first.")


def _install(env, root):
    # Do not run shell wrappers, guess an interpreter from a project or import
    # Hermes in this process. Preserve virtualenv symlinks when passing argv.
    candidates = []
    override = env.get("HERMES_PYTHON_SRC_ROOT")
    if override:
        candidates.append(Path(override).expanduser())
    candidates.extend((root / "hermes-agent", _default_root(env) / "hermes-agent"))
    cli = shutil.which("hermes", path=env.get("PATH"))
    if cli and Path(cli).is_absolute():
        executable = Path(cli).resolve()
        if executable.parent.name in ("bin", "Scripts"):
            candidates.append(executable.parent.parent.parent)
    for source in dict.fromkeys(candidates):
        if not source.is_absolute() or not (source / "tui_gateway").is_dir():
            continue
        options = []
        if env.get("HERMES_PYTHON"):
            options.append(Path(env["HERMES_PYTHON"]).expanduser())
        packaged = _packaged_python(source)
        if packaged:
            options.append(packaged)
        for venv in (".venv", "venv", ".hermes"):
            options.append(source / venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python"))
        for python in options:
            if python.is_absolute() and python.is_file() and os.access(python, os.X_OK):
                return source.resolve(), python
    return None


def _restart_marker(env, source: Path, homes):
    """Only observe Hermes' own obligation. Never read session lists or clear its files."""
    state = Path(env.get("XDG_STATE_HOME") or "")
    if not state.is_absolute():
        state = Path(env["HOME"]) / ".local" / "state"
    locks = Path(env.get("HERMES_GATEWAY_LOCK_DIR") or state / "hermes" / "gateway-locks")
    # Match hermes_cli.update_host_obligation.host_obligation_path, including
    # legacy installs and the profile-local fallback on an unwritable host.
    key = hashlib.sha256(os.path.normcase(str(source)).encode()).hexdigest()[:16]
    markers = [locks / f"host-update-restart-{key}.json", locks / "host-update-restart.json"]
    markers.extend(Path(home) / "fleet_restart_pending" for home in homes)
    for path in markers:
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            return None
        if stat.S_ISREG(info.st_mode) and not _is_link(path):
            return hashlib.sha256(f"{path}:{info.st_ino}:{info.st_mtime_ns}".encode()).hexdigest()
    return ""


def _hermes_version(source: Path) -> str:
    # Current builds stamp their display version. The source tree's pyproject
    # may still name an older release. Never launch Hermes during discovery.
    stamp = source / "install-stamp.json"
    if not _is_link(stamp):
        with suppress(ValueError, RecursionError):
            data = json.loads((read_bounded_text(stamp) or "{}").removeprefix("\ufeff"))
            if isinstance(data, dict):
                for key in ("displayVersion", "baseVersion"):
                    version = data.get(key)
                    if isinstance(version, str) and re.fullmatch(r"v?[0-9][A-Za-z0-9.+_-]{0,79}", version):
                        return version
    legacy = installed_hermes_version(source)
    if re.fullmatch(r"v?[0-9][A-Za-z0-9.+_-]{0,79}", legacy):
        return legacy
    commit = installed_hermes_commit(source)
    return f"git.{commit[:7]}" if commit else ""


def _model(home):
    try:
        from omh.tui.bot_board import _configured_model
        path = home / "config.yaml"
        if not path.is_file():
            return "", ""
        with path.open(encoding="utf-8") as config:
            data = config.read(1024 * 1024)
        if data.lstrip().startswith("{"):
            # JSON is a valid YAML configuration used by generated profiles.
            value = json.loads(data)
            raw = value.get("model") if isinstance(value, dict) else None
            if isinstance(raw, dict):
                return plain_word(raw.get("default") or raw.get("model")), plain_word(raw.get("provider"))
            return plain_word(raw), ""
        model, provider = _configured_model(data)
        return plain_word(model), plain_word(provider)
    except (OSError, UnicodeError, ImportError, RuntimeError, ValueError):
        # A missing optional summary doesn't make the gateway inaccessible.
        return "", ""


class Environment:
    def __init__(self, env=None):
        self.env = dict(os.environ if env is None else env)
        self.env.setdefault("HOME", str(Path.home()))
        if sys.platform == "win32":
            self.env["HOME"] = self.env.get("USERPROFILE") or self.env["HOME"]
        explicit_home = self.env.get("HERMES_HOME")
        if not explicit_home:
            self.env["HERMES_HOME"] = str(_default_root(self.env))
        current, homes = board_homes(self.env)
        if not homes:
            raise ValueError("Set HERMES_HOME to your existing Hermes profile.")
        root = homes[0][1]
        self.install = _install(self.env, root)
        self.profiles = {}
        self.profile = "default"
        for name, home in homes:
            if home != root and (
                _is_link(home) or _is_link(home.parent) or name == "default"
                or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", name)
            ):
                continue
            if current == home:
                self.profile = name
            model, provider = _model(home)
            self.profiles[name] = {
                "model": model, "provider": provider,
                "name": name, "home": str(home),
                "configured": (home / "config.yaml").is_file(),
                "omh": (home / "plugins" / "omh" / "plugin.yaml").is_file(),
            }
        if not explicit_home:
            with suppress(OSError, UnicodeError):
                marker = root / "active_profile"
                if marker.is_file() and marker.stat().st_size <= 4096:
                    with marker.open(encoding="utf-8-sig") as stream:
                        active = stream.read(4096).strip()
                    if active in self.profiles:
                        self.profile = active

    def describe(self):
        version = ""
        with suppress(metadata.PackageNotFoundError):
            version = metadata.version("oh-my-hermes")
        return {
            "profiles": list(self.profiles.values()), "profile": self.profile,
            "cwd": "", "hermes": bool(self.install), "version": version,
            "hermes_version": _hermes_version(self.install[0]) if self.install else "",
            "gateway_restart_pending": _restart_marker(
                self.env, self.install[0], (p["home"] for p in self.profiles.values())
            ) if self.install else None,
        }

    def connect(self, profile):
        if not isinstance(profile, str) or profile not in self.profiles:
            raise ValueError("Choose a registered Hermes profile.")
        if not self.install:
            raise ValueError("Hermes was not found. Set HERMES_PYTHON_SRC_ROOT and HERMES_PYTHON.")
        home = Path(self.profiles[profile]["home"])
        if not home.is_dir():
            raise ValueError("Set up this Hermes profile before connecting.")
        source, python = self.install
        env = dict(self.env)
        # A desktop connection never inherits another invocation's destination,
        # forced route, approvals bypass or startup prompt.
        for name in list(env):
            if name.startswith(("HERMES_TUI_", "OMH_TUI_")) or name in {
                "HERMES_PROFILE", "HERMES_MODEL", "HERMES_INFERENCE_MODEL", "HERMES_INFERENCE_PROVIDER",
                "HERMES_YOLO", "HERMES_YOLO_MODE", "HERMES_IGNORE_RULES", "HERMES_ACCEPT_HOOKS",
                "HERMES_CWD", "TERMINAL_CWD", "HERMES_KANBAN_BOARD", "PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV",
            }:
                env.pop(name)
        env.update(
            HERMES_HOME=str(home),
            HERMES_PYTHON=str(python), HERMES_PYTHON_SRC_ROOT=str(source),
            OMH_HOME=str(resolve_paths(None, home).omh_home), PYTHONDONTWRITEBYTECODE="1",
            HERMES_DISABLE_LAZY_INSTALLS="1",
        )
        if sys.platform == "win32":
            env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        result = {"profile": profile, "cwd": "", "model": self.profiles[profile]["model"],
                  "provider": self.profiles[profile]["provider"],
                  "omh": self.profiles[profile]["omh"]}
        return env, gateway_spawn(env), result


_SCAN_LIMIT = 20_000
_FILES_BUDGET_S = 0.6
_SKIP_DIRS = frozenset({
    "node_modules", "target", "__pycache__", "venv", "vendor",
    "build", "dist", "out", "coverage",
})


def files(root: Path, query: str) -> dict:
    if root == Path(root.anchor) or root == Path.home():
        raise ValueError("Choose a project folder before browsing its files.")
    found = []
    needle = query.casefold()
    remaining = _SCAN_LIMIT
    deadline = time.monotonic() + _FILES_BUDGET_S
    timed_out = False
    stack = [root]
    while stack:
        if time.monotonic() >= deadline:
            timed_out = True
            break
        here = stack.pop()
        if _is_link(here):
            continue
        dirs, matches = [], []
        # os.walk materializes the entire directory before yielding. Count
        # entries as they arrive so one large directory cannot bypass the cap.
        try:
            with os.scandir(here) as entries:
                for count, entry in enumerate(entries, 1):
                    remaining -= 1
                    if remaining < 0:
                        break
                    if (count & 63) == 0 and time.monotonic() >= deadline:
                        timed_out = True
                        break
                    if entry.name.startswith("."):
                        continue
                    with suppress(OSError):
                        path = here / entry.name
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name not in _SKIP_DIRS and not _entry_is_link(entry, path):
                                dirs.append(entry.name)
                            continue
                        relative = path.relative_to(root).as_posix()
                        if needle in relative.casefold() and _visible_name(path):
                            st = entry.stat(follow_symlinks=False)
                            if (stat.S_ISREG(st.st_mode)
                                    and not _is_link_stat(st)
                                    and not (os.name == "posix" and st.st_nlink > 1)):
                                matches.append((relative, st.st_size))
        except OSError:
            continue
        for relative, size in sorted(matches):
            found.append({"path": relative, "size": size})
            if len(found) >= 200:
                return {"files": found, "truncated": True}
        if remaining < 0 or timed_out:
            return {"files": found, "truncated": True}
        stack.extend(here / name for name in sorted(dirs, reverse=True))
    return {"files": found, "truncated": timed_out}


def _visible_name(path):
    return (not path.name.startswith(".")
            and path.name.lower() not in _SECRET_FILES
            and path.suffix.lower() not in {".pem", ".key", ".p12", ".pfx", ".keystore"})


def _visible(path):
    if not _visible_name(path) or _is_link(path):
        return False
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode):
        return False
    if os.name == "posix" and st.st_nlink > 1:
        return False
    return True


def _read_regular_preview(path: Path) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        raise ValueError("Select a regular file inside the active project.") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or (os.name == "posix" and st.st_nlink > 1):
            raise ValueError("Select a regular file inside the active project.")
        with os.fdopen(fd, "rb") as source:
            fd = -1
            return source.read(65537)
    finally:
        if fd >= 0:
            os.close(fd)


def preview(root: Path, relative: str) -> dict:
    path = root / relative
    if (root == Path(root.anchor) or root == Path.home() or Path(relative).is_absolute()
            or any(part.startswith(".") for part in Path(relative).parts)
            or not path.resolve().is_relative_to(root) or path.resolve() != path
            or not _visible(path)):
        raise ValueError("Select a regular file inside the active project.")
    if path.suffix.lower() in IMAGES:
        return {"path": relative, **local_image(root, path)}
    data = _read_regular_preview(path)
    if b"\0" in data:
        raise ValueError("Binary files cannot be previewed.")
    if _PRIVATE_KEY_HEADER.search(data):
        raise ValueError("Select a regular file inside the active project.")
    try:
        import codecs
        text = codecs.getincrementaldecoder("utf-8")().decode(data[:65536], final=len(data) <= 65536)
    except UnicodeError:
        raise ValueError("This preview requires UTF-8 text.") from None
    return {"path": relative, "text": text, "truncated": len(data) > 65536}


_GREP_MAX_FILES = 2_000
_GREP_MAX_MATCHES = 100
_GREP_BUDGET_S = 0.45
_RULE_PROJECT_FILES = ("AGENTS.md", "CLAUDE.md", "CONTEXT.md", "REVIEW.md", "CONTRIBUTING.md")
_RULE_PROFILE_FILES = ("AGENTS.md", "SOUL.md", "memories/USER.md", "memories/MEMORY.md")


def grep(root: Path, query: str) -> dict:
    """Bounded read-only substring search over visible UTF-8 workspace files."""
    if root == Path(root.anchor) or root == Path.home():
        raise ValueError("Choose a project folder before searching its files.")
    needle = str(query or "").strip()
    if len(needle) < 2 or len(needle) > 200 or "\x00" in needle:
        return {"matches": [], "truncated": False}
    needle_fold = needle.casefold()
    deadline = time.monotonic() + _GREP_BUDGET_S
    matches = []
    scanned = 0
    truncated = False
    stack = [root]
    while stack:
        if scanned >= _GREP_MAX_FILES or time.monotonic() >= deadline:
            truncated = True
            break
        here = stack.pop()
        if _is_link(here):
            continue
        dirs, candidates = [], []
        try:
            with os.scandir(here) as entries:
                for count, entry in enumerate(entries, 1):
                    if (count & 63) == 0 and time.monotonic() >= deadline:
                        truncated = True
                        break
                    if entry.name.startswith("."):
                        continue
                    with suppress(OSError):
                        path = here / entry.name
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name not in _SKIP_DIRS and not _entry_is_link(entry, path):
                                dirs.append(entry.name)
                            continue
                        if _visible_name(path) and path.suffix.lower() not in IMAGES:
                            st = entry.stat(follow_symlinks=False)
                            if (stat.S_ISREG(st.st_mode) and 0 < st.st_size <= 262_144
                                    and not _is_link_stat(st)
                                    and not (os.name == "posix" and st.st_nlink > 1)):
                                candidates.append((path.relative_to(root).as_posix(), path))
        except OSError:
            continue
        for relative, path in sorted(candidates):
            if scanned >= _GREP_MAX_FILES or time.monotonic() >= deadline:
                truncated = True
                break
            scanned += 1
            try:
                data = _read_regular_preview(path)
            except ValueError:
                continue
            if b"\0" in data or _PRIVATE_KEY_HEADER.search(data):
                continue
            try:
                text = data[:65536].decode("utf-8", errors="strict")
            except UnicodeError:
                continue
            if needle_fold not in text.casefold():
                continue
            for lineno, line in enumerate(text.splitlines(), 1):
                if needle_fold in line.casefold():
                    matches.append({"path": relative, "line": lineno, "text": line.strip()[:220]})
                    if len(matches) >= _GREP_MAX_MATCHES:
                        return {"matches": matches, "truncated": True}
        stack.extend(here / name for name in sorted(dirs, reverse=True))
    return {"matches": matches, "truncated": truncated}


def rules(root: Path | None, home: Path | None = None) -> dict:
    """Discover and safely preview standard project and profile instruction files."""
    docs = []
    pairs = []
    if root is not None and root != Path(root.anchor) and root != Path.home():
        for name in _RULE_PROJECT_FILES:
            pairs.append(("project", name, root, root / name))
    if home is not None and home.is_absolute() and home.is_dir() and not _is_link(home):
        for rel in _RULE_PROFILE_FILES:
            pairs.append(("profile", Path(rel).name, home, home / rel))
    for scope, name, base, path in pairs:
        try:
            resolved = path.resolve(strict=True)
        except OSError:
            continue
        if not resolved.is_relative_to(base.resolve()) or not _visible(path):
            continue
        try:
            data = _read_regular_preview(path)
        except ValueError:
            continue
        if b"\0" in data or _PRIVATE_KEY_HEADER.search(data):
            continue
        try:
            import codecs
            text = codecs.getincrementaldecoder("utf-8")().decode(data[:65536], final=len(data) <= 65536)
        except UnicodeError:
            continue
        docs.append({
            "scope": scope,
            "name": name,
            "path": path.relative_to(base).as_posix(),
            "text": text,
            "truncated": len(data) > 65536,
        })
    return {"docs": docs}
