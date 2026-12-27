# Oh-My-Hermes Desktop

A standalone Tauri client for a local Hermes Agent installation with OMH. The application
identifier is `dev.ohmyhermes.desktop`. It can coexist with omher. It has no dependency on
omher's build products, terminal emulator, chat history, profiles or process manager.

## Start or resume a conversation

1. Install and configure Hermes Agent and OMH first. Check the profile in `omh` and run
   `omh doctor` if necessary. The desktop client does not install a model, change the
   active CLI profile or collect credentials.
2. Launch Oh-My-Hermes. A configured active Hermes profile with the OMH plugin opens
   directly. Otherwise, review the detected profile and choose **Continue**. The profile
   menu at the bottom of the sidebar lets you switch accounts.
3. Resume a conversation from the sidebar to keep its working directory, or start a new
   one. In a new conversation select **Choose project** (Cmd/Ctrl+O) beside Send. Pick a
   recent project, select **Open folder…**, or explicitly choose **No project**. You can
   draft and choose a model before making this choice. Enter opens the picker if needed.
   Closing it keeps the draft and sends nothing. Selecting a folder in an existing
   conversation starts a separate chat. A read-only origin stays read-only.
4. The first send creates the session and applies the staged provider, model and reasoning
   choices before submitting the prompt. Hermes may require separate confirmation for a
   model change. The draft remains available to send after that confirmation. Only the
   installed Hermes decides which reasoning levels apply. The provider may charge for
   turns or tool use, including automatic follow-ups.

**No project** gives each new chat its own durable directory beneath
`~/Library/Application Support/dev.ohmyhermes.desktop/Workspaces/`. This sets the initial
working directory. Existing Hermes tool permissions still apply. The desktop keeps up to
eight recent folder paths per profile and never automatically selects one for a fresh draft.

## Organize conversations

Open **Conversations** in the sidebar to group by **Status** or **Project**. The app remembers
this choice per profile. The same menu lets you refresh the list.
Status orders the groups by **Needs you**, **Working**, **Unread** and **Idle**. Project
groups conversations by their recorded working directory. Equal folder names include
enough parent directories to tell them apart. **No project** collects chats created in
the app's separate directories. **Unknown folder** is for older or incomplete records
without a reliable path. The sidebar never resumes a chat to discover its directory.
Choose a group heading to collapse it. The plus button starts a draft in that project
or selects it for your current unsent draft. Sending is still a separate action.

When a reply arrives in another chat or an inactive window, its unread
marker remains until the conversation is focused. Read markers use session IDs and activity
metadata stored locally per profile. The first inventory is a baseline. Offline history has
temporary handles and does not change live read markers. Drafts and loaded messages stay in
memory. Switching profiles detaches the previous client on the next connection.
For an unavailable gateway, **Browse local history** uses the local read-only inventory.
It shows up to 500 eligible conversations and a bounded transcript. Choose **Reconnect to
Hermes** for live work. No prompts are queued offline or replayed after an ambiguous reply.

## Appearance

Select the gear next to the active profile to toggle **Typing particles**. Small dots
appear briefly above the composer as you type or send a message. The effect stays
idle between inputs and respects reduced motion.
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

| Action | Behavior |
| --- | --- |
| Enter, Shift+Enter | Submit or steer the active turn, or insert a newline. IME composition keeps Enter. |
| + | Attach up to 12 images, inspect workspace files, ask a side question or find a command. |
| /todos | Show the session checklist. Hermes Todo updates replace the list. An OMH projection fills in for older sessions. |
| /dag, /dag followed by a task | Inspect the latest session graph, or send the installed OMH workflow through Hermes. Select a node for its recorded status and evidence. |
| /agents followed by a task | Ask Hermes to load the installed delegation workflow. |
| /persistent start followed by a goal | Begin bounded foreground work. Pause, resume and stop are available above the composer. Leaving the view pauses automatic continuation. |
| /persistent background followed by a goal | Review the board and objective before creating a Hermes Kanban card. A receipt establishes registration. A worker must run separately for the goal to advance. |
| /persistent status followed by the task ID and board | Read the bound card status. |
| /btw followed by a question | Show the side answer in a separate disclosure in this conversation. |
| Fork | Branch via the Hermes session owner. |
| Cmd/Ctrl+K, P, Shift+P, N, B, Alt+O | Search listed conversations and actions, find files, find commands, start a conversation, toggle the sidebar, toggle overview. |

The overview groups session tool output, subagents and background jobs when returned.
Review, Terminal activity and Browser activity show recorded tool calls. They do not
execute a shell or embed a browser. The file view previews bounded, visible UTF-8 files
inside the selected folder, skips links and sensitive file types, and can insert a path
into a draft. **Plugins** inspects the installed catalog. **Automations** lists Hermes
jobs including paused ones and offers confirmed creation, pause and resume.

## Runtime boundary

- The Rust host serves bundled files with a local-only content security policy and
  opens native file dialogs. It starts one installed OMH Python interpreter using
  `-I -B -u` and the bundled adapter on private JSON-line pipes.
- The default interpreter comes from the installed `omh` entry point or the managed
  OMH environment. Set `OMH_DESKTOP_PYTHON` to an absolute interpreter path to select
  another installation. Hermes discovery uses its existing source and virtualenv,
  including `HERMES_PYTHON_SRC_ROOT` and `HERMES_PYTHON` overrides.
- The adapter uses the OMH TUI gateway transport. A busy attach may retry before
  any session request. There is no new network listener, model client, shell RPC or
  modification to Hermes core. Hermes owns its shared gateway, prompts, history,
  model execution, tool approvals and automation scheduling.
- The renderer only sees the permitted operations in `adapter/bridge.py`. The adapter
  restricts session operations to the connected profile and live handles. Approval
  and clarification choices must match a live request. Secret requests are declined.
  Execution still uses the person's actual Hermes tool permissions.
- Todo and DAG have separate identities. The desktop displays model attribution only
  when the run supplies it. Foreground Persistent checks session ownership, admission
  and budget before another turn. It pauses on decisions and connection changes.
  Closing the app detaches the foreground client. Background cards remain with Hermes.

## Build and verify

The UI uses native ES modules without a bundler. Use Rust, platform Tauri 2 prerequisites,
Node 22.12 or later and pnpm. From this directory run the following commands.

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
Hermes gateway. It verifies model selection, streamed replies, tool calls, Todo and
DAG recovery, foreground continuation, side questions, branching, and a Kanban receipt.
The test server and scripts are excluded from the packaged app.

The local build has been exercised with OMH 6.0.1, the 7.0.0 source tree and Hermes
Agent 1.0.8. Other gateway versions may offer a different catalog or reject an operation.
No provider quality, unattended background completion or cross-platform release is implied.

The gradient wordmark uses the repository's Oswald font. Model marks come from Lobe Icons.
The font and icon notices ship under `ui/assets`.
