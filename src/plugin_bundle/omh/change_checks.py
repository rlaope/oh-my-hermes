"""Feedback for code edits, including single-query runs without a graph.

Only inspect results the host already delivered. Keep bounded path and
module-name hints, never file bodies or the person's request. A possible
import is a lead, and a passing runner cannot prove requirement coverage.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import json
from pathlib import PurePosixPath
import re
from threading import Lock

from .consistency_trigger import is_readonly_shell_command
from .reference_regions import executable_routing_text
from .test_run_evidence import note_code_edit, note_possible_edit, observe_test_run, reset_test_run_evidence, test_run_status

_BUILD = re.compile(r"\b(?:add|implement|introduce|extend|support|build|create|enable)\b|구현|추가|지원해|만들", re.I)
_SKIP = re.compile(r"\b(?:do not|don't|skip|without|no) (?:run(?:ning)? )?(?:any )?(?:tests?|testing)\b|테스트\s*(?:생략|금지|하지)", re.I)
_REQUIREMENTS = (
    (r"\b(?:limits?|minimum|maximum|range|inclusive|exclusive|offset|page|empty)\b|범위|경계|한도", "at and beyond the limit"),
    (r"\b(?:default|optional|fallback|omit|missing)\b|기본값|생략", "omitted versus explicit values"),
    (r"\b(?:cancel|close|timeout|retry|async|stream|cleanup|rollback)\w*\b|취소|정리|재시도", "interruption and cleanup"),
    (r"\b(?:invalid|reject|error|throw|malformed)\w*\b|오류|예외", "invalid input and error propagation"),
)
_RUNNERS = {
    ".py": "pytest or unittest", ".ts": "Jest/Vitest and typecheck", ".tsx": "Jest/Vitest and typecheck",
    ".js": "Jest/Vitest", ".jsx": "Jest/Vitest", ".go": "go test", ".rs": "cargo test",
}
_IMPORT = re.compile(
    r"""(?m)\b(?:from|import|require\(|use|mod)\s*['"]?([\w./:-]{1,128})"""
)
_TEST = re.compile(r"(?:^|/)(?:__tests__|tests?)/|(?:^|/)test_|(?:_test|\.test|\.spec)\.")
_SAFE = re.compile(r"[\w-][\w./-]{0,119}")


@dataclass
class _Turn:
    turn: str
    feature: bool
    cases: str
    reads: dict[str, set[str]] = field(default_factory=dict)
    advised: bool = False
    edited: bool = False
    tests_changed: bool = False
    shell_advised: bool = False


_lock = Lock()
_turns: OrderedDict[str, _Turn] = OrderedDict()


def start(session: str, turn: str, request: str) -> None:
    if not session:
        return
    text = executable_routing_text(request[:16384])
    with _lock:
        _turns.pop(session, None)
        reset_test_run_evidence(session)
        if not text.strip() or _SKIP.search(text):
            return
        cases = [label for pattern, label in _REQUIREMENTS if re.search(pattern, text, re.I)]
        _turns[session] = _Turn(turn, bool(_BUILD.search(text)), ", ".join(cases) or "boundary, error and cleanup paths")
        if len(_turns) > 128:
            _turns.popitem(last=False)


def _index_read(state: _Turn, path: object, result: dict) -> None:
    if not isinstance(path, str) or not _SAFE.fullmatch(path) or ".." in path.split("/") or len(state.reads) >= 48:
        return
    content = result.get("content")
    if not isinstance(content, str) or not content or PurePosixPath(path).suffix not in _RUNNERS:
        return
    names = set()
    for match in _IMPORT.finditer(content[:32768]):
        name = match[1].removesuffix(".js").strip("./")
        names.update(re.split(r"[./:]+", name))
        if len(names) >= 64:
            break
    state.reads[path] = names


def _edit_note(state: _Turn, paths: list[str]) -> str:
    state.edited = True
    state.tests_changed |= any(_TEST.search(path) for path in paths)
    if state.advised:
        return ""
    sources = [PurePosixPath(p) for p in paths if not _TEST.search(p)]
    if not sources:
        return ""
    parts = []
    stems = {p.stem for p in sources}
    hits = []
    for path, names in state.reads.items():
        candidate = PurePosixPath(path)
        if candidate.stem in stems and not _TEST.search(path):
            continue
        related_test = _TEST.search(path) and any(
            stem in candidate.name.split(".") or candidate.stem in (f"test_{stem}", f"{stem}_test")
            for stem in stems
        )
        if names & stems or related_test:
            hits.append(path)
    if hits:
        hits.sort(key=lambda p: (not _TEST.search(p), p))
        parts.append("Possible impact among files already read (partial, verify independently): " + ", ".join(hits[:3]))
    if state.feature:
        runners = list(dict.fromkeys(_RUNNERS[p.suffix] for p in sources if p.suffix in _RUNNERS))
        parts.append("Map each requirement to a public behavior check. Include " + state.cases +
                     " and an unchanged control. Use the project's " + (" / ".join(runners[:3]) or "test suite") +
                     " where available. Inspect the runner's own exit status.")
    state.advised = bool(parts)
    return "\n".join(parts)


def observe(session: str, turn: str, tool: str, args: object, raw: object, status: object,
            suffixes: frozenset[str]) -> str:
    """Observe raw host results before any presentation or compaction."""
    if not session or not isinstance(args, dict):
        return ""
    with _lock:
        state = _turns.get(session)
        if state is None or (turn and state.turn and turn != state.turn):
            return ""
        if not state.turn:
            state.turn = turn
        key = state.turn or "current"
        if tool in ("terminal", "execute_code"):
            if not observe_test_run(session, key, tool, args, raw) and not is_readonly_shell_command(tool, args):
                # An opaque command could modify a previous edit. It does not prove a mutation.
                note_possible_edit(session, key)
            return ""
        if tool not in ("patch", "write_file", "read_file", "omh_gather_evidence") or status in ("blocked", "error", "failed"):
            return ""
        if isinstance(raw, str) and len(raw) <= 524288:
            try:
                raw = json.loads(raw)
            except (ValueError, RecursionError):
                return ""
        if not isinstance(raw, dict) or raw.get("error") or raw.get("no_change") or raw.get("success") is False:
            return ""
        if tool == "omh_gather_evidence":
            rows = raw.get("results")
            if raw.get("schema_version") == "omh_evidence_probe/v1" and isinstance(rows, list):
                for row in rows[:8]:
                    if isinstance(row, dict) and row.get("evidence_type") == "observed_local_command":
                        observe_test_run(session, key, "terminal",
                                         {"command": row.get("command"), "workdir": raw.get("workdir")},
                                         {**row, "output": row.get("output_tail", "")})
            return ""
        if tool == "read_file":
            _index_read(state, args.get("path"), raw)
            return ""
        paths = [p for field_name in ("files_modified", "files_created", "files_deleted")
                 if isinstance(items := raw.get(field_name), list) for p in items[:64] if isinstance(p, str)]
        if not paths and (raw.get("success") is True or (tool == "write_file" and type(raw.get("bytes_written")) is int)):
            if isinstance(path := args.get("path"), str):
                paths.append(path)
        paths = [p for p in paths if PurePosixPath(p).suffix.lower() in suffixes]
        if not paths:
            return ""
        note_code_edit(session, key)
        return _edit_note(state, paths)


def shell_edit(session: str, turn: object, paths: tuple[str, ...]) -> str:
    """Use the host's existing workspace comparison for Python shell-only edits."""
    with _lock:
        state = _turns.get(session)
        if not state or (state.turn and turn and turn != state.turn):
            return ""
        note_code_edit(session, state.turn or "current")
        note = _edit_note(state, list(paths[:64]))
        if state.shell_advised:
            return note
        state.shell_advised = True
        # Hermes does not call pre_verify for a shell-only turn.
        check = ("A command changed source files. Run relevant tests on the new contents where permitted "
                 "and inspect the runner exit. Earlier results may be stale.")
        return "\n".join(filter(None, (note, check)))


def coverage_note(session: str) -> str:
    with _lock:
        state = _turns.get(session)
        if not state or not state.edited or not state.feature or not state.advised:
            return ""
        if state.tests_changed and test_run_status(session) == "passed":
            return ""
        return ("Check each requested public behavior against specific tests, including " + state.cases +
                " and an unchanged control. Add or run missing cases where permitted and identify unverified cases.")
