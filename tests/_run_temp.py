"""One private temp directory per test run, removed however the run ends.

Importing this module points `TMPDIR`/`TEMP`/`TMP` and `tempfile.tempdir` at a
fresh directory, so every `mkdtemp`, `TemporaryDirectory` and child process of
the run lands inside it, and no test has to remember its own cleanup. It also
sets `HERMES_DISABLE_LAZY_INSTALLS`: without it, a test that imports Hermes with
a throwaway `HERMES_HOME` installs a whole runtime (about 0.65 GiB) into it.

A small watcher creates the directory and removes only that directory when
this interpreter exits. It never sweeps the system temp directory. It unlocks
read-only directories first, without following links.
"""

from __future__ import annotations

import atexit
import os
from pathlib import Path
import subprocess
import sys
import tempfile

_OWNER_ENV = "OMH_TEST_RUN_TMP"
_WATCHER = (
    "import os, shutil, sys, tempfile, time\n"
    "path = tempfile.mkdtemp(prefix='omh-r-', dir=sys.argv[1])\n"
    "try:\n"
    "    print(path, flush=True)\n"
    "    sys.stdin.buffer.read(1)\n"  # EOF at exit or when the owner is killed
    "except BrokenPipeError:\n"
    "    pass\n"  # the parent died before receiving the directory name
    "def open_dir(name, parent):\n"
    "    flags = os.O_DIRECTORY | os.O_NOFOLLOW\n"
    "    try:\n"
    "        return os.open(name, os.O_RDONLY | flags, dir_fd=parent)\n"
    "    except PermissionError:\n"
    "        if hasattr(os, 'O_PATH'):\n"
    "            fd = os.open(name, os.O_PATH | flags, dir_fd=parent)\n"
    "            try:\n"
    "                os.chmod(f'/proc/self/fd/{fd}', 0o700)\n"
    "                return os.open(f'/proc/self/fd/{fd}', os.O_RDONLY | os.O_DIRECTORY)\n"
    "            finally:\n"
    "                os.close(fd)\n"
    "        os.chmod(name, 0o700, dir_fd=parent, follow_symlinks=False)\n"
    "        return os.open(name, os.O_RDONLY | flags, dir_fd=parent)\n"
    "def unlock_dir(name, parent=None):\n"
    "    fd = open_dir(name, parent)\n"
    "    try:\n"
    "        os.fchmod(fd, 0o700)\n"
    "        for child in os.listdir(fd):\n"
    "            try:\n"
    "                unlock_dir(child, fd)\n"
    "            except OSError:\n"
    "                pass\n"
    "    finally:\n"
    "        os.close(fd)\n"
    "def unlock():\n"
    "    if os.name != 'nt':\n"
    "        try:\n"
    "            unlock_dir(path)\n"
    "        except OSError:\n"
    "            pass\n"
    "        return\n"
    "    is_junction = getattr(os.path, 'isjunction', lambda _: False)\n"
    "    for root, dirs, files in os.walk(path):\n"
    "        dirs[:] = [name for name in dirs if not is_junction(os.path.join(root, name))]\n"
    "        for name in dirs + files:\n"
    "            child = os.path.join(root, name)\n"
    "            try:\n"
    "                if not os.path.islink(child):\n"
    "                    os.chmod(child, 0o700)\n"
    "            except OSError:\n"
    "                pass\n"
    "for _ in range(20):\n"
    "    unlock()\n"
    "    shutil.rmtree(path, ignore_errors=True)\n"
    "    if not os.path.exists(path):\n"
    "        break\n"
    "    time.sleep(0.05)\n"
)


def _under_owner(path: Path, owner: str) -> bool:
    try:
        owner_path = Path(owner).resolve()
        return owner_path.is_dir() and path.resolve().is_relative_to(owner_path)
    except (OSError, ValueError):
        return False


def _activate() -> None:
    os.environ["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
    system_temp = Path(tempfile.gettempdir()).resolve()
    owner = os.environ.get(_OWNER_ENV)
    if owner and _under_owner(system_temp, owner):
        for name in ("TMPDIR", "TEMP", "TMP"):
            os.environ[name] = str(system_temp)
        tempfile.tempdir = str(system_temp)
        return  # a child of a run that already owns, and will remove, this directory

    # Create the run root directly under the selected temp directory. A short
    # prefix also leaves room for Unix socket paths on macOS.
    # Its own group, so the Ctrl-C or group kill that stops the run spares it.
    isolate = (
        {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
        if os.name == "nt"
        else {"start_new_session": True}
    )
    watcher = subprocess.Popen(
        [sys.executable, "-I", "-X", "utf8", "-c", _WATCHER, str(system_temp)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
        **isolate,
    )
    owner_pid = os.getpid()
    assert watcher.stdin is not None
    if hasattr(os, "register_at_fork"):
        # The lease belongs to this process, not to a surviving fork-only child.
        os.register_at_fork(after_in_child=watcher.stdin.close)

    def remove() -> None:
        if os.getpid() != owner_pid:
            return  # a forked child exiting must not remove its parent's directory
        watcher.stdin.close()
        try:
            watcher.wait(timeout=30)
        except subprocess.TimeoutExpired:
            pass  # a very large directory; the watcher finishes on its own

    atexit.register(remove)
    assert watcher.stdout is not None
    with watcher.stdout:
        announcement = watcher.stdout.readline()
    if not announcement:
        raise RuntimeError("test temp watcher did not create a run directory")
    run_dir = announcement.decode("utf-8").rstrip("\r\n")
    for name in ("TMPDIR", "TEMP", "TMP", _OWNER_ENV):
        os.environ[name] = run_dir
    tempfile.tempdir = run_dir


# `_run_temp` and `tests._run_temp` are two module objects in one interpreter.
if not getattr(sys, "_omh_test_run_temp", False):
    sys._omh_test_run_temp = True
    _activate()
