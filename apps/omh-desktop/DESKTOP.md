# Oh-My-Hermes Desktop

A standalone Tauri client for a local Hermes Agent installation with OMH. The application
identifier is `dev.ohmyhermes.desktop`. It can coexist with omher. It has no dependency on
omher's build products, terminal emulator, chat history, profiles or process manager.

## Open a workspace

1. Install and configure Hermes Agent and OMH first. Check the profile in `omh` and run
   `omh doctor` if necessary. The desktop client does not install a model, change the
   active CLI profile or collect credentials.
2. Launch Oh-My-Hermes. Review the profile, default model and working folder. Choose
   a project rather than a home directory if you intend to preview files.
3. Select **Open workspace**. Hermes may take time to start its shared gateway. Select
   **New conversation** or choose an existing local session. The first send or a
   confirmed model selection creates a new session. A read-only origin stays read-only.
4. Choose a model in the composer. The checkmark follows the confirmed session route.
   The provider and model ID are both part of a selection. The reasoning menu lists
   levels recognized by the installed OMH contract. Hermes decides which ones apply.
   The model provider may charge for turns or tool use, including automatic follow-ups.

The desktop remembers the last selected directory per profile. Drafts and loaded messages
stay in memory. Switching profiles detaches the previous client on the next connection.
For an unavailable gateway, **Browse local history** uses the local read-only inventory.
It shows up to 500 eligible conversations and a bounded transcript. Choose **Reconnect to
Hermes** for live work. No prompts are queued offline or replayed after an ambiguous reply.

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
