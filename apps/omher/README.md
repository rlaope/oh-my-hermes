# omher

omher is a desktop app for your Hermes bots, on macOS, Windows and Linux. Each Hermes profile is one bot. Each bot has one main
chat, and the app shows what that bot is doing in its other sessions (Slack, Discord, Telegram, cron)
read-only. Work happens in threads under a bot: right-click a bot for "New thread · <bot>", or let the bot open
threads itself when a request splits into separate tasks. Each thread row shows its live state (running, needs you,
done, failed) and the marks of whoever works in it (Hermes, or a harness it handed work to such as Claude Code or
Codex); its x archives the thread in Hermes, never deletes it. Under the bots, **Rooms** hosts Multi-Bot Rooms directly in the sidebar, and **TERMINALS** is an optional terminal pane listing the shell sessions
you start yourself (a plain Terminal running your login shell, or any CLI you choose such as Claude Code or Codex) in a 3-tier
**Device → Folder → Session** tree (This Mac, connected SSH remotes, and `~/.ssh/config` hosts); each row carries the
bare official mark of the CLI running in it. `TERMINALS` is a terminal convenience alongside your Hermes bots — omher's core value is managing your Hermes bots, work threads, Multi-Bot Rooms, and live `/dag` plans. Switch sidebar focus between `All`, `Spaces`, and `Agents`, pin the 36px
Space Rail, or press `⌘P` (`Ctrl+Shift+P` off macOS) for the Goto quick switcher. Above the bots, Tasks lists open
issues and pull or merge requests read-only through your own `gh` or `glab`, and starts a thread from one; Linear shows
a connect screen. Ctrl+` opens a bottom terminal panel running your own login shell in the open thread's folder. It is
part of this repository but is not part of the `omh` Python package.

- Boundary: [`docs/OMHER-BOUNDARY.md`](../../docs/OMHER-BOUNDARY.md).
- Design contract: [`DESIGN.md`](DESIGN.md) (desktop UI tokens, solid-matte surface rules, brand marks, contrast floors).
- Bridge protocol: [`docs/omher/api.md`](../../docs/omher/api.md).

When Hermes sends a public progress update during a turn, the main chat and threads show it as a separate
live note, not part of the final reply. Raw Hermes reasoning stays hidden. These notes are not reconstructed
when the app reloads chat history. Hermes controls whether it sends them (`display.interim_assistant_messages`).

### Hermes v1.0.0 capabilities

When connected to Hermes Agent `v1.0.0` or newer (with automatic fallback on older versions), omher also surfaces:

- **Hermes Cloud machines** (Settings › General, TERMINALS 3-tier tree, and `⌘N` device rail): auto-discovers logged-in Cloud machines over your local gateway loopback API, with one-click Wake and Connect ([rule 88](../../docs/OMHER-BOUNDARY.md)).
- **Live Multi-Bot Rooms member editing**: add or remove bots in an existing room without losing history, guarded by revision fencing ([rule 89](../../docs/OMHER-BOUNDARY.md)).
- **Connections** (Settings › Connections): one read-only list of what the bots and this computer are signed in to, with what needs you first, one detail per service and Check again; it starts no bot, unlocks nothing and is not on a phone ([rule 122](../../docs/OMHER-BOUNDARY.md)). **Site logins** of a running bot, from the same page: add, change and remove the logins its Hermes fills in, and turn 1Password or Bitwarden on or off, unlock and lock it; omher keeps no copy. Recent use, read from the bot's chat history when you open it, says when a login was last filled in and on which site ([rule 124](../../docs/OMHER-BOUNDARY.md)).
- **Model keys** of a running bot (Settings › Connections): save, replace or remove the key its Hermes keeps for a model provider, with the address it is sent to beside the field. omher keeps no copy, never shows a saved key and does not try it ([rule 126](../../docs/OMHER-BOUNDARY.md)). **App keys**, from the same page: add an app by its address and set its key; an address that Hermes would fill a stored key into is refused ([rule 127](../../docs/OMHER-BOUNDARY.md)).
- **Unified live MCP management** (Apps page): live per-server runtime badges, non-catalog configured servers, safe tool-probe `Test`, and `Reload MCP` ([rule 90](../../docs/OMHER-BOUNDARY.md)).
- **Launch at login & subagent delegation controls**: cross-platform background tray startup (Settings › General › System) and profile-wide active subagent roster with Pause/Resume spawns ([rule 91](../../docs/OMHER-BOUNDARY.md)).
- **Your computer (remote agents)** (opt-in, default **Off**): lets connected remote or Hermes Cloud agents ask to run tools on this computer through omher's Rust execution authority with per-action consent cards, single-use/chat-scoped grants, stripped secret env vars, and an instant **Revoke all & Stop** kill-switch ([rule 92](../../docs/OMHER-BOUNDARY.md)).

## Install

**One command.** It installs Hermes Agent and oh-my-hermes if they are missing, then omher
(macOS, Windows and Linux x86_64). Download buttons are on [omher.app](https://omher.app/).

```sh
curl -fsSL https://omher.app/omher | sh
# same as: curl -fsSL https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh | sh -s -- omher
```

```powershell
irm https://omher.app/omher.ps1 | iex
# same as: & ([scriptblock]::Create((irm https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.ps1))) omher
```

The installer copies omher into `/Applications` (or `~/Applications`) on macOS, runs the Windows installer
silently for your user, and on Linux puts the AppImage at `~/.local/bin/omher` with an app menu entry. `OMH_WITH_HERMES=0` skips installing Hermes; `OMH_WITH_DESKTOP=0` skips the app.
Without `omher` the one-liner installs only the `omh` command, as before.

![The omher desktop app in dark mode: a bot list on the left, and a chat with the bot Kami that reports a nightly digest from Discord, picks up a Slack thread about 502 errors, runs four steps and answers with the fix](../../assets/omher-in-use-dark.webp)

**If you install the app first**, it checks for Hermes on its first launch. When Hermes is missing it shows
"omher needs Hermes and oh-my-hermes" with an **Install** button that runs the same one-liner without the app
(`OMH_WITH_DESKTOP=0`), shows the output, and opens your bots when it finishes. omher needs Hermes only; OMH comes
along because the installer sets both up. This is the only program omher runs besides its bridge
([boundary rule 12](../../docs/OMHER-BOUNDARY.md)).

### Download

omher is open source and ships as plain installers on the
[GitHub Releases page](https://github.com/rlaope/oh-my-hermes/releases?q=omher&expanded=true) (tags `omher-v*`).
There is no App Store build. It runs on [Hermes Agent](https://github.com/NousResearch/hermes-agent) on the same
machine and finds Hermes' Python on its own (see "Where omher looks for Hermes" below); when it finds none, the
first launch offers to install it, as described above.

**macOS (11 or later).** Install with the one command, in Terminal:

```sh
curl -fsSL https://omher.app/omher | sh
```

This is the way to install on a Mac, and the macOS buttons on omher.app copy this line instead of downloading a
file. omher is ad-hoc signed, not notarized, so a `.dmg` downloaded in a browser is stopped on first launch with
"Apple could not verify omher is free of malware". `curl` sets no download flag, so the command's copy opens
without that prompt.

If you already downloaded `omher-<version>-macos-arm64.dmg` (Apple Silicon) or `-macos-x64.dmg` (Intel) from the
releases page and dragged omher into Applications, allow it once:

- **macOS 15 (Sequoia) or later:** close the warning, open **System Settings › Privacy & Security**, scroll down
  to Security and click **Open Anyway** next to omher, then **Open** when the warning comes back. Right-click ›
  Open no longer gets past the warning on these versions.
- **macOS 14 or earlier:** right-click omher in Applications, choose **Open**, then **Open** again.

After that it opens normally. The same thing in one Terminal line, which also helps when macOS says the app
"is damaged":

```sh
xattr -dr com.apple.quarantine /Applications/omher.app
```


**Windows 10/11 (x64).** Download `omher-<version>-windows-x64-setup.exe` (installs for your user, no admin) or
the `.msi`. The installer is not code-signed, so SmartScreen may say "Windows protected your PC": choose
**More info**, then **Run anyway**. The installer fetches Microsoft's WebView2 runtime if it is missing.

**Linux (x86_64).** Download `omher-<version>-linux-x64.AppImage`, make it executable and run it:
`chmod +x omher-*.AppImage && ./omher-*.AppImage`. It needs WebKitGTK 4.1 and FUSE 2 (`libfuse2`; Ubuntu 24.04
calls it `libfuse2t64`), which most desktops already have. A `.deb` is on the same release. The in-app update
button replaces the AppImage in place; a `.deb` install is updated by installing the next `.deb` by hand.
Details and troubleshooting: [`docs/omher-linux.md`](../../docs/omher-linux.md).

Check a download against `SHA256SUMS.txt` on the same release:
`shasum -a 256 <file>` (macOS), `sha256sum <file>` (Linux) or `certutil -hashfile <file> SHA256` (Windows).

### Where omher looks for Hermes

1. `OMHER_HERMES_PYTHON`, if set (any Python that can import Hermes).
2. `HERMES_HOME/hermes-agent/venv` (then `.venv`), if `HERMES_HOME` is set to a home of your own.
3. The Hermes desktop app your `hermes` command belongs to (macOS and Linux): the app keeps
   `~/.local/bin/hermes` a link into itself, and omher reads that link.
4. The installer's default home: `~/.hermes/hermes-agent/venv/bin/python` on macOS and Linux,
   `%LOCALAPPDATA%\hermes\hermes-agent\venv\Scripts\python.exe` on Windows.
5. `Hermes Agent.app` in `/Applications` or `~/Applications` (macOS), if it never made that link.

### No Hermes here: connect to a server

If Hermes runs on a server you reach over SSH, nothing needs to be installed on this computer. On the first screen pick
**Connect to a server (SSH)**, choose a host from `~/.ssh/config` or type `user@host` (key or ssh agent login only),
press Check to see the server's bots, then Connect. omher saves `~/.omher/remote.json`, starts no local bridge or
Python, and keeps one `ssh` link (the same one Remote machines uses) to that server's own omher bridge, reconnecting
when it drops. Settings › General › Server has Change server and Use this computer, which deletes the file.
Terminals stay this computer's own, apart from a terminal opened on that server itself (rule 68); handing a bot a folder here and remote machines are off. `BOUNDARY.md` rule 47.

### Remote Web Mode (mobile browser & PWA)

omher includes an opt-in Remote Web Mode (`apps/omher/remote/server.mjs` and `relay.mjs`) so you can reach your running
omher instance from a phone or tablet browser and install it as a standalone `omher` PWA (over a tunnel such as
Cloudflare Tunnel or Tailscale; the web server itself listens on this computer only).

> **Without Cloudflare Access there is no sign-in.** With `OMHER_ACCESS=off`, which Tailscale needs today, the web server
> gives the page and its token to everyone who can open the address. They can read the chats, talk to the bots and approve
> what a bot asks to run on your computer. So use Tailscale Serve only in a Tailscale network that is yours alone, share
> this computer with nobody there, and never turn on Tailscale Funnel, which puts the address on the public internet.

- **Coexist or headless host**: launch the desktop app with `OMHER_REMOTE_RELAY` (and `OMHER_REMOTE_COEXIST=1` to keep
  the desktop window open alongside a hidden `"remote-host"` webview). Phone clients authenticate via a bearer token or
  Cloudflare Access JWT; per-request CSP nonces guard the injected bootstrap, and `window.__OMHER_PHONE_TOKEN__` is
  deleted immediately after capture ([rule 113](../../docs/OMHER-BOUNDARY.md)).
- **A page for bots only**: every browser at the remote address, on a computer too, gets the phone's own page
  (`src/phone`, built by `vite.phone.config.ts`) and not the desktop page. It has four things:
  the bots and their chats and threads, what needs your answer, Rooms to read and reply in, and settings. Terminals,
  coding agents, files, diffs, previews, accounts and bot setup stay on the computer. Opening the page starts, stops or
  resizes no terminal there. A web link opens in the browser and pictures, video and sound show in the chat; any other
  file a bot sent opens on the computer. Bots of a computer you connected over SSH show in the
  list too; omher on the computer makes that connection.
- **Logins and codes**: typing a site login or a one-time code on a phone is coming soon. For now you enter them on the
  computer, whichever way the phone comes in, and no notice about them goes to the phone. While omher is open on the
  computer, the phone says that a bot waits for one, not for which site. A password manager's password, a skill's key and
  the sudo password are always entered on the computer ([rule 121](../../docs/OMHER-BOUNDARY.md)).
- **An allow list**: a phone may use only the commands and bridge ops that `remote/phone-allow.json` names, each group
  with its reason. Everything else is refused by the web server, by the app and by the bridge, a new op too. A phone
  cannot allow a command for good, turn approvals off (`/yolo`, `/approvals`), give a goal a shell check
  (`/goal gate`) or pick a folder. The slash commands it has are `/new`, `/clear`, `/stop`, `/status`, `/usage`, `/help`,
  `/undo`, `/context`, `/title`, `/btw`, `/deny`, `/compress` and `/goal` with plain words, `status`, `show`, `pause` or
  `clear`; a bot's skills work by name. Everything else, a new Hermes command too, is for the computer. It writes in a
  bot's chat and threads, not in a chat you opened in a folder. A login, code, key or password a bot asks for is entered
  on the computer. It can still have a bot run things: by asking in a chat,
  where a bot can also be asked to add an automation, and by allowing a command once or for the session. Give the
  address and sign-in only to people you would let do that ([rule 113](../../docs/OMHER-BOUNDARY.md)).
- **Notifications**: self-hosted Web Push tells of a bot's approvals, questions, failures and finished turns, and a tap
  opens that chat. No third-party webhooks ([rule 114](../../docs/OMHER-BOUNDARY.md)).

## Command line

The omher binary answers a few read-only commands, so an agent or a script can ask what runs without opening the
window. They never start the app, the bridge or anything on the network, and write nothing
but what `omher theme` is asked for: a drawing of a theme, and which theme is in use
([boundary rule 80](../../docs/OMHER-BOUNDARY.md)).

```sh
omher ls [--json]        # TERMINALS sessions: link id, state, CLI, title, folder (--json adds wait_kind, written_at, stale)
omher status [--json]    # counts by state, SSH peers, custom agents, whether the app runs
omher open <link id>     # or omher://terminal/<id>: asks the OS to open that terminal in omher
omher theme help         # terminal themes: list, check, preview, apply, undo
omher --skill            # the full manual for agents: every command, its JSON fields and exit codes
omher help               # short usage
```

Exit codes: 0 ok, 1 read error, 2 usage error (`omher theme help` lists its three more). `ls` and `status` read only omher's own owner-only files under
`~/.omher` (the TERMINALS status files, `peers.json`, `custom-agents.json`), and of a terminal only what its status
file already holds for bots; never its output, a command or a dialog's text. Status files are kept on macOS and Linux
only, so `ls` is empty on Windows. Typing into a terminal is not a command here: a bot asks through its
`omh_omher_terminal` tool and only your Allow types it.

Where the binary is: `/Applications/omher.app/Contents/MacOS/omher` (or under `~/Applications`) on macOS,
`~/.local/bin/omher` (the AppImage) on Linux, and `omher.exe` in the folder the Windows installer chose for your
user (under `%LOCALAPPDATA%`). The Windows build is a windowed program, so its output shows when redirected
(`omher ls --json > out.json`, or read by a script) rather than in an interactive console. omher puts nothing on
your `PATH`; adding an alias or a link to it is your choice.

## Architecture

```
UI (React in a Tauri window)  ⇄  bridge (Python, loopback WebSocket)  ⇄  the person's own Hermes gateway
```

- **UI** (`src/`): talks only to the bridge, through the protocol in `src/lib/protocol.ts`.
  Published for other clients (preview): [`docs/omher/api.md`](../../docs/omher/api.md).
- **Shell** (`src-tauri/`): starts the bridge with Hermes' own Python, reads its `OMHER_BRIDGE_READY` line,
  hands the UI a `ws://127.0.0.1:<port>/?token=<random>` URL, and stops the bridge when the app exits. If the
  bridge cannot start, the UI shows the error with a Retry button; if the reason is that Hermes is missing, it
  shows the first-run Install screen instead (`src-tauri/src/setup.rs` holds its one fixed command). A bridge that
  dies after it was ready is started again on a new port, up to five times in a row after quick deaths (waits of
  0.5 s, 1 s, 2 s, 4 s, 8 s); a sixth quick death in a row shows the error in a bar with Retry, over nothing else,
  so the app and its terminals stay usable. The UI asks for the new URL when it reconnects.
- **Bridge** (`bridge/omher_bridge.py`): uses Hermes' `connect_gateway`, one connection per profile. It binds
  127.0.0.1 only and refuses any connection without the launch token.
- **Mock bridge** (`e2e/mock-bridge.mjs`): the same protocol, scripted, for the Playwright tests.
- **Chat bubbles and composer** (`src/chat/parts/`): an answer and a message you sent each carry a quiet copy button,
  shown on hover, that puts only that message's text on the clipboard; a message still held in the steer queue has none
  until it goes out (`e2e/copy-prompt.spec.ts`). In a bot's main chat and its threads, `ArrowUp`/`ArrowDown` and
  `Alt+ArrowUp`/`Alt+ArrowDown` inside the composer do not hijack the input to recall earlier prompts: arrow keys stay
  strictly for caret movement and open pickers (`$` skill, `/` command, `./thread`) (`e2e/prompt-history.spec.ts`).
  With the chat body focused, `Alt+ArrowUp`/`Alt+ArrowDown` still move between your own messages (`e2e/own-nav.spec.ts`).
- **Reading position** returns when you reopen Bot Chat, a thread or a Multi-Bot Room, even after restarting omher.
  If you were reading older messages, omher looks for the same message and restores its position in the window.
  If it has disappeared, omher uses the nearest available scroll position. Stay at the bottom to follow new replies.
  The desktop keeps up to 100 positions in `~/.omher/reading-positions.json`, with a local WebView backup.
  These records contain hashed lookup keys and scroll positions. They contain no message text. If neither store
  is available, positions last only until you close the app.
- **While it answers**: in a bot's main chat and threads, `Enter` or Send steers a plain-text follow-up into the
  running answer at once, while `Ctrl+Enter` queues it locally for the next turn without interrupting (when idle,
  both send normally; unlike the OMH TUI, where `Ctrl+Enter` sends the oldest queued prompt now). A queued message
  appears muted with a clock mark and send-now, edit, and delete controls, and goes out after the turn in FIFO order;
  `/` commands, attached files, a Reply there target, or a refused steer also wait in FIFO order and never steer
  (`e2e/steer-queue.spec.ts`, `e2e/thread-steer-queue.spec.ts`). A CLI turn's unread steer is recovered from its
  committed receipt and sent after that turn; a failed or uncertain plain-text delivery shows Send again in the same
  chat. No unconfirmed message is re-sent automatically (`e2e/leftover-steer.spec.ts`).
- **Work log** in Bot Chat and threads reopens under the answer after a restart. It uses the tool calls and
  results already in the visible Hermes history, up to 500 completed steps. Open a filename to see the full
  available path. Same-name files include a folder hint. Each step keeps its elapsed time when omher saw
  Hermes report its completion and duration. The last 4,096 measurements on this computer live in
  `~/.omher/tool-durations.json` as hashed identifiers and milliseconds. Older steps and calls completed
  while disconnected can have no time. Omher never estimates one from adjacent messages.
  The approval prompt shows the command when Hermes
  supplies one. Use **More approval options** for session access when offered, or to inspect the OMH rule
  behind a plugin request. With the prompt focused, 1 denies, 2 allows once and 3 allows for the session
  when that choice is available. When Hermes proposes several scheduled jobs at once (v1.1.0), the card lists
  them with a checkbox each: only the ticked ones are saved. From this version on, omher also
  keeps up to 2,048 confirmed approval choices on this computer in `~/.omher/approval-history.json`. An old
  command with no recorded choice shows the step alone. The file contains no command text or usable permissions.
  Reopening a receipt never reruns a command or accepts a request ([rule 101](../../docs/OMHER-BOUNDARY.md)).
- **Quitting during work.** If the Hermes gateway stays up, it keeps running the turn. Reopening Bot Chat
  or a thread shows the completed steps it can match to that turn. A request still waiting on you returns
  with its original choices and deadline. After the answer, omher checks that conversation once for work
  finished while it was away. If the gateway itself stopped, a lost turn stays paused for your review.
- **Voice** (`src/chat/voice/`, `e2e/voice.spec.ts`): in a bot's main chat and its threads the composer has a
  microphone. Press it to record in omher's own window (a dot and the time show while it records), press it again or
  Enter to stop, Cancel or Escape to throw the recording away; it stops by itself after 3 minutes or 20 MB. The bot's
  own Hermes turns the recording into text (`POST /api/audio/transcribe` on its gateway), which goes into the draft at
  the caret like typed text, undo included, and is never sent by omher; a quiet line then names the provider Hermes
  used, or says no speech was heard. An answer has a speaker beside its copy button: Hermes reads the answer's text
  aloud (`POST /api/audio/speak`), in parts of at most 1500 characters so a host without ffmpeg still reads all of it,
  up to the answer's first 20,000 characters, played here with Stop. Stop, starting another answer, switching chats or
  closing the chat ends what plays and asks for no later part (one already asked for is made by Hermes and dropped
  when it arrives); while the microphone records or waits for its transcript, read aloud is off. Before the first use
  per bot a notice says where the recording or the text goes and which provider the bot's config names (Hermes'
  default text-to-speech, `edge`, is Microsoft's online service); Continue is remembered on this computer, Escape is
  Cancel. The bridge sends both requests to the bot's own gateway on loopback with a one-use ticket. omher keeps no
  recording and no audio; a transcript stays in the box like anything typed until it is sent or cleared, and read
  aloud sends only the answer already in the chat. A Hermes whose gateway listens over https is not used for voice
  (omher has no TLS client for it). A bot on another computer and remote-only mode have voice off with the reason. On macOS the
  first press brings up macOS' own microphone dialog; on Windows, WebView2's; on Linux see
  [`docs/omher-linux.md`](../../docs/omher-linux.md). `BOUNDARY.md` rule 54.
- **Browser steps and their screenshots** (`src/chat/activity/browserSteps.ts`, `e2e/browser-steps.spec.ts`): in a
  chat's step list ("Worked for … · N steps") a bot's `browser_exec` step reads as the label the bot wrote for it
  ("Opening the shop's login page"), or "Used the browser" when it wrote none; a `browser_cdp` step as "Ran browser
  command" and its CDP method; a page dialog as accepted or dismissed; a saved login as what was done (filled, saved,
  a code entered). The code, the CDP params, the text typed into a dialog and the calls' results stay in the bridge,
  in the main chat, a subagent's step and the Plans session view alike; a label keeps the bot's own words with
  secret-shaped text masked. When Hermes names the screenshot a browser or computer-use step captured, the bridge
  reads that file at the step's end (Hermes' default capture file is overwritten by the next capture), only from the
  bot's own `cache/` and `image_cache/` folders and its own browser-harness tmp folder, as a regular PNG, JPEG, GIF or
  WebP of at most 5 MB with one name, reached through no link, and the step's row shows a small thumbnail that opens
  the image full size. A bot whose `cache/` (or `image_cache/`) folder is itself a symbolic link shows no
  screenshots: such a folder is not read through. The page keeps the newest 8 a chat and 16 in all, in memory only:
  after the app reloads, and for a chat read back from Hermes, the steps have no screenshot. For a bot on another computer that computer's bridge
  reads the file and sends it over the SSH link, checked again here. There is no live view of the browser: Hermes
  sends no stream of the page and no address or title, so omher has nothing to show while it works.
  `BOUNDARY.md` rule 53.
- **New bot** (`src/addbot/NewBot.tsx`, BOUNDARY rule 44): the sidebar `+` › New bot lists oh-my-hermes' bot
  templates (`omh --hermes-home <root> profile bot-templates --json`, through rule 43's `omh` runner) beside No
  template; Create checks the name against Hermes' own profile rule and runs Hermes' `hermes -p default profile create
  <name> --no-alias`, and with a template sends the new bot's main chat one `/omh-bot-template` line that the bot
  applies with its own approvals, every schedule paused. Right after the create the bridge runs `omh apply --profile
  <name>`, the one command that turns oh-my-hermes on in a profile; when that fails the gallery, and later the bot's
  page, name the command and wait for Apply template (`e2e/new-bot.spec.ts`).
- **Link chips** (`src/chat/parts/linkKinds.ts`, `e2e/links.spec.ts`): a link in a message shows as the service's mark
  and what it points at, read from the address alone (nothing is fetched): GitHub, Slack, Discord, Google (Docs,
  Sheets, Slides, Forms, Drive, Calendar events and booking pages, Meet, Gmail, Maps, Search), X, LinkedIn, YouTube,
  Notion, Linear, Figma, npm, Jira and Confluence Cloud (`*.atlassian.net`), Sentry, Asana, Todoist, ClickUp and
  GitLab (`gitlab.com`); another page on an Atlassian site is a generic Atlassian chip. A self-hosted Jira or GitLab,
  or a lookalike host, stays a plain link named by its real host.
  An `obsidian://` note link is named the same way but is text: omher opens only web links and messenger threads.
- **oh-my-her, the character's tab in the side panel** (`src/her/`): the right panel's last tab, with its own icon.
  On top, a 3D character, the same one for every bot; under her, her own separate KakaoTalk-style chat room
  (`her.open` + `chat.send` on a dedicated hidden companion session, completely isolated from the bot's main
  chat and thread list). Guided by a companion prompt note, she reads allowed context in the background and replies in
  short casual bubbles with no tool logs rather than editing files or opening work threads. Two models ship beside the page: Nous by
  default (`public/her/nous.vrm`, jet-black bob with angel-ring gloss, retro-futuristic white/black over-ear headphones,
  standing mock-neck collar and white graphic tech jacket) and Kami
  (`public/her/kami.vrm`, spiky jet-black manga hair with white highlights, draped black-and-white layered scarf, dark coat). Both files are built by `scripts/her-model.py`
  from sample models the VRoid Project released for anyone to use, change and redistribute (THIRD_PARTY_NOTICES.md);
  run the script again only to change them. three.js draws the character on a transparent
  canvas that takes no clicks, and loads with the model the first time she is shown. The name at her feet opens the
  character picker (`Picker.tsx`): a search by name over the shipped characters (`characters.ts`, one entry each) and
  the person's own VRM files, which Add a VRM file keeps in this page's IndexedDB (`omher-her`, name and bytes, on
  this computer only, `own.ts`) until they are removed there; a pick switches her at once (the old model's geometry,
  materials and textures are freed) and is kept as `character` in `omher.her` (an older `model` address is read
  until then). A file that cannot load leaves Nous with a short line saying so, and no model at all, or a machine with
  no WebGL, leaves one quiet line in her place and the chat and the app as they were (`vrmRig.ts`, `stage.ts`). Her eyes follow the pointer first, the head later and by less, the chest least, each within its own
  limit; a tremble is ignored, a sweep across the window does not swing the head, and a pointer that rests or leaves
  the window lets her settle back (`motion.ts`). What she does comes from what the app already knows and asks no
  model: resting, listening while you type or the composer's microphone records, thinking while the open bot's turn
  runs, a smile and one nod when it ends, a worried look when it fails, and a look at the chat when something waits on
  you, which a bubble beside her also says (a click opens Needs you) (`mood.ts`). Her mouth moves only with a voice
  that really plays: an answer read aloud (rule 54), from that audio's own loudness (`lipsync.ts`); text alone never
  moves it. Two small buttons fold her away, leaving the chat, and open her options (follow the pointer, reduce
  motion, hide); hiding takes the tab away and Settings › General › Appearance brings it back. Nothing is drawn while
  she is folded, another tab is open, the panel is closed or the window is hidden; at rest she is drawn 15 times a
  second, 60 while something moves (pointer tracking, turns, or TTS lip-sync), at no more than 1.5 device pixels a CSS pixel; and the system's "reduce motion"
  is her default. Her choices live in this computer's `localStorage` (`omher.her`) (`e2e/her.spec.ts`).
- **Remote machines over SSH** (`src-tauri/src/peers.rs`, `src/peers/`, `src-tauri/src/tailscale.rs`): the sidebar `+` › Connect over SSH (or the
  chip under a bot's `omher-peer` reply, or Settings › Remote machines) takes a host from `~/.ssh/config`, an online Tailscale peer's MagicDNS name (`tailscale status --json`, rule 107), or
  `user@host`, checks it and shows the exact `ssh` command, the Hermes found there and its bots; only Connect saves it
  to `~/.omher/peers.json`. The shell runs the person's own `ssh` with a fixed argv (`BatchMode=yes`, so a key or the
  ssh agent only; a host that wants a password is told to run `ssh-copy-id`), copies omher's bridge to the other
  computer's `~/.omher/peer/` (nothing else is written there) and forwards its loopback port. The other computer may
  be macOS, Linux or Windows. For a Windows OpenSSH server using CMD or PowerShell, select **Windows OpenSSH**
  before Check, on either the peer card or the server setup form. This uses `powershell.exe` and Hermes' own Python
  (normally discovered under `%LOCALAPPDATA%\hermes`); no global Python or `DefaultShell` change is needed.
  Leave it off for POSIX shells, including Git Bash, MSYS2 and Cygwin. The setting is saved on Connect and applies
  to the Hermes bridge, not the separate SSH terminal or conversation transfer features.
  The local bridge then lists that computer's bots as `<peer>:<name>`, marked **SSH · <name>** in the sidebar, header
  and Settings; folder chats and Restart stay on this computer. The link reconnects with backoff when it drops.
  `BOUNDARY.md` rule 31.
- **A terminal on another computer** (`src-tauri/src/rterm.rs`, `src/sessions/rterm.ts`): the TERMINALS `+` menu's "On
  <computer>" runs your own `ssh` to a connected Remote machine (or the server, in remote-only mode) with a fixed argv,
  after an `ssh -G` look of that start, attached to the tmux session `omher-<link id>` there; a dropped link is tried
  again with backoff, Close detaches and End session ends the tmux session. Needs tmux there. `BOUNDARY.md` rule 68.
- **Continue a conversation on another computer** (`src-tauri/src/conv_move.rs`, `src/sessions/convMove.ts`): a Claude
  Code row's "Continue on another computer…" checks a connected Remote machine with one read-only `ssh`, and on Move
  stops the row, copies its conversation file into that computer's Claude Code project folder of the same path (size
  and sha256 checked there, never overwriting) and opens a terminal row there running `claude --resume`. Nothing here
  is deleted. `BOUNDARY.md` rule 70.
- **Threads, TERMINALS and Tasks** (`src/threads/`, `src-tauri/src/sessions.rs` with `src/sessions/`, `src-tauri/src/tasks.rs`
  with `src/tasks/`): work you hand a bot goes into threads under that bot's row (see the top of this file). Below the
  bots, TERMINALS holds terminal sessions only; chat-mode CLI sessions are replaced by bot threads, so there is no
  Chat | Terminal choice, and a chat-mode session saved by an earlier version is not listed. Its `+` (⌘N; ⌘T starts a terminal at once, without this menu)
  offers Terminal (your login shell) first, then the agents found on `PATH` and in the usual install folders (`~/.local/bin`, Homebrew,
  npm/pnpm/bun globals, `%APPDATA%\npm`) with their official marks, the missing ones dimmed with their install line;
  the folder chip picks the folder (the last one used, else home; recent folders, Choose folder… or home), and picking
  an agent starts it at once. Rows are grouped by folder under its git branch; each card shows its status (a spinner
  while the program works: it prints steadily or reports progress, while the echo of typing, an idle animation and a
  once-a-second status line do not count; a check or an x when the program ends), the mark of the CLI in the foreground (a Shell running
  `codex` shows Codex's), its name and age, and on its second line the CLI and the last line it printed. ⌘⇧] and ⌘⇧[
  step through the terminals, and BOTS and TERMINALS scroll on their own. Up to four sessions share the view as a
  split: ⌘D / ⌘⇧D (Ctrl+Shift+D / Alt+Shift+D off macOS) splits with a new Shell, a row dragged onto the terminal
  goes on the side it is dropped, and a pane's grip moves it. The header drags too: a session on its own, dragged by
  its header onto its terminal, merges with the next session of its folder in the sidebar's order (the one before it
  when it is the last; a row a search or a collapsed folder hides counts too), the preview naming that session; back
  onto the header, or Escape, changes nothing. In a split the header moves the focused pane (not while zoomed). The
  header's x closes the focused pane (the session stays listed), or a lone session as its row's x does: undoable
  while it runs, else after the row's Stop? question. A session ends with its program and comes
  back after a restart waiting for Resume. DSH has no terminal view and is not offered there. The program runs in a
  pseudo-terminal (`portable-pty`: a Unix PTY on macOS, ConPTY on
  Windows) drawn with xterm.js. Settings › Terminal picks how every session terminal looks: a theme for the dark app
  theme and one for the light (omher's own two, plus 36 carried over from Orca with their licences in
  `THIRD_PARTY_NOTICES.md`), font, size, line height, cursor, scrollback, contrast and padding, kept on this
  computer (`src/sessions/term/`). In a terminal, Cmd/Ctrl+F finds in the scrollback and Cmd/Ctrl+click opens a web
  link in the browser. The shell reads a program only as far ahead of the terminal as the terminal has drawn (2 MiB
  at most), so a runaway program holds memory flat and Ctrl+C is answered at once. The UI sends only an agent id (`claude`, `codex`, `omo`, `dsh`, `omh`, `pi`, `omp`, `grok`, `opencode`, `gemini`, `qwen`, `kimi`, `copilot`, `cline`, `agy`); the shell
  refuses anything else and never takes a command line or arguments. Closing a session or quitting the app stops
  the program. In a plain browser (dev, e2e) a mock host echoes what you type instead. A row's first line is the
  session's name: the one you gave it (double-click or right-click › Rename), else the title the agent gave the
  conversation, else the CLI's name. Right-click › Hand to <bot> on a row (on a split card's cell, and on a row of the
  right panel's Worktrees tab) opens a small card (`src/handover/`): pick the bot, add an optional goal line, and Open thread
  starts a thread under that bot whose first message names the folder, its branch, a short git status and diff stat
  (when the folder is in one of that bot's worktrees; otherwise the bot is asked to read them itself) and the goal.
  Nothing moves on disk, the session stays open and omher types nothing into it (`BOUNDARY.md` rule 10). Above the
  bots, the Tasks row opens the Tasks page: open issues and pull or merge requests of the repository, read-only
  through your own `gh` or `glab` (`BOUNDARY.md` rule 33), with a drawer for
  one item and Start in thread, which opens a thread under the bot you pick with the issue as its first message.
  Linear shows a connect screen that opens the Apps page for the bot; omher keeps no Linear key.
  The page's "나" (Me) scope (`src/tasks/MeView.tsx`, `src-tauri/src/gh_me.rs`) lists, across every repository, the
  open pull requests asking for your review, your open pull requests, the open issues assigned to you and the last
  week's mentions, for the GitHub accounts you add in Settings › Accounts › GitHub (the ones your `gh` is signed in
  to), with what needs action first; the sidebar's Tasks row counts the review requests. A non-active `gh` account is
  read with its token passed only to that one `gh` call (`BOUNDARY.md` rules 18 and 33).
  The "GitHub" scope (`src/tasks/DashView.tsx`, `src-tauri/src/gh_dash.rs`), one click from the sidebar's GitHub row
  once a github.com account is added, is a dashboard on one screen: the repositories you pin (and ones found in your
  folders to pin) on the left, their open pull requests in GitHub's list style with the tabs All and Review requested
  in the centre, and their recent Actions runs above their latest releases (with the commits the default branch has
  since) on the right. Read-only, as the account that owns each repository (`BOUNDARY.md` rule 51).
- **A thread's pull requests** (`src/threads/prs.ts`, `src/threads/ThreadPrs.tsx`, the bridge's `thread.prs`): when a
  bot's answer in a thread links a pull request by its full `https://github.com/<owner>/<repo>/pull/<n>` address
  (whoever's PR it is), the thread's row shows the newest one's number, state (open, draft, merged, closed) and, for
  an open PR or a draft, its checks (passing, failing, running); the transcript shows a card under the answer that
  named each (the newest three) with the repository, which opens the PR in the browser on a click, and Refresh. An
  open PR with failing checks lists its thread in Needs you and rings at most once per failing head commit, never
  twice for one PR within 6 hours. The bridge reads the thread's own saved rows from the bot's `state.db`, across Hermes'
  compression of it (read only, no gateway call, again only when the thread has a new row) and asks your own `gh` with the same one fixed
  `gh pr view` the Plans graph uses, sharing its 5 minute cache, at most 4 calls at once and 30 a minute (threads at
  most 20). A row in view or a thread in Needs you is read again every 5 minutes at the soonest while its PR may
  still change (twice as long after each failed read, up to an hour; a minute after the cap held it back), also while
  the window is hidden; a thread is also read when opened, after its turn ends and on Refresh, two at most at a time.
  Without `gh`, a login or the network the mark shows the number only (`BOUNDARY.md` rules 21 and 40,
  `e2e/thread-prs.spec.ts`).
- **A thread's model** (`src/threads/ThreadChat.tsx`, `src/chat/model/ModelPicker.slot.tsx`): a new omher thread starts
  with the model and provider selected in that bot's main chat. When Hermes only reports a running agent's
  last model, omher checks it against the selection made on this connection for the same profile settings.
  If it cannot confirm the selection, Hermes uses the profile defaults. Changing the main chat's model later leaves existing
  threads alone. This applies to omher threads only. Discord and Slack use Hermes' own channel settings.
  New threads start with the profile’s reasoning setting even when Bot Chat has a different effort selected.
  The model control at the bottom left of the composer shows the thread’s effective effort when available.
  Open it to see the starting rule below the effort choices. An existing thread can have its own effort. A pick
  there changes that thread only (`chat.set_model` with the thread as `session`, Hermes' own `session.mutate` on
  that session): the bot's main chat, its other threads and the model a new thread starts on stay as they were. The
  list is the bot's (`models.options`); the current pick, the level its route sends and that route's levels are the
  thread's own (`thread.open`, `thread.create`); until the thread is read the control names no model and stays shut.
  A bare `/model` typed while the thread's turn runs opens that control, and a pick then applies from the thread's
  next turn (`e2e/thread-model.spec.ts`, `bridge/tests/test_threads.py`).
- **Split card** (`src/sessions/SplitLayoutCard.tsx`, `splitCard.ts`): while the search box is empty, each TERMINALS split
  (2 to 4 panes) is one card at the top of the list, drawn like the split itself: one cell per pane in its real place and
  proportions, each with the CLI's mark, the session's name and its last line. Its members are not listed again as rows.
  Text follows the cell's size: name and mark on one line in a short cell, mark beside the name in a normal one, and the
  mark above the name in a tall, narrow one. The open pane has a solid accent edge. Other cells show their state on the
  edge: a light segment circling it while output flows (and, after a minute, how long it has been busy: `14m`, `2h`,
  dimmer after ten minutes), a flowing dashed edge while the session reports background work, an amber blinking edge
  when a bot asks to type into it, a soft accent edge breathing slowly when it rang unseen, a red edge after an error. A click focuses that pane and a
  right-click opens the row's menu. The band under the card is a height grip: drag it, press ↑ or ↓ (16 px), or double-click
  for the default. The height is kept with that split across restarts and layout changes. With reduced motion
  nothing moves: a busy cell gets a thin steady edge and a waiting cell a steady amber one. A terminal's bell, OSC 9
  message or progress done is shown as news (an accent dot on its row, that soft edge on its cell), since it may mean
  it finished as well as that it waits; the amber warning sign is kept for a request omher knows about. Programs that
  report OSC 7501 show their state (working, waiting for you in Needs you, done, failed); one line from a script:
  `printf '\e]7501;state=blocked\e\\'`. A terminal that reports no
  background work never shows the dashed edge. The Plans panel keeps its own split map.
- **ACP agents** (`src-tauri/src/acp_chat.rs`): one adapter for agents that speak the Agent Client Protocol
  (JSON-RPC on stdio), one table row per agent. OpenCode (`opencode acp`) is the first. omher turns off the
  protocol's file and terminal capabilities, so the agent uses its own tools; its permission requests become
  approval cards with Deny and Allow once (OpenCode's "Always allow" saves a project rule, so omher does not
  offer it). Before OpenCode starts, omher reads its resolved rules (`opencode agent list`) and starts it with
  ask rules built from them: what you allow asks first, what you deny stays denied. If omher cannot confirm OpenCode
  kept them, it does not start OpenCode. Gemini CLI (`gemini --acp`), Qwen Code (`qwen --acp`), Kimi Code
  (`kimi acp`), Copilot CLI (`copilot --acp`), Cline (`cline --acp`) and Google's Antigravity CLI (`agy acp`) are rows
  of one list in the shell
  (`src-tauri/src/acp_agents.rs`: program, argument, sign-in and install lines, mark), which the agent look-up hands
  to the UI; they use their own approval requests, with no permission override from omher. Antigravity CLI 1.5.16
  signed-in turns are checked against recorded runs (`tests/fixtures/acp/agy-*.jsonl`); the other five generic ACP
  agents' signed-in turns have not been tested. An agent that is not signed in
  ends its session with one line naming its own sign-in command (`gemini`, `kimi login`, `cline auth`, `agy acp --login`, ...) and
  Open in Terminal; omher never signs in for it and never takes a key.
- **Your own ACP agents** (Settings › Agents, `src-tauri/src/custom_agents.rs`): the page lists every offered
  agent read-only with its tier (Main / ACP / Built-in) and whether it is installed, then yours. Add agent takes a
  name, a program (a name on the search path or a full path), its ACP arguments (default `acp`) and an optional
  install line, never a key. Save opens a card with the exact command omher will run, resolved now; only its Add
  writes `~/.omher/custom-agents.json`. The shell checks every entry each time it reads that file and never runs one
  that fails; it starts yours with no shell, through the same ACP adapter, with no rule rewriting, and its session
  says that approvals follow the agent's own settings. Remove ends its open sessions.
- **A bot can draft one; you confirm it.** "Ask the bot" on Settings › Agents only puts a request in the current
  bot's composer. A bot proposes an agent with one fenced block in its reply, which still shows as a code block:

  ````
  ```omher-agent
  {"name": "Cursor Agent", "program": "cursor-agent", "args": ["acp"], "install": "npm install -g @cursor/agent"}
  ```
  ````

  One JSON object; unknown keys are ignored; `args` is a list (default none) and is never split again. Each block
  gets one "Add agent" chip under the reply that opens the same confirm card, with "Proposed by <bot>"; the shell
  checks the draft again (`custom_agent_bot_preview`, no write) and only the card's Add saves it. Bot drafts are
  stricter than the form: a shell, interpreter or launcher program (`sh`, `bash`, `python`, `node`, `env`, `sudo`,
  `open`, `xargs`, ...) or a built-in agent's program is refused, and the chip shows disabled with the reason. Drafts
  are read only from the bot's replies in its main chat and Hermes folder chats, never from tool output, Slack or
  Discord sessions, or a SESSIONS agent's chat.
- **The + menu stays short.** It lists the agents installed on this computer, Claude Code, Codex and OmO (the main
  agents) first, then the other built-ins, then the list's ACP agents; the rest fold under one More agents row, each with its whole install line (a click copies it).
  The menu does not offer past Claude Code or Codex conversations to continue.

Rules the code keeps:

- **Read-only elsewhere.** `chat.send` reaches only the bot's main chat (the session titled `Bot Chat`). Other
  sessions are listed and their history read, never resumed, answered, interrupted or written to.
- **Files go the same way.** The composer's + (or a drop, or a paste) stages each file with `chat.attach`, which
  calls Hermes' own `image.attach_bytes` or, for a PDF or any other file, `file.attach` in the chat it is sent in (the main chat or
  one of the bot's threads), then `chat.send` sends the text there. 20 files, 100 MB each; if one attach fails, nothing is sent.
- **Loopback only.** The bridge listens on 127.0.0.1 and talks to the gateway Hermes itself runs on this machine.
- **No model calls of its own.** Every model call is Hermes'. omher keeps no API key: one you type in Settings › Connections goes to Hermes (rules 126 and 127 of [the boundary](../../docs/OMHER-BOUNDARY.md)). Its one HTTP use is voice
  (above): Hermes' own two audio routes on the bot's own gateway, on loopback, which use the provider its config names.
- **Sessions run only allow-listed agents.** Only when you start one, only `claude`, `codex`, `omo`, `dsh`, `omh`, `pi`,
  `omp`, `grok`, `opencode`, `gemini`, `qwen`, `kimi`, `copilot`, `cline` or `agy` (Antigravity), with no arguments besides the fixed chat mode and a conversation id to continue, in the folder you
  picked; stopped when the session is closed or the app quits.
- **Automations and plugins change only through the bot.** The Automations page reads each profile's
  `cron/jobs.json` and changes a job only with that bot's `cron.manage` (add, pause, resume, remove); Run now and
  Edit are chat messages. The Plugins page reads the catalog cache and the profile's plugin folder names and changes
  a plugin only with the bot's `plugins.manage`; installs are catalog-only, inspected first and confirmed.
- **Apps through the bot's own Hermes.** The Apps page (`src/apps/`, the plug in the sidebar's foot) lists the MCP
  servers of one bot and Hermes' integration skills (Google Workspace, Obsidian, Apple Notes and the rest), each with its
  state. A server in the bot's config shows as "Added, not checked"; it shows as connected only when the bot's gateway
  says so (rule 90). The other states are needs sign-in, turned off, and state unknown when its switch cannot be read.
  Sign in and Remove run that bot's own `hermes -p <bot> mcp login|remove <name>` (`BOUNDARY.md` rule 41). Hermes dropped
  its MCP catalog in December 2026: without one the page shows the `hermes mcp add` command for a new server, and an
  older Hermes that has it also lists its entries with Connect (`mcp install`). A plugin's server is managed on the
  Plugins page; the sign-in is Hermes' own browser page,
  a value an install asks for is typed in a terminal, and this page never sees a key or a token (an app's own key can be
  typed in Settings › Connections, rule 127). A server that has only an
  address may need a sign-in Hermes can set up: its card shows the `hermes mcp login` command. Skills only show their
  state.
- **Computer use through Hermes' own commands.** Settings › Computer (`src/settings/computer/`) says whether a bot may
  click and type in this computer's apps with Hermes' `computer_use` toolset. This computer shows the system, Hermes'
  cua-driver and its version, each of the driver's checks, the macOS grants (Accessibility, Screen Recording) and
  one ready line, read through `hermes -p default computer-use permissions status --json`; Install runs Hermes'
  `computer-use install`, Grant access (macOS only) its `computer-use permissions grant`, and Check again reads it
  again. Bots has one switch per bot, read from the bot's own gateway and the profile's `agent.disabled_toolsets`;
  flipping it runs `hermes -p <bot> tools enable|disable computer_use` and reads the switch back, and a failed flip
  says whether Hermes left it as it was, omher cannot tell, or nothing was asked. A change reaches the bot's new
  threads at once and its main chat after the bot restarts. For a bot whose config sets `agent.coding_context:
  focus`, the row says its chats in a code folder get Hermes' coding tools, without computer use. A bot on another computer, every bot while omher uses a server, `HERMES_TUI_TOOLSETS` set in omher's
  own environment and an offline bot each show the switch off with the reason. In a chat a computer-use step reads as
  its action and app ("Clicked in Safari"); outside Hermes' own approval card, which shows the start of what a `type`
  or `key` action will enter so the person sees what they approve, what the bot types never reaches the page.
  `BOUNDARY.md` rule 52.
- **A bot's page** (Settings › Bots › the bot; the row menu's Edit bot, or Edit in the Details panel): its picture and
  name (editable), then who it is, read-only. Persona is the profile's `SOUL.md` as plain text with its size; Memory is
  Hermes' built-in `memories/MEMORY.md` and `memories/USER.md`, each as its entries with its characters against the
  limit `config.yaml` sets and an Off mark when it is switched off; then the bot's automations (Open in Automations
  shows them filtered), its sessions elsewhere and its open threads with their status. The bridge reads the three
  files with `bots.page` when the page opens and on Read again, at most 1 MB each, only the fixed paths and never
  through a link (`read_bot_page`). Edit writes nothing: it opens the bot's main chat with a request added after what
  the person already typed there, for them to finish and send. A bot on another computer is read by that computer's own bridge over the SSH link.
  `BOUNDARY.md` rule 42.
- **A bot's messaging platforms.** A bot whose Discord, Slack or other platform failed to connect, was disconnected or
  is reconnecting says so on its sidebar row ("Discord disconnected"; a reconnect Hermes runs by itself only once
  Hermes flags it or after 10 minutes), and its page's Messaging section gives each
  platform's state, since when, why, Hermes' own words and the fix: for a Discord privileged-intents refusal the
  intents and where to turn them on (with a link to the Developer Portal), then Hermes' `hermes -p <gateway> gateway
  restart` to copy. omher runs and changes nothing for it. The bridge asks OMH's own read-only
  `omh hermes platforms` (`bots.platforms`, `PlatformStates`), once per 30 seconds at most, and opens no Hermes log
  itself; a state OMH cannot place is "not known", and without `omh`, or when a bot's logs could not be read, the
  section says it cannot tell. A bot on another computer is not read.
  `BOUNDARY.md` rule 43.
- **A Slack briefing with nothing to set up.** For a bot whose Hermes profile has Slack connected, omher sets up one
  automation, `omher-brief`, by itself: every 15 minutes the channel-watch collector checks the Slack channels the bot
  shares with you and wakes the bot only when something needs you (someone asked you and got no answer, a thread it
  told you about moved, you just came back, or enough happened in your working hours). The bot then tells you one
  thing in its chat, or nothing. A line in that chat says so once, with Turn off; removing the job in Automations
  stops omher from ever creating it again. A Mac that sleeps pauses it; a bot on an SSH remote is set up there by
  its own bridge. Slack only for now.
- **3-tier multi-device sidebar & centered `⌘N` launcher** (`src/sessions/SessionsSection.tsx`, `src/sessions/RemoteTerm.tsx`,
  `src/sessions/AgentMark.tsx`): TERMINALS groups sessions by **Device → Folder → Session** (This Mac plus connected
  SSH hosts and a `~/.ssh/config` quickstrip), renders bare official agent marks without enclosing tiles, and opens a
  centered 500px `⌘N` launcher with a 1-depth device rail so local and remote sessions start from one place.
- **Sidebar modes, Space Rail & Goto quick switcher (`⌘P` / `Ctrl+Shift+P`)** (`src/sidebar/Sidebar.tsx`,
  `src/sidebar/SpaceRail.tsx`, `src/app/GotoPicker.tsx`): toggle the sidebar between `All`, `Spaces`, and `Agents`
  modes, optionally show the 36px Space Rail, or open `⌘P` to jump across Needs you, Recent (MRU), Spaces,
  Agents/Sessions, and layout actions with full keyboard navigation and focus restoration.
- **Multi-Bot Rooms, Cron Inbox, Plugin Risk Audit, Skills Inventory & Bot Desktop** (`src/pages/Rooms.tsx`,
  `src/pages/RoomSettingsPopover.tsx`, `src/pages/CronInboxSection.tsx`, `src/elsewhere/SkillsTab.tsx`,
  `src/elsewhere/BotDesktopCard.tsx`, `BOUNDARY.md` rule 87): Multi-Bot Rooms live in the sidebar (no nested double
  sidebar) with borderless Create Room, `@mention` autocomplete, routing/settings popover, Continue, approvals,
  attachments, threads, and live activity push over Hermes' host-scoped `groups.*` grant (`2–6` bots). Cron Inbox
  reads Hermes inbox items, Plugin Risk Audit runs offline OMH `audit_plugin_risk` on installed plugins, Skills
  Inventory inspects `.usage.json` lock state and `SKILL.md` token weights, and Bot Desktop renders Hermes `display.*`
  status/thumbnails.
- **Session Time-Machine, TUI Parity & Live Subagent Inspector** (`src/chat/parts/SessionToolsBar.tsx`,
  `src/elsewhere/RollbackTab.tsx`, `src/elsewhere/SubagentsTab.tsx`, `BOUNDARY.md` rule 86): header context and prompt
  cache breakdown badge (`session.context`), `/btw` side-questions (`chat.btw`), session branching and compression
  (`chat.branch`, `chat.compress`), shadow-git rollback diff and two-step restore (`rollback.list|diff|restore`), and a
  live subagent inspector (`subagents.list|tail|steer|interrupt`).
- **Built-in localhost preview & Design Mode** (`src/preview/PreviewPane.tsx`, `BOUNDARY.md` rule 84): opt-in under
  `Settings › Terminal › Built-in preview & Design Mode`; clicking a detected local dev-server port chip opens a split
  loopback-proxied preview panel with a Design Mode element picker that drafts formatted element context into the
  active composer (never auto-sending).
- **Shape by Asking (`~/.omher/layout.json`)** (`src/layout/layoutConfig.ts`, `src-tauri/src/layout.rs`, `BOUNDARY.md`
  rule 83): live-watched declarative layout file supporting Default, Kanban (`working` / `needs_you` / `done`), and
  Focus Terminals views, optional Live Ops Top Bar (working count, CPU, disk, quick links), compact or hidden sidebar,
  and one-click layout guide export / reset in `Settings › General › Appearance`.
- **Link a room to a Hermes task** (rule 106). In the Kanban layout, click **Link task** below a room and
  search the current board by title, task ID or bot. Choose a task assigned to a local bot. Click its ID to
  open the task read-only on its original board, even after switching boards. **Change task** and **Unlink**
  affect only this device. Clicking the room itself still opens the chat. Links do not change the room's
  notes, prompts or task status. Remote-only sessions do not offer this control. If the board or bot is
  gone, or the installed Hermes cannot select a board, you can still remove or replace the link.
- **Usage quota readers & Settings › Usage** (`src/sidebar/Usage.tsx`, `src/settings/UsagePage.tsx`): live quota
  tracking across Claude/Anthropic, Codex/OpenAI, OpenCodex (`ocx`), and Antigravity (`agy`), with per-provider
  visibility toggles in `Settings › Usage`.
- **Settings › Memory & Diff line comments** (`src/settings/memory/`, `src/elsewhere/DiffNotes.tsx`, `BOUNDARY.md`
  rules 81 and 85): OMH memory summary, offline `memory.reflect`, wiki and icon export, optional Discord recall-glyph
  sync, and inline line comments on hunks in the right panel's Diff tab.
- **Appearance, themes & colour sets** (`DESIGN.md`, `src/theme/tokens.css`, `src/settings/Appearance.tsx`,
  `src/ui/OmherMark.tsx`): Dark, Light, and System themes, eight colour sets (`OMH`, `Graphite`, `Ocean`, `Forest`,
  `Sunset`, `Rose`, `Hermes`, `Amethyst`), theme-synced top-left brand mark and wordmark, bubble styles, message text
  size, and solid-matte WCAG AA rules defined in [`DESIGN.md`](DESIGN.md).
- **Four languages.** English, Korean, Japanese and Chinese (`src/i18n/`), picked in Settings › General › Language.

## Develop

All commands below run from `apps/omher`. Works on macOS, Linux, and Windows; on Windows run the commands in Git Bash
or PowerShell.

### UI preview (mock bridge)

Needs only **Node** and **pnpm** — no Rust toolchain and no Hermes Agent installation or account. Install dependencies
once, then run the mock bridge and the UI dev server in two terminals:

```sh
pnpm install

# Terminal 1: mock bridge on port 5308
node e2e/mock-bridge.mjs --port 5308

# Terminal 2: UI dev server (connects to VITE_OMHER_BRIDGE or ws://127.0.0.1:5308/?token=dev)
pnpm dev
```

### Native desktop app

Needs **Rust** and **Hermes Agent** installed (found as described above) in addition to Node and pnpm. Starts the
desktop app and launches the real bridge from `./bridge`:

```sh
pnpm tauri dev
```

### Tests and builds

Before running `pnpm e2e` for the first time, install Playwright's Chromium browser once (add `webkit` on macOS for
`e2e/cards-webkit.spec.ts`):

```sh
pnpm exec playwright install chromium
# macOS (also installs WebKit for e2e/cards-webkit.spec.ts):
pnpm exec playwright install chromium webkit
```

```sh
pnpm typecheck && pnpm test            # tsc, vitest
pnpm e2e                  # Playwright (chromium) against the mock bridge
bash scripts/e2e-shards.sh 3           # the same as 3 shards at once, each with its own ports
OMHER_E2E_PART=2/4 bash scripts/e2e-shards.sh 2   # one of CI's four Linux runners: shards 3-4 of 8
(cd src-tauri && cargo test)           # the shell's Rust tests
(cd src-tauri && cargo test real_agents_print_their_version -- --ignored --nocapture)  # `claude/codex --version` through the PTY
# bridge tests with a FakeGateway: no Hermes gateway runs, but the bridge imports websockets, pyyaml and ruamel.yaml, so use
# a Python that has them (the Hermes venv's: ~/.hermes/hermes-agent/venv/bin/python)
python -m unittest discover -s bridge/tests -v
pnpm tauri build --debug --bundles app # a debug .app in src-tauri/target/debug/bundle/macos/
pnpm tauri build --bundles dmg         # macOS release .dmg (ad-hoc signed)
pnpm tauri build --bundles nsis,msi    # Windows release installers (unsigned)
```

## Release

Bump `version` in `src-tauri/tauri.conf.json`, `src-tauri/Cargo.toml` and `package.json` together with
`VERSION` in `bridge/omher_bridge.py`. Run Cargo in `src-tauri` to refresh the `omher` entry in
`Cargo.lock`. Run the bridge suite to check version parity, merge, then push a tag `omher-v<version>`. `.github/workflows/omher-release.yml` builds the macOS (arm64, x64), Windows (x64) and
Linux (x86_64) installers, writes `SHA256SUMS.txt` and attaches everything to a GitHub Release of that tag. No Apple
Developer or Windows signing certificate is involved: macOS builds use an ad-hoc signature (`signingIdentity: "-"`).

The same run then points the in-app updater at the release by rewriting `latest.json` on the rolling `omher-latest`
prerelease, which every omher reads. `scripts/release-guard.mjs` (Node built-ins only; its tests run in `pnpm test`)
guards that write. It always runs from the workflow's own revision, so a hand run on an older tag uses today's guard;
from the tag being released come only the build and its `src-tauri/tauri.conf.json` (version and pinned key):

- Before the release is made, each updater payload's signature must verify against the key pinned in
  `src-tauri/tauri.conf.json`, the way the updater checks it, and be signed for the manifest's version. A signing-key
  mismatch fails the run instead of publishing an update nobody can install.
- Before the pointer moves, the version it serves now must be lower than the new one (semver, pre-release aware).
  Re-running an old tag, or an older run finishing last, fails with a message instead of moving every omher back. The
  first publish (no file yet) passes, and so does a re-run of the pointer job whose read-back failed: the same version
  with the same payloads and signatures changes nothing. To publish the same version with other contents on purpose,
  run the workflow by hand with the `republish` input checked; a lower version is refused either way.
- Also before the pointer moves, each payload, as the tag's release serves it, must verify against the key pinned at
  the served version's tag (`omher-v<served>`, read with `gh api`): an installed omher checks an update with the key
  of the version it runs, not the new tag's, so changing `plugins.updater.pubkey` together with the signing secret
  would publish an update no installed omher accepts. A deliberate key rotation is a hand run with the separate
  `key_rotation` input checked (off by default). The first publish skips this check.
- After the upload, the public file is read back (up to 30 times, 10 s apart), and the run fails unless it is the
  manifest just uploaded.

The `pointer` job does the last two under one concurrency group for every tag, so two releases never rewrite the
pointer at once, while the builds and each tag's own release still run in parallel. When a third tag queues behind a
second, GitHub cancels the second's waiting pointer job (its release is already made): re-run it if that version
should still be the one served.

## Repository rules

Moved verbatim from the repository's `CLAUDE.md`.

omher has its own toolchain (Node + pnpm, Rust, Tauri 2) and its own CI
(`.github/workflows/omher.yml`: the whole e2e suite on Linux runners, the per-platform specs and builds on macOS
and Windows, plus the bridge tests;
`omher-ci.yml` for Linux), which run only when `apps/omher/**`, the boundary
doc or its test changes. The dev and test commands are in
`apps/omher/README.md` (Develop); the release steps are in its Release section
(app and bridge versions, then an `omher-v<version>` tag; `/releases/latest`
is the OMH package release, not omher's).

- A change that widens what the app sends, writes, reads or runs adds a
  numbered rule to `docs/OMHER-BOUNDARY.md` and a test in
  `tests/test_omher_boundary.py`, and raises that test's rule-count cap in the
  same commit with a comment naming the rule.
- Every feature must work on macOS, Windows and Linux: no macOS-only `open`,
  POSIX-only paths or `/dev/urandom`. Releases are unsigned (ad-hoc on macOS);
  never treat a certificate as a prerequisite.
- The OMH gates above do not cover the app, and the app's checks do not cover
  OMH: a PR touching both runs both.

## Credits

Agent and CLI marks in `src/assets/agents/` are the projects' own marks, unedited:

- [Lobe Icons](https://github.com/lobehub/lobe-icons) (MIT): Claude Code, Codex, OpenAI, Gemini, Gemini CLI, Grok,
  Grok Bot, Cursor, opencode, Amp, Cline, GitHub Copilot, Goose, Kilo Code, Junie, Qwen, Windsurf, TRAE, Roo Code.
  The model marks in `src/ui/modelMarks.ts` come from the same set.
- pi: `logo-auto.svg` from [pi.dev](https://pi.dev) ([pi-mono](https://github.com/badlogic/pi-mono), MIT).
- omp: the official mark from [omp.sh](https://omp.sh).
- OmO: `omo-icon-light.svg` from [oh-my-openagent](https://github.com/code-yeongyu/oh-my-openagent) (its viewBox
  trimmed to the tile).
- DSH: DeepSeek Harness's `apps/web/public/favicon.svg` from [deepseek-harness](https://github.com/deepseek-ai/deepseek-harness) (MIT), drawn in the text colour.
- OMH: the oh-my-hermes kami mark from this repository.

Each mark belongs to its owner and is used only to name that tool in the app.
