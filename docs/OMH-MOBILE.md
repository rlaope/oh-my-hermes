# omh-mobile

omh-mobile is the phone app under `apps/omh-mobile/` for iOS and Android
(Tauri 2 mobile, React UI, a Rust SSH client). It links to one computer the
person owns, shows that computer's state and OMH's state, and opens the OMH
TUI on that computer in a terminal on the phone. Like omher, it is an app, not
part of the `omh` Python package: it makes no model or API call, and the
`omh` side it talks to only reads local state.

The app reaches macOS and Linux computers. It sends every command through a
POSIX login shell (The link, below), so a Windows computer is planned, not
supported: `omh mobile` itself runs there, but the app does not reach it yet.

## What runs where

| Piece | Where | What it does |
| --- | --- | --- |
| `omh mobile status --json` | the computer | Prints one `omh_mobile_status/v1` payload: the host, its CPU, memory, disk and battery, OMH's HUD summary, the menu bar status summary and the mobile session's state. Reads local state only; no network call. |
| `omh mobile session` | the computer | Attaches to the one mobile session, or creates it: a tmux session named `omh-mobile` running `omh`. |
| SSH client, terminal, splash | the phone | Connects over SSH with the app's own key, runs the two commands above through the login shell, and draws the session in xterm.js. |
| Home-screen widget | the phone | Android AppWidget (iOS WidgetKit is planned). It draws the last status snapshot the app saved and opens the app on the session when tapped. |

## The link

- One computer per app install: a label, a host, a port and a user.
- The app makes an ed25519 key on first run and keeps it in its own data
  folder. It shows the public key once, for the person to add to the
  computer's `~/.ssh/authorized_keys`. The app never asks for or stores a
  password.
- The first connection pins the computer's host key (trust on first use) and
  shows its SHA256 fingerprint. A different host key later stops the
  connection and says so; it is never replaced silently.
- Commands run as `$SHELL -lc '<command>'`, so the login PATH (where `omh`
  usually is, such as `~/.local/bin`) applies. That needs a POSIX login
  shell on the computer, which is why the app supports macOS and Linux
  computers only.
- Outside the home network, the person brings their own route (Tailscale or
  similar). The app opens no port and runs no relay.

## One session

`omh mobile session` runs `tmux new-session -A -s omh-mobile <python> -P -m
omh.cli` in the foreground of the SSH terminal, where `<python>` is the
interpreter of the `omh` that was run, so a tmux server started with another
PATH still opens this OMH. It is a child process, not an `exec`: core `omh`
starts processes only through `subprocess` (INVARIANT 1 in
`tests/test_handoff_safety_contract_enforcement.py`). The child holds the
terminal while it runs, and its exit code is the command's. `omh mobile session
--print-command` prints that argv as a JSON array and exits 0. The same call
ends with `\; set-option -t omh-mobile status off` (a `;` argument starts a
second tmux command), so tmux's status line is hidden in this session only,
whether it was made or attached; the person's tmux config and other sessions
keep theirs. It assumes tmux
3.0 or later, which runs a command given as several arguments without a shell.

- There is exactly one mobile session per computer. Opening it again from the
  phone attaches to the same session, so work keeps running on the computer
  while the phone is away and the phone comes back to the same screen.
- When the person quits `omh` in it, the session ends; the next open starts a
  new one.
- Without tmux on the computer, the command runs the same OMH TUI launch
  without tmux and says on stderr, in one line, that the session will not
  survive a dropped connection. The status
  payload reports `session.tmux_available: false`.
- Windows computers have no tmux; there the command runs the OMH TUI directly
  as above (the app does not reach Windows computers yet).

## `omh_mobile_status/v1`

Every field that the computer cannot observe is `null`, never `0` or `false`.
`--json` prints the payload on one line, whatever `--pretty` or
`OMH_JSON_PRETTY` say, because the app reads it out of a login shell's stdout.

```json
{
  "schema_version": "omh_mobile_status/v1",
  "generated_at": "2026-12-09T03:00:00Z",
  "host": {"name": "studio", "os": "darwin", "os_version": "25.6.0", "arch": "arm64", "uptime_seconds": 86400},
  "system": {
    "cpu": {"cores": 12, "load_1m": 2.1, "load_5m": 1.8, "load_15m": 1.5},
    "memory": {"total_bytes": 34359738368, "used_bytes": 20000000000},
    "disk": {"path": "/", "total_bytes": 994662584320, "used_bytes": 500000000000},
    "battery": {"percent": 87, "charging": true, "source": "ac"}
  },
  "omh": {
    "version": "5.0.4",
    "plugin": "ready",
    "active": false,
    "live": false,
    "open_call_count": 0,
    "todo": {"title": "dh-cli QA hardening", "done": 7, "total": 7, "status": "stale"},
    "hud_line": "[omh] v5.0.4 | plugin:ready | target:single | coding-agent:not-selected | cache:56%",
    "hud_schema": "omh_hud/v1",
    "evidence_boundary": "HUD is metadata-only. ..."
  },
  "runs": {
    "menubar_schema": "menubar_status/v2",
    "headline": "OMH ready",
    "summary": "sessions live 0 / total 197",
    "hermes_sessions": {"live": 0, "open": 2, "total": 197},
    "coding_run": {"run_id": "fanout-...", "name": "Generic coding agent", "status": "not_observed", "status_label": "Not observed"},
    "evidence_boundary": "menubar_status/v2 combines read-only Hermes state.db session observation ..."
  },
  "session": {"name": "omh-mobile", "tmux_available": true, "exists": true, "attached_clients": 1, "created_at": "2026-12-09T02:40:00Z"}
}
```

- `system.battery` is `null` on a computer without a battery or where it
  cannot be read.
- `omh.todo` is `null` when no plan todo is recorded; `runs.hermes_sessions`
  is `null` when Hermes' session store was not observed; `runs.coding_run` is
  `null` when the menu bar status selected no run.
- `session.exists` is `false` when tmux answers that no such session (or no
  tmux server) exists, and `null` when tmux is missing or did not answer.
  `attached_clients` and `created_at` are `null` unless the session exists.
- Memory and disk carry bytes, not percentages: the app divides for display.
- `omh` is a projection of `omh hud --json`; `runs` is a projection of
  `omh menubar status --json`. Neither adds a claim of its own: each carries
  the `evidence_boundary` of the payload it comes from.
- The host probes are the standard library, `/proc` and `/sys` on Linux,
  kernel32 on Windows, and on macOS `sysctl`, `vm_stat` and `pmset`, each
  with no shell and a two-second timeout. macOS memory used is active, wired
  and compressed pages, as Activity Monitor's Memory Used counts it.

## Widgets

A home-screen widget cannot keep an SSH connection open, so it never
connects. Each time the app reads a good status payload it saves a snapshot,
`widget-snapshot.json` in its own data folder (`omh_mobile_widget_snapshot/v1`:
the status payload, plus `saved_at` and the link's label and host), and the
widget draws that snapshot with its age. A `null` is drawn as a dash, never as
`0`. Tapping the widget opens the app on the terminal session, or on its first
screen while there is no snapshot yet. Live monitoring is the app's own screen.

- Android (AppWidget): the app re-draws the widget whenever it saves a
  snapshot; otherwise Android updates it every 30 minutes, the shortest period
  it allows. A snapshot older than two minutes is marked stale.
- iOS (WidgetKit): planned. Building it needs Xcode on the build Mac, and iOS
  decides its own refresh schedule (about every 15 minutes or more).

## The launch splash

While the session's first screen is on its way, the terminal shows a spinning
ASCII torus or ripples in the app's colours, which morph into the session's
first non-blank screen. It is ported from Omalauncher (MIT, Simon Schubert and
contributors): `ui/terminal/AsciiArt.kt` and `ui/terminal/LaunchSplash.kt`.
Typing, or 30 seconds with nothing on screen, ends it.
