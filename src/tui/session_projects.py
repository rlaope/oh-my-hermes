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
import sqlite3
import unicodedata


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
    if not isinstance(cwd, str) or not os.path.isdir(cwd):
        return ""
    for folder in (Path(cwd), *Path(cwd).parents):
        marker = folder / ".git"
        if marker.is_file():
            try:
                git = Path(os.path.normpath(folder / marker.read_text("utf-8").partition("gitdir:")[2].strip()))
            except (OSError, UnicodeError):
                return ""
            if git.parent.name == "worktrees" and git.parents[1].name == ".git":
                return str(git.parents[2])
        if marker.exists():
            return str(folder)
    return ""


def _parts(path: object) -> tuple[str, ...]:
    if not isinstance(path, str) or not path.strip():
        return ()
    return Path(unicodedata.normalize("NFC", os.path.normpath(path.strip()))).parts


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


def _query(path: Path, sql: str, params: tuple[object, ...] = ()) -> list[tuple]:
    if not path.is_file():
        return []
    try:
        db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=0.2)
        try:
            return db.execute(sql, params).fetchall()
        finally:
            db.close()
    except (OSError, sqlite3.Error):  # an unreadable or older store shows no project
        return []


class Projects:
    """The host's projects and each listed session's one, cached until `forget` (a change the person made)."""

    def __init__(self, environ: Mapping[str, str]) -> None:
        from .bot_board import board_homes  # bot_board draws with the picker, which imports this module

        current, board = board_homes(environ)  # board is the root (`default`) first, then each named profile
        self.homes = list(dict.fromkeys(home for home in (current, *(home for _, home in board)) if home))
        self.host = board[0][1] if board else None
        self.forget()

    def forget(self) -> None:
        self._seen: dict[str, str] = {}
        self._all: list[Project] | None = None

    def all(self) -> list[Project]:
        """The projects a session can be put in: not archived, by name."""
        if self._all is None:
            folders: dict[str, list[str]] = {}
            store = self.host / "projects.db" if self.host else Path()
            for project_id, path in _query(store, "SELECT project_id, path FROM project_folders ORDER BY is_primary DESC, added_at"):
                folders.setdefault(project_id, []).append(path)
            rows = _query(store, "SELECT id, name, primary_path FROM projects WHERE NOT COALESCE(archived, 0) ORDER BY lower(name)")
            agents: dict[str, list[str]] = {}
            for project_id, profile in _query(store, "SELECT project_id, profile FROM project_agents"):
                agents.setdefault(project_id, []).append(profile)
            self._all = [Project(pid, " ".join(str(name).split()), primary or next(iter(folders.get(pid, [])), ""),
                                 tuple(dict.fromkeys(p for p in (primary, *folders.get(pid, [])) if p)),
                                 tuple(agents.get(pid, ["default"])))
                         for pid, name, primary in rows]
        return self._all

    def _session(self, ids: Iterable[str]) -> tuple[str, tuple] | None:
        """The profile and stored (project_id, cwd, git_repo_root) of the first of `ids` any profile has."""
        for sid in ids:
            for home in self.homes:
                if rows := _query(home / "state.db", "SELECT project_id, cwd, git_repo_root FROM sessions WHERE id = ?",
                                  (sid,)):
                    return _profile(home), rows[0]
        return None

    def offered(self, ids: Iterable[str]) -> list[Project]:
        """The projects the profile holding this session can see, so can be put in."""
        found = self._session([sid for sid in ids if sid])
        return [p for p in self.all() if found is None or found[0] in p.profiles]

    def folder_gone(self, ids: Iterable[str], primary: str) -> bool:
        """Hermes moves a session whose folder is gone into its new project's, asked or not."""
        found = self._session([sid for sid in ids if sid])
        return bool(found and found[1][1] and not os.path.isdir(found[1][1]) and os.path.isdir(primary))

    def name(self, ids: Iterable[str]) -> str:
        """The project name of the session stored under the first of `ids` any profile has, or ""."""
        ids = [sid for sid in ids if sid]
        if not ids:
            return ""
        key = ids[0]
        if key not in self._seen:
            self._seen[key] = ""
            if found := self._session(ids):
                profile, (project_id, cwd, root) = found
                seen = [p for p in self.all() if profile in p.profiles]
                project = project_of(seen, project_id, cwd, _common_root(cwd) or root)
                self._seen[key] = project.name if project else ""
        return self._seen[key]
