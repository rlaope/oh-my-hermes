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

from .local_deliverable import instruction_lines, safe_hint_path
from .local_edit_checks import patch_risk
from .local_linked_edits import (
    linked_edit, may_link, missing_edits, nested_scope, repair_hint, scope_hint, single_repair_target,
)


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
_MIXED_READ = (
    "[OMH] Follow the requested file operations and order. Otherwise call read_file directly on "
    "the named target. Send tool calls without narration."
)
_MIXED_EDIT = (
    "[OMH] Follow the requested operations and order. When ready to edit, call patch directly "
    "with a short unique old_string. Omit line numbers. No narration."
)
_EDIT = (
    "[OMH] Call patch without narration. Use the shortest unique exact old_string. "
    "Include context for repeated text. Skip unchanged blocks and default arguments. "
    "Preserve unrelated code."
)
_PRESERVE_INPUT = _EDIT + " Omit the displayed line numbers. Keep caller-owned inputs unchanged."
_REPAIR_INPUT = (
    "[OMH] First design a simple algorithm that satisfies every requirement, including the last. "
    "Replace faulty logic as a coherent block. Preserve the signature unless the request requires a change. "
    "Preserve everything outside scope. "
    "Call patch without narration. Use an exact unique old_string. Strip LINE_NUM| prefixes from both strings. "
    "In new_string, never repeat initialization or return lines left outside old_string."
    " Keep caller-owned inputs unchanged."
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
    r"[?？]|\b(?:read[- ]?only|only read\b|dry[- ]?run|explain|review|plan only|without (?:editing|changing)|"
    r"(?:do not|don['’]t|never|no)\s+(?:edit|write|patch|modify|apply|change|touch|(?:repair|access|read|open)\b))"
    r"|\b(?:(?:do not|don['’]t|never)\s+(?:use|call|invoke|run)|without(?:\s+(?:using|calling|invoking|running))?|no)"
    r"\s+(?:(?:any|the)\s+)?(?:external\s+|file\s+)?`?(?:tools?|read_file|patch|write_file|search_files)\b"
    r"|\bno +file +(?:edits?|changes?|modifications?|writes?)\b(?! +(?:outside|except|beyond)\b)"
    r"|\b(?:do not|don['’]t|never) +make +(?:any +)?(?:file +)?(?:edits?|changes?|modifications?)\b"
    r"(?! +to +(?:any +)?(?:other +files|(?:the +)?(?:input|values?))(?:[.!](?: |$)|$))"
    r"|\b(?:show|provide|suggest) +(?:only +(?:a |the )?(?:diff|patch)|(?:a |the )?(?:diff|patch) +only)\b"
    r"|\bonly +(?:inspect|suggest +changes)\b|\bwithout +applying +(?:it|(?:the +)?(?:patch|diff|changes))\b"
    r"|\bwait +for +me +to +(?:approve|confirm)\b"
    r"|\bwithout\s+(?:accessing|reading|opening)\b"
    r"|\bwithout\s+(?:touching|modifying)\s+(?:(?:any|the|that)\s+)?(?:(?:local|project)\s+)?"
    r"(?:files?|workspace|repo(?:sitory)?|disk|`?[\w./-]{1,140}\.[a-z0-9]{1,16})\b"
    r"|\b(?:no file access|(?:use only|using only|work only from|rely only on) "
    r"(?:this |(?:the )?(?:provided|supplied|pasted|inline) )(?:source|code|snippet|text))\b"
    r"|\b(?:ask(?: me)?|confirm) +(?:first|before)\b|\b(?:approval|permission|confirmation) +(?:first|required)\b"
    r"|\b(?:ask for|wait for|after|until|without|require|get|obtain|with) +"
    r"(?:my |user |explicit |prior )*(?:approval|confirmation|permission|OK)\b"
    r"|\b(?:after|until|unless) +I +(?:approve|confirm)\b"
    r"|(?:읽기 전용|검토만|설명만|하지\s*마|지\s*말|승인\s*받|승인\s*후|먼저\s*물어)"
    r"|(?:^|[.!:,] +)(?:(?:파일|코드|소스|저장소)(?:을|를|은|는)? *)?(?:수정|변경|편집|쓰기|열람|읽기)(?:은|는|을|를)? *"
    r"(?:금지|없이|하면 *안 *(?:돼|됩|된))"
    r"|(?:도구|툴|파일\s*접근)\s*(?:사용\s*)?(?:없이|금지)", re.I,
)
_OTHER_FILES = re.compile(
    r"(?:^|(?<=[.!]) )(?:do not|don['’]t|never) (?:edit|change|modify|touch) "
    r"(?:any )?other files[.!](?= |$)", re.I,
)
_INPUT_COLLECTION = re.compile(
    r"(?:^|(?<=[.!]) )(?:do not|don['’]t|never) (?:modify|change) the input "
    r"(?:list|array|sequence|dictionary|mapping|set)(?=[.!](?: |$))", re.I,
)
_FUNCTION_EDIT = re.compile(
    r"^(?:please )?(?:fix|correct|update|edit|modify|implement|refactor) "
    r"(`?)(?P<name>[a-z_]\w*)\((?P<params>[a-z_]\w*(?:, *[a-z_]\w*)*)\)\1 in "
    r"(`?)(?P<path>[\w./-]{1,140}\.py)\4(?=[.!](?: |$)|$)", re.I,
)
_SOURCE = re.compile(r"(?<![\w./~\\:-])([\w./-]{1,140}\.(?:pyi?|json))(?=[` ,!]|\.(?: |$)|$)", re.I)
_READ_THEN_EDIT = re.compile(r"^(?:please )?read [\w./-]+ and (?:fix|repair|edit|update) ", re.I)


def _named_edit(text: str) -> bool:
    """Require a named target in the imperative itself, not in a later example."""
    for clause in re.split(r"[.!] +", text):
        if prefix := _READ_THEN_EDIT.match(clause):
            clause = clause[prefix.end():]
        elif not (_CHANGE.match(clause) or _NAMED_CHANGE.match(clause)):
            continue
        if any(safe_hint_path(path) for path in _SOURCE.findall(clause)):
            return True
    return False


_PATCH_EXISTING = re.compile(
    r"^(?:please +)?(?:in +[`\w./-]+,? +)?(?:fix|repair|correct|edit|update|modify|refactor|change)\b", re.I,
)
_OTHER_OPERATION = re.compile(
    r"\b(?:search_files|write_file|search|find|grep|locate|discover|scan|overwrite|create|generate|rename|"
    r"move|delete|write|add|save|copy|emit|export|persist|duplicate|store|produce|make|print|"
    r"look +(?:up|for)|list +files|replace +the +(?:entire|whole) +file)\b", re.I,
)
_INDIRECT_EDIT = re.compile(
    r"\b(?:hypothetical|suppose|imagine|sample (?:task|request|prompt)|"
    r"(?:do not|don['’]t|never|without|no) +(?:repair|repairs|repairing))\b", re.I,
)


_FUNCTION_SITE = re.compile(
    r"\b[a-z_]\w{0,63}\((?:[a-z_]\w{0,63}(?:, *[a-z_]\w{0,63}){0,15})?\) +in +@", re.I,
)


def _function_list(listed: str, count: int) -> bool:
    """Bind every named function to its own file, with no unpaired references."""
    reduced, matches = _FUNCTION_SITE.subn("@", listed)
    return (matches == count
            and bool(re.fullmatch(r"(?:please +)?(?:fix|repair|correct) +@(?:, +@)*,? +and +@"
                                  r"(?: +for +[a-z][\w -]{0,79})?", reduced, re.I))
            and not re.search(r"\b(?:context|comparison|only|illustration|reading|inspection)\b", reduced, re.I))


def _focused_targets(text: str) -> list[str]:
    """Bind each path to the same imperative, including one after a symptom description."""
    paths = _SOURCE.findall(text)
    if (not 1 <= len(paths) <= 4 or not all(map(safe_hint_path, paths))
            or len(paths) > 1 and (len(set(paths)) != len(paths) or not all(p.endswith(".py") for p in paths))
            or re.findall(r"(?<![\w./-])[\w./-]+\.[a-z][a-z0-9]{0,11}\b", text, re.I) != paths
            or _INDIRECT_EDIT.search(text)
            or re.search(r"\b(?:do not|don['’]t|never) +(?:access|read|open)\b", text, re.I)):
        return []
    for clause in re.split(r"[.!] +", text):
        # An example can specify expected behavior after a direct command.
        # An example that introduces the command cannot establish intent.
        if re.search(r"\bexamples?\b", clause, re.I):
            return []
        if _PATCH_EXISTING.match(clause) and _SOURCE.findall(clause) == paths:
            if len(paths) > 1:
                listed = _SOURCE.sub("@", clause.rstrip(".!")).replace("`", "")
                if (not (_function_list(listed, len(paths)) or re.fullmatch(
                        r"(?:please +)?(?:fix|repair|correct) +[^.!?@]*@(?:, +@)*,? +and +@", listed, re.I))
                        or re.search(r"\b(?:except|exclude|ignore|skip|reference|preserve|leave|keep)\b", listed, re.I)):
                    return []
            return paths
    return []


def _focused_target(text: str) -> str:
    """Only single-target edits may change the visible tool inventory."""
    paths = _focused_targets(text)
    return paths[0] if len(paths) == 1 else ""


def _keep_file_operations(instruction: str) -> bool:
    # A verb in the target path is a filename. A verb elsewhere might
    # request another operation. Preserve the entire inventory in that case.
    return bool(_OTHER_OPERATION.search(_SOURCE.sub(" ", instruction)))


def focused_edit_tools(compact: list[dict], messages: list) -> list[dict] | None:
    """Opt-in projection after file_step_hint has validated the stock declarations.

    Only offer the two existing-file operations on a direct, named repair.
    A user turn asking for discovery or creation keeps the full inventory.
    """
    instruction = _edit_request(messages, focused=True)
    if not _focused_target(instruction) or _keep_file_operations(instruction):
        return None
    selected = [tool for tool in compact if tool["function"]["name"] in {"read_file", "patch"}]
    return selected if len(selected) == 2 and len(compact) > 2 else None


def _edit_request(messages: list, *, other_file_excluded: bool = False, focused: bool = False) -> str:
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
        # Keep all review and authorization vetoes below, even when a
        # focused repair follows an introductory sentence.
        named = focused and bool(_focused_targets(text))
        if not named and not edit and not (_READ_THEN_EDIT.match(text) and _named_edit(text)):
            return ""
        # "Do not edit other files." scopes an explicit named edit. Keep
        # the original instruction intact, including every other veto.
        review = text
        if (not other_file_excluded and (_OTHER_FILES.search(text) or _INPUT_COLLECTION.search(text))
                and not re.search(r"\b(?:do not|don['’]t|never) +(access|read|open)\b", text, re.I)):
            # Only a direct Python function edit with arguments can make
            # a standalone input-collection constraint about runtime data.
            if (function := _FUNCTION_EDIT.match(text)) and safe_hint_path(function["path"]):
                review = _INPUT_COLLECTION.sub(" ", review)
            if named or _named_edit(text):
                review = _OTHER_FILES.sub(" ", review)
        return text if not _REVIEW.search(review) else ""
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


def file_step_hint(request: dict, compact: list, messages: list, *, focused: bool = False) -> str:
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
    if not isinstance(text, str) or not text or text.endswith((_READ, _EDIT, _MIXED_READ, _MIXED_EDIT, _CHECK, _CHECK_REPORT)):
        return ""
    instruction = _edit_request(messages, focused=focused)
    if not instruction:
        if tail.get("role") == "tool" and (task := _edit_request(messages, other_file_excluded=True)):
            observed: list[tuple[object, dict]] = []
            if _complete_batch(messages, observed) == "read_file" and (hint := nested_scope(task, observed)):
                return "[OMH] Respect the file exclusion. " + hint
        return ""
    # A named repair may mention other operations. Keep guidance separate
    # from tool selection so the model can act without a long prose preface.
    mixed = focused and _focused_target(instruction) and _keep_file_operations(instruction)
    if tail.get("role") == "user":
        return _MIXED_READ if mixed else _READ
    if tail.get("role") != "tool":
        return ""
    items: list[tuple[object, dict]] = []
    batch = _complete_batch(messages, items)
    if batch == "read_file":
        if mixed:
            # Keep discovery and creation available. A verb with more than
            # one meaning should not suppress warnings about code already read.
            risk = repair_hint(instruction, items, focused=True)
            return _MIXED_EDIT + (" " + risk if risk else "")
        link = linked_edit(instruction, items)
        hint = link.hint if link else scope_hint(instruction, items)
        if hint:
            return "[OMH] " + hint
        if _INPUT_COLLECTION.search(instruction):
            if (re.match(r"^(?:please )?(?:fix|correct) ", instruction, re.I)
                    and not re.search(r"\b(?:signature|parameters?|arguments?|rename)\b", instruction, re.I)
                    and (target := _FUNCTION_EDIT.match(instruction))
                    and single_repair_target(instruction, items, target)):
                return _REPAIR_INPUT
            return _PRESERVE_INPUT
        if risk := repair_hint(instruction, items, focused=focused):
            if focused:
                if len(items) > 1 and len(items) == len(_focused_targets(instruction)):
                    return ("[OMH] " + risk + " Check each requested function separately. Patch each bug with "
                            "unique context and changed logic. Skip identical replacements. No narration.")
                return ("[OMH] " + risk + " Derive the algorithm from the requirements. "
                        "Call patch directly. Use concise code and replace only faulty logic with unique context.")
            return ("[OMH] " + risk + " Implement every requirement in the simplest correct code. "
                    "Call patch now. Only the differing lines with unique context. No narration.")
        if focused and _focused_target(instruction).endswith(".py"):
            return ("[OMH] Check the requirements and restrictions. Trace an edge case. "
                    "Use patch with unique exact old_string, no line numbers or narration. Preserve unrelated code.")
        return _EDIT
    if batch != "patch":
        return ""
    check = _CHECK_REPORT if _REPORT.search(instruction) else _CHECK
    linked = may_link(instruction)
    if not focused and not linked:
        return check
    # Reconcile only a first patch following complete reads. A diff is
    # evidence for its own hunks, never for the rest of the workspace.
    before = messages[-(len(items) + 11):-(len(items) + 1)]
    reads: list[tuple[object, dict]] = []
    if (_complete_batch(before, reads) == "read_file" and len(before) >= len(reads) + 2
            and isinstance(before[-len(reads) - 2], dict) and before[-len(reads) - 2].get("role") == "user"):
        if focused and (issue := patch_risk(instruction, reads, items, targets=_focused_targets(instruction))):
            return "[OMH] " + issue + " Check the corrected diff. Never claim unrun tests."
        link = linked_edit(instruction, reads) if linked else None
        if link:
            missing = missing_edits(link, items)
            if missing:
                return ("[OMH] The diff does not show " + " or ".join(missing)
                        + ". Check both sides of the requested edit before finishing.")
    return check
