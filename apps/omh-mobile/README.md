# omh-mobile

The phone app for oh-my-hermes: a Tauri 2 app (React UI, Rust SSH client) for Android. It links to one
computer over SSH, shows that computer's state and OMH's state, and joins the bot chat of the omher that runs there.
It has no terminal. The product contract is [`docs/OMH-MOBILE.md`](../../docs/OMH-MOBILE.md).

Like omher, it is an app, not part of the `omh` Python package. It makes no model or API call. On the computer it
runs two commands through the login shell, neither with a PTY:

- `$SHELL -lc 'omh mobile status --json'`: one `omh_mobile_status/v1` payload, every 10 s while the Home screen is
  in front and every 60 s while the chat is (paused while the app is hidden)
- `$SHELL -lc 'omh mobile chat'`: the bot chat, one JSON frame per line each way

The app has two pages. `index.html` (`src/`) is the setup screen and Home, the computer's status. `/chat/phone.html` is
omher's own phone page (`apps/omher/src/phone`), built with `apps/omher/vite.phone-app.config.ts` into `public/chat`
(`pnpm chat`). Its build fails when a terminal module gets in. In the app, `apps/omher/src/phone/appLink.ts` puts the
commands `chat_open`, `chat_send` and `chat_close` in the place of the page's WebSocket. A linked phone opens on the chat;
its Settings tab leads to Home and setup.

Colours, type and corners are omher's ([`apps/omher/DESIGN.md`](../omher/DESIGN.md)): the app's own two screens load
`apps/omher/src/theme/tokens.css`. They follow the language, theme and colour set picked in the chat's Settings, and the
phone's own language and theme before that. Their words, in English, Korean, Japanese and Chinese, are in `src/texts.ts`.

## Develop

Requirements: Node 22+, pnpm, Rust (stable).

```sh
cd apps/omh-mobile
pnpm install
pnpm --dir ../omher install   # the chat page is built from there
pnpm chat           # omher's phone page into public/chat (once before `pnpm tauri dev`)
pnpm dev            # the page alone in a browser at http://localhost:5217, against the browser mock
pnpm tauri dev      # the app as a desktop window sized like a phone (390×844)
pnpm typecheck      # tsc --noEmit
pnpm test           # vitest: status formatting, the pair command
pnpm build          # the chat page, tsc, and vite build into dist/

cd src-tauri
cargo test          # unit tests and the throwaway-sshd integration test
cargo clippy --all-targets
```

`cargo test` includes `tests/sshd.rs`, which starts its own `/usr/sbin/sshd -D -e -f <tmp>/sshd_config` on a free
port of 127.0.0.1, as the current user, with its own host key and `authorized_keys` in a temporary folder (never
`~/.ssh`, never the system sshd). Through it the test probes and pins the host key, checks that a different pin and
an unknown client key are refused, runs `echo ok` and a status payload, checks that commands timed out close their
channels (more timeouts than the server's `MaxSessions`, then a command still runs), and opens chats (the login shell's
text is skipped, a 3 MB frame arrives whole, a closed chat gives its channel back, and each refusal has its own kind). When sshd cannot start on the machine, the test prints `SKIPPED ... sshd could not start
here: <why>` and passes without the rest. With `OMH_MOBILE_REQUIRE_SSHD=1` that skip is a failure instead; CI
(`.github/workflows/omh-mobile.yml`, on macOS, where `/usr/sbin/sshd` exists) sets it.

### The browser mock

Outside Tauri the page talks to `src/mock.ts` instead of Rust, so the screens can be looked at in a browser.
`?mock=` picks the state: `home` (default), `nulls` (every unobservable field null, no battery), `error`
(unreachable), `setup` (nothing linked yet), `mismatch` (the host key changed). The mock has no chat and is never on
the Tauri path.

## Linking a computer

**Pair only a trusted phone.** It can chat with your bots and allow what they ask for, and bots can run programs and
read files on the computer. The key opens no terminal: its line in `authorized_keys` runs `omh mobile ssh-command`,
which starts only the status and the chat.

1. Open the app. The setup screen shows `omh mobile pair '<public key>'`. The key is
   ed25519, made on the first run and kept in the app's data folder (`chat_key`, encrypted, mode 0600;
   `chat_key.pub` beside it). A key that an earlier test build kept readable (`id_ed25519`, `chat_ed25519`) is
   deleted, never used. The app never asks for or stores a password.
2. Choose "Copy command" and run it on the computer after reviewing the access it grants. The command adds a
   tagged line to `~/.ssh/authorized_keys`, reports whether the SSH server is on, and prints the host candidates,
   port, user and host key fingerprints. "Copy key" copies the bare public key. Use the pairing command to install
   it with the SSH dispatcher. The details are in
   [`docs/OMH-MOBILE.md`](../../docs/OMH-MOBILE.md) (Pairing).
   With the code from omher (Settings > General > Phone app) steps 3 and 4 are one: the phone's camera opens
   `omhmobile://add?…`, `src-tauri/src/code.rs` reads it, and the app pins only a key the code names.
3. Enter the computer's name, one of the printed hosts, the port (22 by default) and the user, then "Check the
   computer". The active link stays unchanged until you confirm, even for a previously pinned computer.
4. The app connects without signing in and shows the computer's host key fingerprint (`SHA256:…`). Compare it with
   the one `omh mobile pair` printed (or `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on the computer) and pin
   it ("Pin and continue"). For a matching pin, choose "Continue" to save the link.
5. Every later connection must show the pinned key. A different key stops the connection and says so on the Home
   screen; the setup screen then shows both fingerprints, and only "Trust the new key" there replaces the pin.
   Pins are kept per host and port. Another host or port is another computer and starts from the fingerprint check;
   pointing the link back at a pinned host and port holds it to that pin again. Changing the name or user keeps it.

"Forget this computer" on the setup screen deletes the link, the pins, the key, the widgets' snapshot and what the chat
page saved, but for the language, theme and colour set. The next computer gets another key.

Outside the home network, bring your own route to the computer (Tailscale or similar). The app opens no port and
runs no relay.

## Files in the app's data folder

Tauri's app data folder for the identifier `dev.ohmyhermes.omhmobile` (on the macOS desktop build,
`~/Library/Application Support/dev.ohmyhermes.omhmobile/`). The folder is 0700, every file is written whole to a
temporary name and renamed into place.

| File | Mode | What |
| --- | --- | --- |
| `chat_key` | 0600 | the app's private key, encrypted on Android (below); on a computer in plain OpenSSH format |
| `chat_key.pub` | 0644 | its public line |
| `config.json` | 0600 | `{"link": {label, host, port, user}, "pins": {"host:port": {host, port, key, fingerprint}}}` (a single `pinned` from earlier builds is read into `pins`) |
| `widget-snapshot.json` | 0600 | the last good status, for home-screen widgets (below) |

### `chat_key`

On Android the file is encrypted (AES-256-GCM) with a key that is made in the Android Keystore and never leaves it
(`KeyboxPlugin.kt`, called from `src/keybox.rs` only; the page cannot call it). A copy of the file opens nothing.
While the app runs, the opened key is in its memory.

When the file cannot be opened any more, the app says so and connects to nothing. It never makes another key by
itself: "Make a new key" on the setup screen does, and the phone is then paired again. The computer and its pinned
host key stay. An error that may pass, such as a busy Keystore, is shown as an error and offers no new key.

**App lock** (the chat's Settings, off by default). With it on, the file starts with `auth:` and Android opens it only in
the 10 seconds after the person has given the phone's fingerprint or screen lock (`unlock` in `lib.rs`). The app is
locked at every start and after 2 minutes in the background: the connection closes, the opened key leaves memory, and
only the lock screen shows. Turning the lock on or off asks first. The list of recent apps shows no picture of the
app; before Android 13 that also blocks screenshots. Widgets keep showing the last status. Android throws the key
away when the phone's screen lock is removed; the app then offers a new one, with the lock off.

### `widget-snapshot.json`

Written through the `widget_snapshot_save` command after every good status answer. A widget reads this file; it cannot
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
`widget_snapshot_save(status)`, `chat_open(onFrame, onClose)` → id (runs the one fixed command `omh mobile chat`, waits
for omher's first line, then hands over each line), `chat_send(id, frame)` (one frame; a line break is refused),
`chat_close(id)` (without an id: every chat), `forget_computer`. Nothing a page sends becomes command text. Every error reaches the page as `{kind, message}`.

The SSH connection is kept open between status polls and the chat, and opened again once when a command or a chat finds
it dropped or hung. Android 15 and later cut a background app's network and destroy its sockets, so leaving the app
(HOME, another app) drops the connection within seconds. A bot's turn goes on at the computer, and the page connects
again when it is visible. A page that loads closes the chats the page before it left open.

The page runs under a strict Content Security Policy (`tauri.conf.json`: scripts from the app only, pictures
and sound from the app or its own data, IPC only). The window opens only the app's own pages (`own_page` in `lib.rs`);
a web link in a message goes to the browser through `omhAndroid.openLink`. `devCsp` is off because Vite's dev server injects an inline script for React refresh.

## Android

`src-tauri/gen/android` is the Android project `tauri android init` (Tauri CLI 2.13) generated, committed with
Tauri's own `.gitignore` files; the Rust library, `tauri.properties` and the build outputs are not committed.
Requirements: JDK 17, the Android SDK and NDK (`ANDROID_HOME`, `NDK_HOME`), and the Rust Android targets.

```sh
pnpm tauri android build --debug --target aarch64 --apk   # app/build/outputs/apk/universal/debug/
```

A debug build is for working on the app, not for handing out: anyone with the unlocked phone and USB debugging can
read the memory of the running app, where its SSH key is open, and that key can chat with the paired computer's bots until
`omh mobile unpair`. Turn USB debugging off when you are done.
Its name on the phone is "omh TEST".

A release build cannot be read that way, and phones install it only when it is signed. The key belongs to the owner
and is never in this repository. `src-tauri/gen/android/keystore.properties` (ignored by git) says where it is:

```properties
storeFile=/absolute/path/to/omh-mobile.jks
keyAlias=omh-mobile
password=…
```

`pnpm tauri android build --target aarch64 --apk` then signs with it. Without the file the APK stays unsigned.
Every update must be signed with the same key: Android refuses another one, and the person would have to uninstall
the app and pair again.

What the generated project adds, all under `app/src/main`:

- `MainActivity.kt`: Android 17's permission for the home network (when it is asked for:
  `apps/omher/src/phone/homeNetwork.ts`), system bars in the page's colour, and the page kept clear of the status bar, navigation bar and soft keyboard
  (edge to edge, Android no longer shrinks the window for the keyboard). It reads the widget's launch request and
  hands it to the page as `window.omhAndroid.takeLaunchTarget()` (`"chat"` or `"home"` once, then null), with an
  `omh-launch` window event when the app was already open. `omhAndroid.openLink(url)` opens an http or https link in the
  browser, and `omhAndroid.setPageLook(…)` gives the system bars the page's colour. The activity is
  exported for the launcher, so a request counts only with the per-install token the widget's tap carries (kept in
  the app's private preferences); any other app's `OPEN` extra is ignored. It also watches the data folder and
  re-draws the widget each time the app saves `widget-snapshot.json`.
- `OmhWidget.kt`, `res/layout/omh_widget.xml`, `res/xml/omh_widget_info.xml`: the home-screen widget (4×2). It reads
  `widget-snapshot.json` from the app's data folder, which on Android is the app's `dataDir`
  (`/data/user/0/dev.ohmyhermes.omhmobile/`), and shows the computer's label, the snapshot's age (counting live;
  amber after 15 minutes, red after 6 hours), meters for CPU load against cores, memory and disk, battery when the
  payload has one, todo progress, and omh's version
  with plugin state, live or idle, and open calls. A `null` is "—", never 0. The smallest size is 4×2
  (`minResizeHeight` 110dp); on a 2-row size that comes out short it drops the omh line.
  Android asks it to update every 30 minutes (`updatePeriodMillis`, the shortest allowed); the app re-draws it
  whenever it saves a snapshot, and each draw sets one inexact, non-waking alarm for the next age at which the
  wording or colour changes (2 minutes, 15 minutes, 6 hours after the save). A tap opens the chat, or
  the app's first screen when there is no snapshot yet.
- `OmhFetchWidget.kt`, `res/layout/omh_fetch_widget.xml`, `res/xml/omh_fetch_widget_info.xml`: the same snapshot as
  neofetch prints a computer (4×2): a still of the torus on the left (left out under 260dp wide), "omh@label"
  with the snapshot's age, then os, host, uptime, CPU load and cores, memory and disk in GiB, battery, omh,
  todo and Hermes sessions, and the palette's colour row. Values take a colour only past the status widget's
  thresholds. Lines that do not fit the height are dropped, least useful first.
- `OmhArtWidget.kt`, `AsciiArt.kt`, `res/layout/omh_torus_widget.xml`, `res/layout/omh_torus_frame.xml`,
  `res/xml/omh_{torus,wings,caduceus,ripples,helmet,sandal,letter}_widget_info.xml`: ASCII arts, one
  widget each: omh torus, omh wings (Hermes' winged orb, 4×2), omh caduceus (his staff, its snakes winding up a
  turning rod under beating wings), omh ripples, omh helmet (his winged helmet from the side, its wing beating, 4×2),
  omh sandal (his winged sandal, laced, rocking heel to toe with a wing beating at the ankle, 4×2) and omh letter (a
  letter flying on two beating wings, the wind streaming past, 4×2), each over a status line
  ("⠋  omh @ label · idle"). Each draw renders one loop of
  the art as coloured text frames into a `ViewFlipper`, and the launcher flips them itself while the home screen shows
  it; the app does no work between draws and the widgets have no periodic update. In `AsciiArt.kt`
  the torus and ripples are Omalauncher's and the others are omh's own, with each
  art's motion closing on itself over its loop.
- The same file, `HermesWordmark.kt`, `res/layout/omh_hermes_widget.xml`, `res/layout/hermes_*_preview.xml`,
  `res/drawable/omh_hermes_widget_bg.xml`, `res/xml/hermes_{caduceus,wings,helmet,sandal}_widget_info.xml`: the
  Hermes widgets, hermes caduceus, hermes wings, hermes helmet and hermes sandal (4×2, down to 2×2): the same arts in
  Hermes' gold (`omh_gold_*` in `res/values/omh.xml`) on a dark gold page with a bronze hairline, over the Hermes
  Agent wordmark in place of the status line. The wordmark is Hermes Agent's own six-line "HERMES-AGENT" banner
  (`ui-tui/src/banner.ts`, MIT, Nous Research; see [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)) in its
  gold-amber-bronze row gradient, drawn as a picture on a fixed cell grid exactly as wide as the widget (never cut,
  never wrapped), or a one-line "HERMES AGENT" where its cells would be too small to read.
- `OmhListWidget.kt`, `res/layout/omh_list_widget.xml`, `res/xml/omh_{todo,dag,sessions,gauges}_widget_info.xml`:
  text widgets over the same snapshot, each "omh <part> @ label" with the snapshot's age, then one-line rows that are
  left out when the height runs short. omh todo (4×2, down to 2×2): the plan's count, freshness and title, then its
  rows marked done ✓, active ▸, pending · or skipped –, and "+N more" past what fits. omh dag (4×2, down to 2×2): the
  newest DAG runs (up to three), each its title, state and verdict over a meter of its nodes done, with the running
  and failed counts. omh sessions (4×2, down to 2×2): Hermes' live, open and total sessions, omh live or idle with its open calls,
  and the selected coding run. omh gauges (2×2, or 2×1): CPU
  load per core, memory, disk and battery as one-line meters, toned at the status widget's thresholds, and memory
  in GiB. A part the snapshot lacks says so (no plan, no DAG run yet, or a computer on an older omh), never a 0.
- `OmhActionsWidget.kt`, `res/layout/omh_actions_widget.xml`, `res/xml/omh_actions_widget_info.xml`: omh actions
  (4×1), a status line ("omh @ label · idle") over two buttons: "chat" opens the chat,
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
- A light look and other languages for the widgets: they are dark and in English.
- The app icons are omher's, copied.
