"""Shorter descriptions for reviewed Hermes file tools on local chat requests.

These are wire shapes from Hermes Agent 3158e077, tools/builtin/files/tool.py,
and 297552a9 / 3b421578, tools/file_tools.py.
Keep the complete original declarations here so a changed host instruction,
a model-specific extension or a same-named third-party tool opts itself out.
The search note is a property of the host, independent of the plugin's OS.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .local_deliverable import instruction_lines
from .local_linked_edits import linked_edit, may_link, missing_edits, nested_scope, scope_hint


def _tool(name: str, description: str, required: list[str], properties: dict) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
    }


_MAC_NOTE = (
    " On macOS, broad searches above the user home automatically skip TCC-protected folders (Desktop, "
    "Documents, Downloads, Library, Movies, Music, Pictures); target one directly when access is "
    "intentional."
)

_STOCK = {
    "patch": _tool(
        "patch",
        "Targeted find-and-replace edits in files. Use this instead of sed/awk in terminal. Uses fuzzy "
        "matching (9 strategies) so minor whitespace/indentation differences won't break it. Returns a "
        "unified diff. Auto-runs syntax checks after editing. Finds a unique string and replaces it.",
        ["path", "old_string", "new_string"],
        {
            "path": {"type": "string", "description": "File path to edit."},
            "old_string": {
                "type": "string",
                "description": (
                    "Exact text to find and replace. Must be unique in the file unless replace_all=true. Include "
                    "surrounding context lines to ensure uniqueness."
                ),
            },
            "new_string": {
                "type": "string",
                "description": (
                    "Changed replacement text; it must differ from old_string. Pass empty string '' to delete the "
                    "matched text."
                ),
            },
            "replace_all": {
                "type": "boolean",
                "description": "Replace all occurrences instead of requiring a unique match",
                "default": False,
            },
        },
    ),
    "read_file": _tool(
        "read_file",
        "Read a text file with line numbers and pagination, or list a directory. Use this instead of "
        "cat/head/tail/ls in terminal. Output format: 'LINE_NUM|CONTENT'. Reads exceeding ~100K characters "
        "are truncated on a line boundary and return a next_offset; continue with offset to read the rest. "
        "Documents auto-extract to readable text: .ipynb, Office (.docx/.xlsx/.pptx and legacy "
        ".doc/.ppt/.xls), PDF (text layer), OpenDocument, RTF, EPUB, SQLite (.db/.sqlite: schema, row "
        "counts, first rows). Cannot read images/binary — use vision_analyze for images.",
        ["path"],
        {
            "path": {
                "type": "string",
                "description": (
                    "File to read, or a directory to list with each entry's type and size (absolute, relative, or ~/path)"
                ),
            },
            "offset": {
                "type": "integer",
                "description": "Line number to start reading from (1-indexed); negative reads the last N lines",
                "default": 1,
            },
            "limit": {
                "type": "integer",
                "description": (
                    "Maximum number of lines to read. Reads are additionally capped at a ~100K-character budget with a "
                    "next_offset continuation."
                ),
                "default": 2000,
                "maximum": 2000,
            },
        },
    ),
    "search_files": _tool(
        "search_files",
        "Search file contents or find files by name. Use this instead of grep/rg/find/ls in terminal. "
        "Ripgrep-backed, faster than shell equivalents.",
        ["pattern"],
        {
            "pattern": {
                "type": "string",
                "description": "Regex for content search; glob (e.g. '*.py', '*config*') for file search.",
            },
            "target": {
                "type": "string",
                "enum": ["content", "files"],
                "description": "'content' searches inside files, 'files' finds files by name.",
                "default": "content",
            },
            "path": {"type": "string", "description": "Directory or file to search in.", "default": "."},
            "file_glob": {
                "type": "string",
                "description": "Content search only: filter files by pattern (e.g. '*.py').",
            },
            "limit": {"type": "integer", "description": "Maximum number of results.", "default": 50},
            "offset": {"type": "integer", "description": "Skip first N results for pagination.", "default": 0},
            "order": {
                "type": "string",
                "enum": ["discovery", "modified"],
                "description": (
                    "File search only: 'discovery' is fast bounded traversal order; 'modified' is exact global "
                    "newest-first and may scan the full tree."
                ),
                "default": "discovery",
            },
            "output_mode": {
                "type": "string",
                "enum": ["content", "files_only", "count"],
                "description": (
                    "Content search only: 'content' shows matching lines with line numbers, 'files_only' lists file "
                    "paths, 'count' shows match counts per file."
                ),
                "default": "content",
            },
            "context": {
                "type": "integer",
                "description": "Content search only: lines of context before and after each match.",
                "default": 0,
            },
        },
    ),
    "write_file": _tool(
        "write_file",
        "Write content to a file, completely replacing existing content. Use this instead of echo/cat "
        "heredoc in terminal. Creates parent directories automatically. OVERWRITES the entire file — use "
        "'patch' for targeted edits. For an EXISTING file, call read_file first: write_file refuses (file "
        "untouched) when this task has no current full read/write of the file or the file changed on disk "
        "since; on refusal, read_file, merge, then retry. Auto-runs syntax checks on .py/.json/.yaml/.toml "
        "and other linted languages; only NEW errors introduced by this write are surfaced (pre-existing "
        "errors are filtered out). The result's verified:true means the on-disk content hash was confirmed — "
        "do NOT re-read the file to check the write landed.",
        ["path", "content"],
        {
            "path": {
                "type": "string",
                "description": "Path to the file to write (will be created if it doesn't exist, overwritten if it does)",
            },
            "content": {"type": "string", "description": "Complete content to write to the file"},
        },
    ),
}

def _legacy(name: str, description: str, **fields: str) -> dict:
    """Build a reviewed older declaration once, sharing unchanged field constraints."""
    params = _STOCK[name]["function"]["parameters"]
    properties = {
        key: {**spec, "description": fields.get(key, spec["description"])}
        for key, spec in params["properties"].items()
    }
    if name == "read_file":
        properties["offset"]["minimum"] = 1
    return _tool(name, description, params["required"], properties)


_SEARCH_HEAD = _STOCK["search_files"]["function"]["description"]
_SEARCH_DETAIL = (
    "\n\nContent search (target='content'): Regex search inside files. Output modes: full matches with line "
    "numbers, file paths only, or match counts.\n\nFile search (target='files'): Find files by glob pattern "
    "(e.g., '*.py', '*config*'). Also use this instead of ls. Discovery order is the fast bounded default; "
    "exact global newest-first order is an explicit opt-in and may scan the full tree."
)
_LEGACY = {
    "patch": _legacy(
        "patch", _STOCK["patch"]["function"]["description"],
        replace_all="Replace all occurrences instead of requiring a unique match (default: false)",
    ),
    "read_file": _legacy(
        "read_file",
        "Read a text file with line numbers and pagination. Use this instead of cat/head/tail in terminal. "
        "Output format: 'LINE_NUM|CONTENT'. Suggests similar filenames if not found. Use offset and limit "
        "for large files. Reads exceeding ~100K characters are truncated on a line boundary and return a "
        "next_offset; continue with offset to read the rest. Documents auto-extract to readable text: .ipynb, "
        "Office (.docx/.xlsx/.pptx and legacy .doc/.ppt/.xls), PDF (text layer), OpenDocument, RTF, EPUB, "
        "SQLite (.db/.sqlite: schema, row counts, first rows). Cannot read images/binary — use vision_analyze for images.",
        path="Path to the file to read (absolute, relative, or ~/path)",
        offset="Line number to start reading from (1-indexed, default: 1)",
        limit="Maximum number of lines to read (default: 2000, max: 2000). Reads are additionally capped "
              "at a ~100K-character budget with a next_offset continuation.",
    ),
    "search_files": _legacy(
        "search_files", _SEARCH_HEAD + _SEARCH_DETAIL,
        pattern="Regex pattern for content search, or glob pattern (e.g., '*.py') for file search",
        target="'content' searches inside file contents, 'files' searches for files by name",
        path="Directory or file to search in (default: current working directory)",
        file_glob="Filter files by pattern in grep mode (e.g., '*.py' to only search Python files)",
        limit="Maximum number of results to return (default: 50)",
        offset="Skip first N results for pagination (default: 0)",
        order="File-search order: 'discovery' is fast bounded traversal order; 'modified' is exact global "
              "newest-first and may scan the full tree; ignored for content",
        output_mode="Output format for grep mode: 'content' shows matching lines with line numbers, "
                    "'files_only' lists file paths, 'count' shows match counts per file",
        context="Number of context lines before and after each match (grep mode only)",
    ),
}
# The older macOS note sits before the examples. Match its position too.
_MAC_SEARCH = {
    _SEARCH_HEAD + _MAC_NOTE + tail: {
        **tool, "function": {**tool["function"], "description": _SEARCH_HEAD + _MAC_NOTE + tail},
    }
    for tool, tail in ((_STOCK["search_files"], ""), (_LEGACY["search_files"], _SEARCH_DETAIL))
}
_LEGACY_READ_SHORT = (
    "Read LINE_NUM|CONTENT. At ~100K characters continue with offset=next_offset. "
    "Extracts notebooks, Office, PDF text, OpenDocument, RTF, EPUB and SQLite. "
    "No binary. Use vision_analyze for images.",
    {"path": "File, absolute, relative or ~/path.", "offset": "First line (1-based).", "limit": "Maximum lines."},
)

_SHORT = {
    "patch": (
        "Edit with a unique exact match. On multiple hits, include the whole target line and enough "
        "context. No line argument. Check the returned diff and syntax result.",
        {
            "path": "File to edit.",
            "old_string": "Unique text copied without line numbers.",
            "new_string": "Different text, empty to delete.",
            "replace_all": "Only if every occurrence should change.",
        },
    ),
    "read_file": (
        "Read LINE_NUM|CONTENT or list a directory. At ~100K characters continue with offset=next_offset. "
        "Extracts notebooks, Office, PDF text, OpenDocument, RTF, EPUB and SQLite. "
        "No binary. Use vision_analyze for images.",
        {
            "path": "File or directory, absolute, relative or ~/path.",
            "offset": "First line (1-based), negative for last N.",
            "limit": "Maximum lines.",
        },
    ),
    "search_files": (
        "Search contents or filenames with ripgrep.",
        {
            "pattern": "Content regex or filename glob.",
            "target": "Search text or names.",
            "path": "File or directory.",
            "file_glob": "Content search file filter.",
            "limit": "Max results.",
            "offset": "Results to skip.",
            "order": "Files only. Discovery is bounded, modified scans for newest first.",
            "output_mode": "Content only. Lines, paths or counts per file.",
            "context": "Content only. Lines before and after each match.",
        },
    ),
    "write_file": (
        "OVERWRITES whole file, creates parents. Prefer patch for edits. First read existing files fully. "
        "Stale or missing full read/write refuses without changes. On refusal read_file, merge, retry. "
        "Syntax checks show only new errors. verified:true confirms the disk hash. Do not reread to confirm.",
        {"path": "Destination file.", "content": "Entire file."},
    ),
}


def _matches(value: Any, expected: Any) -> bool:
    """Walk only the finite stock shape. JSON booleans must not match integers."""
    if type(value) is not type(expected):
        return False
    if isinstance(expected, dict):
        return len(value) == len(expected) and all(
            _matches(value.get(key), item) for key, item in expected.items()
        )
    if isinstance(expected, list):
        return len(value) == len(expected) and all(_matches(a, b) for a, b in zip(value, expected))
    return value == expected


def _compact(tool: object) -> dict | None:
    if type(tool) is not dict or type(function := tool.get("function")) is not dict:
        return None
    name = function.get("name")
    if type(name) is not str or name not in _STOCK:
        return None
    description, hints = _SHORT[name]
    if (name == "search_files" and type(function.get("description")) is str
            and (mac := _MAC_SEARCH.get(function["description"])) is not None):
        if not _matches(tool, mac):
            return None
        description += " On macOS, broad searches above home skip TCC-protected folders. Target them only intentionally."
    elif not _matches(tool, _STOCK[name]):
        if name not in _LEGACY or not _matches(tool, _LEGACY[name]):
            return None
        if name == "read_file":
            description, hints = _LEGACY_READ_SHORT

    params = function["parameters"]
    properties = {
        key: {**spec, "description": hints[key]} for key, spec in params["properties"].items()
    }
    return {
        **tool,
        "function": {
            **function,
            "description": description,
            "parameters": {**params, "properties": properties},
        },
    }


def compact_file_tools(tools: object) -> list | None:
    """Copy on the first match. Retain all tools, their order and validation fields."""
    if type(tools) is not list or len(tools) > 256:
        return None
    result = None
    for index, tool in enumerate(tools):
        replacement = _compact(tool)
        if replacement is not None:
            if result is None:
                result = list(tools)
            result[index] = replacement
    return result


_READ = (
    "[OMH] Call read_file directly on the named targets together, then patch. "
    "Omit default arguments. No narration between calls."
)
_EDIT = (
    "[OMH] Call patch without narration. Use the shortest unique exact old_string. "
    "Include context for repeated text. Skip unchanged blocks and default arguments. "
    "Preserve unrelated code."
)
_CHECK_DIFF = "[OMH] Check every requested change against the diff. Never claim unrun tests. "
_CHECK = _CHECK_DIFF + "If complete, summarize the change in 8 words or fewer unless more was requested."
_CHECK_REPORT = _CHECK_DIFF + "If complete, give the requested details in the requested format."
_REPORT = re.compile(
    r"\b(?:reply|response|summary|rationale|changed_paths|in detail|changelog)\b"
    r"|(?:^|[.!]\s+)(?:please +)?(?:show|list|report|describe|summarize)\b"
    r"|\b(?:include|provide|give|return|output) +(?:me +)?(?:(?:a|the|full|detailed) +)*"
    r"(?:diff|table|report|json|details|list of changes)\b|(?:자세히|상세히|요약|보고서|변경\s*목록)", re.I,
)

# A cue to offer a shorter workflow, never permission to edit. Scope this to
# direct requests. Questions, examples and review turns keep the host prompt.
_CHANGE = re.compile(
    r"(?:^|[.!]\s+)(?:please\s+)?"
    r"(?:in [^\n,]{1,160},\s*|in \x60?[\w./-]{1,150}\.[\w-]{1,16}\x60?\s+)?"
    r"(?:add|adjust|append|apply|change|correct|edit|extend|fix|implement|insert|make|modify|"
    r"move|patch|prepend|refactor|remove|rename|replace|set|swap|switch|update)\b"
    r"|(?:수정|변경|교체|추가|삭제|고쳐|바꿔)(?:해)?\s*(?:줘|주세요|하세요)", re.I,
)
_NAMED_CHANGE = re.compile(
    r"(?:^|[.!]\s+)(?:please\s+)?(?:in \x60?[\w./-]{1,150}\.[\w-]{1,16}\x60?,?\s+)?"
    r"(?:(?:shorten|convert)\b|use\b[^\n.!]{1,96}\bby (?:changing|editing|replacing|updating)\b)", re.I,
)
_REVIEW = re.compile(
    r"[?？]|\b(?:read[- ]?only|dry[- ]?run|explain|review|plan only|without (?:editing|changing)|"
    r"(?:do not|don't|never|no)\s+(?:edit|write|patch|modify|apply|change))"
    r"|\b(?:ask(?: me)?|confirm) +(?:first|before)\b|\b(?:approval|permission|confirmation) +(?:first|required)\b"
    r"|\b(?:ask for|wait for|after|until|without|require|get|obtain|with) +"
    r"(?:my |user |explicit |prior )*(?:approval|confirmation|permission|OK)\b"
    r"|\b(?:after|until|unless) +I +(?:approve|confirm)\b"
    r"|(?:읽기 전용|검토만|설명만|하지\s*마|지\s*말|승인\s*받|승인\s*후|먼저\s*물어)", re.I,
)


def _edit_request(messages: list, *, other_file_excluded: bool = False) -> str:
    # Bound the backwards walk and avoid treating tool output or a previous
    # user's turn as the task. No stored prompt or session state.
    for row in reversed(messages[-24:]):
        if not isinstance(row, dict):
            return ""
        if row.get("role") != "user":
            continue
        raw = row.get("content")
        if not isinstance(raw, str) or len(raw) > 8192:
            return ""
        text = " ".join(instruction_lines(raw.partition("<omh-context>")[0])).strip()
        # A requested API shape can be read-only. Keep independent
        # instructions to inspect without editing in force.
        text = re.sub(r"\b(as|to) a read-only (property|attribute|field)\b", r"\1 a \2", text, flags=re.I)
        if other_file_excluded:
            # Only a complete, standalone prohibition naming a different file.
            # Never relax the initial edit cue or suggest a write in this case.
            match = re.search(r"(?:^|(?<=[.!]) )do not edit ([\w-]+\.py)\.(?= |$)", text, re.I)
            if not match:
                return ""
            text = text[:match.start()] + text[match.end():]
            paths = re.findall(r"(?<![\w./-])([\w-]+\.py)\b", text)
            if len(paths) != 1 or paths[0].casefold() == match[1].casefold():
                return ""
        edit = _CHANGE.search(text) or (re.search(r"\b[\w-]+\.[a-z]{1,10}\b", text, re.I)
                                        and _NAMED_CHANGE.search(text))
        return text if edit and not _REVIEW.search(text) else ""
    return ""


def _shows_change(diff: object) -> bool:
    """Ignore file headers, unchanged context and no-op replacements."""
    if not isinstance(diff, str):
        return False
    removed, added = [], []
    for line in diff.splitlines():
        if line.startswith(("--- ", "+++ ")):
            continue
        if line.startswith("-"):
            removed.append(line[1:])
        elif line.startswith("+"):
            added.append(line[1:])
    return removed != added


def _clean_result(name: str, text: object) -> dict | None:
    if not isinstance(text, str) or len(text) > 16384:
        return None
    try:
        result = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(result, dict) or result.get("success", True) is not True:
        return None
    if any(result.get(k) for k in ("error", "_warning", "is_error", "approval_required", "blocked", "truncated")):
        return None
    if name == "read_file":
        valid = (isinstance(result.get("content"), str)
                 and all(result.get(k) is False for k in ("truncated", "is_binary", "is_image", "not_found")))
    else:
        paths = result.get("files_modified")
        if "files_modified" in result and not (
            isinstance(paths, list) and paths and all(isinstance(p, str) and p for p in paths)
        ):
            return None
        valid = (result.get("success") is True and not result.get("no_change")
                 and _shows_change(result.get("diff"))
                 and result.get("lint") == {"status": "ok", "output": ""})
    return result if valid else None


def _complete_batch(messages: list, items: list[tuple[object, dict]]) -> str:
    """Only a complete, homogeneous group of successful reads or patches earns a hint."""
    results = {}
    for row in reversed(messages[-9:]):
        if not isinstance(row, dict):
            return ""
        if row.get("role") != "tool":
            break
        ident = row.get("tool_call_id")
        if not isinstance(ident, str) or not ident or ident in results or row.get("is_error"):
            return ""
        results[ident] = row.get("content")
    else:
        return ""
    calls = row.get("tool_calls")
    if row.get("role") != "assistant" or not isinstance(calls, list) or len(calls) != len(results):
        return ""
    name = ""
    for call in calls:
        if not isinstance(call, dict) or not isinstance(fn := call.get("function"), dict):
            return ""
        ident = call.get("id")
        if not isinstance(ident, str) or ident not in results:
            return ""
        if not name:
            name = fn.get("name")
        if name not in ("read_file", "patch") or fn.get("name") != name:
            return ""
        result = _clean_result(name, results.pop(ident))
        if result is None:
            return ""
        items.append((fn.get("arguments"), result))
    return name


def file_step_hint(request: dict, compact: list, messages: list) -> str:
    """Guide only a file-only turn. Never infer permission from a tool result."""
    if not messages or not isinstance(messages[-1], dict) or len(compact) > len(_STOCK):
        return ""
    for layer in (request, request.get("extra_body", {})):
        if (not isinstance(layer, dict) or layer.get("tool_choice") not in (None, "auto")
                or layer.get("response_format") or layer.get("parallel_tool_calls") is False):
            return ""
    # Only a type-strict match above changes identity. Among those matches,
    # the original parameters distinguish each older declaration from the
    # current one, including both platform variants of search_files. Older
    # tools get shorter prose without newly opting into edit guidance.
    for original, shortened in zip(request["tools"], compact):
        if original is shortened:
            return ""
        fn = original["function"]
        if fn["parameters"] != _STOCK[fn["name"]]["function"]["parameters"]:
            return ""
    names = {tool["function"]["name"] for tool in compact}
    if len(names) != len(compact) or not {"read_file", "patch"} <= names:
        return ""
    tail = messages[-1]
    text = tail.get("content")
    if not isinstance(text, str) or not text or text.endswith((_READ, _EDIT, _CHECK, _CHECK_REPORT)):
        return ""
    instruction = _edit_request(messages)
    if not instruction:
        if tail.get("role") == "tool" and (task := _edit_request(messages, other_file_excluded=True)):
            observed: list[tuple[object, dict]] = []
            if _complete_batch(messages, observed) == "read_file" and (hint := nested_scope(task, observed)):
                return "[OMH] Respect the file exclusion. " + hint
        return ""
    if tail.get("role") == "user":
        return _READ
    if tail.get("role") != "tool":
        return ""
    items: list[tuple[object, dict]] = []
    batch = _complete_batch(messages, items)
    if batch == "read_file":
        link = linked_edit(instruction, items)
        hint = link.hint if link else scope_hint(instruction, items)
        return "[OMH] " + hint if hint else _EDIT
    if batch != "patch":
        return ""
    check = _CHECK_REPORT if _REPORT.search(instruction) else _CHECK
    if not may_link(instruction):
        return check
    # Reconcile only a first patch following complete reads. A diff is
    # evidence for its own hunks, never for the rest of the workspace.
    before = messages[-(len(items) + 11):-(len(items) + 1)]
    reads: list[tuple[object, dict]] = []
    if (_complete_batch(before, reads) == "read_file" and len(before) >= len(reads) + 2
            and isinstance(before[-len(reads) - 2], dict) and before[-len(reads) - 2].get("role") == "user"):
        link = linked_edit(instruction, reads)
        if link:
            missing = missing_edits(link, items)
            if missing:
                return ("[OMH] The diff does not show " + " or ".join(missing)
                        + ". Check both sides of the requested edit before finishing.")
    return check
