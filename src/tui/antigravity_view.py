"""OMH keyboard, composer, scrollback and local workflow previews for `omh --antigravity`."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
import time
from typing import Literal, TYPE_CHECKING

from ..mcp.bridge import _call_tool
from ..paths import OmhPaths
from ..skin_pack import effective_theme, theme_names
from .agent_switch import Link, from_transcript, offer
from .antigravity_accounts import MAIN, root
from .antigravity_browse import Browser
from .antigravity_input import attach, submission_error
from .antigravity_review import ModeReview, preview
from .antigravity_session import AgentError, CONFIGURE, LIST, PROMPT, Session, nearest_effort
from .antigravity_work import Work, workflow
from .composer import COMPLETE, Composer, ComposerAction, EXIT, INTERRUPT, SUBMIT
from .frame import Frame, build_frame
from .fuzzy import search_key, subsequence_tail
from .keys import (BACKSPACE, CHAR, DOWN, END, ENTER, ESCAPE, HOME, LEFT, PAGE_DOWN, PAGE_UP, RIGHT, UP,
                   Key, KeyDecoder, Paste, list_nav_step)
from .markdown import clean_text
from .screen import LiveRegion
from .style import Line, Span, Style
from .terminal import Terminal
from .theme import Theme, build_theme, theme_named, without_colour
from .transcript import NOTICE_WARN
from .width import cell_width, truncate_left, truncate_line, without_last_cluster, wrap

if TYPE_CHECKING:
    from .antigravity import Wire

COMMANDS = {
    "/model": "Pick an agy model · Ctrl+G while drafting",
    "/effort": "Choose the thinking level · Ctrl+T while drafting",
    "/hermes": "Return to Hermes",
    "/hermes context": "Quote recent Hermes messages in a draft",
    "/omh ": "Add a task to find a workflow locally",
    "/dag ": "Preview a goal · /dag run GOAL to stage in Hermes",
    "/agents ": "Stage /agents TASK in Hermes · status for checkpoint",
    "/persistent": "Stage Hermes help or status · type changes there",
    "/kanban": "Shared tasks · /kanban hermes for native tickets",
    "/todos": "Inspect the agy plan and any synced steps",
    "/hooks": "Visit alerts · bell or off",
    "/usage": "Show visit tokens and context · /usage quota queries main only",
    "/status": "Show this visit's model, effort, tools and sync",
    "/permissions": "Review requests or change the native agy mode",
    "/theme": "Choose a theme for this visit",
    "/hud": "Choose a compact or full status line",
    "/details": "Toggle live tool details · Ctrl+O",
    "/keys": "Show keyboard shortcuts",
    "/session": "Show the resume command",
    "/sessions": "Browse agy chats in this folder · new consent on switch",
    "/history": "Find and inspect messages in this chat",
    "/rewind": "Edit a previous message · keeps the original history",
    "/diff": "Inspect Git changes here",
    "/copy": "Copy the last completed reply",
    "/image ": "Attach a local image by path",
    "/paste": "Stage clipboard image or text · Ctrl+V",
    "/queue ": "Queue text after a successful turn · clear / resume",
    "/steer ": "Stop this turn, then send new guidance as the next turn",
    "/help": "List commands and keys",
    "/exit": "Leave this chat",
}


def _commands(chat: Session) -> list[tuple[str, str]]:
    rows = [(f"{name.rstrip()}   {hint}", name) for name, hint in COMMANDS.items()]
    local = {name.split()[0] for name in COMMANDS} | {"/quit"}
    for name in dict.fromkeys(chat.commands):
        if name and name.isprintable() and not any(c.isspace() for c in name) and "/" not in name and "/" + name not in local:
            rows.append((f"/{name}   agy command", "/" + name))
    return rows


def _theme(paths: OmhPaths) -> Theme:
    theme = build_theme(effective_theme(paths.omh_home, "")[0])
    return without_colour(theme) if os.environ.get("NO_COLOR") else theme


def _rows(text: str, style: Style, cols: int) -> list[Line]:
    return [(Span(part, style),) for line in text.splitlines() for part in wrap(clean_text(line), max(1, cols))]


def _keys(terminal: Terminal, decoder: KeyDecoder):
    data = terminal.read(0.04)
    return decoder.feed(data) if data else decoder.flush()


def _draining(terminal: Terminal, decoder: KeyDecoder) -> bool:
    """Discard stale input after a change of owner, keeping split pastes intact."""
    if data := terminal.read(0):
        decoder.feed(data)
    elif decoder.holding or decoder.paste_pending:
        _keys(terminal, decoder)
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
    confirm: Literal["login", "logout", "sync"] | None = None
    link.sync = False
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
            if link.replaces:
                label += f" instead of {link.replaces}"
            if link.hermes:
                label += f"  ·  Linked to Hermes {link.hermes} (no messages sent)"
            keys_shown = "Y  Offer tools     N  Local previews only     "
            if link.hermes:
                keys_shown += "S  Sync + tools     "
            if named:
                keys_shown += "L  Sign in     O  Sign out     "
            if link.agy or link.replaces:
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
            if confirm == "sync":
                card = [(), *_rows("Sync this pair for this visit and return to Hermes?", theme.brand, cols),
                        *_rows(account, theme.user, cols), *_rows(f"{label} · {link.cwd}", theme.muted, cols), (),
                        *_rows("Adds OMH tools. Save recent visible excerpts, plan, tasks, branch and changed file "
                               "names privately in OMH. Attach changes and eligible project memory to your next "
                               "request in each chat. Google and your Hermes provider can receive them. "
                               "No turn starts on switch. Use /antigravity sync off back in Hermes to stop.",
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
                        if confirm == "sync":
                            link.sync = True
                            return True
                        return confirm
                    continue
                if isinstance(key, Key) and key.name == CHAR and not (key.alt or key.ctrl):
                    choice = key.char.lower()
                    if choice in ("y", "n"):
                        return choice == "y"
                    if choice == "s" and link.hermes:
                        confirm = "sync"
                    if named and choice in ("l", "o"):
                        confirm = "login" if choice == "l" else "logout"
                    if choice == "f" and (link.agy or link.replaces):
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
        elif self.key != "draft":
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
    def __init__(self, chat: Session, paths: OmhPaths, theme: Theme, *, link: Link | None = None) -> None:
        self.chat, self.paths, self.theme = chat, paths, theme
        self.link = link or Link(paths, Path.cwd())
        chat.inherit_effort = self.link.effort
        self.sync = None
        if self.link.sync and self.link.hermes and chat.servers:
            from .agent_sync import Sync

            self.sync = Sync(self.link, 'antigravity')
            chat.servers[0]['args'].extend(['--agent-visit', self.sync.visit.name])
            chat.on_complete = self.sync.complete
        self.used = False
        self.composer = Composer()
        self.browser = Browser(chat.transcript, self.link.cwd, None)
        self.work = Work()
        self.write = None
        self.bell = False
        self.executable = ""
        self.quota_reader: Thread | None = None
        self.quota_reply: Queue[str] = Queue(1)
        self.queue: list[str] = []
        self.paused = self.steering = False
        chat.on_settled = self._settled
        chat.on_list = self._sessions
        self.next_page = ""
        self.menu: Menu | None = None
        self.mode: ModeReview | None = None
        self.hud = "full"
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

    def close_sync(self) -> None:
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

    def _transfer(self, action: ComposerAction, command: str) -> None:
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
            notice("Use a short, visible command. Type persistent changes directly in Hermes.", NOTICE_WARN)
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
            self.chat.transcript.add_notice("Shared work unavailable or changed. Use /kanban to refresh before editing.", NOTICE_WARN)
            return
        self.browser.report(name, lines)

    def ring(self) -> None:
        if self.bell and self.write:
            self.write("\a")

    def _usage(self, arg: str) -> None:
        from .antigravity_usage import quota

        chat, account, exe = self.chat, self.link.account, self.executable
        if not arg:
            hint = ("/usage quota · run `agy usage` for main" if account == MAIN else
                    f"Account: {account}. No named quota lookup is supported.")
            context = chat.usage or "No context usage reported yet."
            chat.transcript.add_notice(f"{chat.stats.report()}\n{context}\n{hint}")
        elif arg != "quota":
            chat.transcript.add_notice("Use /usage or /usage quota.")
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

    def _command(self, action: ComposerAction) -> None:
        chat = self.chat
        transcript = chat.transcript
        text = action.text
        # Submitting a recalled entry brings back the draft behind it. Don't replace it or leave it behind.
        self.staged = bool(self.composer.text)
        parts = text.strip().split(maxsplit=1)
        if not parts:
            return
        name = parts[0]
        arg = parts[1] if len(parts) == 2 else ""
        if name in ("/image", "/paste"):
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
        elif name == "/details":
            expanded = transcript.toggle_details()
            transcript.add_notice("Live tool details " + ("expanded" if expanded else "collapsed"))
        elif name == "/hooks":
            if arg in ("bell", "off"):
                self.bell = arg == "bell"
            transcript.add_notice(f"Visit alerts: {'bell' if self.bell else 'off'} · /hooks bell or /hooks off\n"
                                  "Rings for a permission request or turn end. No global hooks installed.")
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
            transcript.add_notice(f"Tab   Find a command and put it in the editor\n{listing}\n"
                                  "Esc   Stop a turn or close a menu      Ctrl+D   Leave")
        elif name == "/status":
            effort = clean_text(chat.selected.get("thought_level", "")) or "not reported"
            tools = "offered" if chat.servers else "off"
            transcript.add_notice(f"Antigravity · {chat.model or 'model not reported'} · effort {effort}\n"
                                  f"{chat.usage or 'Context use not reported'} · OMH tools {tools} · "
                                  f"sync {'on' if self.sync else 'off'} · mode {chat.selected.get('mode', 'not reported')}\n"
                                  f"Theme {self.theme.name} · HUD {self.hud} · /permissions for tool requests")
        elif name == "/keys":
            transcript.add_notice("Tab commands · Ctrl+G model · Ctrl+T effort · ↑↓ draft history\n"
                                  "Ctrl+O details · Ctrl+V paste · Ctrl+R history · Esc stop or go back\n"
                                  "Ctrl+C cancel turn · /hermes return · Ctrl+D leave")
        elif name == "/permissions":
            transcript.add_notice("agy controls permissions. For each request, review with PgUp/PgDn or Home/End. "
                                  "At the end press → for Allow once, then Enter. Esc denies. "
                                  "Chat text never grants access. If agy denies without asking, check its native policy.")
            self._permissions(arg)
        elif name == "/rewind" and self.staged:
            transcript.add_notice("Finish the waiting draft before recalling an earlier message.")
        elif self.browser.open(name, arg, completed=chat.copy_reply):
            return
        elif name == "/sessions":
            if self.staged or self.queue:
                transcript.add_notice("Finish the draft or queue before switching chats.")
            else:
                chat.list_sessions()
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
            self._send(text, tuple(image.block() for _, image in action.images))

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

    def _send(self, text: str, images: tuple[dict[str, str], ...] = ()) -> None:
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
        self.chat.submit(text, outgoing=outgoing, images=images)

    def _queue(self, name: str, arg: str) -> None:
        chat = self.chat
        notice = chat.feedback
        if name == "/queue" and not arg:
            entries = [f"{i}. {clean_text(' '.join(row[:140].split()))}" for i, row in enumerate(self.queue, 1)]
            notice("\n".join(["Queue · /queue TEXT · clear / resume", *entries]))
        elif name == "/queue" and arg == "clear":
            self.queue.clear()
            self.paused = self.steering = False
            notice("Queue cleared. No further messages scheduled.")
        elif chat.stopping:
            notice("Waiting for the stop. Nothing queued.", NOTICE_WARN)
        elif name == "/queue" and arg == "resume":
            self.paused = False
            if not self.queue:
                notice("Queue empty.")
            elif not chat.pending:
                self._send(self.queue.pop(0))
        elif not arg or arg.startswith(("/", "!")):
            notice(f"Use {name} with plain text, not commands. Nothing sent.", NOTICE_WARN)
        elif len(self.queue) >= 16 or len(arg) > 64000:
            notice("Queue limit: 16 messages of 64,000 characters each. Use ↑ to edit.", NOTICE_WARN)
        elif name == "/steer" and chat.pending == PROMPT:
            # ACP has cancel but no live injection. Wait for this specific request to finish.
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
    def modal(self):
        return self.chat.permission or self.mode or self.menu or self.browser.active

    def key(self, key: Key | Paste) -> None:
        chat = self.chat
        submit = isinstance(key, Key) and key.name == ENTER and not (key.alt or key.shift)
        self.staged = False
        if self.mode:
            if self.mode.key(key, chat):
                self.mode = None
        elif self.browser.active:
            if (draft := self.browser.key(key)) is not None and not self.composer.text:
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
                elif menu.key == "workflow":
                    if value and workflow(value) and not self.queue and not chat.pending:
                        self.link.workflow = value
                        self.link.returning = True
                        self._leave()
                elif menu.key in ("theme", "hud"):
                    self._display(menu.key, value)
                elif menu.key == "sessions":
                    if not value:
                        chat.list_sessions(self.next_page)
                    elif value != chat.session_id and not self.composer.text and not self.queue:
                        self.link.next_session = value
                        self.done = True
                elif chat.choices.get(menu.key, {}).get(value) != label or chat.selected.get(menu.key) != menu.current:
                    chat.transcript.add_notice("The available settings changed. Reopen the picker to choose again.", NOTICE_WARN)
                elif menu.key == "mode":
                    self._permissions(value)
                elif value != menu.current:
                    chat.configure(menu.key, value)
            else:
                menu.navigate(key)
        elif key == Key(ESCAPE) and chat.pending:
            self.steering = False
            chat.cancel()
        elif key == Key(CHAR, "o", ctrl=True):
            chat.transcript.toggle_details()
        elif not chat.pending and key == Key(CHAR, "r", ctrl=True):
            self.browser.open("/history")
        elif key == Key(CHAR, "v", ctrl=True):
            self._attach(None)
        elif submit and (error := submission_error(self.composer)):
            chat.feedback(error, NOTICE_WARN)
        elif submit and chat.pending:
            # Only explicit requests. Enter on an ordinary busy draft stays a no-op.
            if chat.pending == PROMPT and self.composer.expanded().split(maxsplit=1)[:1] in (["/queue"], ["/steer"]):
                action = self.composer.handle(key)
                if action.kind == SUBMIT:
                    self._command(action)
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
        elif self.mode:
            slot = self.mode.lines(cols, rows, theme)
            info = [Span("←→ choose · Enter confirm · Esc cancel", theme.warn)]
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
        elif chat.pending == LIST:
            info.append(Span("Listing sessions · Esc back", theme.running))
        elif chat.pending == CONFIGURE:
            info.append(Span(f"Setting {chat.config_label}…", theme.running))
        elif chat.pending:
            state = "Stopping…" if chat.stopping else "Working · Esc stop" if chat.pending == PROMPT else "Connecting…"
            info.append(Span(state, theme.running))
        else:
            info.append(Span("Ready", theme.ok))
        if self.queue and not slot:
            info.append(Span(f"  ·  {len(self.queue)} {'paused' if self.paused else 'queued'}", theme.warn))
        if self.link.account != MAIN and not slot:
            info.append(Span("  ·  " + self.link.account, theme.user))
        if not slot and (mode := chat.selected.get("mode")) and mode != "default":
            info.append(Span("  ·  " + mode, theme.warn))
        if not slot and self.hud == "full":
            for label in (chat.model, chat.selected.get("thought_level"), chat.usage, "OMH tools offered" if chat.servers else "no extra tools"):
                if label:
                    info.append(Span("  ·  " + clean_text(label), theme.muted))
        tail = [*chat.transcript.live_lines(cols, theme, max_rows=rows), ()]  # a blank row over the input, room permitting
        hint = "Draft only · /queue TEXT · /steer TEXT stops then sends" if chat.pending else (
            "Ask Antigravity   Tab commands   Ctrl+G model   Ctrl+T effort   /hermes  /help")
        return build_frame(cols=cols, rows=rows, composer=None if slot else self.composer, info=truncate_line(tuple(info), cols),
                           theme=theme, rule_label="Antigravity", slot=slot, slot_limit=max(1, rows - 1), tail=tail, tail_spacer=True,
                           slot_caret=caret, placeholder=hint)


def interact(terminal: Terminal, wire: Wire, link: Link, tools: bool, *, checked_version: str | None = None) -> None:
    named = link.account if link.account != MAIN else None
    chat = Session(wire.send, link.paths, link.agy, tools, named_account=named, checked_version=checked_version)
    chat.transcript.cwd = str(link.cwd)
    view = View(chat, link.paths, _theme(link.paths), link=link)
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

    chat.start()
    heard = time.monotonic()
    dirty = True
    draining = False
    settling = False
    ready_at = float("-inf")
    try:
        while not view.done:
            was_busy = bool(chat.pending)
            for _ in range(64):
                try:
                    message = wire.incoming.get_nowait()
                except Empty:
                    break
                if isinstance(message, AgentError):
                    raise message
                opening, heard = not chat.session_id, time.monotonic()
                previous = view.modal
                chat.receive(message)
                if previous is not view.modal:
                    draining = True
                    if chat.permission:
                        view.ring()
                if opening and chat.session_id and view.sync:
                    chat.transcript.add_notice('Sync active · changes join your next message. No message sent.')
                elif opening and chat.session_id and link.context:
                    chat.transcript.add_notice(offer("Hermes"))
                dirty = True
            if chat.expire_config() or view.browser.poll() or view.poll_usage():
                dirty = True
            if not chat.session_id and time.monotonic() > heard + 45:  # silent, not busy replaying a long history
                if named:
                    raise AgentError(f"Timed out opening Antigravity for {named}. No other account was tried.")
                raise AgentError("Timed out opening Antigravity. Check `agy login --status`.")
            cols, rows = terminal.size()
            if terminal.resized():
                region.clear(rows)
                dirty = True
            if dirty:
                stable = settled(cols, rows)
                frame = view.frame(cols, rows)
                region.render(frame.lines, frame.cursor, cols, flush=stable, screen_rows=rows)
                if was_busy and not chat.pending:
                    settling = True
                dirty = False
            if draining:
                # Include input queued while writing the new prompt or selection.
                if _draining(terminal, decoder):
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
                keys = _keys(terminal, decoder)
            if terminal.size() != (cols, rows):
                dirty = True
                continue
            for event in keys:
                if not isinstance(event, (Key, Paste)):
                    continue
                if (isinstance(event, Key) and event.name == ENTER and not (event.alt or event.shift)
                        and (settling or (event.arrived_at is not None and event.arrived_at <= ready_at))):
                    continue
                modal = view.modal
                selected = view.mode.selected if view.mode else view.allow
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
                # Stop on the actual editor change, including commands with extra whitespace or paste chips.
                if view.done or view.staged or modal is not view.modal or selected != (view.mode.selected if view.mode else view.allow):
                    if chat.permission and modal is not chat.permission:
                        view.ring()
                    draining = True
                    break
    finally:
        view.browser.close()
        view.close_sync()
        if view.quota_reader:
            view.quota_reader.join(timeout=6)
        cols, rows = terminal.size()
        if stable := settled(cols):
            region.flush_above(stable, cols, rows)
        region.clear(rows)
        _finish_input(terminal, decoder)
