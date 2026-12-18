"""Profile-scoped observations for the current Hermes chat, kept in process only.

Never retain prompts or consume a stream. A server-reported model is a label, not
proof of a particular deployment. A passing test run does not establish that
the changed paths were covered or that a delegated executor verified its work.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass, replace
import json
from pathlib import Path
import re
import threading
from typing import Any

from . import local_change_scope, local_deliverable, local_references, local_regression, runtime_paths
from .host_observation import PLUGIN_HOST_SENSITIVE_PATTERNS, host_session_id
from .local_edit_guard import EditGuard
from .local_long_horizon import MAX_SESSIONS, claims_completion

_MODEL_ID = re.compile(r"[A-Za-z0-9][\w.+:-]*(?:/[\w.+:-]+)*", re.ASCII)
_TEST_COMMAND = re.compile(
    r"^(?:PYTHONPATH=[\w./:-]+\s+)?(?:uv\s+run\s+)?"
    r"(?:(?:python[0-9.]*\s+-m\s+)?(?P<python_runner>pytest|unittest)|cargo\s+test|"
    r"(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?test|vitest|jest|go\s+test)(?:\s|$)"
)
# Only direct runner invocations with a positive count can yield a pass.
_RUN_PASSED = re.compile(
    r"^(?:[= ]*|Tests:\s*|test result: ok\. )"
    r"[1-9]\d* passed(?:[,;]|\s+in\s+\d|[= ]*$)", re.MULTILINE,
)
_UNITTEST_OK = re.compile(
    r"^Ran ([1-9]\d{0,8}) tests? in [^\n]*\n\s*OK(?: \(skipped=(\d{1,9})\))?\s*\Z", re.MULTILINE,
)
_RUN_FAILED = re.compile(r"^FAILED\b|^FAIL\b|\b[1-9]\d* (?:failed|errors?)\b", re.MULTILINE | re.I)
_FILE_TOOLS = {"read_file", "write_file", "patch", "lsp_rename"}
_Key = tuple[Path, str]


@dataclass
class _Observation:
    api_request_id: str
    requested_model: str | None
    configured_context_tokens: int | None
    detected_local: bool
    response_status: str = "not_observed"
    reported_model: str | None = None
    reported_context_tokens: int | None = None
    last_successful_file_tool: str | None = None
    last_edit_tool: str | None = None
    last_edit_requested_model: str | None = None
    last_edit_reported_model: str | None = None
    post_edit_test: str = "no_edit_observed"


_lock = threading.Lock()
_sessions: OrderedDict[_Key, _Observation] = OrderedDict()


@dataclass
class _Turn:
    deliverable: local_deliverable.Deliverable | None
    limits: local_change_scope.Scope | None
    guard: EditGuard | None = None
    edited: bool = False
    checked: bool = False
    findings: tuple[str, ...] = ()
    path_count: int = 0
    edited_after_check: bool = False


# The host supplies the request before it resolves the provider. Keep only
# bounded, explicit obligations across the first stop and its correction.
_turns: OrderedDict[_Key, _Turn] = OrderedDict()
_TEST_CLAIM = re.compile(
    r"\b(?:tests?|checks?) (?:are |now |all |have )*(?:pass(?:ed|ing)?|green)\b|"
    r"\b[1-9]\d* tests? passed\b|테스트(?:를|가|는)?\s*(?:모두\s*)?통과", re.I,
)
_UNCERTAIN = re.compile(
    r"\b(?:if|whether|not|cannot|couldn.t|unverified|didn.t|unable|fail(?:ed|ing)?)\b|"
    r"실패|미확인|아직|못했|않았|여부", re.I,
)


def note_request(text: object, **kwargs: Any) -> None:
    """Reset on every main turn, including commands and turns without a task."""
    key = _key(kwargs)
    if not key:
        return
    turn = None
    if isinstance(text, str) and 0 < len(text) <= 32768 and text.strip():
        turn = _Turn(local_deliverable.parse_deliverable(text), local_change_scope.parse_scope(text))
        turn_id = kwargs.get("turn_id")
        if (isinstance(turn_id, str) and 0 < len(turn_id) <= 256
                and kwargs.get("platform") != "subagent" and not kwargs.get("parent_session_id")
                and (turn.limits or (turn.deliverable and turn.deliverable.changed_paths))):
            turn.guard = EditGuard(text, turn.limits, turn.deliverable, turn_id)
    with _lock:
        _turns.pop(key, None)
        if turn is None:
            return
        _turns[key] = turn
        while len(_turns) > MAX_SESSIONS:
            _turns.popitem(last=False)


def _guard(context: dict[str, Any], key: _Key | None) -> EditGuard | None:
    if key:
        with _lock:
            observed = _sessions.get(key)
            turn = _turns.get(key)
            if (observed and observed.detected_local and turn and turn.guard
                    and turn.guard.turn_id == context.get("turn_id")):
                return turn.guard
    return None


def prepare_edit(name: str, args: dict, **context: Any) -> tuple[dict, str] | None:
    guard = _guard(context, _key(context))
    return guard.prepare(name, args, context) if guard else None


def correction_hint(**context: Any) -> str:
    guard = _guard(context, _key(context))
    return guard.correction_hint(context) if guard else ""


def first_stop_note(
    session_id: str, changed_paths: object, root: str | None, answer: object, *, hermes_home: object = None,
) -> str:
    """One bounded static check, without running code or consulting a model."""
    key = _key({"session_id": session_id, "hermes_home": hermes_home})
    if not key or not isinstance(changed_paths, (tuple, list)) or not changed_paths:
        return ""
    with _lock:
        turn = _turns.get(key)
        observed = _sessions.get(key)
        if (not turn or turn.checked or not turn.edited or not observed or not observed.detected_local):
            return ""
        turn.checked = True
        turn.path_count = len(changed_paths)
        tested = observed.post_edit_test
    # File reads must never hold the shared session lock. Only a file the host
    # reported editing can be read as a deliverable.
    issues: tuple[str, ...] = ()
    notes: list[str] = []
    net = turn.guard.observed_paths(root, changed_paths) if turn.guard else changed_paths
    if any(isinstance(p, str) and p.endswith(".py") for p in changed_paths):
        references, hint = local_references.inspect_references(session_id, root)
        if references:
            issues += references
            notes.append(hint)
        if turn.limits and turn.limits.add_regression:
            regressions, hint = local_regression.inspect_regression(session_id, root)
            if regressions:
                issues += regressions
                notes.append(hint)
    report = local_deliverable.inspect_deliverable(turn.deliverable, root, net) if turn.deliverable else ()
    if report:
        issues += report
        notes.append(local_deliverable.explain(report))
    if turn.limits:
        locations: list[str] = []
        scope = local_change_scope.inspect_scope(
            turn.limits, session_id, changed_paths,
            deliverable=turn.deliverable.path if turn.deliverable else None,
            locations=locations,
            net_paths=net,
        )
        new = tuple(code for code in scope if code not in issues)
        if new:
            issues += new
            notes.append(local_change_scope.explain(new))
            if locations:
                notes.append("Review these protected lines: " + ", ".join(locations) + ".")
    if issues and turn.deliverable and turn.deliverable.changed_paths:
        instruction = ""
        if not report and "stale_python_reference" in issues:
            # The current inventory is accurate only until the next caller edit.
            instruction = (
                "Finish the reference edits first. Once they succeed, call write_file again as your last tool action "
                "to update the requested JSON file. Include earlier edits and any callers you fix in changed_paths. "
                "Exclude the report and reverted files. Keep other required fields. A chat reply cannot update the file."
            )
        # Never fill in an inventory from paths known only to the host's stop notification.
        elif ("deliverable_unobserved" in issues and root and turn.guard and turn.guard.inventory
              and (tracked := turn.guard.inventory.net_paths(root)) is not None and tracked == net):
            instruction = turn.guard.report_hint(tracked)
        notes.append(instruction or "After the fixes, update changed_paths with all earlier and later edits "
                     "that still differ. Exclude the report and any reverted files.")
    final = answer if isinstance(answer, str) else ""
    if tested == "failed" and claims_completion(final):
        issues += ("failed_test_after_edit",)
        notes.append("The last observed test run failed. Address the failure or report it as unresolved.")
    elif tested != "passed" and _TEST_CLAIM.search(final) and not _UNCERTAIN.search(final):
        issues += ("unverified_test_claim",)
        notes.append("No passing test run was observed after the last edit. Verify it or qualify the claim.")
    with _lock:
        if _turns.get(key) is not turn or _sessions.get(key) is not observed:
            return ""
        turn.findings = issues
    return " ".join(notes)


def _key(kwargs: dict[str, Any]) -> _Key | None:
    sid = host_session_id(kwargs)
    if not sid or len(sid) > 256:
        return None
    try:
        return runtime_paths.plugin_home(kwargs.get("hermes_home"), hermes=True), sid
    except (runtime_paths.RuntimeBindingError, OSError, RuntimeError):
        return None


def forget(**kwargs: Any) -> None:
    key = _key(kwargs)
    if key:
        with _lock:
            _sessions.pop(key, None)
            _turns.pop(key, None)


def _model(value: Any) -> str | None:
    if not isinstance(value, str) or len(value) > 160 or not _MODEL_ID.fullmatch(value):
        return None
    sensitive = ("sk-", "hf_", "ghp_", "github_pat_", "akia", "ghs_", "xox", "api-key", "bearer:")
    if ".." in value or any(part.startswith(sensitive) for part in value.casefold().split("/")):
        return None
    if re.search(r"[a-zA-Z0-9]{40,}", value):
        return None
    if any(word in value.casefold() for word in PLUGIN_HOST_SENSITIVE_PATTERNS):
        return None
    return value


def _tokens(value: Any) -> int | None:
    return value if type(value) is int and 0 < value <= 2**31 - 1 else None


def _request_id(kwargs: dict[str, Any]) -> str:
    value = kwargs.get("api_request_id")
    return value if isinstance(value, str) and len(value) <= 256 else ""


def begin_request(model: Any, posture: dict[str, Any], **kwargs: Any) -> None:
    key = _key(kwargs)
    if not key:
        return
    with _lock:
        previous = _sessions.pop(key, None)
        current = _Observation(
            _request_id(kwargs), _model(model), _tokens(posture.get("context_length")), bool(posture["detected_local"]),
        )
        if previous and previous.detected_local == current.detected_local:
            current = replace(
                current, last_successful_file_tool=previous.last_successful_file_tool,
                last_edit_tool=previous.last_edit_tool, last_edit_requested_model=previous.last_edit_requested_model,
                last_edit_reported_model=previous.last_edit_reported_model, post_edit_test=previous.post_edit_test,
            )
        _sessions[key] = current
        if not current.detected_local:
            _turns.pop(key, None)
        if len(_sessions) > MAX_SESSIONS:
            removed, _ = _sessions.popitem(last=False)
            _turns.pop(removed, None)


def current_request(**kwargs: Any) -> _Observation | None:
    key = _key(kwargs)
    with _lock:
        current = _sessions.get(key) if key else None
        if current and current.api_request_id == _request_id(kwargs):
            return current
        return None


def record_response(current: _Observation | None, response: Any, *, failed: bool = False) -> None:
    if current is None:
        return
    # Only inspect the immediate response, never the message, usage or stream.
    # Each request owns a distinct object. A late response cannot reinsert an
    # observation after a reset or overwrite a newer request's model.
    fields = response if isinstance(response, Mapping) else getattr(response, "__dict__", {})
    extras = getattr(response, "__pydantic_extra__", None)
    if not isinstance(fields, Mapping):
        fields = {}
    failed = failed or bool(fields.get("error"))
    reported = _model(fields.get("model"))
    limit = next(
        (n for source in (fields, extras) if isinstance(source, Mapping)
         for k in ("context_length", "num_ctx", "n_ctx") if (n := _tokens(source.get(k)))),
        None,
    )
    with _lock:
        current.response_status = "failed" if failed else "received" if response is not None else "not_observed"
        current.reported_model = None if failed else reported
        current.reported_context_tokens = None if failed else limit


def _test_outcome(command: Any, result: dict[str, Any], ok: bool) -> str | None:
    runner = _TEST_COMMAND.match(command.strip()) if isinstance(command, str) else None
    if not runner:
        return None
    if any(c in command for c in ";&|<>$`\r\n"):
        return "unknown"
    code = result.get("exit_code")
    output = result.get("output")
    if type(code) is int and code != 0:
        return "failed"
    if not isinstance(output, str):
        return "unknown"
    if _RUN_FAILED.search(output):
        return "failed"
    if not ok or type(code) is not int:
        return "unknown"
    # Output printed by a fixture must not override the runner's final summary.
    if runner["python_runner"] == "unittest":
        summary = _UNITTEST_OK.search(output)
        return "passed" if summary and int(summary[1]) > int(summary[2] or 0) else "unknown"
    last = output.rstrip().rsplit("\n", 1)[-1]
    return "passed" if _RUN_PASSED.match(last) else "unknown"


def record_tool(**kwargs: Any) -> str | None:
    name = kwargs.get("tool_name")
    if not isinstance(name, str) or (name not in _FILE_TOOLS and name != "terminal"):
        return
    key = _key(kwargs)
    if not key:
        return
    data = kwargs.get("result")
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, RecursionError):
            data = None
    result = data if isinstance(data, dict) else {}
    ok = kwargs.get("status") == "ok" and not result.get("error") and result.get("success") is not False
    args = kwargs.get("args")
    outcome = None
    if name == "terminal" and isinstance(args, dict):
        outcome = _test_outcome(args.get("command"), result, ok)
    hint = None
    if name in ("patch", "write_file") and (guard := _guard(kwargs, key)):
        written = result.get("bytes_written")
        success = (result.get("success") is True and not result.get("no_change") if name == "patch"
                   else type(written) is int and written >= 0)
        with _lock:
            turn = _turns.get(key)
            correcting = bool(turn and turn.guard is guard and turn.checked)
        hint = guard.result(kwargs, ok and success, correcting=correcting)
    elif name == "read_file" and ok and (guard := _guard(kwargs, key)):
        hint = guard.read_hint(kwargs, result.get("content"))
    with _lock:
        current = _sessions.get(key)
        if current is None:
            return
        same_request = _request_id(kwargs) == current.api_request_id
        if name == "terminal":
            if current.last_edit_tool and outcome:
                current.post_edit_test = outcome if same_request else "unknown"
            return
        if not ok or not result:
            return
        if name == "read_file":
            if "content" in result:
                current.last_successful_file_tool = name
            return hint or None
        if name == "lsp_rename" and not (result.get("applied") is True and result.get("ok") is True):
            return
        if name == "patch" and (result.get("success") is not True or result.get("no_change")):
            return
        written = result.get("bytes_written")
        if name == "write_file" and (type(written) is not int or written < 0):
            return
        current.last_successful_file_tool = name
        current.last_edit_tool = name
        current.last_edit_requested_model = current.requested_model if same_request else None
        current.last_edit_reported_model = current.reported_model if same_request else None
        current.post_edit_test = "not_observed"
        turn = _turns.get(key)
        if turn:
            turn.edited = True
            turn.edited_after_check = turn.checked
    return hint


def snapshot(**kwargs: Any) -> dict[str, Any] | None:
    key = _key(kwargs)
    with _lock:
        current = _sessions.get(key) if key else None
        if current is None:
            return None
        requested, reported = current.requested_model, current.reported_model
        turn = _turns.get(key)
        return {
            "schema_version": "omh_local_session_status/v1",
            "scope": "current_chat_only",
            "detected_local": current.detected_local,
            "requested_model": requested,
            "reported_model": reported,
            "model_match": requested == reported if requested and reported else None,
            "configured_context_tokens": current.configured_context_tokens,
            "reported_context_tokens": current.reported_context_tokens,
            "response_status": current.response_status,
            "last_successful_file_tool": current.last_successful_file_tool,
            "last_edit_tool": current.last_edit_tool,
            "last_edit_requested_model": current.last_edit_requested_model,
            "last_edit_reported_model": current.last_edit_reported_model,
            "post_edit_test": current.post_edit_test,
            "first_stop_check": {
                "observed_path_count": turn.path_count,
                "findings": list(turn.findings),
                "edited_since": turn.edited_after_check,
            } if turn and turn.checked else None,
            "target_coverage": "unknown",
        }
