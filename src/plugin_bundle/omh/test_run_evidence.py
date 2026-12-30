"""Bounded, in-memory observations of tests, never execution or proof of coverage.

Only hashes and verdicts survive observation. Exit zero from a shell pipeline is
not the test runner's exit status. Missing, partial and ambiguous results cannot
establish a pass or a pre-edit baseline. Callers report only observed code edits.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import hashlib
import json
import re
import shlex
from threading import RLock

_MAX_TURNS = 128
_MAX_CHECKS = 32
_MAX_OUTPUT = 131072
_LOCK = RLock()


@dataclass
class _Check:
    revision: int
    verdict: str
    failures: frozenset[str]


@dataclass
class _Turn:
    revision: int = 0
    notified: bool = False
    checks: OrderedDict[str, _Check] = field(default_factory=OrderedDict)
    baselines: dict[str, frozenset[str]] = field(default_factory=dict)


_TURNS: OrderedDict[tuple[str, str], _Turn] = OrderedDict()
_FAIL = re.compile(
    r"(?im)^(?:FAIL(?:ED)?(?:\s|:)|--- FAIL:|test result: FAILED|"
    r"error\[|panic:)|\b[1-9]\d* (?:failed|failures|errors)\b|"
    r"(?:Failures|Errors):\s*[1-9]|Tests?:.*\b[1-9]\d* failed"
)
_PASS = re.compile(
    r"(?im)(?:\b[1-9]\d* passed\b|^OK(?:\s|$)|^ok\s+\S|"
    r"test result: ok\. [1-9]\d* passed|Tests?:.*\b[1-9]\d* passed|"
    r"100% tests passed|Tests run:\s*[1-9]\d*,\s*Failures: 0,\s*Errors: 0)"
)
_ID = re.compile(r"(?m)^(?:FAILED[ \t]+[^\n]+|FAIL:\s+[^\n]+|ERROR:\s+[^\n]+|--- FAIL:\s+\S+|[ \t]*×[ \t]+[^\n]+)")


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode('utf-8', errors='replace')).hexdigest()


def _key(session_id: str, turn_id: str) -> tuple[str, str] | None:
    if not isinstance(session_id, str) or not session_id:
        return None
    if turn_id:
        return (session_id, str(turn_id))
    return next((key for key in reversed(_TURNS) if key[0] == session_id), None)


def _state(session_id: str, turn_id: str) -> _Turn | None:
    key = _key(session_id, turn_id)
    if key is None:
        return None
    if key not in _TURNS:
        _TURNS[key] = _Turn()
        while len(_TURNS) > _MAX_TURNS:
            _TURNS.popitem(last=False)
    _TURNS.move_to_end(key)
    return _TURNS[key]


def note_code_edit(session_id: str, turn_id: str) -> None:
    """Mark a successful code mutation, not an attempted edit or a read."""
    with _LOCK:
        state = _state(session_id, turn_id)
        if state is not None:
            state.revision += 1


def note_possible_edit(session_id: str, turn_id: str) -> None:
    """Invalidate evidence after an opaque action, without arming read-only turns."""
    with _LOCK:
        state = _TURNS.get(_key(session_id, turn_id))
        if state is not None and state.revision and state.checks:
            state.revision += 1
            state.baselines.clear()


def _test_command(command: str) -> bool:
    """Recognize executable runner positions, not quoted mentions in reads."""
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=';&|')
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return False
    segments: list[list[str]] = [[]]
    for token in tokens:
        if token in (';', '&&', '||', '|', '&'):
            segments.append([])
        else:
            segments[-1].append(token)
    for words in segments:
        while words and (re.match(r'^[A-Za-z_][A-Za-z_0-9]*=', words[0]) or words[0] == 'env'):
            words = words[1:]
        if words[:2] in (['uv', 'run'], ['poetry', 'run'], ['pipenv', 'run']):
            words = words[2:]
        if not words:
            continue
        runner = words[0].rsplit('/', 1)[-1]
        rest = words[1:]
        if runner in ('pytest', 'pytest-3', 'jest', 'vitest', 'ctest'):
            return True
        if runner in ('npx', 'pnpm', 'bun') and rest and rest[0] in ('jest', 'vitest'):
            return True
        if re.fullmatch(r'python(?:[23](?:\.\d+)?)?', runner) and rest[:2] in (['-m', 'pytest'], ['-m', 'unittest']):
            return True
        if runner in ('go', 'cargo', 'dotnet', 'bun', 'npm', 'pnpm', 'yarn') and rest[:1] == ['test']:
            return True
        if runner in ('npm', 'pnpm', 'yarn') and rest[:2] == ['run', 'test']:
            return True
        if runner in ('mvn', 'gradle', 'gradlew') and 'test' in rest:
            return True
    return False


def _direct_status(command: str) -> bool:
    """Only a direct runner, optionally after changing directory, owns the observed exit."""
    if re.search(r"[|;\n`]|\$\(|(?<!&)&(?!&)", command):
        return False
    parts = command.split("&&")
    return (len(parts) == 1 or (len(parts) == 2 and bool(re.fullmatch(r"\s*cd\s+[^&]+", parts[0]))
                                and _test_command(parts[1])))


def observe_test_run(session_id: str, turn_id: str, tool_name: str, args: object, result: object) -> bool:
    """Observe a terminal response without retaining its command or output."""
    if tool_name not in ('terminal', 'exec_command', 'execute_code') or not isinstance(args, dict):
        return False
    command = args.get('command', args.get('cmd', ''))
    if not isinstance(command, str) or len(command) > 16384 or not _test_command(command):
        return False
    oversized = isinstance(result, str) and len(result) > _MAX_OUTPUT * 2
    if oversized:
        result = {'output': '', 'truncated': True}
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except (ValueError, RecursionError):
            result = {'output': result}
    if not isinstance(result, dict):
        result = {}
    output = result.get('output', result.get('stdout', ''))
    stderr = result.get('stderr', '')
    if not isinstance(output, str) or not isinstance(stderr, str):
        output, stderr = '', ''
    partial = len(output) + len(stderr) > _MAX_OUTPUT or any(
        result.get(key) for key in ('truncated', 'output_truncated', 'timed_out', 'timeout', 'session_id')
    )
    output = (output[:_MAX_OUTPUT] + '\n' + stderr[:_MAX_OUTPUT])[:_MAX_OUTPUT]
    partial = partial or bool(re.search(r'(?i)output (?:was )?truncated|\[[^\]\n]{0,100}truncated[^\]\n]{0,100}\]', output))
    failed = bool(_FAIL.search(output))
    ran = re.search(r'Ran (\d+) tests?', output)
    skipped = re.search(r'OK \(skipped=(\d+)\)', output)
    all_skipped = bool(ran and skipped and ran[1] == skipped[1])
    code = result.get('exit_code', result.get('returncode'))
    verdict = 'unknown'
    if failed or (isinstance(code, int) and not isinstance(code, bool) and code != 0):
        verdict = 'failed'
    elif code == 0 and not isinstance(code, bool) and not partial and _PASS.search(output):
        # Shell status can be that of tail, tee, grep, or a later command.
        if not all_skipped and _direct_status(command) and not re.search(
            r'(?i)Ran 0 tests|no tests (?:ran|found|to run)|no test files|out of 0|collected 0 items|0 tests collected', output
        ):
            verdict = 'passed'
    failure_lines = _ID.findall(output)
    failures = (
        frozenset(_digest(line.strip()) for line in failure_lines)
        if not partial and len(failure_lines) <= 64 else frozenset()
    )
    check_id = _digest(command + '\0' + str(args.get('cwd', args.get('workdir', ''))))
    with _LOCK:
        state = _state(session_id, turn_id)
        if state is None:
            return False
        state.checks[check_id] = _Check(state.revision, verdict, failures)
        state.checks.move_to_end(check_id)
        if state.revision == 0:
            if verdict == 'failed' and failures:
                state.baselines[check_id] = failures
            else:
                state.baselines.pop(check_id, None)
        while len(state.checks) > _MAX_CHECKS:
            evicted, _ = state.checks.popitem(last=False)
            state.baselines.pop(evicted, None)

    return True


def test_run_status(session_id: str, turn_id: str = '') -> str:
    """Summarize observed checks after the latest edit, never claim coverage."""
    with _LOCK:
        state = _TURNS.get(_key(session_id, turn_id))
        if state is None or not state.checks:
            return 'missing'
        checks = list(state.checks.values())
        current = [check for check in checks if check.revision == state.revision]
        if any(check.verdict == 'failed' for check in current):
            return 'failed'
        if not current or any(check.revision != state.revision for check in checks):
            return 'stale'
        if any(check.verdict != 'passed' for check in current):
            return 'unknown'
        return 'passed'


def test_run_verification_note(session_id: str, turn_id: str = '') -> str:
    """One actionable nudge per edited turn, even across repeated stop attempts."""
    with _LOCK:
        state = _TURNS.get(_key(session_id, turn_id))
        if state is None or not state.revision or state.notified:
            return ''
        status = test_run_status(session_id, turn_id)
        if status == 'passed':
            return ''
        state.notified = True
        matching = any(
            check.revision == state.revision and check.verdict == 'failed' and check.failures
            and check.failures == state.baselines.get(key)
            for key, check in state.checks.items()
        )
        baseline = (
            ' The same reported failure detail was observed before edits for the same command; this does not establish an unchanged cause and is still a failed check.'
            if matching else
            ' Do not call failures pre-existing without an observed matching pre-edit baseline.'
        )
        return (
            f'Test evidence is {status} after code edits. Run relevant tests against the latest changes '
            'and inspect the actual runner exit status and complete summary. A pipeline or tail can hide '
            'failure. Fix failures or report the concrete verification limitation before completing.' + baseline
        )


def reset_test_run_evidence(session_id: str | None = None) -> None:
    with _LOCK:
        if session_id is None:
            _TURNS.clear()
        else:
            for key in list(_TURNS):
                if key[0] == session_id:
                    del _TURNS[key]
