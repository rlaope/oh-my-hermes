//! Local persistent PTY daemon (`omherd` / `omher daemon`).
//!
//! Owns a user-private Unix domain socket (`~/.omher/daemon.sock`, mode `0600`) and manages
//! live `portable-pty` sessions that survive closing/reopening `omher` desktop or terminal clients.
//!
//! Each session:
//! - spawns directly via `argv` (never shell string evaluation),
//! - keeps a bounded 256 KiB scrollback ring buffer,
//! - runs the streaming [`crate::osc7501::Scanner`] over live PTY output,
//! - supports JSON-line operations (`ping`, `list`, `spawn`, `read`, `send`, `wait`, `kill`,
//!   `resize`, `attach`, `shutdown`).
//!
//! Opt-in gate: `~/.omher/agent-cli.json` (`{"enabled": true}`, mode `0600`, **default OFF**).
//! On Windows, clean stubs are provided so cross-platform builds remain green.

use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

use serde::{Deserialize, Serialize};

static TMP_SEQ: AtomicU64 = AtomicU64::new(1);

/// Default ring buffer scrollback capacity per daemon session (256 KiB).
#[allow(dead_code)]
pub const RING_CAP: usize = 256 * 1024;
/// Default number of lines returned by `read`.
#[allow(dead_code)]
pub const DEFAULT_READ_LINES: usize = 80;
/// Maximum number of lines returned by `read`.
#[allow(dead_code)]
pub const MAX_READ_LINES: usize = 1000;
/// Maximum concurrent sessions held by one daemon.
#[allow(dead_code)]
pub const MAX_SESSIONS: usize = 64;
/// Maximum JSON request line length accepted over the socket.
#[allow(dead_code)]
pub const MAX_REQ_BYTES: usize = 128 * 1024;
/// Default wait timeout (5 minutes).
#[allow(dead_code)]
pub const DEFAULT_WAIT_TIMEOUT_MS: u64 = 300_000;

/// `~/.omher/daemon.sock`.
pub fn default_socket_path(home: &Path) -> PathBuf {
    home.join(".omher").join("daemon.sock")
}

/// `~/.omher/agent-cli.json`.
pub fn agent_cli_config_path(home: &Path) -> PathBuf {
    home.join(".omher").join("agent-cli.json")
}

/// Resolve the daemon socket path: explicit `--socket` -> `OMHER_DAEMON_SOCKET` -> `~/.omher/daemon.sock`.
pub fn resolve_socket_path(explicit: Option<&Path>, home: Option<&Path>) -> Result<PathBuf, String> {
    if let Some(p) = explicit {
        return Ok(p.to_path_buf());
    }
    if let Some(env_p) = std::env::var_os("OMHER_DAEMON_SOCKET").filter(|v| !v.is_empty()) {
        return Ok(PathBuf::from(env_p));
    }
    let home = home.ok_or_else(|| "no home folder".to_string())?;
    Ok(default_socket_path(home))
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct AgentCliConfig {
    enabled: bool,
}

/// Read `~/.omher/agent-cli.json` strictly (regular non-symlink owner-only file).
/// Returns `false` (default OFF) when absent, malformed, or not explicitly enabled.
pub fn is_agent_cli_enabled_in_file(home: &Path) -> bool {
    let omher_dir = home.join(".omher");
    if omher_dir.is_symlink() {
        return false;
    }
    let path = agent_cli_config_path(home);
    let Ok(meta) = fs::symlink_metadata(&path) else {
        return false;
    };
    if !meta.is_file() || meta.len() > 4096 {
        return false;
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        // Require owner-only permissions (no group/other bits) and owned by current effective user.
        if (meta.mode() & 0o077) != 0 || meta.uid() != unsafe { libc::geteuid() } {
            return false;
        }
    }
    let Ok(bytes) = fs::read(&path) else {
        return false;
    };
    if bytes.len() > 4096 {
        return false;
    }
    serde_json::from_slice::<AgentCliConfig>(&bytes).map(|c| c.enabled).unwrap_or(false)
}

/// Whether opt-in local PTY daemon control is enabled (`~/.omher/agent-cli.json`).
/// In unit tests (`cfg!(test)`), `OMHER_AGENT_CLI=1` is also accepted.
pub fn is_agent_cli_enabled(home: Option<&Path>) -> bool {
    if cfg!(test) && std::env::var("OMHER_AGENT_CLI").ok().as_deref() == Some("1") {
        return true;
    }
    home.is_some_and(is_agent_cli_enabled_in_file)
}

/// Persist `{ "enabled": <bool> }` to `~/.omher/agent-cli.json` with owner-only (`0600`) permissions.
pub fn set_agent_cli_enabled(home: &Path, enabled: bool) -> Result<bool, String> {
    let dir = home.join(".omher");
    if dir.is_symlink() {
        return Err(format!("{} is a symlink", dir.display()));
    }
    fs::create_dir_all(&dir).map_err(|e| format!("create {}: {e}", dir.display()))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = fs::set_permissions(&dir, fs::Permissions::from_mode(0o700));
    }
    let path = agent_cli_config_path(home);
    if path.is_symlink() {
        return Err(format!("{} is a symlink", path.display()));
    }
    let seq = TMP_SEQ.fetch_add(1, Ordering::Relaxed);
    let tmp = dir.join(format!(".agent-cli.json.{}.{}.tmp", std::process::id(), seq));
    let body = serde_json::to_vec(&AgentCliConfig { enabled }).map_err(|e| e.to_string())?;
    {
        let mut opts = fs::OpenOptions::new();
        opts.write(true).create_new(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            opts.mode(0o600);
        }
        let mut f = opts.open(&tmp).map_err(|e| format!("open {}: {e}", tmp.display()))?;
        f.write_all(&body).and_then(|_| f.write_all(b"\n")).map_err(|e| e.to_string())?;
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&tmp, fs::Permissions::from_mode(0o600)).map_err(|e| e.to_string())?;
    }
    fs::rename(&tmp, &path).map_err(|e| {
        let _ = fs::remove_file(&tmp);
        format!("rename {}: {e}", path.display())
    })?;
    Ok(enabled)
}

/// Summary of one live or recently exited session managed by the daemon.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct DaemonSessionInfo {
    pub id: String,
    pub name: Option<String>,
    pub pid: Option<u32>,
    pub cwd: String,
    pub argv: Vec<String>,
    pub state: String,
    pub app: Option<String>,
    pub label: Option<String>,
    pub alive: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub exit_code: Option<u32>,
    pub created_at: u64,
    pub updated_at: u64,
}

/// Reply from `ping`.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct PingReply {
    pub ok: bool,
    pub pid: u32,
    pub sessions: usize,
}

/// Reply from `read`.
#[allow(dead_code)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ReadReply {
    pub ok: bool,
    pub id: String,
    pub output: String,
    pub lines: usize,
    pub state: String,
    pub alive: bool,
}

/// Reply from `send`.
#[allow(dead_code)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct SendReply {
    pub ok: bool,
    pub id: String,
    pub bytes: usize,
}

/// Reply from `wait`.
#[allow(dead_code)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct WaitReply {
    pub ok: bool,
    pub matched: bool,
    pub timed_out: bool,
    pub exited: bool,
    pub session: DaemonSessionInfo,
}

/// Status returned to the desktop UI via `daemon_status`.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct DaemonStatus {
    pub running: bool,
    pub supported: bool,
    pub enabled: bool,
    pub socket: String,
    pub pid: Option<u32>,
    pub sessions: usize,
}

/// Whether this platform supports the local Unix-socket PTY daemon.
pub const SUPPORTED: bool = cfg!(unix);

/// Check daemon status for the desktop UI.
pub fn status(home: &Path, socket_override: Option<&Path>) -> DaemonStatus {
    let socket = socket_override.map(Path::to_path_buf).unwrap_or_else(|| default_socket_path(home));
    let enabled = is_agent_cli_enabled(Some(home));
    if !SUPPORTED {
        return DaemonStatus {
            running: false,
            supported: false,
            enabled,
            socket: socket.to_string_lossy().into_owned(),
            pid: None,
            sessions: 0,
        };
    }
    match ping(&socket) {
        Ok(p) => DaemonStatus {
            running: true,
            supported: true,
            enabled,
            socket: socket.to_string_lossy().into_owned(),
            pid: Some(p.pid),
            sessions: p.sessions,
        },
        Err(_) => DaemonStatus {
            running: false,
            supported: true,
            enabled,
            socket: socket.to_string_lossy().into_owned(),
            pid: None,
            sessions: 0,
        },
    }
}

// =================================================================================================
// Unix implementation (macOS / Linux)
// =================================================================================================

#[cfg(unix)]
mod imp {
    use super::*;
    use std::collections::{HashMap, VecDeque};
    use std::io::{BufRead, BufReader, Read, Write};
    use std::os::unix::fs::PermissionsExt;
    use std::os::unix::net::{UnixListener, UnixStream};
    use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
    use std::sync::{mpsc, Arc, Condvar, Mutex};
    use std::thread;
    use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

    use portable_pty::{native_pty_system, ChildKiller, CommandBuilder, MasterPty, PtySize};
    use serde_json::{json, Value};

    use crate::osc7501::{Scanner, Status};
    use crate::sessions::{start_in, Started};

    fn now_secs() -> u64 {
        SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0)
    }

    fn clamp_pty(cols: Option<u16>, rows: Option<u16>) -> PtySize {
        PtySize {
            cols: cols.unwrap_or(80).clamp(2, 1000),
            rows: rows.unwrap_or(24).clamp(2, 500),
            pixel_width: 0,
            pixel_height: 0,
        }
    }

    // ---- minimal base64 for binary-safe attach frames -------------------------------------------

    const B64: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

    pub(super) fn b64_encode(input: &[u8]) -> String {
        let mut out = String::with_capacity(input.len().div_ceil(3) * 4);
        for chunk in input.chunks(3) {
            let b0 = chunk[0] as u32;
            let b1 = *chunk.get(1).unwrap_or(&0) as u32;
            let b2 = *chunk.get(2).unwrap_or(&0) as u32;
            let n = (b0 << 16) | (b1 << 8) | b2;
            out.push(B64[((n >> 18) & 63) as usize] as char);
            out.push(B64[((n >> 12) & 63) as usize] as char);
            if chunk.len() > 1 {
                out.push(B64[((n >> 6) & 63) as usize] as char);
            } else {
                out.push('=');
            }
            if chunk.len() > 2 {
                out.push(B64[(n & 63) as usize] as char);
            } else {
                out.push('=');
            }
        }
        out
    }

    pub(super) fn b64_decode(s: &str) -> Option<Vec<u8>> {
        let b = s.as_bytes();
        let body = b.iter().position(|c| *c == b'=').map_or(b, |i| &b[..i]);
        let pad = b.len() - body.len();
        if pad > 2 || b[body.len()..].iter().any(|c| *c != b'=') || body.len() % 4 == 1 {
            return None;
        }
        let val = |c: u8| B64.iter().position(|x| *x == c).map(|v| v as u32);
        let mut out = Vec::with_capacity(body.len() * 3 / 4);
        for chunk in body.chunks(4) {
            let mut n = 0u32;
            for (i, c) in chunk.iter().enumerate() {
                n |= val(*c)? << (18 - 6 * i);
            }
            let keep = chunk.len() * 6 / 8;
            let bytes = [(n >> 16) as u8, (n >> 8) as u8, n as u8];
            out.extend_from_slice(&bytes[..keep]);
        }
        Some(out)
    }

    // ---- peer UID verification ------------------------------------------------------------------

    fn peer_matches_euid(stream: &UnixStream) -> bool {
        use std::os::unix::io::AsRawFd;
        let fd = stream.as_raw_fd();
        let me = unsafe { libc::geteuid() };
        #[cfg(any(target_os = "macos", target_os = "freebsd", target_os = "openbsd", target_os = "netbsd"))]
        {
            let mut uid: libc::uid_t = 0;
            let mut gid: libc::gid_t = 0;
            unsafe { libc::getpeereid(fd, &mut uid, &mut gid) == 0 && uid == me }
        }
        #[cfg(target_os = "linux")]
        {
            let mut cred: libc::ucred = unsafe { std::mem::zeroed() };
            let mut len = std::mem::size_of::<libc::ucred>() as libc::socklen_t;
            let rc = unsafe {
                libc::getsockopt(
                    fd,
                    libc::SOL_SOCKET,
                    libc::SO_PEERCRED,
                    (&mut cred as *mut libc::ucred).cast(),
                    &mut len,
                )
            };
            rc == 0 && cred.uid == me
        }
        #[cfg(not(any(target_os = "macos", target_os = "freebsd", target_os = "openbsd", target_os = "netbsd", target_os = "linux")))]
        {
            let _ = (fd, me);
            true
        }
    }

    // ---- session state --------------------------------------------------------------------------

    struct SessionInner {
        pid: Option<u32>,
        reaped: bool,
        status: Status,
        app: Option<String>,
        label: Option<String>,
        alive: bool,
        child_exited: bool,
        reader_done: bool,
        exit_code: Option<u32>,
        updated_at: u64,
        seq: u64,
        ring: VecDeque<u8>,
        subscribers: Vec<mpsc::SyncSender<Arc<[u8]>>>,
    }

    /// Copy the requested suffix only. LF cannot occur inside a UTF-8 code point, so
    /// selecting on bytes preserves lossy decoding even if the ring starts mid-character.
    pub(super) fn tail_bytes(ring: &VecDeque<u8>, lines: usize) -> (Vec<u8>, usize) {
        // As in split('\n'), empty output is one line. Ignore exactly one final LF.
        let end = ring.len() - usize::from(ring.back() == Some(&b'\n'));
        let limit = lines.clamp(1, MAX_READ_LINES);
        let mut count = 1;
        let (a, b) = ring.as_slices();
        let a = &a[..end.min(a.len())];
        let b = &b[..end - a.len()];
        let mut start = 0;
        let mut pos = end;
        // Skip blocks with no LF in bulk, so a long unbroken line does not hold
        // the session lock for a byte-by-byte walk of the whole ring.
        'scan: for block in b.rchunks(256).chain(a.rchunks(256)) {
            pos -= block.len();
            if !block.contains(&b'\n') {
                continue;
            }
            for (i, &byte) in block.iter().enumerate().rev() {
                if byte == b'\n' {
                    if count == limit {
                        start = pos + i + 1;
                        break 'scan;
                    }
                    count += 1;
                }
            }
        }
        let mut bytes = Vec::with_capacity(end - start);
        bytes.extend_from_slice(&a[start.min(a.len())..]);
        bytes.extend_from_slice(&b[start.saturating_sub(a.len())..]);
        (bytes, count)
    }

    /// The queued data is immutable, even when multiple readers are attached.
    pub(super) fn publish_chunk(readers: &mut Vec<mpsc::SyncSender<Arc<[u8]>>>, chunk: &[u8]) {
        if !readers.is_empty() {
            let payload: Arc<[u8]> = Arc::from(chunk);
            readers.retain(|tx| {
                !matches!(tx.try_send(Arc::clone(&payload)), Err(mpsc::TrySendError::Disconnected(_)))
            });
        }
    }

    impl SessionInner {
        fn push_ring(&mut self, data: &[u8]) {
            if data.len() >= RING_CAP {
                self.ring.clear();
                self.ring.extend(&data[data.len() - RING_CAP..]);
                return;
            }
            let excess = (self.ring.len() + data.len()).saturating_sub(RING_CAP);
            if excess > 0 {
                self.ring.drain(..excess);
            }
            self.ring.extend(data);
        }

        fn snapshot_bytes(&self) -> Vec<u8> {
            let (a, b) = self.ring.as_slices();
            let mut out = Vec::with_capacity(a.len() + b.len());
            out.extend_from_slice(a);
            out.extend_from_slice(b);
            out
        }
    }

    struct DaemonSession {
        id: String,
        seq_num: u64,
        name: Option<String>,
        cwd: String,
        argv: Vec<String>,
        created_at: u64,
        inner: Mutex<SessionInner>,
        changed: Condvar,
        input: mpsc::SyncSender<Vec<u8>>,
        master: Mutex<Box<dyn MasterPty + Send>>,
        killer: Mutex<Box<dyn ChildKiller + Send + Sync>>,
    }

    impl DaemonSession {
        fn info(&self) -> DaemonSessionInfo {
            let g = self.inner.lock().unwrap();
            self.info_locked(&g)
        }

        fn info_locked(&self, g: &SessionInner) -> DaemonSessionInfo {
            DaemonSessionInfo {
                id: self.id.clone(),
                name: self.name.clone(),
                pid: g.pid,
                cwd: self.cwd.clone(),
                argv: self.argv.clone(),
                state: g.status.as_str().to_string(),
                app: g.app.clone(),
                label: g.label.clone(),
                alive: g.alive,
                exit_code: g.exit_code,
                created_at: self.created_at,
                updated_at: g.updated_at,
            }
        }

        fn read_tail(&self, lines: usize) -> (String, usize, String, bool) {
            let g = self.inner.lock().unwrap();
            let (bytes, count) = tail_bytes(&g.ring, lines);
            let state = g.status.as_str().to_string();
            let alive = g.alive;
            drop(g);
            let output = String::from_utf8(bytes)
                .unwrap_or_else(|err| String::from_utf8_lossy(err.as_bytes()).into_owned());
            (output, count, state, alive)
        }

        /// Queue `bytes` for the program. Refused once its exit is recorded; the lock keeps that from happening between
        /// the check and the queue.
        fn write_input(&self, bytes: Vec<u8>) -> Result<usize, String> {
            let g = self.inner.lock().unwrap();
            if g.child_exited {
                return Err("session has exited".into());
            }
            let n = bytes.len();
            self.input
                .try_send(bytes)
                .map_err(|_| "session input queue is full or closed".to_string())?;
            Ok(n)
        }

        fn resize(&self, cols: u16, rows: u16) -> Result<(), String> {
            self.master
                .lock()
                .unwrap()
                .resize(clamp_pty(Some(cols), Some(rows)))
                .map_err(|e| e.to_string())
        }

        fn kill_process(&self) {
            let pid = {
                let mut g = self.inner.lock().unwrap();
                if !g.alive || g.reaped {
                    g.pid = None;
                    return;
                }
                g.pid.take()
            };
            if let Some(pid) = pid.filter(|&p| p > 1) {
                unsafe {
                    libc::kill(-(pid as i32), libc::SIGTERM);
                    libc::kill(pid as i32, libc::SIGTERM);
                }
            }
            let deadline = Instant::now() + Duration::from_millis(400);
            loop {
                {
                    let g = self.inner.lock().unwrap();
                    if !g.alive || g.reaped {
                        break;
                    }
                }
                if Instant::now() >= deadline {
                    let should_sigkill = {
                        let g = self.inner.lock().unwrap();
                        g.alive && !g.reaped
                    };
                    if should_sigkill {
                        if let Some(pid) = pid.filter(|&p| p > 1) {
                            unsafe {
                                libc::kill(-(pid as i32), libc::SIGKILL);
                                libc::kill(pid as i32, libc::SIGKILL);
                            }
                        }
                        let _ = self.killer.lock().unwrap().kill();
                    }
                    break;
                }
                thread::sleep(Duration::from_millis(15));
            }
        }
    }

    struct Registry {
        home: Option<PathBuf>,
        sessions: Mutex<HashMap<String, Arc<DaemonSession>>>,
        /// The names of the starts under way, each holding its slot too ([`Claim`]). Locked after `sessions`, never before.
        starting: Mutex<Vec<Option<String>>>,
        next_id: AtomicU64,
        stop: AtomicBool,
    }

    /// A start's name and slot, held from its check until its session is listed or it fails.
    struct Claim<'a> {
        reg: &'a Registry,
        name: Option<String>,
    }

    impl Drop for Claim<'_> {
        fn drop(&mut self) {
            let mut g = self.reg.starting.lock().unwrap_or_else(|e| e.into_inner());
            if let Some(i) = g.iter().position(|n| *n == self.name) {
                g.swap_remove(i);
            }
        }
    }

    impl Registry {
        fn new(home: Option<PathBuf>) -> Arc<Self> {
            Arc::new(Self {
                home,
                sessions: Mutex::new(HashMap::new()),
                starting: Mutex::new(Vec::new()),
                next_id: AtomicU64::new(1),
                stop: AtomicBool::new(false),
            })
        }

        fn opt_in_enabled(&self) -> bool {
            self.home.as_deref().is_some_and(is_agent_cli_enabled_in_file)
        }

        fn find(&self, target: &str) -> Option<Arc<DaemonSession>> {
            let g = self.sessions.lock().unwrap();
            if let Some(s) = g.get(target) {
                return Some(Arc::clone(s));
            }
            g.values()
                .filter(|s| s.name.as_deref() == Some(target))
                .max_by_key(|s| {
                    let alive = s.inner.lock().unwrap().alive;
                    (alive, s.created_at, s.seq_num)
                })
                .cloned()
        }

        fn evict_exited_to_cap(g: &mut HashMap<String, Arc<DaemonSession>>, cap: usize) {
            if g.len() < cap {
                return;
            }
            let mut exited: Vec<(u64, u64, u64, String)> = g
                .iter()
                .filter_map(|(id, s)| {
                    let inner = s.inner.lock().unwrap();
                    (!inner.alive).then_some((inner.updated_at, s.created_at, s.seq_num, id.clone()))
                })
                .collect();
            exited.sort();
            for (_, _, _, id) in exited {
                if g.len() < cap {
                    break;
                }
                g.remove(&id);
            }
        }

        /// Take a slot and `name` for a session about to start, or say why not.
        fn claim(&self, name: Option<&str>) -> Result<Claim<'_>, String> {
            let mut g = self.sessions.lock().unwrap();
            let mut starting = self.starting.lock().unwrap();
            Self::evict_exited_to_cap(&mut g, MAX_SESSIONS.saturating_sub(starting.len()));
            if g.len() + starting.len() >= MAX_SESSIONS {
                return Err(format!("maximum {MAX_SESSIONS} daemon sessions reached"));
            }
            if let Some(n) = name {
                let live = g.values().any(|s| s.name.as_deref() == Some(n) && s.inner.lock().unwrap().alive);
                if live || starting.iter().any(|s| s.as_deref() == Some(n)) {
                    return Err(format!("a live session named \"{n}\" already exists"));
                }
            }
            let name = name.map(str::to_string);
            starting.push(name.clone());
            Ok(Claim { reg: self, name })
        }

        fn spawn(
            &self,
            name: Option<String>,
            cwd: Option<String>,
            argv: Vec<String>,
            cols: Option<u16>,
            rows: Option<u16>,
        ) -> Result<DaemonSessionInfo, String> {
            crate::session_end::may_start()?;
            if argv.is_empty() || argv[0].is_empty() {
                return Err("argv must contain a program".into());
            }
            if argv.iter().any(|a| a.contains('\0')) {
                return Err("argv must not contain NUL bytes".into());
            }
            let clean_name = name
                .map(|n| n.trim().to_string())
                .filter(|n| !n.is_empty());
            if let Some(n) = &clean_name {
                if n.len() > 64 || !n.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.')) {
                    return Err("invalid session name (use [A-Za-z0-9._-], max 64 chars)".into());
                }
            }
            let claim = self.claim(clean_name.as_deref())?;

            let cwd_path = match cwd.as_deref().map(str::trim).filter(|s| !s.is_empty()) {
                Some(d) => PathBuf::from(d),
                None => std::env::current_dir().unwrap_or_else(|_| PathBuf::from("/")),
            };
            if !cwd_path.is_dir() {
                return Err(format!("not a directory: {}", cwd_path.display()));
            }
            let folder_use = crate::worktrees::occupy(&cwd_path)?;
            let cwd_str = cwd_path.to_string_lossy().into_owned();

            // Build PTY command directly from argv — never shell-evaluated.
            let mut cmd = CommandBuilder::from_argv(argv.iter().map(std::ffi::OsString::from).collect());
            cmd.cwd(&cwd_path);
            cmd.env("TERM", "xterm-256color");
            cmd.env("COLORTERM", "truecolor");
            cmd.env("TERM_PROGRAM", "omher");
            cmd.env("OMHER_DAEMON", "1");

            let pair = native_pty_system()
                .openpty(clamp_pty(cols, rows))
                .map_err(|e| format!("openpty failed: {e}"))?;
            let Started { master, mut reader, mut writer, mut child } =
                start_in(pair, |s| s.spawn_command(cmd)).map_err(|e| format!("spawn failed: {e}"))?;
            let killer = child.clone_killer();
            let pid = child.process_id();

            let seq_num = self.next_id.fetch_add(1, Ordering::SeqCst);
            let mut rand_bytes = [0u8; 2];
            let _ = getrandom::fill(&mut rand_bytes);
            let id = format!("s{seq_num}-{:02x}{:02x}", rand_bytes[0], rand_bytes[1]);
            let now = now_secs();

            let (tx_in, rx_in) = mpsc::sync_channel::<Vec<u8>>(256);
            let session = Arc::new(DaemonSession {
                id: id.clone(),
                seq_num,
                name: clean_name,
                cwd: cwd_str,
                argv,
                created_at: now,
                inner: Mutex::new(SessionInner {
                    pid,
                    reaped: false,
                    status: Status::Working,
                    app: None,
                    label: None,
                    alive: true,
                    child_exited: false,
                    reader_done: false,
                    exit_code: None,
                    updated_at: now,
                    seq: 0,
                    ring: VecDeque::with_capacity(4096),
                    subscribers: Vec::new(),
                }),
                changed: Condvar::new(),
                input: tx_in,
                master: Mutex::new(master),
                killer: Mutex::new(killer),
            });

            // Dedicated PTY writer thread.
            let wid = id.clone();
            let _ = thread::Builder::new().name(format!("omherd-{wid}-wr")).spawn(move || {
                for chunk in rx_in {
                    if writer.write_all(&chunk).and_then(|_| writer.flush()).is_err() {
                        break;
                    }
                }
            });

            // Dedicated PTY reader thread: updates ring buffer, parses OSC 7501, fans out to subscribers.
            let s_read = Arc::clone(&session);
            let rid = id.clone();
            let _ = thread::Builder::new().name(format!("omherd-{rid}-rd")).spawn(move || {
                let mut buf = [0u8; 8192];
                let mut scanner = Scanner::new();
                loop {
                    match reader.read(&mut buf) {
                        Ok(0) | Err(_) => break,
                        Ok(n) => {
                            let chunk = &buf[..n];
                            let events = scanner.feed_vec(chunk);
                            let mut g = s_read.inner.lock().unwrap();
                            g.push_ring(chunk);
                            let mut state_changed = false;
                            for ev in events {
                                if ev.clear {
                                    g.status = Status::Idle;
                                    g.app = None;
                                    g.label = None;
                                } else {
                                    g.status = ev.state;
                                    if ev.app.is_some() {
                                        g.app = ev.app;
                                    }
                                    g.label = ev.label;
                                }
                                g.updated_at = now_secs();
                                g.seq += 1;
                                state_changed = true;
                            }
                            publish_chunk(&mut g.subscribers, chunk);
                            if state_changed {
                                s_read.changed.notify_all();
                            }
                        }
                    }
                }
                let mut g = s_read.inner.lock().unwrap();
                g.reader_done = true;
                g.subscribers.clear();
                if g.child_exited {
                    g.alive = false;
                    g.updated_at = now_secs();
                    g.seq += 1;
                }
                s_read.changed.notify_all();
            });

            // Dedicated child waiter thread.
            let s_wait = Arc::clone(&session);
            let wait_id = id.clone();
            let _ = thread::Builder::new().name(format!("omherd-{wait_id}-wt")).spawn(move || {
                let code = match child.wait() {
                    Ok(st) if st.signal().is_none() => Some(st.exit_code()),
                    _ => None,
                };
                drop(folder_use);
                // Clear pid and mark reaped immediately once child.wait() returns so a dead/reaped
                // session can never signal a reused PID while the reader drains buffered PTY output.
                let mut g = s_wait.inner.lock().unwrap();
                g.child_exited = true;
                g.reaped = true;
                g.pid = None;
                g.exit_code = code;
                let deadline = Instant::now() + Duration::from_millis(500);
                while !g.reader_done {
                    let left = deadline.saturating_duration_since(Instant::now());
                    if left.is_zero() {
                        break;
                    }
                    let (ng, _) = s_wait.changed.wait_timeout(g, left).unwrap();
                    g = ng;
                }
                g.alive = false;
                g.updated_at = now_secs();
                g.seq += 1;
                s_wait.changed.notify_all();
            });

            let info = session.info();
            let mut g = self.sessions.lock().unwrap();
            g.insert(id, session);
            drop(claim); // under the same lock, so no other start sees this one twice or not at all
            Ok(info)
        }

        fn list(&self) -> Vec<DaemonSessionInfo> {
            let mut items: Vec<DaemonSessionInfo> = self
                .sessions
                .lock()
                .unwrap()
                .values()
                .map(|s| s.info())
                .collect();
            items.sort_by_key(|s| (s.created_at, s.id.clone()));
            items
        }

        fn kill_and_remove(&self, target: &str) -> Result<String, String> {
            let found = self
                .find(target)
                .ok_or_else(|| format!("no such session: {target}"))?;
            let id = found.id.clone();
            found.kill_process();
            self.sessions.lock().unwrap().remove(&id);
            Ok(id)
        }

        fn kill_all(&self) {
            let all: Vec<Arc<DaemonSession>> = self
                .sessions
                .lock()
                .unwrap()
                .drain()
                .map(|(_, s)| s)
                .collect();
            for s in all {
                s.kill_process();
            }
        }
    }

    // ---- JSON-line request handling -------------------------------------------------------------

    #[derive(Deserialize)]
    #[serde(tag = "op", rename_all = "lowercase")]
    enum Request {
        Ping,
        List,
        Spawn {
            #[serde(default)]
            name: Option<String>,
            #[serde(default)]
            cwd: Option<String>,
            argv: Vec<String>,
            #[serde(default)]
            cols: Option<u16>,
            #[serde(default)]
            rows: Option<u16>,
        },
        Read {
            target: String,
            #[serde(default)]
            lines: Option<usize>,
        },
        Send {
            target: String,
            text: String,
            #[serde(default)]
            enter: Option<bool>,
        },
        Wait {
            target: String,
            #[serde(default)]
            until: Option<String>,
            #[serde(default)]
            timeout_ms: Option<u64>,
        },
        Kill {
            target: String,
        },
        Resize {
            target: String,
            cols: u16,
            rows: u16,
        },
        Attach {
            target: String,
            #[serde(default)]
            cols: Option<u16>,
            #[serde(default)]
            rows: Option<u16>,
        },
        Shutdown,
    }

    fn write_json_line(w: &mut impl Write, v: &Value) -> std::io::Result<()> {
        let mut s = serde_json::to_string(v).unwrap_or_else(|_| "{\"ok\":false,\"error\":\"encode\"}".into());
        s.push('\n');
        w.write_all(s.as_bytes())?;
        w.flush()
    }

    fn matches_until(g: &SessionInner, until: &str, start_seq: u64) -> bool {
        match until {
            "done" => g.status == Status::Done,
            "blocked" => g.status == Status::Waiting,
            "exit" => !g.alive,
            "any" => !g.alive || g.seq != start_seq || matches!(g.status, Status::Done | Status::Waiting | Status::Error),
            _ => false,
        }
    }

    fn handle_wait(session: &Arc<DaemonSession>, until: &str, timeout_ms: u64) -> Value {
        if !matches!(until, "done" | "blocked" | "exit" | "any") {
            return json!({ "ok": false, "error": format!("invalid --until value: {until} (expected done|blocked|exit|any)") });
        }
        let deadline = Instant::now() + Duration::from_millis(timeout_ms);
        let mut g = session.inner.lock().unwrap();
        let start_seq = g.seq;
        loop {
            if matches_until(&g, until, start_seq) {
                let info = session.info_locked(&g);
                return json!({ "ok": true, "matched": true, "timed_out": false, "exited": !g.alive, "session": info });
            }
            if !g.alive {
                // Process already exited without matching the requested state (e.g. waiting for blocked/done).
                let info = session.info_locked(&g);
                return json!({ "ok": true, "matched": false, "timed_out": false, "exited": true, "session": info });
            }
            let left = deadline.saturating_duration_since(Instant::now());
            if left.is_zero() {
                let info = session.info_locked(&g);
                return json!({ "ok": true, "matched": false, "timed_out": true, "exited": !g.alive, "session": info });
            }
            let (ng, _) = session.changed.wait_timeout(g, left).unwrap();
            g = ng;
        }
    }

    fn handle_attach(
        stream: UnixStream,
        mut reader: BufReader<UnixStream>,
        session: Arc<DaemonSession>,
        cols: Option<u16>,
        rows: Option<u16>,
    ) {
        if let (Some(c), Some(r)) = (cols, rows) {
            let _ = session.resize(c, r);
        }
        let (tx, rx) = mpsc::sync_channel::<Arc<[u8]>>(128);
        let (snapshot, alive, exit_code) = {
            let mut g = session.inner.lock().unwrap();
            let snap = g.snapshot_bytes();
            let alive = g.alive;
            let exit_code = g.exit_code;
            if alive {
                g.subscribers.push(tx);
            }
            (snap, alive, exit_code)
        };
        let mut writer = stream;
        let hello = json!({
            "ok": true,
            "id": session.id,
            "attached": true,
            "alive": alive,
            "snapshot_b64": b64_encode(&snapshot),
        });
        if write_json_line(&mut writer, &hello).is_err() {
            return;
        }
        if !alive {
            let _ = write_json_line(&mut writer, &json!({ "type": "exit", "code": exit_code }));
            return;
        }

        let detached = Arc::new(AtomicBool::new(false));
        let det_in = Arc::clone(&detached);
        let s_in = Arc::clone(&session);
        let in_thread = thread::spawn(move || {
            let mut buf = Vec::new();
            loop {
                buf.clear();
                let mut limited = (&mut reader).take(MAX_REQ_BYTES as u64);
                match limited.read_until(b'\n', &mut buf) {
                    Ok(0) | Err(_) => break,
                    Ok(_) => {
                        if buf.len() == MAX_REQ_BYTES && !buf.ends_with(b"\n") {
                            break;
                        }
                        let Ok(v) = serde_json::from_slice::<Value>(&buf) else { continue };
                        match v.get("type").and_then(Value::as_str) {
                            Some("input") => {
                                if let Some(raw) = v.get("b64").and_then(Value::as_str).and_then(b64_decode) {
                                    let _ = s_in.write_input(raw);
                                }
                            }
                            Some("resize") => {
                                if let (Some(c), Some(r)) = (
                                    v.get("cols").and_then(Value::as_u64),
                                    v.get("rows").and_then(Value::as_u64),
                                ) {
                                    let _ = s_in.resize(c as u16, r as u16);
                                }
                            }
                            Some("detach") => break,
                            _ => {}
                        }
                    }
                }
            }
            det_in.store(true, Ordering::SeqCst);
        });

        loop {
            if detached.load(Ordering::SeqCst) {
                break;
            }
            match rx.recv_timeout(Duration::from_millis(50)) {
                Ok(chunk) => {
                    let frame = json!({ "type": "data", "b64": b64_encode(&chunk) });
                    if write_json_line(&mut writer, &frame).is_err() {
                        break;
                    }
                }
                Err(mpsc::RecvTimeoutError::Timeout) => {
                    if !session.inner.lock().unwrap().alive {
                        let code = session.inner.lock().unwrap().exit_code;
                        let _ = write_json_line(&mut writer, &json!({ "type": "exit", "code": code }));
                        break;
                    }
                }
                Err(mpsc::RecvTimeoutError::Disconnected) => {
                    let code = session.inner.lock().unwrap().exit_code;
                    let _ = write_json_line(&mut writer, &json!({ "type": "exit", "code": code }));
                    break;
                }
            }
        }
        let _ = writer.shutdown(std::net::Shutdown::Both);
        let _ = in_thread.join();
    }

    fn handle_client(stream: UnixStream, reg: Arc<Registry>) {
        if !peer_matches_euid(&stream) {
            return;
        }
        let _ = stream.set_nonblocking(false);
        let Ok(read_clone) = stream.try_clone() else { return };
        let mut reader = BufReader::new(read_clone);
        let mut writer = stream;

        let mut buf = Vec::new();
        let mut limited = (&mut reader).take((MAX_REQ_BYTES + 1) as u64);
        let Ok(n) = limited.read_until(b'\n', &mut buf) else { return };
        if n == 0 || buf.len() > MAX_REQ_BYTES {
            let _ = write_json_line(&mut writer, &json!({ "ok": false, "error": "request too large or empty" }));
            return;
        }
        let req: Request = match serde_json::from_slice(&buf) {
            Ok(r) => r,
            Err(e) => {
                let _ = write_json_line(&mut writer, &json!({ "ok": false, "error": format!("bad request: {e}") }));
                return;
            }
        };

        let privileged = !matches!(req, Request::Ping | Request::List | Request::Shutdown);
        if privileged && !reg.opt_in_enabled() {
            let _ = write_json_line(
                &mut writer,
                &json!({ "ok": false, "error": "local PTY daemon is disabled (opt-in off)" }),
            );
            return;
        }

        match req {
            Request::Ping => {
                let count = reg.sessions.lock().unwrap().len();
                let _ = write_json_line(&mut writer, &json!({ "ok": true, "pid": std::process::id(), "sessions": count }));
            }
            Request::List => {
                let sessions = reg.list();
                let _ = write_json_line(&mut writer, &json!({ "ok": true, "sessions": sessions }));
            }
            Request::Spawn { name, cwd, argv, cols, rows } => match reg.spawn(name, cwd, argv, cols, rows) {
                Ok(session) => {
                    let _ = write_json_line(&mut writer, &json!({ "ok": true, "session": session }));
                }
                Err(e) => {
                    let _ = write_json_line(&mut writer, &json!({ "ok": false, "error": e }));
                }
            },
            Request::Read { target, lines } => match reg.find(&target) {
                Some(s) => {
                    let (output, count, state, alive) = s.read_tail(lines.unwrap_or(DEFAULT_READ_LINES));
                    let _ = write_json_line(
                        &mut writer,
                        &json!({ "ok": true, "id": s.id, "output": output, "lines": count, "state": state, "alive": alive }),
                    );
                }
                None => {
                    let _ = write_json_line(&mut writer, &json!({ "ok": false, "error": format!("no such session: {target}") }));
                }
            },
            Request::Send { target, text, enter } => match reg.find(&target) {
                Some(s) => {
                    let mut payload = text.into_bytes();
                    if enter.unwrap_or(true) {
                        payload.push(b'\r');
                    }
                    match s.write_input(payload) {
                        Ok(bytes) => {
                            let _ = write_json_line(&mut writer, &json!({ "ok": true, "id": s.id, "bytes": bytes }));
                        }
                        Err(e) => {
                            let _ = write_json_line(&mut writer, &json!({ "ok": false, "error": e }));
                        }
                    }
                }
                None => {
                    let _ = write_json_line(&mut writer, &json!({ "ok": false, "error": format!("no such session: {target}") }));
                }
            },
            Request::Wait { target, until, timeout_ms } => match reg.find(&target) {
                Some(s) => {
                    let resp = handle_wait(&s, until.as_deref().unwrap_or("done"), timeout_ms.unwrap_or(DEFAULT_WAIT_TIMEOUT_MS));
                    let _ = write_json_line(&mut writer, &resp);
                }
                None => {
                    let _ = write_json_line(&mut writer, &json!({ "ok": false, "error": format!("no such session: {target}") }));
                }
            },
            Request::Kill { target } => match reg.kill_and_remove(&target) {
                Ok(id) => {
                    let _ = write_json_line(&mut writer, &json!({ "ok": true, "id": id, "killed": true }));
                }
                Err(e) => {
                    let _ = write_json_line(&mut writer, &json!({ "ok": false, "error": e }));
                }
            },
            Request::Resize { target, cols, rows } => match reg.find(&target) {
                Some(s) => match s.resize(cols, rows) {
                    Ok(()) => {
                        let _ = write_json_line(&mut writer, &json!({ "ok": true, "id": s.id }));
                    }
                    Err(e) => {
                        let _ = write_json_line(&mut writer, &json!({ "ok": false, "error": e }));
                    }
                },
                None => {
                    let _ = write_json_line(&mut writer, &json!({ "ok": false, "error": format!("no such session: {target}") }));
                }
            },
            Request::Attach { target, cols, rows } => match reg.find(&target) {
                Some(s) => handle_attach(writer, reader, s, cols, rows),
                None => {
                    let _ = write_json_line(&mut writer, &json!({ "ok": false, "error": format!("no such session: {target}") }));
                }
            },
            Request::Shutdown => {
                reg.stop.store(true, Ordering::SeqCst);
                let _ = write_json_line(&mut writer, &json!({ "ok": true }));
            }
        }
    }

    fn bind_listener(socket: &Path) -> Result<UnixListener, String> {
        if let Some(parent) = socket.parent() {
            fs::create_dir_all(parent).map_err(|e| format!("create {}: {e}", parent.display()))?;
            if parent.file_name().and_then(|n| n.to_str()) == Some(".omher") {
                let _ = fs::set_permissions(parent, fs::Permissions::from_mode(0o700));
            }
        }
        if let Ok(meta) = fs::symlink_metadata(socket) {
            if meta.file_type().is_symlink() {
                return Err(format!("refusing symlink at socket path: {}", socket.display()));
            }
            if UnixStream::connect(socket).is_ok() {
                return Err(format!("daemon already running on {}", socket.display()));
            }
            let _ = fs::remove_file(socket);
        }
        let listener = UnixListener::bind(socket).map_err(|e| format!("bind {}: {e}", socket.display()))?;
        fs::set_permissions(socket, fs::Permissions::from_mode(0o600))
            .map_err(|e| format!("chmod 0600 {}: {e}", socket.display()))?;
        listener.set_nonblocking(true).map_err(|e| e.to_string())?;
        Ok(listener)
    }

    fn accept_loop(listener: UnixListener, socket: PathBuf, reg: Arc<Registry>) {
        while !reg.stop.load(Ordering::SeqCst) {
            match listener.accept() {
                Ok((stream, _)) => {
                    let r = Arc::clone(&reg);
                    let _ = thread::Builder::new().name("omherd-client".into()).spawn(move || handle_client(stream, r));
                }
                Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                    thread::sleep(Duration::from_millis(20));
                }
                Err(_) => {
                    thread::sleep(Duration::from_millis(20));
                }
            }
        }
        reg.kill_all();
        let _ = fs::remove_file(&socket);
    }

    /// Run the daemon in the foreground until a `shutdown` request arrives.
    pub fn serve(socket: &Path, home: Option<&Path>) -> Result<(), String> {
        if !home.is_some_and(is_agent_cli_enabled_in_file) {
            return Err("local PTY daemon is disabled (opt-in off)".into());
        }
        let listener = bind_listener(socket)?;
        let reg = Registry::new(home.map(Path::to_path_buf));
        accept_loop(listener, socket.to_path_buf(), reg);
        Ok(())
    }

    /// Handle for an in-process background daemon (primarily used by tests).
    #[allow(dead_code)]
    pub struct DaemonHandle {
        pub socket: PathBuf,
        reg: Arc<Registry>,
        thread: Option<thread::JoinHandle<()>>,
    }

    #[allow(dead_code)]
    impl DaemonHandle {
        pub fn start(socket: PathBuf, home: Option<PathBuf>) -> Result<Self, String> {
            let listener = bind_listener(&socket)?;
            let reg = Registry::new(home);
            let r = Arc::clone(&reg);
            let s = socket.clone();
            let handle = thread::Builder::new()
                .name("omherd-accept".into())
                .spawn(move || accept_loop(listener, s, r))
                .map_err(|e| e.to_string())?;
            Ok(Self { socket, reg, thread: Some(handle) })
        }

        pub fn shutdown(mut self) {
            self.stop_inner();
        }

        pub fn evict_for_test(&self, cap: usize) {
            let mut g = self.reg.sessions.lock().unwrap();
            Registry::evict_exited_to_cap(&mut g, cap);
        }

        fn stop_inner(&mut self) {
            self.reg.stop.store(true, Ordering::SeqCst);
            if let Some(h) = self.thread.take() {
                let _ = h.join();
            }
            let _ = fs::remove_file(&self.socket);
        }
    }

    impl Drop for DaemonHandle {
        fn drop(&mut self) {
            self.stop_inner();
        }
    }

    // ---- Client helpers -------------------------------------------------------------------------

    fn rpc(socket: &Path, req: &Value, read_timeout: Option<Duration>) -> Result<Value, String> {
        let mut stream = UnixStream::connect(socket)
            .map_err(|e| format!("could not connect to daemon at {}: {e}", socket.display()))?;
        if !peer_matches_euid(&stream) {
            return Err("daemon socket is not owned by the current user".into());
        }
        stream.set_read_timeout(read_timeout).map_err(|e| e.to_string())?;
        stream.set_write_timeout(Some(Duration::from_secs(5))).map_err(|e| e.to_string())?;
        write_json_line(&mut stream, req).map_err(|e| format!("daemon write failed: {e}"))?;
        let mut reader = BufReader::new(stream);
        let mut line = String::new();
        let n = reader.read_line(&mut line).map_err(|e| format!("daemon read failed: {e}"))?;
        if n == 0 {
            return Err("daemon closed connection".into());
        }
        let v: Value = serde_json::from_str(&line).map_err(|e| format!("invalid daemon response: {e}"))?;
        if v.get("ok").and_then(Value::as_bool) != Some(true) {
            let msg = v.get("error").and_then(Value::as_str).unwrap_or("daemon request failed");
            return Err(msg.to_string());
        }
        Ok(v)
    }

    pub fn ping(socket: &Path) -> Result<PingReply, String> {
        let v = rpc(socket, &json!({ "op": "ping" }), Some(Duration::from_secs(2)))?;
        serde_json::from_value(v).map_err(|e| e.to_string())
    }

    pub fn list(socket: &Path) -> Result<Vec<DaemonSessionInfo>, String> {
        let v = rpc(socket, &json!({ "op": "list" }), Some(Duration::from_secs(3)))?;
        let arr = v.get("sessions").cloned().unwrap_or(Value::Array(Vec::new()));
        serde_json::from_value(arr).map_err(|e| e.to_string())
    }

    #[allow(dead_code)]
    pub fn spawn(
        socket: &Path,
        name: Option<String>,
        cwd: Option<String>,
        argv: Vec<String>,
        cols: Option<u16>,
        rows: Option<u16>,
    ) -> Result<DaemonSessionInfo, String> {
        let v = rpc(
            socket,
            &json!({ "op": "spawn", "name": name, "cwd": cwd, "argv": argv, "cols": cols, "rows": rows }),
            Some(Duration::from_secs(10)),
        )?;
        serde_json::from_value(v["session"].clone()).map_err(|e| e.to_string())
    }

    #[allow(dead_code)]
    pub fn read(socket: &Path, target: &str, lines: Option<usize>) -> Result<ReadReply, String> {
        let v = rpc(
            socket,
            &json!({ "op": "read", "target": target, "lines": lines }),
            Some(Duration::from_secs(5)),
        )?;
        serde_json::from_value(v).map_err(|e| e.to_string())
    }

    #[allow(dead_code)]
    pub fn send(socket: &Path, target: &str, text: &str, enter: bool) -> Result<SendReply, String> {
        let v = rpc(
            socket,
            &json!({ "op": "send", "target": target, "text": text, "enter": enter }),
            Some(Duration::from_secs(5)),
        )?;
        serde_json::from_value(v).map_err(|e| e.to_string())
    }

    #[allow(dead_code)]
    pub fn wait(socket: &Path, target: &str, until: &str, timeout_ms: u64) -> Result<WaitReply, String> {
        let read_timeout = Duration::from_millis(timeout_ms.saturating_add(5_000));
        let v = rpc(
            socket,
            &json!({ "op": "wait", "target": target, "until": until, "timeout_ms": timeout_ms }),
            Some(read_timeout),
        )?;
        serde_json::from_value(v).map_err(|e| e.to_string())
    }

    #[allow(dead_code)]
    pub fn kill(socket: &Path, target: &str) -> Result<String, String> {
        let v = rpc(socket, &json!({ "op": "kill", "target": target }), Some(Duration::from_secs(5)))?;
        v.get("id")
            .and_then(Value::as_str)
            .map(str::to_string)
            .ok_or_else(|| "missing session id".to_string())
    }

    #[allow(dead_code)]
    pub fn shutdown(socket: &Path) -> Result<(), String> {
        let _ = rpc(socket, &json!({ "op": "shutdown" }), Some(Duration::from_secs(3)))?;
        Ok(())
    }

    /// Ensure a detached local daemon is listening on `socket`, starting `omher daemon --socket <socket>` if needed.
    pub fn ensure_running(socket: &Path, home: Option<&Path>) -> Result<PingReply, String> {
        crate::session_end::may_start()?;
        if !home.is_some_and(is_agent_cli_enabled_in_file) {
            return Err("local PTY daemon is disabled (opt-in off)".into());
        }
        if let Ok(p) = ping(socket) {
            return Ok(p);
        }
        let exe = std::env::current_exe().map_err(|e| format!("current_exe: {e}"))?;
        let mut cmd = std::process::Command::new(exe);
        crate::appimage::host_env(&mut cmd);
        cmd.arg("daemon")
            .arg("--socket")
            .arg(socket)
            .stdin(std::process::Stdio::null())
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null());
        unsafe {
            use std::os::unix::process::CommandExt;
            cmd.pre_exec(|| {
                libc::setsid();
                Ok(())
            });
        }
        cmd.spawn().map_err(|e| format!("failed to launch daemon: {e}"))?;

        let deadline = Instant::now() + Duration::from_secs(3);
        while Instant::now() < deadline {
            if let Ok(p) = ping(socket) {
                return Ok(p);
            }
            thread::sleep(Duration::from_millis(25));
        }
        Err(format!("daemon did not start within 3s at {}", socket.display()))
    }

    /// RAII guard that puts a TTY file descriptor into raw mode and restores termios on drop.
    struct RawModeGuard {
        fd: libc::c_int,
        orig: libc::termios,
    }

    impl RawModeGuard {
        fn enter(fd: libc::c_int) -> Option<Self> {
            unsafe {
                if libc::isatty(fd) == 0 {
                    return None;
                }
                let mut orig: libc::termios = std::mem::zeroed();
                if libc::tcgetattr(fd, &mut orig) != 0 {
                    return None;
                }
                let mut raw = orig;
                libc::cfmakeraw(&mut raw);
                if libc::tcsetattr(fd, libc::TCSANOW, &raw) != 0 {
                    return None;
                }
                Some(Self { fd, orig })
            }
        }
    }

    impl Drop for RawModeGuard {
        fn drop(&mut self) {
            unsafe {
                let _ = libc::tcsetattr(self.fd, libc::TCSANOW, &self.orig);
            }
        }
    }

    fn terminal_size() -> (Option<u16>, Option<u16>) {
        unsafe {
            let mut ws: libc::winsize = std::mem::zeroed();
            if libc::ioctl(libc::STDOUT_FILENO, libc::TIOCGWINSZ, &mut ws) == 0 && ws.ws_col > 0 && ws.ws_row > 0 {
                return (Some(ws.ws_col), Some(ws.ws_row));
            }
        }
        (None, None)
    }

    /// Attach interactively to a daemon session from the current shell (`Ctrl-]` detaches).
    pub fn attach_interactive(socket: &Path, target: &str) -> Result<(), String> {
        let mut stream = UnixStream::connect(socket)
            .map_err(|e| format!("could not connect to daemon at {}: {e}", socket.display()))?;
        if !peer_matches_euid(&stream) {
            return Err("daemon socket is not owned by the current user".into());
        }
        let (cols, rows) = terminal_size();
        write_json_line(&mut stream, &json!({ "op": "attach", "target": target, "cols": cols, "rows": rows }))
            .map_err(|e| e.to_string())?;

        let read_stream = stream.try_clone().map_err(|e| e.to_string())?;
        let mut reader = BufReader::new(read_stream);
        let mut hello_line = String::new();
        let n = reader.read_line(&mut hello_line).map_err(|e| e.to_string())?;
        if n == 0 {
            return Err("daemon closed attach stream".into());
        }
        let hello: Value = serde_json::from_str(&hello_line).map_err(|e| e.to_string())?;
        if hello.get("ok").and_then(Value::as_bool) != Some(true) {
            return Err(hello.get("error").and_then(Value::as_str).unwrap_or("attach failed").to_string());
        }

        let _raw = RawModeGuard::enter(libc::STDIN_FILENO);
        let mut stdout = std::io::stdout();
        if let Some(snap) = hello.get("snapshot_b64").and_then(Value::as_str).and_then(b64_decode) {
            let _ = stdout.write_all(&snap);
            let _ = stdout.flush();
        }
        if hello.get("alive").and_then(Value::as_bool) == Some(false) {
            return Ok(());
        }

        let done = Arc::new(AtomicBool::new(false));
        let done_in = Arc::clone(&done);
        let mut writer = stream;
        let _in_thread = thread::spawn(move || {
            let mut stdin = std::io::stdin();
            let mut buf = [0u8; 1024];
            while !done_in.load(Ordering::SeqCst) {
                match stdin.read(&mut buf) {
                    Ok(0) | Err(_) => {
                        let _ = write_json_line(&mut writer, &json!({ "type": "detach" }));
                        break;
                    }
                    Ok(n) => {
                        // Ctrl-] (0x1d) detaches cleanly without killing the session.
                        if let Some(pos) = buf[..n].iter().position(|&b| b == 0x1d) {
                            if pos > 0 {
                                let _ = write_json_line(&mut writer, &json!({ "type": "input", "b64": b64_encode(&buf[..pos]) }));
                            }
                            let _ = write_json_line(&mut writer, &json!({ "type": "detach" }));
                            break;
                        }
                        if write_json_line(&mut writer, &json!({ "type": "input", "b64": b64_encode(&buf[..n]) })).is_err() {
                            break;
                        }
                    }
                }
            }
            let _ = writer.shutdown(std::net::Shutdown::Write);
        });

        let mut line = String::new();
        loop {
            line.clear();
            match reader.read_line(&mut line) {
                Ok(0) | Err(_) => break,
                Ok(_) => {
                    let Ok(v) = serde_json::from_str::<Value>(&line) else { continue };
                    match v.get("type").and_then(Value::as_str) {
                        Some("data") => {
                            if let Some(bytes) = v.get("b64").and_then(Value::as_str).and_then(b64_decode) {
                                let _ = stdout.write_all(&bytes);
                                let _ = stdout.flush();
                            }
                        }
                        Some("exit") => break,
                        _ => {}
                    }
                }
            }
        }
        done.store(true, Ordering::SeqCst);
        Ok(())
    }

    #[cfg(test)]
    mod tests {
        use super::*;
        use crate::sessions::fake_pty::Fake;

        #[test]
        fn starts_at_once_under_one_name_leave_one_session() {
            let reg = Registry::new(None);
            let dir = std::env::temp_dir().to_string_lossy().into_owned();
            let start = |cwd: &str| reg.spawn(Some("same".into()), Some(cwd.into()), vec!["/bin/cat".into()], None, None);
            // a start that fails keeps neither the name nor a slot
            assert!(start("/no/such/folder").unwrap_err().starts_with("not a directory"));
            let gate = std::sync::Barrier::new(8);
            let started = thread::scope(|s| {
                let all: Vec<_> = (0..8).map(|_| s.spawn(|| (gate.wait(), start(&dir)).1)).collect();
                all.into_iter().map(|t| t.join().unwrap()).filter(Result::is_ok).count()
            });
            let listed = reg.list().len();
            reg.kill_all();
            assert_eq!((started, listed), (1, 1));
        }

        #[test]
        fn starts_under_way_count_toward_the_limit_until_they_fail() {
            let reg = Registry::new(None);
            let mut under_way: Vec<Claim> = (1..MAX_SESSIONS).map(|i| reg.claim((i % 2 == 0).then(|| format!("n{i}")).as_deref()).unwrap()).collect();
            under_way.push(reg.claim(Some("last")).unwrap());
            assert!(reg.claim(Some("other")).is_err_and(|e| e.contains("maximum")));
            under_way.pop();
            assert!(reg.claim(Some("n2")).is_err_and(|e| e.contains("already exists")));
            assert!(reg.claim(Some("last")).is_ok());
            drop(under_way);
            assert!(reg.starting.lock().unwrap().is_empty());
        }

        #[test]
        fn a_session_that_ended_takes_no_input_and_still_reads() {
            let (input, queued) = mpsc::sync_channel(4);
            let s = DaemonSession {
                id: "s1".into(),
                seq_num: 1,
                name: None,
                cwd: String::new(),
                argv: vec![],
                created_at: 0,
                inner: Mutex::new(SessionInner {
                    pid: None,
                    reaped: false,
                    status: Status::Working,
                    app: None,
                    label: None,
                    alive: true,
                    child_exited: false,
                    reader_done: false,
                    exit_code: None,
                    updated_at: 0,
                    seq: 0,
                    ring: b"kept".iter().copied().collect(),
                    subscribers: vec![],
                }),
                changed: Condvar::new(),
                input,
                master: Mutex::new(Box::new(Fake::default())),
                killer: Mutex::new(Box::new(Fake::default())),
            };
            assert_eq!(s.write_input(vec![1]), Ok(1));
            assert_eq!(queued.try_recv(), Ok(vec![1]));
            // the waiter records the exit first, and that the session is over once its output is read
            for alive in [true, false] {
                {
                    let mut g = s.inner.lock().unwrap();
                    g.child_exited = true;
                    g.alive = alive;
                }
                let sent = s.write_input(vec![2]);
                assert_eq!(queued.try_recv(), Err(mpsc::TryRecvError::Empty), "queued after the exit (alive: {alive})");
                assert!(sent.is_err(), "accepted after the exit (alive: {alive})");
            }
            assert_eq!(s.read_tail(10).0, "kept");
        }
    }
}

#[cfg(not(unix))]
mod imp {
    use super::*;

    const UNSUPPORTED: &str = "local PTY daemon is only supported on macOS and Linux";

    pub fn serve(_socket: &Path, _home: Option<&Path>) -> Result<(), String> {
        Err(UNSUPPORTED.into())
    }
    pub fn ping(_socket: &Path) -> Result<PingReply, String> {
        Err(UNSUPPORTED.into())
    }
    pub fn list(_socket: &Path) -> Result<Vec<DaemonSessionInfo>, String> {
        Err(UNSUPPORTED.into())
    }
    #[allow(dead_code)]
    pub fn spawn(
        _socket: &Path,
        _name: Option<String>,
        _cwd: Option<String>,
        _argv: Vec<String>,
        _cols: Option<u16>,
        _rows: Option<u16>,
    ) -> Result<DaemonSessionInfo, String> {
        Err(UNSUPPORTED.into())
    }
    #[allow(dead_code)]
    pub fn read(_socket: &Path, _target: &str, _lines: Option<usize>) -> Result<ReadReply, String> {
        Err(UNSUPPORTED.into())
    }
    #[allow(dead_code)]
    pub fn send(_socket: &Path, _target: &str, _text: &str, _enter: bool) -> Result<SendReply, String> {
        Err(UNSUPPORTED.into())
    }
    #[allow(dead_code)]
    pub fn wait(_socket: &Path, _target: &str, _until: &str, _timeout_ms: u64) -> Result<WaitReply, String> {
        Err(UNSUPPORTED.into())
    }
    #[allow(dead_code)]
    pub fn kill(_socket: &Path, _target: &str) -> Result<String, String> {
        Err(UNSUPPORTED.into())
    }
    #[allow(dead_code)]
    pub fn shutdown(_socket: &Path) -> Result<(), String> {
        Err(UNSUPPORTED.into())
    }
    pub fn ensure_running(_socket: &Path, _home: Option<&Path>) -> Result<PingReply, String> {
        Err(UNSUPPORTED.into())
    }
    pub fn attach_interactive(_socket: &Path, _target: &str) -> Result<(), String> {
        Err(UNSUPPORTED.into())
    }
}

#[allow(unused_imports)]
pub use imp::{
    attach_interactive, ensure_running, kill, list, ping, read, send, serve, shutdown, spawn, wait,
};
#[cfg(unix)]
pub use imp::DaemonHandle;

#[cfg(test)]
mod tests {
    use super::*;

    #[cfg(unix)]
    #[test]
    fn tail_copies_only_requested_lines_across_wrap_and_decodes_after_selection() {
        use std::collections::VecDeque;

        // Include a partial UTF-8 character where the oldest bytes aged out, then valid
        // non-ASCII, a blank line, CRLF and an unfinished line. Exercise every wrap point.
        let input = b"\x80bad\n\xe2\x98\x83\r\n\nlast\n";
        for len in 0..=input.len() {
            let bytes = &input[..len];
            for offset in 0..=len {
                let mut ring = VecDeque::with_capacity(len + 1);
                ring.extend(std::iter::repeat_n(0, offset));
                ring.push_back(0);
                ring.drain(..offset);
                ring.extend(bytes);
                ring.pop_front();
                for limit in [0, 1, 2, 3, MAX_READ_LINES, usize::MAX] {
                    let (tail, count) = imp::tail_bytes(&ring, limit);
                    let decoded = String::from_utf8_lossy(bytes);
                    let all: Vec<_> = decoded.strip_suffix('\n').unwrap_or(&decoded).split('\n').collect();
                    let expected = &all[all.len().saturating_sub(limit.max(1))..];
                    assert_eq!(count, expected.len());
                    assert_eq!(String::from_utf8_lossy(&tail), expected.join("\n"));
                }
            }
        }
        let mut ring = VecDeque::from(vec![b'\n'; RING_CAP - 3]);
        ring.extend(b"ok\n");
        let (tail, count) = imp::tail_bytes(&ring, 1);
        assert_eq!((tail.as_slice(), count), (&b"ok"[..], 1));
        assert!(tail.capacity() < 64);
        assert_eq!(imp::tail_bytes(&ring, usize::MAX).1, MAX_READ_LINES);
        assert_eq!(ring.len(), RING_CAP);
    }

    #[cfg(unix)]
    #[test]
    fn subscribers_share_one_chunk_and_a_full_queue_does_not_block_other_readers() {
        use std::sync::{mpsc, Arc};

        let (a, first) = mpsc::sync_channel(1);
        let (b, second) = mpsc::sync_channel(1);
        let mut readers = vec![a, b];
        imp::publish_chunk(&mut readers, b"one");
        let one = first.try_recv().unwrap();
        imp::publish_chunk(&mut readers, b"two");
        assert!(Arc::ptr_eq(&one, &second.try_recv().unwrap()));
        assert_eq!(&*one, b"one");
        assert_eq!(&*first.try_recv().unwrap(), b"two");
        drop(first);
        imp::publish_chunk(&mut readers, b"three");
        assert_eq!(readers.len(), 1);
        assert_eq!(&*second.try_recv().unwrap(), b"three");
    }

    fn temp_dir(tag: &str) -> PathBuf {
        let mut r = [0u8; 4];
        let _ = getrandom::fill(&mut r);
        let d = std::env::temp_dir().join(format!(
            "omher-d-{tag}-{}-{:02x}{:02x}",
            std::process::id(),
            r[0],
            r[1]
        ));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn agent_cli_opt_in_is_off_by_default_and_persists_owner_only() {
        let home = temp_dir("optin");
        assert!(!is_agent_cli_enabled_in_file(&home));

        assert_eq!(set_agent_cli_enabled(&home, true), Ok(true));
        assert!(is_agent_cli_enabled_in_file(&home));

        #[cfg(unix)]
        {
            use std::os::unix::fs::MetadataExt;
            let meta = fs::symlink_metadata(agent_cli_config_path(&home)).unwrap();
            assert_eq!(meta.mode() & 0o777, 0o600);
        }

        assert_eq!(set_agent_cli_enabled(&home, false), Ok(false));
        assert!(!is_agent_cli_enabled_in_file(&home));
        let _ = fs::remove_dir_all(&home);
    }

    #[cfg(unix)]
    #[test]
    fn daemon_end_to_end_spawn_osc7501_wait_read_send_and_kill() {
        use std::os::unix::fs::MetadataExt;

        let dir = temp_dir("e2e");
        set_agent_cli_enabled(&dir, true).unwrap();
        let sock = dir.join("daemon.sock");
        let daemon = DaemonHandle::start(sock.clone(), Some(dir.clone())).expect("start daemon");

        // Socket permissions must be owner-only 0600.
        let smeta = fs::symlink_metadata(&sock).unwrap();
        assert_eq!(smeta.mode() & 0o777, 0o600);

        // Ping works.
        let p = ping(&sock).unwrap();
        assert!(p.ok);
        assert_eq!(p.sessions, 0);

        // 1. Spawn a real command emitting OSC 7501 done + "hello-daemon".
        let spawned = spawn(
            &sock,
            Some("hello-job".into()),
            Some(dir.to_string_lossy().into_owned()),
            vec![
                "/bin/sh".into(),
                "-c".into(),
                "printf '\\033]7501;state=done:app=tester:label=finished\\033\\\\hello-daemon\\n'".into(),
            ],
            Some(80),
            Some(24),
        )
        .expect("spawn hello-job");
        assert_eq!(spawned.name.as_deref(), Some("hello-job"));

        // Wait until done.
        let waited = wait(&sock, "hello-job", "done", 5_000).expect("wait done");
        assert!(waited.matched, "{waited:?}");
        assert!(!waited.timed_out);
        assert_eq!(waited.session.state, "done");
        assert_eq!(waited.session.app.as_deref(), Some("tester"));
        assert_eq!(waited.session.label.as_deref(), Some("finished"));

        // Read verifies "hello-daemon" is in the ring buffer.
        let r = read(&sock, "hello-job", Some(80)).expect("read hello-job");
        assert!(r.output.contains("hello-daemon"), "got output: {:?}", r.output);

        // List includes hello-job.
        let sessions = list(&sock).expect("list");
        assert_eq!(sessions.len(), 1);
        assert_eq!(sessions[0].id, spawned.id);

        // 2. Spawn interactive `cat`, send text, read it back, then kill cleanly.
        let cat = spawn(
            &sock,
            Some("echo-cat".into()),
            Some(dir.to_string_lossy().into_owned()),
            vec!["/bin/cat".into()],
            Some(80),
            Some(24),
        )
        .expect("spawn cat");
        assert!(cat.alive);

        let sent = send(&sock, "echo-cat", "ping-from-agent", true).expect("send to cat");
        assert!(sent.bytes > 0);

        // Poll briefly until PTY echoes back "ping-from-agent".
        let mut saw_echo = false;
        for _ in 0..40 {
            let out = read(&sock, &cat.id, Some(20)).expect("read cat");
            if out.output.contains("ping-from-agent") {
                saw_echo = true;
                break;
            }
            std::thread::sleep(std::time::Duration::from_millis(25));
        }
        assert!(saw_echo, "did not observe echoed input from cat");

        // Kill removes the session.
        let killed_id = kill(&sock, "echo-cat").expect("kill cat");
        assert_eq!(killed_id, cat.id);
        assert!(list(&sock).unwrap().iter().all(|s| s.id != cat.id));

        // Clean shutdown.
        daemon.shutdown();
        let _ = fs::remove_dir_all(&dir);
    }

    #[cfg(unix)]
    #[test]
    fn daemon_attach_streams_snapshot_and_live_io() {
        use std::io::{BufRead, BufReader};
        use std::os::unix::net::UnixStream;

        let dir = temp_dir("attach");
        set_agent_cli_enabled(&dir, true).unwrap();
        let sock = dir.join("daemon.sock");
        let daemon = DaemonHandle::start(sock.clone(), Some(dir.clone())).expect("start daemon");

        let cat = spawn(
            &sock,
            Some("live-cat".into()),
            Some(dir.to_string_lossy().into_owned()),
            vec!["/bin/cat".into()],
            Some(80),
            Some(24),
        )
        .expect("spawn cat");

        let mut stream = UnixStream::connect(&sock).unwrap();
        stream.set_read_timeout(Some(std::time::Duration::from_secs(3))).unwrap();
        let req = format!("{{\"op\":\"attach\",\"target\":\"{}\"}}\n", cat.id);
        stream.write_all(req.as_bytes()).unwrap();
        stream.flush().unwrap();

        let mut reader = BufReader::new(stream.try_clone().unwrap());
        let mut line = String::new();
        reader.read_line(&mut line).unwrap();
        let hello: serde_json::Value = serde_json::from_str(&line).unwrap();
        assert_eq!(hello["ok"], true);
        assert_eq!(hello["attached"], true);

        // Send input over attach frame.
        let payload = format!("{{\"type\":\"input\",\"b64\":\"{}\"}}\n", imp::b64_encode(b"attached-hi\r"));
        stream.write_all(payload.as_bytes()).unwrap();
        stream.flush().unwrap();

        let mut acc = Vec::new();
        for _ in 0..20 {
            line.clear();
            if reader.read_line(&mut line).unwrap_or(0) == 0 {
                break;
            }
            let v: serde_json::Value = serde_json::from_str(&line).unwrap();
            if v["type"] == "data" {
                if let Some(b) = v["b64"].as_str().and_then(imp::b64_decode) {
                    acc.extend_from_slice(&b);
                    if String::from_utf8_lossy(&acc).contains("attached-hi") {
                        break;
                    }
                }
            }
        }
        assert!(String::from_utf8_lossy(&acc).contains("attached-hi"), "acc={:?}", String::from_utf8_lossy(&acc));

        // Detach cleanly; session stays alive!
        stream.write_all(b"{\"type\":\"detach\"}\n").unwrap();
        stream.flush().unwrap();
        drop(reader);
        drop(stream);

        let sessions = list(&sock).unwrap();
        assert!(sessions.iter().any(|s| s.id == cat.id && s.alive));

        kill(&sock, &cat.id).unwrap();
        daemon.shutdown();
        let _ = fs::remove_dir_all(&dir);
    }

    #[cfg(unix)]
    #[test]
    fn daemon_gates_privileged_rpcs_and_allows_ping_list_shutdown_when_disabled() {
        let dir = temp_dir("rpc-gate");
        let sock = dir.join("daemon.sock");

        // serve and ensure_running refuse when opt-in file is absent/off.
        assert!(serve(&sock, Some(&dir)).unwrap_err().contains("disabled"));
        assert!(ensure_running(&sock, Some(&dir)).unwrap_err().contains("disabled"));
        assert!(serve(&sock, None).unwrap_err().contains("disabled"));

        // Even if a daemon is already running when opt-in is OFF, privileged RPCs are rejected
        // while ping, list and shutdown continue to work cleanly.
        let daemon = DaemonHandle::start(sock.clone(), Some(dir.clone())).expect("start daemon");
        assert!(ping(&sock).is_ok());
        assert!(list(&sock).is_ok());
        assert!(spawn(&sock, None, Some(dir.to_string_lossy().into_owned()), vec!["/bin/sh".into(), "-c".into(), "true".into()], None, None)
            .unwrap_err()
            .contains("disabled"));
        assert!(read(&sock, "missing", Some(10)).unwrap_err().contains("disabled"));
        assert!(send(&sock, "missing", "hi", true).unwrap_err().contains("disabled"));
        assert!(wait(&sock, "missing", "exit", 100).unwrap_err().contains("disabled"));
        assert!(kill(&sock, "missing").unwrap_err().contains("disabled"));

        // Enable, spawn a session, then disable: privileged RPCs fail immediately, shutdown succeeds.
        set_agent_cli_enabled(&dir, true).unwrap();
        let s = spawn(
            &sock,
            Some("reused".into()),
            Some(dir.to_string_lossy().into_owned()),
            vec!["/bin/sh".into(), "-c".into(), "echo first".into()],
            None,
            None,
        )
        .expect("spawn first");
        let w = wait(&sock, &s.id, "exit", 5_000).expect("wait exit");
        assert!(w.exited);
        assert_eq!(w.session.pid, None, "pid cleared on reap");

        // Reusing the same name after exit resolves to the live session, never the dead one.
        let live = spawn(
            &sock,
            Some("reused".into()),
            Some(dir.to_string_lossy().into_owned()),
            vec!["/bin/cat".into()],
            None,
            None,
        )
        .expect("spawn second with same name");
        let r = read(&sock, "reused", Some(10)).expect("read reused");
        assert_eq!(r.id, live.id);
        assert!(r.alive);

        // Toggle OFF: send/kill/read now blocked by daemon itself; shutdown still works!
        set_agent_cli_enabled(&dir, false).unwrap();
        assert!(send(&sock, "reused", "nope", true).unwrap_err().contains("disabled"));
        assert!(kill(&sock, "reused").unwrap_err().contains("disabled"));
        assert!(shutdown(&sock).is_ok());

        daemon.shutdown();
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn oversized_agent_cli_file_is_rejected() {
        let home = temp_dir("oversized");
        let omher = home.join(".omher");
        fs::create_dir_all(&omher).unwrap();
        let path = agent_cli_config_path(&home);
        let mut big = b"{\"enabled\":true}".to_vec();
        big.resize(5000, b' ');
        fs::write(&path, &big).unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).unwrap();
        }
        assert!(!is_agent_cli_enabled_in_file(&home));
        let _ = fs::remove_dir_all(&home);
    }

    #[cfg(unix)]
    #[test]
    fn evict_exited_to_cap_removes_oldest_dead_and_keeps_live() {
        let dir = temp_dir("evict");
        set_agent_cli_enabled(&dir, true).unwrap();
        let sock = dir.join("daemon.sock");
        let daemon = DaemonHandle::start(sock.clone(), Some(dir.clone())).expect("start daemon");

        let s1 = spawn(&sock, Some("dead1".into()), Some(dir.to_string_lossy().into_owned()), vec!["/bin/sh".into(), "-c".into(), "true".into()], None, None).unwrap();
        let _ = wait(&sock, &s1.id, "exit", 5_000).unwrap();
        let s2 = spawn(&sock, Some("dead2".into()), Some(dir.to_string_lossy().into_owned()), vec!["/bin/sh".into(), "-c".into(), "true".into()], None, None).unwrap();
        let _ = wait(&sock, &s2.id, "exit", 5_000).unwrap();
        let live = spawn(&sock, Some("alive1".into()), Some(dir.to_string_lossy().into_owned()), vec!["/bin/cat".into()], None, None).unwrap();

        // Evict down to cap=3 -> oldest dead session (s1) is evicted; s2 and live stay.
        daemon.evict_for_test(3);
        let ids: Vec<String> = list(&sock).unwrap().into_iter().map(|s| s.id).collect();
        assert_eq!(ids.len(), 2);
        assert!(!ids.contains(&s1.id));
        assert!(ids.contains(&s2.id));
        assert!(ids.contains(&live.id));

        // Evict down to cap=2 -> second dead session (s2) is evicted; live stays.
        daemon.evict_for_test(2);
        let ids: Vec<String> = list(&sock).unwrap().into_iter().map(|s| s.id).collect();
        assert_eq!(ids.len(), 1);
        assert!(!ids.contains(&s2.id));
        assert!(ids.contains(&live.id));

        kill(&sock, &live.id).unwrap();
        daemon.shutdown();
        let _ = fs::remove_dir_all(&dir);
    }
}
