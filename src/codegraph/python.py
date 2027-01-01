"""Find the file behind a Python import, without an interpreter or an installed package.

Python looks a module up in the directories of `sys.path`, which a static
reader does not know. Three kinds are likely: the directory above the package a
file is in, a directory with a project file, and that directory's `src`. The
one nearest to the importing file wins. Two that are equally near are a guess,
and neither is linked.
"""
from __future__ import annotations

from collections import defaultdict
import posixpath
import sys
from typing import Any

PYTHON_SUFFIX = ".py"
PYTHON_MANIFESTS = ("pyproject.toml", "setup.py", "setup.cfg")


def python_roots(manifests: set[str]) -> list[str]:
    """The directories that hold a Python project."""
    return sorted({posixpath.dirname(path) for path in manifests})


class PythonLinks:
    """Resolve the imports of every Python file against the scanned files."""

    def __init__(self, entries: dict[str, dict[str, Any]], modules: dict[str, list[str]], projects: list[str]) -> None:
        self._entries = entries
        self._modules = modules  # names through the repository root, `src` and `package-dir`
        self._paths = {path for path in entries if path.endswith(PYTHON_SUFFIX)}
        directories = {""}
        for path in self._paths:
            directory = posixpath.dirname(path)
            while directory not in directories:
                directories.add(directory)
                directory = posixpath.dirname(directory)
        self._directories = directories
        self._own: dict[str, str] = {}
        roots = {root for project in projects for root in (project, posixpath.join(project, "src")) if root in directories}
        # A package's own root is a likely one for the whole repository too.
        # That of a loose script is so only for the files beside it.
        for path in self._paths:
            if posixpath.basename(path) == "__init__.py":
                roots.add(self._root(posixpath.dirname(path)))
        # Top-level module or package -> the roots it is under.
        self._tops: dict[str, set[str]] = defaultdict(set)
        for path in self._paths:
            directory = posixpath.dirname(path)
            while True:
                if directory in roots:
                    top = path[len(directory) + 1 if directory else 0:].partition("/")[0]
                    self._tops[top.removesuffix(PYTHON_SUFFIX)].add(directory)
                if not directory:
                    break
                directory = posixpath.dirname(directory)
        self._known: dict[tuple[str, str], tuple[str, ...]] = {}

    def _root(self, directory: str) -> str:
        """The directory above the outermost package `directory` is in, or itself."""
        if directory not in self._own:
            inside = posixpath.join(directory, "__init__.py") in self._paths
            self._own[directory] = self._root(posixpath.dirname(directory)) if inside and directory else directory
        return self._own[directory]

    def targets(self, path: str) -> dict[str, dict[str, Any]]:
        targets: dict[str, dict[str, Any]] = {}
        directory = posixpath.dirname(path)
        entry = self._entries[path]
        package = [part for part in entry["primary_module"].split(".") if part]
        if not directory or posixpath.basename(path) != "__init__.py":
            package = package[:-1]
        for item in entry["imports"]:
            module, name, level = item["module"], item.get("name"), item.get("level", 0)
            modules = [module, f"{module}.{name}" if module else name] if name and name != "*" else [module]
            if level:
                # The package's own name depends on the layout, its directory does not.
                base = posixpath.normpath(posixpath.join(directory, *[".."] * (level - 1)))
                known = max(0, len(package) - level + 1)
                found = [self._under("" if base == "." else base, ".".join(other.split(".")[known:] if other else []))
                         for other in modules]
            else:
                found = [target for other in modules for target in self._find(directory, other)]
            for target in found:
                if target and target != path:
                    targets.setdefault(target, item)
        return targets

    def _find(self, directory: str, module: str) -> tuple[str, ...]:
        key = (directory, module)
        if key not in self._known:
            self._known[key] = self._absolute(directory, module)
        return self._known[key]

    def _absolute(self, directory: str, module: str) -> tuple[str, ...]:
        own = self._root(directory)
        if target := self._under(own, module):
            return (target,)
        top = module.partition(".")[0]
        if top in sys.stdlib_module_names:
            return ()
        found = {root: target for root in self._tops.get(top, ()) if (target := self._under(root, module))}
        found.update({target: target for target in self._modules.get(module, ())})
        if len(set(found.values())) > 1:
            near = {root: len(posixpath.commonpath([directory, root])) if directory and root else 0 for root in found}
            # A root around the file comes before one beside it.
            around = [root for root in found if not root or (directory + "/").startswith(root + "/")]
            best = max(around, key=len) if around else None
            keep = [best] if best is not None else [root for root in found if near[root] == max(near.values())]
            found = {root: found[root] for root in keep}
        targets = set(found.values())
        return tuple(targets) if len(targets) == 1 else ()

    def _under(self, root: str, module: str) -> str | None:
        stem = posixpath.join(root, module.replace(".", "/")) if module else root
        for path in (posixpath.join(stem, "__init__.py"), stem + PYTHON_SUFFIX):
            if path in self._paths:
                return path
        return None
