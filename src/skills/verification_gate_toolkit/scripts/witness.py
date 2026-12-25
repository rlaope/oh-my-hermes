#!/usr/bin/env python3
"""Check whether a regression test exposes a bug before a fix. Stdlib only.

Usage: witness.py FIX_REF --cmd 'python -m unittest' [--base REF]
       [--tests PATH ...] [--expect REGEX] [--repo PATH]
       [--receipt-dir PATH] [--timeout SECONDS]

Exit 0 witnessed (base red, fix green), 1 first_run_pass (both green),
2 not_a_witness (empty run, infrastructure failure or missing symptom), 3 fix_still_red,
4 usage or setup error. Print a JSON receipt after both runs.

Only use trusted revisions and commands. The caller's command runs through
the shell with the same authority as running it directly. Detached worktrees
isolate checkout changes but provide no sandbox. OMH never runs this script.
"""

import argparse
import json
import math
import os
import re
import signal
import subprocess
import sys
from contextlib import ExitStack, suppress
from pathlib import Path, PureWindowsPath
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Thread
from time import monotonic

OUTPUT_LIMIT = 1 << 20
INFRA_OVERLAP = 256  # Covers every marker (under 64 characters) even in UTF-8.
EXPECT_TIMEOUT = 5
GIT_LIMIT = 4 << 20
BLOB_LIMIT = 8 << 20
OVERLAY_LIMIT = 32 << 20

INFRA = re.compile(
    r"ModuleNotFoundError|ImportError|Cannot find module|no tests (?:found|collected)|"
    r"SyntaxError|IndentationError|syntax error|compil(?:e|ation) (?:error|failed)|"
    r"failed to compile|compileerror|error collecting|collection errors?|errors? during collection|"
    r"failed to import test module|no module named|test suite failed to run|no tests to run|"
    r"command not found|: not found|is not recognized as an internal or external command",
    re.IGNORECASE,
)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(4, f"{self.prog}: error: {message}\n")


def kill_tree(child):
    try:
        if os.name == "posix":
            # The shell may already have exited while descendants hold the pipe.
            with suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGKILL)
        else:
            with suppress(OSError, subprocess.TimeoutExpired):
                subprocess.run(["taskkill", "/PID", str(child.pid), "/T", "/F"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=5)
    finally:
        child.kill()
        child.wait()


def capture(command, cwd, timeout, *, shell=False, limit=GIT_LIMIT):
    # Drain both pipes concurrently. Test diagnostics keep a rolling tail,
    # whereas Git data must be complete or rejected before use.
    output, errors = bytearray(), bytearray()
    failures = []
    infra = False

    def drain(stream, buffer, tail):
        nonlocal infra
        try:
            with stream:
                while chunk := stream.read(65536):
                    if not tail and len(buffer) + len(chunk) > limit:
                        raise ValueError(f"Git output exceeds {limit} byte limit")
                    if shell and not infra:
                        window = buffer[-INFRA_OVERLAP:] + chunk
                        infra = INFRA.search(window.decode(errors="replace")) is not None
                    buffer.extend(chunk)
                    if tail:
                        del buffer[:-OUTPUT_LIMIT]
        except (OSError, ValueError) as exc:
            failures.append(exc)

    completed = False
    child = subprocess.Popen(
        command, shell=shell, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT if shell else subprocess.PIPE, start_new_session=os.name == "posix",
    )
    try:
        deadline = monotonic() + timeout
        readers = [Thread(target=drain, args=(child.stdout, output, shell), daemon=True)]
        if child.stderr is not None:
            readers.append(Thread(target=drain, args=(child.stderr, errors, True), daemon=True))
        for reader in readers:
            reader.start()
        for reader in readers:
            reader.join(max(0, deadline - monotonic()))
            if reader.is_alive():
                raise subprocess.TimeoutExpired(command, timeout)
            if failures:
                raise failures[0]
        code = child.wait(timeout=max(0, deadline - monotonic()))
        completed = True
        return code, bytes(output), bytes(errors), infra
    finally:
        if not completed:
            kill_tree(child)


def git(repo, argv, limit=GIT_LIMIT):
    code, output, errors, _ = capture(argv, repo, 60, limit=limit)
    if code:
        raise ValueError(errors.decode(errors="replace").strip() or "git failed")
    return output


def resolve(repo, ref):
    return git(repo, ["git", "-c", "core.fsmonitor=false", "rev-parse", "--verify",
                      "--end-of-options", ref + "^{commit}"]).decode().strip()


def looks_like_test(path):
    return (
        bool({"tests", "__tests__"}.intersection(path.parts[:-1]))
        or path.match("test_*.py") or path.match("*_test.py")
        or ".test." in path.name or ".spec." in path.name
    )


def test_paths(repo, base, fix, explicit):
    changed = git(repo, ["git", "-c", "core.fsmonitor=false", "diff", "--no-renames",
                         "--diff-filter=AM", "--name-only", "-z", base, fix, "--"])
    paths = {Path(os.fsdecode(name)) for name in changed.split(b"\0") if name}
    selected = {path for path in paths if looks_like_test(path)}
    selected.update(map(Path, explicit))
    if not selected:
        raise ValueError("no changed tests found, supply --tests")
    for path in selected:
        win = PureWindowsPath(path)
        if (not path.parts or path.is_absolute() or win.anchor or ".." in path.parts or ".." in win.parts
                or any(part.lower() == ".git" for part in win.parts)):
            raise ValueError(f"unsafe test path: {path}")
        entry = git(repo, ["git", "-c", "core.fsmonitor=false", "--literal-pathspecs",
                           "ls-tree", "-z", "--full-tree", fix, "--", path.as_posix()])
        if not entry.startswith((b"100644 blob ", b"100755 blob ")):
            raise ValueError(f"expected a regular file at the fix: {path}")
    return sorted(selected)


def overlay(repo, root, fix, paths):
    remaining = OVERLAY_LIMIT
    for path in paths:
        target = root
        for part in path.parts:
            target /= part
            if target.is_symlink() or target.resolve().parent != target.parent:
                raise ValueError(f"unsafe worktree path: {path}")
        target.parent.mkdir(parents=True, exist_ok=True)
        data = git(repo, ["git", "-c", "core.fsmonitor=false", "show", f"{fix}:{path.as_posix()}"],
                   limit=min(BLOB_LIMIT, remaining))
        remaining -= len(data)
        target.write_bytes(data)


def empty_run_reason(output):
    # Python 3.11 can exit zero with an empty suite. A suite with only skips
    # also exits zero. Read the runner's final summary, not quoted diagnostics.
    tail = re.sub(r"\x1b\[[0-9;]*m", "", output).rstrip()
    summary = re.search(
        r"^Ran ([0-9]+) tests? in [0-9.]+s\r?\n\r?\n"
        r"(?:OK(?: \(skipped=([0-9]+)\))?|NO TESTS RAN|FAILED(?: \([^\r\n]+\))?)\Z",
        tail, re.MULTILINE,
    )
    if summary:
        total, skipped = summary.groups()
        if total == "0":
            return "no_tests_ran"
        if int(skipped or 0) >= int(total):  # more when a whole class was skipped: that adds a skip and no test
            return "all_tests_skipped"
    # pytest's terse summary and its default banner carry the same counts.
    last = tail.rsplit("\n", 1)[-1].strip("= ")
    if re.fullmatch(r"no tests ran(?: in [0-9.]+s)?", last, re.IGNORECASE):
        return "no_tests_ran"
    if re.fullmatch(r"[0-9]+ skipped(?:, [0-9]+ warnings?)? in [0-9.]+s", last):
        return "all_tests_skipped"
    return None


def run_test(cmd, cwd, timeout):
    try:
        code, output, _, infra = capture(cmd, cwd, timeout, shell=True)
    except subprocess.TimeoutExpired:
        return 124, "", "timeout", False
    text = output.decode(errors="replace")
    return code, text, empty_run_reason(text), infra


def check_directory(directory):
    for component in (*reversed(directory.parents), directory):
        if component.is_symlink():
            raise ValueError(f"receipt directory contains a symlink: {component}")


def matches_expect(expect, output):
    if os.name != "posix":
        return expect.search(output) is not None

    def expired(signum, frame):
        raise ValueError(f"--expect regex timed out after {EXPECT_TIMEOUT} seconds")

    previous = signal.signal(signal.SIGALRM, expired)
    try:
        signal.alarm(EXPECT_TIMEOUT)
        return expect.search(output) is not None
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def verdict(before, after, expect):
    code, output, reason, infra = before
    if after[0] and after[2] != "no_tests_ran":  # from Python 3.12 on, such a run ends with 5
        return "fix_still_red", 3
    if reason or after[2]:
        return "not_a_witness", 2
    if code == 0:
        return "first_run_pass", 1
    if code in (126, 127) or infra or (expect and not matches_expect(expect, output)):
        return "not_a_witness", 2
    return "witnessed", 0


def check(args):
    repo = args.repo
    expect = re.compile(args.expect) if args.expect is not None else None
    fix = resolve(repo, args.fix_ref)
    base = resolve(repo, args.base if args.base is not None else fix + "^")
    paths = test_paths(repo, base, fix, args.tests)
    directory = args.receipt_dir
    if directory is None:
        common = git(repo, ["git", "-c", "core.fsmonitor=false", "rev-parse",
                            "--path-format=absolute", "--git-common-dir"])
        directory = Path(os.fsdecode(common.rstrip(b"\n"))) / "omh-witness"

    directory = directory.absolute()
    check_directory(directory)
    with ExitStack() as stack:
        temp = Path(stack.enter_context(TemporaryDirectory())).resolve()
        for label, sha in (("base", base), ("fix", fix)):
            tree = str(temp / label)
            git(repo, ["git", "-c", "core.fsmonitor=false", "worktree", "add", "--detach", tree, sha])
            stack.callback(git, repo, ["git", "-c", "core.fsmonitor=false", "worktree", "remove",
                                       "--force", tree])
        overlay(repo, temp / "base", fix, paths)
        before = run_test(args.cmd, temp / "base", args.timeout)
        after = run_test(args.cmd, temp / "fix", args.timeout)
        result, status = verdict(before, after, expect)
        receipt = {
            "schema": "regression_witness/v1", "cmd": args.cmd, "base": base, "fix": fix,
            "test_files": [p.as_posix() for p in paths], "expect": args.expect,
            "base_exit": before[0], "fix_exit": after[0], "verdict": result,
        }
        for label, run in (("base", before), ("fix", after)):
            if run[2]:
                receipt[label + "_reason"] = run[2]
        payload = json.dumps(receipt, sort_keys=True) + "\n"
        check_directory(directory)
        directory.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=directory, delete=False) as stream:
            staged = Path(stream.name)
            stack.callback(staged.unlink, missing_ok=True)
            stream.write(payload.encode("utf-8"))
        staged.replace(directory / f"{fix}.json")
        print(payload, end="")
        print(f"{result}: base exit {before[0]}, fix exit {after[0]}", file=sys.stderr)
        return status


def main():
    parser = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("fix_ref")
    parser.add_argument("--cmd", required=True)
    parser.add_argument("--base")
    parser.add_argument("--tests", nargs="+", default=[])
    parser.add_argument("--expect")
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--receipt-dir", type=Path)
    parser.add_argument("--timeout", type=float, default=600)
    args = parser.parse_args()
    if not args.cmd.strip() or not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("supply a nonempty command and a positive finite timeout")
    try:
        return check(args)
    except (OSError, ValueError, re.error, subprocess.TimeoutExpired) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
