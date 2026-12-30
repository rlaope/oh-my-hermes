"""OMH keyboard, composer, scrollback and local workflow previews for `omh --antigravity`."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
from queue import Empty
import time
from typing import Literal, TYPE_CHECKING

from ..mcp.bridge import _call_tool
from ..paths import OmhPaths
from ..skin_pack import effective_theme
from .agent_switch import Link, from_transcript, offer
from .antigravity_accounts import MAIN, root
from .antigravity_session import AgentError, PROMPT, Session
from .composer import Composer, EXIT, INTERRUPT, SUBMIT
from .frame import Frame, build_frame
from .keys import CHAR, DOWN, ENTER, ESCAPE, LEFT, PAGE_DOWN, PAGE_UP, RIGHT, UP, Key, KeyDecoder, Paste
from .markdown import clean_text
from .screen import LiveRegion
from .style import Line, Span, Style
from .terminal import Terminal
from .theme import Theme, build_theme, without_colour
from .transcript import NOTICE_WARN
from .width import truncate_line, wrap

if TYPE_CHECKING:
    from .antigravity import Wire

HELP = (
    "/hermes   Switch to Hermes      /hermes context   Quote its recent messages\n"
    "/model   Pick an agy model      /effort   Thinking level\n"
    "/omh <task>   Choose a local workflow and stage a draft\n"
    "/dag <goal>   Preview dependencies locally, without dispatch\n"
    "/usage   Show context use      /session   Show the resume command\n"
    "Esc   Stop a turn or close a menu      Ctrl+D or /exit   Leave"
)


def _theme(paths: OmhPaths) -> Theme:
    theme = build_theme(effective_theme(paths.omh_home, "")[0])
    return without_colour(theme) if os.environ.get("NO_COLOR") else theme


def _rows(text: str, style: Style, cols: int) -> list[Line]:
    return [(Span(part, style),) for line in text.splitlines() for part in wrap(clean_text(line), max(1, cols))]


def _keys(terminal: Terminal, decoder: KeyDecoder):
    data = terminal.read(0.04)
    return decoder.feed(data) if data else decoder.flush()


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


def choose_bridge(terminal: Terminal, link: Link, executable: str,
                  notice: str = "") -> bool | Literal["login", "logout"] | None:
    """No child or session before the choice. No saved preference, even on resume."""
    paths = link.paths
    region, decoder, theme = LiveRegion(terminal.write), KeyDecoder(), _theme(paths)
    named = link.account != MAIN
    confirm: Literal["login", "logout"] | None = None
    reviewed = False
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
            if confirm:
                question = ("Sign in with Google in your browser? agy will save this login in a file, not the keyring. "
                            "Use the same Google account for this folder each time."
                            if confirm == "login" else "Sign out of this folder? Local chat history will remain.")
                card = [(), *_rows(account, theme.user, cols), *_rows(executable, theme.muted, cols), (),
                        *_rows(question, theme.text, cols), (), *_rows("Enter  Confirm     Esc  Cancel", theme.accent, cols)]
            fits = len(card) <= rows
            if not fits:
                card = _rows("Enlarge to review Antigravity access. Esc cancels.", theme.warn, cols)[:rows]
            region.render(card, None, cols, screen_rows=rows)
            if confirm and fits and not reviewed:
                # A single input burst can span several terminal reads. Don't let a queued Enter approve this card.
                if terminal.read(0):
                    return None
                reviewed = True
            keys = _keys(terminal, decoder)
            if terminal.size() != (cols, rows):
                reviewed = False
                continue
            for key in keys:
                if key in (Key(ESCAPE), Key(CHAR, "c", ctrl=True), Key(CHAR, "d", ctrl=True)):
                    return None
                if not fits or len(keys) != 1 or decoder.holding:
                    continue
                if confirm:
                    if key == Key(ENTER):
                        return confirm
                    continue
                if isinstance(key, Key) and key.name == CHAR and not (key.alt or key.ctrl):
                    choice = key.char.lower()
                    if choice in ("y", "n"):
                        return choice == "y"
                    if named and choice in ("l", "o"):
                        confirm = "login" if choice == "l" else "logout"
                    if choice == "f" and (link.agy or link.replaces):
                        link.swap()
    finally:
        region.clear(terminal.size()[1])


@dataclass
class Menu:
    title: str
    key: str
    rows: list[tuple[str, str]]  # display, exact ACP value or editable draft
    index: int = 0

    def lines(self, cols: int, rows: int, theme: Theme) -> list[Line]:
        count = max(1, rows - 5)
        top = max(0, min(self.index - count // 2, len(self.rows) - count))
        header = f"{self.title}  {self.index + 1}/{len(self.rows)}"
        result = [(Span(header, theme.brand),)]
        for i, (name, _) in enumerate(self.rows[top:top + count], top):
            selected = i == self.index
            result.append((Span(("› " if selected else "  ") + name, theme.user if selected else theme.menu),))
        return [truncate_line(line, cols) for line in result]


class View:
    def __init__(self, chat: Session, paths: OmhPaths, theme: Theme, *, link: Link | None = None) -> None:
        self.chat, self.paths, self.theme = chat, paths, theme
        self.link = link or Link(paths, Path.cwd())
        self.used = False
        self.composer = Composer()
        self.menu: Menu | None = None
        self.done = False
        self.staged = False
        self.ask = None
        self.ask_size = None
        self.opened_at = 0.0
        self.allow = self.allow_visible = False
        self.page = 1
        self.offset = self.last = 0
        self.reviewable = False

    def _command(self, text: str) -> None:
        chat = self.chat
        transcript = chat.transcript
        parts = text.strip().split(maxsplit=1)
        if not parts:
            return
        name = parts[0]
        arg = parts[1] if len(parts) == 2 else ""
        if name in ("/exit", "/quit"):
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
            key = "model" if name == "/model" else "thought_level"
            options = chat.choices.get(key, {})
            if not options:
                transcript.add_notice("This session offers no such setting.", NOTICE_WARN)
            elif arg:
                if not chat.configure(key, arg):
                    transcript.add_notice(f"Unknown value. Use {name} to choose from agy's list.", NOTICE_WARN)
            else:
                selected = chat.selected.get(key)
                self.menu = Menu("Model" if key == "model" else "Thinking level", key,
                                 [(label, value) for value, label in options.items()],
                                 list(options).index(selected) if selected in options else 0)
        elif name in ("/omh", "/dag") and arg:
            self._preview(name, arg)
        elif name in ("/help", "/omh", "/dag", "/"):
            native = "   ".join("/" + c for c in chat.commands)
            transcript.add_notice(HELP + (f"\nFrom agy: {native}" if native else ""))
        elif name == "/session":
            link, paired = self.link, self.link.agy == chat.session_id
            linked = f"  ·  Linked to Hermes {link.hermes}" if link.hermes and paired else ""
            back = f"Reopen: {link.way_back}" if paired or link.unlinked else "Nothing to reopen yet."
            transcript.add_notice(f"Antigravity {chat.session_id}{linked}\n{back}")
        elif name == "/usage":
            context = chat.usage or "No context usage reported yet."
            quota = ("Account quota: run `agy usage` in another terminal." if self.link.account == MAIN else
                     f"Account: {self.link.account}. This shows context use, not account quota.")
            transcript.add_notice(f"{context}\n{quota}")
        elif name.startswith("/") and name[1:] not in chat.commands:
            transcript.add_notice("Unrecognized command. /help lists this session's commands. Nothing sent.", NOTICE_WARN)
        else:
            self._link()
            chat.submit(text)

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

    def key(self, key: Key | Paste) -> None:
        chat = self.chat
        self.staged = False
        if key == Key(CHAR, "d", ctrl=True) and (chat.pending or not self.composer.text):
            chat.cancel()
            self._leave()
        elif key == Key(CHAR, "c", ctrl=True) and chat.pending:
            if chat.stopping or chat.pending != PROMPT:
                self._leave()
            else:
                chat.cancel()
        elif chat.permission:
            # Ignore type-ahead meant for the editor, including a split escape sequence.
            if isinstance(key, Key) and key.arrived_at is not None and key.arrived_at - self.opened_at < 0.4:
                self.opened_at = max(self.opened_at, key.arrived_at)
                return
            if key == Key(ESCAPE):
                chat.answer(False)
            elif key in (Key(UP), Key(DOWN), Key(PAGE_UP), Key(PAGE_DOWN)):
                step = 1 if key.name in (UP, DOWN) else self.page
                self.offset = min(self.last, max(0, self.offset + (step if key.name in (DOWN, PAGE_DOWN) else -step)))
                self.allow = self.reviewable = self.allow_visible = False
            elif key in (Key(LEFT), Key(RIGHT)):
                self.allow = key.name == RIGHT and self.reviewable and self.ask is chat.permission
            elif key == Key(ENTER) and self.ask is chat.permission:
                if not self.allow or self.allow_visible:
                    chat.answer(self.allow)
        elif self.menu:
            menu = self.menu
            if key in (Key(ESCAPE), Key(CHAR, "c", ctrl=True)):
                self.menu = None
            elif key in (Key(UP), Key(DOWN)):
                menu.index = (menu.index + (1 if key.name == DOWN else -1)) % len(menu.rows)
            elif key == Key(ENTER):
                self.menu = None
                value = menu.rows[menu.index][1]
                if menu.key == "draft":
                    self.composer.replace(0, len(self.composer.text), value)
                else:
                    chat.configure(menu.key, value)
        elif key == Key(ESCAPE) and chat.pending:
            chat.cancel()
        elif isinstance(key, Key) and key.name == ENTER and not (key.alt or key.shift) and chat.pending:
            return  # a draft while waiting is never an implicit queue
        else:
            action = self.composer.handle(key)
            if action.kind in (EXIT, INTERRUPT):
                self._leave()
            elif action.kind == SUBMIT and not chat.pending:
                self._command(action.text)

    def _permission(self, cols: int, rows: int) -> list[Line]:
        ask = self.chat.permission
        assert ask is not None
        if self.ask is not ask or self.ask_size != (cols, rows):
            self.ask, self.allow, self.offset = ask, False, 0
            self.ask_size = cols, rows
            self.opened_at = time.monotonic()
        visible = max(1, rows - 4)
        self.page = max(1, visible - 1)
        body = _rows(ask.detail, self.theme.text, cols)
        self.last = max(0, len(body) - visible)
        self.offset = min(self.offset, self.last)
        self.reviewable = bool(ask.allow) and cols >= 32 and rows >= 6 and self.offset == self.last
        if not self.reviewable:
            self.allow = False
        self.allow_visible = self.allow
        choice = "  Deny     › Allow once" if self.allow else "› Deny       Allow once"
        if not self.reviewable:
            choice = "› Deny   ·   ↓ review more" if self.offset < self.last else "› Deny"
        header = (Span(f"Antigravity · Permission   {self.offset + 1}–{min(len(body), self.offset + visible)} / {len(body)}",
                       self.theme.warn),)
        return [truncate_line(header, cols), *body[self.offset:self.offset + visible],
                truncate_line((Span(choice, self.theme.user),), cols)]

    def frame(self, cols: int, rows: int) -> Frame:
        chat, theme = self.chat, self.theme
        info = [Span("  OMH  ", theme.brand)]
        slot: list[Line] = []
        if chat.permission:
            slot = self._permission(cols, rows)
            info = [Span(" ↑↓ scroll · ←→ choose · Enter confirm · Esc deny", theme.warn)]
        elif self.menu:
            slot = self.menu.lines(cols, rows, theme)
            info.append(Span("↑↓ move · Enter select · Esc back", theme.muted))
        elif chat.pending:
            state = "Stopping…" if chat.stopping else "Working · Esc stop" if chat.pending == PROMPT else "Connecting…"
            info.append(Span(state, theme.running))
        else:
            info.append(Span("Ready", theme.ok))
        if self.link.account != MAIN and not slot:
            info.append(Span("  ·  " + self.link.account, theme.user))
        if not slot:
            for label in (chat.model, chat.selected.get("thought_level"), chat.usage, "OMH tools offered" if chat.servers else "no extra tools"):
                if label:
                    info.append(Span("  ·  " + clean_text(label), theme.muted))
        tail = [*chat.transcript.live_lines(cols, theme, max_rows=rows), ()]  # a blank row over the input, room permitting
        return build_frame(cols=cols, rows=rows, composer=None if slot else self.composer, info=truncate_line(tuple(info), cols),
                           theme=theme, rule_label="Antigravity", slot=slot, slot_limit=max(1, rows - 1), tail=tail, tail_spacer=True,
                           placeholder="Ask Antigravity   /hermes  /model  /effort  /usage  /omh  /dag  /help")


def interact(terminal: Terminal, wire: Wire, link: Link, tools: bool, *, checked_version: str | None = None) -> None:
    named = link.account if link.account != MAIN else None
    chat = Session(wire.send, link.paths, link.agy, tools, named_account=named, checked_version=checked_version)
    chat.transcript.cwd = str(link.cwd)
    view = View(chat, link.paths, _theme(link.paths), link=link)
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
    try:
        while not view.done:
            for _ in range(64):
                try:
                    message = wire.incoming.get_nowait()
                except Empty:
                    break
                if isinstance(message, AgentError):
                    raise message
                opening, heard = not chat.session_id, time.monotonic()
                chat.receive(message)
                if opening and chat.session_id and link.context:
                    chat.transcript.add_notice(offer("Hermes"))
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
                dirty = False
            keys = _keys(terminal, decoder)
            if terminal.size() != (cols, rows):
                dirty = True
                continue
            for event in keys:
                if not isinstance(event, (Key, Paste)):
                    continue
                modal = view.menu or chat.permission
                if event == Key(CHAR, "z", ctrl=True):
                    terminal.suspend()
                else:
                    view.key(event)
                dirty = True
                # Stop on the actual editor change, including commands with extra whitespace or paste chips.
                if view.done or view.staged or modal is not (view.menu or chat.permission):
                    decoder.clear_pending()
                    break
    finally:
        cols, rows = terminal.size()
        if stable := settled(cols):
            region.flush_above(stable, cols, rows)
        region.clear(rows)
