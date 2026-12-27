# omh-mobile

omh-mobile is an Android app for checking the status of a Mac or Linux
computer and opening its OMH or Hermes Agent terminal from your phone.
The app lives under `apps/omh-mobile/` and uses Tauri 2, React and a Rust SSH
client. These dependencies stay outside the Python package. The app makes
no model or API calls. The computer reads local state for status checks,
registers the phone's key when you approve pairing, and runs interactive
sessions as your account. SSH commands use a POSIX login shell.

## Install and set up

The steps for a person who wants the app on their phone. The rest of this page
is the contract behind them.

### What you need

- An Android phone, Android 7.0 or later (`minSdk` 24). iOS is not available
  yet: the iOS project and its WidgetKit widget need Xcode on the build Mac and
  are not built.
- A macOS or Linux computer with OMH installed
  ([Installation](INSTALLATION.md)), an SSH server (OpenSSH 7.2 or later;
  Remote Login on macOS) and tmux 3.0 or later. The app does not reach Windows
  computers yet.
- A route from the phone to the computer: the same network, or one you bring
  yourself, such as Tailscale. The app opens no port and runs no relay.
- To build the app: Node 22+, pnpm, Rust (stable) with the
  `aarch64-linux-android` target, JDK 17, and the Android SDK and NDK
  (`ANDROID_HOME`, `NDK_HOME`).

### 1. Install the app

There is no store listing and no prebuilt APK yet. Build a debug APK from a
checkout of this repository and install it on the phone:

```sh
cd apps/omh-mobile
pnpm install
pnpm tauri android build --debug --apk --target aarch64
adb install src-tauri/gen/android/app/build/outputs/apk/universal/debug/app-universal-debug.apk
```

`adb install` needs USB debugging on the phone. You can also copy the APK to
the phone and open it there.

**A debug build does not protect the phone's key.** Anyone who holds the
unlocked phone and can connect it over USB with USB debugging on can copy the
key out of the app. The copied key opens a terminal on your computer from any
machine that can reach it, until you unpair the phone. A computer the phone
already trusts for USB debugging can do the same. Turn USB debugging off after
the install, and if the phone is lost or was out of your hands, run
`omh mobile unpair --all` on the computer.

### 2. Pair the phone with the computer

**Only pair a phone you trust with your computer account.** Anyone with
access to the phone's key can use an interactive terminal as that account.
The SSH command filter checks how the session starts. Inside the session,
tmux can launch other programs with your account's permissions.

1. Open the app and tap "Copy command". The command includes the phone's
   public key and your approval flag, `omh mobile pair --allow-interactive '<key>'`.
2. Run it on the computer if you approve this access. To preview the change,
   replace `--allow-interactive` with `--dry-run`. Pairing adds a line to
   `~/.ssh/authorized_keys` and prints the SSH server status, host names,
   port, user and fingerprints. You can also ask a coding agent on that
   computer to pair the phone after you approve interactive access.
3. Enter a name, a printed host, the port and the user on the phone.
   Tap "Check the computer". A failed check or a cancelled setup leaves the
   previously saved computer in place.
4. Compare the fingerprint on your phone with the one printed by the
   computer. If they match, tap "Pin and continue" or, for a known key,
   "Continue". The app saves the computer and its key together on confirmation.
   The app never asks for a password.

`omh mobile unpair --all` removes all tagged phone keys from
`authorized_keys`, which prevents new logins with those entries, and ends the
phone connections that are open. It lists what it could not end or could not
recognize, so read its output. Programs started in the phone's terminal keep
running in tmux: `tmux kill-session -t omh-mobile` ends them (and
`-t hermes-mobile` for the Hermes one).

### 3. Open a session

The Home screen shows the computer's state and OMH's state, read every 10
seconds while it is open. The terminal opens `omh mobile session`: the tmux
session `omh-mobile` running the OMH TUI. Leaving the app or losing the
connection detaches; the session keeps running on the computer, and the next
open attaches to it. The gold Hermes widgets open `omh mobile session
--hermes` instead: the tmux session `hermes-mobile` running the Hermes Agent
TUI. Without tmux, the session still opens but ends when the connection drops.

### 4. Add widgets

The launcher's widget list has 18 omh-mobile widgets: `omh` (status),
`omh fetch`, `omh actions`, `omh todo`, `omh dag`, `omh sessions`,
`omh gauges`, seven ASCII art widgets (`omh torus`, `omh wings`,
`omh caduceus`, `omh ripples`, `omh helmet`, `omh sandal`, `omh letter`),
and four gold Hermes widgets (`hermes caduceus`, `hermes wings`,
`hermes helmet`, `hermes sandal`) that open the Hermes Agent TUI. Widgets
never connect: they draw the last status the app saved, so open the app to
refresh them (Widgets, below).

### Troubleshooting

- **"The computer's host key changed"**: the app stops and does not connect.
  On the computer, run `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`.
  Only when it matches the new fingerprint, tap "Trust the new key" on the
  setup screen.
- **"omh is not on the computer"**: the paired key runs the Python of the
  `omh` that ran `omh mobile pair`. After moving or reinstalling OMH, run the
  pair command again; it replaces the line in place. For **"hermes is not on
  the computer"**, `hermes` must be on the login PATH:
  `$SHELL -lc 'command -v hermes'` should print it.
- **"The computer refused this phone's key"**: run the pair command again. If
  it printed a `chmod` step, run that too: sshd ignores a key file that other
  users can write.
- **"Can't reach the computer"**: check that the SSH server is on (the pair
  command says how to turn it on) and that the phone has a route to the
  computer.

## What runs where

| Piece | Where | What it does |
| --- | --- | --- |
| `omh mobile status --json` | the computer | Prints one `omh_mobile_status/v1` payload: the host, its CPU, memory, disk and battery, OMH's HUD summary, the menu bar status summary, the mobile session's state and the newest DAG runs. Reads local state only; no network call. |
| `omh mobile session` | the computer | Attaches to the one mobile session, or creates it: a tmux session named `omh-mobile` running `omh`. |
| `omh mobile session --hermes` | the computer | The same for the Hermes Agent TUI: a tmux session named `hermes-mobile` running `hermes --tui` (Hermes session, below). |
| `omh mobile pair --allow-interactive '<key line>'` | the computer, run by the person or their coding agent | Adds the phone key to `~/.ssh/authorized_keys` for interactive access as this account, and prints what to type into the app. `omh mobile unpair` takes it back out. |
| SSH client, terminal, splash | the phone | Connects over SSH with the app's own key, runs the commands above through the login shell, and draws the session in xterm.js. |
| Home-screen widget | the phone | Android AppWidget (iOS WidgetKit is planned). It draws the last status snapshot the app saved and opens the app on the session when tapped. |

## The link

- One computer per app install: a label, a host, a port and a user.
- The app makes an ed25519 key on first run and keeps it in its own data
  folder. Its "Copy command" button copies one command line,
  `omh mobile pair --allow-interactive 'ssh-ed25519 AAAA… omh-mobile'`, for the person to paste
  into a terminal on the computer or hand to their coding agent (Pairing,
  below). The app never asks for or stores a password.
- Checking a computer shows the SHA256 fingerprint of the host key.
  Confirming the fingerprint saves the connection details and pins the key.
  A later key change blocks the connection until you explicitly trust the new key.
- Commands run as `$SHELL -lc '<command>'`, so the login PATH (where `omh`
  usually is, such as `~/.local/bin`) applies. That needs a POSIX login
  shell on the computer, which is why the app supports macOS and Linux
  computers only.
- Outside the home network, the person brings their own route (Tailscale or
  similar). The app opens no port and runs no relay.

## Pairing

`omh mobile pair --allow-interactive '<public key>'` handles the computer's
side of the link. Omitting the approval flag refuses pairing before any key
file change. You can still use `--list` and `--dry-run` without approval.

1. It accepts exactly one `ssh-ed25519` public key on one line (the app's
   key type). Options before the key, a second line, or another key type are
   refused with exit code 2 and nothing is written.
2. It adds one line to `~/.ssh/authorized_keys`, making `~/.ssh` (0700) and
   the file (0600) when they are missing. Every other line is kept byte for
   byte; the file is written whole to a temporary name beside it and renamed
   (a linked file stays a link and its target is written):

   ```text
   command="exec $SHELL -lc '<python> -P -m omh.cli [homes] mobile ssh-command'",restrict,pty ssh-ed25519 AAAA… omh-mobile
   ```

   - `<python>` is the absolute interpreter of the `omh` that ran `pair`, as
     `omh mobile session` uses; `[homes]` are the `--omh-home`,
     `--hermes-home` and `--scope` given to `pair`. After moving the install,
     pair again: the line is replaced in place.
   - sshd runs that command whatever the client asked for. The login shell
     gives the app's commands the login PATH (tmux, Hermes), as before.
     `omh mobile ssh-command` reads `SSH_ORIGINAL_COMMAND` and runs `omh mobile
     status --json`, `omh mobile status`, `omh mobile session` or `omh mobile
     session --hermes` only when it is exactly one of them, bare or in the app's `$SHELL -lc '<command>'` form;
     anything else (another command, an extra argument, a `;`, no command, an
     sftp request) is refused with exit code 2.
   - `restrict` turns off port, agent and X11 forwarding and `~/.ssh/rc` (and
     whatever a later OpenSSH adds to it); `pty` turns the terminal back on,
     because the session is a TUI. These options require OpenSSH 7.2 or
     later. They do not sandbox the interactive session or programs started
     in tmux.
   - The comment `omh-mobile` is the tag: `unpair` removes only tagged lines.
3. Pairing the same key again changes nothing (`already_paired`). A tagged
   line for the key (an earlier pair, or the raw key pasted by hand) is
   replaced in place by the dispatcher line (`updated`). The same key on a line
   without the tag is the person's: nothing changes and the command exits 1
   (`conflict`).
4. It reads, without sudo and without opening any connection, whether the SSH
   server is on (macOS: `launchctl print-disabled system`; Linux: `systemctl
   is-active`), and when it is off or unknown says how to turn it on: on macOS
   System Settings > General > Sharing > Remote Login, or `sudo systemsetup
   -setremotelogin on`; on Linux installing and starting `openssh-server`. It
   never runs sudo and never edits `sshd_config`.
5. It prints what to type into the app: host candidates (the `.local` name on
   macOS or the host name on Linux, then LAN addresses, then — when
   `tailscale status --json` works — this computer's Tailscale MagicDNS name
   (`tailscale_name`, from `Self.DNSName`) while Tailscale is `Running`, then
   Tailscale addresses in `100.64.0.0/10`, where Tailscale puts them), the port (22; on Linux the
   first `Port` in `sshd_config`), the user, and the SHA256 fingerprint of each
   `/etc/ssh/ssh_host_*_key.pub`, ed25519 first, to compare when the app asks
   to pin. macOS makes its host keys at the first SSH connection, so before
   that the list is empty and the next step names `ssh-keygen -lf`.

   Tailscale is read with `tailscale status --json` (on macOS the app bundle
   path `/Applications/Tailscale.app/Contents/MacOS/Tailscale` is tried when
   the command is not on PATH), read-only, through the same two-second timeout.
   If that command is missing, fails or prints other text, the earlier range
   check is kept and nothing else changes. When it succeeds, an address in
   `100.64.0.0/10` is labelled `tailscale_range` only if Tailscale lists it in
   `Self.TailscaleIPs`; any other address in that shared carrier-grade-NAT
   range is labelled `other`, so a phone carrier's CGNAT address is not
   mistaken for Tailscale. When `BackendState` is not `Running`, no
   `tailscale_name` candidate is added and `next_steps` says to start Tailscale.

`--dry-run` reports the same result and changes nothing. `--json` prints one
line, `omh_mobile_pair/v1`, for a coding agent to read:

```json
{
  "schema_version": "omh_mobile_pair/v1",
  "access_notice": "Pairing grants interactive terminal access as this account. The phone can run programs through tmux. Pair only a phone you trust.",
  "status": "paired",
  "dry_run": false,
  "changed": true,
  "authorized_keys": "/Users/me/.ssh/authorized_keys",
  "line_numbers": [3],
  "key_fingerprint": "SHA256:/dLK1V+o9em4xtL2K+M+ixUoxKfOoHD/MOUeluB7PuM",
  "line": "command=\"exec $SHELL -lc '/Users/me/.local/share/uv/tools/oh-my-hermes/bin/python -P -m omh.cli mobile ssh-command'\",restrict,pty ssh-ed25519 AAAA… omh-mobile",
  "host_candidates": [{"host": "studio.local", "kind": "local_name"}, {"host": "192.168.1.20", "kind": "lan"}, {"host": "studio.tail1234.ts.net", "kind": "tailscale_name"}, {"host": "100.83.1.2", "kind": "tailscale_range"}],
  "port": 22,
  "user": "me",
  "host_key_fingerprints": [{"type": "ssh-ed25519", "fingerprint": "SHA256:…", "path": "/etc/ssh/ssh_host_ed25519_key.pub"}],
  "remote_login_on": true,
  "tailscale_running": true,
  "next_steps": ["In the app, enter one of the host candidates, the port and the user, then tap Check the computer.", "..."],
  "error": null
}
```

- `status` is `paired`, `updated` or `already_paired` (exit 0), `conflict`,
  `interactive_consent_required`, `unsafe_path` or `error` (exit 1), or
  `invalid_key` (exit 2). On a refusal
  `error` is `{code, message}` and nothing was written.
- `remote_login_on` is `null` when it cannot be read without sudo.
- `tailscale_running` is `true` or `false` from `tailscale status --json`'s
  `BackendState == "Running"`, or `null` when Tailscale status could not be
  read.
- `next_steps` are the person's: the steps that need sudo or a settings
  window, a `chmod` when `~/.ssh` or the file is writable by others (sshd
  would ignore the key), and the fingerprint check.

`omh mobile pair --list` lists tagged entries in `omh_mobile_pairs/v1`.
Each entry has a line number, key type, fingerprint and `matches_dispatcher`.
This field is true only when the SSH options exactly match the forced command
and options produced by this interpreter and the supplied home and scope
flags. A match says nothing about which programs can run inside the terminal.
`omh mobile unpair '<key line or SHA256:fingerprint>'` or `omh mobile unpair --all`
removes tagged lines only (`omh_mobile_unpair/v1`), with the same `--dry-run`
and `--json` options. It then reads the process list once (`ps`) and ends this
account's SSH connections that run the forced command, and reports them under
`connections`:

- `ended`: connections it ended (with `--dry-run`, would end). SSH does not
  say which key opened a connection, so this covers every phone; one that is
  still paired can connect again.
- `still_open`: phone connections it could not end (`could_not_end`), or the
  one this command itself runs in (`runs_this_command`).
- `others`: this account's other SSH connections. A phone connection that runs
  nothing at that moment looks the same as one of your own, so it is listed
  here and left open. `kill <pid>` ends it.
- `checked` is false when the process list could not be read.

`connections` is null when the named key was not paired and another phone still
is: nothing was looked at. `paired` is the number of phone keys left.

A coding agent following the `omh-mobile-pair` skill explains the account's
interactive access and waits for the person's explicit approval for the
specific phone key before running `omh mobile pair --allow-interactive --json '<key>'`.
It can preview with `omh mobile pair --dry-run --json '<key>'`. It reports
the host, port, user and fingerprint, leaving any steps requiring sudo or a
settings window to the person.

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

- There is exactly one mobile session per computer (and one Hermes session,
  below). Opening it again from the
  phone attaches to the same session, so work keeps running on the computer
  while the phone is away and the phone comes back to the same screen.
- When the person quits `omh` in it, the session ends; the next open starts a
  new one.
- Without tmux on the computer, the command runs the same OMH TUI launch
  without tmux and says on stderr, in one line, that the session will not
  survive a dropped connection. The status
  payload reports `session.tmux_available: false`.

### Hermes session

`omh mobile session --hermes` opens the Hermes Agent TUI instead, for the
app's gold Hermes widgets: `tmux new-session -A -s hermes-mobile [-e
HERMES_HOME=<home>] <hermes> --tui \; set-option -t hermes-mobile status off`,
where `<hermes>` is the absolute path `hermes` has on the login PATH when the
command runs. It is its own tmux session beside `omh-mobile`, attached and
ended the same way; the phone has one terminal, so opening one detaches the
other, which keeps running. `<home>` is `--hermes-home` when it is given, else
`HERMES_HOME` from the command's environment: a new tmux session takes the tmux
server's environment, not the SSH client's, so the home is passed with `-e`.
With neither, Hermes picks its own home. Without tmux it runs `<hermes> --tui`
alone (with that `HERMES_HOME`) after the same one-line note. Without `hermes`
on the login PATH it says so on stderr and exits 127. `--print-command` prints
the argv here too.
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
    "todo": {
      "title": "dh-cli QA hardening", "done": 7, "total": 7, "status": "stale",
      "items": [{"text": "Inspect repository state, workloads, scope, and AGENTS.md constraints", "state": "done", "phase": "I. Scope"}],
      "updated_at": "2026-09-04T07:28:46.289134Z"
    },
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
  "session": {"name": "omh-mobile", "tmux_available": true, "exists": true, "attached_clients": 1, "created_at": "2026-12-09T02:40:00Z"},
  "dag": {
    "runs": [
      {"run": "hermes-docs", "title": "hermes-docs", "state": "done", "verdict": "verified",
       "counts": {"total": 4, "done": 4, "running": 0, "failed": 0, "waiting": 0}, "updated_at": "2026-12-11T02:38:41Z"}
    ],
    "claim_boundary": "omh_dag run records as OMH's run store and Hermes' sessions report them ..."
  }
}
```

- `system.battery` is `null` on a computer without a battery or where it
  cannot be read.
- `omh.todo.items` are the plan's rows as the HUD lists them, at most 12, each
  text cut at 160 characters; `omh.todo.updated_at` is when the plan last
  changed. Both were added within `omh_mobile_status/v1`: a reader treats them
  as absent on a computer whose omh predates them.
- `dag` is the newest `omh_dag` runs of this OMH home, at most three, newest
  change first, as the Desktop pane's run list reads them
  (`plugin_bundle/omh/desktop_runs.list_runs`): each run's state, verdict once
  its criteria were judged, and node counts. It is `null` when there is no run
  or the run store could not be read, and absent from a computer whose omh
  predates it.
- `omh.todo` is `null` when no plan todo is recorded; `runs.hermes_sessions`
  is `null` when Hermes' session store was not observed; `runs.coding_run` is
  `null` when the menu bar status selected no run.
- `session.exists` is `false` when tmux answers that no such session (or no
  tmux server) exists, and `null` when tmux is missing or did not answer.
  `attached_clients` and `created_at` are `null` unless the session exists.
- Memory and disk carry bytes, not percentages: the app divides for display.
- `omh` is a projection of `omh hud --json`; `runs` is a projection of
  `omh menubar status --json`. Neither adds a claim of its own: each carries
  the `evidence_boundary` of the payload it comes from. `dag` carries its own
  `claim_boundary`: node counts are run records, not execution, verification,
  review, CI or merge evidence.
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

- Android (AppWidget): the status card, a neofetch card, seven animated ASCII
  arts (torus, ripples, Hermes' winged orb, caduceus, winged helmet, winged
  sandal, flying letter; a tap opens the splash on that art), text widgets for
  the plan's todo rows, the newest DAG runs, the sessions and compact system
  gauges, and an actions widget with buttons for the terminal and the status
  screen (`apps/omh-mobile/README.md`, Android). The app re-draws every widget
  whenever it saves a snapshot; otherwise Android updates it every 30 minutes, the shortest period
  it allows. A snapshot older than two minutes is marked stale.
- iOS (WidgetKit): planned. Building it needs Xcode on the build Mac, and iOS
  decides its own refresh schedule (about every 15 minutes or more).

## The launch splash

While the session's first screen is on its way, the terminal shows an ASCII
art in the app's colours (the torus, the ripples, or one of Hermes' own: his
winged orb, caduceus, winged helmet, winged sandal or flying letter), which morph into the session's
first non-blank screen. It is ported from Omalauncher (MIT, Simon Schubert and
contributors): `ui/terminal/AsciiArt.kt` and `ui/terminal/LaunchSplash.kt`.
Typing, or 30 seconds with nothing on screen, ends it.
