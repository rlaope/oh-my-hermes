"""Private, opt-in snapshots for the two local Hermes memory files."""

from __future__ import annotations

from contextlib import contextmanager
from difflib import SequenceMatcher
import hashlib
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import time

FILES = ("MEMORY.md", "USER.md")
LIMIT = 1024 * 1024
_HISTORY = ".omh-desktop-memory"
_KEEP = 20
_REPARSE_POINT = 0x0400


def _use_dir_fd() -> bool:
    return (
        os.open in os.supports_dir_fd
        and hasattr(os, "O_NOFOLLOW")
        and hasattr(os, "O_DIRECTORY")
    )


def supports_history() -> bool:
    return _use_dir_fd() or sys.platform == "win32"


def _is_link(path: Path) -> bool:
    try:
        meta = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(meta.st_mode) or bool(getattr(meta, "st_file_attributes", 0) & _REPARSE_POINT)


def _win_dir(home: Path, *names, create=False) -> Path:
    if not home.is_absolute() or _is_link(home.parent) or _is_link(home):
        raise ValueError("A local profile with protected file access is required.")
    current = home
    if not current.is_dir():
        raise FileNotFoundError(current)
    for part in names:
        current = current / part
        if _is_link(current):
            raise ValueError("A local profile with protected file access is required.")
        if create:
            current.mkdir(exist_ok=True)
            if _is_link(current):
                raise ValueError("A local profile with protected file access is required.")
        elif not current.is_dir():
            raise FileNotFoundError(current)
    return current


def same_folder(first, second) -> bool:
    if isinstance(first, int) and isinstance(second, int):
        return os.path.samestat(os.fstat(first), os.fstat(second))
    if isinstance(first, Path) and isinstance(second, Path):
        return not _is_link(first) and not _is_link(second) and os.path.samestat(os.lstat(first), os.lstat(second))
    return False


@contextmanager
def directory(home, *names, create=False):
    """Resolve the profile and every descendant without following a directory link."""
    if not _use_dir_fd():
        if sys.platform != "win32":
            raise ValueError("A local profile with protected file access is required.")
        yield _win_dir(home, *names, create=create)
        return
    if not home.is_absolute() or home.parent.is_symlink():
        raise ValueError("A local profile with protected file access is required.")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    fd = os.open(home, flags)
    try:
        for part in names:
            if create:
                try:
                    os.mkdir(part, mode=0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            next_fd = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd
            attrs = os.fstat(fd)
            if part == _HISTORY and (attrs.st_mode & 0o077 or attrs.st_uid != os.geteuid()):
                raise ValueError("Memory history must be private.")
        yield fd
    finally:
        os.close(fd)


def read_at(folder, name, limit=LIMIT):
    if isinstance(folder, Path):
        target = folder / name
        if _is_link(folder) or _is_link(target):
            raise ValueError("Unsupported file.")
        try:
            before = os.lstat(target)
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > limit:
            raise ValueError("Unsupported file.")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(target, flags), "rb") as stream:
            data = stream.read(limit + 1)
            after = os.fstat(stream.fileno())
        if (not os.path.samestat(before, after) or after.st_nlink != 1 or before.st_mtime_ns != after.st_mtime_ns
                or len(data) != before.st_size or len(data) > limit or b"\0" in data):
            raise ValueError("Memory changed or is unreadable.")
        data.decode("utf-8-sig")
        return data
    try:
        before = os.stat(name, dir_fd=folder, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > limit:
        raise ValueError("Unsupported file.")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=folder), "rb") as stream:
        data = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
    if (not os.path.samestat(before, after) or after.st_nlink != 1 or before.st_mtime_ns != after.st_mtime_ns
            or len(data) != before.st_size or len(data) > limit or b"\0" in data):
        raise ValueError("Memory changed or is unreadable.")
    data.decode("utf-8-sig")
    return data


def text(data):
    return (data or b"").decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")


def digest(data):
    return hashlib.sha256(data).hexdigest() if data is not None else "missing"


def binding(home, name, data, version):
    return digest(f"{home}\n{name}\n{digest(data)}\n{version}".encode())


@contextmanager
def locked(home, name):
    # Share the exact sidecar and advisory lock used by Hermes MemoryStore.
    with directory(home, "memories", create=True) as folder:
        if isinstance(folder, Path):
            import msvcrt

            target = folder / (name + ".lock")
            if _is_link(target):
                raise ValueError("Invalid memory lock.")
            flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0)
            fd = os.open(target, flags)
            locked_ok = False
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError("Invalid memory lock.")
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                locked_ok = True
                yield folder
            finally:
                if locked_ok:
                    try:
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
                os.close(fd)
            return
        import fcntl

        flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CREAT
        fd = os.open(name + ".lock", flags, mode=0o600, dir_fd=folder)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Invalid memory lock.")
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield folder
        finally:
            os.close(fd)


def _entries(folder, name):
    pattern = re.compile(re.escape(name) + r"\.([0-9]{19}-[0-9a-f]{64})")
    return sorted((m[1] for item in os.listdir(folder) if (m := pattern.fullmatch(item))), reverse=True)


def _unlink(folder, name):
    if isinstance(folder, Path):
        os.unlink(folder / name)
    else:
        os.unlink(name, dir_fd=folder)


def _save(folder, name, data):
    """The caller holds the memory lock. Never replace an existing snapshot."""
    versions = _entries(folder, name)
    if data is None:
        return versions
    checksum = digest(data)
    if versions and versions[0].endswith(checksum):
        try:
            if read_at(folder, name + "." + versions[0]) == data:
                return versions
        except (OSError, ValueError):
            pass
    version = f"{time.time_ns()}-{checksum}"
    path = name + "." + version
    _write_new(folder, path, data)
    versions.insert(0, version)
    for old in versions[_KEEP:]:
        # Only prune our own regular snapshots with intact content. Skip damaged
        # older snapshots rather than failing the whole history refresh.
        old_path = name + "." + old
        try:
            if old.endswith(digest(read_at(folder, old_path))):
                _unlink(folder, old_path)
        except (OSError, ValueError):
            continue
    return versions[:_KEEP]


def _write_new(folder, name, data):
    if isinstance(folder, Path):
        target = folder / name
        if _is_link(folder) or _is_link(target):
            raise ValueError("Unsupported file.")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(target, flags), "wb") as out:
            try:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
            except OSError:
                try:
                    os.unlink(target)
                except OSError:
                    pass
                raise
        return
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(name, flags, mode=0o600, dir_fd=folder), "wb") as out:
        try:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        except OSError:
            os.unlink(name, dir_fd=folder)
            raise


def preserve(home, name, data):
    with directory(home, _HISTORY, create=True) as folder:
        return _save(folder, name, data)


def _comparison(before, after):
    """Collapse unchanged context and bound diff complexity for hand-written files."""
    a, b = text(before).splitlines(keepends=True), text(after).splitlines(keepends=True)
    if len(a) + len(b) > 3000:
        a, b = [text(before)], [text(after)]
    groups = SequenceMatcher(None, a, b, autojunk=False).get_grouped_opcodes(2)
    rows = []
    for group in groups:
        if rows:
            rows.append(["gap", "", ""])
        for tag, i, j, k, end in group:
            for index in range(max(j - i, end - k)):
                rows.append([tag, a[i + index] if i + index < j else "", b[k + index] if k + index < end else ""])
    return rows


def history_request(env, method, params, validate):
    name = params.get("name")
    required = {"name"}
    if method != "memory.history":
        required.add("version")
    if method == "memory.restore":
        required.update({"confirmed", "revision"})
    if name not in FILES or set(params) != required:
        raise ValueError("Choose a version of MEMORY.md or USER.md.")
    home = Path(env["HERMES_HOME"])
    try:
        with locked(home, name) as live:
            data = read_at(live, name)
            if method == "memory.history":
                versions = preserve(home, name, data)
                return {"versions": [
                    {"id": version, "saved": int(version[:19]) // 1_000_000, "current": version.endswith(digest(data))}
                    for version in versions
                ]}
            version = params["version"]
            with directory(home, _HISTORY) as folder:
                if version not in _entries(folder, name):
                    raise ValueError()
                saved = read_at(folder, name + "." + version)
                if saved is None or not version.endswith(digest(saved)):
                    raise ValueError()
    except (ValueError, OSError, ImportError):
        raise ValueError("This version is unavailable. Check the local files and refresh history.") from None
    revision = binding(home, name, data, version)
    if method == "memory.compare":
        return {"revision": revision, "rows": _comparison(data, saved), "identical": saved == data,
                "missing": data is None}
    if params["confirmed"] is not True or params["revision"] != revision or data == saved:
        raise ValueError("The memory file changed. Compare the version again before restoring.")
    # Validate limits and content in the installed Hermes environment outside the lock.
    validate(env, {"action": "validate", "name": name, "text": text(saved)})
    try:
        with locked(home, name) as live:
            if read_at(live, name) != data:
                raise ValueError()
            preserve(home, name, data)
            temp = ".omh-restore-" + secrets.token_hex(16)
            _write_new(live, temp, saved)
            try:
                if read_at(live, name) != data:
                    raise ValueError()
                if isinstance(live, Path):
                    os.replace(live / temp, live / name)
                else:
                    os.replace(temp, name, src_dir_fd=live, dst_dir_fd=live)
            finally:
                try:
                    _unlink(live, temp)
                except FileNotFoundError:
                    pass
            if read_at(live, name) != saved:
                raise ValueError()
    except (OSError, ValueError):
        raise ValueError("Restore could not be confirmed. Refresh the file and compare again.") from None
    return {"restored": True}
