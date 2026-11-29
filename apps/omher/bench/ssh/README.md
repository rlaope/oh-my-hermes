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
