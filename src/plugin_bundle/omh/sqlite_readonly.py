"""Open a SQLite store read-only through a URI whose path is quoted.

``sqlite3.connect(f"file:{path}?mode=ro", uri=True)`` hands the path to
SQLite's URI parser as it is. A ``#`` in the path starts the fragment and a
``?`` starts the query, so the open lands on the path cut there, loses
``mode=ro``, and creates a writable file at the cut. A ``%41`` decodes to
``A`` and opens another directory's file. ``quote`` escapes every byte but
``/`` and the unreserved ones, and SQLite decodes the escapes back, so the
open reads the file the path names and nothing else.

The path's file-system bytes are quoted, not its ``str``. A POSIX name that
is not valid UTF-8 decodes to lone surrogates, which ``quote`` of a ``str``
refuses with ``UnicodeEncodeError``. Its ``os.fsencode`` bytes are the ones
``sqlite3.connect`` hands SQLite for a plain path. For a valid UTF-8 name the
two quote to the same URI.

Stdlib only and no ``omh`` import: Hermes loads this directory with its own
interpreter, and core code imports this module from the bundle.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from urllib.parse import quote


def connect_readonly(path: str | Path, *, timeout: float, immutable: bool = False) -> sqlite3.Connection:
    """A read-only connection to the existing file at ``path``.

    Raises ``sqlite3.Error`` when the file cannot be opened; a missing file is
    an error, never created. ``immutable`` adds SQLite's ``immutable=1``: no
    lock is taken and no ``-wal`` or ``-shm`` file is created beside the store,
    which a ``mode=ro`` open of a WAL store does when they are missing. It is
    only for a file no connection is writing.
    """
    if immutable:
        return sqlite3.connect(f"file:{quote(os.fsencode(path))}?mode=ro&immutable=1", uri=True, timeout=timeout)
    return sqlite3.connect(f"file:{quote(os.fsencode(path))}?mode=ro", uri=True, timeout=timeout)


def _has_journal(path: Path) -> bool:
    return any(path.with_name(path.name + suffix).exists() for suffix in ("-wal", "-shm", "-journal"))


def connect_history(path: Path, *, timeout: float) -> sqlite3.Connection:
    """Read live history with SQLite locking, without waking an idle WAL store."""
    if _has_journal(path):
        return connect_readonly(path, timeout=timeout)

    # A rollback writer can hold BEGIN EXCLUSIVE before it creates a journal.
    # On Windows locks belong to handles, so we can check the WAL format bytes
    # directly. On POSIX closing *any* descriptor can drop a sibling's locks.
    if os.name == "nt":
        try:
            with path.open("rb", buffering=0) as stream:
                wal = stream.read(20)[18:20] == b"\x02\x02"
        except OSError as error:
            raise sqlite3.OperationalError("cannot read history header") from error
        return connect_readonly(path, timeout=timeout, immutable=wal and not _has_journal(path))

    # Let SQLite do the first read. In exclusive locking mode a rollback
    # reader only needs a shared lock, but WAL startup must upgrade it before
    # opening sidecars. The Unix VFS cannot take that write lock on a read-only
    # descriptor. Never retry BUSY, LOCKED or an ordinary read error unlocked.
    db = connect_readonly(path, timeout=timeout)
    try:
        db.execute("PRAGMA locking_mode=EXCLUSIVE")
        db.execute("PRAGMA schema_version").fetchone()
    except sqlite3.Error as error:
        if getattr(error, "sqlite_errorcode", None) != sqlite3.SQLITE_IOERR_LOCK:
            raise
        wal = True
    else:
        wal = False
    finally:
        # Switching back to NORMAL still holds the probe's lock until the
        # next access. Never pass that connection to a history reader.
        db.close()
    return connect_readonly(path, timeout=timeout, immutable=wal and not _has_journal(path))
