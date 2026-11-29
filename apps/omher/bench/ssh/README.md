# SSH link bench

`src-tauri/src/ssh_bench.rs` measures where the time of omher's `ssh` link goes (BOUNDARY rule 31; rule 47's remote
mode keeps one such link, rule 63's forward reaches the same host with the same options). It runs omher's own argv
builders (`ssh_args`, `remote_script`, `forward_args`, `config_args`), the real bridge script and, for one row,
`peers::connect` itself, against a throwaway OpenSSH server on this computer's loopback.

It is a development tool, never part of the app: compiled into test builds only, on Unix only, ignored by default,
and it returns at once unless `OMHER_SSH_BENCH=1` is set as well, so `cargo test` and `cargo test -- --ignored` in CI
never start a server.

```
cd apps/omher/src-tauri
OMHER_SSH_BENCH=1 OMHER_SSH_BENCH_OUT=/tmp/ssh-bench.json \
  /usr/bin/lockf -k /tmp/omher-heavy.lock cargo test ssh_bench -- --ignored --nocapture --test-threads=1
```

| variable | what it does |
|---|---|
| `OMHER_SSH_BENCH=1` | required: without it the test returns without starting anything |
| `OMHER_SSH_BENCH_RTT_MS` | the round trip `rig-wan` and `rig-slow` add (default 60) |
| `OMHER_SSH_BENCH_KBPS` | `rig-slow`'s bandwidth cap each way, in KB/s (default 1000) |
| `OMHER_SSH_BENCH_ONLY` | run only these sections, comma separated: `calib`, `login`, `link`, `transport`, `extra`, `drop`, `config` |
| `OMHER_SSH_BENCH_QUICK=1` | at most 3 runs per row |
| `OMHER_SSH_BENCH_SKIP_SILENT=1` | skip the frozen far end rows (about 20 s each) |
| `OMHER_SSH_BENCH_OUT` | also write every row, with its values, as JSON to this file |
| `OMHER_SSH_BENCH_PYTHON` | the Python the "remote" bridge runs with (default: `python`, then `python3`, the first with `websockets`) |

It needs `/usr/sbin/sshd`, `ssh`, `ssh-keygen` and `pgrep`. A whole run takes about four minutes.

## What it starts, and what it never touches

Everything lives in one new folder, `$TMPDIR/omher-ssh-bench-<pid>`:

- `sshd -D` as the current user (no sudo) with its own config: a new host key, a new client key in its own
  `AuthorizedKeysFile`, `ListenAddress 127.0.0.1` on a free high port, password and keyboard login off, `UsePAM no`,
  local forwards to `127.0.0.1` only, no agent, X11, tunnel or remote forwarding. `SetEnv` gives each session a `HOME`
  inside the folder, so the remote script's `~/.omher/peer` copy lands there, and `OMHER_HERMES_PYTHON`, so the real
  bridge runs without a Hermes install.
- A client config and known-hosts file beside it, and a two-line `ssh` wrapper that puts `-F <that config>` in front
  of omher's own argv (it is first on `PATH` for `peers::connect`). The client config sets `IdentityAgent none`, so the
  person's agent is never asked. `~/.ssh` and every system file are never read for the rig and never written.
- In the test process: two loopback delay proxies in front of the server (`rig-wan`: a fixed round trip; `rig-slow`:
  the same round trip and a bandwidth cap), and a stand-in remote program that answers an 8-byte request with N bytes,
  random (what permessage-deflate WebSocket frames look like) or Python source (what compresses).

Nothing connects anywhere but `127.0.0.1`. `sshd` runs under a watchdog `sh` that, once the test process is gone for
any reason (a panic, a kill, a crash), or after 20 minutes, stops `sshd`, kills every process whose command line
names the folder, and deletes the folder; on a normal end the test asks it to do that at once and prints what was left
(`BENCH cleanup: ... processes naming it left: []`).

## Reading the numbers

Loopback hides the network. Each step that runs on `rig` (loopback) and `rig-wan` (loopback plus a round trip) gives
its round trips as (rig-wan - rig) / the round trip the proxy really added, measured in the calibration rows (the
machine's timers stretch each sleep a little, so it is somewhat more than `OMHER_SSH_BENCH_RTT_MS`). That count is
what a slow link pays. The bench prints both tables; rows it cannot measure here (DSCP marking, a real Wi-Fi path, a
Windows OpenSSH server) are not in it.

## Result

`results.json` is the run below: medians with the smallest and largest run, in ms. Machine: Darwin 25.6.0 arm64,
Apple M4 Pro, 14 cores, 48 GB; OpenSSH_10.3p1 client and server (key exchange `mlkem768x25519-sha256`, cipher
`chacha20-poly1305`, both OpenSSH's defaults); `OMHER_SSH_BENCH_RTT_MS=60`, which the proxy turned into 70.0 ms
measured; `rig-slow` 1000 KB/s. Other work shared the machine (load average 6.8 to 10.6 during the run), and the run
took the heavy lock. Commit: the head of `feat/omher-k8-sshtune`, with the link's `-o ControlMaster=no -o
ControlPath=none`; the rows that do not use the `rig-mux` hosts are the same with and without them, since the other
hosts share nothing.

### Where a link's time goes

| step (warm: the bridge script already there) | runs | loopback | +70 ms round trip | round trips |
|---|---|---|---|---|
| `ssh` start to the script's first line (start, key exchange, login, shell, Python found) | 7 / 5 | 50.7 (49.6 to 53.3) | 598.0 (582.3 to 612.5) | 7.8 |
| the script's Python version line (one Python start there) | 7 / 5 | 20.2 (19.5 to 20.8) | 21.9 (19.3 to 31.4) | 0 |
| the script's hash check (one Python start there) | 7 / 5 | 23.7 (22.8 to 24.8) | 22.3 (14.9 to 30.1) | 0 |
| the bridge's start to its ready line | 7 / 5 | 129.2 (127.8 to 130.1) | 131.6 (124.5 to 144.6) | 0 |
| WebSocket open through the forward (the forward's channel open, then the upgrade) | 7 / 5 | 1.2 (1.1 to 1.2) | 141.9 (135.9 to 147.5) | 2.0 |
| first `hello` answer | 7 / 5 | 3.2 (3.2 to 3.7) | 71.6 (64.8 to 73.1) | 1.0 |
| total, `ssh` start to the first answer | 7 / 5 | 228.4 (226.5 to 231.9) | 986.8 (967.8 to 1017.4) | 10.8 |
| `peers::connect` to `Ok` (the app's own code, no WebSocket yet) | 7 / 5 | 254.2 (244.3 to 267.9) | 813.4 (792.6 to 822.6) | 8.0 |
| cold: the script copied first (667 KB), total | 2 / 2 | 281.0 (238.7 to 323.2) | 1069.8 (1052.5 to 1087.1) | 11.3 |
| `hello` round trip on a live link | 140 / 100 | 0.36 (0.27 to 0.84) | 69.6 (62.4 to 79.1) | 1.0 |

Round trips are (the +70 ms median - the loopback median) / 70.0 ms. On a slow link the login is most of it (about 8
round trips); the remote script's own work (two Python starts and the bridge's start, about 170 ms here) does not grow
with distance.

### Each extra `ssh` for the same host

| what | runs | loopback | +70 ms | round trips |
|---|---|---|---|---|
| `ssh -G` look before a forward (rule 63; no network) | 15 | 7.4 (6.8 to 8.1) | | |
| `ssh -T host true` | 11 | 43.7 (42.7 to 45.4) | 589.9 (572.9 to 627.4) | 7.8 |
| `ssh -tt host true` (a terminal, as a remote terminal would start) | 7 | 48.5 (45.5 to 55.2) | 589.5 (576.7 to 616.6) | 7.7 |
| rule 63 forward on its own connection, start to first answer | 7 | 39.4 (38.4 to 43.5) | 591.8 (566.3 to 612.3) | 7.9 |
| candidate: `ssh -T host true` riding the link as a ControlMaster | 11 | 11.4 (10.8 to 11.7) | 150.4 (138.0 to 157.5) | 2.0 |
| candidate: the forward riding the link as a ControlMaster | 7 | 9.4 (9.1 to 10.1) | 148.7 (141.8 to 154.3) | 2.0 |

A forward started through the master still answered after its own `ssh` was stopped: 7 of 7 on loopback, 7 of 7 at
+70 ms.

### Through the forward

| what | runs | median (min to max) |
|---|---|---|
| 256 B answer: direct, no ssh / through the forward, loopback / +70 ms proxy, no ssh / through the forward +70 ms | 40 each | 0.01 / 0.11 / 69.97 / 70.85 |
| 1 MiB random answer: direct / forward loopback / forward loopback Compression=yes | 7 each | 0.21 / 2.17 (2.09 to 2.21) / 17.11 (16.87 to 17.25) |
| 1 MiB Python source: forward loopback / Compression=yes | 7 each | 2.13 (2.05 to 2.18) / 23.14 (22.86 to 23.37) |
| 1 MiB random at +70 ms: forward / Compression=yes | 7 each | 75.01 (70.28 to 80.32) / 77.87 (77.43 to 82.92) |
| 1 MiB random at 1000 KB/s: forward / Compression=yes | 3 each | 1122.5 (1113.8 to 1122.7) / 1123.8 (1121.8 to 1125.3) |
| 1 MiB Python source at 1000 KB/s: forward / Compression=yes | 3 each | 1123.0 (1114.5 to 1126.9) / 371.9 (371.0 to 380.5) |
| cold link at 1000 KB/s (667 KB script copied), total: as built / Compression=yes | 3 each | 1747.6 (1735.1 to 1787.4) / 1273.7 (1249.0 to 1288.4) |
| 8 MiB random at +70 ms: +70 ms proxy, no ssh / through the forward | 3 each | 74.6 (68.5 to 83.2) / 308.2 (267.3 to 308.6) |

### A dropped link

| what | runs | median (min to max) |
|---|---|---|
| far end killed: until the link's `ssh` exits | 5 | 3.0 ms (2.1 to 3.0) |
| far end frozen (`SIGSTOP`, as a hung server or a path that drops everything): until the link's `ssh` exits | 3 | 19.9 s (19.4 to 19.9) |

### The person's own `ControlMaster`

Three runs each, the person's config with `ControlMaster auto` and `ControlPersist yes` (`rig-mux`, `rig-mux-wan`) or
`ControlMaster auto` alone (`rig-mux-np`). "Before" is the same section run with `SSH_OPTIONS` as on the base branch
(without the two options; `OMHER_SSH_BENCH_ONLY=config`, the same day on the same machine).

| what, after omher stopped the link | before | after |
|---|---|---|
| `rig-mux`: a master still running / the link's local forward port still listening | 3 of 3 / 3 of 3 | 0 of 3 / 0 of 3 |
| `rig-mux-wan`: the same | 3 of 3 / 3 of 3 | 0 of 3 / 0 of 3 |
| `rig-mux-np`: the person's own `ssh`, started after the link, ended with it | 3 of 3 | 0 of 3 |
| `rig-mux-wan`: `ssh` start to first answer (before: riding the person's master from the second run) | 613.0 (600.8 to 1025.4) | 1014.7 (979.3 to 1031.4) |

## What was changed, and what was not

Measured means a row above; derived means worked out from rows above and stated as such.

| candidate | verdict | why |
|---|---|---|
| Turn connection sharing off for the link (`ControlMaster=no`, `ControlPath=none`) | **changed** (rule 31) | Measured: under a person's `ControlMaster auto` the link left a background master and a listening port behind (3 of 3), or ended the person's own session (3 of 3); with the two options, 0 of 3. Cost, measured: a person whose config shared connections pays the link's own login, about 8 round trips where riding their master took 2 (613 to 1015 ms at +70 ms). Security: none added; a second process can no longer use the link's connection without its own login. rule 63's forward already had both options; its argv is unchanged. |
| Share one connection between omher's own `ssh` processes for a host | rejected | Measured saving: about 6 of 8 round trips per extra `ssh` (590 to 150 ms at +70 ms; 39 to 9 ms on loopback). But any process of the person's that can open the control socket then runs commands and forwards on that computer without logging in, and a forward started through the master kept answering after its `ssh` was stopped (7 of 7), which breaks rule 63's stop rules. The brief's default for this is reject. |
| `Compression=yes` | rejected | Measured: link frames are permessage-deflate WebSocket frames, which look like the random rows: no gain at 1000 KB/s (1122.5 to 1123.8 ms per MiB) and +15 ms CPU per MiB on loopback (2.2 to 17.1 ms). It would help only the one-time copy of the bridge script (1748 to 1274 ms cold at 1000 KB/s, measured), once per bridge version per computer, while costing every frame after it. |
| Keepalive interval and count (`ServerAliveInterval=5`, `ServerAliveCountMax=3`) | kept | Measured: a silent far end is noticed in 19.9 s, a closed one in 3 ms. A count of 2 would reach about 15 s (derived) and end links over any 10 to 15 s stall of a path that still works. The comment and CHANGELOG that said 15 s now say what was measured. |
| Cipher or key-exchange preferences | rejected | The key exchange is one or two of the login's 8 round trips; the person's config and OpenSSH's defaults (post-quantum `mlkem768x25519-sha256` here) decide them. |
| `IPQoS` | rejected | Not measurable here (loopback ignores DSCP). `ssh_config(5)`: the default is `ef` for interactive sessions and `none` (the system's default) for others; the link is non-interactive (`-T`), and marking it, the 667 KB copy included, as expedited traffic would claim a priority the person's network may not grant it. |
| `TCP_NODELAY`-like settings | nothing to change | Measured: a 256 B answer through the forward adds 0.1 ms on loopback and about 0.9 ms at +70 ms (70.85 against 69.97 without ssh); a `hello` on a live link is 1.0 round trip. No Nagle or delayed-ACK stall shows, and ssh has no option for it. |
| Frame size through the link | nothing to change | Measured: 1 MiB at +70 ms takes one round trip plus transfer (75 ms). 8 MiB takes 308 ms against 75 ms without ssh: the channel window (about 2 MiB a round trip, derived: 8 MiB in about 4 round trips) limits throughput, not omher's frames, and no `ssh_config` option sets it. A 100 MB attachment at +70 ms is about 3.5 s from the window alone (derived). |
| Reconnect backoff (2, 4, 8, 16, 32, 60 s; a link up 30 s resets) | kept | Derived: after a clean drop a healthy link is back after the 2 s wait plus about 8 round trips and 170 ms of remote work (about 3 s at +70 ms). The wait is the largest part, but a shorter one only helps a far end that is back within it, and a path that is down fails fast or waits `ConnectTimeout=10`; nothing measured asks for a change. kasaterm waits 8 s first (`TUNNEL_RETRY`) and also caps at 60 s. |
| The remote script's two Python starts (version line, hash check) | not changed | Measured: about 20 ms each on loopback, no round trip. Folding them into one saves about 2% of a link at +70 ms, and the script's Windows (Git Bash, MSYS2, Cygwin) path cannot be re-proven here. |
