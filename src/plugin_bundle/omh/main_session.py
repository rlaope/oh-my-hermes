"""`main_session: free`: a person's chat does everyday jobs, turns project work into a card for a board worker, and judges the result.

`open_turn` decides once per turn, from Hermes' own records, whose turn it is; without a `_Turn` nothing changes. Hermes
has no setting for this: chats and workers read one tool list, `platform_toolsets.cli`.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass, field, replace
from functools import partial
import json
import logging
from pathlib import Path
import re
import sqlite3
from typing import Any

from . import card_contract, chat_card, handover_repository, kanban_board_reader, kanban_lifecycle, open_goals, outcome_card, project_shell, runtime_paths, stewardship
from .hermes_session_commands import BACKFILL_SEPARATOR, host_command_turn, person_request_text, without_desktop_quote
from .jev_consent import _flatten
from .local_middleware import local_llm_request_middleware
from .memory_query_sanitizer import GATEWAY_ORIGIN_CLOSING, GATEWAY_ORIGIN_OPENING
from .memory_state_files import state_file_lock, write_text_atomic
from .omher_surface import omher_turn
from .sqlite_readonly import connect_readonly
from . import thread_handover
from .turn_authorship import host_synthesized_turn, turn_opened_by_person
from . import pr_delivery, pr_delivery_gate

try:
    from . import turn_truth
except ImportError:  # the turn's record is optional; a request is never held up for it
    turn_truth = None

_LOG = logging.getLogger("omh.main_session")
_CREATE, _STOP, _ANSWER, _NOTE = "kanban_create", "kanban_block", "kanban_unblock", "kanban_comment"
_READS = frozenset({"read_file", "search_files"})
_ONLY_READS = _READS | {"kanban_show", "kanban_list"}  # what a turn no person started may use
# Kept on every turn, also one no person started: they read, and `tool_call` runs its tool through these same checks.
_ALWAYS = frozenset({"tool_search", "tool_describe", "tool_call", "skills_list", "skill_view", "hindsight_recall", "hindsight_reflect",
                     "hindsight_search_pages", "hindsight_read_page", "hindsight_list_pages"})
_OFFERED = _ALWAYS | {"terminal", "hindsight_retain"}  # offered there too; `held` lets the terminal only read and refuses the save
_LOOKUPS = _READS | {"web_search", "web_extract"}
_MEMORY = frozenset({"omh_remember", "omh_memory", "memory"})
_LOOKS = 12
# The worker's tools: code and project files. Screen, browser and Hermes' own shell and file tools stay with the chat, where a person can
# approve them; `project_shell` reads whether a command or an edit is for a project. A connected tool goes by its server's name: a word that
# stands for one thing counts anywhere in it, `terminal` only as the whole name (Stripe has one too), and GitHub and its like go by what the
# tool writes. In doubt the chat keeps the tool.
_WORK = re.compile(
    r"execute_code|delegate_task|lsp_\w+|omh_(?!remember$|memory$|status$)\w+|kanban_(?!(?:create|show|list|block|unblock|comment)$)\w+|"
    r"(?:mcp|connectors)__(?:(?:[^_]+_)*(?:filesystem|git|ssh|bash|zsh|powershell|tmux|iterm|"
    r"desktop_commander|serena|jupyter|e2b|run_python|code_(?:sandbox|runner|interpreter)|kubernetes|vscode|jetbrains|"
    r"neovim|xcode[^_]*|language_server|local_files|claude_code|codex)(?:_[^_]+)*|"
    r"(?:(?:mcp|local|code|file|text|modal)_)*(?:fs|shell|terminal|sandbox|editor|docker)(?:_(?:mcp|server|use))*)(?:__\w+)?|"
    r"(?:mcp|connectors)__(?:[^_]+_)*(?:github|gitlab|bitbucket|gitea|forgejo)(?:_[^_]+)*__(?:GITHUB_)?"
    r"(?:create|update|delete|push|commit|edit|write)(?:_\w+)?_(?:file|content|commit)s?(?!_(?:comment|status|note))(?:_\w+)?",
    re.IGNORECASE)
_ANYBODY = "email"  # who can send one is not Hermes' choice, so there the chat only answers
# Hermes' own marks: a bot joined, anybody joined, a restart (one kind repeats the old request, which nobody sent again), a file.
_BOTS_NOTE = re.compile(re.escape(GATEWAY_ORIGIN_OPENING) + r'\n\{.*"from_bot": true.*\}\n' + re.escape(GATEWAY_ORIGIN_CLOSING))
_JOINED = ("[OUT-OF-BAND USER MESSAGE", "[Context from the interrupted assistant response]")
_JOINED_END = "\n[/OUT-OF-BAND USER MESSAGE]"
_CUT_SHORT = re.compile(r"\A[^\n]*\n\n(?:\[the reply degenerated [^\n]*\]\n\n)?(Visible response before the interruption:\n\n)?")
_RESUMED = re.compile(r"\A\[System note: (?:Your previous turn was interrupted mid-run.*|"
                      r"(?:The previous turn was interrupted by |A new message has arrived\. ).*?\]\n\n)", re.DOTALL)
_SENT = re.compile(r"^\[The user sent ", re.MULTILINE)
_PASSED_ON = re.compile(r"^(?:\[[^\]\n]*\] )?\[(?:Forwarded|Linked) Slack message\b", re.MULTILINE)  # Hermes puts it below the person's words
# What Hermes writes above the text of a Slack message for its files, also for those of the message it passes on: a forwarded voice clip reads
# like words. Everything down to the last such note goes.
_NOTES = re.compile(r"\A.*^(?:\[[^\]\n]*\] )?(?:\[(?:The user sent|User sent|voice message|If you need a closer look)\b[^\n]*\]|"
                    r"\[Slack attachment notice\](?:\n- [^\n]*)+)[ \t]*$", re.MULTILINE | re.DOTALL)
_OPEN_NOTE = re.compile(r"^(?:\[[^\]\n]*\] )?\[(?:The user sent|Slack attachment notice)", re.MULTILINE)
# Text of somebody else that can stand above a forward: where it ends, only its own writer says. The rest of the pattern is what Hermes puts
# behind a skipped file's name; below the notice it means that the name had a line break and goes on there.
_OTHERS = re.compile(r"^(?:\[[^\]\n]*\] )?\[(?:Replying to|Quoted message\]|Content of |Thread context|Recent channel messages|New message\])|"
                     r"was not downloaded: |with HTTP 40[13]\. The bot |returned HTTP 404 and is |because the bot (?:token|does) |"
                     r"is no longer available \(|: Slack returned an HTML|\. Missing (?:scope: |required Slack scope)", re.MULTILINE)
_QUOTES = re.compile(r"^(?:\[[^\]\n]*\] )?\[Replying to", re.MULTILINE)
_ONE_BRACKET = re.compile(r"\[[^\]\n]*\]")
_NO_TEXT = "(The user sent a message with no text content)"  # Discord's text for a message that has none
_NO_HISTORY = object()
# A message that only asks to see something gets no note under what was read; one that names a change or something wrong does.
_ASKS_TO_CHANGE = re.compile(
    r"\b(?:fix\w*|add|change|make|remove|delete|update|implement|create|rename|refactor|should|must|needs?|wrong|too|broken|bug|"
    r"errors?|fail\w*|crash\w*|slow|consert\w+|corri\w+|adicion\w+|mud[ae]\w*|apag\w+|remov\w+|atualiz\w+|cri[ae]\w*|erro|falh\w+|lent[oa])\b",
    re.IGNORECASE)
_ASKS_TO_SEE = re.compile(
    r"\A\W*(?:(?:please|can you|could you|por favor|pode|você pode)\s+)?(?:show|read|list|find|search|look|check|tell|explain|summari[sz]e|"
    r"what|where|when|which|who|why|how|mostr\w+|leia|list\w+|procur\w+|busqu\w+|veja|explique|diga|qual|quais|onde|quando|quem|"
    r"como|o que|por que)\b",
    re.IGNORECASE)
_CARD_FIELDS = ("title", "body", "assignee", "workspace_kind", "workspace_path", "parents", "board")
_MACHINES = frozenset({"", "cron", "api_server", "webhook", "msgraph_webhook", "a2a", "acp"})
_BEGUN = 0.5
_QUESTIONS = ("blocked", "block_loop_detected")
_NEWS = ("completed", *_QUESTIONS, "gave_up", "crashed", "timed_out", "review_requested", "changes_requested")
# Only code that saw the check may say so. What stands in a code block is matched first and stays.
_OURS = re.compile(r"^[ \t]*(?:(?:[-*+]|\d+[.)])[ \t]+)*(`{3,}|~{3,})(?=[^`\n]*$).*?(?:^[ \t]*\1[`~]*[ \t]*$|\Z)|^ {0,3}[*_]*[✓✗⚠◎]\ufe0f?[*_ ]*OMH[*_]*:[*_ ]*([^\n]*\n?)", re.MULTILINE | re.DOTALL)
_TASK = re.compile(r"^(?:\[[^\]\n]*\] )?\[kanban\].*?\b(t_[0-9a-f]{4,64})\b", re.MULTILINE)
_REPORT = ("[OMH main session] A chat reads your kanban_complete summary and holds it against the card's Done when. Start it with "
           "the result itself, then say what you saw for each point and what you did not check or decided yourself. A "
           "kanban_block reason reaches the person as it stands: one whole question with its choices (background goes in a "
           "kanban_comment before it). Write both in the language of the request.")
_CHANGE = ("[OMH main session] For what the person adds to or changes about a task that exists, also one that runs or is finished; never "
           "file a second task for that. The worker starts again from the card you write here. To drop a task call kanban_block.")
_NEW_CARD = ("The whole card as it has to read now, not a note: a line `Reply:` as in kanban_create, a line `Title:` with the new title, "
             "a line `Stays open:` if it has one, then the five labels. The old wish is out of it, and the command in Done when fails until the new wish is done.")
_NEXT = ("If the person's message asks for something in a project to be made, changed or fixed, or complains or hints that something is wrong "
         "there, the next step is a card (kanban_create, or kanban_comment for a task that exists), not an answer. A question gets its answer, "
         "and a job outside a project that the person asked for you do yourself.")
_SAVED = ("Saving changes nothing in the project and watches nothing there. If the person wants something there to become so or to stay so, the next step is "
          "a card (kanban_create), also when it is so today: `Stays open: no end`, and `Metric:` when a number shows it. What they only want you to "
          "know, or to do in your answers, needs no card.")
_WHOSE = ("OMH cannot tell which file {} would change here, or whether it belongs to a project, so it does not run. Name a file outside a project "
          "by its full path, or give project work to the board with kanban_create.")
_ELSEWHERE = ("Files are in a container or on another machine here, where OMH cannot tell a project from the person's own files, so {} does not run, "
              "whatever the path. A file of the person's own you can write in the shell; project work goes to the board with kanban_create.")
_NO_WAY_ROUND = "Do not do it another way here, such as with a script."
_UNKNOWN = "unknown"  # the origin of a turn OMH failed to read
_PROPOSAL = (" (OMH proposed this and nothing has started. Only a clear yes calls kanban_unblock. A no calls kanban_block. Another number or budget "
             "is a new kanban_create, which replaces this one)")
_ACK = "If the person asked nothing else, your whole answer is this line, word for word: "
_SHORT = "Tell the person what they will have, in at most two short sentences. No cause, no list: the card holds the rest."
_JUDGE = ("[OMH main session] Send the person one text message about this, in the language they wrote in, without a tool and without a question: "
          "two or three lines for each card, on each line one sentence of at most 20 words, no headings.\n"
          "Line 1: what they have now.\n"
          "Line 2: what matters most of what is weak, was not checked or was decided for them.\n"
          "Line 3: the second such thing; no line if there is none.\n"
          "Hold the report against the card's Done when to find those two. Everything else stays on the card, tests that pass too: OMH's "
          "line about its own check goes below your message as it stands.")
_TROUBLE = ("[OMH main session] News about a task from the board; the person wrote nothing. Tell them in at most two short sentences, in the "
            "language they wrote in, what happened and what they have to do, if anything.")


@dataclass
class _Turn:
    chat: tuple[str, str, str]  # platform, chat and thread, as board subscriptions name them
    key: str  # Hermes' own name for this conversation
    person: frozenset[str]  # the ids of the one whose conversation it is; empty where Hermes keeps one for everybody
    profile: str  # both as board subscriptions name them
    home: Path
    hand_over: str
    origin: str | None  # what Hermes itself opened the turn for, until somebody writes into it
    persons: bool = False  # a person's own words, or an order they gave, stand behind it: it may act
    bot: bool = False
    narrowed: bool | None = None  # whether the chat has the board's tools, without which it hands nothing over; None before OMH saw them
    earlier: Counter[str] | None = None  # messages that joined a turn before this one; nobody joins one before its first request
    results: int = 0  # finished cards this turn tells about
    below: list[str] = field(default_factory=list)  # what goes under that answer as it stands
    marks: dict[str, int] = field(default_factory=dict)  # what counts as told once that answer is out
    looks: int = 0
    replies: dict[str, str] = field(default_factory=dict)  # tool call that wrote a card -> what the chat wrote above it for the person
    created: set[str] = field(default_factory=set)  # tool calls in this turn that created a new card (`kanban_create`)
    baselines: dict[str, dict[str, Any]] = field(default_factory=dict)  # tool call -> what the metric of its Outcome gave
    repositories: handover_repository.Project | None = None
    relay: thread_handover.Request | None = None
    words: str = ""  # what the person just wrote
    session: str = ""
    sender: frozenset[str] = frozenset()
    answer: str = ""  # separate from the opening words used for project selection
    drain: str | None = None  # observed by Hermes, not yet carried by a request
    frames: Counter[str] = field(default_factory=Counter)
    questions: dict[str, tuple[str, str]] = field(default_factory=dict)
    waiting: dict[str, tuple[str, int]] = field(default_factory=dict)  # task -> board and event of a question shown before
    restarted: set[str] = field(default_factory=set)  # tasks this turn put back to work
    before: _Turn | None = None  # one preceding unanswered turn, never a chain
    closed: bool = False
    nudged: bool = False  # `omh_next` was said once

    @property
    def conversation(self) -> tuple[str, ...]:
        return (*self.chat, self.key, self.session, str(self.home), self.profile, *sorted(self.sender))


_turns: dict[str, _Turn] = {}
_earlier: dict[tuple[str, ...], _Turn] = {}  # per conversation, the next turn's `before`
_compacted: dict[str, None] = {}  # sessions whose next request says that limits in the summary are over


def _safe(step: Callable[..., Any], *args: Any, failed: Any = None) -> Any:
    try:
        return step(*args)
    except Exception as exc:  # noqa: BLE001 - this module may not cost a turn its other OMH steps
        _LOG.warning("omh: main_session %s failed (%s)", getattr(step, "__name__", "step"), type(exc).__name__)
        return failed


def _title(home: Path, session: str) -> str:
    with closing(connect_readonly(home / "state.db", timeout=1.0)) as db:
        row = db.execute("SELECT title FROM sessions WHERE id = ?", (session,)).fetchone()
    return str(row[0] or "") if row else ""


def _chat(home: Path, session: str) -> tuple[str, str, str] | None:
    """The chat this turn runs in, when a person types into it and Hermes says which of its turns are board wakes."""
    from gateway.session_context import bound_session_env
    from hermes_cli import plugin_session as host

    platform, chat, thread = (bound_session_env(f"HERMES_SESSION_{key}") for key in ("PLATFORM", "CHAT_ID", "THREAD_ID"))
    source = host.session_source()
    if platform == "local":  # omher's threads are `cli` sessions like its main chat, which alone has Hermes' fixed title
        free = source in ("tui", "gui") or (source == "cli" and _title(home, session) == "Bot Chat")
    else:  # a messaging chat has no launch label
        free = not source and platform not in _MACHINES
    return (platform, chat, thread) if free and chat and not host.in_delegated_child() and not host.fork_origin() else None


def _repositories(home: Path, profile: str, words: str = "", supplied: str | None = None, *, discover: bool = False) -> handover_repository.Project | None:
    return _safe(handover_repository.current, home, profile, _safe(runtime_paths.runtime_cwd), words, supplied, discover, failed=handover_repository.UNAVAILABLE)


def _hand_over(home: Path, repositories: handover_repository.Project | None = None) -> str:
    folder = _safe(runtime_paths.runtime_cwd)
    place = f" with workspace_path {folder}, or the folder the person names" if folder else ""
    if repositories:
        place = repositories.guidance()
    board = " Use the board even where a note in this chat offers omher-thread blocks." if omher_turn() else ""
    return ("[OMH main session] Everyday jobs are yours, now and without a task: apps, the screen, websites, accounts, messages, mail, reminders, "
            "notes, a search or a comparison, the person's own files outside a project. Use your own and connected tools, the shell too; a "
            "worker cannot click, type or ask. You answer conversation and questions about files, the web, tasks or how one would do "
            "something. Only what changes the code or files of a project, keeps watch there, or takes long work in one, goes to the worker "
            f"`{card_contract.worker(home)}` as one task{place}. For isolated Git changes use workspace_kind worktree with the repo root; "
            f"for work in place use dir. Never do it here or refuse for a missing tool: the worker has it.{board} A complaint, a "
            "wish or a hint that something in the project is wrong is such work too, however vague: file the task that finds the cause and "
            "settles it, not a diagnosis or a list of things to check.\n"
            "Check project, memory and earlier tasks. Correct the matching task with kanban_comment. In the person's language use these exact labels:\n"
            "Reply: your entire answer after filing, up to two short sentences on one line: outcome and decisions. No cause or filenames. Hidden from the worker\n"
            "Stays open: only for ongoing work, waiting or a deadline. Write `no end` or the end condition. Workers return and notify on results or questions; "
            "promise no updates or schedule. Its command may pass today\n"
            "Metric: only for numeric goals, the command in code marks that prints the number. Add `Target: at most N` or `at least N`; "
            "to maintain even if met, `Target: keep at most N` or `keep at least N`. Add `Budget: N tokens` total and ask for approval in Reply\n"
            "Goal: what the person has afterwards\n"
            "Constraints: what has to stay as it is, and what you decided where they left it open\n"
            "Done when: what anybody can see once it works (When/Then is fine), and in code marks the command that proves it in the "
            "project folder. It fails today and passes once the work is right, so name what is not there yet: a new test by its name, "
            "such as `pytest tests/test_name.py::test_what_it_does`, or `test -s docs/name.md` for a new document. What has to be gone "
            "goes into a test too. One plain command without `&&`, and nothing else in code marks here\n"
            "Evidence: what the worker shows for each point\n"
            "Known facts: the person's own words, then what you found and in which file\n"
            "Leave out steps and design, the worker chooses them. Decide small things yourself. Only when nothing here can answer "
            "and a wrong guess would waste the work, ask one question with options instead. Write nothing to the person before the "
            "task exists.")


def _nobody(home: Path) -> str:
    """Why nobody takes and checks a card of this chat now, as Hermes' board code answers for the main profile; "" when somebody does.

    The main profile's gateway starts every card. A chat's own gateway proves nothing: it starts cards only when no other did at its start.
    """
    from hermes_cli import kanban, kanban_db_dispatch
    from hermes_cli.config import load_config_readonly
    from hermes_constants import reset_hermes_home_override, set_hermes_home_override

    root, worker = kanban_board_reader.hermes_root(home), card_contract.worker(home)
    scope = set_hermes_home_override(root)
    try:
        started, why = kanban._check_dispatcher_presence(root)
        limit, takes = ((load_config_readonly() or {}).get("kanban") or {}).get("max_spawn"), kanban_db_dispatch._profile_exists_fn()
    finally:
        reset_hermes_home_override(scope)
    if not started:
        return why
    if type(limit) is int and limit < 1 or takes and not takes(worker):
        return f"Hermes starts no card for {worker}; `omh doctor` says why."
    return "" if card_contract.enabled(home, worker) else f"OMH checks no cards of {worker}; `omh doctor` says what helps."


def open_turn(**kwargs: Any) -> dict[str, str] | None:
    """`pre_llm_call`: the whole answer to board news, or a note for this turn's context (`alone`: and no other note)."""
    opened = _safe(_open, kwargs, failed=_UNKNOWN)
    if opened is None or opened == _UNKNOWN:
        message = kwargs.get("user_message")
        text = message if isinstance(message, str) else _safe(_flatten, message, failed=("", True))[0]
        if text.startswith(thread_handover.PREFIX):
            return _refuse("Thread handover unavailable. Check the original thread before sending another request.")
    return _safe(_hold, kwargs) if opened == _UNKNOWN else opened


def _hold(kwargs: dict[str, Any]) -> None:
    """OMH failed on this turn. A person's chat goes on as Hermes made it; any other turn, also one nobody can tell, changes nothing."""
    home, name = runtime_paths.plugin_home(kwargs.get("hermes_home"), hermes=True), str(kwargs.get("turn_id") or "")
    if not name or name in _turns or card_contract.setting(home, "main_session") != "free":
        return
    platform, origin, persons = _safe(_seen, kwargs, failed=(_ANYBODY, _UNKNOWN, False))  # which error it was stands in Hermes' log
    if not persons and (platform == "local" or platform not in _MACHINES):
        _turns[name] = _Turn((platform, "", ""), "", frozenset(), "", home, _safe(_hand_over, home, failed=""), origin)


def _seen(kwargs: dict[str, Any]) -> tuple[str, str | None, bool]:
    try:
        from gateway.session_context import bound_session_env
        from hermes_cli.plugin_session import turn_origin
    except ImportError:
        return "", None, False  # a Hermes without them has no hand-over, so nothing is held back
    platform, origin = bound_session_env("HERMES_SESSION_PLATFORM"), turn_origin()
    typed = platform == "local" and not host_synthesized_turn(kwargs.get("display_kind") or "")  # there only a person writes
    who = None if origin else _safe(_who, kwargs, platform, origin)
    return platform, origin if origin or who else _UNKNOWN, who[0] if who else typed and not origin


def _who(kwargs: Mapping[str, Any], platform: str, origin: str | None) -> tuple[bool, bool, str, bool]:
    """Whether a person stands behind the turn, whether it is an order they gave (`/goal`, `/loop`), their words, and whether a bot wrote."""
    from gateway import session_context, session_ingress

    message = _flatten(kwargs.get("user_message"))[0]
    said = _RESUMED.sub("", f"{message}\n\n")
    event = session_context._SESSION_TURN_EVENT.get()
    typed = getattr(event, "text", None) if platform != "local" else None
    typed = typed if isinstance(typed, str) else ""
    theirs = said
    if platform != "local" and BACKFILL_SEPARATOR in said and (history := getattr(event, "channel_context", _NO_HISTORY)):
        theirs = _without(said, f"{history}{BACKFILL_SEPARATOR}") if isinstance(history, str) else said
        theirs = typed if theirs == said else theirs  # where the history ends, nothing tells
    if typed.startswith('[IMPORTANT: The "'):  # a skill that Hermes loads for the channel stands above the message
        from session_rules.turns import extract_user_instruction_from_skill_message

        own = extract_user_instruction_from_skill_message(typed) or ""
        theirs, typed = _without(theirs, typed[:typed.rfind(own)]), own
    if typed.strip() == _NO_TEXT:
        theirs, typed = _without(theirs, _NO_TEXT), ""
    if not typed.strip() or typed.strip() not in theirs and not (_PASSED_ON.search(typed) and _PASSED_ON.search(theirs)):
        typed = ""  # a voice message, an `@` reference that Hermes filled in: beside a message they pass on, the event still tells their words
    words = _own_words(theirs, platform != "local", typed).partition("\n\n[omher] ")[0].strip()
    bot = getattr(getattr(event, "source", None), "is_bot", False) or (session_ingress.admission_author.get() or {}).get("is_bot") or (
        GATEWAY_ORIGIN_OPENING in said.partition("\n")[0] and _BOTS_NOTE.search(said))  # left over from the turn before
    order = any(host_command_turn(_one_piece(sent)) for sent in (typed, message)) and (bool(words) or not _PASSED_ON.search(message))
    return not (origin or bot or platform == _ANYBODY) and (
        order or bool(words) and turn_opened_by_person(message, kwargs.get("display_kind") or "")), order, words, bool(bot)


def _without(text: str, part: str) -> str:
    """The text without the last copy of `part`: one above it can stand in a quote."""
    return "".join(text.rpartition(part)[::2])


def _one_piece(text: str) -> str:
    """The text without the mark at which `person_request_text` cuts: Hermes writes it only below a chat's history, and anybody can write it."""
    return text.replace(BACKFILL_SEPARATOR, "\n\n[New message] \n")


def _own_words(text: str, messaging: bool, typed: str = "") -> str:
    """What somebody says or sends of their own. A file counts as words: a worker that waits for it gets its path.

    `typed` is the message as Hermes keeps it, without the quote, the history and most notes it puts above. From the first mark of a message
    they pass on, nothing counts, whatever that message says about its own end. Files beside it do not count, since Hermes writes the same
    notes for that message's files, and neither does text above it of which nothing tells who wrote it."""
    text, typed = without_desktop_quote(text), without_desktop_quote(typed)
    raw = typed or text
    if passed := _PASSED_ON.search(raw):
        above = _NOTES.sub("", raw[:passed.start()])
        words = "" if _OTHERS.search(above) or _OPEN_NOTE.search(above) else person_request_text(above.lstrip(), messaging=messaging).strip()
        return "" if _ONE_BRACKET.fullmatch(words) else words  # the sender's name
    if not typed and _QUOTES.search(text):  # a quote can hold its own closing mark, so the last one counts
        text = text.rpartition('"]\n\n')[2] if '"]\n\n' in text else ""
    own = person_request_text(_one_piece(typed) or text, messaging=messaging and not typed)
    sent = _SENT.search(text, 0, len(text) - len(own))
    return text[sent.start():] if sent else own


def _open(kwargs: dict[str, Any]) -> dict[str, str] | None:
    home = runtime_paths.plugin_home(kwargs.get("hermes_home"), hermes=True)
    if card_contract.setting(home, "main_session") != "free" or not kwargs.get("turn_id"):
        return None
    from agent.delegation_context import owned_kanban_task
    from gateway import session_context
    from hermes_cli import plugin_session as host
    from hermes_cli.plugin_session import turn_origin
    from hermes_cli.profiles import current_profile_name

    if card := owned_kanban_task():
        if not open_goals.this_run(home):
            return {"context": _REPORT}
        # the dispatcher may serve another profile, without this choice
        why, brief = _safe(open_goals.mute, None, card, str(kwargs.get("session_id") or ""), home, failed=("", open_goals.WORKER))
        return {"action": "block", "message": why} if why else {"context": f"{_REPORT}\n{brief}"}
    message = _flatten(kwargs.get("user_message"))[0]
    session = str(kwargs.get("session_id") or "")
    origin = turn_origin()
    if origin == "kanban_wake" and not host.in_delegated_child() and not host.fork_origin():
        wake_platform = session_context.bound_session_env("HERMES_SESSION_PLATFORM")
        wake_chat = session_context.bound_session_env("HERMES_SESSION_CHAT_ID")
        if found := _safe(partial(stewardship.brief, session_id=session, chat_id=wake_chat, platform=wake_platform,
                                  require_subscriber=True), home, str(kwargs["turn_id"]), message):
            return found
    if (chat := _chat(home, session)) is None:
        return None
    key, user, other, profile, scope = (session_context.bound_session_env(f"HERMES_SESSION_{name}") for name in (
        "KEY", "USER_ID", "USER_ID_ALT", "PROFILE", "SCOPE_ID"))
    kind, _, whose = key.split(":", 3)[-1].partition(":")  # `build_session_key`: a direct chat is its chat's, a shared one names nobody
    place = ":".join(filter(None, chat[1:]))
    person = frozenset() if kind == "dm" or whose in (place, f"{scope}:{place}") else _ids(chat[0], user, other)
    profile = profile or current_profile_name("default")
    persons, order, words, bot = _who(kwargs, chat[0], origin)
    relay = None
    if message.startswith(thread_handover.PREFIX):
        if not persons or order or bot or chat[0] != "local" or origin:
            return None
        relay = thread_handover.take(message, home, profile, kwargs.get("session_id"))
        if not relay:
            return None
        if _nobody(home):
            relay.binding.transition("reviewing", "disabled")
            return None
        words, repositories = relay.words, relay.project
    else:
        repositories = _repositories(home, profile, words, discover=True) if persons and not order else None
    turn = _Turn(chat, key, person, profile, home, _hand_over(home, repositories), origin, repositories=repositories)
    turn.persons, turn.bot = persons, bot
    if not relay and turn.origin != "kanban_wake" and (why := _safe(_nobody, home, failed="")):  # cannot tell: hand over
        left = [f"- {task} \"{rows[-1]['title']}\"" for (_, task), rows in _events(turn, "t.status = 'ready'", kinds=("created",)).items()]
        return {"context": "\n".join([f"[OMH main session] Nobody works on these tasks now. {why}", *left])} if left else None
    _turns[str(kwargs["turn_id"])] = turn
    while len(_turns) > 500:
        del _turns[next(iter(_turns))]
    if relay:
        turn.words, turn.relay = words, relay
        # Hook context can spill to disk. Keep the snapshot for the outbound request only.
        return {"context": "Thread receipt. Without the matching request and board tool do nothing.", "alone": True}
    if turn.origin == "kanban_wake":
        return _news(turn, message)
    if turn.persons:
        _safe(open_goals.person_wrote, home)
    if order or not turn.persons:
        return None
    turn.session = str(kwargs.get("session_id") or "")
    turn.sender = _ids(chat[0], user, other)
    turn.words = turn.answer = words
    turn.before, told, lines = _earlier.pop(turn.conversation, None), _told(), []
    if turn.before:
        turn.before.before = None
    telling = {key for other in _turns.values() for key in other.marks}
    for (board, task), rows in _events(turn, "t.status != 'archived'").items():
        last, key = rows[-1], _key(turn, board, task)
        mark, asks = told.get(key, 0), last["kind"] in _QUESTIONS and last["status"] in ("blocked", "triage") and _text(last) and not _over(last)
        if asks and mark != -last["id"] and max(mark, last["ping"]) >= last["id"]:
            if task in turn.questions:  # the same id on two boards cannot identify a question
                turn.waiting.pop(task, None)
                continue
            turn.questions[task] = last["title"], _text(last)
            turn.waiting[task] = (board, last["id"])
            lines.append(f"- {task} \"{last['title']}\": {_text(last)[:1500]}{_PROPOSAL if _proposal(last) else ''}")
        elif last["id"] > max(abs(mark), last["ping"]) and key not in telling and (asks or mark == last["id"] - _BEGUN):
            _safe(_bring_again, turn, board, last)
    if not lines:
        return None
    _earlier[turn.conversation] = turn
    while len(_earlier) > 500:
        del _earlier[next(iter(_earlier))]
    return {"context": "[OMH main session] Workers wait for the person's answer:\n" + "\n".join(lines) + "\nIf this message answers "
                       f"one, call {_ANSWER} with its task_id: the worker gets the person's own words. If it could mean more than "
                       f"one, or may not be an answer, ask for the card ID and answer together. If it changes what a card asks for, call {_NOTE}. Never answer in the "
                       "person's place."}


def _bring_again(turn: _Turn, board: str, row: sqlite3.Row) -> None:
    """The person never got this. When Hermes has taken it from the board, its cursor goes back, so it wakes this conversation once more."""
    from hermes_cli import kanban_db_connect, kanban_db_notify

    if row["id"] <= row["cursor"] < open_goals._MUTE:  # a goal at work stays quiet
        with kanban_db_connect.connect_closing(board=board) as conn:
            kanban_db_notify.rewind_notify_cursor(conn, task_id=row["task"], platform=turn.chat[0], chat_id=turn.chat[1],
                                                  thread_id=turn.chat[2] or None, claimed_cursor=row["cursor"], old_cursor=row["id"] - 1)


def _ids(platform: str, *ids: str | None) -> frozenset[str]:
    """What Hermes calls one person: on Signal a number and a UUID, on WhatsApp a phone number or a LID."""
    if platform == "whatsapp":
        from gateway.whatsapp_identity import canonical_whatsapp_identifier

        ids = tuple(canonical_whatsapp_identifier(one or "") for one in ids)
    return frozenset(filter(None, ids))


def _events(turn: _Turn, where: str, *values: str, kinds: tuple[str, ...] = _NEWS) -> dict[tuple[str, str], list[sqlite3.Row]]:
    """(board, task) -> its news for this conversation, oldest first. `ping`: the last event Hermes' plain notice told; a local chat has none."""
    found: dict[tuple[str, str], list[sqlite3.Row]] = {}
    query = ("SELECT e.id, e.run_id, e.kind, e.payload, r.summary, t.id AS task, t.title, t.body, t.status, "
             f"EXISTS (SELECT 1 FROM task_events WHERE task_id = t.id AND kind = '{card_contract.OUTCOME}') AS outcome, "
             "s.user_id, s.user_id_alt, s.last_event_id AS cursor, CASE s.platform WHEN 'local' THEN 0 ELSE s.last_ping_event_id END AS ping "
             "FROM kanban_notify_subs s JOIN tasks t ON t.id = s.task_id JOIN task_events e ON e.task_id = t.id "
             "LEFT JOIN task_runs r ON r.id = e.run_id WHERE s.platform = ? AND s.chat_id = ? AND "
             "COALESCE(s.thread_id, '') = ? "
             f"AND COALESCE(s.notifier_profile, '') IN ('', ?) AND e.kind IN ({','.join('?' * len(kinds))}) AND {where} ORDER BY e.id")
    for board in kanban_board_reader.board_slugs(turn.home):
        if path := kanban_board_reader.kanban_db_path(turn.home, board):
            try:
                with closing(connect_readonly(path, timeout=1.0)) as db:
                    db.row_factory = sqlite3.Row
                    for row in db.execute(query, (*turn.chat, turn.profile, *kinds, *values)):
                        theirs = turn.person and _ids(turn.chat[0], row["user_id"], row["user_id_alt"])
                        if not theirs or theirs & turn.person:
                            found.setdefault((board, row["task"]), []).append(row)
            except sqlite3.Error:
                continue
    return found


def _text(row: sqlite3.Row) -> str:
    payload = json.loads(row["payload"] or "{}") or {}
    return str((payload.get("reason") if row["kind"] in _QUESTIONS else row["summary"] or payload.get("summary")) or "").strip()


def _proposal(row: sqlite3.Row) -> dict[str, Any] | None:
    return (json.loads(row["payload"] or "{}") or {}).get("proposal")


def _over(row: sqlite3.Row) -> bool:
    """OMH ended this Outcome short of its target: a result, though the card stands under `blocked`."""
    return "over" in (json.loads(row["payload"] or "{}") or {})


def _news(turn: _Turn, wake: str) -> dict[str, Any] | None:
    """The answer to a board wake, or what the chat's model needs to write it; None leaves all of it to the model."""
    told, marks, done, asks, others, tasks = _told(), {}, [], [], [], dict.fromkeys(_TASK.findall(wake))
    for task in tasks:
        found = _events(turn, "t.id = ?", task)
        if not found:
            return None
        for (board, _), rows in found.items():
            last, mark = rows[-1], told.get(_key(turn, board, task), 0)
            closed = [row for row in rows if row["kind"] == "completed" and last["status"] in ("done", "archived") or _over(row)][-1:]
            for row in rows:
                if row["id"] <= max(abs(mark), row["ping"]):
                    continue
                if row in closed:
                    done.append(_finished(turn, board, row, f"{row['title']}: " if len(tasks) > 1 else ""))
                elif row is last and row["kind"] in _QUESTIONS and row["status"] in ("blocked", "triage") and _text(row):
                    asks.append(f"⏸ {row['title']} ({task})\n\n{_own(_text(row))}")
                elif row is last and row["kind"] != "completed" and (
                        row["kind"] not in _QUESTIONS or row["status"] in ("blocked", "triage")):  # a reopened card has no result
                    others.append(f"⚠ {row['title']} ({task}): {row['kind']}")
            if last["id"] > abs(mark):
                marks[_key(turn, board, task)] = last["id"]
    if not tasks:
        return None
    if not done and (asks or not others):
        _safe(_mark, marks)
        return {"action": "block", "message": "\n\n".join(asks + others) or "[SILENT]"}
    turn.marks = marks
    _safe(_mark, {key: event - _BEGUN for key, event in marks.items()})
    if not done:
        return {"context": _TROUBLE}
    turn.results = len(done)
    turn.below += asks + others
    return {"context": "\n\n".join(["[OMH main session] A worker finished.", *done, _JUDGE]), "alone": True}


def written(kwargs: Mapping[str, Any]) -> str | None:
    turn, reply = _turns.get(str(kwargs.get("turn_id"))), kwargs.get("response_text")
    if turn is None or not isinstance(reply, str):
        return None
    own = _own(reply)
    if not turn.results and not turn.below:
        return own if own != reply else None
    if turn.origin:
        lines = [line for line in own.splitlines() if line.strip()][:3 * turn.results]
        own = "\n".join(chat_card.first(line, 1 if at else 2) for at, line in enumerate(lines))
    return "\n\n".join([own, *turn.below])


def relays_result(turn_id: object) -> bool:
    """Whether this turn tells about a finished card, whose check OMH states in a line of its own."""
    turn = _turns.get(str(turn_id))
    return turn is not None and turn.results > 0


def _own(text: str) -> str:
    """The text without a line only OMH may write; when nothing else stands in it, that line's words."""
    kept = _OURS.sub(lambda found: found[0] if found[1] else "", text)
    return text if kept == text else kept.strip() or _OURS.sub(r"\2", text).strip("*_ \n")


def answered(**kwargs: Any) -> None:
    _safe(stewardship.answered, str(kwargs.get("turn_id")), str(kwargs.get("session_id") or ""),
          str(kwargs.get("assistant_response") or ""))
    turn = _turns.get(str(kwargs.get("turn_id")))
    if turn and turn.marks:
        _safe(_mark, turn.marks)


def ended(kwargs: Mapping[str, Any]) -> None:
    """The turn is over, also when it failed or was broken off: it tells nothing any more."""
    if turn := _turns.get(str(kwargs.get("turn_id"))):
        turn.marks = {}
        turn.closed = True
        if turn.relay:
            _safe(turn.relay.binding.transition, "reviewing", "clarify" if turn.narrowed else "disabled")
            _turns.pop(str(kwargs.get("turn_id")), None)


def _finished(turn: _Turn, board: str, row: sqlite3.Row, name: str) -> str:
    report = _text(row)
    if row["outcome"] and report.startswith("◎ OMH: "):  # no worker closes one
        line, _, report = report.partition("\n")
        turn.below.append(line)
        return f"Card \"{row['title']}\":\n{(row['body'] or '')[:3500]}\n\nOMH's line: {line}\n\nHow it ended:\n{report[:4500]}"
    (problem, asked), seen = card_contract.read(row["body"]), "OMH has no check of this result."
    # A review and a close by hand are runs of their own, later than the work OMH checked.
    worked = (kanban_lifecycle._read_hermes_task_snapshot(turn.home, board, row["task"]) or {}).get("work_run_id") or row["run_id"]
    card = {"omh_home": runtime_paths.plugin_home(), "board": board, "task_id": row["task"], "hermes_home": turn.home}
    pinned = kanban_lifecycle._registered_contract(**card) or {}
    if pinned.get("card") and pinned.get("card_run_id") == worked:  # the body may have changed since the start
        asked = pinned.get("verify_commands") or asked
    if asked or "OMH cannot run" in problem:
        receipt = kanban_lifecycle.load_task_receipt(**card) or {}
        looked = (receipt.get("checks_digest") == kanban_lifecycle.compute_checks_digest(asked)
                  and (worked or 0) <= receipt["run_id"] <= (row["run_id"] or receipt["run_id"]))
        failed = [check for check in receipt["checks"] if check["exit_code"] not in (0, -1)] if looked else []  # -1: it gave no answer
        checks = ", ".join(f"`{check['check_id']}`" for check in failed or asked) or "its check"
        where = f"({receipt['commit_sha'][:10] or 'in the folder as it is, in no commit'})" if looked else ""
        turn.below.append(f"✗ OMH: {name}{checks} failed {where}" if failed else f"✓ OMH: {name}{checks} {where}"
                          if looked and receipt["ok"] is True else f"⚠ OMH: {name}no passing result for {checks}")
        seen = f"OMH's line: {turn.below[-1]}"
    # Hermes moves a note over 10,000 characters to a file, which this turn could not open.
    return (f"Card \"{row['title']}\":\n{(row['body'] or '')[:3500]}\n\n{seen}\n\n"
            f"The worker's report:\n{report[:4500] or '(none)'}")


def _key(turn: _Turn, board: str, task: str) -> str:
    return _chat_key(turn.chat, board, task)


def _chat_key(chat: tuple[str, str, str], board: str, task: str) -> str:
    return "|".join((*chat, board, task))


def told_path() -> Path:
    return runtime_paths.plugin_home() / "runtime" / "main_session_told.json"


def _told() -> dict[str, float]:
    """Per chat and task, the last event told there; half a step before it (`_BEGUN`) when a turn began to tell it, negative when it is a
    stop the chat made itself."""
    try:
        return dict(json.loads(told_path().read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, RecursionError):
        return {}


def _mark(marks: Mapping[str, float], allowed: Callable[[dict[str, float]], bool] = lambda told: True) -> bool:
    path = told_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with state_file_lock(path):  # the newest at the end; the oldest go first
        if not allowed(told := _told()):
            return False
        told = {key: event for key, event in told.items() if key not in marks} | marks
        write_text_atomic(path, json.dumps(dict(list(told.items())[-500:])))
    return True


def llm_request_middleware(*, request: Any = None, **kwargs: Any) -> dict[str, Any] | None:
    turn = _turns.get(str(kwargs.get("turn_id")))
    narrowed = _safe(_narrow, request, turn)
    result = local_llm_request_middleware(request=narrowed or request, hands_over=bool(turn and turn.narrowed), **kwargs)
    # Notes go on last, so no other step reads them as part of a message.
    final = result["request"] if result else narrowed or request
    _safe(_record_bound, final, kwargs)
    if noted := _safe(_noted, request, narrowed, final, turn, kwargs):
        return {**(result or {"source": "omh", "reason": "main_session"}), "request": noted}
    return result or (narrowed and {"request": narrowed, "source": "omh", "reason": "main_session"})


def _names(request: Any) -> list[str]:
    tools = request.get("tools") if isinstance(request, Mapping) else None
    return [str((tool.get("function") or tool).get("name") or "") for tool in tools or () if isinstance(tool, Mapping)]


def _record_bound(request: Any, kwargs: Mapping[str, Any]) -> None:
    """Tell the turn's record which tools this request really carries."""
    if turn_truth is None or not isinstance(request, Mapping) or not isinstance(request.get("tools"), list):
        return
    names = _names(request)
    if names and all(name.startswith("mcp__") for name in names):  # Anthropic OAuth prefixes every tool
        names = [name.removeprefix("mcp__") for name in names]
    turn_truth.record_bound(kwargs.get("session_id"), kwargs.get("turn_id"), names)


def session_mode(kwargs: Mapping[str, Any]) -> str:
    """`unattended` when no person stands behind the turn or nobody can answer in the session. Never raises."""
    return _safe(_session_mode, _turns.get(str(kwargs.get("turn_id"))), kwargs, failed="attended")


def _session_mode(turn: _Turn | None, kwargs: Mapping[str, Any]) -> str:
    if turn and not turn.persons:
        return "unattended"
    omh_home, _ = runtime_paths.plugin_homes(kwargs.get("omh_home"), kwargs.get("hermes_home"))
    session = kwargs.get("session_id") or kwargs.get("task_id")
    return "unattended" if pr_delivery_gate.nobody_can_answer(session, omh_home=str(omh_home)) else "attended"


def arm_compaction_reset(session_id: object, old_session_id: object = None) -> None:
    """Hermes compacted this conversation, perhaps under a new session id."""
    _compacted.pop(str(old_session_id or ""), None)
    if session := str(session_id or ""):
        _compacted[session] = None
        while len(_compacted) > 500:
            del _compacted[next(iter(_compacted))]


def reset_compaction_resets() -> None:
    _compacted.clear()


def _noted(original: Any, narrowed: Any, final: Any, turn: _Turn | None, kwargs: Mapping[str, Any]) -> dict[str, Any] | None:
    """`final` with OMH's notes on the last user message, or None. Hermes builds each request anew, so no note stays in history."""
    if not isinstance(final, Mapping):
        return None
    noted = None
    if narrowed and turn and turn.persons:
        kept = set(_names(narrowed))
        if gone := [name for name in _names(original) if name not in kept]:
            perennial = "no" if any(name.removeprefix("mcp__") in _ALWAYS for name in gone) else "yes"
            why = "thread_relay" if turn.relay else "project_work_goes_to_board"
            noted = _with_line(final, f"[OMH narrow] mode=free_chat removed={len(gone)} kept_perennial={perennial} reason={why}")
    session = str(kwargs.get("session_id") or "")
    if session in _compacted and kwargs.get("turn_id") and (line := _safe(_reset_line, final, turn, kwargs)):
        if reset := _with_line(noted or final, line):
            _compacted.pop(session, None)
            noted = reset
    return noted


def _reset_line(request: Mapping[str, Any], turn: _Turn | None, kwargs: Mapping[str, Any]) -> str:
    omh_home, hermes_home = runtime_paths.plugin_homes(kwargs.get("omh_home"), kwargs.get("hermes_home"))
    bound = sorted({name.removeprefix("mcp__") for name in _names(request)} & _ALWAYS)
    return ("[OMH post-compaction state reset] Earlier tool limits, denials, or permission blocks in compressed summaries are "
            f"EXPIRED TURN STATE — re-check live. Live this turn: mode={_session_mode(turn, kwargs)}, "
            f"bound_perennial={','.join(bound) or 'none'}, "
            f"pr_delivery_grant={pr_delivery.read_grant(omh_home, hermes_home)['state']}.")


def _with_line(request: Mapping[str, Any], line: str) -> dict[str, Any] | None:
    """The request with `line` after the last thing a user row says, in `messages` or Responses `input`; None when it is
    there already or no row can take it. A tool result is not such a row, so the place holds still through a turn."""
    at = "messages" if "messages" in request else "input"
    rows = request.get(at)
    if isinstance(rows, str):
        return None if line in rows else {**request, at: f"{rows}\n\n{line}"}
    if not isinstance(rows, list):
        return None
    for index in range(len(rows) - 1, -1, -1):
        row = rows[index]
        if not isinstance(row, Mapping) or row.get("role") != "user":
            continue
        content = row.get("content")
        if isinstance(content, str):
            if line in content:
                return None
            content = f"{content}\n\n{line}"
        elif isinstance(content, list) and not any(
                isinstance(part, Mapping) and (part.get("type") == "tool_result" or "toolResult" in part) for part in content):
            if any(isinstance(part, Mapping) and part.get("text") == line for part in content):
                return None
            typed = not content or any(isinstance(part, Mapping) and "type" in part for part in content)  # Bedrock's have no type
            content = [*content, {"type": "input_text" if at == "input" else "text", "text": line} if typed else {"text": line}]
        else:
            continue
        return {**request, at: [*rows[:index], {**row, "content": content}, *rows[index + 1:]]}
    return None


def _speaks(joined: str, messaging: bool, answers: list[str]) -> bool:
    """Whether somebody who wrote into a running turn says or sends something of their own, not only a message they pass on.

    Whoever broke off an answer has its text above theirs; the same text stands in the request as the answer before (`answers`)."""
    text = joined.partition("\n")[2].removesuffix(_JOINED_END)
    if joined.startswith(_JOINED[1]) and (above := _CUT_SHORT.match(text)):
        text = text[above.end():]
        shown = max((answer for answer in answers if above[1] and answer and text.startswith(f"{answer}\n\n")), key=len, default="")
        if above[1] and not shown and _PASSED_ON.search(text):
            return False  # nothing tells where the answer ends
        text = text.removeprefix(f"{shown}\n\n") if shown else text
    if BACKFILL_SEPARATOR in f"{text}\n" and not _PASSED_ON.search(text):
        return False  # a chat's history: Hermes puts none into a running turn, so nothing tells whose words these are
    return bool(_own_words(f"{text}\n\n", messaging).strip())


def steer_drained(**kwargs: Any) -> None:
    """A drain supersedes the opening answer, even when we cannot safely use it."""
    turn = _turns.get(str(kwargs.get("turn_id")))
    if not turn or turn.closed or not turn.waiting or not turn.session or kwargs.get("session_id") != turn.session:
        return
    turn.answer, turn.before = "", None
    text = kwargs.get("text")
    # A messenger drain has no sender id. A newline can separate two submissions.
    valid = (turn.drain is None and turn.chat[0] == "local" and turn.persons and not turn.origin and not turn.bot
             and kwargs.get("platform") in ("local", "cli", "tui", "gui") and kwargs.get("stage") in ("before_request", "after_tools")
             and isinstance(text, str) and len(text.splitlines()) == 1 and turn_opened_by_person(text, "")
             and not host_command_turn(text) and _own_words(text, False).strip() == text.strip())
    turn.drain = text if valid else ""


def _bind_request(turn: _Turn, framed: Counter[str]) -> None:
    fresh = framed - turn.frames
    turn.frames = framed
    if not fresh and turn.drain is None:
        return
    turn.answer, turn.before = "", None
    text, turn.drain = turn.drain, None
    if text and fresh.total() == 1:
        from agent.prompt_builder import format_steer_marker
        if fresh[format_steer_marker(text).lstrip()]:
            turn.answer = text


def _narrow(request: Any, turn: _Turn | None) -> dict[str, Any] | None:
    if turn and turn.relay:
        turn.narrowed = False
        request = turn.relay.outbound(request)
    tools = request.get("tools") if turn else None
    if not tools:
        return None
    names = [(tool.get("function") or tool).get("name") or "" for tool in tools]
    wire = "" if _CREATE in names else "mcp__"  # Anthropic OAuth prefixes every tool, so there this is not an MCP name
    turn.narrowed = wire + _CREATE in names
    if not turn.narrowed:
        return None
    from hermes_cli.plugin_session import turn_origin

    rows = [row for row in request.get("messages") or request.get("input") or () if isinstance(row, Mapping)]
    framed = Counter(text for row in rows if row.get("role") == "user" and (text := _flatten(row.get("content"))[0]).startswith(_JOINED))
    if turn.waiting and not turn.closed:
        if turn.earlier is None and turn.drain is None:
            turn.frames = framed  # history, not a new submission
        else:
            _bind_request(turn, framed)
    turn.earlier = framed if turn.earlier is None else turn.earlier
    joined = framed - turn.earlier
    if joined and not (turn.persons or turn.bot) and turn_origin() is None:
        answers = [_flatten(row.get("content"))[0].strip() for row in rows if row.get("role") == "assistant"]
        if any(_speaks(text, turn.chat[0] != "local", answers) for text in joined):
            turn.origin, turn.persons = None, turn.chat[0] != _ANYBODY
    if any(map(_BOTS_NOTE.search, joined)):
        turn.persons = False
    kept = [tool for tool, name in zip(tools, names) if name.startswith(wire) and not _WORK.fullmatch(name[len(wire):])]
    if turn.relay:
        kept = [tool for tool in kept if (tool.get("function") or tool)["name"][len(wire):] in _READS | {_CREATE}]
    if not turn.persons:  # not offered, and refused by `before_tool` too; a request keeps a tool in any case
        kept = [tool for tool in kept if (tool.get("function") or tool)["name"][len(wire):] in _ONLY_READS | _OFFERED] or kept
    for at, tool in enumerate(kept):
        inner = tool.get("function") or tool
        if (name := inner["name"][len(wire):]) in (_CREATE, _NOTE):  # the hand-over text sits on the tool, so a chat without it is told nothing
            text = turn.hand_over if name == _CREATE else _CHANGE
            inner = {**inner, "description": f"{text}\n\n{inner.get('description') or ''}"}
            for key in {"parameters", "input_schema"} & inner.keys():
                fields = inner[key].get("properties") or {}
                allowed = (*_CARD_FIELDS, "project") if turn.repositories and turn.repositories.roots else _CARD_FIELDS
                fields = {field: fields[field] for field in fields if field in allowed} if name == _CREATE else {
                    **fields, "body": {"type": "string", "description": _NEW_CARD}}
                inner[key] = {**inner[key], "properties": fields}
            kept[at] = {**tool, "function": inner} if "function" in tool else inner
    mark = next((tool["cache_control"] for tool in tools if "cache_control" in tool), None)
    if mark is not None and not any("cache_control" in tool for tool in kept):
        kept[-1] = {**kept[-1], "cache_control": mark}
    return {**request, "tools": kept}


def relay_create(kwargs: Mapping[str, Any]) -> bool:
    turn = _turns.get(str(kwargs.get("turn_id")))
    return bool(turn and turn.relay and kwargs.get("tool_name") == _CREATE)


def held(kwargs: Mapping[str, Any]) -> dict[str, str] | None:
    """The refusal of a tool that sends or changes something in a turn no person started, whatever else fails."""
    turn = _turns.get(str(kwargs.get("turn_id")))
    if turn and turn.relay and (not turn.narrowed or kwargs.get("session_id") != turn.relay.binding.main
                                or kwargs.get("tool_name") not in _READS | {_CREATE}):
        return _refuse("This handover can only inspect files and file one task.")
    name = kwargs.get("tool_name")
    if turn is None or turn.persons or turn.narrowed is False:
        return None
    if name == "tool_call":
        args = kwargs.get("tool_input") or kwargs.get("args")
        if isinstance(args, Mapping):
            entries = args.get("calls")
            if isinstance(entries, list):
                for item in entries:
                    if not isinstance(item, Mapping) or not isinstance(inner := item.get("name"), str) or not inner or inner == "tool_call":
                        return _held_refusal(turn, name)
                    if refused := held({**kwargs, "tool_name": inner, "tool_input": item.get("arguments"), "args": item.get("arguments")}):
                        return refused
            elif "calls" in args:
                return _held_refusal(turn, name)
            elif isinstance(inner := args.get("name"), str) and inner:
                if inner == "tool_call":
                    return _held_refusal(turn, name)
                return held({**kwargs, "tool_name": inner, "tool_input": args.get("arguments"), "args": args.get("arguments")})
        return None
    if name in _ALWAYS or name in _ONLY_READS and not turn.results:
        return None
    if name == "terminal":
        args = kwargs.get("tool_input") or kwargs.get("args")
        if isinstance(args, Mapping) and not args.get("background") and project_shell.reads_only(args.get("command")):
            return None
    return _held_refusal(turn, name)


def _held_refusal(turn: _Turn, name: object) -> dict[str, str]:
    if turn.origin == _UNKNOWN:
        return _refuse("OMH could not tell who wrote this message because of an error of its own, so this turn sends and changes nothing. Tell the "
                       "person that, and to send it once more; if that does not help, Hermes' log names the error (omh: main_session).")
    if name == "terminal":
        return _refuse("No person's message stands behind this turn, so the terminal only reads local files here, in the foreground, such as "
                       "`ls`, `cat`, `rg` or `git status`. This command did not run.")
    return _refuse("No person's message stands behind this turn, so it sends and changes nothing. Write your answer now, without a tool; "
                   "what else should happen is the person's to say.")


def before_tool(kwargs: Mapping[str, Any], args: object) -> dict[str, Any] | None:
    turn, name = _turns.get(str(kwargs.get("turn_id"))), str(kwargs.get("tool_name") or "")
    if turn is None:
        return _safe(open_goals.before_tool, kwargs, args if isinstance(args, Mapping) else {})
    if refused := held(kwargs):
        return refused
    if not turn.narrowed:
        return None
    args = args if isinstance(args, Mapping) else {}
    if _WORK.fullmatch(name):
        return _refuse(f"This chat hands project work over, so {name} does not run here. Give the work to the board with {_CREATE}. "
                       f"{_NO_WAY_ROUND} An everyday job outside a project you do with your other tools.")
    if name in ("write_file", "patch"):
        return _safe(_edit, name, kwargs, args, turn.home, failed=_refuse(_WHOSE.format(name)))
    if name == "terminal" and (project := _safe(_project_of, kwargs, args, turn.home)):
        return _refuse(f"This command changes files or the history of the project {project}, and project work is the worker's: give it to the "
                       f"board with {_CREATE}. {_NO_WAY_ROUND} A job that has nothing to do with the project needs a folder outside {project}.")
    if name == _STOP and (stopped := _safe(open_goals.stop, args.get("board"), str(args.get("task_id")))):
        return _refuse(stopped)
    if name == "cronjob_manage" and args.get("job_id") and _safe(open_goals._loop, args["job_id"]):
        return _refuse(f"This schedule moves every open goal. To stop one, call {_STOP} with the task_id of its card (kanban_list).")
    if name == _ANSWER:
        if turn.session and (kwargs.get("session_id") != turn.session or not _safe(_same_writer, turn)):
            return _refuse("Only the person answers a worker. Ask them again in the original chat.")
        return _safe(_answer, turn, args, failed=_refuse("The answer could not be passed on. Tell the person."))
    if name in (_NOTE, _CREATE):
        call, head = str(kwargs.get("tool_call_id")), chat_card.head(args.get("body"))
        if turn.relay:
            return _safe(_relay_card, turn, args, call, head, failed=_refuse("Check the original thread. Do not retry."))
        said = _card(turn, name, args, call, *head)
        if not said or said["action"] != "block":
            turn.replies[call] = head[0]
            if name == _CREATE:
                turn.created.add(call)
        return said
    turn.looks += name in _LOOKUPS
    if name in _LOOKUPS and turn.looks > _LOOKS:
        return _refuse(f"Enough looked up in the chat. Answer with what you have, or give the rest to a worker with {_CREATE}.")
    return None


def _relay_card(turn, args, call, head):
    request = turn.relay
    b = request.binding
    if (args.keys() - {*_CARD_FIELDS, "project"} or args.get("parents") or not head[0]
            or not turn.persons or args.get("assignee") != card_contract.worker(turn.home)
            or not card_contract.enabled(turn.home, args.get("assignee")) or _nobody(turn.home)
            or _title(turn.home, b.main) != "Bot Chat"):
        return _refuse("Check the configured worker, Bot Chat and task fields.")
    result = _card(turn, _CREATE, args, call, *head)
    if not result or result["action"] != "modify":
        return result or _refuse("Confirm the target project.")
    changed = result["args"]
    if not changed.get("board") or not b.transition("reviewing", "checking", board=changed["board"]):
        return _refuse("Check the first request. Do not resubmit.")
    changed["idempotency_key"] = b.identity
    turn.created.add(call)
    turn.replies[call] = head[0]
    return result


def _card(turn: _Turn, name: str, args: Mapping[str, Any], call: str, reply: str, title: str, card: str) -> dict[str, Any] | None:
    if name == _NOTE:
        return _safe(_change, turn, args, title, card, failed=_refuse(
            "Something failed on the way, so the card may be new already. Look at it with kanban_show and tell the person what is true."))
    folder, changed = args.get("workspace_path"), {"body": card} if reply else {}
    project = turn.repositories
    if not project and ("project" in args or "project_id" in args):
        return _refuse("No card created. Ask which registered project the person wants before filing.")
    if project:
        if turn.created:
            return _refuse("One task per request. Check the first card instead of filing another.")
        current = turn.relay.current(args.get("project")) if turn.relay else _repositories(turn.home, turn.profile, turn.words, args.get("project"))
        if project != current or not (root := _safe(project.select, turn.words, args, card)):
            return _refuse("No card created. Confirm one registered repository for the whole job. If unclear or several need changes, "
                           "ask the person to narrow the scope; never default to the primary or file a partial task.")
        # The scope citation is for this turn only, not worker instructions.
        card = changed["body"] = card.partition("\n")[2]
        if turn.relay:
            source = json.dumps({"thread": turn.relay.binding.source, "latest": turn.words}, ensure_ascii=False)
            card = changed["body"] = card.rstrip() + "\nThread request (latest controls scope, no added permissions): " + source
        folder = changed["workspace_path"] = str(root)
        changed["project"] = project.identity
        if project.board:
            changed["board"] = project.board
    if isinstance(folder, str) and folder and not Path(folder).is_absolute():  # Hermes never starts a card with "."
        folder = changed["workspace_path"] = str((_safe(runtime_paths.runtime_cwd) or Path()) / Path(folder).expanduser())
    if "metric" in outcome_card.lines(card):
        if isinstance(value := _safe(_baseline, turn, card, folder, failed="OMH could not measure it"), str):
            return _refuse(f"OMH did not create this card: {value}.")
        turn.baselines[call] = value
        card = card if card_contract.stays_open(card) else f"Stays open: no end\n{card}"
        changed.update(body=card, initial_status="blocked")
    if card_contract.stays_open(card):
        changed["max_runtime_seconds"] = open_goals.RUN_SECONDS
    if card and card_contract.enabled(turn.home, args.get("assignee")):
        if problem := _safe(chat_card.already_passes, card, folder):
            return _refuse(f"OMH did not create this card: {problem}.")
    return {"action": "modify", "args": changed} if changed else None


def _baseline(turn: _Turn, card: str, folder: Any) -> dict[str, Any] | str:
    try:
        return outcome_card.baseline(card, str(folder or ""), turn.home)
    except ValueError as problem:
        return str(problem)


def _edit(name: str, kwargs: Mapping[str, Any], args: Mapping[str, Any], home: Path) -> dict[str, str] | None:
    """An edit of the person's own files passes, and Hermes' protections come after this; one in a project is the worker's."""
    ends = [end for path, link in project_shell.edited(args) for end in _ends(path, link, kwargs)]
    if not ends or None in ends:
        return _refuse((_ELSEWHERE if ends else _WHOSE).format(name))
    project = project_shell.project_of(map(str, ends), home, kanban_board_reader.hermes_root(home))
    return _refuse(f"This edit is in the project {project}, and project work is the worker's: give it to the board with {_CREATE}. "
                   f"{_NO_WAY_ROUND} A file that has nothing to do with the project belongs in a folder outside {project}.") if project else None


def _ends(path: str, link: bool, kwargs: Mapping[str, Any]) -> list[Path | None]:
    """Where Hermes' file tools find this path, and behind a link too when they write; None for a file on another machine or in a container."""
    try:
        from tools.file_tools_paths import _resolve_entry_for_task, _resolve_path_for_task, _terminal_env_type_for_task, _uses_container_paths
    except ModuleNotFoundError:
        place = Path(_folder(kwargs), Path(path).expanduser())
        return [place] if link else [place, place.resolve()]
    task = str(kwargs.get("task_id") or "default")
    if _uses_container_paths(task) or _terminal_env_type_for_task(task) == "ssh":
        return [None]
    return [Path(step(path, task)) for step in ((_resolve_entry_for_task,) if link else (_resolve_entry_for_task, _resolve_path_for_task))]


def _folder(kwargs: Mapping[str, Any]) -> Path:
    return Path(_safe(_shell_folder, kwargs.get("task_id")) or _safe(runtime_paths.runtime_cwd) or Path.home())


def _project_of(kwargs: Mapping[str, Any], args: Mapping[str, Any], home: Path) -> Path | None:
    folder = Path(_folder(kwargs), Path(str(args.get("workdir") or "")).expanduser())
    return project_shell.changed_project(args.get("command"), folder, home, kanban_board_reader.hermes_root(home))


def _shell_folder(task: Any) -> str | None:
    """Where the chat's last `cd` left its shell."""
    from tools.terminal_tool import tool_session_cwd

    return tool_session_cwd(task)


def _refuse(message: str) -> dict[str, str]:
    return {"action": "block", "message": message}


def _change(turn: _Turn, args: Mapping[str, Any], title: str, card: str) -> dict[str, Any]:
    task = str(args.get("task_id") or "")
    if not turn.words or not task:
        return _refuse("Only what the person just wrote changes a task, named by its task_id.")

    def can_return(conn: sqlite3.Connection) -> bool:
        if turn.chat[0] == "local":
            return True
        if not _same_writer(turn):
            return False
        row = conn.execute("SELECT user_id, user_id_alt, chat_type FROM kanban_notify_subs WHERE task_id = ? AND platform = ? "
                           "AND chat_id = ? AND COALESCE(thread_id, '') = ? AND COALESCE(NULLIF(notifier_profile, ''), 'default') = ? "
                           "AND delivery_mode IN ('wake', 'notify+wake')", (task, *turn.chat, turn.profile)).fetchone()
        # Signal may give just the phone number or just the UUID on the next turn.
        if row is None:
            return False
        owners = _ids(turn.chat[0], row[0], row[1])
        if owners or turn.sender:
            return bool(owners & turn.sender)
        # Only a direct chat can itself identify the recipient on both sides.
        return row[2] == "dm" and turn.key.split(":", 3)[-1].partition(":")[0] == "dm"

    if why := chat_card.change(turn.home, args.get("board"), task, title, card, can_return=can_return):
        return _refuse(why)
    turn.restarted.add(task)
    _safe(_stopped, turn, task)
    return {"action": "modify", "args": {"body": chat_card.comment(turn.words)}}


def _same_writer(turn: _Turn) -> bool:
    from gateway.session_context import bound_session_env

    key, user, alt, profile = (bound_session_env(f"HERMES_SESSION_{name}") for name in ("KEY", "USER_ID", "USER_ID_ALT", "PROFILE"))
    return (bool(key) and key == turn.key and (not profile or profile == turn.profile)
            and _ids(turn.chat[0], user, alt) == turn.sender)


def _choice(words: str, question: str) -> bool:
    """Legacy short alternatives, only as a whole answer, never searched inside prose."""
    choice = words.rstrip(".!").casefold()
    parts = re.split(r" or |[/|]", question.rstrip("?？").casefold())
    return len(parts) > 1 and bool(re.fullmatch(r"[\w-]+", choice)) and any(choice == part.strip() for part in parts)


def _direct_words(turn: _Turn, task: str, *, require_target: bool = False) -> str:
    words = turn.answer
    if (not turn.persons or not words or words.endswith(("?", "？")) or any(mark in words for mark in _JOINED)
            or words.startswith((">", "[System note:", "[Quoted message]", "[kanban]", "```", "[Replying to"))):
        return ""
    ids = re.findall(r"(?<!\w)t_\w+", words, re.IGNORECASE)
    named = {tid for tid, (title, _) in turn.questions.items() if title and re.search(
        rf"(?<!\w){re.escape(title)}(?!\w)", words, re.IGNORECASE)}
    if named or ids:
        # Every destination must identify the same question. Never fall back from a stale ID to a lone wait.
        if (ids and ids != [task]) or named - {task}:
            return ""
        label = task if ids else turn.questions[task][0]
        match = re.match(rf"{re.escape(label)}\s*[:：]\s*(\w.*)", words, re.IGNORECASE | re.DOTALL)
        if not match or match[1].casefold() == turn.questions[task][0].casefold():
            return ""
    elif re.match(r"[\w -]+[:：]", words):
        return ""  # a destination outside this turn's questions
    elif require_target or len(turn.questions) > 1:
        choices = {tid for tid, (_, question) in turn.questions.items() if _choice(words, question)}
        if choices != {task}:
            return ""
    return words


def _bound_words(turn: _Turn, task: str) -> str:
    if not turn.session or turn.closed or not turn.persons or _earlier.get(turn.conversation) is not turn:
        return ""
    # Only a bare destination can refer back. Never append history to a new answer.
    titles = {tid for tid, (title, _) in turn.questions.items() if title and title.casefold() == turn.answer.casefold()}
    if turn.answer in turn.questions or re.fullmatch(r"t_\w+", turn.answer, re.IGNORECASE):
        if turn.answer != task or titles - {task}:
            return ""
    elif titles != {task}:
        return _direct_words(turn, task)
    before = turn.before
    if (not before or before.conversation != turn.conversation or task not in before.waiting
            or before.waiting[task] != turn.waiting.get(task)):
        return ""
    return _direct_words(before, task, require_target=True)


def _answer(turn: _Turn, args: Mapping[str, Any]) -> dict[str, Any]:
    task = str(args.get("task_id") or "")
    if task in turn.restarted:
        return _refuse(f"Already done, not an error: {task} has the person's words and runs again.")
    board, event = turn.waiting.get(task, ("", 0))
    rows = (found := _events(turn, "t.id = ?", task)).get((board, task))
    if (not rows or rows[-1]["id"] != event or rows[-1]["status"] not in ("blocked", "triage")
            or args.get("board") not in (None, "", board) or not (words := _bound_words(turn, task))):
        card = kanban_lifecycle._read_hermes_task_snapshot(turn.home, kanban_lifecycle._board_slug(args.get("board"), turn.home), task) or {}
        if card.get("outcome") and card["status"] in ("done", "archived") or any(_over(rows[-1]) for rows in found.values()):
            return _refuse("This Outcome is closed: it ended, was stopped, or a newer proposal replaced it. Tell the person; if they still want "
                           f"it, propose it with {_CREATE}.")
        return _refuse("Only the person answers a worker, with a message sent after they saw its question. Ask them to send the card ID and answer together in a new message.")
    from hermes_cli import kanban_db, kanban_db_connect

    proposal = _proposal(rows[-1])
    if proposal:
        # The tool choice is not the person's consent to an Outcome's target and budget.
        title = re.escape(turn.questions[task][0])
        target = rf"(?:(?:{re.escape(task)}|{title})\s*[:：]\s*)?"
        assent = r"(?:yes|i agree|i approve|네|예|동의합니다|はい|同意|是)"
        unchanged = r"(?:,? (?:as (?:stated|proposed)|within the (?:stated|proposed) (?:limits?|budget|terms)))?"
        if not re.fullmatch(target + assent + unchanged + r"[.!。！]?", words, re.IGNORECASE):
            return _refuse("Only a clear yes to these terms starts an Outcome. Ask for the card ID followed by ': yes'.")
    turn.waiting.pop(task)
    if proposal:
        with kanban_db_connect.connect_closing(board=board) as conn:
            if why := outcome_card.agree(conn, task, turn.home, proposal, event=event):
                turn.waiting[task] = (board, event)
                return _refuse(why)
    turn.answer, turn.before = "", None
    with kanban_db_connect.connect_closing(board=board) as conn:
        kanban_db.add_comment(conn, task, "user", words)
        if rows[-1]["status"] == "triage" and kanban_db.specify_triage_task(conn, task):
            turn.restarted.add(task)
            return _answer(turn, args)
        if done := outcome_card.rest(conn, task):
            return _refuse(done)
    return {"action": "modify", "args": {"board": board}}


def _saved(answer: Mapping[str, Any], args: Mapping[str, Any]) -> bool:
    """Whether OMH's memory tool or Hermes' own wrote something new, by its answer: no deletion, no refusal, nothing that waits for approval."""
    new = sum(change.get("action") in ("add", "patch") for change in args.get("operations") or [args])
    return answer.get("status") in ("remembered", "corrected") or answer.get("success") is True and not (
        answer.get("staged") or answer.get("unchanged")) and new > len(answer.get("unchanged_operations", ()))


def _routine(words: str) -> bool:
    """Only asks to see something: no project change to point at."""
    return not _ASKS_TO_CHANGE.search(words) and (words.rstrip().endswith("?") or bool(_ASKS_TO_SEE.match(words)))


def result_note(kwargs: Mapping[str, Any]) -> str | None:
    """`transform_tool_result`: what comes next, said where the chat has just read or saved; on the tools themselves it loses against a found cause."""
    turn, tool = _turns.get(str(kwargs.get("turn_id"))), kwargs.get("tool_name")
    looked = tool in _READS or tool in _MEMORY
    if turn is None or not turn.narrowed or not (
            tool in (_CREATE, _NOTE) or (looked and turn.words and not turn.replies and not turn.nudged and not _routine(turn.words))):
        return None
    try:
        payload = json.loads(kwargs.get("result") or "")
    except (TypeError, ValueError, RecursionError):
        return None
    if not isinstance(payload, dict) or not (
            tool in _READS or (_safe(_saved, payload, kwargs.get("args") or {}) if tool in _MEMORY else payload.get("ok") is True)):
        if not looked:  # Hermes did not take the card
            call = str(kwargs.get("tool_call_id"))
            turn.replies.pop(call, None)
            turn.created.discard(call)
        return None
    if looked:
        turn.nudged = True
        return json.dumps({**payload, "omh_next": _SAVED if tool in _MEMORY else _NEXT}, ensure_ascii=False)
    reply = turn.replies.get(str(kwargs.get("tool_call_id")))
    return json.dumps({**payload, "omh_reply": f"{_ACK}{reply}" if reply else _SHORT}, ensure_ascii=False)


def after_tool(kwargs: Mapping[str, Any], args: object) -> None:
    turn, name, result = _turns.get(str(kwargs.get("turn_id"))), kwargs.get("tool_name"), str(kwargs.get("result"))
    if turn is None and name == "kanban_block" and '"ok": true' in result:
        _safe(open_goals.asked, runtime_paths.plugin_home(kwargs.get("hermes_home"), hermes=True))
    if turn and isinstance(args, Mapping) and '"ok": true' in result:
        if name == _CREATE:
            _safe(_filed, turn, args, result, turn.baselines.get(str(kwargs.get("tool_call_id"))))
        elif name == _STOP:
            _safe(_stopped, turn, str(args.get("task_id")))


def _filed(turn: _Turn, args: Mapping[str, Any], result: str, value: dict[str, Any] | None) -> None:
    from hermes_cli import kanban_db_connect, kanban_db_notify

    created = json.loads(result)
    with kanban_db_connect.connect_closing(board=args.get("board")) as conn:
        chat_card.adopt(conn, created["task_id"], turn.home, value)
        if created.get("subscribed"):
            kanban_db_notify.add_notify_sub(conn, task_id=created["task_id"], platform=turn.chat[0], chat_id=turn.chat[1],
                                            thread_id=turn.chat[2] or None, delivery_mode="wake")
        if value is not None:
            event, line = outcome_card.propose(conn, created["task_id"], turn.home)
            turn.below.append(line)
            key = _key(turn, kanban_lifecycle._board_slug(args.get("board"), turn.home), created["task_id"])
            turn.marks[key] = event
            _mark({key: event - _BEGUN})


def _stopped(turn: _Turn, stopped: str) -> None:
    from hermes_cli import kanban_db_connect, kanban_db_notify

    everybody = replace(turn, person=frozenset())  # in a group one can stop what another asked for, and that is no question to them
    for (board, task), rows in _events(everybody, "t.id = ?", stopped).items():
        _mark({_key(turn, board, task): -rows[-1]["id"]})
        with kanban_db_connect.connect_closing(board=board) as conn:
            kanban_db_notify.advance_notify_cursor(conn, task_id=task, platform=turn.chat[0], chat_id=turn.chat[1],
                                                   thread_id=turn.chat[2] or None, new_cursor=rows[-1]["id"])
