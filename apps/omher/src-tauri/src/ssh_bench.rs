//! The SSH link bench (`apps/omher/bench/ssh/`): where the time of omher's `ssh` link goes (BOUNDARY rule 31; rule
//! 47's remote mode keeps one such link, and rule 63's forward reaches the same host with the same options), measured
//! against a throwaway OpenSSH server on this computer's loopback. It is a development tool: compiled into test builds
//! only, on Unix only, ignored by default, and it returns at once unless `OMHER_SSH_BENCH=1` is set as well, so neither
//! `cargo test` nor `cargo test -- --ignored` starts a server by accident. `bench/ssh/README.md` says how to run it.
//!
//! What it starts, all inside one new folder under the system temp folder (`omher-ssh-bench-<pid>`), which the run
//! deletes:
//! - `sshd -D` as the current user with its own config: a new host key, a new client key in its own
//!   `AuthorizedKeysFile`, `ListenAddress 127.0.0.1` on a free high port, password and keyboard login off, local
//!   forwards to `127.0.0.1` only, and `SetEnv` giving each session a `HOME` inside the folder (so the remote script
//!   writes its `~/.omher/peer` copy there) and `OMHER_HERMES_PYTHON` (a Python with `websockets`, so the real bridge
//!   runs without a Hermes install). Its own client config and known-hosts file sit beside it, and a two-line `ssh`
//!   wrapper puts `-F <that config>` in front of omher's own argv: `~/.ssh` and every system file are never read for
//!   the rig and never written. No agent is used (`IdentityAgent none`), and nothing connects anywhere but loopback.
//! - Two loopback delay proxies in this process in front of that server: `rig-wan` adds a fixed round trip
//!   (`OMHER_SSH_BENCH_RTT_MS`, 60 by default) and `rig-slow` adds the same round trip and a bandwidth cap
//!   (`OMHER_SSH_BENCH_KBPS`, 1000 KB/s by default). Measuring each step on `rig` and on `rig-wan` gives its round
//!   trips: (wan - loopback) / RTT. That count is what a slow link pays, not the loopback milliseconds.
//! - A stand-in "remote program" in this process: a TCP server that answers an 8-byte request with N bytes, random
//!   (what permessage-deflate WebSocket frames look like) or Python source (what compresses).
//!
//! It cannot outlive its run: `sshd` runs under a watchdog `sh` that stops it, kills every process whose command line
//! names the folder, and deletes the folder when this test process ends for any reason (a panic, a kill, a crash) or
//! after 20 minutes; on a normal end [`Rig`]'s `Drop` asks the watchdog to do that at once and waits for it.
//!
//! Every link is started with omher's own argv builders ([`ssh_args`], [`remote_script`], [`forward_args`],
//! [`config_args`]) and the real bridge script, and one measurement goes through [`peers::connect`] itself.
//! Candidate options are added in front of that argv (a command-line `-o` wins over the config).

#[cfg(test)]
mod tests {
    use std::io::{BufRead, BufReader, Read, Write};
    use std::net::{Shutdown, TcpListener, TcpStream};
    use std::os::unix::fs::PermissionsExt;
    use std::os::unix::process::CommandExt;
    use std::path::{Path, PathBuf};
    use std::process::{Child, Command, Stdio};
    use std::sync::{mpsc, Arc};
    use std::thread;
    use std::time::{Duration, Instant};

    use crate::bridge::{new_token, parse_ready_line};
    use crate::forward::{config_args, forward_args};
    use crate::peers::{self, remote_script, script_sha12, ssh_args};

    /// The rig's host key name in its known-hosts file (`HostKeyAlias`), the same for every route to it.
    const KEY_ALIAS: &str = "omher-ssh-bench";
    /// The watchdog stops everything after this many seconds even while the test still runs.
    const MAX_LIFE_S: u32 = 1200;
    const MIB: u32 = 1024 * 1024;

    fn env_u64(name: &str, default: u64) -> u64 {
        std::env::var(name).ok().and_then(|v| v.parse().ok()).unwrap_or(default)
    }

    fn free_port() -> u16 {
        TcpListener::bind(("127.0.0.1", 0)).unwrap().local_addr().unwrap().port()
    }

    fn ms(d: Duration) -> f64 {
        d.as_secs_f64() * 1000.0
    }

    fn sleep_until(at: Instant) {
        let now = Instant::now();
        if at > now {
            thread::sleep(at - now);
        }
    }

    fn random_bytes(n: usize) -> Vec<u8> {
        let mut b = vec![0u8; n];
        getrandom::fill(&mut b).unwrap();
        b
    }

    fn signal(pid: u32, sig: i32) {
        unsafe {
            libc::kill(pid as i32, sig);
        }
    }

    /// Every process below `pid` (children of children included), from `pgrep -P`.
    fn descendants(pid: u32) -> Vec<u32> {
        let mut out = Vec::new();
        let mut todo = vec![pid];
        while let Some(p) = todo.pop() {
            let o = Command::new("pgrep").args(["-P", &p.to_string()]).output().unwrap();
            for c in String::from_utf8_lossy(&o.stdout).split_whitespace().filter_map(|w| w.parse::<u32>().ok()) {
                out.push(c);
                todo.push(c);
            }
        }
        out
    }

    // -----------------------------------------------------------------------------------------
    // The results
    // -----------------------------------------------------------------------------------------

    struct Row {
        what: String,
        vals: Vec<f64>,
    }

    impl Row {
        fn median(&self) -> f64 {
            let mut v = self.vals.clone();
            v.sort_by(|a, b| a.partial_cmp(b).unwrap());
            let n = v.len();
            if n % 2 == 1 {
                v[n / 2]
            } else {
                (v[n / 2 - 1] + v[n / 2]) / 2.0
            }
        }
        fn min(&self) -> f64 {
            self.vals.iter().cloned().fold(f64::INFINITY, f64::min)
        }
        fn max(&self) -> f64 {
            self.vals.iter().cloned().fold(f64::NEG_INFINITY, f64::max)
        }
    }

    #[derive(Default)]
    struct Report {
        rows: Vec<Row>,
        /// (step, loopback median, delayed median): its round trips are (delayed - loopback) / the measured RTT
        pairs: Vec<(String, f64, f64)>,
    }

    impl Report {
        fn add(&mut self, what: impl Into<String>, vals: Vec<f64>) -> f64 {
            let r = Row { what: what.into(), vals };
            let m = r.median();
            println!("BENCH {:<70} runs {:>3}  median {:>9.2} ms  ({:.2} to {:.2})", r.what, r.vals.len(), m, r.min(), r.max());
            self.rows.push(r);
            m
        }

        fn table(&self) -> String {
            let mut s = String::from("| what | runs | median ms | min to max ms |\n|---|---|---|---|\n");
            for r in &self.rows {
                s += &format!("| {} | {} | {:.2} | {:.2} to {:.2} |\n", r.what, r.vals.len(), r.median(), r.min(), r.max());
            }
            s
        }

        fn pair(&mut self, what: &str, lo: f64, wan: f64) {
            self.pairs.push((what.to_string(), lo, wan));
        }

        fn trips(&self, rtt: f64) -> String {
            let mut s = format!("| step | loopback ms | +{rtt:.1} ms RTT, ms | round trips |\n|---|---|---|---|\n");
            for (w, lo, wan) in &self.pairs {
                s += &format!("| {w} | {lo:.1} | {wan:.1} | {:.1} |\n", (wan - lo) / rtt);
            }
            s
        }

        fn json(&self) -> serde_json::Value {
            serde_json::Value::Array(
                self.rows
                    .iter()
                    .map(|r| serde_json::json!({"what": r.what, "runs": r.vals.len(), "median_ms": r.median(), "min_ms": r.min(), "max_ms": r.max(), "values_ms": r.vals}))
                    .collect(),
            )
        }
    }

    // -----------------------------------------------------------------------------------------
    // A loopback link with a fixed round trip and an optional bandwidth cap
    // -----------------------------------------------------------------------------------------

    /// Accept on `listener` and pass each connection to `127.0.0.1:upstream`, every byte delivered `one_way` after it
    /// was read (so a round trip costs twice that), at most `rate` bytes per second each way when set. Order is kept;
    /// both sockets have Nagle off, so the proxy adds no wait of its own.
    fn proxy(listener: TcpListener, upstream: u16, one_way: Duration, rate: Option<f64>) {
        thread::spawn(move || {
            for c in listener.incoming() {
                let Ok(down) = c else { continue };
                let Ok(up) = TcpStream::connect(("127.0.0.1", upstream)) else { continue };
                let _ = down.set_nodelay(true);
                let _ = up.set_nodelay(true);
                pump(down.try_clone().unwrap(), up.try_clone().unwrap(), one_way, rate);
                pump(up, down, one_way, rate);
            }
        });
    }

    fn pump(mut from: TcpStream, mut to: TcpStream, one_way: Duration, rate: Option<f64>) {
        let (tx, rx) = mpsc::channel::<(Instant, Vec<u8>)>();
        thread::spawn(move || {
            let mut buf = vec![0u8; 16 * 1024];
            loop {
                match from.read(&mut buf) {
                    Ok(0) | Err(_) => break,
                    Ok(n) => {
                        if tx.send((Instant::now() + one_way, buf[..n].to_vec())).is_err() {
                            break;
                        }
                    }
                }
            }
        });
        thread::spawn(move || {
            let mut free = Instant::now();
            for (due, bytes) in rx {
                let at = match rate {
                    Some(r) => {
                        free = due.max(free) + Duration::from_secs_f64(bytes.len() as f64 / r);
                        free
                    }
                    None => due,
                };
                sleep_until(at);
                if to.write_all(&bytes).is_err() {
                    break;
                }
            }
            let _ = to.shutdown(Shutdown::Write);
        });
    }

    // -----------------------------------------------------------------------------------------
    // The stand-in remote program
    // -----------------------------------------------------------------------------------------

    /// A server that reads an 8-byte request (reply length as u32 LE, then 0 for Python source or 1 for random
    /// bytes) and answers with that many bytes. Returns its port.
    fn answer_server(text: Arc<Vec<u8>>, random: Arc<Vec<u8>>) -> u16 {
        let l = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = l.local_addr().unwrap().port();
        thread::spawn(move || {
            for c in l.incoming() {
                let Ok(mut s) = c else { continue };
                let _ = s.set_nodelay(true);
                let (text, random) = (Arc::clone(&text), Arc::clone(&random));
                thread::spawn(move || {
                    let mut h = [0u8; 8];
                    while s.read_exact(&mut h).is_ok() {
                        let n = u32::from_le_bytes([h[0], h[1], h[2], h[3]]) as usize;
                        let src = if h[4] == 0 { &text } else { &random };
                        if s.write_all(&src[..n.min(src.len())]).is_err() {
                            break;
                        }
                    }
                });
            }
        });
        port
    }

    /// One request for `n` bytes of `kind` on `s`; the time until the last byte arrived.
    fn ask(s: &mut TcpStream, n: u32, kind: u8) -> std::io::Result<Duration> {
        let t = Instant::now();
        let mut h = [0u8; 8];
        h[..4].copy_from_slice(&n.to_le_bytes());
        h[4] = kind;
        s.write_all(&h)?;
        let mut got = 0usize;
        let mut buf = vec![0u8; 64 * 1024];
        while got < n as usize {
            let k = s.read(&mut buf)?;
            if k == 0 {
                return Err(std::io::Error::other("closed"));
            }
            got += k;
        }
        Ok(t.elapsed())
    }

    fn open_stream(port: u16) -> std::io::Result<TcpStream> {
        let s = TcpStream::connect(("127.0.0.1", port))?;
        s.set_nodelay(true)?;
        s.set_read_timeout(Some(Duration::from_secs(60)))?;
        Ok(s)
    }

    /// Wait until a request through `port` is answered; the time it took from `t0`.
    fn usable(port: u16, t0: Instant, child: &mut Child) -> Duration {
        let deadline = t0 + Duration::from_secs(45);
        loop {
            if let Ok(mut s) = open_stream(port) {
                if ask(&mut s, 1, 1).is_ok() {
                    return t0.elapsed();
                }
            }
            if let Ok(Some(st)) = child.try_wait() {
                panic!("ssh ended before its forward was usable: {st}");
            }
            assert!(Instant::now() < deadline, "the forward on {port} never answered");
            thread::sleep(Duration::from_millis(2));
        }
    }

    // -----------------------------------------------------------------------------------------
    // A minimal WebSocket client (text frames, masked as a client must, no extensions)
    // -----------------------------------------------------------------------------------------

    struct Ws(TcpStream);

    impl Ws {
        fn open(port: u16, token: &str) -> Ws {
            let mut s = open_stream(port).unwrap();
            let req = format!(
                "GET /?token={token} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n"
            );
            s.write_all(req.as_bytes()).unwrap();
            let mut head = Vec::new();
            let mut b = [0u8; 1];
            while !head.ends_with(b"\r\n\r\n") {
                s.read_exact(&mut b).unwrap();
                head.push(b[0]);
            }
            assert!(head.starts_with(b"HTTP/1.1 101"), "{}", String::from_utf8_lossy(&head));
            Ws(s)
        }

        fn call(&mut self, id: &str, op: &str) -> serde_json::Value {
            self.send(&serde_json::json!({"id": id, "op": op}).to_string());
            loop {
                let (opcode, data) = self.recv();
                if opcode != 1 {
                    continue;
                }
                let v: serde_json::Value = serde_json::from_slice(&data).unwrap();
                if v.get("id").and_then(|x| x.as_str()) == Some(id) {
                    return v;
                }
            }
        }

        fn send(&mut self, text: &str) {
            let data = text.as_bytes();
            let mut f = vec![0x81u8];
            if data.len() < 126 {
                f.push(0x80 | data.len() as u8);
            } else {
                f.push(0x80 | 126);
                f.extend_from_slice(&(data.len() as u16).to_be_bytes());
            }
            let mask = [0x5au8, 0x13, 0xc7, 0x2e];
            f.extend_from_slice(&mask);
            f.extend(data.iter().enumerate().map(|(i, c)| c ^ mask[i % 4]));
            self.0.write_all(&f).unwrap();
        }

        fn recv(&mut self) -> (u8, Vec<u8>) {
            let mut h = [0u8; 2];
            self.0.read_exact(&mut h).unwrap();
            let mut len = (h[1] & 0x7f) as u64;
            if len == 126 {
                let mut l = [0u8; 2];
                self.0.read_exact(&mut l).unwrap();
                len = u16::from_be_bytes(l) as u64;
            } else if len == 127 {
                let mut l = [0u8; 8];
                self.0.read_exact(&mut l).unwrap();
                len = u64::from_be_bytes(l);
            }
            let mut data = vec![0u8; len as usize];
            self.0.read_exact(&mut data).unwrap();
            (h[0] & 0x0f, data)
        }
    }

    // -----------------------------------------------------------------------------------------
    // The rig
    // -----------------------------------------------------------------------------------------

    struct Rig {
        dir: PathBuf,
        /// `<dir>/bin/ssh`: `exec <real ssh> -F <dir>/client_config "$@"`.
        ssh: PathBuf,
        watch: Child,
        sshd: u32,
        python: String,
        rtt: Duration,
        rate: f64,
        /// The stand-in program's port, and a proxy to it with the same round trip as `rig-wan` (no ssh).
        answer: u16,
        answer_wan: u16,
    }

    fn keygen(path: &Path) {
        let st = Command::new("ssh-keygen").args(["-q", "-t", "ed25519", "-N", "", "-C", "omher-ssh-bench", "-f"]).arg(path).stdin(Stdio::null()).status().unwrap();
        assert!(st.success(), "ssh-keygen failed");
    }

    fn find_python() -> String {
        let mut tries: Vec<String> = std::env::var("OMHER_SSH_BENCH_PYTHON").into_iter().collect();
        tries.extend(["python".to_string(), "python3".to_string()]);
        for p in tries {
            if let Ok(o) = Command::new(&p).args(["-c", "import websockets,sys;print(sys.executable)"]).stderr(Stdio::null()).output() {
                if o.status.success() {
                    return String::from_utf8_lossy(&o.stdout).trim().to_string();
                }
            }
        }
        panic!("no Python with `websockets` on PATH; set OMHER_SSH_BENCH_PYTHON");
    }

    fn real_ssh() -> PathBuf {
        let path = std::env::var_os("PATH").unwrap_or_default();
        std::env::split_paths(&path).map(|d| d.join("ssh")).find(|p| p.is_file()).expect("no ssh on PATH")
    }

    impl Rig {
        fn start() -> Rig {
            let dir = std::env::temp_dir().join(format!("omher-ssh-bench-{}", std::process::id()));
            let _ = std::fs::remove_dir_all(&dir);
            std::fs::create_dir_all(dir.join("bin")).unwrap();
            std::fs::create_dir_all(dir.join("home")).unwrap();
            std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap();
            let d = dir.to_str().unwrap().to_string();
            assert!(!d.contains(['\'', ' ', '"', '\\']), "temp folder with a quote or space: {d}");
            keygen(&dir.join("host_key"));
            keygen(&dir.join("client_key"));
            std::fs::copy(dir.join("client_key.pub"), dir.join("authorized_keys")).unwrap();
            let python = find_python();
            let user = String::from_utf8(Command::new("id").arg("-un").output().unwrap().stdout).unwrap().trim().to_string();
            let rtt = Duration::from_millis(env_u64("OMHER_SSH_BENCH_RTT_MS", 60));
            let rate = env_u64("OMHER_SSH_BENCH_KBPS", 1000) as f64 * 1000.0;

            let sshd_port = free_port();
            let wan = TcpListener::bind(("127.0.0.1", 0)).unwrap();
            let slow = TcpListener::bind(("127.0.0.1", 0)).unwrap();
            let (wan_port, slow_port) = (wan.local_addr().unwrap().port(), slow.local_addr().unwrap().port());
            proxy(wan, sshd_port, rtt / 2, None);
            proxy(slow, sshd_port, rtt / 2, Some(rate));

            let text = std::fs::read(Path::new(env!("CARGO_MANIFEST_DIR")).join("../bridge/omher_bridge.py")).unwrap();
            let text: Vec<u8> = text.iter().cycle().take(8 * MIB as usize).copied().collect();
            let answer = answer_server(Arc::new(text), Arc::new(random_bytes(8 * MIB as usize)));
            let calib = TcpListener::bind(("127.0.0.1", 0)).unwrap();
            let answer_wan = calib.local_addr().unwrap().port();
            proxy(calib, answer, rtt / 2, None);

            let sshd_config = format!(
                "ListenAddress 127.0.0.1\nPort {sshd_port}\nHostKey {d}/host_key\nPidFile {d}/sshd.pidfile\n\
                 AuthorizedKeysFile {d}/authorized_keys\nAuthenticationMethods publickey\nPubkeyAuthentication yes\n\
                 PasswordAuthentication no\nKbdInteractiveAuthentication no\nUsePAM no\nStrictModes no\nPermitRootLogin no\n\
                 AllowTcpForwarding local\nPermitOpen 127.0.0.1:*\nAllowStreamLocalForwarding no\nAllowAgentForwarding no\n\
                 GatewayPorts no\nX11Forwarding no\nPermitTunnel no\nPermitUserRC no\nPermitUserEnvironment no\nUseDNS no\n\
                 PrintMotd no\nPerSourcePenalties no\nMaxStartups 100\nMaxSessions 100\n\
                 SetEnv HOME={d}/home OMHER_HERMES_PYTHON={python}\nLogLevel ERROR\n"
            );
            std::fs::write(dir.join("sshd_config"), sshd_config).unwrap();
            let check = Command::new("/usr/sbin/sshd").args(["-t", "-f"]).arg(dir.join("sshd_config")).output().unwrap();
            assert!(check.status.success(), "sshd -t: {}", String::from_utf8_lossy(&check.stderr));

            let host_pub = std::fs::read_to_string(dir.join("host_key.pub")).unwrap();
            let key: Vec<&str> = host_pub.split_whitespace().take(2).collect();
            std::fs::write(dir.join("known_hosts"), format!("{KEY_ALIAS} {} {}\n", key[0], key[1])).unwrap();
            // `rig-mux` and `rig-mux-wan` stand for a person whose own config shares connections, as many have it
            // (`ControlMaster auto`, `ControlPersist yes`), `rig-mux-np` for one with `ControlMaster auto` alone; the
            // other hosts share nothing unless the argv says so
            let client = format!(
                "Host rig rig-wan rig-slow rig-mux rig-mux-wan rig-mux-np\n  HostName 127.0.0.1\n  User {user}\n  IdentityFile {d}/client_key\n\
                 \x20 IdentitiesOnly yes\n  IdentityAgent none\n  HostKeyAlias {KEY_ALIAS}\n  UserKnownHostsFile {d}/known_hosts\n\
                 \x20 GlobalKnownHostsFile /dev/null\n  StrictHostKeyChecking yes\n  UpdateHostKeys no\n  CheckHostIP no\n\
                 Host rig rig-wan rig-slow\n  ControlMaster no\n  ControlPath none\n\
                 Host rig-mux\n  ControlMaster auto\n  ControlPath {d}/pm1\n  ControlPersist yes\n  Port {sshd_port}\n\
                 Host rig-mux-wan\n  ControlMaster auto\n  ControlPath {d}/pm2\n  ControlPersist yes\n  Port {wan_port}\n\
                 Host rig-mux-np\n  ControlMaster auto\n  ControlPath {d}/pm3\n  Port {sshd_port}\n\
                 Host rig\n  Port {sshd_port}\nHost rig-wan\n  Port {wan_port}\nHost rig-slow\n  Port {slow_port}\n"
            );
            std::fs::write(dir.join("client_config"), client).unwrap();
            let ssh = dir.join("bin/ssh");
            std::fs::write(&ssh, format!("#!/bin/sh\nexec '{}' -F '{d}/client_config' \"$@\"\n", real_ssh().display())).unwrap();
            std::fs::set_permissions(&ssh, std::fs::Permissions::from_mode(0o755)).unwrap();

            // sshd under a watchdog: when this process is gone (or after MAX_LIFE_S, or on TERM from Drop) it kills
            // every process below sshd (a session the drop rows froze with SIGSTOP included: its name does not
            // carry the folder), stops sshd, kills whatever names the folder, and deletes the folder
            let watch_script = format!(
                r#"d="$1"; "$2" -D -f "$d/sshd_config" 2>>"$d/sshd.log" & p=$!; echo $p > "$d/sshd.pid"
k() {{ for c in $(pgrep -P "$1"); do echo "$c"; k "$c"; done; }}
n=0; trap 'n={MAX_LIFE_S}' TERM INT HUP
while [ "$n" -lt {MAX_LIFE_S} ] && kill -0 "$PPID" 2>/dev/null && kill -0 "$p" 2>/dev/null; do sleep 1 & wait $!; n=$((n+1)); done
kill -9 $(k "$p") 2>/dev/null; kill "$p" 2>/dev/null; pkill -f "$d/" 2>/dev/null; sleep 0.3; pkill -9 -f "$d/" 2>/dev/null; rm -rf "$d""#
            );
            let watch = Command::new("/bin/sh").arg("-c").arg(watch_script).arg("omher-ssh-bench-watch").arg(&dir).arg("/usr/sbin/sshd").stdin(Stdio::null()).spawn().unwrap();
            let deadline = Instant::now() + Duration::from_secs(10);
            while TcpStream::connect(("127.0.0.1", sshd_port)).is_err() {
                assert!(Instant::now() < deadline, "sshd never listened: {}", std::fs::read_to_string(dir.join("sshd.log")).unwrap_or_default());
                thread::sleep(Duration::from_millis(20));
            }
            let sshd: u32 = std::fs::read_to_string(dir.join("sshd.pid")).unwrap().trim().parse().unwrap();
            // omher's own `ssh` (peers::connect) is found on PATH: the wrapper first
            let path = std::env::var_os("PATH").unwrap_or_default();
            let mut dirs = vec![dir.join("bin")];
            dirs.extend(std::env::split_paths(&path));
            std::env::set_var("PATH", std::env::join_paths(dirs).unwrap());
            Rig { dir, ssh, watch, sshd, python, rtt, rate, answer, answer_wan }
        }

        fn cmd(&self, args: &[String]) -> Command {
            let mut c = Command::new(&self.ssh);
            c.args(args).process_group(0);
            c
        }

        /// Run `ssh <args>` to its end with stdin, stdout and stderr closed or discarded; the wall time.
        fn run(&self, args: &[String]) -> Duration {
            let t = Instant::now();
            let o = self.cmd(args).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::piped()).output().unwrap();
            let el = t.elapsed();
            assert!(o.status.success(), "ssh {args:?}: {}", String::from_utf8_lossy(&o.stderr));
            el
        }
    }

    impl Drop for Rig {
        fn drop(&mut self) {
            signal(self.watch.id(), libc::SIGTERM);
            let deadline = Instant::now() + Duration::from_secs(10);
            while self.watch.try_wait().ok().flatten().is_none() && Instant::now() < deadline {
                thread::sleep(Duration::from_millis(50));
            }
            let left = Command::new("pgrep").args(["-f", &format!("{}/", self.dir.display())]).output().map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string()).unwrap_or_default();
            let gone = !self.dir.exists();
            let _ = std::fs::remove_dir_all(&self.dir);
            println!("BENCH cleanup: folder deleted by the watchdog: {gone}; processes naming it left: [{left}]");
        }
    }

    fn s(words: &[&str]) -> Vec<String> {
        words.iter().map(|w| w.to_string()).collect()
    }

    /// `extra` `-o` options in front of `args`.
    fn with(extra: &[&str], args: Vec<String>) -> Vec<String> {
        let mut a = Vec::new();
        for o in extra {
            a.push("-o".to_string());
            a.push(o.to_string());
        }
        a.extend(args);
        a
    }

    /// The peer link's argv (rule 31) with the stand-in in place of the remote script: `cat` holds the session open
    /// until stdin closes, and the forward reaches the stand-in program.
    struct StandIn {
        child: Child,
        local: u16,
    }

    impl StandIn {
        fn start(rig: &Rig, host: &str, extra: &[&str], target: u16) -> (StandIn, Duration) {
            let local = free_port();
            let args = with(extra, ssh_args(host, None, local, target, "exec cat > /dev/null", peers::Bootstrap::Posix));
            let t0 = Instant::now();
            let mut child = rig.cmd(&args).stdin(Stdio::piped()).stdout(Stdio::null()).stderr(Stdio::null()).spawn().unwrap();
            let up = usable(local, t0, &mut child);
            (StandIn { child, local }, up)
        }

        fn stop(mut self) {
            self.child.stdin.take();
            let deadline = Instant::now() + Duration::from_secs(5);
            while self.child.try_wait().ok().flatten().is_none() && Instant::now() < deadline {
                thread::sleep(Duration::from_millis(5));
            }
            let _ = self.child.kill();
            let _ = self.child.wait();
        }
    }

    /// The real link by hand, with the same argv and script as `peers::connect`, timing each line the remote script
    /// prints, then the first WebSocket answer through the forward and `small` more `hello`s.
    struct Phases {
        python_line: Duration,
        pyver_line: Duration,
        checked: Duration,
        ready: Duration,
        ws_open: Duration,
        first_hello: Duration,
        hellos: Vec<f64>,
        copied: bool,
        /// This computer's end of the link's forward.
        local: u16,
    }

    fn bridge_link(rig: &Rig, host: &str, extra: &[&str], script: &[u8], small: usize) -> Phases {
        let local = free_port();
        let mut remote_port = free_port();
        while remote_port == local {
            remote_port = free_port();
        }
        let token = new_token().unwrap();
        let rs = remote_script(&script_sha12(script), script.len(), remote_port);
        let args = with(extra, ssh_args(host, None, local, remote_port, &rs, peers::Bootstrap::Posix));
        let t0 = Instant::now();
        let mut child = rig.cmd(&args).stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped()).spawn().unwrap();
        let mut stdin = child.stdin.take();
        let (tx, rx) = mpsc::channel::<(Instant, String)>();
        let out = child.stdout.take().unwrap();
        thread::spawn(move || {
            for line in BufReader::new(out).lines().map_while(Result::ok) {
                let _ = tx.send((Instant::now(), line));
            }
        });
        let err = child.stderr.take().unwrap();
        let errs = Arc::new(std::sync::Mutex::new(Vec::<String>::new()));
        let e2 = Arc::clone(&errs);
        thread::spawn(move || {
            for line in BufReader::new(err).lines().map_while(Result::ok) {
                e2.lock().unwrap().push(line);
            }
        });
        let (mut python_line, mut pyver_line, mut checked) = (None, None, None);
        let mut copied = false;
        let ready = loop {
            let (at, line) = rx.recv_timeout(Duration::from_secs(90)).unwrap_or_else(|_| panic!("no ready line: {:?}", errs.lock().unwrap()));
            if line.starts_with("OMHER_PEER_PYTHON ") {
                python_line = Some(at - t0);
            } else if line.starts_with("OMHER_PEER_PYVER ") {
                pyver_line = Some(at - t0);
            } else if line.trim() == "OMHER_PEER_HAVE" {
                checked = Some(at - t0);
            } else if line.trim() == "OMHER_PEER_NEED" {
                checked = Some(at - t0);
                copied = true;
                let w = stdin.as_mut().unwrap();
                w.write_all(script).unwrap();
                w.flush().unwrap();
            } else if line.trim() == "OMHER_PEER_TOKEN" {
                stdin.as_mut().unwrap().write_all(format!("{token}\n").as_bytes()).unwrap();
            } else if parse_ready_line(&line) == Some(remote_port) {
                break at - t0;
            }
        };
        let mut ws = Ws::open(local, &token);
        let ws_open = t0.elapsed();
        assert_eq!(ws.call("h0", "hello")["ok"], serde_json::json!(true));
        let first_hello = t0.elapsed();
        let mut hellos = Vec::new();
        for i in 0..small {
            let t = Instant::now();
            ws.call(&format!("h{}", i + 1), "hello");
            hellos.push(ms(t.elapsed()));
        }
        drop(ws);
        drop(stdin);
        thread::sleep(Duration::from_millis(100));
        let _ = child.kill();
        let _ = child.wait();
        Phases {
            python_line: python_line.unwrap(),
            pyver_line: pyver_line.unwrap(),
            checked: checked.unwrap(),
            ready,
            ws_open,
            first_hello,
            hellos,
            copied,
            local,
        }
    }

    fn wipe_copy(rig: &Rig) {
        let _ = std::fs::remove_dir_all(rig.dir.join("home/.omher"));
    }

    /// Measure the link's steps on `host` (cold: the bridge script copied first; warm: already there).
    /// Returns the medians in table order: first line, Python version, hash check, ready, WebSocket open, first
    /// answer, total.
    fn phases(rep: &mut Report, rig: &Rig, host: &str, label: &str, extra: &[&str], script: &[u8], runs: usize, cold: bool) -> Vec<f64> {
        let mut all = Vec::new();
        for _ in 0..runs {
            if cold {
                wipe_copy(rig);
            }
            let p = bridge_link(rig, host, extra, script, if cold { 0 } else { 20 });
            assert_eq!(p.copied, cold);
            all.push(p);
        }
        let kind = if cold { "cold (script copied)" } else { "warm (script there)" };
        let col = |f: &dyn Fn(&Phases) -> f64| all.iter().map(f).collect::<Vec<f64>>();
        let medians = vec![
            rep.add(format!("{label}: link {kind}: ssh start to first script line (login, shell, discovery)"), col(&|p| ms(p.python_line))),
            rep.add(format!("{label}: link {kind}: Python version line (one Python start)"), col(&|p| ms(p.pyver_line - p.python_line))),
            rep.add(format!("{label}: link {kind}: hash check (one Python start)"), col(&|p| ms(p.checked - p.pyver_line))),
            rep.add(format!("{label}: link {kind}: to the bridge's ready line{}", if cold { " (copy included)" } else { "" }), col(&|p| ms(p.ready - p.checked))),
            rep.add(format!("{label}: link {kind}: WebSocket open through the forward"), col(&|p| ms(p.ws_open - p.ready))),
            rep.add(format!("{label}: link {kind}: first `hello` answer"), col(&|p| ms(p.first_hello - p.ws_open))),
            rep.add(format!("{label}: link {kind}: TOTAL ssh start to first answer"), col(&|p| ms(p.first_hello))),
        ];
        if !cold {
            rep.add(format!("{label}: `hello` round trip through the link"), all.iter().flat_map(|p| p.hellos.clone()).collect());
        }
        medians
    }

    #[test]
    #[ignore = "starts a throwaway sshd on loopback; run with OMHER_SSH_BENCH=1 (see bench/ssh/README.md)"]
    fn ssh_link_bench() {
        if std::env::var("OMHER_SSH_BENCH").as_deref() != Ok("1") {
            eprintln!("skipped: set OMHER_SSH_BENCH=1 to start the throwaway sshd and measure");
            return;
        }
        let quick = std::env::var("OMHER_SSH_BENCH_QUICK").as_deref() == Ok("1");
        let n = |full: usize| if quick { full.min(3) } else { full };
        // OMHER_SSH_BENCH_ONLY=link,config runs only those sections (calib, login, link, transport, extra, drop, config)
        let only = std::env::var("OMHER_SSH_BENCH_ONLY").ok();
        let want = |name: &str| only.as_deref().is_none_or(|o| o.split(',').any(|x| x.trim() == name));
        let rig = Rig::start();
        let mut rep = Report::default();
        let rtt_ms = ms(rig.rtt);
        let script = std::fs::read(Path::new(env!("CARGO_MANIFEST_DIR")).join("../bridge/omher_bridge.py")).unwrap();
        println!("BENCH rig: {} rtt {rtt_ms} ms, rig-slow {} KB/s, python {}, ssh {}", rig.dir.display(), rig.rate / 1000.0, rig.python, String::from_utf8_lossy(&Command::new("ssh").arg("-V").output().unwrap().stderr).trim());
        let quiet = |c: &mut Command| -> bool { c.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).status().unwrap().success() };
        // per host: the medians each round-trip row compares
        let mut med: std::collections::HashMap<String, f64> = std::collections::HashMap::new();

        // ---- calibration: the wrapper, and the proxy's round trip without ssh
        let mut rtt = rtt_ms;
        if want("calib") {
            let real = real_ssh();
            rep.add("calibration: `ssh -V` directly", (0..n(15)).map(|_| { let t = Instant::now(); Command::new(&real).arg("-V").output().unwrap(); ms(t.elapsed()) }).collect());
            rep.add("calibration: `ssh -V` through the rig's wrapper", (0..n(15)).map(|_| { let t = Instant::now(); Command::new(&rig.ssh).arg("-V").output().unwrap(); ms(t.elapsed()) }).collect());
            let mut direct = open_stream(rig.answer).unwrap();
            let base = rep.add("calibration: 256 B answer, direct (no ssh)", (0..n(40)).map(|_| ms(ask(&mut direct, 256, 1).unwrap())).collect());
            let mut calib = open_stream(rig.answer_wan).unwrap();
            // the round trip the proxy really adds (the machine's timers stretch each sleep a little): the unit of the
            // round-trip counts below
            rtt = rep.add(format!("calibration: 256 B answer through the {rtt_ms} ms proxy (no ssh)"), (0..n(40)).map(|_| ms(ask(&mut calib, 256, 1).unwrap())).collect()) - base;
        }

        // ---- process start and login, per host
        if want("login") {
            let look = config_args("rig", None);
            rep.add("rule 63's `ssh -G` look (no network)", (0..n(15)).map(|_| ms(rig.run(&look))).collect());
            for host in ["rig", "rig-wan"] {
                let m = rep.add(format!("{host}: `ssh -T host true` (start, key exchange, login, one command, exit)"), (0..n(11)).map(|_| ms(rig.run(&s(&["-o", "BatchMode=yes", "-T", host, "true"])))).collect());
                med.insert(format!("{host} login"), m);
                let m = rep.add(format!("{host}: `ssh -tt host true` (the same with a terminal, as a remote terminal would)"), (0..n(7)).map(|_| ms(rig.run(&s(&["-o", "BatchMode=yes", "-tt", host, "true"])))).collect());
                med.insert(format!("{host} tty"), m);
            }
        }

        // ---- the real link: by hand with timestamps, then through peers::connect itself
        if want("link") {
            for (host, runs) in [("rig", 7), ("rig-wan", 5)] {
                let cold = phases(&mut rep, &rig, host, host, &[], &script, n(2), true);
                med.insert(format!("{host} cold total"), cold[6]);
                let warm = phases(&mut rep, &rig, host, host, &[], &script, n(runs), false);
                for (i, step) in ["first line", "pyver", "check", "ready", "ws open", "first hello", "warm total"].iter().enumerate() {
                    med.insert(format!("{host} {step}"), warm[i]);
                }
                let m = rep.add(
                    format!("{host}: peers::connect to Ok (warm), the app's own code path"),
                    (0..n(runs))
                        .map(|_| {
                            let t = Instant::now();
                            let up = peers::connect(host, None, &script, peers::Bootstrap::Posix).unwrap_or_else(|f| panic!("{f:?}"));
                            let el = ms(t.elapsed());
                            up.stop();
                            el
                        })
                        .collect(),
                );
                med.insert(format!("{host} connect"), m);
            }
            // the one-time copy on a capped link, with and without ssh compression
            for (label, extra) in [("rig-slow", &[][..]), ("rig-slow Compression=yes", &["Compression=yes"][..])] {
                phases(&mut rep, &rig, "rig-slow", label, extra, &script, n(3), true);
            }
        }

        // ---- transport through the link's forward: small and large answers, compression on and off
        if want("transport") {
            for host in ["rig", "rig-wan"] {
                for (label, extra) in [("", &[][..]), (" Compression=yes", &["Compression=yes"][..])] {
                    let (link, _) = StandIn::start(&rig, host, extra, rig.answer);
                    let mut c = open_stream(link.local).unwrap();
                    // the first request on a new local connection also pays the forward's channel open: not counted
                    ask(&mut c, 1, 1).unwrap();
                    rep.add(format!("{host}{label}: 256 B answer through the forward"), (0..n(40)).map(|_| ms(ask(&mut c, 256, 1).unwrap())).collect());
                    rep.add(format!("{host}{label}: 1 MiB random answer through the forward"), (0..n(7)).map(|_| ms(ask(&mut c, MIB, 1).unwrap())).collect());
                    rep.add(format!("{host}{label}: 1 MiB Python source answer through the forward"), (0..n(7)).map(|_| ms(ask(&mut c, MIB, 0).unwrap())).collect());
                    if host == "rig-wan" && label.is_empty() {
                        rep.add(format!("{host}: 8 MiB random answer through the forward (channel window)"), (0..n(3)).map(|_| ms(ask(&mut c, 8 * MIB, 1).unwrap())).collect());
                    }
                    drop(c);
                    link.stop();
                }
            }
            let mut c = open_stream(rig.answer).unwrap();
            rep.add("direct (no ssh): 1 MiB random answer", (0..n(7)).map(|_| ms(ask(&mut c, MIB, 1).unwrap())).collect());
            let mut c = open_stream(rig.answer_wan).unwrap();
            rep.add(format!("{rtt_ms} ms proxy (no ssh): 8 MiB random answer"), (0..n(3)).map(|_| ms(ask(&mut c, 8 * MIB, 1).unwrap())).collect());
            for (label, extra) in [("", &[][..]), (" Compression=yes", &["Compression=yes"][..])] {
                let (link, _) = StandIn::start(&rig, "rig-slow", extra, rig.answer);
                let mut c = open_stream(link.local).unwrap();
                ask(&mut c, 1, 1).unwrap();
                rep.add(format!("rig-slow{label}: 1 MiB random answer"), (0..n(3)).map(|_| ms(ask(&mut c, MIB, 1).unwrap())).collect());
                rep.add(format!("rig-slow{label}: 1 MiB Python source answer"), (0..n(3)).map(|_| ms(ask(&mut c, MIB, 0).unwrap())).collect());
                drop(c);
                link.stop();
            }
        }

        // ---- each extra `ssh` for the same host: rule 63's forward, alone and riding a shared connection
        if want("extra") {
            let cm = rig.dir.join("cm");
            let cm_opt = format!("ControlPath={}", cm.display());
            for host in ["rig", "rig-wan"] {
                let m = rep.add(
                    format!("{host}: rule 63 forward, own connection: start to first answer"),
                    (0..n(7))
                        .map(|_| {
                            let local = free_port();
                            let t0 = Instant::now();
                            let mut child = rig.cmd(&forward_args(host, None, local, rig.answer, false)).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn().unwrap();
                            let up = usable(local, t0, &mut child);
                            signal(child.id(), libc::SIGTERM);
                            let _ = child.wait();
                            ms(up)
                        })
                        .collect(),
                );
                med.insert(format!("{host} forward"), m);
                // candidate: the peer link as a ControlMaster, the forward and a command as clients of it
                let (master, _) = StandIn::start(&rig, host, &["ControlMaster=yes", &cm_opt, "ControlPersist=no"], rig.answer);
                let deadline = Instant::now() + Duration::from_secs(10);
                while !cm.exists() {
                    assert!(Instant::now() < deadline, "no control socket");
                    thread::sleep(Duration::from_millis(5));
                }
                let m = rep.add(format!("{host}: candidate ControlMaster: `ssh -T host true` through the master"), (0..n(11)).map(|_| ms(rig.run(&with(&["ControlMaster=no", &cm_opt], s(&["-T", host, "true"]))))).collect());
                med.insert(format!("{host} mux login"), m);
                let mut outlived = 0;
                let vals = (0..n(7))
                    .map(|_| {
                        let local = free_port();
                        let args: Vec<String> = forward_args(host, None, local, rig.answer, false).into_iter().map(|w| if w == "ControlPath=none" { cm_opt.clone() } else { w }).collect();
                        let t0 = Instant::now();
                        let mut child = rig.cmd(&args).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn().unwrap();
                        let up = usable(local, t0, &mut child);
                        signal(child.id(), libc::SIGTERM);
                        let _ = child.wait();
                        thread::sleep(Duration::from_millis(200));
                        if open_stream(local).is_ok_and(|mut s| ask(&mut s, 1, 1).is_ok()) {
                            outlived += 1;
                        }
                        ms(up)
                    })
                    .collect();
                let m = rep.add(format!("{host}: candidate ControlMaster: forward through the master, start to first answer"), vals);
                med.insert(format!("{host} mux forward"), m);
                println!("BENCH {host}: candidate ControlMaster: forwards still answering after their own ssh was stopped: {outlived} of {}", n(7));
                master.stop();
                let _ = std::fs::remove_file(&cm);
            }
        }

        // ---- a dropped link: a far end that closes, and one that goes silent (ServerAlive 5 s x 3)
        if want("drop") {
            rep.add(
                "rig: far end killed: until the link's ssh exits",
                (0..n(5))
                    .map(|_| {
                        let (mut link, _) = StandIn::start(&rig, "rig", &[], rig.answer);
                        let far = descendants(rig.sshd);
                        let t0 = Instant::now();
                        for p in &far {
                            signal(*p, libc::SIGKILL);
                        }
                        while link.child.try_wait().unwrap().is_none() {
                            assert!(t0.elapsed() < Duration::from_secs(60));
                            thread::sleep(Duration::from_millis(2));
                        }
                        let el = ms(t0.elapsed());
                        link.stop();
                        el
                    })
                    .collect(),
            );
            if std::env::var("OMHER_SSH_BENCH_SKIP_SILENT").as_deref() != Ok("1") {
                rep.add(
                    "rig: far end frozen (SIGSTOP): until the link's ssh exits",
                    (0..n(3))
                        .map(|_| {
                            let (mut link, _) = StandIn::start(&rig, "rig", &[], rig.answer);
                            let far = descendants(rig.sshd);
                            let t0 = Instant::now();
                            for p in &far {
                                signal(*p, libc::SIGSTOP);
                            }
                            while link.child.try_wait().unwrap().is_none() {
                                assert!(t0.elapsed() < Duration::from_secs(90));
                                thread::sleep(Duration::from_millis(10));
                            }
                            let el = ms(t0.elapsed());
                            for p in &far {
                                signal(*p, libc::SIGKILL);
                            }
                            link.stop();
                            el
                        })
                        .collect(),
                );
            }
        }

        // ---- the person's own ControlMaster (`auto` with `ControlPersist yes` in their config): what the link
        // leaves behind once omher stopped it, with the argv as `ssh_args` builds it and with sharing turned off
        if want("config") {
            for (host, pm) in [("rig-mux", "pm1"), ("rig-mux-wan", "pm2")] {
                let pm = rig.dir.join(pm);
                for (label, extra) in [("the link's argv as built", &[][..]), ("+ ControlMaster=no ControlPath=none", &["ControlMaster=no", "ControlPath=none"][..])] {
                    let runs = n(3);
                    let (mut times, mut masters, mut listening) = (Vec::new(), 0, 0);
                    for _ in 0..runs {
                        let p = bridge_link(&rig, host, extra, &script, 0);
                        times.push(ms(p.first_hello));
                        thread::sleep(Duration::from_millis(500));
                        if pm.exists() && quiet(&mut rig.cmd(&s(&["-O", "check", host]))) {
                            masters += 1;
                        }
                        if TcpStream::connect(("127.0.0.1", p.local)).is_ok() {
                            listening += 1;
                        }
                    }
                    rep.add(format!("{host} (the person's ControlMaster auto, ControlPersist yes), {label}: ssh start to first answer"), times);
                    println!("BENCH {host}, {label}: after omher stopped the link, a master still ran {masters} of {runs} times; the link's local forward port still listened {listening} of {runs} times");
                    // the person's master ends here, as their own `ssh -O exit` would end it
                    quiet(&mut rig.cmd(&s(&["-O", "exit", host])));
                    let _ = std::fs::remove_file(&pm);
                }
            }
            // `ControlMaster auto` alone: omher's link, started first, becomes the master the person's own later `ssh`
            // rides; stopping the link as `Up::stop` does (stdin closed, 150 ms, then a kill) is then the end of theirs
            let pm = rig.dir.join("pm3");
            for (label, extra) in [("the link's argv as built", &[][..]), ("+ ControlMaster=no ControlPath=none", &["ControlMaster=no", "ControlPath=none"][..])] {
                let runs = n(3);
                let mut ended = 0;
                for _ in 0..runs {
                    let (mut link, _) = StandIn::start(&rig, "rig-mux-np", extra, rig.answer);
                    let mut theirs = rig.cmd(&s(&["-T", "rig-mux-np", "sleep 30"])).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn().unwrap();
                    thread::sleep(Duration::from_millis(1500));
                    assert!(theirs.try_wait().unwrap().is_none(), "the person's own ssh ended early");
                    link.child.stdin.take();
                    thread::sleep(Duration::from_millis(150));
                    let _ = link.child.kill();
                    let _ = link.child.wait();
                    thread::sleep(Duration::from_millis(2000));
                    if theirs.try_wait().unwrap().is_some() {
                        ended += 1;
                    }
                    let _ = theirs.kill();
                    let _ = theirs.wait();
                    quiet(&mut rig.cmd(&s(&["-O", "exit", "rig-mux-np"])));
                    let _ = std::fs::remove_file(&pm);
                }
                println!("BENCH rig-mux-np (the person's ControlMaster auto), {label}: the person's own ssh session started after the link ended with the link {ended} of {runs} times");
            }
        }

        // ---- round trips: (wan - loopback) / measured RTT for each step measured on both
        for (key, what) in [
            ("login", "`ssh -T host true`"),
            ("tty", "`ssh -tt host true`"),
            ("first line", "link: ssh start to first script line"),
            ("ready", "link: the bridge's start (after the check)"),
            ("ws open", "link: WebSocket open through the forward"),
            ("first hello", "link: first `hello` answer"),
            ("warm total", "link warm: ssh start to first answer"),
            ("cold total", "link cold: ssh start to first answer"),
            ("connect", "peers::connect (warm) to Ok"),
            ("forward", "rule 63 forward, own connection"),
            ("mux login", "candidate ControlMaster: `ssh -T host true`"),
            ("mux forward", "candidate ControlMaster: forward"),
        ] {
            if let (Some(lo), Some(wan)) = (med.get(&format!("rig {key}")), med.get(&format!("rig-wan {key}"))) {
                rep.pair(what, *lo, *wan);
            }
        }
        let table = rep.table();
        println!("\n{table}");
        println!("{}", rep.trips(rtt));
        if let Ok(out) = std::env::var("OMHER_SSH_BENCH_OUT") {
            let trips: Vec<serde_json::Value> = rep.pairs.iter().map(|(w, lo, wan)| serde_json::json!({"what": w, "loopback_ms": lo, "delayed_ms": wan, "round_trips": (wan - lo) / rtt})).collect();
            let doc = serde_json::json!({"rtt_ms": rtt_ms, "measured_rtt_ms": rtt, "slow_kbps": rig.rate / 1000.0, "rows": rep.json(), "round_trips": trips});
            std::fs::write(out, serde_json::to_string_pretty(&doc).unwrap() + "\n").unwrap();
        }
    }
}
