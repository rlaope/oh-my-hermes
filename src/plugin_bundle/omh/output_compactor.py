"""Smart deterministic compaction for oversized `terminal` and `search_files` outputs.

Long test runs (`pytest`, `unittest`, `go test`, `cargo test`) and large grep
dumps bloat the next turn's input tokens and inflate TTFT without helping the
model locate the failing line. When a `terminal` or `search_files` payload
exceeds ``COMPACT_MIN_CHARS`` or ``COMPACT_MIN_LINES``, this pass:

1. Preserves every diagnostic signal (test failure headers, tracebacks,
   ``AssertionError`` / ``E   `` / ``FAILED`` / Rust panic / Go ``--- FAIL:``
   lines, final summary, or grouped per-file grep hits) inside a strict ceiling
   (``MAX_COMPACT_CHARS``).
2. Saves the raw output (up to ``_MAX_SPILL_BYTES``, UTF-8 boundary safe) to a
   bounded, 0600-permission spill file under ``<omh_home>/runtime/tool_outputs/``
   so the model can inspect any omitted range via ``read_file`` with
   ``offset``/``limit``.
3. Leaves every sibling JSON field (``exit_code``, ``omh_round_end``,
   ``omh_remote_wait``, ``omh_engagement``) and trailing plain-text OMH
   directives (``[OMH ...]`` / ``OMH ... check:``) untouched, never corrupts
   valid non-object JSON (arrays/primitives), and returns ``None`` for
   normal-sized outputs or when ``OMH_COMPACT_OUTPUT=0``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from pathlib import Path
from typing import Any, Final

from . import runtime_paths
from .awareness_delivery import _with_windows_retry
from .local_runtime import is_local_profile_active

COMPACTABLE_TOOLS: Final[frozenset[str]] = frozenset({"terminal", "search_files"})
LOCAL_COMPACTABLE_TOOLS: Final[frozenset[str]] = frozenset({"terminal", "search_files", "web_extract", "execute_code"})
COMPACT_ENV_VAR: Final = "OMH_COMPACT_OUTPUT"
_FALSY: Final[frozenset[str]] = frozenset({"0", "false", "off", "no"})

COMPACT_MIN_CHARS: Final = 12_000
COMPACT_MIN_LINES: Final = 220
MAX_COMPACT_CHARS: Final = 5_000

LOCAL_COMPACT_MIN_CHARS: Final = 4_000
LOCAL_COMPACT_MIN_LINES: Final = 90
LOCAL_MAX_COMPACT_CHARS: Final = 2_000

_ANSI_ESCAPE_RE: Final = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b\r\n]*(?:\x07|\x1b\\)")
_GIT_DIFF_MARKER_RE: Final = re.compile(r"^diff --git a/.+ b/.+$", re.MULTILINE)
_GIT_STATUS_MARKER_RE: Final = re.compile(
    r"^(?:On branch |HEAD detached |Changes to be committed:|Changes not staged for commit:|Untracked files:)",
    re.MULTILINE,
)
_BUILD_LOG_MARKER_RE: Final = re.compile(
    r"(?:^\s*Compiling\s+\S+\s+v\d|^\s*Downloading\s+\S+|^\s*Installing\s+|"
    r"^added \d+ packages|^Resolved \d+ packages|^Prepared \d+ packages|^#\d+\s+\[)",
    re.MULTILINE,
)
# `main.c:42:7: error:`, `app.ts(3,5): error TS2304:`, `error[E0425]:`: a compiler ran, whatever the lines around it look like.
_COMPILER_ERROR_RE: Final = re.compile(r"^(?:(?:[A-Za-z]:)?\S[^\n:(]{0,240}\.\w{1,10}(?::\d+(?::\d+)?:|\(\d+(?:,\d+)?\):) (?:fatal )?error\b|error\[\w+\]: )", re.MULTILINE)
_BUILD_FAILURE_RE: Final = re.compile(r"(?:^error(?:\[[^\]]+\])?:|^\s*ERR!|\bERROR\b|\bFAILED\b)", re.IGNORECASE)
_BUILD_SIGNAL_RE: Final = re.compile(
    r"(?:\bwarning(?:\[[^\]]+\])?:|"
    r"Finished\s+`|built in \d|Successfully built|Successfully installed|Audited \d+ packages)",
    re.IGNORECASE,
)

_HEAD_LINES: Final = 40
_TAIL_LINES: Final = 80
_TEST_HEAD_LINES: Final = 12
_TEST_TAIL_LINES: Final = 25
_TEST_CONTEXT_AFTER: Final = 14
_MAX_HITS_PER_FILE: Final = 6
_MAX_GREP_FILES: Final = 25

_SPILL_DIRNAME: Final = "tool_outputs"
_MAX_SPILL_FILES: Final = 20
_MAX_SPILL_BYTES: Final = 512 * 1024

_TEST_MARKER_RE: Final = re.compile(
    r"(?:^={3,}\s*(?:FAILURES|ERRORS|short test summary info)|^FAILED\s|^ERROR:\s|^FAIL:\s|^FAIL\t|^---\s+FAIL:|"
    r"^Traceback \(most recent call last\):|^thread '[^']*' panicked at|^test result:\s+(?:FAILED|ok)|^Ran \d+ tests? in )",
    re.MULTILINE,
)
# High-priority failure signals only (never generic `===`/`___` banners like warnings summaries).
_TEST_SIGNAL_RE: Final = re.compile(
    r"(?:^={3,}\s*(?:FAILURES|ERRORS|short test summary info)|^FAILED\b|^FAIL:\s|^FAIL\t|^ERROR:\s|^---\s+FAIL:|"
    r"^E\s{2,}|AssertionError|TypeError|ValueError|AttributeError|ImportError|SyntaxError|KeyError|NameError|"
    r"^Traceback \(most recent call last\):|^thread '[^']*' panicked at|^panic:|"
    r"^test result:\s+FAILED|^\s*File \"[^\"]+\", line \d+)"
)
_GREP_LINE_RE: Final = re.compile(r"^([^\s:][^:\n]{0,240}):(\d+)(?::\d+)?:(.*)$")
_OMH_TRAILING_PREFIXES: Final = (
    "[OMH ",
    "OMH export check:",
    "OMH caller check:",
    "OMH test check:",
)


def _compaction_enabled() -> bool:
    raw = str(os.environ.get(COMPACT_ENV_VAR, "") or "").strip().lower()
    return raw not in _FALSY


def _split_omh_suffix(text: str) -> tuple[str, str]:
    """Detach trailing plain-text OMH directive/check paragraphs so compaction never drops them."""
    body = text
    detached: list[str] = []
    while True:
        sep_idx = body.rfind("\n\n")
        if sep_idx < 0:
            break
        tail = body[sep_idx + 2 :]
        if tail.startswith(_OMH_TRAILING_PREFIXES):
            detached.append(tail)
            body = body[:sep_idx]
            continue
        break
    if not detached:
        return text, ""
    detached.reverse()
    return body, "\n\n" + "\n\n".join(detached)


def _safe_spill_dir(omh_home: str) -> Path | None:
    try:
        base = runtime_paths.plugin_home(omh_home or None)
        if base.is_symlink():
            return None
        runtime_dir = base / "runtime"
        if runtime_dir.is_symlink():
            return None
        spill_dir = runtime_dir / _SPILL_DIRNAME
        if spill_dir.is_symlink():
            return None
        spill_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        if spill_dir.is_symlink() or not spill_dir.is_dir():
            return None
        if os.name != "nt":
            os.chmod(spill_dir, 0o700)
        return spill_dir
    except OSError:
        return None


def _prune_spill_dir(spill_dir: Path) -> None:
    try:
        entries: list[tuple[int, Path]] = []
        with os.scandir(spill_dir) as it:
            for entry in it:
                try:
                    if not entry.name.endswith(".log") or entry.is_symlink():
                        continue
                    st = entry.stat(follow_symlinks=False)
                    entries.append((st.st_mtime_ns, Path(entry.path)))
                except OSError:
                    continue
        if len(entries) <= _MAX_SPILL_FILES:
            return
        entries.sort(key=lambda pair: pair[0])
        for _, victim in entries[: len(entries) - _MAX_SPILL_FILES]:
            try:
                if not victim.is_symlink():
                    victim.unlink()
            except OSError:
                continue
    except OSError:
        return


def _encode_utf8_bounded(text: str, limit: int) -> tuple[bytes, bool]:
    """Encode ``text`` to valid UTF-8 of at most ``limit`` bytes without splitting multi-byte chars."""
    prefix = text[:limit]
    truncated = len(prefix) < len(text)
    raw = prefix.encode("utf-8", errors="replace")
    if len(raw) <= limit:
        return raw, truncated
    truncated = True
    cut = raw[:limit]
    # Only if the byte at `limit` is a UTF-8 continuation byte (0x80..0xBF) did we split a character.
    if (raw[limit] & 0xC0) == 0x80:
        while cut and (cut[-1] & 0xC0) == 0x80:
            cut = cut[:-1]
        if cut and cut[-1] >= 0xC0:
            cut = cut[:-1]
    return cut, truncated


def _write_spill_file(text: str, *, omh_home: str, session_id: str, tool_call_id: str) -> tuple[str, bool]:
    spill_dir = _safe_spill_dir(omh_home)
    if spill_dir is None:
        return "", False
    raw_bytes, truncated = _encode_utf8_bounded(text, _MAX_SPILL_BYTES)
    content_sig = hashlib.sha256(raw_bytes[:4096] + raw_bytes[-4096:]).hexdigest()[:12]
    seed = f"{session_id}:{tool_call_id}:{len(text)}:{content_sig}".encode("utf-8", errors="replace")
    digest = hashlib.sha256(seed).hexdigest()[:16]
    target = spill_dir / f"out-{digest}.log"
    tmp = spill_dir / f".out-{digest}-{os.getpid()}-{secrets.token_hex(4)}.tmp"
    created = False
    try:
        if target.is_symlink():
            return "", False
        flags = (
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_BINARY", 0)
        )
        fd = os.open(tmp, flags, 0o600)
        created = True
        try:
            with os.fdopen(fd, "wb", closefd=False) as handle:
                handle.write(raw_bytes)
        finally:
            os.close(fd)
        if os.name != "nt":
            os.chmod(tmp, 0o600)
        _with_windows_retry(lambda: tmp.replace(target))
        if os.name != "nt":
            _with_windows_retry(lambda: target.chmod(0o600))
        _prune_spill_dir(spill_dir)
        return str(target), truncated
    except OSError:
        if created and tmp.exists() and not tmp.is_symlink():
            try:
                tmp.unlink()
            except OSError:
                pass
        return "", False


def _clip_lines_with_count(lines: list[str], budget: int) -> tuple[str, int]:
    """Join lines within ``budget`` chars, returning ``(joined_text, emitted_content_lines)``."""
    kept: list[str] = []
    content_lines = 0
    used = 0
    for line in lines:
        add = len(line) + (1 if kept else 0)
        if used + add > budget:
            remaining = budget - used - (1 if kept else 0)
            if remaining > 40:
                kept.append(line[: remaining - 3] + "...")
                if not line.startswith("... ["):
                    content_lines += 1
            break
        kept.append(line)
        if not line.startswith("... [") and not line.startswith("  ... ("):
            content_lines += 1
        used += add
    return "\n".join(kept), content_lines


def _tail_within_budget(lines: list[str], budget: int) -> tuple[str, int]:
    """Keep as many trailing lines as fit within ``budget``, preserving the very last line."""
    picked: list[str] = []
    used = 0
    for line in reversed(lines):
        add = len(line) + (1 if picked else 0)
        if used + add > budget:
            if not picked and budget > 20:
                picked.append("..." + line[-(budget - 3) :])
            break
        picked.append(line)
        used += add
    picked.reverse()
    return "\n".join(picked), len(picked)


def _compact_test_output(lines: list[str], budget: int) -> tuple[str, int]:
    total = len(lines)
    # 1. Always reserve space at the end for the final summary lines.
    tail_lines = lines[max(0, total - _TEST_TAIL_LINES) :]
    tail_budget = min(budget // 3, 1_400)
    tail_text, tail_count = _tail_within_budget(tail_lines, tail_budget)
    tail_start_idx = max(0, total - tail_count)

    # 2. Collect high-priority failure blocks strictly before `tail_start_idx`.
    failure_idx: set[int] = set()
    for i in range(tail_start_idx):
        if _TEST_SIGNAL_RE.search(lines[i]):
            for j in range(max(0, i - 1), min(tail_start_idx, i + _TEST_CONTEXT_AFTER)):
                failure_idx.add(j)

    # Include short header lines only if there is room alongside failure lines.
    head_idx = set(range(min(_TEST_HEAD_LINES, tail_start_idx)))
    ordered = sorted(failure_idx | head_idx)
    prioritized: list[str] = []
    prev = -1
    for idx in ordered:
        if prev >= 0 and idx > prev + 1:
            prioritized.append(f"... [{idx - prev - 1} lines elided] ...")
        prioritized.append(lines[idx])
        prev = idx

    sep = "\n... [elided to summary] ...\n"
    head_budget = max(budget - len(tail_text) - len(sep), 400)
    # If failure blocks exist and header + failures exceed head_budget, prioritize failure lines directly!
    est_len = sum(len(x) + 1 for x in prioritized)
    if est_len > head_budget and failure_idx:
        fail_ordered = sorted(failure_idx)
        fail_out: list[str] = []
        fprev = -1
        for idx in fail_ordered:
            if fprev >= 0 and idx > fprev + 1:
                fail_out.append(f"... [{idx - fprev - 1} lines elided] ...")
            fail_out.append(lines[idx])
            fprev = idx
        head_text, head_count = _clip_lines_with_count(fail_out, head_budget)
    else:
        head_text, head_count = _clip_lines_with_count(prioritized, head_budget)

    if head_text and tail_text:
        return f"{head_text}{sep}{tail_text}", head_count + tail_count
    return (head_text or tail_text), (head_count + tail_count)


def _compact_grep_output(lines: list[str], budget: int) -> tuple[str, int]:
    by_file: dict[str, list[str]] = {}
    other: list[str] = []
    for line in lines:
        m = _GREP_LINE_RE.match(line)
        if m:
            by_file.setdefault(m.group(1), []).append(line)
        elif line.strip():
            other.append(line)
    out: list[str] = []
    file_items = list(by_file.items())
    for fname, hits in file_items[:_MAX_GREP_FILES]:
        shown = hits[:_MAX_HITS_PER_FILE]
        out.extend(shown)
        if len(hits) > _MAX_HITS_PER_FILE:
            out.append(f"  ... ({len(hits) - _MAX_HITS_PER_FILE} more matches in {fname})")
    if len(file_items) > _MAX_GREP_FILES:
        rest_files = file_items[_MAX_GREP_FILES:]
        rest_hits = sum(len(hits) for _, hits in rest_files)
        sample = ", ".join(f"{f}({len(h)})" for f, h in rest_files[:8])
        suffix = ", ..." if len(rest_files) > 8 else ""
        out.append(f"... [+{rest_hits} matches across {len(rest_files)} more files: {sample}{suffix}]")
    if other:
        out.extend(other[:10])
    return _clip_lines_with_count(out, budget)


def _compact_generic_output(lines: list[str], budget: int) -> tuple[str, int]:
    total = len(lines)
    if total == 1:
        # Single huge line (e.g., minified JSON/JS): slice head + tail cleanly.
        raw = lines[0]
        half = max((budget - 40) // 2, 200)
        elided_chars = max(0, len(raw) - half * 2)
        return f"{raw[:half]}\n... [{elided_chars:,} chars elided] ...\n{raw[-half:]}", 1
    if total <= _HEAD_LINES + _TAIL_LINES:
        # Do not overlap head and tail; take a clean non-overlapping split within char budget.
        mid = total // 2
        head_lines = lines[:mid]
        tail_lines = lines[mid:]
        tail_text, tail_count = _tail_within_budget(tail_lines, budget // 2)
        sep = "\n... [middle elided] ...\n"
        head_text, head_count = _clip_lines_with_count(head_lines, max(budget - len(tail_text) - len(sep), 200))
        return f"{head_text}{sep}{tail_text}", min(total, head_count + tail_count)
    head_lines = lines[:_HEAD_LINES]
    tail_lines = lines[-_TAIL_LINES:]
    elided = total - len(head_lines) - len(tail_lines)
    marker = f"\n... [{elided} lines elided] ...\n"
    tail_text, tail_count = _tail_within_budget(tail_lines, budget // 2)
    head_text, head_count = _clip_lines_with_count(head_lines, max(budget - len(tail_text) - len(marker), 200))
    return f"{head_text}{marker}{tail_text}", head_count + tail_count


def _looks_like_grep(lines: list[str]) -> bool:
    sample = [line for line in lines[:80] if line.strip()]
    if len(sample) < 10:
        return False
    hits = sum(1 for line in sample if _GREP_LINE_RE.match(line))
    return hits * 2 >= len(sample)


def _strip_ansi_and_progress(text: str) -> str:
    """Strip ANSI color escapes and collapse carriage-return progress-bar overwrites."""
    if "\x1b" in text:
        text = _ANSI_ESCAPE_RE.sub("", text)
    if "\r" in text:
        cleaned_lines: list[str] = []
        for raw_line in text.split("\n"):
            if "\r" in raw_line:
                parts = [p for p in raw_line.split("\r") if p]
                cleaned_lines.append(parts[-1] if parts else "")
            else:
                cleaned_lines.append(raw_line)
        text = "\n".join(cleaned_lines)
    return text


def _compact_git_output(lines: list[str], budget: int) -> tuple[str, int]:
    """Preserve git diff file headers/hunks or git status section headers within budget."""
    kept: list[str] = []
    hunk_lines = 0
    for line in lines:
        if line.startswith(("diff --git ", "--- ", "+++ ", "@@ ", "On branch ", "HEAD ", "Changes ", "Untracked ")):
            kept.append(line)
            hunk_lines = 0
        elif hunk_lines < 8:
            kept.append(line)
            hunk_lines += 1
        elif hunk_lines == 8:
            kept.append("... [hunk truncated] ...")
            hunk_lines += 1
    return _clip_lines_with_count(kept, budget)


def _compact_build_output(lines: list[str], budget: int) -> tuple[str, int]:
    """Keep build/install warnings, errors, and final summary lines while stripping progress spam."""
    total = len(lines)
    tail_lines = lines[max(0, total - 15) :]
    tail_text, tail_count = _tail_within_budget(tail_lines, min(budget // 3, 700))
    tail_start = max(0, total - tail_count)
    sep = "\n... [build progress elided] ...\n"
    head_budget = max(budget - len(tail_text) - len(sep), 300)
    # Keep the original order when it fits. Under pressure, move errors and
    # their compiler locations together ahead of warnings and progress.
    selected: list[tuple[bool, str]] = []
    for i in range(tail_start):
        line = lines[i]
        if _BUILD_FAILURE_RE.search(line):
            selected.append((True, line))
            if i + 1 < tail_start and lines[i + 1].lstrip().startswith("-->"):
                selected.append((True, lines[i + 1]))
        elif _BUILD_SIGNAL_RE.search(line):
            selected.append((False, line))
    if sum(len(line) + 1 for _, line in selected) - 1 > head_budget:
        selected.sort(key=lambda item: not item[0])
    signals = [line for _, line in selected] or lines[: min(10, tail_start)]
    head_text, head_count = _clip_lines_with_count(signals, head_budget)
    if head_text and tail_text:
        return f"{head_text}{sep}{tail_text}", head_count + tail_count
    return (head_text or tail_text), (head_count + tail_count)


def _compact_json_body(raw_body: str, budget: int) -> tuple[str, int] | None:
    stripped = raw_body.strip()
    if not stripped or stripped[0] not in "{[":
        return None
    try:
        parsed = json.loads(stripped)
    except (ValueError, TypeError, RecursionError):
        return None
    if isinstance(parsed, list):
        summary_lines = [f"JSON array ({len(parsed)} items):"]
        for idx, item in enumerate(parsed[:5]):
            preview = json.dumps(item, ensure_ascii=False)
            if len(preview) > 220:
                preview = preview[:217] + "..."
            summary_lines.append(f"  [{idx}] {preview}")
        if len(parsed) > 5:
            summary_lines.append(f"  ... ({len(parsed) - 5} more items)")
        return _clip_lines_with_count(summary_lines, budget)
    if isinstance(parsed, dict):
        keys = list(parsed.keys())
        summary_lines = [f"JSON object ({len(keys)} keys: {', '.join(str(k) for k in keys[:12])}):"]
        for key in keys[:10]:
            preview = json.dumps(parsed[key], ensure_ascii=False)
            if len(preview) > 220:
                preview = preview[:217] + "..."
            summary_lines.append(f"  {key}: {preview}")
        if len(keys) > 10:
            summary_lines.append(f"  ... ({len(keys) - 10} more keys)")
        return _clip_lines_with_count(summary_lines, budget)
    return None


def compact_text(
    text: str,
    *,
    tool_name: str,
    omh_home: str = "",
    session_id: str = "",
    tool_call_id: str = "",
    min_chars: int = COMPACT_MIN_CHARS,
    min_lines: int = COMPACT_MIN_LINES,
    max_chars: int = MAX_COMPACT_CHARS,
    strip_short_ansi: bool = False,
) -> str | None:
    """Compact an oversized raw output string, preserving any trailing OMH directives."""
    raw_body, omh_suffix = _split_omh_suffix(text)
    cleaned_body = _strip_ansi_and_progress(raw_body)
    lines = cleaned_body.splitlines()
    if len(cleaned_body) < min_chars and len(lines) < min_lines:
        if strip_short_ansi and len(cleaned_body) + 256 < len(raw_body):
            return cleaned_body + omh_suffix
        return None
    footer_reserve = 280
    body_budget = max(max_chars - footer_reserve, 800)
    if _TEST_MARKER_RE.search(cleaned_body):
        body, kept = _compact_test_output(lines, body_budget)
        kind = "test"
    elif tool_name == "search_files" or _looks_like_grep(lines):
        body, kept = _compact_grep_output(lines, body_budget)
        kind = "search"
    elif _GIT_DIFF_MARKER_RE.search(cleaned_body) or _GIT_STATUS_MARKER_RE.search(cleaned_body):
        body, kept = _compact_git_output(lines, body_budget)
        kind = "git"
    elif _BUILD_LOG_MARKER_RE.search(cleaned_body) or _COMPILER_ERROR_RE.search(cleaned_body):
        body, kept = _compact_build_output(lines, body_budget)
        kind = "build"
    else:
        json_compacted = _compact_json_body(cleaned_body, body_budget)
        if json_compacted is not None:
            body, kept = json_compacted
            kind = "json"
        else:
            body, kept = _compact_generic_output(lines, body_budget)
            kind = "output"
    spill, truncated = _write_spill_file(cleaned_body, omh_home=omh_home, session_id=session_id, tool_call_id=tool_call_id)
    if spill:
        label = f"First {_MAX_SPILL_BYTES // 1024}KB saved to" if truncated else "Full output saved to"
        pointer = f" {label} {spill} (inspect with read_file offset/limit)."
    else:
        pointer = ""
    footer = (
        f"\n[OMH {kind} compacted: {kept}/{len(lines)} lines, "
        f"{len(raw_body):,} -> {len(body):,} chars.{pointer}]"
    )
    compacted = body + footer + omh_suffix
    return compacted if len(body + footer) < len(raw_body) else None


def compact_large_tool_output(
    *,
    tool_name: object,
    result: object,
    session_id: object = "",
    tool_call_id: object = "",
    omh_home: str = "",
    hermes_home: str = "",
) -> str | None:
    """``transform_tool_result`` pass: compact oversized outputs with local-adaptive budgets."""
    name = str(tool_name or "")
    local_active = is_local_profile_active(hermes_home or None)
    allowed_tools = LOCAL_COMPACTABLE_TOOLS if local_active else COMPACTABLE_TOOLS
    if name not in allowed_tools or not isinstance(result, str) or not result:
        return None
    if not _compaction_enabled():
        return None
    min_chars = LOCAL_COMPACT_MIN_CHARS if local_active else COMPACT_MIN_CHARS
    min_lines = LOCAL_COMPACT_MIN_LINES if local_active else COMPACT_MIN_LINES
    max_chars = LOCAL_MAX_COMPACT_CHARS if local_active else MAX_COMPACT_CHARS
    has_ansi = "\x1b" in result or "\\u001b" in result or "\\u001B" in result
    if (
        len(result) < min_chars
        and result.count("\n") < min_lines
        and result.count("\\n") < min_lines
        and not (local_active and has_ansi)
    ):
        return None
    sid = str(session_id or "")
    cid = str(tool_call_id or "")
    try:
        parsed: Any = json.loads(result)
    except (ValueError, TypeError, RecursionError):
        parsed = None
    if parsed is not None:
        if not isinstance(parsed, dict):
            return None  # Never corrupt valid non-object JSON (arrays, strings, primitives).
        # Real Hermes `web_extract` returns `{"results": [{"url": ..., "content": "..."}]}`.
        if name == "web_extract" and isinstance(parsed.get("results"), list):
            changed = False
            new_results: list[Any] = []
            for idx, item in enumerate(parsed["results"]):
                if isinstance(item, dict) and isinstance(item.get("content"), str):
                    compacted_item = compact_text(
                        item["content"],
                        tool_name=name,
                        omh_home=omh_home,
                        session_id=sid,
                        tool_call_id=f"{cid}:{idx}" if cid else str(idx),
                        min_chars=min_chars,
                        min_lines=min_lines,
                        max_chars=max_chars,
                        strip_short_ansi=local_active,
                    )
                    if compacted_item is not None:
                        new_results.append({**item, "content": compacted_item})
                        changed = True
                        continue
                new_results.append(item)
            if not changed:
                return None
            return json.dumps({**parsed, "results": new_results}, ensure_ascii=False)
        field = "output" if isinstance(parsed.get("output"), str) else ("content" if isinstance(parsed.get("content"), str) else "")
        if not field:
            return None
        compacted = compact_text(
            parsed[field],
            tool_name=name,
            omh_home=omh_home,
            session_id=sid,
            tool_call_id=cid,
            min_chars=min_chars,
            min_lines=min_lines,
            max_chars=max_chars,
            strip_short_ansi=local_active,
        )
        if compacted is None:
            return None
        updated = {**parsed, field: compacted}
        return json.dumps(updated, ensure_ascii=False)
    return compact_text(
        result,
        tool_name=name,
        omh_home=omh_home,
        session_id=sid,
        tool_call_id=cid,
        min_chars=min_chars,
        min_lines=min_lines,
        max_chars=max_chars,
        strip_short_ansi=local_active,
    )
