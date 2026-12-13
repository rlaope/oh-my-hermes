# omher-mobile SSH

This private Rust crate is a path dependency of the Tauri 2 mobile shell. It
uses tokio and russh with ring and modern OpenSSH algorithms. The normal
mobile Rust and platform SDK toolchains compile ring's bundled C and
assembly. Android uses the NDK Clang toolchain. iOS uses Xcode's SDK and Clang.
The phone needs its app's network permissions and a loopback-capable WebView.
The server needs SSH public-key authentication, local TCP forwarding to
`127.0.0.1`, a POSIX login shell, and the Python environment Hermes uses.

The shell keeps the generated Ed25519 private key in the platform credential
store. It can show the OpenSSH public key for the person to install in the
server account's `authorized_keys`. Call `fingerprint` to display the server's
SHA256 host-key fingerprint and obtain the person's explicit confirmation.
`Tunnels::connect` verifies that pin again, before authenticating. A changed
key fails the connection. Every reconnect requires that same confirmed pin.

The build embeds the desktop bridge bytes and derives the fixed remote
bootstrap from the source in `apps/omher/src-tauri/src/peers.rs`. Build from
the repository checkout so the desktop sources are available. Mobile lets
the remote bridge bind its own loopback port and writes the random bridge
token to SSH stdin only after the remote script requests it with
`OMHER_PEER_TOKEN`. This lets a buffered copy finish before the token arrives. The private key and bridge
token stay in process memory here. The shell supplies the key and gives the
open endpoint to the app's existing authenticated bridge client.

One worker owns each server id's SSH session and kernel-assigned IPv4 loopback
listener. Each local connection has one SSH `direct-tcpip` channel to the
remote bridge's loopback. Replacing an id waits for its previous tunnel to
close. The bridge's session ends when the shell disconnects or SSH drops,
closing the forwarded listener and its connections. A later explicit
`connect` starts a new session and uses a fresh token.

## Tests

Run `cargo test --manifest-path apps/omher-mobile/src-tauri/ssh/Cargo.toml`.
The OpenSSH interoperability test also needs Linux, `sshd` with its normal
privilege-separation directory, and an absolute Python interpreter with the
desktop bridge test dependencies (`websockets>=14`, `pyyaml`, and
`ruamel.yaml>=0.18`). It runs a disposable loopback SSH server with generated
keys and a temporary server home. It checks host-key refusal before auth,
first upload and cache reuse, authenticated bridge forwarding, independent
tunnel ids, teardown and reconnect. A second test simulates a buffered
`head -c` that consumes bytes beyond the requested count on first upload.

```sh
OMHER_TEST_PYTHON=/absolute/path/to/venv/bin/python \
  cargo test --manifest-path apps/omher-mobile/src-tauri/ssh/Cargo.toml \
  --test openssh -- --ignored
```

Set `OMHER_TEST_SSHD` to an absolute path if `sshd` is installed outside
`/usr/sbin/sshd`. The mobile app's Cargo lockfile records the shipped
dependency graph.
