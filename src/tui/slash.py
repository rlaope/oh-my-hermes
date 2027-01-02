"""Slash commands in the OMH TUI: which ones the TUI runs, and which belong elsewhere.

Hermes' Ink app runs about sixty slash commands itself and sends the rest to
the gateway. The gateway's `slash.exec` already answers most of them on its
own, and the TUI's gateway child answers the ones a shared gateway's
`slash.exec` refuses but serves through a verb of its own (`/compress`,
`/undo`, `/stop`, ...: `attach/gateway_attach.py` SLASH_VERBS), so the OMH
TUI only has to own five kinds:

- `local`: commands about this terminal (help, quit, history, theme, the
  clock times on the done lines, the OMH model picker), the ones whose
  screen is the TUI's own (attaching an image, the session and model
  pickers, the plan as `/todos`), `/export`, which
  says what Hermes exports before it runs, and `/reload-skills`, which has
  to reach the gateway itself: `slash.exec` runs commands in a separate
  per-session worker, so a rescan there would leave the gateway's skill
  commands as they were. The TUI handles them, calling the gateway method
  underneath where there is one. `/gateway restart` runs Hermes' own
  `hermes gateway restart` once the person confirms, then reattaches
  (`gateway_restart.py`); `/gateway` with anything else goes to Hermes as
  typed, where it is Hermes' alias of `/platforms`.
- `hermes`: commands whose surface is Ink-only (voice, the pet, the billing
  flows, overlays) or that would make the TUI persist raw prompts (`/save`,
  `/prompt`). The TUI names the Hermes door instead of half-supporting them.
- `dropped`: Ink display preferences and debug widgets that mean nothing here.
- `renamed`: Claude Code's name for a command Hermes has under another
  (`/cost` is `/usage`, `/compact` is `/compress`); it runs Hermes' command
  under the name typed.
- `classic`: Hermes commands that only its classic CLI runs (`hermes --cli`):
  Hermes' shared gateway refuses them in a TUI session, with a pointer of
  its own. They still go to Hermes as typed, so that pointer is what the
  person reads, but completion and /help leave them out.

`/yolo` and `/reasoning <level>` are `local` too, though they are Hermes'
commands: `slash.exec` runs them in its separate per-session worker, and
Hermes mirrors neither to the live agent, so `/reasoning high` would say it
set the effort and change nothing, and `/yolo` would say approvals are off
while they stayed on (and leave a flag a later resume turns them off by).
Hermes' own clients send both as `config.set`; the TUI sends them through the
paths Ctrl+T and Shift+Tab use (`/reasoning` with anything but a level still
goes to Hermes as typed).

Everything else goes to `slash.exec`, and a 4018 refusal from it falls back to
`command.dispatch`, the order Ink uses. That includes `/plan`, which plan mode
relies on: a prompt typed in plan mode goes out as `/plan <text>`
(`plan_invocation`), so `/plan` must never be routed to `hermes` or `dropped`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
import re

from ..plugin_bundle.omh.workflow_commands import expand_workflow_command
from .fuzzy import subsequence_score
from .gateway_contract import REASONING_LEVELS
from .style import Span, Style

LOCAL = "local"
HERMES = "hermes"
DROPPED = "dropped"
RENAMED = "renamed"
CLASSIC = "classic"

HERMES_DOOR = "hermes --tui"
PLAN_COMMAND = "plan"  # Hermes' one-turn plan prompt; the TUI's plan mode sends every prompt through it
# Hermes' /retry and /undo take the last turn(s) back themselves before they answer: /retry with that prompt to send
# again, /undo with it to edit (a `prefill`).
TURN_BACK_COMMANDS = frozenset({"retry", "undo"})


@dataclass(frozen=True)
class SlashCommand:
    name: str
    route: str
    summary: str
    aliases: tuple[str, ...] = ()
    target: str = ""  # RENAMED: the Hermes command it runs
    # Whether the transcript echoes it as `> /name arg`. A command whose own row says what it did (the steer, or
    # the prompt it sends) is not echoed: the echo would say it twice.
    echo: bool = True
    # Whether it is echoed when typed bare. A bare command that only opens a picker or a pager, or only repaints,
    # prints nothing to attribute, so its echo would stand alone in scrollback as if it were a prompt; bare /model's
    # pick is echoed as the command it runs.
    echo_bare: bool = True
    # The aliases the `/` menu offers under their own name, when what is typed starts one and is not in `name`:
    # `/resume`, the name the launch card and the last-session line give /sessions. The rest still run, and are
    # drawn as known, but get no row, so no alias ever displaces a command's own name.
    menu_aliases: tuple[str, ...] = ()


COMMANDS: tuple[SlashCommand, ...] = (
    # The terminal's own commands.
    SlashCommand("help", LOCAL, "Show commands"),
    SlashCommand("keys", LOCAL, "List every key (also ? on an empty composer)", echo_bare=False),
    SlashCommand("whats-new", LOCAL, "Show what changed in this version of OMH (also said once after an update)",
                 ("whatsnew",)),
    SlashCommand("quit", LOCAL, "Leave the OMH TUI", ("exit",)),
    SlashCommand("antigravity", LOCAL, "Switch to Google's agent [name]; Alt+G keeps the draft; accounts lists names; context quotes messages"),
    SlashCommand("new", LOCAL, "Start a new session", ("clear", "reset")),
    SlashCommand("sessions", LOCAL, "Browse local profiles' sessions (an id or exact title asks the gateway to switch)",
                 ("switch", "session", "resume"), echo_bare=False, menu_aliases=("resume",)),
    SlashCommand("redraw", LOCAL, "Repaint the screen", echo_bare=False),
    SlashCommand("history", LOCAL, "Page through this session's transcript", echo_bare=False),
    SlashCommand("rewind", LOCAL, "Go back to an earlier prompt, edit it, and send it again (also Esc Esc)",
                 echo_bare=False),
    SlashCommand("todos", LOCAL, "Show this session's whole plan"),
    SlashCommand("model", LOCAL, "Switch this session's model (a picker, or /model <name> [--provider <slug>])",
                 echo_bare=False),
    SlashCommand("export", LOCAL,
                 "Hermes' profile archive, not this transcript (`hermes profile export` on a shared gateway)"),
    SlashCommand("details", LOCAL, "Show or hide thinking and tool details", ("detail",)),
    SlashCommand("persistent", LOCAL, "Keep working across plans (start, background, status, pause, resume, stop)",
                 ("ulw-loop",)),
    SlashCommand("queue", LOCAL,
                 "Show what waits; for inputs Hermes holds after a restart: /queue cancel N, /queue discard N", ("q",)),
    SlashCommand("steer", LOCAL, "Add a message to the running turn (/steer <text>; Ctrl+Enter where it is a key)",
                 ("s",), echo=False),
    SlashCommand("effort", LOCAL, "Set this session's reasoning effort (/effort <level>; Ctrl+T steps through it)"),
    SlashCommand("reasoning", LOCAL,
                 "Hermes' /reasoning: a level sets this session's effort as /effort does; anything else goes to Hermes"),
    SlashCommand("yolo", LOCAL,
                 "Turn this session's approval prompts off or back on (/yolo [on|off]; asks to confirm)"),
    SlashCommand("logs", LOCAL, "Show the gateway's recent stderr (kept in memory only)", echo_bare=False),
    SlashCommand("diff", LOCAL, "Show unstaged or staged Git diff in a pager", echo_bare=False),
    SlashCommand("dag", LOCAL, "Run /dag <task> in stages with verification, or open the graph with /dag",
                 echo_bare=False),
    SlashCommand("bots", LOCAL, "Watch this machine's Hermes profiles, gateways and sessions, read-only",
                 echo_bare=False),
    SlashCommand("places", LOCAL, "Open Places (optionally name Inbox, Signals, Artifacts, Board or Bots)", echo_bare=False),
    SlashCommand("inbox", LOCAL, "Open cron runs in Places", echo_bare=False),
    SlashCommand("signals", LOCAL, "Open Signals in Places", echo_bare=False),
    SlashCommand("artifacts", LOCAL, "Open Artifacts in Places", echo_bare=False),
    SlashCommand("watches", LOCAL, "Inspect cron watches and health or open controls (/watches new, /watches act PROFILE:JOB_ID)", echo_bare=False),
    SlashCommand("kanban", LOCAL, "Browse Kanban tickets and Needs You (/kanban needs)", echo_bare=False),
    SlashCommand("gateway", LOCAL, "Restart Hermes' gateway and reattach to this session (/gateway restart)"),
    SlashCommand("copy", LOCAL, "Copy the last reply to the clipboard"),
    SlashCommand("image", LOCAL, "Attach an image file to the next message (/image <path>)"),
    SlashCommand("paste", LOCAL, "Attach the clipboard image to the next message (also Ctrl+V)"),
    SlashCommand("theme", LOCAL, "Pick the launch look (a picker), or /theme <look|palette|auto|light|dark>",
                 echo_bare=False),
    SlashCommand("wallpaper", LOCAL,
                 "Turn the look's background colour and its moving scene on or off (/wallpaper on|off)"),
    SlashCommand("timestamps", LOCAL,
                 "Show each turn's clock times on its done line for this run (/timestamps on|off|status)",
                 ("ts",)),
    SlashCommand("omh-model", LOCAL, "Pick OMH model chains"),
    SlashCommand("topup", LOCAL, "Nous credit balance and the top-up link (Hermes' /topup)"),
    SlashCommand("reload-skills", LOCAL, "Re-scan Hermes' skills, so one installed since the start runs as /<name>",
                 ("reload_skills",)),
    # Keep /sessions and /details first on their existing short prefixes.
    SlashCommand("workspace", LOCAL, "Paired work · live, skills, hooks, memory or todos"),
    SlashCommand("sync", LOCAL, "Inspect paired sharing · preview, refresh, pause, resume or off"),
    SlashCommand("defaults", LOCAL, "Per-agent preferences and the bare omh launch choice"),
    # Claude Code's names for Hermes' commands.
    SlashCommand("cost", RENAMED, "Token usage and rate limits (Hermes' /usage)", target="usage"),
    SlashCommand("permissions", RENAMED, "Show or set the persistent approval mode (Hermes' /approvals)", target="approvals"),
    SlashCommand("compact", RENAMED,
                 "Compress this session's context: [here [N] | <focus> | --preview] (Hermes' /compress)",
                 target="compress"),
    # Surfaces that only Hermes' own terminal has.
    SlashCommand("update", HERMES, "Update Hermes"),
    SlashCommand("voice", HERMES, "Voice mode"),
    SlashCommand("wake", HERMES, "Wake word listener"),
    SlashCommand("pet", HERMES, "Animated pet"),
    SlashCommand("browser", HERMES, "Agent browser"),
    SlashCommand("journey", HERMES, "Learning timeline", ("learning", "memory-graph")),
    SlashCommand("replay", HERMES, "Replay a spawn tree"),
    SlashCommand("replay-diff", HERMES, "Diff two spawn trees"),
    SlashCommand("agents", HERMES, "Use /agents <task> to coordinate workers. Bare /agents opens in Hermes.", ("tasks",)),
    SlashCommand("subscription", HERMES, "Change plan", ("upgrade",)),
    SlashCommand("setup", HERMES, "Run Hermes setup"),
    SlashCommand("skin", HERMES, "Hermes skin (the OMH TUI uses /theme)"),
    SlashCommand("save", HERMES, "Export the transcript to a file"),
    SlashCommand("prompt", HERMES, "Compose in $EDITOR", ("compose",)),
    SlashCommand("terminal-setup", HERMES, "Write IDE keybindings"),
    # Ink display preferences and debug widgets.
    SlashCommand("mouse", DROPPED, "Mouse tracking", ("scroll",)),
    SlashCommand("density", DROPPED, "Compact display"),
    SlashCommand("focus", DROPPED, "Focus view"),
    SlashCommand("statusbar", DROPPED, "Status bar position", ("sb",)),
    SlashCommand("indicator", DROPPED, "Busy indicator style"),
    SlashCommand("battery", DROPPED, "Battery indicator"),
    SlashCommand("fortune", DROPPED, "Fortune text"),
    SlashCommand("weather", DROPPED, "Weather widget"),
    SlashCommand("widgets-reload", DROPPED, "Rescan Hermes widgets"),
    SlashCommand("heapdump", DROPPED, "V8 heap snapshot"),
    SlashCommand("theme-info", DROPPED, "Ink theme diagnostics"),
    SlashCommand("mem", DROPPED, "Ink heap numbers"),
    SlashCommand("dialog-test", DROPPED, "Demo widget"),
    SlashCommand("grid-test", DROPPED, "Demo widget"),
    SlashCommand("ticker", DROPPED, "Demo widget"),
    # What only Hermes' classic CLI runs (`gateway/session_commands.py` REFUSAL_HINTS names the way to each).
    SlashCommand("handoff", CLASSIC, "Hand the session to a messaging platform"),
    SlashCommand("worktree", CLASSIC, "Start in a fresh git worktree"),
    SlashCommand("snapshot", CLASSIC, "Back up or restore Hermes' state", ("snap",)),
    SlashCommand("import", CLASSIC, "Import a profile archive"),
    SlashCommand("hatch", CLASSIC, "Generate a pet", ("generate-pet",)),
    SlashCommand("palette", CLASSIC, "Command palette"),
)

# Bare /agents still belongs to Hermes. Its task form is available in this composer.
MENU_COMMANDS = tuple(c for c in COMMANDS if c.route in (LOCAL, RENAMED) or c.name == "agents")
_WORKFLOW_SKILLS = frozenset({"dag-ulw", "ulw-work", "ulw-loop"})

_BY_NAME: dict[str, SlashCommand] = {}
for _command in COMMANDS:
    for _name in (_command.name, *_command.aliases):
        _BY_NAME[_name] = _command


@dataclass(frozen=True)
class SlashInvocation:
    """One slash command: `name` as typed (no slash), the rest as `arg`.

    `for_plan_mode` says the TUI wrote the command around a prompt the person
    typed in plan mode, instead of the person typing the command. `rewind` is
    the rewind the person had picked when they sent it (the app's `Rewind`), or None: a
    prompt it sends goes in place of the picked one while that very rewind is
    still picked. It is matched by identity, so it takes no part in `==` or
    `hash()`. `images` are the images typed with the command, which the
    prompt it sends goes with; nor do they take part.
    """

    name: str
    arg: str
    command: SlashCommand | None
    for_plan_mode: bool = False
    rewind: object | None = field(default=None, compare=False)
    images: tuple[object, ...] = field(default=(), compare=False)  # the app's images a prompt it sends goes with
    from_colon: bool = field(default=False, compare=False)
    approved_draft: tuple[str, int, object] | None = field(default=None, compare=False)

    # Keep the typed name for the echo, history and queue. Only the two gateway calls need the skill ID.
    workflow: str = ""

    @property
    def persistent(self) -> bool:
        return self.command is not None and self.command.name == "persistent"

    @property
    def workspace_view(self) -> bool:
        """Looking at the paired dashboard is not a new objective or a pause request."""
        if not self.command or self.command.name != 'workspace':
            return False
        from .agent_runtime import LIVE_PAGES

        return not self.arg or self.arg.partition(' ')[0] in (*LIVE_PAGES, 'live', 'hooks', 'skills') or self.arg in ('todos', 'memory')

    @property
    def text(self) -> str:
        """The command as `slash.exec` takes it: no leading slash."""
        return f"{self.name} {self.arg}".rstrip()

    @property
    def typed(self) -> str:
        """What the person typed: the command line, or only the prompt when plan mode wrote the command."""
        return self.arg if self.for_plan_mode else f"/{self.text}"

    @property
    def shown(self) -> str:
        """What the transcript shows for a prompt the command sends when Hermes names no display text.

        The command itself when plan mode wrote it; "" for a typed command,
        which keeps showing the prompt Hermes built.
        """
        return f"/{self.text}" if self.for_plan_mode else ""


def parse_slash(text: str) -> SlashInvocation | None:
    """The invocation in `text`, or None when it is not a slash command.

    Only a leading `/` followed by a command name counts; `/` alone, `//x`,
    and a path like `/usr/bin` with a slash inside the name are ordinary text.
    The TUI's own commands and their aliases resolve whatever their case, as
    Hermes resolves its own (`/Rewind` is `/rewind`); `name` keeps the
    spelling typed, for the echo and for what goes to Hermes.
    """
    stripped = text.strip()
    if not stripped.startswith("/") or stripped.startswith("//"):
        return None
    head, _, arg = stripped[1:].partition(" ")
    if match := re.match(r"^/(dag|agents|persistent|ulw-loop)(?=\s|$)", stripped, re.I):
        # Keep tabs aligned with the shared grammar. Never turn the next line of a pasted
        # command list into consent to start a workflow by folding it into an argument.
        head = match[1]
        tail = stripped[match.end():]
        arg = tail if re.match(r"[ \t]+\S", tail) else ""
    if not head or "/" in head:
        return None
    if head.lower() in ("dag", "agents") and arg:
        expanded = expand_workflow_command(stripped)
        if expanded != stripped:
            return SlashInvocation(head, arg.strip(), None, workflow=expanded[1:].split(maxsplit=1)[0])
    return SlashInvocation(head, arg.strip(), _BY_NAME.get(head.lower()))


# The commands that run at once while a turn runs. Every other one (a skill's, Hermes' own, one Hermes adds later)
# waits in the TUI's queue for the turn's end and runs then, in order, as a queued prompt goes (`App._run_slash`).
# Closed: each name is here for the reason beside it, measured from what the command does.
RUNS_DURING_TURN = frozenset({
    "antigravity",  # refuse immediately while busy; a change of input owner must never be queued
    "sync",  # pausing or retiring a grant must not wait for a model response
    "persistent",  # pause, stop or inspect immediately, even during a turn
    "stop",  # Hermes' /stop: interrupts the running turn, which is what it is for
    "steer",  # puts text into the running turn (Ctrl+Enter's command)
    "queue",  # lists what waits and can cancel one of Hermes' pending inputs
    "btw",  # Hermes' side question over a snapshot of the conversation (`prompt.btw`): its history stays untouched
    "bg",  # Hermes' background prompt, run in a session of its own (`prompt.background`), not this one
    "help",  # prints the command list
    "keys",  # opens the key list in the pager
    "whats-new",  # prints this version's What's new
    "redraw",  # repaints this terminal
    "history",  # pages through this transcript, in memory
    "todos",  # prints the plan the panel already shows
    "details",  # shows or hides thinking and tool detail on the screen
    "logs",  # pages through the gateway's stderr, kept in memory
    "diff",  # pages through the active session workspace's read-only Git diff
    "dag",  # pages through the delegation graph the HUD already read
    "places", "inbox", "signals", "artifacts",  # read-only navigation
    "bots",  # the read-only bot board
    "watches",  # the read-only watches tab, or the watch-action strip, whose Hermes cron calls never touch the turn
    "kanban",  # the Kanban strip under the composer; a ticket write goes to Hermes' board, never into the turn
    "copy",  # copies the last reply to the clipboard
    "theme",  # this terminal's look
    "wallpaper",  # this terminal's background and scene
    "timestamps",  # whether a done line says its clock times, as its turn ends (the running one's too); this run only
    "image",  # attaches an image to the draft, as a paste does during a turn; the turn gets nothing
    "paste",  # attaches the clipboard image to the draft, as Ctrl+V does
    "gateway",  # `/gateway restart` asks first, and Hermes' restart lets running turns, this one too, finish first
    "quit",  # leaves the TUI, as Ctrl+C twice does during a turn: waiting would keep the person in it
    "yolo",  # Shift+Tab's per-session approvals switch, typed: one `config.set`, which never starts or alters the turn
    "effort",  # Ctrl+T's per-session reasoning effort, typed: one `config.set`, which never starts or alters the turn
    # Claude Code runs these at once mid-turn (measured on 2.1.332); Hermes' `slash.exec` answers them beside the turn
    "usage",  # tokens, cost and rate limits (`/cost` is renamed to it): a read
    "status",  # session, model and gateway status: a read
})
# `/model` runs at once too, in the forms `model_runs_during_turn` names (below).
# `/reasoning` runs at once only with a level, which sets the effort as `/effort` does (`App._reasoning_command`); bare,
# or with anything else (`hide`, `show`, `--global`, ...), it is Hermes' own `/reasoning` and waits as Hermes' commands do.
REASONING = "reasoning"


def runs_during_turn(invocation: SlashInvocation) -> bool:
    """Whether `invocation` runs at once while a turn runs (`RUNS_DURING_TURN`), instead of waiting for its end.

    A command only Hermes' own terminal or its classic CLI runs, or one
    dropped here, runs at once too: all it does is print a notice saying so
    (Hermes' own pointer, for a classic one). An alias goes by the
    command it names; a name the TUI does not know is Hermes' and queues
    unless the list names it. `/reasoning` runs at once only with a level.
    """
    if invocation.workflow:
        return False  # a skill turn, even if the bare command opens a local view
    command = invocation.command
    if command is not None and command.route in (HERMES, DROPPED, CLASSIC):
        return True
    if command is not None and command.route == RENAMED and command.target:  # `/cost` goes as `/usage` does
        return runs_during_turn(SlashInvocation(command.target, invocation.arg, _BY_NAME.get(command.target)))
    name = command.name if command is not None else invocation.name.lower()
    if name == REASONING:
        return invocation.arg.strip().lower() in REASONING_LEVELS
    if name == MODEL:
        return model_runs_during_turn(invocation.arg)
    return name in RUNS_DURING_TURN


# `/model` bare (the picker), with `--refresh`, or naming a model (`config.set model`, which Hermes holds for the next
# turn while one runs): at once, as Claude Code's `/model` is. Any other form (`--global`, `--once`, `--provider <slug>`
# alone, `<model> --refresh`) is Hermes' own `/model` as typed, which its `slash.exec` refuses while the session runs:
# that form waits for the turn.
MODEL = "model"
# `/model --refresh` as Hermes' own TUI reads it: the picker, over a list Hermes asks the providers for again.
MODEL_REFRESH_ARG = "--refresh"


def model_runs_during_turn(arg: str) -> bool:
    """Whether `/model <arg>` runs at once during a turn: bare or `--refresh` (the picker) or a switch `config.set
    model` sends (`typed_switch_value`). The same three forms `App._model` handles itself; every other form goes to
    Hermes' `slash.exec`, which refuses `/model` while a turn runs."""
    # Deferred: model_picker imports session_picker, which reaches back to this module.
    from .model_picker import typed_switch_value

    stripped = arg.strip()
    return not stripped or stripped == MODEL_REFRESH_ARG or bool(typed_switch_value(stripped))


def plan_invocation(text: str) -> SlashInvocation:
    """`/plan <text>` for a prompt typed in plan mode, routed as a typed `/plan` is; the transcript shows the command."""
    return SlashInvocation(PLAN_COMMAND, text.strip(), _BY_NAME.get(PLAN_COMMAND), for_plan_mode=True)


def hermes_notice(command: SlashCommand) -> str:
    """The notice for a command that only Hermes' own terminal runs."""
    return f"/{command.name} runs in Hermes' own terminal: `{HERMES_DOOR}`."


# What a dropped command's notice adds, where the OMH TUI has something near it.
DROPPED_POINTERS = {
    "statusbar": " The info line under the composer always shows; `display.show_cost: true` in Hermes' config.yaml "
                 "adds the session's cost to it when Hermes reports one.",
}


def dropped_notice(command: SlashCommand) -> str:
    pointer = DROPPED_POINTERS.get(command.name, "")
    return f"/{command.name} is an Ink display setting; the OMH TUI has no equivalent.{pointer}"


@dataclass(frozen=True)
class Completion:
    name: str
    summary: str


def _offered_name(command: SlashCommand, key: str) -> str:
    """The name the menu offers `command` under for the lowercased `key`: its own, unless `key` is not in it and
    starts one of its `menu_aliases`, so `/res` and `/resu` offer `/resume` (which runs /sessions) among the names
    that start with what is typed."""
    if key in command.name:
        return command.name
    return next((alias for alias in command.menu_aliases if alias.startswith(key)), command.name)


def completions(prefix: str, catalog_pairs: Iterable[tuple[str, str]] = ()) -> list[Completion]:
    """Commands starting with `prefix` (no slash), then the ones that only contain it.

    In each group the TUI's own come first, then the gateway catalog, so
    `/uml` still finds `omh-codebase-uml` after every name that starts with
    it. A TUI command whose name does not match is offered under a menu
    alias that what is typed starts (`_offered_name`), after the TUI's own
    names that start with it and before the catalog's: `/res` offers
    `/resume` first. The alias completes to itself and runs as typed.
    Catalog entries the TUI routes to Hermes or drops are left out, so the
    menu only offers what will run here. Case is ignored, as a typed name's
    is.
    """
    key = prefix.lower()
    own = MENU_COMMANDS
    named = [Completion(_offered_name(command, key), command.summary) for command in own]
    aliased = [completion for completion, command in zip(named, own) if completion.name != command.name]
    local = [completion for completion in named if completion not in aliased] + aliased
    seen = {completion.name for completion in local}
    gateway: list[Completion] = []
    for raw_name, summary in catalog_pairs:
        name = raw_name.lstrip("/")
        # Keep an old spelling discoverable once someone starts typing it explicitly.
        if name.lower() in _WORKFLOW_SKILLS and not (key.startswith(("dag-", "ulw-w")) and name.lower().startswith(key)):
            continue
        if name.lower() in seen or name.lower() in _BY_NAME:
            continue
        seen.add(name.lower())
        gateway.append(Completion(name, summary))
    offered = local + gateway
    leading = [completion for completion in offered if completion.name.lower().startswith(key)]
    if key == "a":
        # Keep the one-key approvals shortcut ahead of the new local entries.
        # Typing /ag is specific enough to prefer Agents.
        leading.sort(key=lambda row: row.name in ("agents", "antigravity", "artifacts"))
    inner = [
        completion for completion in offered if key in completion.name.lower() and not completion.name.lower().startswith(key)
    ]
    near = {completion.name for completion in leading + inner}
    scattered = [
        (score, completion)
        for completion in offered
        if completion.name not in near and (score := subsequence_score(key, completion.name)) is not None
    ]
    scattered.sort(key=lambda item: (-item[0], item[1].name))
    return leading + inner + [completion for _, completion in scattered]


def skill_completions(prefix: str, catalog_pairs: Iterable[tuple[str, str]], skills: frozenset[str]) -> list[Completion]:
    """The catalog's skills (`skills`, `catalog_skill_names`) whose name starts with `prefix`, then the ones that
    only contain it; what a mid-line `/name` offers.

    A `/skill` after other text names a skill for that message, as in Claude
    Code; a built-in command means something only at the line's start, so
    none is offered here, the TUI's own or Hermes'. No scattered matches:
    a path word like `/opt` offers nothing unless a skill's name holds it.
    """
    key = prefix.lower()
    offered = [
        Completion(name.lstrip("/"), summary)
        for name, summary in catalog_pairs
        if name.lstrip("/").lower() in skills and name.lstrip("/").lower() not in _BY_NAME
    ]
    leading = [completion for completion in offered if completion.name.lower().startswith(key)]
    inner = [completion for completion in offered if key in completion.name.lower() and completion not in leading]
    return leading + inner


# A `/name` token: whitespace or the line's edge on both sides, so a path (`/Users/x`) or `a/b` is none.
_SLASH_TOKEN = re.compile(r"(?<!\S)/([A-Za-z0-9][\w.:-]*)(?!\S)")


def slash_token_at(text: str, caret: int) -> tuple[int, int, str] | None:
    """(start, end, typed) of the `/name` being typed at `caret`, the one the `/` menu completes, or None.

    Its `/` is at the input's start or right after whitespace (a newline too), and nothing between it and the caret
    is whitespace or another `/`: `asdf /as` types `as`, a bare `/` after a space types "", and `./x`, `a/b`,
    `~/x`, `http://x`, `//` and `/usr/bin` are no token. `typed` runs from the `/` to the caret, as Claude Code
    filters; `end` is where the word under the caret ends, so a pick replaces the whole token and keeps the text on
    both sides.
    """
    start = caret
    while start > 0 and not text[start - 1].isspace():
        start -= 1
    word = text[start:caret]
    if not word.startswith("/") or "/" in word[1:]:
        return None
    end = caret
    while end < len(text) and not text[end].isspace():
        end += 1
    if "/" in text[caret:end]:
        return None
    return start, end, word[1:]


def known_names(catalog_pairs: Iterable[tuple[str, str]] = ()) -> frozenset[str]:
    """Every name a typed `/name` resolves to here: what completion offers, the TUI's commands (their aliases too)
    and the catalog's.

    Lowercased: a typed name is matched whatever its case, as Hermes matches
    its commands and skills (`slash.exec` lowercases the name before it routes).
    """
    aliases = {alias for command in COMMANDS if command.route in (LOCAL, RENAMED) for alias in command.aliases}
    pairs = tuple(catalog_pairs)
    legacy = {name.lstrip("/").lower() for name, _ in pairs} & _WORKFLOW_SKILLS
    return frozenset(completion.name.lower() for completion in completions("", pairs)) | aliases | legacy


def slash_token_ranges(text: str, known: frozenset[str]) -> list[tuple[int, int]]:
    """(start, end) of each `/name` token in `text` whose name, lowercased, is in `known`; an unknown `/foo` and a path
    are none."""
    return [(found.start(), found.end()) for found in _SLASH_TOKEN.finditer(text) if found.group(1).lower() in known]


def slash_spans(
    text: str, known: frozenset[str], style: Style, token_style: Style, ranges: list[tuple[int, int]] | None = None
) -> tuple[Span, ...]:
    """`text` in `style`, each `/name` token whose name is in `known` (`slash_token_ranges`, or the `ranges` given) in
    `token_style`."""
    spans: list[Span] = []
    at = 0
    for start, end in slash_token_ranges(text, known) if ranges is None else ranges:
        spans += [Span(text[at:start], style), Span(text[start:end], token_style)]
        at = end
    spans.append(Span(text[at:], style))
    return tuple(span for span in spans if span.text)


def catalog_pairs(catalog: Mapping[str, object]) -> list[tuple[str, str]]:
    """The `(name, summary)` pairs out of a `commands.catalog` result; malformed rows are skipped."""
    pairs = catalog.get("pairs")
    if not isinstance(pairs, list):
        return []
    return [
        (pair[0], pair[1])
        for pair in pairs
        if isinstance(pair, (list, tuple)) and len(pair) == 2 and all(isinstance(part, str) for part in pair)
    ]


def catalog_skill_names(catalog: Mapping[str, object]) -> frozenset[str]:
    """The lowercased names of the skills in a `commands.catalog` result: the pairs no category lists.

    Hermes adds a skill to `pairs` alone and every command, quick command
    and plugin command to a category too (`tui_gateway/command_discovery.py`),
    so a name outside every category is a skill.
    """
    categories = catalog.get("categories")
    listed = {
        name.lstrip("/").lower()
        for category in (categories if isinstance(categories, list) else [])
        if isinstance(category, dict)
        for name, _summary in catalog_pairs(category)
    }
    names = {name.lstrip("/").lower() for name, _summary in catalog_pairs(catalog)}
    return frozenset(names - listed)


def catalog_categories(catalog: Mapping[str, object]) -> list[tuple[str, list[str]]]:
    """`(category, command names)` out of a `commands.catalog` result, for `/help`.

    Hermes leaves skills out of its categories (`skill_count` counts them).
    A command the TUI runs itself, routes to Hermes' terminal or drops is left
    out as completion leaves it out, and a category left with none is dropped.
    """
    categories = catalog.get("categories")
    rows: list[tuple[str, list[str]]] = []
    for category in categories if isinstance(categories, list) else []:
        name = category.get("name") if isinstance(category, dict) else None
        if not isinstance(name, str):
            continue
        names = [
            pair_name
            for pair_name, _summary in catalog_pairs(category)
            if pair_name.lstrip("/").lower() not in _BY_NAME
        ]
        if names:
            rows.append((name, names))
    return rows


def catalog_skill_count(catalog: Mapping[str, object]) -> int:
    """How many skill commands a `commands.catalog` result says Hermes has; 0 when it does not say."""
    count = catalog.get("skill_count")
    return count if isinstance(count, int) and not isinstance(count, bool) and count > 0 else 0
