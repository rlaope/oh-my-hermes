"""omher's boundary (docs/OMHER-BOUNDARY.md) pinned against the code: the doc's sentences, nothing in
``src/`` reaching ``apps/omher``, the bridge submitting a prompt from exactly one place, with the
main chat's id or a folder chat's it created, and SESSIONS starting only the eight allow-listed agent programs,
in a terminal with no arguments or as a chat with the fixed structured-mode arguments."""

from __future__ import annotations

import ast
from collections.abc import Mapping
from functools import lru_cache
import json
import re
from types import MappingProxyType
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "OMHER-BOUNDARY.md"
BRIDGE = ROOT / "apps" / "omher" / "bridge" / "omher_bridge.py"


@lru_cache(maxsize=1)
def _bridge_ast() -> tuple[str, ast.Module, Mapping[str, ast.FunctionDef | ast.AsyncFunctionDef]]:
    """Read and parse omher_bridge.py once per process; callers only inspect the AST."""
    source = BRIDGE.read_text(encoding="utf-8")
    tree = ast.parse(source)
    fns = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    return source, tree, MappingProxyType(fns)
SHELL = ROOT / "apps" / "omher" / "src-tauri" / "src"
UI_AGENTS = ROOT / "apps" / "omher" / "src" / "sessions" / "agents.ts"
# Rule 11's allow-list: the built-ins (sessions.rs AGENTS) and the generic ACP agents (acp_agents.rs ACP_LIST, one
# structured-mode argument each). Kilo Code is no longer on it.
BUILTIN_AGENTS = ("claude", "codex", "omo", "dsh", "omh", "pi", "omp", "grok", "opencode")
BUILTIN_MODES = ("Chat", "Chat", "Chat", "Chat", "Hermes", "Chat", "Chat", "Terminal", "Chat")
# Antigravity's program is `agy` (its id, as every row's id is its program).
ACP_LIST_ARGS = (("gemini", "--acp"), ("qwen", "--acp"), ("kimi", "acp"), ("copilot", "--acp"), ("cline", "--acp"), ("agy", "acp"))
SESSION_AGENTS = BUILTIN_AGENTS + tuple(a for a, _ in ACP_LIST_ARGS)
CLAUDE_CHAT_ARGS = ("-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                    "--include-partial-messages", "--permission-prompt-tool", "stdio", "--replay-user-messages")
CONTEXT = ROOT / "CONTEXT.md"
DOCS_INDEX = ROOT / "docs" / "README.md"

RULES = (
    "omher never patches Hermes.",
    # rule 105: the bots' switch on a Remote machines row through Hermes 1.0.5's own `hermes machines`
    "The bridge reads them only through `hermes -p default machines list --json`, after one"
    " `hermes -p default machines --help` that says this Hermes has the command (`machines.list`);",
    "omher never opens Hermes' machine registry or the tokens file beside it,",
    "When `machines --help` fails (a Hermes before 1.0.5) the switch is off and disabled with \"Needs Hermes 1.0.5 or"
    " newer\", and nothing changes.",
    "An ambiguous label or a different destination blocks the change.",
    "Only the verified machine ID goes to `hermes -p default machines allow <id>` or"
    " `hermes -p default machines deny <id>`.",
    "omher never runs `machines remove` or `machines test`, never opens an SSH connection for this, and never forwards"
    " these ops to a peer or a server.",
    # rule 11: terminal agents' permission and choice dialogs in Needs you, read off omher's own terminal buffer
    "omher reads the visible screen of a TERMINALS row whose foreground program is Claude Code or Codex, only after that"
    " row prints, to see whether the program is waiting on a permission or choice dialog,",
    # rule 11: answering a terminal agent's dialog from its Needs-you card (2026-11-28)
    "A click on one of them (or its 1, 2, 3 key while the card has the focus) reads the screen again and acts only when"
    " the menu there is the one the card showed (the same question, the same options and the same context the card"
    " shows: the command or file it is about), with its cursor on the same option;",
    "it then sends that terminal only the arrow keys from the cursor's option to the one clicked, in one write, and, once"
    " the screen shows the cursor on the option clicked (within half a second), 150 ms later and only if that menu is"
    " still on screen with its cursor on the option clicked and no key of the person's reached that terminal from the"
    " moment its arrow keys went out, Enter;"
    " otherwise it sends nothing more, and the card reads the menu again and says the answer was not sent.",
    "Dismiss sends Esc where the dialog offers it.",
    "omher sends nothing else for a dialog, never a digit, never without that click, and takes at most one click per 1.2"
    " seconds.",
    "are shown on the card but answered only in the terminal, and a dialog with any such option is an approval as a whole"
    " (Claude Code's plan-mode exit asks \"Would you like to proceed?\"), and a dialog with an option about planning (a"
    " plan-mode exit's \"No, keep planning\", whose plain \"Yes\" leaves plan mode) has none of its options answered"
    " from the card, and neither has a question whose title or what it is about mentions a plan (\"Ready to code?\","
    " \"Here is Claude's plan\"); an option the card cannot tell is once-only is treated the same way.",
    # rule 11: only a positively once-only option is answered from the card (2026-11-29)
    "Only an option the card recognises as once-only is answered from it: of an approval, a plain yes, no, proceed or"
    " cancel, or one that says it is for this once; of a question, an option that is a plain choice.",
    "any that mentions accepting, allowing, approving, always, a permission, a conversation, a session, a project, a"
    " mode or planning, or begins \"Yes, and\" or \"Yes, clear\")",
    # rule 11: colour edits stay in omher's own record
    "the edits are kept in that same `omher.term` record, one set per app theme (dark, light), and are never written to"
    " another terminal app's settings or theme files.",
    # rule 18: the login expiry, a plain time only
    "`loginExpiresAt`, only as a plain ISO-8601 time and only for a signed-in login, to show the days left; any other"
    " value is dropped, never shown",
    # rule 20: a restart that does not happen never installs again
    "a retry saves what is open and relaunches again and never downloads or installs again.",
    # rule 55: Program Resume, for Shell rows and bottom-panel shells only
    "A program in a TERMINALS Shell row or a bottom-panel shell can ask to be started again after omher restarts",
    "No command hands it to the page, a token omher inherited is never passed on, and no other program omher starts"
    " gets one: not a gh sign-in tab, not an agent row (an agent comes back by its own CLI's conversation id, rule 11).",
    "is not a copy of a body already accepted at that time,",
    "keyed by the row's checked link id or the pane's `panel-<n>` (digits only, never a path):",
    "No shell source is built from any element. Not as root, not on Windows, not for another uid, not when a reported"
    " cwd is gone.",
    # rule 58: a TERMINALS Claude Code or Codex's own words about its state: one fixed read-only list, a bounded tail
    "For a Claude Code row the shell runs one more fixed read-only command of the person's own CLI, `claude agents"
    " --json`: the allow-listed `claude` as a session of it starts, nothing on stdin, stopped after 3 seconds,",
    "at most once per Claude home per 4 seconds and shared by every row; nothing runs while no such row exists.",
    "its last 32 KB, then 256 KB, then 2 MB when the smaller window holds no line that decides, and only when the"
    " file's size or modification time changed since it was last read.",
    "nothing is written to them, to the CLI's home or anywhere else, and omher sends nothing off the computer for it.",
    "What `claude agents --json` itself does as it starts (Claude Code's own start-up work, which may reach the network"
    " as it does whenever the person runs `claude`) is that CLI's, not omher's.",
    # rule 58: a hung list never holds the poll; the list backs off while nothing moves (2026-11-29)
    "is stopped together with every process it started (its own process group; on Windows a Job Object) and never"
    " waited on, and one Claude home has one run at a time.",
    "the page asks the list for it twice as long apart each time, up to once a minute, and again every 4 seconds once"
    " it has; never while that row's screen shows a dialog (the screen tells then).",
    "The page waits at most 8 seconds for the shell's answer and then goes on with what it sees itself, and sends no"
    " second ask while one is out (for up to 30 seconds).",
    "What leaves the shell is only the turn's state (`open`, `done` or `stopped`), an API error's kind (`limit`,"
    " `auth`, `transient` or `other`) and its text on one line of at most 120 characters,",
    # rule 61: a TERMINALS row's listening ports: one fixed read-only command, kept to the row's own processes; open on
    # a click; stop one checked process after a confirm (2026-11-29)
    "Settings › Terminal › Listening ports turns this off (it is on by default); while it is off the command below is"
    " never run.",
    "It then runs one fixed read-only command of the system's own: `lsof -nP -iTCP -sTCP:LISTEN -F pcn` on macOS and"
    " Linux, on Linux `ss -ltnpH` when there is no `lsof`, and `netstat -ano` on Windows.",
    "A run that has not ended after 3 seconds is stopped together with everything it started, and the ask goes on"
    " without its output. Its output is kept up to 1 MB and the rest is read and dropped, so the run ends as it would; a"
    " line cut at that end is left out.",
    "the name the command gives for it (at most 64 characters). A process with neither name is left out.",
    "and on Windows `TerminateProcess` only on a handle whose process has the creation time that walk read for it.",
    "It runs when the processes in the asked terminals changed since the last run or a stop was asked, and again 2 and"
    " 10 seconds after that (a server opens its port a moment after it starts);",
    "Every other line, address and process is dropped as it is read, and is never stored, shown or sent; the pid stays"
    " in the shell.",
    "A click on a chip opens `http://localhost:<port>` in the system browser through rule 22's link opener, and nothing"
    " else.",
    "There is no `SIGKILL`, no signal to a process group and no retry, and a remembered pid is never signalled.",
    "When any check fails nothing is sent and the menu says the program is gone. Nothing is stopped while omher is"
    " quitting.",
    # rule 34: the status file's wait kind and the last request's outcome, never the command, the dialog's or a prompt's
    # text
    "the kind of wait, `permission` or `question`, and what came of the bot's last request (below), and nothing else of"
    " the terminal: never the command, the dialog's text or a prompt's text.",
    # rule 63: a peer bot's localhost link through a forward of one port, asked first, loopback at both ends
    "This applies only to a link in that bot's main chat or one of its threads whose scheme is `http` or `https`, whose"
    " host is exactly `localhost`, `127.0.0.1` or `[::1]`, with no user name or password, and whose port is written out"
    " and is from 1024 to 65535;",
    "A click on such a link opens nothing by itself: a small confirmation names the computer and the port, with Open,"
    " Open here instead (the link as written, through rule 22's opener, on this computer) and Cancel.",
    "Open may be remembered for that computer in the page's memory only, so it is asked again after omher restarts or"
    " that computer is removed; while an Open of a computer and port is under way another click on it does nothing (a"
    " remembered one shows only that it is opening, and when it fails says why unless another card is asking), and"
    " each answer closes only the card that asked.",
    # rule 63: the person's ssh config is looked at with `ssh -G` before each forward (review F1, F2)
    "so before each new forward the shell runs `ssh -G` with every word of the start below but its `-L` specs (`-G -o"
    " <each option below> -N -T -x [-p <port>] -- <host>`, so a `Match` on how `ssh` was started, such as `sessiontype"
    " none`, decides as it will for the start; fixed argv, no shell, nothing on stdin, its own process group, at most 5"
    " seconds, at most 256 KB of its output read;",
    "though a `Match exec` in the person's config runs as it does for any `ssh`, and may decide differently for the"
    " look and for the start)",
    "and refuses, naming the setting in one line, when that config has any `LocalForward`, `RemoteForward` or"
    " `DynamicForward`, a `Tunnel` other than `false`, `ForkAfterAuthentication` other than `no` or a `RemoteCommand`"
    " other than `none`, or when `-G` fails, runs out of time, prints more than 256 KB or prints no `host` line.",
    "What still applies from the person's config is how `ssh` reaches and logs in to that host (`HostName`, `User`,"
    " `Port`, `ProxyCommand`, `KnownHostsCommand`, `ProxyJump`, `IdentityFile`, `Include` and the like), and the"
    " programs it names there run as they do for any `ssh`.",
    "An `ssh` that ended with success while `<local>` still takes connections went to the background by itself (a fork"
    " `-G` did not show): omher says so, opens nothing, never lists it as open, and cannot stop it.",
    "when `ssh` takes longer than that to log in, that program answers the browser instead, the window that remains.",
    "`-o BatchMode=yes -o ConnectTimeout=10 -o ExitOnForwardFailure=yes -o ServerAliveInterval=5 -o"
    " ServerAliveCountMax=3 -o ControlMaster=no -o ControlPath=none -o ForwardAgent=no -o PermitLocalCommand=no -o"
    " GatewayPorts=no -N -T -x -L 127.0.0.1:<local>:127.0.0.1:<port> [-L [::1]:<local>:127.0.0.1:<port>] [-p <port>] --"
    " <host>`, nothing on stdin, the second `-L` only when this computer has `::1`.",
    "For a forward, omher never starts a remote (`-R`) or dynamic (`-D`) forward, a remote command, or a forward for a"
    " link that does not apply, and a config that would add one is refused as above.",
    "omher waits at most 12 seconds for `<local>` to take a connection, then opens one connection to it, writes nothing"
    " on it, waits at most 0.7 seconds, and checks 0.3 seconds later that `ssh` still runs:",
    "the last line `ssh` wrote with secret-shaped text masked, clipped to 300 characters.",
    "omher itself sends nothing through the forward, the browser does.",
    "A forward is stopped 30 minutes after the last click that used it (omher does not count connections through it),",
    "At most 4 run at once: a fifth stops the one whose last click is oldest, never one clicked in the last 60 seconds,"
    " and when all 4 were, the click is refused with that reason.",
    "Each `ssh` start, `-G` included, asks `crate::session_end::may_start()` and has its `SPAWNS` row;",
    "Nothing about a forward is written to disk.",
    # rule 56: the CPU warning
    "It runs no program, kills nothing and sends nothing off the computer. Windows is not read.",
    # rule 59: a bot's message to another bot, shown in both chats; omher starts and sends nothing
    "omher shows that as what it is, in both chats; omher starts nothing and sends nothing here, it only shows what the"
    " bots did.",
    "a delivery's reply is a `process_complete` notification block whose process id, as Hermes' own completion head names"
    " it, equals the process id a `message_agent` result in that same chat acked for that delivery (in a chat read back,"
    " the stored tool row before it), and only the first block that names it; the command line is not read for it.",
    "a batch whose blocks are not exactly the ones its head counts is read as no delivery at all.",
    "When the turn such a notification opened answers only Hermes' silence token (`[SILENT]`, `NO_REPLY` as Hermes'"
    " own `is_intentional_silence_response` reads it), that line says it was already reported (`quiet`, `turn.end`"
    " `quiet` live) and the token is never drawn as a message; nothing else decides it, never the words of an answer.",
    "in a chat read back only on an `internal_notification` row, and live only once Hermes' receipt of that delivery in"
    " that bot's own profile names that very pending admission (read while it waits and once more at its turn's start,"
    " since Hermes writes the admission into the receipt only after admitting it), else only the stored row shows it.",
    "The sending bot is never read from the text: it is the receipt's author only when that is `bot:<profile>` with no"
    " origin, marked a bot, and a profile of this computer, and only when that bot's own `message_agent` result acked"
    " that very delivery to this bot,",
    "Without that proof, and wherever it cannot be had (a sender whose state.db cannot be read, an ack older than that"
    " window, an author on another computer), the message shows Hermes' name with no bot's face and no link.",
    "and the sending bot's state.db for that proof are the Hermes files read here; the receipt through the bridge's"
    " fixed-path reader (never through a link, a regular file inside that profile, bounded in size),",
    "When the output is not the delivery runner's JSON for that delivery, the status is empty (it came back, the bot"
    " says how) only when its process ended normally or the output is a fan-out's joined outcome naming that delivery"
    " in which some entry settled, and `failed` for any other end or a joined outcome in which none did",
    "read back, a `message_agent` tool row of that bot's Bot Chat (the session titled Bot Chat and the sessions it"
    " continues after a compression, which Hermes leaves untitled, followed as Hermes follows that lineage and never into"
    " a fork, a subagent's run or a session the bot titled itself) in its own state.db, opened read-only,",
    "never Hermes' outcome sentence, which is written for the bot.",
    "`partial` when a message to several bots was not sent to some of them, read from every entry of the fan-out",
    "Hermes sends a turn's start again on a reconnect or a second socket; the bridge reads each admission's start once.",
    "Hermes' batch of one short window writes out only its first completions, so a delivery past them is not read, and"
    " neither is a delivery in a batch holding anything that is not Hermes' completion wording: that card stays at its"
    " ack's word.",
    "The command line, any path, the author JSON, the notification's prose, the process id and any other tool's arguments"
    " never leave the bridge;",
    "a pending input is kept from the person's queued messages only when it is positively Hermes' own",
    "a person's own message that starts the same way, or any other row with such an id (a cron job's report), stays as"
    " main shows it.",
    # rule 67: omher's own shell integration for the zsh or bash it starts
    "while it is off, and for any shell or start named below as getting nothing, the shell starts exactly as rule 11"
    " says.",
    "The page sends one more value with `shell_start`, `integrate` (true or false), read from that setting each time a"
    " shell starts, so a change applies to shells started after it.",
    "It applies only to rule 11's own start of these: on macOS and Linux `[<path>, -l]` of a program whose file is named"
    " `zsh` or `pwsh`, or `bash` whose program file holds bash's own version string (`@(#)Bash version N.M`, read from"
    " the file, no program run) with version 5.1 or later while the environment holds no `POSIXLY_CORRECT`,"
    " `BASHOPTS`, `SHELLOPTS` or exported function whose name is not a POSIX name",
    "and so does a zsh whose system-wide `zshenv` (`/etc/zshenv`, `/etc/zsh/zshenv`, or `<prefix>/etc/zshenv` beside"
    " its `<prefix>/bin/zsh`) names `ZDOTDIR`,",
    "puts back what POSIX mode chose instead of a plain bash (`HISTFILE=~/.bash_history` and `MAILCHECK=60` when the"
    " environment gave none, `inherit_errexit` off),",
    "apart from omher's hooks it is the same as a plain `bash -l` in its options, variables, functions, exports, history"
    " file and loaded history (a real-terminal test compares the two).",
    "fish 4.0 and later send their own OSC 133 marks and OSC 7 by themselves (fish's release notes) and work as rule 11"
    " says; an older fish sends none and omher adds none, a known gap.",
    "For PowerShell the argv gets three more arguments at its end, `-NoExit -Command <omher's script>` (the script's"
    " text without its comment lines and leading spaces, in plain text that a process listing shows as it is, holding"
    " no double quote so the Windows command line carries it unchanged;",
    "PowerShell's `C` and `D` need PSReadLine: without it (not loaded, removed, or failing to start) a PowerShell sends"
    " `A`, `B` and OSC 7 only, so its prompts carry no exit mark.",
    "On macOS and Linux rule 11's foreground check never reads a PowerShell as the shell itself, with or without this"
    " integration (it has no job control, so a program it runs is not told from its prompt), so no bot prompt is typed"
    " into it; on Windows it is the shell itself only while it has no child process, as for any shell there, whatever"
    " its arguments.",
    "Settings › Terminal › Shell integration turns this off (it is on by default on macOS and Linux and off by default"
    " on Windows, where no run has yet shown PowerShell's marks reaching omher through the system's pseudo-console;",
    "For zsh the argv stays `[<zsh>, -l]`, and the shell gets `ZDOTDIR=~/.omher/shell/zsh` and, when omher's own"
    " environment holds a `ZDOTDIR`, that value as `OMHER_SHELL_ZDOTDIR`",
    "For bash the argv becomes `[<bash>, --posix, -l]`, and the shell gets `ENV=~/.omher/shell/bash/bash.bash` and,"
    " likewise, the person's own `ENV` as `OMHER_SHELL_ENV`;",
    "So no program started from that shell sees any of these variables, the person's own startup files load as before,"
    " the same files in the same order, and nothing is written into them or into their folders.",
    "`C` before a command runs (zsh's `preexec`, bash's `PS0`, PowerShell's `PSConsoleHostReadLine`) with no command"
    " text,",
    "the script sends no marks of its own and still reports the folder.",
    "The scripts read no history, send nothing anywhere, run no program and start nothing.",
    "and before every shell start compared byte for byte with the built-in text, with owner, mode and type checked and no"
    " link followed (a compiled `.zshenv.zwc` beside it, which zsh would read instead, is removed);",
    # rule 65: Report a problem and the input trace
    "with `title`, `body` and `labels=omher` in its address, in the system browser through the same opener as a link"
    " (rule 22), only when the person presses Open in browser; omher itself sends nothing.",
    "(the desktop shell reads them from the system, `report_system`, running no program and opening no file, and only"
    " the version's numbers leave it)",
    "so no path, folder name, user name, host name, account, bot's name, terminal text or log line reaches the body.",
    "Before anything opens, a dialog shows the person that exact body with a checkbox per line;",
    "The address is at most 8000 characters: whole lines are left out to fit, the oldest trace lines first, and the"
    " body says how many trace lines were left out;",
    "and never a custom agent; and, when the person ticks it, the input trace (below).",
    "for each write to a TERMINALS row's or a bottom-panel shell's program: the time to the second,",
    "A run of the person's plain-text keys in one row and program, with nothing else between them, is one entry with"
    " the first key's time and the run's key count, so the trace shows how many keys a run had (a typed password's"
    " length), never which keys or their timing; the dialog says so next to the trace's checkbox.",
    "While it is off a write costs one check of whether it is on, and while it is on a failure of the trace records"
    " nothing and never stops a write.",
    "Settings › General's Input trace is off by default and at every launch.",
    "the byte count and the kinds of the bytes (text, Enter, an arrow, Esc, a control key, a bracketed paste, another"
    " escape sequence), never the bytes or any text.",
    "It keeps the newest 500 entries, writes nothing to disk and sends nothing; it turns itself off 30 minutes after it"
    " was turned on, and then its row says so; a quit or a reload ends it.",
    "Every write to a terminal's program goes through one function, `writePty`, and a test lists every writer.",
    # rule 36: the tray's three items
    'a tray / menu bar icon offers only "Open omher", "Report a problem…" (rule 65) and "Quit omher"',
    # rule 42: the bot page's persona and memory, read-only, bounded, on the person's opening, kept in the app
    "omher reads, never writes, three files of that bot's own profile: its persona `SOUL.md` and Hermes' built-in memory"
    " `memories/MEMORY.md` and `memories/USER.md`,",
    "It reads them only when the person opens that page or presses Read again, never on a timer;",
    "it reads at most 1 MB of each, and a larger file is sized and not read; it reads only those paths themselves and"
    " never follows a link, wherever it leads:",
    "on macOS and Linux each step is opened without following links (`O_NOFOLLOW`), so a link put in place after that"
    " look is not followed either, and a FIFO in a file's place is not waited on; and it opens no other file for this"
    " page.",
    "omher never writes, renames or removes these files, and rule 9 still holds: Edit only puts a request such as"
    " `Update your SOUL.md: ` in that bot's main-chat composer, nothing is sent until the person sends it,",
    "The files hold the person's own words, so they stay in the app: they go only to that page, in the answer to"
    " `bots.page`, and omher never logs them, keeps them in its own files or storage, or puts them in diagnostics, crash"
    " reports or anything it sends anywhere else.",
    "For a bot on another computer (rule 31) the page asks that computer's own omher bridge over the same SSH link as the"
    " bot's other reads; that bridge reads the files there under this rule and sends them back over the link,",
    "that is the third writer to a terminal's pseudo-terminal (`typeAllowed`).",
    # rules 11 and 34: a bot's allowed prompt lands where it was meant to, or does not land and says why (2026-11-28)
    "Allow once types that one prompt and Enter, only into the program it was asked for and only once that terminal is"
    " ready for it:",
    "a prompt for a program that is no longer in front (another CLI, the shell after the agent exited, a new run, another"
    " conversation) is refused, never typed.",
    # rule 11: a conversation known when bound and unknown or different now is another one; a Shell row's prompt goes
    # only to the shell's own prompt (2026-11-29)
    "a conversation known when the request came that is unknown or different now (an exit and a start again, `/clear`,"
    " `/new`, `/resume`) is another conversation;",
    "where it cannot be known (any other CLI, or no answer by the time the request is answered) a conversation changed"
    " inside the same run is not seen.",
    "A request for a Shell row's shell is typed only into the shell's own prompt: it is refused when a program other"
    " than the shell was in front when it came or is in front when it would be typed",
    # rule 11: the shell itself, told from a program `exec` put in its place (2026-11-29)
    "the shell itself is in front only when its own process leads the terminal's foreground process group and is at a"
    " shell's prompt: it runs a shell named sh, bash, zsh, fish, dash, ksh, tcsh, csh, nu or xonsh, or the program"
    " omher started it with while its first argument still names that program or a shell (busybox runs whichever"
    " program that argument names), for an interpreter the script it runs, and was told to run no command (`-c`, `-lc`,"
    " `-Cc`, `--command`, `--command=…`) and given no script (an argument after it that is no option: `fish x.fish`,"
    " `tcsh x.csh`), and is no PowerShell (`pwsh`, `powershell`: on macOS and Linux it has no job control, so a program"
    " it runs keeps its foreground group and is never told from its prompt), all read from that process's executable"
    " and command line, starting nothing, so a shell that `exec`"
    " replaced with `ssh`, `tmux`, `psql` or `sh -c '…; …'` counts as a program other than the shell and one replaced"
    " with `zsh` or `bash` as the shell;",
    # rule 11: the limit of telling a prompt by the foreground group (2026-11-29, second pass A1)
    "omher tells a shell's prompt from a command it runs only by the terminal's foreground process group, so a shell"
    " that runs commands in its own group (job control turned off with `set +m` or `unsetopt monitor`, or a shell"
    " without job control such as elvish) is not told apart from its prompt;",
    # rule 71: a shell session's probe reads the command line of whatever is in front
    "and for a shell session (rule 11) the command line of whatever program is in front (each read again while the"
    " process is new and then at most every 5 seconds);",
    "and it waits while that cannot be told (the foreground or that program cannot be read, by the watcher, which then"
    " says so apart from `other`, or by the fresh look), never taking the shell to be alone, and a request that came"
    " while it could not be told is judged by what is in front when it would be typed; on Windows, which has no"
    " foreground"
    " process group, any child process of the shell that is no console host counts as a program in front, a background"
    " one too",
    "it counts as seen only where it was not already on screen right before the paste",
    "omher never clears the person's draft to make room.",
    "its Claude Code or Codex reports itself waiting on an approval or a question, stopped by a usage limit or signed out"
    " (rule 58; this only adds holds to what the screen shows),",
    "It then pastes the prompt alone and presses Enter, as a write of its own, only once it sees the paste in the input"
    " box (within 15 seconds);",
    "it does not press Enter, the card says the prompt was pasted and not submitted, and nothing is retried by itself.",
    "From the paste to the Enter the person's keys in that terminal (and a file dropped on it) are held and then sent"
    " after the Enter in the order typed, once the Enter's write is done, for at most 20 seconds.",
    # rule 11: a key typed while the hold's own writes are out waits behind them; text goes back only to a prompt seen
    # the same; a key during the last look before the paste starts over (2026-11-29)
    "A key typed while one of those writes is out is held as well and sent after it, never ahead of the keys held"
    " before it, and none is sent once that terminal no longer takes input (closed into its undo window, its program"
    " replaced, the computer's session ending): the rest is dropped.",
    "(the same program at the same prompt, no dialog, Claude Code's or Codex's input box found on screen, a Shell row's"
    " shell itself seen in front by a fresh look) only their text is sent,",
    "A key the person types while omher's last look at the front before the paste is out (nothing holds keys yet)"
    " starts the checks over, Send now or not.",
    # rule 11: held keys are never replayed into what is there when the prompt is not submitted (2026-11-29)
    "When the prompt is not submitted they are never sent into what is there then: after a dialog came up, the program"
    " changed, the terminal stopped, something else was written to it or the 20 seconds ran out they are dropped;",
    "an Enter of the person's is sent only after the prompt's own Enter, and the card says when keys typed meanwhile were"
    " not sent.",
    "Send now on the card skips the waits for the agent's turn, for the previous prompt and for the quiet after typing,"
    " never a dialog on screen, a changed program, a draft or bracketed paste off with several lines.",
    "a prompt of several lines for a program with bracketed paste off is refused, never typed line by line.",
    "While a bot's allowed prompt waits to be typed into a TERMINALS row (above), omher also reads that row's visible"
    " screen to decide when to type it:",
    "That last is `last_request`: the request's own id (its inbox file's name), an outcome (waiting, typed, pasted and"
    " not submitted, denied, refused), a reason code from a fixed list",
    "a refusal or a denial is written at once, a wait's changing reason at most every 10 seconds, and the OMH tool hands"
    " only a value of exactly that shape, and only to a caller that passes that request's id, which only the bot that"
    " sent it got back from its `send`.",
    # rule 34: what a holder of the link learns (2026-11-29)
    "the person typing, a draft and an open composition are one code, `in_use`, so which of them is not told",
    "it learns nothing of another bot's request. The file itself is readable by any process of the same user, which can"
    " read the last request's outcome there whatever the tool hands on.",
    # rule 11: a prompt the agent reads as a command is flagged, not refused
    "says so on its card, under the prompt and before Allow; it is not refused.",
    # rule 58: the tail is never waited on, and a link swapped in after the look is never followed (2026-11-29)
    "opened without blocking and, on macOS and Linux, without following a link (`O_NOFOLLOW`), and read only when what"
    " was opened is a regular file, so a FIFO put in its place is never waited on and a link put there after the look is"
    " never followed)",
    # a Shell row puts back the CLI it had in front after a restart (2026-11-24): one fixed line, once, never over the person
    "a Shell row's one restore line after a restart (above; `typeRestore`, the fourth writer to a terminal's"
    " pseudo-terminal), the keys that answer a terminal agent's dialog when the person clicks one of its options on its"
    " Needs-you card (below; `answerTermAsk`, the fifth and last writer)",
    "types one line and Enter, once: `claude --resume <id>`, `codex resume <id>`, `agy --conversation <id>` or `omh`,"
    " made only from that fixed program name and the checked UUID (`typeRestore`);",
    "a key, paste or dropped file of the person's, a bot's prompt typed there first, or anything but the shell in front"
    " (a CLI the person's rc started, OMH's own auto-resume among them) drops the line, which is then never typed.",
    "and a fresh look at that terminal's foreground (`session_shell_in_front`: only the session id goes out, only whether"
    " the shell itself is in front, or that it cannot be told, comes back) finds the shell itself there,",
    "A Shell row whose Claude Code, Codex or Antigravity had no id yet, and any other Shell row that was running, comes"
    " back paused, as before.",
    # a terminal whose drive is not mounted keeps its folder, and starts by itself only for a moment (2026-12-27)
    "A terminal whose folder is missing because its drive is not mounted starts nothing and keeps its folder: a TERMINALS"
    " row is paused, a bottom-panel tab waits for Enter. For 60 seconds after that the page asks once a second whether the"
    " drive is there (`drive_missing`: only the folder goes out, only yes or no comes back, and no file is opened) and then"
    " starts that terminal as Resume or Enter does; later only the person starts it. It takes the keyboard from no field"
    " the person types in.",
    "first for the foreground Claude Code process and, only when that has none, for the Claude Code processes under it,"
    " nearest first (at most 64).",
    "so a `CLAUDE_CONFIG_DIR` the person exports in their shell rc is not seen and such a row comes back paused.",
    "The file is opened without following a link (`O_NOFOLLOW`), read up to 64 KB, and its `sessionId` is taken only when"
    " its `pid` is that process, its `kind` (when it has one) is `interactive`, its `procStart` (when it has one) is that"
    " process's own start time, and the id is a UUID; only the UUID comes back, and nothing else of the file is kept,"
    " shown or sent; Windows does not do this.",
    "every 15 s after for as long as it stays there (a CLI can change its conversation without leaving the foreground),"
    " and keeps the latest answer:",
    "With the row in `omher.resume` the Shell row keeps only which CLI is in its foreground, when it is `claude`, `codex`,"
    " `agy` or `omh`, and that UUID, and forgets both once the CLI leaves the foreground; a row put back by a restart"
    " keeps what its line puts back until that CLI is in front again or the line is dropped.",
    "Without the person's Allow, nothing a bot sent is typed.",
    "The sender name is what the requesting local process wrote in the request, and any process of the same OS user"
    " can write any name: omher shows it on the card and never treats it as proof of which bot asked.",
    "Each prompt asks: every request shows its own card and types nothing until the person allows that one, and omher"
    " keeps no standing grant, for a session, a sender name or a bot.",
    "an Allow that types nothing keeps the card, with a line saying so.",
    "On Windows, where these owner-only checks cannot be held, sharing is off: omher writes no status file, makes no"
    " inbox and reads none,",
    "it closes the split pane that holds the keyboard (the same pane the ⌘W key in it closes)",
    "Copy link (the row menu, ⌘⇧C, Alt+Shift+C off macOS) writes only `omher://terminal/<id>` to the clipboard,",
    "On macOS, Close Window (⌘W) is omher's own menu item:",
    "Otherwise, including a running session with the undo window Off, it closes the window (`window_close`) and stops no"
    " session.",
    "One press closes one session: while ⌘W stays held, its repeats close nothing more.",
    "38. A program in a terminal may put text on the clipboard, never read it.",
    "A query (`?`) is never answered, so no program reads the clipboard;",
    "A copy is taken only as the answer to the person: that terminal has the keyboard, and the person pressed a key or"
    " clicked in the window within the last 3 seconds;",
    "Off macOS, Ctrl+Shift+C and Ctrl+Insert copy the selection, and Ctrl+Shift+V and Shift+Insert are the page's own"
    " paste.",
    "On Windows, as in Windows Terminal, Ctrl+V is the page's own paste too, and Ctrl+C copies the selection and clears"
    " it; with nothing selected, Ctrl+C is the program's.",
    "Reset puts back the terminal's own state in the page and sends nothing to the program,",
    "On macOS, the person's Cmd+Left, Cmd+Right, Cmd+Backspace and Cmd+Delete reach the program as Ctrl+A, Ctrl+E,"
    " Ctrl+U and Ctrl+K, and Option+Left and Option+Right as ESC b and ESC f",
    "a dropped or pasted file's saved path is typed at a terminal's prompt, shell-quoted, as a bracketed paste when the"
    " program asked for one.",
    "Opening a link brings omher's window forward and nothing else: it starts, resumes, types into, reads or closes"
    " nothing.",
    "No other `omher://` address is accepted, and none is ever passed to the system opener.",
    "omher reads an inbox file only if it is a plain file it opened without following a link, owned by the user omher"
    " runs as, mode 0600 and at most 16 KB.",
    "Every inbox file omher looks at is removed, whether taken or refused, and reading one never types anything:",
    "Stop sends only the agent's own interrupt, and for Claude Code with no turn running also its own `stop_task`",
    "omher never signals or kills an agent's process or the work it started.",
    "omher never writes to Slack, Discord or any other elsewhere session.",
    "omher may pass a thread reference to the bot; the bot posts with its own tools and approvals.",
    "omher sends, answers and interrupts only in the bot's main chat, the session titled `Bot Chat`,",
    "and in folder chats and threads the bridge created itself (`folder.open` for an oh-my-hermes session;"
    " `thread.create`, or an `omher-thread` block in the bot's own main-chat answer, for a thread under the bot);",
    "the bridge has exactly one `prompt.submit` call site and it takes the main chat's id or such a folder chat's or thread's.",
    "only the person's Discard there acknowledges the lost turn, through Hermes' own `prompt.resolve_unknown` with that"
    " admission's id and generation (`chat.discard`); omher never sends the lost turn again.",
    "an `omher-thread-route` block in an answer only asks the person whether to send their message to an open thread,"
    " and nothing is sent until they press Send there.",
    "When the person turns Thread mode off for a bot (`auto_thread: false` on `chat.send` or `chat.steer`, saved per"
    " bot on this computer in `omher.threadModeOff`, default on), the bridge omits the open-threads split note"
    " (sending one `THREAD_HINT_OFF` note stripped on readback only when that main chat's history already carries a"
    " split note) and opens no thread and emits no route card for that turn; existing threads and manual"
    " `thread.create` stay unchanged.",
    "The SESSIONS entry is back as TERMINALS (the sidebar section, its `+` menu and background menu, ⌘N/⌘T and ⌘⇧[ ])"
    " and lists terminal sessions only:",
    "Chat mode is not offered (chat-mode CLI sessions are replaced by bot threads): no Chat/Terminal choice,",
    "The Shell row runs the same login shell, by the same rule and command (`shell_start`), as the bottom panel.",
    "and gh's own sign-in of rule 18 (in a panel tab, below) and the `ssh` of a TERMINALS row on another computer (rule"
    " 68), the only program omher starts for the person is their login shell for the bottom terminal panel (Ctrl+`) and the"
    " TERMINALS Shell row:"
    " `[$SHELL, -l]` when `$SHELL` is an absolute path to an executable file that `/etc/shells` lists,",
    "the page sends only a folder and a size (`shell_start`; for a TERMINALS Shell row also its shell id and its link id,"
    " below; and rule 67's `integrate`), omher types nothing into it but a TERMINALS Shell row's one restore line, a bot's prompt the person allowed"
    " and the keys that answer a dialog from its Needs-you card (below), and the shell is stopped"
    " when its tab closes and when the app exits, except as rule 69 says.",
    "omher also reads the messages of the subagent sessions of the bot's own runs from its `state.db` (read-only),",
    "A child named by an earlier read (`hermes:<id>`) is read only when it is a subagent session whose parent chain reaches"
    " one of the bot's own sessions;",
    "It never selects a reasoning or thinking field, clips each input and result to 4 KB and masks token-like strings in"
    " every field it returns.",
    "and then only archives it through Hermes' own `session.mutate` `archive` operation (`session.archive` on an older"
    " gateway that has no `session.mutate`; hidden, its messages kept, restorable in Hermes); omher never deletes a"
    " session, and never removes the main chat or a session the bridge did not create or list as a thread.",
    "Files the person attaches go to that same chat only, as bytes through Hermes' own `image.attach_bytes`,",
    "the bridge never opens the person's files.",
    "A main-chat message's files go on to a thread of the same bot in two cases only, each time staged again for that"
    " thread's one send:",
    "and sends nothing when one cannot go), and, pictures only, with the task of each thread the bot's answer to that"
    " message opens.",
    "omher may instead steer it into that chat's running turn through Hermes' own `session.steer` (`chat.steer`),"
    " only in the main chat or a thread or folder chat the bridge created (the same chats `chat.send` takes, with that"
    " chat's own execution generation) and never any other session;",
    "A steer Hermes refuses is sent as a normal message after the turn; the bridge never sends it another way.",
    "A bot that an automation delivers to (`deliver: bot-chat:<bot>` in `cron/jobs.json`) has its existing `Bot Chat`"
    " attached the same way, without the person opening it,",
    "the bridge reads that chat's own history (`session.history`) after the turn and nothing else.",
    "omher talks only to the person's own Hermes gateway on this machine, over loopback,",
    "omher makes no LLM call itself, calls no provider's API and keeps no API key: one typed in Settings › Connections goes to Hermes and nowhere else (rules 126 and 127). Every model call is Hermes'.",
    "Its one HTTP request is rule 54's, to the person's own Hermes gateway on this machine over loopback;",
    "and for voice through one HTTP request to that same gateway (rule 54).",
    "When the gateway requests a method the bridge does not support, the bridge replies once on the same connection"
    " with the original `id` and JSON-RPC error `-32601` (Method not found). Notifications without an `id` get no reply.",
    # rule 54: voice through Hermes' own audio routes on the bot's own gateway, loopback, a one-use ticket, no Origin
    "The bridge sends Hermes' own `POST /api/audio/transcribe` (`voice.transcribe`) and `POST"
    " /api/audio/speak` (`voice.speak`) (plus rule 99's four non-secret audio routes), and never `/api/audio/voice-config`,"
    " which can hand a client the provider's keys, nor any other path.",
    "An origin that is not plain HTTP on a loopback address with a port is refused before a socket opens; an `https`"
    " origin, which Hermes' discovery accepts though its gateway publishes `http`, is refused with its own reason, since"
    " omher's voice has no TLS client.",
    "omher does not compare that answer with the connection it is attached to (Hermes' client keeps no identity of the"
    " owner it dialed), and the request is authenticated only by a ticket that owner mints over its own control socket.",
    "a single-use `native-http` ticket minted for that one request through Hermes' own `mint_ticket` in the"
    " `X-Hermes-Gateway-Ticket` header, as Hermes' contract for a local client says, and no `Origin` header;",
    "a ticket of another shape than Hermes mints is never sent, and an error that could hold it is dropped; it goes"
    " through no proxy (an environment proxy is never read), follows no redirect, gives the whole exchange at most 180"
    " seconds for a transcript and 90 for a spoken part (a deadline that ends the socket however slowly an answer comes),"
    " and reads at most 1 MB of a transcript's answer and 24 MB of a spoken part's.",
    "ends what plays and asks for no later part; a part already asked for ahead is still made by Hermes and dropped when"
    " it arrives.",
    "While the composer's microphone opens, records or waits for a transcript, read aloud is off with that reason, and"
    " pressing the microphone stops what plays.",
    "The page sends only the bot's name and either the recording's bytes and type or an answer's text and a part number;"
    " it names no address, path, host, header or profile.",
    "The microphone opens only when the person presses it, in omher's own window, and every track is stopped on stop,"
    " cancel, an error, a chat switch, the window being hidden and the composer going away;",
    "a recording stops by itself after 3 minutes or 20 MB (Hermes takes at most 25 MB), and its transcript goes into the"
    " draft at the caret as typed text would, and omher never sends it.",
    "An answer is read in parts of at most 1500 characters split at sentences,",
    "and only its first 20,000 characters;",
    "omher writes no recording and no audio to disk, logs neither them nor the text, keeps no recording after its"
    " transcript comes back and no audio after its part has played, and never sees a provider's key; the transcript it"
    " puts in the box is kept like any draft until the person sends or clears it, and the text sent for read aloud is"
    " the answer already in the chat, so nothing new is stored.",
    "On Linux the desktop shell turns on the webview's `enable-media-stream` setting and answers the webview's permission"
    " requests with Allow for the microphone only and the webview's own default, a refusal, for everything else",
    "Voice is off, with its reason, for a bot on another computer (rule 31: `voice.info`, `voice.transcribe` and"
    " `voice.speak` are refused for it) and for every bot in remote-only mode (rule 47: the page's filter refuses every"
    " `voice.*` op on a server);",
    "The bridge listens on 127.0.0.1 only and refuses any connection that lacks the random token",
    "The app starts the bridge as a child process and stops it when the app exits.",
    "A bridge that stops on its own after it was ready is started again, on a new port with a new token,",
    "A bridge the app stopped (quit, Retry) is never started again that way; one that stops while the installer runs is started when the installer ends.",
    # the session end (session_end.rs): no revive while omher quits; a Windows logoff stops it after the page saved
    "While omher is quitting or the computer's session is ending, a bridge that stops is not started again; on a Windows"
    " logoff, restart or shutdown the app stops it once the page has saved, and starts it again only if that logoff is"
    " cancelled or thirty minutes pass without it ending.",
    "The Python `omh` package never imports omher, and nothing under `src/` refers to `apps/omher`.",
    "omher writes to a Hermes profile only its display name (`profile.yaml` `display_name`) and its picture",
    "Outside Hermes, omher reads only the usage records coding CLIs write about themselves",
    "it never reads their auth files or tokens, writes nothing there and sends nothing anywhere, except as rule 70 says.",
    # Claude Code's own usage report, kept by omher (2026-11-22, the Claude meter; relay on macOS and Linux only)
    "from the end of their newest session files, and, for the status line relay below, the `statusLine` key of Claude"
    " Code's settings files;",
    "so omher also keeps its own record of the usage Claude Code reports: the `rate_limit_event` in a chat session's"
    " stream-json, on every system, and the `rate_limits` in the status line input of the TERMINALS Claude Code sessions"
    " omher starts, on macOS and on Linux outside an AppImage only, and only for a person who has a status line of their"
    " own.",
    "Each reading is laid over `~/.omher/usage/claude/<account>.json` (the omher account's id, or `default` for Claude"
    " Code's own login) window by window, and the file is replaced through a temporary file that is then renamed:",
    "an older reading changes nothing,",
    "on macOS and on Linux outside an AppImage, a TERMINALS Claude Code whose person already has a status line of their"
    " own when it starts (resolved exactly as the relay resolves it, below) starts with `--settings` holding only a"
    " `statusLine` (and rule 66's `hooks`) whose command is omher's own binary as a relay (`omher --statusline-relay"
    " <account>`),",
    "A person with no status line of their own gets no `--settings` (except as rule 66 says) and no relay, because Claude"
    " Code keeps a row for any configured status line, even an empty one, and nothing on screen may change; their"
    " percentages come from chats only.",
    "(a non-negative integer, a number of at least 1, a boolean; anything else is dropped).",
    "On Windows and inside an AppImage omher adds no `--settings` and no relay,",
    "The relay records the input's `rate_limits` (nothing for an account name omher does not give, never under another"
    " name), then runs the person's own status line command with the same input, through the shell Claude Code uses for"
    " it (`/bin/sh -c`, behind `CLAUDE_CODE_SHELL_PREFIX` when that is set, joined as Claude Code joins it), and prints"
    " its output and exit code unchanged, or prints nothing when they have none;",
    "that command is read only from the `statusLine` key of the project's `.claude/settings.local.json`, then"
    " `.claude/settings.json`, then `~/.claude/settings.json` (`$CLAUDE_CONFIG_DIR/settings.json` for an omher account),",
    "managed (policy) settings, which win over `--settings`, so a `statusLine` set there runs instead of the relay and"
    " omher records nothing from it.",
    "A chat (`claude -p`) session has no status line and gets no relay. The relay starts none of the app, sends nothing"
    " anywhere and reads no token.",
    "On macOS and on Linux outside an AppImage, a TERMINALS Claude Code whose person has a status line of their own also"
    " gets `--settings <json>` holding one key, a `statusLine` that runs omher's status line relay (rule 17), and with"
    " rule 66's switch on a second one, `hooks`;",
    "Without a status line of their own, and on Windows and inside an AppImage, it gets no `--settings`, except as rule 66"
    " says.",
    "Accounts (Settings › Accounts) are the one exception to rules 4, 10 and 17.",
    "a local CLIProxyAPI's Claude logins are listed, read-only, from its auth file names alone",
    "omher never opens those files, never calls CLIProxyAPI or its management API, and never starts a session with, switches to or removes such a login.",
    "The Claude meter also lists the Claude logins of rule 18 by name, each with only its own record;",
    # rule 17: AGY local activity and Hermes state.db API-key usage observability (read-only, no symlinks, no secrets)
    "For Antigravity (`agy`), omher also reads, read-only, the newest 32 transcript files modified in the last 7 days"
    " under `~/.gemini/antigravity-cli/brain/*/.system_generated/logs/transcript.jsonl` (bounded tail-reads, skipping"
    " symlinks, never reading auth files or tokens and making no network calls), tallying only local 24-hour and 7-day"
    " token and turn counts and the latest model name, with no fabricated quota percentage.",
    "For API-key usage observability (`api_providers` in `usage.read`), omher also reads `session_model_usage` read-only"
    " from Hermes' local `state.db` files (`~/.hermes/state.db` and `~/.hermes/profiles/*/state.db`, skipping symlinks,"
    " excluding `subscription_included` rows, never reading API keys or secrets and making no network calls), returning"
    " only 24-hour and 30-day per-provider token, call, top-model and recorded-cost aggregates.",
    "The app runs only the CLIs' own status, sign-in and version commands, as fixed argv (`claude auth status --json`, `claude auth login`, `claude --version`,",
    "`codex --help`, `codex login status`, `codex login`, `codex --version`)",
    "and from `--version` only the version number (the first `digits.digits.digits` run with its suffix; never the rest of its text), shown beside the CLI's name.",
    "The browser sign-in happens inside the CLI: omher never asks for, accepts, reads, copies or shows a token or key.",
    "deletes only `~/.omher/accounts/<cli>/<id>/`. An account switch never stops a running session.",
    "Besides rule 21's one GitHub CLI read, rule 24's one `hermes -p <bot> cron create` for the briefing, the Hermes"
    " commands of rules 29 (`hermes -p <profile> gateway restart --detach`), 41 (`hermes -p <bot> mcp"
    " install|login|remove <name>`), 44 (`hermes -p default profile create <name> --no-alias`), 52 (`hermes"
    " computer-use` and `hermes tools enable|disable computer_use`), 71 (`hermes -p <bot> config set fallback_providers"
    " <list>`), 123 (`hermes -p <bot> config set agent.clarify_timeout <seconds>`), 73 (`hermes -p <bot> auth list`), 74 (`hermes kanban list|show|comment|unblock`), 109 (`hermes kanban create`), 76 (`hermes -p default"
    " profile delete -y <name>`), 78 (`hermes -p default config get gateway.profile_routes --json` and `hermes -p"
    " default config set gateway.profile_routes <list>`) and 105 (`hermes -p default machines --help`, `hermes -p"
    " default machines list --json` and `hermes -p default machines add|allow|deny`), rules 126's and 127's reads of a bot's settings with Hermes' own Python (a fixed script each), and the read-only `omh` of rules"
    " 43, 44 and 77, the only"
    " program the bridge runs is `git`, for reads"
    " (`worktree list`,"
    " `rev-parse`, `status`,",
    # rule 10: no inherited git redirection reaches a read, and a read never fetches (_git's env, _GIT_REDIRECT)
    "Each read runs without the git redirection omher may have inherited (`GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE`,"
    " `GIT_COMMON_DIR`, `GIT_OBJECT_DIRECTORY`, `GIT_ALTERNATE_OBJECT_DIRECTORIES`, `GIT_NAMESPACE`, and config added"
    " through `GIT_CONFIG_PARAMETERS` or `GIT_CONFIG_COUNT`), so it answers for the folder asked, and it never fetches:",
    "a partial clone's missing objects are not fetched (`GIT_NO_LAZY_FETCH=1`) and no transport is allowed"
    " (`GIT_ALLOW_PROTOCOL` empty).",
    # rule 44: a new bot through Hermes' own profile create, on a press, the name by Hermes' rule, and OMH's templates
    "omher makes a new bot only when the person presses Create under the sidebar `+` › New bot, and only through Hermes'"
    " own command: one fixed argv, `hermes -p default profile create <name> --no-alias`, with only two optional flags"
    " the bridge takes, `--isolated-auth` and `--description <role>`; New bot sends only the role (when the person wrote"
    " one), never `--isolated-auth`, so a new bot shares the main bot's logins (Hermes' default),",
    "The role is the one line the person typed (control characters and line breaks refused, at most 200 characters,"
    " never starting with `-`), checked again by the bridge and passed as one argument after `--description`; no other"
    " flag of Hermes' create is ever passed, never `--clone`, `--clone-all`, `--clone-from` or `--clone-channels` (two"
    " profiles on one messaging bot token collide).",
    "This follows the owner's answer (D1, 2026-11-23) that omher may create a Hermes profile on a button press.",
    "`-p default` makes the main profile the one Hermes creates from, whatever Hermes' sticky `active_profile` names.",
    "What Hermes itself does on that create: the new profile copies the default profile's keys and model (Hermes'"
    " default, `mirror_launch_credentials`), Hermes may make it through the default profile's running gateway instead of"
    " in its own process, and it seeds its bundled skills;",
    "With `--no-alias` no alias is written, so the press writes nothing outside Hermes' home; the page shows Hermes' own"
    " `hermes profile alias <name>` for the person to run if they want one.",
    "The name is checked against Hermes' own rule (`validate_profile_name`: the page trims and lowercases it, then"
    " `^[a-z0-9][a-z0-9_-]{0,63}$`, and not `hermes`, `default`, `test`, `tmp`, `root` or `sudo`), not a profile"
    " `omh apply` refuses (`omh-tui`, oh-my-hermes' own TUI profile, which never gets OMH's skills), and refused when"
    " anything of that name is already under `profiles/`, before anything runs; it is one argument.",
    "one at a time, stopped with that group after 330 seconds, Hermes' own 300 seconds for a create it runs through"
    " the default profile's gateway plus 30; that stop does not reach a create the gateway is running.",
    "above Create the page says the new bot copies the main bot's API keys and model, and names no logins.",
    "omher counts the bot made only when Hermes exited 0, printed its own `Profile '<name>' created at` line",
    "A run that was stopped, or that left the folder or a `profiles/.<name>.staging-<pid>` folder without that finish,"
    " is could not confirm: the page names what may exist and the command to check, `hermes profile list` (never run by"
    " omher), and lists, applies and sends nothing.",
    "omher writes no file in the profile.",
    "Once Hermes has made the bot, the bridge runs OMH's own `omh --hermes-home <Hermes root> apply --profile <name>"
    " --json` once (`run_omh_apply`, rule 43's `omh` and limits, stopped after 120 seconds), which turns oh-my-hermes on"
    " in that one new profile: `omh setup` and `omh update` never do that, and the press is the person asking for it;"
    " when it fails the page names the command.",
    "For the gallery this rule allows rule 43's `OMH_READS` table one more entry, `omh --hermes-home <Hermes root> profile"
    " bot-templates --json` (`bots.templates`), run only through `run_omh_read` under rule 43's limits, only when the"
    " person opens New bot;",
    "built from the template id alone, and only once rule 19's skill read shows that bot has the `omh-bot-template` skill;",
    "the page says so and sends nothing until the person presses Apply template, which the bot's page also offers later.",
    "A confirmed create still shows Hermes' own `⚠` lines; when one says a setup step failed (skills not seeded, keys"
    " or model not copied), the template waits on the bot's page and nothing is sent.",
    "The bot first shows its plan for the template and changes nothing until the person says yes in that chat, then"
    " applies it with its own tools and approvals, every schedule paused; omher writes no persona, creates no job and"
    " connects no app for it. A bot on another computer is never made this way.",
    "outside rule 93's ship row omher never commits, checks out, pushes or edits a repository.",
    "and OmO's subagent records (`~/.omo/agent/projects/*/senpi-task/tasks/st_*.json`, never the subagents' own"
    " transcripts under `children/`).",
    "so for a session's own folder omher also reads `<that folder>/.omo/senpi-task/tasks/st_*.json`, the same records"
    " and nothing else in `.omo`, never a symlinked `.omo` or `senpi-task`, and never another folder's.",
    "An OmO session chat reads the same records for one more thing: when OmO's `task` result names a subagent's"
    " task id but not its answer, it reads that one record (`st_<task id>.json`, from the same folders and under the"
    " same rules, read-only, and only a record of that session)",
    "omher starts a terminal program only when the person asks for a session (TERMINALS `+`), and, besides rule 68's"
    " `ssh`, only one of a fixed allow-list: `claude`, `codex`, `omo`, `dsh`, `omh`, `pi`, `omp`, `grok`, `opencode`, `gemini`, `qwen`, `kimi`, `copilot`, `cline`, `agy`, with no arguments,",
    "A chat session starts the same program with its fixed structured-mode arguments from the allow-list",
    "(`claude -p --input-format stream-json --output-format stream-json --verbose --include-partial-messages"
    " --permission-prompt-tool stdio --replay-user-messages`, `codex app-server`, `omo --mode rpc`, `pi --mode rpc`, `omp --mode rpc`, `opencode acp`, `gemini --acp`, `qwen --acp`, `kimi acp`, `copilot --acp`, `cline --acp`, `agy acp`) on pipes;",
    "The last six are the generic Agent Client Protocol agents (`agy` is Google's Antigravity CLI): each is one fixed row of the shell's own list (`acp_agents.rs`:",
    "An Agent Client Protocol agent (OpenCode and those six) gets no such argument: omher sends the conversation id it reported",
    "omher never sends the protocol's `authenticate` (Cline's opens a browser by itself) and never asks for, takes or shows a key.",
    "These rules are read when the session starts; a deny added later applies from the next session.",
    "an unknown mode refuses, but an unchanged custom agent is allowed.",
    "refuses before the second listing, so the trusted config channel cannot cause the CLI to read a project-named file or variable.",
    "Gemini CLI, Qwen Code, Kimi Code, Copilot CLI, Cline and Antigravity get no extra variable and no rule check:",
    "Besides the fixed list, omher starts a program the person added on the Agents page (Settings › Agents) and confirmed,"
    " exactly with the arguments shown on the card, through ACP on pipes: the confirm card that shows that exact command is the only way an entry is written,",
    "into one file in omher's own folder, `~/.omher/custom-agents.json`, never a CLI's config;",
    "skips and never runs an entry that fails, starts it with no shell (a Windows `.cmd` or `.bat` shim is refused),"
    " adds no variable and no rule check, continues its conversation only inside the protocol, and refuses `opencode` and `kilo`;",
    "a bot may propose such an agent only as an `omher-agent` block in its own reply in its main chat or a Hermes folder chat"
    " (never tool output, a Slack or Discord session, or a SESSIONS agent's chat), which becomes a chip that opens the same card,"
    " checked again by the shell and stricter (no shell, interpreter or built-in program), so a bot never writes the file or starts the program itself.",
    "and tells the agent at `initialize` that omher offers no file reading or writing and no terminal,",
    "OpenCode also gets one environment variable, `OPENCODE_CONFIG_CONTENT`, holding ask rules for its `bash` and `edit` tools",
    "right before the chat, the shell runs `opencode agent list` (that one fixed argument, in the same folder, with the same environment, on pipes, nothing on stdin, at most 30 seconds)",
    "so allow becomes ask, ask stays ask and deny stays deny, for blanket and pattern rules alike;",
    "OpenCode is not started and the chat says so in one sentence; omher reads and writes none of OpenCode's own files,",
    "never its always-allow.",
    "the only other arguments are one that continues a conversation, with an id the shell checks is a UUID:",
    "`--resume <id>` for Claude Code, `--session <id>` for OmO.",
    "A Claude Code chat also gets `--add-dir <home>/.omher/session-files/<session id>`: exactly that session's own"
    " attachment folder (rule 26), passed as one argument, never a parent folder and never the home folder;",
    "the shell makes that folder before Claude Code starts (Claude Code honours only a folder that exists then),"
    " so reading a file the person attached needs no approval card, while a read anywhere else outside the"
    " session's folder still asks.",
    "The UI sends only the session id (`s` and digits), never a path;",
    "DSH is DeepSeek Harness only:",
    "never another `dsh` on PATH.",
    "A DSH chat runs one `dsh --profile headless --patch <home>/.omher/dsh/headless.patch.yml --json -` per message on pipes,",
    "and continues with `--session-id session-<uuid>`, an id the harness reported (when the harness no longer has that session, the same message is sent once more without it, as a new session, and the chat says so); it has no terminal view.",
    "omher never reads a key and never changes `~/.dsh`.",
    "The UI sends an agent id, never a command line or arguments; the shell refuses any other id.",
    "The process is stopped when its session is closed and when the app exits, except as rule 69 says.",
    "omher runs one installer, and only when the person presses Install on the first-run screen that appears because Hermes is missing,",
    "or, for a person who has Hermes but not oh-my-hermes (no `omh` found), when they press Install in the popover of the sidebar's \"!\""
    " (oh-my-hermes is not installed; the SESSIONS `+` menu's \"Add oh-my-hermes\" line only opens that popover):",
    "so a person who has Hermes but not `omh` gets the same row named Hermes, with no terminal view, and omher never starts `hermes` or any"
    " other program for it.",
    "The command is fixed in the shell; nothing from the page reaches it.",
    "omher shows a file from disk only when the bot named it in a `MEDIA:` line of its own answer,",
    "omher reads OMH dag run records (`<omh home>/runtime/dag/*/*.json`) and their handoff files only for runs whose\n    session is in the bot's own `state.db`",
    "never settles, retries or cancels a run; the Plans tab (these runs, listed as plans) is read-only.",
    "an opened card shows the run's goal criteria (OMH's `criteria`, each an id and one clipped line with token-like text"
    " masked) and its nodes' pull requests through the same `runs.get` and `runs.prs`",
    "A repaired verifier keeps the plan running until it checks the work again. A failed recheck remains an open failure.",
    # rule 14: each criterion's recorded status (the verify node's own words, OMH's rule; no verdict, no receipt)
    "From those same records omher also reads what each verify node's attempts recorded for the run's criteria (an"
    " attempt's `criteria`: the status words `met`, `unmet` and `unobserved`, never the evidence text or anything else of"
    " the handoff).",
    "For checked criteria it also reads `criteria[].check`, the matching entry in that attempt's `observed_criteria`"
    " and the run's `backend` from the same record.",
    "Each criterion follows OMH's `criteria_view`: the newest read naming it wins (only the last attempt of a"
    " verify node that is not superseded counts, whatever its outcome), with the node and attempt number only when"
    " read.",
    "Without a read it is `unchecked`. For a criterion with a `check`, a reported `met` is `unobserved` unless"
    " that same attempt was accepted and its `observed_criteria` records a pass for the same check with a tree"
    " digest. On a remote backend such a criterion is `unobserved` even before a read, unless explicitly `unmet`.",
    "The plan card and the run's header in the Plans tab add how many are met (`2/3 criteria met`), and a verify"
    " node's drawer lists what its last attempt read.",
    "omher sends no check command, digest or evidence label, never presents these statuses as CI, review or merge"
    " evidence, derives no goal verdict from them and reads no runner receipt.",
    "A bridge that sends no status (an older one on another computer) leaves the criteria as plain lines; the page never"
    " makes one up.",
    "For the Plans graph omher also reads, never writes, Hermes' delegate_task folders",
    "and uses only the records written by the bot's own sessions.",
    "The bridge passes on the `subagent.*` events Hermes sends on the bot's own chat",
    "it never passes a subagent's thinking text, and omher never assigns, steers or stops a subagent.",
    "the CLI agents' own session files on this machine",
    "never a prompt or a message body, skips symlinked folders and files, and never starts, resumes or stops a CLI session.",
    "For a SESSIONS row omher reads the same files for one more thing, the title of the conversation that row runs",
    "and from the same Claude Code transcript the model id of its last main-thread reply and the time of its first stamped line, each taken only from that line's own top-level fields (never a key inside a message or a tool result),",
    "A `claude`, `codex` or `grok` session gets one more environment variable, the home folder of the account",
    "omher's own `active.json`; \"This computer\" adds nothing, and no login file or token is read for it.",
    "A chat session of the same agent gets the same single variable from the same lookup, and nothing else.",
    "a Claude Code, Codex, OmO or DSH chat that was running starts again by itself in the same folder, continuing its own conversation,",
    "and any other session that was running comes back paused until the person presses Resume, except as rule 69 says; nothing starts twice.",
    "A session started again this way may name the account it ran with, which the shell uses only while that account's folder still exists,",
    "For the composer's `$` skill picker omher reads, never writes, the bot's own skill files",
    "then the folders the profile's `config.yaml` names in `skills.external_dirs`, where oh-my-hermes registers its skills",
    "pressing it puts the model-setup skill's `/command` and one sentence into the composer, and nothing is sent;",
    "omher restarts and reloads nothing and runs nothing for it.",
    "omher asks that gateway's own `plugins.manage` `list` (rule 25) and reads only whether the `omh` row is enabled",
    "It follows the profile's symlinked skill folders and files as Hermes' own skill scan does, reads each real folder once",
    "reads only the first 8 KB of each `SKILL.md` and keeps only the `name` and `description` of its frontmatter,",
    "A picked skill reaches the bot as `/name` at the start of the text the person sends, through the same `chat.send`;",
    "omher updates itself only through Tauri's updater, and only from one fixed address:",
    "It installs a build only when its signature matches the public key pinned in `tauri.conf.json`.",
    # rule 20: found, downloaded on Download only, installed on Restart or at the person's quit, skipped per version
    "only says that a newer version exists; nothing is downloaded until the person presses Download.",
    "holds it in memory until it is installed or omher ends (about 10 MB on macOS, 8 MB on Windows, 90 MB for the"
    " AppImage); omher writes it nowhere on disk. Cancel stops the download and leaves nothing behind,",
    "one whose install may ask for an administrator's password (a macOS app the person cannot write, an MSI install)"
    " installs only on Restart to update, never at quit; a macOS copy run from its disk image or under App Translocation"
    " (a read-only volume) downloads nothing and says to move omher to Applications first; and a `.deb` or `.rpm`"
    " install or an unknown layout downloads nothing and only names the new version with a link to its release page.",
    "leaves `~/.omher/update-failed.json`, owner-only, holding only the version, a reason code and the error's first"
    " line with the home folder masked;",
    "On Windows that failure also starts omher again on the version it has, into what was saved, and nothing is"
    " downloaded or installed by itself then.",
    "It installs only the bytes the shell holds, never anything the page names, and only on the person's Restart to"
    " update, after the confirm, with what is open saved first as the tray Quit saves it (rule 36: the resume snapshot"
    " and every terminal's history, once, while the terminals still run;",
    "or, after the person's Later, at their next explicit quit (rule 36), as the last step of the exit path after every"
    " pty and the bridge have stopped, and on Windows without starting omher again.",
    # rule 20: a Later update never installs as the operating system ends omher (session_end.rs `ended_by_os`)
    "It never installs as the operating system ends omher (a logoff, restart or shutdown, or an installer closing"
    " omher); the next launch downloads that version again and says so.",
    # rule 20: the page's capability checks and does nothing else
    "The page may only ask the updater whether a newer version exists (the `updater:allow-check` permission, nothing"
    " that downloads or installs);",
    "Skip this version is kept only on this computer, in the page's own storage, and hides that version and older ones"
    " until a newer one is published; a manual check shows it anyway.",
    "After an update launches into a new version, omher shows a bundled What's new dialog once (also re-openable from"
    " Settings › General) with no network call and records only that version string in the page's own storage"
    " (`omher.whatsNew.shown`).",
    "For the Plans graph the bridge asks the person's own GitHub CLI for the state and check result of a pull request a"
    " plan node names",
    "with one fixed read: `gh pr view <number> -R <owner>/<repo> --json state,isDraft,mergedAt,url,statusCheckRollup,headRefOid`.",
    "This is the bridge's only `gh` read; rule 40 uses the same read for threads, and rule 93's `gh auth status` and"
    " `gh pr create` are its only other `gh` argv.",
    "it never asks for a title, a body or an author, and never reads a check's name.",
    "at most 4 calls run at once and at most 30 start in any minute, for plans and threads together, of which threads"
    " take at most 20",
    "Tasks (the sidebar's Tasks row and the Tasks page) list open issues and pull or merge requests read-only,"
    " through the person's own GitHub CLI (`gh`) and GitLab CLI (`glab`) under their own logins:",
    "The only argv are `auth status` (only its exit code is read; its output, which can name a token, goes nowhere:"
    " it is never piped to omher),",
    "Without a chosen GitHub account (\"이 저장소\" read as gh's active account) and for `glab`, omher passes no token,"
    " asks for none and shows none.",
    "The token exception, to rules 5, 10 and 18's \"omher reads no token\": for a chosen GitHub account, whether or not gh"
    " has it active (which one is active can change under omher at any time, from any shell), omher reads that account's"
    " token with `gh auth token --hostname <host> --user <login>` only to pass"
    " it, with `GH_HOST`, as `GH_TOKEN` (`GH_ENTERPRISE_TOKEN` for a GitHub Enterprise Server host) in the environment"
    " of that one `gh` call; it reads it again for every call and never stores, caches, logs, shows or sends it, never"
    " puts it in an argv or an error line, and wipes the copy it keeps for the call when that call ends",
    "(a few short-lived copies inside the runner and std's `Command` are freed without being wiped).",
    "Every `gh` child of the \"나\" scope and Settings › Accounts (the account list, `gh auth token` and every call as an"
    " account) takes any `GH_TOKEN`, `GITHUB_TOKEN`, `GH_ENTERPRISE_TOKEN` or `GITHUB_ENTERPRISE_TOKEN` omher inherited,"
    " and `GH_DEBUG`, `DEBUG`, `GH_PAGER` and `PAGER`, out of its environment,",
    "When gh's list shows an account changed (made active or not, failing, gone), what was read as it is dropped.",
    "only a chosen account on the repository's host, github.com, is offered or used for \"이 저장소\", which the shell"
    " checks again; a \"나\" row's drawer is read as that row's account on that account's own host.",
    "omher never runs `gh auth switch`; only gh's own sign-in of rule 18, which the person runs and answers, makes the"
    " account it signs in gh's active one, as gh always does.",
    "omher never comments, closes, assigns, labels, merges or edits anything on GitHub, GitLab or Linear.",
    "The \"나\" scope adds only these gh argv: `auth status --json hosts` (of each account only its host, login, active,"
    " state, error and scopes are read, the error kept as one fixed word; never `--show-token`),",
    "`api graphql -f query=<one fixed query>`, whose text is a constant in the shell (`STATUS_QUERY`:",
    "it makes at most 27 search requests a minute per account, under GitHub's 30 (a search of more than 100 rows counts"
    " one per 100 it asks for), and a rate-limit answer shows \"try again soon\", not a failure.",
    "and for \"나\" only an account id, a section word (`review`, `authored`, `assigned`, `mentions`) and a page number;",
    "Settings › Accounts also has a GitHub section: the GitHub accounts the person's `gh` is signed in to,",
    "\"Add\" keeps an account in omher's own setting (`omher.tasks` on this computer: its host, login and a colour,"
    " nothing else), \"Remove\" takes it out of omher's list only, and omher never writes gh's config, its keyring or"
    " its active account.",
    "A token-like string (also one broken over lines) inside an item's own text (title, label, description, comment,"
    " check name) or a CLI's error"
    " line is shown as `••••`, in the list, the drawer, the error line and the text \"Start in thread\" sends, by omher's"
    " one masker (the patterns in `apps/omher/src/lib/secrets.json`, read by the desktop shell, the page and the"
    " bridge's `mask_secrets` alike).",
    "For Linear omher holds no key. The bot's `config.yaml` is the file the bridge already parses whole (and keeps"
    " parsed) to find the bots, for every op; for `tasks.linear` it runs that file through a YAML event reader of its"
    " own, and the only values that leave"
    " that parser are the server names under `mcp_servers` and each one's `enabled`, read as Hermes reads it (on, off,"
    " or a value Hermes would not take): a header, env or args value (or a url or auth) is never copied out of it.",
    "The Tasks/Linear path adds nothing to that and returns, caches and shows only that: the first server whose name"
    " has `linear` in it and"
    " whether it is turned on, so a server is Linear by its name alone; it never sends, logs, stores or displays any"
    " other value of the file,",
    "Besides the TERMINALS agents, the status line command a TERMINALS Claude Code runs through omher's relay (rule 17),"
    " omher's hook relay that such a Claude Code runs from omher's `--settings` (rule 66),"
    " omher's own keeper of the TERMINALS programs on Restart to update (`omher --terminal-keeper`, rule 69),"
    " the GitHub and GitLab CLIs' read-only lists of rule 33 and gh's own sign-in of rule 18 (in a panel tab, below) and"
    " the `ssh` of a TERMINALS row on another computer (rule 68),",
    "A panel tab runs one other program: gh's own sign-in (`gh auth login`, or `gh auth login --hostname <host>`) when"
    " the person asks for another GitHub account in Settings › Accounts (rule 18);",
    "the page sends only that host, checked as a lowercase DNS name, and a size (`gh_login_start`), the program is the"
    " `gh` found on this computer, it starts in the home folder, omher types nothing into it,",
    "This is the one exception to rules 5 and 10: the request is `gh`'s own, under its own login; omher passes no token,"
    " reads none and changes nothing on GitHub.",
    "An answer is kept 5 minutes, a call is stopped after 3 seconds,",
    "The app opens such a pull request's page in the browser only when the person clicks its number.",
    "omher draws a link in a message as a link chip from its address alone: it fetches nothing from a link"
    " (no preview, title or oEmbed request).",
    "of the bot's own messenger sessions in its `state.db` (`links.places`), never a message.",
    "A link opens only when the person clicks it. Bot Chat previews websites under rule 112.",
    "112. A click on a Bot Chat or thread attachment opens the right panel.",
    "A link in a SESSIONS terminal's output follows the same rule, whether omher found the address in the printed text"
    " or the program marked it as a hyperlink itself (OSC 8):",
    "A plain click opens nothing, and the terminal library's own confirm-and-open path for marked hyperlinks is never used.",
    "How terminals look and behave (themes, font, cursor, scrollback, renderer, those two clipboard switches, and one"
    " custom theme) is one record in this computer's storage for the app (`omher.term`). omher reads no other program's"
    " terminal settings or theme files, with one exception: on macOS, Settings › Terminal › Import from… reads, only when"
    " the person presses it and picks the app, exactly one of two fixed files,",
    "The read is read-only, refuses a symlink (opened with `O_NOFOLLOW`) and a file over 8 MB, and hands the page only the"
    " parsed profiles (at most 64: a name, `#rrggbb` colours and a font name and size), never the file.",
    "omher never writes to either file and never reads them again by itself.",
    "The page shows that list and sends back only an id (`shell_start`'s `shell_id`: `powershell`, `pwsh`, `cmd`,"
    " `gitbash`, `wsl` or `unix:<path>`), which the shell looks up in the list again when it starts the shell;",
    "no path, argument or command line is ever sent by the page.",
    "When the person closes a running TERMINALS row, its program is stopped after an undo window counted from the close"
    " (Settings › Terminal › Undo window after closing: Off, 5 s or 10 s, 10 s by default),",
    "the shell reads one filesystem statistic of the volume that holds the home folder once a minute",
    "It opens and reads no file, runs no program and deletes nothing. The page hears `disk-level`",
    "Quitting is always explicit: tray Quit, ⌘Q / the app menu Quit, or the updater's restart, and each goes through the"
    " one exit path that stops every pty and the bridge, except as rule 69 says. If no tray icon can be made, the close quits.",
    # the session end (session_end.rs): no new program and no automatic save from the start of a quit
    "From the moment a quit begins (the tray Quit, ⌘Q, Restart to update), and from Windows' question whether the"
    " session may end (logoff, restart, shutdown), omher starts no new program (every process the shell starts asks one"
    " gate first, the system opener's included; the only programs started after it are the installer of an update the"
    " person took, on Restart to update or at their own quit after Later, and omher's own relaunch after an update)",
    "and for at most two minutes after a quit or thirty minutes while Windows' question is unanswered; the tray Quit,"
    " Restart to update and Windows' question first stop those automatic saves, then ask the page to save both once,"
    " while the terminals still run, and wait at most 3 s for it.",
    "A terminal closed in that time keeps its history file unless the end is called off, which removes it.",
    "While the session ends on Windows, omher's own programs start with the system's critical-error box turned off; the"
    " programs the person runs in a terminal keep the default and their own dialogs.",
    "omher also keeps where and how big the main window was, in one file, `~/.omher/window.json`, which only the desktop"
    " shell writes:",
    "and nothing about what the window shows. It is written owner-only (0600 on macOS and Linux) through a new temporary"
    " file renamed into place,",
    "The shell reads it once, to make the window: a missing file, a symlink, a file over 4096 bytes, bad JSON, another"
    " version, a wrong type, an unknown key or a number out of range reads as no file, and the window opens as before.",
    "The saved corner is used only when the window's centre lies on a display connected now;",
    "On Windows, where each display has its own scale, a window that the window library would place on another display"
    " from the saved corner is made hidden on the saved display, moved to the saved corner and then shown.",
    # rule 36: after an unclean end the person chooses what comes back (run_mark.rs, src/app/restoreAsk.ts)
    "omher also keeps one file that says it is running, `~/.omher/running.json`, which only the desktop shell writes: at"
    " start-up, owner-only (0600 on macOS and Linux) through a new temporary file renamed into place (its folder synced"
    " after the rename on macOS and Linux), holding only the version that wrote it, when that run started and when the"
    " earlier runs that also ended uncleanly started (at most four, each within ten minutes).",
    "Only the omher holding an exclusive lock on `~/.omher/running.lock` for its whole life (`flock` on macOS and Linux,"
    " the file opened without sharing on Windows; the system lets go of it however the process ends) reads, writes or"
    " removes it; another omher started beside it reads a clean end and leaves the file alone.",
    "Every orderly end removes it: the one exit path every quit takes, and on Windows the session end's question once the"
    " page has saved for it (it is written again if that end is called off).",
    "a missing file, a link, anything but a regular file (on macOS and Linux opened without following a link or waiting on"
    " a FIFO, and checked again once open), a file over 1024 bytes, bad JSON, another format, a wrong type or an unknown"
    " key reads as a clean end, and omher restores as before.",
    "The page learns how the last run ended only through the main window's initialization script, before its first"
    " script runs, and nothing about it leaves the computer.",
    "After such an end, and only when the resume snapshot holds TERMINALS rows, the page restores everything else at once,"
    " as a clean start does, and holds those rows back, starting nothing for them until the person answers one card",
    "every row is ticked, or none after two such ends within ten minutes, which the card says; Restore selected and"
    " Restore all bring the chosen rows back through the same restore a clean start runs, pruning nothing that came back;"
    " the rows not brought back (the unticked ones, or every row on Start fresh) keep their history and files for the"
    " undo window closing a row has (rule 11), during which Undo asks again about them, and then go as a closed row's"
    " history, files and Program Resume record go (unless the session is ending then, when they stay held and the"
    " question waits for the next start); Decide later (Esc) restores and removes nothing of them, and the question"
    " waits in Needs you and at the next start until it is answered.",
    "omher holds one OS assertion against idle system sleep: `PreventUserIdleSystemSleep` on macOS, `ES_SYSTEM_REQUIRED`"
    " on Windows, nothing on Linux.",
    "It never prevents lid-close sleep or display sleep, needs no privilege, and the page sends edges only.",
    "Settings › Providers \"Add key\" may open the person's own system terminal running exactly"
    " `hermes auth add <provider> --type api-key`, only when the person picks a provider.",
    "The chat's connect block may open the same terminal running exactly `hermes auth add <id>` (no `--type`: Hermes"
    " runs that provider's own sign-in) for two ids only, `openai-codex` and `nous`, a fixed list the desktop shell"
    " checks, only when the person picks one; any other id is refused (`anthropic` too: Hermes' Claude sign-in answers"
    " only on Claude Max with purchased extra-usage credits, so an Anthropic key goes through \"Add key\"), and the"
    " terminal runs nothing else.",
    "A bot's page (Settings › Bots › the bot, Where to reply › Advanced: its own app) may open the same terminal running"
    " exactly `hermes -p <bot> gateway setup`, from Enter the token in the terminal on its Slack, Discord or Telegram row,"
    " only for a bot on this computer and only on the person's press; the bot id is checked against Hermes' profile id"
    " rule `^[a-z0-9][a-z0-9_-]{0,63}$` and passed as one argument, and Hermes asks there which platform and for its bot"
    " token and stores both itself: omher never sees the token.",
    "New bot opens no terminal:",
    "asks whether the bot can answer through Hermes' read-only `setup.runtime_check` on that bot's gateway (`bots.ready`).",
    "sets it through the same `chat.set_model` the model menu uses; it writes no config itself.",
    "The provider id is checked against `^[a-z0-9][a-z0-9_-]{0,40}$` and passed as one argument;",
    "Hermes asks for the key in that terminal and stores it itself: omher never sees the key.",
    "never runs this in its own pseudo-terminal, so no keystroke passes through omher.",
    "There are nine exceptions. The first two are a bot's automations and plugins, which omher changes only by asking"
    " that bot's own gateway (rules 24 and 25); omher writes no file of either itself, with one exception of its own:",
    "never signals a process (the exceptions are its own runs past their time, stopped through `_stop_run`, which only"
    " three functions call: `_run_hermes_argv`, for rule 41's `hermes mcp` run, rule 44's `hermes profile create` run,"
    " rule 52's computer-use runs, rule 71's `hermes config set` run, rule 73's `hermes auth list` read, rule 76's"
    " `hermes profile delete` run and rule 78's `hermes config get` and `hermes config set` runs, `_run_omh`, for rule 43's, rule 44's and rule 77's `omh` reads and rule 44's `omh apply`, and"
    " `run_hermes_kanban`, for rule 74's `hermes kanban` runs), never calls a service manager",
    "The fourth is a new bot (rule 44): on the person's press, Hermes' own `hermes -p default profile create <name>"
    " --no-alias` makes a new profile with its folder and files, and OMH's own `omh apply --profile <name>` turns"
    " oh-my-hermes on in it; omher writes none of them, and it changes no profile"
    " that already exists.",
    "The third is a bot's MCP apps (rule 41): on the person's press, Hermes' own `hermes -p <bot> mcp"
    " install|login|remove <name>` writes that profile's `config.yaml` `mcp_servers`, its `.env` and its `mcp-tokens/`;"
    " omher itself writes none of them.",
    "omher changes a bot's automations only through Hermes' own `cron.manage` on that bot's gateway (`add`, `pause`,"
    " `resume`, `remove`), only when the person presses a button.",
    "It reads `cron/jobs.json` and never writes it;",
    "Running or editing an automation is a chat message to the bot:",
    "omher never imitates an edit by removing and adding a job.",
    "A job whose script is the channel-watch collector (`channel_watch_<watch>.py`) is listed as a watch:",
    "the newest 20 run records Hermes keeps in `cron/output/<job id>/`, bounded, read-only and never through a link.",
    "A job whose `script` or `monitor_script` is one of OMH's other watch collectors (`pr_watch_<watch>.py`,"
    " `api_watch_<watch>.py`, `google_watch_<watch>.py`, `vault_watch_<watch>.py`) is listed as a watch the same way,"
    " without a config read;",
    "`cron/output/<job id>/monitor_last_output.txt`, the same way, and shows its `error reason=<code>` line (or a"
    " `next=stop_watch` reason other than a watch's normal end, `merged`, `closed` or `deadline`) as why the watch"
    " cannot read.",
    "+ New watch only sends one sentence the person filled in to that bot's chat and opens it; it creates no job itself,",
    "The one exception is the briefing: once per bridge run, after its first bot list, for each bot on this computer",
    "whose profile `.env` names `SLACK_BOT_TOKEN` (the key name only: the value is never read)",
    "`hermes -p <bot> cron create --name omher-brief --script channel_watch_omher-brief.py --deliver bot-chat:<bot>"
    " --continuity \"every 15m\" <the fixed briefing prompt>`",
    "When the person removes that job in Automations, omher adds the bot to `~/.omher/brief-optout.json` (omher's own"
    " folder) and never sets it up again.",
    "omher sets up exactly one briefing job by itself (rule 24), writing only the collector copy"
    " `scripts/channel_watch_omher-brief.py` and its config `channel_watch/omher-brief.json`",
    "rule 24's one `hermes -p <bot> cron create` for the briefing, the Hermes commands of rules 29 (`hermes -p <profile>"
    " gateway restart --detach`), 41 (`hermes -p <bot> mcp install|login|remove <name>`), 44",
    "omher changes a bot's plugins only through Hermes' own `plugins.manage` on that bot's gateway (`list`, `toggle`,"
    " `inspect`, `install` from the curated catalog by name, `update`, `remove`), only when the person presses a button,",
    "`install` carries the pin `inspect` returned.",
    "never installs from a Git URL or `owner/repo`, and never edits config itself.",
    "A refused install is read from Hermes' reason code (`exists`, `source_moved`), never from its message.",
    "Files the person attaches in a SESSIONS chat (paste, the + menu, a drop on the chat) or drops on a session's terminal"
    " or on a bottom-panel terminal (saved under `~/.omher/session-files/s0<the shell's id>/`, removed when that pane"
    " closes) are saved by the desktop app under omher's own folder, one folder per session:",
    "`~/.omher/session-files/<session id>/<n>-<name>`, never in the project folder and never in a Hermes profile;",
    "The shell reads back only plain files in that folder (no links, no other path), and the page never names a file outside it.",
    "A session's folder is removed when the session is closed, and the folders of sessions that are no longer in the list"
    " are removed when omher starts.",
    "An oh-my-hermes session takes no files: rule 3 keeps files to a bot's main chat.",
    # terminal parity (2026-11-19): split panes, prompt marks / OSC 7 / OSC 9;4, images and Kitty keys, the paste
    # confirm, terminal history and the Claude Code / Codex conversation ids a TERMINALS session continues
    "each started by the same `shell_start` only when the person splits a pane,",
    "When the app starts, the page asks the shell once for this computer's name (`host_name`, read from the system, no"
    " program run), which it uses only to accept OSC 7 folders from this computer in any terminal (below); it is not"
    " kept or sent anywhere.",
    # the agents beyond Claude Code and Codex that a restart continues (rule 11, harness resume)
    "a new Claude Code, Gemini CLI, Qwen Code, Grok, Copilot CLI or pi terminal gets `--session-id <id>`, a random UUID"
    " omher makes and keeps with the session once its CLI started,",
    "Restart on such a session that has ended and has its conversation id continues it the same way.",
    "OpenCode, Kimi Code, Cline, oh-my-pi and OmO terminals get no id: their CLIs make it and keep it where omher cannot"
    " tell one terminal's from another's, so they come back paused and start on Resume as a new conversation, as before.",
    "A Claude Code conversation with no file that nobody used (no key was pressed in it and it has no title of its own;"
    " Claude Code writes the file on the first message) is not continued: its terminal starts again with `--session-id`"
    " and the same id, and when Claude Code refuses that id as one it already has (`Session ID <id> is already in use`),"
    " the terminal continues it with `--resume` instead, once.",
    "A used Claude Code conversation with no file (deleted) and a Codex conversation with no rollout are not started: the"
    " row ends as below. When the look cannot tell (a folder it cannot read, an account whose folder is gone), the"
    " conversation is continued.",
    "A CLI started with the conversation id its row kept that prints its refusal of that id (Claude Code's `No"
    " conversation found with session ID: <id>`, Codex's `No saved session found with ID <id>`) and ends with an error,"
    " that ends with an error before the person pressed a key or pasted in its output, or that ends cleanly before such"
    " a key and either before it set up its screen (the alternate screen, bracketed paste, focus reports or Kitty"
    " keyboard flags turned on, or 2 KB of output) or within 1.8 seconds of being started (a fallback for a refusal"
    " omher does not know), or that cannot start, could not continue it: its row keeps its agent and that id and shows it ended or failed instead of going on as the login shell, and an ended"
    " one also offers Start a new conversation, which forgets the id and starts the agent as a new terminal does.",
    "A continued CLI that ends any other way, one that waited for input (a login) and was left later included, goes on"
    " as the login shell without its id, as a new one does.",
    # `--session-id` now goes to the six agents of `TERM_GIVES_ID` (rule 11, harness resume)
    "The page sends only the id; the shell (`sessions::terminal_args`) checks it is a UUID, gives `--session-id` to"
    " those six agents only, never sends both, and refuses every other agent or shape.",
    "omher also listens for three escapes a shell or CLI sends by itself, and puts no hook, script or variable into the"
    " shell for them except as rule 67 says:",
    "(Windows: `powershell.exe -NoLogo`, else `%COMSPEC%`; rule 67 adds its own arguments for bash and PowerShell), in a"
    " pseudo-terminal,",
    "that is an executable file (`-l`); each only when its file exists, and rule 67 adds its own arguments for bash and"
    " PowerShell.",
    "(an argument after it that is no option: `fish x.fish`, `tcsh x.csh`), and is no PowerShell (`pwsh`, `powershell`: on"
    " macOS and Linux it has no job control, so a program it runs keeps its foreground group and is never told from its"
    " prompt),",
    "None of these is kept beyond the open terminal or sent anywhere, and nothing is run, opened or read from the"
    " reported folder.",
    "none of it is sent anywhere, and it is kept only as the terminal history of rule 26.",
    "omher reads only the text being pasted and the terminal's own mode flag for it.",
    "Kitty file and shared-memory transfers, where a program names a path for the terminal to read, are refused.",
    "The Kitty keyboard protocol changes only how keys are encoded for a program that asks for it (`CSI > flags u`)."
    " omher sends no keys of its own and reads nothing new from the program.",
    "On macOS, Cmd with any key is the app's (Copy, Paste and the rest of the menu) and is never sent to the program,"
    " with the Kitty keyboard protocol on or off, except the line-edit keys below.",
    "On macOS, Option with a key that types a plain ASCII sign on the person's layout (@ [ ] { } | \\ ~ on a European"
    " layout) types that sign, with Option as Meta on or off.",
    "A TERMINALS row dragged onto another row of its folder moves there; that order is kept with the rows in"
    " `omher.resume` and starts nothing.",
    "the desktop app writes it, only under omher's own folder, to `~/.omher/term-history/<key>.txt`,",
    "the file is the owner's only (0600), holds at most 2000 lines and 1 MB, is never written or read through a link,",
    "that file is not opened, and only its id (a UUID) is kept with the session so that a restart continues it.",
    "no file is opened, and nothing else is shown, kept or sent; Windows does not do this.",
    "what it restarts is the gateway process that serves that bot, through Hermes' own command:",
    "never one profile's unserve and serve inside the host. The profile is always named, never left to Hermes'",
    "It adds `--yes` only when the person presses \"Restart anyway\" right after Hermes refused because something was running,",
    "omher never stops a bot, never restarts every gateway at once, never restarts anything by itself",
    # oh-my-hermes comes back after a restart (2026-11-20): the omh terminal's one variable, folder.resume's title check
    "A TERMINALS oh-my-hermes (`omh`) session that was running when omher closed also starts again by itself after the"
    " restart (except as rule 69 says), and on Restart, with no arguments; it and a TERMINALS Shell row are the sessions that get one more"
    " environment variable, `OMHER_TERMINAL_LINK=<link id>`",
    "The page sends only that id (a bottom-panel shell gets none); the shell (`sessions::terminal_env`) checks its shape"
    " and refuses it for every other agent, and omher types nothing into the terminal for it but a Shell row's restore"
    " line (below).",
    "an oh-my-hermes session that was running is attached again (`folder.resume`) only by the stored session id"
    " `folder.open` returned and its row kept, and only when that session is a folder chat the bridge made for that folder.",
    # folder.resume's proof is omher's own record, and admission is serialized (review round 1, 2026-11-21)
    "The proof is omher's own record, not the session's title: each `folder.open` adds one entry to"
    " `~/.omher/folder-chats.json` (owner-only, mode 600, replaced whole through a new temporary file;",
    "`folder.resume` takes a session only when that file holds it for this bot and this folder.",
    "the main chat, a thread (even one titled like the folder), a messenger session, a folder chat made before the"
    " record existed or any other id is refused (`not_found`) and nothing is attached.",
    "The same record keeps a folder chat out of `thread.list`, and a folder chat attached in the bridge stays out of"
    " it whether or not its entry is still there.",
    # the record survives other bridges and its own size (review round 2, R2-B1 and R2-B2)
    "Every omher bridge on the computer writes it under `~/.omher/folder-chats.lock` beside it (a file lock, waited for"
    " at most about 2 seconds), so two bridges opening folder chats at once both keep their entry;",
    "when the lock is not free in time or the file cannot be replaced, the chat still opens, the bridge log records the"
    " failure as an error, `folder.open` answers `recorded: false`, and the page keeps no stored id for that row, so"
    " after a restart it comes back paused instead of being refused.",
    "An entry whose chat is attached in that bridge, or made in the last 30 days, is never dropped; of the others the"
    " newest 512 stay, and the oldest of the rest go first while the file would pass the 256 KB the reader accepts.",
    # a chat attached while another bot's write waits keeps its entry (review round 4, R4-B1)
    "A write asks the bridge which chats it holds only when it writes, under the lock, and a chat counts as held from"
    " the moment `folder.resume` starts checking its entry until it is attached or refused, while that check waits for"
    " a write already deciding what to keep; so a folder chat attached while another bot's entry is being written"
    " keeps its entry.",
    "The bridge never writes a file its reader refuses: when even the kept entries do not fit, the file stays as it was"
    " and that write fails the same way.",
    # a thread is omher's own record, never its title; there is no adoption of older unrecorded sessions
    "A thread made with `thread.create` gets an entry in its own file beside it, `~/.omher/threads.json`",
    "so an older bridge that rewrites `split-threads.json` with only the entries it knows never drops it",
    "take as a thread only a session those files hold (or one made in this run), never one only its `omher · ` title"
    " names, so a folder chat, the main chat or a session renamed to that prefix is never a thread.",
    "Nothing else is ever taken in: an older `omher · ` session neither file holds is not a thread and the bridge"
    " never adds it to a record, whatever its title, folder or source, so an older folder chat, renamed or not, never"
    " shows as a thread or in that note.",
    "`folder.open` and `folder.resume` are admitted one at a time per bot, so the cap of open folder chats holds for"
    " requests that overlap, and a `folder.resume` of a stored id already on its way gets that request's answer instead"
    " of a second `session.resume`: nothing is attached twice.",
    # rule 39: a gateway that went away without omher restarting it is looked for, never started
    "looks for that gateway again by itself while omher runs: first after 2 seconds, the wait doubling after each look"
    " up to 30 seconds.",
    "A look only asks Hermes' own `discover_gateway_endpoint` for that bot's profile, which sends `identify` on the"
    " gateway's control socket",
    "Only when it finds a ready gateway does the bridge attach again, through the same `connect_gateway` as rule 4 given"
    " that gateway (`endpoint`), which dials it as it is and never starts one; on a Hermes whose `connect_gateway` takes"
    " no `endpoint` the bridge does not look at all.",
    "It never starts, stops, restarts or signals a gateway, looks only for a bot it attached or tried to attach, and"
    " stops once that bot is attached again.",
    "While a Hermes update holds the install (its `.hermes-update-in-progress` marker in the profile or the Hermes root,"
    " judged by Hermes' own `_update_fenced`, which reads the markers and, only when a stale one is left, briefly tries a"
    " shared lock; it writes nothing) the bridge does not look, as Hermes' own"
    " `ensure_gateway_runtime` does not.",
    # rule 41: the Apps page, through the bot's own `hermes mcp`
    "41. omher adds a bot's app from Hermes' MCP catalog, signs in to it or removes it only through that bot's own Hermes"
    " command, only when the person presses a button on the Apps page:",
    "This follows the owner's answer that omher may run a fixed Hermes command on a button press.",
    "each is a fixed argv with no shell and nothing on stdin, the Hermes root as `HERMES_HOME`, stopped after 300, 330"
    " and 60 seconds, one run at a time per bot.",
    # rule 49 changed the Windows stop from the process itself to its whole tree (taskkill /T /F); rule 41 defers to it
    "a run past its time is stopped with that group (on Windows the process tree, rule 49), then waited for at most 5"
    " seconds: that stop is the one signal omher sends, only to its own run.",
    "and Connect needs it not to be there: Hermes' install replaces a server's whole block and turns it on, so a server"
    " that is already there (on, off or set up by hand), or a config omher cannot read, is never installed over.",
    "Sign in again first asks the person, since Hermes drops the current sign-in before the new one;",
    "when the bot's own config sets a server's sign-in to a device code (`oauth.flow: device`), which Hermes shows only"
    " in a terminal, the page offers no Sign in for it and shows `hermes -p <bot> mcp login <name>` to run there, and"
    " the bridge refuses that sign-in.",
    "the name is checked against `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$` (so it never reads as an option) and must be an"
    " entry of the catalog the bridge has just read, or, for Sign in and Remove, a server in the bot's `mcp_servers`;",
    "so a server in the config shows as added and not checked, and only the bot's gateway (rule 90) makes the page say"
    " connected.",
    "The page says Connected only for a server this status reports connected;",
    "whether Hermes keeps a sign-in for a server it learns from a stat of `<profile>/mcp-tokens/<name>.json`, a file it"
    " never opens.",
    "A state omher cannot read is shown as unknown, never as connected.",
    "omher never runs another `hermes mcp` verb (`add`, `configure`, `test`, `reauth`, `catalog`), never passes Hermes a"
    " value an install asks for, never reads, writes or shows a key or a token (a key typed in Settings › Connections"
    " goes to Hermes under rule 127), never edits `config.yaml`, `.env` or"
    " `mcp-tokens/` itself, and never reloads or restarts anything after a change:",
    "to connect Linear the page opens the Apps page for that bot (rule 41); it lists nothing from Linear itself.",
    "\"Hand to <bot>\" (a TERMINALS row's menu and a split card cell's, a Worktrees row's menu) adds no read: its git"
    " facts are that Worktrees list and one `panel.diff` of a worktree in it,",
    "and a folder inside none of those worktrees goes with no git facts.",
    "The folder is the one the TERMINALS session started in, never a folder its shell reported (OSC 7, rule 11).",
    "Open thread starts the thread as \"Start in thread\" does (rule 33: `thread.create`, then `chat.send` of that"
    " text), and nothing is moved, closed or typed into the terminal.",
    "It is offered only on a Worktrees row of a bot of this computer (never a bot over SSH, whose folders are on another"
    " computer) and only while a bot of this computer is online to take it; with none, nothing is read.",
    "so nothing read from a repository can add a line to the message; a worktree the bridge no longer finds is said to"
    " be gone and nothing is sent.",    "\"Hand to <bot>\" (rule 10) starts its thread the same way;",
    # rule 52: Settings › Computer through Hermes' own computer-use commands, a switch read back, a chat step without
    # what the bot types
    "Settings › Computer shows whether a bot may click and type in this computer's apps through Hermes' own"
    " `computer_use` toolset, and sets it up only through Hermes' own commands, only when the person presses a button;",
    "To show This computer the bridge runs one fixed argv, `hermes -p default computer-use permissions status --json`"
    " (`computer.status`), when the page opens and on Check again.",
    "Hermes exits 1 whenever the computer is not ready, so the answer is the JSON it prints, not its exit code,",
    "Install runs `hermes -p default computer-use install`, and Grant access, offered only where Hermes says macOS can"
    " grant and refused by the bridge on any other system, runs `hermes -p default computer-use permissions grant`,",
    "only on a gateway omher is already attached to, so a read never starts one and an offline bot reads as cannot tell;",
    "Flipping the switch runs `hermes -p <bot> tools enable computer_use` or `hermes -p <bot> tools disable"
    " computer_use` (`computer.toggle`),",
    "Hermes exits 0 whatever happened, so the bridge reads the switch back from the gateway and reports the change only"
    " when it reads as asked, else Hermes' own lines.",
    "The page sends only the bot's name and on or off: the toolset name is the bridge's own constant, and no toolset,"
    " command, platform or argument from the page reaches Hermes.",
    "after 60 seconds for the status read and a switch, 600 for an install and 180 for a grant;",
    "so omher does not apply it there: the page says a change reaches the bot's new threads at once and its main chat"
    " after the person restarts the bot (rule 29).",
    "for every bot in remote-only mode (rule 47: the page's filter refuses every `computer.*` op on a server),",
    "Outside Hermes' own approval request, whose line names an input action and shows the start of the text for"
    " `type` and the keys for `key`, so the person sees what they approve, what the bot types (`text`, `value`,"
    " `keys`) never leaves the bridge, nor does Hermes' own preview of the call;",
    "and a subagent's `computer_use` step shows no line, since Hermes' preview of that call can be the typed text.",
    "a read-only session view shows the call without them and never its result, which can hold a screenshot and the"
    " text of the screen's fields.",
    "The live chat does show a step's capture as a thumbnail under rule 53, a picture of the screen of the computer the"
    " bot runs on, which can show text typed there, while the arguments the bot types, Hermes' preview of the call and"
    " the call's result still stay in the bridge.",
    "so the bridge also reads that one key of the bot's `config.yaml`, read-only and as Hermes'"
    " `parse_config_string_list` reads it, and a switch it names reads off with that reason;",
    "when `HERMES_TUI_TOOLSETS` is set in omher's own environment, the one environment omher can see",
    "When a bot's config sets `agent.coding_context` to `focus` (Hermes' default is `auto`), a chat of that bot in a"
    " code folder uses Hermes' coding tool set, which leaves computer use out;",
    "the bridge reads that one key of the bot's `config.yaml` the same way, read-only, and the page says so for that"
    " bot only.",
    "The fifth is a bot's computer use (rule 52): on the person's press, Hermes' own `hermes -p <bot> tools"
    " enable|disable computer_use` writes that profile's `config.yaml`; omher itself writes none of it.",
    # rule 71: a bot's backup models, Hermes' own fallback chain, read from one key and set through one `config set`
    "The sixth is a bot's backup models (rule 71): on the person's press, Hermes' own `hermes -p <bot> config set"
    " fallback_providers <list>` writes that profile's `config.yaml` `fallback_providers`; omher itself writes none of it.",
    # rule 75: where a bot replies, the host's multiplex routes to it, read as Hermes' gateway loads them (a retired
    # `multiplex_profiles: false` is not "off"; a null top-level list does not hide the gateway one)
    "75. A bot's page (Settings › Bots › the bot) shows Where to reply: the Slack and Discord routes of Hermes'"
    " multiplexing gateway that send a shared app's new messages to this bot; changing one of them is rule 78's.",
    "no `.env` or token is opened for it.",
    "`multiplex_profiles: false` is not read as routes off, since Hermes 0.23.5 retired it",
    "top-level unless it is absent or null, else under `gateway`; only a list",
    "`bots.routes` takes only the bot's name, from the bridge's own list, is never forwarded to another computer's bridge",
    # rule 78: one route assigned, removed or replaced through Hermes' own `config get` / `config set`, compared before
    # the write and read back after it
    "78. Where to reply (rule 75) assigns, removes or replaces one Slack or Discord route only through Hermes' own"
    " `config` command, only when the person confirms it.",
    "Hermes 0.23.5 has no atomic way to add or remove one route: `hermes config set gateway.profile_routes <list>` replaces"
    " the whole list and `hermes config unset gateway.profile_routes.<i>` removes one by its index, neither comparing first.",
    "exactly two fixed argv: `hermes -p default config get gateway.profile_routes --json`,",
    "then `hermes -p default config set gateway.profile_routes <list>` with that list and exactly one entry added at its end,"
    " removed or replaced in place, every other entry the same JSON value in the same order,",
    "the page says Saved only when that equals what was written, else Not saved with Hermes' own words.",
    "A write between that second read and the set is not caught: the window is one Hermes command, and a lock is not"
    " possible without Hermes' cooperation.",
    "offers Restart now, which first names every bot on that gateway and runs rule 29's Restart only on a second press;"
    " omher restarts nothing by itself.",
    "a channel another bot holds is never taken silently: the press becomes Replace and names that bot.",
    "omher removes only a route it made.",
    "The eighth is where a bot replies (rule 78): on the person's confirmed press, Hermes' own `hermes -p default config"
    " set gateway.profile_routes <list>` writes the default profile's `config.yaml` `gateway.profile_routes` with exactly"
    " one route added, removed or replaced; omher itself writes none of it.",
    # rule 123: how long a bot's question waits, one number set through one `config set`
    "The ninth is how long a bot's question waits (rule 123): on the person's press, Hermes' own `hermes -p <bot> config set"
    " agent.clarify_timeout <seconds>` writes that profile's `config.yaml` `agent.clarify_timeout`; omher itself writes none of it.",
    # rule 76: deleting a bot, only on the person's typed confirmation, only through Hermes' own delete
    "The seventh is deleting a bot (rule 76): on the person's typed confirmation, Hermes' own `hermes -p default profile"
    " delete -y <name>` removes that profile with its folder and files; omher itself removes none of them.",
    "76. omher deletes a bot only when the person types that bot's name in Delete bot (its sidebar menu's last item, or"
    " the end of its page in Settings › Bots) and presses Delete, and only through Hermes' own command: one fixed argv,"
    " `hermes -p default profile delete -y <name>` (`bots.delete`), run by rule 41's runner (`_run_hermes_argv`:",
    "Delete stays off until the typed text is the profile name exactly (no trimming, no case folding, no Unicode"
    " normalising), and the bridge checks that same text again.",
    "It is refused, and nothing runs, for `default` and every name Hermes keeps, for a bot whose own gateway runs",
    "omher removes no file itself; afterwards it forgets only what it kept of the bot in its own storage",
    "71. A bot's page (Settings › Bots › the bot) shows the bot's backup models, Hermes' own fallback chain, under its"
    " model, and sets them only through Hermes' own command, only when the person presses Add backup model or Remove;",
    "Of each entry only its provider and its model leave the bridge, each on one line, cleaned of control characters and"
    " clipped: an entry that holds anything else (`base_url`, `api_mode`, `api_key`, `key_env` and the rest) is marked"
    " custom with no other field, so its key, its key's name and its address never leave the bridge.",
    "Beside the list `fallback.get` gives each of its providers and the bot's own provider as the bridge's checks"
    " compare it (`ids`, through Hermes' own `normalize_provider`), and `models.options` gives each provider it lists"
    " the same way (`id`); nothing else is added.",
    "and `fallback.set` refuses it before anything runs.",
    "A press runs one fixed argv, `hermes -p <bot> config set fallback_providers <list>` (`fallback.set`), with the whole"
    " new list (an empty one clears it), built by `fallback_argv` and run as rule 41 runs Hermes' commands"
    " (`_run_hermes_argv`), one run at a time per bot, stopped after 60 seconds; the bot stays taken until the list is"
    " read back after the run, and when the page's request is dropped meanwhile, until that run has ended.",
    "The models offered are the ones the chat's model picker lists for that bot (`models.options`), without its own"
    " model, one already in the list or an id the bridge refuses, each provider compared by the id the bridge gave for"
    " it, so the page offers nothing `fallback.set` refuses as listed twice or as the bot's own.",
    "The page sends only the bot's name, the new list of providers and models, and the list it read and built that from"
    " (`base`): the key is the bridge's own constant, and no key, value, flag or field of the page's reaches Hermes.",
    "When the list the bridge reads fresh before the run is not `base` (it was changed elsewhere since the page read it),"
    " `fallback.set` refuses it (`changed`) before anything runs,",
    "a YAML flow list of plain scalars (`[{provider: <id>, model: <id>}]`) with no quote in it, because on Windows"
    " `hermes` can be the `hermes.cmd` launcher, whose cmd.exe does not take the escaped quote a JSON list would need.",
    "the bridge refuses by its form, whatever loader it has, a bool or null word in any case and a number, date or"
    " timestamp in any notation (never `1.0`, `1e3`, `0x10`, `true`, `null`, `12:30` or `2024-01-01`), then parses that"
    " literal with the YAML loader it has and refuses it unless every value reads back as the same text.",
    "the bridge passes that line on marked (`status` with `fallback`), and the page adds a row to that chat where it"
    " happened for each such line (a walk down the list adds several), a collapsed switch pill over Hermes' sentence"
    " (expanding to show the full sentence on click), kept in the page's memory only and gone after a reload.",
    "for a bot on another computer (rule 31: `fallback.get` and `fallback.set` are refused for it) and for every bot in"
    " remote-only mode (rule 47: the page's filter refuses both on a server):",
    "omher never runs `hermes fallback` (it needs a terminal), never sets `fallback_model` or any other key, never writes"
    " a provider's key, address or API mode, and never tries a backup model itself.",
    # rule 18 points at rule 73; rule 73: a bot's Hermes credential pool, read by one `auth list`, changed by Hermes' own
    # `auth add` (a terminal), `auth reset` and `auth remove` (no terminal) on a press
    "The subscriptions each bot's own Hermes rotates (its credential pool) are listed below these, by rule 73, through"
    " Hermes' own commands only.",
    "73. Settings › Accounts also shows, under Subscriptions your bots use, the credentials each bot's own Hermes rotates"
    " (its credential pool), and changes them only through Hermes' own commands, only when the person presses Add, Reset"
    " or Remove;",
    "To show them the bridge runs one fixed argv per bot of this computer, `hermes -p <bot> auth list` (`accounts.pool`),"
    " when the page opens and after a press, built by `pool_list_argv` and run as rule 41 runs Hermes' commands"
    " (`_run_hermes_argv`: no shell, nothing on stdin, output read to 256 KB), stopped after 10 seconds;",
    "every other line (Hermes' notes, its external-logins notice, an interrupted update's recovery lines, blanks) is"
    " dropped, and a row outside a header is dropped.",
    "anything token-shaped in it (`sk-…`, `eyJ…`, or any run of 32 or more base64 or hex characters) is removed before it"
    " leaves the bridge, so a label that holds a key reaches the page empty;",
    "Two rows of one account cannot be told apart without their tokens, so nothing is merged.",
    "Add opens the person's own system terminal, as rule 23 does, running exactly `hermes -p <bot> auth add <provider>"
    " --type oauth` for `anthropic`, `openai-codex`, `nous` and `xai-oauth` (a fixed list the desktop shell checks:"
    " `POOL_OAUTH`) and `hermes -p <bot> auth add <provider> --type api-key` for any other provider;",
    "Reset runs `hermes -p <bot> auth reset <provider>` and Remove, after the person confirms, `hermes -p <bot> auth"
    " remove <provider> <entry id>`, both in the desktop shell with no terminal (`hermes_pool_reset`,"
    " `hermes_pool_remove`: no shell, nothing on stdin, stdout and stderr discarded, stopped after 30 seconds), and only"
    " whether Hermes exited 0 comes back.",
    "Where the Hermes found is a Windows `.cmd` or `.bat` shim, which only cmd.exe runs, Reset and Remove never go"
    " through a hidden `cmd /c`: they open in the same system terminal Add uses (rule 23), where the person sees the"
    " command run, and the page says so with the command (`pool_run`).",
    # rules 18 and 73: CLIProxyAPI's config has one reader, which keeps the auth dir and the port only
    "its `config.yaml` is read by one function only (`cpa_config`), which takes from it the `auth-dir` and the port it"
    " listens on (each checked: a path string, a number from 1 to 65535) and nothing else, clearing what it parsed at"
    " once, so no other field (a key, a management secret) is kept, returned or logged:",
    "on the port rule 18's `cpa_config` reads from CLIProxyAPI's config,",
    # rule 73: the limit window only from Hermes' reason; a borrowed Claude Code login is named in the route
    "the limit's window is named only from the plan window Hermes' reason carries (`five_hour` is the 5-hour limit,"
    " `seven_day` and a family window such as `seven_day_opus` the weekly limit), never guessed from the time left, else"
    " it reads `limit reached · back at 18:00`;",
    "`kami → anthropic · Claude Code login (borrowed by Hermes)` when the bot's `anthropic` row in use, or every one, has"
    " the source `claude_code`; `· Hermes pool: 3 (1 from Claude Code)` for a pool that mixes them;",
    "A row whose source is an environment variable (`env:`) says set in environment and has no Remove, since Hermes"
    " cannot remove it.",
    "Each of the three commands asks rule 47's refusal first, so on a server the section shows the server's list (its"
    " bridge runs `auth list` there) with no Add, Reset or Remove, and a bot on another computer (rule 31) is refused"
    " (`accounts.pool`).",
    "omher never reads Hermes' `auth.json`, never asks for, accepts, reads or shows a key or token, and writes no Hermes"
    " file itself: Hermes' own commands write its pool.",
    # rule 13 names the one other file the page shows: a step's screenshot, under rule 53
    "or when Hermes names it as the screenshot of a browser or computer step under rule 53's limits; the desktop app"
    " opens only a file the bridge just served through `media.read`.",
    # rule 13: a picture the person sent, served back only from the bot's own chats' user rows and profile folders
    "A picture the person sent shows again in their own bubble after a reload only when a user row of the bot's"
    " main chat or of a thread or folder chat omher made names it",
    "or a message of those chats that Hermes still holds, waiting or running, was sent with it (Hermes' own"
    " `session_admissions` row, read-only), and its real file,",
    "lies under the bot's profile `cache/` or `attachments/` folder; a workspace `.hermes/attachments` folder is not"
    " served.",
    # rule 53: a browser step's label, method or action only; a step's capture read once, bounded, from Hermes' own
    # capture folders, in the page's memory only; no live view
    "A `browser_exec` step shows only the label the bot wrote for it: the first line of its `code` when that line is a"
    " `#` comment (not a `#!` line), the model's own words as Hermes itself shows them, with secret-shaped text masked"
    " as the session view masks it, on one line, cleaned of escape and control characters, trimmed and clipped to 60"
    " characters, and otherwise the plain line \"Used the browser\".",
    "A `browser_cdp` step shows only its method's name (`Domain.method`), a `browser_dialog` step only whether it"
    " accepted or dismissed the page's dialog, and a `browser_vault` step only its action (list, fill, save a login,"
    " enter a code, unlock), never a handle or a label.",
    "so the code, the params, the typed text and Hermes' own preview of the call (which, for a `browser_exec` without a"
    " label, is its code) never leave the bridge: not in the main chat's steps, not in a subagent's step,",
    "not in a read-only session view, which shows the label, the method or the action and never the call's result,",
    "Every other `browser_*` tool of an older Hermes shows no detail either; the old `browser_navigate` keeps its url.",
    "A session view shows any tool's stored base64 image as `[image]`.",
    "When a `tool.complete` of a chat of rule 3 names an `image_path` for a `browser_exec` or `computer_use` step, the"
    " bridge reads that file at that event, because browser-harness' default capture file is overwritten by the next"
    " capture:",
    "read-only, and only the path Hermes names in that event (for `browser_exec`, the last image path the call's own"
    " code printed, when that file exists and is new); omher itself takes no path from the page and parses none from a"
    " bot's text, and whatever Hermes names is shown only if it passes every check here.",
    "It must be inside the bot's own `cache/` or `image_cache/` folder or the bot's own browser-harness folder as Hermes"
    " resolves it (the `p-` folder named after the bot's home key,",
    "and such a folder is never one that is itself a link, a filesystem root, the user's home or a folder above it.",
    "It must be a regular file that is not a symbolic link or junction and that no link or junction between that folder"
    " and it leads to, the same file when opened as when checked (device and inode), with one name (no hard link), of"
    " at most 5 MB, and a PNG, JPEG, GIF or WebP by its first bytes; anything else is not shown, and the bridge log"
    " notes each refusal at debug level, without the path.",
    "The page shows a small thumbnail in that step's row of the step list, which opens rule 13's lightbox, and keeps the"
    " newest 8 screenshots of a chat, and the newest 16 across all its chats and threads, in memory only; omher writes"
    " none of them anywhere, so after the app reloads, and for a chat read back from Hermes, the steps have none. A"
    " subagent's captures are not shown.",
    "For a bot on another computer (rule 31) that computer's bridge reads the file under the same rules and sends it"
    " over the link, and this computer checks it again (at most 5 MB, an image by its first bytes)",
    "omher shows no live view of the browser, because Hermes offers none: no stream of the page and no read of its"
    " address or title, so there is no Browser tab and no current-page line.",
    # rule 57: a failed step's reason, from the event Hermes sent, masked, clipped, never stored
    "When the `tool.complete` Hermes sends for a step of such a chat says the step failed (`is_error`), the bridge passes"
    " on the end of the result text that same event carries, as that step's `tool.end` `error`, and asks Hermes for"
    " nothing more.",
    "masks secret-shaped text as the session view masks it (`mask_secrets`, over at most the last 64 KB of the result,"
    " from a line start, on the text without its colour codes, and sends no colour codes when anything was masked), and"
    " sends at most the last 400 lines and 16 KB.",
    "A step that succeeded, a result with no text, a browser or computer step (rule 53) and a `message_agent` step that"
    " drew a card (the card says how the send went, rule 59; the bridge keeps those steps' ids per chat, since a"
    " `tool.complete` may come without its arguments) carry none; a `message_agent` step with no card (a withdrawal, a"
    " call with no message, a step whose start this bridge did not see) keeps its reason.",
    "and never rule 57's error text (a send that may not have been delivered is still a failed step, since Hermes counts"
    " any result with an error as one, while its card reads that it may not have been delivered);",
    "For a bot on another computer (rule 31) this computer clips and masks it again under the same caps.",
    "The page draws colour codes as styled text, never as HTML, shows one line of the text (its first line that reads"
    " as an error, without colour codes) under that step and the rest only when the person opens that step,"
    " and keeps it in memory with the step, on the newest 20 failed steps of a chat only (an older one says its text is"
    " no longer kept); omher writes it nowhere, and a chat read back from Hermes has none.",
    "An opened step's input, result or error has a copy button that writes only that text to the clipboard, on a click:"
    " all of it, also the lines a folded error does not show, without its colour codes (as it came under Raw).",
    # rule 60: file paths in terminal output: one hovered path stat'ed, opened or only revealed on a modified click
    "A file path printed in a terminal (a TERMINALS row, except one on another computer (rule 68), or a bottom-panel"
    " terminal) can be opened by the person, and nothing in it is ever run.",
    # rule 61, and rule 68's row is not one whose ports are read
    "A TERMINALS row (except one on another computer, rule 68) shows the TCP ports that the processes started in its"
    " terminal listen on,",
    "Only for the one path under the pointer, and only while the person hovers it, the page sends the shell that"
    " terminal's pty id, the path's text and that folder (`term_path_probe`), waits at most 2 seconds, sends that"
    " terminal no second ask while one is out (once it is answered, it asks about the path hovered meanwhile, if any),"
    " and keeps the answer 2 seconds;",
    "the shell reads, for that one path after following its links, only whether it exists, its type and its permission"
    " bits, and whether its volume is local (unix `statfs`; on Windows a UNC path or a remote drive is not), never its"
    " contents, and answers open, reveal or nothing.",
    "Nothing is a link when that terminal's foreground process tree (at most 64 processes: their executables, read as"
    " rule 11's probe reads them, starting nothing) holds a program that reaches another computer or hides what runs"
    " inside it",
    # rule 60: an allow-list opens, everything else is revealed, and only where nobody else can swap the file (review L1, L2)
    "and only when its extension is one of `file_links::OPENS`, an allow-list of files that program shows or edits and"
    " never runs on any system",
    # rule 60: Windows alone trims a name; a private group's 0775 folder; Linux opens only in a desktop session; the
    # check-then-use window stays open to whoever controls a folder above (second review L8, L10, L11, L12)
    "it has no execute bit, it is not inside a `.app` bundle, on Windows its extension is not in `PATHEXT` (only Windows"
    " drops trailing dots and spaces from a name; elsewhere a name ending in one has no such extension), on macOS and"
    " Linux it and its folder belong to this user or root and that folder is not writable by others, nor by its group"
    " unless that group is this user's own primary group, named after the user and listing no other member, and on"
    " Linux a desktop environment"
    " is running (`XDG_CURRENT_DESKTOP` is set), since without one `xdg-open` picks a program by the file's content;"
    " anything else (a folder, a file with no extension or an unknown one, a script, a web page or an `.svg`, an Office"
    " document, an archive) is only shown selected in the file manager (`reveal_item_in_dir`), never opened.",
    "Between the last check and the opener a check-then-use window remains: the owner and folder check covers the file"
    " and its own folder only, so whoever can rename or replace one of the folders above that folder can still put"
    " another file at that path.",
    "A path is underlined only after the shell said yes, and stays a link while the pointer stays on it;",
    "is only shown selected in the file manager (`reveal_item_in_dir`), never opened.",
    "A line and column are shown in the hover text and passed to nothing: omher runs no editor.",

    # rule 10 widened for rule 62: the same hardened reads, in any absolute folder the page names (it names only the
    # folders TERMINALS lists; the bridge cannot know that list)
    "in folders the bot's own terminal runs used and, for rule 62's git state, in an absolute folder the page asks"
    " about (the page asks only about the folders TERMINALS lists);",
    # rule 62: git state on each TERMINALS folder header (2026-11-29)
    "The page asks only the bridge on this computer (`term.git_stamps`, `term.git_status`; in remote-only mode, rule"
    " 47, neither is sent, so nothing shows), and only while Settings › Terminal \"Git state on folders\" is on (the"
    " default), the window is not hidden, the session is not ending (omher quitting, or the system logging off) and the"
    " group is on screen; off, nothing is looked at or read.",
    "Every 1.5 seconds the page asks for the stamps of at most 32 folders:",
    "reads that `.git` file and the git folder's `commondir` and `HEAD` files (at most 4 KB each, regular files only,"
    " never through a link (`O_NOFOLLOW`, and where the system has none a link is refused before the open) and never"
    " waiting on one), and looks at the modification time and size of three files: `HEAD`, `index` and the loose"
    " file of the branch `HEAD` names in the common git folder (`packed-refs` when the branch has none); only a hash of"
    " these goes back.",
    "The page asks the bridge to run rule 10's `git status --porcelain=v2 --branch -z --untracked-files=normal"
    " --ignore-submodules=all`",
    "only when its stamp changed, when the agent in one of its terminals says it stopped working (its own state, rule"
    " 58; output flowing never counts), when it is first shown, or when 30 seconds passed since its last read; never"
    " within 5 seconds of that folder's last read and for at most 4 folders a look.",
    # rule 62: the bridge keeps the floor and the pool itself (review G1, 2026-11-29)
    "The bridge holds the same bounds itself: it runs no read of a folder within 5 seconds of the last one it ran there"
    " and at most 4 at once, and answers any other ask \"not now\", which changes nothing shown.",
    "Each read is stopped after 4 seconds and its output cut at 2 MB (the count then reads as at least that many).",
    "After a read that fails or times out the page waits 60 seconds before asking for that folder again, doubling to at"
    " most 10 minutes.",
    "Of the output only the branch name, the short commit, the upstream's name, the two counts and the number of"
    " changed files leave the bridge, never a file name.",
    "The read writes nothing: optional locks are off (`--no-optional-locks`, `GIT_OPTIONAL_LOCKS=0`), so it never"
    " takes `index.lock` or writes the index; it never fetches and never changes a repository or its config.",
    # rule 58 widened for rule 64: the edited files, from the same tail lines, only paths and times (2026-11-29)
    "the page also asks for the files the CLI edited, and the shell takes them from the same lines of the same window it"
    " read above, reading nothing more for them:",
    "Claude Code's `Edit`, `Write`, `MultiEdit` and `NotebookEdit` calls (their `file_path` or `notebook_path`) whose"
    " result in that window came back without an error,",
    "`*** Update File:`, `*** Add File:`, `*** Delete File:` and `*** Move to:` lines of a Codex `apply_patch` call",
    "A read, a search, a shell command, a path in a tool's result or in anyone's words, a call with no result yet and a"
    " line cut by the window's start are never taken.",
    "Of each edit only its path (one line, at most 1024 characters, with no control character, line or paragraph"
    " separator or bidi control) and that time leave the shell, at most 32 per row (the latest), never what was"
    " written; with the setting off the shell takes no path from the tail at all.",
    # rule 64: two rows' agents editing the same file, shown and never acted on (2026-11-29)
    "The page keeps the paths rule 58's tail read gives for each running Claude Code or Codex row, with their times, in"
    " its memory only: at most 32 per row (the latest), each for 10 minutes after its edit.",
    "nothing on disk is looked at for it, and a relative path with no absolute folder is dropped.",
    "Two worktrees of one repository are two folders, so the same relative file in each is two paths and no overlap.",
    "Needs you lists one entry per pair of rows (at most 8 pairs, the latest first) naming up to three files and \"+N\""
    " for the rest,",
    "Nothing is typed into either terminal, nothing is paused, blocked or written, no notification is shown and no sound"
    " plays, and the entry adds nothing to ⌘J or the Dock count.",
    "The paths are not written to disk, kept in omher's saved sessions or storage, logged or sent off the computer.",
    # rule 64: Dismiss quiets the whole pair, marks too; the hover's age keeps time (review O1, O3, 2026-11-29)
    "and Dismiss, which quiets that pair, its entry and both rows' marks, for every file it lists, those behind \"+N\""
    " too, for as long as they overlap; a new file between the same pair shows it again.",
    "The mark and the entry leave when the 10 minutes pass, either row's CLI ends or the pair is dismissed.",
    "The hover's \"how long ago\" is read again every 5 seconds while the mark shows.",
    "the page then asks the shell for no paths and forgets those it held.",
    # rule 58: everything the page's ask carries, the edits flag (rule 64) and the hooks flag (rule 66) too (review M3)
    "the page sends the shell only that row's pty id, the CLI's name, the conversation id the row holds (rule 11), whether"
    " Claude Code's list may be run, which it may while omher is in view or may notify, whether the files the CLI edited"
    " are wanted (rule 64) and whether the row's hook record is wanted (rule 66).",
    # rule 58 and rule 66: Claude Code's own hooks, a supplement to rule 58, through the relay of rule 17 (2026-11-29)
    "and puts no hook, script or variable into the shell or the CLI for it (rule 11 holds), except the Claude Code hooks of"
    " rule 66.",
    "the model name of the latest answer and the file's modification time, and, as rule 66 says, when the list answered"
    " and the row's latest hook event.",
    "With Settings › Terminal \"Claude Code hooks\" on (it is off by default: that Claude Code adds these hooks beside"
    " the person's own rests on its documentation, not on an observed session), a TERMINALS Claude Code that omher starts"
    " reports its own turn and approval boundaries through Claude Code's hooks, as a supplement to rule 58, never in its"
    " place.",
    "Only on macOS and on Linux outside an AppImage, where the status line relay of rule 17 runs (Windows and an AppImage"
    " get nothing of this),",
    "omher's own binary as a relay, `omher --claude-hook-relay`, with nothing else on its command line",
    "`UserPromptSubmit` (a turn starts), `Stop` (the turn finished), `PermissionRequest` (an approval dialog opens, at"
    " once), `Notification` for only the types `permission_prompt`, `elicitation_dialog` and `elicitation_url_dialog`",
    "Claude Code adds hooks from `--settings` to the person's own hooks from each of their settings files instead of"
    " replacing them",
    "omher writes nothing into any settings file of theirs.",
    "Every one of these hooks but `SessionEnd` is `async`, so nothing it could print decides anything",
    "The relay always exits 0 and prints nothing, on stdout or stderr (its panic hook is silenced before anything else),"
    " so it never approves, denies, blocks, continues or adds context to anything Claude Code does.",
    "It reads only four fields of the hook's input: the conversation id (a UUID), the event's name, a permission"
    " request's tool name and a notification's type; the prompt, the tool's input and command, every path, the"
    " transcript and every message are skipped by the parser and never kept.",
    "It keeps, for each conversation, only its latest event in `~/.omher/hooks/claude/<conversation id>.json` (both"
    " folders 0700, each looked at before anything is made in it, the file 0600, written through a temporary file and a"
    " rename under a lock on that folder, never replacing a later event with an earlier one; a relay that cannot take"
    " the lock within 0.3 seconds drops its event):",
    "It reads at most 8 MB of the input, stops after its first JSON value and waits at most half a second for it; past"
    " either bound the event is dropped.",
    "A record is at most 1 KB, there are at most 256 (the oldest removed first) and none older than 24 hours:",
    "reads it only when it is a regular file (not a link or FIFO) of this user that no other user may write, at most 1"
    " KB, holding a known event;",
    "only while every reading newer than it agrees:",
    "a list whose time is unknown counts as newer.",
    "rule 58 decides exactly as without this rule.",
    # rule 66: what ends a hook's say (review M3, S1, S2 of the page review, 2026-11-30)
    "or an answer its Needs-you card sent there, from 0.25 seconds before an approval or a question was recorded on (the"
    " relay stamps an event only once it has started, so its time trails the dialog on screen, measured at a median of"
    " 8 ms and at most 44 ms with every CPU busy;",
    "the first start of an omher binary that macOS has not checked yet, as after an update, took 1.3 to 2.2 seconds, and"
    " an answer given inside such a delay is missed, so the wait lasts until the next work output, a newer list or transcript reading, or the"
    " next key),",
    "output after the event that means work by itself (a dialog does not animate; the spinner that ran up to it and a"
    " progress report alone do not count),",
    "an Enter or any work signal after a finished turn (the person's own `Stop` hook can make Claude Code go on),",
    "an event from before the current run of the row's program started (a Restart or a restore starts a new run)",
    "With the switch off, a Claude Code started after that gets no `hooks` key at all",
    "Codex gets nothing of this:",
    # rule 81: the Diff tab's line comments, sent as one text to the bot's composer draft or a terminal agent's input
    "81. The Diff tab (rule 10's `panel.diff` of one worktree) lets the person comment on a line of the diff",
    "Comments are kept only in the page's memory, per bot and worktree, and go when they are sent, cleared, or the"
    " worktree's diff changes; nothing is written to the repository or to disk for them.",
    "every name and line goes through the Hand to message's `printable()`, and the whole text stays under 8,192"
    " characters by construction",
    "where it becomes the composer's draft (`draftTo`) and is never sent: the person reads it and presses Enter;",
    "as one paste and never an Enter (`enter: false`); a terminal that is not ready gets nothing, the page says why,"
    " and the comments stay.",
)
TAURI_CONF = ROOT / "apps" / "omher" / "src-tauri" / "tauri.conf.json"
CAPABILITIES = ROOT / "apps" / "omher" / "src-tauri" / "capabilities" / "default.json"
UI_SRC = ROOT / "apps" / "omher" / "src"
UPDATE_ENDPOINT = "https://github.com/rlaope/oh-my-hermes/releases/download/omher-latest/latest.json"
SETUP_RS = ROOT / "apps" / "omher" / "src-tauri" / "src" / "setup.rs"
SHELL_SRC = ROOT / "apps" / "omher" / "src-tauri" / "src"
# The shell's fixed run: the documented one-liner, downloaded to a temp file first so a failed download
# is a failed install (`curl … | sh` exits 0 when curl fails), and on Windows ending with the
# installer's exit status (a script block never reaches install.ps1's own `exit`).
UNIX_RUN = (
    "f=$(mktemp) && trap 'rm -f \"$f\"' EXIT && curl -fsSL -o \"$f\" "
    "https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh && sh \"$f\" omher"
)
WINDOWS_RUN = (
    "$ErrorActionPreference = 'Stop'; try { & ([scriptblock]::Create((irm "
    "https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.ps1))) omher } "
    "catch { $_.Exception.Message; exit 1 }; exit $LASTEXITCODE"
)


def _rust_strings(source: str) -> list[str]:
    """The string literals in a piece of Rust source, with `\\"` unescaped."""
    return [m.replace('\\"', '"') for m in re.findall(r'"((?:[^"\\]|\\.)*)"', source)]


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def _mcp_writers(src: str) -> dict[str, set[str]]:
    """The bridge's functions that name one of Hermes' MCP write calls, outside their docstrings."""
    out: dict[str, set[str]] = {"mcp.servers.add": set(), "mcp.servers.set_api_key": set()}
    for fn in ast.walk(ast.parse(src)):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for n in ast.walk(fn):
                if isinstance(n, ast.Constant) and n.value in out:
                    out[n.value].add(fn.name)
    return out


class SubagentEvents(unittest.TestCase):
    def test_the_bridge_calls_no_subagent_or_delegation_control_method(self) -> None:
        # Rules 86 & 91 allow only subagent.{list,tail,steer,interrupt,roster} and delegation.{status,pause};
        # kill/resume/cancel remain forbidden.
        src = (ROOT / "apps" / "omher" / "bridge" / "omher_bridge.py").read_text(encoding="utf-8")
        calls = set(re.findall(r"_call(?:_optional_rpc)?\(\s*conn,\s*\"([a-z._]+)\"", src))
        self.assertTrue(calls, "no gateway call found: the pattern no longer matches the bridge")
        allowed_subagent = {"subagent.list", "subagent.tail", "subagent.steer", "subagent.interrupt", "subagent.roster"}
        allowed_delegation = {"delegation.status", "delegation.pause"}
        self.assertEqual({c for c in calls if c.startswith("delegation.")}, allowed_delegation)
        self.assertTrue({c for c in calls if c.startswith("subagent.")}.issubset(allowed_subagent))
        self.assertNotRegex(src, r"\"(subagent|delegation)\.(kill|resume|cancel)\"")


    def test_omo_subagents_are_read_from_their_task_records_only(self) -> None:
        # O15: Plans reads OmO's own record of each subagent (one JSON per task), never a transcript under children/
        src = BRIDGE.read_text(encoding="utf-8")
        body = src[src.index("    def omo(self"):src.index("    # ---- ops")]
        self.assertIn('"senpi-task" / "tasks"', body)
        self.assertIn("_OMO_TASK.match(e.name)", body)
        self.assertNotIn("children", body.split('"""', 2)[2])
        self.assertRegex(src, r'_OMO_TASK = re\.compile\(r"\^st_')

    def test_omo_records_in_a_folder_are_read_only_for_the_sessions_own_folder(self) -> None:
        # O15: OmO 5.0 (and 5.1 once a folder holds them) keeps its records in `<folder>/.omo/senpi-task/tasks/`;
        # omher reads them only for the folder the session runs in, never through a link, and nothing else in .omo
        src = BRIDGE.read_text(encoding="utf-8")
        body = src[src.index("    def omo(self"):src.index("    # ---- ops")]
        code = body.split('"""', 2)[2]
        self.assertIn('dot = Path(cwd) / ".omo"', code)
        self.assertIn("if cwd:", code)
        self.assertIn("not dot.is_symlink()", code)
        self.assertIn('not (dot / "senpi-task").is_symlink()', code)
        self.assertEqual(code.count('".omo"'), 1)
        self.assertEqual(re.findall(r'dot / "([a-z-]+)"', code), ["senpi-task", "senpi-task"])
        rule = next(r for r in re.split(r"\n(?=\d+\. )", DOC.read_text(encoding="utf-8")) if "OmO's subagent records" in r)
        self.assertIn("`<that folder>/.omo/senpi-task/tasks/st_*.json`", rule)
        self.assertIn("never a symlinked `.omo` or `senpi-task`, and never another folder's", rule)

    def test_an_omo_chat_reads_only_its_subagents_own_task_records(self) -> None:
        # the chat's answer for a foreground OmO subagent comes from the record Plans reads (rule 16): one
        # `st_<id>.json` by task id, in `senpi-task/tasks` under `<omo>/agent/projects/*` or the session's own
        # `.omo`, never a link, never another session's record, and nothing is written there
        rust = (SHELL / "agent_chat.rs").read_text(encoding="utf-8")
        code = rust[: rust.index("#[cfg(test)]\nmod tests")]
        body = code[code.index("    fn omo_record(&self"):]
        body = body[: body.index("\n    }\n") + 6]
        self.assertIn('strip_prefix("st_")', body)
        self.assertIn('join("senpi-task").join("tasks")', body)
        self.assertIn('Path::new(&self.cwd).join(".omo")', body)
        self.assertIn("symlink_metadata", body)
        self.assertIn('s(&rec, "root_session_id") == self.session', body)
        self.assertEqual(re.findall(r'join\("([a-z.-]+)"\)', body), [".omo", "senpi-task", "senpi-task", "tasks", "agent", "projects", "senpi-task", "tasks"])
        for w in ("fs::write", "create_dir", "remove_file", "OpenOptions", "children"):
            self.assertNotIn(w, body, w)
        self.assertEqual(code.count("omo_record("), 2)

    def test_the_session_title_read_takes_only_a_line_s_own_top_level_fields(self) -> None:
        # rule 16: `cli.title` keeps a Claude Code session's title lines, the model id of its last main-thread reply
        # and its first line's time, each from that line's own top-level fields (`o.get(...)` on the parsed line,
        # never a raw-byte match that could hit a key inside a message or a tool result); it keeps nothing else
        src = BRIDGE.read_text(encoding="utf-8")
        fold = src[src.index("def _title_fold("):src.index("def _claude_state(")]
        self.assertEqual(fold.count("json.loads(raw)"), 1)
        for key in ('o.get("timestamp")', 'o.get("type")', 'o.get("isSidechain")', 'o.get("message")'):
            self.assertIn(key, fold)
        self.assertNotIn(".search(raw", fold)
        self.assertEqual(re.findall(r's\["(\w+)"\] =', fold), ["started", "model", "custom", "ai"])
        self.assertIn('out = {"title": st["custom"] or st["ai"], "model": st["model"]}', src)

    def test_session_adapters_send_no_subagent_control(self) -> None:
        # a session's subagents are only shown: no adapter writes a message that assigns, steers or stops one
        rust = (SHELL / "agent_chat.rs").read_text(encoding="utf-8")
        code = rust[: rust.index("#[cfg(test)]\nmod tests")]
        for word in ("task_send", "send_input", "SendMessage", "subagent/stop", "agent/stop", "thread/interrupt", "collab"):
            self.assertNotIn(f'"{word}', code, word)


class DocPins(unittest.TestCase):
    def test_thread_handover_stages_only_on_the_local_connection(self) -> None:
        self.assertEqual(DOC.read_text(encoding="utf-8").count("\n119.1. `thread.handover`"), 1)
        source, _, methods = _bridge_ast()
        op = methods["op_thread_handover"]
        body = "\n".join(source.splitlines()[op.lineno - 1:op.end_lineno])
        for fence in ("self.local_desktop", "self.read_only", "ws not in self.clients", "thread_record_ids",
                      '"plugin.omh.stage_thread_handover"', "binding.issue", "op_kanban_show"):
            self.assertIn(fence, body)
        calls = [node for node in ast.walk(op) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)]
        self.assertFalse({call.func.attr for call in calls} & {"_kanban_run", "op_chat_send", "op_chat_steer"})
        submit, = [call for call in calls if call.func.attr == "_submit"]
        self.assertEqual(ast.unparse(submit), "self._submit(conn, main, relay.PREFIX + ticket, ticket, queued=True)")

    def test_boundary_doc_states_each_rule(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for sentence in RULES:
            self.assertIn(_flat(sentence), text)

    def test_boundary_is_between_six_and_twenty_six_numbered_rules(self) -> None:
        # 22: rule 10 (the bridge's read-only git, side panel), rule 11 (SESSIONS' allow-listed agents),
        # rule 12 (the one installer), rule 13 (media.read), rules 14-16 (Plans: dag records, delegation and
        # route reads, CLI agents' session files), rule 17 (CLI usage records), rule 18 (accounts), rule 19
        # (skills.list for the $ picker), rule 20 (the signed self-update), rule 21 (a plan node's PR state
        # through the person's own `gh`), rule 22 (link chips: channel names read, web links opened on a
        # click), rule 23 (Providers "Add key": the system terminal runs `hermes auth add`, omher never sees
        # the key), rule 24 (Automations: a bot's jobs changed only through its own `cron.manage`) and rule 25
        # (Plugins: only through its own `plugins.manage`, catalog installs after an inspect) each widened the
        # boundary on purpose; 26: rule 26 (SESSIONS attachments saved under ~/.omher/session-files) did too; 27:
        # rule 27 (a session's mode, effort and branch read: only the agent's own switches, never a bypass) as well;
        # 28: rule 28 (a session shows the agent's own diff, todo list and thinking; edit and resend only through
        # the agent's own rewind); 29: rule 29 (Restart one bot through Hermes' own `gateway restart`, `--yes` only
        # after a refusal; plugin loads through its `reload-plugins`); 30: rule 30 (continue a Claude Code or Codex
        # conversation from its own files, read-only; a row's folder in the file manager or the system terminal; the
        # asks count on the Dock); 31: rule 31 (a Hermes on another computer over the person's own ssh, after a
        # Connect on the confirm card: one fixed ssh argv, key login only, remote writes only under ~/.omher/peer);
        # 32: rule 32 (removing a thread interrupts it and archives it through Hermes' own `session.mutate` archive,
        # `session.archive` on an older gateway, never a delete); 33: rule 33 (Tasks: open issues and pull / merge requests
        # through the person's own `gh` / `glab`, a fixed read-only argv, no token; Linear only as a config check); 34: rule
        # 34 (a TERMINALS session's owner-only status file under ~/.omher/terminals and its inbox, which only shows rule
        # 11's card); 35: rule 35 (one free-space statistic of the home volume a minute, `disk-level`, deletes
        # nothing); 36: rule 36 (the window's close hides to the tray, quitting stays explicit; the main window's frame in
        # one shell-written ~/.omher/window.json, checked on read); 37: rule 37 (keep
        # awake: one idle-sleep assertion while agents work); 38: rule 38 (a program's OSC 52 copy to the clipboard,
        # copy only, never a read, off in Settings › Terminal); 39: rule 39 (a bot whose gateway went away without
        # omher restarting it is looked for through Hermes' own discovery, which starts nothing, and attached again
        # once ready); 40: rule 40 (a thread's PRs: links in the bot's own answers read from its state.db, their
        # state and checks through rule 21's one `gh pr view`, now with statusCheckRollup and headRefOid, on open,
        # turn end, Refresh and a visible row's bounded tick; Needs you and one notification per failing head);
        # 41: rule 41 (the Apps page: three fixed `hermes -p <bot> mcp install|login|remove <name>` argvs on a press,
        # the catalog and the bot's MCP state read from files); 42: rule 42 (a bot's page reads its persona `SOUL.md`
        # and Hermes' memory files read-only, bounded, on the person's opening, only the fixed paths and never through a
        # link, never writes them, keeps them in the app; a bot on another computer is read there); 43: rule 43 (each
        # bot's messaging platforms through OMH's own read-only `omh hermes platforms`, one fixed argv; its gateway
        # records and log tails read there, never a log line kept; shown, with a restart command to copy, never run);
        # 44: rule 44 (a new bot through Hermes' own `hermes -p default profile create <name> --no-alias` on a press,
        # the name by Hermes' rule, the outcome from the folder Hermes made; one more `OMH_READS` entry for the
        # gallery's `profile bot-templates --json`; one apply message once the bot has the template skill); 45: rule 45
        # (a bot on another computer: its platforms read there by that computer's own bridge, asked over the link with
        # the bare op and nothing in it, once per interval, checked again here, kept in memory only); 46: rule 46 (a
        # typed `/goal` through Hermes' own `slash.exec`, its handed-back turn through the one `prompt.submit`; Stop
        # pauses only an `active` goal through Hermes' own `session.control` `goal.pause` before the interrupt); 47: rule 47
        # (remote-only mode: one shell-written ~/.omher/remote.json, no local bridge, Python or peer links, one rule 31
        # link to the server and the page talking only to that bridge); 48: rule 48 (a /usage or /status typed during a
        # turn through the same `slash.exec`, `chat.command`, its answer as `command.output`; a bare /model opens the
        # picker; every other command waits in the steer queue); 49: rule 49 (a run stopped past its time ends its whole
        # process tree on Windows through one fixed `taskkill /T /F /PID`); 50: rule 50 (an Antigravity session's
        # conversation id from the conversation file its own process holds open, nothing opened); 51: rule 51 (Tasks › GitHub: pinned repositories'
        # open pull requests, runs and releases through rule 33's runner as a chosen account, six fixed read argv); 52:
        # rule 52 (Settings › Computer: Hermes' own computer-use status read, install and macOS grant, and a bot's
        # `hermes -p <bot> tools enable|disable computer_use` read back from its gateway; a chat step names only the
        # action and the app); 53: rule 53 (a browser step names only its label, CDP method or action, never its code,
        # params or typed text, on the main chat, a subagent's step and the Plans session view; a browser or computer
        # step's capture read once at its `tool.complete` from Hermes' own capture folders, 5 MB at most, no link, an
        # image by its bytes, kept in the page's memory only; no live view, since Hermes offers none); 54: rule 54
        # (voice: the bridge's one HTTP use, Hermes' own `POST /api/audio/transcribe` and `POST /api/audio/speak` on the
        # bot's own gateway's loopback `api_origin`, a one-use `native-http` ticket per request, no Origin, no proxy, no
        # redirect, never `voice-config`; the microphone opened only on a press and closed on stop, cancel, error, chat
        # switch, hide and unmount; no recording or audio kept, the transcript left in the draft like typed text; on
        # Linux only, WebKitGTK's media stream on and the microphone alone allowed; a peer bot and a server refused).
        # 55: rule 55 (Program Resume: a Shell row's or bottom-panel shell's program asks with an OSC 7577 report
        # signed over a per-start token; records under ~/.omher/resume, 0700/0600; Resume runs it once through `omher --resume-exec`, each
        # element one argument, no shell); 56: rule 56 (CPU warning: the CPU time of the person's own processes every
        # 5 s while the switch is on, no program run, nothing killed or sent);
        # 57: rule 57 (a failed step's `tool.end` carries the masked end of the result Hermes' own `tool.complete` gave,
        # at most 400 lines and 16 KB, none for a success, an empty result, a browser or computer step or a carded message_agent step; a peer's is
        # clipped and masked again; drawn as elements, kept in memory only; a step block's copy writes only its text).
        # 58: rule 58 (a TERMINALS Claude Code or Codex's state from its own words: one fixed read-only
        # `claude agents --json` per Claude home per 4 s, 3 s timeout, nothing on stdin; the tail of the row's own
        # conversation file in 32 KB / 256 KB / 2 MB windows, read only on change; a state, a wait kind, a 120-character
        # reason, a model name and an mtime leave the shell; nothing written or sent).
        # 59: rule 59 (a bot's message to another bot:
        # a `message_agent` step's target, message and expectation, its delivery's id, status, reason and wake; a reply
        # only from the process its ack named in that chat; a teammate's message by Hermes' envelope and `bot:` id, live
        # only once its receipt names the admission, its sender only from that receipt and only when that bot's own ack
        # proves it; never the command, a path, the author JSON, the notice prose or the process id; the receipt and the
        # sender's state.db read-only, no op, nothing sent).
        # 60: rule 60 (a file path in a terminal's output: the one hovered path's existence, type, mode and volume read
        # by the shell, none on a terminal whose foreground tree reaches another computer; a regular file opened with
        # its default program on a Cmd/Ctrl+click, a folder or anything that could run only revealed; nothing run).
        # 61: rule 61 (a TERMINALS row's listening ports: one fixed read-only `lsof` / `ss` / `netstat` by an absolute
        # path, 3 s stop, 1 MB, one run for the app, run on a process change and 2 s and 10 s after it; only the row's
        # own processes' port, loopback-or-not and executable name kept; a chip opens `http://localhost:<port>`; a
        # confirmed stop re-reads the tree and the sockets and sends one SIGTERM / TerminateProcess to that process).
        # 62: rule 62 (git state on each TERMINALS folder header: the bridge's stamps of HEAD, index and the branch's
        # ref every 1.5 s for at most 32 folders, one hardened `git status --porcelain=v2` read on a change, a working
        # to idle turn or after 30 s, 5 s floor, 4 a look, 4 s timeout, 2 MB cap; counts and names only; never sent to a
        # server; Settings › Terminal turns it off). 60 and 61 belong to other wave 3 lanes.
        # 63: rule 63 (a peer bot's `http(s)://localhost|127.0.0.1|[::1]:<1024-65535>` link opened, after the person's
        # Open, through one `ssh -N -L 127.0.0.1:<local>:127.0.0.1:<port>` with the peer's fixed options, loopback at
        # both ends, never -R or -D; 12 s wait, one silent check connection, the masked last ssh line on failure;
        # reused per computer and port, 30 minutes after the last click, at most 4, Stop, Remove, quit, session end).
        # 64: rule 64 (two TERMINALS rows' agents editing the same file: rule 58's tail lines also give the edited
        # paths and times, 32 per row, kept 10 minutes in the page's memory only; compared by `pathKey`; a mark on each
        # row and one Needs-you entry per pair, 8 pairs, 3 files named; nothing typed, written or sent; Settings ›
        # Terminal turns it off).
        # 65: rule 65 (Report a problem: the new-issue address with an allow-listed body the person sees and ticks first,
        # opened by the link opener, nothing sent; the input trace: off by default, memory only, 500 entries, 30 minutes,
        # kinds and counts, never text, every terminal write through `writePty`).
        # 66: rule 66 (a TERMINALS Claude Code's own hooks: `--settings` adds a `hooks` key running `omher
        # --claude-hook-relay` for UserPromptSubmit, Stop, PermissionRequest, three Notification types and SessionEnd,
        # async but SessionEnd, merged beside the person's own hooks; exit 0, nothing printed; four input fields read;
        # the latest event per conversation in ~/.omher/hooks/claude, 0700/0600, 1 KB, 256 files, 24 hours; a supplement
        # to rule 58 that decides only while no newer reading disagrees; macOS and Linux outside an AppImage; Settings ›
        # Terminal turns it off).
        # 67: rule 67 (shell integration: omher's own fixed script for the zsh or bash it starts, by `ZDOTDIR` or
        # `--posix` and `ENV`, the person's own value carried in `OMHER_SHELL_*` and put back first; their startup files
        # as before, the marks after them; OSC 133 and OSC 7 only, none when another integration sends marks; files
        # under ~/.omher/shell checked before every start; Settings › Terminal turns it off).
        # The rules stay numbered 1..n with no gap or repeat.
        rules = re.findall(r"^(\d+)\. ", DOC.read_text(encoding="utf-8"), re.M)
        # 68: rule 68 (a TERMINALS row on another computer: the person's own `ssh` with a fixed argv and one constant
        # remote command that attaches to or makes the tmux session `omher-<link id>`, after an `ssh -G` look of that
        # start; Close detaches, End session runs one fixed `tmux kill-session`; reconnect with backoff; Settings ›
        # Terminal turns it off).
        # 69: rule 69 (Restart to update keeps the TERMINALS programs on macOS: a keeper, `omher --terminal-keeper`
        # started before the install from this app, takes each row's pty master by SCM_RIGHTS and buffers 1 MiB each;
        # ~/.omher/keep 0700, a socket and a one-time token 0600, the peer's user checked, a version number; the new
        # omher takes them back at start-up and the page attaches them by link id; 90 s at most, then everything ends;
        # Windows and Linux as before; Settings › Terminal turns it off).
        # 70: rule 70 (continue a TERMINALS Claude Code conversation on a Remote machine: on the person's click and a
        # dialog, a read-only check `ssh`, the row stopped as Close stops it, the file copied by one `ssh` on stdin into
        # that computer's Claude Code project folder of the same path, through a temporary name, size and sha256 checked
        # there, `ln` so nothing is overwritten, 512 MiB cap; then a rule 68 row whose tmux runs `claude --resume <id>`;
        # nothing here deleted; Settings › Terminal turns it off).
        # 71: rule 71 (a bot's backup models: Hermes' own `fallback_providers` read from its config.yaml, provider
        # and model only, and set through one fixed `hermes -p <bot> config set fallback_providers <flow list>` on a
        # press, a list written in Hermes' config never rewritten; Hermes' `fallback` status kept as one row in that
        # chat; a peer bot and a server refused).
        # 72: public Hermes interim text on the existing chat subscription, not reasoning or a final reply.
        # 73: rule 73 (a bot's Hermes credential pool in Settings › Accounts: one fixed `hermes -p <bot> auth list` read
        # line by line, notes dropped, token-shaped text removed; Add opens Hermes' own `auth add` in a terminal, Reset
        # and Remove run `auth reset` / `auth remove` with no terminal; an env row has no Remove; a server and a peer
        # bot get no Add, Reset or Remove).
        # 74: rule 74 (a bot's Hermes Kanban items: `hermes -p <bot> kanban list|show --json` read, the person's own
        # `kanban comment --author user <id> -- <text>` and `kanban unblock <id>`, one fixed argv each through
        # run_hermes_kanban; Hermes 0.21.4 or newer; never kanban.db; a peer bot refused).
        # 75: rule 75 (Where to reply: the host's Slack and Discord multiplex routes to a bot through `bots.routes`, read
        # as Hermes' gateway loads them; Advanced: its own app as three numbered steps with one Restart).
        # 76: rule 76 (Delete bot: Hermes' own `hermes -p default profile delete -y <name>` on the person's typed
        # confirmation, the name from the bridge's list as one argument; refused for default, a running gateway, a turn,
        # a peer bot and a server; omher removes no file).
        # 77: rule 77 (the Hermes Kanban board, every task, through OMH's own read-only `omh hermes kanban`: one more
        # fixed `OMH_READS` entry under rule 43's runner; checked, clipped fields only, never a body, comment or log;
        # nothing on the board changed; never forwarded to a peer).
        # 78: rule 78 (Where to reply's one-route change through `bots.routes_set`: Hermes' own `config get` compared with
        # the page's read, one entry changed, `config set`, read back; Saved is not Active; Restart only on a press).
        # 79: rule 79 (a program's own OSC 7501 report on its TERMINALS row: read from the drawn output, nothing written
        # back or injected; state, wait kind and one 200-character line kept in memory only; Claude Code and Codex rows
        # keep rule 58's sources, the report fills only their silence; a blocked report is a Needs-you ask with no
        # answer buttons).
        # 80: rule 80 (the read-only `omher` command line: ls, status, open, --skill, --layout-skill, help; reads omher's
        # own owner-only files, writes nothing, opens only `omher://terminal/<id>` with no shell, starts no app process).
        # 81: rule 81 (the Diff tab's line comments: page memory only, a printable() bundle under 8,192, the bot's composer
        # draft never sent, a terminal agent's input as one paste through rule 34's delivery and never an Enter).
        # 82: rule 82 (oh-my-her dedicated hidden local session via `her.open`, prompt-level companion note, local IndexedDB VRM).
        # 83: rule 83 (Shape by Asking: ~/.omher/layout.json & ~/.omher/LAYOUT_AGENTS.md only, refusing symlinks on dir and
        # files, O_NOFOLLOW | O_NONBLOCK, 64 KiB cap, validated URLs/accent/width, 0600 atomic writes, no exec/network/kanban.db).
        # 84: rule 84 (opt-in built-in localhost preview & Design Mode: off by default, loopback-only authenticated proxy
        # refusing omher's bridge port, strict CSP frame-ancestors + external bridge script, strict postMessage origins).
        # 85: rule 85 (Settings › Memory: 5 memory.* ops, symlink-safe atomic exports refused in remote-only mode,
        # explicit-only memory.sync_discord_emoji, regular non-symlink .env DISCORD_BOT_TOKEN read with O_NOFOLLOW | O_NONBLOCK,
        # discord_emoji_request pinned strictly to discord.com:443 application emoji endpoints,
        # config.yaml recall_glyph_discord via update_config preserving line endings).
        # 88: rule 88 (Hermes Cloud auto-discovery: 4 local-only cloud.* ops over loopback default gateway with single-use
        # native-http ticket, strict path allowlist refusing /token, whitelisted public projection, refused in remote-only mode).
        # 89: rule 89 (Multi-Bot Rooms live member editing: rooms.update_members with expected_revision + 2..6 distinct members
        # over groups.members.update, disabled while room discussion runs).
        # 90: rule 90 (Unified live MCP management: mcp.status/test/reload via Hermes 1.0.0+ RPCs with <1.0.0 fallback; never
        # exposes mcp.servers.set_api_key or accepts secrets in UI).
        # 91: rule 91 (Launch at Login pure file-based autostart.rs with zero spawns + --background tray boot, plus
        # subagents.roster, delegation.status, and delegation.pause canonical RPC ops).
        # 92: rule 92 (Reverse Remote/Cloud Agent -> Local PC user_device bridge: Rust authority default off,
        # one session_end-gated Command::new, single-use grants, env allowlist, process-group kill-switch).
        # 93: rule 93 (the Diff tab's ship row: omher's only git writes, through _git_ship with fixed argv, in a worktree
        # of the bot's own scan, message on stdin, never forced or hook-skipping, never main/master/default or a detached
        # HEAD; a pull request through gh's own login or the github.com compare page).
        # 94: rule 94 (the official ACP registry: one HTTPS GET to cdn.agentclientprotocol.com:443 for its index or an
        # agent icon, no redirect, 1 MiB / 64 KiB caps, every agent checked, icons rebuilt from an SVG allow-list, a day's
        # cache in ~/.omher/acp-registry served offline; nothing from it is run, adding goes through rule 11's card).
        # 95: rule 95 (omher reads Hermes' multi-profile cron proof only through OMH's own read-only `omh hermes
        # cron-proof` via rule 43's OMH_READS["cron_proof"], zero page args, never PEER_FORWARD).
        # 96: rule 96 (the opt-in next-prompt suggestion: OMH's own `next_prompt` contract hides and strips the
        # `omh-next` block, `turn.end` offers it by the saved mode, the composer only fills itself with it).
        # 97: rule 97 (only the app changes the person's own Hermes: the app and its peer links start the bridge with
        # `--app` and the token on stdin; any other bridge on the real home serves GUARDED_READ_OPS only).
        # 98: rule 98 (omher's record of the rooms it made, ~/.omher/rooms/created.json: rooms.list marks origin
        # omher/elsewhere, none when unread; elsewhere rows of disbanded rooms' bot_room sessions are left out).
        # 99: rule 99 (realtime voice: four non-secret loopback HTTP routes, interactive-ticket loopback WS relays for
        # transcribe-stream and speak-stream, config.set for voice.voice_chat_mode, opt-in GPT-Live WebRTC with first-use
        # mode/consent card, bounded chat.send voice metadata, never /api/audio/voice-config).
        # 100: rule 100 (read-only process.list count `bg_waiting` for running notify/watch background processes; never
        # commands/output/PIDs/ids or process.kill/stop; waiting state suppresses done check).
        # 101: restore completed work from the owned transcript and show acknowledged decisions as inert receipts.
        # 102: fixed, optional local release metadata reads, independent of the signed omher updater.
        # 103: bounded, hashed measurements for matched tool completions in Bot Chat and threads.
        # 104: bounded local reading positions with hashed conversation and row identifiers.
        # 105: Hermes named machines: the bots' switch on a Remote machines row runs Hermes' own `machines add|allow|deny`
        # (a new write to Hermes state, through rule 41's runner) and reads `machines list --json` back.
        # 106: local room-to-task bookmarks use only board-scoped Hermes show reads.
        # 107: host suggestions add online Tailscale peers from one read-only `tailscale status --json`.
        # 108: foreground local Bot Chat alone may continue an opted-in Persistent Mode run.
        # 109: explicit bounded create from the local Bot Chat composer through the same Hermes Kanban runner.
        # 110: an explicit local Bot Chat task lookup through OMH's read-only summary.
        # 111: Room workspace OMH memory rules (list/lineage/approve/reject/pin) and validated named Kanban board read.
        # 112: click-only file and website previews in the chat side panel.
        # 113: opt-in Remote Web Mode, the phone's bots-only page, CSP nonce, and one allow list held at every layer.
        # 114: self-hosted RFC 8030/8291/8292 Web Push only (zero third-party webhooks), about bots only.
        # 115: no preview, folder or file route on the remote web server.
        # 116: safe Git worktree create/remove with occupancy locks, and narrow sequential close without close_all.
        # 117: strictly read-only Workspace Files (flock-leased active-roots + secret block) and Extended Diff/PR.
        # 118: TermChat, ordered term_queue, agents.catalog, VAD/tidy/browser-speech voice, stdlib telemetry, local cache.
        # 119: Spaces shows Hermes project threads alongside terminals, starts threads in project folder, moves via session.mutate workspace.
        # 120: terminal themes as checked data files a person and an agent edit; pictures from the shell's dialog, never a path.
        # 121: Hermes' secure prompts on a card in the chat; the value goes only into the response frame, never stored.
        # 122: Settings › Connections, one read-only op that starts no gateway and unlocks nothing; refused to a phone.
        # 123: picked answers of a question card are saved one by one, never submitted, and reach the bot when time runs out.
        # 124: site logins and password managers, seven ops for this computer's own page; a value goes into one Hermes call.
        # 126: model keys, one read of the settings and two fixed Hermes calls for this computer's own secure page.
        # 127: an app is added by its address and gets a key, one read and two fixed Hermes calls for the same page.
        # 128: picker speed reads the session offer and sets one listed tier only for that chat.
        # 125 belongs to the Android app, on its own branch: until that is merged the list goes from 124 to 126.
        numbers = [int(n) for n in rules]
        # 129: local desktop bot chat renders top-level GenUI task_card records read-only via genui.component.
        # 130: one version-checked answer in this main chat, never an external destination.
        self.assertEqual(numbers, [n for n in range(1, 131) if n != 125 or 125 in numbers])
        self.assertIn("129. The local desktop bot chat renders top-level", DOC.read_text(encoding="utf-8"))
        self.assertIn("130. Reply to one Bot Chat answer", DOC.read_text(encoding="utf-8"))

    def test_speed_uses_only_session_rpcs(self) -> None:
        self.assertIn("128. The desktop model menu (`chat.speed`)", DOC.read_text(encoding="utf-8"))
        fn = _bridge_ast()[2]["op_speed"]
        calls = [n for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                 and n.func.attr == "_call"]
        self.assertEqual(len(calls), 3)
        for call in calls:
            args = {kw.arg: ast.unparse(kw.value) for kw in call.keywords}
            self.assertEqual(args.pop("session_id"), "sid")
            self.assertEqual(args, {
                "session.info": {}, "config.get": {"key": "'service_tier'"},
                "config.set": {"key": "'fast'", "value": "pick"},
            }[ast.literal_eval(call.args[1])])
        # Rule 128: phone clients and read-only real-home bridges never reach chat.speed.
        phone_allow = json.loads((UI_SRC.parent / "remote" / "phone-allow.json").read_text(encoding="utf-8"))
        self.assertNotIn("chat.speed", {op for group in phone_allow["ops"] for op in group["names"]})
        bridge_text = BRIDGE.read_text(encoding="utf-8")
        guarded = bridge_text.split("GUARDED_READ_OPS = frozenset(", 1)[1].split(")", 1)[0]
        self.assertNotIn('"chat.speed"', guarded)
        phone_ops = bridge_text.split("PHONE_OPS = frozenset(", 1)[1].split(")", 1)[0]
        self.assertNotIn('"chat.speed"', phone_ops)

    def test_genui_is_local_read_only_and_bounded(self) -> None:
        self.assertIn("129. The local desktop bot chat renders top-level", DOC.read_text(encoding="utf-8"))
        phone_allow = json.loads((UI_SRC.parent / "remote" / "phone-allow.json").read_text(encoding="utf-8"))
        self.assertNotIn("genui.component", {op for group in phone_allow["ops"] for op in group["names"]})
        bridge_text, _tree, fns = _bridge_ast()
        for block in ("GUARDED_READ_OPS = frozenset(", "PHONE_OPS = frozenset(", "PEER_FORWARD = frozenset("):
            section = bridge_text.split(block, 1)[1].split(")", 1)[0]
            self.assertNotIn('"genui.component"', section)
        peer_refused = bridge_text.split("PEER_REFUSED = {", 1)[1].split("\n}", 1)[0]
        self.assertIn('"genui.component"', peer_refused)
        op_src = ast.unparse(fns["op_genui_component"])
        self.assertIn("self._profile_bot(p)", op_src)
        self.assertIn("read_genui_task_card", op_src)
        self.assertNotIn("_call(", op_src)
        reader_src = ast.unparse(fns["read_genui_task_card"])
        self.assertIn("read_page_file(home, 'plugin-data', 'genui', 'components'", reader_src)
        remote_ops = (UI_SRC / "lib" / "remoteOps.ts").read_text(encoding="utf-8")
        self.assertIn('"genui.component": { send: "never"', remote_ops)
        card_src = (UI_SRC / "chat" / "parts" / "GenuiCard.tsx").read_text(encoding="utf-8")
        for forbidden in ("dangerouslySetInnerHTML", "<iframe", "eval(", "new Function"):
            self.assertNotIn(forbidden, card_src)

    def test_hermes_progress_and_reasoning_projections_are_separate(self) -> None:
        bridge = BRIDGE.read_text(encoding="utf-8")
        self.assertIn('await out("progress", id=segment_id or f"progress-{uuid.uuid4().hex}", text=text,', bridge)
        thinking = bridge.split('elif typ in ("thinking.delta", "reasoning.delta"):', 1)[1].split("elif typ", 1)[0]
        self.assertIn('await out("thinking")', thinking)
        self.assertNotIn('p.get("text")', thinking)

    def test_glossary_and_docs_index_name_omher(self) -> None:
        context = CONTEXT.read_text(encoding="utf-8")
        self.assertIn("**omher**:", context)
        self.assertIn("**Elsewhere**:", context)
        self.assertIn("docs/OMHER-BOUNDARY.md", context)
        self.assertIn("(OMHER-BOUNDARY.md)", DOCS_INDEX.read_text(encoding="utf-8"))


class PlanCriteriaStatus(unittest.TestCase):
    """Rule 14: the run shows OMH's criteria_view; each attempt keeps its own words. The bridge uses only the
    dag record, never a runner receipt, and derives no goal verdict. The page makes up no status or count."""

    @classmethod
    def setUpClass(cls) -> None:
        import importlib.util
        import sys

        cls.source, _, cls.fns = _bridge_ast()
        spec = importlib.util.spec_from_file_location("omher_bridge_criteria", BRIDGE)
        cls.ob = importlib.util.module_from_spec(spec)
        sys.modules["omher_bridge_criteria"] = cls.ob
        spec.loader.exec_module(cls.ob)

    def _body(self, name: str) -> str:
        return ast.get_source_segment(self.source, self.fns[name])

    def _code(self, name: str) -> str:
        """The function's statements without its docstring and comments."""
        fn = self.fns[name]
        return "\n".join(ast.unparse(stmt) for stmt in fn.body[1 if ast.get_docstring(fn) is not None else 0:])

    def test_only_the_status_words_of_a_verify_attempt_leave_the_record(self) -> None:
        import json

        ob = self.ob
        self.assertEqual(ob.DAG_CRITERION_STATUSES, ("met", "unmet", "unobserved"))
        record = {"run": "r", "session_id": "s", "criteria": [{"id": "api", "text": "The API answers"},
                                                               {"id": "docs", "text": "The docs name it"}],
                  "nodes": [{"id": "check", "label": "Check", "role": "verify", "attempts": [{
                      "n": 1, "outcome": "failed", "settled_at": 2.0, "token": "ab12cd",
                      "criteria": {"api": "met", "docs": "met - curl printed the page", "gone": "met"},
                      "observed_criteria": {"api": {"status": "passed", "check": "make test"}},
                      "handoff_unread": "", "child_tools": ["terminal"]}]}]}
        run = ob.dag_to_run(record, "kami")
        self.assertEqual(run["criteria"], [
            {"id": "api", "text": "The API answers", "status": "met", "node": "check", "attempt": 1},
            {"id": "docs", "text": "The docs name it", "status": "unchecked"}])  # a word with evidence is no status
        self.assertEqual(run["criteriaCount"], {"met": 1, "total": 2})
        (attempt,) = run["nodes"][0]["attempts"]
        self.assertEqual(attempt, {"n": 1, "outcome": "failed", "ended": 2.0, "criteria": [{"id": "api", "status": "met"}]})
        sent = json.dumps(run)
        for kept_out in ("curl", "ab12cd", "make test", "observed", "passed", "terminal"):
            self.assertNotIn(kept_out, sent)  # no evidence text, attempt token or runner receipt

    def test_a_stored_pass_affects_only_the_run_status_and_count(self) -> None:
        command = "make test"
        entry = {"status": "passed", "check": command, "tree_digest": "a" * 64}
        attempt = {"n": 1, "outcome": "accepted", "criteria": {"api": "met"}, "observed_criteria": {"api": entry}}
        record = {"criteria": [{"id": "api", "text": "The API answers", "check": command}],
                  "nodes": [{"id": "check", "role": "verify", "attempts": [attempt]}]}
        for outcome, status in (("accepted", "met"), ("failed", "unobserved"), ("blocked", "unobserved")):
            attempt["outcome"] = outcome
            run = self.ob.dag_to_run(record, "kami")
            self.assertEqual(run["criteria"], [
                {"id": "api", "text": "The API answers", "status": status, "node": "check", "attempt": 1}])
            self.assertEqual(run["criteriaCount"], {"met": int(status == "met"), "total": 1})
            self.assertEqual(run["nodes"][0]["attempts"], [
                {"n": 1, "outcome": outcome, "criteria": [{"id": "api", "status": "met"}]}])

    def test_the_bridge_reads_an_attempts_criteria_in_two_places_and_only_for_a_verify_node(self) -> None:
        # the one read OMH's rule needs (`dag_criterion_reads`) and the attempt's own list (`dag_to_run`)
        readers = sorted(name for name, fn in self.fns.items()
                         if re.search(r"\b(last|a)(\[\"criteria\"\]|\.get\(\"criteria\"\))", ast.get_source_segment(self.source, fn)))
        self.assertEqual(readers, ["dag_criterion_reads", "dag_to_run"])
        reads = self._body("dag_criterion_reads")
        self.assertIn("not _dag_verifies(n)", reads)
        self.assertIn('n["id"] in superseded', reads)
        self.assertIn("_dag_last_attempt(n)", reads)  # never an earlier attempt
        self.assertIn("in DAG_CRITERION_STATUSES", reads)
        self.assertIn('isinstance(a.get("criteria"), dict) and _dag_verifies(n)', self._body("dag_to_run"))
        for name in ("dag_criterion_reads", "_dag_checked_status", "_dag_verifies", "_dag_last_attempt"):
            self.assertNotRegex(self._code(name), r"\bopen\(|read_text|read_bytes|Path\(|subprocess|_call\(", name)  # the record only

    def test_no_goal_verdict_is_read_or_derived(self) -> None:
        # the verdict (`verified`, `unverified`, `verify_failed`) and runner receipts are not part of this rule
        code = "\n".join(self._code(name) for name in ("dag_to_run", "dag_criterion_reads", "run_summary"))
        self.assertNotIn("observed_criteria", code)  # only the status helper may consult the stored summary
        checked = self._code("_dag_checked_status")
        self.assertIn("observed_criteria", checked)
        self.assertNotRegex(code + checked, r"verdict|verified|verify_failed|receipt")
        for path in [BRIDGE, *sorted(UI_SRC.rglob("*.ts")), *sorted(UI_SRC.rglob("*.tsx"))]:
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"goal_verdict|verify_failed|verdict_reasons", path.name)

    def test_the_page_shows_the_bridges_words_and_makes_none_up(self) -> None:
        runs = (UI_SRC / "lib" / "runs.ts").read_text(encoding="utf-8")
        adapter = re.sub(r"//.*", "", runs.split("export function fromDag(", 1)[1].split("\n}\n", 1)[0])
        self.assertNotRegex(adapter, r"status|criteriaCount|unchecked")  # the page's own adapter derives no status
        count = runs.split("export function criteriaCount(", 1)[1].split("\n}\n", 1)[0]
        self.assertNotRegex(count, r"\.criteria\b|filter\(|reduce\(")  # the count is read, never counted here
        self.assertIn("CRITERION_STATUSES.find((s) => s === c?.status)", runs)  # an unknown word is no status
        line = (UI_SRC / "runs" / "criteria.tsx").read_text(encoding="utf-8")
        self.assertIn("if (!status) return <li>{criterion.text}</li>;", line)  # no status: the plain line, as before
        self.assertIn('<i aria-hidden="true">{CRITERION_MARK[status]}</i>', line)
        self.assertIn("{t(CRITERION_KEY[status])}", line)  # a mark never stands without its word
        # the plan card, the run's header and the drawer take the count and the read as sent
        self.assertIn("const count = criteriaCount(r);", (UI_SRC / "items" / "plans.ts").read_text(encoding="utf-8"))
        self.assertIn("const criteria = criteriaCount(summary);", (UI_SRC / "runs" / "PlanHeader.tsx").read_text(encoding="utf-8"))
        self.assertIn("(last?.criteria ?? [])", (UI_SRC / "runs" / "NodeDrawer.tsx").read_text(encoding="utf-8"))

    def test_run_and_attempt_notes_are_distinct_and_neither_claims_ci(self) -> None:
        en = (UI_SRC / "i18n" / "en.ts").read_text(encoding="utf-8")
        words = dict(re.findall(r'^  "(crit\.[A-Za-z]+)": "(.*)",$', en, re.M))
        self.assertEqual([words[f"crit.{s}"] for s in ("met", "unmet", "unobserved", "unchecked")],
                         ["met", "unmet", "unobserved", "unchecked"])  # OMH's own status words
        self.assertEqual(words["crit.count"], "{met}/{total} criteria met")  # OMH's `criteria_count`
        self.assertEqual(words["crit.reported"], "Status as the verify node reported it. Not CI, review or merge evidence.")
        self.assertEqual(words["crit.from"], "Read from verify node {node}, attempt {n}")
        self.assertEqual(words["crit.run"], "OMH’s criteria view can differ from the verify node’s report. Not CI, review or merge evidence.")
        for key, text in words.items():
            if key not in ("crit.reported", "crit.run"):
                self.assertNotRegex(text, r"\bCI\b|[Vv]erified|passed|proven", key)
        css = (UI_SRC / "runs" / "criteria.css").read_text(encoding="utf-8")
        green = re.findall(r"([^{}]+)\{[^}]*--ok[^}]*\}", css)
        self.assertEqual([sel.strip().splitlines()[-1] for sel in green], [".crit-st.s-met"])  # nothing else is green


class SignedSelfUpdateFromOneAddress(unittest.TestCase):
    """Rule 20: the updater reads one fixed endpoint, verifies against a pinned key, and is driven from one
    UI module after a click."""

    def test_the_updater_has_one_fixed_endpoint_and_a_pinned_key(self) -> None:
        import base64
        import json

        conf = json.loads(TAURI_CONF.read_text(encoding="utf-8"))
        updater = conf["plugins"]["updater"]
        self.assertEqual(updater["endpoints"], [UPDATE_ENDPOINT])
        self.assertNotIn("dangerousInsecureTransportProtocol", updater)
        self.assertIn("minisign public key", base64.b64decode(updater["pubkey"]).decode("utf-8"))
        self.assertIs(conf["bundle"]["createUpdaterArtifacts"], True)
        self.assertIn(f"`{UPDATE_ENDPOINT}`", DOC.read_text(encoding="utf-8"))

    def test_capabilities_add_only_the_updater_and_restart(self) -> None:
        import json

        perms = json.loads(CAPABILITIES.read_text(encoding="utf-8"))["permissions"]
        # the page only checks: `updater:default` would also let page script download and install by itself
        self.assertEqual(perms, ["core:default", "notification:default", "dialog:allow-open",
                                 "updater:allow-check", "process:allow-restart"])

    def test_only_the_sidebar_updater_module_imports_the_updater(self) -> None:
        users = sorted(
            p.relative_to(UI_SRC).as_posix() for p in UI_SRC.rglob("*.ts*")
            if re.search(r"@tauri-apps/plugin-(updater|process)", p.read_text(encoding="utf-8"))
        )
        self.assertEqual(users, ["sidebar/updater.ts"])
        button = (UI_SRC / "sidebar" / "UpdateButton.tsx").read_text(encoding="utf-8")
        flow = (UI_SRC / "sidebar" / "updateFlow.ts").read_text(encoding="utf-8")
        updater = (UI_SRC / "sidebar" / "updater.ts").read_text(encoding="utf-8")
        # install runs only from the confirm's "Update and restart" (the controller's restart), after the save;
        # Download only downloads, the timer and Check for updates only check
        self.assertEqual(button.count("ctl.restart()"), 2)  # the confirm, and Restart again on the waiting card
        self.assertIn("onConfirm={() => {\n            setAsking(false);\n            ctl.restart();", button)
        self.assertNotIn(".install(", button)
        self.assertEqual(flow.count("installAndRestart("), 1)
        self.assertNotIn(".install(", flow)
        self.assertEqual(updater.count("await update.install();"), 1)
        # what is open is saved before the install, by the shell's start of the quit (session_end.rs), on every system
        self.assertNotIn("saveAndHold", updater)
        shell_install = (SHELL / "updates.rs").read_text(encoding="utf-8").split("pub async fn update_install(", 1)[1]
        self.assertLess(shell_install.index("crate::session_end::quit_and_save(&ask)"),
                        shell_install.index(".install(&held.bytes)"), "what is open is saved before the install")
        # the page asks the shell for the download, the install and the quit-time install; nothing else installs
        self.assertEqual(sorted(set(re.findall(r'"(update_[a-z_]+)"', updater))),
                         ["update_at_quit", "update_cancel", "update_download", "update_failed", "update_held", "update_install",
                          "update_mode"])
        self.assertNotIn("downloadAndInstall", updater)
        # the shell: only updates.rs downloads or installs, and the exit path installs only after its cleanup
        updates = (SHELL / "updates.rs").read_text(encoding="utf-8")
        updates = updates[:updates.index("#[cfg(test)]")]
        self.assertEqual(updates.count(".download("), 1)
        self.assertEqual(updates.count(".install(&"), 2)
        for p in SHELL.glob("*.rs"):
            # updates_rig.rs is the test rig, compiled into test builds only (test_the_update_rig_is_in_test_builds_only)
            if p.name not in ("updates.rs", "updates_rig.rs"):
                src = p.read_text(encoding="utf-8")
                self.assertNotIn("tauri_plugin_updater::Update", src, p.name)
                self.assertNotIn(".install_inner", src, p.name)
        lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        exit_arm = lib[lib.index("if let RunEvent::Exit = event {"):]
        self.assertLess(exit_arm.index("quit_cleanup(handle);"),
                        exit_arm.index("updates.install_at_quit(session_end::ended_by_os());"))

    def test_the_update_rig_is_in_test_builds_only(self) -> None:
        """Rule 20: the rig that points the updater at a feed and key made in the test exists only in test builds; no
        production source can change the updater's address or key (no builder override, no variable, no file)."""
        updates = (SHELL / "updates.rs").read_text(encoding="utf-8").replace("\r\n", "\n")
        self.assertIn('#[cfg(all(test, not(windows)))]\n#[path = "updates_rig.rs"]\nmod rig;\n', updates)
        self.assertEqual(updates.count("updates_rig.rs\""), 1)
        self.assertGreater(updates.index('#[path = "updates_rig.rs"]'), updates.index("#[cfg(test)]"))
        lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        self.assertNotIn("updates_rig", lib)
        self.assertIn(".plugin(tauri_plugin_updater::Builder::new().build())", lib)
        for p in SHELL.glob("*.rs"):
            if p.name == "updates_rig.rs":
                continue
            prod = p.read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
            for seam in ("updater_builder", "UpdaterExt", ".endpoints(", ".pubkey(", "dangerous_insecure", "dangerousInsecure",
                         "tauri::test", "MockRuntime"):
                self.assertNotIn(seam, prod, f"{p.name}: {seam}")
        # the one variable updates.rs reads is the AppImage's own path (where the plugin installs), never an address
        prod = updates.split("#[cfg(test)]", 1)[0]
        self.assertEqual(re.findall(r'env::var(?:_os)?\("([A-Z_]+)"\)', prod), ["APPIMAGE"])
        # the mock app and the signing key are dev-dependencies: a production build never has them
        cargo = (ROOT / "apps" / "omher" / "src-tauri" / "Cargo.toml").read_text(encoding="utf-8")
        deps, dev = cargo.split("[dev-dependencies]", 1)
        self.assertIn('tauri = { version = "2", features = ["tray-icon", "unstable"] }', deps)
        self.assertNotIn('"test"', deps)
        self.assertIn('tauri = { version = "2", features = ["test"] }', dev.split("\n[", 1)[0])


class ReportAProblemAndTheInputTrace(unittest.TestCase):
    """Rule 65: the report's address and allow-listed body, built in the page and opened by the link opener only on
    the person's press; the input trace, off by default, in memory, counts and kinds only, every writer through one
    function."""

    REPORT = UI_SRC / "settings" / "report.ts"
    DIALOG = UI_SRC / "settings" / "ReportDialog.tsx"
    TRACE = UI_SRC / "sessions" / "inputTrace.ts"

    def test_the_address_and_its_bounds(self) -> None:
        report = self.REPORT.read_text(encoding="utf-8")
        self.assertIn('export const ISSUE_URL = "https://github.com/rlaope/oh-my-hermes/issues/new";', report)
        self.assertIn('export const ISSUE_LABEL = "omher";', report)
        self.assertIn("export const REPORT_URL_MAX = 8000;", report)
        self.assertIn("`https://github.com/rlaope/oh-my-hermes/issues/new`", DOC.read_text(encoding="utf-8"))
        # every value goes through its check: versions are numbers only, the system and the CLIs from fixed lists
        self.assertIn("const version = versionNumbers(src.version);", report)
        self.assertIn("const v = versionNumbers(src.system?.version);", report)
        self.assertIn("const hermes = versionNumbers(src.hermesVersion);", report)
        self.assertIn("const id = REPORT_CLIS.find((c) => c === a.id);", report)
        self.assertIn("a.acp?.custom", report)

    def test_omher_sends_nothing_and_opens_only_on_the_press(self) -> None:
        dialog = self.DIALOG.read_text(encoding="utf-8")
        self.assertEqual(dialog.count("openExternal("), 1)
        self.assertIn("const go = () =>\n    void openExternal(url)", dialog)
        self.assertIn('onClick={go} data-testid="report-go"', dialog)
        self.assertIn("navigator.clipboard.writeText(body)", dialog)
        # the trace starts unticked
        self.assertIn('new Set<ReportLineId>(["trace"])', dialog)
        for p in (self.REPORT, self.DIALOG, self.TRACE):
            text = p.read_text(encoding="utf-8")
            for banned in ("fetch(", "XMLHttpRequest", "WebSocket", "sendBeacon", "localStorage", "sessionStorage", "bridge.request"):
                self.assertNotIn(banned, text, f"{p.name}: {banned}")
        # the shell's part reads the system only
        rs = (SHELL / "report.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        for banned in ("Command::new", "std::fs", "File::open", "env::var", "TcpStream", "reqwest"):
            self.assertNotIn(banned, rs)
        menu = (SHELL / "app_menu.rs").read_text(encoding="utf-8")
        self.assertIn('pub const REPORT_EVENT: &str = "menu-report-problem";', menu)
        lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        self.assertIn("} else if app_menu::is_report(event.id().as_ref()) {\n                let _ = app.emit(app_menu::REPORT_EVENT, ());", lib)

    def test_the_trace_is_off_by_default_bounded_and_keeps_no_text(self) -> None:
        trace = self.TRACE.read_text(encoding="utf-8")
        self.assertIn("export const TRACE_MAX = 500;", trace)
        self.assertIn("export const TRACE_MS = 30 * 60_000;", trace)
        self.assertIn("let state: TraceState = { on: false, until: null, expired: false, count: 0 };", trace)
        # an entry holds a count and a kind of the bytes, never the bytes
        entry = trace.split("type Entry = {", 1)[1].split("};", 1)[0]
        self.assertEqual(entry.strip(), "at: number; row: RowKind; program: string; by: Writer; bytes: number; kind: string; keys: number")
        self.assertIn("const bytes = enc.encode(data).length;\n    const kind = byteKinds(data);", trace)
        # a typed run is one entry; lines show seconds; off costs a flag check; a failing trace never stops a write
        self.assertIn('if (m.by === "key" && kind === "text" && last && last.by === "key" && last.kind === "text"', trace)
        self.assertIn("return `${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())} ${e.row}", trace)
        self.assertNotIn("getMilliseconds", trace)
        self.assertIn("  if (state.on && !shielded) record(meta, data);\n  return io.write(id, data, ...(shielded || claimOutput ? guardedWrite : ordinaryWrite));", trace)
        self.assertIn("  } catch {\n    // the trace never costs a keystroke\n  }", trace)
        # every writer goes through writePty (the page's own test lists them; this pins that it exists)
        test = (UI_SRC / "sessions" / "inputTrace.test.ts").read_text(encoding="utf-8")
        self.assertIn('describe("every writer to a terminal\'s program goes through writePty"', test)


class TheOneInstaller(unittest.TestCase):
    """Rule 12: the shell spawns the bridge and, on Install, one fixed installer; nothing else."""

    def test_the_installer_is_the_omher_one_liner_without_the_app(self) -> None:
        setup = SETUP_RS.read_text(encoding="utf-8")
        # The definitions themselves, not the Rust tests that repeat them.
        unix = setup[setup.index("const UNIX: InstallCommand"):]
        unix = unix[: unix.index("\n};")]
        self.assertEqual(_rust_strings(unix), ["/bin/sh", "-c", UNIX_RUN])
        self.assertNotIn("|", UNIX_RUN)
        windows = setup[setup.index("const WINDOWS: InstallCommand"):]
        windows = windows[: windows.index("\n};")]
        self.assertEqual(
            _rust_strings(windows),
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", WINDOWS_RUN],
        )
        env = setup[setup.index("const ENV: &[(&str, &str)]"):]
        self.assertEqual(re.findall(r'"([^"]*)"', env[: env.index(";")]), ["OMH_WITH_DESKTOP", "0", "NO_COLOR", "1"])
        # The doc names the same commands.
        doc = DOC.read_text(encoding="utf-8")
        self.assertIn(f"`{UNIX_RUN}`", doc)
        self.assertIn(f"`{WINDOWS_RUN}`", doc)

    def test_the_programs_tests_make_are_in_test_builds_only(self) -> None:
        # test_program.rs starts `sh` and `cp` to make a test's stand-ins; the app never holds or calls it
        lib = (SHELL_SRC / "lib.rs").read_text(encoding="utf-8")
        self.assertIn("#[cfg(all(test, unix))]\nmod test_program;\n", lib)
        self.assertEqual(lib.count("test_program"), 1)
        for path in sorted(SHELL_SRC.glob("*.rs")):
            if path.name != "lib.rs":
                self.assertNotIn("test_program", path.read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0].split("\nmod tests {", 1)[0], path.name)

    def test_only_three_places_in_the_shell_start_a_process(self) -> None:
        spawns = {}
        for path in sorted(SHELL_SRC.glob("*.rs")):
            text = path.read_text(encoding="utf-8")
            n = (text[: text.index("#[cfg(test)]")] if "#[cfg(test)]" in text else text).count("Command::new(")
            if n:
                spawns[path.name] = n
        # Production code only. bridge.rs starts the bridge with Hermes' Python; setup.rs runs the fixed
        # installer; agent_chat.rs starts a chat session's allow-listed agent (rule 11); accounts.rs runs the
        # CLIs' fixed status / sign-in argv (rule 18); hermes_auth.rs opens the system terminal with
        # `hermes auth add <id> --type api-key` (rule 23) and runs rule 73's `hermes -p <bot> auth reset|remove` with no
        # terminal; dsh_chat.rs runs a DSH chat's message through DeepSeek
        # Harness's headless profile (rule 11); folder_open.rs opens the person's own system terminal in a session's
        # folder with no command (rule 30); peers.rs starts the person's own `ssh` with a fixed argv (rule 31); tasks.rs
        # runs the person's own `gh` / `glab` with a fixed read-only argv (rule 33); claude_usage.rs is the status line
        # relay, which runs the person's own Claude Code status line command as Claude Code would (rule 17);
        # program_resume.rs `exec_command` runs, under `omher --resume-exec`, a program a TERMINALS Shell row's program
        # asked to be restarted, each element one argument and no shell (rule 55); agent_state.rs runs the allow-listed
        # `claude agents --json`, read-only, for a TERMINALS row's state (rule 58); ports.rs runs the system's own `lsof` /
        # `ss` / `netstat` by an absolute path, read-only, for a TERMINALS row's listening ports (rule 61); forward.rs starts the
        # person's own `ssh -G` (the host's config, contacting nothing), then `ssh -N` with loopback `-L`s for a peer
        # bot's localhost link (rule 63); rterm.rs runs End session's one fixed `ssh ... tmux kill-session` for a
        # TERMINALS row on another computer (rule 68; the row's own `ssh` starts through the PTY); keep.rs starts the
        # keeper, omher's own binary as `omher --terminal-keeper` with only `HOME`, for Restart to update (rule 69);
        # conv_move.rs runs the check's and the copy's fixed `ssh` when a conversation moves to another computer (rule 70).
        # cli.rs asks the OS to open one checked `omher://terminal/<id>` for `omher open` (`open` / `xdg-open` /
        # `cmd /c start "" <url>`, each argument separate, no shell string; rule 80).
        # daemon.rs starts omher's own binary as `omher daemon --socket <path>` only when opt-in `~/.omher/agent-cli.json`
        # is enabled (rule 80).
        # worktrees.rs runs fixed read-only/create/remove git commands with no shell and occupancy locks (rule 116).
        # Terminal sessions start theirs through the PTY's `spawn_command`, not `Command::new`.
        self.assertEqual(spawns, {"accounts.rs": 2, "agent_chat.rs": 1, "agent_state.rs": 1, "bridge.rs": 1, "claude_usage.rs": 1, "cli.rs": 1, "conv_move.rs": 1, "daemon.rs": 1, "dsh_chat.rs": 1, "folder_open.rs": 1, "forward.rs": 2, "hermes_auth.rs": 2, "keep.rs": 1, "peers.rs": 1, "ports.rs": 1, "program_resume.rs": 1, "rterm.rs": 1, "setup.rs": 1, "tailscale.rs": 1, "tasks.rs": 1, "user_device.rs": 1, "worktrees.rs": 1})

    def test_the_install_command_takes_nothing_from_the_page(self) -> None:
        lib = (SHELL_SRC / "lib.rs").read_text(encoding="utf-8")
        sig = lib[lib.index("async fn install_engine("):]
        sig = sig[: sig.index(") ->")]
        self.assertNotIn("String", sig)
        self.assertNotIn("&str", sig)
        self.assertIn("Channel<InstallEvent>", sig)

    def test_the_offer_to_add_oh_my_hermes_runs_the_same_installer(self) -> None:
        """The sidebar's "!" popover (the one surface; the + menu's line only opens it) reaches the installer only
        through the gate's `install_engine` call (one place in the UI), and the shell has no second install command."""
        callers = sorted(
            p.relative_to(UI_SRC).as_posix() for p in UI_SRC.rglob("*.ts*")
            if not p.name.endswith(".test.ts") and re.search(r"[\"']install_engine[\"']", p.read_text(encoding="utf-8"))
        )
        self.assertEqual(callers, ["app/BridgeGate.tsx"])
        add = (UI_SRC / "sessions" / "addOmh.ts").read_text(encoding="utf-8")
        self.assertIn("gateShell", add)
        self.assertNotIn("invoke", add)
        # one installer surface: only the "!" popover runs it; the + menu's line opens the popover
        runners = sorted(
            p.relative_to(UI_SRC).as_posix() for p in UI_SRC.rglob("*.tsx")
            if re.search(r"\.run\(\)", p.read_text(encoding="utf-8")) and "getAddOmh" in p.read_text(encoding="utf-8")
        )
        self.assertEqual(runners, ["sidebar/OmhNotice.tsx"])
        lib = (SHELL_SRC / "lib.rs").read_text(encoding="utf-8")
        self.assertEqual(lib.count("setup::install_command("), 1)
        self.assertEqual(re.findall(r"^\s+(install_\w+),$", lib, re.M), ["install_engine", "install_engine_command"])


class LinkChipsFetchNothing(unittest.TestCase):
    """Rules 22 and 112 keep message links inert until the person chooses to open one."""

    def test_preview_has_no_app_capabilities_and_is_not_restored(self) -> None:
        import json

        capability = json.loads((SHELL.parent / "capabilities" / "default.json").read_text(encoding="utf-8"))
        # main + opt-in coexist hidden remote-host (rule 113); never any site-preview-* guest webview
        self.assertEqual(capability["webviews"], ["main", "remote-host"])
        self.assertNotIn("windows", capability)
        self.assertNotIn("remote", capability)
        lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        self.assertIn(".invoke_handler(web_preview::main_only(", lib)
        guest = (SHELL / "web_preview.rs").read_text(encoding="utf-8")
        for guard in ('label == "main" || (crate::remote_web::is_coexist() && label == crate::remote_web::HOST_WINDOW_LABEL)', ".incognito(true)",
                      ".on_navigation(allowed)", "PermissionResponse::Deny", "NewWindowResponse::Deny",
                      ".on_download(|_, _| false)", 'EventTarget::webview("main")', "if allowed(page.url())"):
            self.assertIn(guard, guest)
        ui = (UI_SRC / "preview" / "ChatPreviewPane.tsx").read_text(encoding="utf-8")
        self.assertIn('sandbox="allow-scripts"', ui)
        self.assertIn("allowImages={false}", ui)
        self.assertIn("panelOpen: st.ui.panelOpen && !st.ui.chatPreview", (UI_SRC / "app" / "resumeBoot.ts").read_text(encoding="utf-8"))

    CHIP_FILES = ("chat/parts/LinkChip.tsx", "chat/parts/linkKinds.ts", "ui/brandIcons.tsx")

    def test_chip_code_makes_no_request(self) -> None:
        for name in self.CHIP_FILES:
            text = (UI_SRC / name).read_text(encoding="utf-8")
            for bad in ("fetch(", "XMLHttpRequest", "oembed", "new Image(", "<img", "sendBeacon", "WebSocket"):
                self.assertNotIn(bad, text, f"{name}: {bad}")

    def test_the_shell_opens_web_links_without_credentials_only(self) -> None:
        lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        body = lib[lib.index("pub(crate) fn web_link"):]
        body = body[: body.index("\n}\n")]
        self.assertIn('strip_prefix("https://")', body)
        self.assertIn('strip_prefix("http://")', body)
        self.assertIn("!host.contains('@')", body)
        allowed = lib[lib.index("pub(crate) fn allowed_external"):]
        self.assertIn("is_control()", allowed[: allowed.index("\n}\n")])

    def test_a_terminal_link_opens_only_through_the_one_opener(self) -> None:
        # links in a SESSIONS terminal's output (found in the text, broken across a table cell's rows, or marked by the
        # program with OSC 8): one click rule, one address rule, the app's one opener; nothing fetched, no window
        # opened by the terminal code
        term = UI_SRC / "sessions" / "term"
        links = (term / "engine-links.ts").read_text(encoding="utf-8")
        code = "\n".join(line for line in links.splitlines() if not line.lstrip().startswith(("//", "*", "/**")))
        self.assertIn('import { openExternal } from "../../lib/openExternal";', code)
        # all three kinds go through activateLink, which holds the modifier and the address checks: the OSC 8 handler,
        # the cell-broken address provider (engine-cell-links.ts) and the web-links add-on
        self.assertEqual(code.count("activateLink(e, uri)"), 3)
        self.assertIn("term.options.linkHandler = { activate: (e, uri) => void activateLink(e, uri)", code)
        self.assertNotIn("allowNonHttpProtocols", code)
        body = code[code.index("export function activateLink"):]
        body = body[: body.index("\n}\n")]
        self.assertLess(body.index("linkModifier(event, mac)"), body.index("open(url)"))
        self.assertLess(body.index("webLinkTarget(text)"), body.index("open(url)"))
        rule = code[code.index("export function webLinkTarget"):]
        rule = rule[: rule.index("\n}\n")]
        self.assertIn('u.protocol !== "https:" && u.protocol !== "http:"', rule)
        self.assertIn("u.username || u.password", rule)
        for path in sorted(term.glob("*.ts")) + sorted(term.glob("*.tsx")):
            if path.name.endswith(".test.ts"):
                continue
            text = "\n".join(line for line in path.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith(("//", "*", "/**")))
            for bad in ("window.open", "fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket", "confirm("):
                self.assertNotIn(bad, text, f"{path.name}: {bad}")

    def test_shell_escapes_are_read_passively_and_kept_in_the_page(self) -> None:
        # rule 11: OSC 133 / 7 / 9;4 are listened to, never injected; the folder is from this computer only
        marks = (UI_SRC / "sessions" / "term" / "engine-marks.ts").read_text(encoding="utf-8")
        code = "\n".join(l for l in marks.splitlines() if not l.lstrip().startswith(("//", "*", "/**")))
        self.assertEqual(sorted(re.findall(r"registerOscHandler\((\d+)", code)), ["133", "7", "9"])
        osc7 = code[code.index("export function parseOsc7"):]
        osc7 = osc7[: osc7.index("\n}\n")]
        self.assertIn('!== "file://"', osc7)
        self.assertIn('host !== "localhost"', osc7)
        self.assertIn("[\\x00-\\x1f\\x7f]", osc7)
        for bad in ("localStorage", "fetch(", "invoke(", "WebSocket", "write(", "paste("):
            self.assertNotIn(bad, code)
        engine = (UI_SRC / "sessions" / "term" / "engine.ts").read_text(encoding="utf-8")
        self.assertEqual(engine.count("attachMarks(term, el)"), 1)
        # no hook into the shell from sessions.rs: rule 67's integration lives only in shell_init.rs and its two
        # scripts, and the shell start takes it only while the page's `integrate` (Settings › Terminal) is on
        rs = (SHELL / "sessions.rs").read_text(encoding="utf-8")
        for hook in ("133;", "OSC 7", "PROMPT_COMMAND", "precmd", "ZDOTDIR"):
            self.assertNotIn(hook, rs)
        self.assertEqual(rs.count("crate::shell_init::for_shell(&argv, home)"), 1)
        self.assertIn("let init = if integrate { crate::shell_init::for_shell(&argv, home) } else { None };", rs)
        # this computer's name comes from the system, never from a program, and the page hands it only to OSC 7
        host = (SHELL / "this_host.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        self.assertIn("libc::gethostname(", host)
        self.assertIn("GetComputerNameExW(", host)
        self.assertNotIn("Command::new", host)
        lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        self.assertEqual(lib.count("this_host::name()"), 1)
        self.assertIn("fn host_name() -> String {\n    this_host::name()\n}", lib)
        page = (UI_SRC / "terminal" / "host.ts").read_text(encoding="utf-8")
        self.assertEqual(page.count("setThisHost("), 1)

    def test_shell_integration_is_omhers_own_fixed_script_behind_the_switch(self) -> None:
        # rule 67: the two scripts are built in, written owner-only through a rename and checked before each start;
        # only zsh and bash, only on unix, only omher's own `[<path>, -l]`; the page reads the switch at each start
        init = (SHELL / "shell_init.rs").read_text(encoding="utf-8")
        prod = init.split("#[cfg(test)]", 1)[0]
        self.assertIn('pub const ZSHENV: &str = include_str!("shell_init/zshenv.zsh");', prod)
        self.assertIn('pub const BASH: &str = include_str!("shell_init/bash.bash");', prod)
        self.assertIn('pub const ZDOTDIR_SAVED: &str = "OMHER_SHELL_ZDOTDIR";', prod)
        self.assertIn('pub const ENV_SAVED: &str = "OMHER_SHELL_ENV";', prod)
        self.assertIn("pub const BASH_MIN_MAJOR: u32 = 5;", prod)
        self.assertIn('if argv[1] != "-l" || !p.starts_with(\'/\') {', prod)
        self.assertIn('if argv[1] != "-NoLogo" || !absolute {', prod)
        self.assertIn('"powershell.exe" | "pwsh.exe" => Some(Shell::Pwsh),', prod)
        self.assertIn('argv.extend([OsString::from("-NoExit"), OsString::from("-Command"), OsString::from(pwsh_command())]);', prod)
        self.assertNotIn("EncodedCommand\"", prod)
        self.assertIn('pub const PWSH: &str = include_str!("shell_init/pwsh.ps1");', prod)
        # fg.rs: on macOS and Linux a PowerShell is never the shell itself (no job control; review M2 of wave 4)
        fg = (SHELL / "fg.rs").read_text(encoding="utf-8")
        self.assertIn('pub const NO_JOB_CONTROL: [&str; 2] = ["pwsh", "powershell"];', fg)
        self.assertIn("if rest.iter().any(|a| !a.starts_with('-')) || NO_JOB_CONTROL.iter().any(|s| s.eq_ignore_ascii_case(stem(file_name(&program)))) {", fg)
        self.assertNotIn('"pwsh", "xonsh"', fg)
        self.assertIn('vec![argv[0].clone(), OsString::from("--posix"), argv[1].clone()]', prod)
        self.assertIn('if env("POSIXLY_CORRECT").is_some() || expands {', prod)
        self.assertIn("let expands = file.to_str().is_none_or(|p| p.contains(['$', '`', '(', ')', '\\\\']));", prod)
        self.assertIn("pub const BASH_MIN_MINOR: u32 = 1;", prod)
        self.assertIn('env("BASHOPTS").is_some()\n        || env("SHELLOPTS").is_some()', prod)
        self.assertIn("text.contains(\"ZDOTDIR\")", prod)
        self.assertIn(".mode(0o600).custom_flags(libc::O_NOFOLLOW)", prod)
        self.assertIn("std::fs::rename(&tmp, path)", prod)
        self.assertIn("got == text.as_bytes()", prod)
        for bad in ("Command::new", "spawn_command", "TcpStream", "reqwest"):
            self.assertNotIn(bad, prod)
        for name in ("zshenv.zsh", "bash.bash"):
            script = (SHELL / "shell_init" / name).read_text(encoding="utf-8")
            # bash's one line naming the history puts back the file a plain bash picks (review M1)
            put_back = ("if [[ ${HISTFILE@a} != *x* ]]; then", "  HISTFILE=~/.bash_history")
            code = "\n".join(l for l in script.splitlines() if not l.lstrip().startswith("#") and l not in put_back)
            self.assertIn("builtin unset OMHER_SHELL_", code)
            self.assertIn("']133;'", code)
            for bad in ("history", "HISTFILE", "curl", "/dev/tcp", "eval", "exec ", "BASH_COMMAND"):
                self.assertNotIn(bad, code, f"{name}: {bad}")
        lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        self.assertIn("pr, integrate == Some(true), &home,", lib)
        page = (UI_SRC / "terminal" / "host.ts").read_text(encoding="utf-8")
        self.assertIn("const integrate = readTermSettings().shellIntegration;", page)
        settings = (UI_SRC / "sessions" / "term" / "settings.ts").read_text(encoding="utf-8")
        self.assertIn('  shellIntegration: shellIntegrationDefault(typeof navigator !== "undefined" ? navigator.platform : ""),', settings)
        self.assertIn("export const shellIntegrationDefault = (platform: string): boolean => !/^Win/.test(platform);", settings)

    def test_terminal_pictures_stay_in_the_terminals_memory(self) -> None:
        # rule 11: decoded pictures only in memory, 32 MB per terminal; no Kitty file or shared-memory transfer
        images = (UI_SRC / "sessions" / "term" / "engine-image.ts").read_text(encoding="utf-8")
        self.assertIn("export const IMAGE_STORAGE_MB = 32;", images)
        self.assertIn("storageLimit: IMAGE_STORAGE_MB,", images)
        self.assertNotIn("readKittyFile", images)

    def test_a_programs_clipboard_copy_is_write_only_and_capped(self) -> None:
        # rule 38: OSC 52 writes decoded text to the clipboard, answers no query, reads nothing, is capped and can be
        # turned off; it is the one OSC 52 handler in the page
        osc = (UI_SRC / "sessions" / "term" / "engine-osc52.ts").read_text(encoding="utf-8")
        self.assertIn("export const OSC52_MAX_CHARS = 1_000_000;", osc)
        self.assertIn('b64 === "?") return null;', osc)
        self.assertIn("if (!readTermSettings().osc52) return true;", osc)
        self.assertIn("navigator.clipboard?.writeText(text)", osc)
        # only the terminal with the keyboard, within moments of the person's key or click; no control characters
        self.assertIn("export const OSC52_ACTIVE_MS = 3000;", osc)
        self.assertIn("term.textarea === document.activeElement", osc)
        self.assertIn("/[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f-\\x9f]/", osc)
        for bad in ("readText", "clipboard.read(", "term.input(", ".paste("):
            self.assertNotIn(bad, osc, bad)
        handlers = [p for p in [*UI_SRC.rglob("*.ts"), *UI_SRC.rglob("*.tsx")] if "registerOscHandler(52" in p.read_text(encoding="utf-8")]
        self.assertEqual([p.name for p in handlers], ["engine-osc52.ts"])

    def test_terminal_settings_are_one_record_and_read_no_other_programs_files(self) -> None:
        term = UI_SRC / "sessions" / "term"
        settings = (term / "settings.ts").read_text(encoding="utf-8")
        self.assertIn('export const TERM_KEY = "omher.term";', settings)
        self.assertEqual(settings.count("readStored(TERM_KEY"), 1)
        self.assertEqual(settings.count("saveStored(TERM_KEY"), 1)
        for path in sorted(term.glob("*.ts")) + sorted(term.glob("*.tsx")):
            if path.name.endswith(".test.ts"):
                continue
            text = path.read_text(encoding="utf-8")
            # nothing here reaches the shell or the disk: the palettes are data in the bundle
            for bad in ("invoke(", "@tauri-apps", "readTextFile", "plugin-fs"):
                self.assertNotIn(bad, text, f"{path.name}: {bad}")
            if path.name != "settings.ts":
                self.assertNotIn("localStorage", text, path.name)

    def test_term_import_opens_only_the_two_fixed_prefs_files(self) -> None:
        # rule 11: Import from… reads one of two fixed prefs files, read-only, no symlink, capped, never writes
        body = (SHELL / "term_import.rs").read_text(encoding="utf-8").split("#[cfg(test)]")[0]
        self.assertIn('const ITERM2_PLIST: &str = "Library/Preferences/com.googlecode.iterm2.plist";', body)
        self.assertIn('const TERMINAL_PLIST: &str = "Library/Preferences/com.apple.Terminal.plist";', body)
        self.assertEqual(body.count("home.join("), 1)
        self.assertEqual(body.count(".open("), 1)
        self.assertIn("opts.read(true);", body)
        self.assertIn("libc::O_NOFOLLOW", body)
        self.assertIn("pub const MAX_BYTES: u64 = 8 * 1024 * 1024;", body)
        self.assertIn("pub const MAX_PROFILES: usize = 64;", body)
        for bad in ("write(", "File::create", "OpenOptions::new().write", "fs::write", "remove_file"):
            self.assertNotIn(bad, body, bad)


class OmhNeverReachesOmher(unittest.TestCase):
    def test_no_file_under_src_imports_or_names_apps_omher(self) -> None:
        offenders = []
        for path in sorted((ROOT / "src").rglob("*")):
            if not path.is_file() or path.suffix not in {".py", ".md", ".json", ".toml", ".yaml", ".yml", ".js", ".ts"}:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            if "apps/omher" in text or "apps\\omher" in text:
                offenders.append(str(path.relative_to(ROOT)))
            if path.suffix == ".py" and "omher" in text:
                try:
                    tree = ast.parse(text)
                except SyntaxError:
                    continue
                for node in ast.walk(tree):
                    names = []
                    if isinstance(node, ast.Import):
                        names = [a.name for a in node.names]
                    elif isinstance(node, ast.ImportFrom):
                        names = [node.module or ""]
                    if any(n.split(".")[0] in {"omher", "omher_bridge"} for n in names):
                        offenders.append(f"{path.relative_to(ROOT)} imports {names}")
        self.assertEqual(offenders, [])


class BridgeSubmitsOnlyToTheMainChat(unittest.TestCase):
    def setUp(self) -> None:
        self.source, self.tree, _ = _bridge_ast()

    def test_bot_chat_reply_is_main_history_context_only(self) -> None:
        self.assertIn("130. Reply to one Bot Chat answer", DOC.read_text(encoding="utf-8"))
        fns = _bridge_ast()[2]
        fn = fns["_message_reply"]
        body = ast.unparse(fn)
        self.assertIn("self._bot_chat_history(conn)", body)
        self.assertIn("_reply_stamp(conn", body)
        self.assertIn("self._submit_input(conn, main, text, request, True", body)
        for op in ("session.steer", "approval.respond", "clarify.answer", "kanban.", "send_message"):
            self.assertNotIn(op, body)
        phone_body = ast.unparse(fns["_phone_frame"])
        self.assertIn("message_reply", phone_body)

    def test_exactly_one_prompt_submit_call_site(self) -> None:
        self.assertEqual(self.source.count("prompt.submit"), 1, "prompt.submit named more than once")
        sites = [
            n for n in ast.walk(self.tree)
            if isinstance(n, ast.Constant) and n.value == "prompt.submit"
        ]
        self.assertEqual(len(sites), 1)

    def test_elsewhere_sessions_are_listed_and_never_read(self) -> None:
        """Rule 2: an elsewhere session is listed and linked, nothing else. The op table has `elsewhere.list` and no
        op that reads such a session's messages (`elsewhere.peek` was removed), and the bridge's one `session.history`
        read takes the main chat's id, never an id from the client or the elsewhere list."""
        tables = [n for n in ast.walk(self.tree) if isinstance(n, ast.Dict)
                  and any(isinstance(k, ast.Constant) and k.value == "elsewhere.list" for k in n.keys)]
        self.assertEqual(len(tables), 1)
        ops = {k.value for k in tables[0].keys if isinstance(k, ast.Constant)}
        self.assertEqual({op for op in ops if op.startswith("elsewhere.")}, {"elsewhere.list"})
        self.assertNotIn("elsewhere.peek", self.source)
        protocol = (UI_SRC / "lib" / "protocol.ts").read_text(encoding="utf-8")
        self.assertNotIn('"elsewhere.peek"', protocol)
        reads = [c for c in ast.walk(self.tree) if isinstance(c, ast.Call)
                 and any(isinstance(a, ast.Constant) and a.value == "session.history" for a in c.args)]
        self.assertEqual([ast.unparse(k.value) for c in reads for k in c.keywords if k.arg == "session_id"],
                         ["conn.main_id"])

    def test_that_call_takes_the_main_chat_id_variable(self) -> None:
        calls = []
        for fn in ast.walk(self.tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for call in ast.walk(fn):
                if isinstance(call, ast.Call) and any(
                    isinstance(a, ast.Constant) and a.value == "prompt.submit" for a in call.args
                ):
                    calls.append((fn, call))
        self.assertEqual(len(calls), 1)
        fn, call = calls[0]
        session = [k.value for k in call.keywords if k.arg == "session_id"]
        self.assertEqual(len(session), 1, "prompt.submit must pass session_id")
        self.assertIn(ast.unparse(session[0]), {"chat.runtime_id", "chat.session_id", "main_id", "runtime_id", "sid"})
        # and its caller takes that id from _target (the main chat, or a folder chat this bridge created)
        callers = [f for f in ast.walk(self.tree) if isinstance(f, ast.AsyncFunctionDef) and f.name == "op_chat_send"]
        self.assertEqual(len(callers), 1)
        self.assertIn("await self._target(conn, p)", ast.unparse(callers[0]))
        params = {a.arg for a in fn.args.args + fn.args.kwonlyargs}
        self.assertNotIn("session_id", params, "the submitting function must not take a session id from its caller")

    def test_chat_steer_reaches_only_a_chat_the_bridge_sends_to(self) -> None:
        """Rule 3: `chat.steer` is `op_chat_steer`, the one place `session.steer` is named; it takes its chat from
        `_target` (the main chat, or a folder chat or thread this bridge created; any other id is refused there),
        steers with that chat's own generation and sends nothing else (a refused steer is not resent here)."""
        self.assertEqual(self.source.count('"session.steer"'), 1)
        fns = {f.name: f for f in ast.walk(self.tree) if isinstance(f, ast.AsyncFunctionDef)}
        steer = ast.unparse(fns["op_chat_steer"])
        self.assertIn("'chat.steer': self.op_chat_steer", ast.unparse(fns["__init__"]) if "__init__" in fns else
                      ast.unparse([f for f in ast.walk(self.tree) if isinstance(f, ast.FunctionDef) and f.name == "__init__"
                                   and "self.ops" in ast.unparse(f)][0]))
        self.assertIn("main, chat = await self._target(conn, p)", steer)
        # that chat's own id and its turn's generation (the canonical gateway requires it), nothing else
        self.assertIn("self._call(conn, 'session.steer', session_id=main, text=text, execution_generation=await self._generation(conn, main, chat))", steer)
        calls = re.findall(r"self\.(_call|_submit|_target)\(", steer)
        self.assertEqual(calls, ["_target", "_call"])
        self.assertNotIn("session_id')", steer)  # a client-supplied session_id is never read
        # _target refuses any id this bridge did not create (it never resolves a client id itself)
        target = ast.unparse(fns["_target"])
        self.assertIn("conn.folders.get(fid)", target)
        self.assertIn("raise BridgeError('not_found'", target)
        self.assertIn('"chat.steer"', self.source.split("PEER_FORWARD = frozenset({", 1)[1].split("})", 1)[0])

    def test_leftover_steer_reads_only_the_attached_chats_own_receipt(self) -> None:
        fns = {f.name: ast.unparse(f) for f in ast.walk(self.tree) if isinstance(f, ast.AsyncFunctionDef)}
        body = fns["_leftover_steer"]
        self.assertIn("sid = chat.runtime_id if chat else conn.main_id", body)
        self.assertIn("aid = payload.get('admission_id')", body)
        self.assertIn("'prompt.receipt', session_id=sid, admission_id=aid, include_result=True", body)
        self.assertNotIn("_submit(", body)
        self.assertNotIn("prompt.submit", body)
        event = fns["_main_event"]
        self.assertLess(event.index("await self._leftover_steer"), event.index("raw = p.get('text')"))

    def test_watch_attach_never_makes_a_bot_chat_and_reads_only_history(self) -> None:
        """Rule 3: a bot an automation delivers to is attached with existing_only only; its answer is tagged from
        that chat's own session.history, a read."""
        fns = {f.name: ast.unparse(f) for f in ast.walk(self.tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
        attach = fns["attach_watch_targets"]
        self.assertIn("existing_only=True", attach)
        self.assertNotIn("session.create", attach)
        self.assertNotIn("_main(", attach.replace("_ensure_main(", ""))
        self.assertIn("self._bot_chat_history(conn)", fns["_watch_tag"])
        tag = fns["_watch_tag"] + fns["_bot_chat_history"]
        methods = set(re.findall(r"self\._call\(conn, '([a-z_.]+)'", tag))
        self.assertEqual(methods, {"session.history"})

    def test_a_lost_gateway_is_only_looked_for_never_started(self) -> None:
        """Rule 39: `_recover` asks the probe and attaches only after it said ready, through `_conn` (rule 4's
        `connect_gateway`); the probe is Hermes' read-only discovery and nothing that starts a gateway."""
        fns = {f.name: f for f in ast.walk(self.tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}

        def code(name: str) -> str:  # the function's code, without its docstring, on one line
            fn = fns[name]
            body = fn.body[1:] if fn.body and isinstance(fn.body[0], ast.Expr) and isinstance(fn.body[0].value, ast.Constant) else fn.body
            return " ".join(" ".join(ast.unparse(n) for n in body).split())

        recover = code("_recover")
        self.assertLess(recover.index("ready = await self.gateway_probe(bot['path'])"),
                        recover.index("if not ready or name in self._reattaching: continue"))
        # the only dial: the owner discovery found, after it said ready (`ready` is that owner, never None here)
        self.assertEqual(re.findall(r"self\._conn\([^)]*\)", recover), ["self._conn(name, endpoint=ready)"])
        self.assertLess(recover.index("if not ready or name in self._reattaching: continue"),
                        recover.index("await self._conn(name, endpoint=ready)"))
        self.assertIn("except RecoveryUnsupported as e: log.info", recover)  # an old Hermes: stop, never dial
        for bad in ("gateway_factory", "connect_gateway", "ensure_gateway_runtime", "run_hermes_restart", "subprocess",
                    "os.kill", "signal"):
            self.assertNotIn(bad, recover)
        # the probe is discovery only, and refuses a Hermes that cannot dial a discovered owner as-is
        probe = code("_default_probe")
        self.assertIn("from hermes_cli import gateway_runtime", probe)
        # an update that still holds the install is checked first, with Hermes' own read-only judge
        self.assertLess(probe.index("fenced = getattr(gateway_runtime, '_update_fenced', None)"),
                        probe.index("gateway_runtime.discover_gateway_endpoint, home"))
        self.assertIn("if fenced is not None and await asyncio.to_thread(fenced, {Path(home), self.home}): return None",
                      probe)
        self.assertIn("if 'endpoint' not in inspect.signature(connect_gateway).parameters: raise RecoveryUnsupported", probe)
        for bad in ("connect_gateway(", "ensure_gateway_runtime", "subprocess", "os.kill", "signal"):
            self.assertNotIn(bad, probe)
        # an endpoint reaches the factory, and the default factory dials it with `endpoint=`: connect_gateway only
        # calls ensure_gateway_runtime (which may start a gateway) when it is given none
        self.assertIn("self.gateway_factory(stack, bot['path'], endpoint=endpoint)", code("_conn"))
        self.assertIn("connect_gateway() if endpoint is None else connect_gateway(endpoint=endpoint)",
                      code("_default_connect"))
        self.assertIn("self.gateway_probe = gateway_probe or self._default_probe", self.source)
        self.assertIn("self._reattaching.update(down or [name])", code("op_bots_restart"))
        # the waits rule 39 states: 2 s first, doubling up to 30 s
        consts = {t.id: ast.literal_eval(n.value) for n in self.tree.body if isinstance(n, ast.Assign)
                  for t in n.targets if isinstance(t, ast.Name) and t.id == "RECOVER_POLL"}
        self.assertEqual(consts, {"RECOVER_POLL": (2.0, 30.0)})
        self.assertIn("wait = min(wait * 2, RECOVER_POLL[1])", recover)

    def test_profile_writes_are_only_name_and_picture(self) -> None:
        """Every Hermes profile method the bridge names is a read, except set_asset (the avatar). `profiles.describe` is
        rule 52's read of a bot's computer_use switch."""
        names = {n.value for n in ast.walk(self.tree)
                 if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.startswith("profiles.")}
        self.assertTrue(names <= {"profiles.list", "profiles.set_asset", "profiles.describe"}, sorted(names))
        writes = {n.value for n in ast.walk(self.tree)
                  if isinstance(n, ast.Constant) and n.value in {"profiles.configure", "profiles.create", "profile.yaml"}}
        self.assertEqual(writes, {"profile.yaml"})  # named only by the display-name writer

    def test_folder_chats_come_only_from_session_create_with_a_folder(self) -> None:
        """A folder chat id is minted by the bridge (``folder.open`` → ``session.create`` with the picked cwd);
        ``_target`` resolves ``session`` only through ``conn.folders`` and never forwards a client id."""
        target = [f for f in ast.walk(self.tree) if isinstance(f, ast.AsyncFunctionDef) and f.name == "_target"]
        self.assertEqual(len(target), 1)
        fn = target[0]
        code = [n for n in fn.body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]  # no docstring
        body = "\n".join(ast.unparse(n) for n in code)
        self.assertIn("conn.folders.get(fid)", body)
        self.assertIn("return (chat.runtime_id, chat)", body)
        self.assertNotIn("session_id", body)
        writes = [n for n in ast.walk(self.tree) if isinstance(n, ast.Subscript) and ast.unparse(n.value) == "conn.folders"
                  and isinstance(n.ctx, ast.Store)]
        self.assertEqual(len(writes), 1, "folder chats are registered in one place")
        opener = [f for f in ast.walk(self.tree) if isinstance(f, ast.AsyncFunctionDef) and f.name == "op_folder_open"][0]
        self.assertIn("'session.create'", ast.unparse(opener))
        self.assertIn("cwd=cwd", ast.unparse(opener))

    def test_folder_resume_checks_the_saved_title_before_it_attaches(self) -> None:
        """Rule 3: ``folder.resume`` refuses the main chat, then (admitted under ``conn.admit``) takes a session only
        when omher's own record holds it for this bot and folder, and its saved title (state.db, read-only) is still
        ``FOLDER_CHAT_PREFIX`` + the folder's name, all before its one ``session.resume``; the chat it keeps is a
        folder chat through ``_keep_chat``, and the folder chat cap holds."""
        fns = {f.name: f for f in ast.walk(self.tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
        front = ast.unparse(fns["op_folder_resume"])
        self.assertIn("'folder.resume': self.op_folder_resume", ast.unparse(fns["__init__"]) if "__init__" in fns else self.source)
        self.assertIn("if stored in conn.main_ids:", front)
        self.assertLess(front.index("conn.resuming.get(key)"), front.index("async with conn.admit:"))
        self.assertLess(front.index("async with conn.admit:"), front.index("await self._folder_resume(conn, cwd, stored)"))
        self.assertNotIn("self._call(", front)
        body = ast.unparse(fns["_folder_resume"])
        proof = body.index("is_folder_chat, self.omher_home, conn.name, cwd, stored")
        check = body.index("saved[0] != FOLDER_CHAT_PREFIX + leaf")
        self.assertLess(proof, check)
        self.assertLess(check, body.index("'session.resume'"))
        self.assertEqual(body.count("self._call("), 1)
        self.assertIn("self._call(conn, 'session.resume', session_id=stored)", body)
        self.assertIn("chat.kind != 'folder'", body)
        self.assertIn("MAX_FOLDER_CHATS", body)
        self.assertIn("self._keep_chat(conn, chat)", body)
        self.assertNotIn("session.create", body)
        # folder.open takes the same admission and records its chat; thread.list leaves every recorded one out
        opener = ast.unparse(fns["op_folder_open"])
        self.assertLess(opener.index("async with conn.admit:"), opener.index("MAX_FOLDER_CHATS"))
        self.assertLess(opener.index("'session.create'"), opener.index("record_folder_chat, self.omher_home, conn.name, cwd, chat.stored_id"))
        self.assertIn("folder_chat_ids, self.omher_home, conn.name", ast.unparse(fns["op_thread_list"]))
        # the record: omher's own folder only, a new 600 temp file replaced over it, read without following a link
        self.assertIn('FOLDER_CHATS_FILE = "folder-chats.json"', self.source)
        writer = ast.unparse(fns["record_folder_chat"])
        self.assertIn("tmp = home / f'.{FOLDER_CHATS_FILE}", writer)
        self.assertIn("_write_new(tmp,", writer)
        self.assertIn("os.replace(tmp, home / FOLDER_CHATS_FILE)", writer)
        self.assertIn("0o600)", self.source.split("def _write_new(", 1)[1].split("\n\n", 1)[0])
        reader = ast.unparse(fns["_chat_records"])
        self.assertIn("O_NOFOLLOW", reader)
        self.assertIn("except FileNotFoundError:", reader)
        self.assertIn("if for_update:\n            raise OSError", reader)
        self.assertIn("change(_read_thread_doc(home, name, for_update=True))", ast.unparse(fns["_update_thread_records"]))
        # one shape and one size policy for reader and writer; the write is under the cross-process lock and never
        # publishes a document the reader refuses; folder.open passes every attached chat and says when it failed
        self.assertIn("_FOLDER_CHATS_BYTES, _folder_chat_row, for_update=for_update", ast.unparse(fns["read_folder_chats"]))
        self.assertIn("if valid(row)", reader)
        self.assertIn("len(raw) > limit", reader)
        self.assertIn("len(data) <= _FOLDER_CHATS_BYTES", ast.unparse(fns["_folder_chats_doc"]))
        self.assertIn('FOLDER_CHATS_LOCK = "folder-chats.lock"', self.source)
        self.assertIn("FOLDER_CHATS_KEEP_SECONDS = 30 * 86400", self.source)
        self.assertLess(writer.index("with _folder_chats_locked(home):"), writer.index("read_folder_chats(home, for_update=True)"))
        self.assertLess(writer.index("_kept_folder_chats(rows, held"), writer.index("_write_new(tmp, data)"))
        self.assertIn("if data is None:", writer)
        locker = ast.unparse(fns["_folder_chats_locked"])
        self.assertIn("fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)", locker)
        self.assertIn("msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)", locker)
        self.assertIn("FOLDER_CHATS_LOCK_WAIT", locker)
        self.assertIn("attached=held", opener)
        # the held chats are asked under the lock, right before the write; a resume on its way counts, and its proof
        # check reads the record under the same in-process lock the writer holds (R4-B1)
        self.assertLess(writer.index("with _folder_chats_locked(home):"), writer.index("attached() if callable(attached)"))
        self.assertLess(writer.index("attached() if callable(attached)"), writer.index("_kept_folder_chats(rows, held"))
        self.assertIn("self._held_folder_chats()", opener)
        held = ast.unparse(fns["_held_folder_chats"])
        self.assertIn("c.folders.values()", held)
        self.assertIn("c.resuming", held)
        proof = ast.unparse(fns["is_folder_chat"])
        self.assertLess(proof.index("_FOLDER_CHATS_LOCK.acquire("), proof.index("read_folder_chats(omher_home)"))
        front = ast.unparse(fns["op_folder_resume"])
        self.assertLess(front.index("conn.resuming[key] = fut"), front.index("await self._folder_resume(conn, cwd, stored)"))
        self.assertIn("log.error(", opener)
        self.assertIn("'recorded': recorded", opener)
        # its one caller is folder.open
        callers = {f.name for f in ast.walk(self.tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
                   and any(isinstance(n, ast.Name) and n.id == "record_folder_chat" for n in ast.walk(f))}
        self.assertEqual(callers, {"op_folder_open"})
        reader = ast.unparse(fns["read_session_title"])
        self.assertIn("ro_uri(db)", reader)
        self.assertIn("'SELECT title, cwd FROM sessions WHERE id = ?'", reader)
        for write in ("INSERT", "UPDATE", "DELETE", "write", "commit"):
            self.assertNotIn(write, reader, write)

    def test_media_read_checks_the_bots_own_messages_read_only(self) -> None:
        """`media.read` serves a path only after looking it up in state.db (opened with ``ro_uri``)."""
        fns = {n.name: n for n in ast.walk(self.tree) if isinstance(n, ast.FunctionDef)}
        named = ast.unparse(fns["media_named"])
        self.assertIn("ro_uri(db)", named)
        self.assertIn("role = 'assistant'", named)
        self.assertIn("media_named(profile_dir, path)", ast.unparse(fns["read_media"]))
        # a picture the person sent: a user row of the bot's own chats names it, under the profile's cache/attachments
        self.assertIn("real = user_picture(profile_dir, path)", ast.unparse(fns["read_media"]))
        user_named = ast.unparse(fns["media_user_named"])
        self.assertIn("ro_uri(db)", user_named)
        self.assertIn("role = 'user'", user_named)
        self.assertIn("_USER_MEDIA_SESSIONS", user_named)
        self.assertIn("a.status IN ('queued', 'started')", user_named)
        waiting = ast.unparse(fns["pending_pictures"])
        self.assertIn("ro_uri(db)", waiting)
        for write in ("INSERT", "UPDATE", "DELETE", "commit"):
            self.assertNotIn(write, user_named, write)
            self.assertNotIn(write, waiting, write)
        picture = ast.unparse(fns["user_picture"])
        self.assertIn("media_file(path)", picture)
        self.assertIn("USER_IMAGE_EXTS", picture)
        self.assertIn("os.path.commonpath([root, real]) == root", picture)
        self.assertIn("USER_MEDIA_ROOTS = ('cache', 'attachments')", ast.unparse(self.tree))
        lib = (ROOT / "apps" / "omher" / "src-tauri" / "src" / "lib.rs").read_text(encoding="utf-8")
        self.assertIn("media_target(&path, |p| shell.bridge.served_media(p))", lib)

    def test_skills_list_reads_frontmatter_only_and_follows_links_once(self) -> None:
        """Rule 19: `skills.list` is `read_skills` on the bot's own profile folder. The reader follows symlinked
        folders as Hermes does but reads each real folder once, skips hidden folders, opens only `SKILL.md` for
        reading and only its first 8 KB, writes nothing and calls nothing in Hermes."""
        fns = {n.name: n for n in ast.walk(self.tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        self.assertIn("'skills.list': self.op_skills_list", ast.unparse(fns["__init__"]))
        op = ast.unparse(fns["op_skills_list"])
        self.assertIn("asyncio.to_thread(read_skills, bot['path'])", op)
        self.assertNotIn("conn", op)  # no gateway call: a file read
        names = ("read_skills", "skill_roots", "_scan_skills", "read_skill_head", "_frontmatter_value")
        reader = "\n".join(ast.unparse(fns[n]) for n in names)
        # the profile's own folder first, then the config's skills.external_dirs (parsed, never written)
        roots = ast.unparse(fns["skill_roots"])
        self.assertIn("roots = [profile_dir / 'skills']", roots)
        self.assertIn("_load_yaml(profile_dir / 'config.yaml').get('skills')", roots)
        self.assertIn("cfg.get('external_dirs')", roots)
        self.assertIn("os.walk(root, followlinks=True)", reader)
        self.assertIn("real = os.path.realpath(dirpath)", reader)
        self.assertIn("if real in seen:", reader)
        self.assertIn("n.startswith('.')", reader)
        self.assertIn("skill = here / 'SKILL.md'", reader)
        self.assertIn("read_skill_head(skill)", reader)
        self.assertIn("fh.read(SKILL_HEAD_MAX)", reader)
        self.assertIn("SKILL_HEAD_MAX = 8 * 1024", self.source)
        opens = [c for n in names for c in ast.walk(fns[n])
                 if isinstance(c, ast.Call) and ast.unparse(c.func) == "open"]
        self.assertEqual([ast.unparse(c) for c in opens], ["open(path, 'rb')"])
        for banned in ("write", "unlink", "rename", "mkdir", "rmdir", "touch", "chmod", "subprocess", "self."):
            self.assertNotIn(banned, reader, banned)

    def test_the_model_setup_line_only_fills_the_composer(self) -> None:
        """Rule 19: the one-time line after omher's own install writes into the composer on the person's press
        (`actions.prefill`) and sends nothing; it runs no program, restarts nothing and asks the shell for nothing."""
        app = ROOT / "apps" / "omher" / "src" / "onboarding"
        line = (app / "OmhPromptLine.tsx").read_text(encoding="utf-8")
        logic = (app / "omhPrompt.ts").read_text(encoding="utf-8")
        self.assertIn("getStore().actions.prefill(promptText(p.command!))", line)
        for text in (line, logic):
            for banned in (".send(", "sendWithFiles", "chat.send", "invoke(", "@tauri-apps", "gateShell", "install("):
                self.assertNotIn(banned, text, banned)
        # the command comes from skills.list, never written as a literal
        self.assertNotIn('"/omh-model-setup"', logic)
        self.assertIn("getStore().actions.skills(bot, true)", logic)
        # the plugin check reads the running gateway's list only (rule 25's `list`), never a toggle or an install
        self.assertIn("getStore().actions.pluginsList(bot)", logic)
        for banned in ("togglePlugin", "installPlugin", "plugins.toggle", "plugins.install", "updatePlugin", "removePlugin"):
            self.assertNotIn(banned, logic, banned)

    def test_chat_attach_takes_a_bridge_made_chat_id_and_bytes_only(self) -> None:
        """Every Hermes attach call is made by `op_chat_attach`, with the id `_target` gives (the main chat, or a thread
        or folder chat the bridge created; never a client-supplied id), and no path."""
        fns = {n.name: n for n in ast.walk(self.tree) if isinstance(n, ast.AsyncFunctionDef)}
        attach = fns["op_chat_attach"]
        body = ast.unparse(attach)
        self.assertIn("main, _chat = await self._target(conn, p)", body)
        self.assertNotIn("session_id')", body)
        self.assertNotIn('session_id")', body)
        self.assertIn("session_id=main", body)
        self.assertNotIn("path", body)
        self.assertNotIn("open(", body)
        for name in ("image.attach_bytes", "pdf.attach", "file.attach", "image.attach"):
            users = [f.name for f in fns.values() if any(isinstance(c, ast.Constant) and c.value == name for c in ast.walk(f))]
            # `pdf.attach` knows no session of Hermes' gateway: a PDF goes as a file
            self.assertEqual(users, [] if name in ("image.attach", "pdf.attach") else ["op_chat_attach"], name)
        # every turn says which pictures it takes; without the field Hermes adds each one staged and never sent
        self.assertIn("batch['attachments'] = attachments or None", ast.unparse(fns["_submit"]))

    def test_component_updates_are_fixed_local_metadata_reads(self) -> None:
        feeds = next(n.value for n in self.tree.body if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "_COMPONENT_FEEDS")
        self.assertEqual(ast.literal_eval(feeds), {
            "omh": ("registry.npmjs.org", "/oh-my-hermes/latest"),
            "hermes": ("api.github.com", "/repos/NousResearch/hermes-agent/releases/latest"),
        })
        fns = {f.name: f for f in ast.walk(self.tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
        body = ast.unparse(fns["component_release_request"])
        for fixed in ("host, path = _COMPONENT_FEEDS[component]", "HTTPSConnection(host, timeout=5)",
                      "conn.request('GET', path,", "response.read(512 * 1024 + 1)", "response.status != 200"):
            self.assertIn(fixed, body)
        self.assertEqual([n for n, f in fns.items() if any(
            isinstance(c, ast.Name) and c.id == "component_release_request" for c in ast.walk(f))], ["component_update"])
        self.assertIn('"updates.component": { send: "never"', (UI_SRC / "lib" / "remoteOps.ts").read_text(encoding="utf-8"))
        self.assertIn("102. On this computer only, `updates.component`", (UI_SRC.parents[2] / "docs" / "OMHER-BOUNDARY.md").read_text(encoding="utf-8"))

    def test_bridge_has_no_http_or_llm_client(self) -> None:
        """Rule 5 and rule 54: no LLM client and no HTTP library; the bridge's HTTP uses are `voice_request` (plain
        HTTP to the bot's own gateway's loopback origin, on Hermes' two audio routes only) and `discord_emoji_request`
        (HTTPS strictly to Discord's application emoji endpoints, never messages/channels), both with no proxy and no
        redirect (http.client reads no proxy and follows no redirect)."""
        banned = {"requests", "httpx", "aiohttp", "urllib3", "openai", "anthropic", "urllib.request", "http.client"}
        imported: list[tuple[str, str]] = []
        fns = {f.name: f for f in ast.walk(self.tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
        owner = {id(n): name for name, f in fns.items() for n in ast.walk(f)}
        for node in ast.walk(self.tree):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            for name in names:
                if name in banned or name.split(".")[0] in banned:
                    imported.append((name, owner.get(id(node), "<module>")))
        self.assertEqual(
            sorted(imported),
            [
                ("http.client", "acp_registry_request"),
                ("http.client", "cloud_request"),
                ("http.client", "component_release_request"),
                ("http.client", "discord_emoji_request"),
                ("http.client", "voice_request"),
            ],
        )
        conns = [(owner.get(id(c), "<module>"), ast.unparse(c.func)) for c in ast.walk(self.tree) if isinstance(c, ast.Call)
                 and ast.unparse(c.func).split(".")[-1] in ("HTTPConnection", "HTTPSConnection", "urlopen", "build_opener", "Request")]
        self.assertEqual(
            sorted(conns),
            [
                ("acp_registry_request", "http.client.HTTPSConnection"),
                ("cloud_request", "http.client.HTTPConnection"),
                ("component_release_request", "http.client.HTTPSConnection"),
                ("discord_emoji_request", "http.client.HTTPSConnection"),
                ("voice_request", "http.client.HTTPConnection"),
            ],
        )
        for word in ("ProxyHandler", "set_tunnel", "urlopen", "HTTPRedirectHandler", "voice-config"):
            self.assertNotIn(word, self.source, word)
        body = ast.unparse(ast.Module(body=fns["voice_request"].body[1:], type_ignores=[]))  # the code, without its docstring
        self.assertNotIn("HTTPSConnection", body)
        self.assertIn("path = VOICE_PATHS[which]", body)
        self.assertIn("method = VOICE_METHODS[which]", body)
        self.assertIn("host, port = voice_target(origin)", body)
        self.assertIn("conn.request(method, f'{path}?profile={profile}', body=None if method == 'GET' else body, headers=headers)", body)
        self.assertNotIn("Origin", body)
        self.assertIn("chunk = resp.read(min(65536, VOICE_ANSWER_MAX[which] + 1 - len(raw)))", body)
        # one deadline for the whole exchange, which ends the socket; a ticket of another shape is never sent, and an
        # http.client refusal of a header value (its message holds the value) is dropped
        self.assertIn("watchdog = threading.Timer(timeout, _voice_cut, (held, expired))", body)
        self.assertIn("if not isinstance(ticket, str) or not VOICE_TICKET.fullmatch(ticket):", body)
        self.assertIn("except ValueError:\n    raise VoiceError('voice_failed', 'omher could not build the request to Hermes.')", body)
        self.assertIn("sock.shutdown(socket.SHUT_RDWR)", ast.unparse(fns["_voice_cut"]))
        self.assertLess(body.index("host, port = voice_target(origin)"), body.index("http.client.HTTPConnection("))
        target = ast.unparse(fns["voice_target"])
        self.assertIn("ipaddress.ip_address(host).is_loopback", target)
        self.assertIn("parsed.scheme not in ('http', 'https')", target)
        # https is refused with its own reason: there is no TLS client
        self.assertIn("if parsed.scheme == 'https':\n        raise VoiceError('voice_https',", target)
        paths = next(n.value for n in self.tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "VOICE_PATHS")
        self.assertEqual(
            ast.literal_eval(paths),
            {
                "transcribe": "/api/audio/transcribe",
                "speak": "/api/audio/speak",
                "live_status": "/api/audio/voice-live/status",
                "live_session": "/api/audio/voice-live/session",
                "stt_lease": "/api/audio/stt-lease",
                "tts_lease": "/api/audio/tts-lease",
            },
        )
        # the one caller hands it the origin and ticket from Hermes' own discovery and mint, never from the page
        callers = sorted(n for n, f in fns.items() if n != "voice_request" and any(isinstance(c, ast.Name) and c.id == "voice_request" for c in ast.walk(f)))
        self.assertEqual(callers, ["_voice_send", "exchange"])  # `exchange` is the worker-thread step inside _voice_send
        # discord_emoji_request: strictly pinned to discord.com:443 and Discord Application Emoji endpoints only
        discord_body = ast.unparse(ast.Module(body=fns["discord_emoji_request"].body[1:], type_ignores=[]))
        self.assertIn("http.client.HTTPSConnection(DISCORD_API_HOST, DISCORD_API_PORT, timeout=timeout)", discord_body)
        self.assertIn("DISCORD_EMOJI_ME_PATH", discord_body)
        self.assertIn("DISCORD_EMOJI_LIST_PATH.fullmatch(path)", discord_body)
        self.assertNotIn("/channels/", discord_body)
        self.assertNotIn("/messages", discord_body)
        self.assertNotIn("/webhooks", discord_body)
        self.assertIn("except ValueError:\n    raise BridgeError('discord_sync_failed', 'omher could not build the request to Discord.')", discord_body)
        discord_host = next(n.value for n in self.tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "DISCORD_API_HOST")
        self.assertEqual(ast.literal_eval(discord_host), "discord.com")
        discord_me = next(n.value for n in self.tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "DISCORD_EMOJI_ME_PATH")
        self.assertEqual(ast.literal_eval(discord_me), "/api/v10/applications/@me")

    def test_git_reads_take_no_inherited_redirection_and_never_fetch(self) -> None:
        """Rule 10: _git builds its child's environment from os.environ minus every name _GIT_REDIRECT matches, and
        sets the two no-fetch keys; bridge/tests/test_git_env.py runs it against real repositories."""
        fn = next(f for f in ast.walk(self.tree) if isinstance(f, ast.FunctionDef) and f.name == "_git")
        body = ast.unparse(fn)
        self.assertIn("if not _GIT_REDIRECT.fullmatch(k.upper())", body)
        self.assertIn("'GIT_NO_LAZY_FETCH': '1'", body)
        self.assertIn("'GIT_ALLOW_PROTOCOL': ''", body)
        self.assertIn("env=env", body)
        pattern = next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                       and getattr(n.targets[0], "id", "") == "_GIT_REDIRECT")
        rx = re.compile(ast.literal_eval(pattern.args[0]))
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
                     "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT",
                     "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_7"):
            self.assertTrue(rx.fullmatch(name), name)

    def test_the_only_gh_call_is_the_fixed_pr_view(self) -> None:
        """Rule 21: one `gh` call site, in gh_pr_view, with a fixed argv, a 3 s timeout, no prompt, and a repo and
        number checked before it runs; nothing passes a token to it."""
        fns = {f.name: f for f in ast.walk(self.tree) if isinstance(f, ast.FunctionDef)}
        calls = [(fn.name, c) for fn in fns.values() for c in ast.walk(fn)
                 if isinstance(c, ast.Call) and ast.unparse(c.func) == "subprocess.run"]
        # _hermes_run: rule 24's one `hermes -p <bot> cron create` for the briefing (rule 41's run_hermes_mcp is a
        # Popen, pinned in AppsThroughTheBotsOwnHermes, as is rule 43's run_omh_read in MessagingPlatformsThroughOmh;
        # _windows_kill_tree: rule 49's fixed taskkill, pinned in StopRunEndsTheTreeOnWindows)
        # _git_ship and _ship_gh: rule 93's ship row, pinned in DiffShipRowIsRule93
        self.assertEqual(sorted(name for name, _ in calls), ["_git", "_git_ship", "_hermes_run", "_run_usage_cli", "_ship_gh", "_windows_kill_tree", "gh_pr_view", "run_hermes_restart"])
        fn = fns["gh_pr_view"]
        body = ast.unparse(ast.Module(body=fn.body[1:], type_ignores=[]))  # the code, without its docstring
        self.assertIn("timeout=timeout", body)
        self.assertIn("PR_REPO.match(repo)", body)
        self.assertIn("'GH_PROMPT_DISABLED': '1'", body)
        for word in ("token", "GH_TOKEN", "GITHUB_TOKEN", "auth"):
            self.assertNotIn(word, body)
        self.assertIn("PR_TIMEOUT = 3.0", self.source)
        self.assertIn("PR_TTL = 300.0", self.source)
        self.assertIn("PR_POOL = 4", self.source)
        self.assertIn("PR_CALLS_PER_MIN = 30", self.source)
        self.assertIn("PR_THREAD_CALLS_PER_MIN = 20", self.source)
        self.assertIn("PR_TTL_MISS = 60.0", self.source)
        self.assertIn("PR_THREAD_MAX = 3", self.source)
        refs = [c for c in ast.walk(self.tree) if isinstance(c, ast.Name) and c.id == "gh_pr_view"]
        prstates = next(c for c in ast.walk(self.tree) if isinstance(c, ast.ClassDef) and c.name == "PrStates")
        # one use: PrStates' default look-up; op_runs_prs and op_thread_prs reach it only through PrStates
        self.assertEqual(len(refs), 1)
        self.assertIn(refs[0], list(ast.walk(prstates)))
        one = ast.unparse(next(f for f in ast.walk(prstates) if isinstance(f, ast.FunctionDef) and f.name == "_one"))
        self.assertIn("with self._gate:", one)  # at most PR_POOL at once
        self.assertIn("if not self._may_call(now, thread):", one)  # at most PR_CALLS_PER_MIN a minute, threads fewer
        self.assertIn("pr_checks_of(view.get('statusCheckRollup'))", one)  # the rollup reduced to one word
        users = sorted(f.name for f in ast.walk(self.tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
                       and any(isinstance(c, ast.Attribute) and c.attr == "prs" and ast.unparse(c) == "self.prs"
                               for c in ast.walk(f)))
        self.assertEqual(users, ["__init__", "op_runs_prs", "op_thread_prs"])  # __init__: the one shared PrStates

    def test_no_gh_verb_that_changes_github(self) -> None:
        """Rules 21 and 33: nothing in the bridge or the desktop shell asks `gh` (or `glab`) to merge, close, comment,
        edit, review or otherwise write: no such argv word appears outside comments and tests."""
        verbs = ("merge", "close", "reopen", "comment", "edit", "ready", "create", "delete", "lock", "unlock",
                 "transfer", "approve", "--method", "-X", "--input", "--body", "--add-label")
        # rule 93's one `gh pr create` lives only in ship_pr and its runner _ship_gh (DiffShipRowIsRule93)
        rest = self.source
        for own in ("ship_pr", "_ship_gh"):
            fn = next(f for f in ast.walk(self.tree) if isinstance(f, ast.FunctionDef) and f.name == own)
            rest = rest.replace(ast.get_source_segment(self.source, fn) or "", "")
        bridge = [ln for ln in rest.splitlines() if not ln.lstrip().startswith("#")]
        gh_lines = [ln for ln in bridge if "gh" in ln and "[" in ln]
        for ln in gh_lines:
            for v in verbs:
                self.assertNotIn(f"'{v}'", ln)
                self.assertNotIn(f'"{v}"', ln)
        for path in sorted(SHELL.glob("*.rs")):
            text = path.read_text(encoding="utf-8")
            if not re.search(r'"(?:gh|gh\.exe|glab)"', text):
                continue
            code = text.split("#[cfg(test)]", 1)[0]
            lines = [ln for ln in code.splitlines() if not ln.lstrip().startswith("//")]
            for v in verbs:
                hits = [ln.strip() for ln in lines if f'"{v}"' in ln]
                self.assertEqual(hits, [], f"{path.name}: {v}")

    def test_bridge_never_posts_to_a_messenger(self) -> None:
        """Rule 2: a reply target is text handed to the bot. The bridge imports no sender (Hermes'
        send_message tool, its platform adapters, a Slack or Discord client), names no messenger API and
        runs no `hermes send`; the command appears only inside the block the bot reads."""
        # subprocess is imported for rule 10's git reads, rule 21's one `gh pr view` (checked below and in
        # test_the_only_gh_call_is_the_fixed_pr_view) and rule 29's one Hermes restart (RestartOneBotOnAPress).
        banned_roots = {"slack_sdk", "slack_bolt", "discord", "telegram"}
        banned_parts = ("send_message", "gateway.platforms", "plugins.platforms", "gateway.delivery")
        imported = []
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Import):
                imported += [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                imported.append(node.module or "")
        offenders = [n for n in imported if n.split(".")[0] in banned_roots or any(p in n for p in banned_parts)]
        self.assertEqual(offenders, [])
        # Rule 17's Windows quota probe builds STARTUPINFO, which launches no process.
        runs = [c for c in ast.walk(self.tree) if isinstance(c, ast.Call)
                and ast.unparse(c.func).startswith("subprocess.") and ast.unparse(c.func) != "subprocess.STARTUPINFO"]
        self.assertEqual(sorted(ast.unparse(c.args[0]) for c in runs),
                         ["['git', '-c', 'core.quotepath=off', *args]",  # rule 93's _git_ship (DiffShipRowIsRule93)
                          "['git', *pre, *args]",
                          "[_windows_taskkill(), '/T', '/F', '/PID', str(int(pid))]",  # rule 49, pinned in StopRunEndsTheTreeOnWindows
                          "[gh, 'pr', 'view', str(number), '-R', repo, '--json', 'state,isDraft,mergedAt,url,statusCheckRollup,headRefOid']",
                          "[gh, *argv]",  # rule 93's _ship_gh: `auth status` or `pr create` only
                          "argv", "argv", "argv", "argv", "argv", "argv", "argv", "argv", "argv"])  # argv: rule 17's _run_usage_cli (UsageCliQuotaBoundary), rule 29's restart_argv (RestartOneBotOnAPress),
        # rule 24's brief_create_argv (`hermes -p <bot> cron create`, pinned in bridge/tests/test_brief_setup.py), rule
        # 41's mcp_argv (AppsThroughTheBotsOwnHermes), rule 43's omh_read_argv over OMH_READS
        # (MessagingPlatformsThroughOmh), rule 62's capped read of the argv _git built (_git_capped,
        # FolderGitStateIsOneHardenedRead), rule 74's kanban_argv (KanbanItemsThroughHermesOwnCli),
        # rule 117's read-only _run_gh_capped, and rule 118's allow-listed _probe_agent_version
        for host in ("slack.com/api", "discord.com/api", "api.telegram.org", "hooks.slack.com"):
            self.assertNotIn(host, self.source)
        hermes_send = [fn.name for fn in ast.walk(self.tree) if isinstance(fn, ast.FunctionDef)
                       and any(isinstance(c, ast.Constant) and isinstance(c.value, str) and "hermes send" in c.value
                               for c in ast.walk(fn))]
        self.assertEqual(hermes_send, ["reply_block"])
        for call in ast.walk(self.tree):
            if isinstance(call, ast.Call):
                self.assertFalse(any(isinstance(a, ast.Constant) and a.value in {"send_message", "send.message"}
                                     for a in call.args), ast.unparse(call))


class ThreadPullRequests(unittest.TestCase):
    """Rule 40: a thread's PRs. The links come from the bot's own answers of a thread the bridge created or listed, read
    from its state.db with no gateway call; their state comes only through rule 21's one `gh pr view`; a check's name is
    never read; a peer bot's threads are never read."""

    RULE_40 = (
        "40. A bot's thread shows the pull requests its bot linked there, through rule 21's one fixed `gh pr view` read,"
        " under its cache and limits.",
        "A thread's pull request is any full pull request link the bot wrote in its own answer in that thread, whoever's"
        " pull request it is, never one in the person's message, a tool's output or the summary Hermes writes when it"
        " compresses a conversation",
        "read only and only for a thread it created or listed, and makes no gateway call for it, so a thread that is not"
        " open in omher is never resumed or attached to be read.",
        "To find them the bridge reads that thread's saved user and assistant rows across Hermes' compression of it",
        "only to follow the sessions a compression made one conversation, both ways, 32 steps and 64 sessions at most)",
        "a number of one to seven digits with no leading zero, the newest three of a thread, and keeps only those links,"
        " until the thread has a new row.",
        "The tick runs while omher's window is hidden too (rule 36), so a pull request that starts failing can still notify.",
        "A thread whose row was never in view and that was never opened is not read. At most two threads are read at a time.",
        "A Refresh asks GitHub again only once the kept answer is 10 seconds old.",
        "A bot on another computer has no threads in omher (rule 31 forwards no thread request), and a thread of such a bot"
        " is never read this way.",
        "raises at most one system notification for each failing head commit and never two for the same pull request"
        " within 6 hours",
        "in this computer's storage for the app (`omher.prNotified`), and nothing else.",
        "This changes no thread's state and starts, steers or stops nothing.",
    )

    @classmethod
    def setUpClass(cls) -> None:
        cls.source, cls.tree, _ = _bridge_ast()

    def test_the_doc_states_rule_40(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for sentence in self.RULE_40:
            self.assertIn(_flat(sentence), text)

    def test_a_threads_pr_comes_from_the_bots_own_answers_only(self) -> None:
        """Rule 40: a thread's PR is a full link in one of the bot's own answers of that thread, read from its state.db
        with no gateway call (never resumed), only for a thread this bridge created or listed; the link is checked
        strictly before any call; a check's name is never read."""
        fns = {f.name: f for f in ast.walk(self.tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
        op = ast.unparse(fns["op_thread_prs"])
        self.assertIn("tid = self._thread_known(conn, p.get('thread'))", op)
        self.assertIn("sid, running = (chat.stored_id if chat else tid, bool(chat and chat.in_turn))", op)
        self.assertIn("await asyncio.to_thread(thread_last_row, conn.bot['path'], sid)", op)
        self.assertIn("await asyncio.to_thread(read_thread_rows, conn.bot['path'], sid)", op)
        self.assertIn("thread_pr_refs(chat_messages(rows", op)
        self.assertNotIn("self._call(", op)  # no gateway call: never a history read of a stored id, never a resume
        for name in ("read_thread_rows", "thread_last_row", "thread_lineage"):
            rows = ast.unparse(ast.Module(body=fns[name].body[1:], type_ignores=[]))  # without its docstring
            if name != "thread_lineage":  # it reads through the caller's read-only connection
                self.assertIn("ro_uri(db)", rows)  # read-only
                self.assertIn("ids = thread_lineage(con, session_id)", rows)  # across Hermes' compression of it
                self.assertIn("WHERE session_id IN (", rows)
            for word in ("INSERT", "UPDATE", "DELETE", "reasoning", "tool_calls", "api_content", "commit"):
                self.assertNotIn(word, rows)
        self.assertIn("LINEAGE_STEPS = 32", self.source)
        self.assertIn("LINEAGE_MAX = 64", self.source)
        self.assertIn("role IN ('user', 'assistant')", ast.unparse(fns["read_thread_rows"]))
        self.assertIn("if text.lstrip().startswith(COMPACTION_PREFIXES) or any((m in text for m in COMPACTION_MARKERS)):\n"
                      "            text = ''", ast.unparse(fns["read_thread_rows"]))  # Hermes' compaction summary is never the bot's answer
        refs = ast.unparse(fns["thread_pr_refs"])
        self.assertIn("m.get('role') != 'assistant'", refs)
        self.assertIn("THREAD_PR_URL.finditer", refs)
        url = re.search(r'THREAD_PR_URL = re\.compile\((.*?)\)\n', self.source, re.S).group(1)
        self.assertIn(r"https://github\.com/", url)
        self.assertIn("[1-9][0-9]{0,6}", url)
        self.assertIn("(?![A-Za-z0-9_/])", url)
        checks = ast.unparse(fns["pr_checks_of"])
        for word in ("'name'", "'context'", "'description'", "'detailsUrl'", "'targetUrl'", "'workflowName'"):
            self.assertNotIn(word, checks)
        # a peer bot's threads cross (rule 31, #3172), but a thread's PRs are read on this computer only
        forward = re.search(r"PEER_FORWARD = frozenset\(\{(.*?)\}\)", self.source, re.S).group(1)
        self.assertNotIn('"thread.prs"', forward)
        self.assertEqual(sorted(re.findall(r'"(thread\.[a-z]+)"', forward)),
                         ["thread.create", "thread.list", "thread.open", "thread.remove"])


class AccountsNeverCarryAToken(unittest.TestCase):
    """Rule 13: fake CLI homes, omher account folders and CLIProxyAPI auth files full of token-like keys; no accounts
    payload the bridge returns may name one, and the app runs only the CLIs' own fixed status / sign-in argv."""

    TOKEN_KEYS = ("access_token", "refresh_token", "id_token", "api_key", "OPENAI_API_KEY", "tokens", "primaryApiKey")
    ACCOUNTS_RS = ROOT / "apps" / "omher" / "src-tauri" / "src" / "accounts.rs"
    LIB_RS = ROOT / "apps" / "omher" / "src-tauri" / "src" / "lib.rs"

    def test_fuzzed_auth_files_never_reach_an_accounts_payload(self) -> None:
        import importlib.util
        import json
        import random
        import sys
        import tempfile

        spec = importlib.util.spec_from_file_location("omher_bridge_boundary", BRIDGE)
        ob = importlib.util.module_from_spec(spec)
        sys.modules["omher_bridge_boundary"] = ob
        spec.loader.exec_module(ob)
        rnd = random.Random(12)
        secret = "sk-SECRET-boundary"
        for round_ in range(25):
            with tempfile.TemporaryDirectory() as d:
                home = Path(d)
                cpa = home / ".cli-proxy-api"
                cpa.mkdir()
                (cpa / "config.yaml").write_text('server:\n  port: 8317\nmanagement:\n  secret-key: "k"\n', encoding="utf-8")
                for i in range(rnd.randint(1, 5)):
                    body = {"email": rnd.choice([f"a{i}@example.com", {"access_token": secret}])}
                    body.update({k: secret for k in rnd.sample(self.TOKEN_KEYS, rnd.randint(1, len(self.TOKEN_KEYS)))})
                    (cpa / f"claude-a{i}@example.com.json").write_text(json.dumps(body), encoding="utf-8")
                # the CLIs' own homes on this computer
                (home / ".codex").mkdir()
                (home / ".codex" / "auth.json").write_text(json.dumps(
                    {"OPENAI_API_KEY": secret, "auth_mode": rnd.choice(["chatgpt", secret, {"id_token": secret}]),
                     "tokens": {k: secret for k in self.TOKEN_KEYS}}), encoding="utf-8")
                (home / ".claude.json").write_text(json.dumps({"oauthAccount": rnd.choice(
                    [{"emailAddress": "owner@example.com"}, {"emailAddress": {"refresh_token": secret}}, secret]),
                    "primaryApiKey": secret}), encoding="utf-8")
                for rel in (".pi/agent/auth.json", ".omp/agent/agent.db"):
                    (home / rel).parent.mkdir(parents=True)
                    (home / rel).write_text(json.dumps({k: secret for k in self.TOKEN_KEYS}), encoding="utf-8")
                for cli in ob.ACCOUNT_CLIS:
                    folder = home / ".omher" / "accounts" / cli / f"acct-{round_}"
                    folder.mkdir(parents=True)
                    (folder / "account.json").write_text(json.dumps(
                        {"label": rnd.choice(["Work", {"access_token": secret}, 3]), "api_key": secret}), encoding="utf-8")
                    (folder / "auth.json").write_text(json.dumps({k: secret for k in self.TOKEN_KEYS}), encoding="utf-8")
                    (folder / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "w@example.com"},
                                                                     "primaryApiKey": secret}), encoding="utf-8")
                (home / ".omher" / "accounts" / "labels.json").write_text(
                    json.dumps({"claude": {"id_token": secret}, "codex": secret[:3]}), encoding="utf-8")
                for which in (lambda c: f"/bin/{c}", lambda c: None):
                    text = json.dumps(ob.read_accounts(home, now=1.0, which=which))
                    for needle in self.TOKEN_KEYS + (secret, "SECRET"):
                        self.assertNotIn(needle, text)

    def test_cliproxyapi_logins_are_listed_from_file_names_only(self) -> None:
        """Rule 18's CLIProxyAPI sentence: its auth files are listed by name and never opened (a fuzzed auth dir
        full of tokens), the bridge never calls CLIProxyAPI (no port, no management path, no HTTP client), and a
        CLIProxyAPI row can never become the account a session starts with."""
        import importlib.util
        import json
        import sys
        import tempfile
        from unittest import mock

        spec = importlib.util.spec_from_file_location("omher_bridge_cpa", BRIDGE)
        ob = importlib.util.module_from_spec(spec)
        sys.modules["omher_bridge_cpa"] = ob
        spec.loader.exec_module(ob)
        secret = "sk-ant-oat01-BOUNDARY"
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            cpa = home / ".cli-proxy-api"
            cpa.mkdir()
            (cpa / "config.yaml").write_text('oauth:\n  auth-dir: "~/.cli-proxy-api"\n', encoding="utf-8")
            for i in range(5):
                (cpa / f"claude-0000000{i}-a{i}@example.com.json").write_text(
                    json.dumps({k: secret for k in self.TOKEN_KEYS}), encoding="utf-8")
            real_open = open
            opened: list[str] = []

            def spy(path, *a, **k):
                opened.append(str(path))
                return real_open(path, *a, **k)

            with mock.patch("builtins.open", spy), mock.patch("io.open", spy):
                payload = json.dumps([ob.read_accounts(home, now=1.0, which=lambda c: None),
                                      ob.read_usage(home, now=1.0, which=lambda c: None)])
            self.assertEqual([p for p in opened if p.endswith(".json") and ".cli-proxy-api" in p], [])
            self.assertNotIn(secret, payload)
            self.assertEqual(payload.count("@example.com"), 10)  # 5 rows + 5 meter lines
            with self.assertRaises(ob.BridgeError):
                ob.set_active_account("claude", "cpa:1", home)
        src = BRIDGE.read_text(encoding="utf-8")
        for bad in ("8317", "/v0/management", "/v8/management", "management-key", "X-Management-Key"):
            self.assertNotIn(bad, src, bad)

    def test_the_app_runs_only_the_fixed_status_and_sign_in_argv(self) -> None:
        src = self.ACCOUNTS_RS.read_text(encoding="utf-8")
        prod = src[: src.index("#[cfg(test)]")]
        fixed = prod[prod.index("pub fn fixed_args"):]
        fixed = fixed[: fixed.index("\n}\n")]
        argv = re.findall(r'\("(\w+)", Step::(\w+)\) => Some\(&\[([^\]]*)\]\)', fixed)
        self.assertEqual(
            [(cli, step, [a.strip().strip('"') for a in args.split(",")]) for cli, step, args in argv],
            [("claude", "Status", ["auth", "status", "--json"]), ("claude", "Login", ["auth", "login"]),
             ("claude", "Version", ["--version"]), ("codex", "Help", ["--help"]),
             ("codex", "Status", ["login", "status"]), ("codex", "Login", ["login"]), ("codex", "Version", ["--version"])])
        self.assertIn("_ => None", fixed)
        # every spawn goes through `command(program, args, …)`, whose args come from `fixed_args` only
        self.assertEqual(prod.count("Command::new("), 2)  # the CLI itself, or cmd.exe /c for a Windows npm shim
        # the second argument of every `run_to_end(…)` / `command(…)` call is a `fixed_args` result
        calls = re.findall(r"\b(?:run_to_end|command)\(&?program, (\w+)", prod)
        self.assertEqual(len(calls), 6, calls)
        self.assertEqual(set(calls), {"args", "help_args"})
        self.assertNotIn(".arg(", prod.replace('c.arg("/c").arg(program)', ""))
        # the page names a CLI and an account id; no Tauri command takes a program or an argument
        lib = self.LIB_RS.read_text(encoding="utf-8")
        for cmd in ("account_status", "account_version", "account_login_start", "account_login_cancel", "account_clis", "account_env"):
            sig = lib[lib.index(f"async fn {cmd}("):]
            sig = sig[: sig.index(")")]
            self.assertNotRegex(sig, r"\b(argv|args|program|command|path)\b", cmd)
        self.assertNotIn("keyring", lib + src)
        self.assertNotIn("cpa_send", lib)

    def test_every_rust_spawn_site_takes_the_host_environment(self) -> None:
        # inside a Linux AppImage AppRun's library and Python paths would break a host program: every file that starts
        # one with `Command::new` also applies `crate::appimage::host_env` (appimage.rs), the status line relay included
        for path in sorted((ROOT / "apps" / "omher" / "src-tauri" / "src").glob("*.rs")):
            text = path.read_text(encoding="utf-8")
            prod = text[: text.index("#[cfg(test)]")] if "#[cfg(test)]" in text else text
            if "Command::new(" in prod:
                self.assertIn("crate::appimage::host_env", prod, path.name)
        relay = (ROOT / "apps" / "omher" / "src-tauri" / "src" / "claude_usage.rs").read_text(encoding="utf-8")
        run_user = relay.split("pub fn run_user", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("crate::appimage::host_env(&mut cmd);", run_user)

    def test_the_relay_is_added_only_for_claude_on_macos_and_linux_outside_an_appimage(self) -> None:
        # rule 11 / 17: start_agent asks claude_usage for the relay's argument with this host; it adds nothing for any
        # other agent, without the person's own status line, on Windows or inside an AppImage (the Rust tests pin each case)
        src = ROOT / "apps" / "omher" / "src-tauri" / "src"
        sessions = (src / "sessions.rs").read_text(encoding="utf-8")
        start = sessions.split("pub fn start_agent", 1)[1].split("\n    }\n", 1)[0]
        self.assertEqual(start.count("let host = crate::claude_usage::RelayHost::current();"), 1)
        # rule 66: the hooks join the same `--settings`, and only through `with_hooks`, which adds nothing with the switch
        # off, for another agent or where the relay does not run (the Rust tests pin each case)
        self.assertEqual(start.count("crate::claude_hooks::with_hooks(crate::claude_usage::terminal_args(agent_id, cwd, account_env, &host), agent_id, hooks, &host)"), 1)
        relay = (src / "claude_usage.rs").read_text(encoding="utf-8")
        args = relay.split("pub fn terminal_args", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('if agent_id != "claude" || !host.enabled() {', args)
        # only for a person with a status line of their own (rule 17): none means no --settings at all
        self.assertIn("let Some(user) = user_status_line(Some(cwd), &config_dir(home, account_env, host.claude_config.as_deref())) else {", args)
        self.assertIn("!self.windows && !self.appimage", relay)
        hooks = (src / "claude_hooks.rs").read_text(encoding="utf-8")
        with_hooks = hooks.split("pub fn with_hooks", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('if !on || agent_id != "claude" || !host.enabled() || host.home.is_none() {', with_hooks)
        # rule 66: the page's switch is the only way in, and only a true adds them
        lib = (src / "lib.rs").read_text(encoding="utf-8")
        self.assertIn("&account_env, hooks == Some(true), cols, rows,", lib)

    def test_the_hook_relay_reads_four_fields_prints_nothing_and_decides_nothing(self) -> None:
        # rule 66: the relay's input is a struct of four fields (serde skips the rest unkept); it writes only under
        # ~/.omher/hooks/claude, starts no program, prints nothing and exits 0; every hook but SessionEnd is async
        src = ROOT / "apps" / "omher" / "src-tauri" / "src"
        text = (src / "claude_hooks.rs").read_text(encoding="utf-8").replace("\r\n", "\n")
        prod = text.split("#[cfg(test)]\nmod tests", 1)[0]
        code = "\n".join(l for l in prod.splitlines() if not l.lstrip().startswith("//"))
        inp = code.split("pub struct Input {", 1)[1].split("\n}\n", 1)[0]
        self.assertEqual(re.findall(r"pub (\w+):", inp), ["session_id", "hook_event_name", "tool_name", "notification_type"])
        for banned in ("Command::new", "stdout()", "stderr()", "println!", "print!", "eprint", "std::process::exit"):
            self.assertNotIn(banned, code, banned)
        main = code.split("pub fn relay_main() -> i32 {", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("catch_unwind", main)
        # review S2: the panic hook is silenced first, so a panic prints nothing on stderr
        self.assertEqual(main.strip().splitlines()[0].strip(), "std::panic::set_hook(Box::new(|_| {}));")
        # review S1 and S3: the record is written under the folder's lock; the input is bounded by size and time
        self.assertIn("let Some(_held) = lock(&d) else { return Ok(false) };", code)
        self.assertIn("pub const INPUT_MAX: u64 = 8 * 1024 * 1024;", code)
        self.assertIn("pub const INPUT_WAIT: Duration = Duration::from_millis(500);", code)
        self.assertIn("pub const LOCK_WAIT: Duration = Duration::from_millis(300);", code)
        self.assertTrue(main.rstrip().endswith("0"), main)
        self.assertIn('home.join(".omher").join("hooks").join("claude")', code)
        self.assertIn('"async": true', code)
        self.assertIn('json!({"type": "command", "command": command, "timeout": 1})', code)
        self.assertIn('"SessionEnd": all(false)', code)
        self.assertIn('pub const NOTIFY_MATCHER: &str = "permission_prompt|elicitation_dialog|elicitation_url_dialog";', code)
        # the page (review M3, S1, S2): a wait is met by a key or card answer from HOOK_LAG_MS before its stamp, or by
        # output that works; a stop holds only without work; "before the row started" means this run of its program
        ui = (ROOT / "apps" / "omher" / "src" / "sessions")
        state = (ui / "agentState.ts").read_text(encoding="utf-8").replace("\r\n", "\n")
        self.assertIn("export const HOOK_LAG_MS = 250;", state)
        # review R5: for a wait only the beats after the event count
        self.assertIn("if (wait && ((i.keyAt !== undefined && i.keyAt >= h.at - HOOK_LAG_MS) || outputWorking(i.beats?.filter((b) => b.at > h.at), i.keyAt, i.now))) return null;", state)
        self.assertIn('if (h.event === "stop" && ((i.enterAt !== undefined && i.enterAt > h.at) || i.working)) return null;', state)
        sess = (ui / "sessions.ts").read_text(encoding="utf-8").replace("\r\n", "\n")
        self.assertIn("termActs.patch(id, { runAt: began }, true);", sess)
        self.assertIn("since: termActs.get(r.id).runAt ?? r.startedAt", sess)
        self.assertIn("termActs.patch(id, { keyAt: at });", sess.split("const answerTermAsk = async", 1)[1].split("\n  };\n", 1)[0])
        main_rs = (src / "main.rs").read_text(encoding="utf-8")
        self.assertIn("omher_lib::claude_hook_relay(&args)", main_rs)

    def test_rust_spawns_only_in_bridge_and_accounts(self) -> None:
        spawns = {}
        for path in sorted((ROOT / "apps" / "omher" / "src-tauri" / "src").glob("*.rs")):
            text = path.read_text(encoding="utf-8")
            prod = text[: text.index("#[cfg(test)]")] if "#[cfg(test)]" in text else text
            n = prod.count("Command::new(")
            if n:
                spawns[path.name] = n
        # bridge.rs starts the bridge with Hermes' Python; accounts.rs runs the CLIs' fixed status / sign-in argv;
        # agent_chat.rs starts an allow-listed agent in its structured mode (rule 11); hermes_auth.rs opens the
        # system terminal for `hermes auth add` (rules 23 and 73) and runs rule 73's `auth reset|remove`; dsh_chat.rs runs DeepSeek Harness's headless profile (rule 11);
        # folder_open.rs opens the system terminal in a session's folder with no command (rule 30); peers.rs starts the
        # person's own `ssh` with a fixed argv (rule 31); tasks.rs runs `gh` / `glab` read-only (rule 33);
        # claude_usage.rs runs the person's own Claude Code status line command through the relay (rule 17);
        # program_resume.rs runs a Shell row's resumed program under `omher --resume-exec`, no shell (rule 55);
        # agent_state.rs runs `claude agents --json` read-only for a TERMINALS row's state (rule 58); ports.rs runs `lsof` /
        # `ss` / `netstat` read-only for a TERMINALS row's listening ports (rule 61); forward.rs runs the person's
        # own `ssh -G`, then `ssh -N` with loopback `-L`s for a peer bot's localhost link (rule 63); rterm.rs runs End
        # session's fixed `ssh` for a TERMINALS row on another computer (rule 68); conv_move.rs runs a moved
        # conversation's check and copy `ssh` (rule 70); daemon.rs starts omher's own binary as `omher daemon`
        # only when opt-in `~/.omher/agent-cli.json` is enabled (rule 80); user_device.rs runs opt-in reverse
        # `device.exec` commands under Rust-minted grants with safe-env allowlist (rule 92); worktrees.rs runs fixed
        # git worktree commands with occupancy locks and no shell (rule 116).
        self.assertEqual(spawns, {"accounts.rs": 2, "agent_chat.rs": 1, "agent_state.rs": 1, "bridge.rs": 1, "claude_usage.rs": 1, "cli.rs": 1, "conv_move.rs": 1, "daemon.rs": 1, "dsh_chat.rs": 1, "folder_open.rs": 1, "forward.rs": 2, "hermes_auth.rs": 2, "keep.rs": 1, "peers.rs": 1, "ports.rs": 1, "program_resume.rs": 1, "rterm.rs": 1, "setup.rs": 1, "tailscale.rs": 1, "tasks.rs": 1, "user_device.rs": 1, "worktrees.rs": 1})



class CustomAgentsOnlyAfterTheCard(unittest.TestCase):
    """Rule 11's custom-agent sentence: the one file in omher's folder, the checks on every read, a start with no shell
    and nothing but the stored arguments, and the confirm commands as the file's only writers."""

    def setUp(self) -> None:
        text = (SHELL / "custom_agents.rs").read_text(encoding="utf-8")
        # the code only: doc comments name what is refused (`cmd.exe`) and are not code
        self.prod = "\n".join(l for l in text.split("#[cfg(test)]\nmod tests", 1)[0].splitlines() if not l.lstrip().startswith("//"))
        self.lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        self.chat = (SHELL / "agent_chat.rs").read_text(encoding="utf-8").split("#[cfg(test)]\nmod tests", 1)[0]

    def fn(self, name: str) -> str:
        return self.prod.split(f"fn {name}", 1)[1].split("\n}\n", 1)[0]

    def test_the_file_is_one_json_file_in_omhers_own_folder(self) -> None:
        self.assertIn('home.join(".omher").join("custom-agents.json")', self.fn("store_path"))
        # no other path is read or written: one file, its temporary sibling, the folder
        self.assertEqual(re.findall(r'"([^"]*\.json[^"]*)"', self.prod), ["custom-agents.json", "custom-agents.json.tmp"])
        for banned in (".claude", ".codex", ".gemini", ".cursor", "config.toml", "settings.json", "auth", "token", "env::set_var"):
            self.assertNotIn(banned, self.prod)

    def test_every_entry_is_checked_on_every_read(self) -> None:
        load = self.fn("load<")
        self.assertIn("check(&c, os, &is_program)", load)
        self.assertIn("out.broken.push(", load)
        self.assertIn("broken: vec![Broken { id: String::new(), why: Why::File }], unreadable: true", load)
        # the start reads the file again, checks it again, and only then resolves
        self.assertIn("load_here().agents.into_iter().find(|c| c.id == id)", self.fn("lookup"))
        self.assertIn("check(c, os, &is_program)", self.fn("launch<"))

    def test_the_validation_patterns(self) -> None:
        # ^[a-z0-9][a-z0-9-]{0,31}$ and never a built-in's (or Kilo Code's)
        self.assertIn("(1..=32).contains(&b.len()) && (b[0].is_ascii_lowercase() || b[0].is_ascii_digit()) && b.iter().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || *c == b'-')", self.fn("id_ok"))
        self.assertIn('id == "kilo" || crate::sessions::AGENTS.iter().any(|a| a.id == id) || crate::acp_agents::entry(id).is_some()', self.fn("reserved"))
        # a bare ^[A-Za-z0-9._-]{1,64}$ program name
        self.assertIn("(1..=64).contains(&p.len()) && p.bytes().all(|c| c.is_ascii_alphanumeric() || matches!(c, b'.' | b'_' | b'-'))", self.fn("bare_ok"))
        # each argument ^[A-Za-z0-9._=/:-]{1,64}$, at most eight
        self.assertIn("(1..=64).contains(&a.len()) && a.bytes().all(|c| c.is_ascii_alphanumeric() || matches!(c, b'.' | b'_' | b'=' | b'/' | b':' | b'-'))", self.fn("arg_ok"))
        self.assertIn("pub const MAX_ARGS: usize = 8;", self.prod)
        self.assertIn("if c.args.len() > MAX_ARGS || !c.args.iter().all(|a| arg_ok(a)) {", self.fn("check<"))
        # an absolute path must be an executable file now; OpenCode and Kilo Code are refused by name
        check = self.fn("check<")
        self.assertIn("if !is_program(Path::new(&c.program)) {", check)
        self.assertIn('"opencode" => return Err(Why::Opencode),', check)
        self.assertIn('"kilo" | "kilocode" => return Err(Why::Kilo),', check)
        meta = re.search(r"pub const SHELL_META: &\[char\] = &\[(.*?)\];", self.prod).group(1)
        for c in ("`", "$", ";", "|", "&", "<", ">", "(", ")", '"', "\\'", "*", "?", "~", "%", "\\n"):
            self.assertIn(f"'{c}'", meta)

    def test_the_start_runs_the_program_and_the_stored_arguments_with_no_shell(self) -> None:
        launch = self.fn("launch<")
        self.assertIn("let mut argv = vec![path.into_os_string()];", launch)
        self.assertIn("argv.extend(c.args.iter().map(OsString::from));", launch)
        self.assertNotIn("argv_for", launch)  # no cmd.exe /c for a shim
        self.assertIn('return Err(format!("{} cannot start without a shell", c.label));', launch)
        names = self.fn("names")
        self.assertIn('vec![format!("{program}.exe")]', names)
        self.assertNotIn("cmd", names.replace("Os::Unix", ""))
        # the bot drafts' refusal list names shells only to refuse them (pinned word for word in BotDraftsOnlyOpenTheCard)
        code = re.sub(r"pub const INTERPRETERS: &\[&str\] = &\[.*?\];", "", self.prod, flags=re.S)
        for banned in ("Command::new", "/bin/sh", "cmd.exe", "powershell", '"-c"', '"/c"', "spawn_command"):
            self.assertNotIn(banned, code)
        # the chat entry: the generic ACP adapter, argv from launch_here, the generic agents' env, no rule variable
        start = self.chat.split("fn start_custom<F>", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn("Box::new(Acp::new(crate::custom_agents::adapter_row(c), &cwd.to_string_lossy(), thread))", start)
        self.assertIn("let (argv, path_env) = crate::custom_agents::launch_here(c, dirs)?;", start)
        self.assertIn("self.spawn(argv, cwd, Some(path_env), account_env, adapter, sink)", start)
        for banned in ("agent_rules", "env.push", "resume_args", ".arg("):
            self.assertNotIn(banned, start)
        self.assertIn("Some(r) if is_acp_session_id(r) => Some(r),", start)
        self.assertIn("rules: None", self.fn("adapter_row"))
        # reached only for an id that is not on the fixed list
        entry = self.chat.split("pub fn start_agent", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn("if agent(agent_id).is_none() {\n            if let Some(c) = crate::custom_agents::lookup(agent_id) {", entry)

    def test_only_the_confirm_commands_write_the_file(self) -> None:
        # one writer, one write, through no link
        self.assertEqual(self.prod.count("std::fs::write("), 1)
        self.assertEqual(self.prod.count("std::fs::rename("), 1)
        for banned in ("File::create", "OpenOptions", "remove_file", "fs::copy"):
            self.assertNotIn(banned, self.prod)
        save = self.fn("save(")
        self.assertIn("std::fs::write(&tmp", save)
        self.assertIn("if path.is_symlink() {", save)
        self.assertEqual(re.findall(r"\bsave\(home, ", self.prod), ["save(home, ", "save(home, "])
        self.assertIn("save(home, raw)", self.fn("confirm_add<"))
        self.assertIn("save(home, kept)", self.fn("confirm_remove("))
        self.assertNotIn("save(", self.fn("draft<"))
        self.assertNotIn("save(", self.fn("preview_here("))
        # in the app: confirm_add only in custom_agent_confirm, confirm_remove only in custom_agent_remove
        self.assertEqual(self.lib.count("custom_agents::confirm_add("), 1)
        self.assertEqual(self.lib.count("custom_agents::confirm_remove("), 1)
        confirm = self.lib.split("async fn custom_agent_confirm(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("custom_agents::confirm_add(&home, &entry, Os::current(), sessions::is_program_file)", confirm)
        remove = self.lib.split("async fn custom_agent_remove(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("custom_agents::confirm_remove(&home, &id)", remove)
        preview = self.lib.split("async fn custom_agent_preview(", 1)[1].split("\n}\n", 1)[0]
        self.assertNotIn("confirm", preview)
        # in the UI: customConfirm is called from the one confirm card's Add only, in exactly two places: the Add agent
        # form (AgentsPage.tsx) and a bot draft's chip (AgentChip.tsx), both through AgentConfirmCard
        page = (UI_SRC / "settings" / "agents" / "AgentsPage.tsx").read_text(encoding="utf-8")
        chip = (UI_SRC / "chat" / "parts" / "AgentChip.tsx").read_text(encoding="utf-8")
        callers = {p.relative_to(UI_SRC).as_posix(): p.read_text(encoding="utf-8").count("customConfirm(") for p in UI_SRC.rglob("*.ts*") if not p.name.endswith((".test.ts", ".test.tsx"))}
        self.assertEqual({k: v for k, v in callers.items() if v and k != "sessions/host.ts"}, {"settings/agents/AgentsPage.tsx": 1, "chat/parts/AgentChip.tsx": 1})
        for src in (page, chip):
            add = src.split("const add = async () => {", 1)[1].split("\n  };\n", 1)[0]
            self.assertIn("await getHost().customConfirm(card.entry);", add)
            self.assertIn("onAdd={() => void add()} />", src)
        self.assertIn('onClick={onAdd} data-testid="agent-confirm-add"', page)
        self.assertEqual(chip.count("<AgentConfirmCard "), 1)
        host = (UI_SRC / "sessions" / "host.ts").read_text(encoding="utf-8")
        self.assertIn('await invoke("custom_agent_confirm", { entry });', host)



class BotDraftsOnlyOpenTheCard(unittest.TestCase):
    """Rule 11's bot sentence: a bot's `omher-agent` draft is read only from its own replies in its main chat or a
    folder chat, becomes a chip that opens the same card, and is checked again by the shell, stricter than the form."""

    def setUp(self) -> None:
        self.draft = (UI_SRC / "chat" / "parts" / "agentDraft.ts").read_text(encoding="utf-8")
        self.chip = (UI_SRC / "chat" / "parts" / "AgentChip.tsx").read_text(encoding="utf-8")
        self.bubble = (UI_SRC / "chat" / "parts" / "Bubble.tsx").read_text(encoding="utf-8")
        text = (SHELL / "custom_agents.rs").read_text(encoding="utf-8")
        self.prod = text.split("#[cfg(test)]\nmod tests", 1)[0]
        self.lib = (SHELL / "lib.rs").read_text(encoding="utf-8")

    def test_drafts_come_only_from_bot_replies_in_main_and_folder_chats(self) -> None:
        self.assertIn('export const draftsAllowed = (chatKey: string): boolean => chatKey.startsWith("fold:") || !chatKey.includes(":");', self.draft)
        self.assertIn("draftsAllowed(chatKey) &&", self.chip)
        # the only reader is the bot bubble of a finished reply; no tool, activity, elsewhere or session view reads them
        self.assertIn("{bot && !streaming && !passive && <AgentChips chatKey={bot} text={text} />}", self.bubble)
        users = sorted(p.relative_to(UI_SRC).as_posix() for p in UI_SRC.rglob("*.tsx") if "<AgentChips" in p.read_text(encoding="utf-8"))
        self.assertEqual(users, ["chat/parts/Bubble.tsx"])
        self.assertLess(self.bubble.index('if (item.kind === "user")'), self.bubble.index("<AgentChips"))
        for f in ("parseDrafts(", "AgentChips"):
            readers = sorted(p.relative_to(UI_SRC).as_posix() for p in UI_SRC.rglob("*.ts*") if f in p.read_text(encoding="utf-8") and not p.name.endswith((".test.ts", ".test.tsx")))
            # the phone page's stand-in draws nothing and reads nothing (rule 113)
            self.assertTrue(set(readers) <= {"chat/parts/agentDraft.ts", "chat/parts/AgentChip.tsx", "chat/parts/Bubble.tsx", "phone/without/AgentChip.tsx"}, readers)

    def test_the_chip_only_previews_and_the_shell_checks_it_again_stricter(self) -> None:
        preview = self.chip.split("const preview = async () => {", 1)[1].split("\n  };\n", 1)[0]
        self.assertIn("await getHost().customBotPreview(d.name, d.program, d.args, d.install);", preview)
        self.assertNotIn("customConfirm", preview)
        cmd = self.lib.split("async fn custom_agent_bot_preview(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("custom_agents::bot_preview_here(&label, &program, &args, &install)", cmd)
        self.assertNotIn("confirm", cmd)
        bot = self.prod.split("pub fn bot_draft<", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("if INTERPRETERS.contains(&base.as_str()) {", bot)
        self.assertIn("return Err(Why::Builtin);", bot)
        self.assertIn("draft_of(home, label, program, args.to_vec(), install, os, is_program)", bot)
        self.assertNotIn("save(", self.prod.split("pub fn bot_preview_here(", 1)[1].split("\n}\n", 1)[0])
        names = re.search(r"pub const INTERPRETERS: &\[&str\] = &\[(.*?)\];", self.prod, re.S).group(1)
        want = "sh bash zsh fish dash ksh csh tcsh cmd powershell pwsh python python3 node deno bun ruby perl php osascript env sudo doas open xargs".split()
        self.assertEqual(re.findall(r'"([a-z0-9]+)"', names), want)
        ui = re.search(r"export const INTERPRETERS: readonly string\[\] = \[(.*?)\];", (UI_SRC / "sessions" / "custom.ts").read_text(encoding="utf-8"), re.S).group(1)
        self.assertEqual(re.findall(r'"([a-z0-9]+)"', ui), want)

class SessionsStartOnlyAllowListedAgents(unittest.TestCase):
    """Rule 11: the Rust shell's allow-list, the commands that start a program, and the UI's list."""

    def setUp(self) -> None:
        self.sessions = (SHELL / "sessions.rs").read_text(encoding="utf-8")
        self.lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        self.prod = self.sessions.split("#[cfg(test)]\nmod tests", 1)[0]
        self.chat = (SHELL / "agent_chat.rs").read_text(encoding="utf-8").split("#[cfg(test)]\nmod tests", 1)[0]

    def test_rust_allow_list_is_the_built_ins_and_the_acp_list_and_each_id_is_its_program(self) -> None:
        block = re.search(r"pub const AGENTS: \[Agent; (\d+)\] = \[(.*?)\];", self.prod, re.S)
        self.assertIsNotNone(block)
        rows = re.findall(r'Agent \{ id: "([^"]+)", program: "([^"]+)", label: "[^"]+", mode: Mode::(\w+) \}', block.group(2))
        self.assertEqual(int(block.group(1)), len(BUILTIN_AGENTS))
        self.assertEqual([r[0] for r in rows], list(BUILTIN_AGENTS))
        self.assertEqual([r[1] for r in rows], list(BUILTIN_AGENTS))
        self.assertEqual(tuple(r[2] for r in rows), BUILTIN_MODES)
        # the generic ACP agents: one `generic(id, …)` row each, id = program (the constructor sets both), always a chat
        acp = (SHELL / "acp_agents.rs").read_text(encoding="utf-8").split("#[cfg(test)]\nmod tests", 1)[0]
        lst = re.search(r"pub const ACP_LIST: \[AcpEntry; (\d+)\] = \[(.*?)\];", acp, re.S)
        self.assertIsNotNone(lst)
        generic = re.findall(r'generic\("([^"]+)", "[^"]+", &\["([^"]+)"\], ', lst.group(2))
        self.assertEqual(int(lst.group(1)), len(ACP_LIST_ARGS))
        self.assertEqual(tuple(generic), ACP_LIST_ARGS)
        self.assertIn("agent: Agent { id, program: id, label, mode: Mode::Chat },", acp)
        self.assertIn("acp: AcpAgent { id, label, login, skill_tool: None, rules: None },", acp)
        # the allow-list look-up is exactly those two lists; Kilo Code is on neither
        self.assertIn("AGENTS.iter().find(|a| a.id == id).or_else(|| acp_agents::entry(id).map(|e| &e.agent))", self.prod)
        for src in (self.prod, acp, (SHELL / "acp_chat.rs").read_text(encoding="utf-8").split("#[cfg(test)]\nmod tests", 1)[0]):
            self.assertNotIn('"kilo"', src)
            self.assertNotIn("KILO_CONFIG_CONTENT", src)
        # the Hermes-only row (no `omh`) opens the same Hermes chat: `hermes` is never a session program
        self.assertNotIn('"hermes"', block.group(2))
        self.assertNotIn('program: "hermes"', self.prod)

    def test_ui_list_matches_the_rust_allow_list(self) -> None:
        ui = UI_AGENTS.read_text(encoding="utf-8")
        rows = re.findall(r'\{ id: "([^"]+)", program: "\1", label: "[^"]+", mode: "(\w+)"(?:, main: true)? \}', ui)
        self.assertEqual(tuple(r[0] for r in rows), BUILTIN_AGENTS)
        self.assertEqual(tuple(r[1].capitalize() for r in rows), BUILTIN_MODES)
        # the main tier is named once, on the first three; the generic ACP agents have no row in the UI (the shell
        # sends them), and nothing in it names Kilo Code but the line a saved session of it shows
        self.assertEqual(re.findall(r'\{ id: "([^"]+)"[^}]*main: true \}', ui), ["claude", "codex", "omo"])
        for gid, _ in ACP_LIST_ARGS:
            self.assertNotIn(f'"{gid}"', ui)
        self.assertEqual(re.findall(r"\bkilo\b", ui), ["kilo"])

    def test_chat_arguments_are_fixed_in_the_allow_list(self) -> None:
        """The structured-mode argv per agent is part of the allow-list (rule 11) and nothing else adds one."""
        claude = re.search(r"pub const CLAUDE_CHAT_ARGS: \[&str; (\d+)\] = \[(.*?)\];", self.prod, re.S)
        self.assertIsNotNone(claude)
        self.assertEqual(re.findall(r'"([^"]*)"', claude.group(2)), list(CLAUDE_CHAT_ARGS))
        chat = self.prod.split("pub fn chat_args", 1)[1].split("\n}\n", 1)[0]
        arms = re.findall(r'^\s+(.+?) => (&.+?\[\.\.\]),?$', chat, re.M)
        self.assertEqual(arms, [('"claude"', "&CLAUDE_CHAT_ARGS[..]"), ('"codex"', '&["app-server"][..]'),
                                ('"pi" | "omp" | "omo"', '&["--mode", "rpc"][..]'), ('"opencode"', '&["acp"][..]')])
        # a generic ACP agent's argument is its list row's, one of the two (pinned row by row above)
        self.assertIn("if let Some(e) = acp_agents::entry(id) {\n        return Some(e.args);\n    }", chat)
        resume = self.prod.split("pub fn resume_args", 1)[1].split("\n}\n", 1)[0]
        # exactly two flags, each for named agents only; every other agent is refused
        self.assertEqual(re.findall(r'^\s+(.+?) => ("--[a-z-]+"|return Err)', resume, re.M),
                         [('"claude"', '"--resume"'), ('"omo"', '"--session"'), ('"dsh"', '"--session-id"'), ("_", "return Err")])
        self.assertIn('let ok = if id == "dsh" { session.strip_prefix("session-").is_some_and(is_uuid) } else { is_uuid(session) };', resume)
        self.assertIn("if !ok {", resume)
        self.assertEqual(re.findall(r'"(--[a-z-]+)"', resume), ["--resume", "--session", "--session-id"])
        # the chat spawner takes its argv only from launch_for + chat_args (+ resume_args) and is crate-internal
        start = self.chat.split("pub fn start_agent", 1)[1].split("\n    }\n", 1)[0]
        for needle in ("launch_for(agent_id)?", "chat_args(agent_id)", "resume_args(agent_id, r)?", "\n        if a.mode != Mode::Chat {\n            return Err("):
            self.assertIn(needle, start)
        self.assertIn("pub(crate) fn spawn<F>", self.chat)

    def test_claude_reads_only_its_own_attachment_folder_without_a_card(self) -> None:
        """Rule 11: Claude Code's one extra argument is `--add-dir` + the session's own attachment folder as ONE argv
        element: made by `session_files::session_dir` from the session id (never a path from the page), before the
        start, never a parent and never the home folder; no other agent gets it."""
        start = self.chat.split("pub fn start_agent", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn('if let Some(dir) = files.filter(|_| agent_id == "claude") {', start)
        self.assertIn("argv.extend(add_dir_args(&argv[0], dir));", start)
        self.assertNotIn('"--add-dir"', start)  # the flag itself lives in add_dir_args only
        add = self.chat.split("fn add_dir_args", 1)[1].split("\n}\n", 1)[0]
        self.assertEqual(re.findall(r'"--add-dir"', add), ['"--add-dir"', '"--add-dir"'])
        self.assertIn('vec!["--add-dir".into(), dir]', add)
        self.assertNotIn("parent()", add)
        self.assertNotIn("join(", add)
        self.assertEqual(self.chat.count('"--add-dir"'), 2)
        lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        sig = re.search(r"async fn chat_start\((.*?)\) -> ", lib, re.S)
        body = lib[sig.end():].split("\n}\n", 1)[0]
        self.assertIn('("claude", Some(s)) => user_home().and_then(|h| session_files::session_dir(&h, s)).ok(),', body)
        self.assertIn("files.as_deref()", body)
        self.assertNotIn("parent()", body)
        files = (SHELL / "session_files.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        made = files.split("pub fn session_dir", 1)[1].split("\n}\n", 1)[0]
        for needle in ("if !valid_session(session) {", "d.is_symlink()", "let dir = root.join(session);", "fs::create_dir_all(&dir)"):
            self.assertIn(needle, made)
        # the UI passes the session id, never a path
        host = (UI_SRC / "sessions" / "host.ts").read_text(encoding="utf-8")
        self.assertIn('invoke<number>("chat_start", { agent, cwd, resume: resume ?? null, account: account ?? null, session: session ?? null, onEvent: ch })', host)

    def test_acp_agents_turn_off_files_and_terminal_and_continue_inside_the_protocol(self) -> None:
        """Rule 11: the ACP adapter offers the agent no file access and no terminal, a conversation id travels in
        `session/resume` (checked by a strict pattern), OpenCode's only extra variable is the fixed ask rule, and an
        approval answer is never the agent's always-allow."""
        acp = (SHELL / "acp_chat.rs").read_text(encoding="utf-8").split("#[cfg(test)]\nmod tests", 1)[0]
        self.assertIn('"clientCapabilities": {"fs": {"readTextFile": false, "writeTextFile": false}, "terminal": false}', acp)
        self.assertNotIn("fs/read_text_file", acp)
        self.assertNotIn("terminal/create", acp)
        self.assertIn("b.is_ascii_alphanumeric() || b == b'_' || b == b'-'", acp)
        self.assertIn("(1..=128).contains(&id.len())", acp)
        rows = re.search(r"pub const ACP_AGENTS: \[AcpAgent; (\d+)\] = \[(.*?)\];", acp, re.S)
        self.assertIsNotNone(rows)
        self.assertEqual(re.findall(r'id: "([^"]+)"', rows.group(2)), ["opencode"])
        # OpenCode's one variable carries ask rules built from its own `agent list`: allow -> ask, deny stays deny;
        # the generic rows add no variable (their constructor fixes `rules: None`)
        self.assertEqual(re.findall(r'rules: (Some\(RuleProbe \{.*?\}\)|None)', rows.group(2)),
                         ['Some(RuleProbe { args: &["agent", "list"], var: "OPENCODE_CONFIG_CONTENT", build: opencode_ask, kept: opencode_kept })'])
        # each row's sign-in line is the agent's own command, run by the person; omher never sends `authenticate`
        self.assertEqual(re.findall(r'login: "([^"]+)"', rows.group(2)), ["opencode auth login"])
        lst = (SHELL / "acp_agents.rs").read_text(encoding="utf-8").split("#[cfg(test)]\nmod tests", 1)[0]
        self.assertEqual(re.findall(r'generic\("[^"]+", "[^"]+", &\["[^"]+"\], "([^"]+)", ', lst),
                         ["gemini", "qwen", "kimi login", "copilot login", "cline auth", "agy acp --login"])
        self.assertNotIn('"authenticate"', acp)
        self.assertNotIn("KILO_ASKED", acp)
        self.assertNotIn("OPENCODE_PERMISSION", acp)
        self.assertIn('if a == "deny" { "deny" } else { "ask" }', acp)
        self.assertIn('const ASKED: [(&str, &str); 2] = [("bash", "bash *"), ("edit", "edit *")];', acp)
        # the refusal the UI translates is the same sentence on both sides
        no_rules = re.search(r'pub const NO_RULES: &str = "([^"]+)";', acp).group(1)
        ts = (ROOT / "apps" / "omher" / "src" / "sessions" / "sessions.ts").read_text(encoding="utf-8")
        self.assertIn(f'export const NO_RULES = "{no_rules}";', ts)
        # the answer omher sends is the allow-once or reject option the request named, never allow_always
        self.assertIn('let (once, deny) = (opt("allow_once"), opt("reject_once").or_else(|| opt("reject_always")));', acp)
        self.assertNotIn('opt("allow_always")', acp)
        # no process is started here, and no file is opened
        for needle in ("Command::new", "std::fs::", "File::open"):
            self.assertNotIn(needle, acp)
        # the shell adds the row's env and nothing else, and takes an ACP id only through the protocol
        start = self.chat.split("pub fn start_agent", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn("env.push(agent_rules(probe, label, &program, cwd, &path_env, account_env)?);", start)
        # the listing runs the same resolved program with the probe's fixed arguments only, and kills it on timeout
        rules = self.chat.split("fn agent_rules(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("argv.extend(probe.args.iter().map(OsString::from));", rules)
        self.assertIn("cmd.stdin(Stdio::null());", rules)
        self.assertIn("rx.recv_timeout(RULES_DEADLINE)", rules)
        self.assertIn("const RULES_DEADLINE: Duration = Duration::from_secs(30);", self.chat)
        self.assertIn('(_, Some(r)) if acp.is_some() && is_acp_session_id(r) => Some(r),', start)

    def test_dsh_is_deepseek_harness_run_headless_with_fixed_arguments(self) -> None:
        """Rule 11's DSH sentences: the CLI is DeepSeek Harness's own, each message is one fixed headless run
        continued by the harness's session id, and the one file written is the fixed credentials overlay."""
        turn = self.prod.split("pub fn dsh_turn_args", 1)[1].split("\n}\n", 1)[0]
        self.assertEqual(re.findall(r'"([^"]*)"\.into\(\)', turn), ["--profile", "headless", "--patch", "--json", "-"])
        self.assertIn('a.extend(resume_args("dsh", s)?);', turn)
        self.assertIn('home.join(".omher").join("dsh").join("headless.patch.yml")', self.prod)
        patch = re.search(r'pub const DSH_HEADLESS_PATCH: &str = "(.*?)";', self.prod, re.S).group(1)
        self.assertEqual(re.findall(r"- id: ([a-z-]+)", patch), ["credentials", "authorization", "deepseek-account"])
        for bad in ("!!js", "name:", "insert", "sandbox", "config"):
            self.assertNotIn(bad, patch)
        # found only where DeepSeek Harness installs it; the plain PATH lookup is not used for dsh
        find = self.prod.split("fn find_agent", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('if a.id == "dsh" {', find)
        self.assertIn("return dsh_harness(", find)
        harness = self.prod.split("pub fn is_dsh_harness", 1)[1].split("\n}\n", 1)[0]
        for marker in ('"DeepSeek Harness.app"', '"@deepseek-ai"', '"dsh"'):
            self.assertIn(marker, harness)
        self.assertIn('if agent_id == "dsh" {\n            return Err(', self.prod.split("pub fn start_agent", 1)[1])
        dsh = (SHELL / "dsh_chat.rs").read_text(encoding="utf-8").split("#[cfg(test)]\nmod tests", 1)[0]
        self.assertEqual(dsh.count("Command::new("), 1)
        send = dsh.split("fn launch(&self", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn("let mut argv = inner.launch.clone();", send)
        self.assertIn("argv.extend(dsh_turn_args(&inner.patch,", send)
        self.assertIn('let (launch, path_env) = launch_for("dsh")?;', dsh)
        # inside a Linux AppImage the run gets the host environment, as every other spawn does (#2778)
        self.assertIn("command_with(argv, cwd, path_env, crate::appimage::host_env)", dsh.split("fn command_for(", 1)[1].split("\n}\n", 1)[0])
        build = dsh.split("fn command_with(", 1)[1].split("\n}\n", 1)[0]
        self.assertTrue(build.rstrip().endswith("host(&mut cmd);\n    Ok(cmd)"))
        self.assertEqual(re.findall(r'cmd\.env\("([A-Z_]+)"', build), ["PATH", "DSH_PERMISSION_MODE", "LANG"])
        self.assertIn('cmd.env("DSH_PERMISSION_MODE", "workspace-write");', build)
        self.assertNotIn(".arg(", build)
        # its only file write is the overlay, never through a link, and nothing under ~/.dsh
        self.assertEqual(dsh.count("std::fs::write("), 1)
        self.assertIn("std::fs::write(path, DSH_HEADLESS_PATCH)", dsh)
        self.assertIn("path.is_symlink()", dsh)
        self.assertNotIn(".dsh\"", dsh)
        for word in ("plugin", "from-default-profile", "approval-policy", "permission-mode", "api_key", "apiKey"):
            self.assertNotIn(word, dsh)
        # the shared chat entry hands dsh to it and nothing else
        start = self.chat.split("pub fn start_agent", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn('if agent_id == "dsh" {\n            // DeepSeek Harness', start)
        self.assertIn("DshChat::start(cwd, resume, sink)?", start)

    def test_chat_commands_take_an_agent_id_folder_and_resume_only(self) -> None:
        sig = re.search(r"async fn chat_start\((.*?)\) -> ", self.lib, re.S)
        self.assertIsNotNone(sig)
        params = {p.split(":")[0].strip() for p in sig.group(1).split(",") if ":" in p}
        # `account` names the account a session restarted after an app restart ran with (session_env_for checks it)
        # `session` is the SESSIONS id (`s` and digits) whose attachment folder a Claude Code chat may read (rule 11)
        self.assertEqual(params, {"shell", "agent", "cwd", "resume", "account", "session", "on_event"})
        body = self.lib[sig.end():].split("\n}\n", 1)[0]
        self.assertIn("chats.start_agent(&agent", body)
        self.assertNotIn(".spawn(", body)
        # what the person does in a chat is one of these inputs, never a command line; Steer hands a held message's
        # text to the running turn through the agent's own mid-turn input (rule 11)
        inputs = re.search(r"pub enum Input \{(.*?)\n\}", self.chat, re.S).group(1)
        self.assertEqual(re.findall(r"^\s+(\w+)", inputs, re.M), ["Send", "Interrupt", "Approve", "Clarify", "Model", "Mode", "Effort", "Rewind", "Steer"])
        self.assertIn("Steer { id: String, text: String },", inputs)
        # Send carries text, the paths of saved pictures (rule 26) and the bubble's id only: never bytes or a type
        self.assertIn("Send { text: String, #[serde(default)] images: Vec<Picture>, #[serde(default)] id: String },", inputs)
        self.assertIn('#[serde(from = "String")]\npub struct Picture', self.chat)

    def test_only_the_bridge_the_session_pty_and_the_chat_spawner_start_processes(self) -> None:
        """`Command::new` only in bridge.rs (Hermes' Python), setup.rs (the one fixed installer,
        rule 12), once in agent_chat.rs (the chat spawner), in accounts.rs (rule 18's fixed status /
        sign-in argv), in hermes_auth.rs (rule 23's terminal), in folder_open.rs (rule 30's terminal in a session's
        folder), in peers.rs (rule 31's `ssh`), in tasks.rs (rule 33's read-only `gh` / `glab`) and in claude_usage.rs
        (rule 17's status line relay running the person's own status line command) and in program_resume.rs (rule
        55's `omher --resume-exec`, a Shell row's resumed program with each element one argument) and in agent_state.rs
        (rule 58's read-only `claude agents --json`), in ports.rs (rule 61's read-only `lsof` / `ss` / `netstat`) and
        in forward.rs (rule 63's `ssh -G` and one-port `ssh -N -L`), in rterm.rs (rule 68's End session), in keep.rs
        (rule 69's keeper, omher's own binary), in conv_move.rs (rule 70), in cli.rs (rule 80's `omher open`), and in
        daemon.rs (rule 80's opt-in `omher daemon`); `spawn_command` only in sessions.rs and opt-in daemon.rs."""
        for path in sorted(SHELL.glob("*.rs")):
            text = path.read_text(encoding="utf-8")
            prod = text.split("#[cfg(test)]", 1)[0]
            if path.name not in ("bridge.rs", "setup.rs", "agent_chat.rs", "dsh_chat.rs", "accounts.rs", "hermes_auth.rs", "folder_open.rs", "peers.rs", "tailscale.rs", "tasks.rs", "claude_usage.rs", "program_resume.rs", "agent_state.rs", "ports.rs", "forward.rs", "rterm.rs", "keep.rs", "conv_move.rs", "cli.rs", "daemon.rs", "user_device.rs", "worktrees.rs"):
                self.assertNotIn("Command::new", prod, path.name)
            if path.name not in ("sessions.rs", "daemon.rs"):
                self.assertNotIn("spawn_command", text, path.name)
        daemon_prod = (SHELL / "daemon.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        self.assertEqual(daemon_prod.count("Command::new("), 1)
        self.assertEqual(daemon_prod.count("spawn_command("), 1)
        self.assertEqual(self.prod.count("spawn_command("), 1)
        self.assertEqual(self.chat.count("Command::new("), 1)

    def test_session_start_takes_an_agent_id_and_no_command_or_args(self) -> None:
        sig = re.search(r"async fn session_start\((.*?)\) -> ", self.lib, re.S)
        self.assertIsNotNone(sig)
        params = {p.split(":")[0].strip() for p in sig.group(1).split(",") if ":" in p}
        # `resume` is a conversation id to continue (Claude Code, Codex, DSH), `session_id` a new Claude Code
        # conversation id (2026-11-19, terminal restore); resume_args / sessions::terminal_args check both are UUIDs.
        # `app` is Tauri's handle, injected by the shell, not sent by the page: the `session-fg` event (the CLI in the
        # session's foreground) is emitted through it (2026-11-16, terminal sessions). `link` is an oh-my-hermes row's
        # link id, which only that terminal (and a Shell row's shell, through shell_start) gets as OMHER_TERMINAL_LINK
        # (2026-11-20, sessions::terminal_env checks it). `hooks` is Settings › Terminal "Claude Code hooks", a boolean the
        # shell turns into its own fixed hooks only for Claude Code (rule 66, claude_hooks::with_hooks; 2026-11-29)
        self.assertEqual(params, {"app", "shell", "agent", "cwd", "session_id", "resume", "link", "account", "hooks", "cols", "rows", "on_data", "on_exit"})
        self.assertIn("    hooks: Option<bool>,\n", sig.group(1))
        self.assertIn("app: AppHandle,", sig.group(1))
        body = self.lib[sig.end():].split("\n}\n", 1)[0]
        self.assertIn("start_agent(&agent, std::path::Path::new(&cwd), session_id.as_deref(), resume.as_deref(), link.as_deref()", body)
        self.assertNotIn(".spawn(", body)

    def test_terminal_args_are_only_a_checked_conversation_id_per_agent(self) -> None:
        # rule 11: a new Claude Code, Gemini CLI, Qwen Code, Grok, Copilot CLI or pi terminal gets `--session-id`; a
        # restarted one continues with its own flag (`--resume`, `resume`, `--conversation`, `--session`); each id is a
        # UUID (one check covers both paths, so no id reads as an option), never both, no other agent or shape. The
        # two branches were folded into one id check when the agents beyond Claude Code and Codex were added.
        tf = self.prod.split("pub fn terminal_args", 1)[1].split("\n}\n", 1)[0]
        for needle in ('(Some(s), None) => {', 'if !TERM_GIVES_ID.contains(&id) {', '("--session-id", s)',
                       'terminal_resume_flag(id).ok_or_else(', '(Some(_), Some(_)) => return Err(',
                       'if !is_uuid(conv) {', 'Ok(vec![flag.into(), conv.into()])'):
            self.assertIn(needle, tf)
        self.assertEqual(tf.count("is_uuid("), 1)
        self.assertIn('pub const TERM_GIVES_ID: [&str; 6] = ["claude", "gemini", "qwen", "grok", "copilot", "pi"];', self.prod)
        flags = self.prod.split("fn terminal_resume_flag(", 1)[1].split("\n}\n", 1)[0]
        for needle in ('"claude" | "gemini" | "qwen" | "grok" => "--resume",', '"codex" => "resume",',
                       '"agy" => "--conversation",', '"omo" => "--session",', "_ => return None,"):
            self.assertIn(needle, flags)
        self.assertEqual(flags.count("=>"), 5)

    def test_an_antigravity_terminal_learns_only_the_conversation_its_own_process_holds_open(self) -> None:
        # rule 50: only when the foreground is Antigravity, only Antigravity processes in its tree, preferring the
        # exact presence/<uuid>.lock path and falling back to conversations/<uuid>.db inside the user's home (no link,
        # no -wal/-shm, no other folder), only a UUID; no file is opened; the page sends only the session id; Windows:
        # none. The per-folder cache is never read.
        text = _flat(DOC.read_text(encoding="utf-8"))
        self.assertIn("50. For a TERMINALS Antigravity CLI (`agy`) session (or a TERMINALS Shell row with Antigravity in front), the shell lists, when the page asks (`agy_conversation`, only the session id goes out), the open files of that session's foreground process and the processes under it (at most 64)", text)
        self.assertIn("preferring a path matching `<home>/.gemini/antigravity-cli/presence/<uuid>.lock`", text)
        self.assertIn("falling back to `<home>/.gemini/antigravity-cli/conversations/<uuid>.db`", text)
        self.assertIn("Each process therefore only ever names its own conversation, also when several Antigravity rows run in one folder", text)
        self.assertIn("No file is opened or read, and omher never writes any of Antigravity's files.", text)
        self.assertIn("an Antigravity terminal's the conversation file its own Antigravity holds open (rule 50)", text)
        self.assertIn("is started once more without it, keeps no id, and comes back paused after a restart as before", text)
        self.assertNotIn("last_conversations.json", text)
        fg = (SHELL / "fg.rs").read_text(encoding="utf-8").split("#[cfg(test)]\nmod tests", 1)[0]
        self.assertNotIn("last_conversations", fg)
        self.assertNotIn("agy_cache", fg)
        own = fg.split("pub fn agy_conversation(fg: u32, home: &Path)", 1)[1].split("\n}\n", 1)[0]
        for needle in ('Probe::default().agent(pid) == Some("agy")', "if !is_agy(fg) {", ".filter(|p| is_agy(*p))",
                       ".flat_map(open_paths)", "agy_presence_id(home, p)", "agy_conversation_id(home, p)",
                       "tree.len() < TREE_MAX", ".min()"):
            self.assertIn(needle, own)
        self.assertLess(own.index("agy_presence_id(home, p)"), own.index("agy_conversation_id(home, p)"))
        self.assertIn("pub fn agy_conversation(_fg: u32, _home: &Path) -> Option<String> {\n    None\n}", fg)
        # a running agy its self-update deleted: macOS's exec path only after proc_pidpath fails with ENOENT, through
        # the same allow-list (agent_for_exe); the moved-aside name only as `agy.<digits>.old`
        self.assertIn("let Some(n) = program_path(pid, &mut exe) else {", fg)
        fallback = fg.split("fn program_path(pid: u32, buf: &mut [u8; 4096]) -> Option<usize> {", 2)[1].split("\n}\n", 1)[0]
        self.assertIn("if std::io::Error::last_os_error().raw_os_error() != Some(libc::ENOENT) {\n        return None;", fallback)
        self.assertTrue(fallback.rstrip().endswith("exec_path(pid, buf)"))
        self.assertIn('let digits = name.strip_prefix("agy.")?.strip_suffix(".old")?;', fg)
        self.assertIn("(!digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit())).then_some(\"agy\")", fg)
        self.assertIn("Antigravity's self-update does with its running `agy`, macOS names none", text)
        presence = fg.split("pub fn agy_presence_id(home: &Path, path: &Path)", 1)[1].split("\n}\n", 1)[0]
        for needle in ('home.join(".gemini").join("antigravity-cli").join("presence")', "crate::past_chats::inside(&root, path)?",
                       "let &[name] = parts.as_slice() else { return None };", 'name.strip_suffix(".lock")?',
                       "crate::sessions::is_uuid(id).then(|| id.to_ascii_lowercase())"):
            self.assertIn(needle, presence)
        accept = fg.split("pub fn agy_conversation_id(home: &Path, path: &Path)", 1)[1].split("\n}\n", 1)[0]
        for needle in ('home.join(".gemini").join("antigravity-cli").join("conversations")', "crate::past_chats::inside(&root, path)?",
                       "let &[name] = parts.as_slice() else { return None };", 'name.strip_suffix(".db")?',
                       "crate::sessions::is_uuid(id).then(|| id.to_ascii_lowercase())"):
            self.assertIn(needle, accept)
        for body in (own, presence, accept):
            for banned in ("Command::new", "fs::write", "OpenOptions", "File::open", "read_to_", "remove_file", "read_dir", "open_record"):
                self.assertNotIn(banned, body, banned)
        self.assertNotIn("agy_before", self.prod)
        self.assertNotIn("agy_cache", self.prod)
        sig = re.search(r"async fn agy_conversation\((.*?)\) -> ", self.lib, re.S)
        self.assertIsNotNone(sig)
        self.assertEqual(sig.group(1).strip(), "shell: State<'_, Shell>, id: u32")
        self.assertIn("Ok(sessions.agy_conversation(id, &user_home()?).filter(|c| sessions::is_uuid(c)))", self.lib)
        # the page asks for its own Antigravity, Codex and Claude Code rows continuously, with no per-folder hold-off
        ui = (UI_SRC / "sessions" / "sessions.ts").read_text(encoding="utf-8")
        conv = (UI_SRC / "sessions" / "termConv.ts").read_text(encoding="utf-8")
        self.assertIn('export const LEARNS: readonly Learner[] = ["codex", "agy"];', conv)
        self.assertIn('export const TRACKS_ID: readonly Tracked[] = ["claude", "codex", "agy"];', conv)
        self.assertIn('export const GIVES_ID: readonly AgentId[] = ["claude", "gemini", "qwen", "grok", "copilot", "pi"];', conv)
        for gone in ("ONE_PER_FOLDER", "otherInFolder"):
            self.assertNotIn(gone, conv)
            self.assertNotIn(gone, ui)
        self.assertIn("const got = await askOf(agent)!.call(host, pty).catch(() => null);", ui)

    def test_only_an_omh_terminal_and_a_shell_row_get_their_checked_link_as_one_variable(self) -> None:
        # rule 11: an oh-my-hermes terminal and a TERMINALS Shell row are told their row's link id (OMHER_TERMINAL_LINK)
        # and nothing else; the shell checks the shape and refuses it for any other agent; start_agent adds it beside
        # the account's variable, start_shell as the shell's only one
        env = self.prod.split("pub fn terminal_env", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('if id != "omh" && id != "shell" {', env)
        self.assertIn("crate::term_link::is_link_id(link)", env)
        self.assertIn('Ok(vec![("OMHER_TERMINAL_LINK".into(), link.into())])', env)
        self.assertEqual(env.count("Ok(vec!["), 1)
        start = self.prod.split("pub fn start_agent", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn("env.extend(terminal_env(agent_id, link)?);", start)
        shell = self.prod.split("pub fn start_shell", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn('let env = terminal_env("shell", link)?;', shell)
        self.assertIn("self.spawn(argv, &at, None, &env, cols, rows, sink)", shell)
        self.assertEqual(self.prod.count("OMHER_TERMINAL_LINK\""), 1)
        # the page passes the row's link only for omh and a TERMINALS Shell row (the bottom panel's shells get none)
        ui = (UI_SRC / "sessions" / "sessions.ts").read_text(encoding="utf-8")
        self.assertIn('const link = !ofChat && (r.agent === "omh" || shell) && isLinkId(r.linkId) ? r.linkId : undefined;', ui)

    def test_a_session_gets_only_the_chosen_account_home(self) -> None:
        """Rule 11's account sentence: session_start and chat_start pass `accounts::session_env_for` (the saved
        account of a restarted session when its folder exists, else `session_env`) and nothing else;
        that reads only omher's `active.json` and yields at most the CLI's home variable; the PTY and the chat's
        pipes add it as env only."""
        for command in ("session_start", "chat_start"):
            sig = re.search(rf"async fn {command}\((.*?)\) -> ", self.lib, re.S)
            body = self.lib[sig.end():].split("\n}\n", 1)[0]
            self.assertEqual(body.count("accounts::session_env_for(&h, &agent, account.as_deref())"), 1, command)
            # session_start also passes the new Claude Code conversation id (rule 11, terminal restore)
            call = "session_id.as_deref(), resume.as_deref(), link.as_deref()" if command == "session_start" else "resume.as_deref()"
            self.assertIn(f"start_agent(&agent, std::path::Path::new(&cwd), {call}, &account_env,", body)
        accounts = (SHELL / "accounts.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        cli = accounts.split("pub fn session_cli", 1)[1].split("\n}\n", 1)[0]
        self.assertEqual(re.findall(r'"(\w+)" => Some\("(\w+)"\)', cli), [("claude", "claude"), ("codex", "codex"), ("grok", "grok")])
        self.assertIn("_ => None", cli)
        active = accounts.split("pub fn active_account", 1)[1].split("\n}\n", 1)[0]
        self.assertEqual(re.findall(r'join\("([^"]+)"\)', active), [".omher", "accounts", "active.json"])
        self.assertEqual(active.count("read_to_string("), 1)
        env = accounts.split("pub fn session_env(", 1)[1].split("\n}\n", 1)[0]
        # the restarted session's account: `default`, or a valid id whose folder exists, else the one above
        again = accounts.split("pub fn session_env_for(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("account_dir(home, cli, id).map(|d| d.is_dir() && !d.is_symlink())", again)
        self.assertIn("_ => session_env(home, agent)", again)
        for word in ("read", "token", "auth", "Command"):
            self.assertNotIn(word, again)
        self.assertIn("account_env(home, cli, &active_account(home, cli))", env)
        for word in ("read", "token", "auth", "Command"):
            self.assertNotIn(word, env)
        for src in (self.prod, self.chat):
            build = src.split("fn command_for(", 1)[1].split("\n}\n", 1)[0]
            self.assertIn("for (k, v) in account_env {\n        cmd.env(k, v);\n    }", build)
            self.assertNotIn(".arg(", build)
        # the chat's spawn builds its command there and the allow-listed start hands the account through
        self.assertIn("command_for(&argv, cwd, path_env, account_env)?", self.chat.split("pub(crate) fn spawn<F>", 1)[1])
        start = self.chat.split("pub fn start_agent", 1)[1].split("\n    }\n", 1)[0]
        # the account's variable, plus only the ACP row's ask rules (rule 11: OpenCode's, built from its own listing)
        self.assertIn("let mut env = account_env.to_vec();", start)
        self.assertEqual(start.count("env.push("), 1)
        self.assertIn("env.push(agent_rules(probe, label, &program, cwd, &path_env, account_env)?);", start)
        self.assertIn("self.spawn(argv, cwd, Some(path_env), &env, adapter, sink)", start)

    def test_start_agent_resolves_argv_from_the_allow_list_only(self) -> None:
        start = self.prod.split("pub fn start_agent", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn("launch_for(agent_id)?", start)
        launch = self.prod.split("pub fn launch_for", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("agent(id).ok_or_else", launch)
        # the only arguments ever added are cmd.exe's own for a Windows .cmd shim
        argv = self.prod.split("pub fn argv_for", 1)[1].split("\n}\n", 1)[0]
        self.assertEqual(sorted(set(re.findall(r'"([^"]*)"\.into\(\)', argv))), ["/c", "cmd.exe"])
        # the raw spawn is crate-internal, so no Tauri command can call it with its own argv
        self.assertIn("pub(crate) fn spawn<F>", self.prod)

    def test_sessions_stop_on_close_and_on_app_exit(self) -> None:
        self.assertRegex(self.lib, r"RunEvent::Exit[\s\S]*shell\.sessions\.close_all\(\)")
        self.assertRegex(self.lib, r"RunEvent::Exit[\s\S]*shell\.chats\.close_all\(\)")
        self.assertIn("shell.sessions.close(id)", self.lib)
        self.assertIn("shell.chats.close(id)", self.lib)


class AddKeyOpensOnlyHermesAuthAdd(unittest.TestCase):
    """Rule 23: "Add key" opens the system terminal with `hermes auth add <id> --type api-key`, the connect block with
    `hermes auth add <id>` for openai-codex or nous only (no Claude sign-in); omher never sees the key or the login. Readiness
    is Hermes' read-only `setup.runtime_check`."""

    HERMES_AUTH = SHELL / "hermes_auth.rs"
    UI = UI_SRC / "settings" / "providers"

    def setUp(self) -> None:
        text = self.HERMES_AUTH.read_text(encoding="utf-8")
        self.prod = text.split("#[cfg(test)]", 1)[0]
        self.lib = (SHELL / "lib.rs").read_text(encoding="utf-8")

    def test_the_argv_is_fixed_apart_from_the_checked_id(self) -> None:
        args = self.prod[self.prod.index("pub fn auth_args"):]
        args = args[: args.index("\n}\n")]
        self.assertIn("if !valid_provider(provider)", args)
        self.assertIn("if !valid_bot(b)", args)
        self.assertEqual(re.findall(r'"([^"]*)"\.into\(\)', args), ["not a provider id", "not a bot id", "-p", "auth", "add", "--type", "api-key"])
        self.assertIn('["-p".into(), b.into()]', args)
        self.assertIn('["auth".into(), "add".into(), provider.into(), "--type".into(), "api-key".into()]', args)
        # the id check is the doc's regex, written out byte by byte
        valid = self.prod[self.prod.index("pub fn valid_provider"):]
        valid = valid[: valid.index("\n}\n")]
        for piece in ("b.len() <= 41", "b[0].is_ascii_lowercase() || b[0].is_ascii_digit()", "*c == b'_' || *c == b'-'"):
            self.assertIn(piece, valid)
        # `open` checks the id before anything else, and every launcher argv comes from `launchers`
        open_fn = self.prod[self.prod.index("pub fn open("):]
        open_fn = open_fn[: open_fn.index("\n}\n")]
        self.assertTrue(open_fn.split("{\n", 1)[1].lstrip().startswith("let args = form_args(form, provider, bot)?;"))
        self.assertIn("open_terminal(&args)", open_fn)
        # two process starts: the terminal (rules 23 and 73's Add) and rule 73's terminal-less reset/remove runner
        self.assertEqual(self.prod.count("Command::new("), 2)
        term = self.prod[self.prod.index("fn open_terminal("):]
        term = term[: term.index("\n}\n")]
        self.assertIn("for (program, argv) in launchers_for(desk, &hermes, args, file.as_deref())?", term)
        # the three argv forms come from form_args, nowhere else
        form = self.prod[self.prod.index("pub fn form_args"):]
        form = form[: form.index("\n}\n")]
        self.assertIn("Form::ApiKey => auth_args(provider, bot)", form)
        self.assertIn("Form::SignIn => sign_in_args(provider, bot)", form)
        self.assertIn("Form::GatewaySetup => gateway_setup_args(provider)", form)
        self.assertEqual(self.prod.count("auth_args(provider, bot)"), 1)
        self.assertEqual(self.prod.count("sign_in_args(provider, bot)"), 1)
        self.assertEqual(self.prod.count("gateway_setup_args(provider)"), 1)

    def test_new_bots_connect_runs_only_hermes_gateway_setup_for_a_checked_bot(self) -> None:
        args = self.prod[self.prod.index("pub fn gateway_setup_args"):]
        args = args[: args.index("\n}\n")]
        self.assertIn("if !valid_bot(bot)", args)
        self.assertEqual(re.findall(r'"([^"]*)"\.into\(\)', args), ["not a bot id", "-p", "gateway", "setup"])
        self.assertIn('["-p".into(), bot.into(), "gateway".into(), "setup".into()]', args)
        valid = self.prod[self.prod.index("pub fn valid_bot"):]
        valid = valid[: valid.index("\n}\n")]
        for piece in ("b.len() <= 64", "b[0].is_ascii_lowercase() || b[0].is_ascii_digit()", "*c == b'_' || *c == b'-'"):
            self.assertIn(piece, valid)
        sig = re.search(r"async fn open_hermes_gateway_setup\((.*?)\) -> ", self.lib, re.S)
        self.assertIsNotNone(sig)
        self.assertEqual(sig.group(1).strip(), "shell: State<'_, Shell>, bot: String")
        self.assertIn("hermes_auth::open(hermes_auth::Form::GatewaySetup, &bot, None)", self.lib)
        host = (UI_SRC / "addbot" / "connectHost.ts").read_text(encoding="utf-8")
        self.assertIn('invoke("open_hermes_gateway_setup", { bot })', host)
        self.assertIn("if (!host || !PROFILE_NAME.test(bot)) return false;", host)
        for bad in ('type="password"', "api_key", "apiKey", "token", "clipboard.read", "session_write"):
            self.assertNotIn(bad, host.split("\n", 4)[-1].replace("bot token", ""), bad)

    def test_the_sign_in_argv_is_fixed_to_two_ids(self) -> None:
        self.assertIn('pub const SIGN_IN: [&str; 2] = ["openai-codex", "nous"];', self.prod)
        args = self.prod[self.prod.index("pub fn sign_in_args"):]
        args = args[: args.index("\n}\n")]
        self.assertIn("if !SIGN_IN.contains(&provider)", args)
        self.assertIn("if !valid_bot(b)", args)
        self.assertEqual(re.findall(r'"([^"]*)"\.into\(\)', args), ["not a sign-in provider", "not a bot id", "-p", "auth", "add"])
        self.assertIn('["-p".into(), b.into()]', args)
        self.assertIn('["auth".into(), "add".into(), provider.into()]', args)
        sig = re.search(r"async fn open_hermes_sign_in\((.*?)\) -> ", self.lib, re.S)
        self.assertIsNotNone(sig)
        # the page passes a provider id and optional bot profile id; the shell's own state is for rule 47's refusal on a server
        self.assertEqual(sig.group(1).strip(), "shell: State<'_, Shell>, provider: String, bot: Option<String>")
        self.assertIn("hermes_auth::open(hermes_auth::Form::SignIn, &provider, bot.as_deref())", self.lib)
        # the page's list is the shell's list, and its stand-in in a browser is e2e's only
        ready = (UI_SRC / "chat" / "connect" / "ready.ts").read_text(encoding="utf-8")
        self.assertIn('export const SIGN_IN = ["openai-codex", "nous"] as const;', ready)
        # no Claude sign-in anywhere in the block: not in the list, no label, no string for it
        block = (UI_SRC / "chat" / "connect" / "ConnectBlock.tsx").read_text(encoding="utf-8")
        self.assertNotIn("anthropic", block)
        self.assertNotIn("cn.claude", block)
        for lang in ("en", "ko", "ja", "zh"):
            self.assertNotIn('"cn.claude"', (UI_SRC / "i18n" / f"{lang}.ts").read_text(encoding="utf-8"))
        host = (self.UI / "authHost.ts").read_text(encoding="utf-8")
        self.assertIn('invoke("open_hermes_sign_in", { provider, ...(bot ? { bot } : {}) })', host)
        for path in sorted((UI_SRC / "chat" / "connect").glob("*.ts*")):
            text = path.read_text(encoding="utf-8")
            for bad in ('type="password"', "api_key", "apiKey", "clipboard.read", "session_write", "localStorage", "<input"):
                self.assertNotIn(bad, text, f"{path.name}: {bad}")

    def test_readiness_is_one_read_only_gateway_call(self) -> None:
        _, tree, _ = _bridge_ast()
        owners: dict[str, set[str]] = {}
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for c in ast.walk(fn):
                    if isinstance(c, ast.Constant) and isinstance(c.value, str) and c.value.startswith("setup."):
                        owners.setdefault(c.value, set()).add(fn.name)
        # Hermes' readiness probe only, from one op; never setup.status writes, onboarding or free-tier provisioning
        self.assertEqual(owners, {"setup.runtime_check": {"op_bots_ready"}})
        body = ast.unparse(next(f for f in ast.walk(tree) if isinstance(f, ast.AsyncFunctionDef) and f.name == "op_bots_ready"))
        self.assertEqual(re.findall(r"_call\(conn, '([a-z._]+)'", body), ["setup.runtime_check"])
        # the probe's provider is a checked id; which ids may open a terminal is the shell's SIGN_IN list
        self.assertIn("PROVIDER_ID.fullmatch(provider)", body)
        self.assertIn('PROVIDER_ID = re.compile(\'^[a-z0-9][a-z0-9_-]{0,40}$\')', ast.unparse(tree))
        self.assertNotIn("osascript", self.prod.replace("// ", ""))

    def test_no_pty_no_stdin_and_the_command_takes_only_a_provider(self) -> None:
        self.assertNotIn("spawn_command", self.prod)
        self.assertNotIn("portable_pty", self.prod)
        self.assertIn(".stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null())", self.prod)
        sig = re.search(r"async fn open_hermes_auth\((.*?)\) -> ", self.lib, re.S)
        self.assertIsNotNone(sig)
        # the page passes a provider id and optional bot profile id; the shell's own state is for rule 47's refusal on a server
        self.assertEqual(sig.group(1).strip(), "shell: State<'_, Shell>, provider: String, bot: Option<String>")
        self.assertIn("hermes_auth::open(hermes_auth::Form::ApiKey, &provider, bot.as_deref())", self.lib)

    def test_the_page_never_takes_a_key(self) -> None:
        for path in sorted(self.UI.glob("*.ts*")):
            text = path.read_text(encoding="utf-8")
            for bad in ('type="password"', "api_key", "apiKey", "clipboard.read", "session_write", "localStorage"):
                self.assertNotIn(bad, text, f"{path.name}: {bad}")
        host = (self.UI / "authHost.ts").read_text(encoding="utf-8")
        self.assertIn('invoke("open_hermes_auth", { provider, ...(bot ? { bot } : {}) })', host)
        self.assertIn("/^[a-z0-9][a-z0-9_-]{0,40}$/", host)


class AutomationsAndPlugins(unittest.TestCase):
    """Rules 24 and 25: a bot's automations and plugins change only through that bot's own `cron.manage` and
    `plugins.manage`, with a closed list of actions; jobs.json is read, never written; installs take a catalog
    name, so a Git URL or `owner/repo` never reaches Hermes."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.src, cls.tree, _ = _bridge_ast()

    def _fn(self, name: str) -> ast.AST:
        found = [f for f in ast.walk(self.tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and f.name == name]
        self.assertEqual(len(found), 1, name)
        return found[0]

    def _const(self, name: str):
        for node in self.tree.body:
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
                return node.value
        self.fail(name)

    def test_each_manage_rpc_has_one_call_site_behind_an_allow_list(self) -> None:
        owners: dict[str, set[str]] = {}
        for fn in ast.walk(self.tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for c in ast.walk(fn):
                    if isinstance(c, ast.Constant) and c.value in ("cron.manage", "plugins.manage"):
                        owners.setdefault(c.value, set()).add(fn.name)
        self.assertEqual(owners, {"cron.manage": {"_cron"}, "plugins.manage": {"_plugins"}})
        self.assertEqual(ast.literal_eval(self._const("CRON_ACTIONS").args[0]), {"add", "pause", "resume", "remove"})
        self.assertEqual(ast.literal_eval(self._const("PLUGIN_ACTIONS").args[0]),
                         {"list", "toggle", "inspect", "install", "update", "remove"})
        for name, allow in (("_cron", "CRON_ACTIONS"), ("_plugins", "PLUGIN_ACTIONS")):
            self.assertIn(f"if action not in {allow}:", ast.unparse(self._fn(name)))

    def test_no_install_source_but_a_catalog_name(self) -> None:
        body = ast.unparse(self._fn("op_plugins_install")) + ast.unparse(self._fn("op_plugins_inspect"))
        for key in ("identifier", "repo", "force", "ref"):
            self.assertNotIn(f"{key}=", body, key)
        pattern = ast.literal_eval(self._const("CATALOG_NAME").args[0])
        for bad in ("https://github.com/x/y", "x/y", "git@github.com:x/y.git", "../x"):
            self.assertIsNone(re.fullmatch(pattern, bad), bad)
        self.assertIn("inspected_sha=sha", ast.unparse(self._fn("op_plugins_install")))

    def test_watch_files_are_only_read_bounded_and_not_through_links(self) -> None:
        """Rule 24: a watch's config, run records and monitor output are read, bounded, never written or followed."""
        self.assertEqual(ast.literal_eval(self._const("WATCH_RUNS")), 20)
        for name in ("_watch_config", "_watch_runs", "_watch_monitor_output", "read_watch", "_script_error", "_alerted"):
            body = ast.unparse(self._fn(name))
            for write in ("write_text", "write_bytes", "unlink", "rename", "replace(", "os.remove", "dump(", "mkdir",
                          "'w'", "'wb'", "'a'", "_call(", "cron.manage"):
                self.assertNotIn(write, body, f"{name}: {write}")
        for name in ("_watch_config", "_watch_runs", "_watch_monitor_output"):
            body = ast.unparse(self._fn(name))
            self.assertIn("is_symlink()", body, name)
            self.assertRegex(body, r"\.read\(WATCH_(CONFIG|RUN)_MAX\)", name)
        self.assertIn("JOB_ID.fullmatch(job_id)", ast.unparse(self._fn("_watch_runs")))
        self.assertIn("JOB_ID.fullmatch(job_id)", ast.unparse(self._fn("_watch_monitor_output")))

    def test_jobs_json_is_only_read(self) -> None:
        readers = {f.name for f in ast.walk(self.tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
                   and any(isinstance(c, ast.Constant) and c.value == "jobs.json" for c in ast.walk(f))}
        self.assertEqual(readers, {"_read_jobs", "poll_routines"})
        for name in readers:
            body = ast.unparse(self._fn(name))
            for write in ("write_text", "write_bytes", "open(", "unlink", "rename", "replace(", "os.remove", "dump("):
                self.assertNotIn(write, body, f"{name}: {write}")


class TerminalAgentsLoginCpuResumePins(unittest.TestCase):
    """Rules 11, 18, 20, 55 and 56 as this run added them: the code says what the doc says."""

    APP = ROOT / "apps" / "omher"

    def _read(self, *parts: str) -> str:
        return self.APP.joinpath(*parts).read_text(encoding="utf-8")

    def test_terminal_agent_asks_read_the_screen_and_are_a_switch(self) -> None:
        ask = self._read("src", "sessions", "term", "screenAsk.ts")
        self.assertIn("export function screenAsk(", ask)
        # it reads omher's own buffer: no host call, no write to the terminal
        for word in ("invoke(", "getShellHost", ".write(", "fetch("):
            self.assertNotIn(word, ask, word)
        settings = self._read("src", "sessions", "term", "settings.ts")
        for field in ("agentAsks: true,", "programResume: true,", "edits: { dark: null, light: null },"):
            self.assertIn(field, settings)

    def test_login_expiry_is_a_plain_time_for_a_signed_in_login(self) -> None:
        accounts = self._read("src-tauri", "src", "accounts.rs")
        self.assertIn("login_expires_at: if logged_in { iso_time(s.login_expires_at) } else { None },", accounts)

    def test_a_retried_restart_only_restarts(self) -> None:
        # Restart again, and the button after the waiting card's Later, only relaunch: the install already ran
        flow = self._read("src", "sidebar", "updateFlow.ts")
        self.assertIn('if (m.k === "waiting" || m.k === "installed") {\n        set({ t: "restart" });\n'
                      "        stopWait = relaunchOrWait(host, deps.save, stuck);\n        return;", flow)

    def test_whats_new_uses_local_storage_only_with_no_network_calls(self) -> None:
        # rule 20: bundled What's new dialog stores only a single version string locally and makes no network calls
        wn = self._read("src", "sidebar", "whatsNew.ts")
        self.assertIn('export const WHATS_NEW_SHOWN_KEY = "omher.whatsNew.shown";', wn)
        for forbidden in ("fetch(", "XMLHttpRequest", "WebSocket", "invoke("):
            self.assertNotIn(forbidden, wn, forbidden)

    def test_cpu_watch_reads_cpu_time_and_runs_nothing(self) -> None:
        cpu = self._read("src-tauri", "src", "cpu.rs")
        prod = cpu.split("#[cfg(test)]", 1)[0]
        for word in ("proc_pid_rusage", "getuid", '"omher-cpu"'):
            self.assertIn(word, prod, word)
        for word in ("Command::new", "kill(", "TcpStream", "reqwest"):
            self.assertNotIn(word, prod, word)

    def test_terminal_ports_run_one_fixed_read_and_stop_one_checked_process(self) -> None:
        # rule 61: the system's own lsof / ss / netstat, by an absolute path from fixed folders, no shell, 3 s stop,
        # 1 MB; run on a process change and 2 s and 10 s after it; only the asked trees' sockets kept; a stop re-reads
        # the tree and the sockets, then one SIGTERM (TerminateProcess on Windows), never SIGKILL or a group
        # the code only: doc comments name what is never done (`SIGKILL`) and are not code
        text = self._read("src-tauri", "src", "ports.rs").replace("\r\n", "\n").split("#[cfg(test)]\nmod tests", 1)[0]
        ports = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("//"))
        self.assertEqual(ports.count("Command::new("), 1)
        self.assertIn('Kind::Lsof => &["-nP", "-iTCP", "-sTCP:LISTEN", "-F", "pcn"],', ports)
        self.assertIn('Kind::Ss => &["-ltnpH"],', ports)
        self.assertIn('Kind::Netstat => &["-ano"],', ports)
        self.assertIn('const LSOF: [&str; 4] = ["/usr/sbin/lsof", "/usr/bin/lsof", "/sbin/lsof", "/bin/lsof"];', ports)
        self.assertIn('const SS: [&str; 4] = ["/usr/sbin/ss", "/usr/bin/ss", "/sbin/ss", "/bin/ss"];', ports)
        self.assertIn("pub const RUN_TIMEOUT: Duration = Duration::from_secs(3);", ports)
        self.assertIn("pub const OUT_MAX: u64 = 1024 * 1024;", ports)
        self.assertIn("pub const AGAIN: [Duration; 2] = [Duration::from_secs(2), Duration::from_secs(10)];", ports)
        self.assertIn("pub const NAME_MAX: usize = 64;", ports)
        self.assertIn("crate::session_end::may_start().ok()?;", ports)
        self.assertIn("cmd.process_group(0);", ports)
        self.assertIn("let tree = crate::sessions::ProcessTree::adopt(&child);", ports)
        self.assertIn(".stdin(Stdio::null())", ports)
        self.assertNotIn(".join()", ports)
        # past 1 MB the rest is read and dropped (the tool ends as it would), the kept part parsed
        self.assertIn("let _ = Read::by_ref(&mut so).take(OUT_MAX).read_to_end(&mut b);", ports)
        self.assertIn("let _ = std::io::copy(&mut so, &mut std::io::sink());", ports)
        # a name in ss's `users:` cannot forge a pid: the last `",pid=N,fd=M` of the entry is its holder
        self.assertIn('let (head, fd) = entry.strip_prefix(\'"\')?.rsplit_once(",fd=")?;', ports)
        # the stop: gated, the tree and the sockets read again, one SIGTERM to that pid, never omher itself; on Windows
        # only on a handle with the creation time the stop's own walk read
        self.assertIn("Some((pid, born)) => send(pid, born),", ports)
        self.assertIn("matches!((opened, walked), (Some(a), Some(b)) if a == b)", ports)
        self.assertIn("libc::kill(pid as libc::pid_t, libc::SIGTERM)", ports)
        self.assertIn("pid != std::process::id()", ports)
        for word in ("SIGKILL", "killpg", "kill(-", "taskkill", '"-c"', '"/c"', "fs::write", "TcpStream", "reqwest", "spawn_command"):
            self.assertNotIn(word, ports, word)
        lib = self._read("src-tauri", "src", "lib.rs")
        self.assertIn("async fn term_ports(shell: State<'_, Shell>, ptys: Vec<u32>) -> Result<Vec<ports::RowPorts>, String> {", lib)
        self.assertIn("async fn term_port_stop(shell: State<'_, Shell>, pty: u32, port: u16, name: String) -> Result<ports::Stop, String> {", lib)
        self.assertIn("ports::stop(pty, port, &name, &|p| sessions.program_pid(p).map(fg::walked_tree))", lib)
        # the page: the setting gates every ask, a chip opens only http://localhost:<port> through the link opener
        page = (UI_SRC / "sessions" / "termPorts.ts").read_text(encoding="utf-8")
        self.assertIn("if (!d.on()) {", page)
        self.assertIn("export const PORTS_POLL_MS = 2_000;", page)
        self.assertIn("export const portUrl = (port: number): string => `http://localhost:${port}`;", page)
        chips = (UI_SRC / "sessions" / "PortChips.tsx").read_text(encoding="utf-8")
        self.assertIn("void openExternal(portUrl(p.port));", chips)

    def test_terminal_agent_state_runs_one_fixed_read_and_writes_nothing(self) -> None:
        # rule 58: `claude agents --json` (the allow-listed claude, nothing on stdin, a 3 s stop, a 4 s cache per home)
        # and the conversation file's tail in three bounded windows; nothing written, nothing sent
        state = self._read("src-tauri", "src", "agent_state.rs").split("#[cfg(test)]", 1)[0]
        self.assertEqual(state.count("Command::new("), 1)
        self.assertIn('cmd.args(rest).arg("agents").arg("--json").stdin(Stdio::null())', state)
        self.assertIn('crate::sessions::launch_for("claude")', state)
        self.assertIn("pub const LIST_KEEP: Duration = Duration::from_secs(4);", state)
        self.assertIn("pub const LIST_TIMEOUT: Duration = Duration::from_secs(3);", state)
        self.assertIn("pub const TAIL_WINDOWS: [u64; 3] = [32 * 1024, 256 * 1024, 2 * 1024 * 1024];", state)
        self.assertIn("pub const REASON_MAX: usize = 120;", state)
        self.assertIn("crate::past_chats::inside(root, &found)", state)
        # a run that hangs or leaves a process holding its output is stopped with all it started, never waited on
        self.assertIn("cmd.process_group(0);", state)
        self.assertIn("let tree = crate::sessions::ProcessTree::adopt(&child);", state)
        self.assertIn("let Ok(out) = rx.recv_timeout(left) else {", state)
        self.assertNotIn(".join()", state)
        # opened read-only (a non-blocking open for the tail, its handle a regular file), never for writing
        for word in ("fs::write", ".write(true)", ".append(true)", ".create(true)", ".truncate(", "remove_file", "create_dir", "rename(", "TcpStream", "reqwest", "spawn_command", '"-c"', '"/c"'):
            self.assertNotIn(word, state, word)
        # (S7) the tail's open neither blocks nor follows a link swapped in after the look by path
        self.assertIn("open.custom_flags(libc::O_NONBLOCK | libc::O_NOFOLLOW);", state)
        self.assertIn("let meta = f.metadata().ok().filter(|m| m.is_file())?;", state)
        # (S8) a list run that panics leaves its home free: a drop guard clears `running`
        self.assertIn("let mut running = Running(Some(home));", state)
        self.assertIn("memo().lock().unwrap_or_else(std::sync::PoisonError::into_inner).running.remove(home);", state)
        lib = self._read("src-tauri", "src", "lib.rs")
        self.assertIn("async fn agent_state(shell: State<'_, Shell>, asks: Vec<agent_state::Ask>) -> Result<Vec<agent_state::Facts>, String> {", lib)
        # the + menu lists no past conversation, so nothing reads the last answer to mark one open
        self.assertNotIn("listed_now", state)
        self.assertNotIn("past_chats_list", lib)
        # the status file's wait kind is one of two words, and only with `waiting`
        share = self._read("src-tauri", "src", "term_share.rs").split("#[cfg(test)]", 1)[0]
        self.assertIn('pub const WAITS: [&str; 2] = ["permission", "question"];', share)
        self.assertIn('if s.wait.as_deref().is_some_and(|w| s.state != "waiting" || !WAITS.contains(&w)) {', share)
        # (rule 34) the person's own use of a terminal is one code; a request's outcome goes only to its id's holder
        self.assertIn('"", "person", "closed", "in_use", "dialog",', share)
        for word in ('"typing"', '"draft"', '"composing"'):
            self.assertNotIn(word, share.split("pub const REASONS", 1)[1].split("];", 1)[0], word)
        page = (UI_SRC / "sessions" / "termShare.ts").read_text(encoding="utf-8")
        self.assertIn('IN_USE.includes(st.hold) ? "in_use" : st.hold', page)
        tool = (ROOT / "src" / "plugin_bundle" / "omh" / "tools" / "omher_terminal_tool.py").read_text(encoding="utf-8")
        self.assertIn('if last is not None and isinstance(rid, str) and rid == last["id"]:', tool)

    def test_edit_overlap_reads_the_same_tail_and_keeps_paths_in_memory_only(self) -> None:
        # rule 58 widened for rule 64: the edited files come from the lines the tail read already holds, only when asked
        state = self._read("src-tauri", "src", "agent_state.rs").split("#[cfg(test)]", 1)[0]
        self.assertIn("pub const EDITS_MAX: usize = 32;", state)
        self.assertIn("pub const EDIT_PATH_MAX: usize = 1024;", state)
        self.assertIn('const PATCH_FILE_LINES: [&str; 4] = ["*** Update File: ", "*** Add File: ", "*** Delete File: ", "*** Move to: "];', state)
        self.assertIn('"Edit" | "Write" | "MultiEdit" => "file_path",', state)
        self.assertIn('"NotebookEdit" => "notebook_path",', state)
        self.assertIn('if let (false, Some(at)) = (flag(p, "is_error"), line_ms(v)) {', state)
        self.assertIn('[prog, patch] if prog.as_str() == Some("apply_patch") => patch.as_str().map(str::to_string),', state)
        self.assertIn("let bad = |c: char| c.is_control() || matches!(c, '\\u{2028}' | '\\u{2029}' | '\\u{202A}'..='\\u{202E}' | '\\u{2066}'..='\\u{2069}');", state)
        self.assertIn("if edits {\n            t.edits = if agent == \"codex\" { codex_edits(&lines) } else { claude_edits(&lines) };", state)
        self.assertIn('#[serde(skip_serializing_if = "Vec::is_empty")]\n    pub edits: Vec<Edited>,', state)
        self.assertIn("out.tail = tail_for(&row.home, &a.agent, id, a.edits);", state)
        # still one program and no new read: the window is the one rule 58 reads
        self.assertEqual(state.count("Command::new("), 1)
        self.assertEqual(state.count("tail_lines(&mut f, size, w)"), 1)
        # rule 64: the page compares in memory, by `pathKey`, and sends, types or stores nothing for it
        page = (UI_SRC / "sessions" / "editOverlap.ts").read_text(encoding="utf-8")
        for needle in ("export const OVERLAP_WINDOW_MS = 10 * 60_000;", "export const EDITS_MAX = 32;",
                       "export const PAIRS_MAX = 8;", "export const FILES_SHOWN = 3;",
                       'import { pathKey, pathSpelling } from "./folders";',
                       "add({ key: pathKey(path), path, at: Math.min(f.at, now) });",
                       "if (!cwd || !isAbs(cwd)) return null;",
                       "if (!overlapOn()) return clearOverlaps();"):
            self.assertIn(needle, page, needle)
        for word in ("localStorage", "sessionStorage", "indexedDB", "invoke(", "getHost", "showNote", "fetch(", "console.",
                     "write(", "setBadge", "notify"):
            self.assertNotIn(word, page, word)
        faces = (UI_SRC / "sessions" / "OverlapMark.tsx").read_text(encoding="utf-8")
        for word in ("write(", "typeInto", "showNote", "notify", "invoke(", "localStorage"):
            self.assertNotIn(word, faces, word)
        self.assertIn("s.focusTerm(id);", faces)
        self.assertIn("const now = useNow(marks.length > 0, 5_000);", faces)
        # Dismiss quiets every file of the pair, those behind "+N" too
        self.assertIn("for (const f of p.files) quiet.add(f.key);", page)
        poll = (UI_SRC / "sessions" / "agentState.ts").read_text(encoding="utf-8")
        self.assertIn("const edits = !!d.editsOk?.();", poll)
        self.assertIn("...(edits ? { edits } : {}) }));", poll)
        sessions = (UI_SRC / "sessions" / "sessions.ts").read_text(encoding="utf-8")
        self.assertIn("    editsOk: overlapOn,", sessions)
        settings = (UI_SRC / "sessions" / "term" / "settings.ts").read_text(encoding="utf-8")
        self.assertIn("  overlapWarn: true,", settings)
        lib = self._read("src-tauri", "src", "lib.rs")
        self.assertIn("async fn agent_state(shell: State<'_, Shell>, asks: Vec<agent_state::Ask>) -> Result<Vec<agent_state::Facts>, String> {", lib)

    def test_program_resume_token_and_exec(self) -> None:
        sessions = self._read("src-tauri", "src", "sessions.rs")
        self.assertIn("cmd.env_remove(crate::program_resume::TOKEN_ENV);", sessions)
        resume = self._read("src-tauri", "src", "program_resume.rs").split("#[cfg(test)]", 1)[0]
        body = resume[resume.index("pub fn exec_command("):]
        body = body[: body.index("\n}\n")]
        self.assertIn("CommandExt::arg0(&mut c, &argv[0]);", body)
        self.assertIn("c.args(&argv[1..]);", body)
        self.assertIn("crate::appimage::host_env(&mut c);", body)
        self.assertNotIn("\"sh\"", body)
        self.assertNotIn("\"-c\"", body)
        lib = self._read("src-tauri", "src", "lib.rs")
        self.assertIn("async fn program_resume_records(keep: Vec<String>) -> Result<Vec<(String, String)>, String> {", lib)


if __name__ == "__main__":
    unittest.main()


class TerminalHistoryStaysInOmhersFolder(unittest.TestCase):
    """Rule 26: terminal history is written only under `~/.omher/term-history/<key>.txt`, owner-only, capped, by key
    (a session id or `panel-<n>`), never through a link; the shell runs nothing for it."""

    def test_one_folder_owner_only_and_capped(self) -> None:
        src = (SHELL / "term_history.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        for needle in ('home.join(".omher").join("term-history")', "mode(&mut o, 0o600)",
                       "pub const MAX_LINES: usize = 2000;", "pub const MAX_BYTES: usize = 1024 * 1024;",
                       'key.strip_prefix("panel-")'):
            self.assertIn(needle, src)
        self.assertNotIn("Command::new", src)
        lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        cmds = re.findall(r"async fn (term_history_\w+)\(", lib) + re.findall(r"\bfn (term_history_\w+)\(", lib)
        self.assertEqual(sorted(set(cmds)), ["term_history_clear", "term_history_prune", "term_history_read",
                                             "term_history_remove", "term_history_save"])
        self.assertEqual(len(re.findall(r"term_history::\w+\(&(?:home|user_home\(\)\?)", lib)), 5)


class SessionFilesStayInOmhersFolder(unittest.TestCase):
    """Rule 26: SESSIONS attachments are saved only under `~/.omher/session-files/<session>/`, read back only from
    there, typed at a terminal only as a saved path, removed with their session; Hermes sessions take none."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.files = (SHELL / "session_files.rs").read_text(encoding="utf-8")
        cls.prod = cls.files.split("#[cfg(test)]", 1)[0]
        cls.lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        cls.chat = (SHELL / "agent_chat.rs").read_text(encoding="utf-8").split("#[cfg(test)]\nmod tests", 1)[0]
        cls.ui = (UI_SRC / "sessions" / "sessions.ts").read_text(encoding="utf-8")
        cls.view = (UI_SRC / "sessions" / "SessionView.tsx").read_text(encoding="utf-8")

    def test_an_undone_close_expires_into_the_old_teardown(self) -> None:
        # rule 11: the undo window's expiry runs the unchanged close(), so files and the pty go as before
        expire = self.ui.split("const grace = createCloseGrace<Held>({ expire: (g) =>", 1)[1].split(")", 1)[0]
        self.assertEqual(expire.strip(), "close(g.id")

    def test_the_one_folder_is_under_omhers_own_home(self) -> None:
        root = self.prod.split("pub fn root", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('home.join(".omher").join("session-files")', root)
        # one plain folder name per session id (`s` and digits), never a path from the page
        valid = self.prod.split("pub fn valid_session", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("b[0] == b's' && b[1..].iter().all(u8::is_ascii_digit)", valid)
        # a saved name is its last path part, never hidden, and a copy never overwrites (create_new)
        self.assertIn("rsplit(['/', '\\\\'])", self.prod)
        self.assertIn(".create_new(true)", self.prod)
        # the only writes: create_dir_all + the new file; the only deletes: the session's own folder
        for banned in ("fs::write(", "fs::rename(", "fs::copy(", "set_permissions"):
            self.assertNotIn(banned, self.prod, banned)
        self.assertEqual(self.prod.count("fs::remove_dir_all("), 1)
        self.assertEqual(self.prod.count("fs::remove_file("), 1)  # a link standing where a session folder should be
        # no process, no network
        for banned in ("Command::new", "TcpStream", "reqwest", "spawn_command"):
            self.assertNotIn(banned, self.files, banned)

    def test_reads_back_only_plain_files_in_that_folder(self) -> None:
        check = self.prod.split("pub fn check", 1)[1].split("\n}\n", 1)[0]
        for needle in ("p.is_symlink()", "canonicalize()", "strip_prefix(&root)", "parts.len() != 2", "valid_session("):
            self.assertIn(needle, check)
        # every read of a page-named path goes through check(): the picture input and the bubble after a restart
        resolve = self.chat.split("pub fn resolve", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn("session_files::check(home, &p.path)?", resolve)
        self.assertEqual(resolve.count("std::fs::read("), 1)
        read = self.lib.split("async fn session_file_read", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("session_files::check(&home, &path)?", read)
        chat_input = self.lib.split("async fn chat_input", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("input.resolve(&user_home()?)?;", chat_input)

    def test_the_commands_take_a_session_id_a_name_and_bytes_only(self) -> None:
        save = self.lib.split("async fn session_file_save", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("session_files::save(&home, &session, &name, &data)", save)
        self.assertNotRegex(save.split(")", 1)[0], r"\b(path|cwd|dir)\b")
        for cmd, params in (("session_files_remove", "session: String"), ("session_files_prune", "keep: Vec<String>"), ("session_file_read", "path: String")):
            sig = re.search(rf"async fn {cmd}\((.*?)\) -> ", self.lib, re.S)
            self.assertIsNotNone(sig, cmd)
            self.assertEqual(sig.group(1).strip(), params, cmd)

    def test_close_removes_a_sessions_files_and_a_start_prunes_the_rest(self) -> None:
        close = self.ui.split("const close = (id: string) => {", 1)[1].split("\n  };\n", 1)[0]
        self.assertIn("host.removeFiles(id)", close)
        restore = self.ui.split("const putBack = (saved: SavedSession[]) => {", 1)[1].split("\n  };\n", 1)[0]
        self.assertIn("host.pruneFiles(ids)", restore)
        # a start with nothing saved prunes them all, but for rows made while the restore question waited (rule 36)
        self.assertIn("host.pruneFiles(others)", restore)
        self.assertIn("const others = [...state.list.map((r) => r.id), ...heldRecs.keys(), ...heldIds.keys()];", restore)

    def test_a_terminal_gets_only_a_saved_quoted_path_and_hermes_sessions_take_no_files(self) -> None:
        drop = self.ui.split("const dropOnTerminal = async", 1)[1].split("\n  };\n", 1)[0]
        self.assertIn("shellQuote(await host.saveFile(id, f.name, await f.read()), windows)", drop)
        # xterm's own typing, the dropped path, (rule 11) a bot's prompt the person allowed on its card
        # (`typeAllowed`: its paste, and its Enter and the person's held keys through the key hold it makes), and a
        # Shell row's restore line after a restart (`typeRestore`), through the terminal's PTY (the agent host, or the
        # Shell row's login-shell host); each through `writePty`, which records it for the input trace (rule 65)
        # the person's own keys write through `writePty`; everything omher itself types goes through `omherTypes`,
        # which refuses a row on another computer (rule 68) and then calls `writePty`
        self.assertEqual(len(re.findall(r"writePty\(t{1,2}\.io, ", self.ui)), 1)
        self.assertEqual(self.ui.count("return writePty(io, pty, data, traceOf(id, by));"), 1)
        self.assertEqual(len(re.findall(r"omherTypes\(id, t\.io, ", self.ui)), 5)
        self.assertNotIn("io.write(", self.ui)
        # (rule 11) the keys that answer a terminal agent's dialog on the person's click on its Needs-you card: one
        # writer, arrow keys (menuKeys), Enter or Esc, after the screen is read again and only for the same menu
        answer = self.ui.split("const answerTermAsk = async (", 1)[1].split("\n  };\n", 1)[0]
        self.assertEqual(answer.count('omherTypes(id, t.io, pty, d, "answer")'), 1)
        for needle in ("if (!now.ask || !now.menu || now.menu.key !== menuKey) return reread(false);",
                       "if (at - (answeredAt.get(id) ?? -Infinity) < ANSWER_GAP_MS) return false;",
                       "!cardAnswers(now.ask.kind, m, m.options[pick]!)) return false;",
                       'await send("\\x1b");', 'await send("\\r");',
                       "const arrows = send(menuKeys(m.cursor, pick, app));\n        typed = t.rev;\n        await arrows;",
                       "if (!(await cursorOn(pick))) return same() ? reread(true) : false;",
                       "typed = t.rev;",
                       "if (!same() || t.rev !== typed || !again || again.shape !== m.shape || again.cursor !== pick) return same() ? reread(true) : false;"):
            self.assertIn(needle, answer, needle)
        # (N2) the menu is compared by what it is about too: its context goes into its shape, and so into its key
        menu = (UI_SRC / "sessions" / "term" / "screenAsk.ts").read_text(encoding="utf-8")
        self.assertIn("const shape = [...context, title, ...options.map(", menu)
        self.assertIn('key: `${shape}\\n@${cursor}${whole ? "" : " cut"}`, shape', menu)
        # (S3) a plan-mode exit has no option answered from the card
        self.assertIn("if ([o, ...all].some((x) => PLAN.test(x.label) || PLAN.test(x.note))) return false;", menu)
        # (A5) a question whose title or context mentions a plan has no option answered from the card; the card's
        # options are judged by the same title and context
        self.assertIn("const PLAN_ABOUT = /\\bplan\\b|\\bready to code\\b/i;", menu)
        self.assertIn("if (!approve && about.some((l) => PLAN_ABOUT.test(l))) return false;", menu)
        self.assertIn("once: cardAnswers(kind, m, o)", self.ui)
        # the card and the click share one rule: a once-only option, and nothing allowed that the screen does not show whole
        self.assertIn("onceOnly(kind, o, m.options, [m.title, ...m.context]) && !unseen(kind, m, o);", menu)
        self.assertIn("): boolean => !m.whole && allows(kind, o.label);", menu)
        self.assertEqual(answer.count("send("), 3)  # Esc, the arrow keys, Enter
        # Enter only after the last arrow key was seen to move the cursor, on the same menu with its cursor on the pick
        self.assertLess(answer.index("const arrows = send(menuKeys("), answer.index('await send("\\r");'))
        self.assertIn("export const ANSWER_STEP_MS = 500;", self.ui)
        self.assertIn("export const ANSWER_ENTER_MS = 150;", self.ui)
        self.assertIn("export const ANSWER_GAP_MS = 1_200;", self.ui)
        keys = (UI_SRC / "sessions" / "term" / "screenAsk.ts").read_text(encoding="utf-8").split("export function menuKeys(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('const key = n > 0 ? (app ? "\\x1bOB" : "\\x1b[B") : app ? "\\x1bOA" : "\\x1b[A";', keys)
        # called only from the Needs-you card
        callers = sorted({p.relative_to(UI_SRC).as_posix() for p in UI_SRC.rglob("*.ts*")
                          if not p.name.endswith((".test.ts", ".test.tsx")) and "answerTermAsk(" in p.read_text(encoding="utf-8")})
        self.assertEqual(callers, ["sidebar/Needs.tsx"])
        allowed = self.ui.split("const typeAllowed = async", 1)[1].split("\n  };\n", 1)[0]
        self.assertEqual(allowed.count("omherTypes(id, t.io, "), 2)
        self.assertIn('t.keyHold = createKeyHold((d, part) => omherTypes(id, t.io, pty, d, part === "enter" ? "prompt" : "held"),', allowed)
        # the paste is written alone; Enter is its own write, made only by the key hold's end, in this order before the
        # held keys
        self.assertIn('return omherTypes(id, t.io, pty, bracketed ? `\\x1b[200~${text}\\x1b[201~` : text, "prompt")', allowed)
        self.assertNotIn("\\r`", allowed)
        self.assertIn("if (!bracketed && text.includes(\"\\n\")) return none;", allowed)
        # a terminal that no longer takes input gets nothing, whatever the part: no Enter, no held key
        self.assertIn('const how = live() ? part : "drop";', allowed)
        deliver = (UI_SRC / "sessions" / "termDeliver.ts").read_text(encoding="utf-8")
        hold = deliver.split("export function createKeyHold(", 1)[1].split("\n}\n", 1)[0]
        # Enter, then the held keys only once Enter's write resolved; text replays only safeText's part; the cap drops
        self.assertIn('await write("\\r", "enter");', hold)
        drain = "for (let held = takeAll(); held; held = takeAll()) {"
        self.assertLess(hold.index('await write("\\r", "enter");'), hold.index(drain))
        # (N4) the hold takes keys until its last write is done: it ends only after the drain loop
        self.assertLess(hold.index(drain), hold.rindex("keys = null;"))
        self.assertIn('const s = cut ? { keep: "", cut: held } : safeText(held);', hold)
        # (A4) every drain write first asks whether the terminal may still be typed into; the page's says no once it
        # closed, was replaced or the session is ending
        self.assertLess(hold.index("if (!open()) {"), hold.index('await write(send, "held");'))
        self.assertIn("const open = () => terms.get(id) === t && t.hostId === pty && !t.closed && !t.held && !sessionEnding();", allowed)
        self.assertIn("HOLD_MAX_MS, open);", allowed)
        self.assertIn('if (how === "drop") {', hold)
        self.assertIn("return { ok: true, dropped: !!held };", hold)
        self.assertNotIn("end(false)", hold)
        # (rule 11) a Shell row's prompt goes only to the shell's own prompt: another program in front when the request
        # came or now refuses it; a fresh look right before the paste and before the Enter; never assumed alone
        self.assertIn('const otherInFront = (bound: Front, now: Front) => bound.agent === SHELL && ((!!bound.other && !bound.unsure) || (!!now.other && !now.unsure));', deliver)
        self.assertIn('if (otherInFront(bound, look.front)) return { refuse: "other" };', deliver)
        self.assertIn('if (otherInFront(bound, look.front)) return "other";', deliver)
        self.assertIn('if (f?.other !== false) return { hold: "front" };', deliver)
        self.assertIn('if (step === "enter" && j.bound.agent === SHELL) {', deliver)
        self.assertIn("return !!a.conv && a.conv !== b.conv;", deliver)
        # (rule 11, N1) the shell itself: its own process leads the group and still runs a shell, by the program omher
        # started or by a name on the doc's list; what cannot be read is never the shell alone
        fg = (SHELL / "fg.rs").read_text(encoding="utf-8")
        names = re.search(r'pub const SHELL_NAMES: \[&str; \d+\] = \[([^\]]*)\];', fg)
        self.assertIsNotNone(names)
        listed = [n.strip().strip('"') for n in names.group(1).split(",")]
        doc = DOC.read_text(encoding="utf-8")
        self.assertIn("it runs a shell named " + ", ".join(listed[:-1]) + " or " + listed[-1] + ", or the program", doc)
        self.assertNotIn("elvish", listed)
        self.assertIn("if argv.iter().skip(1).any(|a| runs_a_command(a)) {\n        return false;", fg)
        # a long option that starts with --command, a cluster of up to 8 letters with a lower-case c, and any
        # argument that is no option (a script) take a shell off its prompt
        self.assertIn('return long.starts_with("command");', fg)
        self.assertIn("let cluster = (1..=8).contains(&flags.len()) && flags.bytes().all(|b| b.is_ascii_alphabetic()) && flags.contains('c');", fg)
        self.assertIn("if rest.iter().any(|a| !a.starts_with('-')) || NO_JOB_CONTROL.iter().any(|s| s.eq_ignore_ascii_case(stem(file_name(&program)))) {\n        return false;", fg)
        self.assertIn("Path::new(&program) == shell.path && arg0.is_some_and(|n| n == shell.name || shell_by_name(n))", fg)
        self.assertIn("if self.pid != f || !self.argv_ok {\n            return None;", fg)
        rs = (SHELL / "sessions.rs").read_text(encoding="utf-8")
        self.assertIn("pub fn shell_in_front(&self, id: u32) -> Option<bool> {", rs)
        # (A2) the watcher's "cannot tell" goes out apart from `other`, and the delivery waits on it
        self.assertIn("let (other, unsure) = (seen.unwrap_or(true), seen.is_none());", rs)
        self.assertIn('if (unsureNow(bound, look.front)) return { hold: "front" };', deliver)
        # the argv each shell was started with is recorded (rule 67: PowerShell's exact start is its prompt)
        self.assertEqual(rs.count("self.mark_shell(id, &started);"), 2)
        # a shell session's probe reads the command line of whatever is in front, in the watcher and the fresh look
        self.assertIn("w.probe.argv_always = shell.is_some();", rs)
        self.assertIn("probe.argv_always = true;", rs)
        front = self.ui.split("const deliverFront = async (", 1)[1].split("\n  };\n", 1)[0]
        self.assertIn("await getShellHost().shellInFront(pty)", front)
        self.assertIn("return alone === null ? {} : { other: !alone };", front)
        self.assertIn("...(agent === SHELL && act.fgOther ? { other: true, ...(act.fgUnsure ? { unsure: true } : {}) } : {})", self.ui)
        commit = deliver.split("const withhold = async (", 1)[1].split("\n  };\n", 1)[0]
        self.assertIn('io.release(j.session, text ? "text" : "drop")', commit)
        # (S4, S5) the text goes back only where the same prompt is seen: the box found, a Shell row's shell in front
        unseen = deliver.split("const unseen = async (", 1)[1].split("\n  };\n", 1)[0]
        self.assertIn('if (look.screen().shown === null) return withhold(j, "no_echo");', unseen)
        self.assertIn('if (f?.other !== false) return withhold(j, "no_echo");', unseen)
        self.assertIn('return withhold(j, "no_echo", true);', unseen)
        self.assertIn('if (step === "no_echo") return unseen(j, look!, rev, waited, before);', deliver)
        # (S6) a key typed while the last look before the paste is out starts the checks over
        self.assertIn("if (look && look.rev !== typed) {", deliver)
        # every key goes either to the program or to the hold: onData asks the hold first
        self.assertIn("if (tt.keyHold?.take(d)) return;", self.ui)
        # the restore line is one fixed program name and a checked UUID (fgResume.ts), typed once, never over the
        # person and never into a CLI in front (a fresh look at the foreground first): called only from startTerm's
        # readiness wait
        restore = self.ui.split("const typeRestore = async (", 1)[1].split("\n  };\n", 1)[0]
        self.assertEqual(restore.count("omherTypes(id, t.io, "), 1)
        self.assertIn('void omherTypes(id, t.io, pty, `${line}\\r`, "restore")', restore)
        self.assertIn("t.restore = undefined;", restore)
        self.assertIn("!rec(id)?.fgAgent;", restore)
        self.assertIn("const front = await getShellHost().shellInFront(pty).catch(() => false);", restore)
        self.assertIn("if (!front || !still()) return dropRestore(id, t);", restore)
        self.assertLess(restore.index("shellInFront("), restore.index("omherTypes(id, t.io, "))
        self.assertEqual(self.ui.count("typeRestore("), 1)
        self.assertIn("      void typeRestore(id, t, run);\n", self.ui.split("const whenReady = () => {", 1)[1].split("\n    };\n", 1)[0] + "\n")
        # (never for a row whose program kept running across Restart to update, rule 69)
        self.assertEqual(self.ui.count("t.restore = shell && !kept ? fgBack.get(id) : undefined;"), 1)
        # the restore's, and (rule 69) the same line for a kept row whose attach the shell refuses, from the same
        # `restoreLine` the restore computed for it
        self.assertEqual(self.ui.count("fgBack.set("), 2)
        self.assertIn("if (fallback.line && shell) fgBack.set(id, fallback.line);", self.ui)
        self.assertIn("if (keptRow) keptFallback.set(s.id, { start: termComesBack(s) || anyLine !== null, line: anyLine });", self.ui)
        self.assertIn("if (termAuto && line) fgBack.set(s.id, line);", self.ui)
        self.assertIn("const anyLine = !terminalOnly && mode === \"terminal\" ? restoreLine(s) : null;", self.ui)
        self.assertIn("const line = keptRow ? null : anyLine;", self.ui)
        fg = (UI_SRC / "sessions" / "fgResume.ts").read_text(encoding="utf-8")
        line = fg.split("export function fgLine(", 1)[1].split("\n}\n", 1)[0]
        for needle in ('if (cli === "omh") return "omh";', "if (!isUuid(id)) return null;",
                       'if (cli === "claude") return `claude --resume ${id}`;',
                       'if (cli === "codex") return `codex resume ${id}`;',
                       'return `agy --conversation ${id}`;'):
            self.assertIn(needle, line)
        self.assertIn("const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;", fg)
        # typeAllowed is called from one place only: termShare.ts's delivery (termDeliver.ts), started by the card's
        # Allow (or Resume and send) on that request's own card
        callers = []
        for path in sorted((UI_SRC).rglob("*.ts*")):
            if path.name.endswith((".test.ts", ".test.tsx")):
                continue
            for line in path.read_text(encoding="utf-8").splitlines():
                if "typeAllowed(" in line and "const typeAllowed" not in line:
                    callers.append((path.relative_to(UI_SRC).as_posix(), line.strip()))
        self.assertEqual(callers, [
            ("sessions/termShare.ts", 'paste: async (id, prompt) => (await sessions().typeAllowed(id, "paste", cleanPrompt(prompt))).rev,'),
            ("sessions/termShare.ts", 'enter: async (id) => sessions().typeAllowed(id, "enter").then((r) => ({ ok: r.rev !== null, dropped: r.dropped })),'),
            ("sessions/termShare.ts", 'release: async (id, how) => (await sessions().typeAllowed(id, how)).dropped,'),
        ])
        # the delivery starts only from an answer on the request's own card
        share = (UI_SRC / "sessions" / "termShare.ts").read_text(encoding="utf-8")
        # (and rule 81's one paste without Enter: the person's own Diff tab comments, plus rule 118's own TermChat send)
        self.assertEqual(share.count("deliver.allow("), 4)
        self.assertEqual(share.split("const place = (id: string, text: string)", 1)[1].split("\n  };\n", 1)[0].count("deliver.allow(key, id, prompt, bound, { enter: false });"), 1)
        answer = share.split("const answer = async (", 1)[1].split("\n  };\n", 1)[0]
        self.assertEqual(answer.count("deliver.allow("), 2)
        self.assertEqual(share.count("{ own: true, isCurrent, steer: mode === \"steer\" }"), 1)
        # files go to chat agents only: an oh-my-hermes session's composer has no onSendFiles
        self.assertIn('onSendFiles={takesFiles ? (t, files) => getSessions().sendFiles(rec.id, t, files) : undefined}', self.view)
        self.assertIn("=== \"chat\";", self.view.split("const takesFiles", 1)[1].split("\n", 1)[0])
        self.assertIn('onSendFiles={mode === "chat" ? startWithFiles : undefined}', self.view)


class SessionControlsUseOnlyTheAgentsOwnSwitches(unittest.TestCase):
    """Rule 27: a session's permission mode, effort and model go through the agent's own protocol, never a mode that
    skips approvals or lifts the sandbox and never a settings file; the branch comes from `.git/HEAD` with no program."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.chat = (SHELL / "agent_chat.rs").read_text(encoding="utf-8").split("#[cfg(test)]\nmod tests", 1)[0]
        cls.branch = (SHELL / "git_branch.rs").read_text(encoding="utf-8")
        cls.lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        cls.ui = (UI_SRC / "sessions" / "controls.ts").read_text(encoding="utf-8")

    def test_the_offered_modes_keep_approvals_and_the_sandbox(self) -> None:
        modes = self.chat.split("pub fn modes_for", 1)[1].split("\n}\n", 1)[0]
        self.assertEqual(re.findall(r'"(\w+)" => &\[(.*?)\]', modes), [("claude", '"default", "plan", "acceptEdits"'), ("codex", '"read-only", "ask", "auto"')])
        codex = self.chat.split("fn codex_mode(", 1)[1].split("\n}\n", 1)[0]
        self.assertEqual(re.findall(r'"([\w-]+)" => Some\(\("([\w-]+)", "(\w+)"\)\)', codex),
                         [("read-only", "on-request", "readOnly"), ("ask", "untrusted", "workspaceWrite"), ("auto", "on-request", "workspaceWrite")])
        # the UI offers the same modes
        self.assertIn('claude: ["default", "plan", "acceptEdits"],', self.ui)
        self.assertIn('codex: ["read-only", "ask", "auto"],', self.ui)
        for banned in ("bypassPermissions", "dangerFullAccess", "danger-full-access", "dangerously", "dontAsk"):
            self.assertNotIn(f'"{banned}"', self.chat, banned)
            self.assertNotIn(banned, self.ui, banned)
        self.assertNotIn('"never"', self.chat.split("fn codex_mode(", 1)[1].split("\n}\n", 1)[0])

    def test_an_agents_own_unguarded_setting_is_only_said_never_offered(self) -> None:
        # O13: ownSetting.ts recognises the agent's reported values to name them; it sends, offers and writes nothing
        own = (UI_SRC / "sessions" / "ownSetting.ts").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r'^import .*$', own, re.M), ['import { t } from "../i18n";', 'import { MODES } from "./controls";'])
        for banned in ("setMode", "getSessions", "invoke(", "input(", "export const MODES", "localStorage"):
            self.assertNotIn(banned, own, banned)
        self.assertIn("export function ownSetting(", own)
        view = (UI_SRC / "sessions" / "SessionView.tsx").read_text(encoding="utf-8")
        # the menu still lists only omher's modes
        self.assertIn("{modesOf(rec.agent).map((m) => {", view)
        text = _flat(DOC.read_text(encoding="utf-8"))
        self.assertIn("the session only says so where the mode is shown, naming the agent's own config as where it comes from", text)

    def test_mode_and_effort_go_through_the_agents_own_messages_only(self) -> None:
        self.assertIn('json!({"subtype": "set_permission_mode", "mode": mode})', self.chat)
        self.assertIn('json!({"subtype": "apply_flag_settings", "settings": {"effortLevel": effort}})', self.chat)
        self.assertIn('self.cmd(&mut st, "set_thinking_level", json!({"level": effort}));', self.chat)
        # a mode outside modes_for is refused before anything is written
        self.assertIn('if !modes_for("claude").contains(&mode.as_str()) {', self.chat)
        # no settings or config file of an agent is written or read for them
        for banned in ("settings.json", "config.toml", "fs::write(", "OpenOptions"):
            self.assertNotIn(banned, self.chat, banned)

    def test_the_branch_is_a_head_file_read_and_nothing_else(self) -> None:
        prod = self.branch.split("#[cfg(test)]", 1)[0]
        for banned in ("Command::new", "spawn", "fs::write", "OpenOptions", "remove_", "create_dir", "TcpStream"):
            self.assertNotIn(banned, prod, banned)
        self.assertIn('d.join("HEAD")', prod)
        self.assertIn("const MAX: u64 = 4096;", prod)
        self.assertIn("f.take(MAX)", prod)
        sig = re.search(r"async fn session_branch\((.*?)\) -> ", self.lib, re.S)
        self.assertIsNotNone(sig)
        self.assertEqual(sig.group(1).strip(), "cwd: String")
        self.assertIn("git_branch::branch(std::path::Path::new(&cwd))", self.lib)


class SessionTranscriptComesFromTheAgentsOwnStream(unittest.TestCase):
    """Rule 28: a session's diffs, todo list and thinking come from the agent's own stream (no project file read,
    nothing kept on disk); edit and resend goes only through the agent's own rewind, between turns."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.chat = (SHELL / "agent_chat.rs").read_text(encoding="utf-8").split("#[cfg(test)]\nmod tests", 1)[0]
        cls.acp = (SHELL / "acp_chat.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        cls.dsh = (SHELL / "dsh_chat.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]

    def test_diff_plan_and_thinking_read_no_file(self) -> None:
        for fn in ("fn input_diff(", "fn claude_result_diff(", "fn codex_diff(", "fn plan_event(", "fn thinking_event("):
            body = self.chat.split(fn, 1)[1].split("\n}\n", 1)[0]
            for banned in ("fs::", "File::", "read_to_string", "Command::new"):
                self.assertNotIn(banned, body, f"{fn} {banned}")

    def test_rewind_is_the_agents_own_and_only_between_turns(self) -> None:
        self.assertIn('json!({"subtype": "rewind_conversation", "target_message_uuid": uuid})', self.chat)
        self.assertIn('self.call(&mut st, "thread/revert", json!({"threadId": thread, "beforeTurnId": turn}));', self.chat)
        # both refuse while a turn runs
        self.assertEqual(self.chat.count('Input::Rewind => {\n                if self.turn {\n                    return Err("wait until the turn ends".into());'), 2)
        # the others offer none
        self.assertIn('Input::Rewind => return Err(format!("{} cannot take a message back here", self.label)),', self.chat)
        self.assertIn("Input::Rewind => return Err(", self.acp)
        self.assertIn("Input::Rewind => Err(", self.dsh)
        # no rewind of files: never Claude Code's rewind_files, never a fork that copies the conversation
        for banned in ("rewind_files", "fork_conversation", "thread/fork", "--resume-session-at", "--rewind-files"):
            self.assertNotIn(banned, self.chat, banned)


class RestartOneBotOnAPress(unittest.TestCase):
    """Rule 29: one fixed Hermes argv per press, for the gateway process that serves the bot (always a named profile),
    `--yes` only after a refusal, no stop, no restart-all, no automatic restart, no signal or service manager; plugins
    load through Hermes' `reload-plugins`, never a restart."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.src, cls.tree, cls.fns = _bridge_ast()

    def _body(self, name: str) -> str:
        fn = self.fns[name]
        return ast.unparse(ast.Module(body=fn.body[1:] if ast.get_docstring(fn) else fn.body, type_ignores=[]))

    def test_the_argv_is_hermes_restart_with_the_checked_id_and_yes_only_when_asked(self) -> None:
        body = self._body("restart_argv")
        self.assertIn("PROFILE_ID.fullmatch(bot)", body)
        self.assertIn("return [hermes, '-p', bot, 'gateway', 'restart', '--detach', *(['--yes'] if interrupt is True else [])]", body)
        pattern = ast.literal_eval(next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                                        and any(getattr(t, "id", "") == "PROFILE_ID" for t in n.targets)).args[0])
        self.assertEqual(pattern, "[a-z0-9][a-z0-9_-]{0,63}")  # Hermes' hermes_constants.PROFILE_ID_RE
        for bad in ("--all", "-p", "Kami", "a b", "x;y", "../x", ""):
            self.assertIsNone(re.fullmatch(pattern, bad), bad)

    def test_one_run_with_no_shell_and_nothing_on_stdin(self) -> None:
        body = self._body("run_hermes_restart")
        self.assertIn("argv = restart_argv(hermes, bot, interrupt)", body)
        self.assertIn("subprocess.run(argv, stdin=subprocess.DEVNULL", body)
        self.assertNotIn("shell=True", self.src)
        # the bridge's own SIGTERM handler (it stops itself) is not a signal sent to anything; the one signal is
        # `_stop_run`: the stop of its own rule 41, 44, 52 or 71 Hermes run past its time (`_run_hermes_argv`) and rule
        # 43's of its own `omh` run (`_run_omh`)
        rest = self.src
        for own in ("_run_hermes_argv", "_run_omh", "run_hermes_kanban", "_stop_run"):  # run_hermes_kanban: rule 74
            rest = rest.replace(ast.get_source_segment(self.src, self.fns[own]), "")
        rest = rest.replace(ast.get_source_segment(self.src, self.fns["_windows_kill_tree"]), "")  # rule 49
        # rule 62: the git read _git built, stopped past its output cap or its time (FolderGitStateIsOneHardenedRead)
        # rule 117/118: bounded read-only _run_gh_capped and allow-listed _probe_agent_version
        for own in ("_git_capped", "_run_gh_capped", "_probe_agent_version"):
            rest = rest.replace(ast.get_source_segment(self.src, self.fns[own]), "")
        for word in ("Popen", "os.kill", "send_signal", "killpg", "launchctl", "systemctl", "schtasks", "os.system"):
            self.assertNotIn(word, rest, word)
        self.assertNotIn("Popen", ast.get_source_segment(self.src, self.fns["_stop_run"]))
        for own in ("_run_hermes_argv", "_run_omh", "run_hermes_kanban"):
            self.assertNotIn("kill", ast.get_source_segment(self.src, self.fns[own]).replace("_stop_run", ""), own)
        callers = [n for n, f in self.fns.items() if n != "run_hermes_restart"
                   and any(isinstance(c, ast.Name) and c.id == "run_hermes_restart" for c in ast.walk(f))]
        self.assertEqual(callers, ["op_bots_restart"])

    def test_yes_needs_a_refusal_first_and_the_bot_comes_from_the_bot_list(self) -> None:
        body = self._body("op_bots_restart")
        self.assertIn("bot = self._bot(p.get('bot'))", body)
        self.assertIn("interrupt = p.get('interrupt') is True", body)
        # the process that serves the bot, as Hermes decides it; the refusal window belongs to that gateway
        self.assertIn("gw = await asyncio.to_thread(gateway_of, self.home, name)", body)
        self.assertIn("if interrupt and self.clock() - self._refused.get(gw, -1000000000.0) > RESTART_ANYWAY_WINDOW:", body)
        self.assertIn("run_hermes_restart, hermes, gw, self.home, interrupt", body)

    def test_the_gateway_is_the_host_or_the_bots_own_never_a_served_profile(self):
        body = self._body("gateway_of")
        self.assertIn("if b['is_default']:\n            return 'default'", body)
        self.assertIn("return bot if _standalone(b['path']) or _hermes_gateway_pid(b['path']) is not None else 'default'", body)
        self.assertIn("from gateway.status import live_gateway_pid_for_home", self._body("_hermes_gateway_pid"))

    def test_no_stop_no_restart_all_and_nothing_restarts_by_itself(self) -> None:
        # the one Hermes verb omher sends is `gateway restart`, from one function: never stop, start or --all
        gateway = {n for n, f in self.fns.items() for lst in ast.walk(f) if isinstance(lst, ast.List)
                   and any(isinstance(c, ast.Constant) and c.value == "gateway" for c in lst.elts)}
        self.assertEqual(gateway, {"restart_argv"})
        argv_consts = [c.value for c in ast.walk(self.fns["restart_argv"]) if isinstance(c, ast.Constant) and isinstance(c.value, str)]
        for verb in ("stop", "start", "--all", "--force", "uninstall"):
            self.assertNotIn(verb, argv_consts)
        callers = [n for n, f in self.fns.items()
                   if any(isinstance(c, ast.Attribute) and c.attr == "op_bots_restart" for c in ast.walk(f))]
        self.assertEqual(callers, ["__init__"])  # only the op table: a press from the UI
        # the UI: one store action sends it; only restart.ts calls that action, from press / confirm / anyway
        files = {p.relative_to(UI_SRC).as_posix(): p.read_text(encoding="utf-8") for p in UI_SRC.rglob("*.ts*") if ".test." not in p.name}
        senders = sorted(f for f, src in files.items() if re.search(r'request\("bots\.restart"', src))
        self.assertEqual(senders, ["state/store.ts"])
        callers = sorted(f for f, src in files.items() if re.search(r"\.restartBot\(", src))
        self.assertEqual(callers, ["sidebar/restart.ts"])
        restart = files["sidebar/restart.ts"]
        self.assertEqual(len(re.findall(r"deps\.restart\(", restart)), 1)
        self.assertEqual(sorted(re.findall(r"run\(bot, (true|false)\)", restart)), ["false", "true"])
        self.assertIn('anyway: (bot: string) => (get(bot).step === "refused" ? run(bot, true)', restart)

    def test_plugins_load_through_reload_plugins_never_a_restart(self) -> None:
        body = self._body("reload_plugins")
        self.assertIn("from gateway.control_socket import reload_gateway_plugins", body)
        owners = {n for n, f in self.fns.items() if any(isinstance(c, ast.Name) and c.id == "reload_plugins" for c in ast.walk(f))}
        self.assertEqual(owners, {"op_plugins_reload"})
        self.assertNotIn("restart", self._body("op_plugins_reload").replace("restart_bot", "").replace("'restart' if", ""))


class AnUncleanEndAsksWhatComesBack(unittest.TestCase):
    """Rule 36: one shell-written running mark, removed on every orderly end, read once at start-up and handed to the
    page only through the main window's initialization script; the page then asks which saved TERMINALS rows come back
    and restores the chosen ones through the one restore path."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.mark = (SHELL / "run_mark.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        cls.lib = (SHELL / "lib.rs").read_text(encoding="utf-8").replace("\r\n", "\n")
        cls.end = (SHELL / "session_end.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        cls.ui = ROOT / "apps" / "omher" / "src" / "app"

    def test_the_mark_is_one_checked_owner_only_file_only_the_shell_writes(self) -> None:
        self.assertIn('home.join(".omher").join("running.json")', self.mark)
        self.assertIn("pub const MAX_FILE: u64 = 1024;", self.mark)
        self.assertIn("pub const LOOP_WINDOW_MS: u64 = 10 * 60 * 1000;", self.mark)
        self.assertIn("pub const LOOP_ENDS: usize = 2;", self.mark)
        self.assertIn("const KEEP_ENDS: usize = 4;", self.mark)
        self.assertIn("#[serde(deny_unknown_fields)]", self.mark)
        self.assertIn("self.v == 1 && is_version(&self.version) && self.unclean.len() <= KEEP_ENDS", self.mark)
        self.assertIn("symlink_metadata(&path)", self.mark)
        self.assertIn(".take(MAX_FILE + 1)", self.mark)
        self.assertIn("open.mode(0o600);", self.mark)
        self.assertIn("open.write(true).create_new(true);", self.mark)
        self.assertIn("std::fs::rename(&tmp, &path)", self.mark)
        # its fields are the version, the start and the earlier unclean starts; nothing else
        fields = self.mark.split("pub struct Mark {", 1)[1].split("\n}\n", 1)[0]
        self.assertEqual(re.findall(r"pub (\w+):", fields), ["v", "version", "started", "unclean"])
        for bad in ("Command::new(", "remove_dir", "fs::write(", "TcpStream", "reqwest"):
            self.assertNotIn(bad, self.mark, bad)
        # removals: its temp file, and the mark itself on an orderly end
        self.assertEqual(self.mark.count("std::fs::remove_file("), self.mark.count("std::fs::remove_file(&tmp)") + 1)
        self.assertIn("let _ = std::fs::remove_file(path(&run.home));", self.mark.split("pub fn ended_cleanly()", 1)[1].split("\n}\n", 1)[0])
        others = [p.name for p in SHELL.glob("*.rs") if p.name != "run_mark.rs" and '"running.json"' in p.read_text(encoding="utf-8")]
        self.assertEqual(others, [])
        # read: no link followed and no FIFO waited on, a regular file checked again once open
        read = self.mark.split("pub fn read(home: &Path)", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("open.custom_flags(libc::O_NONBLOCK | libc::O_NOFOLLOW);", read)
        self.assertIn("f.metadata().ok().filter(|m| m.is_file() && m.len() <= MAX_FILE)?;", read)
        # write: the folder synced after the rename
        write = self.mark.split("pub fn write(home: &Path", 1)[1].split("\n}\n", 1)[0]
        self.assertLess(write.index("std::fs::rename(&tmp, &path)"), write.index("let _ = d.sync_all();"))

    def test_only_the_lock_holder_reads_writes_or_removes_the_mark(self) -> None:
        self.assertIn('home.join(".omher").join("running.lock")', self.mark)
        self.assertIn("    lock(&path)", self.mark.split("pub fn take_lock(home: &Path)", 1)[1].split("\n}\n", 1)[0])
        lock = self.mark.split("pub fn lock(path: &Path)", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("libc::flock(f.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB)", lock)
        self.assertIn("open.share_mode(0);", lock)
        launched = self.mark.split("pub fn launched(home: Option<PathBuf>)", 1)[1].split("\n}\n", 1)[0]
        # without the lock: a clean end, and no Run, so nothing is written, cleared or written again later
        self.assertLess(launched.index("take_lock_at_start(&h)"), launched.index("launch_in(&home"))
        # a start gets the lock only through its tries, and each try only through take_lock on this home
        start = self.mark.split("fn take_lock_at_start(home: &Path) -> Option<std::fs::File> {\n", 1)[1].split("\n}\n", 1)[0]
        self.assertEqual(start.strip(), "take_lock_in_five(home, || std::thread::sleep(std::time::Duration::from_millis(10)))")
        tries = self.mark.split("fn take_lock_in_five(home: &Path, mut pause: impl FnMut()) -> Option<std::fs::File> {\n", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("        take_lock(home)\n    })", tries)
        self.assertEqual(re.findall(r"[\w.:]+\(", tries), [".find_map(", "pause(", "take_lock("])
        code = "\n".join(line for line in self.mark.splitlines() if not line.lstrip().startswith("//"))
        for only, calls in (("take_lock_at_start(", 2), ("take_lock_in_five(", 2)):  # its own line and one caller
            self.assertEqual(code.count(only), calls, only)
        # who only asks (rule 120) takes no exclusive lock and makes no file
        held = self.mark.split("pub fn held(home: &Path)", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("libc::LOCK_SH | libc::LOCK_NB", held)
        for never in ("LOCK_EX", ".create(", ".write("):
            self.assertNotIn(never, held)
        self.assertIn("*LOCK.lock().unwrap_or_else(|e| e.into_inner()) = Some(lock);", launched)
        for f in ("pub fn ended_cleanly()", "pub fn running_again()"):
            self.assertIn("let Some(run) = run.as_mut()", self.mark.split(f, 1)[1].split("\n}\n", 1)[0], f)

    def test_every_orderly_end_removes_it_and_a_called_off_one_writes_it_again(self) -> None:
        cleanup = self.lib.split("pub(crate) fn quit_cleanup<", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("run_mark::ended_cleanly();", cleanup)
        self.assertIn("quit_cleanup(handle);", self.lib.split("if let RunEvent::Exit = event {", 1)[1].split("\n        }\n", 1)[0])
        save_then_end = self.end.split("Action::SaveThenEnd => {", 1)[1].split("Action::SaveOnly", 1)[0]
        self.assertIn("if save_now(app) {\n                crate::run_mark::ended_cleanly();", save_then_end)
        self.assertIn("crate::run_mark::running_again();", self.end.split("fn resumed<R: Runtime>", 1)[1].split("\n}\n", 1)[0])
        # written before the window whose page is told, and told only through its initialization script
        setup = self.lib.split(".setup(|app| {", 1)[1]
        self.assertLess(setup.index("run_mark::launched(user_home().ok());"), setup.index("window_state::make_main("))
        state = (SHELL / "window_state.rs").read_text(encoding="utf-8")
        self.assertEqual(state.count(".initialization_script(crate::run_mark::page_script())"), 2)
        # (and, after it, rule 69's link ids of the TERMINALS rows that kept running across Restart to update)
        self.assertIn('format!("window.__OMHER_LAST_END__ = {}; {}", serde_json::to_string(&last).unwrap_or_else(|_| "null".into()), crate::keep::page_script())', self.mark)
        # the page script carries only booleans, numbers and a checked version
        last = self.mark.split("pub struct LastEnd {", 1)[1].split("\n}\n", 1)[0]
        self.assertEqual(re.findall(r"pub (\w+):", last), ["unclean", "looped", "from", "launch"])

    def test_the_page_asks_and_restores_the_answer_through_the_one_restore_path(self) -> None:
        ask = (self.ui / "restoreAsk.ts").read_text(encoding="utf-8")
        boot = (self.ui / "resumeBoot.ts").read_text(encoding="utf-8")
        last = (self.ui / "lastEnd.ts").read_text(encoding="utf-8")
        # only the listed rows are held; everything else is restored at boot; the answer adds rows through the same
        # per-row path and the rest go after the undo window as closed rows go
        self.assertIn("saved = all.filter((s) => ids.has(s.id));\n  getSessions().hold(saved);", ask)
        self.assertEqual(ask.count("getSessions().restoreHeld("), 1)
        self.assertEqual(ask.count("getSessions().dropHeld("), 1)
        self.assertNotIn("getSessions().restore(", ask)
        self.assertIn("const ms = Math.max(0, readTermSettings().undoClose) * 1000;", ask)
        # no drop while the session ends: the snapshot saved for the end still lists the rows
        drop = ask.split("const drop = () => {", 1)[1].split("\n  };\n", 1)[0]
        self.assertLess(drop.index("if (sessionEnding()) {"), drop.index("getSessions().dropHeld(ids);"))
        self.assertIn("getSessions().restore(held ? previous.sessions.filter((s) => !held.has(s.id)) : previous.sessions);", boot)
        ss = (ROOT / "apps" / "omher" / "src" / "sessions" / "sessions.ts").read_text(encoding="utf-8")
        held = ss.split("const restoreHeld = (saved: SavedSession[]) => {", 1)[1].split("\n  };\n", 1)[0]
        self.assertIn("if (take.length) putBack(take);", held)
        drop = ss.split("const dropHeld = (ids: string[]) => {", 1)[1].split("\n  };\n", 1)[0]
        for call in ("forgetHistory(host, id);", "void host.removeFiles(id).catch(() => undefined);", "forgetSentFiles(id);"):
            self.assertIn(call, drop, call)
        self.assertIn("const held = heldSaved().filter(", boot)
        self.assertIn("return new Set(loop ? [] : rows.map((r) => r.id));", last)
        self.assertIn("(window as unknown as { __OMHER_LAST_END__?: unknown }).__OMHER_LAST_END__", last)


class PastConversationsAreOnlyRead(unittest.TestCase):
    """Rule 30: the conversations Claude Code and Codex keep are read-only, from their own files only, with links and
    paths outside the CLI's home refused, and never listed in the + menu; a row's folder opens in the file manager or
    the person's own terminal with no command; the asks count goes through Tauri's window calls."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.past = (SHELL / "past_chats.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        cls.open = (SHELL / "folder_open.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        cls.lib = (SHELL / "lib.rs").read_text(encoding="utf-8")

    def test_the_conversation_files_are_never_written_and_nothing_else_is_read(self) -> None:
        code = "\n".join(l for l in self.past.splitlines() if not l.lstrip().startswith("//"))
        for banned in ("fs::write", "File::create", "OpenOptions", "remove_file", "remove_dir", "fs::rename", "fs::copy",
                       "create_dir", "set_permissions", "Command::new", "TcpStream", "spawn"):
            self.assertNotIn(banned, code, banned)
        # no login, token or config file of either CLI
        for banned in ("auth.json", ".credentials", "credentials.json", "config.toml", "settings.json", ".claude.json", "oauth", "token"):
            self.assertNotIn(banned, code.lower(), banned)
        # only these names under the CLI's home
        self.assertEqual(sorted(set(re.findall(r'\.join\("([a-z_.]+)"\)', code))), ["archived_sessions", "projects", "sessions"])

    def test_links_and_paths_outside_the_home_are_refused_and_reads_are_bounded(self) -> None:
        inside = self.past.split("pub fn inside(", 1)[1].split("\n}\n", 1)[0]
        for needle in ("symlink_metadata(p)", "is_symlink()", "let real = p.canonicalize().ok()?;",
                       "let base = root.canonicalize().ok()?;", "real.starts_with(&base).then_some(real)"):
            self.assertIn(needle, inside)
        self.assertIn("const HEAD: u64 = 256 * 1024;", self.past)
        self.assertIn("const TAIL: u64 = 1024 * 1024;", self.past)
        self.assertIn("const HEAD_LINES: usize = 200;", self.past)
        self.assertIn("let mut r = BufReader::new(f.take(HEAD));", self.past)
        # every path a rollout's id comes from goes through inside()
        self.assertIn("inside(root, ", self.past.split("pub fn rollout_id(", 1)[1].split("\n}\n", 1)[0])
        # nothing lists the conversations or reads their messages for the page: the + menu offers none to continue
        for gone in ("pub fn list(", "pub fn claude_list(", "pub fn codex_list(", "fn codex_names(", "pub fn checked_cwds(",
                     "pub fn mark_running(", "pub struct PastChat", "pub fn messages(", "fn claude_messages(",
                     "fn codex_messages(", "MSG_MAX", "session_index.jsonl"):
            self.assertNotIn(gone, self.past, gone)
        for gone in ("past_chats_list", "past_chat_messages"):
            self.assertNotIn(gone, self.lib, gone)
        text = _flat(DOC.read_text(encoding="utf-8"))
        self.assertIn("A file it reads must be a real file, not a link, inside that home once its links are resolved (except"
                      " `conversation_state` below, which only stats names and follows links as the CLI does)", text)
        self.assertIn("never opens a credential, token or config file of either CLI", text)
        self.assertIn("omher does not list these conversations: the TERMINALS + menu offers no past conversation to continue.", text)
        self.assertIn("it reads at most the first 256 KB (at most 200 lines) and the last 1 MB of a file (except as rule 70 says)", text)
        for gone in ("The + menu lists each agent's recent conversations", "switches its list to All folders",
                     "A conversation open now is marked Running", "Rule 30's list of past conversations"):
            self.assertNotIn(gone, text, gone)

    def test_a_conversation_is_looked_for_by_name_only_before_a_terminal_continues_it(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        self.assertIn(
            "Before a TERMINALS Claude Code or Codex session continues its own conversation (rule 11), the shell looks for"
            " that conversation's file by name only (`conversation_state`): `<claude config>/projects/*/<uuid>.jsonl`, or a"
            " rollout named `rollout-*-<uuid>.jsonl` under `<codex home>/sessions` or `<codex home>/archived_sessions`,"
            " following links as the CLI does and opening no file, in the home of the account that session runs with. The"
            " page sends only the agent, the id (a UUID) and the account, and the answer is only `exists`, `absent` or"
            " `unknown` (an account whose folder is gone, or a folder it cannot read).",
            text,
        )
        look = self.past.split("pub fn conversation_state(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("if !is_uuid(id) {", look)
        for banned in ("File::open", "read_to_string", "fs::read(", "last_part", "head("):
            self.assertNotIn(banned, look, banned)

    def test_the_commands_take_only_an_agent_folders_and_an_id(self) -> None:
        for cmd, params in (("conversation_state", "agent: String, id: String, account: Option<String>"),
                            ("codex_conversation", "shell: State<'_, Shell>, id: u32"),
                            ("claude_conversation", "shell: State<'_, Shell>, id: u32"),
                            ("session_shell_in_front", "shell: State<'_, Shell>, id: u32"),
                            ("drive_missing", "folder: String"),
                            ("session_reveal", "cwd: String"), ("session_open_terminal", "cwd: String"),
                            ("asks_badge", "window: tauri::Window, count: u32")):
            sig = re.search(rf"async fn {cmd}\((.*?)\) -> ", self.lib, re.S)
            self.assertIsNotNone(sig, cmd)
            self.assertEqual(sig.group(1).strip(), params, cmd)
        self.assertIn('matches!(agent, "claude" | "codex")', self.past)
        # the page asks for no list of past conversations (the + menu offers none to continue)
        page = (ROOT / "apps" / "omher" / "src" / "sessions" / "SessionsSection.tsx").read_text(encoding="utf-8")
        self.assertNotIn("pastChats", page)
        host = (ROOT / "apps" / "omher" / "src" / "sessions" / "host.ts").read_text(encoding="utf-8")
        self.assertNotIn("past_chats_list", host)
        # a TERMINALS Codex session's conversation is the rollout its own Codex holds open (rule 11): only a path in
        # the home, under sessions/YYYY/MM/DD/rollout-*-<uuid>.jsonl, and only its UUID; no file is opened
        rid = self.past.split("pub fn rollout_id(", 1)[1].split("\n}\n", 1)[0]
        for needle in ("let real = inside(root, path)?;", 'if top != "sessions" || !digits(y, 4) || !digits(m, 2) || !digits(d, 2) {',
                       'name.strip_prefix("rollout-")?.strip_suffix(".jsonl")?', "is_uuid(id)"):
            self.assertIn(needle, rid)
        for banned in ("File::open", "read_to_", "lines_in(", "head(", "last_part("):
            self.assertNotIn(banned, rid, banned)
        self.assertNotIn("codex_latest", self.lib)
        fg = (SHELL / "fg.rs").read_text(encoding="utf-8").split("#[cfg(test)]\nmod tests", 1)[0]
        own = fg.split("pub fn codex_conversation(fg: u32, home: &Path)", 1)[1].split("\n}\n", 1)[0]
        for needle in ('Probe::default().agent(pid) == Some("codex")', "if !is_codex(fg) {", ".filter(|p| is_codex(*p))",
                       "crate::past_chats::rollout_id(home, &p)", "tree.len() < TREE_MAX"):
            self.assertIn(needle, own)
        self.assertIn("const TREE_MAX: usize = 64;", fg)
        # the open files are listed, never opened: only proc_pidinfo / proc_pidfdinfo (macOS), /proc/<pid>/fd links (Linux)
        listing = fg.split("fn open_paths(", 1)[1]
        listing = listing[: listing.index("#[cfg(test)]")] if "#[cfg(test)]" in listing else listing
        for banned in ("File::open", "OpenOptions", "read_to_string(&", "fs::write", "Command::new"):
            self.assertNotIn(banned, listing, banned)
        self.assertIn("libc::PROC_PIDLISTFDS", listing)
        self.assertIn("PROC_PIDFDVNODEPATHINFO", listing)
        self.assertIn('std::fs::read_link(e.ok()?.path())', listing)
        self.assertIn("pub fn codex_conversation(_fg: u32, _home: &Path) -> Option<String> {\n    None\n}", fg)
        # a Shell row's Claude Code (rule 11): only a foreground Claude Code and the Claude Code under it, each read in
        # its own `<home>/sessions/<pid>.json`, not through a link, bounded, its own pid and a UUID; Windows: none
        own = fg.split("pub fn claude_conversation(fg: u32, home: &Path)", 1)[1].split("\n}\n", 1)[0]
        # the foreground process's own record first; only a wrapper's descendants after it, nearest first
        for needle in ('Probe::default().agent(pid) == Some("claude")', "if !is_claude(fg) {",
                       "if let Some(id) = claude_session_id(home, fg, start_secs(fg)) {", "tree.len() < TREE_MAX",
                       ".skip(1).filter(|p| is_claude(*p)).find_map(|p| claude_session_id(home, p, start_secs(p)))"):
            self.assertIn(needle, own)
        self.assertNotIn(".min()", own)
        rec = fg.split("pub fn claude_session_id(home: &Path, pid: u32, started: Option<i64>)", 1)[1].split("\n}\n", 1)[0]
        for needle in ('open_record(&home.join("sessions").join(format!("{pid}.json")))?',
                       "meta.len() > CLAUDE_RECORD_MAX", ".take(CLAUDE_RECORD_MAX)", '!= u64::from(pid)',
                       'k.as_str() != Some("interactive")', '"procStart"', "(recorded - started).abs() > 1",
                       "crate::sessions::is_uuid(id)"):
            self.assertIn(needle, rec)
        opener = fg.split("fn open_record(path: &Path)", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("libc::O_NOFOLLOW | libc::O_NONBLOCK", opener)
        for banned in ("Command::new", "fs::write", "OpenOptions", "remove_file"):
            self.assertNotIn(banned, rec, banned)
        self.assertIn("const CLAUDE_RECORD_MAX: u64 = 64 * 1024;", fg)
        self.assertIn("pub fn claude_conversation(_fg: u32, _home: &Path) -> Option<String> {\n    None\n}", fg)
        self.assertIn("Ok(sessions.claude_conversation(id, &user_home()?).filter(|c| sessions::is_uuid(c)))", self.lib)
        doc = _flat(DOC.read_text(encoding="utf-8"))
        self.assertIn("For a TERMINALS Codex session the shell also lists, when the page asks (`codex_conversation`, only the session id goes out), the open files of that foreground Codex process", doc)
        self.assertIn("only the UUID is kept, as the session's conversation for `codex resume` after a restart; no file is opened, and nothing else is shown, kept or sent; Windows does not do this.", doc)
        self.assertIn("a TERMINALS Codex session's conversation id comes from the rollout path its own Codex process holds open (rule 11)", doc)

    def test_the_system_terminal_runs_no_command_and_the_folder_is_no_shell_string(self) -> None:
        self.assertEqual(self.open.count("Command::new("), 1)
        launch = self.open.split("pub fn launchers(", 1)[1].split("\n}\n", 1)[0]
        for banned in ('"-e"', '"-x"', '"--command"', '"/k"', '"-c"', '"sh"', '"bash"', "osascript", "format!("):
            self.assertNotIn(banned, launch, banned)
        self.assertIn('vec!["/c".into(), "start".into(), "".into(), "cmd".into()]', launch)
        self.assertIn(".current_dir(&dir).stdin(Stdio::null())", self.open)
        # the folder must exist and be absolute before anything runs
        for fn in ("pub fn open_terminal(", "pub fn reveal("):
            body = self.open.split(fn, 1)[1]
            self.assertTrue(body.split("{\n", 1)[1].lstrip().startswith("let dir = folder(cwd)?;"), fn)
        folder = self.open.split("pub fn folder(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("!p.is_absolute()", folder)
        self.assertIn("real.is_dir()", folder)


class SshPeersOnlyOverTheOwnSsh(unittest.TestCase):
    """Rule 31: a Hermes on another computer is reached only through the person's own `ssh`, from one spawn site with a
    fixed argv and key login only, after Connect on the confirm card; the remote script writes only ~/.omher/peer."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.peers = (SHELL / "peers.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        cls.lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        cls.bridge = BRIDGE.read_text(encoding="utf-8")
        cls.doc = DOC.read_text(encoding="utf-8")
        cls.ui = ROOT / "apps" / "omher" / "src" / "peers"

    def test_windows_bootstrap_is_opt_in_and_fixed_on_both_connections(self) -> None:
        self.assertIn('pub enum Bootstrap {', self.peers)
        self.assertIn('include_str!("peer_windows.ps1")', self.peers)
        self.assertIn('include_bytes!("peer_windows.py")', self.peers)
        for name in ("peers_check", "peers_add", "remote_check", "remote_use"):
            sig = self.lib.split(f"async fn {name}(", 1)[1].split(") ->", 1)[0]
            self.assertIn("bootstrap: Option<peers::Bootstrap>", sig)
        self.assertIn("connect(&peer.host, peer.port, &s, peer.bootstrap)", self.peers)
        self.assertIn("up.bootstrap == bootstrap", self.peers)
        self.assertIn("(self.connect)(&mode.host, mode.port, mode.bootstrap)", (SHELL / "remote.rs").read_text(encoding="utf-8"))
        ps = (SHELL / "peer_windows.ps1").read_text(encoding="utf-8")
        self.assertNotIn("Invoke-Expression", ps)
        self.assertNotIn("OMHER_BRIDGE_TOKEN", ps)
        self.assertIn("len(b)==BOOT_SIZE and hashlib.sha256(b).hexdigest()=='BOOT_HASH'", ps)
        loader = (SHELL / "peer_windows.py").read_text(encoding="utf-8")
        self.assertIn('directory = Path.home() / ".omher" / "peer"', loader)
        self.assertIn("verified_bytes(path, size, digest)", loader)
        self.assertNotIn("runpy.run_path", loader)
        self.assertIn('compile(data, str(path), "exec")', loader)

    def test_one_ssh_spawn_site_with_the_fixed_options(self) -> None:
        self.assertEqual(self.peers.count("Command::new("), 1)
        self.assertIn('let mut cmd = Command::new("ssh");', self.peers)
        self.assertEqual(self.peers.count("spawn_ssh("), 2)  # the fn and its one call in connect_once
        self.assertIn("no_console_window(&mut cmd);", self.peers)
        opts = re.search(r"pub const SSH_OPTIONS: \[&str; 7\] = \[(.*?)\];", self.peers, re.S).group(1)
        self.assertEqual(re.findall(r'"([^"]+)"', opts),
                         ["BatchMode=yes", "ConnectTimeout=10", "ExitOnForwardFailure=yes", "ServerAliveInterval=5", "ServerAliveCountMax=3",
                          "ControlMaster=no", "ControlPath=none"])
        args = self.peers.split("pub fn ssh_args(", 1)[1].split("\n}\n", 1)[0]
        # only fixed words, numbers made here, the checked host and port, and the script as one quoted word
        self.assertEqual(re.findall(r'a\.push\("([^"]*)"', args), ["-o", "-T", "-L", "-p", "--"])
        self.assertIn('format!("127.0.0.1:{local_port}:127.0.0.1:{remote_port}")', args)
        self.assertIn('format!("sh -c {}", sh_quote(remote))', args)
        self.assertIn("a.push(host.into());", args)
        # the doc names the same argv
        self.assertIn("`-o BatchMode=yes -o ConnectTimeout=10 -o ExitOnForwardFailure=yes -o ServerAliveInterval=5 "
                      "-o ServerAliveCountMax=3 -o ControlMaster=no -o ControlPath=none -T -L 127.0.0.1:<local>:127.0.0.1:<remote> "
                      "[-p <port>] -- <host>`", self.doc)
        # the link never shares a connection, whatever the person's config says (measured with bench/ssh)
        self.assertIn("Only connection sharing is turned off for it (`ControlMaster=no`, `ControlPath=none`): the link neither"
                      " rides a master connection of the person's, whose `ControlPersist` would keep that connection and the"
                      " link's forward running after omher stopped the link, nor becomes one that their own `ssh` rides, whose"
                      " sessions would end with the link.", self.doc)

    def test_the_host_is_checked_and_no_command_comes_from_the_page(self) -> None:
        host = self.peers.split("pub fn valid_host(", 1)[1].split("\n}\n", 1)[0]
        # a leading `-` (an ssh option), a space or a shell character never passes: the first byte must be alphanumeric
        # (or `_` in the user part) and the rest only letters, digits, `.`, `_`, `-`
        self.assertIn("n[0].is_ascii_alphanumeric()", host)
        self.assertIn("b[0].is_ascii_alphanumeric() || b[0] == b'_'", host)
        self.assertIn("n.iter().all(|c| c.is_ascii_alphanumeric() || matches!(c, b'.' | b'-'))", host)
        self.assertIn("connect(host: &str, port: Option<u16>, script: &[u8], bootstrap: Bootstrap)", self.peers)
        self.assertIn("if !valid_host(host) || !valid_port(port)", self.peers.split("pub fn connect(", 1)[1].split("\n}\n", 1)[0])
        # the Tauri commands take a host, label, port, mode or id, never a command, argv or script
        for fn in ("peers_check", "peers_add", "peers_remove", "peers_retry", "peers_check_close"):
            sig = re.search(rf"async fn {fn}\((.*?)\) -> ", self.lib, re.S).group(1)
            params = [x.split(":", 1)[0].strip() for x in sig.split(",") if ":" in x]
            self.assertTrue(set(params) <= {"shell", "host", "port", "label", "check", "id", "mode", "bootstrap"}, (fn, params))
        # the remote script's only inputs are hex and numbers made here
        script = self.peers.split("pub fn remote_script(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("sha12: &str, size: usize, remote_port: u16)", script)

    def test_key_login_only_and_no_secret_is_kept(self) -> None:
        code = "\n".join(l for l in self.peers.splitlines() if not l.lstrip().startswith("//"))
        for banned in ("password", "passphrase", "SSH_ASKPASS", "sshpass", "IdentityFile", "-i ", "StrictHostKeyChecking=no"):
            self.assertNotIn(banned, code, banned)
        # the token reaches the remote bridge over stdin: the script is an ssh argument, so it holds no token
        script = self.peers.split("pub fn remote_script(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('echo OMHER_PEER_TOKEN\nexec "$py" "$f"', script)
        for banned in ("{token}", "OMHER_BRIDGE_TOKEN", "--token "):
            self.assertNotIn(banned, script)
        self.assertIn('os.environ.get("OMHER_BRIDGE_TOKEN", "")', self.bridge)

    def test_the_remote_writes_only_under_omher_peer(self) -> None:
        script = self.peers.split("pub fn remote_script(", 1)[1].split("\n}\n", 1)[0]
        discover = self.peers.split("pub const DISCOVER_PYTHON: &str = ", 1)[1].split('"#;', 1)[0]
        self.assertIn('d="$HOME/.omher/peer"', script)
        self.assertIn('f="$d/omher_bridge-{sha12}.py"', script)
        for text in (script, discover):
            # every write targets $t, $f or $d (all under ~/.omher/peer); the discovery only reads
            self.assertEqual(re.findall(r'(?<![<>2])>\s*"?(\$\w+)', text), ["$t"] if text is script else [])
        # the discovery reads Hermes' home and writes nothing: no redirect, mkdir, mv, cp, rm or tee
        for verb in ("mkdir", "mv ", "cp ", "rm ", "tee ", "touch "):
            self.assertNotIn(verb, discover, verb)
        self.assertIn('mkdir -p "$d"', script)
        self.assertIn('mv -f "$t" "$f"', script)
        self.assertIn("--exit-on-stdin-eof", script)

    def test_a_windows_peer_reads_its_launchers_per_bin_as_the_local_bridge(self) -> None:
        # rule 31: on a Windows peer the interpreter comes from `hermes.exe`'s shebang or `hermes.cmd`'s first command
        # word, the agent's bin before the user bin and each bin's `.exe` before its `.cmd`, as bridge.rs reads them
        discover = self.peers.split("pub const DISCOVER_PYTHON: &str = ", 1)[1].split('"#;', 1)[0]
        windows = discover.split("\nelse\n", 1)[1].split('  x="Scripts/python.exe"', 1)[0]
        self.assertIn('for b in "$h/hermes-agent/.hermes/bin" "$h/bin"; do', windows)
        self.assertLess(windows.index('l="$b/hermes.exe"'), windows.index('l="$b/hermes.cmd"'))
        self.assertEqual(re.findall(r"^  for (\w+) in ", windows, re.M), ["b"])  # one loop over bins, not one per launcher kind
        self.assertIn('bins.iter().flat_map(|bin| ["hermes.exe", "hermes.cmd"]', (SHELL / "bridge.rs").read_text(encoding="utf-8"))
        rule = self.doc.split("\n31. ", 1)[1].split("\n32. ", 1)[0]
        self.assertIn("`hermes.cmd` shim", rule)
        self.assertIn("each bin's `.exe` before its `.cmd`", rule)

    def test_the_ssh_config_is_read_only_at_two_sites_and_nothing_runs_for_it(self) -> None:
        rule = self.doc.split("\n31. ", 1)[1].split("\n32. ", 1)[0]
        self.assertIn("For the host field's suggestions and to refuse a second row for the same computer, the shell reads,"
                      " never writes, only `~/.ssh/config`, and only when it resolves to a regular file of at most 1 MB"
                      " (a pipe or device there is never opened for reading, so the read never blocks): it does not"
                      " follow `Include` or evaluate `Match`, it runs nothing for this (no `ssh -G` for the suggestions or"
                      " the duplicate check; rule 63 runs `ssh -G` only to check one host's config before a forward, and"
                      " rule 68 before a terminal row's `ssh`),"
                      " and the default user is `USER` (`USERNAME` on Windows).", rule)
        # the link takes the person's config for that host as any `ssh` does, its forwards included (said, not changed)
        self.assertIn("The person's own ssh config for that host applies to this `ssh` as to any, its `LocalForward`,"
                      " `RemoteForward` and `DynamicForward` included; omher neither reads nor clears them for the link.",
                      rule)
        # one helper reads it, for the suggestions (lib.rs) and the duplicate check (Peers::add); no other file under
        # ~/.ssh is named anywhere
        hosts = self.lib.split("async fn peers_hosts(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("peers::host_suggestions(&config, &tailscale)", hosts)
        self.assertIn("peers::read_ssh_config(&home)", hosts)
        add = self.peers.split("pub fn add(self: &Arc<Self>", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn("let config = read_ssh_config(&self.home);", add)
        self.assertEqual(self.lib.count("read_ssh_config("), 1)
        self.assertEqual(self.peers.count("read_ssh_config("), 2)  # the helper and its call in add
        self.assertEqual(self.lib.count('.join(".ssh")'), 0)
        self.assertEqual(self.peers.count('.join(".ssh")'), 1)
        helper = self.peers.split("pub fn read_ssh_config(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('let path = home.join(".ssh").join("config");', helper)
        # a regular file once links are resolved, checked again on the open handle, opened non-blocking, bounded
        self.assertIn("m.is_file() && m.len() <= SSH_CONFIG_MAX", helper)
        self.assertIn("if !regular(std::fs::metadata(&path)) {", helper)
        self.assertIn("if !regular(f.metadata()) {", helper)
        self.assertIn("open.custom_flags(libc::O_NONBLOCK);", helper)
        self.assertIn("f.take(SSH_CONFIG_MAX + 1)", helper)
        self.assertIn("const SSH_CONFIG_MAX: u64 = 1024 * 1024;", self.peers)
        self.assertNotIn("write", helper)
        # Include is not followed and Match not evaluated: the resolver answers unknown at either, the suggestions
        # read `Host` lines only
        target = self.peers.split("pub fn ssh_target(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('if key.eq_ignore_ascii_case("match") || key.eq_ignore_ascii_case("include") {\n            return None;', target)
        suggest = self.peers.split("pub fn ssh_config_hosts(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('if !key.eq_ignore_ascii_case("host") {', suggest)
        # nothing runs for it: `ssh` has one spawn site (the link) and `-G` is never an argument
        self.assertNotIn('"-G"', self.peers)
        self.assertNotIn('"-G"', self.lib)
        # the default user
        self.assertIn('let key = if cfg!(windows) { "USERNAME" } else { "USER" };', self.peers)
        self.assertEqual(self.peers.count("std::env::var("), 1)

    def test_only_connect_writes_the_peer_list(self) -> None:
        self.assertEqual(self.peers.count("write_peers(&self.home"), 2)  # add (Connect) and remove (Remove)
        add = self.peers.split("pub fn add(self: &Arc<Self>", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn("write_peers(&self.home", add)
        check = self.peers.split("pub fn check(", 1)[1].split("\n    }\n", 1)[0]
        self.assertNotIn("write_peers", check)
        card = (self.ui / "AttachCard.tsx").read_text(encoding="utf-8")
        self.assertEqual(card.count("getPeersHost().add("), 1)
        self.assertIn("const connect = async", card)
        chip = (self.ui / "PeerChip.tsx").read_text(encoding="utf-8")
        self.assertNotIn("getPeersHost", chip)  # the chip only opens the card

    def test_the_bridge_refuses_this_computers_ops_and_probes_read_only(self) -> None:
        refused = self.bridge.split("PEER_REFUSED = {", 1)[1].split("\n}\n", 1)[0]
        # rule 52: a peer bot's computer use would act on that computer's screen; rule 54: voice is for a bot here only;
        # rule 71: a bot's backup models are set on the computer it runs on, rule 123: and its waiting time; rule 73: its credential pool is read there;
        # rule 74: its Kanban items; rule 76: a bot is deleted there too; rule 75: its routes are read there; rule 78: and
        # changed there; rule 121: a login, code, key or password is entered on that computer; rule 124: and saved there; rule 126: its model keys too; rule 127: and its apps' keys
        self.assertEqual(re.findall(r'^    "([a-z._]+)":', refused, re.M),
                         ["folder.open", "folder.close", "folder.resume", "bots.restart", "computer.bot", "computer.toggle",
                          "voice.info", "voice.transcribe", "voice.speak",
                          "voice.live_status", "voice.live_session", "voice.lease", "voice.set_mode",
                          "voice.stt.start", "voice.stt.chunk", "voice.stt.stop", "voice.stt.cancel",
                          "voice.tts.start", "voice.tts.feed", "voice.tts.finish", "voice.tts.stop",
                          "fallback.get", "fallback.set", "clarify.limit", "clarify.limit_set", "accounts.pool",
                          "kanban.list", "kanban.show", "kanban.comment", "kanban.unblock", "bots.delete", "bots.routes",
                          "bots.routes_set", "secure.respond", "secure.hold", "logins.list", "logins.add", "logins.update", "logins.remove", "logins.used",
                          "managers.set", "managers.unlock", "managers.lock", "keys.models", "keys.model_set", "keys.model_remove",
                          "apps.keys", "apps.add", "apps.key_set", "genui.component"])
        forward = self.bridge.split("PEER_FORWARD = frozenset({", 1)[1].split("})", 1)[0]
        for op in ("folder.open", "folder.close", "folder.resume", "bots.restart", "accounts.list", "sessions.start", "usage.read"):
            self.assertNotIn(f'"{op}"', forward, op)
        probe = self.bridge.split("async def op_peers_probe(", 1)[1].split("\n    async def ", 1)[0]
        self.assertEqual(sorted(set(re.findall(r'call\("([a-z.]+)"', probe))), ["bots.list", "hello"])
        # the peer URL is the forwarded loopback port only
        self.assertIn(r'PEER_URL = re.compile(r"ws://127\.0\.0\.1:[0-9]{1,5}/\?token=[0-9a-f]{32}")', self.bridge)


class PersistentChatIsRule108(unittest.TestCase):
    def test_foreground_local_bot_chat_only(self) -> None:
        rule = DOC.read_text(encoding="utf-8").split("\n108. ", 1)[1].split("\n\n", 1)[0]
        for phrase in ("foreground local Bot Chat", "waiting ticket", "chat.persistent", "active native goal"):
            self.assertIn(phrase, rule)
        self.assertIn('"--local-desktop".into()', (SHELL / "bridge.rs").read_text(encoding="utf-8"))
        self.assertNotIn("--local-desktop", (SHELL / "peers.rs").read_text(encoding="utf-8"))
        self.assertIn('"chat.persistent": { send: "never"', (UI_SRC / "lib/remoteOps.ts").read_text(encoding="utf-8"))
        source, _, fns = _bridge_ast()
        self.assertEqual(source.count("prompt.submit"), 1)
        controller = ast.unparse(fns["op_chat_persistent"])
        for guard in ("self.local_desktop", "ws not in self.clients", "mode.owner is not ws", "conn.main_stored",
                      "conn.persistent_queued", "conn.prompts", "session.control.read", "mode.driver.take(live_child=bool(mode.children))",
                      "mode.ticket", "contract.parse(text, policy=policy)", "mode.driver.admitted()",
                      "self._submit_input(conn, conn.main_id"):
            self.assertIn(guard, controller)
        for forbidden in ("session.create", "session.resume", "self._spawn(", "subprocess", "approval.respond"):
            self.assertNotIn(forbidden, controller)
        self.assertIn("from omh.plugin_bundle.omh import persistent", ast.unparse(fns["persistent_contract"]))
        self.assertNotIn("contract.parse(", ast.unparse(fns["op_chat_send"]))


    def test_local_task_status_is_a_read_only_composer_request(self) -> None:
        rule = DOC.read_text(encoding="utf-8").split("\n110. ", 1)[1].split("\n\n", 1)[0]
        for phrase in ("/persistent status <task-id> [board]", "SQLite read-only mode",
                       "idempotency key and body digest", "profile", "checkpoint"):
            self.assertIn(phrase, rule)
        _, _, fns = _bridge_ast()
        call = ast.unparse(fns["op_chat_persistent"])
        branch = call.split("if action == 'task':", 1)[1].split("if not mode:", 1)[0]
        self.assertIn("asyncio.to_thread(task_status, profile, bot, objective, board_root=self.home)", branch)
        self.assertIn("profile != expected", branch)
        self.assertIn("epoch != conn.persistent_epoch", branch)
        self.assertIn("client is not conn.client", branch)
        for banned in ("_kanban_run", "create_persistent_task", "driver.command", "mode.view(", "mode.driver.take"):
            self.assertNotIn(banned, branch)
        self.assertLess(call.index("Unknown Persistent Mode action"), call.index("action, objective = parsed"))
        self.assertLess(call.index("action, objective = parsed"), call.index("if action == 'task':"))

    def test_only_an_explicit_local_command_can_prepare_one_kanban_task(self) -> None:
        rule = DOC.read_text(encoding="utf-8").split("\n109. ", 1)[1].split("\n\n", 1)[0]
        for phrase in ("/persistent background <objective>", "separate scratch workspace", "idempotency key",
                       "--body-file -", "gateway and dispatcher"):
            self.assertIn(phrase, rule)
        _, _, fns = _bridge_ast()
        call = ast.unparse(fns["op_chat_persistent"])
        self.assertIn("self._profile_bot(p)", call)
        self.assertIn("persistent_background.prepare, profile, bot, mode.stored, objective", call)
        self.assertIn("asyncio.to_thread(_persistent_board, self.home)", call)
        self.assertIn("self._kanban_run(bot, 'create', board=board, background=prepared)", call)
        self.assertLess(call.index("mode.revision != revision"), call.index("self._kanban_run("))
        self.assertNotIn("background", call.split("Unknown Persistent Mode action", 1)[0])
        run = ast.unparse(fns["_kanban_run"])
        self.assertIn("body=background[1]", run)
        self.assertIn("persistent_background.describe(out, code, profile=bot, board=board)", run)


class TailscalePeerSuggestionsIsRule107(unittest.TestCase):
    """Rule 107: host suggestions add online Tailscale peers from one read-only `tailscale status --json`, no shell,
    bounded, with the macOS app bundle path as the fallback, and the ssh config aliases alone on any failure."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.ts = (SHELL / "tailscale.rs").read_text(encoding="utf-8")
        cls.prod = cls.ts.split("#[cfg(test)]", 1)[0]
        cls.lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        cls.peers = (SHELL / "peers.rs").read_text(encoding="utf-8")
        cls.doc = DOC.read_text(encoding="utf-8")

    def test_one_fixed_readonly_command_and_its_bounds(self) -> None:
        self.assertEqual(self.prod.count("Command::new("), 1)
        self.assertIn('pub const ARGS: [&str; 2] = ["status", "--json"];', self.prod)
        self.assertIn('cmd.args(ARGS).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null());', self.prod)
        self.assertIn("pub const RUN_TIMEOUT: Duration = Duration::from_secs(3);", self.prod)
        self.assertIn("pub const OUT_MAX: u64 = 1024 * 1024;", self.prod)
        self.assertIn("pub const MAC_APP_CLI: &str = \"/Applications/Tailscale.app/Contents/MacOS/Tailscale\";", self.prod)
        for need in ("cmd.process_group(0);", "ProcessTree::adopt(&child)", "crate::bridge::no_console_window(&mut cmd);",
                     "crate::appimage::host_env(&mut cmd);", "crate::session_end::may_start()"):
            self.assertIn(need, self.prod, need)
        code = "\n".join(l for l in self.prod.splitlines() if not l.lstrip().startswith("//"))
        for banned in ("bash", "/bin/sh", "TcpStream", "reqwest", "std::fs::write", "fs::write", "--ssh", "tailscale up", "tailscale down"):
            self.assertNotIn(banned, code, banned)
        self.assertNotIn('Command::new("sh")', code)

    def test_only_online_macos_or_linux_peers_by_valid_magicdns_name(self) -> None:
        parse = self.ts.split("pub fn online_peer_hosts(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('peer.get("Online").and_then(|b| b.as_bool()) != Some(true)', parse)
        self.assertIn('os.eq_ignore_ascii_case("macos") || os.eq_ignore_ascii_case("linux")', parse)
        self.assertIn(".trim_end_matches('.').to_ascii_lowercase()", parse)
        self.assertIn("crate::peers::valid_host(&name)", parse)
        self.assertIn('peer.get("DNSName")', parse)
        self.assertIn("out.sort();", parse)

    def test_suggestions_keep_ssh_aliases_first_and_skip_duplicates(self) -> None:
        sugg = self.peers.split("pub fn host_suggestions(", 1)[1].split("\n}\n", 1)[0]
        for_for = self.peers.split("pub fn host_suggestions_for(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("host_suggestions_for(config, tailscale_peers, &local_user())", sugg)
        self.assertIn("same_target(config, user, (alias, None), (name, None))", for_for)
        self.assertIn("let mut out = ssh_config_hosts(config);", for_for)
        self.assertIn("!valid_host(name)", for_for)
        hosts = self.lib.split("async fn peers_hosts(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("tailscale::status_json()", hosts)
        self.assertIn("tailscale::online_peer_hosts(&text)", hosts)
        self.assertIn("peers::host_suggestions(&config, &tailscale)", hosts)
        # the page still gets strings only: the candidates carry no address or port from Tailscale
        gate = (UI_SRC / "app" / "BridgeGate.tsx").read_text(encoding="utf-8")
        self.assertIn('hosts: () => invoke<string[]>("peers_hosts"),', gate)
        rule = self.doc.split("\n107. ", 1)[1].split("\n\n", 1)[0]
        for sentence in ("one read-only `tailscale status --json`", "stopped together with everything it started after 3 seconds",
                         "read up to 1 MB", "the list is the ssh config aliases alone, as before"):
            self.assertIn(sentence, rule)


class GoalThroughHermesOwnControls(unittest.TestCase):
    """Rule 46: a typed `/goal` goes through Hermes' own `slash.exec` and its handed-back turn through the one
    `prompt.submit` call site; Stop pauses only an `active` goal, through Hermes' own `session.control` `goal.pause`,
    before the interrupt, and the bridge never resumes, clears or sets a goal itself."""

    def _fn(self, src: str, tree: ast.AST, name: str) -> str:
        fn = [f for f in ast.walk(tree) if isinstance(f, ast.AsyncFunctionDef) and f.name == name][0]
        return ast.get_source_segment(src, fn) or ""

    def test_goal_and_stop_use_only_hermes_own_controls(self) -> None:
        src, tree, _ = _bridge_ast()
        goal = self._fn(src, tree, "_goal_command")
        self.assertEqual(re.findall(r'_call\(conn, "([a-z._]+)"', goal), ["slash.exec"])
        self.assertNotIn("prompt.submit", goal)
        pause = self._fn(src, tree, "_pause_goal")
        self.assertEqual(re.findall(r'_call\(conn, "([a-z._]+)"', pause), ["session.control.read", "session.control"])
        self.assertIn('goal.get("status") != "active"', pause)
        self.assertEqual(re.findall(r'action="([a-z.]+)"', src), ["goal.pause"])
        for verb in ("goal.resume", "goal.clear", "goal resume", "goal clear"):
            self.assertNotIn(verb, src, verb)
        stop = self._fn(src, tree, "op_chat_interrupt")
        self.assertLess(stop.index("self._pause_goal("), stop.index('"session.interrupt"'))
        self.assertEqual(src.count('"slash.exec"'), 1)


class MidTurnCommands(unittest.TestCase):
    """Rule 48: `/usage` and `/status` typed during a turn run through rule 46's one `slash.exec` call site
    (`chat.command`, which takes only those names), their answer as `command.output`; nothing else runs mid-turn."""

    def _fn(self, src: str, tree: ast.AST, name: str) -> str:
        fn = [f for f in ast.walk(tree) if isinstance(f, ast.AsyncFunctionDef) and f.name == name][0]
        return ast.get_source_segment(src, fn) or ""

    def test_chat_command_takes_only_the_read_commands_and_reuses_the_one_slash_exec(self) -> None:
        src, tree, _ = _bridge_ast()
        op = self._fn(src, tree, "op_chat_command")
        self.assertIn('RUN_NOW_COMMANDS = frozenset({"usage", "status"})', src)
        self.assertIn("not in RUN_NOW_COMMANDS", op)
        self.assertIn("self._goal_command(", op)
        self.assertEqual(re.findall(r'_call\(conn, "([a-z._]+)"', op), [])  # its one Hermes call is _goal_command's
        self.assertEqual(src.count('"slash.exec"'), 1)
        note = self._fn(src, tree, "_command_note")
        self.assertIn('"command.output"', note)

    def test_the_page_runs_at_once_only_usage_status_and_a_bare_model(self) -> None:
        store = (ROOT / "apps" / "omher" / "src" / "state" / "store.ts").read_text(encoding="utf-8")
        self.assertIn("const RUN_NOW = /^\\/(usage|status|model)(?=\\s|$)(.*)$/is;", store)
        self.assertEqual(store.count('bridge.request("chat.command"'), 1)

    def test_deferred_model_outcomes_are_reports_only(self) -> None:
        self.assertIn("Only a matching `session.updated` for that chat's latest queued target produces a `model.outcome`",
                      DOC.read_text(encoding="utf-8"))
        src, tree, _ = _bridge_ast()
        self.assertIn('"status": "deferred"', self._fn(src, tree, "op_set_model"))
        outcome = self._fn(src, tree, "_model_updated")
        self.assertIn('self._chat_emit(conn, chat, "model.outcome"', outcome)
        self.assertIn('p.get("session_id")', outcome)
        self.assertIn("target.pending_model", outcome)
        for forbidden in ('"confirm"', "session.mutate", "self._call(", "op_set_model("):
            self.assertNotIn(forbidden, outcome)

    def test_restore_default_only_resets_the_two_session_picks(self) -> None:
        self.assertIn("Restore Default uses that same `chat.set_model`", DOC.read_text(encoding="utf-8"))
        src, tree, _ = _bridge_ast()
        restore = self._fn(src, tree, "restore_defaults")
        self.assertIn('(("model", {"model": "reset"}), ("reasoning", {"effort": None}))', restore)
        self.assertEqual(set(re.findall(r'_call\(conn, "([a-z._]+)"', restore)), {"session.resume", "session.mutate"})

    def test_a_threads_model_pick_reaches_that_thread_alone(self) -> None:
        doc = DOC.read_text(encoding="utf-8")
        self.assertIn(
            "A thread's model picker is its own, in that thread's composer: its `chat.set_model` names the thread as "
            "`session`, which the bridge takes only for a chat of rule 3, and changes the model or reasoning level of "
            "that one session through Hermes' own `session.mutate` (`model`, `reasoning`); the bot's main chat, its "
            "other threads and its `config.yaml` are not touched.",
            doc)
        self.assertIn("At creation only, an omher thread takes the model and provider together from the same bot's "
                      "main `Bot Chat`", doc)
        src, tree, _ = _bridge_ast()
        route = self._fn(src, tree, "_thread_start_route")
        self.assertIn('self._read_call(conn, "session.info", session_id=conn.main_id)', route)
        self.assertIn("self._ensure_main(conn, existing_only=True)", route)
        self.assertIn('return {"model": model, "provider": provider}', route)
        self.assertNotIn("session.mutate", route)
        entry = self._fn(src, tree, "op_thread_create")
        self.assertIn("async with conn.thread_create_lock:", entry)
        create = self._fn(src, tree, "_create_thread")
        self.assertIn("await self._thread_start_route(conn)", create)
        self.assertIn('"follow_profile_config": True', create)
        self.assertNotIn("op_set_model", create)
        ui = ROOT / "apps" / "omher" / "src"
        store = (ui / "state" / "store.ts").read_text(encoding="utf-8")
        # the page's two call sites: the main chat's (no session) and one thread's (that thread as session)
        self.assertIn('bridge.request("chat.set_model", { bot, ...change })', store)
        self.assertIn('bridge.request("chat.set_model", { bot, session: thread, ...change })', store)
        # a thread's pick lands on that thread's chat only: never the bot's row or the main chat's picker state
        case = store[store.index('case "thread.model":'):]
        case = case[: case.index("case ", 10)]
        self.assertIn("touchChat(state, threadKey(a.bot, a.thread)", case)
        self.assertNotIn("bots:", case)
        self.assertNotIn("models:", case)
        thread = (ui / "threads" / "ThreadChat.tsx").read_text(encoding="utf-8")
        self.assertIn("<Picker key={thread} bot={bot} chat={chat} thread={thread} />", thread)
        # the bridge: one target rule for every chat op, and the only Hermes calls of the op are resume and mutate
        src, tree, _ = _bridge_ast()
        op = self._fn(src, tree, "op_set_model")
        self.assertIn("main, _chat = await self._target(conn, p)", op)
        self.assertEqual(set(re.findall(r'_call\(conn, "([a-z._]+)"', op)), {"session.resume", "session.mutate"})
        self.assertEqual(set(re.findall(r'operation="([a-z]+)"', op)), {"model"})
        self.assertIn('await mutate("reasoning", {"effort": reasoning})', op)


class BotThreads(unittest.TestCase):
    """Rules 3, 11 and 32 for bot threads: a thread is removed by interrupt + Hermes' own archive, never a
    delete; the SESSIONS entry is back as TERMINALS (terminal sessions only, no chat mode); the terminal panel's and the
    Shell row's only program is the person's login shell."""

    APP = ROOT / "apps" / "omher"

    def test_thread_remove_archives_and_never_deletes(self) -> None:
        src, tree, _ = _bridge_ast()
        op = [f for f in ast.walk(tree) if isinstance(f, ast.AsyncFunctionDef) and f.name == "op_thread_remove"][0]
        body = ast.get_source_segment(src, op) or ""
        self.assertIn('"archive"', body)
        self.assertIn("archived=True", body)
        self.assertLess(body.index('"session.interrupt"'), body.index('"archive"'))
        self.assertNotIn("session.delete", src)
        for word in ("delete", "unlink", "rmtree"):
            self.assertNotIn(word, body.replace("never a delete", ""), word)
        # the one archive path: session.mutate's `archive` (or rename), else the older gateway's own verb, and nothing else
        meta = [f for f in ast.walk(tree) if isinstance(f, ast.AsyncFunctionDef) and f.name == "_set_meta"][0]
        helper = ast.get_source_segment(src, meta) or ""
        self.assertIn('"session.mutate"', helper)
        self.assertIn('{"rename": "session.title", "archive": "session.archive"}[operation]', helper)
        for word in ("delete", "reset", "rewind", "unlink", "rmtree"):
            self.assertNotIn(word, helper, word)
        operations = set(re.findall(r'await self\._set_meta\(conn, [^,]+, "(\w+)"', src))
        self.assertEqual(operations, {"rename", "archive"})

    def test_sessions_entry_is_terminals_only(self) -> None:
        entry = (self.APP / "src" / "sessions" / "entry.ts").read_text(encoding="utf-8")
        self.assertIn("export const SESSIONS_ENTRY = true;", entry)
        section = (self.APP / "src" / "sessions" / "SessionsSection.tsx").read_text(encoding="utf-8")
        # the + menu starts terminals only (startTerminal), offers only agents with a terminal view, and never a draft
        # chat; the list shows terminal sessions only
        self.assertIn("getSessions().startTerminal(id, at || undefined);", section)
        self.assertIn("terminalAgents(ss.agents, ss.recent)", section)
        self.assertNotIn("getSessions().draft(", section)
        self.assertNotIn("session-way", section)
        self.assertIn("ss.list.filter((r) => isTerminalRec(ss.agents, r))", section)
        sessions = (self.APP / "src" / "sessions" / "sessions.ts").read_text(encoding="utf-8")
        start = sessions.split("const startTerminal = ", 1)[1].split("\n  };\n", 1)[0]
        self.assertIn('view: "terminal"', start)
        self.assertNotIn("startAgentChat", start)
        self.assertNotIn("startFolderChat", start)
        # the Shell row goes through the bottom panel's login-shell command: a folder, a size and at most a shell id
        # from the shell's own list, never a program, path or argument
        self.assertIn("await getShellHost().start(r.cwd || null, cols, rows, onData, onExit, rec(id)?.shell, link, prog)", sessions)
        lib = (self.APP / "src-tauri" / "src" / "lib.rs").read_text(encoding="utf-8")
        self.assertIn("shell_id: Option<String>,", lib)
        # rule 55: the Shell row starts through the resumable start, which adds the Program Resume key (`pr`) and rule
        # 67's shell integration switch only
        self.assertIn("sessions.start_shell_resumable(cwd.as_deref(), shell_id.as_deref(), link.as_deref(), pr, integrate == Some(true), &home, cols, rows,", lib)
        # rule 55: the record key is a checked link id or a checked bottom-panel `panel-<n>`, never other text; the
        # panel key gives the shell no variable (only `link` reaches `terminal_env`)
        self.assertIn("program_resume::resume_key(link.as_deref(), panel.as_deref())", lib)
        self.assertIn("term_link::is_link_id(k) || program_resume::is_panel_key(k)", lib)
        pr = (self.APP / "src-tauri" / "src" / "program_resume.rs").read_text(encoding="utf-8")
        self.assertIn('key.strip_prefix("panel-").is_some_and(|d| (1..=9).contains(&d.len()) && !d.starts_with(\'0\') && d.bytes().all(|b| b.is_ascii_digit()))', pr)
        # a gh sign-in tab never asks; a panel shell asks only with the setting on
        terms = (self.APP / "src" / "terminal" / "terms.ts").read_text(encoding="utf-8")
        self.assertIn("const { cols, rows } = p.term;", terms)
        self.assertIn("gh ? host.startGhLogin(gh.host, cols, rows, onData, onExit) : host.start(want, cols, rows,", terms)
        self.assertIn("const prog = readTermSettings().programResume ? restored : undefined;", terms)
        rs = (self.APP / "src-tauri" / "src" / "sessions.rs").read_text(encoding="utf-8")
        self.assertIn("pub fn shells_available<E, X>(env: &E, etc_shells: &str, is_program: X, os: Os) -> Vec<ShellEntry>", rs)
        self.assertIn("#[serde(skip)]\n    pub args: Vec<&'static str>,", rs)
        self.assertIn("let (argv, missing) = shell_argv_for(shell, &host_env, &etc_shells, is_program_file, Os::current())?;", rs)
        # a saved chat-mode session restarts nothing (restore's per-row work is putBack, rule 36's answer uses it too)
        restore = sessions.split("const putBack = ", 1)[1].split("\n  };\n", 1)[0]
        self.assertIn("const auto = !terminalOnly &&", restore)

    def test_terminal_panel_runs_only_the_login_shell(self) -> None:
        rs = (self.APP / "src-tauri" / "src" / "sessions.rs").read_text(encoding="utf-8")
        self.assertIn('return Ok(vec![OsString::from(sh), OsString::from("-l")]);', rs)
        self.assertIn('std::fs::read_to_string("/etc/shells")', rs)
        lib = (self.APP / "src-tauri" / "src" / "lib.rs").read_text(encoding="utf-8")
        self.assertIn("async fn shell_start(", lib)


class TasksReadOnly(unittest.TestCase):
    """Rule 33: Tasks runs only `gh` / `glab` reads from tasks.rs, with a fixed argv the page cannot extend, no token,
    and the Linear source reads only the MCP server's name from the bot's config."""

    def setUp(self) -> None:
        text = (SHELL / "tasks.rs").read_text(encoding="utf-8")
        self.prod = text.split("#[cfg(test)]\nmod tests", 1)[0]
        self.lib = (SHELL / "lib.rs").read_text(encoding="utf-8")

    def test_one_spawn_with_no_shell_and_a_timeout(self) -> None:
        self.assertEqual(self.prod.count("Command::new("), 1)
        self.assertIn("Command::new(exe)", self.prod)
        self.assertIn(".stdin(Stdio::null())", self.prod)
        self.assertIn("pub const TIMEOUT: Duration = Duration::from_secs(20);", self.prod)
        self.assertIn("pub const KEEP: Duration = Duration::from_secs(60);", self.prod)
        for shell in ('"sh"', '"bash"', '"-c"', '"cmd"', '"/c"', "powershell"):
            self.assertNotIn(shell, self.prod, shell)
        # the programs are the two CLIs, named in one place
        self.assertIn('Source::Github => "gh",', self.prod)
        self.assertIn('Source::Gitlab => "glab",', self.prod)

    def test_every_verb_is_a_read_and_no_token_is_read(self) -> None:
        verbs = set(re.findall(r's\("(list|view|create|close|edit|comment|merge|delete|reopen|review|api)"\)', self.prod))
        self.assertEqual(verbs, {"list", "view"})
        self.assertIn('vec!["auth".into(), "status".into()]', self.prod)
        # auth status: its exit code only (its output is never piped: `keep` false sends it to Stdio::null())
        self.assertIn("matches!(run(&exe, &auth_argv(source), false), Ok(Ran { code: Some(0), .. }))", self.prod)
        self.assertIn("let out = || if keep { Stdio::piped() } else { Stdio::null() };", self.prod)
        self.assertEqual(self.prod.count("run(&exe, "), 2)
        self.assertIn("let ran = run(&exe, &argv, true)?;", self.prod)
        for word in ("GH_TOKEN", "GITHUB_TOKEN", "GITLAB_TOKEN", "hosts.yml", "keyring", "auth token", '"token"', "--web", "Authorization"):
            self.assertNotIn(word, self.prod, word)

    def test_the_page_sends_only_words_and_numbers(self) -> None:
        for cmd, want in (("tasks_status", "source: String, fresh: Option<bool>"),
                          ("tasks_list", "source: String, repo: String, kind: String, filter: String, page: u32, account: Option<String>,"),
                          ("tasks_view", "source: String, repo: String, kind: String, number: u64, account: Option<String>,"),
                          ("tasks_remote", "cwd: String"),
                          ("gh_accounts", "fresh: Option<bool>"),
                          ("tasks_me", "account: String, section: String, page: u32, fresh: Option<bool>"),
                          ("gh_login_start", "host: Option<String>, cols: u16, rows: u16,")):
            sig = self.lib[self.lib.index(f"async fn {cmd}("):]
            sig = _flat(sig[: sig.index(") ->")])
            self.assertIn(want, sig, cmd)
            self.assertNotRegex(sig, r"\b(argv|args|program|command|token)\b", cmd)
        # the repository is checked before any argv is built
        self.assertIn("let repo = check_repo(source, repo)?;", self.prod.split("pub fn list_argv", 1)[1].split("\n}\n", 1)[0])
        self.assertIn("let repo = check_repo(source, repo)?;", self.prod.split("pub fn view_argv", 1)[1].split("\n}\n", 1)[0])

    def test_linear_reads_only_the_server_names(self) -> None:
        src = (ROOT / "apps" / "omher" / "bridge" / "omher_bridge.py").read_text(encoding="utf-8")
        fn = src.split("def read_linear_mcp(", 1)[1].split("\ndef ", 1)[0]
        self.assertEqual(fn.split('"""', 2)[2].strip(), 'return linear_server(mcp_server_names(profile_dir / "config.yaml"))')
        # the config never goes through the shared YAML cache; the event reader keeps only names and `enabled`
        names = src.split("def mcp_server_names(", 1)[1].split("\ndef ", 1)[0]
        for word in ("_load_yaml", "_YAML_CACHE", "yaml.load(", "safe_load", "compose", "read_text"):
            self.assertNotIn(word, names, word)
        self.assertIn("events, yaml = _yaml_events(f)", names)
        # its events come from a parser of the library Hermes reads YAML with, never from a loader
        events = src.split("def _yaml_events(", 1)[1].split("\ndef ", 1)[0]
        for word in ("_load_yaml", "_YAML_CACHE", "load(", "safe_load", "compose", "read_text"):
            self.assertNotIn(word, events, word)
        self.assertIn("yaml.parse(stream, Loader=loader)", events)
        self.assertIn('YAML(typ="safe", pure=True).parse(stream)', events)
        # the keys it keeps: `mcp_servers`, then of each server only the *keys* asked for (`enabled`; the Apps page of
        # rule 41 also the legacy `disabled`), each turned into True, False or "?" by mcp_switch as Hermes reads it
        # (`oauth` and its `flow` only when the caller asks for `oauth.flow`: the Apps page, never the Linear source)
        self.assertEqual(sorted(set(re.findall(r'== "([a-z_]+)"', names))), ["auth", "flow", "headers", "mcp_servers", "oauth"])
        # `auth` (the Apps page only): the word `oauth` or "?", never the value itself
        self.assertIn('got = "oauth" if isinstance(ev, yaml.ScalarEvent) and ev.value == "oauth" else "?"', names)
        self.assertIn('got = mcp_switch(ev.value, ev.implicit[0], ruamel) if isinstance(ev, yaml.ScalarEvent) else "?"', names)
        switch = src.split("def mcp_switch(", 1)[1].split("\ndef ", 1)[0]
        for word in ("open(", "read", "log.", "_YAML_CACHE", "write"):
            self.assertNotIn(word, switch.split('"""', 2)[2], word)
        self.assertIn('keys: tuple[str, ...] = ("enabled",)', names)
        self.assertIn('top[1] = ev.value if ev.value in keys or (ev.value == "oauth" and "oauth.flow" in keys) else None', names)
        # under `oauth` only its `flow` is kept, and only as one of Hermes' two words or "?"
        self.assertIn('top[1] = "oauth.flow" if ev.value == "flow" else None', names)
        self.assertIn('out[stack[1][1]]["oauth.flow"] = flow if flow in ("browser", "device") else "?"', names)
        self.assertIn('MCP_KEYS = ("enabled", "disabled", "auth", "oauth.flow", "url", "headers")', src)
        # `url` and `headers` (the Apps page only): that a server has one, never what it says
        self.assertIn('elif top[1] != "auth":\n                            got = True', names)
        self.assertIn('mcp_server_names(profile_dir / "config.yaml", MCP_KEYS)', src)
        body = src.split("def linear_server(", 1)[1].split("\ndef ", 1)[0].split('"""', 2)[2]
        # the keys, then of the Linear-named server only its `enabled`: no url, no values(), no items()
        self.assertIn("for name in servers.keys():", body)
        self.assertIn('if isinstance(name, str) and "linear" in name.lower():', body)
        self.assertEqual(re.findall(r'\.get\("([a-z_]+)"', body), ["enabled"])
        for word in ('"url"', '"headers"', '"env"', '"auth"', '"token"', ".values(", ".items(", "open(", "subprocess", "write"):
            self.assertNotIn(word, body, word)
        self.assertIn('return {"configured": on, "server": name[:64]}', body)
        self.assertIn('"tasks.linear": self.op_tasks_linear', src)
        # rule 33: the Linear path sends, logs, stores and shows nothing else; the op only looks the bot up and returns
        op = src.split("async def op_tasks_linear(", 1)[1].split("\n    async def ", 1)[0].split('"""', 2)[2]
        self.assertEqual([l.strip() for l in op.strip().splitlines()],
                         ['bot = self._bot(p.get("bot"))', 'return await asyncio.to_thread(read_linear_mcp, bot["path"])'])
        for part in (fn, names, body):
            for word in ("log.", "print(", "_YAML_CACHE", "emit(", "send(", "write", "global "):
                self.assertNotIn(word, part, word)

    def test_one_masker_for_task_text(self) -> None:
        self.assertIn('const SECRETS: &str = include_str!("../../src/lib/secrets.json");', self.prod)
        self.assertIn("mask_secrets(&t)", self.prod.split("fn text(", 1)[1].split("\n}\n", 1)[0])
        self.assertIn("one_line(mask_secrets(line), 200)", self.prod.split("pub fn error_line(", 1)[1].split("\n}\n", 1)[0])
        host = (UI_SRC / "tasks" / "host.ts").read_text(encoding="utf-8")
        self.assertIn('import { maskSecrets } from "../lib/secrets";', host)
        self.assertIn("new MaskingTaskHost(inTauri() ? new TauriTaskHost() : new MockTaskHost())", host)
        msg = (UI_SRC / "tasks" / "message.ts").read_text(encoding="utf-8")
        self.assertIn("maskSecrets(d.body)", msg)
        self.assertIn("maskSecrets(item.title)", msg)
        self.assertIn('import spec from "./secrets.json";', (UI_SRC / "lib" / "secrets.ts").read_text(encoding="utf-8"))

    def test_the_page_starts_threads_only_through_thread_create_and_chat_send(self) -> None:
        page = (UI_SRC / "tasks" / "TasksPage.tsx").read_text(encoding="utf-8")
        self.assertNotIn("invoke(", page)
        self.assertNotIn("bridge.request", page)
        store = (UI_SRC / "state" / "store.ts").read_text(encoding="utf-8")
        start = store.split("async startTaskThread(", 1)[1].split("\n    },\n", 1)[0]
        # the task's thread starts through the store's one createThread (the + press's), without a project id it uses thread.create
        self.assertEqual(re.findall(r'(threadReq|bridge\.request)\("([a-z.]+)"', start), [])
        self.assertIn("const thread = await createThread(bot, title);", start)
        self.assertIn("await actions.threadSend(bot, thread, text);", start)
        create = store.split("const createThread = async (", 1)[1].split("\n  };\n", 1)[0]
        self.assertEqual(re.findall(r'(threadReq|bridge\.request)\("([a-z.]+)"', create), [
            ("threadReq", "thread.create"), ("threadReq", "thread.project")])
        self.assertIn('projectId === undefined\n        ? await threadReq("thread.create", reqParams)', create)
        host = (UI_SRC / "tasks" / "host.ts").read_text(encoding="utf-8")
        self.assertEqual(sorted(set(re.findall(r'invoke<[^>]+>\("([a-z_]+)"', host))), ["gh_accounts", "gh_dash", "tasks_list", "tasks_me", "tasks_remote", "tasks_status", "tasks_view"])


class GithubDashboardReadOnly(unittest.TestCase):
    """Rule 51: Tasks › GitHub reads pinned repositories through rule 33's runner as a chosen account, with six fixed
    read argv the page cannot extend; the page sends only an account id and a repository."""

    RULE_51 = (
        "51. Tasks › GitHub (the GitHub dashboard: the sidebar's GitHub row, shown once a github.com account is chosen in"
        " Settings › Accounts, and the Tasks page's third scope) shows, read-only,",
        "The desktop shell (`gh_dash.rs`) reads them as a chosen github.com account (the one whose login owns the"
        " repository, else the first) through rule 33's `Me::run_as`:",
        "The only argv it adds are `pr list --repo <owner>/<repo> --state open --json <fixed fields> --limit 50`, the same"
        " with `--search review-requested:@me --json number`, `run list --repo <owner>/<repo> --json <fixed fields> --limit"
        " 15`, `release list --repo <owner>/<repo> --exclude-drafts --json <fixed fields> --limit 5`, `api graphql -f"
        " query=<one fixed query> -f owner=<owner> -f name=<repo>`",
        "and `api repos/<owner>/<repo>/compare/<tag>...<branch> --jq .ahead_by`, a GET whose tag comes from the release"
        " list and whose branch comes from that query, each checked",
        "The page sends only a chosen account id and a repository, checked as rule 33 checks them;",
        "omher never comments, reviews, merges, closes, edits, re-runs or cancels anything on GitHub from it.",
    )

    def setUp(self) -> None:
        text = (SHELL / "gh_dash.rs").read_text(encoding="utf-8")
        self.prod = text.split("#[cfg(test)]\nmod tests", 1)[0]
        self.code = "\n".join(l for l in self.prod.splitlines() if not l.lstrip().startswith("//"))
        self.lib = (SHELL / "lib.rs").read_text(encoding="utf-8")

    def test_the_rule_is_stated(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for sentence in self.RULE_51:
            self.assertIn(_flat(sentence), text)

    def test_no_spawn_of_its_own_only_the_accounts_runner(self) -> None:
        # the four reads beside the pull request list run on scoped threads; no process is started here
        self.assertEqual(re.findall(r"(\w+)\.spawn\(", self.code), ["sc"] * 4)
        for bad in ("Command::new", "process::", "run_full(", "run_env(", "/bin/sh", '"-c"', "std::fs::", "File::", "OpenOptions", "println!", "eprintln!", "dbg!"):
            self.assertNotIn(bad, self.code, bad)
        # every read goes through gh_me.rs's Me::run_as (the chosen account, its token in that one child, cached)
        self.assertEqual(len(re.findall(r"\brun_as\(", self.code)), 2)
        self.assertIn("let ask = |argv: Result<Vec<String>, String>| argv.map_err(other).and_then(|a| me.run_as(id, a, fresh));", self.code)
        self.assertIn("repo_account_ok(id).map_err(other)?;", self.code)
        self.assertIn("let repo = check_repo(Source::Github, repo).map_err(other)?;", self.code)

    def test_six_fixed_read_argv(self) -> None:
        verbs = re.findall(r'vec!\[s\("([a-z]+)"\), (?:s\("([a-z]+)"\)|format!)', self.code)
        self.assertEqual(sorted(verbs), [("api", ""), ("api", "graphql"), ("pr", "list"), ("pr", "list"), ("release", "list"), ("run", "list")])
        for bad in ("create", "close", "edit", "comment", "merge", "delete", "review", "rerun", "cancel", "watch", "upload", "download", "-X", "--method", "--input", "-F", "--field", "--raw-field", "mutation"):
            self.assertNotIn(f'"{bad}"', self.code, bad)
        self.assertNotIn("mutation", self.code)
        self.assertIn('pub const REPO_QUERY: &str = "query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) {', self.prod)
        # the compare read is a GET: no field (`-f` turns `gh api` into a POST), its tag and branch checked first
        compare = self.prod.split("pub fn compare_argv(", 1)[1].split("\n}\n", 1)[0]
        self.assertNotIn('"-f"', compare)
        self.assertIn("if !ref_ok(tag) || !ref_ok(branch) {", compare)
        self.assertIn('Ok(vec![s("api"), format!("repos/{repo}/compare/{tag}...{branch}"), s("--jq"), s(".ahead_by")])', compare)
        # every repository argv checks the repository before it is built
        for fn in ("prs_argv", "asked_argv", "runs_argv", "releases_argv", "repo_argv", "compare_argv"):
            body = self.prod.split(f"pub fn {fn}(", 1)[1].split("\n}\n", 1)[0]
            self.assertIn("let repo = check_repo(Source::Github, repo)?;", body, fn)

    def test_the_page_sends_only_an_account_and_a_repository(self) -> None:
        sig = self.lib[self.lib.index("async fn gh_dash("):]
        sig = _flat(sig[: sig.index(") ->")])
        self.assertIn("account: String, repo: String, fresh: Option<bool>", sig)
        self.assertNotRegex(sig, r"\b(argv|args|program|command|token|query|tag|branch)\b")
        view = (UI_SRC / "tasks" / "DashView.tsx").read_text(encoding="utf-8")
        dash = (UI_SRC / "tasks" / "dash.ts").read_text(encoding="utf-8")
        for src in (view, dash):
            self.assertNotIn("invoke(", src)
            self.assertNotIn("bridge.request", src)
        self.assertIn('invoke<DashRepo>("gh_dash", { account, repo, fresh })', (UI_SRC / "tasks" / "host.ts").read_text(encoding="utf-8"))


class HandToBotAddsNoRead(unittest.TestCase):
    """Rule 10 (and 33's thread start): "Hand to <bot>" reads only the bot's Worktrees list and one `panel.diff` of a
    worktree in it, starts its thread through the store's one `startTaskThread`, and writes nothing to a terminal."""

    def setUp(self) -> None:
        self.card = (UI_SRC / "handover" / "HandoverCard.tsx").read_text(encoding="utf-8")
        self.msg = (UI_SRC / "handover" / "message.ts").read_text(encoding="utf-8")

    def test_reads_only_the_worktree_list_and_one_diff(self) -> None:
        for src in (self.card, self.msg):
            for bad in ("invoke(", "bridge.request", "@tauri-apps"):
                self.assertNotIn(bad, src, bad)
        self.assertEqual(re.findall(r"actions\.(\w+)\(", self.card), ["panelDiff"])
        self.assertIn("loadTrees(reader)", self.card)
        trees = (UI_SRC / "elsewhere" / "trees.ts").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"actions\.(\w+)\(", trees), ["panelWorktrees"])

    def test_starts_the_thread_like_start_in_thread_and_types_nothing(self) -> None:
        self.assertEqual(re.findall(r"\bs\.(\w+)\(", self.card), ["startTaskThread"])
        for bad in ("getSessions", "typeAllowed", "sendText", "shell_start", ".write("):
            self.assertNotIn(bad, self.card, bad)
        # the session's own folder, never the one its shell reports through OSC 7 (act.cwd stays in the page)
        rows = (UI_SRC / "sessions" / "SessionsSection.tsx").read_text(encoding="utf-8")
        self.assertIn('from={{ kind: "terminal", folder: rec.cwd }}', rows)
        self.assertNotIn("folder: act.cwd", rows)

    def test_offered_only_for_a_local_bot_with_one_online(self) -> None:
        panel = (UI_SRC / "elsewhere" / "PanelTabs.tsx").read_text(encoding="utf-8")
        self.assertIn("const canHand = () => !!bot && !bot.host && handBots(getStore().getSnapshot().bots).length > 0;", panel)
        self.assertIn("if (!canHand()) return;", panel)
        # none at all in remote-only mode (rule 47): every bot runs on the server, which cannot read a folder here
        self.assertIn('export const handBots = (bots: Bot[]) => (remoteOnly() ? [] : bots.filter((b) => !b.host && b.status !== "offline"));', self.card)
        rows = (UI_SRC / "sessions" / "SessionsSection.tsx").read_text(encoding="utf-8")
        self.assertIn("termMenuItems(rec, handBots(getStore().getSnapshot().bots).length > 0, canMoveNow(rec))", rows)
        # a split card's cell offers it through the row's own items and card, never a Hand path of its own
        self.assertIn("items: termItems, act: termRowAct, spot: menuSpot, Menu: SessionMenu, Name: NameInput, Hand: TermHand", rows)
        cell = (UI_SRC / "sessions" / "SplitLayoutCard.tsx").read_text(encoding="utf-8")
        self.assertIn('(a === "hand" ? setHand(menu) : kit.act(', cell)
        self.assertIn("<kit.Hand at={hand} rec={rec}", cell)
        for bad in ("HandoverCard", "handBots", "startTaskThread", "panelDiff", "loadTrees"):
            self.assertNotIn(bad, cell, bad)
        # no bot to send to: no read at all
        self.assertIn("if (!reader) return;", self.card)

    def test_every_name_is_printable_before_it_enters_the_message(self) -> None:
        # one way in for a name: printable() then a code span; the goal is one printable line
        body = self.msg.split("function name(s: string): string {", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("const t = tokens(s);", body)  # the same escapes printable() makes, cut on whole tokens
        self.assertIn("[...span].length <= NAME_CHARS", body)  # the cap holds with the code span's fences
        self.assertEqual(self.msg.count("codeSpan("), 2)  # its definition and name(): no raw name reaches a span
        self.assertIn("return printable(goal.replace(", self.msg)
        unsafe = self.msg.split("const UNSAFE = /[", 1)[1].split("]/g;", 1)[0]
        for part in ("\\u0000-\\u001f", "\\u007f-\\u009f", "\\u2028\\u2029", "\\u200e\\u200f", "\\u202a-\\u202e", "\\u2066-\\u2069"):
            self.assertIn(part, unsafe, part)


class GithubMeReadOnly(unittest.TestCase):
    """Rules 18 and 33: Tasks › 나 and Settings › Accounts › GitHub run only fixed gh reads through tasks.rs's one
    runner; a non-active account's token goes only into that one call's environment; gh's active account never
    changes."""

    def setUp(self) -> None:
        text = (SHELL / "gh_me.rs").read_text(encoding="utf-8")
        self.prod = text.split("#[cfg(test)]\nmod tests", 1)[0]
        self.code = "\n".join(l for l in self.prod.splitlines() if not l.lstrip().startswith("//"))
        self.lib = (SHELL / "lib.rs").read_text(encoding="utf-8")

    def test_no_spawn_of_its_own_and_only_fixed_reads(self) -> None:
        for bad in ("Command::new", "spawn(", "/bin/sh", '"-c"', "std::fs::", "File::", "OpenOptions"):
            self.assertNotIn(bad, self.code, bad)
        # every call goes through tasks.rs's runner (no shell, nothing on stdin, 20 s)
        # one runner call (Me::run, every child without SCRUB) for three uses: `auth status --json hosts`, `auth token`
        # (read_token) and every other argv (call)
        self.assertEqual(self.code.count("run_full("), 1)
        self.assertIn("run_full(exe, argv, true, &inherited, env, &SCRUB)", self.code)
        self.assertEqual(self.code.count("self.run(&exe") + self.code.count("self.run(exe"), 3)
        self.assertNotIn("run_env(", self.code)
        # the argv words: reads only, never a sign-out, a switch, a write verb or the token flag
        for bad in ("switch", "logout", "--show-token", "create", "edit", "comment", "merge", "close", "-X", "--method", "--input"):
            self.assertNotIn(f'"{bad}"', self.code, bad)
        self.assertNotIn("mutation", self.code)
        for want in ("--review-requested=@me", "--author=@me", "--assignee=@me", "--mentions=@me", "--include-prs", "--state=open", "graphql", "hosts"):
            self.assertIn(f'"{want}"', self.code, want)
        self.assertIn('pub const STATUS_QUERY: &str = "query { viewer {', self.prod)
        self.assertIn('vec!["api".into(), "graphql".into(), "-f".into(), format!("query={STATUS_QUERY}")]', self.prod)
        self.assertIn('vec!["auth".into(), "status".into(), "--json".into(), "hosts".into()]', self.prod)
        self.assertIn("const SEARCHES_PER_MINUTE: usize = 27;", self.prod)

    def test_auth_status_reads_six_fields(self) -> None:
        row = self.prod.split("struct StatusRow {", 1)[1].split("\n}\n", 1)[0]
        self.assertEqual(re.findall(r"^\s+(\w+): ", row, re.M), ["host", "login", "active", "state", "error", "scopes"])
        self.assertNotIn("token", row)
        self.assertIn("pub why: &'static str,", self.prod)  # gh's own error text never leaves the parser

    def test_the_token_goes_only_into_one_calls_environment(self) -> None:
        # read fresh for each call, wiped on drop, never cached, logged or put in an error
        read = self.prod.split("fn read_token(", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn("let out = Zeroizing::new(ran.out);", read)
        self.assertIn("Ok(Zeroizing::new(t.to_string()))", read)
        self.assertNotIn("format!", read.split("let t = out.trim();", 1)[1])
        call = self.prod.split("    fn call(&self", 1)[1].split("\n    }\n", 1)[0]
        # every call is pinned to the account named, active or not
        self.assertIn("let token = self.read_token(&exe, a)?;", call)
        self.assertNotIn("a.active", call)
        self.assertIn("let env = account_env(&a.host, token.as_str());", call)
        self.assertIn("let ran = self.run(&exe, &argv, &env);", call)
        self.assertIn("let ran = self.run(exe, &argv, &[])", read)
        detect = self.prod.split("    fn detect(&self", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn("let ran = self.run(&exe, &status_argv(), &[]).ok()?;", detect)
        self.assertIn("dedupe(parse_auth_status(&out).ok()?)", detect)
        self.assertIn("self.forget(&changed);", detect)
        self.assertIn('pub const SCRUB: [&str; 8] = ["GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "GH_DEBUG", "DEBUG", "GH_PAGER", "PAGER"];', self.prod)
        self.assertEqual(self.code.count("&SCRUB)"), 1)
        self.assertLess(call.index("drop(token);"), call.index("self.keep("))
        self.assertIn("self.keep(key, ran.out.clone());", call)
        env = self.prod.split("pub fn account_env<", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('vec![("GH_HOST", host), (token_var(host), token)]', env)
        for bad in ("println!", "eprintln!", "dbg!", "log::", "tracing::"):
            self.assertNotIn(bad, self.code, bad)
        # every account must be the status query's viewer
        run_as = self.prod.split("pub fn run_as(", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn("let who = viewer_login(&self.call(&a, graphql_argv(), false)?);", run_as)
        self.assertNotIn("a.active", run_as)
        # the rate limiter counts one request per 100 rows a search asks for
        self.assertIn("!self.search_slot(&a.id(), search_cost(&argv))", call)
        self.assertIn("limit.max(1).div_ceil(100)", self.prod)
        # tasks.rs's runner adds the env to that one child only
        tasks = (SHELL / "tasks.rs").read_text(encoding="utf-8").split("#[cfg(test)]\nmod tests", 1)[0]
        self.assertIn("run_full(exe, argv, keep, &[], env, unset)", tasks.split("pub fn run_env(", 1)[1].split("\n}\n", 1)[0])
        runner = tasks.split("pub(crate) fn run_full(", 1)[1].split("\n}\n", 1)[0]
        # what omher inherited (a test's injected stand-in first), then the scrub, then the call's own variables
        self.assertIn("for (k, v) in inherited {\n        cmd.env(k, v);\n    }\n    for k in unset {\n        cmd.env_remove(k);\n    }\n    for (k, v) in env {\n        cmd.env(k, v);\n    }", runner)

    def test_the_page_never_gets_a_token(self) -> None:
        # what the page gets: accounts (host, login, active, state, one fixed word why, scopes), items and errors; none has a token field
        for shape, fields in (("pub struct GhAccount {", ["host", "login", "active", "state", "why", "scopes"]), ("pub struct MeError {", ["kind", "line"]),
                              ("pub struct MePage {", ["items", "more"])):
            body = self.prod.split(shape, 1)[1].split("\n}\n", 1)[0]
            self.assertEqual(re.findall(r"pub (\w+): ", body), fields, shape)
        item = self.prod.split("pub struct MeItem {", 1)[1].split("\n}\n", 1)[0]
        self.assertFalse([f for f in re.findall(r"pub (\w+): ", item) if "token" in f])
        # omher's own setting keeps a chosen account's host, login and colour only
        types = (UI_SRC / "tasks" / "types.ts").read_text(encoding="utf-8")
        chosen = types.split("export interface ChosenAccount {", 1)[1].split("\n}\n", 1)[0]
        self.assertEqual(re.findall(r"^\s+(\w+): ", chosen, re.M), ["host", "login", "color"])
        state = (UI_SRC / "tasks" / "state.ts").read_text(encoding="utf-8")
        self.assertIn("s.accounts.push({ host: a.host, login: a.login, color:", state)
        self.assertIn("set({ accounts: [...state.accounts, { host: a.host, login: a.login, color }] });", state)

    def test_the_sign_in_tab_runs_only_gh_auth_login(self) -> None:
        login = self.prod.split("pub fn login_argv(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('let mut a = vec!["auth".to_string(), "login".to_string()];', login)
        self.assertIn("if !host_ok(h) {", login)
        sessions = (SHELL / "sessions.rs").read_text(encoding="utf-8")
        start = sessions.split("pub fn start_gh_login<", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn("self.spawn_cmd(gh_login_command(gh, args, home), home, &[], cols, rows, sink)", start)
        built = sessions.split("pub fn gh_login_command(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("scrub_gh_env(&mut cmd);", built)
        scrub = sessions.split("pub fn scrub_gh_env(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("for k in crate::gh_me::SCRUB {\n        cmd.env_remove(k);\n    }", scrub)
        # "이 저장소" lists only as a github.com account; a "나" row's drawer reads on its own account's host
        self.assertIn("Some(acc) => m.repo_list(&t, kind, &repo, filter, page, &acc),", self.lib.split("async fn tasks_list(", 1)[1].split("\n}\n", 1)[0])
        view = self.lib.split("async fn tasks_view(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("Some(acc) => m.view(&t, kind, &repo, number, &acc),", view)
        self.assertNotIn("repo_account_ok", view)
        repo_list = self.prod.split("pub fn repo_list(", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn("repo_account_ok(id)?;", repo_list)
        self.assertNotIn("repo_account_ok", self.prod.split("    pub fn view(", 1)[1].split("\n    }\n", 1)[0])
        cmd = self.lib.split("async fn gh_login_start(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("let args = gh_me::login_argv(host.as_deref())?;", cmd)
        self.assertIn('let gh = tasks::find("gh").ok_or("gh is not installed")?;', cmd)


class TerminalLinksAndBotRequests(unittest.TestCase):
    """Rules 11, 22 and 34: a TERMINALS session's `omher://terminal/<id>` link opens only inside omher and starts
    nothing; its status file and inbox stay owner-only; a bot's request only shows a card, and only Allow types."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.link = (SHELL / "term_link.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        cls.share = (SHELL / "term_share.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        cls.tool = (ROOT / "src" / "plugin_bundle" / "omh" / "tools" / "omher_terminal_tool.py").read_text(encoding="utf-8")

    def test_the_shell_takes_only_a_well_formed_terminal_link(self) -> None:
        body = self.link.split("pub fn link_id", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('strip_prefix("omher://terminal/")', body)
        self.assertIn("id.len() == 10", body)
        import json
        conf = json.loads((SHELL.parent / "tauri.conf.json").read_text(encoding="utf-8"))
        self.assertEqual(conf["plugins"]["deep-link"]["desktop"]["schemes"], ["omher"])
        # the link code runs, opens and types nothing
        for bad in ("Command::new", "opener", "open_url", "write(", "shell_start"):
            self.assertNotIn(bad, self.link, bad)

    def test_the_page_only_opens_the_session_a_link_names(self) -> None:
        page = (UI_SRC / "sessions" / "termLinkOpen.tsx").read_text(encoding="utf-8")
        code = "\n".join(l for l in page.splitlines() if not l.lstrip().startswith(("//", "*", "/**")))
        self.assertEqual(sorted(set(re.findall(r"actions\.(\w+)\(", code))), ["openSession"])
        for bad in ("typeAllowed", ".write(", ".start(", "resume(", "send(", "openExternal"):
            self.assertNotIn(bad, code, bad)
        # in markdown only the exact terminal-link shape passes; everything else keeps react-markdown's own transform
        remark = (UI_SRC / "chat" / "parts" / "remarkTermLinks.ts").read_text(encoding="utf-8")
        self.assertIn("return parseTermLink(url) ? url.trim() : defaultUrlTransform(url);", remark)

    def test_sharing_is_off_on_windows_in_the_shell_and_the_tool(self) -> None:
        self.assertIn("pub const ENABLED: bool = cfg!(not(windows));", self.share)
        for fn in ("pub fn write(", "pub fn take("):
            body = self.share.split(fn, 1)[1].split("\n}\n", 1)[0]
            self.assertIn("if !ENABLED {", body, fn)
        handler = self.tool.split("def omh_omher_terminal_handler(", 1)[1]
        self.assertLess(handler.index("if not sharing_available():"), handler.index("root = terminals_root()"))
        self.assertIn('"terminal sharing is not available on Windows"', handler)

    def test_every_bot_prompt_asks_and_no_grant_is_kept(self) -> None:
        # the sender name is self-reported, so nothing may stand in for the person's Allow on each request's own card
        share = (UI_SRC / "sessions" / "termShare.ts").read_text(encoding="utf-8")
        card = (UI_SRC / "sessions" / "TermShareCard.tsx").read_text(encoding="utf-8")
        self.assertIn('const answer = async (key: string, choice: "deny" | "once" | "resume" | "now" | "dismiss") => {', share)
        for bad in ("granted", "grantKey", '"session"'):
            self.assertNotIn(bad, share, bad)
            self.assertNotIn(bad, card, bad)
        # a request that arrives only ever becomes a card: arrive() types nothing
        arrive = share.split("const arrive = (reqs: ShareRequest[]) => {", 1)[1].split("\n  };\n", 1)[0]
        self.assertNotIn("type(", arrive)
        self.assertNotIn("deliver.allow(", arrive)
        for lang in ("en", "ja", "ko", "zh"):
            self.assertNotIn('"tshare.thisSession"', (UI_SRC / "i18n" / f"{lang}.ts").read_text(encoding="utf-8"), lang)

    def test_the_inbox_is_read_owner_only_and_never_types(self) -> None:
        for needle in ("libc::O_NOFOLLOW", "meta.mode() & 0o7777 != 0o600", "meta.uid() != my_uid()",
                       "pub const REQUEST_MAX: u64 = 16 * 1024;"):
            self.assertIn(needle, self.share, needle)
        for bad in ("sessions::", "Sessions", "pty::", "portable_pty", "Command::new", "TcpStream"):
            self.assertNotIn(bad, self.share, bad)

    def test_the_omh_tool_writes_only_the_files_and_never_imports_omher(self) -> None:
        self.assertIn('_LINK = re.compile(r"^(?:omher://terminal/)?([a-z2-7]{10})/?$")', self.tool)
        for bad in ("import omher", "from omher", "subprocess", "import socket", "urllib"):
            self.assertNotIn(bad, self.tool, bad)

    def test_the_bridge_reads_a_status_file_without_following_a_link(self) -> None:
        src = BRIDGE.read_text(encoding="utf-8")
        body = src.split("def read_term_status(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('root = Path(omher_home) / "terminals"', body)
        self.assertIn('os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)', body)
        for bad in ("write", "unlink", "rename", "replace("):
            self.assertNotIn(bad, body.split('"""', 2)[2], bad)

    def test_close_window_asks_the_page_and_splits_persist_only_numbers(self) -> None:
        menu = (SHELL / "app_menu.rs").read_text(encoding="utf-8")
        self.assertIn('pub const CLOSE_EVENT: &str = "menu-close";', menu)
        self.assertIn("window_close,", (SHELL / "lib.rs").read_text(encoding="utf-8"))
        split = (UI_SRC / "sessions" / "splitState.ts").read_text(encoding="utf-8")
        self.assertIn('export const SPLITS_KEY = "omher.splits";', split)


class CredentialPoolThroughHermesOwnAuth(unittest.TestCase):
    """Rule 73: a bot's Hermes credential pool is read by one fixed `hermes -p <bot> auth list` through rule 41's runner,
    parsed line by line with every non-row line dropped and token-shaped text removed; Add, Reset and Remove are the
    desktop shell's fixed `auth add|reset|remove` forms, each refused on a server first; an env row has no Remove."""

    HERMES_AUTH = SHELL / "hermes_auth.rs"
    UI = UI_SRC / "settings" / "accounts"

    @classmethod
    def setUpClass(cls) -> None:
        cls.src, cls.tree, cls.fns = _bridge_ast()
        cls.rust = cls.HERMES_AUTH.read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]

    def _body(self, name: str) -> str:
        fn = self.fns[name]
        return ast.unparse(ast.Module(body=fn.body[1:] if ast.get_docstring(fn) else fn.body, type_ignores=[]))

    def _callers(self, name: str) -> list[str]:
        return sorted(n for n, f in self.fns.items() if n != name
                      and any(isinstance(c, ast.Name) and c.id == name for c in ast.walk(f)))

    def test_the_read_is_one_fixed_argv_through_rule_41s_runner(self) -> None:
        body = self._body("pool_list_argv")
        self.assertIn("PROFILE_ID.fullmatch(bot)", body)
        self.assertIn("return [hermes, '-p', bot, 'auth', 'list']", body)
        # the only list naming `auth` is pool_list_argv's
        lists = {n for n, f in self.fns.items() for lst in ast.walk(f) if isinstance(lst, ast.List)
                 and any(isinstance(c, ast.Constant) and c.value == "auth" for c in lst.elts)}
        # and rule 93's `gh auth status --hostname github.com` (ship_pr, checked again in its runner _ship_gh)
        self.assertEqual(lists, {"pool_list_argv", "ship_pr", "_ship_gh"})
        self.assertEqual(self._callers("pool_list_argv"), ["run_hermes_pool_list"])
        self.assertEqual(self._body("run_hermes_pool_list"), "return _run_hermes_argv(pool_list_argv(hermes, bot), home, timeout)")
        self.assertEqual(self._callers("run_hermes_pool_list"), ["op_accounts_pool"])
        op = self._body("op_accounts_pool")
        self.assertIn("bot = self._profile_bot(p)", op)
        self.assertIn("run_hermes_pool_list, hermes, bot['name'], self.home, POOL_TIMEOUT", op)
        self.assertIn("parse_auth_list(output)", op)
        self.assertIn("POOL_TIMEOUT = 10.0", self.src)
        self.assertIn("MCP_OUTPUT_MAX = 256 * 1024", self.src)
        for word in ("auth.json", "credential_pool", "open(", "write"):
            self.assertNotIn(word, op, word)

    def test_only_rows_leave_the_bridge_and_never_a_token(self) -> None:
        import importlib.util
        import json
        import sys
        spec = importlib.util.spec_from_file_location("omher_bridge_pool", BRIDGE)
        ob = importlib.util.module_from_spec(spec)
        sys.modules["omher_bridge_pool"] = ob
        spec.loader.exec_module(ob)
        out = ob.parse_auth_list(
            "→ Restarting gateway(s) paused by an interrupted `hermes update`...\n"
            "note: anthropic: consolidated a forked OAuth grant\n"
            "anthropic (2 credentials):\n"
            "  #1  sk-ant-api03-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA api_key id=9f8e7d priority=0 manual ←\n"
            "  #2  eyJhbGciOiJIUzI1NiJ9.e30.c2ln oauth   id=a1b2c3 priority=1 hermes_pkce auth failed (re-auth may be required)\n"
            "External CLI logins (Codex CLI, Claude Code) are not adopted: auth.adopt_external_logins is false.\n", 0.0)
        text = json.dumps(out)
        for bad in ("sk-", "eyJ", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", "Restarting", "note", "External CLI"):
            self.assertNotIn(bad, text, bad)
        self.assertEqual([c["status"] for c in out["providers"][0]["credentials"]], ["ok", "dead"])
        self.assertIn("accounts.pool", ob.PEER_REFUSED)

    def test_the_shell_forms_are_fixed_and_refused_on_a_server(self) -> None:
        self.assertIn('pub const POOL_OAUTH: [&str; 4] = ["anthropic", "openai-codex", "nous", "xai-oauth"];', self.rust)
        add = self.rust[self.rust.index("pub fn pool_add_args"):]
        add = add[: add.index("\n}\n")]
        self.assertIn("if oauth && !POOL_OAUTH.contains(&provider)", add)
        self.assertIn('a.extend(["add".into(), provider.into(), "--type".into(), if oauth { "oauth" } else { "api-key" }.into()]);', add)
        head = self.rust[self.rust.index("fn pool_head"):]
        head = head[: head.index("\n}\n")]
        self.assertIn("if !valid_profile(profile)", head)
        self.assertIn("if !valid_provider(provider)", head)
        self.assertIn('Ok(vec!["-p".into(), profile.into(), "auth".into()])', head)
        self.assertIn('a.extend(["reset".into(), provider.into()]);', self.rust)
        self.assertIn('a.extend(["remove".into(), provider.into(), entry.into()]);', self.rust)
        self.assertIn("(6..=31).contains(&id.len()) && id.bytes().all(|c| c.is_ascii_alphanumeric())", self.rust)
        run = self.rust[self.rust.index("fn run_pool("):]
        run = run[: run.index("\n}\n")]
        self.assertIn(".stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null())", run)
        self.assertIn("crate::session_end::may_start()?;", run)
        self.assertNotIn("Stdio::piped", run)
        # no hidden shell: a Windows shim opens the system terminal Add uses (rule 23), never `cmd.exe /c`
        self.assertNotIn("cmd.exe", run)
        self.assertNotIn('"/c"', run)
        self.assertIn("PoolRun::Terminal => return open_terminal(args)", run)
        for name in ("hermes_pool_add", "hermes_pool_reset", "hermes_pool_remove"):
            fn = self.rust[self.rust.index(f"async fn {name}("):]
            fn = fn[: fn.index("\n}\n")]
            self.assertLess(fn.index("crate::refuse_local_hermes_in_remote(&shell.remote)?;"), fn.index("spawn_blocking"), name)
        lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        for name in ("hermes_pool_add", "hermes_pool_reset", "hermes_pool_remove"):
            self.assertIn(f"hermes_auth::{name},", lib)

    def test_the_page_offers_no_remove_for_env_rows_and_nothing_on_a_server(self) -> None:
        pool = (self.UI / "pool.ts").read_text(encoding="utf-8")
        self.assertIn('export const isEnvRow = (c: PoolCredential): boolean => c.source.startsWith("env:") || c.source === "env";', pool)
        self.assertIn("export const canRemove = (c: PoolCredential): boolean => !isEnvRow(c) && ENTRY_ID.test(c.entry_id);", pool)
        self.assertIn('export const POOL_OAUTH = ["anthropic", "openai-codex", "nous", "xai-oauth"] as const;', pool)
        page = (self.UI / "BotPools.tsx").read_text(encoding="utf-8")
        self.assertIn('const remote = useServerMode().mode === "remote";', page)
        self.assertIn("{!remote && pool && <AddMenu", page)
        self.assertIn("...(canRemove(c) && host ?", page)
        self.assertIn("{remote ? (", page)
        host = (self.UI / "poolHost.ts").read_text(encoding="utf-8")
        for cmd in ("hermes_pool_add", "hermes_pool_reset", "hermes_pool_remove"):
            self.assertIn('invoke<', host)
            self.assertIn(f'"{cmd}"', host)
        for path in (self.UI / "BotPools.tsx", self.UI / "pool.ts", self.UI / "poolHost.ts"):
            text = path.read_text(encoding="utf-8")
            for bad in ('type="password"', "api_key=", "apiKey", "clipboard.read", "localStorage", "<input"):
                self.assertNotIn(bad, text, f"{path.name}: {bad}")
        ops = (UI_SRC / "lib" / "remoteOps.ts").read_text(encoding="utf-8")
        self.assertIn('"accounts.pool": ok(', ops)


class BackupModelThroughHermesOwnConfigSet(unittest.TestCase):
    """Rule 71: a bot's backup models are Hermes' own `fallback_providers`, read with only each entry's provider and
    model leaving the bridge, and set through one fixed `hermes -p <bot> config set fallback_providers <flow list>` run
    by rule 41's runner on a press; a list written in Hermes' config is never rewritten; a peer bot and a server are
    refused; Hermes' `fallback` status is passed on marked."""

    OPS = ("op_fallback_get", "op_fallback_set")

    @classmethod
    def setUpClass(cls) -> None:
        cls.src, cls.tree, cls.fns = _bridge_ast()

    def _body(self, name: str) -> str:
        fn = self.fns[name]
        return ast.unparse(ast.Module(body=fn.body[1:] if ast.get_docstring(fn) else fn.body, type_ignores=[]))

    def _const(self, name: str):
        return next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                    and any(getattr(t, "id", "") == name for t in n.targets))

    def _callers(self, name: str) -> list[str]:
        return sorted(n for n, f in self.fns.items() if n != name
                      and any(isinstance(c, ast.Name) and c.id == name for c in ast.walk(f)))

    def _bridge(self):
        import importlib.util
        import sys

        spec = importlib.util.spec_from_file_location("omher_bridge_fallback", BRIDGE)
        ob = importlib.util.module_from_spec(spec)
        sys.modules["omher_bridge_fallback"] = ob
        spec.loader.exec_module(ob)
        return ob

    def test_the_argv_is_exactly_that_list(self) -> None:
        self.assertEqual(ast.literal_eval(self._const("FALLBACK_KEY")), "fallback_providers")
        self.assertEqual(ast.literal_eval(self._const("FALLBACK_MAX")), 4)
        self.assertEqual(ast.literal_eval(self._const("FALLBACK_TIMEOUT")), 60.0)
        body = self._body("fallback_argv")
        self.assertIn("PROFILE_ID.fullmatch(bot)", body)
        self.assertIn("return [hermes, '-p', bot, 'config', 'set', FALLBACK_KEY, fallback_literal(fallback_check(chain))]", body)
        # the only lists naming `config` are fallback_argv's, rule 123's and rule 78's two route argv; only run_hermes_fallback
        # builds the first, for op_fallback_set
        lists = {n for n, f in self.fns.items() for lst in ast.walk(f) if isinstance(lst, ast.List)
                 and any(isinstance(c, ast.Constant) and c.value == "config" for c in lst.elts)}
        self.assertEqual(lists, {"clarify_limit_argv", "fallback_argv", "routes_get_argv", "routes_set_argv"})
        self.assertEqual(self._callers("fallback_argv"), ["run_hermes_fallback"])
        self.assertEqual(self._body("run_hermes_fallback"), "return _run_hermes_argv(fallback_argv(hermes, bot, chain), home, timeout)")
        self.assertEqual(self._callers("run_hermes_fallback"), ["op_fallback_set"])
        run = self._body("op_fallback_set")
        self.assertIn("run_hermes_fallback, hermes, name, chain, self.home, FALLBACK_TIMEOUT", run)
        self.assertLess(run.index("if name in self._fallback_busy:"), run.index("self._fallback_busy.add(name)"))
        # what runs, for a real list: one argument, a flow literal with no quote, the key the bridge's own
        ob = self._bridge()
        ob._yaml_safe_load = lambda text: [{"provider": "openrouter", "model": "x-ai/grok-4.7"}] if text.startswith("[{") else []
        self.assertEqual(ob.fallback_argv("/h", "kami", [{"provider": "openrouter", "model": "x-ai/grok-4.7"}]),
                         ["/h", "-p", "kami", "config", "set", "fallback_providers", "[{provider: openrouter, model: x-ai/grok-4.7}]"])
        self.assertEqual(ob.fallback_argv("/h", "kami", []), ["/h", "-p", "kami", "config", "set", "fallback_providers", "[]"])

    def test_the_strict_charset_refuses_shell_cmd_and_yaml_metacharacters(self) -> None:
        pattern = ast.literal_eval(self._const("FALLBACK_VALUE").args[0])
        self.assertEqual(pattern, "[A-Za-z0-9](?:[A-Za-z0-9._:/@-]{0,126}[A-Za-z0-9])?")
        for bad in ("-p", "--force", "a b", "x;y", "$(id)", "`id`", "a|b", "a&b", "a%b", "a^b", "a!b", "a\"b", "a'b",
                    "a,b", "a{b", "a}b", "a[b", "a]b", "a#b", "*x", "&x", "@x", ":x", "x:", "a\nb", "a\\b", "", "x" * 129):
            self.assertIsNone(re.fullmatch(pattern, bad), bad)
        ob = self._bridge()
        for bad in ("a b", "x;y", "a,b", "a}b", "a: b", "-p"):
            for key in ("provider", "model"):
                with self.assertRaises(ValueError, msg=bad):
                    ob.fallback_check([{"provider": "openai", "model": "gpt-6.1-sol", key: bad}])
        # a field besides the two, more than four entries, or one twice, never reaches Hermes
        for chain in ([{"provider": "a", "model": "b", "base_url": "http://x"}], [{"provider": "a", "model": f"m{i}"} for i in range(5)],
                      [{"provider": "a", "model": "b"}] * 2, {"provider": "a", "model": "b"}, None):
            with self.assertRaises(ValueError, msg=repr(chain)):
                ob.fallback_check(chain)
        # a value some YAML 1.1 or 1.2 loader reads as no text is refused by its form, whatever loader the bridge has
        for bad in ("1e3", "1.0", "0x10", "12:30", "2024-01-01", "yes", "Off", "null"):
            with self.assertRaises(ValueError, msg=bad):
                ob.fallback_check([{"provider": bad, "model": "gpt-6.1-sol"}])
        # every value must read back as the same text through Hermes' YAML loader: a loader that reads it otherwise refuses
        ob._yaml_safe_load = lambda text: [{"provider": "a", "model": 1.0}]
        with self.assertRaises(ValueError):
            ob.fallback_check([{"provider": "a", "model": "1.0"}])

    def test_fallback_get_never_returns_a_secret_bearing_field(self) -> None:
        import tempfile

        ob = self._bridge()
        cfg = {"model": {"default": "gpt-6.1-sol", "provider": "openai"}, "fallback_providers": [
            {"provider": "custom", "model": "local", "base_url": "https://gw.example/v1", "api_key": "sk-SECRET-55",
             "api_mode": "chat_completions"},
            {"provider": "openrouter", "model": "x", "key_env": "OPENROUTER_KEY_2"},
            {"provider": "openai", "model": "gpt-6.1-terra"},
        ]}
        ob._yaml_safe_load = lambda text: cfg
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "config.yaml").write_text("parsed by the stub above\n", encoding="utf-8")
            got = ob.fallback_chain(Path(d))
        self.assertEqual(got, {"chain": [{"provider": "custom", "model": "local", "custom": True},
                                         {"provider": "openrouter", "model": "x", "custom": True},
                                         {"provider": "openai", "model": "gpt-6.1-terra"}], "editable": False})
        for word in ("sk-SECRET-55", "gw.example", "OPENROUTER_KEY_2", "chat_completions", "api_key", "base_url", "key_env"):
            self.assertNotIn(word, repr(got), word)
        # each row is built from the two fields alone: nothing else of an entry is copied out
        body = self._body("fallback_chain")
        self.assertIn("row = {'provider': _platform_text(provider, 128), 'model': _platform_text(model, 128)}", body)
        self.assertNotIn("**e", body)
        self.assertNotIn("dict(e", body)
        for bad in ("write", "open(", "dump", "subprocess"):
            self.assertNotIn(bad, body, bad)

    def test_a_chain_written_in_hermes_config_is_not_rewritten(self) -> None:
        import asyncio
        import tempfile

        ob = self._bridge()
        cfg = {"model": {"default": "gpt-6.1-sol", "provider": "openai"},
               "fallback_providers": [{"provider": "custom", "model": "m", "base_url": "http://127.0.0.1:9/v1"}]}
        ob._yaml_safe_load = lambda text: [] if text == "[]" else cfg
        runs = []
        ob.run_hermes_fallback = lambda *a: runs.append(a) or (0, "")
        ob.hermes_path = lambda *a, **k: "/stub/hermes"
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            (home / "profiles" / "kami").mkdir(parents=True)
            for p in (home / "config.yaml", home / "profiles" / "kami" / "config.yaml"):
                p.write_text("parsed by the stub above\n", encoding="utf-8")
            bridge = ob.Bridge(token="t", hermes_home=home)
            with self.assertRaises(ob.BridgeError) as cm:
                asyncio.run(bridge.op_fallback_set({"bot": "kami", "chain": [], "base": []}))
        self.assertEqual(cm.exception.code, "not_editable")
        self.assertEqual(runs, [])
        run = self._body("op_fallback_set")
        # the bot is taken before the first await (frames run concurrently), then the fresh read decides
        self.assertLess(run.index("self._fallback_busy.add(name)"), run.index("await"))
        self.assertLess(run.index("now = await self._fallback_read(bot)"), run.index("if not now['editable']:"))
        self.assertLess(run.index("if not now['editable']:"), run.index("raise BridgeError('changed'"))
        self.assertLess(run.index("raise BridgeError('changed'"), run.index("run_hermes_fallback"))

    def test_the_page_sends_a_bot_and_a_chain_and_nothing_else(self) -> None:
        reads, other = set(), []
        for name in self.OPS + ("_profile_bot", "_fallback_read"):
            fn = self.fns[name]
            parent = {child: node for node in ast.walk(fn) for child in ast.iter_child_nodes(node)}
            for node in ast.walk(fn):
                if not (isinstance(node, ast.Name) and node.id == "p"):
                    continue
                up = parent.get(node)
                if isinstance(up, ast.Attribute) and up.attr == "get" and isinstance(parent.get(up), ast.Call) \
                        and isinstance(parent[up].args[0], ast.Constant) and len(parent[up].args) == 1:
                    reads.add(parent[up].args[0].value)
                elif isinstance(up, ast.Call) and ast.unparse(up.func) == "self._profile_bot" and up.args == [node]:
                    continue
                else:
                    other.append(f"{name}: {ast.unparse(up) if up is not None else 'p'}")
        self.assertEqual(reads, {"bot", "chain", "base"})
        self.assertEqual(other, [])
        ops = next(n.value for n in ast.walk(self.tree) if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "self.ops")
        handlers = {k.value: v.attr for k, v in zip(ops.keys, ops.values)}
        self.assertEqual({k: v for k, v in handlers.items() if k.startswith("fallback.")},
                         {"fallback.get": "op_fallback_get", "fallback.set": "op_fallback_set"})
        self.assertIn("chain = fallback_check(p.get('chain'))", self._body("op_fallback_set"))
        self.assertIn("if own:", self._body("op_fallback_set"))  # the bot's own model is no backup

    def test_a_peer_bot_and_a_server_are_refused(self) -> None:
        refused = ast.literal_eval(self._const("PEER_REFUSED"))
        forward = ast.literal_eval(self._const("PEER_FORWARD").args[0])
        for op in ("fallback.get", "fallback.set"):
            self.assertIn("set on the computer it runs on", refused[op])
            self.assertNotIn(op, forward)
        ops = (UI_SRC / "lib" / "remoteOps.ts").read_text(encoding="utf-8")
        for op in ("fallback.get", "fallback.set"):
            self.assertIn(f'"{op}": {{ send: "never", key: BACKUP,', ops)
        self.assertIn('const BACKUP: Key = "backup.offRemote";', ops)
        store = (UI_SRC / "state" / "store.ts").read_text(encoding="utf-8")
        self.assertIn('fallbackGet: (bot) => bridge.request("fallback.get", { bot }),', store)
        self.assertIn('fallbackSet: (bot, chain, base) => bridge.request("fallback.set", { bot, chain, base }),', store)
        section = (UI_SRC / "settings" / "BackupModel.tsx").read_text(encoding="utf-8")
        self.assertIn("const away = !!bot.host || remote;", section)
        self.assertLess(section.index("if (away) return;"), section.index("s.fallbackGet(bot.name)"))

    def test_hermes_fallback_status_is_marked_and_kept_in_the_page_only(self) -> None:
        main = ast.unparse(self.fns["_main_event"])
        self.assertIn("await out('status', text=text.strip(), **{'fallback': True} if p.get('kind') == 'fallback' else {})", main)
        store = (UI_SRC / "state" / "store.ts").read_text(encoding="utf-8")
        self.assertIn('notice: "fallback",', store)
        # the row is never written anywhere: no storage key names it
        for path in (
            UI_SRC / "settings" / "BackupModel.tsx",
            UI_SRC / "settings" / "backupChain.ts",
            UI_SRC / "chat" / "parts" / "FallbackNotice.tsx",
            UI_SRC / "chat" / "parts" / "fallbackSummary.ts",
        ):
            ui = path.read_text(encoding="utf-8")
            self.assertNotIn("localStorage", ui, path.name)
            self.assertNotIn("setItem(", ui, path.name)


class ComputerUseThroughHermesOwnCommands(unittest.TestCase):
    """Rule 52: Settings › Computer runs four fixed Hermes argvs (`computer-use permissions status --json`, `install`,
    `permissions grant`, and a bot's `tools enable|disable computer_use`) through rule 41's runner; the page sends a bot
    name and on/off only; a switch is read back from the bot's own gateway; a peer bot and a server are refused; a chat
    step carries the action and the app, never what the bot types; a capture's thumbnail is rule 53's."""

    OPS = ("op_computer_status", "op_computer_bot", "op_computer_toggle", "op_computer_install", "op_computer_grant")

    @classmethod
    def setUpClass(cls) -> None:
        cls.src, cls.tree, cls.fns = _bridge_ast()

    def _body(self, name: str) -> str:
        fn = self.fns[name]
        return ast.unparse(ast.Module(body=fn.body[1:] if ast.get_docstring(fn) else fn.body, type_ignores=[]))

    def _const(self, name: str):
        return next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                    and any(getattr(t, "id", "") == name for t in n.targets))

    def _callers(self, name: str) -> list[str]:
        return sorted(n for n, f in self.fns.items() if n != name
                      and any(isinstance(c, ast.Name) and c.id == name for c in ast.walk(f)))

    def test_four_fixed_argvs_with_a_checked_profile(self) -> None:
        self.assertEqual(ast.literal_eval(self._const("COMPUTER_TOOLSET")), "computer_use")
        self.assertEqual(ast.literal_eval(self._const("COMPUTER_VERBS")), ("status", "install", "grant", "enable", "disable"))
        body = self._body("computer_argv")
        self.assertIn("if verb not in COMPUTER_VERBS:", body)
        self.assertIn("PROFILE_ID.fullmatch(bot)", body)
        self.assertIn("return [hermes, '-p', bot, 'tools', verb, COMPUTER_TOOLSET]", body)
        self.assertIn("if bot != 'default':", body)
        for argv in ("[hermes, '-p', 'default', 'computer-use', 'permissions', 'status', '--json']",
                     "[hermes, '-p', 'default', 'computer-use', 'install']",
                     "[hermes, '-p', 'default', 'computer-use', 'permissions', 'grant']"):
            self.assertIn(f"return {argv}", body)
        for bad in ("post-setup", "doctor", "--upgrade", "--platform", "screen", "shell"):
            self.assertNotIn(f"'{bad}'", body, bad)
        # the only lists naming `computer-use` or `tools` are computer_argv's, and only run_hermes_computer builds one
        lists = {n for n, f in self.fns.items() for lst in ast.walk(f) if isinstance(lst, ast.List)
                 and any(isinstance(c, ast.Constant) and c.value in ("computer-use", "tools") for c in lst.elts)}
        self.assertEqual(lists, {"computer_argv"})
        self.assertEqual(self._callers("computer_argv"), ["run_hermes_computer"])
        self.assertEqual(self._body("run_hermes_computer"), "return _run_hermes_argv(computer_argv(hermes, verb, bot), home, timeout)")
        self.assertEqual(self._callers("run_hermes_computer"), ["_computer_run"])
        self.assertEqual(ast.literal_eval(self._const("COMPUTER_TIMEOUT")),
                         {"status": 60.0, "install": 600.0, "grant": 180.0, "enable": 60.0, "disable": 60.0})

    def test_one_run_at_a_time_with_hermes_from_this_computer(self) -> None:
        run = self._body("_computer_run")
        self.assertLess(run.index("if self._computer_busy:"), run.index("self._computer_busy = True"))
        self.assertIn("run_hermes_computer, hermes, verb, bot, self.home, COMPUTER_TIMEOUT[verb]", run)
        self.assertIn("hermes = hermes_path()", run)

    def test_the_page_sends_a_bot_and_on_off_and_nothing_else(self) -> None:
        reads, other = set(), []
        for name in self.OPS + ("_profile_bot", "_computer_driver", "_computer_read", "_computer_run", "_computer_switch"):
            fn = self.fns[name]
            parent = {child: node for node in ast.walk(fn) for child in ast.iter_child_nodes(node)}
            for node in ast.walk(fn):
                if not (isinstance(node, ast.Name) and node.id == "p"):
                    continue
                up = parent.get(node)
                if isinstance(up, ast.Attribute) and up.attr == "get" and isinstance(parent.get(up), ast.Call) \
                        and isinstance(parent[up].args[0], ast.Constant) and len(parent[up].args) == 1:
                    reads.add(parent[up].args[0].value)
                elif isinstance(up, ast.Subscript) and up.value is node and isinstance(up.slice, ast.Constant):
                    reads.add(up.slice.value)
                elif isinstance(up, ast.Call) and ast.unparse(up.func) == "self._profile_bot" and up.args == [node]:
                    continue  # its own reads are scanned here too
                else:
                    # `**p`, `p.items()`, `dict(p)`, `p` handed on: any other use could carry what the page sent
                    other.append(f"{name}: {ast.unparse(up) if up is not None else 'p'}")
        self.assertEqual(reads, {"bot", "on"})
        self.assertEqual(other, [])
        # the scan itself: a handler that spreads or walks the page's params is caught
        toy = ast.parse("def op_x(self, p):\n    a = run(**p)\n    b = [k for k in p.items()]\n    c = p.get('bot')\n")
        fn = toy.body[0]
        parent = {child: node for node in ast.walk(fn) for child in ast.iter_child_nodes(node)}
        uses = [ast.unparse(parent[n]) for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id == "p"
                and not (isinstance(parent[n], ast.Attribute) and parent[n].attr == "get")]
        self.assertEqual(len(uses), 2, uses)
        toggle = self._body("op_computer_toggle")
        self.assertIn("if not isinstance(on, bool):", toggle)
        self.assertIn("await self._computer_run('enable' if on else 'disable', name)", toggle)
        self.assertIn("bot = self._profile_bot(p)", toggle)
        self.assertIn("if not PROFILE_ID.fullmatch(bot['name']):", self._body("_profile_bot"))
        # the driver ops run a fixed verb each; the grant only on macOS
        self.assertEqual(self._body("op_computer_install"), "return await self._computer_driver('install')")
        grant = self._body("op_computer_grant")
        self.assertLess(grant.index("if sys.platform != 'darwin':"), grant.index("self._computer_driver('grant')"))
        ops = next(n.value for n in ast.walk(self.tree) if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "self.ops")
        handlers = {k.value: v.attr for k, v in zip(ops.keys, ops.values)}
        self.assertEqual({k: v for k, v in handlers.items() if k.startswith("computer.")},
                         {"computer.status": "op_computer_status", "computer.bot": "op_computer_bot",
                          "computer.toggle": "op_computer_toggle", "computer.install": "op_computer_install",
                          "computer.grant": "op_computer_grant"})

    def test_a_switch_is_read_back_from_the_bots_own_gateway_never_dialled(self) -> None:
        switch = self._body("_computer_switch")
        self.assertIn("conn = self.conns.get(name)", switch)
        self.assertIn("if conn is None or not conn.connected:", switch)
        self.assertIn("self._call(conn, 'profiles.describe', name=name)", switch)
        self.assertNotIn("self._conn(", switch)
        toggle = self._body("op_computer_toggle")
        self.assertLess(toggle.index("before, why = await self._computer_switch(bot)"), toggle.index("got = await self._computer_run("))
        self.assertLess(toggle.index("got = await self._computer_run("), toggle.index("after, after_why = await self._computer_switch(bot)"))
        self.assertIn("if after == want:", toggle)
        self.assertIn("if computer_pinned():", toggle)
        # the shown state is the one a new session gets: a switch agent.disabled_toolsets names reads off, from one key of
        # the profile's config, read-only
        self.assertIn("if state == 'on' and await asyncio.to_thread(computer_suppressed, bot['path']):", switch)
        suppressed = self._body("computer_suppressed")
        self.assertIn("_load_yaml(profile_dir / 'config.yaml').get('agent')", suppressed)
        self.assertIn("_skill_names(agent.get('disabled_toolsets') or [])", suppressed)
        for bad in ("write", "open(", "save", "dump"):
            self.assertNotIn(bad, suppressed, bad)
        # the code-folder note reads one more key the same way: agent.coding_context, as Hermes normalizes it
        focus = self._body("computer_code_focus")
        self.assertIn("_load_yaml(profile_dir / 'config.yaml').get('agent')", focus)
        self.assertIn("str(agent.get('coding_context', 'auto')).strip().lower() in CODING_FOCUS", focus)
        self.assertEqual(ast.literal_eval(self._const("CODING_FOCUS").args[0]), {"focus", "strict", "lean"})
        for bad in ("write", "open(", "save", "dump"):
            self.assertNotIn(bad, focus, bad)
        # with no Hermes to run, a flip is refused, never reported as Hermes leaving the switch
        self.assertIn("raise BridgeError('no_hermes', 'Hermes is not on this computer.')", toggle)
        # of Hermes' describe answer only the one switch is kept (its persona and the rest are dropped)
        self.assertIn("row.get('name') == COMPUTER_TOOLSET", self._body("computer_switch"))
        # the status payload is read from the JSON Hermes printed; its exit code decides nothing there
        read = self._body("_computer_read")
        self.assertIn("status = computer_status(output)", read)
        self.assertNotIn("code == 0", read)

    def test_a_peer_bot_and_a_server_are_refused(self) -> None:
        refused = ast.literal_eval(self._const("PEER_REFUSED"))
        forward = ast.literal_eval(self._const("PEER_FORWARD").args[0])
        for op in ("computer.bot", "computer.toggle"):
            self.assertIn("own screen", refused[op])
        for op in ("computer.status", "computer.bot", "computer.toggle", "computer.install", "computer.grant"):
            self.assertNotIn(op, forward)
        ops = (UI_SRC / "lib" / "remoteOps.ts").read_text(encoding="utf-8")
        for op in ("computer.status", "computer.bot", "computer.toggle", "computer.install", "computer.grant"):
            self.assertIn(f'"{op}": {{ send: "never", key: SCREEN,', ops)
        self.assertIn('const SCREEN: Key = "cu.offRemote";', ops)
        store = (UI_SRC / "state" / "store.ts").read_text(encoding="utf-8")
        self.assertIn('computerToggle: (bot, on) => bridge.request("computer.toggle", { bot, on }),', store)
        self.assertIn('computerBot: (bot) => bridge.request("computer.bot", { bot }),', store)

    def test_a_chat_step_names_the_action_and_the_app_only(self) -> None:
        self.assertEqual(ast.literal_eval(self._const("COMPUTER_TYPED")), ("text", "value", "keys"))
        detail = self._body("tool_detail")
        self.assertTrue(detail.startswith("if tool == COMPUTER_TOOL:\n    return computer_step(args)[1]"), detail[:80])
        step = self._body("computer_step")
        for key in ("'text'", "'value'", "'keys'", "context"):
            self.assertNotIn(key, step, key)
        main = ast.unparse(self.fns["_main_event"])
        self.assertIn("extra['action'] = computer_step(args)[0]", main)
        # a tool's end carries its id, name, outcome and time: never its result (a capture's screenshot is in it); the
        # one more part, `**step_error(tool, p)`, is rule 57's failed-step text, which a computer step never carries
        ends = [c for c in ast.walk(self.fns["_main_event"]) if isinstance(c, ast.Call) and ast.unparse(c.func) == "out"
                and c.args and isinstance(c.args[0], ast.Constant) and c.args[0].value == "tool.end"]
        self.assertEqual(len(ends), 1)
        self.assertEqual({k.arg for k in ends[0].keywords}, {"tool_id", "name", "ok", "ms", None})
        self.assertEqual([ast.unparse(k.value) for k in ends[0].keywords if k.arg is None], ["step_error(tool, p, carded)"])
        self.assertIn("browser_quiet(tool) or tool == COMPUTER_TOOL", ast.unparse(self.fns["step_error"]))
        # a read-only session view drops what was typed and the whole result (a screenshot, the screen's field text)
        self.assertIn("shown, res = (computer_args(shown), '')", ast.unparse(self.fns["hermes_read"]))
        # a subagent's computer_use step carries no line: Hermes' fallback preview of it is the typed text
        sub = self._body("subagent_fields")
        # (rule 53 adds the browser tools to the same condition)
        self.assertIn("if tool != COMPUTER_TOOL and (not browser_quiet(tool)) and isinstance(step, str) and step.strip():", sub)
        self.assertEqual(sub.count("out['step'] ="), 2)  # the tool branch above, and the progress batch of tool names
        page = (UI_SRC / "chat" / "activity" / "computerSteps.ts").read_text(encoding="utf-8")
        for bad in (".text", ".value", ".keys", "args"):
            self.assertNotIn(bad, page, bad)


class FailedStepErrors(unittest.TestCase):
    """Rule 57: a failed step's `tool.end` carries the masked, clipped end of the result Hermes' own `tool.complete`
    gave the bridge, nothing for a step that succeeded, a browser or computer step or a message_agent step that drew a card; a peer's is checked again here;
    the page draws it as elements and keeps it in memory only."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.src, cls.tree, cls.fns = _bridge_ast()

    def _body(self, name: str) -> str:
        fn = self.fns[name]
        return ast.unparse(ast.Module(body=fn.body[1:] if ast.get_docstring(fn) else fn.body, type_ignores=[]))

    def _const(self, name: str):
        node = next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                    and any(getattr(t, "id", "") == name for t in n.targets))
        return ast.literal_eval(node)

    def test_the_caps_are_the_documented_ones(self) -> None:
        self.assertEqual((self._const("STEP_ERROR_LINES"), self._const("STEP_ERROR_BYTES"), self._const("STEP_ERROR_SCAN")),
                         (400, 16384, 65536))

    def test_only_a_failed_step_that_is_no_browser_or_computer_step_carries_its_result(self) -> None:
        body = self._body("step_error")
        self.assertTrue(body.startswith("if not p.get('is_error') or browser_quiet(tool) or tool == COMPUTER_TOOL or "
                                        "(tool == BOT_TOOL and carded):\n    return {}"), body)
        # the text comes from the event's own `result`, nothing else is read for it
        self.assertIn("raw = _step_error_text(p.get('result'))", body)
        self.assertNotIn("await", body)
        # masked before it is clipped, with every other escape removed, as the text without its colour codes (and
        # then sent without them when anything was masked); the session view's step text is masked the same way
        self.assertIn("_step_error_mask(", self._body("step_error_clip"))
        self.assertIn("mask_coloured(kept)", self._body("_step_error_mask"))
        coloured = self._body("mask_coloured")
        self.assertIn("plain = _PAGE_CTRL.sub('', _ANY_ESC.sub('', text))", coloured)
        self.assertIn("return masked if masked != plain else mask_secrets(text)", coloured)
        self.assertIn("mask_coloured(", self._body("_ns_clip"))
        # the scan window counts bytes and starts at a character
        self.assertIn("raw[-STEP_ERROR_SCAN:].decode('utf-8', 'ignore')", self._body("step_error_clip"))
        # the one producer is the chat event handler's `tool.end`; a peer's goes through peer_step_end
        callers = sorted(n for n, f in self.fns.items() if n != "step_error"
                         and any(isinstance(c, ast.Name) and c.id == "step_error" for c in ast.walk(f)))
        self.assertEqual(callers, ["_main_event"])
        main = self._body("_main_event")
        self.assertIn("**step_error(tool, p, carded))", main)
        # carded: only a message_agent step whose own start drew a card, kept by its tool id in that chat
        self.assertIn("if ask:\n            extra['bot_ask'] = ask\n            t.carded[tool_id] = None", main)
        self.assertIn("carded = tool_id in t.carded", main)
        self.assertIn("fields = peer_step_end(fields)", self.src)
        peer = self._body("peer_step_end")
        self.assertIn("(not browser_quiet(tool)) and (tool != COMPUTER_TOOL)", peer)
        self.assertIn("step_error_clip(err)", peer)

    def test_the_page_keeps_the_text_of_the_newest_20_failed_steps_of_a_chat(self) -> None:
        store = (UI_SRC / "state" / "store.ts").read_text(encoding="utf-8")
        self.assertIn("export const ERRORS_KEPT = 20;", store)
        self.assertIn("return err.error ? keptErrors(next) : next;", store)

    def test_copy_writes_the_whole_text_also_what_a_fold_hides(self) -> None:
        step = (UI_SRC / "chat" / "activity" / "StepText.tsx").read_text(encoding="utf-8")
        # every parsed span, not the folded `shown` ones; under Raw the text as it came
        self.assertIn('const plain = () => parsed.spans.map((s) => s.text).join("");', step)
        self.assertIn("text={() => (raw ? text : plain())}", step)

    def test_the_page_draws_it_as_elements_and_keeps_it_in_memory(self) -> None:
        act = UI_SRC / "chat" / "activity"
        for f in (act / "StepText.tsx", act / "Activity.slot.tsx", UI_SRC / "lib" / "ansi.ts"):
            text = f.read_text(encoding="utf-8")
            self.assertNotIn("dangerouslySetInnerHTML", text, f)
            self.assertNotIn("innerHTML", text, f)
            self.assertNotIn("localStorage", text, f)


class BrowserStepsAndTheirScreenshots(unittest.TestCase):
    """Rule 53: a browser step carries its label, CDP method or action and never its code, params or typed text, on the
    main chat, a subagent's step and the Plans session view; a browser or computer step's capture is read once at its
    `tool.complete`, from the path in that event only, under Hermes' own capture folders, through no link, at most
    SHOT_MAX bytes and an image by its bytes, and the page keeps a bounded number in memory."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.src, cls.tree, cls.fns = _bridge_ast()

    def _body(self, name: str) -> str:
        fn = self.fns[name]
        return ast.unparse(ast.Module(body=fn.body[1:] if ast.get_docstring(fn) else fn.body, type_ignores=[]))

    def _const(self, name: str):
        return next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                    and any(getattr(t, "id", "") == name for t in n.targets))

    def _callers(self, name: str) -> list[str]:
        return sorted(n for n, f in self.fns.items() if n != name
                      and any(isinstance(c, ast.Name) and c.id == name for c in ast.walk(f)))

    def test_the_read_roots_are_hermes_own_capture_folders(self) -> None:
        self.assertEqual(self._body("shot_roots"),
                         "harness = harness_shot_root(profile_dir, environ)\n"
                         "return (profile_dir / 'cache', profile_dir / 'image_cache') + ((harness,) if harness is not None else ())")
        # the harness folder is this bot's own leaf: Hermes' own home key, the leaf as browser_harness_dirs names it
        self.assertIn("return harness_tmp_root(environ) / f'p-{hashlib.sha256(key.encode()).hexdigest()[:12]}'",
                      self._body("harness_shot_root"))
        self.assertEqual(self._body("_hermes_home_key"),
                         "try:\n    from hermes_constants import hermes_home_key\nexcept ImportError:\n    return None\n"
                         "return hermes_home_key(profile_dir)")
        # no root that is a filesystem root, the home or above it
        wide = self._body("_shot_root_too_wide")
        self.assertIn("if os.path.dirname(real_base) == real_base:", wide)
        self.assertIn("return os.path.commonpath([base, home]) == base", wide)
        self.assertIn("if _shot_root_too_wide(real_base):\n        continue", self._body("_shot_file"))
        root = self._body("harness_tmp_root")
        # as tools/browser_harness_dirs.py resolves it: BH_TMP_DIR, else <harness home>/tmp
        for part in ("env.get('BH_TMP_DIR')", "env.get('BH_HOME') or env.get('BROWSER_HARNESS_HOME')",
                     "env.get('XDG_CONFIG_HOME')", "Path(env.get('HOME') or Path.home()) / '.config' / 'browser-harness'",
                     "return Path(root).expanduser() / 'tmp'"):
            self.assertIn(part, root)
        # the one profile folder is the event's own bot's, and the only caller of the read is the chat event handler
        self.assertEqual(self._callers("read_step_shot"), ["step_shot"])
        self.assertEqual(self._callers("shot_roots"), ["step_shot"])
        self.assertEqual(self._callers("step_shot"), ["_main_event"])
        main = ast.unparse(self.fns["_main_event"])
        self.assertIn("shot = await asyncio.to_thread(step_shot, p['image_path'], conn.bot['path'])", main)
        self.assertIn("if tool in SHOT_TOOLS and isinstance(p.get('image_path'), str) and (not p.get('is_error')):", main)
        # the step's end goes out first, and the read stays inside the event (so a shot comes before the turn's end)
        self.assertLess(main.index("await out('tool.end'"), main.index("await asyncio.to_thread(step_shot"))
        # resolving the folders fails closed: no screenshot, never an error that would drop the event
        self.assertIn("except (ImportError, OSError, RuntimeError, ValueError) as e:", self._body("step_shot"))
        self.assertEqual(ast.literal_eval(self._const("SHOT_TOOLS").args[0].elts[0]), "browser_exec")
        self.assertEqual(ast.unparse(self._const("SHOT_TOOLS")), "frozenset({'browser_exec', COMPUTER_TOOL})")

    def test_no_link_a_size_cap_and_an_image_by_its_bytes(self) -> None:
        self.assertEqual(ast.unparse(self._const("SHOT_MAX")), "5 * 1024 * 1024")
        found = self._body("_shot_file")
        self.assertIn("if not os.path.isabs(given):", found)
        self.assertIn("st = os.lstat(given)\n    if not stat.S_ISREG(st.st_mode):", found)
        self.assertIn("return (real, (st.st_dev, st.st_ino))", found)
        self.assertIn("if _shot_link(at):", found)
        self.assertIn("if not _shot_link(at) and os.path.normcase(os.path.realpath(at)) == os.path.normcase(real_base):", found)
        self.assertIn("rel.startswith(os.pardir + os.sep)", found)
        self.assertEqual(self._body("_shot_link"), "return os.path.islink(path) or getattr(os.path, 'isjunction', lambda _p: False)(path)")
        read = self._body("read_step_shot")
        self.assertLess(read.index("found = _shot_file(path, roots)"), read.index("os.open(real, flags)"))
        self.assertIn("getattr(os, 'O_NOFOLLOW', 0)", read)
        # the open file is the checked one (a folder swapped for a link in between is refused) and has one name
        self.assertIn("if (st.st_dev, st.st_ino) != checked or not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:", read)
        self.assertIn("if st.st_size > SHOT_MAX:", read)
        # every refusal is logged at debug level, never with the path
        self.assertEqual(read.count("log.debug("), 6)
        self.assertNotIn("real)", read.split("os.open(real, flags)")[1])
        self.assertIn("data = f.read(SHOT_MAX + 1)", read)
        self.assertIn("mime = shot_mime(data[:12])", read)
        self.assertIn("if len(data) > SHOT_MAX or mime is None:", read)
        # read-only: opened for reading, once, and nothing written, moved or removed
        self.assertIn("flags = os.O_RDONLY |", read)
        self.assertIn("with os.fdopen(fd, 'rb') as f:", read)
        for bad in ("O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", ".write", "unlink", "remove", "rename", "'wb'", "'ab'"):
            self.assertNotIn(bad, read, bad)
        # the type is what the bytes say, never the name
        self.assertNotIn("ext", self._body("shot_mime"))
        # a peer's capture is checked again here, and only its step, type, bytes and thread pass
        peer = self._body("_peer_event")
        self.assertIn("if event == 'tool.shot':\n    fields = peer_shot(fields)\n    if fields is None:\n        return", peer)
        again = self._body("peer_shot")
        self.assertIn("raw = base64.b64decode(data, validate=True)", again)
        self.assertIn("if len(raw) > SHOT_MAX or mime is None:", again)
        # a tool's end still carries its id, name, outcome and time (and rule 57's `**step_error`, none for a browser or
        # computer step); the capture goes in a `tool.shot` of its own
        outs = {c.args[0].value: {k.arg for k in c.keywords} for c in ast.walk(self.fns["_main_event"])
                if isinstance(c, ast.Call) and ast.unparse(c.func) == "out" and c.args and isinstance(c.args[0], ast.Constant)}
        self.assertEqual(outs["tool.end"], {"tool_id", "name", "ok", "ms", None})
        self.assertEqual(outs["tool.shot"], {"tool_id", None})  # `**shot`: read_step_shot's mime and data_base64

    def test_no_code_params_or_typed_text_on_any_path(self) -> None:
        detail = self._body("tool_detail")
        self.assertTrue(detail.startswith("if tool == COMPUTER_TOOL:\n    return computer_step(args)[1]\n"
                                          "if browser_quiet(tool):\n    return browser_step(tool, args)[1]"), detail[:160])
        self.assertEqual(self._body("browser_quiet"), "return tool.startswith('browser_') and tool != 'browser_navigate'")
        step = self._body("browser_step")
        self.assertIn("return ('', browser_label(args.get('code')))", step)
        for bad in ("params", "prompt_text", "handle", "'label'", "context", "target"):
            self.assertNotIn(bad, step, bad)
        label = self._body("browser_label")
        self.assertIn("first = next(iter(code.lstrip().splitlines()), '').strip()", label)
        self.assertIn("if not first.startswith('#') or first.startswith('#!'):", label)
        # secret-shaped text masked as the session view masks it, after cleaning, then trimmed and clipped
        self.assertIn("text = mask_secrets(_platform_text(first.lstrip('#'), 4096)).strip()", label)
        self.assertIn("return text if len(text) <= BROWSER_LABEL_MAX else text[:BROWSER_LABEL_MAX - 1].rstrip() + '…'", label)
        self.assertEqual(ast.literal_eval(self._const("BROWSER_LABEL_MAX")), 60)
        self.assertNotIn("args.get", self._body("browser_args"))
        # the main chat: only tool_detail's line and browser_step's action
        main = ast.unparse(self.fns["_main_event"])
        self.assertIn("extra['action'] = browser_step(tool, args)[0]", main)
        # a subagent's step: no line for a browser tool
        sub = self._body("subagent_fields")
        self.assertIn("if tool != COMPUTER_TOOL and (not browser_quiet(tool)) and isinstance(step, str) and step.strip():", sub)
        # the Plans session view: the label, method or action, and no result; any stored image as a marker
        read = ast.unparse(self.fns["hermes_read"])
        self.assertIn("shown, res = (browser_args(name, shown), '')", read)
        self.assertIn("res = _ns_unimage(res)", read)
        self.assertLess(read.index("res = _ns_unimage(res)"), read.index("'result': _ns_clip(res)"))
        # the page's code names no code, params or typed text either (its comments say why)
        page = re.sub(r"/\*.*?\*/|//[^\n]*", "", (UI_SRC / "chat" / "activity" / "browserSteps.ts").read_text(encoding="utf-8"), flags=re.S)
        for bad in (".code", "params", "prompt_text", "handle", "args"):
            self.assertNotIn(bad, page, bad)

    def test_the_page_keeps_a_bounded_number_in_memory_only(self) -> None:
        store = (UI_SRC / "state" / "store.ts").read_text(encoding="utf-8")
        self.assertIn("export const SHOTS_KEPT = 8;", store)
        self.assertIn("export const SHOTS_TOTAL = 16;", store)
        self.assertIn("return [...(shots ?? []).filter((s) => s.id !== id), { id, url, n }].slice(-SHOTS_KEPT);", store)
        self.assertIn("if (kept.length <= SHOTS_TOTAL) return next;", store)
        self.assertIn("return { ...state, chats: withShot(state.chats, bot, ev.tool_id, `data:${ev.mime};base64,${ev.data_base64}`) };", store)
        case = store.split('case "tool.shot": {', 1)[1].split("\n    }\n", 1)[0]
        self.assertIn("!c?.turn?.steps.some((s) => s.id === ev.tool_id)", case)
        for bad in ("localStorage", "bridge.request", "saveSnap", "writeFile"):
            self.assertNotIn(bad, case, bad)
        row = (UI_SRC / "chat" / "activity" / "Activity.slot.tsx").read_text(encoding="utf-8")
        self.assertIn('data-testid="activity-step-shot"', row)
        self.assertIn('aria-label={tr("act.shotOpen", { step: line })}', row)
        # the lightbox shows the image it opened with until the person closes it
        self.assertIn("onClick={() => setViewing(url)}", row)
        self.assertIn("{viewing && <Lightbox url={viewing} name={name} onClose={() => setViewing(null)} />}", row)


class DiskTrayAndKeepAwake(unittest.TestCase):
    """Rules 35-37: one free-space statistic a minute and nothing deleted; the close hides to the tray and quitting
    stays explicit; keep awake holds only an idle-sleep assertion, released on quit."""

    def test_disk_watch_makes_only_the_free_space_call(self) -> None:
        disk = (SHELL / "disk.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        for bad in ("Command::new(", "std::fs::", "fs::", "File::", "remove"):
            self.assertNotIn(bad, disk, bad)
        for call in ("statfs(", "statvfs(", "GetDiskFreeSpaceExW("):
            self.assertIn(call, disk, call)
        self.assertIn('"disk-level"', disk)
        self.assertIn("disk::disk_watch", (SHELL / "lib.rs").read_text(encoding="utf-8"))
        doc = _flat(DOC.read_text(encoding="utf-8"))
        self.assertIn("`disk-level`", doc)
        self.assertIn("deletes nothing", doc)

    def test_close_hides_and_tray_quit_really_quits(self) -> None:
        tray = (SHELL / "tray.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        self.assertIn("api.prevent_close()", tray)
        self.assertIn("OnClose::Hide", tray)
        self.assertIn("Item::Quit => app.exit(0)", tray)
        # the quit's save and gate (session_end.rs): asked on every exit request, armed before the teardown starts
        lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        self.assertIn("if session_end::exit_requested(handle, *code) {", lib)
        exit_arm = lib.split("RunEvent::Exit = event {", 1)[1].split("shell.sessions.close_all();", 1)[0]
        self.assertIn("session_end::exiting();", exit_arm)
        end = (SHELL / "session_end.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        self.assertIn("pub const TTL: Duration = Duration::from_secs(120);", end)
        self.assertIn("pub const OS_TTL: Duration = Duration::from_secs(30 * 60);", end)
        self.assertIn("pub const SAVE_WAIT: Duration = Duration::from_secs(3);", end)
        bridge = (SHELL / "bridge.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        self.assertIn("if g.held || g.ending {", bridge)

    def test_the_window_frame_is_one_checked_file_only_the_shell_writes(self) -> None:
        import json

        state = (SHELL / "window_state.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        self.assertIn('home.join(".omher").join("window.json")', state)
        self.assertIn("pub const MAX_FILE: u64 = 4096;", state)
        self.assertIn("#[serde(deny_unknown_fields)]", state)
        self.assertIn("symlink_metadata(&path)", state)
        self.assertIn(".take(MAX_FILE + 1)", state)
        self.assertIn("open.mode(0o600);", state)
        self.assertIn("open.write(true).create_new(true);", state)
        self.assertIn("std::fs::rename(&tmp, &path)", state)
        # the only file write is that rename of its own temp file; it runs nothing and deletes nothing else
        for bad in ("Command::new(", "remove_dir", "fs::write("):
            self.assertNotIn(bad, state, bad)
        # every removal is of its own temp file
        self.assertEqual(state.count("std::fs::remove_file("), state.count("std::fs::remove_file(&tmp)"))
        # no other shell module names the file
        others = [p.name for p in SHELL.glob("*.rs") if p.name != "window_state.rs"
                  and "window.json" in p.read_text(encoding="utf-8")]
        self.assertEqual(others, [])
        # the window is made by the shell from the saved frame, not by the config and moved afterwards
        conf = json.loads(TAURI_CONF.read_text(encoding="utf-8"))
        self.assertEqual([w.get("create") for w in conf["app"]["windows"]], [False])
        lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        self.assertIn("window_state::make_main(app.handle(), user_home().ok())?;", lib)
        # its close saves the frame before tray.rs hides the window
        self.assertIn("window_state::window_event(window, event);\n            tray::window_event(window, event);", lib)
        self.assertIn("RunEvent::ExitRequested { .. } | RunEvent::Exit = event {\n            window_state::flush(handle);", lib)

    def test_keep_awake_is_an_idle_sleep_assertion_released_on_quit(self) -> None:
        power = (SHELL / "power.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        self.assertIn("PreventUserIdleSystemSleep", power)
        self.assertIn("LINGER: Duration = Duration::from_secs(60)", power)
        for bad in ('PreventSystemSleep"', "NoDisplaySleep", "ES_DISPLAY_REQUIRED"):
            self.assertNotIn(bad, power, bad)
        lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        exit_arm = lib.split("RunEvent::Exit = event {", 1)[1].split("shell.sessions.close_all();", 1)[0]
        self.assertIn("power.quit();", exit_arm)


class AppsThroughTheBotsOwnHermes(unittest.TestCase):
    """Rule 41: the Apps page changes a bot's MCP apps only through three fixed `hermes -p <bot> mcp` argvs on a press,
    with a checked profile and a catalog name; reads are files only (the catalog's manifests, the bot's `mcp_servers`
    names and switches, a token file's stat); nothing is reloaded, restarted or written by omher itself."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.src, cls.tree, cls.fns = _bridge_ast()

    def _body(self, name: str) -> str:
        fn = self.fns[name]
        return ast.unparse(ast.Module(body=fn.body[1:] if ast.get_docstring(fn) else fn.body, type_ignores=[]))

    def _const(self, name: str):
        return next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                    and any(getattr(t, "id", "") == name for t in n.targets))

    def _callers(self, name: str) -> list[str]:
        return sorted(n for n, f in self.fns.items() if n != name
                      and any(isinstance(c, ast.Name) and c.id == name for c in ast.walk(f)))

    def test_three_fixed_argvs_with_a_checked_profile_and_name(self) -> None:
        self.assertEqual(ast.literal_eval(self._const("MCP_VERBS")), ("install", "login", "remove"))
        body = self._body("mcp_argv")
        self.assertIn("if verb not in MCP_VERBS:", body)
        self.assertIn("PROFILE_ID.fullmatch(bot)", body)
        self.assertIn("MCP_NAME.fullmatch(name)", body)
        self.assertIn("return [hermes, '-p', bot, 'mcp', verb, name]", body)
        pattern = ast.literal_eval(self._const("MCP_NAME").args[0])
        self.assertEqual(pattern, "[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
        for bad in ("-h", "--help", "x;rm", "a b", "$(id)", "`id`", "x|y", "x/y", "official/notion", "../x", "x\ny", ""):
            self.assertIsNone(re.fullmatch(pattern, bad), bad)
        # the only list naming `mcp` is mcp_argv's, and only run_hermes_mcp builds it
        lists = {n for n, f in self.fns.items() for lst in ast.walk(f) if isinstance(lst, ast.List)
                 and any(isinstance(c, ast.Constant) and c.value == "mcp" for c in lst.elts)}
        self.assertEqual(lists, {"mcp_argv"})
        self.assertEqual(self._callers("mcp_argv"), ["run_hermes_mcp"])
        for verb in ("add", "configure", "config", "test", "reauth", "catalog", "picker", "--all", "--flow"):
            self.assertNotIn(f"'{verb}'", ast.unparse(self.fns["mcp_argv"]), verb)

    def test_one_run_with_no_shell_nothing_on_stdin_and_a_timeout(self) -> None:
        self.assertEqual(self._body("run_hermes_mcp"), "return _run_hermes_argv(mcp_argv(hermes, bot, verb, name), home, timeout)")
        # the runner rule 44's profile create, rule 52's computer-use commands, rule 71's config set, rule 73's auth list
        # and rule 76's profile delete share: it takes only an argv one of the checked builders made
        self.assertEqual(self._callers("_run_hermes_argv"),
                         ["run_apps_probe", "run_hermes_clarify_limit", "run_hermes_computer", "run_hermes_fallback", "run_hermes_machines", "run_hermes_mcp",
                          "run_hermes_pool_list", "run_hermes_profile_create", "run_hermes_profile_delete",
                          "run_hermes_routes_get", "run_hermes_routes_set", "run_keys_probe"])  # run_hermes_machines: rule 105; run_keys_probe: 126; run_apps_probe: 127
        body = self._body("_run_hermes_argv")
        self.assertIn("proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, env=env, **kw)", body)
        self.assertIn("k not in _GATEWAY_MARKERS and k != 'HERMES_TUI_GATEWAY_URL'", body)
        self.assertIn("code = proc.wait(timeout=timeout)", body)
        self.assertIn("_stop_run(proc)", body)
        self.assertIn("kw = {'start_new_session': True}", body)
        self.assertIn("kw = {'creationflags': 134217728 | 512}", body)
        self.assertIn("HERMES_HOME=str(home)", body)
        self.assertNotIn("shell=", body)
        self.assertNotIn("PIPE", body.replace("stderr=subprocess.STDOUT", ""))
        stop = self._body("_stop_run")
        self.assertIn("os.killpg(proc.pid, signal.SIGKILL)", stop)
        self.assertIn("proc.wait(timeout=MCP_STOP_WAIT)", stop)
        self.assertEqual(sorted(self._callers("_stop_run")), ["_run_hermes_argv", "_run_omh", "run_hermes_kanban"])  # rules 41/44, 43/44 and 74
        self.assertEqual(ast.literal_eval(self._const("MCP_TIMEOUT")), {"install": 300.0, "login": 330.0, "remove": 60.0})
        self.assertEqual(self._callers("run_hermes_mcp"), ["_apps_run"])

    def test_a_press_checks_the_bot_the_name_and_the_catalog_first(self) -> None:
        body = self._body("_apps_run")
        order = ["bot = self._bot(p.get('bot'))", "if not PROFILE_ID.fullmatch(name):", "MCP_NAME.fullmatch(app)",
                 "entry = next((e for e in catalog or [] if e['name'] == app), None)",
                 "if entry is None and verb != 'install' and (app in (servers or {})):",
                 "if verb != 'install' and (servers is None or app not in servers):",
                 "if verb == 'login' and entry['auth'] != 'oauth':", "if name in self._apps_busy:",
                 "run_hermes_mcp, hermes, name, verb, app, self.home, MCP_TIMEOUT[verb]"]
        at = [body.index(part) for part in order]
        self.assertEqual(at, sorted(at))
        # the outcome is read back from the files, never from Hermes' exit code alone
        self.assertIn("'login': after is not None and after != before", body)
        self.assertIn("'remove': servers is not None and app not in servers", body)
        # Connect never goes over a server that is there, nor over a config omher cannot read
        self.assertIn("if verb == 'install' and servers is None:", body)
        self.assertIn("if verb == 'install' and app in servers:", body)
        self.assertIn("if verb == 'login' and _device_signin(servers, app):", body)
        # each op is one press from the UI: the op table, one verb each
        for verb in ("install", "login", "remove"):
            self.assertEqual(self._body(f"op_apps_{verb}"), f"return await self._apps_run(p, '{verb}')")
            self.assertIn(f'"apps.{verb}": self.op_apps_{verb}', self.src)

    def test_reads_are_files_only_and_nothing_is_written_reloaded_or_restarted(self) -> None:
        for name in ("read_mcp_catalog", "configured_app", "mcp_token_file", "_token_stamp", "app_state", "read_app_skills",
                     "_shipped_skill", "read_apps", "_install_asks", "_hermes_dir", "hermes_said"):
            body = self._body(name)
            for word in ("write_text", "write_bytes", "unlink", "rename", "replace(", "mkdir", "os.remove", "dump(",
                         "subprocess", "_call(", "'w'", "'a'"):
                self.assertNotIn(word, body, f"{name}: {word}")
        # the token file: a stat, never opened or read
        self.assertIn("mcp_token_file(profile_dir, name).stat()", self._body("_token_stamp"))
        for name in ("mcp_token_file", "_token_stamp"):
            for word in ("open(", "read_text", "read_bytes", "json.", "loads("):
                self.assertNotIn(word, self._body(name), f"{name}: {word}")
        # the catalog: only four keys leave a manifest
        catalog = self._body("read_mcp_catalog")
        self.assertIn("out.append({'name': name, 'description': _clip(desc, 200), 'auth': kind, 'asks': asks, 'terminal': terminal})",
                      catalog)
        self.assertIn("if child.is_symlink() or manifest.is_symlink()", catalog)
        # Hermes' gateway MCP write/credential calls are used by rule 127's two ops alone, one each
        # (read-only status/test and explicit reload are governed separately by rule 90)
        for rpc in ("mcp.servers.remove", '"mcp.catalog"', "reload_mcp("):
            self.assertNotIn(rpc, self.src, rpc)
        self.assertEqual(_mcp_writers(self.src), {"mcp.servers.add": {"op_apps_add", "_app_change", "change"}, "mcp.servers.set_api_key": {"op_apps_key_set"}})
        run = self._body("_apps_run")
        for word in ("restart", "reload", "_call(", "_conn("):
            self.assertNotIn(word, run, word)

    def test_the_ui_sends_the_three_ops_from_one_place_and_only_on_a_press(self) -> None:
        files = {p.relative_to(UI_SRC).as_posix(): p.read_text(encoding="utf-8") for p in UI_SRC.rglob("*.ts*") if ".test." not in p.name}
        for verb in ("install", "login", "remove"):
            senders = sorted(f for f, src in files.items() if f'request("apps.{verb}"' in src)
            self.assertEqual(senders, ["state/store.ts"], verb)
        callers = sorted(f for f, src in files.items() if re.search(r"\.appsRun\(", src))
        self.assertEqual(callers, ["apps/AppsPage.tsx"])
        page = files["apps/AppsPage.tsx"]
        self.assertEqual(len(re.findall(r"s\.appsRun\(", page)), 1)
        # Remove only from the confirm button; the other two from their own button's click
        # Remove and Sign in again only from their confirm button; Connect and a first Sign in from their own click
        self.assertIn("const asks = (verb: Verb) => verb === \"remove\" || (verb === \"login\" && state !== \"needs_signin\");", page)
        self.assertIn("onClick={() => (asks(verb) ? setConfirm(verb) : onRun(verb, card.app))}", page)
        self.assertIn("onRun(verb, card.app);", page)
        # the page never takes a value an install asks for: its one input is the search (the "say it" box is AskBox's)
        self.assertEqual(page.count("<input"), 1)

    def test_apps_stay_on_this_computer(self) -> None:
        # a peer's bot gets no apps op: the sign-in browser and the files are on the other computer
        forward = ast.literal_eval(self._const("PEER_FORWARD").args[0])
        self.assertEqual(sorted(op for op in forward if op.startswith("apps.")), [])
        for verb in ("list", "install", "login", "remove"):
            self.assertNotIn(f"apps.{verb}", forward)


class BotPageReadsPersonaAndMemoryOnly(unittest.TestCase):
    """Rule 42: `bots.page` reads the bot's own `SOUL.md`, `memories/MEMORY.md` and `memories/USER.md`, read-only,
    at most 1 MB each, never through a link out of the profile; nothing in the bridge or the desktop shell writes or
    opens those paths otherwise, nothing logs them, and Edit only drafts a chat message. A bot on another computer is
    forwarded to its own bridge."""

    READER = ("read_bot_page", "read_page_file", "_open_fixed", "_is_link", "memory_entries", "_memory_limit",
              "_memory_on", "_truthy")

    def setUp(self) -> None:
        self.source, self.tree, self.fns = _bridge_ast()

    def _consts(self) -> dict:
        return {t.id: n.value for n in self.tree.body if isinstance(n, ast.Assign)
                for t in n.targets if isinstance(t, ast.Name)}

    def test_the_op_is_a_file_read_of_the_bots_own_profile(self) -> None:
        self.assertIn("'bots.page': self.op_bots_page", ast.unparse(self.fns["__init__"]))
        op = ast.unparse(self.fns["op_bots_page"])
        self.assertIn("bot = self._bot(p.get('bot'))", op)
        self.assertIn("asyncio.to_thread(read_bot_page, bot['path'])", op)
        self.assertNotIn("conn", op)  # no gateway call
        reader = ast.unparse(self.fns["read_bot_page"])
        self.assertIn("read_page_file(profile_dir, MEMORY_DIR, file_name)", reader)
        self.assertIn("read_page_file(profile_dir, SOUL_FILE)", reader)
        self.assertIn("_load_yaml(profile_dir / 'config.yaml').get('memory')", reader)

    def test_the_files_their_names_and_the_cap(self) -> None:
        c = self._consts()
        self.assertEqual(ast.literal_eval(c["SOUL_FILE"]), "SOUL.md")
        self.assertEqual(ast.literal_eval(c["MEMORY_DIR"]), "memories")
        self.assertEqual([(t[0], t[1]) for t in ast.literal_eval(c["MEMORY_TARGETS"])],
                         [("memory", "MEMORY.md"), ("user", "USER.md")])
        self.assertEqual(ast.unparse(c["MEMORY_FILE_BYTES"]), "1 << 20")
        # the only places the bridge names these files are those constants
        for name in ("SOUL.md", "MEMORY.md", "USER.md"):
            sites = [n for n in ast.walk(self.tree) if isinstance(n, ast.Constant) and n.value == name]
            self.assertEqual(len(sites), 1, name)
        uses = [n for n in ast.walk(self.tree) if isinstance(n, ast.Name) and n.id in ("SOUL_FILE", "MEMORY_DIR")]
        users = {f.name for f in self.fns.values() for n in ast.walk(f) if n in uses}
        self.assertEqual(users, {"read_bot_page"})

    def test_bounded_no_link_out_and_read_only(self) -> None:
        body = ast.unparse(self.fns["read_page_file"])
        # only the fixed path: any link on it (in or out of the profile) is refused, and what it resolves to must be it
        self.assertIn("if _is_link(here):", body)
        self.assertIn("os.path.normcase(real) != os.path.normcase(os.path.join(top, *parts))", body)
        self.assertIn("fd = _open_fixed(profile_dir, parts)", body)
        self.assertIn("if not stat.S_ISREG(st.st_mode):", body)
        self.assertIn("if st.st_size > MEMORY_FILE_BYTES:", body)
        self.assertIn("chunks, left = ([], MEMORY_FILE_BYTES + 1)", body)
        self.assertIn("chunk = os.read(fd, left)", body)
        opener = ast.unparse(self.fns["_open_fixed"])
        self.assertIn("nofollow = getattr(os, 'O_NOFOLLOW', 0)", opener)
        self.assertIn("os.O_RDONLY | nofollow | getattr(os, 'O_NONBLOCK', 0), dir_fd=fd", opener)
        reader = "\n".join(ast.unparse(self.fns[n]) for n in self.READER)
        # read-only: no builtin open, and every os.open is O_RDONLY
        builtin = [c for n in self.READER for c in ast.walk(self.fns[n])
                   if isinstance(c, ast.Call) and ast.unparse(c.func) == "open"]
        self.assertEqual(builtin, [])
        os_opens = [ast.unparse(c) for n in self.READER for c in ast.walk(self.fns[n])
                    if isinstance(c, ast.Call) and ast.unparse(c.func) == "os.open"]
        self.assertEqual(len(os_opens), 4)
        for call in os_opens:
            self.assertIn("os.O_RDONLY", call)
            for flag in ("O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND"):
                self.assertNotIn(flag, call)
        for banned in ("write", "unlink", "rename", "mkdir", "rmdir", "touch", "chmod", "subprocess", "self.", "log.",
                       "print(", "remove"):
            self.assertNotIn(banned, reader, banned)

    def test_a_bot_on_another_computer_is_read_by_its_own_bridge(self) -> None:
        forward = next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                       and any(isinstance(t, ast.Name) and t.id == "PEER_FORWARD" for t in n.targets))
        self.assertIn("bots.page", {c.value for c in ast.walk(forward) if isinstance(c, ast.Constant)})

    def test_the_desktop_shell_never_names_these_files(self) -> None:
        for rs in SHELL.rglob("*.rs"):
            text = rs.read_text(encoding="utf-8")
            for name in ("SOUL.md", "MEMORY.md", "USER.md", "memories/"):
                self.assertNotIn(name, text, f"{rs.name}: {name}")

    def test_the_page_only_reads_and_edit_only_drafts(self) -> None:
        store = (UI_SRC / "state" / "store.ts").read_text(encoding="utf-8")
        self.assertEqual(store.count('"bots.page"'), 1)
        self.assertIn('botPage: (bot) => bridge.request("bots.page", { bot }),', store)
        draft = store.split("async draftTo(bot, text) {", 1)[1].split("\n    },", 1)[0]
        self.assertIn('dispatch({ type: "ui.draft", bot, text: next });', draft)
        self.assertIn("const raw = getDraft(bot);", draft)  # the person's unsent text is kept
        for bad in ("send", "request(", "chat."):
            self.assertNotIn(bad, draft, bad)
        page = (UI_SRC / "settings" / "BotSections.tsx").read_text(encoding="utf-8")
        helpers = (UI_SRC / "settings" / "botPage.ts").read_text(encoding="utf-8")
        self.assertIn("s.draftTo(bot.name, editDraft(kind))", page)
        for text in (page, helpers):
            for bad in ("console.", "localStorage", "sessionStorage", "dangerouslySetInnerHTML", "bridge.request", ".send(",
                        "sendTo(", "Markdown"):
                self.assertNotIn(bad, text, bad)
        # nowhere else in the app names the op or keeps what it answered (unit tests may name it)
        hits = [p.relative_to(UI_SRC).as_posix() for p in UI_SRC.rglob("*.ts*")
                if ".test." not in p.name and '"bots.page"' in p.read_text(encoding="utf-8")]
        # lib/remoteOps.ts is rule 47's audit table: it names every op and sends none, keeping no answer
        self.assertEqual(sorted(hits), ["lib/protocol.ts", "lib/remoteOps.ts", "state/store.ts"])


class MessagingPlatformsThroughOmh(unittest.TestCase):
    """Rule 43: `bots.platforms` runs OMH's own read-only `omh --hermes-home <root> hermes platforms`, one fixed argv,
    and keeps only checked, clipped fields of its answer; the bridge opens no Hermes log; the page shows a restart
    command to copy and runs nothing; the OMH producer behind it carries no log line, token or webhook path."""

    RULE_43 = (
        "43. To show whether each bot's messaging platform (Discord, Slack and the others) is connected, the bridge"
        " runs one more program, OMH's own read-only reader: `omh --hermes-home <Hermes root> hermes platforms`"
        " (`bots.platforms`). This is the one exception to rule 10 for it.",
        "The bridge reads from `omh` only through `run_omh_read`, with an argv from one fixed table (`OMH_READS`; the one"
        " `omh` run that is not a read is rule 44's), and this"
        " rule allows that table exactly this one entry (rule 44 adds the one for bot templates, rule 77 the one for the"
        " Kanban board).",
        "the argv is fixed and takes nothing from the page, with no shell, nothing on stdin, its stderr dropped, started"
        " in the home folder without any `PYTHON*` variable of the Hermes interpreter, and at most 1 MB of what it prints"
        " read (a longer answer is refused).",
        "A read still running after 20 seconds is stopped by `_stop_run`, the same stop rule 41 uses: on POSIX with its"
        " process group, on Windows the process tree (rule 49); nothing else is signalled.",
        "and when Hermes is reconnecting it only once Hermes flags that as needing the person or it has gone on for 10"
        " minutes (`ROW_RECONNECT_MS`);",
        "That command reads, never writes, the gateway record (`gateway_state.json`) of the Hermes root and of each"
        " profile and the tail of each one's `logs/gateway.log` (at most 1 MB, with the rotated `gateway.log.1` before it"
        " when the log is shorter); it runs no Hermes command, signals no process and sends nothing anywhere, and omher"
        " itself opens no Hermes log.",
        "the fix in OMH's words, and Hermes' restart command for the gateway that serves the bot; never a log line. The"
        " bridge keeps only those fields but the fix (it can name a log file's path; the page words its own),",
        "is shown as not known, never as connected or as not connected, and with no answer from `omh` nothing is shown"
        " as connected.",
        "shown to copy and never run by omher (rule 29's Restart stays the one way omher restarts a gateway). A bot on"
        " another computer (rule 31) is not read by this computer's `omh`: that computer's own bridge reads it there,"
        " under rule 45.",
    )

    def setUp(self) -> None:
        self.source, self.tree, self.fns = _bridge_ast()

    def _bridge(self):
        import importlib.util
        import sys

        spec = importlib.util.spec_from_file_location("omher_bridge_platforms", BRIDGE)
        ob = importlib.util.module_from_spec(spec)
        sys.modules["omher_bridge_platforms"] = ob
        spec.loader.exec_module(ob)
        return ob

    def test_the_doc_states_rule_43(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for sentence in self.RULE_43:
            self.assertIn(_flat(sentence), text)

    def test_one_table_of_fixed_reads_no_shell_no_stdin_bounded(self) -> None:
        table = next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                     and any(isinstance(t, ast.Name) and t.id == "OMH_READS" for t in n.targets))
        # the whole list of `omh` argvs the bridge may run; a new entry needs a rule of its own
        self.assertEqual(ast.literal_eval(table), {"platforms": ("hermes", "platforms"),
                                                   "bot_templates": ("profile", "bot-templates", "--json"),  # rule 44
                                                   "kanban_board": ("hermes", "kanban"),  # rule 77
                                                   "cron_proof": ("hermes", "cron-proof")})  # rule 95
        argv = ast.unparse(self.fns["omh_read_argv"].body[-1])
        self.assertEqual(argv, "return [omh, '--hermes-home', str(home), *OMH_READS[read]]")
        self.assertEqual(ast.unparse(self.fns["run_omh_read"].body[-1]), "return _run_omh(omh_read_argv(omh, home, read), timeout)")
        self.assertEqual(sorted(n for n, f in self.fns.items() if n != "_run_omh"
                                and any(isinstance(c, ast.Name) and c.id == "_run_omh" for c in ast.walk(f))),
                         ["run_omh_apply", "run_omh_read"])
        run = ast.unparse(self.fns["_run_omh"])
        self.assertIn("proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.DEVNULL,"
                      " env=env, cwd=str(Path.home()), **kw)", run)
        self.assertIn("code = proc.wait(timeout=timeout)", run)
        self.assertIn("_stop_run(proc)", run)
        self.assertIn("kw = {'start_new_session': True}", run)
        self.assertIn("kw = {'creationflags': 134217728 | 512}", run)
        self.assertIn("if not k.startswith('PYTHON') and k not in _GATEWAY_MARKERS", run)
        self.assertIn("out.seek(0, os.SEEK_END) > OMH_READ_OUTPUT_MAX", run)
        self.assertNotIn("shell=", run)
        self.assertNotIn("PIPE", run)
        self.assertIn("OMH_READ_TIMEOUT = 20.0", self.source)
        self.assertIn("OMH_READ_OUTPUT_MAX = 1 << 20", self.source)
        self.assertIn("PLATFORMS_TTL = 30.0", self.source)
        self.assertIn("PLATFORMS_TTL_MISS = 120.0", self.source)
        # only run_omh_read builds an `omh` argv; PlatformStates runs it (its default runner) for `platforms`, rule
        # 44's op_bots_templates for `bot_templates`, rule 77's op_bots_kanban_board for `kanban_board`, and rule 95's
        # op_automations_proof for `cron_proof`, nothing else
        builders = [n for n, f in self.fns.items() if n != "omh_read_argv"
                    and any(isinstance(c, ast.Name) and c.id == "omh_read_argv" for c in ast.walk(f))]
        self.assertEqual(builders, ["run_omh_read"])
        states = next(c for c in ast.walk(self.tree) if isinstance(c, ast.ClassDef) and c.name == "PlatformStates")
        refs = [c for c in ast.walk(self.tree) if isinstance(c, ast.Name) and c.id == "run_omh_read"]
        self.assertEqual(len(refs), 4)
        self.assertIn(refs[0], list(ast.walk(states)))
        self.assertIn(refs[1], list(ast.walk(self.fns["op_bots_templates"])))
        self.assertIn(refs[2], list(ast.walk(self.fns["op_bots_kanban_board"])))
        self.assertIn(refs[3], list(ast.walk(self.fns["op_automations_proof"])))
        self.assertIn("asyncio.to_thread(run_omh_read, omh, self.home, 'bot_templates')",
                      ast.unparse(self.fns["op_bots_templates"]))
        self.assertIn("self._run(omh, self.home, 'platforms')", ast.unparse(states))
        op = ast.unparse(self.fns["op_bots_platforms"])
        self.assertIn("asyncio.to_thread(self.platforms.read, p.get('fresh') is True)", op)
        self.assertNotIn("conn", op)  # no gateway call
        forward = next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                       and any(isinstance(t, ast.Name) and t.id == "PEER_FORWARD" for t in n.targets))
        self.assertNotIn("bots.platforms", {c.value for c in ast.walk(forward) if isinstance(c, ast.Constant)})

    def test_the_bridge_opens_no_hermes_log(self) -> None:
        for name in ("gateway.log", "gateway.error.log", "logs/gateway", "\"logs\""):
            self.assertNotIn(name, self.source, name)

    def test_the_producers_answer_reaches_the_page_without_a_log_line_or_a_credential(self) -> None:
        import json
        import tempfile

        from omh.maintenance.gateway_health import bot_platforms_payload

        ob = self._bridge()
        token = ".".join(("x" * 24, "y" * 6, "z" * 27))
        hook = "https://discord.com/api/webhooks/" + "1" * 18 + "/" + "w" * 40
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / ".hermes"
            (root / "profiles" / "demo-bot").mkdir(parents=True)
            (root / "profiles" / "demo-bot" / "config.yaml").write_text("model: {}\n", encoding="utf-8")
            log = root / "profiles" / "demo-bot" / "logs" / "gateway.log"
            log.parent.mkdir()
            log.write_text(
                "2020-01-02 03:04:05,000 ERROR hermes_plugins.platforms__discord.adapter: [Discord] Failed to connect to"
                f" Discord: LoginFailure: Improper token has been passed. {token} {hook}\n"
                "Traceback (most recent call last):\n"
                "2020-01-02 03:04:05,100 WARNING gateway.run: ✗ discord failed to connect\n", encoding="utf-8")
            out = json.dumps(bot_platforms_payload(root))
        bots = ob.platform_rows(out)
        self.assertIsNotNone(bots)
        kept = json.dumps(bots)
        # no gateway record serves it here, so the line is said as not served: not known, never failed
        self.assertEqual([(p["platform"], p["status"]) for p in bots["demo-bot"]["platforms"]], [("discord", "unknown")])
        for secret in (token, "w" * 40, "Traceback", "gateway.run:", "hermes_plugins"):
            self.assertNotIn(secret, kept, secret)
        self.assertEqual(set(bots["demo-bot"]["platforms"][0]),
                         {"platform", "status", "attention", "since", "logged", "reason_kind", "unknown_why", "reason",
                          "guidance", "restart", "intents"})  # no `fix`: it can name a log file's path

    def test_the_page_runs_nothing_and_shows_the_restart_to_copy(self) -> None:
        store = (UI_SRC / "state" / "store.ts").read_text(encoding="utf-8")
        self.assertEqual(store.count('"bots.platforms"'), 1)
        section = (UI_SRC / "platforms" / "PlatformSection.tsx").read_text(encoding="utf-8")
        helpers = (UI_SRC / "platforms" / "platforms.ts").read_text(encoding="utf-8")
        self.assertIn("<CopyButton text={() => step.command}", section)
        self.assertIn("openExternal(DISCORD_PORTAL)", section)
        self.assertIn('DISCORD_PORTAL = "https://discord.com/developers/applications"', helpers)
        self.assertIn("export const ROW_RECONNECT_MS = 10 * 60_000;", helpers)
        for text in (section, helpers):
            for bad in ("bridge.request", "restartBot", "bots.restart", "getRestarts", "draftTo", "send(", "localStorage",
                        "console.", "dangerouslySetInnerHTML"):
                self.assertNotIn(bad, text, bad)
        hits = [p.relative_to(UI_SRC).as_posix() for p in UI_SRC.rglob("*.ts*")
                if ".test." not in p.name and '"bots.platforms"' in p.read_text(encoding="utf-8")]
        # lib/remoteOps.ts is rule 47's audit table: it names every op and sends none, keeping no answer
        self.assertEqual(sorted(hits), ["lib/protocol.ts", "lib/remoteOps.ts", "state/store.ts"])


class KanbanItemsThroughHermesOwnCli(unittest.TestCase):
    """Rule 74: a bot's Hermes Kanban tasks are read through `hermes -p <bot> kanban list|show --json`, and the only
    writes are the person's own `kanban comment` and `kanban unblock`, each one fixed argv from kanban_argv run by
    run_hermes_kanban; the board file is never opened."""

    RULE_73 = (
        "74. A bot's ongoing work shows as items in Tasks › Items: the tasks Hermes keeps on its Kanban board for that"
        " bot, read only through Hermes' own command and never from Hermes' board file (`kanban.db`) in Items."
        " Rule 110 covers the separate, read-only Bot Chat lookup.",
        "`hermes -p <bot> kanban list --assignee <bot> --json` (`kanban.list`)",
        "`hermes -p <bot> kanban show <task id> --json` (`kanban.show`)",
        "Comment runs `hermes -p <bot> kanban comment --author user <task id> -- <text>` (`kanban.comment`) and"
        " Unblock, shown on a blocked task only, runs `hermes -p <bot> kanban unblock <task id>` (`kanban.unblock`).",
        "stopped with `_stop_run` after 10 seconds, and an answer over 1 MB refused.",
        "`t_` and 8 lowercase hex digits (`^t_[0-9a-f]{8}$`, Hermes' `_new_task_id`)",
        "1 to 4000 characters, passed as one argument after `--`, so neither Hermes' early `-p` scan nor its parser"
        " reads any of it as an option.",
        "Hermes older than 0.21.4 (the page's `hello`, and the bridge's own import of it) runs none of them:",
        "the four commands and their `--json` output are unchanged since 0.21.4.",
        "never a workspace path, a claim lock, a worker id or a run's other metadata.",
        "omher asks no one about its state, which reads as unknown.",
        "(rule 31: the four ops are refused for it)",
        "A running item shows `poolWaitText`'s line while its bot's subscription waits on a usage limit",
    )

    def setUp(self) -> None:
        self.src, self.tree, self.fns = _bridge_ast()

    def _body(self, name: str) -> str:
        fn = self.fns[name]
        body = fn.body[1:] if isinstance(fn.body[0], ast.Expr) and isinstance(fn.body[0].value, ast.Constant) else fn.body
        return ast.unparse(ast.Module(body=body, type_ignores=[]))

    def _callers(self, name: str) -> list[str]:
        return sorted(n for n, f in self.fns.items() if n != name
                      and any(isinstance(c, ast.Name) and c.id == name for c in ast.walk(f)))

    def test_the_doc_states_rule_73(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for sentence in self.RULE_73:
            self.assertIn(_flat(sentence), text)

    def test_room_task_bookmarks_are_board_scoped_and_read_only(self) -> None:
        rule = DOC.read_text(encoding="utf-8").split("106. Kanban room cards", 1)[1].split("\n\n", 1)[0]
        self.assertIn("kanban --board <slug> show <task id> --json", rule)
        argv = self._body("kanban_argv")
        self.assertIn("verb != 'show'", argv)
        self.assertIn("PROFILE_ID.fullmatch(board)", argv)
        self.assertIn("head.extend(['--board', board])", argv)
        for op in ("list", "comment", "unblock"):
            self.assertIn("'board' in p", self._body("op_kanban_" + op))
        self.assertIn("board=board", self._body("op_kanban_show"))
        link = (UI_SRC / "layout" / "RoomTask.tsx").read_text(encoding="utf-8")
        self.assertIn("readBoard(true)", link)
        self.assertIn("board={link.board}", link)
        for forbidden in ("pending_actions", "roomsContext", "kanbanComment", "kanbanUnblock", "kanban.db"):
            self.assertNotIn(forbidden, link)
        client = (UI_SRC / "items" / "client.ts").read_text(encoding="utf-8")
        self.assertIn("answer.board !== board", client)
        self.assertIn("answer.task?.id !== task", client)

    def test_four_items_argvs_one_background_create_and_one_runner(self) -> None:
        argv = self._body("kanban_argv")
        self.assertIn("PROFILE_ID.fullmatch(bot)", argv)
        self.assertIn("head = [hermes, '-p', bot, 'kanban']", argv)
        for line in ("return [*head, 'list', '--assignee', bot, '--json']",
                     "return [*head, 'show', kanban_task_id(task), '--json']",
                     "return [*head, 'unblock', kanban_task_id(task)]",
                     "return [*head, 'comment', '--author', 'user', kanban_task_id(task), '--', text]"):
            self.assertIn(line, argv)
        self.assertIn("verb == 'create' and background", argv)
        self.assertIn("('--body-file', '-', '--assignee', bot, '--workspace', 'scratch')", argv)
        self.assertEqual(argv.count("return [*head"), 5)
        self.assertIn("len(text) > KANBAN_COMMENT_MAX", argv)
        self.assertIn("KANBAN_TASK_ID = re.compile(r\"t_[0-9a-f]{8}\")", self.src)
        self.assertIn("KANBAN_COMMENT_MAX = 4000", self.src)
        self.assertIn("KANBAN_TIMEOUT = 10.0", self.src)
        self.assertIn("KANBAN_OUTPUT_MAX = 1 << 20", self.src)
        self.assertIn("KANBAN_MIN_VERSION = (0, 21, 4)", self.src)
        # the only list naming `kanban` is kanban_argv's; only _kanban_run builds one, and only it runs the runner
        lists = {n for n, f in self.fns.items() for lst in ast.walk(f) if isinstance(lst, ast.List)
                 and any(isinstance(c, ast.Constant) and c.value == "kanban" for c in lst.elts)}
        self.assertEqual(lists, {"kanban_argv"})
        self.assertEqual(self._callers("kanban_argv"), ["_kanban_run"])
        self.assertEqual(self._callers("run_hermes_kanban"), ["_kanban_run"])
        run = self._body("run_hermes_kanban")
        self.assertIn("stdin = subprocess.PIPE if data is not None else subprocess.DEVNULL", run)
        self.assertIn("len(data) > 20000 or argv[4:5] != ['--board'] or argv[6:7] != ['create']", run)
        self.assertIn("env.update(HERMES_KANBAN_HOME=str(home), HERMES_DISABLE_LAZY_INSTALLS='1')", run)
        self.assertIn("proc = subprocess.Popen(argv, stdin=stdin, stdout=out, stderr=err, env=env, **kw)", run)
        self.assertIn("proc.communicate(input=data, timeout=timeout)", run)
        self.assertIn("_stop_run(proc)", run)
        self.assertIn("kw = {'start_new_session': True}", run)
        self.assertIn("not k.startswith('HERMES_KANBAN')", run)
        self.assertIn("out.seek(0, os.SEEK_END) > KANBAN_OUTPUT_MAX", run)
        self.assertNotIn("shell=", run)
        self.assertEqual(run.count("PIPE"), 1)

    def test_writes_only_on_their_own_ops_and_old_hermes_runs_nothing(self) -> None:
        verbs = {n: re.findall(r"self\._kanban_run\(bot\['name'\], '([a-z]+)'", self._body(n))
                 for n in ("op_kanban_list", "op_kanban_show", "op_kanban_comment", "op_kanban_unblock")}
        self.assertEqual(verbs, {"op_kanban_list": ["list", "show"], "op_kanban_show": ["show"],
                                 "op_kanban_comment": ["comment"], "op_kanban_unblock": ["unblock"]})
        users = sorted(n for n, f in self.fns.items() if any(isinstance(c, ast.Attribute) and c.attr == "_kanban_run"
                                                             for c in ast.walk(f)))
        self.assertEqual(users, sorted([*verbs, "wait_of", "op_chat_persistent"]))  # wait_of: op_kanban_list's own waiting-line read
        self.assertIn("async def wait_of(", ast.get_source_segment(self.src, self.fns["op_kanban_list"]))
        run = self._body("_kanban_run")
        self.assertLess(run.index("self._kanban_hermes()"), run.index("run_hermes_kanban"))
        self.assertIn("raise BridgeError('old_hermes'", self._body("_kanban_hermes"))
        for op in verbs:
            self.assertIn("self._profile_bot(p)", self._body(op))
        refused = ast.literal_eval(next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                                        and any(getattr(t, "id", "") == "PEER_REFUSED" for t in n.targets)))
        for op in ("kanban.list", "kanban.show", "kanban.comment", "kanban.unblock"):
            self.assertIn(op, refused)

    def test_the_board_file_is_never_named_and_the_page_asks_only_these_ops(self) -> None:
        code = "\n".join(ln for ln in self.src.splitlines() if not ln.lstrip().startswith("#"))
        self.assertNotIn("kanban.db", code.replace('"kanban.db"', "").replace("`kanban.db`", "")
                         .replace("omher never opens kanban.db", ""))
        self.assertNotIn("kanban_db", code)
        for rs in SHELL.rglob("*.rs"):
            text = rs.read_text(encoding="utf-8")
            if rs.name == "layout.rs":
                # Rule 83's workspace layout schema has a UI `kanban` view preset; it never touches Hermes' kanban.db or CLI.
                self.assertNotIn("kanban.db", text, rs.name)
                self.assertNotIn("kanban_db", text, rs.name)
                self.assertNotIn("Command::new", text, rs.name)
                continue
            prod = text.split("#[cfg(test)]\nmod tests", 1)[0] if rs.name == "cli.rs" else text
            self.assertNotIn("kanban", prod, rs.name)
        client = (UI_SRC / "items" / "client.ts").read_text(encoding="utf-8")
        self.assertEqual(sorted(set(re.findall(r'request\("([a-z.]+)"', client))),
                         ["kanban.comment", "kanban.list", "kanban.show", "kanban.unblock"])
        hits = sorted(p.relative_to(UI_SRC).as_posix() for p in UI_SRC.rglob("*.ts*")
                      if ".test." not in p.name and '"kanban.comment"' in p.read_text(encoding="utf-8"))
        self.assertEqual(hits, ["items/client.ts", "lib/remoteOps.ts"])
        view = (UI_SRC / "items" / "ItemsView.tsx").read_text(encoding="utf-8")
        self.assertEqual(view.count("kanbanComment("), 1)
        self.assertEqual(view.count("kanbanUnblock("), 1)
        self.assertIn('d.status === "blocked" && (', view)  # Unblock only on a blocked task
        for bad in ("localStorage", "dangerouslySetInnerHTML", "console."):
            self.assertNotIn(bad, view, bad)


class ProgramStatusReport(unittest.TestCase):
    """Rule 79: a TERMINALS row reads its program's own OSC 7501 report from the output it draws; nothing is written back
    to the program or injected into it, only the state, a wait's kind and one capped line are kept, in memory, and a
    Claude Code or Codex row's own sources (rule 58) keep deciding."""

    RULE_79 = (
        "79. A program in a TERMINALS row may report its own state with the OSC 7501 escape (the Program Status Protocol,"
        " revision 0.4), and omher reads it from the output it already draws,",
        "writes nothing back to the program, not even the answer to the protocol's `?` query, and sends nothing off the"
        " computer.",
        "Only a report about the program's own record counts (one with an `id` changes nothing);",
        "and one line of its `msg` (else its `title`) of at most 200 characters with invisible formatting characters removed;",
        "Nothing of it is saved.",
        "For a row whose program in front is Claude Code or Codex, rule 58's sources keep deciding and a report shows only"
        " while every one of them is silent.",
        "with no answer buttons (omher cannot know the choices),",
        "Rule 34's status file then gives the row's state and a wait's kind, never the report's text.",
    )
    PARSER = UI_SRC / "sessions" / "term" / "programStatus.ts"
    SESSIONS = UI_SRC / "sessions" / "sessions.ts"
    STATE = UI_SRC / "sessions" / "agentState.ts"

    def test_the_doc_states_rule_79(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for sentence in self.RULE_79:
            self.assertIn(_flat(sentence), text)

    def test_the_caps_in_the_rule_are_the_codes(self) -> None:
        src = self.PARSER.read_text(encoding="utf-8")
        self.assertIn("export const TEXT_MAX = 200;", src)
        self.assertIn("export const APP_MAX = 32;", src)
        self.assertIn('if (state === undefined || pairs.has("id")) return null;', src)
        # the parser is wrapped so it never throws
        self.assertIn("try {\n    return parse(data);\n  } catch {\n    return null;", src)

    def test_nothing_is_written_back_and_one_handler_reads_it(self) -> None:
        # the parser module only reads: no pty write, no host call, no storage
        parser = self.PARSER.read_text(encoding="utf-8")
        for banned in ("writePty", "localStorage", "invoke(", "getHost", "fetch(", ".write(", "onData"):
            self.assertNotIn(banned, parser, banned)
        sessions = self.SESSIONS.read_text(encoding="utf-8")
        start = sessions.index("term.parser.registerOscHandler(7501,")
        handler = sessions[start:sessions.index("});", start)]
        self.assertIn("parseProgramStatus(d)", handler)
        self.assertIn("applyReport(id,", handler)
        for banned in ("writePty", "io.write", "paste", "sendKeys"):
            self.assertNotIn(banned, handler, banned)
        # only sessions.ts registers the escape (the bottom-panel and split terms show no row state)
        users = [q.relative_to(UI_SRC).as_posix() for q in UI_SRC.rglob("*.ts*") if ".test." not in q.name
                 and "registerOscHandler(7501" in q.read_text(encoding="utf-8")]
        self.assertEqual(users, ["sessions/sessions.ts"])

    def test_claude_and_codex_keep_their_own_sources(self) -> None:
        src = self.STATE.read_text(encoding="utf-8")
        self.assertIn("return fromCli(i) ?? i.report ?? null;", src)
        sessions = self.SESSIONS.read_text(encoding="utf-8")
        self.assertIn("const deferred = !!agent && STATE_AGENTS.includes(agent) && !isRemote(r) && agentPollRuns();", sessions)
        # a report's ask carries no options and so no menu the card could answer
        self.assertIn('setTermAsk(id, { from: "report", agent: who, kind, title:', sessions)
        self.assertIn("options: [], name })", sessions[sessions.index('from: "report", agent: who'):][:260])


class KanbanBoardThroughOmh(unittest.TestCase):
    """Rule 77: `bots.kanban_board` runs OMH's own read-only `omh --hermes-home <root> hermes kanban` through rule 43's
    runner, one more fixed `OMH_READS` entry, takes nothing from the page, keeps only checked, clipped fields, and is
    never forwarded to a peer. The OMH producer behind it opens Hermes' databases read-only and carries no task body,
    result, comment, run summary or credential."""

    RULE_77 = (
        "77. omher reads the Hermes Kanban board, every task on its current board, only through OMH's own read-only"
        " reader: `omh --hermes-home <Hermes root> hermes kanban` (`bots.kanban_board`).",
        "For it this rule allows rule 43's `OMH_READS` table one more entry, `kanban_board`, run only through"
        " `run_omh_read` under rule 43's limits",
        "it runs no Hermes command (never `hermes kanban`), signals no process, writes nothing and sends nothing"
        " anywhere, and omher itself opens no Kanban or session database.",
        "never a task's body, result, comments, run summaries, attachments or worker log.",
        "Nothing it reads changes anything: omher creates, moves, comments on, unblocks or completes no Kanban task"
        " under this rule.",
        "A bot on another computer (rule 31) is not read by this computer's `omh`, and `bots.kanban_board` is never"
        " forwarded to another computer's bridge.",
        # what the page asks it for (All bots reads the server's board in remote-only mode; Needs you never does)
        "The page asks it over its own bridge connection, never a socket of its own.",
        "in remote-only mode (rule 47) it goes to the server's bridge, which reads its own board, as rule 74's items do.",
        "Needs you never reads it at boot: only while the bridge on this computer is connected and a bot of this"
        " computer is listed, first at the first minute's poll or when a Needs-you list opens, then at most once a"
        " minute; it is never read for Needs you in remote-only mode.",
        "whose block Hermes typed as waiting on the person (`needs_input` or `capability`, never `transient` or"
        " `dependency`) or did not type at all (listed as not typed)",
    )

    def setUp(self) -> None:
        self.source, self.tree, self.fns = _bridge_ast()

    def _const(self, name: str):
        return next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                    and any(isinstance(t, ast.Name) and t.id == name for t in n.targets))

    def test_the_doc_states_rule_77(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for sentence in self.RULE_77:
            self.assertIn(_flat(sentence), text)
        # All bots does read the server's board in remote-only mode: the rule never says the board is never read there
        self.assertNotIn("connected, never in remote-only mode (rule 47), at most once a minute", text)

    def test_one_more_fixed_entry_run_only_by_its_op(self) -> None:
        table = ast.literal_eval(self._const("OMH_READS"))
        self.assertEqual(table["kanban_board"], ("hermes", "kanban"))
        body = ast.unparse(self.fns["op_bots_kanban_board"])
        self.assertIn("omh = omh_path()", body)
        self.assertIn("kanban_board_rows(await asyncio.to_thread(run_omh_read, omh, self.home, 'kanban_board'))", body)
        self.assertNotIn("p.get", body)  # nothing from the page
        ops = next(n.value for n in ast.walk(self.tree) if isinstance(n, ast.Assign)
                   and ast.unparse(n.targets[0]) == "self.ops")
        handlers = {k.value: v.attr for k, v in zip(ops.keys, ops.values)}
        self.assertEqual(handlers["bots.kanban_board"], "op_bots_kanban_board")
        callers = [n for n, f in self.fns.items() if n != "kanban_board_rows"
                   and any(isinstance(c, ast.Name) and c.id == "kanban_board_rows" for c in ast.walk(f))]
        self.assertEqual(callers, ["op_bots_kanban_board"])
        forward = self._const("PEER_FORWARD")
        self.assertNotIn("bots.kanban_board", {c.value for c in ast.walk(forward) if isinstance(c, ast.Constant)})
        # the argv is the core CLI's own `hermes kanban`, after `--hermes-home <root>`
        from _local_package import load_local_package

        load_local_package()
        from omh.commands.main import build_parser

        args = build_parser().parse_args(["--hermes-home", "/tmp/h", *table["kanban_board"]])
        self.assertEqual((args.func.__name__, args.board), ("cmd_hermes_kanban", ""))

    def test_the_bridge_keeps_no_body_and_opens_no_board(self) -> None:
        for name in ("kanban.db", "task_events", "task_runs", "sqlite3.connect"):
            self.assertNotIn(name, ast.unparse(self.fns["kanban_board_rows"]), name)
            self.assertNotIn(name, ast.unparse(self.fns["_kanban_task"]), name)
        kept = ast.unparse(self.fns["_kanban_task"])
        for gone in ("'body'", "'result'", "'comments'", "'summary'", "'metadata'", "'workspace_path'", "'session_id'"):
            self.assertNotIn(gone, kept, gone)

    def test_the_producer_opens_hermes_databases_read_only(self) -> None:
        reader_src = (ROOT / "src" / "plugin_bundle" / "omh" / "kanban_board_reader.py").read_text(encoding="utf-8")
        producer = (ROOT / "src" / "maintenance" / "kanban_board.py").read_text(encoding="utf-8")
        self.assertNotIn("sqlite3.connect(", reader_src)  # every open is `connect_readonly` (mode=ro)
        for text in (reader_src, producer):
            for bad in ("subprocess", "os.system", "INSERT ", "UPDATE ", "DELETE ", "write_text", '"hermes", "kanban"'):
                self.assertFalse(bad in text, bad)


class CronProofThroughOmh(unittest.TestCase):
    """Rule 95: `automations.proof` runs OMH's own read-only `omh --hermes-home <root> hermes cron-proof` through
    rule 43's runner, one more fixed `OMH_READS` entry, takes nothing from the page, keeps only checked, clipped
    fields, and is never forwarded to a peer. The OMH producer behind it opens Hermes' databases read-only without
    `immutable=1` and carries no `.env` values, tokens, or raw prompts."""

    RULE_95 = (
        "95. omher reads Hermes' multi-profile cron proof only through OMH's own read-only reader:"
        " `omh --hermes-home <Hermes root> hermes cron-proof` (`automations.proof`).",
        "For it this rule allows rule 43's `OMH_READS` table one more entry, `cron_proof`, run only through"
        " `run_omh_read` under rule 43's limits",
        "it runs no Hermes command, signals no process, writes nothing and sends nothing anywhere, and omher itself"
        " opens no Hermes database or `gateway.log`.",
        "never `.env` values, tokens, or raw prompts.",
        "A bot on another computer (rule 31) is not read by this computer's `omh`, and `automations.proof` is never"
        " forwarded to another computer's bridge; in remote-only mode (rule 47) it goes to the server's bridge,"
        " which reads its own profiles.",
    )

    def setUp(self) -> None:
        self.source, self.tree, self.fns = _bridge_ast()

    def _const(self, name: str):
        return next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                    and any(isinstance(t, ast.Name) and t.id == name for t in n.targets))

    def test_the_doc_states_rule_95(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for sentence in self.RULE_95:
            self.assertIn(_flat(sentence), text)

    def test_one_more_fixed_entry_run_only_by_its_op(self) -> None:
        table = ast.literal_eval(self._const("OMH_READS"))
        self.assertEqual(table["cron_proof"], ("hermes", "cron-proof"))
        body = ast.unparse(self.fns["op_automations_proof"])
        self.assertIn("omh = omh_path()", body)
        self.assertIn("cron_proof_rows(await asyncio.to_thread(run_omh_read, omh, self.home, 'cron_proof'))", body)
        self.assertNotIn("p.get", body)  # nothing from the page
        ops = next(n.value for n in ast.walk(self.tree) if isinstance(n, ast.Assign)
                   and ast.unparse(n.targets[0]) == "self.ops")
        assert isinstance(ops, ast.Dict)
        handlers = {k.value: v.attr for k, v in zip(ops.keys, ops.values)
                    if isinstance(k, ast.Constant) and isinstance(v, ast.Attribute)}
        self.assertEqual(handlers["automations.proof"], "op_automations_proof")
        callers = [n for n, f in self.fns.items() if n != "cron_proof_rows"
                   and any(isinstance(c, ast.Name) and c.id == "cron_proof_rows" for c in ast.walk(f))]
        self.assertEqual(callers, ["op_automations_proof"])
        forward = self._const("PEER_FORWARD")
        self.assertNotIn("automations.proof", {c.value for c in ast.walk(forward) if isinstance(c, ast.Constant)})
        from _local_package import load_local_package

        load_local_package()
        from omh.commands.main import build_parser  # type: ignore[import-not-found]

        args = build_parser().parse_args(["--hermes-home", "/tmp/h", *table["cron_proof"]])
        self.assertEqual(args.func.__name__, "cmd_hermes_cron_proof")

    def test_the_bridge_opens_no_db_or_gateway_log(self) -> None:
        for fn_name in ("cron_proof_rows", "_cron_proof_job", "_cron_proof_profile"):
            src = ast.unparse(self.fns[fn_name])
            for bad in ("state.db", "deliveries.db", "gateway.log", "sqlite3.connect"):
                self.assertNotIn(bad, src, f"{fn_name}: {bad}")
        kept = ast.unparse(self.fns["_cron_proof_job"])
        for gone in ("'prompt'", "'env'", "'token'"):
            self.assertNotIn(gone, kept, gone)

    def test_the_producer_opens_hermes_databases_read_only(self) -> None:
        producer = (ROOT / "src" / "maintenance" / "cron_proof.py").read_text(encoding="utf-8")
        tree = ast.parse(producer)
        imports = {
            alias.name.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        } | {
            node.module.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module
        }
        self.assertNotIn("subprocess", imports)
        self.assertNotIn("sqlite3.connect(", producer)
        self.assertIn("immutable=False", producer)
        self.assertNotIn("immutable=True", producer)
        for bad in ("os.system", "INSERT ", "UPDATE ", "DELETE ", "write_text"):
            self.assertFalse(bad in producer, bad)


class StopRunEndsTheTreeOnWindows(unittest.TestCase):
    """Rule 49: a run stopped past its time ends with its whole process tree on Windows, through one fixed `taskkill`."""

    RULE_48 = (
        "49. A run omher stops past its time ends with everything it started on Windows.",
        "it first runs one fixed `taskkill.exe /T /F /PID <pid>`, Windows' own from `%SystemRoot%\\System32` by absolute path (`C:\\Windows` only when `SystemRoot` is unset or not absolute), never found by a bare name in the application's or current folder, for that run's own process id",
        "`taskkill` is called from one place, `_windows_kill_tree`, only by `_stop_run`, and only on Windows.",
        "On macOS and Linux the stop is unchanged: the run's own process group, which it was started in.",
    )

    def test_the_doc_states_rule_49(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for sentence in self.RULE_48:
            self.assertIn(_flat(sentence), text)

    def test_one_fixed_taskkill_called_only_by_stop_run(self) -> None:
        src, tree, all_fns = _bridge_ast()
        fns = {name: fn for name, fn in all_fns.items() if isinstance(fn, ast.FunctionDef)}
        self.assertEqual(src.count('"taskkill.exe"'), 1)  # one bare name only: the System32 path built in `_windows_taskkill`
        self.assertIn('"System32"', ast.get_source_segment(src, fns["_windows_taskkill"]))
        self.assertIn('[_windows_taskkill(), "/T", "/F", "/PID", str(int(pid))]', ast.get_source_segment(src, fns["_windows_kill_tree"]))
        self.assertNotIn("shell", ast.get_source_segment(src, fns["_windows_kill_tree"]).replace("no shell", ""))
        callers = sorted(n for n, f in fns.items() if any(isinstance(c, ast.Name) and c.id == "_windows_kill_tree"
                                                         for c in ast.walk(f)))
        self.assertEqual(callers, ["_stop_run"])


class RemoteOnlyMode(unittest.TestCase):
    """Rule 47: remote-only mode is one shell-written mode file; in it the shell starts no local bridge, no Python and no
    peer links, keeps one link made by rule 31's `peers::connect`, and the peer commands refuse."""

    RULE_47 = (
        "47. omher can run with nothing installed on this computer, using the Hermes on a server the person reaches over"
        " `ssh` (remote-only mode, issue #3229).",
        "The mode is one file, `~/.omher/remote.json` (`{\"v\":1,\"host\":\"user@host\",\"port\":22|null,\"label\":\"...\"}`),"
        " which only the desktop shell writes, and only when the person presses Connect",
        "While the file is valid the shell starts no local bridge and no Python (no Hermes discovery, no install screen)"
        " and runs no rule 31 peer links: `peers_check`, `peers_add` and `peers_retry` refuse,",
        "It keeps one link to the server, made by rule 31's `peers::connect` with rule 31's fixed `ssh` argv,",
        "the shell starts no other process for this mode, except rule 68's terminal rows on that server.",
        "The page talks only to that server's omher bridge, through the forwarded loopback port and its token,",
        "Nothing about this computer is sent to the server beyond what rule 31 already sends and what a terminal row on the"
        " server sends (rule 68):",
        "TERMINALS and the bottom terminal panel stay this computer's own shells, except a TERMINALS row the person opens on"
        " the server itself (rule 68).",
        "a saved folder chat from local mode is never resumed there (not by the restart, not by Resume;",
        "no file of this computer is attached (the chat has no +, drop or paste, and the store refuses `chat.attach`);",
        "the oh-my-hermes offer is hidden, `install_engine` refuses, and an install already running when Connect is pressed"
        " starts no local bridge when it ends;",
        "Two choke points hold this, each with its own audit.",
        "On the page, every op goes out through one filter: `BridgeClient.request` asks `remoteRefusal`"
        " (`src/lib/remoteOps.ts`), whose table `REMOTE_OPS` names every op the page sends;",
        "and any op the table does not name, and an op it could refuse waits for the shell's mode first.",
        "In the shell, one helper, `refuse_local_hermes_in_remote`, is called first by every command that resolves or runs"
        " this computer's Hermes, oh-my-hermes or Hermes' Python (`install_engine`, `open_hermes_auth`,"
        " `open_hermes_sign_in`, and `session_start` for oh-my-hermes), and `sessions_agents` looks for no Hermes here in"
        " that mode.",
        "Use this computer (Disconnect) deletes the file, stops the link and starts the local bridge and peer links again.",
    )

    @classmethod
    def setUpClass(cls) -> None:
        cls.remote = (SHELL / "remote.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        cls.lib = (SHELL / "lib.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]

    def test_the_doc_states_rule_47(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for sentence in self.RULE_47:
            self.assertIn(_flat(sentence), text)

    def test_the_one_link_is_rule_31s_connect_and_nothing_else_spawns(self) -> None:
        for banned in ("Command::new", "spawn_command", "TcpStream"):
            self.assertNotIn(banned, self.remote)
        self.assertIn("peers::connect(host, port, &script, bootstrap)", self.remote)
        self.assertIn('".omher").join("remote.json")', self.remote)

    def test_the_installer_refuses_and_starts_nothing_in_remote_mode(self) -> None:
        fn = self.lib[self.lib.index("async fn install_engine("):]
        fn = fn[: fn.index("\n}\n")]
        self.assertLess(fn.index("refuse_local_hermes_in_remote(&shell.remote)?;"), fn.index("setup::run_install("))
        # the end of an install decides under the link's lock whether the local bridge starts
        self.assertIn("remote::after_install(&shell.remote, &shell.bridge,", fn)
        self.assertNotIn("shell.bridge.start(", fn)
        after = self.remote[self.remote.index("pub fn after_install("):]
        after = after[: after.index("\n}\n")]
        self.assertIn("remote.inner.lock()", after)
        self.assertLess(after.index("if g.mode.is_some()"), after.index("bridge.start("))

    def test_the_page_sends_no_folder_or_file_of_this_computer_in_remote_mode(self) -> None:
        store = (UI_SRC / "state" / "store.ts").read_text(encoding="utf-8")
        for op in ("folder.open", "folder.resume"):
            at = store.index(f'bridge.request("{op}"')
            self.assertIn('if (remoteOnly()) throw new Error(tr("remote.noFolderChat"));', store[at - 200: at])
        # each place that attaches a file refuses first: a send, a held send, a message moved to a thread (Send there)
        self.assertEqual(store.count('if (remoteOnly()) throw new Error(tr("remote.noFiles"));'), 3)
        self.assertEqual(store.count('bridge.request("chat.attach"'), 3)
        # a thread's composer offers no file on a server either, as the main chat's does
        thread = (UI_SRC / "threads" / "ThreadChat.tsx").read_text(encoding="utf-8")
        self.assertIn("onSendFiles={serverMode ? undefined :", thread)
        sessions = (UI_SRC / "sessions" / "sessions.ts").read_text(encoding="utf-8")
        self.assertIn("Promise.all([store().resumed, modeKnown()])", sessions)
        chat = (UI_SRC / "chat" / "Chat.tsx").read_text(encoding="utf-8")
        self.assertIn("onSendFiles={remote ? undefined :", chat)

    def test_the_shell_choke_point_guards_every_local_hermes_command(self) -> None:
        self.assertIn('const LOCAL_HERMES_COMMANDS: [&str; 5] = ["install_engine", "open_hermes_auth", "open_hermes_sign_in", "open_hermes_gateway_setup", "session_start"];', self.lib)
        for name in ("install_engine", "open_hermes_auth", "open_hermes_sign_in", "open_hermes_gateway_setup", "session_start"):
            fn = self.lib[self.lib.index(f"async fn {name}("):]
            fn = fn[: fn.index("\n}\n")]
            self.assertIn("refuse_local_hermes_in_remote(&shell.remote)?;", fn, name)
        self.assertIn("let local_hermes = refuse_local_hermes_in_remote(&shell.remote).is_ok();", self.lib)
        self.assertNotIn("no_install_in_remote_mode", self.remote)

    def test_the_page_choke_point_is_the_one_send(self) -> None:
        bridge = (UI_SRC / "lib" / "bridge.ts").read_text(encoding="utf-8")
        req = bridge[bridge.index("  request<K extends Op>("):]
        req = req[: req.index("\n  }\n")]
        self.assertLess(req.index("remoteRefusal(op,"), req.index("ws.send("))
        ops = (UI_SRC / "lib" / "remoteOps.ts").read_text(encoding="utf-8")
        self.assertIn("export const REMOTE_OPS: Record<PageOp, OpRule> = {", ops)
        for op, rule in (("folder.open", "never"), ("folder.resume", "never"), ("chat.attach", "never"), ("cli.title", "never")):
            self.assertIn(f'"{op}": {{ send: "{rule}"', ops)
        for op, field in (("bots.set_avatar", "data"), ("runs.cli", "cwd"), ("thread.create", "cwd"), ("thread.project", "cwd")):
            self.assertIn(f'"{op}": {{ send: "without", field: "{field}"', ops)
        # the page writes to a bridge socket in one place only (lib/bridge.ts); rule 99's opt-in GPT-Live WebRTC
        # DataChannel (`oai-events` in chat/voice/voiceLive.ts) is the sole other `.send(JSON.stringify(` call and is
        # gated by `voice.live_session` being refused in remoteOps.ts.
        sends = sorted(p.relative_to(UI_SRC).as_posix() for p in UI_SRC.rglob("*.ts*")
                       if ".test." not in p.name and ".send(JSON.stringify(" in p.read_text(encoding="utf-8"))
        self.assertEqual(sends, ["chat/voice/voiceLive.ts", "lib/bridge.ts"])

    def test_startup_in_remote_mode_starts_no_bridge_and_no_peers(self) -> None:
        start = self.lib.index("match remote::read_mode(&home) {")
        arm = self.lib[start: self.lib.index("None =>", start)]
        self.assertIn("bridge.stop();", arm)
        self.assertIn("remote.start(mode, None);", arm)
        self.assertNotIn("bridge.start(", arm)
        self.assertNotIn("start_all", arm)

    def test_peer_link_commands_refuse_in_remote_mode(self) -> None:
        for cmd in ("async fn peers_check(", "async fn peers_add(", "async fn peers_retry("):
            body = self.lib[self.lib.index(cmd):]
            body = body[: body.index("\n}\n")]
            self.assertIn("no_peer_links_in_remote_mode(&shell.remote)", body, cmd)


class PeerPlatformsThroughTheirOwnBridge(unittest.TestCase):
    """Rule 45: a bot on another computer shows its platforms as that computer's own bridge read them: asked over the
    link with the bare op and nothing in it, once per interval, never per bot through `PEER_FORWARD`; the answer is
    checked again on this side by the same field checks as `omh`'s own; nothing of it is kept outside memory."""

    RULE_45 = (
        "45. For a bot on another computer (rule 31) its sidebar row and its page show its messaging platforms as that"
        " computer's own omher bridge reads them there under rule 43.",
        "with the bare op `bots.platforms` and nothing in it: no path, command, Hermes root, argv or `fresh` from the"
        " page or from this computer reaches it, and the page's Read again never reaches that computer.",
        "That bridge picks its own Hermes root and runs rule 43's one `omh` read through its own `run_omh_read` and"
        " `OMH_READS`, under rule 43's limits, and answers from its own rule 43 cache.",
        "That bridge serves only the one link that started it, so within one link asks run `omh` there no more often"
        " than that cache allows",
        "a requester that ignored this could make the other computer run its read at most once per reconnect, bounded by"
        " the desktop shell's reconnect backoff, not by the 30 seconds.",
        "This computer asks each computer at most once every 30 seconds (2 minutes after an answer it could not use), and"
        " asks that overlap share one; a peer cannot make this computer run `omh`: its own rule 43 cache holds whatever a"
        " peer does. `bots.platforms` stays out of `PEER_FORWARD`, so an ask that names one bot there is refused, not"
        " sent.",
        "What comes back is checked again here as if it were `omh`'s own answer (`peer_platform_rows`):",
        "nothing else kept: no `fix` text, no link (the Discord Developer Portal stays the page's own constant) and none"
        " of that computer's own peers. It is held in memory with the link and never written to disk, logged or sent"
        " anywhere else.",
        "is shown as cannot tell, never as connected or as not connected.",
        "with the same 10-minute threshold for a reconnect (`ROW_RECONNECT_MS`),",
        "This computer never waits for that computer's answer: `bots.platforms` answers at once with the rows of the bots"
        " here and, for each computer, the last answer it checked (cannot tell when there is none) while the ask runs in"
        " the background for at most 25 seconds (`PEER_PLATFORMS_TIMEOUT`);",
        "This follows the owner's request (2026-11-24) to do what was left after rule 43, which named this read as"
        " needing a rule of its own.",
    )

    @classmethod
    def setUpClass(cls) -> None:
        cls.source, cls.tree, cls.fns = _bridge_ast()

    def _const(self, name: str):
        return next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                    and any(isinstance(t, ast.Name) and t.id == name for t in n.targets))

    def test_the_doc_states_rule_45(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for sentence in self.RULE_45:
            self.assertIn(_flat(sentence), text)

    def test_peer_forward_is_unchanged_and_never_carries_the_read(self) -> None:
        forward = ast.literal_eval(self._const("PEER_FORWARD").args[0])
        self.assertNotIn("bots.platforms", forward)
        self.assertNotIn("bots.templates", forward)
        # no op a peer's bot forwards reaches an `omh` read, through its handler or anything it calls
        ops = next(n.value for n in ast.walk(self.tree) if isinstance(n, ast.Assign)
                   and ast.unparse(n.targets[0]) == "self.ops")
        handlers = {k.value: v.attr for k, v in zip(ops.keys, ops.values)}
        for op in forward:
            self.assertEqual(self._reaches_omh(self.fns, handlers[op]), None, op)
        # the walk itself: a handler that reaches the runner one helper deep is caught
        toy = ast.parse("def run_omh_read(): pass\n"
                        "def helper(): run_omh_read()\n"
                        "class B:\n    def op_x(self): return self._h()\n    def _h(self): return helper()\n")
        toy_fns = {n.name: n for n in ast.walk(toy) if isinstance(n, ast.FunctionDef)}
        self.assertEqual(self._reaches_omh(toy_fns, "op_x"), "helper")

    OMH_REACH = ("run_omh_read", "_run_omh", "omh_path", "omh_read_argv", "PlatformStates", "self.platforms", "_peer_platforms",
                 "_ask_peer_platforms")

    @classmethod
    def _reaches_omh(cls, fns: dict, start: str) -> str | None:
        """The first function, *start* or one it calls (by name, any depth, within this module), whose body names
        rule 43's runner or cache; None when none does."""
        seen, todo = set(), [start]
        while todo:
            name = todo.pop()
            if name in seen or name not in fns:
                continue
            seen.add(name)
            fn = fns[name]
            body = ast.unparse(ast.Module(body=fn.body, type_ignores=[]))
            if any(bad in body for bad in cls.OMH_REACH) and name not in ("run_omh_read",):
                return name
            for c in ast.walk(fn):
                if isinstance(c, ast.Call):
                    f = c.func
                    todo.append(f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", ""))
                if isinstance(c, ast.Name) and c.id == "run_omh_read":
                    return name
        return None

    def test_the_one_ask_carries_no_argument_and_shares_one_per_interval(self) -> None:
        # the only `bots.platforms` sent over a link, its params a literal empty dict: nothing from the page or a caller
        sends = [c for c in ast.walk(self.tree) if isinstance(c, ast.Call) and ast.unparse(c.func).endswith(".call")
                 and c.args and isinstance(c.args[0], ast.Constant) and c.args[0].value == "bots.platforms"]
        self.assertEqual(len(sends), 1)
        self.assertEqual(ast.unparse(sends[0]), "link.call('bots.platforms', {}, PEER_PLATFORMS_TIMEOUT)")
        self.assertIn(sends[0], list(ast.walk(self.fns["_ask_peer_platforms"])))
        ask = ast.unparse(self.fns["_ask_peer_platforms"])
        self.assertIn("bots = peer_platform_rows(out)", ask)
        for bad in ("self.platforms", "run_omh_read", "omh_path", "write", "open(", "log.", "json.dump"):
            self.assertNotIn(bad, ask, bad)
        cache = ast.unparse(self.fns["_peer_platforms"])
        self.assertIn("if not link.connected:", cache)
        self.assertIn("PLATFORMS_TTL if link.platforms['available'] else PLATFORMS_TTL_MISS", cache)
        self.assertIn("if link.platforms_ask is None or link.platforms_ask.done():", cache)
        self.assertIn("return link.platforms or {'available': False, 'why': 'unasked', 'bots': {}}", cache)
        self.assertNotIn("await asyncio", cache)  # never waits on the peer's ask
        self.assertIn("link.platforms, link.platforms_at = (old.platforms, old.platforms_at)",
                      ast.unparse(self.fns["op_peers_attach"]))
        self.assertIn("await self.emit('platforms.update', '')", ast.unparse(self.fns["_peer_lost"]))
        # only this computer raises it: a peer's own `platforms.update` is dropped, never passed on
        self.assertIn("if event == 'platforms.update':\n        return", ast.unparse(self.fns["_peer_event"]))
        self.assertIn("await self.emit('platforms.update', '')", ask)
        self.assertNotIn("fresh", cache)
        op = ast.unparse(self.fns["op_bots_platforms"])
        self.assertIn("asyncio.to_thread(self.platforms.read, p.get('fresh') is True)", op)
        self.assertIn("self._peer_platforms(link) for link in links", op)
        self.assertIn("PEER_PLATFORMS_TIMEOUT = OMH_READ_TIMEOUT + PEER_LIST_TIMEOUT", self.source)

    def test_the_receiving_side_checks_the_answer_with_the_local_fields(self) -> None:
        check = ast.unparse(self.fns["peer_platform_rows"])
        self.assertIn("out.get('available') is not True", check)
        self.assertIn("itertools.islice(out['bots'].items(), 256)", check)
        self.assertIn("PEER_BOT.fullmatch(name)", check)
        self.assertIn("bots[name] = _platform_entry(bot)", check)
        # one field check for both sides: `omh`'s answer here and a peer's answer
        users = sorted(n for n, f in self.fns.items() if n != "_platform_entry"
                       and any(isinstance(c, ast.Name) and c.id == "_platform_entry" for c in ast.walk(f)))
        self.assertEqual(users, ["peer_platform_rows", "platform_rows"])
        entry = ast.unparse(self.fns["_platform_entry"])
        for pin in ("PLATFORM_STATUSES", "PLATFORM_NAME.fullmatch", "PLATFORM_TIME.fullmatch", "PLATFORM_TOKEN.fullmatch",
                    "PLATFORM_RESTART.fullmatch", "PLATFORM_INTENTS", "_platform_text(row.get(k), n)", "PLATFORM_LOGS",
                    "if len(rows) >= 32:"):
            self.assertIn(pin, entry, pin)
        self.assertNotIn("'fix'", entry)
        text = ast.unparse(self.fns["_platform_text"])
        self.assertIn("PLATFORM_ESCAPES.sub", text)
        self.assertIn("unicodedata.category(ch) not in ('Cc', 'Cf')", text)

    def test_the_page_reads_a_peer_bot_from_its_own_computers_answer(self) -> None:
        helpers = (UI_SRC / "platforms" / "platforms.ts").read_text(encoding="utf-8")
        section = (UI_SRC / "platforms" / "PlatformSection.tsx").read_text(encoding="utf-8")
        row = (UI_SRC / "sidebar" / "BotRow.tsx").read_text(encoding="utf-8")
        self.assertIn("const there = read?.peers?.[peer];", helpers)
        self.assertIn('if (!there) return { available: false, entry: undefined, peer, bare, why: "unasked" };', helpers)
        self.assertIn("const r = botRead(read, bot);", helpers)  # the row's notConnected
        self.assertIn("<RowPlatforms bot={bot.name} read={platforms} />", row)
        self.assertIn('data-testid="pf-peer-cannot-tell"', section)
        self.assertIn("openExternal(DISCORD_PORTAL)", section)  # the portal link is the page's own constant
        for text in (helpers, section):
            for bad in ("bridge.request", "localStorage", "sessionStorage", "console.", "dangerouslySetInnerHTML", "href={p.",
                        "openExternal(p."):
                self.assertNotIn(bad, text, bad)


class NewBotThroughHermesOwnCreate(unittest.TestCase):
    """Rule 44: Add bot › New bot makes a profile only through one fixed `hermes -p default profile create <name>
    --no-alias` on a press, the name checked by Hermes' own rule and the disk first and the outcome read from the folder
    Hermes made; the gallery reads OMH's templates through one more entry of rule 43's `OMH_READS` table; a template
    reaches the new bot as one message built from its id."""

    ADDBOT = ROOT / "apps" / "omher" / "src" / "addbot"

    @classmethod
    def setUpClass(cls) -> None:
        cls.src, cls.tree, cls.fns = _bridge_ast()

    def _body(self, name: str) -> str:
        fn = self.fns[name]
        return ast.unparse(ast.Module(body=fn.body[1:] if ast.get_docstring(fn) else fn.body, type_ignores=[]))

    def _const(self, name: str):
        return next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                    and any(getattr(t, "id", "") == name for t in n.targets))

    def _callers(self, name: str) -> list[str]:
        return sorted(n for n, f in self.fns.items() if n != name
                      and any(isinstance(c, ast.Name) and c.id == name for c in ast.walk(f)))

    def test_one_fixed_argv_with_hermes_own_name_rule(self) -> None:
        body = self._body("profile_create_argv")
        self.assertIn("not PROFILE_ID.fullmatch(name) or name in PROFILE_RESERVED", body)
        # the fixed argv, then only the two optional flags, the role one checked element after its flag
        self.assertIn("argv = [hermes, '-p', 'default', 'profile', 'create', name, '--no-alias']\n"
                      "if isolated_auth:\n    argv.append('--isolated-auth')\n"
                      "if line is not None:\n    argv += ['--description', line]\nreturn argv", body)
        self.assertIn("line = profile_description(description)", body)
        self.assertIn("if line != description:", body)
        flags = {c.value for c in ast.walk(self.fns["profile_create_argv"]) if isinstance(c, ast.Constant)
                 and isinstance(c.value, str) and c.value.startswith("--")}
        self.assertEqual(flags, {"--no-alias", "--isolated-auth", "--description"})
        # the role line: one line, no control character, at most 200 characters, never a leading `-`
        desc = self._body("profile_description")
        self.assertIn("if _CONTROL.search(text):", desc)
        self.assertIn("if len(line) > PROFILE_DESCRIPTION_MAX:", desc)
        self.assertIn("if line.startswith('-'):", desc)
        self.assertEqual(ast.literal_eval(self._const("PROFILE_DESCRIPTION_MAX")), 200)
        # hermes_cli/profiles.py `_RESERVED_NAMES`; `default` is the main profile and can never be created
        self.assertEqual(ast.literal_eval(self._const("PROFILE_RESERVED").args[0]),
                         {"hermes", "default", "test", "tmp", "root", "sudo"})
        self.assertEqual(ast.literal_eval(self._const("PROFILE_ID").args[0]), "[a-z0-9][a-z0-9_-]{0,63}")
        # the only list naming `profile` and `create` is this one, and only its runner builds it
        lists = {n for n, f in self.fns.items() for lst in ast.walk(f) if isinstance(lst, ast.List)
                 and {"profile", "create"} <= {c.value for c in lst.elts if isinstance(c, ast.Constant)}}
        self.assertEqual(lists, {"profile_create_argv"})
        self.assertEqual(self._callers("profile_create_argv"), ["run_hermes_profile_create"])
        self.assertEqual(self._body("run_hermes_profile_create"),
                         "return _run_hermes_argv(profile_create_argv(hermes, name, description, isolated_auth), home, timeout)")
        self.assertEqual(self._callers("run_hermes_profile_create"), ["op_bots_create"])
        # above Hermes' 300 s gateway create (profile_provision_gateway.py CREATE_RPC_TIMEOUT)
        self.assertEqual(ast.literal_eval(self._const("PROFILE_CREATE_TIMEOUT")), 330.0)
        # the profiles `omh apply` refuses, read from OMH's own install code (src/install/skill_registration.py
        # `hermes_profile_dirs` leaves out TUI_PROFILE): a name there never gets OMH's skills
        from _local_package import load_local_package

        load_local_package()
        from omh.skin_pack import TUI_PROFILE

        self.assertEqual(ast.literal_eval(self._const("OMH_PROFILES").args[0]), {TUI_PROFILE})
        self.assertIn("if entry.name != TUI_PROFILE",
                      (ROOT / "src" / "install" / "skill_registration.py").read_text(encoding="utf-8"))
        for flag in ("--clone", "--clone-all", "--clone-from", "--no-skills", "--clone-channels", "--yes"):
            self.assertNotIn(f"'{flag}'", ast.unparse(self.fns["profile_create_argv"]), flag)

    def test_omh_apply_runs_once_for_the_bot_just_made(self) -> None:
        self.assertEqual(self._callers("run_omh_apply"), ["op_bots_create"])
        self.assertEqual(ast.literal_eval(self._const("OMH_APPLY_TIMEOUT")), 120.0)
        run, body = self._body("run_omh_apply"), self._body("op_bots_create")
        self.assertIn("if not PROFILE_ID.fullmatch(name):", run)
        self.assertIn("_run_omh([omh, '--hermes-home', str(home), 'apply', '--profile', name, '--json'], OMH_APPLY_TIMEOUT)", run)
        self.assertLess(body.index("new_profile_confirmed, self.home, name, code, output"), body.index("run_omh_apply, omh, self.home, name"))

    def test_a_press_checks_the_name_and_the_disk_first_and_reads_the_folder_back(self) -> None:
        body = self._body("op_bots_create")
        order = ["refusal = await asyncio.to_thread(new_profile_refusal, self.home, name)", "raise BridgeError(*refusal)",
                 "if self._creating:", "hermes = hermes_path()",
                 "run_hermes_profile_create, hermes, name, self.home, PROFILE_CREATE_TIMEOUT",
                 "if await asyncio.to_thread(new_profile_confirmed, self.home, name, code, output):"]
        at = [body.index(part) for part in order]
        self.assertEqual(at, sorted(at))
        refusal = self._body("new_profile_refusal")
        self.assertIn("os.path.lexists(home / 'profiles' / name)", refusal)
        made = self._body("new_profile_made")
        self.assertIn("not path.is_symlink() and path.is_dir() and (path / 'config.yaml').is_file()", made)
        # ok only when Hermes said it finished; anything else on disk or a stop is unconfirmed and sends nothing
        self.assertIn("if await asyncio.to_thread(new_profile_confirmed, self.home, name, code, output):", body)
        self.assertIn("'outcome': 'unconfirmed'", body)
        confirmed = self._body("new_profile_confirmed")
        self.assertIn("code == 0 and f\"Profile '{name}' created at\" in (output or '') and new_profile_made(home, name)",
                      confirmed)
        # rule 44's ops stay on this computer: never forwarded to another computer's bridge
        forward = self._const("PEER_FORWARD")
        names = {c.value for c in ast.walk(forward) if isinstance(c, ast.Constant)}
        self.assertNotIn("bots.create", names)
        self.assertNotIn("bots.templates", names)
        # the bridge takes the name, the role line and the login choice and nothing else: no clone source, path or other
        # flag reaches Hermes; both are checked before the name and the disk, so a refused one runs nothing
        self.assertEqual(re.findall(r"p\.get\('(\w+)'", body), ["name", "description", "isolated_auth"])
        self.assertIn("description = profile_description(p.get('description'))", body)
        self.assertIn("if not isinstance(isolated_auth, bool):", body)
        self.assertLess(body.index("profile_description(p.get('description'))"), body.index("new_profile_refusal"))

    def test_the_gallery_reads_omh_through_rule_43s_runner(self) -> None:
        table = ast.literal_eval(self._const("OMH_READS"))
        self.assertEqual(table["bot_templates"], ("profile", "bot-templates", "--json"))
        body = self._body("op_bots_templates")
        self.assertIn("omh = omh_path()", body)
        self.assertIn("bot_template_rows(await asyncio.to_thread(run_omh_read, omh, self.home, 'bot_templates'))", body)
        self.assertEqual(self._callers("bot_template_rows"), ["op_bots_templates"])
        # what OMH answers is the catalog the core CLI prints for exactly that argv, after `--hermes-home <root>`
        from _local_package import load_local_package

        load_local_package()
        from omh.commands.main import build_parser

        args = build_parser().parse_args(["--hermes-home", "/tmp/h", *table["bot_templates"]])
        self.assertEqual(args.func.__name__, "cmd_profile_bot_templates")
        self.assertIn("BOT_TEMPLATE_CATALOG = 'bot_template_catalog/v1'", ast.unparse(self.tree))
        # no prompt, persona or message text from OMH is kept: the page builds the one message itself
        row = self._body("_template_row")
        for kept_out in ("prompt", "persona_seed", "apply_message"):
            self.assertNotIn(f"'{kept_out}'", row, kept_out)

    def test_the_page_sends_one_message_built_from_the_id_and_the_same_name_rule(self) -> None:
        from omh.catalogs.bot_templates import apply_message

        ts = (self.ADDBOT / "templates.ts").read_text(encoding="utf-8")
        self.assertIn('export const APPLY_SKILL = "omh-bot-template";', ts)
        literal = re.search(r"return `(/\$\{APPLY_SKILL\} [^`]*?\\`\$\{templateId\}\\`[^`]*)`;", ts).group(1)
        rendered = literal.replace("${APPLY_SKILL}", "omh-bot-template").replace("${templateId}", "pr-review").replace("\\`", "`")
        self.assertEqual(rendered, apply_message("pr-review"))
        self.assertIn("export const PROFILE_NAME = /^[a-z0-9][a-z0-9_-]{0,63}$/;", ts)
        self.assertIn('["hermes", "default", "test", "tmp", "root", "sudo"]', ts)
        self.assertIn('export const OMH_PROFILES: readonly string[] = ["omh-tui"];', ts)
        # the page says, before Create, that the new bot takes the main bot's keys, sign-ins and model
        en = (ROOT / "apps" / "omher" / "src" / "i18n" / "en.ts").read_text(encoding="utf-8")
        self.assertIn('"ab.mirror": "The new bot copies the main bot\'s API keys and model (Hermes\' default).",', en)
        newbot = (self.ADDBOT / "NewBot.tsx").read_text(encoding="utf-8")
        self.assertIn('{t("ab.mirror")}', newbot)
        # owner, 2026-11-30: the dialog has no Logins and no Connect row, never sends isolated_auth, opens no terminal
        for gone in ("isolated_auth", "separate", "openGatewaySetup", "nb.logins", "nb.connect\"", "addbot-logins", "addbot-connect-"):
            self.assertNotIn(gone, newbot, gone)
        # one send in the whole Add bot code, sendOnce; a template's line only after rule 19's skill read shows the skill
        sends = {p.name: p.read_text(encoding="utf-8").count("sendTo(") for p in self.ADDBOT.glob("*.ts*")
                 if ".test." not in p.name}
        self.assertEqual({k: v for k, v in sends.items() if v}, {"pending.ts": 1})
        pending = (self.ADDBOT / "pending.ts").read_text(encoding="utf-8")
        self.assertIn('const text = [applyMessage(template), rest].filter(Boolean).join(" ");', pending)
        self.assertIn("await store.actions.sendTo(bot, text);", pending)
        self.assertIn('b.request("skills.list", { bot })', pending)
        self.assertIn("skills.some((s) => s.name === APPLY_SKILL)", pending)
        # the skill check first, then the send, and the pending offer cleared only after a send that went out
        at = [pending.index(x) for x in ("if (!(await hasApplySkill(bot)", "if (!(await sendOnce(bot, text)))", "clearPendingTemplate(bot);\n  return true;")]
        self.assertEqual(at, sorted(at))
        # New bot sends at most one first message: the template's line with the role and style after it, or the role
        # and style alone, built from fixed sentences with the person's text quoted (roleMessage)
        self.assertEqual(newbot.count("applyTemplate(bot, template, text)"), 1)
        self.assertEqual(newbot.count("sendOnce(bot, text)"), 1)
        self.assertIn("if (template && skill) sent = await applyTemplate(bot, template, text);\n      else {", newbot)
        ts = (self.ADDBOT / "templates.ts").read_text(encoding="utf-8")
        self.assertIn("parts.push(`Your role: ${quoted(r)}.`);", ts)
        # bots.create carries the name and the role line only
        self.assertIn('b.request("bots.create", createParams(name, roleLine))', newbot)
        self.assertIn("return { name, ...(line ? { description: line } : {}) };", ts)
        self.assertNotIn("isolated_auth: true", ts)


class DeleteBotThroughHermesOwnDelete(unittest.TestCase):
    """Rule 76: Delete bot runs only Hermes' own `hermes -p default profile delete -y <name>` through rule 41's runner,
    on the person's typed confirmation, the bot from the bridge's own list; refused for default, a running gateway, a
    turn, a peer bot and a server; the outcome read from the folder Hermes removed; omher removes no file itself."""

    BOTS = ROOT / "apps" / "omher" / "src" / "bots"

    @classmethod
    def setUpClass(cls) -> None:
        cls.src, cls.tree, cls.fns = _bridge_ast()

    def _body(self, name: str) -> str:
        fn = self.fns[name]
        return ast.unparse(ast.Module(body=fn.body[1:] if ast.get_docstring(fn) else fn.body, type_ignores=[]))

    def _const(self, name: str):
        return next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                    and any(getattr(t, "id", "") == name for t in n.targets))

    def _callers(self, name: str) -> list[str]:
        return sorted(n for n, f in self.fns.items() if n != name
                      and any(isinstance(c, ast.Name) and c.id == name for c in ast.walk(f)))

    def test_rule_10_lists_the_delete_among_the_hermes_commands(self) -> None:
        # verify F4: rule 10 names every Hermes command the bridge runs, the delete with its own rule number among them
        rule10 = next(ln for ln in DOC.read_text(encoding="utf-8").splitlines() if ln.startswith("10. "))
        listed = rule10.split("the Hermes commands of ", 1)[1].split(", the only program the bridge runs is `git`", 1)[0]
        self.assertEqual(listed,
                         "rules 29 (`hermes -p <profile> gateway restart --detach`), 41 (`hermes -p <bot> mcp"
                         " install|login|remove <name>`), 44 (`hermes -p default profile create <name> --no-alias`), 52"
                         " (`hermes computer-use` and `hermes tools enable|disable computer_use`), 71 (`hermes -p <bot> config"
                         " set fallback_providers <list>`), 123 (`hermes -p <bot> config set agent.clarify_timeout <seconds>`), 73"
                         " (`hermes -p <bot> auth list`), 74 (`hermes kanban"
                         " list|show|comment|unblock`), 109 (`hermes kanban create`), 76 (`hermes -p default profile delete -y <name>`), 78 (`hermes -p"
                         " default config get gateway.profile_routes --json` and `hermes -p default config set"
                         " gateway.profile_routes <list>`) and 105 (`hermes -p default machines --help`, `hermes -p"
                         " default machines list --json` and `hermes -p default machines add|allow|deny`), rules 126's and 127's reads of a bot's settings with Hermes' own Python (a fixed script each), and the"
                         " read-only `omh` of rules 43, 44 and 77")  # 105: Hermes named machines
        argv = ast.unparse(self.fns["profile_delete_argv"])
        self.assertIn("[hermes, '-p', 'default', 'profile', 'delete', '-y', name]", argv)

    def test_one_fixed_argv_the_name_one_checked_element(self) -> None:
        body = self._body("profile_delete_argv")
        self.assertIn("not PROFILE_ID.fullmatch(name) or name in PROFILE_RESERVED", body)
        self.assertIn("return [hermes, '-p', 'default', 'profile', 'delete', '-y', name]", body)
        # the only list naming `profile` and `delete` is this one, and only its runner builds it
        lists = {n for n, f in self.fns.items() for lst in ast.walk(f) if isinstance(lst, ast.List)
                 and {"profile", "delete"} <= {c.value for c in lst.elts if isinstance(c, ast.Constant)}}
        self.assertEqual(lists, {"profile_delete_argv"})
        self.assertEqual(self._callers("profile_delete_argv"), ["run_hermes_profile_delete"])
        self.assertEqual(self._body("run_hermes_profile_delete"),
                         "return _run_hermes_argv(profile_delete_argv(hermes, name), home, timeout)")
        self.assertEqual(self._callers("run_hermes_profile_delete"), ["op_bots_delete"])
        self.assertEqual(ast.literal_eval(self._const("PROFILE_DELETE_TIMEOUT")), 60.0)

    def test_a_press_checks_the_typed_name_the_bot_the_gateway_and_a_turn_first(self) -> None:
        body = self._body("op_bots_delete")
        self.assertEqual(re.findall(r"p\.get\('(\w+)'", body), ["bot", "confirm"])
        order = ["if not isinstance(name, str) or not PROFILE_ID.fullmatch(name):", "bot = self._bot(name)",
                 "if bot['is_default'] or name in PROFILE_RESERVED:", "if not isinstance(confirm, str) or confirm != name:",
                 "if name in self._deleting:", "_hermes_gateway_pid, bot['path']",
                 "conn.in_turn or any((f.in_turn for f in conn.folders.values()))", "hermes = hermes_path()",
                 "run_hermes_profile_delete, hermes, name, self.home, PROFILE_DELETE_TIMEOUT",
                 "if await asyncio.to_thread(profile_deleted, self.home, name, code, output):"]
        at = [body.index(part) for part in order]
        self.assertEqual(at, sorted(at))
        done = self._body("profile_deleted")
        self.assertIn("code == 0", done)
        self.assertIn("Profile '{name}' deleted.", done)
        self.assertIn("not os.path.lexists(home / 'profiles' / name)", done)
        # omher removes no file itself: the op and its helpers name no file removal
        for fn in ("op_bots_delete", "profile_delete_argv", "profile_deleted", "run_hermes_profile_delete"):
            text = ast.unparse(self.fns[fn])
            for word in ("rmtree", "unlink", "os.remove", "rmdir", "shutil"):
                self.assertNotIn(word, text, f"{fn}: {word}")

    def test_never_forwarded_to_another_computer_and_refused_on_a_server(self) -> None:
        forward = {c.value for c in ast.walk(self._const("PEER_FORWARD")) if isinstance(c, ast.Constant)}
        self.assertNotIn("bots.delete", forward)
        refused = {c.value for c in ast.walk(self._const("PEER_REFUSED")) if isinstance(c, ast.Constant)}
        self.assertIn("bots.delete", refused)
        ops = (UI_SRC / "lib" / "remoteOps.ts").read_text(encoding="utf-8")
        self.assertIn('"bots.delete": { send: "never", key: DELETE,', ops)

    def test_the_page_sends_the_typed_name_and_offers_delete_only_where_it_may(self) -> None:
        spec = (self.BOTS / "spec.ts").read_text(encoding="utf-8")
        self.assertIn("return typed.length > 0 && typed === name;", spec)
        self.assertIn('if (bot.is_default || bot.name === "default") return "default";', spec)
        self.assertIn('if (bot.host || bot.name.includes(":")) return "remote_bot";', spec)
        self.assertIn('if (opts.server) return "server";', spec)
        dialog = (self.BOTS / "DeleteBot.tsx").read_text(encoding="utf-8")
        self.assertIn('b.request("bots.delete", { bot: bot.name, confirm: typed })', dialog)
        self.assertIn("const ok = confirmMatches(typed, bot.name) && !block && !busy;", dialog)
        # the one place the page names the op (besides the protocol and rule 47's audit table)
        hits = sorted(p.relative_to(UI_SRC).as_posix() for p in UI_SRC.rglob("*.ts*")
                      if ".test." not in p.name and '"bots.delete"' in p.read_text(encoding="utf-8"))
        self.assertEqual(hits, ["bots/DeleteBot.tsx", "lib/protocol.ts", "lib/remoteOps.ts"])
        # the edits a bot page sends are one message each, fixed sentences with the person's line quoted
        self.assertIn("Your role is now: ${quoted(r)}.", spec)
        self.assertIn("Speak in this style from now on: ${line}.", spec)

class RouteAssignThroughHermesOwnConfig(unittest.TestCase):
    """Rule 78: Where to reply changes one route only through two fixed Hermes argv (`config get ... --json` and
    `config set ... <list>`), comparing before the write and reading back after it; never forwarded, refused on a
    server. Rule 10 lists every Hermes command the bridge runs (F4)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.src, cls.tree, cls.fns = _bridge_ast()

    def _body(self, name: str) -> str:
        fn = self.fns[name]
        return ast.unparse(ast.Module(body=fn.body[1:] if ast.get_docstring(fn) else fn.body, type_ignores=[]))

    def _const(self, name: str):
        return next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                    and any(getattr(t, "id", "") == name for t in n.targets))

    def _callers(self, name: str) -> list[str]:
        return sorted(n for n, f in self.fns.items() if n != name
                      and any(isinstance(c, ast.Name) and c.id == name for c in ast.walk(f)))

    def test_exactly_the_two_argv_forms(self) -> None:
        self.assertEqual(ast.literal_eval(self._const("ROUTES_KEY")), "gateway.profile_routes")
        self.assertEqual(ast.literal_eval(self._const("ROUTES_TIMEOUT")), 60.0)
        self.assertIn("return [hermes, '-p', 'default', 'config', 'get', ROUTES_KEY, '--json']", self._body("routes_get_argv"))
        body = self._body("routes_set_argv")
        self.assertIn("return [hermes, '-p', 'default', 'config', 'set', ROUTES_KEY, json.dumps(routes, ensure_ascii=False,"
                      " separators=(',', ':'), allow_nan=False)]", body)
        self.assertIn("if Path(hermes).suffix.lower() in ('.cmd', '.bat'):", body)
        self.assertEqual(self._body("run_hermes_routes_get"), "return _run_hermes_argv(routes_get_argv(hermes), home, timeout)")
        self.assertEqual(self._body("run_hermes_routes_set"), "return _run_hermes_argv(routes_set_argv(hermes, routes), home, timeout)")
        self.assertEqual(self._callers("routes_get_argv"), ["run_hermes_routes_get"])
        self.assertEqual(self._callers("routes_set_argv"), ["run_hermes_routes_set"])
        self.assertEqual(self._callers("run_hermes_routes_get"), ["op_bots_routes_set"])
        self.assertEqual(self._callers("run_hermes_routes_set"), ["op_bots_routes_set"])
        # what runs, for a real list: one JSON argument, quotes and a newline inside it
        import importlib.util
        spec = importlib.util.spec_from_file_location("omher_bridge_routes", BRIDGE)
        ob = importlib.util.module_from_spec(spec)
        __import__("sys").modules["omher_bridge_routes"] = ob
        spec.loader.exec_module(ob)
        self.assertEqual(ob.routes_get_argv("/h"), ["/h", "-p", "default", "config", "get", "gateway.profile_routes", "--json"])
        self.assertEqual(ob.routes_set_argv("/h", [{"name": 'a "b"\nc', "chat_id": "C1"}]),
                         ["/h", "-p", "default", "config", "set", "gateway.profile_routes", '[{"name":"a \\"b\\"\\nc","chat_id":"C1"}]'])

    def test_compare_before_write_one_entry_and_a_read_back(self) -> None:
        body = self._body("op_bots_routes_set")
        order = ["bot = self._profile_bot(p)", "if bot['is_default']:", "gateway_of, self.home, who",
                 "if self._routes_busy:", "self._routes_busy = True", "hermes = hermes_path()",
                 "routes_blocked(file_read)", "run_hermes_routes_get, hermes, self.home, ROUTES_TIMEOUT",
                 "if routes_digest(now) != base:", "if now != (file_read['stored'] or []):", "new, _entry = route_change(",
                 "run_hermes_routes_set, hermes, new, self.home, ROUTES_TIMEOUT",
                 "rcode, rout = await asyncio.to_thread(run_hermes_routes_get, hermes, self.home, ROUTES_TIMEOUT)",
                 "if code == 0 and after is not _NO_VALUE and ((after or []) == new):"]
        at = [body.index(part) for part in order]
        self.assertEqual(at, sorted(at))
        self.assertIn("raise BridgeError('changed', 'The routes changed since this page read them; reload.')", body)
        self.assertEqual(sorted(set(re.findall(r"p\.get\('(\w+)'", body))),
                         ["action", "base", "chat", "guild", "index", "owner", "platform"])
        # one entry: every other entry kept as it is, in order
        change = self._body("route_change")
        self.assertIn("return (routes[:index] + routes[index + 1:], None)", change)
        self.assertIn("return (routes + [entry], entry)", change)
        self.assertIn("return (routes[:index] + [entry] + routes[index + 1:], entry)", change)
        # nothing in the op or its helpers writes a file itself
        for fn in ("op_bots_routes_set", "route_change", "profile_routes", "bot_routes", "routes_blocked"):
            text = ast.unparse(self.fns[fn])
            for word in ("write_text", "open(", "_yaml_safe_dump", "unlink", "replace("):
                self.assertNotIn(word, text, f"{fn}: {word}")

    def test_never_forwarded_and_refused_on_a_server(self) -> None:
        forward = {c.value for c in ast.walk(self._const("PEER_FORWARD")) if isinstance(c, ast.Constant)}
        self.assertNotIn("bots.routes_set", forward)
        ops = (UI_SRC / "lib" / "remoteOps.ts").read_text(encoding="utf-8")
        self.assertIn('"bots.routes_set": { send: "never", key: ROUTES,', ops)

    def test_rule_10_lists_every_hermes_command_the_bridge_runs(self) -> None:
        # F4: rule 10's list of Hermes commands names each argv a rule allows (the delete was missing)
        rule10 = next(ln for ln in DOC.read_text(encoding="utf-8").splitlines() if ln.startswith("10. "))
        for cmd in ("`hermes -p <profile> gateway restart --detach`", "`hermes -p <bot> mcp install|login|remove <name>`",
                    "`hermes -p default profile create <name> --no-alias`", "`hermes tools enable|disable computer_use`",
                    "`hermes -p <bot> config set fallback_providers <list>`",
                    "`hermes -p default config get gateway.profile_routes --json`",
                    "`hermes -p default config set gateway.profile_routes <list>`",
                    "`hermes -p <bot> auth list`", "`hermes -p default profile delete -y <name>`"):
            self.assertIn(cmd, rule10)
        # every builder that `_run_hermes_argv` runs is named by a rule in that list
        runners = {"run_hermes_clarify_limit": "123", "run_hermes_computer": "52", "run_hermes_fallback": "71", "run_hermes_mcp": "41",
                   "run_hermes_pool_list": "73", "run_hermes_profile_create": "44", "run_hermes_profile_delete": "76",
                   "run_hermes_routes_get": "78", "run_hermes_routes_set": "78", "run_hermes_machines": "105"}
        self.assertIn("rules 126's and 127's reads of a bot's settings with Hermes' own Python (a fixed script each)", rule10)
        self.assertEqual(ast.unparse(self.fns["keys_probe_argv"].body[-1]),
                         "return [sys.executable, '-c', KEYS_PROBE, str(Path(hermes_cli.__file__).resolve().parent.parent)]")
        self.assertEqual(sorted(n for n, f in self.fns.items() if n not in ("_run_hermes_argv", "run_keys_probe", "run_apps_probe")
                                and any(isinstance(c, ast.Name) and c.id == "_run_hermes_argv" for c in ast.walk(f))),
                         sorted(runners))
        for rule in set(runners.values()):
            self.assertRegex(rule10, rf"\b{rule} \(`hermes")


class HermesNamedMachinesIsRule105(unittest.TestCase):
    """Rule 105: the bots' switch on a Remote machines row reads Hermes' own `machines list --json` (after one
    `machines --help`) and changes one SSH machine only through `machines add ... --no-agent --no-test`, `allow` and `deny`, fixed
    argvs from checked fields through rule 41's runner; never the registry file, never `remove`/`test`, never a peer."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.src, cls.tree, cls.fns = _bridge_ast()

    def _body(self, name: str) -> str:
        fn = self.fns[name]
        return ast.unparse(ast.Module(body=fn.body[1:] if ast.get_docstring(fn) else fn.body, type_ignores=[]))

    def _const(self, name: str):
        return next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                    and any(getattr(t, "id", "") == name for t in n.targets))

    def _callers(self, name: str) -> list[str]:
        return sorted(n for n, f in self.fns.items() if n != name
                      and any(isinstance(c, ast.Name) and c.id == name for c in ast.walk(f)))

    def test_fixed_argvs_from_checked_fields(self) -> None:
        self.assertEqual(ast.literal_eval(self._const("MACHINES_VERBS")), ("help", "list", "add", "allow", "deny"))
        self.assertEqual(ast.literal_eval(self._const("MACHINES_TIMEOUT")),
                         {"help": 20.0, "list": 20.0, "add": 30.0, "allow": 20.0, "deny": 20.0})
        body = self._body("machines_argv")
        for needle in ("if verb not in MACHINES_VERBS:", "base = [hermes, '-p', 'default', 'machines']",
                       "return [*base, '--help']", "return [*base, 'list', '--json']", "if not machines_label_ok(label):",
                       "MACHINE_ID.fullmatch(label)", "return [*base, verb, label]",
                       "PEER_HOST.fullmatch(host)", "if key and (not machines_key_ok(key)):",
                       "return [*base, 'add', label, target, *(['--key', key] if key else []), '--no-agent', '--no-test']"):
            self.assertIn(needle, body)
        for bad in ("remove", "rm", "test", "check", "--hermes-path", "--remote-profile"):
            self.assertNotIn(f"'{bad}'", body, bad)
        lists = {n for n, f in self.fns.items() for lst in ast.walk(f) if isinstance(lst, ast.List)
                 and any(isinstance(c, ast.Constant) and c.value == "machines" for c in lst.elts)}
        self.assertEqual(lists, {"machines_argv"})
        self.assertEqual(self._callers("machines_argv"), ["run_hermes_machines"])
        self.assertEqual(self._body("run_hermes_machines"),
                         "return _run_hermes_argv(machines_argv(hermes, verb, label, host, port, key), home, timeout)")
        self.assertEqual(self._callers("run_hermes_machines"), ["_machines_run"])
        label = self._body("machines_label_ok")
        self.assertIn("1 <= len(label) <= 40", label)
        self.assertIn("not label.startswith('-')", label)
        self.assertIn("os.path.isabs(key)", self._body("machines_key_ok"))

    def test_never_the_registry_file_and_one_change_at_a_time(self) -> None:
        self.assertNotIn("gateway-connection", self.src)
        body = self._body("op_machines_set")
        self.assertLess(body.index("if self._machines_busy:"), body.index("self._machines_busy = True"))
        self.assertIn("before = await self._machines_read(hermes)", body)
        self.assertIn("after = await self._machines_read(hermes)", body)
        self.assertIn("state = bool(row and row['agent_exec'])", body)  # the switch shows Hermes' list, not the exit code
        self.assertIn("if on and had is None:", body)
        self.assertIn("if had is not None:", body)
        self.assertIn("machine_for(before['machines'], label, host, port)", body)
        self.assertIn("machine_for(after['machines'], label, host, port)", body)
        self.assertIn("had['id']", body)
        read = self._body("_machines_read")
        self.assertLess(read.index("'help'"), read.index("'list'"))
        self.assertIn("'why': 'old'", read)

    def test_list_is_a_guarded_read_set_is_not_and_neither_crosses(self) -> None:
        guarded = ast.literal_eval(self._const("GUARDED_READ_OPS").args[0])
        self.assertIn("machines.list", guarded)
        self.assertNotIn("machines.set", guarded)
        forward = {c.value for c in ast.walk(self._const("PEER_FORWARD")) if isinstance(c, ast.Constant)}
        self.assertFalse({"machines.list", "machines.set"} & forward)
        ops = (UI_SRC / "lib" / "remoteOps.ts").read_text(encoding="utf-8")
        self.assertIn('"machines.list": { send: "never", key: HERE,', ops)
        self.assertIn('"machines.set": { send: "never", key: HERE,', ops)


class VoiceThroughHermesOwnAudioRoutes(unittest.TestCase):
    """Rule 54: voice goes through Hermes' own two audio routes on the bot's own gateway, from the bridge only; the page
    sends a bot, a recording's bytes and type, or an answer's text and a part; the ticket is Hermes' own one-use mint;
    no recording or audio is kept and the transcript stays in the draft; a peer bot and a server are refused; on Linux
    only, the shell turns on WebKitGTK's media stream and allows the microphone alone."""

    OPS = ("op_voice_info", "op_voice_transcribe", "op_voice_speak")
    SHELL_ROOT = ROOT / "apps" / "omher" / "src-tauri"

    @classmethod
    def setUpClass(cls) -> None:
        cls.src, cls.tree, cls.fns = _bridge_ast()

    def _body(self, name: str) -> str:
        fn = self.fns[name]
        return ast.unparse(ast.Module(body=fn.body[1:] if ast.get_docstring(fn) else fn.body, type_ignores=[]))

    def _const(self, name: str):
        return next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                    and any(getattr(t, "id", "") == name for t in n.targets))

    def test_the_ops_take_no_url_path_host_or_header_from_the_page(self) -> None:
        read: set[str] = set()
        for name in (*self.OPS, "_profile_bot"):
            for c in ast.walk(self.fns[name]):
                if (isinstance(c, ast.Call) and ast.unparse(c.func) == "p.get" and c.args
                        and isinstance(c.args[0], ast.Constant)):
                    read.add(c.args[0].value)
                if isinstance(c, ast.Subscript) and ast.unparse(c.value) == "p":
                    read.add(ast.unparse(c.slice))
        self.assertEqual(read, {"bot", "data_base64", "mime", "text", "part", "tidy", "prompt_hint"})
        # each op takes its bot through the one helper rule 52's ops use, which checks Hermes' profile id
        for name in self.OPS:
            self.assertIn("bot = self._profile_bot(p)", self._body(name), name)
        self.assertIn("if not PROFILE_ID.fullmatch(bot['name']):", self._body("_profile_bot"))
        # the request is built from the bot the bridge found, Hermes' discovery and mint, and the bridge's own constants
        send = self._body("_voice_send")
        # the page's fields are checked and the body made in the worker thread, then a ticket minted for this request;
        # Hermes' answer is checked in the same thread (a spoken part's audio, `speak_audio`)
        self.assertIn("body = json.dumps(build()).encode('utf-8') if build is not None else None\n    origin, ticket = self.voice_ticket(bot['path'])\n"
                      "    answer = voice_request(origin, which, bot['name'], ticket, body)\n"
                      "    return read(answer) if read else answer", send)
        speak = self._body("op_voice_speak")
        self.assertIn("parts, cut = await asyncio.to_thread(speak_parts, text)", speak)
        self.assertIn("read=speak_audio", speak)
        self.assertIn("return await asyncio.to_thread(exchange)", send)
        self.assertIn("if conn is None or not conn.connected:", send)
        self.assertNotIn("self._conn(", send)
        ops = next(n.value for n in ast.walk(self.tree) if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "self.ops")
        handlers = {k.value: v.attr for k, v in zip(ops.keys, ops.values)}
        self.assertEqual(
            {k: v for k, v in handlers.items() if k.startswith("voice.")},
            {
                "voice.info": "op_voice_info",
                "voice.transcribe": "op_voice_transcribe",
                "voice.speak": "op_voice_speak",
                "voice.live_status": "op_voice_live_status",
                "voice.live_session": "op_voice_live_session",
                "voice.lease": "op_voice_lease",
                "voice.set_mode": "op_voice_set_mode",
                "voice.stt.start": "op_voice_stt_start",
                "voice.stt.chunk": "op_voice_stt_chunk",
                "voice.stt.stop": "op_voice_stt_stop",
                "voice.stt.cancel": "op_voice_stt_cancel",
                "voice.tts.start": "op_voice_tts_start",
                "voice.tts.feed": "op_voice_tts_feed",
                "voice.tts.finish": "op_voice_tts_finish",
                "voice.tts.stop": "op_voice_tts_stop",
            },
        )
        self.assertIn("self.voice_ticket = voice_ticket or voice_ticket_for", self.src)

    def test_the_ticket_is_hermes_own_one_use_native_http_mint(self) -> None:
        body = self._body("voice_ticket_for")
        self.assertIn("found = gateway_runtime.discover_gateway_endpoint(home)", body)
        self.assertIn("ticket = mint_ticket(home, endpoint, purpose='native-http')", body)
        self.assertIn("return (str(endpoint.api_origin), ticket)", body)
        self.assertNotIn("ensure_gateway_runtime", body)  # a request never starts a gateway
        self.assertNotIn("log", body)
        supported = self._body("voice_supported")
        self.assertIn("'purpose' not in inspect.signature(mint_ticket).parameters", supported)
        self.assertIn("importlib.util.find_spec('hermes_cli.web_routers.audio')", supported)
        # a request carries the recording and the text in memory only: no file, no log line in any voice function
        for name in ("voice_request", "voice_ticket_for", "_voice_send", *self.OPS, "speak_parts", "_strip_fences"):
            body = self._body(name)
            for bad in ("open(", "write", "tempfile", "log.", "print(", "Path("):
                self.assertNotIn(bad, body, f"{name}: {bad}")
        # the bounds the rule names
        timeouts = ast.literal_eval(self._const("VOICE_TIMEOUT"))
        self.assertEqual((timeouts["transcribe"], timeouts["speak"]), (180.0, 90.0))
        answers = ast.unparse(self._const("VOICE_ANSWER_MAX"))
        self.assertIn("'transcribe': 1024 * 1024", answers)
        self.assertIn("'speak': 24 * 1024 * 1024", answers)
        for needle in ("VOICE_AUDIO_MAX = 25 * 1024 * 1024", "SPEAK_PART_MAX = 1500", "SPEAK_TEXT_MAX = 20000"):
            self.assertIn(needle, ast.unparse(self.tree), needle)
        config = self._body("voice_config")
        self.assertIn("cfg = _load_yaml(profile_dir / 'config.yaml')", config)
        for bad in ("api_key", "key", "write", "save", "dump"):
            self.assertNotIn(f"'{bad}'", config, bad)

    def test_a_peer_bot_and_a_server_are_refused(self) -> None:
        refused = ast.literal_eval(self._const("PEER_REFUSED"))
        forward = ast.literal_eval(self._const("PEER_FORWARD").args[0])
        for op in ("voice.info", "voice.transcribe", "voice.speak", "voice.live_status", "voice.live_session",
                   "voice.lease", "voice.set_mode", "voice.stt.start", "voice.stt.chunk", "voice.stt.stop",
                   "voice.stt.cancel", "voice.tts.start", "voice.tts.feed", "voice.tts.finish", "voice.tts.stop"):
            self.assertIn("bots on this computer only", refused[op])
            self.assertNotIn(op, forward)
        ops = (UI_SRC / "lib" / "remoteOps.ts").read_text(encoding="utf-8")
        for op in ("voice.info", "voice.transcribe", "voice.speak", "voice.live_status", "voice.live_session",
                   "voice.lease", "voice.set_mode", "voice.stt.start", "voice.stt.chunk", "voice.stt.stop",
                   "voice.stt.cancel", "voice.tts.start", "voice.tts.feed", "voice.tts.finish", "voice.tts.stop"):
            self.assertIn(f'"{op}": {{ send: "never", key: VOICE,', ops)
        self.assertIn('const VOICE: Key = "voice.offRemote";', ops)
        store = (UI_SRC / "state" / "store.ts").read_text(encoding="utf-8")
        self.assertIn('voiceTranscribe: (bot, data_base64, mime, opts) =>\n      bridge.request("voice.transcribe", {', store)
        self.assertIn('voiceSpeak: (bot, text, part) => bridge.request("voice.speak", { bot, text, part }),', store)
        # the page offers voice only for a bot here: a peer bot and a server show it off with the reason, sending nothing
        for name in ("useVoiceMic.tsx", "ReadAloud.tsx", "useVoiceCall.tsx"):
            ui = (UI_SRC / "chat" / "voice" / name).read_text(encoding="utf-8")
            self.assertIn('bot.host ? "voice.offPeer" : remote ? "voice.offRemote"', ui, name)

    def test_the_microphone_opens_on_a_press_and_closes_on_every_way_out(self) -> None:
        mic = (UI_SRC / "chat" / "voice" / "useVoiceMic.tsx").read_text(encoding="utf-8")
        self.assertEqual(mic.count("getUserMedia("), 1)
        self.assertEqual(mic.count("void open()"), 2)  # a press, or Continue on the first-use notice
        self.assertIn("k.stream.getTracks().forEach((tr) => tr.stop());", mic)
        self.assertIn('document.addEventListener("visibilitychange", away);', mic)
        self.assertIn('window.addEventListener("pagehide", gone);', mic)
        for limit in ("export const RECORD_MAX_MS = 10 * 60_000;", "export const RECORD_MAX_BYTES = 20 * 1024 * 1024;"):
            self.assertIn(limit, (UI_SRC / "chat" / "voice" / "voice.ts").read_text(encoding="utf-8"))
        # the transcript joins the draft; the composer never sends it on its own
        composer = (UI_SRC / "chat" / "parts" / "Composer.tsx").read_text(encoding="utf-8")
        insert = composer.split("const insertWords = ", 1)[1].split("\n  };\n", 1)[0]
        for bad in ("send(", "onSend", "chat.send"):
            self.assertNotIn(bad, insert, bad)
        self.assertIn('document.execCommand?.("insertText", false, put.insert)', insert)
        # nothing of a recording is kept in the page's storage: only first-use consent & browser speech opt-in (rule 118)
        for name in ("voice.ts", "useVoiceMic.tsx", "ReadAloud.tsx", "speech.ts"):
            ui = (UI_SRC / "chat" / "voice" / name).read_text(encoding="utf-8")
            self.assertNotIn("indexedDB", ui, name)
            self.assertEqual(ui.count("setItem("), 2 if name == "voice.ts" else 0, name)

    def test_the_linux_permission_answer_allows_the_microphone_only(self) -> None:
        voice = (self.SHELL_ROOT / "src" / "voice.rs").read_text(encoding="utf-8")
        code = voice.split("#[cfg(test)]", 1)[0]
        answer = code.split("pub fn microphone_only(", 1)[1].split("\n}\n", 1)[0]
        self.assertEqual(re.findall(r"PermissionKind::(\w+) => PermissionResponse::(\w+)", answer), [("Microphone", "Allow")])
        self.assertIn("_ => PermissionResponse::Default,", answer)
        self.assertEqual(code.count("PermissionResponse::Allow"), 1)
        # the media-stream setting and its use exist only on Linux
        self.assertIn('#[cfg(target_os = "linux")]\npub fn enable_media_stream(', code)
        self.assertIn("settings.set_enable_media_stream(true);", code)
        lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        self.assertEqual(lib.count("on_permission_request"), 1)
        self.assertIn('#[cfg(target_os = "linux")]\n    let builder = builder.on_permission_request(|_webview, kind| voice::microphone_only(kind));', lib)
        self.assertIn('#[cfg(target_os = "linux")]\n            if let Some(w) = app.get_webview_window("main") {\n                voice::enable_media_stream(&w);', lib)
        self.assertEqual(lib.count("enable_media_stream"), 1)
        cargo = (self.SHELL_ROOT / "Cargo.toml").read_text(encoding="utf-8")
        linux = cargo.split("[target.'cfg(target_os = \"linux\")'.dependencies]", 1)[1].split("\n[", 1)[0]
        self.assertIn('webkit2gtk = { version = "=2.0.2", features = ["v2_4"] }', linux)
        self.assertEqual(cargo.count("webkit2gtk"), 1)
        # macOS: the dialog's reason and the microphone entitlement, the app still ad-hoc signed
        plist = (self.SHELL_ROOT / "Info.plist").read_text(encoding="utf-8")
        self.assertIn("<key>NSMicrophoneUsageDescription</key>", plist)
        ent = (self.SHELL_ROOT / "Entitlements.plist").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"<key>([^<]+)</key>", ent), ["com.apple.security.device.audio-input"])
        import json
        conf = json.loads((self.SHELL_ROOT / "tauri.conf.json").read_text(encoding="utf-8"))
        self.assertEqual(conf["bundle"]["macOS"]["entitlements"], "Entitlements.plist")
        self.assertEqual(conf["bundle"]["macOS"]["signingIdentity"], "-")


class TerminalFileLinks(unittest.TestCase):
    """Rule 60: a path in a terminal's output is stat'ed only when hovered, opened with its default program only on a
    modified click, and anything that could run, or a folder, is only revealed; nothing on a terminal that reaches
    another computer."""

    def test_the_shell_reads_only_metadata_and_runs_nothing(self) -> None:
        links = (SHELL / "file_links.rs").read_text(encoding="utf-8").replace("\r\n", "\n")
        code = links.split("#[cfg(test)]\nmod tests", 1)[0]
        self.assertIn("pub const PATH_MAX: usize = 1024;", code)
        # the one path: followed links, then its metadata and its volume; never its contents
        self.assertIn("std::fs::canonicalize(path)", code)
        self.assertIn("std::fs::metadata(&real)", code)
        for bad in ("File::open", "read_to_string", "fs::read(", "OpenOptions", "Command::new", "fs::write", "remove_file", "TcpStream"):
            self.assertNotIn(bad, code, bad)
        # the allow-list, exactly: what a click may open with its default program; nothing else is opened
        opens = code[code.index("pub const OPENS"):]
        opens = opens[: opens.index("];")]
        self.assertEqual(sorted(re.findall(r'"([a-z0-9]+)"', opens)), sorted(
            "txt md markdown rst log json jsonl yaml yml toml ini cfg conf csv tsv lock diff patch rs go c h cc cpp hpp java"
            " kt swift mm cs ts tsx css scss sass less sql graphql proto vue svelte png jpg jpeg gif webp bmp ico tif tiff"
            " heic avif pdf".split()))
        self.assertNotIn("pub const RUNS", code)
        self.assertIn('let desktop = desktop_opener(cfg!(target_os = "linux"), std::env::var("XDG_CURRENT_DESKTOP").ok().as_deref());', code)
        self.assertIn("let act = if !in_bundle && safe && desktop && opens(&name, exec_bit, &pathext, cfg!(windows)) { Act::Open } else { Act::Reveal };", code)
        self.assertIn("let name = if windows { name.trim_end_matches(['.', ' ']) } else { name }.to_ascii_lowercase();", code)
        # an open needs the file and its folder to be this user's or root's, the folder closed to others, and to its
        # group unless that is this user's own private group
        self.assertIn("if !ours(owner) || !ours(folder.uid) || folder.mode & 0o002 != 0 {", code)
        self.assertIn("folder.mode & 0o020 == 0 || (folder.gid == my_gid && private())", code)
        # this user's own group: named after the user and listing no one else (a shared primary group lists no one)
        self.assertIn("!me.is_empty() && group == me && members.iter().all(|m| m == me)", code)
        self.assertIn("own_group(&group, &members, &name)", code)
        away = code[code.index("pub const ELSEWHERE"):]
        away = away[: away.index("];")]
        for name in ('"ssh"', '"mosh"', '"et"', '"telnet"', '"docker"', '"kubectl"', '"wsl"', '"tmux"', '"screen"'):
            self.assertIn(name, away, name)
        # an open asks the gate, then opens a file or only reveals
        opened = code[code.index("pub fn open_link"):]
        opened = opened[: opened.index("\n}\n")]
        self.assertLess(opened.index("let (real, act) = decide("), opened.index("crate::session_end::may_start()?"))
        self.assertIn("tauri_plugin_opener::reveal_item_in_dir(&real)", opened)
        self.assertIn("Act::Open =>", opened)
        self.assertEqual(code.count("tauri_plugin_opener::open_path("), 1)
        # the foreground tree is read before anything else, and a tree that reaches another computer is no link
        decide = code[code.index("fn decide("):]
        decide = decide[: decide.index("\n}\n")]
        self.assertLess(decide.index("sessions.front_programs(id)?"), decide.index("resolve("))
        self.assertIn("if reaches_elsewhere(&programs)", decide)
        fg = (SHELL / "fg.rs").read_text(encoding="utf-8")
        self.assertIn("pub const FRONT_MAX: usize = 64;", fg)
        lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        for cmd in ("term_path_probe,", "term_path_open,"):
            self.assertEqual(lib.count(cmd), 1, cmd)

    def test_the_page_asks_for_the_hovered_path_only_and_opens_on_a_modified_click(self) -> None:
        page = (UI_SRC / "sessions" / "term" / "engine-file-links.ts").read_text(encoding="utf-8").replace("\r\n", "\n")
        code = "\n".join(line for line in page.splitlines() if not line.lstrip().startswith(("//", "*", "/**")))
        self.assertIn('from "../../lib/fileLinks";', code)
        self.assertIn("export const FILE_PROBE_WAIT_MS = 2000;", code)
        self.assertIn("export const FILE_PROBE_KEEP_MS = 2000;", code)
        self.assertIn("export const FILE_PATH_MAX = 1024;", code)
        # asked from the hovered link only; opened only with the modifier, the setting on and a yes from the shell
        self.assertEqual(code.count("probeFileLink("), 1)
        self.assertIn("open: typeof openFileLink = openFileLink,", code)
        # asked from the hovered link only (and again for it alone, once an ask that was out settles)
        self.assertEqual(code.count("ask(key, place, l.found.path,"), 1)
        hover = code[code.index("hover: (e: MouseEvent) =>"):]
        self.assertLess(hover.index("hovered = link;"), hover.index("check(e);"))
        self.assertLess(hover.index("check(e);"), hover.index("leave:"))
        self.assertIn("if (hovered === link) check(e);", code)
        self.assertEqual(code.count("registerLinkProvider("), 1)
        click = code[code.index("export function activateFileLink"):]
        click = click[: click.index("\n}\n")]
        self.assertLess(click.index("linkModifier(event, mac)"), click.index("open("))
        self.assertLess(click.index("readTermSettings().fileLinks"), click.index("open("))
        self.assertLess(click.index("if (!confirmed) return false;"), click.index("open("))
        self.assertIn("activate: (e: MouseEvent) => void activateFileLink(e, confirmed, place, l.found.path),", code)
        for bad in ("invoke(", "@tauri-apps", "window.open", "fetch(", "localStorage"):
            self.assertNotIn(bad, code, bad)
        host = (UI_SRC / "lib" / "fileLinks.ts").read_text(encoding="utf-8")
        self.assertEqual(sorted(re.findall(r'invoke(?:<[^>]*>)?\("(\w+)"', host)), ["term_path_open", "term_path_probe"])
        settings = (UI_SRC / "sessions" / "term" / "settings.ts").read_text(encoding="utf-8")
        self.assertIn("fileLinks: true,", settings)

class FolderGitStateIsOneHardenedRead(unittest.TestCase):
    """Rule 62 (and rule 10's reads): a TERMINALS folder header's git state. The bridge stamps three files of the git
    folder without running anything and reads with rule 10's `_git` only, under its cap and timeout; the page's
    schedule holds the numbers the rule names, asks only this computer's bridge, and stops when off or hidden.
    apps/omher/bridge/tests/test_folder_git.py runs the read against real repositories (no write, no redirect)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.src, cls.tree, cls.fns = _bridge_ast()
        cls.page = (UI_SRC / "sessions" / "folderGit.ts").read_text(encoding="utf-8").replace("\r\n", "\n")

    def body(self, name: str) -> str:
        fn = self.fns[name]
        return ast.unparse(ast.Module(body=fn.body[1:], type_ignores=[]))  # without the docstring

    def test_the_read_is_the_fixed_status_through_git_with_its_cap_and_timeout(self) -> None:
        tgs = next(n.value for n in self.tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "TERM_GIT_STATUS")
        self.assertEqual(ast.literal_eval(tgs), ["status", "--porcelain=v2", "--branch", "-z", "--untracked-files=normal",
                                                 "--ignore-submodules=all"])
        self.assertIn("TERM_GIT_CAP = 2 * 1024 * 1024", self.src)
        self.assertIn("GIT_TIMEOUT = 4.0", self.src)
        self.assertIn("_git(TERM_GIT_STATUS, folder, GIT_TIMEOUT, cap=TERM_GIT_CAP)", self.body("read_folder_git"))
        # the bridge's own floor and pool, whatever the page asks (term.git_status goes through term_git_read only)
        self.assertIn("TERM_GIT_FLOOR = 5.0", self.src)
        self.assertIn("TERM_GIT_POOL = 4", self.src)
        held = self.body("term_git_read")
        self.assertIn("if last is not None and now - last < TERM_GIT_FLOOR:\n        return {'state': None, 'later': True}", held)
        self.assertIn("if not _TERM_GIT_POOL.acquire(blocking=False):\n        return {'state': None, 'later': True}", held)
        self.assertIn("return await asyncio.to_thread(term_git_read, _term_folder(p.get('folder')))", self.body("op_term_git_status"))
        callers = sorted({f for f, fn in self.fns.items() for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id == "read_folder_git"})
        # and rule 93's ship row, which reads the same facts for one of the bot's own worktrees
        self.assertEqual(callers, ["_ship_where", "term_git_read"])
        # rule 10's path: optional locks off both ways, and the capped runner is reached only from _git
        git = self.body("_git")
        self.assertIn("'GIT_OPTIONAL_LOCKS': '0'", git)
        self.assertIn("'--no-optional-locks'", git)
        self.assertIn("return _git_capped(['git', *pre, *args], cwd, env, timeout, cap, kw)", git)
        callers = sorted({f for f, fn in self.fns.items() for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id == "_git_capped"})
        self.assertEqual(callers, ["_git"])
        capped = self.body("_git_capped")
        self.assertIn("proc.stdout.read(cap + 1)", capped)
        self.assertIn("threading.Timer(timeout, stop)", capped)
        # only counts and names go back: the parser's keys, no file name
        parse = self.body("parse_status_v2")
        self.assertIn("return {'branch': None if head == '(detached)' else _git_name(head), 'commit': commit, 'upstream':"
                      " _git_name(upstream) if upstream else None, 'ahead': ahead, 'behind': behind, 'changed': changed,"
                      " 'more': more}", parse)

    def test_the_stamp_reads_three_small_files_and_times_three_and_runs_nothing(self) -> None:
        self.assertIn("TERM_GIT_SMALL = 4096", self.src)
        self.assertIn("TERM_GIT_LOOK_MAX = 32", self.src)
        stamp = self.body("folder_git_stamp") + self.body("_term_git_dirs") + self.body("_term_git_small") + self.body("_term_git_times")
        for banned in ("subprocess", "_git(", "write", "unlink", "mkdir", "rename", "Path.open", ".open("):
            self.assertNotIn(banned, stamp.replace("os.open(", "os_open("), banned)
        self.assertIsNone(re.search(r"(?<![\w.])open\(", stamp))  # the builtin open: only os.open, without waiting
        small = self.body("_term_git_small")
        self.assertIn("os.open(path, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_NOFOLLOW', 0)", small)
        self.assertIn("if not hasattr(os, 'O_NOFOLLOW') and stat.S_ISLNK(os.lstat(path).st_mode):", small)
        self.assertIn("os.read(fd, TERM_GIT_SMALL)", self.body("_term_git_small"))
        self.assertIn("stat.S_ISREG(os.fstat(fd).st_mode)", self.body("_term_git_small"))
        own = self.body("folder_git_stamp")
        self.assertEqual(re.findall(r"_term_git_small\(([^)]*)\)", own), ["git / 'HEAD'"])
        self.assertEqual(re.findall(r"_term_git_small\(([^)]*)\)", self.body("_term_git_dirs")), ["dot", "git / 'commondir'"])
        self.assertEqual(re.findall(r"_term_git_times\(([^)]*)\)", own),
                         ["loose", "common / 'packed-refs'", "git / 'HEAD'", "git / 'index'"])
        self.assertIn("hashlib.sha256(", own)
        ops = self.body("op_term_git_stamps")
        self.assertIn("len(folders) > TERM_GIT_LOOK_MAX", ops)

    def test_the_page_schedule_holds_the_rules_numbers_and_asks_only_this_computer(self) -> None:
        for line in ("export const GIT_LOOK_MS = 1_500;", "export const GIT_FLOOR_MS = 5_000;",
                     "export const GIT_SAFETY_MS = 30_000;", "export const GIT_READS_PER_LOOK = 4;",
                     "export const GIT_LOOK_MAX = 32;", "export const GIT_BACKOFF_MS = 60_000;",
                     "export const GIT_BACKOFF_MAX_MS = 600_000;"):
            self.assertIn(line, self.page)
        self.assertIn("enabled: () => readTermSettings().folderGit && !remoteOnly(),", self.page)
        self.assertIn('hidden: () => typeof document !== "undefined" && document.visibilityState === "hidden",', self.page)
        self.assertIn("if (!deps.enabled()) return clear();\n      if (looking || deps.hidden() || deps.ending() || shown.size === 0) return;", self.page)
        self.assertIn("ending: () => sessionEnding(),", self.page)
        # a "not now" from the bridge is not a read
        self.assertIn("if (got.later) return;", self.page)
        remote = (UI_SRC / "lib" / "remoteOps.ts").read_text(encoding="utf-8")
        for op in ("term.git_stamps", "term.git_status"):
            self.assertRegex(remote, rf'"{re.escape(op)}": \{{ send: "never",')
        settings = (UI_SRC / "sessions" / "term" / "settings.ts").read_text(encoding="utf-8").replace("\r\n", "\n")
        self.assertIn("  folderGit: true,\n", settings)


class PeerLocalhostForward(unittest.TestCase):
    """Rule 63: a peer bot's localhost link opens through a forward of one port over the person's own `ssh`, only after
    the person's Open, with a fixed argv, loopback at both ends, bounded in time and number, stopped on every way out."""

    APP = ROOT / "apps" / "omher"

    @classmethod
    def setUpClass(cls) -> None:
        cls.fwd = (SHELL / "forward.rs").read_text(encoding="utf-8").replace("\r\n", "\n").split("#[cfg(test)]\nmod tests", 1)[0]
        cls.peers = (SHELL / "peers.rs").read_text(encoding="utf-8").replace("\r\n", "\n").split("#[cfg(test)]\nmod tests", 1)[0]
        cls.lib = (SHELL / "lib.rs").read_text(encoding="utf-8").replace("\r\n", "\n")
        cls.end = (SHELL / "session_end.rs").read_text(encoding="utf-8").replace("\r\n", "\n")
        cls.ui = (cls.APP / "src" / "peers" / "forward.ts").read_text(encoding="utf-8").replace("\r\n", "\n")
        cls.ask = (cls.APP / "src" / "peers" / "ForwardAsk.tsx").read_text(encoding="utf-8").replace("\r\n", "\n")
        cls.chip = (cls.APP / "src" / "chat" / "parts" / "LinkChip.tsx").read_text(encoding="utf-8").replace("\r\n", "\n")

    def _fn(self, src: str, sig: str) -> str:
        return src.split(sig, 1)[1].split("\n}\n", 1)[0]

    def test_one_spawn_site_with_a_fixed_argv_and_the_gate(self) -> None:
        # two starts: `ssh -G` (read_config) and the forward (spawn_forward), each gated and in SPAWNS
        self.assertEqual(self.fwd.count("Command::new("), 2)
        look = self._fn(self.fwd, "fn read_config(")
        self.assertIn("crate::session_end::may_start()?;", look)
        self.assertIn("cmd.args(args).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped());", look)
        self.assertIn("cmd.process_group(0);", look)
        self.assertIn("kept.extend_from_slice(&buf[..n.min(room)]);", look)
        self.assertIn('("forward.rs", "read_config", Site::Gated),', self.end)
        self.assertEqual(self.fwd.count("read_config("), 2)  # the fn and its one call in open
        spawn = self._fn(self.fwd, "fn spawn_forward(")
        self.assertIn("crate::session_end::may_start()", spawn)
        self.assertIn("cmd.args(args).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::piped());", spawn)
        self.assertIn("cmd.process_group(0);", spawn)
        self.assertEqual(self.fwd.count("spawn_forward("), 2)  # the fn and its one call in open
        self.assertIn('("forward.rs", "spawn_forward", Site::Gated),', self.end)
        # the link's own options end with ControlMaster=no ControlPath=none, so the forward's argv is the one rule 63 names
        extra = re.search(r"pub const EXTRA_OPTIONS: \[&str; 3\] = \[(.*?)\];", self.fwd, re.S).group(1)
        self.assertEqual(re.findall(r'"([^"]+)"', extra), ["ForwardAgent=no", "PermitLocalCommand=no", "GatewayPorts=no"])
        args = self._fn(self.fwd, "pub fn forward_args(")
        self.assertIn("for o in SSH_OPTIONS.iter().chain(EXTRA_OPTIONS.iter())", args)
        self.assertEqual(re.findall(r'a\.push\("([^"]*)"', args), ["-o", "-N", "-T", "-x", "-L", "-L", "-p", "--"])
        self.assertIn('a.push(format!("127.0.0.1:{local}:127.0.0.1:{port}"));', args)
        self.assertIn('a.push(format!("[::1]:{local}:127.0.0.1:{port}"));', args)
        self.assertIn("a.push(host.into());", args)
        # the config look: -G with the same options, port and host; what it may not show; it comes first
        # the look is the start with `-G` in front and only its `-L` specs taken out (review F7)
        look = self._fn(self.fwd, "pub fn config_args(")
        self.assertIn('let mut a: Vec<String> = vec!["-G".into()];', look)
        self.assertIn("let mut start = forward_args(host, ssh_port, 0, 0, false).into_iter();", look)
        self.assertIn('if w == "-L" {\n            start.next();', look)
        # output past the cap is refused (review F8)
        self.assertIn('return Err(format!("ssh -G printed more than {} KB for this computer", CONFIG_MAX / 1024));',
                      self._fn(self.fwd, "fn read_config("))
        keys = re.search(r"pub const REFUSED_KEYS: \[&str; 6\] = \[(.*?)\];", self.fwd, re.S).group(1)
        self.assertEqual(re.findall(r'"([^"]+)"', keys),
                         ["localforward", "remoteforward", "dynamicforward", "tunnel", "forkafterauthentication", "remotecommand"])
        verdict = self._fn(self.fwd, "pub fn config_refusal(")
        for line in ('"tunnel" => !v.eq_ignore_ascii_case("false"),', '"forkafterauthentication" => !v.eq_ignore_ascii_case("no"),',
                     '"remotecommand" => !v.is_empty() && !v.eq_ignore_ascii_case("none"),', "_ => true,"):
            self.assertIn(line, verdict)
        opening = self.fwd.split("    pub fn open(self: &Arc<Self>", 1)[1].split("\n    }\n", 1)[0]
        self.assertLess(opening.index("config_refusal(&config)"), opening.index("spawn_forward("))
        self.assertLess(opening.index("config_refusal(&config)"), opening.index("Room::Stop(i)"))
        for word in ('"-R"', '"-D"', '"sh"', '"-c"', "reqwest", "fs::write", "create_dir"):
            self.assertNotIn(word, self.fwd, word)

    def test_only_a_loopback_link_with_a_high_port_applies(self) -> None:
        link = self._fn(self.fwd, "pub fn local_link(")
        self.assertIn('if !matches!(host, "localhost" | "127.0.0.1" | "[::1]")', link)
        self.assertIn("if authority.contains('@') || authority.contains('\\\\')", link)
        self.assertIn("pub const MIN_PORT: u16 = 1024;", self.fwd)
        self.assertIn("ok().filter(|p| *p >= MIN_PORT)?", link)
        # the page's own check is the same shape, and the page sends only the computer's id and the link
        self.assertIn('const LOOPBACK = new Set(["localhost", "127.0.0.1", "[::1]"]);', self.ui)
        self.assertIn("if (u.username || u.password) return null;", self.ui)
        sig = re.search(r"async fn forward_open\((.*?)\) -> ", self.lib, re.S).group(1)
        self.assertEqual([x.split(":", 1)[0].strip() for x in sig.split(",") if ":" in x], ["shell", "peer", "url"])
        body = self._fn(self.lib, "async fn forward_open(")
        self.assertIn("no_peer_links_in_remote_mode(&shell.remote)?;", body)
        self.assertIn("if !web_link(&to) {", body)
        self.assertIn("system_open_url(&to)?;", body)
        self.assertIn("let peer = read_peers(&self.home).into_iter().find(|p| p.id == id)", self.peers)

    def test_the_numbers(self) -> None:
        for line in (
            "pub const CONFIG_WAIT: Duration = Duration::from_secs(5);",
            "pub const CONFIG_MAX: usize = 256 * 1024;",
            "pub const CONFIRM_WAIT: Duration = Duration::from_millis(300);",
            "pub const READY_WAIT: Duration = Duration::from_secs(12);",
            "pub const PROBE_WAIT: Duration = Duration::from_millis(700);",
            "pub const LIFETIME: Duration = Duration::from_secs(30 * 60);",
            "pub const IN_USE: Duration = Duration::from_secs(60);",
            "pub const MAX_FORWARDS: usize = 4;",
            "pub const LINE_MAX: usize = 300;",
            "pub const STOP_GRACE: Duration = Duration::from_secs(1);",
        ):
            self.assertIn(line, self.fwd, line)
        # the one check connection writes nothing
        ready = self._fn(self.fwd, "fn wait_ready(")
        self.assertNotIn("write", ready)
        self.assertIn("thread::sleep(CONFIRM_WAIT);", ready)
        # an ssh that exited 0 while <local> still answers went to the background: refused, never listed
        self.assertIn("if st.success() {", self._fn(self.fwd, "fn ended_line("))
        self.assertIn("crate::tasks::mask_secrets(", self._fn(self.fwd, "pub fn failure_line("))

    def test_every_way_out_stops_the_forwards(self) -> None:
        self.assertIn("self.forwards.peer_gone(id);", self._fn(self.peers, "pub fn remove("))
        self.assertIn("self.forwards.stop_all();", self._fn(self.peers, "pub fn stop_all("))
        self.assertIn("shell.peers.stop_all();", self._fn(self.lib, "pub(crate) fn quit_cleanup<"))
        arm = self._fn(self.end, "fn arm<")
        self.assertIn("shell.peers.forwards.stop_all();", arm)

    def test_the_page_asks_first_and_remembers_only_in_memory(self) -> None:
        self.assertNotIn("localStorage", self.ui)
        self.assertNotIn("sessionStorage", self.ui)
        self.assertIn("const remembered = new Set<string>();", self.ui)
        for testid in ("fwd-open", "fwd-here", "fwd-cancel"):
            self.assertIn(f'data-testid="{testid}"', self.ask)
        self.assertIn("forwardFor(", self.chip)
        # one Open per computer and port at a time; an answer closes only its own card; Remove forgets the Open
        self.assertIn("if (isPending(req.peer, req.port)) return;", self.ui)
        self.assertIn("if (asking === req) setAsking(null);", self.ui)
        self.assertIn("if (asking === shown || asking === null) setAsking({ ...req, error: failLine(e) });", self.ui)
        self.assertIn("onPeerRemoved((peer) => remembered.delete(peer));", self.ui)


class BotMessagesShowWhatTheBotsDid(unittest.TestCase):
    """Rule 59: a bot's `message_agent` step, the wake of its delivery and a teammate's message reach the page as the
    fields the rule names and nothing else. A reply is bound to the process id the delivery's own ack named in that chat
    (never to command text), a batch is read only when it splits into exactly what its head counts, a teammate's message
    is drawn live only once Hermes' receipt names that admission, and its sender comes only from that receipt's author.
    The receipt is the one file read; no op is added and nothing is sent."""

    PROTOCOL = ROOT / "apps" / "omher" / "src" / "lib" / "protocol.ts"
    REMOTE_OPS = ROOT / "apps" / "omher" / "src" / "lib" / "remoteOps.ts"

    @classmethod
    def setUpClass(cls) -> None:
        cls.src, cls.tree, cls.fns = _bridge_ast()
        # the bridge's string values, its docstrings aside (they cite Hermes' files by name)
        docs = {id(d.body[0].value) for d in ast.walk(cls.tree)
                if isinstance(d, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and d.body
                and isinstance(d.body[0], ast.Expr) and isinstance(d.body[0].value, ast.Constant)}
        cls.strings = [n.value for n in ast.walk(cls.tree)
                       if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]

    def _body(self, name: str) -> str:
        fn = self.fns[name]
        return ast.unparse(ast.Module(body=fn.body[1:] if ast.get_docstring(fn) else fn.body, type_ignores=[]))

    def _const(self, name: str):
        return next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                    and any(getattr(t, "id", "") == name for t in n.targets))

    def _pattern(self, name: str) -> str:
        return ast.literal_eval(self._const(name).args[0])

    def _keys(self, name: str) -> set[str]:
        """Every key a function's dict literals and item assignments name: what its answer can carry."""
        out: set[str] = set()
        for node in ast.walk(self.fns[name]):
            if isinstance(node, ast.Dict):
                out |= {k.value for k in node.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
            elif isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant):
                        out.add(t.slice.value)
        return out

    def test_a_reply_is_bound_to_the_process_its_ack_named(self) -> None:
        # the ack names the process only when Hermes' result has a process id of its shape
        ack = self._body("delivery_ack")
        self.assertIn("out['process'] = proc", ack)
        self.assertIn("isinstance(proc, str) and PROCESS_ID.fullmatch(proc)", ack)
        self.assertEqual(self._pattern("PROCESS_ID"), r"proc_[0-9a-f]{6,32}")
        # a block's process id is the one Hermes' completion head names, and a block counts once, for the delivery
        # whose ack named that process
        self.assertTrue(self._pattern("PROCESS_HEAD").startswith(r"\[IMPORTANT: Background process (\S{1,80}) "))
        self.assertIn("m = PROCESS_HEAD.match(text)", self._body("_one_completion"))
        self.assertIn("block: dict = {'process': m.group(1), 'state': _completion_state(m.group(2))}",
                      self._body("_one_completion"))
        wake = self._body("wake_parts")
        self.assertIn("did = acked.pop(b['process'], None)\n    if did:\n        notices.append(_delivery_outcome(b.get('output'), did, b['state']))",
                      wake)
        self.assertEqual(wake.count("notices.append("), 1)
        outcome = self._body("_delivery_outcome")
        self.assertIn("data.get('delivery_id') != delivery_id", outcome)
        # an output it cannot read came back only from a process that ended normally; any other end failed
        self.assertIn("return {'delivery_id': delivery_id, 'status': '' if state == 'ok' else 'failed'}", outcome)
        self.assertIn("return {'delivery_id': delivery_id, 'status': 'failed' if type(settled) is int and settled == 0 else ''}",
                      outcome)
        self.assertIn("|None|", self._pattern("PROCESS_HEAD"))
        # live: the process is kept per chat when the step ends and never sent; the wake reads that chat's acks
        main = self._body("_main_event")
        self.assertIn("proc = ack.pop('process', None)\n        if proc and 'id' in ack:\n            t.acked[proc] = ack['id']",
                      main)
        self.assertLess(main.index("proc = ack.pop('process', None)"), main.index("await out('bot.sent', tool_id=tool_id, **ack)"))
        self.assertIn("notices, quiet = wake_parts(p.get('text'), t.acked)", self._body("_wake_notice"))
        # history: the same, in row order, the ack from the stored tool row of that call
        rows = self._body("_bot_rows")
        self.assertIn("elif role == 'tool' and isinstance(row.get('tool_call_id'), str) and (row['tool_call_id'] in calls):",
                      rows)
        self.assertIn("acked[proc] = ask['delivery_id']", rows)
        self.assertIn("wakes[i] = wake_parts(_row_text(row), acked)", rows)
        self.assertIn("cards, wakes, asks = _bot_rows(rows, bots or {}, {} if acked is None else acked, {} if sent is None else sent)",
                      self._body("chat_messages"))
        # a turn's start is read once per admission (Hermes sends it again on a reconnect)
        self.assertIn("if not isinstance(aid, str) or aid not in t.woken:", main)
        # no command text decides it: the runner's name and flag appear nowhere in the bridge's strings
        for text in ("bot_mode_dm.py", "--run-delivery", "Command: "):
            self.assertFalse([s for s in self.strings if text in s], text)

    def test_a_batch_counts_only_when_it_splits_into_what_its_head_counts(self) -> None:
        batch = self._body("_batch_completions")
        self.assertIn("e = BATCH_ENTRY.fullmatch(line) if k and lines[k - 1] == '' else None", batch)
        self.assertIn("if len(blocks) != min(count, BATCH_SHOWN):\n    return (count, [])", batch)
        blocks = self._body("completion_blocks")
        self.assertIn("return (count, blocks) if seen == count else (count, [])", blocks)
        self.assertIn("else:\n        return (count, [])", blocks)
        self.assertTrue(self._pattern("BATCH_HEAD").startswith(r"\[IMPORTANT: (\d{1,4}) background processes completed"))
        self.assertTrue(self._pattern("FOLD_HEAD").startswith(r"\[IMPORTANT: (\d{1,4}) background process(?:es completed"))
        # an unknown end is never said to be fine
        self.assertIn("'state': '' if unknown else 'failed' if failed else 'ok'", self._body("wake_parts"))

    def test_a_teammates_message_is_drawn_live_only_once_its_receipt_names_the_admission(self) -> None:
        self.assertEqual(self._pattern("BOT_INPUT"), r"bot:([0-9a-f]{32,64})(:retry)?")
        note = self._body("_note_incoming")
        self.assertIn("bound, sender = await asyncio.to_thread(delivery_sender, conn.bot['path'], st['found']['delivery_id'], bots, aid)",
                      self._body("_bind_incoming"))
        self.assertIn("if st['bound'] and (not st['shown']) and (r.get('status') == 'started'):", note)
        self.assertIn("st['tries'] < BOT_RECEIPT_TRIES", note)
        self.assertNotIn("internal_notification", note)
        wake = self._body("_wake_notice")
        # one more read at the turn's start, then the same draw
        self.assertIn("if st and (not st['bound']):\n        await self._bind_incoming(conn, st, params['admission_id'])", wake)
        self.assertIn("if st and st['bound'] and (not st['shown']):", wake)
        sender = self._body("delivery_sender")
        self.assertIn("if not isinstance(rec, dict) or rec.get('delivery_id') != delivery_id:\n    return (False, None)", sender)
        self.assertIn("admission_id in (rec.get('admission_id'), rec.get('retry_admission_id'))", sender)
        # a chat read back: only an internal_notification row
        self.assertIn("if row['role'] == 'user' and row.get('display_kind') == 'internal_notification' else None",
                      self._body("chat_messages"))
        inc = self._body("bot_incoming")
        self.assertTrue(inc.startswith("mid = BOT_INPUT.fullmatch(message_id) if isinstance(message_id, str) else None\n"
                                       "m = BOT_ENVELOPE.fullmatch(text.strip()) if mid and isinstance(text, str) else None"), inc)
        self.assertTrue(self._const("BOT_ENVELOPE").args[0].left.left.value.startswith("Message from 🤖 "))

    def test_the_sender_comes_only_from_the_receipts_author(self) -> None:
        inc = self._body("bot_incoming")
        self.assertIn("sender = (senders or {}).get(did)", inc)
        self.assertNotIn("bot_ref", inc)
        self.assertNotIn("bots", inc)
        sender = self._body("delivery_sender")
        self.assertIn("BOT_AUTHOR.fullmatch(author['id']) if isinstance(author, dict) and author.get('is_bot') is True", sender)
        self.assertIn("return (bound, m.group(1) if m and m.group(1) in bots else None)", sender)
        self.assertEqual(self._pattern("BOT_AUTHOR"), r"bot:([A-Za-z0-9][A-Za-z0-9_.-]{0,63})")  # no origin, no slash
        self.assertIn("senders = await asyncio.to_thread(self._senders, conn, snap.get('messages'), bots, known)",
                      self._body("op_chat_open"))
        senders = self._body("_senders")
        self.assertIn("sender = delivery_sender(conn.bot['path'], did, bots)[1]", senders)
        self.assertTrue(senders.endswith("return proven_senders(claimed, conn.name, bots, known, self.home)"), senders)
        # the receipt alone never names a bot: only the claimed bot's own ack of that delivery to this bot
        proven = self._body("proven_senders")
        self.assertIn("if to is not None and bot_ref(to, bots, handle=True) == receiver:\n        out[did] = bot", proven)
        self.assertEqual(proven.count("out[did] ="), 1)
        draw = self._body("_draw_incoming")
        self.assertIn("if await asyncio.to_thread(proven_senders, {did: claimed}, conn.name, bots, known, self.home):\n"
                      "        found['from_bot'] = claimed", draw)
        self.assertEqual(draw.count("from_bot"), 1)
        self.assertNotIn("from_bot", self._body("_bind_incoming") + self._body("_note_incoming"))
        own = self._body("_own_acks")
        self.assertIn("if receiver is not None and bot_ref(to, bots, handle=True) == held[0]:", own)
        self.assertIn("await self._chat_emit(receiver, None, 'bot.incoming', **held[2], from_bot=conn.name)", own)
        # a bot's own acks: live only from its main chat's message_agent results, read back from its Bot Chat
        main = self._body("_main_event")
        self.assertIn("if sends and chat is None:\n        await self._own_acks(conn, ack_targets(p.get('result')))", main)
        self.assertIn("sent.update(ack_targets(row.get('content', row.get('text'))))", self._body("_bot_rows"))

    def test_the_one_file_read_is_the_receipt_by_its_checked_id(self) -> None:
        sender = self._body("delivery_sender")
        self.assertTrue(sender.startswith("if not isinstance(delivery_id, str) or not DELIVERY_ID.fullmatch(delivery_id):\n"
                                          "    return (False, None)\n"
                                          "got = read_page_file(Path(profile_dir), 'runtime', 'bot_live_delivery', f'{delivery_id}.json')"),
                        sender)
        self.assertEqual([s for s in self.strings if "bot_live_delivery" in s], ["bot_live_delivery"])
        self.assertEqual(self._const("DELIVERY_ID").args[0].value, "[0-9a-f]{32,64}")
        users = {f for f, fn in self.fns.items() for n in ast.walk(fn)
                 if isinstance(n, ast.Name) and n.id == "delivery_sender" and f != "delivery_sender"}
        self.assertEqual(users, {"_bind_incoming", "_senders"})
        # the proof: the sending bot's own state.db, read-only, its Bot Chat's message_agent tool rows, bounded
        sent = self._body("sent_deliveries")
        self.assertIn("con = sqlite3.connect(ro_uri(db), uri=True, timeout=1.0)", sent)
        self.assertIn("BOT_CHAT_LINEAGE + \"SELECT m.content FROM messages m WHERE m.session_id IN (SELECT id FROM chat) AND"
                      " m.id > ? AND m.role = 'tool' AND m.tool_name = ? ORDER BY m.id DESC LIMIT ?\"", sent)
        self.assertIn("(BOT_CHAT_TITLE, top - PANEL_WINDOW, BOT_TOOL, BOT_PROOF_ROWS)", sent)
        # the Bot Chat is the session titled so and the ones it continues after a compression, never a fork
        lineage = self.src[self.src.index("BOT_CHAT_LINEAGE = ("):self.src.index("def _bot_text")]
        self.assertIn("SELECT id FROM sessions WHERE title = ? UNION SELECT parent.id FROM chat", lineage)
        self.assertIn("WHERE parent.end_reason = 'compression'", lineage)
        for marker in ("_branched_from", "_delegate_from", "_reset_from", "COALESCE(child.source, '') != 'tool'"):
            self.assertIn(marker, lineage)
        users = {f for f, fn in self.fns.items() for n in ast.walk(fn)
                 if isinstance(n, ast.Name) and n.id == "sent_deliveries" and f != "sent_deliveries"}
        self.assertEqual(users, {"proven_senders"})
        self.assertIn("read[bot] = sent_deliveries(paths[bot]) if bot in paths else {}", self._body("proven_senders"))

    def test_only_the_named_fields_leave(self) -> None:
        self.assertEqual(self._keys("bot_ask"), {"target", "message", "expects_reply", "target_bot", "expecting"})
        self.assertEqual(self._keys("delivery_ack"), {"id", "status", "reason", "wake", "process"})
        self.assertEqual(self._keys("_delivery_outcome"), {"delivery_id", "status", "reply", "reason"})
        self.assertEqual(self._keys("wake_parts") - {"state"}, {"exit", "subagent", "count", "failed"})
        self.assertEqual(self._keys("bot_incoming"), {"delivery_id", "from_name", "from_handle", "text", "expects_reply",
                                                      "retry", "from_bot", "expecting"})
        self.assertEqual(self._pattern("DELIVERY_REASON"), r"[a-z_]{1,40}")
        # Hermes' outcome sentence is written for the bot: only its short reason code leaves
        self.assertNotIn("outcome'", self._body("_delivery_outcome"))
        self.assertIn("if status != 'settled' and isinstance(reason, str) and DELIVERY_REASON.fullmatch(reason):",
                      self._body("_delivery_outcome"))
        wake = self._body("_wake_notice")
        self.assertIn("await self._chat_emit(conn, chat, 'bot.reply', **notice)", wake)
        self.assertIn("key = notice_key(t.pending_inputs.get(params.get('admission_id')))", wake)
        self.assertIn("await self._chat_emit(conn, chat, 'process.done', **quiet, **{'id': f'procdone-{key}'} if key else {})", wake)
        self.assertIn("await self._chat_emit(conn, None, 'bot.incoming', **found)", self._body("_draw_incoming"))
        self.assertIn("return hashlib.sha256(identity.encode()).hexdigest()[:16]", self._body("notice_key"))
        main = self._body("_main_event")
        self.assertIn("ask = bot_ask(args, await asyncio.to_thread(self._bot_names))", main)
        # only Hermes' own pending inputs are kept from the person's queued messages
        self.assertIn("not _machine_input(row)", self._body("pending_turns"))
        machine = self._body("_machine_input")
        self.assertIn("return bot_incoming(iid, text) is not None", machine)
        self.assertIn("any((h.match(text) for h in (PROCESS_HEAD, BATCH_HEAD, FOLD_HEAD)))", machine)

    def test_no_op_nothing_sent(self) -> None:
        self.assertFalse([n for n in self.fns if n.startswith("op_") and ("bot_message" in n or "delivery" in n)])
        for name in ("bot_ask", "delivery_ack", "completion_blocks", "_one_completion", "_batch_completions", "wake_parts",
                     "_delivery_outcome", "bot_incoming", "delivery_sender", "teammate_deliveries", "bot_ref", "_bot_rows",
                     "_wake_notice", "_note_incoming", "_senders", "_machine_input", "ack_targets", "sent_deliveries",
                     "proven_senders", "_own_acks", "_bind_incoming", "_draw_incoming"):
            body = self._body(name)
            for call in ("open(", "read_text", "read_bytes", "self._call(", "prompt.submit", "subprocess", "_run_hermes_argv",
                         "write"):
                self.assertNotIn(call, body, (name, call))
        self.assertEqual(self._body("_bot_names"), "return {b['name']: b['display_name'] for b in discover_bots(self.home)}")
        protocol = self.PROTOCOL.read_text(encoding="utf-8")
        for event in ('event: "bot.reply"', 'event: "bot.incoming"', 'event: "process.done"'):
            self.assertIn(event, protocol)
        self.assertNotIn("process_id", protocol)
        self.assertNotIn("bot.reply", self.REMOTE_OPS.read_text(encoding="utf-8"))


class TerminalRowOnAnotherComputer(unittest.TestCase):
    """Rule 68: a TERMINALS row on another computer is the person's own `ssh` with a fixed argv and one constant remote
    command holding only a checked id, after an `ssh -G` look of that very start; End session is one more fixed argv."""

    APP = ROOT / "apps" / "omher"
    RULE = (
        "68. A TERMINALS row can be a terminal on another computer: one the person added under Remote machines (rule 31),"
        " while omher runs on this computer, or the server of remote-only mode (rule 47), while it runs on that server.",
        "Settings › Terminal \"Remote terminals\" (on by default) turns this off, and then the menu offers none,"
        " a saved such row comes back paused and is not started (Resume and Restart say why), and nothing else changes.",
        "with a fixed argv, its `ssh` the first `ssh` (`ssh.exe` on Windows) in an absolute folder of `PATH`, found once and"
        " run by that absolute path for the look, the start, the read-only probe and End session alike: `ssh -o BatchMode=yes -o ConnectTimeout=10"
        " -o ExitOnForwardFailure=yes -o ServerAliveInterval=5 -o ServerAliveCountMax=3 -o ControlMaster=no -o"
        " ControlPath=none -o ForwardAgent=no -o ForwardX11=no -o PermitLocalCommand=no -o ClearAllForwardings=yes -o"
        " Tunnel=no -o RemoteCommand=none [-o ForkAfterAuthentication=no -o SessionType=default -o StdinNull=no] -t -x -a"
        " [-p <port>] -- <host> \"sh -c '<script>'\"`,",
        "the last three are set at the start too, by the bracketed options, when the look's output names them (so this"
        " `ssh` knows them), and then the start's very words are looked at once more;",
        "`BatchMode` is not passed on to the `ssh` a `ProxyJump` or `ProxyCommand` of the person's config starts, which may"
        " ask for its password or passphrase in the row: what the person types there goes to that program as any key does,"
        " omher keeps none of it, and the input trace (rule 65) records only its kinds and counts.",
        "`tmux has-session -t =omher-<link id> 2>/dev/null || exit 98; exec tmux kill-session -t =omher-<link id>`",
        "when it ends with 0 the row closes; with 98 (tmux there has no such session) the row closes and the card says"
        " nothing was ended; with anything else (1 is what a login shell that cannot run the script gives) the row stays"
        " and says why.",
        "On that computer the tmux session is that computer's: any process of that account there, a Hermes bot on it"
        " included, can read it or type into it as tmux lets any process, and it stays after Close; that is outside what"
        " omher controls.",
        "exec tmux new-session -A -s omher-<link id>",
        "Nothing typed by anyone and nothing a bot says reaches that argv, and the program gets the terminal variables every"
        " TERMINALS row gets and no other: no account variable, no `OMHER_TERMINAL_LINK`, no `OSC7577_TOKEN`.",
        "and refuses, naming the setting in one line, when what it prints still has any `LocalForward`, `RemoteForward` or"
        " `DynamicForward`, a `Tunnel` other than `false`, a `RemoteCommand` other than `none`, `ForwardAgent`, `ForwardX11`"
        " or `PermitLocalCommand` other than `no`, a `ControlMaster` other than `false`, `ForkAfterAuthentication` other"
        " than `no`, `SessionType` other than `default` or `StdinNull` other than `no`,",
        "What remains the person's config's to decide is how `ssh` reaches and logs in to that host (`HostName`, `User`,"
        " `Port`, `ProxyCommand`, `ProxyJump`, `KnownHostsCommand`, `UserKnownHostsFile`, `IdentityFile`, `Include`,"
        " `Match exec` and the like,",
        "When tmux is not on that computer, opening a row prints a one-line notice and falls back to the remote login shell directly over the SSH PTY",
        "after 1, 2, 4, 8, 16, 32 and then 60 seconds",
        "and after 10 starts in a row that each ran less than 30 seconds it stops trying and offers Restart;",
        "No try starts once the row is closed, while it waits to be undone, while its End session runs, while the session"
        " ends (rule 36) or after omher quits; a try that meets the session's end ends the row, for Restart.",
        "a file dropped or pasted on it is not saved and no path is typed into it, and the row says why; no restore line or"
        " dialog answer is typed into it; it is a plain terminal for keys (Shift+Enter is Enter);",
        "Closing such a row detaches:",
        "exec tmux kill-session -t =omher-<link id>`",
        "a bot's request to type into it (rule 11) gets no card and is refused with the reason `ssh`,",
        "its paths are not file links (rule 60), its ports are not read (rule 61), the shell runs no foreground look for it,",
    )

    @classmethod
    def setUpClass(cls) -> None:
        cls.doc = _flat(DOC.read_text(encoding="utf-8"))
        cls.rs = (SHELL / "rterm.rs").read_text(encoding="utf-8").replace("\r\n", "\n").split("#[cfg(test)]\nmod tests", 1)[0]
        cls.lib = (SHELL / "lib.rs").read_text(encoding="utf-8").replace("\r\n", "\n")
        cls.end = (SHELL / "session_end.rs").read_text(encoding="utf-8").replace("\r\n", "\n")

    def _fn(self, src: str, sig: str) -> str:
        return src.split(sig, 1)[1].split("\n}\n", 1)[0]

    def test_the_rule_says_it(self) -> None:
        for sentence in self.RULE:
            self.assertIn(_flat(sentence), self.doc)

    def test_the_argv_is_fixed_and_the_id_is_checked_before_use(self) -> None:
        # connection sharing is turned off by the link's own options (rule 31), which this argv starts with
        extra = re.search(r"pub const EXTRA_OPTIONS: \[&str; 6\] = \[(.*?)\];", self.rs, re.S).group(1)
        self.assertEqual(re.findall(r'"([^"]+)"', extra), ["ForwardAgent=no", "ForwardX11=no", "PermitLocalCommand=no",
                                                          "ClearAllForwardings=yes", "Tunnel=no", "RemoteCommand=none"])
        self.assertIn('"ControlMaster=no",\n    "ControlPath=none",\n];', (SHELL / "peers.rs").read_text(encoding="utf-8").replace("\r\n", "\n"))
        self.assertIn('pub const TMUX_DIRS: &str = "/usr/local/bin:/opt/homebrew/bin:/opt/local/bin:/home/linuxbrew/.linuxbrew/bin";', self.rs)
        self.assertIn("pub const NO_TMUX: u32 = 97;", self.rs)
        self.assertIn('valid_id(id).then(|| format!("PATH=\\"$PATH:{TMUX_DIRS}\\"; command -v tmux >/dev/null 2>&1 || exit {NO_TMUX}; {then}"))',
                      self._fn(self.rs, "fn script("))
        self.assertIn('attach_command_with(id, None, None)', self._fn(self.rs, "pub fn attach_command("))
        self.assertIn('exec tmux new-session -A -s {SESSION_PREFIX}{id}', self._fn(self.rs, "pub fn attach_command_with("))
        self.assertIn('script(id, &format!("tmux has-session -t {name} 2>/dev/null || exit {NO_SESSION}; exec tmux kill-session -t {name}"))',
                      self._fn(self.rs, "pub fn end_command("))
        self.assertIn("pub const NO_SESSION: u32 = 98;", self.rs)
        later = re.search(r"pub const LATER_OPTIONS: \[&str; 3\] = \[(.*?)\];", self.rs, re.S).group(1)
        self.assertEqual(re.findall(r'"([^"]+)"', later), ["ForkAfterAuthentication=no", "SessionType=default", "StdinNull=no"])
        self.assertIn("id.len() == ID_LEN && id.bytes().all(|b| b.is_ascii_lowercase() || (b'2'..=b'7').contains(&b))", self._fn(self.rs, "pub fn valid_id("))
        start = self._fn(self.rs, "pub fn start_args_with(")
        self.assertIn("if !valid_host(host) || !valid_port(port) {", start)
        self.assertEqual(re.findall(r'a\.push\("([^"]*)"', start), ["-t", "-x", "-a"])
        self.assertEqual(re.findall(r'a\.push\("([^"]*)"', self._fn(self.rs, "pub fn end_args(")), ["-T", "-x", "-a"])
        self.assertEqual(re.findall(r'a\.push\("([^"]*)"', self._fn(self.rs, "pub fn probe_args(")), ["-T", "-x", "-a"])
        self.assertIn("for o in SSH_OPTIONS.iter().chain(EXTRA_OPTIONS.iter())", self._fn(self.rs, "fn options("))
        for word in ('"-L"', '"-R"', '"-D"', '"-f"', '"-N"', "fs::write", "create_dir", "reqwest"):
            self.assertNotIn(word, self.rs, word)

    def test_the_look_comes_first_and_refuses_what_would_do_something_else(self) -> None:
        keys = re.search(r"pub const LOOKED_AT: \[&str; 12\] = \[(.*?)\];", self.rs, re.S).group(1)
        self.assertEqual(re.findall(r'"([^"]+)"', keys), ["localforward", "remoteforward", "dynamicforward", "tunnel", "forkafterauthentication",
                                                         "remotecommand", "sessiontype", "stdinnull", "forwardagent", "forwardx11",
                                                         "permitlocalcommand", "controlmaster"])
        self.assertIn('std::iter::once("-G".to_string()).chain(start.iter().cloned()).collect()', self._fn(self.rs, "pub fn look_args("))
        for fn in ("pub fn prepare_with(", "pub fn end("):
            body = self._fn(self.rs, fn)
            self.assertLess(body.index("if !valid_id(id) {"), body.index("target(home, remote_active, on)?"))
            self.assertIn("looked(program, args,", body)
        looked = self._fn(self.rs, "fn looked(")
        # the look, its refusal, and when this ssh knows the later keys, the start with them looked at once more
        self.assertEqual(looked.count("crate::forward::read_config(program, &look_args(&args), wait)?"), 2)
        self.assertEqual(looked.count("if let Some(why) = config_refusal(&config) {"), 2)
        self.assertLess(looked.index("if !knows_later_keys(&config) {"), looked.index("let args = with_later(&args);"))
        end = self._fn(self.rs, "pub fn end(")
        self.assertLess(end.index("looked(program, args,"), end.index("run_ssh_once(program, &args, wait, 0)"))
        probe_host = self._fn(self.rs, "pub fn probe_host(")
        self.assertLess(probe_host.index("looked(program, args,"), probe_host.index("run_ssh_once(program, &args, wait, PROBE_MAX_BYTES)"))
        run = self._fn(self.rs, "fn run_ssh_once(")
        self.assertIn("crate::session_end::may_start()?;", run)
        self.assertIn(".stdin(Stdio::null())", run)
        self.assertIn("cmd.process_group(0);", run)
        self.assertEqual(self.rs.count("Command::new("), 1)
        self.assertIn('("rterm.rs", "run_ssh_once", Site::Gated),', self.end)
        self.assertIn("pub const END_WAIT: Duration = Duration::from_secs(20);", self.rs)

    def test_the_page_sends_only_where_the_link_id_and_a_size(self) -> None:
        sig = re.search(r"async fn rterm_start\((.*?)\) -> ", self.lib, re.S).group(1)
        # `moved`: rule 70 moved conversation; `agent` & `cwd`: optional allow-listed remote agent and validated folder
        self.assertEqual({p.split(":")[0].strip() for p in sig.split(",") if ":" in p}, {"shell", "on", "link", "cols", "rows", "moved", "agent", "cwd", "on_data", "on_exit"})
        body = self._fn(self.lib, "async fn rterm_start(")
        # one `ssh`, found once by its absolute path, for the look and the start, and for End session (review S6)
        self.assertIn("let ssh = rterm::ssh_here()?.into_os_string();", body)
        self.assertIn("rterm::prepare_with(&ssh, &home, remote_active, &on, &link, agent.as_deref(), cwd.as_deref(), rterm::LOOK_WAIT)?", body)
        self.assertIn("std::iter::once(ssh).chain(", body)
        self.assertIn("rterm::end(rterm::ssh_here()?.as_os_str(),", self._fn(self.lib, "async fn rterm_end("))
        self.assertIn("sessions.spawn(argv, &home, None, &[], cols, rows,", body)
        self.assertNotIn("watch_foreground", body)
        end = re.search(r"async fn rterm_end\((.*?)\) -> ", self.lib, re.S).group(1)
        self.assertEqual({p.split(":")[0].strip() for p in end.split(",") if ":" in p}, {"shell", "on", "link"})

    def test_the_page_offers_it_behind_a_switch_and_types_no_bot_prompt_into_it(self) -> None:
        ui = self.APP / "src"
        read = lambda p: (ui / p).read_text(encoding="utf-8").replace("\r\n", "\n")  # noqa: E731
        settings = read("sessions/term/settings.ts")
        self.assertIn("  remoteTerms: true,\n", settings)
        self.assertIn("    remoteTerms: bool(o.remoteTerms, d.remoteTerms),\n", settings)
        host = read("sessions/host.ts")
        self.assertIn('return invoke<number>("rterm_start", {', host)
        self.assertIn("agent: launch?.agent ?? null,", host)
        self.assertIn("cwd: launch?.cwd ?? null,", host)
        self.assertIn('return invoke<boolean>("rterm_end", { on, link });', host)
        share = read("sessions/termShare.ts")
        self.assertIn('if (isRemote(rec)) {\n        note(r.link, r.id, "refused", "ssh");\n        continue;\n      }', share)
        deliver = read("sessions/termDeliver.ts")
        self.assertIn('if (bound.agent === RTERM || look.front.agent === RTERM) return { refuse: "other" };', deliver)
        sessions = read("sessions/sessions.ts")
        self.assertIn("if (!live() || t.keyHold?.holding() || isRemote(rec(id))) return none;", sessions)
        self.assertIn("if (terms.get(id) !== t || t.run !== run || t.held || remoteEnding.has(id) || !rec(id)) return;", sessions)
        self.assertIn('if (sessionEnding()) return patchRec(id, { status: "exited", exitCode: null, remote: { state: "stopped" } });', sessions)
        # nothing omher makes is typed into such a row, and nothing is saved here for it (review M1)
        for guard in ("if (!t || t.hostId === null || t.closed || t.held || isRemote(rec(id))) return;",
                      "if (!t || !r || t.hostId === null || t.closed || t.held || t.keyHold?.holding() || isRemote(r)) return false;",
                      "if (pty === null || !still() || isRemote(rec(id))) return dropRestore(id, t);",
                      "if (!live() || t.keyHold?.holding() || isRemote(rec(id))) return none;"):
            self.assertIn(guard, sessions)
        drop = sessions.split("  const dropOnTerminal = ", 1)[1]
        self.assertLess(drop.index("if (isRemote(rec(id))) {"), drop.index("host.saveFile("))
        rterm = read("sessions/rterm.ts")
        for line in ("export const HEALTHY_MS = 30_000;", "export const MAX_TRIES = 10;", "export const FIRST_WAIT_MS = 1_000;",
                     "export const MAX_WAIT_MS = 60_000;", "export const NO_TMUX = 97;", "export const SSH_FAILED = 255;"):
            self.assertIn(line, rterm)


class TerminalsKeepRunningAcrossAnUpdate(unittest.TestCase):
    """Rule 69: on macOS, Restart to update hands the TERMINALS programs' pty masters to a keeper of omher's own and the
    new omher takes them back; everything else, and every other system, ends terminals as before."""

    APP = ROOT / "apps" / "omher"
    RULE = (
        "69. With Settings › Terminal \"Keep running on update\" on (it is on by default; the row is shown"
        " on macOS only), Restart to update leaves the programs of the TERMINALS rows running:",
        "Only on macOS. Windows keeps the behaviour of rules 11 and 36,",
        "Only Restart to update keeps terminals; a quit (the tray's Quit, ⌘Q), a crash, a logout or shutdown, and a Restart"
        " to update whose install fails stop every terminal exactly as rule 36 says.",
        "With the switch off, or with no running row, omher does exactly what it did before:",
        "its own binary with one fixed argument, `omher --terminal-keeper`, and nothing in its environment but `HOME`,",
        "its link id, its size, its program's pid and that program's start (read from the system's process table), the"
        " variables it was started with (its account's home variable,"
        " `OMHER_TERMINAL_LINK`), the shell it started, its Program Resume token and record (rule 11), and the output held"
        " for it;",
        "it reads each one into a buffer of at most 1 MiB, and past that stops reading it,",
        "It listens on a socket in `~/.omher/keep/`, a folder only this user can enter (0700,",
        "Nothing about a terminal is written to disk beyond what rule 11 already keeps;",
        "A connection that sends nothing (a look for a live keeper) is no request and ends nothing; any other version, a"
        " wrong token, a stop, a frame it cannot read or anything unexpected is a refusal on either side:",
        "a row that cannot cross (its start cannot be read, a field is out of bounds) is left out alone and stopped as every"
        " quit stops it, and the others still cross;",
        "at most 1 MiB a row, and past that omher stops reading that row, so its program waits on its next write and"
        " nothing is dropped;",
        "(when a token waits, it first waits up to 3 s for the old omher to let go of that lock as it ends)",
        "the keeper and both omhers signal it only while its pid is still that program; a kept row on another computer"
        " whose `ssh` ends is therefore not connected again",
        "and after it was killed the next keeper's start empties the folder",
        "The keeper never outlives 90 s after the hand-over:",
        "before the hand-over it waits at most 15 minutes",
        "Rows nobody attaches within 60 s of the take-back are ended, and a row the shell no longer holds when the page asks"
        " for it",
        "comes back as it would have without the keeper: started again by its own restore, or paused, never failed.",
        "Restart to update's prompt names the rows it keeps apart, as going on through the restart, and warns only about"
        " what it will interrupt:",
        "(the update's progress says so for as long as it waits, an administrator's password included;",
        "its end is seen when its pid goes away or is another process's (another start; checked every 200 ms) and shows"
        " without an exit code,",
        "A process of the same user can do nothing here it could not already do:",
    )

    @classmethod
    def setUpClass(cls) -> None:
        read = lambda p: p.read_text(encoding="utf-8").replace("\r\n", "\n")  # noqa: E731
        cls.doc = _flat(read(DOC))
        keep = read(SHELL / "keep.rs")
        cls.keep = keep.split("\n#[cfg(test)]\nmod tests {", 1)[0]
        cls.lib = read(SHELL / "lib.rs")
        cls.main = read(SHELL / "main.rs")
        cls.end = read(SHELL / "session_end.rs")
        cls.updates = read(SHELL / "updates.rs")
        cls.sessions = read(SHELL / "sessions.rs")
        cls.src = cls.APP / "src"

    def _fn(self, src: str, sig: str) -> str:
        return src.split(sig, 1)[1].split("\n    }\n", 1)[0]

    def _ui(self, p: str) -> str:
        return (self.src / p).read_text(encoding="utf-8").replace("\r\n", "\n")

    def test_the_rule_says_it(self) -> None:
        for sentence in self.RULE:
            self.assertIn(_flat(sentence), self.doc)

    def test_the_keeper_is_omhers_own_binary_with_one_fixed_argument(self) -> None:
        self.assertIn('pub const KEEPER_FLAG: &str = "--terminal-keeper";', self.keep)
        self.assertEqual(self.keep.count("Command::new("), 1)
        start = self._fn(self.keep, "pub fn start(exe: &Path, home: &Path)")
        self.assertIn("crate::session_end::may_start()?;", start)
        self.assertIn('cmd.arg(KEEPER_FLAG).env_clear().env("HOME", home);', start)
        self.assertIn('("keep.rs", "start", Site::Gated),', self.end)
        # the binary turns into the keeper before anything of the app starts, and only on exactly that argument
        self.assertLess(self.main.index("omher_lib::terminal_keeper(&args)"), self.main.index("omher_lib::run()"))
        self.assertIn("if args.len() != 2 || args[1] != KEEPER_FLAG {", self.keep)
        # macOS only
        self.assertIn('pub fn supported() -> bool {\n    cfg!(target_os = "macos")\n}', self.keep)
        self.assertIn('#[cfg(target_os = "macos")]\nmod imp {', self.keep)

    def test_the_numbers_the_rule_states(self) -> None:
        for line in ("pub const VERSION: u32 = 3;", "pub const HOLD_FOR: Duration = Duration::from_secs(90);",
                     "pub const WAIT_FOR_GIVE: Duration = Duration::from_secs(15 * 60);",
                     "pub const GIVE_WAIT: Duration = Duration::from_secs(2);", "pub const CLAIM_WAIT: Duration = Duration::from_secs(60);",
                     "pub const OUT_CAP: usize = 1024 * 1024;", "pub const ROWS_MAX: usize = 64;", 'pub const DIR: &str = ".omher/keep";'):
            self.assertIn(line, self.keep)
        self.assertIn("libc::poll(p.as_mut_ptr(), p.len() as _, left.as_millis().min(200) as i32);", self.keep)
        self.assertIn("thread::sleep(Duration::from_millis(200));", self.sessions.split("pub fn adopt<F>", 1)[1])
        self.assertIn("f(Output::Exit(None));", self.sessions.split("pub fn adopt<F>", 1)[1])

    def test_only_this_user_reaches_the_keeper(self) -> None:
        # the folder: made 0700, an existing one only when it is this user's own folder; the socket and token 0600
        self.assertIn("std::fs::DirBuilder::new().mode(0o700).create(&d)", self.keep)
        self.assertIn('Ok(_) => return Err("the keeper\'s folder is not this user\'s own folder".into()),', self.keep)
        self.assertIn("std::fs::set_permissions(d.join(SOCKET), std::fs::Permissions::from_mode(0o600))", self.keep)
        self.assertIn(".create_new(true).mode(0o600).custom_flags(libc::O_NOFOLLOW)", self.keep)
        # both sides check the peer's user; the token is read once, never through a link, then compared whole
        self.assertIn("libc::getpeereid(s.as_raw_fd(), &mut uid, &mut gid)", self.keep)
        self.assertEqual(self.keep.count("peer_uid(&conn) != Some(euid())"), 2)
        token = self._fn(self.keep, "fn read_token(d: &Path)")
        self.assertIn("custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)", token)
        self.assertLess(token.index("std::fs::remove_file(&p)"), token.index("f.read_to_string(&mut s)"))
        self.assertIn("same_token(&t, token)", self.keep)
        # nothing goes anywhere else: no network, no file about a terminal
        for word in ("TcpStream", "TcpListener", "reqwest", "http://", "https://", "fs::write("):
            self.assertNotIn(word, self.keep, word)

    def test_only_the_relaunch_hands_over_and_the_new_omher_takes_back_before_its_window(self) -> None:
        cleanup = self.lib.split("pub(crate) fn quit_cleanup", 1)[1].split("\n}\n", 1)[0]
        self.assertLess(cleanup.index("keep::take_armed()"), cleanup.index("shell.sessions.close_all();"))
        self.assertIn("if *code == Some(tauri::RESTART_EXIT_CODE) {\n                keep::restart_requested();", self.lib)
        armed = self._fn(self.keep, "pub fn take_armed()")
        self.assertIn("RESTARTING.load(Ordering::SeqCst) && !crate::session_end::ended_by_os()", armed)
        setup = self.lib.split(".setup(|app| {", 1)[1]
        self.assertLess(setup.index("run_mark::launched(user_home().ok());"), setup.index("keep::take_back(&home);"))
        self.assertLess(setup.index("if run_mark::holds_lock() {"), setup.index("keep::take_back(&home);"))
        self.assertLess(setup.index("keep::take_back(&home);"), setup.index("window_state::make_main("))
        # Restart to update: the keeper before the page's save, armed only after a good install, called off otherwise
        install = self.updates.split("pub async fn update_install(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("keep: Option<Vec<(u32, String)>>", install)
        self.assertLess(install.index("keep_prepare(&app, rows)"), install.index("crate::session_end::quit_and_save(&ask)"))
        self.assertIn("keep_arm(keeping);", install)
        self.assertIn("keep_call_off(&app, keeping);", install)
        self.assertIn("rows.len() > crate::keep::ROWS_MAX || rows.iter().any(|(_, l)| !crate::term_link::is_link_id(l))", self.updates)
        # the old omher lets go only on the keeper's answer, and never drops a kept writer (it would type Ctrl+D)
        hand = self.sessions.split("pub fn hand_over(", 1)[1].split("\n    }\n", 1)[0]
        self.assertLess(hand.index("if !keeper.give(rows, &out, &fds) {"), hand.index("std::mem::forget(l);"))

    def test_the_page_sends_only_pty_and_link_ids_and_attaches_by_link_id(self) -> None:
        sig = re.search(r"async fn kept_attach\((.*?)\) -> ", self.lib, re.S).group(1)
        self.assertEqual({p.split(":")[0].strip() for p in sig.split(",") if ":" in p}, {"app", "shell", "link", "remote", "on_data", "on_exit"})
        self.assertIn('let taken = keep::claim(&link).ok_or("no terminal was kept for that row")?;', self.lib)
        # the row's run is the kept program's own (rule 66's hook records count from it): its start, read from the
        # process table, and nothing else of the process
        self.assertIn("let started = u64::try_from(taken.row.start / 1000).ok().filter(|ms| *ms > 0);", self.lib)
        # review K2: every signal to a kept program first checks that its pid is still that program (its start)
        self.assertIn("crate::program_resume::proc_info(pid).is_none_or(|p| p.start != start || p.uid != euid())", self.keep)
        self.assertNotIn("pid_gone(", self.keep.split("#[cfg(test)]\n    pub fn pid_gone", 1)[0].split("pub fn program_gone", 1)[1])
        # review K3 and K5
        self.assertIn("Err(e) if e == NOTHING => continue,", self.keep)
        self.assertIn("pub const LOCK_WAIT: Duration = Duration::from_secs(3);", self.keep)
        setup = self.lib.split(".setup(|app| {", 1)[1]
        self.assertLess(setup.index("run_mark::wait_free(&home, keep::LOCK_WAIT);"), setup.index("run_mark::launched(user_home().ok());"))
        self.assertIn("termActs.patch(id, { runAt: got.started }, true);", self._ui("sessions/sessions.ts"))
        host = self._ui("sessions/host.ts")
        self.assertIn('return invoke<{ id: number; cols: number; rows: number; started?: number }>("kept_attach", { link, remote, onData: data, onExit: exit });', host)
        updater = self._ui("sidebar/updater.ts")
        self.assertIn('install: async () => invoke<void>("update_install", { keep: await keepForUpdate() }),', updater)
        sessions = self._ui("sessions/sessions.ts")
        keep_rows = sessions.split("  const keepable = (): { id: string; pty: number; link: string }[] => {", 1)[1].split("\n  };\n", 1)[0]
        self.assertIn("if (!readTermSettings().keepOnUpdate || !keepSupported()) return [];", keep_rows)
        self.assertIn("rows.push({ id: r.id, pty: t.hostId, link: r.linkId });", keep_rows)
        self.assertIn("return keepable().map((k) => [k.pty, k.link] as KeepRow);", sessions)
        # the prompt warns only about what the restart interrupts (rule 69); a refused attach restores as before
        self.assertIn("const risks = all.filter((r) => !r.kept);", self._ui("sidebar/UpdateConfirm.tsx"))
        self.assertIn("if (fallback?.start) {", sessions)
        kept = self._ui("sessions/kept.ts")
        self.assertIn("return [...new Set(v.filter((x): x is string => typeof x === \"string\" && isLinkId(x)))].slice(0, 64);", kept)
        self.assertIn('format!("window.__OMHER_KEPT__ = {};"', self.keep)
        # a kept row is never asked about by rule 36's question
        self.assertIn("startAsk(ask, previous.sessions.filter((s) => !isKept(s.linkId)))", self._ui("app/resumeBoot.ts"))

    def test_the_switch_is_on_by_default_on_macos_only(self) -> None:
        settings = self._ui("sessions/term/settings.ts")
        self.assertIn("  keepOnUpdate: true,\n", settings)
        self.assertIn("    keepOnUpdate: bool(o.keepOnUpdate, d.keepOnUpdate),\n", settings)
        page = self._ui("settings/terminal/TerminalPage.tsx")
        self.assertIn('{isMac() && (\n          <Row title={t("term.keepOnUpdate")}', page)
        self.assertIn('{ title: "term.keepOnUpdate", alias: "term.keepOnUpdateAlias", when: "mac" },', self._ui("settings/search.ts"))


class ConversationMovesToAnotherComputer(unittest.TestCase):
    """Rule 70: a TERMINALS Claude Code conversation continues on a Remote machine only on the person's click and a
    dialog; one read-only check `ssh`, one copy `ssh` that writes one file through a temporary name and never
    overwrites, and a rule 68 row whose one constant script resumes it."""

    APP = ROOT / "apps" / "omher"
    RULE = (
        "This is the one place omher sends a coding CLI's conversation anywhere, and the one file it writes on another"
        " computer outside `~/.omher/`.",
        "Settings › Terminal \"Move to another computer\" (on by default, since nothing moves without the person's click"
        " and the dialog) turns it off;",
        "Only the person's own click starts it; no bot, setting or timer can, and one move runs at a time.",
        "that everything in the conversation will be on that computer (what the person typed or pasted, and everything Claude"
        " Code read, ran or fetched in it: file contents, command output, web and MCP results, including any keys or"
        " passwords that appeared there),",
        "and that its file stays here, so continuing it here as well makes two separate conversations;",
        "that terminal must be a Claude Code session this shell started itself with that id",
        "a list that does not answer or does not show that session refusing too.",
        "reads it whole (up to 512 MiB, twice: to hash it and to send it), refuses a link (the file, its project folder or"
        " the projects folder),",
        "no control character, `\\` or `!`, which a csh or tcsh login shell there reads as history even inside quotes,",
        "neither `CLAUDE_CONFIG_DIR` nor `CLAUDE_CODE_PROJECT_DIR_NAME` is set there, `~/.claude/projects` is a folder"
        " (Claude Code ran there) that is not a link and is the person's own (`[ -O ]`), and so is the project folder when"
        " it is there,",
        "omher's script writes nothing (what `claude --version` itself does there is Claude Code's, and is not documented),",
        "then it runs Claude Code's list once more and refuses when it shows that conversation open in a process that"
        " still runs, or does not answer;",
        "and removes it again (`rmdir`, only while empty) when this copy made it and failed,",
        "so it is shown as a copy that may have reached that computer, not as one that did not move: look there before"
        " pressing Restart here,",
        "the shell sends a fixed code with the values it needs",
        "and the page words the code in the person's language, the shell's English line standing only for a code the page"
        " does not know.",
        "While the move runs the row here says it is moving to that computer, and its Restart and Resume start nothing;",
        "a refusal before the shell stopped the row's terminal leaves the row running with nothing changed (ended, with its"
        " Restart, when its program ended by itself meanwhile);",
        "never resumes the conversation twice while that tmux session lives;",
        "an exit of 129 to 192, which is how a login shell there that ran the script in a child and waited reports a signal"
        " that ended it,",
        "and then clears its trap and removes the temporary name; before `ln` a dropped connection or a signal removes the"
        " temporary name too, and after it a signal ends the copy as one that may have landed;",
        "it runs it again right before it reads the file (the check there can take its 30 seconds: a refusal then sends"
        " nothing) and once more after the copy landed, before the move counts as done,",
        "for a kept row the dialog says to restart the row first, and once restarted it can move)",
        "that the row here will be stopped,",
        "a file outside that home, an empty file or one over 512 MiB (kasaterm's cap for one transcript),",
        "the folder exists there at the same path (`pwd -P` gives it back:",
        "a Claude Code there older than the version that wrote the conversation refuses too (advisory only: the `claude` the"
        " row there finds through tmux's environment may be another one).",
        "then stops that terminal's program as Close does (rule 11) and waits for it to end, at most 3 seconds more, and"
        " copies nothing if it did not end or was not running;",
        "removes it unless its size and sha256 there are the ones made here, links it into place with `ln`, which refuses a"
        " name that exists, so no conversation file there is ever overwritten,",
        "Nothing on this computer is changed or deleted in any case.",
        "No move starts while omher is quitting or restarting to update (rules 36 and 69), when the shell starts no `ssh`"
        " either, and a row being moved is not one Restart to update keeps (its program is stopped);",
        "`PATH=\"$PATH:$HOME/.local/bin:<rule 68's folders>\"; unset CLAUDE_CONFIG_DIR CLAUDE_CODE_PROJECT_DIR_NAME; cd --"
        " '<folder>' || exit 1; claude --resume <id>; exec \"${SHELL:-/bin/sh}\" -l`",
        "reads at most the first 256 KB (at most 200 lines) and the last 1 MB of a file (except as rule 70 says),",
        "only the checked id and the quoted folder vary,",
    )
    # the sentences of rules 17, 31 and 68 this rule made false, as they now read
    CHANGED = (
        "writes nothing there and sends nothing anywhere, except as rule 70 says.",
        "A TERMINALS row on that computer is a `ssh` of its own, rule 68's, and moving a conversation there takes two more,"
        " rule 70's.",
        "never anything under that computer's Hermes home; the one other file omher writes on that computer is the"
        " conversation rule 70 moves)",
        "and the person's own keys and pastes in that row; nothing else of this computer, except the conversation rule 70"
        " moves.",
        "a row rule 70 opens for a moved conversation has the one other script that rule states.",
        "and for a row rule 70 opens its conversation id and folder;",
    )

    @classmethod
    def setUpClass(cls) -> None:
        cls.doc = _flat(DOC.read_text(encoding="utf-8"))
        cls.rs = (SHELL / "conv_move.rs").read_text(encoding="utf-8").replace("\r\n", "\n").split("#[cfg(test)]\nmod tests", 1)[0]
        cls.lib = (SHELL / "lib.rs").read_text(encoding="utf-8").replace("\r\n", "\n")
        cls.end = (SHELL / "session_end.rs").read_text(encoding="utf-8").replace("\r\n", "\n")

    def _fn(self, src: str, sig: str) -> str:
        return src.split(sig, 1)[1].split("\n}\n", 1)[0]

    def test_the_rule_says_it(self) -> None:
        for sentence in self.RULE + self.CHANGED:
            self.assertIn(_flat(sentence), self.doc)

    def test_the_caps_and_the_checked_inputs(self) -> None:
        self.assertIn("pub const MAX_BYTES: u64 = 512 * 1024 * 1024;", self.rs)
        self.assertIn("pub const SLUG_MAX: usize = 200;", self.rs)
        self.assertIn("pub const FOLDER_MAX: usize = 1024;", self.rs)
        self.assertIn("pub const CHECK_WAIT: Duration = Duration::from_secs(30);", self.rs)
        self.assertIn("pub const COPY_WAIT: Duration = Duration::from_secs(15 * 60);", self.rs)
        self.assertIn("pub const STOP_WAIT: Duration = Duration::from_secs(3);", self.rs)
        self.assertIn('pub const CLI_DIRS: &str = "$HOME/.local/bin";', self.rs)
        self.assertIn("crate::sessions::is_uuid(id) && !id.bytes().any(|b| b.is_ascii_uppercase())", self._fn(self.rs, "pub fn valid_conv_id("))
        folder = self._fn(self.rs, "pub fn valid_folder(")
        for part in ("cwd.len() <= FOLDER_MAX", "cwd.starts_with('/')", "c.is_control() || c == '\\\\'", 'p != "." && p != ".."'):
            self.assertIn(part, folder)
        # every input of a script is checked or quoted; the folder only through sh_quote
        for fn in ("pub fn check_script(", "pub fn copy_script(", "pub fn resume_inner("):
            body = self._fn(self.rs, fn)
            self.assertTrue("project_dir(cwd)?" in body or "valid_folder(cwd)" in body, fn)
            self.assertIn("valid_conv_id(id)", body)
        self.assertIn("dir = sh_quote(cwd)", self._fn(self.rs, "pub fn check_script("))
        self.assertIn("!valid_sha(sha) || bytes == 0 || bytes > MAX_BYTES", self._fn(self.rs, "pub fn copy_script("))

    def test_the_copy_writes_through_a_temporary_name_and_never_overwrites(self) -> None:
        copy = self._fn(self.rs, "pub fn copy_script(")
        for part in ("umask 077", ".omher-part", "( set -C; cat > ", "sha256sum < ", "shasum -a 256 < ", "ln -- ", "trap 'fail {WRITE_FAILED}'",
                     "rmdir -- ", "trap - HUP INT TERM PIPE; rm -f -- ", "[ -O \\\"$p\\\" ]", "[ ! -L \\\"$s\\\" ]", "CLAUDE_CODE_PROJECT_DIR_NAME",
                     "if [ -e \\\"$f\\\" ] || [ -L \\\"$f\\\" ]; then exit {ALREADY_THERE}; fi;"):
            self.assertIn(part, copy, part)
        self.assertNotIn("mv ", copy)
        check = self._fn(self.rs, "pub fn check_script(")
        for word in ("mkdir", " cat ", "ln ", "rm ", "mv "):
            self.assertNotIn(word, check, word)
        send = self._fn(self.rs, "pub fn send(")
        self.assertLess(send.index("Moving::take()?"), send.index("check(program"))
        # the hash first, then rule 68's look, then the one stream; a failure once it streamed says it may be there now
        order = ["sha256_of(open_plain(&here.file)?)?", "crate::rterm::looked(program, args, crate::rterm::LOOK_WAIT.min(wait))?",
                 "match run_ssh(program, &args, Some(file), wait) {", "Err(e) if e == TIMED_OUT => return Err(may_be_there(Refusal::new(\"timeout\", e))),",
                 "if matches!(code, Some(255) | None) || code.is_some_and(is_signal_exit) {", 'return Err(may_be_there(Refusal::new("unconfirmed", "that computer did not confirm the copy")));']
        self.assertEqual([send.index(x) for x in order], sorted(send.index(x) for x in order))
        # nothing on this computer is written or removed
        for word in ("fs::write", "remove_file", "remove_dir", "rename(", "create_dir", "File::create", "set_len"):
            self.assertNotIn(word, self.rs, word)

    def test_every_ssh_is_looked_at_first_and_starts_from_one_gated_place(self) -> None:
        # rule 68's own look (rterm.rs `looked`: refusal, the later options when this ssh knows them, a second look)
        run = self._fn(self.rs, "fn run(")
        self.assertLess(run.index("crate::rterm::looked(program, args, crate::rterm::LOOK_WAIT.min(wait))?"), run.index("run_ssh(program, &args, stdin, wait)"))
        ssh = self._fn(self.rs, "fn run_ssh(")
        self.assertIn("crate::session_end::may_start()?;", ssh)
        self.assertIn("cmd.process_group(0);", ssh)
        self.assertIn("stdin(if stdin.is_some() { Stdio::piped() } else { Stdio::null() })", ssh)
        self.assertEqual(self.rs.count("Command::new("), 1)
        self.assertIn('("conv_move.rs", "run_ssh", Site::Gated),', self.end)
        args = self._fn(self.rs, "pub fn ssh_args(")
        self.assertIn('["-T", "-x", "-a"]', args)
        self.assertIn("crate::rterm::options(&mut a);", args)
        start = self._fn(self.rs, "pub fn start_args(")
        self.assertIn('["-t", "-x", "-a"]', start)
        prep = self._fn(self.rs, "pub fn prepare(")
        self.assertLess(prep.index("crate::rterm::valid_id(link)"), prep.index("crate::rterm::target("))
        self.assertIn("crate::rterm::looked(program, args, wait)", prep)
        for word in ('"-L"', '"-R"', '"-D"', '"-f"', '"-N"', "reqwest"):
            self.assertNotIn(word, self.rs, word)

    def test_the_start_is_rule_68s_script_with_claudes_own_resume(self) -> None:
        inner = self._fn(self.rs, "pub fn resume_inner(")
        self.assertIn('"{path}; unset CLAUDE_CONFIG_DIR CLAUDE_CODE_PROJECT_DIR_NAME; cd -- {dir} || exit 1; claude --resume {id}; exec \\"${{SHELL:-/bin/sh}}\\" -l"', inner)
        cmd = self._fn(self.rs, "pub fn start_command(")
        self.assertIn('format!("exec tmux new-session -A -s {SESSION_PREFIX}{link} {}", sh_quote(&format!("sh -c {}", sh_quote(&inner))))', cmd)
        self.assertIn("crate::rterm::script(link, &tmux)", cmd)

    def test_the_page_sends_only_ids_an_account_and_a_terminal(self) -> None:
        # only the computer, the conversation and the row's running terminal; the shell ties them (review M1)
        check = re.search(r"async fn move_check\((.*?)\) -> ", self.lib, re.S).group(1)
        self.assertEqual({p.split(":")[0].strip() for p in check.split(",") if ":" in p}, {"shell", "on", "conv", "pty"})
        send = re.search(r"async fn move_send\((.*?)\) -> ", self.lib, re.S).group(1)
        self.assertEqual({p.split(":")[0].strip() for p in send.split(",") if ":" in p}, {"shell", "on", "conv", "pty"})
        cbody = self._fn(self.lib, "async fn move_check(")
        self.assertIn("conv_move::bound(sessions.claude_conv(pty).as_deref(), &conv, listed.as_deref(), &seen.tree)?;", cbody)
        body = self._fn(self.lib, "async fn move_send(")
        order = ["let listed = agent_state::list_now(&seen.home, &seen.account_env);",
                 "conv_move::bound(sessions.claude_conv(pty).as_deref(), &conv, listed.as_deref(), &seen.tree)?;",
                 "sessions.close_wait(pty, conv_move::STOP_WAIT)",
                 "let after = agent_state::list_now(&seen.home, &seen.account_env);",
                 "conv_move::not_open(after.as_deref(), &conv, conv_move::pid_alive).map_err(stopped)?;",
                 "conv_move::send(ssh.as_os_str(), &home, remote_active, &on, &seen.home, &conv, conv_move::COPY_WAIT, &not_open_here).map_err(stopped)"]
        self.assertEqual([body.index(x) for x in order], sorted(body.index(x) for x in order))
        self.assertNotIn("listed_now", body)
        # and right before the file is read and after the copy landed (review S-R1)
        self.assertIn("let not_open_here = || conv_move::not_open(agent_state::list_now(&seen.home, &seen.account_env).as_deref(), &conv, conv_move::pid_alive);", body)
        send_fn = self._fn(self.rs, "pub fn send(")
        steps = ["check(program, home, remote_active, on, root, id, CHECK_WAIT.min(wait))?;", "not_open_here()?;",
                 "sha256_of(open_plain(&here.file)?)?", "match run_ssh(program, &args, Some(file), wait) {",
                 "not_open_here().map_err(may_be_there)?;", "Ok(Sent { cwd: here.cwd, bytes })"]
        self.assertEqual([send_fn.index(x) for x in steps], sorted(send_fn.index(x) for x in steps))
        # every "cannot tell" refuses
        bound = self._fn(self.rs, "pub fn bound(")
        self.assertIn("let listed = listed.ok_or_else(", bound)
        self.assertIn("if mine.is_empty() {", bound)
        self.assertIn("let listed = listed.ok_or_else(", self._fn(self.rs, "pub fn not_open("))
        start = self._fn(self.lib, "async fn rterm_start(")
        self.assertIn("conv_move::prepare(&ssh, &home, remote_active, &on, &link, &m.cwd, &m.conv, rterm::LOOK_WAIT)?", start)
        # the same `ssh` file as rule 68's rows, by its absolute path, for the check, the copy and the start there;
        # found before the row here is stopped
        self.assertIn("let ssh = rterm::ssh_here()?.into_os_string();", start)
        self.assertIn('let ssh = rterm::ssh_here().map_err(|e| conv_move::Refusal::new("no_ssh", e))?;', self._fn(self.lib, "async fn move_check("))
        self.assertIn("conv_move::check(ssh.as_os_str(),", self._fn(self.lib, "async fn move_check("))
        self.assertLess(body.index('let ssh = rterm::ssh_here().map_err(|e| conv_move::Refusal::new("no_ssh", e))?;'), body.index("sessions.close_wait(pty, conv_move::STOP_WAIT)"))
        # every refusal after the stop says the row's terminal was stopped (review M7); none before it does
        self.assertLess(body.index("conv_move::bound("), body.index("let stopped = |mut r: conv_move::Refusal|"))
        self.assertLess(body.index("let stopped = |mut r: conv_move::Refusal|"), body.index("sessions.close_wait(pty, conv_move::STOP_WAIT)"))
        self.assertIn("r.stopped = true;", body)
        # a task that panics after the stop still reports the row stopped (review S-1)
        self.assertLess(body.index("stop_seen.store(true, std::sync::atomic::Ordering::SeqCst);"), body.index("sessions.close_wait(pty, conv_move::STOP_WAIT)"))
        self.assertIn("conv_move::joined(got, &stop_begun)", self._fn(self.lib, "async fn move_send("))
        self.assertIn("conv_move::send(ssh.as_os_str(),", body)

    def test_the_page_offers_it_behind_a_switch_on_the_persons_click_only(self) -> None:
        ui = self.APP / "src"
        read = lambda p: (ui / p).read_text(encoding="utf-8").replace("\r\n", "\n")  # noqa: E731
        settings = read("sessions/term/settings.ts")
        self.assertIn("  moveConv: true,\n", settings)
        self.assertIn("    moveConv: bool(o.moveConv, d.moveConv),\n", settings)
        host = read("sessions/host.ts")
        self.assertIn('return invoke<MoveChecked>("move_check", { on, conv, pty });', host)
        self.assertIn('return invoke<MoveSent>("move_send", { on, conv, pty });', host)
        # only the dialog calls the move, and only the row menu opens the dialog
        callers = [p.relative_to(ui).as_posix() for p in ui.rglob("*.ts*") if ".test." not in p.name and ".moveTo(" in p.read_text(encoding="utf-8")]
        self.assertEqual(callers, ["sessions/MoveConv.tsx"])
        opens = [p.relative_to(ui).as_posix() for p in ui.rglob("*.ts*") if ".test." not in p.name and "askMoveConv(" in p.read_text(encoding="utf-8")]
        self.assertEqual(sorted(opens), ["sessions/MoveConv.tsx", "sessions/SessionsSection.tsx"])


class ReadOnlyCommandLine(unittest.TestCase):
    """Rule 80: the `omher` command line takes only its own words, reads omher's own owner-only files, writes nothing,
    opens only a checked `omher://terminal/<id>` with no shell and starts no app process."""

    def setUp(self) -> None:
        text = (SHELL / "cli.rs").read_text(encoding="utf-8")
        self.prod = text.split("#[cfg(test)]\nmod tests", 1)[0]
        self.code = "\n".join(l for l in self.prod.splitlines() if not l.lstrip().startswith("//"))

    def test_the_rule_names_the_command_line(self) -> None:
        doc = DOC.read_text(encoding="utf-8")
        rule = doc.split("The omher binary has a read-only command line for agents and scripts (`cli.rs`, `cli_main`)", 1)[1].split("\n", 1)[0]
        for part in ("`ls`, `status`, `open`, `theme`, `help`, `--help`, `--skill` or `--layout-skill`", "`layout::LAYOUT_GUIDE`", "never its last printed line, `last_request`", "never a shell string",
                     "writes nothing, and all of it uses no network, starts no app process, bridge, daemon or socket", "`theme_cli.rs`", "change only the choice file of rule 120",
                     "unless `--allow-findings` is given", "a name that is no id reads nothing",
                     "`omher daemon`, `attach` and `kill`", 'Settings › Terminal "Local PTY daemon"'):
            self.assertIn(part, rule, part)

    def test_only_its_own_words_and_only_before_the_app(self) -> None:
        self.assertIn(
            'pub const COMMANDS: [&str; 11] = [\n    "ls", "status", "open", "help", "--help", "--skill", "--layout-skill",\n    "theme",\n    "daemon", "attach", "kill",\n];',
            self.code,
        )
        for removed in ("fn cmd_run(", "fn cmd_wait(", "fn cmd_read(", "fn cmd_send("):
            self.assertNotIn(removed, self.code, removed)
        # Every opt-in daemon subcommand checks require_agent_cli_opt_in before acting.
        for fn_name in ("cmd_daemon", "cmd_attach", "cmd_kill"):
            body = self.code.split(f"fn {fn_name}(", 1)[1].split("\n}\n", 1)[0]
            self.assertIn("require_agent_cli_opt_in(home, err)", body, fn_name)
        # Inside daemon.rs, serve, ensure_running, and handle_client all enforce the owner-only file opt-in,
        # and OMHER_AGENT_CLI env override is restricted to cfg!(test).
        daemon_src = (SHELL / "daemon.rs").read_text(encoding="utf-8")
        daemon_prod = daemon_src.split("#[cfg(test)]\nmod tests", 1)[0]
        self.assertIn('if cfg!(test) && std::env::var("OMHER_AGENT_CLI")', daemon_prod)
        self.assertIn("let privileged = !matches!(req, Request::Ping | Request::List | Request::Shutdown);", daemon_prod)
        self.assertIn("if privileged && !reg.opt_in_enabled()", daemon_prod)
        self.assertIn("crate::appimage::host_env(&mut cmd);", daemon_prod)
        main = (SHELL / "main.rs").read_text(encoding="utf-8")
        self.assertLess(main.index("omher_lib::claude_hook_relay(&args)"), main.index("omher_lib::cli_main(&args)"))
        self.assertLess(main.index("omher_lib::cli_main(&args)"), main.index("omher_lib::run()"))

    def test_reads_only_its_own_files_and_writes_none(self) -> None:
        for banned in ("fs::write", "create_dir", "remove_file", "remove_dir", "rename(", "OpenOptions", "TcpStream", "UdpSocket", "reqwest", "set_permissions", "tauri::"):
            self.assertNotIn(banned, self.code, banned)
        self.assertIn("crate::peers::read_peers(home)", self.code)
        self.assertIn("crate::custom_agents::load(home,", self.code)
        self.assertIn("term_share::root(home)", self.code)
        # rule 34's fields only: no last line or request leaves a status file
        self.assertIn('json!({"id": r.id, "state": r.state, "cli": r.cli, "title": r.title, "folder": r.folder, "wait_kind": r.wait_kind, "written_at": r.written_at, "stale": r.stale})', self.code)
        self.assertNotIn("last_line", self.code)
        self.assertNotIn("last_request", self.code)

    def test_theme_writes_only_its_drawing_and_the_choice(self) -> None:
        for name in ("theme_cli.rs", "theme_check.rs", "theme_picture.rs", "srgb_profile.rs", "theme_preview.rs", "veil.rs"):
            code = (SHELL / name).read_text(encoding="utf-8").split("#[cfg(test)]\nmod tests", 1)[0]
            for banned in ("fs::", "OpenOptions", "Command", "TcpStream", "UdpSocket", "reqwest", "tauri::", "term_themes::save", "put_picture"):
                self.assertNotIn(banned, code, f"{name}: {banned}")
            self.assertEqual(code.count("atomic_write_owner_only"), 1 if name == "theme_cli.rs" else 0, name)
        cli = (SHELL / "theme_cli.rs").read_text(encoding="utf-8")
        self.assertIn("term_themes::root(home).join(id).join(PREVIEW)", cli)
        self.assertIn('if e.bundled { layout::config_dir(home).join(format!(".theme-preview-{id}.png")) }', cli)
        self.assertIn("term_choice::apply(home, theme)", cli)

    def test_open_is_one_checked_url_and_no_shell(self) -> None:
        self.assertEqual(self.code.count("Command::new("), 1)
        self.assertIn("let mut cmd = std::process::Command::new(program);\n    cmd.args(pre).arg(url).stdin(std::process::Stdio::null());", self.code)
        self.assertIn("crate::appimage::host_env(&mut cmd);", self.code)
        self.assertIn('("cmd", &["/c", "start", ""])', self.code)
        self.assertIn('opener(&format!("omher://terminal/{id}"))', self.code)
        self.assertIn("crate::term_link::link_id(link)", self.code)
        for banned in ('"sh"', '"-c"', '"bash"', "powershell"):
            self.assertNotIn(banned, self.code, banned)


class DiffCommentsNeverSubmit(unittest.TestCase):
    """Rule 81: the Diff tab's comments go to the bot's composer as a draft (never chat.send) or into a terminal agent's
    input as one paste through termDeliver's own checks, never an Enter; nothing is written to disk."""

    SRC = ROOT / "apps" / "omher" / "src"

    def _read(self, p: str) -> str:
        return (self.SRC / p).read_text(encoding="utf-8").replace("\r\n", "\n")

    def test_the_bot_gets_a_draft_and_the_terminal_a_paste_without_enter(self) -> None:
        tab = self._read("elsewhere/PanelTabs.tsx")
        self.assertIn("await act().draftTo(bot.name, diffBundle(ref, comments));", tab)
        self.assertIn("const st = await getTermShare().place(x.id, diffBundle(ref, comments));", tab)
        for word in ("sendTo(", "startTaskThread(", "threadSend(", ".send(", "typeAllowed("):
            self.assertNotIn(word, tab, word)
        share = self._read("sessions/termShare.ts")
        self.assertIn("deliver.allow(key, id, prompt, bound, { enter: false });", share)
        deliver = self._read("sessions/termDeliver.ts")
        self.assertIn("if (!j.enter) return place(j);", deliver)
        place = deliver.split("const place = async (j: Job) => {", 1)[1].split("\n  };", 1)[0]
        self.assertIn('io.release(j.session, "text")', place)
        self.assertNotIn("enter", place.replace("place", ""))

    def test_the_bundle_is_printable_and_capped_and_kept_in_memory_only(self) -> None:
        src = self._read("elsewhere/diffComments.ts")
        self.assertIn('import { codeSpan, MESSAGE_CHARS, NAME_CHARS, printable } from "../handover/message";', src)
        self.assertIn("if (size(full) <= MESSAGE_CHARS) return full;", src)
        self.assertIn("export const LINE_TEXT_CHARS = 160;", src)
        self.assertIn("d.base || d.head ? `${d.scope}\\n${d.base ?? \"\"}\\n${d.head ?? \"\"}\\n${d.patch}`", src)
        for word in ("localStorage", "sessionStorage", "invoke(", "bridge.request", "writeFile"):
            self.assertNotIn(word, src, word)


class DiffShipRowIsRule93(unittest.TestCase):
    """Rule 93: the Diff tab's ship row is omher's only git write. Every write goes through _git_ship (fixed argv shapes,
    no shell, the inherited redirection dropped), in a worktree of the bot's own scan; the readers of rule 10 and 62
    stay free of any write; `gh pr create` runs only through _ship_gh under gh's own login, else the compare page."""

    RULE_93 = (
        "93. The Diff tab (rule 10's `panel.diff` of one worktree) has a ship row:",
        "each enabled only when its step makes sense and each run only on its own press.",
        "These are omher's only git writes, run through `_git_ship` alone with no shell and one of its fixed argv shapes"
        " (`SHIP_GIT`): `git add -A -- .`",
        "`git commit --cleanup=whitespace -F -` with the message on stdin",
        "`git push -u <remote> refs/heads/<branch>:refs/heads/<branch>`",
        "the path must be a worktree in a fresh scan of that bot's own worktrees (rule 10's folders), and anything else is"
        " refused.",
        "omher never passes `--force`, `--force-with-lease`, `--no-verify`, `--mirror`, `--delete`, `--all` or `--tags`,",
        "never pushes a detached HEAD, `main`, `master` or the remote's default branch",
        "omher reads, prints and stores no token, and takes any `user:token@` out of what git or `gh` says.",
        "`gh pr create --repo=<owner>/<repo> --head=<branch> --base=<default> --title=<title> --body-file=-` with the body"
        " on stdin under gh's own login;",
        "`https://github.com/<owner>/<repo>/compare/<base>...<branch>?expand=1`",
        "Another host gets no Open PR.",
        "The row appears only in the `Uncommitted` view (including its last-commit fallback) and is omitted in the `Branch` view.",
    )
    READERS = ("_git", "_git_capped", "_hardened", "_parse_diff_files", "_read_branch_diff", "read_diff",
               "read_worktrees", "cached_worktrees", "read_folder_git",
               "term_git_read", "parse_status_v2", "folder_git_stamp", "_status_entries", "ship_state", "_ship_where",
               "_ship_default_with_source", "_ship_default", "op_panel_diff", "op_panel_worktrees",
               "op_term_git_status", "op_panel_ship_state")
    # a git write is a call whose argv starts with the verb (`(['commit', ...`); `cur['add']` in read_diff is a count key
    WRITE_TOKENS = ("(['commit'", "(['push'", "(['add'", "(['checkout'", "(['reset'", "(['merge'", "_git_ship(", "ship_commit",
                    "ship_push", "_ship_gh", "write_text", "write_bytes", "unlink", "rename", "replace(", "os.remove")

    @classmethod
    def setUpClass(cls) -> None:
        cls.src, cls.tree, cls.fns = _bridge_ast()

    def body(self, name: str) -> str:
        fn = self.fns[name]
        return ast.unparse(ast.Module(body=fn.body[1:] if ast.get_docstring(fn) else fn.body, type_ignores=[]))

    def callers(self, name: str) -> list[str]:
        return sorted(n for n, f in self.fns.items() if n != name
                      and any(isinstance(c, ast.Name) and c.id == name for c in ast.walk(f)))

    def const(self, name: str):
        return ast.literal_eval(next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                                     and getattr(n.targets[0], "id", "") == name))

    def test_the_rule_is_stated(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for sentence in self.RULE_93:
            self.assertIn(_flat(sentence), text)

    def test_reads_stay_read_only(self) -> None:
        self.assertEqual(self.const("GIT_READS"), {("worktree", "list"), ("rev-parse",), ("status",), ("diff",), ("log",),
                                                   ("merge-base",), ("version",), ("config",)})
        for name in self.READERS:
            code = self.body(name)
            for word in self.WRITE_TOKENS:
                self.assertNotIn(word, code, f"{name}: {word}")

    def test_git_ship_is_the_one_writer_with_fixed_shapes(self) -> None:
        self.assertEqual(self.const("SHIP_GIT"), {("add",), ("commit",), ("push",), ("remote", "get-url")})
        self.assertIn('SHIP_PROTECTED = frozenset({"main", "master"})', self.src)
        ship = self.body("_git_ship")
        self.assertIn("if head not in SHIP_GIT or any(", ship)
        for flag in ("'--force'", "'--force-with-lease'", "'--no-verify'", "'-f'", "'-n'", "'--mirror'", "'--delete'",
                     "'--all'", "'--tags'"):
            self.assertIn(flag, ship, flag)
        self.assertIn("if not _GIT_REDIRECT.fullmatch(k.upper())", ship)
        self.assertIn("'GIT_TERMINAL_PROMPT': '0'", ship)
        self.assertIn("subprocess.run(['git', '-c', 'core.quotepath=off', *args], cwd=str(cwd), input=stdin_text,", ship)
        self.assertNotIn("shell=True", ship)
        self.assertEqual(self.callers("_git_ship"), ["_ship_remote_url", "ship_commit", "ship_push"])
        self.assertEqual(self.body("_ship_remote_url"), "return _git_ship(['remote', 'get-url', remote], cwd, timeout=GIT_TIMEOUT)")
        commit = self.body("ship_commit")
        self.assertIn("_git_ship(['add', '-A', *(['--', '.'] if files is None else added)], w['path'])", commit)
        self.assertIn("argv = ['commit', '--cleanup=whitespace', '-F', '-', *([] if files is None else ['--only', *named])]", commit)
        self.assertIn("with _ship_names(add_spec) as added, _ship_names(spec) as named:", commit)
        self.assertIn("status = _git(SHIP_STATUS, w['path'])", commit)
        names = self.body("_ship_names")
        self.assertIn("yield [f'--pathspec-from-file={tmp}', '--pathspec-file-nul']", names)
        self.assertIn("os.unlink(tmp)", names)
        self.assertEqual(self.callers("_ship_names"), ["ship_commit"])
        # the Diff tab lists what a commit may take: each new file by name, never a folder that stands for later files
        self.assertEqual(self.const("SHIP_STATUS"),
                         ["status", "--porcelain", "-z", "--untracked-files=all", "--ignore-submodules=all"])
        self.assertIn("status = _git(SHIP_STATUS, w['path'], GIT_TIMEOUT, hard)", self.body("read_diff"))
        self.assertIn("_git_ship(argv, w['path'], stdin_text=msg + '\\n')", commit)
        self.assertIn("if not isinstance(f, str) or f not in changed:", commit)
        push = self.body("ship_push")
        self.assertIn("if s['block']:", push)
        self.assertIn("_git_ship(['push', '-u', remote, f'refs/heads/{branch}:refs/heads/{branch}'], w['path'],", push)

    def test_the_worktree_is_the_bots_own_from_a_fresh_scan(self) -> None:
        tree = self.body("_ship_tree")
        self.assertIn("trees = read_worktrees(profile_dir) if fresh else cached_worktrees(profile_dir)", tree)
        self.assertIn("raise BridgeError('not_found', 'not a worktree this bot worked in')", tree)
        for name in ("ship_commit", "ship_push", "ship_pr"):
            self.assertIn("w = _ship_tree(profile_dir, path, fresh=True)", self.body(name), name)
        refuse = self.body("ship_refusal")
        for want in ("if not branch:\n    return 'detached'", "if branch in SHIP_PROTECTED:\n    return 'protected'",
                     "if default and branch == default:\n    return 'default'"):
            self.assertIn(want, refuse)
        for op in ("op_panel_ship_state", "op_panel_commit", "op_panel_push", "op_panel_open_pr"):
            self.assertIn("bot = self._bot(p.get('bot'))", self.body(op), op)

    def test_gh_runs_two_fixed_verbs_under_its_own_login(self) -> None:
        gh = self.body("_ship_gh")
        self.assertIn("if argv[:2] not in (['auth', 'status'], ['pr', 'create']):", gh)
        self.assertIn("if not _GIT_REDIRECT.fullmatch(k.upper())", gh)
        self.assertIn("'GIT_TERMINAL_PROMPT': '0'", gh)
        self.assertIn("'GH_PROMPT_DISABLED': '1'", gh)
        for word in ("token", "GH_TOKEN", "GITHUB_TOKEN", "shell=True"):
            self.assertNotIn(word, gh, word)
        pr = self.body("ship_pr")
        self.assertIn("_SHIP_LOCK.acquire(blocking=False)", pr)
        self.assertIn("_ship_gh(gh, ['auth', 'status', '--hostname', 'github.com'], w['path'], '', 10.0)", pr)
        self.assertIn("['pr', 'create', f'--repo={repo}', f'--head={branch}', f'--base={base}', f'--title={title}',"
                      " '--body-file=-']", pr)
        self.assertIn("if not s['github']:", pr)
        self.assertIn('compare = f"https://github.com/{repo}/compare/', pr)
        self.assertEqual(self.callers("_ship_gh"), ["ship_pr"])

    def test_the_page_sends_no_argv_and_a_peer_bot_gets_no_row(self) -> None:
        ui = ROOT / "apps" / "omher" / "src"
        text = (ui / "elsewhere" / "DiffShip.tsx").read_text(encoding="utf-8")
        ship = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("//"))  # code, not comments
        self.assertEqual(sorted(set(re.findall(r"act\(\)\.(\w+)\(", ship))), ["shipCommit", "shipPr", "shipPush"])
        self.assertIn("act().shipCommit(bot.name, path, message, files.filter((f) => picked.has(f)))", ship)
        for bad in ("invoke(", "bridge.request", "argv", "--force"):
            self.assertNotIn(bad, ship, bad)
        tab = (ui / "elsewhere" / "PanelTabs.tsx").read_text(encoding="utf-8")
        self.assertIn('{!bot.host && d.scope !== "branch" && <DiffShip bot={bot} path={target} diff={d} onChanged={diff.reload} />}', tab)
        for op in ("panel.ship_state", "panel.commit", "panel.push", "panel.open_pr"):
            self.assertNotIn(f'"{op}"', self.src.split("PEER_FORWARD = frozenset({", 1)[1].split("})", 1)[0], op)


class OhMyHerCompanionChat(unittest.TestCase):
    """Rule 82: oh-my-her uses a dedicated hidden local session (`her.open`), never attaches to an elsewhere or main
    session, stays out of `thread.list` and `_maker`, refuses slash/reply/attachments, forwards peer her sessions only
    from `PeerLink.her`, and keeps user VRM files locally in IndexedDB."""

    def test_the_rule_documents_her_open_and_local_vrm_storage(self) -> None:
        doc = DOC.read_text(encoding="utf-8")
        rule = doc.split("82. oh-my-her", 1)[1].split("\n\n", 1)[0]
        for part in ("`her.open`", "`LOCAL_SOURCES`", "`conn.main_ids`", "prompt-level", "`PeerLink.her`", "IndexedDB (`omher-her`)"):
            self.assertIn(part, rule, part)

    def test_bridge_enforces_local_source_and_isolation_for_her(self) -> None:
        src = BRIDGE.read_text(encoding="utf-8")
        self.assertIn('HER_TITLE = "oh-my-her · chat"', src)
        self.assertIn('HER_NOTE_TAG = "[oh-my-her]"', src)
        # op_her_open guards against elsewhere sources and main chat ids
        op_open = src.split("async def op_her_open(", 1)[1].split("\n    async def ", 1)[0]
        self.assertIn('r.get("source") in LOCAL_SOURCES', op_open)
        self.assertIn("not in conn.main_ids", op_open)
        self.assertIn("hidden=True", op_open)
        # her sessions excluded from thread.list (title does not start with THREAD_PREFIX) and _maker
        self.assertFalse("oh-my-her · chat".startswith("omher · "))
        self.assertIn('if f.kind != "her" and ran(f)', src)
        # op_chat_send refuses slash commands, reply_to, attachments on her
        op_send = src.split("async def op_chat_send(", 1)[1].split("\n    async def ", 1)[0]
        self.assertIn('chat.kind == "her"', op_send)
        self.assertIn("slash commands are not supported in oh-my-her", op_send)
        self.assertIn("reply_to is not supported in oh-my-her", op_send)
        self.assertIn("attachments are not supported in oh-my-her", op_send)
        # op_chat_command rejects her
        op_cmd = src.split("async def op_chat_command(", 1)[1].split("\n    async def ", 1)[0]
        self.assertIn('chat.kind == "her"', op_cmd)
        # peer link tracks her sessions separately and forwards chat.discard
        self.assertIn("her: dict[str, str]", src)
        self.assertIn('"chat.discard"', src)
        self.assertIn('if op == "her.open"', src)

    def test_user_vrm_files_stay_local_and_capped(self) -> None:
        own = (ROOT / "apps" / "omher" / "src" / "her" / "own.ts").read_text(encoding="utf-8")
        self.assertIn("MAX_OWN_BYTES = 50 * 1024 * 1024", own)
        for banned in ("fetch(", "bridge.request", "invoke(", "WebSocket"):
            self.assertNotIn(banned, own, banned)


class ShapeByAskingLayout(unittest.TestCase):
    """Rule 83: Shape by Asking reads/writes only `~/.omher/layout.json` and `~/.omher/LAYOUT_AGENTS.md`,
    refusing symlinks on both `~/.omher` and the target files, opening with `O_NOFOLLOW | O_NONBLOCK`,
    capping size at 64 KiB, validating URLs/accent/width, and spawning no processes or network calls."""

    def setUp(self) -> None:
        text = (SHELL / "layout.rs").read_text(encoding="utf-8")
        self.prod = text.split("#[cfg(test)]\nmod tests", 1)[0]

    def test_the_rule_documents_layout_boundaries(self) -> None:
        doc = DOC.read_text(encoding="utf-8")
        rule = doc.split("83. Shape by Asking", 1)[1].split("\n\n", 1)[0]
        for part in (
            "`~/.omher/layout.json`",
            "`~/.omher/LAYOUT_AGENTS.md`",
            "64 KiB",
            "`O_NOFOLLOW | O_NONBLOCK`",
            "`0600`",
            "never touches Hermes' `kanban.db`",
            "`lead`",
            "`untrackedSpaces`",
            "`quietThreadToasts`",
            "never folder paths",
            "spawns no child processes",
        ):
            self.assertIn(part, rule, part)

    def test_lead_preferences_are_bounded_local_ui_state(self) -> None:
        for part in ("pub lead: Option<LeadConfig>", "deny_unknown_fields", "320..=640",
                     "untracked_bots.len() <= 64", "untracked_spaces.len() <= 128"):
            self.assertIn(part, self.prod)
        ui = ROOT / "apps" / "omher" / "src" / "lead"
        for path in (*ui.glob("*.ts"), *ui.glob("*.tsx")):
            code = path.read_text(encoding="utf-8")
            for forbidden in ("prompt.submit", "kanban.unblock", "kanban.comment", "respondApproval(", "bridge.request("):
                self.assertNotIn(forbidden, code, str(path))

    def test_layout_rs_enforces_symlink_no_follow_size_and_no_exec(self) -> None:
        self.assertIn("pub const MAX_FILE: u64 = 64 * 1024;", self.prod)
        self.assertIn("libc::O_NOFOLLOW | libc::O_NONBLOCK", self.prod)
        self.assertIn("meta.file_type().is_symlink()", self.prod)
        self.assertIn("open.mode(0o600).custom_flags(libc::O_NOFOLLOW);", self.prod)
        self.assertIn("if !meta.is_file()", self.prod)
        for banned in ("Command::new", "TcpStream", "UdpSocket", "reqwest", "kanban.db", "kanban_db"):
            self.assertNotIn(banned, self.prod, banned)


class BuiltInPreviewDesignMode(unittest.TestCase):
    """Rule 84: opt-in built-in localhost preview & Design Mode (off by default) runs a loopback-only authenticated
    proxy in `preview.rs` with strict CSP, external bridge script, strict postMessage origins, tunnel shutdown on
    stop/quit, and bridge-port refusal."""

    def test_the_rule_documents_preview_proxy_and_design_mode_limits(self) -> None:
        doc = DOC.read_text(encoding="utf-8")
        rule = doc.split("84. Settings › Terminal › Built-in preview", 1)[1].split("\n\n", 1)[0]
        for part in (
            "off by default",
            "`preview.rs`",
            "`getrandom`",
            "`ALLOWED_FRAME_ANCESTORS`",
            "/__omher_design_bridge_<token>.js",
            "`PreviewPane.tsx`",
            "`Shutdown::Write`",
            "`quit_cleanup`",
        ):
            self.assertIn(part, rule, part)

    def test_preview_is_off_by_default_and_proxy_hardening_is_in_place(self) -> None:
        settings_ts = (ROOT / "apps" / "omher" / "src" / "sessions" / "term" / "settings.ts").read_text(encoding="utf-8")
        self.assertIn("preview: false,", settings_ts)

        preview_rs = (SHELL / "preview.rs").read_text(encoding="utf-8").split("#[cfg(test)]\nmod tests", 1)[0]
        self.assertIn("getrandom::fill", preview_rs)
        self.assertIn('TcpListener::bind(("127.0.0.1", 0))', preview_rs)
        self.assertIn("pub const ALLOWED_FRAME_ANCESTORS", preview_rs)
        self.assertIn("validate_parent_origin", preview_rs)
        self.assertIn("extract_script_nonce_csp", preview_rs)
        self.assertIn("413 Payload Too Large", preview_rs)
        self.assertIn("411 Length Required", preview_rs)
        self.assertIn("Shutdown::Write", preview_rs)
        self.assertIn("tunnels.shutdown_all()", preview_rs)
        self.assertNotIn(',"*")', preview_rs)

        lib_rs = (SHELL / "lib.rs").read_text(encoding="utf-8")
        self.assertIn("PreviewProxies::with_forbidden_check", lib_rs)
        self.assertIn("proxies.stop_all()", lib_rs)

        pane_tsx = (ROOT / "apps" / "omher" / "src" / "preview" / "PreviewPane.tsx").read_text(encoding="utf-8")
        design_pick_ts = (ROOT / "apps" / "omher" / "src" / "preview" / "designPick.ts").read_text(encoding="utf-8")
        self.assertIn("readDesignFrameMessage(e, frameRef.current?.contentWindow, frameOrigin)", pane_tsx)
        self.assertIn("if (!frame || e.source !== frame) return null;", design_pick_ts)
        self.assertIn("if (!frameOrigin || e.origin !== frameOrigin) return null;", design_pick_ts)
        self.assertIn("stopPreviewProxy(target.port)", pane_tsx)
        self.assertIn('"pointercancel"', pane_tsx)
        self.assertNotIn(', "*")', pane_tsx)


class AgyAndApiKeyUsageBoundary(unittest.TestCase):
    """Rule 17 additions: Antigravity local transcript activity and read-only Hermes state.db API-key usage."""

    def test_agy_and_api_usage_readers_stay_read_only_symlink_safe_and_honest(self) -> None:
        src = BRIDGE.read_text(encoding="utf-8")
        agy_src = src[src.index("def _tail_lines_nofollow("):src.index("def _clean_api_provider(")]
        api_src = src[src.index("def _clean_api_provider("):src.index("def read_usage(")]
        self.assertIn("O_NOFOLLOW", agy_src)
        self.assertIn("is_symlink()", agy_src)
        self.assertIn('"windows": []', agy_src)
        self.assertNotIn("used_percent", agy_src)
        self.assertIn("ro_uri(db)", api_src)
        self.assertIn("is_symlink()", api_src)
        self.assertIn("subscription_included", api_src)
        for banned in ("write_text", "write_bytes", "unlink", "auth.json", "http.client"):
            self.assertNotIn(banned, agy_src + api_src, banned)


class TrackCDProtocolBoundary(unittest.TestCase):
    """Rules 86 and 87: canonical Hermes v0.23.6 gateway ops, no cron run_now, and symlink-safe local reads."""

    def test_rules_86_and_87_documented_and_enforced(self) -> None:
        doc = DOC.read_text(encoding="utf-8")
        self.assertIn("86. Session Time-Machine", doc)
        self.assertIn("87. Multi-Bot Rooms", doc)

        src = BRIDGE.read_text(encoding="utf-8")
        self.assertNotIn("automations.run_now", src)
        self.assertNotIn("op_automations_run_now", src)
        self.assertIn('elif typ == "btw.complete":', src)
        self.assertIn('await out(\n                "btw.answer",', src)
        self.assertIn('await self._mutate_session(conn, main, chat, "branch", payload)', src)
        self.assertIn('await self._mutate_session(conn, main, chat, "compress", {})', src)
        self.assertIn('await self._mutate_session(conn, main, chat, "reset", {})', src)
        self.assertIn('await self._mutate_session(conn, main, chat, "rewind", {"target_message_id": target_id})', src)
        self.assertIn('elif typ == "session.updated":', src)
        self.assertIn('"chat.reset"', src.split("PEER_FORWARD = frozenset({", 1)[1].split("})", 1)[0])
        self.assertIn('"chat.reset"', src.split("PEER_SESSION_OPS = frozenset({", 1)[1].split("})", 1)[0])
        self.assertIn("SLASH_CONFIRM_REPLIES = frozenset({", src)
        self.assertEqual(_mcp_writers(src)["mcp.servers.set_api_key"], {"op_apps_key_set"})  # rule 127 alone

        audit_src = src[src.index("async def op_plugins_audit("):src.index("async def op_skills_detail(")]
        self.assertIn("_ensure_omh_importable()", audit_src)
        self.assertIn("_yaml_safe_load(", audit_src)
        self.assertIn("is_symlink()", audit_src)

        skills_src = src[src.index("async def op_skills_detail("):src.index("def _catalog(")]
        self.assertIn(".usage.json", skills_src)
        self.assertIn("followlinks=False", skills_src)
        self.assertIn("is_symlink()", skills_src)

    def test_room_attachment_save_download_stays_desktop_dialog_only(self) -> None:
        import json

        doc = DOC.read_text(encoding="utf-8")
        self.assertIn("save_download", doc)

        lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        self.assertIn("async fn save_download(", lib)
        fn_body = lib[lib.index("async fn save_download("):]
        fn_body = fn_body[: fn_body.index("\n}\n")]
        self.assertIn("session_files::safe_name", fn_body)
        self.assertIn("file_download::MAX_BYTES", fn_body)
        self.assertIn("blocking_save_file()", fn_body)
        self.assertIn("file_download::save_bytes_to_path", fn_body)

        dl = (SHELL / "file_download.rs").read_text(encoding="utf-8")
        save_body = dl[dl.index("pub fn save_bytes_to_path("):]
        self.assertIn("O_NOFOLLOW", save_body)
        self.assertIn("is_symlink()", save_body)
        self.assertIn("is_dir()", save_body)
        self.assertIn("MAX_BYTES", save_body)

        phone_allow = json.loads((UI_SRC.parent / "remote" / "phone-allow.json").read_text(encoding="utf-8"))
        self.assertNotIn("save_download", phone_allow)

        guest = (SHELL / "web_preview.rs").read_text(encoding="utf-8")
        self.assertIn(".on_download(|_, _| false)", guest)

        rooms = (UI_SRC / "pages" / "Rooms.tsx").read_text(encoding="utf-8")
        self.assertIn("saveBase64Download(", rooms)
        self.assertNotIn("triggerBase64Download", rooms)


class UsageCliQuotaBoundary(unittest.TestCase):
    """Rule 17 addition (#3480): fixed read-only CLI quota reads for `agy usage --json` and `ocx account list --quota --json`."""

    def test_usage_cli_only_runs_fixed_readonly_argv_without_refresh(self) -> None:
        src = BRIDGE.read_text(encoding="utf-8")
        cli_src = src[src.index("_USAGE_CLI_ARGV:"):src.index("def _read_jobs(")]
        self.assertIn('"agy": ("usage", "--json")', cli_src)
        self.assertIn('"ocx": ("account", "list", "--quota", "--json")', cli_src)
        self.assertIn("_CLI_USAGE_CACHE_TTL = 60.0", cli_src)
        self.assertIn("_CLI_USAGE_TIMEOUT = 10.0", cli_src)
        self.assertNotIn('"--refresh"', cli_src)
        self.assertNotIn("'--refresh'", cli_src)
        for banned in ("auth.json", "write_text", "write_bytes", "unlink", "http.client"):
            self.assertNotIn(banned, cli_src, banned)


class HermesV1CloudRoomsMcpBoundary(unittest.TestCase):
    """Rules 88, 89, and 90: Hermes v1.0.0 Cloud auto-discovery, Rooms member editing, and live MCP management."""

    def test_rules_88_89_90_documented_and_enforced(self) -> None:
        doc = DOC.read_text(encoding="utf-8")
        self.assertIn("88. Hermes Cloud Machine Auto-Discovery", doc)
        self.assertIn("89. Multi-Bot Rooms Live Member Editing", doc)
        self.assertIn("90. Unified Live MCP Management", doc)

        src = BRIDGE.read_text(encoding="utf-8")
        # Rule 88: Cloud loopback allowlist forbids /token and validates loopback via voice_target.
        cloud_src = src[src.index("def cloud_supported("):src.index("def _strip_fences(")]
        self.assertIn('"/token" in path.lower()', cloud_src)
        self.assertIn("voice_target(origin)", cloud_src)
        self.assertIn("X-Hermes-Gateway-Ticket", cloud_src)
        self.assertNotIn("auth.json", cloud_src)

        # Rule 88: remoteOps.ts refuses all four cloud.* ops in remote-only mode.
        remote_ops = (ROOT / "apps" / "omher" / "src" / "lib" / "remoteOps.ts").read_text(encoding="utf-8")
        for op in ("cloud.machines", "cloud.refresh", "cloud.start", "cloud.connect"):
            self.assertRegex(remote_ops, rf'"{re.escape(op)}":\s*\{{\s*send:\s*"never"')

        # Rule 89: rooms.update_members enforces expected_revision and 2..6 members via groups.members.update.
        rm_src = src[src.index("async def op_rooms_update_members("):src.index("async def op_rooms_log(")]
        self.assertIn("expected_revision", rm_src)
        self.assertIn("2 <= len(clean_members) <= 6", rm_src)
        self.assertIn('"groups.members.update"', rm_src)

        # Rule 90: live MCP management never uses mcp.servers.set_api_key; rule 127's op alone does.
        mcp_src = src[src.index("async def op_mcp_status("):src.index("async def _apps_run(")]
        self.assertIn('"mcp.servers.status"', mcp_src)
        self.assertIn('"mcp.servers.test"', mcp_src)
        self.assertIn('"reload.mcp"', mcp_src)
        self.assertEqual(_mcp_writers(src)["mcp.servers.set_api_key"], {"op_apps_key_set"})
        self.assertNotIn("set_api_key", mcp_src)


class AutostartAndDelegationParityBoundary(unittest.TestCase):
    """Rule 91: pure file-based autostart.rs (zero spawns, symlink refusal) + delegation/roster RPCs."""

    def test_rule_91_documented_and_enforced(self) -> None:
        doc = DOC.read_text(encoding="utf-8")
        self.assertIn("91. Launch at Login and Subagent/Delegation Parity", doc)

        auto_rs = (ROOT / "apps" / "omher" / "src-tauri" / "src" / "autostart.rs").read_text(encoding="utf-8")
        self.assertNotIn("Command::new(", auto_rs)
        self.assertIn("symlink_metadata", auto_rs)
        self.assertIn('pub const BACKGROUND_FLAG: &str = "--background";', auto_rs)

        src = BRIDGE.read_text(encoding="utf-8")
        del_src = src[src.index("async def op_subagents_roster("):src.index("async def _goal_command(")]
        self.assertIn('"subagent.roster"', del_src)
        self.assertIn('"delegation.status"', del_src)
        self.assertIn('"delegation.pause"', del_src)
        self.assertIn("isinstance(paused, bool)", del_src)


class UserDeviceBridgeBoundary(unittest.TestCase):
    """Rule 92: reverse remote/Cloud agent -> local PC user_device authority and bridge relay."""

    def test_rule_92_documented_and_enforced(self) -> None:
        doc = DOC.read_text(encoding="utf-8")
        self.assertIn("92. Reverse Remote/Cloud Agent → Local PC `user_device` Bridge", doc)

        ud_rs = (ROOT / "apps" / "omher" / "src-tauri" / "src" / "user_device.rs").read_text(encoding="utf-8")
        prod_rs = ud_rs[: ud_rs.index("#[cfg(test)]")]
        self.assertEqual(prod_rs.count("Command::new("), 1)
        self.assertIn("crate::session_end::may_start()", prod_rs)
        self.assertIn("symlink_metadata", prod_rs)
        self.assertIn("cmd.env_clear()", prod_rs)
        self.assertIn("Self::Off", prod_rs)
        self.assertIn("libc::setsid()", prod_rs)

        src = BRIDGE.read_text(encoding="utf-8")
        ud_py = src[src.index("async def _send_gateway_response("):src.index("async def op_folder_open(")]
        self.assertIn('"device_bridge"', src)
        self.assertIn("if not self.clients:", ud_py)
        self.assertIn('return {"device_id": did, "mode": "off"}', ud_py)
        self.assertIn("4403", ud_py)


class AcpRegistryIsRule94(unittest.TestCase):
    """Rule 94: the official ACP registry is read with one HTTPS GET to one pinned host and two fixed paths, checked,
    cached in omher's own folder, its icons rebuilt from an SVG allow-list and drawn without inline markup; nothing
    from it is run, and adding goes through rule 11's confirm card."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.src, cls.tree, cls.fns = _bridge_ast()

    def const(self, name: str):
        node = next(n.value for n in self.tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == name)
        return ast.literal_eval(node.args[0]) if isinstance(node, ast.Call) else ast.literal_eval(node)

    def test_the_doc_states_rule_94(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for words in ("94. The official Agent Client Protocol registry", "`cdn.agentclientprotocol.com:443` only",
                      "`/registry/v1/latest/registry.json` or `/registry/v1/latest/<id>.svg`", "no redirect",
                      "at most 1 MiB for the index and 64 KiB for an icon", "`~/.omher/acp-registry/`",
                      "Nothing from the registry is ever installed or run", "refused in remote-only mode (rule 47)"):
            self.assertIn(words, text, words)

    def test_one_host_two_paths_capped(self) -> None:
        self.assertEqual(self.const("ACP_REGISTRY_HOST"), "cdn.agentclientprotocol.com")
        self.assertEqual(self.const("ACP_REGISTRY_PORT"), 443)
        self.assertEqual(self.const("ACP_REGISTRY_INDEX"), "/registry/v1/latest/registry.json")
        self.assertEqual(self.const("ACP_REGISTRY_ICON"), r"/registry/v1/latest/([a-z0-9][a-z0-9._-]{0,63})\.svg")
        self.assertEqual((self.const("ACP_REGISTRY_INDEX_MAX"), self.const("ACP_REGISTRY_ICON_MAX")), (1_048_576, 65_536))
        self.assertIn("\nACP_REGISTRY_TTL = 24 * 3600\n", self.src)
        body = ast.unparse(ast.Module(body=self.fns["acp_registry_request"].body[1:], type_ignores=[]))
        self.assertIn("http.client.HTTPSConnection(ACP_REGISTRY_HOST, ACP_REGISTRY_PORT, timeout=timeout)", body)
        self.assertIn("if path == ACP_REGISTRY_INDEX:", body)
        self.assertIn("elif ACP_REGISTRY_ICON.fullmatch(path):", body)
        self.assertIn("raise BridgeError('registry_refused'", body)
        self.assertIn("conn.request('GET', path,", body)
        self.assertIn("if status != 200:", body)
        self.assertIn("watchdog = threading.Timer(timeout, _voice_cut, (held, expired))", body)
        for banned in ("Cookie", "Authorization", "set_tunnel", "Location"):
            self.assertNotIn(banned, body, banned)
        # the path is checked before any connection is made
        self.assertLess(body.index("registry_refused"), body.index("HTTPSConnection("))
        # the request's only callers are the two cached readers, through the Bridge's injectable request
        callers = sorted(n for n, f in self.fns.items() if n != "acp_registry_request"
                         and any(isinstance(c, ast.Name) and c.id == "acp_registry_request" for c in ast.walk(f)))
        self.assertEqual(callers, ["__init__", "read_acp_registry", "read_acp_registry_icon"])

    def test_two_read_only_ops_cached_in_omhers_own_folder(self) -> None:
        self.assertIn('"acp.registry": self.op_acp_registry, "acp.icon": self.op_acp_icon,', self.src)
        reg = ast.unparse(self.fns["op_acp_registry"])
        self.assertIn("read_acp_registry, self.omher_home", reg)
        self.assertIn("refresh = p.get('refresh') is True", reg)
        self.assertIn("read_acp_registry_icon, self.omher_home, p.get('agent')", ast.unparse(self.fns["op_acp_icon"]))
        self.assertIn("Path(omher_home) / 'acp-registry'", ast.unparse(self.fns["_acp_registry_dir"]))
        store = ast.unparse(self.fns["_acp_registry_store"])
        self.assertIn("mode=448", store)  # 0o700
        self.assertIn("_atomic_write_icon_file(d / name, data)", store)
        # nothing read from the registry reaches a process: no subprocess, no exec in any of its functions
        for name in ("acp_registry_request", "parse_acp_registry", "_acp_reg_distribution", "sanitize_registry_svg",
                     "read_acp_registry", "read_acp_registry_icon", "op_acp_registry", "op_acp_icon"):
            body = ast.unparse(self.fns[name])
            for banned in ("subprocess", "Popen", "os.system", "exec(", "eval("):
                self.assertNotIn(banned, body, f"{name}: {banned}")

    def test_icons_rebuilt_from_an_allow_list(self) -> None:
        tags = self.const("_SVG_TAGS")
        for banned in ("script", "foreignObject", "image", "use", "style", "a", "animate", "set", "iframe"):
            self.assertNotIn(banned, tags, banned)
        attrs = self.const("_SVG_ATTRS")
        for banned in ("href", "xlink:href", "style", "class", "onload", "onclick", "src"):
            self.assertNotIn(banned, attrs, banned)
        self.assertFalse([a for a in attrs if a.startswith("on")])
        body = ast.unparse(self.fns["sanitize_registry_svg"])
        self.assertIn("b'<!entity' in raw.lower()", body)
        self.assertIn("if '<!doctype' in text.lower():", body)
        self.assertIn("_SVG_LOCAL_URL", body)

    def test_the_page_draws_icons_without_inline_markup_and_keeps_builtin_marks(self) -> None:
        ui = (UI_SRC / "sessions" / "RegistryBrowser.tsx").read_text(encoding="utf-8")
        self.assertNotIn("dangerouslySetInnerHTML", ui)
        self.assertNotIn("innerHTML", ui)
        self.assertIn("data:image/svg+xml;charset=utf-8,${encodeURIComponent(icon.svg)}", ui)
        self.assertIn('<HarnessMark id="generic" size={size} />', ui)
        self.assertIn("row.builtin ? <AgentMark agent={row.builtin} size={16} /> : <RegistryIcon id={a.id} size={16} />", ui)
        # copy only: the install line goes to the clipboard, never to a host call that starts anything
        self.assertIn("navigator.clipboard?.writeText(install)", ui)
        for banned in ("startTerminal", "customConfirm", "invoke("):
            self.assertNotIn(banned, ui, banned)
        page = (UI_SRC / "settings" / "agents" / "AgentsPage.tsx").read_text(encoding="utf-8")
        self.assertIn("const f = formOf(r);", page)
        self.assertIn("setForm(f);", page)
        # both ops stay on this computer (rule 47)
        ops = (UI_SRC / "lib" / "remoteOps.ts").read_text(encoding="utf-8")
        self.assertIn('"acp.registry": { send: "never", key: HERE,', ops)
        self.assertIn('"acp.icon": { send: "never", key: HERE,', ops)

    def test_the_shell_only_looks_programs_up(self) -> None:
        custom = (SHELL / "custom_agents.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        found = custom.split("pub fn found<", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("programs.iter().take(FOUND_MAX).map(|p| bare_ok(p) && dirs.iter().any(", found)
        for banned in ("Command", "save(", "write", "spawn"):
            self.assertNotIn(banned, found, banned)
        lib = (SHELL / "lib.rs").read_text(encoding="utf-8")
        cmd = lib.split("async fn custom_agents_found(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("custom_agents::found_here(&programs)", cmd)
        self.assertNotIn("confirm", cmd)


class NextPromptIsRule96(unittest.TestCase):
    """Rule 96: the opt-in next-prompt suggestion. The bridge reads OMH's own `next_prompt` contract (never a copy,
    never the instruction), hides the block while a reply streams, strips it from the final text and offers its text on
    `turn.end` by the saved mode only; the composer only fills its own box with it, and a fill sends nothing."""

    RULE_96 = (
        "96. omher shows oh-my-hermes' opt-in next-prompt suggestion (`omh theme suggest`, off by default) and never"
        " sends it.",
        "The bridge reads OMH's own stdlib-only contract for it (`omh.plugin_bundle.omh.next_prompt`, found as rule 85"
        " finds `omh`), never a copy; with no OMH that has it, or one that fails to load or lacks a part of it, replies"
        " pass as they are (looked up once per bridge run).",
        "while it streams the bridge hands the page none of the `omh-next` block that may still end it, closed or still"
        " open, nor a last line that may yet open one;",
        "neither the bridge nor the composer offers one that omher's composer would run as a command when sent,"
        " `./thread` or a `$skill` lead.",
        "While the ghost shows, Tab fills instead of moving the focus, as in the OMH TUI",
        "The bridge reads only the saved mode, never a terminal's `OMH_SUGGEST`.",
        "Tab, or ArrowRight at the end, fills the box with it, never while an input method composes; Esc, any typing, a"
        " new turn and leaving the chat drop it.",
        "Filling sends nothing and asks the bridge for nothing: the person's Enter sends it through rule 3's one"
        " `prompt.submit` call site, as any typed message.",
    )

    @classmethod
    def setUpClass(cls) -> None:
        cls.src, cls.tree, cls.fns = _bridge_ast()
        cls.composer = (UI_SRC / "chat" / "parts" / "Composer.tsx").read_text(encoding="utf-8")
        cls.keys = (UI_SRC / "chat" / "parts" / "nextPrompt.ts").read_text(encoding="utf-8")

    def test_the_doc_states_rule_96(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for sentence in self.RULE_96:
            self.assertIn(_flat(sentence), text)

    def test_the_bridge_reads_omhs_contract_and_never_the_instruction(self) -> None:
        imports = [n for n in ast.walk(self.tree) if isinstance(n, ast.ImportFrom)
                   and any(a.name == "next_prompt" for a in n.names)]
        self.assertEqual([(n.module, [a.name for a in n.names]) for n in imports],
                         [("omh.plugin_bundle.omh", ["next_prompt"])])
        self.assertIsNone(re.search(r"\.INSTRUCTION\b|\bwants_instruction\b|\bsuggest_mode\b|[\"']OMH_SUGGEST[\"']", self.src))
        self.assertIn("np.saved_mode(omh_home_for(profile))", ast.unparse(self.fns["_next_suggestion"]))

    def test_nothing_of_the_suggestion_sends_or_runs(self) -> None:
        for name in ("next_prompt_contract", "next_prompt_shown", "_next_prompt", "_next_suggestion"):
            body = ast.unparse(self.fns[name])
            for banned in ("prompt.submit", "_call(", ".call(", "subprocess", "Popen", "write_", "open("):
                self.assertNotIn(banned, body, f"{name}: {banned}")
        self.assertEqual(self.src.count("prompt.submit"), 1)

    def test_the_turn_end_offers_it_only_after_a_complete_turn(self) -> None:
        complete = ast.unparse(self.fns["_main_event"]).split("elif typ == 'message.complete':", 1)[1]
        complete = complete.split("elif typ == 'error':", 1)[0]
        self.assertIn("text, block = np.split_next_prompt(text)", complete)
        self.assertIn("await self._next_segment_end(conn, chat)", complete)
        self.assertIn("block = block or t.next.block", complete)
        # the turn ends whatever the suggestion read does
        self.assertIn("finally:\n", complete)
        done = complete.split("else:\n", complete.count("else:\n"))[-1]
        self.assertIn("if np is not None and (not quiet) and (not p.get('partial')) and (not p.get('paused')):", done)
        self.assertIn("await self._end_turn(conn, 'done', chat=chat, quiet=quiet, suggestion=suggestion, "
                      "answer_id=turn.get('final_assistant_row_id'))", done)
        for ended in ("await self._end_turn(conn, 'interrupted', chat=chat)",):
            self.assertIn(ended, complete)
        self.assertIn('fields["suggestion"] = suggestion', self.src)

    def test_every_segment_boundary_flushes_the_hold(self) -> None:
        main = ast.unparse(self.fns["_main_event"])
        for after in ("elif typ == 'tool.start':", "if text is None and (not interim):", "elif typ == 'error':"):
            branch = main.split(after, 1)[1][:600]
            self.assertIn("await self._next_segment_end(conn, chat", branch, after)
        self.assertRegex(main, r"if interim:\n\s+await self\._next_segment_end\(conn, chat\)\n")
        self.assertIn("if t.next.raw and key is not None and (t.next.key is not None) and (key != t.next.key):", main)

    def test_omhers_command_leads_and_stale_runs_are_no_suggestion(self) -> None:
        lead = next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                    and getattr(n.targets[0], "id", "") == "OMHER_COMMAND_LEAD")
        assert isinstance(lead, ast.Call)
        self.assertEqual(ast.literal_eval(lead.args[0]), r"\$|\./thread(?=\s|$)")
        suggestion = ast.unparse(self.fns["_next_suggestion"])
        self.assertIn("not OMHER_COMMAND_LEAD.match(block)", suggestion)
        self.assertIn("mark_stale(run, path,", suggestion)
        self.assertIn("and (not run.get('stale'))", suggestion)
        ghost = self.composer.split("const ghost = ", 1)[1].split(";", 1)[0]
        self.assertIn("!commandLike(suggestion, names)", ghost)
        self.assertIn("threadCommand(text)", self.keys)
        self.assertIn("startsWith(SIGIL)", self.keys)
        # a `$skill` token anywhere: toWire would lift it to a leading `/skill` on send
        self.assertIn("findTokens(text, names).length > 0", self.keys)

    def test_a_fill_only_fills_the_box(self) -> None:
        fill = self.composer.split("const fillSuggestion = () => {", 1)[1].split("\n  };", 1)[0]
        self.assertEqual([line.strip() for line in fill.strip().splitlines()],
                         ["prefilledText.current = ghost;", "placeCaret.current = ghost.length;", "edit(ghost);",
                          "dropSuggestion(bot.name);"])
        self.assertIn("outText !== prefilledText.current", self.composer)
        branch = self.composer.split("const key = suggestionKey(", 1)[1].split("return;\n                }", 1)[0]
        self.assertIn('if (key === "fill") fillSuggestion();', branch)
        self.assertIn("else dropSuggestion(bot.name);", branch)
        for banned in ("send(", "onSend", "request(", "submit"):
            self.assertNotIn(banned, branch, banned)
        code = "\n".join(line for line in self.keys.splitlines() if not line.lstrip().startswith(("//", "/*", "*")))
        self.assertNotIn('"Enter"', code)
        self.assertIn("if (!ghost || composing) return null;", code)
        for banned in ("send", "request", "bridge", "submit"):
            self.assertNotIn(banned, code, banned)

    def test_the_store_drop_dispatches_only_its_own_action(self) -> None:
        store = (UI_SRC / "state" / "store.ts").read_text(encoding="utf-8")
        drop = store.split("    dropSuggestion(key) {", 1)[1].split("\n    },", 1)[0]
        self.assertEqual(drop.strip(), 'dispatch({ type: "suggestion.drop", bot: key });')
        protocol = (UI_SRC / "lib" / "protocol.ts").read_text(encoding="utf-8")
        self.assertIn('suggestion?: { text: string; source: "hermes" | "state" };', protocol)


class RealHomeGuardIsRule97(unittest.TestCase):
    """Rule 97: only the omher app (and the peer links it opens) changes the person's own Hermes through the bridge;
    any other bridge on that home serves reads only, and the launch token never rides the argv."""

    RULE_97 = (
        "97. Only the omher app may change the person's own Hermes through the bridge.",
        "The app starts its bridge with `--app` and hands it the launch token as the first line on its"
        " stdin, never on the command line or in its environment, which other processes of the same user can read"
        " (hardening, not a boundary; nothing the bridge starts inherits the token),",
        "opens no thread from a bot's `omher-thread` block and attaches only to a gateway that already runs (it never"
        " starts one),",
        "every op outside the bridge's `GUARDED_READ_OPS` list is refused with `real_home_guarded`,",
        "This is a guard against accidents, not a security boundary.",
    )

    @classmethod
    def setUpClass(cls) -> None:
        cls.bridge = BRIDGE.read_text(encoding="utf-8")
        cls.shell = (SHELL / "bridge.rs").read_text(encoding="utf-8")
        cls.peers = (SHELL / "peers.rs").read_text(encoding="utf-8")

    def test_the_doc_states_the_rule(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for sentence in self.RULE_97:
            self.assertIn(_flat(sentence), text)

    def test_the_app_and_peer_launches_pass_app_and_keep_the_token_off_the_argv(self) -> None:
        args = self.shell.split("pub fn bridge_args(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('"--app".into()', args)
        self.assertIn('"--token-stdin".into()', args)
        self.assertNotIn('"--token".into()', args)
        self.assertNotIn("OMHER_BRIDGE_TOKEN", self.shell)
        script = self.peers.split("pub fn remote_script(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('--port {remote_port} --app --token-stdin --exit-on-stdin-eof', script)

    def test_the_guard_sits_in_the_one_dispatch_and_reads_only_listed_ops(self) -> None:
        dispatch = self.bridge.split("    async def _handle_frame(self, ws, raw) -> None:", 1)[1].split("\n    async def ", 1)[0]
        self.assertIn("if self.read_only and frame[\"op\"] not in GUARDED_READ_OPS:", dispatch)
        self.assertIn('raise BridgeError("real_home_guarded"', dispatch)
        listed = self.bridge.split("GUARDED_READ_OPS = frozenset({", 1)[1].split("})", 1)[0]
        for op in ("rooms.create", "rooms.send", "chat.send", "chat.open", "thread.create", "automations.add",
                   "bots.restart", "bots.create", "plugins.install", "rooms.disband"):
            self.assertNotIn(f'"{op}"', listed, op)
        main = self.bridge.split("async def amain(args) -> int:", 1)[1].split("\ndef main(", 1)[0]
        self.assertIn("read_only = not (args.app or args.allow_real_home) and is_real_hermes_home(home)", main)
        self.assertIn("brief_setup=not read_only", main)


class RoomOriginRecordIsRule98(unittest.TestCase):
    """Rule 98: omher records the hosted rooms it made in ~/.omher/rooms/created.json and marks every listed room's
    origin from it; no readable record means no origin, and elsewhere rows of disbanded rooms are left out."""

    RULE_98 = (
        "98. omher keeps its own record of the hosted rooms it made, because Hermes keeps no maker for a room.",
        "`~/.omher/rooms/created.json` (a new 600 temp file replaced over it, the newest 500 rooms only),",
        "a bridge that serves reads only (rule 97) writes nothing there, and a write that fails is logged and never"
        " fails the create.",
        "with no record, or one that cannot be read, it marks no origin and the page shows every room as it always did.",
        "Each stored name is cut to 80 characters and the oldest rooms are dropped until the file fits the 256 KiB a"
        " read takes,",
        "a record already past that size is not read and the next create starts it over.",
        "A room this bridge made in its current run reads as `omher` even when its write failed.",
        "a room Hermes made before the record began (its `since`, set by the first recorded create) or with no creation"
        " time gets no origin, so rooms from an omher before this rule never read as made elsewhere;",
        "when that call fails no row is left out.",
        "The record says only which rooms this omher made, not who made the others.",
    )

    @classmethod
    def setUpClass(cls) -> None:
        cls.bridge = BRIDGE.read_text(encoding="utf-8")

    def test_the_doc_states_the_rule(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for sentence in self.RULE_98:
            self.assertIn(_flat(sentence), text)

    def test_the_bridge_writes_the_record_as_the_rule_says(self) -> None:
        self.assertIn('ROOMS_CREATED_FILE = "created.json"', self.bridge)
        self.assertIn("ROOMS_CREATED_MAX = 500", self.bridge)
        self.assertIn('return Path(omher_home) / "rooms" / ROOMS_CREATED_FILE', self.bridge)
        create = self.bridge.split("async def op_rooms_create(self, p) -> dict:", 1)[1].split("\n    async def ", 1)[0]
        self.assertIn("if not self.read_only:", create)
        self.assertIn("record_created_room", create)
        self.assertIn("except Exception as e:", create)
        listed = self.bridge.split("async def op_rooms_list(self, p) -> dict:", 1)[1].split("\n    async def ", 1)[0]
        self.assertIn("if made_ids is not None:", listed)
        self.assertIn('entry["origin"] = "omher"', listed)
        # a room from before the record began (or with no creation time) is unknown, never "made elsewhere"
        self.assertIn('elif not older:', listed)
        self.assertIn("made_at < since", listed)
        self.assertIn('"groups.list", include_disbanded=True', self.bridge)
        self.assertIn("DISBANDED_ROOMS_TTL = 60.0", self.bridge)


class RealtimeVoiceIsRule99(unittest.TestCase):
    """Rule 99: realtime voice (Chained streaming STT/TTS + opt-in GPT-Live WebRTC) extends rule 54 over loopback
    without ever calling `/api/audio/voice-config` or exposing provider API keys."""

    RULE_99 = (
        "GPT-Live standby is off by default and applies only to the current call.",
        "Only an explicit new call can reopen the microphone; there is no background listener.",
        "For active dictation only, a failed STT warm-up yields a nonblocking warning code, "
        "never the error text; only an explicit missing MSVCP140 or MSVCP140_1 DLL "
        "from local STT gets Windows runtime guidance.",
        "99. Realtime voice extends rule 54 on a bot's local gateway over loopback without ever calling `/api/audio/voice-config`",
        "`GET /api/audio/voice-live/status` (`voice.live_status`,",
        "`POST /api/audio/voice-live/session` (`voice.live_session`,",
        "`POST /api/audio/stt-lease` and `POST /api/audio/tts-lease` (`voice.lease`,",
        "`voice.set_mode` calls Hermes' own `config.set` for `voice.voice_chat_mode`",
        "strictly to `/api/audio/transcribe-stream` and `/api/audio/speak-stream` using a single-use `interactive` ticket",
        "GPT-Live WebRTC (`RTCPeerConnection` and `oai-events` DataChannel in the window) is an explicit opt-in exception to rule 4:",
    )

    @classmethod
    def setUpClass(cls) -> None:
        cls.src = BRIDGE.read_text(encoding="utf-8")
        cls.tree = ast.parse(cls.src)
        cls.fns = {f.name: f for f in ast.walk(cls.tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}

    def _body(self, name: str) -> str:
        fn = self.fns[name]
        return ast.unparse(ast.Module(body=fn.body[1:] if ast.get_docstring(fn) else fn.body, type_ignores=[]))

    def test_the_doc_states_the_rule(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for sentence in self.RULE_99:
            self.assertIn(_flat(sentence), text)

    def test_live_reconnect_keeps_outstanding_work_in_chat(self) -> None:
        rule = DOC.read_text(encoding="utf-8").split("99. Realtime voice", 1)[1].split("\n100.", 1)[0]
        for phrase in (
            "bounded, settled text from the current chat session",
            "Manual reconnect shows outstanding work as status only",
            "never resubmits it, takes ownership or automatically speaks its late result",
            "A fresh delegation can start after the chat settles",
        ):
            self.assertIn(phrase, _flat(rule))

    def test_ws_relays_use_loopback_and_interactive_subprotocol_tickets(self) -> None:
        ws_ticket = self._body("voice_ws_ticket_for")
        self.assertIn("mint_ticket(home, endpoint, purpose='interactive')", ws_ticket)
        self.assertNotIn("log.", ws_ticket)
        dial = self._body("_voice_ws_dial")
        self.assertIn("host, port = voice_target(origin)", dial)
        self.assertIn("subprotocols = [VOICE_WS_SUBPROTOCOL, f'{VOICE_WS_TICKET_PREFIX}{ticket}']", dial)
        self.assertIn("proxy=None", dial)
        ws_paths = next(n.value for n in self.tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "VOICE_WS_PATHS")
        self.assertEqual(ast.literal_eval(ws_paths), {"stt": "/api/audio/transcribe-stream", "tts": "/api/audio/speak-stream"})
        self.assertNotIn("voice-config", self.src)
        # Read-only guard allows status probe, never mutating/session voice ops
        guarded = ast.literal_eval(
            next(n.value for n in self.tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "GUARDED_READ_OPS").args[0]
        )
        self.assertIn("voice.live_status", guarded)
        for mutating in ("voice.live_session", "voice.lease", "voice.set_mode", "voice.stt.start", "voice.tts.start"):
            self.assertNotIn(mutating, guarded)

    def test_ui_shows_mode_card_and_never_touches_voice_config(self) -> None:
        voice_dir = UI_SRC / "chat" / "voice"
        for p in voice_dir.glob("*.ts*"):
            self.assertNotIn("voice-config", p.read_text(encoding="utf-8"), p.name)
        card = (voice_dir / "VoiceCallCard.tsx").read_text(encoding="utf-8")
        self.assertIn("voice-call-card", card)
        self.assertIn("voice-mode-chained", card)
        self.assertIn("voice-mode-live", card)
        call = (voice_dir / "useVoiceCall.tsx").read_text(encoding="utf-8")
        self.assertIn('document.addEventListener("visibilitychange", onVis);', call)
        self.assertIn('window.addEventListener("pagehide", onHide);', call)
        self.assertIn('allowVoice("call", bot.name);', call)


class WorkLogHistoryIsRule101(unittest.TestCase):
    def test_history_is_scoped_to_bot_chat_and_threads_and_cannot_act(self) -> None:
        self.assertIn("101. A bot's main chat and omher threads", DOC.read_text(encoding="utf-8"))
        src, _, fns = _bridge_ast()
        self.assertIn('APPROVAL_HISTORY = "approval-history.json"', src)
        self.assertIn("APPROVAL_HISTORY_MAX = 2048", src)
        self.assertIn("WORK_LOG_STEPS = 500", src)
        for name in ("op_chat_open", "op_thread_open"):
            self.assertIn("work_receipts=receipts", ast.unparse(fns[name]))
            self.assertIn("work_timings=timings", ast.unparse(fns[name]))
            self.assertIn("_resumed_work(snap, receipts, timings) if running else {}", ast.unparse(fns[name]))
        for name in ("_work_step", "_work_steps", "_attach_work_logs", "_work_approvals", "_chat_receipts", "_resumed_work"):
            body = ast.unparse(fns[name])
            for forbidden in ("approval.respond", "prompt.submit", "_call(", "request_id", "execution_generation"):
                self.assertNotIn(forbidden, body)

    def test_reconciliation_keys_are_opaque_and_read_only(self) -> None:
        doc = DOC.read_text(encoding="utf-8")
        _, _, fns = _bridge_ast()
        for field in ("admission_key", "work_key", "command_at"):
            self.assertIn(f"`{field}`", doc)
        for name, value in (("_admission_key", "aid"), ("_work_step", "cid"), ("_main_event", "tool_id")):
            self.assertIn(f"_work_hash({value})[:24]", ast.unparse(fns[name]))
        self.assertIn("_admission_key(aid)", ast.unparse(fns["op_chat_send"]))
        self.assertIn("Enter and Space activate the focused button. Cancel and Escape send nothing.", doc)

    def test_live_progress_never_replays_an_action_or_an_approval(self) -> None:
        _, _, fns = _bridge_ast()
        self.assertIn("active_work", DOC.read_text(encoding="utf-8"))
        projection = ast.unparse(fns["_resumed_work"])
        for required in ("_started_admission(snap)", "_work_steps(", "_work_approvals(", "browser_label("):
            self.assertIn(required, projection)
        for method in ("op_folder_resume", "_folder_resume", "op_her_open"):
            self.assertNotIn("_resumed_work(", ast.unparse(fns[method]))

    def test_receipts_require_a_confirmed_choice_and_never_store_command_text(self) -> None:
        _, _, fns = _bridge_ast()
        answer = ast.unparse(fns["op_approval_respond"])
        self.assertLess(answer.index("await self._call("), answer.index("_update_approvals"))
        self.assertIn("result.get('status') == 'resolved'", answer)
        self.assertIn("result.get('prompt_id') == rid", answer)
        self.assertIn("_work_hash(_terminal_preview(", ast.unparse(fns["_work_receipt"]))
        writer = ast.unparse(fns["_update_approvals"])
        for required in ("_folder_chats_locked", "_write_work_file", "_valid_receipt"):
            self.assertIn(required, writer)
        for name in ("op_thread_remove", "op_bots_delete"):
            self.assertIn("_update_approvals", ast.unparse(fns[name]))


class ReadingPositionsAreRule104(unittest.TestCase):
    def test_only_bounded_position_metadata_is_saved_locally(self) -> None:
        self.assertIn("104. Reading positions", DOC.read_text(encoding="utf-8"))
        src = (UI_SRC / "chat/parts/scrollMemory.ts").read_text(encoding="utf-8")
        self.assertIn('const STORAGE = "omher.reading.v1"', src)
        self.assertIn("const LIMIT = 100", src)
        self.assertIn("saved.size > LIMIT", src)
        self.assertIn("const id = readingId(key)", src)
        self.assertIn("rows.push([id, pos.top, pos.anchor ?? null, pos.offset ?? null])", src)
        native = (SHELL_SRC / "reading_positions.rs").read_text(encoding="utf-8")
        for token in ('"reading-positions.json"', "MAX_ROWS: usize = 100", "MAX_BYTES: u64 = 16 * 1024",
                      "deny_unknown_fields", "is_finite()", "lookup_id", "open_regular_no_follow",
                      "atomic_write_owner_only", "snapshot.validate()?"):
            self.assertIn(token, native)
        for name in ("reading_positions_load", "reading_positions_save"):
            self.assertIn(f'invoke("{name}"', src)
            self.assertIn(f"pub fn {name}(", native)
        for forbidden in ("Command::new", "std::process::Command", "reqwest::", "TcpStream", "shell::"):
            self.assertNotIn(forbidden, native)
        self.assertIn("localStorage.setItem(STORAGE, JSON.stringify(rows))", src)
        self.assertEqual(src.count("invoke("), 2, "Only the two reading position commands may run")
        for forbidden in ("textContent", "innerText", "innerHTML", "bridge.request", "fetch("):
            self.assertNotIn(forbidden, src)
        boot = (UI_SRC / "app/resumeBoot.ts").read_text(encoding="utf-8")
        self.assertIn("flushScroll();", boot)
        self.assertIn("onEndSave(saveResumeNow)", boot)


class ToolDurationHistoryIsRule103(unittest.TestCase):
    def test_step_timings_are_bounded_observations_with_the_same_local_file_protections(self) -> None:
        src, _, fns = _bridge_ast()
        self.assertIn("103. When the bridge observes a `tool.complete`", DOC.read_text(encoding="utf-8"))
        self.assertIn("~/.omher/tool-durations.json", DOC.read_text(encoding="utf-8"))
        self.assertIn('TOOL_DURATIONS = "tool-durations.json"', src)
        self.assertIn("TOOL_DURATIONS_MAX = 4096", src)
        write = ast.unparse(fns["_write_work_file"])
        for required in ("_write_new", "os.replace", "MEMORY_FILE_BYTES"):
            self.assertIn(required, write)
        for name in ("_update_durations", "_update_approvals"):
            body = ast.unparse(fns[name])
            self.assertLess(body.index("_folder_chats_locked"), body.index("_write_work_file"))
        for name in ("op_thread_remove", "op_bots_delete"):
            self.assertIn("_update_durations", ast.unparse(fns[name]))
        event = ast.unparse(fns["_main_event"])
        self.assertIn("_tool_ms(p.get('duration_s'))", event)
        self.assertIn("_update_durations", event)
        for name in ("_update_durations", "_chat_durations", "_read_durations"):
            body = ast.unparse(fns[name])
            for forbidden in ("command", "arguments", "approval.respond", "prompt.submit", "request_id"):
                self.assertNotIn(forbidden, body)


class BackgroundWaitingIsRule100(unittest.TestCase):
    """Rule 100: read-only process.list count `bg_waiting` only; never expose process details or kill/stop."""

    RULE_100 = (
        "A session waiting on a background process it started with completion notification or watch patterns shows as waiting, never done",
        "The bridge calls only Hermes' own read-only `process.list` RPC scoped to an attached or live session id",
        "projects solely the non-negative integer count `bg_waiting`",
        "never calling `process.kill` or `process.stop`",
    )

    @classmethod
    def setUpClass(cls) -> None:
        cls.src, cls.tree, cls.fns = _bridge_ast()

    def _body(self, name: str) -> str:
        fn = self.fns[name]
        return ast.unparse(ast.Module(body=fn.body[1:] if ast.get_docstring(fn) else fn.body, type_ignores=[]))

    def test_the_doc_states_the_rule(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for sentence in self.RULE_100:
            self.assertIn(_flat(sentence), text)

    def test_bridge_reads_process_list_count_only_and_never_kills(self) -> None:
        self.assertNotIn('"process.kill"', self.src)
        self.assertNotIn('"process.stop"', self.src)
        probe = self._body("_session_bg_waiting")
        self.assertIn("self._read_call(conn, 'process.list', session_id=session_id)", probe)
        self.assertIn("_waiting_bg_count", probe)
        counter = self._body("_waiting_bg_count")
        for forbidden in ("command", "output", "pid", "cwd"):
            self.assertNotIn(forbidden, counter)
        self.assertIn("notify_on_complete", counter)
        self.assertIn("watch_patterns", counter)
        self.assertIn("watch_hit", counter)
        self.assertIn("started_epoch", counter)


class RoomWorkspaceMemoryAndNamedBoardIsRule111(unittest.TestCase):
    """Rule 111: Room workspace memory list/lineage/approve/reject/pin and validated named Kanban board read."""

    RULE_111 = (
        "111. The Room workspace surfaces the selected room's OMH project-memory rules and optional named Hermes Kanban board without altering rule 77's `OMH_READS` table or rule 85's export limits.",
        "Three read-only ops sit in `GUARDED_READ_OPS` and are never peer-forwarded:",
        "Three explicit-click review writes stay outside `GUARDED_READ_OPS`, serialize under the bridge's memory lock, and are never peer-forwarded:",
        "No new Hermes command, subprocess, or network request is added.",
    )

    @classmethod
    def setUpClass(cls) -> None:
        cls.src, cls.tree, cls.fns = _bridge_ast()

    def _const(self, name: str) -> ast.expr:
        for node in self.tree.body:
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
                return node.value
        raise AssertionError(name)

    def test_the_doc_states_the_rule(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for sentence in self.RULE_111:
            self.assertIn(_flat(sentence), text)

    def test_guarded_read_and_peer_forward_boundaries(self) -> None:
        guarded = ast.literal_eval(self._const("GUARDED_READ_OPS").args[0])
        for read_op in ("memory.list", "memory.lineage", "bots.kanban_board_named"):
            self.assertIn(read_op, guarded)
        for write_op in ("memory.approve", "memory.reject", "memory.pin"):
            self.assertNotIn(write_op, guarded)
        forward = {c.value for c in ast.walk(self._const("PEER_FORWARD")) if isinstance(c, ast.Constant)}
        self.assertFalse(
            {"memory.list", "memory.lineage", "memory.approve", "memory.reject", "memory.pin", "bots.kanban_board_named"} & forward
        )

    def test_write_ops_validate_ids_and_hold_memory_lock(self) -> None:
        for fn_name in ("op_memory_approve", "op_memory_reject", "op_memory_pin"):
            body = ast.unparse(self.fns[fn_name])
            self.assertIn("_validate_memory_id", body)
            self.assertIn("self._memory_lock", body)
        named_body = ast.unparse(self.fns["op_bots_kanban_board_named"])
        self.assertIn("PROFILE_ID.fullmatch", named_body)
        self.assertIn("read_named_kanban_board", named_body)

    def test_remote_ops_registers_all_six_ops(self) -> None:
        ops = (ROOT / "apps" / "omher" / "src" / "lib" / "remoteOps.ts").read_text(encoding="utf-8")
        for op in ("memory.list", "memory.lineage", "memory.approve", "memory.reject", "memory.pin", "bots.kanban_board_named"):
            self.assertIn(f'"{op}"', ops)


class RemoteWebAndMobileBoundariesRules113To118(unittest.TestCase):
    """Rules 113-118: opt-in Remote Web Mode, self-hosted Web Push, no phone preview,
    safe Git worktrees, read-only Workspace Files & Extended Diff/PR, and mobile UX / telemetry."""

    RULE_SNIPPETS = (
        "113. Remote Web Mode is opt-in",
        "enforces per-request CSP `'nonce-'`",
        "delete window.__OMHER_PHONE_TOKEN__",
        "every command and bridge op it does not name is refused, a new one too.",
        "Opening the page starts, stops, resizes or closes no terminal on the computer.",
        "No answer or event gives a phone a link's address or token",
        "A phone can still have a bot run things on the computer: by asking in a chat, where a bot can also be asked to add an automation, and by allowing a command once or for the session.",
        "A command, argument or first word that is not in that list is refused, one of a later Hermes too.",
        "Its only `/api/` routes are `/api/push/*`.",
        "114. Self-hosted RFC 8030/8291/8292 Web Push notifications",
        "No third-party webhook integrations (Slack, Discord, Telegram, ntfy, or generic webhooks) are present.",
        "never of a terminal or a coding agent, and a tap opens that bot's chat.",
        "115. A local preview is the computer's only.",
        "116. Safe Git worktree creation and removal",
        "never calls `session_close_all`.",
        "117. Workspace Files (`files.tree`, `files.search`, `files.read`)",
        "never expose `files.write`, Quick Edit, or `panel.pr_merge`, and add zero new npm dependencies",
        "118. `TermChat` (`runs.node_session_sub`, `runs.session_list`, `runs.session_get`",
        "pure-stdlib `system.telemetry` with zero subprocesses",
        "`OMHER_USAGE_ONLINE`, `_claude_live`, and `_agy_live` remain absent",
    )

    # What a phone must be refused by name; everything else outside the list is refused as well.
    NEVER_COMMANDS = (
        "shell_start", "session_start", "session_write", "session_close_all", "rterm_start", "kept_attach", "chat_start",
        "chat_input", "account_login_start", "worktree_create", "term_path_read", "custom_agent_confirm",
        "set_agent_cli_enabled", "peers_list", "peers_watch", "remote_sessions", "remote_check", "agent_state",
        "term_theme_choice",
    )
    NEVER_OP_GROUPS = (
        "term.", "term_queue.", "accounts.", "panel.", "files.", "apps.", "mcp.", "computer.", "device.", "machines.",
        "cloud.", "peers.", "fallback.", "folder.", "rollback.", "subagents.", "kanban.", "vault.",
        "connections.", "logins.", "managers.",
    )

    @classmethod
    def setUpClass(cls) -> None:
        cls.src, cls.tree, cls.fns = _bridge_ast()
        cls.omher = ROOT / "apps" / "omher"
        cls.remote = cls.omher / "remote"

    def test_the_doc_states_rules_113_to_118(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for snippet in self.RULE_SNIPPETS:
            self.assertIn(_flat(snippet), text)

    def _phone_allow(self) -> dict:
        import json

        return json.loads((self.remote / "phone-allow.json").read_text(encoding="utf-8"))

    def test_phone_commands_are_one_allow_list_in_json_wire_relay_host_and_rust(self) -> None:
        allow = self._phone_allow()
        commands = [n for g in allow["commands"] for n in g["names"]]
        server = [n for g in allow["server"] for n in g["names"]]
        self.assertEqual(server, ["bridge_url"])
        self.assertEqual(sorted(commands), ["bridge_status", "reading_positions_load", "reading_positions_save"])
        for name in self.NEVER_COMMANDS:
            self.assertNotIn(name, commands + server)

        wire_src = (self.remote / "wire.js").read_text(encoding="utf-8")
        for const, names in (("PHONE_COMMANDS", commands), ("SERVER_COMMANDS", server)):
            m = re.search(rf"const {const} = Object\.freeze\(\[(.*?)\]\);", wire_src, re.S)
            self.assertIsNotNone(m, f"{const} missing from remote/wire.js")
            self.assertEqual(re.findall(r'"([^"]+)"', m.group(1)), names)
        self.assertIn("(m.p === 0 ? serverMayRun : phoneMayRun)(m.cmd)", (self.remote / "host.js").read_text(encoding="utf-8"))
        relay_src = (self.remote / "relay.mjs").read_text(encoding="utf-8")
        self.assertIn('new URL("./phone-allow.json", import.meta.url)', relay_src)
        self.assertIn("!phoneMayRun(m.cmd)", relay_src)

        lib_rs = (SHELL / "lib.rs").read_text(encoding="utf-8")
        self.assertIn('include_str!("../../remote/phone-allow.json")', lib_rs)
        self.assertIn("phone_webview && !PHONE_COMMANDS.contains(cmd)", lib_rs)
        self.assertIn("phone_gate(tauri::generate_handler![", lib_rs)

    def test_phone_bridge_ops_are_one_allow_list_and_fail_closed(self) -> None:
        allow = self._phone_allow()
        named = [n for g in allow["ops"] for n in g["names"]]
        self.assertEqual(len(named), len(set(named)))
        for op in named:
            self.assertFalse(op.startswith(self.NEVER_OP_GROUPS), f"{op} is the computer's")
        for group in allow["server"] + allow["commands"] + allow["ops"]:
            self.assertGreater(len(group["why"]), 20)
        # a site login and a code have one place, and `secure.hold` (the push watcher's) is in no list
        self.assertEqual([(g["slot"], g["names"]) for g in allow["ops"] if "slot" in g],
                         [("login_and_code", ["secure.ready", "secure.respond"])])
        self.assertEqual([op for op in named if op.startswith("secure.")], ["secure.ready", "secure.respond"])

        server_src = (self.remote / "server.mjs").read_text(encoding="utf-8")
        self.assertIn("!phoneMayAsk(parsed.op)", server_src)
        self.assertNotIn("sock.pipe(upstream)", server_src)

        node = next(
            n.value for n in ast.walk(self.tree)
            if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "PHONE_OPS" for t in n.targets)
        )
        self.assertEqual(frozenset(ast.literal_eval(node.args[0])), frozenset(named))

        is_phone_body = ast.unparse(self.fns["_is_phone_ws"])
        self.assertIn("except Exception:", is_phone_body)
        self.assertIn("return True", is_phone_body)
        handle_body = ast.unparse(self.fns["_handle_frame"])
        # every phone frame passes the one check before any handler, one that forwards to another computer included
        self.assertLess(handle_body.index("await self._phone_frame(frame)"), handle_body.index("self.ops.get(frame['op'])"))
        self.assertLess(handle_body.index("await self._phone_frame(frame)"), handle_body.index("fn = self._peer_op"))
        self.assertNotIn("PHONE_REFUSED", self.src)
        slash = next(n.value for n in ast.walk(self.tree) if isinstance(n, ast.AnnAssign) and n.target.id == "PHONE_SLASH")
        rules = {k.value: {f.value: v for f, v in zip(rule.keys, rule.values)} for k, rule in zip(slash.keys, slash.values)}
        self.assertEqual(set(rules), {"new", "clear", "stop", "status", "usage", "help", "undo", "context", "title", "btw",
                                      "deny", "compress", "goal"})
        self.assertEqual({n for n, r in rules.items() if "text" in r}, {"new", "title", "btw", "deny", "goal"})
        self.assertLessEqual({"gate", "draft", "resume", "wait", "add", "remove"}, ast.literal_eval(rules["goal"]["not_text"]))
        self.assertEqual({n: ast.literal_eval(r["forms"]) for n, r in rules.items() if "forms" in r},
                         {"undo": r"[1-9]\d?", "deny": "all", "goal": "status|show|pause|clear"})
        # a phone's folder chats and the login cards' events stop at the one place every op and event passes
        self.assertIn("p.get('phone') is True and chat.kind != 'thread'", ast.unparse(self.fns["_target"]))
        self.assertIn("if event.startswith('secure.'):", ast.unparse(self.fns["emit"]))
        self.assertIn("for ws, f in self._secure_frames(event, bot, fields)", ast.unparse(self.fns["emit"]))
        frames = ast.unparse(self.fns["_secure_frames"])
        self.assertIn("kind in SECURE_PHONE_KINDS and self.secure_pages.get(ws) is True and (not self._is_push_ws(ws))", frames)
        self.assertIn("for k in ('session', 'left_s') if k in fields", frames)  # all of the prompt a phone hears otherwise

    def test_the_computer_attaches_its_ssh_links_and_tells_no_phone(self) -> None:
        remote_rs = (SHELL / "remote_web.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        self.assertIn("if !is_headless() {\n        return;", remote_rs.split("pub fn feed_links<", 1)[1])
        host_js = (self.remote / "host.js").read_text(encoding="utf-8")
        self.assertIn('ask("peers.attach", link)', host_js)
        for name in ("phone.js", "wire.js", "relay.mjs", "server.mjs", "phone-allow.json"):
            text = (self.remote / name).read_text(encoding="utf-8")
            for word in ("peers.attach", "peers_list", "peers_watch", "__OMHER_PEERS__"):
                self.assertNotIn(word, text, name)

    def test_remote_server_security_hardening(self) -> None:
        server_src = (self.remote / "server.mjs").read_text(encoding="utf-8")
        relay_src = (self.remote / "relay.mjs").read_text(encoding="utf-8")
        self.assertIn("'nonce-", server_src)
        self.assertIn("delete window.__OMHER_PHONE_TOKEN__", (self.remote / "phone.js").read_text(encoding="utf-8"))
        self.assertIn("cf-connecting-ip", relay_src.lower())
        self.assertIn("clientKey(req, trustCf)", server_src)
        for gone in ("listDirs", "readdirSync", "invokeAsServer(\"term_ports\"", "remote_sessions", "carryPreview"):
            self.assertNotIn(gone, server_src)
        self.assertIn('urlPath.startsWith("/api/") || urlPath.startsWith("/preview/")', server_src)
        self.assertNotIn("handleTerminalState", (self.remote / "push.mjs").read_text(encoding="utf-8"))
        for path in self.remote.rglob("*"):
            if path.is_file() and path.suffix in {".js", ".mjs", ".cjs", ".sh"} and ".test." not in path.name:
                code_only = "\n".join(
                    line for line in path.read_text(encoding="utf-8").splitlines()
                    if not line.lstrip().startswith(("//", "#"))
                )
                self.assertNotIn("node:vm", code_only, f"node:vm forbidden in {path}")

    def test_push_is_self_hosted_webpush_only(self) -> None:
        push_mjs = (self.omher / "remote/push.mjs").read_text(encoding="utf-8")
        self.assertIn('throw new Error("webhooks_not_supported")', push_mjs)
        self.assertNotIn("fanOutWebhooks", push_mjs)
        for rel in ("remote/push.mjs", "src/settings/PushSettings.tsx"):
            src = (self.omher / rel).read_text(encoding="utf-8").lower()
            for forbidden in ("slack", "discord", "telegram", "ntfy", "hooks.slack.com", "discord.com/api", "api.telegram.org"):
                self.assertNotIn(forbidden, src, f"third-party webhook term {forbidden!r} found in {rel}")
        self.assertNotIn("webhook", (self.omher / "src/settings/PushSettings.tsx").read_text(encoding="utf-8").lower())

    def test_readonly_files_pr_telemetry_and_no_excluded_features_or_deps(self) -> None:
        import json

        pkg = json.loads((self.omher / "package.json").read_text(encoding="utf-8"))
        all_deps = set(pkg.get("dependencies", {})) | set(pkg.get("devDependencies", {}))
        for forbidden_dep in ("katex", "mermaid", "pdfjs-dist"):
            self.assertNotIn(forbidden_dep, all_deps)

        self.assertEqual(ast.unparse(self.fns["is_quick_edit_enabled"]).strip().splitlines()[-1].strip(), "return False")
        self.assertIn("_files_is_secret_file", ast.unparse(self.fns["files_read_entry"]))
        self.assertNotIn("subprocess", ast.unparse(self.fns["read_system_telemetry"]))

        for forbidden_bridge in ("OMHER_USAGE_ONLINE", "_claude_live", "_agy_live", "files_write_text", '"files.write"', "run_pr_merge", '"panel.pr_merge"'):
            self.assertNotIn(forbidden_bridge, self.src, f"{forbidden_bridge} must stay absent from omher_bridge.py")

        prod_roots = (self.omher / "src", self.remote, SHELL)
        for root_dir in prod_roots:
            for path in root_dir.rglob("*"):
                if not path.is_file() or path.suffix not in {".ts", ".tsx", ".js", ".mjs", ".rs", ".css", ".html", ".json", ".sh"}:
                    continue
                if ".test." in path.name:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                for forbidden in ("user6b0ngdal", "OMHER Mobile", "omher-mobile", "OMHER_USAGE_ONLINE", '"files.write"', '"panel.pr_merge"'):
                    self.assertNotIn(forbidden, text, f"excluded/fork token {forbidden!r} in {path}")

    def test_worktrees_and_narrow_close_guards(self) -> None:
        wt_src = (SHELL / "worktrees.rs").read_text(encoding="utf-8")
        for required in ("session_end::may_start()", "GIT_ALLOW_PROTOCOL", "core.hooksPath=/dev/null", "validate_branch", "validate_folder_name", "FolderUse"):
            self.assertIn(required, wt_src)
        se_src = (SHELL / "session_end.rs").read_text(encoding="utf-8")
        self.assertIn('("worktrees.rs", "run_git", Site::Gated)', se_src)
        sessions_sec = (self.omher / "src" / "sessions" / "SessionsSection.tsx").read_text(encoding="utf-8")
        self.assertNotIn("session_close_all", sessions_sec)

    def test_rule_122_connections_only_read(self) -> None:
        """Settings › Connections: one read-only op that starts no gateway, unlocks nothing and is refused to a phone."""
        doc = (ROOT / "docs" / "OMHER-BOUNDARY.md").read_text(encoding="utf-8")
        for pin in ("122. The list of Settings › Connections shows what the bots and this computer are signed in to and changes nothing",
                    "it never calls `_conn`", "never `vault.list` or `vault.unlock`",
                    "A phone gets neither the page nor the op"):
            self.assertIn(pin, doc)
        bridge = (ROOT / "apps" / "omher" / "bridge" / "omher_bridge.py").read_text(encoding="utf-8")
        names = {"op_connections_status", "_connections_read", "_attached", *(f"_connections_{x}" for x in (
            "messengers", "apps", "models", "plugins", "managers"))}
        fns = [n for n in ast.walk(ast.parse(bridge))
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names]
        self.assertEqual({f.name for f in fns}, names)
        calls = [n for f in fns for n in ast.walk(f) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
        called = {n.func.attr for n in calls}
        self.assertFalse(called & {"_conn", "_eager_connect", "op_mcp_status", "op_models_options", "op_plugins_list", "op_apps_login"})
        asked = {n.args[1].value for n in calls if n.func.attr in ("_call", "_call_optional_rpc", "_plugins")}
        self.assertEqual(asked, {"vault.sources", "list"})
        allowed = (ROOT / "apps" / "omher" / "remote" / "phone-allow.json").read_text(encoding="utf-8")
        self.assertNotIn("connections.", allowed)
        # and the phone's page has neither the page nor a Settings page that could show it: its build fails on both
        build = (ROOT / "apps" / "omher" / "vite.phone.config.ts").read_text(encoding="utf-8")
        self.assertIn(r"/\/src\/settings\/(?:(?:agents|providers)\/|Settings\.slot\.tsx$)/i", build)
        self.assertIn(r"/\/src\/connections\/ConnectionsPage\.tsx$/i", build)

    def test_rule_124_site_logins(self) -> None:
        """Saved logins: seven ops, each with its own fixed RPCs, on a running bot, and one that reads the chat history, for a
        page on this computer."""
        doc = (ROOT / "docs" / "OMHER-BOUNDARY.md").read_text(encoding="utf-8")
        for pin in ("124. Settings › Connections › site logins adds, changes and removes the logins",
                    "none forwards a method or a parameter the page names", "none starts a bot",
                    "It is history and not proof", "never from the text of a result",
                    "never the key, a note or another field", "refuses a changed address or username without the password typed again",
                    "the person is asked each time the view is opened", "omher installs nothing",
                    "it lasts until Lock or until the bot stops",
                    "a password typed for one site never reaches a login that is for another by then"):
            self.assertIn(pin, doc)
        bridge = (ROOT / "apps" / "omher" / "bridge" / "omher_bridge.py").read_text(encoding="utf-8")
        ops = {"logins.list", "logins.add", "logins.update", "logins.remove", "managers.set", "managers.unlock", "managers.lock"}
        fns = {n.name: n for n in ast.walk(ast.parse(bridge)) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
               and (n.name in {"op_" + o.replace(".", "_") for o in ops}
                    or n.name in ("_login_conn", "_login_rpc", "_login_once", "_logins_read", "_login_known", "_login_fields", "_manager"))}
        self.assertEqual(len(fns), 14)
        calls = [n for f in fns.values() for n in ast.walk(f) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
        self.assertFalse({n.func.attr for n in calls} & {"_conn", "_eager_connect", "_call", "_broadcast", "warning", "info", "exception"})
        self.assertEqual({n.args[1].value for n in calls if n.func.attr == "_login_rpc"},
                         {"vault.list", "vault.sources", "vault.add", "vault.update", "vault.remove", "vault.source.set",
                          "vault.unlock", "vault.lock"})
        for op in ops:
            fn = fns["op_" + op.replace(".", "_")]
            secret = ast.unparse(fn).count("secret=True")
            self.assertEqual(secret, int(op in ("logins.add", "logins.update", "managers.unlock")), op)
            self.assertIn("self._login_conn(p, ws, secret=", ast.unparse(fn))
        fn = next(n for n in ast.walk(ast.parse(bridge)) if getattr(n, "name", "") == "op_logins_used")
        used = ast.unparse(fn)
        self.assertLess(used.index("_is_phone_ws"), used.index("read_login_use"))
        names = {getattr(n, "attr", getattr(n, "id", "")) for n in ast.walk(fn)}  # what it uses, not what its words say
        self.assertFalse(names & {"_conn", "_login_conn", "_login_rpc", "_call", "rpc", "log", "_attached"})
        self.assertIn("read_login_use", names)
        reader = next(ast.unparse(n) for n in ast.walk(ast.parse(bridge)) if getattr(n, "name", "") == "read_login_use")
        self.assertIn("sqlite3.connect(ro_uri(db), uri=True", reader)
        gate = ast.unparse(fns["_login_conn"])
        self.assertLess(gate.index("_is_phone_ws"), gate.index("_attached"))
        self.assertIn("self.secure_pages.get(ws) is not False", gate)
        phone = next(n for n in ast.walk(ast.parse(bridge)) if isinstance(n, ast.Assign)
                     and getattr(n.targets[0], "id", "") == "PHONE_OPS")
        self.assertFalse((ops | {"logins.used"}) & set(ast.literal_eval(phone.value.args[0])))

    def test_rule_126_model_keys(self) -> None:
        """Model keys: a read that never carries a key, and two ops with one fixed RPC each, for a page on this computer."""
        doc = DOC.read_text(encoding="utf-8")
        for pin in ("126. Settings › Connections › model keys saves, replaces and removes the key",
                    "none forwards a method or a parameter the page names, and none starts a bot",
                    "never a key, a path or a sign-in inside an address", "one such change at a time, together with rule 41's runs", "it is never sent again by itself, also not when no answer came",
                    "A saved key is never shown, not even in part", "omher tries no key with a provider, but Hermes itself asks",
                    "as a warning when it is not the provider's own or cannot be told",
                    "the bridge reads the settings again and refuses when they differ",
                    "no key is saved, and the page names the place and Hermes' own command",
                      "The page never promises a full list of where a key can go: before every save it says", "A key is said to be replaced only when no other one for the provider stays",
                    "never that nothing changed", "one with a terminal can read the key, which the page says too"):
            self.assertIn(pin, doc)
        tree = ast.parse(BRIDGE.read_text(encoding="utf-8"))
        fns = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
               and n.name in ("op_keys_models", "op_keys_model_set", "op_keys_model_remove", "_keys_read", "_key_change")}
        self.assertEqual(len(fns), 5)
        calls = [n for f in fns.values() for n in ast.walk(f) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
        self.assertFalse({n.func.attr for n in calls} & {"_conn", "_eager_connect", "_call", "_broadcast", "warning", "info", "exception"})
        self.assertEqual({n.args[2].value for n in calls if n.func.attr == "_key_change"}, {"model.save_key", "model.disconnect"})
        for op, secret in (("op_keys_model_set", 1), ("op_keys_model_remove", 0)):
            self.assertIn("self._login_conn(p, ws, secret=", ast.unparse(fns[op]))
            self.assertEqual(ast.unparse(fns[op]).count("secret=True"), secret, op)
        self.assertIn("_is_phone_ws", ast.unparse(fns["op_keys_models"]))
        change = ast.unparse(fns["_key_change"])
        self.assertLess(change.index("p.get('seen')"), change.index("_login_rpc"))
        self.assertLess(change.index("row['unclear']"), change.index("_login_rpc"))
        self.assertEqual(change.count("_login_rpc"), 1)
        self.assertEqual(change.count("self._change_once(conn, change)"), 1)
        ops = {"keys.models", "keys.model_set", "keys.model_remove"}
        sets = {getattr(n.targets[0], "id", ""): n.value for n in ast.walk(tree) if isinstance(n, ast.Assign)}
        self.assertFalse(ops & set(ast.literal_eval(sets["PHONE_OPS"].args[0])))
        self.assertIn("keys.model_set", ast.unparse(sets["PEER_REFUSED"]))
        self.assertNotIn('"keys.', (self.omher / "remote" / "phone-allow.json").read_text(encoding="utf-8"))
        # the page keeps the key in its input alone: no state, storage or draft of it
        view = (self.omher / "src" / "connections" / "keys" / "KeysView.tsx").read_text(encoding="utf-8")
        self.assertEqual(view.count("field.current?.value"), 1)
        for never in ("localStorage", "sessionStorage", "setKey(", "console."):
            self.assertNotIn(never, view)

    def test_rule_127_app_keys(self) -> None:
        """App keys: a read that never carries a key or a path, and two ops with one fixed call each."""
        doc = DOC.read_text(encoding="utf-8")
        for pin in ("127. Settings › Connections › app keys adds an app (an MCP server) to a bot's own Hermes by its address",
                    "never a key, and never the path of an address, which can hold one",
                    "never a preset, a header, a program or an environment", "never the name of a variable",
                    "An address with `$`, `{` or `}` is refused before anything is sent",
                    "Hermes' answers, which repeat the address filled in, are dropped", "never a link-local or unspecified one in any number form",
                    "A host name is looked up once, right before the change", "what it stands for can change afterwards",
                    "opens the form again with the name and address, never the key", "its old key stays in the bot's `.env`",
                    "the bridge reads the file again and refuses when it differs", "only when the bot's `.env` was written",
                    "none forwards a method or a parameter the page names, and none starts a bot. A phone gets none of them, and a bot of another computer is refused. Adding"):
            self.assertIn(pin, doc)
        tree = ast.parse(BRIDGE.read_text(encoding="utf-8"))
        names = ("op_apps_keys", "op_apps_add", "op_apps_key_set", "_apps_read", "_app_change", "_app_key")
        fns = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names}
        self.assertEqual(set(fns), set(names))
        calls = [n for f in fns.values() for n in ast.walk(f) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
        self.assertFalse({n.func.attr for n in calls} & {"_conn", "_eager_connect", "_call", "_broadcast", "warning", "info", "exception"})
        # what goes to Hermes: these fields and no other, whatever the page sent
        sent = {n.args[2].value: {k.arg for k in n.keywords} for n in calls if n.func.attr == "_app_change"}
        self.assertEqual(sent, {"mcp.servers.add": {"name", "config", None}, "mcp.servers.set_api_key": {"name", "value"}})
        add = ast.unparse(fns["op_apps_add"])
        self.assertIn("config={'url': site['url']}, **{} if key is None else {'bearer_token': key}", add)
        for op in ("op_apps_add", "op_apps_key_set"):
            self.assertIn("self._login_conn(p, ws, secret=True)", ast.unparse(fns[op]))
            self.assertNotIn("env_var", ast.unparse(fns[op]))
        self.assertIn("_is_phone_ws", ast.unparse(fns["op_apps_keys"]))
        change = ast.unparse(fns["_app_change"])
        self.assertEqual(change.count("_login_rpc"), 1)
        self.assertLess(change.index("await check()"), change.index("_login_rpc"))
        self.assertIn("return {}", change)  # never Hermes' answer
        address = next(ast.unparse(n) for n in ast.walk(tree) if getattr(n, "name", "") == "app_address")
        self.assertLess(address.index("set(text) & set('${}"), address.index("login_site(text)"))
        ops = {"apps.keys", "apps.add", "apps.key_set"}
        sets = {getattr(n.targets[0], "id", ""): n.value for n in ast.walk(tree) if isinstance(n, ast.Assign)}
        self.assertEqual(set(ast.literal_eval(sets["APP_KEY_OPS"].args[0])), ops)  # they alone of apps.* are given the page
        self.assertFalse(ops & set(ast.literal_eval(sets["PHONE_OPS"].args[0])))
        allowed = (self.omher / "remote" / "phone-allow.json").read_text(encoding="utf-8")
        for op in ops:
            self.assertNotIn(f'"{op}"', allowed)
        # the page keeps the key in its input alone: no state, storage or draft of it
        keys = self.omher / "src" / "connections" / "keys"
        view = (keys / "AppKeysView.tsx").read_text(encoding="utf-8")
        self.assertEqual(view.count("field.current?.value"), 1)
        self.assertIn('const NONE = { name: "", address: "" };', view)
        for text in (view, (keys / "useKeyList.ts").read_text(encoding="utf-8")):
            for never in ("localStorage", "sessionStorage", "setKey(", "console."):
                self.assertNotIn(never, text)

    def test_rule_120_terminal_theme_files_boundary(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for snippet in (
            "120. A terminal theme may be kept as files (Settings › Terminal): a folder `~/.omher/term-themes/<id>/` with `theme.json` and the picture it names, which a person in Settings and an agent outside omher edit alike.",
            "The settings hold only the picked id.",
            "they have no folder and are never written, a change in Settings makes the person's own copy of one, and a folder with the same id is used instead of it, also while its file is not valid.",
            "a file that is not valid keeps the last look that was, is never written over from Settings, and Settings says why.",
            "Whatever a file says, the page raises the veil over a background until body text reads at 4.5:1.",
            "is picked in the system's own file dialog, which the desktop shell opens: the page never names or hears a path.",
            "deletes it only when omher put it there and it is unchanged since; any other file in the folder stays.",
            "The six `term_theme*` commands are refused to a phone, whose page has no terminal.",
            "On the desktop that file counts and the page's record follows it, at once or at omher's next start.",
            "while it is missing or not valid nothing changes and nothing is written until a pick.",
            "An apply from outside changes the look omher is in, whatever the theme's kind: the one it said last when it is closed, and the one it says next when it never said one.",
            "Settings then says that the theme was not picked there, with Undo and Keep it, and a pick by the person ends the undo. No theme file is written by any of it.",
            "Whether an omher runs to show it is asked of the run lock of rule 36 in the same home, never of the names of processes, and nothing is held or made by asking.",
        ):
            self.assertIn(_flat(snippet), text)
        shell = (self.omher / "src-tauri" / "src" / "term_themes.rs").read_text(encoding="utf-8")
        for limit in (
            "pub const MAX_FILE: u64 = 16 * 1024;",
            "pub const MAX_PICK_BYTES: u64 = 40 * 1024 * 1024;",
            "pub const MAX_PICK_PIXELS: u64 = 80_000_000;",
            "pub const MAX_PICTURE_BYTES: u64 = 12 * 1024 * 1024;",
            "pub const MAX_PICTURE_PIXELS: u64 = 40_000_000;",
        ):
            self.assertIn(limit, shell)
        self.assertIn("layout::atomic_write_owner_only(home, &dir.join(\"theme.json\")", shell)
        self.assertIn("layout::open_regular_no_follow(path)", shell)
        choice = (self.omher / "src-tauri" / "src" / "term_choice.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        self.assertIn("layout::atomic_write_owner_only(home, &path(home), body.as_bytes())", choice)
        self.assertIn("term_themes::is_plain_dir(&layout::config_dir(home)).then(|| term_themes::read_plain(&path(home), MAX_FILE))", choice)
        self.assertNotIn("fs::", choice)
        # one change at a time in every process, and no lock taken through a link
        self.assertIn("layout::ensure_safe_target(home, &at)", choice)
        self.assertIn("let _turn = turn(home)?;\n    let was = read(home);", choice)
        build = (self.omher / "vite.phone.config.ts").read_text(encoding="utf-8")
        self.assertIn(r"/\/src\/sessions\/theme-host\.ts$/i", build)

    def test_rule_119_spaces_projects_and_thread_move_boundary(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for snippet in (
            "119. Spaces reads Hermes projects per bot profile through Hermes' read-only `projects.tree` (`projects.list` in `GUARDED_READ_OPS`)",
            "each bot lists only the projects Hermes assigns to its own profile.",
            "An `omher-thread` block accepts an optional `project` name validated strictly against the projects listed for that bot's profile",
            "Moving a thread (`thread.move`, triggered only by an explicit person action \"Move to project…\") calls Hermes' own `session.mutate` with the `workspace` operation strictly on a recorded thread of that bot",
        ):
            self.assertIn(_flat(snippet), text)
        self.assertIn("Remote-only New thread sends `thread.project` with the selected bot's project ID, never a path.", text)
        self.assertIn('"thread.project": self.op_thread_create', self.src)
        for name in ("PEER_FORWARD", "PHONE_OPS", "GUARDED_READ_OPS"):
            allowed = re.search(name + r" = frozenset\(\{(.*?)\}\)", self.src, re.S).group(1)
            self.assertNotIn('"thread.project"', allowed)
        self.assertIn('"projects.list"', self.src)
        self.assertIn('"thread.move"', self.src)
        move_body = ast.unparse(self.fns["op_thread_move"])
        self.assertIn("self._thread_known(conn", move_body)
        self.assertIn("self._mutate_session(conn, chat.runtime_id, chat, 'workspace', {'cwd': cwd})", move_body)
        self.assertNotIn('"session.workspace.move"', self.src)  # Hermes' gateway refuses it
        resolve_body = ast.unparse(self.fns["_resolve_bot_project_cwd"])
        self.assertIn("an unknown or ambiguous name leaves the default folder unchanged", text)
        self.assertIn("conn.projects", resolve_body)
        self.assertIn("len(matches) != 1", resolve_body)
        self.assertIn("os.path.isdir", resolve_body)

    def test_rule_85_discord_emoji_sync_is_explicit_only(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        self.assertIn(
            _flat(
                "(For Settings › Memory's Discord Star Codex emoji sync, on the person's press, "
                "OMH's own `update_config` writes only `plugins.entries.omh.settings.recall_glyph_discord` "
                "in that profile's `config.yaml`, rule 85.)"
            ),
            text,
        )
        self.assertIn(
            _flat(
                "For `memory.sync_discord_emoji` (run only on the person's explicit action, never automatically "
                "when a bot connects, serialized under `_memory_lock`)"
            ),
            text,
        )
        self.assertIn(_flat("preserving the file's original line endings and trailing-newline presence"), text)
        for removed in (
            "_maybe_schedule_discord_emoji_sync",
            "_auto_sync_discord_emoji",
            "auto_sync_discord_emoji_if_needed",
            "_discord_emoji_sync_attempted",
            "_discord_glyph_configured",
        ):
            self.assertNotIn(removed, self.src, f"{removed} must stay removed so bot connect never syncs emojis")
        sync_callers = sorted(
            name for name, fn in self.fns.items()
            if name != "sync_discord_emoji"
            and any(isinstance(node, ast.Name) and node.id == "sync_discord_emoji" for node in ast.walk(fn))
        )
        self.assertEqual(sync_callers, ["op_memory_sync_discord_emoji"])
        req_callers = sorted(
            name for name, fn in self.fns.items()
            if name != "discord_emoji_request"
            and any(isinstance(node, ast.Name) and node.id == "discord_emoji_request" for node in ast.walk(fn))
        )
        # `__init__` only stores the injectable `discord_emoji_request` test seam on `self`.
        self.assertEqual(req_callers, ["__init__", "op_memory_sync_discord_emoji", "sync_discord_emoji"])
        conn_src = ast.unparse(self.fns["_conn"])
        self.assertNotIn("sync_discord_emoji", conn_src)
        self.assertNotIn("discord_emoji_request", conn_src)
        listed = self.src.split("GUARDED_READ_OPS = frozenset({", 1)[1].split("})", 1)[0]
        self.assertNotIn('"memory.sync_discord_emoji"', listed)


class SavedAnswersAreRule123(unittest.TestCase):
    """Rule 123: a picked answer goes to Hermes' own `clarify.lock`, and only Submit or the end of the wait ends the ask."""

    def setUp(self) -> None:
        self.src, _tree, self.fns = _bridge_ast()

    def test_the_rule_is_written(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for words in ("123. Answers a person picks on a bot's question card are kept one by one, before Submit, through one bridge op (`clarify.save`)",
                      "It never submits the ask", "no pick leaves the bridge before Submit", "Picks are not written to disk or to a log",
                      "answers go only as an ordinary message of that chat (`answerLate`), on the person's press",
                      "the bridge refuses to keep it (`asks_secret`, the page's own word list)",
                      "Picks leave the bridge's memory with their ask",
                      "an older one is refused and answered with the newer pick", "a page sends only what the person changes there",
                      "Text counts once the person has left its field; a field that is only drawn again", "of at most 16,000 characters (`PHONE_PICK_MAX`)",
                      "changes it only when the person presses one of four choices, 90 seconds, 5 minutes, 15 minutes or no limit",
                      "The page sends only the bot and one of those four numbers", "omher never writes or removes that entry"):
            self.assertIn(words, text)

    def test_only_the_lock_helper_sends_a_pick_and_nothing_stores_one(self) -> None:
        self.assertEqual([n for n, f in self.fns.items() if '"clarify.lock"' in (ast.get_source_segment(self.src, f) or "")], ["_lock_answer"])
        save, lock, last = (ast.get_source_segment(self.src, self.fns[n]) or "" for n in ("op_clarify_save", "_lock_answer", "_interview_last"))
        self.assertLess(save.index("iv.held[qid] = answer"), save.index("self._lock_answer("))
        self.assertLess(save.index("if qid in iv.secret:"), save.index("iv.held[qid] = answer"))
        self.assertLess(save.index("if rev != now:"), save.index("iv.held[qid] = answer"))
        self.assertEqual(sorted(n for n, f in self.fns.items() if ".batches.clear()" in (ast.get_source_segment(self.src, f) or "")), ["_clear_batches"])
        for body in (save, lock):
            for word in ("log.", "write", "open(", "print("):
                self.assertNotIn(word, body)
        self.assertIn('log.info("last picks not handed over: %s", type(e).__name__)', last)
        for name in ("clarify_limit", "clarify_limit_read"):
            self.assertNotIn("write", ast.get_source_segment(self.src, self.fns[name]) or "")

    def test_the_waiting_time_is_one_fixed_command_on_a_press(self) -> None:
        def callers(name: str) -> list[str]:
            return sorted(n for n, f in self.fns.items() if n != name
                          and any(isinstance(c, ast.Name) and c.id == name for c in ast.walk(f)))

        argv, op, write = (ast.get_source_segment(self.src, self.fns[n]) or ""
                           for n in ("clarify_limit_argv", "op_clarify_limit_set", "_clarify_limit_write"))
        self.assertIn('return [hermes, "-p", bot, "config", "set", CLARIFY_LIMIT_KEY, str(seconds)]', argv)
        self.assertIn('CLARIFY_LIMIT_KEY = "agent.clarify_timeout"\n', self.src)
        self.assertIn("CLARIFY_LIMITS = (90, 300, 900, 0)", self.src)
        self.assertEqual(callers("clarify_limit_argv"), ["run_hermes_clarify_limit"])
        self.assertEqual(callers("run_hermes_clarify_limit"), ["_clarify_limit_write"])
        self.assertEqual(sorted(n for n, f in self.fns.items() if "self._clarify_limit_write(" in (ast.get_source_segment(self.src, f) or "")),
                         ["op_clarify_limit_set"])
        self.assertLess(op.index("seconds not in CLARIFY_LIMITS"), op.index("self._limit_busy[name] = "))
        self.assertLess(write.index('["old"]'), write.index("run_hermes_clarify_limit"))
        self.assertEqual(set(re.findall(r'p\.get\("(\w+)"\)', op)), {"seconds"})
        ops = (UI_SRC / "lib" / "remoteOps.ts").read_text(encoding="utf-8")
        page = (UI_SRC / "settings" / "WaitTime.tsx").read_text(encoding="utf-8")
        allow = (UI_SRC.parent / "remote" / "phone-allow.json").read_text(encoding="utf-8")
        for name in ("clarify.limit", "clarify.limit_set"):
            self.assertIn(f'"{name}": {{ send: "never", key: WAIT,', ops)
            self.assertNotIn(f'"{name}"', allow)
        self.assertEqual(page.count("s.clarifyLimitSet("), 1)
        self.assertIn("onChange={(v) => void save(", page)


class SecurePromptsAreRule121(unittest.TestCase):
    """Rule 121: a login, code, key or password goes from its card into Hermes' response frame and nowhere else."""

    KINDS = {"vault.save_login": 180.0, "vault.code": 180.0, "vault.unlock_prompt": 120.0, "secret": 120.0, "sudo": 120.0}

    def setUp(self) -> None:
        self.src, self.tree, self.fns = _bridge_ast()

    def _const(self, name: str) -> ast.expr:
        return next(n.value for n in self.tree.body if isinstance(n, ast.Assign)
                    and any(getattr(t, "id", "") == name for t in n.targets))

    def test_the_rule_is_written(self) -> None:
        text = _flat(DOC.read_text(encoding="utf-8"))
        for snippet in (
            "121. A bot that needs a login, a one-time code, a password manager's master password, a skill's key or the sudo password",
            "through one bridge op, `secure.respond`, into the JSON-RPC response of that request and nowhere else",
            "Nothing sends a value again",
            "otherwise it declines at once with `-32601`",
            "A phone (rule 113) may answer only `vault.save_login` and `vault.code`",
            "With only a phone connected those three are declined at once",
            "only a phone page that said `secure.ready` gets their cards",
            "waits for a phone only when a push service took the notice of it",
            "The bridge takes `secure.hold` from a connection with the watcher's own mark only",
            "refuses `secure.ready` and `secure.respond` on any way that is not in `SECURE_WAYS`",
            "Today that is only `local`, a browser on this computer, so no phone can type a login or a code yet",
            "Closing the sheet answers nothing",
            "a notice says only that the bot waits for one",
            "A bot of another computer (rule 13) gets no card here",
            "never words a model wrote",
            "A chat has at most 8 prompts open at once (`SECURE_MAX`), and a bot at most 32 over its chats other than the main one (`SECURE_BOT_MAX`)",
            "omher cannot tell whose answer was used; the card therefore says only that the prompt was answered",
        ):
            self.assertIn(snippet, text)

    def test_the_kinds_their_time_and_what_a_phone_may_answer(self) -> None:
        self.assertEqual(ast.literal_eval(self._const("SECURE_TIMEOUTS")), self.KINDS)
        self.assertEqual(ast.unparse(self._const("SECURE_PHONE_KINDS")),
                         "frozenset({'vault.save_login', 'vault.code'})")
        self.assertEqual(ast.unparse(self._const("SECURE_WAYS")), "frozenset({'local'})")
        # the web server only says which way it is; no second list there
        for name in ("server.mjs", "push.mjs"):
            self.assertNotIn("takesLogins", (UI_SRC.parent / "remote" / name).read_text(encoding="utf-8"))
        self.assertIn("self._phone_way(ws) in SECURE_WAYS", ast.unparse(self.fns["_secure_push"]))
        self.assertIn("self._is_push_ws(ws) and self._phone_way(ws) not in SECURE_WAYS", ast.unparse(self.fns["_secure_frames"]))
        self.assertEqual(ast.literal_eval(self._const("SECURE_MAX")), 8)
        self.assertEqual(ast.literal_eval(self._const("SECURE_BOT_MAX")), 32)
        self.assertLessEqual({"secure.respond", "secure.hold"}, set(ast.literal_eval(self._const("PEER_REFUSED"))))
        self.assertNotIn("secure.", ast.unparse(self._const("PEER_FORWARD")))

    def test_one_function_holds_the_value_and_only_writes_it_into_the_response(self) -> None:
        users = {name for name, fn in self.fns.items()
                 if any(isinstance(n, ast.Call) and getattr(n.func, "id", "") == "secure_value" for n in ast.walk(fn))}
        self.assertEqual(users, {"op_secure_respond"})
        for name in ("op_secure_respond", "secure_value"):
            calls = {ast.unparse(n.func) for n in ast.walk(self.fns[name]) if isinstance(n, ast.Call)}
            for banned in ("log.", "print", "self.emit", "self._chat_emit", "open", "self._call", "self._spawn"):
                self.assertFalse([c for c in calls if c == banned or (banned.endswith(".") and c.startswith(banned))],
                                 (name, banned))
        respond = self.fns["op_secure_respond"]
        reads = [n for n in ast.walk(respond) if isinstance(n, ast.Name) and n.id == "value" and isinstance(n.ctx, ast.Load)]
        self.assertEqual(len(reads), 3)  # is it usable, is it a decline, and the response frame
        body = ast.unparse(respond)
        self.assertEqual(body.count("self._send_gateway_response("), 1)
        self.assertIn("'result': {'value': value}", body)
        self.assertIn("from None", body)
