"""The `omh-next` contract: one suggested next user prompt, at the end of a Hermes reply.

Opt-in and off by default (`OMH_SUGGEST`, `omh theme suggest`). With it on in
`hermes` mode, `pre_llm_call` asks the model, in one short instruction, to end
its reply with a fenced block holding the one prompt the person would most
likely send next, in their language, or no block when there is no natural
next step:

    ```omh-next
    Run the tests again
    ```

`transform_llm_output` strips every such block before Hermes persists the
reply, so it never reaches the stored transcript, an export, memory or a
summary, and a surface that renders the suggestion reads it from the reply it
streamed (`visible_reply` hides it while it streams). In `state` mode no
instruction is sent and no token is spent: a surface builds the suggestion
from OMH's own state (`state_suggestion`).

A suggestion only ever fills a composer. A person sends it; nothing here or in
any surface sends it for them.

Every function here is pure and stdlib-only, with no `omh.*` import, so the
OMH TUI, and later the omher bridge and other surfaces, read one contract.
"""

from __future__ import annotations

from collections.abc import Mapping
import json
from pathlib import Path
import unicodedata

NEXT_FENCE_INFO = "omh-next"
# The most a suggestion may hold after cleaning; a longer one is no suggestion (the model ignored the contract).
MAX_SUGGESTION_CHARS = 120

# A suggestion that would run something when sent: a slash command, or a `!` line for Hermes' shell. A leading `@`
# (a path reference) stays: it names a file for the model, as any typed prompt may.
REFUSED_LEADS = ("/", "!")

SUGGEST_ENV = "OMH_SUGGEST"
MODE_HERMES = "hermes"  # the model's own block, with the state fallback under it
MODE_STATE = "state"  # OMH state only: no instruction, no token
SUGGEST_MODES = (MODE_HERMES, MODE_STATE)
# The OMH TUI's settings record, `<omh_home>/tui/theme.json` (`omh.skin_pack`, its one writer); a parity test pins
# both values to the writer's.
THEME_STORE_SCHEMA = "omh_tui_theme/v1"
SUGGEST_KEY = "suggest"
SUGGEST_OFF = "off"

# What a reply that held nothing but an `omh-next` block is kept as: Hermes treats an empty rewrite as no rewrite.
BLOCK_ONLY_REPLY = "(No reply text.)"

# The platforms whose surface renders and strips the block while it streams. Phase one: the OMH TUI only.
RENDERED_PLATFORMS = frozenset({"tui"})

INSTRUCTION = (
    "[OMH next prompt] If there is one natural next message the user would likely send you after this reply, end "
    "the reply with a fenced code block whose info string is omh-next, holding only that message: one line, at "
    "most 120 characters, in the user's language, written as the user would type it. If there is no natural next "
    "step, write no such block. Never mention the block."
)

_FENCE_PREFIX = "```" + NEXT_FENCE_INFO


def _is_open_line(line: str) -> bool:
    return line.strip() == _FENCE_PREFIX


def _fence_marker(line: str) -> str:
    """The run of three or more backticks or tildes a line opens or closes a code fence with, or ""."""
    stripped = line.lstrip(" ")
    if len(line) - len(stripped) > 3:
        return ""
    for char in ("`", "~"):
        count = len(stripped) - len(stripped.lstrip(char))
        if count >= 3:
            return char * count
    return ""


def _blocks(text: str) -> list[tuple[int, int, str, bool]]:
    """The `omh-next` blocks outside any other code fence, as (start offset, end offset, body, closed); an
    unterminated one runs to the end of `text`."""
    found: list[tuple[int, int, str, bool]] = []
    other = ""  # the marker of the other code fence the walk is inside
    start, body = -1, []
    offset = 0
    for line in text.splitlines(keepends=True):
        bare = line.rstrip("\r\n")
        if start >= 0:
            if bare.strip() == "```":
                found.append((start, offset + len(line), "\n".join(body), True))
                start, body = -1, []
            else:
                body.append(bare)
        elif other:
            marker = _fence_marker(bare)
            if marker and marker[0] == other[0] and len(marker) >= len(other) and not bare.strip()[len(marker):]:
                other = ""
        elif _is_open_line(bare):
            start = offset
        else:
            other = _fence_marker(bare)
        offset += len(line)
    if start >= 0:
        found.append((start, len(text), "\n".join(body), False))
    return found


def clean_suggestion(raw: object) -> str:
    """`raw` as one suggestion: its first non-empty line, control and format characters dropped, runs of spaces
    folded; "" when nothing is left, it is longer than `MAX_SUGGESTION_CHARS`, or it starts with `/` or `!`."""
    if not isinstance(raw, str):
        return ""
    for line in raw.splitlines():
        kept = "".join(" " if char.isspace() else char for char in line
                       if char.isspace() or unicodedata.category(char)[0] != "C")
        words = " ".join(kept.split())
        if words:
            # A slash command or a `!` shell line is never a suggestion: Tab and Enter would run it.
            if words.startswith(REFUSED_LEADS) or len(words) > MAX_SUGGESTION_CHARS:
                return ""
            return words
    return ""


def split_next_prompt(text: object, *, streaming: bool = False) -> tuple[str, str]:
    """`text` without its `omh-next` blocks, and the suggestion the last one removed holds ("" when none, or an
    empty one).

    A block inside another code fence is the reply's own text and stays. A closed block goes; an unclosed one goes
    only when it holds at most one line (the reply ended inside the block), so a reply that opened a block and went
    on writing keeps every word. `streaming` hides an unclosed block whatever it holds, for a reply still arriving
    (`visible_reply`). The newlines that separated a removed block from the reply before it go with it, and only
    when nothing but whitespace follows the block; nothing else of the reply changes."""
    if not isinstance(text, str) or NEXT_FENCE_INFO not in text:
        return (text if isinstance(text, str) else ""), ""
    found = [block for block in _blocks(text)
             if block[3] or streaming or len([line for line in block[2].splitlines() if line.strip()]) <= 1]
    if not found:
        return text, ""
    kept: list[str] = []
    cursor = 0
    for start, end, _body, _closed in found:
        kept.append(text[cursor:start])
        cursor = end
    rest = text[cursor:]
    head = "".join(kept)
    reply = head + rest if rest.strip() else head.rstrip("\r\n")
    return reply, clean_suggestion(found[-1][2])


def without_next_prompt(text: object) -> str | None:
    """`text` with its `omh-next` blocks removed, or None when it holds none (nothing to change)."""
    if not isinstance(text, str):
        return None
    reply, _suggestion = split_next_prompt(text)
    return reply if reply != text else None


def visible_reply(text: str) -> str:
    """What a reply still streaming shows: `split_next_prompt`'s reply, and a last, unfinished line that may yet open
    an `omh-next` block held back until it does not."""
    if NEXT_FENCE_INFO in text:
        text = split_next_prompt(text, streaming=True)[0]
    head, _newline, last = text.rpartition("\n")
    tail = last.strip()
    if len(tail) >= 3 and _FENCE_PREFIX.startswith(tail) and not _inside_other_fence(head):
        return head
    return text


def _inside_other_fence(text: str) -> bool:
    other = ""
    for line in text.splitlines():
        marker = _fence_marker(line)
        if other:
            if marker and marker[0] == other[0] and len(marker) >= len(other) and not line.strip()[len(marker):]:
                other = ""
        elif marker:
            other = marker
    return bool(other)


def read_suggest_choice(omh_home: Path | str | None) -> str | None:
    """The mode saved under the OMH home (`omh theme suggest`): `hermes`, `state`, `off`, or None when nothing the
    settings writer wrote says."""
    if not omh_home:
        return None
    try:
        record = json.loads((Path(omh_home) / "tui" / "theme.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(record, dict) or record.get("schema_version") != THEME_STORE_SCHEMA:
        return None
    value = record.get(SUGGEST_KEY)
    return value if value in (*SUGGEST_MODES, SUGGEST_OFF) else None


def saved_mode(omh_home: Path | str | None) -> str:
    """The saved mode alone (`omh theme suggest`): `hermes`, `state`, or "" (off). The OMH plugin inside Hermes reads
    only this, never a terminal's `OMH_SUGGEST`, so what Hermes is asked for is the saved choice."""
    saved = read_suggest_choice(omh_home)
    return saved if saved in SUGGEST_MODES else ""


def suggest_mode(environ: Mapping[str, str], omh_home: Path | str | None) -> str:
    """The mode in force: `hermes`, `state`, or "" (off, the default).

    `OMH_SUGGEST` in this process wins: `0` or `off` holds it off, `1`, `on` or `hermes` turns on `hermes`, `state`
    turns on `state`. Otherwise the saved choice (`omh theme suggest`), else off."""
    value = (environ.get(SUGGEST_ENV) or "").strip().lower()
    if value in ("0", "off"):
        return ""
    if value in ("1", "on", MODE_HERMES):
        return MODE_HERMES
    if value == MODE_STATE:
        return MODE_STATE
    return saved_mode(omh_home)


def wants_instruction(mode: str, *, platform: object, parent_session_id: object, local_only: bool) -> bool:
    """Whether this turn's `pre_llm_call` asks for the block: `hermes` mode, the person's own turn (never a delegated
    child's) on a platform that renders it, and not a local-only setup (`state` only there)."""
    if mode != MODE_HERMES or local_only or str(parent_session_id or "").strip():
        return False
    return str(platform or "").strip().casefold() in RENDERED_PLATFORMS


# What a wrapper session's next action (`omh.wrapper.sessions._next_action_for_session`) suggests the person send;
# an action that is theirs alone to word (an answer) or that needs nothing from them suggests nothing. A parity
# test names any action this map does not decide.
NEXT_ACTION_PROMPTS: dict[str, str] = {
    "accept_or_revise_plan": "Accept the plan",
    "answer_clarification": "",
    "dispatch_to_workflow": "",
    "prepare_handoff": "Prepare the handoff",
    "choose_executor": "Choose the executor",
    "show_prompt_handoff": "Show the handoff",
    "show_runtime_handoff": "Show the handoff",
    "revise_plan": "",
    "cancelled": "",
    "show_status": "",
}


def state_suggestion(
    *,
    dag_open: bool = False,
    dag_paused: bool = False,
    plan_item: str = "",
    next_action: str = "",
) -> str:
    """A suggestion from OMH's own state, with no model: a paused DAG run to resume, an open one to go on with, the
    plan's next item, or a wrapper session's next action; "" when none of them names a next step."""
    if dag_paused:
        return clean_suggestion("Resume the paused run")
    if dag_open:
        return clean_suggestion("Continue the run")
    item = clean_suggestion(plan_item)
    if item:
        return clean_suggestion(f"Continue with the next step: {item}") or "Continue with the next step"
    return clean_suggestion(NEXT_ACTION_PROMPTS.get(next_action, ""))
