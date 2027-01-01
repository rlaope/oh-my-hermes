# OMH TUI Boundary

What the OMH TUI (the frontend bare `omh` opens) and its gateway child send,
answer, write, and may import. `AGENTS.md` (Implementation Boundaries) states
the boundary in brief and points here; this page is its full statement.
Tests under `tests/test_tui_*.py` pin these sentences against the code, so a
behaviour change moves the code, this page and its test together. Glossary
terms (OMH TUI, Hermes gateway protocol, Modern TUI) are in `CONTEXT.md`;
what a user sees is in [Installation](INSTALLATION.md).

## Antigravity agent mode

`omh --antigravity`, or `/antigravity` in the OMH TUI, is a separate
foreground client for Google's unmodified agent, not the Hermes launch
described below. It requires an interactive terminal and a trusted `agy` on
PATH. It does not change providers, read login files, rotate accounts, or
claim a dropped Hermes session. It accepts `--resume`, `-p` and the optional
`--agy-account` selection below.

Before any child starts, the terminal shows the working directory, executable
and data homes and asks whether to offer OMH tools. Esc cancels. On Y, N or confirmed S or H,
`src/tui/antigravity.py` runs `agy acp --process-per-session` directly, with
an allowlist of OS, path, locale, desktop, proxy, certificate and SSH agent
variables (`PASSED_ENV`), not the parent's provider keys or Hermes'
environment. Only H adds the two home paths and a scoped hook grant under
the [hook rules](AGENT-SYNC.md#optional-lifecycle-hooks). The installed agent owns authentication, network access,
model calls, tools, permission policy, its own configuration and history.
OMH does not sandbox it. The terminal speaks Agent Client Protocol (ACP)
over stdio; no listener, prompt file, automatic retry or fallback. Leaving
requests `session/close` if advertised, closes the pipes and waits for the
child, terminating it if needed. Sending close is not a receipt.

`antigravity_session.py` initializes ACP v1 with no client file or terminal
capabilities. The view advertises form elicitation. It accepts only supported
forms for the active turn; a question cannot answer a permission request.
`session/new` opens a chat; only the selected, supplied or linked ID can
request `session/load` or fast `session/resume`. `session/fork` requires the
current chat and optional agent-supplied message ID. Requests with extra
directories require agent support and a fresh disclosure. History is for display, never
resubmitted. A Hermes ID never reaches agy. Y supplies this installation's `omh mcp serve` for that request
only, scoped to the homes shown. It offers status, recommendations, probes,
planning, worktree and evidence queries, and governed memory lookup and
capture. Offering a server doesn't prove the agent connected. N supplies an
empty list, not a request to disable the agent's existing customizations.
S adds [two-way sync](AGENT-SYNC.md) after a second confirmation. No choice
writes a global MCP entry, changes permission rules or installs skills.

The terminal renders streamed text, tool activity and reported context use.
The person's submitted text goes to `session/prompt`; stop sends
`session/cancel`. Ordinary drafts never auto-submit. Only explicit `/queue`
text advances after successful completion. Google agy 1.5+ supports a concurrent
`session/prompt` to steer. OMH correlates the original result and steering
acknowledgements before releasing the queue. A steered request cannot
acknowledge a checkpoint. Other peers retain cancel then a new turn. Neither
failed steering nor disconnect triggers a replay. Tab searches local
and advertised commands and inserts a choice without running it. Ctrl+G
(model) and Ctrl+T (thinking level) preserve the draft. They filter labels
and IDs locally and use `session/set_config_option` with the original agent
value, never alter approval mode, and show the confirmed settings. `/omh <task>`
stages a workflow suggestion in the editor. `/dag <goal>` is a local preview,
not Hermes DAG execution. `/dag run GOAL`, `/agents TASK`, `/kanban hermes` and
`/persistent status` can transfer a visible command into an idle Hermes
editor after selection. The transfer is not submission. `/hooks` inspects
optional integrations and controls the visit-local bell; it cannot install them.
On an inline switch, the effective
Hermes effort is matched once to the nearest advertised `thought_level`
after new/load. The lower level wins a tie. A timeout or refusal never
submits a draft or changes Hermes. Only agent-reported values are shown.

`/sessions` uses `session/list` only with list and load support, filters by
working directory, and closes the old connection before a fresh offer. A
different chat selected during an inline visit does not inherit the link,
sync or manual context. `/history` and `/rewind` read visible message text;
rewind stages an edit, not a rollback. `/copy` uses the terminal clipboard
route. `/diff` uses the local Git pager. Attachments are held locally until
submission. ACP image, audio and embedded resource blocks each require
their own capability. Text and binary resources carry the selected file URI.
The grant for additional folders does not mean tools are sandboxed there.

`/usage local` counts prompts from this visit separately from context use.
It lists the last 16 finished turns and any running turn. A reported zero
is distinct from a missing counter. Steering does not start another turn.
`/usage` also requests the advertised native command on Google agy 1.5.31+
on the same connection. Its output is not an assistant turn or a synced
message. Missing counters are not estimated. Only explicit `/usage quota`
can start a separate bounded `agy usage --json` query, using the visit's
executable and the default account. No separate named-account CLI query or fallback.

`agent_runtime.py` provides local command, preference and workspace controls
to both editors. Gateway submission and ACP submission stay separate. The
private defaults store is keyed by both homes and runtime/account, outside
the project. Only a fresh argument-free interactive `omh` can honor the
opt-in agent choice, never ahead of an interrupted Hermes session. Alt+G
keeps the editors in memory by workspace, account and pair; neither these
drafts nor the queue become a saved handoff. Live readers recheck the visit
and cannot issue worker actions, write the native board or start a workflow.

`terminal_shell.py` renders the live transcript and queued messages for both
editors. The agent that owns a turn still owns its transport, cancellation
and permissions. The Antigravity editor can report pending Hermes events
without consuming them. ACP command hints and reported activity are display
data, not local commands, evidence of a Hermes worker or permission to act.
An advertised tier, auto-review or system prompt extension does not grant a
setter. Reconnecting rechecks capabilities; a timeout or disconnect never
replays a prompt. Only inline image and audio data increase the outbound
prompt allowance. The ordinary message and inbound frame limits still apply.

Only a `session/request_permission` for the active turn can open an approval.
Removing a call from the activity list does not give late events a new owner.
After 4,096 distinct evictions, unbound events require a fresh `tool_call`.
Reported auto-review labels stay visible during review, even when the
permission request arrived without an activity row. They never grant access.
`antigravity_view.py` shows the escaped tool call, defaults to denial and
requires a visible, explicit **Allow once** selection after scrolling to the
end. Command and edit excerpts supplement, never replace, the full input.
No reply selects a persistent grant. Separately, when idle, `/permissions`
can request a known `mode` advertised by agy after a second review and a
visible Apply choice. Native modes can change which future calls ask for
approval. OMH writes no permission rules. A request that can't be presented safely,
including one larger than the escaped review limit (1 MiB for structured
calls, 64 KiB for opaque string input), is cancelled. The client never
executes an agent tool call itself. For the user's controls see
[Installation](INSTALLATION.md#chat-with-antigravity-in-the-omh-terminal).

### Named Antigravity accounts

`/antigravity work` and `--antigravity --agy-account work` select one local
folder for this visit, not a provider, quota pool or verified Google identity.
`/antigravity accounts` lists names without starting a process or checking any
login. Omitting the name always selects `main`, the normal unmanaged CLI login.
There is no automatic switch on resume, sign-in failure or quota exhaustion.

On Linux, `antigravity_accounts.py` requires owner-only directories (0700)
under `~/.omh-antigravity/<name>` and holds a lock for one visit at a time.
Only a confirmed sign-in creates a folder. `agy` gets `--gemini-dir` pointing
to its `.gemini` there and `AGY_CLI_FORCE_FILE_TOKEN_STORAGE=true`: the
directory alone does not separate desktop keyring lookups. This is file
storage, not keyring protection or an OS sandbox. A chat retains the normal
HOME and workspace for tools. OMH checks the login file's presence, type,
owner, mode (0600) and link count, never its contents. The account directory
is outside the OMH installation and survives removal of OMH.

The storage switch is undocumented. After the person's choice, before each
named action, OMH starts a disposable `agy` with an empty home and working
directory, no desktop bus and no MCP servers. It requires `agy` 1.6.5,
1.6.6 or 1.6.7, an authentication refusal from `session/new` and a positive file-storage
diagnostic in that temporary worker's log. Only the check requests diagnostic
logging. The real connection must report the same agent and version before
any session or account request. A missing signal stops the visit; this is a
compatibility check, not a way to trust an unknown executable.

**L** (sign in) and **O** (sign out) require a separate Enter on the review
screen. Each uses its own connection, `authenticate` with `oauth-personal` or
`logout`, without a chat or tools. A success reply must agree with the change
in file presence. Signing out does not erase history or links. Keep a name
for the same Google account; a new identity needs a new name. Stopping the
wait does not undo an action already sent to Google.

### Switching between Hermes and Antigravity

`agent_switch.py` persists only a pair of IDs, not permissions, histories
or settings. The link is stored in
`<omh_home>/tui/agent-links-<scope>.json`, written 0600, at most 512 per file,
the oldest dropped first. The scope is a hash of the OMH home, Hermes home,
workspace and, for named logins only, the account folder. A Hermes chat
continued under a new ID by a compression keeps its link
(`live_session.conversation_segments`). A pair is replaced only when the person
picks a new chat (F), or its Hermes chat no longer opens. A link that cannot be
saved never holds a message back: the chat goes on, and the notice, `/session`
and the exit line name its own ID.

`--resume <hermes-id>` reads that exact chat from its `state.db`, read-only,
in the home Hermes' own launcher would open or the TUI's own. It refuses a
hidden, archived or worker chat, matches no title or prefix, and never picks
between two matches. It takes the chat's folder and its last visible messages.

`/antigravity` in the OMH TUI is refused, never queued, unless Hermes is idle at the
main prompt with nothing queued, drafted or attached, and when the session's
folder is not on this machine (a sandbox or remote backend). The TUI then lends
agy its terminal. The gateway child keeps running, and what it says is shown on
return. From the shell, `/hermes` ends agy first and opens the TUI on the
linked chat's own home, or on a new chat. If that home or the OMH TUI
cannot open, it says so and exits 1: no other home, no plain Hermes terminal.

Without explicit sync, neither agent sees the other's messages unless the person sends them.
`/hermes context`, or `/antigravity context` in Hermes, fills the composer
with a quoted draft of visible dialogue, at most 8,000 characters: no tool output, hidden or model-only message, and no
earlier handoff inside it. The input behind the command is dropped, so a
buffered Enter cannot send it. Between two processes the draft crosses in a
0600 `agent-handoff` file inside the launch's private directory, read once and
removed, and taken only by the chat, folder and homes it was staged for. It is
never an argument, an environment variable or a saved transcript.

## Launch and the gateway child

The OMH TUI is the frontend bare `omh` opens. `omh` runs the user's own `hermes
--tui` with `HERMES_TUI_DIR` pointing at OMH's packaged frontend, so Hermes'
launcher still resolves the profile, resume target, working directory,
worktree (`-w` / `--worktree`), and session ownership, then starts OMH's
frontend in place of its own. A session the person closes there exits with
OMH's own code (`CLOSED_EXIT`) instead of 0, which Hermes' launcher prints no
exit summary for (it prints one, naming `hermes --tui --resume`, only for 0 and
130); `omh` then prints its exit card, with only the `omh` way back, and
returns 0. When launched with `-w` / `--worktree`, `omh` forwards `--worktree` to
`hermes --tui` (rejecting `--resume` and `--continue`, skipping dropped-session
auto-resume and claiming, and omitting `--worktree` on update relaunch) and
sets `OMH_TUI_WORKTREE_LAUNCH=1` (`WORKTREE_LAUNCH_ENV`). Normal close then
exits `0` instead of `CLOSED_EXIT`, so Hermes' launcher runs
`session_worktree.finish(..., ask=True)` for clean-worktree removal or its
`keep / archive / discard` prompt before `omh` prints its exit card. That
frontend spawns one child at a time, with the interpreter, import path and
environment the launcher handed it, and speaks the stdio JSON-RPC of Hermes'
`tui_gateway` to it. The child is `src/tui/attach/gateway_attach.py`, run by
path on Hermes' interpreter and imported by nothing in OMH. On a Hermes that
has the shared-gateway attach API (Hermes 9595c3f345 and later refuse the stdio
entry beside a running gateway) it reaches the profile's gateway as Hermes' own
Ink TUI does, whether or not one was running: Hermes' `ensure_gateway_runtime`
finds it or starts it (an unmanaged gateway daemon with idle exit, or the
gateway service the person installed, which Hermes starts through launchctl or
systemd), a session ticket comes from the home's private control socket (on
Windows, where that endpoint is a named pipe, Hermes' own `attach_gateway`
ensures the gateway and mints the ticket, as Ink's bootstrap does), and
`websockets.asyncio.client.connect` dials the loopback socket Hermes names. It
translates between the stdio wire and the gateway's canonical one only where
they differ (the launch policy riding `session.create`, a detach for a close, a
rewind as Hermes' revision-fenced `session.mutate`, a steer or a stop carrying
the execution generation of the turn it acts on, images staged through
Hermes' `image.attach_bytes`, approvals and clarify questions the gateway asks
as events, and a command the person typed that the gateway's `slash.exec`
refuses but runs through a call of its own, `/compress` and `/undo` among
them, sent as that call, as Ink sends it), and passes everything else as it
is. On any other Hermes it runs
Hermes' stdio entry in its own process, as before. Which one is decided by what
imports in that Hermes, never by an error's wording. When that child exits on
its own with a failure (never after a normal exit, after the person quits, or
for a gateway another runtime owns), it spawns it again the same way and
resumes the session that was open (`session.resume`), at most 3 times in 60 s,
as Hermes' own TUI does: the open question and those waiting behind it close
unanswered, a turn that was running is reported lost and never sent again, and
past that limit it exits as it would without recovery, naming `omh --resume
<id>` (with `-p` for a named profile) when `omh` launched it, and `hermes --tui`
otherwise. A reply that shows the gateway no longer speaks the declared
contract ends the session the same way. The attach refusal still names Hermes'
own terminal: the OMH TUI cannot open a session another runtime's gateway owns.

### Launch skills

The launch card reads the skill groups from session creation and
`session.info`. A lazy placeholder is pending. A completed empty report
replaces older groups, even though it cannot distinguish an empty profile
from a failed scan. Missing or malformed data never becomes an installed
count. Without a matching snapshot, the loading label has a five-second
limit. A skill command count from `commands.catalog` describes commands
only. Late session data can still replace a temporary status on the live
card. Once the card enters scrollback, a redraw keeps the skill information
shown at that point. Later reports still update the preview and snapshot.

The optional `tui/launch-skills.json` snapshot is scoped to the Hermes
home and profile. The first frame reads at most 1 MiB of snapshot data from
a regular file. It skips links, pipes, oversized files and invalid records.
Only session reports can populate the snapshot.

### Proofreading

Proofreading is opt-in. In Antigravity's main composer, Alt+P asks the TUI
to check the current draft once. It never saves a preference, runs on a timer
or changes the local dictionary. A result for a different draft is discarded.

In Hermes, the first successful Alt+P check on an eligible draft
creates `<omh_home>/proofread/config.json` with `{"enabled": true}` if absent.
The TUI shows a one-time notice after saving. A background task reads the
preference on the first eligible draft and saves it after explicit
success. Automatic checks wait for the preference to settle. Manual checks
and typing remain available. When enabled, the main or clarify free-text
composer checks after 600 ms quiet. A valid saved `true` or `false` wins over
`OMH_PROOFREAD=1`. The environment variable remains the fallback. Saved
`false` disables automatic checks but not Alt+P. Missing OMH homes preserve the
non-persistent behavior. Passive startup and idle never create the file, and a
malformed, oversized, unreadable or non-regular existing file is left unchanged. Only
unprotected draft text is sent to a local LanguageTool server for inline
underlines (portable SGR 4, including NO_COLOR). Cursor motion alone never starts a check.
If Alt+P is refused locally or LanguageTool is unavailable or returns an error,
the config is not written and automatic checking is not enabled yet.
Only plain HTTP to a loopback IP literal is accepted; `localhost` is pinned to
127.0.0.1. Proxy variables are bypassed and redirects refused. A daemon worker
allows one pending request with a five-second elapsed deadline, a 512 KiB reply
limit and a 20,000-character client draft limit. Composer remains I/O-free.
Masked fields send nothing. Command lines, fenced, indented, inline, multiline
and unclosed backtick code, image tokens and paste chips are blanked before HTTP
with UTF-16 widths preserved. Paste contents are never expanded.

Main drafts and clarify free-text fields share diagnostics. Approval and choice
menus keep their keys, as does pending Vim grammar. Results bind composer object,
edit/metadata generation, session and question identity. Changed ownership or
draft discards results immediately, including an ownership change away and back.
Automatic results never open review or take keys. Alt+P opens only the issue
containing the cursor, or the immediately preceding issue at its exact end when
none contains it. Without fresh results it remembers this explicit intent for
the exact snapshot; editing or changing owner cancels it. Without an issue at
the cursor it shows a local hint. Enter explicitly accepts the selected replacement
after the 300 ms arming guard; Cancel and Esc leave text unchanged. A spelling
issue on one word of letters (accented forms included; a word with an
apostrophe or hyphen such as `don't` or `e-mail` gets no dictionary action) can
be added to the private `proofread/dictionary.txt` under the OMH home; without
an OMH home there is no dictionary. Saved words hide spelling marks, not
grammar marks, and a correction overlapping a spelling keeps its own mark and
replacements. Alt+P on the saved spelling offers removal without changing the
draft. The dictionary is read and saved on a short-lived background thread,
never on the key or paint path: the first check reads it, later results reread
it only when the file changed (another window's save included), a save rereads
under its lock before an atomic replacement, and a file or lock that is not a
regular file is refused without waiting. A failed save says so on the info line
and leaves the file and ordinary corrections as they were. Each action closes
review without advancing elsewhere. Each accepted edit uses Composer.replace
and its existing undo. No action submits a prompt.
Unavailable servers leave the draft untouched and produce a quiet inline status,
with retries backing off from 5 to at most 30 seconds; Alt+P retries immediately.
One in-flight request finishes before the latest eligible generation is checked.
No per-keystroke or stale-result transcript notices are added. No server
installation or startup happens automatically. Only tui/app.py imports the client.

### Next-prompt suggestion

The next-prompt suggestion is opt-in and off by default: `OMH_SUGGEST=1`
(`hermes`), `OMH_SUGGEST=state`, or `omh theme suggest on|hermes|state`, with
`OMH_SUGGEST=0` holding it off in one terminal. `OMH_SUGGEST` is read by the
TUI in that terminal only: the OMH plugin inside Hermes asks for a block only
when the saved choice is `hermes`, whatever a terminal says, so `OMH_SUGGEST=1`
over a saved `off` shows state suggestions only, and `OMH_SUGGEST=0` over a
saved `hermes` hides them while Hermes is still asked. The plugin tells
platforms apart by Hermes' `platform` value alone, and Hermes' own `hermes
--tui` reports `tui` as the OMH TUI does: with the saved choice `hermes`, its
turns get the instruction too, and only its final text, not its stream, loses
the block. So do omher's chats: its bridge opens sessions with no source, which
Hermes resolves to `tui`, and it reads this same contract, so omher hides the
block while it streams and offers the suggestion in its own composer, which it
only fills ([omher Boundary](OMHER-BOUNDARY.md), rule 96). After a turn ends complete, the
TUI shows one suggested next prompt as ghost text in the empty main composer,
in the placeholder's place. In `hermes` mode it is the reply's own fenced
`omh-next` block, which the OMH plugin asked for in the same turn and which the
TUI hides while it streams and does not draw once it ends the reply
(`plugin_bundle/omh/next_prompt.py`); without a
block, and always in `state` mode, it is built from OMH's state (the session's
DAG run, then its plan's next item) with no model call. The TUI makes no call
for it either way.

Tab on the empty composer fills the composer with it, and so does Right; an
open `/` or `@` menu keeps Tab, as do Vim's leader and the `:` line. Esc
dismisses it, and any other key drops it. It applies only to the turn it came
from: a turn that starts or another session drops it, and it does not show
while a draft, a queued line or an open question is pending, while a turn runs,
or in a subagent's view. An IME's committed syllable reaches the composer
before the key that committed it, so that Tab finds the composer no longer empty
and does not fill the suggestion. Filling is one `Composer.replace` with its
undo. Nothing sends the suggestion: Enter stays the person's.

## What it sends and answers

It relays what the person types. On its own it reads Hermes' settings and
command catalog as a session opens and, at a fresh start, `session.list` to
name the last session under the banner, reads the config file's mtime
(`config.get mtime`) and Hermes' configured default model (`model.options`
naming no session) at the launch, the mtime again at each turn's end and
before each prompt that starts a turn, and the default again when the mtime
moved, and, beyond opening and closing
sessions (`client.capabilities`, `session.create`, `session.resume`,
`session.close`), sends only what this bullet names below, plus
`session.history` again when Hermes refuses a rewind; in the `/sessions`
picker, only on the person's keys, `session.list` (Ctrl+G loads older authorized
conversations through the shared-gateway child when a continuation is offered),
`session.active_list` (a read-only snapshot on `/sessions` open, including up to
16 other profiles with rows on shared gateways with a profile-scoped listing;
only confirmed `waiting` rows get `needs you` and move first),
`session.title` (the highlighted session's new title, after Ctrl+R and Enter),
`session.delete` (after a second Ctrl+D, and again on a third press if the row
asks to discard a lost turn and any counted queued inputs; never the current session) and
`session.transcript` (after Enter on a row Hermes lists as not resumable, a read
that writes nothing) and `session.project` (Ctrl+E, then Enter on a project; shared
gateway only). `session.project` is the gateway child's own call, never
Hermes': the child sends `session.mutate sidebar` with the project membership,
then requests `session.mutate workspace` only for a folder move (Tab or a
missing folder announced by the chooser). The owner may already have repaired
a missing folder on assignment. Before moving, the child checks the same
resolved session is idle and still at the assignment's revision and generation.
A refused move does not roll back the membership change. Local history and
read-only rows cannot be edited. The
Project column itself is read from the profile's `state.db` and the host's
`projects.db`, read-only, with Hermes' own rule: an explicit project first,
an empty one is none, otherwise the deepest folder match, among the projects
the session's profile is on. Where a row's label and the first
Ctrl+D's confirmation do not both fit, the confirmation takes the row. The gateway child sends `session.title` and `session.delete`
to a shared gateway as the owner's revision-fenced `session.mutate rename` and
`delete`, reading the revision first with `session.resume`. On a shared gateway,
`/queue` also shows the queued and lost inputs from the owner's `pending` array
in a resume or `session.info`, separately from the terminal's local queue.
`/queue cancel N` sends Hermes' `prompt.cancel` for the numbered admission the
person saw; `/queue discard N` sends `prompt.resolve_unknown` for a lost turn,
including that admission's execution generation. No call is sent for a stale
selection, across a replay gap before a fresh list, or to the legacy stdio
gateway. The owner retires the admission and publishes the updated list; a
completion for a cancelled queue row does not end the running turn. A cancel
that reaches Hermes just after it started that input interrupts that same
input, and the TUI then says the change was not confirmed. Discarding
a lost turn never replays it, but Hermes may run another input already queued
behind it. OMH keeps new prompts in the composer while a lost turn holds the
queue and does not auto-continue a session with recoverable pending inputs. The
session picker can offer a third Ctrl+D when Hermes refuses to delete an idle
session with one identifiable lost turn at the head of its queue. If visible
inputs are queued behind it, the warning includes their count. The confirmation
binds the lost admission and generation and the exact queued admission IDs.
Another picker key cancels it. The shared-gateway child rereads the session
without switching to it. If the snapshot matches, it cancels the confirmed
queued inputs from the tail with `prompt.cancel`, requiring a cancellation
receipt and rechecking the remaining queue each time. Only then does it send
`prompt.resolve_unknown` for the lost head, reread, and request the fenced
delete if that session and generation are still idle with no pending inputs.
These are separate owner operations: the row is kept if a check or write fails,
and any cancellations that already committed are not rolled back. The shortcut
does not submit or replay a prompt. Concurrent ingress can still add work after
the last check before resolution; Hermes can start that work, and the follow-up
delete refuses a changed generation or pending work. If Hermes cannot identify
a supported paused queue, the row points to `/queue` instead. A blocked model
switch still points to `/queue` and is not retried automatically. The local queue and Hermes' list are
numbered separately, each from 1; a number in `/queue cancel N` or
`/queue discard N` is always Hermes' list. When no turn runs,
it sends a steer Hermes refused as an ordinary prompt. It also immediately sends
the decline frame for a request it cannot show (a vault unlock or save-login prompt, a terminal,
preview or window read, a preview action, a tour, a display sudo install, a
clarify with no question in it, or a method it does not know). It never answers
an approval, clarify, sudo, or secret request on its own, apart from declining
at once a request it cannot show (listed above): Esc or Ctrl+C declines, an
approval decline is an explicit deny and then interrupts the running turn
(`session.interrupt`, only while a turn runs; every deny the person gives an
approval does, `d`, `n` and Enter on deny too, except the tell row's below),
an approval opens with allow once highlighted (the owner's choice of
2026-11-15), so an allow is still a key the person pressed (Enter on that row)
and never a key typed for the composer as the slot opened, which the app
ignores for a moment after any slot opens; a request the gateway
withdraws (its own timeout, an interrupt) closes without an answer. Hermes'
`always` choice is offered only when the request lists it and is sent, like any
allow, only on the person's arrows and then Enter; saving it as a permanent
allow (`command_allowlist`) is Hermes' doing, and like allow this session for
one session it stops Hermes asking about commands that match. An approval's
last row, "no, and tell Hermes what to do instead", sends the explicit deny at
once, interrupts nothing, and then opens the composer for what the person tells
Hermes instead; Esc there sends nothing more.

A grant requires a readable command preview (or the supplied description for
a non-command request) and the current approval scope on screen. Empty or
invisible targets can be denied but cannot be granted. A tab in the command is
drawn as spaces, so the words it separates never read as one.
The quiet interval for granting starts with the first readable frame
after opening or resizing. An earlier Enter cannot carry over into that frame.
The denial keys retain their original timing.

On a turn this terminal submitted, Hermes may finish after a DAG settlement
without a file edit and therefore without calling `pre_verify`. The foreground
TUI can ask the parent to take the next authorized step when the last tool
result is a successful `omh_dag` settlement, optionally followed by status
for the same run. A landed or unresolved `patch` or `write_file` leaves the
entire turn to Hermes' own verification gate, even if it preceded the
settlement. A matching failed edit with no sign of a write no longer hides
a later settlement. An incomplete call or an ambiguous result still holds
the turn, as does a successful write followed by another edit that fails.
The TUI reads the named run in this conversation and shows a
three-second countdown that Esc cancels. After the default-model check it
rechecks the same run, progress token and action. A changed or repeated step
sends nothing. This uses the same limit of two automatic follow-ups between
user prompts as recovery from a Hermes interruption.

The follow-up carries only the bounded action and validated identifiers.
It neither answers requests nor dispatches work. A standing Hermes goal,
a user stop or decision, a draft, a queue, a live child, a pause or an
exhausted spend limit holds it. Another client's turn, a status-only read,
a refused next wave and a missing structured tool result cannot start one.
This applies only while this terminal is open.

### Persistent mode

In the main composer, type `/persistent start Fix the failing tests`. To
supply the objective in the next message, enter `/persistent start` alone.

A message that opens with `/dag <task>` or `/persistent start <goal>` and also
holds the other one opens a question that shows both parts. **Start both**
requests a separate Hermes Kanban task for the goal, as `/persistent background`
does, and starts the DAG in this session once Hermes confirms that task. The
background task works in its own temporary folder, so its goal needs full paths.
**Send as one message** keeps the second command as words of the first one's
task. Esc returns the message to the input. Without a confirmed task the DAG
does not start and the message returns as well. If the session is in use or
has changed when the task is confirmed, only the `/dag` command returns. A
message with a paste chip, or with an image in the goal, cannot start both.
Neither can any message while Persistent is off. A plain sentence that asks for both modes is not split.

The directly typed legacy `/ulw-loop <goal>` shares this foreground
controller. It cannot queue a background task. By default only an
explicit slash command can start the mode. Set
`plugins.entries.omh.settings.persistent_mode` in this profile's
`config.yaml` to `natural` to also accept direct requests such as “Fix the
build and keep working until all tests pass”. Use `explicit` for the
default or `off` to block starts, resumes and further automatic rounds.
Status, pause and stop remain available. Aliases, suggestions and hidden
paste-chip text cannot authorize a run. The terminal handles the command
locally, including during a turn. It never asks the plugin to start a
second goal.
A standing Hermes goal, plan mode or a busy session prevents a new start.
The command needs a stored session, its Hermes home and its OMH home.

`/persistent status` shows the strategy, round and time limits, progress,
review and the reason for any pause. The terminal shows the running state
above the composer and counts down to a follow-up there. Esc cancels a
wait. That row leads with a glyph and the state (`↻` working or next round in
N seconds, `○` armed, `▪` paused). While working, a 12-cell meter shows the
larger of the rounds and minutes used; while waiting, it drains with the
countdown; armed and paused rows have none. A narrow row cuts facts from the
end and drops the meter only when it does not fit beside the state. A `/goal`
row, while there is one, takes this row's place. `/persistent pause` prevents
another round, `/persistent resume` asks Hermes to check the last checkpoint
and continue, and `/persistent stop` ends the mode and interrupts its own
admitted, running turn. These controls do not cancel work delegated to other
sessions.

Only an admitted main turn this terminal submitted can advance the mode.
The shared gateway may acknowledge an idle prompt as queued. The terminal
waits for `message.start` carrying the same admission ID on the event
envelope. A queue receipt without that ID, a different turn or mismatched
tool and completion events cannot authorize a follow-up. The same check
protects ordinary DAG recovery. A stop requested before a turn starts
can interrupt only the matching admission.

The foreground input loop passes completed tool results and the turn's
final reply to the shared controller. It checks the session, queue, draft,
decisions and live children again after the default-model check and sends
at most one prompt through the ordinary gateway path. This replaces the
two automatic recovery paths for that turn. External waits use the same
cancellable countdown. A decision or disconnect pauses continuation.
A reopened session requires explicit resume. The foreground loop ends
when the terminal closes. If Hermes never admitted the first prompt, stop
the unconfirmed run and enter the objective again.

For independent work, type `/persistent background <objective>` in an idle
stored session. This command always requires an explicit objective. It
creates one Hermes Kanban goal on the current board, assigned to the
session's profile in a separate scratch workspace. It sends only the
objective and task instructions. Include the context the worker needs.
Hermes deletes scratch files after completion. Specify where to save
deliverables you want to keep.
Repeated identical requests in that session use the same idempotency key.
The profile's round and time limits apply across worker sessions. The
shared OMH worker tracks the objective in a metadata-only checkpoint
under `<Hermes profile>/omh-persistent/`. Hermes counts failures against
`--max-retries 2`, allowing one retry after the initial attempt. The
replacement checks the live claim, budget and any unresolved writes.
A foreground spend limit or a disabled dispatcher prevents submission.

Wait for a task ID and status before closing the window. A receipt confirms
the card's state. Keep the Hermes gateway running so its Kanban dispatcher
can run the worker. From any local session in the same profile, use
`/persistent status <task-id> [board]` to check the strategy, budget,
replans, DAGs, sessions and criteria to recheck. The receipt names the
original board. Omitting it selects the current board. The lookup runs
off the UI thread, reads one matching Kanban card and its checkpoint,
and never starts or resumes work. It stays available with
`persistent_mode: off`. Use `/kanban` for the full card. Foreground controls
such as `/persistent stop` and changing the profile setting do not cancel
an existing task. Manage that task in Hermes Kanban. OMH never starts a
service, retries an uncertain submission or sends it to chat on failure.

### Onboarding and image previews

OMH sends no onboarding prompt. A person who wants help types "set up my
models", and the `model-setup` skill answers in that session.
Hermes asks the setup questions. Only the person answers them, including
every approval and secret request.

When the person attaches an image, it also sends `image.render` once for that
image, naming only the path Hermes staged and answered, to draw a preview under
the prompt that sends it: it asks for at most 64 columns by 16 rows, for kitty
graphics only on a kitty-family terminal at truecolor and otherwise for
half-blocks, and not at all under `NO_COLOR`. It sends `graphics` true only
with a kitty ask, so Hermes answers half-blocks to a half-block ask even when
its config pins kitty, and a kitty answer to a half-block ask is dropped. It
reads nothing else for the preview and sends nothing on its own. The preview
follows Hermes' `display.inline_images` (off draws none), and a Hermes that
does not know the call, or an answer that does not check out, draws no preview
and says nothing. The echo of a prompt sent with an image stays in the live
region until its previews answer, at most 2 seconds, and is then printed with
what it has.

At startup, outside tmux, screen, Apple Terminal and the dashboard PTY, the TUI
also sends one kitty graphics query (`a=q`, `KITTY_GRAPHICS_QUERY`). A terminal
that answers `OK` (such as WezTerm or Zellij over a kitty-capable terminal)
renders previews and regular-file `tool.complete` `image_path` outputs with
Hermes' checked `image.render` response rewritten to direct placement (`a=T,C=1`)
sized to the terminal's cell ratio and clamped to its width. While a
picture-drawing TUI runs, it writes empty owner-only markers under
`<OMH_HOME>/runtime/tui-graphics/` (per-PID for a direct stdio gateway and
per-session `s-<hash>.<pid>` for a shared gateway, never passed into a shared
gateway daemon's environment) so `visuals_line` adds `[OMH Visuals]` only for
attended TUI sessions whose screen draws pictures.

## Leaving a session, approvals and session settings

Bare `/sessions` also reads a local inventory on a foreground TUI worker. It
enumerates the same homes as the bot board (`board_homes`: the default and
registered named homes with a profile marker, excluding tombstones and the
TUI's own runtime profile, at most `PROFILE_CAP`), and projects up to 500 recent
eligible stored segments per profile from `state.db`, grouped by conversation.
It excludes hidden, archived, empty and background runs. The reader uses the
bot board's read-only SQLite strategy: immutable for idle databases and a
read transaction on an existing live WAL pair. It refuses incomplete sidecars;
the filesystem check and SQLite open are not atomic if the last writer closes
at the same time. A failed profile read or a local
limit is shown alongside the authenticated gateway results.

The table starts on All local profiles. With an empty filter, every `needs you`
row comes before ordinary rows. Within each section, profile blocks are ordered by their newest
activity in that section. Within each block the current session comes first,
followed by the other sessions newest first. The heading shows the bot's name
in its bot-board colour and a session count. The table highlights and scrolls
to the current session as soon as its matching gateway row or local history
arrives. Local history must match both the known gateway profile and the
current session's lineage. The table skips this initial focus if the person
has already moved, filtered, changed scope, or acted on the selection.
Highlighting a row does not switch sessions. Tab and Shift+Tab cycle profiles
without clearing the search (one profile is a plain list); Ctrl+G loads older gateway rows when
offered. A Last active cell that reads `running` reports only the gateway's
current turn state; it does not establish that another client holds the session.
Only the gateway list can authorize a switch, rename or delete.
It is matched to local rows by the gateway-reported profile and session lineage;
an unknown gateway profile stays unknown. Enter on a local row in the gateway's
profile waits for the in-flight list and checks up to five more gateway pages.
A matching gateway row is opened according to its resume permission. With no
match, or for a local row from a different profile, Enter opens the newest
user and assistant messages in a read-only pager. That local read uses an
in-memory handle and rechecks the registered profile, store identity and row
eligibility; it writes no transcript and cannot resume or change the session.
For previously opened local sessions with a verified receipt in
`<omh_home>/tui/session_seen.db`, `/sessions` also checks the newest active
user and assistant rows in `state.db` against that receipt and adds a `New`
badge to the title without changing row order or activity labels. Receipts
record only opaque IDs, `message_uid`, and `display_identity` (no message
text), advance monotonically on a background worker only after foreground
paint, and fail closed for remote gateways or unverified layouts.
Bare `/resume` and Ctrl+X use this table; the launcher's resume picker keeps
its gateway-only scope. Both pickers search loaded rows case-insensitively,
and composed and decomposed forms of the same text (NFC and NFD) match each other.
An exact title comes first, followed by title prefixes, other title substrings,
literal preview or ID matches, then scattered characters in a single field.
The usual profile or day ordering applies within each match level. A better
match arriving while the person types takes the highlight until they navigate
or act on a row. Exact-title lookups still go through the gateway.

Leaving a session (`/new`, a switch) declines that session's open requests and
says so in the new transcript. `/yolo` (with explicit local confirmation) is
what turns on Hermes' per-session yolo, the switch it sets in Hermes' own TUI,
which stops Hermes from sending approval requests for that session; the TUI
still answers none, because Hermes then sends none. Shift+Tab cycles between
normal and plan only, and exits TUI-owned accept all when active, never turning
yolo on. Turning yolo on sends a `config.set` that names the session and an
explicit value and never a `scope`, so it never writes the global
`approvals.mode` and never sets the switch for the gateway process. Leaving a
session it turned yolo on for, or whose yolo call is still unanswered (`/new`,
a switch, `/quit`, any exit), it first sends that session an explicit off,
since Hermes keeps yolo through `session.close` for a session a messaging
gateway started. The mode is shown on the info line under the composer (which
stays while a list the person picks from hides the composer) only once Hermes
confirms it for that session; when turning it on, an answer that confirms
anything else is a failure, followed by an explicit off, and accept is shown
again if Hermes does not confirm that off either; and `session.info` corrects
what is shown, so yolo that Hermes reports for its own reasons is shown too,
except that one saying approvals are on within 2 seconds of a confirmed on is
held until the next, keeping accept shown. Ctrl+T and `/effort` set that
session's reasoning effort through the same session-scoped call. A pick in the
`/model` picker (bare `/model`, listed from `model.options`, or `/model
--refresh`, listed from `model.options` with `refresh`), and a typed `/model
<name>` with at most `--provider <slug>`, is sent as `config.set model` naming
the session with the value `<name> --provider <slug> --session`, as Hermes'
own TUI sends it (attached to a shared gateway, the gateway child sends it as
the owner's `session.mutate model`), so it switches that session only; a typed
`/model <name>` carries `--session` only when the person typed it, so on
Hermes' stdio entry Hermes' own rule (`model.persist_switch_by_default`)
decides whether it also persists, as for Hermes' typed `/model`; a name
or slug that could read as a flag is left out of the list and is never sent,
and a `/model` with any other flag goes to Hermes' `/model` as typed. The one
switch the TUI makes on its own is this one: when Hermes' configured default
model moved since it was last read (the person or the agent edited Hermes'
config), it switches the session to the new default at the next turn boundary,
never during a turn: at a turn's end, or before the prompt that starts the next
turn, which waits for that check (an edit made while no turn ran then reaches
the very next turn). It says so in one line; a refusal leaves the session as it was
and says why. A target Hermes asks to confirm (cost, data policy, a large
context), from a pick or from this switch, is a question the TUI asks in the
slot, keeping the session's model first and selected; only the person's
"switch anyway" sends it again with `confirm_expensive_model`, and Esc keeps
the model; a prompt waiting on that check goes once the person answered, on
the model they chose. It never switches because
the session runs a model other than the default, so one picked with `/model`
stays until the default itself moves (owner, 2026-10-25). `/cost` and
`/permissions` run Hermes' `/usage` and
`/approvals`; the latter shows or sets Hermes' persistent approval mode, as
typed. Plan mode is the frontend's own flag, also turned on with Shift+Tab:
while it is on, a prompt the person types goes to Hermes as `/plan <text>`.
While Hermes has approvals off on its own (an off it confirmed did not end
them, or they were off without the TUI turning them on), Shift+Tab sends
nothing and turns only plan mode on and off.

## Steers

A steer (Ctrl+Enter, `/steer`, or what the person sends from the composer the
tell row opened) sends into the running turn only text the person typed and
sent that way, and the tell row's text goes as an ordinary prompt once the turn
has ended; the TUI never steers on its own, and a queued prompt becomes a steer
only when the person presses the send-now key (Ctrl+Enter or Ctrl+J on an empty
composer), which takes the oldest one. A steer Hermes does not take waits in
the TUI's own queue for the running turn to end, as everything sent during a
turn does, so it never interrupts that turn. A steer Hermes does not answer within its answer
budget (120 s, longer when held behind a /compress) goes back to the composer
and is never re-sent. The one stop the send-now key asks for is the person's
own: Ctrl+Enter on a prompt with images, which a steer cannot carry, sends
`session.interrupt` and then that prompt, with its images, once the stopped
turn ends; a second stop, a session switch or a new gateway gives it back to
the composer unsent.

## Look

Its look is the rail and kind colours the owner picked on 2026-10-22: each
transcript block on a thin `┃` rail with no fill (grey for the person's prompt, the
skin's accent for a reply, a call's state colour for the call), a call's state
in its mark's glyph and colour as the dag view draws it (running blue `○`, done
green `●`, failed red `✗`), its name in its tool family's hue at 4.5:1 on dark
and light, consecutive skill loads and tool-detail reads folded into one row,
consecutive calls of one other tool folded into one row over their commands,
a `delegate_task` launch drawn as a tree (below),
the composer between two full-width rules with no side edges, and a framed
clarify question's key row immediately inside its lower rule; none of it
changes what the TUI sends or answers.

Every escape sequence in text is still removed before it reaches the terminal
(`screen.paint_line`). The one sequence the TUI writes from Hermes is the kitty
graphics transmit of an image the person attached, and only after it matches
the kitty APC chunk form for the image Hermes named (`src/tui/inline_image.py`);
it is written once per image, to the terminal only and never to disk or a log,
and only the placeholder rows are kept for the transcript. A half-block preview
is ordinary coloured cells. A transmit over 4 MiB is refused unread. No
transmit is written while the pager or a picker holds the alternate screen,
whose image store is not the main screen's: it is written once the main screen
is back, and the pager shows a kitty preview as its caption only.

## Agent views

A `delegate_task` call that hands out work is drawn in the transcript as
`● N agents launched  (↓ to manage)` (`○ N agents launching…` while it runs)
over one `├─`/`└─` branch per agent title, without the `[dag:…]` markers. Past
10 agents it shows nine and `+N more`; Ctrl+O shows all of them and the call's
result text. A call with a single `goal` and no `args.tasks` is a tree of one.
What an agent runs as follows its title in brackets, on every row even when the
rows agree: `├─ Audit the site (visual-engineering)`. Hermes' agents have no
type, so this is what the transcript saw OMH name: the identity or category OMH
gave a dag node (`omh_dag`'s result), else the task's own `omh_role`, else the
identity or category `omh_delegate_route` set in the same turn. A title stands
alone when none of these was seen (a model set without a category, or only an
`omh_tier`), for `unspecified-*`, for a model_map option chosen for two routes,
and where the row is too narrow for both. It says what the work was given as,
not a specialist agent, a loaded skill or the model that ran.
The call keeps its own one-line row for control actions (`list`, `steer`,
`stop`, `continue`), for a failed or denied launch, for one whose results
return inside the call, and where a task or the
call has no goal.

In the composer, `/agents <task>` or `Agents: <task>` selects Agents.
`/dag <task>` or `DAG: <task>` selects DAG. Only the slash command's opening marker
changes before submission. The colon forms travel as ordinary chat
and the router recognizes them at the start of the request. The installed commands `/ulw-work` and
`/dag-ulw` continue to work. The bare commands keep their earlier
behavior. `/agents` points to the Hermes dashboard and `/dag` opens the
graph. A task-bearing DAG marker uses the same violet gradient as
`dag ulw`. `/dag`, `/agents` and `/persistent` show their mode's colours as soon
as they are typed, before a task follows. That is only a preview: sent bare they
do what they did. A control after them (`/dag status`) and a mention in ordinary
prose stay plain.

A cyan preview marks an Agents request. Its three highlights move together.
A leading `agents` followed by a direct work request also gets this preview.
It stays ordinary chat. Use `Agents: <task>` to select the workflow without a
slash. A mint highlight travels around the two composer rules for a
Persistent objective. This includes the next goal after `/persistent start`
and recognized plain-language requests on profiles with
`persistent_mode: natural`. The preview never starts a turn, rewrites the
message, changes profile settings or grants background execution.

Ordinary mentions, help and status queries, masked input, paste chips and
unaccepted suggestions do not get these previews. The highlights move only
with motion enabled and sufficient truecolor contrast. On a monochrome
terminal the heavier rules and bold marker still identify a request.
Running independent worker titles use cyan and the live Persistent label
uses mint where animation is available. DAG nodes keep their violet styling.

The view follows the observed workers and dependencies. A group of
independent workers remains a list. A dependency or nested delegation
shows the tree. Neither view depends on the name the person typed.

The subagent views (the agent view under the info line, always expanded while
there are agents, as the owner asked on 2026-10-21; the list Down opens on its
rows; one agent's log) read with `subagent.tail` only, the tail of the log the
person opened. In a dag run the agent view is a folding tree, as the owner
asked on 2026-10-22: a header row per node (a fold triangle, its state glyph,
its label, then category, model:effort, status and tokens), under an open node
its child's latest call and latest line (thinking, Hermes' progress line or its
reply), running and failed nodes open, layers set apart by blank rows, folded
to fit the view's cap before a count row cuts it; Down gives the tree the keys
(the arrows and Space fold), and a new turn keeps the open run's lanes in the
roster. A run that is over leaves the view as the turn that ended it ends (the
owner's call of 2026-10-26); its end print stays in the transcript.

Outside a DAG tree, the agent view and the list are a `● main` row over one row
per agent. `● main` carries the batch's meter, its counts in words and its time,
tool calls and output tokens. An agent's row carries its state glyph, title,
activity (where it fits) and figures.

Motion on these rows is display only. Background agents outlive the turn, and
while any runs the view keeps ticking. A new agent row, and a branch of a live
launch tree, is laid out at its final height and then painted left to right
over 0.24 s, 0.07 s after the one before it in a batch, so the composer does
not move as a row arrives; the loop paints every 0.04 s for that moment. However large the batch, its last
row begins within 0.6 s of its first. The rows of a DAG run's tree arrive the
same way when their layer opens. A
frame drawn within 0.9 s of an agent's end draws its title in its mark's
colour; later frames mute it. With `OMH_TUI_REDUCED_MOTION` or `NO_COLOR`, and
while the window is unfocused, rows are whole from their first frame, no
finished row is lit, and the view repaints once a second for the clocks of
agents that run or wait. The agent rows schedule no frames while the pager or a
DAG tree stands in their place, while the screen has no room for them, or once
no agent runs, waits, arrives or has just ended; a running turn still repaints
on its own clock. State is never told by
colour alone on an agent's row (`✓`, `✗`, `▪`, `○`, `◌` or a spinner) or on
`● main` (counts in words, which a narrow row keeps after its meter is gone).

A DAG tree's header ends in the same meter over the run's nodes: green for
done, red for failed, grey for interrupted or unknown. There is none for a run
of one node, for a graph the reader cut (its hidden nodes' states are not
known), or where the header leaves it no room. On a terminal of 36 rows or more
a blank row sets the view or the tree off from the info line; it goes with
them.

In `/dag`, `h` opens Runs. The history reader checks local DAG records across
verified segments of the current conversation on a background thread. Selecting
a run pins its owner segment and run ID. If the record is missing or unreadable,
the pager does not substitute another run. Each row opens with the run's own
state as a glyph and a word: `● running`, `▪ paused`, `! needs repair`,
`✓ done`, `✗ stopped`, `⊘ cancelled` or `? unavailable`. Saved graphs remain browsable after
the live HUD entry expires; missing child telemetry is labeled separately.
The highlight in Runs stays on the screen and on its owner segment and run ID
while the list is refreshed or a live run appears. If that run leaves the list,
nothing is highlighted, the footer names it, and Enter opens nothing until the
person moves the highlight.

On main-session resume, switch, or rewind, a bounded background reader
(`src/tui/dag_resume_reader.py`) checks the same local DAG records and Hermes
`state.db` conversation lineage for structured run-changing `omh_dag` calls in
the replayed history and inserts non-live `Saved DAG snapshot` blocks inline
under their latest tool group, with no gateway RPC. Missing, cross-session,
ambiguous, or unreadable records fail closed and render no block; insertion
defers while a turn is running or a pager or subagent view is open.

`e` opens the highlighted node’s attempt-scoped evidence and returns to the graph;
`r` refreshes the current view, and while the evidence view remains open on an
authorized, valid node in the same session, it rereads local run files on a
bounded monotonic cadence (`1.0` s) without sending any gateway RPC. In the bottom DAG tree during a turn, `e` on any
persisted node, or `Enter` on a settled persisted node with no live `Roster`
agent (while live and in-roster nodes keep `Enter` to open the child session or
log), opens that node’s evidence directly with a frozen graph/owner/run snapshot
(so later HUD updates for another owner segment or run do not replace the
selected view) and returns to the intact composer draft on `Esc` or `q` with no
gateway RPC. Evidence reads the authenticated owning DAG record (`omh_dag/v1`)
and separates worker lifecycle (exact `(owner_session_id, run_id, node_id)`,
latest attempt outcome/reason, explicit `Unavailable (ledger pruned >24h)`
telemetry status, `handoff_checked: false` warning, and no live worktree diff
substitution), attempt-bound criteria (declared stored criterion outcomes shown
only when the actual latest attempt has a valid attempt number and token,
without backfilling from earlier attempts), structured receipts (a checked
criterion shows as observed only with its own accepted attempt's stored
passing summary, and prose remains self-reported. Runs with a paired symptom
and control show open criteria first. “Reproduced → fixed at settle” describes
that attempt only. The pager runs no probes. A separate explicit
`omh_gather_evidence` behavior status call checks workspace freshness.
Without such a summary
the receipts section shows `Unavailable / Not emitted · Unverified`), and the bounded local
node-level mutable handoff preview (explicitly labeled as not bound to an
attempt and possibly from an earlier attempt). For a saved run, the owner
segment must belong to the current conversation. The pager does not open links,
read a remote backend, send prompts, or change runs. The terminal renders a
static A2UI v1 Basic Catalog subset (`Card`, `Column`, `Text`, `Divider`) with
inert Markdown fallback.

The model's `omh_ui` tool shows a read-only panel under a successful call row,
drawn from the call's own arguments: `Card`, `Column`, `Row`, `List`,
`Divider` and `Text` from the same Basic Catalog. The panel has no buttons,
inputs, actions or data binding; asking the person stays with `clarify`. `Text`
is Markdown with control characters, then link targets, dropped. A tree the handler refuses (unknown
component, missing child, a cycle, over 64 records or 8 levels) draws nothing
beyond the call's `✗` row, and the model gets the reason back. Because
`omh_ui` is a plugin tool outside Hermes's `_TOOL_LIFECYCLE_UI_TOOLS`, Hermes
suppresses its `tool.start` and successful `tool.complete` events when
`display.tool_progress` is `"off"`, so rendering the panel requires tool
progress to be enabled (not `"off"`) for live rendering. On resume, OMH pairs
projected calls with their saved tool results and redraws accepted panels.
Without an unambiguous success result, history shows the tool name, not the
raw arguments.

Chart is an OMH extension, not an A2UI Basic Catalog component.
The tool accepts a standalone `Chart` with `id: "root"`, a `title`, and 1–30
`points` of `{label, value}`, oldest first, with finite nonnegative values.
A successful chart docks automatically above the composer. Click a range or
use ←/→ with an empty draft to switch between the last 7, last 14, and all
points (duplicate ranges are skipped). The scale stays fixed across ranges.
Ctrl+O opens the full chart; Esc returns to the dock. When the dock is short on
space, it keeps the title and zoom shortcut if a row fits, but range controls
are available only in zoom. If a new chart arrives while zoomed, the previous
chart keeps its selected range in a snapshot and the pager closes. Esc in the
dock, sending a prompt, or a `clarify` request also leaves one static snapshot
of the selected range (showing up to seven bars). Filtering never contacts
Hermes. Resumed charts are static previews of the last seven points (or all
points if fewer); the live dock and selected range are not restored.

Two keys in the agent list, and in the tree on the highlighted node's
child, act on that agent, and only on the person's keypress: `x` interrupts it
(`subagent.interrupt`) once a second `x` confirms, and `s` steers it
(`subagent.steer`) with text the person then types and sends; the TUI never
interrupts, steers or answers for a subagent on its own.

The tree's top row is the run's own, and two more keys act there, again only
on the person's keypress. `x`, once a second `x` confirms, pauses the whole
run: the TUI first records the pause in the run's own record under the OMH
home (the children the person asked to stop, by node), then asks Hermes to
interrupt exactly those children (`subagent.interrupt`, one each; another
run's children and helpers beside the run are never asked), and stops the
parent's turn (`session.interrupt`, sent with no turn running too, so Hermes'
own latch keeps a child's completion from opening a turn). It never cancels
the run and never closes the session. A record that cannot be written
interrupts nothing and says so, and with no live session nothing is recorded.
`x` again on a run already paused asks only the children it still has, and
leaves the turn then running alone. The notice counts what Hermes answered (took
the interrupt, had already finished, refused), never that a child has
stopped. `r` resumes: the record drops the pause and reopens only the nodes
the person stopped, as fresh attempts that spend no repair cycle and no
provider fallback, and the TUI sends `continue` as a typed prompt would go
(queued behind a running turn). Nothing else lifts a pause: no completion
event, reopened session, hook or agent call hands out a node of a paused run,
names its verify node to the parent, or adds a repair or extend node to it
(`plugin_bundle/omh/dag_pause.py`, `dag_run.offerable`). `x` on one node's
child records the same intent for that child before the interrupt, so its
stop is not read as a failure. Esc stops the parent's turn only, as before;
when children of an open run go on, a line says how many and where to pause
them.

Enter on an agent (the list, a click on its row, a tree node's child) shows
that subagent's session on the main screen, as Claude Code shows a
teammate's, and only on the person's key. What it reads depends on the
gateway: on Hermes' stdio entry, `session.resume` of the child's session with
`lazy: true`, which answers its history and an agent-less watch session whose
mirrored `message.*` and `tool.*` events the view draws; on the shared gateway,
`session.transcript` with the parent session and the `subagent_id`, read
forward from its cursor. Those reads are the only calls the view makes without
a key: one read at a time per view, fenced so only the latest read's answer,
asked from the cursor the view still holds, applies (the cursor only moves
forward, and a child that ended is never marked running again); at most one a
second while the child runs and the view is open; a completion schedules the
next read on that same pace; a read unanswered for 10 s is forgotten before
the next goes. Once the child ended (or when a finished child is opened) its
pages are read one after another until a page with no rows, the host's
caught-up mark (its wire `rows` empty, from a read sent after the end was
seen), at most 50 reads after it ends, each read sent counting whether
answered, refused or unanswered; then the view says in one dim line that the
rest could not be read. A plain resume of a child is never sent (on
the shared gateway it would mount the child and move the attach adapter's
current session). Each open is one intent: only the latest open's answer
shows a view, and `main`, Esc, a switch, `/new` or a restart cancels one still
out. What it sends, only when the person presses Enter in the view:
`subagent.steer` on the parent session while the child runs; after it ended,
`prompt.submit` on the watch session (stdio only; the shared gateway cannot
continue a child, and the view says so and sends nothing); and during that
continued turn, `session.steer` on the watch session. An approval's deny
interrupts the session that asked (`session.interrupt` on the watch session
for a continued child, main's turn for main), and what the person tells
Hermes instead goes to that session too (`session.redirect` on the watch
session while the continued turn runs, else `prompt.submit` there). Leaving the view (Esc, `main`, a
session switch, `/new`, a restart) sends `session.close` for the watch
session, never one a view on screen still owns. A refused read falls back on
the agent's log above. Main's transcript keeps folding every main event while
a subagent is on screen, held to the transcript's block cap.

The waiting row above the composer between turns (`src/tui/wait_kinds.py`)
names what the session waits on from what the TUI already holds, read-only:
the words of a background process's command as Hermes' `processes.json`
records it, the first watch pattern of the `terminal` result Hermes sent as
it started the process, and the delegation graph's lane fields (state,
category, role, model, the run's name) the HUD read. It reads no other file,
runs nothing it names, sends nothing, and never reads what the model said.

## Shell commands, rewind and mouse

A line the person sends that starts with `!` is their own shell command: the
TUI sends it with `shell.exec`, which Hermes runs outside the model's context
under its own 30 s limit and dangerous-command refusals, shows what it printed
and its exit code when that is not 0 or nothing was printed, and sends nothing
else that way: only a line whose leading `!` the composer showed (a collapsed
paste whose text starts with `!` goes to the model), never a refused steer or a
queued prompt that happens to start with `!`. A rewind (Esc Esc on an empty
composer, `/rewind`) cuts the session's history before the prompt the person
picked, and only when they send the prompt that replaces it (`prompt.submit`
with `truncate_before_row_id` and `confirm_truncate`). Mouse reporting (clicks,
the wheel and a held button's motion, modes 1000, 1002 and 1006, never 1003)
is on wherever the TUI can tell which screen row a report lands on, while the
agent list or the `/theme` picker takes clicks, and in a pager, and off while
the window is resized and on every exit; with `OMH_TUI_MOUSE=0` it is on only
while the agent list or the `/theme` picker takes clicks (clicks and the wheel,
without 1002) and in a pager. Where it is on for the main screen, a drag, a
double click or a triple click selects rows the live region printed, by their
place in what it printed (`LiveRegion.doc_row`), shows them reversed and
copies them; a row it cannot map for certain is never guessed at, and the
wheel up turns reporting off until the next key, so the terminal scrolls its own
scrollback. With `OMH_TUI_MOUSE=0` the wheel and a drag
on the main screen are the terminal's. A copy joins rows the TUI wrapped to fit
the width back into the line they were written as, by an empty mark each such
row carries that paints nothing. A plain left click on an
agent opens its log, one on the list's `main` row leaves the list. In a pager
the wheel scrolls, and in a pager and on the main screen a drag, a double
click or a triple click copies what it
selected, rails and a reply's margin left out: as OSC 52 to a terminal that
honours it as it ships (kitty, Ghostty, WezTerm, Alacritty, outside tmux),
through `pbcopy` on a Mac with no SSH between it and the screen (inside tmux,
only once a fixed `tmux show-environment SSH_CONNECTION` answers within 1 s
that the variable is not set), and otherwise as OSC 52 the footer says was
only sent. A report that starts
while reporting is on, or within 0.5 s after it goes off, types nothing if it
arrives whole within 0.8 s of its first byte. If 300 ms pass after that byte
without the next, the byte is read as Esc, and the rest is dropped only if it
arrives within 0.5 s after that. One that starts later and is split right after
its first or second byte is read as keys.

## Places Hub

Places (`Ctrl+S`, `/places [inbox|signals|artifacts|board|bots]`, `/inbox`,
`/signals`, `/artifacts`; `src/tui/places_hub.py`, `src/tui/places_reader.py`,
`src/tui/places_store.py`, `src/tui/places_initiatives.py`) opens on the
alternate screen while Chat remains home. It provides five Places (`[1] Inbox`,
`[2] Signals`, `[3] Artifacts`, `[4] Board`, and `[5] Bots`), requires at least
`40 × 10` cells (refusing to open or returning to Chat with a muted notice when
smaller), uses a single pane below 100 columns and split master/detail at 100
columns or wider, and preserves the composer draft, caret, attachments, queue,
and approvals across navigation. `Ctrl+S` and a bare `/places` rank active
failure/watch signals, then waiting/review signals, then unread Inbox runs,
falling back to the last Place or `bots` on first open; `places_chip`
(`src/tui/watch_pulse.py`) renders one quiet info-line chip only when watch,
signal, or unread Inbox counts are positive (baselining the first authoritative
Inbox read). Nothing reads for the signal and Inbox counts while Places is
closed, so an event that may have made one wrong takes it off the chip, and
without live events neither count outlives the hub. A watch that needs action
counts as a watch only, not as a signal too.

The [Places screen contract](places-screen-contract.md) describes the ranked
Needs you list over these tabs. Enter selects the named signal or unread run.
A refresh that removed the item cannot open a different one in its place.
The Inbox groups runs by profile and job. Search and folding are local.
The explicit `c` shortcut copies one sanitized line through the existing TUI
copy path. On a signal or artifact, `t` reads a bounded transcript only for
a visible session in the same local store. The response must still match the
active scope, snapshot, selected row and session. Neither shortcut marks a
run read or submits a message.

A visit records the last displayed snapshot time per Place in
`<OMH_HOME>/tui/places-preferences/.<profile>.visits.json`. No row content
is stored there. A confirmed `z` snoozes a signal locally for 24 hours,
including repeats, and `u` can wake it early.

- **Optional gateway RPCs and native events (`src/tui/gateway_contract.py`)**:
  `PLACES_METHODS` (part of `OPTIONAL_METHODS`, validated by `call_problem`)
  declares optional read and action RPCs: Places actively calls `inbox.list`,
  `inbox.read` (a mutation requested only after explicit confirmation on live
  non-fallback rows), `plugin.omh.status`, `plugin.omh.dag_state`, and
  `plugin.omh.work_board` (plus `session.transcript` for gateway Inbox detail),
  and the contract also declares optional `plugin.omh.hooks_status`. When on a shared gateway
  advertising `change_events` with no pending respawn (`places_live`),
  `PLACES_CHANGE_EVENTS` (`cron.changed`, `sessions.changed`,
  `bot_relay.outbox.pending`, `plugin.card`, `plugin.omh.dag.changed`,
  `plugin.omh.kanban.changed`) invalidate only the active affected Place (plugin
  events for other sessions are ignored). Places itself polls nothing:
  `PlacesReader` runs at most one in-flight fetch per view plus one coalesced
  follow-up, fences callbacks by `(profile, principal, connection_epoch,
  generation)`, and stops on close; embedded Bots runs `BoardReader` with
  `interval=None` only while Bots is active. The existing `WatchPulsePoller`
  keeps its slow poll with live events too, since they cover only the active
  Hermes home and the chip counts every profile's watches; `cron.changed` and
  `sessions.changed` only make its next read earlier.
- **Bounded read-only local projections and honest degradation**: when
  `inbox.list` is unavailable (standalone stdio, missing method, rejected
  params, timeout, or request failure), Inbox degrades to a bounded read-only
  `state.db` projection (`mode=ro`, immutable only when no `-wal`, `-shm`, or
  `-journal` sidecar exists, 0.25 s busy timeout, 50 default / 200 max
  items) and discloses that mark-read requires a connected gateway. A gateway
  `permission_denied` refusal never falls back to local SQLite reads. Local
  Signals, Artifacts, and Board projections run off the render path with strict
  bounds (`MAX_TEXT = 4096`, `MAX_LINES = 40`, regular non-symlink files):
  `cron/executions.db` (`cron_incidents`, `executions`), `cron/suggestions.json`
  (512 KiB cap), watches (`cron_proof_payload()`), optional
  `conduit-inbox.sqlite3` and Conduit pages (64 KiB preview; HTML flattened to
  inert text; encrypted payloads shown as `[encrypted conduit payload]`),
  `state.db` transcript `MEDIA:` lines and tool outputs (16 KiB per-message
  scan cap; never from a hidden, archived or delegated session, by the session
  picker's own rule; shown as stored, with no secret masking, as on the bot
  board), read-only Kanban ticket listing (`KanbanClient.list`), and
  text-like Kanban attachments inside the board attachment root (25 MiB cap;
  symlinks, non-regular files, and NUL bytes rejected). Unavailable optional
  plugin RPCs do not block local Signals snapshots (prior active cards show an
  explicit stale/unavailable banner), and canonical-scope inspection failure
  clears cached state and is reported explicitly rather than shown as empty.
- **Phase 1 boundaries and confirmed-only actions**: initiative projection
  (`src/tui/places_initiatives.py`) is deterministic with zero OMH LLM calls;
  unstructured reports stay `structured_diagnosis=False` and never fabricate
  diagnoses; `InitiativePreferenceStore` is local-only, profile-scoped, and
  persisted off the render thread to an OMH-owned metadata file under
  `<OMH_HOME>/tui/places-preferences/<profile>.json` (never Hermes config,
  SQLite databases, or external channels). Each signals read takes in what
  another open TUI saved there, and a save lays only this TUI's own changes,
  a mute taken back among them, over the file under its lock. A corrupt or
  oversized file is kept beside it as `<profile>.json.unreadable.*`, the newest
  one only, before a new one replaces it, and with an unwritable one the choice holds in memory
  and the hub says so. Muting a suggestion keeps underlying reports readable.
  A DAG run is a waiting signal when it is paused, or parked and not over; a
  running one whose nodes merely wait their turn is none. All
  previews are inert sanitized text with no HTML/JS execution and no Kitty image
  sequences. Artifacts and Board are read-only inside Places (Kanban ticket
  actions stay in `/kanban`), and Inbox continuation is unavailable in the TUI
  under stock Hermes. Every state-changing Hub action requires an explicit `y` confirmation
  and revalidates the current snapshot, canonical root, draft identity/version,
  and caret (`Esc`, resize, focus loss, selection change, or Place switch
  disarms). A refresh that leaves the item as it was keeps the question open;
  one that changed or removed it withdraws the question and says so, and one
  `y` acts at most once. A key that cannot act on the selected row says why in
  the footer, which lists the keys that can: `m` marks an eligible unread non-running live gateway Inbox entry
  read via `inbox.read`; `n` opens a new empty chat when idle, whose
  notice names the Inbox run (keeping any unsent draft); `s` stages an inert reference in the
  composer without sending (confirming before replacing a live draft and
  keeping the replaced draft in history); `p` promotes an active verified
  signal with a structured diagnosis to a Kanban triage ticket on the
  current board (named in the question; refused when no board is usable; a
  worktree ticket where the board has a repository, plain where it has none)
  via the existing guarded `KanbanClient` with a `durable_card_key`-derived
  idempotency key (refused when fenced); `d` dismisses this
  occurrence of an active signal locally, so a later one of the same incident,
  job or run shows again; and `u` mutes an active signal's profile-scoped rule
  locally while keeping underlying reports readable. Each muted rule that hides
  something is one `Muted:` row at the end of Signals, where `u` takes the mute
  back. A `Dismissed:` row offers `u` to restore that occurrence, leaving newer
  dismissals alone. The Signals worker reads the board for the prompt and the
  promotion worker rechecks it before creating a ticket. The shortcut list
  (`?`) blocks actions on hidden rows until closed with `?` or Esc. Places adds
  zero Hermes-core edits, zero lifecycle-hook edits (`kanban_lifecycle.py`,
  `hooks/ecosystem_hooks.py`), and zero new `PROCESS_SPAWN_ALLOWLIST` or
  `NETWORK_CLIENT_BRIDGES` entries.

## The bot board

The bot board (`/bots`, `/watches`, `src/tui/bot_board.py`; also embedded on demand as Place 5 in Places) only reads. For the
Hermes root the TUI runs under and each named profile beside it
(`<root>/profiles/<name>/`), it reads `gateway_state.json`, `config.yaml`,
`profile.yaml` (for Hermes' display name only), Hermes' `memories/MEMORY.md`
and `USER.md` (each only as a regular file, at most 1 MiB), the directory listing of the OMH store's `memory/records/` when
`config.yaml` names that store, and `state.db`, the latter opened `mode=ro`, and immutable when no `-wal`, `-shm` or
`-journal` is beside it (no connection has it open), so SQLite creates no
`-wal` or `-shm` there; with a connection open, the read takes its read mark
in the existing `-shm`, as every reader of the store does. It never opens the
store outside SQLite, since closing a descriptor on it would drop this
process's SQLite locks on it. It probes the pid a gateway record names with
signal 0 and reads that process's start time and state (`/proc` on Linux,
`sysctl(KERN_PROC_PID)` on macOS) and, for a running gateway, its resident
memory (`/proc/<pid>/statm`, or `proc_pidinfo`, which answers only for this
user's processes); it sends no other signal, and nothing to the gateway. For
each bot's messaging platforms it also reads, through `omh doctor`'s own
gateway health reader (`maintenance.gateway_health.bot_platforms`), the tail
of the root's and each profile's `logs/gateway.log` (at most 1 MiB, with the
rotated `gateway.log.1` before it when the log is shorter), keeping only each
platform's classified state, Hermes' bounded and cleaned reason and the fix,
never a log line. It reads on one thread for the session, never on the render path,
and reads nothing while the board is closed.

Watch detail also reads bounded regular recurring intent records from the
launcher's `OMH_HOME` (or `~/.omh` when unset) on that thread. It shows only linked intent IDs and drift
labels for the selected watch. No reconciliation is recorded, and the raw
Hermes cron proof is unchanged.

## The reasoning before a silent question

When Hermes opens a clarify question, the TUI reads its own session's newest
assistant row from the session's `state.db` (`src/tui/silent_lead.py`),
opened `mode=ro` (immutable when no connection has it open, as the bot board
opens it), once per question, waiting at most a quarter second on a writer.
Only when that row made the very clarify call being opened (matched by its
call id), wrote no reply text and carries reasoning does the question show
that reasoning, dim, above itself. It writes nothing, sends nothing to the
gateway, keeps the text only while the question is open, and draws nothing
when anything is missing or the read fails.

## Kanban actions

A board-scoped Needs You chip on the info line stays separate from the agent
count and distinguishes unavailable (`Needs You ?`) from `0 Needs You`. When
`↓ Kanban` is shown, plain `Down` enters the Kanban activity rows keeping the
chat draft and caret untouched whenever `Down` would not move inside the
composer (on the last visual/logical line and not browsing history, in standard
and Vim insert/normal modes; `Ctrl+N` enters on an empty composer). When a
roster or active DAG hides Kanban, or a Kanban form is suspended, the info chip
discloses that state and the `/kanban` or `/kanban resume` route back.

`Enter` opens the tabbed read-only inspector (`l` opens Runs with byte-bounded
`f` live log follow that stops on exit, ticket/tab change, run completion, or
suspension; `J`/`K` step tickets), `w` expands the activity strip on the same
ticket, `a` opens actions (and `u`/`y`/`g` invoke the same guarded forms and
explicit `y` confirmation), `i` explicitly appends only a board-qualified
reference (`BOARD/ID`) to the chat draft without auto-sending (recorded as an
approved exception in `DESIGN.md`), and plain left-clicks on visible Kanban
rows open the clicked ticket without altering transcript wheel scrolling.

`/kanban`, `/kanban needs`, `/kanban all` (or `/kanban needs all`),
`/kanban ticket [BOARD/]ID`, `/kanban board BOARD`, `/kanban new [BOARD]`,
`/kanban resume`, and `/kanban help` open or resume the inline board workspace
beneath the composer without discarding a suspended draft (`1`–`6` and `Tab`/`n`
lenses, `N` read-only all-boards Needs You with unreadable-board disclosure,
`b` local board pin, `B` previous board, `/` live debounced search with `Esc`
restore, `f` status filter intersecting the lens including `triage`, `Space`/`M`
mark visible/`x` clear marks, `c` triage capture without dispatch, `o`
board/worker operations with explicit scope, `?` help, `r` refresh). Local
board pinning and browsing never change Hermes' global `kanban/current` board,
and ticket input/drafts stay separate from the chat composer (surviving
refresh, resize, and preemption with explicit `/kanban resume`).

The inline views (`src/tui/kanban_actions.py`, `src/tui/kanban_query.py`,
`src/tui/kanban_view.py`, and `src/tui/kanban_ticket.py`) read the selected
board's `kanban.db` (and symlink-checked local attachments/logs) in SQLite
`mode=ro` off the UI thread with bounded slices and never write SQLite directly.
Ticket drilldown shows a command for live diagnostics rather than running it
from browsing: stock Hermes diagnostics can initialize or migrate a board.

`Ctrl+Q` in the capture form opens a read-only **Queue for Hermes** preview.
Only `y` confirms it. OMH rechecks the draft and the board state it could read
before calling stock `hermes kanban create`. The preview estimates initial
status; Hermes resolves its configured default owner at creation. OMH reports
the returned status and owner, not whether a worker launched.

Only Hermes' stock Kanban CLI makes operator writes, invoked off the UI
thread with `HERMES_KANBAN_HOME` pinned to the same root as the read, no
shell, bounded timeout and fenced worker environments refused. Inline
actions use `DEVNULL` stdin.

- **Background goals** use `hermes -p <profile> kanban --board <slug>
  create` with `--body-file -` and a 30-second timeout. The objective
  (at most 4,000 characters) goes through stdin. The terminal checks the
  session's profile against the selected home and never changes the
  active profile or board. Only the originating session sees the receipt.
- **Snapshot-checked writes (`src/tui/kanban_guards.py`,
  `src/tui/kanban_lifecycle.py`, `src/tui/kanban_ticket.py`,
  `src/tui/kanban_operations.py`)**: `GuardedHermesClient` snapshots the ticket
  from read-only SQLite (`PreconditionPin`) and re-verifies status, revision,
  claim, and parent links immediately before invoking stock `hermes kanban`
  subcommands. This is an OMH pre-submit check, not a SQLite lock held across
  the CLI call. A timeout or incomplete result calls for refresh, never an
  automatic retry. OMH never falls back to `--force`, `--delete`, `--rm`, or
  `--switch`.
- **Actions OMH does not run**: Stock Hermes cannot safely bind certain
  lifecycle writes to the run the operator saw. OMH does not run block,
  schedule, archive, reclaim, worker reassign, or active-review request
  changes inline. The operations menu provides copy-only commands for worker
  recovery and archive, as well as board administration. Per-task reasoning
  effort and archive restore are unavailable.

## Watch actions

The strip has keyboard focus without changing the chat draft. Enter selects an
operation. Only a fresh `y` after the confirmation is painted submits it; Esc
returns without submitting, and any other key only takes the confirmation back.
With nothing armed, Esc or Ctrl+C during a running turn stops the turn in one
press, as without the strip. Losing focus or resizing disarms confirmation.
The narrow strip keeps the short outcome and refresh key visible.

`src/tui/watch_actions.py` is the bounded operator adapter for Hermes' native
cron CLI (`hermes -p <profile> cron ...`). Before mutating, it reads the watch
target read-only through `cron_proof_payload()` (`src/maintenance/cron_proof.py`)
and never writes `jobs.json`, `executions.db`, or incident state directly.

- Fast verbs (`pause`, `resume`, `cancel`, `incidents ack`, `doctor`) run with
  `shell=False`, `stdin=DEVNULL`, `timeout=30`, explicit `-p <profile>`
  (including `-p default`), `HERMES_HOME` pinned to the inspected root, and
  `GATEWAY_MARKERS` stripped from the child environment.
- It refuses to run whenever any worker or cron fencing marker is set
  (`HERMES_KANBAN_TASK`, `HERMES_DELEGATED_CHILD_CONTEXT`, `HERMES_KANBAN_DB`,
  `HERMES_CRON_SESSION`, `_HERMES_CRON_WORKER_BOOT`).
- Before executing a job-targeted fast verb with a checkpoint, it rereads
  `cron_proof_payload()` and raises `RefreshRequired` if the job's state moved;
  this preflight is not an atomic compare-and-swap against concurrent Hermes
  cron writes.
- Post-write verification distinguishes real mutations from Hermes exit-0 no-ops
  (`cancel` "Nothing to cancel", `incidents ack` "not found or already closed",
  and unchanged `pause`/`resume` enabled state), and treats `cron doctor` exit 1
  with findings as `status="findings"` rather than a crash.
- Synchronous `hermes -p <profile> cron run <job_id>` is refused under a 30s
  timeout and refused whenever running inside the OMH TUI
  (`OMH_TUI_SESSION_FILE`); it requires explicit `foreground=True` from a CLI
  surface because Hermes executes `cron run` inline up to `HERMES_CRON_TIMEOUT`
  (600s default).

## Sessions it refuses, and what it writes

It never attaches to a session another runtime owns: when the launcher sets
`HERMES_TUI_GATEWAY_URL`, it exits and names `hermes`. It writes no transcript,
attachment, secret or server-request frame to disk or to a log. New conversation
prompt text goes in one place only: each line the person sends from the composer is appended to
Hermes' own input history, `$HERMES_HOME/.hermes_history`, the file `hermes
--tui` reads and writes, in its format (`+`-prefixed lines under a `#`
timestamp line). It only appends there (opened `O_APPEND` and `O_NOFOLLOW`,
created mode 0600), reads at most the file's last 1 MiB and only when it is a
regular file (no symlink or FIFO), and never writes an answer to a question
Hermes asked or masked input there. An image the person attaches (Ctrl+V, a
drop, `/image`) is a file Hermes stages and names; the TUI reads that file
once, only when it is a regular file of at most 20 MB (opened `O_NOFOLLOW`
and `O_NONBLOCK`), keeps its bytes in memory and nowhere else, and has
Hermes let go of it (`image.detach`). A prompt that goes with the image
stages those bytes again through Hermes' `image.attach_bytes`, the call
Hermes' own remote clients use, and nothing else is staged until Hermes has
taken them. When Hermes finds no image for a Ctrl+V, the TUI pastes the
clipboard's text into the composer instead, as a terminal that pastes on
Ctrl+V itself would have (`src/tui/clipboard.py`): only with no SSH variable
set (inside tmux, also only when its last client did not attach over SSH),
through the Win32 clipboard API on Windows, one fixed `pbpaste` on a Mac, or
on Linux `wl-paste`, `xclip` or `xsel`, each with a one-second timeout (the
first that runs past it ends the search), never reading more than 4 MiB and
a byte of it; text past 4 MiB counts as none. The text goes nowhere but the
composer: a prompt the person sent before Hermes answered goes as they typed
it, and the text waits in the composer with a notice. Proofreading's preference,
`<omh_home>/proofread/config.json`, is written once by the first successful Alt+P check
under its shared lock and by atomic private replacement. Proofreading's dictionary,
`<omh_home>/proofread/dictionary.txt`
(mode 0600, at most 64 KiB) and its `.dictionary.txt.lock` sidecar, is written
only by an explicit Add or Remove ([Proofreading](#proofreading)). The explicit `/omh-model` save also edits the person's existing
`routing/identities.json` under the active OMH home: only the chosen identities'
`model_chain` and `enabled` fields change. Its per-file atomic replacement
preserves existing prompt strings and unrelated profiles, including invalid
siblings; it does not create or edit prompts, nor archive conversation text.
Cancel and no-op saves leave it untouched. Validation precedes either a chains
or identities write, but the two files are not a transaction: a partial I/O
failure reports which category edits were already saved. All remaining files
it writes are metadata: Persistent mode's revision, limits, counters and
evidence identifiers under `<omh_home>/runtime/persistent/` (scoped by
Hermes home and stored session, with no objective or tool text), the
launcher's active-session file (the session id); when `omh` launched it, the
file `omh` named in `OMH_TUI_SESSION_FILE`, in `omh`'s private 0700 launch
directory (opened `O_NOFOLLOW`, mode 0600), holding the open session's id, the
Hermes home it runs on and the ids of the sessions this launch had open
before, which `omh` reads for its exit card and removes with the directory;
the relaunch marker beside it, when a confirmed or automatic update restart is due;
and what OMH's own HUD reader
and model-chain picker already write under the OMH home (the HUD fan-out cache
and its lock, and the chains `/omh-model` saves); the models the person last
switched to, `<omh_home>/tui/recent-models.json` (the model and provider of
each switch Hermes confirmed, at most five, nothing else, written atomically;
bare `/model` lists them first, and without an OMH home nothing is kept); local
`/sessions` read receipts in `<omh_home>/tui/session_seen.db` (`src/tui/session_seen_store.py`:
scoped by OS user, Hermes root, profile, store identity, and conversation
lineage, holding only opaque row/message IDs and `display_identity` hashes,
never message text); the open DAG run's record, only on
the person's pause, single-child stop or resume key on its tree ([Agent views](#agent-views): the pause and the
children asked to stop, under the record's own lock, and with no OMH home or stored session nothing is read or
written); and a fallback marker at the
path `omh` named, holding what the TUI printed about why it did not start,
which `omh` prints again once Hermes' own terminal (which clears the screen)
closes, and then removes. A pasted clipboard image is saved by Hermes' own
clipboard helper where Hermes stages images, as the stdio entry saved it.

## Connections and the import allow list

Beyond local proofreading above, the frontend's network call is the update notice: at most
once a day per OMH home, on a background thread, an HTTPS GET of npm's latest
`oh-my-hermes` version from `registry.npmjs.org`, keeping only the version
(`tui/update_notice.py`, listed in INVARIANT 2's `NETWORK_CLIENT_BRIDGES`; off
with `OMH_TUI_UPDATE_CHECK=0`, `omh theme update-check off`, or `omh
update-check` set to `off`). Beyond these it opens no socket. It strips the sidecar and
attach URLs from the child's environment, and reaps the child when it exits,
SIGTERM and SIGHUP included; the child's only connections are the two above, to
the person's own Hermes home (the WebSocket goes to the URL the gateway's grant
names). INVARIANT 2 holds it to a closed allow list measured from it
(`HERMES_INTERPRETER_SCRIPTS`, which the owner approved as asyncio and
websockets only, loopback to the person's own gateway): the imports it makes,
Hermes' functions named one by one, the `asyncio` names it uses,
`websockets.asyncio.client.connect`, and a list of attribute and reflection
names it may not use. The script builds exactly one `AttachApi`, in
`attach_api()`, with that function's own nested `grant`; `connect` goes only
into its `dial` slot; `dial` is called only on an object traced, by name, to
`attach_api()`'s result, with the url `grant()` returned on that same object,
and always with the literal `proxy=None`; no `_`-prefixed attribute is read
except on `self` inside a method of a class it defines, and `self` is bound
nowhere else; `type` is not used outside annotations; and `os.environ` changes
only as the `TERMINAL_CWD` set-and-restore and the removal of
`LAUNCH_POLICY_ENV`, whose one binding anywhere, a module-level assignment, is
pinned to its literal tuple. That blocks the realistic drift of a later edit
calling another Hermes, network or subprocess helper; it is not a sandbox, and
does not catch an allowed Hermes function called with other arguments, or check
where the grant's url points.

## Turn progress and the bell

The TUI tells its terminal the state its title shows as OSC 9;4 progress:
working (`ESC ] 9 ; 4 ; 3 ST`, indeterminate) as the state turns `running`, and
done (`ESC ] 9 ; 4 ; 0 ST`) as it leaves it for `idle` or `waiting on you`, each
time that state changes and never per frame, and done on the way out (and at a
Ctrl+Z suspend) if working was the last word. It writes it only where the
terminal reads it as progress: `TERM_PROGRAM` `omher`, `WezTerm`, `ghostty` or
`iTerm.app`, Windows Terminal (`WT_SESSION` set) or ConEmu (`ConEmuPID` set);
any other terminal might print it, so it gets none. It is state, not a ring:
`OMH_TUI_BELL=0` leaves it on. A turn of 10 s or more ends with the terminal's
attention signal (the bell, or OSC 9 / 777 where the terminal shows that as a
notification), except inside omher (`TERM_PROGRAM=omher`). There the done is
the signal and omher marks the session as news itself, because a bell is not
a warning (the owner's decision of 2026-11-23). A question or an approval rings
the bell on every terminal, omher included, unless `OMH_TUI_BELL=0`.

## Turn clock times and session cost

Two of Hermes' display keys reach the OMH TUI, read from the `config.get` it
already sends as a session opens and after a reconnect. It writes neither.
Each counts only when it is YAML `true`, as Hermes' own TUI reads
`display.timestamps`; anything else, absent included, leaves it off.

- `display.timestamps: true` adds the local wall-clock minutes a turn ran
  between to its done line, after the time: `✻ 1m 20s · 10:42→10:44 · 3 tools`.
  A turn inside one minute says that minute once (`10:42`), and a turn past
  midnight reads `23:59→00:01` with no day. A narrow line drops the clock
  after the tokens and the tools. `/timestamps on|off` (alias `/ts`; alone,
  it switches; `status` says which) sets this for the run, over what the
  config says, from the done line of the turn that ends next, a running one
  included. It sends nothing: it does not save the setting. Hermes' own `/timestamps` writes
  the key, and OMH writes no display key.
- `display.show_cost: true` adds the session's cost to the info line, after
  the effort, but only the figure Hermes' usage carries in `cost_usd`
  (`session.info`, `session.usage`, `message.complete`; the `Usage` contract
  in Hermes' `tui_gateway/contracts/common.py`). It reads `$0.42`, `$0.0046`
  under a cent and `$<0.0001` for a figure above 0 that rounds to none, with
  `~` before it when `cost_status` is `estimated`. A `cost_status` of
  `unknown` (Hermes could not price the model and left its 0.0) shows no
  cost, and `included` (a subscription covers it) shows `included` instead
  of a figure. OMH computes no price.
  While Hermes sends no number there, the line shows no cost at all, never
  `$0.00` or an estimate. Hermes' gateway does not fill `cost_usd` today, so
  the cost appears once Hermes does. A usage block without the field keeps
  the last figure, and a session opened or switched to starts without one.
  A narrow line drops the cost before anything else.

`/statusbar` stays dropped: the info line always shows. Its notice names
`display.show_cost`.

## herdr

Inside a herdr pane, and only there (`HERDR_ENV=1` and a `HERDR_PANE_ID`, the
pane environment herdr's own Hermes plugin is gated on too; that plugin only
reports a session id, never a state), the TUI tells herdr the state its title
shows, so herdr's agent list can name it: it runs `herdr pane report-agent
<pane> --source omh:tui --agent omh --state <state>`, with `waiting on you` as
`blocked`, `running` as `working` and `idle` as `idle`, each time that state
changes and never per frame, and `herdr pane release-agent` on the way out,
since herdr keeps the pane's agent after the TUI exits until told. The agent
label is `omh`, one herdr does not know: a known label (`hermes`) would tie
the report to herdr's own Hermes process and screen detection. The binary is
an absolute `HERDR_BIN_PATH` or `herdr` on PATH, the person's own; the verbs
and flags are fixed and only the binary and pane id come from that
environment, with no text from the session. One call runs at a time on a
worker thread, so the loop never waits on herdr, and only the newest waits
behind it (a later change replaces it, and the release replaces any report
and stops the one in flight); each call gives up after 1 s and fails without
a word (no herdr, a dead socket, a timeout), and an exit waits at most 2 s
before it stops the release. herdr's CLI reaches herdr over its own local
socket: no network call. Outside herdr nothing is spawned. No session id is
sent: herdr keeps one only from its own `herdr:*` sources.

The gateway child does not get the pane's `HERDR_PANE_ID`; herdr's CLI and
skill still work there, without a current-pane default. herdr drops the same
one name for its own pane-less popups. Where the gateway runs, herdr's Hermes
plugin (gated on `HERDR_ENV=1` and that id) would otherwise report a
`herdr:hermes` session for the pane, and herdr then refuses the TUI's own
reports from then on (measured on herdr 0.9.5: the pane stayed at `working`,
or left the list); a gateway daemon started from the child would also keep the
pane's id after the pane closed.

## herdr-core (the Herdr app)

The Herdr desktop app runs its terminals in herdr-core (`hc`), which sets
`HC_TERMINAL_ID` (not `HERDR_ENV`/`HERDR_PANE_ID`) and counts a pane as an
agent only from the program's own OSC 7501 Program Status reports; the app
rings and posts its notice when one says `done` while the person looks
elsewhere. Where `HC_TERMINAL_ID` is set, or anywhere with
`OMH_TUI_PROGRAM_STATUS=1` (never with `=0`), the TUI writes the state its
title shows as `ESC ] 7501 ; state=<word>:app=omh ST`: `working` as the state
turns `running`, `blocked` with `:kind=permission` (an approval), `:kind=auth`
(a password or a secret) or `:kind=question` (anything else) while a request
waits on the person, and `done` once either ends; each time that changes and
never per frame. Idle before any report says nothing, so a launch with no turn
yet is not called finished. It never sends a `msg`, so no session text leaves
the TUI. The way out, and a Ctrl+Z suspend, write `state=clear` once something
was reported, so the pane back at its shell is no agent. It is state, not a
ring: `OMH_TUI_BELL=0` leaves it on.

## Restarting Hermes' gateway

`/gateway restart`, typed by the person or offered once after an update (see
Restarting after `omh update`), restarts Hermes' gateway
(`src/tui/gateway_restart.py`, in INVARIANT 1's `PROCESS_SPAWN_ALLOWLIST`);
`/gateway` with anything else goes to Hermes as typed. It is offered only
attached to a shared gateway, with a session to reattach to. It first asks in the slot, naming what the gateway's record
(`gateway_state.json`, read as the bot board reads it) says the restart
affects: the profiles it serves, the messenger platforms connected to it, the
work it runs (turns and cron jobs), and this session's own turn. For a gateway
a custom supervisor runs (`--external-supervisor` in its recorded argv) that
running work finishes first, up to `HERMES_RESTART_AFTER_TURN_TIMEOUT` when
it is set, else `agent.restart_after_turn_timeout` read from the gateway
home's `config.yaml`, as Hermes reads them; any other gateway drains the same way
if Hermes' own systemd or launchd service runs it (Hermes sends it SIGUSR1,
which its argv does not show), so the slot says the drain depends on a service
running it, and otherwise the work is interrupted. Without a live record it
says who else uses the gateway is unknown. In a named profile the shared
gateway serves it offers two restarts: that profile alone (Hermes re-serves it
inside the shared process at once, so the profile's running turns stop now;
new OMH code is not loaded) and the whole gateway (`-p default`, as Hermes'
Desktop addresses that process), which the drain line names.
Nothing runs unless the person picks one. Then it runs Hermes' own command as
Hermes' updater runs it, `<HERMES_PYTHON> -m hermes_cli.main -p <profile>
gateway restart --yes --detach`, with the interpreter and import path the
launcher handed the TUI and without Hermes' gateway markers, in a session of
its own, stdin closed and its output in an unnamed temporary file (unlinked
as it is created) of which only the last lines are read back, into memory.
Hermes decides the rest (the service manager, the drain, a profile its shared
gateway serves); the TUI signals no gateway and kills no process. While the
command runs, however long, the TUI respawns no gateway child, and sends
nothing that calls the gateway except `/stop` (what else the person sends
goes back to the composer; Esc and Ctrl+C still interrupt); past 180 s it
says once that it still waits. Once the command succeeds it reattaches to the
same session as a respawn does, outside the respawn's limit, trying a gateway
that is not answering, or not resuming, again each second for up to 60 s; the
composer's draft stays and nothing is sent again. Exit 0 alone is not taken
for a restart: only a changed owner epoch says the gateway is back, and
otherwise Hermes' own last lines are shown. It says the gateway now runs the
newer OMH only when the gateway's recorded start had preceded the plugin
bundle's install before the restart and no longer does after it. A failure
says Hermes' words and the command to run instead.

## Restarting after `omh update`

`omh update` moves `<installer root>/current` and leaves a running TUI on the
generation it started from. A TUI that runs from an installer generation reads
that link at most every 5 s (`src/tui/generation_watch.py`: one `readlink`; once
it differs, also the update's state file; no network call, nothing written). A
move counts only once that file names the generation active: the pointer moves
before the update has finished, and a failed update moves it back and deletes
that generation. Then the info line says `restart to update`.

For a TUI launched by `omh`, a valid `OMH_TUI_RELAUNCH_MODE` overrides
`relaunch_on_update` in `<omh_home>/tui/theme.json`. If neither is valid,
`prompt` is the default. It asks once per update, with Not now first.
`auto` skips the question and requests the same restart. With `never`, the
launcher supplies no relaunch marker path and the TUI shows only the hint.

The question and both kinds of restart wait for the same conditions to clear.
These include a running turn, one about to start (the TUI's own `continue`, Hermes'
queued redirect), a `/compress`, a session switch, what the session waits on
between turns (background processes that wake it, delegated children), a `!`
line or a slash command still out, Hermes' gateway restarting, another open
question, an open pager or picker, and what the person typed or queued. A `/bg`
or `/btw` answer still out does not delay a restart. The farewell and, in
`prompt` mode, the question warn that the answer will not appear after restart.
If the pointer moves back, the TUI closes the question or cancels a pending
restart and says so.

The TUI restarts nothing itself. It creates the marker `omh` named
(`RELAUNCH_FILE_ENV`, in `omh`'s private launch directory, opened `O_NOFOLLOW`,
mode 0600, holding `plan` in plan mode and otherwise empty) and exits
`RELAUNCH_EXIT` through its normal shutdown, so the terminal is handed back as
at any exit. Plan mode carries over; yolo the TUI set goes off, as at any exit. A session
reopened this way never sends the `continue` a resume can send: the person asked
for an update, not a turn, so a notice names what is left instead. The `omh` waiting on it then starts
`<installer root>/current/venv/.../python -P -m omh.cli` with its own homes,
scope and profile and `--resume <id>` (`src/commands/bare_launch.py`, in
INVARIANT 1's `PROCESS_SPAWN_ALLOWLIST`), and holds its own generation until
that exits. A 78 without the marker is an ordinary exit code. A new TUI is not
told to restart again: the generation it runs is the one `current` names.
`UPDATED_ENV` in that launch makes the new TUI say in one line, asking nothing,
that the shared gateway still runs older OMH plugin code and that `/gateway
restart` loads the new code. It never restarts the gateway itself. Each such restart leaves
one waiting `omh` holding its generation until the session ends.

## Coming back after a closed terminal

Every TUI that takes a stored session records it in
`<omh_home>/tui/live-sessions.json` (`src/tui/live_sessions.py`, schema
`omh_tui_live_sessions/v1`, written 0600, at most 64 entries): the session id,
the Hermes home it runs in, the folder, the terminal it runs in as `NAME=value`
of the first terminal variable set (`OMHER_TERMINAL_LINK`, `CMUX_SURFACE_ID`,
`HERDR_PANE_ID`, `HC_TERMINAL_ID`, `ITERM_SESSION_ID`, `TERM_SESSION_ID`, `KITTY_WINDOW_ID`,
`WEZTERM_PANE`, `WT_SESSION`, `OTTY_PANE_ID`, `TMUX_PANE`; only read, no
terminal's own files are written), the pid and boot of each TUI that holds it
open, and how the session ended. Nothing said in a session is recorded, and nothing leaves
the machine.

A session the person left is closed: `/exit`, Ctrl+D, a normal close, `/new`
or `/resume` moving away, a relaunch for an update. It never reopens by
itself. A terminal hang-up (SIGHUP), SIGTERM, SIGBREAK, an uncaught crash, or a
TUI whose process is gone (killed, power loss: a different boot or a pid that
no longer runs) is dropped. `resume-pending` beside the record exists while a
dropped session waits, and `live-pids` holds, on one line, `b:` and the boot
its writer ran on (spaces removed, `-` when unknown; on Linux the kernel's boot
id verbatim) and then the pids of the TUIs recorded as running, so a TUI killed
outright shows before anything sweeps it. A line whose first word lacks `b:`
was written by an older OMH and holds pids only; the shell hook reads every
word of it as a pid. A dropped session reopens once: the reopen marks it
`resumed` under the record's lock before Hermes opens it, so a resume Hermes
refuses is not tried again.

A bare `omh`, on by default, reopens the session this terminal dropped, or
else, outside omher, the newest one dropped in this folder, within 72 hours, in
a Hermes home this launch opens: the one Hermes' launcher picks (`-p NAME`'s
profile, `-p default` the root, else the sticky `active_profile`, else the
resolved home) and the TUI's own runtime home when this launch can open it now
(its root files read as UTF-8, and the root config names no messaging token
under `platforms:`). That is checked read-only, before anything is claimed, and
only when a session of the own home is the one that would win here; the home
is built or refreshed only after the claim picked such a session, so a launch
that reopens a shared session, or none, leaves the own home's files as they
are. An own-home winner this launch cannot open is passed over, and the claim
chooses among the shared homes. When another launch takes the session that
would have won first, the launch looks once more. A session in any other home is left for a launch that opens there. Should the claimed home still fail to open
after the claim, the claim is given back (the session is dropped again and
`resume-pending` re-armed) and the launch claims again among the shared homes
only; with nothing there a new session opens. The id is never sent to
another home. It runs at once, in the home it was
recorded in, as `omh --resume <id>` would, and says so in one stderr line naming the session
and `omh --new`. A session nothing was said in is skipped (Hermes keeps no
such session). It applies only on a terminal and only when the launch names no
session of its own (`--resume`, `--continue`). Off switches:
`omh --new` for one launch, `OMH_AUTO_RESUME=0` for one shell, and `omh
auto-resume set --mode off` (`auto_resume.mode` in `setup-profile.json`;
absent is on). `omh auto-resume status` shows the mode, the shell hooks and the
dropped sessions waiting, naming each terminal variable without its value.

A new terminal reopens it too only after an explicit opt-in: `omh auto-resume
shell install [--shell zsh|bash|powershell] [--dry-run]`. It appends one block between `# >>> omh auto-resume >>>`
and `# <<< omh auto-resume <<<` at the end of `${ZDOTDIR:-$HOME}/.zshrc`,
`~/.bashrc`, or PowerShell's current-user profile (`src/tui/shell_hook.py`),
written through a temporary file and a rename with the file's mode kept; a
symlinked rc is written at its target only when that is inside the home. `omh
auto-resume shell remove` deletes exactly that block, and a file the block was
appended to comes back byte for byte. The block, in an interactive shell where
none of `OMH_AUTO_RESUME_DONE`, `HERMES_SESSION_ID`, `OMH_TUI_SESSION_FILE`
and `CI` is set, exports `OMH_AUTO_RESUME_DONE=1` (a nested shell does
nothing) and looks with the shell's own builtins for `resume-pending`, or for
a pid in `live-pids` that no longer runs (`read`, `kill -0`; PowerShell
`Get-Process`), so no process starts while nothing waits and every recorded
TUI still runs. Where `/proc/sys/kernel/random/boot_id` can be read (Linux),
the zsh and bash blocks also wake when it differs from the boot `live-pids`
recorded, so a pid the new boot reused does not hide a TUI the reboot ended.
macOS has no boot source a builtin can read, and the PowerShell block keeps the
pid check too: after a reboot that hands a recorded pid to a live process, the
hook stays quiet, and a later terminal, once that pid is gone, or a bare `omh`
(which sweeps by boot) reopens the session. `kill -0` also fails for a pid
another user now holds; that wakes the hook too, and `shell-start` finds
nothing and exits 0 at once. The file lists only this user's TUIs, so that
takes a recycled pid. When one holds and `omh` is on PATH, the first prompt runs
`omh --omh-home <home> auto-resume shell-start`: zsh from its first
`zle-line-init`, kept out of the history by a one-shot `zshaddhistory` hook
that changes no history option, bash from its first `PROMPT_COMMAND` with both ends
on the terminal (each then unhooks itself, leaving the rest of
`PROMPT_COMMAND`), PowerShell at the end of the profile in the console host.
The zsh and bash blocks are written with LF line ends in a CRLF rc too, which
keeps its own bytes. `shell-start` checks the policy, the terminal and the same
variables again, then reopens this terminal's dropped session in place with
the same line, or exits 0 at once; it never asks anything. Unlike a bare
`omh`, it does not take a same-folder session recorded under another
terminal's key while this terminal has a key of its own.

omher starts each `omh` terminal with `OMHER_TERMINAL_LINK=<linkId>` and
`TERM_PROGRAM=omher` and no arguments, so a bare `omh` there reopens by that
link alone and never by the folder another omher terminal shares. Its Shell
terminals get the same variable, so an `omh` the person types in one does the
same. A tmux started from such a Shell inherits that row's link in every pane
it opens, and as the link comes first in the order above, ahead of
`TMUX_PANE`, all of its panes name the same omher terminal: the same
precedence that makes every tmux pane in one iTerm2 tab share its
`ITERM_SESSION_ID`.

## The diff pager (`/diff`)

`/diff` (`unstaged` by default, or `/diff staged` / `/diff unstaged`) opens a
read-only local pager over the active session's explicitly reported workspace
(`cwd` from `session.create` / `session.resume` result or matching
`session.info`; never `os.getcwd()` or launcher env fallbacks). Unsupported
arguments are refused locally without invoking Git or sending to Hermes.

All Git reads run off the input thread (`DiffReader`, single daemon thread
`omh-diff-reader`) with a stripped `GIT_*` environment (`GIT_OPTIONAL_LOCKS=0`,
`GIT_TERMINAL_PROMPT=0`, `GIT_NO_LAZY_FETCH=1`, `GIT_ATTR_NOSYSTEM=1`,
`GIT_PAGER=cat`, `LC_ALL=C`). Each call sets its working directory explicitly
and disables fsmonitor with `-c core.fsmonitor=false`. Diff calls suppress
color, external diff commands, text conversion, rename detection, and submodule
diffs. The Git calls share a 3-second deadline; output is capped at 512 KiB
and 4,000 lines. Unstaged queries refuse a `filter.*.clean` or
`filter.*.process` driver that the worktree's attributes bind to a tracked path
before running `git diff` (the binding is read with `ls-files`
`:(attr:filter=<name>)`, which runs no driver). A driver configured but bound to
nothing, such as a global Git LFS install, does not refuse. The pager never runs
`git status` or reads untracked file contents, and strips terminal escape
sequences via `clean_text`.

## Job control, and what OMH does not do

Ctrl+Z stops the process group, the gateway child with it, as Hermes' own CLI's
Ctrl+Z does, and fg continues both; a shared gateway, which is not in that
group, goes on. Stopped for longer than the shared gateway waits on a send (30
s) while it streams a turn, the child is dropped as a stalled peer, and at fg
the TUI spawns it again and resumes the session, as after any lost connection.
OMH itself still makes no LLM call; every model call, and every other network
call the gateway makes, is Hermes'. This is a foreground terminal the person
launched, not a background runtime, a transport bot, or a third process bridge:
the child relays one terminal's frames and executes nothing; a gateway it
started is Hermes' own, which exits once idle.

## Frame language

Moved verbatim from `AGENTS.md` (Coding Style).

- The OMH TUI and CLI frame is English for everyone: TUI labels, key hints,
  picker rows, TUI notices and CLI output. Never switch it by the language of
  the conversation or of text a model or a person wrote. That text keeps its
  own language; the frame around it does not follow. The only exception is
  the explicit `--language` / `OMH_LANG` opt-in above. Chat and messenger
  reply copy (`src/wrapper/localized_copy.py`) is a separate surface. It
  follows the person's message and is not covered by this rule.
