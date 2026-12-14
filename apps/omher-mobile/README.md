# omher mobile

A phone and tablet client for Hermes bots on your SSH servers. Each connection
has its own bridge. Choose a bot under its server to open its main chat, dictate
a draft, read a reply aloud or start a voice call. A message you send from the
phone shows in the same chat on the desktop app, and one sent there shows on
the phone. Activity and Needs collect
events and requests from connected bots. An offline server cannot receive
messages. Its drafts stay in the running app until you reconnect or leave.
There is no background push service, desktop terminal, file upload or shared room.

## Tablets and split view

At a window width of 768 CSS pixels or more, the bot list and chat share
the screen. Narrower windows show one view at a time. Resize the window or
rotate the device to switch layouts. The selected chat and its draft stay
open. When you check Activity, Needs or Settings on a tablet during a call,
the call bar shows the destination and lets you return or hang up.
Switching to another bot or putting the app in the background stops the call.

## Connect a phone

1. Use an SSH account with a working Hermes installation and its Python
   environment, a POSIX shell and SSH local TCP forwarding to loopback.
   Use a server reachable from your phone. Only SSH needs to be reachable.
2. Choose **Add server**. Enter the host, SSH port (usually 22), username
   and a label. Copy the app's Ed25519 **public** key. Using an existing
   trusted connection, add it as its own line to that account's
   `~/.ssh/authorized_keys`. There is no password or private-key import.
3. Check the server. Compare the SHA256 fingerprint with one from the
   server administrator or a trusted console. For example, for an Ed25519
   server key run `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub -E sha256`.
   Confirm only a match. If a saved key changes, stop and verify the rotation
   independently before removing and adding the server again.
4. Repeat for other servers. Select the server group even when bots have
   identical names. Set the interface language in Settings (English, Korean,
   Japanese or Simplified Chinese).

If a server on your local network is unreachable, check that the device can
reach that network and that omher has permission to use it. On Android 17
or later, open Settings → Apps → omher → Permissions → Nearby devices and
choose Allow. On iPhone or iPad, enable omher in Settings → Privacy & Security
→ Local Network. Then check the server again and verify its fingerprint.

The phone remembers server details and the confirmed host key. Android uses
a Keystore-protected encryption key and private no-backup storage. iOS uses
the device-only Keychain while unlocked. Disconnect closes a tunnel. Removing
a server forgets its entry. To revoke access, remove the phone's public key
from every relevant server account, especially after losing a phone.

If an established SSH connection drops while the app is visible and online,
the app retries with the same pinned key up to six times, waiting 1, 2, 5,
10, 20 and 30 seconds. Returning to the app or getting back online can
restart recovery. A changed host key or rejected device key needs your
attention. **Disconnect** stops recovery. Use **Reconnect** to try again.
Reconnecting never sends a saved draft.

Connecting can cache the bundled Python bridge under `~/.omher/peer/` on the
server and start it with the account's Hermes environment. The app forwards
only that server's loopback bridge. Tokens are temporary. Messages and approval
responses can start work with the server account's permissions.

Voice depends on the selected bot's gateway and provider configuration. Review
the provider notice before enabling voice. Dictation fills the composer.
During a call, spoken turns may be sent automatically. GPT-Live sends audio
directly to OpenAI using WebRTC and may incur charges. Ending the call or
hiding the app stops microphone use. If microphone access was denied,
open Settings → Apps → omher → Permissions → Microphone on Android or
Settings → Privacy & Security → Microphone on iOS and enable omher.

## Siri and Shortcuts

The iOS 16+ App Intents open the bot list or the voice bot picker. Example
phrases include “Show my bots in omher” and “omher에서 음성 대화 열어 줘”.
The app consumes a destination once within 60 seconds. You choose the bot
and start audio in the foreground. No message, credential or microphone
command is part of a shortcut. Verify discovery and phrases on a signed iOS
build with Siri enabled.

## Build from the repository

Use Node and Corepack with the pinned pnpm version, Rust and Tauri 2's
platform prerequisites. The client imports desktop protocol, voice and theme
sources. The SSH crate embeds the desktop bridge during compilation.

```sh
cd apps/omher
corepack pnpm install --frozen-lockfile
cd ../omher-mobile
corepack pnpm install --frozen-lockfile
corepack pnpm build
corepack pnpm test
corepack pnpm exec playwright install chromium
corepack pnpm e2e
cargo test --manifest-path src-tauri/ssh/Cargo.toml
```

For Android ARM64, use JDK 21, Android SDK platform and build tools 37,
and the NDK. Set JAVA_HOME, ANDROID_HOME and NDK_HOME. From this directory run

```sh
rustup target add aarch64-linux-android
./src-tauri/init-mobile.sh android
corepack pnpm tauri android build --ci --debug --target aarch64 --apk
```

The debug-signed APK under `src-tauri/gen/android/app/build/outputs/apk/`
is for local testing. Official fork CI builds produce a release-signed ARM64
APK from repository signing secrets (`OMHER_ANDROID_STORE` and
`OMHER_ANDROID_STORE_PASSWORD`); on Android only, the companion periodically
checks `omher-fork-latest/android-latest.json` (at most every 6 hours in the
background or manually from Settings), verifies SHA-256 and the pinned signing
certificate before staging, and installs only after explicit user confirmation.
Because earlier debug APKs used different ephemeral keys, switching to the
release-signed APK requires one clean reinstall; subsequent signed builds
upgrade in place.

On macOS, install Xcode, XcodeGen and the Tauri iOS prerequisites, configure
your development team and run

```sh
rustup target add aarch64-apple-ios aarch64-apple-ios-sim
./src-tauri/init-mobile.sh ios
corepack pnpm tauri ios build --debug --target aarch64
```

Reapply the init script after native overlay changes or platform regeneration.
Edit sources under `src-tauri/native/`. Generated projects are disposable.

### iOS TestFlight distribution

Unlike Android, iOS has no in-app updater; TestFlight pushes new builds
natively to testers. The iOS metadata configures non-exempt encryption
exemption (`ITSAppUsesNonExemptEncryption=false` in `src-tauri/Info.ios.plist`)
and the Apple required-reason API privacy manifest
(`src-tauri/native/ios/PrivacyInfo.xcprivacy`).

`CFBundleShortVersionString` uses strict numeric `major.minor.patch` (for
example `0.1.0`), and `CFBundleVersion` increments monotonically using
`10000000 + GITHUB_RUN_NUMBER` in CI (matching Android `versionCode`).

#### App Store Connect setup (one-time)

1. In [Apple Developer](https://developer.apple.com/), register an explicit App ID
   for your chosen reverse-DNS bundle identifier (for example,
   `com.<your-domain>.omher.mobile`; note that `dev.ohmyhermes.omher.mobile` is
   only a template default unless registered on your team).
2. In [App Store Connect](https://appstoreconnect.apple.com/), create an iOS app
   matching that Bundle ID and create at least one TestFlight internal or external
   tester group.
3. Under **Users and Access → Integrations → App Store Connect API**, generate
   a Team Key with the **Admin** or **App Manager** role and save the `.p8`
   key file, Key ID, and Issuer ID.

#### Automated GitHub Actions uploads (`omher-dmg.yml`)

Every push to `main` and manual workflow dispatch runs the `ios` job on
`macos-latest` via [`scripts/ios-testflight.sh`](scripts/ios-testflight.sh).
When no Apple credentials are set, it compiles an unsigned Release `.app` and
verifies `Info.plist`, `PrivacyInfo.xcprivacy`, Siri localizations, `arm64`
slice, and opaque 1024×1024 AppIcon without blocking macOS/Android releases. If
credentials are **partially** set, it fails fast listing the missing entries.

To enable automatic TestFlight uploads on `winstar0070/oh-my-hermes`
(**Settings → Secrets and variables → Actions**):

| Kind | Name | Value |
| --- | --- | --- |
| Variable | `OMHER_IOS_TEAM_ID` | 10-character Apple Developer Team ID |
| Variable | `OMHER_IOS_BUNDLE_ID` | Registered App Store Connect Bundle ID |
| Secret | `OMHER_IOS_ASC_KEY_ID` | App Store Connect API Key ID |
| Secret | `OMHER_IOS_ASC_ISSUER_ID` | App Store Connect Issuer UUID |
| Secret | `OMHER_IOS_ASC_KEY_P8` | Contents (or base64) of `AuthKey_<ID>.p8` |

Recommended signing uses Apple Cloud Signing with the 5 entries above. If you
prefer manual signing with your own certificate and profile, add all 3 optional
Secrets as well:

| Kind | Name | Value |
| --- | --- | --- |
| Secret | `OMHER_IOS_CERT_P12` | Base64-encoded Apple Distribution `.p12` |
| Secret | `OMHER_IOS_CERT_PASSWORD` | Password used when exporting `.p12` |
| Secret | `OMHER_IOS_PROVISION_PROFILE` | Base64-encoded App Store `.mobileprovision` |

#### Local Mac archive and upload

From `apps/omher-mobile` on a Mac with Xcode and XcodeGen:

```sh
# Unsigned Release compilation + bundle verification
./scripts/ios-testflight.sh --mode verify-only --out-dir /tmp/omher-ios-out

# Signed archive + IPA export (uses Xcode automatic signing or manual/API env vars)
OMHER_IOS_TEAM_ID=YOURTEAMID OMHER_IOS_BUNDLE_ID=com.example.omher.mobile \
  ./scripts/ios-testflight.sh --mode archive-only --out-dir /tmp/omher-ios-out

# Signed IPA build + verification + TestFlight upload
./scripts/ios-testflight.sh --mode upload --out-dir /tmp/omher-ios-out
```

For frontend development, `corepack pnpm dev` runs the browser version on
loopback. It needs an existing local forward and its 32-hex-character bridge
token for each session. Never publish the bridge port or share a live token.
Playwright uses disposable fixtures. Leave VITE_OMHER_MOBILE_TEST unset for
app builds. See the [SSH tests](src-tauri/ssh/README.md) for an optional
OpenSSH integration run and [rules 101–103](../../docs/OMHER-BOUNDARY.md)
for the mobile permissions.
