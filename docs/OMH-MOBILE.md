# omh-mobile

omh-mobile is an Android app for checking the status of a Mac or Linux
computer and chatting with its Hermes bots through the omher that runs there.
The app lives under `apps/omh-mobile/` and uses Tauri 2, React and a Rust SSH
client. These dependencies stay outside the Python package. The app makes
no model or API calls. The computer reads local state for status checks,
registers the phone's key when you pair it, and lets the phone join omher's
bot chat. SSH commands use a POSIX login shell.

The phone gets no terminal.

## Install and set up

The steps for a person who wants the app on their phone. The rest of this page
is the contract behind them.

### What you need

- An Android phone, Android 7.0 or later (`minSdk` 24). iOS is not available
  yet: the iOS project and its WidgetKit widget need Xcode on the build Mac and
  are not built.
- A macOS or Linux computer with OMH installed
  ([Installation](INSTALLATION.md)), an SSH server (OpenSSH 7.2 or later;
  Remote Login on macOS) and omher, running, with Settings > General > Phone
  app turned on. The app does not reach Windows computers yet.
- A route from the phone to the computer: the same network, or one you bring
  yourself, such as Tailscale. The app opens no port and runs no relay. On
  Android 17 and later the app asks for Nearby devices when the computer may be
  on your home network, and cannot reach it there without that. It does not ask
  for a Tailscale address. If your Wi-Fi itself hands out addresses that start
  with 100.64 to 100.127, allow Nearby devices for the app in the phone's
  settings, because the app takes such an address for Tailscale's.
- To build the app: Node 22+, pnpm, Rust (stable) with the
  `aarch64-linux-android` target, JDK 17, and the Android SDK and NDK
  (`ANDROID_HOME`, `NDK_HOME`).

### 1. Install the app

There is no store listing and no prebuilt APK yet. Build a debug APK from a
checkout of this repository and install it on the phone:

```sh
cd apps/omh-mobile
pnpm install
pnpm --dir ../omher install
pnpm tauri android build --debug --apk --target aarch64
adb install src-tauri/gen/android/app/build/outputs/apk/universal/debug/app-universal-debug.apk
```

`adb install` needs USB debugging on the phone. You can also copy the APK to
the phone and open it there.

**A debug build does not protect the phone's key.** Anyone who holds the
unlocked phone and can connect it over USB with USB debugging on can copy the
key out of the app. The copied key can chat with your bots from any machine
that can reach the computer, until you unpair the phone. A computer the phone
already trusts for USB debugging can do the same. Turn USB debugging off after
the install, and if the phone is lost or was out of your hands, run
`omh mobile unpair --all` on the computer.

### 2. Pair the phone with the computer

**Only pair a phone you trust.** Anyone with the phone's key can read your bot
chats, write to your bots, and allow what a bot asks for, once or for a
session. Bots can run programs on the computer. The phone gets no terminal,
cannot choose "always allow", and is never shown a password, key or `sudo`
card.

1. In the app, tap "Copy command". The command carries the phone's public key.
2. On the computer, run it: `omh mobile pair '<key>'`. Add
   `--name "My phone"` to give the phone a name. To preview
   the change, add `--dry-run`. Pairing adds a line to
   `~/.ssh/authorized_keys` and prints the SSH server status, host names,
   port, user and fingerprints. You can also ask a coding agent on that
   computer to do it.
3. In omher on the computer, open Settings > General > Phone app and press
   "Show code". Scan the code with the phone's camera, compare the address and
   the fingerprint on both screens, and tap "Connect". If the camera does not
   open the app, press "Copy link" in omher, send it to the phone and paste it
   into Host. That is all; steps 4 and 5 are for entering it by hand.
4. Enter a name, a printed host, the port and the user on the phone.
   Tap "Check the computer". A failed check or a cancelled setup leaves the
   previously saved computer in place.
5. Compare the fingerprint on your phone with the one printed by the
   computer. If they match, tap "Pin and continue" or, for a known key,
   "Continue". The app saves the computer and its key together on confirmation.
   The app never asks for a password.

`omh mobile unpair --all` removes all tagged phone keys from
`authorized_keys`, which prevents new logins with those entries, and ends the
phone connections that are open. It lists what it could not end or could not
recognize, so read its output.

A phone paired before the chat existed keeps the status and loses the
terminal when you run `omh update`. It gets no chat with that key: install the
new app and pair again. Three things the update does not end: a connection
that was already open, a tmux session it left behind
(`tmux kill-session -t omh-mobile`, `-t hermes-mobile`), and a key pasted into
`authorized_keys` by hand. A key pasted by hand has none of omh's limits: it
opens a full terminal as your account. `omh mobile pair --list` marks such a
line and prints the command that removes it, if the line still has the
`omh-mobile` tag that "Copy key" adds. Without the tag omh cannot find it.

### 3. Chat

Turn on Settings > General > Phone app in omher. omher must be running; its
window may be closed. If the connection drops, a bot's turn goes on. Links in a
message open in the phone's browser. The app shows no notifications while it is
closed.

The app's Settings tab leads to the computer's status and to the setup screen.
Both follow the language and theme you pick there.
There, "Forget this computer" deletes the address, the pinned key, the app's
own key, the widgets' data and unsent drafts from the phone. The computer keeps
the phone in its list until you run `omh mobile unpair`.

### 4. Add widgets

The launcher's widget list has 18 omh-mobile widgets: `omh` (status),
`omh fetch`, `omh actions`, `omh todo`, `omh dag`, `omh sessions`,
`omh gauges`, seven ASCII art widgets (`omh torus`, `omh wings`,
`omh caduceus`, `omh ripples`, `omh helmet`, `omh sandal`, `omh letter`),
and four gold Hermes widgets (`hermes caduceus`, `hermes wings`,
`hermes helmet`, `hermes sandal`). A tap opens the chat. Widgets
never connect: they draw the last status the app saved, so open the app to
refresh them (Widgets, below).

### Troubleshooting

- **"The computer's host key changed"**: the app stops and does not connect.
  On the computer, run `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`.
  Only when it matches the new fingerprint, tap "Trust the new key" on the
  setup screen.
- **"omh is not on the computer"**: the paired key runs the Python of the
  `omh` that ran `omh mobile pair`. After moving or reinstalling OMH, run the
  pair command again; it replaces the line in place.
- **"The computer refused this phone's key"**: run the pair command again. If
  it printed a `chmod` step, run that too: sshd ignores a key file that other
  users can write.
- **"Can't reach the computer"**: check that the SSH server is on (the pair
  command says how to turn it on) and that the phone has a route to the
  computer.

The chat says what is wrong when it cannot connect: omher is closed or its
"Phone app" setting is off, omh or omher on the computer is too old, the app is
too old, or the computer no longer accepts the phone. After a refused key or a
version that does not fit, the app waits a minute before it asks again by
itself, because sshd blocks an address that keeps failing to sign in.

## What runs where

| Piece | Where | What it does |
| --- | --- | --- |
| `omh mobile status --json` | the computer | Prints one `omh_mobile_status/v1` payload: the host, its CPU, memory, disk and battery, OMH's HUD summary, the menu bar status summary and the newest DAG runs. Reads local state only; no network call. |
| `omh mobile chat` | the computer | Joins the bot chat of the running omher (Chat, below). It is a request the paired key may make, not a command to type. |
| `omh mobile pair '<key line>'` | the computer, run by the person or their coding agent | Adds the phone's key to `~/.ssh/authorized_keys` for the status and the chat, and prints what to type into the app. `omh mobile unpair` takes it back out. |
| `omh mobile code` | the computer, run by omher or the person | Prints the links behind omher's QR code: address, user and host key fingerprints. Local reads only. |
| SSH client | the phone | Connects over SSH with the app's own key and runs the two commands above through the login shell, without a terminal. |
| Chat page | the phone | omher's own phone page (`apps/omher/src/phone`), built into the app from the same commit. It has no terminal code in it. |
| Home-screen widget | the phone | Android AppWidget (iOS WidgetKit is planned). It draws the last status snapshot the app saved and opens the chat when tapped. |

### The code

`omh mobile code` prints one `omhmobile://add` link for each address this
computer has: name, host, port, user and up to three SSH host key
fingerprints. omher draws it as a QR code. It holds no secret and lets no phone
in: only `omh mobile pair` does.

Any page can make such a link, so the app reads it strictly, shows what it says
and asks. It then connects only to a computer that shows a fingerprint from
the code, and never offers to trust another one. A code adds a computer. It
cannot change one: while the phone is linked to another computer the code is
refused, and so is a key that differs from the one the app has pinned.

### App lock

In the app, Settings > App lock asks for the phone's fingerprint or screen lock
when the app opens and after 2 minutes in the background. It is off until you
turn it on, and needs a screen lock on the phone. While the app is locked it has
no connection to the computer. Widgets still show the computer's last status.
Forgetting the computer, or making a new key, turns the lock off.

## The link

- One computer per app install: a label, a host, a port and a user.
- The app makes an ed25519 key on first run and keeps it in its own data
  folder, encrypted with a key that never leaves the Android Keystore. If the
  phone can no longer open it, the app says so: choose "Make a new key" and pair
  again. Remove the old key's line with `omh mobile unpair`. Its "Copy command" button copies one command line,
  `omh mobile pair 'ssh-ed25519 AAAA… omh-mobile'`, for the person to paste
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

`omh mobile pair '<public key>'` handles the computer's side of the link.

1. It accepts exactly one `ssh-ed25519` public key on one line (the app's
   key type). Options before the key, a second line, or another key type are
   refused with exit code 2 and nothing is written.
2. It adds one line to `~/.ssh/authorized_keys`, making `~/.ssh` (0700) and
   the file (0600) when they are missing. Every other line is kept byte for
   byte; the file is written whole to a temporary name beside it and renamed
   (a linked file stays a link and its target is written):

   ```text
   command="exec $SHELL -lc '<python> -P -m omh.cli [homes] mobile ssh-command --phone SHA256:…'",restrict ssh-ed25519 AAAA… omh-mobile My phone
   ```

   - `<python>` is the absolute interpreter of the `omh` that ran `pair`; `[homes]` are the `--omh-home`,
     `--hermes-home` and `--scope` given to `pair`. After moving the install,
     pair again: the line is replaced in place.
   - sshd runs that command whatever the client asked for. The login shell
     gives omh the login PATH. `omh mobile ssh-command` reads
     `SSH_ORIGINAL_COMMAND` and runs `omh mobile status --json`, `omh mobile
     status` or `omh mobile chat` only when it is exactly one of them, bare or
     in the app's `$SHELL -lc '<command>'` form; anything else (another
     command, an extra argument, a `;`, no command, an sftp request) is
     refused with exit code 2.
   - `--phone` is the key's fingerprint. sshd does not tell the command which
     key was used, and nothing the phone sends is trusted for it. Before each
     command omh checks that this key is still paired, so a removed phone can
     start nothing on a connection it still has.
   - `restrict` turns off the terminal, port, agent and X11 forwarding and
     `~/.ssh/rc` (and whatever a later OpenSSH adds to it). It needs OpenSSH
     7.2 or later.
   - The comment `omh-mobile` is the tag: `unpair` removes only tagged lines.
     The words after it are the name given with `--name`.
3. Pairing the same key again changes nothing (`already_paired`); after a move
   of the install or with a new name, the line is replaced in place
   (`updated`). A tagged line from before the chat, without `--phone`, is
   refused (`old_key`): a debug build of the old app may have leaked that key,
   and the new app makes its own. The same key on a line without the tag is
   the person's: nothing changes and the command exits 1 (`conflict`).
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
  "access_notice": "A paired phone can chat with your bots and allow what they ask for, once or for a session. Bots can run programs on this computer. The phone gets no terminal. Pair only a phone you trust.",
  "status": "paired",
  "dry_run": false,
  "changed": true,
  "authorized_keys": "/Users/me/.ssh/authorized_keys",
  "line_numbers": [3],
  "key_fingerprint": "SHA256:/dLK1V+o9em4xtL2K+M+ixUoxKfOoHD/MOUeluB7PuM",
  "line": "command=\"exec $SHELL -lc '/Users/me/.local/share/uv/tools/oh-my-hermes/bin/python -P -m omh.cli mobile ssh-command --phone SHA256:/dLK1V+o9em4xtL2K+M+ixUoxKfOoHD/MOUeluB7PuM'\",restrict ssh-ed25519 AAAA… omh-mobile",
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
  `old_key`, `unlimited_key`, `invalid_name`, `unsafe_path` or `error` (exit 1), or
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
Each entry has a line number, key type, fingerprint, name, `matches_dispatcher` and
`opens_terminal` (true for a line without omh's forced command).
`matches_dispatcher` is true only when the SSH options exactly match the forced command
and options produced by this interpreter and the supplied home and scope
flags.
`omh mobile unpair '<key line or SHA256:fingerprint>'` or `omh mobile unpair --all`
removes tagged lines only (`omh_mobile_unpair/v1`), with the same `--dry-run`
and `--json` options. It then reads the process list once (`ps`) and ends this
account's SSH connections that run the forced command, and reports them under
`connections`:

- `ended`: connections it ended (with `--dry-run`, would end): the named
  phone's, and those of phones paired before their line had `--phone`, since
  SSH does not say which of them opened a connection. One that is still
  paired can connect again.
- `still_open`: phone connections it could not end (`could_not_end`), or the
  one this command itself runs in (`runs_this_command`).
- `others`: this account's other SSH connections. A phone connection that runs
  nothing at that moment looks the same as one of your own, so it is listed
  here and left open. `kill <pid>` ends it.
- `checked` is false when the process list could not be read.

`connections` is null when the named key was not paired and another phone still
is: nothing was looked at. `paired` is the number of phone keys left.

A coding agent following the `omh-mobile-pair` skill says what a paired phone
can do and waits for the person's approval for the specific phone key before
running `omh mobile pair --json '<key>'`. It can preview with `omh mobile pair
--dry-run --json '<key>'`. It reports the host, port, user and fingerprint,
leaving any steps requiring sudo or a settings window to the person.

## Chat

`omh mobile chat` joins the omher that is running on the computer. It copies
bytes between the SSH connection and `~/.omher/phone/chat.sock`, one JSON
frame per line, and opens no network connection (`src/surfaces/mobile_chat.py`).

- omher opens that socket (folder 0700, socket 0600) only while its "Phone
  app" setting is on, and takes only connections of its own account.
- The first line comes from omh and names the phone by its key's fingerprint.
  omher then answers `{"omher_chat": 1, "version": "…"}`: the protocol number
  and omher's version. The app ignores everything before that line, because a
  login shell may print something first.
- When omher is closed or the setting is off, the one line is
  `{"omher_chat":0,"error":"omher_closed"}` and the exit code is 3. When the
  key was removed, or was paired before the chat existed, it is
  `{"omher_chat":0,"error":"not_paired"}` and the exit code is 2. An omh from
  before the chat exits 2 without such a line.
- Every connection there is a phone, whatever it sends. omher applies the
  same list to it as to its phone page: `docs/OMHER-BOUNDARY.md`, rules 113
  and 125.
- The app's page reaches this connection only through the app's own commands,
  and the app's window opens nothing but the app's own pages.
- This limits phones, not bots. A bot, or any program of your account, can
  open the socket too, and can already do more on its own.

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
`0`. Tapping the widget opens the bot chat, or the app's first
screen while there is no snapshot yet. Live monitoring is the app's own screen.

- Android (AppWidget): the status card, a neofetch card, seven animated ASCII
  arts (torus, ripples, Hermes' winged orb, caduceus, winged helmet, winged
  sandal, flying letter), text widgets for
  the plan's todo rows, the newest DAG runs, the sessions and compact system
  gauges, and an actions widget with buttons for the chat and the status
  screen (`apps/omh-mobile/README.md`, Android). The app re-draws every widget
  whenever it saves a snapshot; otherwise Android updates it every 30 minutes, the shortest period
  it allows. A snapshot older than two minutes is marked stale.
- iOS (WidgetKit): planned. Building it needs Xcode on the build Mac, and iOS
  decides its own refresh schedule (about every 15 minutes or more).
