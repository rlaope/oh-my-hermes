"""Isolated copies of a complete, real install for tests of subsequent operations."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from typing import TypeVar
import unittest

_T = TypeVar("_T")


class InstalledHomeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        folder = cls._home_folder()
        cls._working = folder / "my homes"
        cls._installed = folder / "installed"

    @classmethod
    def _home_folder(cls) -> Path:
        return Path(cls.enterClassContext(TemporaryDirectory())).resolve()

    @contextmanager
    def fresh_root(self) -> Iterator[Path]:
        try:
            yield self._working
        finally:
            if self._working.exists():
                shutil.rmtree(self._working)

    def restore_install(self, install: Callable[[], object]) -> None:
        """Build once per class, at the exact path the config, manifest and bytecode name."""
        if not self._installed.exists():
            install()
            self._working.rename(self._installed)
        # copy2 preserves modes and mtimes. No links back into the saved installation.
        shutil.copytree(self._installed, self._working, symlinks=True)


class DelayedInstallTests(InstalledHomeTests):
    """Use the first install directly. Only repeated fixtures need a pristine template."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._first_install = True
        cls.addClassCleanup(setattr, cls, "_pristine", None)

    def install_fixture(self, install: Callable[[], _T]) -> _T:
        if self._first_install:
            type(self)._first_install = False
            return install()

        def seed() -> None:
            type(self)._pristine = install()

        self.restore_install(seed)
        return deepcopy(self._pristine)
