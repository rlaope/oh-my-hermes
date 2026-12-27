# omh-mobile

The phone app for oh-my-hermes: a Tauri 2 app (React UI, Rust SSH client) for Android. It links to one
computer over SSH, shows that computer's state and OMH's state, and opens the one mobile OMH session on that
computer in a terminal on the phone. The product contract is [`docs/OMH-MOBILE.md`](../../docs/OMH-MOBILE.md).

The computer's side has no terminal any more: `omh mobile session` was replaced by `omh mobile chat`, and pairing
refuses the command this app copies. The app itself still has the terminal described below until its chat replaces it,
so the two are released together.

Like omher, it is an app, not part of the `omh` Python package. It makes no model or API call. On the computer it
requests these initial commands through the login shell.

- `$SHELL -lc 'omh mobile status --json'`: one `omh_mobile_status/v1` payload, every 10 s while the Home screen is
  in front (paused while the app is hidden)
- `$SHELL -lc 'omh mobile session'`: in a PTY, the one tmux session `omh-mobile` running `omh`
- `$SHELL -lc 'omh mobile session --hermes'`: in a PTY, the tmux session `hermes-mobile` running the Hermes Agent TUI
  (`hermes --tui`), opened from the gold Hermes widgets

Colours, type and corners follow omher's design contract ([`apps/omher/DESIGN.md`](../omher/DESIGN.md)), its
"amethyst" dark set; the terminal uses omher's amethyst dark terminal theme and the same xterm.js versions.

## Develop

Requirements: Node 22+, pnpm, Rust (stable).

```sh
cd apps/omh-mobile
pnpm install
pnpm dev            # the page alone in a browser at http://localhost:5217, against the browser mock
pnpm tauri dev      # the app as a desktop window sized like a phone (390×844)
pnpm typecheck      # tsc --noEmit
pnpm test           # vitest: splash maths, status formatting, extra keys, the pair command
pnpm build          # tsc + vite build into dist/

cd src-tauri
cargo test          # unit tests and the throwaway-sshd integration test
cargo clippy --all-targets
```

`cargo test` includes `tests/sshd.rs`, which starts its own `/usr/sbin/sshd -D -e -f <tmp>/sshd_config` on a free
port of 127.0.0.1, as the current user, with its own host key and `authorized_keys` in a temporary folder (never
`~/.ssh`, never the system sshd). Through it the test probes and pins the host key, checks that a different pin and
an unknown client key are refused, runs `echo ok` and a status payload, checks that commands timed out close their
channels (more timeouts than the server's `MaxSessions`, then a command still runs), and opens PTYs (types, reads
back, resizes, exits; an exit status survives writes sent after the program ended). When sshd cannot start on the machine, the test prints `SKIPPED ... sshd could not start
here: <why>` and passes without the rest. With `OMH_MOBILE_REQUIRE_SSHD=1` that skip is a failure instead; CI
(`.github/workflows/omh-mobile.yml`, on macOS, where `/usr/sbin/sshd` exists) sets it.

### The browser mock

Outside Tauri the page talks to `src/mock.ts` instead of Rust, so the screens can be looked at in a browser.
`?mock=` picks the state: `home` (default), `nulls` (every unobservable field null, no battery), `error`
(unreachable), `setup` (nothing linked yet), `mismatch` (the host key changed). In the terminal, `?land=<ms>` sets
when the mock's first screen arrives (default 2600) and `?art=torus|ripples` picks the splash art. The mock is
never on the Tauri path.

## Linking a computer

**Pair only a trusted phone.** The key grants interactive terminal access as your computer account.
The SSH dispatcher filters the starting command. Inside the session, tools such as tmux can run other commands
and access your files. Treat the phone key like account access.

1. Open the app. The setup screen shows `omh mobile pair --allow-interactive '<public key>'`. The key is
   ed25519, made on the first run and kept in the app's data folder (`id_ed25519`, mode 0600; `id_ed25519.pub`
   beside it). The app never asks for or stores a password.
2. Choose "Copy command" and run it on the computer after reviewing the access it grants. The command adds a
   tagged line to `~/.ssh/authorized_keys`, reports whether the SSH server is on, and prints the host candidates,
   port, user and host key fingerprints. "Copy key" copies the bare public key. Use the pairing command to install
   it with the SSH dispatcher. The details are in
   [`docs/OMH-MOBILE.md`](../../docs/OMH-MOBILE.md) (Pairing).
3. Enter the computer's name, one of the printed hosts, the port (22 by default) and the user, then "Check the
   computer". The active link stays unchanged until you confirm, even for a previously pinned computer.
4. The app connects without signing in and shows the computer's host key fingerprint (`SHA256:…`). Compare it with
   the one `omh mobile pair` printed (or `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on the computer) and pin
   it ("Pin and continue"). For a matching pin, choose "Continue" to save the link.
5. Every later connection must show the pinned key. A different key stops the connection and says so on the Home
   screen; the setup screen then shows both fingerprints, and only "Trust the new key" there replaces the pin.
   Pins are kept per host and port. Another host or port is another computer and starts from the fingerprint check;
   pointing the link back at a pinned host and port holds it to that pin again. Changing the name or user keeps it.

Outside the home network, bring your own route to the computer (Tailscale or similar). The app opens no port and
runs no relay.

## Files in the app's data folder

Tauri's app data folder for the identifier `dev.ohmyhermes.omhmobile` (on the macOS desktop build,
`~/Library/Application Support/dev.ohmyhermes.omhmobile/`). The folder is 0700, every file is written whole to a
temporary name and renamed into place.

| File | Mode | What |
| --- | --- | --- |
| `id_ed25519` | 0600 | the app's private key, OpenSSH format |
| `id_ed25519.pub` | 0644 | its public line |
| `config.json` | 0600 | `{"link": {label, host, port, user}, "pins": {"host:port": {host, port, key, fingerprint}}}` (a single `pinned` from earlier builds is read into `pins`) |
| `widget-snapshot.json` | 0600 | the last good status, for home-screen widgets (below) |

### `widget-snapshot.json`

Written through the `widget_snapshot_save` command after every good status poll. A widget reads this file; it cannot
hold an SSH connection open.

```json
{
  "schema_version": "omh_mobile_widget_snapshot/v1",
  "saved_at": "2026-12-09T03:00:00Z",
  "link": { "label": "studio", "host": "studio.local" },
  "status": { "schema_version": "omh_mobile_status/v1", "...": "the payload as `omh mobile status --json` printed it" }
}
```

- `saved_at` is when the app saved it (UTC); `status.generated_at` is when the computer made it.
- `status` is the payload exactly as printed: every field, the ones the app does not read too, and every `null` (a
  widget draws "—" for it, never 0).
- `link` carries the label and host only, not the user.

## Rust commands

`config_get`, `public_key`, `connect_probe(link)` (fingerprint and `new` / `pinned` / `mismatch`),
`pin_host_key(link, fingerprint)` (saves the checked host, port, user, label and key together), `status` (the payload as
printed: the first JSON object with its schema_version in the output, so a login banner, a pretty-printed payload or
a logout line around it do not matter),
`widget_snapshot_save(status)`, `session_open(kind, cols, rows, onData, onExit)` → id (`kind` is `"omh"` or
`"hermes"`; each maps to one fixed command, `omh mobile session` or `omh mobile session --hermes`, and nothing the
page sends becomes command text), `session_write(id, data)`,
`session_resize(id, cols, rows)`, `session_close(id)`. Every error reaches the page as `{kind, message}`.

There is one terminal session: `session_open` closes the phone's previous channel first, of either kind (a Hermes
widget's tap while omh's terminal is open switches it to the Hermes TUI, and an omh tap switches back). Closing or going back
detaches; the tmux session keeps running on the computer, and the next open attaches to it. The SSH connection is
kept open between status polls and the terminal, and opened again once when a command or a session open finds it
dropped or hung. Android 15 and later cut a background app's network and destroy its sockets, so leaving the app
(HOME, another app) drops the connection within seconds; the tmux session keeps running. A channel that closes
without an exit status while the page is hidden, or after it was hidden, is opened again in place when the page is
visible (`src/terminal/reattach.ts`): returning by the launcher, the recents list or a widget shows the same session.
One reattach per time in the background; a drop while the page stays in view shows the "connection closed" card.
When two opens overlap, the one asked for last becomes the session. Keystrokes go out one write at a time, in order;
the ones typed before the session is open wait for it.

The page runs under a strict Content Security Policy (`tauri.conf.json`: scripts from the app only, inline styles
for xterm.js, IPC only). `devCsp` is off because Vite's dev server injects an inline script for React refresh.

## The launch splash

While the session's first screen is on its way, a canvas over the terminal draws one of the ASCII arts (picked at
random, or the tapped art widget's): the torus, the ripples, Hermes' winged orb, his caduceus, his winged helmet, his
winged sandal or his flying letter, in the app's colours. For the Hermes Agent TUI it is drawn in Hermes' own gold
(`HERMES_SPLASH_COLORS` in `src/terminal/theme.ts`: dark goldenrod, bronze, amber, gold, cornsilk), its brighter
glyphs glowing amber over a bronze bloom that spreads past the screen's corners and fades as the glyphs fly, gone
before they land. When the first non-blank screen arrives, every lit cell flies to a glyph of that screen
(900 ms) and the splash is gone, leaving the real terminal under it. Typing ends it at once (a blank screen fades out
in 160 ms), and so do 30 s with nothing on screen. With reduced motion set, there is no splash. It is a port of
Omalauncher's `AsciiArt.kt` and `LaunchSplash.kt` (MIT, Simon Schubert and contributors); see
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).

## Android

`src-tauri/gen/android` is the Android project `tauri android init` (Tauri CLI 2.13) generated, committed with
Tauri's own `.gitignore` files; the Rust library, `tauri.properties` and the build outputs are not committed.
Requirements: JDK 17, the Android SDK and NDK (`ANDROID_HOME`, `NDK_HOME`), and the Rust Android targets.

```sh
pnpm tauri android build --debug --target aarch64 --apk   # app/build/outputs/apk/universal/debug/
```

A debug build is for working on the app, not for handing out: anyone with the unlocked phone and USB debugging can
copy the SSH key out of it (`adb shell run-as`), and that key opens a terminal on the paired computer until
`omh mobile unpair`. Turn USB debugging off when you are done.

What the generated project adds, all under `app/src/main`:

- `MainActivity.kt`: dark system bars, and the page kept clear of the status bar, navigation bar and soft keyboard
  (edge to edge, Android no longer shrinks the window for the keyboard). It reads the widget's launch request and
  hands it to the page as `window.omhAndroid.takeLaunchTarget()` (`"terminal"` or `"home"` once, then null), with an
  `omh-launch` window event when the app was already open; `src/App.tsx` opens the terminal or Home on it. The activity is
  exported for the launcher, so a request counts only with the per-install token the widget's tap carries (kept in
  the app's private preferences); any other app's `OPEN` extra is ignored. It also watches the data folder and
  re-draws the widget each time the app saves `widget-snapshot.json`.
- `OmhWidget.kt`, `res/layout/omh_widget.xml`, `res/xml/omh_widget_info.xml`: the home-screen widget (4×2). It reads
  `widget-snapshot.json` from the app's data folder, which on Android is the app's `dataDir`
  (`/data/user/0/dev.ohmyhermes.omhmobile/`), and shows the computer's label, the snapshot's age (counting live;
  amber after 15 minutes, red after 6 hours), meters for CPU load against cores, memory and disk, battery when the
  payload has one, todo progress, the omh-mobile session (running or not, attached clients), and omh's version
  with plugin state, live or idle, and open calls. A `null` is "—", never 0. The smallest size is 4×2
  (`minResizeHeight` 110dp); on a 2-row size that comes out short it drops the session line, then the omh line.
  Android asks it to update every 30 minutes (`updatePeriodMillis`, the shortest allowed); the app re-draws it
  whenever it saves a snapshot, and each draw sets one inexact, non-waking alarm for the next age at which the
  wording or colour changes (2 minutes, 15 minutes, 6 hours after the save). A tap opens the app on the terminal, or
  on its first screen when there is no snapshot yet.
- `OmhFetchWidget.kt`, `res/layout/omh_fetch_widget.xml`, `res/xml/omh_fetch_widget_info.xml`: the same snapshot as
  neofetch prints a computer (4×2): a still of the splash's torus on the left (left out under 260dp wide), "omh@label"
  with the snapshot's age, then os, host, uptime, CPU load and cores, memory and disk in GiB, battery, omh, the session,
  todo and Hermes sessions, and the palette's colour row. Values take a colour only past the status widget's
  thresholds. Lines that do not fit the height are dropped, least useful first.
- `OmhArtWidget.kt`, `AsciiArt.kt`, `res/layout/omh_torus_widget.xml`, `res/layout/omh_torus_frame.xml`,
  `res/xml/omh_{torus,wings,caduceus,ripples,helmet,sandal,letter}_widget_info.xml`: the launch splash's arts, one
  widget each: omh torus, omh wings (Hermes' winged orb, 4×2), omh caduceus (his staff, its snakes winding up a
  turning rod under beating wings), omh ripples, omh helmet (his winged helmet from the side, its wing beating, 4×2),
  omh sandal (his winged sandal, laced, rocking heel to toe with a wing beating at the ankle, 4×2) and omh letter (a
  letter flying on two beating wings, the wind streaming past, 4×2), each over the splash's status line
  ("⠋  omh @ label · idle"). A tap opens the terminal with the splash on that art. Each draw renders one loop of
  the art as coloured text frames into a `ViewFlipper`, and the launcher flips them itself while the home screen shows
  it; the app does no work between draws and the widgets have no periodic update. `AsciiArt.kt` carries the same maths
  as `src/splash/art.ts` (the torus and ripples are Omalauncher's; the others are omh's own), with each
  art's motion closing on itself over its loop.
- The same file, `HermesWordmark.kt`, `res/layout/omh_hermes_widget.xml`, `res/layout/hermes_*_preview.xml`,
  `res/drawable/omh_hermes_widget_bg.xml`, `res/xml/hermes_{caduceus,wings,helmet,sandal}_widget_info.xml`: the
  Hermes widgets, hermes caduceus, hermes wings, hermes helmet and hermes sandal (4×2, down to 2×2): the same arts in
  Hermes' gold (`omh_gold_*` in `res/values/omh.xml`) on a dark gold page with a bronze hairline, over the Hermes
  Agent wordmark in place of the status line. The wordmark is Hermes Agent's own six-line "HERMES-AGENT" banner
  (`ui-tui/src/banner.ts`, MIT, Nous Research; see [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)) in its
  gold-amber-bronze row gradient, drawn as a picture on a fixed cell grid exactly as wide as the widget (never cut,
  never wrapped), or a one-line "HERMES AGENT" where its cells would be too small to read. A tap opens the Hermes
  Agent TUI (`omh mobile session --hermes`) with the gold splash on that art.
- `OmhListWidget.kt`, `res/layout/omh_list_widget.xml`, `res/xml/omh_{todo,dag,sessions,gauges}_widget_info.xml`:
  text widgets over the same snapshot, each "omh <part> @ label" with the snapshot's age, then one-line rows that are
  left out when the height runs short. omh todo (4×2, down to 2×2): the plan's count, freshness and title, then its
  rows marked done ✓, active ▸, pending · or skipped –, and "+N more" past what fits. omh dag (4×2, down to 2×2): the
  newest DAG runs (up to three), each its title, state and verdict over a meter of its nodes done, with the running
  and failed counts. omh sessions (4×2, down to 2×2): Hermes' live, open and total sessions, omh live or idle with its open calls,
  the omh-mobile tmux session and how long it has run, and the selected coding run. omh gauges (2×2, or 2×1): CPU
  load per core, memory, disk and battery as one-line meters, toned at the status widget's thresholds, and memory
  in GiB. A part the snapshot lacks says so (no plan, no DAG run yet, or a computer on an older omh), never a 0.
- `OmhActionsWidget.kt`, `res/layout/omh_actions_widget.xml`, `res/xml/omh_actions_widget_info.xml`: omh actions
  (4×1), a status line ("omh @ label · idle · session 1 attached") over two buttons: "❯ omh" opens the terminal,
  "status" opens Home (the app's status screen, whose poll saves a fresh snapshot for every widget). Before a computer
  is linked both open the app.
- `WidgetData.kt`: what the widgets share (reading the snapshot, the computer's name, the tap that opens the
  app). Each saved snapshot re-draws all of them, and so does the status widget's age alarm. A force stop (Settings,
  `am force-stop`) cancels the app's taps, and Android 15 then draws its widgets as gray placeholders: the first tap
  only wakes the app to re-draw them, and taps open it again after that or after the app is opened once.
- `AndroidManifest.xml`, `res/xml/data_extraction_rules.xml`, `res/xml/backup_rules.xml`: no backup and no device
  transfer (`allowBackup` false, every domain excluded), because the data folder holds the SSH private key.
- The launcher icons, made from `src-tauri/icons/icon.png` with `tauri icon`.

## Not built yet

- The iOS project and its WidgetKit widget: `tauri ios init` needs Xcode on the build Mac. An iOS widget extension
  cannot read the app's own container, so the snapshot will need to move to a shared App Group container then.
- A light theme: the app draws omher's amethyst dark set only.
- The app icons are omher's, copied.
