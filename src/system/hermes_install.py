"""Bounded, read-only inspection of a local Hermes installation.

One seam, because several callers need the same facts and a second parser
would drift from the first. ``workflows.plugin_hook_contract`` asks whether the
pinned hook mapping was established for the Hermes a plugin is about to be
enabled on; doctor's OMH TUI check asks whether the launcher hook the OMH TUI
needs is there, and which commit the checkout is at, to print next to the one
the OMH TUI's gateway contract was declared against.

What "bounded" means here, exactly: paths derived from a directory the caller
named (the version module; the checkout's ``.git/HEAD``, the loose ref it
names under ``refs/``, and ``packed-refs``; the build stamp), and the manifest
of the Hermes app a ``hermes`` command links to, and the launcher scripts a
``hermes`` command runs through, each opened only when it is a
regular file under the size cap, decoded with replacement, and matched by one
regex. Nothing is imported, no binary is executed (git included), no
subprocess is spawned and no socket is opened. That is what lets a caller point
this at an installation it has not audited, and it is also the limit: a
version string or commit read off disk can be stale or edited, so it is
evidence of what the installation declares, never of what a running host would
report.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex

HERMES_INSTALL_DIRNAME = "hermes-agent"

# The directory a bundled Hermes app runs its agent from
# (`Hermes Agent.app/Contents/Resources/agent-payload`, or an AppImage's
# unpacked copy): Hermes' own `hermes_cli.bundled_app.PAYLOAD_DIR_NAME`.
APP_PAYLOAD_DIRNAME = "agent-payload"

# Reading cap: `tools/delegate_tool.py`, the largest file read here, is ~46KB today.
MAX_BOUNDED_READ_BYTES = 512_000

# How many launcher scripts `packaged_hermes_at` reads: the Nix package has two
# (an environment wrapper, then the console script), an override adds one more.
_MAX_LAUNCHER_HOPS = 4

# The module Hermes keeps `__version__` in, named in `HERMES_COMPAT_MATRIX`'s
# covered host contracts as `hermes_cli.__version__`. Public so a diagnostic can
# tell an operator which file was looked for without a second literal.
VERSION_MODULE_RELATIVE = Path("hermes_cli") / "__init__.py"

_VERSION_ASSIGNMENT = re.compile(r"__version__\s*=\s*[\"']([^\"']+)[\"']")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_HEAD_REF = re.compile(r"ref: (refs/[A-Za-z0-9._/-]+)")


def read_bounded_text(path: Path) -> str | None:
    """The file's text, or None when it is absent, oversized or unreadable."""
    try:
        if not path.is_file() or path.stat().st_size > MAX_BOUNDED_READ_BYTES:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


@dataclass(frozen=True)
class HermesApp:
    """A bundled Hermes app: its code tree, and its own Python when the manifest names one that is there."""

    install_dir: Path
    python: Path | None


def hermes_app_at(command: Path) -> HermesApp | None:
    """The Hermes app `command` starts, or None when it starts something else.

    An app's command is a link to ``<payload>/bin/hermes``. The payload's
    ``manifest.json`` names the code tree and the Python relative to the
    payload; a name that leaves the payload, or a tree without ``hermes_cli``,
    is not followed. The command is only resolved, never run.
    """
    launcher = Path(os.path.realpath(command))
    payload = launcher.parent.parent
    if launcher.parent.name != "bin" or payload.name != APP_PAYLOAD_DIRNAME:
        return None
    manifest = _json_object(payload / "manifest.json")
    install_dir = _inside(payload, manifest.get("repo"))
    if install_dir is None or not (install_dir / "hermes_cli").is_dir():
        return None
    runtime = manifest.get("runtime")
    python = _inside(payload, runtime.get("storePython")) if isinstance(runtime, dict) else None
    return HermesApp(install_dir, python if python is not None and python.is_file() else None)


def linked_hermes_app() -> HermesApp | None:
    """The app the person's `hermes` command links to: Hermes' desktop app keeps `~/.local/bin/hermes` on the build in use."""
    commands = (Path.home() / ".local" / "bin" / "hermes", Path("/usr/local/bin/hermes"))
    return next((app for app in map(hermes_app_at, commands) if app is not None), None)


@dataclass(frozen=True)
class PackagedHermes:
    """A Hermes installed as a Python package: the directory that holds ``hermes_cli``, and its interpreter.

    ``install_root`` is the ``HERMES_INSTALL_ROOT`` its launcher sets, if any.
    Nix keeps the version stamp there, outside ``site-packages``; without it
    that Hermes resolves its own version as unknown.
    """

    site_packages: Path
    python: Path
    install_root: Path | None = None


def packaged_hermes_for(python: Path) -> PackagedHermes | None:
    """The Hermes package in `python`'s own environment, or None when that environment has none.

    The path is not resolved: an environment's ``bin/python`` is usually a link
    to a base interpreter, whose ``site-packages`` is a different one.
    """
    if not python.is_absolute() or not python.is_file():
        return None
    sites = sorted((python.parent.parent / "lib").glob("python3*/site-packages"))
    found = [site for site in sites if (site / "hermes_cli").is_dir()]
    return PackagedHermes(found[0], python) if len(found) == 1 else None


def packaged_hermes_at(command: Path) -> PackagedHermes | None:
    """The Hermes package `command` starts, or None when it starts something else.

    A package manager's ``hermes`` is a console script whose ``#!`` line names
    the interpreter. Nix puts a shell script in front of it that sets variables
    and ends in ``exec "/abs/path/hermes" "$@"``; that last line is followed.
    The scripts are only read, never run.
    """
    script = command
    install_root = None
    for _ in range(_MAX_LAUNCHER_HOPS):
        lines = (read_bounded_text(script) or "").splitlines()
        if not lines or not lines[0].startswith("#!"):
            return None
        interpreter = lines[0][2:].strip()
        if "python" in Path(interpreter).name:
            package = packaged_hermes_for(Path(interpreter))
            return package and replace(package, install_root=install_root)
        target = _exec_target(lines)
        if target is None:
            return None
        install_root = _exported_install_root(lines) or install_root
        script = target
    return None


def _exported_install_root(lines: list[str]) -> Path | None:
    """The absolute directory a launcher script exports as ``HERMES_INSTALL_ROOT``, or None."""
    prefix = "export HERMES_INSTALL_ROOT="
    for line in lines:
        if not line.startswith(prefix):
            continue
        try:
            words = shlex.split(line.removeprefix(prefix))
        except ValueError:
            return None
        root = Path(words[0]) if len(words) == 1 else None
        return root if root is not None and root.is_absolute() and root.is_dir() else None
    return None


def _exec_target(lines: list[str]) -> Path | None:
    """The absolute path a shell script's last line `exec`s, or None."""
    last = next((line for line in reversed(lines) if line.strip()), "")
    try:
        words = shlex.split(last)
    except ValueError:
        return None
    if words[:2] == ["exec", "-a"]:
        del words[1:3]
    if len(words) < 2 or words[0] != "exec" or not Path(words[1]).is_absolute():
        return None
    return Path(words[1])


def hermes_install_dir(hermes_home: Path) -> Path:
    """Where the Hermes that runs this home is installed.

    ``<home>/hermes-agent``, except for the default home (``~/.hermes``) of a
    person whose `hermes` command is the desktop app's: moving to the app leaves
    the older checkout behind there, and it says nothing about what runs.
    """
    if os.path.realpath(hermes_home) == os.path.realpath(Path.home() / ".hermes"):
        app = linked_hermes_app()
        if app is not None:
            return app.install_dir
    return hermes_home / HERMES_INSTALL_DIRNAME


def _json_object(path: Path) -> dict[str, object]:
    try:
        data = json.loads((read_bounded_text(path) or "").removeprefix("\ufeff"))
    except (ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _inside(root: Path, relative: object) -> Path | None:
    """`root / relative` for a plain relative path, else None."""
    if not isinstance(relative, str) or "\\" in relative or ":" in relative:
        return None
    parts = PurePosixPath(relative).parts
    return root.joinpath(*parts) if parts and not {"/", "//", ".."} & set(parts) else None


def installed_hermes_version(install_dir: Path) -> str:
    """The version the installation declares, or "" when none was established.

    Empty covers an absent directory, an absent or oversized version module, and
    a module without the assignment. They are one answer because none of them
    yields a version, and a caller that needs to tell "you named nothing" from
    "what you named yielded nothing" has to keep that distinction itself -- this
    function is only ever asked about a directory a caller already named.
    """
    text = read_bounded_text(install_dir / VERSION_MODULE_RELATIVE)
    if text is None:
        return ""
    match = _VERSION_ASSIGNMENT.search(text)
    return match.group(1) if match else ""


def installed_hermes_commit(install_dir: Path) -> str:
    """The commit the installation is at, or "" when that cannot be read off disk.

    A bundled app has no ``.git``; its ``install-stamp.json`` names the commit
    it was built from. In a checkout a detached ``HEAD`` names it; a ``HEAD``
    on a branch names a ref, read as a loose file under ``.git/refs/`` or else
    as a ``packed-refs`` line.
    Empty covers no ``.git`` directory (a ``.git`` file pointing elsewhere is
    not followed), an unreadable or oversized file, a ref name with a ``..``
    segment, and a ref found in neither place.
    """
    git_dir = install_dir / ".git"
    if install_dir.parent.name == APP_PAYLOAD_DIRNAME and not git_dir.exists():
        stamped = _json_object(install_dir / "install-stamp.json").get("commit")
        return stamped if isinstance(stamped, str) and _COMMIT.fullmatch(stamped) else ""
    head = (read_bounded_text(git_dir / "HEAD") or "").strip()
    if _COMMIT.fullmatch(head):
        return head
    ref = _HEAD_REF.fullmatch(head)
    if ref is None or ".." in ref.group(1).split("/"):
        return ""
    name = ref.group(1)
    loose = (read_bounded_text(git_dir / name) or "").strip()
    if _COMMIT.fullmatch(loose):
        return loose
    for line in (read_bounded_text(git_dir / "packed-refs") or "").splitlines():
        commit, _, packed_name = line.partition(" ")
        if packed_name == name and _COMMIT.fullmatch(commit):
            return commit
    return ""
