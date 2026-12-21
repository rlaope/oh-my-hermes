"""Read-only local Git diff reader and pager for `/diff`.

Reads only the active session's explicitly proven workspace directory (`cwd`),
using sanitized Git environment variables, disabled fsmonitor/pager/ext-diff,
and bounded output/timeout limits. Never mutates Git state or falls back to
the TUI's own process cwd.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
import os
import re
import subprocess
import threading
import time
from typing import ClassVar, Literal

from .diff_view import (
    DIFF_ADDED,
    DIFF_CONTEXT,
    DIFF_FILE,
    DIFF_HUNK,
    DIFF_NOTE,
    DIFF_REMOVED,
    DiffLine,
    compact_file_header,
    diff_rows,
)
from .keys import CHAR, Key, Paste
from .markdown import clean_text
from .pager import Pager
from .screen import Line, Span
from .theme import Theme

DiffMode = Literal["unstaged", "staged"]
DiffStatus = Literal["ok", "clean", "unavailable"]

DIFF_TIMEOUT_SECONDS = 3.0
MAX_DIFF_BYTES = 512 * 1024
MAX_DIFF_LINES = 4000
_READ_CHUNK_BYTES = 64 * 1024

DIFF_TITLE = "working tree diff"
DIFF_KEYS = "s Staged/Unstaged  r Refresh  ↑↓ Scroll  q/Esc Close"
DIFF_KEYS_NARROW = "s Mode  r Refresh  ↑↓  q Close"
DIFF_USAGE = "Usage: /diff [unstaged|staged]"

_FILTER_CONFIG_PATTERN = r"^filter\..*\.(clean|process)$"
# A driver name safe to put in `:(attr:filter=<name>)` pathspec magic; anything else refuses (fail closed).
_FILTER_NAME_RE = re.compile(r"[A-Za-z0-9._-]+")
_DIFF_GIT_RE = re.compile(r"^diff --git a/(.+?) b/(.+)$")
_BINARY_RE = re.compile(r"^Binary files (.+?) and (.+?) differ$")


@dataclass(frozen=True)
class DiffContext:
    session_id: str
    cwd: str
    mode: DiffMode


@dataclass(frozen=True)
class DiffSnapshot:
    context: DiffContext
    generation: int
    status: DiffStatus
    read_at: float
    root: str = ""
    branch: str = ""
    lines: tuple[DiffLine, ...] = ()
    file_count: int = 0
    added: int = 0
    removed: int = 0
    clipped: bool = False
    clip_reason: str = ""
    error: str = ""


def parse_diff_arg(arg: str) -> DiffMode | None:
    """Parse `/diff [unstaged|staged]`; None when invalid."""
    text = arg.strip().lower()
    if text in ("", "unstaged"):
        return "unstaged"
    if text == "staged":
        return "staged"
    return None


def _sanitized_git_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """Copy `environ` with all `GIT_*` removed and read-only safety vars pinned."""
    base = os.environ if environ is None else environ
    env = {k: v for k, v in base.items() if not k.upper().startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_NO_LAZY_FETCH"] = "1"
    env["GIT_ATTR_NOSYSTEM"] = "1"
    env["GIT_PAGER"] = "cat"
    env["LC_ALL"] = "C"
    return env


def _short_path(path: str, home: str) -> str:
    if home and path == home:
        return "~"
    if home and path.startswith(home.rstrip("/") + "/"):
        return "~" + path[len(home.rstrip("/")) :]
    return path


def _format_age(seconds: float) -> str:
    secs = max(0, int(seconds))
    if secs < 60:
        return f"{secs}s"
    mins, rem = divmod(secs, 60)
    if mins < 60:
        return f"{mins}m{rem:02d}s" if rem else f"{mins}m"
    hours, mins = divmod(mins, 60)
    return f"{hours}h{mins:02d}m"


@dataclass(frozen=True)
class _RunResult:
    returncode: int | None
    data: bytes
    clipped: bool = False
    clip_reason: str = ""
    timed_out: bool = False
    error: str = ""


def _terminate_and_reap(proc: subprocess.Popen[bytes]) -> None:
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=0.5)
            except subprocess.SubprocessError:
                proc.kill()
                proc.wait(timeout=0.5)
    except (OSError, subprocess.SubprocessError):
        try:
            proc.kill()
            proc.wait(timeout=0.5)
        except (OSError, subprocess.SubprocessError):
            pass


def _run_git_bounded(
    argv: Sequence[str],
    *,
    cwd: str,
    env: Mapping[str, str],
    timeout_seconds: float = DIFF_TIMEOUT_SECONDS,
    max_bytes: int = MAX_DIFF_BYTES,
    max_lines: int = MAX_DIFF_LINES,
    track: Callable[[subprocess.Popen[bytes] | None], None] | None = None,
) -> _RunResult:
    """Run one Git command within the remaining snapshot budget and output caps."""
    deadline = time.monotonic() + timeout_seconds
    if timeout_seconds <= 0:
        return _RunResult(None, b"", timed_out=True, error="git timed out")
    try:
        proc = subprocess.Popen(
            list(argv),
            cwd=cwd,
            env=dict(env),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        return _RunResult(None, b"", error="git not installed")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return _RunResult(None, b"", error=f"git failed to start ({type(error).__name__})")

    if track is not None:
        track(proc)

    timed_out = threading.Event()

    def _kill_on_timeout() -> None:
        timed_out.set()
        try:
            proc.kill()
        except (OSError, subprocess.SubprocessError):
            pass

    timer = threading.Timer(max(0, deadline - time.monotonic()), _kill_on_timeout)
    timer.daemon = True
    timer.start()

    chunks: list[bytes] = []
    total_bytes = 0
    total_lines = 0
    clipped = False
    clip_reason = ""
    try:
        stdout = proc.stdout
        assert stdout is not None
        while not timed_out.is_set():
            chunk = stdout.read(_READ_CHUNK_BYTES)
            if not chunk:
                break
            remaining_bytes = max_bytes - total_bytes
            if len(chunk) > remaining_bytes:
                if remaining_bytes > 0:
                    chunks.append(chunk[:remaining_bytes])
                clipped = True
                clip_reason = f"{max_bytes // 1024} KiB"
                break
            chunk_lines = chunk.count(b"\n")
            if total_lines + chunk_lines > max_lines:
                needed = max_lines - total_lines
                pos = 0
                for _ in range(needed):
                    nxt = chunk.find(b"\n", pos)
                    if nxt == -1:
                        break
                    pos = nxt + 1
                if pos > 0:
                    chunks.append(chunk[:pos])
                clipped = True
                clip_reason = f"{max_lines} lines"
                break
            chunks.append(chunk)
            total_bytes += len(chunk)
            total_lines += chunk_lines
            if total_bytes >= max_bytes or total_lines >= max_lines:
                probe = stdout.read(1)
                if probe:
                    clipped = True
                    clip_reason = f"{max_lines} lines" if total_lines >= max_lines else f"{max_bytes // 1024} KiB"
                break
        if clipped:
            _terminate_and_reap(proc)
        else:
            try:
                proc.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.SubprocessError:
                timed_out.set()
                _terminate_and_reap(proc)
    except (OSError, ValueError, subprocess.SubprocessError):
        _terminate_and_reap(proc)
        if timed_out.is_set():
            return _RunResult(None, b"".join(chunks), timed_out=True, error="git timed out")
        return _RunResult(None, b"".join(chunks), error="git read failed")
    finally:
        timer.cancel()
        if proc.stdout is not None:
            try:
                proc.stdout.close()
            except OSError:
                pass
        if track is not None:
            track(None)

    if timed_out.is_set() or time.monotonic() >= deadline:
        return _RunResult(None, b"".join(chunks), timed_out=True, error="git timed out")

    return _RunResult(
        proc.returncode,
        b"".join(chunks),
        clipped=clipped,
        clip_reason=clip_reason,
    )


def _strip_git_prefix(path: str) -> str:
    if path.startswith(("a/", "b/")):
        return path[2:]
    return path


def parse_unified_diff(text: str) -> tuple[tuple[DiffLine, ...], int, int, int]:
    """Parse `git diff` output into `DiffLine` items without stripping code whitespace."""
    out: list[DiffLine] = []
    file_count = 0
    added = 0
    removed = 0

    current_header = ""
    header_emitted = False
    pending_old = ""
    in_hunk = False

    for raw_line in text.split("\n"):
        line = clean_text(raw_line.removesuffix("\r"))
        if line.startswith("diff --git "):
            if current_header and not header_emitted:
                out.append(DiffLine(DIFF_FILE, current_header))
            file_count += 1
            header_emitted = False
            pending_old = ""
            in_hunk = False
            match = _DIFF_GIT_RE.match(line)
            if match:
                left, right = match.group(1), match.group(2)
                current_header = left if left == right else f"{left} -> {right}"
            else:
                current_header = line.removeprefix("diff --git ").strip()
            continue

        if not in_hunk:
            if line.startswith("--- "):
                pending_old = line[4:].strip()
                continue
            if line.startswith("+++ "):
                new_side = line[4:].strip()
                if pending_old:
                    header = compact_file_header(f"{pending_old} → {new_side}")
                else:
                    header = _strip_git_prefix(new_side)
                if not header_emitted:
                    out.append(DiffLine(DIFF_FILE, header or current_header))
                    header_emitted = True
                pending_old = ""
                continue
            bin_match = _BINARY_RE.match(line)
            if bin_match:
                if not header_emitted:
                    left_b = _strip_git_prefix(bin_match.group(1).strip())
                    right_b = _strip_git_prefix(bin_match.group(2).strip())
                    hdr = right_b if left_b in ("/dev/null", right_b) else (left_b if right_b == "/dev/null" else f"{left_b} → {right_b}")
                    out.append(DiffLine(DIFF_FILE, hdr or current_header))
                    header_emitted = True
                out.append(DiffLine(DIFF_NOTE, line))
                continue
            if line.startswith(("old mode ", "new mode ", "new file mode ", "deleted file mode ")):
                if not header_emitted and current_header:
                    out.append(DiffLine(DIFF_FILE, current_header))
                    header_emitted = True
                out.append(DiffLine(DIFF_NOTE, line))
                continue
            if line.startswith("index "):
                continue

        if line.startswith("@@"):
            if not header_emitted and current_header:
                out.append(DiffLine(DIFF_FILE, current_header))
                header_emitted = True
            in_hunk = True
            out.append(DiffLine(DIFF_HUNK, line))
        elif in_hunk and line.startswith("+"):
            added += 1
            out.append(DiffLine(DIFF_ADDED, line))
        elif in_hunk and line.startswith("-"):
            removed += 1
            out.append(DiffLine(DIFF_REMOVED, line))
        elif in_hunk and line.startswith(" "):
            out.append(DiffLine(DIFF_CONTEXT, line))
        elif line.startswith("\\"):
            out.append(DiffLine(DIFF_NOTE, line))
        elif line:
            if not header_emitted and current_header:
                out.append(DiffLine(DIFF_FILE, current_header))
                header_emitted = True
            out.append(DiffLine(DIFF_NOTE, line))

    if current_header and not header_emitted:
        out.append(DiffLine(DIFF_FILE, current_header))

    return tuple(out), file_count, added, removed


def _has_effective_clean_or_process_filter(
    root: str,
    *,
    env: Mapping[str, str],
    timeout_seconds: float,
    track: Callable[[subprocess.Popen[bytes] | None], None] | None,
) -> tuple[bool, str]:
    """Check whether a configured `filter.<name>.clean`/`.process` driver is bound to a tracked path.

    A driver only runs for paths whose attributes name it (`filter=<name>`), so a driver that is merely
    configured (Git LFS installs `filter.lfs.*` globally for every repo) must not refuse a repo that never
    binds it. The binding check reads attributes only (`ls-files` pathspec magic), so no driver runs.
    """
    deadline = time.monotonic() + timeout_seconds
    res = _run_git_bounded(
        [
            "git",
            "-c",
            "core.fsmonitor=false",
            "config",
            "--get-regexp",
            _FILTER_CONFIG_PATTERN,
        ],
        cwd=root,
        env=env,
        timeout_seconds=timeout_seconds,
        max_bytes=64 * 1024,
        max_lines=512,
        track=track,
    )
    if res.clipped or res.timed_out or res.error:
        return True, res.error or "filter config check failed"
    if res.returncode == 1 and not res.data:
        return False, ""
    if res.returncode != 0:
        return True, "filter config check failed"
    names = sorted({
        key[len("filter."):].rsplit(".", 1)[0]
        for key in (line.split(" ", 1)[0] for line in res.data.decode("utf-8", errors="replace").splitlines())
        if key.startswith("filter.")
    })
    for name in names:
        if not _FILTER_NAME_RE.fullmatch(name):
            return True, "unsupported Git filter config (clean/process)"
        bound = _run_git_bounded(
            ["git", "-c", "core.fsmonitor=false", "ls-files", "-z", "--", f":(attr:filter={name})"],
            cwd=root,
            env=env,
            timeout_seconds=deadline - time.monotonic(),
            max_bytes=4096,
            max_lines=512,
            track=track,
        )
        if bound.timed_out or bound.error or bound.returncode != 0:
            return True, bound.error or "filter config check failed"
        if bound.data or bound.clipped:
            return True, "unsupported Git filter config (clean/process)"
    return False, ""


def read_git_diff(
    context: DiffContext,
    generation: int,
    *,
    environ: Mapping[str, str] | None = None,
    clock: Callable[[], float] = time.time,
    timeout_seconds: float = DIFF_TIMEOUT_SECONDS,
    max_bytes: int = MAX_DIFF_BYTES,
    max_lines: int = MAX_DIFF_LINES,
    track: Callable[[subprocess.Popen[bytes] | None], None] | None = None,
) -> DiffSnapshot:
    """Read `unstaged` or `staged` diff for `context.cwd` (never falls back to process cwd)."""
    now = clock()
    deadline = time.monotonic() + timeout_seconds

    def _remaining() -> float:
        return deadline - time.monotonic()

    cwd = context.cwd
    if not cwd or not os.path.isabs(cwd):
        return DiffSnapshot(context, generation, "unavailable", now, error="session workspace unknown")
    if not os.path.isdir(cwd):
        return DiffSnapshot(context, generation, "unavailable", now, error="workspace directory missing")

    env = _sanitized_git_env(environ)

    probe = _run_git_bounded(
        [
            "git",
            "-c",
            "core.fsmonitor=false",
            "rev-parse",
            "--show-toplevel",
            "--is-inside-work-tree",
        ],
        cwd=cwd,
        env=env,
        timeout_seconds=_remaining(),
        max_bytes=16 * 1024,
        max_lines=16,
        track=track,
    )
    if probe.timed_out or probe.error:
        return DiffSnapshot(context, generation, "unavailable", clock(), error=probe.error or "git failed")
    if probe.returncode != 0:
        return DiffSnapshot(context, generation, "unavailable", clock(), error="not a Git worktree")

    probe_lines = probe.data.split(b"\n")
    if probe.clipped or len(probe_lines) != 3 or probe_lines[1].strip() != b"true" or probe_lines[2]:
        return DiffSnapshot(context, generation, "unavailable", clock(), error="Git worktree could not be verified")
    root = os.fsdecode(probe_lines[0])
    if not os.path.isabs(root) or not os.path.isdir(root):
        return DiffSnapshot(context, generation, "unavailable", clock(), error="not a Git worktree")

    branch = ""
    sym = _run_git_bounded(
        [
            "git",
            "-c",
            "core.fsmonitor=false",
            "symbolic-ref",
            "--quiet",
            "--short",
            "HEAD",
        ],
        cwd=root,
        env=env,
        timeout_seconds=_remaining(),
        max_bytes=4096,
        max_lines=8,
        track=track,
    )
    if sym.timed_out or sym.error or sym.clipped:
        return DiffSnapshot(context, generation, "unavailable", clock(), root=clean_text(root), error=sym.error or "Git branch could not be verified")
    sha = _run_git_bounded(
        [
            "git",
            "-c",
            "core.fsmonitor=false",
            "rev-parse",
            "--short",
            "HEAD",
        ],
        cwd=root,
        env=env,
        timeout_seconds=_remaining(),
        max_bytes=4096,
        max_lines=8,
        track=track,
    )
    if sha.timed_out or sha.error or sha.clipped:
        return DiffSnapshot(context, generation, "unavailable", clock(), root=clean_text(root), error=sha.error or "Git HEAD could not be verified")
    if sha.returncode != 0:
        branch = "unborn HEAD"
    elif sym.returncode == 0 and sym.data.strip():
        branch = clean_text(sym.data.decode("utf-8", errors="replace").strip())
    elif sha.data.strip():
        branch = clean_text(sha.data.decode("utf-8", errors="replace").strip())
    if not branch:
        branch = "unborn HEAD"

    if context.mode == "unstaged":
        has_filter, filter_reason = _has_effective_clean_or_process_filter(
            root, env=env, timeout_seconds=_remaining(), track=track
        )
        if has_filter:
            return DiffSnapshot(
                context,
                generation,
                "unavailable",
                clock(),
                root=clean_text(root),
                branch=branch,
                error=filter_reason,
            )
        diff_argv = [
            "git",
            "-c",
            "core.fsmonitor=false",
            "diff",
            "--no-color",
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            "--ignore-submodules=all",
            "--",
        ]
    else:
        diff_argv = [
            "git",
            "-c",
            "core.fsmonitor=false",
            "diff",
            "--cached",
            "--no-color",
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            "--ignore-submodules=all",
            "--",
        ]

    diff_res = _run_git_bounded(
        diff_argv,
        cwd=root,
        env=env,
        timeout_seconds=_remaining(),
        max_bytes=max_bytes,
        max_lines=max_lines,
        track=track,
    )
    if diff_res.timed_out or diff_res.error:
        return DiffSnapshot(
            context,
            generation,
            "unavailable",
            clock(),
            root=clean_text(root),
            branch=branch,
            error=diff_res.error or "git failed",
        )
    if not diff_res.clipped and diff_res.returncode != 0:
        return DiffSnapshot(
            context,
            generation,
            "unavailable",
            clock(),
            root=clean_text(root),
            branch=branch,
            error="git diff failed",
        )

    raw_text = diff_res.data.decode("utf-8", errors="replace")
    if not raw_text.strip() and not diff_res.clipped:
        return DiffSnapshot(
            context,
            generation,
            "clean",
            clock(),
            root=clean_text(root),
            branch=branch,
        )

    parsed_lines, file_count, added, removed = parse_unified_diff(raw_text)
    return DiffSnapshot(
        context,
        generation,
        "ok",
        clock(),
        root=clean_text(root),
        branch=branch,
        lines=parsed_lines,
        file_count=file_count,
        added=added,
        removed=removed,
        clipped=diff_res.clipped,
        clip_reason=diff_res.clip_reason,
    )


class DiffReader:
    """Single-worker background reader for `/diff`."""

    def __init__(
        self,
        *,
        environ: Mapping[str, str] | None = None,
        clock: Callable[[], float] = time.time,
        read_fn: Callable[..., DiffSnapshot] | None = None,
    ) -> None:
        self._environ = dict(os.environ if environ is None else environ)
        self._clock = clock
        self._read_fn = read_fn or read_git_diff
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._closing = threading.Event()
        self._thread: threading.Thread | None = None
        self._open = False
        self._context: DiffContext | None = None
        self._generation = 0
        self._dirty_request = False
        self._pending: DiffSnapshot | None = None
        self._process: subprocess.Popen[bytes] | None = None
        self.on_snapshot: Callable[[], None] | None = None

    def generation(self) -> int:
        with self._lock:
            return self._generation

    def start(self, context: DiffContext, *, wake: Callable[[], None] | None = None) -> int:
        self.on_snapshot = wake
        with self._lock:
            self._open = True
            self._context = context
            self._generation += 1
            self._dirty_request = True
            self._pending = None
            gen = self._generation
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="omh-diff-reader", daemon=True)
            self._thread.start()
        self._wake.set()
        return gen

    def select(self, context: DiffContext) -> int:
        with self._lock:
            self._open = True
            self._context = context
            self._generation += 1
            self._dirty_request = True
            self._pending = None
            gen = self._generation
        self._kill_inflight()
        self._wake.set()
        return gen

    def refresh(self) -> int:
        with self._lock:
            if not self._open or self._context is None:
                return self._generation
            self._generation += 1
            self._dirty_request = True
            gen = self._generation
        self._wake.set()
        return gen

    def stop(self) -> None:
        with self._lock:
            self._open = False
            self._context = None
            self._generation += 1
            self._dirty_request = False
            self._pending = None
        self._kill_inflight()

    def close(self, timeout: float = 1.0) -> None:
        self.stop()
        self._closing.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    def take(self, expected_context: DiffContext | None = None, min_generation: int = 0) -> DiffSnapshot | None:
        with self._lock:
            snap = self._pending
            if snap is None:
                return None
            if expected_context is not None and snap.context != expected_context:
                return None
            if snap.generation < min_generation:
                return None
            self._pending = None
            return snap

    def _track_process(self, proc: subprocess.Popen[bytes] | None) -> None:
        with self._lock:
            self._process = proc
            stopping = not self._open or self._closing.is_set()
        if proc is not None and stopping:
            _terminate_and_reap(proc)

    def _kill_inflight(self) -> None:
        with self._lock:
            proc = self._process
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except (OSError, subprocess.SubprocessError):
                pass

    def _run(self) -> None:
        while not self._closing.is_set():
            with self._lock:
                if not self._open or not self._dirty_request or self._context is None:
                    ctx = None
                    gen = self._generation
                else:
                    ctx = self._context
                    gen = self._generation
                    self._dirty_request = False
            if ctx is None:
                self._wake.wait(1.0)
                self._wake.clear()
                continue
            try:
                snap = self._read_fn(ctx, gen, environ=self._environ, clock=self._clock, track=self._track_process)
            except (OSError, subprocess.SubprocessError, ValueError, UnicodeError) as error:
                snap = DiffSnapshot(ctx, gen, "unavailable", self._clock(), error=clean_text(str(error)) or "git failed")
            stored = False
            with self._lock:
                if (
                    self._open
                    and not self._closing.is_set()
                    and self._context == ctx
                    and self._generation == gen
                ):
                    self._pending = snap
                    stored = True
            if stored and self.on_snapshot is not None:
                self.on_snapshot()


def _noop_mode(_mode: DiffMode) -> None:
    pass


def _noop_refresh() -> None:
    pass


@dataclass
class DiffPager(Pager):
    FOOTER_ROWS: ClassVar[int] = 2

    lines: Sequence[Line] = field(default_factory=list)
    session_id: str = ""
    cwd: str = ""
    mode: DiffMode = "unstaged"
    home: str = ""
    clock: Callable[[], float] = time.time
    on_mode_change: Callable[[DiffMode], None] = _noop_mode
    on_refresh: Callable[[], None] = _noop_refresh

    _snapshot: DiffSnapshot | None = field(default=None, init=False, repr=False, compare=False)
    _last_valid: DiffSnapshot | None = field(default=None, init=False, repr=False, compare=False)
    _stale_error: str = field(default="", init=False, repr=False, compare=False)
    _loading: bool = field(default=True, init=False, repr=False, compare=False)
    _invalidated_reason: str = field(default="", init=False, repr=False, compare=False)
    _rendered_key: tuple[object, ...] | None = field(default=None, init=False, repr=False, compare=False)

    def current_context(self) -> DiffContext:
        return DiffContext(self.session_id, self.cwd, self.mode)

    def invalidate_workspace(self, reason: str) -> None:
        self._invalidated_reason = reason
        self._snapshot = None
        self._last_valid = None
        self._stale_error = ""
        self._loading = False
        self._rendered_key = None
        self.invalidate()

    def apply_snapshot(self, snapshot: DiffSnapshot) -> bool:
        if snapshot.context != self.current_context():
            return False
        self._invalidated_reason = ""
        self._loading = False
        if snapshot.status in ("ok", "clean"):
            self._snapshot = snapshot
            self._last_valid = snapshot
            self._stale_error = ""
        else:
            # Unavailable: keep stale only for exact same (session_id, cwd, mode) if we had a prior valid snapshot.
            if self._last_valid is not None and self._last_valid.context == snapshot.context and self._last_valid.status in ("ok", "clean"):
                self._snapshot = self._last_valid
                self._stale_error = clean_text(snapshot.error) or "refresh failed"
            else:
                self._snapshot = snapshot
                self._stale_error = ""
        self._rendered_key = None
        self.invalidate()
        return True

    def handle_key(self, event: Key | Paste, rows: int) -> bool:
        if self.search_active:
            return super().handle_key(event, rows)
        if isinstance(event, Key) and event.name == CHAR and not event.ctrl and not event.alt:
            if event.char == "s":
                if not self._invalidated_reason:
                    new_mode: DiffMode = "staged" if self.mode == "unstaged" else "unstaged"
                    self.mode = new_mode
                    self._snapshot = None
                    self._last_valid = None
                    self._stale_error = ""
                    self._loading = True
                    self.top = 0
                    self._rendered_key = None
                    self.invalidate()
                    self.on_mode_change(new_mode)
                return True
            if event.char == "r":
                if not self._invalidated_reason:
                    self._loading = True
                    self._rendered_key = None
                    self.invalidate()
                    self.on_refresh()
                return True
        return super().handle_key(event, rows)

    def _build_body(self, cols: int, theme: Theme) -> list[Line]:
        mode_label = "Unstaged" if self.mode == "unstaged" else "Staged"
        other_label = "staged" if self.mode == "unstaged" else "unstaged"
        snap = self._snapshot
        safe_cwd = clean_text(self.cwd) if self.cwd else ""

        if self._invalidated_reason:
            return [
                (Span(f" {mode_label} · {safe_cwd or 'unknown workspace'}", theme.label),),
                (Span(f" Diff unavailable · {clean_text(self._invalidated_reason)}", theme.error),),
            ]

        if self._loading and snap is None:
            loc = _short_path(safe_cwd, self.home) if safe_cwd else "unknown workspace"
            return [
                (Span(f" {mode_label} · {loc}", theme.label),),
                (Span(f" Reading {self.mode} diff…", theme.muted),),
            ]

        if snap is None:
            return [(Span(" Diff unavailable · no snapshot", theme.error),)]

        worktree = _short_path(snap.root or safe_cwd, self.home)
        branch = snap.branch or "HEAD"
        header_parts = [mode_label, worktree, branch]
        if snap.status == "ok":
            header_parts.append(f"{snap.file_count} files (+{snap.added} -{snap.removed})")
        age = _format_age(self.clock() - snap.read_at)
        header_parts.append("refreshing…" if self._loading else f"{age} ago")
        body: list[Line] = [(Span(" " + " · ".join(header_parts), theme.label),)]

        if self._stale_error:
            body.append((Span(f" Last seen · {age} ago (refresh failed: {clean_text(self._stale_error)})", theme.warn),))

        if snap.status == "unavailable":
            body.append((Span(f" Diff unavailable · {clean_text(snap.error) or 'unavailable'}", theme.error),))
            return body

        if snap.status == "clean":
            body.append((Span(f" Clean · no {self.mode} changes", theme.muted),))
            body.append((Span(f" Press s for {other_label}", theme.muted),))
            return body

        if snap.clipped:
            limit = clean_text(snap.clip_reason) or "limit"
            body.append((
                Span(
                    f" Diff clipped at {limit} · showing first {len(snap.lines)} lines",
                    theme.warn,
                ),
            ))

        body.extend(diff_rows(snap.lines, max(20, cols), theme, full=True))
        return body

    def _page(self, cols: int, rows: int, theme: Theme) -> tuple[list[Line], str]:
        age_bucket = int(self.clock() - self._snapshot.read_at) if self._snapshot is not None else -1
        key = (
            cols,
            self.mode,
            self._loading,
            self._invalidated_reason,
            self._stale_error,
            self._snapshot.generation if self._snapshot is not None else -1,
            age_bucket,
        )
        if self._rendered_key != key:
            self.lines = self._build_body(cols, theme)
            self._rendered_key = key
        return super()._page(cols, rows, theme)

    def footer(self, position: str, theme: Theme) -> list[Line]:
        mode_label = "Unstaged" if self.mode == "unstaged" else "Staged"
        snap = self._snapshot
        safe_cwd = clean_text(self.cwd) if self.cwd else ""
        where = _short_path(snap.root, self.home) if snap and snap.root else (_short_path(safe_cwd, self.home) if safe_cwd else "unknown")
        branch = f" · {snap.branch}" if snap and snap.branch else ""
        top_row: Line = (Span(f" {self.title} · {mode_label} · {where}{branch} · {position} ", theme.status),)
        keys_text = DIFF_KEYS if (self._size is None or self._size[0] >= len(DIFF_KEYS) + 4) else DIFF_KEYS_NARROW
        bot_row: Line = (Span(f" {keys_text} ", theme.status),)
        return [top_row, bot_row]
