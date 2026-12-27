"""Read-only discovery of the user's Hermes installation and registered profiles."""

from __future__ import annotations

from contextlib import suppress
from importlib import metadata
import os
import json
from pathlib import Path
import re
import shutil

from omh.system.paths import resolve_paths
from omh.tui.bot_board import board_homes
from omh.tui.gateway import gateway_spawn
from omh.tui.gateway_contract import plain_word


def workspace(value: object) -> Path:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("Choose a project directory.")
    path = Path(value).expanduser()
    if not path.is_absolute() or not path.is_dir():
        raise ValueError("The project directory is no longer available.")
    return path.resolve()


def _install(env, root):
    # Do not run shell wrappers, guess an interpreter from a project or import
    # Hermes in this process. Preserve virtualenv symlinks when passing argv.
    candidates = []
    override = env.get("HERMES_PYTHON_SRC_ROOT")
    if override:
        candidates.append(Path(override).expanduser())
    candidates.extend((root / "hermes-agent", Path.home() / ".hermes" / "hermes-agent"))
    cli = shutil.which("hermes", path=env.get("PATH"))
    if cli and Path(cli).is_absolute():
        executable = Path(cli).resolve()
        if executable.parent.name in ("bin", "Scripts"):
            candidates.append(executable.parent.parent.parent)
    for source in candidates:
        if not source.is_absolute() or not (source / "tui_gateway").is_dir():
            continue
        options = []
        if env.get("HERMES_PYTHON"):
            options.append(Path(env["HERMES_PYTHON"]).expanduser())
        for venv in (".venv", "venv"):
            options.append(source / venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
        for python in options:
            if python.is_absolute() and python.is_file() and os.access(python, os.X_OK):
                return source.resolve(), python
    return None


def _model(home):
    try:
        from omh.tui.bot_board import _configured_model
        with (home / "config.yaml").open(encoding="utf-8") as config:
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
        current, homes = board_homes(self.env)
        if not homes:
            raise ValueError("Set HERMES_HOME to your existing Hermes profile.")
        root = homes[0][1]
        self.install = _install(self.env, root)
        self.profiles = {}
        self.profile = "default"
        for name, home in homes:
            if home != root and (
                home.is_symlink() or home.parent.is_symlink() or name == "default"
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
        if not self.env.get("HERMES_HOME"):
            with suppress(OSError, UnicodeError):
                active = (root / "active_profile").read_text(encoding="utf-8-sig").strip()
                if active in self.profiles:
                    self.profile = active
        self.cwd = self.env.get("HERMES_CWD") or os.getcwd()
        if self.cwd == os.path.abspath(os.sep) or not Path(self.cwd).is_dir():
            self.cwd = self.env["HOME"]

    def describe(self):
        version = ""
        with suppress(metadata.PackageNotFoundError):
            version = metadata.version("oh-my-hermes")
        return {
            "profiles": list(self.profiles.values()), "profile": self.profile,
            "cwd": self.cwd, "hermes": bool(self.install), "version": version,
        }

    def connect(self, profile, cwd):
        if not isinstance(profile, str) or profile not in self.profiles:
            raise ValueError("Choose a registered Hermes profile.")
        if not self.install:
            raise ValueError("Hermes was not found. Set HERMES_PYTHON_SRC_ROOT and HERMES_PYTHON.")
        home = Path(self.profiles[profile]["home"])
        if not home.is_dir():
            raise ValueError("Set up this Hermes profile before connecting.")
        work = workspace(cwd)
        source, python = self.install
        env = dict(self.env)
        # A desktop connection never inherits another invocation's destination,
        # forced route, approvals bypass or startup prompt.
        for name in list(env):
            if name.startswith(("HERMES_TUI_", "OMH_TUI_")) or name in {
                "HERMES_PROFILE", "HERMES_MODEL", "HERMES_INFERENCE_MODEL", "HERMES_INFERENCE_PROVIDER",
                "HERMES_YOLO", "HERMES_YOLO_MODE", "HERMES_IGNORE_RULES", "HERMES_ACCEPT_HOOKS",
                "HERMES_KANBAN_BOARD", "PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV",
            }:
                env.pop(name)
        env.update(
            HERMES_HOME=str(home), HERMES_CWD=str(work), TERMINAL_CWD=str(work),
            HERMES_PYTHON=str(python), HERMES_PYTHON_SRC_ROOT=str(source),
            OMH_HOME=str(resolve_paths(None, home).omh_home), PYTHONDONTWRITEBYTECODE="1",
            HERMES_DISABLE_LAZY_INSTALLS="1",
        )
        result = {"profile": profile, "cwd": str(work), "model": self.profiles[profile]["model"],
                  "provider": self.profiles[profile]["provider"],
                  "omh": self.profiles[profile]["omh"]}
        return env, gateway_spawn(env), result


def files(root: Path, query: str) -> dict:
    found = []
    inspected = 0
    if root == Path(root.anchor) or root == Path.home():
        raise ValueError("Choose a project folder before browsing its files.")
    for folder, dirs, names in os.walk(root, followlinks=False):
        here = Path(folder)
        dirs[:] = sorted(name for name in dirs if not name.startswith(".")
                         and name not in {"node_modules", "target", "__pycache__", "venv", "vendor"}
                         and not (here / name).is_symlink())
        inspected += len(names) + 1
        for name in sorted(names):
            path = here / name
            relative = path.relative_to(root).as_posix()
            if query.casefold() not in relative.casefold() or not _visible(path):
                continue
            with suppress(OSError):
                found.append({"path": relative, "size": path.stat().st_size})
            if len(found) >= 200:
                return {"files": found, "truncated": True}
        if inspected > 20000:
            return {"files": found, "truncated": True}
    return {"files": found, "truncated": False}


def _visible(path):
    return (not path.name.startswith(".") and path.name not in {"id_rsa", "id_ed25519"}
            and path.suffix.lower() not in {".pem", ".key", ".p12", ".pfx", ".keystore"}
            and not path.is_symlink() and path.is_file())


def preview(root: Path, relative: str) -> dict:
    path = root / relative
    if (root == Path(root.anchor) or root == Path.home() or Path(relative).is_absolute()
            or any(part.startswith(".") for part in Path(relative).parts)
            or not path.resolve().is_relative_to(root) or path.resolve() != path
            or not _visible(path)):
        raise ValueError("Select a regular file inside the active project.")
    with path.open("rb") as source:
        data = source.read(65537)
    if b"\0" in data:
        raise ValueError("Binary files cannot be previewed.")
    try:
        import codecs
        text = codecs.getincrementaldecoder("utf-8")().decode(data[:65536], final=len(data) <= 65536)
    except UnicodeError:
        raise ValueError("This preview requires UTF-8 text.") from None
    return {"path": relative, "text": text, "truncated": len(data) > 65536}
