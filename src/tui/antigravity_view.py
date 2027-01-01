"""OMH keyboard, composer, scrollback and local workflow previews for `omh --antigravity`."""
from __future__ import annotations

from contextlib import contextmanager, suppress
from dataclasses import dataclass
import os
from pathlib import Path
from queue import Empty, Queue
import re
from threading import Thread
import time
from typing import Literal, TYPE_CHECKING

from ..mcp.bridge import _call_tool
from ..paths import OmhPaths
from ..skin_pack import effective_theme, theme_names
from ..plugin_bundle.omh.hud_text import elapsed_text
from . import proofread
from .agent_runtime import AgentRuntime, LIVE_PAGES, SWITCH_AGENT
from .agent_switch import Link, from_transcript, offer
from .antigravity_accounts import MAIN, root
from .antigravity_browse import Browser
from .antigravity_input import Image, attach, check_attachments, submission_error
from .antigravity_panels import Panels
from .antigravity_questions import Question
from .antigravity_review import ModeReview, preview
from .antigravity_session import AgentError, CONFIGURE, LIST, NotQueued, PROMPT, Session, nearest_effort
from .antigravity_shell import ALIASES, SHORTCUTS, Suggestions, attachments, plan_lines, split, while_working
from .antigravity_work import Work, workflow
from .composer import COMPLETE, Composer, ComposerAction, EXIT, INTERRUPT, SUBMIT
from .frame import Frame, MODE_NORMAL, MODE_PLAN, build_frame
from .fuzzy import search_key, subsequence_tail
from .keys import (BACKSPACE, CHAR, DOWN, END, ENTER, ESCAPE, HOME, LEFT, PAGE_DOWN, PAGE_UP, RIGHT, UP,
                   BUTTON_LEFT, WHEEL_DOWN, WHEEL_UP, Key, KeyDecoder, Mouse, Paste, list_nav_step)
from .markdown import clean_text
from .screen import LiveRegion
from .style import Line, Span, Style
from .terminal import Terminal
from .terminal_shell import QUEUE_EDIT_HINT, QUEUE_HELD_HINT, live_tail, queue_lines
from .theme import Theme, build_theme, theme_named, without_colour
from .transcript import NOTICE_WARN
from .width import cell_width, truncate_left, truncate_line, without_last_cluster, wrap

if TYPE_CHECKING:
    from .agent_sync import Sync
    from .antigravity import Wire

COMMANDS = {
    "/model": "Pick an agy model · Ctrl+G while drafting",
    "/effort": "Choose the thinking level · Ctrl+T while drafting",
    "/hermes": "Return to Hermes",
    "/hermes context": "Quote recent Hermes messages in a draft",
    "/omh ": "Add a task to find a workflow locally",
    "/dag ": "Preview a goal · /dag run GOAL to stage in Hermes",
    "/agents ": "Live workers with Sync · TASK to stage in Hermes",
    "/persistent": "Live with Sync · stage pause, resume or stop in Hermes",
    "/kanban": "Shared tasks · live to inspect tickets · hermes to manage",
    "/todos": "Inspect the agy plan and any synced steps",
    "/hooks": "Check optional integration · visit alerts: bell or off",
    "/usage": "Show visit tokens and context · /usage quota queries main only",
    "/status": "Show this visit's model, effort, tools and sync",
    "/permissions": "Review requests or change the native agy mode",
    "/theme": "Choose a theme for this visit",
    "/hud": "Choose a compact or full status line",
    "/details": "Toggle live tool details · Ctrl+O",
    "/keys": "Show keyboard shortcuts",
    "/session": "Show the resume command",
    "/sessions": "Browse agy chats in this folder · new consent on switch",
    "/new": "Open a separate chat after a fresh access choice",
    "/resume": "Choose a conversation · fast resume when available",
    "/reconnect": "Reopen this session without resending any messages",
    "/branch": "Fork this chat · /fork at to pick an earlier turn",
    "/fork": "Branch without changing the original pair",
    "/roots": "Show workspace folders · add PATH or clear with fresh consent",
    "/file": "Pick a workspace file · @name then Tab in a message",
    "/cost": "Usage, including native figures when available",
    "/reasoning": "Choose the thinking level",
    "/history": "Find and inspect messages in this chat",
    "/rewind": "Edit a previous message · keeps the original history",
    "/diff": "Inspect Git changes here",
    "/copy": "Copy the last completed reply",
    "/image ": "Attach a local image by path",
    "/paste": "Stage clipboard image or text · Ctrl+V",
    "/queue ": "Queue text · move, edit, cancel, pause, resume or clear",
    "/steer ": "Stop this turn, then send new guidance as the next turn",
    "/help": "List commands and keys",
    "/exit": "Leave this chat",
    "/defaults": "Save or apply choices · agent hermes|antigravity for bare omh",
    "/timestamps": "Turn times · on or off",
    "/wallpaper": "Living background · on or off",
    "/skills": "Browse skills by name · refresh",
    "/workspace": "Shared dashboard · live for current activity",
    "/memory": "Browse project records · capture proposes for review",
    "/sync": "Check paired sharing · preview, refresh, pause, resume or off",
    "/places": "Live Hermes overview with Sync",
    "/inbox": "Open questions and pending decisions",
    "/signals": "Inspect signals for the paired workspace",
    "/artifacts": "Browse generated artifacts",
    "/bots": "Inspect bot status",
    "/plan": "Review native plan mode · Alt+M · Ctrl+P folds the plan",
    "/capabilities": "What this connection advertised",
    "/activity": "Reported Antigravity activity in this visit",
    "/btw ": "Branch with an optional side question in the editor · fresh consent",
    "/pairs": "Browse linked conversations in this workspace",
    "/timeline": "Visit events and saved checkpoints",
    "/transfer": "Choose a quotation to stage for review",
    "/goal": "Shared objective and acceptance criteria",
    "/subgoal": "Shared milestones and dependencies",
    "/watches": "Inspect paired Hermes schedules and health",
    "/conventions": "Review project conventions · draft mem_ID for an editable quote",
    "/mouse": "Wheel in chat: on or off · menus select, never confirm",
    "/recover": "Inspect a stalled request without retrying",
    "/request ": "Review a scoped Hermes command before staging it",
}


def _commands(chat: Session) -> list[tuple[str, str]]:
    unavailable = _unavailable(chat)
    rows = []
    for name, hint in COMMANDS.items():
        if name.rstrip() in unavailable:
            continue
        if name == '/steer ' and chat.supports_steer:
            hint = 'Guide the active turn without stopping · Ctrl+Enter'
        rows.append((f"{name.rstrip()}   {hint}", name))
    local = {name.split()[0] for name in COMMANDS} | {"/quit", *ALIASES}
    native = []
    for name in dict.fromkeys(chat.commands):
        if name and name.isprintable() and not any(c.isspace() for c in name) and "/" not in name and "/" + name not in local:
            detail = chat.command_hints.get(name, '')
            native.append((f"/{name}   agy command" + (f" · {detail}" if detail else ''), "/" + name))
    return rows[:24] + native + rows[24:]


def _unavailable(chat: Session) -> list[str]:
    advertised = {'/branch': chat.supports_fork, '/fork': chat.supports_fork,
                  '/btw': chat.supports_fork, '/plan': 'plan' in chat.choices.get('mode', {}),
                  '/resume': chat.supports_resume_list, '/sessions': chat.supports_list,
                  '/image': chat.supports_images, '/file': chat.supports_embedded or chat.supports_audio,
                  '/roots': chat.supports_dirs, '/model': bool(chat.choices.get('model')),
                  '/effort': bool(chat.choices.get('thought_level')), '/reasoning': bool(chat.choices.get('thought_level'))}
    return [key for key, supported in advertised.items() if not supported]


def _theme(paths: OmhPaths) -> Theme:
    theme = build_theme(effective_theme(paths.omh_home, "")[0])
    return without_colour(theme) if os.environ.get("NO_COLOR") else theme


def _rows(text: str, style: Style, cols: int) -> list[Line]:
    return [(Span(part, style),) for line in text.splitlines() for part in wrap(clean_text(line), max(1, cols))]


def _keys(terminal: Terminal, decoder: KeyDecoder, off_at: float | None = None):
    data = terminal.read(0.04)
    return decoder.feed(data) if data else decoder.flush(reporting=bool(getattr(terminal, 'mouse_reporting', False)),
                                                       reporting_off_at=off_at)


def _draining(terminal: Terminal, decoder: KeyDecoder, off_at: float | None = None) -> bool:
    """Discard stale input after a change of owner, keeping split pastes intact."""
    if data := terminal.read(0):
        decoder.feed(data)
    elif decoder.unsettled_input or decoder.paste_pending:
        _keys(terminal, decoder, off_at)
    else:
        return False
    return True


def _finish_input(terminal: Terminal, decoder: KeyDecoder) -> None:
    """Discard a partial key or paste with the decoder that saw its opener."""
    while decoder.holding or decoder.paste_pending:
        _keys(terminal, decoder)


@contextmanager
def account_wait(terminal: Terminal, link: Link, action: str):
    """Keep cancellation local while the agent checks storage or waits for a browser."""
    region, decoder, theme = LiveRegion(terminal.write), KeyDecoder(), _theme(link.paths)
    text = f"{link.account} · {action}…  Ctrl+C to stop waiting"

    def cancelled() -> bool:
        data = terminal.read(0)
        keys = decoder.feed(data) if data else decoder.flush()
        return any(key in (Key(ESCAPE), Key(CHAR, "c", ctrl=True), Key(CHAR, "d", ctrl=True)) for key in keys)

    try:
        cols, rows = terminal.size()
        region.render(_rows(text, theme.running, cols)[:rows], None, cols, screen_rows=rows)
        yield cancelled
    finally:
        region.clear(terminal.size()[1])
        _finish_input(terminal, decoder)


def choose_bridge(terminal: Terminal, link: Link, executable: str,
                  notice: str = "") -> bool | Literal["login", "logout"] | None:
    """No child or session before the choice. No saved preference, even on resume."""
    paths = link.paths
    region, decoder, theme = LiveRegion(terminal.write), KeyDecoder(), _theme(paths)
    named = link.account != MAIN
    hook_ready = False
    if link.hermes and not (named or link.detached or link.extra_dirs or link.recovery):
        from .antigravity_hooks import hooks_ready

        hook_ready = hooks_ready(link.cwd)
    confirm: Literal["login", "logout", "sync", "hooks"] | None = None
    link.sync = link.hooks = False
    reviewed = False
    new_offer = True
    account = f"Account: {link.account}"
    if named:
        account += f"  ·  {root() / link.account}  ·  file storage"
    if notice:
        account += f"  ·  {notice}"
    try:
        while True:
            cols, rows = terminal.size()
            label = f"Resume {link.agy}" if link.agy else "New chat"
            if link.fork_from:
                label = f"Branch from {link.fork_from}" + (f" at {link.fork_point}" if link.fork_point else "")
            elif link.fast_resume and link.agy:
                label += " · fast if available"
            if link.extra_dirs:
                label += '\nAdditional access: ' + '\n'.join(link.extra_dirs)
            if link.replaces:
                label += f" instead of {link.replaces}"
            if link.hermes:
                label += f"  ·  Linked to Hermes {link.hermes} (no messages sent)"
            keys_shown = "Y  Offer tools     N  Local previews only     "
            if link.hermes:
                keys_shown += "S  Sync + tools     "
            can_hook = hook_ready and link.agy and not link.pending_pair
            if can_hook:
                keys_shown += 'H  Hooks + Sync     '
            if named and not (link.recovery or link.fork_from):
                keys_shown += "L  Sign in     O  Sign out     "
            can_swap = (link.agy or link.replaces) and not (link.recovery or link.extra_dirs or link.fork_from or link.pending_pair)
            if can_swap:
                keys_shown += "F  New chat instead     " if link.agy else "F  Resume instead     "
            card = [(), *_rows("OMH  /  Antigravity", theme.brand, cols),
                    *_rows(account, theme.user, cols),
                    *_rows(f"{label}  ·  {link.cwd}\n{executable} acp --process-per-session", theme.muted, cols),
                    (), *_rows("Google's agent owns this chat, its tools and permissions. Prompts and files it reads "
                               "may go to Google. Use a trusted folder.", theme.text, cols), (),
                    *_rows("Offer OMH tools to agy for this session? Includes workflow planning, status, "
                           "worktrees and governed memory reads and capture.", theme.user, cols),
                    *_rows(f"OMH: {paths.omh_home}  ·  Hermes: {paths.hermes_home}", theme.muted, cols), (),
                    *_rows(keys_shown + "Esc  Back", theme.accent, cols)]
            if confirm in ('sync', 'hooks'):
                extra = (' Share both home paths and a live board grant with agy and its subprocesses. '
                         'Installed OMH hooks can supply project context and record progress. Trusted tools only.'
                         if confirm == 'hooks' else '')
                card = [(), *_rows("Sync this pair for this visit and return to Hermes?", theme.brand, cols),
                        *_rows(account, theme.user, cols), *_rows(f"{label} · {link.cwd}", theme.muted, cols), (),
                        *_rows("Adds OMH tools. Save recent visible excerpts, plan, tasks, branch and changed file "
                               "names privately in OMH. Attach changes and eligible project memory to your next "
                               "request in each chat. Google and your Hermes provider can receive them. "
                               "No turn starts on switch. Use /sync off to stop." + extra,
                               theme.text, cols), (), *_rows("Enter  Confirm     Esc  Cancel", theme.accent, cols)]
            elif confirm:
                question = ("Sign in with Google in your browser? agy will save this login in a file, not the keyring. "
                            "Use the same Google account for this folder each time."
                            if confirm == "login" else "Sign out of this folder? Local chat history will remain.")
                card = [(), *_rows(account, theme.user, cols), *_rows(executable, theme.muted, cols), (),
                        *_rows(question, theme.text, cols), (), *_rows("Enter  Confirm     Esc  Cancel", theme.accent, cols)]
            fits = len(card) <= rows
            if not fits:
                card = _rows("Enlarge to review Antigravity access. Esc cancels.", theme.warn, cols)[:rows]
            region.render(card, None, cols, screen_rows=rows)
            if new_offer:
                if _draining(terminal, decoder):
                    continue
                new_offer = False
            if confirm and fits and not reviewed:
                # A single input burst can span several terminal reads. Don't let a queued Enter approve this card.
                if buffered := terminal.read(0):
                    decoder.feed(buffered)
                    return None
                reviewed = True
            keys = _keys(terminal, decoder)
            if decoder.paste_pending or terminal.size() != (cols, rows):
                reviewed = False
                new_offer = True
                continue
            for key in keys:
                if key in (Key(ESCAPE), Key(CHAR, "c", ctrl=True), Key(CHAR, "d", ctrl=True)):
                    return None
                if not fits or len(keys) != 1 or decoder.holding:
                    continue
                if confirm:
                    if key == Key(ENTER):
                        if confirm in ('sync', 'hooks'):
                            link.sync = True
                            link.hooks = confirm == 'hooks'
                            return True
                        return confirm
                    continue
                if isinstance(key, Key) and key.name == CHAR and not (key.alt or key.ctrl):
                    choice = key.char.lower()
                    if choice in ("y", "n"):
                        return choice == "y"
                    if choice == "s" and link.hermes:
                        confirm = "sync"
                    if choice == 'h' and can_hook:
                        confirm = 'hooks'
                    if named and not (link.recovery or link.fork_from) and choice in ("l", "o"):
                        confirm = "login" if choice == "l" else "logout"
                    if choice == "f" and can_swap:
                        link.swap()
                        new_offer = True
    finally:
        region.clear(terminal.size()[1])
        _finish_input(terminal, decoder)


@dataclass
class Menu:
    title: str
    key: str
    rows: list[tuple[str, str]]  # display, exact ACP value or editable draft
    index: int = 0
    query: str = ""
    current: str | None = None
    caret: tuple[int, int] | None = None
    too_small: bool = False
    first: int = 0  # index of the first row in the most recent paint

    def matches(self) -> list[tuple[str, str]]:
        if self.key != "command":
            return subsequence_tail(self.rows, self.query, lambda row: row)
        # Keep short slash prefixes precise, but also find /omh by typing “workflow”.
        names = subsequence_tail(self.rows, self.query, lambda row: (row[1],))
        needle = search_key(self.query)
        return names or [row for row in self.rows if needle in search_key(row[0])]

    def navigate(self, key: Key | Paste) -> None:
        if step := list_nav_step(key):
            self.index = (self.index + step) % max(1, len(self.matches()))
        elif self.key not in ("draft", "recovery"):
            if key == Key(BACKSPACE):
                self.query = without_last_cluster(self.query)
            elif isinstance(key, Paste):
                if len(key.text) > 256 or not key.text.isprintable():
                    return
                self.query += key.text
            elif key.name == CHAR and not (key.ctrl or key.alt) and key.char.isprintable():
                self.query += key.char
            else:
                return
            self.index = 0

    def lines(self, cols: int, rows: int, theme: Theme) -> list[Line]:
        self.too_small = cols < 18 or rows < 5
        if self.too_small:
            self.caret = None
            return [truncate_line((Span("Enlarge · Esc back", theme.warn),), cols)]
        matches = self.matches()
        count = max(1, rows - 5)
        top = max(0, min(self.index - count // 2, len(matches) - count))
        self.first = top
        header = f"{self.title}  {self.index + 1 if matches else 0}/{len(matches)}"
        result = [(Span(header, theme.brand),)]
        if self.key != "draft":
            search = truncate_left("Filter: " + clean_text(self.query), cols - 1)
            self.caret = (1, cell_width(search))
            result.append((Span(search, theme.text),))
        if not matches:
            result.append((Span("No matches · Backspace to edit", theme.muted),))
        for i, (name, value) in enumerate(matches[top:top + count], top):
            selected = i == self.index
            line = [Span(("› " if selected else "  ") + name, theme.user if selected else theme.menu)]
            if value == self.current:
                line.append(Span(" · current", theme.ok))
            if self.key in ("model", "thought_level", "mode") and value != name:
                line.append(Span("  " + clean_text(value), theme.muted))
            result.append(tuple(line))
        return [truncate_line(line, cols) for line in result]


class View:
    def __init__(self, chat: Session, paths: OmhPaths, theme: Theme, *, link: Link | None = None,
                 active_sync: Sync | None = None) -> None:
        self.chat, self.paths, self.theme = chat, paths, theme
        self.link = link or Link(paths, Path.cwd())
        self.runtime = AgentRuntime('antigravity', paths, self.link.cwd, self.link.account)
        chat.inherit_effort = self.link.effort
        self.sync = None
        if self.link.sync and self.link.hermes and chat.servers:
            from .agent_sync import Sync

            self.sync = active_sync or Sync(self.link, 'antigravity')
            chat.servers[0]['args'].extend(['--agent-visit', self.sync.visit.name])
            chat.on_complete = self.sync.complete
        self.used = False
        self.composer = Composer()
        if self.link.hermes and not (self.link.shell or self.link.detached or self.link.replaces or self.link.recovery):
            self.composer = self.link.drafts.pop(self.link.draft_key, self.composer)
        self.browser = Browser(chat.transcript, self.link.cwd, None)
        self.work = Work()
        self.panels = Panels(self)
        self.prepared: list[str] = []
        self.write = None
        self.bell = False
        self.executable = ""
        self.quota_reader: Thread | None = None
        self.quota_reply: Queue[str] = Queue(1)
        self.queue: list[str] = []
        self.paused = self.steering = False
        self.question: Question | None = None
        self.question_id: int | str = ''
        self.lost = False
        self.file_start = 0
        self.fast_list = False
        chat.on_question = self._question
        chat.on_question_end = self._end_question
        chat.fast_resume = self.link.fast_resume
        chat.fork_from, chat.fork_point = self.link.fork_from, self.link.fork_point
        chat.extra_dirs = self.link.extra_dirs
        self.link.fast_resume = False
        self.link.fork_from = self.link.fork_point = ''
        if self.link.recovery and chat.resume and self.link.agy == chat.resume:
            self.composer, self.queue = self.link.recovery
            self.link.recovery = None
            self.paused = True
        if self.composer.vim != self.link.vim:
            self.composer.set_vim(self.link.vim)
        self.plan_folded = self.mouse_chat = self.redraw = False
        self.suggestions = Suggestions()
        self.checker = proofread.Worker()
        self.proof: proofread.Review | None = None
        self.proof_visible = False
        self.proof_job: proofread.Job | None = None
        self.last_escape = float('-inf')
        self.heard_at = time.monotonic()
        self.last_second = -1
        self.stalled = self.editing_lost = False
        self.notifications = 0
        self.outcome = ''
        self.workflow_board = None
        if self.link.pending_pair:
            # Session already owns the resume ID. Only _link on first use may establish the pair.
            self.link.agy = None
            self.link.pending_pair = ''
        chat.on_settled = self._settled
        chat.on_list = self._sessions
        self.next_page = ""
        self.menu: Menu | None = None
        self.mode: ModeReview | None = None
        saved = self.runtime.preferences()
        self.hud = saved.get('hud', 'full')
        self.timestamps = saved.get('timestamps', 'on' if self.link.timestamps else 'off') == 'on'
        self.wallpaper = saved.get('wallpaper', 'on' if self.link.wallpaper else 'off') == 'on'
        self.started_at: float | None = None
        if saved.get('theme'):
            self._display('theme', saved['theme'])
        self.done = False
        self.staged = False
        self.ask = None
        self.ask_size = None
        self.review_rows: list[str] = []
        self.opened_at = 0.0
        self.typed = False
        self.allow = self.allow_visible = False
        self.page = 1
        self.offset = self.last = 0
        self.reviewable = False

    def _question(self, request_id: int | str, params: dict) -> bool:
        if self.question:
            return self.question_id == request_id
        try:
            self.question = Question.read(params)
        except (ValueError, RecursionError):
            return False
        self.question_id = request_id
        return True

    def _end_question(self) -> bool:
        unanswered = self.question is not None
        self.question = None
        self.question_id = ''
        return unanswered

    def disconnected(self) -> None:
        """The peer may already have executed a prompt. Retain only local, unsubmitted input."""
        self.lost = self.paused = True
        self.link.context = ''  # The incoming Hermes quote is not a reply from this visit.
        self._end_question()
        self.chat.permission = self.mode = None
        self.browser.close()
        self.close_sync()
        self.sync = None
        self.link.sync = False
        self.proof = self.proof_job = None
        self._recovery()

    def _recovery(self) -> None:
        self.editing_lost = False
        self.menu = Menu('Disconnected · delivery unknown · nothing retried', 'recovery', [
            ('Leave this visit', ''), ('Reconnect · fresh consent, queue paused', 'reopen'),
            ('Inspect unsubmitted drafts', 'inspect'), ('Edit draft offline', 'edit'),
            ('Discard unsubmitted drafts…', 'discard')])

    def _offline(self, key: Key | Paste) -> None:
        back = key in (Key(ESCAPE), Key(CHAR, 'c', ctrl=True), Key(CHAR, 'd', ctrl=True))
        if self.browser.active:
            self.browser.key(key)
            if not self.browser.active:
                self._recovery()
        elif self.editing_lost:
            if back:
                self._recovery()
            elif isinstance(key, Paste) or key.name != ENTER:
                self.composer.handle(key)
        elif (menu := self.menu):
            if back:
                if menu.key == 'discard':
                    self._recovery()
                else:
                    self.done = True
            elif not menu.too_small and key == Key(ENTER) and (matches := menu.matches()):
                value = matches[menu.index][1]
                if menu.key == 'discard':
                    if value == 'yes':
                        self.composer = Composer()
                        self.queue.clear()
                    self._recovery()
                elif value == 'reopen':
                    self.link.reopen_current(self.chat.session_id, fast=True)
                    self.link.recovery = self.composer, list(self.queue)
                    self.done = True
                elif value == 'inspect':
                    self.menu = None
                    self.browser.report('Unsent · offline', ['Draft', self.composer.expanded() or 'Empty',
                                                           f'{len(self.composer.images)} attachments', 'Held queue', *self.queue])
                elif value == 'edit':
                    self.menu = None
                    self.editing_lost = True
                elif value == 'discard':
                    self.menu = Menu('Discard the local draft and queue?', 'discard', [('Keep', ''), ('Discard', 'yes')])
                else:
                    self.done = True
            elif not menu.too_small:
                menu.navigate(key)

    def tick(self, now: float) -> bool:
        """Silence is not a failed request. Don't poll, consume, or export gateway events."""
        if self.lost or int(now) == self.last_second:
            return False
        self.last_second = int(now)
        old = self.notifications
        count = self.link.pending_count
        self.notifications = count() if count and self.link.hermes and not self.link.detached else 0
        self.stalled = self.chat.pending == PROMPT and now - self.heard_at >= 120
        return self.started_at is not None or old != self.notifications

    def _proof_owner(self) -> tuple:
        return self.link.draft_key, self.chat.session_id

    def _proofread(self) -> None:
        job = proofread.prepare(self.composer, self._proof_owner(), os.environ)
        if isinstance(job, str):
            self.chat.feedback(job)
        elif self.checker.start(job):
            self.proof_job = job
            self.chat.feedback('Checking this draft locally…')

    def poll_proofread(self) -> bool:
        if not self.proof_job or not (outcome := self.checker.take()):
            return False
        job, self.proof_job = self.proof_job, None
        if (outcome.job is not job or self.modal or self.lost
                or not job.snapshot.matches(self.composer, self._proof_owner())):
            return False
        if corrections := proofread.corrections(outcome.issues):
            self.proof_visible = False
            self.proof = proofread.Review(job.snapshot, corrections, armed_until=time.monotonic() + .4)
        else:
            self.chat.feedback(outcome.error or 'No suggested corrections.')
        return True

    def _correct(self, key: Key | Paste, review: proofread.Review) -> None:
        if not review.snapshot.matches(self.composer, self._proof_owner()):
            self.proof = None
        elif not self.proof_visible and key == Key(ENTER):
            return
        elif choice := review.handle_key(key):
            self.proof = None
            self.proof_visible = False
            if choice[0] == 'accept':
                issue = review.issue
                self.composer.replace(issue.start, issue.end, choice[1])
                self.staged = True
                if review.accepted(len(choice[1]) - len(issue.original),
                                   proofread.Snapshot.capture(self.composer, self._proof_owner())):
                    self.proof = review

    def mouse(self, event: Mouse, frame: Frame, top: int | None) -> None:
        """Navigate only. A pointer event is never a decision, even on a highlighted choice."""
        if (not event.pressed or event.motion or event.shift or event.ctrl or event.alt
                or self.chat.permission or self.question or self.mode or self.proof):
            return
        if event.button in (WHEEL_UP, WHEEL_DOWN):
            key = Key(UP if event.button == WHEEL_UP else DOWN)
            if self.menu and not self.menu.too_small:
                self.menu.navigate(key)
            elif self.browser.active:
                self.browser.key(key)
            elif self.mouse_chat and not self.lost and event.button == WHEEL_UP:
                self.browser.open('/history')
        elif event.button == BUTTON_LEFT and top is not None and (menu := self.menu) and not menu.too_small:
            row = event.y - 1 - top - frame.budget.slot_top
            start = 1 if menu.key == 'draft' else 2
            index = menu.first + row - start
            if start <= row < frame.budget.slot and index < len(menu.matches()):
                menu.index = index

    def _reopen(self, name: str, arg: str) -> None:
        link, chat = self.link, self.chat
        if self.staged or self.queue or chat.pending or not chat.session_id:
            chat.feedback('Finish the draft or queue before changing chats.', NOTICE_WARN)
            return
        if name in ('/sessions', '/resume') and not arg:
            self.fast_list = name == '/resume'
            chat.list_sessions(fast=self.fast_list)
            return
        if name == '/roots':
            from .antigravity_media import validate_root

            if not arg:
                self.browser.report('Workspace folders', [str(link.cwd), *link.extra_dirs,
                                                           '/roots add PATH · /roots clear · requires another offer'])
                return
            if not chat.supports_dirs:
                chat.feedback('No additional directories advertised.')
                return
            if arg == 'clear':
                link.extra_dirs = ()
            elif arg.startswith('add ') and len(link.extra_dirs) < 15:
                try:
                    folder = validate_root(link.cwd, arg[4:].strip())
                except ValueError as error:
                    chat.feedback(str(error), NOTICE_WARN)
                    return
                if folder in self._roots():
                    chat.feedback('Already in the workspace.')
                    return
                link.extra_dirs += (str(folder),)
            else:
                chat.feedback('Use /roots add PATH or /roots clear. Up to 15 extra folders.')
                return
        elif name in ('/fork', '/branch'):
            if not chat.supports_fork:
                chat.feedback('No native branching advertised. Nothing sent.')
                return
            if arg == 'at':
                if chat.supports_fork_point and chat.fork_points:
                    self.menu = Menu('Branch at a message', 'fork', list(chat.fork_points))
                else:
                    chat.feedback('No supported message points. Use /fork for the current tip.')
                return
            if arg:
                chat.feedback('Use /fork or /fork at.')
                return
            link.fork_from = chat.session_id
        elif arg:
            chat.feedback('Use /resume to pick a chat, /new or /reconnect.')
            return
        if name not in ('/roots', '/reconnect'):
            link.extra_dirs = ()
        if name in ('/roots', '/reconnect'):
            link.reopen_current(chat.session_id, fast=name == '/reconnect')
        else:
            link.open_new = True
        self.done = True

    def arrived(self) -> None:
        self.prepared = self.runtime.prepare(self.sync)
        if self.prepared:
            self.chat.feedback(self.prepared[0] + ' · /sync handoff to review')

    def close_sync(self) -> None:
        self.prepared.clear()
        if self.sync:
            self.sync.close()
            self.chat.on_complete = None

    def _setting(self, name: str, arg: str = "") -> None:
        chat = self.chat
        key = "model" if name == "/model" else "thought_level"
        options = chat.choices.get(key, {})
        if not options:
            chat.transcript.add_notice("This session offers no such setting.", NOTICE_WARN)
        elif arg:
            value = nearest_effort(arg, options) if key == "thought_level" and arg not in options else arg
            if not value or not chat.configure(key, value):
                chat.transcript.add_notice(f"Unknown value. Use {name} to choose from agy's list.", NOTICE_WARN)
            elif value != arg:
                chat.transcript.add_notice(f"Closest available effort: {clean_text(value)}. Waiting for agy.")
        else:
            selected = chat.selected.get(key)
            self.menu = Menu("Model" if key == "model" else "Thinking level", key,
                             [(label, value) for value, label in options.items()],
                             list(options).index(selected) if selected in options else 0, current=selected)

    def _display(self, key: str, value: str) -> None:
        options = theme_names() if key == "theme" else ("compact", "full")
        current = self.theme.name if key == "theme" else self.hud
        if not value:
            self.menu = Menu(f"{key.title()} · this visit only", key, [(o, o) for o in options],
                             options.index(current) if current in options else 0, current=current)
        elif value not in options:
            self.chat.transcript.add_notice(f"Use /{key} to pick a supported value.")
        elif key == "theme":
            theme = theme_named(value)
            self.theme = without_colour(theme) if os.environ.get("NO_COLOR") else theme
        else:
            self.hud = value

    def _permissions(self, arg: str) -> None:
        chat = self.chat
        options = chat.choices.get("mode", {})
        current = chat.selected.get("mode", "")
        if not options or current not in options:
            chat.transcript.add_notice("No native mode picker available. agy controls its permission settings.")
        elif not arg:
            self.menu = Menu("agy permissions · session mode", "mode", [(v, k) for k, v in options.items()],
                             list(options).index(current), current=current)
        elif arg not in options:
            chat.transcript.add_notice("Unsupported mode. Use /permissions to see agy's choices.", NOTICE_WARN)
        elif arg != current:
            self.mode = ModeReview(current, arg, options[arg])

    def _transfer(self, action: ComposerAction, command: str, *, board=None) -> None:
        self.workflow_board = board
        notice = self.chat.transcript.add_notice
        if self.staged or self.queue or self.chat.pending:
            notice("Finish the draft or queue before switching to Hermes.", NOTICE_WARN)
            return
        self.composer.restore(action.shown or action.text, action.chips, action.images)
        self.staged = True
        if command == "/agents" and not action.chips:
            self.composer.replace(0, len(self.composer.text), "/agents ")
            notice("Use /agents TASK to stage a task in Hermes, or /agents status for the shared checkpoint.")
            return
        if action.chips or not workflow(command):
            notice("Use a short, visible command. Start new persistent work directly in Hermes.", NOTICE_WARN)
            return
        if self.link.hermes_draft:
            notice("Hermes already has a draft. Finish it first; the command stays here.", NOTICE_WARN)
            return
        self.menu = Menu("Switch to Hermes? Nothing runs on return", "workflow",
                         [("Keep editing here", ""), ("Stage in Hermes: " + command, command)])

    def _work(self, name: str, arg: str, action: ComposerAction) -> None:
        from .agent_sync import ERRORS

        if name == "/kanban" and arg and (action.chips or self.staged):
            self.chat.transcript.add_notice("Type a visible board command in an empty editor.")
            return
        if name == "/kanban" and arg and not (self.sync and self.link.agy):
            self.chat.transcript.add_notice("Choose Sync and establish the pair before editing shared tasks.")
            return
        try:
            lines = self.work.report(name, arg, self.chat.plan, self.sync)
        except ERRORS:
            self.chat.feedback("Shared work unavailable or changed. Use /kanban to refresh before editing.", NOTICE_WARN)
            return
        self.browser.report(name, lines)
        if name == '/kanban' and self.sync and self.work.tasks and not self.chat.pending:
            self.browser.drill = 'tasks'

    def _defaults(self, arg: str) -> None:
        chat = self.chat

        def apply(key: str, value: str) -> None:
            if value not in chat.choices.get(key, {}):
                chat.feedback('Saved option unavailable in this session. Nothing changed.', NOTICE_WARN)
            elif chat.selected.get(key) == value:
                chat.feedback('Already selected.')
            else:
                self._setting('/model' if key == 'model' else '/effort', value)

        settings = {k: chat.selected.get(k, '') for k in ('model', 'thought_level')}
        settings.update(theme=self.theme.name, hud=self.hud, timestamps='on' if self.timestamps else 'off',
                        wallpaper='on' if self.wallpaper else 'off')
        if lines := self.runtime.defaults(arg, settings, apply):
            chat.feedback('\n'.join(lines))

    def _shared(self, name: str, arg: str, action: ComposerAction) -> None:
        if arg and (action.chips or self.staged):
            self.chat.feedback('Use a visible command in an empty editor.', NOTICE_WARN)
            return
        if name == '/sync' and arg == 'off':
            self.close_sync()
            self.sync = None
            self.link.sync = self.link.hooks = False
            self.chat.feedback('Sync off. Stored checkpoints remain private to this pair.')
            return
        if name == '/defaults':
            self._defaults(arg)
            return
        lines = self.runtime.report(self.sync, name, arg)
        if name == '/sync' and arg == 'pause':
            self.prepared.clear()
        if name == '/todos' and self.chat.plan:
            lines = ['Antigravity plan', *self.chat.plan, *lines]
        self.browser.report(name, lines)

    def _live(self, name: str, arg: str) -> None:
        page = name[1:]
        query = arg.removeprefix('live').strip() if arg.split()[:1] == ['live'] else arg
        if not self.sync or not self.link.agy:
            self.chat.feedback('Choose Sync at entry and establish a pair to inspect live Hermes work.')
            return
        # Only the explicit foreground command may open the grant; a background refresh cannot.
        self.runtime.report(self.sync, '/sync', 'status')
        reader = self.runtime.reader(self.sync, page, query)
        if page == 'agents' and (calls := self.chat.activity_rows()):
            # The reader thread must not traverse the foreground event dictionary.
            self.browser.live(name + ' · read-only', lambda: ['Antigravity · at open', *calls, 'Hermes · saved activity', *reader()])
        else:
            self.browser.live(name + ' · read-only', reader)
        if page in ('dag', 'kanban', 'artifacts') or (page == 'persistent' and not self.chat.pending):
            self.browser.drill = page

    def ambient(self, cols: int, rows: int):
        from .wallpaper import scene

        if (not self.wallpaper or os.environ.get('NO_COLOR') or os.environ.get('OMH_TUI_WALLPAPER') == '0'
                or (not self.link.wallpaper and os.environ.get('COLORTERM') not in ('truecolor', '24bit'))):
            return None
        seconds = time.monotonic() if self.link.motion else 0.0
        return scene(self.link.look or self.theme.name, cols, rows, seconds, self.link.light)

    def ring(self) -> None:
        if self.bell and self.write:
            self.write("\a")

    def _usage(self, arg: str) -> None:
        from .antigravity_usage import quota

        chat, account, exe = self.chat, self.link.account, self.executable
        if arg in ('', 'local'):
            hint = ("/usage quota · run `agy usage` for main" if account == MAIN else
                    f"Account: {account}. No separate named-account quota query.")
            context = chat.usage or "No context usage reported yet."
            self._local('Usage', f"{chat.stats.report()}\n{context}\n{hint}")
            if not arg:
                chat.native_usage()
        elif arg != "quota":
            chat.transcript.add_notice("Use /usage, /usage local or /usage quota.")
        elif account != MAIN or not exe:
            chat.transcript.add_notice(quota(account, exe))  # returns locally without a subprocess
        elif self.quota_reader:
            chat.transcript.add_notice("Quota request already running.")
        else:
            # No CLI call at entry or on repaint. A late answer belongs to this visit alone.
            reply = self.quota_reply
            self.quota_reader = Thread(target=lambda: reply.put(quota(account, exe)), name="agy-quota")
            self.quota_reader.start()
            chat.transcript.add_notice("Checking quota for main…")

    def poll_usage(self, timeout: float = 0) -> bool:
        if not self.quota_reader:
            return False
        try:
            report = self.quota_reply.get(timeout=timeout)
        except Empty:
            return False
        self.quota_reader.join()
        self.quota_reader = None
        self.chat.feedback(report)
        return True

    def _local(self, title: str, text: str) -> None:
        # A notice would split the running assistant block. Keep a busy reader separate.
        if self.chat.pending:
            self.browser.report(title, text.splitlines())
        else:
            self.chat.transcript.add_notice(text)

    def _command(self, action: ComposerAction) -> None:
        chat = self.chat
        transcript = chat.transcript
        text = action.text
        # Submitting a recalled entry brings back the draft behind it. Don't replace it or leave it behind.
        self.staged = bool(self.composer.text)
        name, arg = split(text)
        if not name:
            return
        if name == '/plan':
            if arg:
                chat.feedback('Use /plan to review the native plan mode.')
            else:
                self._permissions('plan')
        elif name == '/btw':
            if action.chips or arg.startswith(('/', '!')) or len(arg) > 4000:
                chat.feedback('Use /btw with a short, visible question. Nothing sent.')
            else:
                self._reopen('/fork', '')
                if self.done:
                    self.link.side_draft = arg
        elif name == '/recover':
            if chat.pending == PROMPT and not arg:
                self.menu = Menu('Delivery unknown · no automatic retry', 'stall', [
                    ('Keep waiting', ''), ('Request stop and hold queue', 'stop'),
                    ('Leave connection · inspect unsent drafts', 'leave')])
            else:
                chat.feedback('No prompt to recover. /reconnect opens a new connection.')
        elif name == '/mouse':
            if arg in ('on', 'off'):
                self.mouse_chat = arg == 'on'
            chat.feedback('Wheel in chat: ' + ('on' if self.mouse_chat else 'off') + ' · /mouse on or off')
        elif name in ('/capabilities', '/activity'):
            rows = chat.capability_rows() if name == '/capabilities' else chat.activity_rows()
            self.browser.report(name, rows or ['No activity reported yet.'])
        elif name in ('/pairs', '/timeline', '/transfer', '/request') or (
                name == '/conventions' and arg.split()[:1] == ['draft']):
            self.panels.open(name, arg, action)
        elif name in ('/new', '/branch', '/fork', '/resume', '/sessions', '/reconnect', '/roots'):
            self._reopen(name, arg)
        elif name == '/file':
            if self.staged:
                chat.feedback('Use @name and Tab to attach to the waiting draft.')
            elif arg:
                self._file(arg)
            else:
                self._files('', 0)
        elif name in ("/image", "/paste"):
            if self.staged or (name == "/paste" and arg):
                transcript.add_notice("Use /image PATH or /paste in an empty editor. Ctrl+V adds to a draft.")
            else:
                self._attach(arg if name == "/image" else None)
        elif name in ("/queue", "/steer"):
            self._queue(name, arg)
        elif self.queue and name in ("/exit", "/quit", "/hermes"):
            transcript.add_notice("Use /queue resume or /queue clear before leaving.", NOTICE_WARN)
        elif self.staged and name in ("/exit", "/quit", "/hermes", "/omh"):
            transcript.add_notice("Finish or clear the waiting draft first. Nothing sent.", NOTICE_WARN)
        elif name in ("/exit", "/quit"):
            self._leave()
        elif name == "/hermes":
            if arg == "context" and self.link.context:
                self.composer.replace(0, 0, self.link.context)
                self.staged = True
                transcript.add_notice("Draft only. Review, edit and add your request before sending.")
            elif arg == "context":
                transcript.add_notice("No Hermes messages to quote here.")
            elif arg or not chat.session_id or chat.pending:
                transcript.add_notice("/hermes switches back; /hermes context quotes its recent messages. Nothing sent.")
            else:
                self.link.returning = True
                self._leave()
        elif name in ("/model", "/effort"):
            self._setting(name, arg)
        elif name in ("/theme", "/hud"):
            self._display(name[1:], arg)
        elif name in ('/timestamps', '/wallpaper'):
            if arg not in ('', 'on', 'off'):
                chat.feedback(f'Use {name} on or off.')
            else:
                value = arg == 'on' if arg else not getattr(self, name[1:])
                setattr(self, name[1:], value)
                chat.feedback(f"{name[1:].title()} {'on' if value else 'off'} for this visit.")
        elif name == "/details":
            expanded = transcript.toggle_details()
            transcript.add_notice("Live tool details " + ("expanded" if expanded else "collapsed"))
        elif name == "/hooks":
            if arg in ("bell", "off"):
                self.bell = arg == "bell"
            transcript.add_notice(f"Visit alerts: {'bell' if self.bell else 'off'} · /hooks bell or /hooks off\n"
                                  "Rings for a permission request or turn end. This command installs no hooks.")
            if not arg or arg == 'status':
                self._shared(name, arg, action)
        elif name[1:] in LIVE_PAGES and name.startswith('/') and (
                name in ('/places', '/inbox', '/signals', '/artifacts', '/bots', '/watches')
                or arg.split()[:1] == ['live'] or (not arg and (self.sync or chat.pending)
                                                   and name in ('/agents', '/dag', '/persistent'))):
            self._live(name, arg)
        elif name in ('/memory', '/workspace', '/sync', '/defaults', '/skills', '/goal', '/subgoal', '/conventions') or (
                name == '/todos' and (self.sync or arg)):
            self._shared(name, arg, action)
        elif name == "/kanban" and arg in ("hermes", "needs", "resume"):
            self._transfer(action, "/kanban" if arg == "hermes" else text.strip())
        elif name in ("/todos", "/kanban") or (name in ("/dag", "/agents") and arg == "status"):
            self._work(name, arg, action)
        elif name in ("/agents", "/persistent") or (name == "/dag" and not arg):
            self._transfer(action, text.strip())
        elif name == "/dag" and arg.startswith("run "):
            self._transfer(action, "/dag " + arg[4:].strip())
        elif name in ("/omh", "/dag") and arg:
            if name == "/omh":  # Only an explicit choice replaces the original task.
                self.composer.restore(action.shown or text, action.chips, action.images)
                self.staged = True
            self._preview(name, arg)
        elif name in ("/help", "/omh", "/"):
            listing = "\n".join(label for label, _ in _commands(chat))
            if missing := _unavailable(chat):
                listing += '\nUnavailable here: ' + ', '.join(missing)
            self._local('Help', f"Tab   Find a command and put it in the editor\n{listing}\n"
                                  "Esc   Stop a turn or close a menu      Ctrl+D   Leave")
        elif name == "/status":
            effort = clean_text(chat.selected.get("thought_level", "")) or "not reported"
            tools = "offered" if chat.servers else "off"
            self._local('Status', f"Antigravity · {chat.model or 'model not reported'} · effort {effort}\n"
                                  f"{chat.usage or 'Context use not reported'} · OMH tools {tools} · "
                                  f"sync {self.sync.status() if self.sync else 'off'} · mode {chat.selected.get('mode', 'not reported')}\n"
                                  f"Theme {self.theme.name} · HUD {self.hud} · /permissions for tool requests")
        elif name == "/keys":
            self._local('Keys', '\n'.join(SHORTCUTS))
        elif name == "/permissions":
            transcript.add_notice("agy controls permissions. For each request, review with PgUp/PgDn or Home/End. "
                                  "At the end press → for Allow once, then Enter. Esc denies. "
                                  "Chat text never grants access. If agy denies without asking, check its native policy.")
            self._permissions(arg)
        elif name == "/rewind" and self.staged:
            transcript.add_notice("Finish the waiting draft before recalling an earlier message.")
        elif self.browser.open(name, arg, completed=chat.copy_reply):
            return
        elif name == "/session":
            link, paired = self.link, self.link.agy == chat.session_id
            linked = f"  ·  Linked to Hermes {link.hermes}" if link.hermes and paired else ""
            back = f"Reopen: {link.way_back}" if paired or link.unlinked else "Nothing to reopen yet."
            transcript.add_notice(f"Antigravity {chat.session_id}{linked}\n{back}")
        elif name == "/usage":
            self._usage(arg)
        elif name.startswith("/") and name[1:] not in chat.commands:
            if not self.staged:
                self.composer.restore(action.shown or text, action.chips, action.images)
                self.staged = True
            transcript.add_notice("Unrecognized command. /help lists this session's commands. Nothing sent.", NOTICE_WARN)
        else:
            self._send(text, tuple(item.block() for _, item in action.images if isinstance(item, Image)),
                       tuple(item.block() for _, item in action.images if not isinstance(item, Image)), draft=action)

    def _sessions(self, rows: list[tuple[str, str]], cursor: str) -> None:
        if cursor:
            rows.append(("Next page →", ""))
        self.next_page = cursor
        if rows and not self.composer.text:
            self.menu = Menu("Sessions · reopen with fresh consent", "sessions", rows, current=self.chat.session_id)
        else:
            self.chat.transcript.add_notice("Finish the draft first." if self.composer.text else "No chats in this folder.")

    def _attach(self, path: str | None) -> None:
        try:
            attach(self.composer, self.link.cwd, path, self.chat.supports_images)
        except ValueError as error:
            self.chat.feedback(str(error), NOTICE_WARN)
        else:
            self.staged = True

    def _roots(self) -> tuple[Path, ...]:
        return (self.link.cwd, *map(Path, self.link.extra_dirs))

    def _files(self, query: str, start: int) -> None:
        from .antigravity_media import candidates

        try:
            rows = candidates(self._roots(), query)
        except (ValueError, OSError):
            rows = []
        if not rows:
            self.chat.feedback('No matching workspace files. Use /roots to check the folders.')
            return
        self.file_start = start
        self.menu = Menu('Workspace files · Enter attaches a snapshot', 'file', rows)

    def _file(self, path: str, start: int | None = None) -> None:
        from .antigravity_media import read_attachment

        editor, chat = self.composer, self.chat
        try:
            item = read_attachment(self._roots(), path, audio=chat.supports_audio, embedded=chat.supports_embedded)
            check_attachments([*(editor.images[c][1] for c in editor.text if c in editor.images), item])
        except ValueError as error:
            chat.feedback(str(error), NOTICE_WARN)
            return
        label = f'[File {len(editor.images) + 1}: {item.label}]'
        editor.replace(editor.caret if start is None else start, editor.caret, label, [(label, item)])
        self.staged = True

    def _send(self, text: str, images: tuple[dict[str, str], ...] = (), resources: tuple[dict, ...] = (),
              *, draft: ComposerAction | None = None) -> None:
        self._link()
        outgoing = text
        if self.sync:
            from .agent_sync import ERRORS, NOTICE

            try:
                outgoing = self.sync.prompt(text)
            except ERRORS:
                self.close_sync()
                self.sync = None
                self.link.sync = False
                self.chat.transcript.add_notice(NOTICE, NOTICE_WARN)
        try:
            self.chat.submit(text, outgoing=outgoing, images=images, resources=resources)
        except NotQueued as error:
            # This is an explicit local refusal, never an ambiguous write or a peer error.
            if self.sync:
                self.sync.discard()
            self.paused, self.steering = True, False
            if draft is None:
                self.queue.insert(0, text)
            elif not self.has_draft:
                self.composer.restore(draft.shown or text, draft.chips, draft.images)
                self.staged = True
            self.chat.feedback(str(error), NOTICE_WARN)
            return
        self.started_at = self.heard_at = time.monotonic()
        self.stalled = False
        self.outcome = ''

    def _queue(self, name: str, arg: str) -> None:
        chat = self.chat
        notice = chat.feedback
        if name == "/queue" and not arg:
            entries = [f"{i}. {clean_text(' '.join(row[:140].split()))}" for i, row in enumerate(self.queue, 1)]
            notice("\n".join(["Queue · /queue TEXT · clear / pause / resume · edit N / cancel N / move FROM TO", *entries]))
        elif name == "/queue" and arg == "clear":
            self.queue.clear()
            self.paused = self.steering = False
            notice("Queue cleared. No further messages scheduled.")
        elif chat.stopping:
            notice("Waiting for the stop. Nothing queued.", NOTICE_WARN)
        elif name == '/queue' and arg == 'pause':
            self.paused = True
            notice('Queue paused · /queue resume')
        elif name == '/queue' and arg.split(maxsplit=1)[0] in ('move', 'edit', 'cancel'):
            op, *indices = arg.split()
            if len(indices) != (2 if op == 'move' else 1) or not all(
                    re.fullmatch('[1-9][0-9]?', n) and int(n) <= len(self.queue) for n in indices):
                notice('Use existing queue numbers: edit N / cancel N / move FROM TO.', NOTICE_WARN)
                return
            if op == 'edit' and self.staged:
                notice('Finish the waiting draft first.', NOTICE_WARN)
                return
            row = self.queue.pop(int(indices[0]) - 1)
            if op == 'move':
                self.queue.insert(int(indices[1]) - 1, row)
            elif op == 'edit':
                self.composer.replace(0, 0, '/queue ' + row)
                self.staged = self.paused = True
            notice('Queue paused · /queue resume' if self.paused else f'Queue updated · {len(self.queue)} waiting')
        elif name == "/queue" and arg == "resume":
            self.paused = False
            if not self.queue:
                notice("Queue empty.")
            elif not chat.pending:
                self._send(self.queue.pop(0))
        elif not arg or arg.startswith(("/", "!")):
            notice(f"Use {name} with plain text, not commands. Nothing sent.", NOTICE_WARN)
        elif name == '/steer' and chat.pending == PROMPT and chat.supports_steer:
            if not chat.steer(arg):
                notice('Cannot steer this turn. Nothing retried. Use ↑ to edit.', NOTICE_WARN)
        elif len(self.queue) >= 16 or len(arg) > 64000:
            notice("Queue limit: 16 messages of 64,000 characters each. Use ↑ to edit.", NOTICE_WARN)
        elif name == "/steer" and chat.pending == PROMPT:
            # Legacy peers: wait for this specific cancellation before the next turn.
            self.queue.insert(0, arg)
            self.steering = True
            notice("Stopping · guidance will start a new turn. /queue clear withdraws it.")
            chat.cancel()
        elif not chat.pending and not self.paused:
            self._send(arg)
        else:
            self.queue.append(arg)
            notice("Queue paused · /queue resume" if self.paused else f"Queued · {len(self.queue)} waiting")

    def _settled(self, reason: str, stopped: bool) -> None:
        if self.menu and self.menu.key == 'stall':
            self.menu = None
        self.stalled = False
        self.outcome = (' · cancelled' if reason == 'cancelled' else
                        ' · failed, not retried' if reason == 'error' else
                        ' · interrupted, not retried' if stopped or reason != 'end_turn' else '')
        if self.timestamps and self.started_at is not None and reason == 'end_turn' and not stopped:
            self.chat.transcript.add_turn_summary(time.monotonic() - self.started_at, None, ended_at=time.time())
        self.started_at = None
        if self.sync:
            self.sync.discard()  # before a queued turn acquires its own request
        self.ring()
        steering, self.steering = self.steering, False
        if not self.queue or self.done:
            return
        if steering and reason in ("end_turn", "cancelled"):
            self._send(self.queue.pop(0))
        elif reason != "end_turn" or stopped:
            self.paused = True
            self.chat.transcript.add_notice("Queue paused · /queue to inspect, /queue resume or /queue clear.", NOTICE_WARN)
        elif not self.paused:
            self._send(self.queue.pop(0))

    def _leave(self) -> None:
        """However the person leaves, Hermes can offer what was said here for review."""
        if self.link.returning:
            from .agent_continuity import record

            record(self.link, 'hermes')
        self.link.context = from_transcript(self.chat.transcript, "Antigravity")
        self.done = True

    def _link(self) -> None:
        """Link a new chat from its first message: agy may not keep one that nothing was said in."""
        link, sid = self.link, self.chat.session_id
        if self.used or link.agy == sid:
            return
        self.used = True
        if not link.hermes:
            link.agy = sid  # Hermes gives its side an ID once /hermes opens it
        elif problem := link.pair(link.hermes, sid):
            self.chat.transcript.add_notice(problem, NOTICE_WARN)

    def _preview(self, name: str, task: str) -> None:
        # Run the same two deterministic planners as the bridge without recording a host tool call.
        transcript = self.chat.transcript
        try:
            if name == "/omh":
                matches = _call_tool(self.paths, "omh_recommend", {"message": task})["payload"]["recommendations"]
                rows = [(f"{row['skill']} · {row['description'].removeprefix('[omh] ')}",
                         row["suggested_prompt"]) for row in matches]
                if rows:
                    self.menu = Menu("OMH workflows · stage a draft", "draft", rows)
                else:
                    transcript.add_notice("No matching workflows. Nothing sent.")
            else:
                plan = _call_tool(self.paths, "omh_dag_plan", {"goal": task})["payload"]
                lines = ["OMH · local plan · not executed or sent"]
                for lane in plan["lanes"]:
                    needs = ", ".join(lane["depends_on"])
                    lines.append(f"{lane['id']} · {lane['title']}" + (f" ← {needs}" if needs else ""))
                transcript.add_notice("\n".join(lines))
        except (ValueError, OSError):
            transcript.add_notice("OMH could not prepare the preview. Nothing sent.", NOTICE_WARN)

    @property
    def has_draft(self) -> bool:
        # Even a blank recalled line can have a draft and attachments behind it.
        return bool(self.composer.text or self.composer.images or self.composer.history_index is not None)

    @property
    def modal(self):
        return self.chat.permission or self.question or self.mode or self.proof or self.menu or self.browser.active

    @property
    def selection(self):
        if self.chat.permission:
            return self.allow
        if self.question:
            return self.question.generation
        if self.proof:
            return self.proof.position, self.proof.row
        if self.menu and self.menu.key in ('recovery', 'fork', 'file', 'proof', 'pairs', 'transfer', 'inspect', 'workflow',
                                           'tasks', 'actions', 'stall', 'discard', 'requests'):
            return self.menu.index, self.menu.query
        return self.mode.selected if self.mode else None

    def key(self, key: Key | Paste) -> None:
        chat = self.chat
        submit = isinstance(key, Key) and key.name == ENTER and not (key.alt or key.shift)
        self.staged = False
        if self.lost:
            self._offline(key)
        elif self.question and not chat.permission:
            result = self.question.key(key)
            if result is not None:
                chat.send({'jsonrpc': '2.0', 'id': self.question_id, 'result': result})
                self._end_question()
                if key == Key(CHAR, 'c', ctrl=True):
                    chat.cancel()
        elif self.mode and not chat.permission:
            if self.mode.key(key, chat):
                self.mode = None
        elif self.proof and not chat.permission:
            self._correct(key, self.proof)
        elif self.browser.active and not chat.permission:
            if key == Key(RIGHT) and (target := self.browser.drill_target()):
                self.panels.drill(target)
            elif (draft := self.browser.key(key)) is not None and not self.composer.text:
                self.composer.handle(Paste(draft))
                self.staged = True
                chat.transcript.add_notice("Draft only · the original history and files are unchanged.")
        elif not self.menu and key == Key(CHAR, "d", ctrl=True) and (chat.pending or not self.composer.text):
            chat.cancel()
            self._leave()
        elif key == Key(CHAR, "c", ctrl=True) and chat.pending:
            if chat.stopping or chat.pending != PROMPT:
                self._leave()
            else:
                chat.cancel()
        elif chat.permission:
            # A typed reply followed by Enter is neither approval nor rejection.
            if isinstance(key, Paste) or key.name == CHAR:
                self.allow = self.allow_visible = False
                self.typed = True
                return
            # Ignore type-ahead meant for the editor, including a split escape sequence.
            if isinstance(key, Key) and key.arrived_at is not None and key.arrived_at - self.opened_at < 0.4:
                self.opened_at = max(self.opened_at, key.arrived_at)
                return
            if key == Key(ESCAPE):
                chat.answer(False)
            elif key in (Key(UP), Key(DOWN), Key(PAGE_UP), Key(PAGE_DOWN), Key(HOME), Key(END)) or (
                    key == Key(RIGHT) and self.offset < self.last):
                step = {UP: -1, DOWN: 1, PAGE_UP: -self.page, HOME: -self.last, END: self.last}.get(key.name, self.page)
                self.offset = min(self.last, max(0, self.offset + step))
                self.typed = True  # a trailing Enter after navigation is not a decision
                self.allow = self.reviewable = self.allow_visible = False
            elif key in (Key(LEFT), Key(RIGHT)):
                self.typed = False
                self.allow = key.name == RIGHT and self.reviewable and self.ask is chat.permission
            elif key == Key(ENTER) and self.ask is chat.permission and not self.typed:
                if not self.allow or self.allow_visible:
                    chat.answer(self.allow)
        elif self.menu:
            menu = self.menu
            if key in (Key(ESCAPE), Key(CHAR, "c", ctrl=True), Key(CHAR, "d", ctrl=True)):
                self.menu = None
            elif menu.too_small:
                return
            elif key == Key(ENTER) and (matches := menu.matches()):
                self.menu = None
                label, value = matches[menu.index]
                if menu.key in ("draft", "command"):
                    self.composer.replace(0, len(self.composer.text), value)
                elif menu.key == 'file':
                    self._file(value, self.file_start)
                elif menu.key == 'fork':
                    if chat.supports_fork_point and (label, value) in chat.fork_points:
                        self.link.fork_point = value
                        self._reopen('/fork', '')
                elif menu.key == 'stall':
                    if chat.pending == PROMPT and self.started_at is not None:
                        if value == 'stop':
                            self.paused, self.steering = True, False
                            chat.cancel()
                        elif value == 'leave':
                            # Request a stop once. The child may already have acted;
                            # even a successful local enqueue is not an acknowledgement.
                            with suppress(AgentError, OSError):
                                chat.cancel()
                            with suppress(AgentError, OSError):
                                chat.close()
                            self.disconnected()
                elif menu.key in ('tasks', 'actions', 'inspect', 'transfer', 'pairs', 'requests'):
                    self.panels.choose(menu.key, label, value)
                elif menu.key == "workflow":
                    if value and workflow(value) and not self.queue and not chat.pending:
                        if self.workflow_board is not None:
                            from .agent_sync import ERRORS

                            try:
                                if (not self.sync or not self.runtime.bound(self.sync) or self.link.hermes_draft
                                        or self.sync.current() is not self.workflow_board):
                                    raise ValueError('Changed destination')
                            except ERRORS:
                                chat.feedback('Sync changed. No command staged in Hermes.', NOTICE_WARN)
                                return
                        self.link.workflow = value
                        self.link.returning = True
                        self._leave()
                elif menu.key in ("theme", "hud"):
                    self._display(menu.key, value)
                elif menu.key == "sessions":
                    if not value:
                        chat.list_sessions(self.next_page, fast=self.fast_list)
                    elif value != chat.session_id and not self.composer.text and not self.queue:
                        self.link.next_session = value
                        self.link.fast_resume = self.fast_list
                        self.link.extra_dirs = ()
                        self.done = True
                elif chat.choices.get(menu.key, {}).get(value) != label or chat.selected.get(menu.key) != menu.current:
                    chat.transcript.add_notice("The available settings changed. Reopen the picker to choose again.", NOTICE_WARN)
                elif menu.key == "mode":
                    self._permissions(value)
                elif value != menu.current:
                    chat.configure(menu.key, value)
            else:
                menu.navigate(key)
        elif key == SWITCH_AGENT:
            link = self.link
            if chat.pending or self.queue or not chat.session_id:
                chat.feedback('Wait for the active turn and finish the queue before switching.', NOTICE_WARN)
            elif self.has_draft and (link.shell or not link.hermes or link.detached or link.unlinked or link.replaces):
                chat.feedback('Finish the draft first. This chat has no inline return path.', NOTICE_WARN)
            else:
                if self.has_draft:
                    link.drafts[link.draft_key] = self.composer
                link.returning = True
                self._leave()
        elif key == Key(ESCAPE) and chat.pending:
            self.steering = False
            chat.cancel()
        elif key == Key(ESCAPE) and not self.has_draft and not self.composer.vim:
            now = time.monotonic()
            if now - self.last_escape <= .65:
                self.browser.open('/rewind')
            self.last_escape = now
        elif key == Key(CHAR, 'p', ctrl=True) and chat.plan:
            self.plan_folded = not self.plan_folded
        elif key == Key(CHAR, 'l', ctrl=True):
            self.redraw = True
        elif key == Key(CHAR, 's', ctrl=True) and chat.session_id:
            self._live('/places', '')
        elif key == Key(CHAR, 'm', alt=True) and not chat.pending:
            self._permissions('plan')
        elif key == Key(CHAR, 'p', alt=True):
            self._proofread()
        elif key == Key(CHAR, 'i', alt=True):
            self.browser.report('Attachments', attachments(self.composer))
        elif not self.composer.normal and key == Key(CHAR, '?') and not self.has_draft:
            self.browser.report('Commands', [*SHORTCUTS, *(label for label, _ in _commands(chat))])
        elif not self.composer.normal and self.queue and not self.steering and key in (Key(UP, alt=True), Key(DOWN, alt=True)):
            size = len(self.queue)
            self._queue('/queue', f'move 1 {size}' if key.name == DOWN else f'move {size} 1')
        elif (key == Key(UP) and self.queue and not self.steering and not self.has_draft
              and not self.composer.normal):
            self._queue('/queue', 'edit 1')
        elif key == Key(CHAR, "o", ctrl=True):
            chat.transcript.toggle_details()
        elif key == Key(CHAR, "r", ctrl=True):
            self.browser.open("/history")
        elif key == Key(CHAR, "v", ctrl=True):
            self._attach(None)
        elif submit and (error := submission_error(self.composer, image=chat.supports_images,
                                                 audio=chat.supports_audio, embedded=chat.supports_embedded)):
            chat.feedback(error, NOTICE_WARN)
        elif submit and chat.pending:
            # Only explicit requests. Enter on an ordinary busy draft stays a no-op.
            name, arg = split(self.composer.expanded())
            if (name == '/sync' and arg in ('pause', 'off')) or (chat.pending == PROMPT and (
                    name in ('/queue', '/steer') or while_working(name, arg))):
                action = self.composer.handle(key)
                if action.kind == SUBMIT:
                    self._command(action)
            elif key == Key(ENTER, ctrl=True) and not self.composer.images and chat.supports_steer:
                draft = self.composer.expanded()
                if (not self.composer.text[:self.composer.caret].endswith('\\') and chat.steer(draft)):
                    self.composer.handle(Key(ENTER))
                    self.staged = True
                else:
                    chat.feedback('Cannot steer with this draft right now. Nothing sent.', NOTICE_WARN)
        elif not chat.pending and key in (Key(CHAR, "g", ctrl=True), Key(CHAR, "t", ctrl=True)):
            self._setting("/model" if key.char == "g" else "/effort")
        else:
            action = self.composer.handle(key)
            if action.kind in (EXIT, INTERRUPT):
                self._leave()
            elif action.kind == COMPLETE and not chat.pending:
                text = self.composer.text
                if not text or (text.startswith("/") and self.composer.caret == len(text)
                                and not any(c.isspace() for c in text) and not self.composer.pastes):
                    self.menu = Menu("Commands", "command", _commands(chat), query=text[1:])
                elif match := re.search(r'(?<!\S)@([^\s@]*)$', text[:self.composer.caret]):
                    self._files(match[1], match.start())
            elif action.kind == SUBMIT and not chat.pending:
                self._command(action)

    def _permission(self, cols: int, rows: int) -> list[Line]:
        ask = self.chat.permission
        assert ask is not None
        if self.ask is not ask:
            self.typed = False
        if self.ask is not ask or self.ask_size != (cols, rows):
            self.ask, self.allow, self.offset = ask, False, 0
            self.ask_size = cols, rows
            self.opened_at = time.monotonic()
            # Permission.detail is escaped ASCII. Only style the visible slice, even on a large edit.
            width = max(1, cols)
            excerpt = preview(ask.detail)
            lines = ([*excerpt, "Full request (above: preview only)"] if excerpt else []) + ask.detail.splitlines()
            self.review_rows = [line[i:i + width] for line in lines
                                for i in range(0, len(line), width)]
        visible = max(1, rows - 4)
        self.page = max(1, visible - 1)
        body = self.review_rows
        self.last = max(0, len(body) - visible)
        self.offset = min(self.offset, self.last)
        self.reviewable = bool(ask.allow) and cols >= 32 and rows >= 6 and self.offset == self.last
        if not self.reviewable:
            self.allow = False
        self.allow_visible = self.allow
        choice = "  Deny     › Allow once" if self.allow else "› Deny       Allow once"
        if not self.reviewable:
            choice = "PgDn / → more · End last · Esc deny" if self.offset < self.last else "› Deny"
        if self.typed:
            choice = "Not sent · ← deny / → Allow once" if self.reviewable else "Not sent · PgDn / End · Esc deny"
        if not ask.allow:
            choice = "Only denial offered · Esc deny"
        elif cols < 32 or rows < 6:
            choice = "Enlarge to approve"
        header = (Span(f"Antigravity · Permission   {self.offset + 1}–{min(len(body), self.offset + visible)} / {len(body)}",
                       self.theme.warn),)
        page = [(Span(text, self.theme.text),) for text in body[self.offset:self.offset + visible]]
        return [truncate_line(header, cols), *page,
                truncate_line((Span(choice, self.theme.user),), cols)]

    def frame(self, cols: int, rows: int) -> Frame:
        chat, theme = self.chat, self.theme
        info = [Span("  OMH  ", theme.brand)]
        slot: list[Line] = []
        caret = None
        if chat.permission:
            slot = self._permission(cols, rows)
            info = [Span(" ↑↓ PgUp/PgDn Home/End · ←→ choose · Enter confirm · Esc deny", theme.warn)]
        elif self.question:
            slot = self.question.lines(cols, rows, theme)
            caret = self.question.caret
            info.append(Span('Clarification · not a tool permission', theme.muted))
        elif self.mode:
            slot = self.mode.lines(cols, rows, theme)
            info = [Span("←→ choose · Enter confirm · Esc cancel", theme.warn)]
        elif self.proof:
            self.proof_visible = cols >= 32 and rows >= 6
            if self.proof_visible:
                slot = self.proof.lines(cols, theme, rows - 1, self.composer)
                info = [Span('Local correction · Enter apply · Esc cancel', theme.muted)]
            else:
                slot = [truncate_line((Span('Enlarge to review · Esc cancel', theme.warn),), cols)]
        elif self.browser.active:
            slot = self.browser.lines(cols, rows, theme)
            caret = self.browser.caret
            info.append(Span("Esc back", theme.muted))
        elif self.menu:
            slot = self.menu.lines(cols, rows, theme)
            caret = self.menu.caret
            action = "insert" if self.menu.key in ("command", "draft") else "select"
            if not self.menu.too_small:
                info.append(Span(f"↑↓ move · Enter {action} · Esc back", theme.muted))
        elif self.editing_lost:
            info.append(Span('Offline · edit only · Esc back', theme.warn))
        elif chat.pending == LIST:
            info.append(Span("Listing sessions · Esc back", theme.running))
        elif chat.pending == CONFIGURE:
            info.append(Span(f"Setting {chat.config_label}…", theme.running))
        elif chat.pending:
            state = "Stopping…" if chat.stopping else "Working · Esc stop" if chat.pending == PROMPT else "Connecting…"
            if self.stalled:
                state = 'No ACP progress · /recover'
            if self.started_at is not None:
                state += ' · ' + elapsed_text(time.monotonic() - self.started_at)
            info.append(Span(state, theme.running))
        else:
            info.append(Span('Ready' + self.outcome, theme.warn if self.outcome else theme.ok))
        if not slot and self.composer.vim_label:
            info.append(Span('  ·  ' + self.composer.vim_label, theme.brand))
        if not slot and self.notifications:
            info.append(Span(f'  ·  Hermes: {self.notifications} pending', theme.warn))
        if self.queue and not slot:
            info.append(Span(f"  ·  {len(self.queue)} {'paused' if self.paused else 'queued'}", theme.warn))
        if self.link.account != MAIN and not slot:
            info.append(Span("  ·  " + self.link.account, theme.user))
        if not slot and (mode := chat.selected.get("mode")) and mode != "default":
            info.append(Span("  ·  " + mode, theme.warn))
        if not slot and self.hud == "full":
            for label in (chat.model, chat.selected.get("thought_level"), chat.usage, chat.title,
                          "OMH tools offered" if chat.servers else "no extra tools"):
                if label:
                    info.append(Span("  ·  " + clean_text(label), theme.muted))
        queued, panel, hints = [], [], []
        if not self.modal and not self.lost:
            queued = queue_lines([(clean_text(text[:640]), (), ()) for text in self.queue], cols, theme,
                                 QUEUE_HELD_HINT if self.paused else QUEUE_EDIT_HINT)
            panel = plan_lines(chat.plan, self.plan_folded, cols, rows, theme)
            if not chat.pending:
                hints = self.suggestions.lines(self.composer, _commands(chat), self._roots(),
                                               chat.supports_embedded or chat.supports_audio, cols, theme)
        tail = live_tail(chat.transcript, cols, rows, theme, queued, now=time.monotonic() if self.link.motion else None)
        if not tail or tail[-1]:
            tail.append(())
        steer = 'Ctrl+Enter steers' if chat.supports_steer else '/steer TEXT stops then sends'
        hint = f"Draft only · /queue TEXT · {steer}" if chat.pending else (
            "Ask Antigravity   Tab commands   Ctrl+G model   Ctrl+T effort   /hermes  /help")
        return build_frame(cols=cols, rows=rows, composer=None if self.modal else self.composer,
                           info=truncate_line(tuple(info), cols), theme=theme, rule_label="Antigravity",
                           slot=slot or panel, slot_limit=max(1, rows - 1), tail=tail, tail_spacer=True,
                           min_height=rows if self.menu else 0, gaps=(bool(panel), bool(panel)), below=hints,
                           mode=MODE_PLAN if chat.selected.get('mode') == 'plan' else MODE_NORMAL,
                           slot_caret=caret, placeholder='Offline draft' if self.lost else hint)


def interact(terminal: Terminal, wire: Wire, link: Link, tools: bool, *, checked_version: str | None = None,
             active_sync: Sync | None = None) -> None:
    from .antigravity import Disconnected

    named = link.account if link.account != MAIN else None
    chat = Session(wire.send, link.paths, link.agy, tools, named_account=named, checked_version=checked_version)
    chat.transcript.cwd = str(link.cwd)
    view = View(chat, link.paths, _theme(link.paths), link=link, active_sync=active_sync)
    view.write = view.browser.write = terminal.write
    view.executable = getattr(wire, "executable", "")
    region, decoder = LiveRegion(terminal.write), KeyDecoder()
    started = False

    def settled(cols: int, rows: int | None = None) -> list[Line]:
        """Finished rows for the scrollback, the first ones apart from what was on the screen before agy."""
        nonlocal started
        lines = chat.transcript.take_stable_lines(cols, view.theme, live_rows=rows, final=rows is None)
        if lines and not started:
            started, lines = True, [(), *lines]
        return lines

    heard = time.monotonic()
    dirty = True
    draining = bool(view.has_draft or view.queue)
    settling = False
    ready_at = float("-inf")
    set_mouse = getattr(terminal, 'set_mouse', None)
    previous_mouse = bool(getattr(terminal, 'mouse_reporting', False))
    previous_drag = bool(getattr(terminal, 'mouse_drag', False))
    off_at = None
    try:
        chat.start()
        while not view.done:
            was_busy = bool(chat.pending)
            for _ in range(0 if view.lost else 64):
                try:
                    message = wire.incoming.get_nowait()
                except Empty:
                    break
                if isinstance(message, Disconnected) and chat.session_id:
                    view.disconnected()
                    draining = dirty = True
                    break
                if isinstance(message, AgentError):
                    raise message
                opening, heard = not chat.session_id, time.monotonic()
                previous = view.modal
                chat.receive(message)
                if opening and chat.session_id:
                    from .agent_continuity import record

                    if chat.fork_from:
                        link.agy = chat.session_id
                        if link.side_draft and not view.has_draft:
                            view.composer.replace(0, 0, link.side_draft)
                            chat.feedback('Side question · review the draft before sending.')
                            draining = True
                    link.side_draft = ''
                    record(link, 'fork' if chat.fork_from else 'antigravity')
                    signature = chat.capability_signature()
                    if link.capabilities.get(link.scope, signature) != signature:
                        chat.feedback('Available controls changed since the last connection. See /capabilities.')
                    link.capabilities[link.scope] = signature
                params = message.get('params')
                if (isinstance(params, dict) and params.get('sessionId') == chat.session_id
                        and message.get('method') == 'session/update'):
                    view.heard_at, view.stalled = heard, False
                if previous is not view.modal:
                    draining = True
                    if chat.permission:
                        view.ring()
                if opening and chat.session_id and view.sync:
                    chat.transcript.add_notice(f'Sync {view.sync.status()}. No message sent.')
                    if view.sync.link.agy == chat.session_id:
                        # The foreground Sync choice covers metadata for this established pair.
                        view.runtime.report(view.sync, '/sync', 'status')
                        view.arrived()
                elif opening and chat.session_id and link.context:
                    chat.transcript.add_notice(offer("Hermes"))
                dirty = True
            if chat.expire_config() or view.browser.poll() or view.poll_usage():
                dirty = True
            if view.poll_proofread():
                dirty = True
                if view.proof:
                    draining = True
            if view.tick(time.monotonic()):
                dirty = True
            if not chat.session_id and time.monotonic() > heard + 45:  # silent, not busy replaying a long history
                if named:
                    raise AgentError(f"Timed out opening Antigravity for {named}. No other account was tried.")
                raise AgentError("Timed out opening Antigravity. Check `agy login --status`.")
            cols, rows = terminal.size()
            if terminal.resized() or view.redraw:
                view.redraw = False
                region.clear(rows)
                dirty = True
            if dirty:
                if set_mouse:
                    enabled = bool(view.menu or view.browser.active or view.mouse_chat)
                    if not enabled and terminal.mouse_reporting:
                        off_at = time.monotonic()
                    set_mouse(enabled)
                stable = settled(cols, rows)
                frame = view.frame(cols, rows)
                region.render(frame.lines, frame.cursor, cols, flush=stable, screen_rows=rows,
                              ambient=view.ambient(cols, rows))
                if was_busy and not chat.pending:
                    settling = True
                dirty = False
            elif view.wallpaper and link.motion and (cells := view.ambient(cols, rows)):
                region.paint_ambient(cells, rows)
            if draining:
                # Include input queued while writing the new prompt or selection.
                if _draining(terminal, decoder, off_at):
                    continue
                draining = False
            # The decoder timestamps bytes when read, not when typed. Keep edits
            # waiting at the Ready paint, but not their submit keys. A split key
            # retains the time of its first byte even when it settles later.
            if settling and (data := terminal.read(0)):
                keys = decoder.feed(data)
            else:
                if settling:
                    ready_at = time.monotonic()
                    settling = False
                keys = _keys(terminal, decoder, off_at)
            if terminal.size() != (cols, rows):
                dirty = True
                continue
            for event in keys:
                if isinstance(event, Mouse):
                    if not dirty and getattr(terminal, 'mouse_reporting', False):
                        view.mouse(event, frame, region.top_row(rows))
                        settling = dirty = True
                    continue
                if not isinstance(event, (Key, Paste)):
                    continue
                if (isinstance(event, Key) and event.name == ENTER and not (event.alt or event.shift)
                        and (settling or (event.arrived_at is not None and event.arrived_at <= ready_at))):
                    continue
                modal = view.modal
                selected = view.selection
                if event == Key(CHAR, "z", ctrl=True):
                    terminal.suspend()
                else:
                    was_busy = bool(chat.pending)
                    view.key(event)
                    # Esc can finish a listing here, before the next wire read.
                    # Suppress submits in this same batch as well as during paint.
                    if was_busy and not chat.pending:
                        settling = True
                dirty = True
                if modal is view.menu and view.menu and selected != view.selection:
                    # Same filter owns subsequent edits. Require a freshly painted choice before Enter.
                    settling = True
                    continue
                # Stop on the actual editor change, including commands with extra whitespace or paste chips.
                if view.done or view.staged or modal is not view.modal or selected != view.selection:
                    if chat.permission and modal is not chat.permission:
                        view.ring()
                    draining = True
                    break
    finally:
        if set_mouse:
            set_mouse(previous_mouse, drag=previous_drag)
        link.side_draft = ''
        if not chat.session_id and view.has_draft and link.hermes and not (link.detached or link.shell):
            # Failed or cancelled startup did not consume the inline draft.
            link.drafts[link.draft_key] = view.composer
        with suppress(AgentError, OSError):
            chat.close()
        view.browser.close()
        view.close_sync()
        if view.quota_reader:
            view.quota_reader.join(timeout=6)
        cols, rows = terminal.size()
        if stable := settled(cols):
            region.flush_above(stable, cols, rows)
        region.clear(rows)
        _finish_input(terminal, decoder)
