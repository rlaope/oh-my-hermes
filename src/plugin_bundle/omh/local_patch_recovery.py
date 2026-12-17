"""Local-model ``patch`` mismatch recovery (stdlib-only, no network, no LLM calls).

Small local coder models often send ``patch`` calls whose ``old_string`` is stale or
approximate, then retry the same miss until timeout. For active local sessions this
module appends a short ``[OMH local patch recovery]`` block to a failed ``patch``
result:

* the closest line-numbered region in the confirmed task workspace (``LINE|CONTENT``),
  found with :class:`difflib.SequenceMatcher`, so the model can copy exact lines
  without spending a ``read_file`` turn;
* after 2+ consecutive mismatches in the same session, task and file, a hint
  to inspect the exact region with ``read_file``.

The original tool result is never dropped. Per-session state is bounded (LRU) and a
successful patch on a file clears that file's streak. ``integrate-wire`` owns wiring
this into ``transform_tool_result``; nothing here touches Hermes core.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import threading
from bisect import bisect_right
from collections import OrderedDict
from collections.abc import Mapping
from itertools import accumulate
from pathlib import Path
from typing import Any, Final

from . import local_deliverable, local_edit_guard

RECOVERY_MARKER: Final = "[OMH local patch recovery]"
MAX_FILE_BYTES: Final = 512 * 1024
MIN_SIMILARITY: Final = 0.35
MAX_SNIPPET_CHARS: Final = 1800
ESCALATION_THRESHOLD: Final = 2
_MAX_TRACKED_FILES: Final = 512
_ANCHOR_PREFILTER_LINES: Final = 400
_ANCHOR_MIN_RATIO: Final = 0.5
_MAX_ANCHORS: Final = 3
_MAX_ANCHOR_HITS: Final = 8
_MAX_LINE_CHARS: Final = 240
# Identifier and number tokens (2+ chars) for the large-file anchor prefilter.
_TOKEN_RE: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]+|\d{2,}")
_RARE_TOKENS_PER_ANCHOR: Final = 4
_MAX_TOKEN_SCAN: Final = 40000

# Hermes already supplies the matching lines in this error. A nearest-line
# guess would bias the model toward the first match, often a comment.
_MULTIPLE_TARGETS: Final = re.compile(
    r"^Found (?:[2-9]|[1-9][0-9]+) (?:matches for old_string\.|approximate matches via the )"
)
_MISMATCH_RE: Final = re.compile(
    r"could not find (?:an? )?(?:exact )?(?:match|old_string|text)"
    r"|(?:old_string|original text|target text).{0,64}(?:not found|ambiguous|not unique|does not match)"
    r"|no (?:exact )?match|failed to match|multiple (?:occurrences|matches)|matches? \d+ (?:times|locations)",
    re.IGNORECASE,
)

_lock = threading.Lock()
# A task may switch workspaces. Keep its last root with each counter so a
# successful patch can retire a streak without consulting the filesystem.
_streaks: OrderedDict[tuple[str, str, str], tuple[str, int]] = OrderedDict()


def classify_patch_result(raw: object) -> tuple[dict[str, Any] | None, str]:
    """Decode the original host result once for status, guards and recovery."""
    parsed = raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (ValueError, RecursionError):
            parsed = None
    if isinstance(parsed, dict):
        error = parsed.get("error")
        if parsed.get("no_change"):
            return parsed, "no_change"
        if isinstance(error, str) and _MULTIPLE_TARGETS.match(error):
            return parsed, "ambiguous"
        if isinstance(error, str) and _MISMATCH_RE.search(error):
            return parsed, "mismatch"
        if error or parsed.get("success") is False:
            return parsed, "error"
        return parsed, "success" if parsed.get("success") is True else "unknown"
    # Plain error messages can prompt recovery. A diff, quoted field or
    # truncated JSON response cannot establish that a write succeeded.
    if isinstance(raw, str) and not raw.lstrip().startswith(("{", "[", '"')) and _MISMATCH_RE.search(raw):
        return None, "mismatch"
    return None, "unknown"


def is_patch_mismatch_error(result_text: str) -> bool:
    """True when a ``patch`` result reports an ``old_string`` mismatch / ambiguity."""
    return isinstance(result_text, str) and classify_patch_result(result_text)[1] in ("mismatch", "ambiguous")


def _read_text_lines(path: Path) -> list[str] | None:
    try:
        if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in data[:8192]:
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return text.splitlines()


def _norm(line: str) -> str:
    return " ".join(line.split())


def _present_token(text: str, token: str) -> tuple[int, str] | None:
    """``(count, token)`` for a token found in ``text``; a stale one is cut back to a present prefix.

    A model's stale ``old_string`` often carries a near-miss name (``handler_3001`` for
    ``handler_3003``), so an absent token is shortened from the right, down to 4 chars,
    until it occurs.
    """
    while len(token) >= 4:
        count = text.count(token)
        if count:
            return count, token
        token = token[:-1]
    return None


def _anchor_hits(norm_lines: list[str], norm_old: list[str]) -> list[tuple[int, int]]:
    """``(anchor_idx, line_idx)`` pairs: file lines closest to the longest ``old_string`` lines.

    Runs once per lookup (not once per window). Each anchor's rarest identifier/number
    tokens are counted and located with ``str.count`` / ``str.find`` over the joined
    file text, which run in C; lines holding the most of those tokens are then scored
    with the exact character ratio. A per-line Python similarity pass over thousands of
    near-identical lines was the slow path this replaces.
    """
    anchors = sorted(
        ((idx, line) for idx, line in enumerate(norm_old) if line),
        key=lambda item: len(item[1]),
        reverse=True,
    )[:_MAX_ANCHORS]
    text = "\n".join(norm_lines)
    line_starts = list(accumulate((len(line) + 1 for line in norm_lines), initial=0))
    pairs: list[tuple[int, int]] = []
    for anchor_idx, anchor in anchors:
        ranked = sorted(
            found for tok in set(_TOKEN_RE.findall(anchor)) if (found := _present_token(text, tok)) is not None
        )
        # A rare token's vote outweighs a common one's, so a line holding the anchor's
        # distinctive number or name wins over the thousands holding `return` or `value`.
        votes: dict[int, float] = {}
        scanned = 0
        for count, tok in ranked[:_RARE_TOKENS_PER_ANCHOR]:
            if scanned + count > _MAX_TOKEN_SCAN:
                break
            scanned += count
            weight = 1.0 / count
            seen: set[int] = set()
            pos = text.find(tok)
            while pos != -1:
                seen.add(bisect_right(line_starts, pos) - 1)
                pos = text.find(tok, pos + len(tok))
            for line_idx in seen:
                votes[line_idx] = votes.get(line_idx, 0.0) + weight
        if not votes:
            continue
        matcher = difflib.SequenceMatcher(None, autojunk=False)
        matcher.set_seq2(anchor)
        hits: list[tuple[float, int]] = []
        top = sorted(votes.items(), key=lambda item: item[1], reverse=True)[: _MAX_ANCHOR_HITS * 2]
        for line_idx, _ in top:
            matcher.set_seq1(norm_lines[line_idx])
            if matcher.real_quick_ratio() < _ANCHOR_MIN_RATIO:
                continue
            r = matcher.ratio()
            if r >= _ANCHOR_MIN_RATIO:
                hits.append((r, line_idx))
        hits.sort(reverse=True)
        pairs.extend((anchor_idx, line_idx) for _, line_idx in hits[:_MAX_ANCHOR_HITS])
    return pairs


def _candidate_starts(total: int, window: int, hits: list[tuple[int, int]] | None) -> list[int]:
    last_start = max(0, total - window)
    if hits is None:
        return list(range(last_start + 1))
    # Large file: align windows on the anchor hits (±1 for the window-size variants).
    starts: set[int] = set()
    for anchor_idx, line_idx in hits:
        start = line_idx - anchor_idx
        for delta in (-1, 0, 1):
            candidate = start + delta
            if 0 <= candidate <= last_start:
                starts.add(candidate)
    return sorted(starts)


def find_closest_file_snippet(
    file_path: str | Path,
    old_string: str,
    *,
    context_lines: int = 3,
    max_lines: int = 28,
) -> dict[str, Any] | None:
    """Closest on-disk region to ``old_string`` as a 1-indexed ``LINE|CONTENT`` snippet.

    Returns ``{"start_line", "end_line", "score", "snippet", "snippet_start_line",
    "snippet_end_line"}`` where ``start_line``/``end_line`` bound the matched region and
    ``snippet_*`` bound the displayed lines (match plus context, capped at ``max_lines``
    and ~1,800 chars). Returns ``None`` for missing, binary, non-UTF-8 or >512 KB files,
    blank ``old_string``, or when no region reaches similarity 0.35.
    """
    if not isinstance(old_string, str) or not old_string.strip():
        return None
    try:
        path = Path(file_path).expanduser()
    except (TypeError, ValueError):
        return None
    return _closest_snippet(_read_text_lines(path), old_string, context_lines, max_lines)


def _closest_snippet(
    lines: list[str] | None, old_string: str, context_lines: int = 3, max_lines: int = 28,
) -> dict[str, Any] | None:
    if not lines:
        return None

    old_lines = old_string.strip("\n").splitlines()
    norm_old = [_norm(line) for line in old_lines]
    norm_lines = [_norm(line) for line in lines]
    target = "\n".join(norm_old)

    matcher = difflib.SequenceMatcher(None, autojunk=False)
    matcher.set_seq2(target)
    best: tuple[float, int, int] | None = None  # (score, start_idx, window)
    base = max(1, len(old_lines))
    hits = _anchor_hits(norm_lines, norm_old) if len(lines) > _ANCHOR_PREFILTER_LINES else None
    for window in sorted({base, max(1, base - 1), base + 1}, key=lambda w: abs(w - base)):
        window = min(window, len(lines))
        for start in _candidate_starts(len(norm_lines), window, hits):
            matcher.set_seq1("\n".join(norm_lines[start : start + window]))
            floor = best[0] if best else MIN_SIMILARITY
            if matcher.real_quick_ratio() <= floor or matcher.quick_ratio() <= floor:
                continue
            score = matcher.ratio()
            if score >= MIN_SIMILARITY and (best is None or score > best[0]):
                best = (score, start, window)
    if best is None:
        return None

    score, start_idx, window = best
    match_start = start_idx + 1
    match_end = start_idx + window
    context = max(0, context_lines)
    max_lines = max(1, max_lines)
    # Leading context shrinks first so the match's first line is always shown.
    lead = min(context, max(0, max_lines - window))
    snippet_start = max(1, match_start - lead)
    snippet_end = min(len(lines), match_end + context, snippet_start + max_lines - 1)

    rendered: list[str] = []
    used = 0
    last_line = snippet_start - 1
    for number in range(snippet_start, snippet_end + 1):
        content = lines[number - 1]
        if len(content) > _MAX_LINE_CHARS:
            content = content[:_MAX_LINE_CHARS] + " …"
        row = f"{number}|{content}"
        if rendered and used + len(row) + 1 > MAX_SNIPPET_CHARS:
            break
        rendered.append(row)
        used += len(row) + 1
        last_line = number
    return {
        "start_line": match_start,
        "end_line": match_end,
        "score": round(score, 3),
        "snippet": "\n".join(rendered),
        "snippet_start_line": snippet_start,
        "snippet_end_line": last_line,
    }


def _path_key(raw_path: str) -> str:
    path = Path(raw_path).expanduser()
    if not path.is_absolute():
        path = Path(os.getcwd()) / path
    return os.path.normpath(str(path))


def augment_patch_failure(
    session_id: str,
    tool_name: str,
    args: Mapping[str, Any] | None,
    result_text: str,
    *,
    active: bool = True,
    context: dict[str, Any] | None = None,
    outcome: str | None = None,
) -> str | None:
    """Append a bounded mismatch hint. Only standalone callers may use a direct path."""
    if not active or tool_name != "patch" or not isinstance(args, Mapping):
        return None
    outcome = outcome or classify_patch_result(result_text)[1]
    if outcome == "ambiguous":
        if not isinstance(result_text, str) or RECOVERY_MARKER in result_text:
            return None
        return (
            f"{result_text}\n\n{RECOVERY_MARKER} Include unique surrounding text in old_string and "
            "new_string, without line numbers. Use replace_all only if every match is in scope."
        )
    if outcome not in ("success", "mismatch") or (outcome == "success" and not _streaks):
        return None
    raw_path = args.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None
    task = str(context.get("task_id") or "default") if context is not None else ""
    name = raw_path.removeprefix("./") if context is not None else _path_key(raw_path.strip())
    key = (str(session_id or ""), task, name)
    if outcome == "success":
        with _lock:
            _streaks.pop(key, None)
        return None
    if not isinstance(result_text, str) or RECOVERY_MARKER in result_text:
        return None

    old_string = args.get("old_string")
    root = ""
    if context is None:
        raw_path = raw_path.strip()
        found = find_closest_file_snippet(name, old_string) if isinstance(old_string, str) else None
    else:
        if not isinstance(old_string, str) or len(old_string) > MAX_SNIPPET_CHARS or not old_string.strip():
            return None
        try:
            root = local_edit_guard._root(context)
            raw_path = local_deliverable.relative_path(root, raw_path)
            if not local_deliverable.safe_hint_path(raw_path):
                return None
            text = local_deliverable.read_workspace_text(root, raw_path)
        except (OSError, ValueError):
            return None
        if "\x00" in text:
            return None
        found = _closest_snippet(text.splitlines(), old_string)

    with _lock:
        previous, count = _streaks.pop(key, ("", 0))
        streak = count + 1 if previous == root else 1
        _streaks[key] = (root, streak)
        while len(_streaks) > _MAX_TRACKED_FILES:
            _streaks.popitem(last=False)

    parts = [RECOVERY_MARKER]
    if found:
        parts.append(
            f"Closest match in {raw_path}: lines {found['start_line']}-{found['end_line']} "
            f"(similarity {found['score']:.2f}). Current file content (LINE|CONTENT; "
            "omit the N| prefix and verify clipped lines before patching):"
        )
        parts.append(found["snippet"])
    else:
        parts.append(f"No close match for old_string was found in {raw_path} on disk.")

    if streak >= ESCALATION_THRESHOLD:
        if found:
            offset = found["snippet_start_line"]
            limit = max(1, found["snippet_end_line"] - offset + 1)
        else:
            offset, limit = 1, 200
        parts.append(
            f"{streak} consecutive patch mismatches on this file (2+): call "
            f"`read_file(path={raw_path!r}, offset={offset}, limit={limit})` to inspect the "
            "exact lines before retrying a targeted patch."
        )
    return result_text + "\n\n" + "\n".join(parts)


def reset_patch_recovery(session_id: str | None = None) -> None:
    """Clear mismatch streaks for one session, or all sessions when ``None``."""
    with _lock:
        if session_id is None:
            _streaks.clear()
            return
        for key in [key for key in _streaks if key[0] == session_id]:
            del _streaks[key]
