"""Which Hermes project each picker row belongs to, read from Hermes' own stores, read-only.

Hermes' rule (`tui_gateway/project_tree.py`): an explicit `sessions.project_id` naming a live project wins, ""
means removed from every project, and anything else is matched by folder, the deepest project folder holding the
session's cwd or repo root. No `session.list` row carries the id, so it is read from `state.db`; `projects.db` is
the host's, shared by every profile.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import os
from pathlib import Path
import re
import sqlite3
import unicodedata

from .markdown import clean_text


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    primary: str  # "" when the project has no folder to move a session to
    folders: tuple[str, ...]
    profiles: tuple[str, ...] = ("default",)  # Hermes shows and assigns a project only to the profiles on it


def _profile(home: Path) -> str:
    return home.name if home.parent.name == "profiles" else "default"


def _common_root(cwd: object) -> str:
    """The main checkout of the repo holding `cwd`, a linked worktree folded into it, or "" (no git process)."""
    if not isinstance(cwd, str) or not os.path.isabs(cwd) or not os.path.isdir(cwd):
        return ""
    for folder in (Path(cwd), *Path(cwd).parents):
        marker = folder / ".git"
        if marker.is_file() and not marker.is_symlink():
            try:
                with marker.open(encoding="utf-8") as handle:
                    target = handle.readline(4096).removeprefix("gitdir:").strip()
                git = Path(os.path.normpath(folder / target))
            except (OSError, UnicodeError, ValueError):
                return ""
            if len(git.parents) >= 3 and git.parent.name == "worktrees" and git.parents[1].name == ".git":
                return str(git.parents[2])
        if marker.exists():
            return str(folder)
    return ""


def _parts(path: object) -> tuple[str, ...]:
    if not isinstance(path, str) or not path.strip():
        return ()
    value = unicodedata.normalize("NFC", path.strip()).replace("\\", "/")
    if re.match("^[A-Za-z]:/", value) or path.startswith(("\\", "//")):
        value = value.casefold()
    return tuple(part for part in value.split("/") if part)


def project_of(projects: Iterable[Project], project_id: str | None, cwd: object, root: object) -> Project | None:
    """The project Hermes shows for a session with this stored id and these folders, or None."""
    projects = list(projects)
    if project_id == "":
        return None
    explicit = next((project for project in projects if project.id == project_id), None)
    if explicit is not None:
        return explicit
    best: tuple[int, Project] | None = None
    for path in (_parts(cwd), _parts(root)):  # cwd first, so it wins a tie
        for project in projects:
            for folder in map(_parts, project.folders):
                if folder and path[: len(folder)] == folder and (best is None or len(folder) > best[0]):
                    best = len(folder), project
    return best[1] if best else None


class Projects:
    """One read-only snapshot per picker. A session ID is unique only within its profile."""

    def __init__(self, environ: Mapping[str, str], *, gateway_profile: str | None = None) -> None:
        # The inventory uses SessionRow, so import its guarded readers only after the picker loads.
        from .history import history_path
        from .profile_sessions import _homes

        current = history_path(environ)
        try:
            self.homes = dict(_homes(environ))
        except OSError:
            self.homes = {}
        self.host = self.homes.get("default")
        if current and self.host:
            home = current.parent
            self.homes.setdefault(_profile(home), home)  # includes the launch-only omh-tui profile
        self.profile = gateway_profile if gateway_profile is not None else (_profile(current.parent) if current else "")
        self.forget()

    def forget(self) -> None:
        self._sessions: dict[tuple[str, tuple[str, ...]], tuple | None] = {}
        self._all: list[Project] | None = None

    def all(self) -> list[Project]:
        if self._all is None:
            try:
                self._all = self._read_projects()
            except (OSError, sqlite3.Error):
                self._all = []
        return self._all

    def _read_projects(self) -> list[Project]:
        from .profile_sessions import _store

        if self.host is None:
            return []
        with _store(self.host, filename="projects.db") as (db, _):
            folders: dict[str, list[str]] = {}
            for pid, path in db.execute("SELECT project_id, path FROM project_folders ORDER BY is_primary DESC, added_at"):
                if isinstance(path, str) and path:
                    folders.setdefault(pid, []).append(path)
            agents: dict[str, list[str]] = {}
            scoped = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='project_agents'").fetchone()
            if scoped:
                for pid, profile in db.execute("SELECT project_id, profile FROM project_agents"):
                    agents.setdefault(pid, []).append(profile)
            rows = db.execute("SELECT id, name, primary_path FROM projects WHERE archived = 0 ORDER BY rowid")
            return [Project(pid, " ".join(clean_text(name).split()), primary if isinstance(primary, str) else "",
                            tuple(dict.fromkeys(p for p in (primary, *folders.get(pid, [])) if isinstance(p, str) and p)),
                            tuple(agents.get(pid, [])) if scoped else ("default",))
                    for pid, name, primary in rows if isinstance(pid, str) and pid and isinstance(name, str) and name.strip()]

    def _session(self, ids: Iterable[str], profile: str) -> tuple | None:
        from .profile_sessions import _store

        home = self.homes.get(profile)
        names = tuple(dict.fromkeys(sid for sid in ids if sid))
        if not names or not home:
            return None
        key = profile, names
        if key not in self._sessions:
            self._sessions[key] = None
            try:
                with _store(home) as (db, _):
                    for sid in names:
                        row = db.execute("SELECT project_id, cwd, git_repo_root FROM sessions WHERE id = ?", (sid,)).fetchone()
                        if row:
                            break
            except (OSError, sqlite3.Error):
                return None
            if row:
                pid, cwd, root = row
                visible = [p for p in self.all() if profile in p.profiles]
                if visible and pid is None:
                    root = _common_root(cwd) or root
                self._sessions[key] = project_of(visible, pid, cwd, root), cwd
        return self._sessions[key]

    def offered(self, ids: Iterable[str]) -> list[Project]:
        if not self._session(ids, self.profile):
            return []
        return sorted((p for p in self.all() if self.profile in p.profiles), key=lambda p: p.name.casefold())

    def folder_gone(self, ids: Iterable[str], primary: str) -> bool:
        """Hermes itself can repair a missing working folder when assigning membership."""
        found = self._session(ids, self.profile)
        return bool(found and isinstance(found[1], str) and found[1] and not os.path.isdir(found[1])
                    and os.path.isdir(primary))

    def project(self, ids: Iterable[str], profile: str = "") -> Project | None:
        found = self._session(ids, profile or self.profile)
        return found[0] if found else None

    def name(self, ids: Iterable[str], profile: str = "") -> str:
        project = self.project(ids, profile)
        return project.name if project else ""
