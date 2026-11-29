//! A peer bot's localhost link, opened through a forward of one port over the person's own `ssh` (BOUNDARY rule 62).
//!
//! A bot on another computer (rule 31) answers with `http://localhost:5173/` for a server it started there; clicked
//! here, that address is this computer's. After the person's Open on the page's confirmation, the shell starts one
//! `ssh -N -L 127.0.0.1:<local>:127.0.0.1:<port>` to that computer ([`forward_args`]: the peer link's fixed options,
//! a few more that keep the forward its own connection, fixed argv, no shell), waits until `<local>` takes a
//! connection, checks once that something answers there, and opens the same link with `localhost:<local>` through the
//! system opener. omher itself sends nothing through the forward; the browser does.
//!
//! Which links apply ([`local_link`]), the argv, the rewrite, the cap and the lifetime are pure and unit tested. A
//! forward is reused for the same computer and port, stopped 30 minutes after the last click that used it (counting
//! connections through it would need omher to sit in the middle of them), by Stop in Settings › Remote machines, when
//! its computer is removed, and on quit and session end ([`Forwards::stop_all`]). At most [`MAX_FORWARDS`] run at once.
//!
//! The wait (12 s, polled every 50 ms with 100 ms connects) and the never-adopt-a-listener rule follow kasaterm's
//! browser forward (2rami/kasaterm, MIT; behaviour and numbers only). Its cap of 32 and its HTTP probe are not taken:
//! omher keeps 4, and has no HTTP client, so its check is one connection on which it writes nothing.

use std::ffi::{OsStr, OsString};
use std::io::{BufRead, BufReader, ErrorKind, Read};
use std::net::{Ipv4Addr, Ipv6Addr, SocketAddr, TcpListener, TcpStream};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use serde::Serialize;

use crate::peers::{Peer, SSH_OPTIONS};

/// The lowest port a link may name: below it are the system's own services, never a bot's dev server.
pub const MIN_PORT: u16 = 1024;
/// Options added to the peer link's own ([`SSH_OPTIONS`]): never ride on (or become) a shared master connection, whose
/// forward would outlive this `ssh`; no agent forwarding; no `LocalCommand` from the person's config.
pub const EXTRA_OPTIONS: [&str; 4] = ["ControlMaster=no", "ControlPath=none", "ForwardAgent=no", "PermitLocalCommand=no"];
/// How long the local end may take to accept a connection (ssh's own `ConnectTimeout=10` reports first).
pub const READY_WAIT: Duration = Duration::from_secs(12);
/// How long the one check connection waits to see the other end close it.
pub const PROBE_WAIT: Duration = Duration::from_millis(700);
/// A forward stops this long after the last click that used it.
pub const LIFETIME: Duration = Duration::from_secs(30 * 60);
/// A forward clicked within this is never stopped to make room for another.
pub const IN_USE: Duration = Duration::from_secs(60);
/// At most this many forwards at once.
pub const MAX_FORWARDS: usize = 4;
/// A failure's one line is at most this many characters.
pub const LINE_MAX: usize = 300;
/// How long a stopped `ssh` gets after `SIGTERM` before `SIGKILL`.
pub const STOP_GRACE: Duration = Duration::from_secs(1);
const TAIL_LINES: usize = 8;
const MAX_URL: usize = 8192;
const REAP_EVERY: Duration = Duration::from_secs(5);

// ---------------------------------------------------------------------------------------------
// Pure parts
// ---------------------------------------------------------------------------------------------

/// A link that applies: its scheme, the port on the other computer, and everything after the host and port.
#[derive(Debug, Clone, PartialEq)]
pub struct LocalLink {
    pub https: bool,
    pub port: u16,
    /// The path, query and fragment, as written (`/` when the link had none).
    pub rest: String,
}

/// `http(s)://localhost:<port>…`, `http(s)://127.0.0.1:<port>…` or `http(s)://[::1]:<port>…`, the port written out and
/// from [`MIN_PORT`] to 65535, with no user name or password: the address as the page's `new URL(...).href` writes it.
/// Anything else is not one (`localhost.evil.com`, `127.0.0.1.nip.io`, `http://localhost:80@evil/`, no port, a low
/// port, another scheme, an upper-case host): the shell does not guess.
pub fn local_link(url: &str) -> Option<LocalLink> {
    if url.len() > MAX_URL || url.chars().any(|c| c.is_whitespace() || c.is_control()) {
        return None;
    }
    let (https, rest) = match url.strip_prefix("https://") {
        Some(r) => (true, r),
        None => (false, url.strip_prefix("http://")?),
    };
    let end = rest.find(['/', '?', '#']).unwrap_or(rest.len());
    let (authority, tail) = rest.split_at(end);
    if authority.contains('@') || authority.contains('\\') {
        return None;
    }
    let (host, port) = match authority.strip_prefix("[::1]:") {
        Some(p) => ("[::1]", p),
        None => authority.rsplit_once(':')?,
    };
    if !matches!(host, "localhost" | "127.0.0.1" | "[::1]") {
        return None;
    }
    if port.is_empty() || port.len() > 5 || port.starts_with('0') || !port.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let port: u16 = port.parse().ok().filter(|p| *p >= MIN_PORT)?;
    let rest = if tail.starts_with('/') { tail.to_string() } else { format!("/{tail}") };
    Some(LocalLink { https, port, rest })
}

/// The link as it opens on this computer: `localhost:<local>` with the link's own scheme, path, query and fragment.
pub fn rewrite(link: &LocalLink, local: u16) -> String {
    format!("{}://localhost:{local}{}", if link.https { "https" } else { "http" }, link.rest)
}

/// The whole argv after `ssh`: fixed words, the numbers made here and the checked host and port. One local forward,
/// loopback at both ends, no remote command (`-N`), never `-R` or `-D`.
pub fn forward_args(host: &str, ssh_port: Option<u16>, local: u16, port: u16) -> Vec<String> {
    let mut a: Vec<String> = Vec::new();
    for o in SSH_OPTIONS.iter().chain(EXTRA_OPTIONS.iter()) {
        a.push("-o".into());
        a.push((*o).into());
    }
    a.push("-N".into());
    a.push("-T".into());
    a.push("-x".into());
    a.push("-L".into());
    a.push(format!("127.0.0.1:{local}:127.0.0.1:{port}"));
    if let Some(p) = ssh_port {
        a.push("-p".into());
        a.push(p.to_string());
    }
    a.push("--".into());
    a.push(host.into());
    a
}

/// Whether there is room for one more forward, from the time since each open one's last click.
#[derive(Debug, PartialEq)]
pub enum Room {
    Free,
    /// Stop this one (the oldest last click, older than [`IN_USE`]) first.
    Stop(usize),
    /// Every one was clicked within [`IN_USE`]: refuse.
    Full,
}

pub fn room(idle: &[Duration]) -> Room {
    if idle.len() < MAX_FORWARDS {
        return Room::Free;
    }
    match idle.iter().enumerate().filter(|(_, d)| **d >= IN_USE).max_by_key(|(_, d)| **d) {
        Some((i, _)) => Room::Stop(i),
        None => Room::Full,
    }
}

/// Whether a forward last clicked `idle` ago has run its time.
pub fn expired(idle: Duration) -> bool {
    idle >= LIFETIME
}

/// The one line a failure shows: the last line `ssh` wrote, secret-shaped text masked, on one line, at most
/// [`LINE_MAX`] characters; `fallback` when it wrote nothing.
pub fn failure_line(lines: &[String], fallback: &str) -> String {
    let last = lines.iter().rev().map(|l| l.trim()).find(|l| !l.is_empty()).unwrap_or(fallback);
    let clean: String = last.chars().map(|c| if c.is_control() { ' ' } else { c }).collect();
    let one = crate::tasks::mask_secrets(&clean).split_whitespace().collect::<Vec<_>>().join(" ");
    if one.chars().count() > LINE_MAX {
        one.chars().take(LINE_MAX - 1).chain(std::iter::once('…')).collect()
    } else {
        one
    }
}

fn free_v4(port: u16) -> bool {
    TcpListener::bind((Ipv4Addr::LOCALHOST, port)).is_ok()
}

/// Nothing holds `port` on `::1` (a computer without IPv6 has nothing there): `localhost` may resolve there first, and
/// a server of this computer's own on `[::1]:<port>` would take the browser's request.
fn free_v6(port: u16) -> bool {
    match TcpListener::bind((Ipv6Addr::LOCALHOST, port)) {
        Ok(_) => true,
        Err(e) => !matches!(e.kind(), ErrorKind::AddrInUse | ErrorKind::PermissionDenied),
    }
}

/// The link's own port when it is free here on both loopbacks, else one the system hands out that is. Never a port
/// something here already listens on: that could be another service of this computer's.
pub fn pick_local(want: u16) -> Result<u16, String> {
    if free_v4(want) && free_v6(want) {
        return Ok(want);
    }
    for _ in 0..8 {
        let p = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))
            .and_then(|l| l.local_addr())
            .map(|a| a.port())
            .map_err(|e| format!("no free port on this computer: {e}"))?;
        if free_v6(p) {
            return Ok(p);
        }
    }
    Err("no free port on this computer".into())
}

fn now_ms() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |d| d.as_millis() as u64)
}

// ---------------------------------------------------------------------------------------------
// The process
// ---------------------------------------------------------------------------------------------

/// The ONE place a process is started for forwards: `ssh` with the argv from [`forward_args`].
fn spawn_forward(program: &OsStr, args: &[String]) -> std::io::Result<Child> {
    crate::session_end::may_start().map_err(std::io::Error::other)?; // nothing new starts while omher is quitting
    let mut cmd = Command::new(program);
    cmd.args(args).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::piped());
    // its own process group, so a stop reaches what it started (a ProxyCommand from the person's config) too
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        cmd.process_group(0);
    }
    crate::bridge::no_console_window(&mut cmd);
    crate::appimage::host_env(&mut cmd);
    cmd.spawn()
}

/// Stop a forward's `ssh` and wait for it: its group gets `SIGTERM`, then `SIGKILL` after [`STOP_GRACE`].
fn stop_child(mut child: Child) {
    #[cfg(unix)]
    {
        let group = child.id() as libc::pid_t;
        // SAFETY: kill(2) on the group this module made for the child; no memory is touched
        unsafe { libc::kill(-group, libc::SIGTERM) };
        let until = Instant::now() + STOP_GRACE;
        while Instant::now() < until && !matches!(child.try_wait(), Ok(Some(_))) {
            thread::sleep(Duration::from_millis(20));
        }
        // SAFETY: as above; a group already gone answers ESRCH
        unsafe { libc::kill(-group, libc::SIGKILL) };
    }
    let _ = child.kill();
    let _ = child.wait();
}

fn push_tail(tail: &Mutex<Vec<String>>, line: String) {
    let mut t = tail.lock().unwrap();
    t.push(line);
    if t.len() > TAIL_LINES {
        t.remove(0);
    }
}

/// Wait until `<local>` takes a connection, then check once that something answers on the other end: one connection,
/// nothing written, at most [`PROBE_WAIT`]. `ssh` accepts the local connection first and closes it when the other
/// computer refuses the port.
fn wait_ready(child: &mut Child, local: u16, port: u16, tail: &Mutex<Vec<String>>) -> Result<(), String> {
    let addr = SocketAddr::from((Ipv4Addr::LOCALHOST, local));
    let deadline = Instant::now() + READY_WAIT;
    let lines = || {
        thread::sleep(Duration::from_millis(150)); // the reader's last lines
        tail.lock().unwrap().clone()
    };
    loop {
        if let Ok(Some(_)) = child.try_wait() {
            return Err(failure_line(&lines(), "ssh ended before the forward was up"));
        }
        if let Ok(mut stream) = TcpStream::connect_timeout(&addr, Duration::from_millis(100)) {
            let _ = stream.set_read_timeout(Some(PROBE_WAIT));
            let mut one = [0u8; 1];
            let closed = match stream.read(&mut one) {
                Ok(0) => true,
                Ok(_) => false,
                Err(e) => !matches!(e.kind(), ErrorKind::WouldBlock | ErrorKind::TimedOut),
            };
            drop(stream);
            if closed || matches!(child.try_wait(), Ok(Some(_))) {
                return Err(failure_line(&lines(), &format!("nothing answers on port {port} there")));
            }
            return Ok(());
        }
        if Instant::now() >= deadline {
            return Err(failure_line(&lines(), &format!("the forward did not come up within {} s", READY_WAIT.as_secs())));
        }
        thread::sleep(Duration::from_millis(50));
    }
}

// ---------------------------------------------------------------------------------------------
// Every open forward
// ---------------------------------------------------------------------------------------------

struct Forward {
    peer: String,
    port: u16,
    local: u16,
    child: Child,
    used: Instant,
    used_ms: u64,
    opened_ms: u64,
}

/// One open forward, for Settings › Remote machines.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct ForwardInfo {
    pub peer: String,
    /// The port on the other computer.
    pub port: u16,
    /// The port on this computer.
    pub local: u16,
    /// ms since the Unix epoch
    pub opened_at: u64,
    pub used_at: u64,
    /// When it stops unless clicked again.
    pub ends_at: u64,
}

pub struct Forwards {
    program: Mutex<OsString>,
    list: Mutex<Vec<Forward>>,
    /// One open at a time: two clicks on one link start one `ssh`.
    opening: Mutex<()>,
    /// Moved by every stop of more than one forward, so an open under way when its computer is removed, omher quits or
    /// the session ends is stopped instead of kept.
    epoch: AtomicU64,
    reaping: AtomicBool,
}

impl Default for Forwards {
    fn default() -> Self {
        Forwards { program: Mutex::new(OsString::from("ssh")), list: Mutex::new(Vec::new()), opening: Mutex::new(()), epoch: AtomicU64::new(0), reaping: AtomicBool::new(false) }
    }
}

impl Forwards {
    pub fn new() -> Arc<Forwards> {
        Arc::new(Forwards::default())
    }

    /// Open `url`, a link of `peer`'s bot, through a forward: an open one for that computer and port, else a new one.
    /// The address to open on this computer, or why not in one line.
    pub fn open(self: &Arc<Self>, peer: &Peer, url: &str) -> Result<String, String> {
        let link = local_link(url).ok_or("not a localhost link with a port from 1024 to 65535")?;
        if !peer.valid() {
            return Err("not a host omher can use".into());
        }
        let _one = self.opening.lock().unwrap_or_else(|e| e.into_inner());
        let epoch = self.epoch.load(Ordering::SeqCst);
        let now = Instant::now();
        self.reap(now);
        let victim = {
            let mut list = self.list.lock().unwrap();
            if let Some(f) = list.iter_mut().find(|f| f.peer == peer.id && f.port == link.port) {
                f.used = now;
                f.used_ms = now_ms();
                return Ok(rewrite(&link, f.local));
            }
            let idle: Vec<Duration> = list.iter().map(|f| now.saturating_duration_since(f.used)).collect();
            match room(&idle) {
                Room::Free => None,
                Room::Stop(i) => Some(list.remove(i)),
                Room::Full => {
                    return Err(format!(
                        "{MAX_FORWARDS} forwards are open and each was used in the last minute; stop one in Settings › Remote machines"
                    ))
                }
            }
        };
        if let Some(v) = victim {
            stop_child(v.child);
        }
        let local = pick_local(link.port)?;
        let program = self.program.lock().unwrap().clone();
        let mut child = spawn_forward(&program, &forward_args(&peer.host, peer.port, local, link.port)).map_err(|e| {
            if e.kind() == ErrorKind::NotFound {
                "ssh is not on this computer".to_string()
            } else {
                format!("could not start ssh: {e}")
            }
        })?;
        let tail: Arc<Mutex<Vec<String>>> = Arc::new(Mutex::new(Vec::new()));
        if let Some(err) = child.stderr.take() {
            let t = Arc::clone(&tail);
            // drained for the forward's whole life: a full pipe would stall ssh
            thread::spawn(move || {
                for line in BufReader::new(err).lines().map_while(Result::ok) {
                    push_tail(&t, line);
                }
            });
        }
        if let Err(line) = wait_ready(&mut child, local, link.port, &tail) {
            stop_child(child);
            return Err(line);
        }
        {
            let mut list = self.list.lock().unwrap();
            if self.epoch.load(Ordering::SeqCst) == epoch && crate::session_end::may_start().is_ok() {
                let ms = now_ms();
                list.push(Forward { peer: peer.id.clone(), port: link.port, local, child, used: Instant::now(), used_ms: ms, opened_ms: ms });
            } else {
                drop(list);
                stop_child(child);
                return Err("stopped while it was opening".into());
            }
        }
        self.keep_reaping();
        Ok(rewrite(&link, local))
    }

    /// Stop what ran its time or whose `ssh` ended by itself.
    pub fn reap(&self, now: Instant) {
        let gone: Vec<Forward> = {
            let mut list = self.list.lock().unwrap();
            let mut keep = Vec::new();
            let mut gone = Vec::new();
            for mut f in list.drain(..) {
                if expired(now.saturating_duration_since(f.used)) || matches!(f.child.try_wait(), Ok(Some(_))) {
                    gone.push(f);
                } else {
                    keep.push(f);
                }
            }
            *list = keep;
            gone
        };
        for f in gone {
            stop_child(f.child);
        }
    }

    /// While any forward is open, a reap every few seconds: the lifetime ends a forward nobody clicks again.
    fn keep_reaping(self: &Arc<Self>) {
        if self.reaping.swap(true, Ordering::SeqCst) {
            return;
        }
        let me = Arc::clone(self);
        thread::spawn(move || loop {
            thread::sleep(REAP_EVERY);
            me.reap(Instant::now());
            let list = me.list.lock().unwrap();
            if list.is_empty() {
                // under the list's lock: an open that adds one after this starts a new reaper
                me.reaping.store(false, Ordering::SeqCst);
                return;
            }
        });
    }

    pub fn list(&self) -> Vec<ForwardInfo> {
        self.reap(Instant::now());
        self.list
            .lock()
            .unwrap()
            .iter()
            .map(|f| ForwardInfo { peer: f.peer.clone(), port: f.port, local: f.local, opened_at: f.opened_ms, used_at: f.used_ms, ends_at: f.used_ms + LIFETIME.as_millis() as u64 })
            .collect()
    }

    /// Settings' Stop. Whether one was open.
    pub fn stop(&self, peer: &str, port: u16) -> bool {
        let f = {
            let mut list = self.list.lock().unwrap();
            list.iter().position(|f| f.peer == peer && f.port == port).map(|i| list.remove(i))
        };
        f.map(|f| stop_child(f.child)).is_some()
    }

    /// The computer was removed: every forward to it stops, and one opening now is not kept.
    pub fn peer_gone(&self, peer: &str) {
        let gone: Vec<Forward> = {
            let mut list = self.list.lock().unwrap();
            self.epoch.fetch_add(1, Ordering::SeqCst);
            let (gone, keep): (Vec<Forward>, Vec<Forward>) = list.drain(..).partition(|f| f.peer == peer);
            *list = keep;
            gone
        };
        for f in gone {
            stop_child(f.child);
        }
    }

    /// Quit, session end, a switch to a server: every forward stops, and one opening now is not kept.
    pub fn stop_all(&self) {
        let gone: Vec<Forward> = {
            let mut list = self.list.lock().unwrap();
            self.epoch.fetch_add(1, Ordering::SeqCst);
            list.drain(..).collect()
        };
        for f in gone {
            stop_child(f.child);
        }
    }

    #[cfg(test)]
    fn set_program(&self, p: &std::path::Path) {
        *self.program.lock().unwrap() = p.as_os_str().to_owned();
    }

    #[cfg(test)]
    fn pids(&self) -> Vec<u32> {
        self.list.lock().unwrap().iter().map(|f| f.child.id()).collect()
    }

    /// Make every open forward's last click `by` older.
    #[cfg(test)]
    fn age(&self, by: Duration) {
        for f in self.list.lock().unwrap().iter_mut() {
            f.used = f.used.checked_sub(by).unwrap_or(f.used);
        }
    }
}

// ---------------------------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;

    fn s(v: &[&str]) -> Vec<String> {
        v.iter().map(|x| x.to_string()).collect()
    }

    #[test]
    fn only_a_loopback_link_with_a_high_port_applies() {
        let l = local_link("http://localhost:5173/").unwrap();
        assert_eq!(l, LocalLink { https: false, port: 5173, rest: "/".into() });
        assert_eq!(local_link("https://127.0.0.1:8000/docs?x=1#top").unwrap(), LocalLink { https: true, port: 8000, rest: "/docs?x=1#top".into() });
        assert_eq!(local_link("http://[::1]:3000/a").unwrap().port, 3000);
        assert_eq!(local_link("http://localhost:65535/").unwrap().port, 65535);
        assert_eq!(local_link("http://localhost:1024/").unwrap().port, 1024);
        assert_eq!(local_link("http://localhost:5173?q=1").unwrap().rest, "/?q=1");
        for bad in [
            "http://localhost.evil.com:5173/",
            "http://127.0.0.1.nip.io:5173/",
            "http://localhost:80@evil/",
            "http://localhost:5173@evil.com/",
            "http://user:pw@localhost:5173/",
            "http://evil.com/?http://localhost:5173/",
            "http://localhost/",
            "http://localhost:/",
            "http://localhost:80/",
            "http://localhost:1023/",
            "http://localhost:65536/",
            "http://localhost:05173/",
            "http://localhost:51a3/",
            "ftp://localhost:5173/",
            "ws://localhost:5173/",
            "file://localhost:5173/etc/passwd",
            "javascript://localhost:5173/",
            "HTTP://localhost:5173/",
            "http://LOCALHOST:5173/",
            "http://localhost.:5173/",
            "http://0.0.0.0:5173/",
            "http://127.0.0.2:5173/",
            "http://[::2]:5173/",
            "http://192.168.1.4:5173/",
            "http://localhost\\@evil:5173/",
            "http://localhost:5173/ x",
            "http://localhost:5173/\n",
            "",
        ] {
            assert_eq!(local_link(bad), None, "{bad}");
        }
        assert_eq!(local_link(&format!("http://localhost:5173/{}", "a".repeat(MAX_URL))), None);
    }

    #[test]
    fn the_rewrite_keeps_scheme_path_query_and_fragment() {
        let l = local_link("https://127.0.0.1:8000/docs/a%20b?x=1&y=2#frag").unwrap();
        assert_eq!(rewrite(&l, 8000), "https://localhost:8000/docs/a%20b?x=1&y=2#frag");
        assert_eq!(rewrite(&l, 49152), "https://localhost:49152/docs/a%20b?x=1&y=2#frag");
        assert_eq!(rewrite(&local_link("http://[::1]:3000").unwrap(), 3000), "http://localhost:3000/");
        assert_eq!(rewrite(&local_link("http://localhost:3000#x").unwrap(), 3001), "http://localhost:3001/#x");
    }

    #[test]
    fn the_argv_is_one_loopback_local_forward_and_nothing_else() {
        let a = forward_args("demo@mini", Some(2222), 5173, 5173);
        assert_eq!(
            a,
            s(&[
                "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=5",
                "-o", "ServerAliveCountMax=3", "-o", "ControlMaster=no", "-o", "ControlPath=none", "-o", "ForwardAgent=no",
                "-o", "PermitLocalCommand=no", "-N", "-T", "-x", "-L", "127.0.0.1:5173:127.0.0.1:5173", "-p", "2222", "--", "demo@mini",
            ])
        );
        let b = forward_args("mini", None, 49152, 8000);
        assert_eq!(&b[b.len() - 4..], &s(&["-L", "127.0.0.1:49152:127.0.0.1:8000", "--", "mini"])[..]);
        for w in ["-R", "-D", "-f", "-g", "-W", "-w", "sh", "-c"] {
            assert!(!a.iter().any(|x| x == w), "{w}");
        }
        // the host is the last word, after `--`, and no remote command follows
        assert_eq!(a[a.len() - 2], "--");
    }

    #[test]
    fn room_stops_the_oldest_idle_one_and_never_one_used_this_minute() {
        let m = |n: u64| Duration::from_secs(n);
        assert_eq!(room(&[]), Room::Free);
        assert_eq!(room(&[m(5), m(500), m(9)]), Room::Free);
        assert_eq!(room(&[m(5), m(500), m(900), m(61)]), Room::Stop(2));
        assert_eq!(room(&[m(60), m(1), m(2), m(3)]), Room::Stop(0));
        assert_eq!(room(&[m(59), m(1), m(2), m(3)]), Room::Full);
        assert_eq!(room(&[m(10), m(20), m(30), m(40), m(50)]), Room::Full);
    }

    #[test]
    fn a_forward_runs_thirty_minutes_after_its_last_click() {
        assert!(!expired(Duration::ZERO));
        assert!(!expired(LIFETIME - Duration::from_secs(1)));
        assert!(expired(LIFETIME));
        assert_eq!(LIFETIME, Duration::from_secs(1800));
    }

    #[test]
    fn a_failure_is_ssh_own_last_line_masked_and_clipped() {
        let lines = s(&["", "channel 2: open failed: connect failed: Connection refused", "  "]);
        assert_eq!(failure_line(&lines, "x"), "channel 2: open failed: connect failed: Connection refused");
        assert_eq!(failure_line(&[], "nothing answers"), "nothing answers");
        let secret = failure_line(&s(&["auth failed token=ghp_abcdefghijklmnopqrstuvwxyz0123456789\u{1b}[0m"]), "x");
        assert!(!secret.contains("ghp_abcdefghijklmnopqrstuvwxyz0123456789"), "{secret}");
        assert!(!secret.contains('\u{1b}'));
        let long = failure_line(&[("é".repeat(400))], "x");
        assert_eq!(long.chars().count(), LINE_MAX);
        assert!(long.ends_with('…'));
    }

    #[test]
    fn a_port_something_here_listens_on_is_never_used() {
        let held = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
        let p = held.local_addr().unwrap().port();
        let got = pick_local(p).unwrap();
        assert_ne!(got, p);
        assert!(free_v4(got));
        drop(held);
        // the same number when it is free
        assert_eq!(pick_local(p).unwrap(), p);
        // a server of this computer's own on [::1] only holds the number too
        if let Ok(v6) = TcpListener::bind((Ipv6Addr::LOCALHOST, 0)) {
            let q = v6.local_addr().unwrap().port();
            if free_v4(q) {
                assert_ne!(pick_local(q).unwrap(), q);
            }
        }
    }

    // ---- a forward against a stand-in `ssh` --------------------------------------------------------------------

    /// A stand-in for `ssh`: it writes its pid and argv next to itself, says what ssh says for a refused key or port,
    /// and then becomes `sleep` (same pid). The test plays ssh's listening end: it binds the `-L` port it wrote.
    #[cfg(unix)]
    const FAKE: &str = r#"#!/bin/sh
out="$0.$$"
{ echo "$$"; for a in "$@"; do echo "$a"; done; } > "$out.tmp" && mv "$out.tmp" "$out.args"
case "$*" in *denied*) echo "demo@denied: Permission denied (publickey)." >&2; exit 255;; esac
case "$*" in *:127.0.0.1:4999*) echo "channel 2: open failed: connect failed: Connection refused" >&2;; esac
exec sleep 60
"#;

    #[cfg(unix)]
    fn fake_ssh(name: &str) -> (std::path::PathBuf, std::path::PathBuf) {
        use std::os::unix::fs::PermissionsExt;
        let dir = std::env::temp_dir().join(format!("omher-fwd-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let prog = dir.join("ssh");
        std::fs::write(&prog, FAKE).unwrap();
        std::fs::set_permissions(&prog, std::fs::Permissions::from_mode(0o755)).unwrap();
        // ssh's listening end: bind each `-L` the stand-in was started with; port 4999 there is refused (closed at once)
        let d = dir.clone();
        thread::spawn(move || {
            let mut seen = std::collections::HashSet::new();
            loop {
                for e in std::fs::read_dir(&d).into_iter().flatten().flatten() {
                    let p = e.path();
                    if p.extension().is_some_and(|x| x == "args") && seen.insert(p.clone()) {
                        let text = std::fs::read_to_string(&p).unwrap_or_default();
                        let lines: Vec<&str> = text.lines().collect();
                        let Some(i) = lines.iter().position(|l| *l == "-L") else { continue };
                        let spec: Vec<&str> = lines[i + 1].split(':').collect();
                        let (local, remote): (u16, u16) = (spec[1].parse().unwrap(), spec[3].parse().unwrap());
                        if let Ok(l) = TcpListener::bind((Ipv4Addr::LOCALHOST, local)) {
                            thread::spawn(move || {
                                let mut keep = Vec::new();
                                for c in l.incoming().flatten() {
                                    if remote != 4999 {
                                        keep.push(c);
                                    }
                                }
                            });
                        }
                    }
                }
                thread::sleep(Duration::from_millis(20));
            }
        });
        (dir, prog)
    }

    #[cfg(unix)]
    fn alive(pid: u32) -> bool {
        // SAFETY: signal 0 only checks the pid
        unsafe { libc::kill(pid as libc::pid_t, 0) == 0 }
    }

    #[cfg(unix)]
    fn pids_in(dir: &std::path::Path) -> Vec<u32> {
        std::fs::read_dir(dir)
            .unwrap()
            .flatten()
            .filter(|e| e.path().extension().is_some_and(|x| x == "args"))
            .filter_map(|e| std::fs::read_to_string(e.path()).ok()?.lines().next()?.parse().ok())
            .collect()
    }

    #[cfg(unix)]
    fn peer(id: &str, host: &str) -> Peer {
        Peer { id: id.into(), label: "Mac mini".into(), host: host.into(), port: None }
    }

    #[cfg(unix)]
    fn free_port() -> u16 {
        TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap().local_addr().unwrap().port()
    }

    #[cfg(unix)]
    #[test]
    fn a_forward_opens_is_reused_and_stops_on_stop_and_at_its_lifetime() {
        let (dir, prog) = fake_ssh("stop");
        let f = Forwards::new();
        f.set_program(&prog);
        let mini = peer("mini", "demo@mini");
        let port = free_port();
        let url = f.open(&mini, &format!("http://localhost:{port}/app?x=1#y")).unwrap();
        assert_eq!(url, format!("http://localhost:{port}/app?x=1#y"));
        let pid = f.pids()[0];
        assert!(alive(pid));
        // the argv it ran with is the fixed one
        let args = std::fs::read_to_string(dir.join(format!("ssh.{pid}.args"))).unwrap();
        assert_eq!(args.lines().skip(1).map(String::from).collect::<Vec<_>>(), forward_args("demo@mini", None, port, port));
        // a second click reuses it: no new ssh
        assert_eq!(f.open(&mini, &format!("http://127.0.0.1:{port}/other")).unwrap(), format!("http://localhost:{port}/other"));
        assert_eq!(f.pids(), vec![pid]);
        assert_eq!(f.list().len(), 1);
        // Stop
        assert!(f.stop("mini", port));
        assert!(!alive(pid));
        assert!(f.list().is_empty());
        // the lifetime: 30 minutes after the last click it is stopped by the next reap
        let url = f.open(&mini, &format!("http://localhost:{port}/")).unwrap();
        assert!(url.starts_with("http://localhost:"));
        let pid = f.pids()[0];
        f.reap(Instant::now());
        assert!(alive(pid));
        f.age(LIFETIME);
        f.reap(Instant::now());
        assert!(!alive(pid));
        assert!(f.list().is_empty());
        let _ = std::fs::remove_dir_all(dir);
    }

    #[cfg(unix)]
    #[test]
    fn a_refused_port_or_key_opens_nothing_and_leaves_nothing_running() {
        let (dir, prog) = fake_ssh("fail");
        let f = Forwards::new();
        f.set_program(&prog);
        let err = f.open(&peer("mini", "demo@mini"), "http://localhost:4999/").unwrap_err();
        assert_eq!(err, "channel 2: open failed: connect failed: Connection refused");
        let err = f.open(&peer("box", "demo@denied"), &format!("http://localhost:{}/", free_port())).unwrap_err();
        assert_eq!(err, "demo@denied: Permission denied (publickey).");
        assert!(f.list().is_empty());
        let pids = pids_in(&dir);
        assert_eq!(pids.len(), 2);
        for p in pids {
            assert!(!alive(p), "{p}");
        }
        let _ = std::fs::remove_dir_all(dir);
    }

    #[cfg(unix)]
    #[test]
    fn the_fifth_stops_the_oldest_idle_one_and_is_refused_while_all_are_in_use() {
        let (dir, prog) = fake_ssh("cap");
        let f = Forwards::new();
        f.set_program(&prog);
        let mini = peer("mini", "demo@mini");
        let ports: Vec<u16> = (0..5).map(|_| free_port()).collect();
        for p in &ports[..4] {
            f.open(&mini, &format!("http://localhost:{p}/")).unwrap();
        }
        let first = f.pids()[0];
        let err = f.open(&mini, &format!("http://localhost:{}/", ports[4])).unwrap_err();
        assert!(err.starts_with("4 forwards are open"), "{err}");
        assert_eq!(f.list().len(), 4);
        f.age(IN_USE);
        f.open(&mini, &format!("http://localhost:{}/", ports[4])).unwrap();
        assert_eq!(f.list().len(), 4);
        assert!(!alive(first));
        f.stop_all();
        let _ = std::fs::remove_dir_all(dir);
    }

    /// Removing the computer and quitting go through `Peers` (what Settings' Remove and the quit call); the session
    /// end's `arm` calls the same `stop_all` (pinned in tests/test_omher_boundary.py).
    #[cfg(unix)]
    #[test]
    fn removing_the_computer_quitting_and_the_session_end_stop_every_forward() {
        let (dir, prog) = fake_ssh("exit");
        let home = dir.join("home");
        std::fs::create_dir_all(&home).unwrap();
        let mini = peer("mini", "demo@mini");
        let other = peer("box", "demo@box");
        crate::peers::write_peers(&home, &[mini.clone(), other.clone()]).unwrap();
        let peers = crate::peers::Peers::new(home);
        peers.forwards.set_program(&prog);
        let (a, b) = (free_port(), free_port());
        peers.forward_open("mini", &format!("http://localhost:{a}/")).unwrap();
        peers.forward_open("box", &format!("http://localhost:{b}/")).unwrap();
        assert!(peers.forward_open("nobody", &format!("http://localhost:{a}/")).is_err());
        let pids = peers.forwards.pids();
        assert_eq!(pids.len(), 2);
        // Remove: only that computer's forward stops
        peers.remove("mini").unwrap();
        assert!(!alive(pids[0]));
        assert!(alive(pids[1]));
        assert_eq!(peers.forwards.list().iter().map(|i| i.peer.as_str()).collect::<Vec<_>>(), vec!["box"]);
        // quit (quit_cleanup calls Peers::stop_all)
        peers.stop_all();
        assert!(!alive(pids[1]));
        assert!(peers.forwards.list().is_empty());
        // session end: Forwards::stop_all on its own
        peers.forward_open("box", &format!("http://localhost:{b}/")).unwrap();
        let pid = peers.forwards.pids()[0];
        peers.forwards.stop_all();
        assert!(!alive(pid));
        let _ = std::fs::remove_dir_all(dir);
    }
}
