# Oh-My-Hermes Desktop

A standalone Tauri client for a local Hermes Agent installation with OMH. The application
identifier is `dev.ohmyhermes.desktop`. It can coexist with omher. It has no dependency on
omher's build products, terminal emulator, chat history, profiles or process manager.

## Download and install

Choose the [Desktop release](https://github.com/rlaope/oh-my-hermes/releases/tag/omh-desktop-latest)
for this computer. Each package has an adjacent SHA256 checksum.

**Mac builds through 0.1.28** use ad hoc signing without Apple notarization.
macOS may block the app from opening on both Apple Silicon and Intel Macs.

| System | Package | Setup |
| --- | --- | --- |
| macOS 12+ | Apple Silicon or Intel ZIP | Extract the app to `~/Applications`. The app can open setup in Terminal. |
| Windows x64 | NSIS installer (.exe) | Install the unsigned package for your account. Use a native Windows Hermes installation. |
| Linux x64 | Debian package or AppImage | Install the .deb with your package manager or mark the AppImage executable before opening it. |

On Windows and Linux, follow the [OMH installation guide](https://omher.app/#install),
configure Hermes Agent and run `omh setup` before opening Desktop. Choose
**Check again** after installing. A separate WSL environment has its own tools
and profiles. Windows needs a native Hermes executable for in-app runtime
updates and gateway restarts. Memory files remain readable where protected
history snapshots are unavailable. Voice dictation and Dock icons use macOS APIs.
Outside the standard macOS install location, **Downloads** opens the download
page when a newer app version is available.

### macOS CLI

Run `omh desktop install` with an OMH version that includes the Desktop command.
The installer selects the official build for the current Mac, verifies its
checksum, bundle identity and signature, and installs it in `~/Applications`.
Use `omh desktop status` to inspect the installation without a network request.
The default download requires a published Desktop release. Before publication
or for a local build, quit Desktop and use
`omh desktop install --from /path/to/Oh-My-Hermes.app`. A local release ZIP
also works with its adjacent `.sha256` file. The CLI leaves a running app alone.

## Start or resume a conversation

1. Launch Oh-My-Hermes. An existing configured Hermes profile with the OMH plugin
   opens directly. On a new Mac, choose **Install Oh-My-Hermes** and confirm **Open
   Terminal**. Terminal runs the official installer bundled at build time. It needs
   network access to install or update OMH and install Hermes Agent if missing. It
   skips the separate omher app and model test. Finish any provider sign-in there
   and select **Check again** in Desktop. Closing the confirmation starts nothing.
2. When only a profile needs setup, choose it and select **Set up Hermes Agent** to
   configure it or **Enable Oh-My-Hermes** to add the OMH plugin and skills. The
   app does not switch the active CLI profile or collect credentials. The profile
   menu at the bottom of the sidebar lets you switch accounts. On other platforms,
   install both tools separately and run `omh setup` before opening Desktop.
3. Resume a conversation from the sidebar to keep its working directory, or start a new
   one and type immediately. Each new chat starts in its own workspace unless you
   select a folder. Above the new message field, **This Computer** opens local Hermes
   profiles. Click **No Project** (Cmd/Ctrl+O) to pick a recent folder.
   **New Project** opens the system folder picker, where you can select or create a folder.
   The row disappears after the first send. A selected folder then appears in the
   title bar. Choosing a different folder during a session starts a separate
   conversation. A read-only origin stays read-only.
4. The first send creates the session and applies the staged provider, model and reasoning
   choices before submitting the prompt. Hermes may require separate confirmation for a
   model change. The draft remains available to send after that confirmation. Only the
   installed Hermes decides which reasoning levels apply. The provider may charge for
   turns or tool use, including automatic follow-ups.

Choose **Context** in the model picker. Desktop groups window variants from
the same provider and defaults to **Max**, the largest available window.
Choose a smaller variant, a preset or **Custom…** for an exact token count.
You can enter `128000`, `128,000` or `128K`.
The picker remembers a variant per profile and model. A confirmed numeric
limit changes that model’s Hermes profile setting, including bots using the
same model. **Max** clears that limit on the largest route. Other chats may
need to reload the model. Check the reported usage after the next reply.
Existing overrides stay in effect until changed. Managed settings and
unverified limits stay under Hermes control.

**No project** gives each new chat its own durable directory beneath
`~/Library/Application Support/dev.ohmyhermes.desktop/Workspaces/`. This sets the initial
working directory. Existing Hermes tool permissions still apply. The desktop keeps up to
eight recent folder paths per profile. It also suggests known project folders from that
profile’s conversations. A fresh draft never selects a folder automatically.

## Reply details

A reply observed live shows its duration, time to first visible token (TTFT),
observed reasoning time and output tokens per second. **—** means no first
token was observed. **(est.)** indicates that Desktop estimated tokens from
streamed text (roughly four characters per token) or used the full turn
when the generation interval was unavailable. Replayed turns do not start
new timers.

In **Settings → General**, turn on **Show and remember reasoning** to expand
the display text Hermes shares while responding or after the turn. The
setting starts off per profile. Desktop never reads hidden provider fields.
The reasoning text can be sensitive. Switching this setting off removes
saved text for the profile. The local store keeps timings for up to 512
recent replies per profile and up to 512 Ki characters of opted-in display
text (128 Ki per reply). Recognized credentials are excluded from saved text.
Reopening a conversation restores details only for exact saved message IDs.
Deleting or rewinding a conversation in Desktop clears the affected details.

## Usage and limits

Choose **Usage and limits** in the command palette for a quick view. Choose an account at the
top to see its remaining limits, reset times and credit balances when Hermes
reports them. This only changes the view. It keeps the chat and model unchanged.
Use the refresh icon for a new reading. Expired readings disappear.

Select **Usage details** at the top of the popover or open **Settings → Usage**
to compare all connected accounts. **API costs** lists local records for the
current Hermes profile. Expand a provider for the model breakdown. Historical
records do not identify individual accounts, so costs cover the whole provider.
Recorded and estimated amounts are separate. Unpriced entries and usage included
in a subscription do not contribute to estimates. Consult the provider's invoice
for the final charge.

## Organize conversations

Drag the sidebar's right edge to fit longer titles. Desktop keeps the width
when you restart. To resize with the keyboard, focus the divider and use
the Left and Right arrow keys. Press Home or double-click the divider to
restore the default width.

Open **Conversations** in the sidebar to group by **Status** or **Project**. The app remembers
this choice per profile. The same menu lets you refresh the list.
Status orders the groups by **Needs you**, **Working**, **Unread** and **Idle**. Project
groups conversations by their recorded working directory. Equal folder names include
enough parent directories to tell them apart. **No project** collects chats created in
the app's separate directories. **Unknown folder** is for older or incomplete records
without a reliable path. The sidebar never resumes a chat to discover its directory.
Choose a group heading to collapse it. The plus button starts a draft in that project
or selects it for your current unsent draft. Sending is still a separate action.

Hover over an idle conversation or focus it with Tab. Select **Archive** beside
**…** to move it to **Archived** without opening it. Expand **Archived** and
select **Restore to sidebar** to bring it back. Running conversations and
those waiting for your input stay visible.

Right-click a conversation, use its **…** menu or press Shift+F10 on the row.
Pin it, give it a sidebar name, mark it unread, organize it in a section or
archive it. These choices belong to the local profile. Restoring a chat from
**Archived** keeps its history. **Copy** offers the conversation as Markdown,
its title or its session ID. **Fork conversation** asks Hermes to branch the
entire idle local conversation after confirmation.

**Share** previews the available user and assistant text. The title is optional and off by default. Exclude any messages
you want to keep private, then copy the link or Markdown. The snapshot omits
attached files, tool events, profile metadata and future replies. Check the
title and message text for personal information. The text travels in the URL
fragment and the reader at `omher.app/share/` decodes it in the browser.
Anyone who receives that URL can read the snapshot. There is no account gate
or revocation. If the link is too long for a messaging app, copy Markdown.

When a reply arrives in another chat or an inactive window, its unread
marker remains until the conversation is focused. Read markers use session IDs and activity
metadata stored locally per profile. The first inventory is a baseline. Offline history has
temporary handles and does not change live read markers. Switching profiles detaches the
previous client on the next connection.
For an unavailable gateway, **Browse local history** uses the local read-only inventory.
It shows up to 500 eligible conversations and a bounded transcript. Choose **Reconnect to
Hermes** for live work. No prompts are queued offline or replayed after an ambiguous reply.

## Gateway across machines

Choose **Gateway** in the command palette or press **⌘⇧G**. It opens on **Bots**.
Escape clears a bot filter or search first, then returns to the previous
view. Chat drafts and the selected Hermes profile stay in place.

Gateway starts on **This computer** every time. To read another computer,
open **Graph → Add machine**, enter a trusted SSH host name or alias, and
choose **Connect**. Use the machine picker on any tab to return here, switch
hosts or forget an alias. The graph shows one selected machine at a time.
Switching clears the previous machine's filters, messages and file previews.

Desktop uses your existing OpenSSH configuration. Set the username, port and
key there. Verify the host key and key-based login in your terminal first.
Desktop preserves access to your local SSH agent. Proxy helpers that rely
on extra environment variables may need separate configuration.
The remote account needs a POSIX shell and OMH in its managed environment
(`~/.local/share/omh/current/venv` or `~/.local/share/omh/venv`), or an
installation available to isolated `python3`. Only the alias is saved for
this Desktop profile. If the connection drops, choose **Reconnect**.

- **Conversations** groups saved messenger sessions by Hermes route,
  newest first. Search titles, channels and previews, or filter by platform
  and bot. Select a row to read it. The platform icon opens the recorded
  Slack, Discord or Telegram destination when there is enough information
  to build it. Copy a recorded thread ID, channel or chat ID, or the source
  link from the conversation header. Unavailable copy actions are disabled.
  Reading here never sends a message or marks a thread read.
- **Bots** gives each profile a consistent mark across the list, graph and
  usage breakdown. **Online** profiles run their own gateway. **Shared**
  profiles use the host named in their details. Filter by state or search
  for a model, profile, host, platform or file. Choose SOUL.md, USER.md, MEMORY.md
  or AGENTS.md when present. On this computer, **Restart gateway** previews the affected
  profiles and checks for active work. Recovery requires a replacement
  process, its profiles and previously connected platforms to return.
- **Graph** connects verified hosts to their bots and platforms. Click a
  platform to filter the archive. Saved history can outlive its gateway.
- **Usage** groups recorded model counters by provider and model,
  including background calls. Expand a model for the profile breakdown,
  cache and reasoning tokens. Estimates and recorded costs may overlap.

The archive reads SQLite stores on the selected machine without joining or resuming a chat.
It checks for changes about every 2.5 seconds while focused, uses bounded
previews and reads one conversation at a time. It can show up to 1,500
conversations from the latest 2,500 messenger sessions per profile.
Closing the view releases its cache and closes the SSH connection. Remote
views are read-only. Remote messages stay out of the local session list.

## Suggestions, web links and active agents

**Settings → General** controls the gray next prompt in an empty composer.
Press Tab to fill the draft, Escape to dismiss it, and Enter to send a draft
you have reviewed. Typing, changing conversations or starting a new turn
clears the suggestion. Suggestions never send themselves.

The Desktop display switch is local to this device. The separate **Suggestion
source** setting follows the connected OMH profile. Choosing a source requires
confirmation and changes that profile for the terminal as well. **Tasks**
uses active work, explicit next steps and observed tool results. **Hermes**
can include a follow-up in the same reply, without a separate model call.
**Off** suppresses both. Profiles without a saved choice use local hints in
Desktop and keep their existing terminal behavior. An explicit off is respected.

Click a web link in chat or open **Overview → Browser** and enter a full address.
Desktop opens a private web preview by default. Each preview shows the origin
in its title and has no Desktop command access. ⌘W closes the focused preview.
Right-click a chat link to copy its address or open it elsewhere. **General →
Web links** can also route links to the system browser, Aside on macOS, or a
chooser. A failed launch returns to the chooser. **Browse on the web** under
**Apps & plugins** keeps its separate Aside action. Previews support public HTTP and HTTPS addresses
and explicit localhost development addresses. Pop-ups, downloads and permission
requests are disabled in previews. Use an external browser for those workflows.

Recognized HTTPS links in your messages and assistant replies carry a
monochrome service icon, including Slack, Discord and GitHub. These icons
are bundled locally. Copying a Slack, Discord or Telegram ID in Gateway
also lets the current chat label that ID once you send it. Those labels
last only in that open chat and never change the text sent to Hermes.

While Hermes is using a browser or computer, a compact window in the chat
shows the current action. Expand it or minimize it to a single line.
**Last capture** shows the latest image Hermes returned for the same task.
When none is available, the moving pointer indicates activity. Desktop
does not record your screen or grant control of the private web preview.
Open **Overview → Browser** to inspect earlier actions and available captures.

**Settings → Agents** groups current work, pending requests and paused or
blocked runs for the connected profile. Select a row to open the conversation
and inspect the work. Enable **Show overview when a subagent starts** to reveal
activity for the conversation in view. It never switches conversations or approves work.

## Updates and recovery

Open **Settings → Updates** to see installed versions of Hermes Agent, OMH
and Desktop. A download icon appears beside Settings in the sidebar only
when a newer release is available. Select the icon to review the versions and choose what to
install. **Update Desktop** is separate from **Update both** and requires the
app in `~/Applications`. Checks run off the chat thread. They use public release
metadata from GitHub and the npm registry, without prompts or credentials.
**Check for updates** refreshes cached results. An unavailable feed is marked
as such. Set `OMH_DESKTOP_UPDATE_CHECK=0` to disable release checks. Desktop
also respects the OMH launch and TUI update check opt-outs.

With release checks on, **Update Hermes** and **Update OMH** appear only
for confirmed newer releases. **Update both** requires two newer releases.
If a check fails, retry **Check for updates**. Manual updates remain available
when checks are disabled or you are browsing local history.
**Update both** runs Hermes first and stops if that step fails. Confirm once for
the selected operation. Desktop checks for known running work and decisions.
From **Browse local history**, check that work is idle yourself before confirming.
The updaters require network access. Their fixed commands are
`hermes update --yes --no-gateway-restart` and
`omh update --yes --no-restart-gateway`. Desktop calls OMH through its installed
Python interpreter and refreshes its own adapter after activation. A shared gateway
may keep older code until its next restart. A profile repair warning remains
visible even when the new OMH version is active. During long updates the
page shows elapsed time and available Hermes stages. A macOS permission
dialog may be waiting behind another window.

After a successful update, select **Restart Desktop** or **Later**. After **Later**,
restart from **Settings → Updates** when ready. The shared
gateway stays running unless you explicitly select it. The gateway has its own
restart action in **Settings → Updates**. Desktop requests the selected
profile's guarded Hermes restart. It never overrides a live-work refusal.
While Hermes reports a pending restart for this installation, the sidebar
and **Settings → Updates** keep a warning even after **Later** or a relaunch.
Once you confirm a gateway restart, an explicit live-work refusal queues
a guarded retry every 15 seconds while the window is visible and the profile
is idle. Only the gateway is retried. Use **Cancel idle restart** in Updates
to stop waiting. A new update, a profile change or a disconnect cancels that
permission. Other errors require a fresh decision. The warning clears when
Hermes removes its restart marker, which may require restarting other runtimes. Finish or clear pending drafts
and attachments before restarting Desktop.

After a disconnect, Desktop retries the local connection with increasing delays.
Returning to the app or coming online also checks the connection. The renderer
keeps drafts while open, reads the profile's inventory again and resumes only
sessions that Hermes lists as resumable. It refreshes histories, tasks and pending
approvals. Check the latest response before manually retrying interrupted work.
Recovery never submits a prompt, answers a decision or restarts an interrupted
model request. Foreground Persistent work can need an explicit resume.

Across launches, Desktop stores IDs for up to 24 open conversations per profile and the
selected conversation. It does not save a copy of chat history. **Keep drafts after quitting**
also stores unsent text in local plaintext when enabled. Turning it off removes
those saved drafts. File access and staged approvals do not survive a restart.
A fresh draft needs an explicit project choice again.

Steering and stopping a reply leave the composer clear. Do not add a stop
banner, a transcript notice or an attention badge for these actions. Earlier
prompts remain available through Command history. Provider failures and limits
appear under **Needs you** and in the Inbox. If the original
prompt is available, **Restore prompt** puts its text back in the composer.
Check the latest replies and terminal results before sending again. For a full
context window, **Prepare /compress** stages the Hermes command for review.
For provider limits you can switch models or wait until the displayed reset
time, when the provider supplies one.

**Settings → Updates → Keep interrupted prompts after quitting** is off by
default. When enabled, Desktop saves one pending or interrupted prompt per
open session in local plaintext, up to 32,768 characters. Dismissing recovery
removes the saved prompt for that session. Disabling the option clears these
copies for the current profile. Hermes can also identify a failed turn in its
own history even when this option is off. Reattach files yourself.

Use **+ → Command history** to search up to 200 recent prompts and terminal
commands in the current conversation. You can restore a prompt as text or copy
a command. **No result** means Desktop has no completion receipt. The list is
rebuilt from Hermes history and recent in-memory entries. The app does not
save a second terminal log. Some entries, including likely credentials and
internal instructions, are excluded.

**Context compacted** appears when the Hermes compression count increases.
Expand the divider to inspect earlier turns still available in this window.
Desktop also folds long conversations locally, keeping the last six turns
visible once a conversation reaches twelve turns. Expanding and collapsing
the display never changes the model's context.

## Model routing and approvals

The picker caches model choices in memory for one minute per live session and
separately for new drafts. It keeps prior results visible during refresh and
clears them when the profile or connection changes. **Refresh models** asks
Hermes for an updated list.

The composer shows the conversation model and reasoning level together. Choose a
model and click an effort level to apply both, or select **Use model** to keep a
compatible current level. The picker narrows the available levels for known models.
Hermes controls what is actually used. If the route clamps the level, hover over the
model to compare the requested and effective settings.

Open **Model routing** to see the active profile, settings file, provider matches and
category overrides. Choose a category and select the effort next to a model to save
that combination. **Apply** keeps the current effort if supported. **Reset to default**
asks for confirmation for that category. Expand **Routing order** to compare the saved
order and available routes. Changes affect new delegations.

For a folder, switch the routing scope to the project and select **Use profile** to
create a preset. Duplicate the active preset to try a different route. Reset a category
to inherit the profile again. The active selection applies to future delegations in
that exact directory on that profile. OMH saves overrides under
`$OMH_HOME/routing/projects/`, keyed by profile and folder. No checkout configuration
is loaded. Configured backend policies and explicit owner routes retain precedence.
Other sessions in the same folder share the selection.

In the DAG, a corner icon identifies the planned category, such as a pen for
writing. Colored lines follow the worker models reported for this run.
Cards and **Layers** show a short task description and the worker's recorded
reasoning level when available. Select a card to read the unclipped summary.
**Expand DAG** opens a model legend and a live inspector. Select a node to see
execution time, output tokens, attempts, tools and dependencies. **Completed**
describes the worker, **Accepted** describes its result and **Verified** applies
to the goal. A missing model stays unattributed. Open **Commands** to inspect available command records, receipt
results and exit codes. Missing evidence stays unobserved. A failed node can show
**Retry node** when OMH permits another repair. Choose the original route or an
available alternative and confirm. Hermes receives the request in this conversation
and can add a new repair node. The failed attempt remains visible. The model picker
respects pinned owners and the profile’s delegation backend. Choosing a model for a
repair leaves the saved routes unchanged.

If all workers have returned but a handoff still needs to be accepted, choose
**Continue DAG**. Review the next step before sending it. Desktop rechecks the
same run, session, workers, pending decisions and remaining budget. It sends the
OMH follow-up only after confirmation. Starting another run is unnecessary.

With the updated OMH plugin, a local DAG checks its automated criteria before saving
a new graph or extension. If a command is unsupported, correct that criterion and
retry the same run ID. The check still has to run successfully. Previously recorded
graphs and their evidence stay intact.

Select **Settings → General → Command approvals** and confirm **YOLO** to auto-accept command
approvals in this conversation. Only enable it for work you trust. Select it again to
turn it off. An inherited profile setting is identified separately. This control never
rewrites your profile's approval mode. Clarifications still require an answer.

Open **Inbox** for pending approvals and interviews across conversations in the
connected profile. Choose one to answer in its original conversation. Waiting entries
from history can require the original client. Cancelled requests disappear.

Select a foreground **Persistent** goal to see its progress, round and time limits,
and the latest 96 observed transitions. Costs come from Hermes session records,
including earlier work and recorded child sessions. A tilde marks estimates and ≥
marks incomplete totals. An unpriced session has no dollar figure. The timeline
stores counters, timestamps relative to start, state and recorded cost beside the
checkpoint. A completed goal keeps its observed duration when reopened. Older
checkpoints without a finish observation have no duration.

On macOS, select the microphone to dictate into an editable draft. The words appear in
the draft while you speak, above a waveform and the elapsed time. Select the square to
stop and keep the text, the cross or Esc to discard it, or the send arrow or Enter to
send it once the last words are in. Dictation stops after five minutes. Switching
conversations or leaving the app closes the microphone and keeps the text.

On Macs with Apple silicon, dictation recognizes the language of each sentence by itself,
so you can change languages while you speak. The first use downloads the Whisper
large-v3-turbo speech model (574 MB) to
`~/Library/Application Support/dev.ohmyhermes.desktop/speech` and checks it against a
fixed checksum. Delete that folder to free the space. The model runs inside the app, and
audio never leaves the Mac. Until the download finishes, and always on Intel Macs, the
macOS recognizer listens in the first of your System Settings languages that it supports
on the device. That recognizer also asks for speech recognition access.

Building the macOS app for Apple silicon from source requires CMake (`brew install cmake`).

## Memory

Select the gear next to the profile to open **Memory**. Choose whether new conversations
use long-term notes and profile preferences, whether memory writes require review and
when OMH recalls reviewed context. These settings apply to the active profile. The
usage counts cover local files only. In **Memory graph**, switch between personal and
project records, then select a node to explore its recorded connections. Select a project
first to see project records. Pending candidates stay separate from the graph.
Open **Review** to inspect pending Hermes changes and personal or project OMH
candidates. Confirm approval or rejection for the selected item.

Open **MEMORY.md** for long-term notes or **USER.md** for your preferences. Switch
between **Entries** and **Source** to read the active profile's local files. In Entries,
press Cmd/Ctrl+F to search. The viewer is read-only and loads each file on demand.
It keeps the contents separate from the reviewed OMH graph. Open **History** to save
a local snapshot and compare a prior version line by line before confirming a restore.
Desktop also takes snapshots around approvals and restores. It keeps up to 20 versions
per file. External edits between visits may have no snapshot. If the file changes
while comparing, reopen the comparison before restoring. Escape returns to the overview.

Under **General**, toggle **Typing particles**. Small dots
appear briefly above the composer as you type or send a message. The effect stays
idle between inputs and respects reduced motion.

## Apps and plugins

Open **Apps & plugins** in the sidebar. **Apps** lists the outside services Hermes can
connect, such as Gmail, Slack and Notion, by category. **Plugins** shows official and
verified Hermes plugins first; search or **Show all** reaches the community ones.
**Installed** holds the apps and plugins of the active profile. The screen follows the
system language in English and Korean.

Press **Connect** and finish in your browser. Press the same button again to cancel.
App connections go through Nous. The first time, Desktop asks once: sign in to Nous, or
connect without signing in. The second choice creates a Nous guest ID for this profile,
still connects through Nous, and hands its apps over when you sign in later. Nothing is
created before you choose. Select a connected app to see its accounts, add another one,
disconnect one, or turn the app off for this profile. An account you began to add but
never signed in to is not listed. An example question goes into your draft and is never
sent for you.

A plugin runs code on this computer with your access and may install Python packages.
Official and verified plugins install with one press. Desktop stops and lists what a
plugin asks for when Hermes needs your consent, and always before a community plugin.
It installs only the commit Hermes inspected, and never accepts a request or overrides
a security scan for you. Before it accepts an update that asks for more, it checks that
the update is still the one you read. Select an installed plugin to update it, turn it
off or remove it. Removing asks once and deletes the plugin's folder.

Both lists come from Hermes. Desktop keeps the last good copy on this computer, shows
it at once and refreshes it behind the screen. The adapter downloads pictures from the
app logo host and GitHub only, checks their type, file size and dimensions, and caches them.

## Appearance

Open **Settings → Appearance** to change this device across all Hermes profiles.
Choose Dark, Light, OMH Rose, Amethyst, Pure Black, Graphite, Burgundy or Hermes
Agent. **Follow system** switches between Dark and Light. On macOS, select one
of eight Dock icons or use **Match theme**. Your choice returns when Desktop
launches. Finder and the signed app bundle keep the packaged icon.

On macOS, **Window transparency** lets the desktop behind the main window
show through. It starts at 0% and fades the entire window, including text,
by up to 15%. Reduce Transparency in macOS keeps the window opaque.

Under **UI zoom**, use the presets or the − and + buttons to scale the whole
interface from 75% to 125% in five-point steps. Hold `Cmd` (macOS) or `Ctrl`
(Windows/Linux) and press `+` or `=` to zoom in, `-` to zoom out, or `0` to
reset to 100%. Desktop remembers the zoom on this device across windows and
restarts. In the image viewer, unmodified keys still control the image.

**Text size** separately sets the chat and composer font from `12px` to `20px`
(default `14px`) with the slider or presets. The shortcuts above used to change
this setting. Zooming or resetting zoom preserves your saved text size.

Under **Chat background**, choose Aurora, Contours, Dots, a color or a local
photo on Mac. Change **Opacity** independently and switch between **New chat**
and **Conversation** to preview the result. Photos also have blur, fit and
alignment controls. Desktop dims the background behind messages.
**New chats only** hides it after the first message. Reduce Transparency
hides decorative backgrounds.

On Mac, choose a still PNG, JPEG, WebP or HEIC file up to 32 MiB, 64 megapixels
and 16,384 pixels on either side. Desktop saves one local JPEG copy up to 2,560
pixels on its longest side, without source metadata. It never attaches the
background to a message. **Restore defaults** returns to Dark, Classic and None.
Use **Remove photo** to delete the saved copy. Your original file stays intact.

The app icon joins the wordmark’s three-feather wings to a geometric H and uses its violet,
pink and rose gradient on the desktop’s charcoal background. Regenerate the tracked icon sizes
from `icon.svg` with `pnpm tauri icon icon.svg --output <temporary-directory>`, then
copy the matching filenames into `src-tauri/icons/`.

## Answer interviews

Open a conversation under **Needs you** to answer a pending Hermes question.
For a single choice, typing a custom answer replaces the selected option.
For multiple choices, a custom answer is included alongside checked items.
Closed questions allow only their offered values. The **Reply** button or Cmd/Ctrl+Enter
submits the current set. **Skip** declines that request. Unsubmitted choices stay
with the pending question in memory when you switch conversations.

## In a conversation

Type `$` to find a skill, start a message with `/` for commands and skills, or type `@` to mention workspace files or recent local conversations.
Arrow keys move through suggestions and Tab completes one. The composer highlights recognized skills in violet, commands in blue and `@` mentions in green.
Desktop asks Hermes to expand the selected skill in the active session.

While Hermes works, Enter and the send arrow deliver text to the current turn. **Settings → General → Queue follow-ups** makes both actions hold messages above the composer instead. Cmd/Ctrl+Enter queues a message regardless of that setting. Choose **Send now** on any queued item to deliver it immediately. Other queued messages run in order after clean completions. A failed turn pauses automatic delivery. Command approval settings are in **Settings → General**.

Keep the default right side of the chat header limited to search and overview.
Use the conversation menu for sharing and forks, and the command palette for
Gateway. Leave usage in Settings and the command palette. Keep the profile
footer clear of additional launchers.

Keep the composer toolbar limited to attachments, model selection, dictation when available, and the send arrow. Place optional controls in Settings and show queued rows only when a follow-up is waiting. The send arrow stays in place while a reply streams.

Hover over a persisted user message in an idle local conversation and select **Rewind & edit** to truncate later turns in Hermes after confirmation and resend an edited prompt. Press **Cmd/Ctrl+F** inside a conversation to highlight and step through matching text, or type in **Cmd/Ctrl+K** to search message contents across eligible local sessions in the current profile.

When multiple conversations are open, a tab strip appears above the chat (configurable under **Settings → General → Show open conversation tabs**). Selecting a subagent in **Overview** opens a live stream inspector polling `subagent.tail`, with inline **Steer** and confirmed **Interrupt** controls while the subagent is active. Right-click a conversation in the sidebar to rename it in Hermes (`session.title`, falling back locally if unsupported) or permanently delete an idle conversation after confirmation (`session.delete`). Desktop remembers its window size and monitor-validated position across launches, and **Settings → Updates → Diagnostics** shows the redacted `adapter.log` tail for troubleshooting.

| Action | Behavior |
| --- | --- |
| Enter, Shift+Enter | Submit or steer the active turn, or insert a newline. IME composition keeps Enter. |
| + | Attach images and files, inspect workspace files, ask a side question or find a command. |
| /todos | Show the session checklist. Hermes Todo updates replace the list. An OMH projection fills in for older sessions. A finished list folds, then leaves a few seconds after the turn, or as soon as you send the next prompt. The tasks button at the top right brings it back. |
| /dag, /dag followed by a task | Inspect the latest session graph, or send the installed OMH workflow through Hermes. Switch between the graph and **Layers** to see dependencies. Select a node for its recorded status and evidence. |
| /agents followed by a task | Ask Hermes to load the installed delegation workflow. |
| /persistent start followed by a goal | Begin bounded foreground work. Pause, resume and stop are available above the composer. Leaving the view pauses automatic continuation. |
| /persistent background followed by a goal | Review the board and objective before creating a Hermes Kanban card. A receipt establishes registration. A worker must run separately for the goal to advance. |
| /persistent status followed by the task ID and board | Read the bound card status. |
| /btw followed by a question | Show the side answer in a separate disclosure in this conversation. |
| Fork | Branch via the Hermes session owner. |
| Cmd/Ctrl+T, N | Open a conversation in the current project, or start a conversation with no project selected. |
| Cmd/Ctrl+W, Shift+T | Close the current conversation or the last window, or reopen the most recently closed conversation. |
| Ctrl+Tab, Ctrl+Shift+Tab | Move to the next or previous conversation. |
| Cmd/Ctrl+1–8, 9 | Go to a numbered open conversation or the last one. |
| Cmd/Ctrl+Shift+I | Open the approval and interview inbox. |
| Cmd/Ctrl+Shift+H | Search prompts and terminal commands in this conversation. |
| Up, Down | Recall recent text prompts from an empty composer, then move back toward a blank draft. |
| Cmd/Ctrl+K, P, Shift+P | Search conversations and actions, find files, or open the command palette. |
| Cmd/Ctrl+O, B, Alt+O | Choose a project, toggle the sidebar, or toggle overview. |
| Cmd/Ctrl+comma, Cmd/Ctrl+/ | Open settings or the shortcut guide. |

The header shows only the current conversation. Select another conversation in the sidebar.
Unsent chats appear under **Drafts** when you switch away. The last 12 closed conversations
can be reopened while the window stays open. Each new chat has its own approval settings.

Choose **+ → Attach images & files**, drop files on the conversation, or paste an image
into the draft. A regular message can include up to 12 files, including at most
10 images, up to 20 MiB each and 40 MiB total. Without text the draft shows the default request to review the files.
The desktop checks selected paths before sending. Remove an attachment with its ×.
Click a thumbnail to review the image before sending. Check the contents yourself
before sharing anything with your model provider.

Sent photos appear above your message. Images from a reply or a sequence of tool
calls appear together in the conversation. Scroll sideways or use the arrows to
see the rest. Expand **Tool details** for the underlying calls. When Hermes only
records references, the group does not claim that the images were viewed.
The original caption stays separate from generated OMH context and document text.

In the image viewer, use **←** and **→** to switch images, **+** and **−** to
zoom, **1** for actual size and **0** to fit. Drag a zoomed image to pan. Copy
the visible image as a PNG where clipboard access is available. **Esc** returns
to the selected thumbnail.

Previews load locally as images come into view. Desktop keeps small thumbnails
in memory for the current chat. Reopening a session depends on the files or
embedded data Hermes retained. Read-only local history can recover cached
attachments without opening workspace paths. Missing or unsupported images
offer a retry. Remote links never fetch images automatically.

PNG, JPEG, GIF and WebP use Hermes image input. UTF-8 text and source files, PDF,
DOCX, XLSX, PPTX, MP3, WAV, M4A, MP4 and MOV use Hermes file references. Reading
their contents depends on the installed gateway, model and tools. Older Hermes
versions may lack file attachments. The desktop does not upload files independently.

The chat shows **Thinking** while Hermes is preparing its response and names active
file, command and delegation work as events arrive. Open a command to inspect available
output, elapsed time and exit status. Copy commands and output separately. Consecutive
calls of the same kind share a count starting with the second command, file
operation, search, GitHub request, Git command or browser navigation. The
summary updates as results arrive. Expand it to see every call in order.
Monochrome icons distinguish Git, GitHub, GitLab, browser navigation and
recognized messaging, productivity and issue tracking tools. Chat messages
separate groups.
Failed, blocked or interrupted steps remain visible. A recorded call with
no result stays unconfirmed.

File actions show the path or search term alongside the action. For example,
you can follow `Reading src/app.js` and expand it to inspect the line range
and output. Repeated reads of one path are counted separately from reads of
different paths. Review, Terminal and Browser use the same activity labels
as chat. Expand **Raw details** for the original tool name and payload.

For a foreground timer such as `sleep 600`, the chat counts down from the
observed start. When the timer expires it waits for the tool result. A process
wait shows elapsed time. Restored calls with no reliable start show no clock.

Short progress updates stay close to the tools they describe. Hover over an
update or use Tab to reach its actions. The final reply keeps its full layout.
Turn off **Settings → General → Compact progress updates** to show every
reply at full size. This setting only changes how Desktop displays the thread.

Copy a reply or check its age below the text. In a local session, use the
thumbs to add, switch or remove a reaction on a saved reply. Hermes stores the
reaction with that message. This requires a gateway with `message.react`.
Fork on the latest reply copies the whole idle conversation into a new session.

The overview is a card beside the conversation. It opens by itself when the conversation has changes, pull requests, subagents, background tasks or artifacts and the window has room. Closing it holds for that conversation. Turn this off under **Settings → General → Show the overview automatically** or in the card's ⋮ menu. The same menu opens the resizable **Workbench** panel (drag its left divider to adjust width) with five tabs:
- **Overview** groups session tool output, observed Pull Requests (with state icons and hover detail cards strictly from session records), subagents, background jobs, and artifact shortcuts alongside Review (`+added -removed` diff stats), Files, Terminal, Browser, and Apps & plugins.
- **Files** provides a collapsible workspace folder tree, bounded read-only text search (`workspace.grep`), and a syntax-highlighted viewer for visible UTF-8 files and images (skipping links, dotfiles and sensitive files). Click a line number (or Shift+click a range) and choose **Cite** to insert `@path:L10-L24` into the composer draft.
- **Artifacts** collects recorded file diffs and structured assistant plans from the conversation so you can attach multiple inline review comments per line or section, send them back as one structured prompt, or choose **Approve & Proceed**.
- **Preview** runs an on-demand loopback-only HTTP proxy (`127.0.0.1` ephemeral port) for a user-selected local development server (`http://localhost:<port>`, `http://127.0.0.1:<port>`, or `http://[::1]:<port>`), with responsive viewport presets (`Fit`, `1280`, `768`, `390`), WebSocket HMR tunneling, a **Pick** Design Mode DOM element inspector, live **Console** and **Network** error capture, and structured DOM controls (**Snapshot**, **Highlight**, **Click**, **Fill**, **Query**, **Scroll**). Captured element citations, DOM snapshots, and errors can be inserted into the composer draft for review before sending.
- **Rules** previews discovered project (`AGENTS.md`, `CLAUDE.md`, `CONTEXT.md`, `REVIEW.md`, `CONTRIBUTING.md`) and profile instruction files alongside session skills for quick insertion.

Use **Cmd/Ctrl+Shift+N** to open an additional Desktop window (`omh-win-*`) or select the pop-out button in the **Workbench** header to detach Overview, Files, Artifacts, Preview, Rules, or DAG into a separate inspector window (`omh-pop-*`). Guest web preview windows (`link-preview-*`) remain strictly isolated without Desktop command or event access. Live updates reconcile DOM nodes incrementally in place (preserving text selection, focus, open disclosures, and mounted preview iframes), long threads beyond 80 messages window earlier turns behind an expandable **Show earlier messages** bar, and the Python adapter dispatches mutating RPCs and urgent interrupts/approvals off the event pump thread so streaming and Stop/Approval controls stay responsive.

Chat replies strip internal private-use model citation markers (`\uE200…\uE201`) while preserving entity names, render rounded GFM tables with column alignment, GitHub Alert callouts (`[!NOTE]`/`[!TIP]`/`[!IMPORTANT]`/`[!WARNING]`/`[!CAUTION]`), semantic badges for GitHub PRs/issues/commits/releases, GitLab MRs, Linear/Jira issues, clickable workspace `file://` line citations, fenced `mermaid` flowcharts and sequence diagrams as inline SVG (with a collapsible **Source** block), fenced `a2ui`/`chart` JSON blocks as bar charts, KPI cards or tables, and inline (`$...$`) or display (`$$...$$`) math expressions without fetching external assets.

**Automations** lists Hermes jobs including paused ones and offers confirmed creation (with quick cron presets and a live **Next 5 runs** local-time preview), pause and resume.

**Places** provides a read-only profile hub across **Work Board** (`plugin.omh.work_board`), **Signals** (watches, cron incidents, executions, suggestions, Conduit events), **Cron Inbox** (gateway RPC with read-only SQLite fallback), and cross-session **Artifacts**. **Settings → Updates** includes read-only **OMH Doctor** checks, **Settings → Model routing** includes loopback-only **Local runtimes** discovery (`Ollama`, `llama.cpp`, `LM Studio`, `vLLM/MLX`), **Workbench → Rules** supports offline **skill-eval** compatibility badges, **+ → Proofread draft** runs opt-in local loopback proofreading without auto-sending, and the **DAG inspector** supports live `plugin.omh.dag.changed` push refreshes alongside confirmed **Pause DAG**, **Resume DAG**, and per-node **Stop node** controls.

## Runtime boundary

- The Rust host serves bundled files with a local-only content security policy (`frame-src` restricted strictly to `http://127.0.0.1:*` for the opt-in localhost preview iframe) and
  opens native file dialogs. It starts one installed OMH Python interpreter using
  `-I -B -u` and the bundled adapter on private JSON-line pipes.
- The docked **Preview** loopback proxy starts only on explicit user request, binds solely
  to `127.0.0.1:0`, enforces `Host` and `Origin` checks, blocks redirects off the selected
  localhost origin, serves its same-origin inspector script under a per-session 256-bit
  random token, authenticates every `postMessage` command with that token without exposing
  `eval`, never grants Desktop IPC access to the sandboxed iframe, and tears down cleanly
  when stopped or when Desktop exits.
- The default interpreter comes from the installed `omh` entry point or the managed
  OMH environment. Set `OMH_DESKTOP_PYTHON` to an absolute interpreter path to select
  another installation. Hermes discovery uses its packaged Python launcher or virtualenv,
  including `HERMES_PYTHON_SRC_ROOT` and `HERMES_PYTHON` overrides.
- The adapter uses the OMH TUI gateway transport. A busy attach may retry before
  any session request. There is no new network listener, model client, shell RPC or
  modification to Hermes core. Hermes owns its shared gateway, prompts, history,
  model execution, tool approvals and automation scheduling.
- Selecting a remote machine starts one non-interactive SSH connection.
  Desktop sends its fixed archive reader over the private pipe and runs it
  in memory under the remote OMH interpreter. The reader accepts only inventory,
  history, profile document and usage queries. Desktop disables agent and
  port forwarding and requires a trusted host key. The reader installs no
  files or services and cannot restart a remote gateway.
- Native setup accepts only install, plugin activation and account setup actions for
  validated profile names. These operations open Terminal after confirmation. The adapter
  restricts session operations to the connected profile and live handles. Approval
  and clarification choices must match a live request. Secret requests are declined.
  Execution still uses the person's actual Hermes tool permissions.
- App connections and plugin changes use Hermes' own gateway methods with a fixed list
  of actions and fields, and only for names the catalog or the profile already lists.
  Desktop opens a sign-in page over HTTPS only and does not log or save its address. The
  Nous sign-in runs Hermes' own sign-in in a short-lived helper; Desktop never sees a token.
- Todo and DAG have separate identities. The desktop displays model attribution only
  when the run supplies it. Foreground Persistent checks session ownership, admission
  and budget before another turn. It pauses on decisions and connection changes.
  Closing the app detaches the foreground client. Background cards remain with Hermes.

## Build and verify

The UI uses native ES modules without a bundler. Use Rust, platform Tauri 2 prerequisites,
Node 22.12 or later and pnpm. Keep the repository's `install.sh` two levels above this
directory for the macOS build. From this directory run the following commands.

```sh
pnpm install --frozen-lockfile
pnpm test
cargo clippy --manifest-path src-tauri/Cargo.toml --locked -- -D warnings
pnpm tauri build -b app
```

The macOS build produces `src-tauri/target/release/bundle/macos/Oh-My-Hermes.app` with an
ad hoc local signature. For development, `pnpm dev` uses the local adapter source.
Run the adapter checks from the repository root in an OMH Python environment.

```sh
uv run python -m unittest discover -s apps/omh-desktop/tests -v
uv run python apps/omh-desktop/tests/live_smoke.py --hermes-source "$HOME/.hermes/hermes-agent"
```

The second command is an opt-in macOS integration test. It requires a Hermes checkout
with a virtualenv, no project `.env`, and macOS sandbox-exec. It creates disposable
profile and project directories, a loopback-only scripted model endpoint and a real
Hermes gateway. It verifies mixed file and image submissions, six-photo messages and byte-for-byte
image recovery after temporary files are released, including in offline history.
It also checks model selection, streamed replies, tool calls, Todo and
DAG recovery, foreground continuation, side questions, branching, and a Kanban receipt.
The test server and scripts are excluded from the packaged app.

The local build has been exercised with OMH 6.0.1, the 7.0.0 source tree and Hermes
Agent 1.0.8 and 1.1.2. Other gateway versions may offer a different catalog or reject an operation.
The **OMH Desktop release** workflow builds all four native targets on pull
requests without signing credentials. For normal releases, dispatch on `main`
with only `publish` enabled. The workflow verifies all five packages before
signing the two Mac apps with Developer ID on a fresh runner. Both must pass
Apple notarization, ticket validation and Gatekeeper assessment after extraction
with both ditto and the Desktop updater. Missing credentials or failed checks
block publication. The workflow downloads each published file to verify its bytes.

**0.1.28 only.** A manual `workflow_dispatch` on `main` with `publish=true`,
`adhoc_macos=true` and `notarize_only=false` publishes the verified packages
with their ad hoc Mac signatures. This skips Developer ID signing and Apple
notarization. The workflow rejects this option for any other version.

For maintainers, restrict the GitHub environment `omh-desktop-apple` to the
`main` branch. Store a base64-encoded Developer ID Application PKCS#12 identity
in `APPLE_CERTIFICATE`, its password in `APPLE_CERTIFICATE_PASSWORD`, and the
matching `APPLE_TEAM_ID`, `APPLE_ID` and app-specific `APPLE_PASSWORD` there.
After enrollment or rotation, dispatch with only `notarize_only` enabled to
submit both builds to Apple without changing the public downloads. This option
also prevents publication if `publish` is selected. If Apple rejects a
submission, use its ID with `xcrun notarytool log` from an authenticated Mac.
An installer check does not measure provider quality or background task completion.

The gradient wordmark uses the repository's Oswald font. Model marks come from Lobe Icons.
The font and icon notices ship under `ui/assets`.
