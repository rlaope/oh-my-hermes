//! Which TCP ports the processes of a TERMINALS row's terminal listen on, and stopping the one process that holds one
//! (BOUNDARY rule 61). Ideas from 2rami/kasaterm (MIT): one listing of every listening socket shared by all rows, kept
//! to each row's own processes, read again soon after its processes change because a server opens its port a moment
//! after it starts; `SIGTERM` (Windows: `TerminateProcess`) for a stop, never `SIGKILL`. Code written fresh.
//!
//! - **Reading.** One fixed argv of the system's own tool lists the listening TCP sockets with their pids:
//!   `lsof -nP -iTCP -sTCP:LISTEN -F pcn` on macOS and Linux, `ss -ltnpH` on Linux without `lsof`, `netstat -ano` on
//!   Windows. The tool is found once by an absolute path in fixed system folders ([`pick_tool`]), started with nothing
//!   on stdin, in its own process group, stopped with all it started after [`RUN_TIMEOUT`], its output read up to
//!   [`OUT_MAX`] (a line cut at that end is dropped). One run at a time for the whole app; the answer is shared by
//!   every row. It runs when the processes of the asked terminals changed or a stop was asked, and [`AGAIN`] after
//!   that; while they stay the same it runs again only every [`REREAD`] (a program that closes its listener and runs
//!   on changes no process, and its chip must not stay).
//! - **Keeping.** A socket is kept only when its pid is in an asked terminal's process tree ([`crate::fg::session_tree`])
//!   and is not an agent CLI's own ([`crate::fg::agent_port`]: the agent, or a node/python helper it started directly,
//!   such as an MCP server; a shell it started and a dev server under that shell stay); everything else is dropped as
//!   it is parsed. Of a kept one only the port, whether other computers can reach it,
//!   and the executable's base name ([`NAME_MAX`] characters) leave the shell; the pid stays here.
//! - **Stopping.** On the person's confirm the page names the row, the port and the program; the tree is walked and
//!   the tool run again, and only the one process that is in that tree, holds that port now and has that name gets
//!   `SIGTERM` (Windows: `TerminateProcess`, on a handle whose creation time is the one just read). A remembered pid is
//!   never signalled, no process group is, and nothing is retried.
use std::collections::HashSet;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::{Mutex, OnceLock, PoisonError};
use std::time::{Duration, Instant};

use serde::Serialize;

/// How long one run of the tool may take before it is stopped (kasaterm measured `lsof` at about 0.4 s).
pub const RUN_TIMEOUT: Duration = Duration::from_secs(3);
/// The tool's output is read up to this size; a line cut at that end is dropped.
pub const OUT_MAX: u64 = 1024 * 1024;
/// After the processes of the asked terminals change, the tool runs at once and again this long after the change
/// (kasaterm's 2 s for a port that opens late, and its 10 s slow look), then not again until they change.
pub const AGAIN: [Duration; 2] = [Duration::from_secs(2), Duration::from_secs(10)];
/// While the processes stay the same the tool still runs this long after its last run: a listener closed by a process
/// that runs on (`:5427` after its server stopped) leaves no chip behind for longer than this.
pub const REREAD: Duration = Duration::from_secs(20);
/// Characters of a program's name kept.
pub const NAME_MAX: usize = 64;
/// The first port of the dynamic (ephemeral) range (IANA, and macOS's and Windows' default): a port at or above it bound
/// to loopback only is a program's own inner port (an agent CLI's callback or IPC listener, `61138`), not a server
/// the person started, and is not shown. One other computers can reach is shown wherever it is.
pub const EPHEMERAL_MIN: u16 = 49152;
/// Rows one ask may name.
const ASKS_MAX: usize = 64;

// ---- the tools' output ---------------------------------------------------------------------------------------------

/// One listening socket as a tool printed it.
#[derive(Debug, Clone, PartialEq)]
pub struct Sock {
    pub pid: u32,
    pub port: u16,
    /// Other computers can reach it: bound to all interfaces or to an address that is not loopback.
    pub wide: bool,
    /// The program's name as the tool gave it (`lsof`'s command, `ss`'s process name); `netstat` gives none.
    pub name: Option<String>,
}

/// The whole lines of `out` (a last line with no line end was cut by [`OUT_MAX`] or a stopped run: dropped), each
/// without a `\r`, empty ones left out.
fn whole_lines(out: &[u8]) -> impl Iterator<Item = &[u8]> {
    let end = out.iter().rposition(|b| *b == b'\n').map_or(0, |i| i + 1);
    out[..end].split(|b| *b == b'\n').map(|l| l.strip_suffix(b"\r").unwrap_or(l)).filter(|l| !l.is_empty())
}

/// Whether a listening address's host part (`*`, `0.0.0.0`, `[::]`, `127.0.0.1`, `[::1]`, `127.0.0.53%lo`,
/// `[::ffff:127.0.0.1]`, `192.168.1.5`) can be reached from other computers: every host but loopback.
pub fn reachable(host: &str) -> bool {
    let h = host.trim_start_matches('[').trim_end_matches(']');
    let h = h.split('%').next().unwrap_or(h);
    let h = h.strip_prefix("::ffff:").unwrap_or(h);
    !(h.starts_with("127.") || h == "::1" || h.eq_ignore_ascii_case("localhost"))
}

/// The port and reachability of a listening address `host:port`; `None` for anything else (a connection's
/// `a->b`, a service name where a number belongs, port 0).
pub fn address(addr: &str) -> Option<(u16, bool)> {
    if addr.contains("->") {
        return None;
    }
    let (host, port) = addr.rsplit_once(':')?;
    if host.is_empty() || port.is_empty() || !port.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let port: u16 = port.parse().ok().filter(|p| *p > 0)?;
    Some((port, reachable(host)))
}

/// A program's name as shown: the base name of what was given, no control characters, at most [`NAME_MAX`]
/// characters; `None` when nothing is left.
pub fn clean_name(s: &str) -> Option<String> {
    let base = s.rsplit(['/', '\\']).next().unwrap_or(s);
    let name: String = base.chars().filter(|c| !c.is_control()).take(NAME_MAX).collect();
    let name = name.trim().to_string();
    (!name.is_empty()).then_some(name)
}

/// `lsof -F pcn`: a `p<pid>` line opens a process, `c<command>` names it, each `n<address>` is one of its sockets
/// (`f<fd>` and any other field are passed over).
pub fn parse_lsof(out: &[u8]) -> Vec<Sock> {
    let mut socks = Vec::new();
    let (mut pid, mut name): (u32, Option<String>) = (0, None);
    for line in whole_lines(out) {
        let (tag, val) = (line[0], String::from_utf8_lossy(&line[1..]));
        match tag {
            b'p' => {
                pid = val.parse().unwrap_or(0);
                name = None;
            }
            b'c' => name = clean_name(&val),
            b'n' if pid > 1 => {
                if let Some((port, wide)) = address(&val) {
                    socks.push(Sock { pid, port, wide, name: name.clone() });
                }
            }
            _ => {}
        }
    }
    socks
}

/// `ss -ltnpH`: `LISTEN <recv-q> <send-q> <local> <peer> users:(("name",pid=N,fd=M),...)`, one socket per line and
/// every process that holds it in its `users:` part ([`ss_user`]). A line with no `users:` (another user's socket) is
/// passed over.
pub fn parse_ss(out: &[u8]) -> Vec<Sock> {
    let mut socks = Vec::new();
    for line in whole_lines(out) {
        let text = String::from_utf8_lossy(line);
        let f: Vec<&str> = text.split_whitespace().collect();
        if f.len() < 6 || f[0] != "LISTEN" {
            continue;
        }
        let Some((port, wide)) = address(f[3]) else { continue };
        let Some(at) = text.find("users:((").map(|a| a + "users:((".len()) else { continue };
        let Some(end) = text.rfind("))").filter(|e| *e >= at) else { continue };
        for entry in text[at..end].split("),(") {
            if let Some((name, pid)) = ss_user(entry) {
                if pid > 1 {
                    socks.push(Sock { pid, port, wide, name });
                }
            }
        }
    }
    socks
}

/// One holder in `ss`'s `users:` part, `"name",pid=N,fd=M`: its pid is the one of the last `",pid=N,fd=M` that ends
/// the entry, so a program whose name holds `",pid=` or `,fd=` (`ss` prints a name as it is) cannot put another pid in
/// its place; anything else in that shape is no holder.
fn ss_user(entry: &str) -> Option<(Option<String>, u32)> {
    let digits = |s: &str| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit());
    let (head, fd) = entry.strip_prefix('"')?.rsplit_once(",fd=")?;
    let (name, pid) = head.rsplit_once("\",pid=")?;
    if !digits(fd) || !digits(pid) {
        return None;
    }
    Some((clean_name(name), pid.parse().ok()?))
}

/// `netstat -ano`: `TCP <local> <foreign> <state> <pid>`. A listening socket has no remote end (`0.0.0.0:0`,
/// `[::]:0`), which is read instead of the state word (Windows translates it). UDP lines, connections, a `BOUND`
/// socket and the headings are passed over.
pub fn parse_netstat(out: &[u8]) -> Vec<Sock> {
    let mut socks = Vec::new();
    for line in whole_lines(out) {
        let text = String::from_utf8_lossy(line);
        let f: Vec<&str> = text.split_whitespace().collect();
        if f.len() != 5 || !f[0].eq_ignore_ascii_case("TCP") || !matches!(f[2], "0.0.0.0:0" | "[::]:0") || f[3].eq_ignore_ascii_case("BOUND") {
            continue;
        }
        let (Some((port, wide)), Ok(pid)) = (address(f[1]), f[4].parse::<u32>()) else { continue };
        if pid > 1 {
            socks.push(Sock { pid, port, wide, name: None });
        }
    }
    socks
}

// ---- the tool ------------------------------------------------------------------------------------------------------

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Kind {
    Lsof,
    Ss,
    Netstat,
}

impl Kind {
    /// The fixed arguments: nothing in them comes from the page or the terminal.
    fn args(self) -> &'static [&'static str] {
        match self {
            Kind::Lsof => &["-nP", "-iTCP", "-sTCP:LISTEN", "-F", "pcn"],
            Kind::Ss => &["-ltnpH"],
            Kind::Netstat => &["-ano"],
        }
    }

    fn parse(self, out: &[u8]) -> Vec<Sock> {
        match self {
            Kind::Lsof => parse_lsof(out),
            Kind::Ss => parse_ss(out),
            Kind::Netstat => parse_netstat(out),
        }
    }
}

/// Where `lsof` and `ss` are looked for, in this order: the system's own folders only, never PATH.
const LSOF: [&str; 4] = ["/usr/sbin/lsof", "/usr/bin/lsof", "/sbin/lsof", "/bin/lsof"];
const SS: [&str; 4] = ["/usr/sbin/ss", "/usr/bin/ss", "/sbin/ss", "/bin/ss"];

/// The tool for operating system `os` (`std::env::consts::OS`), by `is_file`: `lsof` on macOS and Linux, on Linux
/// `ss` when there is no `lsof`, and Windows' own `System32\netstat.exe` under `system_root` (`SystemRoot` when it is
/// a drive's absolute path, else `C:\Windows`). `None` on any other system or when the tool is not there.
pub fn pick_tool(os: &str, is_file: &dyn Fn(&Path) -> bool, system_root: Option<&str>) -> Option<(Kind, PathBuf)> {
    let first = |list: &[&str]| list.iter().map(PathBuf::from).find(|p| is_file(p));
    match os {
        "macos" => first(&LSOF).map(|p| (Kind::Lsof, p)),
        "linux" => first(&LSOF).map(|p| (Kind::Lsof, p)).or_else(|| first(&SS).map(|p| (Kind::Ss, p))),
        "windows" => {
            let drive = |r: &&str| r.len() >= 3 && r.as_bytes()[0].is_ascii_alphabetic() && r.as_bytes()[1..3] == *b":\\" && !r.contains("..");
            let root = system_root.filter(drive).unwrap_or("C:\\Windows").trim_end_matches('\\');
            let p = PathBuf::from(format!("{root}\\System32\\netstat.exe"));
            is_file(&p).then_some((Kind::Netstat, p))
        }
        _ => None,
    }
}

/// The tool, found once.
fn tool() -> Option<&'static (Kind, PathBuf)> {
    static TOOL: OnceLock<Option<(Kind, PathBuf)>> = OnceLock::new();
    TOOL.get_or_init(|| pick_tool(std::env::consts::OS, &|p| p.is_file(), std::env::var("SystemRoot").ok().as_deref())).as_ref()
}

/// Run `path` with `args` once and return its output, its first [`OUT_MAX`] bytes (the rest is read and dropped);
/// `None` for any failure. Nothing on stdin, stderr dropped, its own process group (a Job Object on Windows:
/// `ProcessTree`). Its output is read on a thread of its own and taken through a channel, so nothing here waits on the
/// pipe itself: past [`RUN_TIMEOUT`], or when it ended but something it started still holds its output open, everything
/// it started is stopped and the ask goes on without its output (the tool's own end is collected after the stop). `lsof` ends with 1 when
/// it found no socket, which is an answer, not a failure.
fn run(path: &Path, args: &[&str], lsof: bool) -> Option<Vec<u8>> {
    crate::session_end::may_start().ok()?; // nothing new starts while omher is quitting (session_end.rs)
    let mut cmd = Command::new(path);
    cmd.args(args).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null());
    crate::bridge::no_console_window(&mut cmd);
    crate::appimage::host_env(&mut cmd);
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        cmd.process_group(0); // its own group, so a stop reaches what it started too
    }
    let mut child = cmd.spawn().ok()?;
    let tree = crate::sessions::ProcessTree::adopt(&child);
    let stop = |child: &mut std::process::Child| {
        if let Some(t) = &tree {
            t.kill();
        }
        let _ = child.kill();
        let _ = child.wait();
    };
    let so = child.stdout.take();
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let mut b = Vec::new();
        if let Some(mut so) = so {
            let _ = Read::by_ref(&mut so).take(OUT_MAX).read_to_end(&mut b);
            // the rest is read and dropped, so a tool with more to say ends as it would (not on a closed pipe) and
            // what was kept is parsed, its cut last line left out
            let _ = std::io::copy(&mut so, &mut std::io::sink());
        }
        let _ = tx.send(b);
    });
    let start = Instant::now();
    let ok = loop {
        match child.try_wait() {
            Ok(Some(st)) => break st.success() || (lsof && st.code() == Some(1)),
            Ok(None) if start.elapsed() >= RUN_TIMEOUT => {
                stop(&mut child);
                return None;
            }
            Ok(None) => std::thread::sleep(Duration::from_millis(20)),
            Err(_) => {
                stop(&mut child);
                return None;
            }
        }
    };
    let left = RUN_TIMEOUT.saturating_sub(start.elapsed()).max(Duration::from_millis(200));
    let Ok(out) = rx.recv_timeout(left) else {
        stop(&mut child);
        return None;
    };
    ok.then_some(out)
}

/// Every listening socket now, by the tool; `None` when there is no tool or its run failed.
fn read_now() -> Option<Vec<Sock>> {
    let (kind, path) = tool()?;
    let out = run(path, kind.args(), *kind == Kind::Lsof)?;
    Some(kind.parse(&out))
}

// ---- what a row shows ----------------------------------------------------------------------------------------------

/// One port of a row, as the page gets it.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Port {
    pub port: u16,
    /// Other computers can reach it.
    pub wide: bool,
    /// The base name of the program that holds it.
    pub name: String,
}

/// A row's ports, by its pty id.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct RowPorts {
    pub pty: u32,
    pub ports: Vec<Port>,
}

/// The name a socket's program is shown by: its executable's base name (`name_of`), else the tool's name for it; a
/// socket with neither is left out.
fn name_for(s: &Sock, name_of: &dyn Fn(u32) -> Option<String>) -> Option<String> {
    name_of(s.pid).as_deref().and_then(clean_name).or_else(|| s.name.clone())
}

/// The sockets of `socks` whose pid is in `all` (the asked trees) and that `agent` does not call an agent CLI's own,
/// each named, one per (pid, port), reachable when any of that pid's sockets on that port is. Every other socket is
/// dropped here. `agent` is asked once per pid.
fn keep(socks: Vec<Sock>, all: &HashSet<u32>, name_of: &dyn Fn(u32) -> Option<String>, agent: &dyn Fn(u32) -> bool) -> Vec<Sock> {
    let mut kept: Vec<Sock> = Vec::new();
    let mut agents: std::collections::HashMap<u32, bool> = std::collections::HashMap::new();
    for s in socks.into_iter().filter(|s| all.contains(&s.pid)) {
        if *agents.entry(s.pid).or_insert_with(|| agent(s.pid)) {
            continue;
        }
        if let Some(k) = kept.iter_mut().find(|k| k.pid == s.pid && k.port == s.port) {
            k.wide |= s.wide;
            continue;
        }
        let Some(name) = name_for(&s, name_of) else { continue };
        kept.push(Sock { name: Some(name), ..s });
    }
    // after the merge, so a port also bound to all interfaces by the same process stays
    kept.retain(|k| k.wide || k.port < EPHEMERAL_MIN);
    kept
}

/// The ports of the processes in `tree` (nearest first), by port: reachable when any socket on it is, named by the
/// process nearest the row's program.
fn ports_of(kept: &[Sock], tree: &[u32]) -> Vec<Port> {
    let mut mine: Vec<(usize, &Sock)> = kept.iter().filter_map(|s| tree.iter().position(|p| *p == s.pid).map(|i| (i, s))).collect();
    mine.sort_by_key(|(i, s)| (s.port, *i));
    let mut out: Vec<Port> = Vec::new();
    for (_, s) in mine {
        match out.last_mut() {
            Some(p) if p.port == s.port => p.wide |= s.wide,
            _ => out.push(Port { port: s.port, wide: s.wide, name: s.name.clone().unwrap_or_default() }),
        }
    }
    out
}

#[derive(Default)]
struct Memo {
    /// The processes of the asked terminals when they last changed.
    print: u64,
    /// When the tool is due: at a change, and [`AGAIN`] after it.
    due: Vec<Instant>,
    /// When the tool last ran (for [`REREAD`]).
    ran: Option<Instant>,
    /// What the last run kept (only the asked trees' sockets).
    kept: Vec<Sock>,
}

/// The app's one memo and its one run at a time.
#[derive(Default)]
struct Shared {
    memo: Mutex<Memo>,
    run: Mutex<()>,
}

fn shared() -> &'static Shared {
    static S: OnceLock<Shared> = OnceLock::new();
    S.get_or_init(Shared::default)
}

/// A fingerprint of the asked terminals' processes.
fn print_of(trees: &[(u32, Vec<u32>)]) -> u64 {
    use std::hash::{Hash, Hasher};
    let mut h = std::collections::hash_map::DefaultHasher::new();
    for (pty, tree) in trees {
        let mut t = tree.clone();
        t.sort_unstable();
        (pty, t).hash(&mut h);
    }
    h.finish()
}

/// The ports of each asked row (`ptys`, by `tree_of`: its terminal's process tree, `None` once it ended).
pub fn rows(ptys: &[u32], tree_of: &dyn Fn(u32) -> Option<Vec<u32>>) -> Vec<RowPorts> {
    rows_with(shared(), ptys, tree_of, Instant::now(), &read_now, &crate::fg::exe_name, &crate::fg::agent_port)
}

/// [`rows`] with the memo, the time, the tool's run, the name read and the agent check passed in (a test's stand in).
fn rows_with(sh: &Shared, ptys: &[u32], tree_of: &dyn Fn(u32) -> Option<Vec<u32>>, now: Instant, read: &dyn Fn() -> Option<Vec<Sock>>, name_of: &dyn Fn(u32) -> Option<String>, agent: &dyn Fn(u32) -> bool) -> Vec<RowPorts> {
    let mut seen = HashSet::new();
    let trees: Vec<(u32, Vec<u32>)> = ptys.iter().copied().filter(|p| seen.insert(*p)).take(ASKS_MAX).filter_map(|p| tree_of(p).map(|t| (p, t))).collect();
    if trees.is_empty() {
        return Vec::new();
    }
    let print = print_of(&trees);
    let due = {
        let mut m = sh.memo.lock().unwrap_or_else(PoisonError::into_inner);
        if m.print != print {
            m.print = print;
            m.due = vec![now, now + AGAIN[0], now + AGAIN[1]];
        }
        m.due.first().is_some_and(|d| *d <= now) || m.ran.is_some_and(|r| now.saturating_duration_since(r) >= REREAD)
    };
    // one run at a time: an ask while one runs takes the last answer
    if due {
        if let Ok(_run) = sh.run.try_lock() {
            let all: HashSet<u32> = trees.iter().flat_map(|(_, t)| t.iter().copied()).collect();
            // a failed run shows nothing rather than an old guess
            let kept = read().map(|socks| keep(socks, &all, name_of, agent)).unwrap_or_default();
            let mut m = sh.memo.lock().unwrap_or_else(PoisonError::into_inner);
            m.due.retain(|d| *d > now);
            m.ran = Some(now);
            m.kept = kept;
        }
    }
    let m = sh.memo.lock().unwrap_or_else(PoisonError::into_inner);
    trees.iter().map(|(pty, tree)| RowPorts { pty: *pty, ports: ports_of(&m.kept, tree) }).collect()
}

// ---- stopping ------------------------------------------------------------------------------------------------------

/// What came of a stop.
#[derive(Debug, Clone, Copy, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum Stop {
    /// The signal went to the one process that holds the port.
    Stopped,
    /// No process of that row holds that port under that name now: nothing was sent.
    Gone,
}

/// The process to stop and the creation time the tree walk read for it: in `tree`, holding `port` in `socks` (read just
/// now), named `name`, never omher itself; the one nearest the row's program when several do.
fn pick_stop(socks: &[Sock], tree: &[(u32, Option<u64>)], port: u16, name: &str, name_of: &dyn Fn(u32) -> Option<String>) -> Option<(u32, Option<u64>)> {
    socks
        .iter()
        .filter(|s| s.port == port && s.pid > 1 && s.pid != std::process::id())
        .filter_map(|s| tree.iter().position(|(p, _)| *p == s.pid).map(|i| (i, s)))
        .filter(|(_, s)| name_for(s, name_of).as_deref() == Some(name))
        .min_by_key(|(i, _)| *i)
        .map(|(i, s)| (s.pid, tree[i].1))
}

/// Stop the program of row `pty` that holds `port`, named `name`, on the person's confirm. `tree_of` walks the row's
/// tree with each process's creation time ([`crate::fg::walked_tree`]).
pub fn stop(pty: u32, port: u16, name: &str, tree_of: &dyn Fn(u32) -> Option<Vec<(u32, Option<u64>)>>) -> Result<Stop, String> {
    stop_with(shared(), pty, port, name, tree_of, &read_now, &crate::fg::exe_name, &signal)
}

/// [`stop`] with the memo, the tool's run, the name read and the signal passed in (a test's stand in). The tree is
/// walked and the tool run after this stop has the one run (a poll's run ends first), right before the signal; the
/// signal gets the creation time that walk read for the process.
fn stop_with(sh: &Shared, pty: u32, port: u16, name: &str, tree_of: &dyn Fn(u32) -> Option<Vec<(u32, Option<u64>)>>, read: &dyn Fn() -> Option<Vec<Sock>>, name_of: &dyn Fn(u32) -> Option<String>, send: &dyn Fn(u32, Option<u64>) -> Result<Stop, String>) -> Result<Stop, String> {
    crate::session_end::may_start()?; // nothing is stopped while omher is quitting
    let _run = sh.run.lock().unwrap_or_else(PoisonError::into_inner);
    // a stop counts as a change: the next ask reads the ports again, and 2 s and 10 s after it
    sh.memo.lock().unwrap_or_else(PoisonError::into_inner).print = 0;
    let Some(tree) = tree_of(pty) else { return Ok(Stop::Gone) };
    let socks = read().ok_or("the listening ports could not be read")?;
    match pick_stop(&socks, &tree, port, name, name_of) {
        Some((pid, born)) => send(pid, born),
        None => Ok(Stop::Gone),
    }
}

/// `SIGTERM` to `pid` alone (no process group, no `SIGKILL` after it). macOS and Linux do not reuse a pid within the
/// moment between the check and the signal the way Windows does: the walk's creation time is not needed here.
#[cfg(unix)]
fn signal(pid: u32, _born: Option<u64>) -> Result<Stop, String> {
    if unsafe { libc::kill(pid as libc::pid_t, libc::SIGTERM) } == 0 {
        return Ok(Stop::Stopped);
    }
    let e = std::io::Error::last_os_error();
    if e.raw_os_error() == Some(libc::ESRCH) {
        Ok(Stop::Gone)
    } else {
        Err(e.to_string())
    }
}

/// Whether the process a handle was opened on is the one the tree walk saw: both creation times known and equal. A
/// time the walk could not read is no match (nothing is ended then).
#[cfg(any(windows, test))]
fn same_birth(opened: Option<u64>, walked: Option<u64>) -> bool {
    matches!((opened, walked), (Some(a), Some(b)) if a == b)
}

/// `TerminateProcess` on `pid` alone: Windows has no `SIGTERM`, and a console's Ctrl+C would reach every process of
/// that terminal (the shell too). The opened handle's process must have the creation time the stop's own tree walk
/// read (`born`), so a pid that ended and went to another process since that walk is never ended.
#[cfg(windows)]
fn signal(pid: u32, born: Option<u64>) -> Result<Stop, String> {
    win::terminate(pid, born)
}

#[cfg(windows)]
mod win {
    use super::Stop;
    use std::ffi::c_void;

    type Handle = *mut c_void;
    const TERMINATE: u32 = 0x1; // PROCESS_TERMINATE
    const QUERY_LIMITED_INFORMATION: u32 = 0x1000; // PROCESS_QUERY_LIMITED_INFORMATION

    #[repr(C)]
    #[derive(Default, Clone, Copy)]
    struct FileTime {
        low: u32,
        high: u32,
    }

    #[link(name = "kernel32")]
    extern "system" {
        fn OpenProcess(access: u32, inherit: i32, pid: u32) -> Handle;
        fn GetProcessTimes(process: Handle, created: *mut FileTime, exited: *mut FileTime, kernel: *mut FileTime, user: *mut FileTime) -> i32;
        fn TerminateProcess(process: Handle, code: u32) -> i32;
        fn CloseHandle(h: Handle) -> i32;
    }

    pub(super) fn terminate(pid: u32, born: Option<u64>) -> Result<Stop, String> {
        if born.is_none() {
            return Ok(Stop::Gone);
        }
        unsafe {
            let h = OpenProcess(TERMINATE | QUERY_LIMITED_INFORMATION, 0, pid);
            if h.is_null() {
                return Ok(Stop::Gone);
            }
            let mut t = [FileTime::default(); 4];
            let opened = (GetProcessTimes(h, &mut t[0], &mut t[1], &mut t[2], &mut t[3]) != 0).then(|| ((t[0].high as u64) << 32) | t[0].low as u64);
            let same = super::same_birth(opened, born);
            let out = if !same {
                Ok(Stop::Gone)
            } else if TerminateProcess(h, 1) == 0 {
                Err(std::io::Error::last_os_error().to_string())
            } else {
                Ok(Stop::Stopped)
            };
            CloseHandle(h);
            out
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// `lsof -nP -iTCP -sTCP:LISTEN -F pcn` as macOS prints it (pids and names replaced): a process with an IPv4 and
    /// an IPv6 socket on one port, one on loopback only, one on `*`, and an `f` field before each name.
    const LSOF_OUT: &str = "p4101\ncnode\nf23\nn*:3000\nf24\nn[::]:3000\np4102\ncPython\nf3\nn127.0.0.1:8000\np4103\ncvite\nf30\nn[::1]:5173\nf31\nn127.0.0.1:5174\np4104\ncpostgres\nf7\nn192.168.1.20:5432\n";
    /// `ss -ltnpH` as Linux prints it: two workers sharing one socket, a socket of another user (no `users:`), a
    /// resolver on a loopback address with an interface.
    const SS_OUT: &str = "LISTEN 0      511          0.0.0.0:3000      0.0.0.0:*    users:((\"node\",pid=5101,fd=20))\nLISTEN 0      4096   127.0.0.53%lo:53        0.0.0.0:*\nLISTEN 0      511             [::]:8080         [::]:*    users:((\"gunicorn\",pid=5102,fd=5),(\"gunicorn\",pid=5103,fd=5))\nLISTEN 0      128   [::ffff:127.0.0.1]:9000          *:*    users:((\"my server\",pid=5104,fd=3))\n";
    /// `netstat -ano` as Windows prints it, with a translated state word, a UDP line and a connection.
    const NETSTAT_OUT: &str = "\r\nActive Connections\r\n\r\n  Proto  Local Address          Foreign Address        State           PID\r\n  TCP    0.0.0.0:135            0.0.0.0:0              LISTENING       1036\r\n  TCP    127.0.0.1:5173         0.0.0.0:0              ABHÖREN         9876\r\n  TCP    [::]:3000              [::]:0                 LISTENING       4321\r\n  TCP    [::1]:3001             [::]:0                 LISTENING       4321\r\n  TCP    127.0.0.1:50000        127.0.0.1:50001        ESTABLISHED     1234\r\n  TCP    0.0.0.0:49999          0.0.0.0:0              BOUND           1234\r\n  UDP    0.0.0.0:123            *:*                                    1588\r\n";

    fn sock(pid: u32, port: u16, wide: bool, name: Option<&str>) -> Sock {
        Sock { pid, port, wide, name: name.map(str::to_string) }
    }

    #[test]
    fn lsof_ipv4_ipv6_star_and_several_sockets_per_process() {
        assert_eq!(
            parse_lsof(LSOF_OUT.as_bytes()),
            vec![
                sock(4101, 3000, true, Some("node")),
                sock(4101, 3000, true, Some("node")),
                sock(4102, 8000, false, Some("Python")),
                sock(4103, 5173, false, Some("vite")),
                sock(4103, 5174, false, Some("vite")),
                sock(4104, 5432, true, Some("postgres")),
            ]
        );
    }

    #[test]
    fn lsof_garbage_and_a_cut_end_are_passed_over() {
        // a service name, a connection, a port 0, a name before any process, an unknown field, a pid that is not one
        let odd = "nstray:80\np\ncx\nn*:http\nn127.0.0.1:1->127.0.0.1:2\nn*:0\nn*:70000\nq?\n\np4105\ncok\nn*:4000\n";
        assert_eq!(parse_lsof(odd.as_bytes()), vec![sock(4105, 4000, true, Some("ok"))]);
        // the output cut by the size cap mid-line: `n*:30` of `n*:3001` is not a port 30
        let cut = "p4106\ncnode\nn*:3000\nn*:30";
        assert_eq!(parse_lsof(cut.as_bytes()), vec![sock(4106, 3000, true, Some("node"))]);
        assert_eq!(parse_lsof(b""), vec![]);
        assert_eq!(parse_lsof(b"p1\ncinit\nn*:22\n"), vec![], "pid 1 is never a terminal's");
    }

    #[test]
    fn ss_every_holder_of_a_socket_and_only_with_a_process() {
        assert_eq!(
            parse_ss(SS_OUT.as_bytes()),
            vec![
                sock(5101, 3000, true, Some("node")),
                sock(5102, 8080, true, Some("gunicorn")),
                sock(5103, 8080, true, Some("gunicorn")),
                sock(5104, 9000, false, Some("my server")),
            ]
        );
        // a header (an older ss without -H), garbage, and a line cut by the cap
        let odd = "State Recv-Q Send-Q Local Address:Port Peer Address:Port Process\nLISTEN x\nLISTEN 0 1 *:7000 *:* users:((\"a\",pid=x,fd=1))\nLISTEN 0 1 *:7001 *:* users:((\"b\",pid=6001,fd=1))\nLISTEN 0 1 *:7002 *:* users:((\"c\",pid=60";
        assert_eq!(parse_ss(odd.as_bytes()), vec![sock(6001, 7001, true, Some("b"))]);
        // a name that holds `",pid=N,fd=M` cannot forge a pid: the holder is the one that ends the entry
        let forged = "LISTEN 0 1 *:7100 *:* users:((\"\",pid=42,fd=1\",pid=5200,fd=7))\nLISTEN 0 1 *:7101 *:* users:((\"x\",pid=5300,fd=3),(\"y\",pid=43\",pid=5301,fd=4))\n";
        assert_eq!(parse_ss(forged.as_bytes()), vec![sock(5200, 7100, true, Some("\",pid=42,fd=1")), sock(5300, 7101, true, Some("x")), sock(5301, 7101, true, Some("y\",pid=43"))]);
        // one that also holds the separator `),(` still yields no made-up pid
        let split = "LISTEN 0 1 *:7102 *:* users:((\"a),(\"b\",pid=44,fd=1\",pid=5400,fd=2))\n";
        assert!(parse_ss(split.as_bytes()).iter().all(|s| s.pid != 44), "{:?}", parse_ss(split.as_bytes()));
    }

    #[test]
    fn netstat_listening_by_its_empty_remote_end_in_any_language() {
        assert_eq!(
            parse_netstat(NETSTAT_OUT.as_bytes()),
            vec![sock(1036, 135, true, None), sock(9876, 5173, false, None), sock(4321, 3000, true, None), sock(4321, 3001, false, None)]
        );
        let cut = "  TCP    0.0.0.0:8000           0.0.0.0:0              LISTENING       77\r\n  TCP    0.0.0.0:8001           0.0.0.0:0              LISTENING       7";
        assert_eq!(parse_netstat(cut.as_bytes()), vec![sock(77, 8000, true, None)]);
        assert_eq!(parse_netstat(b"garbage\r\nTCP a b c d\r\n"), vec![]);
    }

    #[test]
    fn only_loopback_is_out_of_reach() {
        for h in ["127.0.0.1", "[::1]", "::1", "127.0.0.53%lo", "[::ffff:127.0.0.1]", "localhost"] {
            assert!(!reachable(h), "{h}");
        }
        for h in ["*", "0.0.0.0", "[::]", "192.168.1.20", "[fe80::1%en0]", "10.0.0.2"] {
            assert!(reachable(h), "{h}");
        }
        assert_eq!(clean_name("/usr/local/bin/node"), Some("node".into()));
        assert_eq!(clean_name("C:\\Program Files\\nodejs\\node.exe"), Some("node.exe".into()));
        assert_eq!(clean_name("evil\u{1b}[31mname"), Some("evil[31mname".into()));
        assert_eq!(clean_name(&"x".repeat(200)).unwrap().chars().count(), NAME_MAX);
        assert_eq!(clean_name("  "), None);
    }

    #[test]
    fn the_tool_from_fixed_places_only() {
        let have = |list: &'static [&'static str]| move |p: &Path| list.iter().any(|x| Path::new(x) == p);
        assert_eq!(pick_tool("macos", &have(&["/usr/sbin/lsof"]), None), Some((Kind::Lsof, PathBuf::from("/usr/sbin/lsof"))));
        assert_eq!(pick_tool("linux", &have(&["/usr/bin/lsof", "/usr/sbin/ss"]), None), Some((Kind::Lsof, PathBuf::from("/usr/bin/lsof"))));
        // Linux without lsof: ss
        assert_eq!(pick_tool("linux", &have(&["/usr/bin/ss"]), None), Some((Kind::Ss, PathBuf::from("/usr/bin/ss"))));
        assert_eq!(pick_tool("linux", &have(&["/home/u/bin/lsof"]), None), None);
        // macOS has no ss, and nothing is looked for on PATH
        assert_eq!(pick_tool("macos", &have(&["/usr/bin/ss", "/opt/homebrew/bin/lsof"]), None), None);
        let win = have(&["D:\\Win\\System32\\netstat.exe", "C:\\Windows\\System32\\netstat.exe"]);
        assert_eq!(pick_tool("windows", &win, Some("D:\\Win\\")), Some((Kind::Netstat, PathBuf::from("D:\\Win\\System32\\netstat.exe"))));
        // a SystemRoot that is not a drive's absolute path is not used
        for bad in ["Win", "\\\\server\\share", "D:\\..\\x", ""] {
            assert_eq!(pick_tool("windows", &win, Some(bad)), Some((Kind::Netstat, PathBuf::from("C:\\Windows\\System32\\netstat.exe"))), "{bad}");
        }
        assert_eq!(pick_tool("freebsd", &have(&["/usr/sbin/lsof"]), None), None);
        assert_eq!(Kind::Lsof.args(), ["-nP", "-iTCP", "-sTCP:LISTEN", "-F", "pcn"]);
    }

    fn names(pid: u32) -> Option<String> {
        match pid {
            4101 => Some("/usr/local/bin/node".into()),
            4102 => Some("python3.12".into()),
            _ => None,
        }
    }

    #[test]
    fn a_row_shows_only_its_own_processes_ports() {
        let socks = parse_lsof(LSOF_OUT.as_bytes());
        // the trees asked: row 1 runs a shell (4100) with node and Python under it; row 2 runs vite
        let all: HashSet<u32> = [4100, 4101, 4102, 4103].into();
        let kept = keep(socks, &all, &names, &|_| false);
        // postgres (4104) is in no asked tree: dropped as it is read
        assert!(kept.iter().all(|s| s.pid != 4104), "{kept:?}");
        // the executable's name over the tool's; the tool's when the executable cannot be read
        assert_eq!(kept.iter().find(|s| s.pid == 4102).unwrap().name.as_deref(), Some("python3.12"));
        assert_eq!(kept.iter().find(|s| s.pid == 4103).unwrap().name.as_deref(), Some("vite"));
        // the IPv4 and IPv6 sockets of one port are one
        assert_eq!(kept.iter().filter(|s| s.pid == 4101).count(), 1);
        let row1 = ports_of(&kept, &[4100, 4101, 4102]);
        assert_eq!(row1, vec![Port { port: 3000, wide: true, name: "node".into() }, Port { port: 8000, wide: false, name: "python3.12".into() }]);
        let row2 = ports_of(&kept, &[4103]);
        assert_eq!(row2.iter().map(|p| p.port).collect::<Vec<_>>(), vec![5173, 5174]);
        // a tree that holds none of them shows none
        assert_eq!(ports_of(&kept, &[9999]), vec![]);
        // a process whose name cannot be read at all is left out
        let nameless = keep(vec![sock(4107, 6000, true, None)], &[4107].into(), &names, &|_| false);
        assert_eq!(nameless, vec![]);
    }

    #[test]
    fn one_port_held_by_several_processes_is_named_by_the_nearest() {
        let socks = parse_ss(SS_OUT.as_bytes());
        let kept = keep(socks, &[5100, 5102, 5103].into(), &|_| None, &|_| false);
        // gunicorn's master (nearer the shell) and its worker share 8080: one chip
        assert_eq!(ports_of(&kept, &[5100, 5102, 5103]), vec![Port { port: 8080, wide: true, name: "gunicorn".into() }]);
    }

    #[test]
    fn the_tool_runs_on_a_change_then_after_2_and_10_seconds_then_every_20() {
        let sh = Shared::default();
        let runs = std::cell::Cell::new(0);
        let read = || {
            runs.set(runs.get() + 1);
            Some(vec![sock(11, 3000, false, Some("node")), sock(99, 22, true, Some("sshd"))])
        };
        let tree = std::cell::RefCell::new(vec![10, 11]);
        let tree_of = |p: u32| (p == 1).then(|| tree.borrow().clone());
        let t0 = Instant::now();
        let at = |s: u64| t0 + Duration::from_millis(s);
        let got = rows_with(&sh, &[1, 2], &tree_of, at(0), &read, &|_| None, &|_| false);
        assert_eq!(runs.get(), 1);
        // the row's port; the other process's sshd is never kept; a pty with no terminal is not answered
        assert_eq!(got, vec![RowPorts { pty: 1, ports: vec![Port { port: 3000, wide: false, name: "node".into() }] }]);
        assert!(sh.memo.lock().unwrap().kept.iter().all(|s| s.pid != 99));
        // nothing changed: asks in between take the answer without a run, until 2 s and 10 s after the change, then
        // once every REREAD (20 s) after the last run
        for (ms, want) in [(500, 1), (1_900, 1), (2_000, 2), (2_100, 2), (9_000, 2), (10_000, 3), (29_900, 3), (30_000, 4), (49_000, 4), (50_000, 5)] {
            rows_with(&sh, &[1], &tree_of, at(ms), &read, &|_| None, &|_| false);
            assert_eq!(runs.get(), want, "at {ms} ms");
        }
        // a new process in the tree: at once, then 2 s and 10 s later again
        tree.borrow_mut().push(12);
        rows_with(&sh, &[1], &tree_of, at(55_000), &read, &|_| None, &|_| false);
        assert_eq!(runs.get(), 6);
        rows_with(&sh, &[1], &tree_of, at(56_000), &read, &|_| None, &|_| false);
        assert_eq!(runs.get(), 6);
        rows_with(&sh, &[1], &tree_of, at(57_000), &read, &|_| None, &|_| false);
        assert_eq!(runs.get(), 7);
        // no row asked: nothing runs and nothing is answered
        assert_eq!(rows_with(&sh, &[], &tree_of, at(200_000), &read, &|_| None, &|_| false), vec![]);
        assert_eq!(runs.get(), 7);
    }

    /// The `:5427` case: the same process closes its listener and runs on, so the tree's fingerprint never changes. The
    /// chip leaves at the next REREAD run, not never.
    #[test]
    fn a_listener_closed_by_a_process_that_runs_on_leaves_within_20_seconds() {
        let sh = Shared::default();
        let open = std::cell::Cell::new(true);
        let read = || Some(if open.get() { vec![sock(11, 5427, false, Some("node"))] } else { vec![] });
        let tree_of = |_: u32| Some(vec![10, 11]);
        let t0 = Instant::now();
        let at = |ms: u64| t0 + Duration::from_millis(ms);
        let ports = |ms| rows_with(&sh, &[1], &tree_of, at(ms), &read, &|_| None, &|_| false)[0].ports.iter().map(|p| p.port).collect::<Vec<_>>();
        assert_eq!(ports(0), vec![5427]);
        assert_eq!(ports(10_000), vec![5427]);
        open.set(false);
        assert_eq!(ports(15_000), vec![5427], "the memo answers between runs");
        assert_eq!(ports(30_000), Vec::<u16>::new(), "gone at the REREAD run");
    }

    /// What a row shows of its tree's sockets: a dev server the person (or an agent's shell) started, on any port
    /// below the dynamic range or reachable from other computers, stays; an agent CLI's own port (the agent, or a
    /// helper it started directly) and a loopback-only port in the dynamic range (an inner callback/IPC port) are
    /// left out.
    #[test]
    fn agent_cli_ports_and_inner_loopback_ports_are_hidden_dev_servers_stay() {
        // 30 the shell; 31 claude (agent); 32 an MCP server node claude started; 33 `npm run dev` node under a shell
        // claude's Bash tool started; 34 a person's vite; 35 a python on a high port bound to all interfaces
        let socks = vec![
            sock(31, 61138, false, Some("claude")),
            sock(31, 3456, false, Some("claude")),
            sock(32, 3845, false, Some("node")),
            sock(33, 3000, false, Some("node")),
            sock(34, 5173, false, Some("vite")),
            sock(34, 55001, false, Some("vite")),
            sock(35, 50000, true, Some("python3")),
        ];
        let all: HashSet<u32> = (30..=35).collect();
        let agent = |p: u32| matches!(p, 31 | 32);
        let kept = keep(socks, &all, &|_| None, &agent);
        let mut got: Vec<(u32, u16)> = kept.iter().map(|s| (s.pid, s.port)).collect();
        got.sort_unstable();
        assert_eq!(got, vec![(33, 3000), (34, 5173), (35, 50000)]);
        assert_eq!(EPHEMERAL_MIN, 49152);
        // a port on the edge: 49151 is shown, 49152 on loopback is not
        let edge = keep(vec![sock(40, 49151, false, Some("x")), sock(40, 49152, false, Some("x"))], &[40].into(), &|_| None, &|_| false);
        assert_eq!(edge.iter().map(|s| s.port).collect::<Vec<_>>(), vec![49151]);
        // the agent check is asked once per pid however many sockets it has
        let asked = std::cell::Cell::new(0);
        let count = |_: u32| {
            asked.set(asked.get() + 1);
            false
        };
        keep(vec![sock(50, 3000, false, Some("a")), sock(50, 3001, false, Some("a")), sock(50, 3001, true, Some("a"))], &[50].into(), &|_| None, &count);
        assert_eq!(asked.get(), 1);
    }

    #[test]
    fn one_run_at_a_time_and_a_failed_run_shows_nothing() {
        let sh = Shared::default();
        let tree_of = |_: u32| Some(vec![10, 11]);
        let t0 = Instant::now();
        rows_with(&sh, &[1], &tree_of, t0, &|| Some(vec![sock(11, 3000, false, Some("node"))]), &|_| None, &|_| false);
        // a run under way (a stop's, or another ask's): this ask takes the last answer and starts none
        let held = sh.run.lock().unwrap();
        let ran = std::cell::Cell::new(false);
        let got = rows_with(&sh, &[1], &tree_of, t0 + AGAIN[0], &|| {
            ran.set(true);
            None
        }, &|_| None, &|_| false);
        assert!(!ran.get());
        assert_eq!(got[0].ports.len(), 1);
        drop(held);
        // the run that fails leaves nothing shown, not the old answer
        let got = rows_with(&sh, &[1], &tree_of, t0 + AGAIN[0], &|| None, &|_| None, &|_| false);
        assert_eq!(got[0].ports, vec![]);
    }

    #[test]
    fn a_stop_goes_only_to_the_checked_holder_of_the_port() {
        let sh = Shared::default();
        let socks = vec![sock(21, 3000, true, Some("node")), sock(22, 3000, true, Some("node")), sock(23, 8000, false, Some("python3")), sock(std::process::id(), 4000, false, Some("omher"))];
        // the walk's creation times (Windows reads them; a stop there must match its handle to the time of this walk)
        let tree = vec![(20, Some(200)), (21, Some(210)), (22, Some(220)), (23, None), (std::process::id(), Some(1))];
        let tree_of = |p: u32| (p == 1).then(|| tree.clone());
        let sent = std::cell::RefCell::new(Vec::new());
        let send = |pid: u32, born: Option<u64>| {
            sent.borrow_mut().push((pid, born));
            Ok(Stop::Stopped)
        };
        let read = || Some(socks.clone());
        let stop = |pty, port, name: &str| stop_with(&sh, pty, port, name, &tree_of, &read, &|_| None, &send);
        // the holder nearest the row's program
        assert_eq!(stop(1, 3000, "node"), Ok(Stop::Stopped));
        // with the creation time this stop's own walk read for it, not one read again later
        assert_eq!(*sent.borrow(), vec![(21, Some(210))]);
        // another row's tree, another name, a port nobody holds now, omher's own process: nothing is sent
        assert_eq!(stop(2, 3000, "node"), Ok(Stop::Gone));
        assert_eq!(stop(1, 3000, "python3"), Ok(Stop::Gone));
        assert_eq!(stop(1, 3001, "node"), Ok(Stop::Gone));
        assert_eq!(stop(1, 4000, "omher"), Ok(Stop::Gone));
        assert_eq!(*sent.borrow(), vec![(21, Some(210))]);
        // a stop counts as a change (one that found nothing too): the next ask reads the ports again
        sh.memo.lock().unwrap().print = 7;
        assert_eq!(stop(2, 3000, "node"), Ok(Stop::Gone));
        assert_eq!(sh.memo.lock().unwrap().print, 0);
        // the ports could not be read again: no guess from an earlier answer
        assert!(stop_with(&sh, 1, 3000, "node", &tree_of, &|| None, &|_| None, &send).is_err());
        assert_eq!(*sent.borrow(), vec![(21, Some(210))]);
    }

    /// Windows ends a process only when the handle it opened has the creation time the stop's tree walk read: a pid
    /// that ended and went to another process since the walk has another time, and a time not read is no match.
    #[test]
    fn a_windows_stop_needs_the_walks_creation_time() {
        assert!(same_birth(Some(210), Some(210)));
        assert!(!same_birth(Some(211), Some(210)), "the pid went to another process after the walk");
        assert!(!same_birth(None, Some(210)), "the handle's time could not be read");
        assert!(!same_birth(Some(210), None), "the walk could not read its time");
        assert!(!same_birth(None, None));
    }

    /// A tool that never ends, and one that ends at once but leaves a process holding its output open: no answer
    /// within the timeout, and nothing it started is left running. Windows is covered by the same code path with the
    /// Job Object of `ProcessTree` (sessions.rs), not by this test.
    #[cfg(unix)]
    #[test]
    fn a_hung_run_never_holds_the_ask_and_leaves_nothing_running() {
        let alive = |pid: i32| unsafe { libc::kill(pid, 0) == 0 };
        for (name, script) in [("hang", "echo $$ > \"$0\"; exec sleep 30"), ("orphan", "sleep 30 & echo $! > \"$0\"; echo 'p1'; exit 0")] {
            let file = std::env::temp_dir().join(format!("omher-ports-{name}-{}", std::process::id()));
            let _ = std::fs::remove_file(&file);
            let path = file.to_string_lossy().into_owned();
            let t = Instant::now();
            assert_eq!(run(Path::new("/bin/sh"), &["-c", script, &path], false), None, "{name}");
            assert!(t.elapsed() < RUN_TIMEOUT + Duration::from_secs(1), "{name} took {:?}", t.elapsed());
            let pid: i32 = std::fs::read_to_string(&file).unwrap().trim().parse().unwrap();
            let gone = (0..50).any(|_| {
                std::thread::sleep(Duration::from_millis(20));
                !alive(pid)
            });
            assert!(gone, "{name}: pid {pid} still runs");
            let _ = std::fs::remove_file(&file);
        }
        // more than OUT_MAX: the first 1 MB is kept and the rest read and dropped, so the tool ends normally (not on a
        // closed pipe) and the kept lines are parsed, the one the cap cut left out
        let much = "BEGIN { print \"p4242\"; print \"cnode\"; for (i = 0; i < 300000; i++) printf \"n*:%d\\n\", 1000 + i % 60000 }";
        let out = run(Path::new("/usr/bin/awk"), &[much], true).expect("a long answer is still an answer");
        assert_eq!(out.len() as u64, OUT_MAX);
        let socks = parse_lsof(&out);
        assert_eq!(socks.len(), out.iter().filter(|b| **b == b'\n').count() - 2);
        assert!(socks.iter().all(|s| s.pid == 4242 && s.port >= 1000), "the cut line is not read as a port");
        // lsof's "found nothing" (exit 1) is an empty answer; another tool's exit 1 is a failure
        assert_eq!(run(Path::new("/bin/sh"), &["-c", "exit 1"], true), Some(Vec::new()));
        assert_eq!(run(Path::new("/bin/sh"), &["-c", "exit 1"], false), None);
    }

    /// A real process listening on a port (Python, which every macOS with the developer tools has): listed for its
    /// own terminal's tree and not for another's, by the real `lsof`; stopped only when it still holds the port, only
    /// from its own tree and only under its own name; ended by `SIGTERM`.
    #[cfg(target_os = "macos")]
    #[test]
    fn a_real_listener_is_listed_for_its_own_tree_and_stopped_only_while_it_holds_the_port() {
        use std::io::{BufRead, BufReader, Write};
        // a free port below the dynamic range: a loopback port at or above EPHEMERAL_MIN (what `bind(0)` picks) is hidden
        let script = "import socket,sys,time\ns=socket.socket()\nfor p in range(41000,42000):\n  try:\n    s.bind(('127.0.0.1',p));break\n  except OSError:\n    pass\ns.listen()\nprint(s.getsockname()[1],flush=True)\nsys.stdin.readline()\ns.close()\nprint('closed',flush=True)\ntime.sleep(60)\n";
        let listen = || {
            let mut c = Command::new("/usr/bin/python3").args(["-c", script]).stdin(Stdio::piped()).stdout(Stdio::piped()).spawn().unwrap();
            let mut out = BufReader::new(c.stdout.take().unwrap());
            let mut line = String::new();
            out.read_line(&mut line).unwrap();
            let port: u16 = line.trim().parse().unwrap();
            (c, out, port)
        };
        let (mut a, _a_out, a_port) = listen();
        let (mut b, mut b_out, b_port) = listen();
        let mut other = Command::new("/bin/sleep").arg("60").spawn().unwrap();
        let (a_pid, b_pid, other_pid) = (a.id(), b.id(), other.id());
        let walked = |pty: u32| match pty {
            1 => Some(crate::fg::walked_tree(a_pid)),
            2 => Some(crate::fg::walked_tree(other_pid)),
            3 => Some(crate::fg::walked_tree(b_pid)),
            _ => None,
        };
        let tree_of = |pty: u32| walked(pty).map(|t| t.into_iter().map(|(p, _)| p).collect::<Vec<_>>());
        let name = crate::fg::exe_name(a_pid).expect("python's name");
        let sh = Shared::default();
        let got = rows_with(&sh, &[1, 2, 3], &tree_of, Instant::now(), &read_now, &crate::fg::exe_name, &crate::fg::agent_port);
        let row = |pty: u32| got.iter().find(|r| r.pty == pty).unwrap().ports.clone();
        assert_eq!(row(1), vec![Port { port: a_port, wide: false, name: name.clone() }]);
        assert_eq!(row(2), vec![], "another terminal's tree lists none of it");
        assert_eq!(row(3).iter().map(|p| p.port).collect::<Vec<_>>(), vec![b_port]);
        let alive = |pid: u32| unsafe { libc::kill(pid as i32, 0) == 0 };
        // from another row's tree, or under another name: nothing is sent
        assert_eq!(stop_with(&sh, 2, a_port, &name, &walked, &read_now, &crate::fg::exe_name, &signal), Ok(Stop::Gone));
        assert_eq!(stop_with(&sh, 1, a_port, "node", &walked, &read_now, &crate::fg::exe_name, &signal), Ok(Stop::Gone));
        assert!(alive(a_pid));
        // b let go of its port and runs on: a stop of that port sends nothing
        let mut bi = b.stdin.take().unwrap();
        bi.write_all(b"close\n").unwrap();
        let mut line = String::new();
        b_out.read_line(&mut line).unwrap();
        assert_eq!(line.trim(), "closed");
        assert_eq!(stop_with(&sh, 3, b_port, &name, &walked, &read_now, &crate::fg::exe_name, &signal), Ok(Stop::Gone));
        assert!(alive(b_pid), "a process that no longer holds the port is never signalled");
        // a, still holding its port, from its own row under its own name: SIGTERM ends it
        assert_eq!(stop_with(&sh, 1, a_port, &name, &walked, &read_now, &crate::fg::exe_name, &signal), Ok(Stop::Stopped));
        let st = a.wait().unwrap();
        use std::os::unix::process::ExitStatusExt;
        assert_eq!(st.signal(), Some(libc::SIGTERM));
        // once it ended, the same stop sends nothing
        assert_eq!(stop_with(&sh, 1, a_port, &name, &walked, &read_now, &crate::fg::exe_name, &signal), Ok(Stop::Gone));
        for c in [&mut b, &mut other] {
            let _ = c.kill();
            let _ = c.wait();
        }
    }
}
