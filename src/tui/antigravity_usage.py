"""Separate the opt-in native account quota, ACP context and this visit's turns."""
from __future__ import annotations

from collections import Counter, deque
from datetime import UTC, datetime
import json
import os
import time

from ..plugin_bundle.omh.iso_datetime import strict_fromisoformat
from .antigravity_protocol import native_meta
from .clipboard import READ_OK, READ_TIMED_OUT, read_bounded

_MAX_BYTES = 512 * 1024
_MAX_WINDOWS = 16
_TIMEOUT = 5.0
_TITLE = "Account quota (main · agy usage)"
_UNAVAILABLE = f"{_TITLE}: not available."

# Match omher_bridge._parse_agy_cli_quota, but never print arbitrary CLI text,
# even from a group name. Unknown groups remain distinguishable by position.
_GROUPS = {"gemini models": "Gemini Models", "claude and gpt models": "Claude and GPT models"}
_WINDOWS = (("5 hours", ("5h", "5hr", "five_hour", "5hours")), ("Weekly", ("weekly", "7d", "week", "seven_day")))


def _key(value: object) -> str:
    return value.strip().lower() if isinstance(value, str) else ""


def _used(bucket: dict) -> float | None:
    for field in ("remaining_fraction", "remaining_percent", "remainingPercent", "used_percent", "usedPercent"):
        value = bucket.get(field)
        limit = 1 if field == "remaining_fraction" else 100
        if type(value) in (int, float) and 0 <= value <= limit:
            return round((1 - value / limit) * 100 if field.startswith("remaining") else value, 1)
    return None


def _reset(value: object) -> datetime | None:
    """ISO UTC or epoch seconds/milliseconds. Zero means no reported reset."""
    try:
        if isinstance(value, str) and len(value) <= 64:
            try:
                value = float(value)
            except ValueError:
                stamp = strict_fromisoformat(value.strip())
                value = (stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)).timestamp()
        if type(value) in (int, float) and value > 0:
            return datetime.fromtimestamp(value / 1000 if value > 1e11 else value, UTC)
    except (ValueError, OverflowError, OSError):
        pass
    return None


def _windows(payload: object) -> list[str]:
    if not isinstance(payload, dict) or _key(payload.get("status", "ok")) not in ("ok", "success"):
        return []
    command = payload.get("command", payload)
    if not isinstance(command, dict) or command.get("name", "usage") != "usage":
        return []
    data = command.get("data", command)
    if not isinstance(data, dict) or payload.get("error") or command.get("error") or data.get("error"):
        return []
    groups = data.get("groups")
    if not isinstance(groups, list):
        return []
    now = time.time()
    rows = []
    for index, group in enumerate(groups, 1):
        if not isinstance(group, dict) or not isinstance(group.get("buckets"), list):
            continue
        name = _GROUPS.get(_key(group.get("name")), f"Group {index}")
        for label, aliases in _WINDOWS:
            for bucket in group["buckets"]:
                if not isinstance(bucket, dict) or _key(bucket.get("window")) not in aliases:
                    continue
                used = _used(bucket)
                if used is None:
                    continue
                if len(rows) == _MAX_WINDOWS:
                    return [*rows, "… more windows not shown."]
                reset = _reset(bucket.get("reset_time", bucket.get("resetAt", bucket.get("resets_at"))))
                detail = f"{used:g}% used"
                if reset is not None:
                    detail = "stale" if reset.timestamp() <= now else f"{detail} · resets {reset:%Y-%m-%d %H:%M} UTC"
                rows.append(f"{name} · {label}: {detail}")
    return rows


def quota(account: str, executable: str) -> str:
    """One explicit request, off the paint path, with the absolute agy path pinned at visit consent."""
    # Both modules depend on Session, which owns Stats. Import only on request.
    from .antigravity_accounts import MAIN, valid_name

    if account != MAIN:
        # agy usage has no --gemini-dir. Never substitute the default keyring.
        label = f"named account {account}" if valid_name(account) else "this account"
        return f"Account quota is not available for {label}. No other account was queried."
    if (not isinstance(executable, str) or "\0" in executable or not os.path.isabs(executable)
            or (os.name == "nt" and not executable.lower().endswith(".exe"))):
        return _UNAVAILABLE

    from .antigravity import PASSED_ENV

    env = {key: os.environ[key] for key in PASSED_ENV if key != "SSH_AUTH_SOCK" and key in os.environ}
    env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
    try:
        status, raw = read_bounded([executable, "usage", "--json"], env, _TIMEOUT, _MAX_BYTES)
        if status == READ_TIMED_OUT:
            return f"{_TITLE}: timed out."
        if status != READ_OK or len(raw) > _MAX_BYTES:
            return _UNAVAILABLE
        rows = _windows(json.loads(raw.decode("utf-8")))
    except (OSError, ValueError, RecursionError):
        return _UNAVAILABLE
    return "\n".join([_TITLE, *rows]) if rows else _UNAVAILABLE


_TOKENS = {
    "totalTokens": "total", "inputTokens": "input", "outputTokens": "output",
    "cachedReadTokens": "cache read", "cachedWriteTokens": "cache write", "thoughtTokens": "thought",
}


class Stats:
    """One visit's serial session/prompt requests. No history, usage_update or account lookups."""

    def __init__(self) -> None:
        self._running = False
        self._completed = self._interrupted = self._failed = 0
        self._tokens: Counter[str] = Counter()
        self._reported: Counter[str] = Counter()
        self._recent: deque[str] = deque(maxlen=16)

    @property
    def turns(self) -> int:
        return self._completed + self._interrupted + self._failed + int(self._running)

    def turn_rows(self) -> list[str]:
        """Recent local prompts in order. A steering acknowledgement never starts another row."""
        rows = list(self._recent)
        if self._running:
            rows.append(f"Turn {self.turns} · running")
        return rows

    def start(self) -> None:
        """Call after admitting a prompt, not on editing, queueing or session/load."""
        self._running = True

    def finish(self, result: dict, stopped: bool) -> None:
        """Pass the matching prompt result ({} on error) and the turn's local stop flag."""
        if not self._running:
            return
        self._running = False
        reason = result.get("stopReason")
        if stopped or reason == "cancelled":
            self._interrupted += 1
            outcome = "interrupted"
        elif reason == "end_turn":
            self._completed += 1
            outcome = "completed"
        else:
            self._failed += 1
            outcome = "failed"

        # A cancelled prompt can still report usage. Fields overlap: never
        # reconstruct totalTokens or treat an absent counter as a reported zero.
        # Take one source per response. Do not fill gaps from another (possibly overlapping) report.
        usage = result.get("usage", native_meta(result).get("turnUsage"))
        parts = []
        if isinstance(usage, dict):
            for field, label in _TOKENS.items():
                value = usage.get(field)
                if type(value) is int and 0 <= value < 2**64:
                    self._tokens[field] += value
                    self._reported[field] += 1
                    parts.append(f"{value:,} {label}")
        detail = " · ".join(parts) or "tokens not reported"
        self._recent.append(f"Turn {self.turns} · {outcome} · {detail}")

    def report(self) -> str:
        finished = self._completed + self._interrupted + self._failed
        turns = finished + int(self._running)
        summary = (f"This visit: {turns} {'turn' if turns == 1 else 'turns'} · {self._completed} completed"
                   f" · {self._interrupted} interrupted · {self._failed} failed")
        if self._running:
            summary += " · 1 running"
        parts = []
        for field, label in _TOKENS.items():
            count = self._reported[field]
            if count:
                coverage = f" ({count}/{finished} turns)" if count < finished else ""
                parts.append(f"{self._tokens[field]:,} {label}{coverage}")
        return summary + "\nACP tokens: " + (" · ".join(parts) or "not reported.")
