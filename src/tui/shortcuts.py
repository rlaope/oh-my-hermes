"""Every key the OMH TUI binds, in one table.

`SHORTCUTS` is the only list of what each key does. `?` on an empty composer
and `/keys` draw it (`shortcut_lines`), and the Keys table in
docs/INSTALLATION.md is held to the same rows, in the same order, by
`tests/test_tui_shortcuts.py`: a key that gains a row here without its doc
row, or the reverse, fails there. The doc table writes the same text with
backticks around literals; nothing else may differ.

A row is `(keys, what they do)`. Keys that only work in one place say where.
"""

from __future__ import annotations

from .keys import CHAR, Key, Paste
from .pager import FOOTER_KEYS, WAY_OUT, Pager
from .style import Line, Span
from .theme import Theme
from .width import cell_width, wrap_line

SHORTCUTS: tuple[tuple[str, str], ...] = (
    ("Enter", "Sends the composer; while a turn runs, typed text goes into it now as a steer (shown as your prompt "
              "above the working row, read at the next tool call); a slash command, a ! line, a prompt with images, "
              "one sent in plan mode or behind queued lines queues for the turn's end instead (/stop, /steer, "
              "/queue, /btw, /bg, /yolo, /effort, /reasoning <level> and the commands about this terminal run at "
              "once), whatever Hermes' busy_input_mode says"),
    ("\\ then Enter, Alt+Enter, Shift+Enter, Ctrl+J", "Adds a line; with a list or menu focused, Ctrl+J moves down instead. "
                                                 "Alt+Enter and Shift+Enter still add a line in an open menu; "
                                                 "backslash then Enter may accept a completion"),
    ("Ctrl+Enter", "While a turn runs, sends the composer's text into it now as a steer (/steer <text> too); with "
                   "images, stops the turn and sends the prompt with them as soon as it ends; idle, sends as Enter "
                   "does"),
    ("Ctrl+Enter, Ctrl+J", "While a turn runs, on an empty composer, send the oldest queued prompt into it now as a "
                           "steer, or, with images, stop the turn and send it with them as soon as it ends; the row "
                           "under the queue names the key (Ctrl+J where the terminal has not shown it tells Ctrl+Enter "
                           "from Enter). A queued ! line, slash command, skill prompt or plan prompt waits its turn"),
    ("Tab", "Completes the slash command or skill at the start of the input, a skill typed as /name after a "
             "space, or the @ reference being typed; on an open menu, Enter takes the highlighted row too, and sends "
             "a command already typed in full; a menu opened after a space leaves Enter and ↑ to the line until ↓ "
             "moves into it"),
    ("Shift+Tab", "Cycles the input mode: normal and plan (prompts go as /plan); while accept all is on, "
                  "exits it (use /yolo on to turn approvals off)"),
    ("Ctrl+T", "Steps the reasoning effort: low, medium, high, xhigh, max; the info line shows it as effort medium"),
    ("@", "Starts a file or folder reference; Hermes offers matches above the composer"),
    ("!", "At the start of a line, makes it a shell command Hermes runs when you send it (30 s at most); "
          "it and its output are not sent to the model"),
    ("?", "On an empty composer, shows this list; /keys does too"),
    ("↑ / ↓", "Move between the composer's rows, walk the input history at its first and last row "
              "(earlier sessions' too, shared with hermes --tui), or move through an open completion menu "
              "(Ctrl+J / Ctrl+K and Ctrl+N / Ctrl+P move through the menu too). Sending a recalled line puts the "
              "draft you left back"),
    ("Ctrl+N / Ctrl+P", "Move down / up in lists, menus, pickers and prompts; scroll one line in pagers, including /dag. "
                         "Also work in CLI theme, model-chain and setup pickers"),
    ("Ctrl+R", "Searches the input history, showing the matching line of a prompt with several; Ctrl+R again finds an older match, Enter puts it in the composer as ↑ would, "
               "Esc leaves the composer as it was"),
    ("Ctrl+X", "Opens the all-profile sessions table"),
    ("Alt+P", "Opens correction or dictionary actions at cursor; Cancel/Esc closes; never sends"),
    ("Ctrl+S", "Opens Places (Inbox, Signals, Artifacts, Board, Bots; /places, /inbox, /signals, /artifacts "
               "also open it); lands on the most urgent unread signal or Inbox item, else last Place or Bots"),
    ("Ctrl+P", "Folds the plan above the composer to its header and the item it is on, or expands it again, while "
               "a turn runs or between turns; the header says which on its right; on an open menu, Ctrl+P and Ctrl+N "
               "move the menu instead"),
    ("↑", "On an empty composer with prompts queued, takes them back into the composer to edit; a queued shell line comes back on its own"),
    ("↓ / Ctrl+N", "On an empty composer while the agent view under the info line shows subagents, gives its rows the keys "
          "as the agent list; in a DAG run, to its folding tree; while it shows ↓ Kanban, focuses the existing ticket rows"),
    ("← / →", "Move by a character; with Ctrl or Alt, by a word (Alt+B and Alt+F too)"),
    ("Home / End, Ctrl+A / Ctrl+E", "Go to the start or the end of the line"),
    ("Backspace / Delete", "Delete a character, or a paste chip or an [Image #N] token whole; deleting a token "
                           "removes its image"),
    ("Ctrl+W, Alt+Backspace, Ctrl+Backspace", "Deletes the word before the caret (Ctrl+Backspace where the terminal reports it apart from Backspace)"),
    ("Ctrl+U / Ctrl+K", "Delete to the start or the end of the line; with a list or menu focused, Ctrl+K moves up instead"),
    ("Ctrl+_ / Ctrl+Y", "Undo or redo an edit in the composer (Ctrl+_ is what Ctrl+- and Ctrl+/ send on most terminals); "
                        "a run of typed characters is one edit"),
    ("Esc", "Closes the / or @ menu; in a subagent's session, goes back to main (in Vim INSERT the first Esc leaves INSERT); else interrupts a running turn, with a draft typed too, which stays in the "
            "composer (the activity row shows how long it has run, then interrupting…, and what you queued comes back "
            "to an empty composer unsent, or waits); cancels a rewind you picked; "
            "cancels an agent steer you picked and keeps what you typed; after an approval's tell row, "
            "sends nothing more and brings your draft back"),
    ("Esc Esc", "Between turns, with text, clears it and keeps it in this session's history; on an empty composer, "
                "lists your prompts to rewind to (/rewind does too)"),
    ("Esc (vim mode)", "With display.vim_mode on in Hermes' config, the composer starts in INSERT and Esc goes to "
                       "NORMAL and does nothing else; in NORMAL, . repeats the last completed local change and [n]. "
                       "overrides its count rather than multiplying it. Insert/change sessions complete on Escape and undo "
                       "as one transaction; put repeats its captured payload even after another yank. External paste/image "
                       "edits and oversized insertion sessions do not replace the saved change. Submit, clear, history/draft "
                       "replacement, masked transitions and Vim toggles reset it; motion, yank and undo do not. Repeat "
                       "is local to this composer, not a macro. In NORMAL, v enters character VISUAL; motions extend its inclusive atom "
                       "selection, d/c/y delete, change or yank, and v or Esc cancels (Esc drops a pending command first). "
                       "Visual j/k clamp to draft rows without history; counts before v or d/c/y do not scale the selection. "
                       "Visual delete/change dot repeats the selected atom length forward, with [n]. scaling that length. "
                       "In NORMAL, V enters VISUAL LINE over whole hard lines; v/V converts modes retaining endpoint columns, "
                       "and V again cancels line selection. Linewise d/c/y use a linewise register without a terminal separator; "
                       "put supplies it. Line delete/change dot repeats the selected hard-line count forward, with [n]. scaling that count. "
                       "NORMAL-only gv restores the last completed selection with exact anchor/head, type and direction; its count is ignored (vl Esc h 9999gv restores the original two atoms). Escape, toggle-out and yank save it. Text or paste/image metadata generation changes, undo/redo, submit, clear, history/draft replacement, masking and Vim toggles invalidate it, even when text becomes identical again; failed/no-op edits do not. Resize and navigation preserve it; absent/stale gv is a consumed no-op and gv inside VISUAL is unsupported. Space is not a visual leader; Enter sends unchanged text and Ctrl+V invalidates active and saved selection before attaching the clipboard image, never block visual. "
                       "In NORMAL, h l 0 ^ $ w W b B e E ge gE j k gg G move, f F t T and a character "
                       "find on the line and ; , repeat the find, i a I A o O insert, x X dd D C cc S s r, d c y "
                       "with a motion (operator j/k select logical hard lines, never wrapped rows or history; gg/G select "
                       "through the first/last hard line, or an absolute line with a count), iw aw, a quote object (i or a with double quote, single quote or backtick; "
                       "inner count 1 selects inside, count 2 or more includes the quotes, around includes quotes and "
                       "adjacent blanks without extra pairs; quote objects never cross a logical line; empty inner y keeps "
                       "the register and moves inside, d keeps register and caret, and c enters INSERT inside), or a bracket "
                       "object (i or a with (, ), [, ], {, }; closing aliases identical; inner and around count selects enclosing ancestor; "
                       "empty inner y keeps register and moves to interior, d keeps register and caret, and c enters INSERT at interior), p P, u and "
                       "Ctrl+R edit, a motion or edit count scales or repeats, and Esc "
                       "does what it does without vim mode, except that during a turn it takes two to interrupt on an "
                       "empty composer, and two clear a draft as between turns. "
                       "In NORMAL, Space is the leader: Space s opens sessions, Space b opens bots, Space w opens watches, Space d opens diff, "
                       "Space u opens rewind, Space y copies the last reply to the system clipboard, Space p folds the "
                       "plan, Space r or Space / searches history, Space m opens the model picker, Space Tab cycles the input mode, and Space t steps "
                       "reasoning effort. Space Enter submits or steers typed text, or sends the oldest eligible queued "
                       "prompt now on an empty composer; Space c interrupts a running turn, else clears the draft into "
                       "session history. Esc or an unmapped key cancels the leader; Ctrl+C, Ctrl+O, Ctrl+L and Ctrl+Z "
                       "cancel it and do what they always do. "
                       "In NORMAL, : opens the command line to run any registered / command without losing the draft "
                       "(Esc or Ctrl+C cancels; commands that would replace the draft or leave the session ask first). "
                       "A picker taking input also cancels pending leader and Vim commands; a session picker waiting "
                       "while you type leaves typing, leader shortcuts and Enter with the composer until ↑, ↓, Esc or "
                       "Ctrl+C or Ctrl+N / Ctrl+P takes the picker; Ctrl+J / Ctrl+K still edit a typed draft. "
                       "The info line says INSERT, NORMAL, VISUAL or VISUAL LINE, NORMAL · SPC while the leader is armed "
                       "(steady block), or REPLACE while r waits for one character (steady underline, CSI 4 SP q). "
                       "A non-character follower cancels r without editing or firing a mode shortcut; continuous R is unsupported"),
    ("Ctrl+V", "Attaches the clipboard image as an [Image #N] token at the caret; with no image, pastes the clipboard's text"),
    ("Ctrl+O", "Opens the whole transcript with every detail (thinking, tool output, whole diffs) at its end, or, "
               "while Hermes asks something, the whole question (it answers nothing); q leaves it"),
    ("Ctrl+L", "Redraws the screen"),
    ("Ctrl+Z", "Suspends the OMH TUI to the shell, as Ctrl+Z does in any terminal program (Hermes stops with it); "
               "fg brings it back"),
    ("Ctrl+C", "Clears the composer, else interrupts a running turn; a second press within 2 s exits, "
               "mid-turn too; a prompt held for its pasted image comes back to the composer"),
    ("Ctrl+D", "On an empty composer, exits; with text, deletes the character ahead"),
    ("↑ / ↓ or ← / → then Enter", "On an approval, highlight allow once, allow this session or (when Hermes "
                                  "offers it) always allow, and allow it, or the last row to deny and tell Hermes "
                                  "what to do instead; Enter alone allows once, and ↑ then Enter denies and stops "
                                  "the running turn"),
    ("d, n", "On an approval, deny and stop the running turn"),
    ("1 to 9", "On a clarify question's list, pick that choice, or the last number opens the field for your own "
               "answer; ↑ / ↓ then Enter picks too, and any other character starts your own answer"),
    ("Space", "On a clarify question that takes several choices, ticks or unticks the highlighted one; Enter sends "
              "the ticked ones, or the highlighted one when none is ticked, and a digit ticks its choice"),
    ("Esc, Ctrl+C", "On a question Hermes asked, decline it (an approval is denied and the running turn stops); "
                    "Ctrl+C first clears an answer being typed"),
    ("↑ / ↓, PageUp / PageDown, Enter, Esc", "In the /sessions, /rewind or /model list, move, take the highlighted "
                                             "row (switch to that session, put that prompt in the composer to send "
                                             "again, or switch this session to that model), or close it; typing "
                                             "filters the list"),
    ("Ctrl+E, Tab", "In /sessions or /resume on a shared gateway, Ctrl+E opens projects for an editable session. "
                    "Enter assigns or removes a project, Tab toggles moving the working folder too, Esc goes back."),
    ("Ctrl+R, Ctrl+D", "In /sessions, Ctrl+R edits the highlighted title (Enter renames, Esc cancels). Ctrl+D asks "
                       "on the row and a second Ctrl+D confirms deletion. If the row then offers to discard a lost "
                       "turn, a third Ctrl+D discards it and any queued inputs counted on the row, then deletes "
                       "the session without switching to it. Another picker key cancels a confirmation. Hermes' "
                       "refusals appear on the row. The current session is not deleted."),
    ("↑ / ↓, Enter, Esc, ←, q, Ctrl+C", "In the agent list, move, show the highlighted agent's session on the "
                                        "main screen (its log where Hermes cannot show it; on main, back to main's "
                                        "session), or go back; any other key does nothing there"),
    ("x, s", "In the agent list, on an agent: x twice interrupts it; s steers it with the next line you send "
             "(Esc cancels)"),
    ("↑ / ↓ or a click, d / ?, Enter, Esc", "In the /theme picker, preview a launch look (spectrum, violet, gold, graphite, sakura, moonlit, aurora, ember, kanagawa-wave, desktop-navy) on the logo, the card and the chrome, toggle full description (d or ?), keep it, or put the one in use back; /theme <look> keeps one at once"),
    ("Click", "On a row of the agent list, shows that agent's session as Enter does (on main, leaves the list "
              "and goes back to main's session)"),
    ("Enter, Esc", "In a subagent's session on the main screen, Enter sends what you typed to that agent (a steer "
                   "while it runs; after it ended, a turn that continues it where Hermes can); Esc goes back to "
                   "main; slash commands, ! lines and images stay in the composer"),
    ("← / →, q or Esc", "In an agent's log, show the agent before or after, or go back; the pager's keys scroll it"),
    ("Tab / n, Shift+Tab / p, Space / Enter, d", "In /dag, highlight the next or the previous box, fold or unfold "
                                                 "the highlighted one, or show or hide Node details; ↑ / ↓, "
                                                 "PageUp / PageDown, Ctrl+D / Ctrl+U, Ctrl+F / Ctrl+B and g / G scroll, "
                                                 "h opens Runs, q or Esc leaves"),
    ("1-5 or [ / ], Enter or →, Esc or ←, q, r", "In Places (Ctrl+S, /places), switch between Inbox, Signals, "
                                                 "Artifacts, Board and Bots, move with j / k or ↑ / ↓, open or "
                                                 "back out (l / h too), refresh, or close; m marks a live Inbox "
                                                 "run read, n starts a new empty chat, s stages a reference "
                                                 "without sending, p promotes a verified signal, d dismisses a "
                                                 "signal until it happens again, and u mutes its profile rule "
                                                 "or, on a Muted row, unmutes it (each asks y/Esc)"),
    ("↑ / ↓, Enter or →, ← or Esc or q, r", "On the bot board (/bots, /watches; Bots and Watches, Tab or 1 / 2; "
                                            "/ filters lists, n opens new-watch templates), move, open a profile's "
                                            "sessions or a session's last messages or watch details (l / h also "
                                            "drill in/out), go back (on the top list, close the board), or read it "
                                            "again now; it reads again every 5 s by itself"),
    ("a / f / x", "In Watch detail, open actions, draft a fix, or draft a run-once request; the board stays read-only"),
    ("↑ / ↓, Enter, y, Esc / q", "In watch actions, choose and select, confirm after the prompt appears, or go back"),
    ("e", "In a watch that needs action, prepare a worktree fix draft without creating a ticket"),
    ("↑ / ↓, a, Enter, Esc / q", "On focused Kanban rows, select a ticket, open actions beneath it, read details, "
                                 "or go back without changing the chat draft"),
    ("Tab / n, b, /, f, c, o, ?, r", "In /kanban, /kanban needs, or /kanban resume, cycle lenses, pin a board, "
                                    "search, filter by status, capture triage, open board/worker ops, show help, or refresh"),
    ("j / k, Space / b, g / G, q or Esc", "In a pager (/history, /logs, an agent's log, this list), "
                                          "move a line, a page (Ctrl+D / Ctrl+U half-page, Ctrl+F / Ctrl+B full-page), "
                                          "or to either end (g / gg top), or leave; flat pagers (diff, keys, /logs, "
                                          "bot-board detail) also support / line search and n / N (Esc clears search "
                                          "before closing)"),
    ("Drag, double click, triple click, wheel", "In a pager (/dag, Places and the bot board too), select text and "
                                                "copy it when you let go (without the rails), copy a word, copy a "
                                                "row, or scroll three lines; the footer says what the copy did"),
)

TITLE = "OMH TUI keys"
VIM_SUBTITLE = "Vim mode (press v for the overview, f for all keys)"
_COLUMN_GAP = 2
_MIN_TEXT_CELLS = 24  # under this the description goes on the rows below its keys

VIM_SHORTCUT_GROUPS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    ("Modes & pending", (
        ("Esc", "INSERT -> NORMAL; in NORMAL drops pending command or Space leader"),
        ("i, a, I, A, o, O", "Enter INSERT at/after cursor, line start/end, or new line below/above"),
        ("v, V, gv", "Character VISUAL, linewise VISUAL LINE, or restore last selection"),
        ("r <char>", "REPLACE one character (steady underline); non-char cancels, no R"),
        ("Pending (2di, f, g)", "Info line shows active count/operator/prefix before target"),
    )),
    ("Motions & text objects", (
        ("h/j/k/l, 0/^/$, gg/G", "Move by char/line (j/k clamp to draft), line edges, or ends"),
        ("w/W, b/B, e/E, ge/gE", "Move by word or WORD start/end"),
        ("f/F/t/T <c>, ; / ,", "Find/till char on line; repeat same or opposite direction"),
        ("iw/aw, i/a quote/bracket", "Inner/around word, quote (\" ' `), or balanced () [] {}"),
    )),
    ("Edit, repeat & undo", (
        ("d/c/y + motion, dd/D/C/cc/S/s/x/X", "Delete, change, or yank into local register"),
        ("p / P, .", "Put after/before; repeat last local change ([n]. overrides count)"),
        ("u, Ctrl+R", "Undo or redo edit (INSERT/change session is one undo step)"),
    )),
    ("Space leader (NORMAL)", (
        ("Space s, b, w, d, r / /", "Open sessions, bots, watches, git diff, or search history"),
        ("Space u, y", "Open /rewind picker, or copy last reply to system clipboard"),
        ("Space m, Tab", "Open /model picker, or cycle input mode (normal/accept all/plan)"),
        ("Space t, p", "Step reasoning effort, or fold/expand open plan"),
        ("Space Enter", "Send or steer typed text, or send oldest eligible queued prompt"),
        ("Space c", "Interrupt running turn, or clear draft into history"),
        ("Space Esc", "Cancel Space leader (Ctrl+C/O/L/Z also cancel and run)"),
    )),
    ("Send, focus & cancel", (
        (": command", "Open NORMAL command line to run any / command without losing the draft (Esc/Ctrl+C cancels)"),
        ("Enter", "Send or steer in any mode; Space is not a leader in VISUAL"),
        ("Esc Esc", "Between turns clears draft or opens /rewind; 2x Esc interrupts"),
        ("Pickers & menus", "Waiting session picker keeps Vim keys until ↑/↓/Ctrl+N/P/Esc"),
    )),
)

OVERVIEW_SUBTITLE = "Overview (press f for full reference)"

OVERVIEW_GROUPS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    ("Send, steer & queue", (
        ("Enter", "Send prompt; mid-turn steers typed text, or queues /, !, images, plan, or behind queue"),
        ("Ctrl+Enter, Ctrl+J", "Steer typed text or send oldest queued prompt now"),
        ("↑ (empty composer)", "Edit the oldest queued prompt in the composer"),
        ("\\+Enter, Alt/Shift+Enter", "New line (Ctrl+J too when no menu or list is focused)"),
    )),
    ("Modes, effort & plan", (
        ("Shift+Tab", "Cycle normal <-> plan; exits accept all (/yolo on enables)"),
        ("Ctrl+T", "Step reasoning effort (low, medium, high, xhigh, max)"),
        ("Ctrl+P", "Fold/expand plan (moves menu up when a menu is open)"),
        ("Esc, Esc Esc", "Close menu or interrupt turn; twice clears draft or rewinds"),
    )),
    ("Menus, pickers & focus", (
        ("/, @, Tab", "Commands, file refs, completion (Enter takes engaged row)"),
        ("↑ / ↓, Ctrl+N / Ctrl+P", "Move in open menu, list, picker, or prompt"),
        ("↓ / Ctrl+N (empty)", "Focus subagent list or DAG tree under the info line"),
        ("Ctrl+R, Ctrl+X, Ctrl+S", "Search history, all-profile sessions, or Places"),
    )),
    ("Editing & screen", (
        ("Ctrl+A/E, Ctrl+W, Ctrl+U/K", "Line start/end, delete word, kill to start/end (Ctrl+K moves up in menu)"),
        ("Ctrl+_ / Ctrl+Y, Ctrl+V", "Undo/redo edit; paste clipboard image or text"),
        ("Ctrl+O, Ctrl+L, Ctrl+Z", "Whole transcript/question, redraw screen, suspend TUI"),
        ("Ctrl+C, Ctrl+D", "Clear draft or interrupt (twice exits); Ctrl+D exits when empty"),
    )),
    ("Pagers & prompts", (
        ("j/k, Space/b, g/G, f, q", "Line, page (Ctrl+D/U/F/B), ends (g/gg), / search, overview/full, leave"),
        ("1-9, Space, d/n", "Pick choice, multi-select, deny approval (Vim: Space leader)"),
    )),
)


def _render_table(rows: tuple[tuple[str, str], ...], width: int, theme: Theme, column: int) -> list[Line]:
    beside = width - column >= _MIN_TEXT_CELLS
    indent = column if beside else _COLUMN_GAP
    lines: list[Line] = []
    for keys, does in rows:
        text = wrap_line((Span(does, theme.text),), max(width - indent, 1))
        if beside:
            lines.append((Span(keys, theme.user), Span(" " * (column - cell_width(keys))), *text[0]))
            text = text[1:]
        else:
            lines.extend(wrap_line((Span(keys, theme.user),), max(width, 1)))
        lines.extend((Span(" " * indent), *row) for row in text)
    return lines


def shortcut_lines(width: int, theme: Theme) -> list[Line]:
    """`SHORTCUTS` as pager rows at `width`: keys in a column, the description wrapped beside them.

    A terminal too narrow for both stacks them: the keys on one row, the
    description indented under them.
    """
    column = max(cell_width(keys) for keys, _does in SHORTCUTS) + _COLUMN_GAP
    lines: list[Line] = [(Span(TITLE, theme.heading),), ()]
    lines.extend(_render_table(SHORTCUTS, width, theme, column))
    return lines


def vim_shortcut_lines(width: int, theme: Theme) -> list[Line]:
    """Grouped Vim mode reference at `width`: modes, pending, motions, edits, and Space leader."""
    column = max(cell_width(keys) for _cat, rows in VIM_SHORTCUT_GROUPS for keys, _does in rows) + _COLUMN_GAP
    lines: list[Line] = list(wrap_line((Span(f"{TITLE} — {VIM_SUBTITLE}", theme.heading),), max(width, 1)))
    for category, rows in VIM_SHORTCUT_GROUPS:
        lines.append(())
        lines.extend(wrap_line((Span(category, theme.heading),), max(width, 1)))
        lines.extend(_render_table(rows, width, theme, column))
    return lines


def shortcut_overview_lines(width: int, theme: Theme) -> list[Line]:
    """Grouped overview of `SHORTCUTS` at `width`: category headings and essentials, <=40 rows at 80x24."""
    column = max(cell_width(keys) for _cat, rows in OVERVIEW_GROUPS for keys, _does in rows) + _COLUMN_GAP
    lines: list[Line] = list(wrap_line((Span(f"{TITLE} — {OVERVIEW_SUBTITLE}", theme.heading),), max(width, 1)))
    for category, rows in OVERVIEW_GROUPS:
        lines.append(())
        lines.extend(wrap_line((Span(category, theme.heading),), max(width, 1)))
        lines.extend(_render_table(rows, width, theme, column))
    return lines


class KeysPager(Pager):
    """Pager for `?` and `/keys`: starts on the grouped overview; `f` toggles the full reference, `v` Vim help."""

    def __init__(self, cols: int, theme: Theme, *, full: bool = False, vim: bool = False) -> None:
        self._cols = cols
        self._theme = theme
        self.full = full and not vim
        self.vim = vim
        super().__init__(title=self._title(), lines=self._build_lines(cols))

    def _title(self) -> str:
        if self.vim:
            return "keys (vim)"
        return "keys (full)" if self.full else "keys (overview)"

    def _build_lines(self, cols: int) -> list[Line]:
        if self.vim:
            return vim_shortcut_lines(cols, self._theme)
        return shortcut_lines(cols, self._theme) if self.full else shortcut_overview_lines(cols, self._theme)

    def handle_key(self, event: Key | Paste, rows: int) -> bool:
        if self.search_active:
            return super().handle_key(event, rows)
        plain = isinstance(event, Key) and event.name == CHAR and not event.ctrl and not event.alt
        if plain and event.char in ("f", "v"):
            if event.char == "v":
                self.vim = not self.vim
            else:  # f from Vim help goes to the full reference
                self.full = True if self.vim else not self.full
                self.vim = False
            self.title = self._title()
            self.lines = self._build_lines(self._cols)
            self.top = 0
            self.invalidate()
            return True
        return super().handle_key(event, rows)

    def frame(self, cols: int, rows: int, theme: Theme, ground: str | None = None) -> str:
        if cols != self._cols:
            self._cols = cols
            self.lines = self._build_lines(cols)
            self.invalidate()
        return super().frame(cols, rows, theme, ground)

    def footer(self, position: str, theme: Theme) -> list[Line]:
        if self.vim:
            toggle = "v keys · f full"
        else:
            toggle = ("f overview" if self.full else "f full") + " · v vim"
        return [(Span(f" {WAY_OUT} · {self.title} · {position} · {toggle} · {FOOTER_KEYS} ", theme.status),)]
